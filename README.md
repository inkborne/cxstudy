<div align="center">

<img src="app_icon_256.png" alt="CxStudy" width="96" />

# CxStudy

**把多账号课程管理，整理成一条清晰、可控、可回查的本地工作流。**

面向 Windows 的课程学习管理与自动化桌面工具，覆盖账号会话、课程同步、任务调度、执行引擎、进度追踪、内网查课与 AI 客户端接入。

<a href="https://github.com/inkborne/cxstudy/releases/latest"><img alt="Latest Release" src="https://img.shields.io/github/v/release/inkborne/cxstudy?display_name=tag&label=release&style=flat-square"></a>
<a href="https://github.com/inkborne/cxstudy/actions/workflows/windows-ci.yml"><img alt="Windows CI" src="https://github.com/inkborne/cxstudy/actions/workflows/windows-ci.yml/badge.svg?branch=main"></a>
<img alt="Version 0.1.3" src="https://img.shields.io/badge/version-0.1.3-2563EB?style=flat-square">
<img alt="426 tests passed" src="https://img.shields.io/badge/tests-426_passed-16A34A?style=flat-square">
<br>
<img alt="Windows 10/11 x64" src="https://img.shields.io/badge/Windows-10%2F11_x64-0078D4?style=flat-square&logo=windows11&logoColor=white">
<img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white">
<img alt="PySide6" src="https://img.shields.io/badge/PySide6-6.12-41CD52?style=flat-square&logo=qt&logoColor=white">
<img alt="SQLite" src="https://img.shields.io/badge/SQLite-Local_DB-003B57?style=flat-square&logo=sqlite&logoColor=white">
<img alt="MCP 31 tools" src="https://img.shields.io/badge/MCP-31_tools-7C3AED?style=flat-square">
<img alt="Single-file EXE" src="https://img.shields.io/badge/package-Single--File_EXE-475569?style=flat-square">

[下载最新版本](https://github.com/inkborne/cxstudy/releases/latest) ·
[功能全景](#功能全景) ·
[界面预览](#界面预览) ·
[快速开始](#快速开始) ·
[架构说明](#架构说明) ·
[常见问题](#常见问题)

</div>

<p align="center">
  <img src="docs/screenshots/gui_0_course.png" alt="CxStudy 桌面端课程页" width="92%" />
</p>

> [!CAUTION]
> **本项目仅面向个人学习与技术研究，禁止商业运营、代刷、代考或向他人托管账号。** 自动化操作可能违反学习通平台规则、学校制度或适用法律，并可能导致账号处罚、进度回滚或学业处分。使用前请完整阅读 [DISCLAIMER.md](DISCLAIMER.md)，并自行评估与承担使用风险。

## 为什么是 CxStudy

CxStudy 把分散的账号登录、课程核对、任务执行、失败恢复和进度展示收进同一个桌面应用，让每一步的状态、原因和服务端确认结果都能看见。

| 设计原则 | 实际体验 |
| --- | --- |
| **账号之间并行，账号内部串行** | 多个账号可以独立推进；同一账号的课程任务保持串行，减少会话与进度互相干扰 |
| **API 优先，页面兜底** | 能直连的上报优先直连；受限或依赖真实运行时的任务回退无窗口浏览器执行 |
| **服务端结果为准** | 媒体、文档和测验完成后回查任务点状态，避免“本地显示完成、服务端仍欠进度” |
| **配置和状态都能追溯** | 运行监控、历史日志、章节清单、跳过原因、失败原因、课程小结统一呈现 |
| **数据留在本机** | SQLite 本地存储，凭据加密，浏览器 Profile 按账号隔离，默认服务只监听回环地址 |
| **AI 接入有边界** | 本地 MCP 默认关闭；写入和删除分别授权，危险能力需要明确开启 |

## 界面预览

<table>
  <tr>
    <td width="50%"><strong>课程与章节</strong><br/>同步课程列表、章节树和任务点，支持增量刷新与强制全量刷新。</td>
    <td width="50%"><strong>运行监控</strong><br/>查看当前账号、课程、任务点、耗时、完成数和队列状态。</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/gui_0_course.png" alt="课程页" /></td>
    <td><img src="docs/screenshots/gui_1_monitor.png" alt="运行监控页" /></td>
  </tr>
  <tr>
    <td><strong>配置中心</strong><br/>集中管理调度、媒体、答题来源、同步、通知和 MCP。</td>
    <td><strong>浅色主题</strong><br/>深色与浅色主题共用设计 token，适配不同桌面环境。</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/gui_5_settings.png" alt="配置中心" /></td>
    <td><img src="docs/screenshots/light/gui_0_course.png" alt="浅色主题课程页" /></td>
  </tr>
</table>

<p align="center">
  <strong>内网查课页</strong><br/>
  展示账号摘要、课程进度、章节详情、下一章提示、实时运行状态与最近更新时间。
</p>

<p align="center">
  <img src="docs/screenshots/web_student_live_preview.png" alt="内网查课页预览" width="360" />
</p>

## 功能全景

### 桌面工作台

| 模块 | 能力 |
| --- | --- |
| **账号管理** | 账号密码登录、内置浏览器登录/扫码、Cookie 加密保存、会话校验与保活、多账号 Profile 隔离 |
| **课程管理** | 同步课程列表、章节和任务点；按关键词、状态、未完成筛选；查看每章进度和下一章提示 |
| **并行同步** | 不同账号并行同步、同一账号内部逐门处理；普通同步使用章节增量缓存，也可强制全量刷新 |
| **任务调度** | 多账号队列、提交/暂停/继续/停止、失败重试、连续失败熔断、跨夜定时任务 |
| **运行监控** | 实时显示当前任务点、耗时、完成数、课程与全局进度，提供队列状态和预计完成时间 |
| **题库与答题** | 本地题库、错题本、在线接口、大学搜题酱、AI 答题与独立 AI 纠错开关 |
| **历史与诊断** | 按账号、模块、级别检索日志，导出 CSV，查看课程级跳过/失败原因和类型统计 |
| **配置中心** | 统一配置并发、媒体模式、同步策略、答题来源、浏览器、定时任务、Server酱与 MCP |

### 任务类型

| 类型 | 处理方式 |
| --- | --- |
| **视频** | 随包无窗口 Chromium 真实播放与进度上报；可选 HTTP 上报，失败可按开关回退页面 |
| **音频** | 在音频 iframe 上下文触发模块完成链，并回查服务端任务点 |
| **文档 / PPT / PDF / 阅读** | 优先调用完成接口，失败回退文档阅读器页面；区分真实 job 与纯展示附件 |
| **章节测验 / 作业** | 读取题目、字体解码、多来源答案链路作答；提交后校验业务结果 |
| **讨论题** | 自动寻找主题入口并回复，兼容标准流程与旧版 groupweb 话题入口 |
| **问卷 / 投票** | 无窗口浏览器逐题填写并提交，再确认服务端状态 |
| **签到** | 获取当前活动并提交签到 |
| **非任务点内容** | 自动识别 `insertimage`、`insertflash` 等展示内容，避免产生无效待办 |

### 从同步到完成

```mermaid
flowchart LR
    A[账号会话] --> B[同步课程与章节]
    B --> C[增量抓取任务点]
    C --> D[服务端预检]
    D --> E[按类型调度执行]
    E --> F[回查任务点状态]
    F -->|已完成| G[更新本地进度]
    F -->|未确认| H[重试 / 回退页面 / 记录原因]
```

同步层会记录章节最近一次完整抓取时间。普通同步优先使用缓存；教师新增附件、章节结构异常或需要重新核验时，可使用「强制刷新选中课程」忽略缓存。任务点抓取失败、分页截断或落库异常时不会覆盖原有进度，也不会错误写入增量缓存。

### 内网查课与访问控制

桌面端「查询系统设置」可直接启动学员查课页和黑名单提示页，适合可信局域网使用。

| 服务 | 默认端口 | 说明 |
| --- | --- | --- |
| 学员查课页 | `8600` | 输入学号/账号查询绑定账号的课程与章节进度；姓名脱敏；访问记录留存 |
| 黑名单提示页 | `8602` | 黑名单 IP 访问查课页时跳转到提示页；不暴露账号数据 |
| MCP Server | `8765` | 默认关闭；仅回环监听；可选 Bearer Token |
| Web 管理后台 | `8601` | 命令行服务器模式启用后台时使用；桌面端查课设置默认不开放后台路由 |

学员查课页包含：

- 账号摘要、课程完成/进行中统计、更新时间与干净分享地址；
- 课程百分比、任务点进度、章节列表和「下一章」提示；
- 当前运行课程、任务点、已运行时间和本次完成数；
- 手动回源刷新与冷却保护，以及低频静默回源；
- 短期只读 scope，仅能访问本次查询绑定的账号。

IP 访问控制包含黑名单、白名单、持久化记录、令牌桶限速、自动封禁和访问统计。黑名单与白名单互相排斥，白名单不受限速和自动封禁影响。桌面端「IP管理系统」可完成日常维护；命令行服务器模式还可启用独立管理页面。

### MCP Server：让 AI 客户端受控接入

内置本机 **Streamable HTTP MCP**，协议版本 `2025-03-26`，支持 `initialize`、`tools/list`、`tools/call` 与资源读取。服务默认关闭，默认地址为 `http://127.0.0.1:8765/mcp`。

| 配置 | 默认 | 作用 |
| --- | --- | --- |
| `mcp.enabled` | `0` | 启用 MCP 服务 |
| `mcp.allow_write` | `0` | 允许登录、同步、筛选课程和调度任务等写操作 |
| `mcp.allow_delete` | `0` | 允许删除本地数据；必须同时开启 `allow_write` |
| `mcp.port` | `8765` | 本机监听端口 |
| `mcp.token` | 空 | 配置后通过 `Authorization: Bearer <token>` 鉴权 |

当前提供 **31 个工具**：

- **查询（11）**：`get_server_status`、`list_accounts`、`lookup_account`、`list_courses`、`filter_courses`、`get_task_summary`、`get_running`、`get_queue`、`get_recent_logs`、`get_logs`、`get_ip_lists`
- **写入（16）**：`login_account`、`sync_courses`、`sync_course`、`sync_courses_detail`、`select_courses`、`set_course_enabled`、`start_brushing`、`start_course`、`pause_unit`、`resume_unit`、`stop_unit`、`stop_all_tasks`、`ip_blacklist_add/remove`、`ip_whitelist_add/remove`
- **删除（4）**：`delete_account`、`delete_course`、`delete_logs`、`delete_ip_visit_logs`
- **资源（3）**：`cxstudy://status`、`cxstudy://courses`、`cxstudy://running`

```json
{
  "mcpServers": {
    "cxstudy": {
      "url": "http://127.0.0.1:8765/mcp",
      "headers": {
        "Authorization": "Bearer <mcp.token>"
      }
    }
  }
}
```

写工具带有只读/危险操作标注；未授权时分别返回 `write_disabled` 和 `delete_disabled`。请求体限制为 1 MB，并校验 `Content-Length`。

### 通知与可观测性

- **Server酱 · Turbo**：任务完成、任务失败、账号异常、定时任务和安全事件可分别开关；
- **课程小结**：汇总待办、完成、失败、跳过及任务类型明细；
- **运行日志**：支持账号、模块、级别筛选和 CSV 导出；
- **队列快照**：查看运行、暂停、排队和最近完成单元；
- **自动恢复**：会话保活、失败重试、风控冷却、媒体回退与分页完整性保护。

## 快速开始

### 使用发行版

1. 从 [Releases](https://github.com/inkborne/cxstudy/releases/latest) 下载 `CxStudy-0.1.3-win64.zip`，并核对随附的 `.sha256.txt`；
2. 解压后运行 `CxStudy.exe`；
3. 阅读并确认首次启动声明；
4. 在「账号管理」登录账号；
5. 在「课程」同步课程列表与选中课程的章节任务点；
6. 在「配置」中按需设置任务类型、答题来源、并发、通知和 MCP；
7. 勾选课程并提交到调度器，在「运行监控」查看执行状态。

发行版为单文件 EXE，数据保存在 EXE 同级目录。首次启动会创建：

| 路径 | 用途 |
| --- | --- |
| `data/cxstudy.db` | SQLite 主数据库：账号、课程、任务、配置、日志、题库与访问记录 |
| `data/secret.key` | AES-256-GCM 本地加密密钥 |
| `data/profiles/` | 按账号 UID 哈希隔离的浏览器 Profile |
| `data/logs/` | 运行日志 |
| `data/export/`、`data/backup/` | 导出文件与数据库备份 |

> [!IMPORTANT]
> 备份或迁移时请退出程序并整体复制 `data/`。不要只复制 `cxstudy.db` 而遗漏 `secret.key`，否则加密字段无法恢复；也不要把整个 `data/` 发送给他人。

### 从源码运行

环境要求：Windows 10/11 x64、Python 3.12。

```powershell
pip install -r requirements.txt
py main.py
```

## 配置建议

| 场景 | 建议 |
| --- | --- |
| 首次同步 | 先同步课程列表，再同步目标课程详情；显示 `0/0` 通常表示尚未抓取任务点 |
| 日常刷新 | 使用普通同步，已完整抓取并落库的章节会走增量缓存 |
| 教师新增内容 | 使用「强制刷新选中课程（全量）」重新核对章节与附件 |
| 多个在线账号 | 使用「多账号同步（并行）」；同一账号内部仍保持串行 |
| 默认媒体执行 | 保持页面模式，由随包无窗口 Chromium 走真实播放器链路 |
| HTTP 上报失败 | 开启页面回退，并关注日志中的签名刷新、限流或风控原因 |
| 答题来源 | 按“本地题库 → 在线接口 → 大学搜题酱 → AI”配置优先级 |
| AI 纠错 | 它是独立开关，仅在需要还原字体混淆造成的形近错字时开启 |
| 内网访问 | 仅在可信内网把监听地址改为 `0.0.0.0`，并为所需端口放行防火墙 |

## 架构说明

```mermaid
flowchart TB
    UI[PySide6 桌面端] --> SCH[Scheduler 多账号调度]
    UI --> DB[(SQLite / WAL)]
    SCH --> ENG[StudyEngine]
    ENG --> API[学习通 API]
    ENG --> BRW[无窗口 Chromium / CDP]
    ENG --> QZ[题库与答题链路]
    ENG --> DB
    WEB[内网查课 / IP 访问控制] --> DB
    WEB --> SCH
    MCP[MCP Server] --> DB
    MCP --> SCH
```

| 目录 | 内容 |
| --- | --- |
| `app/core/` | SQLite、仓储、配置、加密、HTTP、事件总线、通知 |
| `app/engines/` | 账号会话、学习通 API、课程同步、学习引擎、进度、答题与媒体上报 |
| `app/browser/` | CDP 浏览器控制、页面执行器、登录与验证码辅助 |
| `app/scheduler/` | 多账号队列、暂停/继续/停止、并发和状态快照 |
| `app/server/` | 学员查课、IP 访问控制、管理后台与 MCP Server |
| `app/ui/` | PySide6 桌面页面、主题 token 和动效组件 |
| `tests/` | 单元、集成、HTTP 端到端与离屏 GUI 测试 |
| `docs/` | 技术设计、审计报告、发布说明、更新记录和截图 |

技术栈：**Python 3.12 · PySide6 6.12 · SQLite WAL · Chromium CDP · cryptography · requests**。

## 安全与隐私

- **本地优先**：账号、课程、日志、题库、访问记录和加密密钥全部保存在本机 `data/`；
- **凭据保护**：账号密码、账号 Cookie、AI Key 和大学搜题酱 Cookie 使用本地 AES-256-GCM 加密；MCP Token、Server酱 SendKey 等配置也保存在本机 `data/`，请像保护数据库一样保护整个目录；日志不输出明文凭据；
- **Profile 隔离**：浏览器 Profile 目录由 UID 前缀与稳定哈希组成，避免不同账号共享 Cookie/LocalStorage；
- **学员端隔离**：匿名查询后签发绑定账号的短期只读 scope，不接受裸课程自增 ID 遍历；姓名脱敏；
- **最小暴露面**：查课、提示页和 MCP 默认只监听 `127.0.0.1`；MCP Token 可选；Web 页面使用 CSP、`no-store` 与安全响应头；
- **授权分层**：MCP 写入和删除分别授权；删除必须同时开启写入；
- **发布包洁净**：发布流程不包含 `data/`、数据库、日志、`secret.key` 或真实账号配置。

发现安全问题时，请不要在公开 Issue 中粘贴账号、Cookie、Token、数据库或密钥。

## 开发与测试

```powershell
pip install -r requirements-dev.txt

# 离屏运行全量测试
$env:QT_QPA_PLATFORM = "offscreen"
$env:PYTHONIOENCODING = "utf-8"
py -m pytest

# 静态检查与编译
py -m ruff check app main.py --select F821
py -m compileall -q app main.py

# 单文件 EXE 构建
cmd /c "build.bat < nul"

# 发布打包
powershell -NoProfile -ExecutionPolicy Bypass -File tools/package_release.ps1
```

当前基线：

- 版本：`v0.1.3`
- 自动化测试：**426 passed**
- 冻结环境自检：`CxStudy.exe --smoke`
- 构建产物：`dist/CxStudy.exe`、`release/CxStudy-0.1.3-win64.zip` 与 `.sha256.txt`

相关文档：[技术设计](docs/technical-design.md) · [v0.1.3 发布说明](docs/release-notes/v0.1.3.md) · [安全审计与修复报告](docs/audits/FIX_REPORT_2026-12-26_v0.1.2.md) · [完整更新日志](CHANGELOG.md)

## 常见问题

**Q：课程进度一直是 `0/0`？**

A：课程列表同步只会写入课程信息。还需要同步课程详情（桌面端「同步选中课程」、自动预检或 MCP 的 `sync_course` / `sync_courses_detail`），抓到章节任务点后才会显示真实进度。

**Q：普通同步为什么没有重新抓全部章节？**

A：普通同步使用增量缓存，已完整抓取并成功落库的章节会被跳过。需要发现教师新增附件时，请使用「强制刷新选中课程（全量）」。

**Q：为什么桌面端查课设置没有 8601 后台？**

A：桌面端查课设置默认只提供学员查课页和黑名单提示页，后台路由由命令行服务器模式按需启用。账号与 IP 的日常管理仍可在桌面端完成。

**Q：黑名单/白名单在哪里管理？**

A：优先使用桌面端「IP管理系统」。命令行服务器模式可在启用的管理后台中维护；黑名单 IP 访问查课页时会跳转到黑名单提示页。

**Q：为什么账号登录要求验证码？**

A：验证码/滑块需要在桌面端内置浏览器中人工完成。仅账号密码的 MCP 登录遇到验证码时会返回提示，不会绕过验证。

**Q：MCP 已开启，为什么写操作仍返回 `write_disabled`？**

A：请同时开启 `mcp.allow_write`。删除还需开启 `mcp.allow_delete`。若配置了 Token，客户端必须发送 `Authorization: Bearer <token>`。

**Q：网页能打开，但其他设备无法访问？**

A：默认监听 `127.0.0.1` 仅允许本机访问。确认只在可信内网使用后，改为 `0.0.0.0` 并放行对应端口；不要直接暴露到公网。

**Q：如何备份或迁移数据？**

A：退出程序后整体复制 `data/`，或使用数据库在线备份功能。迁移后仍需同时保留 `cxstudy.db` 与 `secret.key`。

## 贡献与反馈

- 提交 Issue 前请先搜索已有问题，并附上版本号、最小复现步骤和脱敏日志；
- 修复缺陷时请补充能覆盖真实失败路径的回归测试；
- 提交 PR 前运行全量测试、编译检查和静态检查；
- 请勿在 Issue、PR 或截图中包含真实密码、Cookie、Token、SendKey、数据库或 `secret.key`。

## 许可证与声明

- 项目采用 [PolyForm Noncommercial License 1.0.0](LICENSE)，仅限非商业用途；
- 第三方组件许可见 [NOTICE](NOTICE) 与 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)；
- 使用前请完整阅读 [DISCLAIMER.md](DISCLAIMER.md)。本项目仅用于个人学习与技术研究，使用者应自行评估并承担相关后果。

---

<div align="center">
  <sub>CxStudy · 本地优先 · 结果可回查 · AI 接入受控</sub>
</div>
