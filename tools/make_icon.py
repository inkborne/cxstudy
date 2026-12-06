# -*- coding: utf-8 -*-
"""生成应用图标 app.ico（Qt 绘制 → PNG → PNG-in-ICO 容器）。

只依赖 PySide6，不需要 Pillow。多尺寸：16/32/48/64/128/256。
用法：python tools/make_icon.py [输出路径]
"""

from __future__ import annotations

import os
import struct
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QByteArray, QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter, QPainterPath, QPen  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

SIZES = (16, 32, 48, 64, 128, 256)


def render(size: int) -> bytes:
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)

    # 圆角底板 + 渐变
    radius = size * 0.22
    rect = QRectF(size * 0.04, size * 0.04, size * 0.92, size * 0.92)
    grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
    grad.setColorAt(0.0, QColor("#2f6fed"))
    grad.setColorAt(1.0, QColor("#1b3fa8"))
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    p.fillPath(path, grad)

    # 中间书本/对勾图形：两条斜线组成勾
    pen = QPen(QColor("#ffffff"))
    pen.setWidthF(max(1.5, size * 0.075))
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    tick = QPainterPath()
    tick.moveTo(size * 0.28, size * 0.52)
    tick.lineTo(size * 0.44, size * 0.68)
    tick.lineTo(size * 0.74, size * 0.34)
    p.drawPath(tick)

    # 小尺寸补一个进度弧，避免看起来太空
    if size >= 48:
        p.setPen(QPen(QColor(255, 255, 255, 70), max(1.0, size * 0.02)))
        p.drawEllipse(QRectF(size * 0.16, size * 0.16, size * 0.68, size * 0.68))
    p.end()

    buf = QByteArray()
    buffer = QBuffer(buf)          # 必须持有 QByteArray 引用，否则 PySide 悬垂崩溃
    buffer.open(QBuffer.WriteOnly)
    img.save(buffer, "PNG")
    buffer.close()
    return bytes(buf.data())


def build_ico(images: dict[int, bytes], out: Path) -> None:
    """PNG-in-ICO：头 + 目录 + 各尺寸 PNG 数据。"""
    count = len(images)
    header = struct.pack("<HHH", 0, 1, count)
    entries = b""
    offset = 6 + 16 * count
    payload = b""
    for size, data in sorted(images.items()):
        dim = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        payload += data
        offset += len(data)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(header + entries + payload)


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "app.ico"
    app = QApplication.instance() or QApplication([])
    images = {size: render(size) for size in SIZES}
    build_ico(images, out)
    # 顺便留一张 256 PNG 给界面/文档用
    png = out.with_name("app_icon_256.png")
    png.write_bytes(images[256])
    print(f"icon -> {out} ({out.stat().st_size} bytes), preview -> {png}")
    del app
    return 0


if __name__ == "__main__":
    sys.exit(main())
