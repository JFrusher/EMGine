"""Signal Lab: a second window that shows what each filter does to the signal, live.

It runs its own copy of the pipeline on the main window's configuration (``main.pcfg`` is the single
source of truth, so dragging a cutoff here retunes the live demo too), fed by the live EMG or by a
known test input. Tabs: stage spectra, waterfall, filter designer, sweep (the filters draw their own
Bode plot) and a graphic EQ ("kill 50-200 Hz and the muscle disappears").
"""
from __future__ import annotations

import time

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QGridLayout, QHBoxLayout, QLabel, QMainWindow, QPushButton, QSlider,
    QTabWidget, QVBoxLayout, QWidget,
)
from scipy import signal

from .dsp import EMGPipeline, gain_at, latency_ms, response
from .scopes import RingBuffer
from .sources import EmulatedEMGSource, EmulatorConfig, TestSignalSource
from .theme import COL_A, COL_B, COL_CO, COL_OK, DIM, FG

TICK_MS = 50
N_FFT = 2048  # spectrum window (samples)
SPEC_COLS, SPEC_NFFT = 160, 256  # waterfall: columns (8 s at 20 Hz), window
ENV_WINDOW_S = 4.0
LOCKIN_S = 0.3
INPUTS = ("Live EMG (main window)", "Demo EMG", "Sweep 8-480 Hz", "White noise")
DEMO_CYCLE = ("a_pulse", "b_pulse", "co_contraction")
STAGES = ("Raw input", "After high-pass", "After notch", "After band-pass", "Rectified", "Envelope")
EXPLAIN = (
    "Everything the electrodes pick up: muscle energy (20-450 Hz), slow drift below ~5 Hz, and a sharp spike of mains hum at 50/60 Hz.",
    "High-pass removes the slow drift (electrode movement, skin potentials). Left of the cutoff the spectrum falls away.",
    "The notch cuts a narrow slot at the mains frequency: the hum spike disappears, the muscle signal around it is untouched.",
    "Band-pass keeps only the band where muscle energy lives and throws away the rest.",
    "Rectify = absolute value. It folds the signal's energy down toward 0 Hz: a burst of muscle noise becomes a lump of 'how hard'.",
    "A low-pass on the rectified signal leaves only the slow envelope (squeeze strength). Everything above the cutoff is gone.",
)
BANDS = (("drift 0-5 Hz", lambda f, c: f < 5), ("hum", lambda f, c: abs(f - c.notch_hz) <= 2), ("muscle 20-450 Hz", lambda f, c: (f >= 20) & (f <= 450)))
EQ_HZ = (5, 15, 30, 50, 75, 100, 150, 200, 300, 450)
EQ_TAPS = 201  # linear phase: adds (taps-1)/2 samples of delay
PENS = (COL_B, COL_A, COL_CO)  # high-pass, notch, band-pass cumulative curves


def _pw(title: str, y: tuple[float, float], ylabel: str, xlabel: str | None = "Frequency (Hz)") -> pg.PlotWidget:
    pw = pg.PlotWidget()
    pi = pw.getPlotItem()
    pw.setMouseEnabled(False, False)
    pw.setMenuEnabled(False)
    pw.hideButtons()
    pi.showGrid(x=True, y=True, alpha=0.15)
    pi.setTitle(title, size="10pt", color=DIM)
    pi.setYRange(*y, padding=0)
    pi.setLabel("left", ylabel)
    pi.getAxis("left").enableAutoSIPrefix(False)
    if xlabel:
        pi.setLabel("bottom", xlabel)
    return pw


def _spin(lo: float, hi: float, val: float, step: float, slot) -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setSingleStep(step)
    s.setValue(val)
    s.valueChanged.connect(slot)
    return s


def _note(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setStyleSheet(f"color:{DIM};")
    return lab


def _db(amp: np.ndarray) -> np.ndarray:
    return 20 * np.log10(np.maximum(amp, 1e-6))


class SignalLab(QMainWindow):
    closed = pyqtSignal()

    def __init__(self, main) -> None:
        super().__init__()
        self.main = main
        self.clock = time.monotonic
        self.setWindowTitle("EMGine - Signal Lab")
        self.resize(1250, 860)
        self.src = None
        self._pending: list[np.ndarray] = []
        self._shown = None
        self._syncing = False
        self._build()
        self.rebuild()
        self.timer = QTimer(self)
        self.timer.setInterval(TICK_MS)
        self.timer.timeout.connect(self._tick)
        self.timer.start()

    # ---------- construction ----------
    def _build(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        col = QVBoxLayout(root)
        top = QHBoxLayout()
        self.input_box = QComboBox()
        self.input_box.addItems(INPUTS)
        self.input_box.currentTextChanged.connect(self._set_input)
        self.ch_box = QComboBox()
        self.ch_box.addItems(["Muscle A", "Muscle B"])
        self.ch_box.currentIndexChanged.connect(self._reset_avg)
        self.note = QLabel()
        self.note.setStyleSheet(f"color:{DIM};")
        for w in (QLabel("Input"), self.input_box, QLabel("Channel"), self.ch_box):
            top.addWidget(w)
        top.addWidget(self.note, 1)
        col.addLayout(top)
        self.tabs = QTabWidget()
        col.addWidget(self.tabs, 1)
        self.tabs.addTab(self._spectra_tab(), "Stage spectra")
        self.tabs.addTab(self._waterfall_tab(), "Waterfall")
        self.tabs.addTab(self._designer_tab(), "Filter designer")
        self.tabs.addTab(self._sweep_tab(), "Sweep (Bode)")
        self.tabs.addTab(self._eq_tab(), "Graphic EQ")
        self.tabs.currentChanged.connect(self._on_tab)

    def _spectra_tab(self) -> QWidget:
        w = QWidget()
        g = QGridLayout(w)
        self.psd, self.hum_lines = [], []
        for i, (name, text) in enumerate(zip(STAGES, EXPLAIN)):
            pw = _pw(f"{i}. {name}", (-100, 20), "dB re 1 mV", "Hz" if i >= 4 else None)
            pw.addItem(pg.LinearRegionItem((20, 450), movable=False, brush=pg.mkBrush(0, 114, 178, 22), pen=pg.mkPen(None)))
            ghost = pw.plot(pen=pg.mkPen("#6b7280", width=1, style=Qt.PenStyle.DashLine))  # previous stage, behind
            hum = pg.InfiniteLine(50, angle=90, pen=pg.mkPen(COL_A, width=1, style=Qt.PenStyle.DotLine))
            pw.addItem(hum)
            self.hum_lines.append(hum)
            delta = QLabel()
            self.psd.append((pw, pw.plot(pen=pg.mkPen(FG, width=1)), ghost, delta))
            cell = QWidget()
            QVBoxLayout(cell).addWidget(pw, 1)
            cell.layout().addWidget(delta)
            cell.layout().addWidget(_note(text))
            cell.layout().setContentsMargins(0, 0, 0, 0)
            g.addWidget(cell, i // 2, i % 2)
        return w

    def _waterfall_tab(self) -> QWidget:
        w = QWidget()
        col = QVBoxLayout(w)
        row = QHBoxLayout()
        self.wf_stage = QComboBox()
        self.wf_stage.addItems(STAGES[:4])
        row.addWidget(QLabel("Stage"))
        row.addWidget(self.wf_stage)
        row.addStretch()
        col.addLayout(row)
        self.wf = _pw("Spectrogram: frequency (up) against time, colour = level. Squeeze a muscle and the band lights up.", (0, 1), "Hz", "seconds ago")
        self.wf_img = pg.ImageItem()
        self.wf_img.setColorMap(pg.colormap.get("viridis"))
        self.wf_img.setLevels((-90, 0))
        self.wf.addItem(self.wf_img)
        col.addWidget(self.wf, 1)
        col.addWidget(_note("Bright horizontal line at 50/60 Hz = mains hum (pick 'After notch' to watch it vanish). Vertical glow across 20-450 Hz = a muscle burst."))
        return w

    def _designer_tab(self) -> QWidget:
        w = QWidget()
        col = QVBoxLayout(w)
        row = QHBoxLayout()
        self.dz_checks = {}
        for key, text in (("hp_on", "High-pass"), ("notch_on", "Notch"), ("bp_on", "Band-pass"), ("smooth_on", "Envelope smoothing")):
            cb = QCheckBox(text)
            cb.toggled.connect(lambda on, k=key: self._set(**{k: on}))
            self.dz_checks[key] = cb
            row.addWidget(cb)
        self.dz_spins = {}
        for key, label, lo, hi, step in (("hp_hz", "HP Hz", 1, 100, 1), ("bp_lo_hz", "BP low", 5, 200, 1), ("bp_hi_hz", "BP high", 100, 900, 10), ("notch_q", "Notch Q", 5, 100, 1), ("env_hz", "Env Hz", 1, 30, 1)):
            sp = _spin(lo, hi, lo, step, lambda v, k=key: self._set(**{k: v}))
            self.dz_spins[key] = sp
            row.addWidget(QLabel(label))
            row.addWidget(sp)
        self.dz_notch = QComboBox()
        self.dz_notch.addItems(["50", "60"])
        self.dz_notch.currentTextChanged.connect(lambda t: self._set(notch_hz=float(t)))
        row.addWidget(QLabel("Notch Hz"))
        row.addWidget(self.dz_notch)
        col.addLayout(row)
        self.latency = QLabel()
        col.addWidget(self.latency)
        self.dz_resp = _pw("Filter response of the whole chain (dB). Drag the lines: the live demo retunes with you.", (-60, 6), "gain (dB)")
        self.dz_resp_curve = self.dz_resp.plot(pen=pg.mkPen(COL_CO, width=2))
        self.dz_lines = {}
        for key, color, at in (("hp_hz", COL_B, 0.12), ("bp_lo_hz", COL_OK, 0.3), ("bp_hi_hz", COL_OK, 0.3)):
            ln = pg.InfiniteLine(0, angle=90, movable=True, pen=pg.mkPen(color, width=2), label="{value:0.0f} Hz", labelOpts={"position": at, "color": color})
            ln.sigPositionChanged.connect(lambda l, k=key: self._drag(l, k, False))
            ln.sigPositionChangeFinished.connect(lambda l, k=key: self._drag(l, k, True))
            self.dz_resp.addItem(ln)
            self.dz_lines[key] = ln
        self.dz_spec = _pw("Signal spectrum before (grey) and after (colour) the filters", (-100, 20), "dB re 1 mV")
        self.dz_before = self.dz_spec.plot(pen=pg.mkPen("#9ca3af", width=1))
        self.dz_after = self.dz_spec.plot(pen=pg.mkPen(COL_B, width=1))
        self.dz_spec.setXLink(self.dz_resp)
        col.addWidget(self.dz_resp, 3)
        col.addWidget(self.dz_spec, 3)
        col.addWidget(_note("Latency = how long after a muscle burst starts until the envelope reaches half its final value. Narrower smoothing (lower Env Hz) is steadier but slower: the trade-off every myoelectric controller makes. The envelope is a non-linear step (rectify), so it is not in the dB curve."))
        return w

    def _sweep_tab(self) -> QWidget:
        w = QWidget()
        col = QVBoxLayout(w)
        col.addWidget(_note("A 1 mV sine sweeps from 8 to 480 Hz (20 s). Each dot is the real measured output amplitude at that moment, taken with a lock-in detector, so the filters draw their own Bode plot. Lines are the textbook curves."))
        self.sw = _pw("Gain after each stage (dB) against frequency (log scale)", (-60, 6), "gain (dB)")
        self.sw.getPlotItem().setLogMode(x=True, y=False)
        self.sw.setXRange(np.log10(8), np.log10(480), padding=0)
        self.sw.addLegend()
        self.sw_curves, self.sw_dots = [], []
        for name, color in zip(("after high-pass", "after notch", "after band-pass"), PENS):
            self.sw_curves.append(self.sw.plot(pen=pg.mkPen(color, width=2), name=name))
            self.sw_dots.append(self.sw.plot(pen=None, symbol="o", symbolSize=5, symbolBrush=color, symbolPen=None))
        col.addWidget(self.sw, 1)
        col.addWidget(_note("Blue = high-pass only, orange = + notch, purple = + band-pass. Dots stray from the curve only where it is steep (the 50 Hz notch, the band edges): the sweep keeps moving while the filter is still settling. A steady hum gets the full dip."))
        self._sw_f: list[float] = []
        self._sw_db: list[list[float]] = [[], [], []]
        return w

    def _eq_tab(self) -> QWidget:
        w = QWidget()
        col = QVBoxLayout(w)
        row = QHBoxLayout()
        self.eq_sliders = []
        for hz in EQ_HZ:
            cell = QVBoxLayout()
            sl = QSlider(Qt.Orientation.Vertical)
            sl.setRange(0, 200)
            sl.setValue(100)
            sl.valueChanged.connect(self._design_eq)
            self.eq_sliders.append(sl)
            cell.addWidget(sl, 1, Qt.AlignmentFlag.AlignHCenter)
            cell.addWidget(QLabel(f"{hz} Hz"), 0, Qt.AlignmentFlag.AlignHCenter)
            row.addLayout(cell)
        side = QVBoxLayout()
        for text, gains in (("Flat", (100,) * 10), ("Kill muscle band (30-450 Hz)", (100, 100, 0, 0, 0, 0, 0, 0, 0, 0)), ("Only 100-200 Hz", (0, 0, 0, 0, 0, 100, 100, 100, 0, 0))):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, g=gains: self._set_eq(g))
            side.addWidget(b)
        side.addStretch()
        row.addLayout(side)
        plots = QVBoxLayout()
        self.eq_spec = _pw("Spectrum: raw (grey) and after the EQ (colour)", (-100, 20), "dB re 1 mV")
        self.eq_before = self.eq_spec.plot(pen=pg.mkPen("#9ca3af", width=1))
        self.eq_after = self.eq_spec.plot(pen=pg.mkPen(COL_A, width=1))
        self.eq_env = _pw("Envelope: normal (grey) and after the EQ (colour)", (0, 0.7), "mV", "seconds ago")
        self.eq_env.setXRange(-ENV_WINDOW_S, 0, padding=0)
        self.eq_env_a = self.eq_env.plot(pen=pg.mkPen("#9ca3af", width=1))
        self.eq_env_b = self.eq_env.plot(pen=pg.mkPen(COL_A, width=1))
        plots.addWidget(self.eq_spec, 1)
        plots.addWidget(self.eq_env, 1)
        row.addLayout(plots, 1)
        col.addLayout(row, 1)
        col.addWidget(_note("A graphic equaliser in front of the same pipeline (display only, it does not drive the hand). Pull the whole muscle band (30-450 Hz) down and the envelope, which is all the controller sees, flattens: no frequencies, no signal. The EQ adds 100 ms of delay, so the coloured envelope lags the grey one."))
        return w

    # ---------- state ----------
    def rebuild(self) -> None:
        """(Re)start everything for the main window's sample rate."""
        self.fs = self.main.pcfg.fs
        self.pipeline = EMGPipeline(self.main.pcfg)
        self.eq_pipeline = EMGPipeline(self.main.pcfg)
        self.stages = RingBuffer((6, 2), N_FFT)
        self.phase = RingBuffer((1,), N_FFT)
        self.eq_raw = RingBuffer((2,), N_FFT)
        self.env_buf = RingBuffer((4,), int(ENV_WINDOW_S * self.fs))
        self.freqs = np.fft.rfftfreq(N_FFT, 1 / self.fs)
        self.spec = np.full((SPEC_COLS, SPEC_NFFT // 2 + 1), -100.0)
        self._eq_zi = np.zeros((EQ_TAPS - 1, 2))
        self._design_eq()
        xmax = min(self.fs / 2, 600.0)
        for pw in [p[0] for p in self.psd] + [self.dz_resp, self.dz_spec, self.eq_spec]:
            pw.setXRange(0, xmax, padding=0)
        self.wf.setYRange(0, self.fs / 2, padding=0)
        self.wf.setXRange(-SPEC_COLS * TICK_MS / 1000, 0, padding=0)
        self._wf_rect = QRectF(-SPEC_COLS * TICK_MS / 1000, 0, SPEC_COLS * TICK_MS / 1000, self.fs / 2)
        f = np.geomspace(8, 480, 300)
        for curve, g in zip(self.sw_curves, response(self.main.pcfg, f).values()):
            curve.setData(f, _db(g))
        self._reset_avg()
        self._set_input(self.input_box.currentText())
        self._sync(force=True)

    def _reset_avg(self) -> None:
        self._avg = self._eq_avg = None

    def _set_input(self, name: str) -> None:
        fs = self.fs
        if name == INPUTS[1]:
            self.src = EmulatedEMGSource(EmulatorConfig(fs=fs), clock=self.clock)
        elif name == INPUTS[2]:
            self.src = TestSignalSource("sweep", fs, clock=self.clock)
        elif name == INPUTS[3]:
            self.src = TestSignalSource("noise", fs, clock=self.clock)
        else:
            self.src = None
        if self.src:
            self.src.start()
        self._demo_t, self._demo_i = 0.0, 0
        self._pending.clear()
        self._sw_f.clear()
        for d in self._sw_db:
            d.clear()
        self._reset_avg()
        self.note.setText("Fed by the live EMG of the main window." if not self.src else "Own test signal: independent of the main window.")

    def _on_tab(self, i: int) -> None:
        if i == 3:
            self.input_box.setCurrentText(INPUTS[2])

    def feed(self, raw: np.ndarray) -> None:
        """Called by the main window with every raw chunk."""
        if not self.src:
            self._pending.append(raw)

    def _drag(self, line: pg.InfiniteLine, key: str, done: bool) -> None:
        if not self._syncing:
            self._set(log=done, **{key: round(float(line.value()), 1)})

    def _set(self, log: bool = True, **kw) -> None:
        self.main.set_pipeline(log=log, **kw)
        self._sync(force=True)  # snaps a rejected value (e.g. a line dragged past its limit) back

    def _sync(self, force: bool = False) -> None:
        """Make the widgets show main.pcfg and keep our pipelines on it."""
        c = self.main.pcfg
        if c == self._shown and not force:
            return
        self._shown = c
        self.pipeline.configure(c)
        self.eq_pipeline.configure(c)
        widgets = [*self.dz_checks.values(), *self.dz_spins.values(), self.dz_notch]
        for x in widgets:
            x.blockSignals(True)
        self._syncing = True
        for k, cb in self.dz_checks.items():
            cb.setChecked(getattr(c, k))
        for k, sp in self.dz_spins.items():
            sp.setValue(getattr(c, k))
        self.dz_notch.setCurrentText(f"{c.notch_hz:g}")
        for ln in self.hum_lines:
            ln.setValue(c.notch_hz)
        for k, ln in self.dz_lines.items():
            ln.setValue(c.bp_hi_eff if k == "bp_hi_hz" else getattr(c, k))
        self._syncing = False
        for x in widgets:
            x.blockSignals(False)
        f = np.linspace(1, min(self.fs / 2, 600.0), 500)
        self.dz_resp_curve.setData(f, _db(response(c, f)["bp"]))
        self.latency.setText(f"Muscle to controller delay: {latency_ms(c):.0f} ms")
        f = np.geomspace(8, 480, 300)
        for curve, g in zip(self.sw_curves, response(c, f).values()):
            curve.setData(f, _db(g))

    # ---------- eq ----------
    def _set_eq(self, gains) -> None:
        for sl, g in zip(self.eq_sliders, gains):
            sl.blockSignals(True)
            sl.setValue(g)
            sl.blockSignals(False)
        self._design_eq()

    def _design_eq(self) -> None:
        g = [sl.value() / 100 for sl in self.eq_sliders]
        self._eq_taps = signal.firwin2(EQ_TAPS, [0, *EQ_HZ, self.fs / 2], [0, *g, g[-1]], fs=self.fs)

    # ---------- processing ----------
    def _read(self) -> tuple[np.ndarray, np.ndarray | None]:
        if not self.src:
            x, self._pending = (np.concatenate(self._pending) if self._pending else np.empty((0, 2))), []
            return x, None
        x = self.src.read()
        if isinstance(self.src, EmulatedEMGSource) and len(x):
            self._demo_t += len(x) / self.fs
            if self._demo_t >= 2.5 * self._demo_i:  # a gesture every 2.5 s
                self.src.trigger(DEMO_CYCLE[self._demo_i % 3])
                self._demo_i += 1
        return x, getattr(self.src, "last_phase", None) if len(x) else None

    def _tick(self) -> None:
        self._sync()
        x, ph = self._read()
        if len(x):
            self._process(x, ph)
        i = self.tabs.currentIndex()
        if i in (0, 2, 4):
            self._spectra()
        if i == 0:
            self._stage_view()
        elif i == 1:
            self.wf_img.setImage(self.spec, autoLevels=False)
            self.wf_img.setRect(self._wf_rect)  # only maps pixels to Hz / seconds once the item holds an image
        elif i == 2:
            self.dz_before.setData(self.freqs, _db(self._avg[0]))
            self.dz_after.setData(self.freqs, _db(self._avg[3]))
        elif i == 4:
            ch = self.ch_box.currentIndex()
            self.eq_before.setData(self.freqs, _db(self._avg[0]))
            self.eq_after.setData(self.freqs, _db(self._eq_avg))
            t = np.linspace(-ENV_WINDOW_S, 0, self.env_buf.data.shape[1])
            self.eq_env_a.setData(t, self.env_buf.data[ch])
            self.eq_env_b.setData(t, self.env_buf.data[2 + ch])
        elif i == 3:
            for dots, db in zip(self.sw_dots, self._sw_db):
                dots.setData(self._sw_f, db)

    def _process(self, raw: np.ndarray, phase: np.ndarray | None) -> None:
        o = self.pipeline.process(raw)
        self.stages.push(np.stack([o.raw, o.hp, o.notch, o.bp, np.abs(o.bp), o.env]).transpose(0, 2, 1))
        self.phase.push((phase if phase is not None else np.zeros(len(raw)))[None, :])
        eq, self._eq_zi = signal.lfilter(self._eq_taps, [1.0], raw, axis=0, zi=self._eq_zi)
        eo = self.eq_pipeline.process(eq)
        self.eq_raw.push(eq.T)
        self.env_buf.push(np.concatenate([o.env.T, eo.env.T]))
        self._spec_column()
        if phase is not None:
            self._sweep_point()

    def _spectra(self) -> None:
        ch, w = self.ch_box.currentIndex(), np.hanning(N_FFT)
        amp = 2 * np.abs(np.fft.rfft(self.stages.data[:, ch] * w, axis=-1)) / w.sum()
        eq = 2 * np.abs(np.fft.rfft(self.eq_raw.data[ch] * w)) / w.sum()
        self._avg = amp if self._avg is None else 0.6 * self._avg + 0.4 * amp
        self._eq_avg = eq if self._eq_avg is None else 0.6 * self._eq_avg + 0.4 * eq

    def _stage_view(self) -> None:
        """Draw each stage over a grey ghost of the one before, and say in dB what that stage changed."""
        c = self.main.pcfg
        masks = [fn(self.freqs, c) for _, fn in BANDS]
        power = [[10 * np.log10(max(float((a[m] ** 2).sum()), 1e-12)) for m in masks] for a in self._avg]
        for i, (_, curve, ghost, label) in enumerate(self.psd):
            curve.setData(self.freqs, _db(self._avg[i]))
            if i == 0:
                label.setText(f"<span style='color:{DIM}'>input: nothing changed yet</span>")
                continue
            prev = self._avg[i - 1] if i != 5 else self._avg[4]
            ghost.setData(self.freqs, _db(prev))
            parts = []
            for (name, _), now, before in zip(BANDS, power[i], power[i - 1]):
                d = now - before
                col = FG if abs(d) < 1 else (COL_OK if d < 0 else COL_A)
                parts.append(f"{name} <b style='color:{col}'>{d:+.0f} dB</b>")
            label.setText("vs previous stage (grey): " + " &nbsp; ".join(parts))

    def _spec_column(self) -> None:
        ch, w = self.ch_box.currentIndex(), np.hanning(SPEC_NFFT)
        x = self.stages.data[self.wf_stage.currentIndex(), ch, -SPEC_NFFT:]
        col = _db(2 * np.abs(np.fft.rfft(x * w)) / w.sum())
        self.spec = np.roll(self.spec, -1, axis=0)
        self.spec[-1] = col

    def _sweep_point(self) -> None:
        n = int(LOCKIN_S * self.fs)
        ph = self.phase.data[0, -n:]
        d = np.diff(ph)
        if (d <= 0).any():  # start-up zeros or the sweep wrapped: window is not a clean chirp
            return
        f = float(d.mean() * self.fs / (2 * np.pi))
        if self._sw_f and f < self._sw_f[-1]:  # new sweep: start a fresh plot
            self._sw_f.clear()
            for db in self._sw_db:
                db.clear()
        self._sw_f.append(f)
        for db, stage in zip(self._sw_db, (1, 2, 3)):
            db.append(float(_db(gain_at(self.stages.data[stage, 0, -n:], ph))))

    def closeEvent(self, ev) -> None:
        self.timer.stop()
        self.closed.emit()
        super().closeEvent(ev)
