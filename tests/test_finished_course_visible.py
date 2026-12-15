# -*- coding: utf-8 -*-
"""已完成的课程不能从课程列表里消失。"""

from __future__ import annotations

from app.ui.pages.course_page import _is_hidden_course


def test_finished_course_is_never_hidden():
    """刷完的课必须留在列表里（可复查、可重刷），不能被「隐藏未开始」筛掉。"""
    assert _is_hidden_course({"status": "finished"}, True) is False
    assert _is_hidden_course({"status": "finished"}, False) is False
    assert _is_hidden_course({"status": "running"}, True) is False
    assert _is_hidden_course({"status": "empty"}, True) is False


def test_only_not_started_can_be_hidden():
    assert _is_hidden_course({"status": "not_started"}, True) is True
    assert _is_hidden_course({"status": "not_started"}, False) is False


def test_course_page_uses_the_helper():
    """渲染循环必须走这个判据，避免以后又把 finished 过滤掉。"""
    import inspect

    from app.ui.pages import course_page

    src = inspect.getsource(course_page.CoursePage)
    assert "_is_hidden_course(course, hide_unstarted)" in src
