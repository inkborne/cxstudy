# -*- coding: utf-8 -*-
"""查询系统设置（运营面板）：双端口启停、地址/二维码、口令显隐、访问统计与访问/IP/每日表。"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest import mock  # noqa: E402

from app.core import db  # noqa: E402
from app.core.repo import ConfigRepo  # noqa: E402


def test_web_settings_page_start_stop_and_config(tmp_path):
    db.close_current()
    db.init_db(tmp_path / "web_settings_page.db")

    from PySide6.QtWidgets import QApplication, QLineEdit  # noqa: PLC0415

    app = QApplication.instance() or QApplication([])

    from app.ui.pages.web_settings_page import WebSettingsPage  # noqa: PLC0415

    page = WebSettingsPage()
    # ---- 初始（未启动）状态：运营面板结构齐全 ----
    assert "未启动" in page.status.text()
    assert page.url_label.text() == "服务未启动" and page.admin_url_label.text() == "服务未启动"
    assert page.qr_label.isHidden() and not page.qr_placeholder.isHidden()
    assert not page.btn_copy.isEnabled() and not page.btn_open.isEnabled() and not page.btn_open_admin.isEnabled()
    assert page.btn_start.isEnabled() and not page.btn_stop.isEnabled()
    # 访问数据卡片与三张表存在（空数据时显示提示）
    assert page.visit_table.columnCount() == 6 and page.ip_table.columnCount() == 7 and page.daily_table.columnCount() == 4
    assert page.ip_table.horizontalHeaderItem(6).text() == "操作"
    assert page.order_port.value() == 8888          # 自助下单端口默认 8888
    assert page.ban_ip_input.placeholderText().startswith("输入 IP 地址")
    assert page.stat_today_value.text() == "0" and page.stat_ban_value.text() == "0"
    assert not page.visit_empty.isHidden() and not page.ip_empty.isHidden() and not page.daily_empty.isHidden()

    page.host.setText("127.0.0.1")
    page.port.setValue(18622)
    page.admin_port.setValue(18623)
    page.notice_port.setValue(18624)
    page.order_port.setValue(18625)
    page.token.setText("t1")
    # 后台口令默认隐藏，点「显示 / 隐藏」切换
    assert page.token.echoMode() == QLineEdit.Password and page.btn_token_eye.text() == "显示"
    page.btn_token_eye.click()
    assert page.token.echoMode() == QLineEdit.Normal and page.btn_token_eye.text() == "隐藏"
    page.btn_token_eye.click()
    assert page.token.echoMode() == QLineEdit.Password and page.btn_token_eye.text() == "显示"

    page._start()
    try:
        from app.server import http_server  # noqa: PLC0415

        assert "运行中" in page.status.text() and page.status.objectName() == "svcPillOn"
        # 查课地址：干净无口令；后台地址显示不带 token，完整地址（含 ?token=）只用于打开/复制后台
        assert page.url_label.text() == "http://127.0.0.1:18622/"
        assert page.admin_url_label.text() == "http://127.0.0.1:18623/admin"
        assert page._admin_url == "http://127.0.0.1:18623/admin?token=t1"
        assert page.token.text() == "t1" and page.token.echoMode() == QLineEdit.Password
        assert "后台访问口令已生效" in page.token_hint.text() and "t1" not in page.token_hint.text()
        assert not page.qr_label.isHidden() and page.qr_placeholder.isHidden()
        assert page.qr_label.pixmap() is not None and not page.qr_label.pixmap().isNull()
        assert page.btn_stop.isEnabled() and not page.btn_start.isEnabled()
        for b in (page.btn_copy, page.btn_copy_admin, page.btn_open, page.btn_open_admin):
            assert b.isEnabled()
        # 复制按钮：查课地址无口令；后台地址含后台口令
        page._copy()
        assert QApplication.clipboard().text() == "http://127.0.0.1:18622/"
        page._copy_admin()
        assert QApplication.clipboard().text() == "http://127.0.0.1:18623/admin?token=t1"
        # 两个端口都真的监听着
        assert http_server.get_port() == 18622
        assert http_server.get_admin_port() == 18623
        assert http_server.get_notice_port() == 18624
        assert http_server.get_order_port() == 18625
        assert http_server.is_split() is True
        # 配置已落库
        assert ConfigRepo.get("web.host") == "127.0.0.1"
        assert ConfigRepo.get("web.port") == "18622"
        assert ConfigRepo.get("web.admin_port") == "18623"
        assert ConfigRepo.get("web.notice_port") == "18624"
        assert ConfigRepo.get("web.order_port") == "18625"
        assert ConfigRepo.get("web.token") == "t1"
        # 二次启动是幂等的（不会重复 bind）
        page._start()
    finally:
        page._stop()
        page.close()
        db.close_current()
    assert "未启动" in page.status.text() and page.status.objectName() == "svcPillOff"
    assert page.url_label.text() == "服务未启动" and page.admin_url_label.text() == "服务未启动"
    assert page.qr_label.isHidden() and not page.qr_placeholder.isHidden()
    assert page.btn_start.isEnabled() and not page.btn_stop.isEnabled() and not page.btn_copy.isEnabled()

    # 两端口相同应拒绝启动
    db.init_db(tmp_path / "web_settings_page.db")
    page2 = WebSettingsPage()
    page2.port.setValue(19001)
    page2.admin_port.setValue(19001)
    from unittest import mock

    with mock.patch("app.ui.pages.web_settings_page.QMessageBox.warning") as warn:
        page2._start()
        assert warn.called and not page2._is_running()
    page2.close()
    db.close_current()


def test_web_settings_dashboard_access_statistics(tmp_path):
    """访问量 / 独立 IP / 学号查询 / 封禁 IP 统计卡 + 最近访问 / IP 统计 / 每日访问量三张表。"""
    db.close_current()
    db.init_db(tmp_path / "web_settings_dash.db")

    from PySide6.QtWidgets import QApplication  # noqa: PLC0415

    app = QApplication.instance() or QApplication([])

    from app.ui.pages.web_settings_page import WebSettingsPage  # noqa: PLC0415

    # 造数据：今日 4 条（page/lookup/refresh/ban，来自 2 个 IP）+ 3 天前 1 条（第三个 IP）
    db.execute("INSERT INTO portal_visit(ip,method,path,query_key,status,ua) VALUES(?,?,?,?,?,?)",
               ("10.0.0.5", "GET", "page", "", 200, "UA-Phone/1.0"))
    db.execute("INSERT INTO portal_visit(ip,method,path,query_key,status,ua) VALUES(?,?,?,?,?,?)",
               ("10.0.0.5", "GET", "lookup", "2025000001", 200, "UA-Phone/1.0"))
    db.execute("INSERT INTO portal_visit(ip,method,path,query_key,status,ua) VALUES(?,?,?,?,?,?)",
               ("10.0.0.5", "POST", "refresh", "", 200, "UA-Phone/1.0"))
    db.execute("INSERT INTO portal_visit(ip,method,path,query_key,status,ua) VALUES(?,?,?,?,?,?)",
               ("10.0.0.9", "GET", "ban", "", 429, "UA-Bot/9"))
    db.execute("INSERT INTO portal_visit(ip,method,path,query_key,status,ua,created_at) VALUES(?,?,?,?,?,?,datetime('now','localtime','-3 days'))",
               ("10.0.0.7", "GET", "page", "", 200, "UA-Old/7"))

    page = WebSettingsPage()
    try:
        page._refresh_visits()
        # ---- 统计卡 ----
        assert page.stat_today_value.text() == "4" and page.stat_today_hint.text() == "累计 5 次"
        assert page.stat_ips_value.text() == "2" and page.stat_ips_hint.text() == "累计 3 个 IP"
        assert page.stat_lookup_value.text() == "1" and page.stat_lookup_hint.text() == "累计 1 次"
        assert page.stat_ban_value.text() == "0" and page.stat_ban_value.objectName() == "statTileValue"
        # ---- 最近访问记录（倒序，最新是封禁记录）----
        assert page.visit_table.rowCount() == 5 and page.visit_empty.isHidden()
        row0 = [page.visit_table.item(0, c).text() for c in range(6)]
        assert row0[1] == "10.0.0.9" and row0[2] == "封禁 10 分钟" and row0[4] == "429" and row0[5] == "UA-Bot/9"
        row1 = [page.visit_table.item(1, c).text() for c in range(6)]
        assert row1[1] == "10.0.0.5" and row1[2] == "手动回源刷新"
        row2 = [page.visit_table.item(2, c).text() for c in range(6)]
        assert row2[2] == "学号查询" and row2[3] == "2025000001"
        row4 = [page.visit_table.item(4, c).text() for c in range(6)]
        assert row4[1] == "10.0.0.7" and row4[2] == "打开查课页"
        # ---- IP 统计 ----
        assert page.ip_table.rowCount() == 3 and page.ip_empty.isHidden()
        ip_map = {page.ip_table.item(r, 0).text(): [page.ip_table.item(r, c).text() for c in range(6)] for r in range(3)}
        assert ip_map["10.0.0.5"][1:3] == ["3", "1"] and ip_map["10.0.0.5"][5] == "正常"
        assert ip_map["10.0.0.9"][1:3] == ["1", "0"] and ip_map["10.0.0.9"][5] == "正常"
        assert "10.0.0.7" in ip_map
        # ---- 每日访问量（今日 + 3 天前）----
        assert page.daily_table.rowCount() == 2 and page.daily_empty.isHidden()
        assert page.daily_table.item(0, 1).text() == "4" and page.daily_table.item(0, 2).text() == "2" and page.daily_table.item(0, 3).text() == "1"
        assert page.daily_table.item(1, 1).text() == "1" and page.daily_table.item(1, 2).text() == "1"

        # ---- 模拟 10.0.0.9 被封禁：统计卡变琥珀色、IP 统计显示「封禁中 · 剩余 N 秒」----
        from app.server import http_server  # noqa: PLC0415

        http_server._rate_limit_reset()
        for _ in range(25):
            http_server._portal_ip_check("10.0.0.9")
        assert http_server._ip_banned_remaining("10.0.0.9") > 0
        page._refresh_visits()
        assert page.stat_ban_value.text() == "1"
        assert page.stat_ban_value.objectName() == "statTileValueWarn"
        assert "含永久封禁与自动封禁" in page.stat_ban_hint.text()
        ip_map = {page.ip_table.item(r, 0).text(): [page.ip_table.item(r, c).text() for c in range(6)] for r in range(page.ip_table.rowCount())}
        assert ip_map["10.0.0.9"][5].startswith("封禁中 · 剩余 ")
        assert ip_map["10.0.0.5"][5] == "正常"
        # 自动封禁行的操作按钮显示「解禁」
        idx9 = [page.ip_table.item(r, 0).text() for r in range(page.ip_table.rowCount())].index("10.0.0.9")
        assert page.ip_table.item(idx9, 6).text() == "解禁"
        assert page.stat_ban_hint.text() == "含永久封禁与自动封禁 · 可在下方解禁"
        # 行内「解禁」：清掉自动封禁，立即恢复
        with mock.patch.object(page, "_ask", return_value=True):
            idx_click = [page.ip_table.item(r, 0).text() for r in range(page.ip_table.rowCount())].index("10.0.0.9")
            page._on_ip_cell_clicked(idx_click, 6)
        assert http_server._ip_ban_info("10.0.0.9")["banned"] is False
        assert page.stat_ban_value.text() == "0" and page.stat_ban_value.objectName() == "statTileValue"
        idx9 = [page.ip_table.item(r, 0).text() for r in range(page.ip_table.rowCount())].index("10.0.0.9")
        assert page.ip_table.item(idx9, 5).text() == "正常" and page.ip_table.item(idx9, 6).text() == "永久封禁"
        assert "已解禁 IP 10.0.0.9" in page.action_hint.text()
        assert page.visit_table.item(0, 2).text() == "手动解禁 IP"

        # ---- 行内「封禁」：正常 IP → 手动封禁（直到解禁，持久化 portal_ban）----
        with mock.patch.object(page, "_ask", return_value=True) as ask:
            idx_click = [page.ip_table.item(r, 0).text() for r in range(page.ip_table.rowCount())].index("10.0.0.9")
            page._on_ip_cell_clicked(idx_click, 0)      # 点非操作列：不触发
            assert not ask.called
            page._on_ip_cell_clicked(idx_click, 6)      # 点「操作」列：封禁
            assert ask.called
        info = http_server._ip_ban_info("10.0.0.9")
        assert info["banned"] and info["manual"] and info["indefinite"]
        assert "已永久封禁 IP 10.0.0.9" in page.action_hint.text() and "跳转" in page.action_hint.text()
        idx9 = [page.ip_table.item(r, 0).text() for r in range(page.ip_table.rowCount())].index("10.0.0.9")
        assert page.ip_table.item(idx9, 5).text() == "永久封禁"
        assert page.ip_table.item(idx9, 6).text() == "解禁"
        assert page.stat_ban_value.text() == "1" and page.stat_ban_value.objectName() == "statTileValueWarn"
        row0 = [page.visit_table.item(0, c).text() for c in range(6)]
        assert row0[1] == "10.0.0.9" and row0[2] == "永久封禁 IP" and row0[3] == "永久（直到手动解禁）"
        assert db.query_one("SELECT ip FROM portal_ban WHERE ip='10.0.0.9'") is not None
        # 已正常 IP 的操作列仍为「永久封禁」
        idx5 = [page.ip_table.item(r, 0).text() for r in range(page.ip_table.rowCount())].index("10.0.0.5")
        assert page.ip_table.item(idx5, 6).text() == "永久封禁"
        # 再点行内按钮 → 确认解禁
        with mock.patch.object(page, "_ask", return_value=True):
            idx_click = [page.ip_table.item(r, 0).text() for r in range(page.ip_table.rowCount())].index("10.0.0.9")
            page._on_ip_cell_clicked(idx_click, 6)
        assert not http_server._ip_ban_info("10.0.0.9")["banned"]
        assert "已解禁 IP 10.0.0.9" in page.action_hint.text()
        idx9 = [page.ip_table.item(r, 0).text() for r in range(page.ip_table.rowCount())].index("10.0.0.9")
        assert page.ip_table.item(idx9, 5).text() == "正常" and page.ip_table.item(idx9, 6).text() == "永久封禁"
        assert page.visit_table.item(0, 2).text() == "手动解禁 IP"

        # ---- 输入框封禁不在访问记录里的 IP（任意合法 IP 都可封）----
        with mock.patch.object(page, "_ask", return_value=True):
            page.ban_ip_input.setText("10.0.0.200")
            page._ban_from_input()
        assert http_server._ip_ban_info("10.0.0.200")["banned"] is True and page.ban_ip_input.text() == ""
        prow = db.query_one("SELECT ip, banned_until, actor FROM portal_ban WHERE ip='10.0.0.200'")
        assert prow is not None and float(prow["banned_until"]) == 0.0 and prow["actor"] == "桌面端"
        assert page.stat_ban_value.text() == "1"
        with mock.patch.object(page, "_ask", return_value=True):
            page.ban_ip_input.setText("10.0.0.200")
            page._unban_from_input()
        assert not http_server._ip_ban_info("10.0.0.200")["banned"] and page.ban_ip_input.text() == ""
        assert db.query_one("SELECT ip FROM portal_ban WHERE ip='10.0.0.200'") is None
        assert page.stat_ban_value.text() == "0"

        # ---- 取消确认不生效 ----
        with mock.patch.object(page, "_ask", return_value=False):
            page.ban_ip_input.setText("10.0.0.201")
            page._ban_from_input()
        assert not http_server._ip_ban_info("10.0.0.201")["banned"]
        # ---- 非法 / 空 IP 提示 ----
        with mock.patch("app.ui.pages.web_settings_page.QMessageBox.warning") as warn:
            page.ban_ip_input.setText("not-an-ip")
            page._ban_from_input()
            assert warn.called
        with mock.patch("app.ui.pages.web_settings_page.QMessageBox.information") as info_box:
            page.ban_ip_input.setText("   ")
            page._ban_from_input()
            assert info_box.called
        page.ban_ip_input.setText("")
        # 刷新按钮与三张表的标签可访问
        assert page.btn_refresh_visits.text() == "刷新数据"
        assert [page.visit_tabs.tabText(i) for i in range(page.visit_tabs.count())] == ["最近访问记录", "IP 统计", "每日访问量"]
    finally:
        try:
            from app.server import http_server  # noqa: PLC0415

            http_server._rate_limit_reset()
            http_server._manual_bans.clear()
        except Exception:  # noqa: BLE001
            pass
        page.close()
        db.close_current()
