# -*- coding: utf-8 -*-
"""常量中心：接口地址、UA、任务类型、默认配置。

接口路径统一收敛在此处。若学习通前端改版，只改这里的 URL / 参数名，
上层引擎不需要动——这是「API 优先」能长期维护的前提。
"""

from __future__ import annotations

from enum import Enum

# ---------------------------------------------------------------- 站点与 UA
PASSPORT_URL = "https://passport2.chaoxing.com/login?fid=&refer=http://i.mooc.chaoxing.com"
MOOC_HOME = "https://i.mooc.chaoxing.com"
MOOC2_ANS = "https://mooc2-ans.chaoxing.com"
MOOC1 = "https://mooc1.chaoxing.com"
MOOC1_API = "https://mooc1-api.chaoxing.com"
MOBILE_LEARN = "https://mobilelearn.chaoxing.com"

DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

DEFAULT_HEADERS = {
    "User-Agent": DESKTOP_UA,
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

# ---------------------------------------------------------------- 接口路径
API = {
    # 课程列表（返回 channelList 里带 course.data，含 courseid/clazzid/cpi）
    "course_list": f"{MOOC1_API}/mycourse/backclazzdata",
    # 课程章节树（HTML，需正则抽取 chapterId / knowledgeId）
    "chapter_tree": f"{MOOC1}/mycourse/studentcourse",
    # 章节任务点（JSON，cards，含 attachments 附件与 jobid/objectid）
    "knowledge_cards": f"{MOOC1}/mooc-ans/knowledge/cards",
    # 视频/音频进度上报
    "media_log": f"{MOOC1}/mooc-ans/multimedia/log/a",
    # 文档/PPT 阅读上报
    "doc_log": f"{MOOC1}/ananas/modules/insertvideo/insertVideo",
    # 章节测验题目下发
    "work_questions": f"{MOOC1}/mooc-ans/work/selectWorkQuestionYiPiYue",
    # 章节测验整卷提交
    "work_submit": f"{MOOC1}/mooc-ans/work/addStudentWorkNewWeb",
    # 任务点完成状态回查
    "job_status": f"{MOOC1}/mooc-ans/knowledge/cards",
    # 会话校验（个人空间）
    "session_check": f"{MOOC2_ANS}/mooc2-ans/mycourse/stu?getinfo=1",
    # 新版个人空间：稳定返回真实姓名 / 昵称
    "user_space": f"{MOOC_HOME}/space/index",
    # 签到面板 / 提交
    "active_list": f"{MOBILE_LEARN}/pptSign/stuSignajax",
}

# ---------------------------------------------------------------- 任务类型
class TaskType(str, Enum):
    VIDEO = "video"
    AUDIO = "audio"
    DISCUSSION = "discussion"   # 主题讨论（insertbbs）
    DOCUMENT = "document"
    PPT = "ppt"
    QUIZ = "quiz"          # 章节测验
    HOMEWORK = "homework"
    SIGNIN = "signin"
    READ = "read"          # 阅读/讨论等其它
    UNKNOWN = "unknown"


TASK_TYPE_LABEL = {
    TaskType.VIDEO: "视频",
    TaskType.AUDIO: "音频",
    TaskType.DISCUSSION: "讨论",
    TaskType.DOCUMENT: "文档",
    TaskType.PPT: "课件",
    TaskType.QUIZ: "章节测验",
    TaskType.HOMEWORK: "作业",
    TaskType.SIGNIN: "签到",
    TaskType.READ: "阅读",
    TaskType.UNKNOWN: "未知",
}

# ---------------------------------------------------------------- 账号 / 任务状态
class AccountState(str, Enum):
    ONLINE = "online"
    NEED_LOGIN = "need_login"
    EXPIRED = "expired"
    RISK = "risk"          # 触发风控，暂停
    DISABLED = "disabled"


class TaskState(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    PAUSED = "paused"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"


class RunMode(str, Enum):
    API = "api"            # API 优先
    PAGE = "page"          # 页面兜底


class AnswerSource(str, Enum):
    LOCAL = "local"
    ONLINE = "online"
    AI = "ai"
    PAGE = "page"
    MANUAL = "manual"


# ---------------------------------------------------------------- 默认配置
DEFAULT_CONFIG: dict[str, str] = {
    "mcp.enabled": "0",
    "mcp.port": "8765",
    "mcp.token": "",
    "mcp.allow_write": "0",
    "mcp.allow_delete": "0",
    "legal.disclaimer_version": "",
    "study.max_concurrency": "3",          # 线程池并发数 2~5
    "study.speed_mode": "0",              # 1=秒刷（HTTP 直发上报，不开浏览器）
    "study.speed_fallback_page": "1",      # HTTP 未确认时回退真实播放器，避免可拖动视频被整批跳过
    "study.page_speed_mode": "1",          # 1=页面播放启用倍速
    "speed.single_packet": "1",          # 1=只发一条上报（实测 playTime 直接拉满，请求量降 15 倍）
    "speed.heartbeat_fallback": "0",     # 默认关闭；受限视频补发心跳也不会通过
    "study.quiz_only": "0",               # 1=纯答题（只做测验/作业，不刷视频和 PPT）
    "study.only_types": "",               # 任务类型过滤（逗号分隔，空=全部）：quiz,homework / video,audio / ppt,document
    "study.video_speed": "4",               # 页面播放器倍速（1~4x，播放器不支持时自动降级重试）
    "study.video_interval": "30",          # 视频进度上报间隔（秒）
    "study.jitter_ratio": "0.2",           # 随机浮动 ±20%
    "study.retry_times": "3",              # 单任务重试次数
    "study.fuse_failures": "15",           # 单账号连续失败熔断阈值（5 次太容易误伤限流场景）
    "study.confirm_timeout": "15",          # 服务端完成状态异步回写等待
    # 定时刷课（默认关闭）：每天在 schedule.start ~ schedule.end 之间自动刷所有账号的已启用课程（跨夜也支持）
    "schedule.enabled": "0",
    "schedule.start": "07:00",
    "schedule.end": "23:30",
    # 消息推送（Server酱·Turbo，https://sct.ftqq.com/）：默认关闭；SendKey 不写日志
    "notify.enabled": "0",
    "notify.serverchan_key": "",
    "notify.event_run_done": "1",
    "notify.event_run_failed": "1",
    "notify.event_account_alert": "1",
    "notify.event_schedule": "1",
    "notify.event_security": "0",
    # 答题来源的优先级。默认 **local → online → ai**：
    # 先查本地题库（免费，AI 答过的题会自动存进来），再查在线接口（免费），
    # 都没有才花钱问 AI。以前默认 "ai,local,online" 会让每题都先走 AI，
    # 题库永远是空的，每份作业都在全额付费。
    "answer.mode": "local,online,daxue,ai",
    # 三个独立开关：开启才参与答题，关闭后完全跳过。执行顺序固定为
    # local → online → ai；未命中题才交给下一个已开启来源。
    "answer.use_local": "1",
    "answer.use_online": "1",
    "answer.use_ai": "1",
    "answer.use_daxuesoutijiang": "1",
    "answer.daxuesoutijiang_cookie": "",
    "answer.daxuesoutijiang_name": "",
    "answer.min_delay": "3",
    "answer.max_delay": "10",
    "answer.online_timeout": "12",
    "answer.ai_model": "deepseek-flash",
    # AI 纠错：作答前额外调用 AI 还原字体混淆的形近错字（额外 AI 请求，默认关闭）
    "answer.ai_correct": "0",
    "answer.ai_key": "",
    "answer.bank_threshold": "0.86",       # 本地题库模糊匹配命中阈值
    # 在线搜题**跳过**的题型：默认不跳过。填空题和简答题都没有唯一标准答案，
    # 按用户要求交给在线搜题优先作答，未命中时继续走 AI。
    # 如需规避原文一字之差，可重新填入 2（填空题）或 4（简答题）。
    "answer.online_skip_types": "",
    "answer.auto_submit": "1",
    "sync.filter_finished": "1",
    # 多账号同步：不同账号并行（每账号内部课程顺序、章节 4 线程）
    "sync.account_concurrency": "4",
    # 界面主题：dark（默认，低眩光深色）/ light（明亮浅色）。配置页「外观」可切。
    "ui.theme": "dark",
    # 界面动效（按钮悬停 / 菜单淡入）：1=开启，0=减弱动效（即时切换，qt-ui-design §1.1 的 reduced-motion 开关）
    "ui.motion": "1",
    "browser.ua": DESKTOP_UA,
    # 页面自动化：注入 ocs_bridge.js / 用 JS 遍历 iframe 驱动播放，在部分课程页
    # 会触发 C++ 栈溢出（0xC00000FD，进程直接消失），因此默认关闭。
    # 默认行为退化为「打开页面 → 停留 N 秒 → 判定完成」，是否被学习通计入
    # 需要到网页端核对。
    "browser.inject_js": "0",
    "browser.enable_player": "0",
    "browser.block_risk_notify": "1",
    "runtime.keep_alive": "1",             # 会话保活
    "runtime.keep_alive_interval": "600",  # 秒
}

# ---------------------------------------------------------------- 在线搜题
# 免费公开接口，按顺序轮询，命中即返回。`parser` 决定请求格式和解析方式：
#   icodef  — cx.icodef.com/wyn-nb?v=4，表单 POST question=…，
#             返回 {"code":1,"data":"答案"}；code=-1 表示未收录（data 是提示语，
#             不能当答案用）
#   lyck6   — lyck6.cn/.../autoFreeAnswer，JSON POST {"question":…}，
#             答案在 result.answers[0][0]；免费额度有限，命中 429 直接放弃
#   generic — 通用槽位：url 里的 {q} 换成题干，GET/POST 自己发
#
# 2026-11-08 实测：icodef 可用（「PLC的输入模块一般使用_____来隔离…」→ 光电耦合器）；
# lyck6 返回 HTTP 429「免费题库请求请求频率过快」。
DAXUE_SOUTCAN_SEARCHER: dict = {
    "name": "大学搜题酱",
    "url": "https://www.daxuesoutijiang.com/dxai/submit/exercise/solve",
    "method": "POST",
    "parser": "daxuesoutijiang",
    "enabled": True,
}

DEFAULT_ONLINE_SEARCHERS: list[dict] = [
    {
        "name": "icodef",
        "url": "https://cx.icodef.com/wyn-nb?v=4",
        "method": "POST",
        "parser": "icodef",
        "enabled": True,
    },
    {
        "name": "lyck6",
        "url": "https://lyck6.cn/scriptService/api/autoFreeAnswer",
        "method": "POST",
        "parser": "lyck6",
        "enabled": True,
    },
]






