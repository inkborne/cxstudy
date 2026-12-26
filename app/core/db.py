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
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable

from .. import paths

SCHEMA_VERSION = 3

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
    failed_at       TEXT,                       -- 最近一次进入 failed 的时间（用于近 30 分钟告警统计）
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

-- 查课端口访问留痕（只记录 IP + 时间 + 行为类型，不存任何口令）
CREATE TABLE IF NOT EXISTS portal_visit (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ip          TEXT NOT NULL,
    method      TEXT NOT NULL DEFAULT '',
    path        TEXT NOT NULL DEFAULT '',      -- page / lookup / refresh
    query_key   TEXT NOT NULL DEFAULT '',      -- lookup 的学号/账号（截断 64）
    status      INTEGER NOT NULL DEFAULT 0,
    ua          TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_portal_visit_ip ON portal_visit(ip, id DESC);
-- 管理员手动封禁的 IP（持久化：服务重启后仍生效；banned_until=0 表示直到手动解禁）
CREATE TABLE IF NOT EXISTS portal_ban (
    ip           TEXT PRIMARY KEY,
    banned_until REAL NOT NULL DEFAULT 0,
    reason       TEXT NOT NULL DEFAULT '',
    actor        TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at   TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- 自助下单（学习通账号密码登录 → 仅同步课程列表，不下发进度 → 后台审核通过后进入刷课）
CREATE TABLE IF NOT EXISTS study_order (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    order_no      TEXT    NOT NULL UNIQUE,
    account_id    INTEGER NOT NULL REFERENCES account(id) ON DELETE CASCADE,
    status        TEXT    NOT NULL DEFAULT 'pending',  -- pending / approved / rejected
    courses       TEXT    NOT NULL DEFAULT '[]',       -- JSON：[{course_ref,course_id,clazz_id,name,teacher,status}]
    course_count  INTEGER NOT NULL DEFAULT 0,
    note          TEXT    NOT NULL DEFAULT '',
    created_ip    TEXT    NOT NULL DEFAULT '',
    created_at    TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at    TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
    reviewed_by   TEXT    NOT NULL DEFAULT '',
    reviewed_at   TEXT,
    review_remark TEXT    NOT NULL DEFAULT '',
    started_at    TEXT
);
CREATE INDEX IF NOT EXISTS idx_order_status ON study_order(status, id DESC);
CREATE INDEX IF NOT EXISTS idx_order_account ON study_order(account_id, id DESC);

-- IP 黑名单 / 白名单（替代原永久封禁）
CREATE TABLE IF NOT EXISTS ip_blacklist (
    ip         TEXT PRIMARY KEY,
    note       TEXT NOT NULL DEFAULT '',
    actor      TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS ip_whitelist (
    ip         TEXT PRIMARY KEY,
    note       TEXT NOT NULL DEFAULT '',
    actor      TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
"""


_local = threading.local()
# 全局写锁：WAL 允许读写并发，但 SQLite 同一时刻只能一个写事务；
# 应用层串行化写，避免多线程（MCP 批量同步/并发 HTTP）触发 database is locked。
_write_lock = threading.RLock()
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
    # 连接都换了，未完成的事务深度不能留给下一条连接
    _local.tx_depth = 0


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
    # 历史永久封禁（banned_until=0）迁移到 IP 黑名单；portal_ban 仅保留自动/定时封禁
    try:
        c.execute("INSERT OR IGNORE INTO ip_blacklist(ip,note,actor,created_at) "
                  "SELECT ip, reason, actor, created_at FROM portal_ban WHERE banned_until=0")
        c.execute("DELETE FROM portal_ban WHERE banned_until=0")
    except sqlite3.Error:
        pass
    # 任务类型回填：历史数据中 insertaudio 被存成 video、insertbbs 被存成 unknown，启动时自动拆分
    try:
        c.execute("UPDATE task SET task_type='audio' WHERE task_type!='audio' AND "
                  "(extra LIKE '%\"module\": \"insertaudio\"%' OR extra LIKE '%\"module\":\"insertaudio\"%' "
                  "OR lower(IFNULL(title,'')) LIKE '%.wav' OR lower(IFNULL(title,'')) LIKE '%.mp3' OR lower(IFNULL(title,'')) LIKE '%.m4a')")
        c.execute("UPDATE task SET task_type='discussion' WHERE task_type!='discussion' AND extra LIKE '%insertbbs%'")
        # 历史 insertimage 富文本插图不是任务点（无 jobid 且 has_job=false）：删除残留行，避免被当成待办/需人工跳过
        c.execute("DELETE FROM task WHERE extra LIKE '%insertimage%' AND "
                  "(extra LIKE '%\"has_job\": false%' OR extra LIKE '%\"has_job\":false%')")
        c.execute("DELETE FROM task WHERE extra LIKE '%insertflash%' AND "
                  "(extra LIKE '%\"has_job\": false%' OR extra LIKE '%\"has_job\":false%')")
    except sqlite3.Error:
        pass
    c.commit()
    return c


def _migrate(c: sqlite3.Connection, from_version: int) -> None:
    """按版本号做增量变更。"""
    if from_version < 2:
        # v1 的 UNIQUE(course_ref, task_key) 会把同一附件在不同章节中的
        # 任务合并。SQLite 不能直接删除表约束，因此重建 task，并保留原主键，
        # 让 snapshot 的外键仍然有效。
        if from_version > 0 or _task_needs_v2(c):
            _migrate_task_v2(c)
    if from_version < 3:
        # 失败时间戳：只加列，旧行为 backfill 为 NULL（不算进告警窗口）
        try:
            if not has_column(c, "task", "failed_at"):
                c.execute("ALTER TABLE task ADD COLUMN failed_at TEXT")
            c.commit()
        except sqlite3.Error:
            pass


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


def _in_transaction() -> bool:
    return getattr(_local, "tx_depth", 0) > 0


@contextmanager
def transaction():
    """把多条语句合成一个事务：全部成功才提交，任一步抛错整体回滚。

    ``execute()/executemany()`` 在事务内不再逐条 commit；可嵌套（只有最外层
    真正 BEGIN/COMMIT）。用 ``BEGIN IMMEDIATE`` 先拿写锁，避免并发下
    「升级锁失败」把半截写入留在库里。
    """
    c = conn()
    depth = getattr(_local, "tx_depth", 0)
    if depth == 0:
        _write_lock.acquire()
        try:
            if c.in_transaction:      # 理论上不该有（execute 都 commit），保险
                c.commit()
            c.execute("BEGIN IMMEDIATE")
        except BaseException:
            _write_lock.release()
            raise
    _local.tx_depth = depth + 1
    try:
        yield c
    except BaseException:
        if depth == 0:
            try:
                c.rollback()
            except sqlite3.Error:
                pass
        raise
    else:
        if depth == 0:
            c.commit()
    finally:
        _local.tx_depth = depth
        if depth == 0:
            _write_lock.release()


def execute(sql: str, params: Iterable[Any] = ()) -> int:
    with _write_lock:
        c = conn()
        cur = c.execute(sql, tuple(params))
        if not _in_transaction():
            c.commit()
    head = sql.lstrip().split(None, 1)[0].upper() if sql.strip() else ""
    if head in ("INSERT", "REPLACE"):
        return cur.lastrowid or cur.rowcount
    # UPDATE/DELETE 返回受影响行数；不能回 lastrowid——sqlite3 对非 INSERT
    # 语句返回的是**连接级陈旧 rowid**（上次 INSERT 的），会误导调用方
    return cur.rowcount


def executemany(sql: str, seq: Iterable[Iterable[Any]]) -> None:
    with _write_lock:
        c = conn()
        c.executemany(sql, seq)
        if not _in_transaction():
            c.commit()


def now() -> str:
    return query_one("SELECT datetime('now','localtime') AS t")["t"]
