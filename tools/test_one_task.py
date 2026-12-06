# -*- coding: utf-8 -*-
"""验证单个任务点（PPT 滚动 / 视频播放）能不能让服务端记账。

    set CX_DATA_DIR=dist\\data
    python tools/test_one_task.py [document|video] [账号序号] [课程关键字]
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

from app.browser.cdp_runner import cdp_executor_factory, close_all  # noqa: E402
from app.core.bus import EV_LOG, EV_TASK, bus  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402


def main() -> int:
    ttype = sys.argv[1] if len(sys.argv) > 1 else "document"
    acc_idx = int(sys.argv[2]) if len(sys.argv) > 2 else -1
    keyword = sys.argv[3] if len(sys.argv) > 3 else "可编程"

    bus.on(EV_LOG, lambda p: print(f"   [{p['level']}] {p['module']}: {p['message'][:150]}",
                                   flush=True))

    accounts = AccountRepo.list_all()
    print("账号:", [(a["id"], a["uid"], a.get("remark")) for a in accounts])
    acc = accounts[acc_idx]
    session = AccountSession(acc)
    courses = [c for c in CourseRepo.list_for_account(acc["id"]) if keyword in c["name"]]
    if not courses:
        print("no course")
        return 1
    course = courses[0]
    tasks = [t for t in TaskRepo.list_for_course(course["id"]) if t["task_type"] == ttype]
    print(f"account={acc['uid']} course={course['name']} "
          f"clazz={course['clazz_id']} {ttype}任务={len(tasks)}")
    if not tasks:
        return 1

    # 优先挑一个「服务端确实待完成」的章节，避免拿已完成的任务点做验证
    before = session.api.get_server_progress(course["course_id"], course["clazz_id"])
    print(f"服务端进度（执行前）: {before.get('done')}/{before.get('total')}")
    pending = before.get("pending_by_kid") or {}

    # 可选：指定 chapter_ref（用 find_single.py 找单任务点章节）
    want_ch = int(sys.argv[4]) if len(sys.argv) > 4 else 0
    if want_ch:
        scoped = [t for t in tasks if t.get("chapter_ref") == want_ch]
        if scoped:
            tasks = scoped
            print(f"限定章节 chapter_ref={want_ch}，含 {len(tasks)} 个任务")

    cand = [t for t in tasks if pending.get(str(t["knowledge_id"] or ""), 0) > 0]
    print(f"待完成章节里的 {ttype} 任务: {len(cand)} 个")
    task = (cand or tasks)[0]
    if cand:
        print(f"选中未完成任务点：{task['title'][:40]} "
              f"(kid={task['knowledge_id']} 待完成={pending.get(str(task['knowledge_id']), '?')})")

    executor = cdp_executor_factory(session)
    t0 = time.time()
    ok = executor(course, task)
    print(f"\n=== 任务结果 ok={ok} 用时={time.time()-t0:.0f}s · {task['title'][:34]}")

    time.sleep(5)
    after = session.api.get_server_progress(course["course_id"], course["clazz_id"])
    print(f"服务端进度（执行后）: {after.get('done')}/{after.get('total')}")
    b, a = before.get("done"), after.get("done")
    if isinstance(a, int) and isinstance(b, int) and a > b:
        print(f">>> 记账成功：{b} -> {a}")
    else:
        print(">>> 服务端没变")
    close_all()
    return 0


if __name__ == "__main__":
    sys.exit(main())
