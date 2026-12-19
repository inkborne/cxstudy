# CxStudy

<div align="center">

<a href="https://github.com/inkborne/cxstudy/releases/latest"><img alt="Latest Release" src="https://img.shields.io/github/v/release/inkborne/cxstudy?display_name=tag&label=release&style=flat-square&cache=193"></a>
<a href="https://github.com/inkborne/cxstudy/actions/workflows/windows-ci.yml"><img alt="Windows CI" src="https://github.com/inkborne/cxstudy/actions/workflows/windows-ci.yml/badge.svg?branch=main"></a>
<a href="LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/github/license/inkborne/cxstudy?style=flat-square&color=16A34A"></a>
<br>
<img alt="Windows 10/11 x64" src="https://img.shields.io/badge/Windows-10%2F11_x64-0078D4?style=flat-square&logo=windows11&logoColor=white">
<img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white">
<img alt="PySide6 6.12" src="https://img.shields.io/badge/PySide6-6.12-41CD52?style=flat-square&logo=qt&logoColor=white">
<img alt="Qt WebEngine 6.12" src="https://img.shields.io/badge/Qt_WebEngine-6.12-41CD52?style=flat-square&logo=qt&logoColor=white">
<img alt="SQLite" src="https://img.shields.io/badge/SQLite-Local_DB-003B57?style=flat-square&logo=sqlite&logoColor=white">
<img alt="Bundled Chromium" src="https://img.shields.io/badge/Chromium-Bundled-4285F4?style=flat-square&logo=googlechrome&logoColor=white">
<br>
<img alt="38 test modules" src="https://img.shields.io/badge/tests-38_modules-16A34A?style=flat-square">
<img alt="Single-file EXE" src="https://img.shields.io/badge/package-Single--File_EXE-475569?style=flat-square">
<img alt="Multi-account" src="https://img.shields.io/badge/scheduling-Multi--Account-2563EB?style=flat-square">
<img alt="Local web UI" src="https://img.shields.io/badge/interface-Local_Web_UI-0284C7?style=flat-square">
<img alt="AES-256" src="https://img.shields.io/badge/storage-AES--256-DC2626?style=flat-square">
<a href="https://github.com/inkborne/cxstudy/releases"><img alt="Total downloads" src="https://img.shields.io/github/downloads/inkborne/cxstudy/total?style=flat-square&label=downloads&color=2563EB"></a>
<a href="https://github.com/inkborne/cxstudy/commits/main"><img alt="Last commit" src="https://img.shields.io/github/last-commit/inkborne/cxstudy?style=flat-square&label=last%20commit"></a>
<a href="https://github.com/inkborne/cxstudy"><img alt="Repository size" src="https://img.shields.io/github/repo-size/inkborne/cxstudy?style=flat-square&label=repo"></a>

</div>

Windows 桌面端学习通课程管理工具，支持多账号调度、课程同步、媒体任务处理、
进度追踪与本地题库。

> [!WARNING]
> **使用前必须阅读：[完整免责声明、风险提示与使用责任](DISCLAIMER.md)。**
> 自动化操作可能违反平台规则、学校制度或适用法律，并可能导致账号处罚、
> 数据回滚或学业处分。答案和完成状态不作准确性保证。首次运行程序时必须
> 勾选同意该声明。

[**下载最新版本**](https://github.com/inkborne/cxstudy/releases/latest) ·
[完整免责声明](DISCLAIMER.md) ·
[更新日志](CHANGELOG.md) ·
[技术执行说明](docs/technical-design.md)

## 主要功能

- 官方页面登录、扫码登录与多账号 Profile 隔离
- 课程列表、章节树、任务点和进度同步
- 视频、文档、课件和测验任务处理
- 本地题库、在线搜题和 AI 作答（本地 → 在线接口 → 大学搜题酱 → AI 逐级降级）
- 运行监控、暂停/继续/停止、失败重试与账号熔断
- 历史日志、CSV 导出、题库导入和配置中心
- **内网查课系统**：局域网内用手机/平板按学号查进度（网页端，只读，隐私字段不外泄）
- **后台权限管理**：网页端 `/admin` 登录后按管理员/普通用户分权，密码错 5 次锁定并逐级加倍

技术栈：Python 3.12 · PySide6 6.12 · SQLite · Chromium ·
requests · cryptography · stdlib http.server（无额外依赖）

本项目以 [Apache License 2.0](LICENSE) 开源。第三方组件说明见
[NOTICE](NOTICE) 和 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

![CxStudy 课程与主界面](docs/screenshots/gui_0_course.png)

> 界面支持**深色 / 浅色双主题**（配置 → 外观 → 界面主题，选中即生效并记住）；
> 两套主题共用同一份语义 token（`app/ui/tokens.py`），配色、间距、圆角、字号统一由 token 生成。

浅色主题：

![浅色主题 · 课程页](docs/screenshots/light/gui_0_course.png)

---

## 1. 快速开始

```bash
pip install -r requirements.txt
py main.py              # 双击 run.bat 时也会优先使用 py
```

首次运行会在 `data/` 下生成：

| 路径 | 用途 |
| --- | --- |
| `data/cxstudy.db` | SQLite 主库（账号/课程/任务/进度/题库/配置/日志） |
| `data/secret.key` | AES-256-GCM 密钥（Cookie 加密用，勿改勿删） |
| `data/profiles/<uid>/` | 每账号独立的 Chromium Profile（Cookie/Cache/LocalStorage） |
| `data/logs/`、`data/export/` | 日志与导出目录 |

自检：

```bash
py -m pytest                        # 完整单测，不联网
py tools/smoke_gui.py _shots        # 离屏启动 GUI 并逐页截图
```

开发、测试和打包依赖：

```bash
pip install -r requirements-dev.txt
```

---

## 1.2 界面预览

**内网查课系统（`查询系统设置`）**：启动后在局域网内开一个查课网页，学生用自己的学号
就能查课程与章节进度，并可在访问口令保护下重刷指定课程；地址可一键复制，端口只在后台可见可改，
学生端没有改端口的入口。
页面只输出该账号自己的课程，`pwd_enc`、Cookie 等敏感字段永不外泄。

![查询系统设置](docs/screenshots/gui_6_web_settings.png)

**后台权限管理（`后台系统管理`）**：网页端 `/admin` 需要登录才能进，分管理员和普通用户；
管理员是最高权限，可以给普通用户勾选「查看 / 重刷」，也可以改密码、启停、删除、解锁。
首次初始化不再使用固定密码：程序生成一次性随机初始管理员密码，由桌面端提示或服务启动输出，登录后请立即修改。
密码连续错 5 次锁定 5 分钟，再错翻倍（10/20/40 分钟…）。管理员账号不可删除、不可停用。

![后台系统管理](docs/screenshots/gui_7_web_admin.png)

配置中心按“运行控制、视频与媒体、答题与提交、同步与浏览器”拆成双列卡片，参数说明与控制项分层展示，不再使用一条很长的纵向表单。

![配置中心](docs/screenshots/gui_5_settings.png)

历史日志页支持账号、级别、模块和关键词筛选，可查看完整 payload 并导出 CSV。
列表查询在后台线程执行，表格使用虚拟化数据模型；首屏只加载日志摘要，完整报文
在选中单条时再读取，因此日志量增大后也不会逐格创建控件造成界面卡死。

运行监控按本轮终止任务数（完成、跳过、失败）计算速度，显示“预计总耗时、
预计剩余、预计完成时间”。暂停时间不计入实际耗时，估算会在每个任务结束后修正。

![历史日志](docs/screenshots/gui_4_history.png)

最小化时会同时保留任务栏按钮和系统托盘入口。Windows 11 可能把第三方托盘图标
自动收进 `^` 溢出区，所以程序不再在最小化时隐藏任务栏按钮，避免出现“窗口和图标
都找不到”的情况。托盘对象由应用级看门狗持续维护，主窗口隐藏或最小化不会退出进程。

---

## 1.5 打包成独立 exe

```bat
build.bat            :: 单文件 exe
build.bat onedir     :: 目录版（启动快、免解压）
```

从公开仓库构建前，先按固定版本获取随包 Chromium：

```powershell
powershell -ExecutionPolicy Bypass -File tools/fetch_browser_runtime.ps1
```

手动等价步骤：

```bash
python tools/make_icon.py                 # 生成 app.ico（Qt 绘制，无需 Pillow）
pyinstaller --noconfirm --clean CxStudy.spec
```

生成干净 Release 包（只放 exe、README 和许可证文件，不含 `data/`、账号数据库、
浏览器登录态或旧 `_MEI*` 目录）：

```powershell
powershell -ExecutionPolicy Bypass -File tools/package_release.ps1
```

**不要直接压缩并上传整个 `dist` 目录。** 打包版第一次运行后，`dist/data/` 会保存
真实账号数据库、`secret.key` 和浏览器 Profile。

产物与开关：

| 命令 | 产物 | 说明 |
| --- | --- | --- |
| `CxStudy.spec` | `dist/CxStudy.exe`（约 360~400 MB） | 单文件，双击即用；内含无窗口 Chromium 运行时，首次启动解压稍久 |
| `set CX_ONEDIR=1` | `dist/CxStudy/CxStudy.exe`（约 580 MB / 3100 文件） | 目录版，启动 1 秒内；体积大，需要固定目录才划算 |
| `set CX_CONSOLE=1` | 带控制台窗口 | 调试打包问题用，能看到 stderr |

打包版行为差异（重要）：

- **数据目录跟着 exe 走**：`<exe 所在目录>/data/`，不是临时解压目录，重启不会丢账号；
- **解压目录通常跟着工作目录走**：spec 里 `runtime_tmpdir="."`，即 `_MEIxxxx` 建在启动时的工作目录，通常就是 exe 所在目录。
  原因：部分安全软件会拦截在 `%TEMP%` 下创建 `_MEI*` 目录，PyInstaller 会直接报
  `Could not create temporary directory!` 并弹窗。放到可写目录可以绕开。
  **代价：exe 必须放在可写目录**（桌面、D 盘普通文件夹都行），不要放 `C:\Program Files`。
  异常退出可能留下旧目录；程序启动时会清理超过 7 天的同类残留。
- **`--smoke` 自检**：`CxStudy.exe --smoke` 会初始化 WebEngine、截图、写 `smoke_report.json` 与 `smoke_trace.txt`，然后自动退出；
- **QtWebEngine 路径修正**：`main.py::_fix_frozen_webengine()` 在 frozen 模式下显式设置 `QTWEBENGINEPROCESS_PATH` / `QTWEBENGINE_RESOURCES_PATH`，否则 onefile 下 Chromium 子进程找不到自己，表现为启动后无窗口。

### 关于 SmartScreen「Windows 已保护你的电脑」

第一次运行未签名的 exe，Windows 会弹「已保护你的电脑 / 无法识别的应用」——这是 **SmartScreen 的声誉拦截，不是病毒检测**（不是 Defender 查杀；`Get-MpThreatDetection` 里不会有记录）。处理方式：

1. 点「更多信息」→「仍要运行」，只需一次，之后系统记住这个文件；
2. 彻底消除提示需要给 exe 做代码签名（EV 证书要钱；自签名证书需把证书导入「受信任的根证书颁发机构」，只对本机有效）；
3. 若提示的是「找不到临时目录」而非 SmartScreen，把 exe 放到可写目录再运行，或改用目录版。

---

## 2. 分层与代码映射

| 设计文档层级 | 代码 | 关键实现 |
| --- | --- | --- |
| **数据层** | `app/core/db.py` `app/core/repo.py` `app/core/crypto.py` | 7 张业务表 + 快照表；WAL、每线程连接、`user_version` 迁移；Cookie AES-GCM 加密 |
| **基础服务层** | `app/core/http.py` `app/core/textutil.py` `app/core/bus.py` | 请求重试/退避/抖动；题干清洗 + 三路加权相似度；跨线程信号总线 |
| **业务引擎层** | `app/engines/*.py` | `chaoxing_api` 接口封装、`account` 会话、`course` 同步、`study` 刷课、`answer` 三级答题、`progress` 四级进度 |
| **任务调度层** | `app/scheduler/scheduler.py` `app/scheduler/task.py` | QThreadPool + 优先级队列 + 单元状态机 + 暂停/继续/停止 + 熔断 |
| **GUI 交互层** | `app/ui/main_window.py` `app/ui/pages/*` | 左账号 / 右八页（课程·监控·账号·题库·历史日志·配置·查询系统设置·后台系统管理）+ 状态栏 + 托盘 |
| **内网服务层** | `app/server/http_server.py` `app/server/auth.py` `app/server/*.html` | stdlib `http.server` 查课/重刷页 + `/admin` 后台；账号密码 PBKDF2 加盐、会话 Cookie、按请求实时读权限、失败锁定逐级加倍 |
| **内置浏览器** | `app/browser/*` `app/browser/js/ocs_bridge.js` | 独立 Profile、登录窗、CDP 无头真实播放、状态轮询桥、跨线程页面执行器、OCS 移植脚本 |

### 完整目录

```
学习通刷课/
├─ main.py                     # 入口：目录 → 建库 → QApplication → 主窗口
├─ app/
│  ├─ paths.py                 # 数据目录约定（CX_DATA_DIR 可重定向）
│  ├─ constants.py             # 接口地址 / UA / 枚举 / 默认配置 / 搜题接口槽位
│  ├─ core/
│  │  ├─ db.py                 # Schema + 迁移 + 连接管理
│  │  ├─ repo.py               # DAO：Account/Course/Chapter/Task/Snapshot/Bank/Config/Log
│  │  ├─ crypto.py             # AES-256-GCM，可选机器绑定
│  │  ├─ http.py               # HttpClient + ApiResult
│  │  ├─ textutil.py           # 标准化 / 相似度 / 答案归一化 / 选项切分
│  │  └─ bus.py                # SignalBus（Qt 信号排队到主线程 / headless 降级）
│  ├─ engines/
│  │  ├─ chaoxing_api.py       # 课程/章节/cards/媒体上报/测验/签到 + enc 签名
│  │  ├─ account.py            # AccountSession / AccountManager（会话校验、保活、熔断计数）
│  │  ├─ course.py             # 课程 → 章节 → 任务点全量同步（不覆盖本地完成态）
│  │  ├─ study.py              # 刷课引擎：PauseGate / 重试 / 降级 / 二次校验
│  │  ├─ answer.py             # 三级答题引擎 + 在线搜题轮询
│  │  └─ progress.py           # 四级进度 + 加权 + 断点续传
│  ├─ browser/
│  │  ├─ profile.py            # 每账号独立 QWebEngineProfile
│  │  ├─ login_dialog.py       # 内置登录窗 + Cookie/LocalStorage 提取
│  │  ├─ daxue_login_dialog.py # 大学搜题酱扫码登录窗
│  │  ├─ bridge.py             # 桥对象（QWebChannel 预留；现走 __cxState 轮询）
│  │  ├─ page_runner.py        # 跨线程同步的页面任务执行器
│  │  ├─ cdp_runner.py         # 随包 Chromium + CDP 真实播放执行器
│  │  ├─ mixed.py              # 执行器路由（秒刷 / 内置 / CDP）
│  │  └─ js/ocs_bridge.js      # 页面自动化脚本（播放/弹窗/题目/完成判定）
│  ├─ scheduler/               # 队列、状态机、线程池
│  └─ ui/                      # 主窗口、五个功能页、主题、后台任务
├─ tests/                      # 单测（文本/数据/进度/调度/完成判定/同步/日志）
├─ docs/screenshots/           # 脱敏后的界面截图
└─ tools/smoke_gui.py          # 离屏 GUI 自检 + 截图
```

---

## 3. 关键设计决策（为什么要这么写）

### 3.1 跨线程页面执行：worker 线程怎么调 QtWebEngine
QtWebEngine 只能在 GUI 主线程工作，而刷课引擎跑在工作线程。`page_runner.PageRunnerService` 提供一条同步通道：

```
工作线程 ──queue + Signal.emit──▶ 主线程 _PageJob（建 page / 注入脚本 / 等 loadFinished）
    ▲                                          │
    └────────── threading.Event 唤醒 ◀── finished ┘
```

`StudyEngine` 因此可以像调用普通函数一样调用 `page_executor(course, task)`，完全不需要知道页面必须跑在主线程。**这是整个「兜底模式」能落地的前提。**

### 3.2 信号总线：杜绝子线程碰界面
`core/bus.py` 内部是一个 `QObject` + `Signal(str, object)` 的 `_Bridge`。工作线程 `bus.emit()` 时 Qt 自动排队到主线程，界面订阅者永远在主线程执行。无 PySide6 时（pytest）退化为同线程回调，后端逻辑照常可测。

### 3.3 状态以服务端为准
- 每轮开跑前只按服务端 `pending_by_kid + cards` 生成待办队列，本地 `done/pending`
  不决定本轮是否执行；每个任务完成后再由 `_confirm_remote()` 回查；
  `attachment.job=false` 的文档属于非任务点附件，不要求 `job/document` 上报；
- 课程 100% 后 `verify_course()` 全量回查，服务端未标记的本地完成态**回滚为 pending**；
- 刷新缓存时 `TaskRepo.upsert` 只更新元数据，**不覆盖** `status/attempts`。

### 3.4 断点续传
视频每上报一次进度就 `save_checkpoint(task_id, position)`（`snapshot` 表）。重启后 `load_checkpoint` 接着播，已完成任务清除快照。

### 3.5 熔断与降级
单任务失败 → 重试（默认 3 次）→ `NeedPageFallback` 切页面模式 → 仍失败标记 `failed` 并继续下一个任务点；账号连续失败达 `study.fuse_failures`（默认 5）→ 状态置 `risk` 并停止该账号，避免触发风控。

### 3.6 身份一致性
API 模式和页面模式用**同一份 Cookie**：登录后 `seed_profile_cookies()` 把库里的 Cookie 灌回 `QWebEngineProfile.cookieStore()`，UA 也从同一配置读取。

---

## 4. 独立实现范围

本项目没有复制或改写第三方项目源代码。接口字段、页面结构和媒体上报规则来自
公开网页行为、浏览器网络记录和本项目对服务端的实际联调结果。

| 功能 | 实现 |
| --- | --- |
| 登录鉴权 | 官方登录页、内置浏览器 Cookie 提取、每账号 Profile 隔离 |
| 课程同步 | 课程列表、章节树、cards 解析、缓存和增量同步 |
| 媒体任务 | 页面播放、媒体上报参数生成、断点、降级和熔断 |
| 本地题库 | 题干清洗、加权相似度、选项正文重映射和安全回写 |
| 在线搜题 | 独立接口配置、大学搜题酱扫码登录、超时与失败切换 |
| 页面自动化 | iframe 递归定位、播放器控制、状态轮询桥和跨线程执行器 |
| 多账号调度 | 线程池、优先级队列、暂停/继续/停止和状态机 |
| 进度管理 | 服务端校准、四级进度、加权和二次校验 |

---

## 5. 接口实测记录（2026-10 对真实账号校准）

这一节是拿真账号跑出来的结论，**下次学习通改版优先看这里**。路径全部在
[`app/constants.py`](app/constants.py) 与 [`chaoxing_api.py`](app/engines/chaoxing_api.py)。

| 环节 | 实测结论 |
| --- | --- |
| 账号密码登录 | `POST passport2.chaoxing.com/api/login`（`name`/`pwd` 明文）可用；返回 `result:true` + `_uid` Cookie。触发验证码时 `result:false` |
| 课程列表 | `mooc1-api.chaoxing.com/mycourse/backclazzdata?view=json&rss=1` 正常，34 门课全部拿到 |
| 章节树 | **必须用** `mooc2-ans.chaoxing.com/mooc2-ans/mycourse/studentcourse?courseid=&clazzid=&personid=`；`mooc1/mycourse/studentcourse` 会被重定向到空间首页 |
| 章节锚点 | `<div class="chapter_item" id="cur<knowledgeId>">` + 上层 `catalog_name` 是章名；`chapterId` 只出现在 JS 变量里，不能用作锚点 |
| 章节序号 | 数据库内部 `chapter.idx` 从 `0` 开始；展示和执行排序必须保留 `0`，不能写成 `chapter_idx or 999`，否则第一章会被误排到最后。界面统一显示为 1 基序号 |
| 任务点 | `mooc-ans/knowledge/cards` 返回 **HTML**，数据在 `mArg = {…}` 里，需做括号平衡提取。**必须带** `num=0&mooc2=1&isMicroCourse=false&editorPreview=0`，否则只返回 6 KB 空壳 |
| 任务唯一键 | 同一附件可被复用到多个章节，数据库身份必须是 `(course_ref, chapter_ref, task_key)`；只按 `course_ref + task_key` 会把后出现的章节任务并入前一章（v2 schema 已迁移） |
| 卡片序号 | `num` 是**卡片序号（从 0 起）**，不是知识点序号；传知识点序号会拿到空壳（这个坑花了两轮才定位） |
| 视频时长 | `mooc1.chaoxing.com/ananas/status/{objectid}?k={fid}&flag=normal` → `{"duration":134,"dtoken":"…"}`。**必须带 Referer**，否则 403 |
| 视频上报 | `multimedia/log/a/{cpi}/{dtoken}`——第一段是 **cpi**，写成 userid 会 403。`enc` 为 MD5：`[{clazz}][{uid}][{jobid}][{objectId}][{pt_ms}][d_yHJ!$pdA~5][{dur_ms}][0_{dur}]`。另需 `otherInfo` 形如 `nodeId_{kid}-cpi_{cpi}-rt_d-ds_1-ff_1-be_0_0-vt_1-v_6-enc_{att_enc}`。单包是否成功只看响应 `isPassed`：`enableFastForward=1` 的课时实测可单包完成；`enableFastForward=0` 的课时即使页面能拖到末尾，最终包仍可能被拒绝并保留 `job`，必须连续播放 |
| 页面任务结构 | `cards?num=0/1/...` 每次响应用 `defaults.cardid` 区分结构。同一 `cardid` 下的多个附件属于单页课程；多个不同 `cardid` 才是顶部多卡片课程。程序会记录 `layout=single/multi`、`card_num/card_count`，单页不点击不存在的顶部标签 |
| 文档/课件上报 | `mooc-ans/job/document?jobid=&knowledgeid=&courseid=&clazzid=&jtoken=`——`jtoken` 取自 cards 的 attachment，无需自行签名。返回 `{"msg":"添加考核点成功"}` 即首次标记成功。**用 `multimedia/log` 发文档会返回 200 但不记账**。新版卡片中的 `attachment.job=false` 表示非任务点附件，PDF 页面同样返回 `hasJobToFinish()=false`，不能拿 `{"status":true}` 当成学习进度已增加 |

因此当前架构：**登录 / 课程同步 / 进度统计走 API；任务点完成默认走页面模式**
（真浏览器，不伪造签名），**文档走 `job/document` HTTP 直标**，**视频可选 HTTP 单包秒刷**。
`app/browser/js/ocs_bridge.js` 里已按实测结构处理：媒体元素要递归进 `#iframe → attach-module` 两层
iframe 才能拿到 `<video>`；页面判定完成后回传，Python 侧再落库。

> 视频秒刷：`config` 里把 `study.speed_mode` 设为 `1` 即开启，每个视频发一条
> `playingTime=duration & isdrag=4`（`speed.single_packet=0` 可切回多包模式）。
> `enc` 用 `media_enc()` 的 MD5 公式。页面可拖动不能证明单包一定成功；
> 服务端拒绝后默认回退真实播放器，受限视频从开头连续 2× 播放，直到远端
> `filed=true / has_job=false`。
> 默认值仍为 `0`（不开），必须由用户勾选确认。

### 仍然要校准的位置

1. `constants.API` 里的 URL；
2. `chaoxing_api.parse_chapter_html()`：依赖 `id="cur<knowledgeId>"` 与 `class="catalog_name"`；
3. `ChaoxingAPI.extract_marg()`：`mArg = {…}` 的括号平衡提取；
4. `get_cards()` 的参数集（`num=0` / `mooc2=1` / `editorPreview=0`）；
5. `js/ocs_bridge.js` 里的选择器（`.ans-job-icon`、`.questionLi` 等）与完成判定正则。

---

## 5.5 当前能力边界（2026-11-07 代码审查）

下表描述 2026-11-07 真实账号验收后的状态。视频、文档和 DeepSeek Flash 测验均已从未完成任务中选取单项验证，已完成任务不会重做。

| 能力 | 当前状态 |
| --- | --- |
| 账号密码登录 / 会话校验 | ✅ 真实账号验证通过 |
| 课程列表、章节树、任务点同步 | ✅ 每次同步都会刷新选中课程卡片；真实账号课程从旧缓存 7 条刷新为 50 条 |
| 服务端进度读取 | ✅ 兼容旧汇总文案和 2026-11 新版 `icon_yiwanc` 标记；真实课程读到 40/40 |
| 已完成任务处理 | ✅ 预校对会按章节完成状态和任务级 `filed` 回填本地，已完成任务不会重复提交 |
| 视频任务点 | ✅ 可单包完成的课时走 HTTP；单包被拒后不再拖尾，直接切换连续 2× 播放并由服务端确认。页面模式按 `objectid` 选择目标任务，并区分单页/多卡片 |
| 文档 / PPT 任务点 | ✅ `job/document` + `jtoken` HTTP 直标，约 2 秒/个；实测 `3.7 钻床钻孔.pptx` 首调返回「添加考核点成功」并推进进度。`job=false` 的附件识别为非任务点并直接放行；页面 `finishJob()` 只作为兜底动作，执行后仍必须回查服务端 |
| 电子书阅读（`insertbook`） | ✅ 使用 `/mooc-ans/job/book`；页面兜底定位 `innerbook/index.html` 并调用 `onchangepage(end, readstyle)`，到达末页后由学习通确认 `ans-job-finished` |
| 视频人脸验证 | ✅ 检测 `chapterVideoFaceQrMaskDiv` 后暂停课程并弹出官方二维码；不自动重试、不伪造身份 |
| 章节测验 / 作业 | ✅ DeepSeek Flash 解析 3 道题并全部作答，服务端返回 `success!` 后推进进度 |
| HTTP 秒刷 | ✅ 能通过单包的课时约 1 条请求完成；服务端拒绝时不再把 `playTime=100%` 当成完成，默认回退连续 2× 播放。错误心跳补发仍默认关闭 |
| 历史日志 | ✅ 持久保存、账号/级别/模块/关键词筛选、payload 查看和 CSV 导出 |
| AI 配置 | ✅ 配置页可填模型和 API Key，Key 使用 AES-GCM 加密存储 |
| 通用在线搜题 | ✅ `icodef`、`lyck6` 轮询，受“使用在线接口”开关控制 |
| 大学搜题酱 | ✅ 配置页独立卡片；内置官方扫码登录、Cookie 加密保存、在线搜题优先；额度耗尽会明确提示并停止本次运行重复请求 |

QtWebEngine 仍用于学习通账号登录窗；大学搜题酱使用原生二维码窗口，不依赖
WebEngine 或浏览器插件。页面刷课与视频默认交给随包 Chrome headless shell，
因为 QtWebEngine 缺少 H.264/AAC 解码能力。

题库选择题内部仍保存规范字母（如 `B`），但界面会显示对应选项正文（如
`B. 100`）。命中本地题库时会按当前页面选项文字重新映射字母，避免选项顺序
变化导致答错。旧版本字体解码产生的不可靠在线缓存会备份到
`bank_legacy_v1` 后隔离，不再参与自动答题。

> 2026-11-08 起新增随包 Chrome headless shell 作为唯一页面运行时：
> `canPlayType` 实测 `H.264=probably / AAC=probably`。程序优先使用随包运行时，
> 因此新电脑没有 Edge/Chrome 也能刷视频，并且不会显示外置浏览器窗口。
> 程序不再搜索或启动系统 Edge/Chrome；随包运行时缺失时会明确报发行包错误。

更完整的缺陷、复现证据和修复优先级见
[`PROJECT_REVIEW_2026-11-07.md`](docs/audits/PROJECT_REVIEW_2026-11-07.md)。

### 本轮修复

- `skipped` 不再计入完成数。
- 同一账号的任务改为串行，不同账号仍可并发。
- `isPassed / isFiled / jobFinish / playTime` 统一聚合为远端完成判定。
- 文档 `finishJob()` 失败不再无条件返回成功。
- 文档 `job=false` 与真实任务点区分，前者不再进入重试循环。
- 页面兜底后服务端仍未确认时，异常会进入统一重试/最终失败流程，不再逃出 `run_task()`。
- 章节清单把视频/PPT/作答明确标为“附件”，并额外显示服务端待完成数；本地附件全绿但服务端仍有任务时显示 `→`。
- 旧版本留下的视频/PPT 假完成会在开跑校对时被服务端状态纠正并重新排队。
- CDP 初始化失败会清理半启动状态并允许下次重试。
- 停止信号已传入页面播放、滚动和诊断用拖尾循环；生产回退不再拖尾。
- 重复同步会重新拉取章节卡片，教师新增任务可以被发现。
- 未接线的配置已删除，`sync.filter_finished` 和 `answer.auto_submit` 已真正生效。


调试技巧：把 `HttpClient(verbose=True)` 打开，或在「运行监控」页看 `WARN/ERROR` 日志里的 `status/err`，再对着 `data/` 里的原始回包（`course.raw`、`task.extra`）改字段。

---

## 6. 配置项

「配置」页可改，也可直接 `UPDATE config SET value=...`。全部键与默认值见 `constants.DEFAULT_CONFIG`：

| 键 | 默认 | 含义 |
| --- | --- | --- |
| `study.max_concurrency` | 3 | 并发账号数（1~8） |
| `study.video_interval` | 30 | 视频进度上报间隔（秒） |
| `study.jitter_ratio` | 0.2 | 所有节奏的 ± 随机浮动 |
| `study.retry_times` | 3 | 单任务重试次数 |
| `study.fuse_failures` | 5 | 单账号连续失败熔断阈值 |
| `study.verify_on_complete` | 1 | 完成后全量二次校验 |
| `answer.use_local` | 1 | 本地题库开关；关闭后完全不读取题库 |
| `answer.use_online` | 1 | 通用在线接口开关（`icodef` / `lyck6`），不控制大学搜题酱 |
| `answer.use_daxuesoutijiang` | 1 | 大学搜题酱独立开关；可与通用在线接口分别启停 |
| `answer.daxuesoutijiang_cookie` | 空 | 官方扫码得到的 `DXUSS` 登录态；AES-GCM 加密落库，不显示明文 |
| `answer.daxuesoutijiang_name` | 空 | 仅保存账号显示名，便于配置页识别 |
| `answer.use_ai` | 1 | AI 答题开关；关闭后不调用模型，也不产生费用 |
| `answer.bank_threshold` | 0.86 | 本地题库命中阈值 |
| `answer.min_delay` / `max_delay` | 3 / 10 | 每题随机延迟（秒） |
| `answer.online_skip_types` | 空 | 在线搜题跳过题型；默认不跳过。填空题和简答题都优先由大学搜题酱作答 |
| `answer.ai_model` | deepseek-flash | DeepSeek 兼容模型名 |
| `answer.ai_key` | 空 | API Key，配置页掩码显示、加密落库 |
| `study.speed_fallback_page` | 1 | HTTP 秒刷未通过后自动回退真实播放器；避免可拖动/受限视频被直接跳过 |
| `study.page_speed_mode` | 1 | 页面播放是否启用倍速 |
| `speed.single_packet` | 1 | HTTP 视频只发一条最终进度 |
| `speed.heartbeat_fallback` | 0 | 单包失败后是否补发 14 条心跳；受限视频默认关闭 |
| `study.video_speed` | 2 | 启用页面倍速播放时使用的速度（1~2×） |
| `sync.filter_finished` | 1 | 隐藏服务端标记为已结束/未开始的课程 |
| `answer.auto_submit` | 1 | 关闭时只求解不提交测验 |
| `runtime.keep_alive` / `_interval` | 1 / 600 | 会话保活开关与间隔 |

---

## 7. 使用流程

1. **添加学习通账号**：左侧 `＋` → 内置浏览器打开官方登录页 → 密码/扫码/滑块任选 → 自动抓 Cookie 并后台同步课程；
2. **登录大学搜题酱**：配置 → 大学搜题酱 → 内置扫码登录；二维码在应用窗口内生成，用大学搜题酱 App 的「我的 → 电脑端扫码」完成授权；
3. **选课**：课程页点「刷新列表」从服务端更新当前账号课程清单（不改章节）；
   勾选课程（可只显示未完成）→ 双击课程看章节任务明细；
4. **开刷**：点「开始刷课」→ 自动跳到运行监控页；单任务可暂停/继续/停止，不影响其它账号；
5. **看进度**：顶部全局进度、左侧账号状态点、课程页课程/章节百分比；
6. **收尾**：全部结束弹托盘通知；错题在「题库 → 错题本」里复盘。

题库页提供“刷新题库”按钮；进入页面和整轮刷课结束时也会自动刷新后台答案。

---

## 8. 边界说明

- 本工具只做**你本人账号**的任务自动化；不内置任何绕过服务端风控的手法，节奏控制（间隔、抖动、延迟）是为了贴近人工操作而不是对抗检测；
- 学习通若启用强风控（行为验证、设备指纹），API 模式会自然失败并降级到页面模式，页面模式失败则如实记为 `failed`，不会伪造完成；
- 接口报文随时可能改版，见第 5 节校准点。
