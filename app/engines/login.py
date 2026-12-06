# -*- coding: utf-8 -*-
"""账号密码登录（不走内置浏览器）。

学习通 passport 的手机号登录接口是明文表单：

    POST https://passport2.chaoxing.com/api/login
    name=<手机号>&pwd=<密码>&verifyCode=&schoolid=&answer=&forbidotherlogin=0

前提是先 GET 一次 passport 页面拿到 `JSESSIONID` / `route`。成功时返回
``{"result": true, "uid": 100000001, "realname": "...", "schoolid": 1891, ...}``
并下发 `_uid` / `_d` / `uf` 等 Cookie。

触发风控（需要图形/滑块验证码）时 ``result`` 为 false，这里如实上报 ``need_captcha``，
由界面引导用户改用内置浏览器登录——**不做任何绕过验证码的尝试**。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..constants import DESKTOP_UA
from ..core.http import HttpClient

PASSPORT_PAGE = "https://passport2.chaoxing.com/login?fid=&refer=http://i.mooc.chaoxing.com"
LOGIN_API = "https://passport2.chaoxing.com/api/login"

_CAPTCHA_HINTS = ("验证码", "滑动", "校验", "拖动", "安全验证", "过于频繁", "稍后再试")
_CREDENTIAL_HINTS = ("密码", "账号", "用户不存在", "手机号")


@dataclass
class LoginResult:
    ok: bool = False
    uid: str = ""
    realname: str = ""
    uname: str = ""              # 学号/工号
    schoolid: str = ""
    phone: str = ""
    message: str = ""
    need_captcha: bool = False
    cookies: dict = field(default_factory=dict)
    raw: dict = field(default_factory=dict)

    def __bool__(self) -> bool:
        return self.ok


class PasswordLogin:
    """手机号 + 密码登录。每次登录用一个全新会话，避免脏 Cookie 互相影响。"""

    def __init__(self, ua: str = DESKTOP_UA, timeout: float = 20.0):
        self.ua = ua
        self.timeout = timeout

    def login(self, phone: str, password: str) -> LoginResult:
        phone = (phone or "").strip()
        password = password or ""
        if not phone or not password:
            return LoginResult(message="手机号和密码都要填")

        client = HttpClient(ua=self.ua, timeout=self.timeout, retries=1, jitter=(0.2, 0.5))
        try:
            warm = client.get(PASSPORT_PAGE, allow_redirects=True)
            if not warm.ok:
                return LoginResult(
                    message=f"无法打开登录页（HTTP {warm.status}）：{warm.error or '网络异常'}"
                )
            res = client.post(LOGIN_API, data={
                "name": phone,
                "pwd": password,
                "verifyCode": "",
                "schoolid": "",
                "answer": "",
                "forbidotherlogin": "0",
            })
            if not res.ok:
                return LoginResult(message=f"登录请求失败（HTTP {res.status}）：{res.error or ''}")

            payload = res.json
            if not isinstance(payload, dict):
                # 极少数情况下返回 HTML（跳验证码页）。注意：不能写
                # `res.json or {}`——那会把 None 变成 {}，使这个分支永远不触发，
                # 用户只看到「登录失败：{}」且不会被引导去内置浏览器登录。
                text = (res.text or "")[:200]
                return LoginResult(
                    message=f"登录页返回了非预期内容（可能是验证码/安全页）：{text}。"
                            "请改用「内置浏览器登录」完成扫码或滑块验证。",
                    need_captcha=True,
                )

            cookies = client.cookies_dict()
            uid = str(payload.get("uid") or cookies.get("_uid") or "")
            if payload.get("result") is True and uid:
                return LoginResult(
                    ok=True,
                    uid=uid,
                    realname=str(payload.get("realname") or ""),
                    uname=str(payload.get("uname") or ""),
                    schoolid=str(payload.get("schoolid") or cookies.get("fid") or ""),
                    phone=str(payload.get("phone") or phone),
                    message="登录成功",
                    cookies=cookies,
                    raw=payload,
                )

            msg = str(payload.get("msg") or payload.get("message") or "").strip()
            hint = f"{msg}（status={payload.get('status')}）" if msg else f"登录失败：{payload}"
            need_captcha = any(k in hint for k in _CAPTCHA_HINTS)
            if need_captcha:
                hint += "  → 已触发安全验证，请改用「内置浏览器登录」完成扫码或滑块。"
            elif any(k in hint for k in _CREDENTIAL_HINTS):
                hint += "  → 请检查手机号/密码是否正确。"
            return LoginResult(message=hint, need_captcha=need_captcha, raw=payload,
                               cookies=cookies)
        finally:
            client.close()
