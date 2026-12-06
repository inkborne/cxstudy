# -*- coding: utf-8 -*-
"""浏览器层修复回归（杂项）：bridge 应答缓存 / Profile 回收 / 大学搜题酱校验 /
mixed 实时配置 / 登录窗旧 Cookie / 完成判定 className。"""

from __future__ import annotations

import json
import types
from pathlib import Path

import pytest

JS_PATH = Path(__file__).resolve().parents[1] / "app" / "browser" / "js" / "ocs_bridge.js"


# ---------------------------------------------------- 第 11 条：bridge.answer 诚实返回缓存
def test_bridge_answer_returns_cached_and_clears():
    from app.browser.bridge import BridgeObject

    b = BridgeObject()
    assert json.loads(b.answer()) == {"answer": "", "source": ""}   # 无缓存恒为空
    b.set_answer("B", "bank")
    assert json.loads(b.answer()) == {"answer": "B", "source": "bank"}
    assert json.loads(b.answer()) == {"answer": "", "source": ""}   # 取走即清


def test_bridge_question_cached_for_future_pipeline():
    from app.browser.bridge import BridgeObject

    b = BridgeObject()
    seen = []
    b.question.connect(lambda data: seen.append(data))
    b.onQuestion(json.dumps({"stem": "题干"}))
    assert seen == [{"stem": "题干"}]
    assert b._last_question == {"stem": "题干"}


# ---------------------------------------------------- 第 12 条：Profile drop/一次性回收
class FakeProfile:
    def __init__(self, *_args, **_kwargs):
        self.deleted = False

    def deleteLater(self) -> None:
        self.deleted = True


def test_drop_clears_interceptor_too():
    from app.browser import profile as profile_mod

    mgr = profile_mod.ProfileManager()
    fake = FakeProfile()
    mgr._profiles["u1"] = fake
    mgr._interceptors["u1"] = object()      # 保活用的拦截器引用
    mgr.drop("u1")
    assert "u1" not in mgr._profiles
    assert "u1" not in mgr._interceptors    # 不清会随字典保活泄漏
    assert fake.deleted


def test_ephemeral_profile_recorded_and_recycled(monkeypatch):
    from app.browser import profile as profile_mod

    monkeypatch.setattr(profile_mod, "QWebEngineProfile", FakeProfile)
    mgr = profile_mod.ProfileManager()
    p = mgr.ephemeral_profile()
    assert p in profile_mod._EPHEMERAL_PROFILES   # 登记保活，防内存泄漏
    profile_mod.drain_ephemeral_profiles()
    assert p.deleted
    assert profile_mod._EPHEMERAL_PROFILES == []

    p2 = mgr.ephemeral_profile()
    mgr.clear_all()                                # close_all/clear_all 统一回收
    assert p2.deleted


# ---------------------------------------------------- 第 13 条：result 类型防御
def test_daxue_verified_handles_non_dict_result():
    from app.browser.daxue_login_dialog import DaxueLoginDialog

    class Fake:
        _closed = False
        _serial = 3
        _polling = True

        def __init__(self):
            self.failures = []

        def _show_failure(self, msg) -> None:
            self.failures.append(msg)

    for bad in (None, "oops", 42):
        fake = Fake()
        DaxueLoginDialog._on_verified(fake, 3, {"DXUSS": "x"}, bad)
        assert fake.failures and "登录态校验失败" in fake.failures[0]


# ---------------------------------------------------- 第 14 条：mixed 每任务实时读配置
def test_mixed_reads_use_builtin_per_task(monkeypatch):
    from app.browser import mixed

    reads: list[int] = []
    monkeypatch.setattr(mixed, "_use_builtin",
                        lambda: reads.append(1) or False)
    calls: list[str] = []

    def fake_factory(session, gate=None):
        return lambda course, task: calls.append(task.get("task_type")) or True

    monkeypatch.setattr("app.browser.cdp_runner.cdp_executor_factory", fake_factory)
    executor = mixed.mixed_executor_factory(
        types.SimpleNamespace(account_id=1, uid="1"))
    task = {"task_type": "video", "status": "pending"}
    assert executor({"id": 1}, task) is True
    assert executor({"id": 1}, dict(task)) is True
    assert len(reads) == 2        # 每个任务各读一次，不再工厂创建时快照
    assert calls == ["video", "video"]


def test_mixed_video_gap_sleep_uses_gate(monkeypatch):
    from app.browser import mixed
    from app.core.repo import ConfigRepo
    from app.engines import media_report

    monkeypatch.setattr(
        ConfigRepo, "get",
        staticmethod(lambda key, default="": {
            "study.speed_mode": "1",
            "browser.use_builtin": "0",
        }.get(key, default)),
    )

    class Reporter:
        def __init__(self, session):
            pass

        def report_task(self, course, task, on_progress=None, force_refresh=False):
            return True

    monkeypatch.setattr(media_report, "MediaReporter", Reporter)
    monkeypatch.setattr(media_report, "VIDEO_GAP", (0.01, 0.02))

    class Gate:
        def __init__(self):
            self.slept = []

        stopped = False

        def sleep(self, seconds):
            self.slept.append(seconds)
            return True

    gate = Gate()
    executor = mixed.mixed_executor_factory(
        types.SimpleNamespace(account_id=1, uid="1"), gate=gate)
    task = {"task_type": "video", "status": "pending"}
    assert executor({"id": 1}, task) is True
    assert gate.slept, "任务间隔必须走 gate.sleep（可中断），而不是 time.sleep"


# ---------------------------------------------------- 第 15 条：登录窗旧 Cookie 不串号
def test_delta_cookies_only_new_or_changed():
    from app.browser.login_dialog import LoginDialog

    fake = types.SimpleNamespace(
        _cookies={"_uid": "1", "vc3": "new", "keep": "k"},
        _baseline={"_uid": "9", "vc3": "old", "keep": "k"},
    )
    assert LoginDialog._delta_cookies(fake) == {"_uid": "1", "vc3": "new"}


def _fake_dialog(**attrs):
    from app.browser.login_dialog import LoginDialog

    finished: list[str] = []
    fake = types.SimpleNamespace(
        _captured=False, _pending_extract=True,
        _cookies={}, _baseline={}, _page_state={},
        _IDENTITY_KEYS=LoginDialog._IDENTITY_KEYS,
        tip=types.SimpleNamespace(text=""),
        btn_done=types.SimpleNamespace(setEnabled=lambda v: None),
        profile=types.SimpleNamespace(
            cookieStore=lambda: types.SimpleNamespace(loadAllCookies=lambda: None)),
        _finish_login=lambda uid: finished.append(uid),
        _delta_cookies=lambda: LoginDialog._delta_cookies(fake),
    )
    fake.tip.setText = lambda t: setattr(fake.tip, "text", t)
    for k, v in attrs.items():
        setattr(fake, k, v)
    return fake, finished


def test_poll_cookies_rejects_stale_old_account_cookies():
    from app.browser.login_dialog import LoginDialog

    # 旧账号历史 Cookie：与基线一致、无本次会话新增/变更 → 不算登录
    fake, finished = _fake_dialog(
        _cookies={"_uid": "9", "uf": "old"},
        _baseline={"_uid": "9", "uf": "old"},
        _page_state={"cookies": {"_uid": "9"}, "globals": {"_uid": "9"}, "storage": {}},
    )
    LoginDialog._poll_cookies(fake, 25)     # 直接走完重试
    assert finished == []                   # 绝不回落旧 Cookie 误判登录成功
    assert "未检测到登录态" in fake.tip.text


def test_poll_cookies_trusts_new_session_cookies():
    from app.browser.login_dialog import LoginDialog

    fake, finished = _fake_dialog(
        _cookies={"_uid": "100000001", "vc3": "fresh"},
        _baseline={"_uid": "9", "vc3": "old"},
    )
    LoginDialog._poll_cookies(fake, 0)
    assert finished == ["100000001"]


def test_poll_cookies_same_account_relogin_falls_back_to_page_state():
    from app.browser.login_dialog import LoginDialog

    # 同账号重新登录：_uid 值没变（不在 diff 里），但有新 Cookie → 页面状态兜底
    fake, finished = _fake_dialog(
        _cookies={"_uid": "9", "vc3": "brand-new"},
        _baseline={"_uid": "9", "vc3": "old"},
        _page_state={"cookies": {}, "globals": {"_uid": "9"}, "storage": {}},
    )
    LoginDialog._poll_cookies(fake, 0)
    assert finished == ["9"]


def test_payload_cookies_drops_stale_identity_residue():
    from app.browser.login_dialog import LoginDialog

    fake = types.SimpleNamespace(
        _baseline={"_uid": "9", "uf": "old-uf", "lang": "zh"},
        _cookies={"_uid": "9", "uf": "old-uf", "lang": "zh", "vc3": "fresh"},
        _page_state={"cookies": {}},
        _IDENTITY_KEYS=LoginDialog._IDENTITY_KEYS,
        _delta_cookies=lambda: LoginDialog._delta_cookies(fake),
    )
    out = LoginDialog._payload_cookies(fake)
    assert out == {"lang": "zh", "vc3": "fresh"}
    assert "uf" not in out                  # 旧账号身份残留不混进 payload


# ---------------------------------------------------- 第 16 条：完成判定只看 className
def test_task_finished_matches_only_classname():
    src = JS_PATH.read_text(encoding="utf-8")
    assert "String(node.innerHTML)" not in src      # 不扫文本，防「已完成」误判
    assert "String(node.className)" in src
    assert "yiwanc" in src                          # 已知完成图标 class 在匹配范围
