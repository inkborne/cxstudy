# -*- coding: utf-8 -*-
"""秒刷为何不生效：逐个排除 videojs_id / videoFaceCaptureEnc / attDurationEnc。

    set CX_DATA_DIR=dist\\data
    python tools/diag_speed2.py
"""

from __future__ import annotations

import json
import re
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

PLAYER = "https://mooc1.chaoxing.com/ananas/modules/video/index.html"


def main() -> int:
    acc = AccountRepo.list_all()[-1]
    s = AccountSession(acc)
    c = [x for x in CourseRepo.list_for_account(acc["id"]) if "创新创业" in x["name"]][0]
    t = [x for x in TaskRepo.list_for_course(c["id"]) if x["task_type"] == "video"][0]
    ex = t["extra"]
    dur = int(float(t.get("duration") or 471))
    oi = str(ex["otherinfo"]).split("&")[0]

    print("1) 先打开播放器页面，让服务端下发 videojs_id 之类的 cookie")
    r0 = s.client.get(PLAYER, headers={"Referer": f"https://mooc1.chaoxing.com/mycourse/studentstudy?chapterId={t['knowledge_id']}"})
    print("   player page:", r0.status, len(r0.text or ""), "B")
    cookies = s.cookies()
    for k in ("videojs_id", "xxtenc", "route"):
        print(f"   cookie {k} = {str(cookies.get(k))[:40]}")
    vid = str(cookies.get("videojs_id") or "")
    print("   videojs_id =", vid or "(仍没有)")

    # 2) 从 cards 里挖 videoFaceCaptureEnc / attDurationEnc
    print("\n2) 从 cards 里找 videoFaceCaptureEnc / attDurationEnc")
    cards = s.api.get_cards(c["course_id"], c["clazz_id"], t["knowledge_id"]) or {}
    blob = json.dumps(cards, ensure_ascii=False)
    face = att = ""
    m = re.search(r'"videoFaceCaptureEnc"\s*:\s*"([0-9a-f]{32})"', blob)
    if m:
        face = m.group(1)
    m2 = re.search(r'"attDurationEnc"\s*:\s*"([0-9a-f]{32})"', blob)
    if m2:
        att = m2.group(1)
    print("   videoFaceCaptureEnc =", face or "(无)")
    print("   attDurationEnc      =", att or "(无)")

    url = f"https://mooc1.chaoxing.com/mooc-ans/multimedia/log/a/{ex['cpi']}/{ex['dtoken']}"

    def send(label, **over):
        p = {
            "clazzId": str(c["clazz_id"]), "playingTime": dur, "duration": dur,
            "clipTime": f"0_{dur}", "objectId": str(t["object_id"]),
            "otherInfo": oi, "courseId": str(c["course_id"]),
            "jobid": str(t["job_id"]), "userid": s.uid, "isdrag": 4, "view": "pc",
            "enc": media_enc(c["clazz_id"], s.uid, t["job_id"], t["object_id"], dur, dur),
            "rt": "0.9", "dtype": "Video", "_t": int(time.time() * 1000),
            "attDuration": dur, "courseEngineInfo": "false",
        }
        p.update(over)
        r = s.client.get(url, params=p, headers={"Referer": PLAYER})
        print(f"   {label:32} -> {r.status} {(r.text or '')[:70]}")
        time.sleep(2)

    print("\n3) 各种组合")
    send("基础（无 face/att）")
    if face:
        send("+videoFaceCaptureEnc", videoFaceCaptureEnc=face)
    if att:
        send("+attDurationEnc", attDurationEnc=att)
    if face and att:
        send("+两个都有", videoFaceCaptureEnc=face, attDurationEnc=att)
    return 0


if __name__ == "__main__":
    sys.exit(main())
