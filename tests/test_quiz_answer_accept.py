# -*- coding: utf-8 -*-
"""答案先校验再收下 / 题型判定不能误杀论述题。"""

from __future__ import annotations

from app.engines.quiz import QuizSolver


def test_accept_answer_rejects_unmappable_choice_answer():
    """题库答案映射不上本题选项时必须丢弃，交给下一个来源。

    历史故障：题库命中的是简答长文本 / 填空 `A # B` 格式，被原样收下，
    提交时整卷报「答案无法映射到选项」→ 一道都不交。
    """
    q = {"qid": "1", "type": 0, "options": {"A": "甲甲", "B": "乙乙"}}
    assert QuizSolver._accept_answer(q, "0 # 0 # 断开 # 断开") == ""
    assert QuizSolver._accept_answer(q, "完全无关的一段话") == ""
    assert QuizSolver._accept_answer(q, "B") == "B"
    assert QuizSolver._accept_answer(q, "乙乙") == "B"


def test_accept_answer_multi_and_judge():
    qm = {"qid": "2", "type": 1,
          "options": {"A": "甲", "B": "乙", "C": "丙"}}
    assert QuizSolver._accept_answer(qm, "A、C") == "AC"
    assert QuizSolver._accept_answer(qm, "") == ""
    qj = {"qid": "3", "type": 3, "options": {"A": "对", "B": "错"}}
    assert QuizSolver._accept_answer(qj, "错") == "false"
    assert QuizSolver._accept_answer(qj, "对") == "true"
    assert QuizSolver._accept_answer(qj, "??") == ""


def test_work_kind_does_not_reject_essay_or_calc():
    """qtype 6=论述、7=计算，是可以用文字作答的，不能整卷判「不支持」。"""
    assert QuizSolver._work_kind('<div qtype="6"></div>') != "unsupported"
    assert QuizSolver._work_kind('<div qtype="7"></div>') != "unsupported"
    assert QuizSolver._work_kind('<div qtype="9"></div>') == "unsupported"
    assert QuizSolver._work_kind("请上传附件") == "unsupported"
    assert QuizSolver._work_kind("作图题：画出接线图") == "unsupported"
