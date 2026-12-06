# -*- coding: utf-8 -*-
"""补全视频时长与测验 workid：dump 完整 attachment + 试 ananas/status。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.constants import API, MOOC1  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402
from app.engines.chaoxing_api import ChaoxingAPI  # noqa: E402

FIELDS = ("objectid", "jobid", "duration", "name", "title", "size", "mid",
          "type", "module", "workid", "enc", "jtoken", "otherInfo", "aid")


def main() -> int:
    acc = AccountRepo.list_all()[0]
    course = CourseRepo.list_for_account(acc["id"])[0]
    session = AccountSession(acc)
    api = session.api
    cid, clazz, cpi = course["course_id"], course["clazz_id"], course.get("cpi") or ""
    nodes = api.get_chapter_tree(cid, clazz, cpi)

    for idx in (1, 3):
        node = nodes[idx]
        print(f"\n=== node {node['name'][:40]} kid={node['knowledge_id']}")
        res = api.client.get(f"{MOOC1}/mooc-ans/knowledge/cards", params={
            "clazzid": clazz, "courseid": cid, "knowledgeid": node["knowledge_id"],
            "num": 0, "ut": "s", "cpi": cpi, "mooc2": "1",
            "isMicroCourse": "false", "editorPreview": "0", "v": "2025-0424-1038-3"})
        data = ChaoxingAPI.extract_marg(res.text or "")
        if not data:
            print("  no mArg")
            continue
        for att in data.get("attachments") or []:
            flat = {k: att.get(k) for k in FIELDS if att.get(k) is not None}
            prop = att.get("property") or {}
            flat.update({f"prop.{k}": prop.get(k) for k in FIELDS if prop.get(k) is not None})
            print("  ", json.dumps(flat, ensure_ascii=False)[:800])

        # 视频：试 ananas/status 拿真实时长
        objid = None
        for att in data.get("attachments") or []:
            if (att.get("property") or {}).get("objectid"):
                objid = att["property"]["objectid"]
                break
        if objid:
            for url in (f"{MOOC1}/ananas/status/{objid}",
                        f"https://mooc1.chaoxing.com/ananas/status/{objid}"):
                r = session.api.client.get(url, params={"k": api.fid(), "flag": "normal"})
                print(f"  status[{url.split('/')[-1][:12]}] -> {r.status} {r.text[:300]}")
                break
    return 0


if __name__ == "__main__":
    sys.exit(main())
