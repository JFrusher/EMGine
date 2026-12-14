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

## Demo flow

1. Source `Emulated`, press **Connect / Start**.
2. **Capture Rest && Max Squeeze** (emulator plays the presenter; with real hardware follow the prompts).
3. Emulator tab: squeeze A / B (Proportional, Ramp, Pulse), Co-Contraction, Motion artifact, Auto demo.
4. Filters tab: switch High-pass / Notch / Band-pass / Smoothing off and watch the traces. Set emulator hum to 60 Hz with the notch at 50 Hz to show a mismatch.
5. Pause freezes the view only; processing continues. Record writes `recordings/*.csv` + `.json` (events). Source `Replay CSV` plays one back.

## Control rules

- Squeeze = activation above the squeeze threshold (hysteresis + debounce).
- Co-contraction = both muscles above the co-contraction threshold within the window. It toggles a grip lock.
- Mapping `Agonist / Antagonist`: A closes, B opens, speed proportional. `Trigger / Hold`: a burst closes or opens fully and holds.
- Wrist swings with A minus B. The strip under the hand names the active rule.

## BLE hardware

Pick `Bluetooth LE`, edit `configs/ble_default.json` (or a `.yaml`) to match the firmware packet, press Scan, choose the device, Connect.
Fields: `characteristic_uuid`, `service_uuid` (scan filter), `sample_rate_hz`, `encoding` (binary|ascii), `dtype`, `endianness`, `header_bytes`, `scale_mv`, `offset_counts`.
Binary packet: `[header][chA, chB] x k`. If connect fails or a packet is malformed, the banner shows the error; the app does not silently switch source.

## Layout

`emgine/dsp.py` pipeline - `control.py` controller - `calibration.py` - `sources/` emulated, BLE, replay - `recorder.py` - `render.py`, `scopes.py`, `ui.py` GUI.
Tests: `python -m pytest`.
