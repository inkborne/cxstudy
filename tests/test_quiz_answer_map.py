# -*- coding: utf-8 -*-
"""测验答案映射 + 查课页全量课程。"""

from __future__ import annotations

from app.core import db
from app.core.repo import AccountRepo, CourseRepo
from app.engines.quiz import map_choice_answer


def test_map_choice_answer_handles_all_forms():
    q = {"options": {"A": "甲甲", "B": "乙乙", "C": "丙丙", "D": "丁丁"}}
    assert map_choice_answer(q, "A") == "A"
    assert map_choice_answer(q, "a") == "A"
    assert map_choice_answer(q, "AC", multi=True) == "AC"
    assert map_choice_answer(q, "A,C", multi=True) == "AC"
    assert map_choice_answer(q, "A. 甲甲") == "A"
    assert map_choice_answer(q, "(A)") == "A"
    assert map_choice_answer(q, "答案是B") == "B"
    assert map_choice_answer(q, "选项C") == "C"
    assert map_choice_answer(q, "正确答案为D") == "D"
    assert map_choice_answer(q, "答案：C") == "C"
    # 正文匹配
    assert map_choice_answer(q, "甲甲") == "A"
    assert map_choice_answer(q, "乙乙") == "B"
    # 多选正文
    assert map_choice_answer(q, "甲甲、丙丙", multi=True) == "AC"


def test_map_choice_answer_accepts_letter_when_options_empty():
    # 选项解析失败（choices 为空）时，题库直接给的字母仍要认，不能整卷拒交
    empty = {"options": {}}
    for letter in "ABCD":
        assert map_choice_answer(empty, letter) == letter


def test_daxue_cookie_is_encrypted_and_decryptable():
    """配置里的大学搜题酱 cookie 是加密的（v1:），必须能解密回账号列表。

    历史 bug：answer.py 直接 json.loads(加密串) 必然失败 → cookies=[] →
    大学搜题酱退回匿名请求，几道题就 errNo=4002。
    """
    import json

    from app.core.crypto import box

    accounts = [{"DXUSS": "cookie-a"}, {"DXUSS": "cookie-b"}, {"DXUSS": "cookie-c"}]
    enc = box().encrypt(json.dumps(accounts))
    assert enc.startswith("v1:")
    # 直接 json.loads 一定失败——这正是旧 bug
    try:
        json.loads(enc)
        raise AssertionError("加密串不应能直接当成 JSON 解析")
    except ValueError:
        pass
    # 解密后才是可用的账号列表
    assert json.loads(box().decrypt(enc)) == accounts


def test_query_shows_all_courses_not_just_running(tmp_path):
    """查课页要显示该账号全部课程（与运行监控一致），不再过滤掉未开始的。"""
    db.close_current()
    db.init_db(tmp_path / "all_courses.db")
    aid = AccountRepo.upsert(uid="u_all", phone="u_all",
                             extra={"name": "全量课", "uname": "2099001"})
    CourseRepo.upsert(aid, "c1", "cl1", "空课")
    mid = CourseRepo.upsert(aid, "c2", "cl2", "进行中")
    CourseRepo.set_counts(mid, 10, 5, "running")
    did = CourseRepo.upsert(aid, "c3", "cl3", "已完成")
    CourseRepo.set_counts(did, 10, 10, "finished")
    sid = CourseRepo.upsert(aid, "c4", "cl4", "未开始")
    CourseRepo.set_counts(sid, 10, 0, "running")   # 有任务点、0 进度 → 真正的「未开始」

    from app.server.http_server import _filtered_courses  # noqa: PLC0415

    rows = _filtered_courses(aid)
    names = {r["name"] for r in rows}
    assert names == {"空课", "进行中", "已完成", "未开始"}   # 全都在
    status = {r["name"]: r["status"] for r in rows}
    assert status["已完成"] == "finished"
    assert status["进行中"] == "running"
    assert status["未开始"] == "not_started"
    assert status["空课"] == "unsynced"        # 0/0 且本地无任务 → 未同步，不再冒充 0% 的「未开始」
    db.close_current()
