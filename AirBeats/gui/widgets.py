# =============================================================================
# AirBeats — custom Qt widgets (all drawn with QPainter, no extra packages)
#   HandWidget        4 fingers that curl with the flex sensors
#   PianoWidget       keyboard, pressed keys light up, scale notes marked
#   GaugeWidget       roll / pitch dial
#   CubeWidget        3D cube that follows the IMU
#   GestureIndicator  big gesture name, confidence bar, debounce ring
#   StatusLight       green / yellow / red dot with a label
#   QrWidget          QR code for the phone view link (needs the qrcode package)
# =============================================================================

import math

from PyQt6.QtCore import Qt, QPointF, QRectF
from PyQt6.QtGui import QColor, QFont, QPainter, QPen, QBrush, QPolygonF
from PyQt6.QtWidgets import (QWidget, QLabel, QProgressBar, QVBoxLayout,
                             QHBoxLayout, QSizePolicy)

GREEN, YELLOW, RED, GREY = "#2ecc71", "#f1c40f", "#e74c3c", "#7f8c8d"
NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def note_name(midi: int) -> str:
    return f"{NOTE_NAMES[midi % 12]}{midi // 12 - 1}"


def bend_color(pct: float) -> QColor:
    """green (straight) -> yellow -> red (fully bent)"""
    pct = max(0.0, min(1.0, pct))
    hue = int(120 * (1.0 - pct))
    return QColor.fromHsv(hue, 200, 230)


def _fg(widget) -> QColor:
    return widget.palette().color(widget.foregroundRole())


# =============================================================================
class HandWidget(QWidget):
    """Front view of the hand. A bent finger curls toward the viewer, so its
    visible length shrinks (foreshortening) and it changes colour by bend %."""

    SEGMENTS = (0.45, 0.32, 0.23)       # phalanx lengths (share of finger)
    FINGER_LEN = (0.95, 1.0, 0.95, 0.78)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.bend = [0.0] * 4
        self.active = [False] * 4
        self.labels = [""] * 4
        self.knn = None
        self.setMinimumSize(240, 260)

    def set_state(self, bend, active=None, labels=None, knn=None):
        self.bend = list(bend)[:4]
        self.active = list(active or [False] * 4)
        self.labels = list(labels or [""] * 4)
        self.knn = knn
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        s = min(w / 1.1, h / 1.35)
        cx = w / 2
        palm = QRectF(cx - 0.42 * s, h - 0.62 * s, 0.84 * s, 0.55 * s)
        p.setPen(QPen(_fg(self), 2))
        p.setBrush(QColor(230, 190, 160, 180))
        p.drawRoundedRect(palm, 0.12 * s, 0.12 * s)

        finger_w = 0.15 * s
        full = 0.55 * s
        for i in range(4):
            x = palm.left() + (i + 0.5) * palm.width() / 4
            y = palm.top() + 4
            bend = max(0.0, min(1.0, self.bend[i] if i < len(self.bend) else 0))
            col = bend_color(bend)
            if self.active[i]:
                p.setPen(QPen(QColor("#ffffff"), 3))
            else:
                p.setPen(QPen(col.darker(150), 2))
            # each joint curls up to 90 deg; visible length = L cos(angle)
            ang = 0.0
            for k, seg in enumerate(self.SEGMENTS):
                ang += bend * math.radians(90 if k else 70)
                L = full * self.FINGER_LEN[i] * seg * max(0.08, math.cos(min(ang, math.pi / 2)))
                r = QRectF(x - finger_w / 2, y - L, finger_w, L)
                p.setBrush(col.lighter(100 + 15 * k))
                p.drawRoundedRect(r, finger_w / 3.2, finger_w / 3.2)
                y -= L - 1
            # glow when the note plays
            if self.active[i]:
                p.setBrush(QColor(255, 255, 255, 90))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(QPointF(x, y), finger_w * 0.7, finger_w * 0.7)
            p.setPen(_fg(self))
            fs = max(7, int(s / 30))
            p.setFont(QFont("Segoe UI", fs))
            line = fs * 2.0
            lines = [f"{bend * 100:.0f}%"]
            if self.labels[i]:
                lines.append(self.labels[i])
            if self.knn is not None:
                lines.append(f"KNN {self.knn[i] * 100:.0f}%")
            for k, txt in enumerate(lines):
                p.drawText(QRectF(x - palm.width() / 8, palm.top() + 4 + k * line,
                                  palm.width() / 4, line),
                           Qt.AlignmentFlag.AlignCenter, txt)


# =============================================================================
class PianoWidget(QWidget):
    def __init__(self, low=60, high=84, parent=None):
        super().__init__(parent)
        self.low, self.high = low, high
        self.pressed = set()
        self.scale_notes = set()
        self.setMinimumHeight(110)

    def set_state(self, pressed, scale_notes=()):
        self.pressed = set(pressed)
        self.scale_notes = set(scale_notes)
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        whites = [n for n in range(self.low, self.high + 1) if NOTE_NAMES[n % 12][-1] != "#"]
        ww = self.width() / len(whites)
        h = self.height()
        xpos = {}
        for i, n in enumerate(whites):
            r = QRectF(i * ww, 0, ww - 1, h - 1)
            xpos[n] = i * ww
            p.setPen(QPen(QColor("#333"), 1))
            p.setBrush(QColor("#ff9f43") if n in self.pressed else QColor("#fafafa"))
            p.drawRect(r)
            if n in self.scale_notes:
                p.setBrush(QColor("#3498db"))
                p.drawEllipse(QPointF(r.center().x(), h - 28), 4, 4)
            p.setPen(QColor("#555"))
            p.setFont(QFont("Segoe UI", 7))
            p.drawText(QRectF(r.left(), h - 18, ww, 16), Qt.AlignmentFlag.AlignCenter, note_name(n))
        for n in range(self.low, self.high + 1):
            if NOTE_NAMES[n % 12][-1] == "#" and (n - 1) in xpos:
                x = xpos[n - 1] + ww * 0.68
                r = QRectF(x, 0, ww * 0.62, h * 0.6)
                p.setPen(QPen(QColor("#111"), 1))
                p.setBrush(QColor("#ff9f43") if n in self.pressed else QColor("#222"))
                p.drawRect(r)
                if n in self.scale_notes:
                    p.setBrush(QColor("#3498db"))
                    p.drawEllipse(QPointF(r.center().x(), r.bottom() - 10), 3.5, 3.5)


# =============================================================================
class GaugeWidget(QWidget):
    def __init__(self, title, span=90.0, parent=None):
        super().__init__(parent)
        self.title, self.span, self.value = title, span, 0.0
        self.setMinimumSize(180, 160)

    def set_value(self, v):
        self.value = v
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        r = min(w / 2, h * 0.8) - 12
        c = QPointF(w / 2, h * 0.85)
        fg = _fg(self)
        p.setPen(QPen(fg, 3))
        p.drawArc(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), 0, 180 * 16)
        p.setFont(QFont("Segoe UI", 8))
        for t in (-1, -0.5, 0, 0.5, 1):
            a = math.radians(90 - t * 90)
            p1 = QPointF(c.x() + r * math.cos(a), c.y() - r * math.sin(a))
            p2 = QPointF(c.x() + (r - 10) * math.cos(a), c.y() - (r - 10) * math.sin(a))
            p.drawLine(p1, p2)
            p.drawText(QRectF(p2.x() - 25, p2.y(), 50, 16), Qt.AlignmentFlag.AlignCenter,
                       f"{t * self.span:+.0f}°")
        v = max(-self.span, min(self.span, self.value))
        a = math.radians(90 - v / self.span * 90)
        p.setPen(QPen(QColor(RED), 4))
        p.drawLine(c, QPointF(c.x() + (r - 4) * math.cos(a), c.y() - (r - 4) * math.sin(a)))
        p.setPen(fg)
        p.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
        p.drawText(QRectF(0, 2, w, 22), Qt.AlignmentFlag.AlignCenter,
                   f"{self.title}: {self.value:+.1f}°")


# =============================================================================
class CubeWidget(QWidget):
    """Shaded cube rotated by roll (about X) and pitch (about Y)."""

    V = [(-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1),
         (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)]
    FACES = [((0, 1, 2, 3), "#e74c3c"), ((4, 5, 6, 7), "#2ecc71"),
             ((0, 1, 5, 4), "#3498db"), ((2, 3, 7, 6), "#f1c40f"),
             ((1, 2, 6, 5), "#9b59b6"), ((0, 3, 7, 4), "#1abc9c")]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.roll = self.pitch = 0.0
        self.setMinimumSize(220, 220)

    def set_angles(self, roll, pitch):
        self.roll, self.pitch = roll, pitch
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        s = min(w, h) * 0.2
        r, pt = math.radians(self.roll), math.radians(self.pitch)
        cr, sr, cp, sp = math.cos(r), math.sin(r), math.cos(pt), math.sin(pt)
        yaw, tilt = math.radians(35), math.radians(-25)    # 3/4 view from above
        cy, sy, ct, st = math.cos(yaw), math.sin(yaw), math.cos(tilt), math.sin(tilt)
        pts = []
        for x, y, z in self.V:
            x, y, z = x * 1.2, y * 0.25, z * 0.9           # flat like a hand
            y, z = y * cr - z * sr, y * sr + z * cr          # roll about X
            x, y = x * cp - y * sp, x * sp + y * cp          # pitch about Z
            x, z = x * cy + z * sy, -x * sy + z * cy         # camera yaw
            y, z = y * ct - z * st, y * st + z * ct          # camera tilt
            f = 8.0 / (8.0 + z)
            pts.append((w / 2 + x * s * f, h / 2 - y * s * f, z))
        faces = sorted(self.FACES, key=lambda fc: -sum(pts[i][2] for i in fc[0]))
        for idx, col in faces:
            poly = QPolygonF([QPointF(pts[i][0], pts[i][1]) for i in idx])
            p.setBrush(QColor(col))
            p.setPen(QPen(QColor("#222"), 1.5))
            p.drawPolygon(poly)
        p.setPen(_fg(self))
        p.drawText(QRectF(0, h - 22, w, 20), Qt.AlignmentFlag.AlignCenter,
                   f"roll {self.roll:+.0f}°   pitch {self.pitch:+.0f}°")


# =============================================================================
class _Ring(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.value = 0.0
        self.setFixedSize(64, 64)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(6, 6, 52, 52)
        p.setPen(QPen(QColor(GREY), 6))
        p.drawEllipse(rect)
        p.setPen(QPen(QColor(GREEN if self.value >= 1.0 else YELLOW), 6))
        p.drawArc(rect, 90 * 16, -int(360 * 16 * max(0.0, min(1.0, self.value))))


class GestureIndicator(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.name = QLabel("—")
        self.name.setFont(QFont("Segoe UI", 22, QFont.Weight.Bold))
        self.candidate = QLabel("")
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setFormat("confidence %p%")
        self.ring = _Ring()
        left = QVBoxLayout()
        left.addWidget(self.name)
        left.addWidget(self.candidate)
        left.addWidget(self.bar)
        lay = QHBoxLayout(self)
        lay.addLayout(left, 1)
        lay.addWidget(self.ring)

    def set_state(self, name, confidence, candidate=""):
        self.name.setText(name.replace("_", " "))
        self.candidate.setText(f"debouncing → {candidate.replace('_', ' ')}"
                               if candidate and candidate != name else "stable")
        self.bar.setValue(int(confidence * 100))
        self.ring.value = confidence
        self.ring.update()


# =============================================================================
class StatusLight(QWidget):
    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.color = GREY
        self.title = QLabel(f"<b>{title}</b>")
        self.text = QLabel("—")
        self.text.setWordWrap(True)
        self.dot = QLabel()
        self.dot.setFixedSize(16, 16)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.addWidget(self.dot)
        col = QVBoxLayout()
        col.setSpacing(0)
        col.addWidget(self.title)
        col.addWidget(self.text)
        lay.addLayout(col, 1)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.set(GREY, "—")

    def set(self, color, text):
        self.color = color
        self.dot.setStyleSheet(f"background:{color};border-radius:8px;")
        self.text.setText(text)


# =============================================================================
class QrWidget(QWidget):
    """QR code of a link. Always black on white so phone cameras read it in
    the dark theme too. Without the qrcode package it shows a hint instead."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._text = None
        self._matrix = None
        self._msg = ""
        self.setMinimumSize(230, 230)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_text(self, text):
        if text == self._text:
            return
        self._text, self._matrix, self._msg = text, None, ""
        if text:
            try:
                import qrcode
                qr = qrcode.QRCode(border=2,
                                   error_correction=qrcode.constants.ERROR_CORRECT_M)
                qr.add_data(text)
                qr.make(fit=True)
                self._matrix = qr.get_matrix()
            except ImportError:
                self._msg = "Install the 'qrcode' package\nto show a QR code here."
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        if not self._matrix:
            p.setPen(_fg(self))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._msg)
            return
        n = len(self._matrix)
        cell = max(1, min(self.width(), self.height()) // n)
        size = cell * n
        x0, y0 = (self.width() - size) // 2, (self.height() - size) // 2
        p.fillRect(x0, y0, size, size, QColor("#ffffff"))
        black = QColor("#000000")
        for r, row in enumerate(self._matrix):
            for c, dark in enumerate(row):
                if dark:
                    p.fillRect(x0 + c * cell, y0 + r * cell, cell, cell, black)
