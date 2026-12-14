"""Prosthetic view. ``ProstheticRenderer`` is the seam: swap in a 3D renderer without touching the app."""
from __future__ import annotations

from typing import Protocol

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import QWidget

from .control import MODE_LABEL, ControlConfig, ControlOutput, ProstheticController
from .theme import BG, COL_A, COL_B, COL_CO, DIM, EDGE, FG, PANEL


class ProstheticRenderer(Protocol):
    def set_state(self, state: ControlOutput) -> None: ...


W, H = 900, 580
PIVOT = QPointF(300, 335)  # wrist joint in design space
FINGER = ((70, 60), (52, 75), (40, 55))  # (segment length, curl degrees at full grip)
THUMB = ((60, 35, -75), (48, 0, -45))  # (length, rest angle, curl)


class HandWidget(QWidget):
    """Side-view articulated hand (QPainter). Fingers curl with grip, wrist swings with A - B."""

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
            ("B", "EXTENSOR", COL_B, QRectF(40, 278, 240, 54), s.act[1]),
            ("A", "FLEXOR", COL_A, QRectF(40, 338, 240, 54), s.act[0]),
        ):
            c = QColor(col)
            c.setAlpha(int(35 + 220 * act))
            p.setPen(QPen(QColor(col), 2))
            p.setBrush(c)
            p.drawRoundedRect(rect, 6, 6)
            p.setPen(QColor(FG))
            self._font(p, 20, True)
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"Muscle {tag} ({name.lower()})")
        # meters above (B) and below (A) the forearm with live % callouts
        for col, y, act, tag in ((COL_B, 225, s.act[1], "B"), (COL_A, 414, s.act[0], "A")):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(EDGE))
            p.drawRoundedRect(QRectF(20, y, 280, 14), 7, 7)
            p.setBrush(QColor(col))
            p.drawRoundedRect(QRectF(20, y, max(14, 280 * act), 14), 7, 7)
            p.setPen(QColor(col))
            self._font(p, 26, True)
            p.drawText(QRectF(20, y - 36 if y < 300 else y + 18, 280, 34), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{tag}  {act:4.0%}")
        # wrist torque arcs: A flexes (clockwise), B extends (counter-clockwise)
        p.setBrush(Qt.BrushStyle.NoBrush)
        r = QRectF(PIVOT.x() - 80, PIVOT.y() - 80, 160, 160)
        for col, drive, sign in ((COL_A, s.drive[0], -1), (COL_B, s.drive[1], 1)):
            if drive > 0:
                p.setPen(QPen(QColor(col), 9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawArc(r, 0, int(sign * drive * 70 * 16))

    def _hand(self, p: QPainter, s: ControlOutput) -> None:
        edge = COL_CO if s.latched else "#4b5563"
        p.save()
        p.translate(PIVOT)
        p.rotate(s.wrist * 32)
        p.scale(1.3, 1.3)
        p.setPen(QPen(QColor(edge), 3))
        for k in (3, 2, 1):  # three fingers behind, slightly offset and dimmer
            p.save()
            p.translate(150 - 12 * k, -52 - 9 * k)
            self._chain(p, [(L, c * s.grip) for L, c in FINGER], "#d4d7dc", 24)
            p.restore()
        p.setBrush(QColor("#e1e4e8"))
        p.drawRoundedRect(QRectF(0, -62, 170, 124), 26, 26)
        p.save()  # front (index) finger
        p.translate(158, -50)
        self._chain(p, [(L, c * s.grip) for L, c in FINGER], "#b8bdc5", 26)
        p.restore()
        p.save()  # thumb opposes: rest angle then curls up toward the fingers
        p.translate(70, 52)
        self._chain(p, [(L, rest + c * s.grip) for L, rest, c in THUMB], "#b8bdc5", 28)
        p.restore()
        p.setBrush(QColor(COL_CO if s.latched else "#4b5563"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(0, 0), 15, 15)
        p.restore()

    @staticmethod
    def _chain(p: QPainter, links, fill: str, width: float) -> None:
        """Forward kinematics: each link rotates relative to its parent, then translates along itself."""
        p.save()
        p.setBrush(QColor(fill))
        for length, angle in links:
            p.rotate(angle)
            p.drawRoundedRect(QRectF(-width / 2.2, -width / 2, length + width / 2.2, width), width / 2, width / 2)
            p.translate(length, 0)
        p.restore()

    def _badges(self, p: QPainter, s: ControlOutput) -> None:
        def badge(rect: QRectF, text: str, on: bool, col: str) -> None:
            c = QColor(col)
            c.setAlpha(255 if on else 0)
            p.setPen(QPen(QColor(col if on else EDGE), 2))
            p.setBrush(c)
            p.drawRoundedRect(rect, 3, 3)
            p.setPen(QColor("#ffffff" if on else DIM))
            self._font(p, 22, True)
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

        badge(QRectF(560, 20, 320, 52), "Co-contraction: " + ("detected" if s.co_active else "none"), s.co_active, COL_CO)
        badge(QRectF(560, 84, 320, 52), "Grip locked" if s.latched else "Grip free", s.latched, COL_CO)
        p.setPen(QColor(DIM))
        self._font(p, 18)
        p.drawText(QRectF(20, 20, 520, 28), Qt.AlignmentFlag.AlignLeft, "Mode: " + MODE_LABEL[s.mode])
        p.setPen(QColor(FG))
        self._font(p, 22, True)
        p.drawText(QRectF(20, 52, 520, 32), Qt.AlignmentFlag.AlignLeft, f"Grip {s.grip:4.0%}    Wrist {s.wrist:+.2f}")

    def _strip(self, p: QPainter, s: ControlOutput) -> None:
        col = COL_CO if (s.co_active or s.latched) else COL_A if s.active[0] and not s.active[1] else COL_B if s.active[1] and not s.active[0] else DIM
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
