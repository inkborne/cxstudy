# -*- coding: utf-8 -*-
"""浏览器层修复回归（页面服务）：线程归属 / 滚动重注入 / 取消语义 / Cookie 补种标记。"""

from __future__ import annotations

import os
import queue
import threading
import types

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.browser import page_runner  # noqa: E402
from app.browser.page_runner import PageRunnerService, _PageJob  # noqa: E402


class FakeTimer:
    def __init__(self, active: bool = False):
        self.active = active
        self.started = 0

    def isActive(self) -> bool:
        return self.active

    def start(self, *_args) -> None:
        self.started += 1
        self.active = True


class FakeInvoke:
    def __init__(self):
        self.emitted = 0

    def emit(self, *_args) -> None:
        self.emitted += 1


class FakeJob:
    def __init__(self):
        self.cancelled = 0

    def cancel(self) -> None:
        self.cancelled += 1


class FakeTip:
    def __init__(self):
        self.text = ""

    def setText(self, text) -> None:
        self.text = text


# ---------------------------------------------------- 第 3 条：单例必须活在 GUI 主线程
def test_instance_moves_to_gui_thread():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    old = PageRunnerService._instance
    PageRunnerService._instance = None
    try:
        box: dict = {}

        def worker() -> None:
            box["inst"] = PageRunnerService.instance()   # 模拟工作线程首次创建

        t = threading.Thread(target=worker)
        t.start()
        t.join(10)
        inst = box.get("inst")
        assert inst is not None
        # 创建后被挪回 GUI 主线程：QTimer/信号才会有事件循环派发
        assert inst.thread() is app.thread()
    finally:
        PageRunnerService._instance = old


# ---------------------------------------------------- 第 4a 条：空轮询重注入只在 inject_js=1
def _fake_page_job(monkeypatch, inject_js: str):
    from app.core.repo import ConfigRepo

    monkeypatch.setattr(
        ConfigRepo, "get",
        staticmethod(lambda key, default="":
                     inject_js if key == "browser.inject_js" else default),
    )
    calls: list[str] = []
    fake = types.SimpleNamespace(
        _closed=False, _injected=True, _empty_polls=0,
        request={"account_id": 1},
        _inject=lambda: calls.append("inject"),
    )
    return fake, calls


def test_empty_poll_reinject_only_in_inject_js_mode(monkeypatch):
    fake, calls = _fake_page_job(monkeypatch, "0")
    for _ in range(3):
        _PageJob._on_state(fake, "")
    assert calls == []           # inject_js=0：没有脚本可丢，绝不重注入
    assert fake._injected is True

    fake, calls = _fake_page_job(monkeypatch, "1")
    for _ in range(3):
        _PageJob._on_state(fake, "")
    assert calls == ["inject"]   # inject_js=1：实验模式才重注入


# ---------------------------------------------------- 第 4b 条：滚动进行中不清零进度
def test_start_scroll_keeps_progress_when_timer_running():
    fake = types.SimpleNamespace(
        _scroll_timer=FakeTimer(active=True), _scroll_i=7, _scroll_rounds=24)
    _PageJob._start_scroll(fake)
    assert fake._scroll_i == 7            # 清零会让 24 轮永远滚不完
    assert fake._scroll_timer.started == 0


# ---------------------------------------------------- 第 5a 条：cancel 一并移除排队原请求
def test_cancel_removes_queued_request_before_run():
    fake = types.SimpleNamespace(
        _requests=queue.Queue(), _jobs={}, _invoke=FakeInvoke())
    done = threading.Event()
    fake._requests.put({"cancel": "r1"})                    # 先到 cancel
    fake._requests.put({"request_id": "r1", "event": done,  # 原请求还在排队
                        "box": {}})
    PageRunnerService._handle(fake, None)
    assert done.is_set()                  # 等待方被唤醒直接返回 False
    assert fake._requests.empty()         # 原请求已被移除，不会开跑成 600s 孤儿
    assert fake._jobs == {}


def test_cancel_cancels_active_job():
    job = FakeJob()
    fake = types.SimpleNamespace(
        _requests=queue.Queue(), _jobs={"r1": job}, _invoke=FakeInvoke())
    fake._requests.put({"cancel": "r1"})
    PageRunnerService._handle(fake, None)
    assert job.cancelled == 1
    assert "r1" not in fake._jobs


# ---------------------------------------------------- 第 5b 条：shutdown 的 drain 转发 cancel
def test_shutdown_drain_forwards_cancel_to_jobs():
    job = FakeJob()
    fake = types.SimpleNamespace(
        _requests=queue.Queue(), _jobs={"r1": job}, _invoke=FakeInvoke())
    fake._requests.put({"cancel": "r1"})
    done = threading.Event()
    fake._requests.put({"request_id": "r2", "event": done, "box": {}})
    PageRunnerService.shutdown(fake)
    assert job.cancelled == 1             # cancel 条目不再被 get_nowait 丢掉
    assert done.is_set()
    assert fake._jobs == {}


# ---------------------------------------------------- 第 7 条：invalidate_seeds 清补种标记
class FakeProfile:
    def __init__(self):
        self._cx_seeded = True


def test_invalidate_seeds_clears_markers():
    p1, p2 = FakeProfile(), FakeProfile()
    fake = types.SimpleNamespace(
        profiles=types.SimpleNamespace(_profiles={"u1": p1, "u2": p2}))
    PageRunnerService.invalidate_seeds(fake)          # 不传 uid：清空全部
    assert p1._cx_seeded is False and p2._cx_seeded is False

    p1._cx_seeded = p2._cx_seeded = True
    PageRunnerService.invalidate_seeds(fake, "u1")    # 按 uid 只清对应 Profile
    assert p1._cx_seeded is False and p2._cx_seeded is True


# ---------------------------------------------------- 第 10 条：focusProxy 在 try 内
def test_click_play_focusproxy_failure_stays_in_try():
    class BoomView:
        def focusProxy(self):
            raise RuntimeError("wrapped C/C++ object deleted")

    fake = types.SimpleNamespace(
        view=BoomView(), request={"account_id": 1}, _click_tries=0)
    _PageJob._click_play(fake, {"x": 10, "y": 20})    # 不得把 Qt 槽异常炸出去
    assert fake._click_tries == 1
