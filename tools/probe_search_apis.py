# -*- coding: utf-8 -*-
"""实测几个公开搜题接口是否可用。

只做连通性和返回结构验证，每组发 1 次请求。
"""

from __future__ import annotations

import json
import sys

import requests

QUESTS = [
    "PLC的输入模块一般使用_____来隔离内部电路和外部电路",
    "在梯形图中，输出线圈断电时对应的输出映像寄存器状态为",
]


def probe(name: str, fn) -> None:
    print("=" * 74)
    print(name)
    print("=" * 74)
    for q in QUESTS:
        try:
            got = fn(q)
        except Exception as exc:
            print(f"  ❌ {type(exc).__name__}: {str(exc)[:110]}")
            continue
        text = str(got).replace("\n", " ")[:180]
        print(f"  Q: {q[:34]}…")
        print(f"  A: {text if text else '(空)'}")
    print()


def icodef(q: str):
    s = requests.Session()
    s.trust_env = False
    r = s.post(
        "https://cx.icodef.com/wyn-nb?v=4",
        data={"question": q},
        headers={"Content-Type": "application/x-www-form-urlencoded",
                 "User-Agent": "Mozilla/5.0"},
        timeout=12,
    )
    try:
        js = r.json()
        return f"HTTP {r.status_code} {json.dumps(js, ensure_ascii=False)[:150]}"
    except ValueError:
        return f"HTTP {r.status_code} {r.text[:120]}"


def lyck6(q: str):
    s = requests.Session()
    s.trust_env = False
    r = s.post(
        "https://lyck6.cn/scriptService/api/autoFreeAnswer",
        json={"question": q},
        headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"},
        timeout=12,
    )
    try:
        js = r.json()
        return f"HTTP {r.status_code} {json.dumps(js, ensure_ascii=False)[:150]}"
    except ValueError:
        return f"HTTP {r.status_code} {r.text[:120]}"


def main() -> int:
    probe("① cx.icodef.com/wyn-nb?v=4（表单 POST）", icodef)
    probe("② lyck6.cn/scriptService/api/autoFreeAnswer（JSON POST）", lyck6)
    return 0


if __name__ == "__main__":
    sys.exit(main())

