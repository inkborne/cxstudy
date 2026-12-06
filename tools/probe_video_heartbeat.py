# -*- coding: utf-8 -*-
"""按播放器抓包顺序发送视频心跳，用于验证服务端是否接受压缩时序。"""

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
    task_id = int(sys.argv[1]) if len(sys.argv) > 1 else 1790
    mode = sys.argv[2] if len(sys.argv) > 2 else "full"
    account = AccountRepo.get(3)
    session = AccountSession(account)
    task = TaskRepo.get(task_id)
    course = CourseRepo.get(int(task["course_ref"]))
    extra = task.get("extra") or {}
    target_duration = int(float(task.get("duration") or 0))
    if target_duration <= 0:
        target_duration = int(float(extra.get("duration") or 0))

    cards = session.api.get_cards(
        course["course_id"], course["clazz_id"], task["knowledge_id"],
        num=0, cpi=course.get("cpi") or "")
    remote = next((x for x in (cards.get("tasks") or [])
                   if str(x.get("job_id")) == str(task.get("job_id"))), {})
    fresh = remote.get("extra") or {}
    object_id = str(task.get("object_id") or "")
    job_id = str(task.get("job_id") or "")
    dtoken = str(extra.get("dtoken") or "")
    face = str(fresh.get("videoFaceCaptureEnc") or
               extra.get("videoFaceCaptureEnc") or "")
    other = str(fresh.get("otherinfo") or extra.get("otherinfo") or
                f"nodeId_{task['knowledge_id']}")
    other = other.split("&", 1)[0]
    cpi = str(course.get("cpi") or extra.get("cpi") or "")
    base = f"https://mooc1.chaoxing.com/mooc-ans/multimedia/log/a/{cpi}/{dtoken}"
    points = [0, 1, 1, 61, 111, 111, 112, 112, 179, 239, 300, 360, 392,
              max(1, target_duration)]
    drags = [3, 2, 3, 0, 2, 3, 2, 3, 0, 0, 0, 0, 0, 4]
    if target_duration != 392:
        points = [min(target_duration, max(0, round(p * target_duration / 392)))
                  for p in points]
        points[-1] = target_duration
    if mode == "minimal":
        points = [0, target_duration]
        drags = [3, 4]
    elif mode == "three":
        points = [0, target_duration, target_duration]
        drags = [3, 0, 4]
    elif mode == "drag":
        tail = max(0, target_duration - 4)
        points = [0, tail, f"0-{tail}", target_duration]
        drags = [3, 2, 1, 4]
    elif mode == "range":
        points = [f"0-{target_duration}"]
        drags = [1]
    elif mode == "end2":
        points = [target_duration]
        drags = [2]
    elif mode == "end0":
        points = [target_duration]
        drags = [0]

    print(f"task={task['title']} duration={target_duration} face={bool(face)}")
    for i, (pt, drag) in enumerate(zip(points, drags)):
        ts = int((time.time() - (len(points) - i) * 60) * 1000)
        params = {
            "clazzId": course["clazz_id"], "playingTime": pt,
            "duration": target_duration, "clipTime": f"0_{target_duration}",
            "objectId": object_id, "otherInfo": other,
            "courseId": course["course_id"], "jobid": job_id,
            "userid": session.uid, "isdrag": drag, "view": "pc",
            # Range packets such as ``5-613`` use the range end for signing.
            "enc": media_enc(
                course["clazz_id"], session.uid, job_id, object_id,
                str(pt).split("-")[-1], target_duration),
            "rt": "0.9", "videoFaceCaptureEnc": face, "dtype": "Video",
            "_t": ts, "attDuration": target_duration,
            "attDurationEnc": str(fresh.get("attDurationEnc") or
                                  extra.get("attDurationEnc") or ""),
            "courseEngineInfo": "false",
        }
        r = session.client.get(
            base, params=params,
            headers={"Referer": "https://mooc1.chaoxing.com/ananas/modules/video/index.html"})
        print(i + 1, pt, drag, r.status, (r.text or "")[:180], flush=True)
        time.sleep(0.15)
    time.sleep(5)
    cards = session.api.get_cards(
        course["course_id"], course["clazz_id"], task["knowledge_id"],
        num=0, cpi=course.get("cpi") or "")
    print("cards", [(x.get("title"), x.get("filed"), x.get("play_ms"),
                     x.get("has_job")) for x in cards.get("tasks", [])])
    p = session.api.get_server_progress(course["course_id"], course["clazz_id"])
    print("server", p.get("done"), p.get("total"),
          (p.get("pending_by_kid") or {}).get(task["knowledge_id"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
