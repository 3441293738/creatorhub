(function () {
  "use strict";

  let demoDiagLevel = "info";
  const demoGeneralSettings = { download_dir: "", video_quality: "highest", download_cover: true };
  const DEMO_DEFAULT_DOWNLOAD_DIR = "D:\\CreatorHub\\data\\media";
  const DEMO_PUBLISH_VISIBILITIES = {
    youtube: ["public", "unlisted", "private"],
    xhs: ["public", "private"],
    rednote: ["public", "private"],
    bilibili: ["public", "private"],
    douyin: ["public", "friends", "private"],
    kuaishou: ["public", "friends", "private"],
    tiktok: ["public", "friends", "private"],
    facebook: ["public", "friends", "private"],
    twitter: ["public"],
    instagram: ["public"],
    shipinhao: ["public"],
  };
  function demoDownloadDirInfo(rawDir) {
    const cleaned = String(rawDir || "").trim().replace(/^["'`“‘]+|["'`”’]+$/g, "").trim();
    const isCustom = Boolean(cleaned) && cleaned !== "./data/media" && cleaned !== "data/media" && cleaned !== DEMO_DEFAULT_DOWNLOAD_DIR;
    const effective = isCustom ? cleaned : DEMO_DEFAULT_DOWNLOAD_DIR;
    const isUnc = /^\\\\/.test(cleaned);
    const isRelative = isCustom && !(/^[A-Za-z]:[\\/]/.test(cleaned) || cleaned.startsWith("/") || cleaned.startsWith("~") || isUnc);
    const sep = effective.includes("\\") ? "\\" : "/";
    const join = (...parts) => [effective.replace(/[\\/]+$/, ""), ...parts].join(sep);
    return {
      ok: true,
      configured_dir: isCustom ? effective : "",
      cleaned_dir: cleaned,
      effective_dir: effective,
      default_dir: DEMO_DEFAULT_DOWNLOAD_DIR,
      is_custom: isCustom,
      is_relative: isRelative,
      is_unc: isUnc,
      exists: !isCustom,
      will_create: isCustom,
      writable: true,
      free_bytes: 186 * 1024 * 1024 * 1024,
      total_bytes: 512 * 1024 * 1024 * 1024,
      free_label: "186 GB",
      notices: [],
      warning: isUnc
        ? "检测到局域网共享路径（UNC），建议映射为本地盘符以确保全模块稳定兼容"
        : (isRelative ? "检测到相对路径；如需保存到外部文件夹或移动硬盘，请使用完整路径" : ""),
      error: "",
      subdirs: [
        { module: "主页作品监控", pattern: join("<作者昵称>") },
        { module: "通用链接下载", pattern: join("share") },
        { module: "关键词采集", pattern: join("keyword-collections") },
        { module: "推荐流采集", pattern: join("feed_works", "<平台>") },
      ],
      picker_supported: false,
    };
  }
  const demoRemixVoices = {
    provider: "siliconflow",
    provider_label: "硅基流动 FishAudio",
    model: "FunAudioLLM/CosyVoice2-0.5B",
    tts_enabled: true,
    tts_ready: true,
    default_voice: "alex",
    default_voice_label: "沉稳男声 · Alex",
    custom_voices: [
      { id: "demo_voice_1", name: "品牌主播声线（示例复刻）", voice_uri: "speech:demo-brand-host:001", provider: "siliconflow", kind: "custom", compatible: true, created_at: "2026-12-12T10:00:00Z" },
    ],
    preset_voices: [
      { value: "alex", label: "沉稳男声 · Alex" },
      { value: "anna", label: "知性女声 · Anna" },
      { value: "bella", label: "活力女声 · Bella" },
      { value: "benjamin", label: "磁性解说 · Benjamin" },
    ],
    items: [
      { id: "demo_voice_1", name: "品牌主播声线（示例复刻）", voice_uri: "speech:demo-brand-host:001", provider: "siliconflow", kind: "custom", compatible: true, created_at: "2026-12-12T10:00:00Z" },
      { id: "alex", name: "沉稳男声 · Alex", voice_uri: "alex", provider: "siliconflow", kind: "preset", compatible: true, created_at: "" },
      { id: "anna", name: "知性女声 · Anna", voice_uri: "anna", provider: "siliconflow", kind: "preset", compatible: true, created_at: "" },
      { id: "bella", name: "活力女声 · Bella", voice_uri: "bella", provider: "siliconflow", kind: "preset", compatible: true, created_at: "" },
      { id: "benjamin", name: "磁性解说 · Benjamin", voice_uri: "benjamin", provider: "siliconflow", kind: "preset", compatible: true, created_at: "" },
    ],
  };
  const demoAdsPower = { api_url: "http://127.0.0.1:50325", api_key_set: false, close_on_idle: true, referral_url: "https://www.adspower.net/share/creatorhub" };
  const demoDeletedMediaUids = new Set();
  const realFetch = window.fetch.bind(window);
  const now = Math.floor(Date.now() / 1000);
  const iso = (secondsAgo) => new Date(Date.now() - secondsAgo * 1000).toISOString().replace(/Z$/, "");
  const engineDefaults = {
    worker_pool_size: 2, scan_concurrency: 2, collection_concurrency: 2, active_accounts: 3, max_live_contexts: 6,
    resident_browser_sessions: true, browser_session_idle_seconds: 1800, browser_force_headed: false,
    xhs_read_mode: "hybrid", xhs_publish_role_force_browser: true, rednote_read_mode: "hybrid", douyin_read_mode: "hybrid", douyin_write_mode: "browser",
    tiktok_read_mode: "native", channels_read_mode: "auto",
    bilibili_read_mode: "hybrid", bilibili_write_mode: "hybrid",
    instagram_read_mode: "hybrid", instagram_write_mode: "hybrid",
    twitter_read_mode: "hybrid", twitter_write_mode: "browser",
    facebook_read_mode: "hybrid", facebook_write_mode: "browser",
    youtube_read_mode: "hybrid", youtube_write_mode: "browser",
    douyin_profile_mode: "hybrid", douyin_followers_mode: "hybrid",
    douyin_dm_sync_mode: "hybrid", douyin_creator_danmaku_mode: "hybrid",
    douyin_publish_mode: "browser",
    douyin_keyword_gap_seconds: 8, xhs_keyword_gap_seconds: 10,
    block_media_resources: false, route_download_via_proxy: true, comment_browser_headed: true,
    monitor_initial_backfill_count: 0, comment_recent_works: 5,
    comment_recent_days: 7, comment_max_scrolls: 6,
    danmaku_recent_works: 5, danmaku_recent_days: 7, danmaku_max_scrolls: 6,
    request_timeout_seconds: 20,
    download_timeout_seconds: 120, publish_upload_timeout_seconds: 900, xhs_item_gap_seconds: 2.5, xhs_request_jitter: .35,
    xhs_publish_mode: "browser", rednote_publish_mode: "browser", xhs_comment_write_mode: "browser", xhs_comment_review_before_publish: false,
    work_health_enabled: false, work_health_interval_seconds: 3600, work_health_zero_play_hours: 6,
    work_health_recent_days: 7, work_health_stat_snapshots: true,
    scan_interval_seconds: 300, idle_keepalive_hours: 6,
    keepalive_cookie_sync_enabled: true, bilibili_auto_cookie_refresh: true,
    shipinhao_keepalive_interval_seconds: 900, xhs_keepalive_interval_seconds: 14400, twitter_keepalive_interval_seconds: 14400, keepalive_notify_on_invalid: true,
    danmaku_probe_step_seconds: 1, danmaku_max_probe_points: 120,
    danmaku_max_records_per_scan: 1000, danmaku_max_records_total: 0,
    xhs_dm_monitor_enabled: false, xhs_dm_poll_interval_seconds: 120,
    xhs_dm_realtime_enabled: true, xhs_dm_realtime_debounce_seconds: 1.5,
    xhs_dm_fallback_interval_seconds: 600, xhs_dm_max_conversations_per_poll: 2,
    xhs_dm_auto_reply_enabled: false,
    comment_daily_cap_per_account: 0, comment_min_gap_seconds: 0,
    comment_hourly_cap_per_account: 0,
    action_daily_cap_per_account: 0, action_hourly_cap_per_account: 0,
    action_min_gap_seconds: 0, verify_proxy_region: true,
    strict_proxy_required: false, forbid_same_platform_shared_proxy: false,
    quiet_hours_enabled: false, quiet_hours_include_reads: false, quiet_hours_wake_jitter_minutes: 0,
    native_write_gate_enabled: false, native_write_require_system_chrome: true,
    native_write_require_verified_proxy: true, native_write_proxy_max_age_seconds: 86400,
  };
  const engineValues = { ...engineDefaults };
  const demoAiPresets = [
    { id: "natural_cn", name: "自然口语互动", description: "简短真诚、像真实网友或创作者日常互动，无营销腔和 AI 味。", style_prompt: "语气自然真诚、像真人日常随手打字，不要书面语、不要官腔、不要推销感。", max_chars: 45, temperature: 0.85, language_mode: "auto", builtin: true },
    { id: "friendly_cs", name: "亲切客服答疑", description: "适合回复自己作品下的提问、咨询、求攻略类评论，礼貌高效。", style_prompt: "以作品作者身份亲切回复粉丝，先回应对方具体问题或夸奖，表达感谢。", max_chars: 75, temperature: 0.7, language_mode: "auto", builtin: true },
    { id: "xhs_seeding", name: "小红书种草共鸣", description: "轻松有网感、强调情绪共鸣与体验分享，适配小红书社区氛围。", style_prompt: "贴合小红书社区的轻松真实分享风格，多从个人感受或共鸣点切入。", max_chars: 55, temperature: 0.9, language_mode: "zh", builtin: true },
    { id: "bili_humor", name: "B站轻松玩梗", description: "适合 B 站评论区互动，接地气、简洁带一点轻松幽默。", style_prompt: "贴近 B 站评论区接地气、轻松友好的互动感，结合作品或评论内容简短接话。", max_chars: 55, temperature: 0.9, language_mode: "zh", builtin: true },
    { id: "global_social", name: "海外社媒自然互动", description: "适合 Instagram / X / Facebook / YouTube，自动跟随原文语种写出地道简短互动。", style_prompt: "Write a concise, genuine, conversational social-media comment or reply.", max_chars: 120, temperature: 0.85, language_mode: "auto", builtin: true },
  ];
  const demoAiChannels = {
    active_channel_id: "default",
    channels: [{
      id: "default", display_name: "示例默认渠道", provider: "openai_compatible",
      base_url: "", model: "", models: [], enabled: false, api_key_set: false, configured: false, is_active: true,
    }],
  };
  const demoAiConfig = {
    enabled: false, source: "channel", channel_id: "", model_override: "",
    provider: "openai_compatible", base_url: "", api_path_mode: "auto", model: "",
    output_token_parameter: "max_tokens", temperature: 0.85, max_output_tokens: 256,
    timeout_seconds: 25, max_chars: 60, language_mode: "auto", disable_thinking: true,
    proxy_mode: "direct", proxy_url: "", default_preset_id: "natural_cn",
    custom_prompt: "", custom_presets: [], api_key_set: false, presets: demoAiPresets,
    resolved: { ready: false, source: "channel", label: "示例默认渠道 · 未选模型", provider: "openai_compatible", model: "", channel_id: "default", channel_name: "示例默认渠道", following_active: true, reason: "在线演示不连接模型，请在本地配置共享渠道后启用" },
  };
  const demoTranscriptPresets = [
    { id: "raw_verbatim", name: "纯原文逐字稿（不改写）", description: "跳过 AI 改写与精简，100% 保留原始语音转写 / 原生字幕原话（0 大模型改写成本）。", output_kind: "raw_verbatim", system_prompt: "", builtin: true },
    { id: "clean_copy", name: "口播精校纯文案", description: "严格保留完整原话与全部细节，仅补全标点、自然分段并修正语音同音错别字，不删减不缩写。", output_kind: "clean_copy", system_prompt: "", builtin: true },
    { id: "viral_breakdown", name: "爆款结构拆解", description: "完整保留口播原稿，同时深度拆解黄金前 3 秒钩子、核心痛点爽点、情绪节奏推进、转化话术及评论区关注点。", output_kind: "viral_breakdown", system_prompt: "", builtin: true },
    { id: "storyboard_script", name: "分镜逐字脚本表", description: "结合时间轴分段与画面信息，还原可直接用于拍摄复刻的「时间段 / 画面要点 / 口播台词 / 剪辑建议」脚本表。", output_kind: "storyboard_script", system_prompt: "", builtin: true },
    { id: "cross_platform_rewrite", name: "跨平台二创改写", description: "提炼原作品核心观点与高光信息，去重重构为可直接用于矩阵发布的「吸睛标题 + 结构化正文 + 推荐话题标签」。", output_kind: "cross_platform_rewrite", system_prompt: "", builtin: true },
  ];
  const demoTranscriptSettings = {
    asr_mode: "openai_whisper", asr_source: "custom", asr_channel_id: "",
    asr_base_url: "", asr_api_path_mode: "auto", asr_model: "FunAudioLLM/SenseVoiceSmall",
    asr_language: "", asr_prompt: "", asr_timeout_seconds: 120, asr_concurrency: 2,
    llm_enabled: true, llm_source: "channel", llm_channel_id: "", llm_model_override: "",
    llm_provider: "openai_compatible", llm_base_url: "", llm_api_path_mode: "auto",
    llm_model: "", llm_output_token_parameter: "max_tokens",
    vision_enabled: true, vision_channel_id: "", vision_model: "",
    temperature: 0.35, max_output_tokens: 3072, llm_timeout_seconds: 90,
    proxy_mode: "direct", proxy_url: "", default_preset_id: "clean_copy",
    custom_prompt: "", custom_presets: [], include_comments: true,
    auto_sidecar_md: true, auto_sidecar_srt: true, sidecar_dir: "", max_concurrent_jobs: 2,
    asr_api_key_set: false, llm_api_key_set: false,
    presets: demoTranscriptPresets, ffmpeg_ready: true, system_proxy_detected: "",
    ai_channels: demoAiChannels, auto_asr_candidate: null,
    resolved: {
      asr: { ready: false, mode: "smart_fallback", auto_reused: false, fallback_vision: true, vision_likely: false, label: "免额外配置（原生字幕 + 画面字幕视觉识别兜底）", model: "", reason: "在线演示模式不连接外部接口，请在本地配置后使用" },
      llm: { ready: false, enabled: true, source: "channel", label: "示例默认渠道 · 未选模型", provider: "openai_compatible", model: "", channel_id: "default", channel_name: "示例默认渠道", reason: "在线演示不连接模型，请在本地配置共享渠道后启用" },
    },
  };
  const demoRemixRecipes = [
    { id: "vertical_title_frame", name: "极简无框高质感", badge: "大众默认", description: "全屏通透画幅 + 无框渐变暗角大字标题 + 轻描边柔影字幕，去冗余贴纸与厚重方框，通吃全赛道。", requires_ai: false, requires_tts: false, target_aspect: "9:16", fit_mode: "blur_bg_card", timing_strategy: "original_keep", editing_style: "full_polish", audio_mode: "original_keep", header_enabled: true, header_theme: "clean_editorial", footer_enabled: false, subtitle_preset: "douyin_bold_yellow", bilingual_subtitles: false, erase_original_subtitles: "none", target_language: "zh", color_preset: "clean_vivid", director_prompt: "", builtin: true },
    { id: "clean_caption_reframe", name: "纯净全屏高光字幕", badge: "免API极速", description: "保留原片人声并标准化至 -14 LUFS 响度，无顶底栏遮挡，仅烧录极简精致动态字幕。", requires_ai: false, requires_tts: false, target_aspect: "9:16", fit_mode: "center_crop", timing_strategy: "original_keep", editing_style: "highlight_cut", audio_mode: "original_keep", header_enabled: false, header_theme: "clean_editorial", footer_enabled: false, subtitle_preset: "clean_white_outline", bilingual_subtitles: false, erase_original_subtitles: "none", target_language: "zh", color_preset: "clean_vivid", director_prompt: "", builtin: true },
    { id: "ai_narration_remix", name: "AI 解说口播重制", badge: "深度二创", description: "AI 导演重写去重口播稿与黄金钩子，无框质感排版 + 杂志级观点海报卡 + TTS 配音对轨与 BGM 闪避混音。", requires_ai: true, requires_tts: true, target_aspect: "9:16", fit_mode: "blur_bg_card", timing_strategy: "match_narration", editing_style: "deep_mashup", audio_mode: "tts_replace", header_enabled: true, header_theme: "clean_editorial", footer_enabled: false, subtitle_preset: "douyin_bold_yellow", bilingual_subtitles: false, erase_original_subtitles: "none", target_language: "zh", color_preset: "clean_vivid", director_prompt: "", builtin: true },
    { id: "global_dubbing", name: "11平台出海译制", badge: "TikTok/Shorts", description: "按原镜头时长等长译制外语口播，外语配音对轨原画面并烧录双语电影感字幕。", requires_ai: true, requires_tts: true, target_aspect: "9:16", fit_mode: "blur_bg_card", timing_strategy: "match_visual", editing_style: "full_polish", audio_mode: "tts_replace", header_enabled: true, header_theme: "cyber_cyan", footer_enabled: false, subtitle_preset: "bilingual_cinema", bilingual_subtitles: true, erase_original_subtitles: "none", target_language: "en", color_preset: "clean_vivid", director_prompt: "", builtin: true },
  ];
  const demoBrandKits = [
    { id: "default", name: "原片白金（大众默认）", description: "纯净无框大字 + 柔和暗角 + 极简琥珀点缀，适合绝大多数干货、Vlog 与口播。", header_theme: "clean_editorial", subtitle_preset: "douyin_bold_yellow", bg_color: "#141413", primary_color: "#FAFAF8", highlight_color: "#ECC268", default_footer_text: "", builtin: true },
    { id: "crimson_viral", name: "朱砂燃点（爆款观点）", description: "低饱和漆红小徽标 + 宣纸白无框大字，告别廉价荧光粉，适合测评、避坑与热点拆解。", header_theme: "crimson_pop", subtitle_preset: "douyin_bold_yellow", bg_color: "#171314", primary_color: "#FAF7F2", highlight_color: "#E57A66", default_footer_text: "", builtin: true },
  ];
  const demoMediaGenPresets = {
    volcengine_jimeng: {
      provider_type: "volcengine_jimeng", label: "即梦 AI 视觉官方 (AK/SK)", badge: "官方直连 · 720P/1080P",
      description: "火山引擎智能视觉即梦 AI 官方接口（AK/SK V4 签名），支持即梦 3.0 720P / 1080P / Pro 视频与生图。",
      default_base_url: "https://visual.volcengineapi.com", alt_base_urls: ["https://visual.volcengineapi.com"], auth_mode: "volc_v4",
      video_models: [
        { id: "jimeng_t2v_v30", label: "即梦 3.0 720P（最省 · 文生/图生自动适配）" },
        { id: "jimeng_t2v_v30_1080p", label: "即梦 3.0 1080P（高清）" },
        { id: "jimeng_ti2v_v30_pro", label: "即梦 3.0 Pro 1080P" },
      ],
      image_models: [{ id: "jimeng_t2i_v30", label: "即梦 3.0 文生图" }],
      resolutions: ["720P", "1080P"], durations: [5, 10], supports_audio: false, supports_last_frame: true, supports_multimodal_ref: false,
    },
    minimax_h3: {
      provider_type: "minimax_h3", label: "MiniMax 海螺视频 H3", badge: "音画同构 · 12素材参考",
      description: "MiniMax 官方海螺 H3（支持文生/首尾帧/多模态参考与原生音效）及 image-01 生图。",
      default_base_url: "https://api.minimaxi.com", alt_base_urls: ["https://api.minimaxi.com", "https://api.minimax.io"], auth_mode: "bearer",
      video_models: [
        { id: "MiniMax-H3", label: "MiniMax-H3（旗舰 · 768P/2K · 音画同构）" },
        { id: "MiniMax-H3-Highspeed", label: "MiniMax-H3-Highspeed（极速版）" },
      ],
      image_models: [{ id: "image-01", label: "MiniMax image-01" }],
      resolutions: ["768P", "2K", "1080P"], durations: [5, 6, 8, 10, 12, 15], supports_audio: true, supports_last_frame: true, supports_multimodal_ref: true,
    },
    volcengine_ark: {
      provider_type: "volcengine_ark", label: "即梦 / 火山方舟 Seedance", badge: "中文指令极强 · 音画同步",
      description: "字节火山方舟 Ark 官方接口（Seedance 2.5 / 2.0 视频与 Seedream 生图），支持首尾帧与多图参考。",
      default_base_url: "https://ark.cn-beijing.volces.com/api/v3", alt_base_urls: ["https://ark.cn-beijing.volces.com/api/v3"], auth_mode: "bearer",
      video_models: [
        { id: "doubao-seedance-2-0-260128", label: "Seedance 2.0（旗舰 · 支持音画同步）" },
        { id: "doubao-seedance-2-5-260628", label: "Seedance 2.5（长镜头升级版）" },
      ],
      image_models: [{ id: "doubao-seedream-4-5-251128", label: "Seedream 4.5" }],
      resolutions: ["720p", "1080p", "480p"], durations: [4, 5, 8, 10, 12, 15], supports_audio: true, supports_last_frame: true, supports_multimodal_ref: true,
    },
    kling: {
      provider_type: "kling", label: "可灵 Kling AI 官方", badge: "大片运镜 · 物理一致",
      description: "快手可灵官方开放平台（自动签发 HS256 JWT，也兼容单 Bearer 中转），擅长大运镜与首尾帧衔接。",
      default_base_url: "https://api-beijing.klingai.com", alt_base_urls: ["https://api-beijing.klingai.com", "https://api.klingai.com"], auth_mode: "ak_sk_jwt",
      video_models: [
        { id: "kling-v3", label: "Kling v3（最新旗舰 · 音画升级）" },
        { id: "kling-v2-6", label: "Kling v2.6（原生音效与高动态）" },
      ],
      image_models: [{ id: "kling-v2", label: "Kling Image v2" }],
      resolutions: ["pro", "std"], durations: [5, 10], supports_audio: true, supports_last_frame: true, supports_multimodal_ref: false,
    },
    openai_compatible: {
      provider_type: "openai_compatible", label: "聚合中转 / 兼容 API 网关", badge: "一 Key 通调全模型",
      description: "兼容 New-API / DMXAPI / AiHubMix / OpenAI Videos 等聚合中转网关。",
      default_base_url: "https://api.openai.com/v1", alt_base_urls: [], auth_mode: "bearer",
      video_models: [
        { id: "MiniMax-H3", label: "MiniMax-H3（中转）" },
        { id: "doubao-seedance-2-0-260128", label: "Seedance 2.0（即梦中转）" },
        { id: "kling-v3", label: "Kling v3（可灵中转）" },
      ],
      image_models: [{ id: "gpt-image-1", label: "gpt-image-1" }],
      resolutions: ["1080p", "720p", "2K"], durations: [4, 5, 6, 8, 10, 15], supports_audio: true, supports_last_frame: true, supports_multimodal_ref: true,
    },
  };
  const demoRemixSettings = {
    tts_enabled: false, tts_provider: "siliconflow", tts_source: "custom", tts_channel_id: "",
    tts_base_url: "https://api.siliconflow.cn/v1", tts_api_path_mode: "auto",
    tts_model: "FunAudioLLM/CosyVoice2-0.5B", tts_default_voice: "FunAudioLLM/CosyVoice2-0.5B:alex",
    tts_speed: 1.0, tts_app_id: "", tts_proxy_mode: "direct", tts_proxy_url: "",
    director_enabled: true, director_channel_id: "", director_model: "", vlm_channel_id: "", vlm_model: "",
    output_dir: "media/remix", cache_dir: "media/remix/.cache", hw_accel: "auto", jianying_drafts_dir: "",
    custom_recipes: [], brand_kits: [], custom_voices: [], bgm_library: [], broll_dirs: [],
    mediagen_channels: [], mediagen_presets: demoMediaGenPresets,
    mediagen_default_video_channel_id: "", mediagen_default_image_channel_id: "",
    tts_api_key_set: false, ffmpeg_ready: true, hw_encoders: ["h264_nvenc", "libx264"], selected_encoder: "h264_nvenc",
    system_proxy_detected: "", jianying_detected_dir: "",
    fonts: [{ name: "Microsoft YaHei", label: "微软雅黑（推荐）" }],
    recipes: demoRemixRecipes, all_brand_kits: demoBrandKits,
    safe_zones: {
      douyin: { label: "抖音", recommended_aspect: "9:16", top_pct: 0.1, bottom_pct: 0.22, right_pct: 0.15, max_duration_hint: "建议 15~90s（无硬限制）" },
      xhs: { label: "小红书", recommended_aspect: "3:4", top_pct: 0.09, bottom_pct: 0.18, right_pct: 0.12, max_duration_hint: "视频建议 ≤120s；图文 ≤9 张" },
      rednote: { label: "海外小红书 (Rednote)", recommended_aspect: "3:4", top_pct: 0.09, bottom_pct: 0.18, right_pct: 0.12, max_duration_hint: "视频建议 ≤120s；图文 ≤9 张" },
      shipinhao: { label: "视频号", recommended_aspect: "9:16", top_pct: 0.1, bottom_pct: 0.2, right_pct: 0.14, max_duration_hint: "建议 ≤120s" },
      kuaishou: { label: "快手", recommended_aspect: "9:16", top_pct: 0.1, bottom_pct: 0.22, right_pct: 0.15, max_duration_hint: "建议 ≤90s" },
      tiktok: { label: "TikTok", recommended_aspect: "9:16", top_pct: 0.11, bottom_pct: 0.24, right_pct: 0.16, max_duration_hint: "建议 15~60s" },
      youtube: { label: "YouTube Shorts / 视频", recommended_aspect: "9:16", top_pct: 0.1, bottom_pct: 0.22, right_pct: 0.15, max_duration_hint: "Shorts ≤60s（或 ≤180s）" },
      instagram: { label: "Instagram Reels", recommended_aspect: "9:16", top_pct: 0.12, bottom_pct: 0.24, right_pct: 0.15, max_duration_hint: "Reels ≤90s" },
      bilibili: { label: "哔哩哔哩", recommended_aspect: "16:9", top_pct: 0.06, bottom_pct: 0.1, right_pct: 0.06, max_duration_hint: "无硬限制" },
      twitter: { label: "X (Twitter)", recommended_aspect: "16:9", top_pct: 0.08, bottom_pct: 0.14, right_pct: 0.08, max_duration_hint: "常规 ≤140s" },
      facebook: { label: "Facebook", recommended_aspect: "9:16", top_pct: 0.08, bottom_pct: 0.14, right_pct: 0.08, max_duration_hint: "Reels ≤90s" },
      generic: { label: "通用画幅", recommended_aspect: "9:16", top_pct: 0.09, bottom_pct: 0.2, right_pct: 0.12, max_duration_hint: "建议 15~120s" },
    },
    ai_channels: demoAiChannels,
    transcript_tts_reusable: { available: false },
    resolved: {
      tts: { ready: false, credentials_ready: false, enabled: false, source: "custom", provider: "siliconflow", model: "FunAudioLLM/CosyVoice2-0.5B", voice: "FunAudioLLM/CosyVoice2-0.5B:alex", label: "免配音原声重制模式" },
      director: { ready: false, channel_name: "示例默认渠道", model: "" },
      mediagen: { ready: false, video_ready: false, image_ready: false, ready_count: 0, default_video_channel_id: "", default_image_channel_id: "", label: "未配置 AI 生视频渠道（支持即梦 / 可灵 / MiniMax H3 / 聚合中转）" },
      encoder: "h264_nvenc",
    },
  };
  let demoRemixCanvasGraph = null;
  function buildDemoRemixCanvasGraph() {
    if (demoRemixCanvasGraph) return demoRemixCanvasGraph;
    const scenes = demoRemixProject.spec.scenes || [];
    const nodes = [
      { id: "n_script", type: "script_hub", x: 40, y: 24, data: { title: demoRemixProject.title, aspect: "9:16", platform: "douyin", scenes_count: scenes.length, style_prompt: "电影级真实自然光影，主体清晰，画面干净无水印" } },
      { id: "n_asset_global", type: "asset_ref", x: 360, y: 24, data: { title: "全局主体 / 产品参考图", role: "image_ref", path: "", preview_url: "", note: "上传角色定妆图或产品图，拖线连到分镜可锁一致性" } },
    ];
    const edges = [];
    let prevId = "";
    scenes.forEach((sc, idx) => {
      const nid = `n_vid_${sc.id}`;
      nodes.push({
        id: nid, type: "video_gen", x: 40 + (idx % 3) * 320, y: 272 + Math.floor(idx / 3) * 304,
        data: {
          title: `#0${idx + 1} ${sc.label}`, scene_id: sc.id, narration: sc.narration.text,
          prompt: sc.visual.shot_guide || sc.narration.text, negative_prompt: "",
          channel_id: "", provider_type: "", model: "", aspect_ratio: "9:16", duration_sec: 5,
          resolution: "", generate_audio: false, ref_inputs: [], active_task_id: null,
          output_path: "", tail_frame_path: "", use_native_audio: false,
        },
      });
      if (prevId) edges.push({ id: `e_chain_${prevId}_${nid}`, source: prevId, sourcePort: "tail_frame", target: nid, targetPort: "first_frame" });
      edges.push({ id: `e_out_${nid}`, source: nid, sourcePort: "video", target: "n_compose", targetPort: "clips_in" });
      prevId = nid;
    });
    nodes.push({ id: "n_compose", type: "compose_out", x: 40 + Math.min(3, Math.max(1, scenes.length)) * 320, y: 272, data: { title: "合片输出", target_platform: "douyin", aspect: "9:16", note: "汇总连入镜头并回写二创工程渲染成片或导出剪映" } });
    demoRemixCanvasGraph = { version: 1, viewport: { x: 14, y: 24, zoom: 0.72 }, default_image_channel_id: "", default_image_model: "", nodes, edges };
    return demoRemixCanvasGraph;
  }
  const demoRemixAssets = [
    { id: 1, name: "女主 · 咖啡店日常穿搭", kind: "character", prompt_dna: "25岁东亚女性，齐肩深棕短发，米白色针织开衫，自然窗光电影感人像", voice_uri: "", notes: "示例角色资产（在线演示）", image_path: "", preview_url: "", created_at: iso(7200) + "Z", updated_at: iso(3600) + "Z" },
    { id: 2, name: "手冲极简咖啡壶", kind: "product", prompt_dna: "哑光黑鹅颈手冲壶，胡桃木手柄，桌面自然光微距产品特写", voice_uri: "", notes: "示例产品资产（在线演示）", image_path: "", preview_url: "", created_at: iso(5400) + "Z", updated_at: iso(3200) + "Z" },
  ];
  const demoNotificationEvents = [
    { key: "new_work", label: "主页新作品", desc: "主页监控发现新作品时提醒" },
    { key: "new_comment", label: "新评论提醒", desc: "评论监控捕获到新评论时提醒" },
    { key: "new_danmaku", label: "新弹幕提醒", desc: "弹幕监控捕获到新弹幕时提醒" },
    { key: "publish_ok", label: "发布成功 / 存草稿", desc: "发布完成或暂存平台草稿箱时提醒" },
    { key: "publish_fail", label: "发布失败 / 待确认", desc: "发布任务失败或结果需人工核对时告警" },
    { key: "account_invalid", label: "账号登录失效", desc: "检测到账号登录态失效时立即告警" },
    { key: "work_health", label: "作品异常 / 0播告警", desc: "检测到作品违规、限流或持续 0 播时告警" },
    { key: "work_growth", label: "作品增长预警", desc: "监控作品播放量、点赞量达到目标或增长激增时预警" },
  ];
  const demoNotificationChannels = [
    { id: 92, name: "飞书运营告警群（示例）", type: "feishu", enabled: true, events: ["account_invalid", "publish_fail", "publish_ok"], config: { webhook: "********", msg_type: "interactive", header_color: "auto", keyword: "CreatorHub" }, summary_tags: ["交互卡片", "关键词", "自动配色"], last_status: "ok", last_error: "", last_sent_at: iso(1800) + "Z", created_at: iso(86400) + "Z", updated_at: iso(1800) + "Z" },
    { id: 91, name: "演示 Bark 推送", type: "bark", enabled: true, events: ["*"], config: { key: "********", server: "https://api.day.app", group: "CreatorHub" }, summary_tags: ["分组: CreatorHub"], last_status: "ok", last_error: "", last_sent_at: iso(3600) + "Z", created_at: iso(172800) + "Z", updated_at: iso(3600) + "Z" },
  ];
  const demoNotificationHistory = [
    { id: 501, channel_id: 92, channel_name: "飞书运营告警群（示例）", channel_type: "feishu", event_type: "publish_ok", event_label: "发布成功 / 存草稿", title: "发布完成 · 抖音", body_preview: "示例账号 A 已完成作品发布（示例推送记录）", ok: true, detail: "飞书卡片发送成功", latency_ms: 186, created_at: iso(1800) + "Z" },
    { id: 500, channel_id: 91, channel_name: "演示 Bark 推送", channel_type: "bark", event_type: "new_work", event_label: "主页新作品", title: "发现新作品 · 小红书", body_preview: "城市生活研究所 发布了新笔记《周末城市漫游路线分享》", ok: true, detail: "success", latency_ms: 142, created_at: iso(3600) + "Z" },
  ];
  const demoWebhookEventsMeta = [
    { key: "account.operation", label: "账号执行日志", group: "账号与风控", desc: "账号操作记录、执行状态与风控信号" },
    { key: "account.invalid", label: "账号登录失效", group: "账号与风控", desc: "检测到账号登录态失效时触发" },
    { key: "publish.completed", label: "发布成功 / 存草稿", group: "发布与作品", desc: "作品发布完成或保存至平台草稿箱" },
    { key: "publish.failed", label: "发布失败 / 待核对", group: "发布与作品", desc: "发布失败或结果需人工核对" },
    { key: "work.health_alert", label: "作品异常 / 0播告警", group: "发布与作品", desc: "作品状态异常、违规或持续 0 播告警" },
    { key: "work.growth_alert", label: "作品增长预警", group: "发布与作品", desc: "作品播放量/点赞量达到设定阈值或出现增长激增" },
    { key: "monitor.new_work", label: "主页监控新作品", group: "监控采集", desc: "监控创作者主页发现新发布作品" },
    { key: "monitor.new_comment", label: "评论监控新评论", group: "监控采集", desc: "评论监控捕获到新评论" },
    { key: "monitor.new_danmaku", label: "弹幕监控新弹幕", group: "监控采集", desc: "弹幕监控捕获到新弹幕" },
  ];
  const demoWebhookSubscriptions = [
    { id: 1, name: "演示自动化中台 Webhook", url: "https://example.com/hooks/creatorhub", secret_configured: true, headers: { "X-Env": "********" }, headers_count: 1, timeout_seconds: 10, event_types: ["publish.completed", "account.invalid"], enabled: true, last_status: "delivered", last_status_code: 200, last_error: "", last_sent_at: iso(2400) + "Z", created_at: iso(86400) + "Z", updated_at: iso(2400) + "Z" },
  ];
  const demoWebhookEventLogs = [
    { id: 701, event_type: "publish.completed", event_label: "发布成功 / 存草稿", aggregate_type: "publish_task", aggregate_id: "51", payload: { platform: "douyin", title: "夏日城市漫游", status: "done" }, status: "delivered", attempts: 1, delivered_count: 1, last_error: "", created_at: iso(2400) + "Z", delivered_at: iso(2399) + "Z" },
  ];
  const demoGrowthMetricSpecs = [
    { key: "play_count", label: "播放量 / 浏览量", short: "播放", unit: "次" },
    { key: "like_count", label: "点赞量", short: "点赞", unit: "赞" },
    { key: "comment_count", label: "评论数", short: "评论", unit: "条" },
    { key: "collect_count", label: "收藏数", short: "收藏", unit: "次" },
    { key: "share_count", label: "分享 / 转发数", short: "分享", unit: "次" },
  ];
  const demoGrowthConditionSpecs = [
    { key: "total", label: "累计达到", desc: "指标累计总量达到或超过设定值" },
    { key: "window_delta", label: "滑动窗口新增达到", desc: "最近 N 分钟/小时内累计新增量达到设定值（不受调整采集频率影响）" },
    { key: "rate_per_hour", label: "每小时增速达到", desc: "按真实时间差折算的每小时平均新增速度达到设定值（不受改频影响）" },
    { key: "delta", label: "单次新增达到", desc: "相邻两次有效采集之间新增量达到设定值（跨超长断档自动跳过防误报）" },
  ];
  const demoGrowthCaps = {
    douyin: {
      account: { play_count: "partial", like_count: "supported", comment_count: "supported", collect_count: "supported", share_count: "supported", note: "抖音点赞/评论/收藏/分享稳定可用；开启官方 CLI 时自动补齐播放量。" },
      creator: { play_count: "unsupported", like_count: "supported", comment_count: "supported", collect_count: "supported", share_count: "supported", note: "抖音公开主页建议重点监控点赞、评论与收藏。" },
      work: { play_count: "partial", like_count: "supported", comment_count: "supported", collect_count: "supported", share_count: "supported", note: "单作品详情稳定返回互动指标。" },
    },
    bilibili: {
      account: { play_count: "supported", like_count: "supported", comment_count: "supported", collect_count: "supported", share_count: "supported", note: "B 站稿件稳定返回播放、点赞、评论、收藏与转发。" },
      creator: { play_count: "supported", like_count: "partial", comment_count: "supported", collect_count: "partial", share_count: "partial", can_enrich: true, enrich_note: "开启深度补全可拉取精确点赞/收藏/转发。", note: "UP 主空间列表含播放与评论，开启深度补全可补齐点赞收藏。" },
      work: { play_count: "supported", like_count: "supported", comment_count: "supported", collect_count: "supported", share_count: "supported", note: "B 站单稿件完整返回五维指标。" },
    },
    youtube: {
      account: { play_count: "supported", like_count: "partial", comment_count: "partial", collect_count: "unsupported", share_count: "unsupported", can_enrich: true, enrich_note: "开启深度补全可逐条拉取精确点赞与评论数。", note: "频道列表默认返回播放量，开启深度补全可补齐赞评。" },
      creator: { play_count: "supported", like_count: "partial", comment_count: "partial", collect_count: "unsupported", share_count: "unsupported", can_enrich: true, enrich_note: "开启深度补全可逐条拉取精确点赞与评论数。", note: "YouTube 频道列表默认含播放量。" },
      work: { play_count: "supported", like_count: "supported", comment_count: "supported", collect_count: "unsupported", share_count: "unsupported", note: "YouTube 单视频支持播放、点赞与评论追踪。" },
    },
  };
  const demoGrowthWatches = [
    {
      id: 901, platform: "douyin", platform_label: "抖音", scope_kind: "account",
      account_id: 1, account_name: "示例账号 A", account_status: "active",
      target_url: "", target_id_ref: "DEMO_ACC_1", author_unique_id: "demo_creator_a",
      title: "示例账号 A · 近期作品增长", display_title: "示例账号 A · 近期作品增长",
      avatar: "", alias: "", group_name: "核心运营组", tags: ["起量监控"],
      recent_works: 10, recent_days: 14, enrich_detail_metrics: false, enrich_detail_limit: 10,
      health_alert_enabled: true, zero_play_hours: 6.0, interval_seconds: 1800, enabled: true,
      notify_enabled: true, notify_channel_ids: [92],
      bound_channels: [{ id: 92, name: "飞书运营告警群（示例）", type: "feishu", enabled: true }],
      repeat_interval_seconds: 3600, alert_on_baseline: false, merge_notifications: true,
      tracked_work_count: 2, snapshot_count: 12, alert_count: 1,
      last_scan_at: iso(900) + "Z", last_success_at: iso(900) + "Z", next_auto_run_at: iso(-900) + "Z",
      last_error: "", consecutive_failures: 0, created_at: iso(86400) + "Z", updated_at: iso(900) + "Z",
      rules: [
        { id: 1, watch_id: 901, name: "起量点赞破万", metric: "like_count", condition_type: "total", threshold: 10000, window_minutes: 60, once_per_work: true, enabled: true, label: "点赞量累计达到 1万" },
        { id: 2, watch_id: 901, name: "1 小时激增预警", metric: "like_count", condition_type: "window_delta", threshold: 500, window_minutes: 60, once_per_work: false, enabled: true, label: "点赞量 1 小时内新增达到 500" },
      ],
      capabilities: demoGrowthCaps.douyin.account,
    },
    {
      id: 902, platform: "bilibili", platform_label: "哔哩哔哩", scope_kind: "creator",
      account_id: 5, account_name: "B站示例号", account_status: "active",
      target_url: "https://space.bilibili.com/123456", target_id_ref: "123456", author_unique_id: "123456",
      title: "效率工具实验室（对标 UP）", display_title: "效率工具实验室（对标 UP）",
      avatar: "", alias: "", group_name: "竞品追踪", tags: ["爆款追踪"],
      recent_works: 10, recent_days: 14, enrich_detail_metrics: true, enrich_detail_limit: 10,
      health_alert_enabled: false, zero_play_hours: 6.0, interval_seconds: 3600, enabled: true,
      notify_enabled: true, notify_channel_ids: [],
      bound_channels: [],
      repeat_interval_seconds: 3600, alert_on_baseline: false, merge_notifications: true,
      tracked_work_count: 2, snapshot_count: 10, alert_count: 1,
      last_scan_at: iso(1500) + "Z", last_success_at: iso(1500) + "Z", next_auto_run_at: iso(-2100) + "Z",
      last_error: "", consecutive_failures: 0, created_at: iso(172800) + "Z", updated_at: iso(1500) + "Z",
      rules: [
        { id: 3, watch_id: 902, name: "播放量破 5 万", metric: "play_count", condition_type: "total", threshold: 50000, window_minutes: 60, once_per_work: true, enabled: true, label: "播放量累计达到 5万" },
      ],
      capabilities: demoGrowthCaps.bilibili.creator,
    },
  ];
  const demoGrowthTrackedByWatch = {
    901: [
      {
        id: 1001, watch_id: 901, platform: "douyin", item_id: "7400001",
        title: "极简桌面搭建与效率工具清单分享", author_name: "示例账号 A", cover_url: "", remote_cover_url: "",
        source_url: "https://www.douyin.com/video/7400001", media_type: "video", publish_time: now - 21600,
        play_count: 68400, like_count: 12800, comment_count: 342, collect_count: 4120, share_count: 680,
        play_delta: 8400, like_delta: 1420, comment_delta: 38, collect_delta: 410, share_delta: 75,
        play_rate_per_hour: 16800, like_rate_per_hour: 2840, comment_rate_per_hour: 76, collect_rate_per_hour: 820, share_rate_per_hour: 150,
        last_interval_seconds: 1800, last_gap_break: false, approx_metrics: {},
        work_status: "正常", zero_play_alerted: false, status_alerted: "", detail_enriched: false,
        snapshot_count: 6, first_captured_at: iso(18000) + "Z", last_captured_at: iso(900) + "Z", active_in_scope: true,
      },
      {
        id: 1002, watch_id: 901, platform: "douyin", item_id: "7400002",
        title: "把普通的一天剪成电影感 Vlog", author_name: "示例账号 A", cover_url: "", remote_cover_url: "",
        source_url: "https://www.douyin.com/video/7400002", media_type: "video", publish_time: now - 43200,
        play_count: 24600, like_count: 3280, comment_count: 96, collect_count: 1120, share_count: 184,
        play_delta: 1800, like_delta: 240, comment_delta: 8, collect_delta: 95, share_delta: 12,
        play_rate_per_hour: 3600, like_rate_per_hour: 480, comment_rate_per_hour: 16, collect_rate_per_hour: 190, share_rate_per_hour: 24,
        last_interval_seconds: 1800, last_gap_break: false, approx_metrics: {},
        work_status: "正常", zero_play_alerted: false, status_alerted: "", detail_enriched: false,
        snapshot_count: 6, first_captured_at: iso(18000) + "Z", last_captured_at: iso(900) + "Z", active_in_scope: true,
      },
    ],
    902: [
      {
        id: 1003, watch_id: 902, platform: "bilibili", item_id: "BV1DEMO902A",
        title: "本地 AI 自动化运营工作流全链路实测", author_name: "效率工具实验室", cover_url: "", remote_cover_url: "",
        source_url: "https://www.bilibili.com/video/BV1DEMO902A", media_type: "video", publish_time: now - 36000,
        play_count: 58200, like_count: 4620, comment_count: 286, collect_count: 3180, share_count: 920,
        play_delta: 6200, like_delta: 480, comment_delta: 24, collect_delta: 340, share_delta: 85,
        play_rate_per_hour: 6200, like_rate_per_hour: 480, comment_rate_per_hour: 24, collect_rate_per_hour: 340, share_rate_per_hour: 85,
        last_interval_seconds: 3600, last_gap_break: false, approx_metrics: {},
        work_status: "正常", zero_play_alerted: false, status_alerted: "", detail_enriched: true,
        snapshot_count: 5, first_captured_at: iso(18000) + "Z", last_captured_at: iso(1500) + "Z", active_in_scope: true,
      },
      {
        id: 1004, watch_id: 902, platform: "bilibili", item_id: "BV1DEMO902B",
        title: "十分钟搞定跨平台选题与爆款节奏拆解", author_name: "效率工具实验室", cover_url: "", remote_cover_url: "",
        source_url: "https://www.bilibili.com/video/BV1DEMO902B", media_type: "video", publish_time: now - 72000,
        play_count: 19400, like_count: 1520, comment_count: 74, collect_count: 980, share_count: 210,
        play_delta: 1100, like_delta: 95, comment_delta: 5, collect_delta: 62, share_delta: 14,
        play_rate_per_hour: 1100, like_rate_per_hour: 95, comment_rate_per_hour: 5, collect_rate_per_hour: 62, share_rate_per_hour: 14,
        last_interval_seconds: 3600, last_gap_break: false, approx_metrics: {},
        work_status: "正常", zero_play_alerted: false, status_alerted: "", detail_enriched: true,
        snapshot_count: 5, first_captured_at: iso(18000) + "Z", last_captured_at: iso(1500) + "Z", active_in_scope: true,
      },
    ],
  };
  const demoGrowthAlerts = [
    {
      id: 301, watch_id: 901, watch_title: "示例账号 A · 近期作品增长", rule_id: 1,
      platform: "douyin", platform_label: "抖音", item_id: "7400001",
      work_title: "极简桌面搭建与效率工具清单分享", work_url: "https://www.douyin.com/video/7400001",
      rule_label: "点赞量累计达到 1万", metric: "like_count", condition_type: "total",
      threshold: 10000, current_value: 12800, delta_value: 1420, rate_per_hour: 2840,
      notify_sent: true, notify_detail: "飞书运营告警群（示例）发送成功", created_at: iso(1200) + "Z",
    },
    {
      id: 302, watch_id: 902, watch_title: "效率工具实验室（对标 UP）", rule_id: 3,
      platform: "bilibili", platform_label: "哔哩哔哩", item_id: "BV1DEMO902A",
      work_title: "本地 AI 自动化运营工作流全链路实测", work_url: "https://www.bilibili.com/video/BV1DEMO902A",
      rule_label: "播放量累计达到 5万", metric: "play_count", condition_type: "total",
      threshold: 50000, current_value: 58200, delta_value: 6200, rate_per_hour: 6200,
      notify_sent: true, notify_detail: "演示 Bark 推送成功", created_at: iso(1800) + "Z",
    },
  ];
  function buildDemoGrowthPoints(item) {
    const steps = [0.22, 0.36, 0.54, 0.72, 0.87, 1.0];
    const intervalSec = Math.max(1800, Number(item.last_interval_seconds || 1800));
    let prevPlay = null, prevLike = null, prevComment = null, prevCollect = null, prevShare = null;
    return steps.map((ratio, idx) => {
      const play = item.play_count == null ? null : Math.round(item.play_count * ratio);
      const like = item.like_count == null ? null : Math.round(item.like_count * ratio);
      const comment = item.comment_count == null ? null : Math.round(item.comment_count * ratio);
      const collect = item.collect_count == null ? null : Math.round(item.collect_count * ratio);
      const share = item.share_count == null ? null : Math.round(item.share_count * ratio);
      const pDelta = idx === 0 || play == null || prevPlay == null ? null : play - prevPlay;
      const lDelta = idx === 0 || like == null || prevLike == null ? null : like - prevLike;
      const cDelta = idx === 0 || comment == null || prevComment == null ? null : comment - prevComment;
      const clDelta = idx === 0 || collect == null || prevCollect == null ? null : collect - prevCollect;
      const sDelta = idx === 0 || share == null || prevShare == null ? null : share - prevShare;
      const hrs = intervalSec / 3600;
      prevPlay = play; prevLike = like; prevComment = comment; prevCollect = collect; prevShare = share;
      return {
        id: (item.id || 1000) * 10 + idx + 1,
        captured_at: iso((steps.length - 1 - idx) * intervalSec + 900) + "Z",
        play_count: play, like_count: like, comment_count: comment, collect_count: collect, share_count: share,
        play_delta: pDelta, like_delta: lDelta, comment_delta: cDelta, collect_delta: clDelta, share_delta: sDelta,
        play_rate_per_hour: pDelta == null ? null : Math.round(pDelta / hrs),
        like_rate_per_hour: lDelta == null ? null : Math.round(lDelta / hrs),
        comment_rate_per_hour: cDelta == null ? null : Math.round(cDelta / hrs),
        collect_rate_per_hour: clDelta == null ? null : Math.round(clDelta / hrs),
        share_rate_per_hour: sDelta == null ? null : Math.round(sDelta / hrs),
        interval_seconds: idx === 0 ? 0 : intervalSec,
        is_baseline: idx === 0, is_gap_break: false, is_approx: false, source: "demo",
      };
    });
  }
  const demoRemixProject = {
    id: 301, title: "把普通的一天剪成电影感 Vlog（示例工程）", source_kind: "monitor", source_id: 101,
    platform: "douyin", target_platform: "douyin", aspect: "9:16", output_mode: "video",
    recipe_id: "vertical_title_frame", brand_kit_id: "default", status: "draft",
    source_duration_sec: 42.0, scenes_count: 3, last_output_path: "", updated_at: iso(300) + "Z", created_at: iso(900) + "Z",
    spec: {
      version: 1, project_title: "把普通的一天剪成电影感 Vlog（示例工程）", target_platform: "douyin",
      output_mode: "video", recipe_id: "vertical_title_frame", brand_kit_id: "default", editing_style: "highlight_cut",
      canvas: { aspect: "9:16", width: 1080, height: 1920, fps: 30, fit_mode: "blur_bg_card", quality_preset: "high", bg_color: "#141413", bg_blur_sigma: 28, safe_zone: "douyin" },
      header_bar: { enabled: true, title: "手机拍出电影感 Vlog", subtitle: "3 个日常运镜与节奏留白技巧", theme: "clean_editorial", display_mode: "always", font_scale: 1.0, x_pct: 0.5, top_margin_pct: 0.10, width_pct: 0.89 },
      footer_bar: { enabled: false, text: "", x_pct: 0.5, bottom_margin_pct: 0.14, font_scale: 1.0 },
      watermark_masks: [], timing_strategy: "original_keep",
      subtitles: { enabled: true, mode: "burn_ass", bilingual: false, style_preset: "douyin_bold_yellow", font_name: "Microsoft YaHei", font_size: 56, primary_color: "#FFFFFF", highlight_color: "#FACC15", outline_color: "#111827", box_bg_alpha: 0.45, x_pct: 0.5, y_pct: 0.74, max_chars_per_line: 14, highlight_keywords: ["电影感", "前 3 秒", "情绪转场"], erase_original: "none", erase_x_pct: 0.04, erase_y_pct: 0.68, erase_w_pct: 0.92, erase_h_pct: 0.16 },
      audio_global: { bgm_path: "", bgm_volume: 0.18, bgm_ducking: true, normalize_lufs: true },
      brand_assets: { logo_path: "", logo_corner: "top_right", logo_opacity: 0.85, intro_path: "", outro_path: "" },
      cover: { mode: "auto_frame", frame_sec: 1.5, headline: "手机拍出电影感 Vlog", subheadline: "3 个节奏技巧", theme: "gold_dark" },
      variant_policy: { enabled: false, speed_jitter_range: [1.01, 1.05], color_jitter: true, per_account_headline: false, strip_metadata: true },
      scenes: [
        { id: "sc_01", label: "黄金 3 秒反差钩子", enabled: true, visual: { kind: "title_card", source_path: "data/media/demo/work-001.mp4", start_sec: 0, end_sec: 5.5, speed: 1.0, zoom_ratio: 1.0, crop_x_bias: 0, crop_y_bias: -0.12, ken_burns: "zoom_in", color_preset: "clean_vivid", mirror: false, card_title: "质感 ≠ 昂贵器材", card_body: "决定生活 Vlog 电影感的，往往是前 3 秒的环境声与节奏留白。", shot_guide: "窗边自然光咖啡特写" }, audio_mode: "original_keep", original_volume: 1.0, narration: { text: "决定一条生活 Vlog 质感的，从来不是昂贵器材，而是前 3 秒的环境声和留白。", bilingual_text: "", language: "zh", voice: "", speed: 1.0, pause_after_sec: 0.18 }, callout: { enabled: true, text: "核心看点", position: "top_left" }, transition_out: { type: "smoothleft", duration_sec: 0.22 } },
        { id: "sc_02", label: "三段情绪节奏推进", enabled: true, visual: { kind: "title_card", source_path: "data/media/demo/work-001.mp4", start_sec: 5.5, end_sec: 14.0, speed: 1.0, zoom_ratio: 1.15, crop_x_bias: 0, crop_y_bias: -0.12, ken_burns: "zoom_in", color_preset: "clean_vivid", mirror: false, card_title: "清晨 · 通勤 · 傍晚", card_body: "拆成三个 8 秒以内的情绪转场，保持统一暖色调。", shot_guide: "街景光影三连切" }, audio_mode: "original_keep", original_volume: 1.0, narration: { text: "把普通的一天拆成清晨、通勤与傍晚三个情绪转场，每段控制在 8 秒内。", bilingual_text: "", language: "zh", voice: "", speed: 1.0, pause_after_sec: 0.18 }, callout: { enabled: false, text: "", position: "top_left" }, transition_out: { type: "smoothleft", duration_sec: 0.22 } },
        { id: "sc_03", label: "克制旁白收尾互动", enabled: true, visual: { kind: "title_card", source_path: "data/media/demo/work-001.mp4", start_sec: 14.0, end_sec: 22.0, speed: 1.0, zoom_ratio: 1.0, crop_x_bias: 0, crop_y_bias: -0.12, ken_burns: "zoom_out", color_preset: "warm_film", mirror: false, card_title: "手机也能拍出电影感", card_body: "用一句克制的旁白定调收尾，留一点余韵给观众。", shot_guide: "日落远景慢镜头" }, audio_mode: "original_keep", original_volume: 1.0, narration: { text: "最后用一句克制的旁白收尾，哪怕只用手机，也能把日常拍出电影感。", bilingual_text: "", language: "zh", voice: "", speed: 1.0, pause_after_sec: 0.18 }, callout: { enabled: false, text: "", position: "top_left" }, transition_out: { type: "none", duration_sec: 0.2 } },
      ],
    },
  };
  function demoTranscriptRecord(overrides = {}) {
    const presetId = overrides.analysis_preset || "viral_breakdown";
    const presetObj = demoTranscriptPresets.find(p => p.id === presetId) || demoTranscriptPresets[0];
    return {
      id: 901, source_kind: "monitor", source_id: 101, platform: "douyin", item_key: "DEMO_WORK_001",
      media_sha256: "demo000000000000000000000000000000000000000000000000000000000901",
      title: "把普通的一天剪成一段小电影", author_name: "示例创作者",
      local_media_path: "data/media/demo/work-001.mp4", media_paths: ["data/media/demo/work-001.mp4"],
      media_type: "video", duration_seconds: 42.0, language: "zh", extract_source: "subtitle_native",
      asr_provider: "subtitle_native", asr_model: "", llm_provider: "openai_compatible", llm_model: "demo-preview",
      analysis_preset: presetObj.id, analysis_preset_name: presetObj.name,
      sidecar_md_path: "data/media/demo/work-001.transcript.md", sidecar_srt_path: "data/media/demo/work-001.srt",
      status: "done", error: "", usage: { prompt_tokens: 420, completion_tokens: 310, total_tokens: 730 },
      created_at: iso(1200) + "Z", updated_at: iso(900) + "Z", finished_at: iso(900) + "Z",
      raw_transcript: "你有没有发现，决定一条生活 vlog 质感的从来不是昂贵器材，而是前 3 秒的环境声和节奏留白。把普通的一天拆成清晨、通勤与傍晚三个情绪转场，再用一句克制的旁白收尾，手机也能拍出电影感。",
      segments: [
        { start: 0.0, end: 11.2, text: "你有没有发现，决定一条生活 vlog 质感的从来不是昂贵器材，而是前 3 秒的环境声和节奏留白。" },
        { start: 11.2, end: 27.5, text: "把普通的一天拆成清晨、通勤与傍晚三个情绪转场，每个段落控制在 8 秒内并保持同一色调。" },
        { start: 27.5, end: 42.0, text: "最后用一句克制的旁白收尾，哪怕只用手机，也能把日常拍出电影感。" },
      ],
      visual_ocr_text: "手机也能拍出电影感｜3个生活Vlog剪辑节奏技巧",
      polished_text: "决定一条生活 Vlog 质感的，从来不是昂贵器材，而是前 3 秒的环境声与节奏留白。\n\n把普通的一天拆成「清晨 / 通勤 / 傍晚」三个情绪转场，每段控制在 8 秒以内并统一色调，最后以一句克制的旁白收尾，用手机也能拍出电影感。",
      structured: {
        preset_kind: presetObj.output_kind || "viral_breakdown",
        summary: "以「器材误区反转」开篇，给出三段式日常 Vlog 剪辑与情绪收尾方法，适合短视频口播复刻。",
        keywords: ["生活Vlog", "电影感剪辑", "前3秒钩子", "情绪转场"],
        hook: "反常识提问开场：「决定质感的不是器材，而是前 3 秒环境声和留白」，3 秒内建立好奇与共鸣。",
        pain_points: ["普通创作者误以为缺高端设备拍不出质感", "日常碎片素材堆砌缺乏叙事节奏"],
        sections: [
          { title: "叙事结构与节奏", content: "清晨、通勤、傍晚三段情绪推进，每段控制在 8 秒内并统一色调。" },
          { title: "互动与转化话术", content: "结尾引导收藏剪辑模板并在评论区提问「下期想看哪种调色」。" },
        ],
        comment_insights: "高赞评论普遍关注调色参数与免费音乐卡点技巧，适合作为下一期选题切入点。",
        storyboard: [
          { time: "00:00-00:11", visual: "窗边自然光咖啡特写 + 环境原声", lines: "决定一条生活 Vlog 质感的从来不是昂贵器材，而是前 3 秒的环境声和留白。", notes: "保留现场底噪，前 2 秒出大字钩子" },
          { time: "00:11-00:27", visual: "清晨出门 / 地铁光影 / 傍晚街角三连切", lines: "把普通的一天拆成清晨、通勤与傍晚三个情绪转场，每段控制在 8 秒内。", notes: "按快门声卡点硬切" },
          { time: "00:27-00:42", visual: "日落远景慢放 + 字幕收尾", lines: "最后用一句克制的旁白收尾，用手机也能把日常拍出电影感。", notes: "BGM 渐弱留白" },
        ],
        rewrite: {
          title: "手机拍出电影感 Vlog：只需做好这 3 个节奏转场",
          body: "别再纠结器材了！普通日常想要拍出电影感，核心只有三步：先用 3 秒真实环境声拉入氛围，再按清晨、通勤、傍晚切分三段轻节奏画面，最后用克制旁白定调收束。",
          topics: ["Vlog剪辑", "手机摄影", "电影感", "创作干货"],
        },
      },
      ...overrides,
    };
  }
  const demoRiskConfig = {
    risk_control: {
      enabled: true, mode: "custom",
      cooldown_enabled: true, write_limits_enabled: false, pacing_enabled: true,
      network_guard_enabled: true, jitter_enabled: true,
      network_group_concurrency: 1, read_light_gap_seconds: 8, read_heavy_gap_seconds: 20,
      shared_write_gap_seconds: 180,
      comment_min_gap_seconds: 300, comment_hourly_cap: 6, comment_daily_cap: 20,
      social_min_gap_seconds: 480, social_hourly_cap: 4, social_daily_cap: 15,
      dm_min_gap_seconds: 480, dm_hourly_cap: 4, dm_daily_cap: 15,
      publish_min_gap_seconds: 3600, publish_hourly_cap: 2, publish_daily_cap: 5,
      combined_action_hourly_cap: 6, combined_action_daily_cap: 20,
      cooldown_steps_seconds: [1800, 7200, 21600, 86400],
      recovery_successes: 3, recovery_probe_gap_seconds: 600, event_retention_days: 30,
      network_group_risk_accounts: 2, network_group_risk_window_seconds: 900,
      network_group_cooldown_seconds: 7200,
      operation_gap_min_seconds: 3, operation_gap_max_seconds: 8,
      session_operation_limit: 15, session_rest_min_seconds: 90, session_rest_max_seconds: 210,
      network_retry_jitter_seconds: 30,
    },
    schedule: {
      quiet_hours_enabled: false, quiet_hours_include_reads: false, quiet_hours_wake_jitter_minutes: 0,
      active_hours_start: 8, active_hours_end: 24,
      account_check_interval_seconds: 1800, douyin_captcha_wait_seconds: 300,
      scan_jitter: 0.2, comment_jitter: 0.2, xhs_dm_poll_jitter: 0.3, initial_scan_spread_seconds: 15,
      native_write_gate_enabled: false, native_write_require_system_chrome: true,
      native_write_require_verified_proxy: true, native_write_proxy_max_age_seconds: 86400,
    },
    admin_token_required: false,
  };
  const channelsProto = {
    connection_mode: "none",
    proxy_enabled: false,
    proxy_port: 2023,
    proxy_running: false,
    ca_trusted: false,
    cdp_endpoint: "",
    cdp_endpoint_file: "",
    bridge_running: false,
  };
  function channelsProtoPayload() {
    const readMode = engineValues.channels_read_mode || "auto";
    const configured = Boolean(channelsProto.proxy_enabled || channelsProto.cdp_endpoint || channelsProto.cdp_endpoint_file);
    const protocolUsable = channelsProto.proxy_enabled ? channelsProto.proxy_running : configured;
    return {
      platform: "shipinhao",
      read_mode: readMode,
      configured,
      proxy_configured: Boolean(channelsProto.proxy_enabled),
      endpoint_configured: Boolean(channelsProto.cdp_endpoint),
      endpoint_file_configured: Boolean(channelsProto.cdp_endpoint_file),
      config: {
        read_mode: readMode,
        connection_mode: channelsProto.connection_mode,
        proxy_enabled: Boolean(channelsProto.proxy_enabled),
        proxy_port: Number(channelsProto.proxy_port || 2023),
        cdp_endpoint: channelsProto.cdp_endpoint,
        cdp_endpoint_file: channelsProto.cdp_endpoint_file,
        configured,
        endpoint_file_info: channelsProto.cdp_endpoint_file
          ? { path: channelsProto.cdp_endpoint_file, exists: channelsProto.bridge_running, valid: channelsProto.bridge_running, server_pid: channelsProto.bridge_running ? 1001 : null, server_running: channelsProto.bridge_running, error: channelsProto.bridge_running ? "" : "口令文件不存在" }
          : null,
        saved_fields: configured ? ["channels_proxy_enabled"] : [],
      },
      bridge: {
        running: channelsProto.bridge_running,
        bind_host: "127.0.0.1",
        debug_listening_port: channelsProto.bridge_running ? 9421 : null,
        cdp_listening_port: channelsProto.bridge_running ? 9422 : null,
        allowed_native_pids: channelsProto.bridge_running ? [1001] : [],
        native_connected: false,
        cdp_connected: false,
        commands_forwarded: 0,
        results_forwarded: 0,
        rejected_connections_or_packets: 0,
        wechat_processes: [],
      },
      proxy: {
        running: channelsProto.proxy_running,
        state: channelsProto.proxy_running ? "waiting_wechat" : "stopped",
        listen_host: "127.0.0.1",
        proxy_port: Number(channelsProto.proxy_port || 2023),
        system_proxy_managed: channelsProto.proxy_running,
        system_proxy: { supported: true, proxy_enable: channelsProto.proxy_running, proxy_server: channelsProto.proxy_running ? `127.0.0.1:${channelsProto.proxy_port}` : "" },
        upstream_proxy: { enabled: false, host: "", port: 0, server: "", note: "" },
        ca: { exists: channelsProto.ca_trusted, trusted: channelsProto.ca_trusted, thumbprint: channelsProto.ca_trusted ? "DEMO1234567890" : "", store: channelsProto.ca_trusted ? "CurrentUser\\Root" : "" },
        connected_pages: 0,
        ready_pages: 0,
        pages: [],
        wechat_traffic_seen: false,
        liteapp_detected: false,
        bridge_entry_url: "https://channels.weixin.qq.com/platform/bridge",
        alt_bridge_entry_url: "https://channels.weixin.qq.com/web/pages/bridge",
        commands_forwarded: 0,
        commands_succeeded: 0,
      },
      capabilities: {
        account_works: true,
        keyword_search: protocolUsable && readMode !== "browser",
        creator_works: protocolUsable && readMode !== "browser",
        full_comment_threads: protocolUsable && readMode !== "browser",
        encrypted_video_decode: true,
        share_preview: true,
      },
    };
  }

  const demoDouyinCli = {
    installed: true,
    version: "1.0.12",
    binary_path: "C:\\Users\\Demo\\AppData\\Local\\douyin-open-cli\\bin\\douyin-open-cli.exe",
    enabled: true,
    use_for_account_works: true,
    use_for_transcript: true,
    timeout_seconds: 120,
    authorized_ids: new Set([1]),
  };

  function douyinCliPayload() {
    const dyAccounts = accounts.filter(a => a.platform === "douyin").map(a => {
      const authed = demoDouyinCli.authorized_ids.has(a.id);
      return {
        id: a.id,
        nickname: a.nickname,
        alias: "",
        display_name: a.nickname,
        douyin_id: a.douyin_id,
        avatar: "",
        status: a.status,
        account_role: "hybrid",
        cli_logged_in: authed,
        cli_credential_status: authed ? "valid" : "missing",
        cli_open_id: authed ? "_000DEMO_OPEN_ID_8888" : "",
        cli_expires_at: authed ? iso(-3600 * 5) : "",
        cli_token_expired: false,
        cli_capabilities: authed
          ? { video_list: true, video_text: true }
          : {},
        cli_checked_at: iso(120) + "Z",
      };
    });
    return {
      platform: "douyin",
      installed: demoDouyinCli.installed,
      binary_path: demoDouyinCli.binary_path,
      version: demoDouyinCli.version,
      version_error: "",
      supports_self_update: false,
      guide_url: "https://lf-aihub.douyinpic.com/obj/developer/douyin-open-cli/douyin-open-cli-installation-guide.md",
      notice_url: "https://lf3-cdn-tos.draftstatic.com/obj/ies-hotsoon-draft/microapp/86028a46-aa98-44d8-96eb-7b6add11cbe9.html",
      config: {
        enabled: demoDouyinCli.enabled,
        binary_path: "",
        resolved_binary_path: demoDouyinCli.binary_path,
        installed: demoDouyinCli.installed,
        use_for_account_works: demoDouyinCli.use_for_account_works,
        use_for_transcript: demoDouyinCli.use_for_transcript,
        timeout_seconds: demoDouyinCli.timeout_seconds,
        saved_fields: ["douyin_open_cli_enabled"],
      },
      authorized_count: dyAccounts.filter(a => a.cli_logged_in).length,
      accounts: dyAccounts,
    };
  }

  const accounts = [
    { id: 1, platform: "douyin", nickname: "示例账号 A", douyin_id: "creator_demo", sec_uid: "DEMO_DOUYIN_ACCOUNT", aweme_count: 56, follower_count: 1280, login_type: "browser", has_storage: true, has_creator: true, open_cli_authorized: true, status: "active", monitor_count: 2, created_at: iso(86400 * 2), has_proxy: true, proxy: "http://***:***@HOST:PORT", proxy_status: "ok" },
    { id: 2, platform: "xhs", nickname: "小红书示例号", douyin_id: "red_demo", sec_uid: "DEMO_XHS_ACCOUNT", aweme_count: 24, follower_count: 860, login_type: "browser", has_storage: true, has_creator: true, status: "active", monitor_count: 1, created_at: iso(86400 * 3), has_proxy: true, proxy: "http://***:***@HOST:PORT", proxy_status: "ok" },
    { id: 3, platform: "kuaishou", nickname: "快手示例号", douyin_id: "ks_demo", sec_uid: "DEMO_KS_ACCOUNT", aweme_count: 38, follower_count: 620, login_type: "browser", has_storage: true, has_creator: true, status: "active", monitor_count: 1, created_at: iso(86400 * 4), has_proxy: false, proxy_status: "unknown" },
    { id: 4, platform: "shipinhao", nickname: "视频号示例号", douyin_id: "channels_demo", sec_uid: "DEMO_CHANNELS_ACCOUNT", aweme_count: 18, follower_count: 430, login_type: "browser", has_storage: true, has_creator: true, status: "active", monitor_count: 0, created_at: iso(86400 * 5), has_proxy: false, proxy_status: "unknown" },
    { id: 5, platform: "tiktok", nickname: "TikTok 示例号", douyin_id: "tiktok_demo", sec_uid: "DEMO_TIKTOK_ACCOUNT", aweme_count: 15, follower_count: 920, login_type: "browser", has_storage: true, has_creator: true, status: "active", monitor_count: 1, created_at: iso(86400 * 3), has_proxy: true, proxy: "http://***:***@HOST:PORT", proxy_status: "ok" },
    { id: 6, platform: "bilibili", nickname: "B站示例 UP 主", douyin_id: "1008601", sec_uid: "1008601", aweme_count: 42, follower_count: 3560, login_type: "browser", has_storage: true, has_creator: true, status: "active", monitor_count: 1, created_at: iso(86400 * 2), has_proxy: false, proxy_status: "unknown" },
    { id: 7, platform: "rednote", nickname: "Rednote 示例号", douyin_id: "rn_demo", sec_uid: "DEMO_REDNOTE_ACCOUNT", aweme_count: 19, follower_count: 540, login_type: "browser", has_storage: true, has_creator: true, status: "active", monitor_count: 1, created_at: iso(86400 * 2), has_proxy: true, proxy: "socks5://***:***@HOST:PORT", proxy_status: "ok" },
    { id: 8, platform: "instagram", nickname: "Instagram 示例号", douyin_id: "ig_creator_demo", sec_uid: "900100200", aweme_count: 31, follower_count: 2150, login_type: "browser", has_storage: true, has_creator: true, status: "active", monitor_count: 1, created_at: iso(86400 * 2), has_proxy: true, proxy: "http://***:***@HOST:PORT", proxy_status: "ok" },
    { id: 9, platform: "twitter", nickname: "Twitter 示例号", douyin_id: "x_creator_demo", sec_uid: "x_creator_demo", aweme_count: 48, follower_count: 3420, login_type: "browser", has_storage: true, has_creator: true, status: "active", monitor_count: 1, created_at: iso(86400 * 2), has_proxy: true, proxy: "http://***:***@HOST:PORT", proxy_status: "ok" },
    { id: 10, platform: "facebook", nickname: "Facebook 示例号", douyin_id: "fb_creator_demo", sec_uid: "100080012345678", aweme_count: 27, follower_count: 4180, login_type: "browser", has_storage: true, has_creator: true, status: "active", monitor_count: 1, created_at: iso(86400 * 2), has_proxy: true, proxy: "http://***:***@HOST:PORT", proxy_status: "ok" },
    { id: 11, platform: "youtube", nickname: "YouTube 示例频道", douyin_id: "yt_creator_demo", sec_uid: "UC_DEMO_YOUTUBE_CHANNEL", aweme_count: 34, follower_count: 6850, login_type: "browser", has_storage: true, has_creator: true, status: "active", monitor_count: 1, created_at: iso(86400 * 2), has_proxy: true, proxy: "http://***:***@HOST:PORT", proxy_status: "ok" },
  ];

  const platformAccount = (platform) => accounts.find((item) => item.platform === platform) || accounts[0];
  const platformName = { douyin: "抖音", xhs: "小红书", rednote: "海外小红书", kuaishou: "快手", shipinhao: "视频号", tiktok: "TikTok", bilibili: "哔哩哔哩", instagram: "Instagram", twitter: "Twitter", facebook: "Facebook", youtube: "YouTube" };
  const monitoredName = { douyin: "示例创作者", xhs: "城市生活研究所", rednote: "Studio Nomad", kuaishou: "影像日记", shipinhao: "本账号内容", tiktok: "GlobalCreator", bilibili: "科技美学示例 UP", instagram: "StudioVisuals", twitter: "IndieBuilder", facebook: "CreatorPageHub", youtube: "TechLabChannel" };

  function monitor(platform) {
    const account = platformAccount(platform);
    return {
      id: 11, platform, target_kind: "creator", nickname: monitoredName[platform], sec_uid: `DEMO_${platform.toUpperCase()}_CREATOR`,
      alias: "重点内容源", group_name: "示例分组", tags: ["旅行", "日常"], account_id: account.id,
      content_count: platform === "xhs" ? 24 : 56, interval_seconds: 1800, download_enabled: true,
      media_filter: "all", video_quality: "highest", download_dir: "", last_scan_at: iso(900), enabled: true,
    };
  }

  function contents(platform) {
    const isXhs = platform === "xhs";
    return [
      { id: 101, target_id: 11, platform, aweme_id: "DEMO_WORK_001", desc: isXhs ? "周末城市漫游路线分享" : "把普通的一天剪成一段小电影", media_type: isXhs ? "images" : "video", quality: isXhs ? "" : "1080P", create_time: now - 3600, like_count: 328, duration: isXhs ? 0 : 42, download_status: "done", local_path: "data/media/demo/work-001.mp4", cover_url: "" },
      { id: 102, target_id: 11, platform, aweme_id: "DEMO_WORK_002", desc: isXhs ? "高效整理素材的五个习惯" : "镜头里的夏日城市与晚风", media_type: "video", quality: "1080P", create_time: now - 10800, like_count: 186, duration: 35, download_status: "done", local_path: "data/media/demo/work-002.mp4", cover_url: "" },
    ].map((row, index) => ({ ...row, captured_at: iso(900 + index * 600) + "Z",
      source: {id:11, platform, name:`重点内容源 · ${monitoredName[platform]}`, target_kind:"creator", deleted:false} }));
  }

  function watches(platform) {
    return [{ id: 21, platform, kind: "user", title: "示例账号近期作品", sec_uid: `DEMO_${platform.toUpperCase()}_WATCH`, alias: "重点评论区", group_name: "互动观察", tags: ["高互动"], mode: "public", comment_count: 18, interval_seconds: 1800, last_scan_at: iso(1200), enabled: true, recent_works: 5, recent_days: 7, max_scrolls: 6 }];
  }

  function comments(platform) {
    return [
      { id: 301, watch_id: 21, platform, text: "这个内容很实用，已经收藏了。", user_nickname: "示例用户 1", like_count: 12, create_time: now - 1800, is_reply: false },
      { id: 302, watch_id: 21, platform, text: "期待下一期，也想看看完整流程。", user_nickname: "示例用户 2", like_count: 7, create_time: now - 3200, is_reply: false },
    ].map((row,index) => ({...row,aweme_id:"DEMO_WORK_001",captured_at:iso(900+index*600)+"Z",
      watch_source:{id:21,module:"comments",platform,name:"重点评论区 · 示例账号近期作品",kind:"user",deleted:false,unassigned:false}}));
  }

  function danmakuWatches(platform = "douyin") {
    return [{id:31,platform,kind:"video",title:platform === "bilibili" ? "示例投稿视频弹幕" : "示例短视频弹幕",alias:"内容反馈",mode:"public",enabled:true,
      group_name:"互动观察",tags:[],interval_seconds:1800,danmaku_count:2,last_scan_at:iso(900)}];
  }
  function demoWatchSource(module,platform,watchId) {
    const watch = (module === "comments" ? watches(platform) : danmakuWatches(platform)).find(w=>String(w.id)===String(watchId));
    return {id:Number(watchId),module,platform,deleted:!watch&&Number(watchId)>0,unassigned:Number(watchId)===0,kind:watch?.kind||"",
      name:watch?`${watch.alias} · ${watch.title}`:Number(watchId)>0?`已删除${module==="comments"?"评论":"弹幕"}任务 #${watchId}`:`未关联${module==="comments"?"评论":"弹幕"}监控`};
  }
  function watchRecordsPage(url, rows, module, platform) {
    const params=url.searchParams, watchId=params.get("watch_id");
    if(watchId!==null) rows=rows.filter(row=>String(row.watch_id||0)===watchId);
    const from=params.get("captured_from"),before=params.get("captured_before");
    if(from) rows=rows.filter(row=>row.captured_at&&Date.parse(row.captured_at)>=Date.parse(from));
    if(before) rows=rows.filter(row=>row.captured_at&&Date.parse(row.captured_at)<Date.parse(before));
    const sort=params.get("sort")||"captured_desc";
    rows.sort((a,b)=> sort.startsWith("captured_") ? (Date.parse(a.captured_at)-Date.parse(b.captured_at))*(sort==="captured_desc"?-1:1)
      : sort==="likes_desc" ? b.like_count-a.like_count : sort.startsWith("video_") ? (a.video_time_ms-b.video_time_ms)*(sort==="video_desc"?-1:1)
      : (a.create_time-b.create_time)*(sort==="oldest"?1:-1));
    if(params.get("paginate")!=="true") return rows;
    const total=rows.length,page=Number(params.get("page")||1),size=Number(params.get("page_size")||10);
    return {items:rows.slice((page-1)*size,page*size),total,page,page_size:size,pages:Math.max(1,Math.ceil(total/size)),
      watch_source:watchId!==null?demoWatchSource(module,platform,watchId):null};
  }

  const proxies = [
    {
      id: 41, label: "住宅代理 · 广东深圳", url: "http://***@cn-gd.demo.proxy:8080", url_full: "http://demo_cn01:pass@cn-gd.demo.proxy:8080",
      scheme: "http", host_port: "cn-gd.demo.proxy:8080", user_hint: "dem…cn01",
      note: "国内平台独享静态住宅（示例）", status: "ok", enabled: true, used_by: 1,
      bound_accounts: [{ id: 1, nickname: "创作者示例号", platform: "douyin" }],
      same_platform_shared: false,
      geo_checked: true, is_mainland: true, country: "CN", region: "广东", city: "深圳",
      geo_loc: "CN · 广东 · 深圳", exit_ip: "113.***.***.26", isp: "China Telecom",
    },
    {
      id: 42, label: "美区静态 · 洛杉矶", url: "socks5://***@us-la.demo.proxy:1080", url_full: "socks5://zone_us_la02:pass@us-la.demo.proxy:1080",
      scheme: "socks5", host_port: "us-la.demo.proxy:1080", user_hint: "zon…la02",
      note: "TikTok / X / IG 海外专用（示例）", status: "ok", enabled: true, used_by: 0,
      bound_accounts: [],
      same_platform_shared: false,
      geo_checked: true, is_mainland: false, country: "US", region: "California", city: "Los Angeles",
      geo_loc: "US · California · Los Angeles", exit_ip: "75.***.***.84", isp: "Comcast Cable",
    },
  ];

  function publishTasks(platform) {
    return [{
      id: 51, platform, account_id: platformAccount(platform).id, title: "夏日城市漫游",
      media_type: "images", media_count: 6, source_platform: "", scheduled_at: null,
      status: "pending", publish_action: "publish", cover_path: "", has_cover: false,
      cover_name: "", cover_url: "", error: "", result_url: "",
    }];
  }

  function taskQueue(url) {
    const params = url.searchParams;
    const platform = params.get("platform") || "all";
    const platforms = platform === "all" ? Object.keys(platformName) : [platform];
    const tasks = platforms.flatMap(pf => publishTasks(pf).map(task => ({
      ...task, key: `publishes:${task.id}`, queue_type: "publishes", queue_label: "发布", state: "pending",
      account_name: platformAccount(pf).nickname, source_tab: "publish", created_at: iso(1800),
      stuck: false, can_stop: true, can_delete: true, orphan_target: false,
    })));
    const state = params.get("state") || "active", type = params.get("queue_type"), query = (params.get("q") || "").toLowerCase();
    const matching = tasks.filter(task => (!type || task.queue_type === type)
      && `${task.queue_label} ${task.title} ${task.account_name} ${task.platform} ${task.status}`.toLowerCase().includes(query));
    const summary = { total: matching.length, active: matching.length, pending: matching.length, running: 0, blocked: 0, failed: 0, completed: 0, stuck: 0 };
    const rows = matching.filter(task => ["all", "active"].includes(state) || task.state === state);
    const size = Math.max(1, Number(params.get("page_size")) || 20);
    const pages = Math.max(1, Math.ceil(rows.length / size));
    const page = Math.max(1, Math.min(pages, Number(params.get("page")) || 1));
    return { items: rows.slice((page - 1) * size, page * size), summary, total: rows.length, page, pages, page_size: size };
  }

  function commentRules(platform) {
    return [{
      id: 61, platform, name: "示例自动回复规则", mode: "auto_reply", target_kind: "self",
      account_id: platformAccount(platform).id, templates: ["谢谢支持，欢迎常来。"],
      use_ai: false, compose_mode: "template_only", ai_channel_id: "", ai_model: "",
      ai_preset_id: "", ai_prompt: "", ai_max_chars: 0, require_review: true,
      match_mode: "any", include_keywords: [], exclude_keywords: [],
      reply_filter: "", skip_keywords: "", comment_scope: "all",
      min_source_length: 0, max_source_age_hours: 0, recent_works: 0, recent_days: 0,
      daily_cap: 20, min_gap_seconds: 90, max_per_run: 5, interval_seconds: 1800,
      enabled: false, last_run_at: iso(86400), last_error: "",
    }];
  }

  function commentTasks(platform) {
    return [{
      id: 71, rule_id: 61, platform, account_id: platformAccount(platform).id,
      content: "谢谢支持，欢迎常来看看。", content_source: "template", ai_model: "", ai_error: "",
      source_text: "这条视频拍得太治愈了，期待更新！", work_desc: "周末城市漫游路线分享",
      aweme_id: "DEMO_WORK_001", target_comment_id: "DEMO_COMMENT", target_nick: "示例用户",
      scheduled_at: iso(-1800), method: "browser", status: "draft", error: "",
    }];
  }

  const shareHistory = [
    { id: 81, created_at: iso(1200), platform: "douyin", title: "示例作品 · 城市漫游", author: "示例创作者", item_id: "DEMO_001", media_type: "video", create_time: now - 1800, like_count: 9829, comment_count: 126, duration: 42, quality: "1080P", status: "done", source_url: "https://v.douyin.com/DEMO/", output_dir: "data/media/demo", files: [{ role: "media", path: "data/media/demo/demo.mp4", size: 18_600_000 }] },
    { id: 82, created_at: iso(7200), platform: "xhs", title: "示例笔记 · 周末记录", author: "示例创作者", item_id: "DEMO_002", media_type: "images", create_time: now - 7200, like_count: 2840, comment_count: 64, duration: 0, media_count: 6, status: "done", source_url: "https://www.xiaohongshu.com/explore/DEMO", output_dir: "data/media/demo", files: [{ role: "media", path: "data/media/demo/01.jpg", size: 2_100_000 }] },
  ];

  function series() {
    const days = [];
    for (let index = 6; index >= 0; index -= 1) days.push(new Date(Date.now() - index * 86400000).toISOString().slice(0, 10));
    return { days, contents: [3, 5, 4, 8, 6, 10, 7], comments: [5, 8, 6, 12, 9, 15, 11] };
  }

  function transportMatrix() {
    const row = (platform, operation, label, setting, api, browser, note = "") => {
      const configured = setting ? engineValues[setting] : (api ? "api" : browser ? "browser" : "unavailable");
      let effective = configured;
      if (configured === "hybrid" && !(api && browser)) effective = api ? "api" : browser ? "browser" : "unavailable";
      if (configured === "api" && !api) effective = "unavailable";
      return { platform, operation, label, setting, api, browser, note,
        configured_mode: configured, effective_mode: effective,
        fallback: effective === "hybrid" ? "browser_on_confirmed_failure" : "none",
        opens_browser: ["browser", "hybrid"].includes(effective),
        reason: effective === "unavailable" ? note : "" };
    };
    return { settings: { ...engineValues }, rows: [
      row("douyin", "keyword_collection", "关键词采集", "douyin_read_mode", true, true),
      row("douyin", "public_monitor", "公开主页作品/评论/弹幕监控", "douyin_read_mode", true, true),
      row("douyin", "account_works", "本账号作品同步", "douyin_read_mode", true, true),
      row("douyin", "own_work_comments", "本账号作品评论抓取", "douyin_read_mode", true, true),
      row("douyin", "following_list", "关注列表同步", "douyin_read_mode", true, true),
      row("douyin", "account_profile", "手动刷新账号资料", "douyin_profile_mode", true, true),
      row("douyin", "followers_list", "粉丝列表同步", "douyin_followers_mode", true, true, "直连接口受账号风控影响时，混合模式会回退浏览器"),
      row("douyin", "dm_sync", "私信会话/历史同步", "douyin_dm_sync_mode", true, true, "API 使用 imapi protobuf 初始化会话并按需读取历史"),
      row("douyin", "creator_danmaku", "本账号创作中心弹幕", "douyin_creator_danmaku_mode", true, true, "API 按本账号作品 ID 读取弹幕；浏览器模式保留创作中心流程"),
      row("douyin", "comment_write", "评论/回复发送", "douyin_write_mode", true, true),
      row("douyin", "follow_write", "关注/取关", "douyin_write_mode", true, true),
      row("douyin", "dm_send", "已有会话私信发送", "douyin_write_mode", true, true),
      row("douyin", "publish", "发布作品", "douyin_publish_mode", false, true, "上传鉴权和提交签名仍依赖创作中心页面"),
      row("xhs", "public_monitor", "作品/关键词/公开评论读取", "xhs_read_mode", true, true),
      row("xhs", "comment_write", "评论/回复发送", "xhs_comment_write_mode", true, true),
      row("xhs", "publish", "发布作品", "xhs_publish_mode", true, true),
      row("rednote", "public_monitor", "主页作品/关键词/只读评论读取", "rednote_read_mode", true, true),
      row("rednote", "account_works", "本账号作品同步与可见性/删除管理", "rednote_read_mode", true, true),
      row("rednote", "publish", "图文与视频笔记发布", "rednote_publish_mode", true, true, "支持 creator.rednote.com 页面流或实验性 XYS + b1 纯协议直发"),
      row("rednote", "comment_write", "自动评论/回复规则", "", false, false, "海外版暂未开放自动评论与互动写入"),
      row("rednote", "dm_sync", "私信会话同步与发送", "", false, false, "海外版无国内 RWP 私信长连接与网页私信接口"),
      row("rednote", "follows", "关注/粉丝列表同步", "", false, false, "海外版暂未验证独立关注/粉丝列表读取通道"),
      row("kuaishou", "account_management", "作品/评论/关注/写入", "", false, true),
      row("kuaishou", "dm_sync", "私信会话/历史同步", "", false, false, "快手普通账号网页端未开放完整私信收件箱，暂不支持自动同步；请点「打开浏览器收发」或使用快手 App"),
      row("shipinhao", "account_management", "作品/评论/发布", "", false, true),
      row("shipinhao", "dm_sync", "私信会话/历史同步", "", false, false, "视频号网页端暂不支持私信会话同步，请在桌面微信中收发"),
      row("tiktok", "dm_sync", "私信会话/历史同步", "", false, false, "TikTok 暂未开放网页私信同步，请点「打开浏览器收发」手动操作"),
      row("bilibili", "public_monitor", "搜索/空间/评论/XML弹幕读取", "bilibili_read_mode", true, true),
      row("bilibili", "account_works", "创作中心稿件/关注/粉丝读取", "bilibili_read_mode", true, true),
      row("bilibili", "dm_sync", "私信会话与 Broadcast 实时流", "bilibili_read_mode", true, true),
      row("bilibili", "comment_write", "评论/回复/点赞/关注/可见性", "bilibili_write_mode", true, true),
      row("bilibili", "dm_send", "WBI 签名私信发送", "bilibili_write_mode", true, true),
      row("bilibili", "publish", "创作中心视频投稿与图文动态", "", false, true),
      row("instagram", "public_monitor", "主页/Reels/话题搜索/评论读取", "instagram_read_mode", true, true),
      row("instagram", "account_works", "本账号作品/关注/粉丝读取", "instagram_read_mode", true, true),
      row("instagram", "dm_sync", "Direct v2 私信会话同步", "instagram_read_mode", true, true),
      row("instagram", "comment_write", "评论/回复/点赞/关注", "instagram_write_mode", true, true),
      row("instagram", "dm_send", "Direct v2 私信发送", "instagram_write_mode", true, true),
      row("instagram", "publish", "单图/轮播/Reels/Story 发布", "instagram_write_mode", true, true),
      row("twitter", "public_monitor", "推文详情/时间线/搜索/回复读取", "twitter_read_mode", true, true),
      row("twitter", "account_works", "本账号推文/关注/粉丝读取", "twitter_read_mode", true, true),
      row("twitter", "dm_sync", "私信收件箱与历史消息同步", "twitter_read_mode", true, true),
      row("twitter", "comment_write", "回复/点赞/转推/引用/关注", "twitter_write_mode", false, true),
      row("twitter", "dm_send", "私信发送", "twitter_write_mode", false, true),
      row("twitter", "publish", "纯文本/最多4图/单视频推文与首评串推", "twitter_write_mode", false, true),
      row("facebook", "public_monitor", "主页/群组/搜索/评论读取", "facebook_read_mode", true, true),
      row("facebook", "account_works", "本账号动态/好友/公共主页/群组读取", "facebook_read_mode", true, true),
      row("facebook", "dm_sync", "Messenger 收件箱与历史消息同步", "facebook_read_mode", false, true),
      row("facebook", "comment_write", "评论/7种表情赞/分享/关注/加群", "facebook_write_mode", false, true),
      row("facebook", "dm_send", "Messenger 私信发送", "facebook_write_mode", false, true),
      row("facebook", "publish", "个人动态/公共主页(i_user)/群组/Story与首评", "facebook_write_mode", false, true),
      row("youtube", "public_monitor", "频道视频/Shorts/搜索/评论读取", "youtube_read_mode", true, true),
      row("youtube", "account_works", "本频道视频/订阅列表/多频道切换列表", "youtube_read_mode", true, true),
      row("youtube", "comment_write", "视频评论/回复/点赞/点踩/订阅/观看养号", "youtube_write_mode", false, true),
      row("youtube", "publish", "YouTube Studio 视频/Shorts 上传、品牌频道与首评", "youtube_write_mode", false, true),
    ], accounts: accounts.map(account => ({
      account_id: account.id, platform: account.platform, nickname: account.nickname,
      profile_isolated: true, credential_isolated: true, api_session_isolated: true,
      network_isolated: !!account.has_proxy, network_scope: account.has_proxy ? "专属代理" : "未配代理",
      api_environment_aligned: true, environment_id: `DEMO-${account.id}`,
      warnings: account.has_proxy ? [] : ["风险提醒：未绑定代理（当前走本机直连，海外或多号同平台建议配置独立代理防关联）"],
    })) };
  }

  function getData(url) {
    const path = url.pathname;
    if (path === "/api/agent/settings") return { display_name:"", models:[], enabled:false, mcp_enabled:false, mcp_visual_enabled:false, mcp_write_enabled:false, local_media_dirs:[], provider:"openai_compatible", base_url:"", model:"", api_key_set:false, tool_calling:true, output_token_parameter:"max_tokens", timeout_seconds:60, max_rounds:6, max_output_tokens:4096, reasoning_mode:"default", thinking_budget:1024 };
    if (path === "/api/agent/channels") return { active_channel_id:"default", channels:[{id:"default", display_name:"", models:[], enabled:false, mcp_enabled:false, mcp_visual_enabled:false, mcp_write_enabled:false, local_media_dirs:[], provider:"openai_compatible", base_url:"", model:"", api_key_set:false, api_path_mode:"auto", tool_calling:true, output_token_parameter:"max_tokens", timeout_seconds:60, max_rounds:6, max_output_tokens:4096, reasoning_mode:"default", thinking_budget:1024}] };
    if (path === "/api/agent/runs") return [];
    if (path === "/api/agent/context") return { accounts:{accounts:[]}, tasks:{tasks:[]}, metrics:{accounts:0, task_status_counts:{}} };
    if (path === "/api/media-library" || path === "/api/agent/media-library") {
      const pf = (url.searchParams.get("platform") || "").trim().toLowerCase();
      const sourceKind = (url.searchParams.get("source_kind") || "").trim().toLowerCase();
      const mediaType = (url.searchParams.get("media_type") || "").trim().toLowerCase();
      const q = (url.searchParams.get("q") || "").trim().toLowerCase();
      const offset = Math.max(0, Number(url.searchParams.get("offset") || 0));
      const limit = Math.max(1, Math.min(60, Number(url.searchParams.get("limit") || 24)));
      const catalog = [
        {
          source_kind: "monitor", source_id: 301, platform: "douyin",
          title: "手机电影感剪辑示范 · 城市露营 Vlog（示例素材）", media_type: "video",
          files: [{ ref: "monitor:301:0:demo01", name: "demo_camping_vlog.mp4", path: "data/media/demo/demo_camping_vlog.mp4", media_type: "video", size_bytes: 18420000, url: "", uses: [] }],
          local_files: ["data/media/demo/demo_camping_vlog.mp4"], primary_path: "data/media/demo/demo_camping_vlog.mp4",
          cover_url: "", like_count: 1860, created_at: iso(1800) + "Z",
        },
        {
          source_kind: "collection", source_id: 401, platform: "xhs",
          title: "周末露营装备清单图文合集（示例素材）", media_type: "images",
          files: [
            { ref: "collection:401:0:demo02", name: "camp_gear_01.jpg", path: "data/media/keyword-collections/camp_gear_01.jpg", media_type: "images", size_bytes: 420000, url: "", uses: [] },
            { ref: "collection:401:1:demo03", name: "camp_gear_02.jpg", path: "data/media/keyword-collections/camp_gear_02.jpg", media_type: "images", size_bytes: 390000, url: "", uses: [] },
          ],
          local_files: ["data/media/keyword-collections/camp_gear_01.jpg", "data/media/keyword-collections/camp_gear_02.jpg"],
          primary_path: "data/media/keyword-collections/camp_gear_01.jpg",
          cover_url: "", like_count: 920, created_at: iso(3600) + "Z",
        },
        {
          source_kind: "remix", source_id: 501, platform: "douyin",
          title: "AI 二创成片 · 咖啡拉花教学 1080P（示例素材）", media_type: "video",
          files: [{ ref: "remix:501:0:demo04", name: "remix_coffee_1080p.mp4", path: "data/remix/exports/remix_coffee_1080p.mp4", media_type: "video", size_bytes: 24100000, url: "", uses: [] }],
          local_files: ["data/remix/exports/remix_coffee_1080p.mp4"], primary_path: "data/remix/exports/remix_coffee_1080p.mp4",
          cover_url: "", like_count: 0, created_at: iso(5400) + "Z",
        },
      ].filter(it =>
        (!pf || it.platform === pf)
        && (!sourceKind || it.source_kind === sourceKind)
        && (!mediaType || it.media_type === mediaType)
        && (!q || `${it.title} ${it.primary_path}`.toLowerCase().includes(q))
      );
      const sliced = catalog.slice(offset, offset + limit);
      return { items: sliced, count: sliced.length, next_offset: offset + limit < catalog.length ? offset + limit : null };
    }
    const platform = url.searchParams.get("platform") || "douyin";
    if (path === "/api/overview/summary") return {
      platform, accounts: accounts.filter(item => item.platform === platform).length,
      monitors: platform === "shipinhao" ? 0 : Number(monitor(platform).enabled),
      downloaded: platform === "shipinhao" ? 0 : contents(platform).filter(item => item.download_status === "done").length,
      comments: platform === "shipinhao" ? 0 : comments(platform).length,
    };
    if (path === "/api/nav-badges") {
      const scope = url.searchParams.get("platform") || "all";
      const isAll = !scope || scope === "all";
      const scopedAccs = isAll ? accounts : accounts.filter(item => item.platform === scope);
      return {
        platform: isAll ? "all" : scope,
        accounts: scopedAccs.length,
        feed: 1,
        monitors: isAll || scope === "shipinhao" ? 0 : 1,
        collections: isAll ? 0 : 1,
        watches: isAll || scope === "shipinhao" ? 0 : 1,
        danmaku: !isAll && ["douyin", "bilibili"].includes(scope) ? 1 : 0,
        growth: 1,
        publish: 1,
        autocomment: isAll || scope === "shipinhao" ? 0 : 1,
        queue: Number(taskQueue(url).summary?.active || 0),
        risk: 0,
      };
    }
    if (path === "/api/progress/tasks") return { tasks: [] };
    if (path === "/api/browser-backends") return {
      default: "local",
      backends: [
        { name: "local", label: "本地 Patchright / 系统 Chrome", available: true, detail: "" },
        { name: "fingerprint_chromium", label: "开源指纹内核（Fingerprint Chromium）", available: false, detail: "在线演示未扫描本机内核" },
        { name: "adspower", label: "AdsPower（指纹浏览器）", available: Boolean(demoAdsPower.api_url), detail: "" },
      ],
      default_runtime_id: "",
      runtimes: [],
      adspower: { ...demoAdsPower },
    };
    if (path === "/api/browser-runtimes") return { root: "", scan_roots: [], default_runtime_id: "", runtimes: [] };
    if (path === "/api/external-browsers/adspower/config") return { ...demoAdsPower };
    if (path === "/api/external-browsers/adspower/profiles") return {
      ok: true,
      api_url: demoAdsPower.api_url,
      profiles: [
        {
          profile_id: "demo-ads-xhs-01", serial_number: "101", name: "小红书主力号 · 上海住宅",
          remark: "已养号 90 天，独立住宅代理（示例环境）", group_id: "g1", group_name: "小红书主力矩阵",
          proxy_type: "http", proxy_label: "http 113.***.***.26:8080", ip: "113.***.***.26", ip_country: "CN",
          bound_accounts: [{ id: 2, platform: "xhs", nickname: "小红书示例号" }],
        },
        {
          profile_id: "demo-ads-yt-02", serial_number: "102", name: "YouTube 出海频道 · 美西",
          remark: "洛杉矶静态住宅出口（示例环境）", group_id: "g2", group_name: "海外社媒矩阵",
          proxy_type: "socks5", proxy_label: "socks5 75.***.***.84:1080", ip: "75.***.***.84", ip_country: "US",
          bound_accounts: [],
        },
      ],
    };
    if (path === "/api/task-queue/clear-stats") {
      const pf = url.searchParams.get("platform") || "all";
      const qt = url.searchParams.get("queue_type") || "";
      const q = taskQueue(url);
      return {
        platform: pf,
        queue_type: qt,
        stuck: 0,
        active_downloads: 0,
        failed_canceled: 0,
        all: q.summary.total,
        protected: 0,
        download_counts: { stuck: 0, active_downloads: 0, failed_canceled: 0, all: 0 },
      };
    }
    if (path === "/api/task-queue/summary") return { summary: taskQueue(url).summary, generated_at: new Date().toISOString() };
    if (path === "/api/task-queue") return taskQueue(url);
    if (path === "/api/share-download/jobs") return { jobs: [] };
    if (path === "/api/accounts") return url.searchParams.has("platform") ? accounts.filter((item) => item.platform === platform) : accounts;
    if (path === "/api/proxies/options") return proxies.map((item) => ({
      id: item.id, url: item.url_full || item.url, label: item.label, raw_label: item.label,
      status: item.status, used_by: item.used_by,
      used_by_platform: item.is_mainland ? { douyin: 1 } : {},
      masked: item.url, enabled: item.enabled, note: item.note || "",
      exit_ip: item.exit_ip || "", country: item.country || "", region: item.region || "", city: item.city || "", isp: item.isp || "",
      geo_checked: item.geo_checked, is_mainland: item.is_mainland, geo_loc: item.geo_loc,
    }));
    if (path === "/api/proxies") return proxies;
    if (path === "/api/monitors") return platform === "shipinhao" ? [] : [monitor(platform)];
    if (path === "/api/contents") {
      let rows = platform === "shipinhao" ? [] : contents(platform);
      if (url.searchParams.get("target_id")) rows = rows.filter(row => String(row.target_id) === url.searchParams.get("target_id"));
      if (url.searchParams.get("captured_from")) rows = rows.filter(row => Date.parse(row.captured_at) >= Date.parse(url.searchParams.get("captured_from")));
      if (url.searchParams.get("captured_before")) rows = rows.filter(row => Date.parse(row.captured_at) < Date.parse(url.searchParams.get("captured_before")));
      if (url.searchParams.get("sort") === "captured_asc") rows.reverse();
      return rows;
    }
    if (path === "/api/comment-watches") return platform === "shipinhao" ? [] : watches(platform);
    if (path === "/api/comments") return watchRecordsPage(url, platform === "shipinhao" ? [] : comments(platform), "comments", platform);
    if (path === "/api/danmaku-watches") return ["douyin", "bilibili"].includes(platform) ? danmakuWatches(platform) : [];
    if (path === "/api/danmaku") return watchRecordsPage(url, ["douyin", "bilibili"].includes(platform) ? [
      {id:401,watch_id:31,aweme_id:"DEMO_WORK_001",text:"前方高能，这个镜头很精彩",user_nickname:"示例用户",video_time_ms:12300,source:"public",create_time:now-1800},
      {id:402,watch_id:31,aweme_id:"DEMO_WORK_001",text:"学到了新的剪辑思路",user_nickname:"示例观众",video_time_ms:26100,source:platform === "bilibili" ? "public" : "creator",create_time:now-3200},
    ].map((row,index)=>({...row,platform,captured_at:iso(900+index*600)+"Z",watch_source:demoWatchSource("danmaku",platform,31)})) : [], "danmaku", platform);
    if (path === "/api/stats/series") return series();
    if (path === "/api/publish") return publishTasks(platform);
    if (path === "/api/publish/published") return [];
    if (path === "/api/comment-rules/effective-policy") {
      const ruleCap = Number(url.searchParams.get("rule_daily_cap") || 0);
      const ruleGap = Math.max(1, Number(url.searchParams.get("rule_min_gap") || 90));
      const ruleReview = url.searchParams.get("rule_require_review") === "true";
      const xhsManual = platform === "xhs" && engineValues.xhs_comment_write_mode === "manual";
      const xhsReview = platform === "xhs" && Boolean(engineValues.xhs_comment_review_before_publish);
      return {
        policy: {
          platform, rule_daily_cap: ruleCap, account_daily_cap: 0, account_hourly_cap: 0,
          effective_min_gap_seconds: ruleGap, risk_write_limits_active: false,
          risk_comment_min_gap_seconds: 0, risk_comment_daily_cap: 0, risk_comment_hourly_cap: 0,
          legacy_comment_min_gap_seconds: 0, legacy_comment_daily_cap: 0,
          jitter_enabled: false, comment_jitter: 0, quiet_hours_enabled: false, active_hours: [8, 24],
          xhs_manual_only: xhsManual, xhs_review_forced: xhsReview,
          effective_review_required: ruleReview || xhsReview || xhsManual,
          global_recent_works: engineValues.comment_recent_works,
          global_recent_days: engineValues.comment_recent_days,
          ai_enabled: demoAiConfig.enabled, ai_route: demoAiConfig.resolved,
        },
        ai_channels: demoAiChannels,
        ai_presets: demoAiPresets,
        ai_default_preset_id: demoAiConfig.default_preset_id,
      };
    }
    if (path === "/api/comment-rules") return ["shipinhao", "rednote", "tiktok"].includes(platform) ? [] : commentRules(platform);
    if (path === "/api/comment-tasks/stats") {
      const rows = ["shipinhao", "rednote", "tiktok"].includes(platform) ? [] : commentTasks(platform);
      const draft = rows.filter(r => r.status === "draft").length;
      const pending = rows.filter(r => r.status === "pending").length;
      const done = rows.filter(r => r.status === "done").length;
      return {
        counts: { draft, pending, running: 0, uncertain: 0, done, failed: 0, canceled: 0 },
        total: rows.length, canceled_failed: 0, finished: done, draft, pending, done,
        removable: rows.length, protected: 0,
      };
    }
    if (path === "/api/comment-tasks") return ["shipinhao", "rednote", "tiktok"].includes(platform) ? [] : commentTasks(platform);
    if (path === "/api/transcripts/settings") return { ...demoTranscriptSettings };
    if (path === "/api/transcripts") {
      const sk = url.searchParams.get("source_kind") || "";
      const sid = Number(url.searchParams.get("source_id") || 0);
      const rec = demoTranscriptRecord({
        source_kind: sk || "monitor",
        source_id: sid || 101,
        platform: url.searchParams.get("platform") || "douyin",
      });
      return { items: [rec], latest: (sk && sid > 0) ? rec : null, total: 1, page: 1, page_size: 24, pages: 1 };
    }
    if (/^\/api\/transcripts\/\d+$/.test(path)) {
      const tid = Number(path.split("/").pop() || 901);
      return demoTranscriptRecord({ id: tid });
    }
    if (/^\/api\/transcripts\/batches\/\d+$/.test(path)) {
      const bid = Number(path.split("/").pop() || 1);
      return { id: bid, name: "在线演示批量文案提取", platform: "", source_kind: "monitor", items: [], preset_id: "clean_copy", total_count: 1, done_count: 1, failed_count: 0, skipped_count: 0, status: "done", cancel_requested: false, error: "" };
    }
    if (path === "/api/remix/settings") return demoRemixSettings;
    if (path === "/api/remix/voices") return { ok: true, ...demoRemixVoices };
    if (path === "/api/remix/recipes") return { items: demoRemixRecipes };
    if (path === "/api/remix/brand-kits") return { items: demoBrandKits };
    if (path === "/api/remix/projects") return { items: [demoRemixProject], total: 1, page: 1, page_size: 20, pages: 1 };
    if (/^\/api\/remix\/projects\/\d+\/canvas$/.test(path)) return { ok: true, graph: buildDemoRemixCanvasGraph(), tasks: [] };
    if (/^\/api\/remix\/projects\/\d+$/.test(path)) return demoRemixProject;
    if (path === "/api/remix/mediagen/tasks") return { items: [], page: 1, page_size: 20, total: 0, pages: 1, has_prev: false, has_next: false };
    if (path === "/api/remix/assets") {
      const kind = (url.searchParams.get("kind") || "").trim().toLowerCase();
      const q = (url.searchParams.get("q") || "").trim().toLowerCase();
      const filtered = demoRemixAssets.filter(a => (!kind || a.kind === kind) && (!q || `${a.name} ${a.prompt_dna}`.toLowerCase().includes(q)));
      const pageSize = Math.max(1, Number(url.searchParams.get("page_size") || 20));
      const total = filtered.length, pages = Math.max(1, Math.ceil(total / pageSize));
      const page = Math.max(1, Math.min(pages, Number(url.searchParams.get("page") || 1)));
      return { ok: true, items: filtered.slice((page - 1) * pageSize, page * pageSize), page, page_size: pageSize, total, pages, has_prev: page > 1, has_next: page < pages };
    }
    if (path === "/api/remix/jobs") return { items: [], page: 1, page_size: 20, total: 0, pages: 1, has_prev: false, has_next: false };
    if (/^\/api\/remix\/jobs\/\d+$/.test(path)) return { id: Number(path.split("/").pop() || 1), project_id: demoRemixProject.id, status: "done", progress: 100, phase_label: "在线演示占位任务", output_path: "" };
    if (path === "/api/remix/replicate/candidates") {
      return {
        items: contents("douyin").map((c, idx) => ({
          uid: `monitor:${c.id}`, source_kind: "monitor", source_id: c.id, platform: "douyin",
          title: c.desc, author_name: "示例创作者", like_count: c.like_count, comment_count: 28,
          duration_sec: 42, has_transcript: idx === 0, cover_url: c.cover_url || "",
        })),
      };
    }
    if (/^\/api\/accounts\/\d+\/channels\/publish-meta$/.test(path)) {
      return {
        collections: [
          { id: "demo_col_1", name: "城市露营 Vlog 合集（示例）", count: 12 },
          { id: "demo_col_2", name: "手机电影感剪辑教程（示例）", count: 8 },
        ],
        capabilities: {
          collection: true, mp_article: true, red_envelope: true,
          native_drama: true, mini_drama: true, miniapp: true, finder_drama: null, course: null,
        },
        mark_tags: ["无需标注", "含AI生成内容", "内容为虚构剧情，仅供娱乐", "个人观点，仅供参考", "内容包含营销广告"],
        link_types: [
          { value: "none", label: "不挂载链接", video_only: false },
          { value: "native_drama", label: "视频号剧集", video_only: true },
          { value: "mini_drama", label: "小程序短剧", video_only: true },
          { value: "miniapp", label: "小程序", video_only: false },
          { value: "finder_drama", label: "付费合集·剧集", video_only: true },
          { value: "course", label: "付费合集·课程", video_only: true },
          { value: "mp_article", label: "公众号文章", video_only: false },
          { value: "red_envelope", label: "红包封面", video_only: false },
        ],
      };
    }
    if (path === "/api/collections") {
      const pf = url.searchParams.get("platform") || "douyin";
      return [{
        id: 401, platform: pf, source_type: "keyword", source_name: "城市露营、手机剪辑",
        keywords: ["城市露营", "手机剪辑"], status: "done", content_count: 2, comment_count: 2,
        downloaded_count: 2, processed_keyword_count: 2, current_step: "已完成",
        account_id: platformAccount(pf).id, created_at: iso(3600) + "Z", finished_at: iso(1800) + "Z",
      }];
    }
    if (path === "/api/feed-tasks/capabilities") {
      return {
        platforms: [
          { platform: "douyin", label: "抖音", risk_level: "medium", risk_label: "中风险", transport_label: "签名 API 优先 / 隔离浏览器回退", min_interval_seconds: 2700, default_interval_seconds: 7200, default_schedule_mode: "manual", default_max_items: 20, max_items_cap: 40, daily_run_cap: 16, requires_account: true, channels: [{ value: "recommend", label: "首页推荐" }], note: "遇验证即停，不反复弹窗。" },
          { platform: "xhs", label: "小红书", risk_level: "high", risk_label: "高风险", transport_label: "可见置底隔离浏览器优先", min_interval_seconds: 5400, default_interval_seconds: 10800, default_schedule_mode: "manual", default_max_items: 15, max_items_cap: 30, daily_run_cap: 8, requires_account: true, channels: [{ value: "recommend", label: "发现页推荐" }], note: "仅采列表元数据以降低风控。" },
          { platform: "shipinhao", label: "视频号", risk_level: "high", risk_label: "微信本机通道", transport_label: "本机桌面微信零风控被动捕获优先", min_interval_seconds: 7200, default_interval_seconds: 14400, default_schedule_mode: "manual", default_max_items: 20, max_items_cap: 30, daily_run_cap: 6, requires_account: false, channels: [{ value: "recommend", label: "本机微信推荐流" }], note: "在电脑微信刷视频号首页即可自动捕获入库。" },
        ],
        channels_proxy: { running: true, state: "ready", ready_pages: 1, connected_pages: 1, passive_feed_batches: 3, passive_feed_items: 18 },
        shared_exit_warnings: [],
      };
    }
    if (path === "/api/feed-tasks/summary") {
      return { task_total: 3, task_active: 3, task_paused_risk: 0, work_total: 2, multi_account_works: 1, downloaded_works: 1, discovery_total: 3 };
    }
    if (path === "/api/feed-tasks") {
      return [
        { id: 701, platform: "douyin", platform_label: "抖音", account_id: 1, account_label: "演示抖音采集号", name: "抖音 · 演示采集号", feed_channel: "recommend", schedule_mode: "manual", enabled: true, interval_seconds: 7200, max_items_per_run: 20, daily_run_used: 2, daily_run_cap: 16, total_discovered: 38, last_scan_at: iso(1200) + "Z", risk_level: "medium", risk_label: "中风险", transport_label: "签名 API 优先 / 隔离浏览器回退" },
        { id: 702, platform: "shipinhao", platform_label: "视频号", account_id: 0, account_label: "本机微信通道", name: "本机微信视频号推荐流", feed_channel: "recommend", schedule_mode: "manual", enabled: true, interval_seconds: 14400, max_items_per_run: 20, daily_run_used: 0, daily_run_cap: 6, total_discovered: 18, last_scan_at: iso(900) + "Z", risk_level: "high", risk_label: "微信本机通道", transport_label: "本机桌面微信被动捕获优先" },
      ];
    }
    if (path === "/api/feed-works") {
      return {
        items: [
          { id: 801, platform: "douyin", platform_label: "抖音", item_id: "7400001", source_url: "https://www.douyin.com/video/7400001", desc: "极简桌面搭建与效率工具清单分享", media_type: "video", cover_url: "", author_name: "效率实验室", publish_time: Math.floor(Date.now() / 1000) - 7200, duration: 48, like_count: 12800, comment_count: 342, collect_count: 4120, share_count: 680, play_count: null, download_status: "skipped", has_local_media: false, first_seen_at: iso(3600) + "Z", last_seen_at: iso(600) + "Z", discovery_count: 2, distinct_account_count: 2, discovered_accounts: [{ account_id: 1, account_label: "抖音采集号 A", capture_mode: "active", discovered_at: iso(600) + "Z" }, { account_id: 2, account_label: "抖音采集号 B", capture_mode: "active", discovered_at: iso(3600) + "Z" }] },
          { id: 802, platform: "shipinhao", platform_label: "视频号", item_id: "1450002", source_url: "https://channels.weixin.qq.com/web/pages/feed?oid=1450002", desc: "本机微信被动捕获 · 实体店自然流获客复盘", media_type: "video", cover_url: "", author_name: "增长观察", publish_time: Math.floor(Date.now() / 1000) - 10800, duration: 92, like_count: 4320, comment_count: 156, collect_count: 890, share_count: 540, play_count: null, download_status: "done", has_local_media: true, first_seen_at: iso(900) + "Z", last_seen_at: iso(900) + "Z", discovery_count: 1, distinct_account_count: 1, discovered_accounts: [{ account_id: 0, account_label: "本机微信通道", capture_mode: "passive", discovered_at: iso(900) + "Z" }] },
        ],
        page: 1, page_size: 24, total: 2, pages: 1, has_prev: false, has_next: false,
      };
    }
    if (path === "/api/feed-works/insights") {
      return {
        summary: { work_total: 2, discovery_total: 3, account_count: 2, multi_account_works: 1, fresh_72h_works: 2, high_collect_works: 2, high_discuss_works: 2, avg_likes: 8560 },
        available_groups: [{ name: "效率工具组", color: "blue" }, { name: "实体获客组", color: "emerald" }],
        topics: [{ term: "效率工具", display_term: "#效率工具", kind: "hashtag", work_count: 1, account_count: 2, cooccur_count: 1, cooccur_rate: 1, fresh_count: 1, avg_likes: 12800, max_likes: 12800, avg_comments: 342, avg_collects: 4120, avg_collect_ratio: 0.32, heat_score: 82.4, platforms: ["douyin"] }],
        hashtags: [{ term: "效率工具", display_term: "#效率工具", kind: "hashtag", work_count: 1, account_count: 2, cooccur_count: 1, cooccur_rate: 1, fresh_count: 1, avg_likes: 12800, max_likes: 12800, avg_comments: 342, avg_collects: 4120, avg_collect_ratio: 0.32, heat_score: 82.4, platforms: ["douyin"] }],
        keywords: [{ term: "桌面搭建", display_term: "桌面搭建", kind: "keyword", work_count: 1, account_count: 2, cooccur_count: 1, cooccur_rate: 1, fresh_count: 1, avg_likes: 12800, max_likes: 12800, avg_comments: 342, avg_collects: 4120, avg_collect_ratio: 0.32, heat_score: 79.4, platforms: ["douyin"] }],
        breakouts: [{ id: 801, platform: "douyin", platform_label: "抖音", item_id: "7400001", desc: "极简桌面搭建与效率工具清单分享", author_name: "效率实验室", cover_url: "", source_url: "https://www.douyin.com/video/7400001", media_type: "video", duration: 48, like_count: 12800, comment_count: 342, collect_count: 4120, breakout_score: 88.5, collect_ratio: 0.32, comment_ratio: 0.027, signals: [{ key: "multi", label: "2 号共现", tone: "acc" }, { key: "high_collect", label: "高收藏干货", tone: "info" }], tracked_growth_watch_id: null }],
        account_profiles: [{ account_id: 1, platform: "douyin", platform_label: "抖音", account_label: "抖音采集号 A", group_name: "效率工具组", work_count: 1, discovery_count: 1, unique_work_count: 0, shared_work_count: 1, cooccur_rate: 1, avg_likes: 12800, median_likes: 12800, avg_duration: 48, fresh_72h_pct: 100, focus_pct: 100, focus_label: "样本积累中", top_hashtags: [{ term: "效率工具", count: 1 }], top_keywords: [] }],
        group_profiles: [{ group_name: "效率工具组", raw_group_name: "效率工具组", color: "blue", account_count: 2, work_count: 1, avg_likes: 12800, cooccur_works: 1, top_hashtags: [{ term: "效率工具", count: 1 }] }],
        overlap_pairs: [{ account_a_id: 1, account_a_label: "抖音采集号 A", account_b_id: 2, account_b_label: "抖音采集号 B", shared_works: 1, jaccard_pct: 100, same_group: true, group_label: "效率工具组", cross_platform: false }],
        duration_buckets: [{ key: "15_60s", label: "15 ~ 60 秒黄金段", work_count: 1, share_pct: 50, avg_likes: 12800 }, { key: "1_3m", label: "1 ~ 3 分钟中视频", work_count: 1, share_pct: 50, avg_likes: 4320 }],
      };
    }
    if (/^\/api\/feed-works\/\d+\/discoveries$/.test(path)) {
      const pageSize = Math.max(1, Number(url.searchParams.get("page_size") || 20));
      const items = [{ id: 1, account_id: 1, account_label: "抖音采集号 A", capture_mode: "active", feed_channel: "recommend", position: 3, metrics: { like_count: 12800, comment_count: 342 }, discovered_at: iso(600) + "Z" }];
      return { discoveries: items, page: 1, page_size: pageSize, total: items.length, pages: 1, has_prev: false, has_next: false };
    }
    if (/^\/api\/feed-works\/\d+\/media$/.test(path)) {
      return { media_type: "video", cover_url: "", medias: [], source_url: "" };
    }
    if (path === "/api/growth-watches/capabilities") {
      const allPfs = ["douyin", "xhs", "rednote", "kuaishou", "shipinhao", "tiktok", "bilibili", "instagram", "twitter", "facebook", "youtube"];
      const caps = {};
      for (const pf of allPfs) {
        caps[pf] = demoGrowthCaps[pf] || {
          account: { play_count: "supported", like_count: "supported", comment_count: "supported", collect_count: "partial", share_count: "partial", note: "在线演示模式示例能力表。" },
          creator: { play_count: "supported", like_count: "supported", comment_count: "supported", collect_count: "partial", share_count: "partial", note: "在线演示模式示例能力表。" },
          work: { play_count: "supported", like_count: "supported", comment_count: "supported", collect_count: "partial", share_count: "partial", note: "在线演示模式示例能力表。" },
        };
      }
      return {
        platforms: allPfs.map(key => ({ key, label: platformName[key] || key })),
        metrics: demoGrowthMetricSpecs,
        conditions: demoGrowthConditionSpecs,
        capabilities: caps,
        enrich_capabilities: {
          "youtube:account": "逐条拉取视频详情补全精确点赞量与评论数（频道列表默认仅含播放量）",
          "youtube:creator": "逐条拉取视频详情补全精确点赞量与评论数（频道列表默认仅含播放量）",
          "bilibili:creator": "逐条拉取稿件详情补全精确点赞、收藏与转发数（UP主空间列表默认不含）",
          "xhs:account": "尝试读取小红书创作平台「笔记管理」补全本账号观看数与审核状态",
        },
        interval_bounds: { min: 300, max: 86400, default: 1800 },
      };
    }
    if (path === "/api/growth-watches") {
      const pf = (url.searchParams.get("platform") || "").trim().toLowerCase();
      const scoped = pf && pf !== "all" ? demoGrowthWatches.filter(w => w.platform === pf) : demoGrowthWatches.slice();
      const kpi = {
        total_watches: scoped.length,
        active_watches: scoped.filter(w => w.enabled).length,
        paused_watches: scoped.filter(w => !w.enabled).length,
        error_watches: scoped.filter(w => w.last_error).length,
        tracked_works: scoped.reduce((s, w) => s + (w.tracked_work_count || 0), 0),
        total_snapshots: scoped.reduce((s, w) => s + (w.snapshot_count || 0), 0),
        alerts_24h: demoGrowthAlerts.filter(a => !pf || pf === "all" || a.platform === pf).length,
      };
      let rows = scoped;
      const enabledFilter = url.searchParams.get("enabled") || "";
      if (enabledFilter === "true") rows = rows.filter(w => w.enabled);
      else if (enabledFilter === "false") rows = rows.filter(w => !w.enabled);
      else if (enabledFilter === "error") rows = rows.filter(w => w.last_error);
      const q = (url.searchParams.get("q") || "").trim().toLowerCase();
      if (q) rows = rows.filter(w => `${w.display_title} ${w.target_id_ref} ${w.account_name} ${w.platform_label}`.toLowerCase().includes(q));
      const total = rows.length;
      if (url.searchParams.has("page")) {
        const pageSize = Math.max(1, Number(url.searchParams.get("page_size") || 20));
        const pages = Math.max(1, Math.ceil(total / pageSize));
        const page = Math.max(1, Math.min(pages, Number(url.searchParams.get("page") || 1)));
        return { kpi, items: rows.slice((page - 1) * pageSize, page * pageSize), page, page_size: pageSize, total, pages, has_prev: page > 1, has_next: page < pages };
      }
      return { kpi, items: rows, total };
    }
    if (path === "/api/growth-watches/alerts") {
      const pf = (url.searchParams.get("platform") || "").trim().toLowerCase();
      const wid = Number(url.searchParams.get("watch_id") || 0);
      let rows = demoGrowthAlerts.filter(a => (!pf || pf === "all" || a.platform === pf) && (!wid || a.watch_id === wid));
      const pageSize = Math.max(1, Number(url.searchParams.get("page_size") || url.searchParams.get("limit") || 20));
      const total = rows.length, pages = Math.max(1, Math.ceil(total / pageSize));
      const page = Math.max(1, Math.min(pages, Number(url.searchParams.get("page") || 1)));
      return { items: rows.slice((page - 1) * pageSize, page * pageSize), page, page_size: pageSize, total, pages, has_prev: page > 1, has_next: page < pages };
    }
    if (path === "/api/growth-watches/health-summary") {
      const pf = (url.searchParams.get("platform") || "").trim().toLowerCase();
      const scopedAccs = pf && pf !== "all" ? accounts.filter(a => a.platform === pf) : accounts;
      const items = scopedAccs.map(acc => {
        const w = demoGrowthWatches.find(x => x.scope_kind === "account" && x.account_id === acc.id) || null;
        return {
          account_id: acc.id, platform: acc.platform, platform_label: platformName[acc.platform] || acc.platform,
          display_name: acc.alias || acc.nickname || `账号 #${acc.id}`, avatar: "", status: acc.status || "active",
          account_role: acc.account_role || "hybrid", synced_works_count: 3, zero_play_count: 0, bad_status_count: 0,
          watch_id: w ? w.id : null, watch_enabled: Boolean(w && w.enabled), health_alert_enabled: Boolean(w && w.health_alert_enabled),
          enrich_detail_metrics: Boolean(w && w.enrich_detail_metrics), zero_play_hours: w ? w.zero_play_hours : 6.0,
          tracked_work_count: w ? w.tracked_work_count : 0, last_success_at: w ? w.last_success_at : null,
          can_enrich: acc.platform === "xhs" || acc.platform === "youtube",
        };
      });
      return {
        legacy_work_health_enabled: false,
        summary: {
          total_accounts: items.length,
          adopted_accounts: items.filter(x => x.watch_id != null).length,
          health_enabled_accounts: items.filter(x => x.health_alert_enabled).length,
          zero_play_works: 0, bad_status_works: 0,
        },
        items,
      };
    }
    if (/^\/api\/growth-watches\/\d+\/items\/[^/]+\/trend$/.test(path)) {
      const parts = path.split("/");
      const wid = Number(parts[3] || 901);
      const iid = decodeURIComponent(parts[5] || "");
      const list = demoGrowthTrackedByWatch[wid] || demoGrowthTrackedByWatch[901];
      const item = list.find(x => x.item_id === iid) || list[0];
      const points = buildDemoGrowthPoints(item);
      const available_metrics = demoGrowthMetricSpecs.map(m => m.key).filter(mk => points.some(p => p[mk] != null));
      return { item, available_metrics, points, alerts: demoGrowthAlerts.filter(a => a.watch_id === wid && a.item_id === item.item_id) };
    }
    if (/^\/api\/growth-watches\/\d+\/compare$/.test(path)) {
      const wid = Number(path.split("/")[3] || 901);
      const wanted = String(url.searchParams.get("item_ids") || "").split(",").map(s => s.trim()).filter(Boolean).slice(0, 5);
      const list = demoGrowthTrackedByWatch[wid] || demoGrowthTrackedByWatch[901];
      const picked = wanted.length ? list.filter(x => wanted.includes(x.item_id)) : list.slice(0, 2);
      return {
        watch_id: wid,
        days: Number(url.searchParams.get("days") || 30),
        series: picked.map(item => ({ item, points: buildDemoGrowthPoints(item) })),
      };
    }
    if (/^\/api\/growth-watches\/\d+$/.test(path)) {
      const wid = Number(path.split("/")[3] || 901);
      const watch = demoGrowthWatches.find(w => w.id === wid) || demoGrowthWatches[0];
      return {
        watch,
        items: demoGrowthTrackedByWatch[watch.id] || demoGrowthTrackedByWatch[901],
        alerts: demoGrowthAlerts.filter(a => a.watch_id === watch.id),
      };
    }
    if (/^\/api\/collections\/\d+\/contents$/.test(path)) {
      const pf = url.searchParams.get("platform") || "douyin";
      const rows = contents(pf).map((c, idx) => ({
        ...c, job_id: 401, keyword: idx === 0 ? "城市露营" : "手机剪辑",
        author_name: monitoredName[pf] || "示例创作者", comment_count: 1,
        source_url: "", local_medias: [], remote_medias: [],
      }));
      const pageSize = Math.max(1, Number(url.searchParams.get("page_size") || 20));
      const total = rows.length, pages = Math.max(1, Math.ceil(total / pageSize));
      const page = Math.max(1, Math.min(pages, Number(url.searchParams.get("page") || 1)));
      return { items: rows.slice((page - 1) * pageSize, page * pageSize), page, page_size: pageSize, total, pages, has_prev: page > 1, has_next: page < pages };
    }
    if (/^\/api\/collections\/\d+\/comments$/.test(path)) {
      const pf = url.searchParams.get("platform") || "douyin";
      let rows = comments(pf).map((c, idx) => ({
        ...c, job_id: 401, content_id: 101 + idx, comment_id: `DEMO_CC_${idx + 1}`,
        user_sec_uid: `DEMO_UID_${idx + 1}`, ip_label: idx === 0 ? "广东" : "上海",
        reply_to: idx === 1 ? "DEMO_CC_1" : "", source_keyword: idx === 0 ? "城市露营" : "手机剪辑",
        source_desc: "把普通的一天剪成一段小电影", source_author: monitoredName[pf] || "示例创作者", source_url: "",
      }));
      const q = (url.searchParams.get("q") || "").trim().toLowerCase();
      const rt = url.searchParams.get("reply_type") || "";
      if (q) rows = rows.filter(r => `${r.text} ${r.user_nickname} ${r.ip_label}`.toLowerCase().includes(q));
      if (rt === "top") rows = rows.filter(r => !r.reply_to);
      if (rt === "reply") rows = rows.filter(r => Boolean(r.reply_to));
      const pageSize = Math.max(1, Number(url.searchParams.get("page_size") || 20));
      const total = rows.length, pages = Math.max(1, Math.ceil(total / pageSize));
      const page = Math.max(1, Math.min(pages, Number(url.searchParams.get("page") || 1)));
      return { items: rows.slice((page - 1) * pageSize, page * pageSize), page, page_size: pageSize, total, pages, has_prev: page > 1, has_next: page < pages };
    }
    if (path === "/api/share-download/history") return shareHistory;
    if (/^\/api\/share-download\/history\/\d+\/preview$/.test(path)) return { media_type: "video", cover_url: "", medias: [] };
    if (path === "/api/notifications/meta") return { channel_types: ["feishu", "dingtalk", "bark", "telegram"], events: demoNotificationEvents };
    if (path === "/api/notifications/history") return {
      items: demoNotificationHistory,
      stats: { total_24h: demoNotificationHistory.length, ok_24h: demoNotificationHistory.filter(r => r.ok).length, failed_24h: demoNotificationHistory.filter(r => !r.ok).length },
    };
    if (path === "/api/notifications") return demoNotificationChannels;
    if (path === "/api/webhooks/meta") return {
      events: demoWebhookEventsMeta,
      headers: [
        { name: "X-CreatorHub-Event", desc: "事件类型，如 publish.completed / account.operation / webhook.test" },
        { name: "X-CreatorHub-Delivery", desc: "唯一事件投递 ID（可用于接收端幂等去重）" },
        { name: "X-CreatorHub-Timestamp", desc: "Unix 秒级时间戳" },
        { name: "X-CreatorHub-Signature-256", desc: "HMAC-SHA256 签名，格式 sha256=<hex(HMAC_SHA256(secret, raw_body))>" },
      ],
    };
    if (path === "/api/webhooks/stats") return { total_24h: 1, delivered_24h: 1, failed_24h: 0, skipped_24h: 0, pending_total: 0, failed_total: 0 };
    if (path === "/api/webhooks") return demoWebhookSubscriptions;
    if (path === "/api/webhook-events") return demoWebhookEventLogs;
    if (path === "/api/settings") {
      const dlInfo = demoDownloadDirInfo(demoGeneralSettings.download_dir);
      return {
        download_dir: dlInfo.configured_dir || "./data/media",
        download_dir_configured: dlInfo.configured_dir,
        download_dir_info: dlInfo,
        video_quality: demoGeneralSettings.video_quality,
        download_cover: demoGeneralSettings.download_cover,
        ai_enabled: demoAiConfig.enabled, ai_base_url: "", ai_model: demoAiConfig.resolved.model,
        ai_temperature: String(demoAiConfig.temperature), ai_prompt: demoAiConfig.custom_prompt,
        ai_api_key_set: false, ai_config: demoAiConfig, ai_channels: demoAiChannels,
      };
    }
    if (path === "/api/channels/protocol/status" || path === "/api/channels/protocol/config") return channelsProtoPayload();
    if (path === "/api/douyin/open-cli/status") return douyinCliPayload();
    if (path === "/api/channels/protocol/discover") return { endpoints: [], wechat_processes: [], bridge: channelsProtoPayload().bridge };
    if (path === "/api/settings/engine") return {
      values: { ...engineValues }, defaults: engineDefaults, saved_fields: [],
      restart_required_fields: ["active_accounts", "scan_concurrency", "worker_pool_size"],
      apply_scope: "next_operation",
    };
    if (path === "/api/settings/transport-matrix") return transportMatrix();
    if (path === "/api/hub/summary") return { works: 3, following: 20, fans: 168, dm: 4 };
    if (path === "/api/account-works") return contents(platform).map((item, index) => ({ ...item, id: 201 + index, item_id: item.aweme_id, play_count: 6800 - index * 1200, comment_count: 32 - index * 7, status: "正常" }));
    if (/^\/api\/account-works\/\d+\/comments$/.test(path)) {
      let rows = comments(platform).map((item, idx) => ({ ...item, ip_label: idx === 0 ? "广东" : "浙江", reply_to: idx === 1 ? "DEMO_PARENT" : "" }));
      const q = (url.searchParams.get("q") || "").trim().toLowerCase();
      const rt = url.searchParams.get("reply_type") || "";
      if (q) rows = rows.filter(r => `${r.text} ${r.user_nickname} ${r.ip_label}`.toLowerCase().includes(q));
      if (rt === "top") rows = rows.filter(r => !r.reply_to);
      if (rt === "reply") rows = rows.filter(r => Boolean(r.reply_to));
      if (url.searchParams.get("paginate") !== "true") return rows;
      const pageSize = Math.max(1, Number(url.searchParams.get("page_size") || 20));
      const total = rows.length, pages = Math.max(1, Math.ceil(total / pageSize));
      const page = Math.max(1, Math.min(pages, Number(url.searchParams.get("page") || 1)));
      return { items: rows.slice((page - 1) * pageSize, page * pageSize), total, page, page_size: pageSize, pages, has_prev: page > 1, has_next: page < pages, platform };
    }
    if (path === "/api/follows") return [{ id: 221, nickname: "示例好友", signature: "记录生活与创作", is_mutual: true, is_following: true, uid: "DEMO_UID", sec_uid: "DEMO_SEC_UID", avatar: "" }];
    if (path === "/api/dm/conversations") return [{ conv_id: "DEMO_CONVERSATION", peer_nickname: "示例联系人", peer_avatar: "", last_text: "最近一条消息预览", unread_count: 2, peer_uid: "DEMO_UID", peer_sec_uid: "DEMO_SEC_UID" }];
    if (path === "/api/dm/messages") return [{ id: 231, direction: "in", text: "你好，想了解一下这个功能。", create_time: now - 600 }, { id: 232, direction: "out", text: "你好，这里是在线演示界面。", create_time: now - 420 }];
    if (/^\/api\/account-stats\/\d+$/.test(path)) return { account: { follower_count: 1280, aweme_count: 56 }, fans_delta: 86, trend: [1120, 1148, 1175, 1204, 1232, 1260, 1280].map((follower_count, index) => ({ follower_count, date: index })), works: contents(platform).map((item) => ({ desc: item.desc, play_count: 6800, like_count: item.like_count, comment_count: 28, status: "正常" })) };
    if (path === "/api/dm/inbox") {
      const items = accounts.slice(0, 4).map((acc, idx) => ({
        id: 500 + idx, platform: acc.platform, account_id: acc.id, account_name: acc.nickname,
        conv_id: "DEMO_CONV_" + acc.id, peer_uid: "PEER_" + idx, peer_nickname: "合作咨询用户 " + (idx + 1),
        last_text: "你好，看到你的近期作品数据不错，想沟通商务推广档期。", last_time: now - idx * 900,
        unread_count: idx < 2 ? 2 - idx : 0, group_chat: false,
      }));
      return { items, unread: items.reduce((s, x) => s + x.unread_count, 0) };
    }
    if (path === "/api/matrix/overview") {
      const pfs = ["douyin", "xhs", "rednote", "kuaishou", "shipinhao", "tiktok", "bilibili", "instagram", "twitter", "facebook", "youtube"];
      const strip = pfs.map((pf, idx) => {
        const pfAccs = accounts.filter(a => a.platform === pf);
        return {
          platform: pf, accounts_total: pfAccs.length, accounts_active: pfAccs.length,
          accounts_invalid: 0, accounts_risk: 0, accounts_proxy_issue: 0, accounts_shared_proxy: 0, accounts_no_proxy: 0,
          followers_total: pfAccs.reduce((s, a) => s + (a.follower_count || 1280), 0),
          fans_delta: pfAccs.length ? 48 - idx * 4 : 0,
          monitors_enabled: pf === "shipinhao" ? 0 : 1,
          today_contents: pfAccs.length ? 6 - (idx % 3) : 0,
          today_comments: pfAccs.length ? 18 - (idx % 5) : 0,
          unread_dm: idx < 2 ? 2 - idx : 0, active_tasks: idx === 0 ? 1 : 0, failed_tasks: 0, blocked_tasks: 0,
        };
      });
      const s7 = series();
      const hot = ["douyin", "xhs", "bilibili", "instagram"].flatMap(pf => contents(pf).slice(0, 2).map(c => ({
        uid: `monitor:${pf}-${c.id}`, source_kind: "monitor", id: c.id, platform: pf,
        aweme_id: c.aweme_id, desc: c.desc, cover_url: c.cover_url || "", media_type: c.media_type,
        like_count: c.like_count, comment_count: c.comment_count || 26, author_name: "示例监控源",
        source_label: "主页作品监控", download_status: c.download_status, local_ready: c.download_status === "done",
        create_time: c.create_time, captured_at: c.captured_at,
      })));
      return {
        scope: url.searchParams.get("platform") || "all",
        platform_strip: strip,
        alerts: { invalid_accounts: 0, proxy_issues: 0, shared_proxy_accounts: 0, risk_accounts: 0, no_proxy_accounts: 0, unread_dm: 3, failed_tasks: 0, blocked_tasks: 0, active_tasks: 1, pending_reviews: 0, abnormal_works: 0 },
        totals: { accounts: accounts.length, active_accounts: accounts.length, followers: accounts.length * 1680, fans_delta: 186, monitors: 8, contents_total: 42, downloaded_total: 28, comments_total: 310, own_works_total: 24, today_contents: 19, today_comments: 64 },
        series_7d: { days: s7.days, contents: s7.contents, comments: s7.comments, publishes: [1, 2, 1, 3, 2, 4, 3] },
        hot_contents: hot,
        schedule_items: publishTasks("douyin").slice(0, 3).map(t => ({ ...t, account_name: "主IP·抖音号", group_name: "户外露营主IP" })),
      };
    }
    if (path === "/api/matrix/accounts") {
      const items = accounts.map((a, idx) => ({
        ...a, alias: idx < 3 ? `主IP-${a.nickname}` : "", display_name: idx < 3 ? `主IP-${a.nickname}` : a.nickname,
        group_name: idx < 4 ? "户外露营主IP" : "采集工具号池", tags: idx < 4 ? ["日更", "主力"] : ["采集池"],
        account_role: idx < 4 ? "publish" : "crawler", pinned: idx < 2, sort_order: idx,
        health_state: "healthy", follower_count: a.follower_count || 1680 + idx * 420, fans_delta: 36 - idx * 3,
        aweme_count: a.aweme_count || 28, unread_dm: idx < 2 ? 2 - idx : 0, monitor_count: 1,
        shared_proxy: false, shared_proxy_count: a.has_proxy ? 1 : 0, cross_platform_shared: false, proxy_warnings: [],
        ip_matches_exit: true, browser_open: idx === 0, worker_running: false, profile_isolated: true,
        tasks: { total: 0, pending: 0, running: 0, blocked: 0, failed: 0 },
      }));
      return {
        items,
        groups: [
          { id: 1, name: "户外露营主IP", color: "blue", description: "抖音+小红书+B站跨平台同步矩阵", preferred_country: "CN", sort_order: 0 },
          { id: 2, name: "采集工具号池", color: "amber", description: "专供关键词与评论监控轮询", preferred_country: "CN", sort_order: 1 },
        ],
        all_tags: ["主力", "日更", "采集池"],
      };
    }
    if (path === "/api/matrix/hub-analytics") {
      const ranked = accounts.map((a, idx) => ({
        id: a.id, platform: a.platform, display_name: a.nickname, nickname: a.nickname, alias: "",
        avatar: a.avatar || "", douyin_id: a.douyin_id || "", group_name: idx < 4 ? "户外露营主IP" : "采集工具号池",
        account_role: idx < 4 ? "publish" : "crawler", pinned: idx < 2, status: "active",
        follower_count: 2400 + idx * 510, fans_delta: 42 - idx * 4, aweme_count: 18 + idx * 2,
        works_synced: 6, recent_7d_works: 3, plays_total: 18600 + idx * 2100, likes_total: 1420 + idx * 180,
        comments_total: 168, zero_play_count: 0, abnormal_count: 0, unread_dm: idx < 2 ? 1 : 0,
      }));
      const worksItems = contents("douyin").map((c, idx) => ({
        id: 600 + idx, platform: idx % 2 === 0 ? "douyin" : "xhs", account_id: accounts[0]?.id || 1,
        account_name: accounts[0]?.nickname || "示例账号", account_avatar: "", group_name: "户外露营主IP",
        item_id: c.aweme_id, desc: c.desc, media_type: c.media_type, cover_url: c.cover_url || "",
        create_time: c.create_time, play_count: 9200 - idx * 1100, like_count: c.like_count, comment_count: 34, collect_count: 19,
        status: "正常", zero_play_alerted: false, status_alerted: "",
      }));
      return {
        kpi: { accounts_count: ranked.length, followers_total: ranked.reduce((s, x) => s + x.follower_count, 0), fans_delta_total: 168, works_total: 86, plays_total: 128000, likes_total: 9600, comments_total: 840, abnormal_works_total: 0, unread_dm_total: 2 },
        accounts: ranked,
        works: { items: worksItems, total: worksItems.length, page: 1, page_size: 24, pages: 1 },
      };
    }
    if (path === "/api/matrix/media-hub") {
      const pfParam = (url.searchParams.get("platform") || "all").trim().toLowerCase();
      const validPf = pfParam && pfParam !== "all" && platformName[pfParam] ? pfParam : "";
      const targetPfs = validPf ? [validPf] : ["douyin", "xhs", "bilibili", "kuaishou"];
      const allItems = [];
      targetPfs.forEach((pf, pfIdx) => {
        contents(pf).forEach((c, idx) => {
          const itemId = c.id + pfIdx * 10;
          const hasTr = pf === "douyin" && idx === 0;
          allItems.push({
            uid: `monitor:${itemId}`, source_kind: "monitor", id: itemId, platform: pf, aweme_id: c.aweme_id,
            desc: c.desc, author_name: monitoredName[pf] || "示例创作者", group_name: "行业精选", source_label: "主页作品监控",
            media_type: c.media_type, cover_url: c.cover_url || "", duration: c.duration || 42,
            like_count: c.like_count, comment_count: 28 - idx * 6, play_count: 0, download_status: c.download_status,
            local_ready: c.download_status === "done", local_path: c.local_path || "", create_time: c.create_time, captured_at: c.captured_at,
            transcript_id: hasTr ? 901 : null,
            transcript_status: hasTr ? "done" : "",
            transcript_preset: hasTr ? "viral_breakdown" : "",
            transcript_error: "",
            transcript_source: hasTr ? "subtitle_native" : "",
          });
        });
      });
      shareHistory
        .filter(s => !validPf || s.platform === validPf)
        .forEach(s => {
          allItems.push({
            uid: `share:${s.id}`, source_kind: "share", id: s.id, platform: s.platform, aweme_id: s.item_id,
            desc: s.title, author_name: s.author || "示例创作者", group_name: "", source_label: "链接下载",
            media_type: s.media_type || "video", cover_url: "", duration: s.duration || 0,
            like_count: s.like_count || 0, comment_count: s.comment_count || 0, play_count: 0, download_status: s.status || "done",
            local_ready: s.status === "done", local_path: s.output_dir || "data/media/demo", create_time: s.create_time || now - 1800, captured_at: s.created_at + "Z",
            transcript_id: null, transcript_status: "", transcript_preset: "", transcript_error: "", transcript_source: "",
          });
        });
      if (!validPf || validPf === demoRemixProject.target_platform) {
        allItems.push({
          uid: `remix:${demoRemixProject.id}`, source_kind: "remix", id: demoRemixProject.id, platform: demoRemixProject.target_platform, aweme_id: `remix_${demoRemixProject.id}`,
          desc: demoRemixProject.title, author_name: "二创工坊", group_name: demoRemixProject.recipe_id, source_label: "二创成品",
          media_type: "video", cover_url: "", duration: Math.round(demoRemixProject.source_duration_sec || 42),
          like_count: 0, comment_count: 0, play_count: 0, download_status: "done",
          local_ready: true, local_path: "media/remix/demo-output.mp4", create_time: now - 300, captured_at: demoRemixProject.updated_at,
          transcript_id: null, transcript_status: "", transcript_preset: "", transcript_error: "", transcript_source: "",
        });
      }
      const visibleItems = allItems.filter(it => !demoDeletedMediaUids.has(it.uid));
      const sourceCounts = { monitor: 0, collection: 0, own: 0, share: 0, local: 0, remix: 0 };
      visibleItems.forEach(it => {
        if (Object.prototype.hasOwnProperty.call(sourceCounts, it.source_kind)) sourceCounts[it.source_kind] += 1;
      });
      const srcParam = (url.searchParams.get("source_kind") || "all").trim().toLowerCase();
      const mediaTypeParam = (url.searchParams.get("media_type") || "").trim().toLowerCase();
      const localOnly = url.searchParams.get("local_only") === "true";
      const transcriptOnly = url.searchParams.get("transcript_only") === "true";
      const minLikes = Math.max(0, Number(url.searchParams.get("min_likes") || 0));
      const q = (url.searchParams.get("q") || "").trim().toLowerCase();
      const sort = (url.searchParams.get("sort") || "latest").trim().toLowerCase();
      let items = visibleItems.filter(it => {
        if (srcParam !== "all" && it.source_kind !== srcParam) return false;
        if ((mediaTypeParam === "video" || mediaTypeParam === "images") && it.media_type !== mediaTypeParam) return false;
        if (localOnly && !it.local_ready) return false;
        if (transcriptOnly && it.transcript_status !== "done") return false;
        if (minLikes > 0 && Number(it.like_count || 0) < minLikes) return false;
        if (q && !`${it.desc} ${it.author_name} ${it.group_name} ${it.aweme_id}`.toLowerCase().includes(q)) return false;
        return true;
      });
      if (sort === "likes_desc") items.sort((a, b) => (b.like_count - a.like_count) || (b.create_time - a.create_time));
      else if (sort === "comments_desc") items.sort((a, b) => (b.comment_count - a.comment_count) || (b.like_count - a.like_count));
      else if (sort === "publish_desc") items.sort((a, b) => b.create_time - a.create_time);
      else items.sort((a, b) => Date.parse(b.captured_at) - Date.parse(a.captured_at));
      const pageSize = Math.max(1, Math.min(120, Number(url.searchParams.get("page_size") || 24)));
      const total = items.length;
      const pages = Math.max(1, Math.ceil(total / pageSize));
      const page = Math.max(1, Math.min(pages, Number(url.searchParams.get("page") || 1)));
      return {
        items: items.slice((page - 1) * pageSize, page * pageSize),
        total,
        page,
        page_size: pageSize,
        pages,
        source_counts: { all: visibleItems.length, ...sourceCounts },
      };
    }
    if (path === "/api/matrix/media-hub/detail") {
      const base = contents("douyin")[0] || { id: 1, desc: "示例作品详情文案", cover_url: "", like_count: 520 };
      const reqId = Number(url.searchParams.get("id") || base.id);
      const reqKind = url.searchParams.get("source_kind") || "monitor";
      if (reqKind === "remix") {
        return {
          source_kind: "remix", id: reqId, platform: demoRemixProject.target_platform, aweme_id: `remix_${reqId}`,
          desc: demoRemixProject.title, cover_url: "", media_type: "video",
          like_count: 0, comment_count: 0, local_path: "media/remix/demo-output.mp4", local_file_paths: ["media/remix/demo-output.mp4"],
          local_medias: [], remote_medias: [], source_url: "", can_repost: true,
          transcript: null,
          comments: [],
        };
      }
      if (reqKind === "share") {
        const sh = shareHistory.find(s => Number(s.id) === reqId) || shareHistory[0];
        return {
          source_kind: "share", id: reqId, platform: sh.platform, aweme_id: sh.item_id,
          desc: sh.title, cover_url: "", media_type: sh.media_type || "video",
          like_count: sh.like_count || 0, comment_count: sh.comment_count || 0, local_path: sh.output_dir || "data/media/demo", local_file_paths: (sh.files || []).map(f => f.path),
          local_medias: [], remote_medias: [], source_url: sh.source_url || "", can_repost: true,
          transcript: demoTranscriptRecord({ source_kind: "share", source_id: reqId, platform: sh.platform, title: sh.title }),
          comments: comments(sh.platform).slice(0, 5),
        };
      }
      return {
        source_kind: reqKind, id: reqId, platform: "douyin", aweme_id: "DEMO_WORK_001",
        desc: base.desc, cover_url: base.cover_url || "", media_type: base.media_type || "video",
        like_count: base.like_count, comment_count: 12, local_path: "data/media/demo", local_file_paths: ["data/media/demo/work-001.mp4"],
        local_medias: [], remote_medias: [], source_url: "", can_repost: true,
        transcript: demoTranscriptRecord({ source_kind: reqKind, source_id: reqId }),
        comments: comments("douyin").slice(0, 5),
      };
    }
    if (/^\/api\/contents\/\d+\/media$/.test(path)) return { media_type: "images", cover_url: "", medias: [] };
    if (path === "/api/diagnostics/logs") {
      const lvl = (url.searchParams.get("level") || "warn").toLowerCase();
      const q = (url.searchParams.get("q") || "").trim().toLowerCase();
      const allEntries = [
        { timestamp: "2026-04-20 17:42:18.312", level: "WARNING", logger: "risk", req_id: "", message: "账号 #2 触发平台频控冷却保护，已暂停自动写操作 30 分钟 (xsec_token=[REDACTED])", exception: "" },
        { timestamp: "2026-04-20 17:38:05.104", level: "INFO", logger: "publish.xhs", req_id: "8f31c2a9", message: "发布任务 #18(xhs, 账号#1) 已完成", exception: "" },
        { timestamp: "2026-04-20 17:30:11.882", level: "INFO", logger: "engine", req_id: "", message: "小红书监控扫描(target=3, kind=creator): 候选=12 新增=2 详情=2 过滤=0", exception: "" },
        { timestamp: "2026-04-20 17:20:01.045", level: "INFO", logger: "startup", req_id: "", message: "服务初始化就绪 (backend=local | runtimes=1 | persisted=risk,engine) | logs=./logs", exception: "" },
      ];
      const filtered = allEntries.filter(item => {
        if (lvl === "error" && item.level !== "ERROR") return false;
        if (lvl === "warn" && !["WARNING", "ERROR"].includes(item.level)) return false;
        if (q && !`${item.logger} ${item.message}`.toLowerCase().includes(q)) return false;
        return true;
      });
      return {
        log_dir: "./logs",
        level: demoDiagLevel,
        total_bytes: 48640,
        files: [{ name: "app.log", size_bytes: 42496 }, { name: "error.log", size_bytes: 6144 }],
        memory_counts: { total: allEntries.length, warnings: 1, errors: 0 },
        source: url.searchParams.get("source") || "memory",
        entries: filtered,
      };
    }
    if (path === "/api/risk-control/config") return demoRiskConfig;
    if (path === "/api/risk-control/summary") {
      const rc = demoRiskConfig.risk_control, sc = demoRiskConfig.schedule;
      const activeModules = [];
      if (rc.enabled) {
        if (rc.cooldown_enabled) activeModules.push("cooldown");
        if (rc.write_limits_enabled) activeModules.push("write_limits");
        if (rc.pacing_enabled) activeModules.push("pacing");
        if (sc.quiet_hours_enabled) activeModules.push("quiet_hours");
        if (rc.network_guard_enabled) activeModules.push("network_guard");
        if (rc.jitter_enabled) activeModules.push("jitter");
      }
      if (sc.native_write_gate_enabled) activeModules.push("native_write_gate");
      const rawPlatform = url.searchParams.get("platform") || "";
      const scoped = rawPlatform && rawPlatform !== "all" ? accounts.filter(a => a.platform === rawPlatform) : accounts;
      return {
        total: scoped.length,
        counts: { normal: scoped.length, cooldown: 0, recovering: 0, auth_invalid: 0, proxy_error: 0, network_circuit: 0, write_paused: 0, verification_required: 0, network_backoff: 0 },
        abnormal: 0, risk_events_today: 0, blocked_tasks: 0,
        policy_enabled: rc.enabled, mode: rc.mode, active_modules: activeModules,
        quiet_hours_enabled: sc.quiet_hours_enabled, native_write_gate_enabled: sc.native_write_gate_enabled,
        sampled_at: new Date().toISOString(),
      };
    }
    if (path === "/api/risk-control/accounts") {
      const rawPlatform = url.searchParams.get("platform") || "";
      const scoped = rawPlatform && rawPlatform !== "all" ? accounts.filter(a => a.platform === rawPlatform) : accounts;
      return scoped.map(a => ({
        account_id: a.id, platform_account_id: a.douyin_id || a.sec_uid, platform_account_id_label: "账号 ID",
        nickname: a.nickname, platform: a.platform, account_status: a.status,
        status: "normal", status_label: "正常", status_tone: "success", risk_level: 0,
        reason: "未检测到风险信号", cooldown_until: null, cooldown_remaining_seconds: 0,
        next_probe_at: null, recovery_successes: 0, recovery_target: 3, last_risk_at: null,
        last_operation_at: null, manual_review_required: false, retry_not_before: null,
        operation_not_before: null, session_rest_until: null, session_operation_count: 0,
        last_operation_kind: "", proxy: a.has_proxy ? "127.0.0.1:****" : "", proxy_status: a.has_proxy ? "ok" : "direct",
        proxy_warning: "", network_key: a.has_proxy ? "proxy:demo" : "direct",
        queued_tasks: { collections: 0, publishes: 0, comments: 0, actions: 0, total: 0 },
        blocked_tasks: 0, blocked_signals: {}, task_next_allowed_at: null, latest_block_reason: "",
      }));
    }
    if (path === "/api/diagnostics/summary") {
      return { app_version: "demo", run_mode: "preview", logging: { level: demoDiagLevel, total_bytes: 48640 } };
    }
    return [];
  }

  function actionData(path, rawBody) {
    let body = {};
    if (typeof rawBody === "string" && rawBody.trim()) {
      try { body = JSON.parse(rawBody); } catch (_) {}
    }
    if (path === "/api/external-browsers/adspower/test") {
      return { ok: true, message: "在线演示：AdsPower Local API 示例连通（真实接管请在本地运行并打开 AdsPower）" };
    }
    if (path === "/api/external-browsers/adspower/import-account") {
      return {
        ok: true,
        account: {
          id: 99,
          platform: body.platform || "xhs",
          nickname: body.profile_name || "AdsPower 示例账号",
          browser_backend: "adspower",
          external_profile_id: body.profile_id || "demo-ads-xhs-01",
          external_profile_name: body.profile_name || "AdsPower 示例环境",
          account_role: body.account_role || "publish",
        },
      };
    }
    if (path === "/api/task-queue/batch-stop") {
      const items = Array.isArray(body.items) ? body.items : [];
      return { ok: true, stopped: items, skipped: [], stopped_count: items.length, skipped_count: 0 };
    }
    if (path === "/api/task-queue/batch-delete") {
      const items = Array.isArray(body.items) ? body.items : [];
      return {
        ok: true,
        deleted: items.map(it => ({ queue_type: it.queue_type, id: it.id, outcome: "removed" })),
        skipped: [],
        deleted_count: items.length,
        removed: items.length,
        archived: 0,
        stopped: 0,
        skipped_count: 0,
      };
    }
    if (path === "/api/task-queue/clear") {
      return {
        ok: true,
        platform: body.platform || "all",
        queue_type: body.queue_type || "",
        scope: body.scope || "stuck",
        cleared: 0,
        deleted: 0,
        stopped: 0,
        archived: 0,
        resolved_uncertain: 0,
        skipped_protected: 0,
      };
    }
    if (path === "/api/douyin/open-cli/install") {
      demoDouyinCli.installed = true;
      demoDouyinCli.enabled = true;
      return { ok: true, version: demoDouyinCli.version, binary_path: demoDouyinCli.binary_path, status: douyinCliPayload() };
    }
    if (/^\/api\/douyin\/open-cli\/accounts\/\d+\/probe$/.test(path)) {
      const aid = Number(path.split("/")[5] || 1);
      const acc = accounts.find(a => a.id === aid) || accounts[0];
      return {
        ok: true,
        account: { id: acc.id, nickname: acc.nickname, douyin_id: acc.douyin_id },
        checks: [
          { key: "works", label: "本账号作品列表", ok: true, detail: "抽检获取到 5 条作品" },
          { key: "video_text", label: "视频文案直取", ok: true, detail: "可正常直取（抽检 186 字）" },
          { key: "scopes", label: "作品列表 / 文案直取授权", ok: true, detail: "已授予本账号作品同步与视频文案直取权限" },
        ],
      };
    }
    if (/^\/api\/douyin\/open-cli\/accounts\/\d+\/auth\/(begin|complete)$/.test(path)) {
      const aid = Number(path.split("/")[5] || 1);
      const acc = accounts.find(a => a.id === aid) || accounts[0];
      demoDouyinCli.authorized_ids.add(aid);
      return { ok: true, status: "logged_in", account: { id: acc.id, nickname: acc.nickname } };
    }
    if (/^\/api\/douyin\/open-cli\/accounts\/\d+\/auth\/logout$/.test(path)) {
      const aid = Number(path.split("/")[5] || 1);
      demoDouyinCli.authorized_ids.delete(aid);
      return { ok: true, logged_in: false };
    }
    if (path === "/api/channels/protocol/probe") return { ok: false, ready: false, configured: false, error: "在线演示模式不连接本机微信进程" };
    if (path === "/api/channels/protocol/proxy/start") {
      channelsProto.ca_trusted = true;
      channelsProto.proxy_running = true;
      channelsProto.proxy_enabled = true;
      channelsProto.connection_mode = "proxy";
      return { ok: true, cert_installed_now: false, ...getData(new URL("/api/channels/protocol/status", window.location.href)) };
    }
    if (path === "/api/channels/protocol/proxy/stop") {
      channelsProto.proxy_running = false;
      channelsProto.proxy_enabled = false;
      channelsProto.connection_mode = "none";
      return { ok: true, ...getData(new URL("/api/channels/protocol/status", window.location.href)) };
    }
    if (path === "/api/channels/protocol/wechat/open") {
      return { ok: true, message: "在线演示模式：真实桌面环境会自动唤起电脑微信", proxy: channelsProtoPayload().proxy };
    }
    if (path === "/api/channels/protocol/wechat/restart") {
      return { ok: true, message: "在线演示模式：真实桌面环境会自动重启电脑微信以应用代理", proxy: channelsProtoPayload().proxy };
    }
    if (path === "/api/channels/protocol/proxy/cert/install") {
      channelsProto.ca_trusted = true;
      return { ok: true, message: "演示模式已模拟信任本地 CA", ...getData(new URL("/api/channels/protocol/status", window.location.href)) };
    }
    if (path === "/api/channels/protocol/proxy/cert/uninstall") {
      channelsProto.ca_trusted = false;
      return { ok: true, message: "演示模式已移除根证书信任", ...getData(new URL("/api/channels/protocol/status", window.location.href)) };
    }
    if (path === "/api/channels/protocol/config" || path === "/api/channels/protocol/bridge/start" || path === "/api/channels/protocol/bridge/stop") {
      return getData(new URL("/api/channels/protocol/status", window.location.href));
    }
    if (path === "/api/targets/detect") {
      const text = String(body.raw_input || "").trim();
      const pf = String(body.platform || "douyin").toLowerCase();
      const isVideo = /\/video\/|\/explore\/|\/short-video\/|\/BV[0-9A-Za-z]+|\/status\/|\/p\/|\/reel\/|\/watch|youtu\.be\/|\/shorts\//i.test(text);
      const isUser = /\/user\/|\/profile\/|space\.bilibili\.com\/|\/@[^/\s]+|\/channel\/|\/groups\//i.test(text);
      const target_kind = isVideo ? "video" : isUser ? "user" : "unknown";
      const kind_label = target_kind === "video" ? "单条作品" : target_kind === "user" ? "创作者主页" : "";
      const is_bili_opus = pf === "bilibili" && (/\/opus\//i.test(text) || /t\.bilibili\.com/i.test(text));
      return {
        ok: Boolean(text), mismatch: false, platform: pf, platform_name: platformName[pf] || pf,
        cleaned: text, resolved_url: text, short_expanded: false,
        target_kind, kind_label, can_extract_creator: false, is_bili_opus, links: [],
      };
    }
    if (path === "/api/share-download/links") return { count: 1, links: [{ platform: "douyin", host: "v.douyin.com", url: "https://v.douyin.com/DEMO/" }] };
    if (path === "/api/share-download/jobs") return { id: "demo-share-1", status: "completed", total: 1, done: 1 };
    if (path === "/api/share-download") return { ok: true, results: [{ ok: true, platform: "douyin", title: "示例作品", author: "示例创作者", media_type: "video", media_count: 1, output_dir: "data/media/demo", files: [] }] };
    if (path === "/api/matrix/batch-jobs") {
      const ids = Array.isArray(body.account_ids) ? body.account_ids : [];
      const labels = { test_proxy: "批量检测代理与出口", refresh_profile: "批量刷新资料与登录态", delete_accounts: "批量删除账号" };
      return { id: "demo-batch-1", label: labels[body.action] || "批量任务", total: ids.length, concurrency: 2, status: "completed" };
    }
    if (path === "/api/progress/clear-finished") return { ok: true, cleared: 0 };
    if (/^\/api\/progress\/tasks\/.+\/cancel$/.test(path)) return { ok: true };
    if (/^\/api\/publish\/\d+\/enqueue$/.test(path)) return { ok: true, status: "pending" };
    if (/^\/api\/comment-rules\/\d+\/preview$/.test(path)) {
      return {
        ok: true, dry_run: true, candidates: 3, matched: 1, skipped: { dup: 1, filter: 1 },
        items: [{
          aweme_id: "DEMO_WORK_001", target_comment_id: "DEMO_COMMENT", target_nick: "示例用户",
          source_text: "这条视频拍得太治愈了，期待更新！", work_desc: "周末城市漫游路线分享",
          content: "谢谢喜欢呀，下期准备分享详细攻略～", content_source: "template",
        }],
      };
    }
    if (/^\/api\/comment-rules\/\d+\/duplicate$/.test(path)) return { ...commentRules("douyin")[0], id: 62, name: "示例自动回复规则（副本）" };
    if (/^\/api\/comment-tasks\/\d+\/regenerate$/.test(path)) return { ok: true, content: "感谢支持，后续会持续更新更多实用内容！", content_source: "template" };
    if (path === "/api/comment-tasks/batch-cancel") return { ok: true, canceled: 1 };
    if (path === "/api/comment-tasks/batch-delete" || path === "/api/publish/batch-delete") {
      const ids = Array.isArray(body.ids) ? body.ids.map(Number).filter(n => n > 0) : [];
      return { ok: true, deleted: ids.length, archived: 0, removed: ids.length, skipped: 0, skipped_ids: [] };
    }
    if (path === "/api/comment-tasks/clear" || path === "/api/publish/clear") {
      return { ok: true, platform: body.platform || "all", scope: body.scope || "finished", cleared: 1, archived: 0, removed: 1, skipped_protected: 0 };
    }
    if (path === "/api/contents/batch-download" || /^\/api\/collections\/\d+\/contents\/batch-download$/.test(path)) {
      const ids = Array.isArray(body.ids) ? body.ids.map(Number).filter(n => n > 0) : [];
      return { ok: true, queued: ids.length, queued_ids: ids, skipped_done: 0, skipped_running: 0, missing: 0 };
    }
    if (/^\/api\/collections\/\d+\/contents\/\d+\/download$/.test(path)) {
      return { ok: true, status: "done", local_path: "data/media/demo/collection-001.mp4" };
    }
    if (path === "/api/transcripts/test-asr") {
      return { ok: false, error: "在线演示模式不连接外部语音转写接口，请在本地运行后测试" };
    }
    if (path === "/api/transcripts/test-setup") {
      return {
        ok: false,
        asr: { ok: true, skipped: true, detail: "在线演示：免语音接口演示模式" },
        llm: { ok: false, error: "在线演示模式不连接外部模型，请在本地运行后自检" },
        detail: "在线演示模式不连接外部接口",
        error: "在线演示模式不连接外部模型，请在本地运行后自检",
      };
    }
    if (path === "/api/transcripts/extract" || path === "/api/transcripts/extract-upload") {
      const rec = demoTranscriptRecord({
        source_kind: body.source_kind || (path.endsWith("upload") ? "local" : "monitor"),
        source_id: Number(body.source_id || 101),
        analysis_preset: body.preset_id || "viral_breakdown",
      });
      return { queued: true, already_running: false, reused_transcript: true, transcript: rec };
    }
    if (/^\/api\/transcripts\/\d+\/reanalyze$/.test(path)) {
      const tid = Number(path.split("/")[3] || 901);
      return { queued: true, already_running: false, transcript: demoTranscriptRecord({ id: tid, analysis_preset: body.preset_id || "viral_breakdown" }) };
    }
    if (/^\/api\/transcripts\/\d+\/cancel$/.test(path)) {
      const tid = Number(path.split("/")[3] || 901);
      return { ok: true, transcript: demoTranscriptRecord({ id: tid, status: "canceled" }) };
    }
    if (path === "/api/transcripts/batch") {
      const items = Array.isArray(body.items) ? body.items : [];
      const count = items.length || 1;
      return {
        queued: true,
        batch: { id: 1, name: body.name || `批量文案提取（${count} 条）`, platform: "", source_kind: "mixed", items, preset_id: body.preset_id || "clean_copy", total_count: count, done_count: count, failed_count: 0, skipped_count: 0, status: "done", cancel_requested: false, error: "" },
      };
    }
    if (/^\/api\/transcripts\/batches\/\d+\/cancel$/.test(path)) {
      const bid = Number(path.split("/")[4] || 1);
      return { ok: true, batch: { id: bid, status: "canceled", total_count: 1, done_count: 0, failed_count: 0, skipped_count: 0, cancel_requested: true } };
    }
    if (path === "/api/matrix/media-hub/delete") {
      const items = Array.isArray(body.items) ? body.items : [];
      let deleted = 0;
      for (const it of items) {
        const sk = String(it && it.source_kind || "").trim().toLowerCase();
        const sid = Number(it && it.id || 0);
        if (sk && sid > 0) {
          demoDeletedMediaUids.add(`${sk}:${sid}`);
          deleted += 1;
        }
      }
      return { ok: true, deleted, files_removed: body.with_files === false ? 0 : deleted };
    }
    if (/^\/api\/collections\/\d+\/retry$/.test(path)) {
      const jid = Number(path.split("/")[3] || 1);
      return { ok: true, id: jid, status: "pending", browser_synced: false };
    }
    if (path === "/api/collections/batch-delete") {
      const ids = Array.isArray(body.ids) ? body.ids.map(Number).filter(n => n > 0) : [];
      return { ok: true, deleted: ids.length, deleted_ids: ids, skipped_running: [] };
    }
    if (path === "/api/monitors/batch-delete" || path === "/api/comment-watches/batch-delete" || path === "/api/danmaku-watches/batch-delete") {
      const ids = Array.isArray(body.ids) ? body.ids.map(Number).filter(n => n > 0) : [];
      return { ok: true, deleted: ids.length };
    }
    if (path === "/api/accounts/keepalive-all") return { ok: true, platform: "all", queued: accounts.length, pending_total: accounts.length };
    if (/^\/api\/accounts\/\d+\/keepalive$/.test(path)) return { ok: true, status: "active", refreshed: false, message: "在线演示：会话状态正常" };
    if (path === "/api/settings/download-dir/inspect") {
      return demoDownloadDirInfo(body.path);
    }
    if (path === "/api/settings/download-dir/pick") {
      return { ok: false, canceled: false, supported: false, error: "在线演示模式不支持调用本机文件夹选择弹窗，请在本地运行 CreatorHub 后使用。" };
    }
    if (path === "/api/settings/download-dir/open") {
      const dlInfo = demoDownloadDirInfo(body.path || demoGeneralSettings.download_dir);
      return { ok: true, path: dlInfo.effective_dir, note: "在线演示模式仅预览路径" };
    }
    if (path === "/api/publish/preflight" || path === "/api/matrix/publish-preflight") {
      const isMatrix = path === "/api/matrix/publish-preflight";
      const ids = isMatrix
        ? (Array.isArray(body.account_ids) && body.account_ids.length ? body.account_ids : [accounts[0].id])
        : [Number(body.account_id || accounts[0].id)];
      const stagger = isMatrix ? Math.max(0, Number(body.stagger_minutes || 0)) : 0;
      const rows = ids.map((aid, idx) => {
        const acc = accounts.find(a => a.id === Number(aid)) || accounts[0];
        const pf = acc ? acc.platform : (body.platform || "douyin");
        const visList = DEMO_PUBLISH_VISIBILITIES[pf] || ["public"];
        const vis = visList.includes(body.visibility) ? body.visibility : visList[0];
        const mediaPaths = Array.isArray(body.media_paths) ? body.media_paths : [];
        const draft = Boolean(body.save_as_draft);
        return {
          account_id: acc ? acc.id : Number(aid),
          platform: pf,
          name: acc ? (acc.alias || acc.nickname) : `账号 #${aid}`,
          status: "ok",
          mode: draft ? "local" : (body.publish_action || "publish"),
          issues: [],
          title: String(body.title || ""),
          visibility: vis,
          media_type: body.media_type || "video",
          platform_default_visibility: visList.length === 1,
          media_count: mediaPaths.length,
          has_cover: Boolean(body.cover_path),
          scheduled_at: body.scheduled_at || null,
          timezone: (acc && acc.timezone_id) || "Asia/Shanghai",
          delay_minutes: stagger * idx,
          relative: !body.scheduled_at,
        };
      });
      return { rows, warnings: [], visibility_options: DEMO_PUBLISH_VISIBILITIES, ok: rows.length > 0 };
    }
    if (path === "/api/settings/ai-test") return { ok: false, error: "在线演示模式不连接外部大模型接口，请在本地运行后测试" };
    if (path === "/api/settings/ai-migrate-to-channel") return { ok: true, ai_channels: demoAiChannels };
    if (path === "/api/notifications/test-draft" || /^\/api\/notifications\/history\/\d+\/resend$/.test(path)) {
      return { ok: true, detail: "在线演示：通知草稿/重发示例成功（真实推送请在本地运行）", latency_ms: 120 };
    }
    if (path === "/api/webhooks/test-draft" || /^\/api\/webhooks\/\d+\/test$/.test(path)) {
      return { ok: true, status_code: 200, detail: "在线演示：Webhook 示例连通", latency_ms: 95, subscription: demoWebhookSubscriptions[0] };
    }
    if (path === "/api/growth-watches/parse-link") {
      const text = String(body.text || "").trim();
      const pf = String(body.platform || "douyin").trim().toLowerCase() || "douyin";
      const isWork = /\/video\/|\/explore\/|\/BV[0-9A-Za-z]+|\/watch|youtu\.be\/|\/status\/|\/reel\//i.test(text);
      return {
        ok: true, platform: pf, platform_label: platformName[pf] || pf,
        scope_kind: isWork ? "work" : "creator",
        target_id_ref: isWork ? "7400001" : "DEMO_CREATOR",
        target_url: text || "https://www.douyin.com/video/7400001",
        title: isWork ? "示例作品链接（在线演示）" : "示例创作者主页（在线演示）",
        avatar: "", xsec_token: "", object_nonce_id: "", author_unique_id: "",
        capabilities: (demoGrowthCaps[pf] || demoGrowthCaps.douyin)[isWork ? "work" : "creator"],
      };
    }
    if (path === "/api/growth-watches/adopt-account") {
      return { ok: true, watch_id: 901, created: false };
    }
    if (path === "/api/growth-watches") {
      return { ok: true, item: demoGrowthWatches[0] };
    }
    if (/^\/api\/growth-watches\/\d+\/scan$/.test(path)) {
      return { ok: true, fetched: 2, snapshots_written: 2, alerts_triggered: 0 };
    }
    if (/^\/api\/growth-watches\/\d+$/.test(path)) {
      const wid = Number(path.split("/")[3] || 901);
      const watch = demoGrowthWatches.find(w => w.id === wid) || demoGrowthWatches[0];
      return { ok: true, item: { ...watch, ...(typeof body.enabled === "boolean" ? { enabled: body.enabled } : {}) } };
    }
    if (/^\/api\/feed-works\/\d+\/track-growth$/.test(path)) {
      return { ok: true, already_exists: false, watch_id: 901, message: "已转入「作品增长监控」" };
    }
    if (/^\/api\/feed-tasks\/\d+\/run$/.test(path)) {
      return { ok: true, fetched: 12, added: 4, skipped: 8, message: "在线演示：已完成示例推荐流采集" };
    }
    if (/^\/api\/feed-tasks\/\d+\/toggle$/.test(path)) {
      return { id: Number(path.split("/")[3] || 701), enabled: true };
    }
    if (/^\/api\/feed-works\/\d+\/download$/.test(path)) {
      return { ok: true, queued: true, status: "done" };
    }
    if (path === "/api/feed-works/batch-download") {
      const ids = Array.isArray(body.work_ids) ? body.work_ids : [];
      return { ok: true, queued: ids.length, skipped: 0 };
    }
    if (path === "/api/feed-works/batch-delete") {
      const ids = Array.isArray(body.work_ids) ? body.work_ids : [];
      return { ok: true, deleted: ids.length, files_removed: body.with_file ? ids.length : 0 };
    }
    if (/\/run-now$/.test(path)) return { ok: true, created: 1, candidates: 1, review: true, new: 1, new_comments: 1 };
    if (/\/sync$/.test(path)) return { ok: true, fetched: 3, added: 1, source: "api" };
    if (/\/test$/.test(path)) return { ok: true, detail: "在线演示" };
    return { ok: true, deleted: 1, files_removed: 0, approved: 1, fetched: 1, added: 1, new: 1 };
  }

  window.fetch = async function demoFetch(input, init) {
    const raw = typeof input === "string" ? input : input && input.url;
    const url = new URL(raw || "", window.location.href);
    if (!url.pathname.startsWith("/api/")) return realFetch(input, init);
    if (url.pathname.startsWith("/api/agent/") && (init?.method || "GET").toUpperCase() !== "GET") {
      return new Response(JSON.stringify({detail:"静态演示不连接模型、不保存密钥。请在本地运行 CreatorHub 后使用 AI 助手。"}), {status:403, headers:{"Content-Type":"application/json"}});
    }
    await new Promise((resolve) => setTimeout(resolve, 90));
    const method = String((init && init.method) || "GET").toUpperCase();
    if (
      method === "GET" && (
        url.pathname === "/api/reports/share-download-history.xlsx"
        || /^\/api\/collections\/\d+\/export\.xlsx$/.test(url.pathname)
        || url.pathname === "/api/feed-works/export.xlsx"
        || url.pathname === "/api/growth-watches/export.xlsx"
        || /^\/api\/growth-watches\/\d+\/export\.xlsx$/.test(url.pathname)
      )
    ) {
      const filename = url.pathname.includes("/collections/")
        ? "creatorhub_keyword_collection_demo.xlsx"
        : url.pathname.includes("/feed-works/")
        ? "creatorhub_feed_works_demo.xlsx"
        : url.pathname.includes("/growth-watches/")
        ? "creatorhub_growth_report_demo.xlsx"
        : "creatorhub_share_download_history_demo.xlsx";
      return new Response("CreatorHub demo Excel export", {
        status: 200,
        headers: {
          "Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
          "Content-Disposition": `attachment; filename="${filename}"`,
        },
      });
    }
    if (method === "GET" && /^\/api\/growth-watches\/\d+\/items\/[^/]+\/trend\.csv$/.test(url.pathname)) {
      const csv = "\uFEFF采集时间,播放量,点赞量,评论数,收藏数,分享数\n" + buildDemoGrowthPoints(demoGrowthTrackedByWatch[901][0]).map(p => `${p.captured_at},${p.play_count},${p.like_count},${p.comment_count},${p.collect_count},${p.share_count}`).join("\n") + "\n";
      return new Response(csv, {
        status: 200,
        headers: {
          "Content-Type": "text/csv; charset=utf-8",
          "Content-Disposition": 'attachment; filename="creatorhub_growth_trend_demo.csv"',
        },
      });
    }
    if (method === "POST" && url.pathname === "/api/transcripts/export.xlsx") {
      return new Response("CreatorHub demo transcripts Excel export", {
        status: 200,
        headers: {
          "Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
          "Content-Disposition": 'attachment; filename="creatorhub_transcripts_demo.xlsx"',
        },
      });
    }
    if (method === "GET" && /^\/api\/transcripts\/\d+\/export$/.test(url.pathname)) {
      const fmt = (url.searchParams.get("format") || "md").toLowerCase();
      const rec = demoTranscriptRecord();
      const map = {
        txt: { mime: "text/plain; charset=utf-8", ext: "txt", body: rec.polished_text },
        srt: { mime: "application/x-subrip; charset=utf-8", ext: "srt", body: "1\n00:00:00,000 --> 00:00:11,200\n" + rec.segments[0].text + "\n" },
        json: { mime: "application/json; charset=utf-8", ext: "json", body: JSON.stringify(rec, null, 2) },
        md: { mime: "text/markdown; charset=utf-8", ext: "transcript.md", body: `# ${rec.title}\n\n${rec.polished_text}\n` },
      };
      const picked = map[fmt] || map.md;
      return new Response(picked.body, {
        status: 200,
        headers: {
          "Content-Type": picked.mime,
          "Content-Disposition": `attachment; filename="creatorhub_transcript_demo.${picked.ext}"`,
        },
      });
    }
    if (method === "PUT" && url.pathname === "/api/transcripts/settings") {
      try {
        const body = JSON.parse(init && init.body ? init.body : "{}");
        Object.assign(demoTranscriptSettings, body);
      } catch (_) {}
      return new Response(JSON.stringify({ ...demoTranscriptSettings }), { status: 200, headers: { "Content-Type": "application/json; charset=utf-8" } });
    }
    if (method === "GET" && /^\/api\/remix\/projects\/\d+\/subtitles\.srt$/.test(url.pathname)) {
      const srt = (demoRemixProject.spec.scenes || []).map((sc, idx) => {
        const s = Number(sc.visual && sc.visual.start_sec || idx * 6);
        const e = Number(sc.visual && sc.visual.end_sec || (idx + 1) * 6);
        const fmt = sec => {
          const ms = Math.round((sec % 1) * 1000);
          const total = Math.floor(sec);
          const hh = String(Math.floor(total / 3600)).padStart(2, "0");
          const mm = String(Math.floor((total % 3600) / 60)).padStart(2, "0");
          const ss = String(total % 60).padStart(2, "0");
          return `${hh}:${mm}:${ss},${String(ms).padStart(3, "0")}`;
        };
        return `${idx + 1}\n${fmt(s)} --> ${fmt(e)}\n${(sc.narration && sc.narration.text) || sc.label || ""}`;
      }).join("\n\n") + "\n";
      return new Response(srt, {
        status: 200,
        headers: {
          "Content-Type": "application/x-subrip; charset=utf-8",
          "Content-Disposition": 'attachment; filename="creatorhub_remix_demo.srt"',
        },
      });
    }
    if (method === "PUT" && url.pathname === "/api/remix/settings") {
      try {
        const body = JSON.parse(init && init.body ? init.body : "{}");
        Object.assign(demoRemixSettings, body);
      } catch (_) {}
      return new Response(JSON.stringify({ ...demoRemixSettings }), { status: 200, headers: { "Content-Type": "application/json; charset=utf-8" } });
    }
    if (method === "PUT" && /^\/api\/remix\/projects\/\d+\/canvas$/.test(url.pathname)) {
      try {
        const body = JSON.parse(init && init.body ? init.body : "{}");
        if (body && body.graph) demoRemixCanvasGraph = body.graph;
      } catch (_) {}
      return new Response(JSON.stringify({ ok: true }), { status: 200, headers: { "Content-Type": "application/json; charset=utf-8" } });
    }
    if (method === "PUT" && /^\/api\/remix\/projects\/\d+$/.test(url.pathname)) {
      try {
        const body = JSON.parse(init && init.body ? init.body : "{}");
        if (body.spec) demoRemixProject.spec = body.spec;
        if (body.title) demoRemixProject.title = body.title;
      } catch (_) {}
      return new Response(JSON.stringify({ ...demoRemixProject }), { status: 200, headers: { "Content-Type": "application/json; charset=utf-8" } });
    }
    if (method === "POST" && /^\/api\/remix\/projects\/\d+\/voice$/.test(url.pathname)) {
      let body = {};
      try { body = JSON.parse(init && init.body ? init.body : "{}"); } catch (_) {}
      const targetVoice = String(body.voice || "").trim();
      const targetIds = new Set(Array.isArray(body.scene_ids) ? body.scene_ids : []);
      let updated = 0;
      for (const sc of (demoRemixProject.spec && demoRemixProject.spec.scenes) || []) {
        if (targetIds.size && !targetIds.has(sc.id)) continue;
        sc.narration = { ...(sc.narration || {}), voice: targetVoice };
        if (typeof body.speed === "number") sc.narration.speed = body.speed;
        if (body.enable_tts) {
          sc.audio_mode = "tts_replace";
          sc.original_volume = 0;
        }
        updated += 1;
      }
      return new Response(JSON.stringify({ ok: true, voice: targetVoice, updated_scenes: updated, project: { ...demoRemixProject } }), { status: 200, headers: { "Content-Type": "application/json; charset=utf-8" } });
    }
    if (url.pathname.startsWith("/api/remix/") && method !== "GET") {
      return new Response(JSON.stringify({ detail: "在线演示模式仅展示画布排版与分镜编辑交互；真实 FFmpeg 渲染、AI 导演与配音合成请在本地运行 CreatorHub 后使用。" }), { status: 400, headers: { "Content-Type": "application/json; charset=utf-8" } });
    }
    if (method === "PUT" && /^\/api\/transcripts\/\d+$/.test(url.pathname)) {
      let body = {};
      try { body = JSON.parse(init && init.body ? init.body : "{}"); } catch (_) {}
      const tid = Number(url.pathname.split("/").pop() || 901);
      return new Response(JSON.stringify(demoTranscriptRecord({ id: tid, ...body })), { status: 200, headers: { "Content-Type": "application/json; charset=utf-8" } });
    }
    if (method === "DELETE" && /^\/api\/transcripts\/\d+$/.test(url.pathname)) {
      const tid = Number(url.pathname.split("/").pop() || 901);
      return new Response(JSON.stringify({ ok: true, deleted: tid }), { status: 200, headers: { "Content-Type": "application/json; charset=utf-8" } });
    }
    if (method === "GET" && url.pathname === "/api/diagnostics/export.zip") {
      return new Response("CreatorHub sanitized diagnostic bundle (online preview placeholder)", {
        status: 200,
        headers: {
          "Content-Type": "application/zip",
          "Content-Disposition": 'attachment; filename="creatorhub-diagnostics-demo.zip"',
        },
      });
    }
    if (method === "PUT" && url.pathname === "/api/diagnostics/log-level") {
      const body = JSON.parse(init.body || "{}");
      if (["info", "debug", "warning"].includes(body.level)) demoDiagLevel = body.level;
      return new Response(JSON.stringify({ ok: true, level: demoDiagLevel, note: `在线演示已切换为 ${demoDiagLevel.toUpperCase()} 级别` }), { status: 200, headers: { "Content-Type": "application/json; charset=utf-8" } });
    }
    if (method === "POST" && url.pathname === "/api/diagnostics/report-text") {
      const body = JSON.parse(init.body || "{}");
      const text = `### CreatorHub 问题排查摘要 (在线演示)\n- **版本/模式**: \`demo\` · 日志级别 \`${demoDiagLevel.toUpperCase()}\`\n` + (body.note ? `- **用户问题描述**: ${body.note}\n` : "") + "- **近期告警**: 账号 #2 触发频控冷却保护 (敏感凭据已自动脱敏)\n";
      return new Response(JSON.stringify({ ok: true, text }), { status: 200, headers: { "Content-Type": "application/json; charset=utf-8" } });
    }
    if (method === "POST" && (url.pathname === "/api/diagnostics/open-dir" || url.pathname === "/api/diagnostics/clear-logs")) {
      return new Response(JSON.stringify({ ok: true, cleared: 2, log_dir: "./logs" }), { status: 200, headers: { "Content-Type": "application/json; charset=utf-8" } });
    }
    if (url.pathname === "/api/announcements" || url.pathname === "/api/announcements/refresh" || url.pathname === "/api/announcements/read") {
      return new Response(JSON.stringify({
        ok: true,
        use_bundled: true,
        app_version: "0.13.0 (demo)",
        source: "bundled",
        remote_enabled: false,
        remote_status: "disabled",
        remote_error: "",
        read_state: { last_seen_seq: 0, last_seen_revision: "", read_ids: [] },
      }), { status: 200, headers: { "Content-Type": "application/json; charset=utf-8" } });
    }
    if (method === "PUT" && url.pathname === "/api/external-browsers/adspower/config") {
      try {
        const body = JSON.parse(init && init.body ? init.body : "{}");
        if (typeof body.api_url === "string" && body.api_url.trim()) demoAdsPower.api_url = body.api_url.trim();
        if (body.clear_api_key) demoAdsPower.api_key_set = false;
        else if (typeof body.api_key === "string" && body.api_key.trim()) demoAdsPower.api_key_set = true;
        if (typeof body.close_on_idle === "boolean") demoAdsPower.close_on_idle = body.close_on_idle;
      } catch (_) {}
      return new Response(JSON.stringify({ ok: true, config: { ...demoAdsPower } }), { status: 200, headers: { "Content-Type": "application/json; charset=utf-8" } });
    }
    if (method === "POST" && url.pathname === "/api/youtube/channels") {
      return new Response(JSON.stringify({
        items: [
          { name: "YouTube 示例主频道", handle: "@yt_creator_demo", channel_id: "UC_DEMO_YOUTUBE_CHANNEL", subscribers_text: "6.85K subscribers", subscribers_count: 6850, is_selected: true },
          { name: "TechLab 品牌副频道", handle: "@techlab_brand_demo", channel_id: "UC_DEMO_BRAND_CHANNEL", subscribers_text: "1.92K subscribers", subscribers_count: 1920, is_selected: false },
        ],
        source: "api", error: "",
      }), { status: 200, headers: { "Content-Type": "application/json; charset=utf-8" } });
    }
    if (method === "POST" && url.pathname === "/api/youtube/search") {
      const body = JSON.parse(init.body || "{}");
      const items = body.scope === "channels"
        ? [{ nickname: "TechLabChannel", unique_id: "@TechLabChannel", sec_uid: "@TechLabChannel", follower_count: 128000, aweme_count: 214, signature: "示例科技评测与开源工具频道", url: "https://www.youtube.com/@TechLabChannel" }]
        : [{ video_id: "dQw4w9WgXcQ", title: `YouTube 示例搜索结果 · ${body.keyword || "AI"}`, author_name: "TechLabChannel", channel_handle: "@TechLabChannel", play_count: 48200, duration: 542, published_text: "2 days ago", source_url: "https://www.youtube.com/watch?v=dQw4w9WgXcQ" }];
      return new Response(JSON.stringify({ items, scope: body.scope || "videos", source: "api", error: "" }), { status: 200, headers: { "Content-Type": "application/json; charset=utf-8" } });
    }
    if (method === "POST" && url.pathname === "/api/youtube/interact") {
      const body = JSON.parse(init.body || "{}");
      return new Response(JSON.stringify({ ok: true, action: body.action || "like", target: body.target_url || "", result: body.action === "like_video_comments" ? { liked_count: body.like_count || 3 } : body.action }), { status: 200, headers: { "Content-Type": "application/json; charset=utf-8" } });
    }
    if (method === "POST" && url.pathname === "/api/youtube/watch") {
      const body = JSON.parse(init.body || "{}");
      return new Response(JSON.stringify({ ok: true, video_id: "dQw4w9WgXcQ", stats: { view_time: body.duration_seconds || 35, view_percentage: 42.5, video_duration: 212, liked: !!body.like_video, subscribed: !!body.subscribe_channel, commented: !!body.comment_text } }), { status: 200, headers: { "Content-Type": "application/json; charset=utf-8" } });
    }
    if (method === "POST" && url.pathname === "/api/youtube/warmup") {
      const body = JSON.parse(init.body || "{}");
      return new Response(JSON.stringify({ ok: true, keyword: body.keyword || "tech", summary: { watched_count: 2, liked_count: 1, videos: [{ url: "https://www.youtube.com/watch?v=dQw4w9WgXcQ", watched_seconds: 22, liked: true }, { url: "https://www.youtube.com/watch?v=jNQXAC9IVRw", watched_seconds: 19, liked: false }] } }), { status: 200, headers: { "Content-Type": "application/json; charset=utf-8" } });
    }
    if (method === "PUT" && url.pathname === "/api/settings") {
      try {
        const body = JSON.parse(init && init.body ? init.body : "{}");
        if (typeof body.download_dir === "string") demoGeneralSettings.download_dir = body.download_dir.trim();
        if (typeof body.video_quality === "string" && body.video_quality.trim()) demoGeneralSettings.video_quality = body.video_quality.trim();
        if (typeof body.download_cover === "boolean") demoGeneralSettings.download_cover = body.download_cover;
      } catch (_) {}
      return new Response(JSON.stringify(getData(new URL("/api/settings", window.location.href))), { status: 200, headers: { "Content-Type": "application/json; charset=utf-8" } });
    }
    if (method === "PUT" && url.pathname === "/api/settings/engine") Object.assign(engineValues, JSON.parse(init.body));
    if (method === "PUT" && url.pathname === "/api/risk-control/config") {
      const body = JSON.parse(init.body || "{}");
      if (body.risk_control) Object.assign(demoRiskConfig.risk_control, body.risk_control);
      if (body.schedule) Object.assign(demoRiskConfig.schedule, body.schedule);
      return new Response(JSON.stringify({ ...demoRiskConfig, woken_tasks: 0 }), { status: 200, headers: { "Content-Type": "application/json; charset=utf-8" } });
    }
    if (url.pathname === "/api/douyin/open-cli/config") {
      if (method === "PUT") {
        const body = JSON.parse(init.body || "{}");
        for (const k of [
          "enabled", "use_for_account_works", "use_for_transcript", "timeout_seconds",
        ]) {
          if (k in body) demoDouyinCli[k] = body[k];
        }
      } else if (method === "DELETE") {
        demoDouyinCli.enabled = false;
        demoDouyinCli.use_for_account_works = true;
        demoDouyinCli.use_for_transcript = true;
      }
      return new Response(JSON.stringify(douyinCliPayload()), { status: 200, headers: { "Content-Type": "application/json; charset=utf-8" } });
    }
    if (url.pathname === "/api/channels/protocol/config") {
      if (method === "PUT") {
        const body = JSON.parse(init.body || "{}");
        if (body.channels_read_mode) engineValues.channels_read_mode = body.channels_read_mode;
        if (body.connection_mode) channelsProto.connection_mode = body.connection_mode;
        if (body.connection_mode === "proxy") channelsProto.proxy_enabled = true;
        else if (body.connection_mode) channelsProto.proxy_enabled = false;
        if ("channels_proxy_enabled" in body) channelsProto.proxy_enabled = Boolean(body.channels_proxy_enabled);
        if ("channels_proxy_port" in body && body.channels_proxy_port) channelsProto.proxy_port = Number(body.channels_proxy_port);
        if ("channels_cdp_endpoint" in body) channelsProto.cdp_endpoint = body.channels_cdp_endpoint || "";
        if ("channels_cdp_endpoint_file" in body) channelsProto.cdp_endpoint_file = body.channels_cdp_endpoint_file || "";
      } else if (method === "DELETE") {
        channelsProto.connection_mode = "none";
        channelsProto.proxy_enabled = false;
        channelsProto.proxy_port = 2023;
        channelsProto.cdp_endpoint = "";
        channelsProto.cdp_endpoint_file = "";
      }
      return new Response(JSON.stringify(channelsProtoPayload()), { status: 200, headers: { "Content-Type": "application/json; charset=utf-8" } });
    }
    const data = method === "GET" || url.pathname === "/api/settings/engine" ? getData(url) : actionData(url.pathname, init && init.body);
    return new Response(JSON.stringify(data), { status: 200, headers: { "Content-Type": "application/json; charset=utf-8" } });
  };

  window.EventSource = class DemoEventSource {
    constructor() { this.readyState = 1; }
    addEventListener() {}
    removeEventListener() {}
    close() { this.readyState = 2; }
  };

  document.addEventListener("DOMContentLoaded", function () {
    const engine = document.getElementById("engine-status");
    const label = engine && engine.querySelector(".engine-label");
    if (engine) engine.title = "GitHub Pages 静态在线演示 · 使用示例数据";
    if (label) label.textContent = "在线演示";
    const brandSub = document.querySelector(".brand-sub");
    if (brandSub) brandSub.textContent = "多平台内容工作台 · DEMO";
  });
})();
