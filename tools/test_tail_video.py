# -*- coding: utf-8 -*-
"""验证拖尾方案：找一个未完成的视频，跑完整链路，看服务端 isPassed 是否变 true。

    python tools/test_tail_video.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.core.bus import EV_LOG, bus  # noqa: E402
from app.core.repo import AccountRepo, ConfigRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402
from app.engines.study import StudyEngine  # noqa: E402


def main() -> int:
    bus.on(EV_LOG, lambda p: print(f"  [{p['level']}] {p['module']}: {p['message'][:150]}"))
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"]) if "创新创业" in x["name"]][0]

    # 找服务端还没完成的视频
    target = None
    seen = set()
    for t in TaskRepo.list_for_course(c["id"], pending_only=True):
        if t["task_type"] != "video":
            continue
        kid = str(t.get("knowledge_id") or "")
        if kid in seen:
            continue
        seen.add(kid)
        cards = s.api.get_cards(c["course_id"], c["clazz_id"], kid, num=0)
        filed = {str(x.get("job_id") or "") for x in (cards.get("tasks") or [])
                 if x.get("filed")}
        if str(t.get("job_id") or "") not in filed:
            target = t
            break
    if not target:
        print("没有未完成的视频了")
        return 0

    print(f"目标视频: {target['title']}  {int(float(target.get('duration') or 0))}s")
    print(f"  knowledge_id={target['knowledge_id']} job_id={target['job_id']}\n")

    cfg = ConfigRepo.load_all()
    from app.browser.mixed import mixed_executor_factory

    eng = StudyEngine(session=s, config=cfg, page_executor=mixed_executor_factory(s))
    t0 = time.time()
    ok, err = eng.run_task(target, c)
    print(f"\n=== run_task ok={ok} err={err!r} 用时={time.time()-t0:.0f}s")

    time.sleep(4)
    cards = s.api.get_cards(c["course_id"], c["clazz_id"],
                            str(target["knowledge_id"]), num=0)
    for x in (cards.get("tasks") or []):
        mark = " <<<" if str(x.get("job_id")) == str(target["job_id"]) else ""
        print(f"  {x['task_type']:9} {x['title'][:32]:34} filed={x.get('filed')}{mark}")
    prog = s.api.get_server_progress(c["course_id"], c["clazz_id"])
    print(f"服务端进度: {prog.get('done')}/{prog.get('total')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
