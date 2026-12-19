# -*- coding: utf-8 -*-
"""题库管理页：本地题库导入导出、错题本、在线搜题接口配置。"""

from __future__ import annotations

import csv
import json

from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...constants import DEFAULT_ONLINE_SEARCHERS
from ...core.bus import emit_log
from ...core.repo import BankRepo, ConfigRepo, WrongRepo
from ...core.textutil import (
    infer_qtype,
    normalize,
    resolve_option_letters,
    split_options,
)
from ..theme import attach_empty_hint
from ..workers import run_async


class BankPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._build()
        self.reload()

    def showEvent(self, event) -> None:  # noqa: N802
        """页面每次被切回来时刷新，后台自动写入的答案不会停留在旧表格。"""
        super().showEvent(event)
        self.refresh_bank_tables()

    # ---------------------------------------------------------- 布局
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 18)
        root.setSpacing(12)

        bar = QHBoxLayout()
        title = QLabel("题库与搜题")
        title.setObjectName("pageTitle")
        bar.addWidget(title)
        self.count_label = QLabel("—")
        self.count_label.setObjectName("pageSubtitle")
        # 动态计数文本（“共 N 条 · 旧缓存已隔离 N 条”）固定宽度，
        # 不随数字位数推挤右侧按钮
        self.count_label.setFixedWidth(280)
        bar.addWidget(self.count_label)
        bar.addStretch(1)
        self.btn_refresh = QPushButton("刷新题库")
        self.btn_refresh.clicked.connect(self.reload)
        self.btn_refresh.setToolTip("重新读取后台答题时自动写入的本地题库")
        self.btn_import = QPushButton("导入题库")
        self.btn_import.clicked.connect(self.import_file)
        self.btn_export = QPushButton("导出题库")
        self.btn_export.clicked.connect(self.export_file)
        self.btn_clear = QPushButton("清空题库")
        self.btn_clear.setObjectName("danger")
        self.btn_clear.clicked.connect(self.clear_bank)
        for b in (self.btn_refresh, self.btn_import, self.btn_export, self.btn_clear):
            bar.addWidget(b)
        root.addLayout(bar)

        self.tabs = QTabWidget()
        # 题库
        bank_tab = QWidget()
        bl = QVBoxLayout(bank_tab)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["题型", "题干", "答案", "来源", "命中"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        bl.addWidget(self.table)
        self._table_hint = attach_empty_hint(self.table, "题库为空，点右上「导入题库」补充")
        self.tabs.addTab(bank_tab, "本地题库")

        # 错题本
        wrong_tab = QWidget()
        wl = QVBoxLayout(wrong_tab)
        self.wrong_table = QTableWidget(0, 4)
        self.wrong_table.setHorizontalHeaderLabels(["题干", "作答", "来源", "时间"])
        self.wrong_table.verticalHeader().setVisible(False)
        self.wrong_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.wrong_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        wl.addWidget(self.wrong_table)
        self._wrong_hint = attach_empty_hint(self.wrong_table, "暂无错题记录")
        self.tabs.addTab(wrong_tab, "错题本")

        # 搜题接口
        api_tab = QWidget()
        al = QVBoxLayout(api_tab)
        al.addWidget(QLabel(
            "通用在线搜题接口（JSON 数组）：每项含 name / url / method / "
            "parser / enabled，url 内用 {q} 占位题干。按数组顺序轮询。\n"
            "大学搜题酱已移至“配置中心 → 大学搜题酱”独立管理，"
            "不会出现在此列表中。"))
        self.api_edit = QPlainTextEdit()
        self.api_edit.setObjectName("logView")
        # 用户一旦动了文本就标记脏，reload() 不再覆盖未保存的编辑。
        self._api_dirty = False
        self.api_edit.textChanged.connect(self._on_api_edited)
        al.addWidget(self.api_edit, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        btn_save = QPushButton("保存接口配置")
        btn_save.setObjectName("primary")
        btn_save.clicked.connect(self.save_searchers)
        row.addWidget(btn_save)
        al.addLayout(row)
        self.tabs.addTab(api_tab, "在线搜题接口")
        root.addWidget(self.tabs, 1)
        self.tabs.currentChanged.connect(self._animate_tab_switch)

    def _animate_tab_switch(self, _index: int) -> None:
        try:
            from ..anim import fade_in_page

            fade_in_page(self.tabs.currentWidget())
        except Exception:
            pass

    # ---------------------------------------------------------- 渲染
    def reload(self) -> None:
        self.refresh_bank_tables()

        # 用户正在编辑接口 JSON 时不要覆盖（刷新按钮/导入完成都会走到这里）。
        if getattr(self, "_api_dirty", False):
            return
        raw = ConfigRepo.get("answer.searchers")
        if raw:
            try:
                data = json.loads(raw)
            except (TypeError, ValueError):
                self._set_api_text(raw)
            else:
                generic = self._generic_searchers(data)
                text = json.dumps(generic, ensure_ascii=False, indent=2)
                self._set_api_text(text)
                if generic != data:
                    # 旧版本可能把大学搜题酱写在通用接口数组里；打开页面时
                    # 自动迁移到独立配置项，避免两套开关互相干扰。
                    ConfigRepo.set(
                        "answer.searchers",
                        json.dumps(generic, ensure_ascii=False),
                    )
        else:
            self._set_api_text(
                json.dumps(DEFAULT_ONLINE_SEARCHERS, ensure_ascii=False, indent=2))

    def _set_api_text(self, text: str) -> None:
        self.api_edit.setPlainText(text)
        self._api_dirty = False

    def refresh_bank_tables(self) -> None:
        """只刷新题库和错题表，不覆盖用户尚未保存的接口 JSON。"""
        records = BankRepo.all_records()
        text = f"共 {len(records)} 条"
        legacy = BankRepo.legacy_count()
        if legacy:
            text += f" · 旧缓存已隔离 {legacy} 条"
        self.count_label.setText(text)
        self.table.setRowCount(len(records))
        for row, r in enumerate(records):
            cells = [
                r["qtype"],
                r["stem_raw"][:160],
                self._format_answer(r),
                r["source"],
                str(r["hit_count"]),
            ]
            # 截断显示的单元格挂 tooltip，悬停可看全文（否则答案/来源被切掉看不全）
            fulls = [r["qtype"], r["stem_raw"], self._format_answer(r),
                     r["source"], str(r["hit_count"])]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(str(text))
                if len(str(fulls[col])) > len(str(text)):
                    item.setToolTip(str(fulls[col]))
                self.table.setItem(row, col, item)

        wrongs = WrongRepo.list_all()
        self.wrong_table.setRowCount(len(wrongs))
        for row, w in enumerate(wrongs):
            cells = [(w["stem"] or "")[:160], w["my_answer"], w["source"], w["created_at"]]
            fulls = [(w["stem"] or ""), w["my_answer"], w["source"], w["created_at"]]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(str(text))
                if len(str(fulls[col])) > len(str(text)):
                    item.setToolTip(str(fulls[col]))
                self.wrong_table.setItem(row, col, item)
        self._table_hint.refresh()
        self._wrong_hint.refresh()

    def _on_api_edited(self) -> None:
        self._api_dirty = True

    @staticmethod
    def _generic_searchers(data) -> list:
        if not isinstance(data, list):
            return []
        return [
            item for item in data
            if isinstance(item, dict)
            and str(item.get("parser") or "").lower() != "daxuesoutijiang"
        ]

    @staticmethod
    def _format_answer(record: dict) -> str:
        answer = str(record.get("answer") or "")
        qtype = str(record.get("qtype") or "").lower()
        options = [str(x) for x in (record.get("options") or [])]
        if qtype not in (
                "single", "multi", "multiple", "单选", "多选",
                "单选题", "多选题") or not options:
            return answer
        letters = resolve_option_letters(
            answer, options,
            multi=qtype in ("multi", "multiple", "多选", "多选题"))
        if not letters:
            return answer
        texts = []
        for letter in letters:
            idx = "ABCDEFGH".find(letter)
            if 0 <= idx < len(options):
                texts.append(f"{letter}. {options[idx]}")
        return " / ".join(texts) if texts else answer

    # ---------------------------------------------------------- 导入导出
    # 导入白名单：只收标准题型，脏数据一律跳过并计数
    QTYPE_WHITELIST = {"single", "multi", "judge", "fill", "essay"}
    #: 题型别名归一：公开用户的题库文件里什么写法都有——中文标签（单选题）、
    #: 英文变体（multiple/truefalse）、学习通数字编号（0单选/1多选/2填空/3判断/4简答）。
    #: 全部先归一成英文枚举再进白名单，别让「单选」这种正常写法被当坏行丢掉。
    QTYPE_ALIASES = {
        "single": "single", "singlechoice": "single", "单选": "single",
        "multi": "multi", "multiple": "multi", "多选": "multi",
        "judge": "judge", "truefalse": "judge", "true_false": "judge", "判断": "judge",
        "fill": "fill", "blank": "fill", "填空": "fill",
        "essay": "essay", "简答": "essay", "论述": "essay", "主观": "essay",
        "0": "single", "1": "multi", "2": "fill", "3": "judge", "4": "essay",
    }

    @classmethod
    def _normalize_qtype(cls, qtype, options) -> str:
        """题型归一：空值按选项推断，别名查表，查不到原样返回交给白名单判罚。"""
        raw = str(qtype or "").strip().lower()
        if not raw:
            return infer_qtype(options)
        return (cls.QTYPE_ALIASES.get(raw)
                or cls.QTYPE_ALIASES.get(raw.rstrip("题"))
                or raw)

    @classmethod
    def _build_import_item(cls, stem, answer, options, qtype, source: str) -> dict | None:
        """逐行校验导入数据；坏行返回 None，由调用方计数跳过，避免脏数据入库。"""
        if not isinstance(stem, str) or not stem.strip():
            return None
        # JSON 数字型 answer（判断题常见 1/0、选项序号）转文本，不算坏行
        if isinstance(answer, (int, float)) and not isinstance(answer, bool):
            answer = str(answer)
        if not isinstance(answer, str) or not answer.strip():
            return None
        if not isinstance(options, list) or not all(isinstance(o, str) for o in options):
            return None
        qtype = cls._normalize_qtype(qtype, options)
        if qtype not in cls.QTYPE_WHITELIST:
            return None
        return {
            "qtype": qtype,
            "stem_raw": stem,
            "stem_clean": normalize(stem),
            "options": options,
            "answer": answer,
            "source": source,
        }

    def import_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择题库文件", "", "题库文件 (*.csv *.json *.txt);;所有文件 (*.*)"
        )
        if not path:
            return

        def _parse():
            items: list[dict] = []
            skipped = 0   # 坏行计数
            if path.lower().endswith(".json"):
                with open(path, encoding="utf-8-sig") as fh:
                    data = json.loads(fh.read())
                if isinstance(data, dict):
                    data = data.get("items") or data.get("data") or []
                for row in data:
                    if not isinstance(row, dict):
                        skipped += 1   # 坏行：不是对象
                        continue
                    item = self._build_import_item(
                        row.get("stem") or row.get("question"),
                        row.get("answer"),
                        row.get("options"),
                        row.get("qtype"),
                        row.get("source") or "import",
                    )
                    if item is None:
                        skipped += 1   # 坏行：字段缺失/类型不对/qtype 不在白名单
                        continue
                    items.append(item)
            else:
                with open(path, encoding="utf-8-sig", newline="") as fh:
                    for row in csv.reader(fh):
                        if not row or len(row) < 2:
                            continue
                        if row[0].strip().lower() in ("qtype", "题型"):
                            continue  # 跳过表头
                        qtype, stem = row[0].strip(), row[1].strip()
                        # 三种历史格式都要能吃：
                        #   新导出 5 列  qtype,stem,options(JSON),answer,source
                        #   旧导出 4 列  qtype,stem,answer,source
                        #   手工模板 4 列 qtype,stem,answer,options
                        options: list = []
                        source = "import"
                        answer = ""
                        if len(row) >= 3:
                            answer = row[2].strip()
                        if len(row) >= 3 and row[2].strip().startswith("["):
                            try:
                                parsed = json.loads(row[2])
                            except ValueError:
                                parsed = None
                            if isinstance(parsed, list):
                                options = [str(x) for x in parsed]
                                answer = row[3].strip() if len(row) > 3 else ""
                                source = (row[4].strip() or "import") if len(row) > 4 else "import"
                        if not options and len(row) > 3:
                            tail = row[3].strip()
                            if tail.lower() in ("import", "online", "ai", "human", "page",
                                                "icodef", "lyck6", "daxuesoutijiang"):
                                source = tail.lower()   # 旧导出的 source 列
                            else:
                                options = split_options(tail)
                        item = self._build_import_item(
                            stem, answer, options, qtype, source)
                        if item is None:
                            skipped += 1   # 坏行
                            continue
                        items.append(item)
            added = BankRepo.add_many(items)
            return added, skipped

        run_async(_parse, on_done=self._after_import,
                  on_error=lambda msg: QMessageBox.warning(self, "导入失败", msg))

    def _after_import(self, result) -> None:
        added, skipped = result
        self.reload()
        emit_log("INFO", "bank", f"题库导入 {added} 条（跳过 {skipped} 条坏数据）")
        QMessageBox.information(
            self, "导入完成", f"已导入 {added} 条（跳过 {skipped} 条坏数据）")

    def export_file(self) -> None:
        # 代码直接写盘，**不走系统保存对话框**：Windows 原生对话框在部分机器上会误报
        # 「没有权限保存到此位置」（UAC 重定向误判）把导出挡掉。桌面优先，失败依次退到
        # 应用导出目录、临时目录。
        import tempfile  # noqa: PLC0415
        from pathlib import Path  # noqa: PLC0415

        from PySide6.QtCore import QStandardPaths  # noqa: PLC0415
        from ...paths import EXPORT_DIR  # noqa: PLC0415

        try:
            rows = BankRepo.export_rows()
        except Exception as exc:  # noqa: BLE001
            emit_log("ERROR", "bank", f"题库导出失败（取数据）：{exc}")
            QMessageBox.warning(self, "导出失败", f"读取题库失败：{exc}")
            return

        desktop = QStandardPaths.writableLocation(QStandardPaths.DesktopLocation)
        candidates = []
        if desktop:
            candidates.append(Path(desktop) / "题库导出.csv")
        candidates.append(Path(EXPORT_DIR) / "题库导出.csv")
        candidates.append(Path(tempfile.gettempdir()) / "题库导出.csv")

        last_err: Exception | None = None
        for path in candidates:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                with open(path, "w", encoding="utf-8-sig", newline="") as fh:
                    writer = csv.writer(fh)
                    # 第 3 列是选项 JSON：不导出 options 的话，导出再导入
                    # 选项文本就永久丢失，字母答案无法还原成正文。
                    writer.writerow(["qtype", "stem", "options", "answer", "source"])
                    writer.writerows(rows)
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                continue
            emit_log("INFO", "bank", f"题库导出到 {path}")
            QMessageBox.information(self, "导出完成", f"已导出到：\n{path}")
            return
        emit_log("ERROR", "bank", f"题库导出失败：{last_err}")
        QMessageBox.warning(self, "导出失败", f"所有位置都无法写入：{last_err}")

    def clear_bank(self) -> None:
        if QMessageBox.question(self, "确认", "清空本地题库？此操作不可撤销") != QMessageBox.Yes:
            return
        BankRepo.clear()
        self.reload()

    # ---------------------------------------------------------- 搜题接口
    def save_searchers(self) -> None:
        text = self.api_edit.toPlainText().strip()
        try:
            data = json.loads(text)
            if not isinstance(data, list):
                raise ValueError("顶层必须是数组")
            for item in data:
                if not isinstance(item, dict) or "url" not in item:
                    raise ValueError("每项必须是对象且包含 url")
        except ValueError as exc:
            QMessageBox.warning(self, "格式错误", str(exc))
            return
        generic = self._generic_searchers(data)
        removed = len(data) - len(generic)
        data = generic
        ConfigRepo.set("answer.searchers", json.dumps(data, ensure_ascii=False))
        self._api_dirty = False
        emit_log("INFO", "bank", f"在线搜题接口已更新（{len(data)} 个）")
        extra = (
            "\n大学搜题酱请在“配置中心”独立配置，已从通用列表移除。"
            if removed else ""
        )
        QMessageBox.information(
            self, "已保存", f"搜题接口配置已更新{extra}")
