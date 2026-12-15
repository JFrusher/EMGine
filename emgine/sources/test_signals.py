"""Known test inputs for the Signal Lab: a log frequency sweep (draws the filters' Bode plot) and white noise."""
from __future__ import annotations

import numpy as np

from .base import ClockedSource

SWEEP_S, F0, F1 = 20.0, 8.0, 480.0  # one log sweep every SWEEP_S seconds


class TestSignalSource(ClockedSource):
    __test__ = False  # not a pytest class
    KINDS = ("sweep", "noise")

    def __init__(self, kind: str, fs: float = 1000.0, chunk_ms: float = 20.0, clock=None) -> None:
        if kind not in self.KINDS:
            raise ValueError(f"kind must be one of {self.KINDS}")
        super().__init__(fs, chunk_ms, *([clock] if clock else []))
        self.kind = kind
        self.last_phase = np.zeros(0)  # sweep only: input phase (rad) of the last chunk, for lock-in gain measurement
        self._rng = np.random.default_rng(0)

    def _generate(self, n: int) -> np.ndarray:
        if self.kind == "noise":
            return self._rng.normal(0, 0.3, (n, 2))
        tau = ((self._emitted + np.arange(n)) / self.fs) % SWEEP_S
        k = np.log(F1 / F0) / SWEEP_S
        self.last_phase = 2 * np.pi * F0 / k * (np.exp(k * tau) - 1)
        return np.repeat(np.sin(self.last_phase)[:, None], 2, axis=1)  # 1 mV amplitude, so output amplitude = gain
