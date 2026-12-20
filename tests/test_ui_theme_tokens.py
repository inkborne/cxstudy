# -*- coding: utf-8 -*-
"""深浅双主题：token 完整、QSS 可生成、切换后取色跟随、配置可记住。"""

from __future__ import annotations

import re

from app.constants import DEFAULT_CONFIG
from app.ui import theme
from app.ui.tokens import DEFAULT_THEME, PALETTES, THEMES

ROLES = ("bg", "chrome", "surface", "border", "text", "textSecondary",
         "textTertiary", "accent", "success", "warning", "danger",
         "fieldBg", "selectionBg", "track", "accentSoft")


def test_default_theme_is_dark():
    assert DEFAULT_THEME == "dark"
    assert DEFAULT_CONFIG.get("ui.theme") == "dark"


def test_palettes_define_needed_roles():
    for name in THEMES:
        p = PALETTES[name]
        for k in ROLES:
            assert re.fullmatch(r"#[0-9a-fA-F]{6}", str(p[k])), (name, k, p[k])


def test_light_and_dark_are_different():
    for k in ("bg", "text", "surface", "chrome"):
        assert PALETTES["dark"][k] != PALETTES["light"][k]


def test_light_text_is_dark_on_light_and_vice_versa():
    """对比度基本盘：浅色主题深字浅底，深色主题浅字深底。"""
    assert PALETTES["light"]["text"] < PALETTES["light"]["bg"]   # 字符串比较仅示意方向
    # 用亮度近似：解析 hex
    def lum(h):
        h = h.lstrip("#")
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        return 0.299 * r + 0.587 * g + 0.114 * b

    assert lum(PALETTES["light"]["text"]) < 120
    assert lum(PALETTES["light"]["bg"]) > 200
    assert lum(PALETTES["dark"]["text"]) > 180
    assert lum(PALETTES["dark"]["bg"]) < 60


def test_build_qss_resolves_all_tokens(qt_app):
    for name in THEMES:
        q = theme.build_qss(name)
        assert "$" not in q
        assert len(q) > 4000
    assert theme.build_qss("dark") != theme.build_qss("light")


def test_apply_theme_and_color_helpers(qt_app):
    try:
        assert theme.apply_theme(qt_app, "light") == "light"
        assert theme.current_theme() == "light"
        assert theme.color("bg") == PALETTES["light"]["bg"]
        assert theme.status_color("done") == PALETTES["light"]["success"]
        assert theme.level_color("ERROR") == PALETTES["light"]["danger"]

        assert theme.apply_theme(qt_app, "dark") == "dark"
        assert theme.color("bg") == PALETTES["dark"]["bg"]
        assert theme.status_color("done") == PALETTES["dark"]["success"]
        assert theme.level_color("ERROR") == PALETTES["dark"]["danger"]
    finally:
        theme.apply_theme(qt_app, "dark")

    assert theme.normalize_theme("nope") == "dark"
    assert theme.normalize_theme(None) == "dark"


def test_apply_theme_reads_saved_choice(qt_app, tmp_path):
    from app.core import db
    from app.core.repo import ConfigRepo

    db.close_current()
    db.init_db(tmp_path / "theme.db")
    try:
        ConfigRepo.set("ui.theme", "light")
        assert theme.apply_theme(qt_app) == "light"
        ConfigRepo.set("ui.theme", "dark")
        assert theme.apply_theme(qt_app) == "dark"
    finally:
        theme.apply_theme(qt_app, "dark")
        db.close_current()


def test_settings_page_has_theme_selector():
    import inspect

    from app.ui.pages import settings_page

    src = inspect.getsource(settings_page.SettingsPage)
    assert "_theme_combo" in src
    assert 'ui.theme' in src
    assert "apply_theme" in src


def test_checkboxes_are_toggle_switches(qt_app):
    """所有 QCheckBox / 树里的勾选一律是左右拨动开关：QSS 引用三态图片，不再用对勾图。"""
    import os

    for name in THEMES:
        q = theme.build_qss(name)
        assert "__TOGGLE_" not in q and "__CHECK_IMG__" not in q
        assert "QCheckBox::indicator" in q and "QTreeWidget::indicator" in q
        assert ":indeterminate" in q
        imgs = theme._toggle_images(name)
        for key in ("off", "on", "half"):
            assert os.path.exists(imgs[key]) and imgs[key].endswith(".png")
        assert "url(" + imgs["off"] + ")" in q
        assert "url(" + imgs["on"] + ")" in q
        assert "url(" + imgs["half"] + ")" in q
    assert theme._toggle_images("dark")["on"] != theme._toggle_images("light")["on"]


def test_numeric_inputs_are_center_aligned(qt_app):
    """SpinBox / DoubleSpinBox 的数字必须水平居中（拉伸列宽时也保持居中）。"""
    from types import SimpleNamespace

    from PySide6.QtCore import Qt

    from app.ui.pages.settings_page import SettingsPage

    stub = SimpleNamespace(_widgets={})
    sb = SettingsPage._spin(stub, "k", 0, 10)
    dbl = SettingsPage._double(stub, "k2", 0.0, 1.0, 2, " 比例")
    assert bool(sb.alignment() & Qt.AlignHCenter)
    assert bool(dbl.alignment() & Qt.AlignHCenter)


def test_centered_combo_text_is_centered_and_stays_on_resize(qt_app):
    """QComboBox 文字居中：不同宽度下文字墨迹中心都贴住控件中心。"""
    from app.ui.anim import CenteredComboBox

    for w in (220, 400):
        c = CenteredComboBox()
        c.addItems(["深色（默认）", "浅色"])
        c.resize(w, 40)
        c.show()
        qt_app.processEvents()
        try:
            img = c.grab().toImage()
            xs = [x for y in range(8, 32) for x in range(4, w - 4)
                  if img.pixelColor(x, y).lightness() > 140]
            assert xs
            center = (min(xs) + max(xs)) / 2
            assert abs(center - (w - 1) / 2) < 8, (w, center)
        finally:
            c.close()
