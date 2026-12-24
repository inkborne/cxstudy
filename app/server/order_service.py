# -*- coding: utf-8 -*-
"""兼容转发：自助下单服务已独立到 app.orders.service。"""
from ..orders.service import *  # noqa: F401,F403
from ..orders import service as _s

set_order_start_handler = _s.set_order_start_handler
desktop_handler_ready = _s.desktop_handler_ready
login_and_list = _s.login_and_list
submit_order = _s.submit_order
ticket_orders = _s.ticket_orders
public_order = _s.public_order
admin_list = _s.admin_list
approve_order = _s.approve_order
reject_order = _s.reject_order
