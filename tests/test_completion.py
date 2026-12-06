# -*- coding: utf-8 -*-
"""远端任务完成判定：统一 filed 聚合与未知状态。"""

from app.engines.chaoxing_api import ChaoxingAPI


def test_task_completion_uses_aggregate_filed_field():
    assert ChaoxingAPI.task_completion({"filed": True}) is True
    assert ChaoxingAPI.task_completion({"filed": False}) is False


def test_task_completion_supports_legacy_property_flags():
    assert ChaoxingAPI.task_completion(
        {"extra": {"property": {"isFiled": "1"}}}
    ) is True
    assert ChaoxingAPI.task_completion(
        {"extra": {"property": {"isPassed": "0"}}}
    ) is False
    assert ChaoxingAPI.task_completion({"extra": {"property": {}}}) is None


def test_non_job_document_is_complete_without_reporting():
    assert ChaoxingAPI.task_completion({
        "task_type": "document",
        "filed": False,
        "has_job": False,
    }) is True
    assert ChaoxingAPI.task_completion({
        "task_type": "video",
        "filed": False,
        "has_job": False,
    }) is False
    assert ChaoxingAPI.task_completion({
        "task_type": "document",
        "filed": False,
        "has_job": True,
    }) is False
    # 测验/作业绝不能按 has_job=False 短路判完成：缺 job 节点≠非任务点，
    # 否则未作答的测验被静默判“已交卷”，一道不答、章节永不完成。
    assert ChaoxingAPI.task_completion({
        "task_type": "quiz",
        "filed": False,
        "has_job": False,
    }) is False


def test_user_name_from_current_personal_space_markup():
    html = (
        '<div id="space_nickname"><p class="personalName" '
        'title="示例用户">示例用户</p></div>'
    )
    assert ChaoxingAPI._extract_user_name(html) == "示例用户"
    assert ChaoxingAPI._extract_user_name(
        '<p class="user-name">  测试同学 </p>') == "测试同学"


def test_check_session_prefers_personal_space_name():
    class SpaceClient:
        def cookies_dict(self):
            return {"_uid": "100000001", "fid": "2997"}

        def get(self, url, **_kwargs):
            class Result:
                ok = True
                status = 200
                error = ""

            result = Result()
            result.url = url
            if "/space/index" in url:
                result.text = (
                    '<p class="personalName" title="示例用户">示例用户</p>')
            else:
                result.text = "<p>无效的参数</p>"
            return result

    info = ChaoxingAPI(SpaceClient()).check_session()
    assert info["ok"] is True
    assert info["name"] == "示例用户"


class _Response:
    ok = True
    text = (
        '<div class="chapter_item" id="cur11">'
        '<div class="catalog_state icon_yiwanc">已完成</div></div>'
        '<div class="chapter_item" id="cur22"><div class="catalog_task"></div></div>'
    )


class _Client:
    def cookies_dict(self):
        return {"_uid": "1"}

    def get(self, *_args, **_kwargs):
        return _Response()


def test_server_progress_supports_new_catalog_state_markup():
    progress = ChaoxingAPI(_Client()).get_server_progress("c", "cl")
    assert progress["ok"] is True
    assert progress["done"] == 1
    assert progress["total"] == 2
    assert progress["pending_by_kid"] == {"11": 0, "22": 1}


def test_media_signature_fields_are_preserved():
    api = ChaoxingAPI(_Client())
    task = api._parse_attachment(
        {
            "jobid": "j1",
            "objectId": "o1",
            "attDuration": 120,
            "attDurationEnc": "abc123",
            "videoFaceCaptureEnc": "face456",
            "property": {"module": "insertvideo", "type": ".mp4"},
        },
        {},
        "c1",
        "cl1",
        "k1",
        "u1",
    )
    assert task["extra"]["attDurationEnc"] == "abc123"
    assert task["extra"]["videoFaceCaptureEnc"] == "face456"


def test_insertimage_without_job_is_not_a_task_point():
    api = ChaoxingAPI(_Client())
    task = api._parse_attachment(
        {
            "otherInfo": "nodeId_k-cpi-c",
            "property": {
                "module": "insertimage",
                "objectid": "display-only",
            },
        },
        {},
        "c1",
        "cl1",
        "k1",
        "u1",
    )
    assert task is None


def test_insertbook_is_mapped_to_reading_task():
    api = ChaoxingAPI(_Client())
    task = api._parse_attachment(
        {
            "jobid": "bookjob",
            "job": True,
            "property": {
                "module": "insertbook",
                "bookname": "测试电子书",
                "readurl": "https://example.invalid/read",
            },
        },
        {},
        "c1",
        "cl1",
        "k-book",
        "u1",
    )
    assert task["task_type"] == "read"
    assert task["extra"]["module"] == "insertbook"
    assert task["title"] == "测试电子书"


def test_insertbook_uses_book_completion_endpoint():
    captured = {}

    class BookClient(_Client):
        def get(self, url, **kwargs):
            captured["url"] = url
            captured.update(kwargs)
            return _Response()

    api = ChaoxingAPI(BookClient())
    api.report_book_read(
        course_id="c1",
        clazz_id="cl1",
        knowledge_id="k1",
        job_id="j-book",
        jtoken="book-token",
        micro_topic_id="m1",
    )

    assert captured["url"].endswith("/mooc-ans/job/book")
    assert captured["params"]["jobid"] == "j-book"
    assert captured["params"]["knowledgeid"] == "k1"
    assert captured["params"]["courseid"] == "c1"
    assert captured["params"]["clazzid"] == "cl1"
    assert captured["params"]["jtoken"] == "book-token"
    assert captured["params"]["checkMicroTopic"] == "true"
    assert captured["params"]["microTopicId"] == "m1"


def test_played_duration_does_not_hide_pending_job():
    api = ChaoxingAPI(_Client())
    pending = api._parse_attachment(
        {
            "jobid": "j1",
            "objectId": "o1",
            "job": True,
            "isPassed": False,
            "attDuration": 120,
            "playTime": 120000,
            "property": {"module": "insertvideo", "type": ".mp4"},
        },
        {},
        "c1",
        "cl1",
        "k1",
        "u1",
    )
    assert pending["has_job"] is True
    assert pending["filed"] is False

    legacy_done = api._parse_attachment(
        {
            "jobid": "j2",
            "objectId": "o2",
            "attDuration": 120,
            "playTime": 120000,
            "property": {"module": "insertvideo", "type": ".mp4"},
        },
        {},
        "c1",
        "cl1",
        "k2",
        "u1",
    )
    assert legacy_done["has_job"] is False
    assert legacy_done["filed"] is True
