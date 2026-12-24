# -*- coding: utf-8 -*-
"""定时刷课：默认关闭；每天在设定的时间窗口内自动启动所有账号的已启用课程，到结束时间自动停止。

配置键（ConfigRepo）：
- ``schedule.enabled``：``"1"`` 开启 / ``"0"`` 关闭（默认 ``"0"``）
- ``schedule.start``：开始时间 ``HH:MM``，默认 ``07:00``
- ``schedule.end``：结束时间 ``HH:MM``，默认 ``23:30``

时间窗口规则：
- 开始时间早于结束时间：同一天内 ``[开始, 结束)``；
- 开始时间晚于结束时间：跨夜 ``[开始, 24:00) ∪ [00:00, 结束)``（如 23:00 → 07:00）；
- 开始 == 结束：视为无效配置，不触发（保存配置时会拦截）。
"""
from __future__ import annotations

from datetime import datetime, timedelta

DEFAULT_START = "07:00"
DEFAULT_END = "23:30"


def parse_hhmm(text: object, default: str = DEFAULT_START) -> tuple[int, int] | None:
    """解析 ``HH:MM`` → (hour, minute)；非法返回 None（调用方决定回退默认值）。"""
    raw = str(text or "").strip().replace("：", ":").replace(" ", "")
    if ":" not in raw:
        return None
    parts = raw.split(":")
    if len(parts) != 2:
        return None
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except (TypeError, ValueError):
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour, minute


def parse_hhmm_or_default(text: object, default: str) -> tuple[int, int]:
    parsed = parse_hhmm(text, default)
    if parsed is not None:
        return parsed
    fallback = parse_hhmm(default, "00:00")
    return fallback if fallback is not None else (0, 0)


def format_hhmm(hm: tuple[int, int]) -> str:
    return f"{int(hm[0]):02d}:{int(hm[1]):02d}"


def minutes_of(hm: tuple[int, int]) -> int:
    return int(hm[0]) * 60 + int(hm[1])


def in_schedule_window(now_minutes: int, start_minutes: int, end_minutes: int) -> bool:
    """判断一天中的第 now_minutes 分钟是否处于窗口内（含开始、不含结束；支持跨夜）。"""
    now_minutes = int(now_minutes) % 1440
    start_minutes = int(start_minutes) % 1440
    end_minutes = int(end_minutes) % 1440
    if start_minutes == end_minutes:
        return False
    if start_minutes < end_minutes:
        return start_minutes <= now_minutes < end_minutes
    # 跨夜：例如 23:00 → 07:00
    return now_minutes >= start_minutes or now_minutes < end_minutes


def window_key(now: datetime, start_minutes: int, end_minutes: int) -> str:
    """当前时刻所属「时间窗口」的唯一标识（窗口开始那天的日期）。

    同一天窗口内 key 不变（避免用户手动停止后被定时器反复自动重启）；
    跨夜窗口在午夜后仍归属前一天开始的窗口；过了结束时间进入下一个日期/新窗口。
    """
    now_minutes = now.hour * 60 + now.minute
    start_minutes = int(start_minutes) % 1440
    end_minutes = int(end_minutes) % 1440
    day = now.date()
    if start_minutes > end_minutes and now_minutes < end_minutes:
        day = day - timedelta(days=1)
    return day.isoformat()


def read_schedule_config(cfg: dict) -> dict:
    """从配置字典解析出规范化定时设置。"""
    enabled = str(cfg.get("schedule.enabled", "0") or "0").strip().lower() in ("1", "true", "yes", "on")
    start_text = str(cfg.get("schedule.start", DEFAULT_START) or DEFAULT_START).strip()
    end_text = str(cfg.get("schedule.end", DEFAULT_END) or DEFAULT_END).strip()
    start_hm = parse_hhmm_or_default(start_text, DEFAULT_START)
    end_hm = parse_hhmm_or_default(end_text, DEFAULT_END)
    return {
        "enabled": enabled,
        "start": format_hhmm(start_hm),
        "end": format_hhmm(end_hm),
        "start_minutes": minutes_of(start_hm),
        "end_minutes": minutes_of(end_hm),
        "valid": minutes_of(start_hm) != minutes_of(end_hm),
    }


def collect_scheduled_units() -> list[dict]:
    """收集定时刷课要自动提交的课程单元：全部在线账号下、已勾选启用、未完成且已同步任务点的课程。"""
    from ..constants import AccountState
    from ..core.repo import AccountRepo, CourseRepo

    units: list[dict] = []
    for acc in AccountRepo.list_all():
        if str(acc.get("state") or "") != AccountState.ONLINE.value:
            continue
        extra = acc.get("extra") or {}
        label = (acc.get("remark") or extra.get("name") or str(acc.get("uid") or ""))
        aid = int(acc["id"])
        for c in CourseRepo.list_for_account(aid, enabled_only=True):
            status = str(c.get("status") or "")
            if status in ("finished", "empty"):
                continue
            total = int(c.get("total_points") or 0)
            done = int(c.get("done_points") or 0)
            if total <= 0 or done >= total:
                continue
            units.append({
                "account_id": aid,
                "course_ref": int(c["id"]),
                "course_name": c.get("name") or "",
                "account_label": label,
            })
    return units


class ScheduleRunner:
    """定时刷课的判定状态机（纯逻辑，可注入配置/执行回调/时间，便于单元测试）。

    - 到开始时间（每个窗口首次）：调用 ``enqueue_all()`` 自动提交所有已启用课程；返回提交数量 >0 视为本窗口自动运行开始；
    - 窗口内：若自动启动的任务全部完成/被用户手动停止（active_count()==0），本窗口不再自动重启；
    - 到结束时间：若本窗口由定时任务启动且仍有活动任务，调用 ``stop_all()`` 自动停止；
    - 关闭开关：只重置定时状态，不主动停止用户手动启动的任务。
    """

    def __init__(self, cfg_get, enqueue_all, stop_all, active_count, on_event=None):
        self._cfg_get = cfg_get
        self._enqueue_all = enqueue_all
        self._stop_all = stop_all
        self._active_count = active_count
        self._on_event = on_event
        self._window_key: str | None = None
        self._auto_active = False
        self._signature: tuple[int, int] | None = None

    def reset(self) -> None:
        self._window_key = None
        self._auto_active = False
        self._signature = None

    def _emit(self, level: str, message: str) -> None:
        if self._on_event is not None:
            try:
                self._on_event(level, message)
            except Exception:  # noqa: BLE001
                pass

    def tick(self, now: datetime | None = None) -> str:
        """执行一次判定；返回动作标识：disabled/invalid/started/active/outside/stopped/idle。"""
        now = now or datetime.now()
        cfg = self._cfg_get() or {}
        sched = read_schedule_config(cfg)
        if not sched["enabled"]:
            self.reset()
            return "disabled"
        if not sched["valid"]:
            return "invalid"
        signature = (sched["start_minutes"], sched["end_minutes"])
        if signature != self._signature:
            # 用户改了时间窗口：重新按新窗口评估
            self._signature = signature
            self._window_key = None
            self._auto_active = False
        now_minutes = now.hour * 60 + now.minute
        inside = in_schedule_window(now_minutes, sched["start_minutes"], sched["end_minutes"])
        key = window_key(now, sched["start_minutes"], sched["end_minutes"])
        if inside:
            if self._auto_active and int(self._active_count() or 0) <= 0:
                # 本轮定时提交的任务已全部结束（或被用户手动停止）：同一窗口内不再自动重启
                self._auto_active = False
            if self._window_key != key:
                # 只有成功提交了任务才占用本窗口：首次调用抛异常或暂无课程时，
                # 后续 tick 仍可重试（用户可能在窗口内刚启用课程）。
                try:
                    count = int(self._enqueue_all() or 0)
                except Exception as exc:  # noqa: BLE001
                    self._emit("ERROR", f"定时刷课自动启动失败：{type(exc).__name__}: {exc}")
                    self._auto_active = False
                    return "error"
                if count > 0:
                    self._window_key = key
                    self._auto_active = True
                    self._emit("INFO", f"定时刷课：已到开始时间（{sched['start']}），自动启动 {count} 个课程任务（窗口至 {sched['end']}）")
                    return "started"
                self._window_key = key
                self._auto_active = False
                self._emit("INFO", f"定时刷课：已到开始时间（{sched['start']}），但当前没有需要执行的已启用课程")
                return "empty"
            return "active" if self._auto_active else "waiting"
        # 不在窗口内
        if self._auto_active:
            try:
                active = int(self._active_count() or 0)
            except Exception:  # noqa: BLE001
                active = 0
            if active > 0:
                try:
                    self._stop_all()
                except Exception as exc:  # noqa: BLE001
                    self._emit("ERROR", f"定时刷课到点自动停止失败：{type(exc).__name__}: {exc}")
                    return "error"
                self._auto_active = False
                self._emit("INFO", f"定时刷课：已到结束时间（{sched['end']}），自动停止定时启动的任务")
                return "stopped"
            self._auto_active = False
        return "outside"
