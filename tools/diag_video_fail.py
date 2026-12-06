# -*- coding: utf-8 -*-
"""诊断某个视频秒刷全失败的原因（对比成功案例的各字段）。"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core import db  # noqa: E402

db.init_db()

from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402
from app.engines.media_report import media_enc  # noqa: E402


def main() -> int:
    kw = sys.argv[1] if len(sys.argv) > 1 else "人类创新史"
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"]) if "创新创业" in x["name"]][0]
    tasks = [t for t in TaskRepo.list_for_course(c["id"]) if t["task_type"] == "video"]
    hits = [t for t in tasks if kw in (t.get("title") or "")]
    if not hits:
        print(f"没找到含「{kw}」的视频任务，现有：")
        for t in tasks[:8]:
            print("  ", t["title"][:36], t.get("duration"))
        return 1
    t = hits[0]
    ex = t.get("extra") or {}
    if isinstance(ex, str):
        ex = json.loads(ex)

    print(f"任务: {t['title'][:50]}")
    print(f"  object_id={t.get('object_id')}")
    print(f"  job_id={t.get('job_id')}")
    print(f"  duration={t.get('duration')}")
    print(f"  status={t.get('status')} attempts={t.get('attempts')}")
    print(f"  extra.dtoken={ex.get('dtoken')}")
    print(f"  extra.cpi={ex.get('cpi')}")
    print(f"  extra.otherinfo={str(ex.get('otherinfo'))[:120]}")
    print(f"  extra.video_length={ex.get('video_length')}")

    dur = int(float(t.get("duration") or 0))
    meta = s.api.get_video_meta(str(t["object_id"]), str(c["course_id"]), str(c["clazz_id"]))
    print(f"\n  meta={meta}")

    dtoken = str(ex.get("dtoken") or meta.get("dtoken") or "")
    oi = str(ex.get("otherinfo") or "").split("&")[0]
    url = f"https://mooc1.chaoxing.com/mooc-ans/multimedia/log/a/{ex.get('cpi')}/{dtoken}"
    print(f"\n  上报 URL: {url}")

    for pt in (dur, dur - 5, 30):
        enc = media_enc(c["clazz_id"], s.uid, t.get("job_id"), t["object_id"], pt, dur)
        params = {
            "clazzId": str(c["clazz_id"]), "playingTime": pt, "duration": dur,
            "clipTime": f"0_{dur}", "objectId": str(t["object_id"]),
            "otherInfo": oi, "courseId": str(c["course_id"]),
            "jobid": str(t.get("job_id") or ""), "userid": s.uid, "isdrag": 4,
            "view": "pc", "enc": enc, "rt": "0.9", "dtype": "Video",
            "_t": int(time.time() * 1000), "attDuration": dur,
            "courseEngineInfo": "false",
        }
        r = s.client.get(url, params=params,
                         headers={"Referer": "https://mooc1.chaoxing.com/ananas/modules/video/index.html"})
        print(f"  pt={pt:4} -> {r.status} {(r.text or '')[:110]}")
        time.sleep(1.5)
    return 0


if __name__ == "__main__":
    sys.exit(main())
