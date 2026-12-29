# -*- coding: utf-8 -*-
"""数据层单测：建库、账号加解密、课程/任务 upsert、断点、题库。"""

from __future__ import annotations

import sqlite3

import pytest

from app.core import db
from app.core.crypto import CryptoBox
from app.core.repo import (
    AccountRepo,
    BankRepo,
    ChapterRepo,
    ConfigRepo,
    CourseRepo,
    LogRepo,
    SnapshotRepo,
    TaskRepo,
)


@pytest.fixture()
def tmpdb(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    db.close_current()
    db.init_db(path)
    yield path
    db.close_current()


def test_account_roundtrip(tmpdb):
    aid = AccountRepo.upsert("u1001", phone="138****0000", remark="测试号",
                             cookies={"_uid": "1001", "uf": "abc"}, state="online")
    assert aid > 0
    rec = AccountRepo.get(aid)
    assert rec["cookies"]["_uid"] == "1001"
    assert rec["state"] == "online"
    # 密文不是明文
    raw = db.query_one("SELECT cookie_enc FROM account WHERE id=?", (aid,))["cookie_enc"]
    assert raw.startswith("v1:")
    assert "1001" not in raw


def test_new_key_file_is_exactly_32_bytes(tmp_path):
    key_file = tmp_path / "secret.key"
    CryptoBox.load_or_create(key_file)
    assert len(key_file.read_bytes()) == 32


def test_account_upsert_idempotent(tmpdb):
    a1 = AccountRepo.upsert("u2", cookies={"a": "1"})
    a2 = AccountRepo.upsert("u2", cookies={"a": "2"})
    assert a1 == a2
    assert AccountRepo.get(a1)["cookies"]["a"] == "2"


def test_account_state_note_does_not_overwrite_remark(tmpdb):
    aid = AccountRepo.upsert("u2b", remark="我的账号", cookies={})
    AccountRepo.set_state(aid, "risk", "连续失败熔断")
    rec = AccountRepo.get(aid)
    assert rec["state"] == "risk"
    assert rec["remark"] == "我的账号"


def test_account_remark_can_be_edited_and_cleared(tmpdb):
    aid = AccountRepo.upsert("u-remark", remark="旧备注", cookies={})
    AccountRepo.set_remark(aid, "新备注")
    assert AccountRepo.get(aid)["remark"] == "新备注"
    AccountRepo.set_remark(aid, "")
    assert AccountRepo.get(aid)["remark"] == ""


def test_course_and_task_flow(tmpdb):
    aid = AccountRepo.upsert("u3", cookies={})
    cref = CourseRepo.upsert(aid, "c1", "cl1", "高等数学", teacher="张老师")
    chref = ChapterRepo.upsert(cref, "ch1", "k1", "第一章 极限", 0)
    t1 = TaskRepo.upsert(cref, chref, {
        "task_key": "job1_video", "task_type": "video", "title": "1.1 视频",
        "object_id": "o1", "job_id": "job1", "duration": 300,
    })
    TaskRepo.upsert(cref, chref, {
        "task_key": "job2_quiz", "task_type": "quiz", "title": "小测",
        "object_id": "o2", "job_id": "job2",
    })
    assert TaskRepo.counts(cref) == {"total": 2, "done": 0}

    TaskRepo.set_status(t1, "done")
    assert TaskRepo.counts(cref)["done"] == 1
    course = CourseRepo.get(cref)
    CourseRepo.set_counts(cref, 2, 1)
    assert CourseRepo.get(cref)["done_points"] == 1

    # 刷新缓存不应覆盖已完成状态
    TaskRepo.upsert(cref, chref, {
        "task_key": "job1_video", "task_type": "video", "title": "改名了",
        "object_id": "o1", "job_id": "job1", "duration": 300,
    })
    assert TaskRepo.get(t1)["status"] == "done"
    assert TaskRepo.get(t1)["title"] == "改名了"

    TaskRepo.set_status(t1, "pending")
    assert TaskRepo.get(t1)["done_at"] is None


def test_same_task_key_is_scoped_by_chapter(tmpdb):
    aid = AccountRepo.upsert("u-scope", cookies={})
    cref = CourseRepo.upsert(aid, "c-scope", "cl-scope", "课程")
    ch1 = ChapterRepo.upsert(cref, "ch1", "k1", "第一章", 0)
    ch2 = ChapterRepo.upsert(cref, "ch2", "k2", "第二章", 1)
    task = {
        "task_key": "shared_video",
        "task_type": "video",
        "title": "复用的视频",
        "job_id": "shared",
        "knowledge_id": "k",
    }

    t1 = TaskRepo.upsert(cref, ch1, {**task, "knowledge_id": "k1"})
    t2 = TaskRepo.upsert(cref, ch2, {**task, "knowledge_id": "k2"})
    t1_again = TaskRepo.upsert(cref, ch1, {**task, "title": "更新标题"})

    assert t1 != t2
    assert t1_again == t1
    rows = TaskRepo.list_for_course(cref)
    assert len(rows) == 2
    assert {r["chapter_ref"] for r in rows} == {ch1, ch2}


def test_v1_task_schema_migrates_without_losing_ids(tmp_path):
    path = tmp_path / "v1.db"
    db.close_current()
    raw = sqlite3.connect(path)
    raw.executescript(
        """
        CREATE TABLE task (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            course_ref      INTEGER NOT NULL,
            chapter_ref     INTEGER,
            task_key        TEXT    NOT NULL,
            task_type       TEXT    NOT NULL DEFAULT 'unknown',
            title           TEXT,
            object_id       TEXT,
            job_id          TEXT,
            knowledge_id    TEXT,
            enc             TEXT,
            duration        REAL    NOT NULL DEFAULT 0,
            status          TEXT    NOT NULL DEFAULT 'pending',
            weight          REAL    NOT NULL DEFAULT 1.0,
            attempts        INTEGER NOT NULL DEFAULT 0,
            last_error      TEXT,
            done_at         TEXT,
            extra           TEXT,
            UNIQUE(course_ref, task_key)
        );
        INSERT INTO task(
            id, course_ref, chapter_ref, task_key, task_type, title,
            status, weight, attempts
        ) VALUES(77, 1, 1, 'old_key', 'video', '旧任务', 'done', 1.0, 2);
        PRAGMA user_version=1;
        """
    )
    raw.close()

    db.init_db(path)
    assert db.query_one("PRAGMA user_version")[0] == db.SCHEMA_VERSION
    # v3：task 增加 failed_at 列（旧数据为 NULL）
    assert db.has_column(db.conn(), "task", "failed_at")
    old = TaskRepo.get(77)
    assert old["task_key"] == "old_key"
    assert old["status"] == "done"
    assert old["attempts"] == 2

    aid = AccountRepo.upsert("u-v1", cookies={})
    cref = CourseRepo.upsert(aid, "c-v1", "cl-v1", "课程")
    ch1 = ChapterRepo.upsert(cref, "ch-v1-1", "k1", "第一章", 0)
    ch2 = ChapterRepo.upsert(cref, "ch-v1-2", "k2", "第二章", 1)
    task = {"task_key": "shared", "task_type": "video", "title": "共享附件"}
    assert TaskRepo.upsert(cref, ch1, task) != TaskRepo.upsert(cref, ch2, task)
    db.close_current()


def test_snapshot(tmpdb):
    aid = AccountRepo.upsert("u4", cookies={})
    cref = CourseRepo.upsert(aid, "c", "cl", "课")
    tid = TaskRepo.upsert(cref, None, {"task_key": "k", "task_type": "video"})
    SnapshotRepo.upsert(tid, 120.0, "playingTime=120", "running")
    snap = SnapshotRepo.get(tid)
    assert snap["position"] == 120.0
    SnapshotRepo.upsert(tid, 240.0)
    assert SnapshotRepo.get(tid)["position"] == 240.0
    SnapshotRepo.clear(tid)
    assert SnapshotRepo.get(tid) is None


def test_bank_dedupe_and_hit(tmpdb):
    # add_many 返回「实际新增」条数（命中已有记录按更新计，不虚报导入数）
    n = BankRepo.add_many([
        {"qtype": "single", "stem_raw": "1+1=?", "stem_clean": "11", "answer": "A"},
        {"qtype": "single", "stem_raw": "1+1=?", "stem_clean": "11", "answer": "A"},
    ])
    assert n == 1
    assert BankRepo.count() == 1
    assert BankRepo.add_many([
        {"qtype": "single", "stem_raw": "2+2=?", "stem_clean": "22", "answer": "B"},
    ]) == 1
    rec = BankRepo.all_records()[0]
    BankRepo.bump_hit(rec["id"])
    assert BankRepo.all_records()[0]["hit_count"] == 1


def test_legacy_online_bank_cache_is_quarantined(tmpdb):
    BankRepo.add(
        qtype="single",
        stem_raw="旧乱码题目",
        stem_clean="旧乱码题目",
        options=["甲", "乙"],
        answer="A",
        source="daxuesoutijiang",
    )
    BankRepo.add(
        qtype="single",
        stem_raw="AI题目",
        stem_clean="ai题目",
        options=["甲", "乙"],
        answer="B",
        source="ai",
    )

    assert BankRepo.ensure_cache_schema() == 1
    assert BankRepo.count() == 1
    assert BankRepo.all_records()[0]["source"] == "ai"
    backup = db.query("SELECT * FROM bank_legacy_v1")
    assert len(backup) == 1
    assert backup[0]["source"] == "daxuesoutijiang"
    assert BankRepo.legacy_count() == 1
    assert BankRepo.ensure_cache_schema() == 0


def test_config_defaults_and_override(tmpdb):
    cfg = ConfigRepo.load_all()
    assert cfg["study.max_concurrency"] == "3"
    assert ConfigRepo.get("study.video_speed") == "4"
    ConfigRepo.set("study.max_concurrency", 5)
    assert ConfigRepo.load_all()["study.max_concurrency"] == "5"


def test_config_set_many(tmpdb):
    ConfigRepo.set_many({"study.retry_times": "4", "study.fuse_failures": "7"})
    cfg = ConfigRepo.load_all()
    assert cfg["study.retry_times"] == "4"
    assert cfg["study.fuse_failures"] == "7"


def test_secret_config_is_encrypted_at_rest(tmpdb):
    secret = "sk-test-secret-value"
    ConfigRepo.set("answer.ai_key", secret)
    raw = db.query_one("SELECT value FROM config WHERE key='answer.ai_key'")["value"]
    assert raw.startswith("v1:")
    assert secret not in raw
    assert ConfigRepo.get("answer.ai_key") == secret
    assert ConfigRepo.load_all()["answer.ai_key"] == secret


def test_cascade_delete(tmpdb):
    aid = AccountRepo.upsert("u5", cookies={})
    cref = CourseRepo.upsert(aid, "c", "cl", "课")
    TaskRepo.upsert(cref, None, {"task_key": "k", "task_type": "video"})
    AccountRepo.delete(aid)
    assert CourseRepo.list_for_account(aid) == []
    assert db.query("SELECT * FROM task") == []


def test_log_search_filters_and_persists(tmpdb):
    LogRepo.add("INFO", "cdp", "页面加载完成", 1, {"url": "example"})
    LogRepo.add("WARN", "study", "视频进度异常", 1)
    LogRepo.add("ERROR", "quiz", "提交失败", 2)
    assert len(LogRepo.search(level="WARN")) == 1
    assert LogRepo.search(query="视频")[0]["module"] == "study"
    assert {r["module"] for r in LogRepo.search(account_id=1)} == {"cdp", "study"}
    assert LogRepo.modules() == ["cdp", "quiz", "study"]
    summary = LogRepo.search(query="example")[0]
    assert "payload" not in summary
    full = LogRepo.get(summary["id"])
    assert full["payload"] == '{"url": "example"}'


def test_log_prune_keeps_latest_rows(tmpdb):
    ids = [LogRepo.add("INFO", "test", f"line {i}") for i in range(6)]
    db.execute(
        "UPDATE run_log SET created_at=datetime('now','localtime','-120 days') "
        "WHERE id IN (?,?,?)",
        ids[:3],
    )
    removed = LogRepo.prune(keep_days=90, keep_latest=2)
    assert removed >= 4
    remaining = LogRepo.search(limit=100, include_payload=True)
    assert [row["id"] for row in remaining] == ids[-2:][::-1]
