# -*- coding: utf-8 -*-
"""入口层修复回归：excepthook 线程防护 / threading.excepthook / 预热单例。"""

from __future__ import annotations

import os
import sys
import threading
import types
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _fake_box():
    box = types.SimpleNamespace(calls=[])

    def critical(*args, **kwargs):
        box.calls.append((args, kwargs))

    return types.SimpleNamespace(critical=critical, calls=box.calls)


# ---------------------------------------------------- 第 8 条：excepthook 只在 GUI 线程弹窗
def test_excepthook_dialog_only_on_gui_thread(monkeypatch):
    import main as main_mod

    _qapp()
    fake = _fake_box()
    monkeypatch.setattr(main_mod, "QMessageBox", fake)
    old_hook, old_thread_hook = sys.excepthook, threading.excepthook
    try:
        main_mod._install_excepthook()
        assert threading.excepthook is not old_thread_hook   # 工作线程异常也有人记

        sys.excepthook(ValueError, ValueError("boom"), None)  # GUI 线程：弹窗
        assert len(fake.calls) == 1

        def worker() -> None:
            sys.excepthook(RuntimeError, RuntimeError("worker boom"), None)

        t = threading.Thread(target=worker)
        t.start()
        t.join(5)
        assert len(fake.calls) == 1        # 其他线程只 print+emit_log，不弹窗
    finally:
        sys.excepthook = old_hook
        threading.excepthook = old_thread_hook


def test_threading_excepthook_logs_without_dialog(monkeypatch):
    import main as main_mod

    _qapp()
    fake = _fake_box()
    monkeypatch.setattr(main_mod, "QMessageBox", fake)
    old_hook, old_thread_hook = sys.excepthook, threading.excepthook
    try:
        main_mod._install_excepthook()
        threading.excepthook(types.SimpleNamespace(
            exc_type=RuntimeError,
            exc_value=RuntimeError("thread boom"),
            exc_traceback=None,
        ))
        assert fake.calls == []            # 线程钩子只记日志
    finally:
        sys.excepthook = old_hook
        threading.excepthook = old_thread_hook


# ---------------------------------------------------- 第 3 条：PageRunnerService 预热
def test_main_prewarms_page_runner_service():
    import main as main_mod

    src = Path(main_mod.__file__).read_text(encoding="utf-8")
    # 必须在 window = MainWindow() 之后显式预热，避免工作线程首次创建单例
    assert "PageRunnerService.instance(window.profiles())" in src
    assert src.index("window = MainWindow()") < src.index(
        "PageRunnerService.instance(window.profiles())")
