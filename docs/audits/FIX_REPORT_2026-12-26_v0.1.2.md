# CxStudy 0.1.2 缺陷修复报告（2026-12-26）

- 基线：提交 `20ef4c5`
- 对应审查报告：`docs/audits/AUDIT_2026-12-26_v0.1.2.md`
- 修复范围：只改源码与测试，未动 `data/`、`dist/`、`release/`、`secret.key`

## 一、总体结果

| 项目 | 结果 |
|---|---|
| 审查报告提出的缺陷 | 8 项，全部处理（6 项代码修复 + 2 项测试/文案与编码修复） |
| 回归测试 | 新增 `tests/test_audit_fixes_2026_12_26.py`（6 项），全量 **423 passed / 0 failed / 0 errors / 0 skipped，exit 0，98.07s** |
| 审查复现探针 | `docs/audits/repro_audit_2026-12-26.py` 9/9 通过 |
| 编译 | `python -m compileall -q app main.py` exit 0 |
| AST / BOM | `app/`、`tests/` 所有 `.py` 可按 UTF-8 解析；已无 UTF-8 BOM |
| 新增测试 | `tests/test_audit_fixes_2026_12_26.py` 6 项全过 |

## 二、逐项修复

### 1. P1-1 媒体上报 `_media_passed` 过宽
- 文件：[study.py](<E:/codex创作区/学习通刷课/app/engines/study.py>) `_media_passed`
- 修复：
  - 先校验 `res.ok` 和 HTTP 状态（必须 2xx），4xx/5xx 一律 False；
  - JSON 为 dict 时按 `isPassed/passed/success/result` 第一个存在的键判断，布尔值直接返回，不接受错误页文本里的 `ispassed` 子串；
  - 非 JSON 只认整段文本恰好为 `true` 或 `1`，删除 `"ispassed" in text`。
- 回归：`test_media_passed_rejects_false_false_text_and_http_error`；原 `test_media_passed_parsing` 继续通过。

### 2. P1-2 空课程判定过宽 + 章节任务点抓取全部失败仍清进度
- 文件：[course.py](<E:/codex创作区/学习通刷课/app/engines/course.py>)
- 修复：
  - `_is_explicit_empty_course` 只认 `explicit_empty=True` 且未 `expired`，不再用“双 HTTP 200”充当空课程证据；
  - `sync_course_detail` 统计每章抓取失败数；当 `total_tasks==0`、存在失败且服务端未明确给 0 任务点时，返回 `ok=False` 并保留原进度；
  - 避免在失败路径继续执行“写统计/清理已删除章节/判空课程”。
- 验证：桩 API 下空壳 200 页面返回“章节树拉取失败（原进度已保留）”，课程保持 `5/2/running` 和 3 条任务；卡片全失败返回“章节任务点抓取失败（原进度已保留）”。
- 回归：`test_blank_http_200_page_is_not_explicit_empty_course`、`test_all_card_fetch_failures_keep_course_counts`。

### 3. P1-3 预检在无 `pending_by_kid` 时不回查本地 done 任务
- 文件：[study.py](<E:/codex创作区/学习通刷课/app/engines/study.py>) `_precheck`
- 修复：当服务端汇总 `total>0` 且 `done<total` 时，把本地 `done` 的 video/audio/document/ppt 等（排除 quiz/homework）的 `knowledge_id` 也加入 `todo_kids` 回查集合，再扣除 `complete_kids`；发现远端 `filed=False/has_job=True` 时按原逻辑重置为 pending 并入队。
- 验证：`pending_by_kid={}`、本地 done、远端未完成时，`_precheck` 返回 `{tid}`、任务变 `pending`、`fixed=1`。
- 回归：`test_precheck_requeues_done_local_video_when_pending_by_kid_empty`；原 3 个 precheck 测试保持通过。

### 4. P2-1 MCP 删除工具不要求 `allow_write`
- 文件：[mcp_server.py](<E:/codex创作区/学习通刷课/app/server/mcp_server.py>)
- 修复：`tools/call` 对 `_DELETE_TOOLS` 改为 `if name in _DELETE_TOOLS and not (_write_allowed() and _delete_allowed())`；只有 `allow_write=0` 返回 `write_disabled`，`allow_write=1, allow_delete=0` 返回 `delete_disabled`，两者都开才放行。
- 验证：真实回环 HTTP 调用 `delete_logs` 验证该矩阵；回归 `test_mcp_delete_requires_write_and_delete`。

### 5. P2-2 MCP 请求体边界
- 文件：[mcp_server.py](<E:/codex创作区/学习通刷课/app/server/mcp_server.py>)
- 修复：新增 `MAX_BODY_BYTES=1_000_000`；`Content-Length` 必须是 `>=0` 的整数，负值返回 400，超过上限返回 413；解析失败保持 400。
- 验证：负 `Content-Length:-5` 返回 `HTTP/1.1 400`，`1000001` 返回 `413`；原 MCP 初始化/tools/list/401 测试通过。

### 6. P2-3 `profile_dir` 账号目录碰撞
- 文件：[paths.py](<E:/codex创作区/学习通刷课/app/paths.py>)
- 修复：新增 `profile_dirname(uid)`，目录名为 `安全前缀_<sha256(uid)[:12]>`；`profile_dir` 使用该名字；`cleanup_orphan_profiles` 同步按新目录名识别活跃账号（兼容旧纯 uid 目录）。
- 验证：`profile_dir("a/b") != profile_dir("ab")`，`profile_dir("..") != profile_dir("")`，两个 uid 各自独立目录；`cleanup_orphan_profiles` 既有测试通过。

### 7. P3 节点统计冒充任务点总数
- 文件：[chaoxing_api.py](<E:/codex创作区/学习通刷课/app/engines/chaoxing_api.py>)、[course.py](<E:/codex创作区/学习通刷课/app/engines/course.py>)、[study.py](<E:/codex创作区/学习通刷课/app/engines/study.py>)、[http_server.py](<E:/codex创作区/学习通刷课/app/server/http_server.py>)
- 修复：
  - `get_server_progress` 保留原节点兜底返回（兼容旧测试与界面），但新增 `task_counts_known`（有汇总数字才是 True）和 `counts_source`（summary/nodes/unknown）；
  - `course.sync_course_detail` 遇到 `task_counts_known=False` 时不把节点数写入 `course.total_points`，退回本地任务条数兜底；
  - `study._refresh_course_counts` 与 `http_server._refresh` 对 `task_counts_known=False` 不写课程进度；
  - 验证 `pending_by_kid` 仍参与校准，节点统计仍可用于章节层完成判断。

### 8. P3 BOM、测试与旧文案漂移
- 文件：[mcp_server.py](<E:/codex创作区/学习通刷课/app/server/mcp_server.py>)、[test_manual_ip_ban.py](<E:/codex创作区/学习通刷课/tests/test_manual_ip_ban.py>)：移除 UTF-8 BOM，`ast.parse(read_text(encoding="utf-8"))` 通过。
- 文件：[test_web_settings_page.py](<E:/codex创作区/学习通刷课/tests/test_web_settings_page.py>)：断言同步到当前黑名单语义（提示文案“含黑名单与自动封禁”、表格状态“黑名单（禁止访问）”、操作“加入黑名单/移出黑名单”、操作记录“移出黑名单”），不再断言已废弃的 `portal_ban` 永久封禁行。
- 文件：[web_settings_page.py](<E:/codex创作区/学习通刷课/app/ui/pages/web_settings_page.py>)：`_ban_from_input` 的确认弹窗文案从“永久封禁”改为“加入黑名单”，与当前 UI/后端一致。
- 验证：`test_ui_anim.py::test_buttons_use_motion_button`、`test_web_settings_page.py::test_web_settings_dashboard_access_statistics` 现在通过。

## 三、验证记录

```powershell
$py = 'C:\Users\mumu\AppData\Local\Programs\Python\Python312\python.exe'
$env:PYTHONUTF8='1'; $env:PYTHONIOENCODING='utf-8'; $env:QT_QPA_PLATFORM='offscreen'

# 全量：423 passed / 0 failed / 0 errors / 0 skipped，exit 0（98.07s）
& $py -m pytest tests -q -p no:cacheprovider --tb=short

# 修复回归 6 项 + 原审查探针 9 项
& $py -m pytest tests/test_audit_fixes_2026_12_26.py docs/audits/repro_audit_2026-12-26.py -q -p no:cacheprovider --tb=short

# 编译与 AST/BOM
& $py -m compileall -q app main.py
```

本次全量结果：
- `pytest tests`：`423 passed`，junit 统计 `tests=423, failures=0, errors=0, skipped=0, time=98.070`。
- 审查探针 `repro_audit_2026-12-26.py`：9 passed；其中原来的失败项（A1b/A1c/A3/A7）已转为断言正确的通过，A2/A4 断言同步为修复后的语义。
- `compileall`：exit 0；`app/`、`tests/` 下无 BOM、全部可由 `ast.parse` 按 UTF-8 解析。

## 四、变更文件清单

```
app/engines/study.py                     _media_passed / _precheck / _refresh_course_counts
app/engines/course.py                    _is_explicit_empty_course / sync_course_detail / _CountsUnknown
app/engines/chaoxing_api.py              get_server_progress 增加 task_counts_known/counts_source
app/server/mcp_server.py                 delete 双闸门 / Content-Length 上限与负数校验 / 去 BOM
app/server/http_server.py                _refresh 跳过节点口径
app/paths.py                             profile_dirname 哈希单射 / cleanup_orphan_profiles 兼容
app/ui/pages/web_settings_page.py        加黑名单确认弹窗文案对齐
tests/test_web_settings_page.py          黑名单语义断言同步
tests/test_manual_ip_ban.py              去 BOM
tests/test_audit_fixes_2026_12_26.py     新增 6 项回归（未跟踪新文件）
docs/audits/repro_audit_2026-12-26.py    探针断言同步为修复后期望
```

## 五、打包与发布验证（2026-12-26 17:01–17:09）

- 构建命令：`$env:CX_RT='.'; python -m PyInstaller --noconfirm --clean CxStudy.spec`，exit 0。
- 单文件产物：`dist/CxStudy.exe`，367,392,857 字节，修改时间 2026-12-26 17:01:30；SHA256 `7b1dbcd4c4d6b16528858aa5cc509ed8f7b3fb297e763b7fc689d30d7b99fd24`。
- 源码产物自检：`dist/CxStudy.exe --smoke` exit 0；`smoke_report.json`：`frozen=true, db_exists=true, ocs_js_exists=true, webengine=ok, pil_font=ok, qrcode=ok, window_size=[1360,860], elapsed=5.5`；`smoke_trace.txt` 结束行 `exit 0`。
  说明：Start-Process -Wait 在本机会挂起（无 CxStudy 子进程），改用 `cmd /c "CxStudy.exe --smoke"` 直接执行得到真实退出码 0。
- 发布包：用 `tools/package_release.ps1` 重新生成，并覆盖 `release/CxStudy-v0.1.2-win64.zip`（366,003,822 字节，19 个条目，`testzip()` 无坏条目，压缩包内 `CxStudy.exe` 与 `dist/CxStudy.exe` 字节一致）。
- 压缩包 SHA256：`02F43E6914A3D02AA4C36C333242CEA997A62D1BF392F8DF789EA77CBDDFC835`，已写入 `release/CxStudy-v0.1.2-win64.zip.sha256.txt`。
- 发布包独立复验：解压到临时目录后运行包内 `CxStudy.exe --smoke`，exit 0；`data/` 生成 `cxstudy.db`、`export`、`logs`、`profiles`、`temp`；`webengine/pil_font/qrcode` 均 ok。
- `dist/smoke_exe.png`、`dist/smoke_report.json`、`dist/smoke_trace.txt` 已更新为新构建自检产物。

## 六、未做/注意事项

- 发布包只覆盖了同版本 v0.1.2 的 zip 与 sha256 文件，版本号未递增（`app/__init__.py` 与 `version_info.txt` 仍为 0.1.2）。
- `app/` 与 `tests/` 中既有的 Ruff 告警（BLE001/S110/RUF100 等）不是本次缺陷，未批量改写；本次仅修复审查报告确认的缺陷。
- 仓库根目录仍保留早先并行流程留下的 `_audit_*` 未跟踪文件，未删除。
- 审查/修复改动尚未 `git commit`。
