#!/bin/bash
# Downloads TF SSD-MobileNet-v2 COCO for the OpenCV (CPU) backend: Pi 4 fallback,
# or the Jetson if jetson-inference won't build. About 70 MB. Run once, online.
set -e
DIR="${1:-$HOME/sundock/models}"
mkdir -p "$DIR" && cd "$DIR"
wget -nc https://storage.googleapis.com/download.tensorflow.org/models/object_detection/ssd_mobilenet_v2_coco_2018_03_29.tar.gz
tar xzf ssd_mobilenet_v2_coco_2018_03_29.tar.gz
cp ssd_mobilenet_v2_coco_2018_03_29/frozen_inference_graph.pb .
wget -nc https://raw.githubusercontent.com/opencv/opencv_extra/master/testdata/dnn/ssd_mobilenet_v2_coco_2018_03_29.pbtxt
ls -la "$DIR"
