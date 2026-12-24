# -*- coding: utf-8 -*-
"""DAO 层：把 SQL 关在数据层内部，业务层只操作对象。

约定
- 所有写入函数返回主键或受影响行数；
- 账号 Cookie 进出本层时自动加解密（业务层拿到的是明文 dict，不接触 CryptoBox）；
- 时间字段统一本地时间字符串，便于 SQLite 直接比较。
"""

from __future__ import annotations

import json
from typing import Any, Iterable, Sequence

from . import db
from .crypto import box

_SECRET_CONFIG_KEYS = {
    "answer.ai_key",
    "answer.daxuesoutijiang_cookie",
}


def _maybe_encrypt_secret(key: str, raw: str) -> str:
    """secret 配置加密入库；已经是合法密文的不重复加密。

    旧逻辑用 startswith("v1:") 判断“已加密”，但 AI key 明文本身就可能
    以 "v1:" 开头——会被原样明文入库、下次读取又当密文解密成空。
    现在只有「能成功解密」的值才认定为密文。
    """
    if key not in _SECRET_CONFIG_KEYS or not raw:
        return raw
    if raw.startswith("v1:"):
        try:
            box().decrypt(raw)
            return raw   # 确实是已有密文，别二次加密
        except ValueError:
            pass
    return box().encrypt(raw)


def _config_value(key: str, value: str) -> str:
    if key in _SECRET_CONFIG_KEYS and value.startswith("v1:"):
        try:
            return box().decrypt(value)
        except ValueError:
            # 值本身以 "v1:" 开头的明文（如某些 AI key）当初被误判已加密、
            # 原样入库；解密失败时按明文返回，不能静默吞成空串。
            return value
    return value


def _dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False)


def _like_escape(s: str) -> str:
    """转义 LIKE 通配符，避免用户输入的 % / _ 变成全表匹配。"""
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return default


# ================================================================== 账号
class AccountRepo:
    TABLE = "account"

    @staticmethod
    def list_all() -> list[dict]:
        rows = db.query(f"SELECT * FROM {AccountRepo.TABLE} ORDER BY id")
        return [AccountRepo._row(r) for r in rows]

    @staticmethod
    def list_labels() -> dict[int, str]:
        """只读取账号显示名，不解密 Cookie；供历史日志等只读列表使用。"""
        labels: dict[int, str] = {}
        for row in db.query(
                f"SELECT id,uid,remark,extra FROM {AccountRepo.TABLE} ORDER BY id"):
            extra = _loads(row["extra"], {})
            name = (row["remark"] or (extra or {}).get("name")
                    or row["uid"] or f"账号{row['id']}")
            labels[int(row["id"])] = str(name)
        return labels

    @staticmethod
    def list_public() -> list[dict]:
        """后台总览用：全部账号的展示字段（不解密任何密文，不含 Cookie）。"""
        rows = db.query(
            "SELECT id, uid, phone, remark, state, valid_until, last_login_at, extra, created_at "
            f"FROM {AccountRepo.TABLE} ORDER BY id")
        out = []
        for r in rows:
            d = dict(r)
            d["extra"] = _loads(r["extra"], {}) or {}
            out.append(d)
        return out

    @staticmethod
    def find_by_ident(ident: str) -> dict | None:
        """按 uid / 手机号 / extra.uname / extra.phone 查账号，只取展示字段。

        查课页每 5 秒轮询一次：以前每次 ``list_all()`` 都要把全部账号的 Cookie/Storage
        解密一遍；这里只读 id/uid/phone/remark/extra，不解密任何密文。
        """
        key = (ident or "").strip()
        if not key:
            return None
        rows = db.query(f"SELECT id, uid, phone, remark, extra FROM {AccountRepo.TABLE} ORDER BY id")
        for r in rows:
            extra = _loads(r["extra"], {}) or {}
            ids = {str(r["uid"] or ""), str(r["phone"] or ""),
                   str(extra.get("uname") or ""), str(extra.get("phone") or "")}
            ids.discard("")
            if key in ids:
                d = dict(r)
                d["extra"] = extra
                return d
        return None

    @staticmethod
    def get(account_id: int) -> dict | None:
        r = db.query_one(f"SELECT * FROM {AccountRepo.TABLE} WHERE id=?", (account_id,))
        return AccountRepo._row(r) if r else None

    @staticmethod
    def get_by_uid(uid: str) -> dict | None:
        r = db.query_one(f"SELECT * FROM {AccountRepo.TABLE} WHERE uid=?", (uid,))
        return AccountRepo._row(r) if r else None

    @staticmethod
    def _row(r) -> dict:
        d = dict(r)
        try:
            d["cookies"] = _loads(box().decrypt(d.pop("cookie_enc", "") or ""), {})
            d["storage"] = _loads(box().decrypt(d.pop("storage_enc", "") or ""), {})
        except ValueError:
            # 密钥变更 / 密文损坏：账号仍可用，只是需要重新登录
            d["cookies"], d["storage"] = {}, {}
            d["state"] = "need_login"
        d["extra"] = _loads(d.get("extra"), {})
        return d

    @staticmethod
    def upsert(
        uid: str,
        phone: str = "",
        remark: str = "",
        cookies: dict | None = None,
        storage: dict | None = None,
        state: str = "online",
        valid_until: str | None = None,
        extra: dict | None = None,
    ) -> int:
        cookie_enc = box().encrypt(_dumps(cookies)) if cookies is not None else None
        storage_enc = box().encrypt(_dumps(storage)) if storage is not None else None
        # 纯 SQL upsert：SELECT-then-INSERT 在并发下会双 INSERT 撞 uid UNIQUE，
        # IntegrityError 会把登录/Cookie 回填整个炸掉。
        db.execute(
            """INSERT INTO account(uid,phone,remark,cookie_enc,storage_enc,state,
                                   valid_until,last_login_at,extra)
               VALUES(?,?,?,?,?,?,?,datetime('now','localtime'),?)
               ON CONFLICT(uid) DO UPDATE SET
                   phone=COALESCE(NULLIF(excluded.phone,''),phone),
                   remark=COALESCE(NULLIF(excluded.remark,''),remark),
                   cookie_enc=COALESCE(excluded.cookie_enc,cookie_enc),
                   storage_enc=COALESCE(excluded.storage_enc,storage_enc),
                   state=excluded.state,
                   valid_until=excluded.valid_until,
                   last_login_at=datetime('now','localtime'),
                   extra=COALESCE(excluded.extra,extra)""",
            (uid, phone, remark, cookie_enc, storage_enc, state, valid_until,
             _dumps(extra) if extra is not None else None),
        )
        row = db.query_one("SELECT id FROM account WHERE uid=?", (uid,))
        return int(row["id"]) if row else 0

    @staticmethod
    def save_cookies(account_id: int, cookies: dict, state: str | None = None) -> None:
        enc = box().encrypt(_dumps(cookies or {}))
        if state:
            db.execute("UPDATE account SET cookie_enc=?, state=? WHERE id=?", (enc, state, account_id))
        else:
            db.execute("UPDATE account SET cookie_enc=? WHERE id=?", (enc, account_id))

    @staticmethod
    def set_remark(account_id: int, remark: str) -> None:
        db.execute(
            "UPDATE account SET remark=? WHERE id=?",
            (str(remark or "").strip(), int(account_id)),
        )

    @staticmethod
    def set_state(account_id: int, state: str, note: str | None = None) -> None:
        # note 是本次状态变化的说明，不是用户备注。数据库没有独立 note 列，
        # 因此只更新状态，避免把用户自定义备注覆盖成“连续失败熔断”等临时文本。
        db.execute("UPDATE account SET state=? WHERE id=?", (state, account_id))

    @staticmethod
    def touch_login(account_id: int) -> None:
        db.execute("UPDATE account SET last_login_at=datetime('now','localtime') WHERE id=?", (account_id,))

    @staticmethod
    def delete(account_id: int) -> None:
        db.execute("DELETE FROM account WHERE id=?", (account_id,))


# ================================================================== 课程
class CourseRepo:
    @staticmethod
    def list_for_account(account_id: int, enabled_only: bool = False) -> list[dict]:
        sql = "SELECT * FROM course WHERE account_id=?"
        if enabled_only:
            sql += " AND enabled=1"
        # 按 id 升序 = 同步时的插入顺序 = 学习通课程列表的顺序（加入课程先后）。
        # 之前是 ORDER BY status, name，导致同名/同状态的课程乱序，
        # 和网页上看到的顺序对不上。
        sql += " ORDER BY id"
        out = []
        for r in db.query(sql, (account_id,)):
            d = dict(r)
            d["raw"] = _loads(d.get("raw"), {})
            total = d["total_points"] or 0
            d["progress"] = round(d["done_points"] / total * 100, 1) if total else 0.0
            out.append(d)
        return out

    @staticmethod
    def get(course_ref: int) -> dict | None:
        r = db.query_one("SELECT * FROM course WHERE id=?", (course_ref,))
        if not r:
            return None
        d = dict(r)
        d["raw"] = _loads(d.get("raw"), {})
        total = d["total_points"] or 0
        d["progress"] = round(d["done_points"] / total * 100, 1) if total else 0.0
        return d

    @staticmethod
    def upsert(account_id: int, course_id: str, clazz_id: str, name: str, **kw) -> int:
        fields = {
            "cpi": kw.get("cpi", ""),
            "teacher": kw.get("teacher", ""),
            "status": kw.get("status", "running"),
            "synced_at": db.now(),
            "raw": _dumps(kw.get("raw", {})),
        }
        # 纯 SQL upsert：并发同步同一课程时 SELECT-then-INSERT 会双 INSERT
        # 撞 UNIQUE(account_id, course_id, clazz_id)。
        db.execute(
            """INSERT INTO course(account_id,course_id,clazz_id,cpi,name,teacher,status,synced_at,raw)
               VALUES(?,?,?,?,?,?,?,?,?)
               ON CONFLICT(account_id, course_id, clazz_id) DO UPDATE SET
                   name=excluded.name, cpi=excluded.cpi, teacher=excluded.teacher,
                   status=excluded.status, synced_at=excluded.synced_at, raw=excluded.raw""",
            (account_id, course_id, clazz_id, fields["cpi"], name, fields["teacher"],
             fields["status"], fields["synced_at"], fields["raw"]),
        )
        row = db.query_one(
            "SELECT id FROM course WHERE account_id=? AND course_id=? AND clazz_id=?",
            (account_id, course_id, clazz_id),
        )
        return int(row["id"]) if row else 0

    @staticmethod
    def set_enabled(course_ref: int, enabled: bool) -> None:
        db.execute("UPDATE course SET enabled=? WHERE id=?", (1 if enabled else 0, course_ref))

    @staticmethod
    def set_counts(course_ref: int, total: int, done: int, status: str | None = None) -> None:
        # 同时把 synced_at 刷成当前时间：学生页「数据更新于 x 分钟前」以最后一次进度写入为准
        if status:
            db.execute(
                "UPDATE course SET total_points=?, done_points=?, status=?, synced_at=datetime('now','localtime') WHERE id=?",
                (total, done, status, course_ref),
            )
        else:
            db.execute(
                "UPDATE course SET total_points=?, done_points=?, synced_at=datetime('now','localtime') WHERE id=?",
                (total, done, course_ref),
            )


# ================================================================== 章节
class ChapterRepo:
    @staticmethod
    def upsert(course_ref: int, chapter_id: str, knowledge_id: str, name: str, idx: int) -> int:
        # 纯 SQL upsert，避免并发同步撞 UNIQUE(course_ref, chapter_id)。
        db.execute(
            """INSERT INTO chapter(course_ref,chapter_id,knowledge_id,name,idx)
               VALUES(?,?,?,?,?)
               ON CONFLICT(course_ref, chapter_id) DO UPDATE SET
                   knowledge_id=excluded.knowledge_id, name=excluded.name, idx=excluded.idx""",
            (course_ref, chapter_id, knowledge_id, name, idx),
        )
        row = db.query_one(
            "SELECT id FROM chapter WHERE course_ref=? AND chapter_id=?", (course_ref, chapter_id)
        )
        return int(row["id"]) if row else 0

    @staticmethod
    def list_for_course(course_ref: int) -> list[dict]:
        return [dict(r) for r in db.query(
            "SELECT * FROM chapter WHERE course_ref=? ORDER BY idx, id", (course_ref,)
        )]

    @staticmethod
    def delete_missing(course_ref: int, keep_chapter_ids: set[str],
                       allow_empty: bool = False) -> int:
        """删除服务端已不存在的章节（级联清理其任务点）。

        只在章节树抓取完整时调用；返回删除条数。
        """
        if not keep_chapter_ids and not allow_empty:
            return 0
        rows = db.query("SELECT id, chapter_id FROM chapter WHERE course_ref=?",
                        (course_ref,))
        stale = [int(r["id"]) for r in rows if str(r["chapter_id"]) not in keep_chapter_ids]
        for ch_id in stale:
            db.execute("DELETE FROM chapter WHERE id=?", (ch_id,))
        return len(stale)


# ================================================================== 任务点
class TaskRepo:
    FIELDS = ("task_key", "task_type", "title", "object_id", "job_id",
              "knowledge_id", "enc", "duration", "extra")

    @staticmethod
    def upsert(course_ref: int, chapter_ref: int | None, task: dict) -> int:
        extra = _dumps(task.get("extra") or {})
        # 纯 SQL upsert（表达式唯一索引 idx_task_identity 需要原样匹配冲突目标）。
        # 以前 SELECT-then-INSERT 在并发同步下会双 INSERT 撞唯一索引，
        # IntegrityError 直接把整个 sync_course_detail 炸掉。
        # DO UPDATE 保留本地 status/attempts/done_at，避免刷新缓存冲掉已完成状态。
        db.execute(
            """INSERT INTO task(course_ref,chapter_ref,task_key,task_type,title,object_id,
                                job_id,knowledge_id,enc,duration,extra,status)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,'pending')
               ON CONFLICT(course_ref, IFNULL(chapter_ref, 0), task_key) DO UPDATE SET
                   chapter_ref=excluded.chapter_ref,
                   task_type=excluded.task_type,
                   title=excluded.title,
                   object_id=excluded.object_id,
                   job_id=excluded.job_id,
                   knowledge_id=excluded.knowledge_id,
                   enc=excluded.enc,
                   duration=excluded.duration,
                   extra=excluded.extra""",
            (course_ref, chapter_ref, task["task_key"], task.get("task_type", "unknown"),
             task.get("title", ""), task.get("object_id", ""), task.get("job_id", ""),
             task.get("knowledge_id", ""), task.get("enc", ""),
             float(task.get("duration") or 0), extra),
        )
        row = db.query_one(
            "SELECT id FROM task WHERE course_ref=? AND IFNULL(chapter_ref,0)=IFNULL(?,0) "
            "AND task_key=?",
            (course_ref, chapter_ref, task["task_key"]),
        )
        return int(row["id"]) if row else 0

    @staticmethod
    def list_for_course(course_ref: int, pending_only: bool = False) -> list[dict]:
        sql = """SELECT t.*, c.name AS chapter_name, c.idx AS chapter_idx
                 FROM task t LEFT JOIN chapter c ON c.id=t.chapter_ref
                 WHERE t.course_ref=? """
        if pending_only:
            sql += " AND t.status NOT IN ('done','skipped') "
        sql += " ORDER BY COALESCE(c.idx, 0), t.chapter_ref, t.id"
        return [TaskRepo._row(r) for r in db.query(sql, (course_ref,))]

    @staticmethod
    def _row(r) -> dict:
        d = dict(r)
        d["extra"] = _loads(d.get("extra"), {})
        return d

    @staticmethod
    def get(task_id: int) -> dict | None:
        r = db.query_one("SELECT * FROM task WHERE id=?", (task_id,))
        return TaskRepo._row(r) if r else None

    @staticmethod
    def set_status(task_id: int, status: str, error: str | None = None, bump_attempt: bool = False) -> None:
        db.execute(
            """UPDATE task SET status=?,
                   done_at=CASE WHEN ?='done' THEN datetime('now','localtime') ELSE NULL END,
                   failed_at=CASE WHEN ?='failed' THEN datetime('now','localtime') ELSE NULL END,
                   last_error=?, attempts=attempts+?
               WHERE id=?""",
            (status, status, status, error, 1 if bump_attempt else 0, task_id),
        )

    @staticmethod
    def counts(course_ref: int) -> dict:
        row = db.query_one(
            """SELECT COUNT(*) AS total,
                      SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) AS done
               FROM task WHERE course_ref=?""",
            (course_ref,),
        )
        return {"total": int(row["total"] or 0), "done": int(row["done"] or 0)}

    @staticmethod
    def reset_status_by_course(course_ref: int) -> None:
        db.execute(
            "UPDATE task SET status='pending', last_error=NULL, done_at=NULL WHERE course_ref=?",
            (course_ref,),
        )

    @staticmethod
    def reset_chapter(chapter_ref: int) -> None:
        """把某章节的任务重新标成待完成（服务端回查发现没做完时用）。

        测验/作业已交卷无法重做：回退只会重复提交被判「作答异常」，还让用户
        以为题没交上。它们不参与章节级回退（章节没完成通常是视频/PPT 还没做完）。
        """
        db.execute(
            "UPDATE task SET status='pending', attempts=0, last_error=NULL, done_at=NULL "
            "WHERE chapter_ref=? AND status IN ('done','skipped') "
            "AND task_type NOT IN ('quiz','homework')",
            (chapter_ref,),
        )

    @staticmethod
    def delete_missing(course_ref: int, chapter_ref: int | None,
                       keep_task_keys: set[str], allow_empty: bool = False) -> int:
        """删除该章节里服务端已不存在的任务点（教师删附件后本地残留会永远卡未完成）。

        只在卡片抓取**完整**（未截断）时调用；返回删除条数。
        """
        if not keep_task_keys and not allow_empty:
            return 0
        rows = db.query(
            "SELECT id, task_key FROM task WHERE course_ref=? AND IFNULL(chapter_ref,0)=IFNULL(?,0)",
            (course_ref, chapter_ref),
        )
        stale = [int(r["id"]) for r in rows if str(r["task_key"]) not in keep_task_keys]
        for task_id in stale:
            db.execute("DELETE FROM task WHERE id=?", (task_id,))
        return len(stale)

    @staticmethod
    def delete_orphans(course_ref: int) -> int:
        """清理没有章节归属的残留任务（章节被删后 chapter_ref=NULL 的孤儿行）。"""
        return db.execute(
            "DELETE FROM task WHERE course_ref=? AND chapter_ref IS NULL",
            (course_ref,),
        )


# ================================================================== 断点快照
class SnapshotRepo:
    @staticmethod
    def upsert(task_ref: int, position: float, last_node: str = "", run_state: str = "idle") -> None:
        db.execute(
            """INSERT INTO snapshot(task_ref,position,last_node,run_state,updated_at)
               VALUES(?,?,?,?,datetime('now','localtime'))
               ON CONFLICT(task_ref) DO UPDATE SET
                   position=excluded.position, last_node=excluded.last_node,
                   run_state=excluded.run_state, updated_at=excluded.updated_at""",
            (task_ref, float(position), last_node, run_state),
        )

    @staticmethod
    def get(task_ref: int) -> dict | None:
        r = db.query_one("SELECT * FROM snapshot WHERE task_ref=?", (task_ref,))
        return dict(r) if r else None

    @staticmethod
    def clear(task_ref: int) -> None:
        db.execute("DELETE FROM snapshot WHERE task_ref=?", (task_ref,))


# ================================================================== 题库
def _bank_key(stem_raw: str, stem_clean: str) -> str:
    """题干去重键。

    纯图片/纯标点题干 normalize 后 stem_clean 为空串，若直接拿空串当键，
    多道不同的题（同答案）会被坍缩成一条、互相覆盖。用内容哈希做键，
    既保留每道题，又不会和正常文本题误匹配。
    """
    if str(stem_clean or "").strip():
        return stem_clean
    import hashlib
    return "__img__" + hashlib.sha1(
        (stem_raw or "").encode("utf-8", "ignore")).hexdigest()[:16]


class BankRepo:
    CACHE_SCHEMA_KEY = "answer.bank_cache_schema"
    CACHE_SCHEMA_VERSION = "2"

    @staticmethod
    def add(qtype: str, stem_raw: str, stem_clean: str, options: Sequence[str], answer: str,
            source: str = "import") -> int:
        key = _bank_key(stem_raw, stem_clean)
        db.execute(
            """INSERT INTO bank(qtype,stem_raw,stem_clean,options,answer,source)
               VALUES(?,?,?,?,?,?)
               ON CONFLICT(stem_clean, answer) DO UPDATE SET
                   qtype=excluded.qtype,
                   stem_raw=excluded.stem_raw,
                   options=excluded.options,
                   source=excluded.source""",
            (qtype, stem_raw, key, _dumps(list(options)), answer, source),
        )
        # upsert 的 DO UPDATE 分支拿不到正确 rowid，回查真实主键，
        # 保证「返回主键」契约（调用方会拿它 bump_hit 等）
        row = db.query_one(
            "SELECT id FROM bank WHERE stem_clean=? AND answer=?", (key, answer))
        return int(row["id"]) if row else 0

    @staticmethod
    def add_many(items: Iterable[dict]) -> int:
        """批量导入。返回**实际新增**条数（命中已有记录按更新计，不虚报导入数）。"""
        added = 0
        for it in items:
            key = _bank_key(it.get("stem_raw", ""), it.get("stem_clean", ""))
            exist = db.query_one(
                "SELECT id FROM bank WHERE stem_clean=? AND answer=?",
                (key, it.get("answer", "")))
            BankRepo.add(
                it.get("qtype", "single"), it.get("stem_raw", ""), it.get("stem_clean", ""),
                it.get("options") or [], it.get("answer", ""), it.get("source", "import"),
            )
            if not exist:
                added += 1
        return added

    @staticmethod
    def all_records() -> list[dict]:
        out = []
        for r in db.query("SELECT * FROM bank"):
            d = dict(r)
            d["options"] = _loads(d.get("options"), [])
            out.append(d)
        return out

    @staticmethod
    def count() -> int:
        return int(db.query_one("SELECT COUNT(*) AS n FROM bank")["n"])

    @staticmethod
    def legacy_count() -> int:
        try:
            row = db.query_one("SELECT COUNT(*) AS n FROM bank_legacy_v1")
            return int(row["n"] or 0) if row else 0
        except Exception:
            return 0

    @staticmethod
    def ensure_cache_schema() -> int:
        """隔离旧字体解码器产生的在线缓存，返回移出的条数。

        旧版本只做粗略字形匹配，题干中会留下大量形近错字；这些记录
        继续参与本地命中会直接答错。迁移时先完整备份，再停用非 AI 缓存。
        """
        row = db.query_one(
            "SELECT value FROM config WHERE key=?", (BankRepo.CACHE_SCHEMA_KEY,))
        if row and str(row["value"]) == BankRepo.CACHE_SCHEMA_VERSION:
            return 0
        conn = db.conn()
        try:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS bank_legacy_v1 "
                "AS SELECT * FROM bank WHERE 0")
            # 只隔离旧字体解码器产生的**在线缓存**（source 为解析器名/online）。
            # 以前写的是 source<>'ai'，把用户手工导入（source='import'）的
            # 题库也一起搬走停用了，升级用户的导入题会「消失」。
            rows = conn.execute(
                "SELECT COUNT(*) FROM bank "
                "WHERE COALESCE(source,'') NOT IN ('ai','import')").fetchone()[0]
            if rows:
                conn.execute(
                    "INSERT INTO bank_legacy_v1 SELECT * FROM bank "
                    "WHERE COALESCE(source,'') NOT IN ('ai','import')")
                conn.execute(
                    "DELETE FROM bank WHERE COALESCE(source,'') NOT IN ('ai','import')")
            conn.execute(
                "INSERT INTO config(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (BankRepo.CACHE_SCHEMA_KEY, BankRepo.CACHE_SCHEMA_VERSION),
            )
            conn.commit()
            return int(rows)
        except Exception:
            conn.rollback()
            raise

    @staticmethod
    def bump_hit(bank_id: int) -> None:
        db.execute("UPDATE bank SET hit_count=hit_count+1 WHERE id=?", (bank_id,))

    @staticmethod
    def clear() -> None:
        db.execute("DELETE FROM bank")

    @staticmethod
    def export_rows() -> list[list[str]]:
        # 第 3 列是选项 JSON：旧版导出不带 options，导出再导入选项文本
        # 就永久丢失了，_format_answer 无法再把字母答案还原成正文。
        return [[d["qtype"], d["stem_raw"], _dumps(d.get("options") or []),
                 d["answer"], d["source"]]
                for d in BankRepo.all_records()]


class WrongRepo:
    @staticmethod
    def add(account_id: int | None, course_ref: int | None, stem: str, options: Sequence[str],
            my_answer: str, right_answer: str, source: str) -> int:
        return db.execute(
            """INSERT INTO wrongbook(account_id,course_ref,stem,options,my_answer,right_answer,source)
               VALUES(?,?,?,?,?,?,?)""",
            (account_id, course_ref, stem, _dumps(list(options)), my_answer, right_answer, source),
        )

    @staticmethod
    def list_all(limit: int = 500) -> list[dict]:
        return [dict(r) for r in db.query(
            "SELECT * FROM wrongbook ORDER BY id DESC LIMIT ?", (limit,)
        )]


# ================================================================== 配置
class ConfigRepo:
    @staticmethod
    def load_all() -> dict[str, str]:
        from ..constants import DEFAULT_CONFIG
        out = dict(DEFAULT_CONFIG)
        for r in db.query("SELECT key,value FROM config"):
            out[r["key"]] = _config_value(r["key"], r["value"])
        return out

    @staticmethod
    def get(key: str, default: str = "") -> str:
        r = db.query_one("SELECT value FROM config WHERE key=?", (key,))
        if r:
            return _config_value(key, r["value"])
        from ..constants import DEFAULT_CONFIG
        return DEFAULT_CONFIG.get(key, default)

    @staticmethod
    def set(key: str, value: Any) -> None:
        raw = _maybe_encrypt_secret(key, str(value))
        db.execute(
            "INSERT INTO config(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, raw),
        )

    @staticmethod
    def set_many(items: dict) -> None:
        rows = [(str(key), _maybe_encrypt_secret(str(key), str(value)))
                for key, value in items.items()]
        c = db.conn()
        try:
            c.executemany(
                "INSERT INTO config(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                rows,
            )
            c.commit()
        except Exception:
            c.rollback()
            raise


# ================================================================== 日志
class LogRepo:
    @staticmethod
    def add(level: str, module: str, message: str, account_id: int | None = None,
            payload: Any = None) -> int:
        return db.execute(
            "INSERT INTO run_log(account_id,level,module,message,payload) VALUES(?,?,?,?,?)",
            (account_id, level, module, message, _dumps(payload) if payload is not None else None),
        )

    @staticmethod
    def tail(limit: int = 300, account_id: int | None = None, level: str | None = None) -> list[dict]:
        sql = "SELECT * FROM run_log WHERE 1=1"
        params: list[Any] = []
        if account_id is not None:
            sql += " AND account_id=?"
            params.append(account_id)
        if level:
            sql += " AND level=?"
            params.append(level)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        return [dict(r) for r in db.query(sql, params)]

    @staticmethod
    def search(limit: int = 1000, account_id: int | None = None,
               level: str | None = None, module: str | None = None,
               query: str = "", offset: int = 0,
               include_payload: bool = False) -> list[dict]:
        """按历史日志筛选，结果按最新优先返回。"""
        if include_payload:
            columns = "*"
        else:
            # 列表页不加载完整 payload；大报文只在用户选中单条时查询。
            columns = ("id, account_id, level, module, "
                       "substr(message, 1, 2000) AS message, created_at")
        sql = f"SELECT {columns} FROM run_log WHERE 1=1"
        params: list[Any] = []
        if account_id is not None:
            sql += " AND account_id=?"
            params.append(account_id)
        if level:
            sql += " AND level=?"
            params.append(level)
        if module:
            sql += " AND module=?"
            params.append(module)
        query = (query or "").strip()
        if query:
            sql += (" AND (message LIKE ? ESCAPE '\\' OR payload LIKE ? ESCAPE '\\'"
                    " OR module LIKE ? ESCAPE '\\' OR created_at LIKE ? ESCAPE '\\')")
            needle = f"%{_like_escape(query)}%"
            params.extend([needle, needle, needle, needle])
        sql += " ORDER BY id DESC LIMIT ? OFFSET ?"
        params.extend([max(1, min(int(limit), 5000)), max(0, int(offset))])
        return [dict(r) for r in db.query(sql, params)]

    @staticmethod
    def get(log_id: int) -> dict | None:
        """读取单条日志的完整 message 与 payload。"""
        row = db.query_one("SELECT * FROM run_log WHERE id=?", (int(log_id),))
        return dict(row) if row else None

    @staticmethod
    def modules() -> list[str]:
        rows = db.query(
            "SELECT DISTINCT module FROM run_log "
            "WHERE module IS NOT NULL AND module<>'' ORDER BY module"
        )
        return [str(r["module"]) for r in rows]

    @staticmethod
    def clear() -> None:
        db.execute("DELETE FROM run_log")

    @staticmethod
    def prune(keep_days: int = 90, keep_latest: int = 100_000) -> int:
        """Bound local history growth without requiring manual maintenance."""
        keep_days = max(1, int(keep_days))
        keep_latest = max(1, int(keep_latest))
        before = db.query_one("SELECT COUNT(*) AS n FROM run_log")["n"]
        db.execute(
            "DELETE FROM run_log WHERE created_at < "
            f"datetime('now','localtime','-{keep_days} days')"
        )
        db.execute(
            "DELETE FROM run_log WHERE id NOT IN "
            "(SELECT id FROM run_log ORDER BY id DESC LIMIT ?)",
            (keep_latest,),
        )
        after = db.query_one("SELECT COUNT(*) AS n FROM run_log")["n"]
        return max(0, int(before) - int(after))


# ================================================================== 自助下单
class OrderRepo:
    """自助下单记录。

    ``courses`` 字段保存下单时的课程快照 JSON（只含课程标识与名称/教师/状态，不含任何进度或密码）；
    学习通密码仅在 account.extra.pwd_enc 加密保存，订单表不存密码。
    """

    @staticmethod
    def _row(r) -> dict:
        d = dict(r)
        try:
            courses = json.loads(d.get("courses") or "[]")
        except (TypeError, ValueError):
            courses = []
        d["courses"] = courses if isinstance(courses, list) else []
        return d

    @staticmethod
    def create(account_id: int, courses: list[dict], note: str = "", created_ip: str = "") -> dict:
        import secrets as _secrets
        import time as _time

        snap = []
        for c in courses:
            snap.append({
                "course_ref": int(c.get("course_ref") or c.get("id") or 0),
                "course_id": str(c.get("course_id") or ""),
                "clazz_id": str(c.get("clazz_id") or ""),
                "name": str(c.get("name") or ""),
                "teacher": str(c.get("teacher") or ""),
                "status": str(c.get("status") or "running"),
            })
        for attempt in range(5):
            order_no = "CS" + _time.strftime("%Y%m%d%H%M%S") + _secrets.token_hex(2).upper()
            try:
                oid = int(db.execute(
                    "INSERT INTO study_order(order_no,account_id,status,courses,course_count,note,created_ip,created_at,updated_at) "
                    "VALUES(?,?, 'pending', ?, ?, ?, ?, datetime('now','localtime'), datetime('now','localtime'))",
                    (order_no, int(account_id), _dumps(snap), len(snap), str(note or "")[:500], str(created_ip or "")[:64]),
                ) or 0)
                if not oid:
                    row = db.query_one("SELECT id FROM study_order WHERE order_no=?", (order_no,))
                    oid = int(row["id"]) if row else 0
                return OrderRepo.get(oid) or {}
            except Exception as exc:  # noqa: BLE001
                if attempt == 4:
                    raise
                if "UNIQUE" not in str(exc).upper():
                    raise
        return {}

    @staticmethod
    def get(order_id: int) -> dict | None:
        r = db.query_one("SELECT * FROM study_order WHERE id=?", (int(order_id),))
        return OrderRepo._row(r) if r else None

    @staticmethod
    def get_by_no(order_no: str) -> dict | None:
        r = db.query_one("SELECT * FROM study_order WHERE order_no=?", (str(order_no or ""),))
        return OrderRepo._row(r) if r else None

    @staticmethod
    def list_recent(limit: int = 200, status: str = "") -> list[dict]:
        limit = max(1, min(500, int(limit or 200)))
        if status:
            rows = db.query("SELECT * FROM study_order WHERE status=? ORDER BY id DESC LIMIT ?", (status, limit))
        else:
            rows = db.query("SELECT * FROM study_order ORDER BY id DESC LIMIT ?", (limit,))
        return [OrderRepo._row(r) for r in rows]

    @staticmethod
    def list_for_account(account_id: int, limit: int = 20) -> list[dict]:
        rows = db.query("SELECT * FROM study_order WHERE account_id=? ORDER BY id DESC LIMIT ?",
                        (int(account_id), max(1, min(100, int(limit or 20)))))
        return [OrderRepo._row(r) for r in rows]

    @staticmethod
    def has_pending(account_id: int) -> dict | None:
        r = db.query_one(
            "SELECT * FROM study_order WHERE account_id=? AND status IN ('pending','approving') ORDER BY id DESC LIMIT 1",
            (int(account_id),),
        )
        return OrderRepo._row(r) if r else None

    @staticmethod
    def set_status(order_id: int, status: str, *, reviewed_by: str = "", remark: str = "",
                   started: bool = False) -> bool:
        sets = ["status=?", "updated_at=datetime('now','localtime')"]
        args: list[Any] = [str(status)]
        if reviewed_by:
            sets.append("reviewed_by=?")
            args.append(str(reviewed_by)[:80])
        if status in ("approved", "rejected"):
            sets.append("reviewed_at=datetime('now','localtime')")
        if remark or status in ("approved", "rejected"):
            sets.append("review_remark=?")
            args.append(str(remark or "")[:500])
        if started:
            sets.append("started_at=datetime('now','localtime')")
        args.append(int(order_id))
        return int(db.execute(f"UPDATE study_order SET {', '.join(sets)} WHERE id=?", tuple(args)) or 0) > 0

    @staticmethod
    def transition(order_id: int, from_statuses: tuple[str, ...], to_status: str, *,
                   reviewed_by: str = "", remark: str = "", started: bool = False) -> bool:
        """带前置状态条件的原子状态迁移；返回是否真的更新了一行。"""
        sets = ["status=?", "updated_at=datetime('now','localtime')"]
        args: list[Any] = [str(to_status)]
        if reviewed_by:
            sets.append("reviewed_by=?")
            args.append(str(reviewed_by)[:80])
        if to_status in ("approved", "rejected"):
            sets.append("reviewed_at=datetime('now','localtime')")
        if remark or to_status in ("approved", "rejected"):
            sets.append("review_remark=?")
            args.append(str(remark or "")[:500])
        if started:
            sets.append("started_at=datetime('now','localtime')")
        marks = ",".join("?" for _ in from_statuses)
        args.append(int(order_id))
        args.extend(str(s) for s in from_statuses)
        return int(db.execute(
            f"UPDATE study_order SET {', '.join(sets)} WHERE id=? AND status IN ({marks})",
            tuple(args)) or 0) > 0

    @staticmethod
    def count_by_status() -> dict[str, int]:
        rows = db.query("SELECT status, COUNT(*) AS n FROM study_order GROUP BY status")
        return {str(r["status"]): int(r["n"]) for r in rows}
