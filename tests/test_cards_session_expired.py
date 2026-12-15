# -*- coding: utf-8 -*-
"""会话过期判定：卡片接口被跳转登录页时不能当成「0 个任务点」。"""

from __future__ import annotations

from app.engines.chaoxing_api import _looks_like_login


def test_login_redirect_detected():
    """真实场景：会话被踢回登录页，页面里没有 mArg。"""
    assert _looks_like_login(
        "https://passport2.chaoxing.com/login?fid=&refer=xxx", "<html>…</html>")
    assert _looks_like_login("", "<html><body>用户登录</body></html>")


def test_normal_cards_page_is_not_login():
    page = '<html><script>mArg = {"attachments":[]};</script></html>'
    assert not _looks_like_login(
        "https://mooc1.chaoxing.com/mooc-ans/knowledge/cards?x=1", page)
    # 页面里既有「用户登录」字样又带 mArg（登录页模板嵌入）→ 不判过期
    assert not _looks_like_login("", '用户登录 mArg = {"attachments":[]}')


def test_get_cards_flags_expired(monkeypatch):
    """get_cards 命中登录页时要标记 last_cards_expired 并给出明确原因。"""
    from app.engines import chaoxing_api as api_mod

    class _Res:
        ok = True
        status = 200
        url = "https://passport2.chaoxing.com/login?fid=1"
        text = "<html>用户登录</html>"

    class _Client:
        def get(self, *_a, **_kw):
            return _Res()

        def cookies_dict(self):
            return {}

    api = api_mod.ChaoxingAPI.__new__(api_mod.ChaoxingAPI)
    api.client = _Client()
    api._uid = ""
    out = api.get_cards("c1", "l1", "k1")
    assert out["ok"] is False
    assert getattr(api, "last_cards_expired", False) is True
    assert "会话已过期" in (out.get("error") or "")
