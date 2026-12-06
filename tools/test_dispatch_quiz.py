# -*- coding: utf-8 -*-
"""直接调 StudyEngine.run_task 跑一个测验任务，验证 _dispatch 是否走到 _do_quiz。"""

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
    bus.on(EV_LOG, lambda p: print(f"   [{p['level']}] {p['module']}: {p['message'][:190]}",
                                   flush=True))
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"]) if "创新创业" in x["name"]][0]
    qs = [t for t in TaskRepo.list_for_course(c["id"], pending_only=True)
          if t["task_type"] == "quiz"]
    if not qs:
        print("没有待完成的测验（可能都做完了）")
        return 1
    # 挑还没提交过的：项目三起
    t = qs[min(2, len(qs) - 1)]
    print(f"选测验: {t['title']} kid={t['knowledge_id']} status={t['status']}")
    print(f"AI key: {(ConfigRepo.get('answer.ai_key') or '(空)')[:12]}")
    print()

    cfg = ConfigRepo.load_all()
    from app.browser.mixed import mixed_executor_factory
    from app.scheduler.scheduler import Scheduler  # noqa: F401  (只为类型参考)

    engine = StudyEngine(
        session=s,
        config=cfg,
        page_executor=mixed_executor_factory(s),
    )
    t0 = time.time()
    ok, err = engine.run_task(t, c)
    print(f"\n=== run_task ok={ok} err={err!r} 用时={time.time()-t0:.0f}s")
    time.sleep(2)
    prog = s.api.get_server_progress(c["course_id"], c["clazz_id"])
    print(f"服务端进度: {prog.get('done')}/{prog.get('total')}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
