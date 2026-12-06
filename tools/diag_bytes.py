# -*- coding: utf-8 -*-
"""看作业页原始字节，判断到底是编码问题还是服务端混淆。"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    raw = (ROOT / "_workpage.html").read_bytes()
    print(f"bytes={len(raw)}")

    # 用 UTF-8 定位「判断题」标记
    marker = "判断题".encode()
    i = raw.find(marker)
    print(f"UTF-8 找到『判断题』偏移: {i}")

    if i >= 0:
        seg = raw[i:i + 160]
        print("原始字节:", seg[:80])
        print("UTF-8 解码:", seg.decode("utf-8", "replace")[:70])
        # 题干正文部分（跳过【判断题】）
        body = raw[i + len(marker):i + 200]
        print("\n题干区字节:", body[:60])
        for enc in ("utf-8", "gbk", "gb18030", "big5"):
            try:
                print(f"  {enc:8} ->", body.decode(enc, "replace")[:60])
            except Exception as exc:
                print(f"  {enc:8} 失败 {str(exc)[:40]}")

    # 统计非 ASCII 字节的比例
    non_ascii = sum(1 for b in raw if b > 127)
    print(f"\n非 ASCII 字节: {non_ascii} / {len(raw)} ({non_ascii / len(raw):.1%})")

    # 看是否含 HTML 实体或转义
    for pat in ("&#", "\\u", "%u", "&amp;"):
        print(f"  含 {pat!r}: {raw.count(pat.encode())} 次")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
