# -*- coding: utf-8 -*-
"""0.0.74 秒刷端到端实测：走完整 StudyEngine.run_task，验证是否被改坏。

选一门还有待刷视频的课程，挑一个服务端 playTime 为空的全新视频，
前后对比 playTime / isPassed / 课程进度。

    python tools/e2e_video_speed74.py [标题关键词]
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

from app.constants import MOOC1  # noqa: E402
from app.core.bus import EV_LOG, bus  # noqa: E402
from app.core.repo import AccountRepo, ConfigRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402
from app.engines.study import StudyEngine  # noqa: E402


def att_state(s, c, kid: str, jobid: str) -> dict:
    url = f"{MOOC1}/mooc-ans/knowledge/cards"
    params = {"clazzid": c["clazz_id"], "courseid": c["course_id"], "knowledgeid": kid,
              "num": "0", "ut": "s", "cpi": c.get("cpi") or "",
              "v": "2025-0424-1038-3", "mooc2": "1",
              "isMicroCourse": "false", "editorPreview": "0"}
    try:
        h = s.client.get(url, params=params).text
    except Exception:
        return {}
    m = re.search(r"mArg\s*=\s*(\{.*?\});", h, re.S)
    if not m:
        return {}
    try:
        atts = json.loads(m.group(1)).get("attachments") or []
    except ValueError:
        return {}
    for a in atts:
        if isinstance(a, dict) and str(a.get("jobid")) in (
                str(jobid), str(jobid).replace("work-", "")):
            return {"play_ms": a.get("playTime"), "isPassed": a.get("isPassed"),
                    "hasJob": a.get("hasJob")}
    return {}


def main() -> int:
    kw = sys.argv[1] if len(sys.argv) > 1 else ""
    bus.on(EV_LOG, lambda p: print(f"  [{p['level']}] {p['module']}: {p['message'][:150]}"))

    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    print(f"账号 uid={a.get('uid')}  DB={paths.DB_PATH}")
    print("配置：")
    for k in ("study.speed_mode", "speed.single_packet",
              "speed.heartbeat_fallback", "study.speed_fallback_page"):
        print(f"  {k} = {ConfigRepo.get(k, '?')!r}")

    cs = [x for x in CourseRepo.list_for_account(a["id"]) if "可编程" in (x["name"] or "")]
    best = None
    for c in cs:
        vids = [t for t in TaskRepo.list_for_course(c["id"], pending_only=True)
                if t["task_type"] == "video"]
        if vids and (best is None or len(vids) > best[0]):
            best = (len(vids), c, vids)
    if not best:
        print("\n没有待刷视频了")
        return 0
    _, c, vids = best
    print(f"\n课程 id={c['id']} course={c['course_id']} clazz={c['clazz_id']}，"
          f"待刷视频 {len(vids)} 个")

    # 优先挑 playTime 为空的
    target = None
    for t in vids:
        if kw and kw not in (t.get("title") or ""):
            continue
        jobid = str((t.get("extra") or {}).get("workid") or t.get("job_id") or "")
        st = att_state(s, c, str(t["knowledge_id"]), jobid)
        if st.get("play_ms") in (None, 0) or kw:
            target = t
            break
    target = target or vids[0]

    ex = target.get("extra") or {}
    jobid = str(ex.get("workid") or target.get("job_id") or "")
    kid = str(target["knowledge_id"])
    dur = int(float(target.get("duration") or 0))
    print(f"\n目标视频: {target['title']}  {dur}s  jobid={jobid}")
    before = att_state(s, c, kid, jobid)
    print(f"  发送前: playTime={before.get('play_ms')} isPassed={before.get('isPassed')} "
          f"hasJob={before.get('hasJob')}")
    prog0 = s.api.get_server_progress(c["course_id"], c["clazz_id"])
    print(f"  课程进度: {prog0.get('done')}/{prog0.get('total')}\n")

    from app.browser.mixed import mixed_executor_factory

    cfg = ConfigRepo.load_all()
    eng = StudyEngine(session=s, config=cfg, page_executor=mixed_executor_factory(s))
    t0 = time.time()
    ok, err = eng.run_task(target, c)
    print(f"\n=== run_task ok={ok} err={err!r} 用时={time.time()-t0:.1f}s")

    time.sleep(6)
    after = att_state(s, c, kid, jobid)
    pm = after.get("play_ms")
    pct = f"{int(pm) / (dur * 1000) * 100:.0f}%" if pm and dur else "-"
    print(f"  发送后: playTime={pm} ({pct}) isPassed={after.get('isPassed')}")
    prog1 = s.api.get_server_progress(c["course_id"], c["clazz_id"])
    print(f"  课程进度: {prog0.get('done')} → {prog1.get('done')}/{prog1.get('total')}")
    print("\n  " + ("✅ 秒刷成功" if after.get("isPassed") else "❌ 未通过"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
