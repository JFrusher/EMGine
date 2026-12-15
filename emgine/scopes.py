"""Oscilloscope grid (per-stage traces for both muscles) and the control timeline."""
from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PyQt6.QtWidgets import QGridLayout, QLabel, QWidget

from .control import Event
from .dsp import STAGES, PipelineConfig
from .theme import BG, COL_A, COL_B, COL_CO, DIM, KIND_COLOR, KIND_SYMBOL

pg.setConfigOptions(antialias=False, background=BG, foreground=DIM)

ROW_STAGES = ("raw", "notch", "bp", "env")  # stacked view; "notch" row = after high-pass + notch
Y_RANGE = {"raw": (-3.0, 3.0), "hp": (-2.5, 2.5), "notch": (-2.5, 2.5), "bp": (-1.5, 1.5), "env": (0.0, 0.7)}
SINGLE_ROW = 1


class RingBuffer:
    """Scrolling window; newest sample last. ``push`` takes (..., k)."""

    def __init__(self, rows: tuple[int, ...], n: int) -> None:
        self.data = np.zeros((*rows, n))

    def push(self, block: np.ndarray) -> None:
        n, k = self.data.shape[-1], block.shape[-1]
        if k >= n:
            self.data[...] = block[..., -n:]
        elif k:
            self.data[..., :-k] = self.data[..., k:]
            self.data[..., -k:] = block


def _plot(color: str, y: tuple[float, float]):
    pw = pg.PlotWidget()
    pi = pw.getPlotItem()
    pw.setMouseEnabled(False, False)
    pw.setMenuEnabled(False)
    pw.hideButtons()
    pi.showGrid(x=True, y=True, alpha=0.15)
    pi.setYRange(*y, padding=0)
    pi.getAxis("left").setWidth(48)
    pi.setDownsampling(mode="peak", auto=True)
    pi.setClipToView(True)
    return pw, pi.plot(pen=pg.mkPen(color, width=1))


def _title(stage: str, cfg: PipelineConfig, stacked: bool) -> str:
    off = lambda on: "" if on else "  [OFF]"
    if stage == "raw":
        return "Stage 0 - Raw input (mV)"
    if stage == "hp":
        return f"Stage 1 - High-pass {cfg.hp_hz:g} Hz{off(cfg.hp_on)}"
    if stage == "notch":
        if stacked:
            return f"Stage 1-2 - High-pass {cfg.hp_hz:g} Hz{off(cfg.hp_on)} + Notch {cfg.notch_hz:g} Hz{off(cfg.notch_on)}"
        return f"Stage 2 - Notch {cfg.notch_hz:g} Hz{off(cfg.notch_on)}"
    if stage == "bp":
        return f"Stage 3 - Band-pass {cfg.bp_lo_hz:g}–{cfg.bp_hi_eff:g} Hz{off(cfg.bp_on)}"
    return f"Stage 4 - Rectify + envelope {cfg.env_hz:g} Hz{'' if cfg.smooth_on else '  [smoothing OFF]'}"


class ScopeGrid(QWidget):
    def __init__(self, window_s: float) -> None:
        super().__init__()
        self.window_s = window_s
        self._cfg = PipelineConfig()
        self._view: str | None = None  # None = stacked, else one stage name
        self._auto = False
        self._x = np.array([])
        self._rows: list[list[tuple]] = [[], [], [], []]
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(4)
        for col, (text, color) in enumerate((("Muscle A (flexor)", COL_A), ("Muscle B (extensor)", COL_B))):
            hdr = QLabel(text)
            hdr.setStyleSheet(f"color:{color};font-weight:600")
            grid.addWidget(hdr, 0, col)
            for r, stage in enumerate(ROW_STAGES):
                pw, curve = _plot(color, Y_RANGE[stage])
                grid.addWidget(pw, r + 1, col)
                self._rows[r].append((pw, curve))
        self._apply()

    def set_config(self, cfg: PipelineConfig) -> None:
        self._cfg = cfg
        self._apply()

    def set_view(self, stage: str | None) -> None:
        self._view = stage
        self._apply()

    def set_autoscale(self, on: bool) -> None:
        self._auto = on
        self._apply()

    def _row_stage(self, r: int) -> str:
        return ROW_STAGES[r] if self._view is None else self._view

    def _apply(self) -> None:
        for r, row in enumerate(self._rows):
            visible = self._view is None or r == SINGLE_ROW
            stage = self._row_stage(r)
            for pw, _ in row:
                pw.setVisible(visible)
                pi = pw.getPlotItem()
                pi.setTitle(_title(stage, self._cfg, self._view is None), size="10pt", color=DIM)
                pi.showAxis("bottom", r == (3 if self._view is None else SINGLE_ROW))
                pi.enableAutoRange("y", self._auto)
                if not self._auto:
                    pi.setYRange(*Y_RANGE[stage], padding=0)

    def update_data(self, stages: np.ndarray) -> None:
        """stages: (5, 2, N) in STAGES order."""
        n = stages.shape[-1]
        if len(self._x) != n:
            self._x = np.linspace(-self.window_s, 0, n)
        for r, row in enumerate(self._rows):
            if self._view is not None and r != SINGLE_ROW:
                continue
            idx = STAGES.index(self._row_stage(r))
            for ch, (_, curve) in enumerate(row):
                curve.setData(self._x, stages[idx, ch])


class Timeline(pg.PlotWidget):
    """Activation % for A and B, co-contraction shading, and event markers."""

    def __init__(self, window_s: float) -> None:
        super().__init__()
        self.window_s = window_s
        self.setMouseEnabled(False, False)
        self.setMenuEnabled(False)
        self.hideButtons()
        pi = self.getPlotItem()
        pi.showGrid(x=True, y=True, alpha=0.15)
        pi.setYRange(0, 125, padding=0)
        pi.setXRange(-window_s, 0, padding=0)
        pi.getAxis("left").setWidth(48)
        pi.setTitle("Control timeline: activation (% of calibrated max), markers = events", size="10pt", color=DIM)
        self.co = pi.plot(pen=pg.mkPen(COL_CO, width=1), fillLevel=0, brush=pg.mkBrush(204, 121, 167, 60))
        self.a = pi.plot(pen=pg.mkPen(COL_A, width=2))
        self.b = pi.plot(pen=pg.mkPen(COL_B, width=2))
        self.marks = pg.ScatterPlotItem(size=13)
        pi.addItem(self.marks)
        for y in (100,):
            pi.addLine(y=y, pen=pg.mkPen(DIM, style=pg.QtCore.Qt.PenStyle.DashLine, width=1))

    def update_data(self, buf: np.ndarray, events: list[Event], now: float) -> None:
        """buf: rows [actA %, actB %, co %] (3, N)."""
        x = np.linspace(-self.window_s, 0, buf.shape[1])
        self.a.setData(x, buf[0])
        self.b.setData(x, buf[1])
        self.co.setData(x, buf[2])
        recent = [e for e in events if now - e.t <= self.window_s and e.kind != "info"]
        self.marks.setData(
            x=[e.t - now for e in recent], y=[112] * len(recent),
            symbol=[KIND_SYMBOL[e.kind] for e in recent],
            brush=[pg.mkBrush(KIND_COLOR[e.kind]) for e in recent],
            pen=[pg.mkPen(KIND_COLOR[e.kind], width=2) for e in recent],
        )
