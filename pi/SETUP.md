# SunDock on the Raspberry Pi 4: setup

This sets up the SunDock image classifier on a Raspberry Pi 4 with the Pi camera, then links it to the Arduino Mega.

What this guide assumes:

- Raspberry Pi OS (64-bit) was flashed with Raspberry Pi Imager, with hostname `sundock` and SSH turned on.
- The Pi joins your iPhone hotspot over Wi-Fi.
- Raspberry Pi Connect is turned on, and you open the Pi's **Remote shell** at https://connect.raspberrypi.com in your browser.
- The four files are in `~/Desktop/sundock` on your Mac: `sundock_classify.py`, `get_cpu_model.sh`, `install_autorun.sh` and `sundock-run.service`.

Every command below is typed into the Pi's shell, either in Connect's Remote shell or over SSH. Lines starting with `#` are comments, so you don't need to type them.

---

## 1. Update the Pi and install what the script needs

```bash
sudo apt update
sudo apt full-upgrade -y
sudo apt install -y python3-opencv python3-serial python3-picamera2 rpicam-apps wget
```

This takes a few minutes. If `rpicam-apps` says it's already installed, that's fine.

## 2. Get the four files onto the Pi

They go in a folder called `~/sundock-code`. First create the folder:

```bash
mkdir -p ~/sundock-code
```

Raspberry Pi Connect can't transfer files, so pick one of these three ways.

**Option A: scp from the Mac (easiest).** This works if the Mac is on the same iPhone hotspot. Run it in **Terminal on the Mac**, not on the Pi. 

```bash
scp ~/Desktop/sundock/* sundock@sundock.local:~/sundock-code/
```

**Option B: USB stick.** Copy the four files onto a USB stick on the Mac, plug it into the Pi, then on the Pi run:

```bash
ls /media/$USER/                  # shows the stick's name
cp /media/$USER/<STICK_NAME>/sundock* /media/$USER/<STICK_NAME>/*.sh ~/sundock-code/
```

If `/media/$USER/` is empty (this happens on Pi OS Lite), mount the stick by hand:

```bash
sudo mkdir -p /mnt/usb && sudo mount /dev/sda1 /mnt/usb
cp /mnt/usb/sundock* /mnt/usb/*.sh ~/sundock-code/
sudo umount /mnt/usb
```

**Option C: paste each file.** For each file, open it in a text editor on the Mac and copy all of it. Then on the Pi run, for example:

```bash
nano ~/sundock-code/sundock_classify.py
```

Paste with Cmd+V, save with Ctrl+O and Enter, and exit with Ctrl+X. Repeat for the other three files. The Python file is long, so check that the end of the file came through.

After using any of the three options, make the scripts runnable and check that all four files are there:

```bash
cd ~/sundock-code
chmod +x *.sh
ls -l
```

## 3. Download the detection model (one time, about 70 MB)

```bash
cd ~/sundock-code
./get_cpu_model.sh
```

The model goes in `~/sundock/models`, and the script ends by listing it. You should see `frozen_inference_graph.pb` and `ssd_mobilenet_v2_coco_2018_03_29.pbtxt`.

## 4. Test the camera

```bash
mkdir -p ~/sundock/queue
rpicam-still -o ~/sundock/queue/test1.jpg --width 1280 --height 720 -t 2000
ls -l ~/sundock/queue
```

If you see `test1.jpg` with a size of a few hundred KB, the camera works. If you get "no cameras available", turn the Pi off and reseat the ribbon cable. The blue side of the ribbon faces the USB/Ethernet ports on the Pi 4.

On older Pi OS versions the command is `libcamera-still` instead of `rpicam-still`.

To see the photo, copy it to the Mac. In Mac Terminal, run `scp sundock@sundock.local:~/sundock/queue/test1.jpg ~/Desktop/`. Note that the script in step 5 moves images out of `queue` into `done`, so look for it in `~/sundock/done/` after step 5.

**Important:** the script's own `--capture` option with `--camera csi` only works on the Jetson. On the Pi, always take photos with `rpicam-still` into `~/sundock/queue`, like above.

## 5. Run the classifier on its own (no Mega yet)

Take a couple of photos of something it knows, like a person, a cup or a chair, then run it:

```bash
rpicam-still -o ~/sundock/queue/test2.jpg --width 1280 --height 720 -t 2000
cd ~/sundock-code
python3 sundock_classify.py --backend opencv --no-serial --no-shutdown
```

You should see one line per image with a label and a confidence, then `-> DONE`. Results are added to `~/sundock/results.csv`:

```bash
cat ~/sundock/results.csv
```

`--no-shutdown` matters here. Without it, the Pi switches itself off when it finishes.

## 5b. Live view: camera stream with detection boxes

`sundock_live.py` shows the Pi camera live in a web browser, with a box and label drawn around everything it detects. It needs the model from step 3. Put it in `~/sundock-code` next to `sundock_classify.py`, which it reads the label list from, then run:

```bash
cd ~/sundock-code
python3 sundock_live.py
```

On the Mac, while it's on the same hotspot, open `http://172.20.10.x:8000` in Safari or Chrome. Replace `172.20.10.x` with the Pi's address from `hostname -I`. Expect about 3 to 6 frames per second on a Pi 4. Press Ctrl+C to stop.

Useful options are `--thresh 0.4` to show weaker detections and `--http-port 8001` if port 8000 is busy. This is for watching only. It doesn't save images or talk to the Mega.

## 5c. Demo run: random captures, then filter

`sundock_demo.py` is the class demo. Put it in `~/sundock-code` next to `sundock_classify.py`, then run:

```bash
cd ~/sundock-code
python3 sundock_demo.py
```

On the Mac, open `http://172.20.10.x:8000`. The live camera feed stays on the whole time.

- **Begin**: the Pi takes a photo every 1 to 2 s at random, which stands in for the motion sensor. Each photo shows up beside the live feed.
- **Process**: stops taking photos and runs the model on the batch. Photos with a subject (a person) get a dark border, empty ones fade, and the page shows "X/Y photos include a subject".
- Press **Begin** again for a new run. Each run is saved in `~/sundock/demo_runs/<time>/`.

Options:

- `--min-gap 0.5 --max-gap 1` changes the timing.
- `--max 16` caps how many photos it takes. The default is 24.
- `--target person,dog` lets other things count as a subject.
- `--port /dev/ttyUSB0` also sends `LABEL:` / `DONE` to the Mega.
- `--slow 0.5` slows processing down so the audience can watch it.

## 6. Connect the Mega and test the handshake

First allow your user to use serial ports, then reboot once so the change applies:

```bash
sudo usermod -aG dialout $USER
sudo reboot
```

Wire the Mega following `WIRING_AND_TEST.md`, then find its port:

```bash
ls /dev/ttyUSB* /dev/ttyACM*
```

- `/dev/ttyUSB0` means the USB-to-TTL adapter on the Mega's Serial1. This is the default, so use it if you can.
- `/dev/ttyACM0` means the Mega is plugged in directly by its own USB cable. This resets the Mega every time the port opens unless the 10 µF capacitor is fitted between RESET and GND.

Do a quick test with no model, then the real run:

```bash
cd ~/sundock-code
rpicam-still -o ~/sundock/queue/t3.jpg -t 2000
python3 sundock_classify.py --backend dummy --port /dev/ttyUSB0 --no-shutdown

rpicam-still -o ~/sundock/queue/t4.jpg -t 2000
python3 sundock_classify.py --backend opencv --port /dev/ttyUSB0 --no-shutdown
```

If you're using the direct USB cable, swap in `/dev/ttyACM0`. The Mega's Serial Monitor should show `LABEL:...` lines and then `DONE`, and the Mega opens its relay about 30 s later. If the script prints `WARNING serial not available`, check the port name and that you rebooted after the `usermod` step.

## 7. Optional: run automatically at every boot

`install_autorun.sh` works on the Pi as long as you give it two arguments. Its default backend is `jetson`, so you **must** pass `opencv`:

```bash
cd ~/sundock-code
./install_autorun.sh opencv /dev/ttyUSB0
```

It runs as whatever user you're logged in as and uses `/home/<you>/sundock`, so nothing in it is tied to the Jetson. Here's what it does:

- copies `sundock_classify.py` to `~/sundock/`. If you edit the script later, rerun the installer or copy the file there again.
- adds you to `dialout` and lets the script run `shutdown` without a password.
- installs and enables `sundock-run.service`. At every boot, this labels whatever is in `~/sundock/queue`, sends the labels to the Mega and then powers the Pi off.
- creates `~/sundock/NO_SHUTDOWN` so the Pi stays on while you're testing.

Nothing in the service takes photos, so put an image in `~/sundock/queue` before booting. You can use `rpicam-still` as in step 4 and then reboot to test it. The log is in `~/sundock/run.log`.

**For the real demo**, delete the dev-mode file so the Pi powers itself off after the run:

```bash
rm ~/sundock/NO_SHUTDOWN
```

To turn autorun off again:

```bash
sudo systemctl disable sundock-run.service
```

---

## If you use SSH from the Mac on the same hotspot instead

Everything above is the same. The only differences are how you get a shell and how files move.

1. **Put the Mac on the same iPhone hotspot as the Pi.** SSH only works when both are on the same network. Connect works from anywhere, so this is the main difference.
2. **Open a shell from Mac Terminal**:
   ```bash
   ssh sundock@sundock.local
   ```
   If `sundock.local` isn't found, use the Pi's IP address instead. On an iPhone hotspot it looks like `172.20.10.x`. To find it, run `hostname -I` in Connect's shell, or check the hotspot's connected devices. Then run `ssh sundock@172.20.10.x`.
   The first time, type `yes` to trust the Pi. Type `exit` to leave.
3. **Copying files is easier.** Use `scp` (step 2, Option A) in both directions. Run it in a Mac Terminal window that is **not** logged into the Pi.
4. **If the Pi doesn't appear on the hotspot at all**, turn on **Maximize Compatibility** on the iPhone (Settings → Personal Hotspot). Keep that screen open while the Pi connects, because iPhone hotspots go to sleep when nothing is connected.

To keep working on the Pi when you're not on the hotspot, use Connect. To copy files quickly while you're sitting next to it, use SSH.
