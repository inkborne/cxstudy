# -*- coding: utf-8 -*-
"""设计 token：深色 / 浅色两套语义色 + 间距 / 圆角 / 字号 / 动效。

设计语言参考 Apple HIG（Clarity / Deference / Depth）整理，只借用「设计规范」：
4pt 栅格、语义化色板、克制的强调色、留白优先于边框；不照搬其面向 Web 的实现
（Qt QSS 不支持 backdrop-filter / SF Pro 字体授权也有限制）。

用法：``theme.qss(theme)`` 用 ``string.Template`` 把这里的 $占位 填成 QSS。
"""

from __future__ import annotations

THEMES = ("dark", "light")
DEFAULT_THEME = "dark"
THEME_LABELS = {"dark": "深色", "light": "浅色"}

# ------------------------------------------------------------------ 语义色
# 键名是「角色」不是「颜色」：页面/模板只引用角色，换主题时整张表替换。
DARK = {
    "bg": "#0E1116",            # 窗口底色
    "chrome": "#12161C",        # 顶栏 / 侧栏 / 状态栏
    "surface": "#161B22",       # 卡片 / 表格底
    "surfaceAlt": "#1A2028",    # 隔行 / 次级块
    "surfaceHover": "#212832",  # hover 态
    "surfaceActive": "#26303C",
    "border": "#262E38",
    "borderStrong": "#37424F",
    "divider": "#1E252E",
    "text": "#E8EDF4",
    "textSecondary": "#96A2B3",
    "textTertiary": "#6B7787",
    "textDisabled": "#46505D",
    "accent": "#0A84FF",
    "accentHover": "#3B9BFF",
    "accentPressed": "#0A6FD8",
    "accent2": "#4FD1C5",       # 进度条渐变终点
    "accentText": "#FFFFFF",
    "accentSoft": "#152B44",    # 选中底 / tinted
    "accentBorder": "#2B4C72",
    "success": "#30D158",
    "warning": "#E5B24A",
    "danger": "#FF6B6B",
    "dangerSoft": "#2E1A1E",
    "dangerBorder": "#5A3037",
    "info": "#6AB3FF",
    "fieldBg": "#0F141B",
    "fieldBorder": "#2C3745",
    "fieldFocus": "#3E6FA6",
    "track": "#1E2732",
    "scroll": "#333F4D",
    "scrollHover": "#46566A",
    "selectionBg": "#22364C",
    "selectionText": "#EAF2FF",
    "tableHeaderBg": "#171D25",
    "markBg": "#0A84FF",
    "markText": "#FFFFFF",
}

LIGHT = {
    "bg": "#F2F3F5",
    "chrome": "#FFFFFF",
    "surface": "#FFFFFF",
    "surfaceAlt": "#F7F8FA",
    "surfaceHover": "#EEF1F4",
    "surfaceActive": "#E6EAEF",
    "border": "#E1E4E9",
    "borderStrong": "#C6CCD5",
    "divider": "#EDEFF2",
    "text": "#1C1E21",
    "textSecondary": "#5F6773",
    "textTertiary": "#8A929E",
    "textDisabled": "#B3B9C2",
    "accent": "#007AFF",
    "accentHover": "#0B6FE0",
    "accentPressed": "#0062CC",
    "accent2": "#34C7B8",
    "accentText": "#FFFFFF",
    "accentSoft": "#E8F1FF",
    "accentBorder": "#B5D3FF",
    "success": "#1F8A3B",
    "warning": "#A9660A",
    "danger": "#D92D20",
    "dangerSoft": "#FDECEA",
    "dangerBorder": "#F5C2BD",
    "info": "#0A6AD6",
    "fieldBg": "#FFFFFF",
    "fieldBorder": "#D2D6DD",
    "fieldFocus": "#7FB2F5",
    "track": "#E4E7EC",
    "scroll": "#C6CBD4",
    "scrollHover": "#A9B0BB",
    "selectionBg": "#DCEBFF",
    "selectionText": "#10325C",
    "tableHeaderBg": "#F7F8FA",
    "markBg": "#007AFF",
    "markText": "#FFFFFF",
}

PALETTES = {"dark": DARK, "light": LIGHT}

# ------------------------------------------------------------------ 尺度
# 4pt 栅格（见 Apple HIG / skill 的 spacing 段）
SPACE = {"xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 24, "2xl": 32}

RADIUS = {"sm": 6, "md": 8, "lg": 12, "xl": 16, "pill": 999}

# 字号阶梯（桌面档）：caption 11 / footnote 12 / body 13 / headline 15 / title 20 / hero 26
TYPE = {"caption": 11, "footnote": 12, "body": 13, "headline": 15,
        "title": 20, "hero": 26}

# 动效：时长（毫秒）与缓动，Qt 侧用 QPropertyAnimation / QEasingCurve
MOTION = {"fast": 120, "normal": 200, "slow": 300,
          "ease": "OutCubic", "spring": "OutBack"}

# 状态 → 语义色角色（深/浅两套自动适配）
STATUS_ROLE = {
    "done": "success", "running": "accent", "failed": "danger",
    "pending": "textSecondary", "skipped": "warning",
}
LEVEL_ROLE = {
    "DEBUG": "textTertiary", "INFO": "info", "WARN": "warning", "ERROR": "danger",
}


def tokens_for(theme: str) -> dict:
    """返回某主题的完整 token 表（语义色 + 尺度）。未知主题回落默认。"""
    name = theme if theme in PALETTES else DEFAULT_THEME
    out = dict(PALETTES[name])
    out["theme"] = name
    out["space"] = SPACE
    out["radius"] = RADIUS
    out["type"] = TYPE
    out["motion"] = MOTION
    return out
