"""Causal, chunk-continuous sEMG conditioning pipeline.

Every stage keeps filter state (``zi``) across chunks, so streaming in any chunk
size gives the same output as one long call. Stages always keep running, even
when toggled off: the toggle only selects the stage's output, so switching a
stage on or off mid-demo never causes a state glitch.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple

import numpy as np
from scipy import signal

N_CH = 2
SETTLE_S = 0.5  # after (re)start the filters need this long before the envelope is trustworthy
STAGES = ("raw", "hp", "notch", "bp", "env")


@dataclass(frozen=True)
class PipelineConfig:
    fs: float = 1000.0
    hp_hz: float = 15.0
    hp_order: int = 4
    notch_hz: float = 50.0
    notch_q: float = 30.0
    bp_lo_hz: float = 20.0
    bp_hi_hz: float = 450.0
    bp_order: int = 4
    env_hz: float = 8.0
    env_order: int = 2
    hp_on: bool = True
    notch_on: bool = True
    bp_on: bool = True
    smooth_on: bool = True

    @property
    def bp_hi_eff(self) -> float:
        """Upper band edge, clamped below Nyquist."""
        return min(self.bp_hi_hz, 0.9 * self.fs / 2)

    def __post_init__(self) -> None:
        nyq = self.fs / 2
        for name in ("hp_hz", "notch_hz", "env_hz"):
            if not 0 < getattr(self, name) < nyq:
                raise ValueError(f"{name}={getattr(self, name)} must be in (0, Nyquist={nyq})")
        if not 0 < self.bp_lo_hz < self.bp_hi_eff:
            raise ValueError(f"band-pass {self.bp_lo_hz}..{self.bp_hi_eff} Hz is empty at fs={self.fs}")
        if self.notch_q <= 0:
            raise ValueError("notch_q must be > 0")


class StageOutputs(NamedTuple):
    """Per-stage output, each (n, 2) in mV. A bypassed stage passes its input through."""

    raw: np.ndarray
    hp: np.ndarray
    notch: np.ndarray
    bp: np.ndarray
    env: np.ndarray


def _design(cfg: PipelineConfig) -> dict[str, np.ndarray]:
    return {
        "hp": signal.butter(cfg.hp_order, cfg.hp_hz, "highpass", fs=cfg.fs, output="sos"),
        "notch": signal.tf2sos(*signal.iirnotch(cfg.notch_hz, cfg.notch_q, cfg.fs)),
        "bp": signal.butter(cfg.bp_order, [cfg.bp_lo_hz, cfg.bp_hi_eff], "bandpass", fs=cfg.fs, output="sos"),
        "env": signal.butter(cfg.env_order, cfg.env_hz, "lowpass", fs=cfg.fs, output="sos"),
    }


class _Stage:
    def __init__(self, sos: np.ndarray) -> None:
        self.sos = sos
        self.zi: np.ndarray | None = None

    def retune(self, sos: np.ndarray) -> None:
        if sos.shape != self.sos.shape:
            self.zi = None
        self.sos = sos

    def run(self, x: np.ndarray) -> np.ndarray:
        if self.zi is None:  # start in steady state for x[0]: no startup transient
            # sosfilt along axis 0 wants zi as (sections, 2 states, channels)
            self.zi = signal.sosfilt_zi(self.sos)[:, :, None] * x[0][None, None, :]
        y, self.zi = signal.sosfilt(self.sos, x, axis=0, zi=self.zi)
        return y


class EMGPipeline:
    def __init__(self, cfg: PipelineConfig = PipelineConfig()) -> None:
        self.cfg = cfg
        self._stages = {k: _Stage(v) for k, v in _design(cfg).items()}

    @property
    def settle_samples(self) -> int:
        return round(SETTLE_S * self.cfg.fs)

    def configure(self, cfg: PipelineConfig) -> None:
        """Live re-tune / re-toggle. Filter state is kept; fs cannot change."""
        if cfg.fs != self.cfg.fs:
            raise ValueError("fs cannot change on a live pipeline; build a new EMGPipeline")
        self.cfg = cfg
        for k, sos in _design(cfg).items():
            self._stages[k].retune(sos)

    def reset(self) -> None:
        for s in self._stages.values():
            s.zi = None

    def process(self, x: np.ndarray) -> StageOutputs:
        x = np.asarray(x, dtype=np.float64)
        if x.ndim != 2 or x.shape[1] != N_CH:
            raise ValueError(f"expected shape (n, {N_CH}), got {x.shape}")
        if x.shape[0] == 0:
            return StageOutputs(*(x,) * 5)
        c, st = self.cfg, self._stages
        hp = st["hp"].run(x)
        y1 = hp if c.hp_on else x
        notch = st["notch"].run(y1)
        y2 = notch if c.notch_on else y1
        bp = st["bp"].run(y2)
        y3 = bp if c.bp_on else y2
        rect = np.abs(y3)
        smooth = np.maximum(st["env"].run(rect), 0.0)
        return StageOutputs(x, y1, y2, y3, smooth if c.smooth_on else rect)


def response(cfg: PipelineConfig, freqs: np.ndarray) -> dict[str, np.ndarray]:
    """Linear gain of the signal after each filter stage (cumulative; a bypassed stage passes through)."""
    d, g, out = _design(cfg), np.ones(len(freqs)), {}
    for k, on in (("hp", cfg.hp_on), ("notch", cfg.notch_on), ("bp", cfg.bp_on)):
        if on:
            g = g * np.abs(signal.sosfreqz(d[k], worN=freqs, fs=cfg.fs)[1])
        out[k] = g
    return out


def latency_ms(cfg: PipelineConfig) -> float:
    """Muscle-to-controller delay: time for the envelope to reach 50 % of its settled value after a
    sine burst (at the band-pass centre frequency) switches on. Measured by running the real pipeline."""
    fs, f = cfg.fs, float(np.sqrt(cfg.bp_lo_hz * cfg.bp_hi_eff))
    t = np.arange(int(2 * fs)) / fs
    x = np.where(t >= 1.0, np.sin(2 * np.pi * f * t), 0.0)
    env = EMGPipeline(cfg).process(np.column_stack([x, x])).env[:, 0]
    final = env[-int(0.25 * fs):].mean()
    return 1000 * float(np.argmax(env[int(fs):] >= 0.5 * final)) / fs


def gain_at(y: np.ndarray, phase: np.ndarray) -> float:
    """Lock-in detector: amplitude of the part of ``y`` that follows ``phase`` (rad)."""
    return float(2 * np.abs(np.mean(y * np.exp(-1j * phase))))
