# -*- coding: utf-8 -*-
"""调度器并发约束：同账号串行、不同账号可并发。"""

from app.scheduler.scheduler import Scheduler
from app.scheduler.task import TaskUnit, UnitState


def test_same_account_is_serialized_but_other_account_can_run():
    queue = [
        TaskUnit(account_id=1, course_ref=1),
        TaskUnit(account_id=1, course_ref=2),
        TaskUnit(account_id=2, course_ref=3),
    ]
    assert Scheduler._next_eligible_index(queue, {}) == 0
    assert Scheduler._next_eligible_index(queue, {1: 1}) == 2
    assert Scheduler._next_eligible_index(queue[::2], {1: 1, 2: 1}) is None


def test_effective_limit_expands_to_distinct_accounts():
    sched = Scheduler(max_concurrency=1, config={})
    try:
        sched._queue.extend([
            TaskUnit(account_id=1, course_ref=1),
            TaskUnit(account_id=1, course_ref=2),
            TaskUnit(account_id=2, course_ref=3),
            TaskUnit(account_id=3, course_ref=4),
        ])
        assert sched._effective_limit_locked() == 3
    finally:
        try:
            sched.shutdown()
        except Exception:
            pass


def test_task_unit_forecasts_total_remaining_and_finish():
    unit = TaskUnit(account_id=1, course_ref=1)
    unit.started_at = 1000.0
    unit.state = UnitState.RUNNING
    unit.stat = {"total": 40, "done": 2, "skipped": 0, "failed": 0}

    total, remaining, finish = unit.forecast(now=2186.7)
    assert round(total, 1) == 23734.0
    assert round(remaining, 1) == 22547.3
    assert round(finish, 1) == 24734.0


def test_task_unit_forecast_waits_for_first_completed_sample():
    unit = TaskUnit(account_id=1, course_ref=1)
    unit.started_at = 1000.0
    unit.state = UnitState.RUNNING
    unit.stat = {"total": 40, "done": 0, "skipped": 0, "failed": 0}
    assert unit.forecast(now=1100.0) == (None, None, None)


def test_paused_time_is_excluded_from_elapsed():
    unit = TaskUnit(account_id=1, course_ref=1)
    unit.started_at = 100.0
    unit.state = UnitState.RUNNING
    assert unit.elapsed_seconds(now=110.0) == 10.0

    unit.paused_at = 110.0
    unit.state = UnitState.PAUSED
    assert unit.elapsed_seconds(now=130.0) == 10.0

    unit.paused_total = 20.0
    unit.paused_at = 0.0
    unit.state = UnitState.RUNNING
    assert unit.elapsed_seconds(now=140.0) == 20.0


def test_duration_display_text():
    from app.ui.pages.monitor_page import _duration_text

    assert _duration_text(None) == "估算中"
    assert _duration_text(30) == "不足1分钟"
    assert _duration_text(125) == "2分钟"
    assert _duration_text(3720) == "1小时02分"
