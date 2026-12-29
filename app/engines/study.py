# -*- coding: utf-8 -*-
"""刷课执行引擎：API 优先 + 页面兜底。

单账号 × 单课程 = 一次 ``run_course``，内部按章节顺序遍历任务点：

    PENDING ──dispatch──> 视频上报 / 文档标记 / 测验答题 ──> 服务端校验 ──> DONE
                              │
                              ├─ API 连续失败/风控 ──> NeedPageFallback ──> 页面模式重跑
                              └─ 不可恢复 ──> FAILED（记日志，继续下一个）

中断语义：``PauseGate`` 上挂暂停/停止；任何阻塞点都走 ``gate.wait()``，
所以「暂停/继续/停止」对整个引擎是即时生效的。
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)
import random
import threading
import time
from typing import Callable

from ..constants import AnswerSource, RunMode, TaskState, TaskType
from ..core import db
from ..core.bus import EV_PROGRESS, EV_TASK, bus, emit_log
from ..core.repo import ChapterRepo, ConfigRepo, CourseRepo, TaskRepo
from .account import AccountSession
from .answer import AnswerEngine
from .progress import (
    clear_checkpoint,
    course_progress,
    load_checkpoint,
    progress_report,
    save_checkpoint,
)

MODULE = "study"

#: 「跳过 = 终态」的唯一判据：命中这些原因的任务不会被 precheck 复活重跑。
#: 漏掉的类别每轮都会重新排队白跑一次（403 作业、作图题、问卷等）。
FINAL_SKIP_HINT = ("已提交", "stuStatus", "缺少 knowledge_id", "作业不可访问",
                   "含不支持作答", "内容展示页", "问卷", "非任务点")

#: 仅由「本地已完成/卡片标记」快速判断得出、并未真正在本账号答题页确认过的
#: 提交标记；历史版本曾跨账号误用它判定已交卷，导入/旧库需要识别并重查。
_QUIZ_SUBMITTED_SENTINEL = "已提交（服务端确认已交卷）"

#: 同一轮内重试没有意义的错误标记（缺少 workId、服务端状态未知/未确认、
#: 漏题保护拒绝提交等结构性失败）。命中即 FAILED 收尾，等下一轮 precheck。
_PERMANENT_ERRORS = ("缺少 workId", "remote_unknown", "remote_not_confirmed",
                     "漏题保护", "未启用任何答题来源", "题目完整性校验失败")


def _manual_skip_reason(task: dict) -> str:
    """判断任务是否属于「自动重试也无法完成、必须人工处理」的类型。

    命中返回原因（由 _dispatch 以 ``skipped:<原因>`` 抛出，直接标记 skipped、不重试、不计失败）；
    不命中返回空串。问卷/投票（insertvote）仍由 _do_survey 自动处理，不在此列。
    """
    ttype = str(task.get("task_type") or TaskType.UNKNOWN.value)
    title = str(task.get("title") or "").strip()
    low = title.lower()
    extra = task.get("extra") or {}
    module = str(extra.get("module") or extra.get("raw_type") or "")
    if module == "insertvote" or any(k in title for k in ("调查问卷", "问卷", "调查表", "表单")):
        return ""
    if module == "insertbbs":
        return ""      # 讨论题由 _do_bbs 自动回复完成（不再统一按需人工跳过）
    if "交互动画" in title or (low.endswith(".zip") and any(k in low for k in ("h5", "动画", "互动"))):
        return "需人工处理：H5交互动画（.zip），程序不支持自动操作交互动画，请在学习通页面手动点完"
    if ttype in (TaskType.VIDEO.value, TaskType.AUDIO.value) and any(
            k in title for k in ("拍摄成小视频", "拍摄小视频", "拍成小视频", "拍摄视频", "录制视频", "上传视频")):
        return "需人工处理：需要拍摄/上传视频的作业（页面没有可播放的视频源）"
    if ttype == TaskType.UNKNOWN.value:
        return "需人工处理：课程活动/讨论/思考题类任务，程序不支持自动作答/提交，请在学习通页面完成"
    return ""


def _task_type_counts(items) -> dict[str, int]:
    """统计任务列表中各任务类型的数量（用于日志输出）。"""
    out: dict[str, int] = {}
    for t in items or []:
        k = str(t.get("task_type") or TaskType.UNKNOWN.value)
        out[k] = out.get(k, 0) + 1
    return out


def _format_type_counts(counts: dict[str, int]) -> str:
    """把任务类型统计格式化为固定顺序的中文日志片段。"""
    labels = [
        ("video", "视频"),
        ("audio", "音频"),
        ("discussion", "讨论"),
        ("document", "文档"),
        ("ppt", "课件"),
        ("quiz", "测验"),
        ("homework", "作业"),
        ("read", "阅读"),
        ("signin", "签到"),
        ("unknown", "其他/未知"),
    ]
    parts = []
    used = set()
    for key, label in labels:
        n = int(counts.get(key, 0) or 0)
        if n:
            parts.append(f"{label} {n}")
            used.add(key)
    for key, n in counts.items():
        if key not in used and int(n or 0):
            parts.append(f"{key} {int(n or 0)}")
    return " / ".join(parts) if parts else "无"


def _chapter_order(value) -> int:
    """章节序号允许从 0 开始；不能用 ``value or 999`` 把第一章变成末尾。"""
    try:
        return int(value) if value is not None else 999
    except (TypeError, ValueError):
        return 999


def _safe_float(value, default: float = 0.0) -> float:
    """脏值转 float（"134s"/None/NaN 都不许炸）。"""
    try:
        out = float(value)
        return out if out == out else default   # NaN 检查
    except (TypeError, ValueError):
        return default


# ------------------------------------------------------------------ 异常
class TaskAborted(Exception):
    """用户停止/账号熔断导致的中断。"""


class NeedPageFallback(Exception):
    """API 模式不可用，需要切页面模式。"""


class TaskFailed(Exception):
    """任务不可恢复失败。"""


class IdentityVerificationRequired(Exception):
    """学习通要求账号本人完成人脸/身份验证，课程应暂停等待人工处理。"""


class FuseTripped(Exception):
    """单账号连续失败达到熔断阈值。"""


# ------------------------------------------------------------------ 暂停门
class PauseGate:
    """跨线程的暂停/继续/停止开关。"""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._event.set()
        self._stopped = False
        self._lock = threading.Lock()

    def pause(self) -> None:
        with self._lock:
            self._event.clear()

    def resume(self) -> None:
        with self._lock:
            self._stopped = False
            self._event.set()

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
            self._event.set()

    @property
    def stopped(self) -> bool:
        return self._stopped

    @property
    def paused(self) -> bool:
        return not self._event.is_set() and not self._stopped

    def wait(self, timeout: float | None = None) -> bool:
        """阻塞至恢复；``timeout=None`` 表示一直等；返回 False 表示已被停止。"""
        # 注意：timeout=0 是「有限等待」而不是无限等——用 is None 判断，
        # 否则 sleep() 收尾的 wait(0) 在暂停态会死循环。
        deadline = None if timeout is None else time.time() + timeout
        while not self._event.is_set():
            if self._stopped:
                return False
            if deadline is not None and time.time() > deadline:
                return True
            self._event.wait(0.2 if deadline is None
                             else min(0.2, max(0.01, deadline - time.time())))
        return not self._stopped

    def sleep(self, seconds: float) -> bool:
        """可中断睡眠，暂停期间不消耗睡眠时间；返回 False 表示被停止。"""
        end = time.time() + max(0.0, seconds)
        while True:
            if self._stopped:
                return False
            if not self._event.is_set():
                # 暂停时长顺延到 end 上，恢复后把剩余睡眠补完
                paused_at = time.time()
                if not self.wait(None):
                    return False
                end += time.time() - paused_at
                continue
            now = time.time()
            if now >= end:
                return True
            self._event.wait(min(0.5, end - now))


# ------------------------------------------------------------------ 引擎
class StudyEngine:
    """单账号会话上的刷课执行器。"""

    def __init__(
        self,
        session: AccountSession,
        config: dict[str, str] | None = None,
        gate: PauseGate | None = None,
        page_executor: Callable[[dict, dict], bool] | None = None,
    ):
        self.session = session
        self.api = session.api
        self.config = config or ConfigRepo.load_all()
        self.gate = gate or PauseGate()
        self.page_executor = page_executor
        self.answer_engine = AnswerEngine(self.config, session)

        def _num(key: str, default: float) -> float:
            # 配置被写成 "3次"/"3.5s" 等脏值时退回默认，不能让整个单元炸掉。
            try:
                return float(self.config.get(key, default) or default)
            except (TypeError, ValueError):
                return default

        self.video_interval = _num("study.video_interval", 30.0)
        # 间隔=0 会让 600s 视频背靠背上报 600 条，必被限流/熔断。
        self.video_interval = min(300.0, max(1.0, self.video_interval))
        self.jitter = _num("study.jitter_ratio", 0.2)
        self.retry_times = int(_num("study.retry_times", 3.0))
        self.retry_times = max(0, min(10, self.retry_times))
        # 熔断阈值在 run_course 内用局部 fuse 读取，这里不再另存（避免两处默认值不一致）
        self.verify_on_complete = self.config.get("study.verify_on_complete", "1") == "1"
        self.mode = RunMode.API

    def close(self) -> None:
        """释放答题引擎的在线搜题 Session 等资源（每个单元一个引擎，不关会泄漏连接池）。"""
        try:
            self.answer_engine.close()
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True)

    # ============================================================== 课程级
    # ---------------------------------------------------------- 开跑前校对
    def _precheck(self, course: dict) -> dict:
        """开跑前查服务端真实进度，并修复可证明的本地状态偏差。

        以前这里会自动重置「可疑完成」，结果把已经刷完的视频退回 pending，
        下一轮又刷一遍（用户实测「2.为什么要创新」被刷了 4 遍）。原因是两个数字
        量纲不同：server['done'] 是任务点（章节 video+doc+quiz 全完成才计 1 个），
        local_done 是任务条数，天生对不上，按差额回滚必然是错的。

        现在的原则：本地 done 只有在服务端没有反证时才保留。
        - 视频/文档：秒刷拿到 isPassed=true 才算完成，可信
        - 测验：提交返回 success 才标 done，可信
        - 若章节服务端仍 pending>0，且卡片是 job=true、远端未完成，
          则把本地假完成的视频/文档重置为 pending，下一轮会重新执行。

        _do_quiz 里还有一层 `_submitted_state`（stuStatus/submit/isFiled）兜底，
        即使真有漏网的重复任务，到提交那一步也会被识别并跳过。
        """
        acc = self.session.account_id
        try:
            prog = self.api.get_server_progress(course["course_id"], course["clazz_id"])
        except Exception as exc:
            message = f"服务端进度查询失败：{str(exc)[:80]}"
            emit_log("WARN", MODULE, message + "（本轮不执行）", acc)
            return {"done": -1, "total": -1, "fixed": 0,
                    "pending_task_ids": None, "error": message}
        if not prog.get("ok"):
            message = "服务端进度不可用，无法生成可信待办队列"
            emit_log("WARN", MODULE, message + "（本轮不执行）", acc)
            return {"done": -1, "total": -1, "fixed": 0,
                    "pending_task_ids": None, "error": message}

        done = prog.get("done")
        total = prog.get("total")
        tasks = TaskRepo.list_for_course(course["id"])
        local_done = [t for t in tasks if t.get("status") == "done"]
        pending = [t for t in tasks if t.get("status") not in ("done", "skipped")]

        # 清掉上次中断留下的 running（不清理会一直卡在这个状态不排队）
        stuck = [t for t in tasks if t.get("status") == "running"]
        for t in stuck:
            TaskRepo.set_status(int(t["id"]), TaskState.PENDING.value)
        if stuck:
            emit_log("INFO", MODULE,
                     f"清理 {len(stuck)} 个上次中断残留的运行中任务", acc)

        # skipped 的任务不在待完成队列里，永远不会再跑。这几类**保持跳过**
        # （重试也没意义）：已提交过、作业未发布/已截止(403/404)、非测验类作业、
        # 作图/上传/录音等永久答不了的题型。其余（接口无数据、答案未命中）
        # 重新排队再试一次——否则「2.1 那个作业一次都没提交」会被 skipped
        # 掩盖，看起来像做完了。
        # ⚠️ 这个元组是「跳过=终态」的唯一判据：漏掉的类别每轮 precheck 都会
        # 复活重跑。403 作业每轮白开一次浏览器（20-40s）再被跳过，永不收敛；
        # 作图题同理。所有「结构性不可能完成」的 skip 原因都必须能被这里匹配。
        FINAL_SKIP = FINAL_SKIP_HINT
        revived = 0
        for t in tasks:
            if t.get("status") != "skipped":
                continue
            err = str(t.get("last_error") or "")
            if any(k in err for k in FINAL_SKIP):
                continue
            TaskRepo.set_status(int(t["id"]), TaskState.PENDING.value)
            revived += 1
        if revived:
            emit_log("INFO", MODULE,
                     f"重新排队 {revived} 个之前跳过的任务（不含已提交的）", acc)

        # 本地缓存里缺少 knowledge_id 的任务既无法核对服务端状态、也拼不出
        # 上报参数：显式跳过并记录原因，别让它永远卡在 pending 里没人管。
        for t in tasks:
            if t.get("status") in ("done", "skipped"):
                continue
            if str(t.get("knowledge_id") or "").strip():
                continue
            emit_log("WARN", MODULE,
                     f"任务缺少 knowledge_id，无法核对服务端状态，标记跳过："
                     f"{str(t.get('title') or '')[:36]}", acc)
            TaskRepo.set_status(int(t["id"]), TaskState.SKIPPED.value,
                                "缺少 knowledge_id，无法核对")

        emit_log("INFO", MODULE,
                 f"进度校对：服务端 {done}/{total} 个任务点，"
                 f"本地 {len(local_done)} 条完成 / {len(pending)} 条待处理", acc)

        healed = 0
        complete_kids = {
            str(kid) for kid, left in (prog.get("pending_by_kid") or {}).items()
            if int(left or 0) == 0
        }
        if complete_kids:
            for t in tasks:
                kid = str(t.get("knowledge_id") or "")
                if kid not in complete_kids or t.get("status") == "done":
                    continue
                # ⚠️ 章节任务点完成只代表「这一章的 PPT+视频」等都做完了，
                # **不等于测验交过卷**。以前这里把整章所有任务（含测验）一律标
                # done，产生了大量假完成：题一道没答却显示已完成、之后还被
                # 反复跳过。测验/作业一律不参与这个推导。
                if t.get("task_type") in (TaskType.QUIZ.value,
                                          TaskType.HOMEWORK.value):
                    continue
                TaskRepo.set_status(int(t["id"]), TaskState.DONE.value,
                                    "服务端章节任务点已完成，本地校准")
                healed += 1

        # 服务端为准：之前由「章节完成」推导出来的假 done 一律退回待处理，
        # 让测验真的去答题页核对再交卷。
        for t in tasks:
            if t.get("task_type") not in (TaskType.QUIZ.value,
                                          TaskType.HOMEWORK.value):
                continue
            if t.get("status") != "done":
                continue
            if "本地校准" not in str(t.get("last_error") or ""):
                continue
            TaskRepo.set_status(int(t["id"]), TaskState.PENDING.value,
                                "假完成（章节推导）已撤销，待服务端核对")
            emit_log("INFO", MODULE,
                     f"撤销假完成：{str(t.get('title'))[:34]} 章节完成≠测验已交，重新排队", acc)

        # 双向校对：对本地待处理章节，以及服务端仍 pending 的章节回查卡片。
        # 这是「刷过的还会再刷」的真正解法——你手动在网页拖完的视频、
        # 或者历史回滚错的状态，服务端早就认了，本地却还排着队。
        # 同时修复旧版页面假完成：PPT 本地 done，但服务端仍是 job=true 且未完成。
        tasks = TaskRepo.list_for_course(course["id"])
        todo_kids = {str(t.get("knowledge_id") or "") for t in pending}
        todo_kids -= complete_kids
        todo_kids.discard("")
        # 服务端汇总未满时，本地标 done 的任务也必须回查：新章节页可能不再
        # 输出 pending_by_kid（只有 done/total 汇总），只回查本地待办会让
        # 假完成的视频/文档永久跳过。测验/作业不回查，避免已交卷被重交。
        server_done = int(prog.get("done") or 0)
        server_total = int(prog.get("total") or 0)
        if server_total > 0 and server_done < server_total:
            todo_kids |= {
                str(t.get("knowledge_id") or "") for t in tasks
                if t.get("status") == TaskState.DONE.value
                and (t.get("task_type") not in (TaskType.QUIZ.value, TaskType.HOMEWORK.value)
                     or str(t.get("last_error") or "") == _QUIZ_SUBMITTED_SENTINEL)
            }
        todo_kids -= complete_kids
        todo_kids.discard("")
        incomplete_kids = {
            str(kid) for kid, left in (prog.get("pending_by_kid") or {}).items()
            if isinstance(left, int) and left > 0
        }
        repaired = 0
        unknown_queued = 0
        pending_task_ids: set[int] = set()
        card_errors: list[str] = []
        for kid in sorted(todo_kids | incomplete_kids):
            try:
                cards = self.api.get_cards(course["course_id"], course["clazz_id"],
                                           kid, num=0)
            except Exception as exc:
                card_errors.append(f"{kid}: {exc}")
                emit_log("WARN", MODULE,
                         f"章节 {kid} 的任务点回查失败：{str(exc)[:80]}", acc)
                continue
            remote_by_key = {
                str(t.get("task_key") or ""): t
                for t in (cards.get("tasks") or [])
                if t.get("task_key")
            }
            for t in tasks:
                if str(t.get("knowledge_id") or "") != kid:
                    continue
                remote = remote_by_key.get(str(t.get("task_key") or ""))
                state = self.api.task_completion(remote)
                # 旧版本跨账号误判留下的假“已提交”：本地 done 但服务端章节仍待完成，
                # 且卡片没有明确已提交证据。退回 pending 让浏览器打开作业页真正核对：
                # 真已交会由 stuStatus 再判 done，未交则正常作答提交。
                if (t.get("task_type") in (TaskType.QUIZ.value, TaskType.HOMEWORK.value)
                        and t.get("status") == TaskState.DONE.value
                        and str(t.get("last_error") or "") == _QUIZ_SUBMITTED_SENTINEL
                        and state is not True):
                    TaskRepo.set_status(int(t["id"]), TaskState.PENDING.value,
                                        "旧版本地“已提交”标记待复核，重新打开作业页确认")
                    pending_task_ids.add(int(t["id"]))
                    repaired += 1
                    emit_log("WARN", MODULE,
                             f"复核疑似假完成（跨账号已提交标记）：{str(t.get('title') or '')[:36]}",
                             acc)
                    continue
                if t.get("status") != "done" and state is True:
                    TaskRepo.set_status(int(t["id"]), TaskState.DONE.value,
                                        "服务端已完成，本地校准")
                    healed += 1
                    emit_log("INFO", MODULE,
                             f"校准：{t['title'][:34]} 服务端已完成 → 本地标回完成", acc)
                    continue
                if state is False:
                    # 测验/作业已交卷不可重做：卡片字段常常滞后，不能因为
                    # 「卡片没翻牌」就把已交卷的题重新排队（重交会被判作答异常）。
                    if (t.get("task_type") in (TaskType.QUIZ.value,
                                               TaskType.HOMEWORK.value)
                            and t.get("status") == "done"):
                        continue
                    pending_task_ids.add(int(t["id"]))
                    if t.get("status") == "done":
                        repaired += 1
                        emit_log(
                            "WARN", MODULE,
                            f"纠正假完成：{t['title'][:36]} 服务端仍未完成，重新排队",
                            acc,
                        )
                    TaskRepo.set_status(
                        int(t["id"]), TaskState.PENDING.value,
                        "服务端仍待完成：纠正旧版本地假完成",
                    )
                elif state is None and t.get("status") != "done":
                    # 服务端状态未知（卡片缺字段/task_key 漂移）：保守入队跑一次，
                    # 否则这些任务永远没人碰，课程永远显示未完成
                    pending_task_ids.add(int(t["id"]))
                    unknown_queued += 1
        if healed:
            emit_log("INFO", MODULE, f"反向校对完成：{healed} 个任务点不用再刷", acc)
        if repaired:
            emit_log("WARN", MODULE,
                     f"本地状态校验：{repaired} 个任务被服务端判定未完成，已重新排队",
                     acc)
        if unknown_queued:
            emit_log("WARN", MODULE,
                     f"{unknown_queued} 个任务服务端状态未知，已保守入队重试", acc)

        error = ""
        if card_errors:
            error = f"{len(card_errors)} 个章节任务点回查失败，本次不能视为完整校对"
        return {"done": done, "total": total, "fixed": healed + repaired,
                "pending_by_kid": prog.get("pending_by_kid") or {},
                "pending_task_ids": pending_task_ids,
                "error": error}

    def _quiz_looks_submitted(self, course: dict, task: dict) -> bool:
        """不解浏览器，判断这个测验是否已交过。

        用 get_cards 拿章节卡片，看对应 attachment 的完成标记
        （isFiled / jobFinish 任一为真就算交过）。
        查不到时返回 False —— 让 _do_quiz 开页面再确认一次，
        那边有 stuStatus 兜底，不会重复提交。
        """
        kid = str(task.get("knowledge_id") or "")
        oid = str(task.get("object_id") or "")
        if not kid:
            return False
        extra = task.get("extra") or {}
        workid = str(extra.get("workid") or "")
        # 同一份作业常被同步进多个章节，各存一条 task：一份 done、其余仍 pending，
        # 于是每轮都把「已完成的作业」重新提交一遍。只要这个 workid 在任意章节
        # **真提交成功**（last_error 为空），就当成已交卷。
        # ⚠️ 必须排除「本地校准」那种假 done（服务端章节任务点完成 ≠ 测验交过），
        # 否则会把根本没答过的测验直接跳过——用户看到的「假作答」。
        if workid:
            try:
                account_id = int(getattr(self.session, "account_id", 0) or 0)
                course_ref = int(course.get("id") or course.get("course_ref") or 0)
                if account_id and course_ref:
                    # 必须限定在同一账号（且同一门课）：同一门课的 workid 对所有
                    # 学生都一样，旧查询全表匹配会把别人的“已提交”当成自己已交，
                    # 导致未作答的账号直接跳过测验、服务端章节永远差 1 个任务点。
                    ran = db.query_one(
                        "SELECT COUNT(*) AS n FROM task t JOIN course c ON c.id=t.course_ref "
                        "WHERE t.id<>? AND c.account_id=? AND t.course_ref=? "
                        "AND t.status='done' AND t.task_type IN ('quiz','homework') "
                        "AND t.extra LIKE ? "
                        "AND (t.last_error IS NULL OR t.last_error='' "
                        "     OR t.last_error LIKE '%已提交%' OR t.last_error LIKE '%已批阅%')",
                        (int(task["id"]), account_id, course_ref, f'%"{workid}"%'))
                    if ran and int(ran["n"]) > 0:
                        return True
            except Exception:  # noqa: BLE001
                pass
        prop = extra.get("property") or {}
        jobid = str(prop.get("jobid") or extra.get("workid") or "")
        try:
            cards = self.api.get_cards(course["course_id"], course["clazz_id"], kid, num=0)
        except Exception:
            return False
        for remote in cards.get("tasks") or []:
            if not isinstance(remote, dict):
                continue
            remote_oid = str(remote.get("object_id") or "")
            remote_jobid = str(remote.get("job_id") or "")
            if not ((oid and remote_oid == oid) or (jobid and remote_jobid == jobid)):
                continue
            if self.api.task_completion(remote) is True:
                return True
        return False

    def _print_chapter_plan(self, course: dict, tasks: list[dict],
                            pending_by_kid: dict | None = None,
                            queue_tasks: list[dict] | None = None,
                            server: tuple[int, int] | None = None) -> None:
        """按章节列出每个任务点的完成情况，刷课之前先让人看清全貌。

        输出形如::

            →   1. 1.1.3 创新思维的基本特点   视频 0/1✗  PPT 0/1✗
            ✓   2. 1.1.1 什么是创新          视频 1/1✓  PPT 1/1✓
            ──── 待完成：视频 20 个 / PPT 17 个 / 作答 0 个（已完成的不会再刷）────

        已完成的不再刷，只跑标 ✗ 的那些。
        """
        acc = self.session.account_id
        pending_by_kid = pending_by_kid or {}
        groups: dict[str, list[dict]] = {}
        for t in tasks:
            groups.setdefault(str(t.get("chapter_ref") or ""), []).append(t)

        def stat(items: list[dict], kinds: tuple[str, ...]) -> tuple[int, int]:
            sub = [t for t in items if t.get("task_type") in kinds]
            if not sub:
                return 0, 0
            # 只有 done 和「已提交过的 skipped」算完成。
            # 403 / 非测验 / 不支持题型 造成的 skipped 是「没做」，不能显示 ✓
            # （否则「作答 1/1✓」会掩盖「这题一次都没提交」的事实）
            def is_really_done(t: dict) -> bool:
                st = t.get("status")
                if st == "done":
                    return True
                if st == "skipped":
                    err = str(t.get("last_error") or "")
                    return ("已提交" in err or "stuStatus" in err
                            or "已跳过" in err and "已提交" in err)
                return False

            done = sum(1 for t in sub if is_really_done(t))
            return done, len(sub)

        emit_log("INFO", MODULE,
                 f"──── 章节附件清单：{course.get('name', '')}"
                 f"（{len(groups)} 章 / {len(tasks)} 个附件）────", acc)
        need_video = need_audio = need_disc = need_other = need_doc = need_quiz = 0
        rows: list[tuple[int, str]] = []
        for _key, items in groups.items():
            name = (items[0].get("chapter_name") or "").strip() or "（未命名章节）"
            order = _chapter_order(items[0].get("chapter_idx"))
            display_no = order + 1 if order != 999 else 999
            vd, vt = stat(items, ("video",))
            ad, at = stat(items, ("audio",))
            bd, bt = stat(items, ("discussion",))
            od, ot = stat(items, ("unknown", "read"))
            dd, dt = stat(items, ("document", "ppt"))
            qd, qt = stat(items, ("quiz", "homework"))
            kid = str(items[0].get("knowledge_id") or "")
            left = pending_by_kid.get(kid)
            parts = []
            if vt:
                parts.append(f"附件视频 {vd}/{vt}{'✓' if vd >= vt else '✗'}")
                need_video += max(0, vt - vd)
            if at:
                parts.append(f"附件音频 {ad}/{at}{'✓' if ad >= at else '✗'}")
                need_audio += max(0, at - ad)
            if bt:
                parts.append(f"附件讨论 {bd}/{bt}{'✓' if bd >= bt else '✗'}")
                need_disc += max(0, bt - bd)
            if ot:
                parts.append(f"附件其他 {od}/{ot}{'✓' if od >= ot else '✗'}")
                need_other += max(0, ot - od)
            if dt:
                parts.append(f"附件PPT {dd}/{dt}{'✓' if dd >= dt else '✗'}")
                need_doc += max(0, dt - dd)
            if qt:
                parts.append(f"附件作答 {qd}/{qt}{'✓' if qd >= qt else '✗'}")
                need_quiz += max(0, qt - qd)
            if isinstance(left, int) and left > 0:
                parts.append(f"服务端待完成 {left}")
            elif isinstance(left, int) and left == 0 and qt > qd:
                # 服务端这个章节节点已打勾（icon_yiwanc）：本地残留的「作答未提交」不是待办，
                # 本轮不会去碰它们（precheck 只回查服务端仍未完成的章节）。
                parts.append("（服务端该章已通过，作答不再处理）")
            if not parts:
                continue
            all_done = left == 0 if isinstance(left, int) else all(
                p.endswith("✓") for p in parts if not p.startswith("服务端"))
            mark = "✓" if all_done else "→"
            rows.append((
                order,
                f" {mark} {display_no:>3}. {name[:30]:32} " + "  ".join(parts),
            ))

        for _idx, line in sorted(rows):
            emit_log("INFO", MODULE, line, acc)
        if queue_tasks is None:
            # 兼容旧调用（只给了全量任务）：照旧给本地记录口径，明确标注「别当待办数」
            server_left = sum(v for v in pending_by_kid.values() if isinstance(v, int))
            suffix = f"；服务端合计 {server_left} 个任务点" if pending_by_kid else ""
            emit_log("INFO", MODULE,
                     f"──── 本地待处理附件：视频 {need_video} 个 / 音频 {need_audio} 个 / 讨论 {need_disc} 个 / 其他 {need_other} 个 / "
                     f"PPT {need_doc} 个 / 作答 {need_quiz} 个{suffix}（✓ 的不会再刷）────", acc)
            return
        # 新口径：直接数「本轮真正要跑的任务」（precheck 卡片核对后的队列），
        # 不再拿本地任务表的未完成条数冒充待办（那里面混着服务端已通过/永久跳过的记录）。
        q = list(queue_tasks)
        qv = sum(1 for t in q if t.get("task_type") == "video")
        qa = sum(1 for t in q if t.get("task_type") == "audio")
        qd = sum(1 for t in q if t.get("task_type") == "discussion")
        qdoc = sum(1 for t in q if t.get("task_type") in ("document", "ppt"))
        qq = sum(1 for t in q if t.get("task_type") in ("quiz", "homework"))
        qother = len(q) - qv - qa - qd - qdoc - qq
        srv = ""
        try:
            if server and int(server[1]) >= 0:
                srv = f"；服务端进度 {int(server[0])}/{int(server[1])} 个任务点"
        except (TypeError, ValueError, IndexError):
            srv = ""
        local_left = need_video + need_audio + need_disc + need_other + need_doc + need_quiz
        stale = ""
        if local_left > len(q):
            stale = (f"；本地记录另有 {local_left - len(q)} 个未标完成"
                     f"（服务端已通过或已永久跳过，本轮不处理）")
        extra = f" / 其它 {qother}" if qother else ""
        emit_log("INFO", MODULE,
                 f"──── 本轮待处理 {len(q)} 个任务：视频 {qv} / 音频 {qa} / 讨论 {qd} / PPT {qdoc} / 作答 {qq}{extra}"
                 f"{srv}{stale} ────", acc)

    def run_course(self, course_ref: int) -> dict:
        course = CourseRepo.get(course_ref)
        if not course:
            return {"ok": False, "error": "course_not_found", "course_ref": course_ref}
        # ① 开跑前必须先校对服务端进度（本地状态可能是假的）
        emit_log("INFO", MODULE, f"开始前校对进度：{course['name']}", self.session.account_id)
        precheck = self._precheck(course)
        all_tasks = TaskRepo.list_for_course(course_ref)
        pending_task_ids = precheck.get("pending_task_ids")
        if pending_task_ids is None:
            # 无法取得服务端 cards 时不使用本地完成记录猜任务，本轮不执行。
            emit_log("WARN", MODULE,
                     "无法生成服务端待办队列，本轮不使用本地状态强行开刷",
                     self.session.account_id)
            return {
                "ok": False,
                "error": str(precheck.get("error") or "服务端待办队列生成失败"),
                "course_ref": course_ref,
                "name": course.get("name", ""),
                "total": 0,
                "done": 0,
                "failed": 0,
                "skipped": 0,
                "aborted": False,
                "elapsed": 0.0,
            }
        else:
            tasks = [t for t in all_tasks if int(t["id"]) in pending_task_ids]
        # 任务类型过滤：仅答题/仅视频/仅PPT 等模式。only_types=逗号分隔任务类型，
        # 空=全部。兼容旧 study.quiz_only=1（映射为仅答题）。
        only_raw = str(self.config.get("study.only_types", "") or "").strip()
        if not only_raw and str(self.config.get("study.quiz_only", "0")) == "1":
            only_raw = "quiz,homework"
        if only_raw:
            before = len(tasks)
            _allow = {x.strip() for x in only_raw.split(",") if x.strip()}
            tasks = [t for t in tasks if t.get("task_type") in _allow]
            emit_log("INFO", MODULE,
                     f"任务类型过滤（{only_raw}）：从 {before} 个待完成任务里筛出 {len(tasks)} 个",
                     self.session.account_id)
        # ⚠️ 执行顺序：**PPT/文档 → 测验/作业 → 视频 → 其他**，同类内按章节顺序。
        #
        # 这么排的原因：
        #   1. PPT 走 `job/document` HTTP 直标，约 2 秒/个，最便宜、成功率最高，
        #      先做完能立刻把章节进度推上去；
        #   2. 测验要开浏览器拉作业页（字体解码 + AI 作答），慢但不受媒体限流影响；
        #   3. 视频最容易被限流——以前排最前，一旦连续失败触发熔断，后面整门课的
        #      PPT 和测验就永远轮不到了。
        _TYPE_RANK = {
            TaskType.DOCUMENT.value: 0,
            TaskType.PPT.value: 0,
            TaskType.QUIZ.value: 1,
            TaskType.HOMEWORK.value: 1,
            TaskType.DISCUSSION.value: 1,
            TaskType.VIDEO.value: 2,
            TaskType.AUDIO.value: 2,
        }

        def _rank(task: dict) -> int:
            return _TYPE_RANK.get(str(task.get("task_type") or ""), 3)

        tasks.sort(key=lambda t: (_rank(t), _chapter_order(t.get("chapter_idx"))))
        type_counts = _task_type_counts(tasks)
        stat = {"course_ref": course_ref, "name": course.get("name", ""),
                "total": len(tasks), "done": 0, "failed": 0, "skipped": 0,
                "aborted": False, "elapsed": 0.0,
                "type_counts": type_counts, "done_type_counts": {},
                "ok": not bool(precheck.get("error")),
                "error": str(precheck.get("error") or "")}
        t0 = time.time()
        # 先把整门课的分章清单打出来：哪个章节差视频、差 PPT、差作答，
        # 已完成的不会再刷，只跑 ✗ 的那些。
        self._print_chapter_plan(
            course, TaskRepo.list_for_course(course_ref),
            precheck.get("pending_by_kid") or {},
            queue_tasks=list(tasks),
            server=(precheck.get("done"), precheck.get("total")),
        )
        emit_log("INFO", MODULE,
                 f"开始刷课：{course['name']}（{len(tasks)} 个待完成任务点；"
                 f"类型明细：{_format_type_counts(type_counts)}）",
                 self.session.account_id)
        # 先把总任务点数量告诉调度层，监控页才能显示 0/N 而不是「—」
        bus.emit(EV_TASK, {
            "account_id": self.session.account_id, "course_ref": course_ref,
            "course_name": course.get("name", ""), "state": "start",
            "total": len(tasks), "done": 0, "task_id": 0, "title": "",
        })
        last_chapter = None
        skipped_items: list[tuple[str, str]] = []
        failed_items: list[tuple[str, str]] = []
        processed = 0
        for task in tasks:
            if not self.gate.wait():
                stat["aborted"] = True
                break
            # 换章节了：先回查上一章在服务端是否真的完成（PPT+视频+题目要全做完才算）
            ch_ref = task.get("chapter_ref")
            if last_chapter is not None and ch_ref != last_chapter:
                self._verify_chapter(course, last_chapter)
            last_chapter = ch_ref
            processed += 1
            ok, err = self.run_task(task, course)
            title = str(task.get("title") or f"任务#{task.get('id')}")
            if ok:
                stat["done"] += 1
                tt = str(task.get("task_type") or TaskType.UNKNOWN.value)
                dc = stat.setdefault("done_type_counts", {})
                dc[tt] = int(dc.get(tt, 0)) + 1
            elif err == "aborted":
                stat["aborted"] = True
                processed -= 1            # 当前任务未执行完，不计入已处理
                break
            elif err == "skipped":
                # 主动跳过（已交过 / 作业未发布 403 / 非测验 / 需人工 / H5动画等）
                # 不是失败，别计入 failed，也别让熔断计数跟着涨
                stat["skipped"] += 1
                row = TaskRepo.get(int(task["id"])) or {}
                skipped_items.append((title, str(row.get("last_error") or "已跳过（无需自动完成）")))
            else:
                stat["failed"] += 1
                row = TaskRepo.get(int(task["id"])) or {}
                failed_items.append((title, str(row.get("last_error") or err or "未知错误")))
            # 每个任务点落库后立刻重算课程计数，再广播，界面进度才是实时的
            self._refresh_course_counts(course_ref)
            bus.emit(EV_PROGRESS, progress_report(self.session.account_id))
            # 熔断：阈值放宽到 15（秒刷被限流时会连续失败，5 次太容易误伤），
            # 而且只对「视频/文档」计数——测验失败不应该拖累整门课。
            fuse = int(self.config.get("study.fuse_failures", "15") or 15)
            if self.session.fail_streak >= fuse:
                emit_log("ERROR", MODULE,
                         f"连续失败 {self.session.fail_streak} 次，触发熔断，暂停该账号",
                         self.session.account_id)
                self.session.set_state("risk", "连续失败熔断")
                stat["aborted"] = True
                break

        # 用户停止后不再继续发回查请求，也不能把 aborted 洗成正常结束。
        if not stat["aborted"] and not self.gate.wait(0):
            stat["aborted"] = True
        # 换章时只回查了「上一章」，末章在这里补一次章节级回查
        if last_chapter is not None and not stat["aborted"]:
            self._verify_chapter(course, last_chapter)
        if not stat["aborted"] and self.verify_on_complete:
            self.verify_course(course_ref)
        if not stat["aborted"] or True:
            # 进度数字始终按服务端刷新（只读），但停止后不再跑额外校验流程
            self._refresh_course_counts(course_ref)
        stat["elapsed"] = round(time.time() - t0, 1)
        bus.emit(EV_PROGRESS, progress_report(self.session.account_id))
        emit_log("INFO", MODULE,
                 f"课程结束：{course['name']} 待办 {stat['total']} / 完成 {stat['done']} "
                 f"/ 失败 {stat['failed']} / 跳过 {stat['skipped']}，耗时 {stat['elapsed']}s；"
                 f"类型总数：{_format_type_counts(stat.get('type_counts') or {})}；"
                 f"类型完成：{_format_type_counts(stat.get('done_type_counts') or {})}",
                 self.session.account_id)
        self._emit_course_summary(course, stat, skipped_items, failed_items,
                                  unprocessed=(len(tasks) - processed if stat.get("aborted") else 0))
        return stat

    def _emit_course_summary(self, course: dict, stat: dict,
                             skipped_items: list[tuple[str, str]],
                             failed_items: list[tuple[str, str]],
                             unprocessed: int = 0) -> None:
        """每门课结束时输出小结：列出被跳过的任务点及原因、失败的任务点及原因、中止未执行数量。"""
        title = str(course.get("name") or f"课程#{course.get('id')}")
        lines: list[str] = []
        if skipped_items:
            lines.append(f"跳过 {len(skipped_items)} 个任务点（未完成；需人工处理或无需自动完成）：")
            for i, (t, r) in enumerate(skipped_items, 1):
                lines.append(f"  {i}. {t} —— {r}")
        if failed_items:
            lines.append(f"失败 {len(failed_items)} 个任务点：")
            for i, (t, r) in enumerate(failed_items, 1):
                lines.append(f"  {i}. {t} —— {r}")
        if unprocessed > 0:
            lines.append(f"本轮中止：剩余 {unprocessed} 个待完成任务点未执行（手动停止/风控熔断等）")
        head = (f"课程小结《{title}》：待办 {stat.get('total', 0)} / 完成 {stat.get('done', 0)} "
                f"/ 失败 {stat.get('failed', 0)} / 跳过 {stat.get('skipped', 0)}；"
                f"类型总数：{_format_type_counts(stat.get('type_counts') or {})}；"
                f"类型完成：{_format_type_counts(stat.get('done_type_counts') or {})}")
        if not lines:
            emit_log("INFO", MODULE, head + "；无跳过/失败任务点", self.session.account_id)
            return
        level = "WARN" if (failed_items or unprocessed) else "INFO"
        emit_log(level, MODULE, head + "\n" + "\n".join(lines), self.session.account_id)

    # ============================================================== 任务级
    def _verify_chapter(self, course: dict, chapter_ref: int) -> None:
        """一个章节的任务都跑完后，回查服务端是否真的+1。

        学习通按**章节**结算：同一 knowledge 下的 ppt / video / quiz 全部完成，
        服务端的「已完成任务点」才加一。所以这里必须回查，而不是相信本地状态。
        没完成的章节会被重新标成待完成，下次跑课会再试一次。
        """
        try:
            chapters = ChapterRepo.list_for_course(course["id"])
        except Exception:
            return
        ch = next((c for c in chapters if c.get("id") == chapter_ref), None)
        if not ch:
            return
        kid = str(ch.get("knowledge_id") or ch.get("chapter_id") or "")
        try:
            prog = self.session.api.get_server_progress(
                course["course_id"], course["clazz_id"])
        except Exception:
            return
        if not prog.get("ok"):
            return
        pending = prog.get("pending_by_kid") or {}
        left = pending.get(kid)
        if left is None:
            return
        name = str(ch.get("name") or "")[:24]
        if left > 0:
            emit_log("WARN", MODULE,
                     f"章节「{name}」服务端还差 {left} 个任务点（PPT+视频+题目要全做完），"
                     f"已标记为待完成，下次继续", self.session.account_id)
            try:
                TaskRepo.reset_chapter(chapter_ref)
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)
        else:
            emit_log("INFO", MODULE, f"章节「{name}」服务端已确认完成",
                     self.session.account_id)

    def run_task(self, task: dict, course: dict) -> tuple[bool, str]:
        task_id = int(task["id"])
        self._emit_task(task, course, TaskState.RUNNING.value)
        TaskRepo.set_status(task_id, TaskState.RUNNING.value)
        last_err = ""
        for attempt in range(self.retry_times + 1):
            if not self.gate.wait():
                TaskRepo.set_status(task_id, TaskState.PENDING.value)
                self._emit_task(task, course, TaskState.PENDING.value)
                return False, "aborted"
            # 账号刚被判风控：立刻中止整门课，别在冷却期里继续发请求
            try:
                from ..browser.mixed import _blocked_for

                left = _blocked_for(self.session.account_id)
            except Exception:
                left = 0
            if left > 0:
                emit_log("ERROR", MODULE,
                         f"账号仍在风控冷却中（还剩 {left / 60:.0f} 分钟），中止本门课",
                         self.session.account_id)
                TaskRepo.set_status(task_id, TaskState.PENDING.value)
                self._emit_task(task, course, TaskState.PENDING.value)
                return False, "aborted"
            try:
                self._dispatch(task, course)
                # 测验/作业：dispatch 正常返回即本轮提交成功（QuizSolver 已按
                # success/stuStatus 校验并读回分数）。章节级 pending 是「PPT+视频+
                # 题目全做完」才减 1，拿它判单道测验必然误判「服务端未确认」，
                # 进而把已交卷的题目反复重置重交。
                ttype = task.get("task_type") or ""
                if ttype in (TaskType.QUIZ.value, TaskType.HOMEWORK.value):
                    confirmed = True
                else:
                    confirmed = self._confirm_remote_settled(task, course)
                if confirmed is False:
                    raise TaskFailed("remote_not_confirmed: 服务端未确认完成")
                if confirmed is None:
                    raise TaskFailed("remote_unknown: 服务端完成状态未知")
                TaskRepo.set_status(task_id, TaskState.DONE.value)
                clear_checkpoint(task_id)
                self.session.reset_failures()
                self._emit_task(task, course, TaskState.DONE.value)
                emit_log("INFO", MODULE, f"任务点完成：{task['title']}", self.session.account_id)
                return True, ""
            except TaskAborted:
                TaskRepo.set_status(task_id, TaskState.PENDING.value)
                self._emit_task(task, course, TaskState.PENDING.value)
                return False, "aborted"
            except NeedPageFallback as exc:
                last_err = f"需页面兜底: {exc}"
                emit_log("WARN", MODULE, f"切换页面模式：{task['title']}（{exc}）",
                         self.session.account_id)
                if self._run_page(task, course):
                    # ⚠️ 页面模式返回 True 只代表「动作做完了」，不等于服务端认了。
                    # 之前这里直接标 done，导致 isPassed 全 false 的任务也被记成完成
                    # （本地 113/113、服务端 0/111 那个 bug 就是这么来的）。
                    # 页面动作已执行，停止信号不再回退状态，只结束轮询。
                    confirmed = self._confirm_remote_settled(task, course)
                    if confirmed is not True:
                        last_err = ("remote_not_confirmed: 页面模式后服务端未确认完成"
                                    if confirmed is False
                                    else "remote_unknown: 页面模式后服务端完成状态未知")
                        emit_log("WARN", MODULE,
                                 f"页面动作已执行但服务端仍未确认：{task['title'][:36]}",
                                 self.session.account_id)
                    else:
                        TaskRepo.set_status(task_id, TaskState.DONE.value)
                        clear_checkpoint(task_id)
                        self.session.reset_failures()
                        self._emit_task(task, course, TaskState.DONE.value)
                        emit_log("INFO", MODULE, f"任务点完成：{task['title']}",
                                 self.session.account_id)
                        return True, ""
                # ⚠️ 这里在 except NeedPageFallback 处理器**内部**，抛出的
                # IdentityVerificationRequired 不会被下面同级的 except 捕获
                # （Python 语义：处理器内异常直接逃出 try），必须就地消化。
                try:
                    self._raise_identity_if_required(task)
                except IdentityVerificationRequired:
                    return self._abort_for_identity(task, course)
                self.mode = RunMode.API
            except IdentityVerificationRequired:
                return self._abort_for_identity(task, course)
            except TaskFailed as exc:
                last_err = str(exc)
                if last_err.startswith("nonretry:"):
                    reason = last_err.split(":", 1)[-1].strip() or "不可重试错误"
                    TaskRepo.set_status(task_id, TaskState.FAILED.value, reason)
                    self._emit_task(task, course, TaskState.FAILED.value, reason)
                    self._count_failure(task, reason)
                    emit_log("WARN", MODULE,
                             f"任务停止（不重试）：{task['title'][:36]} — {reason}",
                             self.session.account_id)
                    return False, reason
                # 「skipped:原因」是主动跳过，不是失败——重试只浪费时间。
                # 原因要带出来存进 last_error，否则全是笼统的「已跳过」，
                # 下次分不清「已提交过」和「作业没发布」，要么重复提交、
                # 要么把没做的题也标成完成（「作答 1/1✓ 但其实一次没交」）。
                if last_err.startswith("skipped"):
                    reason = last_err.split(":", 1)[-1].strip() or "已跳过"
                    # 服务端已确认交卷 / 已批阅：这本来就是**已完成**，不该算「跳过」，
                    # 否则课程汇总显示「完成 0 / 跳过 5」，看起来像什么都没做。
                    confirmed_done = any(k in reason for k in ("已提交", "已批阅", "服务端已完成"))
                    if any(k in reason for k in ("未确认", "需人工核对")):
                        confirmed_done = False
                    if confirmed_done:
                        TaskRepo.set_status(task_id, TaskState.DONE.value, reason)
                        self._emit_task(task, course, TaskState.DONE.value)
                        emit_log("INFO", MODULE,
                                 f"已完成（服务端已确认，无需重做）：{task['title'][:36]}",
                                 self.session.account_id)
                        return True, ""
                    TaskRepo.set_status(task_id, TaskState.SKIPPED.value, reason)
                    self._emit_task(task, course, TaskState.SKIPPED.value)
                    emit_log("INFO", MODULE, f"已跳过（{reason}）：{task['title'][:36]}",
                             self.session.account_id)
                    return False, "skipped"
            except Exception as exc:  # 兜底，不让单点异常打断整门课
                last_err = f"{type(exc).__name__}: {exc}"
            # 永久性错误：同一轮里重试不会改变结果（workId 不会凭空出现、
            # 服务端状态未知/未确认重跑整条浏览器链路只是白烧 4 倍启动时间）。
            # 直接 FAILED 收尾，下一轮 precheck 会按服务端状态重新排队。
            if any(m in last_err for m in _PERMANENT_ERRORS):
                TaskRepo.set_status(task_id, TaskState.FAILED.value, last_err)
                self._emit_task(task, course, TaskState.FAILED.value, last_err)
                self._count_failure(task, last_err)
                emit_log("WARN", MODULE,
                         f"任务停止（本轮不再重试）：{task['title'][:36]} — {last_err}",
                         self.session.account_id)
                return False, last_err
            # 用户已请求停止：这不是「任务失败」，别记失败、别安排重试。
            # 旧代码在停止后仍打「第 1/4 次执行失败」+「等待 12s 后重试」，
            # 日志看着像任务坏了，其实是我们自己停的。
            if not self.gate.wait():
                TaskRepo.set_status(task_id, TaskState.PENDING.value)
                self._emit_task(task, course, TaskState.PENDING.value)
                return False, "aborted"
            TaskRepo.set_status(task_id, TaskState.RUNNING.value, last_err, bump_attempt=True)
            emit_log("WARN", MODULE,
                     f"任务点第 {attempt + 1}/{self.retry_times + 1} 次执行失败："
                     f"{task['title']} — {last_err}",
                     self.session.account_id)
            if attempt >= self.retry_times:
                break   # 已是最后一次尝试，不再白等退避时间
            # 重试前多等一会儿：秒刷失败多半是连发太快被限流，
            # 2/4/6 秒这种间隔只会越试越死
            wait = 12 + attempt * 18
            emit_log("DEBUG", MODULE, f"等待 {wait}s 后重试（避开限流）",
                     self.session.account_id)
            if not self.gate.sleep(wait):
                # 退避期间被停止：任务不能停留在 RUNNING（下次 precheck 才清），
                # 统一回 PENDING，与其它中止路径一致。
                TaskRepo.set_status(task_id, TaskState.PENDING.value)
                self._emit_task(task, course, TaskState.PENDING.value)
                return False, "aborted"

        self._count_failure(task, last_err)
        TaskRepo.set_status(task_id, TaskState.FAILED.value, last_err)
        self._emit_task(task, course, TaskState.FAILED.value, last_err)
        return False, last_err

    def _dispatch(self, task: dict, course: dict) -> None:
        ttype = task.get("task_type") or TaskType.UNKNOWN.value
        extra = task.get("extra") or {}
        # 问卷/投票（insertvote）任务点：用无头浏览器打开问卷页，逐题选第一项后提交。
        # 以前一律「问卷/调查需人工填写」跳过，章节永远差 1 个任务点。
        title_low = str(task.get("title") or "").lower()
        if (str(extra.get("module") or "") == "insertvote"
                or any(k in title_low for k in ("调查问卷", "问卷", "调查表", "表单"))):
            self._do_survey(task, course)
            return
        if str(extra.get("module") or extra.get("raw_type") or "") == "insertbbs":
            self._do_bbs(task, course)
            return
        if (ttype == TaskType.UNKNOWN.value
                and str(extra.get("module") or "") == "insertimage"
                and not task.get("job_id")
                and not extra.get("jtoken")
                and extra.get("has_job") is not True):
            raise TaskFailed("skipped:内容展示页，不是任务点")

        # 需人工处理的任务（H5 交互动画 / 课程活动讨论思考题 / 拍摄上传视频作业等）：
        # 直接标记 skipped 并写明原因，不再浪费 4 次重试（实测 4 次全失败、每门课白烧几十分钟）。
        manual_reason = _manual_skip_reason(task)
        if manual_reason:
            raise TaskFailed("skipped:" + manual_reason)

        # ⚠️ 测验/作业必须走 AI 答题，不能落到页面模式。
        # 之前所有任务都先 `_run_page`，而页面对 quiz 只会「打开+滚动」，
        # 题目一道不答、章节永远不完成——这就是「只刷视频和 PPT，下面题不答」的原因。
        if ttype in (TaskType.QUIZ.value, TaskType.HOMEWORK.value):
            self._do_quiz(task, course)
            return

        # 文档/PPT/电子书优先走 HTTP 直标（/mooc-ans/job/document + jtoken），
        # 每个不到 1 秒，比开浏览器滚动快得多。失败再退页面模式
        # （页面模式里会调 PDF/电子书阅读器自己的 finishJob 兜底）。
        module = str(extra.get("module") or extra.get("raw_type") or "")
        if (ttype in (TaskType.DOCUMENT.value, TaskType.PPT.value)
                or module == "insertbook"):
            try:
                self._do_doc(task, course)
                return
            except NeedPageFallback:
                # 交给 run_task 的页面兜底分支统一执行并回查服务端。
                # 这里若自己吞掉异常并调用 _run_page，页面返回 True 会被
                # 直接当成任务完成，重新引入“finishJob 调用了但没记账”的假完成。
                raise
            except Exception as exc:
                emit_log("WARN", MODULE,
                         f"文档接口异常（{str(exc)[:60]}），转页面模式：{task['title'][:26]}",
                         self.session.account_id)
                raise NeedPageFallback(f"文档接口异常：{str(exc)[:80]}") from exc

        # 实测：学习通的多媒体/任务上报接口带签名校验，纯 API 上报会被网关 403。
        # 因此默认走页面模式（真浏览器播放，前端自己上报，不需要伪造签名）；
        # 只有显式打开 study.api_media=1 时才尝试 API 模式。
        api_media = str(self.config.get("study.api_media", "0")) == "1"
        if self.page_executor is not None and (not api_media or self.mode == RunMode.PAGE):
            if self._run_page(task, course):
                return
            manual = str(task.pop("_manual_reason", "") or "")
            if manual:
                raise TaskFailed("skipped:" + manual)
            media_stall = str(task.pop("_media_stall", "") or "")
            if media_stall:
                raise TaskFailed("nonretry:" + media_stall)
            self._raise_identity_if_required(task)
            # 页面动作可能已经由学习通前端完成，但脚本没拿到明确返回。
            # 只有服务端字段能证明完成时才放行。
            if self._confirm_remote(task, course) is True:
                return
            speed_reason = str(task.pop("_speed_skip_reason", "") or "")
            if speed_reason:
                raise TaskFailed(
                    "skipped:视频单包未获服务端确认，且页面回退已关闭；"
                    "开启“秒刷失败后回退页面”后会继续真实播放")
            gateway_reason = str(task.pop("_speed_gateway_error", "") or "")
            if gateway_reason:
                raise TaskFailed("nonretry:" + gateway_reason)
            if self.mode == RunMode.PAGE:
                self.mode = RunMode.API
            raise TaskFailed("页面模式未能完成该任务点")
        if self.mode == RunMode.PAGE:
            if self._run_page(task, course):
                return
            self.mode = RunMode.API
        if ttype in (TaskType.VIDEO.value, TaskType.AUDIO.value):
            self._do_media(task, course)
        elif ttype == TaskType.SIGNIN.value:
            self._do_signin(task, course)
        else:
            self._do_doc(task, course)

    # ---------------------------------------------------------- 视频/音频
    def _do_media(self, task: dict, course: dict) -> None:
        extra = task.get("extra") or {}
        duration = _safe_float(task.get("duration"), 0.0)
        if duration <= 0:
            prop = extra.get("property") or {}
            duration = _safe_float(prop.get("duration") or prop.get("videoDuration"), 0.0)
        if duration <= 0:
            duration = 600.0  # 元数据缺失时的保守兜底
        snap = load_checkpoint(int(task["id"]))
        pos = float(snap.get("position") or 0)
        if pos >= duration:
            pos = 0.0
        dtoken = str(extra.get("dtoken") or "")
        if not dtoken:
            # parse_cards 不写 dtoken，缺失时从视频元信息补；不补的话上报 URL
            # 会落到 /multimedia/log/a/0/0，每条都被网关 403。
            try:
                dtoken = str((self.api.get_video_meta(
                    task.get("object_id") or "",
                    course["course_id"], course["clazz_id"]) or {}).get("dtoken") or "")
            except Exception:
                dtoken = ""
        cpi = str(extra.get("cpi") or course.get("cpi") or "")
        fail = 0
        emit_log("INFO", MODULE,
                 f"视频任务开始：{task['title']}（时长 {duration:.0f}s，从 {pos:.0f}s 续传）",
                 self.session.account_id)
        while pos < duration:
            if not self.gate.wait():
                raise TaskAborted()
            step = self.video_interval * (1 + random.uniform(-self.jitter, self.jitter))
            pos = min(duration, pos + max(1.0, step))
            res = self.api.report_media(
                course_id=course["course_id"], clazz_id=course["clazz_id"],
                knowledge_id=task.get("knowledge_id") or course.get("cpi", ""),
                object_id=task.get("object_id") or "", job_id=task.get("job_id") or "",
                playing_time=pos, duration=duration,
                dtoken=dtoken, clipid=extra.get("clipid", "0") or "0",
                other_info=extra.get("otherinfo", "nodeId_") or "nodeId_",
                userid=extra.get("userid") or self.api.user_id(),
                cpi=cpi,
            )
            ok = res.ok and _media_passed(res)
            if not ok:
                fail += 1
                detail = getattr(res, "error", "") or res.status
                emit_log("WARN", MODULE,
                         f"进度上报失败[{fail}] {task['title']} @{pos:.0f}s "
                         f"status={res.status} err={detail}", self.session.account_id)
                if fail >= 2:
                    raise NeedPageFallback(f"上报连续失败：{detail}")
            else:
                fail = 0
                save_checkpoint(int(task["id"]), pos, f"playingTime={int(pos)}", "running")
                self._emit_task(task, course, TaskState.RUNNING.value,
                                percent=pos / duration * 100)
            if not self.gate.sleep(self.video_interval):
                raise TaskAborted()
        save_checkpoint(int(task["id"]), duration, "media_finished", "done")

    # ---------------------------------------------------------- 文档/课件
    def _do_doc(self, task: dict, course: dict) -> None:
        extra = task.get("extra") or {}
        # 文档靠 job/document + jtoken 标记；jtoken 在 attachment 里
        # （get_cards 解析后放在 extra["jtoken"]，也可能是顶层 enc）
        jtoken = str(extra.get("jtoken") or "")
        job_id = str(extra.get("workid") or task.get("job_id") or "")
        has_job = extra.get("has_job")
        # 旧缓存没有 has_job；先刷新一次卡片。返回 False 表示该附件只是
        # 展示资料，不是学习通任务点，页面 checkJobFinish() 也会直接返回 true。
        if has_job is None:
            try:
                cards = self.api.get_cards(course["course_id"], course["clazz_id"],
                                           str(task.get("knowledge_id") or ""), num=0,
                                           cpi=course.get("cpi") or "")
                for x in (cards.get("tasks") or []):
                    if (x.get("task_key") == task.get("task_key")
                            or str(x.get("job_id")) == job_id):
                        has_job = x.get("has_job")
                        jtoken = str((x.get("extra") or {}).get("jtoken") or jtoken)
                        break
            except Exception as exc:
                emit_log("DEBUG", MODULE, f"读取任务点属性失败：{str(exc)[:60]}",
                         self.session.account_id)
        # 电子书/阅读（insertbook / insertreadv2）在服务端**是算任务点**的，
        # 完成度要靠电子书接口上报；不能因为 job=false 就当成「无需上报」跳过，
        # 否则章节永远「还差 1 个任务点」。
        book_module = str(extra.get("module") or extra.get("raw_type") or "")
        is_book = book_module in ("insertbook", "insertreadv2")
        if has_job is False and not is_book:
            emit_log("INFO", MODULE,
                     f"文档不是有效任务点（job=false），无需上报：{task['title'][:36]}",
                     self.session.account_id)
            # ⚠️ 这里绝不能「正常返回」：run_task 拿到正常返回后会去服务端校验完成度，
            # 而 job=false 的东西服务端根本没有可确认的任务点 → remote_not_confirmed
            # → 假失败（日志里「无需上报」和「服务端未确认完成」自相矛盾就是它）。
            # 按终态跳过收尾，下一轮不再重试。
            raise TaskFailed("skipped:非任务点（job=false）无需上报")
        if not jtoken:
            # 本地没存 jtoken（旧数据），现查一次章节卡片补上
            try:
                cards = self.api.get_cards(course["course_id"], course["clazz_id"],
                                           str(task.get("knowledge_id") or ""), num=0)
                for x in (cards.get("tasks") or []):
                    if str(x.get("job_id")) == job_id:
                        jtoken = str((x.get("extra") or {}).get("jtoken") or "")
                        break
            except Exception as exc:
                emit_log("DEBUG", MODULE, f"补 jtoken 失败：{str(exc)[:60]}",
                         self.session.account_id)

        module = str(extra.get("module") or extra.get("raw_type") or "")
        if module == "insertbook":
            res = self.api.report_book_read(
                course_id=course["course_id"],
                clazz_id=course["clazz_id"],
                knowledge_id=str(task.get("knowledge_id") or ""),
                job_id=job_id,
                jtoken=jtoken,
                micro_topic_id=str(extra.get("microTopicId") or ""),
            )
        else:
            res = self.api.report_doc_read(
                course_id=course["course_id"], clazz_id=course["clazz_id"],
                knowledge_id=str(task.get("knowledge_id") or ""),
                object_id=str(task.get("object_id") or ""), job_id=job_id,
                duration=_safe_float(extra.get("duration"), 0.0), jtoken=jtoken,
            )
        body = (getattr(res, "text", "") or "")
        if res.ok and ("已经完成" in body or "status\":true" in body.replace(" ", "")):
            emit_log("INFO", MODULE,
                     f"文档接口已响应，正在核对服务端：{task['title'][:30]}",
                     self.session.account_id)
            self.gate.sleep(random.uniform(0.8, 1.8))
            if self._confirm_remote_settled(task, course) is True:
                return
            emit_log("WARN", MODULE,
                     f"文档接口返回成功但服务端未记账，立即切换页面 finishJob："
                     f"{task['title'][:30]}", self.session.account_id)
            raise NeedPageFallback("接口返回成功但服务端未确认")
        if res.ok and body:
            emit_log("WARN", MODULE,
                     f"文档标记返回无法确认完成：HTTP {res.status} {body[:90]}",
                     self.session.account_id)
        raise NeedPageFallback(f"文档标记失败 {res.status} {res.error}")

    # ---------------------------------------------------------- 问卷/投票
    def _do_bbs(self, task: dict, course: dict) -> None:
        """完成 insertbbs 主题讨论任务点：抓讨论页 → 回帖接口 → 由 run_task 回查服务端确认。

        实测接口（groupweb.chaoxing.com）：
          GET  /mooc-ans/bbscircle/chapter?mtopicid=..&jobid=..   → topicMainDiv[data] 给出讨论页 URL
          GET  <topicUrl>                                         → 话题 HTML 中 urlToken
          POST /pc/invitation/<topic_uuid>/addReplys               → {"status":true,"msg":"回复发表成功",...}
        """
        import html as _html
        import json as _json0
        import re as _re
        import time as _time
        from urllib.parse import quote as _quote

        extra = task.get("extra") or {}
        prop = extra.get("property") or {}
        if isinstance(prop, str):
            try:
                prop = _json0.loads(prop)
            except Exception:
                prop = {}
        mid = str(prop.get("mid") or extra.get("mid") or "").strip()
        job_id = str(task.get("job_id") or prop.get("jobid") or extra.get("jobid") or "").strip()
        kid = str(task.get("knowledge_id") or "").strip()
        if not mid or not job_id or not kid:
            raise TaskFailed("skipped:讨论题缺少 mid/jobid/knowledgeid，需人工回复")
        chapter_url = ("https://mooc1.chaoxing.com/mooc-ans/bbscircle/chapter?"
                       f"mtopicid={mid}&jobid={job_id}&isPortal=false&knowledgeid={kid}"
                       f"&courseid={course['course_id']}&clazzid={course['clazz_id']}&cpi={course.get('cpi') or ''}")
        try:
            r = self.session.client.get(chapter_url)
        except Exception as exc:  # noqa: BLE001
            raise TaskFailed(f"讨论题页面请求异常：{str(exc)[:80]}")
        html = r.text or ""
        title = str(task.get("title") or prop.get("title") or "").strip()
        m = _re.search(r'id=["\']topicMainDiv["\'][^>]*?data=["\']([^"\']+)["\']', html, _re.I)
        topic_url = _html.unescape(m.group(1)).strip() if m else ""
        mm = _re.search(r'/bbs/([0-9a-zA-Z]+)/([0-9a-zA-Z]+)/', topic_url)
        if not mm:
            # 旧版 bbscircle/chapter 的 data 为空（如《品牌策划》）：用该课程 groupweb 圈子的
            # getTopicList 按标题检索出 topic uuid，再拼 groupweb 话题页 URL。
            # bbsid 优先取任务 extra，其次取配置 study.bbs_bbsid.<course_id> / study.bbs_bbsid。
            bbsid_cfg = ""
            try:
                bbsid_cfg = str(self.config.get(f"study.bbs_bbsid.{course.get('course_id')}", "")
                                or self.config.get("study.bbs_bbsid", "") or "").strip()
            except Exception:
                bbsid_cfg = ""
            _bbsid = str(extra.get("bbsid") or prop.get("bbsid") or bbsid_cfg or "").strip()
            _uuid = ""
            if _bbsid and title:
                try:
                    from urllib.parse import quote as _q  # noqa: PLC0415
                    lu = (f"https://groupweb.chaoxing.com/pc/topic/topiclist/{_bbsid}/getTopicList?"
                          f"folder_uuid=&page=1&pageSize=20&kw={_q(title)}&last_reply_time=null&searchType="
                          "&authMappId=&isSetTop=&isAdminLogin=&selectedStartTime=&selectedEndTime=&selectedType=")
                    lr = self.session.client.get(lu)
                    ld = lr.json if isinstance(getattr(lr, "json", None), dict) else {}
                    for it in (ld.get("datas") or []):
                        if str(it.get("title") or "").strip() == title and it.get("uuid"):
                            _uuid = str(it.get("uuid")); break
                except Exception:
                    _uuid = ""
            if _bbsid and _uuid:
                topic_url = (f"https://groupweb.chaoxing.com/course/topic/v3/bbs/{_bbsid}/{_uuid}/replysList"
                             f"?courseId={course['course_id']}&classId={course['clazz_id']}")
                bbsid, topic_uuid = _bbsid, _uuid
            else:
                raise TaskFailed("skipped:讨论题未找到话题入口（可能需要人工查看）")
        else:
            bbsid, topic_uuid = mm.group(1), mm.group(2)
        try:
            r2 = self.session.client.get(topic_url)
        except Exception as exc:  # noqa: BLE001
            raise TaskFailed(f"讨论话题页请求异常：{str(exc)[:80]}")
        page = r2.text or ""
        tm = _re.search(r"urlToken\s*:\s*['\"]([0-9a-zA-Z]+)['\"]", page)
        if not tm:
            raise TaskFailed("skipped:讨论题未取到 urlToken，需人工回复")
        url_token = tm.group(1)
        tpl = str(self.config.get("study.bbs_reply", "") or "").strip() or (
            "通过学习本节内容，我对“{title}”有了更深入的理解：这一问题的核心在于坚持理论联系实际，"
            "把马克思主义基本原理同中国具体实际相结合、同中华优秀传统文化相结合，运用正确的立场观点方法"
            "分析和解决实际问题，并在实践中不断总结经验、丰富和发展理论。作为学生，我们应当认真学习课程内容，"
            "做到学思用贯通、知信行统一，把学习成果转化为分析问题、解决问题的能力。")
        content = tpl.replace("{title}", title)[:2000]
        data = {
            "courseId": str(course["course_id"]), "classId": str(course["clazz_id"]),
            "replyId": "-1", "topic_content": _quote(content, safe=""),
            "urlToken": url_token, "bbsid": bbsid,
        }
        try:
            r3 = self.session.client.post("https://groupweb.chaoxing.com/pc/invitation/" + topic_uuid + "/addReplys", data=data)
        except Exception as exc:  # noqa: BLE001
            raise TaskFailed(f"讨论回复提交异常：{str(exc)[:80]}")
        payload = {}
        try:
            payload = r3.json if isinstance(getattr(r3, "json", None), dict) else {}
        except Exception:
            payload = {}
        msg = str(payload.get("msg") or "")
        datas = payload.get("datas")
        ok = bool(payload.get("status") or (isinstance(datas, dict) and datas.get("replyId")) or "成功" in msg)
        if not ok:
            raise TaskFailed("skipped:讨论回复未成功：" + (msg[:100] or f"HTTP {getattr(r3, 'status', '')}"))
        emit_log("INFO", MODULE, f"讨论回复已发表：{title[:36]}（等待服务端确认）", self.session.account_id)
        _time.sleep(1.0)

    def _do_survey(self, task: dict, course: dict) -> None:
        """完成 问卷/投票（insertvote）任务点。

        学习通问卷是 mobilelearn 的 chaptervote 表单页（radio/checkbox + 「提交」）。
        用无头 Chromium 打开问卷页 → 每题选第一个选项 → 点提交 → 回查服务端任务点。
        任何一步失败都退回「需人工填写」跳过，不把任务记成失败。
        """
        import json as _json
        import shutil
        import subprocess
        import tempfile

        from ..browser.cdp_runner import (
            CDP, browser_launch_args, browser_launch_candidates, browser_path,
            pick_free_port, release_port, terminate_process_tree,
        )

        ex = task.get("extra") or {}
        prop = ex.get("property") or {}
        if isinstance(prop, str):
            try:
                prop = _json.loads(prop)
            except Exception:
                prop = {}
        vote_id = str(prop.get("id") or ex.get("voteid") or "")
        kid = str(task.get("knowledge_id") or "")
        if not vote_id or not kid:
            raise TaskFailed("skipped:问卷缺 id，需人工填写")
        try:
            enc = self.api.get_chapter_enc(course["course_id"], course["clazz_id"], kid) \
                or str(ex.get("enc") or "")
        except Exception:
            enc = str(ex.get("enc") or "")
        url = ("https://mooc1.chaoxing.com/mooc-ans/api/work?"
               f"api=1&workId={vote_id}&jobid={task.get('job_id') or ''}"
               "&needRedirect=true&type=vote"
               f"&knowledgeid={kid}&clazzId={course['clazz_id']}"
               f"&courseid={course['course_id']}&enc={enc}&ut=s")

        port = pick_free_port()
        prof = tempfile.mkdtemp(prefix="cxvote_")
        kwargs = {"creationflags": 0x08000000} if hasattr(subprocess, "CREATE_NO_WINDOW") else {}
        try:
            _cands = browser_launch_candidates()
        except Exception:
            _cands = [browser_path()]
        proc = None
        cdp = None
        for _exe in _cands[:2]:
            proc = subprocess.Popen(
                browser_launch_args(_exe, port, prof),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, **kwargs)
            try:
                cdp = CDP(port)
                cdp.attach(timeout=40)
                break
            except Exception as _exc:
                emit_log("WARN", MODULE,
                         f"问卷浏览器启动失败（{_exe.rsplit(chr(92), 1)[-1]}）："
                         f"{str(_exc)[:80]}", self.session.account_id)
                try:
                    terminate_process_tree(proc)
                except Exception:
                    logger.debug("ignored exception (best-effort)", exc_info=True)
                cdp = None
                proc = None
                continue
        if cdp is None:
            shutil.rmtree(prof, ignore_errors=True)
            release_port(port)
            raise TaskFailed("skipped:问卷浏览器起不来，需人工填写")
        try:
            self._nap(2)
            for k, v in (self.session.cookies() or {}).items():
                try:
                    cdp.call("Network.setCookie", name=str(k), value=str(v),
                             domain=".chaoxing.com", path="/")
                except Exception:
                    logger.debug("ignored exception (best-effort)", exc_info=True); continue
            cdp.call("Page.navigate", url=url)
            self._nap(12)
            self._check_stop()
            # 逐题选第一个选项（同 name 只选一次），再点「提交」。
            js = r"""
(() => {
  const qs = document.querySelectorAll('input[type=radio], input[type=checkbox]');
  const groups = {};
  qs.forEach(i => {
    const key = i.name || i.id || ('q' + Math.random());
    if (!groups[key]) groups[key] = i;
  });
  let picked = 0;
  Object.keys(groups).forEach(k => {
    const el = groups[k];
    try { el.click(); el.dispatchEvent(new Event('change', {bubbles: true})); }
    catch (e) { el.checked = true; }
    picked++;
  });
  // 问卷最后一题常是 textarea 填空题，不填会弹「还有未填题目」确认框。
  document.querySelectorAll('textarea').forEach(ta => {
    if (!(ta.value || '').trim()) {
      ta.value = '很好，满意';
      ta.dispatchEvent(new Event('input', {bubbles: true}));
      ta.dispatchEvent(new Event('change', {bubbles: true}));
      picked++;
    }
  });
  const btn = document.querySelector('.SubmitBtn') || document.querySelector('#submit')
            || Array.from(document.querySelectorAll('a,button')).find(x => (x.innerText || '').trim() === '提交');
  if (!btn) return JSON.stringify({inputs: qs.length, picked: picked, clicked: false,
                                   text: (document.body.innerText || '').slice(0, 120)});
  if (picked === 0) return JSON.stringify({inputs: qs.length, picked: 0, clicked: false});
  btn.click();
  return JSON.stringify({inputs: qs.length, picked: picked, clicked: true});
})()
"""
            try:
                res = _json.loads(cdp.evaluate(js) or "{}")
            except Exception as exc:
                res = {"error": str(exc)[:60]}
            emit_log("INFO", MODULE,
                     f"问卷页已填：{res.get('picked', 0)} 题 / {res.get('inputs', 0)} 个选项控件"
                     f"，已点提交={res.get('clicked')}", self.session.account_id)
            if not res.get("clicked"):
                raise TaskFailed("skipped:问卷页面没找到提交按钮，需人工填写")
            self._nap(2)
            # 可能弹「还有未填题目，确定提交？」确认框：点「确定」。
            try:
                cdp.evaluate(r"""
(() => {
  const el = Array.from(document.querySelectorAll('.confirm, a, button, span'))
    .find(x => (x.innerText || '').trim() === '确定' && x.offsetParent !== null);
  if (el) el.click();
  return 'ok';
})()
""")
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)
            self._nap(5)
            state = self._confirm_remote_settled(task, course)
            if state is True:
                emit_log("INFO", MODULE,
                         f"问卷已提交并由服务端确认完成：{str(task.get('title'))[:26]}",
                         self.session.account_id)
                return
            raise TaskFailed("skipped:问卷已提交但服务端未确认，需人工核对")
        except TaskFailed:
            raise
        except Exception as exc:
            emit_log("WARN", MODULE, f"问卷处理异常：{str(exc)[:80]}", self.session.account_id)
            raise TaskFailed("skipped:问卷处理异常，需人工填写") from exc
        finally:
            if cdp is not None:
                try:
                    cdp.close()
                except Exception:
                    logger.debug("ignored exception (best-effort)", exc_info=True)
            try:
                terminate_process_tree(proc)
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)
            release_port(port)
            shutil.rmtree(prof, ignore_errors=True)

    # ---------------------------------------------------------- 测验/作业
    def _do_quiz(self, task: dict, course: dict) -> None:
        # 首选：浏览器拉作业页 → 字体解码 → AI 纠错 → AI 作答 → 提交
        # （这条链路已实测通过：项目二/三测验提交成功，服务端进度 +1）
        from ..core.repo import ConfigRepo

        title = task.get("title") or ""
        if str(self.config.get("answer.auto_submit", "1")) != "1":
            raise TaskFailed("skipped:自动提交已关闭")

        # 没有 workid 的「测验」其实是任务点误判（视频/文档卡片被识别成作业）。
        # 这类任务去点作业卡只会凭空打开一个不存在的作业，答完也记不到正确的
        # 任务点上；直接跳过，等同步把类型纠正。
        if not str((task.get("extra") or {}).get("workid") or "").strip():
            raise TaskFailed("skipped:非测验任务（缺少 workid），不点作业卡")

        # 防重复提交：先用 cards 判断是否已交过（上一轮浏览器提交成功但
        # 响应丢失时，重试会走到这里，别再交第二次）。
        if self._quiz_looks_submitted(course, task):
            raise TaskFailed("skipped:" + _QUIZ_SUBMITTED_SENTINEL)

        # 只答「测验/测试」，其他作业不碰——硬交上去要么被判异常，要么空着扣分。
        # 注意：不要按标题关键词（如「绘制」）拦，实测「绘制一下电机连续运转的
        # plc外部接线图」在页面里是【简答题】，AI 完全能答；真正的作图/上传题
        # 由 QuizSolver._work_kind 从页面结构（qtype/fileUpload）判断，更准。
        # ⚠️ 不要按标题过滤。之前只在「仅答题」模式里放行标题含
        # 测验/测试/考试/练习 的作业，结果「绘制一下电机连续运转的plc外部接线图」
        # （页面里其实是【简答题】）被当成「非测验类作业」永远跳过，
        # 用户看到 2.1 下面那个作业一次都没提交。
        # 「仅答题」的本意是只做作业不刷视频，不是只做名字像测验的作业。
        # 真正答不了的（作图题/上传题）由 QuizSolver._work_kind 按页面结构判断。

        try:
            from .quiz import QuizAborted, QuizSolver

            # 浏览器链路同时负责字体解码、题目完整性校验和作业提交；
            # AI / 本地题库 / 在线接口由 QuizSolver 按配置选择。
            solver = QuizSolver(self.session, self.session.account_id, gate=self.gate,
                                config=self.config)
            result = solver.solve(course, task)
            if result.get("ok"):
                emit_log("INFO", MODULE,
                         f"测验已提交：{title} {result.get('detail', '')[:80]}",
                         self.session.account_id)
                self.gate.sleep(random.uniform(2.0, 4.0))
                return
            if result.get("skipped"):
                # 已提交过 / 题型不支持 —— 正常跳过，不算失败
                emit_log("INFO", MODULE,
                         f"跳过「{title[:26]}」：{result.get('detail', '')}",
                         self.session.account_id)
                raise TaskFailed(f"skipped:{result.get('detail') or '跳过'}")
            emit_log("WARN", MODULE,
                     f"浏览器答题未成功：{result.get('detail', '')[:80]}，转接口模式",
                     self.session.account_id)
        except QuizAborted:
            raise TaskAborted()
        except TaskFailed:
            # Browser-side "already submitted"/"unsupported" decisions are
            # terminal for this task. Never fall through to the REST submit
            # path, which could create a duplicate submission.
            raise
        except Exception as exc:
            emit_log("WARN", MODULE,
                     f"浏览器答题异常：{str(exc)[:80]}，转接口模式",
                     self.session.account_id)

        extra = task.get("extra") or {}
        work_id = str(extra.get("workid") or task.get("object_id") or task.get("job_id") or "")
        if not work_id:
            raise TaskFailed("缺少 workId")
        # 浏览器链路可能已把答卷交上去（只是响应没读到）；接口兜底提交前
        # 再确认一次，避免重复提交被判「作答异常」。
        if self._quiz_looks_submitted(course, task):
            raise TaskFailed("skipped:已提交（浏览器链路已提交，防重复）")
        payload = self.api.get_work_questions(
            course_id=course["course_id"], clazz_id=course["clazz_id"],
            work_id=work_id, knowledge_id=task.get("knowledge_id") or "",
            job_id=task.get("job_id") or "",
        )
        if not payload.get("ok"):
            # 接口拿不到题目时不要再转页面模式：页面对 quiz 只会「打开+滚动」，
            # 滚动完就返回 True，任务被标成完成但一道题没答（假完成）。
            # 宁可标跳过，等下次 AI 链路恢复再说。
            emit_log("WARN", MODULE,
                     f"题目接口无数据，跳过（不转页面模式）：{title[:30]}",
                     self.session.account_id)
            raise TaskFailed("skipped:题目接口无数据")
        questions = payload.get("questions") or []
        if not questions:
            # ok=True 但过滤后 0 道题（接口返回非 dict 条目）：提交空答卷会把
            # 作答机会烧成 0 分卷且不可重交。
            emit_log("WARN", MODULE,
                     f"题目列表为空，拒绝提交空答卷：{title[:30]}", self.session.account_id)
            raise TaskFailed("skipped:题目列表为空，拒绝提交空答卷")
        answers: list[dict] = []
        for q in questions:
            if not self.gate.wait():
                raise TaskAborted()
            options = q.get("options") or []
            hit = self.answer_engine.solve(
                q["stem"], options, q.get("qtype", ""), allow_page=False)
            if hit is None or hit.detail.get("need_page"):
                emit_log("WARN", MODULE,
                         f"答案未命中，跳过（不转页面模式）：{title[:30]}",
                         self.session.account_id)
                raise TaskFailed("skipped:答案未命中")
            answers.append({"question_id": q["question_id"], "answer": hit.answer,
                            "source": hit.source})
            if hit.source != AnswerSource.LOCAL.value:
                # 非本地命中（在线/页面/人工）：只记录「我的答案」(猜测值)，
                # 不把猜测当正确答案写入错题本，否则后续拿错题本当题库会引入错误数据。
                self.answer_engine.record_wrong(
                    self.session.account_id, course["id"], q["stem"], options,
                    hit.answer, "", hit.source,
                )
            delay = random.uniform(
                float(self.config.get("answer.min_delay", "3") or 3),
                float(self.config.get("answer.max_delay", "10") or 10),
            )
            if not self.gate.sleep(delay):
                raise TaskAborted()

        if len(answers) != len(questions):
            # 防御性校验：漏题答卷整卷作废，宁可不交。
            raise TaskFailed(
                f"nonretry:答案数不符（{len(answers)}/{len(questions)}），拒绝提交")
        submitted = self.api.submit_work(
            course_id=course["course_id"], clazz_id=course["clazz_id"], work_id=work_id,
            answers=answers, answerwqbid=payload.get("answerwqbid", ""),
            job_id=task.get("job_id") or "", knowledge_id=task.get("knowledge_id") or "",
        )
        if not submitted.ok:
            raise TaskFailed(f"提交失败 {submitted.status} {submitted.error}")
        if not _submit_response_ok(submitted):
            raise TaskFailed(f"提交未被服务端接受：{(submitted.text or '')[:120]}")
        emit_log("INFO", MODULE, f"测验提交：{task['title']}（{len(answers)} 题）",
                 self.session.account_id)

    # ---------------------------------------------------------- 签到
    def _do_signin(self, task: dict, course: dict) -> None:
        actives = self.api.get_active_list(course["course_id"], course["clazz_id"])
        if not actives:
            raise TaskFailed("当前无签到活动")
        res = self.api.sign_in(actives[0]["active_id"])
        if not res.ok:
            raise NeedPageFallback("签到接口失败")
        self.gate.sleep(random.uniform(1.0, 2.0))

    # ---------------------------------------------------------- 页面兜底
    def _run_page(self, task: dict, course: dict) -> bool:
        if self.page_executor is None:
            emit_log("WARN", MODULE, "页面模式不可用（未注入执行器）", self.session.account_id)
            return False
        try:
            self.mode = RunMode.PAGE
            ok = bool(self.page_executor(course, task))
        except Exception as exc:
            emit_log("ERROR", MODULE, f"页面模式异常：{exc}", self.session.account_id)
            ok = False
        finally:
            self.mode = RunMode.API
        if ok:
            emit_log(
                "INFO", MODULE,
                f"页面动作完成，等待服务端确认：{task['title']}",
                self.session.account_id,
            )
        return ok

    @staticmethod
    def _raise_identity_if_required(task: dict) -> None:
        face = task.pop("_face_verification_required", None)
        if face:
            raise IdentityVerificationRequired(
                "学习通要求账号本人完成人脸信息采集")

    def _abort_for_identity(self, task: dict, course: dict) -> tuple[bool, str]:
        """人脸验证要求：置 PENDING + 友好提示 + 中止整门课。"""
        TaskRepo.set_status(int(task["id"]), TaskState.PENDING.value)
        self._emit_task(task, course, TaskState.PENDING.value)
        emit_log(
            "ERROR", MODULE,
            "课程已暂停：学习通要求账号本人完成人脸信息采集；"
            "完成验证后请重新开始该课程",
            self.session.account_id,
        )
        return False, "aborted"

    # ---------------------------------------------------------- 服务端校验
    def _confirm_remote_settled(self, task: dict, course: dict) -> bool | None:
        """短时轮询服务端完成状态，兼容异步回写。

        活已经干完（提交/上报已发出）才走到这里，因此轮询期间收到停止
        信号**不再抛 TaskAborted**（那会把已提交的任务回退成 PENDING），
        只是提前结束轮询、把当前判定结果如实返回。
        """
        try:
            timeout = max(0.0, float(
                self.config.get("study.confirm_timeout", "15") or 0))
        except (TypeError, ValueError):
            timeout = 15.0
        state = self._confirm_remote(task, course)
        deadline = time.time() + timeout
        while state is not True and time.time() < deadline:
            if self.gate.stopped:
                break
            if not self.gate.sleep(min(2.0, max(0.2, deadline - time.time()))):
                break
            state = self._confirm_remote(task, course)
        return state

    def _confirm_remote(self, task: dict, course: dict) -> bool | None:
        """回查任务点是否真的在服务端完成。True/False/None(请求失败、未知)。"""
        knowledge_id = task.get("knowledge_id") or ""
        if not knowledge_id:
            return None
        try:
            cards = self.api.get_cards(
                course["course_id"], course["clazz_id"], knowledge_id,
                num=0, cpi=course.get("cpi") or "",
            )
        except Exception:
            return None
        if not cards.get("ok"):
            return None
        key = task.get("task_key")
        for remote in cards.get("tasks", []):
            if remote.get("task_key") == key:
                state = self.api.task_completion(remote)
                if state is True:
                    return True
                # 文档/PPT 的完成标记不一定回写到单张卡片，但章节页会及时
                # 把该知识点的 pending 数降为 0。以章节级服务端状态兜底。
                try:
                    prog = self.api.get_server_progress(
                        course["course_id"], course["clazz_id"])
                    left = (prog.get("pending_by_kid") or {}).get(knowledge_id)
                except Exception:
                    left = None
                if left == 0:
                    return True
                if isinstance(left, int) and left > 0:
                    return False
                return state
        # 成功的卡片响应中没有这个本地任务，说明本地缓存已过期，按未完成处理。
        return False

    def verify_course(self, course_ref: int) -> dict:
        """课程全部任务完成后，强制全量回查服务端状态。"""
        course = CourseRepo.get(course_ref)
        if not course:
            return {"ok": False}
        from ..core.repo import ChapterRepo

        mismatched = 0
        unknown = 0
        try:
            server_progress = self.api.get_server_progress(
                course["course_id"], course["clazz_id"])
        except Exception:
            server_progress = {}
        pending_by_kid = server_progress.get("pending_by_kid") or {}
        for chapter in ChapterRepo.list_for_course(course_ref):
            cards = self.api.get_cards(
                course["course_id"], course["clazz_id"],
                chapter.get("knowledge_id") or chapter.get("chapter_id") or "",
                num=0, cpi=course.get("cpi") or "",
            )
            if not cards.get("ok"):
                unknown += 1
                continue
            remote = {t["task_key"]: t for t in cards.get("tasks", [])}
            chapter_left = pending_by_kid.get(
                str(chapter.get("knowledge_id") or chapter.get("chapter_id") or ""))
            for local in TaskRepo.list_for_course(course_ref):
                if local.get("chapter_ref") != chapter["id"]:
                    continue
                if local["status"] != TaskState.DONE.value:
                    continue
                state = self.api.task_completion(remote.get(local["task_key"]))
                if state is True:
                    continue
                if chapter_left == 0:
                    continue
                if state is None:
                    unknown += 1
                    continue
                if state is False:
                    TaskRepo.set_status(int(local["id"]), TaskState.PENDING.value,
                                        "服务端未标记完成，重置")
                    mismatched += 1
        if mismatched:
            emit_log("WARN", MODULE, f"二次校验回滚 {mismatched} 个任务点为待完成",
                     self.session.account_id)
        self._refresh_course_counts(course_ref)
        if unknown:
            emit_log("WARN", MODULE, f"二次校验有 {unknown} 项无法确认，保持原状态",
                     self.session.account_id)
        return {"ok": unknown == 0, "mismatched": mismatched, "unknown": unknown}

    # ---------------------------------------------------------- 内部工具
    def _count_failure(self, task: dict, message: str) -> None:
        """熔断计数只针对视频/文档任务（见 run_course 的熔断注释）；
        测验/作业失败不应该拖累整门课的熔断。"""
        ttype = str(task.get("task_type") or "")
        if ttype in (TaskType.VIDEO.value, TaskType.AUDIO.value,
                     TaskType.DOCUMENT.value, TaskType.PPT.value):
            self.session.note_failure(message)

    def _refresh_course_counts(self, course_ref: int) -> None:
        """刷新课程进度时使用服务端任务点数字，不拿本地任务条数覆盖。"""
        course = CourseRepo.get(course_ref)
        if not course:
            return
        try:
            prog = self.api.get_server_progress(
                course["course_id"], course["clazz_id"])
        except Exception:
            return
        if not prog.get("ok"):
            return
        if prog.get("task_counts_known") is False:
            # 章节节点统计不是任务点总数，不能写进课程 total_points。
            return
        total = int(prog.get("total") or 0)
        done = int(prog.get("done") or 0)
        status = "finished" if total and done >= total else None
        CourseRepo.set_counts(course_ref, total, done, status)

    def _emit_task(self, task: dict, course: dict, state: str, error: str = "",
                   percent: float | None = None) -> None:
        bus.emit(EV_TASK, {
            "account_id": self.session.account_id,
            "course_ref": course["id"],
            "course_name": course.get("name", ""),
            "task_id": task["id"],
            "task_key": task.get("task_key"),
            "task_type": task.get("task_type"),
            "title": task.get("title", ""),
            "state": state,
            "error": error,
            "percent": percent,
            "chapter": task.get("chapter_name", ""),
        })


def _media_passed(res) -> bool:
    """学习通媒体上报成功判定：HTTP 2xx 且明确isPassed 为真。

    不接受错误页里出现的 ``isPassed`` 字样（例如 ``isPassed:false``），也
    不接受 HTTP 4xx/5xx 的 JSON 成功标记：调用方随后会据此推进续播点并标完成。
    """
    try:
        status = int(getattr(res, "status", 0) or 0)
    except (TypeError, ValueError):
        return False
    if status < 200 or status >= 400:
        return False
    if not getattr(res, "ok", True):
        return False
    data = getattr(res, "json", None)
    if isinstance(data, dict):
        for key in ("isPassed", "passed", "success", "result"):
            if key in data:
                value = data[key]
                if isinstance(value, bool):
                    return value
                return str(value).strip().lower() in ("true", "1", "success")
        return False
    text = (getattr(res, "text", "") or "").strip().lower()
    return text in ("true", "1")


def _submit_response_ok(res) -> bool:
    """REST 测验提交的业务成功判定：HTTP 2xx 不等于交卷成功。"""
    data = getattr(res, "json", None)
    if isinstance(data, dict):
        for key in ("success", "result", "status"):
            if key in data:
                return str(data[key]).strip().lower() in ("true", "1", "success")
        if data.get("score") or data.get("totalScore"):
            return True
        return False
    text = str(getattr(res, "text", "") or "").strip().lower()
    if any(neg in text for neg in ("失败", "异常", "错误", "false", "error")):
        return False
    return "success" in text or '"status":true' in text.replace(" ", "") or '"status": true' in text


def chapter_summary(course_ref: int) -> list[dict]:
    from .progress import chapter_progress

    return chapter_progress(course_ref)
