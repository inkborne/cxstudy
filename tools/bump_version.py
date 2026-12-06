# -*- coding: utf-8 -*-
"""把测试版版本号 +0.0.1 并打印新版本（构建前调用）。

    python tools/bump_version.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

INIT = Path(__file__).resolve().parent.parent / "app" / "__init__.py"
VERSION_INFO = Path(__file__).resolve().parent.parent / "version_info.txt"


def main() -> int:
    text = INIT.read_text(encoding="utf-8")
    m = re.search(r'__version__\s*=\s*"(\d+)\.(\d+)\.(\d+)"', text)
    if not m:
        print("没找到 __version__")
        return 1
    major, minor, patch = (int(x) for x in m.groups())
    patch += 1
    new = f"{major}.{minor}.{patch}"
    text = re.sub(r'__version__\s*=\s*"[^"]+"', f'__version__ = "{new}"', text)
    INIT.write_text(text, encoding="utf-8")

    # 同步 Windows exe 文件属性，避免界面显示 0.0.x、资源管理器仍是 1.0.0.0。
    vi = VERSION_INFO.read_text(encoding="utf-8")
    parts = f"({major}, {minor}, {patch}, 0)"
    vi = re.sub(r"filevers=\([^)]*\)", f"filevers={parts}", vi)
    vi = re.sub(r"prodvers=\([^)]*\)", f"prodvers={parts}", vi)
    vi = re.sub(r"StringStruct\('FileVersion', '[^']*'\)",
                f"StringStruct('FileVersion', '{new}.0')", vi)
    vi = re.sub(r"StringStruct\('ProductVersion', '[^']*'\)",
                f"StringStruct('ProductVersion', '{new}.0')", vi)
    VERSION_INFO.write_text(vi, encoding="utf-8")
    print(new)
    return 0


if __name__ == "__main__":
    sys.exit(main())
