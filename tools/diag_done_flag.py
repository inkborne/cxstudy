# -*- coding: utf-8 -*-
"""查已提交的作业（2.2测试更新）在 attachment 里用什么字段标记「已完成」。"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.constants import MOOC1  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

JOB_DONE = "f29e584e3b624efcb999ff75df17005d"    # 2.2测试更新（用户已做 100 分）
JOB_TODO = "484427d4db3d4bf1af38f61913cf18c0"    # 任务1.2（程序刚提交）


def main() -> int:
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"])
         if "可编程" in x["name"] and x["total_points"] == 113][0]

    url = f"{MOOC1}/mooc-ans/knowledge/cards"
    params = {
        "clazzid": c["clazz_id"], "courseid": c["course_id"],
        "knowledgeid": "1238162863", "num": "0", "ut": "s",
        "cpi": "509090398", "v": "2025-0424-1038-3",
        "mooc2": "1", "isMicroCourse": "false", "editorPreview": "0",
    }
    r = s.client.get(url, params=params)
    h = r.text
    print(f"cards HTTP {r.status}  {len(h)} 字节\n")

    for tag, job in (("已提交(2.2测试更新)", JOB_DONE), ("刚提交(任务1.2)", JOB_TODO)):
        i = h.find(job)
        print(f"=== {tag}  位置={i} ===")
        if i < 0:
            print("  没找到\n")
            continue
        seg = h[max(0, i - 700):i + 900]
        seg = re.sub(r"\s+", " ", seg)
        print("  ", seg[:1100])
        print()

    # 解析出 data 属性里的完整 JSON
    print("=== 两个作业的 data JSON ===")
    for m in re.finditer(r'data="(\{[^"]*workid[^"]*\})"', h):
        raw = m.group(1).replace("&quot;", '"').replace("&amp;", "&")
        try:
            obj = json.loads(raw)
        except ValueError:
            continue
        wid = obj.get("workid") or ""
        if wid in (JOB_DONE, JOB_TODO):
            print(f"  workid={wid}")
            print("   ", json.dumps(obj, ensure_ascii=False)[:700])
            print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
