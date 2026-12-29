# -*- coding: utf-8 -*-
"""课程同步：课程列表 → 章节树 → 任务点落库。

性能要点（实测）
- 单请求 RTT 1~2 秒是主要成本：串行抓 64 章要 165 秒；
- 所以章节抓取用**线程池并发**（默认 4），但 SQLite 写入全部集中在调用线程，
  避免多线程写库触发 database is locked；
- 默认**增量**：已有任务点的章节直接跳过，二次同步 1~2 秒完成。
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)
from concurrent.futures import ThreadPoolExecutor, as_completed

from ..constants import DESKTOP_UA, TaskType
from ..core import db
from ..core.http import HttpClient
from ..core.bus import EV_COURSE, EV_PROGRESS, EV_SYNC, bus, emit_log
from ..core.repo import AccountRepo, ChapterRepo, ConfigRepo, CourseRepo, TaskRepo
from .account import AccountSession, account_manager
from .chaoxing_api import ChaoxingAPI

MODULE = "course"


class _CountsUnknown(Exception):
    """服务端只给出章节节点统计、没有任务点汇总数字。"""


class CourseSync:
    def __init__(self, session: AccountSession):
        self.session = session
        self.api: ChaoxingAPI = session.api
        # 增量同步：已成功抓取过任务点的章节直接跳过（桌面批量同步启用；
        # 直接调用 API 默认全量，force=True 可强制刷新）。
        self.incremental_sync = False

    # ---------------------------------------------------------- 课程列表
    def sync_courses(self, include_finished: bool = False) -> list[dict]:
        raw = self.api.get_course_list()
        # ⚠️ 「隐藏已结束课程」是**显示**设置，不能在这里过滤。
        # 旧代码在这里 `continue` 掉 finished/not_started 的课程 → 服务端 25 门
        # 只有 10 门进了本地库，用户看到的就是「部分课程同步不上」（另一部分
        # 根本不是同步失败，是压根没入库，勾都勾不到）。
        # 现在一律入库（保留状态），由界面按设置决定是否显示。
        result = []
        hidden = 0
        for c in raw:
            ref = CourseRepo.upsert(
                account_id=self.session.account_id,
                course_id=c["course_id"], clazz_id=c["clazz_id"],
                name=c["name"], cpi=c.get("cpi", ""), teacher=c.get("teacher", ""),
                status=c.get("status", "running"), raw=c.get("raw", {}),
            )
            c["course_ref"] = ref
            if c.get("status") in ("finished", "not_started"):
                hidden += 1
            result.append(c)
        suffix = (f"（其中 {hidden} 门已结束/未开始，按设置只在界面上隐藏，仍已入库）"
                  if hidden else "")
        emit_log("INFO", MODULE, f"同步课程 {len(result)} 门{suffix}",
                 self.session.account_id)
        bus.emit(EV_COURSE, {"account_id": self.session.account_id,
                             "count": len(result), "courses": result})
        return result

    # ---------------------------------------------------------- 章节 + 任务点
    def sync_course_detail(self, course_ref: int, limit_chapters: int = 0,
                           force: bool = False) -> dict:
        """同步章节与任务点。

        默认每次都会重新拉取选中课程的卡片；启用 ``incremental_sync`` 后，
        已完整抓取并成功落库的章节会跳过，``force=True`` 可强制全量刷新。
        ``TaskRepo.upsert`` 不覆盖本地 status/attempts。
        """
        course = CourseRepo.get(course_ref)
        if not course:
            return {"ok": False, "error": "course_not_found"}
        chapters = self.api.get_chapter_tree(
            course["course_id"], course["clazz_id"], course.get("cpi") or "",
        )
        if not chapters:
            diag = getattr(self.api, "last_chapter_debug", {})
            if diag.get("expired"):
                # 拉章节被跳转登录页 = 会话过期，不是课程没内容。明确报错让用户重新登录。
                emit_log("ERROR", MODULE,
                         f"课程「{course['name']}」拉章节被跳转登录页——会话已过期，请重新登录",
                         self.session.account_id)
                return {"ok": False, "error": "会话已过期，请重新登录"}
            # 只有页面明确是 HTTP 200 且带空课程提示（"暂无章节内容"）才算真的空课；
            # 网络超时 / 5xx / 解析失败不能当空课，否则会覆盖已有进度并让审核提交空单元。
            if not _is_explicit_empty_course(diag):
                emit_log("WARN", MODULE,
                         f"课程「{course['name']}」章节树拉取失败（保留原进度）诊断:{diag}",
                         self.session.account_id)
                return {"ok": False, "error": "章节树拉取失败（网络或页面结构异常），原进度已保留"}
            emit_log("WARN", MODULE,
                     f"课程「{course['name']}」暂无章节内容（教师未发布或课程已归档）"
                     f" 诊断:{diag}",
                     self.session.account_id)
            CourseRepo.set_counts(course_ref, 0, 0, "empty")
            return {"ok": True, "empty": True, "chapters": 0, "tasks": 0}

        target = chapters[:limit_chapters] if limit_chapters else chapters

        # 章节 id → 本地 chapter_ref
        existing_rows = {c["chapter_id"]: c for c in ChapterRepo.list_for_course(course_ref)}
        ex_ids = {k: int(v["id"]) for k, v in existing_rows.items()}
        # 先落章节（不含任务点），保证界面能看到结构。
        # 存量章节也要 upsert：教师改名/重排后 name/idx 要跟着刷新。
        to_fetch: list[dict] = []
        skipped_cached = 0
        for ch in target:
            row = existing_rows.get(ch["chapter_id"])
            cached = bool(self.incremental_sync and not force and row and row.get("synced_at"))
            ch_ref = ChapterRepo.upsert(course_ref, ch["chapter_id"],
                                        ch.get("knowledge_id", ""), ch["name"], ch["idx"])
            ex_ids[ch["chapter_id"]] = ch_ref
            if cached:
                skipped_cached += 1
                continue
            item = dict(ch)
            item["_chapter_ref"] = ch_ref
            to_fetch.append(item)
        if skipped_cached:
            emit_log("INFO", MODULE,
                     f"课程「{course['name']}」增量同步：跳过 {skipped_cached} 个已同步章节，"
                     f"仅刷新 {len(to_fetch)} 章")

        total_tasks = 0
        empty_chapters: list[str] = []
        fetch_failed = 0
        session_expired = False
        if to_fetch:
            workers = int(ConfigRepo.get("sync.concurrency", "4") or 4)
            workers = max(1, min(8, workers))
            emit_log("INFO", MODULE,
                     f"课程「{course['name']}」开始刷新任务点：{len(to_fetch)} 章"
                     f"（并发 {workers}）",
                     self.session.account_id)
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {pool.submit(self._fetch_tasks, course, ch): ch for ch in to_fetch}
                done = 0
                for future in as_completed(futures):
                    ch = futures[future]
                    done += 1
                    try:
                        fetched = future.result()
                    except Exception as exc:
                        emit_log("WARN", MODULE, f"章节抓取失败 {ch['name'][:20]}：{exc}",
                                 self.session.account_id)
                        fetched = {"ok": False, "tasks": [], "truncated": True}
                    tasks = fetched.get("tasks") or []
                    if not fetched.get("ok") or not tasks:
                        # 空章节/抓取失败都要留痕：否则整门课「章节 N 章、
                        # 刷新任务点 0」在日志里毫无原因，只能靠猜。
                        reason = str(fetched.get("error") or "未知原因")
                        empty_chapters.append(f"{ch['name'][:18]}（{reason}）")
                        if not fetched.get("ok"):
                            fetch_failed += 1
                        if "会话已过期" in reason:
                            session_expired = True
                    try:
                        for task in tasks:
                            TaskRepo.upsert(course_ref, ch["_chapter_ref"], task)
                            total_tasks += 1
                        # 服务端删掉的附件要跟着清掉：残留的 pending 任务会永远
                        # 占着计数、每轮被保守入队重跑。只有抓取完整时才敢删，
                        # 截断/失败的结果不能当全量。
                        if fetched.get("ok") and not fetched.get("truncated"):
                            keep = {t["task_key"] for t in tasks}
                            removed = TaskRepo.delete_missing(
                                course_ref, ch["_chapter_ref"], keep,
                                allow_empty=True)
                            if removed:
                                emit_log("INFO", MODULE,
                                         f"清理已删除附件残留 {removed} 条：{ch['name'][:20]}",
                                         self.session.account_id)
                            # 只有抓取、任务写入与残留清理都成功后才能进入增量缓存；
                            # 否则数据库临时写失败会把缺数据的章节永久标记为已同步。
                            ChapterRepo.set_synced(ch["_chapter_ref"])
                    except Exception as exc:
                        emit_log("WARN", MODULE,
                                 f"任务点落库失败 {ch['name'][:20]}：{exc}",
                                 self.session.account_id)
                    bus.emit(EV_SYNC, {
                        "account_id": self.session.account_id, "course_ref": course_ref,
                        "course_name": course["name"], "current": done,
                        "total": len(to_fetch), "chapter": ch["name"],
                    })

        # 会话过期要**在写库之前**拦下：否则下面会拿服务端 0/0 覆盖课程统计、
        # 还会顺手清掉「服务端已删除章节」，把本地课程刷成空壳。
        if session_expired:
            emit_log("ERROR", MODULE,
                     f"课程「{course['name']}」拉任务点时被跳转登录页——会话已过期，"
                     "请重新登录后重试同步",
                     self.session.account_id)
            return {"ok": False, "error": "会话已过期，请重新登录",
                    "chapters": len(target), "tasks": total_tasks}

        # 所有章节的卡片都没抓到时不能继续往下走：后面的「写统计/清理已删除
        # 章节/判空课程」会拿 0 覆盖原有进度。只有服务端明确给出 0 个任务点
        # 才算真没内容；其余一律按抓取失败处理并保留原进度。
        server = {}
        try:
            server = self.api.get_server_progress(course["course_id"], course["clazz_id"]) or {}
        except Exception as exc:
            emit_log("WARN", MODULE, f"读取服务端进度失败：{exc}", self.session.account_id)
        server_authoritative_empty = bool(
            isinstance(server, dict) and server.get("ok")
            and int(server.get("total") or 0) == 0)
        if total_tasks == 0 and fetch_failed and not server_authoritative_empty:
            emit_log("WARN", MODULE,
                     f"课程「{course['name']}」章节任务点全部抓取失败（{fetch_failed} 章），原进度已保留",
                     self.session.account_id)
            return {"ok": False, "error": "章节任务点抓取失败（原进度已保留）",
                    "chapters": len(target), "tasks": 0,
                    "empty_chapters": len(empty_chapters), "skipped": 0}

        counts = self._update_counts(course_ref, write=False)

        # 服务端已删除的章节：级联清掉本地残留（含其任务），否则残留 pending
        # 永远占计数、每轮被保守入队重跑。仅全量同步（未限制章节数）时执行。
        if not limit_chapters:
            try:
                keep_chapters = {str(ch["chapter_id"]) for ch in chapters}
                removed_ch = ChapterRepo.delete_missing(course_ref, keep_chapters)
                removed_orphan = TaskRepo.delete_orphans(course_ref)
                if removed_ch or removed_orphan:
                    emit_log("INFO", MODULE,
                             f"清理已删除章节 {removed_ch} 个、孤儿任务 {removed_orphan} 条",
                             self.session.account_id)
            except Exception as exc:
                emit_log("WARN", MODULE, f"清理残留章节失败：{exc}", self.session.account_id)

        # 以服务端数字覆盖本地统计：本地把任务标 done 不代表学习通认账。
        # 新章节页只有章节节点图标、没有任务点汇总数字时，API 返回的
        # done/total 是节点数而非任务点数，不能写进课程的 total_points；
        # 此时退回本地任务条数口径，保持页面进度可用。
        server_total: int | None = None
        if isinstance(server, dict) and server.get("ok"):
            try:
                if server.get("task_counts_known") is False:
                    emit_log("INFO", MODULE,
                             f"课程「{course['name']}」服务端仅返回章节节点统计 "
                             f"{server.get('node_done', 0)}/{server.get('node_total', 0)}，"
                             "不作为任务点总数写入课程进度",
                             self.session.account_id)
                    raise _CountsUnknown()
                local_done = counts["done"]
                server_total = int(server.get("total") or 0)
                # 状态必须跟着服务端数字走：本地曾经把 66 条任务都标 done 写过
                # 「已完成 66/66」，可服务端只认 7/66，若沿用旧 status=finished，
                # 界面上就成了「7/66 已完成」这种自相矛盾的样子。
                server_status = ("finished"
                                 if server_total and int(server.get("done") or 0) >= server_total
                                 else "running")
                CourseRepo.set_counts(course_ref, server["total"], server["done"],
                                      server_status)
                emit_log("INFO", MODULE,
                         f"课程「{course['name']}」服务端进度：{server['done']}/{server['total']}"
                         f"（本地标完成 {local_done} 个）",
                         self.session.account_id)
                # ⚠️ 不要按「总数差额」回滚任务点。
                # server["done"] 统计的是**任务点**（章节按 video+doc+quiz 全完成才算 1 个），
                # local_done 统计的是**任务条**（一个点可能对应好几条），两者单位不同、
                # 天生对不上。按差额 ORDER BY id DESC 回滚会把刚刷完的视频退回去，
                # 下一轮再刷一遍 → 死循环（实测「2.为什么要创新」被刷了 4 遍）。
                # 真正的假完成只出在测验，交给 StudyEngine._precheck 处理。
                if server["done"] < local_done:
                    emit_log("INFO", MODULE,
                             f"本地 {local_done} 条完成 vs 服务端 {server['done']} 个任务点："
                             f"章节需视频+PPT+测验全部完成才计 1 点，差额属正常，不回滚",
                             self.session.account_id)
            except _CountsUnknown:
                server_total = None
                server = {}
            except Exception as exc:
                emit_log("WARN", MODULE, f"读取服务端进度失败：{exc}", self.session.account_id)
                server_total = None
                server = {}
        if not isinstance(server, dict) or not server.get("ok"):
            # 服务端不可达时才用本地任务条数兜底写入，口径注明是本地统计。
            self._update_counts(course_ref, write=True)
        bus.emit(EV_SYNC, {
            "account_id": self.session.account_id, "course_ref": course_ref,
            "course_name": course["name"], "current": len(to_fetch),
            "total": len(to_fetch), "chapter": "", "finished": True,
        })
        # 服务端 0 个任务点 = 这门课本来就没东西可刷（教师只放了资料/未发布任务点）。
        # 这种情况和「同步失败」必须分开报：否则用户看到满屏
        # 「N 章没抓到任务点」会以为同步坏了，其实是这门课没有任务点。
        no_points = (server_total == 0 and total_tasks == 0) if server_total is not None \
            else (total_tasks == 0 and bool(empty_chapters) and not fetch_failed)
        if no_points:
            try:
                CourseRepo.set_counts(course_ref, 0, 0, "empty")
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)
            node_done = int(server.get("node_done") or 0) if isinstance(server, dict) else 0
            node_total = int(server.get("node_total") or 0) if isinstance(server, dict) else 0
            marks = (f"，章节 {node_done}/{node_total} 已标记完成" if node_total else "")
            emit_log("INFO", MODULE,
                     f"课程「{course['name']}」本课开放 0 个任务点"
                     f"（{len(target)} 章{marks}）——没有可刷内容，不是同步失败",
                     self.session.account_id)
            return {"ok": True, "empty": True, "no_points": True,
                    "chapters": len(target), "tasks": 0, "skipped": 0}
        if empty_chapters:
            head = "；".join(empty_chapters[:3])
            more = f" 等 {len(empty_chapters)} 章" if len(empty_chapters) > 3 else ""
            emit_log("WARN", MODULE,
                     f"课程「{course['name']}」有 {len(empty_chapters)} 章没抓到任务点："
                     f"{head}{more}",
                     self.session.account_id)
        emit_log("INFO", MODULE,
                 f"课程「{course['name']}」同步完成：{len(target)} 章 / 刷新任务点 {total_tasks}"
                 + (f"（{len(empty_chapters)} 章为空，原因见上）" if empty_chapters else ""),
                 self.session.account_id)
        return {"ok": True, "chapters": len(target), "tasks": total_tasks,
                "empty_chapters": len(empty_chapters), "skipped": 0}

    def _fetch_tasks(self, course: dict, chapter: dict) -> dict:
        """在工作线程里跑：只做网络 IO，不碰数据库。

        每个工作线程构造独立的 HttpClient（独立 requests.Session），避免多线程复用
        同一个 Session —— requests 官方声明 Session 非线程安全，高并发下可能 cookie
        jar 污染或连接错乱。Cookie 从账号会话复制，保证鉴权一致。

        返回 ``{ok, tasks, truncated}``：truncated=True 表示结果不完整，
        调用方不得据此做删除校对。
        """
        parent = self.session.api.client
        # 抓不到任务点时**换一条新连接重试一次**：部分课程第一次会拿到登录跳转/
        # 空壳页（Cookie 刚写入、或 keep-alive 连接被服务端提前关掉），
        # 重建 Session 再取往往就正常了。两次都失败才把原因带上去。
        last_error = ""
        cookie_count = 0
        for attempt in (1, 2):
            client = HttpClient(
                cookies=parent.cookies_dict(),
                ua=parent.session.headers.get("User-Agent") or DESKTOP_UA,
                retries=parent.retries,
                jitter=parent.jitter,
            )
            thread_api = ChaoxingAPI(client)
            try:
                cookie_count = len(parent.cookies_dict())
                cards = thread_api.get_cards(
                    course["course_id"], course["clazz_id"],
                    chapter.get("knowledge_id") or chapter["chapter_id"],
                    num=0, cpi=course.get("cpi") or "",
                )
                tasks = cards.get("tasks") if cards.get("ok") else None
                if cards.get("ok") and not tasks and not cards.get("truncated"):
                    # 明确的空章节（卡片解析成功但没有任务点）：无需换连接重试，
                    # 否则大量无任务点章节每轮都会白白多打一次请求，整门同步被拖慢。
                    return {"ok": True, "tasks": [], "truncated": False,
                            "error": str(cards.get("error") or "该章节没有任务点（空章节）")}
                if cards.get("ok") and tasks:
                    for task in tasks:
                        # 视频/音频要补真实时长与 dtoken（cards 里不带）
                        if task["task_type"] in (TaskType.VIDEO.value,
                                                 TaskType.AUDIO.value) \
                                and not task.get("duration"):
                            meta = thread_api.get_video_meta(
                                task.get("object_id") or "",
                                course_id=course["course_id"],
                                clazz_id=course["clazz_id"],
                            )
                            if meta.get("duration"):
                                task["duration"] = float(meta["duration"])
                                task["extra"]["dtoken"] = meta.get("dtoken", "")
                                task["extra"]["video_length"] = meta.get("length", 0)
                    return {"ok": True, "tasks": tasks,
                            "truncated": bool(cards.get("truncated"))}
                last_error = str(cards.get("error") or
                                 ("该章节没有任务点（空章节）" if cards.get("ok")
                                  else "卡片接口未返回任务点"))
            finally:
                client.close()
            if attempt == 1:
                import time as _time

                _time.sleep(0.8)
        return {"ok": False, "tasks": [], "truncated": True,
                "error": f"{last_error}（cookies={cookie_count}）"}

    def sync_all(self, include_finished: bool = False, force: bool = False) -> dict:
        """全量同步（所有课程）。注意：34 门课可能要很久，UI 默认按需同步单门。"""
        courses = self.sync_courses(include_finished=include_finished)
        stat = {"courses": len(courses), "chapters": 0, "tasks": 0, "failed": []}
        for c in courses:
            try:
                r = self.sync_course_detail(c["course_ref"], force=force)
                if r.get("ok"):
                    stat["chapters"] += r.get("chapters", 0)
                    stat["tasks"] += r.get("tasks", 0)
                elif r.get("error"):
                    stat["failed"].append(f"{c['name']}: {r['error']}")
            except Exception as exc:
                stat["failed"].append(f"{c['name']}: {exc}")
                emit_log("ERROR", MODULE, f"课程同步失败：{c['name']} - {exc}",
                         self.session.account_id)
        self._broadcast_progress()
        emit_log("INFO", MODULE,
                 f"账号同步结束：{stat['courses']} 课程 / {stat['tasks']} 任务点",
                 self.session.account_id)
        return stat

    # ---------------------------------------------------------- 内部
    def _update_counts(self, course_ref: int, write: bool = True) -> dict:
        """本地任务条数统计。

        ⚠️ 语义：total_points/done_points 的**权威口径是服务端任务点数**
        （get_server_progress 覆盖写入）。这里的本地条数只是服务端不可达时的
        兜底，所以默认只在调用方明确 fallback 时才落库，避免两种口径
        轮流写把 UI 进度百分比搅得前后不一致。
        """
        counts = TaskRepo.counts(course_ref)
        if write:
            # 服务端读不到时才回落到本地条数，而且**只在这门课还没有服务端数字时**才写。
            # 以前这里直接拿本地条数覆盖：本地把 66 条任务都标 done → 写成 66/66 已完成；
            # 下次同步拿到服务端 7/66 又写回来 → 界面在两者之间来回跳，
            # 用户看到的就是「刷完的课程进度没了」。
            cur = CourseRepo.get(course_ref) or {}
            if not int(cur.get("total_points") or 0):
                CourseRepo.set_counts(course_ref, counts["total"], counts["done"], None)
        return counts

    def _broadcast_progress(self) -> None:
        from .progress import progress_report

        bus.emit(EV_PROGRESS, progress_report(self.session.account_id))


def _is_explicit_empty_course(diag: dict) -> bool:
    """区分「明确的空课程提示」与「网络/状态码/解析失败」。

    只有页面出现明确的「暂无章节/未发布章节」等空课程文案时才算真空课；
    HTTP 200 的空壳页（风控/系统繁忙/页面改版）不能当空课程，否则会把
    已有进度清成 0/0/empty。
    """
    if not isinstance(diag, dict):
        return False
    if diag.get("expired"):
        return False
    return bool(diag.get("explicit_empty"))


def sync_accounts_parallel(account_ids: list[int] | None = None,
                           max_workers: int | None = None,
                           on_progress=None) -> dict:
    """多账号并行同步：每个账号一个工作线程、独立会话，账号内部逐门同步课程。

    - 不同账号同时同步，互不共用 requests.Session；
    - 同一账号的课程按顺序同步（该课程内部仍由 sync_course_detail 用 4 线程抓章节）；
    - 默认只同步在线账号的已启用、未完成/非空课程；已完成和空课程跳过。
    """
    import concurrent.futures as _cf  # noqa: PLC0415

    def _notify(msg: str) -> None:
        if on_progress is not None:
            try:
                on_progress(msg)
            except Exception:  # noqa: BLE001
                pass

    all_accounts = [a for a in AccountRepo.list_all()
                    if str(a.get("state") or "") == "online"]
    if account_ids is not None:
        wanted = {int(x) for x in account_ids}
        all_accounts = [a for a in all_accounts if int(a["id"]) in wanted]
    if max_workers is None:
        try:
            max_workers = int(ConfigRepo.get("sync.account_concurrency", "4") or 4)
        except (TypeError, ValueError):
            max_workers = 4
    max_workers = max(1, min(8, int(max_workers), len(all_accounts) or 1))

    def _one_account(acc: dict) -> dict:
        aid = int(acc["id"])
        label = str(acc.get("remark") or (acc.get("extra") or {}).get("name")
                    or acc.get("uid") or f"账号{aid}")
        session = account_manager.worker_session(aid)
        if session is None:
            return {"account_id": aid, "account_label": label, "ok": False,
                    "error": "账号会话不可用", "courses_total": 0, "courses_ok": 0,
                    "courses_empty": 0, "courses_failed": 0, "tasks": 0, "errors": []}
        sync = CourseSync(session)
        sync.incremental_sync = True   # 多账号批量同步：已成功抓过的章节跳过，加速重复同步
        try:
            _notify(f"多账号同步：{label} 刷新课程列表…")
            try:
                sync.sync_courses()
            except Exception as exc:  # noqa: BLE001
                emit_log("WARN", MODULE, f"账号 {label} 刷新课程列表失败：{str(exc)[:100]}", aid)
            courses = CourseRepo.list_for_account(aid, enabled_only=True)
            refs = [int(c["id"]) for c in courses
                    if str(c.get("status") or "") not in ("finished", "empty")]
            ok = empty = failed = tasks = 0
            errors: list[str] = []
            for idx, ref in enumerate(refs, 1):
                cname = str((CourseRepo.get(ref) or {}).get("name") or f"课程#{ref}")[:20]
                _notify(f"多账号同步：{label} 第 {idx}/{len(refs)} 门 — {cname}")
                try:
                    r = sync.sync_course_detail(ref)
                except Exception as exc:  # noqa: BLE001
                    r = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
                if r.get("ok"):
                    ok += 1
                    tasks += int(r.get("tasks") or 0)
                    if r.get("empty"):
                        empty += 1
                else:
                    failed += 1
                    errors.append(f"课程#{ref}：{str(r.get('error') or '同步失败')[:80]}")
            return {"account_id": aid, "account_label": label, "ok": failed == 0,
                    "error": "；".join(errors[:3]), "courses_total": len(refs),
                    "courses_ok": ok, "courses_empty": empty, "courses_failed": failed,
                    "tasks": tasks, "errors": errors}
        except Exception as exc:  # noqa: BLE001
            return {"account_id": aid, "account_label": label, "ok": False,
                    "error": f"{type(exc).__name__}: {exc}", "courses_total": 0,
                    "courses_ok": 0, "courses_empty": 0, "courses_failed": 0,
                    "tasks": 0, "errors": []}
        finally:
            try:
                session.close()
            except Exception:  # noqa: BLE001
                pass

    results: list[dict] = []
    if all_accounts:
        emit_log("INFO", MODULE,
                 f"多账号同步开始：{len(all_accounts)} 个账号并发上限 {max_workers}"
                 f"（同一账号内部逐门同步）")
        with _cf.ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {pool.submit(_one_account, a): a for a in all_accounts}
            for fut in _cf.as_completed(futures):
                try:
                    results.append(fut.result())
                except Exception as exc:  # noqa: BLE001
                    a = futures[fut]
                    results.append({"account_id": int(a["id"]), "account_label": str(a.get("remark") or ""),
                                    "ok": False, "error": f"{type(exc).__name__}: {exc}",
                                    "courses_total": 0, "courses_ok": 0, "courses_empty": 0,
                                    "courses_failed": 0, "tasks": 0, "errors": []})
    results.sort(key=lambda r: int(r.get("account_id") or 0))
    total_ok = sum(int(r.get("courses_ok") or 0) for r in results)
    total_failed = sum(int(r.get("courses_failed") or 0) for r in results)
    total_tasks = sum(int(r.get("tasks") or 0) for r in results)
    emit_log("INFO" if not any(not r.get("ok") for r in results) else "WARN", MODULE,
             f"多账号同步结束：{len(results)} 个账号 / 成功 {total_ok} 门 / 失败 {total_failed} 门 / 任务点 {total_tasks}")
    return {"ok": all(r.get("ok") for r in results), "accounts_count": len(results),
            "courses_ok": total_ok, "courses_failed": total_failed,
            "tasks": total_tasks, "accounts": results}


def classify_task_type(name: str, type_field: str) -> str:
    """附件类型 → TaskType，兼容学习通各种命名。"""
    text = f"{name} {type_field}".lower()
    if "insertbbs" in text or "bbs" in text or "讨论" in text:
        return TaskType.DISCUSSION.value
    if "insertaudio" in text or "音频" in text or "audio" in text or text.strip().endswith((".wav", ".mp3", ".m4a")):
        return TaskType.AUDIO.value
    if "视频" in text or "video" in text:
        return TaskType.VIDEO.value
    if "测验" in text or "quiz" in text:
        return TaskType.QUIZ.value
    if "作业" in text or "homework" in text:
        return TaskType.HOMEWORK.value
    if "ppt" in text or "课件" in text:
        return TaskType.PPT.value
    if "文档" in text or "doc" in text or "pdf" in text:
        return TaskType.DOCUMENT.value
    if "签到" in text or "sign" in text:
        return TaskType.SIGNIN.value
    return TaskType.UNKNOWN.value
