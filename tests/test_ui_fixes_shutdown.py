# -*- coding: utf-8 -*-
"""UI 修复回归：关窗清理（workers.shutdown + closeEvent 清理段）与回调容错。"""

from __future__ import annotations

import os
import sys
import types

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402


def _qapp():
    app = QApplication.instance() or QApplication([])
    del app


def test_workers_shutdown_exists_and_is_callable():
    """回归 d：workers.shutdown 必须存在且可调用（closeEvent 退出前先调）。"""
    from app.ui import workers  # noqa: PLC0415

    assert callable(getattr(workers, "shutdown", None))
    workers.shutdown()   # 空池直接收尾，不抛异常即可


def test_workers_shutdown_waits_for_inflight_jobs():
    """shutdown 后在途 Job 不允许中途被 GC（Signals 先消失会炸 run()）。"""
    import threading
    import time

    from app.ui import workers  # noqa: PLC0415

    started = threading.Event()

    def slow():
        started.set()
        time.sleep(0.2)
        return 1

    job = workers.run_async(slow)
    started.wait(2.0)
    workers.shutdown()   # 断回调 + waitForDone，收尾全程不抛

    assert job.cancelled
    assert workers._live_jobs == set()


def test_run_async_swallows_destroyed_object_errors(monkeypatch):
    """窗口销毁后回调触达已销毁控件（RuntimeError）不应把进程炸掉。"""
    _qapp()
    from app.ui import workers  # noqa: PLC0415

    class FakePool:
        def start(self, job):
            job.run()   # 主线程同步执行，信号直接派发

        def waitForDone(self, _ms=0):
            return True

    monkeypatch.setattr(workers, "_pool", FakePool())
    done_calls: list = []
    error_calls: list = []

    def boom_done(_result):
        done_calls.append(1)
        raise RuntimeError("Internal C++ object already deleted")

    def boom_error(_msg):
        error_calls.append(1)
        raise RuntimeError("Internal C++ object already deleted")

    workers.run_async(lambda: 42, on_done=boom_done, on_error=boom_error)
    workers.run_async(lambda: 1 / 0, on_done=boom_done, on_error=boom_error)

    assert done_calls == [1]     # 回调执行了，RuntimeError 被吞掉
    assert error_calls == [1]


def test_close_cleanup_stops_workers_and_services(tmp_path, monkeypatch):
    """closeEvent 的清理段可直接调用：先断 workers，再关引擎，最后 bus.clear。"""
    _qapp()
    from app.ui import main_window as module  # noqa: PLC0415
    from app.ui import workers  # noqa: PLC0415

    calls: list = []
    monkeypatch.setattr(workers, "shutdown",
                        lambda wait_ms=3000: calls.append("workers.shutdown"))

    class FakeScheduler:
        def shutdown(self):
            calls.append("scheduler.shutdown")

    class FakeAccountManager:
        def close_all(self):
            calls.append("account_manager.close_all")

    monkeypatch.setattr(module, "account_manager", FakeAccountManager())

    class FakePageService:
        @classmethod
        def instance(cls, _profiles):
            calls.append("page_runner.instance")
            return cls()

        def shutdown(self):
            calls.append("page_runner.shutdown")

    fake_page_runner = types.ModuleType("app.browser.page_runner")
    fake_page_runner.PageRunnerService = FakePageService
    fake_cdp = types.ModuleType("app.browser.cdp_runner")
    fake_cdp.close_all = lambda: calls.append("cdp.close_all")
    monkeypatch.setitem(sys.modules, "app.browser.page_runner", fake_page_runner)
    monkeypatch.setitem(sys.modules, "app.browser.cdp_runner", fake_cdp)

    class FakeTimer:
        def __init__(self):
            self.stopped = False

        def stop(self):
            self.stopped = True

    class FakeWindow:
        def __init__(self):
            self.scheduler = FakeScheduler()
            self.tray_watchdog = FakeTimer()
            self.keep_timer = FakeTimer()

        def profiles(self):
            return None

    window = FakeWindow()
    module.MainWindow._shutdown_services(window)   # 不建真窗口，直调清理段

    assert calls[0] == "workers.shutdown"          # 一次性任务回调先断开
    assert "scheduler.shutdown" in calls
    assert "account_manager.close_all" in calls
    assert "page_runner.shutdown" in calls
    assert "cdp.close_all" in calls
    assert window.tray_watchdog.stopped and window.keep_timer.stopped
    db_mod = __import__("app.core.bus", fromlist=["bus"]).bus
    assert db_mod._subs == {}                      # bus.clear() 已解绑全部订阅
