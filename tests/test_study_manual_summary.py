# -*- coding: utf-8 -*-
"""刷课任务分类与课程小结：H5 动画 / 课程活动 / 上传视频 → 需人工直接跳过；媒体断流快速失败；课程结束输出跳过/失败原因汇总。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.core import db
from app.core.repo import AccountRepo, CourseRepo, TaskRepo
from app.engines.study import PauseGate, StudyEngine, TaskFailed, _manual_skip_reason


def _task(task_type="unknown", title="任务", **extra):
    return {"id": 1, "task_type": task_type, "title": title, "extra": extra,
            "job_id": "", "knowledge_id": "k1", "chapter_ref": None}


def test_manual_skip_reason_classification():
    # H5 交互动画 / zip 动画 → 需人工
    assert "H5交互动画" in _manual_skip_reason(_task("unknown", "原子吸收光谱仪-H5交互动画V4.zip"))
    assert "H5交互动画" in _manual_skip_reason(_task("document", "氮吹浓缩交互动画V4.1.zip"))
    # 课程活动 / 思考题 / 讨论（unknown）
    for title in ("举例说明你熟悉的昆虫的生殖方式、变态类型", "思考：仔细查看图片中的展翅标本，有何不同",
                  "潜叶蝇类害虫有哪些种类？", "任务点e4f08b7443ab0b1214d0df6c39003121"):
        reason = _manual_skip_reason(_task("unknown", title))
        assert reason.startswith("需人工处理：课程活动"), (title, reason)
    # 需拍摄/上传视频的作业（video 类型，但页面没有可播放源）
    reason = _manual_skip_reason(_task("video", "请各组将标本的采集、制作拍摄成小视频"))
    assert "需人工处理" in reason and "拍摄/上传视频" in reason
    # 问卷/表单仍可自动处理，不跳过
    assert _manual_skip_reason(_task("unknown", "课程调查问卷", module="insertvote")) == ""
    assert _manual_skip_reason(_task("unknown", "教学反馈表单")) == ""
    # 其它可自动类型（视频/文档/测验/作业/阅读）不误伤
    for ttype, title in (("video", "普通教学视频.mp4"), ("document", "课件.pdf"), ("ppt", "第1章.pptx"),
                         ("quiz", "单元测试（1）"), ("homework", "作业"), ("read", "电子书")):
        assert _manual_skip_reason(_task(ttype, title)) == "", (ttype, title)


def _mk_engine(tmp_path):
    db.close_current()
    db.init_db(tmp_path / "summary.db")
    aid = AccountRepo.upsert(uid="u-sum", phone="1", extra={"name": "示例同学"})
    cref = CourseRepo.upsert(aid, "c1", "cl1", "示例课程")
    engine = StudyEngine.__new__(StudyEngine)
    noted: list[str] = []
    engine.session = SimpleNamespace(account_id=aid, fail_streak=0,
                                     note_failure=lambda msg: noted.append(msg),
                                     reset_failures=lambda: None)
    engine.retry_times = 3
    engine.config = {}
    engine.gate = PauseGate()
    engine._emit_task = lambda *a, **k: None
    engine.verify_on_complete = False
    engine.verify_course = lambda *a, **k: None
    engine._refresh_course_counts = lambda *a, **k: None
    engine._verify_chapter = lambda *a, **k: None
    engine._noted = noted
    return engine, aid, cref


def test_dispatch_marks_h5_and_activity_as_skipped_without_retry(tmp_path):
    engine, aid, cref = _mk_engine(tmp_path)
    try:
        # 课程活动/思考题：直接 skipped，原因写明需人工
        tid = TaskRepo.upsert(cref, None, {"task_key": "k-act", "task_type": "unknown",
                                           "title": "潜叶蝇类害虫有哪些种类？", "extra": {"module": "inserthtml"}})
        task = TaskRepo.get(tid)
        ok, err = engine.run_task(task, CourseRepo.get(cref))
        assert ok is False and err == "skipped"
        row = TaskRepo.get(tid)
        assert row["status"] == "skipped" and "需人工处理：课程活动" in row["last_error"]
        assert engine._noted == []                       # 不计失败/熔断
        # H5 交互动画同样直接 skipped，不进入页面重试循环
        tid2 = TaskRepo.upsert(cref, None, {"task_key": "k-h5", "task_type": "unknown",
                                            "title": "原子吸收光谱仪-H5交互动画V4.zip", "extra": {}})
        ok2, err2 = engine.run_task(TaskRepo.get(tid2), CourseRepo.get(cref))
        assert err2 == "skipped" and "H5交互动画" in TaskRepo.get(tid2)["last_error"]
    finally:
        db.close_current()


def test_page_manual_reason_and_media_stall_fail_fast(tmp_path):
    engine, aid, cref = _mk_engine(tmp_path)
    try:
        # 页面回传「无视频源 / 需上传视频作业」→ skipped，仅执行 1 次（不再重试 4 次）
        tid = TaskRepo.upsert(cref, None, {"task_key": "k-up", "task_type": "video",
                                           "title": "某视频任务", "extra": {}})
        calls = []

        def page_no_source(course, task):
            calls.append("x")
            task["_manual_reason"] = "需人工处理：页面没有可播放的视频源（疑似需拍摄/上传视频的作业）"
            return False

        engine.page_executor = page_no_source
        ok, err = engine.run_task(TaskRepo.get(tid), CourseRepo.get(cref))
        assert err == "skipped" and len(calls) == 1
        assert "没有可播放的视频源" in TaskRepo.get(tid)["last_error"]
        assert engine._noted == []

        # 视频播放停滞（FFmpeg data source error）→ nonretry 快速 FAILED，不再同一位置重试 4 次
        tid2 = TaskRepo.upsert(cref, None, {"task_key": "k-stall", "task_type": "video",
                                            "title": "完整版丨某视频.mp4", "extra": {}})
        calls2 = []

        def page_stall(course, task):
            calls2.append("x")
            task["_media_stall"] = ("视频播放停滞在 378/1578s 超过 90 秒，媒体错误：PipelineStatus::"
                                   "PIPELINE_ERROR_READ: FFmpegDemuxer: data source error（建议换网络或稍后再试；本轮不再重试）")
            return False

        engine.page_executor = page_stall
        ok2, err2 = engine.run_task(TaskRepo.get(tid2), CourseRepo.get(cref))
        assert ok2 is False and len(calls2) == 1
        row2 = TaskRepo.get(tid2)
        assert row2["status"] == "failed"
        assert "播放停滞在 378/1578s" in row2["last_error"] and "FFmpegDemuxer" in row2["last_error"]
    finally:
        db.close_current()


def test_course_summary_lists_skipped_and_failed_reasons(tmp_path):
    engine, aid, cref = _mk_engine(tmp_path)
    try:
        engine._emit_course_summary(
            {"id": cref, "name": "植物虫害识别及绿色防治"},
            {"total": 15, "done": 0, "failed": 1, "skipped": 3},
            skipped_items=[("举例说明你熟悉的昆虫的生殖方式、变态类型", "需人工处理：课程活动/讨论/思考题类任务，程序不支持自动作答/提交，请在学习通页面完成"),
                           ("原子吸收光谱仪-H5交互动画V4.zip", "需人工处理：H5交互动画（.zip），程序不支持自动操作交互动画，请在学习通页面手动点完"),
                           ("说一说作业体会", "非测验任务（缺少 workid），不点作业卡")],
            failed_items=[("完整版丨网红教师带你认识不一样的马克思.mp4", "视频播放停滞在 378/1578s 超过 90 秒，媒体错误：FFmpegDemuxer: data source error")],
            unprocessed=11,
        )
        row = db.query_one("SELECT level, module, account_id, message FROM run_log WHERE module='study' ORDER BY id DESC LIMIT 1")
        msg = row["message"]
        assert row["level"] == "WARN" and row["account_id"] == aid
        assert msg.startswith("课程小结《植物虫害识别及绿色防治》：待办 15 / 完成 0 / 失败 1 / 跳过 3")
        assert "跳过 3 个任务点" in msg and "失败 1 个任务点" in msg
        assert "1. 举例说明你熟悉的昆虫的生殖方式、变态类型 —— 需人工处理：课程活动" in msg
        assert "2. 原子吸收光谱仪-H5交互动画V4.zip —— 需人工处理：H5交互动画" in msg
        assert "3. 说一说作业体会 —— 非测验任务（缺少 workid）" in msg
        assert "1. 完整版丨网红教师带你认识不一样的马克思.mp4 —— 视频播放停滞在 378/1578s" in msg
        assert "本轮中止：剩余 11 个待完成任务点未执行" in msg
        # 无跳过/失败时输出 INFO 小结
        engine._emit_course_summary({"id": cref, "name": "全部完成课"},
                                    {"total": 5, "done": 5, "failed": 0, "skipped": 0}, [], [], 0)
        row2 = db.query_one("SELECT level, message FROM run_log WHERE module='study' ORDER BY id DESC LIMIT 1")
        assert row2["level"] == "INFO" and "课程小结《全部完成课》" in row2["message"] and "无跳过/失败任务点" in row2["message"]
    finally:
        db.close_current()
