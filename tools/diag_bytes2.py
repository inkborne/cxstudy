# -*- coding: utf-8 -*-
"""定位题干那段的原始字节，判断它是不是混了别的编码。"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    raw = (ROOT / "_workpage.html").read_bytes()
    # "岺新是睋科峧" 是当前 UTF-8 解码出来的样子，反查它的字节
    bad = "岺新是睋科峧".encode("utf-8")
    i = raw.find(bad)
    print(f"错乱片段偏移: {i}")
    if i >= 0:
        seg = raw[i:i + 80]
        print("字节:", seg[:48])
        print("UTF-8 :", seg.decode("utf-8", "replace")[:40])
        for enc in ("gbk", "gb18030", "big5"):
            print(f"{enc:8}:", seg.decode(enc, "replace")[:40])

    # 检查整页 UTF-8 合法性
    try:
        raw.decode("utf-8")
        print("\n整页 UTF-8 解码：全部合法")
    except UnicodeDecodeError as exc:
        print(f"\n整页 UTF-8 解码在偏移 {exc.start} 处失败: {exc.reason}")
        seg = raw[max(0, exc.start - 40):exc.start + 40]
        print("  附近字节:", seg)
        for enc in ("gbk", "gb18030"):
            print(f"  {enc:8}:", seg.decode(enc, "replace")[:50])

    # 找所有题干区间，逐个看合法性
    print("\n各题题干前 30 字节：")
    for m in list(re.finditer(rb'<p>', raw))[:12]:
        seg = raw[m.end():m.end() + 60]
        try:
            txt = seg.decode("utf-8")
            ok = "OK "
        except UnicodeDecodeError:
            txt = seg.decode("utf-8", "replace")
            ok = "BAD"
        shown = txt.split("<")[0][:26]
        print(f"  [{ok}] {m.end():>7}  {shown!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
