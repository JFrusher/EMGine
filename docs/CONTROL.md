# Control rules and demo flow

## Control rules

Standard two-site, velocity-proportional scheme with co-contraction mode switching:

- Muscle A closes the hand, Muscle B opens it. Speed is proportional to squeeze strength.
- Co-contraction (both muscles above the threshold within the window) switches to wrist rotation. A pronates, B supinates.
- Co-contraction again switches back to hand open/close. Nothing moves during the co-contraction itself.
- The wrist turns at 0.7x the hand speed (Control tab: Wrist speed).
- Holding the co-contraction for 2 s (Control tab: Lock hold) locks the hand: nothing moves and short co-contractions are ignored. Hold again for 2 s to unlock. The hold does not count as a mode switch. On Manual hold C; the scripted Emulated co-contraction is shorter than 2 s, so it never locks.
- Squeeze detection uses hysteresis and debounce. The strip under the hand names the active rule.

## Demo flow

1. The app starts on the Manual source, already connected: hold A / B / C. For the emulator, press Disconnect, pick Source `Emulated`, then press Connect / Start.
2. Capture Rest && Max Squeeze (the emulator plays the presenter; with real hardware follow the prompts).
3. Emulator tab: squeeze A / B (Proportional, Ramp, Pulse), Co-Contraction, Motion artifact, Auto demo.
4. Filters tab: switch High-pass / Notch / Band-pass / Smoothing off and watch the traces. Set emulator hum to 60 Hz with the notch at 50 Hz to show a mismatch.
5. Pause freezes the view only; processing continues. Record writes `recordings/*.csv` + `.json` (events). Source `Replay file...` plays one back.

## Replaying public recordings

Source Replay file... plays an EMGine CSV or a Ninapro-style `.mat` (variable `emg`, samples x channels, rate from `frequency`). Pick the two channels in the Ch A / Ch B boxes. Replays are calibrated automatically from their own rest and peak levels (10th and 99th percentile of the envelope). Amplitudes are assumed to be mV; only the ratio matters after calibration. Only tested with a synthetic `.mat`, not with real Ninapro files.
