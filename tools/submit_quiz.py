# -*- coding: utf-8 -*-
"""真提交一个测验（不可逆）。注意：一个作业只能提交一次。

    set CX_DATA_DIR=dist\\data
    python tools/submit_quiz.py 1236000501
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.core.bus import EV_LOG, bus  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402
from app.engines.quiz import QuizSolver  # noqa: E402


def main() -> int:
    kid = sys.argv[1] if len(sys.argv) > 1 else ""
    bus.on(EV_LOG, lambda p: print(f"   [{p['level']}] {p['module']}: {p['message'][:200]}",
                                   flush=True))
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"]) if "创新创业" in x["name"]][0]
    qs = [t for t in TaskRepo.list_for_course(c["id"]) if t["task_type"] == "quiz"]
    if kid:
        qs = [t for t in qs if str(t["knowledge_id"]) == kid] or qs
    t = qs[0]
    print(f"提交测验 = {t['title']} kid={t['knowledge_id']}\n")

    solver = QuizSolver(s, a["id"])
    result = solver.solve(c, t)
    print("\n=== 结果 ===")
    print(json.dumps(result, ensure_ascii=False, indent=1))

    import time

    time.sleep(3)
    prog = s.api.get_server_progress(c["course_id"], c["clazz_id"])
    print(f"服务端进度: {prog.get('done')}/{prog.get('total')}")
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
