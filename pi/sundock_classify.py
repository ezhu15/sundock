#!/usr/bin/env python3
"""
SunDock tier 2: label every queued image, report each label to the Mega, then shut down.

Runs on the Jetson TX1 (GPU, jetson-inference) or, as a fallback, on any Linux box
with OpenCV (Raspberry Pi 4, or the Jetson itself if jetson-inference won't build).

Serial protocol to the Mega (one line each, newline terminated, 115200 baud):
    LABEL:<name>     one per image, <name> = top detection (or "none")
    DONE             after the last image; the Mega cuts the relay ~30 s later

Folders (created if missing), under --root (default ~/sundock):
    queue/           images waiting to be labelled (.jpg .jpeg .png .bmp)
    done/            images move here after labelling
    results.csv      time, file, label, confidence, all labels
    NO_SHUTDOWN      if this file exists the script will NOT power off (dev mode)

Examples:
    python3 sundock_classify.py --backend jetson --port /dev/ttyUSB0
    python3 sundock_classify.py --backend opencv --no-serial --no-shutdown
    python3 sundock_classify.py --backend dummy --port /dev/ttyUSB0     # handshake test, no model
    python3 sundock_classify.py --capture 3 --camera csi                # grab 3 frames first
"""
import argparse
import csv
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

IMG_EXT = {".jpg", ".jpeg", ".png", ".bmp"}

# COCO labels as used by TF SSD-MobileNet-v2 (index = class id; gaps are "N/A")
COCO = ["background", "person", "bicycle", "car", "motorcycle", "airplane", "bus", "train",
        "truck", "boat", "traffic light", "fire hydrant", "N/A", "stop sign", "parking meter",
        "bench", "bird", "cat", "dog", "horse", "sheep", "cow", "elephant", "bear", "zebra",
        "giraffe", "N/A", "backpack", "umbrella", "N/A", "N/A", "handbag", "tie", "suitcase",
        "frisbee", "skis", "snowboard", "sports ball", "kite", "baseball bat", "baseball glove",
        "skateboard", "surfboard", "tennis racket", "bottle", "N/A", "wine glass", "cup", "fork",
        "knife", "spoon", "bowl", "banana", "apple", "sandwich", "orange", "broccoli", "carrot",
        "hot dog", "pizza", "donut", "cake", "chair", "couch", "potted plant", "bed", "N/A",
        "dining table", "N/A", "N/A", "toilet", "N/A", "tv", "laptop", "mouse", "remote",
        "keyboard", "cell phone", "microwave", "oven", "toaster", "sink", "refrigerator", "N/A",
        "book", "clock", "vase", "scissors", "teddy bear", "hair drier", "toothbrush"]


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


# ---------------------------------------------------------------- detectors
class JetsonDetector:
    """GPU path: jetson-inference detectNet (TensorRT)."""

    def __init__(self, model, thresh):
        import jetson.inference  # noqa: F401  (JetPack 4.x name)
        import jetson.utils
        self.ji, self.ju = jetson.inference, jetson.utils
        self.net = self.ji.detectNet(model, threshold=thresh)

    def detect(self, path):
        img = self.ju.loadImage(str(path))
        dets = self.net.Detect(img, overlay="none")
        return [(self.net.GetClassDesc(d.ClassID), float(d.Confidence)) for d in dets]


class OpenCVDetector:
    """CPU path: OpenCV DNN with TF SSD-MobileNet-v2 COCO (same classes as the Jetson model)."""

    def __init__(self, model_dir, thresh):
        import cv2
        self.cv2 = cv2
        pb = Path(model_dir) / "frozen_inference_graph.pb"
        pbtxt = Path(model_dir) / "ssd_mobilenet_v2_coco_2018_03_29.pbtxt"
        if not pb.exists() or not pbtxt.exists():
            sys.exit(f"Model files missing in {model_dir}. Run get_cpu_model.sh first.")
        self.net = cv2.dnn.readNetFromTensorflow(str(pb), str(pbtxt))
        self.thresh = thresh

    def detect(self, path):
        img = self.cv2.imread(str(path))
        if img is None:
            raise ValueError("unreadable image")
        blob = self.cv2.dnn.blobFromImage(img, size=(300, 300), swapRB=True, crop=False)
        self.net.setInput(blob)
        out = self.net.forward()  # shape 1x1xNx7: [_, class, conf, x1, y1, x2, y2]
        res = []
        for det in out[0, 0]:
            conf = float(det[2])
            if conf >= self.thresh:
                cid = int(det[1])
                res.append((COCO[cid] if cid < len(COCO) else str(cid), conf))
        return res


class DummyDetector:
    """No model: labels every image "test". For checking the Mega handshake and autorun."""

    def detect(self, path):
        time.sleep(0.2)
        return [("test", 1.0)]


# ---------------------------------------------------------------- serial
class Link:
    def __init__(self, port, baud):
        self.ser = None
        if not port:
            return
        try:
            import serial
            self.ser = serial.Serial(port, baud, timeout=1)
            # Direct Mega USB (ttyACM0) resets the Mega on open unless the 10 uF RESET-GND cap is fitted.
            time.sleep(2.0)
            log(f"serial open on {port} @ {baud}")
        except Exception as e:  # keep going: labels still land in results.csv
            log(f"WARNING serial not available ({e}); continuing without it")

    def send(self, line):
        log(f"-> {line}")
        if self.ser:
            self.ser.write((line + "\n").encode("ascii", "replace"))
            self.ser.flush()

    def close(self):
        if self.ser:
            self.ser.close()


# ---------------------------------------------------------------- capture
def capture(n, camera, queue):
    """Grab n frames into the queue. csi = TX1 onboard OV5693 (or Pi cam on Pi via libcamera)."""
    import cv2
    if camera == "csi":
        src = ("nvarguscamerasrc sensor-id=0 ! video/x-raw(memory:NVMM),width=1280,height=720,"
               "framerate=30/1 ! nvvidconv ! video/x-raw,format=BGRx ! videoconvert ! "
               "video/x-raw,format=BGR ! appsink drop=1")
        cap = cv2.VideoCapture(src, cv2.CAP_GSTREAMER)
    else:
        cap = cv2.VideoCapture(int(camera))
    if not cap.isOpened():
        log(f"WARNING camera {camera} did not open; skipping capture")
        return
    for _ in range(10):  # let auto-exposure settle
        cap.read()
    for i in range(n):
        ok, frame = cap.read()
        if ok:
            p = queue / f"cap_{time.strftime('%Y%m%d_%H%M%S')}_{i}.jpg"
            cv2.imwrite(str(p), frame)
            log(f"captured {p.name}")
        time.sleep(0.5)
    cap.release()


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(Path.home() / "sundock"))
    ap.add_argument("--backend", choices=["jetson", "opencv", "dummy"], default="jetson")
    ap.add_argument("--model", default="ssd-mobilenet-v2", help="jetson-inference model name")
    ap.add_argument("--model-dir", default=str(Path.home() / "sundock" / "models"))
    ap.add_argument("--thresh", type=float, default=0.5)
    ap.add_argument("--port", default="/dev/ttyUSB0", help="Mega serial port; '' to disable")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--no-serial", action="store_true")
    ap.add_argument("--capture", type=int, default=0, help="grab N camera frames into queue first")
    ap.add_argument("--camera", default="csi", help="'csi' or a USB index like 0")
    ap.add_argument("--no-shutdown", action="store_true")
    a = ap.parse_args()

    root = Path(a.root)
    queue, done = root / "queue", root / "done"
    queue.mkdir(parents=True, exist_ok=True)
    done.mkdir(parents=True, exist_ok=True)
    results = root / "results.csv"
    t0 = time.time()

    link = Link(None if a.no_serial else a.port, a.baud)
    try:
        if a.capture:
            capture(a.capture, a.camera, queue)

        files = sorted(p for p in queue.iterdir() if p.suffix.lower() in IMG_EXT)
        log(f"{len(files)} image(s) queued")

        det = None
        if files:
            t = time.time()
            try:
                if a.backend == "jetson":
                    det = JetsonDetector(a.model, a.thresh)
                elif a.backend == "opencv":
                    det = OpenCVDetector(a.model_dir, a.thresh)
                else:
                    det = DummyDetector()
            except Exception as e:
                log(f"ERROR loading {a.backend} model: {e}")
                link.send("LABEL:error")
            log(f"model ready in {time.time() - t:.1f} s")

        new_file = not results.exists()
        with open(results, "a", newline="") as fh:
            w = csv.writer(fh)
            if new_file:
                w.writerow(["time", "file", "label", "confidence", "all_labels"])
            for p in files if det else []:
                t = time.time()
                try:
                    dets = det.detect(p)
                except Exception as e:
                    log(f"skip {p.name}: {e}")
                    dets, label, conf = [], "error", 0.0
                else:
                    dets.sort(key=lambda d: -d[1])
                    label, conf = (dets[0] if dets else ("none", 0.0))
                name = label.replace(" ", "_")
                w.writerow([time.strftime("%Y-%m-%d %H:%M:%S"), p.name, name, f"{conf:.2f}",
                            ";".join(f"{l}:{c:.2f}" for l, c in dets)])
                fh.flush()
                log(f"{p.name}: {name} ({conf:.2f}) in {time.time() - t:.2f} s")
                link.send(f"LABEL:{name}")
                shutil.move(str(p), str(done / p.name))
    finally:
        link.send("DONE")
        link.close()
        log(f"finished in {time.time() - t0:.1f} s")

    if a.no_shutdown or (root / "NO_SHUTDOWN").exists():
        log("NO_SHUTDOWN set: staying on")
    else:
        log("shutting down")
        subprocess.call(["sudo", "-n", "shutdown", "-h", "now"])


if __name__ == "__main__":
    main()
