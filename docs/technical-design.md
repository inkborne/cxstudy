# CxStudy 技术设计与工程说明

> 适用版本：v0.1.2 ｜ 最后更新：2026-12-26 ｜ 关联：[README](../README.md)、[更新日志摘要](../CHANGELOG_SUMMARY.md)、[审计报告](audits/FIX_REPORT_2026-12-26_v0.1.2.md)

## 1. 系统定位与边界

CxStudy 是单进程 PySide6 桌面应用（Windows x64，PyInstaller onefile）。主进程内同时承载：Qt GUI 主线程、Scheduler 调度线程池/任务线程、Playwright/CDP 浏览器进程、内网 HTTP 服务（std @ ThreadingHTTPServer）、MCP 服务（ThreadingHTTPServer）以及独立启动的订单服务（app/orders）。所有持久化数据默认位于 exe 同级 `data/`。

- 默认只监听 `127.0.0.1`；内网共享需显式改 `web.host=0.0.0.0`。
- 项目不包含服务端数据库；学习通数据来自其公开页面/接口，完成状态以学习通服务端为准。
- 本项目**禁止商用**，仅为个人学习与技术研究提供；商业授权与合规责任见 DISCLAIMER.md。

## 2. 模块边界与依赖方向

```
ui (PySide6) ──信号/槽──> scheduler ──> engines(StudyEngine/Quiz/CourseSync) ──> chaoxing_api / browser(CDP)
     │                         │                         │
     └──> server/http_server <─┘                         └──> core(repo/db/crypto/bus/http/notify)
          ├─ student/admin/notice/order(独立) routes
          ├─ app/server/mcp_server.py (本机 MCP)
          └─ app/server/ip_access 相关逻辑（目前在 http_server.py，P1 待拆分）
orders ──> engines/account, course (仅登录+同步课程列表)
```

- `app/core/`：无 UI 依赖的基础层；SQLite 连接按线程隔离（thread-local），WAL 模式；加解密由 `crypto.box()` 负责。
- `app/engines/`：业务引擎；不直接操作 Qt 控件；通过 `core.bus` 发事件日志（EV_*）。
- `app/scheduler/`：单元队列与并发控制；只在主线程创建，状态读写持 `_lock`，UI 通过定时/信号获取快照。
- `app/browser/`：CDP 连接与页面执行器；所有页面动作最终必须回查服务端字段，不把“动作完成”当“任务完成”。
- `app/server/`：HTTP 服务、静态页、MCP；与 GUI 同进程，因此所有请求处理必须避免长时间 CPU/大 JSON 解析阻塞 GIL（章节聚合已改 SQL）。
- `app/ui/`：页面与主题 token；长耗时工作全部通过 `run_async`/线程/后台调度执行。

## 3. 关键执行时序

### 3.1 课程刷课链路

```
User/UI/MCP -> Scheduler.submit(account_id, course_ref)
  -> TaskUnit.waiting -> _pump -> running(worker thread)
    -> StudyEngine.precheck() : 读服务端 cards/progress，按 course/task 校准本地 done/pending
    -> for each pending task : dispatch(task)
         ├─ video/audio: CDP 页面播放（或 API/秒刷）-> 等待服务端确认 -> 回查 cards
         ├─ document/ppt/book: HTTP finishJob -> 失败回退 CDP 页面 -> 回查
         ├─ quiz/homework: Quiz engine 多来源作答 -> 提交 -> 回查
         ├─ discussion(insertbbs): bbscircle/groupweb -> urlToken -> addReplys
         ├─ survey(insertvote): 无头页逐题选择 -> 提交
         └─ signin: 签到接口/页面
    -> post-verify: 二次回查服务端；课程计数刷新
  -> unit finished/failed/cancelled; EV_RUN 广播 -> UI/通知
```

### 3.2 音频完成回调

`audio element ended` → `_play_video` 进度≥阈值 → `_notify_audio_completed()`：`Runtime.enable` 收集 `executionContextCreated` → 音频 frame 调 `proxy_completed()/ed_complete()` → 卡片 frame 兜底 `JC.completed(window._jobindex)` → `StudyEngine` 15s 轮询服务端确认。解决 `remote_not_confirmed`。

### 3.3 讨论题双通道

标准：`GET bbscircle/chapter` → 解析 `topicMainDiv[data]` → groupweb `replysList` → `urlToken` → `POST /pc/invitation/<uuid>/addReplys`。
旧版兼容：`data` 为空时用配置 `study.bbs_bbsid.<course_id>` → `getTopicList?kw=标题` 精确匹配 `uuid` → 拼 groupweb URL 同上。

### 3.4 查课/刷新链路

`学员打开 / → /api/lookup`（签发 scope）→ 渲染账号卡/运行状态/课程 → 展开课程 `GET /api/chapters?course_ref&scope`。手动「刷新进度」或每 5 分钟自动回源调用 `/api/refresh` → 服务端按账号冷却（60s）→ 只更新匹配课程计数 → 前端重拉已展开章节。**无 5 秒本地轮询**。

## 4. 状态模型

| 实体 | 状态 | 转移 |
|---|---|---|
| TaskUnit | queued → running → paused ↔ running → finished/failed/cancelled | `Scheduler.submit/pause/resume/stop/stop_all`；worker 完成回调 `_on_unit_done` |
| Task（学习通任务点） | pending → done / skipped / failed | `StudyEngine` 执行结果；预检校准可把假 done 重置 pending；失败重试受 `retry_times`、`fuse_failures` 约束 |
| 课程订单 | pending → approved / rejected；审核异常回退 pending | `approve_order` 防重入；仅 pending 可审；桌面端通过 Qt Signal 提交 Scheduler |
| IP 名单 | 正常 ↔ 黑名单 / 白名单 | 互斥；黑名单 302 提示页；白名单跳过限速/自动封禁；自动封禁为内存态 10 分钟 |
| 微信通知 | disabled/skipped/sent | 事件开关+去重窗口 30s；失败仅写日志不影响主流程 |

## 5. 数据与事务约定

- SQLite WAL；每线程独立连接；schema 迁移在 `db.init_db()` 内幂等执行（user_version + 数据回填）。
- 高并发写仅发生在主引擎线程/调度 worker，`Sync` 课程详情批量并发需注意 SQLite 写锁竞争（MCP `sync_courses_detail` 限制并发 ≤8）。
- 关键表：`account`、`course`、`chapter`、`task`、`snapshot`、`run_log`、`portal_visit`、`portal_ban`（自动/定时）、`ip_blacklist`、`ip_whitelist`、`study_order`、`web_user`、`web_session`、`config`、`bank_*`。
- 密码/密钥字段经 `crypto.box()` AES-GCM 加密；日志和 Web 输出不打印明文密码/Cookie/Token。

## 6. 线程与并发模型

- Qt GUI：仅主线程；后台结果通过 Qt Signal 回主线程（如 `_OrderSubmitSignal`、`EV_*`）。
- Scheduler：`_lock` 保护队列/运行表；`submit/pause/resume/stop` 线程安全；`live_scheduler_units()` 只读快照给 Web `/api/running`。
- HTTP/MCP：`ThreadingHTTPServer`，每请求一线程；访问 DB 用线程局部连接；禁用长时间阻塞（章节聚合 SQL、避免加载 task.extra 大字段）。
- CDP Runner：每次任务独立/受控浏览器，当前 `cdp_runner.py` 2568 行为最大单体，P1 拆分目标见 §9。

## 7. 安全模型与已知边界

- 发布包不含 `data/`、`secret.key`、数据库、日志；`.gitignore` 排除运行时目录。
- 学员查课：短期 account-bound scope；匿名姓名脱敏；不返回 uid/pwd_enc/Cookie。
- 后台：管理员/普通用户权限、首次登录改密、失败锁定倍投、会话落库可吊销、操作审计。
- **已知边界（非 P0 范围，按产品决定保留）**：`secret.key` 与 DB 同目录（目录级泄露可解密）；学员端口默认无鉴权、后台 token 走 query；自助下单保存学员凭据用于后续自动刷课。README/DISCLAIMER 已明确风险与禁止商用；公网部署前务必自行加固。
- MCP：仅回环、默认关闭；`mcp.enabled`/`mcp.allow_write`/`mcp.allow_delete` 分级；可选 Bearer；请求体 1MB 上限；写/删工具均有授权检查。

## 8. 错误处理与日志

- 核心路径禁止把“动作完成”当“服务端完成”；失败要么抛明确异常并写日志，要么返回带 error 的结构。
- 允许兜底的位置（通知、清理、UI 可选动画、第三方异常响应）可捕获宽异常，但必须记录或注明原因。
- 审计工具：`py tools/audit_exceptions.py` 列出所有 `except Exception: pass/continue` 静默兜底。2026-12-26 P1 收敛后：全部 app/ 模块静默兜底由 89 处降为 **0 处**，清理/关闭类 best-effort 异常统一改为 `logger.debug(..., exc_info=True)` 保留诊断信息；核心路径新增/修改代码不得新增静默兜底。

## 9. 可维护性与拆分路线（P1）

当前体量（P1 第一步后）：`http_server.py` ~2616 行（已拆出 `ip_access.py` ~390 行，含限速/自动封禁/黑名单白名单/手动封禁）、`cdp_runner.py` ~2570 行、`study.py` ~1900 行、`quiz.py` ~1450 行。后续拆分：
- http_server → `routes_student / routes_admin / ip_admin / rate_limit / server_lifecycle / static_store`（`ip_access.py` 已完成）；
- study → `precheck / dispatch / media / document / discussion / quiz_bridge / summary`；
- cdp_runner → `cdp_session / media_player / audio_hook / doc_reader / selectors`；
- quiz → `answer_sources / parser / submit / fallback`。
每步以测试全绿为准，不改变对外 HTTP/UI 协议。

## 10. 测试与发布门禁

- `py -m pytest` 全量 423 项通过（含 audit fixes 6 项、MCP 集成、HTTP 多端口、离屏 GUI）。
- 代码修改后：`compileall` → 全量 pytest → `build.bat` → `tools/package_release.ps1` → 校验 `.sha256.txt` → 解压 `--smoke`。
- 禁止提交 `data/`、`dist/`、`release/`、`_*.txt` 临时日志、Cookie、密钥或真实账号凭据。
