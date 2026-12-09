# -*- coding: utf-8 -*-
"""查询系统设置页：能建、能启停、地址正确、配置落库。"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.core import db  # noqa: E402
from app.core.repo import ConfigRepo  # noqa: E402


def test_web_settings_page_start_stop_and_config(tmp_path):
    db.close_current()
    db.init_db(tmp_path / "web_settings_page.db")

    from PySide6.QtWidgets import QApplication  # noqa: PLC0415

    app = QApplication.instance() or QApplication([])

    from app.ui.pages.web_settings_page import WebSettingsPage  # noqa: PLC0415

    page = WebSettingsPage()
    page.host.setText("127.0.0.1")
    page.port.setValue(18622)
    page.token.setText("t1")
    page._start()
    try:
        assert "运行中" in page.status.text()
        assert "18622" in page.url_label.text()
        assert "token=t1" in page.url_label.text()
        # 配置已落库
        assert ConfigRepo.get("web.host") == "127.0.0.1"
        assert ConfigRepo.get("web.port") == "18622"
        assert ConfigRepo.get("web.token") == "t1"
        # 二次启动是幂等的（不会重复 bind）
        page._start()
    finally:
        page._stop()
        page.close()
        db.close_current()
    assert "未启动" in page.status.text()
