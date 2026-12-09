# -*- coding: utf-8 -*-
"""测验提交前的整卷/分区块完整性保护。"""

from app.engines.quiz import QuizSolver
from app.engines.media_report import NotPassed, RiskBlocked


def test_expected_question_count_sums_all_sections():
    html = """
    <h3 class="newTestType">一. 单选题（共4题）</h3>
    <div class="singleQuesId">...</div>
    <h3 class="newTestType">二. 多选题（共2题）</h3>
    <h3 class="newTestType">三. 判断题（共1题）</h3>
    """
    assert QuizSolver._expected_question_count(html) == 7


def test_expected_question_count_without_headings_is_unknown():
    assert QuizSolver._expected_question_count("<div>question</div>") == 0


def test_not_passed_is_not_account_risk():
    assert not issubclass(NotPassed, RiskBlocked)


def test_ai_solver_batches_large_work(monkeypatch):
    from app.core.repo import ConfigRepo

    monkeypatch.setattr(ConfigRepo, "get", staticmethod(
        lambda key, default="": "key" if key == "answer.ai_key" else
        ("deepseek-flash" if key == "answer.ai_model" else default)))
    calls = []

    def fake_ask_json(prompt, *_a, **_kw):
        calls.append(prompt)
        return [{"no": i, "answer": "A"} for i in range(1, 7)]

    monkeypatch.setattr("app.engines.ai.ask_json", fake_ask_json)
    questions = [
        {"qid": f"q{i}", "type": 0, "stem": f"题目{i}",
         "options": {"A": "甲", "B": "乙"}}
        for i in range(13)
    ]
    answers = QuizSolver(None, account_id=1)._solve_with_ai(questions)
    assert len(answers) == 13
    assert len(calls) == 3


def test_answer_order_uses_only_enabled_sources(monkeypatch):
    from app.core.repo import ConfigRepo

    monkeypatch.setattr(ConfigRepo, "load_all", staticmethod(lambda: {
        "answer.use_local": "1",
        "answer.use_online": "0",
        "answer.use_ai": "1",
    }))
    assert QuizSolver._answer_order() == ["local", "ai"]

    monkeypatch.setattr(ConfigRepo, "load_all", staticmethod(lambda: {
        "answer.use_local": "1",
        "answer.use_online": "1",
        "answer.use_ai": "1",
    }))
    assert QuizSolver._answer_order() == ["local", "online", "ai"]

    monkeypatch.setattr(ConfigRepo, "load_all", staticmethod(lambda: {
        "answer.use_local": "0",
        "answer.use_online": "0",
        "answer.use_ai": "0",
    }))
    assert QuizSolver._answer_order() == []


def test_online_source_answers_essay_and_fill(monkeypatch):
    from app.core.repo import ConfigRepo
    from app.engines.answer import AnswerHit

    monkeypatch.setattr(ConfigRepo, "load_all", staticmethod(lambda: {}))
    calls = []

    class FakeEngine:
        def __init__(self, *_args):
            pass

        def solve_local(self, stem, _options, _qtype):
            return None

        def solve_online(self, stem, _options, qtype):
            calls.append((stem, qtype))
            return AnswerHit(
                f"{qtype}在线答案", source="online", score=0.5,
                detail={"searcher": "大学搜题酱"})

        def close(self):
            pass

    import app.engines.answer as answer_module
    monkeypatch.setattr(answer_module, "AnswerEngine", FakeEngine)
    solver = QuizSolver(None, account_id=1)
    questions = [
        {
            "qid": "fill",
            "type": 2,
            "stem": "PLC输入模块使用_____隔离",
            "options": {},
        },
        {
            "qid": "essay",
            "type": 4,
            "stem": "简述PLC输入模块的作用",
            "options": {},
        },
    ]

    answers = solver._solve_by_sources(questions, ["online"])

    assert answers == {
        "fill": "fill在线答案",
        "essay": "essay在线答案",
    }
    assert calls == [
        ("PLC输入模块使用_____隔离", "fill"),
        ("简述PLC输入模块的作用", "essay"),
    ]


def test_local_source_fills_first_then_ai_only_for_missing(monkeypatch):
    from app.core.repo import ConfigRepo
    from app.engines.answer import AnswerHit

    monkeypatch.setattr(
        ConfigRepo, "load_all", staticmethod(lambda: {}))

    calls = []

    class FakeEngine:
        def __init__(self, *_args):
            pass

        def solve_local(self, stem, _options, _qtype):
            calls.append(("local", stem))
            return AnswerHit("B", source="local") if stem == "题干1" else None

        def solve_online(self, stem, _options):
            calls.append(("online", stem))
            return None

        def close(self):
            pass

    import app.engines.answer as answer_module

    monkeypatch.setattr(answer_module, "AnswerEngine", FakeEngine)
    solver = QuizSolver(None, account_id=1)
    monkeypatch.setattr(
        solver, "_solve_with_ai",
        lambda pending: (
            calls.append(("ai", len(pending)))
            or {pending[0]["qid"]: "C"}
        ),
    )
    questions = [
        {"qid": "q1", "type": 0, "stem": "题干1",
         "options": {"A": "甲", "B": "乙"}},
        {"qid": "q2", "type": 0, "stem": "题干2",
         "options": {"A": "甲", "B": "乙", "C": "丙"}},
    ]

    answers = solver._solve_by_sources(
        questions, ["local", "ai", "online"])

    assert answers == {"q1": "B", "q2": "C"}
    assert calls == [("local", "题干1"), ("local", "题干2"), ("ai", 1)]


def test_online_source_reads_saved_searcher_json(monkeypatch):
    import json

    import app.engines.answer as answer_module

    captured = {}

    class FakeOnlineSearcher:
        def __init__(self, searchers=None, timeout=12.0, cookies=None):
            captured["searchers"] = searchers
            captured["timeout"] = timeout
            captured["cookies"] = cookies

        def search(self, _stem, _options=(), _qtype=""):
            return None

        def close(self):
            pass

    monkeypatch.setattr(answer_module, "OnlineSearcher", FakeOnlineSearcher)
    searchers = [{
        "name": "接口A",
        "url": "https://example.invalid/?q={q}",
        "enabled": True,
    }]
    engine = answer_module.AnswerEngine({
        "answer.mode": "online,ai,local",
        "answer.searchers": json.dumps(searchers, ensure_ascii=False),
        "answer.online_timeout": "9",
    })

    assert engine.solve_online("题干") is None
    assert captured["searchers"] == searchers
    assert captured["timeout"] == 9.0


def test_online_source_uses_saved_daxue_cookie(monkeypatch):
    import json

    import app.engines.answer as answer_module

    captured = {}

    class FakeOnlineSearcher:
        def __init__(self, searchers=None, timeout=12.0, cookies=None):
            captured.update({
                "searchers": searchers,
                "timeout": timeout,
                "cookies": cookies,
            })

        def search(self, _stem, _options=(), _qtype=""):
            return None

        def close(self):
            pass

    monkeypatch.setattr(answer_module, "OnlineSearcher", FakeOnlineSearcher)
    engine = answer_module.AnswerEngine({
        "answer.searchers": "[]",
        "answer.use_daxuesoutijiang": "1",
        "answer.daxuesoutijiang_cookie": json.dumps(
            {"DXUSS": "cookie-token"}, ensure_ascii=False),
        "answer.online_timeout": "9",
    })

    assert engine.solve_online("题干") is None
    assert captured["searchers"][0]["parser"] == "daxuesoutijiang"
    assert captured["cookies"] == [{"DXUSS": "cookie-token"}]


def test_local_bank_remaps_answer_when_options_are_shuffled(monkeypatch):
    import app.engines.answer as answer_module
    from app.core.repo import BankRepo

    record = {
        "id": 1,
        "qtype": "single",
        "stem_clean": "下列关于跳转指令说法正确的是",
        "stem_raw": "下列关于跳转指令说法正确的是",
        "options": ["无条件跳转", "条件跳转", "循环跳转"],
        "answer": "C",
        "hit_count": 0,
    }
    monkeypatch.setattr(BankRepo, "all_records", staticmethod(lambda: [record]))
    monkeypatch.setattr(BankRepo, "bump_hit", staticmethod(lambda _id: None))
    engine = answer_module.AnswerEngine({
        "answer.use_local": "1",
        "answer.use_online": "0",
        "answer.use_ai": "0",
    })

    hit = engine.solve_local(
        "下列关于跳转指令说法正确的是",
        ["循环跳转", "无条件跳转", "条件跳转"],
        "single",
    )

    assert hit is not None
    assert hit.answer == "A"


def test_invalid_online_choice_answer_is_not_cached(monkeypatch):
    import app.engines.answer as answer_module
    from app.core.repo import BankRepo

    stored = []
    monkeypatch.setattr(
        BankRepo, "add",
        staticmethod(lambda **kwargs: stored.append(kwargs) or 1),
    )
    monkeypatch.setattr(
        answer_module, "emit_log",
        lambda *_args, **_kwargs: None,
    )
    engine = answer_module.AnswerEngine({
        "answer.use_online": "1",
        "answer.use_daxuesoutijiang": "0",
    })
    engine._remember_online_answer(
        "一道没有选项的题",
        [],
        "single",
        answer_module.AnswerHit(
            "O", source="online", detail={"searcher": "大学搜题酱"}),
    )
    assert stored == []


def test_daxue_online_hit_auto_caches_answer(monkeypatch):
    import app.engines.answer as answer_module
    from app.core.repo import BankRepo

    stored = []

    class FakeOnlineSearcher:
        def __init__(self, *_args, **_kwargs):
            pass

        def search(self, *_args, **_kwargs):
            return answer_module.AnswerHit(
                "光电耦合器",
                source="online",
                score=0.5,
                detail={"searcher": "大学搜题酱"},
            )

        def close(self):
            pass

    monkeypatch.setattr(answer_module, "OnlineSearcher", FakeOnlineSearcher)
    monkeypatch.setattr(
        BankRepo, "add",
        staticmethod(lambda **kwargs: stored.append(kwargs) or 1),
    )
    monkeypatch.setattr(
        answer_module, "emit_log",
        lambda *_args, **_kwargs: None,
    )
    engine = answer_module.AnswerEngine({
        "answer.use_online": "0",
        "answer.use_daxuesoutijiang": "1",
        "answer.searchers": "[]",
    })

    hit = engine.solve_daxue(
        "PLC输入模块一般使用_____隔离", [], "fill")
    engine.close()

    assert hit is not None
    assert hit.answer == "光电耦合器"
    assert stored == [{
        "qtype": "fill",
        "stem_raw": "PLC输入模块一般使用_____隔离",
        "stem_clean": "plc输入模块一般使用隔离",
        "options": [],
        "answer": "光电耦合器",
        "source": "daxuesoutijiang",
    }]


def test_daxue_stays_available_when_general_online_is_disabled(monkeypatch):
    import json

    import app.engines.answer as answer_module

    captured = {}

    class FakeOnlineSearcher:
        def __init__(self, searchers=None, timeout=12.0, cookies=None):
            captured.update({
                "searchers": searchers,
                "cookies": cookies,
            })

        def search(self, _stem, _options=(), _qtype=""):
            return None

        def close(self):
            pass

    monkeypatch.setattr(answer_module, "OnlineSearcher", FakeOnlineSearcher)
    engine = answer_module.AnswerEngine({
        "answer.use_online": "0",
        "answer.use_daxuesoutijiang": "1",
        "answer.daxuesoutijiang_cookie": json.dumps(
            {"DXUSS": "cookie-token"}, ensure_ascii=False),
        "answer.searchers": json.dumps([{
            "name": "icodef",
            "url": "https://example.invalid",
            "parser": "icodef",
            "enabled": True,
        }], ensure_ascii=False),
    })

    assert engine.solve_online("题干") is None
    assert [s["parser"] for s in captured["searchers"]] == [
        "daxuesoutijiang"]
    assert captured["cookies"] == [{"DXUSS": "cookie-token"}]


def test_general_online_excludes_disabled_daxue_and_its_cookie(monkeypatch):
    import json

    import app.engines.answer as answer_module

    captured = {}

    class FakeOnlineSearcher:
        def __init__(self, searchers=None, timeout=12.0, cookies=None):
            captured.update({
                "searchers": searchers,
                "cookies": cookies,
            })

        def search(self, _stem, _options=(), _qtype=""):
            return None

        def close(self):
            pass

    monkeypatch.setattr(answer_module, "OnlineSearcher", FakeOnlineSearcher)
    engine = answer_module.AnswerEngine({
        "answer.use_online": "1",
        "answer.use_daxuesoutijiang": "0",
        "answer.daxuesoutijiang_cookie": json.dumps(
            {"DXUSS": "must-not-leak"}, ensure_ascii=False),
        "answer.searchers": json.dumps([
            {
                "name": "大学搜题酱",
                "url": "https://example.invalid/daxue",
                "parser": "daxuesoutijiang",
                "enabled": True,
            },
            {
                "name": "icodef",
                "url": "https://example.invalid/icodef",
                "parser": "icodef",
                "enabled": True,
            },
        ], ensure_ascii=False),
    })

    assert engine.solve_online("题干") is None
    assert [s["parser"] for s in captured["searchers"]] == ["icodef"]
    assert captured["cookies"] == []


def test_both_online_groups_disabled_does_not_create_client(monkeypatch):
    import app.engines.answer as answer_module

    called = []

    class FakeOnlineSearcher:
        def __init__(self, *_args, **_kwargs):
            called.append(True)

    monkeypatch.setattr(answer_module, "OnlineSearcher", FakeOnlineSearcher)
    engine = answer_module.AnswerEngine({
        "answer.use_online": "0",
        "answer.use_daxuesoutijiang": "0",
    })
    assert engine.solve_online("题干") is None
    assert called == []
    assert engine._online is None


def test_answer_source_order_counts_daxue_as_independent_online_source():
    from app.engines.answer import answer_source_order

    # 大学搜题酱现在是独立来源，不再折叠成 "online"
    assert answer_source_order({
        "answer.use_local": "0",
        "answer.use_online": "0",
        "answer.use_ai": "0",
        "answer.use_daxuesoutijiang": "1",
    }) == ["daxue"]
    assert answer_source_order({
        "answer.use_local": "1",
        "answer.use_online": "0",
        "answer.use_ai": "0",
        "answer.use_daxuesoutijiang": "0",
    }) == ["local"]


def test_lyck6_uses_httpclient_json_body_keyword():
    import app.engines.answer as answer_module

    class Reply:
        ok = True
        json = {"result": {"answers": [["C"]]}}

    captured = {}

    class FakeClient:
        def post(self, url, **kwargs):
            captured["url"] = url
            captured.update(kwargs)
            return Reply()

    searcher = answer_module.OnlineSearcher([{
        "name": "lyck6",
        "url": "https://example.invalid/answer",
        "method": "POST",
        "parser": "lyck6",
        "enabled": True,
    }])
    searcher.client = FakeClient()
    hit = searcher.search("测试题干", ["甲", "乙", "丙"])

    assert hit is not None
    assert hit.answer == "C"
    assert captured["json_body"] == {"question": "测试题干"}
    assert "json" not in captured


def test_daxuesoutijiang_multipart_text_search():
    import json

    import app.engines.answer as answer_module

    captured = {}

    class Reply:
        ok = True
        status = 200
        json = {"errNo": 0, "data": {"answer": "", "option": "C"}}

    class FakeClient:
        def post(self, url, **kwargs):
            captured["url"] = url
            captured.update(kwargs)
            return Reply()

    searcher = answer_module.OnlineSearcher([{
        "name": "大学搜题酱",
        "url": "https://example.invalid/dxai/submit/exercise/solve",
        "method": "POST",
        "parser": "daxuesoutijiang",
        "enabled": True,
    }])
    searcher.client = FakeClient()
    hit = searcher.search(
        "下列哪个是PLC的输入设备",
        ["A.按钮", "B.接触器", "C.指示灯", "D.电磁阀"],
        "single",
    )

    assert hit is not None
    assert hit.answer == "C"
    assert captured["data"]["questionType"] == "单选题"
    assert json.loads(captured["data"]["options"])[0] == "A.按钮"
    assert captured["files"]["image"][0] == ""


def test_daxuesoutijiang_labels_bare_option_content():
    import json

    import app.engines.answer as answer_module

    class Reply:
        ok = True
        status = 200
        json = {"errNo": 0, "data": {"answer": "", "option": "A"}}

    captured = {}

    class FakeClient:
        def post(self, _url, **kwargs):
            captured.update(kwargs)
            return Reply()

    searcher = answer_module.OnlineSearcher([{
        "name": "大学搜题酱",
        "url": "https://example.invalid",
        "parser": "daxuesoutijiang",
        "enabled": True,
    }])
    searcher.client = FakeClient()
    hit = searcher.search("PLC输入符号", ["I", "Q", "M", "V"], "single")

    assert hit is not None
    assert hit.answer == "A"
    assert json.loads(captured["data"]["options"]) == [
        "A.I", "B.Q", "C.M", "D.V"]


def test_daxuesoutijiang_quota_error_disables_source_for_run(monkeypatch):
    import app.engines.answer as answer_module

    calls = []

    class Reply:
        ok = True
        status = 200
        json = {"errNo": 4002, "errstr": "今日AI解题次数已达上限，请明日再试"}

    class FakeClient:
        def post(self, *_args, **_kwargs):
            calls.append(1)
            return Reply()

    logs = []
    monkeypatch.setattr(
        answer_module, "emit_log",
        lambda level, module, message, *_args, **_kwargs:
        logs.append((level, module, message)),
    )
    searcher = answer_module.OnlineSearcher([{
        "name": "大学搜题酱",
        "url": "https://example.invalid",
        "parser": "daxuesoutijiang",
        "enabled": True,
    }])
    searcher.client = FakeClient()

    assert searcher.search("第一题", ["A.甲", "B.乙"], "single") is None
    assert searcher.search("第二题", ["A.甲", "B.乙"], "single") is None
    assert len(calls) == 1
    assert "今日 AI 解题次数已用完" in logs[0][2]


def test_daxuesoutijiang_multi_account_auto_switch_on_quota(monkeypatch):
    """第一个账号次数用完（4002）自动切第二个账号接着答题。"""
    import app.engines.answer as answer_module

    calls = []

    class Reply:
        def __init__(self, js):
            self.ok = True
            self.status = 200
            self.json = js

    class FakeClient:
        def post(self, *_args, **kwargs):
            cookie = (kwargs.get("headers") or {}).get("Cookie", "")
            calls.append(cookie)
            if "tok1" in cookie:
                return Reply({"errNo": 4002, "errstr": "今日AI解题次数已达上限"})
            return Reply({"errNo": 0, "data": {"answer": "B"}})

    searcher = answer_module.OnlineSearcher([{
        "name": "大学搜题酱", "url": "https://example.invalid",
        "parser": "daxuesoutijiang", "enabled": True,
    }], cookies=[{"DXUSS": "tok1"}, {"DXUSS": "tok2"}])
    searcher.client = FakeClient()

    hit = searcher.search("第一题", ["A.甲", "B.乙"], "single")
    assert hit is not None and hit.answer == "B"
    # 账号1 次数用完 → 自动切账号2 拿到答案
    assert len(calls) == 2
    assert "tok1" in calls[0] and "tok2" in calls[1]


def test_daxuesoutijiang_is_always_the_first_online_source():
    from app.engines.answer import OnlineSearcher

    searcher = OnlineSearcher([
        {"name": "icodef", "url": "x", "parser": "icodef", "enabled": True},
        {"name": "大学搜题酱", "url": "y", "parser": "daxuesoutijiang",
         "enabled": True},
        {"name": "lyck6", "url": "z", "parser": "lyck6", "enabled": True},
    ])
    try:
        assert [x["name"] for x in searcher.searchers] == [
            "大学搜题酱", "icodef", "lyck6"]
    finally:
        searcher.close()


def test_submit_uses_page_answer_id_and_random_options():
    class Client:
        def __init__(self):
            self.captured = None

        def post(self, _url, **kwargs):
            self.captured = kwargs

            class Result:
                status = 200
                text = '{"msg":"success!","status":true,"stuStatus":4}'

            return Result()

    class Session:
        uid = "100"

        def __init__(self):
            self.client = Client()

    session = Session()
    solver = QuizSolver(session, account_id=1)
    page = """
    <input name="enc_work" value="token">
    <input name="totalQuestionNum" value="total">
    <input name="fullScore" value="100.0">
    <input name="workAnswerId" value="777">
    <input name="answerId" value="777">
    <input name="randomOptions" value="true">
    """
    task = {"knowledge_id": "kid", "extra": {"workid": "old", "cpi": "cpi"}}
    result = solver._submit(
        {"course_id": "course", "clazz_id": "class"},
        task,
        {"workId": "555", "workAnswerId": ""},
        page,
        [{"qid": "q1", "type": 0, "options": {"A": "甲"}}],
        {"q1": "A"},
    )
    assert result["ok"] is True
    data = dict(session.client.captured["data"])
    assert data["workAnswerId"] == "777"
    assert data["answerId"] == "777"
    assert data["randomOptions"] == "true"
    assert data["answerq1"] == "A"
    assert data["answerwqbid"] == "q1,"


def test_submit_maps_option_content_back_to_letter():
    class Client:
        def __init__(self):
            self.captured = None

        def post(self, _url, **kwargs):
            self.captured = kwargs

            class Result:
                status = 200
                text = '{"msg":"success!","status":true}'

            return Result()

    class Session:
        uid = "100"

        def __init__(self):
            self.client = Client()

    session = Session()
    solver = QuizSolver(session, account_id=1)
    page = """
    <input name="enc_work" value="token">
    <input name="totalQuestionNum" value="1">
    """
    result = solver._submit(
        {"course_id": "course", "clazz_id": "class"},
        {"knowledge_id": "kid", "extra": {"workid": "old", "cpi": "cpi"}},
        {"workId": "555", "workAnswerId": ""},
        page,
        [{"qid": "q1", "type": 0,
          "options": {"A": "I", "B": "Q", "C": "M", "D": "V"}}],
        {"q1": "Q"},
    )

    assert result["ok"] is True
    data = dict(session.client.captured["data"])
    assert data["answerq1"] == "B"
