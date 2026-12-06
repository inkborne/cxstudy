# -*- coding: utf-8 -*-
"""验证码页怎么才能拿到：试几种 refer 参数，有图片就用 ddddocr 识别一次。"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core import db  # noqa: E402

db.init_db()

from app.core.repo import AccountRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

BASE = "https://mooc1.chaoxing.com/antispiderShowVerify.ac"


def main() -> int:
    s = AccountSession(AccountRepo.list_all()[-1])
    refs = [
        "",
        "?refer=" + quote("https://mooc1.chaoxing.com/mycourse/studentstudy", safe=""),
        "?refer=" + quote("https://mooc1.chaoxing.com/", safe=""),
        "?fid=2997",
        "?refer=" + quote("https://mooc1.chaoxing.com/mycourse/studentstudy?chapterId=1236000536", safe=""),
    ]
    for suffix in refs:
        url = BASE + suffix
        try:
            r = s.client.get(url, headers={"Referer": "https://mooc1.chaoxing.com/"})
        except Exception as exc:
            print(f"{suffix[:40]:42} -> 异常 {exc}")
            continue
        h = r.text or ""
        imgs = re.findall(r"<img[^>]+src=[\"']([^\"']+)[\"']", h)
        inputs = re.findall(r"<input[^>]*name=[\"']([^\"']+)[\"']", h)
        print(f"{suffix[:40]:42} -> {r.status} len={len(h)} imgs={len(imgs)} inputs={inputs[:5]}")
        if imgs:
            print("    img:", imgs[0][:160])
            # 试识别
            try:
                img_url = imgs[0]
                if img_url.startswith("/"):
                    img_url = "https://mooc1.chaoxing.com" + img_url
                ir = s.client.get(img_url, headers={"Referer": url})
                data = getattr(ir, "content", None)
                if data is None:
                    raw = (ir.text or "").encode("latin-1", "ignore")
                else:
                    raw = data
                print(f"    图片 {len(raw)} 字节")
                import ddddocr

                ocr = ddddocr.DdddOcr(show_ad=False)
                print("    OCR:", ocr.classification(raw))
                (ROOT / "_captcha.png").write_bytes(raw)
            except Exception as exc:
                print("    识别失败:", str(exc)[:100])
            break
    return 0


if __name__ == "__main__":
    sys.exit(main())
