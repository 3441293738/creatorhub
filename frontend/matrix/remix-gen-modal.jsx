import React, { useState, useEffect, useRef, useMemo, useCallback } from "react";
import { createPortal } from "react-dom";
import { Icon, SelectBox } from "../ui/primitives";
import { matrixApi, matrixToast } from "./constants";
import { RemixAssetVaultModal } from "./remix-asset-vault-modal";

const ACTIVE_GEN = new Set(["queued", "submitting", "running", "downloading"]);

const ROLE_LABELS = {
  first_frame: "首帧图",
  last_frame: "尾帧图",
  image_ref: "主体/风格参考图",
  video_ref: "参考视频(H3/即梦)",
  audio_ref: "参考音频(H3)",
};

const STYLE_CHIPS = [
  { label: "电影实拍质感", text: "真实电影感自然光影、浅景深、4K 实拍质感" },
  { label: "商业广告棚拍", text: "商业广告棚拍布光、产品微距特写、高级金属光泽" },
  { label: "奶油胶片生活感", text: "小红书日系奶油胶片氛围、柔和阳光、高级生活感" },
  { label: "国潮霓虹大片", text: "国潮赛博视觉、高反差霓虹光影、电影大片运镜" },
  { label: "精品动漫短剧", text: "二维精美动漫短剧画风、流畅动态、电影级分镜" },
];

function isRealVideoPath(p) {
  if (!p) return false;
  const s = String(p).replace(/\\/g, "/").toLowerCase();
  if (s.includes("replicated_seeds")) return false;
  return /\.(mp4|mov|mkv|webm|avi|m4v)$/.test(s);
}

/**
 * 单分镜 AI 生视频 / 生图抽卡弹窗（支持即梦 / 可灵 / MiniMax H3 / 聚合中转、首尾帧接力、多模态参考与多版抽卡对比）。
 */
export function RemixSceneGenModal({
  open,
  onClose,
  projectId,
  scene,
  prevScene = null,
  aspect = "9:16",
  settings = null,
  onOpenSettings,
  onProjectSynced,
}) {
  const channels = useMemo(
    () => (Array.isArray(settings?.mediagen_channels) ? settings.mediagen_channels : []),
    [settings?.mediagen_channels]
  );
  const readyChannels = useMemo(() => channels.filter(c => c.ready), [channels]);
  const presets = settings?.mediagen_presets || {};

  const [kind, setKind] = useState("video"); // video | image
  const [channelId, setChannelId] = useState("");
  const [model, setModel] = useState("");
  const [prompt, setPrompt] = useState("");
  const [negativePrompt, setNegativePrompt] = useState("");
  const [durationSec, setDurationSec] = useState("5");
  const [resolution, setResolution] = useState("");
  const [generateAudio, setGenerateAudio] = useState(false);
  const [autoApply, setAutoApply] = useState(true);
  const [refs, setRefs] = useState([]); // [{ role, path, name, preview_url }]

  const [optBusy, setOptBusy] = useState(false);
  const [uploadBusy, setUploadBusy] = useState(false);
  const [tailBusy, setTailBusy] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [tasks, setTasks] = useState([]);
  const [loadingTasks, setLoadingTasks] = useState(false);
  const [applyingId, setApplyingId] = useState(0);
  const [refreshingId, setRefreshingId] = useState(0);
  const [vaultOpen, setVaultOpen] = useState(false);
  const refInputRef = useRef(null);
  const uploadRoleRef = useRef("first_frame");

  const activeChannel = useMemo(
    () => channels.find(c => c.id === channelId) || readyChannels[0] || channels[0] || null,
    [channels, readyChannels, channelId]
  );
  const activePreset = presets[activeChannel?.provider_type] || {};

  const loadSceneTasks = useCallback(async () => {
    if (!projectId || !scene?.id) return;
    setLoadingTasks(true);
    try {
      const res = await matrixApi(
        `/api/remix/mediagen/tasks?project_id=${projectId}&scene_id=${encodeURIComponent(scene.id)}&limit=30`
      );
      setTasks(Array.isArray(res.items) ? res.items : []);
    } catch (_) {
    } finally {
      setLoadingTasks(false);
    }
  }, [projectId, scene?.id]);

  // 初始化打开弹窗状态
  useEffect(() => {
    if (!open || !scene) return;
    const defVidId = settings?.resolved?.mediagen?.default_video_channel_id || readyChannels[0]?.id || channels[0]?.id || "";
    const ch = channels.find(c => c.id === defVidId) || readyChannels[0] || channels[0] || null;
    setKind("video");
    setChannelId(ch?.id || "");
    setModel(ch?.default_video_model || "");
    setResolution(ch?.default_resolution || "");
    const span = Math.max(4, Math.min(15, Math.round((Number(scene.visual?.end_sec || 5) - Number(scene.visual?.start_sec || 0)) || 5)));
    setDurationSec(String(ch?.default_duration || span));
    setGenerateAudio(Boolean(ch?.default_generate_audio));
    const seedPrompt =
      scene.visual?.gen_meta?.prompt ||
      scene.visual?.shot_guide ||
      scene.narration?.text ||
      scene.label ||
      "";
    setPrompt(seedPrompt);
    setNegativePrompt("");
    setRefs([]);
    loadSceneTasks();
  }, [open, scene?.id]);

  // 用户在弹窗里点击「去配置」新增渠道后，自动把空渠道/空模型同步到新渠道的默认模型
  useEffect(() => {
    if (!open || !activeChannel) return;
    if (!channelId) setChannelId(activeChannel.id);
    const defM = kind === "image" ? (activeChannel.default_image_model || "") : (activeChannel.default_video_model || "");
    const listM = kind === "image" ? (activePreset.image_models || []) : (activePreset.video_models || []);
    const isOtherOfficial = activeChannel.provider_type !== "openai_compatible" && model && !listM.some(x => x.id === model) && Object.entries(presets || {}).some(
      ([pt, pi]) => pt !== activeChannel.provider_type && pt !== "openai_compatible" && [...(pi?.video_models || []), ...(pi?.image_models || [])].some(x => x.id === model)
    );
    if ((!model || isOtherOfficial) && defM) {
      setModel(defM);
      setResolution(activeChannel.default_resolution || "");
      setGenerateAudio(Boolean(activeChannel.default_generate_audio));
    }
  }, [open, activeChannel?.id, activeChannel?.default_video_model, activeChannel?.default_image_model, kind]);

  // 实时 SSE 更新任务进度
  useEffect(() => {
    if (!open || !projectId || !scene?.id) return undefined;
    const onGenEvt = e => {
      const t = e.detail;
      if (!t || Number(t.project_id) !== Number(projectId) || t.scene_id !== scene.id) return;
      setTasks(prev => {
        const exists = prev.some(x => x.id === t.id);
        return exists ? prev.map(x => (x.id === t.id ? t : x)) : [t, ...prev];
      });
      if (t.status === "completed") {
        matrixToast(`AI ${t.kind === "image" ? "生图" : "生视频"}完成（${t.model}）！`, "ok", 3000);
        if (autoApply) {
          matrixApi(`/api/remix/projects/${projectId}`).then(p => p?.spec && onProjectSynced?.(p)).catch(() => {});
        }
      } else if (t.status === "failed") {
        matrixToast("AI 生成未完成：" + (t.error || "请检查渠道设置"), "err", 5500);
      }
    };
    window.addEventListener("creatorhub:sse:remix_gen_updated", onGenEvt);
    return () => window.removeEventListener("creatorhub:sse:remix_gen_updated", onGenEvt);
  }, [open, projectId, scene?.id, autoApply, onProjectSynced]);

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

  if (!open || !scene) return null;

  const switchChannel = cid => {
    setChannelId(cid);
    const ch = channels.find(c => c.id === cid);
    if (ch) {
      setModel(kind === "image" ? (ch.default_image_model || "") : (ch.default_video_model || ""));
      setResolution(ch.default_resolution || "");
      setGenerateAudio(Boolean(ch.default_generate_audio));
    }
  };

  const switchKind = nextKind => {
    setKind(nextKind);
    if (activeChannel) {
      setModel(nextKind === "image" ? (activeChannel.default_image_model || "") : (activeChannel.default_video_model || ""));
    }
  };

  const handleOptimizePrompt = async () => {
    setOptBusy(true);
    try {
      const res = await matrixApi("/api/remix/mediagen/optimize-prompt", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          shot_guide: prompt.trim() || scene.visual?.shot_guide || "",
          narration_text: scene.narration?.text || "",
          role: scene.label || "",
          provider_type: activeChannel?.provider_type || "minimax_h3",
          kind,
          has_ref_image: refs.some(r => r.role === "first_frame" || r.role === "image_ref"),
          aspect_ratio: aspect,
          duration_sec: Number(durationSec || 5),
        }),
      });
      if (res.prompt) {
        setPrompt(res.prompt);
        matrixToast(
          res.mode === "llm" ? "已用 AI 导演润色为电影级画面提示词" : "已按镜头结构扩写画面提示词",
          "ok",
          2400
        );
      }
    } catch (e) {
      matrixToast("优化提示词失败：" + e.message, "err");
    } finally {
      setOptBusy(false);
    }
  };

  const triggerUploadRef = role => {
    uploadRoleRef.current = role;
    refInputRef.current?.click();
  };

  const handleRefFileSelected = async file => {
    if (!file) return;
    setUploadBusy(true);
    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("role", uploadRoleRef.current || "image_ref");
      const res = await matrixApi("/api/remix/mediagen/upload-ref", {
        method: "POST",
        body: fd,
      });
      if (res.path) {
        setRefs(prev => {
          const role = res.role || uploadRoleRef.current;
          const filtered = (role === "first_frame" || role === "last_frame")
            ? prev.filter(r => r.role !== role)
            : prev;
          return [...filtered, { role, path: res.path, name: res.name, preview_url: res.preview_url }].slice(0, 12);
        });
        matrixToast(`已添加${ROLE_LABELS[res.role] || "参考素材"}「${res.name}」`, "ok", 2200);
      }
    } catch (e) {
      matrixToast("上传参考素材失败：" + e.message, "err");
    } finally {
      setUploadBusy(false);
    }
  };

  const handleUsePrevTailFrame = async () => {
    if (!prevScene) return;
    const cachedTail = prevScene.visual?.gen_meta?.tail_frame_path;
    if (cachedTail) {
      const previewUrl = `/api/remix/mediagen/ref-media?path=${encodeURIComponent(cachedTail)}`;
      setRefs(prev => [
        { role: "first_frame", path: cachedTail, name: `${prevScene.label || "上一镜"}·尾帧`, preview_url: previewUrl },
        ...prev.filter(r => r.role !== "first_frame"),
      ]);
      matrixToast("已挂载上一镜尾帧作为本镜首帧，实现无缝衔接！", "ok", 2600);
      return;
    }
    const prevVid = prevScene.visual?.source_path;
    if (!isRealVideoPath(prevVid)) {
      matrixToast("上一镜还没有视频画面，请先为上一镜生成或上传视频", "info", 3200);
      return;
    }
    setTailBusy(true);
    try {
      const res = await matrixApi("/api/remix/mediagen/extract-tail", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ video_path: prevVid }),
      });
      if (res.path) {
        setRefs(prev => [
          { role: "first_frame", path: res.path, name: `${prevScene.label || "上一镜"}·尾帧`, preview_url: res.preview_url },
          ...prev.filter(r => r.role !== "first_frame"),
        ]);
        matrixToast("已提取上一镜尾帧作为本镜首帧！", "ok", 2600);
      }
    } catch (e) {
      matrixToast("提取上一镜尾帧失败：" + e.message, "err");
    } finally {
      setTailBusy(false);
    }
  };

  const handleSubmit = async ({ forceRegenerate = false } = {}) => {
    if (!readyChannels.length) {
      matrixToast("请先在引擎设置中配置至少一个 AI 生图/生视频渠道（即梦 / 可灵 / MiniMax H3 / 聚合中转）", "info", 4200);
      onOpenSettings?.();
      return;
    }
    if (!prompt.trim()) {
      matrixToast("请先填写画面生成提示词（或点右上角「AI 润色提示词」）", "info");
      return;
    }
    setSubmitting(true);
    try {
      const res = await matrixApi("/api/remix/mediagen/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          project_id: Number(projectId || 0),
          scene_id: scene.id,
          kind,
          channel_id: activeChannel?.id || "",
          model: model.trim(),
          prompt: prompt.trim(),
          negative_prompt: negativePrompt.trim(),
          aspect_ratio: aspect,
          duration_sec: Number(durationSec || 5),
          resolution,
          generate_audio: Boolean(generateAudio),
          ref_inputs: refs.map(r => ({ role: r.role, path: r.path, url: r.url || "" })),
          force_regenerate: forceRegenerate,
          auto_apply_scene: autoApply,
        }),
      });
      if (res.task) {
        setTasks(prev => {
          const exists = prev.some(x => x.id === res.task.id);
          return exists ? prev.map(x => (x.id === res.task.id ? res.task : x)) : [res.task, ...prev];
        });
        if (res.task.cached) {
          matrixToast("命中本地内容缓存（0 费用秒复用）！如需重新抽卡请点「重新抽卡」", "ok", 3500);
          if (autoApply) {
            const fresh = await matrixApi(`/api/remix/projects/${projectId}`);
            if (fresh?.spec) onProjectSynced?.(fresh);
          }
        } else {
          matrixToast(`已提交至 ${activeChannel?.name || "AI 引擎"}，云端生成中…`, "ok", 2800);
        }
      }
    } catch (e) {
      matrixToast("提交生成失败：" + e.message, "err", 5000);
    } finally {
      setSubmitting(false);
    }
  };

  const handleApplyTask = async (task, keepNativeAudio) => {
    setApplyingId(task.id);
    try {
      const res = await matrixApi(`/api/remix/mediagen/tasks/${task.id}/apply`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          project_id: Number(projectId),
          scene_id: scene.id,
          use_native_audio: keepNativeAudio,
        }),
      });
      if (res.project) {
        onProjectSynced?.(res.project);
        matrixToast(`已将 ${task.model} 生成画面写入分镜「${scene.label}」！`, "ok", 3000);
      }
    } catch (e) {
      matrixToast("写入分镜失败：" + e.message, "err");
    } finally {
      setApplyingId(0);
    }
  };

  const handleUseGeneratedImageAsFirstFrame = task => {
    if (!task?.output_path) return;
    setKind("video");
    if (activeChannel) setModel(activeChannel.default_video_model || model);
    setRefs(prev => [
      {
        role: "first_frame",
        path: task.output_path,
        name: `AI生图#${task.id}`,
        preview_url: task.media_url,
      },
      ...prev.filter(r => r.role !== "first_frame"),
    ]);
    matrixToast("已切至「图生视频」并将该生图设为首帧，点击生成即可让画面动起来！", "ok", 3500);
  };

  const handleRefreshRemote = async tid => {
    setRefreshingId(tid);
    try {
      const res = await matrixApi(`/api/remix/mediagen/tasks/${tid}/refresh?auto_apply_scene=${autoApply}`, {
        method: "POST",
      });
      if (res.task) {
        setTasks(prev => prev.map(x => (x.id === tid ? res.task : x)));
        if (res.task.status === "completed") {
          matrixToast("已成功从云端回收生成结果（无额外扣费）！", "ok", 3200);
          if (autoApply) {
            const fresh = await matrixApi(`/api/remix/projects/${projectId}`);
            if (fresh?.spec) onProjectSynced?.(fresh);
          }
        } else {
          matrixToast(res.task.message || "远端仍在生成中，请稍后再试", "info", 2800);
        }
      }
    } catch (e) {
      matrixToast("查询远端失败：" + e.message, "err");
    } finally {
      setRefreshingId(0);
    }
  };

  const handleCancelTask = async tid => {
    try {
      const res = await matrixApi(`/api/remix/mediagen/tasks/${tid}/cancel`, { method: "POST" });
      if (res.task) setTasks(prev => prev.map(x => (x.id === tid ? res.task : x)));
    } catch (_) {}
  };

  const modelPresets = kind === "image" ? (activePreset.image_models || []) : (activePreset.video_models || []);
  const canUsePrevTail = Boolean(prevScene && (prevScene.visual?.gen_meta?.tail_frame_path || isRealVideoPath(prevScene.visual?.source_path)));

  return createPortal(
    <div
      className="mx-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="分镜 AI 生成画面"
      onClick={e => { if (e.target === e.currentTarget) onClose?.(); }}
    >
      <div className="mx-modal-card rx-gen-modal">
        <div className="mx-modal-head">
          <h3>
            <Icon name="sparkles" />
            <span>AI 生成分镜画面 · {scene.label || scene.id}（{aspect}）</span>
          </h3>
          <div style={{ display: "flex", alignItems: "center", gap: "6px" }}>
            <button type="button" className="ghost sm rx-compact-btn" onClick={onOpenSettings}>
              <Icon name="settings" />
              <span>配置即梦 / 可灵 / H3 渠道</span>
            </button>
            <button type="button" className="ghost sm" onClick={onClose} aria-label="关闭">
              <Icon name="x" />
            </button>
          </div>
        </div>

        {!readyChannels.length && (
          <div className="rx-tts-prompt-alert">
            <div className="rx-tts-prompt-copy">
              <b>尚未配置可用的 AI 生图/生视频 API 渠道</b>
              <p>点击右侧按钮可快速接入 <b>MiniMax 海螺 H3</b>、<b>即梦/火山方舟 Seedance</b>、<b>可灵 Kling</b> 或 <b>第三方聚合中转站</b>。</p>
            </div>
            <button type="button" className="sm" onClick={onOpenSettings}>
              <Icon name="settings" />
              <span>立即配置渠道</span>
            </button>
          </div>
        )}

        <div className="rx-gen-layout">
          {/* Left: Prompt, Provider, Reference & Params */}
          <div className="rx-gen-form stack" style={{ gap: "10px" }}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", flexWrap: "wrap" }}>
              <div className="rx-pill-group" role="tablist">
                <button type="button" className={kind === "video" ? "active" : ""} onClick={() => switchKind("video")}>
                  AI 生视频
                </button>
                <button type="button" className={kind === "image" ? "active" : ""} onClick={() => switchKind("image")}>
                  AI 生图关键帧
                </button>
              </div>
              <button
                type="button"
                className="ghost sm rx-compact-btn"
                disabled={optBusy}
                onClick={handleOptimizePrompt}
                title="调用 AI 导演把口播台词与分镜提示扩写为电影级视频生成 Prompt"
              >
                <Icon name="sparkles" />
                <span>{optBusy ? "润色中…" : "AI 润色提示词"}</span>
              </button>
            </div>

            <div className="rx-gen-core-row" style={{ gridTemplateColumns: kind === "video" ? "1.35fr 1.2fr 92px" : "1.35fr 1.2fr" }}>
              <div className="form-field" style={{ margin: 0 }}>
                <label>生成渠道</label>
                <SelectBox
                  full
                  value={activeChannel?.id || ""}
                  onChange={switchChannel}
                  placeholder="请先配置渠道…"
                  options={channels.map(c => {
                    const pLbl = c.provider_label || c.provider_type;
                    const suffix = pLbl && c.name !== pLbl ? ` (${pLbl})` : "";
                    return { value: c.id, label: `${c.ready ? "● " : "○ "}${c.name}${suffix}` };
                  })}
                />
              </div>
              <div className="form-field" style={{ margin: 0 }}>
                <label>模型</label>
                <SelectBox
                  full
                  value={modelPresets.some(m => m.id === model) ? model : "__custom__"}
                  onChange={val => { if (val !== "__custom__") setModel(val); }}
                  options={[
                    ...modelPresets.map(m => ({ value: m.id, label: m.label })),
                    ...(model && !modelPresets.some(m => m.id === model) ? [{ value: "__custom__", label: `当前：${model}` }] : []),
                  ]}
                />
              </div>
              {kind === "video" && (
                <div className="form-field" style={{ margin: 0 }}>
                  <label>时长</label>
                  <SelectBox
                    full
                    value={durationSec}
                    onChange={setDurationSec}
                    options={[4, 5, 6, 8, 10, 12, 15].map(s => ({ value: String(s), label: `${s} 秒` }))}
                  />
                </div>
              )}
            </div>

            <div className="form-field" style={{ margin: 0 }}>
              <label>
                画面生成提示词（Prompt）
                {scene.narration?.text && (
                  <span className="mut" style={{ fontWeight: 400, marginLeft: "6px" }}>
                    本镜口播：「{scene.narration.text.slice(0, 36)}{scene.narration.text.length > 36 ? "…" : ""}」
                  </span>
                )}
              </label>
              <textarea
                rows={4}
                value={prompt}
                onChange={e => setPrompt(e.target.value)}
                placeholder="描述本镜头的主体、动作、景别运镜、光影与氛围（勿要求画面里出现字幕文字）…"
              />
              <div className="rx-ai-chips" style={{ marginTop: "4px" }}>
                {STYLE_CHIPS.map((chip, i) => (
                  <button
                    key={i}
                    type="button"
                    className="rx-chip"
                    title={chip.text}
                    onClick={() => setPrompt(p => (p.includes(chip.text) ? p : `${p.trim() ? p.trim() + "，" : ""}${chip.text}`))}
                  >
                    + {chip.label}
                  </button>
                ))}
              </div>
            </div>

            {/* Reference Inputs (First Frame, Last Frame, Subject/Multimodal Refs) */}
            <div className="rx-gen-ref-box">
              <div className="rx-field-head">
                <label>参考图与首尾帧（选填，最多 12 个）</label>
                <div style={{ display: "flex", gap: "5px", flexWrap: "wrap" }}>
                  <input
                    ref={refInputRef}
                    type="file"
                    accept="image/*,video/*,audio/*"
                    style={{ display: "none" }}
                    onChange={e => {
                      const f = e.target.files?.[0];
                      e.target.value = "";
                      if (f) handleRefFileSelected(f);
                    }}
                  />
                  {canUsePrevTail && kind === "video" && (
                    <button
                      type="button"
                      className="ghost sm rx-compact-btn"
                      disabled={tailBusy}
                      onClick={handleUsePrevTailFrame}
                      title="自动截取上一镜视频的最后一帧作为本镜首帧，确保连镜丝滑过渡"
                    >
                      <Icon name="link" />
                      <span>{tailBusy ? "抽尾帧…" : "沿用上一镜尾帧"}</span>
                    </button>
                  )}
                  <button type="button" className="ghost sm rx-compact-btn rx-sb-ai-gen-btn" onClick={() => setVaultOpen(true)} title="从持久化角色/产品/场景资产库一键选用并注入特征锁定词">
                    <Icon name="layers" /><span>+ 资产库</span>
                  </button>
                  <button type="button" className="ghost sm rx-compact-btn" disabled={uploadBusy} onClick={() => triggerUploadRef("first_frame")}>
                    <Icon name="image" /><span>+ 首帧图</span>
                  </button>
                  {kind === "video" && (
                    <button type="button" className="ghost sm rx-compact-btn" disabled={uploadBusy} onClick={() => triggerUploadRef("last_frame")}>
                      <Icon name="image" /><span>+ 尾帧图</span>
                    </button>
                  )}
                  <button type="button" className="ghost sm rx-compact-btn" disabled={uploadBusy} onClick={() => triggerUploadRef("image_ref")}>
                    <Icon name="plus" /><span>+ 角色/多模态素材</span>
                  </button>
                </div>
              </div>

              {refs.length > 0 ? (
                <div className="rx-gen-ref-list">
                  {refs.map((r, idx) => (
                    <div key={`${r.path || r.url}-${idx}`} className="rx-gen-ref-chip">
                      {r.preview_url && (r.role === "first_frame" || r.role === "last_frame" || r.role === "image_ref" || r.role === "subject_ref") ? (
                        <img src={r.preview_url} alt="" />
                      ) : (
                        <div className="rx-gen-ref-ic"><Icon name="film" /></div>
                      )}
                      <div className="rx-gen-ref-meta">
                        <span className="rx-meta-chip is-accent">{ROLE_LABELS[r.role] || r.role}</span>
                        <b title={r.name}>{r.name}</b>
                      </div>
                      <button
                        type="button"
                        className="rx-asset-del"
                        onClick={() => setRefs(prev => prev.filter((_, i) => i !== idx))}
                        aria-label="移除参考"
                      >
                        <Icon name="x" />
                      </button>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="mut" style={{ fontSize: "11.5px" }}>
                  未添加参考图时走纯文生{kind === "video" ? "视频" : "图"}；传入首帧/尾帧/角色图或 H3 视频音频参考可锁定人物外貌与镜头连续性。
                </div>
              )}
            </div>

            <details className="rx-mg-adv-details">
              <summary>
                更多参数（画质：{resolution || "默认"} · 自定义模型 ID{kind === "video" ? (generateAudio ? " · 原生音效开" : " · 负向词 / 原生音效") : ""}）
              </summary>
              <div className="stack" style={{ gap: "8px", paddingTop: "9px" }}>
                <div className="form-grid" style={{ margin: 0 }}>
                  <div className="form-field" style={{ margin: 0 }}>
                    <label>手动覆盖模型 ID</label>
                    <input
                      value={model}
                      onChange={e => setModel(e.target.value)}
                      placeholder="如 jimeng_t2v_v30 / MiniMax-H3 / kling-v3"
                    />
                  </div>
                  {kind === "video" && (
                    <div className="form-field" style={{ margin: 0 }}>
                      <label>画质档位</label>
                      <SelectBox
                        full
                        value={resolution}
                        onChange={setResolution}
                        options={[
                          { value: "", label: "渠道默认画质" },
                          ...(activePreset.resolutions || ["720P", "768P", "1080P", "2K", "pro", "std"]).map(r => ({ value: r, label: r })),
                        ]}
                      />
                    </div>
                  )}
                </div>
                {kind === "video" && (
                  <div className="form-field" style={{ margin: 0 }}>
                    <label>负向提示词（选填）</label>
                    <input
                      value={negativePrompt}
                      onChange={e => setNegativePrompt(e.target.value)}
                      placeholder="如：模糊、畸变、多余手指、画面水印文字"
                    />
                  </div>
                )}
                {kind === "video" && (
                  <label className="rx-inline-switch">
                    <input type="checkbox" checked={generateAudio} onChange={e => setGenerateAudio(e.target.checked)} />
                    <span>同步生成模型原生音效 / 对白（MiniMax H3 / Seedance / Kling v2.6+）</span>
                  </label>
                )}
              </div>
            </details>

            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "10px", flexWrap: "wrap", paddingTop: "2px" }}>
              <label className="rx-inline-switch">
                <input type="checkbox" checked={autoApply} onChange={e => setAutoApply(e.target.checked)} />
                <span>生成完成后自动写入本分镜</span>
              </label>
              <div style={{ display: "flex", gap: "8px", flexShrink: 0, whiteSpace: "nowrap" }}>
                <button
                  type="button"
                  className="ghost sm"
                  disabled={submitting || !readyChannels.length}
                  onClick={() => handleSubmit({ forceRegenerate: true })}
                  title="跳过本地相同提示词缓存，强制云端再抽一版"
                >
                  <Icon name="refresh" />
                  <span>重新抽卡</span>
                </button>
                <button
                  type="button"
                  disabled={submitting || !readyChannels.length}
                  onClick={() => handleSubmit({ forceRegenerate: false })}
                >
                  <Icon name="sparkles" />
                  <span>{submitting ? "提交中…" : `立即生成${kind === "video" ? "视频" : "图片"}`}</span>
                </button>
              </div>
            </div>
          </div>

          {/* Right: Multi-Take History & Live Progress */}
          <aside className="rx-gen-history">
            <div className="rx-gen-hist-head">
              <b>抽卡版本与任务记录（{tasks.length}）</b>
              <button type="button" className="ghost sm rx-compact-btn" disabled={loadingTasks} onClick={loadSceneTasks}>
                <Icon name="refresh" />
              </button>
            </div>
            <div className="rx-gen-hist-list">
              {tasks.length === 0 ? (
                <div className="rx-gen-hist-empty">
                  <Icon name="film" />
                  <p>本分镜还没有 AI 生成版本，可同一镜头多次抽卡或换不同模型（即梦 / 可灵 / H3）对比挑选最佳一版入轨。</p>
                </div>
              ) : (
                tasks.map(t => {
                  const isRunning = ACTIVE_GEN.has(t.status);
                  const isApplied = Number(scene.visual?.gen_meta?.task_id) === Number(t.id);
                  return (
                    <div key={t.id} className={`rx-gen-take-card ${isApplied ? "is-applied" : ""}`}>
                      <div className="rx-gen-take-top">
                        <span className="rx-meta-chip is-accent">{t.model}</span>
                        <span className="rx-meta-chip">{t.kind === "image" ? "生图" : `${t.actual_duration_sec || t.duration_sec}s`}</span>
                        {t.cached && <span className="rx-meta-chip is-gold">缓存复用</span>}
                        {isApplied && <span className="rx-meta-chip is-gold">✓ 当前入轨</span>}
                        <span className={`rx-gen-st is-${t.status}`}>{t.stage_label || t.status}</span>
                      </div>

                      {isRunning && (
                        <div className="stack" style={{ gap: "4px" }}>
                          <div className="progress-track is-compact">
                            <div className="progress-fill" style={{ width: `${Math.max(8, t.progress_pct || 10)}%` }} />
                          </div>
                          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                            <small className="mut">{Math.round(t.progress_pct || 0)}%</small>
                            <button type="button" className="rx-text-action danger" onClick={() => handleCancelTask(t.id)}>取消</button>
                          </div>
                        </div>
                      )}

                      {t.status === "completed" && t.media_url && (
                        <div className="rx-gen-take-media">
                          {t.kind === "image" ? (
                            <img src={t.media_url} alt="" />
                          ) : (
                            <video src={t.media_url} poster={t.thumb_url || undefined} controls playsInline preload="metadata" />
                          )}
                        </div>
                      )}

                      {t.error && <div className="rx-gen-take-err">{t.error}</div>}

                      <div className="rx-gen-take-acts">
                        {t.status === "completed" && (
                          <>
                            <button
                              type="button"
                              className="sm rx-compact-btn"
                              disabled={applyingId === t.id}
                              onClick={() => handleApplyTask(t, Boolean(t.generate_audio && t.has_audio))}
                            >
                              <Icon name="check" />
                              <span>{applyingId === t.id ? "写入中…" : (isApplied ? "已采用" : "采用入轨")}</span>
                            </button>
                            {t.kind === "image" && (
                              <button
                                type="button"
                                className="ghost sm rx-compact-btn"
                                onClick={() => handleUseGeneratedImageAsFirstFrame(t)}
                              >
                                <Icon name="film" />
                                <span>转图生视频</span>
                              </button>
                            )}
                          </>
                        )}
                        {t.can_refresh_remote && !isRunning && (
                          <button
                            type="button"
                            className="ghost sm rx-compact-btn"
                            disabled={refreshingId === t.id}
                            onClick={() => handleRefreshRemote(t.id)}
                            title="直接向云端查询该任务 ID 是否已成片并下载，绝不重复扣费"
                          >
                            <Icon name="refresh" />
                            <span>{refreshingId === t.id ? "拉取中…" : "拉取远端结果"}</span>
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </aside>
        </div>
      </div>

      <RemixAssetVaultModal
        open={vaultOpen}
        onClose={() => setVaultOpen(false)}
        settings={settings}
        onOpenSettings={onOpenSettings}
        onPickAsset={asset => {
          if (asset.image_path) {
            setRefs(prev => [
              ...prev.filter(r => r.path !== asset.image_path),
              { role: "image_ref", path: asset.image_path, name: asset.name, preview_url: asset.preview_url },
            ].slice(0, 12));
          }
          if (asset.prompt_dna) {
            setPrompt(p => (p.includes(asset.prompt_dna) ? p : `${asset.prompt_dna}。${p.trim()}`));
          }
          matrixToast(`已选用资产「${asset.name}」并自动注入参考图与特征词`, "ok", 2600);
        }}
      />
    </div>,
    document.body
  );
}

/**
 * 批量 AI 为全部分镜生成画面弹窗（显式展示提交条数防误扣费，支持全片统一角色参考图与自动提示词润色）。
 */
export function RemixBatchGenModal({
  open,
  onClose,
  projectId,
  scenes = [],
  aspect = "9:16",
  settings = null,
  onOpenSettings,
  onSubmitted,
}) {
  const channels = useMemo(
    () => (Array.isArray(settings?.mediagen_channels) ? settings.mediagen_channels : []),
    [settings?.mediagen_channels]
  );
  const readyChannels = useMemo(() => channels.filter(c => c.ready), [channels]);
  const presets = settings?.mediagen_presets || {};

  const enabledScenes = useMemo(() => (scenes || []).filter(s => s.enabled !== false), [scenes]);
  const [selectedIds, setSelectedIds] = useState([]);
  const [kind, setKind] = useState("video");
  const [channelId, setChannelId] = useState("");
  const [model, setModel] = useState("");
  const [durationSec, setDurationSec] = useState("5");
  const [resolution, setResolution] = useState("");
  const [generateAudio, setGenerateAudio] = useState(false);
  const [optimizePrompts, setOptimizePrompts] = useState(true);
  const [styleHint, setStyleHint] = useState(STYLE_CHIPS[0].text);
  const [sharedRefs, setSharedRefs] = useState([]);
  const [uploading, setUploading] = useState(false);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef(null);

  const activeChannel = useMemo(
    () => channels.find(c => c.id === channelId) || readyChannels[0] || channels[0] || null,
    [channels, readyChannels, channelId]
  );
  const activePreset = presets[activeChannel?.provider_type] || {};

  useEffect(() => {
    if (!open) return;
    const defId = settings?.resolved?.mediagen?.default_video_channel_id || readyChannels[0]?.id || channels[0]?.id || "";
    const ch = channels.find(c => c.id === defId) || readyChannels[0] || channels[0] || null;
    setChannelId(ch?.id || "");
    setModel(ch?.default_video_model || "");
    setResolution(ch?.default_resolution || "");
    setDurationSec(String(ch?.default_duration || 5));
    setGenerateAudio(Boolean(ch?.default_generate_audio));
    setSelectedIds(enabledScenes.map(s => s.id));
    setSharedRefs([]);
  }, [open, readyChannels.length]);

  if (!open) return null;

  const toggleId = sid => {
    setSelectedIds(prev => (prev.includes(sid) ? prev.filter(x => x !== sid) : [...prev, sid]));
  };

  const selectOnlyPlaceholder = () => {
    const ids = enabledScenes
      .filter(s => s.visual?.kind === "title_card" || String(s.visual?.source_path || "").includes("replicated_seeds"))
      .map(s => s.id);
    setSelectedIds(ids.length ? ids : enabledScenes.map(s => s.id));
  };

  const handleUploadSharedRef = async file => {
    if (!file) return;
    setUploading(true);
    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("role", "image_ref");
      const res = await matrixApi("/api/remix/mediagen/upload-ref", { method: "POST", body: fd });
      if (res.path) {
        setSharedRefs(prev => [...prev, { role: res.role || "image_ref", path: res.path, name: res.name, preview_url: res.preview_url }].slice(0, 6));
      }
    } catch (e) {
      matrixToast("上传共享参考图失败：" + e.message, "err");
    } finally {
      setUploading(false);
    }
  };

  const handleConfirmBatch = async () => {
    if (!readyChannels.length) {
      onOpenSettings?.();
      return;
    }
    if (!selectedIds.length) {
      matrixToast("请至少勾选 1 个分镜", "info");
      return;
    }
    setBusy(true);
    try {
      const res = await matrixApi(`/api/remix/projects/${projectId}/mediagen/batch`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          scene_ids: selectedIds,
          kind,
          channel_id: activeChannel?.id || "",
          model: model.trim(),
          duration_sec: Number(durationSec || 5),
          resolution,
          generate_audio: Boolean(generateAudio),
          style_hint: styleHint.trim(),
          optimize_prompts: optimizePrompts,
          ref_inputs: sharedRefs.map(r => ({ role: r.role, path: r.path })),
          auto_apply_scene: true,
        }),
      });
      matrixToast(`已并行提交 ${res.count || selectedIds.length} 段分镜至 ${activeChannel?.name || "AI 引擎"}，完成后将自动回填分镜！`, "ok", 4800);
      onSubmitted?.(res.tasks || []);
      onClose?.();
    } catch (e) {
      matrixToast("批量生成提交失败：" + e.message, "err", 5500);
    } finally {
      setBusy(false);
    }
  };

  const modelPresets = kind === "image" ? (activePreset.image_models || []) : (activePreset.video_models || []);

  return createPortal(
    <div
      className="mx-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="批量 AI 生成全片分镜画面"
      onClick={e => { if (e.target === e.currentTarget && !busy) onClose?.(); }}
    >
      <div className="mx-modal-card rx-toolkit-modal">
        <div className="mx-modal-head">
          <h3>
            <Icon name="sparkles" />
            <span>批量 AI 生成分镜画面（即梦 / 可灵 / MiniMax H3 · {aspect}）</span>
          </h3>
          <button type="button" className="ghost sm" disabled={busy} onClick={onClose}>
            <Icon name="x" />
          </button>
        </div>

        {!readyChannels.length ? (
          <div className="rx-tts-prompt-alert">
            <div className="rx-tts-prompt-copy">
              <b>请先配置至少一个 AI 生图/生视频 API 渠道</b>
              <p>支持 MiniMax 海螺 H3、即梦/火山方舟 Seedance、可灵 Kling 官方与第三方聚合中转站。</p>
            </div>
            <button type="button" className="sm" onClick={() => { onClose?.(); onOpenSettings?.(); }}>
              <Icon name="settings" />
              <span>去配置渠道</span>
            </button>
          </div>
        ) : (
          <div className="stack" style={{ gap: "11px" }}>
            <div className="rx-gen-core-row" style={{ gridTemplateColumns: kind === "video" ? "1.3fr 112px 1.25fr 84px" : "1.3fr 112px 1.35fr" }}>
              <div className="form-field" style={{ margin: 0 }}>
                <label>生成渠道</label>
                <SelectBox
                  full
                  value={activeChannel?.id || ""}
                  onChange={cid => {
                    setChannelId(cid);
                    const ch = channels.find(c => c.id === cid);
                    if (ch) {
                      setModel(kind === "image" ? ch.default_image_model : ch.default_video_model);
                      setResolution(ch.default_resolution || "");
                      setGenerateAudio(Boolean(ch.default_generate_audio));
                    }
                  }}
                  options={readyChannels.map(c => ({ value: c.id, label: c.name }))}
                />
              </div>
              <div className="form-field" style={{ margin: 0 }}>
                <label>模式</label>
                <SelectBox
                  full
                  value={kind}
                  onChange={k => {
                    setKind(k);
                    if (activeChannel) setModel(k === "image" ? activeChannel.default_image_model : activeChannel.default_video_model);
                  }}
                  options={[
                    { value: "video", label: "生视频" },
                    { value: "image", label: "生关键帧" },
                  ]}
                />
              </div>
              <div className="form-field" style={{ margin: 0 }}>
                <label>模型</label>
                <SelectBox
                  full
                  value={modelPresets.some(m => m.id === model) ? model : "__custom__"}
                  onChange={val => { if (val !== "__custom__") setModel(val); }}
                  options={[
                    ...modelPresets.map(m => ({ value: m.id, label: m.label })),
                    ...(model && !modelPresets.some(m => m.id === model) ? [{ value: "__custom__", label: model }] : []),
                  ]}
                />
              </div>
              {kind === "video" && (
                <div className="form-field" style={{ margin: 0 }}>
                  <label>时长</label>
                  <SelectBox
                    full
                    value={durationSec}
                    onChange={setDurationSec}
                    options={[4, 5, 6, 8, 10, 15].map(s => ({ value: String(s), label: `${s}s` }))}
                  />
                </div>
              )}
            </div>

            <div className="rx-tk-clip-list" style={{ maxHeight: "250px", overflowY: "auto" }}>
              <div className="rx-tk-list-head">
                <span>勾选要生成的分镜（已选 {selectedIds.length} / {enabledScenes.length}）</span>
                <div style={{ display: "flex", gap: "8px" }}>
                  <button type="button" className="rx-text-action" onClick={() => setSelectedIds(enabledScenes.map(s => s.id))}>全选</button>
                  <button type="button" className="rx-text-action" onClick={selectOnlyPlaceholder}>仅待补画面</button>
                  <button type="button" className="rx-text-action" onClick={() => setSelectedIds([])}>清空</button>
                </div>
              </div>
              {enabledScenes.map((sc, i) => {
                const checked = selectedIds.includes(sc.id);
                return (
                  <label key={sc.id} className={`rx-tk-clip-card ${checked ? "is-selected" : ""}`} style={{ cursor: "pointer" }}>
                    <input type="checkbox" checked={checked} onChange={() => toggleId(sc.id)} />
                    <div className="rx-tk-clip-main">
                      <div className="rx-tk-clip-top">
                        <span className="rx-sb-num">#{String(i + 1).padStart(2, "0")}</span>
                        <b>{sc.label}</b>
                        {sc.visual?.gen_meta?.model && <span className="rx-meta-chip is-accent">已有 AI 画面</span>}
                      </div>
                      <p className="rx-tk-hook">{sc.visual?.shot_guide || sc.narration?.text || "无描述"}</p>
                    </div>
                  </label>
                );
              })}
            </div>

            <details className="rx-mg-adv-details">
              <summary>
                画风、参考图与高级选项（{sharedRefs.length > 0 ? `已传 ${sharedRefs.length} 张参考图 · ` : ""}{optimizePrompts ? "自动润色开" : "原始词"}{kind === "video" && resolution ? ` · ${resolution}` : ""}）
              </summary>
              <div className="stack" style={{ gap: "9px", paddingTop: "10px" }}>
                <div className="form-field" style={{ margin: 0 }}>
                  <label>全片统一视觉画风描述</label>
                  <input value={styleHint} onChange={e => setStyleHint(e.target.value)} placeholder="统一全片光影、镜头质感与色调…" />
                </div>

                <div className="rx-gen-ref-box">
                  <div className="rx-field-head">
                    <label>全局主体 / 产品定妆参考图（可选）</label>
                    <div>
                      <input
                        ref={fileRef}
                        type="file"
                        accept="image/*"
                        style={{ display: "none" }}
                        onChange={e => {
                          const f = e.target.files?.[0];
                          e.target.value = "";
                          if (f) handleUploadSharedRef(f);
                        }}
                      />
                      <button type="button" className="ghost sm rx-compact-btn" disabled={uploading} onClick={() => fileRef.current?.click()}>
                        <Icon name="plus" /><span>{uploading ? "上传中…" : "添加参考图"}</span>
                      </button>
                    </div>
                  </div>
                  {sharedRefs.length > 0 && (
                    <div className="rx-gen-ref-list">
                      {sharedRefs.map((r, i) => (
                        <div key={i} className="rx-gen-ref-chip">
                          {r.preview_url && <img src={r.preview_url} alt="" />}
                          <div className="rx-gen-ref-meta"><b>{r.name}</b></div>
                          <button type="button" className="rx-asset-del" onClick={() => setSharedRefs(p => p.filter((_, idx) => idx !== i))}>
                            <Icon name="x" />
                          </button>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div className="form-grid" style={{ margin: 0 }}>
                  <div className="form-field" style={{ margin: 0 }}>
                    <label>手动覆盖模型 ID</label>
                    <input value={model} onChange={e => setModel(e.target.value)} placeholder="自定义模型 ID" />
                  </div>
                  {kind === "video" && (
                    <div className="form-field" style={{ margin: 0 }}>
                      <label>画质档位</label>
                      <SelectBox
                        full
                        value={resolution}
                        onChange={setResolution}
                        options={[
                          { value: "", label: "渠道默认" },
                          ...(activePreset.resolutions || ["720P", "768P", "1080P", "2K", "pro", "std"]).map(r => ({ value: r, label: r })),
                        ]}
                      />
                    </div>
                  )}
                </div>

                <div style={{ display: "flex", gap: "14px", flexWrap: "wrap" }}>
                  <label className="rx-inline-switch">
                    <input type="checkbox" checked={optimizePrompts} onChange={e => setOptimizePrompts(e.target.checked)} />
                    <span>自动润色分镜提示词</span>
                  </label>
                  {kind === "video" && (
                    <label className="rx-inline-switch">
                      <input type="checkbox" checked={generateAudio} onChange={e => setGenerateAudio(e.target.checked)} />
                      <span>开启模型原生音效 / 对白</span>
                    </label>
                  )}
                </div>
              </div>
            </details>

            <div className="mx-modal-foot">
              <span className="mut" style={{ fontSize: "12px", flex: "1 1 240px", minWidth: 0 }}>
                确认后将向「{activeChannel?.name}」提交 {selectedIds.length} 条异步生成任务（相同参数自动命中本地缓存不重复扣费）
              </span>
              <div style={{ display: "flex", gap: "8px", flexShrink: 0, whiteSpace: "nowrap" }}>
                <button type="button" className="ghost" disabled={busy} onClick={onClose}>取消</button>
                <button type="button" disabled={busy || !selectedIds.length} onClick={handleConfirmBatch}>
                  <Icon name="sparkles" />
                  <span>{busy ? "正在提交任务…" : `确认批量生成 (${selectedIds.length} 镜)`}</span>
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>,
    document.body
  );
}
