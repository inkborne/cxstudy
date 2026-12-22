# -*- coding: utf-8 -*-
"""定时刷课：默认关闭 07:00–23:30 可调；纯逻辑窗口判定、自动启停状态机、课程收集、配置页控件与落库。"""

from __future__ import annotations

import os
from datetime import datetime

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.core import db  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo  # noqa: E402
from app.scheduler import schedule as S  # noqa: E402


def _fresh(tmp_path, name="schedule.db"):
    db.close_current()
    db.init_db(tmp_path / name)


def test_schedule_defaults_and_window_math():
    from app.constants import DEFAULT_CONFIG

    assert DEFAULT_CONFIG["schedule.enabled"] == "0"
    assert DEFAULT_CONFIG["schedule.start"] == "07:00"
    assert DEFAULT_CONFIG["schedule.end"] == "23:30"
    cfg = S.read_schedule_config({})
    assert cfg["enabled"] is False and cfg["start"] == "07:00" and cfg["end"] == "23:30" and cfg["valid"] is True
    assert S.parse_hhmm("7:5") == (7, 5) and S.parse_hhmm("24:00") is None and S.parse_hhmm("abc") is None
    assert S.format_hhmm((7, 5)) == "07:05"
    # 默认窗口 07:00–23:30：含开始、不含结束
    start, end = 7 * 60, 23 * 60 + 30
    assert S.in_schedule_window(7 * 60, start, end) is True
    assert S.in_schedule_window(7 * 60 - 1, start, end) is False
    assert S.in_schedule_window(23 * 60 + 29, start, end) is True
    assert S.in_schedule_window(23 * 60 + 30, start, end) is False
    assert S.in_schedule_window(12 * 60, start, end) is True
    # 跨夜 23:00 → 07:00
    ns, ne = 23 * 60, 7 * 60
    assert S.in_schedule_window(23 * 60, ns, ne) is True
    assert S.in_schedule_window(23 * 60 + 59, ns, ne) is True
    assert S.in_schedule_window(0, ns, ne) is True
    assert S.in_schedule_window(6 * 60 + 59, ns, ne) is True
    assert S.in_schedule_window(7 * 60, ns, ne) is False
    assert S.in_schedule_window(12 * 60, ns, ne) is False
    # 开始 == 结束 → 无效，不触发
    assert S.in_schedule_window(12 * 60, 600, 600) is False
    assert S.read_schedule_config({"schedule.enabled": "1", "schedule.start": "09:00", "schedule.end": "09:00"})["valid"] is False
    # 非法值回退默认
    bad = S.read_schedule_config({"schedule.enabled": "1", "schedule.start": "25:99", "schedule.end": "oops"})
    assert bad["start"] == "07:00" and bad["end"] == "23:30" and bad["enabled"] is True
    # 窗口归属 key：跨夜凌晨仍属于前一天开始的窗口
    assert S.window_key(datetime(2026, 12, 21, 23, 10), ns, ne) == "2026-12-21"
    assert S.window_key(datetime(2026, 12, 22, 0, 30), ns, ne) == "2026-12-21"
    assert S.window_key(datetime(2026, 12, 22, 23, 0), ns, ne) == "2026-12-22"
    assert S.window_key(datetime(2026, 12, 21, 7, 0), start, end) == "2026-12-21"


class _Harness:
    def __init__(self):
        self.cfg = {"schedule.enabled": "0", "schedule.start": "07:00", "schedule.end": "23:30"}
        self.active = 0
        self.enqueued = 0
        self.stopped = 0
        self.enqueue_result = 3
        self.events: list[tuple[str, str]] = []
        self.runner = S.ScheduleRunner(
            cfg_get=lambda: dict(self.cfg),
            enqueue_all=self._enqueue,
            stop_all=self._stop,
            active_count=lambda: self.active,
            on_event=lambda level, msg: self.events.append((level, msg)),
        )

    def _enqueue(self):
        self.enqueued += 1
        if self.enqueue_result > 0:
            self.active += self.enqueue_result
        return self.enqueue_result

    def _stop(self):
        self.stopped += 1
        self.active = 0


def test_runner_default_disabled_and_daily_window_start_stop():
    h = _Harness()
    # 默认关闭：任何时刻都不触发
    assert h.runner.tick(datetime(2026, 12, 21, 12, 0)) == "disabled"
    assert h.enqueued == 0 and h.stopped == 0
    h.cfg["schedule.enabled"] = "1"
    # 07:00 前：窗口外，不启动
    assert h.runner.tick(datetime(2026, 12, 21, 6, 59)) == "outside" and h.enqueued == 0
    # 07:00:05 到点：自动启动一次
    assert h.runner.tick(datetime(2026, 12, 21, 7, 0, 5)) == "started"
    assert h.enqueued == 1 and h.active == 3
    assert any("自动启动 3 个课程任务" in m and "07:00" in m for _, m in h.events)
    # 同窗口内不重复启动
    assert h.runner.tick(datetime(2026, 12, 21, 9, 0)) == "active" and h.enqueued == 1
    # 到 23:30（不含）自动停止本轮定时启动的任务
    assert h.runner.tick(datetime(2026, 12, 21, 23, 30)) == "stopped"
    assert h.stopped == 1 and h.active == 0 and h.enqueued == 1
    assert any("已到结束时间（23:30）" in m for _, m in h.events)
    # 窗口外继续 tick 不再停止/启动
    assert h.runner.tick(datetime(2026, 12, 21, 23, 45)) == "outside" and h.stopped == 1
    # 次日 07:00 新窗口再次自动启动
    assert h.runner.tick(datetime(2026, 12, 22, 7, 0)) == "started" and h.enqueued == 2
    assert h.active == 3


def test_runner_manual_stop_not_restarted_and_time_change_takes_effect():
    h = _Harness()
    h.cfg["schedule.enabled"] = "1"
    assert h.runner.tick(datetime(2026, 12, 21, 7, 0)) == "started"
    # 用户在窗口内手动停止/任务全部完成 → 同一窗口不再自动重启
    h.active = 0
    assert h.runner.tick(datetime(2026, 12, 21, 7, 5)) == "waiting" and h.enqueued == 1
    assert h.runner.tick(datetime(2026, 12, 21, 10, 0)) == "waiting" and h.enqueued == 1
    assert h.stopped == 0
    # 改成跨夜窗口 23:00 → 07:00：旧窗口状态重置，当前 10:00 在窗口外
    h.cfg["schedule.start"], h.cfg["schedule.end"] = "23:00", "07:00"
    assert h.runner.tick(datetime(2026, 12, 21, 10, 0)) == "outside" and h.enqueued == 1
    # 改成跨夜窗口后首个进入窗口的时刻是次日 06:59（仍属 12-21 23:00 开始的窗口）→ 首次进入自动启动一次
    h.active = 1  # 假设还有手动任务在跑
    assert h.runner.tick(datetime(2026, 12, 22, 6, 59)) == "started" and h.enqueued == 2 and h.stopped == 0
    # 07:00 到结束时间 → 自动停止本轮定时启动的任务
    assert h.runner.tick(datetime(2026, 12, 22, 7, 0)) == "stopped" and h.stopped == 1
    # 当晚 23:00 进入新窗口 → 启动；跨夜凌晨仍属同一窗口不重复启动
    assert h.runner.tick(datetime(2026, 12, 22, 23, 0)) == "started" and h.enqueued == 3
    assert h.runner.tick(datetime(2026, 12, 23, 0, 30)) == "active" and h.enqueued == 3
    assert h.runner.tick(datetime(2026, 12, 23, 7, 0)) == "stopped" and h.stopped == 2
    # 设置无效（开始==结束）→ 不触发
    h.cfg["schedule.start"] = h.cfg["schedule.end"] = "09:00"
    assert h.runner.tick(datetime(2026, 12, 23, 9, 0)) == "invalid" and h.enqueued == 3
    # 关闭开关：回到 disabled
    h.cfg["schedule.enabled"] = "0"
    assert h.runner.tick(datetime(2026, 12, 23, 9, 0)) == "disabled"


def test_runner_empty_courses_does_not_loop_or_burn_start():
    h = _Harness()
    h.cfg["schedule.enabled"] = "1"
    h.enqueue_result = 0
    assert h.runner.tick(datetime(2026, 12, 21, 7, 0)) == "empty"
    assert h.runner.tick(datetime(2026, 12, 21, 7, 1)) == "waiting" and h.enqueued == 1
    assert any("没有需要执行的已启用课程" in m for _, m in h.events)


def test_collect_scheduled_units_selection(tmp_path):
    _fresh(tmp_path, "collect.db")
    from app.constants import AccountState

    a_ok = AccountRepo.upsert(uid="ok1", phone="1", extra={"name": "在线甲"})
    AccountRepo.upsert(uid="ok2", phone="2", extra={"name": "在线乙"})
    a_off = AccountRepo.upsert(uid="off", phone="3", extra={"name": "离线丙"}, state=AccountState.NEED_LOGIN.value)
    AccountRepo.set_remark(a_ok, "在线甲")
    c_ok1 = CourseRepo.upsert(a_ok, "c1", "cl1", "进行中课程")
    CourseRepo.set_counts(c_ok1, 20, 5, "running")
    c_ok2 = CourseRepo.upsert(a_ok, "c2", "cl2", "未开始但有任务点")
    CourseRepo.set_counts(c_ok2, 10, 0, "running")
    c_disabled = CourseRepo.upsert(a_ok, "c3", "cl3", "被取消勾选的课")
    CourseRepo.set_counts(c_disabled, 10, 2, "running")
    CourseRepo.set_enabled(c_disabled, False)
    c_done = CourseRepo.upsert(a_ok, "c4", "cl4", "已完成课")
    CourseRepo.set_counts(c_done, 10, 10, "finished")
    c_empty = CourseRepo.upsert(a_ok, "c5", "cl5", "无任务点课")
    CourseRepo.set_counts(c_empty, 0, 0, "empty")
    c_unsynced = CourseRepo.upsert(a_ok, "c6", "cl6", "未同步课")
    c_offline = CourseRepo.upsert(a_off, "c7", "cl7", "离线账号的课")
    CourseRepo.set_counts(c_offline, 10, 1, "running")
    acc2 = [x for x in AccountRepo.list_all() if x["uid"] == "ok2"][0]
    c_second = CourseRepo.upsert(int(acc2["id"]), "c8", "cl8", "第二账号的课")
    CourseRepo.set_counts(c_second, 30, 7, "running")

    units = S.collect_scheduled_units()
    refs = {u["course_ref"] for u in units}
    assert refs == {c_ok1, c_ok2, c_second}
    assert c_disabled not in refs and c_done not in refs and c_empty not in refs and c_unsynced not in refs and c_offline not in refs
    by_ref = {u["course_ref"]: u for u in units}
    assert by_ref[c_ok1]["account_id"] == a_ok and by_ref[c_ok1]["account_label"] == "在线甲" and by_ref[c_ok1]["course_name"] == "进行中课程"
    assert by_ref[c_second]["account_id"] == int(acc2["id"])
    db.close_current()


def test_settings_page_schedule_controls_default_and_persistence(tmp_path):
    _fresh(tmp_path, "schedule_ui.db")
    from PySide6.QtCore import QTime
    from PySide6.QtWidgets import QApplication, QCheckBox, QTimeEdit  # noqa: PLC0415
    from unittest import mock

    app = QApplication.instance() or QApplication([])
    from app.ui.pages.settings_page import SettingsPage  # noqa: PLC0415

    page = SettingsPage()
    try:
        w = page._widgets
        assert isinstance(w["schedule.enabled"], QCheckBox) and w["schedule.enabled"].isChecked() is False
        assert isinstance(w["schedule.start"], QTimeEdit) and w["schedule.start"].time().toString("HH:mm") == "07:00"
        assert isinstance(w["schedule.end"], QTimeEdit) and w["schedule.end"].time().toString("HH:mm") == "23:30"
        assert "已关闭（默认）" in page.schedule_state_label.text()
        # 打开开关：立即可见状态（开关类即时落库）
        w["schedule.enabled"].setChecked(True)
        assert "已开启 · 每天 07:00 → 23:30" in page.schedule_state_label.text()
        # 调整时间：保存后落库
        w["schedule.start"].setTime(QTime(8, 30))
        w["schedule.end"].setTime(QTime(22, 0))
        assert "每天 08:30 → 22:00" in page.schedule_state_label.text()
        page.save()
        from app.core.repo import ConfigRepo

        assert ConfigRepo.get("schedule.enabled") == "1"
        assert ConfigRepo.get("schedule.start") == "08:30"
        assert ConfigRepo.get("schedule.end") == "22:00"
        # 跨夜窗口在状态里提示
        w["schedule.start"].setTime(QTime(23, 0))
        w["schedule.end"].setTime(QTime(7, 0))
        assert "跨夜" in page.schedule_state_label.text()
        page.save()
        assert ConfigRepo.get("schedule.start") == "23:00" and ConfigRepo.get("schedule.end") == "07:00"
        # 开始 == 结束：拒绝保存并提示，不覆盖已保存值
        w["schedule.start"].setTime(QTime(9, 0))
        w["schedule.end"].setTime(QTime(9, 0))
        assert "时间无效" in page.schedule_state_label.text()
        with mock.patch("app.ui.pages.settings_page.QMessageBox.warning") as warn:
            page.save()
            assert warn.called and "不能相同" in str(warn.call_args)
        assert ConfigRepo.get("schedule.start") == "23:00" and ConfigRepo.get("schedule.end") == "07:00"
        # 重新读取：恢复已保存设置
        page.load()
        assert w["schedule.enabled"].isChecked() is True
        assert w["schedule.start"].time().toString("HH:mm") == "23:00"
        assert w["schedule.end"].time().toString("HH:mm") == "07:00"
        # 默认关闭写回（模拟新用户）
        db.execute("UPDATE config SET value='0' WHERE key='schedule.enabled'")
        page.load()
        assert w["schedule.enabled"].isChecked() is False
        assert "已关闭（默认）" in page.schedule_state_label.text()
    finally:
        page.close()
        db.close_current()
