"""Main window: presenter controls, scopes, prosthetic view, metrics, event log."""
from __future__ import annotations

import threading
import time
from dataclasses import replace

import numpy as np
from PyQt6.QtCore import QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QMainWindow, QPushButton, QTabWidget, QTextEdit, QVBoxLayout, QWidget,
)

from .calibration import Calibration, Calibrator
from .control import ControlConfig, Event, ProstheticController
from .dsp import EMGPipeline, PipelineConfig
from .output import ServoOutput, list_ports
from .recorder import Recorder
from .render import HandWidget, ProstheticRenderer
from .scopes import RingBuffer, ScopeGrid, Timeline
from .sources import BleEMGSource, EMGSource, EmulatedEMGSource, PacketProtocol, ReplayEMGSource, scan
from .sources.emulated import DEMO_SCRIPT
from .theme import BG, COL_A, COL_ARTIFACT, COL_B, COL_CO, COL_OK, DIM, EDGE, FG, KIND_COLOR, PANEL

WINDOW_S = 4.0
CTRL_HZ = 100  # controller / timeline rate (envelope is decimated to this)
TICK_MS = 16  # ~60 FPS pull-process-draw loop
STAGE_VIEWS = (("All stages (stacked)", None), ("Raw", "raw"), ("High-pass", "hp"), ("Notch", "notch"), ("Band-pass", "bp"), ("Envelope", "env"))
STYLES = ("Proportional", "Ramp", "Pulse")

QSS = f"""
QWidget {{ background:{BG}; color:{FG}; font-size:13px; }}
QPushButton {{ background:{PANEL}; border:1px solid {EDGE}; padding:5px 12px; }}
QPushButton:checked {{ background:#dbe5fb; border-color:{COL_B}; }}
QPushButton:disabled {{ color:#9ca3af; }}
QComboBox, QDoubleSpinBox, QLineEdit {{ background:#ffffff; border:1px solid {EDGE}; padding:3px 6px; }}
QTabBar::tab {{ background:{PANEL}; padding:5px 12px; border:1px solid {EDGE}; }}
QTabBar::tab:selected {{ background:#ffffff; }}
QTextEdit {{ border:1px solid {EDGE}; font-family:monospace; font-size:12px; }}
QFrame#card {{ background:{PANEL}; border:1px solid {EDGE}; }}
"""


def _card(color: str) -> tuple[QFrame, QLabel]:
    f = QFrame()
    f.setObjectName("card")
    lab = QLabel()
    lab.setStyleSheet(f"color:{color}; background:transparent; font-size:14px;")
    QVBoxLayout(f).addWidget(lab)
    return f, lab


class MainWindow(QMainWindow):
    scan_done = pyqtSignal(list)
    scan_failed = pyqtSignal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("EMGine - dual-channel sEMG myoelectric control demo")
        self.setStyleSheet(QSS)
        self.resize(1500, 920)
        self.pcfg = PipelineConfig()
        self.controller = ProstheticController()
        self.calib = Calibration.default()
        self.calibrated = False
        self.source: EMGSource | None = None
        self.calibrator: Calibrator | None = None
        self.recorder: Recorder | None = None
        self.servo: ServoOutput | None = None
        self.events: list[Event] = []
        self._frozen = False
        self._frame = 0
        self._env = np.zeros(2)
        self._out = self.controller.snapshot()
        self._build_ui()
        self._build_chain(self.pcfg.fs)
        self.scan_done.connect(self._on_scan)
        self.scan_failed.connect(lambda m: self._error(f"BLE scan failed: {m}"))
        self.timer = QTimer(self)
        self.timer.setInterval(TICK_MS)
        self.timer.timeout.connect(self._tick)
        self.timer.start()

    # ---------- construction ----------
    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        col = QVBoxLayout(root)

        bar = QHBoxLayout()
        self.source_box = QComboBox()
        self.source_box.addItems(["Emulated", "Bluetooth LE", "Replay CSV…"])
        self.source_box.currentIndexChanged.connect(self._on_source_kind)
        self.dev_box = QComboBox()
        self.dev_box.setEditable(True)
        self.dev_box.setMinimumWidth(260)
        self.proto_edit = QLineEdit("configs/ble_default.json")
        self.scan_btn = QPushButton("Scan")
        self.scan_btn.clicked.connect(self._scan)
        self.connect_btn = QPushButton("Connect / Start")
        self.connect_btn.clicked.connect(self._toggle_connect)
        self.pause_btn = QPushButton("Pause (freeze view)")
        self.pause_btn.setCheckable(True)
        self.pause_btn.toggled.connect(self._on_pause)
        reset_btn = QPushButton("Reset")
        reset_btn.clicked.connect(self._reset)
        self.cal_btn = QPushButton("Capture Rest && Max Squeeze")
        self.cal_btn.clicked.connect(self._calibrate)
        self.rec_btn = QPushButton("Record")
        self.rec_btn.setCheckable(True)
        self.rec_btn.toggled.connect(self._on_record)
        self.status = QLabel("not connected")
        for w in (QLabel("Source"), self.source_box, self.dev_box, self.proto_edit, self.scan_btn, self.connect_btn, self.pause_btn, reset_btn, self.cal_btn, self.rec_btn):
            bar.addWidget(w)
        bar.addStretch()
        bar.addWidget(self.status)
        col.addLayout(bar)
        self.banner = QLabel("Choose a source and press Connect / Start.")
        self.banner.setStyleSheet(f"font-size:15px; font-weight:600; color:{DIM}; padding:2px 4px;")
        col.addWidget(self.banner)

        body = QHBoxLayout()
        col.addLayout(body, 1)
        left = QVBoxLayout()
        self.scopes = ScopeGrid(WINDOW_S)
        self.timeline = Timeline(WINDOW_S)
        left.addWidget(self.scopes, 5)
        left.addWidget(self.timeline, 2)
        body.addLayout(left, 11)

        right = QVBoxLayout()
        self.hand: ProstheticRenderer = HandWidget()
        right.addWidget(self.hand, 7)  # type: ignore[arg-type]
        cards = QHBoxLayout()
        (fa, self.card_a), (fb, self.card_b), (fc, self.card_c) = _card(COL_A), _card(COL_B), _card(COL_CO)
        for f in (fa, fb, fc):
            cards.addWidget(f)
        right.addLayout(cards)
        tabs = QTabWidget()
        tabs.addTab(self._emulator_tab(), "Emulator")
        tabs.addTab(self._filter_tab(), "Filters")
        tabs.addTab(self._control_tab(), "Control")
        right.addWidget(tabs)
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(90)
        right.addWidget(self.log, 2)
        body.addLayout(right, 9)
        self._on_source_kind(0)
        self._set_emulator_enabled(False)

    def _emulator_tab(self) -> QWidget:
        w = QWidget()
        g = QVBoxLayout(w)
        row1, row2 = QHBoxLayout(), QHBoxLayout()
        self.style_box = QComboBox()
        self.style_box.addItems(STYLES)
        self.emu_buttons: list[QWidget] = [self.style_box]
        row1.addWidget(QLabel("Squeeze style"))
        row1.addWidget(self.style_box)
        for text, fn in (
            ("Relax / Baseline", lambda: self._gesture("relax")),
            ("Muscle A squeeze", lambda: self._gesture(f"a_{self.style_box.currentText().lower()}")),
            ("Muscle B squeeze", lambda: self._gesture(f"b_{self.style_box.currentText().lower()}")),
        ):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, f=fn: f())
            row1.addWidget(b)
            self.emu_buttons.append(b)
        self.hum_box = QComboBox()
        self.hum_box.addItems(["Hum 50 Hz", "Hum 60 Hz", "Hum off"])
        self.hum_box.currentIndexChanged.connect(self._on_hum)
        row2.addWidget(self.hum_box)
        self.emu_buttons.append(self.hum_box)
        for text, fn in (
            ("Co-Contraction (A + B)", lambda: self._gesture("co_contraction")),
            ("Motion artifact", lambda: self._gesture("artifact")),
            ("Auto demo", self._auto_demo),
        ):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, f=fn: f())
            row2.addWidget(b)
            self.emu_buttons.append(b)
        g.addLayout(row1)
        g.addLayout(row2)
        return w

    def _filter_tab(self) -> QWidget:
        w = QWidget()
        g = QVBoxLayout(w)
        row = QHBoxLayout()
        self.stage_checks = {}
        for key, text in (("hp_on", "High-pass"), ("notch_on", "Notch"), ("bp_on", "Band-pass"), ("smooth_on", "Envelope smoothing")):
            cb = QCheckBox(text)
            cb.setChecked(True)
            cb.toggled.connect(lambda on, k=key: self._set_pipeline(**{k: on}))
            self.stage_checks[key] = cb
            row.addWidget(cb)
        g.addLayout(row)
        row = QHBoxLayout()
        self.notch_box = QComboBox()
        self.notch_box.addItems(["50", "60"])
        self.notch_box.currentTextChanged.connect(lambda t: self._set_pipeline(notch_hz=float(t)))
        self.q_spin = self._spin(5, 100, 30, 1, lambda v: self._set_pipeline(notch_q=v))
        self.env_spin = self._spin(5, 15, 8, 1, lambda v: self._set_pipeline(env_hz=v))
        self.view_box = QComboBox()
        self.view_box.addItems([n for n, _ in STAGE_VIEWS])
        self.view_box.currentIndexChanged.connect(lambda i: self.scopes.set_view(STAGE_VIEWS[i][1]))
        self.auto_cb = QCheckBox("Auto-scale Y")
        self.auto_cb.toggled.connect(self.scopes.set_autoscale)
        for label, wdg in (("Notch Hz", self.notch_box), ("Q", self.q_spin), ("Env Hz", self.env_spin), ("View", self.view_box)):
            row.addWidget(QLabel(label))
            row.addWidget(wdg)
        row.addWidget(self.auto_cb)
        g.addLayout(row)
        return w

    def _control_tab(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        d = ControlConfig()
        f.addRow("Squeeze threshold", self._spin(0.05, 0.6, d.on_threshold, 0.01, lambda v: self._set_control(on_threshold=v, off_threshold=round(v * 0.6, 3))))
        f.addRow("Co-contraction threshold", self._spin(0.1, 1.0, d.co_threshold, 0.01, lambda v: self._set_control(co_threshold=v)))
        f.addRow("Co-contraction window (s)", self._spin(0.02, 0.5, d.co_window_s, 0.01, lambda v: self._set_control(co_window_s=v)))
        self.port_box = QComboBox()
        self.port_box.setEditable(True)
        self.port_box.addItems(list_ports())
        self.servo_cb = QCheckBox("Send to servo board")
        self.servo_cb.toggled.connect(self._on_servo)
        row = QHBoxLayout()
        row.addWidget(self.port_box, 1)
        row.addWidget(self.servo_cb)
        f.addRow("Serial port", row)
        return w

    @staticmethod
    def _spin(lo: float, hi: float, val: float, step: float, slot) -> QDoubleSpinBox:
        s = QDoubleSpinBox()
        s.setRange(lo, hi)
        s.setSingleStep(step)
        s.setValue(val)
        s.valueChanged.connect(slot)
        return s

    def _build_chain(self, fs: float) -> None:
        self.pcfg = replace(self.pcfg, fs=fs)
        self.pipeline = EMGPipeline(self.pcfg)
        self.dec = max(1, round(fs / CTRL_HZ))
        self.stage_buf = RingBuffer((5, 2), int(WINDOW_S * fs))
        self.act_buf = RingBuffer((3,), int(WINDOW_S * fs / self.dec))
        self._n = 0
        self.controller.reset()
        self._out = self.controller.snapshot()
        self.events.clear()
        self.scopes.set_config(self.pcfg)

    # ---------- source handling ----------
    def _on_source_kind(self, i: int) -> None:
        for w in (self.dev_box, self.proto_edit, self.scan_btn):
            w.setVisible(i == 1)

    def _scan(self) -> None:
        self.banner.setText("Scanning for BLE devices…")
        uuid = None
        try:
            uuid = PacketProtocol.load(self.proto_edit.text()).service_uuid
        except Exception as e:
            self._error(e)
            return

        def work() -> None:
            try:
                self.scan_done.emit(scan(4.0, uuid))
            except Exception as e:
                self.scan_failed.emit(str(e))

        threading.Thread(target=work, daemon=True).start()

    def _on_scan(self, found: list) -> None:
        self.dev_box.clear()
        for name, addr in found:
            self.dev_box.addItem(f"{name} — {addr}", addr)
        self.banner.setText(f"Found {len(found)} BLE device(s)." if found else "No BLE devices found — check the sensor is on, or use Emulated.")

    def _ble_address(self) -> str:
        i = self.dev_box.currentIndex()
        if i >= 0 and self.dev_box.currentText() == self.dev_box.itemText(i):
            return self.dev_box.itemData(i)
        return self.dev_box.currentText().strip()

    def _toggle_connect(self) -> None:
        if self.source:
            self._disconnect()
            return
        kind = self.source_box.currentIndex()
        try:
            if kind == 0:
                src: EMGSource = EmulatedEMGSource()
            elif kind == 1:
                src = BleEMGSource(self._ble_address(), PacketProtocol.load(self.proto_edit.text()))
            else:
                path, _ = QFileDialog.getOpenFileName(self, "Open recording", "recordings", "CSV (*.csv)")
                if not path:
                    return
                src = ReplayEMGSource(path)
            src.start()
        except Exception as e:
            self._error(e)
            return
        self.source = src
        self._build_chain(src.fs)
        self._on_hum()
        self.connect_btn.setText("Disconnect")
        self._set_emulator_enabled(isinstance(src, EmulatedEMGSource))
        self.banner.setStyleSheet(f"font-size:15px; font-weight:600; color:{FG}; padding:2px 4px;")
        self.banner.setText("Streaming. Press 'Capture Rest & Max Squeeze' to calibrate." if kind else "Streaming (emulated). Use the Emulator tab, or Auto demo.")
        if kind == 1:
            self.banner.setText("Connecting to BLE device… then calibrate rest & max squeeze.")
        self._log(Event(0.0, "info", f"Source started: {self.source_box.currentText()} @ {src.fs:g} Hz"))

    def _disconnect(self) -> None:
        if self.rec_btn.isChecked():
            self.rec_btn.setChecked(False)
        if self.source:
            self.source.stop()
        self.source = self.calibrator = None
        self.connect_btn.setText("Connect / Start")
        self._set_emulator_enabled(False)
        self.status.setText("not connected")
        self.banner.setText("Disconnected.")

    def _error(self, e) -> None:
        msg = str(e) or type(e).__name__
        self.banner.setStyleSheet(f"font-size:15px; font-weight:600; color:{COL_ARTIFACT}; padding:2px 4px;")
        self.banner.setText(f"Error: {msg}")
        self._log(Event(self.controller.t, "artifact", f"ERROR: {msg}"))

    def _set_emulator_enabled(self, on: bool) -> None:
        for w in self.emu_buttons:
            w.setEnabled(on)

    # ---------- presenter actions ----------
    def _emu(self) -> EmulatedEMGSource:
        if not isinstance(self.source, EmulatedEMGSource):
            raise RuntimeError("emulator controls need the Emulated source")
        return self.source

    def _gesture(self, name: str) -> None:
        self._emu().trigger(name)
        if name != "artifact":  # artifact injections are logged from the source's own markers
            self._log(Event(self.controller.t, "info", f"Emulator: {name.replace('_', ' ')}"))

    def _auto_demo(self) -> None:
        secs = self._emu().play_script()
        self._log(Event(self.controller.t, "info", f"Auto demo started ({secs:.0f} s): {', '.join(DEMO_SCRIPT)}"))

    def _on_hum(self) -> None:
        if isinstance(self.source, EmulatedEMGSource):
            self.source.hum_hz = (50.0, 60.0, 0.0)[self.hum_box.currentIndex()]

    def _on_pause(self, on: bool) -> None:
        self._frozen = on
        self.pause_btn.setText("Resume" if on else "Pause (freeze view)")

    def _reset(self) -> None:
        if self.source:
            self.source.reset()
        self.pipeline.reset()
        self._build_chain(self.pcfg.fs)
        self.calibrator = None
        if self.pause_btn.isChecked():
            self.pause_btn.setChecked(False)

    def _calibrate(self) -> None:
        if not self.source:
            self._error("connect a source before calibrating")
            return
        self.calibrator = Calibrator(self.source.fs)
        self._calib_phase_started()

    def _calib_phase_started(self) -> None:
        c = self.calibrator
        self.banner.setStyleSheet(f"font-size:15px; font-weight:600; color:{COL_OK}; padding:2px 4px;")
        self.banner.setText(c.prompt)
        if isinstance(self.source, EmulatedEMGSource):  # the emulator plays the presenter
            self.source.trigger(("relax", "a_max", "b_max")[c.phase])

    def _on_record(self, on: bool) -> None:
        if on:
            if not self.source:
                self.rec_btn.setChecked(False)
                self._error("connect a source before recording")
                return
            self.recorder = Recorder("recordings", self.source.fs, self.pcfg, self.calib)
            self._log(Event(self.controller.t, "info", f"Recording → {self.recorder.csv_path}"))
        elif self.recorder:
            path = self.recorder.close(self.events)
            self.recorder = None
            self._log(Event(self.controller.t, "info", f"Saved {path} (+ .json events)"))

    def _on_servo(self, on: bool) -> None:
        if self.servo:
            self.servo.close()
            self.servo = None
        if on:
            try:
                self.servo = ServoOutput(self.port_box.currentText().strip())
            except Exception as e:
                self.servo_cb.setChecked(False)
                self._error(f"Servo board: {e}")
                return
        self._log(Event(self.controller.t, "info", "Servo output " + ("on" if on else "off")))

    def _set_pipeline(self, **kw) -> None:
        try:
            self.pcfg = replace(self.pcfg, **kw)
            self.pipeline.configure(self.pcfg)
        except ValueError as e:
            self._error(e)
            return
        self.scopes.set_config(self.pcfg)
        self._log(Event(self.controller.t, "info", "Filter: " + ", ".join(f"{k}={v}" for k, v in kw.items())))

    def _set_control(self, **kw) -> None:
        try:
            self.controller.cfg = replace(self.controller.cfg, **kw)
        except ValueError as e:
            self._error(e)

    # ---------- main loop ----------
    def _tick(self) -> None:
        if not self.source:
            return
        try:
            raw = self.source.read()
            if len(raw):
                self._process(raw)
        except Exception as e:
            self._disconnect()
            self._error(e)
            return
        st = self.source.status
        self.status.setStyleSheet(f"color:{COL_OK if st == 'streaming' else COL_ARTIFACT if st.startswith('error') else COL_A}; font-weight:700;")
        self.status.setText(f"{st} · {self.source.fs:g} Hz" + ("" if self.calibrated else " · uncalibrated"))
        self._frame += 1
        if self.servo and self._frame % 2 == 0:  # ~30 Hz to the board
            try:
                self.servo.send(self._out.grip, self._out.rotation)
            except Exception as e:
                self.servo_cb.setChecked(False)
                self._error(f"Servo board: {e}")
        if self._frozen:
            return
        self.hand.set_state(self._out)
        if self._frame % 2 == 0:
            self.scopes.update_data(self.stage_buf.data)
            self.timeline.update_data(self.act_buf.data, self.events, self.controller.t)
        if self._frame % 4 == 0:
            self._update_cards()

    def _process(self, raw: np.ndarray) -> None:
        out = self.pipeline.process(raw)
        self.stage_buf.push(np.stack(out).transpose(0, 2, 1))
        act = self.calib.normalise(out.env)
        act[self._n + np.arange(len(raw)) < self.pipeline.settle_samples] = 0.0  # filters settling: must not drive the prosthetic
        self._env = out.env[-1]
        if self.calibrator:
            self._feed_calibration(out.env)
        rows = []
        for a in act[(-self._n) % self.dec::self.dec]:
            c = self.controller.update(a, self.dec / self.pipeline.cfg.fs)
            for e in c.events:
                self._log(e)
            rows.append((a[0] * 100, a[1] * 100, 100.0 if c.co_active else 0.0))
            self._out = c
        if rows:
            self.act_buf.push(np.array(rows).T)
        self._n += len(raw)
        if self.recorder:
            self.recorder.write(raw, out.env, act)
        if isinstance(self.source, EmulatedEMGSource):
            for t in self.source.pop_artifact_times():
                self._log(Event(t, "artifact", "Motion artifact injected"))

    def _feed_calibration(self, env: np.ndarray) -> None:
        cal = self.calibrator
        before = cal.phase
        try:
            result = cal.feed(env)
        except ValueError as e:
            self.calibrator = None
            self._error(f"Calibration failed: {e}")
            return
        if result:
            self.calib, self.calibrated, self.calibrator = result, True, None
            self.banner.setStyleSheet(f"font-size:15px; font-weight:600; color:{FG}; padding:2px 4px;")
            self.banner.setText("Calibrated.")
            self._log(Event(self.controller.t, "calibration", f"Calibrated: rest {result.rest[0]:.3f}/{result.rest[1]:.3f} mV, max {result.peak[0]:.3f}/{result.peak[1]:.3f} mV"))
        elif cal.phase != before:
            self._calib_phase_started()

    def _update_cards(self) -> None:
        o = self._out
        state = lambda i: "active" if o.active[i] else "idle"
        self.card_a.setText(f"<b>Muscle A (flexor)</b><br>{self._env[0]:.3f} mV<br><span style='font-size:22px'><b>{o.act[0]:.0%}</b></span> {state(0)}")
        self.card_b.setText(f"<b>Muscle B (extensor)</b><br>{self._env[1]:.3f} mV<br><span style='font-size:22px'><b>{o.act[1]:.0%}</b></span> {state(1)}")
        self.card_c.setText(f"<b>Co-contraction</b><br>{'detected' if o.co_active else 'none'}<br>Mode<br><span style='font-size:18px'><b>{'wrist rotation' if o.rotate_mode else 'hand'}</b></span>")

    def _log(self, e: Event) -> None:
        if e.kind != "info" or e.t:
            pass
        self.events.append(e)
        mm, ss = divmod(e.t, 60)
        self.log.append(f"<span style='color:{DIM}'>[{int(mm):02d}:{ss:04.1f}]</span> <span style='color:{KIND_COLOR[e.kind]}'>{e.text}</span>")

    def closeEvent(self, ev) -> None:
        if self.rec_btn.isChecked():
            self.rec_btn.setChecked(False)
        self.servo_cb.setChecked(False)
        if self.source:
            self.source.stop()
        super().closeEvent(ev)
