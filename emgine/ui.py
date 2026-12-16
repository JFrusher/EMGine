"""Main window: presenter controls, scopes, prosthetic view, metrics, event log."""
from __future__ import annotations

import threading
import time
from dataclasses import replace

import numpy as np
from PyQt6.QtCore import QEvent, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractSpinBox, QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QMainWindow, QPushButton, QSlider, QSpinBox, QTabWidget, QTextEdit, QVBoxLayout, QWidget,
)

from .calibration import Calibration, Calibrator
from .control import ControlConfig, Event, ProstheticController

MANUAL_RATE = 0.5  # grip travel/s at full drive in Manual mode: tap = small step, hold = ~2 s full travel
from .dsp import SETTLE_S, EMGPipeline, PipelineConfig
from .game import Game
from .lab import SignalLab
from .output import ServoOutput, list_ports
from .recorder import Recorder
from .render import HandWidget, ProstheticRenderer
from .scopes import RingBuffer, ScopeGrid, Timeline
from .sources import BleEMGSource, EMGSource, EmulatedEMGSource, ManualEMGSource, PacketProtocol, ReplayEMGSource, scan
from .sources.emulated import DEMO_SCRIPT
from .theme import BG, COL_A, COL_ARTIFACT, COL_B, COL_CO, COL_OK, DIM, EDGE, FG, KIND_COLOR, PANEL

WINDOW_S = 4.0
CTRL_HZ = 100  # controller / timeline rate (envelope is decimated to this)
TICK_MS = 16  # ~60 FPS pull-process-draw loop
STAGE_VIEWS = (("All stages (stacked)", None), ("Raw", "raw"), ("High-pass", "hp"), ("Notch", "notch"), ("Band-pass", "bp"), ("Envelope", "env"))
STYLES = ("Proportional", "Ramp", "Pulse")
SOURCES = ("Emulated", "Manual (buttons / keys)", "Bluetooth LE", "Replay file…")
# what each audience sees besides the hand (attribute names on MainWindow)
AUDIENCES = {
    "Kids": (),
    "General": ("scope_area", "cards_w", "tabs"),
    "Engineer": ("scope_area", "cards_w", "tabs", "log", "advanced_w"),
}
BANNER_HINT = {
    "Emulated": "Streaming (emulated). Keys: A / B squeeze, C co-contraction, X artifact. Or use the Emulator tab / Auto demo.",
    "Manual (buttons / keys)": "Hold keys A / B (or the buttons) to squeeze: tap = small step, hold = keeps moving. C = both muscles = switch hand / wrist.",
    "Bluetooth LE": "Connecting to BLE device… then calibrate rest & max squeeze.",
    "Replay file…": "Replaying the recording (calibrated automatically from its own rest and peak levels).",
}

QSS = f"""
QWidget {{ background:{BG}; color:{FG}; }}
QPushButton {{ background:{PANEL}; border:1px solid {EDGE}; padding:5px 12px; }}
QPushButton:checked {{ background:#dbe5fb; border-color:{COL_B}; }}
QPushButton:disabled {{ color:#9ca3af; }}
QComboBox, QDoubleSpinBox, QLineEdit {{ background:#ffffff; border:1px solid {EDGE}; padding:3px 6px; }}
QTabBar::tab {{ background:{PANEL}; padding:5px 12px; border:1px solid {EDGE}; }}
QTabBar::tab:selected {{ background:#ffffff; }}
QTextEdit {{ border:1px solid {EDGE}; font-family:monospace; }}
QFrame#card {{ background:{PANEL}; border:1px solid {EDGE}; }}
"""


def _card(color: str) -> tuple[QFrame, QLabel]:
    f = QFrame()
    f.setObjectName("card")
    lab = QLabel()
    lab.setStyleSheet(f"color:{color}; background:transparent;")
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
        self.lab: SignalLab | None = None
        self.kiosk = False
        self.game = Game()
        self._gs = None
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
        QApplication.instance().installEventFilter(self)

    def _banner_color(self, color: str) -> None:
        self.banner.setStyleSheet(f"color:{color}; padding:2px 4px;")

    # ---------- construction ----------
    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        col = QVBoxLayout(root)

        self.bar_w = QWidget()
        bar = QHBoxLayout(self.bar_w)
        bar.setContentsMargins(0, 0, 0, 0)
        self.source_box = QComboBox()
        self.source_box.addItems(SOURCES)
        self.source_box.currentIndexChanged.connect(self._on_source_kind)
        self.dev_box = QComboBox()
        self.dev_box.setEditable(True)
        self.dev_box.setMinimumWidth(260)
        self.proto_edit = QLineEdit("configs/ble_default.json")
        self.ch_a, self.ch_b = QSpinBox(), QSpinBox()
        for sb, v in ((self.ch_a, 0), (self.ch_b, 1)):
            sb.setRange(0, 63)
            sb.setValue(v)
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
        self.lab_btn = QPushButton("Signal Lab")
        self.lab_btn.clicked.connect(self._open_lab)
        self.audience_box = QComboBox()
        self.audience_box.addItems(list(AUDIENCES))
        self.audience_box.setCurrentText("Engineer")
        self.audience_box.currentTextChanged.connect(self._on_audience)
        self.game_cb = QCheckBox("Grasp challenges")
        self.game_cb.toggled.connect(self._on_game)
        self.next_btn = QPushButton("Next object")
        self.next_btn.setEnabled(False)
        self.next_btn.clicked.connect(lambda: self.game.skip())
        self.ch_label = [QLabel("Ch A"), QLabel("Ch B")]
        self.status = QLabel("not connected")
        self.advanced_w = QWidget()  # engineer-only controls
        adv = QHBoxLayout(self.advanced_w)
        adv.setContentsMargins(0, 0, 0, 0)
        for w in (self.pause_btn, reset_btn, self.cal_btn, self.rec_btn):
            adv.addWidget(w)
        for w in (QLabel("Source"), self.source_box, self.dev_box, self.proto_edit, self.scan_btn, self.ch_label[0], self.ch_a, self.ch_label[1], self.ch_b, self.connect_btn, self.advanced_w, self.lab_btn, QLabel("Audience"), self.audience_box, self.game_cb, self.next_btn):
            bar.addWidget(w)
        bar.addStretch()
        bar.addWidget(self.status)
        col.addWidget(self.bar_w)
        self.banner = QLabel("Choose a source and press Connect / Start.")
        self._banner_color(DIM)
        col.addWidget(self.banner)

        body = QHBoxLayout()
        col.addLayout(body, 1)
        self.scope_area = QWidget()
        left = QVBoxLayout(self.scope_area)
        left.setContentsMargins(0, 0, 0, 0)
        self.scopes = ScopeGrid(WINDOW_S)
        self.timeline = Timeline(WINDOW_S)
        left.addWidget(self.scopes, 5)
        left.addWidget(self.timeline, 2)
        body.addWidget(self.scope_area, 11)

        right = QVBoxLayout()
        self.hand: ProstheticRenderer = HandWidget()
        right.addWidget(self.hand, 7)  # type: ignore[arg-type]
        right.addWidget(self._manual_panel())
        self.cards_w = QWidget()
        cards = QHBoxLayout(self.cards_w)
        cards.setContentsMargins(0, 0, 0, 0)
        (fa, self.card_a), (fb, self.card_b), (fc, self.card_c) = _card(COL_A), _card(COL_B), _card(COL_CO)
        for f in (fa, fb, fc):
            cards.addWidget(f)
        right.addWidget(self.cards_w)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._emulator_tab(), "Emulator")
        self.tabs.addTab(self._filter_tab(), "Filters")
        self.tabs.addTab(self._control_tab(), "Control")
        right.addWidget(self.tabs)
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(90)
        right.addWidget(self.log, 2)
        body.addLayout(right, 9)
        self._on_source_kind(0)
        self._on_audience("Engineer")
        self._set_emulator_enabled(False)

    def _manual_panel(self) -> QWidget:
        """Press-and-hold muscle buttons (or keys A / B) for the Manual source: no electrodes needed."""
        self.manual_w = QWidget()
        row = QHBoxLayout(self.manual_w)
        row.setContentsMargins(0, 0, 0, 0)
        self.hold_btns = []
        for i, (text, color) in enumerate((("Squeeze A  [A key]", COL_A), ("Squeeze B  [B key]", COL_B), ("Both  [C key]", COL_CO))):
            b = QPushButton(text)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setMinimumHeight(72)
            f = b.font()
            f.setPointSizeF(f.pointSizeF() * 1.5)
            b.setFont(f)
            b.setStyleSheet(f"QPushButton {{ border:1px solid {color}; }} QPushButton:pressed {{ background:{color}; color:{BG}; }}")
            b.pressed.connect(lambda i=i: self._hold(i, True))
            b.released.connect(lambda i=i: self._hold(i, False))
            self.hold_btns.append(b)
            row.addWidget(b, 3)
        self.strength = QSlider(Qt.Orientation.Horizontal)
        self.strength.setRange(20, 100)
        self.strength.setValue(100)
        self.strength.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        row.addWidget(QLabel("Strength"))
        row.addWidget(self.strength, 2)
        return self.manual_w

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
            cb.toggled.connect(lambda on, k=key: self.set_pipeline(**{k: on}))
            self.stage_checks[key] = cb
            row.addWidget(cb)
        g.addLayout(row)
        row = QHBoxLayout()
        self.notch_box = QComboBox()
        self.notch_box.addItems(["50", "60"])
        self.notch_box.currentTextChanged.connect(lambda t: self.set_pipeline(notch_hz=float(t)))
        self.q_spin = self._spin(5, 100, 30, 1, lambda v: self.set_pipeline(notch_q=v))
        self.env_spin = self._spin(5, 15, 8, 1, lambda v: self.set_pipeline(env_hz=v))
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
        f.addRow("Wrist speed (x hand)", self._spin(0.1, 1.5, d.wrist_ratio, 0.05, lambda v: self._set_control(wrist_ratio=v)))
        f.addRow("Lock hold (s)", self._spin(0.4, 3.0, d.lock_hold_s, 0.1, lambda v: self._set_control(lock_hold_s=v)))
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
        self.game, self._gs = Game(), None
        self.events.clear()
        self.scopes.set_config(self.pcfg)
        if self.lab:
            try:
                self.lab.rebuild()
            except Exception as e:
                self._error(f"Signal Lab: {e}")

    # ---------- source handling ----------
    def _on_source_kind(self, i: int) -> None:
        kind = SOURCES[i]
        for w in (self.dev_box, self.proto_edit, self.scan_btn):
            w.setVisible(kind == "Bluetooth LE")
        for w in (self.ch_a, self.ch_b, *self.ch_label):
            w.setVisible(kind == "Replay file…")
        self.manual_w.setVisible(kind == SOURCES[1])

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
            self.dev_box.addItem(f"{name} ({addr})", addr)
        self.banner.setText(f"Found {len(found)} BLE device(s)." if found else "No BLE devices found. Check the sensor is on, or use Emulated.")

    def _ble_address(self) -> str:
        i = self.dev_box.currentIndex()
        if i >= 0 and self.dev_box.currentText() == self.dev_box.itemText(i):
            return self.dev_box.itemData(i)
        return self.dev_box.currentText().strip()

    def _toggle_connect(self) -> None:
        if self.source:
            self._disconnect()
            return
        kind = self.source_box.currentText()
        calib = Calibration.default()
        manual = kind == SOURCES[1]
        self.controller.cfg = replace(self.controller.cfg, rate=MANUAL_RATE if manual else ControlConfig().rate)
        try:
            if kind == SOURCES[0]:
                src: EMGSource = EmulatedEMGSource()
            elif kind == SOURCES[1]:
                src = ManualEMGSource()
            elif kind == SOURCES[2]:
                src = BleEMGSource(self._ble_address(), PacketProtocol.load(self.proto_edit.text()))
            else:
                path, _ = QFileDialog.getOpenFileName(self, "Open recording", "recordings", "Recordings (*.csv *.mat)")
                if not path:
                    return
                src = ReplayEMGSource(path, channels=(self.ch_a.value(), self.ch_b.value()))
                cfg = replace(self.pcfg, fs=src.fs)
                env = EMGPipeline(cfg).process(src.samples[: int(120 * src.fs)]).env
                calib = Calibration.from_envelope(env[round(SETTLE_S * src.fs):])
            src.start()
        except Exception as e:
            self._error(e)
            return
        self.source = src
        self.calib, self.calibrated = calib, kind == SOURCES[3]
        self._build_chain(src.fs)
        self._on_hum()
        self.connect_btn.setText("Disconnect")
        self._set_emulator_enabled(src.scripted)
        self._banner_color(FG)
        self.banner.setText(BANNER_HINT[kind] if kind != SOURCES[2] else "Connecting to BLE device… then press 'Capture Rest & Max Squeeze'.")
        self._log(Event(0.0, "info", f"Source started: {kind} @ {src.fs:g} Hz"))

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
        self._banner_color(COL_ARTIFACT)
        self.banner.setText(f"Error: {msg}")
        self._log(Event(self.controller.t, "artifact", f"ERROR: {msg}"))

    def _set_emulator_enabled(self, on: bool) -> None:
        for w in self.emu_buttons:
            w.setEnabled(on)

    # ---------- presenter actions ----------
    def _emu(self) -> EmulatedEMGSource:
        if not (isinstance(self.source, EmulatedEMGSource) and self.source.scripted):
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
        self._banner_color(COL_OK)
        self.banner.setText(c.prompt)
        if self.source.scripted:  # the emulator plays the presenter
            self.source.trigger(("relax", "a_max", "b_max")[c.phase])

    def _on_record(self, on: bool) -> None:
        if on:
            if not self.source:
                self.rec_btn.setChecked(False)
                self._error("connect a source before recording")
                return
            self.recorder = Recorder("recordings", self.source.fs, self.pcfg, self.calib)
            self._log(Event(self.controller.t, "info", f"Recording to {self.recorder.csv_path}"))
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

    def set_pipeline(self, log: bool = True, **kw) -> None:
        """Retune the live filters (also used by the Signal Lab); widgets and scope titles follow."""
        try:
            self.pcfg = replace(self.pcfg, **kw)
            self.pipeline.configure(self.pcfg)
        except ValueError as e:
            self._error(e)
            return
        self.scopes.set_config(self.pcfg)
        self._sync_filter_widgets()
        if log:
            self._log(Event(self.controller.t, "info", "Filter: " + ", ".join(f"{k}={v}" for k, v in kw.items())))

    def _sync_filter_widgets(self) -> None:
        c = self.pcfg
        for key, cb in self.stage_checks.items():
            cb.blockSignals(True)
            cb.setChecked(getattr(c, key))
            cb.blockSignals(False)
        for w, v in ((self.notch_box, f"{c.notch_hz:g}"), (self.q_spin, c.notch_q), (self.env_spin, c.env_hz)):
            w.blockSignals(True)
            w.setCurrentText(v) if isinstance(w, QComboBox) else w.setValue(v)
            w.blockSignals(False)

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
        self.status.setStyleSheet(f"color:{COL_OK if st == 'streaming' else COL_ARTIFACT if st.startswith('error') else COL_A};")
        self.status.setText(f"{st}, {self.source.fs:g} Hz" + ("" if self.calibrated else ", uncalibrated"))
        self._frame += 1
        if self.servo and self._frame % 2 == 0:  # ~30 Hz to the board
            try:
                self.servo.send(self._out.grip, self._out.rotation, self._gs.force if self._gs else 0.0)
            except Exception as e:
                self.servo_cb.setChecked(False)
                self._error(f"Servo board: {e}")
        if self._frozen:
            return
        self.hand.set_state(self._out, self._gs)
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
            if self.game_cb.isChecked():
                self._gs = self.game.update(c.grip, c.rotation, self.dec / self.pipeline.cfg.fs)
        if rows:
            self.act_buf.push(np.array(rows).T)
        self._n += len(raw)
        if self.lab:
            self.lab.feed(raw)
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
            self._banner_color(FG)
            self.banner.setText("Calibrated.")
            self._log(Event(self.controller.t, "calibration", f"Calibrated: rest {result.rest[0]:.3f}/{result.rest[1]:.3f} mV, max {result.peak[0]:.3f}/{result.peak[1]:.3f} mV"))
        elif cal.phase != before:
            self._calib_phase_started()

    def _update_cards(self) -> None:
        o = self._out
        state = lambda i: "active" if o.active[i] else "idle"
        self.card_a.setText(f"Muscle A (flexor)<br>{self._env[0]:.3f} mV<br>{o.act[0]:.0%} {state(0)}")
        self.card_b.setText(f"Muscle B (extensor)<br>{self._env[1]:.3f} mV<br>{o.act[1]:.0%} {state(1)}")
        self.card_c.setText(f"Co-contraction<br>{'detected' if o.co_active else 'none'}<br>Mode: {'wrist rotation' if o.rotate_mode else 'hand'}")

    def _log(self, e: Event) -> None:
        if e.kind != "info" or e.t:
            pass
        self.events.append(e)
        mm, ss = divmod(e.t, 60)
        self.log.append(f"<span style='color:{DIM}'>[{int(mm):02d}:{ss:04.1f}]</span> <span style='color:{KIND_COLOR[e.kind]}'>{e.text}</span>")

    # ---------- audience, games, manual input, lab ----------
    def _on_audience(self, name: str) -> None:
        shown = AUDIENCES[name]
        for attr in ("scope_area", "cards_w", "tabs", "log", "advanced_w"):
            getattr(self, attr).setVisible(attr in shown)
        self.hand.set_simple(name == "Kids")
        if name == "Kids":
            self.game_cb.setChecked(True)

    def _on_game(self, on: bool) -> None:
        self._gs = None
        self.next_btn.setEnabled(on)

    def _hold(self, i: int, on: bool) -> None:
        """Muscle 0 = A, 1 = B, 2 = both (co-contraction)."""
        if isinstance(self.source, ManualEMGSource):
            for m in ((0, 1) if i == 2 else (i,)):
                self.source.levels[m] = self.strength.value() / 100 if on else 0.0

    def _key(self, ev, on: bool) -> bool:
        k = ev.key()
        if ev.isAutoRepeat() or self.source is None:
            return False
        if isinstance(self.source, ManualEMGSource):  # hold = sustained squeeze, tap = short burst
            i = {Qt.Key.Key_A: 0, Qt.Key.Key_B: 1, Qt.Key.Key_C: 2}.get(k)
            if i is None:
                return False
            self._hold(i, on)
            self.hold_btns[i].setDown(on)
            return True
        gesture = {Qt.Key.Key_A: f"a_{self.style_box.currentText().lower()}", Qt.Key.Key_B: f"b_{self.style_box.currentText().lower()}", Qt.Key.Key_C: "co_contraction", Qt.Key.Key_X: "artifact"}.get(k)
        if gesture is None or not self.source.scripted:
            return False
        if on:  # emulator: each press seeds one gesture with its own build and fall
            self._gesture(gesture)
        return True

    def eventFilter(self, obj, ev) -> bool:
        """Demo keys work whatever has focus, except while typing in a text field (a focused combo box would eat them)."""
        if ev.type() in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            fw = QApplication.focusWidget()
            typing = isinstance(fw, (QLineEdit, QAbstractSpinBox, QTextEdit)) or (isinstance(fw, QComboBox) and fw.isEditable())
            pressed = ev.type() == QEvent.Type.KeyPress
            if self.kiosk and pressed and ev.key() == Qt.Key.Key_Escape:
                self.close()
                return True
            if not typing and self._key(ev, pressed):
                return True
        return super().eventFilter(obj, ev)

    def changeEvent(self, ev) -> None:
        if ev.type() == QEvent.Type.ActivationChange and not self.isActiveWindow() and isinstance(self.source, ManualEMGSource):
            self.source.levels[:] = [0.0, 0.0]  # a key released in another window must not leave a muscle squeezed
            for b in self.hold_btns:
                b.setDown(False)
        super().changeEvent(ev)

    def _open_lab(self) -> None:
        if self.lab:
            self.lab.raise_()
            return
        try:
            self.lab = SignalLab(self)
        except Exception as e:
            self._error(f"Signal Lab: {e}")
            return
        self.lab.closed.connect(lambda: setattr(self, "lab", None))
        self.lab.show()

    def connect_manual(self) -> None:
        """Start on the keyboard source so A / B / C work straight away (the banner lists the keys)."""
        self.source_box.setCurrentText(SOURCES[1])
        self._toggle_connect()

    def start_kiosk(self) -> None:
        """Unattended exhibit: fullscreen, kids view, manual source, challenges on; Esc quits."""
        self.kiosk = True
        self.audience_box.setCurrentText("Kids")
        self.connect_manual()
        self.bar_w.hide()
        self.showFullScreen()

    def closeEvent(self, ev) -> None:
        QApplication.instance().removeEventFilter(self)
        if self.lab:
            self.lab.close()
        if self.rec_btn.isChecked():
            self.rec_btn.setChecked(False)
        self.servo_cb.setChecked(False)
        if self.source:
            self.source.stop()
        super().closeEvent(ev)
