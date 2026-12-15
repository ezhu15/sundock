# SunDock live demo: wiring and test checklist

Sketch: `sundock_tier1_demo.ino` (this folder). Jetson side: `../jetson/sundock_classify.py`.

## What the demo shows

The Mega is tier 1. It is always on, counts motion from the PIR into a queue, and decides when to power the Jetson. The pot stands in for battery charge, and a button (or `s` on the laptop) flips the sky between sunny (solar surplus) and cloudy (no surplus). The same queue and battery give a different answer: with sun the Jetson wakes at 40 % battery, with clouds it needs 70 %. When the Jetson wakes, it classifies the queue, sends one `LABEL:` line per image and `DONE`, then halts itself; the Mega waits 30 s and cuts the power.

## Parts

On hand: Arduino Mega, Jetson TX1 dev kit (its onboard camera is what the Jetson script uses, so the Pi camera is not needed for this).

Still needed (lab kit or about $25 online):

| Part | Notes |
|---|---|
| HC-SR501 PIR | 5 V, has its own sensitivity and hold-time pots |
| 1-channel 5 V relay module, 10 A contacts | most are active-low (see step 3) |
| 10 k potentiometer | battery % knob |
| Pushbutton | wake / sun button |
| LED + 1 k resistor | Jetson-power indicator |
| USB-TTL adapter, 5 V logic (CP2102 or FT232) | recommended Jetson link; skip if you use the USB fallback |
| 12 V supply (bench supply, 12 V wall adapter or the LiFePO4) | feeds the Jetson through the relay |
| Inline fuse holder, 3 A fuse | in the 12 V line |
| Barrel pigtail that fits the TX1 jack | check the plug size against the TX1 manual before buying |
| Breadboard, jumpers | |

The TX1 dev kit takes 5.5 to 19.6 V, so switch the 12 V line straight into its barrel jack. Do not put it behind the 5 V buck from the parts list.

## Wiring

| From | To |
|---|---|
| PIR VCC / GND / OUT | Mega 5V / GND / pin 2 |
| Pot outer legs | Mega 5V and GND |
| Pot wiper | Mega A0 |
| Button | Mega pin 4 and GND (internal pull-up, no resistor) |
| Relay VCC / GND / IN | Mega 5V / GND / pin 7 |
| Pin 8 → 1 k → LED anode | LED cathode to GND |
| 12 V + → fuse → relay COM | relay NO → TX1 barrel + |
| 12 V − | TX1 barrel −, and Mega GND |
| USB-TTL adapter TX / RX / GND | Mega pin 19 (RX1) / pin 18 (TX1) / GND |
| USB-TTL adapter USB | Jetson USB-A port (Jetson sees `/dev/ttyUSB0`) |
| Mega USB | Presenter's laptop (power + live log) |

Built-in LED 13 shows the sky: on = sunny, off = cloudy.

USB fallback (no adapter): set `#define JETSON_ON_USB 1`, plug the Jetson into the Mega's USB (Jetson sees `/dev/ttyACM0`), power the Mega from a 7 to 12 V supply on its barrel jack, and put a 10 µF capacitor from RESET to GND (minus leg to GND) so the Jetson opening the port does not reset the Mega. Pull the cap out to upload a sketch. In this mode the laptop cannot show the log, so the LEDs are your only display.

## Test, one step at a time

Do these in order. Each one takes a few minutes and isolates one thing.

1. **TX1 powers up by itself.** Plug the 12 V supply straight into the TX1 (no relay). Does it boot without pressing the power button? If it waits for the button, find the auto-power-on option in the TX1 carrier manual, or wire a second relay channel or an optocoupler across the power-button pins. This is the riskiest item, so test it first.
2. **Upload and read the log.** Upload the sketch, open the Serial Monitor at 115200 with "Newline". You should see the banner and a status line every 10 s (one demo hour). Type `?` for status.
3. **Relay polarity.** With nothing on the relay contacts, the relay must stay off at reset. If it clicks on at reset and off on wake, set `RELAY_ACTIVE_LOW = false`.
4. **Pot.** Turn it and type `?`. Battery should run 0 to 100 %.
5. **PIR.** Wait 20 s after reset for warm-up, wave a hand: `PIR +1 queue 1`. Turn the PIR's hold-time pot to minimum. If it double counts, raise `PIR_LOCKOUT_MS`.
6. **Button.** Hold 1 s: LED 13 toggles and the log says SUNNY or CLOUDY. Short press: a `wake check:` line explains the decision.
7. **Wake rule without the Jetson.** Queue 3 with the PIR or `m`. Sunny, pot at 50 %: short press → WAKE, relay and LED on. Type `d` to fake DONE: 30 s later `JETSON OFF (done)`. Then cloudy, pot at 50 %: short press → STAY ASLEEP (bar 70 %). Pot to 80 %: WAKE.
8. **Jetson link, dummy model.** On the Jetson run `python3 sundock_classify.py --backend dummy --port /dev/ttyUSB0` (power the Jetson directly for this). The Mega log should show `label:` lines, then the 30 s grace and power off. If nothing arrives, swap the TX and RX wires.
9. **Whole loop.** Jetson on the relay, autorun service installed (`install_autorun.sh`). Queue a few, press the button: boot, labels, DONE, Jetson halts, relay opens 30 s later. Time it so you know how long the demo takes.
10. **Safety nets.** During a session turn the pot below 25 %: the Mega sends STOP and cuts power 45 s later. Unplug the link mid-session: the 10 minute cap cuts power. Use a dummy run for this, not one where the Jetson is writing files.

## Demo script (about 3 minutes plus Jetson boot)

1. Reset, wait for PIR warm-up. Wave at the PIR three or four times; the queue climbs.
2. Cloudy, pot at 50 %: press the button. "Battery is below the no-surplus bar, so the Jetson stays asleep."
3. Sunny: press again. "With a surplus the bar drops to 40 %, so it wakes." The relay clicks and the Jetson boots.
4. Labels scroll in the log, then DONE, then the Jetson halts and the Mega cuts power.
5. Optional: let the clock run (`t`, 1 hour = 10 s) to show it waking on its own inside the 10:00 to 16:00 window.

## Settings worth knowing

All at the top of the sketch: `RELAY_ACTIVE_LOW`, `JETSON_ON_USB`, `MS_PER_DEMO_HOUR`, `START_HOUR`, the wake-rule numbers (same as the Wokwi sim), `SHUTDOWN_GRACE_S` (30 s), `SESSION_CAP_S` (10 min). Laptop commands: `w` wake check, `f` force wake, `s` sun toggle, `m` add motion, `d` fake DONE, `t` / `r` demo or real time, `h11` set the clock to 11:00, `?` status.
