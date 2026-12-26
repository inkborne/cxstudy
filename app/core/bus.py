# -*- coding: utf-8 -*-
"""信号总线：跨线程 → 主线程的唯一通道。

- 有 PySide6 时：内部 ``_Bridge`` 是 QObject，工作线程 emit 到它的 Signal，
  Qt 自动把分发排到主线程事件循环，杜绝「子线程碰界面」崩溃。
- 无 PySide6 时（headless / pytest）：退化为同线程回调，业务逻辑照常可测。

上层只用 ``bus.on(event, cb)`` / ``bus.emit(event, payload)``，不关心实现。
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)
from collections import defaultdict
from typing import Any, Callable

try:  # 允许后端在无 Qt 环境下单独测试
    from PySide6.QtCore import QObject, Signal

    HAS_QT = True
except Exception:  # pragma: no cover - 环境相关
    QObject = object  # type: ignore
    Signal = None  # type: ignore
    HAS_QT = False


# 事件名常量，避免各处魔法字符串
EV_PROGRESS = "progress"          # 四级进度刷新
EV_TASK = "task_state"            # 单个任务点状态变化
EV_LOG = "log"                    # 运行日志
EV_ACCOUNT = "account_state"      # 账号状态变化
EV_COURSE = "course_synced"       # 课程同步完成
EV_QUEUE = "queue"                # 调度队列变化
EV_RUN = "run_finished"           # 整体运行结束
EV_ERROR = "error"                # 引擎级错误
EV_ANSWER = "answer"              # 答题结果
EV_SYNC = "sync"                  # 课程同步进度（章节级，用于界面进度反馈）
EV_FACE_VERIFY = "face_verify"    # 学习通要求人脸采集/身份验证

ALL_EVENTS = (
    EV_PROGRESS, EV_TASK, EV_LOG, EV_ACCOUNT, EV_COURSE,
    EV_QUEUE, EV_RUN, EV_ERROR, EV_ANSWER, EV_SYNC, EV_FACE_VERIFY,
)


if HAS_QT:

    class _Bridge(QObject):  # type: ignore[misc]
        sig = Signal(str, object)

else:

    class _Bridge:  # type: ignore[no-redef]
        def __init__(self) -> None:
            self._cb: Callable[[str, Any], None] | None = None

        def set_callback(self, cb: Callable[[str, Any], None]) -> None:
            self._cb = cb

        def fire(self, event: str, payload: Any) -> None:
            if self._cb:
                self._cb(event, payload)


class SignalBus:
    """全局单例信号总线。"""

    def __init__(self) -> None:
        self._subs: dict[str, list[Callable[[Any], None]]] = defaultdict(list)
        self._bridge = _Bridge()
        if HAS_QT:
            self._bridge.sig.connect(self._dispatch)
        else:
            self._bridge.set_callback(self._dispatch)

    # ---------------------------------------------------------- 订阅
    def on(self, event: str, callback: Callable[[Any], None]) -> Callable[[Any], None]:
        if callback not in self._subs[event]:
            self._subs[event].append(callback)
        return callback

    def once(self, event: str, callback: Callable[[Any], None]) -> None:
        def wrapper(payload: Any) -> None:
            self.off(event, wrapper)
            callback(payload)

        self.on(event, wrapper)

    def off(self, event: str, callback: Callable[[Any], None]) -> None:
        if callback in self._subs.get(event, []):
            self._subs[event].remove(callback)

    def clear(self) -> None:
        self._subs.clear()

    # ---------------------------------------------------------- 发布
    def emit(self, event: str, payload: Any = None) -> None:
        """任意线程可调用。Qt 下经信号排队到主线程。"""
        if HAS_QT and not getattr(self, "_bridge_dead", False):
            try:
                self._bridge.sig.emit(event, payload)
                return
            except RuntimeError:
                # 程序退出/窗口销毁阶段，Qt 侧的 QObject 可能已经回收，emit 会抛
                # ``RuntimeError: Signal source has been deleted``。以前这个异常会
                # 一路冒到业务层（日志里表现为「会话校验异常: Signal source has been
                # deleted」），把整段校验带崩。标记后改走同线程直发：日志照常落库，
                # 已销毁的订阅者由 _dispatch 逐个吞掉异常。
                self._bridge_dead = True
                print("[bus] Qt 桥已销毁，后续事件走同线程直发")
        self._dispatch(event, payload)

    def emit_direct(self, event: str, payload: Any = None) -> None:
        """无视线程排队直接分发（仅测试或已在主线程时使用）。"""
        self._dispatch(event, payload)

    def _dispatch(self, event: str, payload: Any) -> None:
        for cb in list(self._subs.get(event, ())):
            try:
                cb(payload)
            except Exception as exc:  # 单个订阅者异常不能影响其它订阅者
                print(f"[bus] handler error on {event}: {exc}")


bus = SignalBus()


def emit_log(level: str, module: str, message: str, account_id: int | None = None,
             payload: Any = None) -> None:
    """日志同时落库 + 推界面。"""
    from .repo import LogRepo

    try:
        LogRepo.add(level, module, message, account_id, payload)
    except Exception:
        logger.debug("ignored exception (best-effort)", exc_info=True)
    bus.emit(EV_LOG, {
        "level": level, "module": module, "message": message,
        "account_id": account_id, "payload": payload,
    })
