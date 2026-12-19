"""Draws the app icon. Run `python make_icon.py out.ico` (or .png) to save it for the build."""

from __future__ import annotations

import sys

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QGuiApplication, QIcon, QPainter, QPainterPath, QPen, QPixmap


def draw(size: int) -> QPixmap:
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size / 64, size / 64)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(QColor("#3b82f6")))
    p.drawRoundedRect(QRectF(2, 2, 60, 60), 14, 14)
    p.setPen(
        QPen(QColor("white"), 6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
             Qt.PenJoinStyle.RoundJoin)
    )
    p.setBrush(Qt.BrushStyle.NoBrush)
    tray = QPainterPath(QPointF(14, 36))  # an open box (the shelf)...
    tray.lineTo(14, 50)
    tray.lineTo(50, 50)
    tray.lineTo(50, 36)
    p.drawPath(tray)
    p.drawLine(QPointF(32, 12), QPointF(32, 38))  # ...with an arrow dropping in
    arrow = QPainterPath(QPointF(23, 29))
    arrow.lineTo(32, 38)
    arrow.lineTo(41, 29)
    p.drawPath(arrow)
    p.end()
    return pix


def make_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 20, 24, 32, 48, 64):
        icon.addPixmap(draw(size))
    return icon


if __name__ == "__main__":
    app = QGuiApplication(sys.argv)
    sys.exit(0 if draw(256).save(sys.argv[1]) else 1)
