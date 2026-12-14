"""Replay a recording made by ``Recorder`` (columns t_s, raw_a_mv, raw_b_mv, ...), looping."""
from __future__ import annotations

import numpy as np

from .base import ClockedSource


class ReplayEMGSource(ClockedSource):
    def __init__(self, path: str, chunk_ms: float = 20.0, clock=None) -> None:
        data = np.genfromtxt(path, delimiter=",", names=True)
        if not {"t_s", "raw_a_mv", "raw_b_mv"} <= set(data.dtype.names):
            raise ValueError(f"{path}: need columns t_s, raw_a_mv, raw_b_mv")
        if len(data) < 2:
            raise ValueError(f"{path}: recording has fewer than 2 samples")
        super().__init__(round(1 / np.median(np.diff(data["t_s"]))), chunk_ms, *([clock] if clock else []))
        self._x = np.column_stack([data["raw_a_mv"], data["raw_b_mv"]])

    def _generate(self, n: int) -> np.ndarray:
        return self._x[(self._emitted + np.arange(n)) % len(self._x)]
