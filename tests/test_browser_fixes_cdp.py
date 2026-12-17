# -*- coding: utf-8 -*-
"""浏览器层修复回归（CDP）：端口分配 / attach 归属校验 / 限时关闭 / close_for。"""

from __future__ import annotations

import json
import threading
import time

import pytest

from app.browser import cdp_runner
from app.browser.cdp_runner import (
    CdpPlaybackRunner,
    _is_cdp_error,
    close_for,
    pick_free_port,
    release_port,
    runner_for,
)


class Session:
    uid = "900"
    account_id = 9


# ---------------------------------------------------------------- 端口分配（第 1 条）
def test_pick_free_port_importable_and_registered():
    """`from app.browser.cdp_runner import pick_free_port` 必须可用（quiz.py 依赖）。"""
    port = pick_free_port()
    assert isinstance(port, int) and 0 < port < 65536
    with cdp_runner._USED_PORTS_LOCK:
        assert port in cdp_runner._USED_PORTS
    release_port(port)
    with cdp_runner._USED_PORTS_LOCK:
        assert port not in cdp_runner._USED_PORTS


def test_pick_free_port_unique_under_concurrency():
    got: list[int] = []

    def worker() -> None:
        got.append(pick_free_port())

    threads = [threading.Thread(target=worker) for _ in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert len(got) == 16
    assert len(set(got)) == 16      # 并发分配不重复
    for p in got:
        release_port(p)


def test_runner_uses_pick_free_port_and_keeps_explicit_port():
    r1 = CdpPlaybackRunner(Session())
    r2 = CdpPlaybackRunner(Session())
    try:
        assert r1.port > 0 and r2.port > 0
        assert r1.port != r2.port   # 不再走 random.randint 撞端口
        r3 = CdpPlaybackRunner(Session(), port=9591)
        assert r3.port == 9591      # 保留可传入 port 参数的能力
        r3.close()
    finally:
        r1.close()
        r2.close()


# ---------------------------------------------------------------- attach 归属校验（第 2a 条）
class _Resp:
    def __init__(self, payload: dict):
        self._data = json.dumps(payload).encode()

    def read(self) -> bytes:
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def _fake_urlopen(payload: dict):
    def _open(url, timeout=None):
        assert "/json/version" in str(url)
        return _Resp(payload)
    return _open


class _FakeCdp:
    def __init__(self, port: int):
        self.port = port
        self.closed = False

    def close(self) -> None:
        self.closed = True


def _fake_edge(alive: bool):
    return type("Edge", (), {"poll": lambda self: None if alive else 0})()


def test_verify_attach_rejects_dead_process():
    runner = CdpPlaybackRunner(Session())
    try:
        cdp = _FakeCdp(runner.port)
        runner._edge = _fake_edge(alive=False)   # 启动进程已退出（撞残留实例）
        with pytest.raises(RuntimeError, match="浏览器进程已退出"):
            runner._verify_attach(cdp)
        assert cdp.closed
    finally:
        runner.close()


def test_verify_attach_rejects_foreign_browser(monkeypatch):
    monkeypatch.setattr("app.browser.cdp_runner._loopback_open",
                        _fake_urlopen({"Browser": "Firefox/128.0"}))
    runner = CdpPlaybackRunner(Session())
    try:
        cdp = _FakeCdp(runner.port)
        runner._edge = _fake_edge(alive=True)
        with pytest.raises(RuntimeError, match="不是浏览器进程"):
            runner._verify_attach(cdp)
        assert cdp.closed
    finally:
        runner.close()


def test_verify_attach_accepts_headless_chromium(monkeypatch):
    monkeypatch.setattr("app.browser.cdp_runner._loopback_open",
                        _fake_urlopen({"Browser": "HeadlessChrome/120.0.0.0"}))
    runner = CdpPlaybackRunner(Session())
    try:
        cdp = _FakeCdp(runner.port)
        runner._edge = _fake_edge(alive=True)
        runner._verify_attach(cdp)              # 不抛出即通过
        assert not cdp.closed
    finally:
        runner.close()


# ---------------------------------------------------------------- CDP 异常分类（第 2c 条）
def test_is_cdp_error_classification():
    assert _is_cdp_error(RuntimeError("CDP Runtime.evaluate 读取失败：ws closed"))
    assert _is_cdp_error(RuntimeError("evaluate 失败：CDP Runtime.evaluate 超时（12s）"))
    assert not _is_cdp_error(RuntimeError("evaluate 失败：页面上下文未就绪"))
    assert not _is_cdp_error(ValueError("CDP"))


# ---------------------------------------------------------------- 限时等锁（第 6 条）
def test_shutdown_is_bounded_when_play_lock_held():
    runner = CdpPlaybackRunner(Session())
    holding = threading.Event()
    release = threading.Event()

    def play_loop() -> None:      # 模拟 run_task 全程持锁
        with runner._lock:
            holding.set()
            release.wait(10)

    t = threading.Thread(target=play_loop, daemon=True)
    t.start()
    assert holding.wait(5)
    try:
        start = time.monotonic()
        runner.shutdown()
        elapsed = time.monotonic() - start
        assert elapsed < 8            # 限时等锁（5s），绝不无限阻塞关窗
        assert runner._stopping is True
        with cdp_runner._USED_PORTS_LOCK:
            assert runner.port not in cdp_runner._USED_PORTS
    finally:
        release.set()
        t.join(5)
    # 停止标志置位后 ensure() 不再重建浏览器
    with pytest.raises(RuntimeError, match="不再重建"):
        runner.ensure()


# ---------------------------------------------------------------- 会话作废（第 7 条）
def test_close_for_closes_and_evicts_cached_runner():
    class StubRunner:
        uid = "777"

        def __init__(self):
            self.closed = False

        def shutdown(self) -> None:
            self.closed = True

    stub = StubRunner()
    with cdp_runner._runners_lock:
        cdp_runner._runners["777"] = stub
    try:
        close_for("777")
        assert stub.closed
        with cdp_runner._runners_lock:
            assert "777" not in cdp_runner._runners
    finally:
        with cdp_runner._runners_lock:
            cdp_runner._runners.pop("777", None)


def test_runner_for_cached_until_close_for():
    s = Session()
    r1 = runner_for(s)
    r2 = runner_for(s)
    assert r1 is r2
    close_for(s.uid)                 # 重新登录后按 uid 作废
    with cdp_runner._runners_lock:
        assert s.uid not in cdp_runner._runners
