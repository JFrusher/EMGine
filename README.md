# EMGine

Live demo of myoelectric control: dual-channel dry sEMG (emulated or BLE) goes through a
4-stage DSP pipeline, a controller classifies single-muscle squeezes and co-contraction,
and a prosthetic hand view responds. Scopes show every stage live.

![overview](docs/gifs/01_overview.gif)

## What it does

| Feature | Where | Demo |
|---|---|---|
| Emulated, Manual (keys), BLE and Replay sources | Source box | 10 |
| 4-stage causal DSP with live per-stage scopes and toggles | Filters tab | 04, 05, 06 |
| Calibration (rest and max squeeze) | Calibrate | 07 |
| Velocity-proportional control and co-contraction mode switch | hand view | 02, 03 |
| Kids / General / Engineer views, grasp challenges | Audience box | 08 |
| Signal Lab: spectra, waterfall, filter designer, sweep Bode, graphic EQ | Signal Lab button | 09 |
| Arduino servo and vibration output | Control tab | none (needs hardware) |
| Recording (CSV and JSON) and replay | Record, Replay source | none |

## Run

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m emgine
```

Python 3.11+. Tested headless with `QT_QPA_PLATFORM=offscreen`. Linux may need `libegl1`.

Options: `--kiosk` (unattended exhibit: fullscreen, kids view, manual source, grasp challenges, Esc quits) and `--text-scale 1.5` (bigger interface text; plot labels keep their size).
Desktop build with PyInstaller: `packaging/build.sh` (untested, builds for the OS it runs on).

## No electrodes needed: keyboard and buttons

Every key works whatever has focus, except while you type in a text field.

| Source | A | B | C | X |
|---|---|---|---|---|
| Manual | hold = squeeze muscle A | hold = squeeze B | hold = both (co-contraction) | - |
| Emulated | A squeeze (style from the Emulator tab) | B squeeze | co-contraction | motion artifact |

On Manual, activation builds in about 0.12 s and fades in about 0.25 s, so a tap is a short rounded burst and a hold is a sustained squeeze whose effort ripples slowly between 80 and 100 % of the strength setting. The strength slider sets how hard. Pressing A/B/C on Emulated seeds a scripted gesture with its own natural build and fall, at any moment, so you can drive the whole demo by hand. The default calibration matches the synthetic signal, so no calibration is needed.

## Audiences

The Audience box changes what the screen shows: Kids (big hand, plain captions, grasp challenges), General (adds the live scopes, metric cards and the emulator tab) and Engineer (everything: log, recording, calibration, filter controls, Signal Lab).

## Grasp challenges

Tick Grasp challenges (on by default for Kids). A ball, an egg and a cup of water appear in the hand. The fingers stop at the object; squeezing further is force, shown on the bar (green = the right squeeze). Hold the force inside the green zone to win: the egg breaks if you squeeze too hard, and the cup also needs the wrist twisted (co-contract to switch mode). The grasp force is sent to the board as vibration feedback.

## Signal Lab

Signal Lab (Engineer view) opens a second window that shows what each filter does, live. Input: the live EMG, a demo EMG, a log sweep or white noise.

- Stage spectra: live spectrum after every stage with a plain-language explanation. Watch the 50 Hz hum spike vanish at the notch, and rectifying fold the energy down to the envelope.
- Waterfall: scrolling spectrogram of a chosen stage.
- Filter designer: the response of the whole chain, with draggable cutoff lines (they retune the live demo too), spectrum before and after, and a measured muscle-to-controller delay.
- Sweep (Bode): a 1 mV sine sweeps 8-480 Hz; the real measured output after each stage appears as dots on top of the textbook curves, so the filters draw their own Bode plot.
- Graphic EQ: ten sliders in front of the pipeline. Pull the muscle band down and the envelope goes flat. Display only; it does not drive the hand.

## Replaying public recordings

Source Replay file... plays an EMGine CSV or a Ninapro-style `.mat` (variable `emg`, samples x channels, rate from `frequency`). Pick the two channels in the Ch A / Ch B boxes. Replays are calibrated automatically from their own rest and peak levels (10th and 99th percentile of the envelope). Amplitudes are assumed to be mV; only the ratio matters after calibration. Only tested with a synthetic `.mat`, not with real Ninapro files.

## Demo gallery

Regenerate with `QT_QPA_PLATFORM=offscreen python demo/make_gifs.py` (drives the real window headless).

Overview - emulated sEMG in, filtered, controlling the hand and wrist
![overview](docs/gifs/01_overview.gif)

Calibration - rest and max squeeze per muscle
![calibration](docs/gifs/07_calibration.gif)

Proportional control - squeeze strength sets hand speed
![proportional](docs/gifs/02_proportional_control.gif)

Co-contraction mode switch - hand open/close <-> wrist rotation
![mode switch](docs/gifs/03_co_contraction_mode_switch.gif)

Filter stages - toggle each stage live and watch what breaks
![filters](docs/gifs/04_filter_stages.gif)

Motion artifact rejection - filters on versus off
![artifact](docs/gifs/05_artifact_rejection.gif)

Stage inspector - one stage at a time
![inspector](docs/gifs/06_stage_inspector.gif)

Kids view and grasp challenges - no electrodes: ball, crushed egg, gentle egg
![kids](docs/gifs/08_kids_grasp_challenge.gif)

Manual keys - hold A, B or C: natural build, ripple and decay, co-contraction mode switch
![manual](docs/gifs/10_manual_keys.gif)

Signal Lab - spectra, notch on/off, waterfall, filter designer, sweep Bode plot, graphic EQ
![lab](docs/gifs/09_signal_lab.gif)

## Demo flow

1. Source `Emulated`, press Connect / Start.
2. Capture Rest && Max Squeeze (emulator plays the presenter; with real hardware follow the prompts).
3. Emulator tab: squeeze A / B (Proportional, Ramp, Pulse), Co-Contraction, Motion artifact, Auto demo.
4. Filters tab: switch High-pass / Notch / Band-pass / Smoothing off and watch the traces. Set emulator hum to 60 Hz with the notch at 50 Hz to show a mismatch.
5. Pause freezes the view only; processing continues. Record writes `recordings/*.csv` + `.json` (events). Source `Replay file...` plays one back.

## Control rules

Standard two-site, velocity-proportional scheme with co-contraction mode switching:

- Muscle A closes the hand, Muscle B opens it. Speed is proportional to squeeze strength.
- Co-contraction (both muscles above the threshold within the window) switches to wrist rotation. A pronates, B supinates.
- Co-contraction again switches back to hand open/close. Nothing moves during the co-contraction itself.
- Squeeze detection uses hysteresis and debounce. The strip under the hand names the active rule.

## Real sensor

A parts list, wiring, ESP32 sketch and BLE config for a two-channel MyoWare build: `docs/BUILD_SENSOR.md` (untested on hardware).

## Physical output (Arduino)

1. Flash `arduino/emgine_servo/emgine_servo.ino` to an Uno/Nano. Servos: grip on pin 9, wrist rotation on pin 10. Tune the angle constants at the top to your linkage first.
2. In the Control tab pick the serial port and tick Send to servo board. The app sends `G<0-100>,R<0-100>,V<0-100>\n` at about 30 Hz (G = grip, 100 closed; R = rotation, 50 neutral; V = grasp force from the challenges as vibration, drive the motor on pin 11 through a transistor and flyback diode).
3. If the link drops the servos hold their last position and the vibration motor stops. Errors untick the box and show in the banner.

## BLE hardware

Pick `Bluetooth LE`, edit `configs/ble_default.json` (or a `.yaml`) to match the firmware packet, press Scan, choose the device, Connect.
Fields: `characteristic_uuid`, `service_uuid` (scan filter), `sample_rate_hz`, `encoding` (binary|ascii), `dtype`, `endianness`, `header_bytes`, `scale_mv`, `offset_counts`.
Binary packet: `[header][chA, chB] x k`. If connect fails or a packet is malformed, the banner shows the error; the app does not silently switch source.

## Layout

`emgine/dsp.py` pipeline - `control.py` controller - `calibration.py` - `sources/` emulated, BLE, replay - `recorder.py` - `output.py` + `arduino/` - `game.py` grasp challenges - `lab.py` Signal Lab - `render.py`, `scopes.py`, `ui.py` GUI.
Tests: `python -m pytest`.
