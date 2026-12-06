# -*- coding: utf-8 -*-
"""用真实日志库验证历史页异步加载和虚拟表格不会卡住 UI。"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if "--real" not in sys.argv:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from PySide6.QtWidgets import QApplication  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from app.ui.pages.history_page import HistoryPage  # noqa: E402
from app.ui.theme import apply_theme  # noqa: E402


def main() -> int:
    started = time.perf_counter()
    fetched = HistoryPage._fetch({
        "account_id": None, "level": None, "module": None, "query": "",
    })
    fetch_s = time.perf_counter() - started

    app = QApplication([])
    apply_theme(app)
    page = HistoryPage()
    page.resize(1400, 850)
    page.show()
    deadline = time.perf_counter() + 10
    while page._loading and time.perf_counter() < deadline:
        QTest.qWait(25)
    QTest.qWait(200)

    print("database rows:", len(fetched["rows"]))
    print("database fetch seconds:", round(fetch_s, 3))
    print("page loaded:", page._loaded)
    print("model rows:", page.model.rowCount())
    print("page blocking load:", page._loading)
    if page.model.rowCount():
        select_started = time.perf_counter()
        page.table.selectRow(0)
        page._show_detail()
        print("detail seconds:", round(time.perf_counter() - select_started, 4))
        print("detail chars:", len(page.detail.toPlainText()))

    shot = ROOT / "_verify" / "history_page_fixed.png"
    shot.parent.mkdir(parents=True, exist_ok=True)
    page.grab().save(str(shot))
    print("screenshot:", shot)
    page.close()
    return 0 if page._loaded and not page._loading else 1


if __name__ == "__main__":
    raise SystemExit(main())
