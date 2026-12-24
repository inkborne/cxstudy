# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包定义。

    pyinstaller --noconfirm --clean CxStudy.spec          # 单文件 exe（默认）
    set CX_ONEDIR=1 && pyinstaller --noconfirm --clean CxStudy.spec   # 目录版（启动快）
    set CX_CONSOLE=1 && pyinstaller --noconfirm --clean CxStudy.spec  # 带控制台调试版

产物
- onefile：dist/CxStudy.exe（双击即用，数据落在 exe 同级 data/）
- onedir ：dist/CxStudy/CxStudy.exe（无解压、启动 1 秒内，适合放固定目录）

要点
- datas 必须带上 OCS 注入脚本，路径与 paths.resource() 的查找路径一致；
- hiddenimports 显式声明 QtWebEngine 系模块，避免静态分析漏掉 .pyd；
- 不排除 unittest/setuptools（个别库运行期会 import）。
"""

import os

from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs

CONSOLE = os.environ.get("CX_CONSOLE") == "1"
ONEDIR = os.environ.get("CX_ONEDIR") == "1"
# CX_RT="." 让 onefile 解压到 exe 同级目录，绕开被安全软件拦截的 %TEMP%
RT_DIR = os.environ.get("CX_RT") or None

datas = [
    ("app/browser/js/ocs_bridge.js", "app/browser/js"),
    ("app/server/index.html", "app/server"),
    ("app/server/admin.html", "app/server"),
    ("app/server/blocked.html", "app/server"),
    ("app/server/ip_admin.html", "app/server"),
    ("app/orders/static/index.html", "app/orders/static"),
    ("app/orders/static/review.html", "app/orders/static"),
    ("DISCLAIMER.md", "."),
    ("app_icon_256.png", "."),
    # 自包含 Chrome headless shell：保留 H.264/AAC，无外置窗口，也不要求
    # 目标电脑安装 Edge/Chrome。仅在构建机存在该目录时打包。
    ("vendor/chrome-headless-shell", "runtime/chrome-headless-shell"),
]

# PIL / fontTools 是在函数内 import 的（答题时才用），PyInstaller 静态分析抓不到，
# 必须显式 collect_all，否则 exe 里解字体时会 ImportError。
_extra_binaries: list = []
_extra_hidden: list = []

# fontTools 是纯 Python，collect_all 够用
try:
    _d, _b, _h = collect_all("fontTools")
    datas += _d
    _extra_binaries += _b
    _extra_hidden += _h
except Exception as _exc:  # noqa: BLE001
    print(f"[spec] collect_all(fontTools) 失败: {_exc}")

# 内置扫码登录使用 qrcode 生成官方登录地址二维码。模块体积很小，
# collect_all 可避免 make_image() 内部按 image factory 动态导入时被漏掉。
try:
    _d, _b, _h = collect_all("qrcode")
    datas += _d
    _extra_binaries += _b
    _extra_hidden += _h
except Exception as _exc:  # noqa: BLE001
    print(f"[spec] collect_all(qrcode) 失败: {_exc}")

# PIL 要特殊对待：不能用 collect_all 的 hiddenimports（会报一堆 not found），
# 只取它的 .py 数据 + 手动收集 .pyd C 扩展。
# 缺了 _imaging.pyd，ImageFont.truetype 直接 ImportError，答题解码全废。
try:
    import glob as _glob
    import os as _os

    import PIL as _PIL

    _pil_dir = _os.path.dirname(_PIL.__file__)
    _pil_src = _os.path.dirname(_pil_dir)
    # PIL 的 .py 作为数据文件放进去
    for _f in _glob.glob(_os.path.join(_pil_dir, "*.py")) + _glob.glob(
            _os.path.join(_pil_dir, "*.pyi")):
        datas.append((_f, "PIL"))
    # C 扩展
    _pyds = _glob.glob(_os.path.join(_pil_dir, "*.pyd"))
    for _f in _pyds:
        _extra_binaries.append((_f, "PIL"))
    print(f"[spec] PIL: {len(_pyds)} 个 .pyd, "
          f"{len(_glob.glob(_os.path.join(_pil_dir, '*.py')))} 个 .py")
except Exception as _exc:  # noqa: BLE001
    print(f"[spec] 处理 PIL 失败: {_exc}")

hiddenimports = [
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebChannel",
    "PySide6.QtNetwork",
    "PySide6.QtPrintSupport",
] + _extra_hidden

a = Analysis(
    ["main.py"],
    pathex=["."],
    binaries=_extra_binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "pytest",
        "_pytest",
        "pip",
        "PIL",
        "numpy",
        "pandas",
        "matplotlib",
        "IPython",
        "notebook",
    ],
    noarchive=False,
    optimize=0,
)

# 当前会话的 PATH 可能包含其他工具包的 native DLL（例如 Codex 运行时的
# libheif/poppler）。PyInstaller 会沿 PATH 扫描依赖，若把这些旧版
# ucrtbase/icu 带入包里，QtCore 会在导入时以 WinError 127（找不到指定过程）
# 失败。应用本身不使用这些工具包，只保留 Python/PySide6/Windows 提供的 DLL。
_external_runtime = os.path.normcase(
    os.path.join(os.path.expanduser("~"), ".cache", "codex-runtimes")
)


def _keep_binary(entry) -> bool:
    dest, source = str(entry[0]).replace("/", "\\"), str(entry[1]).replace("/", "\\")
    if dest.lower() == "ucrtbase.dll":
        return False
    return os.path.normcase(source).find(_external_runtime) < 0


a.binaries = [entry for entry in a.binaries if _keep_binary(entry)]
pyz = PYZ(a.pure)

COMMON = dict(
    name="CxStudy",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=CONSOLE,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="app.ico",
    version="version_info.txt",
)

if ONEDIR:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        runtime_tmpdir=None,
        **COMMON,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        name="CxStudy",
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        runtime_tmpdir=RT_DIR,
        **COMMON,
    )
