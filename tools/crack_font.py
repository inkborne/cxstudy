# -*- coding: utf-8 -*-
"""破解 font-cxsecret：把 base64 内嵌字体抽出来，看 glyph 与码位的对应关系。

学习通用 @font-face 内嵌一个 TTF，页面文本是错位码位，字体负责把字形画回来。
插件的通用做法：
  1. 抽出字体文件
  2. 解析 cmap / glyph 名
  3. 用字符形状比对，反推「乱码码位 -> 真汉字」
"""

from __future__ import annotations

import base64
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    html = (ROOT / "_workpage.html").read_text(encoding="utf-8", errors="ignore")

    m = re.search(r"@font-face\s*\{[^}]*?base64,([A-Za-z0-9+/=]+)", html)
    if not m:
        print("没找到 base64 字体")
        return 1
    b64 = m.group(1)
    data = base64.b64decode(b64 + "=" * (-len(b64) % 4))
    out = ROOT / "_cxsecret.ttf"
    out.write_bytes(data)
    print(f"字体已抽出：{out}  ({len(data)} 字节)")
    print(f"文件头: {data[:4]!r}")

    try:
        from fontTools.ttLib import TTFont
    except ImportError:
        print("\n需要 fontTools：pip install fonttools")
        return 1

    font = TTFont(str(out))
    print("\n--- 字体表 ---")
    print(sorted(font.keys()))

    cmap = {}
    for table in font["cmap"].tables:
        if table.isUnicode():
            cmap.update(table.cmap)
    print(f"\ncmap 条目: {len(cmap)}")

    items = sorted(cmap.items())[:24]
    print("\n--- 前 24 个映射（码位 -> glyph 名）---")
    for code, gname in items:
        try:
            ch = chr(code)
        except ValueError:
            ch = "?"
        print(f"  U+{code:04X} {ch!r:6} -> {gname}")

    # glyph 名里如果带 uniXXXX / uXXXX，往往直接泄露真码位
    real = []
    for code, gname in cmap.items():
        mm = re.match(r"(?:uni([0-9A-Fa-f]{4})|u([0-9A-Fa-f]{4,6}))$", gname)
        if mm:
            real.append((code, int(mm.group(1) or mm.group(2), 16)))
    print(f"\n带真码位的 glyph 名: {len(real)} 个")
    for code, target in real[:15]:
        print(f"  U+{code:04X} '{chr(code)}' 实际是 U+{target:04X} '{chr(target)}'")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
