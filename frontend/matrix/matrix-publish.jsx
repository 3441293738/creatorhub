import React, { useState, useEffect, useCallback, useMemo, useRef } from "react";
import { Icon, SelectBox } from "../ui/primitives";
import { PublishDelivery, PublishFields, PlatformCopy } from "./publish-editor";
import { PublishMedia, fileName } from "./publish-media";
import { PublishPreflight, usePublishPreflight } from "./publish-preflight";
import {
  PLATFORMS,
  PF_MAP,
  ROLE_META,
  matrixApi,
  matrixToast,
} from "./constants";
import { VideoCoverFramePicker } from "./video-cover-picker";

export function MatrixBatchPublisher({ ctx }) {
  const [accounts, setAccounts] = useState([]);
  const [groups, setGroups] = useState([]);
  const [selectedAccIds, setSelectedAccIds] = useState(() => new Set(window.__chPublishPresetAccounts || []));
  const [mediaType, setMediaType] = useState("video");
  const [uploadedFiles, setUploadedFiles] = useState([]);
  const [localVideoFile, setLocalVideoFile] = useState(null); // Browser File for instant 0ms scrubbing
  const [coverFile, setCoverFile] = useState(null); // { path, name, ref, url, previewUrl, source, sec }
  const [publishAction, setPublishAction] = useState("publish");
  const [saveAsDraft, setSaveAsDraft] = useState(false);
  const [visibilityOptions, setVisibilityOptions] = useState({});
  const [reviewed, setReviewed] = useState(null);
  const [uploading, setUploading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const submitLock = useRef(false);
  const pendingBatch = useRef(null);

  const [title, setTitle] = useState("");
  const [desc, setDesc] = useState("");
  const [topics, setTopics] = useState("");
  const [scheduledAt, setScheduledAt] = useState("");
  const [staggerMinutes, setStaggerMinutes] = useState("10");
  const [sourceMeta, setSourceMeta] = useState({ source_platform: "", source_content_id: null });
  const [overrides, setOverrides] = useState({}); // { [platform]: { title, visibility, channels_options, ... } }
  const updateChannelsOpt = (patch) => {
    setOverrides(prev => {
      const curPf = prev.shipinhao || {};
      const curCh = {
        collection_name: "",
        link_type: "none",
        link_target: "",
        link_miniapp_name: "",
        activity_name: "",
        declare_original: false,
        mark_tag: "",
        mount_strict: true,
        fallback_draft_on_mount_fail: false,
        ...(curPf.channels_options || {}),
      };
      return {
        ...prev,
        shipinhao: {
          ...curPf,
          channels_options: { ...curCh, ...patch },
        },
      };
    });
  };
  const [autoVariants, setAutoVariants] = useState(false);
  const [varSpeedJitter, setVarSpeedJitter] = useState(true);
  const [varColorJitter, setVarColorJitter] = useState(true);
  const [varAutoAspect, setVarAutoAspect] = useState(true);
  const [variantBusyMsg, setVariantBusyMsg] = useState("");

  const accountRequest = useRef(0);
  const loadAccounts = useCallback(async () => {
    const serial = ++accountRequest.current;
    try {
      const res = await matrixApi("/api/matrix/accounts");
      if (accountRequest.current !== serial) return;
      setAccounts(Array.isArray(res.items) ? res.items : []);
      setGroups(Array.isArray(res.groups) ? res.groups : []);
      setVisibilityOptions(res.visibility_options || {});
    } catch (err) {
      if (accountRequest.current === serial) matrixToast("加载发布账号失败：" + err.message, "err");
    }
  }, []);

  useEffect(() => {
    if (ctx.tab === "publish") loadAccounts();
    const applyPreset = preset => {
      if (!preset) return;
      if (Array.isArray(preset.accountIds)) {
        setSelectedAccIds(new Set(preset.accountIds));
      }
      if (preset.media_paths?.length) {
        setOverrides({});
        setScheduledAt("");
        if (!preset.cover_path) clearCover();
        setMediaType(preset.media_type === "images" ? "images" : "video");
        setLocalVideoFile(null);
        setUploadedFiles(preset.media_paths.map((path, i) => ({ path, name: fileName(path), url: preset.media_urls?.[i] })));
        setReviewed(null);
      }
      if (preset.cover_path) {
        setCoverFile(prev => {
          if (prev?.previewUrl && prev.previewUrl.startsWith("blob:")) {
            try { URL.revokeObjectURL(prev.previewUrl); } catch (_) {}
          }
          const previewUrl = preset.cover_preview_url || "";
          return {
            path: preset.cover_path,
            name: fileName(preset.cover_path) || "cover.jpg",
            url: previewUrl,
            previewUrl,
            source: "upload",
          };
        });
      }
      if (preset.auto_variants !== undefined) {
        setAutoVariants(Boolean(preset.auto_variants));
      }
      if (preset.title !== undefined) setTitle(preset.title);
      if (preset.desc !== undefined) setDesc(preset.desc);
      if (preset.topics !== undefined) setTopics(preset.topics);
      if (preset.source_platform !== undefined || preset.source_content_id !== undefined) {
        setSourceMeta({
          source_platform: preset.source_platform || "",
          source_content_id: preset.source_content_id || null,
        });
      }
    };
    if (window.__chPublishPresetAccounts) {
      applyPreset({ accountIds: window.__chPublishPresetAccounts });
      window.__chPublishPresetAccounts = null;
    }
    if (window.__chPublishMediaPreset) {
      applyPreset(window.__chPublishMediaPreset);
      window.__chPublishMediaPreset = null;
    }
    const onPreset = e => {
      applyPreset(e.detail);
      if (window.__chPublishMediaPreset === e.detail) window.__chPublishMediaPreset = null;
    };
    const onRefresh = () => {
      if (ctx.tab === "publish") loadAccounts();
    };
    window.addEventListener("creatorhub:publish-preset", onPreset);
    window.addEventListener("creatorhub:matrix:refresh", onRefresh);
    window.addEventListener("creatorhub:accounts-changed", onRefresh);
    return () => {
      accountRequest.current++;
      window.removeEventListener("creatorhub:accounts-changed", onRefresh);
      window.removeEventListener("creatorhub:publish-preset", onPreset);
      window.removeEventListener("creatorhub:matrix:refresh", onRefresh);
    };
  }, [ctx.tab, loadAccounts]);

  const pfMeta = PF_MAP[ctx.platform] || PLATFORMS[0];
  const pfName = pfMeta.name;
  const videoOnlyPlatform = !ctx.globalMode && (ctx.platform === "tiktok" || ctx.platform === "youtube");

  const scopedAccounts = useMemo(
    () => (ctx.globalMode ? accounts : accounts.filter(a => a.platform === ctx.platform)),
    [accounts, ctx.globalMode, ctx.platform]
  );

  const scopedGroups = useMemo(() => {
    if (ctx.globalMode) return groups;
    const used = new Set(scopedAccounts.map(a => a.group_name).filter(Boolean));
    return groups.filter(g => used.has(g.name));
  }, [groups, scopedAccounts, ctx.globalMode]);

  useEffect(() => {
    if (videoOnlyPlatform && mediaType !== "video") {
      setMediaType("video");
      setUploadedFiles([]);
    }
  }, [videoOnlyPlatform, mediaType]);

  useEffect(() => {
    if (ctx.globalMode || !accounts.length) return;
    const allowedIds = new Set(scopedAccounts.map(a => a.id));
    setSelectedAccIds(prev => {
      if (!prev.size) return prev;
      let changed = false;
      const next = new Set();
      prev.forEach(id => {
        if (allowedIds.has(id)) next.add(id);
        else changed = true;
      });
      return changed ? next : prev;
    });
  }, [ctx.globalMode, ctx.platform, accounts.length, scopedAccounts]);

  const toggleAcc = id => {
    setSelectedAccIds(prev => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id); else next.add(id);
      return next;
    });
  };

  const selectable = a => a.status === "active" && a.account_role !== "crawler"
    && a.has_creator
    && !(mediaType === "images" && ["tiktok", "youtube"].includes(a.platform));

  const selectByGroup = groupName => {
    const matching = scopedAccounts.filter(a => a.group_name === groupName && selectable(a)).map(a => a.id);
    if (!matching.length) {
      matrixToast("该分组下暂无可用的在线账号", "info");
      return;
    }
    setSelectedAccIds(prev => {
      const next = new Set(prev);
      const allIn = matching.every(id => next.has(id));
      matching.forEach(id => { if (allIn) next.delete(id); else next.add(id); });
      return next;
    });
  };

  const selectAllPublishRoles = () => {
    const ids = scopedAccounts.filter(a => selectable(a) && a.account_role === "publish").map(a => a.id);
    if (!ids.length) {
      const fallback = scopedAccounts.filter(a => selectable(a)).map(a => a.id);
      if (fallback.length) matrixToast("没有设置创作主号，已勾选可用的混合账号，请核对", "info");
      setSelectedAccIds(new Set(fallback));
      return;
    }
    setSelectedAccIds(new Set(ids));
  };

  const clearCover = useCallback(() => {
    setCoverFile(prev => {
      if (prev?.previewUrl && prev.previewUrl.startsWith("blob:")) {
        try { URL.revokeObjectURL(prev.previewUrl); } catch (_) {}
      }
      return null;
    });
    setReviewed(null);
  }, []);

  const clearFrameCoverOnly = useCallback(() => {
    setCoverFile(prev => {
      if (prev?.source !== "video-frame") return prev;
      if (prev.previewUrl && prev.previewUrl.startsWith("blob:")) {
        try { URL.revokeObjectURL(prev.previewUrl); } catch (_) {}
      }
      return null;
    });
  }, []);

  const updateCover = useCallback(next => {
    setCoverFile(prev => {
      if (prev?.previewUrl && prev.previewUrl !== next?.previewUrl && prev.previewUrl.startsWith("blob:")) {
        try { URL.revokeObjectURL(prev.previewUrl); } catch (_) {}
      }
      if (!next) return null;
      const previewUrl = next.previewUrl || next.url || "";
      return {
        ...next,
        url: next.url || previewUrl,
        previewUrl,
        source: next.source || "upload",
      };
    });
    setReviewed(null);
  }, []);

  const changeMedia = (files, type) => {
    setMediaType(type);
    setUploadedFiles(files);
    setLocalVideoFile(null);
    if (type !== "video" || !files.length || files[0]?.path !== uploadedFiles[0]?.path) {
      clearFrameCoverOnly();
    }
    setReviewed(null);
    const first = files[0];
    const oneSource = first && files.every(f => f.kind === first.kind && f.id === first.id);
    setSourceMeta({
      source_platform: oneSource ? first.platform || "" : "",
      source_content_id: oneSource && first.kind === "monitor" ? Number(first.id) : null,
    });
  };

  const applyExtractedFrameFile = useCallback(async (file, meta) => {
    setUploading(true);
    try {
      const fd = new FormData();
      fd.append("files", file);
      const res = await matrixApi("/api/publish/upload", { method: "POST", body: fd });
      const saved = Array.isArray(res.files) ? res.files[0] : null;
      if (!saved?.path) throw new Error("封面帧保存返回为空");
      setCoverFile(prev => {
        if (prev?.previewUrl && prev.previewUrl !== meta.previewUrl && prev.previewUrl.startsWith("blob:")) {
          try { URL.revokeObjectURL(prev.previewUrl); } catch (_) {}
        }
        return {
          path: saved.path,
          name: meta.name || saved.name || file.name,
          ref: saved.ref || "",
          url: saved.url || meta.previewUrl,
          previewUrl: meta.previewUrl || saved.url || "",
          source: "video-frame",
          sec: meta.sec,
        };
      });
      setReviewed(null);
    } catch (err) {
      if (meta?.previewUrl && meta.previewUrl.startsWith("blob:")) {
        try { URL.revokeObjectURL(meta.previewUrl); } catch (_) {}
      }
      throw err;
    } finally {
      setUploading(false);
    }
  }, []);

  const applyServerExtractedFrame = useCallback(async (saved) => {
    setCoverFile(prev => {
      if (prev?.previewUrl && prev.previewUrl.startsWith("blob:")) {
        try { URL.revokeObjectURL(prev.previewUrl); } catch (_) {}
      }
      const previewUrl = saved.previewUrl || saved.url || "";
      return {
        path: saved.path,
        name: saved.name || "cover.jpg",
        ref: saved.ref || "",
        url: saved.url || previewUrl,
        previewUrl,
        source: "video-frame",
        sec: saved.sec,
      };
    });
    setReviewed(null);
  }, []);

  useEffect(() => {
    const receive = event => {
      const files = event.detail;
      if (uploading || submitting) {
        matrixToast("当前正在上传或提交，完成后再选择素材。", "info");
        event.preventDefault(); return;
      }
      if (videoOnlyPlatform && files[0].media_type !== "video") {
        matrixToast("当前发布平台只支持视频，请切换平台或全平台视角。", "info");
        event.preventDefault(); return;
      }
      if ((uploadedFiles.length || coverFile) && !window.confirm("用所选素材替换当前矩阵素材并清除旧封面？文案和账号会保留。")) {
        event.preventDefault(); return;
      }
      changeMedia(files, files[0].media_type);
      clearCover();
      setSaveAsDraft(true);
      window.CreatorHubBridge?.navigate?.("publish", true);
      window.CreatorHubWorkbench?.showSection?.("publish", "matrix");
    };
    window.addEventListener("creatorhub:use-media", receive);
    return () => window.removeEventListener("creatorhub:use-media", receive);
  }, [uploadedFiles, coverFile, videoOnlyPlatform, uploading, submitting]);

  const selectedAccounts = useMemo(
    () => scopedAccounts.filter(a => selectedAccIds.has(a.id)),
    [scopedAccounts, selectedAccIds]
  );

  const selectedPlatforms = useMemo(
    () => [...new Set(selectedAccounts.map(a => a.platform))],
    [selectedAccounts]
  );

  const targets = Object.fromEntries(selectedAccounts.map(acc => [acc.id, { platform: acc.platform, name: acc.display_name }]));
  const batch = {
    account_ids: selectedAccounts.map(a => a.id),
    media_type: mediaType, media_paths: uploadedFiles.map(f => f.path), cover_path: coverFile?.path || "",
    media_refs: uploadedFiles.some(f => f.ref) ? uploadedFiles.map(f => f.ref || "") : [], cover_ref: coverFile?.ref || "",
    title, desc, topics, publish_action: publishAction, save_as_draft: saveAsDraft,
    scheduled_at: scheduledAt || null, stagger_minutes: Number(staggerMinutes), ...sourceMeta,
    platform_overrides: Object.fromEntries(selectedPlatforms.filter(pf => overrides[pf]).map(pf => [pf, overrides[pf]])),
    require_all: true,
  };
  const changeFields = patch => {
    if ("title" in patch) setTitle(patch.title);
    if ("desc" in patch) setDesc(patch.desc);
    if ("topics" in patch) setTopics(patch.topics);
    if ("save_as_draft" in patch) setSaveAsDraft(patch.save_as_draft);
    if ("publish_action" in patch) setPublishAction(patch.publish_action);
    if ("scheduled_at" in patch) setScheduledAt(patch.scheduled_at || "");
    if ("stagger_minutes" in patch) setStaggerMinutes(patch.stagger_minutes);
  };
  const check = usePublishPreflight("/api/matrix/publish-preflight",
    ctx.tab === "publish" && selectedAccounts.length && !uploading ? batch : null);
  useEffect(() => { setReviewed(null); }, [autoVariants, varSpeedJitter, varColorJitter, varAutoAspect]);
  const locked = submitting || uploading;
  const canSubmit = !locked && check.ready && (saveAsDraft || reviewed === check.data);
  const actionLabel = saveAsDraft ? "存为本地草稿" : publishAction === "draft" ? "推送平台草稿" : "确认入队发布";

  const submitBatch = async e => {
    e.preventDefault();
    if (submitLock.current || !canSubmit) return;
    submitLock.current = true;
    setSubmitting(true);
    try {
      const useVariants = autoVariants && !saveAsDraft && mediaType === "video" && uploadedFiles.length > 0;
      // An unconfirmed retry must reuse both the submission key and the exact generated files.
      const signature = JSON.stringify([batch, useVariants ? [varSpeedJitter, varColorJitter, varAutoAspect] : null]);
      const retry = pendingBatch.current?.signature === signature;
      if (!retry && useVariants) {
        setVariantBusyMsg(`正在为 ${selectedAccounts.length} 个账号派生专属防重变体视频（可在右上角活动中心查看实时进度）…`);
        const varRes = await matrixApi("/api/remix/variants/generate", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            account_ids: selectedAccounts.map(a => a.id),
            source_path: uploadedFiles[0].path,
            headline: title.trim(),
            variant_policy: {
              enabled: true,
              speed_jitter_range: varSpeedJitter ? [1.01, 1.05] : [1.0, 1.0],
              color_jitter: Boolean(varColorJitter),
              auto_platform_aspect: Boolean(varAutoAspect),
              strip_metadata: true,
            },
            wait: true,
          }),
        });
        batch.account_media_overrides = varRes.account_media_map || {};
        batch.account_cover_overrides = varRes.account_cover_map || {};
        setVariantBusyMsg("");
      }

      if (!retry) {
        const key = Array.from(crypto.getRandomValues(new Uint8Array(24)), b => b.toString(16).padStart(2, "0")).join("");
        pendingBatch.current = { signature, key, body: JSON.stringify(batch) };
      }
      const res = await matrixApi("/api/matrix/publish-batch", {
        method: "POST",
        headers: { "Content-Type": "application/json", "Idempotency-Key": pendingBatch.current.key },
        body: pendingBatch.current.body,
      });
      pendingBatch.current = null;
      const kindLabel = saveAsDraft
        ? "本地草稿"
        : (publishAction === "draft" ? "平台草稿推送任务" : "跨账号发布任务");
      matrixToast(
        `${res.replayed ? "已复用原提交：" : "已成功创建 "}${res.created_count} 条${kindLabel}${res.skipped_count ? `（跳过 ${res.skipped_count} 个不满足条件的账号）` : ""}`,
        "ok",
        6000
      );
      if (res.skipped?.length) {
        matrixToast(res.skipped.slice(0, 3).map(item => `#${item.account_id} 跳过：${item.reason}`).join("；"), "err", 9000);
      }
      if (Array.isArray(res.warnings) && res.warnings.length > 0) {
        matrixToast(`风控提示：${res.warnings.join("；")}`, "err", 9000);
      }
      setTitle("");
      setDesc("");
      setTopics("");
      setOverrides({});
      setScheduledAt("");
      setUploadedFiles([]);
      setLocalVideoFile(null);
      clearCover();
      setSourceMeta({ source_platform: "", source_content_id: null });
      if (typeof window.refreshPublish === "function") window.refreshPublish();
      window.CreatorHubWorkbench?.showSection?.("publish", "records");
    } catch (err) {
      if ([400, 404, 410, 413, 422].includes(err.status)) pendingBatch.current = null;
      matrixToast((pendingBatch.current ? "提交结果待确认，请核对发布记录或原样重试：" : "矩阵群发提交失败：") + err.message, "err");
    } finally {
      submitLock.current = false;
      setVariantBusyMsg("");
      setSubmitting(false);
    }
  };

  return (
    <form className="mx-pub-wrap" onSubmit={submitBatch} aria-busy={submitting} inert={submitting || undefined}>
      <div className="mx-sec-head">
        <div>
          <h3><Icon name="send" />{ctx.globalMode ? "跨平台 / 多账号矩阵错峰群发" : `${pfName} · 同平台多账号错峰群发`}</h3>
          <p className="mut" style={{ margin: "4px 0 0", fontSize: "12.5px" }}>
            {ctx.globalMode
              ? "一次上传素材与主文案，按「跨平台矩阵组」一键勾选多号，自动适配各平台标题上限并按设定间隔错峰入队。"
              : `一次上传素材与主文案，勾选多个 ${pfName} 账号按设定间隔错峰入队。`}
          </p>
        </div>
      </div>

      {/* Account Matrix Picker */}
      <div className="mx-pub-step">
        <div className="mx-pub-step-head">
          <b>
            {ctx.globalMode
              ? `1. 选择分发目标账号（已选 ${selectedAccounts.length} 个账号，跨 ${selectedPlatforms.length} 个平台）`
              : `1. 选择 ${pfName} 发布账号（已选 ${selectedAccounts.length} 个账号）`}
          </b>
          <div className="mx-pub-quick-picks">
            <button type="button" className="ghost sm" onClick={selectAllPublishRoles}>一键勾选创作主号</button>
            {scopedGroups.map(g => (
              <button key={g.name} type="button" className="ghost sm" onClick={() => selectByGroup(g.name)}>
                <Icon name="folder" /><span>{g.name}</span>
              </button>
            ))}
            {selectedAccounts.length > 0 && (
              <button type="button" className="ghost sm" onClick={() => setSelectedAccIds(new Set())}>清空</button>
            )}
          </div>
        </div>



        <div className="mx-pub-acc-grid">
          {scopedAccounts.length === 0 ? (
            <div className="mx-empty-compact">
              {ctx.globalMode
                ? "暂无已接入账号，请先前往「账号矩阵」扫码添加账号。"
                : `暂无已接入的 ${pfName} 账号，请先前往「账号矩阵」添加账号。`}
            </div>
          ) : (
            scopedAccounts.map(acc => {
              const pf = PF_MAP[acc.platform] || { short: acc.platform, color: "#64748b" };
              const checked = selectedAccIds.has(acc.id);
              // A selected account must remain removable after a media or login change.
              const disabled = !checked && !selectable(acc);
              return (
                <label
                  key={acc.id}
                  className={`mx-pub-acc-item ${checked ? "checked" : ""} ${disabled ? "disabled" : ""}`}
                  title={disabled ? "仅采集账号、登录失效、缺少授权或不支持该素材类型" : acc.display_name}
                >
                  <input
                    type="checkbox"
                    disabled={disabled}
                    checked={checked}
                    onChange={() => toggleAcc(acc.id)}
                  />
                  <span className="mx-mini-pf inline" style={{ "--pf-c": pf.color }}>{pf.short}</span>
                  <span className="mx-pub-acc-name">{acc.display_name}</span>
                  {acc.group_name && <small className="mut">({acc.group_name})</small>}
                  <span className={`mx-role-dot role-${acc.account_role}`} title={ROLE_META[acc.account_role]?.label} />
                </label>
              );
            })
          )}
        </div>
      </div>

      {/* Media & Master Copy */}
      <div className="mx-pub-columns">
        <div className="stack">
          <div className="form-grid">
            <div className="form-field">
              <label>素材载体类型</label>
              <SelectBox
                full
                value={mediaType}
                disabled={locked}
                onChange={val => {
                  if (val !== mediaType && (!uploadedFiles.length || window.confirm("切换素材类型将清空当前选择，原文件会保留。"))) changeMedia([], val);
                }}
                ariaLabel="素材载体类型"
                options={videoOnlyPlatform ? [
                  { value: "video", label: `视频（${pfName} 仅支持视频）`, icon: "film" },
                ] : [
                  { value: "video", label: ctx.globalMode ? "短视频（单视频全平台通用）" : "视频", icon: "film" },
                  { value: "images", label: ctx.globalMode ? "图文 / 图集（多图轮播，TikTok / YouTube 除外）" : "图文 / 图集（多图轮播）", icon: "image" },
                ]}
              />
            </div>
            <div className="form-field">
              <small className="mut">可直接复用已下载素材。所选文件仅用于本次编辑，替换不会修改原件。</small>
            </div>
          </div>

          <PublishMedia files={uploadedFiles} cover={coverFile} onFiles={changeMedia} onCover={updateCover}
            mediaType={mediaType} platform={ctx.globalMode ? "" : ctx.platform} videoOnly={videoOnlyPlatform}
            allowCarousel={ctx.globalMode ? selectedPlatforms.length === 1 && selectedPlatforms[0] === "instagram" : ctx.platform === "instagram"}
            disabled={locked} onUploading={setUploading} onLocalVideoFile={setLocalVideoFile} />

          {mediaType === "video" && (localVideoFile || uploadedFiles[0]?.path) && (
            <VideoCoverFramePicker
              videoFile={localVideoFile}
              videoPath={uploadedFiles[0]?.path || ""}
              videoName={uploadedFiles[0]?.name || localVideoFile?.name || ""}
              coverState={coverFile}
              onApplyFrameFile={applyExtractedFrameFile}
              onApplyServerFrame={applyServerExtractedFrame}
              onClearCover={clearCover}
            />
          )}

          <PublishFields step={batch} onEdit={changeFields} disabled={locked} idPrefix="mx-pub" />
          <PublishDelivery step={batch} onEdit={changeFields} disabled={locked} idPrefix="mx-pub" />

          {mediaType === "video" && (
            <div className={`rx-variant-card ${autoVariants ? "is-on" : ""}`}>
              <label className="rx-variant-head">
                <input
                  type="checkbox"
                  checked={autoVariants}
                  onChange={e => setAutoVariants(e.target.checked)}
                />
                <div>
                  <b>按账号自动派生独立变体（防重 + 跨平台画幅自动适配）</b>
                  <p className="mut">
                    开启后，提交前会为每个勾选账号生成不同 MD5、微变速、微裁切且清除元数据的专属 MP4；横屏源视频发往抖音/TikTok/小红书时自动转 9:16 或 3:4 模糊质感卡。
                  </p>
                </div>
              </label>
              {autoVariants && (
                <div className="rx-variant-opts">
                  <label className="mx-inline-check">
                    <input type="checkbox" checked={varAutoAspect} onChange={e => setVarAutoAspect(e.target.checked)} />
                    <span>按目标平台自动适配画幅（9:16 / 3:4 / 原画幅）</span>
                  </label>
                  <label className="mx-inline-check">
                    <input type="checkbox" checked={varSpeedJitter} onChange={e => setVarSpeedJitter(e.target.checked)} />
                    <span>变速微扰（1.01x ~ 1.05x）</span>
                  </label>
                  <label className="mx-inline-check">
                    <input type="checkbox" checked={varColorJitter} onChange={e => setVarColorJitter(e.target.checked)} />
                    <span>色彩与对比度微扰</span>
                  </label>
                </div>
              )}
              {variantBusyMsg && (
                <div className="rx-variant-busy" role="status">
                  <Icon name="sparkles" />
                  <span>{variantBusyMsg}</span>
                </div>
              )}
            </div>
          )}
        </div>

        <aside className="mx-pub-side">
          {!selectedPlatforms.length ? <>
            <h4>各平台实际文案</h4>
            <small className="mut">先在上方勾选账号，再按平台调整标题、正文、话题与可见范围。</small>
          </> : <PlatformCopy step={batch} targets={targets} choices={visibilityOptions} edited={overrides}
            onEdit={setOverrides} disabled={locked}
            renderExtra={(pf, ov) => pf === "shipinhao" && <ChannelOptions ch={ov.channels_options || {}}
              updateChannelsOpt={updateChannelsOpt} mediaType={mediaType} />} />}
        </aside>
      </div>
      <PublishPreflight check={check} disabled={locked}>
        {autoVariants && mediaType === "video" && !saveAsDraft && <small>预检使用原视频，生成后的文件将在入队前再次校验。</small>}
        <div className="pub-check-actions">
          {!saveAsDraft && <label>
            <input type="checkbox" disabled={!check.ready || locked} checked={!!check.data && reviewed === check.data}
              onChange={e => setReviewed(e.target.checked ? check.data : null)} />
            我已核对账号、文案、可见范围与排期
          </label>}
          <button type="submit" disabled={!canSubmit}>
            <Icon name={saveAsDraft ? "edit" : "send"} />
            {submitting ? "正在提交…" : actionLabel + " (" + selectedAccounts.length + " 个账号)"}
          </button>
        </div>
      </PublishPreflight>
    </form>
  );
}

function ChannelOptions({ ch, updateChannelsOpt, mediaType }) {
  const chLinkType = ch.link_type || "none";
  const chPolicy = ch.mount_strict === false ? "lenient" : (ch.fallback_draft_on_mount_fail ? "fallback_draft" : "strict");
  return (
    <div className="mx-sh-opts">
      <div className="mx-sh-opts-grid">
        <div>
          <label>添加到合集（按名匹配）</label>
          <input
            value={ch.collection_name || ""}
            maxLength={60}
            onChange={e => updateChannelsOpt({ collection_name: e.target.value })}
            placeholder="各号同名合集（可选）"
          />
        </div>
        <div>
          <label>链接挂载（互斥）</label>
          <select
            value={chLinkType}
            onChange={e => updateChannelsOpt({
              link_type: e.target.value,
              ...(e.target.value === "none" ? { link_target: "", link_miniapp_name: "" } : {}),
            })}
          >
            <option value="none">不挂载链接</option>
            <option value="native_drama">视频号剧集</option>
            <option value="mini_drama">小程序短剧</option>
            <option value="miniapp">小程序</option>
            <option value="finder_drama">付费合集·剧集</option>
            <option value="course">付费合集·课程</option>
            <option value="mp_article">公众号文章</option>
            <option value="red_envelope">红包封面</option>
          </select>
        </div>
      </div>
      {chLinkType !== "none" && (
        <div>
          <label>
            {chLinkType === "mp_article"
              ? "公众号文章链接"
              : chLinkType === "red_envelope"
                ? "红包封面链接"
                : chLinkType === "miniapp"
                  ? "小程序服务名称 / 路径 / 备注"
                  : "剧集 / 短剧 / 合集精确名称"}
          </label>
          <input
            value={ch.link_target || ""}
            maxLength={500}
            onChange={e => updateChannelsOpt({ link_target: e.target.value })}
            placeholder={chLinkType === "mp_article"
              ? "https://mp.weixin.qq.com/s/..."
              : chLinkType === "miniapp"
                ? "输入小程序服务名、路径或备注"
                : "输入精确全名，避免同名误挂"}
          />
        </div>
      )}
      {chLinkType === "miniapp" && (
        <div>
          <label>绑定小程序名称（可选）</label>
          <input
            value={ch.link_miniapp_name || ""}
            maxLength={80}
            onChange={e => updateChannelsOpt({ link_miniapp_name: e.target.value })}
            placeholder="多小程序时辅助精准定位"
          />
        </div>
      )}
      <div className="mx-sh-opts-grid">
        <div>
          <label>参与活动（可选）</label>
          <input
            value={ch.activity_name || ""}
            maxLength={80}
            onChange={e => updateChannelsOpt({ activity_name: e.target.value })}
            placeholder="留空不参与"
          />
        </div>
        <div>
          <label>挂载失败策略</label>
          <select
            value={chPolicy}
            onChange={e => updateChannelsOpt({
              mount_strict: e.target.value !== "lenient",
              fallback_draft_on_mount_fail: e.target.value === "fallback_draft",
            })}
          >
            <option value="strict">严格拦截（推荐）</option>
            <option value="fallback_draft">失败转存草稿</option>
            <option value="lenient">宽松继续发表</option>
          </select>
        </div>
      </div>
      {mediaType === "video" && (
        <div className="mx-sh-opts-grid">
          <div>
            <label>视频标注</label>
            <select
              value={ch.mark_tag || ""}
              onChange={e => updateChannelsOpt({ mark_tag: e.target.value })}
            >
              <option value="">默认不设置</option>
              <option value="无需标注">无需标注</option>
              <option value="含AI生成内容">含AI生成内容</option>
              <option value="内容为虚构剧情，仅供娱乐">虚构剧情</option>
              <option value="个人观点，仅供参考">个人观点</option>
              <option value="内容包含营销广告">营销广告</option>
            </select>
          </div>
          <div>
            <label>声明原创</label>
            <select
              value={ch.declare_original ? "1" : "0"}
              onChange={e => updateChannelsOpt({ declare_original: e.target.value === "1" })}
            >
              <option value="0">不声明</option>
              <option value="1">勾选原创</option>
            </select>
          </div>
        </div>
      )}
    </div>
  );
}
