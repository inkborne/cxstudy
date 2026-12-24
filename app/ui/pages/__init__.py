# -*- coding: utf-8 -*-
"""pages 子包。"""

from .account_page import AccountPage  # noqa: F401
from .bank_page import BankPage  # noqa: F401
from .course_page import CoursePage  # noqa: F401
from .history_page import HistoryPage  # noqa: F401
from .monitor_page import MonitorPage  # noqa: F401
from .settings_page import SettingsPage  # noqa: F401
from .web_admin_page import WebAdminPage  # noqa: F401
from .ip_page import IpManagePage  # noqa: F401
from .order_page import OrderPage  # noqa: F401
from .web_settings_page import WebSettingsPage  # noqa: F401

__all__ = [
    "AccountPage", "BankPage", "CoursePage", "HistoryPage", "MonitorPage",
    "SettingsPage", "WebAdminPage", "WebSettingsPage", "OrderPage", "IpManagePage",
]
