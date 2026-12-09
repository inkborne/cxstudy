# -*- coding: utf-8 -*-
"""大学搜题酱：账号额度用尽后应改走匿名，而不是停掉接口。"""

from __future__ import annotations

from app.constants import DAXUE_SOUTCAN_SEARCHER
from app.engines.answer import OnlineSearcher


class _Resp:
    def __init__(self, body: dict, ok: bool = True) -> None:
        self.ok = ok
        self.json = body
        self.status = 200
        self.text = ""


def _make(cookies):
    return OnlineSearcher(searchers=[dict(DAXUE_SOUTCAN_SEARCHER)],
                          timeout=5, cookies=cookies)


def test_falls_back_to_anonymous_when_accounts_exhausted(monkeypatch):
    """账号 4002 后必须再匿名试一次，匿名通了就不能把接口标记不可用。"""
    s = _make([{"DXUSS": "a"}, {"DXUSS": "b"}])
    seen = []

    def fake_post(url, **kw):
        has_cookie = bool((kw.get("headers") or {}).get("Cookie"))
        seen.append(has_cookie)
        if has_cookie:
            return _Resp({"errNo": 4002, "errstr": "今日AI解题次数已达上限", "data": {}})
        return _Resp({"errNo": 0, "data": {"option": "A"}})

    monkeypatch.setattr(s.client, "post", fake_post)
    s._query_one(dict(DAXUE_SOUTCAN_SEARCHER), "题干", "题干", ["甲", "乙"], "single")
    assert seen[:2] == [True, True]      # 两个账号都试过
    assert seen[2] is False              # 然后是匿名
    assert "daxuesoutijiang" not in s._unavailable


def test_anonymous_without_answer_does_not_disable_parser(monkeypatch):
    """匿名通道通（errNo=0）但本题没答案，也不能把整个来源停掉。"""
    s = _make([{"DXUSS": "a"}])

    def fake_post(url, **kw):
        if (kw.get("headers") or {}).get("Cookie"):
            return _Resp({"errNo": 4002, "data": {}})
        return _Resp({"errNo": 0, "data": {}})

    monkeypatch.setattr(s.client, "post", fake_post)
    s._query_one(dict(DAXUE_SOUTCAN_SEARCHER), "题干", "题干", [], "single")
    assert "daxuesoutijiang" not in s._unavailable


def test_exhausted_accounts_are_not_retried_every_question(monkeypatch):
    """账号额度过一次之后，后续题目不该再把每个账号重试一遍（日志刷屏）。"""
    s = _make([{"DXUSS": "a"}, {"DXUSS": "b"}])
    posts = []

    def fake_post(url, **kw):
        posts.append(bool((kw.get("headers") or {}).get("Cookie")))
        return _Resp({"errNo": 4002, "data": {}})

    monkeypatch.setattr(s.client, "post", fake_post)
    s._query_one(dict(DAXUE_SOUTCAN_SEARCHER), "题干", "题干", [], "single")
    first = len(posts)
    s._query_one(dict(DAXUE_SOUTCAN_SEARCHER), "题干2", "题干2", [], "single")
    second = len(posts) - first
    assert first == 3        # 2 个账号 + 1 次匿名
    assert second == 1       # 第二题只走匿名，不再逐账号重试
    assert all(flag is False for flag in posts[-1:])


def test_both_channels_dead_disables_parser(monkeypatch):
    """账号和匿名都不通，才允许标记本次运行不再请求。"""
    s = _make([{"DXUSS": "a"}])

    def fake_post(url, **kw):
        return _Resp({"errNo": 4002, "data": {}})

    monkeypatch.setattr(s.client, "post", fake_post)
    s._query_one(dict(DAXUE_SOUTCAN_SEARCHER), "题干", "题干", [], "single")
    assert "daxuesoutijiang" in s._unavailable
