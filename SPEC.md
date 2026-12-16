# EMGine spec

Source: `EMGSource.read()` returns `(n, 2)` mV, non-blocking. Emulated (wall-clock driven, 1 kHz, 20 ms chunks, noise floor, DC offset, wander, 50/60 Hz hum, gestures, motion artifact), BLE (bleak on its own thread, queue to UI, `PacketProtocol` decodes packets), Replay (CSV or Ninapro-style .mat, auto-calibrated), Manual (the emulated signal with live levels: 0.12 s attack, 0.25 s release, slow 80-100 % ripple while held), test signals for the Signal Lab (log sweep, noise).

Pipeline (`EMGPipeline`, causal `sosfilt` with state kept across chunks, steady-state init): raw -> high-pass 15 Hz (4th) -> notch 50/60 Hz (Q 30) -> band-pass 20-450 Hz (clamped to 0.9 Nyquist) -> rectify -> low-pass envelope 8 Hz. Each stage toggles live; a bypassed stage passes its input through, and filters keep running so toggling causes no glitch. Controller input is zeroed for 0.5 s after start while filters settle.

Calibration: rest (2 s), max A (2.5 s), max B (2.5 s). Activation = clip((env - rest) / (peak - rest), 0, 1). Rejects a squeeze under 2x rest.

Controller: per-muscle Schmitt trigger (0.20 on / 0.12 off, 40 ms debounce); drive scaled between on-threshold and saturation (0.85); A drives the active DOF positive, B negative, velocity-proportional (1.5 full-scale travel per second). Co-contraction (both >= 0.35 within 150 ms) toggles the active DOF between hand open/close and wrist rotation, with no motion during it. The wrist moves at 0.7x the hand rate. Holding the co-contraction for 2 s toggles a lock (no motion, mode switches ignored) and undoes the switch that started the hold.

Output: `output.py` sends `G<grip 0-100>,R<rot 0-100>,V<force 0-100>` lines over serial to `arduino/emgine_servo` (2 servos + a vibration motor driven by the grasp force; the motor stops 0.5 s after the last valid line).

Grasp challenges (`game.py`): force = (grip - contact) / (1 - contact); the visual grip stalls at contact. A challenge is won by holding force inside its window for its hold time (cup: and |wrist rotation| >= 0.7). Fragile objects crush above a force limit. After a win or a crush the hand must open before the next attempt counts.

Signal Lab (`lab.py`): second window with its own pipeline on `main.pcfg` (single source of truth, so edits there retune the live demo). Spectra are Hann-windowed FFTs of 2048 samples, averaged; sweep gains use a lock-in detector over 0.3 s; latency is measured by running the real pipeline on a sine burst at the band-pass centre frequency (time to half the settled envelope).

Audiences: Kids / General / Engineer choose which panels are visible; Kids also uses plain-language captions. `--kiosk` starts Kids + Manual + challenges fullscreen. Palette is the Okabe-Ito colour-blind-safe set; timeline markers differ in shape per event kind.

UI: control bar, 4x2 scope grid (stacked or single stage), control timeline with event markers, software-rendered 3D hand (shaded meshes, jointed fingers, thumb, socket with muscle-activation pads, wrist roll) and mode badges (`ProstheticRenderer` protocol), metric cards, event log, recording.

Not done: elbow actuation, audio sonification. Not tested: real hardware (BLE: only packet decoding is unit tested; the Arduino sketch and the ESP32 sensor sketch were never compiled or flashed), real Ninapro files, the PyInstaller build.
