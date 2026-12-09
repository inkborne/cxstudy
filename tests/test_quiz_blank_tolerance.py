# -*- coding: utf-8 -*-
"""留空容忍度 + 答题来源降级链。"""

from __future__ import annotations

import pytest

from app.engines.answer import answer_source_order
from app.engines.quiz import SOURCE_LABELS, allowed_missing


def test_source_chain_falls_back_from_online_to_daxue():
    """在线接口没答出时必须能降级到大学搜题酱，且日志里分得清是哪一个。"""
    order = answer_source_order({
        "answer.use_local": "1",
        "answer.use_online": "1",
        "answer.use_daxuesoutijiang": "1",
        "answer.use_ai": "0",
    })
    assert order == ["local", "online", "daxue"]
    assert order.index("daxue") > order.index("online")   # 在线在前，大学搜题酱兜底
    assert SOURCE_LABELS["daxue"] == "大学搜题酱"
    assert SOURCE_LABELS["online"] == "在线接口"


@pytest.mark.parametrize("total,expect", [
    (17, 1), (20, 1), (40, 2), (100, 5), (5, 1), (1, 1),
])
def test_allowed_missing_at_least_one(total, expect):
    """至少允许留空 1 题：17 题答 16 题（94.1%）不应该整卷拒交。"""
    assert allowed_missing(total) == expect


def test_allowed_missing_unsupported_papers_are_permissive():
    """含上传/作图题的卷子放宽到「只要答出一题就交」。"""
    assert allowed_missing(17, "unsupported") >= 17


def test_seventeen_with_sixteen_answered_is_accepted():
    """复现用户日志：17 题、16 题有答案 → 缺口 1 ≤ 允许 1 → 应照常提交。"""
    total, answered = 17, 16
    missing = total - answered
    assert missing <= allowed_missing(total)
    # 旧逻辑 16/17 = 94.1% < 95% 会拒交，这里显式对比
    assert answered / total < 0.95
