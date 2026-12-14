"""Transparent myoelectric controller: normalised activations -> prosthetic state.

Rules (all inspectable in ``ControlOutput.rule``):
  1. Schmitt trigger per muscle (on/off thresholds + debounce) -> "squeeze active".
  2. Drive u = deadzone/saturation-scaled activation, 0 while not active.
  3. Co-contraction: both muscles above ``co_threshold`` within ``co_window_s``.
     Its rising edge toggles the grip LOCK; while co-contracting or locked,
     single-muscle drive is ignored.
  4. Single squeezes: ``agonist_antagonist`` -> A closes / B opens (speed ~ drive);
     ``trigger_hold`` -> A burst closes fully and holds, B burst opens fully.
     In both modes A flexes and B extends the wrist proportionally.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np

Mode = Literal["agonist_antagonist", "trigger_hold"]
MODES = ("agonist_antagonist", "trigger_hold")
MODE_LABEL = {"agonist_antagonist": "Agonist / Antagonist (A closes, B opens)", "trigger_hold": "Trigger / Hold (A close, B open)"}
WRIST_RATE = 6.0  # per second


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
    mode: Mode = "agonist_antagonist"
    grip_rate: float = 1.5  # full-scale grip travel per second

    def __post_init__(self) -> None:
        if not 0 < self.off_threshold < self.on_threshold < self.saturation <= 1:
            raise ValueError("need 0 < off_threshold < on_threshold < saturation <= 1")
        if not 0 < self.co_threshold <= 1 or self.co_window_s <= 0 or self.debounce_s < 0:
            raise ValueError("invalid co-contraction / debounce settings")
        if self.mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")


@dataclass(frozen=True)
class ControlOutput:
    act: tuple[float, float]
    active: tuple[bool, bool]
    drive: tuple[float, float]
    grip: float  # 0 open .. 1 closed
    wrist: float  # -1 extension .. +1 flexion
    co_active: bool
    co_event: bool
    latched: bool
    mode: str
    rule: str
    events: tuple[Event, ...] = ()


class ProstheticController:
    def __init__(self, cfg: ControlConfig = ControlConfig()) -> None:
        self.cfg = cfg
        self.reset()

    def reset(self) -> None:
        self.t = 0.0
        self.grip = 0.0
        self.wrist = 0.0
        self.latched = False
        self._act = (0.0, 0.0)
        self._u = (0.0, 0.0)
        self._active = [False, False]
        self._timer = [0.0, 0.0]
        self._last_above = [-np.inf, -np.inf]
        self._co = False
        self._grip_target = 0.0
        self._wrist_target = 0.0
        self._pending: tuple[float, float] | None = None  # (target, apply_at)
        self._msg = ""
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
            self.latched = not self.latched
            self._pending = None
            self._grip_target = self.grip
            state = "LOCKED" if self.latched else "UNLOCKED"
            self._msg = f"Co-contraction detected -> Grip {state}"
            self._msg_until = self.t + 1.5
            events.append(Event(self.t, "co_contraction", self._msg))

        span = c.saturation - c.on_threshold
        u = tuple(float(np.clip((float(act[i]) - c.on_threshold) / span, 0, 1)) if self._active[i] else 0.0 for i in (0, 1))
        self._act, self._u = (float(act[0]), float(act[1])), u
        frozen = self.latched or co
        if not frozen:
            self._wrist_target = u[0] - u[1]
            if c.mode == "agonist_antagonist":
                self.grip = float(np.clip(self.grip + (u[0] - u[1]) * c.grip_rate * dt, 0, 1))
                self._grip_target = self.grip
            else:
                # decision delay: a lone burst only acts if co-contraction doesn't follow within the window
                for i, target in ((0, 1.0), (1, 0.0)):
                    if rising[i]:
                        self._pending = (target, self.t + c.co_window_s)
                if self._pending and self.t >= self._pending[1]:
                    self._grip_target, self._pending = self._pending[0], None
        if c.mode == "trigger_hold":
            self.grip += float(np.clip(self._grip_target - self.grip, -c.grip_rate * dt, c.grip_rate * dt))
        self.wrist += float(np.clip(self._wrist_target - self.wrist, -WRIST_RATE * dt, WRIST_RATE * dt))
        return self.snapshot(tuple(events), co_event)

    def snapshot(self, events: tuple[Event, ...] = (), co_event: bool = False) -> ControlOutput:
        return ControlOutput(
            act=self._act, active=(self._active[0], self._active[1]), drive=self._u,
            grip=self.grip, wrist=self.wrist, co_active=self._co, co_event=co_event,
            latched=self.latched, mode=self.cfg.mode, rule=self._rule(), events=events,
        )

    def _rule(self) -> str:
        a, b = self._active
        ag = self.cfg.mode == "agonist_antagonist"
        if self.t < self._msg_until:
            return self._msg
        if self.latched:
            return "Grip LOCKED - squeezes ignored - co-contract to unlock"
        if a and b:
            return "A and B both active (below co-contraction level) -> antagonists cancel"
        if a:
            return f"Muscle A squeeze -> close grip ({self._u[0]:.0%} speed)" if ag else "Muscle A burst -> close grip and hold"
        if b:
            return f"Muscle B squeeze -> open grip ({self._u[1]:.0%} speed)" if ag else "Muscle B burst -> open grip and hold"
        return "Relaxed -> holding position"
