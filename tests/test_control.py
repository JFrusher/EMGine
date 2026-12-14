import numpy as np
import pytest

from emgine.calibration import Calibration, Calibrator, PHASES
from emgine.control import ControlConfig, ProstheticController

DT = 0.01


def run(ctrl, a, b, sec):
    out = None
    for _ in range(int(sec / DT)):
        out = ctrl.update((a, b), DT)
    return out


def test_single_squeeze_closes_grip_and_is_not_co_contraction():
    c = ProstheticController()
    out = run(c, 0.8, 0.0, 0.3)
    assert out.active == (True, False) and not out.co_active
    assert out.grip > 0.2
    run(c, 0, 0, 0.5)  # an instant A->B swap would itself count as co-contraction
    assert run(c, 0.0, 0.8, 0.2).grip < out.grip  # B opens


def test_hysteresis_stops_chatter_around_threshold():
    cfg = ControlConfig()
    c = ProstheticController(cfg)
    rng = np.random.default_rng(0)
    toggles, prev = 0, True
    run(c, 0.5, 0, 0.3)
    for _ in range(500):  # noise wobbling between off (0.12) and on (0.20) thresholds
        out = c.update((rng.uniform(0.13, 0.19), 0), DT)
        toggles += out.active[0] != prev
        prev = out.active[0]
    assert toggles == 0


def test_debounce_ignores_single_sample_spike():
    c = ProstheticController()
    out = c.update((0.9, 0), DT)
    assert not out.active[0]
    run(c, 0, 0, 0.1)
    assert c.grip == 0


def test_co_contraction_detected_when_both_exceed_within_window():
    c = ProstheticController()
    events = []
    for _ in range(30):
        events += c.update((0.0, 0.0), DT).events
    for _ in range(50):
        events += c.update((0.6, 0.6), DT).events
    assert [e.kind for e in events].count("co_contraction") == 1
    assert c.latched


def test_staggered_squeezes_inside_window_count_but_outside_do_not():
    c = ProstheticController(ControlConfig(co_window_s=0.15))
    run(c, 0.6, 0.0, 0.1)
    out = run(c, 0.0, 0.6, 0.1)  # A released, B follows within ~0 s of A last above
    assert out.co_active
    c2 = ProstheticController(ControlConfig(co_window_s=0.15))
    run(c2, 0.6, 0.0, 0.3)
    run(c2, 0.0, 0.0, 0.3)  # gap far longer than the window
    assert not run(c2, 0.0, 0.6, 0.3).co_active


def test_co_contraction_toggles_lock_and_lock_freezes_grip():
    c = ProstheticController()
    run(c, 0.8, 0, 0.5)
    run(c, 0, 0, 0.3)
    run(c, 0.7, 0.7, 0.4)
    assert c.latched
    frozen = c.grip
    run(c, 0, 0, 0.3)
    run(c, 0.0, 0.9, 1.0)  # B squeeze while locked: ignored
    assert c.grip == frozen
    run(c, 0, 0, 0.5)
    out = run(c, 0.7, 0.7, 0.4)  # second co-contraction unlocks
    assert not out.latched


def test_trigger_hold_mode_closes_and_holds_then_opens():
    c = ProstheticController(ControlConfig(mode="trigger_hold"))
    run(c, 0.8, 0, 0.15)
    run(c, 0, 0, 1.0)
    assert c.grip > 0.99
    run(c, 0, 0.8, 0.15)
    run(c, 0, 0, 1.0)
    assert c.grip < 0.01


def test_trigger_hold_lone_burst_cancelled_by_following_co_contraction():
    c = ProstheticController(ControlConfig(mode="trigger_hold"))
    run(c, 0.6, 0.0, 0.06)  # A crosses first...
    run(c, 0.6, 0.6, 0.4)  # ...B follows inside the decision window
    run(c, 0, 0, 1.0)
    assert c.latched and c.grip < 0.2


def test_invalid_config_raises():
    with pytest.raises(ValueError):
        ControlConfig(on_threshold=0.1, off_threshold=0.2)
    with pytest.raises(ValueError):
        ControlConfig(mode="nope")


def test_calibration_normalises_and_clips():
    cal = Calibration(rest=(0.1, 0.1), peak=(0.5, 0.9))
    np.testing.assert_allclose(cal.normalise(np.array([[0.1, 0.1], [0.3, 0.5], [2.0, 0.0]])), [[0, 0], [0.5, 0.5], [1, 0]])


def test_calibrator_runs_three_phases_and_rejects_weak_squeeze():
    fs = 100.0

    def feed(a_level, b_level):
        cal = Calibrator(fs)
        res = None
        for name, sec, _ in PHASES:
            n = round(sec * fs)
            env = np.full((n, 2), 0.02)
            if name == "max_a":
                env[:, 0] = a_level
            if name == "max_b":
                env[:, 1] = b_level
            res = cal.feed(env)
        return res

    res = feed(0.4, 0.3)
    assert res.peak == pytest.approx((0.4, 0.3)) and res.rest == pytest.approx((0.02, 0.02))
    with pytest.raises(ValueError, match="Muscle B"):
        feed(0.4, 0.03)
