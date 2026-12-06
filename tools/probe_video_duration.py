# -*- coding: utf-8 -*-
"""取视频时长：试 ananas/modules/video 页面与 status 接口。"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.constants import MOOC1  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402
from app.engines.chaoxing_api import ChaoxingAPI  # noqa: E402


def main() -> int:
    acc = AccountRepo.list_all()[0]
    course = CourseRepo.list_for_account(acc["id"])[0]
    session = AccountSession(acc)
    api = session.api
    cid, clazz, cpi = course["course_id"], course["clazz_id"], course.get("cpi") or ""
    nodes = api.get_chapter_tree(cid, clazz, cpi)
    node = nodes[1]

    res = api.client.get(f"{MOOC1}/mooc-ans/knowledge/cards", params={
        "clazzid": clazz, "courseid": cid, "knowledgeid": node["knowledge_id"],
        "num": 0, "ut": "s", "cpi": cpi, "mooc2": "1",
        "isMicroCourse": "false", "editorPreview": "0"})
    marg = ChaoxingAPI.extract_marg(res.text or "") or {}
    att = (marg.get("attachments") or [{}])[0]
    prop = att.get("property") or {}
    objid = prop.get("objectid")
    jobid = att.get("jobid")
    other = att.get("otherInfo")
    print(f"objectid={objid}\njobid={jobid}\notherInfo={other}")

    candidates = [
        ("video_page", f"{MOOC1}/ananas/modules/video/index.html", {
            "objectid": objid, "jobid": jobid, "clazzid": clazz, "courseid": cid,
            "knowledgeid": node["knowledge_id"], "cpi": cpi, "otherInfo": other,
        }),
        ("status_k", f"{MOOC1}/ananas/status/{objid}", {"k": api.fid(), "flag": "normal"}),
        ("status_plain", f"{MOOC1}/ananas/status/{objid}", {}),
    ]
    for label, url, params in candidates:
        r = api.client.get(url, params=params, headers={
            "Referer": f"{MOOC1}/mooc-ans/knowledge/cards?clazzid={clazz}&courseid={cid}",
        })
        body = r.text or ""
        print(f"\n[{label}] status={r.status} len={len(body)}")
        for kw in ("duration", "时长", "videoDuration", "mArg", "videoInfo"):
            if kw in body:
                i = body.find(kw)
                print(f"   {kw}: …{re.sub(chr(10), ' ', body[max(0, i - 100):i + 220])}…")
        if body.strip().startswith("{"):
            try:
                print("   json:", json.dumps(json.loads(body), ensure_ascii=False)[:400])
            except ValueError:
                pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
