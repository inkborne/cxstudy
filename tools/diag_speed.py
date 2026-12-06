# -*- coding: utf-8 -*-
"""诊断：对指定课程的某个视频，单发一条 isdrag=4 的上报，看服务端到底怎么回。

    set CX_DATA_DIR=dist\\data
    python tools/diag_speed.py [课程关键字] [chapter_ref]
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


def main() -> int:
    kw = sys.argv[1] if len(sys.argv) > 1 else "创新创业"
    acc = AccountRepo.list_all()[-1]
    session = AccountSession(acc)
    courses = [c for c in CourseRepo.list_for_account(acc["id"]) if kw in c["name"]]
    if not courses:
        print("没有匹配课程")
        return 1
    course = courses[0]
    tasks = [t for t in TaskRepo.list_for_course(course["id"]) if t["task_type"] == "video"]
    if not tasks:
        print("没有视频任务")
        return 1
    task = tasks[0]
    ex = task.get("extra") or {}
    if isinstance(ex, str):
        ex = json.loads(ex)
    dur = int(float(task.get("duration") or 0))
    print(f"课程={course['name']} clazz={course['clazz_id']} cpi={ex.get('cpi')}")
    print(f"任务={task['title'][:40]} object_id={task.get('object_id')}")
    print(f"job_id={task.get('job_id')} duration={dur}")

    meta = session.api.get_video_meta(str(task["object_id"]),
                                      str(course["course_id"]), str(course["clazz_id"]))
    print(f"meta: {meta}")
    dtoken = str(ex.get("dtoken") or meta.get("dtoken") or "")
    if meta.get("duration"):
        dur = int(float(meta["duration"]))
    print(f"用 dtoken={dtoken} duration={dur}")

    oi = str(ex.get("otherinfo") or "").split("&")[0]
    print(f"otherInfo={oi}")

    url = f"https://mooc1.chaoxing.com/mooc-ans/multimedia/log/a/{ex.get('cpi')}/{dtoken}"
    params = {
        "clazzId": str(course["clazz_id"]),
        "playingTime": dur,
        "duration": dur,
        "clipTime": f"0_{dur}",
        "objectId": str(task["object_id"]),
        "otherInfo": oi,
        "courseId": str(course["course_id"]),
        "jobid": str(task.get("job_id") or ""),
        "userid": session.uid,
        "isdrag": 4,
        "view": "pc",
        "enc": media_enc(course["clazz_id"], session.uid, task.get("job_id"),
                         task["object_id"], dur, dur),
        "rt": "0.9",
        "videoFaceCaptureEnc": str(ex.get("videoFaceCaptureEnc") or ""),
        "dtype": "Video",
        "_t": int(time.time() * 1000),
        "attDuration": dur,
        "attDurationEnc": str(ex.get("attDurationEnc") or ""),
        "courseEngineInfo": "false",
    }
    print("\nenc =", params["enc"])
    print("URL =", url)
    r = session.client.get(url, params=params,
                           headers={"Referer": "https://mooc1.chaoxing.com/ananas/modules/video/index.html"})
    print(f"\nHTTP {r.status}")
    body = (r.text or "")[:500]
    print("body:", body)
    try:
        print("json:", json.loads(body))
    except (ValueError, TypeError):
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
