# -*- coding: utf-8 -*-
"""交互过渡动画：MotionButton 悬停高光过渡、QMenu 弹出淡入。"""

from __future__ import annotations


def test_motion_button_glow_animates(qt_app):
    from PySide6.QtTest import QTest

    from app.ui.anim import MotionButton

    b = MotionButton("开始刷课")
    b.resize(120, 36)
    b.show()
    QTest.qWait(30)
    try:
        b._animate_glow(1.0, duration=50)
        QTest.qWait(200)
        assert b._glow > 0.95
        b._animate_glow(0.0, duration=50)
        QTest.qWait(200)
        assert b._glow < 0.05
    finally:
        b.close()


def test_menu_animation_installed_once(qt_app):
    from app.ui.anim import install_menu_animation

    install_menu_animation(qt_app)
    first = getattr(qt_app, "_menu_fade_filter", None)
    assert first is not None
    install_menu_animation(qt_app)
    assert getattr(qt_app, "_menu_fade_filter", None) is first


def test_menu_show_starts_fade(qt_app):
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QMenu

    from app.ui.anim import install_menu_animation

    install_menu_animation(qt_app)
    menu = QMenu()
    menu.addAction("同步选中课程")
    menu.popup(qt_app.primaryScreen().availableGeometry().center())
    QTest.qWait(300)
    try:
        assert getattr(menu, "_menu_fade_anim", None) is not None
        assert menu.windowOpacity() > 0.9
    finally:
        menu.close()


def test_buttons_use_motion_button():
    """全站按钮都是 MotionButton（QPushButton 子类），不再直接 new QPushButton。"""
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "app"
    offenders = []
    for p in root.rglob("*.py"):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id == "QPushButton":
                    offenders.append(f"{p.name}:{node.lineno}")
    assert offenders == []


def test_focus_styles_present(qt_app):
    """qt-ui-design §1.3：键盘焦点必须有可见指示（全局 outline:none 的补偿）。"""
    from app.ui import theme

    q = theme.build_qss("dark")
    assert "QPushButton:focus" in q
    assert "QTabBar::tab:focus" in q
    assert "QCheckBox:focus" in q


def test_motion_toggle_skips_animation(qt_app, tmp_path):
    """ui.motion=0（减弱动效）：悬停高光直接跳到终态，不创建动画。"""
    from PySide6.QtTest import QTest

    from app.core import db
    from app.core.repo import ConfigRepo
    from app.ui.anim import MotionButton, motion_enabled

    db.close_current()
    db.init_db(tmp_path / "motion.db")
    try:
        assert motion_enabled() is True
        b = MotionButton("x")
        b.show()
        QTest.qWait(30)
        ConfigRepo.set("ui.motion", "0")
        assert motion_enabled() is False
        b._glow = 0.0
        b._animate_glow(1.0, duration=50)
        assert abs(b._glow - 1.0) < 1e-6
        assert getattr(b, "_glow_anim", None) is None
        b.close()
    finally:
        db.close_current()


def test_combo_popup_items_are_centered(qt_app):
    """下拉列表里的条目文字也居中（QSS ::item 不支持 text-align → 自绘）。"""
    from app.ui.anim import CenteredComboBox, _CenteredItemDelegate

    c = CenteredComboBox()
    c.addItems(["深色（默认）", "浅色"])
    c.resize(260, 40)
    c.show()
    qt_app.processEvents()
    try:
        c.showPopup()
        qt_app.processEvents()
        v = c.view()
        w = v.window()
        assert isinstance(v.itemDelegate(), _CenteredItemDelegate)
        img = w.grab().toImage()
        xs = [x for y in range(4, img.height() // 2) for x in range(4, img.width() - 4)
              if img.pixelColor(x, y).lightness() > 140]
        assert xs
        center = (min(xs) + max(xs)) / 2
        assert abs(center - (img.width() - 1) / 2) < 14, (img.width(), center)
        c.hidePopup()
    finally:
        c.close()


def test_narrow_centered_combo_does_not_collapse_to_ellipsis(qt_app):
    """窄下拉框（如级别筛选 110px）必须完整显示文字，不能被可用宽度公式压成只剩「…」。"""
    from app.ui.anim import CenteredComboBox

    c = CenteredComboBox()
    c.addItems(["全部级别"])
    c.resize(110, 40)
    c.show()
    qt_app.processEvents()
    try:
        img = c.grab().toImage()
        xs = [x for y in range(8, 32) for x in range(2, 108)
              if img.pixelColor(x, y).lightness() > 140]
        assert xs
        assert max(xs) - min(xs) > 30, (min(xs), max(xs))   # 「…」只有 ~10px 宽
    finally:
        c.close()


def test_combo_size_hint_fits_longest_item(qt_app):
    """「普通用户」这类 4 字项：sizeHint 宽度要装得下（之前被压成「普通用…」）。"""
    from app.ui.anim import CenteredComboBox

    c = CenteredComboBox()
    c.addItems(["普通用户", "管理员"])
    c.show()
    qt_app.processEvents()
    try:
        fm = c.fontMetrics()
        need = fm.horizontalAdvance("普通用户")
        assert c.sizeHint().width() >= need + 24 + 18
        c.resize(c.sizeHint())
        qt_app.processEvents()
        img = c.grab().toImage()
        xs = [x for y in range(6, img.height() - 6) for x in range(2, img.width() - 2)
              if img.pixelColor(x, y).lightness() > 140]
        assert xs and (max(xs) - min(xs)) >= need - 6, (min(xs), max(xs), need)
    finally:
        c.close()


def test_admin_html_treats_ok_false_as_failure():
    """网页后台接口用 HTTP 200 + {ok:false,error} 表示失败：登录失败不能清空密码框，写操作要当错误处理。"""
    from pathlib import Path

    html = (Path(__file__).resolve().parent.parent / "app" / "server" / "admin.html").read_text(encoding="utf-8")
    assert "function postOk(" in html
    assert "r.ok !== true" in html                       # 登录：先校验 ok 才清密码
    # 登录失败分支必须抛错（走 catch 显示 loginErr），且清密码在 ok 校验之后
    i_ok = html.index("r.ok !== true")
    i_clear = html.index("$('p').value = '';", i_ok - 400)
    assert i_ok < i_clear
    for a in ("/api/admin/users/update", "/api/admin/users/reset", "/api/admin/users/delete",
              "/api/admin/users'", "/api/admin/port"):
        assert ("postOk(" + "'" + a) in html or ("postOk(" + '"' + a) in html, a


def test_admin_html_redesigned_markup_and_no_native_prompt():
    """网页后台改版：关键元素 id 齐全；不再用原生 prompt()/confirm()（改用页内模态框）。"""
    import re
    from pathlib import Path

    html = (Path(__file__).resolve().parent.parent / "app" / "server" / "admin.html").read_text(encoding="utf-8")
    for el_id in ("loginView", "appView", "whoName", "whoRole", "adminPanel", "userPanel", "myPerms", "noAccess",
                  "userRows", "userEmpty", "q", "tip", "btnLogout", "btnCreate", "btnPort", "port", "nu", "np", "nr",
                  "nv", "nb", "btnLogin", "loginErr", "u", "p", "mask", "mTitle", "mSub", "mBody", "mErr", "mCancel", "mOk"):
        assert 'id="' + el_id + '"' in html, el_id
    code = html.split("<script>", 1)[1]
    assert not re.search(r"(?<![.\w])(prompt|confirm|alert)\s*\(", code), "原生弹窗应改为页内模态框"
    assert "function askConfirm(" in html and "function openModal(" in html
    assert "function editPerms(u)" in html and 'id="pmView"' in html and 'id="pmRebuild"' in html
    assert 'id="pmPwd"' in html and 'id="pmEye"' in html


def test_admin_html_apple_design_motion_and_materials():
    """apple-design skill 的落地项：按下即反馈、材质顶栏、模态框从触发点放大/原路缩回、三档无障碍偏好。"""
    from pathlib import Path

    html = (Path(__file__).resolve().parent.parent / "app" / "server" / "admin.html").read_text(encoding="utf-8")
    assert "button:active:not(:disabled) { transform:scale(.97); }" in html
    assert "transform .1s ease-out" in html and "transform .1s ease-out" in html.split("button {")[1][:400]
    assert "backdrop-filter:blur(20px) saturate(180%)" in html            # 半透明毛玻璃顶栏
    assert "animation:modal-in .26s cubic-bezier(.2,.9,.25,1) both" in html
    assert ".mask.closing .modal { animation:modal-out" in html           # 退场沿原路缩回
    assert "transformOrigin" in html and "_lastPointer" in html           # 从触发点放大
    assert "@media (prefers-reduced-motion: reduce)" in html
    assert "@media (prefers-reduced-transparency: reduce)" in html
    assert "@media (prefers-contrast: more)" in html
    assert "font-optical-sizing:auto" in html and "font-size:.875rem" in html
    assert "translateX(16px)" in html                                      # 开关 knob 用 transform 平移
