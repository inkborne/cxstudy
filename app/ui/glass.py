# -*- coding: utf-8 -*-
"""液态玻璃（Windows 动态磨砂）：DWM Acrylic 毛玻璃。

参考桌宠项目「鲸鱼娘桌宠」的 ``LiquidGlassTheme``（WPF）：窗口背后是系统级
Acrylic 模糊 —— 背后内容/窗口移动时模糊实时跟着变（所以叫「动态」），
面板再用半透明 rgba 铺一层渐变感。

实现要点（Win32，ctypes）：
- ``DwmSetWindowAttribute(hwnd, 38, DWMSBT_TRANSIENTWINDOW=3)``  Win11 系统亚克力；
- ``SetWindowCompositionAttribute(19, ACCENT_ENABLE_ACRYLICBLURBEHIND=4)``  通用兜底；
- ``DwmExtendFrameIntoClientArea(-1)`` 让整窗都吃玻璃；
- 深/浅主题不同的 tint 色；窗口需要 ``WA_TranslucentBackground`` + 透明的 QSS 底色。

**默认关闭**（配置 ``ui.glass = 0``），在 配置 → 外观 → 液态玻璃 打开。
非 Windows / API 不可用时 ``apply()`` 返回 False，调用方据此回退普通主题。
"""

from __future__ import annotations

import ctypes
import sys

_IS_WINDOWS = sys.platform == "win32"

# SetWindowCompositionAttribute 的 Attribute / AccentState
_WCA_ACCENT_POLICY = 19
_ACCENT_DISABLED = 0
_ACCENT_ENABLE_ACRYLICBLURBEHIND = 4
_ACCENT_ENABLE_BLURBEHIND = 3

# DwmSetWindowAttribute 的属性号
_DWMWA_USE_IMMERSIVE_DARK_MODE = 20
_DWMWA_WINDOW_CORNER_PREFERENCE = 33
_DWMWA_SYSTEMBACKDROP_TYPE = 38
_DWMSBT_TRANSIENTWINDOW = 3     # Acrylic
_DWMWCP_ROUND = 2

# (r, g, b, alpha) —— 深色偏冷蓝、浅色偏白雾（对齐桌宠的 18,38,72 深蓝玻璃）
_TINTS = {
    "dark": (18, 38, 72, 200),
    "light": (244, 248, 254, 170),
}


class _AccentPolicy(ctypes.Structure):
    _fields_ = [("AccentState", ctypes.c_int),
                ("AccentFlags", ctypes.c_int),
                ("GradientColor", ctypes.c_uint),
                ("AnimationId", ctypes.c_int)]


class _WindowCompositionAttribData(ctypes.Structure):
    _fields_ = [("Attribute", ctypes.c_int),
                ("Data", ctypes.c_void_p),
                ("SizeOfData", ctypes.c_size_t)]


def available() -> bool:
    """当前环境能不能用（Windows 且 Win32 API 可加载）。"""
    if not _IS_WINDOWS:
        return False
    try:
        ctypes.windll.user32.SetWindowCompositionAttribute  # noqa: B018
        return True
    except Exception:
        return False


def _abgr(rgb: tuple[int, int, int], alpha: int) -> int:
    r, g, b = rgb
    return ((alpha & 0xFF) << 24) | ((b & 0xFF) << 16) | ((g & 0xFF) << 8) | (r & 0xFF)


def _set_accent(hwnd: int, state: int, color: int, flags: int = 2) -> bool:
    user32 = ctypes.windll.user32
    accent = _AccentPolicy(state, flags, color, 0)
    data = _WindowCompositionAttribData(
        _WCA_ACCENT_POLICY,
        ctypes.cast(ctypes.byref(accent), ctypes.c_void_p),
        ctypes.sizeof(accent),
    )
    try:
        user32.SetWindowCompositionAttribute(hwnd, ctypes.byref(data))
        return True
    except Exception:
        return False


def apply(hwnd: int, theme: str = "dark") -> bool:
    """给窗口 HWND 开启 Acrylic 动态磨砂。返回是否成功。"""
    if not _IS_WINDOWS or not hwnd:
        return False
    name = "light" if str(theme) == "light" else "dark"
    ok = False
    try:
        dwmapi = ctypes.windll.dwmapi
        # 1) 深色标题栏 + 圆角；**不要**再设 DWMWA_SYSTEMBACKDROP_TYPE(38)——
        #    实测和下面的经典 Acrylic 一起用会互相打架（系统 backdrop 生效时
        #    Acrylic 的透明模糊就不出来了，只剩普通透明）。经典 Acrylic 在
        #    Qt 透明窗口 + QSS 半透明面板下才是真正会「磨砂」的那条。
        try:
            corner = ctypes.c_int(_DWMWCP_ROUND)
            dwmapi.DwmSetWindowAttribute(
                hwnd, _DWMWA_WINDOW_CORNER_PREFERENCE,
                ctypes.byref(corner), ctypes.sizeof(corner))
            dark = ctypes.c_int(1 if name == "dark" else 0)
            dwmapi.DwmSetWindowAttribute(
                hwnd, _DWMWA_USE_IMMERSIVE_DARK_MODE,
                ctypes.byref(dark), ctypes.sizeof(dark))
        except Exception:
            pass
        # 2) 让整窗进入玻璃区域
        try:
            margins = (ctypes.c_int * 4)(-1, -1, -1, -1)
            dwmapi.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(margins))
        except Exception:
            pass
        # 3) Acrylic 动态磨砂（Win10 1803+ / Win11 都认的经典路径）
        r, g, b, a = _TINTS[name]
        ok = _set_accent(hwnd, _ACCENT_ENABLE_ACRYLICBLURBEHIND, _abgr((r, g, b), a))
        if not ok:
            ok = _set_accent(hwnd, _ACCENT_ENABLE_BLURBEHIND, _abgr((r, g, b), a))
    except Exception:
        return False
    return bool(ok)


def remove(hwnd: int) -> bool:
    """关闭动态磨砂：把 accent 设回 disabled，并清掉 Win11 backdrop。"""
    if not _IS_WINDOWS or not hwnd:
        return False
    try:
        _set_accent(hwnd, _ACCENT_DISABLED, 0, 0)
        dwmapi = ctypes.windll.dwmapi
        try:
            none = ctypes.c_int(1)   # DWMSBT_NONE
            dwmapi.DwmSetWindowAttribute(
                hwnd, _DWMWA_SYSTEMBACKDROP_TYPE,
                ctypes.byref(none), ctypes.sizeof(none))
        except Exception:
            pass
        try:
            zero = (ctypes.c_int * 4)(0, 0, 0, 0)
            dwmapi.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(zero))
        except Exception:
            pass
        return True
    except Exception:
        return False
