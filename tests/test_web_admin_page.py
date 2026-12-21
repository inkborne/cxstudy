# -*- coding: utf-8 -*-
"""后台系统管理页：能建、能列、列头与权限展示正确。"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.core import db  # noqa: E402


def test_web_admin_page_lists_and_columns(tmp_path):
    db.close_current()
    db.init_db(tmp_path / "web_admin_page.db")

    from PySide6.QtWidgets import QApplication  # noqa: PLC0415

    app = QApplication.instance() or QApplication([])

    from app.server import auth  # noqa: PLC0415

    auth.ensure_schema()
    auth.create_user("ptest", "Abc12345", role="user",
                     perms={"view": 1, "rebuild": 0})

    from app.ui.pages.web_admin_page import WebAdminPage  # noqa: PLC0415

    page = WebAdminPage()
    try:
        headers = [page.table.horizontalHeaderItem(i).text()
                   for i in range(page.table.columnCount())]
        assert headers == ["账号", "角色", "状态", "权限", "锁定", "操作"]
        rows = [page.table.item(r, 0).text() for r in range(page.table.rowCount())]
        assert "ptest" in rows and "admin" in rows
        # 普通用户权限展示 + 管理员「全部权限」
        for r in range(page.table.rowCount()):
            name = page.table.item(r, 0).text()
            perm = page.table.item(r, 3).text()
            if name == "ptest":
                assert "查看✓" in perm and "重刷✗" in perm
            if name == "admin":
                assert perm == "全部权限"
    finally:
        page.close()
        db.close_current()
