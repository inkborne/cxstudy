# -*- coding: utf-8 -*-
"""确认字体里到底有没有字形轮廓，并把 glyph 渲染成图看看。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TTF = ROOT / "_cxsecret.ttf"


def main() -> int:
    from fontTools.ttLib import TTFont

    font = TTFont(str(TTF))
    print("表:", sorted(font.keys()))
    has_glyf = "glyf" in font
    print(f"有 glyf 表: {has_glyf}")

    order = font.getGlyphOrder()
    print(f"glyph 数: {len(order)}")
    if has_glyf:
        n = 0
        for gname in order[:8]:
            g = font["glyf"][gname]
            cnt = getattr(g, "numberOfContours", 0)
            print(f"  {gname}: contours={cnt}")
            if cnt:
                n += 1
        print(f"  前 8 个里有轮廓的: {n}")

    # 用 PIL 渲染，看是不是空白
    from PIL import Image, ImageDraw, ImageFont

    codes = []
    for table in font["cmap"].tables:
        if table.isUnicode():
            codes.extend(table.cmap.keys())
    codes = sorted(set(codes))
    print(f"\ncmap {len(codes)} 个，先渲染前 6 个")

    for code in codes[:6]:
        ch = chr(code)
        img = Image.new("L", (80, 80), 255)
        d = ImageDraw.Draw(img)
        try:
            f = ImageFont.truetype(str(TTF), 56)
            d.text((40, 40), ch, font=f, fill=0, anchor="mm")
        except Exception as exc:
            print(f"  U+{code:04X} 渲染失败 {str(exc)[:50]}")
            continue
        bbox = img.getbbox()
        dark = sum(1 for p in img.getdata() if p < 128)
        print(f"  U+{code:04X} '{ch}' bbox={bbox} 黑像素={dark}")
        img.save(ROOT / f"_glyph_{code:04X}.png")

    # 同时渲染一个标准字体的对照
    ref = Path(r"C:\Windows\Fonts\msyh.ttc")
    if ref.exists():
        img = Image.new("L", (80, 80), 255)
        ImageDraw.Draw(img).text((40, 40), "的", font=ImageFont.truetype(str(ref), 56),
                                 fill=0, anchor="mm")
        img.save(ROOT / "_glyph_ref_de.png")
        print("已存 _glyph_ref_de.png 作对照")
    return 0


if __name__ == "__main__":
    sys.exit(main())
