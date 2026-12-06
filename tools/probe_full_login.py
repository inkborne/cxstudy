# -*- coding: utf-8 -*-
"""端到端链路探测：账号密码登录 → 入库 → 课程同步 → 章节点校验。

    python tools/probe_full_login.py <手机号> <密码> [临时数据目录]

只写本地 SQLite，不修改任何服务端状态。
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

if len(sys.argv) >= 4:
    os.environ["CX_DATA_DIR"] = sys.argv[3]
else:
    os.environ["CX_DATA_DIR"] = tempfile.mkdtemp(prefix="cxprobe_")

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.core.repo import AccountRepo, ChapterRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import account_manager  # noqa: E402
from app.engines.course import CourseSync  # noqa: E402


def main() -> int:
    if len(sys.argv) < 3:
        print("usage: probe_full_login.py <phone> <password> [data_dir]")
        return 2
    print(f"data dir: {paths.DATA_DIR}")
    phone, password = sys.argv[1], sys.argv[2]

    t0 = time.time()
    res = account_manager.login_with_password(phone, password)
    print(f"[1] login ok={res['ok']} msg={res['message']} ({time.time() - t0:.1f}s)")
    if not res["ok"]:
        return 1
    session = res["session"]
    print(f"    account_id={session.account_id} uid={session.uid} "
          f"verify={res.get('verify')} name={(session.record.get('extra') or {}).get('name')}")

    t1 = time.time()
    stat = CourseSync(session).sync_all()
    print(f"[2] sync: {stat} ({time.time() - t1:.1f}s)")

    courses = CourseRepo.list_for_account(session.account_id)
    print(f"[3] courses: {len(courses)}")
    for c in courses:
        counts = TaskRepo.counts(c["id"])
        print(f"    - {c['name']} | status={c['status']} tasks={counts['total']} "
              f"done={counts['done']} clazz={c['clazz_id']}")
        chapters = ChapterRepo.list_for_course(c["id"])
        if chapters:
            ch = chapters[0]
            print(f"      first chapter: {ch['name']} (knowledge={ch['knowledge_id']})")
            tasks = TaskRepo.list_for_course(c["id"])[:3]
            for t in tasks:
                print(f"        · [{t['task_type']}] {t['title'][:40]} dur={t['duration']}")
    print(f"[4] total elapsed {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
