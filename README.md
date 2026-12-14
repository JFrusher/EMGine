# EMGine

Live demo of myoelectric control: dual-channel dry sEMG (emulated or BLE) goes through a
4-stage DSP pipeline, a controller classifies single-muscle squeezes and co-contraction,
and a prosthetic hand view responds. Scopes show every stage live.

## Run

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m emgine
```

Python 3.11+. Tested headless with `QT_QPA_PLATFORM=offscreen`. Linux may need `libegl1`.

## Demo gallery

Regenerate with `QT_QPA_PLATFORM=offscreen python demo/make_gifs.py` (drives the real window headless).

**Overview** - emulated sEMG in, filtered, controlling the hand and wrist
![overview](docs/gifs/01_overview.gif)

**Calibration** - rest and max squeeze per muscle
![calibration](docs/gifs/07_calibration.gif)

**Proportional control** - squeeze strength sets hand speed
![proportional](docs/gifs/02_proportional_control.gif)

**Co-contraction mode switch** - hand open/close <-> wrist rotation
![mode switch](docs/gifs/03_co_contraction_mode_switch.gif)

**Filter stages** - toggle each stage live and watch what breaks
![filters](docs/gifs/04_filter_stages.gif)

**Motion artifact rejection** - filters on versus off
![artifact](docs/gifs/05_artifact_rejection.gif)

**Stage inspector** - one stage at a time
![inspector](docs/gifs/06_stage_inspector.gif)

## Demo flow

1. Source `Emulated`, press **Connect / Start**.
2. **Capture Rest && Max Squeeze** (emulator plays the presenter; with real hardware follow the prompts).
3. Emulator tab: squeeze A / B (Proportional, Ramp, Pulse), Co-Contraction, Motion artifact, Auto demo.
4. Filters tab: switch High-pass / Notch / Band-pass / Smoothing off and watch the traces. Set emulator hum to 60 Hz with the notch at 50 Hz to show a mismatch.
5. Pause freezes the view only; processing continues. Record writes `recordings/*.csv` + `.json` (events). Source `Replay CSV` plays one back.

## Control rules

Standard two-site, velocity-proportional scheme with co-contraction mode switching:

- Muscle A closes the hand, Muscle B opens it. Speed is proportional to squeeze strength.
- Co-contraction (both muscles above the threshold within the window) switches to wrist rotation. A pronates, B supinates.
- Co-contraction again switches back to hand open/close. Nothing moves during the co-contraction itself.
- Squeeze detection uses hysteresis and debounce. The strip under the hand names the active rule.

## Physical output (Arduino)

1. Flash `arduino/emgine_servo/emgine_servo.ino` to an Uno/Nano. Servos: grip on pin 9, wrist rotation on pin 10. Tune the angle constants at the top to your linkage first.
2. In the Control tab pick the serial port and tick **Send to servo board**. The app sends `G<0-100>,R<0-100>\n` at about 30 Hz (G = grip, 100 closed; R = rotation, 50 neutral).
3. If the link drops the servos hold their last position. Errors untick the box and show in the banner.

## BLE hardware

Pick `Bluetooth LE`, edit `configs/ble_default.json` (or a `.yaml`) to match the firmware packet, press Scan, choose the device, Connect.
Fields: `characteristic_uuid`, `service_uuid` (scan filter), `sample_rate_hz`, `encoding` (binary|ascii), `dtype`, `endianness`, `header_bytes`, `scale_mv`, `offset_counts`.
Binary packet: `[header][chA, chB] x k`. If connect fails or a packet is malformed, the banner shows the error; the app does not silently switch source.

## Layout

`emgine/dsp.py` pipeline - `control.py` controller - `calibration.py` - `sources/` emulated, BLE, replay - `recorder.py` - `output.py` + `arduino/` - `render.py`, `scopes.py`, `ui.py` GUI.
Tests: `python -m pytest`.
