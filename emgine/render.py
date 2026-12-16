"""3D prosthetic view, software-rendered (numpy transforms, Lambert + specular shading,
painter's-algorithm QPainter fills). No OpenGL, so it behaves the same on every laptop.

``ProstheticRenderer`` is the seam: swap in another renderer without touching the app.
Axes: x = forearm/finger direction, y = dorsal (up), z = thumb side. Palm faces -y.
"""
from __future__ import annotations

import math
from typing import Protocol

import numpy as np
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import QWidget

from .control import ControlOutput, ProstheticController
from .game import GameState
from .theme import BG, COL_A, COL_B, COL_CO, COL_OK, DIM, EDGE, FG, PANEL


class ProstheticRenderer(Protocol):
    def set_state(self, state: ControlOutput, game: GameState | None = None) -> None: ...

    def set_simple(self, on: bool) -> None: ...


# ---------------------------------------------------------------- meshes
def _rx(a): c, s = math.cos(a), math.sin(a); return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])
def _ry(a): c, s = math.cos(a), math.sin(a); return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
def _rz(a): c, s = math.cos(a), math.sin(a); return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])


class Mesh:
    """Quad surface of revolution about local +x. ``profile`` = [(x, radius)], ``flat`` squashes y."""

    def __init__(self, profile, color, n: int = 12, flat: float = 1.0) -> None:
        prof = np.asarray(profile, float)
        phi = np.linspace(0, 2 * np.pi, n, endpoint=False)
        self.v = np.stack([np.repeat(prof[:, 0], n), (prof[:, 1, None] * np.cos(phi) * flat).ravel(), (prof[:, 1, None] * np.sin(phi)).ravel()], 1)
        idx = np.arange(len(prof) * n).reshape(len(prof), n)
        a, b = idx[:-1], idx[1:]
        self.f = np.stack([a, np.roll(a, -1, 1), np.roll(b, -1, 1), b], -1).reshape(-1, 4)
        q = self.v[self.f]
        nrm = np.cross(q[:, 2] - q[:, 0], q[:, 3] - q[:, 1])  # diagonals: robust for degenerate pole quads
        nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-12)
        centre = q.mean(1)
        outward = centre - np.column_stack([centre[:, 0], np.zeros(len(centre)), np.zeros(len(centre))])
        if np.einsum("ij,ij->i", nrm, outward).sum() < 0:  # winding is uniform, so one global flip makes all outward
            nrm = -nrm
        self.n = nrm
        self.centre = centre
        self.color = np.tile(np.asarray(color, float), (len(self.f), 1))


def capsule(length: float, r0: float, r1: float, flat: float = 1.0, color=(224, 172, 142), n: int = 14) -> Mesh:
    p = [(-r0, 0), (-.85 * r0, .53 * r0), (-.5 * r0, .87 * r0), (0, r0), (length, r1), (length + .5 * r1, .87 * r1), (length + .85 * r1, .53 * r1), (length + r1, 0)]
    return Mesh(p, color, n, flat)


SKIN = (224, 172, 142)
NAIL = (238, 200, 190)
GRAPHITE = (62, 67, 75)
SILVER = (176, 181, 189)
# (base x, base z, splay deg, link lengths, radii at joints 0..3)
FINGERS = (
    (92, 30, 5, (38, 23, 19), (9.0, 7.8, 6.8, 5.6)),    # index
    (95, 10, 1, (43, 26, 20), (9.2, 8.0, 7.0, 5.8)),    # middle
    (92, -10, -3, (39, 24, 19), (8.8, 7.6, 6.6, 5.4)),  # ring
    (86, -29, -8, (32, 19, 16), (7.8, 6.6, 5.8, 4.8)),  # little
)
CURL = (math.radians(85), math.radians(100), math.radians(65))  # MCP, PIP, DIP at full grip
THUMB_LEN, THUMB_R = (30, 26, 21), (12.5, 10.5, 9.0, 7.4)
SOCKET_X0 = -120.0
OBJ_POS = np.array([112.0, -55.0, 8.0])  # grasp zone in the hand frame, under the curled fingers
CRUSHED = (168, 78, 70)
CAM_YAW, CAM_PITCH = math.radians(-30), math.radians(24)
LIGHT = np.array([-0.45, 0.65, 0.62]) / np.linalg.norm([-0.45, 0.65, 0.62])
VIEW = _rx(CAM_PITCH) @ _ry(CAM_YAW)
H_VEC = (LIGHT + [0, 0, 1]) / np.linalg.norm(LIGHT + [0, 0, 1])


class Scene:
    def __init__(self) -> None:
        egg = [(55 + 52 * math.cos(t), 40 * math.sin(t) * (0.82 + 0.28 * (1 + math.cos(t)) / 2 * -1 + 0.28)) for t in np.linspace(math.pi, 0, 13)]
        self.palm = Mesh(egg, SKIN, 16, flat=0.58)
        self.socket = Mesh([(SOCKET_X0, 0), (SOCKET_X0, 34), (-60, 33), (-4, 29.5), (-4, 0)], GRAPHITE, 20)
        self.ring = Mesh([(-3, 0), (-3, 31), (8, 31), (8, 0)], SILVER, 20)
        self.fingers = [[capsule(L, r[i] * 1.14, r[i + 1] * 1.14, flat=0.9) for i, L in enumerate(lens)] for _, _, _, lens, r in FINGERS]
        self.thumb = [capsule(L, THUMB_R[i], THUMB_R[i + 1], flat=0.9) for i, L in enumerate(THUMB_LEN)]
        nail = Mesh([(-4 * math.cos(t) * 1.0 + 0, 3.6 * math.sin(t)) for t in np.linspace(math.pi, 0, 7)], NAIL, 10, flat=0.3)
        self.nail = nail
        # graspable objects: (mesh, orientation in the hand frame). Meshes revolve about x.
        ball = [(28 * math.cos(t), 28 * math.sin(t)) for t in np.linspace(math.pi, 0, 13)]
        egg = [(36 * math.cos(t), 25 * math.sin(t) * (1 + 0.15 * math.cos(t))) for t in np.linspace(math.pi, 0, 13)]
        cup = [(-36, 0), (-36, 22), (0, 25), (36, 28), (36, 0)]
        self.objects = {
            "ball": (Mesh(ball, (86, 180, 233), 16), np.eye(3)),
            "egg": (Mesh(egg, (246, 240, 226), 16), _ry(math.pi / 2)),
            "cup": (Mesh(cup, (0, 158, 115), 16), _rz(math.pi / 2)),
        }
        # electrode pads on the socket: B dorsal (top), A on the camera-facing side
        ang = np.degrees(np.arctan2(self.socket.centre[:, 2], self.socket.centre[:, 1]))
        x = self.socket.centre[:, 0]
        self._pad_b = (np.abs(ang - 5) < 24) & (x > -92) & (x < -40)
        self._pad_a = (np.abs(ang - 100) < 24) & (x > -92) & (x < -40)

    def faces(self, grip: float, rotation: float, act_a: float, act_b: float, scale: float, cx: float, cy: float, obj: tuple[str, bool] | None = None):
        """-> (polys (K,4,2) screen px, colors (K,3) 0..255), back-to-front, back faces culled."""
        roll = _rx(rotation * math.radians(85))
        parts: list[tuple[Mesh, np.ndarray, np.ndarray, np.ndarray | None]] = []
        sock_col = self.socket.color.copy()
        for mask, col, act in ((self._pad_b, COL_B, act_b), (self._pad_a, COL_A, act_a)):
            rgb = np.array(QColor(col).getRgb()[:3], float)
            sock_col[mask] = np.asarray(GRAPHITE) * (1 - (0.2 + 0.8 * act)) + rgb * (0.2 + 0.8 * act)
        parts += [(self.socket, np.eye(3), np.zeros(3), sock_col), (self.ring, np.eye(3), np.zeros(3), None), (self.palm, roll, np.zeros(3), None)]
        for (bx, bz, splay, lens, _), segs in zip(FINGERS, self.fingers):
            R, t = roll @ _ry(math.radians(splay)), roll @ np.array([bx, 0, bz])
            for i, (L, m) in enumerate(zip(lens, segs)):
                R = R @ _rz(-CURL[i] * grip)
                parts.append((m, R, t, None))
                if i == 2:
                    parts.append((self.nail, R, t + R @ np.array([L - 5, 0.8 * (FINGERS[0][4][3]), 0]), None))
                t = t + R @ np.array([L, 0, 0])
        R = roll @ _ry(math.radians(-38 + 66 * grip)) @ _rz(math.radians(-14 - 18 * grip))
        t = roll @ np.array([26, -7, 33])
        for i, (L, m) in enumerate(zip(THUMB_LEN, self.thumb)):
            if i:
                R = R @ _ry(math.radians(28 * grip)) @ _rz(math.radians(-16 * grip))
            parts.append((m, R, t, None))
            t = t + R @ np.array([L, 0, 0])
        if obj:  # (kind, crushed): carried by the wrist like anything in the palm
            m, Ro = self.objects[obj[0]]
            parts.append((m, roll @ Ro, roll @ OBJ_POS, np.tile(CRUSHED, (len(m.f), 1)) if obj[1] else None))
        P, N, C = [], [], []
        for m, R, t, col in parts:
            P.append((m.v @ R.T + t)[m.f])
            N.append(m.n @ R.T)
            C.append(m.color if col is None else col)
        P, N, C = np.concatenate(P), np.concatenate(N), np.concatenate(C)
        Pv, Nv = P @ VIEW.T, N @ VIEW.T
        vis = Nv[:, 2] > 0.02
        Pv, Nv, C = Pv[vis], Nv[vis], C[vis]
        order = np.argsort(Pv[..., 2].mean(1))
        Pv, Nv, C = Pv[order], Nv[order], C[order]
        diff = np.clip(Nv @ LIGHT, 0, 1)
        spec = np.clip(Nv @ H_VEC, 0, 1) ** 24 * 0.22
        rgb = np.clip(C * (0.38 + 0.68 * diff)[:, None] + 255 * spec[:, None], 0, 255)
        poly = np.stack([cx + scale * Pv[..., 0], cy - scale * Pv[..., 1]], -1)
        return poly, rgb


class HandWidget(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(420, 300)
        self._scene = Scene()
        self._s = ProstheticController().snapshot()
        self._g: GameState | None = None
        self._simple = False
        self._key: tuple | None = None

    def set_simple(self, on: bool) -> None:
        """Plain-language captions, no numbers (kids / general audience)."""
        self._simple, self._key = on, None

    def set_state(self, state: ControlOutput, game: GameState | None = None) -> None:
        g = game and (round(game.force, 2), round(game.visual_grip, 3), game.crushed, round(game.progress, 2), game.score, game.hint, game.challenge.kind)
        key = (round(state.grip, 3), round(state.rotation, 3), round(state.act[0], 2), round(state.act[1], 2), state.rotate_mode, state.co_active, state.rule, state.active, g)
        if key != self._key:  # idle frames cost nothing
            self._key, self._s, self._g = key, state, game
            self.update()

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(BG))
        k = min(self.width() / W, self.height() / H)
        p.translate((self.width() - W * k) / 2, (self.height() - H * k) / 2)
        p.scale(k, k)
        s = self._s
        self._hand(p, s)
        self._meters(p, s)
        self._badges(p, s)
        self._strip(p, s)

    @staticmethod
    def _font(p: QPainter, px: int, bold: bool = False) -> None:
        f = QFont()
        f.setPixelSize(px)
        f.setBold(bold)
        p.setFont(f)

    def _hand(self, p: QPainter, s: ControlOutput) -> None:
        g = self._g
        poly, rgb = self._scene.faces(g.visual_grip if g else s.grip, s.rotation, s.act[0], s.act[1], 2.1, 305, 215, (g.challenge.kind, g.crushed) if g else None)
        for q, c in zip(poly.tolist(), rgb.astype(int).tolist()):
            col = QColor(*c)
            p.setPen(QPen(col, 0.8))
            p.setBrush(col)
            p.drawConvexPolygon(QPointF(*q[0]), QPointF(*q[1]), QPointF(*q[2]), QPointF(*q[3]))

    def _meters(self, p: QPainter, s: ControlOutput) -> None:
        for col, x, act, tag in ((COL_B, 20, s.act[1], "B (extensor)"), (COL_A, 330, s.act[0], "A (flexor)")):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(EDGE))
            p.drawRoundedRect(QRectF(x, 440, 280, 12), 6, 6)
            p.setBrush(QColor(col))
            p.drawRoundedRect(QRectF(x, 440, max(12, 280 * act), 12), 6, 6)
            p.setPen(QColor(col))
            self._font(p, 22, True)
            p.drawText(QRectF(x, 456, 280, 30), Qt.AlignmentFlag.AlignLeft, f"Muscle {tag}  {act:3.0%}")

    def _badges(self, p: QPainter, s: ControlOutput) -> None:
        def badge(rect: QRectF, text: str, on: bool) -> None:
            c = QColor(COL_CO)
            c.setAlpha(255 if on else 0)
            p.setPen(QPen(QColor(COL_CO if on else EDGE), 2))
            p.setBrush(c)
            p.drawRoundedRect(rect, 3, 3)
            p.setPen(QColor(FG if on else DIM))
            self._font(p, 22, True)
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

        badge(QRectF(620, 20, 260, 48), "Hand open / close", not s.rotate_mode)
        badge(QRectF(620, 78, 260, 48), "Wrist rotation", s.rotate_mode)
        if self._g:
            p.setPen(QColor(FG))
            self._font(p, 22, True)
            p.drawText(QRectF(620, 136, 260, 32), Qt.AlignmentFlag.AlignLeft, f"{self._g.challenge.name}   Score {self._g.score}")
        if self._simple:
            return
        p.setPen(QColor(DIM))
        self._font(p, 18)
        p.drawText(QRectF(20, 20, 560, 28), Qt.AlignmentFlag.AlignLeft, "Co-contraction: " + ("detected" if s.co_active else "none") + "  (toggles mode)")
        p.setPen(QColor(FG))
        self._font(p, 22, True)
        p.drawText(QRectF(20, 52, 560, 32), Qt.AlignmentFlag.AlignLeft, f"Grip {s.grip:4.0%}    Rotation {s.rotation * 85:+.0f} deg")

    def _strip(self, p: QPainter, s: ControlOutput) -> None:
        col = COL_CO if s.co_active else COL_A if s.active[0] and not s.active[1] else COL_B if s.active[1] and not s.active[0] else DIM
        r = QRectF(20, 495, 860, 70)
        p.setPen(QPen(QColor(EDGE), 2))
        p.setBrush(QColor(PANEL))
        p.drawRoundedRect(r, 3, 3)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(col))
        p.drawRect(QRectF(20, 495, 8, 70))
        p.setPen(QColor(FG))
        self._font(p, 24)
        g = self._g
        text = g.hint if g and not s.locked else s.rule_simple if self._simple else s.rule  # the lock message outranks the game hint
        p.drawText(QRectF(48, 495, 520 if g else 820, 70), Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap, text)
        if g:
            self._force_bar(p, g)

    def _force_bar(self, p: QPainter, g: GameState) -> None:
        c, x, w = g.challenge, 600.0, 260.0
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(EDGE))
        p.drawRect(QRectF(x, 515, w, 16))
        zone = QColor(COL_OK)
        zone.setAlpha(110)
        p.setBrush(zone)
        p.drawRect(QRectF(x + w * c.force_lo, 515, w * (c.force_hi - c.force_lo), 16))
        p.setBrush(QColor(FG))
        p.drawRect(QRectF(x, 520, max(2.0, w * g.force), 6))
        if c.crush is not None:
            p.setPen(QPen(QColor(COL_A), 3))
            p.drawLine(QPointF(x + w * c.crush, 511), QPointF(x + w * c.crush, 535))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(EDGE))
        p.drawRect(QRectF(x, 543, w, 8))
        p.setBrush(QColor(COL_B))
        p.drawRect(QRectF(x, 543, w * g.progress, 8))
        p.setPen(QColor(DIM))
        self._font(p, 14)
        p.drawText(QRectF(x, 553, w, 16), Qt.AlignmentFlag.AlignLeft, "green = right squeeze" + ("  |  line = breaks" if c.crush is not None else ""))


W, H = 900, 580
