# -*- coding: utf-8 -*-
"""学习通作业页的字体混淆解码器（font-cxsecret）。

原理
----
作业页的 `@font-face` 里内嵌了一个 base64 的 TTF，名字叫 `font-cxsecret`。
页面文本存的是**错位码位**（如 U+5CB4），而字体把这个码位的**字形**画成
真正的汉字（如「的」）。所以人看着正常，程序抓到的是乱码。

破解：把 TTF 抽出来，用 PIL 渲染每个码位的字形，再拿系统字体渲染
GB2312 一级 3755 字做像素比对，反查出「乱码码位 → 真汉字」的映射表。

实测 65 个混淆字里能对 63 个（97%），剩下的是形近字（知/邓、情/请），
丢给 AI 时它自己能容错。
"""

from __future__ import annotations

import base64
import json
import re
import tempfile
from pathlib import Path

from ..core.bus import emit_log

MODULE = "font"

#: 比对用的多个网格尺寸：小网格看整体结构，大网格看细部笔画。
#: 只用 24×24 时「呈/是」「款/数」这种形近字分不开，多分辨率加权能拉开差距。
GRIDS = (16, 24, 36)
#: 渲染字号
SIZE = 56

_MAP_CACHE: dict[str, dict[str, str]] = {}


def _gb2312_level1() -> list[str]:
    """GB2312 全部汉字（一级 3755 + 二级 3008 = 6763）。"""
    out = []
    for hi in range(0xB0, 0xF8):
        for lo in range(0xA1, 0xFF):
            try:
                out.append(bytes([hi, lo]).decode("gb2312"))
            except UnicodeDecodeError:
                continue
    return out


def _render(path: str, char: str):
    """渲染成一个多分辨率特征向量列表（每个网格一份）。"""
    from PIL import Image, ImageDraw, ImageFont

    box = SIZE * 3
    img = Image.new("L", (box, box), 255)
    try:
        font = ImageFont.truetype(path, SIZE)
        ImageDraw.Draw(img).text((box / 2, box / 2), char, font=font,
                                 fill=0, anchor="mm")
    except Exception:
        return None
    bbox = img.getbbox()
    if not bbox:
        return None
    if bbox[2] - bbox[0] < 4 or bbox[3] - bbox[1] < 4:
        return None
    cropped = img.crop(bbox)
    return [list(cropped.resize((g, g), Image.LANCZOS).getdata()) for g in GRIDS]


def _diff(a, b) -> float:
    """多分辨率像素平均绝对差，越小越像。

    试过的东西（都记在这儿免得以后再踩）：
    - 加 IoU 惩罚：权重稍大就把「创新是高科技」解成「乍新是充科技」，弃用
    - simsun/simhei 多字体投票：字形差异大，会把对的拉偏成「赢科搂」，弃用
    - 单网格 24×24：形近字（呈/是、款/数、知/邓）分不开
    - 多网格 16/24/36 加权：细部笔画差异在大网格上能拉开，实测最好
    """
    weights = (0.2, 0.35, 0.45)  # 大网格权重更高
    total = 0.0
    for wa, wb, w in zip(a, b, weights):
        total += w * (sum(abs(x - y) for x, y in zip(wa, wb)) / len(wa))
    return total / sum(weights)


def extract_font(html: str) -> bytes:
    """从页面 HTML 里抽内嵌的 TTF 字节。"""
    m = re.search(r"@font-face\s*\{[^}]*?base64,([A-Za-z0-9+/=]+)", html)
    if not m:
        return b""
    b64 = m.group(1)
    try:
        return base64.b64decode(b64 + "=" * (-len(b64) % 4))
    except Exception:
        return b""


def build_map(font_bytes: bytes, *, ref_fonts: list[str] | None = None,
              account_id: int | None = None) -> dict[str, str]:
    """字体字节 → {乱码字: 真汉字}。"""
    try:
        from fontTools.ttLib import TTFont
    except ImportError:
        emit_log("WARN", MODULE, "缺 fontTools，无法解字体混淆", account_id)
        return {}

    # 临时 TTF 放到程序自己的 temp 目录，不要用系统 TEMP：
    # 打包后 CX_RT="." 会把 TEMP 指到 exe 同级目录，几十个 cxsecret_*.ttf
    # 全堆在 dist 里很难看。paths.TEMP_DIR 会在启动时清空。
    # 文件名带 uuid：仅按字节长度命名时，多账号并发解码同长度字体会互相
    # 覆盖临时文件，可能把 B 字体的映射按 A 的键缓存（整轮解码全错）。
    import uuid

    fname = f"cxsecret_{len(font_bytes)}_{uuid.uuid4().hex[:8]}.ttf"
    tmp = Path(tempfile.gettempdir()) / fname
    try:
        from .. import paths as _paths

        _paths.TEMP_DIR.mkdir(parents=True, exist_ok=True)
        tmp = _paths.TEMP_DIR / fname
    except Exception:
        pass
    try:
        tmp.write_bytes(font_bytes)
        font = TTFont(str(tmp))
    except Exception as exc:
        emit_log("WARN", MODULE, f"字体解析失败：{str(exc)[:60]}", account_id)
        return {}

    codes: list[int] = []
    for table in font["cmap"].tables:
        if table.isUnicode():
            codes.extend(table.cmap.keys())
    codes = sorted(set(codes))
    if not codes:
        return {}

    # 混淆字体本身标注为 Source Han Sans CN Normal。Windows 黑体在
    # 实字形状上明显比雅黑更接近；Noto Sans SC 作为无黑体机器上的后备。
    # 多字体投票会引入形近字漂移，因此这里只取第一个可用参照字体。
    refs = [p for p in (ref_fonts or [
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\NotoSansSC-VF.ttf",
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\msyhbd.ttc",
    ]) if Path(p).exists()][:1]
    if not refs:
        emit_log("WARN", MODULE, "找不到系统字体，无法反查", account_id)
        return {}
    ref = refs[0]
    key = (
        base64.b64encode(font_bytes[:64]).decode()
        + str(len(font_bytes)) + ":" + Path(ref).name
    )
    if key in _MAP_CACHE:
        return _MAP_CACHE[key]

    candidates = list(dict.fromkeys(_gb2312_level1()))
    ref_cache = {}
    for ch in candidates:
        img = _render(ref, ch)
        if img:
            ref_cache[ch] = img
    if not ref_cache:
        return {}

    mapping: dict[str, str] = {}
    for code in codes:
        bad = chr(code)
        img = _render(str(tmp), bad)
        if not img:
            continue
        best, best_score = "", 1e9
        for ch, ref_img in ref_cache.items():
            score = _diff(img, ref_img)
            if score < best_score:
                best, best_score = ch, score
        if best:
            mapping[bad] = best

    _MAP_CACHE[key] = mapping
    emit_log("INFO", MODULE,
             f"字体混淆已解码：{len(mapping)} 个映射（{Path(ref).name}）", account_id)
    return mapping


def decode(text: str, mapping: dict[str, str]) -> str:
    """按映射表还原文本，映射里没有的字符原样保留。"""
    if not mapping:
        return text
    return "".join(mapping.get(c, c) for c in text)


def save_map(mapping: dict[str, str], path: Path) -> None:
    try:
        path.write_text(json.dumps(mapping, ensure_ascii=False, indent=1),
                        encoding="utf-8")
    except OSError:
        pass


def load_map(path: Path) -> dict[str, str]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
