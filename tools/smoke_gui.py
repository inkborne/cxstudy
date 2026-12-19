# -*- coding: utf-8 -*-
"""GUI 自检脚本：离屏启动主窗口并逐页截图（不联网、不创建列表外的数据）。

用法：
    python tools/smoke_gui.py [输出目录]
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--no-sandbox --disable-gpu --disable-software-rasterizer")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DATA = Path(tempfile.mkdtemp(prefix="cxsmoke_"))
os.environ["CX_DATA_DIR"] = str(DATA)

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.ui.main_window import MainWindow  # noqa: E402
from app.ui.theme import apply_theme  # noqa: E402


def seed_demo() -> None:
    """插入演示数据，用于校验表格/进度渲染（只写临时库）。"""
    from app.core.repo import AccountRepo, BankRepo, ChapterRepo, CourseRepo, TaskRepo

    aid = AccountRepo.upsert("100012345", remark="演示账号",
                             cookies={"_uid": "100012345"}, state="online",
                             extra={"name": "演示同学"})
    plan = [
        ("高等数学", [("第一章 极限", ["video", "video", "quiz"]),
                     ("第二章 导数", ["video", "document"])]),
        ("大学物理", [("第一章 质点运动", ["video", "quiz"]),
                     ("第二章 牛顿定律", ["video"])]),
    ]
    for ci, (cname, chapters) in enumerate(plan):
        cref = CourseRepo.upsert(aid, f"c{ci}", f"cl{ci}", cname, teacher="演示教师")
        total = done = 0
        for chi, (chname, types) in enumerate(chapters):
            chref = ChapterRepo.upsert(cref, f"ch{ci}{chi}", f"k{ci}{chi}", chname, chi)
            for ti, ttype in enumerate(types):
                tid = TaskRepo.upsert(cref, chref, {
                    "task_key": f"job{ci}{chi}{ti}", "task_type": ttype,
                    "title": f"{chname} · 任务{ti + 1}",
                    "object_id": f"o{ci}{chi}{ti}", "job_id": f"j{ci}{chi}{ti}",
                    "knowledge_id": f"k{ci}{chi}", "duration": 600,
                })
                total += 1
                if ci == 0 or (chi == 0 and ti < 2):
                    TaskRepo.set_status(tid, "done")
                    done += 1
        # 第一门课标成「已完成」，用来验证：已完成的课程不会被「隐藏未开始」筛掉。
        CourseRepo.set_counts(cref, total, done,
                             "finished" if ci == 0 else None)
    BankRepo.add_many([
        {"qtype": "single", "stem_raw": "极限存在的充分条件是什么？",
         "stem_clean": "极限存在的充分条件是什么", "answer": "A"},
        {"qtype": "judge", "stem_raw": "导数一定连续", "stem_clean": "导数一定连续",
         "answer": "错"},
    ])
    # 后台系统管理页：种两个网页账号，截图里才看得出角色/权限/锁定列
    try:
        from app.server import auth as web_auth

        web_auth.ensure_schema()
        web_auth.create_user("admin", "admin123", role="admin")
        web_auth.create_user("teacher01", "pass1234", role="user", perms={"view": 1})
    except Exception as exc:  # 截图不因后台模块异常而中断
        print("seed web users skipped:", exc)


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "_shots"
    # 第二个参数：主题 dark / light（默认 dark），用于双主题截图复核
    theme = sys.argv[2] if len(sys.argv) > 2 else "dark"
    out.mkdir(parents=True, exist_ok=True)

    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
    app = QApplication([])
    apply_theme(app, theme)
    seed_demo()

    win = MainWindow()
    win.resize(1360, 860)
    win.show()
    app.processEvents()

    names = ["course", "monitor", "account", "bank", "history", "settings",
             "web_settings", "web_admin"]
    import time

    def _pump(ms: int) -> None:
        # 切页有淡入过渡动画（anim.fade_in_page, 180ms）：截图前把事件循环泵够时间，
        # 否则抓到的是 opacity=0 的空页面。
        end = time.time() + ms / 1000.0
        while time.time() < end:
            app.processEvents()
            time.sleep(0.01)

    for i, name in enumerate(names):
        win.tabs.setCurrentIndex(i)
        _pump(320)
        path = out / f"gui_{i}_{name}.png"
        win.grab().save(str(path))
        print("saved", path)

    win.close()
    print("GUI smoke ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
