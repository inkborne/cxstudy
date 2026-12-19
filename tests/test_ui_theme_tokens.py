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


def test_glass_default_off_and_qss_variant(qt_app):
    """液态玻璃：默认关闭；开启时 QSS 用半透明 rgba（配合 DWM Acrylic）。"""
    assert DEFAULT_CONFIG.get("ui.glass") == "0"
    from app.ui import glass

    assert isinstance(glass.available(), bool)

    q_plain = theme.build_qss("dark", glass=False)
    q_glass = theme.build_qss("dark", glass=True)
    assert q_glass != q_plain
    assert "rgba(" in q_glass
    assert "rgba(" not in q_plain
    # 深浅两套玻璃变体都生成得出来
    assert "rgba(" in theme.build_qss("light", glass=True)


def test_settings_page_has_glass_switch():
    import inspect

    from app.ui.pages import settings_page

    src = inspect.getsource(settings_page.SettingsPage)
    assert "ui.glass" in src
    assert "_apply_glass_choice" in src


def test_settings_page_has_theme_selector():
    import inspect

    from app.ui.pages import settings_page

    src = inspect.getsource(settings_page.SettingsPage)
    assert "_theme_combo" in src
    assert 'ui.theme' in src
    assert "apply_theme" in src
