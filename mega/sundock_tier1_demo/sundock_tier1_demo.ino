// SunDock tier 1: live demo on a real Arduino Mega
//
// Ported from wokwi/sundock_tier1_baltimore.ino. Same batch wake rule,
// but every input is live so the presenter can drive it:
//
//   PIR on pin 2        each motion adds one snapshot to the queue
//   Pot on A0           battery charge, 0-100 %, read live
//   Button on pin 4     short press: check the wake rule now (skips the
//                       time window, gap and queue minimum, but still
//                       applies the battery bar, so a "no" is shown too)
//                       hold 1 s: toggle sunny / cloudy (solar surplus)
//   Built-in LED 13     on = sunny (surplus), off = cloudy
//   Relay on pin 7      Jetson power
//   LED on pin 8        mirrors the relay
//   Jetson link         see JETSON_ON_USB below
//   Pin 6 (optional)    Jetson "done" GPIO, if the serial link is not used
//
// Jetson handshake (text lines, 115200 baud). This matches
// demo/jetson/sundock_classify.py:
//   Jetson -> Mega   LABEL:<name>   one per processed snapshot
//   Jetson -> Mega   DONE           finished; Jetson then shuts itself down
//   Mega -> Jetson   QUEUE:<n>, STOP  optional hints, safe to ignore
// After DONE the Mega waits SHUTDOWN_GRACE_S (30 s) so the Jetson can
// halt cleanly, then cuts the relay. If DONE never comes, the session cap
// (10 min) cuts the relay anyway.
//
// Two ways to wire the link:
//   JETSON_ON_USB 0 (recommended): Jetson USB -> USB-TTL adapter (5 V
//     logic) -> Mega Serial1 (adapter TX -> pin 19 RX1, adapter RX ->
//     pin 18 TX1, GND -> GND). Jetson sees /dev/ttyUSB0. The Mega's own
//     USB stays on the presenter's laptop for the live log and commands,
//     and the Jetson opening its port cannot reset the Mega.
//   JETSON_ON_USB 1 (no extra parts): Jetson USB -> Mega USB. Jetson sees
//     /dev/ttyACM0. The laptop cannot watch the log, and you must add a
//     10 uF cap from RESET to GND on the Mega (remove it to upload) or the
//     Jetson resets the Mega when it opens the port.
//
// Serial monitor commands (laptop on the Mega's USB, 115200, newline):
//   w  wake check now (same as a short button press)
//   f  force wake, ignoring every rule
//   s  toggle sunny / cloudy
//   m  add one motion event (same as the PIR)
//   d  pretend the Jetson sent DONE (test without a Jetson)
//   t  demo time (1 hour = 10 s)       r  real time
//   h<N>  set clock to hour N, e.g. h11
//   ?  status line

// ---------- pins ----------
const uint8_t PIN_PIR = 2;
const uint8_t PIN_BUTTON = 4;      // to GND, uses the internal pull-up
const uint8_t PIN_DONE_GPIO = 6;   // Jetson 3.3 V GPIO, HIGH = done
const uint8_t PIN_RELAY = 7;
const uint8_t PIN_LED = 8;
const uint8_t PIN_SUN_LED = LED_BUILTIN;
const uint8_t PIN_POT_BATTERY = A0;

// Most cheap relay modules switch ON when IN is pulled LOW.
// Set false if yours clicks on with IN HIGH (see the checklist, step 3).
const bool RELAY_ACTIVE_LOW = true;
// Set true to also accept the GPIO "done" line on pin 6
const bool USE_DONE_GPIO = false;

#define JETSON_ON_USB 0
#if JETSON_ON_USB
#define JETSON Serial
#else
#define JETSON Serial1
#endif
const unsigned long JETSON_BAUD = 115200UL;

// ---------- clock ----------
const unsigned long MS_PER_DEMO_HOUR = 10000UL;  // demo time: 1 h = 10 s
const unsigned long MS_PER_REAL_HOUR = 3600000UL;
const uint8_t START_HOUR = 9;                     // clock starts at 09:00

// ---------- wake rule (same as the Wokwi sim) ----------
const uint8_t WAKE_START_HOUR = 10;
const uint8_t WAKE_END_HOUR = 16;
const uint8_t CLOUDY_FALLBACK_HOUR = 14;
const float BAR_SURPLUS_PCT = 40.0;
const float BAR_NO_SURPLUS_PCT = 70.0;
const float FLOOR_PCT = 25.0;
const uint8_t MAX_SESSIONS_PER_DAY = 2;
const uint16_t MIN_GAP_MIN = 180;        // clock minutes
const uint16_t MIN_QUEUE_TO_WAKE = 3;
const uint16_t QUEUE_MAX = 500;

// ---------- Jetson timing, real seconds (the Jetson is real) ----------
// The Jetson says nothing until its first LABEL (boot + model load can
// take a few minutes on a TX1), so the boot timeout equals the cap.
const unsigned long BOOT_TIMEOUT_S = 600;     // no word from Jetson by now: cut
const unsigned long SESSION_CAP_S = 600;      // whole session cap (10 min)
const unsigned long STOP_TIMEOUT_S = 45;      // after STOP, wait this for DONE
const unsigned long SHUTDOWN_GRACE_S = 30;    // after DONE, before cutting
const unsigned long QUEUE_RESEND_MS = 3000;

// ---------- PIR ----------
const unsigned long PIR_WARMUP_MS = 20000;    // HC-SR501 settles after power-up
const unsigned long PIR_LOCKOUT_MS = 3000;    // one event per 3 s at most

// ---------- state ----------
enum JetsonState { J_OFF, J_BOOTING, J_WORKING, J_STOPPING, J_GRACE };
JetsonState jetson = J_OFF;
const char* const STATE_NAMES[] = {"OFF", "BOOTING", "WORKING", "STOPPING", "SHUTTING DOWN"};

bool demoTime = true;
unsigned long clockMin = (unsigned long)START_HOUR * 60UL;  // minutes since day 0 00:00
unsigned long lastTickMs = 0;

bool sunny = true;
uint16_t queueLen = 0;
uint8_t sessionsToday = 0;
long lastSessionEndMin = -100000L;
unsigned long stateSinceMs = 0;
unsigned long sessionStartMs = 0;
unsigned long lastQueueSendMs = 0;
uint16_t sessionLabels = 0;
bool heardFromJetson = false;

bool lastPir = false;
unsigned long lastPirMs = 0;
bool buttonDown = false;
unsigned long buttonDownMs = 0;
bool buttonLongDone = false;

char jetLine[64];
uint8_t jetLen = 0;
char usbLine[16];
uint8_t usbLen = 0;

// ---------- helpers ----------
uint8_t clockHour() { return (clockMin / 60UL) % 24; }
uint8_t clockMinute() { return clockMin % 60; }

float batteryPct() {
  return analogRead(PIN_POT_BATTERY) / 1023.0 * 100.0;
}

void print2(uint8_t v) {
  if (v < 10) Serial.print('0');
  Serial.print(v);
}

void stamp() {
  Serial.print(F("day "));
  Serial.print(clockMin / 1440UL);
  Serial.print(' ');
  print2(clockHour());
  Serial.print(':');
  print2(clockMinute());
  Serial.print(F("  "));
}

void setRelay(bool on) {
  bool level = on ? !RELAY_ACTIVE_LOW : RELAY_ACTIVE_LOW;
  digitalWrite(PIN_RELAY, level ? HIGH : LOW);
  digitalWrite(PIN_LED, on ? HIGH : LOW);
}

void setState(JetsonState s) {
  jetson = s;
  stateSinceMs = millis();
}

unsigned long secsInState() { return (millis() - stateSinceMs) / 1000UL; }

void printStatus() {
  stamp();
  Serial.print(sunny ? F("SUNNY (surplus)") : F("CLOUDY (no surplus)"));
  Serial.print(F("  bat "));
  Serial.print(batteryPct(), 0);
  Serial.print(F("%  queue "));
  Serial.print(queueLen);
  Serial.print(F("  jetson "));
  Serial.print(STATE_NAMES[jetson]);
  Serial.print(F("  wakes today "));
  Serial.print(sessionsToday);
  Serial.print(F("  clock "));
  Serial.println(demoTime ? F("demo") : F("real"));
}

// ---------- queue ----------
void addSnapshot(const __FlashStringHelper* src) {
  if (queueLen >= QUEUE_MAX) {
    stamp();
    Serial.println(F("queue full, snapshot dropped"));
    return;
  }
  queueLen++;
  stamp();
  Serial.print(src);
  Serial.print(F(" +1  queue "));
  Serial.println(queueLen);
}

// ---------- sessions ----------
void startSession(const __FlashStringHelper* why) {
  stamp();
  Serial.print(F(">>> WAKE JETSON ("));
  Serial.print(why);
  Serial.print(F(")  bat "));
  Serial.print(batteryPct(), 0);
  Serial.print(F("%  queue "));
  Serial.println(queueLen);
  sessionsToday++;
  sessionLabels = 0;
  heardFromJetson = false;
  sessionStartMs = millis();
  lastQueueSendMs = 0;
  jetLen = 0;
  while (JETSON.available()) JETSON.read();  // drop boot noise
  setRelay(true);
  setState(J_BOOTING);
}

void requestStop(const __FlashStringHelper* why) {
  stamp();
  Serial.print(F("STOP sent to Jetson ("));
  Serial.print(why);
  Serial.println(')');
  JETSON.println(F("STOP"));
  setState(J_STOPPING);
}

void beginGrace() {
  stamp();
  Serial.print(F("Jetson DONE, "));
  Serial.print(sessionLabels);
  Serial.print(F(" labels. Cutting power in "));
  Serial.print(SHUTDOWN_GRACE_S);
  Serial.println(F(" s"));
  setState(J_GRACE);
}

void cutPower(const __FlashStringHelper* why) {
  setRelay(false);
  setState(J_OFF);
  lastSessionEndMin = (long)clockMin;
  stamp();
  Serial.print(F("<<< JETSON OFF ("));
  Serial.print(why);
  Serial.print(F(")  session "));
  Serial.print((millis() - sessionStartMs) / 1000UL);
  Serial.print(F(" s  queue left "));
  Serial.println(queueLen);
}

// The wake rule. manual = presenter asked, so skip window/gap/queue min.
void wakeCheck(bool manual) {
  if (jetson != J_OFF) {
    if (manual) {
      stamp();
      Serial.println(F("wake check: Jetson already on"));
    }
    return;
  }
  uint8_t h = clockHour();
  float pct = batteryPct();
  if (!manual) {
    if (h < WAKE_START_HOUR || h >= WAKE_END_HOUR) return;
    if (sessionsToday >= MAX_SESSIONS_PER_DAY) return;
    if ((long)clockMin - lastSessionEndMin < (long)MIN_GAP_MIN) return;
    if (queueLen < MIN_QUEUE_TO_WAKE) return;
    if (!sunny && (h < CLOUDY_FALLBACK_HOUR || sessionsToday > 0)) return;
  }
  float bar = sunny ? BAR_SURPLUS_PCT : BAR_NO_SURPLUS_PCT;
  if (bar < FLOOR_PCT) bar = FLOOR_PCT;
  if (manual) {
    stamp();
    Serial.print(F("wake check: "));
    Serial.print(sunny ? F("surplus, bar ") : F("no surplus, bar "));
    Serial.print(bar, 0);
    Serial.print(F("%, battery "));
    Serial.print(pct, 0);
    Serial.print(F("%, queue "));
    Serial.print(queueLen);
    Serial.print(F(" -> "));
    if (pct < bar) {
      Serial.println(F("STAY ASLEEP (battery below bar)"));
      return;
    }
    if (queueLen == 0) {
      Serial.println(F("STAY ASLEEP (nothing queued)"));
      return;
    }
    Serial.println(F("WAKE"));
    startSession(F("button"));
    return;
  }
  if (pct >= bar) {
    startSession(sunny ? F("sun surplus") : F("cloudy fallback"));
  }
}

// ---------- Jetson link ----------
void handleJetsonLine(char* line) {
  if (line[0] == 0) return;
  heardFromJetson = true;
  if (strncmp(line, "LABEL:", 6) == 0) {
    sessionLabels++;
    if (queueLen > 0) queueLen--;
    stamp();
    Serial.print(F("  label: "));
    Serial.print(line + 6);
    Serial.print(F("  queue "));
    Serial.println(queueLen);
    if (jetson == J_BOOTING) setState(J_WORKING);
  } else if (strcmp(line, "DONE") == 0) {
    if (jetson == J_BOOTING || jetson == J_WORKING || jetson == J_STOPPING) {
      beginGrace();
    }
  } else {
    // anything else (HELLO, logs) counts as "booted"
    stamp();
    Serial.print(F("  jetson: "));
    Serial.println(line);
    if (jetson == J_BOOTING) setState(J_WORKING);
  }
}

void readJetson() {
  while (JETSON.available()) {
    char c = JETSON.read();
    if (c == '\r') continue;
    if (c == '\n') {
      jetLine[jetLen] = 0;
      if (jetson != J_OFF) handleJetsonLine(jetLine);
      jetLen = 0;
    } else if (jetLen < sizeof(jetLine) - 1) {
      jetLine[jetLen++] = c;
    }
  }
}

void stepJetson() {
  if (jetson == J_OFF) return;
  float pct = batteryPct();
  unsigned long sessionS = (millis() - sessionStartMs) / 1000UL;

  // Keep telling the Jetson how much work there is until it answers
  if ((jetson == J_BOOTING || jetson == J_WORKING) && !heardFromJetson &&
      millis() - lastQueueSendMs >= QUEUE_RESEND_MS) {
    lastQueueSendMs = millis();
    JETSON.print(F("QUEUE:"));
    JETSON.println(queueLen);
  }

  if (USE_DONE_GPIO && digitalRead(PIN_DONE_GPIO) == HIGH &&
      (jetson == J_WORKING || jetson == J_STOPPING ||
       (jetson == J_BOOTING && secsInState() > 5))) {
    beginGrace();
    return;
  }

  switch (jetson) {
    case J_BOOTING:
      if (secsInState() >= BOOT_TIMEOUT_S) cutPower(F("no answer, boot timeout"));
      else if (pct < FLOOR_PCT) cutPower(F("battery floor during boot"));
      break;
    case J_WORKING:
      if (pct < FLOOR_PCT) requestStop(F("battery floor"));
      else if (sessionS >= SESSION_CAP_S) requestStop(F("time cap"));
      break;
    case J_STOPPING:
      if (secsInState() >= STOP_TIMEOUT_S) cutPower(F("no DONE after STOP"));
      break;
    case J_GRACE:
      if (secsInState() >= SHUTDOWN_GRACE_S) cutPower(F("done"));
      break;
    default:
      break;
  }
}

// ---------- inputs ----------
void readPir() {
  bool pir = digitalRead(PIN_PIR) == HIGH;
  if (pir && !lastPir && millis() > PIR_WARMUP_MS &&
      millis() - lastPirMs >= PIR_LOCKOUT_MS) {
    lastPirMs = millis();
    addSnapshot(F("PIR"));
  }
  lastPir = pir;
}

void toggleSun() {
  sunny = !sunny;
  digitalWrite(PIN_SUN_LED, sunny ? HIGH : LOW);
  stamp();
  Serial.println(sunny ? F("now SUNNY (solar surplus)") : F("now CLOUDY (no surplus)"));
}

void readButton() {
  bool down = digitalRead(PIN_BUTTON) == LOW;
  unsigned long now = millis();
  if (down && !buttonDown) {
    buttonDownMs = now;
    buttonLongDone = false;
  }
  if (down && !buttonLongDone && now - buttonDownMs >= 1000) {
    buttonLongDone = true;
    toggleSun();
  }
  if (!down && buttonDown && !buttonLongDone && now - buttonDownMs >= 30) {
    wakeCheck(true);
  }
  buttonDown = down;
}

void handleUsbLine(char* line) {
  switch (line[0]) {
    case 'w': wakeCheck(true); break;
    case 'f':
      if (jetson == J_OFF) startSession(F("forced"));
      break;
    case 's': toggleSun(); break;
    case 'm': addSnapshot(F("manual motion")); break;
    case 'd':
      if (jetson != J_OFF && jetson != J_GRACE) {
        while (queueLen > 0) { queueLen--; sessionLabels++; }
        beginGrace();
      }
      break;
    case 't': demoTime = true; Serial.println(F("demo time: 1 h = 10 s")); break;
    case 'r': demoTime = false; Serial.println(F("real time")); break;
    case 'h': {
      int h = atoi(line + 1);
      if (h >= 0 && h < 24) {
        clockMin = (clockMin / 1440UL) * 1440UL + (unsigned long)h * 60UL;
        printStatus();
      }
      break;
    }
    case '?': printStatus(); break;
    default: break;
  }
}

void readUsb() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\r') continue;
    if (c == '\n') {
      usbLine[usbLen] = 0;
      handleUsbLine(usbLine);
      usbLen = 0;
    } else if (usbLen < sizeof(usbLine) - 1) {
      usbLine[usbLen++] = c;
    }
  }
}

// ---------- clock ----------
void stepClock() {
  unsigned long msPerMin = (demoTime ? MS_PER_DEMO_HOUR : MS_PER_REAL_HOUR) / 60UL;
  if (millis() - lastTickMs < msPerMin) return;
  lastTickMs += msPerMin;
  if (millis() - lastTickMs > msPerMin * 5) lastTickMs = millis();  // after a mode switch
  clockMin++;
  if (clockMin % 1440UL == 0) {
    sessionsToday = 0;
    stamp();
    Serial.println(F("new day"));
  }
  if (clockMinute() == 0) printStatus();
  wakeCheck(false);
}

void setup() {
  Serial.begin(115200);
#if !JETSON_ON_USB
  JETSON.begin(JETSON_BAUD);
#endif
  pinMode(PIN_PIR, INPUT);
  pinMode(PIN_BUTTON, INPUT_PULLUP);
  pinMode(PIN_DONE_GPIO, INPUT);  // add a 10k pull-down if used
  // Set the relay level before making the pin an output, so an
  // active-low relay does not click on for a moment at reset
  setRelay(false);
  pinMode(PIN_RELAY, OUTPUT);
  pinMode(PIN_LED, OUTPUT);
  pinMode(PIN_SUN_LED, OUTPUT);
  setRelay(false);
  digitalWrite(PIN_SUN_LED, sunny ? HIGH : LOW);
  lastTickMs = millis();
  Serial.println(F("SunDock tier 1 live demo. Type ? for status."));
  Serial.println(F("PIR warming up for 20 s..."));
  printStatus();
}

void loop() {
#if !JETSON_ON_USB
  readUsb();  // on USB mode the Jetson owns that port
#endif
  readButton();
  readPir();
  readJetson();
  stepJetson();
  stepClock();
}
