"""全局配置模型与 YAML 加载校验。"""
from __future__ import annotations

import os
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import List

import yaml


@dataclass
class EngineConfig:
    scan_interval_seconds: int = 300
    worker_pool_size: int = 2          # 下载并发(跨作品)
    scan_concurrency: int = 2          # 同时抓取的目标数(并发浏览器上下文)
    collection_concurrency: int = 2    # 同时执行的关键词/创作者采集任务数(同账号与同出口仍串行)
    block_media_resources: bool = False  # 屏蔽图片/视频/字体加载(省带宽但可能打断抖音 SPA 致拿不到数据,默认关)
    monitor_initial_backfill_count: int = 0  # 新增博主时回填最近 N 条;0=仅建立时间基线,-1=尽可能全量
    comment_recent_works: int = 5      # 监控评论时,只看每个目标最近 N 条作品
    comment_recent_days: int = 7       # 且仅限最近多少天内发布的作品
    comment_max_scrolls: int = 6       # 评论区翻页深度(滚动容器次数,越大扫得越深)
    danmaku_recent_works: int = 5      # 弹幕监控账号模式默认扫描的近期作品数
    danmaku_recent_days: int = 7       # 弹幕监控账号模式默认作品时间范围
    danmaku_max_scrolls: int = 6       # 弹幕抓取默认翻页/加载轮次
    danmaku_probe_step_seconds: float = 1.0  # 播放页时间轴探测步长(秒)
    danmaku_max_probe_points: int = 120       # 单条视频最多探测的时间点数
    danmaku_max_records_per_scan: int = 1000  # 单轮最多入库弹幕数,0=不限
    danmaku_max_records_total: int = 0        # 每个监控最多保留记录数,0=不限
    account_check_interval_seconds: int = 1800  # 登录态独立体检/保活间隔(0=关闭)，不受普通活跃时间影响
    idle_keepalive_hours: float = 6.0  # 兼容历史闲置保活配置；不再用于延迟登录态体检
    keepalive_cookie_sync_enabled: bool = True       # 体检/保活成功后自动将最新响应/浏览器 Cookie 同步落库
    bilibili_auto_cookie_refresh: bool = True        # B站检测到需续期时自动执行官方 RSA-OAEP Cookie 续期
    shipinhao_keepalive_interval_seconds: int = 900  # 视频号独立保活间隔(秒,0=跟随 account_check_interval_seconds)
    xhs_keepalive_interval_seconds: int = 14400      # 小红书独立保活间隔(秒,默认4小时降频防机械心跳;0=跟随全局)
    twitter_keepalive_interval_seconds: int = 14400  # X (Twitter) 独立保活间隔(秒,默认4小时降频防机械心跳;0=跟随全局)
    keepalive_notify_on_invalid: bool = True         # 账号登录态由有效转为失效时通过通知渠道告警
    # 自有账号评论模式:创作中心评论管理页(实验性,抖音改版时改这里)
    creator_comment_url: str = "https://creator.douyin.com/creator-micro/interaction/comment-management"
    # 自有账号弹幕模式:创作中心弹幕管理页(实验性,抖音改版时改这里)
    creator_danmaku_url: str = "https://creator.douyin.com/creator-micro/interaction/danmaku-management"
    request_timeout_seconds: int = 20
    douyin_captcha_wait_seconds: int = 300  # 浏览器模式遇验证时等待人工处理；API 风控直接冷却
    douyin_keyword_gap_seconds: float = 8.0  # 同一任务内相邻抖音关键词的最小停顿
    download_timeout_seconds: int = 120
    publish_upload_timeout_seconds: int = 900  # 发布媒体上传/转码最长等待总上限(秒)，上传进度持续推进时自动续期
    media_dir: str = "./data/media"
    user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36"
    )
    # ── 多账号风控隔离 ──
    profiles_dir: str = "./data/profiles"   # 每账号持久化浏览器 profile 根目录
    max_live_contexts: int = 6              # 同时常驻的浏览器 context 上限(LRU 驱逐,控内存)
    # 全局浏览器运行时；账号可用 browser_backend 单独覆盖。
    browser_backend: str = "local"          # local | fingerprint_chromium
    browser_force_headed: bool = False      # 全平台后台任务强制使用有头浏览器（规避 headless 渲染特征）
    fingerprint_chromium_path: str = ""     # 开源 fingerprint-chromium 的 chrome/chrome.exe
    fingerprint_chromium_root: str = ""     # 多内核扫描根目录；递归发现 chrome/chrome.exe
    fingerprint_chromium_allow_headless: bool = False  # 上游无头画像不完整，默认强制有头
    fingerprint_chromium_platform: str = "auto"       # auto | windows | linux | macos
    bitbrowser_api_url: str = "http://127.0.0.1:54345"  # 比特浏览器 Local API 地址
    bitbrowser_api_key: str = ""                        # 比特浏览器 API Key（x-api-key，可选）
    bitbrowser_close_on_idle: bool = True               # 空闲回收时自动关闭由 CreatorHub 拉起的比特浏览器窗口
    # 小红书浏览器:默认优先连接 CreatorHub 管理的每账号系统 Chrome CDP。
    xhs_browser_mode: str = "auto"          # auto | cdp | patchright
    # 账号浏览器默认常驻并复用同一 Profile/任务页；空闲后统一回收。旧配置
    # xhs_cdp_idle_seconds 仍兼容，0 表示仅按 LRU、显式关闭或退出回收。
    resident_browser_sessions: bool = True
    browser_session_idle_seconds: int = 1800
    xhs_cdp_idle_seconds: int | None = None
    # 小红书读取默认使用常驻签名客户端直连；browser 保留为页面兼容模式。
    xhs_read_mode: str = "api"               # api | browser
    xhs_publish_role_force_browser: bool = True  # 小红书发布主号(account_role=publish)强制走浏览器读取/体检，不混用裸 HTTP 直连
    # 海外小红书(Rednote)读取通道: hybrid=XYS/XYW+b1 直连优先、普通兼容失败回退页面(默认推荐); api=仅直连; browser=仅页面
    rednote_read_mode: str = "hybrid"        # hybrid | api | browser
    douyin_read_mode: str = "hybrid"         # 默认 API 优先/浏览器回退；api=仅 API；browser=仅浏览器
    # native=纯 Python 离线签名直连；browser=已授权页面；auto=直连优先/页面回退。
    tiktok_read_mode: str = "native"          # native | auto | browser
    # B站读写通道: hybrid=WBI/Cookie直连优先、明确风控兼容失败时回退页面; api=仅直连; browser=仅页面
    bilibili_read_mode: str = "hybrid"        # hybrid | api | browser
    bilibili_write_mode: str = "hybrid"       # hybrid | api | browser
    # Instagram 读写通道: hybrid=双栈协议直连优先、兼容失败回退页面; api=仅直连; browser=仅页面
    instagram_read_mode: str = "hybrid"       # hybrid | api | browser
    instagram_write_mode: str = "hybrid"      # hybrid | api | browser
    # X (Twitter) 读取与写入通道: hybrid=Syndication/REST直连优先、GraphQL时间线回退隔离浏览器; browser=全程隔离浏览器
    twitter_read_mode: str = "hybrid"         # hybrid | api | browser
    twitter_publish_role_force_browser: bool = True  # X 发布主号(account_role=publish)强制走浏览器读取/体检，不混用裸 HTTP 直连
    twitter_write_mode: str = "browser"       # browser
    # Facebook 读取与写入通道: hybrid=Cookie SSR轻读优先、动态时间线/搜索/评论走隔离浏览器; browser=全程隔离浏览器
    facebook_read_mode: str = "hybrid"        # hybrid | api | browser
    facebook_write_mode: str = "browser"      # browser
    # YouTube 读取与写入通道: hybrid=SSR/Innertube直连优先、兼容失败回退隔离浏览器; browser=全程隔离浏览器
    youtube_read_mode: str = "hybrid"         # hybrid | api | browser
    youtube_write_mode: str = "browser"       # browser
    # 视频号读取模式: auto=优先桌面微信原生 Finder CDP 协议、回退创作者助手页面;
    # protocol=仅原生 Finder 协议; browser=仅创作者助手页面。
    channels_read_mode: str = "auto"          # auto | protocol | browser
    channels_cdp_endpoint: str = ""           # 本地回环 CDP 端点(如 http://127.0.0.1:9222 或 ws://127.0.0.1:9422/cdp/...)
    channels_cdp_endpoint_file: str = ""      # wmpf_cdp 生成的本地控制口令端点描述文件
    channels_proxy_enabled: bool = False      # 是否使用内置本机视频号选择性 HTTPS 代理桥接
    channels_proxy_port: int = 2023           # 内置视频号本机代理监听端口(127.0.0.1)
    channels_proxy_manage_sysproxy: bool = True  # 内置代理是否自动托管 Windows 系统代理
    # 本账号管理中的独立读取通道。资料与粉丝已支持直连；其余三项保留
    # 独立开关，待协议完整可验证后无需再迁移配置。
    douyin_profile_mode: str = "hybrid"      # hybrid | api | browser
    douyin_followers_mode: str = "hybrid"    # hybrid | api | browser
    douyin_dm_sync_mode: str = "hybrid"      # hybrid | api | browser
    douyin_creator_danmaku_mode: str = "hybrid"  # hybrid | api | browser
    douyin_publish_mode: str = "browser"     # browser (api reserved)
    # browser=页面写入(默认推荐，真机拟人交互)；api=仅网页 HTTP/imapi；hybrid=API 优先、明确拒绝时页面回退。
    # 不确定的网络结果一律不回退，避免重复提交非幂等写请求。
    douyin_write_mode: str = "browser"       # 默认真机浏览器写入，避免无 DTrait 直连高频触发风控
    # ── 抖音官方开放 CLI (douyin-open-cli) 可选只读增强通道（本账号作品列表 + 视频文案直取） ──
    douyin_open_cli_enabled: bool = False
    douyin_open_cli_path: str = ""
    douyin_open_cli_use_for_transcript: bool = True
    douyin_open_cli_use_for_account_works: bool = True
    douyin_open_cli_timeout_seconds: int = 120
    xhs_keyword_gap_seconds: float = 10.0    # 同一任务相邻关键词的最小停顿
    xhs_item_gap_seconds: float = 2.5         # 相邻详情/评论读取的最小停顿
    xhs_request_jitter: float = 0.35          # 上述停顿的正向随机抖动比例
    xhs_publish_mode: str = "browser"       # browser | api(API 仅为显式兼容模式)
    rednote_publish_mode: str = "browser"   # browser | api(API 为实验性 XYS+b1 纯协议直发通道)
    # 小红书 Web 私信。监控只读；命中规则后仍进入统一 DM 限速队列。
    xhs_dm_monitor_enabled: bool = False
    xhs_dm_poll_interval_seconds: int = 120
    xhs_dm_realtime_enabled: bool = True
    xhs_dm_realtime_debounce_seconds: float = 1.5
    xhs_dm_fallback_interval_seconds: int = 600
    xhs_dm_max_conversations_per_poll: int = 2
    xhs_dm_poll_jitter: float = 0.30
    xhs_dm_auto_reply_enabled: bool = False
    active_accounts: int = 3                # 同一时刻最多并发活跃的账号数(错峰)
    scan_jitter: float = 0.20               # 周期扫描额外等待上限比例(由风控中心随机错峰开关统一管理)
    initial_scan_spread_seconds: int = 45   # 新监控/规则首次自动执行额外等待上限(秒)
    route_download_via_proxy: bool = True   # 媒体下载是否走账号代理(避免 CDN 拉流暴露真实 IP)
    # ── 自动评论基础限制(默认全部关闭/0=不限,需要限制时建议在「风控中心 → 风控规则」统一开启)──
    comment_daily_cap_per_account: int = 0   # 每账号每日自动评论总上限(跨所有规则),0=不限
    comment_min_gap_seconds: int = 0         # 同账号两条评论的全局最小间隔(秒),0=不限
    comment_jitter: float = 0.25             # 评论排队间隔额外等待上限比例
    comment_hourly_cap_per_account: int = 0  # 每账号每小时自动评论上限,0=不限
    comment_risk_cooldown_seconds: int = 21600  # 平台拒绝/验证后暂停该账号写操作参考时长(默认6小时)
    # 小红书评论发布通道:browser=页面操作;api=显式兼容;manual=只保留草稿。
    xhs_comment_write_mode: str = "browser"  # browser | api | manual
    # 全局强制保险锁(默认关闭): true=强制所有小红书评论先存草稿审核(覆盖单条规则); false=按各规则自身「发布前审核」开关决定。
    xhs_comment_review_before_publish: bool = False
    # 抖音发评论用有头浏览器(弹真实窗口):抖音对无头写操作常降级/拦截,有头更稳,
    # 且能让你手动过验证码;量大嫌弹窗可设 false 试无头。
    comment_browser_headed: bool = True
    # ── 本账号写操作基础限制(取关/回关/私信,默认0=不限,需要限制时在「风控中心 → 风控规则」统一开启)──
    action_daily_cap_per_account: int = 0    # 每账号每日写操作总上限(跨所有动作),0=不限
    action_hourly_cap_per_account: int = 0   # 每账号每小时写操作上限,0=不限
    action_min_gap_seconds: int = 0          # 同账号两次写操作全局最小间隔(秒),0=不限
    # ── 活跃时段(夜间静默与人类作息节律,默认关闭,按需在「风控中心 → 风控规则」开启)──
    quiet_hours_enabled: bool = False        # 夜间静默总开关(默认关闭)
    quiet_hours_include_reads: bool = False  # 夜间静默期间是否同步休眠后台监控/评论采集/登录态体检(默认关闭)
    quiet_hours_wake_jitter_minutes: int = 0  # 每账号每日独立苏醒/入睡随机偏移上限(0-120 分钟,0=关闭)
    active_hours_start: int = 8              # 活跃起点小时(含),0-23
    active_hours_end: int = 24               # 活跃止点小时(不含);可 >24 表示跨零点(如 25=次日 1 点)
    verify_proxy_region: bool = True         # 体检时探测代理出口国家,与账号时区不一致则告警
    # ── 代理防关联提醒策略（默认仅提醒不强拦，允许本机直连与多号共用代理）──
    strict_proxy_required: bool = False      # 兼容保留字段；已改为非阻断式风险提醒，不再强制拦截本机直连
    forbid_same_platform_shared_proxy: bool = False  # 兼容保留字段；已改为非阻断式风险提醒，不再强制拦截一号多绑
    # 新建 native 账号的写操作环境门禁(默认关闭，按需在「风控中心 → 风控规则 → 高级与维护」开启)。
    native_write_gate_enabled: bool = False
    native_write_require_system_chrome: bool = True
    native_write_require_verified_proxy: bool = True
    native_write_proxy_max_age_seconds: int = 86400
    browser_exit_probe_url: str = "https://ipinfo.io/json"
    # ── 本账号作品健康监控(盯自己作品的流量/0播/违规,发现异常推送通知)──
    # 默认关闭；启用后需定期同步本账号作品，资源开销较高。
    work_health_enabled: bool = False         # 作品健康监控总开关
    work_health_interval_seconds: int = 3600  # 每个账号多久体检一次自己作品
    work_health_zero_play_hours: float = 6.0  # 作品发布满 N 小时仍 0 播 -> 预警(限流信号)
    work_health_recent_days: int = 7          # 只体检最近 N 天内发布的作品
    work_health_stat_snapshots: bool = True   # 顺带记录账号粉丝/作品数每日快照(供「数据」趋势视图)


@dataclass
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8000


@dataclass
class LoggingConfig:
    level: str = "info"                     # info | debug | warning
    dir: str = "./logs"                     # 日志目录(可用 CREATORHUB_LOG_DIR 覆盖)
    max_bytes: int = 5 * 1024 * 1024        # app.log 单文件体积上限(默认 5 MB)
    backup_count: int = 4                   # app.log 滚动备份数量
    error_max_bytes: int = 2 * 1024 * 1024  # error.log 单文件体积上限(默认 2 MB)
    error_backup_count: int = 3             # error.log 滚动备份数量
    slow_request_ms: int = 3000             # 慢请求告警阈值(毫秒,0=关闭)
    log_mutations: bool = True              # 记录写请求(POST/PUT/PATCH/DELETE)轨迹,高频轮询默认静默


@dataclass
class RiskControlConfig:
    """Unified cross-feature risk control rules (baseline protections enabled by default)."""
    # 总开关默认开启基线防护（冷却/节拍/同出口串行/随机错峰），写额度硬上限保持按需勾选
    enabled: bool = True
    # custom=所见即所得（输入值直接生效）；conservative 保留用于兼容旧配置文件
    mode: str = "custom"
    # 分模块独立开关（默认开启非侵入式基础防护，用户可在「风控中心」随时调整）
    cooldown_enabled: bool = True         # 异常自动冷却与渐进恢复
    write_limits_enabled: bool = False    # 写操作间隔与每小时/每日额度保护（按需开启）
    pacing_enabled: bool = True           # 读写防抖与连续操作自动休息
    network_guard_enabled: bool = True    # 同网络出口串行与多号熔断保护
    jitter_enabled: bool = True           # 自动任务随机错峰（扫描/评论/私信/首跑/重试）
    # 以下参数仅在对应模块开启时生效
    network_group_concurrency: int = 1
    read_light_gap_seconds: int = 8
    read_heavy_gap_seconds: int = 20
    shared_write_gap_seconds: int = 180
    comment_min_gap_seconds: int = 300
    comment_hourly_cap: int = 6
    comment_daily_cap: int = 20
    social_min_gap_seconds: int = 480
    social_hourly_cap: int = 4
    social_daily_cap: int = 15
    dm_min_gap_seconds: int = 480
    dm_hourly_cap: int = 4
    dm_daily_cap: int = 15
    publish_min_gap_seconds: int = 3600
    publish_hourly_cap: int = 2
    publish_daily_cap: int = 5
    combined_action_hourly_cap: int = 6
    combined_action_daily_cap: int = 20
    cooldown_steps_seconds: List[int] = field(
        default_factory=lambda: [1800, 7200, 21600, 86400])
    recovery_successes: int = 3
    recovery_probe_gap_seconds: int = 600
    event_retention_days: int = 30
    # 同一网络出口下多个 native 账号在短时间内同时命中平台风险时，
    # 暂停该出口下所有 native 账号的写操作（仅在 network_guard_enabled=True 时生效）。
    network_group_risk_accounts: int = 2
    network_group_risk_window_seconds: int = 900
    network_group_cooldown_seconds: int = 7200
    # 账号级操作节奏与连续操作休息（仅在 pacing_enabled=True 时生效）。
    operation_gap_min_seconds: int = 3
    operation_gap_max_seconds: int = 8
    session_operation_limit: int = 15
    session_rest_min_seconds: int = 90
    session_rest_max_seconds: int = 210
    network_retry_jitter_seconds: int = 30  # 网络失败退避额外随机等待上限（仅 jitter_enabled=True 时生效）
    platform_rules_json: str = "{}"          # 可选覆盖 risk.py 内置 8 平台节奏表；不写密钥


def _default_vault_root() -> str:
    override = os.environ.get("WANGPO_VAULT_ROOT")
    if override:
        return str(Path(override).expanduser().resolve())
    local = Path("/Users/zone/.local/share/wangpo-autopilot/wangpo-vault")
    if local.exists():
        return str(local.resolve())
    return str(Path("/Users/zone/Documents/CGK混打/wangpo-vault").resolve())


@dataclass
class Config:
    server: ServerConfig = field(default_factory=ServerConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)
    engine: EngineConfig = field(default_factory=EngineConfig)
    risk_control: RiskControlConfig = field(default_factory=RiskControlConfig)
    db_path: str = "./data/creatorhub.db"
    vault_root: str = field(default_factory=_default_vault_root)
    proxies: List[str] = field(default_factory=list)  # 代理池;建号时一号一代理 sticky 分配


def load_config(path: str | None = None) -> Config:
    path = path or os.environ.get("CREATORHUB_CONFIG_PATH") \
        or os.environ.get("DY_CONFIG_PATH", "config.yaml")
    cfg = Config()
    p = Path(path)
    if p.exists():
        raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        s = raw.get("server", {})
        cfg.server = ServerConfig(**{k: s[k] for k in ("host", "port") if k in s})
        e = raw.get("engine", {})
        cfg.engine = EngineConfig(**{k: v for k, v in e.items()
                                     if k in EngineConfig.__dataclass_fields__})
        if cfg.engine.xhs_browser_mode == "playwright":
            cfg.engine.xhs_browser_mode = "patchright"
        xhs_read_mode = str(
            cfg.engine.xhs_read_mode or "api").strip().lower()
        cfg.engine.xhs_read_mode = (
            xhs_read_mode if xhs_read_mode in {"browser", "api"}
            else "api")
        for pub_name in ("xhs_publish_mode", "rednote_publish_mode"):
            pub_val = str(getattr(cfg.engine, pub_name, "browser") or "browser").strip().lower()
            setattr(cfg.engine, pub_name, pub_val if pub_val in {"browser", "api"} else "browser")
        tiktok_read_mode = str(
            cfg.engine.tiktok_read_mode or "native").strip().lower()
        cfg.engine.tiktok_read_mode = (
            tiktok_read_mode
            if tiktok_read_mode in {"auto", "native", "browser"}
            else "native")
        channels_read_mode = str(
            cfg.engine.channels_read_mode or "auto").strip().lower()
        cfg.engine.channels_read_mode = (
            channels_read_mode
            if channels_read_mode in {"auto", "protocol", "browser"}
            else "auto")
        proxy_port = int(cfg.engine.channels_proxy_port or 2023)
        cfg.engine.channels_proxy_port = proxy_port if 1024 <= proxy_port <= 65535 else 2023
        for name, default in (
                ("rednote_read_mode", "hybrid"),
                ("bilibili_read_mode", "hybrid"),
                ("bilibili_write_mode", "hybrid"),
                ("douyin_read_mode", "hybrid"),
                ("douyin_profile_mode", "hybrid"),
                ("douyin_followers_mode", "hybrid"),
                ("douyin_dm_sync_mode", "hybrid"),
                ("douyin_creator_danmaku_mode", "hybrid"),
                ("bilibili_read_mode", "hybrid"),
                ("bilibili_write_mode", "hybrid"),
                ("instagram_read_mode", "hybrid"),
                ("instagram_write_mode", "hybrid"),
                ("twitter_read_mode", "hybrid"),
                ("facebook_read_mode", "hybrid"),
                ("youtube_read_mode", "hybrid")):
            mode = str(getattr(cfg.engine, name, default) or default).strip().lower()
            setattr(cfg.engine, name, mode if mode in {"hybrid", "api", "browser"}
                    else default)
        for name, default in (
                ("douyin_publish_mode", "browser"),
                ("douyin_write_mode", "browser")):
            mode = str(getattr(cfg.engine, name, default) or default).strip().lower()
            setattr(cfg.engine, name, mode if mode in {"hybrid", "api", "browser"}
                    else default)
        cfg.engine.douyin_open_cli_enabled = bool(cfg.engine.douyin_open_cli_enabled)
        cfg.engine.douyin_open_cli_path = str(cfg.engine.douyin_open_cli_path or "").strip()
        cfg.engine.douyin_open_cli_timeout_seconds = max(
            15, min(600, int(cfg.engine.douyin_open_cli_timeout_seconds or 120)))
        cfg.engine.publish_upload_timeout_seconds = max(
            120, min(3600, int(cfg.engine.publish_upload_timeout_seconds or 900)))
        cfg.engine.xhs_keyword_gap_seconds = max(
            0.0, float(cfg.engine.xhs_keyword_gap_seconds))
        cfg.engine.xhs_item_gap_seconds = max(
            0.0, float(cfg.engine.xhs_item_gap_seconds))
        cfg.engine.xhs_request_jitter = min(
            1.0, max(0.0, float(cfg.engine.xhs_request_jitter)))
        cfg.engine.xhs_dm_poll_interval_seconds = max(
            30, int(cfg.engine.xhs_dm_poll_interval_seconds))
        cfg.engine.xhs_dm_realtime_debounce_seconds = min(
            10.0, max(0.3, float(cfg.engine.xhs_dm_realtime_debounce_seconds)))
        cfg.engine.xhs_dm_fallback_interval_seconds = max(
            120, int(cfg.engine.xhs_dm_fallback_interval_seconds))
        cfg.engine.xhs_dm_max_conversations_per_poll = max(
            1, min(10, int(cfg.engine.xhs_dm_max_conversations_per_poll)))
        cfg.engine.xhs_dm_poll_jitter = min(
            1.0, max(0.0, float(cfg.engine.xhs_dm_poll_jitter)))
        for name in ("scan_jitter", "comment_jitter"):
            value = float(getattr(cfg.engine, name))
            setattr(cfg.engine, name, min(1.0, max(0.0, value)) if math.isfinite(value) else 0.0)
        cfg.engine.collection_concurrency = max(
            1, min(8, int(cfg.engine.collection_concurrency or 2)))
        cfg.engine.initial_scan_spread_seconds = max(
            0, min(600, int(cfg.engine.initial_scan_spread_seconds)))
        cfg.engine.quiet_hours_wake_jitter_minutes = max(
            0, min(120, int(cfg.engine.quiet_hours_wake_jitter_minutes)))
        cfg.engine.shipinhao_keepalive_interval_seconds = max(
            0, min(86400, int(cfg.engine.shipinhao_keepalive_interval_seconds or 0)))
        cfg.engine.xhs_keepalive_interval_seconds = max(
            0, min(86400, int(cfg.engine.xhs_keepalive_interval_seconds or 0)))
        cfg.engine.xhs_publish_role_force_browser = bool(
            cfg.engine.xhs_publish_role_force_browser)
        cfg.engine.twitter_keepalive_interval_seconds = max(
            0, min(86400, int(cfg.engine.twitter_keepalive_interval_seconds or 0)))
        cfg.engine.twitter_publish_role_force_browser = bool(
            cfg.engine.twitter_publish_role_force_browser)
        cfg.engine.browser_force_headed = bool(cfg.engine.browser_force_headed)
        cfg.engine.browser_session_idle_seconds = max(
            0, int(cfg.engine.browser_session_idle_seconds))
        if cfg.engine.xhs_cdp_idle_seconds is not None:
            cfg.engine.xhs_cdp_idle_seconds = max(
                0, int(cfg.engine.xhs_cdp_idle_seconds))
        backend = str(cfg.engine.browser_backend or "local").strip().lower()
        cfg.engine.browser_backend = (
            backend if backend in {"local", "fingerprint_chromium"}
            else "local"
        )
        fingerprint_platform = str(
            cfg.engine.fingerprint_chromium_platform or "auto"
        ).strip().lower()
        cfg.engine.fingerprint_chromium_platform = (
            fingerprint_platform
            if fingerprint_platform in {"auto", "windows", "linux", "macos"}
            else "auto"
        )
        risk = raw.get("risk_control", {}) or {}
        risk_values = {
            k: v for k, v in risk.items()
            if k in RiskControlConfig.__dataclass_fields__
        }
        mode = str(risk_values.get("mode", "custom") or "").strip().lower()
        risk_values["mode"] = (
            mode if mode in {"conservative", "custom"} else "custom")
        module_keys = (
            "cooldown_enabled", "write_limits_enabled", "pacing_enabled",
            "network_guard_enabled", "jitter_enabled",
        )
        if risk_values.get("enabled") is True and not any(k in risk_values for k in module_keys):
            risk_values["cooldown_enabled"] = True
            risk_values["write_limits_enabled"] = True
            risk_values["pacing_enabled"] = True
            risk_values["network_guard_enabled"] = True
            risk_values["jitter_enabled"] = any((
                cfg.engine.scan_jitter > 0,
                cfg.engine.comment_jitter > 0,
                cfg.engine.xhs_dm_poll_jitter > 0,
                cfg.engine.initial_scan_spread_seconds > 0,
            ))
        cfg.risk_control = RiskControlConfig(**risk_values)
        log_raw = raw.get("logging", {}) or {}
        if isinstance(log_raw, dict):
            log_values = {
                k: v for k, v in log_raw.items()
                if k in LoggingConfig.__dataclass_fields__
            }
            cfg.logging = LoggingConfig(**log_values)
        cfg.db_path = (raw.get("storage", {}) or {}).get("db_path", cfg.db_path)
        px = raw.get("proxies") or []
        cfg.proxies = [str(p).strip() for p in px if str(p).strip()]
    env_log_dir = os.environ.get("CREATORHUB_LOG_DIR", "").strip()
    if env_log_dir:
        cfg.logging.dir = env_log_dir
    env_log_level = os.environ.get("CREATORHUB_LOG_LEVEL", "").strip().lower()
    raw_level = env_log_level or str(cfg.logging.level or "info").strip().lower()
    cfg.logging.level = raw_level if raw_level in {"debug", "info", "warning", "error"} else "info"
    cfg.logging.max_bytes = max(512 * 1024, min(50 * 1024 * 1024, int(cfg.logging.max_bytes or 5 * 1024 * 1024)))
    cfg.logging.backup_count = max(1, min(10, int(cfg.logging.backup_count or 4)))
    cfg.logging.error_max_bytes = max(256 * 1024, min(20 * 1024 * 1024, int(cfg.logging.error_max_bytes or 2 * 1024 * 1024)))
    cfg.logging.error_backup_count = max(1, min(10, int(cfg.logging.error_backup_count or 3)))
    cfg.logging.slow_request_ms = max(0, min(60000, int(cfg.logging.slow_request_ms or 0)))
    cfg.logging.log_mutations = bool(cfg.logging.log_mutations)
    if not cfg.engine.channels_cdp_endpoint:
        cfg.engine.channels_cdp_endpoint = os.environ.get(
            "CREATORHUB_CHANNELS_CDP_ENDPOINT", ""
        ).strip()
    if not cfg.engine.channels_cdp_endpoint_file:
        cfg.engine.channels_cdp_endpoint_file = os.environ.get(
            "CREATORHUB_CHANNELS_CDP_ENDPOINT_FILE", ""
        ).strip()
    Path(cfg.engine.media_dir).mkdir(parents=True, exist_ok=True)
    Path(cfg.engine.profiles_dir).mkdir(parents=True, exist_ok=True)
    Path(cfg.db_path).parent.mkdir(parents=True, exist_ok=True)
    return cfg
