"""Headless end-to-end: emulated source -> pipeline -> controller -> widgets."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PyQt6.QtWidgets import QApplication

from emgine.sources import EmulatedEMGSource, EmulatorConfig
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
    w.source = EmulatedEMGSource(EmulatorConfig(seed=1), clock=clk)  # seeded: CI must not depend on luck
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


# ---------------------------------------------------------------- audience, manual source, game, kiosk
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest

from emgine.sources import ManualEMGSource


def use_manual(w):
    w.source.stop()
    w.source = ManualEMGSource(clock=w.clk)
    w.source.start()
    w._build_chain(w.source.fs)


def test_audience_modes_show_and_hide_panels(win):
    win.audience_box.setCurrentText("Kids")
    assert win.scope_area.isHidden() and win.tabs.isHidden() and win.log.isHidden() and win.game_cb.isChecked()
    win.audience_box.setCurrentText("General")
    assert not win.scope_area.isHidden() and win.log.isHidden() and not win.cards_w.isHidden()
    win.audience_box.setCurrentText("Engineer")
    assert not win.log.isHidden() and not win.advanced_w.isHidden()


def test_manual_buttons_and_keys_drive_the_hand_and_the_game(win):
    use_manual(win)
    win.game_cb.setChecked(True)
    run(win, 1)  # open hand arms the game
    QTest.keyPress(win, Qt.Key.Key_A)
    assert win.source.levels == [1.0, 0.0]
    run(win, 1.5)
    QTest.keyRelease(win, Qt.Key.Key_A)
    assert win.source.levels == [0.0, 0.0]
    assert win._out.grip > 0.3
    assert win._gs.visual_grip <= win._gs.challenge.contact  # the object stops the fingers


def test_losing_focus_releases_manual_keys(win):
    from PyQt6.QtCore import QEvent

    use_manual(win)
    win._hold(1, True)
    win.changeEvent(QEvent(QEvent.Type.ActivationChange))  # offscreen window is not active
    assert win.source.levels == [0.0, 0.0]


def test_kiosk_starts_unattended():
    app = QApplication.instance() or QApplication([])
    w = ui.MainWindow()
    w.timer.stop()
    w.start_kiosk()
    assert w.bar_w.isHidden() and w.audience_box.currentText() == "Kids" and w.game_cb.isChecked()
    assert isinstance(w.source, ManualEMGSource)
    w.close()


def test_replay_mat_is_auto_calibrated(win, tmp_path, monkeypatch):
    from scipy.io import savemat

    src = EmulatedEMGSource(clock=win.clk)
    src.start()
    src.trigger("a_max", 4.0)
    src.trigger("b_max", 8.0)
    x = []
    for _ in range(14 * 50):
        win.clk.t += 0.02
        x.append(src.read())
    path = str(tmp_path / "rec.mat")
    savemat(path, {"emg": np.concatenate(x), "frequency": np.array([[1000]])})
    monkeypatch.setattr(ui.QFileDialog, "getOpenFileName", lambda *a, **k: (path, ""))
    win._disconnect()
    win.source_box.setCurrentText(ui.SOURCES[3])
    win._toggle_connect()
    assert isinstance(win.source, ui.ReplayEMGSource) and win.calibrated
    assert win.calib.peak[0] > 5 * win.calib.rest[0] and win.calib.peak[1] > 5 * win.calib.rest[1]
    assert not win.banner.text().startswith("Error")


def test_set_pipeline_updates_filter_widgets(win):
    win.set_pipeline(notch_on=False, env_hz=12.0, notch_hz=60.0)
    assert not win.stage_checks["notch_on"].isChecked() and win.env_spin.value() == 12.0 and win.notch_box.currentText() == "60"


# ---------------------------------------------------------------- signal lab
from emgine.dsp import response
from emgine.lab import INPUTS, _db


def open_lab(win):
    win._open_lab()
    lab = win.lab
    lab.timer.stop()
    lab.clock = win.clk
    return lab


def run_lab(win, lab, sec):
    for _ in range(int(sec * 50)):
        win.clk.t += 0.02
        win._tick()
        lab._tick()


def test_lab_every_input_and_tab_renders(win):
    lab = open_lab(win)
    for name in INPUTS:
        lab.input_box.setCurrentText(name)
        for tab in (0, 1, 2, 4):
            lab.tabs.setCurrentIndex(tab)
            run_lab(win, lab, 0.5)
    assert np.isfinite(lab._avg).all() and np.isfinite(lab._eq_avg).all()
    win.lab.close()
    assert win.lab is None


def test_lab_live_input_sees_the_main_window_stream(win):
    lab = open_lab(win)
    lab.input_box.setCurrentText(INPUTS[0])
    lab.tabs.setCurrentIndex(0)
    run_lab(win, lab, 3)
    hum = lab._avg[0][(lab.freqs > 48) & (lab.freqs < 52)].max()  # emulator hum is in the raw spectrum...
    assert hum > 5 * lab._avg[2][(lab.freqs > 48) & (lab.freqs < 52)].max()  # ...and the notch removes it


def test_lab_is_linked_to_the_live_filters_both_ways(win):
    lab = open_lab(win)
    lab._set(hp_hz=40.0)
    assert win.pcfg.hp_hz == 40.0 and win.pipeline.cfg.hp_hz == 40.0 and lab.dz_lines["hp_hz"].value() == 40.0
    win.stage_checks["notch_on"].setChecked(False)
    lab._tick()
    assert not lab.dz_checks["notch_on"].isChecked()
    lab.dz_lines["hp_hz"].setValue(900)  # beyond Nyquist: rejected, and the line snaps back
    assert win.pcfg.hp_hz == 40.0 and lab.dz_lines["hp_hz"].value() == 40.0
    assert win.banner.text().startswith("Error")


def test_lab_sweep_dots_follow_the_theoretical_curve(win):
    lab = open_lab(win)
    lab.input_box.setCurrentText(INPUTS[2])
    run_lab(win, lab, 20)
    f, db = np.array(lab._sw_f), np.array(lab._sw_db[2])
    away = ((f > 15) & (f < 40)) | ((f > 62) & (f < 300))  # steep regions (notch, band edges) lag a moving chirp
    want = _db(response(win.pcfg, f[away])["bp"])
    assert away.sum() > 50 and np.abs(db[away] - want).max() < 1.5


def test_lab_eq_kills_the_muscle_envelope(win):
    lab = open_lab(win)
    lab.input_box.setCurrentText(INPUTS[1])
    lab.tabs.setCurrentIndex(4)
    lab._set_eq((100, 100, 0, 0, 0, 0, 0, 0, 0, 0))
    run_lab(win, lab, 8)
    e = lab.env_buf.data
    assert e[0].max() > 5 * e[2].max()  # normal envelope shows the bursts, the EQ'd one stays near rest


def test_cli_exposes_kiosk_and_text_scale():
    import subprocess
    import sys

    out = subprocess.run([sys.executable, "-m", "emgine", "--help"], capture_output=True, text=True, env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
    assert out.returncode == 0 and "--kiosk" in out.stdout and "--text-scale" in out.stdout
    bad = subprocess.run([sys.executable, "-m", "emgine", "--text-scale", "9"], capture_output=True, text=True, env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
    assert bad.returncode == 2


def test_keys_seed_natural_waves_in_manual_mode_even_with_a_combo_focused(win):
    from PyQt6.QtWidgets import QComboBox  # noqa: F401

    use_manual(win)
    win.source_box.setFocus()  # a focused combo would normally eat the letter keys
    run(win, 3)
    QTest.keyPress(win, Qt.Key.Key_A)  # a 100 ms tap
    peak = []
    for n in range(100):  # 2 s
        if n == 5:
            QTest.keyRelease(win, Qt.Key.Key_A)
        win.clk.t += 0.02
        win._tick()
        peak.append(win._env[0])
    env = np.array(peak)
    assert env.max() > 3 * env[0]  # a tap still produces a burst...
    assert env[-1] < 0.5 * env.max()  # ...that falls back instead of latching
    assert win.source_box.currentText() == ui.SOURCES[0]  # the letter key did not change the focused combo
    QTest.keyPress(win, Qt.Key.Key_C)
    assert win.source.levels == [1.0, 1.0]
    QTest.keyRelease(win, Qt.Key.Key_C)


def test_keys_trigger_gestures_on_the_emulated_source(win):
    run(win, 2)
    QTest.keyClick(win, Qt.Key.Key_C)
    run(win, 1.5)
    QTest.keyClick(win, Qt.Key.Key_X)
    run(win, 1.5)
    kinds = [e.kind for e in win.events]
    assert "co_contraction" in kinds and "artifact" in kinds


def test_launch_connects_manual_keys_and_lab_button_is_in_every_view():
    app = QApplication.instance() or QApplication([])
    w = ui.MainWindow()
    w.timer.stop()
    w.connect_manual()
    assert isinstance(w.source, ManualEMGSource) and "A / B" in w.banner.text()
    w.show()
    for name in ui.AUDIENCES:
        w.audience_box.setCurrentText(name)
        assert w.lab_btn.isVisibleTo(w), name
    w.close()


def test_control_tab_spinners_cannot_select_a_pair_the_controller_rejects(win):
    from PyQt6.QtWidgets import QDoubleSpinBox

    spins = win.tabs.widget(2).findChildren(QDoubleSpinBox)  # Control tab: on, co threshold, window, wrist speed, lock hold
    window, lock = spins[2], spins[4]
    window.setValue(window.maximum())
    lock.setValue(lock.minimum())
    assert win.controller.cfg.lock_hold_s == pytest.approx(lock.value())
    assert win.controller.cfg.co_window_s == pytest.approx(window.value())
    assert not win.banner.text().startswith("Error")
