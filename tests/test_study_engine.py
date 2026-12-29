# -*- coding: utf-8 -*-
"""刷课引擎单测：用假 API 驱动真实逻辑，验证节奏、断点、降级。

不触网、不启 Qt：StudyEngine 只依赖 session.api 的四个方法。
"""

from __future__ import annotations

import pytest

from app.core import db
from app.core.repo import AccountRepo, CourseRepo, SnapshotRepo, TaskRepo
from app.engines.chaoxing_api import ChaoxingAPI
from app.engines.study import (
    IdentityVerificationRequired,
    NeedPageFallback,
    PauseGate,
    StudyEngine,
    TaskAborted,
    TaskFailed,
    _chapter_order,
    _media_passed,
)


class FakeResult:
    def __init__(self, ok=True, status=200, text="true", data=None, error=""):
        self.ok = ok
        self.status = status
        self.text = text
        self.json = data
        self.error = error

    def __bool__(self):
        return self.ok


def test_chapter_zero_is_not_treated_as_missing():
    assert _chapter_order(0) == 0
    assert _chapter_order("0") == 0
    assert _chapter_order(None) == 999


def test_chapter_plan_keeps_first_node_at_top(monkeypatch):
    lines = []
    monkeypatch.setattr(
        "app.engines.study.emit_log",
        lambda _level, _module, message, _acc=None: lines.append(message),
    )
    engine = StudyEngine.__new__(StudyEngine)
    engine.session = FakeSession()
    tasks = [
        {
            "chapter_ref": 2, "chapter_name": "second", "chapter_idx": 1,
            "task_type": "video", "status": "pending",
            "knowledge_id": "k1",
        },
        {
            "chapter_ref": 1, "chapter_name": "first", "chapter_idx": 0,
            "task_type": "video", "status": "pending", "knowledge_id": "k0",
        },
    ]
    engine._print_chapter_plan({"name": "course"}, tasks, {})
    first = next(i for i, line in enumerate(lines) if "first" in line)
    second = next(i for i, line in enumerate(lines) if "second" in line)
    assert first < second
    assert "999." not in lines[first]
    assert " 1. first" in lines[first]
    assert " 2. second" in lines[second]


class FakeAPI:
    user_id_value = "999"

    def __init__(self, fail_first: int = 0):
        self.media_calls: list[dict] = []
        self.fail_first = fail_first
        self.cards_calls = 0
        self.remote_complete = True

    def user_id(self):
        return self.user_id_value

    def report_media(self, **kw):
        self.media_calls.append(kw)
        if self.fail_first > 0:
            self.fail_first -= 1
            return FakeResult(ok=False, status=500, text="err")
        return FakeResult(ok=True, data={"isPassed": True})

    def report_doc_read(self, **kw):
        return FakeResult(ok=True)

    def get_cards(self, *a, **kw):
        self.cards_calls += 1
        return {
            "ok": True,
            "tasks": [{
                "task_key": "job1_video",
                "task_type": "video",
                "job_id": "j1",
                "knowledge_id": "k1",
                "filed": self.remote_complete,
            }],
        }

    @staticmethod
    def task_completion(remote):
        return ChaoxingAPI.task_completion(remote)

    def get_work_questions(self, **kw):
        return {"ok": False, "questions": []}

    def submit_work(self, **kw):
        return FakeResult(ok=True)


class FakeSession:
    def __init__(self, api=None):
        self.account_id = 1
        self.uid = "u1"
        self.api = api or FakeAPI()
        self.fail_streak = 0
        self.states: list[str] = []

    def set_state(self, state, note=None):
        self.states.append(state)

    def note_failure(self, msg=""):
        self.fail_streak += 1
        return self.fail_streak

    def reset_failures(self):
        self.fail_streak = 0


CFG = {
    "study.video_interval": "0.05",
    "study.jitter_ratio": "0",
    "study.retry_times": "1",
    "study.fuse_failures": "5",
    "study.verify_on_complete": "0",
    "study.confirm_timeout": "0",
    "answer.mode": "local",
    "answer.bank_threshold": "0.86",
    "answer.min_delay": "0",
    "answer.max_delay": "0",
}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db.close_current()
    db.init_db(tmp_path / "s.db")
    aid = AccountRepo.upsert("u1", cookies={})
    cref = CourseRepo.upsert(aid, "c1", "cl1", "物理")
    tid = TaskRepo.upsert(cref, None, {
        "task_key": "job1_video", "task_type": "video", "title": "1.1 视频",
        "object_id": "o1", "job_id": "j1", "knowledge_id": "k1", "duration": 8,
        "extra": {"dtoken": "dt", "clipid": "0", "userid": "999"},
    })
    # 让节奏确定：random.uniform 恒返回 0
    monkeypatch.setattr("app.engines.study.random.uniform", lambda a, b: 0.0)
    yield aid, cref, tid
    db.close_current()


def test_video_reports_until_duration(env):
    _aid, cref, tid = env
    session = FakeSession()
    engine = StudyEngine(session, config=CFG, gate=PauseGate())
    course = CourseRepo.get(cref)
    ok, err = engine.run_task(TaskRepo.get(tid), course)
    assert ok, err
    calls = session.api.media_calls
    assert len(calls) == 8                      # 每秒 1 次，共 8 秒
    assert calls[-1]["playing_time"] == 8.0
    # 上报参数齐全（学习通签名依赖这些字段）
    for key in ("clazz_id", "course_id", "object_id", "job_id", "duration"):
        assert key in calls[0]
    assert SnapshotRepo.get(tid) is None        # 完成后清除断点
    assert TaskRepo.get(tid)["status"] == "done"


def test_resume_from_checkpoint(env):
    _aid, cref, tid = env
    SnapshotRepo.upsert(tid, 6.0, "playingTime=6000", "running")
    session = FakeSession()
    engine = StudyEngine(session, config=CFG, gate=PauseGate())
    engine.run_task(TaskRepo.get(tid), CourseRepo.get(cref))
    assert session.api.media_calls[0]["playing_time"] == 7.0   # 从 6s 接着走
    assert len(session.api.media_calls) == 2


def test_pause_gate_blocks_and_stop_aborts(env):
    _aid, cref, tid = env
    session = FakeSession()
    gate = PauseGate()
    engine = StudyEngine(session, config=CFG, gate=gate)
    gate.stop()
    ok, err = engine.run_task(TaskRepo.get(tid), CourseRepo.get(cref))
    assert not ok and err == "aborted"
    assert TaskRepo.get(tid)["status"] == "pending"


def test_identity_verification_stops_course_without_failure(env):
    _aid, cref, tid = env
    session = FakeSession()
    engine = StudyEngine(session, config=CFG, gate=PauseGate())

    def require_face(_task, _course):
        raise IdentityVerificationRequired("需要人脸采集")

    engine._dispatch = require_face
    ok, err = engine.run_task(TaskRepo.get(tid), CourseRepo.get(cref))

    assert not ok
    assert err == "aborted"
    assert TaskRepo.get(tid)["status"] == "pending"
    assert session.fail_streak == 0


def test_media_failure_needs_page_fallback(env):
    _aid, cref, tid = env
    session = FakeSession(FakeAPI(fail_first=99))
    cfg = {**CFG, "study.retry_times": "0"}
    engine = StudyEngine(session, config=cfg, gate=PauseGate())
    ok, err = engine.run_task(TaskRepo.get(tid), CourseRepo.get(cref))
    assert not ok
    assert TaskRepo.get(tid)["status"] == "failed"
    assert "页面" in (TaskRepo.get(tid)["last_error"] or "") or err


def test_page_executor_used_on_fallback(env):
    _aid, cref, tid = env
    session = FakeSession(FakeAPI(fail_first=99))
    calls = []

    def fake_page(course, task):
        calls.append(task["task_key"])
        return True

    engine = StudyEngine(session, config=CFG, gate=PauseGate(), page_executor=fake_page)
    ok, err = engine.run_task(TaskRepo.get(tid), CourseRepo.get(cref))
    assert ok, err
    assert calls == ["job1_video"]
    assert TaskRepo.get(tid)["status"] == "done"


def test_remote_not_completed_is_not_marked_done(env):
    _aid, cref, tid = env
    session = FakeSession()
    session.api.remote_complete = False
    cfg = {**CFG, "study.retry_times": "0"}
    engine = StudyEngine(session, config=cfg, gate=PauseGate())
    ok, err = engine.run_task(TaskRepo.get(tid), CourseRepo.get(cref))
    assert not ok
    assert "remote_not_confirmed" in err
    assert TaskRepo.get(tid)["status"] == "failed"


def test_remote_unknown_is_not_marked_done(env):
    _aid, cref, tid = env
    session = FakeSession()

    def unknown_cards(*_a, **_kw):
        return {"ok": True, "tasks": [{
            "task_key": "job1_video", "job_id": "j1", "knowledge_id": "k1",
            "extra": {},
        }]}

    session.api.get_cards = unknown_cards
    cfg = {**CFG, "study.retry_times": "0"}
    engine = StudyEngine(session, config=cfg, gate=PauseGate())
    ok, err = engine.run_task(TaskRepo.get(tid), CourseRepo.get(cref))
    assert not ok
    assert "remote_unknown" in err
    assert TaskRepo.get(tid)["status"] == "failed"


def test_chapter_progress_confirms_stale_document_card(env):
    _aid, cref, tid = env
    session = FakeSession()
    session.api.remote_complete = False
    session.api.get_server_progress = lambda *_a, **_kw: {
        "ok": True,
        "done": 1,
        "total": 1,
        "pending_by_kid": {"k1": 0},
    }
    engine = StudyEngine(session, config={**CFG, "study.retry_times": "0"},
                         gate=PauseGate())
    ok, err = engine.run_task(TaskRepo.get(tid), CourseRepo.get(cref))
    assert ok, err
    assert TaskRepo.get(tid)["status"] == "done"


def test_remote_confirmation_waits_for_async_update(env):
    _aid, cref, tid = env
    session = FakeSession()
    calls = 0

    def delayed_cards(*_a, **_kw):
        nonlocal calls
        calls += 1
        return {"ok": True, "tasks": [{
            "task_key": "job1_video", "job_id": "j1", "knowledge_id": "k1",
            "filed": calls >= 2,
        }]}

    session.api.get_cards = delayed_cards
    cfg = {**CFG, "study.confirm_timeout": "0.2"}
    engine = StudyEngine(session, config=cfg, gate=PauseGate())
    assert engine._confirm_remote_settled(
        TaskRepo.get(tid), CourseRepo.get(cref)) is True
    assert calls >= 2


def test_media_passed_parsing():
    assert _media_passed(FakeResult(ok=True, text="true"))
    assert _media_passed(FakeResult(ok=True, text="", data={"isPassed": True}))
    assert not _media_passed(FakeResult(ok=False, status=403, text="forbidden"))


def test_quiz_does_not_submit_when_auto_submit_disabled(env):
    _aid, cref, _tid = env
    session = FakeSession()
    cfg = {**CFG, "answer.auto_submit": "0"}
    engine = StudyEngine(session, config=cfg, gate=PauseGate())
    with pytest.raises(TaskFailed, match="skipped:自动提交已关闭"):
        engine._do_quiz(
            {"task_type": "quiz", "title": "测验", "extra": {"workid": "w1"}},
            CourseRepo.get(cref),
        )


def test_quiz_browser_skip_does_not_fall_through_to_submit(env, monkeypatch):
    _aid, cref, _tid = env

    class FakeQuizSolver:
        def __init__(self, *_args, **_kwargs):
            pass

        def solve(self, _course, _task):
            return {"ok": False, "skipped": True, "detail": "已提交"}

    monkeypatch.setattr("app.engines.quiz.QuizSolver", FakeQuizSolver)
    session = FakeSession()
    submitted = []
    session.api.submit_work = lambda **kw: submitted.append(kw)
    engine = StudyEngine(session, config=CFG, gate=PauseGate())
    with pytest.raises(TaskFailed, match="skipped:已提交"):
        engine._do_quiz(
            {"title": "测验", "knowledge_id": "k1",
             "extra": {"workid": "w1"}},
            CourseRepo.get(cref),
        )
    assert submitted == []


def test_precheck_failure_returns_failed_course(env):
    _aid, cref, _tid = env
    session = FakeSession()

    def unavailable(*_args, **_kwargs):
        raise RuntimeError("network down")

    session.api.get_server_progress = unavailable
    engine = StudyEngine(session, config=CFG, gate=PauseGate())
    result = engine.run_course(cref)
    assert result["ok"] is False
    assert "进度查询失败" in result["error"]


def test_run_course_with_normal_pending_queue_reaches_summary(env, monkeypatch):
    """正常预检路径必须能初始化统计并走到课程小结，不能被局部变量错误中断。"""
    _aid, cref, _tid = env
    session = FakeSession()
    engine = StudyEngine(session, config=CFG, gate=PauseGate())
    engine._precheck = lambda _course: {
        "pending_task_ids": set(),
        "pending_by_kid": {},
        "done": 0,
        "total": 0,
    }
    engine._refresh_course_counts = lambda _ref: None
    monkeypatch.setattr("app.engines.study.emit_log", lambda *_a, **_k: None)

    result = engine.run_course(cref)

    assert result["ok"] is True
    assert result["total"] == 0
    assert result["type_counts"] == {}
    assert result["done_type_counts"] == {}


def test_document_false_success_switches_to_page_fallback(env):
    _aid, cref, _tid = env
    session = FakeSession()
    session.api.report_doc_read = lambda **_kw: FakeResult(
        ok=True, text='{"msg":"考核点已经完成","status":true}')
    engine = StudyEngine(session, config=CFG, gate=PauseGate())
    engine._confirm_remote_settled = lambda *_a, **_kw: False
    task = {
        "id": 99,
        "task_type": "document",
        "title": "讲课(车).ppt",
        "knowledge_id": "k1",
        "job_id": "j1",
        "extra": {"jtoken": "token"},
    }
    with pytest.raises(NeedPageFallback, match="服务端未确认"):
        engine._do_doc(task, CourseRepo.get(cref))


def test_non_job_document_skips_reporting(env):
    _aid, cref, _tid = env
    session = FakeSession()

    def unexpected_report(**_kw):
        raise AssertionError("非任务点文档不应调用上报接口")

    session.api.report_doc_read = unexpected_report
    session.api.get_cards = lambda *_a, **_kw: {
        "ok": True,
        "tasks": [{
            "task_key": "j1_document",
            "task_type": "document",
            "job_id": "j1",
            "knowledge_id": "k1",
            "has_job": False,
            "filed": False,
            "extra": {"jtoken": "token"},
        }],
    }
    engine = StudyEngine(session, config=CFG, gate=PauseGate())
    task = {
        "id": 100,
        "task_type": "document",
        "task_key": "j1_document",
        "title": "讲课(车).ppt",
        "knowledge_id": "k1",
        "job_id": "j1",
        "extra": {"jtoken": "token"},
    }
    # 非任务点文档：不上报，但必须**按终态跳过**而不是「正常返回」。
    # 正常返回会让 run_task 去服务端校验完成度 → 永远 remote_not_confirmed → 假失败。
    import pytest

    from app.engines.study import TaskFailed

    with pytest.raises(TaskFailed) as exc:
        engine._do_doc(task, CourseRepo.get(cref))
    assert "非任务点" in str(exc.value)


def test_document_page_fallback_propagates_to_verified_path(env):
    _aid, cref, _tid = env
    session = FakeSession()
    engine = StudyEngine(session, config=CFG, gate=PauseGate())
    task = {
        "id": 101,
        "task_type": "document",
        "title": "讲课(车).ppt",
        "knowledge_id": "k1",
        "job_id": "j1",
        "extra": {"jtoken": "token", "has_job": True},
    }
    engine._do_doc = lambda *_a, **_kw: (_ for _ in ()).throw(
        NeedPageFallback("接口返回成功但服务端未确认"))
    with pytest.raises(NeedPageFallback, match="服务端未确认"):
        engine._dispatch(task, CourseRepo.get(cref))


def test_insertbook_uses_document_api_before_reader_fallback(env):
    _aid, cref, _tid = env
    session = FakeSession()
    engine = StudyEngine(session, config=CFG, gate=PauseGate())
    task = {
        "id": 102,
        "task_type": "read",
        "title": "测试电子书",
        "knowledge_id": "k-book",
        "job_id": "bookjob",
        "extra": {
            "module": "insertbook",
            "raw_type": "insertbook",
            "jtoken": "book-token",
            "has_job": True,
        },
    }
    engine._do_doc = lambda *_a, **_kw: (_ for _ in ()).throw(
        NeedPageFallback("电子书接口未确认"))
    with pytest.raises(NeedPageFallback, match="电子书接口未确认"):
        engine._dispatch(task, CourseRepo.get(cref))


def test_insertbook_calls_book_api_not_document_api(env):
    _aid, cref, _tid = env
    session = FakeSession()
    calls = []
    session.api.report_book_read = lambda **kw: (
        calls.append(("book", kw))
        or FakeResult(ok=True, text='{"status":true}')
    )
    session.api.report_doc_read = lambda **kw: (
        calls.append(("doc", kw))
        or FakeResult(ok=True, text='{"status":true}')
    )
    engine = StudyEngine(session, config=CFG, gate=PauseGate())
    engine._confirm_remote_settled = lambda *_a, **_kw: True
    task = {
        "id": 103,
        "task_type": "read",
        "title": "测试电子书",
        "knowledge_id": "k-book",
        "job_id": "bookjob",
        "extra": {
            "module": "insertbook",
            "jtoken": "book-token",
            "has_job": True,
        },
    }

    engine._do_doc(task, CourseRepo.get(cref))

    assert calls and calls[0][0] == "book"
    assert calls[0][1]["job_id"] == "bookjob"
    assert calls[0][1]["jtoken"] == "book-token"


def test_document_page_true_is_not_done_without_remote_confirmation(env):
    _aid, cref, _tid = env
    session = FakeSession()
    session.api.remote_complete = False
    session.api.report_doc_read = lambda **_kw: FakeResult(
        ok=True, text='{"msg":"考核点已经完成","status":true}')
    page_calls = []
    did = TaskRepo.upsert(cref, None, {
        "task_key": "job1_document",
        "task_type": "document",
        "title": "讲课(车).ppt",
        "object_id": "o2",
        "job_id": "d1",
        "knowledge_id": "k1",
        "extra": {"jtoken": "token", "has_job": True},
    })

    def fake_page(course, task):
        page_calls.append(task["task_key"])
        return True

    engine = StudyEngine(
        session,
        config={**CFG, "study.retry_times": "0"},
        gate=PauseGate(),
        page_executor=fake_page,
    )
    ok, err = engine.run_task(TaskRepo.get(did), CourseRepo.get(cref))
    assert not ok
    assert "remote_not_confirmed" in err
    assert page_calls == ["job1_document"]
    assert TaskRepo.get(did)["status"] == "failed"


def test_chapter_plan_does_not_mark_all_green_when_server_has_pending(env, monkeypatch):
    _aid, cref, tid = env
    session = FakeSession()
    engine = StudyEngine(session, config=CFG, gate=PauseGate())
    logs = []
    monkeypatch.setattr(
        "app.engines.study.emit_log",
        lambda level, module, message, account_id=None: logs.append(message),
    )
    TaskRepo.set_status(tid, "done")
    engine._print_chapter_plan(
        CourseRepo.get(cref),
        TaskRepo.list_for_course(cref),
        {"k1": 2},
    )
    line = next(x for x in logs if "视频 1/1✓" in x)
    assert line.startswith(" →")
    assert "服务端待完成 2" in line


def test_precheck_resets_done_media_that_server_still_has_pending(env):
    _aid, cref, tid = env
    session = FakeSession()

    def cards(*_a, **_kw):
        return {
            "ok": True,
            "tasks": [{
                "task_key": "job1_video",
                "task_type": "video",
                "job_id": "j1",
                "knowledge_id": "k1",
                "filed": False,
                "has_job": True,
            }],
        }

    session.api.get_cards = cards
    session.api.get_server_progress = lambda *_a, **_kw: {
        "ok": True,
        "done": 0,
        "total": 1,
        "pending_by_kid": {"k1": 1},
    }
    TaskRepo.set_status(tid, "done")
    engine = StudyEngine(session, config=CFG, gate=PauseGate())
    result = engine._precheck(CourseRepo.get(cref))
    assert result["fixed"] == 1
    assert result["pending_task_ids"] == {tid}
    assert TaskRepo.get(tid)["status"] == "pending"
    assert "假完成" in TaskRepo.get(tid)["last_error"]


def test_precheck_keeps_non_job_document_done(env):
    _aid, cref, _tid = env
    session = FakeSession()
    did = TaskRepo.upsert(cref, None, {
        "task_key": "doc1_document",
        "task_type": "document",
        "title": "资料附件",
        "job_id": "d1",
        "knowledge_id": "k1",
        "extra": {"has_job": False},
    })
    TaskRepo.set_status(did, "done")
    session.api.get_cards = lambda *_a, **_kw: {
        "ok": True,
        "tasks": [{
            "task_key": "doc1_document",
            "task_type": "document",
            "job_id": "d1",
            "knowledge_id": "k1",
            "filed": False,
            "has_job": False,
        }],
    }
    session.api.get_server_progress = lambda *_a, **_kw: {
        "ok": True,
        "done": 0,
        "total": 1,
        "pending_by_kid": {"k1": 1},
    }
    engine = StudyEngine(session, config=CFG, gate=PauseGate())
    engine._precheck(CourseRepo.get(cref))
    assert TaskRepo.get(did)["status"] == "done"


def test_precheck_ignores_local_pending_when_server_is_complete(env):
    _aid, cref, tid = env
    session = FakeSession()
    session.api.get_cards = lambda *_a, **_kw: {
        "ok": True,
        "tasks": [{
            "task_key": "job1_video",
            "task_type": "video",
            "job_id": "j1",
            "knowledge_id": "k1",
            "filed": True,
            "has_job": True,
        }],
    }
    session.api.get_server_progress = lambda *_a, **_kw: {
        "ok": True,
        "done": 1,
        "total": 1,
        "pending_by_kid": {"k1": 0},
    }
    TaskRepo.set_status(tid, "pending")
    engine = StudyEngine(session, config=CFG, gate=PauseGate())
    result = engine._precheck(CourseRepo.get(cref))
    assert result["pending_task_ids"] == set()
    assert TaskRepo.get(tid)["status"] == "done"


def test_course_counts_are_refreshed_from_server(env):
    _aid, cref, _tid = env
    session = FakeSession()
    session.api.get_server_progress = lambda *_a, **_kw: {
        "ok": True, "done": 7, "total": 9,
    }
    engine = StudyEngine(session, config=CFG, gate=PauseGate())
    engine._refresh_course_counts(cref)
    course = CourseRepo.get(cref)
    assert course["done_points"] == 7
    assert course["total_points"] == 9
