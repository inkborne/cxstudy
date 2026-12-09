# -*- coding: utf-8 -*-
"""接口兜底链也必须走大学搜题酱（来源链新增 daxue 后不能静默跳过）。"""

from __future__ import annotations

import app.engines.answer as answer_module


def test_answer_engine_solve_handles_daxue_mode(monkeypatch):
    """只开大学搜题酱时，AnswerEngine.solve() 必须真的调用它。

    历史 bug：mode_order 里出现 "daxue"，但 solve() 只写了
    local/online/ai/page 四个分支，于是 "daxue" 被静默跳过，
    接口兜底链永远答不出题，日志还显示「答题来源：大学搜题酱」。
    """
    eng = answer_module.AnswerEngine({
        "answer.use_local": "0",
        "answer.use_online": "0",
        "answer.use_daxuesoutijiang": "1",
        "answer.use_ai": "0",
    })
    assert eng.mode_order == ["daxue"]
    calls = []

    def fake_daxue(stem, options=(), qtype=""):
        calls.append(stem)
        return answer_module.AnswerHit("A", source="daxuesoutijiang", score=0.9)

    monkeypatch.setattr(answer_module, "emit_log", lambda *a, **k: None)
    monkeypatch.setattr(eng, "solve_daxue", fake_daxue)
    hit = eng.solve("PLC的输入模块", [], "single")
    assert calls == ["PLC的输入模块"]
    assert hit is not None and hit.answer == "A"


def test_answer_engine_chain_order_is_local_online_daxue(monkeypatch):
    """默认开关下兜底链顺序：本地 → 在线接口 → 大学搜题酱。"""
    eng = answer_module.AnswerEngine({
        "answer.use_local": "1",
        "answer.use_online": "1",
        "answer.use_daxuesoutijiang": "1",
        "answer.use_ai": "0",
    })
    assert eng.mode_order == ["local", "online", "daxue"]
    seen = []
    monkeypatch.setattr(answer_module, "emit_log", lambda *a, **k: None)
    monkeypatch.setattr(eng, "solve_local", lambda *a, **k: seen.append("local"))
    monkeypatch.setattr(eng, "solve_online", lambda *a, **k: seen.append("online"))
    monkeypatch.setattr(
        eng, "solve_daxue",
        lambda *a, **k: (seen.append("daxue"),
                         answer_module.AnswerHit("B", source="daxuesoutijiang"))[1])
    hit = eng.solve("题干", [], "single")
    assert seen == ["local", "online", "daxue"]
    assert hit.answer == "B"
