# -*- coding: utf-8 -*-
"""一次性后台任务：把耗时调用丢进线程池，结果回到主线程。

界面里所有「同步课程 / 校验会话 / 导入题库」这类动作都走这里，
保证点击后界面不卡、且回调一定在主线程执行。
"""

from __future__ import annotations

import functools
import warnings
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal


class _Signals(QObject):
    done = Signal(object)
    error = Signal(str)
    progress = Signal(object)


class Job(QRunnable):
    def __init__(self, fn: Callable[..., Any], *args, **kwargs):
        super().__init__()
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.signals = _Signals()
        self.cancelled = False   # shutdown() 后不再回调，避免触达已销毁控件
        self.setAutoDelete(False)   # 生命周期交给 _live_jobs 管

    def run(self) -> None:
        try:
            result = self.fn(*self.args, **self.kwargs)
        except Exception as exc:  # 后台异常统一转成信号，避免线程内炸掉
            if not self.cancelled:
                try:
                    self.signals.error.emit(f"{type(exc).__name__}: {exc}")
                except RuntimeError:
                    pass  # shutdown() 释放中，信号源已销毁
            return
        if not self.cancelled:
            try:
                self.signals.done.emit(result)
            except RuntimeError:
                pass  # shutdown() 释放中，信号源已销毁


_live_jobs: set[Job] = set()
_pool = QThreadPool.globalInstance()


def _guard(callback: Callable[..., Any]) -> Callable[..., Any]:
    """回调包一层：窗口销毁后回调触达已销毁 QObject 会抛 RuntimeError，
    这里直接吞掉，不让一次性任务的收尾把进程炸掉。"""

    @functools.wraps(callback)
    def wrapper(*args, **kwargs):
        try:
            return callback(*args, **kwargs)
        except RuntimeError:
            pass

    return wrapper


def run_async(fn: Callable[..., Any], on_done: Callable[[Any], None] | None = None,
              on_error: Callable[[str], None] | None = None, *args, **kwargs) -> Job:
    job = Job(fn, *args, **kwargs)
    _live_jobs.add(job)

    # 不能在这个回调里立刻丢弃 job：那会让 _Signals 这个 QObject 被回收，
    # 而 Qt 还在派发它的信号 → "Signal source has been deleted"。
    # 推迟到事件循环后续轮次再释放（留 3 秒余量）。
    def _cleanup(*_):
        QTimer.singleShot(3000, lambda: _live_jobs.discard(job))

    if on_done:
        job.signals.done.connect(_guard(on_done))
    job.signals.done.connect(_cleanup)
    if on_error:
        job.signals.error.connect(_guard(on_error))
    else:
        job.signals.error.connect(lambda msg: print(f"[job error] {msg}"))
    job.signals.error.connect(_cleanup)
    _pool.start(job)
    return job


def shutdown(wait_ms: int = 3000) -> None:
    """退出清理（closeEvent 里先调）：断开在途任务的回调、给线程池收尾时间。

    run_async 的一次性任务（同步/导入等）可能在窗口销毁后才完成，
    回调触达已销毁控件会崩；这里直接断开所有在途 Job 的 signals 连接。
    """
    for job in list(_live_jobs):
        job.cancelled = True
        for sig in (job.signals.done, job.signals.error, job.signals.progress):
            try:
                with warnings.catch_warnings():
                    # 无连接的 disconnect 会刷一条 RuntimeWarning，清理路径静音
                    warnings.simplefilter("ignore", RuntimeWarning)
                    sig.disconnect()
            except Exception:  # noqa: BLE001  信号源已销毁/无连接，清理不许中断
                pass
    # 注意：_live_jobs 必须等线程池收尾后才能清，否则在途 Job 失去强引用
    # 被 GC，_Signals 先于 run() 消失 → "Signal source has been deleted"。
    # 超时时保留强引用，宁可进程退出后由解释器统一回收，也不能提前 GC。
    if _pool.waitForDone(wait_ms):
        _live_jobs.clear()
