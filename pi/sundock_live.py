#!/usr/bin/env python3
"""
SunDock live view: Pi camera + on-device detection, streamed to a web browser.

Open http://<pi-ip>:8000 on any device on the same network (e.g. the Mac on the hotspot).
Uses the same SSD-MobileNet-v2 COCO model as sundock_classify.py (run get_cpu_model.sh first).

    python3 sundock_live.py                 # Pi camera, port 8000
    python3 sundock_live.py --thresh 0.4    # show weaker detections too
    python3 sundock_live.py --camera 0      # USB webcam instead of the Pi camera
Stop with Ctrl+C.
"""
import argparse
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import cv2

from sundock_classify import COCO

PAGE = b"""<!doctype html><html><head><title>SunDock live</title>
<style>body{background:#132748;color:#ECDEC1;font-family:sans-serif;text-align:center}
img{max-width:95vw;border:3px solid #ECDEC1}</style></head>
<body><h2>SunDock live detection</h2><img src="/stream.mjpg"></body></html>"""

latest_jpeg = None
lock = threading.Condition()


def open_camera(cam, w, h):
    if cam == "pi":
        from picamera2 import Picamera2
        picam = Picamera2()
        # "RGB888" in Picamera2 gives BGR byte order, which is what OpenCV expects
        picam.configure(picam.create_preview_configuration(main={"size": (w, h), "format": "RGB888"}))
        picam.start()
        time.sleep(1)
        return lambda: picam.capture_array()
    cap = cv2.VideoCapture(int(cam))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, w)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, h)
    if not cap.isOpened():
        raise SystemExit(f"camera {cam} did not open")
    return lambda: cap.read()[1]


def detect_loop(a):
    global latest_jpeg
    d = Path(a.model_dir)
    pb, pbtxt = d / "frozen_inference_graph.pb", d / "ssd_mobilenet_v2_coco_2018_03_29.pbtxt"
    if not pb.exists() or not pbtxt.exists():
        raise SystemExit(f"Model files missing in {d}. Run get_cpu_model.sh first.")
    net = cv2.dnn.readNetFromTensorflow(str(pb), str(pbtxt))
    grab = open_camera(a.camera, a.width, a.height)
    t_last, fps = time.time(), 0.0
    while True:
        frame = grab()
        if frame is None:
            continue
        if frame.ndim == 3 and frame.shape[2] == 4:  # drop alpha if present
            frame = frame[:, :, :3]
        frame = frame.copy()
        h, w = frame.shape[:2]
        net.setInput(cv2.dnn.blobFromImage(frame, size=(300, 300), swapRB=True, crop=False))
        out = net.forward()
        labels = []
        for det in out[0, 0]:
            conf = float(det[2])
            if conf < a.thresh:
                continue
            cid = int(det[1])
            name = COCO[cid] if cid < len(COCO) else str(cid)
            labels.append(name)
            x1, y1, x2, y2 = (det[3:7] * [w, h, w, h]).astype(int)
            cv2.rectangle(frame, (x1, y1), (x2, y2), (40, 48, 215), 2)
            cv2.putText(frame, f"{name} {conf:.2f}", (x1, max(y1 - 6, 14)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (40, 48, 215), 2)
        now = time.time()
        fps = 0.8 * fps + 0.2 / max(now - t_last, 1e-3)
        t_last = now
        top = ", ".join(sorted(set(labels))) or "none"
        cv2.putText(frame, f"{fps:.1f} fps | {top}", (8, h - 10),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
        ok, jpg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 75])
        if ok:
            with lock:
                latest_jpeg = jpg.tobytes()
                lock.notify_all()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/stream.mjpg":
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            try:
                while True:
                    with lock:
                        lock.wait(timeout=5)
                        data = latest_jpeg
                    if data is None:
                        continue
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                     + str(len(data)).encode() + b"\r\n\r\n" + data + b"\r\n")
            except (BrokenPipeError, ConnectionResetError):
                return
        else:
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(PAGE)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--camera", default="pi", help="'pi' or a USB index like 0")
    ap.add_argument("--width", type=int, default=640)
    ap.add_argument("--height", type=int, default=480)
    ap.add_argument("--thresh", type=float, default=0.5)
    ap.add_argument("--model-dir", default=str(Path.home() / "sundock" / "models"))
    ap.add_argument("--http-port", type=int, default=8000)
    a = ap.parse_args()
    def run():
        try:
            detect_loop(a)
        except BaseException as e:  # camera/model failure: stop the whole script, don't hang
            print(f"ERROR: {e}", flush=True)
            os._exit(1)
    threading.Thread(target=run, daemon=True).start()
    print(f"Open http://<pi-ip>:{a.http_port} in a browser (Ctrl+C to stop)", flush=True)
    try:
        ThreadingHTTPServer(("", a.http_port), Handler).serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
