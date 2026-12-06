# -*- coding: utf-8 -*-
"""配置页答题来源开关回归。"""

from __future__ import annotations

import os
import json

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QCheckBox  # noqa: E402

from app.core import db  # noqa: E402
from app.core.repo import ConfigRepo  # noqa: E402


def test_settings_exposes_independent_local_online_ai_switches(tmp_path):
    db.close_current()
    db.init_db(tmp_path / "settings_modes.db")

    app = QApplication.instance() or QApplication([])
    from app.ui.pages.settings_page import SettingsPage

    page = SettingsPage()
    assert page.use_local.isChecked()
    assert page.use_online.isChecked()
    assert page.use_ai.isChecked()
    assert page.use_daxue.isChecked()
    assert "未登录" in page.daxue_status.text()

    page.use_online.setChecked(False)
    page.use_ai.setChecked(False)
    page.save()
    assert ConfigRepo.get("answer.use_local") == "1"
    assert ConfigRepo.get("answer.use_online") == "0"
    assert ConfigRepo.get("answer.use_ai") == "0"
    assert not page.ai_model_edit.isEnabled()
    # AI 关闭时只禁用 key 输入框；「显示」复选框必须保持可用——
    # 否则点「显示」毫无反应（用户实测 bug：显示密钥点击没效果）
    assert not page._widgets["answer.ai_key"].isEnabled()
    show_cb = page.ai_key_container.findChildren(QCheckBox)[0]
    assert show_cb.isEnabled(), "AI 关闭时「显示」复选框仍应可点击查看已存 key"

    page.use_local.setChecked(False)
    page.use_daxue.setChecked(True)
    page.save()
    assert ConfigRepo.get("answer.use_local") == "0"
    assert ConfigRepo.get("answer.use_daxuesoutijiang") == "1"

    ConfigRepo.set_many({
        "answer.daxuesoutijiang_cookie": json.dumps(
            {"DXUSS": "token"}, ensure_ascii=False),
        "answer.daxuesoutijiang_name": "测试用户",
    })
    page.load()
    assert "已登录：测试用户" in page.daxue_status.text()

    page.close()
    app.processEvents()
    db.close_current()


def test_default_sources_are_all_enabled_with_free_sources_available():
    """默认三个开关都开，执行顺序固定为本地 → 在线 → AI。"""
    from app.constants import DEFAULT_CONFIG

    assert DEFAULT_CONFIG["answer.use_local"] == "1"
    assert DEFAULT_CONFIG["answer.use_online"] == "1"
    assert DEFAULT_CONFIG["answer.use_ai"] == "1"
    # 默认在线接口必须至少配了一个免费源
    from app.constants import DEFAULT_ONLINE_SEARCHERS

    assert DEFAULT_ONLINE_SEARCHERS, "默认在线搜题接口不能为空"
    names = {s.get("name") for s in DEFAULT_ONLINE_SEARCHERS}
    assert "icodef" in names
    parsers = {
        str(s.get("parser") or "").lower() for s in DEFAULT_ONLINE_SEARCHERS
    }
    assert "daxuesoutijiang" not in parsers


def test_generic_searcher_editor_removes_legacy_daxue_entries():
    from app.ui.pages.bank_page import BankPage

    rows = [
        {"name": "大学搜题酱", "parser": "daxuesoutijiang", "url": "x"},
        {"name": "icodef", "parser": "icodef", "url": "y"},
        "invalid",
    ]
    assert BankPage._generic_searchers(rows) == [rows[1]]


def test_last_answer_source_cannot_be_disabled(tmp_path):
    db.close_current()
    db.init_db(tmp_path / "settings_switch_guard.db")
    app = QApplication.instance() or QApplication([])
    from app.ui.pages.settings_page import SettingsPage

    page = SettingsPage()
    page.use_online.setChecked(False)
    page.use_ai.setChecked(False)
    page.use_daxue.setChecked(False)
    page.use_local.setChecked(False)

    assert page.use_local.isChecked()
    assert ConfigRepo.get("answer.use_local") == "1"
    page.close()
    app.processEvents()
    db.close_current()


def test_bank_page_displays_answer_with_option_text():
    from app.ui.pages.bank_page import BankPage

    assert BankPage._format_answer({
        "qtype": "single",
        "options": ["甲", "乙", "丙"],
        "answer": "B",
    }) == "B. 乙"
    assert BankPage._format_answer({
        "qtype": "multi",
        "options": ["甲", "乙", "丙"],
        "answer": "AC",
    }) == "A. 甲 / C. 丙"


def test_bank_page_refresh_picks_up_background_answer_writes(tmp_path):
    from app.core.repo import BankRepo
    from app.ui.pages.bank_page import BankPage
    from app.core.textutil import normalize

    db.close_current()
    db.init_db(tmp_path / "bank_refresh.db")
    app = QApplication.instance() or QApplication([])
    BankRepo.add(
        qtype="single",
        stem_raw="第一题",
        stem_clean=normalize("第一题"),
        options=["甲", "乙"],
        answer="A",
        source="daxuesoutijiang",
    )
    page = BankPage()
    assert page.table.rowCount() == 1

    BankRepo.add(
        qtype="fill",
        stem_raw="第二题",
        stem_clean=normalize("第二题"),
        options=[],
        answer="第二题答案",
        source="daxuesoutijiang",
    )
    page.refresh_bank_tables()
    assert page.table.rowCount() == 2
    assert "2" in page.count_label.text()

    page.close()
    app.processEvents()
    db.close_current()
