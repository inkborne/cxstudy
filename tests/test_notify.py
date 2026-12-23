# -*- coding: utf-8 -*-
"""消息推送（Server酱 Turbo）：发送协议、开关/事件过滤/去重、配置页控件与主窗口事件钩子。"""

from __future__ import annotations

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.core import db  # noqa: E402
from app.core.repo import ConfigRepo  # noqa: E402


class _Stub:
    def __init__(self):
        self.requests: list[dict] = []
        self.mode = "ok"
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):  # noqa: N802
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n).decode("utf-8", "replace")
                form = {k: v[0] for k, v in parse_qs(raw).items()}
                outer.requests.append({"path": self.path, "form": form, "headers": dict(self.headers)})
                if outer.mode == "ok":
                    payload = {"code": 0, "message": "", "data": {"pushid": "p1", "readkey": "rk", "error": "SUCCESS"}}
                    status = 200
                elif outer.mode == "biz_error":
                    payload = {"code": 40001, "message": "bad sendkey"}
                    status = 200
                else:
                    payload = {"message": "server boom"}
                    status = 500
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.srv.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


@pytest.fixture()
def stub(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    s = _Stub()
    try:
        yield s
    finally:
        s.close()


def _fresh(tmp_path, name="notify.db"):
    db.close_current()
    db.init_db(tmp_path / name)


def _configure(key="SCT_TEST_SECRET_abc123", **overrides):
    cfg = {
        "notify.enabled": "1",
        "notify.serverchan_key": key,
        "notify.event_run_done": "1",
        "notify.event_run_failed": "1",
        "notify.event_account_alert": "1",
        "notify.event_schedule": "1",
        "notify.event_security": "0",
    }
    cfg.update(overrides)
    ConfigRepo.set_many(cfg)


# ---------------------------------------------------------------- 协议层
def test_serverchan_send_payload_and_errors_scrub_key(stub):
    from app.core.notify import send_serverchan

    key = "SCT_TEST_SECRET_abc123"
    res = send_serverchan(key, "CxStudy 测试推送", "第一行\n- 第二行", api_base=stub.base)
    assert res["ok"] is True and res["status"] == 200
    assert len(stub.requests) == 1
    req = stub.requests[0]
    assert req["path"] == f"/{key}.send"                       # Server酱 Turbo 接口：POST /<SendKey>.send
    assert req["form"]["title"] == "CxStudy 测试推送" and "第二行" in req["form"]["desp"]
    assert "application/x-www-form-urlencoded" in req["headers"].get("Content-Type", "")

    # 标题截断到 32 字
    send_serverchan(key, "标" * 50, "x", api_base=stub.base)
    assert len(stub.requests[-1]["form"]["title"]) == 32

    # 业务错误：code != 0 → 失败并带 message
    stub.mode = "biz_error"
    res = send_serverchan(key, "t", "d", api_base=stub.base)
    assert res["ok"] is False and "bad sendkey" in res["error"]

    # HTTP 500
    stub.mode = "http_error"
    res = send_serverchan(key, "t", "d", api_base=stub.base)
    assert res["ok"] is False and res["status"] == 500 and "server boom" in res["error"]

    # 空 key 不发请求；网络错误里不得泄漏 key
    n = len(stub.requests)
    assert send_serverchan("", "t", "d", api_base=stub.base)["error"] == "empty_key"
    assert len(stub.requests) == n
    res = send_serverchan(key, "t", "d", api_base="http://127.0.0.1:1")
    assert res["ok"] is False and "network_error" in res["error"] and key not in res["error"]


# ---------------------------------------------------------------- 开关 / 事件过滤 / 去重 / 异步队列
def test_notifier_filters_dedupe_async_and_test_send(tmp_path, stub):
    _fresh(tmp_path, "notify_flow.db")
    from app.core import notify as N

    svc = N.NotificationService(api_base=stub.base, dedupe_seconds=60)
    # 默认关闭：各类事件都被跳过，不发请求
    res = svc.notify_sync("run_done", "CxStudy 刷课全部完成", "d")
    assert res["ok"] is False and res["skipped"] is True and res["reason"] == "disabled"
    assert stub.requests == []
    # 开启但没填 key
    _configure(key="", **{})
    ConfigRepo.set("notify.enabled", "1")
    res = svc.notify_sync("run_done", "t", "d")
    assert res["skipped"] is True and res["reason"] == "no_key"
    # 事件未勾选
    _configure(key="SCT_TEST_SECRET_abc123", **{"notify.event_run_done": "0"})
    res = svc.notify_sync("run_done", "t", "d")
    assert res["skipped"] is True and res["reason"] == "event_disabled"
    assert stub.requests == []
    # 允许的事件：发送成功并写运行日志（不含 SendKey）
    _configure()
    res = svc.notify_sync("run_done", "CxStudy 刷课全部完成", "**全部完成** 100%")
    assert res["ok"] is True and len(stub.requests) == 1
    assert stub.requests[0]["form"]["title"] == "CxStudy 刷课全部完成"
    # 同类消息 60 秒内去重
    res2 = svc.notify_sync("run_done", "CxStudy 刷课全部完成", "dup")
    assert res2["skipped"] is True and res2["reason"] == "deduped" and len(stub.requests) == 1
    svc.reset_for_tests()
    assert svc.notify_sync("run_done", "CxStudy 刷课全部完成", "again")["ok"] is True
    assert len(stub.requests) == 2
    # 异步入队：后台线程发送
    res = svc.notify("run_failed", "CxStudy 任务失败：课程A", "原因")
    assert res["ok"] is True and res["queued"] is True
    deadline = time.time() + 3.0
    while len(stub.requests) < 3 and time.time() < deadline:
        time.sleep(0.02)
    assert len(stub.requests) == 3 and "任务失败" in stub.requests[-1]["form"]["title"]
    # 运行日志：只记录标题/结果，不出现 SendKey
    logs = [dict(r) for r in db.query("SELECT module, level, message FROM run_log ORDER BY id")]
    notify_logs = [r["message"] for r in logs if r["module"] == "notify"]
    assert any("Server酱推送成功：CxStudy 刷课全部完成" in m for m in notify_logs)
    assert all("SCT_TEST_SECRET_abc123" not in (r["message"] or "") for r in logs)
    # 测试推送：即使总开关关闭也能发（强制）；无 key 返回 empty_key
    ConfigRepo.set("notify.enabled", "0")
    svc.reset_for_tests()
    res = svc.send_test_sync("SCT_TEST_SECRET_abc123")
    assert res["ok"] is True and "CxStudy 测试推送" == stub.requests[-1]["form"]["title"]
    assert "收到它说明" in stub.requests[-1]["form"]["desp"]
    ConfigRepo.set("notify.serverchan_key", "")
    assert svc.send_test_sync("")["error"] == "empty_key"


# ---------------------------------------------------------------- 配置页控件 + 测试按钮
def test_settings_page_notify_controls_default_and_persistence(tmp_path, monkeypatch):
    _fresh(tmp_path, "notify_ui.db")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    from PySide6.QtWidgets import QApplication, QCheckBox, QLineEdit  # noqa: PLC0415
    from unittest import mock

    app = QApplication.instance() or QApplication([])
    from app.ui.pages.settings_page import SettingsPage  # noqa: PLC0415

    page = SettingsPage()
    try:
        w = page._widgets
        assert isinstance(w["notify.enabled"], QCheckBox) and w["notify.enabled"].isChecked() is False
        key_w = w["notify.serverchan_key"]
        assert isinstance(key_w, QLineEdit) and key_w.echoMode() == QLineEdit.Password and key_w.text() == ""
        assert key_w.placeholderText().startswith("粘贴 Server酱 SendKey")
        assert w["notify.event_run_done"].isChecked() and w["notify.event_run_failed"].isChecked()
        assert w["notify.event_account_alert"].isChecked() and w["notify.event_schedule"].isChecked()
        assert w["notify.event_security"].isChecked() is False
        assert "已关闭（默认）" in page.notify_state_label.text()
        # 打开开关但未填 key
        w["notify.enabled"].setChecked(True)
        assert ConfigRepo.get("notify.enabled") == "1"
        assert "尚未填写 Server酱 SendKey" in page.notify_state_label.text()
        # 填 key 未保存提示 → 保存落库
        key_w.setText("SCT_UI_TEST_KEY_001")
        assert "SendKey 修改后请点「保存配置」" in page.notify_state_label.text()
        w["notify.event_security"].setChecked(True)
        assert ConfigRepo.get("notify.event_security") == "1"
        page.save()
        assert ConfigRepo.get("notify.serverchan_key") == "SCT_UI_TEST_KEY_001"
        assert "已保存 SendKey" in page.notify_state_label.text()
        # 空 key 点测试 → 只提示不发网络
        key_w.setText("")
        with mock.patch("app.ui.pages.settings_page.QMessageBox.information") as info:
            page._send_notify_test()
            assert info.called and "SendKey" in str(info.call_args)
        # 有 key 点测试：走 run_async（mock 掉，不真的联网）
        key_w.setText("SCT_UI_TEST_KEY_001")
        captured = {}
        def fake_run_async(fn, on_done=None, on_error=None, *args, **kwargs):
            captured.update(fn=fn, on_done=on_done, on_error=on_error, kwargs=kwargs)
            return None
        with mock.patch("app.ui.pages.settings_page.run_async", side_effect=fake_run_async):
            page._send_notify_test()
        assert captured["fn"].__self__.__class__.__name__ == "NotificationService"
        assert captured["kwargs"]["send_key"] == "SCT_UI_TEST_KEY_001"
        assert page.btn_notify_test.text() == "发送中…" and not page.btn_notify_test.isEnabled()
        # 回调：成功 / 失败都恢复按钮并更新状态
        with mock.patch("app.ui.pages.settings_page.QMessageBox.information") as info:
            page._after_notify_test({"ok": True})
            assert info.called and "测试推送已发送" in page.notify_state_label.text()
        assert page.btn_notify_test.text() == "发送测试推送" and page.btn_notify_test.isEnabled()
        with mock.patch("app.ui.pages.settings_page.QMessageBox.warning") as warn:
            page._after_notify_test({"ok": False, "error": "bad sendkey"})
            assert warn.called and "bad sendkey" in page.notify_state_label.text()
        # 关闭并重新 load：恢复已保存配置
        page.load()
        assert w["notify.enabled"].isChecked() is True and key_w.text() == "SCT_UI_TEST_KEY_001"
        db.execute("UPDATE config SET value='0' WHERE key='notify.enabled'")
        page.load()
        assert w["notify.enabled"].isChecked() is False and "已关闭（默认）" in page.notify_state_label.text()
    finally:
        page.close()
        db.close_current()


# ---------------------------------------------------------------- 主窗口事件钩子（只验证调用了 notify_event 与文案）
def test_mainwindow_notify_event_hooks(tmp_path, monkeypatch):
    _fresh(tmp_path, "notify_hooks.db")
    import app.ui.main_window as mw  # noqa: PLC0415
    from app.core.repo import AccountRepo, CourseRepo  # noqa: PLC0415

    a1 = AccountRepo.upsert(uid="u-notify", phone="1", extra={"name": "示例同学"})
    AccountRepo.set_remark(a1, "示例同学")
    c1 = CourseRepo.upsert(a1, "c1", "cl1", "示例课程")
    CourseRepo.set_counts(c1, 20, 5, "running")
    captured = []
    monkeypatch.setattr("app.core.notify.notify_event", lambda event, title, desp="": captured.append((event, title, desp)) or {"ok": True})

    class DummyWin:
        def reload_accounts(self):
            pass
        _account_display_name = mw.MainWindow._account_display_name
        _notify_run_done = mw.MainWindow._notify_run_done
        _on_schedule_event = mw.MainWindow._on_schedule_event
        _on_account_change = mw.MainWindow._on_account_change
        _on_error_event = mw.MainWindow._on_error_event

    win = DummyWin()
    # 全部完成事件
    win._notify_run_done()
    ev, title, desp = captured[-1]
    assert ev == "run_done" and title == "CxStudy 刷课全部完成" and "25%" in desp and "5 / 20" in desp
    # 定时刷课事件（同时写入 schedule 模块运行日志）
    win._on_schedule_event("INFO", "定时刷课：已到开始时间（07:00），自动启动 2 个课程任务（窗口至 23:30）")
    ev, title, desp = captured[-1]
    assert ev == "schedule" and "自动启动 2 个课程任务" in desp
    row = db.query_one("SELECT message, module, account_id FROM run_log ORDER BY id DESC LIMIT 1")
    assert row["module"] == "schedule" and row["account_id"] is None and "自动启动 2 个课程任务" in row["message"]
    # 账号异常事件
    win._on_account_change({"account_id": a1, "state": "need_login", "note": "Cookie 已失效"})
    ev, title, desp = captured[-1]
    assert ev == "account_alert" and "示例同学" in title and "需要重新登录" in desp and "Cookie 已失效" in desp
    # 非异常状态不推
    n = len(captured)
    win._on_account_change({"account_id": a1, "state": "online"})
    assert len(captured) == n
    # 运行异常事件
    win._on_error_event({"account_id": a1, "error": "boom", "unit": f"{a1}:{c1}"})
    ev, title, desp = captured[-1]
    assert ev == "run_failed" and "运行异常" in title and "示例同学" in desp and "boom" in desp
    db.close_current()


def test_run_done_push_includes_account_and_course_details(tmp_path, monkeypatch):
    """任务完成推送必须带账号姓名/学号、账号进度、每门科目的进度/本次处理量/耗时/失败原因。"""
    _fresh(tmp_path, "notify_rich.db")
    import app.ui.main_window as mw  # noqa: PLC0415
    from app.core.repo import AccountRepo, CourseRepo  # noqa: PLC0415

    a1 = AccountRepo.upsert(uid="u-rich", phone="1", extra={"name": "示例同学", "uname": "2025000001"})
    AccountRepo.set_remark(a1, "示例同学")
    c1 = CourseRepo.upsert(a1, "c1", "cl1", "示例课程")
    CourseRepo.set_counts(c1, 20, 18, "running")
    c2 = CourseRepo.upsert(a1, "c2", "cl2", "失败课程")
    CourseRepo.set_counts(c2, 10, 3, "running")
    captured = []
    monkeypatch.setattr("app.core.notify.notify_event", lambda event, title, desp="": captured.append((event, title, desp)) or {"ok": True})

    class DummyWin:
        _account_display_name = mw.MainWindow._account_display_name
        _fmt_elapsed = staticmethod(mw.MainWindow._fmt_elapsed)
        _notify_run_done = mw.MainWindow._notify_run_done

    units = [
        {"account_id": a1, "account_label": "示例同学", "course_ref": c1, "course_name": "示例课程",
         "state": "finished", "stat": {"total": 20, "done": 18, "skipped": 2, "failed": 0}, "elapsed": 125.0, "error": ""},
        {"account_id": a1, "account_label": "示例同学", "course_ref": c2, "course_name": "失败课程",
         "state": "failed", "stat": {"total": 10, "done": 3, "skipped": 0, "failed": 1}, "elapsed": 65.0, "error": "视频被拒"},
    ]
    DummyWin()._notify_run_done(units)
    ev, title, desp = captured[-1]
    assert ev == "run_done" and title == "CxStudy 刷课全部完成"
    assert "总学习进度：70%" in desp and "21 / 30 任务点 · 2 门课程" in desp
    assert "本次运行：1 个账号 · 2 门科目" in desp and "完成 1 / 失败 1" in desp
    assert "### 账号：示例同学（学号 2025000001）" in desp
    assert "账号进度：70%（21 / 30 任务点 · 2 门课程）" in desp
    assert "✅ **示例课程** — 已完成" in desp
    assert "课程进度 18 / 20 任务点（90%，进行中）" in desp
    assert "本次处理 18 / 20 任务点，跳过 2" in desp
    assert "耗时 2:05" in desp
    assert "❌ **失败课程** — 失败" in desp and "失败 1" in desp and "耗时 1:05" in desp and "原因：视频被拒" in desp
    db.close_current()
