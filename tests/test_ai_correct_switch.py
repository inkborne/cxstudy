# -*- coding: utf-8 -*-
"""AI 纠错开关：默认关闭，只有显式开启才调用 AI 还原文本。"""

from app.constants import DEFAULT_CONFIG
from app.engines.quiz import QuizSolver


def test_ai_correct_switch_defaults_off():
    assert DEFAULT_CONFIG["answer.ai_correct"] == "0"


def test_ai_correct_switch_truthy_values():
    off = QuizSolver(None, config={"answer.ai_correct": "0"})
    assert off._ai_correct_enabled() is False
    # 缺省字段也视为关闭
    assert QuizSolver(None, config={})._ai_correct_enabled() is False
    for value in ("1", "true", "TRUE", "yes", "on"):
        on = QuizSolver(None, config={"answer.ai_correct": value})
        assert on._ai_correct_enabled() is True
