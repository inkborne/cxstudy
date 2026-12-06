# -*- coding: utf-8 -*-
"""无头渲染课程页工具栏，确认「仅答题」按钮排位正确。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

from app.ui.pages.course_page import CoursePage  # noqa: E402


def main() -> int:
    app = QApplication.instance() or QApplication([])
    page = CoursePage()
    page.resize(1100, 300)

    bar = page.findChild(QPushButton, "btn_quiz_only")
    print("找到 btn_quiz_only:", bar is not None)
    if bar:
        print("  文字:", bar.text())
        print("  提示:", bar.toolTip().splitlines()[0])

    buttons = page.findChildren(QPushButton)
    names = [b.text() for b in buttons if b.text() in
             ("仅答题", "同步选中课程", "刷新列表", "开始刷课")]
    print("工具栏顺序:", names)

    page.grab().save(str(ROOT / "_ui_course.png"))
    print("截图已存 _ui_course.png")
    app.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
