# -*- coding: utf-8 -*-
"""端到端验证：0.0.54 的 StudyEngine.run_task 走秒刷能不能真把视频刷完成。

选一个服务端 playTime 为空的视频，跑完整 run_task 链路（含 _dispatch 分派），
前后对比 playTime / isPassed / 课程进度。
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
              "num": "0", "ut": "s", "cpi": c.get("cpi") or "509090398",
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
        if isinstance(a, dict) and str(a.get("jobid")) == str(jobid):
            return {"play_ms": a.get("playTime"), "isPassed": a.get("isPassed")}
    return {}


def main() -> int:
    bus.on(EV_LOG, lambda p: print(f"  [{p['level']}] {p['module']}: {p['message'][:150]}"))

    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"])
         if "可编程" in x["name"] and x["total_points"] == 113][0]

    print("配置：")
    for k in ("study.speed_mode", "speed.single_packet", "study.video_speed"):
        print(f"  {k} = {ConfigRepo.get(k, '?')!r}")

    vids = [t for t in TaskRepo.list_for_course(c["id"], pending_only=True)
            if t["task_type"] == "video"]
    if not vids:
        print("没有待完成视频")
        return 0
    # 优先挑 playTime 为空的
    target = vids[0]
    for t in vids:
        st = att_state(s, c, str(t["knowledge_id"]),
                       str((t.get("extra") or {}).get("workid") or t.get("job_id") or ""))
        if st.get("play_ms") in (None, 0):
            target = t
            break
    ex = target.get("extra") or {}
    jobid = str(ex.get("workid") or target.get("job_id") or "")
    kid = str(target["knowledge_id"])
    dur = int(float(target.get("duration") or 0))

    print(f"\n目标视频: {target['title']}  {dur}s")
    before = att_state(s, c, kid, jobid)
    print(f"  发送前: playTime={before.get('play_ms')}ms isPassed={before.get('isPassed')}")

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
    pm, dur_ms = after.get("play_ms"), dur * 1000
    pct = f"{int(pm) / dur_ms * 100:.0f}%" if pm and dur_ms else "?"
    print(f"  发送后: playTime={pm}ms ({pct}) isPassed={after.get('isPassed')}")
    prog1 = s.api.get_server_progress(c["course_id"], c["clazz_id"])
    print(f"  课程进度: {prog0.get('done')} → {prog1.get('done')}/{prog1.get('total')}")
    verdict = "✅ 秒刷成功" if after.get("isPassed") else "❌ 未通过"
    print(f"\n  {verdict}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
