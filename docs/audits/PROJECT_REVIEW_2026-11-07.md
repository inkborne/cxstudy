# CxStudy 工程审查报告（历史归档）

日期：2026-11-07  
范围：`main.py`、`app/`、`tests/`、`README.md`、`CHANGELOG.md`  
方式：静态代码审查 + 本地单元测试 + 临时数据库复现 + 已有打包自检产物核对  
限制：本次没有使用真实学习通账号，也没有在真实 Edge/Chrome 中完整跑完视频、文档和测验链路。

## 结论

工程结构清楚，分层、线程边界、数据加密和核心状态机都体现了认真设计，作为测试版原型有明显完成度；但目前**不适合直接视为稳定生产版本**，主要原因是完成状态存在误报、同一账号并发会共享非线程安全会话、页面执行失败后的恢复不完整，以及关键浏览器链路缺少自动化回归。

修复后判断：**原型完成度较高，报告中的 P1/P2 功能缺陷已修复并有回归覆盖。** 视频播放、文档提交和测验提交仍需要在账号存在未完成任务时做一次端到端验收；本轮遵守“不重做已完成任务”的要求，没有重复提交。

> **2026-11-08 补充**：后续已使用真实账号完成视频秒刷、文档状态和 GUI/exe
> 复核。新增发现并修复了 `attachment.job=false` 的非任务点文档被反复上报、
> 页面兜底后的 `TaskFailed` 逃出 `run_task()` 两个问题；测试基线更新为 52 项。

## 修复状态

| 项目 | 状态 | 回归证据 |
| --- | --- | --- |
| `skipped` 完成统计 | 已修复 | `test_skipped_is_not_completed` |
| 同账号并发共享 Session | 已修复 | `test_same_account_is_serialized_but_other_account_can_run` |
| 文档假完成 | 已修复 | `finishJob()` 结果直接传递，未知完成不再落 done |
| 二次校验字段不完整 | 已修复 | `test_task_completion_*`、线上 40/40 进度与已完成项回填 |
| CDP 失败不可恢复 | 已修复 | 真实 Edge/CDP 启动、连接、关闭通过 |
| 停止不即时 | 已修复 | 取消信号贯穿 CDP 与页面执行器 |
| 增量同步永久跳过 | 已修复 | `test_refresh_discovers_new_task_in_existing_chapter`，线上 7→50 条 |
| 配置未接线 | 已修复 | 删除无效项，过滤与自动提交开关已生效 |
| 在线搜题占位地址 | 已修复 | 默认关闭，不再发送占位请求 |
| 测验浏览器/部分提交 | 已修复 | 统一浏览器发现，答案不完整拒绝提交 |
| 页面超时不取消 | 已修复 | 超时向主线程投递取消请求 |
| 临时客户端泄漏 | 已修复 | `finally` 关闭 |

## 验证结果

- `py -m compileall -q app main.py tests`：通过。
- 修复后 `py -m pytest`：41 个测试全部通过；修复前基线为 30 个。
- 测试覆盖集中在文本处理、数据库、进度计算和刷课引擎的模拟分支。
- 未覆盖真实 GUI 交互、QtWebEngine、Edge/CDP、调度器并发、网络改版和真实提交。
- 已有 `dist/smoke_report.json` 记录 WebEngine 初始化、主窗口启动和截图成功，但该自检不验证业务链路。

## 高优先级问题

### P1-1 [已修复]：`skipped` 被计入已完成，界面会误报 100%

证据：

- `app/core/repo.py:292`
- `app/engines/progress.py:22`
- `app/engines/progress.py:25`
- `app/engines/progress.py:33`
- `app/engines/progress.py:56`
- `app/ui/pages/course_page.py:144`

任何 `status='skipped'` 的任务都会被 `TaskRepo.counts()`、课程进度、章节进度和课程页统计成 `done`。任务被跳过并不代表服务端认可完成；例如“题目接口无数据”“题型不支持”也会成为 `skipped`。

已复现：在临时数据库中创建一个任务，设为 `skipped` 后，`TaskRepo.counts()` 返回 `{'total': 1, 'done': 1}`，`course_progress()` 返回 `100.0%`。

影响：课程可能显示 100% 并标记 `finished`，但实际仍有未完成任务。后续 `_refresh_course_counts()` 又会用这个本地统计覆盖服务端数字，进一步放大误报。

建议：只有 `done` 进入完成数；`skipped` 单独统计。是否根据服务端状态恢复为 `done` 必须显式判断，不能默认等价。

### P1-2 [已修复]：同一账号的多门课程会并发共享 `requests.Session`

证据：

- `app/ui/main_window.py:345`：一次把当前账号选中的所有课程提交给调度器。
- `app/scheduler/scheduler.py:52`：每个工作线程通过 `account_manager.get()` 取会话。
- `app/engines/account.py:130`：同一账号返回同一个 `AccountSession`。
- `app/engines/account.py:33`：该会话内部只有一个 `HttpClient/requests.Session`。

`requests.Session` 不是线程安全的。当前默认并发为 3，因此同一账号的多门课程可能同时在 precheck、答题、确认和网络请求阶段操作同一个 Cookie Jar，同时并发修改 `fail_streak`。

影响：Cookie/连接污染、请求偶发失败、熔断计数不稳定；问题通常难以稳定复现。

建议：按账号串行，或为每个工作单元复制独立会话；账号级状态使用锁保护。

### P1-3 [已修复]：文档任务可能被无条件判为成功

证据：

- `app/browser/cdp_runner.py:1018`：取得 `_finish_document_job()` 的返回值。
- `app/browser/cdp_runner.py:1023`：无论该返回值是 `True` 还是 `False`，都返回 `True`。
- `app/engines/study.py:811`：远端确认只检查若干 `property` 字段。
- `app/engines/study.py:835`：字段缺失时返回 `None`，上层会信任本地状态并标成 `done`。

影响：`finishJob()` 没执行或没找到 PDF 模块时，页面执行器仍报告成功；远端字段缺失时又会信任本地，形成假完成。

建议：页面执行器返回实际结果；统一使用服务端可证明字段（`isPassed`、`isFiled`、`jobFinish`、`filed`、有效 `playTime` 等）确认。确认结果未知时应保留为待核验，不应直接完成。

### P1-4 [已修复]：二次校验可能回滚真实完成，也可能完全跳过校验

证据：

- `app/engines/study.py:854`：远端完成集合只读取 `property.isPassed`。
- `app/engines/study.py:860`：仅在 `remote_done` 非空时执行回滚。

只靠 `playTime` 达到阈值的视频，以及通过 `isFiled/jobFinish` 完成的文档/作业，不会被放进 `remote_done`。如果同一章节另有一个任务通过 `isPassed`，其他真实完成任务也可能被回滚为 `pending`；如果整张卡片都没有 `isPassed`，校验则完全不生效。

建议：复用统一的完成字段判定，并显式区分 `True / False / unknown`；不要用“集合非空”当作校验已覆盖。

### P1-5 [已修复]：CDP 启动一次失败后，该账号可能一直不可用直到重启

证据：

- `app/browser/cdp_runner.py:454`：只要 `_cdp` 非空就认为浏览器已就绪。
- `app/browser/cdp_runner.py:485`：在 `attach()` 前赋值 `_cdp`。
- `app/browser/cdp_runner.py:486`：`attach()` 可能抛异常。

当 `attach()` 或后续初始化失败时，`_cdp` 仍保留为非空对象。下一次 `ensure()` 会直接返回，不再启动或重连浏览器，之后的请求持续失败，直到程序重启或退出时执行 `close_all()`。

建议：初始化过程中发生异常时回滚 `_cdp`、关闭 WebSocket 和子进程；把“已创建对象”和“已成功就绪”区分开，并为一次启动失败提供自动重试。

### P1-6 [已修复]：“暂停/停止”对 Edge 播放任务不是即时生效

证据：

- `app/scheduler/scheduler.py:195`：停止时只设置 `PauseGate`。
- `app/scheduler/scheduler.py:204`：立即把单元标成 `STOPPED`。
- `app/browser/cdp_runner.py:977`：同步播放流程内部没有取消令牌。

当前 CDP 播放循环、页面导航和部分答题等待不能直接读取 `PauseGate`。用户点击停止后，界面已经显示“已停止”，后台 Edge 仍可能继续播放并上报；页面返回成功后还可能继续走完成分支。

建议：把取消令牌传入执行器，在循环、等待和导航前后检查；只有工作线程确认退出后才进入 `STOPPED`。

## 中优先级问题

### P2-1 [已修复]：增量同步永久跳过已同步章节

`app/engines/course.py:91` 只按“该章节已有任意任务”决定跳过，课程页调用的 `sync_course_detail()` 也没有暴露强制刷新入口。教师后来新增的附件不会被发现，除非通过配置或工具强制同步。

建议：增量同步仍拉取卡片并做任务级 upsert，或者在 UI 提供“强制刷新本章/本课程”。

### P2-2 [已修复]：配置页存在未接线选项

修复前 `sync.cache_days`、`sync.filter_finished`、`study.strict_precheck` 没有实际消费路径，配置页却把它们显示为有效设置。现已删除未使用项，并接线 `sync.filter_finished` 与 `answer.auto_submit`。

建议：接线或从 UI/默认配置中移除。

### P2-3 [已修复]：在线搜题默认地址是占位符

`app/constants.py` 中的 `api.example-tiku.com`、`api.example-ocsearch.org` 不可用，但默认搜题优先级仍包含 `online`。没有配置真实接口时，该层只会增加超时和日志。

建议：默认禁用，或在配置页提供真实接口配置与健康检查。

### P2-4 [已修复]：测验链路存在可移植性和部分提交风险

- `app/engines/quiz.py:211` 固定使用 `EDGE_CANDIDATES[0]`，只安装 Chrome 或 Edge 位于其他路径时会直接启动失败。
- AI 只返回部分答案时仍会继续提交；`app/engines/quiz.py:644` 对缺失答案直接跳过，但 `totalQuestionNum` 仍是整套题数量，可能导致整卷提交失败。

建议：使用统一的浏览器发现函数；提交前要求答案覆盖全部可答题项，否则中止并保留原因。

### P2-5 [已修复]：页面服务超时不会取消底层任务

`app/browser/page_runner.py:682` 的调用方超时后返回 `False`，但主线程中的 `_PageJob` 没有被取消或清理。串行队列可能被一个已经“超时”的页面继续占用，后续任务无法开始。

建议：超时后投递取消消息，停止定时器、解绑页面并释放队列槽位。

### P2-6 [已修复]：并发同步存在短生命周期客户端泄漏风险

`app/engines/course.py:171` 为每章创建一个新的 `HttpClient`，但没有显式 `close()`。大量章节同步时会反复创建连接池，连接释放依赖对象回收时序。

建议：在 `finally` 中关闭临时客户端。

## 低优先级问题（功能项已修复）

- `AccountRepo.set_state(..., note)` 会把备注字段改成状态说明，可能覆盖用户自定义备注。
- 任务从 `done/skipped` 重置为 `pending` 时没有清空 `done_at`。
- 启动时直接清空 `data/temp`，而程序没有单实例保护；同时启动两个实例可能删除另一个实例正在使用的浏览器 Profile。
- `secret.key` 首次创建不是原子操作，多进程同时启动时有覆盖风险。
- `ConfigRepo.set_many()` 逐项提交，不是事务操作；中途失败会留下部分旧、部分新配置。
- 多个核心文件接近或超过 700 行，`study.py` 已接近 900 行，职责偏多，后续修改风险较高。

## 工程评价

### 做得好的地方

- 分层明确：路径、常量、数据层、HTTP、业务引擎、调度和 GUI 分区清楚。
- 关键设计有理由：SQLite WAL、每线程连接、Cookie AES-GCM、跨线程信号、调度队列、断点快照均有明确意图。
- 注释记录了大量真实踩坑，对后续维护价值很高。
- 单元测试能覆盖纯逻辑主路径；修复后扩展到 41 个测试并全部通过。
- 打包自检已经验证了 onefile、WebEngine 和主窗口启动。

### 主要短板

- “任务完成”缺少单一、可信、可测试的判定入口，导致多处逻辑各自推断。
- 单账号并发没有资源隔离，线程安全只解决了一部分。
- 浏览器和 GUI 是系统复杂度最高的部分，却几乎没有自动化测试。
- 设置项、README、CHANGELOG 与代码曾出现明显漂移。
- 项目不是 Git 仓库，没有 CI、lint、类型检查、覆盖率门槛或可追溯的变更历史。

## 建议修复顺序

1. 修正 `skipped` 完成统计，并增加回归测试。
2. 统一远端完成判定，禁止 `unknown` 自动转 `done`。
3. 修复同账号并发会话共享；短期可先按账号串行。
4. 修复 CDP 初始化失败的重试与资源回滚。
5. 让停止信号贯穿 CDP、页面和答题执行器。
6. 把增量同步改成任务级更新，并增加强制刷新。
7. 删除或接线未使用配置，补齐真实浏览器链路的集成测试。

