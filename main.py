# -*- coding: utf-8 -*-
"""程序入口。

启动顺序（对齐设计文档「四、端到端流程」）：
1. 建目录、初始化 SQLite
2. 修正打包版 QtWebEngine 的进程/资源路径（onefile 必须）
3. 创建 QApplication，装配 QtWebEngine 属性
4. 显示主窗口 → 后台校验会话
5. 打包自检：``CxStudy.exe --smoke`` 初始化 WebEngine、截图、写 smoke_report.json 后退出
"""

from __future__ import annotations

import json
import os
import sys
import time
import traceback
from pathlib import Path

# QtWebEngine 必须在 QApplication 之前设置这些属性
os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS",
    "--disable-features=WebRtcHideLocalIpsWithMdns "
    "--autoplay-policy=no-user-gesture-required "
    "--disable-background-timer-throttling "
    "--disable-renderer-backgrounding "
    "--disable-backgrounding-occluded-windows "
    # 打包环境常见问题：子进程/GPU 初始化失败会导致 loadFinished(False) 且 url 为空
    "--no-sandbox "
    "--disable-gpu "
    "--disable-dev-shm-usage "
    "--disable-software-rasterizer",
)

SMOKE = "--smoke" in sys.argv
TEST_URL = ""
if "--test-url" in sys.argv:
    _i = sys.argv.index("--test-url")
    if _i + 1 < len(sys.argv):
        TEST_URL = sys.argv[_i + 1]
START_TS = time.time()
_keep_alive: list = []

# Web 查课系统模式：在导入 Qt 之前分流——不起 GUI、不 import PySide6，
# 直接起 web 服务（否则单文件 exe 解压 + Qt 导入会拖很久，浏览器迟迟打不开）。
# 用法：CxStudy.exe --server --port 8600 --token 口令
if "--server" in sys.argv:
    sys.argv = [sys.argv[0]] + [a for a in sys.argv[1:] if a != "--server"]
    from app.server.http_server import main as _server_main

    _server_main()
    raise SystemExit(0)


def _trace(msg: str) -> None:
    """自检轨迹：即使进程中途崩溃，也能知道停在哪一步。"""
    if not SMOKE:
        return
    try:
        base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) \
            else Path(__file__).resolve().parent
        with open(base / "smoke_trace.txt", "a", encoding="utf-8") as fh:
            fh.write(f"[{time.time() - START_TS:6.2f}s] {msg}\n")
    except OSError:
        pass


def _fix_frozen_webengine() -> None:
    """onefile 打包后，Qt 默认找不到 QtWebEngineProcess.exe 与 resources，
    表现为启动后无窗口/长时间卡住。这里按实际布局显式指定。"""
    if not getattr(sys, "frozen", False):
        return
    base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    for cand in (
        base / "PySide6" / "QtWebEngineProcess.exe",
        base / "PySide6" / "Qt" / "bin" / "QtWebEngineProcess.exe",
        base / "QtWebEngineProcess.exe",
    ):
        if cand.exists():
            os.environ.setdefault("QTWEBENGINEPROCESS_PATH", str(cand))
            _trace(f"webengine process: {cand}")
            break
    for folder, var in (("resources", "QTWEBENGINE_RESOURCES_PATH"),
                        ("translations", "QTWEBENGINE_TRANSLATIONS_PATH"),
                        # Chromium 渲染进程要靠 locales 里的 .pak 才能起来，
                        # 缺了它表现就是 loadFinished(False) 且 page.url() 为空
                        ("translations/qtwebengine_locales", "QTWEBENGINE_LOCALES_PATH")):
        for cand in (base / "PySide6" / folder, base / "PySide6" / "Qt" / folder,
                     base / folder):
            if cand.exists():
                os.environ.setdefault(var, str(cand))
                _trace(f"{var}: {cand}")
                break


_fix_frozen_webengine()

from PySide6.QtCore import QLockFile, Qt, QTimer, QUrl  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from app import paths  # noqa: E402
from app.browser.page_runner import PageRunnerService  # noqa: E402
from app.core import db  # noqa: E402
from app.core.bus import emit_log  # noqa: E402
from app.core.repo import BankRepo  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402
from app.ui.theme import apply_theme  # noqa: E402


def _install_excepthook() -> None:
    import threading

    from PySide6.QtCore import QThread

    def hook(exc_type, exc, tb):
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        print(text, file=sys.stderr)
        _trace(f"EXC {exc_type.__name__}: {exc}")
        try:
            emit_log("ERROR", "app", f"未捕获异常: {exc}")
        except Exception:
            pass
        # 只在主线程弹 QMessageBox：其他线程弹窗会跨线程碰界面，直接崩
        app = QApplication.instance()
        if app and not SMOKE and QThread.currentThread() is app.thread():
            QMessageBox.critical(None, "程序异常", f"{exc_type.__name__}: {exc}")

    sys.excepthook = hook

    def thread_hook(args) -> None:
        # threading 线程的未捕获异常兜底：只记日志，不弹窗
        exc = args.exc_value or args.exc_type
        text = "".join(traceback.format_exception(
            args.exc_type, args.exc_value, args.exc_traceback))
        print(text, file=sys.stderr)
        _trace(f"THREAD EXC {getattr(args.exc_type, '__name__', '?')}: {exc}")
        try:
            emit_log("ERROR", "app", f"线程未捕获异常: {exc}")
        except Exception:
            pass

    threading.excepthook = thread_hook


# ------------------------------------------------------------------ 自检
def _probe_webengine(app: QApplication) -> str:
    """构造一次 WebEngine 对象并加载空白页：DLL/进程路径不对会立刻暴露。"""
    _trace("probe webengine start")
    try:
        # PySide6 6.12：QWebEnginePage 在 QtWebEngineCore（不在 QtWebEngineWidgets）
        from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile

        profile = QWebEngineProfile("smoketest", app)
        page = QWebEnginePage(profile, app)
        page.load(QUrl("about:blank"))
        _keep_alive.extend([profile, page])
        _trace("probe webengine ok")
        return "ok"
    except Exception as exc:
        _trace(f"probe webengine fail: {exc}")
        return f"fail: {type(exc).__name__}: {exc}"


def _probe_pil() -> str:
    """自检答题链路依赖：PIL 的 C 扩展 + fontTools + 系统字体。

    打包时最容易漏 _imaging.pyd（collect_all 不含 .pyd），
    缺了它 ImageFont.truetype 直接 ImportError，整套字体解码就废了。
    """
    try:
        from PIL import Image, ImageDraw, ImageFont

        img = Image.new("L", (60, 60), 255)
        ImageDraw.Draw(img).text((30, 30), "测", fill=0,
                                 font=ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 40),
                                 anchor="mm")
        if not img.getbbox():
            return "render_empty"
    except Exception as exc:
        return f"pil_fail: {type(exc).__name__}: {str(exc)[:80]}"
    try:
        import fontTools  # noqa: F401
        from fontTools.ttLib import TTFont  # noqa: F401
    except Exception as exc:
        return f"fonttools_fail: {type(exc).__name__}: {str(exc)[:80]}"
    return "ok"


def _probe_qrcode() -> str:
    """自检大学搜题酱内置扫码依赖，确保 qrcode 与 PIL 图像工厂均已打包。"""
    try:
        import qrcode

        qr = qrcode.QRCode(
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=4,
            border=2,
        )
        qr.add_data("https://www.daxuesoutijiang.com/")
        qr.make(fit=True)
        image = qr.make_image(fill_color="black", back_color="white")
        if image.size[0] < 20 or image.size[1] < 20:
            return "render_too_small"
    except Exception as exc:
        return f"qrcode_fail: {type(exc).__name__}: {str(exc)[:80]}"
    return "ok"


def _write_report(window: MainWindow, webengine: str) -> dict:
    report = {
        "frozen": paths.FROZEN,
        "app_root": str(paths.APP_ROOT),
        "bundle_root": str(paths.BUNDLE_ROOT),
        "data_dir": str(paths.DATA_DIR),
        "db_exists": paths.DB_PATH.exists(),
        "ocs_js_exists": paths.resource("app", "browser", "js", "ocs_bridge.js").exists(),
        "webengine": webengine,
        "pil_font": _probe_pil(),
        "qrcode": _probe_qrcode(),
        "window_size": [window.width(), window.height()],
        "elapsed": round(time.time() - START_TS, 1),
    }
    shot = paths.APP_ROOT / "smoke_exe.png"
    try:
        report["screenshot"] = str(shot) if window.grab().save(str(shot)) else "save_failed"
    except Exception as exc:
        report["screenshot"] = f"error: {exc}"
    try:
        (paths.APP_ROOT / "smoke_report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError:
        pass
    _trace(f"report written: {report}")
    return report


# ------------------------------------------------------------------ 主流程
def _run_test_url(app: QApplication, url: str) -> int:
    """``CxStudy.exe --test-url <url>``：真实加载一个网页并报告结果。

    打包版排查专用：能区分「WebEngine 起不来」和「某个站点打不开」。
    """
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
    from PySide6.QtWebEngineWidgets import QWebEngineView

    report: dict = {"url": url, "frozen": paths.FROZEN}
    profile = QWebEngineProfile("testurl", app)
    page = QWebEnginePage(profile, app)
    view = QWebEngineView()
    view.setPage(page)
    view.resize(1024, 768)
    view.show()
    _keep_alive.extend([profile, page, view])

    def dump() -> None:
        try:
            report["data_dir"] = str(paths.DATA_DIR)
            (paths.APP_ROOT / "test_url_report.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except OSError:
            pass
        print(json.dumps(report, ensure_ascii=False))
        app.quit()

    def on_load(ok: bool) -> None:
        report["loadFinished"] = ok
        report["final_url"] = page.url().toString()
        page.runJavaScript(
            "(document.body?document.body.innerText.length:0) + '|' + document.title",
            0, lambda r: (report.update({"body": str(r)[:120]}), dump()),
        )

    page.loadFinished.connect(on_load)
    _trace(f"test-url load {url}")
    page.load(QUrl(url))
    QTimer.singleShot(45000, lambda: (report.update({"timeout": True}), dump()))
    return app.exec()


def main() -> int:
    _trace("main start")
    # QLockFile 的父目录必须先存在；此时还不能 cleanup_temp，
    # 否则第二个实例会在发现锁冲突前删掉第一个实例正在使用的临时 Profile。
    paths.DATA_DIR.mkdir(parents=True, exist_ok=True)
    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
    # 固定 AppUserModelID，避免 Windows 把托盘/通知图标错误归到临时解压进程。
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "CxStudy.Desktop")
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setApplicationName("CxStudy")
    app.setOrganizationName("CxStudy")
    app.setProperty("cx_smoke", SMOKE)
    # 最小化到托盘后会隐藏主窗口；不能因此触发“最后一个窗口关闭即退出”。
    app.setQuitOnLastWindowClosed(False)
    instance_lock = QLockFile(str(paths.DATA_DIR / "cxstudy.lock"))
    instance_lock.setStaleLockTime(30_000)
    if not instance_lock.tryLock(100):
        QMessageBox.warning(None, "CxStudy 已在运行",
                            "同一数据目录只允许启动一个 CxStudy 实例，"
                            "以避免清理临时浏览器目录时互相干扰。")
        return 1
    _keep_alive.append(instance_lock)
    stale_extracts = paths.cleanup_stale_runtime_extracts()
    paths.ensure_dirs()
    db.init_db()
    try:
        from app.core.repo import LogRepo

        pruned_logs = LogRepo.prune()
        if pruned_logs:
            emit_log("INFO", "app", f"已清理 {pruned_logs} 条过期运行日志")
    except Exception as exc:
        emit_log("WARN", "app", f"清理过期运行日志失败：{str(exc)[:100]}")
    if stale_extracts:
        emit_log("INFO", "app", f"已清理 {stale_extracts} 个旧运行时解压目录")
    try:
        from app.core.repo import AccountRepo

        removed_profiles = paths.cleanup_orphan_profiles(
            {str(row["uid"]) for row in AccountRepo.list_all()}
        )
        if removed_profiles:
            emit_log("INFO", "app", f"已清理 {removed_profiles} 个无主浏览器 Profile")
    except Exception as exc:
        emit_log("WARN", "app", f"清理无主浏览器 Profile 失败：{str(exc)[:100]}")
    _trace(f"db ready: {paths.DB_PATH}")
    try:
        removed = BankRepo.ensure_cache_schema()
        if removed:
            emit_log(
                "WARN", "bank",
                f"已隔离 {removed} 条旧字体解码在线题库缓存；"
                "原记录备份在 bank_legacy_v1，新题将使用修正后的字体解码",
            )
    except Exception as exc:
        emit_log("WARN", "bank", f"旧题库缓存迁移失败：{str(exc)[:100]}")
    apply_theme(app)
    _install_excepthook()
    _trace("qapp ready")

    if not SMOKE and not TEST_URL:
        from app.ui.disclaimer_dialog import ensure_disclaimer_accepted

        if not ensure_disclaimer_accepted():
            _trace("disclaimer rejected")
            return 2

    webengine = "skipped"
    if SMOKE:
        webengine = _probe_webengine(app)

    if TEST_URL:
        return _run_test_url(app, TEST_URL)

    window = MainWindow()
    # 显式预热 PageRunnerService 单例：必须在 GUI 主线程创建，否则它会在
    # QThreadPool 工作线程被首次创建——QTimer 无事件循环、信号永不派发。
    PageRunnerService.instance(window.profiles())
    try:
        from app.server import mcp_server

        mcp_server.apply_config()
        app.aboutToQuit.connect(mcp_server.stop)
    except Exception as exc:
        emit_log("WARN", "app", f"启动 MCP 服务失败：{exc}")
    window.show()
    _trace(f"window shown {window.width()}x{window.height()}")

    if SMOKE:
        def _finish() -> None:
            _write_report(window, webengine)
            app.quit()

        QTimer.singleShot(2500, _finish)
        QTimer.singleShot(30000, app.quit)  # 兜底
        return app.exec()

    return app.exec()


if __name__ == "__main__":
    code = main()
    _trace(f"exit {code}")
    sys.exit(code)
