# 2026-12-28 功能调整记录

## 核查为已具备的功能
- MCP 服务：`app/server/mcp_server.py`，共 25 个工具（状态/账号/课程/运行/日志/队列/IP 名单/课程同步/筛选/勾选/启动刷课/删除等），默认关闭、仅本机、写入与删除分别受 `mcp.allow_write` / `mcp.allow_delete` 控制。
- IP 黑名单/白名单：`app/core/db.py` 的 `ip_blacklist` / `ip_whitelist` 表、`app/server/ip_access.py` 判定与持久化、桌面端「IP管理系统」和网页端 `/api/admin/ip/*`、MCP 工具均已具备。
- 音频/讨论任务：`TaskType.AUDIO` / `TaskType.DISCUSSION` 已定义；`insertaudio` 映射为音频并由 CDP 播放器按音频元素播放上报；`insertbbs` 走 `StudyEngine._do_bbs()` 回帖接口并回查服务端确认。

## 本次移除：自助下单与订单审核
- 删除 `app/orders/` 整个独立下单服务、`app/ui/pages/order_page.py`、`app/server/order_service.py`。
- 桌面端：移除 `main_window.py` 的「自助下单」页签、`_OrderSubmitSignal`、订单提交回执处理函数；`pages/__init__.py` 移除 `OrderPage` 导出。
- Web 服务 `app/server/http_server.py`：移除 `order` 角色、`_order_*` 接口与限速、`_order_httpd` / `_order_port` / `get_order_port()`、`order_port` 参数与配置项、相关启停/回滚逻辑。
- MCP `get_server_status` 移除 order 端口项。
- 数据库：移除 `study_order` 表 DDL；`repo.py` 移除 `OrderRepo`；`constants.py` 移除 `web.order_port`。
- 后台管理页 `admin.html`：移除订单审核页签/面板/请求代码、自助下单端口输入与端口提示逻辑。
- 打包 spec：移除 `app/orders/static/*.html` 数据项。
- 测试：删除 `tests/test_order_system.py`；更新 `test_index_page_ui.py`（断言订单 UI 已不存在）和 `test_web_settings_page.py`（断言不再提供 `get_order_port`）。

## 验证
- `python -m compileall -q app main.py` → exit 0
- `pytest tests` → 416 项全部通过
- `dist\` 未重新打包，仍在运行的刷课进程未受影响；下次构建后生效。
