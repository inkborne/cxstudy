# -*- coding: utf-8 -*-
"""章节清单的汇总行要数「本轮真正要跑的任务」，不能拿本地残留记录冒充待办。"""

from __future__ import annotations


class _Session:
    account_id = 1
    uid = "u1"
    api = None


def _engine():
    from app.engines.study import PauseGate, StudyEngine

    return StudyEngine(_Session(), config={"study.video_interval": "30"}, gate=PauseGate())


def test_plan_summary_uses_real_queue_not_local_leftovers(monkeypatch):
    logs: list[str] = []
    monkeypatch.setattr(
        "app.engines.study.emit_log",
        lambda level, module, message, account_id=None: logs.append(message),
    )
    tasks = [
        {"chapter_ref": 1, "chapter_name": "c1", "chapter_idx": 0, "task_type": "quiz",
         "status": "pending", "knowledge_id": "k1", "title": "t1"},
        {"chapter_ref": 2, "chapter_name": "c2", "chapter_idx": 1, "task_type": "quiz",
         "status": "pending", "knowledge_id": "k2", "title": "t2"},
    ]
    queue = [tasks[0]]
    _engine()._print_chapter_plan(
        {"name": "x"}, tasks, {"k1": 0, "k2": 1}, queue_tasks=queue, server=(25, 26))

    summary = next(l for l in logs if "本轮待处理" in l)
    assert "本轮待处理 1 个任务" in summary
    assert "作答 1" in summary
    assert "服务端进度 25/26" in summary
    assert "服务端合计" not in summary
    assert "本地记录另有 1 个未标完成" in summary
    row_k1 = next(l for l in logs if "c1" in l)
    assert "服务端该章已通过" in row_k1


def test_plan_summary_old_call_keeps_legacy_wording(monkeypatch):
    logs: list[str] = []
    monkeypatch.setattr(
        "app.engines.study.emit_log",
        lambda level, module, message, account_id=None: logs.append(message),
    )
    tasks = [{"chapter_ref": 1, "chapter_name": "c1", "chapter_idx": 0, "task_type": "video",
              "status": "pending", "knowledge_id": "k1", "title": "v"}]
    _engine()._print_chapter_plan({"name": "x"}, tasks, {})
    assert any("本地待处理附件" in l for l in logs)
