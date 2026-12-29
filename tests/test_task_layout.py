# -*- coding: utf-8 -*-
"""区分“附件全在一页”和“顶部拆成多张卡片”的课程结构。"""

from types import SimpleNamespace

from app.engines.chaoxing_api import ChaoxingAPI


class _Client:
    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def cookies_dict(self):
        return {"_uid": "100", "fid": "1"}

    def get(self, _url, params=None):
        num = int((params or {}).get("num") or 0)
        self.calls.append(num)
        page = self.pages.get(num, {"attachments": [], "defaults": {}})
        if isinstance(page, str):
            return SimpleNamespace(ok=True, status=200, error="", text=page, json=None)
        return SimpleNamespace(
            ok=True, status=200, error="", text="",
            json=page,
        )


def _video(jobid, objectid):
    return {
        "job": True,
        "jobid": jobid,
        "otherInfo": "nodeId_k-cpi-c",
        "property": {
            "module": "insertvideo",
            "type": ".mp4",
            "name": f"{jobid}.mp4",
            "objectid": objectid,
        },
    }


def _doc(jobid, objectid):
    return {
        "job": True,
        "jobid": jobid,
        "otherInfo": "nodeId_k-cpi-c",
        "property": {
            "module": "insertdoc",
            "type": ".pdf",
            "name": f"{jobid}.pdf",
            "objectid": objectid,
        },
    }


def _image():
    return {
        "property": {
            "module": "insertimage",
            "objectid": "img",
        },
    }


def test_single_page_course_keeps_multiple_tasks_in_one_card():
    client = _Client({
        0: {
            "attachments": [_video("v1", "o1"), _video("v2", "o2")],
            "defaults": {"cardid": "card-a"},
        },
    })
    cards = ChaoxingAPI(client).get_cards("course", "class", "k")

    assert cards["layout"] == "single"
    assert cards["card_count"] == 1
    assert cards["cards"] == ["card-a"]
    assert [t["extra"]["card_num"] for t in cards["tasks"]] == [0, 0]
    assert all(t["extra"]["layout"] == "single" for t in cards["tasks"])
    assert cards["truncated"] is False
    assert cards["error"] == ""


def test_multi_card_course_assigns_each_task_to_its_own_card():
    client = _Client({
        0: {
            "attachments": [_image()],
            "defaults": {"cardid": "card-0"},
        },
        1: {
            "attachments": [_video("v1", "o1")],
            "defaults": {"cardid": "card-1"},
        },
        2: {
            "attachments": [_doc("d1", "o2")],
            "defaults": {"cardid": "card-2"},
        },
    })
    cards = ChaoxingAPI(client).get_cards("course", "class", "k")

    assert cards["layout"] == "multi"
    assert cards["card_count"] == 3
    assert cards["cards"] == ["card-0", "card-1", "card-2"]
    assert [(t["title"], t["extra"]["card_num"]) for t in cards["tasks"]] == [
        ("v1.mp4", 1),
        ("d1.pdf", 2),
    ]
    assert all(t["extra"]["layout"] == "multi" for t in cards["tasks"])
    assert cards["truncated"] is False
    assert cards["error"] == ""


def test_repeated_nonempty_page_is_still_marked_truncated():
    page = {
        "attachments": [_video("v1", "o1")],
        "defaults": {"cardid": "same-card"},
    }
    client = _Client({0: page, 1: page, 2: page})
    cards = ChaoxingAPI(client).get_cards("course", "class", "k")

    assert cards["truncated"] is True
    assert "重复卡片" in cards["error"]


def test_empty_marg_terminal_shell_is_not_marked_truncated():
    client = _Client({
        0: {
            "attachments": [_video("v1", "o1")],
            "defaults": {"cardid": "card-a"},
        },
        1: 'try { mArg = ""; mArg = $mArg; } catch (e) {}',
    })
    cards = ChaoxingAPI(client).get_cards("course", "class", "k")

    assert [t["job_id"] for t in cards["tasks"]] == ["v1"]
    assert cards["truncated"] is False
    assert cards["error"] == ""
    assert client.calls == [0, 1]
