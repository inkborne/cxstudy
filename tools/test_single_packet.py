# -*- coding: utf-8 -*-
"""实验：只发一条上报包（playingTime=duration, isdrag=4），看服务端认不认。

判据：attachment 的 playTime（毫秒）有没有涨到 attDuration 附近。
如果只发一条就能把 playTime 拉满 → 秒刷可以只发一次，风控风险大降。

    python tools/test_single_packet.py [标题关键词]
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402
from app.engines.media_report import media_enc  # noqa: E402


def read_att(s, c, kid: str, jobid: str) -> dict:
    """读服务端 attachment 的 playTime / isPassed。"""
    try:
        cards = s.api.get_cards(c["course_id"], c["clazz_id"], kid, num=0)
    except Exception:
        return {}
    for t in (cards.get("tasks") or []):
        if str(t.get("job_id")) == str(jobid):
            return {"play_ms": t.get("play_ms"), "filed": t.get("filed")}
    # 没解析到就退回原始
    import re
    from app.constants import MOOC1
    url = f"{MOOC1}/mooc-ans/knowledge/cards"
    params = {"clazzid": c["clazz_id"], "courseid": c["course_id"],
              "knowledgeid": kid, "num": "0", "ut": "s", "cpi": "509090398",
              "v": "2025-0424-1038-3", "mooc2": "1",
              "isMicroCourse": "false", "editorPreview": "0"}
    try:
        h = s.client.get(url, params=params).text
    except Exception:
        return {}
    m = re.search(r"mArg\s*=\s*(\{.*?\});", h, re.S)
    if not m:
        return {}
    data = json.loads(m.group(1))
    for att in (data.get("attachments") or []):
        if not isinstance(att, dict):
            continue
        if str(att.get("jobid")) != str(jobid):
            continue
        return {"play_ms": att.get("playTime"), "isPassed": att.get("isPassed")}
    return {}


def main() -> int:
    kw = sys.argv[1] if len(sys.argv) > 1 else ""
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"])
         if "可编程" in x["name"] and x["total_points"] == 113][0]

    vids = [t for t in TaskRepo.list_for_course(c["id"], pending_only=True)
            if t["task_type"] == "video"]
    if kw:
        hit = [t for t in vids if kw in (t.get("title") or "")]
        if hit:
            vids = hit
    if not vids:
        print("没有待完成视频")
        return 0
    t = vids[0]
    ex = t.get("extra") or {}
    kid = str(t["knowledge_id"])
    jobid = str(ex.get("workid") or t.get("job_id") or "")
    total = int(float(t.get("duration") or 0))
    oid = str(t.get("object_id") or "")
    cpi = str(ex.get("cpi") or "509090398")
    dtoken = str(ex.get("dtoken") or "")
    other = str(ex.get("otherinfo") or f"nodeId_{kid}").split("&")[0]

    print(f"视频: {t['title']}  {total}s")
    print(f"  jobid={jobid} dtoken={dtoken[:16]}…  cpi={cpi}\n")

    before = read_att(s, c, kid, jobid)
    print(f"发送前: playTime={before.get('play_ms')}ms  isPassed={before.get('isPassed') or before.get('filed')}")

    if not dtoken:
        print("缺 dtoken，无法拼上报 URL")
        return 1

    base = f"https://mooc1.chaoxing.com/mooc-ans/multimedia/log/a/{cpi}/{dtoken}"
    headers = {"Referer": "https://mooc1.chaoxing.com/ananas/modules/video/index.html"}
    pt = total
    params = {
        "clazzId": c["clazz_id"], "playingTime": pt, "duration": total,
        "clipTime": f"0_{total}", "objectId": oid, "otherInfo": other,
        "courseId": c["course_id"], "jobid": jobid, "userid": s.uid,
        "isdrag": 4, "view": "pc",
        "enc": media_enc(c["clazz_id"], s.uid, jobid, oid, pt, total),
        "rt": "0.9", "dtype": "Video", "_t": int(time.time() * 1000),
        "attDuration": total, "courseEngineInfo": "false",
    }
    print(f"\n只发 1 条：playingTime={pt} isdrag=4")
    r = s.client.get(base, params=params, headers=headers)
    print(f"  HTTP {r.status}  {(r.text or '').strip()[:140]}")

    for wait in (5, 10, 20):
        time.sleep(wait)
        after = read_att(s, c, kid, jobid)
        pm = after.get("play_ms")
        pct = (int(pm) / (total * 1000) * 100) if pm and total else 0
        print(f"  +{wait}s 后: playTime={pm}ms ({pct:.0f}%)  "
              f"isPassed={after.get('isPassed') or after.get('filed')}")
        if pct >= 85:
            print("  → ✅ 单包就把 playTime 拉满了，秒刷可以只发一条")
            return 0
    print("  → ❌ 单包没有拉满 playTime，必须分多条")
    return 0


if __name__ == "__main__":
    sys.exit(main())
