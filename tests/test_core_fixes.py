# -*- coding: utf-8 -*-
"""审计修复回归测试：PauseGate、熔断口径、题干剥离、防盲填、数据层契约等。

这些用例各自对应一条已修复的缺陷，改回去就会红。
"""

from __future__ import annotations

import threading
import time

import pytest

from app.core import db
from app.core.repo import AccountRepo, BankRepo, LogRepo
from app.core.textutil import infer_qtype, normalize, similarity, strip_option_prefix
from app.scheduler.task import TaskUnit, UnitState


@pytest.fixture()
def tmpdb(tmp_path):
    path = tmp_path / "fixes.db"
    db.close_current()
    db.init_db(path)
    yield path
    db.close_current()


def test_account_remove_invalidates_cached_browser(tmpdb, monkeypatch):
    from app.engines import account as account_mod

    db.init_db(tmpdb)
    account_id = AccountRepo.upsert("u-delete-cleanup", cookies={})
    manager = account_mod.AccountManager()
    session = manager.get(account_id)
    assert session is not None
    invalidated = []
    monkeypatch.setattr(
        account_mod, "_invalidate_browser",
        lambda uid: invalidated.append(uid),
    )
    monkeypatch.setattr(account_mod.paths, "PROFILE_DIR", tmpdb.parent / "profiles")

    manager.remove(account_id)

    assert invalidated == ["u-delete-cleanup"]
    assert AccountRepo.get(account_id) is None


def test_orphan_profile_cleanup_keeps_active_accounts(tmp_path, monkeypatch):
    from app import paths

    active = tmp_path / "100000001"
    orphan = tmp_path / "100000002"
    active.mkdir()
    orphan.mkdir()
    (orphan / "Cookies").write_text("remove", encoding="utf-8")
    monkeypatch.setattr(paths, "PROFILE_DIR", tmp_path)

    removed = paths.cleanup_orphan_profiles({"100000001"})

    assert removed == 1
    assert active.exists()
    assert not orphan.exists()


# ---------------------------------------------------------------- PauseGate
def test_pause_gate_sleep_excludes_pause_time():
    """暂停期间不应消耗睡眠时长（旧实现是恒等式 no-op，恢复后立即到期）。"""
    from app.engines.study import PauseGate

    gate = PauseGate()
    gate.pause()
    out = {}

    def run():
        t0 = time.time()
        out["ok"] = gate.sleep(0.3)
        out["dt"] = time.time() - t0

    th = threading.Thread(target=run, daemon=True)
    t0 = time.time()
    th.start()
    time.sleep(0.3)          # 暂停期间挂 0.3 秒
    gate.resume()
    th.join(3)
    elapsed = time.time() - t0
    assert out.get("ok") is True
    assert not th.is_alive()
    # 0.3s 暂停 + 0.3s 睡眠都要算进去；旧实现在 ~0.35s 就返回
    assert elapsed >= 0.5


def test_pause_gate_wait_zero_is_bounded():
    """wait(0) 是有限等待：暂停态不能把调用方卡死。"""
    from app.engines.study import PauseGate

    gate = PauseGate()
    gate.pause()
    out = {}

    def run():
        t0 = time.time()
        out["ret"] = gate.wait(0)
        out["dt"] = time.time() - t0

    th = threading.Thread(target=run, daemon=True)
    th.start()
    th.join(1.5)
    gate.resume()
    assert not th.is_alive(), "wait(0) 在暂停态被无限阻塞"
    assert out["ret"] is True


# ---------------------------------------------------------------- 熔断口径
def test_fuse_default_is_15():
    from app.constants import DEFAULT_CONFIG

    assert DEFAULT_CONFIG["study.fuse_failures"] == "15"


def test_fuse_counts_only_media_and_doc_failures():
    from app.engines.study import StudyEngine

    calls: list[str] = []

    class _S:
        def note_failure(self, msg=""):
            calls.append(msg)

    eng = StudyEngine.__new__(StudyEngine)   # 只测 _count_failure，跳过 __init__
    eng.session = _S()
    eng._count_failure({"task_type": "quiz"}, "q")
    eng._count_failure({"task_type": "homework"}, "h")
    eng._count_failure({"task_type": "video"}, "v")
    eng._count_failure({"task_type": "document"}, "d")
    assert calls == ["v", "d"]


# ---------------------------------------------------------------- quiz 解析/提交
def test_parse_questions_keeps_leading_digits_without_separator():
    """「2的倒数是多少」不能被当成题号削掉；「1. xxx」才剥。"""
    from app.engines.quiz import QuizSolver

    def parse(stem: str) -> str:
        html = ('<div class="singleQuesId" id="question1001">'
                f'<div class="font-cxsecret fontLabel">{stem}</div></div>')
        qs = QuizSolver._parse_questions(object(), html, {})
        return qs[0]["stem"] if qs else ""

    assert parse("2的倒数是多少") == "2的倒数是多少"
    assert parse("2023年GDP增长") == "2023年GDP增长"
    assert parse("1. 速度是矢量") == "速度是矢量"
    assert parse("3、质点的定义") == "质点的定义"


def _solver_with_client(client):
    from app.engines.quiz import QuizSolver

    solver = QuizSolver.__new__(QuizSolver)
    solver.account_id = 1
    solver.uid = "u1"

    class _Sess:
        pass

    solver.session = _Sess()
    solver.session.client = client
    return solver


_PAGE = ('<input name="enc_work" value="tok">'
         '<input name="totalQuestionNum" value="1">'
         '<input name="workAnswerId" value="9">')
_COURSE = {"course_id": "c1", "clazz_id": "k1"}
_ENTRY = {"workId": "5"}


def test_submit_refuses_unmapped_single_choice():
    """单选答案映射不到选项时拒绝提交，不再盲填 A。"""
    class _Client:
        def post(self, *a, **k):
            raise AssertionError("映射失败时不应发起提交")

    solver = _solver_with_client(_Client())
    questions = [{"qid": "1", "type": 0, "stem": "x",
                  "options": {"A": "甲", "B": "乙"}}]
    out = solver._submit(_COURSE, {"extra": {}}, _ENTRY, _PAGE,
                         questions, {"1": "丙"})
    assert out["ok"] is False
    assert "无法映射" in out["detail"]


def test_submit_normalizes_judge_answers():
    """判断题答案「√/是/y」归一成 true/false 后提交。"""
    seen: dict = {}

    class _Resp:
        status = 200
        text = '{"success":true}'

    class _Client:
        def post(self, url, params=None, data=None, headers=None):
            seen["data"] = data
            return _Resp()

    solver = _solver_with_client(_Client())
    questions = [{"qid": "2", "type": 3, "stem": "x", "options": {}}]
    out = solver._submit(_COURSE, {"extra": {}}, _ENTRY, _PAGE,
                         questions, {"2": "√"})
    assert out["ok"] is True
    assert ("answer2", "true") in seen["data"]

    out = solver._submit(_COURSE, {"extra": {}}, _ENTRY, _PAGE,
                         questions, {"2": "是"})
    assert ("answer2", "true") in seen["data"]
    out = solver._submit(_COURSE, {"extra": {}}, _ENTRY, _PAGE,
                         questions, {"2": "否"})
    assert ("answer2", "false") in seen["data"]


def test_submit_success_requires_structured_field():
    """{"success":false} 不能被子串匹配判成成功。"""
    class _Resp:
        status = 200
        text = '{"success":false}'

    class _Client:
        def post(self, *a, **k):
            return _Resp()

    solver = _solver_with_client(_Client())
    questions = [{"qid": "3", "type": 3, "stem": "x", "options": {}}]
    out = solver._submit(_COURSE, {"extra": {}}, _ENTRY, _PAGE,
                         questions, {"3": "true"})
    assert out["ok"] is False


# ---------------------------------------------------------------- textutil
def test_similarity_short_substring_not_strong_hit():
    # 「创新」被长题干包含时不能越过题库阈值 0.86
    assert similarity("创新", "创新是高科技发展的核心") < 0.86
    # 有意义的长子串仍是强命中（原有语义保留）
    assert similarity("牛顿第一定律", "牛顿第一定律的内容是什么") > 0.85


def test_option_prefix_requires_separator():
    assert strip_option_prefix("SOS信号") == "SOS信号"
    assert strip_option_prefix("H2O") == "H2O"
    assert strip_option_prefix("T") == "T"
    assert strip_option_prefix("A. 甲") == "甲"
    assert strip_option_prefix("B、乙") == "乙"


def test_numeric_html_entity_decoded():
    assert normalize("速度&#160;是矢量") == "速度是矢量"


def test_infer_qtype_english_fill_answer():
    assert infer_qtype(None, "Benzene") == "fill"
    assert infer_qtype(["甲", "乙", "丙", "丁"], "AB") == "multi"


# ---------------------------------------------------------------- 数据层契约
def test_account_upsert_preserves_secrets_when_none(tmpdb):
    aid = AccountRepo.upsert("u9", cookies={"a": "1"}, storage={"s": "2"})
    AccountRepo.upsert("u9", cookies={"a": "1"})        # 不传 storage 不能抹掉
    rec = AccountRepo.get(aid)
    assert rec["storage"] == {"s": "2"}
    AccountRepo.upsert("u9", storage={"s": "3"})         # 不传 cookies 不能抹掉
    rec = AccountRepo.get(aid)
    assert rec["cookies"] == {"a": "1"}
    assert rec["storage"] == {"s": "3"}


def test_bank_add_returns_real_id_on_conflict(tmpdb):
    i1 = BankRepo.add("single", "题干", "题干", ["A. 甲"], "A")
    i2 = BankRepo.add("single", "题干", "题干", ["A. 甲"], "A")
    assert i1 > 0
    assert i1 == i2


def test_log_search_escapes_like_wildcards(tmpdb):
    LogRepo.add("INFO", "m", "progress 100% done")
    LogRepo.add("INFO", "m", "progress 100X done")
    rows = LogRepo.search(query="100%")
    assert len(rows) == 1
    assert "100%" in rows[0]["message"]


# ---------------------------------------------------------------- 状态机
def test_task_unit_terminal_state_does_not_regress():
    u = TaskUnit(account_id=1, course_ref=2, gate=None)
    u.mark(UnitState.RUNNING)
    u.mark(UnitState.PAUSED)
    u.mark(UnitState.FINISHED)
    u.mark(UnitState.RUNNING)          # 竞态残留的 mark 不应复活单元
    assert u.state == UnitState.FINISHED
    assert u.ended_at > 0
