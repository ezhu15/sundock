# SunDock

This is the demo code for SunDock, a solar-powered camera trap that filters images on the device.

- `pi/` holds the Raspberry Pi 4 side: image classification (OpenCV SSD-MobileNet-v2 COCO), the browser demo, and boot autorun. Setup is in [pi/SETUP.md](pi/SETUP.md).
- `mega/` holds the Arduino Mega tier-1 controller: power gating, the wake logic, and the serial handshake with the Pi. Wiring is in `mega/sundock_tier1_demo/WIRING_AND_TEST.md`.

Quick demo, run on the Pi:

```bash
cd pi
./get_cpu_model.sh          # once, downloads the model
python3 sundock_demo.py     # then open http://<pi-ip>:8000 and press Begin
```

Serial protocol from the Pi to the Mega, at 115200 baud: one `LABEL:<name>` line per image, then `DONE`.
