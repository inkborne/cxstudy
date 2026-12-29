# -*- coding: utf-8 -*-
"""任务调度层：线程池 + 优先级队列 + 单任务暂停/继续/停止。

为什么自己维护队列而不用 ``QThreadPool.start()`` 全丢进去：
1. 需要「优先级 + 可取消 + 队列可视化」；
2. 需要把并发数在运行期调低时依然可控（只会少取，不会打断在跑的）；
3. 需要在所有单元结束后统一发 EV_RUN 汇总。

线程模型：1 个主线程（Qt 事件循环）+ N 个工作线程。工作线程只通过
``SignalBus`` 与界面通信，不直接摸任何 QWidget。
"""

from __future__ import annotations

import threading
import time
from typing import Callable

from ..constants import AccountState
from ..core.bus import EV_ERROR, EV_QUEUE, EV_RUN, EV_TASK, bus, emit_log
from ..engines.account import account_manager
from ..engines.study import FuseTripped, PauseGate, StudyEngine
from .task import TaskUnit, UnitState

try:
    from PySide6.QtCore import QCoreApplication, QObject, QRunnable, QThreadPool, QTimer, Signal

    HAS_QT = True
except Exception:  # pragma: no cover
    QObject = object  # type: ignore
    QRunnable = object  # type: ignore
    QThreadPool = None  # type: ignore
    QTimer = None  # type: ignore
    Signal = None  # type: ignore
    HAS_QT = False

MODULE = "scheduler"


class UnitRunnable(QRunnable if HAS_QT else object):  # type: ignore[misc]
    """在工作线程里跑一个 TaskUnit。"""

    def __init__(self, unit: TaskUnit, scheduler: "Scheduler"):
        super().__init__()
        self.unit = unit
        self.scheduler = scheduler

    def run(self) -> None:  # noqa: D401
        sched = self.scheduler
        unit = self.unit
        # 状态已在 _pump 里标过 RUNNING。这里**不能**再 mark(RUNNING)：
        # 用户恰在窗口期点暂停（gate.pause + mark(PAUSED)）会被这次 mark 洗回
        # RUNNING，但 gate 仍暂停，resume() 因状态不对拒绝执行 → 单元死锁。
        try:
            if unit.gate is not None and unit.gate.stopped:
                unit.mark(UnitState.STOPPED)
                return
            session = account_manager.get(unit.account_id)
            if session is None:
                raise RuntimeError("账号会话不存在")
            if session.state in (AccountState.NEED_LOGIN.value, AccountState.EXPIRED.value):
                raise RuntimeError("会话已失效，需重新登录")
            if session.state == AccountState.RISK.value:
                raise RuntimeError("账号处于风控熔断状态，请单独校验/登录后再运行")
            if sched.page_executor_factory:
                try:
                    page_executor = sched.page_executor_factory(
                        session, unit.gate, config=unit.config or sched.config)
                except TypeError as exc:
                    # 兼容旧的两参数工厂；只回退参数签名错误，不能吞工厂内部异常。
                    if "config" not in str(exc):
                        raise
                    page_executor = sched.page_executor_factory(session, unit.gate)
            else:
                page_executor = None
            engine = StudyEngine(
                session, config=unit.config or sched.config, gate=unit.gate,
                page_executor=page_executor,
            )
            try:
                stat = engine.run_course(unit.course_ref)
            finally:
                engine.close()   # AnswerEngine 的在线搜题 Session 不关会泄漏
            unit.stat = stat
            if unit.is_terminal:
                # shutdown 已兜底收尾：迟到的 worker 不再覆盖状态或重复发事件。
                return
            if stat.get("aborted"):
                unit.mark(UnitState.STOPPED)
            elif stat.get("ok") is False:
                # 引擎级错误返回（course_not_found 等）没有 aborted 键，
                # 不能标 FINISHED——监控页会显示“已完成”且错误列为空。
                unit.mark(UnitState.FAILED,
                          str(stat.get("error") or "引擎执行失败"))
            else:
                unit.mark(UnitState.FINISHED)
        except FuseTripped as exc:
            if not unit.is_terminal:
                unit.mark(UnitState.FAILED, str(exc))
        except Exception as exc:
            if unit.is_terminal:
                return
            unit.mark(UnitState.FAILED, f"{type(exc).__name__}: {exc}")
            emit_log("ERROR", MODULE, f"单元异常：{unit.label} — {exc}", unit.account_id)
            bus.emit(EV_ERROR, {"account_id": unit.account_id, "unit": unit.key,
                                "error": str(exc)})
        finally:
            if not unit.is_terminal or unit in sched._running.values():
                sched._on_unit_done(unit)


class Scheduler(QObject if HAS_QT else object):  # type: ignore[misc]
    _kick = Signal() if HAS_QT else None

    def __init__(self, max_concurrency: int = 3, config: dict[str, str] | None = None,
                 page_executor_factory: Callable | None = None):
        super().__init__()
        self._lock = threading.RLock()
        self.max_concurrency = max(1, int(max_concurrency))
        self.config = config or {}
        self.page_executor_factory = page_executor_factory
        self._queue: list[TaskUnit] = []
        self._running: dict[str, TaskUnit] = {}
        self._running_accounts: dict[int, int] = {}
        self._finished: list[TaskUnit] = []
        self._all_done_pending = False
        #: 当前这一批（从有活动任务 → 全部结束）完成的单元，用于「全部完成」推送里的账号/科目明细
        self._batch_finished: list[TaskUnit] = []
        self.pool = QThreadPool() if HAS_QT else None
        if self.pool:
            self.pool.setMaxThreadCount(self.max_concurrency)
            self._kick.connect(self._pump)
        # 运行期：任务点事件 → 更新单元统计；每秒刷新一次耗时
        bus.on(EV_TASK, self._on_task_event)
        self._tick = QTimer() if HAS_QT else None
        if self._tick:
            self._tick.setInterval(1000)
            self._tick.timeout.connect(self._on_tick)
            self._tick.start()

    # ---------------------------------------------------------- 运行期统计
    def _on_task_event(self, payload: dict) -> None:
        """把引擎的任务点事件折算成单元的 done/total，监控页才有进度。"""
        try:
            account_id = payload.get("account_id")
            course_ref = payload.get("course_ref")
            state = payload.get("state")
        except AttributeError:
            return
        with self._lock:
            running = list(self._running.values())
        for unit in running:
            if unit.account_id != account_id or unit.course_ref != course_ref:
                continue
            stat = dict(unit.stat or {})
            if state == "start":
                stat["total"] = int(payload.get("total") or 0)
                stat["done"] = 0
                stat["failed"] = 0
                stat["skipped"] = 0
                stat["current_task"] = ""
            elif state == "running":
                t = str(payload.get("title") or "").strip()
                if t:
                    stat["current_task"] = t
            elif state == "done":
                stat["done"] = int(stat.get("done", 0)) + 1
                stat.setdefault("total", stat["done"])
            elif state == "skipped":
                stat["skipped"] = int(stat.get("skipped", 0)) + 1
                stat.setdefault("total",
                                int(stat.get("done", 0)) + int(stat.get("skipped", 0)))
            elif state == "failed":
                stat["failed"] = int(stat.get("failed", 0)) + 1
            stat.setdefault("total", 0)
            stat.setdefault("done", 0)
            stat.setdefault("failed", 0)
            stat.setdefault("skipped", 0)
            unit.stat = stat
            break

    def _on_tick(self) -> None:
        """每秒刷一次，让「耗时」和「进度」是活的。"""
        with self._lock:
            has_running = bool(self._running)
        if has_running:
            self._broadcast_queue()

    # ---------------------------------------------------------- 提交
    def submit(self, account_id: int, course_ref: int, course_name: str = "",
               account_label: str = "", priority: int = 0) -> TaskUnit:
        unit = TaskUnit(account_id=account_id, course_ref=course_ref,
                        course_name=course_name, account_label=account_label,
                        priority=priority, gate=PauseGate(),
                        # 配置在提交时快照进单元：排队中的任务不能被下一次
                        # 提交的全局配置替换（仅答题批次会被完整批次改成刷视频）。
                        config=dict(self.config))
        with self._lock:
            existing = next(
                (u for u in self._queue + list(self._running.values())
                 if u.key == unit.key and u.is_active),
                None,
            )
            if existing is not None:
                emit_log("WARN", MODULE, f"任务已在队列中，忽略重复提交：{unit.label}", account_id)
                return existing
            self._queue.append(unit)
            self._queue.sort(key=lambda u: (-u.priority, u.created_at))
        emit_log("INFO", MODULE, f"入队：{unit.label}", account_id)
        self._broadcast_queue()
        self._schedule_pump()
        return unit

    def submit_many(self, items: list[dict]) -> list[TaskUnit]:
        units = [self.submit(**kw) for kw in items]
        return units

    # ---------------------------------------------------------- 控制
    def pause(self, unit_id: str) -> bool:
        with self._lock:
            unit = self._find(unit_id)
            # _running 中的单元即使还在启动窗口（state 仍是 QUEUED）也可暂停，
            # gate 会记住暂停态，worker 进入引擎后第一处 gate.wait() 生效。
            if unit and unit.state in (UnitState.RUNNING, UnitState.QUEUED) \
                    and unit in self._running.values():
                unit.gate.pause()
                unit.mark(UnitState.PAUSED)
            else:
                unit = None
        if unit is not None:
            self._broadcast_queue()
            return True
        return False

    def resume(self, unit_id: str) -> bool:
        unit = self._find(unit_id)
        if unit and unit.state == UnitState.PAUSED:
            unit.gate.resume()
            unit.mark(UnitState.RUNNING)
            self._broadcast_queue()
            return True
        return False

    def stop(self, unit_id: str) -> bool:
        removed = False
        with self._lock:
            unit = self._find(unit_id)
            if not unit:
                return False
            if unit in self._queue:
                self._queue.remove(unit)
                unit.mark(UnitState.CANCELLED)
                removed = True
            if unit.gate:
                unit.gate.stop()
            # 已被 _pump 取走但还没真正进入引擎的单元：直接标 CANCELLED，
            # 不能留在 QUEUED/RUNNING 让 worker 继续跑。
            if unit in self._running.values() and unit.state == UnitState.QUEUED:
                unit.mark(UnitState.CANCELLED)
        self._broadcast_queue()
        if removed:
            # 排队单元被取消不走 _on_unit_done：全部取消时也要发 all_done，
            # 否则“全部结束”通知、题库刷新等收尾动作全部漏掉。
            self._maybe_all_done()
        return True

    def stop_all(self) -> None:
        with self._lock:
            queued = list(self._queue)
            self._queue.clear()
            running = list(self._running.values())
        for u in queued:
            u.mark(UnitState.CANCELLED)
        for u in running:
            if u.gate:
                u.gate.stop()
            if u.state == UnitState.QUEUED:
                u.mark(UnitState.CANCELLED)
        self._broadcast_queue()
        emit_log("INFO", MODULE, "已请求停止全部任务")
        if not running:
            if queued:
                self._all_done_pending = True
            self._maybe_all_done()

    def _emit_all_done(self) -> None:
        with self._lock:
            if self._queue or self._running:
                return
            if self._batch_finished:
                self._all_done_pending = False
                batch = [u.as_dict() for u in self._batch_finished]
                self._batch_finished.clear()
            elif self._all_done_pending:
                self._all_done_pending = False
                batch = []
            else:
                return
        bus.emit(EV_RUN, {"unit": None, "remaining": 0, "all_done": True, "finished": batch})

    def _maybe_all_done(self) -> None:
        if self.active_count == 0:
            self._emit_all_done()

    def set_max_concurrency(self, value: int) -> None:
        self.max_concurrency = max(1, min(8, int(value)))
        if self.pool:
            self.pool.setMaxThreadCount(self.max_concurrency)
        self._schedule_pump()

    # ---------------------------------------------------------- 查询
    def snapshot(self) -> dict:
        with self._lock:
            return {
                "queued": [u.as_dict() for u in self._queue],
                "running": [u.as_dict() for u in self._running.values()],
                "finished": [u.as_dict() for u in self._finished[-50:]],
                "max_concurrency": self.max_concurrency,
            }

    @property
    def active_count(self) -> int:
        with self._lock:
            return len(self._running) + len(self._queue)

    @property
    def is_idle(self) -> bool:
        return self.active_count == 0

    def _find(self, unit_id: str) -> TaskUnit | None:
        with self._lock:
            for u in self._queue:
                if u.unit_id == unit_id:
                    return u
            return self._running.get(unit_id)

    # ---------------------------------------------------------- 泵
    @staticmethod
    def _next_eligible_index(queue: list[TaskUnit],
                             running_accounts: dict[int, int]) -> int | None:
        """选择队首可运行单元：同一账号有运行任务时跳过。"""
        return next(
            (i for i, u in enumerate(queue)
             if running_accounts.get(u.account_id, 0) == 0),
            None,
        )

    def _schedule_pump(self) -> None:
        if HAS_QT and QCoreApplication.instance() is not None:
            self._kick.emit()
        else:
            self._pump()

    def _effective_limit_locked(self) -> int:
        """并发上限：按不同账号计数，同一账号永远只占一个槽位。

        配置项 study.max_concurrency 只是下限兜底；实际待跑的不同账号超过它时，
        上限自动扩展到账号数，避免不同账号因为配置偏小被无谓串行排队。
        """
        accounts = set(self._running_accounts)
        accounts.update(u.account_id for u in self._queue)
        return max(self.max_concurrency, len(accounts))

    def _pump(self) -> None:
        """取任务填满并发槽位。仅在主线程调用。"""
        while True:
            with self._lock:
                if not self._queue:
                    break
                limit = self._effective_limit_locked()
                if len(self._running) >= limit:
                    break
                # 同一账号共享 Cookie/Session/熔断状态，必须串行。
                # 不同账号各占一个槽位，可同时运行。
                next_index = self._next_eligible_index(self._queue, self._running_accounts)
                if next_index is None:
                    break
                unit = self._queue.pop(next_index)
                self._running[unit.unit_id] = unit
                self._running_accounts[unit.account_id] = (
                    self._running_accounts.get(unit.account_id, 0) + 1
                )
                # 状态迁移与出队在同一把锁内完成，避免锁外窗口被 pause/stop 穿插。
                unit.mark(UnitState.RUNNING)
            if self.pool and self.pool.maxThreadCount() < limit:
                self.pool.setMaxThreadCount(limit)
            runnable = UnitRunnable(unit, self)
            try:
                if self.pool:
                    self.pool.start(runnable)
                else:  # headless
                    threading.Thread(target=runnable.run, daemon=True).start()
            except Exception as exc:
                with self._lock:
                    self._running.pop(unit.unit_id, None)
                    left = self._running_accounts.get(unit.account_id, 0) - 1
                    if left > 0:
                        self._running_accounts[unit.account_id] = left
                    else:
                        self._running_accounts.pop(unit.account_id, None)
                unit.mark(UnitState.FAILED, f"线程启动失败：{type(exc).__name__}: {exc}")
                emit_log("ERROR", MODULE, f"单元启动失败：{unit.label} — {exc}", unit.account_id)
                bus.emit(EV_ERROR, {"account_id": unit.account_id, "unit": unit.key,
                                    "error": str(exc)})
            self._broadcast_queue()

    def _on_unit_done(self, unit: TaskUnit) -> None:
        with self._lock:
            self._running.pop(unit.unit_id, None)
            left = self._running_accounts.get(unit.account_id, 0) - 1
            if left > 0:
                self._running_accounts[unit.account_id] = left
            else:
                self._running_accounts.pop(unit.account_id, None)
            self._finished.append(unit)
            del self._finished[:-50]   # 只保留最近 50 条，防止无界增长
            self._batch_finished.append(unit)
            del self._batch_finished[:-100]
        emit_log("INFO", MODULE,
                 f"单元结束：{unit.label} → {unit.state} "
                 f"({unit.stat.get('done', 0)}/{unit.stat.get('total', 0)})",
                 unit.account_id)
        bus.emit(EV_RUN, {"unit": unit.as_dict(), "remaining": self.active_count})
        self._broadcast_queue()
        self._schedule_pump()
        if self.active_count == 0:
            self._emit_all_done()

    def _broadcast_queue(self) -> None:
        bus.emit(EV_QUEUE, self.snapshot())

    # ---------------------------------------------------------- 生命周期
    def wait_all(self, timeout_ms: int = 0) -> bool:
        """等待队列和运行单元全部结束。

        不能只调用 ``QThreadPool.waitForDone``：同一账号串行时，后续任务还在
        自己的队列里，线程池可能已经空闲但调度并未结束。GUI 主线程还必须
        processEvents，否则排队用的 ``_kick`` 信号永远得不到派发。
        """
        deadline = None if timeout_ms <= 0 else time.time() + timeout_ms / 1000.0
        while not self.is_idle:
            if deadline is not None and time.time() >= deadline:
                return False
            self._schedule_pump()
            if HAS_QT and QCoreApplication.instance() is not None:
                QCoreApplication.processEvents()
                wait_ms = 100 if deadline is None else max(
                    1, min(100, int((deadline - time.time()) * 1000)))
                self.pool.waitForDone(wait_ms)
            else:
                threading.Event().wait(0.1)
        return True

    def shutdown(self) -> None:
        self.stop_all()
        if self._tick:
            self._tick.stop()
        bus.off(EV_TASK, self._on_task_event)
        if self.pool:
            self.pool.clear()
            # CDP 的取消检查最长约 5 秒一次，给工作线程留出干净退出的时间。
            self.pool.waitForDone(15_000)
        # pool.clear() 可能丢弃「已入 _running 但还没真正启动」的 runnable，
        # 它们的 _on_unit_done 永远不会来——这里兜底收尾，别把计数卡住。
        with self._lock:
            leftovers = list(self._running.values())
            self._running.clear()
            self._running_accounts.clear()
        for u in leftovers:
            u.mark(UnitState.STOPPED, "程序退出时仍未结束")


# ============================================================ 实时运行快照（供内网 Web 只读展示）
_live_scheduler = None


def set_live_scheduler(scheduler) -> None:
    """主窗口创建 Scheduler 后登记；http_server 通过 live_scheduler_units() 只读查询。"""
    global _live_scheduler
    _live_scheduler = scheduler


def live_scheduler_units() -> list[dict]:
    """桌面端调度器当前正在执行的单元（running/paused）快照；没有桌面实例时返回 []。"""
    s = _live_scheduler
    if s is None:
        return []
    try:
        now = time.time()
        with s._lock:
            units = list(s._running.values())
            return [{
                "course_ref": int(u.course_ref),
                "account_id": int(u.account_id),
                "state": str(u.state),
                "elapsed": round(float(u.elapsed_seconds(now)), 1),
                "done": int((u.stat or {}).get("done") or 0),
                "total": int((u.stat or {}).get("total") or 0),
                "current_task": str((u.stat or {}).get("current_task") or ""),
                "failed": int((u.stat or {}).get("failed") or 0),
                "skipped": int((u.stat or {}).get("skipped") or 0),
            } for u in units]
    except Exception:  # noqa: BLE001
        return []
