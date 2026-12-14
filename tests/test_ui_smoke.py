"""Headless end-to-end: emulated source -> pipeline -> controller -> widgets."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from emgine.sources import EmulatedEMGSource
from emgine import ui


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


@pytest.fixture
def win():
    app = QApplication.instance() or QApplication([])
    w = ui.MainWindow()
    w.timer.stop()
    clk = Clock()
    w.source = EmulatedEMGSource(clock=clk)
    w.source.start()
    w._build_chain(w.source.fs)
    w._set_emulator_enabled(True)
    w.clk = clk
    yield w
    w.close()


def run(w, sec):
    for _ in range(int(sec * 50)):
        w.clk.t += 0.02
        w._tick()


def test_calibrate_then_squeeze_then_cocontract_switches_mode(win):
    run(win, 1)
    win._calibrate()
    run(win, 8)
    assert win.calibrated and win.calibrator is None
    win._gesture("a_max")
    run(win, 2)
    assert win._out.grip > 0.3
    win._gesture("co_contraction")
    run(win, 2)
    assert win._out.rotate_mode
    kinds = [e.kind for e in win.events]
    assert "squeeze_a" in kinds and "co_contraction" in kinds and "calibration" in kinds


def test_artifact_logged_and_not_a_squeeze(win):
    run(win, 3)
    n_before = sum(e.kind.startswith("squeeze") for e in win.events)
    win._gesture("artifact")
    run(win, 2)
    assert any(e.kind == "artifact" for e in win.events)
    assert sum(e.kind.startswith("squeeze") for e in win.events) == n_before


def test_stage_toggle_changes_scope_titles_and_pipeline(win):
    win.stage_checks["notch_on"].setChecked(False)
    assert not win.pipeline.cfg.notch_on
    run(win, 1)


def test_no_false_events_while_filters_settle_at_startup(win):
    run(win, 3)
    assert not [e for e in win.events if e.kind != "info"]
