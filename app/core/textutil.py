# -*- coding: utf-8 -*-
"""文本处理引擎：题干标准化 + 模糊匹配 + 答案归一化。

本地题库能不能命中，八成取决于这里的清洗质量。策略：
1. 去 HTML / 去选项前缀 / 全角半角统一 / 去标点与空白 / 小写；
2. 剔掉「第1题」「(1)」「判断题」这类噪声前后缀；
3. 相似度取三路加权：SequenceMatcher、词集合 Jaccard、最长公共子串占比，
   避免单一路径对长题干过于悲观。
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from difflib import SequenceMatcher

# 题目里常见的噪声前后缀
_NOISE_PREFIX = re.compile(
    r"^(?:第\s*\d+\s*题|\(\s*\d+\s*\)|（\s*\d+\s*）|\d+[\.、,，]\s*|【[^】]*】|\[\s*\d+\s*\])\s*"
)
_NOISE_SUFFIX = re.compile(r"[（(]\s*\d+\s*分\s*[)）]\s*$")
_OPTION_PREFIX = re.compile(r"^\s*([A-Za-z])\s*[\.\、\)\:：]\s*")
_TYPE_WORDS = re.compile(r"(单选题|多选题|判断题|填空题|简答题|论述题|不定项选择题)")
# 括号包裹的题型标记整体去掉：「（单选）」「【多选题】」
_BRACKET_TYPE = re.compile(
    r"[（(\[【]\s*(?:单选题?|多选题?|判断题?|填空题?|简答题?|论述题|不定项选择)\s*[)）\]】]"
)

_PUNCT = re.compile(r"[\s\u3000,.，。、；;：:!！?？\"'“”‘’`~·…—\-_=+*/\\|<>《》【】\[\](){}$#@^&%①②③④⑤⑥⑦⑧⑨⑩]")


def _safe_chr(code: int) -> str:
    try:
        return chr(code) if 0 <= code <= 0x10FFFF else ""
    except (ValueError, OverflowError):
        return ""


def strip_html(text: str) -> str:
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", text or "")
    text = re.sub(r"(?s)<br\s*/?>", "\n", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = (text.replace("&nbsp;", " ").replace("&lt;", "<").replace("&gt;", ">")
                .replace("&amp;", "&").replace("&quot;", '"').replace("&#39;", "'"))
    # 数值 HTML 实体（&#160; / &#xA0;）也要解码，否则残留「160」污染题干，
    # 题库比对直接失配
    text = re.sub(r"&#x([0-9a-fA-F]+);", lambda m: _safe_chr(int(m.group(1), 16)), text)
    text = re.sub(r"&#(\d+);", lambda m: _safe_chr(int(m.group(1))), text)
    return re.sub(r"[ \t]+", " ", text).strip()


def to_halfwidth(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "")


def normalize(text: str) -> str:
    """题干标准化：去标签 → 全半角统一 → 去噪声前后缀 → 去标点空白 → 小写。"""
    s = strip_html(text or "")
    s = to_halfwidth(s)
    s = s.replace("\r", "\n")
    s = re.sub(r"\n+", " ", s).strip()
    s = _BRACKET_TYPE.sub("", s)
    s = _NOISE_PREFIX.sub("", s)
    s = _NOISE_SUFFIX.sub("", s)
    s = _TYPE_WORDS.sub("", s)
    s = _PUNCT.sub("", s)
    return s.lower()


def strip_option_prefix(option: str) -> str:
    """'A. 选项内容' → '选项内容'（保留纯内容用于比较）。"""
    return _OPTION_PREFIX.sub("", to_halfwidth(strip_html(option or "")).strip())


def split_options(raw: str) -> list[str]:
    """从一段文本里切出选项列表：支持 'A. x B. y'（同行或换行）、'x|y'。"""
    text = strip_html(raw or "").strip()
    if not text:
        return []
    if "|" in text:
        return [t.strip() for t in text.split("|") if t.strip()]

    # 找 A. / B、 / C) 这类标记，且字母必须按 A→B→C 递增，过滤掉正文里的误报
    marks: list[int] = []
    expect = 0
    for m in re.finditer(r"(?:^|(?<=\s))([A-Ha-h])\s*[\.\、\)\:：]", text):
        letter = m.group(1).upper()
        if expect < 8 and letter == "ABCDEFGH"[expect]:
            marks.append(m.start())
            expect += 1
    if len(marks) >= 2:
        blocks = [text[marks[i]: marks[i + 1] if i + 1 < len(marks) else len(text)]
                  for i in range(len(marks))]
        return [b.strip() for b in blocks if b.strip()]
    return [p.strip() for p in re.split(r"[\n；;]+", text) if p.strip()]


# ------------------------------------------------------------------ 相似度
def _lcs_ratio(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    m = SequenceMatcher(None, a, b, autojunk=False).find_longest_match(0, len(a), 0, len(b))
    return (2.0 * m.size) / (len(a) + len(b))


def _jaccard(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    ga = {a[i:i + 2] for i in range(max(len(a) - 1, 1))}
    gb = {b[i:i + 2] for i in range(max(len(b) - 1, 1))}
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / len(ga | gb)


def similarity(a: str, b: str) -> float:
    """0~1 相似度。输入应为已 normalize 的串，或此处再做一次。"""
    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    if na in nb or nb in na:
        short, long_ = sorted((len(na), len(nb)))
        ratio = short / long_
        # 子串包含只有在「短串够长且占比不低」时才算强命中；
        # 否则「创新」会被「创新是高科技发展的核心」这种长题干包含，
        # 直接越过题库阈值（0.86）误命中旧答案。
        if short >= 4 and ratio >= 0.4:
            return min(0.99, 0.9 + 0.09 * ratio)
        return round(0.6 + 0.2 * ratio, 4)
    seq = SequenceMatcher(None, na, nb, autojunk=False).ratio()
    return round(0.5 * seq + 0.3 * _jaccard(na, nb) + 0.2 * _lcs_ratio(na, nb), 4)


# ------------------------------------------------------------------ 答案归一化
_TRUE_WORDS = {"对", "正确", "true", "t", "yes", "y", "√", "v", "是", "a"}
_FALSE_WORDS = {"错", "错误", "false", "f", "no", "n", "×", "x", "否", "b"}


def letters_of(text: str) -> str:
    """'AB' / 'A,B' / 'A、B' → 'AB'（大写去重排序）。"""
    return "".join(sorted({c.upper() for c in (text or "") if c.isalpha() and c.upper() in "ABCDEFGH"}))


def normalize_answer(answer: str, options: list[str] | None = None) -> str:
    """把五花八门的答案统一成：选择题为选项字母串，判断题为 '对'/'错'，填空保留原文。"""
    raw = to_halfwidth(strip_html(answer or "")).strip()
    if not raw:
        return ""
    letters = letters_of(raw)
    if letters and len(letters) <= 8 and re.fullmatch(r"[A-Ha-h\s,，、；;]+", raw):
        return letters
    low = raw.lower()
    if low in _TRUE_WORDS:
        return "对"
    if low in _FALSE_WORDS:
        return "错"
    # 选项内容直接作为答案的情况：反查字母
    if options:
        target = normalize(raw)
        for i, opt in enumerate(options):
            if normalize(strip_option_prefix(opt)) == target:
                return "ABCDEFGH"[i] if i < 8 else ""
    return raw


def answer_to_option_texts(answer: str, options: list[str]) -> list[str]:
    """把答案字母串映射回选项文本，多选返回多个。"""
    picked = []
    for ch in letters_of(answer):
        idx = "ABCDEFGH".find(ch)
        if 0 <= idx < len(options):
            picked.append(strip_option_prefix(options[idx]))
    return picked


def resolve_option_letters(answer: str, options: Sequence[str],
                           *, multi: bool = False) -> str:
    """把答案字母或选项正文稳健映射为当前选项顺序下的 A-H。"""
    raw = strip_html(str(answer or "")).strip()
    if not raw or not options:
        return ""

    if re.fullmatch(r"[A-Ha-h\s,，、；;]+", raw):
        letters = [
            ch for ch in letters_of(raw)
            if "ABCDEFGH".find(ch) < len(options)
        ]
        unique = sorted(set(letters))
        if multi:
            return "".join(unique)
        return unique[0] if len(unique) == 1 else ""

    target = normalize(raw)
    if not target:
        return ""
    exact: list[str] = []
    contains: list[str] = []
    for i, option in enumerate(options):
        if i >= 8:
            break
        body = normalize(strip_option_prefix(str(option)))
        if not body:
            continue
        if target in (normalize(str(option)), body):
            exact.append("ABCDEFGH"[i])
        elif target in body or body in target:
            contains.append("ABCDEFGH"[i])
    found = exact or contains
    if multi:
        return "".join(sorted(set(found)))
    if len(set(found)) == 1:
        return found[0]

    direct = sorted({
        ch for ch in raw.upper()
        if ch in "ABCDEFGH" and "ABCDEFGH".find(ch) < len(options)
    })
    if multi:
        return "".join(direct)
    return direct[0] if len(direct) == 1 else ""


def is_judge_type(qtype: str, options: list[str] | None = None) -> bool:
    if qtype in ("judge", "判断", "判断题"):
        return True
    if options and len(options) <= 2:
        joined = "".join(normalize(o) for o in options[:2])
        if joined in ("对错", "正确错误", "tf", "是否", "√×", "正误"):
            return True
    return False


def infer_qtype(options: list[str] | None, answer: str = "") -> str:
    if is_judge_type("", options):
        return "judge"
    # 只有答案整体是字母串才算多选；否则英文填空答案（如 "Benzene"）里的
    # B/E 会被 letters_of 数成两个选项字母，误判成 multi
    if len(letters_of(answer)) > 1 and re.fullmatch(r"[A-Ha-h\s,，、；;]+", answer or ""):
        return "multi"
    if options and len(options) > 2:
        return "single"
    return "fill" if not options else "single"
