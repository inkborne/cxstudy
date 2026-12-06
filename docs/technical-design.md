# CxStudy 技术执行说明

本文件承接 README 中的详细执行策略、接口状态判定和页面兼容说明。

## 执行策略

- 登录、课程/章节/任务点同步和进度统计优先走 API。
- 媒体和文档任务使用随包无窗口 Chromium 页面，让学习通前端自行上报。
- 完成状态必须由服务端字段确认；请求失败或字段未知时不会把任务标成完成。
- `attachment.job=false` 的非任务点文档会被识别，避免反复发送无效上报。
- HTTP 视频单包是否完成只以服务端 `isPassed` 为准。
- 页面能拖动不代表服务端接受 `isdrag=4` 直接完成包；被拒绝时自动回退真实播放器。
- 普通 403 会刷新视频签名后重试一次；401/404 只停止当前任务。
- 只有出现 `antispider`、`9100`、操作异常或验证码文案时才会冷却账号。
- 受限视频出现问题时会降级为 1×；页面动作完成不等于任务点完成。
- 随包 Chromium 保留 H.264/AAC，不要求目标电脑预装 Edge/Chrome。
- 作业入口按 `workid` 精确匹配，不使用第一个作业兜底。
- 播放器强制 1× 时，当前课程后续视频直接按 1× 播放。
- 登录态会从 Cookie、LocalStorage、Profile、`p_auth_token` JWT 和 `DSSTASH_LOG` 中恢复。
- 添加账号使用一次性 Profile，必须由用户明确点击提取会话。
- 账号姓名从个人空间 `personalName / user-name` 提取，备注优先显示。

## 页面结构兼容

- 单页课程：同一 `cardid` 下直接定位目标任务。
- 多卡片课程：按任务 `cardid` 切换顶部标签。
- 无 `job/jobid/jtoken` 的 `insertimage` 仅作为展示页。
- 媒体、文档和题目 iframe 会递归定位。
- 日志中的“页面动作完成”只表示播放器动作结束，不是服务端完成。

## 接口维护

接口地址集中在 [`app/constants.py`](../app/constants.py) 的 `API` 字典中。学习通改版时优先检查：

- `app/constants.py`
- `app/engines/chaoxing_api.py`
- `app/browser/cdp_runner.py`
- `app/browser/js/ocs_bridge.js`
