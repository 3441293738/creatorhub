# 更新日志

此处记录各版本的用户可见变化；是否已经发布，以 GitHub Releases 中的正式安装包为准。

## [0.14.2]

### 小红书 / 海外小红书无验证码 HTTP 461 误判修复、验证页精准直达与混合模式回退

- **无验证码 HTTP 461 频控识别、验证页地址透传与混合采集回退修复（`app/platforms/xhs/responses.py`、`app/risk.py`、`app/engine/collection.py`、`app/engine/collection_discover.py`、`app/engine/collection_comments.py`、`app/engine/monitor.py`、`app/engine/feed_fetch.py`、`app/engine/feed_watches.py`、`app/services/collections.py`、`app/api/collections.py`、`app/api/feed_collections.py`、`app/browser/xhs_fetcher.py`）**：区分 HTTP 471 安全验证与无验证码响应头的 HTTP 461 接口频控，避免无验证码 HTTP 461 被误判为必须人工验证；修复关键词采集与首页推荐流采集触发风控时验证页地址错位，优先透传已记录的账号真实验证码/触发页地址（`_active_risk_verification_url`），并修复小红书与海外小红书混合模式（`hybrid`）在搜索、详情与评论抓取时未正确回退浏览器及续跑重复请求已完成作品的问题。
- **小红书 / 海外小红书页面抓取 `block_media` 参数透传修复（`app/browser/xhs_fetcher.py`、`app/browser/rednote_fetcher.py`、`app/engine/growth_fetch.py`）**：修复页面抓取与作品增长采集未向 `_visible_page_scope` 透传 `block_media` 参数的问题（#78）。

### YouTube 品牌频道资料防回退修复与账号矩阵一键切换频道

- **YouTube 品牌频道会话持久化修复与多频道切换入口（`app/api/platform_tools.py`、`app/browser/youtube_fetcher.py`、`app/platforms/youtube/client.py`、`app/platforms/youtube/extract.py`、`app/platforms/youtube/protocol.py`、`app/platforms/youtube/publish.py`、`app/services/account_profiles.py`、`app/engine/health_probes.py`、`frontend/matrix/account-matrix.jsx`、`frontend/app/05-accounts.js`、`app/web/workbench.css`）**：追踪并透传 `DELEGATED_SESSION_ID` 与品牌频道 `page_id`，修复 YouTube 品牌频道在资料刷新与登录态体检时回退为个人号的问题；新增 `POST /api/youtube/channels/switch` 接口以及账号矩阵和平台工具中的切换频道入口，支持在隔离浏览器内切换个人号与品牌频道后自动保存登录态并刷新频道资料（#84）。

### 运行环境兼容、文案清理、内置公告、健康检查与静态预览兼容

- **Windows + Python 3.13+ Proactor 断连补丁兼容（`app/services/lifecycle.py`）**：新增 `_detach_proactor_server` 按目标方法签名自适应调用无参 `_detach()` 与 Python 3.13+ 的 `_detach(transport)`，修复对端异常断连时补丁报错的问题（#88）。
- **赞助商文案清理与社区二维码更新（`app/services/login_flows.py`、`frontend/app/04-auth-login.js`、`README.md`、`README_EN.md`、`guide/index.html`、`assets/community/wechat-group.png`）**：移除已结束合作的 IPWO 赞助商展示及相关资源与登录指引文案引用，同步更新 CreatorHub 交流群 10 二维码。
- **内置系统公告、客户端健康检查与静态在线预览兼容**：同步更新内置系统公告至 `v0.14.2`（`seq=8`）并重新构建前端与桌面端资源；补齐桌面增量更新健康检查对 YouTube 品牌频道切换与会话透传、小红书/海外小红书混合模式回退与验证页解析及 Windows Proactor 断连兼容的校验，并更新静态在线预览的 YouTube 频道切换接口、品牌频道字段与公告版本号兼容；v0.2.0 及以上 Windows 客户端可在启动中心检查更新，请先完成正在运行的任务，安装后手动启动服务。

## [0.14.1]

### 小红书 / 海外小红书评论采集与防弹窗修复、HTTP 461 人机验证识别与分域冷却

- **HTTP 461 / 471 人机验证精准识别与分域冷却隔离（`app/platforms/xhs/responses.py`、`app/platforms/xhs/client.py`、`app/platforms/rednote/client.py`、`app/engine/comment_watches_ext.py`、`app/api/risk_control.py`、`app/api/settings.py`）**：精准解析 HTTP 461 / 471 响应头中的 `verifytype` / `verifyuuid` 并标记为 `verification_required` 风险异常，避免按普通接口错误盲目重试或误回退弹出浏览器；小红书与海外小红书 API 兼容冷却按业务域（`scope`）隔离，风控人工解除或切换读取模式（`PUT /api/settings/engine`）时立即清理残留冷却，切至纯 API 直连时自动回收闲置后台常驻有头浏览器（不干扰手动打开的登录/查看窗口）。
- **Windows 后台常驻浏览器置底防抢焦与关窗识别（`app/windowing.py`、`app/browser/manager.py`、`app/risk.py`、`app/diagnostics.py`、`app/browser/proxy.py`）**：新增 `restore_windows_to_back` 与按浏览器 PID 精准匹配置底逻辑，避免后台恢复或评论采集时浏览器窗口弹出抢夺桌面焦点；新增 `is_browser_closed_error` 识别手动关闭浏览器窗口（`browser_closed`），诊断摘要新增常驻后台浏览器数量与平台分布统计并细化 SOCKS5 上游代理错误日志。

### 全平台风控早停、主页监控同账号熔断与人机验证页面一键直达闭环

- **人机验证页面自动记录与风控中心「去验证」一键直达（`app/models.py` `AccountRiskState.verification_url`、`app/risk.py`、`app/api/risk_control.py`、`app/api/account_browser.py`、`frontend/app/06-risk-center.js`、`frontend/app/07-account-hub.js`）**：持久化记录触发平台风控/验证码的原始业务页或小红书/海外小红书官方验证码页地址（严格校验平台域名白名单，YouTube 同步放行 `accounts.google.com`）；风控中心账号操作栏自动展示「去验证」按钮，一键拉起对应账号独立浏览器直达验证页，完成人机验证并关窗同步 Cookie 后再点「解除」清空验证记录并恢复调度。
- **全平台风控早停与主页 / 评论监控同账号熔断（`app/engine/target_scans.py`、`app/engine/target_scans_notes.py`、`app/engine/comment_watches.py`、`app/engine/monitor.py`、`app/engine/collection_discover.py`、`app/engine/work_sync.py`、`app/browser/xhs_fetcher.py`、`app/browser/rednote_fetcher.py`）**：主页监控重构为同账号执行通道（`_run_target_lane`）并与评论监控、关键词采集、作品同步统一接入风控/登录失效早停熔断（`_raise_if_fatal_work_error`）；即便关闭全局风控开关，单账号命中安全验证、硬风控、登录失效或手动关窗时仍自动熔断本轮同账号其余任务，避免反复撞风控加重限流或连续弹窗。

### 小红书主站扫码自动同步创作者登录态、统计拉取及关窗误报超时修复

- **小红书主站扫码自动同步创作者会话与登录态细化（`app/browser/login_xhs.py`、`app/services/login_flows.py`、`app/services/login_sessions.py`、`app/api/accounts.py`、`app/platforms/xhs/cookies.py`、`app/api/browser_runtimes.py`、`app/services/task_rules.py`、`frontend/matrix/account-matrix.jsx`）**：小红书主站扫码完成后自动经创作中心 SSO 同步 `creator.xiaohongshu.com` 登录态（`xhs_creator_sso_synced`），手动开浏览器进入创作中心页亦自动同步回写并清除创作者过期标记；补齐 `x-user-id-creator.xiaohongshu.com` Cookie 识别，调整重登 `scope=auto` 策略（仅补创作者登录时保留有效主站态），并优化缺创作者登录时的角色与补登提示。
- **小红书粉丝 / 获赞 / 发布笔记总数统计与关窗状态修复（`app/platforms/xhs/creator_api.py`、`app/browser/xhs_fetcher.py`、`app/services/account_profiles.py`、`app/browser/identity.py`、`app/browser/login_platforms.py`、`app/browser/login_rednote.py`、`frontend/app/04-auth-login.js`）**：新增 `XhsCreatorApi.personal_info` 与 `XhsCreatorApi.note_count` 接口并完善 `parse_creator_user` 字段映射，修复小红书账号粉丝数、关注数、获赞与收藏及已发布作品数拉取不全的问题；通过 `login_abort_reason` 区分手动关闭登录窗口（`cancelled`）与真实扫码超时（`expired`），前端扫码与批量补登队列不再误报超时，并细化经代理访问海外平台连接重置时的中文排查引导。

### 品牌图标、内置公告、客户端健康检查与静态预览兼容

- **全站 CreatorHub 品牌 favicon 与根路径图标路由（`app/api/pages.py`、`frontend/favicon.svg`、`frontend/favicon.ico`、`frontend/html/01-shell-header.html`、`frontend/build.mjs`、`guide/index.html`、`preview/build_preview.py`）**：补齐 Web 工作台、使用指南与 GitHub Pages 在线预览的 SVG / ICO 双格式 CreatorHub 品牌 favicon 及后端 `/favicon.ico`、`/favicon.svg` 根路径路由。
- **内置系统公告、客户端健康检查与静态在线预览兼容**：同步更新内置系统公告至 `v0.14.1`（`seq=7`）并重新构建前端与桌面端资源；补齐桌面增量更新健康检查对 HTTP 461 验证页解析、人机验证地址持久化与风控直达、同账号风控早停熔断、后台置底防抢焦、小红书创作者统计与 SSO 同步及品牌 favicon 路由的校验，并更新静态在线预览的风控验证地址字段、账号浏览器验证直达与版本号兼容；v0.2.0 及以上 Windows 客户端可在启动中心检查更新，请先完成正在运行的任务，安装后手动启动服务。

## [0.14.0]

### 全平台监控多账号并行采集、任务级通知渠道与多渠道消息模板

- **多账号并行采集与锁序重构（`app/engine/monitor.py`、`app/engine/target_scans.py`、`app/engine/target_scans_notes.py`、`app/engine/target_scans_social.py`、`app/engine/comment_watches.py`、`app/engine/danmaku_watches.py`）**：升级 `_operation_guard` 并发锁序为「单账号 Profile 锁 → 出口网络闸门 → 扫描并发槽位 → 全局活跃并发上限」，避免共用直连或同一代理的账号排队时占用独立代理账号的扫描名额，显著提升多账号并行监控采集吞吐；每次成功读取自动刷新账号活跃时间戳以减少重复保活。
- **全监控任务级通知渠道绑定与自定义通知内容模板（`app/monitor_notify.py`、`app/notifier/__init__.py`、`app/api/monitors.py`、`app/api/comments.py`、`app/api/danmaku.py`、`app/api/growth_watches.py`、`app/api/notifications.py`、`frontend/app/12b-monitor-notify.js`、`frontend/matrix/growth-monitor.jsx`）**：为主页作品监控、评论监控、弹幕监控与作品增长监控统一新增任务级通知开关（`notify_enabled`）、指定通知渠道绑定（`notify_channel_ids`，留空则按全局规则分发）以及可视化通知内容配置（自定义标题前缀、单次展示条数、正文截断长度与字段勾选，`/api/notifications/meta` 同步导出全套字段 Schema）；同步升级飞书交互卡片、钉钉 Markdown、Telegram HTML 与 Bark 渠道渲染，按平台原生格式排版并附带直达链接按钮。

### 评论监控去重游标、省流跳过、精准过滤、批量运维与评论人主页链接通知

- **作品级评论去重游标与省流跳过策略（`app/models.py` `CommentWatchWorkCursor`、`app/engine/comment_watches.py`、`app/engine/comment_watches_ext.py`）**：新增持久化作品级评论去重游标表，持续维护各监控作品已处理的最大发表时间戳、滑动窗口 `seen_ids` 与上次列表精确评论总数；删除或清空已采集评论时自动保留游标（`preserve_comment_cursors`），彻底避免历史评论反复重复入库和重复推送；对评论总数未发生变化的作品自动省流跳过并周期性全检兜底。
- **评论过滤规则、首扫基线模式与评论人主页链接通知（`app/api/comments.py`、`app/monitor_notify.py`、`app/browser/xhs_fetcher.py`、`app/browser/rednote_fetcher.py`）**：新增「首扫仅建立基线（`baseline_only`）」「仅保留最近 N 分钟评论（`max_comment_age_minutes`）」「仅主评论 / 仅二级回复（`comment_scope`）」「排除作品作者本人（`exclude_author_self`）」及包含/排除关键词过滤；评论通知与 Webhook 载荷支持按需附带评论人公开主页直达链接（`user_url` / `build_user_profile_url`），并支持按监控或平台清空评论记录。
- **主页监控与评论监控批量新建及批量运维（`POST /api/monitors/batch`、`POST /api/monitors/batch-update`、`POST /api/comment-watches/batch`、`POST /api/comment-watches/batch-update`、`frontend/app/13-monitors-contents.js`、`frontend/app/14-watches-lightbox.js`）**：支持一次粘贴多条主页/作品链接批量创建监控（自动去重并汇总跳过与失败明细），以及批量勾选一键启用、停用、统一换绑账号或解绑账号。

### 小红书 ↔ 海外小红书双向链接转化与全站原地自动转化

- **独立链接转化工作台与 API（`app/services/link_convert.py`、`app/api/share_downloads.py` `POST /api/links/convert`、`frontend/matrix/link-converter.jsx`）**：新增「链接转化」工具页，支持国内小红书（`xiaohongshu.com` / `xhslink.com`）与海外小红书（`rednote.com` / `rednote.link`）笔记及主页链接双向互转，自动补全海外版 `/zh/` 或 `/en/` 语言前缀防止 CDN 回跳并保留 `xsec_token` / `xsec_source`；支持整段分享文案批量提取、逐跳安全短链展开（防 SSRF 与代理泄露）、24 位裸 ID 生成笔记与主页双套链接、粘贴即转、本地历史记录及一键转入监控或分享下载。
- **全站原地自动转化与短链去重修复（`app/api/share_downloads.py`、`app/api/growth_watches.py`、`app/platforms/xhs/resolve.py`、`app/platforms/rednote/resolve.py`）**：在主页监控、评论监控、增长监控与分享下载输入小红书/海外小红书互通链接或短链时原地自动转化为目标平台规范链接，并修复 URL 编码差异导致的短链重复解析问题。

### 抖音 / 小红书自动发布稳态加固、拟人交互升级与 UI 交互修复

- **抖音自动发布防漏点与拟人交互加固（`app/platforms/douyin/publish.py`、`app/browser/human_interaction.py`）**：补齐图文/视频上传进度、取消上传与就绪稳态校验，防止上传中或转码间隙抢点发布；底栏提交按钮改用精确文案绑定并校验可点状态，修复动态挂载「继续添加」导致的索引漂移漏点问题；收敛正文 1000 字 / 图文标题 20 字上限，补齐 `beforePost` 拦截识别、`/publish-result` 跳转判定与无提交请求时的安全单次补点；加固 `HumanInteractionEngine`，新增多段惯性滚轮 `scroll_to_locator`、点击前坐标重测与 `elementFromPoint` 遮挡命中校验。
- **小红书 / 海外小红书文本校验、引导浮层与草稿确认修复（`app/browser/xhs_interaction.py`、`app/platforms/xhs/browser_writes.py`、`app/platforms/rednote/publish.py`）**：修复 TipTap/ProseMirror 正文框换行及 `#话题` 联想弹窗劫持回车引起的文本校验异常，改用按行显式换行、话题行预建空段与拟人点击切段；新增 UTF-16 与字素边界安全截断保护含 Emoji 标题与正文；自动关闭上传后功能引导浮层并加固控件遮挡命中校验；完善小红书与海外小红书暂存离开草稿确认链路与二次弹窗处理。
- **弹窗分段控件交互修复（`frontend/ui/motion.js`、`app/web/workbench.css`）**：修复弹窗进场缩放导致的分段控件选中滑块（`.wb-selection-marker`）偏移缩窄以及悬停选中项时文字色被覆盖的问题。

### 登录态体检持久化节律、可观测性诊断增强与架构聚焦

- **跨重启持久化体检节律与 B 站保活精简（`app/engine/health_probes.py`、`app/config.py`、`app/platforms/bilibili/client.py`、`app/services/session_keepalive.py`）**：默认全局账号登录态体检间隔调整为 2 小时（`7200s`）、视频号独立保活调整为 1 小时（`3600s`），采用跨重启持久化节律并自动跳过近期已有活跃读取的账号；B 站轻量保活仅请求 `/x/web-interface/nav` 精简请求量，Cookie 落库变更阈值提升至 1 小时以降低无谓写库与风控风险。
- **小红书评论日志、手动抓取优先响应与诊断包增强（`app/diagnostics.py`、`app/logging_setup.py`、`app/engine/comment_watches_ext.py`、`app/risk.py`、`app/services/login_flows.py`）**：补齐小红书/海外小红书 API 失败告警、406/461 切换混合读取引导与 `hybrid` 降级日志；手动触发评论/弹幕立即抓取与本账号评论同步支持 `interactive_read` 跳过后台轮询间隔（保留人工验证/冷却硬锁）；诊断包 `accounts_health` 补全 `AccountRiskState`、`recent-issues` 覆盖评论/弹幕/增长/推荐流监控异常、HTTP 4xx/5xx 日志附带脱敏错误详情；风控解锁同步重置残留操作节奏，账号重登后若仍处风控冷却或待验证状态主动提示前往解锁。
- **聚焦监控采集与矩阵运营主线（移除视频二创、爆款复刻与 AI 无限画布）**：正式移除视频二创工坊、爆款复刻与 AI 生图/生视频无限画布模块，保留独立的视频/图文文案提取与 AI 拆解能力，同步精简前端包体并更新中英文 README、使用指南、首页深浅色架构 Banner 与社交预览图，让 CreatorHub 专注做好 11 平台监控采集、推荐流选题、作品增长预警与矩阵发布运营。
- **内置系统公告、客户端健康检查与静态在线预览兼容**：同步更新内置系统公告至 `v0.14.0`（`seq=6`）并重新构建前端与桌面端资源；补齐桌面增量更新健康检查对全监控任务级通知配置与消息渲染（`app/monitor_notify.py`）、小红书/海外小红书双向链接转化服务（`app/services/link_convert.py`）、评论去重游标与批量接口、抖音/小红书发布与拟人交互加固、跨重启保活节律及诊断包增强的校验，并完善静态在线预览的链接转化工具、任务级通知字段 Schema、监控批量操作、评论过滤字段与新保活默认参数的演示兼容；v0.2.0 及以上 Windows 客户端可在启动中心检查更新，请先完成正在运行的任务，安装后手动启动服务。

## [0.13.0]

### 全站耗时任务后台异步化与活动任务中心联动

- **全站阻塞操作统一升级为后台异步执行（`app/api/comments.py`、`app/api/danmaku.py`、`app/api/feed_collections.py`、`app/api/growth_watches.py`、`app/api/account_works.py`、`app/api/accounts.py`、`app/api/collections.py`、`app/api/contents.py`、`app/api/messages.py`、`app/api/comment_rules.py`、`app/api/risk_control.py`、`app/api/platform_tools.py`、`frontend/app/01b-progress-center.js`）**：将评论/弹幕监控立即扫描、首页推荐流采集、作品增长监控扫描、单条媒体下载/重试、私信同步、本账号作品同步及评论/弹幕抓取、账号资料刷新、风控探测、自动评论规则/任务执行与 YouTube 真实观看/养号全面接入 `async_mode` 后台异步调度与顶栏「活动任务中心」（`progress_hub`）实时进度推送，切换页面不再阻塞前端响应，并内置同任务并发防重跑保护。

### 小红书 / 海外小红书评论采集升级与 AdsPower / 全平台交互登录加固

- **小红书 & 海外小红书 `hybrid` 评论采集与稳定签名指纹（`app/platforms/xhs/comments.py`、`app/platforms/xhs/creator_sign.py`、`app/platforms/rednote/`、`app/browser/xhs_fetcher.py`、`app/browser/rednote_fetcher.py`、`app/engine/comment_watches_ext.py`）**：小红书读取默认升级为 `hybrid`（常驻签名协议优先、失败或软降级空列表时自动回退浏览器），与海外小红书一致支持多页主评论与二级子评论递归拉取；新增按账号确定性派生的 `b1` 指纹（`deterministic_b1_fields`）、单调递增签名计数 `sc`（`next_account_sign_count`）与会话级 `loadts`（`account_session_loadts`），动态注入真实 Cookie / UA；同步优化置顶笔记时间筛选、无评论/缺 `xsec_token` 快速判定与浏览器右侧评论区容器滚动聚焦。
- **AdsPower 与全平台交互登录风控修复（`app/browser/login_platforms.py`、`app/browser/login_xhs.py`、`app/browser/login_rednote.py`、`app/engine/health_probes.py`）**：自动识别激活登录弹窗、快手未登录弹窗与第三方 OAuth 弹窗，避免轮询刷新刷掉登录窗口或残留旧失效 Cookie 误判提前关窗；登录后保留 AdsPower 常驻浏览器会话并保护原有标签页，未配代理的 AdsPower 账号强制走指纹浏览器通道，避免宿主机直连 IP 泄露。

### 全局与单任务下载目录升级、原生文件夹选择与全链路校验

- **跨平台原生文件夹选择与外部目录全链路校验（`app/services/download_paths.py`、`app/api/settings.py`、`app/api/monitors.py`、`app/api/feed_collections.py`、`app/api/share_downloads.py`、`frontend/app/09-proxies-settings.js`）**：新增全局下载目录预检（`/api/settings/download-dir/inspect`）、系统原生文件夹选择器（`/api/settings/download-dir/pick`）与一键打开目录（`/api/settings/download-dir/open`）；自动清洗粘贴路径中的不可见字符、引号、全角符号与 `file://` 路径，保存前实测磁盘剩余空间、UNC 共享路径提示及真实写入权限，并全面贯通主页监控、关键词采集、推荐流采集、通用链接下载与视频二创的外部目录配置。

### AI 助手独立工作台、多平台发布预检与素材复用、任务恢复与账号实时同步

- **AI 助手双态一体工作台、本地素材多模态与 10 类确认式工作流（`app/agent/media.py`、`app/agent/workflows.py`、`app/agent/tools.py`、`app/agent/api.py`、`app/agent/mcp_server.py`、`frontend/agent.jsx`、`frontend/agent-media-picker.jsx`）**：升级为左侧一级独立工作台（`#agent`）+ 全局右下角快捷浮窗双态一体，共享实例切换不丢流式输出与草稿；支持本地上传、拖拽、粘贴路径及从汇总预览库选取图片/视频附件，新增草稿模型连通直测（`/api/agent/test-draft`）、会话删除及 `mcp_visual_enabled` / `mcp_write_enabled` / `local_media_dirs` 精细权限控制；预览确认式工作流扩展至单号发布、矩阵群发、关键词采集、主页/评论/弹幕/增长监控、推荐流采集、分享下载与文案提取全 10 类动作并支持确认前预检微调。
- **发布预检中心、本地素材库复用、任务恢复与账号状态实时同步（`app/services/media_library.py`、`app/services/publish_rules.py`、`app/services/task_liveness.py`、`app/services/task_rules.py`、`app/api/publishing.py`、`app/api/matrix.py`、`app/api/task_queue.py`、`app/db.py`、`frontend/matrix/publish-*.jsx`）**：新增统一只读本地素材库（`/api/media-library`）与单号/矩阵发布预检接口（`/api/publish/preflight`、`/api/matrix/publish-preflight`），统一校验 11 平台可见范围、素材规格与排期时区，并自动提示同账号已发布或队列中重复素材风险；引入进程内在途协程所有权校验（`is_task_live`）与失败原因智能排查引导（`_failure_help`），完善关键词采集重试与监控任务恢复；基于数据库事务提交事件自动广播 `matrix.account_updated`，实现跨视图账号角色、登录态与分组实时同步。

### 视频二创一键语音识别、多音色选择与千问音频直出兼容

- **二创工坊一键语音识别、千问音频直出兼容与多音色切换（`app/api/remix.py`、`app/remix/pipeline.py`、`app/remix/director.py`、`app/remix/subtitle.py`、`app/transcript/asr.py`、`frontend/matrix/remix-studio.jsx`）**：修复无逐字稿时 AI 导演盲编口播字幕的问题，新增工坊内一键语音识别接口（`POST /api/remix/projects/{id}/transcribe`）直接回填真实台词与精确分镜时间轴；兼容阿里百炼千问（Qwen-Omni 等）多模态音频直出流式协议并新增 0.5 秒静音 WAV 音频连通实测（`test_multimodal_audio_connection`）；新增 `/api/remix/voices` 统一可用音色清单与 `POST /api/remix/projects/{id}/voice` 支持全工程或指定分镜一键切换自定义复刻音色与预设音色。

### 视频号剧集挂载修复、私信同步边界拦截与社区 / 客户端升级说明

- **视频号剧集挂载弹窗搜索与选剧修复（`app/platforms/channels/publish.py`）**：重构视频号剧集挂载弹窗内部 iframe 探测与搜索框定位（自动排除 AntD 下拉筛选、隐藏副本与翻页跳转框），同时兼容搜索式短剧表格与无搜索框分页列表并按逻辑行精准匹配完整剧名；挂载失败时自动降级暂存草稿并明确标注待人工核对提示。
- **私信同步修复、未开放平台拦截与社区二维码更新（`app/api/messages.py`、`app/browser/hub_dm.py`、`app/transport_matrix.py`、`assets/community/wechat-group.png`）**：修复私信同步 `UnboundLocalError`，在传输矩阵、API 与前端统一拦截快手、视频号、TikTok 等未开放网页私信同步的平台并给出清晰引导；同步更新 CreatorHub 交流群 9 二维码。
- **内置系统公告、客户端健康检查与静态在线预览兼容**：同步更新内置系统公告至 `v0.13.0`（`seq=5`）并重新构建前端与桌面端资源；补齐桌面增量更新健康检查对全链路下载目录校验与原生选择器、本地素材库与发布预检规则、任务在途所有权与规则校验、AI 助手多模态附件与 10 类工作流、小红书稳定指纹/签名计数、视频二创一键转写与多音色接口及千问音频直出探测的校验，并完善静态在线预览的下载目录预检、本地素材库、发布预检、二创音色清单、AI 助手新配置与传输矩阵演示兼容；v0.2.0 及以上 Windows 客户端可在启动中心检查更新，请先完成正在运行的任务，安装后手动启动服务。

## [0.12.0]

### 全 11 平台首页个性化推荐流采集与选题洞察

- **十一平台首页推荐流采集引擎（`app/engine/feed_fetch.py`、`app/engine/feed_watches.py`、`app/engine/feed_downloads.py`、`app/api/feed_collections.py`、`frontend/matrix/feed-collections.jsx`）**：新增覆盖抖音、小红书、海外小红书、快手、视频号、TikTok、哔哩哔哩、Instagram、X (Twitter)、Facebook 与 YouTube 全 11 平台的首页个性化推荐流采集，支持手动单次与定时低频任务、每日次数上限、遇验证/风控即停及发布主号物理隔离；微信视频号新增本机桌面微信代理原生通道（`FinderPcFlow` / `FinderGetRecommend` / `FinderStream`）与系统代理接管检测，支持刷视频号时零风控被动捕获入库。
- **多账号去重发现、采下分离与选题洞察（`app/engine/feed_insights.py`、`app/reporting.py`）**：同一作品被多个账号刷到时自动合并去重并独立记录各账号发现上下文（`FeedDiscovery`），默认仅采集元数据、按需单条或批量下载媒体，支持一键导出 Excel 报表与一键转入「作品增长监控」；内置选题洞察看板，自动聚合热词与 `#话题` 热度榜、多账号共现爆款信号、高收藏干货/高讨论度筛选、账号与分组画像对照、多号重叠率（Jaccard）及视频时长分布。

### 作品播放量 / 点赞量增长监控、多作品对比与账号健康收口

- **全 11 平台作品增长监控与多维防误报预警（`app/api/growth_watches.py`、`app/engine/growth_fetch.py`、`app/engine/growth_eval.py`、`app/engine/growth_watches.py`、`frontend/matrix/growth-monitor.jsx`）**：新增「增长监控」中心，支持「已登录本账号近期作品」「创作者主页近期作品」「指定单条作品链接」三种范围，按周期追踪播放量、点赞量、评论数、收藏数与分享数五维历史快照，按平台标注指标能力并支持深度详情补全（YouTube 详情赞评、B 站稿件点赞/收藏/转发、小红书创作平台观看数与审核状态）；支持累计达到、滑动时间窗新增（15 分钟–7 天）、每小时增速与单次新增四类预警规则（跨超长断档自动跳过防误报，支持单作品里程碑去重、冷却期与同轮合并推送），并同步新增 `work_growth` 通知事件与 `work.growth_alert` Webhook 事件。
- **多作品同屏趋势对比、自有账号健康收口与多格式报表导出（`app/reporting.py`）**：支持单作品历史曲线及最多 5 条作品同屏趋势对比；新增自有账号「作品健康（持续 0 播 / 违规下架 / 限流）与增长监控」统一收口视图与一键接入能力；支持导出全局增长汇总 Excel、单任务 4-Sheet 深度分析 Excel 及单作品 UTF-8 BOM 时序 CSV。

### 统一列表分页、侧栏角标即时同步与跨平台抓取 / 锁序修复

- **侧栏角标即时同步与全站统一分页（`app/api/workbench.py`、`frontend/ui/primitives.jsx`、`frontend/app/16-autocomment-queue-boot.js`）**：新增 `/api/nav-badges` 聚合接口与前端首屏/切换平台角标即时同步，解决未点进标签页时不显示任务数量及跨平台串数问题；统一为首页推荐流、增长监控、汇总预览库、视频二创工程/任务与资产库补齐分页组件（`RichPager`），并优化 4 列卡片与长标题展示布局。
- **跨平台指标抓取与并发锁序修复（`app/browser/*_fetcher.py`、`app/platforms/youtube/extract.py`、`app/engine/monitor.py`）**：修复 YouTube 繁体「萬」播放量数值缩水、`lockupViewModel` 作者名缺失、`/youtubei/v1/next` 赞评补齐与直播无评论区分辨；修复 TikTok/YouTube 导航返回值误判、Instagram Reels 拦截以及快手、B 站、视频号与 X (Twitter) 指标抓取异常；修复账号浏览器窗口开启期间推荐流采集等锁卡死与 `_operation_guard` 锁序阻塞问题，并将异常提示「打开平台页」改为打开对应账号独立浏览器环境。

### 全平台失效账号拦截加固与评论监控通知增强

- **全平台失效账号风控与采集监控拦截修复（`app/risk.py`、`app/api/monitors.py`、`app/api/comments.py`、`app/api/danmaku.py`、`app/api/comment_rules.py`、`app/engine/*`）**：修复关闭全局风控开关时失效账号绕过登录态校验继续执行任务的问题，在主页监控、评论监控、弹幕监控、自动评论、增长监控、关键词采集、发布及私信等全平台接口与后台调度中统一拦截失效/缺失账号；前端监控与观察列表补齐「账号失效 / 账号已删 / 未绑账号」状态标签与拦截计数提示。
- **评论监控通知全渠道附带作品 ID 与结构化 Webhook 载荷（`app/engine/download_jobs.py`、`app/engine/comment_watches.py`）**：飞书、钉钉、Bark、Telegram 评论监控通知正文默认附带作品 ID（多作品场景逐条标注 `[作品ID]`），并在 Webhook 载荷中补充 `aweme_id`、`work_ids`、`work_desc`、`target_name`、`new_count`、`platform` 与 `watch_id` 结构化字段。

### 文档展示、内置公告、客户端健康检查与升级说明

- **双语 README、指南配图与站点 SEO 升级（`README.md`、`README_EN.md`、`guide/index.html`、`preview/build_preview.py`、`assets/`）**：全面升级中英文 README 与深浅双色架构横幅，更新全套产品截图、新增 AdsPower 赞助商展示，并为 GitHub Pages 在线预览与使用指南补齐 Open Graph / Twitter Card / JSON-LD、`sitemap.xml`、`robots.txt`、`social-preview.png` 及搜索引擎所有权验证文件。
- **内置系统公告、客户端健康检查与静态在线预览兼容**：同步更新内置系统公告至 `v0.12.0`（`seq=4`）并重新构建前端与桌面端资源；补齐桌面增量更新健康检查对作品增长监控与预警引擎、全 11 平台推荐流采集与选题洞察、侧栏角标聚合接口、增长/推荐流报表导出及评论通知作品 ID 组装的校验，并完善静态在线预览的增长监控、多作品趋势对比、账号健康收口与推荐流演示兼容；v0.2.0 及以上 Windows 客户端可在启动中心检查更新，请先完成正在运行的任务，安装后手动启动服务。

## [0.11.0]

### 视频二创 AI 生图/生视频、API 无限画布与持久化资产库

- **多厂商 AI 生图 / 生视频统一引擎（`app/remix/mediagen.py`、`app/remix/config.py`、`app/api/remix.py`）**：原生接入即梦 AI 视觉官方（AK/SK V4 签名，免装 SDK）、即梦 / 火山方舟 Seedance（2.0 / 2.5 / 1.5）与 Seedream、MiniMax 海螺视频 H3（768P / 2K、音画同构与多模态参考）及 `image-01`、快手可灵 Kling（纯标准库 HS256 JWT AK/SK 鉴权，兼容单 Bearer 中转），以及 New-API / DMXAPI / AiHubMix / OpenAI Videos 等聚合中转网关；内置 SHA-256 防误扣费缓存、SSE 实时进度推送、自动抽取首帧缩略图与尾帧衔接锚点，并支持服务重启后单点刷新拉取远端已完成视频而免重复扣费。
- **节点式 API 无限画布工作流（`frontend/matrix/remix-canvas.jsx`、`frontend/matrix/remix-gen-modal.jsx`）**：新增即梦/TapNow 风格的节点式画布编排，支持全局画风总纲、主体/产品参考图、分镜视频生成节点（支持上一镜尾帧衔接下一镜首帧）与合片输出节点拖拽连线，完整实现画布与 `RemixSpec` 分镜工程双向同步、批量分镜生成、AI 提示词优化与全新配置面板交互体验。
- **持久化角色 / 产品 / 场景资产库与两段式出片（`frontend/matrix/remix-asset-vault-modal.jsx`、`RemixAsset`）**：新增跨工程复用的角色、产品与场景资产库（支持本地上传或 AI 直接生成标准定妆参考图，绑定外貌描述 DNA 与专属音色），可在无限画布中跨镜复用锁定主体一致性，并支持「先出首帧关键帧 → 再图生视频」两段式可控出片。

### AdsPower 指纹浏览器接入与独立页签 / SSE / Windows 断连稳定性加固

- **接入 AdsPower 指纹浏览器并移除比特浏览器（`app/browser/adspower.py`、`app/adspower_settings.py`、`app/api/browser_runtimes.py`）**：在「账号管理 → 浏览器内核」全面切换为 AdsPower Local API 集成，支持配置接口地址、可选 API Key 与空闲自动关闭，一键检测连通、搜索筛选环境列表、免扫码接管导入十一平台账号与多账号托管（自动识别并提示暂不支持 Firefox 内核环境），继续严格遵循不注入指纹 / 不覆写 Emulation / 不回滚 Cookie 三不原则；同步移除旧版比特浏览器模块与配置残留。
- **独立页签优化、SSE 连接池限流与 Windows 断连防崩（`app/api/progress.py`、`app/api/messages.py`、`app/services/lifecycle.py`）**：优化工作台独立页签交互；为全局实时进度 SSE 流与私信实时 SSE 流新增单客户端并发上限（最多保留 2 条，超额旧流自动 `superseded` 退出），彻底避免浏览器同源 6 连接上限被多标签占满导致常规 API 卡死；在 Windows 下为 `asyncio` Proactor 传输安装安全断连关闭补丁与异常守卫，消除客户端断开引发的 `WinError 10054 / 10053` 刷屏报错与句柄泄漏。

### 全站 Apple HIG + Liquid Glass 视觉与流体弹簧动效体系

- **液态玻璃分层与流体弹簧动效统一推广（`DESIGN.md`、`app/web/appearance.css`、`app/web/workbench.css`、`frontend/ui/motion.js`、`frontend/desktop/style.css`）**：建立项目 `DESIGN.md` 设计规范，将去重框低对比细线、顶部镜面高光、Inset Grouped 分组与 `--spring-sheet` / `--spring-pop` 流体弹簧动效全面覆盖至主工作台、基础控件、抽屉弹窗、AI 助手浮窗及桌面启动中心外壳，同时完整保留十一平台品牌主题色体系，并兼容 `prefers-reduced-motion` 与降低透明度模式。
- **多视口适配与交互细节打磨**：补齐顶部加载浮条灵动岛定位、全平台 AI 助手选项摘要、概览 7 日趋势图例及 Radix 标签页 / 分段控件 FLIP 滑动指示器；修复多档视口与深浅色模式下的设置标签裁切、风控表格溢出、API 画布 HUD 碰撞与参考操作行拥挤、触控端滞留气泡及悬浮按钮叠放问题，并合并指挥概览页头与快捷栏重复的发布主按钮。

### 视频号发布合集、多类型链接挂载与失败保护

- **视频号合集与扩展链接挂载（`app/platforms/channels/options.py`、`app/platforms/channels/publish.py`、`app/api/platform_tools.py`）**：新增 `/api/accounts/{account_id}/channels/publish-meta` 轻量接口自动获取账号已有合集列表与链接挂载权限；发布面板与矩阵群发新增支持视频号合集选择、视频号剧集 / 小程序短剧 / 小程序 / 付费合集（剧集与课程）/ 公众号文章 / 红包封面链接挂载以及内容标注声明，内置挂载校验与失败保护机制避免漏挂误发；同步移除发布面板旧版实验性文案并补充视频号能力说明。

### 通知渠道与 Webhook 事件中心重构（新增飞书机器人与推送记录）

- **新增飞书机器人通知与全渠道推送记录（`app/notifier/__init__.py`、`app/notification_config.py`、`app/api/notifications.py`）**：正式支持飞书自定义机器人推送（支持交互卡片 `interactive` / 文本 / 富文本、加签密钥、关键词、按告警级别自动切换卡片颜色、@所有人及常见错误码中文诊断）；全通知渠道（飞书 / 钉钉 / Bark / Telegram）统一支持事件订阅筛选、未保存草稿直测、持久化推送历史记录与 24 小时统计、失败记录一键重发与列表分页。
- **Webhook 事件中心升级（`app/event_center.py`、`frontend/app/11-share-notifications.js`）**：新增 Webhook 事件元数据与签名头文档接口、24 小时投递统计、脱敏自定义请求头与超时配置、草稿与单订阅连通测试、列表分页及历史事件按范围一键清理。

### 全平台采集评论 UI 布局与统一分页、单条视频监控标题修复

- **采集与本账号作品评论展示重构与统一分页（`app/api/collections.py`、`app/api/account_works.py`、`app/services/collections.py`、`frontend/app/12-collections.js`）**：全面优化关键词采集与本账号作品评论弹窗的视觉层次与信息布局，补齐统一后端分页、关键词搜索、主评/子回复筛选、最新/最早/高赞排序及来源作者与原链接展示。
- **抖音单条视频评论监控标题/头像解析修复与社区二维码更新（`app/engine/comment_watches.py`、`app/browser/fetcher.py`、`app/api/comments.py`）**：修复抖音单条视频评论监控无法解析视频标题与作者头像的问题，补齐多平台占位标题自动识别与回写；同步更新 CreatorHub 交流群 8 二维码。

### 客户端健康检查、内置公告与升级说明

- 同步更新内置系统公告至 `v0.11.0`（`seq=3`）并重新构建前端与桌面端资源；补齐桌面增量更新健康检查对多厂商 AI 生图生视频与无限画布、持久化资产库、视频号发布合集/链接挂载、飞书机器人与 Webhook 事件中心、评论监控占位标题回写、SSE 连接池限流、Windows Proactor 断连守卫及统一评论分页的校验，并完善静态在线预览的相应接口与界面演示兼容；v0.2.0 及以上 Windows 客户端可在启动中心检查更新，请先完成正在运行的任务，安装后手动启动服务。

## [0.10.0]

### 比特浏览器外部指纹托管与小红书全链路防风控加固

- **比特浏览器（BitBrowser）Local API 接入与全平台免扫码导入（`app/browser/bitbrowser.py`、`app/bitbrowser_settings.py`、`app/api/browser_runtimes.py`）**：支持在「账号管理 → 浏览器内核」中持久化配置比特浏览器 Local API 地址、可选 API Key 与空闲自动关闭开关，支持一键检测连通、拉取窗口列表、直接接管已登录对应平台的窗口免扫码导入为 CreatorHub 账号，并支持十一平台账号绑定托管；严格遵循「不注入指纹 / 不覆写 Emulation / 不回滚 Cookie」三不原则并保护用户手动打开的窗口，`/browser/open` 支持 180 秒超时与超时边缘补拉重试；重构可视化比特浏览器窗口选择器（支持搜索/筛选卡片列表、清理重复 UUID 与国内外出口提醒），完善账号列表与矩阵托管展示，并区分登录 `opening` / `waiting` 状态避免抢跑提示。
- **小红书全链路防风控与浏览器底层能力增强**：Windows 后台浏览器窗口移除最小化运行改为置底不抢焦（`app/windowing.py` `send_window_to_back`），保留真实视口并规避 `visibilityState=hidden` 异常特征；扩展防 Cookie 回滚保护，新增小红书发布主号强制走浏览器读取/体检开关（`xhs_publish_role_force_browser`）与 4 小时独立降频保活间隔（`xhs_keepalive_interval_seconds`），补全风控码识别与全账号出口熔断，加固拟人化写入交互与直连协议签名细节；同时新增设备指纹 WebRTC 禁用档位（`disable`，Preferences + 页面脚本双重屏蔽）与全平台后台强制有头浏览器开关（`browser_force_headed`）。

### 系统公告与使用注意事项中心

- **内置 + 远程同步的系统公告与注意事项中心（`app/announcements.py`、`app/announcements.json`、`app/api/announcements.py`、`frontend/announcements.jsx`）**：移除旧版首次打开新手向导，替换为结构化的「必读注意事项」与「版本更新」双栏公告中心，内置采集小号隔离、大号先存草稿、代理环境隔离与风控验证等高频安全指引及页面快捷跳转入口；支持跨重启与端口切换的已读状态持久化、顶栏「公告」未读红点角标以及远程公告拉取与离线内置无缝兜底。

### 任务队列卡死恢复、下载中断回收与一键清理

- **卡死任务识别、强制停止与下载中断回收（`app/api/task_queue.py`、`app/engine/download_jobs.py`、`app/engine/collection_comments.py`）**：统一任务队列实时核对进程内在途协程，自动标记无后台任务或对应监控/采集已删除的「已卡死」记录，全面放开卡死与失败任务的停止和勾选删除；取消关键词采集、停止下载或删除监控目标/作品记录时主动中断在途下载协程并清理顶栏活动中心进度项，彻底解决卡死下载无法停止、无法删除与进度残留问题。
- **任务队列「一键清理」中心（`/api/task-queue/clear-stats`、`/api/task-queue/clear`、`/api/task-queue/batch-delete`）**：新增任务队列按范围统计与一键清理弹窗，支持「仅清理卡死任务」「停止并清理下载中任务」「清理失败 / 已取消任务」「清理全部可清理任务」四档清理（下载类任务可选仅移出队列或同时删除记录）；清理时严格保护执行中写操作与结果待核对任务，已中断的发布/评论/账号动作自动转为待人工核对而非直接删除。

### YouTube 监控补查升级与全平台实时入库、下载进度优化

- **解除 YouTube 监控 20 条点赞/评论补查上限（`app/engine/target_scans_social.py`）**：将 YouTube 频道监控详情补查改为每 6 条一小批受控并发补查并立刻入库，彻底突破此前 20 条补查上限；同时自动顺带回补同目标此前因旧版上限落库为 0 赞 / 0 评的存量作品（每轮最多 60 条）。
- **全平台监控实时入库与原生下载进度透传（`app/engine/target_scans.py`、`app/engine/target_scans_notes.py`、`app/engine/downloader.py`、`app/api/share_downloads.py`）**：抓取到创作者/频道资料后立即回填来源信息并分批实时写库通知前端刷新，不再等待整轮扫描结束才可见；全面打通各平台原生分享链接下载与监控下载的实时字节数、百分比、速率与剩余时间（ETA）回调透传。

### 多平台自定义视频封面上传、慢代理容错与平台稳定性修复

- **六平台自定义视频封面上传适配（`app/media_tools.py`）**：新增 `prepared_cover_file` / `cover_to_data_uri` 统一规范封面图片格式与体积，全面适配小红书、海外小红书、快手、视频号、B 站与抖音 2026 发布页自定义封面弹窗、引导遮罩与裁剪确认流程。
- **快手重登秒失效与视频号本地代理套娃修复**：修正 `relogin_start` 默认分流与单一会话平台 `storage_state` 同步，新增 `fetch_ks_creator_profile` 与快手创作者态保活兜底；视频号本地代理增加同源 CreatorHub Local CA 自链检测（`_sanitize_previous_for_self_chain`）避免多实例套娃转发报错，并吞掉客户端主动断连导致的 `asyncio` 未捕获异常刷屏。
- **慢代理交互登录、手动开窗与 YouTube 采集超时容错（`app/browser/login_common.py`、`app/browser/youtube_fetcher.py`、`app/services/login_flows.py`）**：重构高延迟代理下全平台登录页与手动开窗导航等待（`_goto_login_page`）以及 YouTube 页面采集导航容错（`_goto_youtube`），并修正比特浏览器窗口代理连接失败、407 鉴权与超时场景的中文报错提示，避免误导排查 CreatorHub 代理池。

### 客户端健康检查与升级说明

- 同步更新内置公告数据至 `v0.10.0`（`seq=2`）并重新构建前端资源；补齐桌面增量更新健康检查对比特浏览器外部运行时、系统公告中心、任务队列清理与下载中断回收、YouTube 监控分批补查、自定义封面规范、快手创作者态抓取、视频号代理自链检测及慢代理登录容错的校验，并完善静态在线预览的比特浏览器面板、任务队列一键清理与新引擎参数兼容；v0.2.0 及以上 Windows 客户端可在启动中心检查更新，请先完成正在运行的任务，安装后手动启动服务。

## [0.9.1]

### 全平台大视频上传等待与转码诊断重构

- **共享进度感知双阈值上传等待底座（`app/platforms/_upload_wait.py`）**：结合「停滞超时（无进展自动中止防霸锁）」与「活跃上传总上限（进度或分片推进时自动续期）」双机制，实时监听媒体分片上传流量维持活性，全面升级 TikTok、YouTube、视频号、抖音、快手、B 站、小红书、海外小红书、X、Facebook 与 Instagram 十一平台发布器的媒体上传与转码等待逻辑。
- **TikTok 大视频上传与发布按钮三态诊断修复**：解除原有硬编码短超时限制，实时读取上传百分比、传输体积与转码/版权检测状态并推送前端阶段进度；拆分发布按钮三态识别（可用 / 禁用 / 缺失）并补齐多语言与加载禁用态，精准区分上传停滞、达到总上限、转码/检测禁用与按钮缺失，彻底消除误报「转码后仍未出现可用发布按钮」；等待期间定期清理晚弹出引导窗并识别登录失效与安全验证。
- **可热更新上传总上限配置**：新增运行设置项 `publish_upload_timeout_seconds`（默认 900 秒、稳妥兼容 1800 秒、范围 120–3600 秒），贯通配置模型、运行设置、调度透传与设置页专家参数。

### 视频二创电影级视觉画质重构、无 `libass` 兜底与声音复刻修复

- **极简无框画质与电影级配色动效体系重构（`app/remix/`）**：升级「极简无框高质感」「纯净全屏高光字幕」等默认配方与「原片白金」「朱砂燃点」「燕麦奶霜」「雾蓝深空」主题体系（默认去厚重方框与冗余底栏），新增 1080P 高清 / 720P 均衡画质档位、顶部标题「全程 / 仅前 3 秒」显示模式、多字体优选及渐变暗角/柔和阴影排版，同步优化工坊舞台画布、爆款复刻弹窗与参数面板排版。
- **无 `libass` 环境自动 2x 透明字幕轨兜底**：新增 FFmpeg 滤镜能力预探测（`detect_ffmpeg_filters`）与 Pillow 2x 透明字幕图层渲染器（`render_subtitle_overlay_concat`），在精简版 FFmpeg 缺失 `libass` 或运行时触发 `fontconfig` 异常时自动无感切换透明字幕图层烧录，避免成片报错或丢失字幕。
- **声音复刻上传、密钥复用与云端同步删除修复**：修复硅基流动音色复刻上传路径 404 问题（统一 `/v1` 根路径归一化并补齐清晰状态码报错）；修复选择复用「文案提取」密钥但尚未保存时上传复刻误报缺 API Key 的问题（支持随请求透传当前配置草稿校验并自动回写）；删除自定义复刻音色时同步调用云端删除接口并安全回退默认音色。

### 文案提取高保真原稿、作品原图封面与汇总预览库删除

- **纯原文直出模板、防浓缩约束与视觉模型校验**：新增「纯原文逐字稿（不改写）」（`raw_verbatim`）0 改写直出模板与关闭 AI 改写开关，收紧防浓缩/防脑补提示词；工作台新增提取路由与字数诊断「调试详情」面板及未开 ASR 降级提示；免语音模式下自动识别当前模型是否具备视觉识图能力（避免纯文本模型误报绿色就绪），并在提示区与极速配置弹窗提供一键切换语音 API 引导。
- **原图封面优先与全局封面下载开关**：优先提取抖音 `origin_cover` / `cover_original_scale` 与 TikTok `originCover` 原图封面，新增系统设置全局「下载封面图」开关与工作台单条按需下载封面按钮，修复通用链接下载取消勾选封面仍强写 `.cover.jpg` 的问题。
- **多视频整目录批量提取与汇总预览库统一删除**：修复抖音数字 ID 提取路径异常、多视频上传被合并或混入封面图误判为图集及路径通配符匹配问题，支持本地整目录多视频自动拆分队列（上传上限提升至 4 GB / 200 文件）并在汇总预览库显性展示提取失败状态；新增 `/api/matrix/media-hub/delete` 单条与批量删除接口（含本地媒体、封面与旁路文案清理及采集计数刷新），补齐画廊卡片、表格行、批量栏与工作台删除确认交互。

### 抖音官方 CLI 收敛适配与多平台稳定性加固

- **抖音官方 `douyin-open-cli` 适配 `v1.0.12` 收敛重构**：顺应官方 CLI 下线部分接口的调整，移除已下线的视频投稿/封面上传、评论发表/回复、评论抓取/监控、关键词 V3 搜索与账号资料体检适配代码，收敛为**本账号作品列表同步**与**视频文案直取**两大核心能力；修复能力摘要对 `required_scopes` / `missing_scopes` 的校验以消除权限假阳性；自动将历史配置中残留的 `cli` 发布/评论模式平滑迁回原生通道，并同步精简设置页 UI、连通探测（3 项）与传输矩阵。
- **适配 Fingerprint Chromium `150.0.7871.186` 防崩保护**：新增 `fingerprint_runtime_compat` 兼容策略，识别 `150.0.7871.186` 时自动合并 `--disable-spoofing=canvas`，规避上游 Canvas/WebGL 像素读回导致的渲染进程崩溃与主线程卡死（其余硬件、WebGL 元数据、Audio、Font、ClientRects、时区与 WebRTC 隔离保持启用）；增强便携包目录名四段版本识别与覆盖升级后实时版本刷新，升级 `probe_fingerprint_runtime` 2D Canvas/WebGL 读回稳定性检测，并在内核管理、扫码前环境选择与设备指纹面板展示防崩保护提示。
- **Windows 浏览器启动闪退兜底与长报错弹窗修复**：Windows 下沙箱模式启动触发 `TargetClosedError`（非 Profile 锁冲突）时自动无沙箱重试并缓存主机状态，系统 Chrome 仍失败时自动回退内置 Patchright Chromium；新增 `format_browser_launch_error` 剥离冗长启动参数并输出可读中文错误诊断；同步修复 Web 与桌面端长报错 Toast 弹窗溢出与扫码状态区截断，精简右侧模型渠道抽屉首屏高度。
- **全平台账号保活失效误判、地区受限空转与退避重构**：补齐 `app/risk.py`「登录态失效」「`http_401`」及网络异常分类；TikTok 直连与浏览器探活统一补齐 `logged_out` 前缀并识别 `/about` 地区受限跳转直接截断，杜绝反复拉起后台有头浏览器；补齐 Instagram、X (Twitter)、海外小红书与抖音在登录页、缺失核心 Cookie、HTTP 401/403/429/5xx 及 `hybrid` 风控截断上的探活缺口；保活调度新增跨重启连续失败指数退避、失败原因备注落库与长冷却出队，修复掉线告警 `was_active` 被提前改写的问题。
- **关键词采集验证入口与断点续跑 Cookie 同步**：补齐采集列表页与详情页的「打开验证页」与「解除风控继续 / 续跑」操作按钮（自动定位触发验证的平台搜索词页），点击续跑时自动保存并关闭对应验证浏览器窗口以同步最新 Cookie，并保留已完成关键词进度断点续跑。

### 文档、客户端健康检查与升级说明

- 在项目 `README.md`、桌面端文档与离线/在线使用指南中补充 **CreatorHub AI Doctor** 在线 AI 故障诊断入口，调整作者个人微信展示并补充添加好友备注与限制说明。
- 补齐桌面增量更新健康检查对大视频上传等待底座、Fingerprint Chromium 150 防崩兼容策略、浏览器启动报错格式化、无 `libass` 字幕兜底、汇总预览库删除、账号保活退避及风险错误分类的校验，并同步完善静态在线预览的纯原文逐字稿、电影级二创配方、封面下载开关与汇总预览库删除演示兼容；v0.2.0 及以上 Windows 客户端可在启动中心检查更新，请先完成正在运行的任务，安装后手动启动服务。

## [0.9.0]

### 抖音官方开放 CLI（`douyin-open-cli`）全场景增强通道

- **免申请应用一键安装与每账号独立凭据隔离（`app/platforms/douyin/open_cli.py`、`app/api/douyin_cli.py`）**：正式接入抖音官方 `douyin-open-cli`（已校准适配 `v1.0.0` 线上协议）。支持从官方发行源一键下载安装并完成 SHA-256 校验，按账号独立隔离本地凭据目录（`data/douyin_open_cli/acc_<id>`）且删号自动清理；所有写操作内置 `write_uncertain:` 幂等防重发护栏，并支持临近/过期 Access Token 自动静默刷新状态。
- **八大核心业务场景免开浏览器直连**：
  - **视频投稿与自定义封面**：支持纯视频及自定义封面免开浏览器直发（兼容公开 / 仅自己可见 / 好友可见），图文作品与存草稿箱自动回退创作中心浏览器；
  - **评论发表与二/三级回复**：支持对本账号及他人公开视频发表一级评论、二级回复，并自动识别父子层级补齐 `ReplyId + ReplyToReplyId` 兼容三级回复；混合模式下明确拒绝可安全回退，结果不确定绝不重发；
  - **关键词爆款搜索采集（官方 V3）**：优先走官方 `search video` / `search image-text` / `search all` 零验证码分页搜索，支持按点赞/最新与发布时间窗口筛选、封面自动优选非 `.heic` 格式，下载无水印原片时按需补全媒体直链；
  - **全网评论抓取与评论监控**：覆盖本账号作品评论同步、关键词采集爆款评论与全网评论监控任务，自动展开内联 `reply_comment` 与完整子回复分页；
  - **本账号作品列表同步、日常体检与粉丝快照**：稳定拉取已发布作品与互动数据，日常体检与每日趋势快照（`AccountStatSnapshot`）免开浏览器直连官方 `user profile`；
  - **抖音视频文案提取快速通道**：文案提取流水线优先调用官方 `video text` 直取高质量口播文案（自动剥离内网截图链接，免抽音/免 ASR 费用），未收录作品无缝回退本地转写。
- **「系统设置 → 抖音官方 CLI」三步向导与多账号交互优化**：全新三步上手进度条、智能「一键开启推荐配置」引导条、点击即自动保存并联动路由的 7 张场景开关卡片、卡片页内 4 项实时连通明细及居中扫码弹窗；多账号场景下已授权号自动置前，超过 3 个号自动启用状态筛选与即时搜索，超过 4 个号启用紧凑限高独立滚动，已授权多号支持一键「全部检测连通」；账号矩阵同步新增 `CLI` 徽章与右键扫码授权入口。

### 多平台防风控、发帖稳定性与下载体验优化

- **X (Twitter) 防风控与发推会话稳定性加固**：重构 X 账号浏览器会话与发推交互逻辑，引入发布主号强制隔离浏览器读取/体检保护与独立降频保活间隔（默认 4 小时），降低机械心跳与指纹割裂引发的异常封禁风险。
- **TikTok 自定义封面与 Facebook 多语言发帖修复**：修复 TikTok 视频发布时自定义封面上传弹窗定位偏移与元素遮挡问题，并重构 Facebook 多语言界面发帖流程、选择器匹配与后台任务窗口残留清理。
- **通用链接下载清空体验与静态预览修复**：为「通用链接下载」输入框新增一键「清空」按钮与多条候选链接选中提示，防止新旧文案误拼；修复静态在线预览初始化报错，补齐汇总预览库平台/来源筛选及抖音官方 CLI 演示接口兼容，并更新交流群 8 二维码。

### 客户端健康检查与升级说明

- 补齐桌面增量更新健康检查对抖音官方 CLI 客户端（`app/platforms/douyin/open_cli.py`）、持久化配置与 API 路由（`app/douyin_cli_settings.py`、`app/api/douyin_cli.py`）的校验；v0.2.0 及以上 Windows 客户端可在启动中心检查更新，请先完成正在运行的任务，安装后手动启动服务。

## [0.8.0]

### 全平台视频二创、爆款复刻与通用创作工具箱

- **声明式视频二创与多目标编译引擎（`app/remix/`）**：新增覆盖十一平台安全区规范的视频二创工坊（`RemixSpec` 声明式蓝图 + `FFmpegVideoCompiler` 高清视频编译器 + `JianyingDraftCompiler` 剪映草稿包编译器 + `CarouselCompiler` 图文轮播编译器 + `MatrixVariantCompiler` 矩阵防重变体编译器）。支持 `9:16` / `3:4` / `4:5` / `1:1` / `16:9` 画幅重构、高斯模糊沉浸底卡、超采样高清标题框、ASS 动态高亮/双语字幕烧录、BGM 侧链闪避与 `-14 LUFS` 响度标准化、GPU 硬件加速编码自动探测（`NVENC` / `QSV` / `AMF` 优先并无感回退 `libx264`）、5 秒极速样片预演、原片/成片双屏及滑动卷帘 AB 对比，以及一键将成片、封面与文案带入矩阵多号错峰群发。
- **自由画布直接交互、工坊首页工程管理与 `.srt` 双向读写**：预览画布支持直接拖拽调整顶部标题框、动态字幕、角标与底部引导条的二维坐标（带中轴磁吸参考线）、双击原地编辑文字、滚轮无级缩放字号、键盘方向键精细微调与 `Delete` 快捷隐藏/移除、切换纯净无框模式，以及自由框选擦除原片硬字幕或叠加多处柔化去水印遮罩；分镜台本支持桌面文件单拖/多选批量铺轨、汇总库选材替换、单镜独立调色/倍速/景别/转场、全屏镜像滚屏提词器、自然语言对话式局部修片（`RemixPatch` 预览确认后落盘），并内置标准 `.srt` / `.vtt` 字幕导入与导出；工坊首页完善最近工程搜索筛选、快速切换、自动保存返回首页与工程删除（支持可选清理本地成片文件）闭环。
- **爆款结构复刻与四合一创作工具箱（`app/remix/replicate.py`、`app/remix/toolkit.py`）**：支持拆解高赞参考作品的钩子与分镜秒数骨架（或自建空白分镜），结合自定义镜数、时长、创作指令与自有实拍/图集素材池（支持拖拽上传与请求中断取消）合成 100% 脱离原片画面的原创工程；新增通用「创作工具箱」，涵盖**长片拆高光**（0–100 分章节识别、人物主体横向居中校准与一键批量拆分为多个独立短视频工程）、**看片写解说**（针对无台词实拍或空镜自动抽帧合成时间码九宫格拼图，识别画面细节生成同步解说词）、**智能配素材**（按每镜台词语义从本地素材中心自动去重匹配 B-Roll 铺轨）与**多钩子裂变**（固定主体内容，一键派生多组黄金前 3 秒开头与标题框工程）。
- **「系统设置 → 视频二创」独立配置中心、同源密钥复用与声纹复刻**：新增与「文案提取」并列的「系统设置 → 视频二创」独立页签并与工坊快捷弹窗双向实时同步；支持一键同源复用「文案提取」已保存的硅基流动或 OpenAI 兼容语音密钥（免重复粘贴、改一处同步生效），支持上传 `3~15` 秒单人干声样本注册云端或本地专属复刻音色，并为跨语种出海译制新增二阶段自然语速时长预算精炼以消除倍速失真。

### 汇总预览库画廊重构与文档完善

- **汇总预览库全宽画廊与双栏拆解工作台弹窗**：将汇总预览库重构为全宽画廊视图并配备宽幅双栏文案提取与 AI 拆解工作台弹窗，消除左右栏重复操作按钮与折行裁切，统一全工作台下拉选择器与相邻操作按钮的像素级高度对齐；同步补全全平台文案提取、视频二创与爆款复刻公开使用指南（`guide/`）及 AI 助手 / MCP 工具说明。

### TikTok、视频号同步与代理/浏览器稳定性加固

- **修复 TikTok 自动同步失败、SOCKS5 代理中继异常及粉丝/播放数据缺失**：强化 SOCKS5 代理中继握手超时、双向认证协商与连接半关闭清理，消除未捕获的 `ConnectionResetError` 异常；修复无头浏览器 `HeadlessChrome` UA 暴露与常驻上下文未释放问题；完善 TikTok 离线协议签名（会话复用、Cookie / `msToken` 同步、403 / 429 风控分级与动态页面签名），补齐作品播放/收藏/分享统计、DOM 播放量回退与 API 数据优先合并，并通过 `/@<uid>` 页面详情补齐粉丝数且防 0 值覆盖，同步作品时联动回写粉丝数与每日快照。
- **修复视频号本人作品同步拦截为空及页面关闭异常**：透传并默认关闭视频号作品与评论抓取的 `block_media` 全量路由拦截以避免干扰 `wujie` 微前端加载；放宽列表页首屏等待预算并增加侧边栏菜单触发兜底，仅在视频与图文双路由均明确返回 0 时判定空作品；补齐 `TargetClosedError` 上下文自愈、无头受阻自动切换后台最小化有头重试、Cookie 桥接容错加固与同步失败告警日志诊断字段。
- **有头浏览器后台最小化与窗口关闭自愈恢复**：在强制有头内核或后台重试场景下，浏览器连接建立后立即通过 CDP 最小化窗口，避免初始化期间抢占前台焦点；当用户手动关闭已缓存的有头窗口后，下一次操作自动淘汰失效上下文并重拉起同账号 Profile 会话，同时加固多平台创作者主页抓取对未完整加载列表的保护判断。

### 活动任务中心与任务队列状态同步修复

- **修复关注/粉丝同步风控暂缓后活动中心状态永久残留**：为全局实时进度总线（`app/progress_hub.py`）新增 `skipped` 终态、`update_if_exists` 精准更新与按账号清理能力，修复关注/粉丝同步因风控暂缓后在顶栏活动中心永久残留为待处理状态的问题；同步补齐任务队列批量停止、发布结果人工核对与删除账号时的进度中心状态联动。

### 客户端健康检查与升级说明

- 补齐桌面增量更新健康检查对全平台视频二创引擎与多目标编译器（`app/remix/`）、视频号/TikTok 浏览器采集器及进度总线状态同步接口的校验，并同步完善静态在线预览的二创工坊与字幕导出兼容；v0.2.0 及以上 Windows 客户端可在启动中心检查更新，请先完成正在运行的任务，安装后手动启动服务。

## [0.7.0]

### 全平台视频图文文案提取与 AI 拆解

- **三层解耦提取流水线（`app/transcript/`）**：新增覆盖十一平台及本地上传素材的视频/音频/图集文案提取引擎。第 1 层支持优先直读原生字幕 0 成本短路（含平台软字幕与 FFmpeg 内嵌字幕轨）；第 2 层通过内置 FFmpeg 无黑框静音切片与 OpenAI 兼容 `/audio/transcriptions` 接口完成语音转写（支持硅基流动 SenseVoice、Groq Whisper、OpenAI、共享渠道语音自动复用、多模态音频直出及本地免 Key Faster-Whisper 服务，针对无原生时间戳模型自动按音节与标点停顿拆句对轨，并兼容 Windows 注册表系统代理与 Fake-IP 环境），对图集、无声视频或免语音 Key 模式采用容器级 `-ss` 毫秒级关键帧采样与视觉 OCR 兜底；同时支持基于媒体 SHA-256 的跨记录复用去重与服务重启中断安全恢复。
- **AI 精校拆解、极简配置向导与跨页面一键联动**：直接复用共享模型渠道并自动过滤画图/向量/TTS 等非对话模型供下拉点选，内置「口播精校纯文案」「爆款结构拆解」「分镜逐字脚本表」「跨平台二创改写」4 套策略预设并支持自定义预设管理，可融合作品标题与高赞评论 Top 15 上下文输出结构化拆解；全面接入「汇总预览库」（右侧一体化分栏工作台、免跳转极速配置弹窗、单条/批量提取、本地上传音视频/图集提取、换模板 0 语音成本重解析、手工精修编辑与一键带入矩阵群发）、「系统设置 → 文案提取」（四选一场景卡片向导与 `/api/transcripts/test-setup` 双链路一键检测），以及作品记录、采集结果与链接下载历史的单条/批量提文案入口。
- **多格式导出、本地 Sidecar 归档与 AI 助手 / MCP 联动**：支持单条文案导出为 `TXT` / `Markdown` / `SRT` / `JSON`，支持按筛选或勾选批量导出结构化 `.xlsx` 总表，并支持自动在本地媒体旁或指定目录同步落盘 `.transcript.md` 与 `.srt` Sidecar 文件；AI 助手工具集与本地 MCP Server 同步新增 `list_media_transcripts` 与 `get_media_transcript` 只读工具，可直接查询和引用历史逐字稿与爆款拆解结论。

### 主页作品监控全平台翻页升级与抖音 / TikTok 协议直连

- **全平台创作者主页翻页修复与限额放宽**：重构十一平台浏览器创作者主页滚动翻页器，改用多段拟人阻尼滚轮脉冲、主内容容器定位与 `has_more` 真实触底判定，彻底修复此前主页作品监控翻页提前截断的问题；放宽抓取深度（0–100）与每轮抓取上限（0–1000），解除扫描层与协议客户端硬截断，补齐小红书 / 海外小红书 API 游标翻页、YouTube Shorts 续页与本账号作品同步页数上限。
- **抖音与 TikTok 主页作品监控协议直连**：主页作品监控正式接入抖音 `DouyinClient`（`hybrid` / `api` / `browser`）与 TikTok `TikTokNativeClient`（`native` / `auto` / `browser`）协议直连通道，支持直连中途截断时自动回退浏览器补齐合并及风控熔断保护；同步修复全平台 `monitor_since` 裸 UTC 时间戳时区偏移、抖音/快手入库去重及 Facebook 混合模式冷启动回退问题。

### 媒体按关键词过滤补下载与任务记录批量清理

- **媒体下载关键词过滤与多词筛选批量补下载**：主页作品监控与关键词采集新增下载关键词过滤规则（仅下载文案/标签命中的作品，其余作品仍完整入库保留元数据）；作品记录与采集结果页新增多词筛选与单条/批量异步补下载（`/api/contents/batch-download`、`/api/collections/{job_id}/contents/{content_id}/download`、`/api/collections/{job_id}/contents/batch-download`），下载任务实时接入顶栏活动中心。
- **审核任务与发布记录批量删除及按状态一键清理**：自动评论任务审核队列与内容发布记录列表新增勾选批量删除及按状态一键清理弹窗（`/api/comment-tasks/stats`、`/api/comment-tasks/clear`、`/api/publish/batch-delete`、`/api/publish/clear`），自动跳过执行中与结果待确认任务；已执行/已发送记录采用软归档机制清理出列表，完整保留历史防重发去重记录与账号风控配额计数。

### 桌面客户端更新网络重构、浏览器与界面稳定性修复

- **修复客户端检查更新在代理 / PAC / 新根证书环境下失败问题**：新增桌面更新独立网络层（`desktop/update_network.py`），自动识别 Windows 系统代理、PAC 自动配置脚本与 SOCKS5 代理并在异常时智能回退，内置随包 `certifi` 根证书库解决旧系统证书校验失败问题；在启动中心「偏好设置 → 版本与更新」新增「自动（跟随系统）/ 直连 / 自定义代理」切换，并在脱敏诊断摘要中附带 `update-check.log` 检查日志。
- **修复新建带代理账号扫码后 Profile 占锁冲突**：修复全平台新建带代理账号扫码登录成功后临时匿名身份未及时重绑至持久化账号 ID、导致后续出口测速、资料补齐或独立浏览器窗口占用冲突的问题。
- **小窗排版、作品卡片布局与文档优化**：修复小窗模式下任务队列及多处表格列宽挤压与布局溢出问题，修复作品卡片底部已下载状态标签换行与操作栏拥挤问题，并精简 `README.md` 冗余能力介绍。

### 客户端健康检查与升级说明

- 补齐桌面增量更新健康检查对全平台文案提取与 AI 拆解引擎、MCP 文案只读工具、抖音 / TikTok 主页协议客户端及更新网络依赖的校验，并同步完善静态在线预览的文案提取、批量补下载与任务记录清理演示接口；v0.2.0 及以上 Windows 客户端可在启动中心检查更新，请先完成正在运行的任务，安装后手动启动服务。

## [0.6.2]

### 稳定性修复与导出体验优化

- **修复 Excel 导出遇非法控制字符导致 500 失败**：在报表生成器（`app/reporting.py`）中统一清洗抓取内容、工作表标题、表头、元数据与超链接中的 XML 1.0 非法控制字符与异常代理字符，同时保留公式前导字符防注入转义，避免关键词采集及各业务模块导出 `.xlsx` 时因特殊字符触发 `IllegalCharacterError` 报错。
- **优化 Excel 报表导出并发与交互反馈**：将关键词采集报告与监控、内容、评论、弹幕及链接下载记录等 Excel 导出接口改为线程池执行，避免导出大报表时阻塞事件循环；采集任务列表「导出」按钮改用统一异步下载流程，补充按钮「导出中」忙碌态、结果提示以及更清晰的服务端异常错误文案。

### 社区与升级说明

- 更新项目 README 中的 CreatorHub 交流群二维码，补齐桌面增量更新健康检查对报表清洗模块的校验及静态在线预览采集报告导出兼容；v0.2.0 及以上 Windows 客户端可在启动中心检查更新，请先完成正在运行的任务，安装后手动启动服务。

## [0.6.1]

### 全平台自定义封面与双模式暂存草稿

- **全平台自定义封面上传与预览**：为单平台发布、跨平台矩阵群发及发布任务编辑弹窗统一补充自定义封面图片（JPG / PNG / WebP）上传、缩略图预览与 `/api/publish/{id}/cover` 封面读取接口，覆盖抖音、小红书、海外小红书、快手、视频号、TikTok、哔哩哔哩、Instagram、Twitter、Facebook 与 YouTube 全平台发布器，并与 B 站封面、YouTube 缩略图配置保持双向同步。
- **本地草稿 + 平台草稿箱双模式暂存**：支持先保存为 **CreatorHub 本地草稿**（不自动入队，支持仅填文案或封面暂存并在编辑后通过 `/api/publish/{id}/enqueue` 一键入队发布），同时支持将作品**推送至平台创作者后台草稿箱**（`publish_action=draft`，自动通过账号隔离浏览器完成平台侧存草稿交互，不误走无草稿接口的纯 API 通道）。

### 全局实时进度推送、异步并发流水线与自适应单行顶栏

- **统一 SSE 实时进度总线与顶栏「活动任务中心」**：新增全局内存进度中心（`app/progress_hub.py`）与 `/api/progress/{stream,tasks,clear-finished}` 推送接口，在右上角提供「活动任务中心」浮层，跨页面实时呈现关键词采集、链接下载、内容发布、监控扫描/下载、关注/粉丝同步、作品同步与矩阵批处理的百分比、速率、字节数、ETA、冷却倒计时及一键取消与定位跳转；任务队列侧栏角标改用轻量 SQL 聚合接口 `/api/task-queue/summary`。
- **异步并发执行流水线与自适应顶栏**：新增链接下载后台异步作业（`/api/share-download/jobs`）、账号矩阵异步批处理作业（`/api/matrix/batch-jobs`：批量测速、批量刷新资料与登录态、批量删除）、监控与作品同步异步提交及可配置的关键词采集并发数（`collection_concurrency`，默认 2，同账号与同出口仍严格串行）；将 yt-dlp/FFmpeg 合流等媒体重任务与阻塞磁盘 I/O 隔离至有界专用线程池，并升级自适应单行顶栏以适配不同屏幕宽度。

### 主页作品监控统一、表单联动与单平台视图收口

- **语义统一与关键词采集精简**：全平台统一将「作品监控」更名为「主页作品监控」，移除关键词定时监控与冗余对象类型下拉；「关键词采集」收口为纯关键词搜索来源，移除创作者主页、本账号作品与收藏采集分支（历史采集任务完整保留只读查看、导出与删除），同步更新 README、使用指南与静态预览。
- **智能目标探测、表单防呆与视图边界收口**：新增 `/api/targets/detect` 目标链接探测接口，在评论/弹幕监控中粘贴链接可自动联动切换单条作品或创作者主页并拦截误贴单条作品或 B 站图文动态链接；修复自定义下拉框隐藏项泄漏、对齐账号必选与发布主号防误选校验，并收口单平台工作台视图边界（移除冗余加账号入口及跨平台切换控件）。

### 多账号风控隔离加固与平台稳定性修复

- **风控基线默认启用与访问节拍加固**：默认启用非侵入式基础风控防护（异常冷却恢复、读写防抖节拍、同出口串行保护与随机错峰，写操作硬限额保持按需勾选）与账号确定性指纹派生，将默认 UA 主版本对齐至 `Chrome/146`，新增通用随机抖动节拍器（`app/pacing.py`）补齐全平台翻页/巡检随机抖动及分享链路串行锁。
- **全平台有头浏览器同步登录态防闪烁修复**：新增无闪烁 `storage_state` 采集模块（`app/browser/storage_state.py`），改用纯 CDP `context.cookies()` 并原地读取已打开第一方页面的 `localStorage` 与既有快照增量合并，彻底解决全平台有头浏览器窗口同步登录态时反复弹出并关闭空白标签页闪烁、抢焦点的问题。
- **抖音、Instagram、小红书、快手与 Windows MIME 兼容修复**：
  - **抖音**：将 `verification_required` / `checkpoint_required` / `challenge_required` 纳入人工验证拦截以消除冷却循环，在任务卡片补充验证页与解除风控续跑入口，支持关键词采集断点续采、浏览器验证期间 Cookie 自动同步与深翻渐进降速。
  - **Instagram**：新增 `classify_ig_page_url` 统一识别账号停用/申诉/挑战页面，修正 `hybrid` 链路直连 API 命中鉴权/风控后不再回退弹出浏览器窗口，并在后台探活与保活队列中直接跳过待人工验证账号。
  - **小红书**：将 `xhs_comment_review_before_publish` 默认改为关闭（仅作为全局强制审核保险锁），修复自动评论规则未勾选审核仍全部进入待审状态的问题，并优化全局审核锁定提示。
  - **快手**：补齐主站有效会话 Cookie 域匹配与 `webday7_st` 等字段判定，修复主站登录态过期被误判为 `no_profile_data` 及临期检测漏判问题。
  - **Windows 静态资源 MIME 兼容**：在后端（`app/main.py`）与桌面启动壳层（`desktop/web_shell.py`）显式锁定标准 Web/媒体 MIME 类型，修复 Windows 注册表异常映射导致 CSS/JS 在 `nosniff` 下被浏览器拦截的问题。

### 客户端与升级说明

- 补齐桌面增量更新健康检查对全局实时进度总线与接口、随机抖动节拍器、无闪烁登录态快照模块及桌面壳层标准 MIME 映射的校验，同步完善静态在线预览的进度中心、队列汇总、异步作业演示接口与最新默认配置；v0.2.0 及以上 Windows 客户端可在启动中心检查更新，请先完成正在运行的任务，安装后手动启动服务。

## [0.6.0]

### YouTube 平台完整接入（第十一大平台）

- **账号登录与多频道管理**：支持 YouTube / Google 独立隔离浏览器登录及 Cookie（`SAPISID` / `__Secure-3PAPISID` + `SID` / `__Secure-3PSID` / `HSID`）字符串、Netscape/JSON Cookie 与 Playwright `storage_state` 粘贴导入；支持 `/channel_switcher` 多频道（个人频道与品牌频道）列表同步与发布/互动前自动切换；严格识别 Google 登录与验证跳转，绝不自动绕过验证码。
- **混合协议直采、监控与无损下载**：新增 `app/platforms/youtube/` 核心协议包（首屏 SSR `ytInitialData` / `ytInitialPlayerResponse` + 新版频道 `lockupViewModel` 解析 + Innertube Web `/youtubei/v1/{search,browse,next,account/account_menu}` + `SAPISIDHASH` 认证 + `SOCS=CAI` 同意态）与 `app/browser/youtube_fetcher.py` 隔离浏览器回退，支持 `hybrid`（默认协议优先）/ `api` / `browser` 三模式切换；完整覆盖关键词筛选搜索（上传时间/时长/排序）、频道视频与 Shorts 采集（自动补齐详情页点赞数与总评论数、Unicode 中文 Handle 解码）、作品与评论监控、已订阅频道同步（单账号面板按平台能力自动隐藏不公开的粉丝列表与无站内功能的私信入口）、`/api/yt-media-thumb` 本地持久化封面缓存，以及基于 `yt-dlp` + `yt-dlp-ejs` + 内置 Node/FFmpeg 的 1080p/4K 无损合流 MP4 下载与多客户端自动回退。
- **YouTube Studio 发布与「互动与养号」工作台面板**：支持通过账号隔离浏览器在 YouTube Studio 上传常规视频与 Shorts（自动切换品牌频道、填写标题/简介/Tags/播放列表/自定义缩略图/儿童向受众/公开·不公开列出·私享·即时首映，以及发布成功后自动追加首评）；新增 YouTube 专属侧栏入口「互动与养号」（含「互动操作 / 真实观看 / 关键词养号 / 发现与多频道」四分区标签页）及配套后端接口 `/api/youtube/{channels,search,interact,watch,warmup}`，支持视频点赞/点踩、订阅/取关、评论/回复、单条或批量评论点赞、修改频道名称、按时长或观看百分比真实播放（自动跳过广告并联动赞/订/评）、关键词搜索浏览养号、筛选搜索一键联动互动以及多频道同步切换；同步升级十一平台前端工作台、矩阵群发、AI 文案与助手、桌面端壳层、在线演示预览与使用指南。

### 任务列表批量管理与界面显示优化

- **四类监控与采集任务批量勾选删除**：为作品监控、关键词采集、评论监控与弹幕监控任务列表新增多选复选框、全选与上下文批量操作栏，并新增 `/api/monitors/batch-delete`、`/api/collections/batch-delete`、`/api/comment-watches/batch-delete` 与 `/api/danmaku-watches/batch-delete` 后端批量接口；批量删除默认保留已抓取记录与本地下载文件，删除采集任务时自动跳过正在执行中的任务并提示原因。
- **任务与审核列表文案溢出修复**：修复自动评论任务队列与审核列表中原文卡片及拟发文案过长时溢出遮挡相邻列的问题，补齐自动换行与列宽边界约束。

### 调度防卡死、发布协作与代理日志脱敏

- **修复账号手动浏览器占锁导致的发布与调度主循环卡死**：重构手动浏览器租约存活探测与失效自动回收机制（非小红书平台手动打开窗口时自动关闭多余初始 `about:blank` 空白页，关闭业务标签即可释放账号锁）；将发布任务改为独立后台队列消费者并按「先非阻塞校验账号锁、再占全局发布通道」顺序执行，同时在作品监控、评论监控、弹幕监控、自动评论、写操作、健康巡检、小红书私信与关键词采集调度中全面跳过手动占锁账号，彻底杜绝单号手动窗口未关拖死全平台发布与调度循环；点击「立即发布」遇窗口占用时支持弹窗一键保存登录态、关闭窗口并立即发布，关闭窗口后自动唤醒被暂缓的待发任务；排查诊断同步新增调度心跳、发布锁与手动打开浏览器账号状态。
- **代理参数日志脱敏**：在全局日志敏感查询参数脱敏规则中补齐 `proxy` / `proxy_url` 字段掩码，防止代理连接地址在排障日志中泄露。

### 授权协议、客户端与升级说明

- **新增源码公开许可协议**：新增根目录 `LICENSE`（Source-Available 源码公开许可协议，个人非商业用途免费授权，商业用途免授权费须书面确认）并在 `README.md` 补充授权说明，同时随桌面端发行包附带。
- **桌面健康检查、在线预览与升级说明**：补齐桌面增量更新健康检查对 `yt-dlp-ejs` 求解脚本资源、YouTube 浏览器采集/动作模块、手动浏览器租约管理与许可文件的校验，同步完善静态在线预览的批量删除接口兼容；v0.2.0 及以上 Windows 客户端可在启动中心检查更新，请先完成正在运行的任务，安装后手动启动服务。

## [0.5.0]

### Facebook 平台完整接入（第十大平台）

- **账号登录与安全防护**：支持 Facebook 独立隔离浏览器登录及 Cookie（`c_user` + `xs`）粘贴导入，自动适配 `www.facebook.com` / `web.facebook.com` 区域跳转与 `.facebook.com` Cookie Jar 保持，支持 `i_user` Cookie 公共主页（Profile+）无损切换与自动恢复；完整识别 `/checkpoint`、`/two_step_verification`、`/disabled`、功能限制弹窗与 Messenger 6 位 PIN 引导，绝不自动绕过验证码。
- **协议直采引擎、监控与分享下载**：新增 `app/platforms/facebook/` 核心协议包（首屏 SSR 内联 Relay + 流式 `@defer` Reel 多块合并 + 零硬编码 `doc_id` 动态实时学习注册表 `gql_registry.py`）与 `app/browser/facebook_fetcher.py` 隔离浏览器回退及被动学习器，支持 `hybrid`（默认协议优先）/ `api`（纯协议直连）/ `browser` 三模式切换；完整覆盖关键词搜索、个人/公共主页（含 `/reels/`、`/videos/`、`/photos/`、`/posts/` 子标签页识别）、群组与本账号动态采集、作品监控、单帖/Reels 评论协议翻页与评论监控、Comet UFI 点赞/评论/分享精准计数、`/api/fb-media-thumb` 本地持久化封面缓存及 `facebook.com` / `fb.watch` / `fb.me` 链接下载。
- **多目标发布、互动工具与 Messenger 私信**：支持纯文本、最多 20 图或单视频发布至个人动态、公共主页（Profile+）、Facebook 群组及 Story 快拍，支持可见范围设置与发布后自动首评；新增 `/api/facebook/pages`、`/api/facebook/groups`、`/api/facebook/search`（含公开群组筛选）与 `/api/facebook/interact`（7 种表情赞、分享至动态/群组、关注/主页赞/加好友、带问答加群/退群）；完整打通好友/关注同步、Messenger 收件箱与历史消息同步、私信发送及自动评论/回复规则，并同步升级十平台前端工作台、跨平台矩阵群发、桌面端、README 浅色 / 深色十平台动态架构预览图、使用指南与在线预览。

### 全平台账号会话保活与自动续期

- **第一方域隔离 Cookie 合并与乐观并发安全落库**：新增全平台会话保活核心模块（`app/services/session_keepalive.py`），严格按平台第一方域校验并合并续期 Cookie 与 `localStorage` 关键环境数据（如 B 站 `ac_time_value`、小红书 `b1`、抖音 `xmst`），仅在确认登录态有效且核心鉴权凭据完整后落库，并通过乐观并发校验（CAS）防止后台保活覆盖用户刚刚完成的手动重新登录。
- **全平台自动续期与主动保活接口**：支持 B 站官方 Cookie 自动续期、视频号会话定期保活，以及小红书、海外小红书、Instagram、Twitter、抖音、快手、TikTok、Facebook 的后台探活同步与临期识别；新增单号即时保活接口（`POST /api/accounts/{id}/keepalive`）、批量队列错峰保活接口（`POST /api/accounts/keepalive-all`）及保活失效通知支持。

### AI 文案配置重构与自动评论规则升级

- **统一 AI 文案配置中心与共享模型渠道复用**：重构「系统设置 → AI 文案」配置底座（`app/ai_copywriting.py`），支持直接复用 AI 助手已配置的共享模型渠道（OpenAI Chat Completions / OpenAI Responses / Anthropic Messages）或独立配置多协议接口，支持将历史独立接口一键迁移沉淀为共享渠道；内置「自然口语互动」「亲切客服答疑」「小红书种草共鸣」「B站轻松玩梗」「海外社媒自然互动」5 套人设预设与自定义预设管理，并支持未保存草稿的实景样本连通性测试与耗时反馈。
- **自动评论规则筛选、真试跑预览与审核流程升级**：自动评论与回复规则支持「仅模板 / AI 优先失败回退模板 / 仅 AI（失败留草稿）/ 仅 AI（失败跳过）」四种文案模式及规则级渠道/模型/人设覆盖；新增包含与排除关键词多模式匹配（任意词 / 全部词 / 正则表达式）、评论层级（主评/回复）、原文最小字数与最大时效过滤；新增不落库不发送的**真试跑预览（Dry-Run）**、一键复制规则至同平台其他账号、发布主号禁止外部主动评论保护、当前平台生效限额与小红书先审后发策略实时提示，以及任务审核队列的单条 AI 重写、编辑与批量取消能力。

### 风控中心与采集运行设置全面重构

- **风控规则零阻断默认基线与分项开关**：重构风控中心为默认全部关闭的零阻断策略，提供「关闭风控 / 轻度防护 / 稳妥防护 / 严格保守」一键场景方案与 7 项独立分项模块开关（异常冷却恢复、写操作频控、读写防抖休息、夜间休眠、同出口防连坐、随机错峰、写入环境门禁），并在引擎调度、采集监控、自动评论、私信与浏览器执行层全链路统一联动放行。
- **采集与运行设置场景化渐进布局**：重构「系统设置 → 采集与运行」界面为「省心推荐 / 轻量省内存 / 稳妥兼容」场景方案、省资源/标准均衡/高性能并发档位与渐进折叠面板；新增任务并发、浏览器常驻会话、空闲超时回收及全平台会话保活参数可视化配置（明确标注需重启生效的并发项），并支持配置 JSON 一键导出备份与导入恢复。

### 账号矩阵运维交互升级

- 账号矩阵卡片视图与运维总表新增自定义右键上下文操作菜单与卡片快捷删除入口，批量操作栏补齐多选批量删除能力，并修复编辑、删除及批量变更后工作台账号列表、单账号管理与私信面板未即时同步刷新的问题。

### 平台稳定性修复、在线预览与客户端

- **抖音关键词搜索分页修复**：修复抖音关键词搜索接口 `cursor` / `offset` / `next_offset` 游标读取与初始值异常导致的第 2 页后提前终止问题；改为按本地筛选门槛过滤前的原始去重作品数统计连续无新增页，遇分页空响应时温和退避重试并保留已采结果，同时优化浏览器模式搜索容器定位与多段拟人阻尼滚轮加载及中途验证码等待判定。
- **小红书网页版评论提交修复**：更新小红书详情页 `.engage-bar` 触发区与 `p#content-textarea` 评论编辑器定位，发评前自动校验登录态/风控/评论区关闭状态并展开折叠层；修复回复指定评论时的节点定位与右侧滚动，改为解析 `POST /comment/post` 响应体并排除输入框自计数干扰，消除 `uncertain` 状态误报。
- **桌面健康检查、静态预览与升级说明**：补齐桌面增量更新健康检查对会话保活、统一 AI 文案配置、风控策略管理及运行设置前端产物的校验，修复静态在线演示风控面板作用域异常并同步补全最新配置、保活与自动评论预览演示接口；v0.2.0 及以上 Windows 客户端可在启动中心检查更新，请先完成正在运行的任务，安装后手动启动服务。

## [0.4.0]

### 全平台指挥概览与汇总预览库

- 新增顶部单行「全平台 + 九大平台」矩阵切换栏（显示各平台账号数量徽章，支持在指挥概览一键折叠空平台），并按「全平台全局视角」与「单平台业务视角」自动收敛左侧功能导航，消除跨平台与单平台入口混杂。
- 重构 **指挥概览**：支持全平台汇总与单平台独立指标联动切换，集中展示账号在线率、总粉丝与净增变化、启用监控与今日入库作品/评论、异常待办一键快筛（登录失效、代理异常、风控冷却、未读私信、失败/待审任务、异常作品）、九平台健康态势矩阵卡、最新高赞捕获画廊、发布排期及近 7 日趋势图。
- 新增 **汇总预览库**：将作品监控、批量采集、自有账号作品与分享链接下载四类记录整合为统一视觉画廊与表格双视图，支持按来源、媒体类型、点赞门槛、本地就绪状态与关键词多维过滤；右侧配备固定分栏快览器，支持本地视频直播、图集翻页浏览、高赞评论同屏查阅、`J` / `K` 快捷键连续审阅、一键定位本地文件及一键带入矩阵群发。

### 跨平台账号矩阵与批量运维

- 升级 **账号矩阵**：新增跨平台矩阵分组模型（支持自定义组名、色标、用途描述与期望代理地区）以及账号备注别名、职能角色（创作主号 / 采集小号 / 混合）、多标签与常用置顶能力，数据库启动时自动无损迁移旧账号数据。
- 新增「矩阵分组卡片 / 密集运维总表 / 浏览器运行墙」三视图切换与健康状态快筛胶囊；勾选多账号后自动浮现批量操作栏，支持批量划入分组、切换角色、增改标签、从代理池均衡分配代理、一键切换本机直连、切换浏览器内核、批量顺序探活，以及针对失效账号的**连续扫码补登向导**与活跃浏览器窗口一键全关。

### 矩阵数据对比、聚合私信与多号错峰群发

- 升级 **矩阵数据与私信**：整合「全矩阵账号对比排行」「全矩阵已发作品与 0 播/异常预警墙」「全平台聚合私信收件箱」三大全局视图，并在单平台视角下保留「单账号精细管理」（作品、关注、粉丝、单号私信与趋势），同时移除「账号矩阵」下重复的聚合私信子页签。
- 新增 **跨平台多账号矩阵群发**（全平台「矩阵群发」及单平台「内容发布 → 矩阵多号群发」）：支持一次上传视频或图集素材与主文案，按矩阵分组或创作主号一键勾选多平台目标账号（采集小号误选自动预警），支持自动错峰间隔排期（如每隔 N 分钟顺延发布）及各平台标题字数实时校验与单独覆盖。

### 多账号独立隔离、弹性代理提醒与真机拟人防风控

- **全平台账号级环境强隔离**：统一九大平台各账号独立的持久化浏览器 Profile、Chromium 底层 `Accept-Language` 语言首选项、确定性硬件指纹种子（Canvas / WebGL / Audio / Navigator）、TLS 握手指纹（`curl_cffi` `impersonate` 与账号 UA 主版本对齐）及会话存储；按账号隔离小红书 `b1` 浏览器环境指纹缓存与 HTTP 连接池，消除同进程跨号串污染隐患。
- **弹性代理防关联提醒与远程 DNS 防污染**：支持全平台本机直连及代理池同区均衡分配（优先空闲匹配节点，同区池余量不足时按最少占用复用，同时严格阻断将已验证的境外节点自动错配给国内平台或将大陆节点错配给海外平台），取消强制一号一代理与禁止直连硬拦截，在登录选择、全局大盘、账号矩阵与风控中心对同平台共用出口 IP 及本机直连场景提供显著的防关联风险提醒，并将 `ERR_SOCKS_CONNECTION_FAILED` 等底层网络报错自动转化为中文诊断提示。全平台 `curl_cffi` 与 `yt-dlp` 通道统一将 `socks5://` 升级为远程 DNS 解析（`socks5h://`），并禁止将九大平台登录态 Cookie 透传给 `yt-dlp`，防止 DNS 抢答污染与 TLS 指纹突变。
- **WebRTC 防泄露与真机真人交互引擎**：浏览器注入层默认强制阻断 `WebRTC non_proxied_udp` 旁路泄露；新增通用拟人交互引擎（`HumanInteractionEngine`），覆盖九大平台登录、抓取、搜索、评论、关注、私信与发布全流程（三次贝塞尔曲线 + Fitts 定律鼠标轨迹、真实物理按键节奏与偶发停顿、带惯性与回看微滚的分段滚轮、页面驻留阅读节律）；升级活跃时段夜间休眠默认同步覆盖后台定时监控与探活，并为每个账号生成每日独立随机苏醒/入睡偏移。

### 全平台封面与头像本地持久化及极速预览

- **下载作品旁路封面落盘与零网络直出**：视频下载器在保存全平台视频时并发落盘旁路封面（`.cover.jpg`，自动从图集张数与跨平台转发附件中排除）；采集结果、作品监控、分享链接下载历史及汇总预览库对已下载作品直接从本地磁盘文件读取封面、多图图集与视频流（毫秒级响应、零外网与代理请求）。
- **全平台统一缩略图磁盘缓存（`data/thumbs/`）**：新增本地持久化缩略图缓存中心（兼容 Clash / Mihomo 等桌面 TUN Fake-IP `198.18.0.0/15` 环境与内网 SSRF 防护，并支持将小红书与海外小红书已过期时间戳签名链接自动还原至无签名永久 CDN 镜像），在采集、监控扫描与本账号作品同步入库瞬间后台异步预热封面与头像落盘，并支持历史记录读穿透永久缓存与长效 `immutable` 缓存头，彻底解决重复动态拉取慢与平台签名图片链接过期失效问题。
- **列表轮询与切换零闪烁优化**：批量采集结果页与作品记录列表引入结果签名比对与 DOM 差量更新，已完成或无变化的任务在后台轮询及反复切换查看时不再重拉接口、不弹骨架屏、不销毁重建已解码图片节点。

### 界面排版与交互体验优化

- **一体化扫码登录向导与结构化代理选择器（`uiProxyPicker`）**：将九大平台扫码登录前的「浏览器内核选择 + 硬件指纹策略 + 代理分配」合并为单步配置面板（国内平台在池内仅有境外节点时自动防呆切至本机直连，避免海外代理屏蔽大陆域名报错）；代理选择器升级为「自动分配 / 代理池节点 / 手动输入 / 本机直连」四模式切换，双行结构化展示节点备注、协议、归属地、出口 IP、地区匹配与同平台占用胶囊，支持列表内单点实时测速、原地输入地址测速及勾选同步存入代理池。
- **代理池管理面板全面重构**：分离宽幅快速录入区与右上角全局运维操作，支持未填备注时按探测归属地自动命名；新增七维健康与地区快筛胶囊、多选批量操作栏（批量 3 并发实时测速、按地区补齐备注、批量启停与删除）、具体关联账号（平台 + 昵称）胶囊直显、同网关轮换通道脱敏账号特征标识、境外节点清爽信息色标，以及支持修改完整代理地址/账密并自动同步关联账号的节点编辑弹窗与带自动测速的批量导入向导。
- 新增基于 Radix UI 的自定义毛玻璃下拉选择器组件，全面替换工作台矩阵模块与 AI 助手浮窗中的原生系统下拉框，统一深浅色圆角、阴影、选中高亮与键盘可访问性。
- 统一搜索框、数字输入、行内复选框胶囊与按钮控件的高度基线和留白节奏，同步更新静态在线预览演示接口、截图构建配置与公开使用指南。

### 精简脱敏日志体系与一键排障诊断

- **统一分级滚动日志底座与自动脱敏**：新增全局日志管线（`logs/app.log` 常规精简日志 5 MB×4 自动轮转 + `logs/error.log` 独立告警与错误堆栈日志 2 MB×3 自动轮转）及纯 ASGI 请求追踪中间件（自动关联 `req_id`、彻底静默前端高频 `GET` 轮询噪声、自动记录写操作轨迹与慢接口告警、60 秒重复突发告警自动折叠）；全链路强制 UTF-8 输出，并在写入前自动剥离代理账密、Cookie、`storage_state`、API Key 与平台签名令牌，同时全面收敛各平台抓取、私信与发布模块散落的调试打印。
- **「系统设置 → 日志与诊断」可视化面板与一键导出反馈**：新增问题提报英雄卡片、四宫格运行指标与记录模式分段切换器（`精简 INFO` / `调试 DEBUG` / `仅告警 WARN` 即时切换，重启自动恢复精简模式）及一体化日志检视控制台；支持填写异常现象后**一键导出脱敏诊断压缩包（`.zip`）**或**复制 Markdown 排查摘要**（自动汇总环境依赖、匿名化账号与队列状态、近期失败任务/风控信号及深度掩码本机用户名与公网出口 IP 末段的日志尾部），并同步升级桌面端启动中心日志轮转与崩溃诊断摘要导出。

### 平台稳定性修复、客户端与文档

- 修复视频号本账号作品同步仅抓取首屏 5 条作品的分页遗漏问题：复用首屏已鉴权的 `post/post_list` 接口按页拉取全量作品，兼容穿透 `wujie` Shadow DOM 点击分页器「下一页」兜底，独立跟踪视频与图文总数并忽略 `"0"` 占位 ID，放开本账号作品列表默认返回上限至 1000 条并自动回填账号作品数，同步对齐视频号采集、评论监控与账号监控浏览器回退模式的分页预算换算。
- 修复使用 `SOCKS5` 代理启动浏览器时因默认命令行参数触发 Chromium 顶部「不受支持的命令行标记」警告横幅的问题，并对齐海外小红书（Rednote）原生 Chrome CDP 通道与域名防跳转隔离保护。
- 同步更新九平台工作台、桌面端启动中心诊断与健康检查、静态在线演示预览、公开使用指南及交流群入口；v0.2.0 及以上 Windows 客户端可在启动中心检查更新，请先完成正在运行的任务，安装后手动启动服务。

## [0.3.2]

### X (Twitter) 平台支持

- 新增 **X（Twitter，`x.com` / `twitter.com`）** 独立平台支持，支持独立浏览器窗口登录（含两步验证 / TOTP）与 **Token / Cookie 导入**（兼容直接粘贴 40 位 `auth_token` 令牌、多字段导出文本、JSON Cookie 数组或浏览器完整 Cookie，自动通过账号代理向服务端补齐 `ct0` / `twid` 会话并同步资料），登录前自动跳过已验证的中国大陆（`CN`）代理节点。
- 新增混合双栈读取与采集引擎（动态发现 `main.*.js` 最新 GraphQL `queryId` / `featureSwitches` + Syndication + REST v1.1，支持 `hybrid` / `api` / `browser` 模式切换）：支持关键词搜索（含受限网关搜索自动切换多路同源时间线）、创作者主页与本账号推文批量采集，支持对话线程主回复与嵌套回复抓取、纯文本推文免下载自动标记、`t.co` 短链展开、`?name=orig` 无损原图（最多 4 图）及最高码率 MP4 视频下载，并支持 Excel 报表导出。
- 新增创作者时间线作品监控、单条推文 / 近期推文回复监控，以及基于目标推文精准定位的自动评论与回复规则（支持草稿人工审核、活跃时段与账号级配额保护）。
- 新增多形态原生发推与本账号互动中心：支持纯文本、1–4 张图片、单视频 / GIF 发布，内置 `twitter-text` 加权字数计数与智能保链截断（标准上限 280 / X Premium 上限 4000）、回复权限控制（所有人 / 关注的人 / 认证账号 / 仅提及）及发布后自动追加首评串推；支持本账号推文、关注 / 粉丝列表、私信收件箱与会话历史同步，支持发送私信、点赞、转推（Repost）、引用推文（Quote）与关注 / 取关，并严格执行提交前单次防重门禁与上传状态校验。

### 视频号微信通道一键连接与自动恢复

- 将根证书信任检查与自动安装、本地代理启动（含端口占用自动避让）及配置持久化合并为单按钮「一键连接本机微信」，等待接入期间前端自动轮询探活，在微信中点开桥接页即可自动连通。
- 支持软件启动时静默恢复已开启的本地视频号代理，并将本地 WebSocket 桥接控制口令持久化至私有密钥文件、缩短重连退避间隔，使后台最小化的微信桥接窗口在重启软件后自动无感重连。
- 默认桥接入口切换为绕过微信 `4.2+` LiteApp 拦截的 `https://channels.weixin.qq.com/platform/bridge`（同时原生接管微信内部重写后的 `/web/pages/platform/bridge`），新增桌面微信一键唤起与一键重开辅助能力，并将证书管理、系统代理开关与手动调试项收纳至高级折叠区。

### 多平台采集稳定性与接口修复

- 修复抖音大上限关键词采集易触发搜索风控与挂起问题：限制搜索直连接口单页 `count` 上限为 20 并增加分页随机抖动间隔，区分本地门槛过滤为空与真实空响应以保留已采作品，将 `hybrid` 模式兼容回退改为按需租用临时有头窗口，并在采集任务卡片补充打开搜索验证页与一键解除风控继续入口。
- 修复小红书直连资料同步与收藏夹拉取因 Cookie 提取辅助函数域名混用导致的请求异常，完善前后端领域模块化结构与多平台账号模型语义。

### 工作台交互、客户端与文档

- 全面优化工作台列表排版与批量筛选交互：重构作品记录与链接下载历史行内布局（单行来源胶囊、封面时长角标与画质合并、状态与操作列解耦），勾选记录自动浮现上下文批量操作栏，补齐监控运行状态筛选及代理池 / 自动评论规则搜索过滤，拆分通知渠道与 Webhook 分栏，并优化 AI 助手模型目录滚动与桌面端运行记录排版。
- 同步更新九平台前端工作台、AI 助手工作流草稿与只读工具范围、桌面端渲染包、静态在线预览、README 浅色 / 深色九平台动态架构预览图及离线 / 在线使用指南（新增 Twitter 入门教程与 Token / Cookie 登录说明、新版视频号一键连接说明）；v0.2.0 及以上 Windows 客户端可在启动中心检查更新，请先完成正在运行的任务，安装后手动启动服务。

## [0.3.1]

### 海外小红书（Rednote）平台支持

- 新增 **海外小红书（Rednote，`rednote.com`）** 独立平台支持，严格遵循 `creator.rednote.com`、`webapi.rednote.com`、`www.rednote.com`、`rednote.com` 四域名与 Cookie 隔离边界，绝不与国内版 `xiaohongshu.com` 混用登录态。
- 新增海外平台代理地区隔离：登录前代理选择器与代理池自动分配自动跳过已验证的中国大陆（`CN`）节点并给出显式提示；同时支持系统 Chrome / Patchright 与指纹浏览器内核。
- 新增主站扫码登录（`www.rednote.com/zh`，带防 `xiaohongshu.com` 302 跳转隔离保护）、创作者中心登录（`creator.rednote.com`）与 `.rednote.com` Cookie 粘贴导入，内置二维码状态监听、安全验证识别与账号资料同步。
- 新增关键词搜索、创作者主页、全部收藏与指定收藏夹批量采集，支持创作者与关键词持续作品监控、单篇笔记及创作者近期作品只读评论监控、原生分享链接无水印下载及 Excel 报表导出；读取通道默认启用 **`hybrid`（纯 Python `XYS` / `XYW` + `rednote.com` 专属 `b1` 环境提取直连优先、普通兼容失败自动回退浏览器）**，并支持 `api` / `browser` 切换。
- 新增海外版 `ePc` 格式化校验、创作者中心页面流（RPA）与实验性纯协议发帖双通道（`rednote_publish_mode: browser | api`）：严格执行 `exV` 加权标题截断（上限 20 权重：最多 20 汉字或 40 英文字符）、图文模式 900 UTF-16 编码单元与 18 张图片上限、最多 10 个话题标签及 `@提及` 索引规则；支持 `creator.rednote.com` 页面流拦截与 `XYS + b1 + //webapi.rednote.com` `x-rap-param` 纯协议 COS 上传直发，坚持单次提交防重发保护，同时支持跨平台一键转发至海外小红书。
- 新增本账号已发布作品同步、媒体与评论预览、单篇笔记公开 / 仅自己可见切换及作品删除管理；对国内版专属能力（RWP 私信长连接、私信收发、自动评论规则、关注 / 粉丝列表、弹幕与电商订单）在传输矩阵、引擎与界面层做显式不可用收敛。

### 视频号微信通道新版桌面微信适配

- 适配新版桌面微信 `4.2+`（`UnifiedPC` / LiteApp 架构）：内置代理新增 `https://channels.weixin.qq.com/web/pages/bridge`（及 `/platform/bridge`）同源桥接页、一键复制桥接地址与 `LiteApp` 离线容器流量识别提示，在微信聊天窗口点开桥接链接即可建立协议连接。
- 补齐 `WeixinJSBridge` / `IlinkJSBridge` 原生直驱协议回退层与 `finderH5Auth` 会话自动续签，页面加载零主动请求、不依赖预挂载旧版 Web 模块，并严格保留 64 位整数 ID 精度。
- 内置代理新增对既有本机 HTTP 系统代理的存活检测与自动链式转发（不可达时自动无感回退直连），停止或退出时完整还原原系统代理设置。

### 客户端、下载器与文档

- 同步更新八平台前端工作台、AI 助手工作流范围、桌面端渲染包、静态在线预览、README 动态架构预览图及离线 / 在线使用指南（新增海外小红书入门教程与新版微信视频号通道说明）。
- 修复媒体下载器在未提供备用 CDN 直链时透传空 `backup_urls` 关键字参数的调用兼容问题，并同步多平台导航显隐与跨平台打包回归门禁；v0.2.0 及以上 Windows 客户端可在启动中心检查更新，请先完成正在运行的任务，安装后手动启动服务。

## [0.3.0]

### Instagram 平台支持

- 新增 **Instagram** 完整工作台支持，支持独立浏览器窗口登录与 Cookie 导入，按账号确定性派生独立 Android 设备指纹与各场景 UUID，自动桥接 `.instagram.com` 会话与响应头鉴权令牌（`Bearer IGT:2:`、`X-IG-WWW-Claim`、`rur`）。
- 新增双栈读取与采集引擎（Mobile API v1 + Web API，支持 `hybrid` / `api` / `browser` 模式切换）：支持关键词与 `#hashtag` 话题分区搜索、创作者主页动态与 Reels 分块流（NDJSON）、本账号作品同步，以及基于 `stream_comments` 游标的评论与二级回复抓取、链接下载（含最多 10 项混合轮播图集按序保存）。
- 新增创作者主页监控、帖子 / 近期作品评论监控、自动评论与回复规则（附带 UTF-16 代理对感知 `user_breadcrumb` HMAC 签名）、关注 / 取关（支持年龄门限自动确认与幂等容错）及 Direct v2 私信会话同步与文本 / 链接发送。
- 新增单图、最多 10 项图文视频混合轮播（Sidecar）、Reels 短视频、动态视频与 Story 快拍发布：支持 `rupload_igphoto` / `rupload_igvideo` 直连分阶段上传配置（含服务端转码等待重试且不重复上传字节流）与网页 Create 弹窗回退，支持可选首条评论与跨平台转发，并对非幂等写操作实施提交前 `write_uncertain:` 防重发保护。

### Windows 安装向导与目录管理升级

- Windows 安装程序开放自定义安装目录选择：保留当前用户默认位置的同时，支持一键切换非系统可写固定磁盘（如 `D:\CreatorHub`）、恢复默认位置与实时查看目标磁盘可用空间。
- 新增安装路径与运行环境前置校验：自动拦截并引导修正磁盘根目录、非空共享目录、无写入权限受保护目录以及与 `%LOCALAPPDATA%\CreatorHub\user-data` 重叠的目录；支持在更换安装目录后可选清理原目录旧程序文件，原有账号资料、配置与下载内容完整保留。
- 升级多倍清品牌图标、向导侧栏横幅、欢迎页运行环境状态展示、结构化安装摘要与运行实例锁检测；修复覆盖升级时「创建桌面快捷方式」偶发默认未勾选的问题。
- 桌面启动中心「文件与数据」抽屉同步展示程序安装目录与用户数据目录（支持复制与一键打开），一键更新确认弹窗明确显示当前目标安装目录。

### 抖音关注同步与客户端改进

- 修复抖音关注与粉丝列表直连同步的时间倒序游标计算、中途已注销空桶跳过与末尾收尾逻辑，并在 `hybrid` 混合模式下支持直连半途停滞时平滑回退至账号浏览器滚动抓取。
- 同步更新七平台前端工作台、AI 助手与只读 MCP 工具范围、离线入门指南及跨平台发布回归门禁；v0.2.0 及以上 Windows 客户端可在启动中心检查更新，如需更换程序安装盘符可直接运行新版完整安装包。

## [0.2.9]

### 哔哩哔哩平台支持

- 新增 **哔哩哔哩（B 站）** 完整工作台支持，支持扫码登录、网页登录与 Cookie 导入，按账号独立隔离浏览器 Profile、Cookie 与代理出口，支持会话自动续期检测。
- 新增关键词搜索、UP 主空间与本账号作品批量采集，默认优先使用本地 WBI 签名直连接口（`hybrid` / `api` / `browser` 可选），支持主评论、楼中楼二级回复抓取、实时取消中断及 Excel 导出。
- 新增 UP 主作品监控、评论监控与点播视频 XML 时间轴弹幕监控；支持 `b23.tv` 短链与 `BV` / `av` / `opus` 链接解析，支持 1080P+ DASH 音视频流自动无损合成为标准 MP4 及 HTML5 直链兜底下载。
- 新增创作中心分区视频投稿与图文动态发布：全程拦截系统文件对话框，自动提取视频首帧并完成 4:3 / 16:9 双比例封面同步，自动勾选必填创作声明，支持自制 / 转载来源校验、可见范围及弹幕 / 评论权限控制。
- 新增本账号稿件同步、单稿诊断与五类播放来源统计、关注与粉丝列表同步，以及私信会话实时广播唤醒同步、手动收发与自动回复规则审核。

### 多平台监控与发布改进

- 作品监控支持快手与 TikTok 的首次历史回填条数配置，并支持已扫描但尚无入库作品的监控目标按新回填配置补抓历史作品。
- 优化抖音、小红书、快手、视频号与 TikTok 的发布结果判定、安全验证提示与实时发布阶段透传；优化国内平台登录代理地区过滤与小红书创作者登录及富文本校验稳定性。

### 客户端与文档

- 更新六平台前端工作台、桌面端渲染包、README 浅色 / 深色动态架构预览图与公开使用指南，新增哔哩哔哩专属入门教程。
- Windows 与 macOS 安装包补齐哔哩哔哩实时广播依赖子模块收集、离线指南校验与发布回归门禁；v0.2.0 及以上 Windows 客户端可在启动中心检查更新，请先完成正在运行的任务，安装后手动启动服务。

## [0.2.8]

### 视频号微信通道

- 新增「设置 → 视频号微信通道」：一键安装本机根证书、开启本地代理并连接已登录的桌面微信。代理只处理 `channels.weixin.qq.com`，自动备份并在停止、退出或下次启动时恢复 Windows 系统代理；也可改用本机 CDP 端点或 WMPF 本地桥接。
- 连接后，视频号支持关键词搜索与创作者主页批量采集、创作者作品监控、评论监控（主评论与二级回复），这些任务不需要绑定网页账号。
- 链接下载支持视频号分享链接：未连接时读取标题、作者和封面；连接后在本地解密视频，保存前校验文件可以播放。
- 新增「采集与运行 → 视频号读取方式」（`auto` / `protocol` / `browser`），与通道页联动；本账号作品同步与发布仍使用创作者助手。
- 创作者采集和视频号监控可直接粘贴主页链接或单条视频链接，点击“识别”提取或反查作者；采集结果中的作者标识可点击复制，导出报表补充作者 ID 列。

### 全局 AI 助手

- 任意页面右下角新增「AI 助手」浮窗，支持数据问答、任务诊断和采集 / 监控工作流草稿；模型设置与历史记录全局共用。
- 支持最多 20 个模型渠道，可选 OpenAI Chat Completions、OpenAI Responses 或 Anthropic Messages 协议，统一使用流式请求，显示推理内容与 token 用量。
- 新增只读 MCP stdio 服务，可供外部客户端查询账号、任务、指标和风险事件。

### 客户端与文档

- README 补充 QQ 交流群二维码，使用指南同步更新视频号微信通道与全局 AI 助手说明。
- Windows 客户端增量/完整包补充本机视频号通道所需加密依赖；v0.2.0 及以上 Windows 客户端可在启动中心检查更新，请先完成正在运行的任务，安装后手动启动服务。

## [0.2.7]

### 安装包瘦身与跨平台准备

- 视频封面和元信息处理统一复用随包 FFmpeg，移除 OpenCV/NumPy；增加超时、像素上限与真实视频回归测试。
- 打开工作台不再先下载 Chromium；优先复用可用系统 Chrome，缺失组件在需要时准备，启动中心显示进度并支持取消、失败后重试。
- 安装包复用 Patchright 自带 Node，并打入 crypto-js，减少用户额外安装运行环境的步骤。
- 修复英文 Windows 下中文 JavaScript 的输入/输出编码兼容，避免打包后依赖系统 ANSI 编码。
- 普通启动默认准备工作台；更新器重启显式保持手动启动模式，避免自动执行已有任务。
- 精确收集依赖并生成包体积报告，Windows CI 检查压缩后与展开后大小，继续使用现有增量更新和数据保留机制。
- 新增 macOS ARM/Intel 独立构建、WKWebView 适配、DMG 签名/公证脚本和验证流水线，与 Windows 使用同一版本标签。尚未签名、公证和真机验收的 Mac 包仅作为 Actions 测试产物，不进入正式更新通道。

### 界面与升级体验

- 优化工作台文字排版、图标按钮间距、玻璃材质层级、首屏布局与发布预览体验。
- Windows 安装向导减少路径与开始菜单选择步骤，覆盖升级时清理退役的大型依赖，不删除用户数据。
- v0.2.0 及以上 Windows 客户端可在启动中心检查更新；增量包不适用时使用完整安装包。请先完成正在运行的任务，安装后手动启动服务。

### 代理池

- 添加与批量导入支持标准代理 URL 及六种服务商常见导出格式，可自动判别，无法区分时手动选择。
- 代理检测分离通用连通性与平台检测，增加备用检测站点并对错误信息脱敏，减少误判。

### TikTok 视频发布

- 新增 TikTok Studio 单视频发布入口，复用账号独立浏览器登录态，支持标题、正文、话题、本地定时队列和可见范围。
- 支持评论、Duet 与 Stitch 权限；提交后只执行一次发布点击，未取得最终确认时进入“结果待确认”而不自动重发。
- 发布页改版、登录失效、转码超时或验证未完成时保存页面截图与文本诊断，任务可在发布记录中编辑或核对。
- 修复代理响应较慢时发布页仍在加载就被误判为入口改版的问题，并兼容隐藏的视频文件控件、备用 Studio 入口及首次发布引导弹窗。

## [0.2.6]

### TikTok 平台

- 新增 TikTok Web 登录、独立账号环境、关键词视频采集、评论与二级回复读取、媒体下载和 Excel 导出。
- 支持创作者作品监控、单条视频及账号近期作品的评论监控，可绑定执行账号、设置检查间隔、历史回填与自动下载。
- 新增本账号作品与数据同步，以及用户搜索、关注、取关、主动私信、手动评论和回复任务；写操作统一进入任务队列，结果待确认时不自动重发。
- 关键词与评论读取默认使用 `native` 通道，可按需选择 `auto` 页面回退或 `browser` 页面模式；完善作品标题、作者标识、发布时间和下载会话处理。
- 当前不包含 TikTok 内容发布、直播、自动评论规则或私信会话同步。

### 多平台采集与兼容性

- 完善快手关键词、创作者作品和评论采集，修复本账号关注列表同步。
- 完善视频号本账号视频与图文批量采集；加密媒体保留元数据并跳过直接下载。
- 更新小红书读取通道与签名兼容，统一多平台采集入口、配置与状态提示。

### 使用指南与桌面入口

- 使用指南补充五个平台的功能说明、操作步骤、配置及更新备份流程，新增 TikTok 专属教程。
- 桌面启动中心同步新增 TikTok 教程入口和关键词采集上手路线。
- README 精简为平台概览、快速开始和文档入口，移除界面截图与常见问题，并更新赞助商文案和 banner。
- 修复在线预览缺少 TikTok 默认配置导致设置面板读取失败的问题。
- 将 TikTok 与多平台兼容回归检查加入 Windows 安装包发布流程。

### Windows 客户端升级

- 已安装 v0.2.0 及以上版本的用户可从启动中心检查更新，下载并确认安装；增量包不适用时使用完整安装包。
- 更新保留配置、账号资料、媒体与已有任务；安装前仍会备份配置和数据库。请先完成正在运行的任务，安装后手动启动本地服务。

## [0.2.5]

### 桌面启动中心与工作台

- 启动中心与 Web 工作台统一采用 Liquid Glass 三层材质样式，更新导航、卡片、表单、弹窗和更新提示，完善浅色、深色与窄窗口显示。
- 随包离线教程同步更新玻璃材质样式、移动端导航和打印布局，并支持减少动态效果的系统偏好。
- 修复账号平台标签错位，优化评论筛选、触控反馈与操作布局；聚合私信入口暂时隐藏，避免展示尚未完善的入口。
- 更新交流群二维码及使用说明截图。

### 账号状态与任务稳定性

- 抖音登录状态改用当前登录用户接口校验，不再将公开资料、游客数据或缓存身份误判为已登录；可见登录弹窗也纳入失效判断。
- 定时账号体检与闲置保活分开调度，启动首轮即可检查；忙碌或延期的账号稍后重试，不阻塞其他账号。
- 抖音下载与作品详情请求同步账号会话，改善接口签名、Cookie 和浏览器登录态的一致性；任务结束后清理临时空白浏览器窗口，保留用户正在使用的页面。

### 评论筛选与导出

- 采集评论支持跨作品查看、分页、关键词、地区和用户 sec_uid 筛选，并可按用户保留最新评论。
- Excel 导出沿用当前筛选条件，补充用户线索汇总、来源作品与关键词，评论记录也支持地区筛选。

### 抖音网页签名兼容

- 将 UIFID 绑定的 `x-secsdk-web-signature` 从作品详情扩展到抖音 Web SDK 标记的 14 条受保护 GET 路径，修复作品列表 `/aweme/v1/web/aweme/post/` 返回 HTTP 403 `Uifid Not Found`。
- 评论、关注等网页表单 POST 现在用与实际发送完全一致的 `application/x-www-form-urlencoded` 请求体计算 `a_bogus`，避免请求体摘要仍按空 body 签名。
- 关键词搜索优先使用 `/aweme/v1/web/general/search/single/`，按分页链传递 `search_id`，结构不兼容时保留 `search/stream` 解析兼容。
- 抖音写请求继续 API 优先，并补齐 Cookie 可确定的 UIFID、CSRF 与 Ticket Guard 客户端头；若仍因官网动态 DTrait 上下文被 403 拒绝，会明确诊断后由 hybrid 使用已登录浏览器回退。
- POST 诊断现在记录 HTTP 状态、响应大小、内容类型、业务码、body 签名绑定和各安全头附着状态，不再沿用上一次 GET 的结果。
- 受保护路径缺少有效 UIFID 时会在发请求前返回明确的签名错误；搜索安全验证、空响应和业务拒绝继续与签名失效分开报告。
- 关键词采集保持 hybrid/API 优先；普通接口兼容失败仍可回退浏览器，但 `verification_required`、登录态或网络风险会进入持久化冷却，不再启动浏览器或反复拖滑块。
- 搜索请求优先复用账号 LocalStorage 的真实 `xmst`，并以账号身份视口为准，不再被陈旧的 `dy_swidth/dy_sheight` Cookie 覆盖。
- 移除 `ddddocr` 自动滑块识别；浏览器模式出现真实验证时只等待人工完成，API 业务层 `verify_check` 继续直接进入冷却。
- 搜索业务码 `2483` 现在明确归类为登录态失效，不再误报为正常空结果。

### Windows 客户端升级

- 已安装 v0.2.4 或更早版本的用户，需要更新客户端才能获得上述界面与后端修复；仅更新仓库源码不会改变已安装客户端。
- v0.2.0 及以上版本可在启动中心检查更新，按提示下载并确认安装；增量包不适用时使用完整安装包。
- 更新保留配置、账号资料、媒体及已有任务，安装前仍会备份配置与数据库。请先完成正在运行的任务；安装结束后手动启动本地服务，不自动重放任务。

## [0.2.4]

### 统一采集与小红书收藏夹

- 采集任务统一支持关键词、创作者主页、小红书全部收藏和指定收藏夹。
- 新增小红书收藏夹浏览器响应拦截与 API 兼容适配，保留 `note_id` / `xsec_token` / `xsec_source`，并复用详情、评论、筛选、下载和去重流程。
- 关键词采集进度改为基于实际处理进度计算，空结果任务也能正确完成。

### 多账号工作台与事件中心

- 新增账号工作台、聚合私信收件箱和账号级操作日志。
- 新增群成员快照及 joined / left / changed 变化事件。
- 新增直播线索流程、可见浏览器网格状态、Webhook 事件出站、HMAC-SHA256 签名和批量停止。

### 安装与社区

- 更新 CreatorHub 交流群3 群二维码。

### 小红书关键词批量采集

- 小红书开放与抖音一致的关键词批量采集入口，支持多关键词、采集深度、排序、发布时间、内容类型、互动门槛、评论、媒体下载、编辑续跑和 Excel 导出。
- 搜索结果在筛选前不再按每词上限提前截断；最新发布与最多点赞会确定性排序，详情和评论持续携带搜索返回的 `xsec_token` / `xsec_source`。
- 小红书关键词监控改为优先处理最新结果，详情页兼容更多首屏状态结构，并将未读取到媒体与账号登录失效分开报告。

## [0.2.3]

### 抖音粉丝、关注与私信

- 更新抖音网页签名并修正粉丝列表首屏时间游标，解决接口返回 HTTP 200 但响应体为空、同步回退浏览器的问题。
- 粉丝和关注同步取消原有 500 条上限，改为后台分页任务，支持进度显示、取消以及异常时保留旧快照。
- 列表改为服务端分页和搜索，单页仅加载 50 条；批量写入使用原子事务，已验证粉丝和关注各 6 万条数据。
- 抖音 API 支持解析目标用户、创建陌生人会话并发送首条私信，明确失败时不重复发送。

### Windows 客户端升级

- v0.2.2 用户可从启动中心升级；完整安装包和文件增量包都会替换应用代码，但保留配置、登录资料、媒体和数据库。
- 新版首次启动会为旧数据库自动补齐粉丝与关注列表复合索引，已有数据不重建、不清空。
- 安装更新前仍会备份配置和数据库；安装时请先完成正在运行的同步或发布任务。

## [0.2.2]

### 秒级与自定义监控频率

- 作品、评论、弹幕监控的新建与编辑支持秒级预设和自定义输入，可在秒与分钟之间切换并保持实际时长；支持 1–86400 整秒，兼容已有任务配置。
- 列表按实际时长显示秒、分钟及小时，不再将秒级间隔四舍五入为分钟；弹幕保留“跟随全局设置”。
- 全局扫描间隔支持直接输入秒数；作品健康检查间隔也按秒显示，保留原有 600 秒下限。
- 秒级监控细化调度轮询，维护与写操作队列保持原有节奏，账号限速和错峰规则不变。
- Windows 安装包同时构建工作台与启动中心，打包前验证监控功能、打包后校验界面资源一致性；安装版需升级新版本，已有监控间隔不重置。

### 多账号主页监控

- 抖音、小红书、快手支持不同执行账号分别监控同一主页，各任务保留独立的扫描进度、采集策略和作品记录。
- 同账号同主页继续防止重复创建，编辑监控更换账号时也会检查冲突，暂停任务仍参与去重。
- 多个监控同时下载同一路径的媒体时共享文件级锁，避免临时文件竞争；已有文件继续复用。

### 客户端升级

- v0.2.0 / v0.2.1 用户可在启动中心检查更新，按提示下载并安装；安装时会停止本地服务，请先完成正在执行的任务。
- 更新保留配置、账号资料、媒体和已有监控任务；秒级配置沿用整秒存储，不批量改写原有任务频率。
- 安装完成后由用户启动本地服务；旧版页面如仍显示分钟预设，可刷新工作台加载新版界面。

## [0.2.1]

### 抖音 API 与浏览器双通道

- 抖音账号资料、关注/粉丝同步、私信同步和创作中心弹幕支持 API、浏览器和混合模式配置。
- 评论、关注/取关和私信支持 API 直连；抖音可按可见抖音号精确解析内部 UID、创建陌生人会话并发送第一条消息。
- 私信协议回执同时兼容 JSON 与 protobuf；结果不确定时不会自动重试或回退浏览器，避免重复发送。发布视频、图文仍使用创作中心浏览器流程。
- 桌面版随本版本重新打包，已有安装版需要升级安装包才能获得本次服务端与协议修复。

## [0.2.0]

### 更新更省心

- 安装版会在后台检查新版本，每天最多一次；不自动下载或安装，可在偏好设置中关闭。
- 启动中心直接提醒新版本，可查看更新说明、稍后提醒或在设置中忽略此版本。
- 一键下载更新，下载时可继续使用；安装前再次确认并重启启动中心。
- 优先下载适用的文件增量包，不适用时使用完整安装包；取消或网络中断后支持断点续传。
- 安装前备份配置与数据库，账号资料与媒体文件保留；增量切换或启动检查失败时恢复旧版。

### 中文安装体验

- 安装与卸载向导默认使用简体中文，包含路径选择、快捷方式和运行环境提示。

### 升级提示

- v0.1.0 用户请先停止并退出旧版，再手动运行本版安装包；以后可在客户端内更新。
- 只下载不会打断任务。确认安装会停止本地服务；安装后由你手动启动服务，任务不会自动重放。
- 安装与首次准备浏览器组件需要联网。重要资料建议提前完整备份。

### 已知说明

- 本版安装包暂未配置发布者代码签名，请仅从本项目的 GitHub Releases 下载。
- 本地测试中，较长的自定义目录曾出现启动中心超时；建议保留默认安装路径，遇到异常请保留日志反馈。
