# -*- coding: utf-8 -*-
"""浏览器清理线程必须真的是非 daemon（否则退出留僵尸进程）。"""

from __future__ import annotations

import inspect


def test_shutdown_thread_is_explicitly_non_daemon():
    """Thread 默认继承创建者的 daemon 属性。

    shutdown() 常由工作线程（daemon）调用，若不显式设 `t.daemon = False`，
    清理线程也是 daemon → 解释器退出时被掐死 → taskkill 没跑完 →
    留下 chrome-headless-shell 僵尸进程（更新日志声称修好的 P1 缺陷）。
    """
    from app.browser import cdp_runner

    src = inspect.getsource(cdp_runner.CdpPlaybackRunner.shutdown)
    assert "Thread(" in src
    assert "daemon = False" in src or "daemon=False" in src


def test_close_all_joins_with_timeout():
    """退出路径必须限时 join 清理线程，taskkill 跑完再退。"""
    from app.browser import cdp_runner

    src = inspect.getsource(cdp_runner.close_all)
    assert "join(" in src
    assert "timeout" in src
