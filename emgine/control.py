"""Transparent myoelectric controller: normalised activations -> prosthetic state.

Standard two-site, velocity-proportional scheme with co-contraction mode switching:
  1. Schmitt trigger per muscle (on/off thresholds + debounce) -> "squeeze active".
  2. Drive u = deadzone/saturation-scaled activation, 0 while not active.
  3. Muscle A drives the active degree of freedom positive (close / pronate), B negative
     (open / supinate), at speed proportional to drive.
  4. Co-contraction (both muscles above ``co_threshold`` within ``co_window_s``) toggles the
     active DOF between HAND open/close and WRIST rotation. No motion while co-contracting.
  5. Holding the co-contraction for ``lock_hold_s`` toggles a LOCK: nothing moves and mode switches
     are ignored until the same hold unlocks (the usual standby gesture on commercial hands).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

@dataclass(frozen=True)
class Event:
    t: float
    kind: str  # squeeze_a | squeeze_b | co_contraction | artifact | calibration | info
    text: str


@dataclass(frozen=True)
class ControlConfig:
    on_threshold: float = 0.20
    off_threshold: float = 0.12
    saturation: float = 0.85
    debounce_s: float = 0.04
    co_threshold: float = 0.35
    co_window_s: float = 0.15
    rate: float = 1.5  # full-scale travel per second at full drive
    wrist_ratio: float = 0.7  # wrist turns at this fraction of the hand rate
    lock_hold_s: float = 2.0  # co-contraction held this long toggles the lock (the scripted switch gesture lasts ~1.3 s)

    def __post_init__(self) -> None:
        if not 0 < self.off_threshold < self.on_threshold < self.saturation <= 1:
            raise ValueError("need 0 < off_threshold < on_threshold < saturation <= 1")
        if not 0 < self.co_threshold <= 1 or self.co_window_s <= 0 or self.debounce_s < 0:
            raise ValueError("invalid co-contraction / debounce settings")
        if self.wrist_ratio <= 0 or self.lock_hold_s <= self.co_window_s:
            raise ValueError("need wrist_ratio > 0 and lock_hold_s > co_window_s")


@dataclass(frozen=True)
class ControlOutput:
    act: tuple[float, float]
    active: tuple[bool, bool]
    drive: tuple[float, float]
    grip: float  # 0 open .. 1 closed
    rotation: float  # -1 full supination .. +1 full pronation
    co_active: bool
    co_event: bool
    rotate_mode: bool  # False: A/B open-close the hand; True: A/B rotate the wrist
    locked: bool
    rule: str
    rule_simple: str  # the same rule, in plain words for a general audience
    events: tuple[Event, ...] = ()


class ProstheticController:
    def __init__(self, cfg: ControlConfig = ControlConfig()) -> None:
        self.cfg = cfg
        self.reset()

    def reset(self) -> None:
        self.t = 0.0
        self.grip = 0.0
        self.rotation = 0.0
        self.rotate_mode = False
        self.locked = False
        self._co_since = None  # when the current co-contraction began
        self._co_held = False  # the lock toggle for this co-contraction has fired
        self._co_flipped = False  # this co-contraction switched the mode (undone if it turns into a lock toggle)
        self._act = (0.0, 0.0)
        self._u = (0.0, 0.0)
        self._active = [False, False]
        self._timer = [0.0, 0.0]
        self._last_above = [-np.inf, -np.inf]
        self._co = False
        self._msg = self._msg_simple = ""
        self._msg_until = 0.0

    def update(self, act, dt: float) -> ControlOutput:
        c = self.cfg
        self.t += dt
        events: list[Event] = []
        rising = [False, False]
        for i in (0, 1):
            a = float(act[i])
            want = a > c.off_threshold if self._active[i] else a >= c.on_threshold
            if want == self._active[i]:
                self._timer[i] = 0.0
            else:
                self._timer[i] += dt
                if self._timer[i] >= c.debounce_s:
                    self._active[i], self._timer[i] = want, 0.0
                    if want:
                        rising[i] = True
                        events.append(Event(self.t, f"squeeze_{'ab'[i]}", f"Muscle {'AB'[i]} squeeze"))
            if a >= c.co_threshold:
                self._last_above[i] = self.t
        co = all(self.t - la <= c.co_window_s for la in self._last_above)
        co_event = co and not self._co
        self._co = co
        if co_event:
            self._co_since, self._co_held, self._co_flipped = self.t, False, False
        elif not co:
            self._co_since = None
        if co_event and not self.locked:
            self._co_flipped = True
            self.rotate_mode = not self.rotate_mode
            self._msg = "Co-contraction detected -> " + ("WRIST ROTATION mode" if self.rotate_mode else "HAND open/close mode")
            self._msg_until = self.t + 1.5
            self._msg_simple = "Both muscles together: switch to " + ("wrist twist." if self.rotate_mode else "open and close.")
            events.append(Event(self.t, "co_contraction", self._msg))
        if co and not self._co_held and self.t - self._co_since >= c.lock_hold_s:
            self._co_held = True
            self.locked = not self.locked
            if self._co_flipped:
                self.rotate_mode = not self.rotate_mode  # a lock hold is not a mode switch
            self._msg = "Co-contraction held -> " + ("LOCKED: holding position" if self.locked else "UNLOCKED")
            self._msg_simple = "Held both muscles: " + ("locked, nothing moves." if self.locked else "unlocked.")
            self._msg_until = self.t + 1.5
            events.append(Event(self.t, "info", self._msg))

        span = c.saturation - c.on_threshold
        u = tuple(float(np.clip((float(act[i]) - c.on_threshold) / span, 0, 1)) if self._active[i] else 0.0 for i in (0, 1))
        self._act, self._u = (float(act[0]), float(act[1])), u
        if not co and not self.locked:
            step = (u[0] - u[1]) * c.rate * dt
            if self.rotate_mode:
                self.rotation = float(np.clip(self.rotation + step * c.wrist_ratio, -1, 1))
            else:
                self.grip = float(np.clip(self.grip + step, 0, 1))
        return self.snapshot(tuple(events), co_event)

    def snapshot(self, events: tuple[Event, ...] = (), co_event: bool = False) -> ControlOutput:
        return ControlOutput(
            act=self._act, active=(self._active[0], self._active[1]), drive=self._u,
            grip=self.grip, rotation=self.rotation, co_active=self._co, co_event=co_event,
            rotate_mode=self.rotate_mode, locked=self.locked, rule=self._rule(), rule_simple=self._rule_simple(), events=events,
        )

    def _rule(self) -> str:
        a, b = self._active
        rot = self.rotate_mode
        if self.t < self._msg_until:
            return self._msg
        if self.locked:
            return f"Locked -> holding position (hold A + B for {self.cfg.lock_hold_s:g} s to unlock)"
        if a and b:
            return "A and B both active (below co-contraction level) -> antagonists cancel"
        if a:
            return f"Muscle A squeeze -> {'rotate wrist (pronate)' if rot else 'close hand'} ({self._u[0]:.0%} speed)"
        if b:
            return f"Muscle B squeeze -> {'rotate wrist (supinate)' if rot else 'open hand'} ({self._u[1]:.0%} speed)"
        return f"Relaxed -> holding position ({'wrist rotation' if rot else 'hand'} mode)"

    def _rule_simple(self) -> str:
        a, b = self._active
        if self.t < self._msg_until:
            return self._msg_simple
        if self.locked:
            return "Locked: nothing moves. Squeeze both and hold to unlock."
        if a and b:
            return "Both squeezing: they cancel out."
        verb = ("twists one way", "twists the other way") if self.rotate_mode else ("closes", "opens")
        if a:
            return f"Squeeze A: the {'wrist' if self.rotate_mode else 'hand'} {verb[0]}."
        if b:
            return f"Squeeze B: the {'wrist' if self.rotate_mode else 'hand'} {verb[1]}."
        return "Relaxed: nothing moves."
