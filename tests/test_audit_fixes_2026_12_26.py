# -*- coding: utf-8 -*-
"""2026-12-26 审查缺陷修复回归：媒体判定/空课程/预检/MCP 边界/Profile 隔离。"""

from __future__ import annotations

import socket
import threading

import pytest

from app.core import db
from app.core.repo import AccountRepo, CourseRepo, ConfigRepo, TaskRepo


@pytest.fixture()
def tmpdb(tmp_path, monkeypatch):
    monkeypatch.setenv("CX_DATA_DIR", str(tmp_path))
    db.close_current()
    db.init_db(tmp_path / "fix.db")
    yield tmp_path
    db.close_current()


def _res(status=200, data=None, text="", ok=None):
    class R:
        pass

    r = R()
    r.status = status
    r.ok = (status < 400) if ok is None else ok
    r.json = data
    r.text = text
    return r


def test_media_passed_rejects_false_false_text_and_http_error():
    from app.engines.study import _media_passed

    assert _media_passed(_res(200, {"isPassed": True})) is True
    assert _media_passed(_res(200, data=None, text="true")) is True
    assert _media_passed(_res(200, {"isPassed": False})) is False
    assert _media_passed(_res(200, data=None, text='{"isPassed":false}')) is False
    assert _media_passed(_res(200, data=None, text="<script>isPassed=false</script>")) is False
    assert _media_passed(_res(500, {"isPassed": True})) is False


def test_blank_http_200_page_is_not_explicit_empty_course():
    from app.engines.course import _is_explicit_empty_course

    assert _is_explicit_empty_course(
        {"mooc2_status": 200, "mooc1_status": 200, "explicit_empty": False, "expired": False}
    ) is False
    assert _is_explicit_empty_course(
        {"mooc2_status": 200, "mooc1_status": 200, "explicit_empty": True, "expired": False}
    ) is True
    assert _is_explicit_empty_course({"explicit_empty": True, "expired": True}) is False


def test_all_card_fetch_failures_keep_course_counts(tmpdb, monkeypatch):
    from app.engines.account import AccountSession
    from app.engines.course import CourseSync

    aid = AccountRepo.upsert(uid="u1", state="online", extra={"name": "n"})
    cref = CourseRepo.upsert(aid, "c1", "z1", "C", status="running")
    CourseRepo.set_counts(cref, 5, 2, "running")
    sess = AccountSession(AccountRepo.get(aid))
    cs = CourseSync(sess)

    class Api:
        last_chapter_debug = {}

        def get_chapter_tree(self, *a):
            return [{"chapter_id": "ch1", "knowledge_id": "ch1", "name": "第一章", "idx": 0}]

        def get_cards(self, *a, **k):
            return {"ok": False, "tasks": [], "error": "HTTP 502", "truncated": True}

        def get_server_progress(self, *a, **k):
            return {"ok": False}

    sess.api = Api()
    cs.api = sess.api
    r = cs.sync_course_detail(cref)
    c = CourseRepo.get(cref)
    assert r["ok"] is False
    assert (c["total_points"], c["done_points"], c["status"]) == (5, 2, "running")


def test_precheck_requeues_done_local_video_when_pending_by_kid_empty(tmpdb):
    from app.constants import TaskType
    from app.engines.chaoxing_api import ChaoxingAPI
    from app.engines.study import StudyEngine

    aid = AccountRepo.upsert(uid="u1", state="online", extra={"name": "n"})
    cid = CourseRepo.upsert(aid, "c1", "z1", "Course")
    tid = TaskRepo.upsert(cid, None, {
        "task_key": "k1", "task_type": TaskType.VIDEO.value, "title": "v1",
        "object_id": "o1", "job_id": "j1", "knowledge_id": "kid1",
        "duration": 10, "extra": {},
    })
    TaskRepo.set_status(tid, "done")

    class Api:
        task_completion = staticmethod(ChaoxingAPI.task_completion)

        def get_server_progress(self, *a):
            return {"ok": True, "done": 0, "total": 1, "pending_by_kid": {}}

        def get_cards(self, *a, **k):
            return {"ok": True, "tasks": [{
                "task_key": "k1", "task_type": "video", "object_id": "o1",
                "job_id": "j1", "knowledge_id": "kid1", "has_job": True, "filed": False,
            }]}

    class Sess:
        account_id = aid

    eng = StudyEngine.__new__(StudyEngine)
    eng.session = Sess()
    eng.api = Api()
    res = eng._precheck(CourseRepo.get(cid))
    assert res["pending_task_ids"] == {tid}
    assert TaskRepo.get(tid)["status"] == "pending"


def test_profile_dir_unique_for_sanitized_uids(tmp_path, monkeypatch):
    from app import paths

    monkeypatch.setattr(paths, "PROFILE_DIR", tmp_path)
    p1 = paths.profile_dir("a/b")
    p2 = paths.profile_dir("ab")
    assert p1 != p2
    assert paths.profile_dir("..") != paths.profile_dir("")


def test_mcp_delete_requires_write_and_delete(tmpdb):
    from app.server import mcp_server

    srv = mcp_server.ThreadingHTTPServer(("127.0.0.1", 0), mcp_server._McpHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    port = srv.server_address[1]
    try:
        def call(write, delete):
            ConfigRepo.set("mcp.allow_write", write)
            ConfigRepo.set("mcp.allow_delete", delete)
            body = ('{"jsonrpc":"2.0","id":1,"method":"tools/call",'
                    '"params":{"name":"delete_logs","arguments":{"days":30}}}').encode()
            s = socket.create_connection(("127.0.0.1", port), timeout=3)
            s.sendall(b"POST /mcp HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
                      b"Content-Length: " + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body)
            data = b""
            while True:
                chunk = s.recv(4096)
                if not chunk:
                    break
                data += chunk
            s.close()
            return data

        assert b"write_disabled" in call("0", "1")
        assert b"delete_disabled" in call("1", "0")
        assert b"delete_disabled" not in call("1", "1") or b"\"ok\": true" in call("1", "1")

        # negative / oversized Content-Length 必须被拒绝
        for cl, code in ((b"-5", b" 400 "), (str(mcp_server.MAX_BODY_BYTES + 1).encode(), b" 413 ")):
            s = socket.create_connection(("127.0.0.1", port), timeout=3)
            s.sendall(b"POST /mcp HTTP/1.1\r\nHost: x\r\nContent-Length: " + cl +
                      b"\r\nConnection: close\r\n\r\n")
            line = s.recv(4096).split(b"\r\n", 1)[0]
            s.close()
            assert code in line, line
    finally:
        srv.shutdown()
        srv.server_close()
        ConfigRepo.set("mcp.allow_write", "0")
        ConfigRepo.set("mcp.allow_delete", "0")
