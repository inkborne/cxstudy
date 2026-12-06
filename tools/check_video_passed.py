# -*- coding: utf-8 -*-
"""查所有 pending 视频在服务端的真实状态（playTime / isPassed），
用来判断单包秒刷到底有没有生效过。

不发送任何上报，只读。
"""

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
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402


def cards_attachments(s, c, kid: str) -> list[dict]:
    url = f"{MOOC1}/mooc-ans/knowledge/cards"
    params = {
        "clazzid": c["clazz_id"], "courseid": c["course_id"], "knowledgeid": kid,
        "num": "0", "ut": "s", "cpi": c.get("cpi") or "509090398",
        "v": "2025-0424-1038-3", "mooc2": "1",
        "isMicroCourse": "false", "editorPreview": "0",
    }
    try:
        h = s.client.get(url, params=params).text
    except Exception:
        return []
    m = re.search(r"mArg\s*=\s*(\{.*?\});", h, re.S)
    if not m:
        return []
    try:
        return json.loads(m.group(1)).get("attachments") or []
    except ValueError:
        return []


def main() -> int:
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    print(f"账号: {a.get('name')} uid={a.get('uid')}\n")
    cs = [x for x in CourseRepo.list_for_account(a["id"])
          if "可编程" in x["name"] and x["total_points"] == 113]
    if not cs:
        print("没找到那门课")
        return 1
    c = cs[0]

    vids = [t for t in TaskRepo.list_for_course(c["id"], pending_only=True)
            if t["task_type"] == "video"]
    print(f"本地 pending 视频 {len(vids)} 个，逐个查服务端真实状态：\n")
    print(f"{'标题':40} {'时长':>5} {'playTime':>10} {'百分比':>7} {'isPassed':>9} {'play_ms字段'}")
    print("-" * 92)

    by_kid: dict[str, list[dict]] = {}
    for t in vids:
        kid = str(t["knowledge_id"])
        if kid not in by_kid:
            by_kid[kid] = cards_attachments(s, c, kid)
        jobid = str((t.get("extra") or {}).get("workid") or t.get("job_id") or "")
        found = None
        for att in by_kid[kid]:
            if isinstance(att, dict) and str(att.get("jobid")) == jobid:
                found = att
                break
        dur = int(float(t.get("duration") or 0))
        if not found:
            print(f"{(t['title'] or '')[:38]:40} {dur:>5} {'(卡片里没有)':>10}")
            continue
        pm = found.get("playTime")
        passed = found.get("isPassed")
        pct = ""
        if pm and dur:
            try:
                pct = f"{int(pm) / (dur * 1000) * 100:.0f}%"
            except (TypeError, ValueError):
                pct = "?"
        print(f"{(t['title'] or '')[:38]:40} {dur:>5} {str(pm):>10} {pct:>7} "
              f"{str(passed):>9} {found.get('play_ms')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
