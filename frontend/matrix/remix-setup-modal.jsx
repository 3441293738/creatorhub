import React, { useState, useEffect, useLayoutEffect, useCallback, useRef } from "react";
import { createPortal } from "react-dom";
import { Icon, SelectBox } from "../ui/primitives";
import { selectionMarker } from "../ui/motion";
import { PLATFORMS, PF_MAP, matrixApi, matrixToast, safeThumb } from "./constants";

export const TTS_VOICE_PRESETS = {
  siliconflow: [
    { value: "FunAudioLLM/CosyVoice2-0.5B:alex", label: "Alex（沉稳磁性男声 · 干货商业）" },
    { value: "FunAudioLLM/CosyVoice2-0.5B:anna", label: "Anna（自然亲切女声 · 种草口播）" },
    { value: "FunAudioLLM/CosyVoice2-0.5B:bella", label: "Bella（活力轻快女声 · 短视频）" },
    { value: "FunAudioLLM/CosyVoice2-0.5B:david", label: "David（专业深沉男声 · 深度解说）" },
    { value: "FunAudioLLM/CosyVoice2-0.5B:claire", label: "Claire（温柔知性女声 · 故事出海）" },
  ],
  openai_compatible: [
    { value: "nova", label: "Nova（自然清亮女声 · 多语种通用）" },
    { value: "alloy", label: "Alloy（均衡中性音色）" },
    { value: "onyx", label: "Onyx（深沉叙事男声）" },
    { value: "shimmer", label: "Shimmer（柔和种草女声）" },
    { value: "echo", label: "Echo（温和男声）" },
  ],
  minimax: [
    { value: "male-qn-qingse", label: "青涩青年男声 (male-qn-qingse)" },
    { value: "presenter_male", label: "专业播音男声 (presenter_male)" },
    { value: "female-shaonv", label: "清甜活力女声 (female-shaonv)" },
    { value: "female-yujie", label: "成熟知性女声 (female-yujie)" },
  ],
  volcengine: [
    { value: "BV700_V2_streaming", label: "灿灿 2.0（火山超自然女声）" },
    { value: "BV001_streaming", label: "通用女声（清晰口播）" },
    { value: "BV002_streaming", label: "通用男声（新闻解说）" },
  ],
  elevenlabs: [
    { value: "21m00Tcm4TlvDq8ikWAM", label: "Rachel（自然美式女声）" },
    { value: "pNInz6obpgDQGcFmaJgB", label: "Adam（深沉叙事男声）" },
    { value: "EXAVITQu4vr4xnSDxMaL", label: "Bella（温柔故事女声）" },
  ],
  local_sidecar: [
    { value: "default", label: "默认本地音色 (default)" },
  ],
};

export function buildRemixVoiceOptions(settings, extraVoice = "") {
  const avail = settings?.available_voices || null;
  const effProvider = String(avail?.provider || settings?.tts_provider || "siliconflow").trim().toLowerCase();
  const customList = Array.isArray(avail?.custom_voices)
    ? avail.custom_voices
    : (Array.isArray(settings?.custom_voices) ? settings.custom_voices : []);
  const presetList = Array.isArray(avail?.preset_voices)
    ? avail.preset_voices
    : (TTS_VOICE_PRESETS[effProvider] || TTS_VOICE_PRESETS.openai_compatible);
  const defaultVoice = String(avail?.default_voice || settings?.tts_default_voice || "").trim();

  const labelMap = new Map();
  const customOptions = [];
  for (const cv of customList) {
    const uri = String(cv?.voice_uri || "").trim();
    if (!uri) continue;
    const baseName = String(cv?.name || uri).trim();
    const compatSuffix = cv?.compatible === false ? "（其他引擎）" : "";
    const fullLbl = `★ ${baseName}${compatSuffix}`;
    labelMap.set(uri, `★ ${baseName}`);
    customOptions.push({ value: uri, label: fullLbl });
  }

  const presetOptions = [];
  for (const p of presetList) {
    const val = String(p?.value || "").trim();
    if (!val || labelMap.has(val)) continue;
    const lbl = String(p?.label || val).trim();
    const shortLbl = lbl.split("（")[0].trim() || lbl;
    labelMap.set(val, shortLbl);
    presetOptions.push({ value: val, label: lbl });
  }

  const defaultShort = defaultVoice
    ? (labelMap.get(defaultVoice) || (defaultVoice.includes(":") ? defaultVoice.split(":").pop() : defaultVoice).slice(0, 18))
    : "";
  const defaultOptLabel = defaultShort ? `跟随默认（${defaultShort}）` : "跟随全局默认音色";

  const options = [
    { value: "", label: defaultOptLabel },
    ...customOptions,
    ...presetOptions,
  ];

  const extraTrim = String(extraVoice || "").trim();
  if (extraTrim && !options.some(o => o.value === extraTrim)) {
    const shortExtra = extraTrim.length > 26 ? `${extraTrim.slice(0, 24)}…` : extraTrim;
    options.push({ value: extraTrim, label: `当前音色：${shortExtra}` });
    labelMap.set(extraTrim, shortExtra);
  }

  const labelOf = val => {
    const v = String(val || "").trim();
    if (!v) return defaultOptLabel;
    if (labelMap.has(v)) return labelMap.get(v);
    return v.includes(":") ? v.split(":").pop().slice(0, 18) : v.slice(0, 18);
  };

  return {
    options,
    labelOf,
    defaultVoice,
    defaultShort,
    customCount: customOptions.length,
  };
}

function inferRemixScene(settings) {
  if (!settings || !settings.tts_enabled) return "no_tts";
  if (settings.tts_source === "transcript") return "reuse_transcript";
  if (settings.tts_source === "channel") return "shared_channel";
  if (settings.tts_provider === "siliconflow") return "siliconflow";
  if (settings.tts_provider === "volcengine" || settings.tts_provider === "minimax") {
    return settings.tts_provider;
  }
  if (settings.tts_provider === "local_sidecar") return "local_sidecar";
  return "openai_compatible";
}

export function navigateToRemixSettingsTab() {
  window.CreatorHubBridge?.navigate?.("settings", true);
  requestAnimationFrame(() => {
    window.CreatorHubWorkbench?.showSection?.("settings", "remix");
  });
}

export function RemixSettingsForm({
  mode = "page",
  active = true,
  settings,
  onSaved,
  onClose = null,
  promptReason = "",
  initialFocus = "",
  onSwitchOriginalAndRender = null,
  onOpenBrandKits = null,
  onOpenRecipes = null,
  onRefreshSettings = null,
}) {
  const isModal = mode === "modal";
  const dirtyRef = useRef(false);
  const lastSyncKeyRef = useRef("");

  const [scene, setScene] = useState("no_tts");
  const [provider, setProvider] = useState("siliconflow");
  const [ttsChannelId, setTtsChannelId] = useState("");
  const [baseUrl, setBaseUrl] = useState("https://api.siliconflow.cn/v1");
  const [apiKey, setApiKey] = useState("");
  const [showApiKey, setShowApiKey] = useState(false);
  const [clearSavedKey, setClearSavedKey] = useState(false);
  const [model, setModel] = useState("FunAudioLLM/CosyVoice2-0.5B");
  const [voice, setVoice] = useState("FunAudioLLM/CosyVoice2-0.5B:alex");
  const [speed, setSpeed] = useState("1.0");
  const [appId, setAppId] = useState("");
  const [proxyMode, setProxyMode] = useState("direct");
  const [proxyUrl, setProxyUrl] = useState("");
  const [directorCh, setDirectorCh] = useState("");
  const [directorModel, setDirectorModel] = useState("");
  const [customDirectorModel, setCustomDirectorModel] = useState(false);
  const [vlmModel, setVlmModel] = useState("");
  const [hwAccel, setHwAccel] = useState("auto");
  const [jianyingDir, setJianyingDir] = useState("");
  const [outputDir, setOutputDir] = useState("media/remix");

  const [testing, setTesting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [clearingCache, setClearingCache] = useState(false);
  const [refreshingChannels, setRefreshingChannels] = useState(false);
  const [testResult, setTestResult] = useState(null);
  const [saveNote, setSaveNote] = useState("");

  // 人声样本复刻音色状态
  const [vcName, setVcName] = useState("");
  const [vcPrompt, setVcPrompt] = useState("");
  const [vcBusy, setVcBusy] = useState(false);
  const [vcDeletingId, setVcDeletingId] = useState("");
  const vcFileRef = useRef(null);

  // AI 生图 / 生视频多渠道状态（即梦 / 可灵 / MiniMax H3 / 聚合中转）
  const [mgChannels, setMgChannels] = useState([]);
  const [mgDefVideoId, setMgDefVideoId] = useState("");
  const [mgDefImageId, setMgDefImageId] = useState("");
  const [mgActiveId, setMgActiveId] = useState("");
  const [mgTestingId, setMgTestingId] = useState("");
  const [mgTestMap, setMgTestMap] = useState({});
  const [mgCustomModelIds, setMgCustomModelIds] = useState({});
  const mgSectionRef = useRef(null);

  // 分页渐进式设置标签页（避免长滚动墙一次堆出几十个配置项）
  const [activeTab, setActiveTab] = useState(() => (
    promptReason === "render_needs_tts" ? "tts" : (initialFocus === "mediagen" ? "mediagen" : "mediagen")
  ));
  const setupTabsRef = useRef(null);
  useLayoutEffect(() => selectionMarker(setupTabsRef.current, "button.active"), []);

  const syncFromSettings = useCallback((cfg, forceReset = false) => {
    if (!cfg) return;
    if (!forceReset && dirtyRef.current) return;
    const nextScene = inferRemixScene(cfg);
    setScene(nextScene);
    const trReuse = cfg.transcript_tts_reusable || {};
    if (nextScene === "reuse_transcript" && trReuse.available) {
      setProvider(trReuse.provider || "siliconflow");
      setBaseUrl(trReuse.base_url || "https://api.siliconflow.cn/v1");
    } else {
      setProvider(cfg.tts_provider || "siliconflow");
      setBaseUrl(cfg.tts_base_url || "https://api.siliconflow.cn/v1");
    }
    setTtsChannelId(cfg.tts_channel_id || "");
    setApiKey("");
    setShowApiKey(false);
    setClearSavedKey(false);
    setModel(cfg.tts_model || "FunAudioLLM/CosyVoice2-0.5B");
    setVoice(cfg.tts_default_voice || "FunAudioLLM/CosyVoice2-0.5B:alex");
    setSpeed(String(cfg.tts_speed ?? 1.0));
    setAppId(cfg.tts_app_id || "");
    setProxyMode(
      cfg.tts_proxy_mode === "direct" && cfg.system_proxy_detected
        ? "system"
        : (cfg.tts_proxy_mode || "direct")
    );
    setProxyUrl(cfg.tts_proxy_url || "");
    setDirectorCh(cfg.director_channel_id || "");
    const dModel = cfg.director_model || "";
    setDirectorModel(dModel);
    const chListInit = cfg.ai_channels?.channels || [];
    const activeIdInit = cfg.ai_channels?.active_channel_id || "default";
    const matchedCh = chListInit.find(c => c.id === (cfg.director_channel_id || activeIdInit)) || chListInit[0];
    const knownModels = matchedCh?.llm_models || [];
    setCustomDirectorModel(Boolean(dModel && !knownModels.some(m => m.id === dModel)));
    setVlmModel(cfg.vlm_model || "");
    setHwAccel(cfg.hw_accel || "auto");
    setJianyingDir(cfg.jianying_drafts_dir || cfg.jianying_detected_dir || "");
    setOutputDir(cfg.output_dir || "media/remix");
    const rawMg = Array.isArray(cfg.mediagen_channels) ? cfg.mediagen_channels : [];
    setMgChannels(rawMg.map(c => ({
      ...c,
      _apiKey: "",
      _secretKey: "",
      _clearKey: false,
      _clearSecret: false,
      _showKey: false,
      _showSecret: false,
    })));
    setMgDefVideoId(cfg.mediagen_default_video_channel_id || "");
    setMgDefImageId(cfg.mediagen_default_image_channel_id || "");
    setMgActiveId(prev => (rawMg.some(c => c.id === prev) ? prev : (rawMg[0]?.id || "")));
    dirtyRef.current = false;
    setDirty(false);
  }, []);

  useEffect(() => {
    if (!active || !settings) return;
    const sig = JSON.stringify([
      settings.tts_enabled,
      settings.tts_source,
      settings.tts_provider,
      settings.tts_base_url,
      settings.tts_model,
      settings.tts_default_voice,
      settings.director_channel_id,
      settings.director_model,
      settings.hw_accel,
      settings.jianying_drafts_dir,
      settings.output_dir,
      settings.mediagen_default_video_channel_id,
      settings.mediagen_default_image_channel_id,
      (settings.mediagen_channels || []).map(c => `${c.id}:${c.enabled}:${c.base_url}:${c.api_key_set}:${c.default_video_model}`).join("|"),
    ]);
    const force = isModal && lastSyncKeyRef.current !== `modal:${sig}`;
    if (force || !lastSyncKeyRef.current) {
      syncFromSettings(settings, true);
      setTestResult(null);
      setSaveNote("");
      lastSyncKeyRef.current = isModal ? `modal:${sig}` : sig;
    } else if (lastSyncKeyRef.current !== sig && !dirtyRef.current) {
      syncFromSettings(settings, false);
      lastSyncKeyRef.current = sig;
    }
  }, [active, isModal, settings, syncFromSettings]);

  useEffect(() => {
    if (!active) return;
    if (promptReason === "render_needs_tts") {
      setActiveTab("tts");
    } else if (initialFocus === "mediagen") {
      setActiveTab("mediagen");
    }
  }, [active, initialFocus, promptReason]);

  const markDirty = () => {
    dirtyRef.current = true;
    setDirty(true);
    setSaveNote("");
  };

  const trReuse = settings?.transcript_tts_reusable || { available: false };

  const selectScenePreset = next => {
    markDirty();
    setScene(next);
    setTestResult(null);
    if (next === "reuse_transcript") {
      const nextProv = trReuse.provider || "siliconflow";
      setProvider(nextProv);
      if (trReuse.base_url) setBaseUrl(trReuse.base_url);
      setModel(trReuse.recommended_model || (nextProv === "siliconflow" ? "FunAudioLLM/CosyVoice2-0.5B" : "tts-1"));
      setVoice(trReuse.recommended_voice || (nextProv === "siliconflow" ? "FunAudioLLM/CosyVoice2-0.5B:alex" : "nova"));
      if (trReuse.proxy_mode) setProxyMode(trReuse.proxy_mode);
    } else if (next === "shared_channel") {
      const list = settings?.ai_channels?.channels || [];
      const activeId = settings?.ai_channels?.active_channel_id || "default";
      const matched = list.find(c => c.id === (ttsChannelId || activeId)) || list[0] || null;
      const isSfCh = String(matched?.base_url || "").toLowerCase().includes("siliconflow");
      setProvider(isSfCh ? "siliconflow" : "openai_compatible");
      setModel(isSfCh ? "FunAudioLLM/CosyVoice2-0.5B" : "tts-1");
      setVoice(isSfCh ? "FunAudioLLM/CosyVoice2-0.5B:alex" : "nova");
    } else if (next === "siliconflow") {
      setProvider("siliconflow");
      setBaseUrl("https://api.siliconflow.cn/v1");
      setModel("FunAudioLLM/CosyVoice2-0.5B");
      setVoice("FunAudioLLM/CosyVoice2-0.5B:alex");
    } else if (next === "openai_compatible") {
      setProvider("openai_compatible");
      if (!baseUrl || baseUrl.includes("siliconflow.cn") || baseUrl.includes("127.0.0.1") || baseUrl.includes("bytedance") || baseUrl.includes("minimax")) {
        setBaseUrl("https://api.openai.com/v1");
      }
      setModel("tts-1");
      setVoice("nova");
    } else if (next === "minimax") {
      setProvider("minimax");
      setBaseUrl("https://api.minimax.chat/v1");
      setModel("speech-01-turbo");
      setVoice("male-qn-qingse");
    } else if (next === "volcengine") {
      setProvider("volcengine");
      setBaseUrl("https://openspeech.bytedance.com/api/v1/tts");
      setModel("volcano_tts");
      setVoice("BV700_V2_streaming");
    } else if (next === "local_sidecar") {
      setProvider("local_sidecar");
      setBaseUrl("http://127.0.0.1:9880/v1");
      setModel("local-tts");
      setVoice("default");
    }
  };

  const mgPresets = settings?.mediagen_presets || {};

  const serializeMgChannelForApi = ch => ({
    id: ch.id,
    name: (ch.name || "").trim() || ch.id,
    enabled: ch.enabled !== false,
    provider_type: ch.provider_type || "minimax_h3",
    capabilities: Array.isArray(ch.capabilities) && ch.capabilities.length ? ch.capabilities : ["video", "image"],
    base_url: (ch.base_url || "").trim(),
    api_key: ch._clearKey ? "" : (ch._apiKey || "").trim(),
    secret_key: ch._clearSecret ? "" : (ch._secretKey || "").trim(),
    clear_api_key: Boolean(ch._clearKey),
    clear_secret_key: Boolean(ch._clearSecret),
    default_video_model: (ch.default_video_model || "").trim(),
    default_image_model: (ch.default_image_model || "").trim(),
    api_variant: (ch.api_variant || "auto").trim() || "auto",
    submit_path: (ch.submit_path || "").trim(),
    poll_path: (ch.poll_path || "").trim(),
    proxy_mode: ch.proxy_mode || "direct",
    proxy_url: ch.proxy_mode === "custom" ? (ch.proxy_url || "").trim() : "",
    timeout_seconds: Math.max(30, Math.min(1200, Number(ch.timeout_seconds || 360))),
    default_resolution: (ch.default_resolution || "").trim(),
    default_duration: Math.max(2, Math.min(30, Number(ch.default_duration || 5))),
    default_generate_audio: Boolean(ch.default_generate_audio),
  });

  const addMgPresetChannel = provType => {
    const preset = mgPresets[provType] || {};
    const baseIds = {
      volcengine_jimeng: "jimeng_visual",
      minimax_h3: "minimax_h3",
      volcengine_ark: "jimeng_ark",
      kling: "kling_official",
      openai_compatible: "relay_video",
    };
    const seedId = baseIds[provType] || provType;
    let uid = seedId;
    let n = 2;
    while (mgChannels.some(c => c.id === uid)) {
      uid = `${seedId}_${n}`;
      n += 1;
    }
    const newCh = {
      id: uid,
      name: preset.label || provType,
      enabled: true,
      provider_type: provType,
      capabilities: ["video", "image"],
      base_url: preset.default_base_url || "",
      api_key_set: false,
      secret_key_set: false,
      default_video_model: preset.video_models?.[0]?.id || "",
      default_image_model: preset.image_models?.[0]?.id || "",
      api_variant: "auto",
      submit_path: "",
      poll_path: "",
      proxy_mode: "direct",
      proxy_url: "",
      timeout_seconds: 360,
      default_resolution: preset.resolutions?.[0] || "",
      default_duration: 5,
      default_generate_audio: provType === "minimax_h3" || provType === "volcengine_ark",
      _apiKey: "",
      _secretKey: "",
      _clearKey: false,
      _clearSecret: false,
      _showKey: false,
      _showSecret: false,
    };
    markDirty();
    setMgChannels(prev => [...prev, newCh]);
    setMgActiveId(uid);
    if (!mgDefVideoId) setMgDefVideoId(uid);
    if (!mgDefImageId) setMgDefImageId(uid);
  };

  const patchMgChannel = (cid, updater) => {
    markDirty();
    setMgChannels(prev => prev.map(c => (c.id === cid ? updater({ ...c }) : c)));
  };

  const removeMgChannel = cid => {
    markDirty();
    setMgChannels(prev => {
      const next = prev.filter(c => c.id !== cid);
      if (mgActiveId === cid) setMgActiveId(next[0]?.id || "");
      return next;
    });
    if (mgDefVideoId === cid) setMgDefVideoId("");
    if (mgDefImageId === cid) setMgDefImageId("");
  };

  const handleTestMgChannel = async ch => {
    setMgTestingId(ch.id);
    setMgTestMap(prev => ({ ...prev, [ch.id]: null }));
    try {
      const res = await matrixApi("/api/remix/mediagen/test-channel", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ channel: serializeMgChannelForApi(ch) }),
      });
      setMgTestMap(prev => ({ ...prev, [ch.id]: res }));
      if (res.ok) {
        matrixToast(res.message || "连通正常", "ok", 3200);
      } else {
        matrixToast(res.error || "检测失败", "err", 4800);
      }
    } catch (e) {
      setMgTestMap(prev => ({ ...prev, [ch.id]: { ok: false, error: e.message } }));
      matrixToast("检测失败：" + e.message, "err", 4500);
    } finally {
      setMgTestingId("");
    }
  };

  const buildPayload = () => {
    const base = settings ? { ...settings } : {};
    [
      "tts_api_key_set", "ffmpeg_ready", "hw_encoders", "selected_encoder",
      "system_proxy_detected", "jianying_detected_dir", "fonts", "recipes",
      "all_brand_kits", "safe_zones", "editing_styles", "ai_channels",
      "transcript_tts_reusable", "resolved", "mediagen_presets",
    ].forEach(k => delete base[k]);

    const ttsEnabled = scene !== "no_tts";
    const isSharedChannel = scene === "shared_channel";
    const isTranscriptSource = scene === "reuse_transcript";
    const ttsSource = isTranscriptSource ? "transcript" : (isSharedChannel ? "channel" : "custom");

    const effProvider = ttsEnabled
      ? (isTranscriptSource
          ? (trReuse.provider || "siliconflow")
          : (isSharedChannel ? "openai_compatible" : provider))
      : (settings?.tts_provider || "siliconflow");

    const effBase = ttsEnabled && ttsSource === "custom"
      ? baseUrl.trim()
      : (isTranscriptSource && trReuse.base_url
          ? trReuse.base_url
          : (settings?.tts_base_url || "https://api.siliconflow.cn/v1"));

    const oldBase = String(settings?.tts_base_url || "").trim();
    const oldProv = String(settings?.tts_provider || "").trim();
    const changedEndpoint = Boolean(
      ttsEnabled &&
      ttsSource === "custom" &&
      settings?.tts_api_key_set &&
      (oldBase !== effBase || oldProv !== effProvider) &&
      !apiKey.trim()
    );

    return {
      ...base,
      tts_enabled: ttsEnabled,
      tts_provider: effProvider,
      tts_source: ttsSource,
      tts_channel_id: isSharedChannel ? (ttsChannelId || "") : (settings?.tts_channel_id || ""),
      tts_base_url: effBase,
      tts_api_key: clearSavedKey ? "" : apiKey.trim(),
      clear_tts_api_key: Boolean(clearSavedKey || changedEndpoint),
      tts_model: model.trim() || "tts-1",
      tts_default_voice: voice.trim(),
      tts_speed: Math.max(0.6, Math.min(1.8, Number(speed || 1.0))),
      tts_app_id: appId.trim(),
      tts_proxy_mode: proxyMode,
      tts_proxy_url: proxyMode === "custom" ? proxyUrl.trim() : (settings?.tts_proxy_url || ""),
      director_enabled: true,
      director_channel_id: directorCh || "",
      director_model: directorModel.trim(),
      vlm_model: vlmModel.trim(),
      hw_accel: hwAccel,
      jianying_drafts_dir: jianyingDir.trim(),
      output_dir: (outputDir || "media/remix").trim() || "media/remix",
      mediagen_channels: mgChannels.map(serializeMgChannelForApi),
      mediagen_default_video_channel_id: mgDefVideoId || "",
      mediagen_default_image_channel_id: mgDefImageId || "",
    };
  };

  const handleAudition = async () => {
    setTesting(true);
    setTestResult(null);
    try {
      const payload = buildPayload();
      if (!payload.tts_enabled) {
        setTestResult({
          ok: true,
          detail: "当前为「免配音原声二创模式」，画幅重排、自由画布拖拽、动态双语字幕与剪映草稿已 100% 就绪，保存即可直接渲染！",
        });
        return;
      }
      const res = await matrixApi("/api/remix/test-tts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          settings: payload,
          voice: payload.tts_default_voice,
          speed: payload.tts_speed,
        }),
      });
      setTestResult(res);
    } catch (e) {
      setTestResult({ ok: false, error: e.message });
    } finally {
      setTesting(false);
    }
  };

  const handleSave = async e => {
    e?.preventDefault?.();
    setSaving(true);
    setSaveNote("");
    try {
      const saved = await matrixApi("/api/remix/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(buildPayload()),
      });
      dirtyRef.current = false;
      setDirty(false);
      setApiKey("");
      setClearSavedKey(false);
      window.dispatchEvent(new CustomEvent("creatorhub:remix-settings:updated", { detail: saved }));
      if (isModal) {
        onClose?.();
      } else {
        setSaveNote("✓ 已保存视频二创设置，二创工坊已实时同步生效");
        matrixToast("已保存视频二创配置", "ok");
      }
      await onSaved?.(saved, { chosenScene: scene });
    } catch (err) {
      setSaveNote("");
      matrixToast("保存失败：" + err.message, "err", 5500);
    } finally {
      setSaving(false);
    }
  };

  const handleRefreshChannels = async () => {
    if (!onRefreshSettings) return;
    setRefreshingChannels(true);
    try {
      await onRefreshSettings();
      matrixToast("已刷新共享模型渠道与本机环境状态", "ok");
    } catch (err) {
      matrixToast("刷新失败：" + err.message, "err");
    } finally {
      setRefreshingChannels(false);
    }
  };

  const handleClearCacheInline = async () => {
    setClearingCache(true);
    try {
      const res = await matrixApi("/api/remix/cache/clear", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ scope: "all" }),
      });
      const mb = ((res.freed_bytes || 0) / (1024 * 1024)).toFixed(1);
      matrixToast(`已清理 ${res.removed_files || 0} 个二创切片/配音缓存文件（释放 ${mb} MB）`, "ok");
    } catch (err) {
      matrixToast("清理缓存失败：" + err.message, "err");
    } finally {
      setClearingCache(false);
    }
  };

  const chList = settings?.ai_channels?.channels || [];
  const activeChId = settings?.ai_channels?.active_channel_id || "default";
  const curCh = chList.find(c => c.id === (directorCh || activeChId)) || chList[0] || null;
  const curTtsCh = chList.find(c => c.id === (ttsChannelId || activeChId)) || chList[0] || null;
  const llmModels = curCh?.llm_models || [];
  const recModel = curCh?.recommended_llm_model || curCh?.model || "";
  const hwList = settings?.hw_encoders || ["libx264"];
  const keyAlreadySaved = Boolean(
    !clearSavedKey &&
    settings?.tts_api_key_set &&
    String(settings?.tts_provider || "") === provider &&
    String(settings?.tts_base_url || "") === baseUrl.trim()
  );

  const effectiveTtsBase = scene === "reuse_transcript"
    ? String(trReuse.base_url || "")
    : scene === "shared_channel"
      ? String(curTtsCh?.base_url || "")
      : String(baseUrl || "");
  const effectiveTtsBaseLower = effectiveTtsBase.trim().toLowerCase();
  const isEffectiveLoopback = /^https?:\/\/(127\.0\.0\.1|localhost|\[::1\])(?::\d+)?(?:\/|$)/i.test(effectiveTtsBase.trim());
  const voiceCloneMode = (() => {
    if (scene === "no_tts") return "none";
    if (scene === "siliconflow") return "siliconflow";
    if (scene === "local_sidecar") return "local";
    if (scene === "reuse_transcript") {
      if (!trReuse.available) return "needs_transcript";
      if (trReuse.provider === "siliconflow" || effectiveTtsBaseLower.includes("siliconflow")) return "siliconflow";
      if (isEffectiveLoopback) return "local";
      return "unsupported";
    }
    if (scene === "shared_channel") {
      if (effectiveTtsBaseLower.includes("siliconflow")) return "siliconflow";
      if (isEffectiveLoopback) return "local";
      return "unsupported";
    }
    if (scene === "openai_compatible") {
      if (effectiveTtsBaseLower.includes("siliconflow")) return "siliconflow";
      if (isEffectiveLoopback) return "local";
      return "unsupported";
    }
    return "unsupported";
  })();
  const voiceCloneSupported = voiceCloneMode === "siliconflow" || voiceCloneMode === "local";

  const effectiveVoiceGroup = scene === "shared_channel"
    ? (effectiveTtsBaseLower.includes("siliconflow") ? "siliconflow" : "openai_compatible")
    : scene === "reuse_transcript"
      ? (trReuse.provider || "siliconflow")
      : provider;
  const customVoices = settings?.custom_voices || [];
  const baseVoicePresets = TTS_VOICE_PRESETS[effectiveVoiceGroup] || TTS_VOICE_PRESETS.openai_compatible;
  const voicePresets = [
    ...customVoices.map(cv => ({
      value: cv.voice_uri,
      label: `★ 专属复刻音色：${cv.name}`,
    })),
    ...baseVoicePresets,
  ];
  const isRenderPrompt = promptReason === "render_needs_tts";

  const handleEnrollCustomVoice = async file => {
    if (!file) return;
    setVcBusy(true);
    try {
      const draftPayload = buildPayload();
      const fd = new FormData();
      fd.append("file", file);
      fd.append("name", vcName.trim() || file.name.replace(/\.[^.]+$/, "").slice(0, 24) || "我的复刻音色");
      if (vcPrompt.trim()) fd.append("prompt_text", vcPrompt.trim());
      fd.append("settings_json", JSON.stringify(draftPayload));
      const res = await matrixApi("/api/remix/voices/enroll", {
        method: "POST",
        body: fd,
      });
      if (res.voice?.voice_uri) {
        setVoice(res.voice.voice_uri);
      }
      setVcName("");
      setVcPrompt("");
      if (res.settings) {
        dirtyRef.current = false;
        setDirty(false);
        setApiKey("");
        setClearSavedKey(false);
        if (!isModal) {
          setSaveNote("✓ 复刻音色与当前配音设置已自动保存生效");
        }
        window.dispatchEvent(new CustomEvent("creatorhub:remix-settings:updated", { detail: res.settings }));
        await onSaved?.(res.settings, { chosenScene: scene, keepOpen: true });
      }
      matrixToast(`已成功注册复刻音色「${res.voice?.name || ""}」并同步保存配音配置！`, "ok", 4500);
    } catch (err) {
      matrixToast("音色样本注册失败：" + err.message, "err", 5500);
    } finally {
      setVcBusy(false);
    }
  };

  const handleDeleteCustomVoice = async id => {
    setVcDeletingId(id);
    try {
      const res = await matrixApi(`/api/remix/voices/${encodeURIComponent(id)}`, { method: "DELETE" });
      if (res.settings) {
        window.dispatchEvent(new CustomEvent("creatorhub:remix-settings:updated", { detail: res.settings }));
      }
      matrixToast("已移除该自定义复刻音色", "ok");
    } catch (err) {
      matrixToast("删除音色失败：" + err.message, "err");
    } finally {
      setVcDeletingId("");
    }
  };

  const savedScene = inferRemixScene(settings);
  const reuseTranscriptPersisted = Boolean(
    settings?.tts_enabled && settings?.tts_source === "transcript"
  );
  const ttsConfigUnsaved = Boolean(dirty || (settings && savedScene !== scene));

  const ttsStatusReady = scene === "no_tts"
    || (scene === "reuse_transcript" && trReuse.available)
    || (scene === "shared_channel" && Boolean(curTtsCh))
    || scene === "local_sidecar"
    || Boolean(apiKey.trim() || keyAlreadySaved);
  const statusBannerState = settings?.ffmpeg_ready === false ? "warn" : (ttsStatusReady && !ttsConfigUnsaved ? "ready" : "warn");

  const statusHeadline = (() => {
    if (settings?.ffmpeg_ready === false) {
      return "未检测到本机 FFmpeg，视频渲染暂不可用（请检查运行环境）";
    }
    const unsavedPrefix = ttsConfigUnsaved ? "待保存 · " : "已就绪 · ";
    const unsavedSuffix = ttsConfigUnsaved ? "（请点击底部「保存设置」生效）" : "";
    if (scene === "no_tts") {
      return `${unsavedPrefix}免配音原声重制模式（编码器：${settings?.selected_encoder || "libx264"}）${unsavedSuffix}`;
    }
    if (scene === "reuse_transcript") {
      return trReuse.available
        ? `${unsavedPrefix}同源复用${trReuse.label || "【文案提取】语音密钥"} · ${model || "CosyVoice2"}${unsavedSuffix}`
        : "待完善 · 【文案提取】尚未保存可复用的硅基流动 / OpenAI 语音密钥";
    }
    if (scene === "shared_channel") {
      return `${unsavedPrefix}复用共享渠道「${curTtsCh?.display_name || "默认渠道"}」合成语音${unsavedSuffix}`;
    }
    if (ttsStatusReady) {
      return `${unsavedPrefix}AI 配音（${provider} · ${model}）+ 导演渠道「${curCh?.display_name || "默认"}」${unsavedSuffix}`;
    }
    return "待填写 TTS API Key · 也可直接点选「免配音原声重制」或「复用文案提取密钥」";
  })();

  const customRecipesCount = (settings?.recipes || []).filter(r => !r.builtin).length;
  const customKitsCount = (settings?.all_brand_kits || []).filter(k => !k.builtin).length;

  const formBody = (
    <div className="stack" style={isModal ? { gap: "12px", maxHeight: "74vh", overflowY: "auto", paddingRight: "4px" } : { gap: "14px" }}>
      {!isModal && (
        <div className="ai-status-strip" data-state={statusBannerState}>
          <div className="ai-status-copy">
            <b>{statusHeadline}</b>
            <p>
              AI 导演：{curCh ? `${curCh.display_name}（${directorModel || recModel || "自动推荐模型"}）` : "跟随全局激活渠道"}
              {" · "}硬件加速：{hwList.join(" / ")}（当前命中 {settings?.selected_encoder || "libx264"}）
              {customRecipesCount > 0 || customKitsCount > 0 ? ` · 自定义配方 ${customRecipesCount} 套 / 品牌套件 ${customKitsCount} 套` : ""}
            </p>
          </div>
          <div className="ai-status-actions">
            {trReuse.available && scene !== "reuse_transcript" && (
              <button
                type="button"
                className="ghost sm"
                onClick={() => selectScenePreset("reuse_transcript")}
                title={`检测到【文案提取】已配置 ${trReuse.label}，点击一键同源复用，免重复粘贴密钥`}
              >
                <Icon name="sparkles" />
                <span>一键复用「文案提取」密钥</span>
              </button>
            )}
            <button type="button" className="ghost sm" disabled={testing || saving} onClick={handleAudition}>
              <Icon name="play" />
              <span>{testing ? "正在试听…" : (scene === "no_tts" ? "检测渲染环境" : "试听当前音色")}</span>
            </button>
            <button
              type="button"
              className="ghost sm"
              onClick={() => window.CreatorHubBridge?.navigate?.("remix-studio", true)}
            >
              <Icon name="film" />
              <span>打开视频二创工坊</span>
            </button>
          </div>
        </div>
      )}

      {isModal && isRenderPrompt && (
        <div className="rx-tts-prompt-alert" role="alert">
          <div className="rx-tts-prompt-copy">
            <b>当前分镜启用了「AI 配音」，请选择成片声音处理方式：</b>
            <p>
              • 若无需重新配音（保留原片人声 + 烧录双语/二创字幕与标题框），点击右侧按钮即可 0 配置直接出片；<br />
              • 若已在【文案提取】配置过硅基流动/OpenAI 密钥，点选下方「复用文案提取密钥」即可免填 Key 直接合成！
            </p>
          </div>
          {onSwitchOriginalAndRender && (
            <button
              type="button"
              className="sm"
              onClick={() => {
                onClose?.();
                onSwitchOriginalAndRender();
              }}
            >
              <Icon name="bolt" />
              <span>保留原声并立即渲染</span>
            </button>
          )}
        </div>
      )}

      {/* 顶部清爽分类导航：按需切换，一次只看一类核心设置 */}
      <div className="rx-setup-tabs" ref={setupTabsRef} role="tablist" aria-label="引擎设置分类">
        {(() => {
          const readyMgCount = mgChannels.filter(c => {
            const hasAk = Boolean(c.api_key_set || c._apiKey?.trim());
            const hasSk = Boolean(c.secret_key_set || c._secretKey?.trim());
            return Boolean(
              c.enabled && c.base_url && (
                /127\.0\.0\.1|localhost/.test(c.base_url) ||
                (c.provider_type === "volcengine_jimeng" ? (hasAk && hasSk) : hasAk)
              )
            );
          }).length;
          return [
          {
            id: "mediagen",
            icon: "film",
            label: "AI 视频 / 生图",
            badge: readyMgCount > 0 ? `${readyMgCount} 路就绪` : "",
            ok: readyMgCount > 0,
          },
          {
            id: "tts",
            icon: "megaphone",
            label: "AI 配音",
            badge: scene === "no_tts" ? "原声" : "已开",
            ok: scene !== "no_tts",
          },
          {
            id: "director",
            icon: "sparkles",
            label: "AI 导演",
            badge: curCh ? "共享" : "",
            ok: Boolean(curCh),
          },
          {
            id: "render",
            icon: "settings",
            label: "渲染与剪映",
            badge: (settings?.selected_encoder || "").replace(/^h264_/i, "").toUpperCase(),
            ok: true,
          },
        ];
        })().map(t => (
          <button
            key={t.id}
            type="button"
            role="tab"
            aria-selected={activeTab === t.id}
            className={`rx-setup-tab-btn ${activeTab === t.id ? "active" : ""}`}
            onClick={() => setActiveTab(t.id)}
          >
            <Icon name={t.icon} />
            <span>{t.label}</span>
            {t.badge && <em className={t.ok ? "is-ok" : ""}>{t.badge}</em>}
          </button>
        ))}
      </div>

      {/* TAB: AI 配音 (TTS) */}
      {activeTab === "tts" && (
      <div className={isModal ? "stack" : "ac-section-box"} style={isModal ? { gap: "10px" } : undefined}>
        <div className="ac-section-title">
          <span>配音合成方案（默认原声重制免填 Key，需要 AI 换声配音再选择渠道）</span>
          {isModal && trReuse.available && scene !== "reuse_transcript" && (
            <button type="button" className="ghost sm" onClick={() => selectScenePreset("reuse_transcript")}>
              <Icon name="sparkles" />
              <span>复用文案提取密钥</span>
            </button>
          )}
        </div>

        <div className={`tr-scene-grid ${isModal ? "is-compact" : ""}`}>
          <button type="button" className={`tr-scene-card ${scene === "no_tts" ? "active" : ""}`} onClick={() => selectScenePreset("no_tts")}>
            <div className="tr-scene-top"><b>✨ 免配音原声重制</b><span className="tr-scene-badge ok">0 配置即用</span></div>
            <p>保留原片人声 + 自由拖拽画布排版 + 动态/双语字幕烧录，无需任何语音 API Key</p>
          </button>

          <button type="button" className={`tr-scene-card ${scene === "reuse_transcript" ? "active" : ""}`} onClick={() => selectScenePreset("reuse_transcript")}>
            <div className="tr-scene-top">
              <b>🔄 复用「文案提取」密钥</b>
              <span className={`tr-scene-badge ${trReuse.available ? "accent" : ""}`}>
                {trReuse.available ? "同源免填 Key" : "与提取同源"}
              </span>
            </div>
            <p>
              {trReuse.available
                ? `直接复用已配置的${trReuse.label}，零重复粘贴直连 CosyVoice2 / TTS`
                : "与【设置 → 文案提取】共用同一份硅基流动或 OpenAI 语音密钥，改一处两处同步生效"}
            </p>
          </button>

          <button type="button" className={`tr-scene-card ${scene === "shared_channel" ? "active" : ""}`} onClick={() => selectScenePreset("shared_channel")}>
            <div className="tr-scene-top"><b>🔗 复用共享 AI 渠道配音</b><span className="tr-scene-badge accent">免填 Key</span></div>
            <p>直接复用【AI 文案】共享渠道{curTtsCh ? `（${curTtsCh.display_name}）` : ""}调用 /v1/audio/speech</p>
          </button>

          <button type="button" className={`tr-scene-card ${scene === "siliconflow" ? "active" : ""}`} onClick={() => selectScenePreset("siliconflow")}>
            <div className="tr-scene-top"><b>🎙️ 硅基流动 CosyVoice2</b><span className="tr-scene-badge accent">推荐口播</span></div>
            <p>独立填写硅基流动密钥，高拟真中英双语超自然音色，支持单句 SHA-256 零成本缓存</p>
          </button>

          <button
            type="button"
            className={`tr-scene-card ${scene === "volcengine" || scene === "minimax" ? "active" : ""}`}
            onClick={() => selectScenePreset(provider === "minimax" ? "minimax" : "volcengine")}
          >
            <div className="tr-scene-top"><b>🔥 火山豆包 / MiniMax</b><span className="tr-scene-badge">爆款解说</span></div>
            <p>原生适配字节火山豆包超自然语音与海螺 MiniMax 情感解说音色</p>
          </button>

          <button
            type="button"
            className={`tr-scene-card ${scene === "openai_compatible" || scene === "local_sidecar" ? "active" : ""}`}
            onClick={() => selectScenePreset(provider === "local_sidecar" ? "local_sidecar" : "openai_compatible")}
          >
            <div className="tr-scene-top"><b>🌐 独立兼容接口 / 本地离线</b><span className="tr-scene-badge">出海 / 免 Key</span></div>
            <p>支持任意 OpenAI 兼容 /v1/audio/speech 接口，或本机 127.0.0.1 离线语音合成端口</p>
          </button>
        </div>

        {scene !== "no_tts" && (
          <div className="rx-setup-tts-box">
            {scene === "reuse_transcript" ? (
              <div className="rx-reuse-tr-banner" data-ready={trReuse.available ? "true" : "false"}>
                <div className="rx-reuse-tr-copy">
                  <b>
                    {!trReuse.available
                      ? "尚未检测到【文案提取】中的可复用语音密钥"
                      : reuseTranscriptPersisted && !dirty
                        ? `✓ 已绑定同源凭证：${trReuse.label}`
                        : `已选用同源凭证：${trReuse.label}（待保存生效）`}
                  </b>
                  <span>
                    {!trReuse.available
                      ? "请先前往【设置 → 文案提取】配置硅基流动或 OpenAI 兼容语音密钥（注：Groq 仅支持语音转写，不支持 TTS 合成），或切换为上方独立填写方案。"
                      : reuseTranscriptPersisted && !dirty
                        ? `接口地址：${trReuse.base_url}（当您在「文案提取」更新密钥时，视频二创将自动同步使用新密钥）`
                        : `接口地址：${trReuse.base_url}（请点击「保存设置」使视频二创工坊全局生效；直接上传下方复刻音色也会自动保存此方案）`}
                  </span>
                </div>
                <div style={{ display: "flex", alignItems: "center", gap: "6px", flexWrap: "wrap" }}>
                  {trReuse.available && (!reuseTranscriptPersisted || dirty) && !isModal && (
                    <button
                      type="button"
                      className="sm"
                      disabled={saving}
                      onClick={() => handleSave()}
                    >
                      <Icon name="check" />
                      <span>{saving ? "保存中…" : "立即保存生效"}</span>
                    </button>
                  )}
                  <button
                    type="button"
                    className="ghost sm"
                    onClick={() => {
                      if (isModal) onClose?.();
                      window.CreatorHubBridge?.navigate?.("settings", true);
                      requestAnimationFrame(() => {
                        window.CreatorHubWorkbench?.showSection?.("settings", "transcript");
                      });
                    }}
                  >
                    <Icon name="external" />
                    <span>查看「文案提取」配置</span>
                  </button>
                </div>
              </div>
            ) : scene === "shared_channel" ? (
              <div className="form-grid" style={{ marginBottom: "8px" }}>
                <div className="form-field" style={{ margin: 0 }}>
                  <label>选择提供 /v1/audio/speech 的共享渠道</label>
                  <SelectBox
                    full
                    value={ttsChannelId}
                    onChange={val => {
                      markDirty();
                      setTtsChannelId(val);
                      const nextCh = chList.find(c => c.id === (val || activeChId)) || chList[0] || null;
                      const isSf = String(nextCh?.base_url || "").toLowerCase().includes("siliconflow");
                      if (isSf && (!model || model === "tts-1")) {
                        setModel("FunAudioLLM/CosyVoice2-0.5B");
                        if (!voice || voice === "nova") setVoice("FunAudioLLM/CosyVoice2-0.5B:alex");
                      } else if (!isSf && model === "FunAudioLLM/CosyVoice2-0.5B") {
                        setModel("tts-1");
                        if (voice.startsWith("FunAudioLLM/CosyVoice2-0.5B:")) setVoice("nova");
                      }
                    }}
                    options={[
                      { value: "", label: `跟随当前激活渠道${curTtsCh ? `（${curTtsCh.display_name}）` : ""}` },
                      ...chList.map(c => ({ value: c.id, label: `${c.display_name}` })),
                    ]}
                  />
                </div>
                <div className="form-field" style={{ margin: 0 }}>
                  <label>网络访问方式</label>
                  <SelectBox
                    full
                    value={proxyMode}
                    onChange={val => { markDirty(); setProxyMode(val); }}
                    options={[
                      { value: "direct", label: "本机直连" },
                      { value: "system", label: `跟随系统代理${settings?.system_proxy_detected ? ` (${settings.system_proxy_detected})` : ""}` },
                      { value: "custom", label: "自定义代理地址" },
                    ]}
                  />
                </div>
              </div>
            ) : (
              <>
                {(scene === "volcengine" || scene === "minimax") && (
                  <div className="form-grid" style={{ marginBottom: "8px" }}>
                    <div className="form-field" style={{ margin: 0 }}>
                      <label>服务商切换</label>
                      <SelectBox
                        full
                        value={provider}
                        onChange={val => selectScenePreset(val)}
                        options={[
                          { value: "volcengine", label: "火山引擎豆包语音 (openspeech)" },
                          { value: "minimax", label: "MiniMax 海螺语音 (speech-01)" },
                        ]}
                      />
                    </div>
                    <div className="form-field" style={{ margin: 0 }}>
                      <label>{provider === "volcengine" ? "火山 AppID" : "MiniMax GroupID"}</label>
                      <input
                        value={appId}
                        onChange={e => { markDirty(); setAppId(e.target.value); }}
                        placeholder={provider === "volcengine" ? "填入豆包语音 AppID" : "填入 GroupID（可选）"}
                      />
                    </div>
                  </div>
                )}

                {(scene === "openai_compatible" || scene === "local_sidecar") && (
                  <div className="form-grid" style={{ marginBottom: "8px" }}>
                    <div className="form-field" style={{ margin: 0 }}>
                      <label>接口运行方式</label>
                      <SelectBox
                        full
                        value={scene}
                        onChange={val => selectScenePreset(val)}
                        options={[
                          { value: "openai_compatible", label: "云端 OpenAI 兼容语音接口 (/v1/audio/speech)" },
                          { value: "local_sidecar", label: "本机离线语音端口 (127.0.0.1 免密钥直连)" },
                        ]}
                      />
                    </div>
                    <div className="form-field" style={{ margin: 0 }}>
                      <label>快速填入常用地址</label>
                      <SelectBox
                        full
                        value=""
                        placeholder="点选填充常用语音服务地址…"
                        onChange={val => {
                          if (!val) return;
                          markDirty();
                          if (val === "local") selectScenePreset("local_sidecar");
                          else setBaseUrl(val);
                        }}
                        options={[
                          { value: "https://api.openai.com/v1", label: "OpenAI 官方 (https://api.openai.com/v1)" },
                          { value: "http://127.0.0.1:9880/v1", label: "本地离线语音服务端口 (127.0.0.1:9880)" },
                          { value: "http://127.0.0.1:8880/v1", label: "本地兼容语音服务端口 (127.0.0.1:8880)" },
                        ]}
                      />
                    </div>
                  </div>
                )}

                <div className="form-grid">
                  <div className="form-field" style={{ margin: 0 }}>
                    <label>TTS 接口地址</label>
                    <input
                      type="url"
                      value={baseUrl}
                      onChange={e => { markDirty(); setBaseUrl(e.target.value); }}
                      placeholder="https://api.siliconflow.cn/v1"
                    />
                  </div>
                  {scene !== "local_sidecar" && (
                    <div className="form-field" style={{ margin: 0 }}>
                      <label>API Key / Access Token（只写不回显）</label>
                      <div className="input-affix">
                        <input
                          type={showApiKey ? "text" : "password"}
                          autoComplete="new-password"
                          value={apiKey}
                          disabled={clearSavedKey}
                          onChange={e => { markDirty(); setApiKey(e.target.value); }}
                          placeholder={
                            clearSavedKey
                              ? "保存后将清除已存密钥"
                              : (keyAlreadySaved ? "✓ 已保存密钥（留空保持不变）" : "粘贴密钥 sk-...")
                          }
                        />
                        <button
                          type="button"
                          className="input-action"
                          onClick={() => setShowApiKey(v => !v)}
                          aria-label={showApiKey ? "隐藏密钥" : "显示密钥"}
                          title={showApiKey ? "隐藏密钥" : "显示密钥"}
                        >
                          <Icon name={showApiKey ? "eye-off" : "eye"} />
                        </button>
                      </div>
                      {Boolean(settings?.tts_api_key_set) && !isModal && (
                        <label className="mut" style={{ display: "inline-flex", alignItems: "center", gap: "6px", marginTop: "6px", fontSize: "12px", cursor: "pointer" }}>
                          <input
                            type="checkbox"
                            checked={clearSavedKey}
                            style={{ width: "auto", minHeight: 0 }}
                            onChange={e => {
                              markDirty();
                              setClearSavedKey(e.target.checked);
                              if (e.target.checked) setApiKey("");
                            }}
                          />
                          <span>清除已保存的独立 TTS 密钥</span>
                        </label>
                      )}
                    </div>
                  )}
                </div>
              </>
            )}

            <div className="form-grid" style={{ marginTop: "8px" }}>
              <div className="form-field" style={{ margin: 0 }}>
                <label>语音模型 ID</label>
                <input
                  value={model}
                  onChange={e => { markDirty(); setModel(e.target.value); }}
                  placeholder="FunAudioLLM/CosyVoice2-0.5B 或 tts-1"
                />
              </div>
              <div className="form-field" style={{ margin: 0 }}>
                <label>预设音色快选（也可在下方自由输入）</label>
                <SelectBox
                  full
                  value={voicePresets.some(v => v.value === voice) ? voice : "__custom__"}
                  onChange={val => {
                    if (val !== "__custom__") {
                      markDirty();
                      setVoice(val);
                    }
                  }}
                  options={[
                    ...voicePresets,
                    { value: "__custom__", label: "自定义音色 ID…" },
                  ]}
                />
              </div>
            </div>

            <div className="form-grid" style={{ marginTop: "8px" }}>
              <div className="form-field" style={{ margin: 0 }}>
                <label>当前默认音色 ID</label>
                <input
                  value={voice}
                  onChange={e => { markDirty(); setVoice(e.target.value); }}
                  placeholder="输入具体音色标识或专属声纹 URI"
                />
              </div>
              <div className="form-field" style={{ margin: 0 }}>
                <label>默认语速与网络访问</label>
                <div style={{ display: "grid", gridTemplateColumns: scene === "shared_channel" ? "1fr" : "116px minmax(0, 1fr)", gap: "8px" }}>
                  <SelectBox
                    full
                    value={String(Number(speed || 1).toFixed(2).replace(/\.?0+$/, "") === "1" ? "1.0" : speed)}
                    onChange={val => { markDirty(); setSpeed(val); }}
                    options={[
                      { value: "0.85", label: "0.85x 舒缓" },
                      { value: "1.0", label: "1.0x 标准" },
                      { value: "1.1", label: "1.1x 紧凑" },
                      { value: "1.2", label: "1.2x 快节奏" },
                      { value: "1.3", label: "1.3x 高密度" },
                    ]}
                  />
                  {scene !== "shared_channel" && (
                    <SelectBox
                      full
                      value={proxyMode}
                      onChange={val => { markDirty(); setProxyMode(val); }}
                      options={[
                        { value: "direct", label: "本机直连（国内硅基/火山/本地推荐）" },
                        { value: "system", label: `跟随系统代理${settings?.system_proxy_detected ? ` (${settings.system_proxy_detected})` : ""}` },
                        { value: "custom", label: "自定义代理地址" },
                      ]}
                    />
                  )}
                </div>
              </div>
            </div>

            {proxyMode === "custom" && (
              <div className="form-field" style={{ marginTop: "8px", marginBottom: 0 }}>
                <label>TTS 自定义代理地址</label>
                <input
                  value={proxyUrl}
                  onChange={e => { markDirty(); setProxyUrl(e.target.value); }}
                  placeholder="http://127.0.0.1:7890 或 socks5://127.0.0.1:1080"
                />
              </div>
            )}

            {(voiceCloneSupported || customVoices.length > 0) && (
              <details className="rx-voice-clone-details" style={{ marginTop: "10px" }}>
                <summary>
                  🎙️ 人声样本零样本音色复刻（上传 3~15 秒清晰人声干声，生成专属主播音色）
                  {customVoices.length > 0 ? ` · 已存 ${customVoices.length} 个` : ""}
                </summary>
                <div className="rx-voice-clone-body stack" style={{ gap: "8px", marginTop: "8px" }}>
                  {voiceCloneSupported ? (
                    <>
                      <div className="form-grid">
                        <div className="form-field" style={{ margin: 0 }}>
                          <label>专属音色名称</label>
                          <input
                            value={vcName}
                            onChange={e => setVcName(e.target.value)}
                            placeholder="例如：主理人沉稳口播本音"
                          />
                        </div>
                        <div className="form-field" style={{ margin: 0 }}>
                          <label>该段样本对应的朗读文字（建议如实填写，复刻更像）</label>
                          <input
                            value={vcPrompt}
                            onChange={e => setVcPrompt(e.target.value)}
                            placeholder="输入这段 3~15 秒录音里实际说的话…"
                          />
                        </div>
                      </div>
                      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", flexWrap: "wrap" }}>
                        <span className="mut" style={{ fontSize: "11.5px" }}>
                          {voiceCloneMode === "local"
                            ? "当前为本机离线语音服务模式：将保存标准化声纹样本并在合成时透传（MP3 / WAV / M4A），注册时自动同步保存当前配音配置。"
                            : "当前使用硅基流动 CosyVoice2 云端复刻：支持 MP3 / WAV / M4A 清晰单人干声，注册成功时将自动同步保存当前配音配置。"}
                        </span>
                        <div>
                          <input
                            ref={vcFileRef}
                            type="file"
                            accept="audio/*,.wav,.mp3,.m4a"
                            style={{ display: "none" }}
                            onChange={e => {
                              const f = e.target.files?.[0];
                              e.target.value = "";
                              if (f) handleEnrollCustomVoice(f);
                            }}
                          />
                          <button
                            type="button"
                            className="ghost sm"
                            disabled={vcBusy}
                            onClick={() => vcFileRef.current?.click()}
                          >
                            <Icon name="plus" />
                            <span>{vcBusy ? "正在提取声纹注册…" : "选择人声小样并复刻"}</span>
                          </button>
                        </div>
                      </div>
                    </>
                  ) : (
                    <span className="mut" style={{ fontSize: "11.5px" }}>
                      当前所选配音渠道暂不支持上传新的零样本复刻音色；如需复刻专属人声，请切换为「硅基流动 CosyVoice2」「复用『文案提取』硅基流动密钥」或「本机离线语音服务」。
                    </span>
                  )}

                  {customVoices.length > 0 && (
                    <div className="rx-kit-list">
                      {customVoices.map(cv => (
                        <div key={cv.id} className="rx-kit-item">
                          <div style={{ minWidth: 0 }}>
                            <b>{cv.name}</b>
                            <span className="mut"> · {cv.provider === "local_sidecar" ? "本地声纹样本" : "云端复刻声纹"}</span>
                          </div>
                          <div style={{ display: "flex", gap: "6px", flexShrink: 0 }}>
                            <button
                              type="button"
                              className="ghost sm rx-compact-btn"
                              onClick={() => {
                                markDirty();
                                setVoice(cv.voice_uri);
                                matrixToast(`已选用复刻音色「${cv.name}」`, "ok", 2000);
                              }}
                            >
                              <span>{voice === cv.voice_uri ? "✓ 当前使用" : "选用"}</span>
                            </button>
                            <button
                              type="button"
                              className="ghost sm danger rx-compact-btn"
                              disabled={vcDeletingId === cv.id}
                              onClick={() => handleDeleteCustomVoice(cv.id)}
                            >
                              <Icon name="trash" />
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </details>
            )}
          </div>
        )}
      </div>
      )}

      {/* TAB: AI 导演与复刻拆解模型 */}
      {activeTab === "director" && (
      <div className={isModal ? "stack" : "ac-section-box"} style={isModal ? { gap: "10px" } : undefined}>
        <div className="ac-section-title">
          <span>AI 导演改写、爆款复刻与翻译模型（默认自动复用全局共享渠道，一般无需调整）</span>
          <div style={{ display: "flex", gap: "6px", flexWrap: "wrap" }}>
            {onRefreshSettings && (
              <button type="button" className="ghost sm" disabled={refreshingChannels} onClick={handleRefreshChannels}>
                <Icon name="refresh" />
                <span>{refreshingChannels ? "刷新中…" : "刷新渠道模型"}</span>
              </button>
            )}
            {!isModal && (
              <button
                type="button"
                className="ghost sm"
                onClick={() => window.CreatorHubWorkbench?.showSection?.("settings", "ai")}
              >
                <span>管理共享渠道</span>
              </button>
            )}
          </div>
        </div>

        <div className="form-grid" style={{ margin: 0 }}>
          <div className="form-field" style={{ margin: 0 }}>
            <label>使用共享模型渠道</label>
            <SelectBox
              full
              value={directorCh}
              onChange={val => {
                markDirty();
                setDirectorCh(val);
                setDirectorModel("");
                setCustomDirectorModel(false);
              }}
              options={[
                { value: "", label: `跟随当前激活渠道${curCh ? `（${curCh.display_name}）` : ""}` },
                ...chList.map(c => ({ value: c.id, label: `${c.display_name} · ${c.recommended_llm_model || c.model || "默认模型"}` })),
              ]}
            />
          </div>
          <div className="form-field" style={{ margin: 0 }}>
            <label>AI 导演与多语种翻译模型</label>
            <SelectBox
              full
              value={customDirectorModel ? "__custom__" : directorModel}
              onChange={val => {
                markDirty();
                if (val === "__custom__") {
                  setCustomDirectorModel(true);
                } else {
                  setCustomDirectorModel(false);
                  setDirectorModel(val);
                }
              }}
              options={[
                { value: "", label: `自动推荐（${recModel || "渠道默认模型"}）` },
                ...llmModels.map(m => ({ value: m.id, label: m.name || m.id })),
                { value: "__custom__", label: "手动输入指定模型 ID…" },
              ]}
            />
          </div>
        </div>

        {customDirectorModel && (
          <div className="form-field" style={{ margin: 0 }}>
            <label>手动输入 AI 导演模型 ID</label>
            <input
              value={directorModel}
              onChange={e => { markDirty(); setDirectorModel(e.target.value); }}
              placeholder="输入该渠道支持的对话模型 ID（如 deepseek-chat / gpt-4o / claude-sonnet-4-5）"
            />
          </div>
        )}

        <details className="collection-advanced">
          <summary>高级选项：独立指定视觉分析模型（选封面 / 主体居中 / 水印识别）</summary>
          <div className="collection-advanced-body">
            <div className="form-field" style={{ margin: 0 }}>
              <label>视觉模型 ID（留空默认复用上方对话模型）</label>
              <input
                value={vlmModel}
                onChange={e => { markDirty(); setVlmModel(e.target.value); }}
                placeholder="例如：gpt-4o-mini / qwen-vl-max"
              />
            </div>
          </div>
        </details>
      </div>
      )}

      {/* TAB: AI 生图 / 生视频多渠道 API（极简 3 步填完，高级参数按需展开） */}
      {activeTab === "mediagen" && (
      <div
        ref={mgSectionRef}
        className={isModal ? "stack" : "ac-section-box"}
        style={isModal ? { gap: "12px" } : undefined}
      >
        <div className="rx-mg-add-bar">
          <span className="rx-mg-add-lbl">添加渠道：</span>
          <div className="rx-mg-add-pills">
            {[
              { type: "volcengine_jimeng", label: "即梦视觉 (AK/SK)" },
              { type: "minimax_h3", label: "MiniMax H3" },
              { type: "volcengine_ark", label: "火山方舟" },
              { type: "kling", label: "可灵 Kling" },
              { type: "openai_compatible", label: "聚合中转" },
            ].map(item => (
              <button
                key={item.type}
                type="button"
                className="ghost sm rx-compact-btn rx-mg-preset-pill"
                onClick={() => addMgPresetChannel(item.type)}
              >
                <Icon name="plus" />
                <span>{item.label}</span>
              </button>
            ))}
          </div>
        </div>

        {mgChannels.length > 0 ? (
          <div className="rx-mg-ch-list">
            {mgChannels.map(ch => {
              const preset = mgPresets[ch.provider_type] || {};
              const isOpen = mgActiveId === ch.id;
              const hasAk = Boolean(ch.api_key_set || ch._apiKey?.trim());
              const hasSk = Boolean(ch.secret_key_set || ch._secretKey?.trim());
              const isReady = Boolean(
                ch.enabled && ch.base_url && (
                  /127\.0\.0\.1|localhost/.test(ch.base_url) ||
                  (ch.provider_type === "volcengine_jimeng" ? (hasAk && hasSk) : hasAk)
                )
              );
              const testRes = mgTestMap[ch.id];
              const isDefV = mgDefVideoId === ch.id;
              const isDefI = mgDefImageId === ch.id;
              const presetVModels = preset.video_models || [];
              const isCustomVModel = Boolean(mgCustomModelIds[ch.id]) || (Boolean(ch.default_video_model) && !presetVModels.some(m => m.id === ch.default_video_model));
              const needsSecret = ch.provider_type === "volcengine_jimeng" || ch.provider_type === "kling";
              return (
                <div key={ch.id} className={`rx-mg-ch-card ${isOpen ? "is-open" : ""}`}>
                  <div className="rx-mg-ch-head" onClick={() => setMgActiveId(isOpen ? "" : ch.id)}>
                    <div className="rx-mg-ch-meta">
                      <span className={`rx-mini-dot ${isReady ? "is-ok" : ""}`} />
                      <b>{ch.name || ch.id}</b>
                      {ch.default_video_model && <span className="rx-meta-chip is-accent">{ch.default_video_model}</span>}
                      {isDefV && <span className="rx-meta-chip is-gold">默认主力</span>}
                      {!isReady && <span className="rx-meta-chip">待填密钥</span>}
                    </div>
                    <div className="rx-mg-ch-acts" onClick={e => e.stopPropagation()}>
                      <button
                        type="button"
                        className="ghost sm rx-compact-btn"
                        disabled={mgTestingId === ch.id}
                        onClick={() => handleTestMgChannel(ch)}
                        title="只做鉴权连通校验，不发起生视频、不扣费"
                      >
                        <Icon name="bolt" />
                        <span>{mgTestingId === ch.id ? "检测中…" : "测通"}</span>
                      </button>
                      <button
                        type="button"
                        className="ghost sm rx-compact-btn"
                        onClick={() => setMgActiveId(isOpen ? "" : ch.id)}
                      >
                        <span>{isOpen ? "收起" : "配置"}</span>
                      </button>
                      <button
                        type="button"
                        className="ghost sm danger rx-compact-btn"
                        onClick={() => removeMgChannel(ch.id)}
                        title="删除此渠道"
                      >
                        <Icon name="trash" />
                      </button>
                    </div>
                  </div>

                  {testRes && (
                    <div className={`rx-mg-test-inline ${testRes.ok ? "ok" : "err"}`}>
                      <b>{testRes.ok ? "✓" : "✗"}</b>
                      <span>{testRes.message || testRes.error}</span>
                      {testRes.latency_ms ? <em>{testRes.latency_ms}ms</em> : null}
                    </div>
                  )}

                  {isOpen && (
                    <div className="rx-mg-ch-body stack" style={{ gap: "10px" }}>
                      {/* 核心必填区：一眼看清只要填 2~3 项即可出片 */}
                      {ch.provider_type === "openai_compatible" && (
                        <div className="form-field" style={{ margin: 0 }}>
                          <label>中转站接口地址（Base URL）</label>
                          <input
                            value={ch.base_url || ""}
                            onChange={e => patchMgChannel(ch.id, d => { d.base_url = e.target.value; return d; })}
                            placeholder="例如：https://api.your-relay.com/v1"
                          />
                        </div>
                      )}

                      <div className="form-grid" style={{ margin: 0 }}>
                        <div className="form-field" style={{ margin: 0 }}>
                          <label>
                            {ch.provider_type === "volcengine_jimeng"
                              ? "Access Key ID (AKLT...)"
                              : ch.provider_type === "kling"
                                ? "Access Key（或中转 Token）"
                                : "API Key"}
                            {ch.api_key_set && !ch._clearKey && <span className="rx-key-saved-tag">已保存</span>}
                          </label>
                          <div className="input-affix">
                            <input
                              type={ch._showKey ? "text" : "password"}
                              value={ch._apiKey || ""}
                              onChange={e => patchMgChannel(ch.id, d => { d._apiKey = e.target.value; d._clearKey = false; return d; })}
                              placeholder={ch.api_key_set ? "已安全保存（留空保持不变）" : "粘贴密钥"}
                              autoComplete="new-password"
                            />
                            <button
                              type="button"
                              className="input-action"
                              onClick={() => patchMgChannel(ch.id, d => { d._showKey = !d._showKey; return d; })}
                              aria-label="切换密钥可见性"
                            >
                              <Icon name={ch._showKey ? "eye-off" : "eye"} />
                            </button>
                          </div>
                        </div>

                        {needsSecret ? (
                          <div className="form-field" style={{ margin: 0 }}>
                            <label>
                              {ch.provider_type === "volcengine_jimeng" ? "Secret Access Key" : "Secret Key（中转可留空）"}
                              {ch.secret_key_set && !ch._clearSecret && <span className="rx-key-saved-tag">已保存</span>}
                            </label>
                            <div className="input-affix">
                              <input
                                type={ch._showSecret ? "text" : "password"}
                                value={ch._secretKey || ""}
                                onChange={e => patchMgChannel(ch.id, d => { d._secretKey = e.target.value; d._clearSecret = false; return d; })}
                                placeholder={ch.secret_key_set ? "已安全保存（留空保持不变）" : "粘贴 Secret Key"}
                                autoComplete="new-password"
                              />
                              <button
                                type="button"
                                className="input-action"
                                onClick={() => patchMgChannel(ch.id, d => { d._showSecret = !d._showSecret; return d; })}
                                aria-label="切换 Secret Key 可见性"
                              >
                                <Icon name={ch._showSecret ? "eye-off" : "eye"} />
                              </button>
                            </div>
                          </div>
                        ) : (
                          <div className="form-field" style={{ margin: 0 }}>
                            <label>默认视频模型</label>
                            <SelectBox
                              full
                              value={isCustomVModel ? "__custom__" : (ch.default_video_model || "")}
                              onChange={val => {
                                if (val === "__custom__") {
                                  setMgCustomModelIds(prev => ({ ...prev, [ch.id]: true }));
                                } else {
                                  setMgCustomModelIds(prev => ({ ...prev, [ch.id]: false }));
                                  patchMgChannel(ch.id, d => { d.default_video_model = val; return d; });
                                }
                              }}
                              options={[
                                ...presetVModels.map(m => ({ value: m.id, label: m.label })),
                                { value: "__custom__", label: "手动输入自定义模型 ID…" },
                              ]}
                            />
                          </div>
                        )}
                      </div>

                      {needsSecret && (
                        <div className="form-grid" style={{ margin: 0 }}>
                          <div className="form-field" style={{ margin: 0 }}>
                            <label>默认视频模型</label>
                            <SelectBox
                              full
                              value={isCustomVModel ? "__custom__" : (ch.default_video_model || "")}
                              onChange={val => {
                                if (val === "__custom__") {
                                  setMgCustomModelIds(prev => ({ ...prev, [ch.id]: true }));
                                } else {
                                  setMgCustomModelIds(prev => ({ ...prev, [ch.id]: false }));
                                  patchMgChannel(ch.id, d => { d.default_video_model = val; return d; });
                                }
                              }}
                              options={[
                                ...presetVModels.map(m => ({ value: m.id, label: m.label })),
                                { value: "__custom__", label: "手动输入自定义模型 ID…" },
                              ]}
                            />
                          </div>
                          {isCustomVModel ? (
                            <div className="form-field" style={{ margin: 0 }}>
                              <label>自定义模型 ID</label>
                              <input
                                value={ch.default_video_model || ""}
                                onChange={e => patchMgChannel(ch.id, d => { d.default_video_model = e.target.value; return d; })}
                                placeholder="例如：jimeng_t2v_v30 / kling-v3"
                              />
                            </div>
                          ) : (
                            <div style={{ display: "flex", alignItems: "flex-end", justifyContent: "flex-end", gap: "8px", paddingBottom: "2px" }}>
                              <button
                                type="button"
                                className={`ghost sm rx-compact-btn ${isDefV ? "is-on" : ""}`}
                                onClick={() => { markDirty(); setMgDefVideoId(ch.id); }}
                              >
                                <span>{isDefV ? "✓ 默认生视频渠道" : "设为默认视频"}</span>
                              </button>
                            </div>
                          )}
                        </div>
                      )}

                      {!needsSecret && isCustomVModel && (
                        <div className="form-field" style={{ margin: 0 }}>
                          <label>手动输入自定义视频模型 ID</label>
                          <input
                            value={ch.default_video_model || ""}
                            onChange={e => patchMgChannel(ch.id, d => { d.default_video_model = e.target.value; return d; })}
                            placeholder="例如：MiniMax-H3 / doubao-seedance-2-0-260128 / sora-2"
                          />
                        </div>
                      )}

                      {/* 折叠低频高级选项，保持主配置区清爽易读 */}
                      <details className="rx-mg-adv-details">
                        <summary>高级参数（生图模型 / 接口地址 / 默认画质时长 / 代理 / 自定义路径）</summary>
                        <div className="stack" style={{ gap: "9px", paddingTop: "10px" }}>
                          <div className="form-grid" style={{ margin: 0 }}>
                            <div className="form-field" style={{ margin: 0 }}>
                              <label>渠道显示名称</label>
                              <input
                                value={ch.name || ""}
                                onChange={e => patchMgChannel(ch.id, d => { d.name = e.target.value; return d; })}
                                placeholder="例如：即梦主力通道"
                              />
                            </div>
                            <div className="form-field" style={{ margin: 0 }}>
                              <label>默认生图模型（关键帧 / 垫图）</label>
                              <input
                                value={ch.default_image_model || ""}
                                onChange={e => patchMgChannel(ch.id, d => { d.default_image_model = e.target.value; return d; })}
                                placeholder="如 jimeng_t2i_v30 / image-01"
                              />
                            </div>
                          </div>

                          {ch.provider_type !== "openai_compatible" && (
                            <div className="form-field" style={{ margin: 0 }}>
                              <div className="rx-field-head">
                                <label style={{ whiteSpace: "nowrap" }}>API Base URL</label>
                                {Array.isArray(preset.alt_base_urls) && preset.alt_base_urls.length > 1 && (
                                  <div style={{ display: "inline-flex", gap: "6px", flexWrap: "wrap" }}>
                                    {preset.alt_base_urls.map(u => (
                                      <button
                                        key={u}
                                        type="button"
                                        className="rx-text-action"
                                        onClick={() => patchMgChannel(ch.id, d => { d.base_url = u; return d; })}
                                      >
                                        {u.replace(/^https?:\/\//, "").split("/")[0]}
                                      </button>
                                    ))}
                                  </div>
                                )}
                              </div>
                              <input
                                value={ch.base_url || ""}
                                onChange={e => patchMgChannel(ch.id, d => { d.base_url = e.target.value; return d; })}
                                placeholder={preset.default_base_url || "https://..."}
                              />
                            </div>
                          )}

                          <div className="form-grid" style={{ margin: 0 }}>
                            <div className="form-field" style={{ margin: 0 }}>
                              <label>默认画质 / 时长 / 协议模式</label>
                              <div style={{ display: "grid", gridTemplateColumns: "1fr 82px 1fr", gap: "6px" }}>
                                <SelectBox
                                  full
                                  value={ch.default_resolution || ""}
                                  onChange={val => patchMgChannel(ch.id, d => { d.default_resolution = val; return d; })}
                                  options={[
                                    { value: "", label: "默认画质" },
                                    ...(preset.resolutions || ["720P", "768P", "1080P", "2K", "pro", "std"]).map(r => ({ value: r, label: r })),
                                  ]}
                                />
                                <SelectBox
                                  full
                                  value={String(ch.default_duration || 5)}
                                  onChange={val => patchMgChannel(ch.id, d => { d.default_duration = Number(val); return d; })}
                                  options={[4, 5, 6, 8, 10, 12, 15].map(s => ({ value: String(s), label: `${s}s` }))}
                                />
                                <SelectBox
                                  full
                                  value={ch.api_variant || "auto"}
                                  onChange={val => patchMgChannel(ch.id, d => { d.api_variant = val; return d; })}
                                  options={
                                    ch.provider_type === "minimax_h3"
                                      ? [
                                          { value: "auto", label: "自动 (H3→v2)" },
                                          { value: "v2", label: "强制 H3 v2" },
                                          { value: "v1", label: "强制 v1" },
                                        ]
                                      : ch.provider_type === "openai_compatible"
                                        ? [
                                            { value: "auto", label: "自动探测" },
                                            { value: "videos_generations", label: "/videos/generations" },
                                            { value: "openai_videos", label: "/v1/videos" },
                                            { value: "custom", label: "自定义路径…" },
                                          ]
                                        : [{ value: "auto", label: "官方标准" }]
                                  }
                                />
                              </div>
                            </div>
                            <div className="form-field" style={{ margin: 0 }}>
                              <label>网络代理</label>
                              <SelectBox
                                full
                                value={ch.proxy_mode || "direct"}
                                onChange={val => patchMgChannel(ch.id, d => { d.proxy_mode = val; return d; })}
                                options={[
                                  { value: "direct", label: "本机直连（国内官方推荐）" },
                                  { value: "system", label: `跟随系统代理${settings?.system_proxy_detected ? ` (${settings.system_proxy_detected})` : ""}` },
                                  { value: "custom", label: "自定义代理" },
                                ]}
                              />
                            </div>
                          </div>

                          {ch.provider_type === "openai_compatible" && ch.api_variant === "custom" && (
                            <div className="form-grid" style={{ margin: 0 }}>
                              <div className="form-field" style={{ margin: 0 }}>
                                <label>自定义提交路径</label>
                                <input
                                  value={ch.submit_path || ""}
                                  onChange={e => patchMgChannel(ch.id, d => { d.submit_path = e.target.value; return d; })}
                                  placeholder="/v1/videos/generations"
                                />
                              </div>
                              <div className="form-field" style={{ margin: 0 }}>
                                <label>自定义轮询路径（含 {"{task_id}"}）</label>
                                <input
                                  value={ch.poll_path || ""}
                                  onChange={e => patchMgChannel(ch.id, d => { d.poll_path = e.target.value; return d; })}
                                  placeholder="/v1/videos/generations/{task_id}"
                                />
                              </div>
                            </div>
                          )}

                          {ch.proxy_mode === "custom" && (
                            <div className="form-field" style={{ margin: 0 }}>
                              <label>自定义代理地址</label>
                              <input
                                value={ch.proxy_url || ""}
                                onChange={e => patchMgChannel(ch.id, d => { d.proxy_url = e.target.value; return d; })}
                                placeholder="http://127.0.0.1:7890"
                              />
                            </div>
                          )}

                          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "10px", flexWrap: "wrap" }}>
                            <div style={{ display: "flex", gap: "14px", flexWrap: "wrap" }}>
                              <label className="rx-inline-switch">
                                <input
                                  type="checkbox"
                                  checked={ch.enabled !== false}
                                  onChange={e => patchMgChannel(ch.id, d => { d.enabled = e.target.checked; return d; })}
                                />
                                <span>启用渠道</span>
                              </label>
                              {preset.supports_audio !== false && (
                                <label className="rx-inline-switch">
                                  <input
                                    type="checkbox"
                                    checked={Boolean(ch.default_generate_audio)}
                                    onChange={e => patchMgChannel(ch.id, d => { d.default_generate_audio = e.target.checked; return d; })}
                                  />
                                  <span>默认生成原生音效/对白</span>
                                </label>
                              )}
                            </div>
                            <div style={{ display: "flex", gap: "6px" }}>
                              <button
                                type="button"
                                className={`ghost sm rx-compact-btn ${isDefV ? "is-on" : ""}`}
                                onClick={() => { markDirty(); setMgDefVideoId(ch.id); }}
                              >
                                <span>{isDefV ? "✓ 默认生视频" : "设为默认视频"}</span>
                              </button>
                              <button
                                type="button"
                                className={`ghost sm rx-compact-btn ${isDefI ? "is-on" : ""}`}
                                onClick={() => { markDirty(); setMgDefImageId(ch.id); }}
                              >
                                <span>{isDefI ? "✓ 默认生图" : "设为默认生图"}</span>
                              </button>
                            </div>
                          </div>
                        </div>
                      </details>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        ) : (
          <div className="rx-mg-empty-guide">
            <b>三步接入 AI 视频生成（即梦 / 可灵 / MiniMax H3 / 聚合中转）</b>
            <p>① 点击上方任一平台按钮添加渠道 → ② 填入 API Key（即梦视觉/可灵填 AK & SK）并选默认模型 → ③ 点「测通」后保存，即可在分镜台本与 API 画布中一键生成视频。</p>
          </div>
        )}
      </div>
      )}

      {/* TAB: 本地 GPU 硬件编码、剪映联动与资产维护 */}
      {activeTab === "render" && (
      <div className={isModal ? "stack" : "ac-section-box"} style={isModal ? { gap: "10px" } : undefined}>
        <div className="ac-section-title">
          <span>本地 GPU 硬件加速、剪映草稿联动与目录维护（已探测：{hwList.join(" / ")}）</span>
          {!isModal && (
            <div style={{ display: "flex", gap: "6px", flexWrap: "wrap" }}>
              {onOpenBrandKits && (
                <button type="button" className="ghost sm" onClick={onOpenBrandKits}>
                  <Icon name="palette" />
                  <span>品牌视觉套件{customKitsCount > 0 ? ` (${customKitsCount})` : ""}</span>
                </button>
              )}
              {onOpenRecipes && (
                <button type="button" className="ghost sm" onClick={onOpenRecipes}>
                  <Icon name="layers" />
                  <span>管理自定义配方{customRecipesCount > 0 ? ` (${customRecipesCount})` : ""}</span>
                </button>
              )}
              <button type="button" className="ghost sm" disabled={clearingCache} onClick={handleClearCacheInline}>
                <Icon name="trash" />
                <span>{clearingCache ? "正在清理…" : "清理二创缓存"}</span>
              </button>
            </div>
          )}
        </div>

        <div className="form-grid" style={{ margin: 0 }}>
          <div className="form-field" style={{ margin: 0 }}>
            <label>视频编码硬件加速策略</label>
            <SelectBox
              full
              value={hwAccel}
              onChange={val => { markDirty(); setHwAccel(val); }}
              options={[
                { value: "auto", label: `智能优先硬件加速（当前命中 ${settings?.selected_encoder || "libx264"}，失败自动回退 CPU）` },
                { value: "nvenc", label: "NVIDIA NVENC (h264_nvenc)" },
                { value: "qsv", label: "Intel QuickSync (h264_qsv)" },
                { value: "amf", label: "AMD AMF (h264_amf)" },
                { value: "cpu", label: "纯 CPU 兼容模式 (libx264)" },
              ]}
            />
          </div>
          <div className="form-field" style={{ margin: 0 }}>
            <label>剪映专业版 / CapCut 草稿自动同步目录（可选）</label>
            <div className={settings?.jianying_detected_dir && jianyingDir !== settings.jianying_detected_dir ? "smart-target-input" : undefined}>
              <input
                value={jianyingDir}
                onChange={e => { markDirty(); setJianyingDir(e.target.value); }}
                placeholder={settings?.jianying_detected_dir || "留空仅导出到工程目录，或填入 com.lveditor.draft 路径"}
              />
              {settings?.jianying_detected_dir && jianyingDir !== settings.jianying_detected_dir && (
                <button
                  type="button"
                  className="smart-target-action"
                  onClick={() => { markDirty(); setJianyingDir(settings.jianying_detected_dir); }}
                >
                  填入探测目录
                </button>
              )}
            </div>
          </div>
          <div className="form-field" style={{ margin: 0 }}>
            <label>二创成片默认输出目录</label>
            <input
              value={outputDir}
              onChange={e => { markDirty(); setOutputDir(e.target.value); }}
              placeholder="media/remix"
            />
          </div>
        </div>
      </div>
      )}

      {testResult && activeTab === "tts" && (
        <div className={`rx-test-banner ${testResult.ok ? "ok" : "err"}`} role="status">
          <div>
            <b>{testResult.ok ? "✓ 连通正常" : "✗ 检测未通过"}</b>
            <span>{testResult.detail || testResult.error}</span>
          </div>
          {testResult.audio_data_uri && (
            <audio controls autoPlay src={testResult.audio_data_uri} style={{ height: "32px", maxWidth: "260px" }} />
          )}
        </div>
      )}
    </div>
  );

  if (!isModal) {
    return (
      <form className="stack rx-settings-page-form" onSubmit={handleSave}>
        {formBody}
        <div className="form-actions">
          <span className="status-text" role="status" aria-live="polite">
            {saveNote || (ttsConfigUnsaved ? "当前有未保存的配置修改，请点击「保存设置」使其全局生效" : "")}
          </span>
          <button type="button" className="ghost" disabled={testing || saving} onClick={handleAudition}>
            <Icon name="bolt" />
            <span>{testing ? "正在合成试听…" : (scene === "no_tts" ? "一键检测当前配置" : "合成一句并当场试听")}</span>
          </button>
          <button type="submit" disabled={saving}>
            <Icon name="check" />
            <span>{saving ? "保存中…" : "保存设置"}</span>
          </button>
        </div>
      </form>
    );
  }

  return (
    <form className="mx-modal-card rx-setup-modal" onSubmit={handleSave}>
      <div className="mx-modal-head">
        <h3><Icon name="settings" /> 视频二创引擎配置中心</h3>
        <div style={{ display: "flex", alignItems: "center", gap: "6px" }}>
          <button
            type="button"
            className="ghost sm"
            disabled={saving}
            onClick={() => {
              onClose?.();
              navigateToRemixSettingsTab();
            }}
            title="前往【设置 → 视频二创】查看完整配置页、输出目录与预设管理"
          >
            <Icon name="settings" />
            <span>完整设置页</span>
          </button>
          <button type="button" className="ghost sm" disabled={saving} onClick={onClose} aria-label="关闭"><Icon name="x" /></button>
        </div>
      </div>

      {formBody}

      <div className="mx-modal-foot">
        {activeTab === "tts" ? (
          <button type="button" className="ghost" disabled={testing || saving} onClick={handleAudition}>
            <Icon name="play" />
            <span>{testing ? "正在合成试听…" : (scene === "no_tts" ? "检查环境状态" : "合成一句试听")}</span>
          </button>
        ) : (
          <span className="mut" style={{ fontSize: "12px" }}>
            {activeTab === "mediagen" ? "点击渠道右上角「测通」免扣费验证 Key，最后点右侧保存" : "修改后点击右侧保存即全局生效"}
          </span>
        )}
        <div style={{ display: "flex", gap: "8px", marginLeft: "auto" }}>
          <button type="button" className="ghost" disabled={saving} onClick={onClose}>取消</button>
          <button type="submit" disabled={saving}>
            <Icon name="check" />
            <span>
              {saving
                ? "保存中…"
                : isRenderPrompt
                  ? (scene === "no_tts" ? "保存为原声并立即渲染" : "保存配音并立即渲染")
                  : "保存配置"}
            </span>
          </button>
        </div>
      </div>
    </form>
  );
}

export function RemixQuickSetupModal({
  open,
  onClose,
  settings,
  onSaved,
  promptReason = "",
  initialFocus = "",
  onSwitchOriginalAndRender = null,
}) {
  useEffect(() => {
    if (!open) return undefined;
    const onKey = e => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose?.();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;
  return createPortal(
    <div
      className="mx-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="视频二创极速配置"
      onClick={e => { if (e.target === e.currentTarget) onClose?.(); }}
    >
      <RemixSettingsForm
        mode="modal"
        active={open}
        settings={settings}
        onSaved={onSaved}
        onClose={onClose}
        promptReason={promptReason}
        initialFocus={initialFocus}
        onSwitchOriginalAndRender={onSwitchOriginalAndRender}
      />
    </div>,
    document.body
  );
}

export function RemixSettingsPage({ ctx }) {
  const rootRef = useRef(null);
  const [settings, setSettings] = useState(null);
  const [loading, setLoading] = useState(false);
  const [brandKitOpen, setBrandKitOpen] = useState(false);
  const [recipeOpen, setRecipeOpen] = useState(false);

  const loadSettings = useCallback(async () => {
    setLoading(true);
    try {
      const data = await matrixApi("/api/remix/settings");
      setSettings(data);
      return data;
    } catch {
      // workbench connection banner handles read errors
      return null;
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadSettings();
  }, [loadSettings]);

  useEffect(() => {
    if (ctx?.tab === "settings") {
      loadSettings();
    }
  }, [ctx?.tab, loadSettings]);

  // 当用户在「设置」内部从「AI 文案 / 文案提取」切到「视频二创」子页签时，自动拉取最新同源凭证与渠道状态
  useEffect(() => {
    const tabPanel = rootRef.current?.closest(".wb-tabpanel");
    if (!tabPanel) return undefined;
    const obs = new MutationObserver(() => {
      if (!tabPanel.hidden) {
        loadSettings();
      }
    });
    obs.observe(tabPanel, { attributes: true, attributeFilter: ["hidden"] });
    return () => obs.disconnect();
  }, [loadSettings]);

  useEffect(() => {
    const onUpdated = e => {
      if (e.detail?.resolved) {
        setSettings(e.detail);
      } else {
        loadSettings();
      }
    };
    window.addEventListener("creatorhub:remix-settings:updated", onUpdated);
    return () => window.removeEventListener("creatorhub:remix-settings:updated", onUpdated);
  }, [loadSettings]);

  return (
    <div ref={rootRef} className="rx-settings-page-wrap">
      <div className="card-head">
        <span className="card-ic"><Icon name="film" /></span>
        <h2>
          视频二创{" "}
          <span className="sub">配音合成 · 同源复用「文案提取」密钥 · AI 导演渠道与本地 GPU 渲染引擎</span>
        </h2>
      </div>

      {!settings && loading ? (
        <div className="mut" style={{ padding: "18px 4px", fontSize: "13px" }}>正在读取视频二创引擎与共享渠道配置…</div>
      ) : (
        <RemixSettingsForm
          mode="page"
          active
          settings={settings}
          onSaved={saved => setSettings(saved)}
          onRefreshSettings={loadSettings}
          onOpenBrandKits={() => setBrandKitOpen(true)}
          onOpenRecipes={() => setRecipeOpen(true)}
        />
      )}

      <RemixBrandKitModal
        open={brandKitOpen}
        onClose={() => setBrandKitOpen(false)}
        brandKits={settings?.all_brand_kits || []}
        onSavedBrandKits={() => loadSettings()}
        onCacheCleared={() => loadSettings()}
      />

      <RemixRecipeModal
        open={recipeOpen}
        onClose={() => setRecipeOpen(false)}
        recipes={settings?.recipes || []}
        onSavedRecipes={() => loadSettings()}
      />
    </div>
  );
}

export function RemixMediaPickerModal({
  open,
  onClose,
  onPickItem,
  onUploadFiles,
  busy,
  titleOverride = "",
  uploadLabel = "",
}) {
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(false);
  const [q, setQ] = useState("");
  const [pf, setPf] = useState("all");

  const loadCandidates = useCallback(async () => {
    setLoading(true);
    try {
      const params = new URLSearchParams({
        platform: pf,
        local_only: "true",
        page: "1",
        page_size: "24",
      });
      if (q.trim()) params.set("q", q.trim());
      const res = await matrixApi(`/api/matrix/media-hub?${params.toString()}`);
      setItems(Array.isArray(res.items) ? res.items : []);
    } catch (_) {
      setItems([]);
    } finally {
      setLoading(false);
    }
  }, [pf, q]);

  useEffect(() => {
    if (!open) return undefined;
    const timer = setTimeout(() => {
      loadCandidates();
    }, q.trim() ? 220 : 0);
    return () => clearTimeout(timer);
  }, [open, loadCandidates, q]);

  useEffect(() => {
    if (!open) return undefined;
    const onKey = e => {
      if (e.key === "Escape" && !busy) {
        e.preventDefault();
        onClose?.();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, busy, onClose]);

  if (!open) return null;

  return createPortal(
    <div className="mx-modal-backdrop" role="dialog" aria-modal="true" aria-label={titleOverride || "从汇总库选择二创素材"} onClick={e => { if (e.target === e.currentTarget && !busy) onClose?.(); }}>
      <div className="mx-modal-card rx-picker-modal">
        <div className="mx-modal-head">
          <h3><Icon name="image" /> {titleOverride || "选择本地素材创建视频二创工程"}</h3>
          <button type="button" className="ghost sm" disabled={busy} onClick={onClose}><Icon name="x" /></button>
        </div>

        <div className="rx-picker-toolbar">
          <label className="mx-search-box" style={{ flex: 1 }}>
            <Icon name="search" />
            <input
              type="search"
              value={q}
              onChange={e => setQ(e.target.value)}
              placeholder="搜索已下载到本地的作品标题、作者或关键词…"
            />
          </label>
          <SelectBox
            value={pf}
            onChange={setPf}
            options={[
              { value: "all", label: "全部平台", icon: "globe" },
              ...PLATFORMS.map(p => ({ value: p.id, label: p.name, dot: p.color })),
            ]}
          />
          <label className="rx-upload-inline-btn">
            <input
              type="file"
              multiple
              accept="video/*,image/*"
              disabled={busy}
              onChange={e => {
                const files = Array.from(e.target.files || []);
                e.target.value = "";
                if (files.length) onUploadFiles?.(files);
              }}
            />
            <Icon name="upload" />
            <span>{uploadLabel || "直接上传本地视频/图集"}</span>
          </label>
        </div>

        <div className="rx-picker-grid">
          {loading ? (
            <div className="mx-empty-compact">正在加载本地已就绪素材…</div>
          ) : items.length === 0 ? (
            <div className="mx-empty-compact">
              暂无匹配的已下载本地素材；请点击右上角「直接上传本地视频/图集」，或先在监控/采集/链接下载中保存视频。
            </div>
          ) : (
            items.map(it => {
              const pMeta = PF_MAP[it.platform] || { short: it.platform, color: "#64748b" };
              return (
                <button
                  key={it.uid}
                  type="button"
                  disabled={busy}
                  className="rx-picker-card"
                  onClick={() => onPickItem?.(it)}
                >
                  <div className="rx-picker-thumb">
                    {it.cover_url ? (
                      <img src={safeThumb(it.cover_url)} alt="" loading="lazy" />
                    ) : (
                      <Icon name={it.media_type === "images" ? "image" : "film"} />
                    )}
                    <span className="mx-mini-pf" style={{ "--pf-c": pMeta.color }}>{pMeta.short}</span>
                    {it.transcript_status === "done" && <em className="rx-picker-tr">含逐字稿</em>}
                  </div>
                  <div className="rx-picker-meta">
                    <b>{it.desc}</b>
                    <small className="mut">{it.author_name} · {it.source_label}</small>
                  </div>
                </button>
              );
            })
          )}
        </div>
      </div>
    </div>,
    document.body
  );
}

export function RemixBrandKitModal({ open, onClose, brandKits, onSavedBrandKits, onCacheCleared }) {
  const [customKits, setCustomKits] = useState([]);
  const [name, setName] = useState("");
  const [groupName, setGroupName] = useState("");
  const [theme, setTheme] = useState("clean_editorial");
  const [footerTxt, setFooterTxt] = useState("");
  const [logoPath, setLogoPath] = useState("");
  const [saving, setSaving] = useState(false);
  const [clearing, setClearing] = useState(false);

  useEffect(() => {
    if (open && Array.isArray(brandKits)) {
      setCustomKits(brandKits.filter(k => !k.builtin));
    }
  }, [open, brandKits]);

  useEffect(() => {
    if (!open) return undefined;
    const onKey = e => {
      if (e.key === "Escape" && !saving && !clearing) {
        e.preventDefault();
        onClose?.();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, saving, clearing, onClose]);

  if (!open) return null;

  const addKit = async e => {
    e?.preventDefault?.();
    if (!name.trim()) {
      matrixToast("请填写品牌套件名称", "info");
      return;
    }
    const newKit = {
      id: `kit_${Date.now().toString(36)}`,
      name: name.trim(),
      description: groupName.trim() ? `绑定分组：${groupName.trim()}` : "自定义品牌视觉套件",
      matrix_group_name: groupName.trim(),
      header_theme: theme,
      subtitle_preset: theme === "xhs_cream" ? "xhs_soft_box" : (theme === "cyber_cyan" ? "bilingual_cinema" : "douyin_bold_yellow"),
      bg_color: theme === "xhs_cream" ? "#2A2420" : (theme === "cyber_cyan" ? "#11161F" : (theme === "crimson_pop" ? "#171314" : "#141413")),
      primary_color: "#FAFAF8",
      highlight_color: theme === "crimson_pop" ? "#E57A66" : (theme === "cyber_cyan" ? "#7EB4D6" : (theme === "xhs_cream" ? "#DF9A6E" : "#ECC268")),
      default_footer_text: footerTxt.trim(),
      logo_path: logoPath.trim(),
      logo_corner: "top_right",
      intro_path: "",
      outro_path: "",
      default_voice: "",
      builtin: false,
    };
    setSaving(true);
    try {
      const next = [...customKits, newKit];
      const res = await matrixApi("/api/remix/brand-kits", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ items: next }),
      });
      setCustomKits((res.items || []).filter(k => !k.builtin));
      onSavedBrandKits?.(res.items || []);
      setName("");
      setGroupName("");
      setFooterTxt("");
      setLogoPath("");
      matrixToast("已新增自定义品牌套件", "ok");
    } catch (err) {
      matrixToast("保存品牌套件失败：" + err.message, "err");
    } finally {
      setSaving(false);
    }
  };

  const removeKit = async id => {
    const next = customKits.filter(k => k.id !== id);
    setSaving(true);
    try {
      const res = await matrixApi("/api/remix/brand-kits", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ items: next }),
      });
      setCustomKits((res.items || []).filter(k => !k.builtin));
      onSavedBrandKits?.(res.items || []);
      matrixToast("品牌套件已删除", "ok");
    } catch (err) {
      matrixToast("删除失败：" + err.message, "err");
    } finally {
      setSaving(false);
    }
  };

  const clearCache = async () => {
    setClearing(true);
    try {
      const res = await matrixApi("/api/remix/cache/clear", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ scope: "all" }),
      });
      const mb = ((res.freed_bytes || 0) / (1024 * 1024)).toFixed(1);
      matrixToast(`已清理 ${res.removed_files || 0} 个缓存与预演临时文件（释放 ${mb} MB）`, "ok");
      onCacheCleared?.();
    } catch (err) {
      matrixToast("清理缓存失败：" + err.message, "err");
    } finally {
      setClearing(false);
    }
  };

  return createPortal(
    <div className="mx-modal-backdrop" role="dialog" aria-modal="true" aria-label="品牌套件与缓存管理" onClick={e => { if (e.target === e.currentTarget) onClose?.(); }}>
      <div className="mx-modal-card rx-setup-modal">
        <div className="mx-modal-head">
          <h3><Icon name="palette" /> 品牌视觉套件（Brand Kit）与缓存维护</h3>
          <button type="button" className="ghost sm" onClick={onClose}><Icon name="x" /></button>
        </div>

        <form className="stack" style={{ gap: "10px" }} onSubmit={addKit}>
          <div className="form-grid">
            <div className="form-field" style={{ margin: 0 }}>
              <label>新建套件名称</label>
              <input value={name} onChange={e => setName(e.target.value)} placeholder="如：职场效率主号套件" />
            </div>
            <div className="form-field" style={{ margin: 0 }}>
              <label>绑定矩阵分组名（群发变体自动套用）</label>
              <input value={groupName} onChange={e => setGroupName(e.target.value)} placeholder="可选：填入账号矩阵组名称" />
            </div>
          </div>
          <div className="form-grid">
            <div className="form-field" style={{ margin: 0 }}>
              <label>主题色板</label>
              <SelectBox
                full
                value={theme}
                onChange={setTheme}
                options={[
                  { value: "clean_editorial", label: "原片白金（大众默认）" },
                  { value: "gold_dark", label: "黑胶流金 (gold_dark)" },
                  { value: "crimson_pop", label: "朱砂燃点 (crimson_pop)" },
                  { value: "xhs_cream", label: "燕麦奶霜 (xhs_cream)" },
                  { value: "cyber_cyan", label: "雾蓝深空 (cyber_cyan)" },
                  { value: "minimal_glass", label: "烟熏纯白 (minimal_glass)" },
                ]}
              />
            </div>
            <div className="form-field" style={{ margin: 0 }}>
              <label>默认底部关注引导词</label>
              <input value={footerTxt} onChange={e => setFooterTxt(e.target.value)} placeholder="如：关注我，每天拆解一个底层思维" />
            </div>
          </div>
          <div className="form-field" style={{ margin: 0 }}>
            <label>品牌角标 PNG 路径（可选，位于 data/ 或 media/ 目录下）</label>
            <input value={logoPath} onChange={e => setLogoPath(e.target.value)} placeholder="留空不叠加 Logo" />
          </div>
          <div style={{ display: "flex", justifyContent: "flex-end" }}>
            <button type="submit" className="sm" disabled={saving}><Icon name="plus" />添加品牌套件</button>
          </div>
        </form>

        {customKits.length > 0 && (
          <div className="rx-kit-list">
            {customKits.map(k => (
              <div key={k.id} className="rx-kit-item">
                <div>
                  <b>{k.name}</b>
                  <span className="mut"> · {k.header_theme}{k.matrix_group_name ? ` · 绑定分组「${k.matrix_group_name}」` : ""}</span>
                </div>
                <button type="button" className="ghost sm danger" onClick={() => removeKit(k.id)}><Icon name="trash" /></button>
              </div>
            ))}
          </div>
        )}

        <div className="mx-modal-foot" style={{ justifyContent: "space-between", marginTop: "12px" }}>
          <button type="button" className="ghost sm" disabled={clearing} onClick={clearCache}>
            <Icon name="trash" /><span>{clearing ? "正在清理…" : "一键清理切片/配音/叠层缓存"}</span>
          </button>
          <button type="button" onClick={onClose}>完成</button>
        </div>
      </div>
    </div>,
    document.body
  );
}


export function RemixRecipeModal({
  open,
  onClose,
  recipes,
  seedSpec = null,
  initialEditRecipe = null,
  onSavedRecipes,
  onSelectRecipe,
}) {
  const allList = Array.isArray(recipes) ? recipes : [];
  const customList = allList.filter(r => !r.builtin);

  const [editId, setEditId] = useState("");
  const [name, setName] = useState("");
  const [badge, setBadge] = useState("自定义");
  const [description, setDescription] = useState("");
  const [targetAspect, setTargetAspect] = useState("9:16");
  const [fitMode, setFitMode] = useState("blur_bg_card");
  const [headerEnabled, setHeaderEnabled] = useState(true);
  const [headerTheme, setHeaderTheme] = useState("clean_editorial");
  const [footerEnabled, setFooterEnabled] = useState(false);
  const [subtitlePreset, setSubtitlePreset] = useState("douyin_bold_yellow");
  const [bilingualSubtitles, setBilingualSubtitles] = useState(false);
  const [eraseOriginalSubtitles, setEraseOriginalSubtitles] = useState("none");
  const [audioMode, setAudioMode] = useState("original_keep");
  const [editingStyle, setEditingStyle] = useState("full_polish");
  const [timingStrategy, setTimingStrategy] = useState("original_keep");
  const [targetLanguage, setTargetLanguage] = useState("zh");
  const [colorPreset, setColorPreset] = useState("none");
  const [directorPrompt, setDirectorPrompt] = useState("");
  const [saving, setSaving] = useState(false);

  const loadFromRecipeObj = rc => {
    if (!rc) return;
    setEditId(rc.builtin ? "" : (rc.id || ""));
    setName(rc.builtin ? `${rc.name}（自用版）` : (rc.name || ""));
    setBadge(rc.builtin ? "自定义" : (rc.badge || "自定义"));
    setDescription(rc.description || "");
    setTargetAspect(rc.target_aspect || "9:16");
    setFitMode(rc.fit_mode || "blur_bg_card");
    setHeaderEnabled(rc.header_enabled !== false);
    setHeaderTheme(rc.header_theme || "clean_editorial");
    setFooterEnabled(Boolean(rc.footer_enabled));
    setSubtitlePreset(rc.subtitle_preset || "douyin_bold_yellow");
    setBilingualSubtitles(Boolean(rc.bilingual_subtitles));
    setEraseOriginalSubtitles(rc.erase_original_subtitles || "none");
    setAudioMode(rc.audio_mode || "original_keep");
    setEditingStyle(rc.editing_style || "full_polish");
    setTimingStrategy(rc.timing_strategy || "original_keep");
    setTargetLanguage(rc.target_language || "zh");
    setColorPreset(rc.color_preset || "none");
    setDirectorPrompt(rc.director_prompt || "");
  };

  const resetBlankOrSeed = sp => {
    setEditId("");
    if (sp) {
      const firstSc = sp.scenes?.[0] || {};
      setName("");
      setBadge("自用配方");
      setDescription(`基于「${(sp.project_title || "当前工程").slice(0, 18)}」保存的专属版式与导演配方`);
      setTargetAspect(sp.canvas?.aspect || "9:16");
      setFitMode(sp.canvas?.fit_mode || "blur_bg_card");
      setHeaderEnabled(Boolean(sp.header_bar?.enabled));
      setHeaderTheme(sp.header_bar?.theme || "clean_editorial");
      setFooterEnabled(Boolean(sp.footer_bar?.enabled));
      setSubtitlePreset(sp.subtitles?.style_preset || "douyin_bold_yellow");
      setBilingualSubtitles(Boolean(sp.subtitles?.bilingual));
      setEraseOriginalSubtitles(sp.subtitles?.erase_original || "none");
      setAudioMode(firstSc.audio_mode || "original_keep");
      setEditingStyle(sp.editing_style || "highlight_cut");
      setTimingStrategy(sp.timing_strategy || "original_keep");
      setTargetLanguage(firstSc.narration?.language || "zh");
      setColorPreset(firstSc.visual?.color_preset || "none");
      setDirectorPrompt("");
    } else {
      setName("");
      setBadge("自定义");
      setDescription("");
      setTargetAspect("9:16");
      setFitMode("blur_bg_card");
      setHeaderEnabled(true);
      setHeaderTheme("clean_editorial");
      setFooterEnabled(false);
      setSubtitlePreset("douyin_bold_yellow");
      setBilingualSubtitles(false);
      setEraseOriginalSubtitles("none");
      setAudioMode("original_keep");
      setEditingStyle("highlight_cut");
      setTimingStrategy("original_keep");
      setTargetLanguage("zh");
      setColorPreset("none");
      setDirectorPrompt("");
    }
  };

  useEffect(() => {
    if (!open) return;
    if (initialEditRecipe) {
      loadFromRecipeObj(initialEditRecipe);
    } else {
      resetBlankOrSeed(seedSpec);
    }
  }, [open, initialEditRecipe, seedSpec]);

  useEffect(() => {
    if (!open) return undefined;
    const onKey = e => {
      if (e.key === "Escape" && !saving) {
        e.preventDefault();
        onClose?.();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, saving, onClose]);

  if (!open) return null;

  const handleSaveRecipe = async e => {
    e?.preventDefault?.();
    if (!name.trim()) {
      matrixToast("请填写场景配方名称（如：科技双语核验风 / 种草口播模板）", "info");
      return;
    }
    const recipeObj = {
      id: editId || `rc_${Date.now().toString(36)}`,
      name: name.trim().slice(0, 60),
      badge: (badge || "自定义").trim().slice(0, 24),
      description: (description.trim() || `${targetAspect} 画幅 · ${bilingualSubtitles ? "双语字幕" : "动态字幕"}自定义场景配方`).slice(0, 240),
      requires_ai: Boolean(directorPrompt.trim()),
      requires_tts: audioMode === "tts_replace",
      target_aspect: targetAspect,
      fit_mode: fitMode,
      timing_strategy: timingStrategy,
      editing_style: editingStyle,
      audio_mode: audioMode,
      header_enabled: headerEnabled,
      header_theme: headerTheme,
      footer_enabled: footerEnabled,
      subtitle_preset: subtitlePreset,
      bilingual_subtitles: bilingualSubtitles,
      erase_original_subtitles: eraseOriginalSubtitles,
      target_language: (targetLanguage || "zh").trim().slice(0, 24),
      color_preset: colorPreset,
      director_prompt: directorPrompt.trim().slice(0, 2000),
      builtin: false,
    };

    const nextCustoms = editId
      ? customList.map(x => (x.id === editId ? recipeObj : x))
      : [...customList, recipeObj];

    setSaving(true);
    try {
      const res = await matrixApi("/api/remix/recipes", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ items: nextCustoms }),
      });
      await onSavedRecipes?.(res.items || []);
      onSelectRecipe?.(recipeObj);
      matrixToast(editId ? `已更新自定义配方「${recipeObj.name}」并同步套用` : `已新建自定义配方「${recipeObj.name}」并立即套用`, "ok");
      onClose?.();
    } catch (err) {
      matrixToast("保存自定义配方失败：" + err.message, "err");
    } finally {
      setSaving(false);
    }
  };

  const handleDeleteRecipe = async id => {
    setSaving(true);
    try {
      const res = await matrixApi(`/api/remix/recipes/${encodeURIComponent(id)}`, { method: "DELETE" });
      await onSavedRecipes?.(res.items || []);
      if (editId === id) resetBlankOrSeed(null);
      matrixToast("已删除该自定义配方", "ok");
    } catch (err) {
      matrixToast("删除失败：" + err.message, "err");
    } finally {
      setSaving(false);
    }
  };

  const handleImportJson = async file => {
    if (!file) return;
    setSaving(true);
    try {
      const txt = await file.text();
      const obj = JSON.parse(txt);
      const res = await matrixApi("/api/remix/recipes/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(obj),
      });
      await onSavedRecipes?.(res.items || []);
      if (res.recipe) loadFromRecipeObj(res.recipe);
      matrixToast(`已成功导入配方「${res.recipe?.name || ""}」`, "ok");
    } catch (err) {
      matrixToast("导入配方 JSON 失败：" + err.message, "err");
    } finally {
      setSaving(false);
    }
  };

  return createPortal(
    <div className="mx-modal-backdrop" role="dialog" aria-modal="true" aria-label="自定义场景配方编辑器" onClick={e => { if (e.target === e.currentTarget && !saving) onClose?.(); }}>
      <form className="mx-modal-card rx-recipe-modal" onSubmit={handleSaveRecipe}>
        <div className="mx-modal-head">
          <h3><Icon name="sparkles" /> {editId ? "编辑自定义场景配方" : "新建 / 管理自定义场景配方"}</h3>
          <button type="button" className="ghost sm" disabled={saving} onClick={onClose}><Icon name="x" /></button>
        </div>

        <div className="rx-recipe-modal-bar">
          <div style={{ flex: 1, minWidth: "200px" }}>
            <SelectBox
              full
              value=""
              placeholder="从现有内置/自定义配方一键克隆参数…"
              onChange={val => {
                const found = allList.find(r => r.id === val);
                if (found) {
                  loadFromRecipeObj(found);
                  matrixToast(`已载入「${found.name}」参数模板，修改后保存即可生成您的专属配方`, "info", 2400);
                }
              }}
              options={allList.map(r => ({
                value: r.id,
                label: `${r.builtin ? "[内置] " : "[自定义] "}${r.name}`,
              }))}
            />
          </div>
          {seedSpec && (
            <button type="button" className="ghost sm" onClick={() => resetBlankOrSeed(seedSpec)}>
              提取当前画布排版
            </button>
          )}
          <label className="rx-upload-inline-btn" style={{ padding: "6px 11px", fontSize: "12px" }}>
            <input
              type="file"
              accept=".json,application/json"
              disabled={saving}
              onChange={e => {
                const f = e.target.files?.[0];
                e.target.value = "";
                if (f) handleImportJson(f);
              }}
            />
            <Icon name="upload" />
            <span>导入 JSON</span>
          </label>
        </div>

        <div className="stack" style={{ gap: "10px", maxHeight: "66vh", overflowY: "auto", paddingRight: "4px" }}>
          <div className="form-grid">
            <div className="form-field" style={{ margin: 0 }}>
              <label>配方名称 *</label>
              <input
                value={name}
                onChange={e => setName(e.target.value)}
                placeholder="例如：硬核科技双语辟谣 / 美区 TikTok 种草"
                maxLength={60}
              />
            </div>
            <div className="form-field" style={{ margin: 0 }}>
              <label>卡片角标徽章（显示在右上角）</label>
              <input
                value={badge}
                onChange={e => setBadge(e.target.value)}
                placeholder="如：自用爆款 / TikTok专属"
                maxLength={20}
              />
            </div>
          </div>

          <div className="form-field" style={{ margin: 0 }}>
            <label>配方用途简介</label>
            <input
              value={description}
              onChange={e => setDescription(e.target.value)}
              placeholder="简短描述此配方的画幅、字幕与口播风格特点…"
              maxLength={200}
            />
          </div>

          <div className="form-grid">
            <div className="form-field" style={{ margin: 0 }}>
              <label>默认画幅比例</label>
              <SelectBox
                full
                value={targetAspect}
                onChange={setTargetAspect}
                options={[
                  { value: "9:16", label: "9:16 竖屏（抖音 / 视频号 / TikTok）" },
                  { value: "3:4", label: "3:4 竖版卡片（小红书 / Rednote）" },
                  { value: "4:5", label: "4:5 竖版（Instagram）" },
                  { value: "1:1", label: "1:1 方屏" },
                  { value: "16:9", label: "16:9 横屏（B站 / YouTube / X）" },
                ]}
              />
            </div>
            <div className="form-field" style={{ margin: 0 }}>
              <label>画面填充模式</label>
              <SelectBox
                full
                value={fitMode}
                onChange={setFitMode}
                options={[
                  { value: "blur_bg_card", label: "高斯模糊沉浸底 + 居中主画幅" },
                  { value: "center_crop", label: "智能居中裁切铺满全屏" },
                  { value: "contain_pad", label: "纯色背景完整留边" },
                ]}
              />
            </div>
            <div className="form-field" style={{ margin: 0 }}>
              <label>标题框主题皮肤</label>
              <SelectBox
                full
                value={headerTheme}
                onChange={setHeaderTheme}
                options={[
                  { value: "clean_editorial", label: "原片白金（极简电影）" },
                  { value: "gold_dark", label: "黑胶流金（商业财经）" },
                  { value: "crimson_pop", label: "朱砂燃点（观点爆款）" },
                  { value: "xhs_cream", label: "燕麦奶霜（杂志美学）" },
                  { value: "cyber_cyan", label: "雾蓝深空（科技资讯）" },
                  { value: "minimal_glass", label: "烟熏纯白（徕卡极简）" },
                ]}
              />
            </div>
            <div className="form-field" style={{ margin: 0 }}>
              <label>字幕视觉皮肤</label>
              <SelectBox
                full
                value={subtitlePreset}
                onChange={val => {
                  setSubtitlePreset(val);
                  if (val === "bilingual_cinema") setBilingualSubtitles(true);
                }}
                options={[
                  { value: "douyin_bold_yellow", label: "暖金高亮（香槟暖金重点词）" },
                  { value: "clean_white_outline", label: "极简柔影（象牙白柔和投影）" },
                  { value: "xhs_soft_box", label: "燕麦柔雾框（暖棕半透明底框）" },
                  { value: "bilingual_cinema", label: "出海双语电影感双行字幕" },
                  { value: "neon_cyan", label: "冰雾科技蓝（莫兰迪雾蓝高亮）" },
                ]}
              />
            </div>
            <div className="form-field" style={{ margin: 0 }}>
              <label>默认声音模式</label>
              <SelectBox
                full
                value={audioMode}
                onChange={val => {
                  setAudioMode(val);
                  if (val === "original_keep") setTimingStrategy("original_keep");
                }}
                options={[
                  { value: "original_keep", label: "保留原片人声（免 TTS 配置）" },
                  { value: "tts_replace", label: "AI 配音替换原声" },
                  { value: "mute", label: "静音画面（纯配乐图文）" },
                ]}
              />
            </div>
            <div className="form-field" style={{ margin: 0 }}>
              <label>AI 导演默认语种 & 调色滤镜</label>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "6px" }}>
                <SelectBox
                  full
                  value={targetLanguage}
                  onChange={setTargetLanguage}
                  options={[
                    { value: "zh", label: "中文改写" },
                    { value: "en", label: "English" },
                    { value: "ja", label: "日本語" },
                    { value: "es", label: "Español" },
                    { value: "ko", label: "한국어" },
                  ]}
                />
                <SelectBox
                  full
                  value={colorPreset}
                  onChange={setColorPreset}
                  options={[
                    { value: "none", label: "原片色彩" },
                    { value: "clean_vivid", label: "通透鲜亮" },
                    { value: "warm_film", label: "暖调胶片" },
                    { value: "cool_tech", label: "冷峻科技" },
                    { value: "high_contrast", label: "高反差锐利" },
                  ]}
                />
              </div>
            </div>
          </div>

          <div style={{ display: "flex", gap: "18px", flexWrap: "wrap", padding: "2px 0" }}>
            <label className="rx-inline-switch">
              <input type="checkbox" checked={headerEnabled} onChange={e => setHeaderEnabled(e.target.checked)} />
              <span>默认开启顶部标题框</span>
            </label>
            <label className="rx-inline-switch">
              <input type="checkbox" checked={footerEnabled} onChange={e => setFooterEnabled(e.target.checked)} />
              <span>默认开启底部互动引导</span>
            </label>
            <label className="rx-inline-switch">
              <input type="checkbox" checked={bilingualSubtitles} onChange={e => setBilingualSubtitles(e.target.checked)} />
              <span>默认开启双语对照副字幕</span>
            </label>
          </div>

          <div className="form-field" style={{ margin: 0 }}>
            <label>专属 AI 导演编排提示词（选填：点击「AI 导演一键编排」时自动注入您定制的口吻与剧本结构规则）</label>
            <textarea
              rows={3}
              value={directorPrompt}
              onChange={e => setDirectorPrompt(e.target.value)}
              placeholder="例如：开篇第 1 镜用犀利反问抛出真伪悬念，中间按『核查出处 → 比对时间线 → 拆解数据逻辑』三段推进，语气冷静克制、杜绝浮夸营销词…"
            />
          </div>

          {customList.length > 0 && (
            <div className="form-field" style={{ margin: 0 }}>
              <label>已创建的自定义配方（{customList.length} / 30）</label>
              <div className="rx-kit-list">
                {customList.map(rc => (
                  <div key={rc.id} className={`rx-kit-item ${editId === rc.id ? "is-editing" : ""}`}>
                    <div style={{ minWidth: 0 }}>
                      <b>{rc.name}</b>
                      <span className="mut"> · {rc.target_aspect} · {rc.bilingual_subtitles ? "双语" : "单语"}</span>
                    </div>
                    <div style={{ display: "flex", gap: "6px", flexShrink: 0 }}>
                      <button type="button" className="ghost sm rx-compact-btn" onClick={() => loadFromRecipeObj(rc)}>
                        <Icon name="edit" /><span>编辑</span>
                      </button>
                      <a
                        className="ghost sm rx-compact-btn rx-link-btn"
                        href={`/api/remix/recipes/${encodeURIComponent(rc.id)}/export`}
                        download
                        title="导出为 JSON 文件分享或备份"
                      >
                        <Icon name="download" /><span>导出</span>
                      </a>
                      <button type="button" className="ghost sm danger rx-compact-btn" onClick={() => handleDeleteRecipe(rc.id)}>
                        <Icon name="trash" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>

        <div className="mx-modal-foot">
          {editId && (
            <button type="button" className="ghost sm" onClick={() => resetBlankOrSeed(seedSpec)}>
              切换为新建配方
            </button>
          )}
          <div style={{ display: "flex", gap: "8px", marginLeft: "auto" }}>
            <button type="button" className="ghost" disabled={saving} onClick={onClose}>取消</button>
            <button type="submit" disabled={saving}>
              <Icon name="check" />
              <span>{saving ? "保存中…" : (editId ? "保存修改并套用" : "创建配方并套用")}</span>
            </button>
          </div>
        </div>
      </form>
    </div>,
    document.body
  );
}
