# -*- coding: utf-8 -*-
"""信号桥销毁后不能把异常抛给业务层；问卷类任务点按终态跳过。"""

from __future__ import annotations

from app.core import bus as bus_mod


def test_bus_falls_back_to_direct_dispatch_when_bridge_dead():
    """Qt 桥被销毁（"Signal source has been deleted"）时要退化为直发。"""
    b = bus_mod.SignalBus()
    got = []
    b.on(bus_mod.EV_LOG, lambda p: got.append(p))
    b._bridge_dead = True          # 模拟 Qt 对象已回收
    b.emit(bus_mod.EV_LOG, {"message": "x"})
    assert got == [{"message": "x"}]


def test_dispatch_swallows_dead_subscriber_errors():
    """已销毁的订阅者抛异常，不能影响其它订阅者。"""
    b = bus_mod.SignalBus()
    good = []

    def bad(_payload):
        raise RuntimeError("Internal C++ object already deleted")

    b.on(bus_mod.EV_LOG, bad)
    b.on(bus_mod.EV_LOG, lambda p: good.append(p))
    b.emit_direct(bus_mod.EV_LOG, {"n": 1})
    assert good == [{"n": 1}]


def test_survey_task_is_terminal_skip():
    """调查问卷这类任务点必须按终态跳过，不能每轮失败重试。"""
    from app.engines.study import FINAL_SKIP_HINT

    assert any("问卷" in k for k in FINAL_SKIP_HINT)
