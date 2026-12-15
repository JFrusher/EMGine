"""Grasp challenges: pure logic, no GUI. The hand closes onto an object; squeezing further is *force*.

force = (grip - contact) / (1 - contact): 0 until the fingers touch, 1 at a full fist.
A challenge is won by keeping the force inside its window for ``hold_s`` (and, for the cup, the
wrist rotated). Too much force on a fragile object crushes it.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

RELEASE_MARGIN = 0.05  # grip must drop this far below contact before the next attempt counts
SUCCESS_FLASH_S = 1.5


@dataclass(frozen=True)
class Challenge:
    name: str
    kind: str  # mesh key in render.Scene
    contact: float
    force_lo: float
    force_hi: float
    hold_s: float
    crush: float | None = None  # force above this breaks it
    rotation: float = 0.0  # |wrist rotation| (0..1) required while holding, either direction


CHALLENGES = (
    Challenge("Ball", "ball", contact=0.50, force_lo=0.25, force_hi=0.90, hold_s=2.0),
    Challenge("Egg", "egg", contact=0.35, force_lo=0.10, force_hi=0.40, hold_s=2.0, crush=0.55),
    Challenge("Cup of water", "cup", contact=0.45, force_lo=0.15, force_hi=0.80, hold_s=1.5, rotation=0.7),
)


@dataclass(frozen=True)
class GameState:
    challenge: Challenge
    force: float  # 0..1
    visual_grip: float  # the hand cannot close past the object
    holding: bool
    crushed: bool
    progress: float  # 0..1 of the hold time
    score: int
    hint: str


class Game:
    def __init__(self, challenges: tuple[Challenge, ...] = CHALLENGES) -> None:
        self.challenges = challenges
        self.index = 0
        self.score = 0
        self._hold = 0.0
        self._armed = False  # needs an open hand before the first attempt
        self._crushed = False
        self._won_until = 0.0
        self._t = 0.0

    @property
    def challenge(self) -> Challenge:
        return self.challenges[self.index]

    def skip(self) -> None:
        self.index = (self.index + 1) % len(self.challenges)
        self._hold, self._armed, self._crushed = 0.0, False, False

    def update(self, grip: float, rotation: float, dt: float) -> GameState:
        c = self.challenge
        self._t += dt
        force = float(np.clip((grip - c.contact) / (1 - c.contact), 0, 1))
        if not self._armed and grip < c.contact - RELEASE_MARGIN:
            self._armed, self._crushed = True, False
        if not self._armed:
            self._hold = 0.0
        else:
            if c.crush is not None and force > c.crush:
                self._armed, self._crushed, self._hold = False, True, 0.0
            elif c.force_lo <= force <= c.force_hi and abs(rotation) >= c.rotation:
                self._hold += dt
            else:
                self._hold = 0.0
            if self._hold >= c.hold_s:
                self.score += 1
                self.skip()
                self._won_until = self._t + SUCCESS_FLASH_S
                c, force = self.challenge, 0.0  # state below describes the new challenge
        holding = self._hold > 0
        return GameState(c, force, min(grip, c.contact), holding, self._crushed, self._hold / c.hold_s, self.score, self._hint(c, force, rotation, grip))

    def _hint(self, c: Challenge, force: float, rotation: float, grip: float) -> str:
        if self._crushed:
            return f"Crushed the {c.name.lower()}! Open the hand and try again."
        if self._t < self._won_until:
            return f"Got it! Open the hand, next: {c.name.lower()}."
        if not self._armed:
            return "Open the hand to start."
        if force == 0:
            return f"Close the hand around the {c.name.lower()}."
        if force < c.force_lo:
            return "A little more squeeze."
        if force > c.force_hi:
            return "Too hard, ease off!"
        if abs(rotation) < c.rotation:
            return "Now twist the wrist: squeeze A and B together to switch mode."
        return "Hold it..."
