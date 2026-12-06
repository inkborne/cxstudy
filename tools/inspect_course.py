# -*- coding: utf-8 -*-
"""对比两门课在库里的元数据，定位「章节为 0」的原因。"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

DB = Path(r"E:\codex创作区\学习通刷课\dist\\data\cxstudy.db")


def main() -> int:
    ids = [int(x) for x in sys.argv[1:]] or [3, 31]
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    for row in conn.execute(
        f"select id,name,course_id,clazz_id,cpi,status,total_points,raw from course "
        f"where id in ({','.join('?' * len(ids))})", ids
    ):
        raw = {}
        try:
            raw = json.loads(row["raw"] or "{}")
        except ValueError:
            pass
        print(f"\nid={row['id']} name={row['name']}")
        print(f"  course_id={row['course_id']} clazz_id={row['clazz_id']} "
              f"cpi={row['cpi']!r} status={row['status']} total={row['total_points']}")
        print("  raw keys:", list(raw.keys()))
        print("  raw:", json.dumps(raw, ensure_ascii=False)[:700])
    return 0


if __name__ == "__main__":
    sys.exit(main())
