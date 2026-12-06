# -*- coding: utf-8 -*-
"""文本处理引擎单测：清洗、相似度、答案归一化、选项切分。"""

from __future__ import annotations

import pytest

from app.core import textutil as T


def test_strip_html_and_normalize():
    raw = '<p>第 1 题&nbsp;下列<strong>哪个</strong>是质点？</p>'
    clean = T.normalize(raw)
    assert clean == "下列哪个是质点"


def test_normalize_removes_punctuation_and_width():
    assert T.normalize("（单选）Ａ．力是矢量。") == "a力是矢量"


def test_split_options_inline():
    opts = T.split_options("A. 甲 B. 乙 C. 丙 D. 丁")
    assert len(opts) == 4
    assert T.strip_option_prefix(opts[1]) == "乙"


def test_split_options_newline():
    opts = T.split_options("A、甲\nB、乙\nC、丙")
    assert len(opts) == 3


def test_split_options_pipe():
    assert T.split_options("甲|乙|丙") == ["甲", "乙", "丙"]


def test_answer_and_options():
    assert T.letters_of("b,a，C") == "ABC"
    assert T.normalize_answer("A、B") == "AB"
    assert T.normalize_answer("正确") == "对"
    assert T.normalize_answer("×") == "错"


def test_answer_to_option_texts():
    options = ["A. 甲", "B. 乙", "C. 丙"]
    assert T.answer_to_option_texts("AC", options) == ["甲", "丙"]


def test_resolve_option_letters_by_text_for_shuffled_options():
    current = ["丙", "甲", "乙"]
    assert T.resolve_option_letters("丙", current, multi=False) == "A"
    assert T.resolve_option_letters("A,C", current, multi=True) == "AC"
    assert T.resolve_option_letters("D.延续型", ["甲", "乙", "丙"], multi=False) == ""


def test_similarity_ordering():
    a = "下列关于力的说法正确的是"
    assert T.similarity(a, a) == 1.0
    assert T.similarity(a, "下列关于力的说法正确") > 0.8
    assert T.similarity(a, "完全无关的一句话") < 0.4


def test_similarity_containment():
    assert T.similarity("牛顿第一定律", "牛顿第一定律的内容是什么") > 0.85


def test_infer_qtype():
    assert T.infer_qtype(["对", "错"]) == "judge"
    assert T.infer_qtype(["甲", "乙", "丙", "丁"], "A") == "single"
    assert T.infer_qtype(["甲", "乙", "丙", "丁"], "AB") == "multi"
    assert T.infer_qtype(None, "牛顿") == "fill"


@pytest.mark.parametrize("raw,expect", [
    ("第 2 题  速度是矢量", "速度是矢量"),
    ("【单选题】速度是矢量（2分）", "速度是矢量"),
])
def test_noise_words(raw, expect):
    assert T.normalize(raw) == expect
