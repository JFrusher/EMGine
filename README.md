<div align="center">

![EMGine pipeline](docs/gifs/banner.gif)

# EMGine

**A live, hands-on demo of myoelectric prosthetic control.**
Two channels of muscle signal go through a causal DSP pipeline into a controller that drives a virtual prosthetic hand, with a scope on every stage.

![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)
![PyQt6](https://img.shields.io/badge/GUI-PyQt6-41CD52)
![Tests](https://img.shields.io/badge/tests-pytest-0A9EDC)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

![EMGine full demo](docs/gifs/00_demo.gif)

<sub>Full walkthrough: calibrate, squeeze A and B, co-contract, notch the hum, then the Signal Lab.</sub>

</div>

## Contents

[Why](#why) · [Quickstart](#quickstart) · [How it works](#how-it-works) · [Features](#features) · [Signal Lab](#signal-lab) · [Controls](#controls) · [Hardware](#hardware) · [Status](#status) · [Project layout](#project-layout)

## Why

Surface EMG is noisy: mains hum, baseline drift, motion artifacts and tiny amplitudes all sit between a muscle and a moving hand. EMGine makes that whole chain visible. You can squeeze with a real sensor, or with the A / B / C keys, and watch each filter stage clean the signal until the hand responds. No electrodes needed.

## Quickstart

```bash
git clone https://github.com/JFrusher/EMGine.git && cd EMGine
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m emgine
```

Needs Python 3.11+. Linux may need `libegl1`. To use the emulator, press Disconnect (the app starts on Manual), pick the Emulated source and press Connect / Start, then hold **A**, **B** or **C**.

| Option | Effect |
|---|---|
| `--kiosk` | Unattended exhibit: fullscreen, Kids view, Manual source, grasp challenges, Esc quits |
| `--text-scale 1.5` | Bigger interface text; plot labels keep their size |

## How it works

```mermaid
flowchart LR
    S["Source<br/>Emulated · Manual · BLE · Replay"] --> D
    subgraph D["EMGPipeline (emgine/dsp.py)"]
        direction LR
        H[High-pass] --> N["Notch<br/>50/60 Hz"] --> B["Band-pass<br/>20-450 Hz"] --> E["Rectify +<br/>envelope"]
    end
    D --> C[Calibration] --> K[Controller] --> V["Hand view<br/>+ Arduino servos"]
```

The controller is the standard two-site, velocity-proportional scheme: muscle A closes the hand, muscle B opens it, and co-contraction switches to wrist rotation. Details in [docs/CONTROL.md](docs/CONTROL.md).

## Features

| Feature | Where |
|---|---|
| Emulated, Manual (keys), BLE and Replay sources | Source box |
| 4-stage causal DSP, live per-stage scopes and toggles | Filters tab |
| Calibration from rest and max squeeze | Calibrate |
| Velocity-proportional control, co-contraction mode switch | Hand view |
| Kids / General / Engineer views and grasp challenges | Audience box |
| Signal Lab: spectra, waterfall, filter designer, Bode sweep, graphic EQ | Signal Lab button |
| Arduino servo and vibration output | Control tab |
| Recording (CSV + JSON) and replay | Record, Replay source |

### Proportional control and mode switch

| Squeeze strength sets hand speed | Co-contraction switches hand and wrist |
|---|---|
| ![proportional](docs/gifs/02_proportional_control.gif) | ![mode switch](docs/gifs/03_co_contraction_mode_switch.gif) |

### Filters, one stage at a time

Toggle each stage live and watch what breaks. Hum, drift and motion artifacts show up the moment a filter is off.

| Filter stages | Motion artifact rejection | Stage inspector |
|---|---|---|
| ![filters](docs/gifs/04_filter_stages.gif) | ![artifact](docs/gifs/05_artifact_rejection.gif) | ![inspector](docs/gifs/06_stage_inspector.gif) |

### Calibration

Rest and max squeeze per muscle set the controller thresholds.

![calibration](docs/gifs/07_calibration.gif)

### Audiences and grasp challenges

The Audience box changes what the screen shows: **Kids** (big hand, plain captions, grasp challenges), **General** (adds live scopes, metric cards and the emulator tab) and **Engineer** (everything: log, recording, calibration, filter controls).

With Grasp challenges on, a ball, an egg and a cup of water appear in the hand. The fingers stop at the object; squeezing further is force, shown on the bar. Hold it in the green zone to win. The egg breaks if you squeeze too hard, and the cup also needs the wrist twisted. Grasp force is sent to the board as vibration feedback.

![kids](docs/gifs/08_kids_grasp_challenge.gif)

## Signal Lab

The Signal Lab button (in every view) opens a second window that shows what each filter does, live. Input can be the live EMG, a demo EMG, a log sweep or white noise.

- **Stage spectra:** live spectrum after every stage with a plain-language note. A grey dashed ghost shows the previous stage, a dotted line marks the hum frequency, and a readout gives the dB change versus the previous stage in the drift (0-5 Hz), hum and muscle (20-450 Hz) bands.
- **Waterfall:** scrolling spectrogram of a chosen stage.
- **Filter designer:** response of the whole chain with draggable cutoff lines (they retune the live demo too), spectrum before and after, and a measured muscle-to-controller delay.
- **Sweep (Bode):** a 1 mV sine sweeps 8-480 Hz; measured output after each stage appears as dots over the textbook curves.
- **Graphic EQ:** ten sliders in front of the pipeline. Pull the muscle band down and the envelope goes flat. Display only; it does not drive the hand.

![Signal Lab](docs/gifs/09_signal_lab.gif)

## Controls

Every key works whatever has focus, except while typing in a text field.

| Source | A | B | C | X |
|---|---|---|---|---|
| Manual | hold: squeeze muscle A | hold: squeeze B | hold: both (co-contraction) | none |
| Emulated | A squeeze (style from the Emulator tab) | B squeeze | co-contraction | motion artifact |

On Manual, activation builds in about 0.04 s and fades in about 0.03 s, and the grip moves slowly, so a tap steps the hand and a hold closes it fully in about 2 s. A held squeeze ripples slowly between 80 and 100 % of the strength slider. On Emulated, A/B/C seed a scripted gesture with its own natural build and fall. The default calibration matches the synthetic signal, so none is needed.

![Manual keys](docs/gifs/10_manual_keys.gif)

## Hardware

Optional. A two-channel MyoWare build with an ESP32 sketch, BLE input and Arduino servo output are documented in [docs/HARDWARE.md](docs/HARDWARE.md) and [docs/BUILD_SENSOR.md](docs/BUILD_SENSOR.md).

## Status

| Area | State |
|---|---|
| Emulated and Manual sources, DSP, controller, Signal Lab | Covered by the pytest suite and the headless GUI smoke tests |
| Replay | Tested with a synthetic `.mat`, not real Ninapro files |
| BLE input, Arduino output | Implemented, untested on hardware |
| `packaging/build.sh` (PyInstaller) | Untested |

Run the tests with `python -m pytest`. The GUI tests run headless with `QT_QPA_PLATFORM=offscreen`. Regenerate the GIFs with `QT_QPA_PLATFORM=offscreen python demo/make_gifs.py`.

## Project layout

| Path | Purpose |
|---|---|
| `emgine/dsp.py` | Filter pipeline |
| `emgine/control.py` | Controller |
| `emgine/calibration.py` | Rest and max calibration |
| `emgine/sources/` | Emulated, BLE, Replay sources |
| `emgine/lab.py` | Signal Lab |
| `emgine/game.py` | Grasp challenges |
| `emgine/output.py`, `arduino/` | Servo and vibration output |
| `emgine/recorder.py` | CSV and JSON recording |
| `emgine/render.py`, `scopes.py`, `ui.py` | GUI |
| `docs/` | Control rules, hardware, sensor build |
| `SPEC.md` | Original specification |

## License

[MIT](LICENSE)
