# -*- coding: utf-8 -*-
"""内置浏览器层。"""

from .bridge import BridgeObject, bridge_source  # noqa: F401
from .page_runner import PageRunnerService, page_executor_factory  # noqa: F401
from .profile import ProfileManager, profile_manager  # noqa: F401

__all__ = [
    "BridgeObject", "bridge_source", "PageRunnerService",
    "page_executor_factory", "ProfileManager", "profile_manager",
]
