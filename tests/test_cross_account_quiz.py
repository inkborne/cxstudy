# -*- coding: utf-8 -*-
"""跨账号测验防重复提交隔离，以及旧版假“已提交”标记复核。"""

from app.core import db
from app.core.repo import AccountRepo, ChapterRepo, CourseRepo, TaskRepo
from app.engines.chaoxing_api import ChaoxingAPI
from app.engines.study import StudyEngine, _QUIZ_SUBMITTED_SENTINEL


class _Api:
    def __init__(self, tasks=None, progress=None):
        self.tasks = tasks or []
        self.progress = progress or {"ok": True, "done": 0, "total": 1, "pending_by_kid": {"k1": 1}}

    def get_cards(self, *_a, **_k):
        return {"ok": True, "tasks": self.tasks}

    def get_server_progress(self, *_a, **_k):
        return self.progress

    task_completion = staticmethod(ChaoxingAPI.task_completion)


class _Session:
    def __init__(self, aid, api):
        self.account_id = aid
        self.api = api
        self.uid = "u"


def _seed(tmp_path):
    db.close_current()
    db.init_db(tmp_path / "quiz_scope.db")
    a = AccountRepo.upsert(uid="acc-a")
    b = AccountRepo.upsert(uid="acc-b")
    ca = CourseRepo.upsert(a, "c1", "cl1", "课程")
    cb = CourseRepo.upsert(b, "c1", "cl1", "课程")
    cha = ChapterRepo.upsert(ca, "k1", "k1", "章节", 0)
    chb = ChapterRepo.upsert(cb, "k1", "k1", "章节", 0)
    ta = TaskRepo.upsert(ca, cha, {"task_key": "q1", "task_type": "quiz", "title": "习题",
                                   "knowledge_id": "k1", "extra": {"workid": "shared-work"}})
    tb = TaskRepo.upsert(cb, chb, {"task_key": "q1", "task_type": "quiz", "title": "习题",
                                   "knowledge_id": "k1", "extra": {"workid": "shared-work"}})
    TaskRepo.set_status(ta, "done")
    return a, b, ca, cb, ta, tb


def test_other_account_submission_is_not_treated_as_mine(tmp_path):
    a, b, ca, cb, ta, tb = _seed(tmp_path)
    sess = _Session(b, _Api(tasks=[]))
    eng = StudyEngine(sess, config={"answer.ai_correct": "0"})
    assert eng._quiz_looks_submitted(CourseRepo.get(cb), TaskRepo.get(tb)) is False


def test_sentinel_false_done_is_requeued_for_recheck(tmp_path):
    a, b, ca, cb, ta, tb = _seed(tmp_path)
    TaskRepo.set_status(tb, "done", _QUIZ_SUBMITTED_SENTINEL)
    remote = {"task_key": "q1", "task_type": "quiz", "filed": False,
              "extra": {"quiz_filed": False}}
    sess = _Session(b, _Api(tasks=[remote]))
    eng = StudyEngine(sess, config={"answer.ai_correct": "0"})
    out = eng._precheck(CourseRepo.get(cb))
    assert tb in out["pending_task_ids"]
    assert TaskRepo.get(tb)["status"] == "pending"
    # 另一个账号真正完成的记录不受影响
    assert TaskRepo.get(ta)["status"] == "done"
    db.close_current()
