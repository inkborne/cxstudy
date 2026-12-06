# -*- coding: utf-8 -*-
"""SQLite 数据层：连接管理 + Schema + 轻量迁移。

设计要点
- WAL 模式，读写不互斥；每线程独立连接（threading.local），避免跨线程复用。
- 所有状态以服务端回包为准，本地只做缓存与断点，因此每张缓存表都带 synced_at。
- 用 ``PRAGMA user_version`` 做迁移版本号，增量加列不炸库。
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterable

from .. import paths

SCHEMA_VERSION = 2

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS account (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    uid             TEXT    NOT NULL UNIQUE,   -- 学习通 puid / 手机号
    phone           TEXT,
    remark          TEXT,
    cookie_enc      TEXT,                      -- AES-GCM 密文，JSON dict
    storage_enc     TEXT,                      -- 加密后的 LocalStorage JSON
    state           TEXT    NOT NULL DEFAULT 'need_login',
    valid_until     TEXT,
    last_login_at   TEXT,
    extra           TEXT,                      -- JSON：昵称/学校/头像等
    created_at      TEXT    NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS course (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id      INTEGER NOT NULL REFERENCES account(id) ON DELETE CASCADE,
    course_id       TEXT    NOT NULL,
    clazz_id        TEXT    NOT NULL,
    cpi             TEXT,
    name            TEXT    NOT NULL,
    teacher         TEXT,
    total_points    INTEGER NOT NULL DEFAULT 0,
    done_points     INTEGER NOT NULL DEFAULT 0,
    status          TEXT    NOT NULL DEFAULT 'running', -- running/finished/not_started
    enabled         INTEGER NOT NULL DEFAULT 1,
    synced_at       TEXT,
    raw             TEXT,                       -- JSON 原始回包片段，便于排查
    UNIQUE(account_id, course_id, clazz_id)
);
CREATE INDEX IF NOT EXISTS idx_course_account ON course(account_id);

CREATE TABLE IF NOT EXISTS chapter (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    course_ref      INTEGER NOT NULL REFERENCES course(id) ON DELETE CASCADE,
    chapter_id      TEXT    NOT NULL,
    knowledge_id    TEXT,
    name            TEXT,
    idx             INTEGER NOT NULL DEFAULT 0,
    UNIQUE(course_ref, chapter_id)
);
CREATE INDEX IF NOT EXISTS idx_chapter_course ON chapter(course_ref);

CREATE TABLE IF NOT EXISTS task (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    course_ref      INTEGER NOT NULL REFERENCES course(id) ON DELETE CASCADE,
    chapter_ref     INTEGER REFERENCES chapter(id) ON DELETE CASCADE,
    task_key        TEXT    NOT NULL,           -- 服务端唯一标识（objectid/jobid 组合）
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
    extra           TEXT                        -- JSON：附件/steps/题目参数等
);
CREATE INDEX IF NOT EXISTS idx_task_course ON task(course_ref, status);
CREATE INDEX IF NOT EXISTS idx_task_chapter ON task(chapter_ref);
-- 同一附件可被教师复用到多个章节，任务身份必须包含 chapter_ref。
CREATE UNIQUE INDEX IF NOT EXISTS idx_task_identity
    ON task(course_ref, IFNULL(chapter_ref, 0), task_key);

CREATE TABLE IF NOT EXISTS snapshot (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    task_ref        INTEGER NOT NULL UNIQUE REFERENCES task(id) ON DELETE CASCADE,
    position        REAL    NOT NULL DEFAULT 0,   -- 视频播放断点（秒）
    last_node       TEXT,                         -- 最后成功执行节点
    run_state       TEXT    NOT NULL DEFAULT 'idle',
    updated_at      TEXT    NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS bank (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    qtype           TEXT    NOT NULL DEFAULT 'single',
    stem_raw        TEXT    NOT NULL,
    stem_clean      TEXT    NOT NULL,
    options         TEXT,                        -- JSON list
    answer          TEXT    NOT NULL,
    source          TEXT    NOT NULL DEFAULT 'import',
    hit_count       INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_bank_stem ON bank(stem_clean);
CREATE UNIQUE INDEX IF NOT EXISTS idx_bank_uniq ON bank(stem_clean, answer);

CREATE TABLE IF NOT EXISTS wrongbook (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id      INTEGER,
    course_ref      INTEGER,
    stem            TEXT,
    options         TEXT,
    my_answer       TEXT,
    right_answer    TEXT,
    source          TEXT,
    created_at      TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS config (
    key             TEXT PRIMARY KEY,
    value           TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS run_log (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id      INTEGER,
    level           TEXT NOT NULL DEFAULT 'INFO',
    module          TEXT,
    message         TEXT,
    payload         TEXT,
    created_at      TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_log_account ON run_log(account_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_log_module ON run_log(module, id DESC);
CREATE INDEX IF NOT EXISTS idx_log_level ON run_log(level, id DESC);
"""


_local = threading.local()
_db_path: Path = paths.DB_PATH


def set_db_path(path: Path | str) -> None:
    """测试用：切换数据库文件并关闭当前线程的连接。"""
    global _db_path
    close_current()
    _db_path = Path(path)


def get_db_path() -> Path:
    return _db_path


def _raw_connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(_db_path), timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=8000")
    return conn


def conn() -> sqlite3.Connection:
    c = getattr(_local, "conn", None)
    if c is None:
        _db_path.parent.mkdir(parents=True, exist_ok=True)
        c = _raw_connect()
        _local.conn = c
    return c


def close_current() -> None:
    c = getattr(_local, "conn", None)
    if c is not None:
        try:
            c.close()
        finally:
            _local.conn = None


def init_db(db_path: Path | str | None = None) -> sqlite3.Connection:
    global _db_path
    if db_path is not None:
        # 换库必须先断开当前线程的旧连接，否则 conn() 会继续持有旧库句柄，
        # 后续写入全落到旧文件（测试/脚本多库场景实测会写错库）。
        close_current()
        _db_path = Path(db_path)
    _db_path.parent.mkdir(parents=True, exist_ok=True)
    c = conn()
    version = c.execute("PRAGMA user_version").fetchone()[0]
    c.executescript(SCHEMA_SQL)
    if version < SCHEMA_VERSION:
        _migrate(c, version)
        c.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    c.commit()
    return c


def _migrate(c: sqlite3.Connection, from_version: int) -> None:
    """按版本号做增量变更。"""
    if from_version < 2:
        # v1 的 UNIQUE(course_ref, task_key) 会把同一附件在不同章节中的
        # 任务合并。SQLite 不能直接删除表约束，因此重建 task，并保留原主键，
        # 让 snapshot 的外键仍然有效。
        if from_version == 0 and not _task_needs_v2(c):
            # 旧库没写 user_version：按索引特征判断，已是 v2 结构就不用动
            return
        _migrate_task_v2(c)


def _task_needs_v2(c: sqlite3.Connection) -> bool:
    try:
        names = {r[1] for r in c.execute("PRAGMA index_list(task)").fetchall()}
    except sqlite3.Error:
        return False
    return bool(names) and "idx_task_identity" not in names


def _migrate_task_v2(c: sqlite3.Connection) -> None:
    """重建 task 表（v1→v2）。整段在一个事务里完成，崩溃可安全重跑。"""
    c.commit()
    c.execute("PRAGMA foreign_keys=OFF")
    old_level = c.isolation_level
    c.isolation_level = None   # 手动管理事务
    try:
        c.execute("BEGIN IMMEDIATE")
        # 幂等：上次迁移中途崩溃残留的 task_v2 直接丢掉重建
        c.execute("DROP TABLE IF EXISTS task_v2")
        c.execute(
            """
            CREATE TABLE task_v2 (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                course_ref      INTEGER NOT NULL REFERENCES course(id) ON DELETE CASCADE,
                chapter_ref     INTEGER REFERENCES chapter(id) ON DELETE CASCADE,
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
                extra           TEXT
            )
            """
        )
        c.execute(
            """
            INSERT INTO task_v2(
                id, course_ref, chapter_ref, task_key, task_type, title,
                object_id, job_id, knowledge_id, enc, duration, status, weight,
                attempts, last_error, done_at, extra
            )
            SELECT
                id, course_ref, chapter_ref, task_key, task_type, title,
                object_id, job_id, knowledge_id, enc, duration, status, weight,
                attempts, last_error, done_at, extra
            FROM task
            """
        )
        c.execute("DROP TABLE task")
        c.execute("ALTER TABLE task_v2 RENAME TO task")
        c.execute("CREATE INDEX IF NOT EXISTS idx_task_course ON task(course_ref, status)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_task_chapter ON task(chapter_ref)")
        c.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_task_identity "
            "ON task(course_ref, IFNULL(chapter_ref, 0), task_key)")
        c.execute("COMMIT")
    except Exception:
        try:
            c.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        c.isolation_level = old_level
        c.execute("PRAGMA foreign_keys=ON")


def has_column(c: sqlite3.Connection, table: str, column: str) -> bool:
    rows = c.execute(f"PRAGMA table_info({table})").fetchall()
    return any(r["name"] == column for r in rows)


# ------------------------------------------------------------------ 便捷查询
def query(sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
    return conn().execute(sql, tuple(params)).fetchall()


def query_one(sql: str, params: Iterable[Any] = ()) -> sqlite3.Row | None:
    return conn().execute(sql, tuple(params)).fetchone()


def execute(sql: str, params: Iterable[Any] = ()) -> int:
    c = conn()
    cur = c.execute(sql, tuple(params))
    c.commit()
    head = sql.lstrip().split(None, 1)[0].upper() if sql.strip() else ""
    if head in ("INSERT", "REPLACE"):
        return cur.lastrowid or cur.rowcount
    # UPDATE/DELETE 返回受影响行数；不能回 lastrowid——sqlite3 对非 INSERT
    # 语句返回的是**连接级陈旧 rowid**（上次 INSERT 的），会误导调用方
    return cur.rowcount


def executemany(sql: str, seq: Iterable[Iterable[Any]]) -> None:
    c = conn()
    c.executemany(sql, seq)
    c.commit()


def now() -> str:
    return query_one("SELECT datetime('now','localtime') AS t")["t"]
