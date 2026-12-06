# -*- coding: utf-8 -*-
"""UI 修复回归：配置页脏数据容错 + 题库导入校验。"""

from __future__ import annotations

import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.constants import DEFAULT_CONFIG  # noqa: E402
from app.core import db  # noqa: E402
from app.core.repo import BankRepo, ConfigRepo  # noqa: E402


def _qapp():
    app = QApplication.instance() or QApplication([])
    del app


class FakeMessageBox:
    infos: list = []
    warnings: list = []

    @classmethod
    def information(cls, _parent, title, text, *args, **kwargs):
        cls.infos.append((title, text))

    @classmethod
    def warning(cls, _parent, title, text, *args, **kwargs):
        cls.warnings.append((title, text))


class FakeFileDialog:
    open_path = ""
    save_path = ""

    @classmethod
    def getOpenFileName(cls, *args, **kwargs):
        return (cls.open_path, "")

    @classmethod
    def getSaveFileName(cls, *args, **kwargs):
        return (cls.save_path, "")


def test_settings_load_tolerates_dirty_values(tmp_path):
    """load() 遇脏配置值不抛异常且用默认值，SettingsPage 构造不崩。"""
    db.close_current()
    db.init_db(tmp_path / "ui_fix_settings.db")
    ConfigRepo.set("study.max_concurrency", "abc")      # 纯垃圾
    ConfigRepo.set("answer.min_delay", "1e999")          # float 溢出
    ConfigRepo.set("answer.bank_threshold", "nan")       # 非有限数值

    _qapp()
    from app.ui.pages import settings_page as module  # noqa: PLC0415

    # 构造即含 load()：任何脏值都不许抛 ValueError
    page = module.SettingsPage()
    assert (page._widgets["study.max_concurrency"].value()
            == int(float(DEFAULT_CONFIG["study.max_concurrency"])))
    assert (page._widgets["answer.min_delay"].value()
            == float(DEFAULT_CONFIG["answer.min_delay"]))
    assert (page._widgets["answer.bank_threshold"].value()
            == float(DEFAULT_CONFIG["answer.bank_threshold"]))
    # 干净值照常加载
    ConfigRepo.set("study.max_concurrency", "5")
    page.load()
    assert page._widgets["study.max_concurrency"].value() == 5
    page.close()
    db.close_current()


def test_bank_import_skips_bad_rows(tmp_path, monkeypatch):
    """导入逐行校验：坏行跳过并计数，好行入库，报告格式正确。"""
    db.close_current()
    db.init_db(tmp_path / "ui_fix_bank.db")

    _qapp()
    from app.ui.pages import bank_page as module  # noqa: PLC0415

    FakeMessageBox.infos = []
    FakeMessageBox.warnings = []

    payload = [
        {"qtype": "single", "stem": "好题一", "answer": "A", "options": ["甲", "乙"]},
        "not-a-dict",                                                   # 非 dict
        {"qtype": "single", "stem": "", "answer": "A", "options": []},  # 空题干
        {"qtype": "single", "stem": "空答案", "answer": "", "options": []},
        {"qtype": "multi", "stem": "字符串options", "answer": "AB",
         "options": "甲,乙"},                                           # options 不是列表
        {"qtype": "weird", "stem": "任意题型", "answer": "B", "options": []},
        {"qtype": "judge", "stem": "好题二", "answer": "对", "options": []},
    ]
    json_path = tmp_path / "bank.json"
    json_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def fake_async(fn, on_done=None, on_error=None, *args, **kwargs):
        try:
            result = fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            if on_error:
                on_error(str(exc))
            return None
        if on_done:
            on_done(result)
        return None

    monkeypatch.setattr(module, "QMessageBox", FakeMessageBox)
    FakeFileDialog.open_path = str(json_path)
    monkeypatch.setattr(module, "QFileDialog", FakeFileDialog)
    monkeypatch.setattr(module, "run_async", fake_async)

    page = module.BankPage()
    page.import_file()

    assert BankRepo.count() == 2
    stems = {r["stem_raw"] for r in BankRepo.all_records()}
    assert stems == {"好题一", "好题二"}
    assert FakeMessageBox.infos == [("导入完成", "已导入 2 条（跳过 5 条坏数据）")]
    page.close()
    db.close_current()


def test_bank_export_reports_permission_error(tmp_path, monkeypatch):
    """导出写文件失败（PermissionError/OSError）给用户提示，不裸抛。"""
    db.close_current()
    db.init_db(tmp_path / "ui_fix_bank_export.db")
    BankRepo.add("single", "题干", "题干", ["甲"], "A", "import")

    _qapp()
    from app.ui.pages import bank_page as module  # noqa: PLC0415

    FakeMessageBox.infos = []
    FakeMessageBox.warnings = []

    # 父路径是一个文件 → 打开必失败（OSError 子类）
    blocker = tmp_path / "blocker.txt"
    blocker.write_text("x", encoding="utf-8")
    bad_path = str(blocker / "out.csv")

    monkeypatch.setattr(module, "QMessageBox", FakeMessageBox)
    FakeFileDialog.save_path = bad_path
    monkeypatch.setattr(module, "QFileDialog", FakeFileDialog)

    page = module.BankPage()
    page.export_file()   # 不抛异常即通过

    assert FakeMessageBox.warnings and "导出失败" in FakeMessageBox.warnings[0][0]
    page.close()
    db.close_current()


def test_import_normalizes_qtype_aliases_and_numeric_answer():
    """开源前补强：中文/数字题型归一化，JSON 数字型 answer 不再按坏行丢弃。"""
    _qapp()
    from app.ui.pages.bank_page import BankPage  # noqa: PLC0415

    B = BankPage._build_import_item
    # 中文题型标签
    assert B("题干", "A", ["甲", "乙"], "单选题", "import")["qtype"] == "single"
    assert B("题干", "AC", ["甲"], "多选", "import")["qtype"] == "multi"
    assert B("题干", "对", [], "判断题", "import")["qtype"] == "judge"
    assert B("题干", "答案", [], "简答题", "import")["qtype"] == "essay"
    # 学习通数字编号（0单选/1多选/2填空/3判断/4简答）
    assert B("题干", "A", ["甲"], 0, "import")["qtype"] == "single"
    assert B("题干", "x", [], 2, "import")["qtype"] == "fill"
    # 英文变体
    assert B("题干", "AB", ["甲"], "multiple", "import")["qtype"] == "multi"
    assert B("题干", "T", [], "truefalse", "import")["qtype"] == "judge"
    # 数字型 answer 转文本（判断题 1/0 常见）
    assert B("题干", 1, [], "判断", "import")["answer"] == "1"
    # 不认识的题型仍然拒绝
    assert B("题干", "A", ["甲"], "画图题", "import") is None
