"""Makes the shelf grow out of the tray icon and get pulled back into it.

A picture of the window is animated rather than the window itself, so the
contents scale smoothly instead of being laid out again on every frame.
"""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import (
    QEasingCurve,
    QElapsedTimer,
    QObject,
    QPointF,
    QRect,
    QRectF,
    Qt,
    QTimer,
)
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QWidget

OPEN_MS = 320
CLOSE_MS = 240
MAX_STEP_MS = 40  # a slow frame delays the motion instead of swallowing it


def open_curve() -> QEasingCurve:
    # Shoots out of the icon, speeding up, then lands softly.
    curve = QEasingCurve(QEasingCurve.Type.BezierSpline)
    curve.addCubicBezierSegment(QPointF(0.55, 0.0), QPointF(0.25, 1.0), QPointF(1.0, 1.0))
    return curve


def close_curve() -> QEasingCurve:
    # Keeps speeding up until it disappears into the icon.
    return QEasingCurve(QEasingCurve.Type.InCubic)


class _Ghost(QWidget):
    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.pixmap = QPixmap()
        self.icon_rect = QRectF()
        self.window_rect = QRectF()
        self.value = 0.0

    def current_rect(self) -> QRectF:
        a, b, v = self.icon_rect, self.window_rect, self.value
        wide = v**1.4  # width trails height a little, so it squeezes through the icon
        w = a.width() + (b.width() - a.width()) * wide
        h = a.height() + (b.height() - a.height()) * v
        center = a.center() + (b.center() - a.center()) * v
        return QRectF(center.x() - w / 2, center.y() - h / 2, w, h)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setOpacity(min(1.0, self.value * 4))
        rect = self.current_rect().translated(-QPointF(self.pos()))
        p.drawPixmap(rect, self.pixmap, QRectF(self.pixmap.rect()))


class TrayAnimator(QObject):
    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self.ghost = _Ghost()
        self._done: Callable[[], None] | None = None
        # Our own clock, started after the first frame is on screen. QVariantAnimation
        # counts the time spent preparing that frame and so skips the start of the motion.
        self._clock = QElapsedTimer()
        self._timer = QTimer(self, interval=8, timerType=Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)
        self._start = self._end = 0.0
        self._elapsed = 0
        self._duration = 1
        self._curve = open_curve()

    @property
    def running(self) -> bool:
        return self._timer.isActive()

    def play(
        self,
        opening: bool,
        pixmap: QPixmap | None,
        icon_rect: QRect,
        window_rect: QRect,
        done: Callable[[], None],
    ) -> None:
        """Animate open or closed. Called mid-animation, it turns round from where it is."""
        g = self.ghost
        if self.running:
            self._timer.stop()
        else:
            g.value = 0.0 if opening else 1.0
        if pixmap is not None:
            g.pixmap = pixmap
        g.icon_rect, g.window_rect = QRectF(icon_rect), QRectF(window_rect)
        g.setGeometry(icon_rect.united(window_rect))
        self._done = done
        self._start, self._end = g.value, 1.0 if opening else 0.0
        self._curve = open_curve() if opening else close_curve()
        full = OPEN_MS if opening else CLOSE_MS
        self._duration = max(80, int(full * abs(self._end - self._start)))
        g.show()
        g.raise_()
        g.repaint()
        self._elapsed = 0
        self._clock.start()
        self._timer.start()

    def _tick(self) -> None:
        self._elapsed += min(self._clock.restart(), MAX_STEP_MS)
        progress = min(1.0, self._elapsed / self._duration)
        self._step(self._start + (self._end - self._start) * self._curve.valueForProgress(progress))
        if progress >= 1.0:
            self._timer.stop()
            self._finish()

    def _step(self, value: float) -> None:
        g = self.ghost
        before = g.current_rect()
        g.value = value
        changed = before.united(g.current_rect()).translated(-QPointF(g.pos()))
        g.repaint(changed.toAlignedRect().adjusted(-2, -2, 2, 2))

    def _finish(self) -> None:
        done, self._done = self._done, None
        if done:
            done()
        # Leave the picture up for one frame so the real window can't flicker in.
        QTimer.singleShot(30, lambda: None if self.running else self.ghost.hide())
