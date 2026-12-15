# Build a real two-channel sensor (about 30 GBP)

**Status: untested here.** The BLE packet decoding is unit tested; this wiring and sketch have never been run on hardware. Treat it as a starting point.

## Parts

- 2 x MyoWare 2.0 muscle sensor (or any EMG board with a **raw, unrectified** output) and 2 x its power shield / cable shield if you use cables.
- 1 x ESP32 dev board (3.3 V, 12-bit ADC, BLE).
- 6 x snap-on gel electrodes (3 per sensor: two over the muscle belly, one reference on a bony spot), or the MyoWare dry-electrode pads.
- A phone power bank. **Run from a battery or power bank, never from a laptop USB port that is also connected to mains, when electrodes are on a person.**

## Wiring

| MyoWare | ESP32 |
|---|---|
| +Vs (A and B) | 3V3 |
| GND (A and B) | GND |
| **RAW** (A) | GPIO 34 |
| **RAW** (B) | GPIO 35 |

Use the **RAW** pin, not ENV: the app does its own rectifying and smoothing, and ENV is already smoothed. RAW idles at about Vs/2, which reads about 2048 on the 12-bit ADC (the config subtracts it).

## Firmware (ESP32 Arduino core)

Samples both channels at 1 kHz and notifies 40 frames per BLE packet (`header: uint32 counter` then `uint16 chA, chB` pairs, little endian), matching `configs/ble_esp32_myoware.json`.

```cpp
#include <BLEDevice.h>
#include <BLEServer.h>
#include <BLEUtils.h>
#include <BLE2902.h>

const int PIN_A = 34, PIN_B = 35, FRAMES = 40;  // 1 kHz -> 25 packets per second
BLECharacteristic *tx;
uint8_t pkt[4 + FRAMES * 4];
uint32_t counter = 0;
int n = 0;
unsigned long next = 0;

void setup() {
  BLEDevice::init("EMGine-sensor");
  BLEDevice::setMTU(185);
  BLEServer *srv = BLEDevice::createServer();
  BLEService *svc = srv->createService("6e400001-b5a0-f393-e0a9-e50e24dcca9e");
  tx = svc->createCharacteristic("6e400003-b5a0-f393-e0a9-e50e24dcca9e", BLECharacteristic::PROPERTY_NOTIFY);
  tx->addDescriptor(new BLE2902());
  svc->start();
  BLEAdvertising *adv = BLEDevice::getAdvertising();
  adv->addServiceUUID("6e400001-b5a0-f393-e0a9-e50e24dcca9e");
  adv->start();
  next = micros();
}

void loop() {
  if ((long)(micros() - next) < 0) return;
  next += 1000;
  uint16_t a = analogRead(PIN_A), b = analogRead(PIN_B);
  memcpy(pkt + 4 + n * 4, &a, 2);
  memcpy(pkt + 4 + n * 4 + 2, &b, 2);
  if (++n == FRAMES) {
    memcpy(pkt, &counter, 4);
    counter += FRAMES;
    tx->setValue(pkt, sizeof(pkt));
    tx->notify();
    n = 0;
  }
}
```

## Use it

1. Skin: clean with an alcohol wipe, let it dry. Electrodes on the forearm: sensor A over the flexor side (palm side), sensor B over the extensor side (back of the forearm), each pair along the muscle, reference on the elbow bone.
2. In the app: source **Bluetooth LE**, protocol file `configs/ble_esp32_myoware.json`, **Scan**, pick `EMGine-sensor`, **Connect / Start**.
3. **Capture Rest & Max Squeeze** and follow the prompts. Calibration is required: `scale_mv` in the config is only a display scale until you do.
4. Check the filters with the **Signal Lab**: the raw spectrum should show a muscle band (20-450 Hz) when you squeeze, and a hum spike you can notch out. If the band is flat while you squeeze, the electrodes are not making contact.

## Known limits

- BLE throughput at 1 kHz x 2 channels is near what a phone-class link sustains; if packets drop, lower the rate in both the sketch and `sample_rate_hz`.
- The ESP32 ADC is non-linear near the rails and noisy; the demo copes because every channel is calibrated to its own rest and peak.
