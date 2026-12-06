# -*- coding: utf-8 -*-
"""检查托盘图标资源与“最小化后仍在托盘”的完整生命周期。"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

if "--real" not in sys.argv:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS",
    "--no-sandbox --disable-gpu",
)


def main() -> int:
    os.environ["CX_DATA_DIR"] = tempfile.mkdtemp(prefix="cxtray_")
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

    from app import paths
    from app.core import db

    paths.ensure_dirs()
    db.init_db()

    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest

    from app.ui.main_window import MainWindow
    from app.ui.theme import apply_theme

    app = QApplication([])
    app.setApplicationName("CxStudy")
    app.setQuitOnLastWindowClosed(False)
    apply_theme(app)
    win = MainWindow()
    win.show()
    QTest.qWait(700)

    tray = win.tray
    print("系统托盘可用 :", tray.isSystemTrayAvailable())
    print("托盘可见     :", tray.isVisible())
    icon = tray.icon()
    print("图标 isNull  :", icon.isNull())
    for size in (16, 24, 32, 48):
        pix = icon.pixmap(size, size)
        empty = pix.isNull()
        print(f"  {size}x{size}: null={empty} size={pix.width()}x{pix.height()}")
    print("窗口图标 null:", win.windowIcon().isNull())
    win.showMinimized()
    QTest.qWait(1600)
    print("最小化后窗口可见:", win.isVisible())
    print("最小化后窗口状态:", win.isMinimized())
    print("最小化后托盘可见:", tray.isVisible())
    print("托盘登记区域       :", tray.geometry().getRect())
    print("最后窗口关闭即退出 :", app.quitOnLastWindowClosed())
    if "--shot" in sys.argv:
        try:
            from PIL import ImageGrab
            from PySide6.QtWidgets import QApplication as _App

            _App.processEvents()
            out = Path(__file__).resolve().parent.parent / "_verify" / "tray_lifecycle.png"
            out.parent.mkdir(parents=True, exist_ok=True)
            ImageGrab.grab().save(out)
            print("屏幕截图           :", out)
        except Exception as exc:
            print("屏幕截图失败       :", exc)
    win._restore()
    QTest.qWait(300)
    print("恢复后窗口可见     :", win.isVisible())
    win.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
