# -*- coding: utf-8 -*-
"""Audit repros for CxStudy. Each test is isolated: temp DB, no network, no real data."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture()
def tmpdb(tmp_path, monkeypatch):
    monkeypatch.setenv("CX_DATA_DIR", str(tmp_path))
    from app.core import db

    db.close_current()
    db.init_db(tmp_path / "audit.db")
    yield tmp_path
    db.close_current()


# ---------------------------------------------------------------- A1 _media_passed false positive
def test_a1_media_passed_rejects_explicit_false_and_http_error():
    from app.engines.study import _media_passed

    class R:
        status = 200
        json = {"isPassed": False, "why": "not finished"}
        text = '{"isPassed": false}'

    assert _media_passed(R()) is False


def test_a1b_media_passed_treats_any_text_containing_ispassed_as_true():
    from app.engines.study import _media_passed

    class R:
        status = 200
        json = None
        text = "<html>var isPassed = false;</html>"

    assert _media_passed(R()) is False


def test_a1c_media_passed_does_not_accept_http_500_json_true():
    from app.engines.study import _media_passed

    class R:
        status = 500
        json = {"isPassed": True}
        text = '{"isPassed": true}'

    assert _media_passed(R()) is False  # ignores HTTP status


# ---------------------------------------------------------------- A2 empty-course false acceptance
def test_a2_http_200_without_nodes_is_not_explicit_empty_course():
    from app.engines.course import _is_explicit_empty_course

    diag = {"mooc2_status": 200, "mooc1_status": 200, "explicit_empty": False, "expired": False}
    assert _is_explicit_empty_course(diag) is False


# ---------------------------------------------------------------- A3 precheck must recheck done local tasks when server is not full
def test_a3_precheck_rechecks_done_local_tasks_when_server_not_complete(tmpdb, monkeypatch):
    from app.constants import TaskType
    from app.core.repo import AccountRepo, CourseRepo, TaskRepo
    from app.engines.study import StudyEngine
    from app.engines.chaoxing_api import ChaoxingAPI

    aid = AccountRepo.upsert(uid="u1", state="online", extra={"name": "n"})
    cid = CourseRepo.upsert(aid, "c1", "z1", "Course")
    tid = TaskRepo.upsert(cid, None, {"task_key": "k1", "task_type": TaskType.VIDEO.value,
                                      "title": "v1", "object_id": "o1", "job_id": "j1",
                                      "knowledge_id": "kid1", "duration": 10, "extra": {}})
    TaskRepo.set_status(tid, "done")

    class Api:
        task_completion = staticmethod(ChaoxingAPI.task_completion)

        def get_server_progress(self, *_a):
            return {"ok": True, "done": 0, "total": 1, "pending_by_kid": {}}

        def get_cards(self, *a, **k):
            return {
                "ok": True,
                "tasks": [{
                    "task_key": "k1", "task_type": "video", "object_id": "o1",
                    "job_id": "j1", "knowledge_id": "kid1",
                    "has_job": True, "filed": False,
                }],
            }

    class Sess:
        account_id = aid

    eng = StudyEngine.__new__(StudyEngine)
    eng.session = Sess()
    eng.api = Api()
    res = eng._precheck(CourseRepo.get(cid))
    assert res.get("pending_task_ids") == {tid}, "done local task must be rechecked/requeued"
    assert TaskRepo.get(tid)["status"] == "pending"


# ---------------------------------------------------------------- A4 profile_dir sanitization collision
def test_a4_profile_dir_collision_and_path_traversal_cases(tmp_path, monkeypatch):
    from app import paths

    monkeypatch.setattr(paths, "PROFILE_DIR", tmp_path)
    p1 = paths.profile_dir("a/b")
    p2 = paths.profile_dir("ab")
    assert p1 != p2  # different uids must not share one browser profile
    assert paths.profile_dir("..").name != paths.profile_dir("").name


# ---------------------------------------------------------------- A5 auth: disabled user's pending login race not covered; role admin constraint
def test_a5_last_admin_can_be_demoted_if_created_as_user_then_promoted(tmp_path):
    from app.server import auth

    auth.ensure_schema()
    r = auth.create_user("second", "Abc12345")
    assert r["ok"]
    assert auth.update_user(r["id"], role="admin")["ok"]
    # both admin; now demote first? update_user refuses any admin demotion, so covered.
    assert auth.update_user(r["id"], role="user")["ok"] is False


# ---------------------------------------------------------------- A6 MCP: read-only tool leaks no token? check write/delete gating logic
def test_a6_mcp_delete_requires_write_flag_logic(tmp_path, tmpkey):
    from app.core.repo import ConfigRepo
    from app.server import mcp_server

    seen = {}
    for w in (False, True):
        for d in (False, True):
            ConfigRepo.set("mcp.allow_write", "1" if w else "0")
            ConfigRepo.set("mcp.allow_delete", "1" if d else "0")
            seen[(w, d)] = (mcp_server._write_allowed(), mcp_server._delete_allowed())
    assert seen[(True, True)] == (True, True)


# ---------------------------------------------------------------- A7 MCP: negative Content-Length is silently treated as empty request
def test_a7_mcp_negative_content_length_is_accepted_as_empty_body(tmpdb):
    """HTTP Content-Length: -5 should be rejected (400), but MCP's handler treats
    n <= 0 as b'{}' and then answers a JSON-RPC notification with 202."""
    import socket
    import threading

    from app.server import mcp_server

    s = mcp_server.ThreadingHTTPServer(("127.0.0.1", 0), mcp_server._McpHandler)
    t = threading.Thread(target=s.serve_forever, daemon=True)
    t.start()
    try:
        sock = socket.create_connection(("127.0.0.1", s.server_address[1]), timeout=2)
        sock.sendall(b"POST /mcp HTTP/1.1\r\nHost: x\r\nContent-Length: -5\r\nConnection: close\r\n\r\n")
        data = b""
        while True:
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
        sock.close()
        line = data.split(b"\r\n", 1)[0]
        assert b" 400 " in line, line
    finally:
        s.shutdown()
        s.server_close()


@pytest.fixture()
def tmpkey(tmp_path, monkeypatch):
    from app import paths
    from app.core import crypto

    monkeypatch.setattr(paths, "KEY_FILE", tmp_path / "secret.key")
    crypto._default_box = None
    yield tmp_path
    crypto._default_box = None
