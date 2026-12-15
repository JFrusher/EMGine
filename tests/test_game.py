import pytest

from emgine.game import Challenge, Game

BALL = Challenge("Ball", "ball", contact=0.5, force_lo=0.25, force_hi=0.9, hold_s=1.0)
EGG = Challenge("Egg", "egg", contact=0.35, force_lo=0.1, force_hi=0.4, hold_s=1.0, crush=0.55)
CUP = Challenge("Cup", "cup", contact=0.45, force_lo=0.15, force_hi=0.8, hold_s=1.0, rotation=0.7)


def hold(g, grip, rot, secs, dt=0.01):
    for _ in range(round(secs / dt)):
        s = g.update(grip, rot, dt)
    return s


def armed(challenges):
    g = Game(challenges)
    g.update(0.0, 0.0, 0.01)  # open hand arms the game
    return g


def test_needs_open_hand_before_first_attempt():
    g = Game((BALL,))
    assert hold(g, 0.8, 0, 3).score == 0  # started already gripping: no credit
    assert hold(g, 0.0, 0, 0.1).hint.startswith("Close")


def test_hand_stops_at_contact_and_force_grows_beyond():
    g = armed((BALL,))
    s = g.update(0.75, 0, 0.01)
    assert s.visual_grip == 0.5 and s.force == pytest.approx(0.5)


def test_ball_won_after_hold_then_next_requires_release():
    g = armed((BALL, EGG))
    assert hold(g, 0.75, 0, 0.9).progress == pytest.approx(0.9, abs=0.02)
    s = hold(g, 0.75, 0, 0.2)
    assert s.score == 1 and s.challenge.kind == "egg" and s.progress == 0
    assert hold(g, 0.5, 0, 3).score == 1  # grip 0.5 would be in the egg's force window, but the hand never opened
    assert hold(g, 0.0, 0, 0.05).force == 0  # release arms it


def test_leaving_the_force_window_resets_progress():
    g = armed((BALL,))
    hold(g, 0.75, 0, 0.6)
    assert hold(g, 0.52, 0, 0.01).progress == 0  # force 0.04 < lo


def test_egg_crushes_when_squeezed_hard_and_recovers_after_release():
    g = armed((EGG,))
    s = hold(g, 0.9, 0, 0.1)
    assert s.crushed and "Crushed" in s.hint and s.score == 0
    assert hold(g, 0.9, 0, 2).crushed  # stays crushed until released
    assert not hold(g, 0.0, 0, 0.05).crushed


def test_egg_too_hard_but_not_crushed_gives_hint():
    g = armed((EGG,))
    s = hold(g, 0.35 + 0.65 * 0.5, 0, 0.1)  # force 0.5: above window, below crush
    assert not s.crushed and s.hint.startswith("Too hard") and s.progress == 0


def test_cup_needs_wrist_rotation():
    g = armed((CUP,))
    s = hold(g, 0.7, 0.0, 2)
    assert s.score == 0 and "twist" in s.hint
    assert hold(g, 0.7, 0.8, 1.1).score == 1


def test_skip_cycles():
    g = Game((BALL, EGG))
    g.skip()
    assert g.challenge is EGG
    g.skip()
    assert g.challenge is BALL
