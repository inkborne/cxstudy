# -*- coding: utf-8 -*-
"""调度任务单元：一个「账号 + 课程」就是最小执行单元。

状态机
    queued ──start──> running ──done──> finished
       │                 │
       │                 ├─pause──> paused ──resume──> running
       │                 └─stop───> stopped
       └─cancel──> cancelled
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any


class UnitState:
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    FINISHED = "finished"
    FAILED = "failed"
    STOPPED = "stopped"
    CANCELLED = "cancelled"


@dataclass
class TaskUnit:
    account_id: int
    course_ref: int
    course_name: str = ""
    account_label: str = ""
    priority: int = 0
    state: str = UnitState.QUEUED
    unit_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    gate: Any = None                      # PauseGate，运行时注入
    config: dict = field(default_factory=dict)  # 提交时的配置快照（防全局配置被下批篡改）
    created_at: float = field(default_factory=time.time)
    started_at: float = 0.0
    ended_at: float = 0.0
    paused_at: float = 0.0
    paused_total: float = 0.0
    stat: dict = field(default_factory=dict)
    error: str = ""

    @property
    def key(self) -> str:
        return f"{self.account_id}:{self.course_ref}"

    @property
    def label(self) -> str:
        owner = self.account_label or f"账号{self.account_id}"
        return f"{owner} / {self.course_name or f'课程{self.course_ref}'}"

    def elapsed_seconds(self, now: float | None = None) -> float:
        """有效运行耗时，暂停时间段不计入。"""
        if not self.started_at:
            return 0.0
        now = float(now if now is not None else time.time())
        end = self.ended_at or (
            self.paused_at if self.state == UnitState.PAUSED else now)
        paused = self.paused_total
        if self.paused_at and not self.ended_at:
            paused += max(0.0, min(end, now) - self.paused_at)
        return max(0.0, end - self.started_at - paused)

    def forecast(self, now: float | None = None) -> tuple[float | None, float | None,
                                                          float | None]:
        """按已完成样本估算（预计总耗时、预计剩余、完成时间戳）。

        返回 ``None`` 表示样本不足。终止数包含 done / skipped / failed，
        因为这三类都不会再次占用本单元时间。
        """
        total = int((self.stat or {}).get("total") or 0)
        if total <= 0 or not self.started_at:
            return None, None, None
        now = float(now if now is not None else time.time())
        elapsed = self.elapsed_seconds(now)
        stat = self.stat or {}
        terminal = min(total, sum(int(stat.get(k) or 0) for k in (
            "done", "skipped", "failed")))
        if terminal >= total:
            finish = self.ended_at or now
            return elapsed, 0.0, finish
        if terminal <= 0 or elapsed <= 0:
            return None, None, None
        per_task = elapsed / terminal
        remaining = per_task * (total - terminal)
        return elapsed + remaining, remaining, now + remaining

    def as_dict(self) -> dict:
        now = time.time()
        elapsed = self.elapsed_seconds(now)
        estimated_total, remaining, finish_at = self.forecast(now)
        return {
            "unit_id": self.unit_id,
            "key": self.key,
            "account_id": self.account_id,
            "account_label": self.account_label,
            "course_ref": self.course_ref,
            "course_name": self.course_name,
            "label": self.label,
            "state": self.state,
            "priority": self.priority,
            "elapsed": round(elapsed, 1),
            "estimated_total": round(estimated_total, 1)
            if estimated_total is not None else None,
            "remaining": round(remaining, 1) if remaining is not None else None,
            "estimated_finish_at": finish_at,
            "stat": self.stat,
            "error": self.error,
        }

    # ---------------------------------------------------------- 状态迁移
    def mark(self, state: str, error: str = "") -> None:
        now = time.time()
        # 终态不回退也不可二次覆盖：防止重复 mark(RUNNING) 把 PAUSED 洗掉，
        # 或 shutdown 已标 STOPPED 后迟到的 worker 又把状态改成 FINISHED。
        if self.ended_at:
            return
        self.state = state
        if error:
            self.error = error
        if state == UnitState.RUNNING and not self.started_at:
            self.started_at = now
        if state == UnitState.PAUSED and self.started_at and not self.paused_at:
            self.paused_at = now
        elif state == UnitState.RUNNING and self.paused_at:
            self.paused_total += max(0.0, now - self.paused_at)
            self.paused_at = 0.0
        if state in (UnitState.FINISHED, UnitState.FAILED, UnitState.STOPPED,
                     UnitState.CANCELLED):
            if self.paused_at:
                self.paused_total += max(0.0, now - self.paused_at)
                self.paused_at = 0.0
            self.ended_at = now

    @property
    def is_active(self) -> bool:
        return self.state in (UnitState.QUEUED, UnitState.RUNNING, UnitState.PAUSED)

    @property
    def is_terminal(self) -> bool:
        return self.state in (UnitState.FINISHED, UnitState.FAILED,
                              UnitState.STOPPED, UnitState.CANCELLED)
