"""EMGSource: anything that yields (n, 2) float64 mV chunks, polled without blocking."""
from __future__ import annotations

import time
from abc import ABC, abstractmethod
from typing import Callable

import numpy as np


class EMGSource(ABC):
    fs: float
    status: str = "idle"
    scripted: bool = False  # True: the app can trigger gestures / play the presenter

    @abstractmethod
    def start(self) -> None: ...

    @abstractmethod
    def stop(self) -> None: ...

    @abstractmethod
    def read(self) -> np.ndarray:
        """Non-blocking: all samples that arrived since the last call, shape (n, 2), n may be 0."""

    def reset(self) -> None:
        """Restart the stream timeline (no-op for live hardware)."""


class ClockedSource(EMGSource):
    """Generates samples on demand from a wall clock, so it needs no thread."""

    def __init__(self, fs: float, chunk_ms: float, clock: Callable[[], float] = time.monotonic) -> None:
        self.fs = float(fs)
        self._chunk = max(1, round(fs * chunk_ms / 1000))
        self._clock = clock
        self._t0: float | None = None
        self._emitted = 0

    def start(self) -> None:
        self._t0, self._emitted = self._clock(), 0
        self._reset_state()
        self.status = "streaming"

    def stop(self) -> None:
        self._t0 = None
        self.status = "stopped"

    reset = start

    def read(self) -> np.ndarray:
        if self._t0 is None:
            raise RuntimeError("source not started")
        due = int((self._clock() - self._t0) * self.fs) - self._emitted
        if due < self._chunk:
            return np.empty((0, 2))
        x = self._generate(due)
        self._emitted += due
        return x

    def _reset_state(self) -> None:
        pass

    @abstractmethod
    def _generate(self, n: int) -> np.ndarray:
        """n samples starting at stream index ``self._emitted``."""
