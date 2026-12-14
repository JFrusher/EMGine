"""Prosthetic view. ``ProstheticRenderer`` is the seam: swap in a 3D renderer without touching the app."""
from __future__ import annotations

import math
from typing import Protocol

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QWidget

from .control import ControlOutput, ProstheticController
from .theme import BG, COL_A, COL_B, COL_CO, DIM, EDGE, FG, PANEL


class ProstheticRenderer(Protocol):
    def set_state(self, state: ControlOutput) -> None: ...


W, H = 900, 580
PIVOT = QPointF(300, 335)  # wrist joint in design space
# four fingers, front (index) to back (pinky): (base x, base y, link lengths)
FINGERS = (
    (160, -52, (70, 52, 40)), (152, -60, (78, 58, 44)), (144, -68, (70, 52, 40)), (136, -76, (54, 40, 32)),
)
CURL = (60, 75, 55)  # degrees per finger joint at full grip
THUMB = ((58, 40, -70), (46, 0, -45))  # (length, rest angle, curl)
SHADE = ("#b8bdc5", "#c5c9cf", "#d0d3d8", "#dadde1")
EDGE_DARK = "#4b5563"
TIP = "#6b7280"


class HandWidget(QWidget):
    """Side-view articulated hand (QPainter). Fingers curl with grip; the hand rolls with wrist rotation."""

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(420, 300)
        self._s = ProstheticController().snapshot()

    def set_state(self, state: ControlOutput) -> None:
        self._s = state
        self.update()

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(BG))
        k = min(self.width() / W, self.height() / H)
        p.translate((self.width() - W * k) / 2, (self.height() - H * k) / 2)
        p.scale(k, k)
        s = self._s
        self._forearm(p, s)
        self._hand(p, s)
        self._badges(p, s)
        self._strip(p, s)

    @staticmethod
    def _font(p: QPainter, px: int, bold: bool = False) -> None:
        f = QFont()
        f.setPixelSize(px)
        f.setBold(bold)
        p.setFont(f)

    def _forearm(self, p: QPainter, s: ControlOutput) -> None:
        p.setPen(QPen(QColor(EDGE), 3))
        p.setBrush(QColor(PANEL))
        p.drawRoundedRect(QRectF(20, 270, 280, 130), 8, 8)
        for tag, name, col, rect, act in (
            ("B", "extensor", COL_B, QRectF(40, 278, 240, 54), s.act[1]),
            ("A", "flexor", COL_A, QRectF(40, 338, 240, 54), s.act[0]),
        ):
            c = QColor(col)
            c.setAlpha(int(35 + 220 * act))
            p.setPen(QPen(QColor(col), 2))
            p.setBrush(c)
            p.drawRoundedRect(rect, 6, 6)
            p.setPen(QColor(FG))
            self._font(p, 20, True)
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"Muscle {tag} ({name})")
        for col, y, act, tag in ((COL_B, 225, s.act[1], "B"), (COL_A, 414, s.act[0], "A")):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(EDGE))
            p.drawRoundedRect(QRectF(20, y, 280, 14), 7, 7)
            p.setBrush(QColor(col))
            p.drawRoundedRect(QRectF(20, y, max(14, 280 * act), 14), 7, 7)
            p.setPen(QColor(col))
            self._font(p, 26, True)
            p.drawText(QRectF(20, y - 36 if y < 300 else y + 18, 280, 34), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{tag}  {act:4.0%}")

    def _hand(self, p: QPainter, s: ControlOutput) -> None:
        edge = COL_CO if s.rotate_mode else EDGE_DARK
        p.save()
        p.translate(PIVOT)
        p.scale(1.3, 1.3)
        p.setPen(QPen(QColor(EDGE_DARK), 3))
        p.setBrush(QColor("#9ca3af"))  # wrist cuff, does not roll with the hand
        p.drawRoundedRect(QRectF(-16, -50, 30, 100), 6, 6)
        # roll about the forearm axis: the hand foreshortens vertically as it rotates edge-on
        p.scale(1, max(0.35, math.cos(s.rotation * math.pi / 2)))
        p.setPen(QPen(QColor(edge), 3))
        for (bx, by, lens), shade in reversed(list(zip(FINGERS, SHADE))):
            p.save()
            p.translate(bx, by)
            self._chain(p, [(L, c * s.grip) for L, c in zip(lens, CURL)], shade, 25, tip=True)
            p.restore()
        palm = QPainterPath()
        palm.addRoundedRect(QRectF(14, -64, 156, 128), 30, 30)
        p.setBrush(QColor("#e1e4e8"))
        p.drawPath(palm)
        p.save()  # thumb: rest angle, curls toward the fingers
        p.translate(80, 52)
        self._chain(p, [(L, rest + c * s.grip) for L, rest, c in THUMB], SHADE[0], 28, tip=True)
        p.restore()
        p.restore()

    @staticmethod
    def _chain(p: QPainter, links, fill: str, width: float, tip: bool) -> None:
        """Forward kinematics: each link rotates relative to its parent, then translates along itself."""
        p.save()
        p.setBrush(QColor(fill))
        for i, (length, angle) in enumerate(links):
            p.rotate(angle)
            p.drawRoundedRect(QRectF(-width / 2.2, -width / 2, length + width / 2.2, width), width / 2.4, width / 2.4)
            if tip and i == len(links) - 1:  # rubber fingertip pad
                p.setBrush(QColor(TIP))
                p.drawRoundedRect(QRectF(length - 10, -width / 2, 14, width), 6, 6)
                p.setBrush(QColor(fill))
            p.translate(length, 0)
        p.restore()

    def _badges(self, p: QPainter, s: ControlOutput) -> None:
        def badge(rect: QRectF, text: str, on: bool) -> None:
            c = QColor(COL_CO)
            c.setAlpha(255 if on else 0)
            p.setPen(QPen(QColor(COL_CO if on else EDGE), 2))
            p.setBrush(c)
            p.drawRoundedRect(rect, 3, 3)
            p.setPen(QColor("#ffffff" if on else DIM))
            self._font(p, 22, True)
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

        badge(QRectF(560, 20, 320, 52), "Hand open / close", not s.rotate_mode)
        badge(QRectF(560, 84, 320, 52), "Wrist rotation", s.rotate_mode)
        p.setPen(QColor(DIM))
        self._font(p, 18)
        p.drawText(QRectF(20, 20, 520, 28), Qt.AlignmentFlag.AlignLeft, "Co-contraction: " + ("detected" if s.co_active else "none") + "  (toggles mode)")
        p.setPen(QColor(FG))
        self._font(p, 22, True)
        p.drawText(QRectF(20, 52, 520, 32), Qt.AlignmentFlag.AlignLeft, f"Grip {s.grip:4.0%}    Rotation {s.rotation * 90:+.0f} deg")
        # roll dial: line shows hand orientation about the forearm axis
        c = QPointF(740, 205)
        p.setPen(QPen(QColor(EDGE), 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(c, 40, 40)
        a = s.rotation * math.pi / 2
        p.setPen(QPen(QColor(COL_CO if s.rotate_mode else EDGE_DARK), 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(c.x() - 34 * math.cos(a), c.y() - 34 * math.sin(a)), QPointF(c.x() + 34 * math.cos(a), c.y() + 34 * math.sin(a)))

    def _strip(self, p: QPainter, s: ControlOutput) -> None:
        col = COL_CO if s.co_active else COL_A if s.active[0] and not s.active[1] else COL_B if s.active[1] and not s.active[0] else DIM
        r = QRectF(20, 490, 860, 80)
        p.setPen(QPen(QColor(EDGE), 2))
        p.setBrush(QColor(PANEL))
        p.drawRoundedRect(r, 3, 3)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(col))
        p.drawRect(QRectF(20, 490, 8, 80))
        p.setPen(QColor(FG))
        self._font(p, 24)
        p.drawText(QRectF(48, 490, 820, 80), Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap, s.rule)
