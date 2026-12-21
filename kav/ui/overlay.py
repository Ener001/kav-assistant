"""Click-through, always-on-top overlay that draws the model's highlight boxes on the real screen.

The boxes point at something that was on the screen: when what's under them changes (scrolled, another page, another
window), they go away instead of pointing at the wrong thing. The overlay is left out of screen captures, so comparing
captures of that area sees only what's underneath."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from .. import screen as screen_mod

ACCENT = QColor("#23d5ff")


class _ScreenOverlay(QWidget):
    def __init__(self, qscreen):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool |
                         Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setGeometry(qscreen.geometry())
        self.boxes: list[tuple[QRectF, str]] = []
        screen_mod.exclude_from_capture(int(self.winId()))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        font = QFont("Segoe UI", 10, QFont.DemiBold)
        p.setFont(font)
        fm = QFontMetrics(font)
        for rect, label in self.boxes:
            for width, alpha in ((9, 40), (5, 70), (2.2, 255)):   # soft glow + crisp edge
                c = QColor(ACCENT); c.setAlpha(alpha)
                p.setPen(QPen(c, width))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(rect, 8, 8)
            fill = QColor(ACCENT); fill.setAlpha(28)
            p.fillRect(rect.adjusted(2, 2, -2, -2), fill)
            if label:
                tw = fm.horizontalAdvance(label) + 16
                th = fm.height() + 8
                ly = rect.top() - th - 4 if rect.top() - th - 4 > 0 else rect.bottom() + 4
                tag = QRectF(rect.left(), ly, tw, th)
                path = QPainterPath()
                path.addRoundedRect(tag, 6, 6)
                p.fillPath(path, QColor(10, 14, 24, 230))
                p.setPen(QPen(ACCENT, 1.2))
                p.drawPath(path)
                p.setPen(QColor("white"))
                p.drawText(tag, Qt.AlignCenter, label)
        p.end()


CHANGED = 0.06            # this share of the area looks different: the screen changed under the boxes


def _area(regions: list[dict]) -> dict | None:
    """The physical-pixel area around all boxes (a margin, so scrolling past them counts too)."""
    if not regions:
        return None
    m = 40
    x1, y1 = min(r["x"] for r in regions) - m, min(r["y"] for r in regions) - m
    x2, y2 = max(r["x"] + r["w"] for r in regions) + m, max(r["y"] + r["h"] for r in regions) + m
    return {"left": int(x1), "top": int(y1), "width": max(1, int(x2 - x1)), "height": max(1, int(y2 - y1))}


def _look(area: dict):
    """A small grey picture of the area, without Kav's own overlays."""
    import mss
    import numpy as np
    with mss.mss() as s:
        v = s.monitors[0]                                  # keep it on the screens
        left, top = max(area["left"], v["left"]), max(area["top"], v["top"])
        right = min(area["left"] + area["width"], v["left"] + v["width"])
        bottom = min(area["top"] + area["height"], v["top"] + v["height"])
        if right - left < 8 or bottom - top < 8:
            return None
        img = np.asarray(s.grab({"left": left, "top": top, "width": right - left, "height": bottom - top}))
    grey = img[:, :, :3].mean(axis=2)
    step = max(1, max(grey.shape) // 160)                 # ~160 px across is plenty, and quick
    return grey[::step, ::step].astype(np.int16)


def changed(before, now) -> bool:
    if before is None or now is None or before.shape != now.shape:
        return before is not None or now is not None
    return float((abs(now - before) > 24).mean()) > CHANGED


class AnnotationManager:
    def __init__(self, seconds: int = 45):
        self.seconds = seconds
        self.overlays: dict[str, _ScreenOverlay] = {}
        self.timer = QTimer()
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.clear)
        self.watch = QTimer(interval=350)
        self.watch.timeout.connect(self._check)
        self.area = self.before = None
        self.window = 0

    def show(self, regions: list[dict]):
        self.clear()
        screens = {s.name(): s for s in QGuiApplication.screens()}
        for r in regions:
            qs = screens.get(r["device"]) or QGuiApplication.primaryScreen()
            dpr = qs.devicePixelRatio()
            g = qs.geometry()
            # physical pixels (relative to the monitor) -> Qt logical coordinates on that screen
            rect = QRectF((r["x"] - r["mon_x"]) / dpr, (r["y"] - r["mon_y"]) / dpr, r["w"] / dpr, r["h"] / dpr)
            ov = self.overlays.get(qs.name())
            if ov is None:
                ov = self.overlays[qs.name()] = _ScreenOverlay(qs)
                ov.setGeometry(g)
            ov.boxes.append((rect, r["label"]))
        for ov in self.overlays.values():
            ov.show()
            ov.update()
        self.timer.start(self.seconds * 1000)
        self.area, self.before, self.window = _area(regions), None, screen_mod.foreground_window()
        QTimer.singleShot(250, self._start_watch)           # the picture underneath, once the boxes are up

    def _start_watch(self):
        if self.area is None:
            return
        try:
            self.before = _look(self.area)
        except Exception:
            self.area = None                                 # can't look: the time limit still clears them
            return
        self.watch.start()

    def _check(self):
        window = screen_mod.foreground_window()               # 0 = one of Kav's own windows: that doesn't count
        try:
            moved = bool(window and self.window and window != self.window) or changed(self.before, _look(self.area))
        except Exception:
            moved = False
        if moved:
            self.clear()

    def clear(self):
        self.watch.stop()
        self.area = None
        for ov in self.overlays.values():
            ov.boxes.clear()
            ov.hide()
