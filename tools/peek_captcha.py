# -*- coding: utf-8 -*-
"""探测学习通验证码页的结构（图片地址、表单字段、提交方式）。"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core import db  # noqa: E402

db.init_db()

from app.core.repo import AccountRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

URL = "https://mooc1.chaoxing.com/antispiderShowVerify.ac"


def main() -> int:
    s = AccountSession(AccountRepo.list_all()[-1])
    r = s.client.get(URL, headers={"Referer": "https://mooc1.chaoxing.com/"})
    h = r.text or ""
    print(f"status={r.status} len={len(h)}")

    print("\n--- <img> ---")
    for m in list(re.finditer(r"<img[^>]*>", h))[:5]:
        print(" ", m.group(0)[:220])

    print("\n--- <input> ---")
    for m in list(re.finditer(r"<input[^>]*>", h))[:10]:
        print(" ", m.group(0)[:220])

    print("\n--- <form> / action / ajax url ---")
    for m in list(re.finditer(r"<form[^>]*>", h))[:3]:
        print("  form:", m.group(0)[:220])
    for m in list(re.finditer(r"""["'](/[^"']*?(?:verify|verifycode|captcha|antispider)[^"']*)["']""",
                              h, re.I))[:8]:
        print("  url:", m.group(1)[:180])

    print("\n--- 验证码附近上下文 ---")
    i = h.find("验证码")
    if i > 0:
        print(h[max(0, i - 500):i + 500])
    else:
        print(h[:1500])
    return 0


if __name__ == "__main__":
    sys.exit(main())
