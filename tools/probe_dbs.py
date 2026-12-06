# -*- coding: utf-8 -*-
"""查两个数据库里的账号/课程/待刷视频，判断当前哪份是活的。"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGETS = [
    ROOT / "data" / "cxstudy.db",
    ROOT / "dist" / "data" / "cxstudy.db",
]


def probe(db: Path) -> None:
    print("=" * 78)
    print(f"{db}  ({db.stat().st_size / 1024:.0f} KB)")
    print("=" * 78)
    if not db.exists():
        print("  不存在\n")
        return
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
    except Exception as exc:
        print(f"  打不开: {exc}\n")
        return
    try:
        tabs = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")]
        print(f"  表: {', '.join(sorted(tabs))}")
        for t in ("account", "course", "task"):
            if t not in tabs:
                continue
            n = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            print(f"  {t:8} {n} 行")
        # 账号
        if "account" in tabs:
            cols = [r[1] for r in conn.execute("PRAGMA table_info(account)")]
            print(f"    account 字段: {cols}")
            pick = [c for c in ("id", "uid", "name", "nickname", "state", "status")
                    if c in cols]
            for r in conn.execute(f"SELECT {','.join(pick)} FROM account"):
                print("    " + "  ".join(f"{k}={r[k]}" for k in pick))
        # 课程
        if "course" in tabs:
            rows = conn.execute(
                "SELECT id,name,total_points,done_points FROM course "
                "ORDER BY id DESC LIMIT 6").fetchall()
            for r in rows:
                print(f"    课程 id={r['id']} {r['name'][:24]:26} "
                      f"{r['done_points']}/{r['total_points']}")
        # 视频任务
        if "task" in tabs:
            rows = conn.execute(
                "SELECT status, COUNT(*) c FROM task "
                "WHERE task_type='video' GROUP BY status").fetchall()
            print(f"    视频任务: " + ", ".join(
                f"{r['status']}={r['c']}" for r in rows) or "    视频任务: 无")
            pend = conn.execute(
                "SELECT id,title,knowledge_id,duration,status FROM task "
                "WHERE task_type='video' AND status NOT IN ('done') "
                "ORDER BY id LIMIT 6").fetchall()
            for r in pend:
                print(f"      pending id={r['id']} {(r['title'] or '')[:34]:36} "
                      f"{r['duration']}s")
        # 当前配置
        if "config" in tabs:
            for k in ("study.speed_mode", "speed.single_packet",
                      "speed.heartbeat_fallback", "study.speed_fallback_page"):
                row = conn.execute(
                    "SELECT value FROM config WHERE key=?", (k,)).fetchone()
                if row:
                    print(f"    config {k} = {row['value']!r}")
    finally:
        conn.close()
    print()


def main() -> int:
    for db in TARGETS:
        probe(db)
    return 0


if __name__ == "__main__":
    sys.exit(main())
