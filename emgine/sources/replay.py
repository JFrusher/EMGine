"""Replay a recording: an EMGine CSV (t_s, raw_a_mv, raw_b_mv, ...) or a Ninapro-style .mat (``emg`` matrix). Loops."""
from __future__ import annotations

import numpy as np
from scipy.io import loadmat

from .base import ClockedSource


def _load_csv(path: str) -> tuple[np.ndarray, float]:
    data = np.genfromtxt(path, delimiter=",", names=True)
    if not {"t_s", "raw_a_mv", "raw_b_mv"} <= set(data.dtype.names):
        raise ValueError(f"{path}: need columns t_s, raw_a_mv, raw_b_mv")
    if len(data) < 2:
        raise ValueError(f"{path}: recording has fewer than 2 samples")
    return np.column_stack([data["raw_a_mv"], data["raw_b_mv"]]), round(1 / np.median(np.diff(data["t_s"])))


def _load_mat(path: str, channels: tuple[int, int], fs: float | None) -> tuple[np.ndarray, float]:
    m = loadmat(path)
    if "emg" not in m:
        raise ValueError(f"{path}: no 'emg' variable (expected a Ninapro layout: samples x channels)")
    x = np.asarray(m["emg"], float)
    if x.ndim != 2 or len(x) < 2 or max(channels) >= x.shape[1]:
        raise ValueError(f"{path}: 'emg' has shape {x.shape}, cannot take channels {channels}")
    if fs is None:
        if "frequency" not in m:
            raise ValueError(f"{path}: no 'frequency' variable; pass fs")
        fs = float(np.ravel(m["frequency"])[0])
    return x[:, list(channels)], fs


class ReplayEMGSource(ClockedSource):
    def __init__(self, path: str, chunk_ms: float = 20.0, clock=None, channels: tuple[int, int] = (0, 1), fs: float | None = None) -> None:
        x, rate = _load_mat(path, channels, fs) if path.lower().endswith(".mat") else _load_csv(path)
        super().__init__(rate, chunk_ms, *([clock] if clock else []))
        self.samples = x  # the whole recording (n, 2), used for auto-calibration

    def _generate(self, n: int) -> np.ndarray:
        return self.samples[(self._emitted + np.arange(n)) % len(self.samples)]
