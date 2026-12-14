# EMGine spec

**Source**: `EMGSource.read()` returns `(n, 2)` mV, non-blocking. Emulated (wall-clock driven, 1 kHz, 20 ms chunks, noise floor, DC offset, wander, 50/60 Hz hum, gestures, motion artifact), BLE (bleak on its own thread, queue to UI, `PacketProtocol` decodes packets), Replay (CSV).

**Pipeline** (`EMGPipeline`, causal `sosfilt` with state kept across chunks, steady-state init): raw -> high-pass 15 Hz (4th) -> notch 50/60 Hz (Q 30) -> band-pass 20-450 Hz (clamped to 0.9 Nyquist) -> rectify -> low-pass envelope 8 Hz. Each stage toggles live; a bypassed stage passes its input through, and filters keep running so toggling causes no glitch. Controller input is zeroed for 0.5 s after start while filters settle.

**Calibration**: rest (2 s), max A (2.5 s), max B (2.5 s). Activation = clip((env - rest) / (peak - rest), 0, 1). Rejects a squeeze under 2x rest.

**Controller**: per-muscle Schmitt trigger (0.20 on / 0.12 off, 40 ms debounce); drive scaled between on-threshold and saturation (0.85); A drives the active DOF positive, B negative, velocity-proportional (1.5 full-scale travel per second). Co-contraction (both >= 0.35 within 150 ms) toggles the active DOF between hand open/close and wrist rotation, with no motion during it.

**Output**: `output.py` sends `G<grip 0-100>,R<rot 0-100>` lines over serial to `arduino/emgine_servo` (2 servos).

**UI**: control bar, 4x2 scope grid (stacked or single stage), control timeline with event markers, software-rendered 3D hand (shaded meshes, jointed fingers, thumb, socket with muscle-activation pads, wrist roll) and mode badges (`ProstheticRenderer` protocol), metric cards, event log, recording.

**Not done**: elbow actuation, 3D renderer. Not tested on real hardware: BLE (only packet decoding is unit tested) and the Arduino sketch (never compiled or flashed).
