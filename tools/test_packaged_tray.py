# -*- coding: utf-8 -*-
"""启动打包后的 exe，真实最小化并截图验证任务栏入口。"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXE = ROOT / "dist" / "CxStudy.exe"
SHOT = ROOT / "_verify" / "tray_packaged.png"
sys.path.insert(0, str(ROOT))

user32 = ctypes.windll.user32
EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)


def find_main_window() -> int:
    found: list[int] = []

    def callback(hwnd, _lparam):
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0 or not user32.IsWindowVisible(hwnd):
            return True
        title = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title, length + 1)
        if "CxStudy" in title.value:
            found.append(int(hwnd))
        return True

    user32.EnumWindows(EnumProc(callback), 0)
    return found[0] if found else 0


def main() -> int:
    if not EXE.exists():
        print("exe missing:", EXE)
        return 1
    proc = subprocess.Popen([str(EXE)], cwd=str(EXE.parent))
    hwnd = 0
    try:
        deadline = time.time() + 25
        while time.time() < deadline and not hwnd:
            time.sleep(0.5)
            hwnd = find_main_window()
        if not hwnd:
            print("main window not found")
            return 2

        print("window:", hwnd)
        print("before visible:", bool(user32.IsWindowVisible(hwnd)))
        user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
        time.sleep(2.0)
        print("after visible:", bool(user32.IsWindowVisible(hwnd)))
        print("after iconic:", bool(user32.IsIconic(hwnd)))

        from PIL import ImageGrab

        SHOT.parent.mkdir(parents=True, exist_ok=True)
        ImageGrab.grab().save(SHOT)
        print("screenshot:", SHOT)
        return 0 if user32.IsWindowVisible(hwnd) and user32.IsIconic(hwnd) else 3
    finally:
        try:
            from app.browser.cdp_runner import terminate_process_tree

            terminate_process_tree(proc)
        except Exception:
            proc.terminate()


if __name__ == "__main__":
    raise SystemExit(main())
