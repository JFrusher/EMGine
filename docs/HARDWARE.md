# Hardware

Neither path below has been tested on real hardware.

## Real sensor

A parts list, wiring, ESP32 sketch and BLE config for a two-channel MyoWare build: [BUILD_SENSOR.md](BUILD_SENSOR.md).

## BLE input

Pick `Bluetooth LE`, edit `configs/ble_default.json` (or a `.yaml`) to match the firmware packet, press Scan, choose the device, Connect.

Fields: `characteristic_uuid`, `service_uuid` (scan filter), `sample_rate_hz`, `encoding` (binary|ascii), `dtype`, `endianness`, `header_bytes`, `scale_mv`, `offset_counts`.

Binary packet: `[header][chA, chB] x k`. If connect fails or a packet is malformed, the banner shows the error; the app does not silently switch source.

## Physical output (Arduino)

1. Flash `arduino/emgine_servo/emgine_servo.ino` to an Uno/Nano. Servos: grip on pin 9, wrist rotation on pin 10. Tune the angle constants at the top to your linkage first.
2. In the Control tab pick the serial port and tick Send to servo board. The app sends `G<0-100>,R<0-100>,V<0-100>\n` at about 30 Hz:
   - `G` grip, 100 = closed
   - `R` rotation, 50 = neutral
   - `V` grasp force from the challenges, as vibration. Drive the motor on pin 11 through a transistor and flyback diode.
3. If the link drops the servos hold their last position and the vibration motor stops. Errors untick the box and show in the banner.
