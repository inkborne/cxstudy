# -*- coding: utf-8 -*-
"""多账号并行同步：不同账号同时进行，同一账号内部顺序同步课程。"""

import threading
import time

from app.core import db
from app.core.repo import AccountRepo, CourseRepo
from app.engines import course as course_mod
from app.engines.course import sync_accounts_parallel


class _Session:
    def __init__(self, aid):
        self.account_id = aid
        self.closed = False

    def close(self):
        self.closed = True


def test_sync_accounts_parallel_runs_accounts_concurrently(tmp_path, monkeypatch):
    db.close_current()
    db.init_db(tmp_path / "multi_sync.db")
    accounts = []
    for i in (1, 2):
        aid = AccountRepo.upsert(uid=f"u{i}", state="online")
        CourseRepo.upsert(aid, f"c{i}", f"cl{i}", f"课程{i}")
        accounts.append(aid)
    lock = threading.Lock()
    state = {"active": 0, "peak": 0, "details": []}

    class FakeSync:
        def __init__(self, session):
            self.aid = session.account_id

        def sync_courses(self):
            with lock:
                state["active"] += 1
                state["peak"] = max(state["peak"], state["active"])
            time.sleep(0.3)
            with lock:
                state["active"] -= 1
            return []

        def sync_course_detail(self, ref):
            with lock:
                state["details"].append((self.aid, int(ref)))
            return {"ok": True, "tasks": 2, "chapters": 1}

    monkeypatch.setattr(course_mod, "CourseSync", FakeSync)
    monkeypatch.setattr(course_mod.account_manager, "worker_session",
                        lambda aid: _Session(int(aid)))
    res = sync_accounts_parallel(accounts, max_workers=2)
    assert res["accounts_count"] == 2
    assert res["courses_ok"] == 2 and res["tasks"] == 4
    assert state["peak"] >= 2
    assert {d[0] for d in state["details"]} == set(accounts)
    db.close_current()
