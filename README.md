# CxStudy

<div align="center">

<a href="https://github.com/inkborne/cxstudy/releases/latest"><img alt="Latest Release" src="https://img.shields.io/github/v/release/inkborne/cxstudy?display_name=tag&label=release&style=flat-square"></a>
<a href="https://github.com/inkborne/cxstudy/actions/workflows/windows-ci.yml"><img alt="Windows CI" src="https://github.com/inkborne/cxstudy/actions/workflows/windows-ci.yml/badge.svg?branch=main"></a>
<a href="LICENSE"><img alt="License: PolyForm Noncommercial 1.0.0" src="https://img.shields.io/github/license/inkborne/cxstudy?style=flat-square&color=16A34A"></a>
<img alt="Version 0.1.2" src="https://img.shields.io/badge/version-0.1.2-2563EB?style=flat-square">
<br>
<img alt="Windows 10/11 x64" src="https://img.shields.io/badge/Windows-10%2F11_x64-0078D4?style=flat-square&logo=windows11&logoColor=white">
<img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white">
<img alt="PySide6" src="https://img.shields.io/badge/PySide6-6.12-41CD52?style=flat-square&logo=qt&logoColor=white">
<img alt="SQLite" src="https://img.shields.io/badge/SQLite-Local_DB-003B57?style=flat-square&logo=sqlite&logoColor=white">
<img alt="MCP" src="https://img.shields.io/badge/MCP-Streamable_HTTP-7C3AED?style=flat-square">
<br>
<img alt="423 tests" src="https://img.shields.io/badge/tests-423_passed-16A34A?style=flat-square">
<img alt="Single-file EXE" src="https://img.shields.io/badge/package-Single--File_EXE-475569?style=flat-square">
<img alt="Multi-account" src="https://img.shields.io/badge/scheduling-Multi--Account-2563EB?style=flat-square">
<img alt="Deployment" src="https://img.shields.io/badge/部署-Windows_桌面端_%2B_内网_Web-0284C7?style=flat-square">
<a href="https://github.com/inkborne/cxstudy/releases"><img alt="Total downloads" src="https://img.shields.io/github/downloads/inkborne/cxstudy/total?style=flat-square&label=downloads&color=2563EB"></a>

</div>

**CxStudy 是一款面向 Windows 的桌面端课程学习管理与自动化刷课工具**：内置多账号调度、课程同步、视频/音频/文档/测验/讨论等任务处理、学习进度追踪、内网查课网页、自助下单系统、IP 访问控制，以及可供 AI 客户端接入的本地 **MCP Server**。单文件 EXE 开箱即用，数据全部保存在本机。

> [!CAUTION]
> **禁止商用 / 禁止未经授权的商业运营。** 本项目仅面向个人学习与技术研究，不得用于代刷、代考、收费刷课、向他人兜售课程进度或其他商业/营利用途；不得运营方以本项目托管陌生学生的账号密码。商业使用、机构部署或二次分发请先联系维护者取得书面授权。
>
> **重要风险提示**：① `data/secret.key` 与 `data/cxstudy.db` 位于同一目录，拿到整个 `data/` 即可解密其中保存的账号密码与 Cookie，请务必保护本机与备份；② 学员查课端口默认无口令、后台口令通过 URL query 传递，默认仅适合可信内网，**禁止直接暴露到公网**；③ 自助下单会接收并保存学员账号凭据用于自动刷课，运营方须自行取得用户明确授权并承担个人信息保护责任；④ 自动化操作可能导致账号处罚或进度回滚，详见 [DISCLAIMER.md](DISCLAIMER.md)。

> [!WARNING]
> **使用前请务必阅读 [完整免责声明、风险提示与使用责任](DISCLAIMER.md)。**
> 自动化操作可能违反学习通平台规则、学校制度或适用法律，并可能导致账号处罚、进度回滚或学业处分。程序不保证答案、完成状态或成绩的准确性，使用风险由使用者自行承担；首次运行必须勾选同意该声明。

[**⬇️ 下载最新版本**](https://github.com/inkborne/cxstudy/releases/latest) ·
[更新日志](CHANGELOG.md) ·
[v0.1.2 发布说明](docs/release-notes/v0.1.2.md) ·
[免责声明](DISCLAIMER.md) ·
[安全审计与修复报告](docs/audits/FIX_REPORT_2026-12-26_v0.1.2.md)

---

## ✨ 核心亮点

| 模块 | 能力 |
| --- | --- |
| **多账号与调度** | 账号密码 / 内置浏览器登录、Cookie 会话保活、多账号并发队列、暂停/继续/停止、失败重试与账号熔断、定时刷课（支持跨夜） |
| **课程同步与筛选** | 课程列表 → 章节树 → 任务点全链路同步；关键词/状态/未完成筛选；批量勾选参刷课程 |
| **全类型任务处理** | 视频、音频、文档/PPT/PDF、电子书、章节测验/作业、讨论题、问卷/投票、签到 |
| **页面级真实自动化** | 随包 Chromium + CDP 控制真实播放器：倍速播放、进度上报、播放完成回调、失败回退，全程回查学习通服务端确认 |
| **智能答题引擎** | 本地题库、通用在线搜题、AI 答题、大学搜题酱多来源可配置，逐级降级并至少保留一个来源 |
| **内网查课系统** | 学员免口令查进度（默认 8600）；独立管理后台（默认 8601）；查课页带运行状态、章节详情、二维码分享与自动刷新 |
| **自助下单系统** | 独立学员下单页（默认 8888）与审核后台 `/review`；审核通过后通过 Qt Signal 自动进入刷课队列 |
| **IP 访问控制** | 黑名单 / 白名单、令牌桶限速、自动封禁 10 分钟、访问记录与统计；黑名单提示页（默认 8602） |
| **MCP Server** | 本机 Streamable HTTP MCP（默认 `127.0.0.1:8765/mcp`），30 个查询/写入/删除工具，AI 客户端可安全受控接入 |
| **可观测与通知** | 运行监控实时显示当前任务点、耗时与进度；历史日志、CSV 导出、课程小结、Server酱微信推送 |
| **稳定性与安全** | 本地 SQLite + AES-256-GCM 加密存储、Profile 隔离、管理员分权、会话落库、审计日志、并发与请求体边界防护 |

---

## 🖼️ 界面预览

**桌面端 · 深色主题**

![CxStudy 桌面端课程页](docs/screenshots/gui_0_course.png)

**桌面端 · 浅色主题**

![CxStudy 浅色主题](docs/screenshots/light/gui_0_course.png)

**学员查课页 · 运行状态与章节进度**（演示数据预览）

<p align="center">
  <img src="docs/screenshots/web_student_live_preview.png" alt="学员查课页预览" width="360">
</p>

**查询系统设置 / 后台管理**

| 内网查课系统设置 | 后台管理控制台 |
| --- | --- |
| ![查询系统设置](docs/screenshots/gui_6_web_settings.png) | ![后台系统管理](docs/screenshots/gui_7_web_admin.png) |

> 界面支持深色 / 浅色双主题跟随系统，统一语义 token 生成配色、间距、圆角与字号。

---

## 🧩 功能全景

### 1. 桌面端

- **账号管理**：账号密码登录、内置浏览器登录/扫码、多账号 Profile 隔离、Cookie 加密保存、自动重登、会话有效性校验、定时保活、账号备注编辑。
- **课程管理**：同步学习通课程列表、章节与任务点；支持单课同步与批量并发同步；按关键词、状态、未完成筛选；显示每章进度与「下一章」提示。
- **刷课调度**：桌面端任务队列、最大并发账号数、暂停/继续/停止/全部停止、任务重试、连续失败熔断、失败原因与跳过原因小结。
- **运行监控**：实时展示正在运行的账号/课程/当前任务点/耗时/完成数；全局课程进度与任务点进度统计。
- **题库与答题**：本地题库导入/导出、错题本、通用在线接口、AI 模型配置、大学搜题酱登录态管理。
- **配置中心**：运行参数、媒体播放与秒刷、答题来源、同步策略、浏览器 UA、主题外观、定时刷课、Server酱通知、MCP 服务一站式配置；开关类设置即时生效。
- **历史与导出**：历史日志检索、按账号/模块/级别筛选、CSV 导出、课程级与账号级进度摘要。

### 2. 任务类型支持

| 类型 | 模块标识 | 处理策略 |
| --- | --- | --- |
| **视频** | `insertvideo` | 真实页面播放（CDP 控制/倍速）或 HTTP 秒刷 / API 上报；失败自动回退页面；服务端确认后完成 |
| **音频** | `insertaudio` / `.wav .mp3 .m4a` | 页面播放并在音频 iframe 执行上下文触发 `proxy_completed → ed_complete → JC.completed(jobindex)`，解决播完不记账 |
| **文档 / PPT / PDF** | `insertdoc`、`document`、`ppt`、`.pdf` | 优先 HTTP `finishJob/document` 秒刷，失败回退 PDF/文档阅读器页面完成 |
| **电子书 / 阅读** | `insertbook`、`insertreadv2` | 归入文档/阅读完成链路 |
| **章节测验 / 作业** | `quiz`、`homework`、`work` | 答题引擎自动作答并提交：本地题库 / 在线接口 / AI / 大学搜题酱按配置降级 |
| **讨论题** | `insertbbs` | 自动回复：标准 `bbscircle` 流程；旧版 `topicMainDiv data` 为空的课程通过 groupweb `getTopicList` 精确匹配 topic UUID 后回复 |
| **问卷 / 投票** | `insertvote` | 无头浏览器打开问卷页，逐题选择并提交 |
| **签到** | `signin` | 自动签到 |
| **纯展示内容** | `insertimage` / `insertflash`（无真实 job） | 自动识别为非任务点并清理历史残留，不再误报人工处理 |

> **完成判定**：媒体任务完成后统一回查学习通服务端任务点状态；对 `video/audio` 且 `has_job=true` 的任务，即使本地显示已播放也按未完成重新排队，避免「本地 done 但服务端差 1 个任务点」。

### 3. 内网查课系统

| 端口 | 服务 | 默认地址 | 说明 |
| --- | --- | --- | --- |
| `web.port` | 学员查课页 | `http://127.0.0.1:8600/` | 免口令，输入学号/账号查进度；记录访问 IP；短期只读 scope 仅可查看绑定账号 |
| `web.admin_port` | 后台管理 | `http://127.0.0.1:8601/admin` | 管理员登录 + 可选访问口令；账号/课程/运行/用户/日志/访问/服务设置 |
| `web.notice_port` | IP 管理系统 | `http://127.0.0.1:8602/`（管理后台 `/admin`） | 黑名单提示页、黑/白名单、访问记录、IP 统计 |
| `web.order_port` | 自助下单 | `http://127.0.0.1:8888/` | 独立学员下单页 + `/review` 审核后台 |
| `mcp.port` | MCP Server | `http://127.0.0.1:8765/mcp` | 默认关闭，仅回环监听，可选 Bearer Token |

- **默认只监听 `127.0.0.1`**。需要同网段设备访问时在设置中改为 `0.0.0.0`，并仅在内网使用；桌面端可自动放行防火墙端口。
- 各端口职责隔离：查课端口不提供后台/下单接口，下单端口不暴露查课/后台数据，四个 Web 端口必须互不相同。

#### 学员查课页特性

- 账号卡片显示完成/进行中统计、数据更新时间与「复制摘要」；学号姓名脱敏展示；
- 课程卡片展示 `百分比 · done/total 任务点`；展开后显示各章节进度及高亮的「下一章」；
- **运行状态框**位于账号卡片下方：显示「空闲」或 `课程名 · 正在刷：当前任务点`，第二行显示 `已运行分钟/小时 · done/total 任务点`，不暴露账号名；
- **刷新策略**：保留「刷新进度」按钮（立即向学习通回源刷新，60 秒冷却）；默认每 5 分钟静默自动回源一次；不进行高频本地轮询；
- 支持扫码分享二维码、复制不含口令的干净地址、记住上次查询学号、本地快照对比新增任务点；
- 查课接口已针对桌面端并发做 SQL 聚合优化，避免查课拖慢桌面 UI。

#### 后台管理控制台

- 概览（失败任务告警、题库命中、服务信息、最近备份）；
- 账号与课程管理（添加/同步/删除、课程进度与章节、重刷/同步全部进度）；
- 运行状态（网页重刷任务 + 桌面端调度器活动单元）；
- 用户管理（管理员/普通用户分权，查看/重刷权限，批量启停/授权/重置/删除；密码错 5 次锁定并逐级加倍，首次登录强制改密，会话落库）；
- 日志与审计（按模块/级别/关键词检索、CSV 导出、操作审计）；
- 访问记录（IP、行为、学号/账号、状态码、UA，60 秒同类合并，不保存口令/Cookie）；
- 服务设置（端口修改、后台口令、在线备份数据库、服务重启）。

### 4. 自助下单系统

- 独立服务 `app/orders/server.py`，桌面端「自助下单」页签可启停、查看内网地址与内置审核表；
- 学员页仅支持**学习通账号密码登录**，登录后仅同步课程列表（不读取进度），课程默认不启用，避免审核前被误刷；
- 提交订单后同一账号仅允许一笔待审核订单；学员可查看订单状态与审核备注；
- 管理员在桌面端审核表或 `/review` 后台「通过并开始刷课 / 拒绝」；通过后后台线程重新登录、仅启用所选课程、同步章节详情并通过 Qt Signal 提交桌面端调度器；
- 登录/提交按 IP 滑动窗口限速；票据随机生成 30 分钟过期；订单表不保存密码。

### 5. IP 管理系统（黑名单 / 白名单）

- 位于独立 8602 端口，桌面端提供「IP管理系统」独立页签；
- **黑名单**：命中 IP 访问查课端口任意路径统一 302 至 8602 提示页「您的IP已被列入黑名单，如有问题请联系管理员」，持久化、重启仍生效；
- **白名单**：命中 IP 不受限速与自动封禁影响；黑/白名单互斥；历史永久封禁数据启动时自动迁移入黑名单；
- **自动限速**：查课端口令牌桶限流，额度耗尽后 120 秒内连续 5 次高强度访问 → 自动封禁 10 分钟；
- **管理界面**：桌面端与 8602 后台均支持黑/白名单增删；访问记录每行「加入白名单 / 拉入黑名单 / 删除」，IP 统计「删除记录」；操作写审计日志；
- **细节**：移出黑名单后刷新不跳 `/admin`（302 禁缓存 + 提示端口回查课页）；桌面端双击 IP 自动填入上方输入框；表格列宽/按钮/文字完整显示。

### 6. MCP Server（AI 客户端接入）

内置本机 **Streamable HTTP MCP** 服务，默认关闭，仅监听 `127.0.0.1`，协议 `2025-03-26`，支持 `initialize / tools/list / tools/call / resources/list / resources/read`，可选 Bearer Token 鉴权。配置中心「MCP 服务（AI 客户端接入）」卡片可控制：

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `mcp.enabled` | `0` | 勾选立即启动，取消立即停止；应用启动时按配置自动启动 |
| `mcp.allow_write` | `0` | 允许写入：登录、同步/筛选/勾选课程、开始/暂停/继续/停止任务、IP 名单增删 |
| `mcp.allow_delete` | `0` | 允许删除：必须同时开启允许写入；控制账号/课程/日志/访问记录删除 |
| `mcp.port` | `8765` | 保存后重启 MCP 服务 |
| `mcp.token` | 空 | 非空时需 `Authorization: Bearer <token>` 或 `?token=` |

**工具总览（30 个）：**

- **查询**：`get_server_status`、`list_accounts`、`lookup_account`、`list_courses`（不传账号返回全部账号课程）、`filter_courses`、`get_task_summary`、`get_running`、`get_queue`、`get_recent_logs`、`get_logs`、`get_ip_lists`
- **写入**：`login_account`（仅账号密码）、`sync_courses`、`sync_course`、`sync_courses_detail`（内部并发批量）、`select_courses`、`set_course_enabled`、`start_brushing`（自动补拉候选详情、跳过空课程）、`start_course`、`pause_unit`、`resume_unit`、`stop_unit`、`stop_all_tasks`、`ip_blacklist_add/remove`、`ip_whitelist_add/remove`
- **删除**：`delete_account`、`delete_course`、`delete_logs`、`delete_ip_visit_logs`
- **资源**：`cxstudy://status`、`cxstudy://courses`、`cxstudy://running`

> 写工具标注 `annotations.readOnlyHint=false`，危险操作标注 `destructiveHint=true`；未授权时分别返回 `write_disabled` / `delete_disabled`。请求体上限 1MB，非法/负 `Content-Length` 返回 400/413。

**MCP 客户端配置示例（Streamable HTTP）：**

```json
{
  "mcpServers": {
    "cxstudy": {
      "url": "http://127.0.0.1:8765/mcp",
      "headers": { "Authorization": "Bearer <mcp.token>" }
    }
  }
}
```

### 7. 消息推送

- 支持 **Server酱 · Turbo** 微信推送（`notify.serverchan_key` 仅保存在本机加密配置，不写入日志/发布包）；
- 事件可独立开关：任务完成、任务失败/异常、账号异常（需重登/风控/人脸验证）、定时刷课、安全告警（IP 自动/黑名单等）；
- 配置页提供「发送测试推送」，失败不影响主流程，同事件 30 秒去重。

---

## 🚀 快速开始

### 使用发行版（推荐）

1. 从 [Releases](https://github.com/inkborne/cxstudy/releases/latest) 下载 `CxStudy-v0.1.2-win64.zip` 并校验 `.sha256.txt`；
2. 解压后运行 `CxStudy.exe`；
3. 首次启动阅读并同意免责声明；
4. 在「账号管理」登录学习通账号，在「课程」同步课程，在「配置中心」按需设置并发、答题来源、MCP 等参数。

运行时会在 exe 同级生成：

| 路径 | 用途 |
| --- | --- |
| `data/cxstudy.db` | SQLite 主库（账号/课程/任务/订单/配置/日志/题库） |
| `data/secret.key` | AES-256-GCM 本地加密密钥，**勿删勿外传** |
| `data/profiles/` | 按账号 `uid` 哈希隔离的浏览器 Profile（Cookie/Cache/LocalStorage） |
| `data/logs/`、`data/export/`、`data/backup/` | 运行日志、导出与在线备份 |

### 从源码运行

```bash
pip install -r requirements.txt
py main.py
```

### 测试与构建

```bash
pip install -r requirements-dev.txt

# 全量测试（离屏、不联网）
$env:QT_QPA_PLATFORM="offscreen"; $env:PYTHONIOENCODING="utf-8"
py -m pytest

# 安全/稳定性审计复现
py -m pytest docs/audits/repro_audit_2026-12-26.py tests/test_audit_fixes_2026_12_26.py

# 单文件 EXE 构建与发布打包
cmd /c "build.bat < nul"
powershell -NoProfile -ExecutionPolicy Bypass -File tools/package_release.ps1
```

- 当前版本：**v0.1.2**
- 全量测试：**423 passed / 0 failed / 0 skipped**
- 构建产物：`dist/CxStudy.exe`、`release/CxStudy-v0.1.2-win64.zip` 及 `.sha256.txt`
- 发布校验：解压后执行 `CxStudy.exe --smoke` 可做冻结环境自检（数据库、WebEngine、字体、二维码）

---

## 🏗️ 架构概览

```text
┌──────────────────────────── CxStudy.exe（PySide6 桌面端）────────────────────────────┐
│  账号管理  │  课程同步  │  调度器 Scheduler  │  运行监控  │  配置中心  │  题库/答题        │
│                                     │                                               │
│            StudyEngine（视频/音频/文档/测验/讨论/问卷/签到）                          │
│                 │ CDP Page Runner（内置 Chromium）  │ HTTP API 直标/秒刷              │
│                 ▼                                   ▼                               │
│                    SQLite（WAL，账号/课程/任务/订单/日志/题库/配置）                    │
│                                     │                                               │
│  内网 Web：8600 学员查课  8601 后台  8602 IP管理  8888 自助下单（独立）  8765 MCP      │
└─────────────────────────────────────────────────────────────────────────────────────┘
```

| 目录 | 内容 |
| --- | --- |
| `app/core/` | 数据库、仓储、配置、加密、HTTP、事件总线、通知 |
| `app/engines/` | 账号会话、学习通 API、课程同步、学习引擎、进度、答题/题库 |
| `app/browser/` | CDP 浏览器控制、页面播放器、登录/验证码辅助 |
| `app/scheduler/` | 多账号任务队列、暂停/继续/停止、并发与状态快照 |
| `app/server/` | 内网 Web 服务、管理后台、学员查课页、IP 管理、MCP Server |
| `app/orders/` | 独立自助下单服务（学员端 + 审核后台） |
| `app/ui/` | PySide6 桌面界面（页面、主题 token、动效组件） |
| `tests/` | 单元/集成/HTTP 端到端/离屏 GUI 测试（423 项） |
| `docs/` | 发布说明、更新日志、安全审计与修复报告、界面截图 |

技术栈：Python 3.12 · PySide6 6.12 · Qt WebEngine · SQLite（WAL）· Chromium（CDP）· cryptography · requests · stdlib `http.server`。

---

## 🔐 安全与隐私

- **本地优先**：所有账号、课程、订单、日志、加密密钥均保存在本机 `data/`；默认服务仅监听 `127.0.0.1`；
- **凭据保护**：学习通密码、Server酱 SendKey 使用 AES-256-GCM 本地加密；日志与页面不输出明文密码/Cookie/Token；
- **学员端隔离**：查询后签发仅绑定该账号的短期只读 scope，`/api/courses`、`/api/chapters` 不接受裸自增 ID 遍历；姓名脱敏；`pwd_enc`/Cookie 永不外泄；
- **后台防护**：管理员分权、首次登录强制改密、密码失败逐级锁定倍投、会话落库可吊销、操作审计；
- **MCP 分级授权**：默认关闭；`allow_write`/`allow_delete` 双重闸门；仅回环监听；可选 Bearer Token；请求体 1MB 上限与长度校验；
- **发布安全**：发布包仅含 exe/文档/许可证；不包含 `data/`、`secret.key`、数据库或日志。

如发现安全问题，请勿在公开 Issue 中披露账号或密钥，先通过仓库私密渠道联系维护者。

---

## 🩺 v0.1.2 稳定性更新摘要

完整条目见 [CHANGELOG.md](CHANGELOG.md) 与 [v0.1.2 发布说明](docs/release-notes/v0.1.2.md)，审计修复见 [FIX_REPORT_2026-12-26_v0.1.2.md](docs/audits/FIX_REPORT_2026-12-26_v0.1.2.md)。

- 媒体上报严格校验（HTTP 2xx + 布尔字段），拒绝错误页文本误判；
- 空课程判定收紧；章节/卡片抓取全部失败时保留原进度；
- precheck 在无 `pending_by_kid` 时仍回查本地 done 任务并纠正假完成；
- 任务类型拆分：`audio`、`discussion` 独立统计，清理 `insertimage/insertflash` 非任务点；
- 音频完成回调链 + 视频 `has_job` 假完成重排 + 讨论旧版 groupweb 兜底回复；
- 学员查课页章节缓存同步刷新、SQL 聚合性能优化、运行状态框与分钟/小时显示；
- IP 永久封禁改为黑名单/白名单并修复移出后刷新跳转；
- 内置本机 MCP Server（30 工具、读写/删除开关、账号密码登录、批量同步、筛选开刷）；
- `profile_dir` 哈希防碰撞、节点统计与任务点口径分离、MCP 请求体边界等安全修复。

---

## ❓常见问题

**Q：为什么账号登录提示需要验证码？**  
A：学习通触发验证码/滑块时，请在桌面端使用内置浏览器登录（可人工完成验证）；MCP 与自助下单仅支持账号密码直接登录，遇验证码会返回提示。

**Q：课程列表显示 0/0 是没同步吗？**  
A：是。`sync_courses` 只拉课程列表；需执行课程详情同步（桌面端同步 / 自动预检、MCP `sync_course` 或 `sync_courses_detail`），同步后才会出现真实任务点进度。

**Q：为什么网页端能查课但打不开后台？**  
A：查课（8600）与后台（8601）为独立端口；后台只提供 `/admin`，需要管理员登录与可选访问口令；请使用桌面端显示的完整后台地址。

**Q：黑名单/白名单在哪里管理？**  
A：桌面端「IP管理系统」页签，或直接访问 `http://主机:8602/admin`；访问记录表每行有「加入白名单 / 拉入黑名单 / 删除」。

**Q：MCP 开启了但 AI 客户端不能用写操作？**  
A：在配置中心 MCP 卡片同时开启「启用 MCP 服务」和「允许写入」；删除还需开启「允许删除」。检查客户端请求地址是否为 `http://127.0.0.1:8765/mcp`，设置了 Token 时需带 `Authorization: Bearer <token>`。

**Q：数据如何备份/迁移？**  
A：退出程序后整体复制 `data/` 目录；后台「服务设置」也支持 SQLite 在线备份。请勿只复制 `cxstudy.db` 而遗漏 `secret.key`，否则加密字段无法解密。

---

## 🤝 贡献与反馈

- 提交 Issue 前请先搜索是否已有相同问题，并附上版本号、复现步骤与脱敏日志；
- 提交 PR 前请确保 `py -m pytest` 全量通过，并为修复补充回归测试；
- 请勿在 Issue/PR/截图中包含真实密码、Cookie、Token、SendKey、数据库或 `secret.key`。

## 📄 许可证与声明

- 本项目基于 [PolyForm Noncommercial License 1.0.0](LICENSE) 授权，仅限非商业用途；第三方组件许可见 [NOTICE](NOTICE) 与 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)；
- 使用本工具前请仔细阅读 [DISCLAIMER.md](DISCLAIMER.md)。本项目仅供学习与技术研究，使用者应自行评估并承担因使用本工具产生的一切后果。
