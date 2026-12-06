# -*- coding: utf-8 -*-
"""列出同名课程的所有班级，与用户抓包里的 clazzId 对照。

    set CX_DATA_DIR=dist\\data
    python tools/list_courses.py [关键字]
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402

DB = paths.DB_PATH

# 来自用户抓包的真实请求
SNIFF = {"clazzId": "154583280", "courseId": "266761469",
         "objectId": "63275fc2d6f91e9ba9233a39e84d92e8",
         "jobid": "1671616057730226", "userid": "100000001"}


def main() -> int:
    keyword = sys.argv[1] if len(sys.argv) > 1 else "可编程"
    conn = sqlite3.connect(str(DB))
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT id,name,course_id,clazz_id,total_points,done_points,status "
        "FROM course WHERE name LIKE ? ORDER BY id", (f"%{keyword}%",)).fetchall()
    print(f"db = {DB}")
    print(f"抓包里的 clazzId={SNIFF['clazzId']} courseId={SNIFF['courseId']}\n")
    for r in rows:
        mark = ""
        if str(r["clazz_id"]) == SNIFF["clazzId"]:
            mark = "  <<<< 与抓包一致"
        elif str(r["course_id"]) == SNIFF["courseId"]:
            mark = "  <<<< courseId 一致"
        print(f"id={r['id']:3} {r['name'][:24]:26} course={r['course_id']:10} "
              f"clazz={r['clazz_id']:10} 任务点={r['total_points']}/{r['done_points']}{mark}")
    if not rows:
        print("没有匹配课程")
    return 0


if __name__ == "__main__":
    sys.exit(main())
