# -*- coding: utf-8 -*-
"""执行器选择：页面任务默认走随包无窗口 Chromium。

为什么默认不用内置
------------------
内置 QtWebEngine 有两个实测问题：
1. 没有 H.264/AAC 解码器（`canPlayType('video/mp4; codecs="avc1…"')` 返回空串），
   学习通的 mp4 根本播不了；
2. 滚动要么用 `QApplication.sendEvent` 发 QWheelEvent（同步等渲染进程，
   渲染进程一忙就把主线程锁死），要么用 JS（`loadFinished` 不来时又没超时保护），
   在这台机器上表现为「点到文档任务就整个程序卡死」。

QtWebEngine 可选的文档模式仍保留，但视频和需要真实页面运行时的任务统一使用
随包 Chromium；不会启动系统 Edge/Chrome。
"""

from __future__ import annotations

import random
import threading
import time

from ..core.bus import emit_log

MODULE = "browser"

#: 这些类型可以交给内置浏览器
BUILTIN_TYPES = ("document", "ppt", "read")

#: 已被风控的账号 → 解除时间戳。到期自动放开，不用手动重启
#: key 是 account_id，缺失时退回 uid 字符串（绝不能共享 None 键）
_RISK_BLOCKED: dict[object, float] = {}
_RISK_LOCK = threading.Lock()

#: 触发风控后自动冷却多久（实测 20~30 分钟服务端会自己解除）
RISK_COOLDOWN = 20 * 60


def _blocked_for(acc: object) -> float:
    """返回还需等待的秒数（0 表示已经解除）。"""
    with _RISK_LOCK:
        until = _RISK_BLOCKED.get(acc)
        if not until:
            return 0
        left = until - time.time()
        if left <= 0:
            _RISK_BLOCKED.pop(acc, None)
            return 0
        return left


def _mark_blocked(acc: object) -> None:
    with _RISK_LOCK:
        _RISK_BLOCKED[acc] = time.time() + RISK_COOLDOWN


def _setting(config: dict[str, str] | None, key: str, default: str) -> str:
    if config is not None:
        return str(config.get(key, default) or default)
    try:
        from ..core.repo import ConfigRepo

        return str(ConfigRepo.get(key, default) or default)
    except Exception:
        return default


def _use_builtin(config: dict[str, str] | None = None) -> bool:
    return _setting(config, "browser.use_builtin", "0") == "1"


def _compat_call(fn, *args, **kwargs):
    """兼容旧的两参数工厂/测试替身，同时保留新的 config 快照参数。"""
    try:
        return fn(*args, **kwargs)
    except TypeError as exc:
        if not any(x in str(exc) for x in ("config", "keyword", "positional")):
            raise
        kwargs.pop("config", None)
        return fn(*args, **kwargs)


def _compat_use_builtin(config: dict[str, str] | None = None) -> bool:
    try:
        return _use_builtin(config)
    except TypeError:
        return _use_builtin()


def mixed_executor_factory(session, gate=None, config: dict[str, str] | None = None):
    """返回 ``(course, task) -> bool``。

    优先级：
      1. ``study.speed_mode=1`` 且是视频 → **HTTP 秒刷**（独立开关）
      2. ``browser.use_builtin=1`` 且是文档 → 内置 Chromium
      3. 其余 → 随包无窗口 Chromium 真实播放/滚动

    ``study.page_speed_mode`` 只控制页面播放是否启用倍速；
    ``study.speed_fallback_page`` 单独控制 HTTP 秒刷失败后是否回退页面。

    注意：传入 ``config`` 时使用任务提交时的配置快照；不传时才读取全局配置，
    兼容独立工具和旧调用方。
    """
    from .cdp_runner import cdp_executor_factory

    task_config = dict(config) if config is not None else None
    cdp_executor = _compat_call(
        cdp_executor_factory, session, gate=gate, config=task_config)
    qt_executor = None

    def _executor(course: dict, task: dict) -> bool:
        nonlocal qt_executor
        # use_builtin 随任务配置快照执行，避免排队中的任务被下一批配置篡改。
        use_builtin = _compat_use_builtin(task_config)
        if use_builtin and qt_executor is None:
            from .page_runner import PageRunnerService

            qt_executor = PageRunnerService.instance().make_executor(session, gate=gate)
        ttype = str(task.get("task_type") or "")
        acc = getattr(session, "account_id", None)
        # 风控冷却按账号隔离；account_id 缺失时退回 uid，绝不能共享 None 键
        risk_key = acc if acc is not None else f"uid:{getattr(session, 'uid', '')}"
        speed_mode = _speed_mode(task_config)
        fallback_page = _speed_fallback_page(task_config)
        gateway_403 = ""
        task.pop("_speed_skip_reason", None)
        task.pop("_speed_gateway_error", None)
        # 已经刷过的不再重复刷（避免白跑、避免多余请求撞风控）
        if str(task.get("status") or "") == "done":
            emit_log("DEBUG", MODULE, f"任务已完成，跳过：{str(task.get('title'))[:24]}", acc)
            return True
        # 账号还在风控冷却期：直接跳过，等自动解除
        left = _blocked_for(risk_key)
        if left > 0:
            return False

        # 视频有两条路，由配置 ``study.speed_mode`` 决定（默认 0 = 不开秒刷）：
        #
        #   0 → 页面播放：CDP 打开章节 → 点播放器 → 按 study.video_speed 播。
        #       走播放器自己的上报链路，行为最接近真人。
        #
        #   1 → HTTP 秒刷：一条 playingTime=duration + isdrag=4 直接标记完成。
        #       实测对全新视频同样有效（playTime 0ms → 100%，isPassed false → true）。
        #
        # ⚠️ 开启秒刷后**不再先试页面播放**。以前是「页面播放优先、秒刷兜底」，
        # 结果每个视频都要先烧 40 秒开浏览器，而 16x/8x 会被播放器重置成 1x、
        # 播几秒就卡住，失败后还在服务端留下 playTime=8000ms 的脏记录，
        # 再让秒刷去覆盖。既然用户明确勾了秒刷，就直接秒刷。
        if ttype in ("video", "audio") and speed_mode:
            emit_log("DEBUG", MODULE, f"任务 {'音频' if ttype in ('video', 'audio') and str(task.get('extra', {}).get('module') or '') == 'insertaudio' else ttype} → 秒刷（用户已开启，跳过页面播放）", acc)
            from ..engines.media_report import (
                VIDEO_GAP,
                MediaReporter,
                NotPassed,
                RiskBlocked,
            )

            reporter = _compat_call(MediaReporter, session, config=task_config)
            force_refresh = False
            while True:
                try:
                    ok = reporter.report_task(
                        course, task, force_refresh=force_refresh)
                    # 每个视频之后停顿 1~5 秒再进下一个（刷课流程走的是单个
                    # report_task，不经过 report_course，所以间隔在这里补上）
                    gap = random.uniform(*VIDEO_GAP)
                    emit_log("DEBUG", MODULE, f"下一个任务前停顿 {gap:.1f}s", acc)
                    # gate.sleep 可被暂停/停止中断；没有 gate 时退回 time.sleep
                    gate.sleep(gap) if gate is not None else time.sleep(gap)
                    return ok
                except NotPassed as exc:
                    # 普通 403 通常只是这条视频的签名/媒体权限被网关拒绝，不能
                    # 当成账号风控。先用 cards 里的最新签名重试一次；仍失败时
                    # 按用户开关进入页面连续播放，受限视频会自动保持 1×。
                    if exc.status == 403 and not force_refresh:
                        force_refresh = True
                        emit_log(
                            "WARN", MODULE,
                            "媒体接口 HTTP 403，刷新视频签名后重试 1 次；"
                            "不锁定整个账号",
                            acc,
                        )
                        continue
                    if exc.status in (401, 404):
                        task["_speed_gateway_error"] = (
                            f"媒体接口 HTTP {exc.status}，已停止当前任务；"
                            "这不是已验证的账号风控")
                        emit_log("WARN", MODULE,
                                 f"媒体接口拒绝（HTTP {exc.status}），"
                                 "不再重试当前视频；未锁定整个账号", acc)
                        return False
                    if exc.status == 403:
                        gateway_403 = (
                            f"媒体接口 HTTP {exc.status}，刷新签名后仍被拒绝；"
                            "这不是已验证的账号风控")
                        emit_log("WARN", MODULE,
                                 f"{gateway_403}，未锁定整个账号", acc)
                        if not fallback_page:
                            task["_speed_gateway_error"] = gateway_403
                            return False
                    if fallback_page:
                        emit_log("WARN", MODULE,
                                 f"HTTP 未获服务端通过，按独立开关回退页面：{exc}",
                                 acc)
                        # HTTP 未通过后不做任何拖尾尝试，直接进入连续播放。
                    else:
                        emit_log("WARN", MODULE,
                                 f"HTTP 未获服务端通过，页面回退未启用：{exc}",
                                 acc)
                        task["_speed_skip_reason"] = str(exc)
                        return False
                    break
                except RiskBlocked as exc:
                    _mark_blocked(risk_key)
                    emit_log("ERROR", MODULE,
                             f"触发风控（{exc}）→ 自动冷却 {RISK_COOLDOWN // 60} 分钟"
                             "；请在本程序内重新校验/登录账号完成验证，到点后会自动继续",
                             acc)
                    return False
                except Exception as exc:
                    if fallback_page:
                        emit_log("WARN", MODULE,
                                 f"秒刷异常，按独立开关回退页面：{exc}", acc)
                    else:
                        emit_log("WARN", MODULE,
                                 f"秒刷异常，页面回退未启用：{exc}", acc)
                        return False
                    break

        if ttype in ("video", "audio"):
            emit_log("DEBUG", MODULE, f"任务 {'audio(音频)' if ttype == 'audio' else ttype} → 页面播放（倍速见下方日志）", acc)
            if gateway_403:
                task["_speed_gateway_error"] = gateway_403
            try:
                if cdp_executor(course, task):
                    task.pop("_speed_gateway_error", None)
                    return True
                emit_log("WARN", MODULE, "页面播放失败", acc)
            except Exception as exc:
                emit_log("WARN", MODULE, f"页面播放异常：{str(exc)[:70]}", acc)
            return False
        if use_builtin and ttype in BUILTIN_TYPES:
            emit_log("DEBUG", MODULE, f"任务 {ttype} → 内置浏览器", acc)
            try:
                return qt_executor(course, task)
            except Exception as exc:
                emit_log("WARN", MODULE, f"QtWebEngine 失败，改用随包无窗口 Chromium：{exc}", acc)
        return cdp_executor(course, task)

    return _executor


def _speed_mode(config: dict[str, str] | None = None) -> bool:
    return _setting(config, "study.speed_mode", "0") == "1"


def _page_speed_mode(config: dict[str, str] | None = None) -> bool:
    return _setting(config, "study.page_speed_mode", "1") == "1"


def _speed_fallback_page(config: dict[str, str] | None = None) -> bool:
    return _setting(config, "study.speed_fallback_page", "0") == "1"


