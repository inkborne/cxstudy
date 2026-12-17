# -*- coding: utf-8 -*-
"""CDP 回环地址兼容：Chromium 在某些机器上只绑 [::1]（IPv4 绑定失败时回退），
旧代码写死 127.0.0.1 → 浏览器活着却永远「没有可用的 CDP 页面目标」。"""

from __future__ import annotations

import json
import socket

import pytest

from app.browser import cdp_runner


class _Resp:
    def __init__(self, payload: str):
        self._data = payload.encode("utf-8")

    def read(self) -> bytes:
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_attach_falls_back_to_ipv6_loopback(monkeypatch):
    """127.0.0.1 拒绝时，必须能连上 [::1] 的 /json 并拿到页面目标。"""
    calls: list[str] = []
    pages = json.dumps([
        {"type": "page", "url": "about:blank",
         "webSocketDebuggerUrl": "ws://[::1]:9333/devtools/page/ABC"},
    ])

    def fake_urlopen(url, timeout=5):
        calls.append(url)
        if url.startswith("http://127.0.0.1:"):
            raise OSError("connection refused")
        if url.startswith("http://[::1]:"):
            return _Resp(pages)
        raise OSError("no route")

    fake_ws = type("FakeWS", (), {"__init__": lambda self, url, timeout=20.0: None})
    monkeypatch.setattr(cdp_runner.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(cdp_runner, "_WS", fake_ws)

    cdp = cdp_runner.CDP(9333)
    cdp.attach(timeout=5)
    assert cdp.host == "[::1]"
    assert cdp.ws is not None
    assert any("[::1]" in c for c in calls), calls
    assert cdp.last_diag  # 失败过的地址留有探测记录


def test_attach_uses_ipv4_when_it_works(monkeypatch):
    """老机器照旧走 127.0.0.1，不改变正常路径。"""
    pages = json.dumps([
        {"type": "page", "url": "https://mooc1.chaoxing.com/",
         "webSocketDebuggerUrl": "ws://127.0.0.1:9334/devtools/page/X"},
    ])
    seen: list[str] = []

    def fake_urlopen(url, timeout=5):
        seen.append(url)
        return _Resp(pages)

    monkeypatch.setattr(cdp_runner.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(cdp_runner, "_WS",
                        type("FakeWS", (), {"__init__": lambda self, url, timeout=20.0: None}))
    cdp = cdp_runner.CDP(9334)
    cdp.attach(timeout=3)
    assert cdp.host == "127.0.0.1"
    assert seen and seen[0] == "http://127.0.0.1:9334/json"


def test_launch_candidates_put_bundled_first(monkeypatch):
    """随包 Chromium 永远排第一，系统浏览器只做兜底。"""
    from app.browser import cdp_runner as cr

    monkeypatch.setattr(cr, "system_browser_candidates", lambda: ["C:/x/msedge.exe"])
    cands = cr.browser_launch_candidates()
    assert cands[0] == cr.bundled_browser_path()
    assert cands[-1] == "C:/x/msedge.exe"


def test_bundled_missing_but_system_browser_exists(monkeypatch):
    """随包运行时缺失时，启动候选仍能退到系统 Edge；两者都没有才报错。"""
    from app.browser import cdp_runner as cr

    monkeypatch.setattr(cr, "EDGE_CANDIDATES", [])
    monkeypatch.setattr(cr, "system_browser_candidates", lambda: ["C:/x/msedge.exe"])
    assert cr.browser_launch_candidates() == ["C:/x/msedge.exe"]
    monkeypatch.setattr(cr, "system_browser_candidates", lambda: [])
    with pytest.raises(RuntimeError):
        cr.browser_launch_candidates()


def test_attach_reports_all_hosts_when_nothing_listens(monkeypatch):
    def fake_urlopen(url, timeout=5):
        raise OSError("refused")

    monkeypatch.setattr(cdp_runner.urllib.request, "urlopen", fake_urlopen)
    cdp = cdp_runner.CDP(9335)
    with pytest.raises(RuntimeError, match="没有可用的 CDP 页面目标"):
        cdp.attach(timeout=1.2)
    assert "127.0.0.1" in cdp.last_diag and "[::1]" in cdp.last_diag


def test_ws_parses_ipv6_loopback_url(monkeypatch):
    """ws://[::1]:port/devtools/page/X 不能把 host 解析成 "["。"""
    recorded: dict = {}

    class FakeSock:
        def __init__(self):
            self._handshake = b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n\r\n"

        def sendall(self, data):
            recorded["sent"] = data

        def recv(self, n):
            out, self._handshake = self._handshake, b""
            return out

        def settimeout(self, t):
            pass

        def close(self):
            pass

    def fake_create_connection(addr, timeout=20.0):
        recorded["addr"] = addr
        return FakeSock()

    monkeypatch.setattr(cdp_runner.socket, "create_connection", fake_create_connection)
    ws = cdp_runner._WS("ws://[::1]:9400/devtools/page/ABC")
    assert recorded["addr"][0] == "::1"
    assert recorded["addr"][1] == 9400
    assert b"Host: [::1]:9400" in recorded["sent"]
    ws.close()


def test_ws_still_parses_ipv4_url(monkeypatch):
    recorded: dict = {}

    class FakeSock:
        def __init__(self):
            self._handshake = b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n\r\n"

        def sendall(self, data):
            recorded["sent"] = data

        def recv(self, n):
            out, self._handshake = self._handshake, b""
            return out

        def settimeout(self, t):
            pass

        def close(self):
            pass

    monkeypatch.setattr(cdp_runner.socket, "create_connection",
                        lambda addr, timeout=20.0: (recorded.setdefault("addr", addr), FakeSock())[1])
    cdp_runner._WS("ws://127.0.0.1:9401/devtools/page/ABC").close()
    assert recorded["addr"] == ("127.0.0.1", 9401)
