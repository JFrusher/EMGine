"""Rest / max-squeeze calibration: envelope (mV) -> activation (0..1)."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

# (name, seconds, presenter prompt)
PHASES = (
    ("rest", 2.0, "CALIBRATING 1/3 - relax both muscles"),
    ("max_a", 2.5, "CALIBRATING 2/3 - squeeze MUSCLE A as hard as you can"),
    ("max_b", 2.5, "CALIBRATING 3/3 - squeeze MUSCLE B as hard as you can"),
)
SETTLE_S = 0.6  # discard envelope settling at the start of each phase


@dataclass(frozen=True)
class Calibration:
    rest: tuple[float, float]
    peak: tuple[float, float]

    @classmethod
    def default(cls) -> "Calibration":
        """Matches the emulator's defaults; real hardware must be calibrated."""
        return cls(rest=(0.015, 0.015), peak=(0.45, 0.45))

    @classmethod
    def from_envelope(cls, env: np.ndarray) -> "Calibration":
        """Rest = 10th percentile, peak = 99th percentile of a whole recording's envelope (n, 2), mV."""
        rest, peak = np.percentile(env, 10, axis=0), np.percentile(env, 99, axis=0)
        if (peak < 2 * rest).any():
            raise ValueError(f"no clear squeeze above rest in the recording (rest {rest}, peak {peak} mV)")
        return cls(rest=(float(rest[0]), float(rest[1])), peak=(float(peak[0]), float(peak[1])))

    def normalise(self, env: np.ndarray) -> np.ndarray:
        r, p = np.asarray(self.rest), np.asarray(self.peak)
        return np.clip((env - r) / (p - r), 0.0, 1.0)


class Calibrator:
    """Feed it the envelope stream; it returns a Calibration when all phases are done."""

    def __init__(self, fs: float) -> None:
        self.fs = fs
        self.phase = 0
        self._count = 0
        self._buf: list[list[np.ndarray]] = [[] for _ in PHASES]

    @property
    def prompt(self) -> str:
        return PHASES[self.phase][2]

    def feed(self, env: np.ndarray) -> Calibration | None:
        while len(env) and self.phase < len(PHASES):
            need = round(PHASES[self.phase][1] * self.fs) - self._count
            take = env[:need]
            self._buf[self.phase].append(take)
            self._count += len(take)
            env = env[len(take):]
            if self._count >= round(PHASES[self.phase][1] * self.fs):
                self.phase += 1
                self._count = 0
        return self._finish() if self.phase == len(PHASES) else None

    def _finish(self) -> Calibration:
        skip = round(SETTLE_S * self.fs)
        rest, a, b = (np.concatenate(p)[skip:] for p in self._buf)
        r = rest.mean(axis=0)
        peak = (float(np.percentile(a[:, 0], 95)), float(np.percentile(b[:, 1], 95)))
        for i, name in enumerate("AB"):
            if peak[i] < 2 * r[i]:
                raise ValueError(f"Muscle {name}: squeeze ({peak[i]:.3f} mV) is under 2x rest ({r[i]:.3f} mV); retry")
        return Calibration(rest=(float(r[0]), float(r[1])), peak=peak)
