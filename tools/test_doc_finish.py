# -*- coding: utf-8 -*-
"""验证 _finish_document_job：跑一个未完成的 PPT，看服务端是否记账。

    python tools/test_doc_finish.py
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
    bus.on(EV_LOG, lambda p: print(f"  [{p['level']}] {p['module']}: {p['message'][:170]}"))
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"])
         if "可编程" in x["name"] and x["total_points"] == 113][0]

    docs = [t for t in TaskRepo.list_for_course(c["id"], pending_only=True)
            if t["task_type"] == "document"]
    if not docs:
        print("没有待完成的文档")
        return 0
    target = docs[0]
    print(f"目标文档: {target['title']}  kid={target['knowledge_id']}\n")

    prog0 = s.api.get_server_progress(c["course_id"], c["clazz_id"])
    print(f"开始前进度: {prog0.get('done')}/{prog0.get('total')}")
    pend0 = (prog0.get("pending_by_kid") or {}).get(str(target["knowledge_id"]))
    print(f"  本章未完成数: {pend0!r}\n")

    cfg = ConfigRepo.load_all()
    from app.browser.mixed import mixed_executor_factory

    eng = StudyEngine(session=s, config=cfg, page_executor=mixed_executor_factory(s))
    t0 = time.time()
    ok, err = eng.run_task(target, c)
    print(f"\n=== run_task ok={ok} err={err!r} 用时={time.time()-t0:.0f}s")

    time.sleep(6)
    prog1 = s.api.get_server_progress(c["course_id"], c["clazz_id"])
    print(f"结束进度: {prog1.get('done')}/{prog1.get('total')}")
    pend1 = (prog1.get("pending_by_kid") or {}).get(str(target["knowledge_id"]))
    print(f"  本章未完成数: {pend1!r}")
    if isinstance(pend0, int) and isinstance(pend1, int):
        print(f"  变化: {pend0} -> {pend1} {'✓ 完成' if pend1 < pend0 else '✗ 没记账'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
