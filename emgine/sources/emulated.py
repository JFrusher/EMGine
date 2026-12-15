"""Synthetic dry-electrode dual-channel sEMG with scripted gestures."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import signal

from .base import ClockedSource

# gesture = (A keypoints, B keypoints); keypoints = (times_s, levels 0..1); None = channel idle
_Keys = tuple[tuple[float, ...], tuple[float, ...]]
_STEPS: _Keys = ((0, .15, .9, 1.05, 1.8, 1.95, 2.7, 2.85, 3.5), (0, .3, .3, .6, .6, .9, .9, 0, 0))
_RAMP: _Keys = ((0, 2.0, 2.4), (0, 1, 0))
_PULSE: _Keys = ((0, .05, .5, .6), (0, .8, .8, 0))
_CO: _Keys = ((0, .2, 1.3, 1.5), (0, .7, .7, 0))
_MAX: _Keys = ((0, .3, 2.2, 2.5), (0, 1, 1, 0))
GESTURES: dict[str, tuple[_Keys | None, _Keys | None]] = {
    "a_proportional": (_STEPS, None), "a_ramp": (_RAMP, None), "a_pulse": (_PULSE, None),
    "b_proportional": (None, _STEPS), "b_ramp": (None, _RAMP), "b_pulse": (None, _PULSE),
    "co_contraction": (_CO, _CO), "a_max": (_MAX, None), "b_max": (None, _MAX),
}
ARTIFACT_S = 1.0
DEMO_SCRIPT = ("a_proportional", "b_ramp", "co_contraction", "a_pulse", "artifact", "co_contraction")


def duration(name: str) -> float:
    if name == "artifact":
        return ARTIFACT_S
    return max(k[0][-1] for k in GESTURES[name] if k)


@dataclass(frozen=True)
class EmulatorConfig:
    fs: float = 1000.0
    chunk_ms: float = 20.0
    emg_rms_mv: float = 0.5  # RMS at 100 % activation
    floor_mv: float = 0.02  # dry-electrode noise floor (RMS)
    dc_mv: float = 0.3  # electrode half-cell offset
    wander_mv: float = 0.4  # slow baseline wander amplitude
    hum_mv: float = 0.2
    hum_hz: float = 50.0  # 0 = off; UI toggles 50/60
    artifact_mv: float = 1.5
    seed: int | None = None


class EmulatedEMGSource(ClockedSource):
    scripted = True

    def __init__(self, cfg: EmulatorConfig = EmulatorConfig(), clock=None) -> None:
        super().__init__(cfg.fs, cfg.chunk_ms, *( [clock] if clock else [] ))
        self.cfg = cfg
        self.hum_hz = cfg.hum_hz
        self._sos = signal.butter(4, [20, min(450, 0.9 * cfg.fs / 2)], "bandpass", fs=cfg.fs, output="sos")
        probe = signal.sosfilt(self._sos, np.random.default_rng(0).standard_normal(20000))
        self._gain = 1.0 / probe[2000:].std()  # unit-RMS band-limited noise
        self._slow = signal.butter(2, 0.8, "lowpass", fs=cfg.fs, output="sos")  # drives baseline wander + hum level drift
        self._slow_gain = 1.0 / signal.sosfilt(self._slow, np.random.default_rng(0).standard_normal(60000))[10000:].std()
        self._reset_state()

    def _reset_state(self) -> None:
        self._rng = np.random.default_rng(self.cfg.seed)
        self._zi = np.zeros((self._sos.shape[0], 2, 2))  # (sections, 2 states, channels)
        self._zs = np.zeros((self._slow.shape[0], 2, 4))  # slow noise state: 2 wander + 2 hum-level channels
        self._gestures: list[tuple[float, str]] = []
        self._artifacts: list[float] = []
        self._marker_q: list[float] = []

    def trigger(self, name: str, delay: float = 0.0) -> None:
        """Start a gesture ``delay`` seconds after the next generated sample."""
        t0 = self._emitted / self.fs + delay
        if name == "relax":
            self._gestures.clear()
        elif name == "artifact":
            self._artifacts.append(t0)
            self._marker_q.append(t0)
        elif name in GESTURES:
            self._gestures.append((t0, name))
        else:
            raise ValueError(f"unknown gesture {name!r}")

    def play_script(self, names=DEMO_SCRIPT, gap_s: float = 1.0) -> float:
        """Queue gestures back to back; returns total length in seconds."""
        t = 0.0
        for n in names:
            self.trigger(n, t)
            t += duration(n) + gap_s
        return t

    def pop_artifact_times(self) -> list[float]:
        """Artifact injections whose start time has been generated (for the event log)."""
        due = [t for t in self._marker_q if t <= self._emitted / self.fs]
        self._marker_q = [t for t in self._marker_q if t > self._emitted / self.fs]
        return due

    def _activation(self, t: np.ndarray) -> np.ndarray:
        act = np.zeros((len(t), 2))
        for t0, name in self._gestures:
            for ch, keys in enumerate(GESTURES[name]):
                if keys:
                    act[:, ch] = np.maximum(act[:, ch], np.interp(t - t0, *keys, left=0, right=0))
        return act

    def _generate(self, n: int) -> np.ndarray:
        c = self.cfg
        t = (self._emitted + np.arange(n)) / self.fs
        noise, self._zi = signal.sosfilt(self._sos, self._rng.standard_normal((n, 2)), axis=0, zi=self._zi)
        x = noise * self._gain * c.emg_rms_mv * self._activation(t)
        x += self._rng.normal(0, c.floor_mv, (n, 2))
        slow, self._zs = signal.sosfilt(self._slow, self._rng.standard_normal((n, 4)), axis=0, zi=self._zs)
        slow *= self._slow_gain  # unit-variance random drift: not a clean sine, like real electrode baseline
        x += c.dc_mv + 0.7 * c.wander_mv * slow[:, :2]
        if self.hum_hz:  # mains pickup: level wanders, plus odd harmonics from rectified supplies
            ph = 2 * np.pi * self.hum_hz * t[:, None] + [0.3, 1.1]
            hum = np.sin(ph) + 0.1 * np.sin(3 * ph + 0.8) + 0.05 * np.sin(2 * ph + 2.0)
            x += c.hum_mv * np.clip(1 + 0.25 * slow[:, 2:], 0.3, None) * hum
        for t0 in self._artifacts:  # dry-contact motion artifact: low-frequency swing + 5 Hz ringing + small pops
            tau = t - t0
            m = (tau >= 0) & (tau < ARTIFACT_S)
            tm = np.where(m, tau, 0)
            decay = np.exp(-tm / 0.25) * (1 - np.exp(-tm / 0.06)) * m  # soft ~60 ms onset: real artifact is band-limited
            x += c.artifact_mv * decay[:, None] * (0.8 + 0.6 * np.sin(2 * np.pi * 5 * tau[:, None] + [0.0, 1.0])) * [1.0, 0.8]
            x += self._rng.normal(0, 0.05, (n, 2)) * decay[:, None]
        return x


class ManualEMGSource(EmulatedEMGSource):
    """Same synthetic signal, but activation follows ``levels`` (0..1 per muscle) set live from buttons / keys.

    Activation builds with ATTACK_S and fades with RELEASE_S, like a real contraction: a quick tap
    still gives a rounded burst, a hold gives a plateau.
    """

    scripted = False
    ATTACK_S, RELEASE_S = 0.04, 0.03  # short so a tap lasts about as long as the press

    def __init__(self, cfg: EmulatorConfig = EmulatorConfig(), clock=None) -> None:
        super().__init__(cfg, clock)
        self.levels = [0.0, 0.0]

    def _reset_state(self) -> None:
        super()._reset_state()
        self._lvl = np.zeros(2)
        self._ph = self._rng.uniform(0, 2 * np.pi, 2)

    def _activation(self, t: np.ndarray) -> np.ndarray:
        up, down = (1 - np.exp(-1 / (self.fs * tau)) for tau in (self.ATTACK_S, self.RELEASE_S))
        # a held squeeze is never flat: effort ripples slowly between 80 and 100 % of the set level
        ripple = 0.9 + 0.1 * (np.sin(2 * np.pi * 0.7 * t[:, None] + self._ph) + 0.6 * np.sin(2 * np.pi * 1.9 * t[:, None] + 2 * self._ph)) / 1.6
        goals, out = np.asarray(self.levels, float) * ripple, np.empty((len(t), 2))
        for i in range(len(t)):
            goal = goals[i]
            self._lvl = self._lvl + (goal - self._lvl) * np.where(goal > self._lvl, up, down)
            out[i] = self._lvl
        return out
