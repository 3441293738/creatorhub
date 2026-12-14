// 13b-transcripts.js — 全平台视频/图文内容文案提取极简配置向导与跨页面一键提取联动。
let TR_SETTINGS_STATE = null;
let TR_ALL_PRESETS = [];
let TR_CUSTOM_PRESETS = [];
let TR_CHANNELS_STATE = { active_channel_id: "default", channels: [] };
let TR_ACTIVE_SCENE = "no_asr"; // no_asr | siliconflow | local | custom_asr

const TR_ASR_QUICK_PRESETS = {
  siliconflow: {
    base_url: "https://api.siliconflow.cn/v1",
    model: "FunAudioLLM/SenseVoiceSmall",
    hint: "已选「硅基流动 SenseVoice」，粘贴硅基流动 API Key 保存即可",
  },
  groq: {
    base_url: "https://api.groq.com/openai/v1",
    model: "whisper-large-v3-turbo",
    hint: "已填入 Groq Whisper（如在国内网络环境，已在高级选项自动切为跟随系统代理）",
  },
  openai: {
    base_url: "https://api.openai.com/v1",
    model: "gpt-4o-mini-transcribe",
    hint: "已填入 OpenAI 官方语音转写接口，请填写 OpenAI API Key",
  },
  local: {
    base_url: "http://127.0.0.1:8000/v1",
    model: "Systran/faster-whisper-small",
    hint: "已切为本地离线服务模式（无需填写 API Key）",
  },
};

function openTranscriptSettingsSection() {
  if (typeof switchTab === "function") switchTab("settings", true);
  globalThis.CreatorHubWorkbench?.showSection?.("settings", "transcript");
}
window.openTranscriptSettingsSection = openTranscriptSettingsSection;

// Only record IDs cross the legacy UI boundary. The library resolves local files.
window.openMediaLibrary = (kind = "", id = null, parent = null) => {
  const platform = GLOBAL_MODE ? "" : PLATFORM;
  const ids = Array.isArray(id) ? [...new Set(id.map(Number).filter(i => Number.isSafeInteger(i) && i > 0))] : null;
  if (ids && (!ids.length || ids.length > 100)) return toast("每次请选择 1–100 条作品", "info");
  const detail = { kind, id: ids ? null : id, ids, parent, platform };
  window.dispatchEvent(new CustomEvent("creatorhub:media-library", { detail }));
};

function openMediaInHubForTranscript(sourceKind, sourceId, { autoExtract = true, presetId = "" } = {}) {
  const sid = Number(sourceId || 0);
  if (!sourceKind || !sid) return;
  const target = {
    uid: `${sourceKind}:${sid}`,
    source_kind: sourceKind,
    id: sid,
    autoExtract: Boolean(autoExtract),
    preset_id: presetId || "",
    keepSelection: true,
  };
  window.__chMediaPreset = target;
  if (typeof switchTab === "function") switchTab("media-hub", true);
  setTimeout(() => {
    window.dispatchEvent(new CustomEvent("creatorhub:media-select", { detail: target }));
  }, 60);
}
window.openMediaInHubForTranscript = openMediaInHubForTranscript;

async function batchExtractFromModule(sourceKind, idsIterable) {
  const ids = [...(idsIterable || [])].map(Number).filter(n => n > 0);
  if (!ids.length) {
    toast("请先勾选至少 1 条记录", "info");
    return;
  }
  if (!TR_ALL_PRESETS.length) {
    await loadTranscriptSettings().catch(() => {});
  }
  const presets = TR_ALL_PRESETS.length
    ? TR_ALL_PRESETS
    : [
        { id: "clean_copy", name: "口播精校纯文案" },
        { id: "viral_breakdown", name: "爆款结构拆解" },
        { id: "storyboard_script", name: "分镜逐字脚本表" },
        { id: "cross_platform_rewrite", name: "跨平台二创改写" },
      ];
  const chosenPreset = await uiSelect({
    title: `批量提取文案与 AI 拆解（共 ${ids.length} 条）`,
    hint: "系统优先直读原生字幕（0成本），相同视频自动复用缓存；提交后可在右上角「活动中心」查看实时进度。",
    value: TR_SETTINGS_STATE?.default_preset_id || "clean_copy",
    options: presets.map(p => ({ value: p.id, label: p.name })),
  });
  if (!chosenPreset) return;

  const btn = evtBtn();
  await withBusy(btn, "入队中", async () => {
    try {
      const res = await api("/api/transcripts/batch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          items: ids.map(id => ({ source_kind: sourceKind, source_id: id })),
          preset_id: chosenPreset,
        }),
      });
      toast(
        `已加入批量文案提取队列（共 ${res.batch?.total_count || ids.length} 条），可在顶栏「活动中心」查看进度或前往「汇总预览库」审阅`,
        "ok",
        5500
      );
    } catch (e) {
      toast("批量提取提交失败：" + e.message, "err", 6500);
    }
  });
}
window.batchExtractFromModule = batchExtractFromModule;

// ─────────────────── 场景卡片判定与极简联动 ───────────────────

function inferTrSceneFromSettings(s) {
  if (!s) return "no_asr";
  if (s.asr_mode === "subtitle_only") return "no_asr";
  if (s.asr_mode === "multimodal_audio") return "custom_asr";
  if (s.asr_source === "channel") return "custom_asr";
  const base = String(s.asr_base_url || "").trim().toLowerCase();
  if (!base) return "no_asr";
  if (base.includes("siliconflow.cn")) return "siliconflow";
  if (base.includes("127.0.0.1") || base.includes("localhost")) return "local";
  return "custom_asr";
}

function renderTrSceneCards() {
  document.querySelectorAll("[data-tr-scene]").forEach(btn => {
    const active = btn.dataset.trScene === TR_ACTIVE_SCENE;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-checked", active ? "true" : "false");
  });
  if ($("tr-scene-no-asr-note")) $("tr-scene-no-asr-note").hidden = TR_ACTIVE_SCENE !== "no_asr";
  if ($("tr-scene-sf-box")) $("tr-scene-sf-box").hidden = TR_ACTIVE_SCENE !== "siliconflow";
  if ($("tr-scene-local-box")) $("tr-scene-local-box").hidden = TR_ACTIVE_SCENE !== "local";
  if ($("tr-scene-custom-box")) $("tr-scene-custom-box").hidden = TR_ACTIVE_SCENE !== "custom_asr";
}

function maybePrepareAsrKeyChange(nextBaseUrl) {
  const savedBase = String(TR_SETTINGS_STATE?.asr_base_url || "").trim();
  if (TR_SETTINGS_STATE?.asr_api_key_set && savedBase && savedBase !== String(nextBaseUrl || "").trim()) {
    if ($("tr-clear-asr-key")) $("tr-clear-asr-key").checked = true;
  }
}

function selectTrQuickScene(scene) {
  TR_ACTIVE_SCENE = scene;
  if (scene === "no_asr") {
    if ($("tr-asr-mode")) $("tr-asr-mode").value = "subtitle_only";
    if ($("tr-asr-source")) $("tr-asr-source").value = "custom";
  } else if (scene === "siliconflow") {
    const sfBase = TR_ASR_QUICK_PRESETS.siliconflow.base_url;
    maybePrepareAsrKeyChange(sfBase);
    if ($("tr-asr-mode")) $("tr-asr-mode").value = "openai_whisper";
    if ($("tr-asr-source")) $("tr-asr-source").value = "custom";
    if ($("tr-asr-base")) $("tr-asr-base").value = sfBase;
    if ($("tr-asr-model")) $("tr-asr-model").value = TR_ASR_QUICK_PRESETS.siliconflow.model;
    if ($("tr-sf-key") && $("tr-asr-key")) $("tr-sf-key").value = $("tr-asr-key").value;
    if (TR_SETTINGS_STATE?.system_proxy_detected && $("tr-proxy-mode") && $("tr-proxy-mode").value === "direct") {
      $("tr-proxy-mode").value = "system";
      onTrProxyModeChange();
    }
  } else if (scene === "local") {
    const locBase = ($("tr-local-base")?.value || "").trim() || TR_ASR_QUICK_PRESETS.local.base_url;
    const locModel = ($("tr-local-model")?.value || "").trim() || TR_ASR_QUICK_PRESETS.local.model;
    maybePrepareAsrKeyChange(locBase);
    if ($("tr-asr-mode")) $("tr-asr-mode").value = "openai_whisper";
    if ($("tr-asr-source")) $("tr-asr-source").value = "custom";
    if ($("tr-local-base")) $("tr-local-base").value = locBase;
    if ($("tr-local-model")) $("tr-local-model").value = locModel;
    if ($("tr-asr-base")) $("tr-asr-base").value = locBase;
    if ($("tr-asr-model")) $("tr-asr-model").value = locModel;
    if (TR_SETTINGS_STATE?.asr_api_key_set && $("tr-clear-asr-key")) {
      $("tr-clear-asr-key").checked = true;
    }
  } else if (scene === "custom_asr") {
    if ($("tr-asr-mode") && $("tr-asr-mode").value === "subtitle_only") {
      $("tr-asr-mode").value = "openai_whisper";
    }
  }
  renderTrSceneCards();
  onTrAsrModeChange();
  csSyncAll();
}
window.selectTrQuickScene = selectTrQuickScene;

function syncTrInlineKeyToMain(val) {
  if ($("tr-asr-key")) {
    $("tr-asr-key").disabled = false;
    $("tr-asr-key").value = val;
  }
  if (val && $("tr-clear-asr-key")) $("tr-clear-asr-key").checked = false;
  syncTrStatusBanner();
}
window.syncTrInlineKeyToMain = syncTrInlineKeyToMain;

function syncTrLocalFields() {
  const b = ($("tr-local-base")?.value || "").trim();
  const m = ($("tr-local-model")?.value || "").trim();
  maybePrepareAsrKeyChange(b);
  if ($("tr-asr-base")) $("tr-asr-base").value = b;
  if ($("tr-asr-model")) $("tr-asr-model").value = m;
  syncTrStatusBanner();
}
window.syncTrLocalFields = syncTrLocalFields;

function syncTrMirrorModel(val) {
  if ($("tr-asr-model")) $("tr-asr-model").value = val;
  syncTrStatusBanner();
}

function applyTrAutoAsrChannel() {
  const cand = TR_SETTINGS_STATE?.auto_asr_candidate;
  if (!cand) return;
  TR_ACTIVE_SCENE = "custom_asr";
  if ($("tr-asr-mode")) $("tr-asr-mode").value = "openai_whisper";
  if ($("tr-asr-source")) $("tr-asr-source").value = "channel";
  if ($("tr-asr-channel-id")) $("tr-asr-channel-id").value = cand.channel_id;
  if ($("tr-asr-model-ch")) $("tr-asr-model-ch").value = cand.model;
  if ($("tr-asr-model")) $("tr-asr-model").value = cand.model;
  renderTrSceneCards();
  onTrAsrModeChange();
  csSyncAll();
  toast(`已复用共享渠道「${cand.channel_name}」的语音模型 ${cand.model}，点底部「保存设置」即可`, "ok", 4500);
}
window.applyTrAutoAsrChannel = applyTrAutoAsrChannel;

function applyTrAsrQuickPreset(key) {
  TR_ACTIVE_SCENE = "custom_asr";
  if (key === "reuse_channel") {
    if ($("tr-asr-mode")) $("tr-asr-mode").value = "openai_whisper";
    if ($("tr-asr-source")) $("tr-asr-source").value = "channel";
    onTrAsrChannelChange();
    renderTrSceneCards();
    onTrAsrModeChange();
    csSyncAll();
    toast("已切为复用共享模型渠道，请确认该渠道服务商支持 /audio/transcriptions", "info", 4200);
    return;
  }
  const spec = TR_ASR_QUICK_PRESETS[key];
  if (!spec) return;
  maybePrepareAsrKeyChange(spec.base_url);
  if ($("tr-asr-mode")) $("tr-asr-mode").value = "openai_whisper";
  if ($("tr-asr-source")) $("tr-asr-source").value = "custom";
  if ($("tr-asr-base")) $("tr-asr-base").value = spec.base_url;
  if ($("tr-asr-model")) $("tr-asr-model").value = spec.model;
  if ($("tr-asr-model-ch")) $("tr-asr-model-ch").value = spec.model;
  if (key === "groq" && $("tr-proxy-mode") && $("tr-proxy-mode").value === "direct") {
    $("tr-proxy-mode").value = "system";
    onTrProxyModeChange();
  }
  renderTrSceneCards();
  onTrAsrModeChange();
  csSyncAll();
  toast(spec.hint, "info", 4500);
}

// ─────────────────── 共享渠道与智能过滤模型选择器 ───────────────────

function getSelectedTrLlmChannel() {
  const channels = TR_CHANNELS_STATE.channels || [];
  const chosenId = $("tr-llm-channel-id")?.value || TR_CHANNELS_STATE.active_channel_id || "default";
  return channels.find(c => c.id === chosenId) || channels[0] || null;
}

function populateTrChannelSelectors(asrChId = "", llmChId = "") {
  const channels = TR_CHANNELS_STATE.channels || [];
  const active = channels.find(c => c.id === TR_CHANNELS_STATE.active_channel_id) || channels[0];
  const activeRecModel = active?.recommended_llm_model || active?.model || "";
  const activeHint = active
    ? `${active.display_name}${activeRecModel ? `（${activeRecModel}）` : ""}`
    : "默认渠道";

  const llmOptsHtml =
    `<option value="">跟随当前激活渠道 · ${esc(activeHint)}</option>` +
    channels
      .map(c => {
        const mLabel = c.recommended_llm_model || c.model || "未选模型";
        return `<option value="${esc(c.id)}">${esc(c.display_name)} · ${esc(mLabel)}</option>`;
      })
      .join("");

  const asrOptsHtml =
    `<option value="">跟随当前激活渠道 · ${esc(active?.display_name || "默认渠道")}</option>` +
    channels
      .map(c => {
        const asrTag = c.asr_models?.length ? `（含语音模型 ${c.asr_models[0].id}）` : "";
        return `<option value="${esc(c.id)}">${esc(c.display_name)}${esc(asrTag)}</option>`;
      })
      .join("");

  const asrSel = $("tr-asr-channel-id");
  if (asrSel) {
    asrSel.innerHTML = asrOptsHtml;
    asrSel.value = asrChId && [...asrSel.options].some(o => o.value === asrChId) ? asrChId : "";
  }
  const llmSel = $("tr-llm-channel-id");
  if (llmSel) {
    llmSel.innerHTML = llmOptsHtml;
    llmSel.value = llmChId && [...llmSel.options].some(o => o.value === llmChId) ? llmChId : "";
  }
}

function populateTrLlmModelPicker(preferredModelOverride = "") {
  const picker = $("tr-llm-model-select");
  const manualWrap = $("tr-llm-override-wrap");
  const manualInput = $("tr-llm-model-override");
  const hintEl = $("tr-model-filter-hint");
  if (!picker) return;

  const ch = getSelectedTrLlmChannel();
  const llmModels = Array.isArray(ch?.llm_models) ? ch.llm_models : [];
  const excludedModels = Array.isArray(ch?.excluded_models) ? ch.excluded_models : [];
  const recModel = ch?.recommended_llm_model || ch?.model || "";

  let html = `<option value="">自动使用渠道推荐模型${recModel ? `（${esc(recModel)}）` : ""}</option>`;
  for (const m of llmModels) {
    const vBadge = m.vision_likely ? " · 支持图文/画面字幕识别" : "";
    html += `<option value="${esc(m.id)}">${esc(m.id)}${esc(vBadge)}</option>`;
  }
  html += `<option value="__custom__">手动输入其他模型 ID…</option>`;
  picker.innerHTML = html;

  const overrideVal = String(preferredModelOverride || "").trim();
  if (!overrideVal) {
    picker.value = "";
    if (manualWrap) manualWrap.hidden = true;
    if (manualInput) manualInput.value = "";
  } else if (llmModels.some(m => m.id === overrideVal)) {
    picker.value = overrideVal;
    if (manualWrap) manualWrap.hidden = true;
    if (manualInput) manualInput.value = overrideVal;
  } else {
    picker.value = "__custom__";
    if (manualWrap) manualWrap.hidden = false;
    if (manualInput) manualInput.value = overrideVal;
  }

  if (hintEl) {
    if (!ch || !ch.base_url) {
      hintEl.textContent = "提示：所选共享渠道尚未配置接口地址，可点击右上角「管理共享模型渠道」添加。";
    } else if (llmModels.length > 0) {
      const exNames = excludedModels.slice(0, 3).map(x => x.id).join("、");
      const exNote = excludedModels.length > 0
        ? `（已自动隐藏 ${excludedModels.length} 个画图/专用模型：${exNames}${excludedModels.length > 3 ? " 等" : ""}）`
        : "";
      hintEl.textContent = `✓ 已从「${ch.display_name}」识别出 ${llmModels.length} 个可用拆解模型${exNote}，点选即可使用。`;
    } else if (recModel) {
      hintEl.textContent = `当前将使用渠道模型「${recModel}」；如需从列表点选，可在「管理共享模型渠道」中拉取模型目录。`;
    } else {
      hintEl.textContent = "该渠道暂未拉取模型列表，可选择「手动输入其他模型 ID」填写模型名称。";
    }
  }
  csSyncAll();
}

function onTrLlmChannelSelectChange() {
  populateTrLlmModelPicker("");
  syncTrStatusBanner();
}
window.onTrLlmChannelSelectChange = onTrLlmChannelSelectChange;

function onTrLlmModelPickerChange() {
  const picker = $("tr-llm-model-select");
  const manualWrap = $("tr-llm-override-wrap");
  const manualInput = $("tr-llm-model-override");
  if (!picker) return;
  if (picker.value === "__custom__") {
    if (manualWrap) manualWrap.hidden = false;
    if (manualInput) manualInput.focus();
  } else {
    if (manualWrap) manualWrap.hidden = true;
    if (manualInput) manualInput.value = picker.value || "";
  }
  syncTrStatusBanner();
}
window.onTrLlmModelPickerChange = onTrLlmModelPickerChange;

function onTrAsrChannelChange() {
  const cid = $("tr-asr-channel-id")?.value || TR_CHANNELS_STATE.active_channel_id || "default";
  const ch = (TR_CHANNELS_STATE.channels || []).find(c => c.id === cid);
  if (ch?.asr_models?.length && $("tr-asr-model-ch")) {
    $("tr-asr-model-ch").value = ch.asr_models[0].id;
    syncTrMirrorModel(ch.asr_models[0].id);
  }
  syncTrStatusBanner();
}
window.onTrAsrChannelChange = onTrAsrChannelChange;

async function refreshTrSharedChannels() {
  await loadTranscriptSettings();
  toast("已刷新共享渠道与可用模型列表", "ok", 2200);
}
window.refreshTrSharedChannels = refreshTrSharedChannels;

function populateTrPresetSelector(selectedId = "") {
  const sel = $("tr-default-preset");
  if (!sel) return;
  sel.innerHTML = (TR_ALL_PRESETS || [])
    .map(p => `<option value="${esc(p.id)}">${esc(p.name)}${p.builtin ? "" : "（自定义）"}</option>`)
    .join("");
  if (selectedId && [...sel.options].some(o => o.value === selectedId)) sel.value = selectedId;
  onTrPresetSelectChange();
}

function onTrPresetSelectChange() {
  const pid = $("tr-default-preset")?.value || "clean_copy";
  const found = (TR_ALL_PRESETS || []).find(p => p.id === pid);
  if ($("tr-preset-desc") && found) {
    $("tr-preset-desc").textContent = found.description || found.system_prompt?.slice(0, 90) || "";
  }
}

function onTrAsrModeChange() {
  const mode = $("tr-asr-mode")?.value || "openai_whisper";
  const src = $("tr-asr-source")?.value || "custom";
  const isWhisper = mode === "openai_whisper";
  if ($("tr-asr-source-wrap")) $("tr-asr-source-wrap").hidden = !isWhisper;
  if ($("tr-asr-channel-box")) $("tr-asr-channel-box").hidden = !(isWhisper && src === "channel");
  if ($("tr-asr-custom-box")) $("tr-asr-custom-box").hidden = !(isWhisper && src === "custom");
  syncTrStatusBanner();
  csSyncAll();
}

function onTrLlmSourceChange() {
  const isCustom = ($("tr-llm-source")?.value || "channel") === "custom";
  if ($("tr-llm-channel-wrap")) $("tr-llm-channel-wrap").hidden = isCustom;
  if ($("tr-llm-picker-wrap")) $("tr-llm-picker-wrap").hidden = isCustom;
  if ($("tr-llm-custom-box")) $("tr-llm-custom-box").hidden = !isCustom;
  syncTrStatusBanner();
  csSyncAll();
}

function onTrProxyModeChange() {
  const mode = $("tr-proxy-mode")?.value || "direct";
  if ($("tr-proxy-url-wrap")) $("tr-proxy-url-wrap").hidden = mode !== "custom";
}

function onTrClearKeyToggle(kind) {
  if (kind === "asr") {
    const clr = Boolean($("tr-clear-asr-key")?.checked);
    const inp = $("tr-asr-key");
    if (inp) { inp.disabled = clr; if (clr) inp.value = ""; }
    if (clr && $("tr-sf-key")) $("tr-sf-key").value = "";
  } else {
    const clr = Boolean($("tr-clear-llm-key")?.checked);
    const inp = $("tr-llm-key");
    if (inp) { inp.disabled = clr; if (clr) inp.value = ""; }
  }
}

const TR_VISION_LIKELY_RE = /(?:gpt-4o|gpt-4\.1|gpt-5|gpt-6|claude-3|claude-(?:sonnet|opus|haiku)-4|gemini|qwen.*vl|qvq|omni|vl\b|vision|pixtral|glm-4v|kimi|doubao.*(?:vision|pro|1\.5))/i;

function isTrVisionModelLikely(modelId, ch = null) {
  const mid = String(modelId || "").trim();
  if (!mid) return false;
  const hit = Array.isArray(ch?.llm_models) ? ch.llm_models.find(m => m.id === mid) : null;
  if (hit && typeof hit.vision_likely === "boolean") return hit.vision_likely;
  return TR_VISION_LIKELY_RE.test(mid);
}

function syncTrStatusBanner() {
  const strip = $("tr-status-strip");
  const title = $("tr-status-title");
  const desc = $("tr-status-desc");
  const reuseBtn = $("tr-auto-reuse-btn");
  const reuseLbl = $("tr-auto-reuse-label");
  if (!strip || !title || !desc) return;

  const autoCand = TR_SETTINGS_STATE?.auto_asr_candidate;
  if (reuseBtn && reuseLbl) {
    if (autoCand && TR_ACTIVE_SCENE === "no_asr") {
      reuseBtn.hidden = false;
      reuseLbl.textContent = `一键复用「${autoCand.channel_name}」语音能力`;
    } else {
      reuseBtn.hidden = true;
    }
  }

  const channels = TR_CHANNELS_STATE.channels || [];
  let asrReady = false;
  let asrLabel = "";

  if (TR_ACTIVE_SCENE === "no_asr" || $("tr-asr-mode")?.value === "subtitle_only") {
    asrReady = true;
    asrLabel = autoCand ? `自动复用 ${autoCand.channel_name}` : "仅软字幕/抽帧画面文字（口播原稿请配语音转写）";
  } else if (TR_ACTIVE_SCENE === "siliconflow") {
    const hasKey = Boolean(($("tr-sf-key")?.value || $("tr-asr-key")?.value || "").trim()) ||
      (TR_SETTINGS_STATE?.asr_api_key_set && String(TR_SETTINGS_STATE?.asr_base_url || "").includes("siliconflow.cn"));
    asrReady = hasKey;
    asrLabel = hasKey ? "硅基流动 SenseVoice" : "请粘贴硅基流动 API Key";
  } else if (TR_ACTIVE_SCENE === "local") {
    const lb = ($("tr-local-base")?.value || $("tr-asr-base")?.value || "").trim();
    asrReady = Boolean(lb);
    asrLabel = asrReady ? "本机离线语音服务" : "请填写本机服务地址";
  } else {
    const asrMode = $("tr-asr-mode")?.value || "openai_whisper";
    const asrSrc = $("tr-asr-source")?.value || "custom";
    if (asrMode === "multimodal_audio") {
      asrReady = true;
      asrLabel = "多模态原生音频直出";
    } else if (asrSrc === "channel") {
      const cid = $("tr-asr-channel-id")?.value || TR_CHANNELS_STATE.active_channel_id || "default";
      const ch = channels.find(c => c.id === cid);
      const m = ($("tr-asr-model-ch")?.value || $("tr-asr-model")?.value || "").trim();
      asrReady = Boolean(ch?.base_url && m);
      asrLabel = asrReady ? `${ch.display_name} · ${m}` : "请选择渠道并填写语音模型";
    } else {
      const b = ($("tr-asr-base")?.value || "").trim();
      const m = ($("tr-asr-model")?.value || "").trim();
      asrReady = Boolean(b && m);
      asrLabel = asrReady ? `ASR · ${m}` : "请补全语音接口地址与模型";
    }
  }

  const llmOn = $("tr-llm-enabled") ? Boolean($("tr-llm-enabled").checked) : true;
  let llmReady = !llmOn;
  let llmLabel = "AI 拆解已关闭";
  let effectiveLlmModel = "";
  let effectiveLlmCh = null;
  if (llmOn) {
    if (($("tr-llm-source")?.value || "channel") === "custom") {
      const lb = ($("tr-llm-base")?.value || "").trim();
      const lm = ($("tr-llm-model")?.value || "").trim();
      effectiveLlmModel = lm;
      llmReady = Boolean(lb && lm);
      llmLabel = llmReady ? `独立解析 · ${lm}` : "独立解析接口未填完";
    } else {
      const lch = getSelectedTrLlmChannel();
      effectiveLlmCh = lch;
      const pickerVal = $("tr-llm-model-select")?.value || "";
      const chosenModel = pickerVal === "__custom__"
        ? ($("tr-llm-model-override")?.value || "").trim()
        : (pickerVal || lch?.recommended_llm_model || lch?.model || "").trim();
      effectiveLlmModel = chosenModel;
      llmReady = Boolean(lch?.base_url && chosenModel);
      llmLabel = llmReady ? `AI 拆解 · ${lch.display_name} (${chosenModel})` : "请先在共享渠道配好对话模型";
    }
  }

  const isNoAsrMode = (TR_ACTIVE_SCENE === "no_asr" || $("tr-asr-mode")?.value === "subtitle_only") && !autoCand;
  const visionOverride = ($("tr-vision-model")?.value || "").trim();
  const effectiveVisionModel = visionOverride || effectiveLlmModel;
  const visionLikely = effectiveVisionModel
    ? isTrVisionModelLikely(effectiveVisionModel, visionOverride ? null : effectiveLlmCh)
    : false;

  if (asrReady && llmReady && isNoAsrMode && (!llmOn || (effectiveVisionModel && !visionLikely))) {
    strip.dataset.state = "warn";
    title.textContent = !llmOn
      ? "未配语音转写且已关闭 AI 拆解 · 仅支持自带软字幕视频"
      : `未配语音转写 · 当前模型（${effectiveVisionModel}）不支持画面识图，无字幕视频将提取失败`;
    desc.textContent = "如需提取抖音/快手口播完整文案，请在第一步点选「硅基流动 SenseVoice / 本地离线 / Groq」填写语音 API；或更换支持视觉识图的多模态模型。";
  } else if (asrReady && llmReady) {
    strip.dataset.state = "ready";
    title.textContent = `已就绪 · ${asrLabel} ＋ ${llmLabel}`;
    desc.textContent = "保存设置后，即可在「汇总预览库 / 链接下载 / 作品监控 / 关键词采集」中一键提文案与爆款拆解。";
  } else {
    strip.dataset.state = "warn";
    title.textContent = `待完成最后一步 · ${asrLabel} / ${llmLabel}`;
    desc.textContent = !llmReady
      ? "请先点击右上角「管理共享模型渠道」配置一个对话大模型，或在第二步点选可用模型。"
      : "请补全上方提示的语音 API 密钥或接口地址，再点击底部「一键检测当前配置」与「保存设置」。";
  }
}

function buildTranscriptSettingsDraft() {
  let asrMode = $("tr-asr-mode")?.value || "openai_whisper";
  let asrSrc = $("tr-asr-source")?.value || "custom";
  let asrBase = ($("tr-asr-base")?.value || "").trim();
  let asrModel = ($("tr-asr-model")?.value || "").trim();
  let asrKey = ($("tr-asr-key")?.value || "").trim();

  if (TR_ACTIVE_SCENE === "no_asr") {
    asrMode = "subtitle_only";
    asrSrc = "custom";
  } else if (TR_ACTIVE_SCENE === "siliconflow") {
    asrMode = "openai_whisper";
    asrSrc = "custom";
    asrBase = TR_ASR_QUICK_PRESETS.siliconflow.base_url;
    asrModel = TR_ASR_QUICK_PRESETS.siliconflow.model;
    asrKey = ($("tr-sf-key")?.value || asrKey).trim();
  } else if (TR_ACTIVE_SCENE === "local") {
    asrMode = "openai_whisper";
    asrSrc = "custom";
    asrBase = ($("tr-local-base")?.value || TR_ASR_QUICK_PRESETS.local.base_url).trim();
    asrModel = ($("tr-local-model")?.value || TR_ASR_QUICK_PRESETS.local.model).trim();
    asrKey = "";
  } else if (asrSrc === "channel") {
    asrModel = ($("tr-asr-model-ch")?.value || asrModel).trim();
  }

  const pickerVal = $("tr-llm-model-select")?.value || "";
  const llmOverride = pickerVal === "__custom__"
    ? ($("tr-llm-model-override")?.value || "").trim()
    : pickerVal.trim();

  let clearAsr = Boolean($("tr-clear-asr-key")?.checked);
  const oldBase = String(TR_SETTINGS_STATE?.asr_base_url || "").trim();
  if (asrSrc === "custom" && TR_SETTINGS_STATE?.asr_api_key_set && oldBase && oldBase !== asrBase && !asrKey) {
    clearAsr = true;
  }

  return {
    asr_mode: asrMode,
    asr_source: asrSrc,
    asr_channel_id: $("tr-asr-channel-id")?.value || "",
    asr_base_url: asrBase,
    asr_api_key: asrKey,
    clear_asr_api_key: clearAsr,
    asr_api_path_mode: "auto",
    asr_model: asrModel || "FunAudioLLM/SenseVoiceSmall",
    asr_language: $("tr-asr-lang")?.value || "",
    asr_prompt: "",
    asr_timeout_seconds: 120,
    asr_concurrency: 2,
    llm_enabled: $("tr-llm-enabled") ? Boolean($("tr-llm-enabled").checked) : true,
    llm_source: $("tr-llm-source")?.value || "channel",
    llm_channel_id: $("tr-llm-channel-id")?.value || "",
    llm_model_override: llmOverride,
    llm_provider: $("tr-llm-provider")?.value || "openai_compatible",
    llm_base_url: ($("tr-llm-base")?.value || "").trim(),
    llm_api_key: ($("tr-llm-key")?.value || "").trim(),
    clear_llm_api_key: Boolean($("tr-clear-llm-key")?.checked),
    llm_api_path_mode: "auto",
    llm_model: ($("tr-llm-model")?.value || "").trim(),
    llm_output_token_parameter: "max_tokens",
    vision_enabled: true,
    vision_channel_id: "",
    vision_model: ($("tr-vision-model")?.value || "").trim(),
    temperature: 0.35,
    max_output_tokens: Math.max(256, Math.min(8192, Number($("tr-max-tokens")?.value) || 3072)),
    llm_timeout_seconds: 90,
    proxy_mode: $("tr-proxy-mode")?.value || "direct",
    proxy_url: ($("tr-proxy-url")?.value || "").trim(),
    default_preset_id: $("tr-default-preset")?.value || "clean_copy",
    custom_prompt: $("tr-custom-prompt")?.value || "",
    custom_presets: TR_CUSTOM_PRESETS || [],
    include_comments: Boolean($("tr-include-comments")?.checked),
    auto_sidecar_md: Boolean($("tr-sidecar-md")?.checked),
    auto_sidecar_srt: Boolean($("tr-sidecar-srt")?.checked),
    sidecar_dir: ($("tr-sidecar-dir")?.value || "").trim(),
    max_concurrent_jobs: Math.max(1, Math.min(4, Number($("tr-concurrency")?.value) || 2)),
  };
}

function applyTranscriptSettingsData(s, { force = false } = {}) {
  if (!s) return;
  TR_SETTINGS_STATE = s;
  TR_CHANNELS_STATE = s.ai_channels || TR_CHANNELS_STATE;
  TR_ALL_PRESETS = Array.isArray(s.presets) ? s.presets : [];
  TR_CUSTOM_PRESETS = Array.isArray(s.custom_presets) ? s.custom_presets : [];
  if (!$("tr-asr-mode")) return;

  const assign = (id, prop, val) => {
    const el = $(id);
    if (!el) return;
    if (force) {
      delete el.dataset.wbEdited;
      el[prop] = val;
    } else if (!globalThis.CreatorHubWorkbench?.isDirty?.(id)) {
      el[prop] = val;
    }
  };

  TR_ACTIVE_SCENE = inferTrSceneFromSettings(s);

  assign("tr-asr-mode", "value", s.asr_mode || "openai_whisper");
  assign("tr-asr-source", "value", s.asr_source || "custom");
  populateTrChannelSelectors(s.asr_channel_id || "", s.llm_channel_id || "");
  assign("tr-asr-base", "value", s.asr_base_url || "");
  assign("tr-asr-model", "value", s.asr_model || "FunAudioLLM/SenseVoiceSmall");
  assign("tr-asr-model-ch", "value", s.asr_model || "FunAudioLLM/SenseVoiceSmall");
  assign("tr-asr-lang", "value", s.asr_language || "");

  assign("tr-local-base", "value", TR_ACTIVE_SCENE === "local" ? (s.asr_base_url || TR_ASR_QUICK_PRESETS.local.base_url) : TR_ASR_QUICK_PRESETS.local.base_url);
  assign("tr-local-model", "value", TR_ACTIVE_SCENE === "local" ? (s.asr_model || TR_ASR_QUICK_PRESETS.local.model) : TR_ASR_QUICK_PRESETS.local.model);

  const sfSaved = s.asr_api_key_set && String(s.asr_base_url || "").includes("siliconflow.cn");
  if ($("tr-sf-key")) {
    $("tr-sf-key").value = "";
    $("tr-sf-key").placeholder = sfSaved
      ? "✓ 已保存硅基流动密钥（留空不修改，直接可用）"
      : "粘贴硅基流动 sk-... API Key";
  }

  if ($("tr-asr-key")) {
    $("tr-asr-key").value = "";
    $("tr-asr-key").disabled = false;
    $("tr-asr-key").placeholder = s.asr_api_key_set
      ? "已保存（留空保留原密钥）"
      : "输入 ASR API Key；本地离线服务可留空";
  }
  if ($("tr-clear-asr-key")) $("tr-clear-asr-key").checked = false;
  if ($("tr-clear-asr-key-wrap")) $("tr-clear-asr-key-wrap").style.display = s.asr_api_key_set ? "flex" : "none";

  assign("tr-llm-enabled", "checked", s.llm_enabled !== false);
  assign("tr-llm-source", "value", s.llm_source || "channel");
  populateTrLlmModelPicker(s.llm_model_override || "");
  assign("tr-vision-model", "value", s.vision_model || "");
  assign("tr-llm-provider", "value", s.llm_provider || "openai_compatible");
  assign("tr-llm-base", "value", s.llm_base_url || "");
  assign("tr-llm-model", "value", s.llm_model || "");

  if ($("tr-llm-key")) {
    $("tr-llm-key").value = "";
    $("tr-llm-key").disabled = false;
    $("tr-llm-key").placeholder = s.llm_api_key_set ? "已保存（留空保留原密钥）" : "输入解析接口 API Key";
  }
  if ($("tr-clear-llm-key")) $("tr-clear-llm-key").checked = false;
  if ($("tr-clear-llm-key-wrap")) $("tr-clear-llm-key-wrap").style.display = s.llm_api_key_set ? "flex" : "none";

  populateTrPresetSelector(s.default_preset_id || "clean_copy");
  assign("tr-sidecar-dir", "value", s.sidecar_dir || "");
  assign("tr-custom-prompt", "value", s.custom_prompt || "");
  assign("tr-include-comments", "checked", s.include_comments !== false);
  assign("tr-sidecar-md", "checked", s.auto_sidecar_md !== false);
  assign("tr-sidecar-srt", "checked", s.auto_sidecar_srt !== false);
  if ($("tr-proxy-sys-opt")) {
    $("tr-proxy-sys-opt").textContent = s.system_proxy_detected
      ? `跟随本机系统代理（已检测到 ${s.system_proxy_detected}，推荐）`
      : "跟随本机系统代理（开启代理软件时必选）";
  }
  assign("tr-proxy-mode", "value", s.proxy_mode || "direct");
  assign("tr-proxy-url", "value", s.proxy_url || "");
  assign("tr-concurrency", "value", String(s.max_concurrent_jobs || 2));
  assign("tr-max-tokens", "value", String(s.max_output_tokens || 3072));

  renderTrSceneCards();
  onTrProxyModeChange();
  onTrLlmSourceChange();
  onTrAsrModeChange();
  csSyncAll();
}

async function loadTranscriptSettings() {
  try {
    const s = await api("/api/transcripts/settings");
    applyTranscriptSettingsData(s);
    return s;
  } catch (_) {
    return null;
  }
}
window.loadTranscriptSettings = loadTranscriptSettings;

async function saveTranscriptSettings() {
  const draft = buildTranscriptSettingsDraft();
  if ($("tr-msg")) $("tr-msg").textContent = "保存中…";
  await withBusy(evtBtn(), "保存中", async () => {
    try {
      const saved = await api("/api/transcripts/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(draft),
      });
      applyTranscriptSettingsData(saved, { force: true });
      if ($("tr-msg")) $("tr-msg").textContent = "已保存 ✓ 新提取任务立即生效";
      toast("文案提取设置已保存 ✓", "ok");
      window.dispatchEvent(new Event("creatorhub:transcript-settings:updated"));
    } catch (e) {
      if ($("tr-msg")) $("tr-msg").textContent = "保存失败：" + e.message;
      toast("保存失败：" + e.message, "err", 6500);
    }
  });
}

async function testTranscriptSetup() {
  const btn = evtBtn();
  const out = $("tr-asr-test-out");
  if (out) {
    out.hidden = false;
    out.removeAttribute("data-tone");
    out.textContent = "正在同时检测语音提取模式与 AI 拆解模型连通性…";
  }
  await withBusy(btn, "检测中", async () => {
    const draft = buildTranscriptSettingsDraft();
    try {
      let res;
      let needBackendRestart = false;
      try {
        res = await api("/api/transcripts/test-setup", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ settings: draft }),
        });
      } catch (firstErr) {
        if (/Method Not Allowed|Not Found|404|405/i.test(String(firstErr?.message || ""))) {
          needBackendRestart = true;
          if (draft.asr_mode === "subtitle_only" || !draft.asr_base_url) {
            res = {
              ok: true,
              detail: "免语音接口模式无需测 ASR（提示：检测到 Python 后端尚未重启，请重启 CreatorHub 进程以加载最新双链路自检与长视频极速采样）",
            };
          } else {
            res = await api("/api/transcripts/test-asr", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ settings: draft }),
            });
          }
        } else {
          throw firstErr;
        }
      }
      const restartHint = needBackendRestart ? "（请顺便重启一次 CreatorHub 后端进程以加载最新长视频优化与模型列表）" : "";
      if (res.ok) {
        if (out) {
          out.dataset.tone = "ok";
          out.textContent = "✓ " + (res.detail || "配置检测通过") + restartHint;
        }
        toast("配置连通检测通过 ✓" + restartHint, "ok", 5500);
      } else {
        if (out) {
          out.dataset.tone = "err";
          out.textContent = "✗ " + (res.error || res.detail || "配置检测未通过") + restartHint;
        }
        toast("检测未通过：" + (res.error || ""), "err", 7000);
      }
    } catch (e) {
      if (out) {
        out.dataset.tone = "err";
        out.textContent = "✗ " + e.message;
      }
      toast("检测失败：" + e.message, "err", 7000);
    }
  });
}
window.testTranscriptSetup = testTranscriptSetup;
window.testTranscriptAsr = testTranscriptSetup;

async function manageTranscriptPresets() {
  let working = (TR_CUSTOM_PRESETS || []).map(x => ({ ...x }));
  const builtins = (TR_ALL_PRESETS || []).filter(p => p.builtin);
  let editingIndex = -1;

  const renderModalBody = () => {
    const body = $("ui-body");
    if (!body) return;
    body.innerHTML = `
      <div class="stack" style="gap:12px">
        <div class="ac-section-box">
          <div class="ac-section-title"><span>${editingIndex >= 0 ? "编辑自定义拆解预设" : "新建自定义拆解预设"}</span></div>
          <div class="form-grid">
            <div class="form-field"><label for="tp-name">预设名称</label><input id="tp-name" maxlength="60" placeholder="例如：知识口播思维导图 / 带货话术提炼"></div>
            <div class="form-field"><label for="tp-desc">简短说明</label><input id="tp-desc" maxlength="200" placeholder="说明该预设输出侧重点（可选）"></div>
          </div>
          <div class="form-field"><label for="tp-prompt">系统分析指令</label><textarea id="tp-prompt" rows="4" maxlength="3500" placeholder="详细描述需要大模型如何精校文案、拆解哪些维度或如何改写…"></textarea></div>
          <div style="display:flex;gap:8px;justify-content:flex-end">
            ${editingIndex >= 0 ? `<button type="button" class="ghost sm" id="tp-cancel">取消编辑</button>` : ""}
            <button type="button" class="sm" id="tp-add">${editingIndex >= 0 ? "更新此预设" : "添加到自定义预设"}</button>
          </div>
        </div>
        <div class="ac-section-box">
          <div class="ac-section-title"><span>已保存的自定义预设（${working.length} / 20）</span></div>
          ${working.length ? `<ul class="ai-preset-list">${working.map((p, idx) => `
            <li class="ai-preset-item">
              <div style="min-width:0;flex:1"><b>${esc(p.name)}</b><p>${esc(p.description || p.system_prompt || "")}</p></div>
              <div style="display:flex;gap:6px;flex:0 0 auto">
                <button type="button" class="ghost sm" data-tp-edit="${idx}">编辑</button>
                <button type="button" class="ghost sm danger" data-tp-del="${idx}">删除</button>
              </div>
            </li>`).join("")}</ul>` : `<div class="mut" style="font-size:12px">还没有自定义预设；内置的 ${builtins.length} 套预设（精校文案 / 爆款拆解 / 分镜脚本 / 二创改写）可直接选用。</div>`}
        </div>
      </div>`;
    if (editingIndex >= 0 && working[editingIndex]) {
      const cur = working[editingIndex];
      $("tp-name").value = cur.name || "";
      $("tp-desc").value = cur.description || "";
      $("tp-prompt").value = cur.system_prompt || "";
    }
    if ($("tp-cancel")) $("tp-cancel").onclick = () => { editingIndex = -1; renderModalBody(); };
    $("tp-add").onclick = () => {
      const name = ($("tp-name").value || "").trim();
      const prompt = ($("tp-prompt").value || "").trim();
      if (!name) { toast("请填写预设名称", "err"); $("tp-name").focus(); return; }
      if (!prompt) { toast("请填写系统分析指令", "err"); $("tp-prompt").focus(); return; }
      const item = {
        id: editingIndex >= 0 ? working[editingIndex].id : `tr_${Date.now().toString(36)}`,
        name: name.slice(0, 60),
        description: ($("tp-desc").value || "").trim().slice(0, 240),
        system_prompt: prompt.slice(0, 4000),
        output_kind: "custom",
        builtin: false,
      };
      if (editingIndex >= 0) { working[editingIndex] = item; editingIndex = -1; }
      else {
        if (working.length >= 20) { toast("最多创建 20 个自定义预设", "err"); return; }
        working.push(item);
      }
      renderModalBody();
    };
    body.querySelectorAll("[data-tp-edit]").forEach(b => {
      b.onclick = () => { editingIndex = Number(b.dataset.tpEdit); renderModalBody(); };
    });
    body.querySelectorAll("[data-tp-del]").forEach(b => {
      b.onclick = () => {
        const idx = Number(b.dataset.tpDel);
        working.splice(idx, 1);
        if (editingIndex === idx) editingIndex = -1;
        renderModalBody();
      };
    });
  };

  const saved = await new Promise(resolve => {
    _uiResolve = resolve; _uiCancelVal = null;
    _uiGetVal = () => working;
    renderModalBody();
    _uiOpen("管理自定义拆解预设", "保存后会立即同步到「设置 → 文案提取」与「汇总预览库」的模板选择器中。", {
      okText: "保存预设列表",
      wide: true,
      icon: "i-captions",
      submit: async list => {
        TR_CUSTOM_PRESETS = list;
        const draft = buildTranscriptSettingsDraft();
        draft.custom_presets = list;
        const res = await api("/api/transcripts/settings", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(draft),
        });
        applyTranscriptSettingsData(res, { force: true });
      },
    });
  });
  if (saved) {
    toast("自定义拆解预设已保存 ✓", "ok");
    window.dispatchEvent(new Event("creatorhub:transcript-settings:updated"));
  }
}

window.addEventListener("creatorhub:ai-channels:updated", () => {
  loadTranscriptSettings();
});
window.addEventListener("creatorhub:transcript-settings:updated", e => {
  if (e?.detail?.from === "quick") loadTranscriptSettings();
});
