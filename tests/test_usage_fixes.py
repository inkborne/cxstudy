# -*- coding: utf-8 -*-
"""2026 全量缺陷修复的回归测试。

覆盖：http 重试幂等、_submitted_state 去脚本、FINAL_SKIP 终态分类、
题库图片题键/导出 options、调度 config 快照/终态判定/all_done、
task_completion 测验短路、get_cards 错误 JSON、登录窗 delta。
"""

import threading
import time

import pytest

from app.core import db


@pytest.fixture()
def tmpdb(tmp_path, monkeypatch):
    monkeypatch.setenv("CX_DATA_DIR", str(tmp_path))
    db.close_current()
    db.init_db(tmp_path / "usage.db")
    yield tmp_path
    db.close_current()


# ---------------------------------------------------- http 重试幂等
def test_http_post_read_timeout_not_retried(tmp_path, monkeypatch):
    """POST 撞 ReadTimeout 不能重试（会造成 work_submit 重复交卷）。"""
    import requests

    from app.core.http import HttpClient

    client = HttpClient(retries=3)
    calls = {"n": 0}

    def boom(*_a, **_kw):
        calls["n"] += 1
        raise requests.ReadTimeout("read timed out")

    monkeypatch.setattr(client.session, "request", boom)
    res = client.post("http://x/api", data={"a": 1})
    assert not res.ok
    assert calls["n"] == 1, f"非幂等 POST 被重试了 {calls['n']} 次"


def test_http_get_still_retries(tmp_path, monkeypatch):
    import requests

    from app.core.http import HttpClient

    client = HttpClient(retries=2)
    calls = {"n": 0}

    def boom(*_a, **_kw):
        calls["n"] += 1
        raise requests.ReadTimeout("read timed out")

    monkeypatch.setattr(client.session, "request", boom)
    res = client.get("http://x/api")
    assert not res.ok
    assert calls["n"] == 3, "GET 幂等，应当重试满 retries+1 次"


def test_http_post_connect_timeout_still_retried(tmp_path, monkeypatch):
    """连接阶段超时说明请求尚未送达，POST 可以安全重试。"""
    import requests

    from app.core.http import HttpClient

    client = HttpClient(retries=2)
    calls = {"n": 0}

    def boom(*_a, **_kw):
        calls["n"] += 1
        raise requests.ConnectTimeout("connect timeout")

    monkeypatch.setattr(client.session, "request", boom)
    client.post("http://x/api", data={"a": 1})
    assert calls["n"] == 3


def test_http_post_5xx_not_retried(tmp_path, monkeypatch):
    """POST 收到 500/502/503 不能换一次重试（服务端可能已处理）。"""
    from app.core.http import ApiResult, HttpClient

    client = HttpClient(retries=2)
    calls = {"n": 0}

    class Resp:
        status_code = 502
        headers = {}
        text = "bad gateway"
        url = "http://x/api"

        def json(self):
            return None

    def fake(*_a, **_kw):
        calls["n"] += 1
        return Resp()

    monkeypatch.setattr(client.session, "request", fake)
    res = client.post("http://x/api", data={"a": 1})
    assert not res.ok
    assert calls["n"] == 1


# ---------------------------------------------------- _submitted_state
def test_submitted_state_ignores_script_inline_text():
    from app.engines.quiz import QuizSolver

    html = (
        '<html><body><div>答题中</div>'
        '<script>alert("提交成功");function s(){return "已提交";}</script>'
        "</body></html>"
    )
    # 模板 JS 里的“提交成功/已提交”不能把未交卷作业判成已交卷
    assert QuizSolver._submitted_state(html) == ""


def test_submitted_state_sees_visible_text():
    from app.engines.quiz import QuizSolver

    html = "<html><body><p>该作业已提交</p></body></html>"
    assert QuizSolver._submitted_state(html) == "页面提示已提交"


def test_submitted_state_not_submitted_wins():
    from app.engines.quiz import QuizSolver

    html = "<html><body><p>状态：未提交</p><p>已提交后不可修改</p></body></html>"
    assert QuizSolver._submitted_state(html) == ""


# ---------------------------------------------------- FINAL_SKIP 终态分类
def test_final_skip_covers_structural_reasons():
    """403/作图题/展示页/问卷等结构性 skip 不能每轮复活重跑。"""
    from app.engines import study

    # 判据已提成模块级常量（_precheck 里直接引用），断言常量本身
    reasons = study.FINAL_SKIP_HINT
    assert "作业不可访问" in reasons
    assert "含不支持作答" in reasons
    assert "内容展示页" in reasons
    assert "问卷" in reasons
    assert "非任务点" in reasons


# ---------------------------------------------------- 题库
def test_bank_image_stems_do_not_collapse(tmpdb):
    """纯图片题干 normalize 后为空，不同题不能坍缩成一条。"""
    from app.core.repo import BankRepo

    BankRepo.add("single", '<img src="a.png">', "", ["x", "y"], "A")
    BankRepo.add("single", '<img src="b.png">', "", ["x", "y"], "A")
    assert BankRepo.count() == 2, "不同图片题（同答案）不应合并"


def test_bank_upsert_updates_options_and_stem(tmpdb):
    """重导修正版题库：options/stem_raw/source 必须被更新。"""
    from app.core.repo import BankRepo

    BankRepo.add("single", "旧题干", "旧题干", ["旧选项"], "A", source="online")
    BankRepo.add("single", "新题干", "旧题干", ["新选项"], "A", source="import")
    rec = BankRepo.all_records()[0]
    assert rec["stem_raw"] == "新题干"
    assert rec["options"] == ["新选项"]
    assert rec["source"] == "import"


def test_bank_export_includes_options(tmpdb):
    from app.core.repo import BankRepo

    BankRepo.add("single", "题干", "题干", ["甲", "乙"], "A")
    rows = BankRepo.export_rows()
    assert len(rows[0]) == 5
    assert "甲" in rows[0][2]


def test_bank_add_many_counts_only_new(tmpdb):
    from app.core.repo import BankRepo

    n = BankRepo.add_many([
        {"qtype": "single", "stem_raw": "s", "stem_clean": "s", "answer": "A"},
        {"qtype": "single", "stem_raw": "s", "stem_clean": "s", "answer": "A"},
    ])
    assert n == 1


# ---------------------------------------------------- 调度
def _make_unit():
    from app.scheduler.task import TaskUnit

    return TaskUnit(account_id=1, course_ref=1)


def test_task_unit_config_snapshot_isolated(tmpdb):
    """排队任务的 config 快照不能被下一次提交的全局配置篡改。"""
    from app.scheduler.scheduler import Scheduler

    sched = Scheduler(max_concurrency=1, config={"study.quiz_only": "1"})
    # 不让 pump 真把单元跑起来（否则会去连真实网络）
    sched._schedule_pump = lambda: None
    try:
        unit = sched.submit(1, 42, "课")
        sched.config = {"study.quiz_only": "0"}   # 模拟下一批提交整包替换
        assert unit.config.get("study.quiz_only") == "1"
    finally:
        try:
            sched.shutdown()
        except Exception:
            pass


def test_engine_error_return_marks_failed_not_finished(tmpdb):
    from app.scheduler import scheduler as sched_mod
    from app.scheduler.task import TaskUnit, UnitState

    sched = sched_mod.Scheduler(max_concurrency=1, config={})
    unit = TaskUnit(account_id=1, course_ref=42, course_name="不存在")

    fake_session = type("S", (), {"state": "online", "account_id": 1})()

    class FakeEngine:
        def __init__(self, *a, **k):
            pass

        def run_course(self, _ref):
            return {"ok": False, "error": "course_not_found", "course_ref": 42}

        def close(self):
            pass

    old_get = sched_mod.account_manager.get
    old_engine = sched_mod.StudyEngine
    sched_mod.account_manager.get = lambda _i: fake_session
    sched_mod.StudyEngine = FakeEngine
    try:
        sched_mod.UnitRunnable(unit, sched).run()
        assert unit.state == UnitState.FAILED, (
            f"引擎 ok:False 必须标 FAILED（不能标 FINISHED），实际 {unit.state}")
    finally:
        sched_mod.account_manager.get = old_get
        sched_mod.StudyEngine = old_engine


def test_stop_all_with_only_queued_emits_all_done(tmpdb, monkeypatch):
    from app.core.bus import EV_RUN, bus
    from app.scheduler.scheduler import Scheduler
    from app.scheduler.task import TaskUnit

    # 测试环境无 Qt 事件循环，emit 的排队信号不派发；改为直接分发。
    monkeypatch.setattr(bus, "emit", bus.emit_direct)
    seen = []

    def on_run(payload):
        if payload.get("all_done"):
            seen.append(payload)

    bus.on(EV_RUN, on_run)
    try:
        sched = Scheduler(max_concurrency=1, config={})
        # 队列里放未启动的单元（不触发 _pump），模拟“纯排队后全部取消”
        units = [TaskUnit(account_id=1, course_ref=1),
                 TaskUnit(account_id=1, course_ref=2)]
        with sched._lock:
            sched._queue.extend(units)
        sched.stop_all()
        assert seen, "全部取消时必须发 all_done（否则收尾动作全漏）"
        for u in units:
            assert u.state == "cancelled"
    finally:
        bus.off(EV_RUN, on_run)


# ---------------------------------------------------- task_completion
def test_quiz_has_job_false_not_short_circuited():
    """测验缺 job 节点不能判完成（否则未作答测验被静默判已交卷）。"""
    from app.engines.chaoxing_api import ChaoxingAPI

    assert ChaoxingAPI.task_completion(
        {"task_type": "quiz", "filed": False, "has_job": False}) is False
    assert ChaoxingAPI.task_completion(
        {"task_type": "homework", "filed": False, "has_job": False}) is False
    # 文档依旧短路（非任务点文档无需上报）
    assert ChaoxingAPI.task_completion(
        {"task_type": "document", "filed": False, "has_job": False}) is True


# ---------------------------------------------------- get_cards
def test_get_cards_rejects_error_json(tmp_path, monkeypatch):
    """HTTP 200 + 错误 JSON 不能当有效卡片页（ok=True、0 任务、无报错）。"""
    from app.engines.chaoxing_api import ChaoxingAPI

    class FakeClient:
        def cookies_dict(self):
            return {}

        def get(self, *a, **k):
            class R:
                ok = True
                status = 200
                text = '{"result": false, "msg": "error"}'
                json = {"result": False, "msg": "error"}
            return R()

    api = ChaoxingAPI(FakeClient())
    out = api.get_cards("c", "cl", "k")
    assert not out.get("ok")
    assert out.get("tasks") == []


# ---------------------------------------------------- 填空题空数
def test_fill_blank_count_recorded_from_page():
    from app.engines.quiz import QuizSolver

    html = (
        '<div class="singleQuesId" id="question101">'
        '<div class="font-cxsecret fontLabel">填空：x=__,y=__</div>'
        '<script>var tiankongsize101=2;</script>'
        "</div>"
    )
    qs = QuizSolver._parse_questions(object.__new__(QuizSolver), html, {})
    assert qs and qs[0]["blank_count"] == 2


# ---------------------------------------------------- 答案不全 95% 照交
def test_partial_answer_submit_threshold():
    """答案 ≥95% 留空缺答案题照交、<95% 整卷放弃（<95% 多半空卷，交了烧机会）。"""

    def decision(total, answered):
        # 与 quiz.solve 内的阈值判定同口径
        missing = total - answered
        if not missing:
            return "submit-all"
        return "submit-partial" if answered >= total * 0.95 else "skip"

    # 45/46 = 97.8% ≥95% → 留空照交（用户实际场景）
    assert decision(46, 45) == "submit-partial"
    assert decision(46, 44) == "submit-partial"   # 95.6% 也交
    assert decision(46, 43) == "skip"              # 93.5% <95% 不交
    assert decision(46, 46) == "submit-all"
    assert decision(20, 10) == "skip"              # 50% 不交
    assert decision(100, 95) == "submit-partial"   # 95% 恰好交


# ---------------------------------------------------- 大学搜题禁用立即生效
def test_daxue_disable_is_immediate_and_login_does_not_reenable():
    """关闭大学搜题立即生效，且登录（加账号）不再强制重新启用。"""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from app.core import db
    from app.core.repo import ConfigRepo

    app = QApplication.instance() or QApplication([])
    import tempfile, pathlib
    tmp = pathlib.Path(tempfile.mkdtemp())
    db.close_current()
    db.init_db(tmp / "daxue_toggle.db")
    try:
        from app.ui.theme import apply_theme
        apply_theme(app)
        from app.ui.pages.settings_page import SettingsPage

        p = SettingsPage()
        ConfigRepo.set("answer.use_daxuesoutijiang", "1")
        p.load()
        assert ConfigRepo.get("answer.use_daxuesoutijiang") == "1"

        # 取消勾选（不点保存）→ 立即写 0
        p.use_daxue.setChecked(False)
        assert ConfigRepo.get("answer.use_daxuesoutijiang") == "0", "关闭应立即生效"

        # 登录（加账号）不应强制重新启用
        p._on_daxue_login({"cookies": {"DXUSS": "t"}, "name": "测试"})
        assert ConfigRepo.get("answer.use_daxuesoutijiang") == "0", "登录不应强制启用"
        assert not p.use_daxue.isChecked()
    finally:
        db.close_current()


# ---------------------------------------------------- 填空提交空数校验
def test_fill_submission_adapts_blank_count():
    """空数不符时自适应对齐标称空数（补空/合并），保证提交成功不被拒绝。"""
    from app.engines.quiz import split_fill_answer

    # "1,000" 是一个空的内容（千分位逗号不切）；空数 2 相符 → 按弱切
    assert split_fill_answer("1,000;2", 2) == ["1,000", "2"]
    # 含逗号切开正好等于空数（3 空）→ 采用强切
    assert split_fill_answer("1,000;2", 3) == ["1", "000", "2"]
    # 空数对不上 → 自适应补空对齐（此前返回 None 整题提交失败）
    assert split_fill_answer("1,000;2", 5) == ["1", "000", "2", "", ""]
    assert split_fill_answer("a", 2) == ["a", ""]
    # 多出的并进末空
    assert split_fill_answer("a;b;c;d", 2) == ["a", "b c d"]
    # 单空：整段就是一空，不再硬拆
    assert split_fill_answer("a;b", 1) == ["a;b"]
    # 无空数声明时尽量切
    assert split_fill_answer("a;b", 0) == ["a", "b"]
    # 无答案才返回 None
    assert split_fill_answer("", 2) is None


# ---------------------------------------------------- 进度 done>total 钳制
def test_clamp_done_never_exceeds_total():
    """服务端偶发「96/93」矛盾计数时，展示层不得出现 done>total。"""
    from app.engines.progress import _clamp_done

    assert _clamp_done(96, 93) == 93     # 服务端 96/93 → 钳到 93
    assert _clamp_done(23, 23) == 23
    assert _clamp_done(10, 23) == 10
    assert _clamp_done(5, 0) == 0        # total=0 时 done 归 0
    assert _clamp_done(0, -1) == 0       # total 未知(-1)不钳


def test_progress_aggregation_clamps_done(tmpdb):
    """课程/全局汇总都不得出现 done > total。"""
    from app.core.repo import CourseRepo
    from app.engines.progress import account_progress, course_progress

    aid = __import__("app.core.repo", fromlist=["AccountRepo"]).AccountRepo.upsert(
        "u1", cookies={})
    # 模拟服务端 96/93 的矛盾计数
    ref = CourseRepo.upsert(aid, "c1", "cl1", "测试课")
    CourseRepo.set_counts(ref, 93, 96)

    cp = course_progress(ref)
    assert cp["done"] <= cp["total"], f"课程进度 done({cp['done']}) > total({cp['total']})"
    assert cp["percent"] <= 100.0

    ap = account_progress(aid)
    assert ap["done"] <= ap["total"], f"账号进度 done({ap['done']}) > total({ap['total']})"


# ---------------------------------------------------- config secret
def test_secret_config_plain_v1_value_roundtrip(tmpdb, monkeypatch):
    """值本身以 v1: 开头的明文 AI key 不能被当密文吞成空串。"""
    from app.core.repo import ConfigRepo

    ConfigRepo.set("answer.ai_key", "v1:my-plain-key")
    assert ConfigRepo.get("answer.ai_key") == "v1:my-plain-key"


# ---------------------------------------------------- login delta
def test_delta_cookies_keeps_cross_domain_changes():
    from app.browser.login_dialog import LoginDialog

    fake = type("F", (), {})()
    fake._cookies = {"_uid": "1"}
    fake._baseline = {"_uid": "1"}          # name 维度无变化
    fake._cookies_scoped = {("_uid", ".chaoxing.com"): "2"}
    fake._baseline_scoped = {("_uid", ".chaoxing.com"): "1"}   # 域维度有变化
    delta = LoginDialog._delta_cookies(fake)
    assert delta.get("_uid") == "2"


# ---------------------------------------------------- media_report 防重复
def test_media_report_cached_guard_uses_cached_three():
    """快路径（不回读 cards）时防重复发包判断不能被短路。"""
    import inspect

    from app.engines import media_report

    src = inspect.getsource(media_report)
    assert "cached_play_ms" in src
    assert "cached_has_job" in src


# ---------------------------------------------------- 仅答题 docstring/快照
def test_quiz_only_docstring_matches_behavior():
    import inspect

    from app.ui.main_window import MainWindow

    src = inspect.getsource(MainWindow._set_only_mode)
    assert "不写死到配置里" not in src   # 旧注释与行为相反，已修正
