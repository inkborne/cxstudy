# -*- coding: utf-8 -*-
"""查询系统设置：启停内网查课 Web 服务、配置监听地址与访问口令。

对应 `app/server/` 的 Web 看板；这里只做「启动/停止 + 地址展示」，不拉学习通数据。
"""
from __future__ import annotations

import socket

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ...core.repo import ConfigRepo


from ..anim import MotionButton

def open_firewall(port: int) -> bool:
    """通过 UAC 提权调用 netsh 加入站放行规则。

    同网其它设备打不开 99% 是 Windows 防火墙拦了入站。``ShellExecuteW`` 的
    ``runas`` 会弹 UAC，用户点「是」后规则即生效；返回 False 表示未提权成功。
    """
    try:
        import ctypes  # noqa: PLC0415

        args = (f'advfirewall firewall add rule name="CxStudy Web {int(port)}" '
                f"dir=in action=allow protocol=TCP localport={int(port)}")
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", "netsh", args, None, 0)
        return rc > 32
    except Exception:  # noqa: BLE001
        return False


def firewall_rule_exists(port: int) -> bool:
    """检查指定端口是否已有本程序的入站放行规则（避免重复弹 UAC）。"""
    try:
        import subprocess  # noqa: PLC0415

        out = subprocess.run(
            ["netsh", "advfirewall", "firewall", "show", "rule",
             f"name=CxStudy Web {int(port)}"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        return f"CxStudy Web {int(port)}" in (out or "")
    except Exception:  # noqa: BLE001
        return False


class WebSettingsPage(QWidget):
    """内网查课系统设置页。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._httpd = None
        self._running_url = ""
        self._build()
        self._load()

    # ---------------------------------------------------------- 布局
    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(26, 20, 26, 18)
        outer.setSpacing(16)

        header = QVBoxLayout()
        header.setSpacing(3)
        title = QLabel("查询系统设置")
        title.setObjectName("pageTitle")
        subtitle = QLabel(
            "启动内网查课页面：同网设备打开地址即可查看进度、章节明细，并可在网页端重刷。")
        subtitle.setObjectName("pageSubtitle")
        subtitle.setWordWrap(True)
        header.addWidget(title)
        header.addWidget(subtitle)
        outer.addLayout(header)

        svc, body = self._card(
            "服务设置",
            "监听 0.0.0.0 表示内网所有设备可访问；访问口令留空则不校验"
            "（内网环境也建议设一个）。")
        self.host = QLineEdit()
        self.host.setPlaceholderText("0.0.0.0")
        self.port = QSpinBox()
        self.port.setRange(1024, 65535)
        self.port.setValue(8600)
        self.port.setAlignment(Qt.AlignCenter)   # 端口号居中；拉伸时保持居中
        self.token = QLineEdit()
        self.token.setPlaceholderText("留空表示不需要口令")
        self._row(body, "监听地址", "0.0.0.0 = 内网可访问；127.0.0.1 = 仅本机。", self.host)
        self._row(body, "端口", "默认 8600，被占用可改。", self.port)
        self._row(body, "访问口令", "拼在地址后 ?token=xxx。", self.token, last=True)
        outer.addWidget(svc)

        stat, body2 = self._card(
            "运行状态", "启动后把下面地址发给内网设备（手机/电脑）即可打开看板。")
        self.status = QLabel("未启动")
        self.status.setObjectName("settingLabel")
        self.url_label = QLabel("—")
        self.url_label.setObjectName("settingDesc")
        self.url_label.setWordWrap(True)
        self.url_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        body2.addWidget(self.status)
        body2.addWidget(self.url_label)
        outer.addWidget(stat)

        btns = QHBoxLayout()
        self.btn_start = MotionButton("启动查课服务")
        self.btn_start.setObjectName("primary")
        self.btn_start.clicked.connect(self._start)
        self.btn_stop = MotionButton("停止")
        self.btn_stop.setObjectName("ghost")
        self.btn_stop.clicked.connect(self._stop)
        self.btn_stop.setEnabled(False)
        self.btn_open = MotionButton("在浏览器打开")
        self.btn_open.setObjectName("ghost")
        self.btn_open.clicked.connect(self._open)
        self.btn_copy = MotionButton("复制地址")
        self.btn_copy.setObjectName("ghost")
        self.btn_copy.clicked.connect(self._copy)
        self.btn_fw = MotionButton("开放防火墙端口")
        self.btn_fw.setObjectName("ghost")
        self.btn_fw.setToolTip(
            "同一网络下别的设备打不开？点这里：通过管理员权限为当前端口加入站放行规则")
        self.btn_fw.clicked.connect(self._open_firewall)
        btns.addWidget(self.btn_start)
        btns.addWidget(self.btn_stop)
        btns.addWidget(self.btn_open)
        btns.addWidget(self.btn_copy)
        btns.addWidget(self.btn_fw)
        btns.addStretch(1)
        outer.addLayout(btns)
        outer.addStretch(1)

    def _card(self, title: str, subtitle: str) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("sectionCard")
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 16, 18, 10)
        layout.setSpacing(0)
        title_label = QLabel(title)
        title_label.setObjectName("cardTitle")
        subtitle_label = QLabel(subtitle)
        subtitle_label.setObjectName("cardSubtitle")
        subtitle_label.setWordWrap(True)
        layout.addWidget(title_label)
        layout.addSpacing(3)
        layout.addWidget(subtitle_label)
        layout.addSpacing(10)
        body = QVBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        layout.addLayout(body)
        return card, body

    def _row(self, body: QVBoxLayout, title: str, desc: str,
             control: QWidget, last: bool = False) -> None:
        row = QFrame()
        row.setObjectName("settingRow")
        row.setMinimumHeight(62)
        if last:
            row.setStyleSheet("QFrame#settingRow { border-bottom: none; }")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 8, 0, 8)
        layout.setSpacing(14)
        labels = QVBoxLayout()
        labels.setSpacing(2)
        label = QLabel(title)
        label.setObjectName("settingLabel")
        detail = QLabel(desc)
        detail.setObjectName("settingDesc")
        detail.setWordWrap(True)
        labels.addWidget(label)
        labels.addWidget(detail)
        layout.addLayout(labels, 1)
        control.setMinimumWidth(200)
        control.setMaximumWidth(260)
        layout.addWidget(control, 0, Qt.AlignRight | Qt.AlignVCenter)
        body.addWidget(row)

    # ---------------------------------------------------------- 配置
    def _load(self) -> None:
        self.host.setText(ConfigRepo.get("web.host", "0.0.0.0") or "0.0.0.0")
        try:
            port = int(ConfigRepo.get("web.port", "8600") or 8600)
        except (TypeError, ValueError):
            port = 8600
        self.port.setValue(port)
        self.token.setText(ConfigRepo.get("web.token", "") or "")

    def _lan_ip(self) -> str:
        """取本机内网 IP（用于把 0.0.0.0 换成可访问的真实地址）。"""
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                sock.connect(("8.8.8.8", 80))
                return sock.getsockname()[0]
            finally:
                sock.close()
        except OSError:
            return "127.0.0.1"

    def _is_running(self) -> bool:
        from ...server import http_server  # noqa: PLC0415

        return self._httpd is not None and http_server.is_running()

    # ---------------------------------------------------------- 启停
    def _start(self) -> None:
        if self._is_running():
            return
        host = self.host.text().strip() or "0.0.0.0"
        port = int(self.port.value())
        token = self.token.text().strip()
        try:
            from ...server import http_server  # noqa: PLC0415

            self._httpd = http_server.start(host, port, token)
        except OSError as exc:
            QMessageBox.warning(
                self, "启动失败",
                f"端口 {port} 可能被占用或地址不可用：\n{exc}")
            self._httpd = None
            return
        ConfigRepo.set("web.host", host)
        ConfigRepo.set("web.port", str(port))
        ConfigRepo.set("web.token", token)
        # 启动后若还没有放行规则，尽力自动开放一次入站（同网设备才能连上）。
        if not firewall_rule_exists(port):
            open_firewall(port)
        show_host = host if host not in ("0.0.0.0", "") else self._lan_ip()
        url = f"http://{show_host}:{port}/"
        if token:
            url += f"?token={token}"
        self._running_url = url
        self.status.setText("● 运行中")
        self.url_label.setText(f"内网访问地址：{url}")
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        bootstrap = http_server.get_bootstrap_password()
        if bootstrap and self.isVisible():
            QMessageBox.information(
                self, "后台初始管理员",
                "已创建网页后台管理员 admin。\n初始密码：" + bootstrap +
                "\n请登录后立即修改。")

    def _stop(self) -> None:
        if not self._is_running():
            return
        from ...server import http_server  # noqa: PLC0415

        http_server.stop_current()
        self._httpd = None
        self._running_url = ""
        self.status.setText("未启动")
        self.url_label.setText("—")
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)

    def _open(self) -> None:
        if not self._is_running():
            QMessageBox.information(self, "提示", "请先启动查课服务")
            return
        QDesktopServices.openUrl(QUrl(self._running_url))

    def _open_firewall(self) -> None:
        port = int(self.port.value())
        if open_firewall(port):
            QMessageBox.information(
                self, "已请求开放",
                f"已请求以管理员权限开放 TCP {port} 端口入站。\n"
                "若弹出 UAC 请点「是」，之后同一网络下的其他设备即可访问。")
        else:
            QMessageBox.warning(
                self, "开放失败",
                "未能自动提权。请右键程序「以管理员身份运行」，或手动执行：\n\n"
                f'netsh advfirewall firewall add rule name="CxStudy Web {port}" '
                f"dir=in action=allow protocol=TCP localport={port}")

    def _copy(self) -> None:
        if not self._is_running() or not self._running_url:
            QMessageBox.information(self, "提示", "请先启动查课服务")
            return
        from PySide6.QtWidgets import QApplication  # noqa: PLC0415

        QApplication.clipboard().setText(self._running_url)
        self.url_label.setText(f"内网访问地址（已复制）：{self._running_url}")

    def shutdown(self) -> None:
        """主窗口关闭时调用，避免服务线程挂着。"""
        self._stop()
