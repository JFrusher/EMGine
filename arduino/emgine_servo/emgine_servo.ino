// EMGine servo board: Uno/Nano + 2 hobby servos.
// Receives "G<0-100>,R<0-100>,V<0-100>\n" at 115200 baud: G = grip (100 = closed), R = wrist rotation (50 = neutral),
// V = grasp force fed back as vibration (0 = off). Drive the vibration motor through a transistor + flyback diode, never from the pin.
// Link loss: servos hold their last position, the vibration motor stops. Tune the endpoints to your linkage before connecting a hand.
#include <Servo.h>

const int GRIP_PIN = 9, ROT_PIN = 10, VIB_PIN = 11;  // VIB_PIN must be PWM-capable
const unsigned long LINK_TIMEOUT_MS = 500;
const int GRIP_OPEN = 0, GRIP_CLOSED = 150;  // servo degrees
const int ROT_MIN = 20, ROT_MAX = 160;       // servo degrees

Servo grip, rot;
char buf[24];
byte n = 0;
unsigned long lastOk = 0;

void apply() {
  int g, r, v;
  if (sscanf(buf, "G%d,R%d,V%d", &g, &r, &v) == 3 && g >= 0 && g <= 100 && r >= 0 && r <= 100 && v >= 0 && v <= 100) {
    lastOk = millis();
    analogWrite(VIB_PIN, map(v, 0, 100, 0, 255));
    grip.write(map(g, 0, 100, GRIP_OPEN, GRIP_CLOSED));
    rot.write(map(r, 0, 100, ROT_MIN, ROT_MAX));
  }  // malformed lines are ignored
}

void setup() {
  Serial.begin(115200);
  grip.attach(GRIP_PIN);
  rot.attach(ROT_PIN);
  pinMode(VIB_PIN, OUTPUT);
  grip.write(GRIP_OPEN);
  rot.write((ROT_MIN + ROT_MAX) / 2);
}

void loop() {
  if (millis() - lastOk > LINK_TIMEOUT_MS) analogWrite(VIB_PIN, 0);
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n') { buf[n] = 0; apply(); n = 0; }
    else if (n < sizeof(buf) - 1) buf[n++] = c;
    else n = 0;
  }
}
