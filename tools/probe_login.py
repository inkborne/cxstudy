# -*- coding: utf-8 -*-
"""学习通账号密码登录探测（临时工具，参数从命令行传入，不落盘）。

    python tools/probe_login.py <手机号> <密码>
"""

from __future__ import annotations

import sys

import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

PASSPORT = "https://passport2.chaoxing.com/login?fid=&refer=http://i.mooc.chaoxing.com"
LOGIN_API = "https://passport2.chaoxing.com/api/login"


def main() -> int:
    if len(sys.argv) < 3:
        print("usage: probe_login.py <phone> <password>")
        return 2
    phone, password = sys.argv[1], sys.argv[2]

    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"})

    try:
        r0 = s.get(PASSPORT, timeout=20)
    except Exception as exc:
        print(f"[1] passport page FAILED: {type(exc).__name__}: {exc}")
        return 1
    print(f"[1] passport page -> {r0.status_code}, len={len(r0.text)}, "
          f"cookies={list(s.cookies.get_dict().keys())}")

    data = {
        "name": phone,
        "pwd": password,
        "verifyCode": "",
        "schoolid": "",
        "answer": "",
        "forbidotherlogin": "0",
    }
    try:
        r = s.post(LOGIN_API, data=data, timeout=20, allow_redirects=True)
    except Exception as exc:
        print(f"[2] api/login FAILED: {type(exc).__name__}: {exc}")
        return 1
    print(f"[2] api/login -> {r.status_code}")
    print(f"    body: {r.text[:400]!r}")
    print(f"    cookies: {list(s.cookies.get_dict().keys())}")
    uid = s.cookies.get_dict().get("_uid")
    print(f"[3] _uid = {uid!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
