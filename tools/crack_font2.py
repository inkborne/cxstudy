# -*- coding: utf-8 -*-
"""破解 font-cxsecret：渲染每个 glyph，和标准字体比对，反查真实汉字。

原理：
  字体把「乱码码位 U+5CB4」映射成一个字形，而那个字形画的其实是「的」。
  所以用 PIL 加载这个 TTF 渲染 U+5CB4，得到的图 = 「的」的形状；
  再拿系统字体渲染候选汉字，找最像的那个，就得到映射。

产出：_font_map.json   {"岴": "的", ...}
"""

from __future__ import annotations

import base64
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 常用字候选池（覆盖绝大多数题目用字）
COMMON = (
    "的一是在不了有和人这中大为上个国我以要他时来用们生到作地于出就分对成会可主发年动同工也能下过子说产种面而方后多定行学法所民得经十三之进着等部度家电力里如水化高自二理起小物现实加量都两体制机当使点从业本去把性好应开它合还因由其些然前外天政四日那社义事平形相全表间样与关各重新线内数正心反你明看原又么利比或但质气第向道命此变条只没结解问意建月公无系军很情者最立代想已通并提直题党程展五果料象员革位入常文总次品式活设及管特件长求老头基资边流路级少图山统接知较将组见计别她手角期根论运农指几九区强放决西被干做必战先回则任取据处队南给色光门即保治北造百规热领七海口东导器压志世金增争济阶油思术极交受联什认六共权收证改清己美再采转更单风切打白教速花带安场身车例真务具万每目至达走积示议声报斗完类八离华名确才科张信马节话米整空元况今集温传土许步群广石记需段研界拉林律叫且究观越织装影算低持音众书布复容儿须际商非验连断深难近矿千周委素技备半办青省列习响约支般史感劳便团往酸历市克何除消构府称太准精值号率族维划选标写存候毛亲快效斯院查江型眼王按格养易置派层片始却专状育厂京识适属圆包火住调满县局照参红细引听该铁价严龙飞"
)
def _gb2312_level1() -> list[str]:
    """GB2312 一级汉字 3755 个，覆盖日常用字 99% 以上。"""
    out = []
    for hi in range(0xB0, 0xD8):
        for lo in range(0xA1, 0xFF):
            try:
                out.append(bytes([hi, lo]).decode("gb2312"))
            except UnicodeDecodeError:
                continue
    return out


CANDIDATES = list(dict.fromkeys(_gb2312_level1() + list(COMMON)))

SIZE = 56
GRID = 24


def render(path: str, char: str, index: int = -1):
    from PIL import Image, ImageDraw, ImageFont

    # 画布要留足，否则字形会被裁掉（之前 80x80 + anchor 缺省导致 bbox 撑满整图）
    box = SIZE * 3
    img = Image.new("L", (box, box), 255)
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype(path, SIZE)
    except OSError:
        return None
    try:
        draw.text((box / 2, box / 2), char, font=font, fill=0, anchor="mm")
    except Exception:
        return None

    bbox = img.getbbox()
    if not bbox:
        return None
    w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]
    if w < 4 or h < 4:
        return None
    img = img.crop(bbox).resize((GRID, GRID), Image.LANCZOS)
    return list(img.getdata())


def diff(a, b) -> float:
    """平均绝对差，越小越像。"""
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def main() -> int:
    html = (ROOT / "_workpage.html").read_text(encoding="utf-8", errors="ignore")
    m = re.search(r"@font-face\s*\{[^}]*?base64,([A-Za-z0-9+/=]+)", html)
    if not m:
        print("没找到内嵌字体")
        return 1
    ttf = ROOT / "_cxsecret.ttf"
    if not ttf.exists():
        data = base64.b64decode(m.group(1) + "=" * (-len(m.group(1)) % 4))
        ttf.write_bytes(data)

    from fontTools.ttLib import TTFont

    font = TTFont(str(ttf))
    codes = []
    for table in font["cmap"].tables:
        if table.isUnicode():
            codes.extend(table.cmap.keys())
    codes = sorted(set(codes))
    print(f"混淆码位 {len(codes)} 个")

    # 系统字体做参照
    sys_fonts = [
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simsun.ttc",
        r"C:\Windows\Fonts\msyhl.ttc",
    ]
    ref_font = next((p for p in sys_fonts if Path(p).exists()), "")
    if not ref_font:
        print("找不到系统字体")
        return 1
    print(f"参照字体: {ref_font}")
    print(f"候选字 {len(CANDIDATES)} 个，共需比对 {len(codes) * len(CANDIDATES)} 次\n")

    # 预渲染候选字
    ref_cache = {}
    for ch in CANDIDATES:
        img = render(ref_font, ch)
        if img:
            ref_cache[ch] = img
    print(f"候选渲染完成: {len(ref_cache)}\n")

    mapping = {}
    for code in codes:
        bad_char = chr(code)
        img = render(str(ttf), bad_char)
        if not img:
            continue
        best, best_score = None, 1e9
        for ch, ref in ref_cache.items():
            score = diff(img, ref)
            if score < best_score:
                best, best_score = ch, score
        mapping[bad_char] = best
        print(f"  {bad_char} (U+{code:04X}) -> {best}   score={best_score:.1f}")

    out = ROOT / "_font_map.json"
    out.write_text(json.dumps(mapping, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n映射已存 {out}（{len(mapping)} 条）")

    # 验证：套用映射还原一道题
    raw = "岺新是睋科峧，有较峪专业峩识的人才能峬的岿请"
    fixed = "".join(mapping.get(c, c) for c in raw)
    print(f"\n原文: {raw}")
    print(f"还原: {fixed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

