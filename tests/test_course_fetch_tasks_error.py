# -*- coding: utf-8 -*-
"""章节抓取失败必须把原因带上来（不能静默返回 0 个任务）。"""

from __future__ import annotations

import app.engines.course as course_mod


class _Client:
    def __init__(self, **_kw):
        self.retries = 1
        self.jitter = (0, 0)
        self.session = type("S", (), {"headers": {}})()

    def cookies_dict(self):
        return {"_uid": "1", "fid": "2"}

    def close(self):
        pass


class _Api:
    def __init__(self, cards):
        self._cards = cards
        self.calls = 0

    def get_cards(self, *_a, **_kw):
        self.calls += 1
        return self._cards


def _engine(cards):
    class Sess:
        account_id = 1

        def __init__(self):
            self.api = type("A", (), {})()
            self.api.client = _Client()
            self.api.client.cookies_dict = lambda: {"_uid": "1"}

    eng = course_mod.CourseSync.__new__(course_mod.CourseSync)
    eng.session = Sess()
    return eng


def test_fetch_tasks_reports_reason_and_retries(monkeypatch):
    """cards 一直失败 → 返回 ok=False 且带原因 + cookies 数量；且会重试两次。"""
    api = _Api({"ok": False, "tasks": [], "error": "HTTP 403"})
    monkeypatch.setattr(course_mod, "HttpClient", lambda **_kw: _Client())
    monkeypatch.setattr(course_mod, "ChaoxingAPI", lambda _c: api)
    import time as _t

    monkeypatch.setattr(_t, "sleep", lambda *_a, **_k: None)

    eng = _engine(None)
    out = eng._fetch_tasks(
        {"course_id": "c1", "clazz_id": "l1", "cpi": ""},
        {"knowledge_id": "k1", "chapter_id": "k1", "name": "第1章"},
    )
    assert out["ok"] is False
    assert "HTTP 403" in out["error"]
    assert "cookies=" in out["error"]
    assert api.calls == 2          # 换新连接重试了一次


def test_fetch_tasks_returns_tasks_when_ok(monkeypatch):
    api = _Api({"ok": True, "tasks": [{"task_key": "v1_video", "task_type": "video",
                                       "title": "视频", "object_id": "o1",
                                       "extra": {}, "duration": 10.0}],
                "truncated": False})
    monkeypatch.setattr(course_mod, "HttpClient", lambda **_kw: _Client())
    monkeypatch.setattr(course_mod, "ChaoxingAPI", lambda _c: api)
    eng = _engine(None)
    out = eng._fetch_tasks(
        {"course_id": "c1", "clazz_id": "l1", "cpi": ""},
        {"knowledge_id": "k1", "chapter_id": "k1", "name": "第1章"},
    )
    assert out["ok"] is True and len(out["tasks"]) == 1
    assert api.calls == 1
