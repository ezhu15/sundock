#!/usr/bin/env python3
"""
SunDock classroom demo, run from one command and watched in a web browser.

  1. Live camera view, always on.
  2. Begin: a photo every 1-2 s at random (stand-in for the motion sensor); they appear beside the feed.
  3. Process: capture stops and the AI labels the batch (same model as sundock_classify.py).
     Photos with a subject get a border, empty ones fade, and "X/Y photos include a subject" shows.
  Optional: --port /dev/ttyUSB0 sends LABEL:<name> per photo and DONE to the Mega.

Run on the Pi from the folder that also holds sundock_classify.py:
    python3 sundock_demo.py
    python3 sundock_demo.py --min-gap 0.5 --max-gap 1 --max 16
    python3 sundock_demo.py --port /dev/ttyUSB0
Then open http://<pi-ip>:8000 on the Mac. Stop with Ctrl+C.
Each run is saved in ~/sundock/demo_runs/<time>/ (raw/, annotated/, results.csv).
"""
import argparse
import csv
import json
import os
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import cv2

from sundock_classify import COCO, Link

st = {"phase": "ready", "next_in": 0, "taken": [], "results": [], "msg": "", "run": ""}
st_lock = threading.Lock()
frame_cv = threading.Condition()
latest_jpeg = None
begin_evt = threading.Event()
process_evt = threading.Event()
A = None
RUN_DIR = None


def set_st(**kw):
    with st_lock:
        st.update(kw)


# ---------------------------------------------------------------- camera
class Camera:
    def __init__(self, cam, w, h):
        self.cam = cam
        if cam == "pi":
            from picamera2 import Picamera2
            self.p = Picamera2()
            # "RGB888" in Picamera2 is BGR byte order, which is what OpenCV expects
            self.p.configure(self.p.create_video_configuration(main={"size": (w, h), "format": "RGB888"}))
            self.p.start()
            time.sleep(1)
        else:
            self.c = cv2.VideoCapture(int(cam))
            self.c.set(cv2.CAP_PROP_FRAME_WIDTH, w)
            self.c.set(cv2.CAP_PROP_FRAME_HEIGHT, h)
            if not self.c.isOpened():
                raise RuntimeError(f"camera {cam} did not open")

    def read(self):
        f = self.p.capture_array() if self.cam == "pi" else self.c.read()[1]
        if f is not None and f.ndim == 3 and f.shape[2] == 4:
            f = f[:, :, :3]
        return f


def publish(frame):
    global latest_jpeg
    small = cv2.resize(frame, (640, int(640 * frame.shape[0] / frame.shape[1])))
    ok, jpg = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 70])
    if ok:
        with frame_cv:
            latest_jpeg = jpg.tobytes()
            frame_cv.notify_all()


# ---------------------------------------------------------------- detection
def load_net():
    d = Path(A.model_dir)
    pb, pbtxt = d / "frozen_inference_graph.pb", d / "ssd_mobilenet_v2_coco_2018_03_29.pbtxt"
    if not pb.exists() or not pbtxt.exists():
        raise RuntimeError(f"Model files missing in {d}. Run get_cpu_model.sh first.")
    return cv2.dnn.readNetFromTensorflow(str(pb), str(pbtxt))


def detect(net, img):
    h, w = img.shape[:2]
    net.setInput(cv2.dnn.blobFromImage(img, size=(300, 300), swapRB=True, crop=False))
    out = net.forward()
    dets = []
    for d in out[0, 0]:
        conf = float(d[2])
        if conf >= A.thresh:
            cid = int(d[1])
            name = COCO[cid] if cid < len(COCO) else str(cid)
            box = (d[3:7] * [w, h, w, h]).astype(int)
            dets.append((name, conf, box))
    dets.sort(key=lambda x: -x[1])
    return dets


def annotate(img, dets, targets):
    """Box only the target class (people), in bright green with a filled label tag."""
    img = img.copy()
    col = (60, 220, 60)
    for name, conf, (x1, y1, x2, y2) in dets:
        if name not in targets:
            continue
        cv2.rectangle(img, (x1, y1), (x2, y2), col, 4)
        txt = f"{name} {conf:.0%}"
        (tw, th), _ = cv2.getTextSize(txt, cv2.FONT_HERSHEY_SIMPLEX, 0.9, 2)
        ty = max(y1, th + 12)
        cv2.rectangle(img, (x1, ty - th - 12), (x1 + tw + 12, ty), col, -1)
        cv2.putText(img, txt, (x1 + 6, ty - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2)
    return img


# ---------------------------------------------------------------- demo flow
# Begin: photos every --min-gap..--max-gap s into a new run folder (live view never stops).
# Process: capture stops, the batch is labelled in the background, results appear.
def process_batch(net, targets, run_dir, names):
    link = Link(A.port or None, 115200)
    t0 = time.time()
    rows = []
    try:
        for name in names:
            img = cv2.imread(str(run_dir / "raw" / name))
            t = time.time()
            dets = detect(net, img)
            ms = (time.time() - t) * 1000
            keep = any(d[0] in targets for d in dets)
            cv2.imwrite(str(run_dir / "annotated" / name), annotate(img, dets, targets))
            label = dets[0][0].replace(" ", "_") if dets else "none"
            r = {"file": name, "keep": keep, "label": label, "ms": round(ms),
                 "all": [f"{n} {c:.2f}" for n, c, _ in dets]}
            rows.append(r)
            with st_lock:
                st["results"].append(r)
            link.send(f"LABEL:{label}")
            print(f"{name}: {'KEEP' if keep else 'drop'} {r['all']} ({ms:.0f} ms)", flush=True)
            if A.slow:
                time.sleep(A.slow)
    finally:
        link.send("DONE")
        link.close()
    with open(run_dir / "results.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["file", "kept", "top_label", "ms", "all_labels"])
        for r in rows:
            w.writerow([r["file"], r["keep"], r["label"], r["ms"], ";".join(r["all"])])
    print(f"kept {sum(r['keep'] for r in rows)} of {len(rows)} in {time.time() - t0:.1f} s -> {run_dir}",
          flush=True)
    set_st(phase="done")


def worker():
    try:
        targets = {t.strip() for t in A.target.split(",") if t.strip()}
        net = load_net()
        cam = Camera(A.camera, A.width, A.height)
        run_dir, due = None, 0.0
        while True:
            f = cam.read()
            if f is None:
                continue
            publish(f)
            if begin_evt.is_set():  # new run
                begin_evt.clear()
                run_dir = Path(A.out) / time.strftime("%Y%m%d_%H%M%S")
                (run_dir / "raw").mkdir(parents=True, exist_ok=True)
                (run_dir / "annotated").mkdir(exist_ok=True)
                set_st(phase="capturing", taken=[], results=[], run=run_dir.name)
                due = time.time() + random.uniform(A.min_gap, A.max_gap)
            if process_evt.is_set():
                process_evt.clear()
                if st["phase"] == "capturing":
                    set_st(phase="processing")
                    threading.Thread(target=process_batch, daemon=True,
                                     args=(net, targets, run_dir, list(st["taken"]))).start()
            if st["phase"] == "capturing" and time.time() >= due and len(st["taken"]) < A.max:
                name = f"img_{len(st['taken']) + 1:02d}.jpg"
                cv2.imwrite(str(run_dir / "raw" / name), f)
                with st_lock:
                    st["taken"].append(name)
                print(f"captured {name}", flush=True)
                due = time.time() + random.uniform(A.min_gap, A.max_gap)
    except BaseException as e:  # show the error and stop instead of hanging
        print(f"ERROR: {e}", flush=True)
        os._exit(1)


# ---------------------------------------------------------------- web page
PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>SunDock</title>
<style>
body{background:#fff;color:#555;font-family:Helvetica,Arial,sans-serif;margin:40px}
h1{font-weight:400;font-size:30px;margin:0 0 14px}
#row{display:flex;gap:28px;align-items:flex-start}
#live{width:720px;max-width:60vw;border:1px solid #555;display:block}
#taken{display:flex;flex-direction:column;flex-wrap:wrap;align-content:flex-start;gap:12px;height:540px}
#taken img{width:150px;border:1px solid #555;display:block}
#taken img.drop{opacity:.3}
#taken img.keep{outline:3px solid #333}
#result{font-size:30px;margin-top:22px;min-height:36px}
#btns{margin-top:22px;display:flex;gap:16px}
button{font-size:22px;padding:8px 26px;border:1px solid #555;background:#fff;color:#555;cursor:pointer}
button:disabled{opacity:.3;cursor:default}
</style></head><body>
<h1>Live camera</h1>
<div id="row">
  <div><img id="live" src="/stream.mjpg">
    <div id="btns"><button id="begin" onclick="post('/begin')">Begin</button>
    <button id="proc" onclick="post('/process')" disabled>Process</button></div>
    <div id="result"></div></div>
  <div id="taken"></div>
</div>
<script>
function post(u){ fetch(u,{method:'POST'}); }
let shown = "";
async function tick(){
  const s = await (await fetch('/status.json')).json();
  document.getElementById('begin').disabled = (s.phase=='capturing' || s.phase=='processing');
  document.getElementById('proc').disabled = (s.phase!='capturing');
  const key = s.run + s.phase + s.taken.length + ':' + s.results.length;
  if (key == shown) return; shown = key;
  const res = {}; s.results.forEach(r => res[r.file] = r);
  document.getElementById('taken').innerHTML = s.taken.map(f => {
    const r = res[f];
    if (!r) return `<img src="/img/${s.run}/raw/${f}">`;
    return `<img class="${r.keep?'keep':'drop'}" src="/img/${s.run}/annotated/${f}" title="${r.all.join(', ')||'none'}">`;
  }).join('');
  const k = s.results.filter(r=>r.keep).length;
  document.getElementById('result').textContent =
    (s.phase=='done') ? `${k}/${s.results.length} photos include a subject` : '';
}
setInterval(tick, 500); tick();
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, code, ctype, body):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path == "/begin" and st["phase"] in ("ready", "done"):
            begin_evt.set()
        elif self.path == "/process":
            process_evt.set()
        self.send(200, "text/plain", b"ok")

    def do_GET(self):
        if self.path == "/status.json":
            with st_lock:
                body = json.dumps(dict(st)).encode()
            self.send(200, "application/json", body)
        elif self.path == "/stream.mjpg":
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            try:
                while True:
                    with frame_cv:
                        frame_cv.wait(timeout=5)
                        data = latest_jpeg
                    if data:
                        self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                         + str(len(data)).encode() + b"\r\n\r\n" + data + b"\r\n")
            except (BrokenPipeError, ConnectionResetError):
                return
        elif self.path.startswith("/img/"):
            parts = self.path.split("/")  # /img/<run>/<raw|annotated>/<file>
            if len(parts) == 5 and parts[3] in ("raw", "annotated") and ".." not in self.path:
                p = Path(A.out) / parts[2] / parts[3] / parts[4]
                if p.is_file():
                    return self.send(200, "image/jpeg", p.read_bytes())
            self.send(404, "text/plain", b"not found")
        else:
            self.send(200, "text/html; charset=utf-8", PAGE.encode())


def main():
    global A
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=24, help="stop taking photos after this many")
    ap.add_argument("--min-gap", type=float, default=1.0, help="shortest wait between photos, s")
    ap.add_argument("--max-gap", type=float, default=2.0, help="longest wait between photos, s")
    ap.add_argument("--target", default="person", help="labels to keep, comma separated")
    ap.add_argument("--thresh", type=float, default=0.5)
    ap.add_argument("--camera", default="pi", help="'pi' or a USB index like 0")
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=720)
    ap.add_argument("--port", default="", help="Mega serial port, e.g. /dev/ttyUSB0 (off by default)")
    ap.add_argument("--slow", type=float, default=0.0, help="extra pause per photo while processing, s")
    ap.add_argument("--model-dir", default=str(Path.home() / "sundock" / "models"))
    ap.add_argument("--out", default=str(Path.home() / "sundock" / "demo_runs"))
    ap.add_argument("--http-port", type=int, default=8000)
    A = ap.parse_args()
    Path(A.out).mkdir(parents=True, exist_ok=True)
    threading.Thread(target=worker, daemon=True).start()
    print(f"Open http://<pi-ip>:{A.http_port} in a browser, then press Begin (Ctrl+C to quit)", flush=True)
    try:
        ThreadingHTTPServer(("", A.http_port), Handler).serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
