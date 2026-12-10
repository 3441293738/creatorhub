import React, { useState, useEffect, useLayoutEffect, useCallback, useRef, useMemo } from "react";
import { createPortal } from "react-dom";
import { Icon, SelectBox } from "../ui/primitives";
import { selectionMarker } from "../ui/motion";
import {
  PLATFORMS,
  PF_MAP,
  matrixApi,
  matrixToast,
  fmtCount,
  fmtShortTime,
  safeThumb,
  platformExternalWorkUrl,
} from "./constants";

const SOURCE_TABS = [
  { key: "all", label: "全部内容" },
  { key: "monitor", label: "主页作品监控" },
  { key: "collection", label: "关键词采集" },
  { key: "own", label: "自有已发" },
  { key: "share", label: "链接下载" },
  { key: "local", label: "本地提取" },
  { key: "remix", label: "二创成品" },
];

const FALLBACK_PRESETS = [
  { id: "raw_verbatim", name: "纯原文逐字稿（不改写）" },
  { id: "clean_copy", name: "口播精校纯文案" },
  { id: "viral_breakdown", name: "爆款结构拆解" },
  { id: "storyboard_script", name: "分镜逐字脚本表" },
  { id: "cross_platform_rewrite", name: "跨平台二创改写" },
];

const ACTIVE_TR_STATES = new Set(["queued", "preparing", "transcribing", "analyzing"]);

const EXTRACT_SOURCE_LABELS = {
  subtitle_native: "原生字幕 · 0成本",
  douyin_open_cli: "抖音官方 CLI · 直取文案",
  asr_api: "ASR 语音转写",
  multimodal_llm: "多模态音频直出",
  ocr_vlm: "视觉画面提取",
  metadata_only: "原作品文案",
};

const ASR_MODE_LABELS = {
  subtitle_only: "仅字幕 / 视觉（未启用语音 ASR）",
  openai_whisper: "ASR 语音转写",
  multimodal_llm: "多模态音频直出",
};

const UPLOAD_VIDEO_EXTS = new Set([".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi", ".flv", ".ts"]);
const UPLOAD_AUDIO_EXTS = new Set([".mp3", ".m4a", ".wav", ".aac", ".ogg", ".flac", ".opus"]);
const UPLOAD_IMAGE_EXTS = new Set([".jpg", ".jpeg", ".png", ".webp", ".bmp"]);

function getFileExt(name) {
  const s = String(name || "").toLowerCase();
  const idx = s.lastIndexOf(".");
  return idx >= 0 ? s.slice(idx) : "";
}

function isCoverFileName(name) {
  const low = String(name || "").toLowerCase();
  const base = low.split(/[\\/]/).pop() || low;
  return base.includes(".cover.") || /(?:^|[._-])cover\.[a-z0-9]{2,5}$/i.test(base);
}

function classifyUploadFiles(files) {
  const mediaFiles = [];
  const imageFiles = [];
  const skippedFiles = [];
  (files || []).forEach(f => {
    const name = f?.name || "";
    const ext = getFileExt(name);
    if (!ext || isCoverFileName(name)) {
      skippedFiles.push(name || "未知文件");
      return;
    }
    if (UPLOAD_VIDEO_EXTS.has(ext) || UPLOAD_AUDIO_EXTS.has(ext)) {
      mediaFiles.push(f);
    } else if (UPLOAD_IMAGE_EXTS.has(ext)) {
      imageFiles.push(f);
    } else {
      skippedFiles.push(name);
    }
  });
  const effectiveFiles = mediaFiles.length > 0 ? mediaFiles : imageFiles;
  const skippedTotal = skippedFiles.length + (mediaFiles.length > 0 ? imageFiles.length : 0);
  return {
    mediaFiles,
    imageFiles,
    skippedFiles,
    effectiveFiles,
    skippedTotal,
    mode: mediaFiles.length > 0 ? "av" : (imageFiles.length > 0 ? "images" : "empty"),
  };
}

function fmtClock(sec) {
  const s = Math.max(0, Math.floor(Number(sec || 0)));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  const h = Math.floor(m / 60);
  const pad = n => String(n).padStart(2, "0");
  return h > 0 ? `${pad(h)}:${pad(m % 60)}:${pad(rem)}` : `${pad(m)}:${pad(rem)}`;
}

function parseStartSecondsFromRange(raw) {
  const m = String(raw || "").match(/(?:(\d{1,2}):)?(\d{1,2}):(\d{2})/);
  if (!m) return null;
  const h = m[1] ? Number(m[1]) : 0;
  return h * 3600 + Number(m[2]) * 60 + Number(m[3]);
}

export function MediaHubGallery({ ctx }) {
  const bridge = window.CreatorHubBridge;
  const [sourceKind, setSourceKind] = useState("all");
  const [pfFilter, setPfFilter] = useState("auto");
  const [mediaType, setMediaType] = useState("");
  const [localOnly, setLocalOnly] = useState(false);
  const [transcriptOnly, setTranscriptOnly] = useState(false);
  const [minLikes, setMinLikes] = useState("");
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState("latest");
  const [layout, setLayout] = useState("grid"); // grid | table
  const [page, setPage] = useState(1);
  const viewSegRef = useRef(null);
  const studioTabsRef = useRef(null);
  useLayoutEffect(() => selectionMarker(viewSegRef.current, "button.active"), []);

  const [data, setData] = useState({ items: [], total: 0, page: 1, pages: 1, source_counts: {} });
  const [loading, setLoading] = useState(true);
  const [selected, setSelected] = useState(() => {
    const p = window.__chMediaPreset || null;
    window.__chMediaPreset = null;
    return p;
  });
  const [lastViewedUid, setLastViewedUid] = useState(() => selected?.uid || "");
  const [checkedMap, setCheckedMap] = useState(() => new Map()); // uid -> { source_kind, source_id, transcript_id }
  const [detail, setDetail] = useState(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [slideIdx, setSlideIdx] = useState(0);
  const [captionExpanded, setCaptionExpanded] = useState(false);
  useLayoutEffect(() => {
    if (!detail) return undefined;
    return selectionMarker(studioTabsRef.current, "button.active", "line");
  }, [Boolean(detail)]);

  // Transcript & AI Breakdown state
  const [presets, setPresets] = useState(FALLBACK_PRESETS);
  const [presetId, setPresetId] = useState("clean_copy");
  const [transcript, setTranscript] = useState(null);
  const [trTab, setTrTab] = useState("polished"); // polished | segments | breakdown | comments
  const [editedPolished, setEditedPolished] = useState("");
  const [polishedDirty, setPolishedDirty] = useState(false);
  const [savingPolished, setSavingPolished] = useState(false);
  const [extractBusy, setExtractBusy] = useState(false);
  const [extraInstruction, setExtraInstruction] = useState("");
  const [showPromptBox, setShowPromptBox] = useState(false);
  const [showDiagBox, setShowDiagBox] = useState(false);
  const [liveProgress, setLiveProgress] = useState(null);
  const [videoTime, setVideoTime] = useState(0);

  // Local Upload Modal state
  const [uploadModalOpen, setUploadModalOpen] = useState(false);
  const [uploadFiles, setUploadFiles] = useState([]);
  const [uploadTitle, setUploadTitle] = useState("");
  const [uploadPreset, setUploadPreset] = useState("clean_copy");
  const [uploadBusy, setUploadBusy] = useState(false);
  const [exportingXlsx, setExportingXlsx] = useState(false);
  const [l1Busy, setL1Busy] = useState(false);
  const [l1Region, setL1Region] = useState(ctx.region === "en" ? "en" : "cn");
  const [l1Receipt, setL1Receipt] = useState("");
  useEffect(() => { if (ctx.region && ctx.region !== "all") setL1Region(ctx.region); }, [ctx.region]);

  // Delete Confirmation Modal state
  const [deleteModal, setDeleteModal] = useState(null); // { items: [{source_kind, id, desc, uid}], fromStudio?: boolean }
  const [deleteWithFiles, setDeleteWithFiles] = useState(true);
  const [deleteBusy, setDeleteBusy] = useState(false);

  // Quick Inline Setup Modal state (免跳走极速配置向导)
  const [trMeta, setTrMeta] = useState(null);
  const [quickSetupOpen, setQuickSetupOpen] = useState(false);
  const [qsScene, setQsScene] = useState("no_asr"); // no_asr | siliconflow | local | groq
  const [qsSfKey, setQsSfKey] = useState("");
  const [qsLocalBase, setQsLocalBase] = useState("http://127.0.0.1:8000/v1");
  const [qsGroqKey, setQsGroqKey] = useState("");
  const [qsChannelId, setQsChannelId] = useState("");
  const [qsModelOverride, setQsModelOverride] = useState("");
  const [qsLlmEnabled, setQsLlmEnabled] = useState(true);
  const [qsProxyMode, setQsProxyMode] = useState("direct");
  const [qsSaving, setQsSaving] = useState(false);
  const [qsTesting, setQsTesting] = useState(false);
  const [qsTestMsg, setQsTestMsg] = useState(null);

  const videoRef = useRef(null);
  const autoExtractRef = useRef(null);
  const folderInputRef = useRef(null);

  const pfName = PF_MAP[ctx.platform]?.name || ctx.platform || "当前平台";
  const effectivePf = ctx.globalMode ? (pfFilter === "auto" ? "all" : pfFilter) : ctx.platform;
  const scopeKeyRef = useRef(`${ctx.globalMode ? "all" : ctx.platform}`);

  // Load presets & channel metadata from transcript settings
  const loadTranscriptMeta = useCallback(async () => {
    try {
      const s = await matrixApi("/api/transcripts/settings");
      setTrMeta(s);
      if (Array.isArray(s.presets) && s.presets.length) {
        setPresets(s.presets.map(p => ({ id: p.id, name: p.name })));
      }
      if (s.default_preset_id) {
        setPresetId(prev => prev || s.default_preset_id);
        setUploadPreset(s.default_preset_id);
      }
    } catch (_) {}
  }, []);

  useEffect(() => {
    loadTranscriptMeta();
    const onSettingsUpdated = () => loadTranscriptMeta();
    window.addEventListener("creatorhub:transcript-settings:updated", onSettingsUpdated);
    return () => window.removeEventListener("creatorhub:transcript-settings:updated", onSettingsUpdated);
  }, [loadTranscriptMeta]);

  useEffect(() => {
    const nextScope = `${ctx.globalMode ? "all" : ctx.platform}`;
    setPfFilter("auto");
    setPage(1);
    if (scopeKeyRef.current !== nextScope) {
      scopeKeyRef.current = nextScope;
      setSelected(null);
      setLastViewedUid("");
      setDetail(null);
      setTranscript(null);
      setCheckedMap(new Map());
    }
  }, [ctx.platform, ctx.globalMode]);

  const loadList = useCallback(async ({ silent = false } = {}) => {
    if (!silent) setLoading(true);
    try {
      const params = new URLSearchParams({
        platform: effectivePf,
        source_kind: sourceKind,
        sort,
        page: String(page),
        page_size: "24",
      });
      if (mediaType) params.set("media_type", mediaType);
      if (localOnly) params.set("local_only", "true");
      if (transcriptOnly) params.set("transcript_only", "true");
      if (Number(minLikes) > 0) params.set("min_likes", String(Math.floor(Number(minLikes))));
      if (query.trim()) params.set("q", query.trim());
      const res = await matrixApi(`/api/matrix/media-hub?${params.toString()}`);
      setData(res);
    } catch (e) {
      if (!silent) matrixToast("加载汇总预览库失败：" + e.message, "err");
    } finally {
      if (!silent) setLoading(false);
    }
  }, [effectivePf, sourceKind, mediaType, localOnly, transcriptOnly, minLikes, query, sort, page]);

  useEffect(() => {
    if (ctx.tab === "media-hub") loadList();
  }, [loadList, ctx.tab]);

  const syncTranscriptState = useCallback(tr => {
    setTranscript(tr || null);
    if (tr) {
      setEditedPolished(tr.polished_text || tr.raw_transcript || "");
      setPolishedDirty(false);
      if (tr.analysis_preset) setPresetId(tr.analysis_preset);
      if (tr.analysis_preset === "viral_breakdown" || tr.analysis_preset === "storyboard_script") {
        setTrTab(prev => (prev === "polished" && tr.structured && (tr.structured.hook || tr.structured.storyboard?.length) ? "breakdown" : prev));
      }
    } else {
      setEditedPolished("");
      setPolishedDirty(false);
    }
  }, []);

  const refreshSelectedTranscript = useCallback(async (sk, sid) => {
    if (!sk || !sid) return;
    try {
      const res = await matrixApi(`/api/transcripts?source_kind=${encodeURIComponent(sk)}&source_id=${encodeURIComponent(sid)}&page_size=1`);
      if (res?.latest) {
        syncTranscriptState(res.latest);
        setData(prev => ({
          ...prev,
          items: (prev.items || []).map(it =>
            it.source_kind === sk && Number(it.id) === Number(sid)
              ? {
                ...it,
                transcript_id: res.latest.id,
                transcript_status: res.latest.status,
                transcript_preset: res.latest.analysis_preset,
                transcript_error: res.latest.error || "",
                transcript_source: res.latest.extract_source || "",
              }
              : it
          ),
        }));
      }
    } catch (_) {}
  }, [syncTranscriptState]);

  useEffect(() => {
    const onRefresh = () => { if (ctx.tab === "media-hub") loadList({ silent: true }); };
    const onSelect = e => {
      if (e.detail?.source_kind && e.detail?.id) {
        setSourceKind("all");
        if (ctx.globalMode) setPfFilter("all");
        const target = {
          uid: `${e.detail.source_kind}:${e.detail.id}`,
          source_kind: e.detail.source_kind,
          id: Number(e.detail.id),
          keepSelection: true,
        };
        if (e.detail.autoExtract) {
          autoExtractRef.current = {
            uid: target.uid,
            preset_id: e.detail.preset_id || "",
          };
        }
        setLastViewedUid(target.uid);
        setSelected(target);
      }
    };
    const onTrEvent = e => {
      const payload = e.detail || {};
      if (!payload.source_kind || !payload.source_id) return;
      setData(prev => ({
        ...prev,
        items: (prev.items || []).map(it =>
          it.source_kind === payload.source_kind && Number(it.id) === Number(payload.source_id)
            ? {
              ...it,
              transcript_id: payload.id,
              transcript_status: payload.status,
              transcript_preset: payload.analysis_preset,
              transcript_error: payload.error || "",
              transcript_source: payload.extract_source || it.transcript_source || "",
            }
            : it
        ),
      }));
      if (selected?.source_kind === payload.source_kind && Number(selected?.id) === Number(payload.source_id)) {
        refreshSelectedTranscript(payload.source_kind, payload.source_id);
      }
    };
    const onProg = e => {
      const task = e.detail?.task;
      if (!task) return;
      if (task.category === "transcript" && selected?.source_kind === task.extra?.source_kind && Number(selected?.id) === Number(task.extra?.source_id)) {
        if (["queued", "running"].includes(task.status)) {
          setLiveProgress(task);
        } else {
          setLiveProgress(null);
          refreshSelectedTranscript(selected.source_kind, selected.id);
        }
      } else if (task.category === "transcript_batch" && ["completed", "failed", "canceled"].includes(task.status)) {
        if (ctx.tab === "media-hub") loadList({ silent: true });
      }
    };

    const onRemixDone = e => {
      if (e.detail?.status === "completed" && ctx.tab === "media-hub") {
        loadList({ silent: true });
      }
    };

    window.addEventListener("creatorhub:matrix:refresh", onRefresh);
    window.addEventListener("creatorhub:media-select", onSelect);
    window.addEventListener("creatorhub:sse:transcript_updated", onTrEvent);
    window.addEventListener("creatorhub:sse:remix_updated", onRemixDone);
    window.addEventListener("creatorhub:progress:update", onProg);
    return () => {
      window.removeEventListener("creatorhub:matrix:refresh", onRefresh);
      window.removeEventListener("creatorhub:media-select", onSelect);
      window.removeEventListener("creatorhub:sse:transcript_updated", onTrEvent);
      window.removeEventListener("creatorhub:sse:remix_updated", onRemixDone);
      window.removeEventListener("creatorhub:progress:update", onProg);
    };
  }, [loadList, ctx.tab, ctx.globalMode, selected?.source_kind, selected?.id, refreshSelectedTranscript]);

  const studioOpen = Boolean(selected && ctx.tab === "media-hub");

  const openItem = useCallback(item => {
    if (!item) return;
    setLastViewedUid(item.uid);
    setSelected({ uid: item.uid, source_kind: item.source_kind, id: item.id });
  }, []);

  const closeStudio = useCallback(() => {
    setSelected(null);
    setDetail(null);
    setTranscript(null);
    setShowPromptBox(false);
    setShowDiagBox(false);
    setCaptionExpanded(false);
  }, []);

  // Load Studio Workbench Detail whenever selected item changes
  useEffect(() => {
    if (!selected?.source_kind || !selected?.id || ctx.tab !== "media-hub") return;
    let alive = true;
    setDetailLoading(true);
    setSlideIdx(0);
    setVideoTime(0);
    setCaptionExpanded(false);
    setShowDiagBox(false);
    setLiveProgress(null);
    matrixApi(`/api/matrix/media-hub/detail?source_kind=${encodeURIComponent(selected.source_kind)}&id=${encodeURIComponent(selected.id)}`)
      .then(res => {
        if (!alive) return;
        setDetail(res);
        syncTranscriptState(res.transcript || null);
        if (res.transcript?.id && ACTIVE_TR_STATES.has(res.transcript.status)) {
          const live = window.CreatorHubProgress?.getTask?.(`transcript:${res.transcript.id}`);
          if (live) setLiveProgress(live);
        }
        // Handle cross-page auto-extract trigger
        if (autoExtractRef.current && autoExtractRef.current.uid === `${res.source_kind}:${res.id}`) {
          const reqPreset = autoExtractRef.current.preset_id || "";
          autoExtractRef.current = null;
          if (!res.transcript || res.transcript.status === "failed" || res.transcript.status === "canceled") {
            triggerExtract(res.source_kind, res.id, { overridePreset: reqPreset });
          }
        }
      })
      .catch(() => {
        if (alive) {
          setDetail(null);
          setTranscript(null);
        }
      })
      .finally(() => { if (alive) setDetailLoading(false); });
    return () => { alive = false; };
  }, [selected?.uid, selected?.source_kind, selected?.id, ctx.tab]);

  // Lock background page scroll while Studio Workbench modal is open
  useEffect(() => {
    if (!studioOpen) return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => { document.body.style.overflow = prevOverflow; };
  }, [studioOpen]);

  // Keyboard shortcuts inside Studio Workbench: Esc close, ←/→ or K/J step prev/next
  useEffect(() => {
    if (!studioOpen || quickSetupOpen || uploadModalOpen || Boolean(deleteModal)) return;
    const onKey = e => {
      if (e.key === "Escape") {
        if (document.querySelector(".mx-select-menu")) return;
        e.preventDefault();
        closeStudio();
        return;
      }
      if (e.target.matches("input,textarea,select,[contenteditable='true']")) return;
      const list = data.items || [];
      if (!list.length) return;
      const idx = list.findIndex(x => x.uid === selected?.uid);
      if (idx < 0) return;
      if (e.key === "j" || e.key === "J" || e.key === "ArrowRight") {
        if (idx < list.length - 1) {
          e.preventDefault();
          openItem(list[idx + 1]);
        }
      } else if (e.key === "k" || e.key === "K" || e.key === "ArrowLeft") {
        if (idx > 0) {
          e.preventDefault();
          openItem(list[idx - 1]);
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [studioOpen, quickSetupOpen, uploadModalOpen, deleteModal, data.items, selected?.uid, openItem, closeStudio]);

  const triggerExtract = async (sk, sid, { forceAsr = false, overridePreset = "" } = {}) => {
    if (!sk || !sid) return;
    setExtractBusy(true);
    try {
      const chosenPreset = overridePreset || presetId || "clean_copy";
      const res = await matrixApi("/api/transcripts/extract", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source_kind: sk,
          source_id: Number(sid),
          preset_id: chosenPreset,
          custom_instruction: extraInstruction.trim(),
          force_asr: Boolean(forceAsr),
        }),
      });
      if (res.transcript) {
        syncTranscriptState(res.transcript);
      }
      matrixToast(
        res.already_running
          ? "该作品正在提取文案中，请稍候"
          : (res.reused_transcript ? "已复用本地转写缓存，正在执行 AI 拆解…" : "已开始提取文案与 AI 拆解"),
        "info",
        3000
      );
    } catch (e) {
      matrixToast("发起文案提取失败：" + e.message, "err", 6500);
    } finally {
      setExtractBusy(false);
    }
  };

  const triggerReanalyze = async (overridePreset = "") => {
    if (!transcript?.id) return;
    const targetPreset = overridePreset || presetId || "clean_copy";
    if (overridePreset) setPresetId(overridePreset);
    setExtractBusy(true);
    try {
      const res = await matrixApi(`/api/transcripts/${transcript.id}/reanalyze`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          preset_id: targetPreset,
          custom_instruction: extraInstruction.trim(),
        }),
      });
      if (res.transcript) syncTranscriptState(res.transcript);
      matrixToast("已复用转写文本，正在按所选预设重新 AI 拆解（0 语音成本）", "info", 3200);
    } catch (e) {
      matrixToast("重新解析失败：" + e.message, "err", 6000);
    } finally {
      setExtractBusy(false);
    }
  };

  const cancelRunningTranscript = async () => {
    if (!transcript?.id) return;
    try {
      const res = await matrixApi(`/api/transcripts/${transcript.id}/cancel`, { method: "POST" });
      if (res.transcript) syncTranscriptState(res.transcript);
      setLiveProgress(null);
      matrixToast("已取消本次文案提取", "info");
    } catch (e) {
      matrixToast("取消失败：" + e.message, "err");
    }
  };

  const saveEditedPolished = async () => {
    if (!transcript?.id) return;
    setSavingPolished(true);
    try {
      const updated = await matrixApi(`/api/transcripts/${transcript.id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ polished_text: editedPolished }),
      });
      syncTranscriptState(updated);
      matrixToast("精校文案已保存（已同步更新本地 .transcript.md）", "ok");
    } catch (e) {
      matrixToast("保存失败：" + e.message, "err");
    } finally {
      setSavingPolished(false);
    }
  };

  const seekVideoTo = sec => {
    const v = videoRef.current;
    if (!v || !Number.isFinite(Number(sec))) {
      matrixToast("当前预览不是可跳转的时间轴音视频", "info", 2200);
      return;
    }
    try {
      v.currentTime = Math.max(0, Number(sec));
      v.play?.().catch(() => {});
    } catch (_) {}
  };

  const copyText = (text, okLabel = "已复制到剪贴板") => {
    if (!text) return;
    if (typeof window.copyTextValue === "function") {
      window.copyTextValue(text, okLabel);
    } else {
      navigator.clipboard?.writeText(text);
      matrixToast(okLabel, "ok");
    }
  };

  const exportSingleFormat = fmt => {
    if (!transcript?.id) return;
    const a = document.createElement("a");
    a.href = `/api/transcripts/${transcript.id}/export?format=${encodeURIComponent(fmt)}`;
    a.download = "";
    document.body.appendChild(a);
    a.click();
    a.remove();
  };

  const revealLocal = async () => {
    if (!detail) return;
    try {
      await matrixApi("/api/matrix/media-hub/reveal", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CreatorHub-Local-Action": "reveal" },
        body: JSON.stringify({ source_kind: detail.source_kind, id: detail.id }),
      });
      matrixToast("已在系统文件夹中定位该文件", "ok");
    } catch (e) {
      matrixToast("打开本地目录失败：" + e.message, "err");
    }
  };

  const downloadCoverImage = async () => {
    if (!detail?.cover_url) return;
    const url = safeThumb(detail.cover_url);
    if (!url) return;
    const safeId = String(detail.aweme_id || detail.id || "cover").replace(/[^a-zA-Z0-9_-]/g, "_").slice(0, 48);
    try {
      const resp = await fetch(url, { credentials: "same-origin" });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const blob = await resp.blob();
      const ct = (resp.headers.get("content-type") || "").toLowerCase();
      const ext = ct.includes("png") ? "png" : (ct.includes("webp") ? "webp" : "jpg");
      const objUrl = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = objUrl;
      a.download = `${safeId}_cover.${ext}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(objUrl), 1500);
      matrixToast("作品封面图已开始下载", "ok");
    } catch (e) {
      if (/^https?:\/\//i.test(url)) {
        window.open(url, "_blank", "noopener,noreferrer");
        matrixToast("已在新标签页打开原封面图，可右键保存", "info");
      } else {
        matrixToast("下载封面失败：" + e.message, "err");
      }
    }
  };

  const requestDeleteItems = (rawItems, { fromStudio = false } = {}) => {
    const normalized = (rawItems || [])
      .filter(x => x && x.source_kind && x.id != null)
      .map(x => ({
        uid: x.uid || `${x.source_kind}:${x.id}`,
        source_kind: x.source_kind,
        id: Number(x.id),
        desc: String(x.desc || "").trim() || `${x.source_kind}#${x.id}`,
      }));
    if (!normalized.length) return;
    setDeleteWithFiles(true);
    setDeleteModal({ items: normalized, fromStudio });
  };

  const executeDeleteItems = async () => {
    if (!deleteModal?.items?.length || deleteBusy) return;
    setDeleteBusy(true);
    try {
      const payloadItems = deleteModal.items.map(x => ({
        source_kind: x.source_kind,
        id: Number(x.id),
      }));
      const res = await matrixApi("/api/matrix/media-hub/delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          items: payloadItems,
          with_files: Boolean(deleteWithFiles),
        }),
      });
      const delUids = new Set(deleteModal.items.map(x => x.uid));
      setCheckedMap(prev => {
        const next = new Map(prev);
        delUids.forEach(uid => next.delete(uid));
        return next;
      });
      if (selected && delUids.has(selected.uid)) {
        closeStudio();
      }
      setDeleteModal(null);
      await loadList({ silent: true });
      const delCnt = Number(res?.deleted || payloadItems.length);
      const filesCnt = Number(res?.files_removed || 0);
      matrixToast(
        filesCnt > 0
          ? `已删除 ${delCnt} 条素材，并清理 ${filesCnt} 个本地文件`
          : `已删除 ${delCnt} 条素材记录`,
        "ok",
        3600
      );
    } catch (e) {
      matrixToast("删除失败：" + e.message, "err", 5500);
    } finally {
      setDeleteBusy(false);
    }
  };

  const sendToMatrixPublish = (mode = "original") => {
    const rw = transcript?.structured?.rewrite || {};
    let pubTitle = "";
    let pubDesc = "";
    let pubTopics = "";

    if (mode === "rewrite" && (rw.title || rw.body)) {
      pubTitle = (rw.title || "").slice(0, 40);
      pubDesc = rw.body || editedPolished || "";
      pubTopics = Array.isArray(rw.topics) ? rw.topics.join(", ") : "";
    } else if (mode === "transcript" && (editedPolished || transcript?.polished_text || transcript?.raw_transcript)) {
      const bodyTxt = editedPolished || transcript.polished_text || transcript.raw_transcript || "";
      pubTitle = (rw.title || bodyTxt.split(/\r?\n/)[0] || detail?.desc || "").slice(0, 30);
      pubDesc = bodyTxt;
      pubTopics = Array.isArray(rw.topics) && rw.topics.length
        ? rw.topics.join(", ")
        : (Array.isArray(transcript?.structured?.keywords) ? transcript.structured.keywords.slice(0, 5).join(", ") : "");
    } else {
      if (!detail?.local_file_paths?.length) {
        matrixToast("请先下载该素材到本地，或先提取文案后再转入矩阵群发", "info");
        return;
      }
      pubTitle = (detail.desc || "").split(/\r?\n/)[0].slice(0, 30);
      pubDesc = detail.desc || "";
    }

    const preset = {
      media_type: detail?.media_type === "images" ? "images" : "video",
      media_paths: detail?.local_file_paths || [],
      title: pubTitle,
      desc: pubDesc,
      topics: pubTopics,
      source_platform: detail?.platform || "",
      source_content_id: detail?.source_kind === "monitor" ? detail.id : null,
    };
    window.__chPublishMediaPreset = preset;
    window.dispatchEvent(new CustomEvent("creatorhub:publish-preset", { detail: preset }));
    closeStudio();
    bridge?.navigate?.("publish", true);
    setTimeout(() => window.CreatorHubWorkbench?.showSection?.("publish", "matrix"), 0);
    matrixToast(
      ctx.globalMode
        ? "已将文案与素材带入「矩阵多号群发」编辑器"
        : `已将文案与素材带入「${pfName} 同平台多号群发」编辑器`,
      "ok"
    );
  };

  const sendToRemixStudio = () => {
    if (!detail?.local_file_paths?.length) {
      matrixToast("请先将该作品视频或图片下载到本地，再进入视频二创工坊", "info");
      return;
    }
    const rw = transcript?.structured?.rewrite || {};
    const preset = {
      source_kind: detail.source_kind,
      source_id: detail.id,
      local_paths: detail.local_file_paths || [],
      transcript_id: transcript?.id || null,
      platform: detail.platform || (ctx.globalMode ? "douyin" : ctx.platform),
      title: (rw.title || detail.desc || "").split(/\r?\n/)[0].slice(0, 64),
    };
    window.__chRemixPreset = preset;
    window.dispatchEvent(new CustomEvent("creatorhub:remix:preset", { detail: preset }));
    closeStudio();
    bridge?.navigate?.("remix-studio", true);
    matrixToast("已将素材与文案带入「视频二创工坊」", "ok");
  };

  const sendToReplicateWizard = () => {
    if (!detail) return;
    const refPayload = {
      source_kind: detail.source_kind,
      source_id: detail.id,
      transcript_id: transcript?.id || null,
      platform: detail.platform || (ctx.globalMode ? "douyin" : ctx.platform),
      title: (detail.desc || "").split(/\r?\n/)[0].slice(0, 68),
      desc: detail.desc || "",
      author_name: detail.author_name || "",
    };
    window.__chReplicatePreset = refPayload;
    window.dispatchEvent(new CustomEvent("creatorhub:remix:replicate", { detail: refPayload }));
    closeStudio();
    bridge?.navigate?.("remix-studio", true);
    matrixToast("已提取对标爆款样本并打开「爆款复刻向导」", "ok");
  };

  // Batch check helpers
  const toggleCheckItem = (item, e) => {
    if (e) e.stopPropagation();
    setCheckedMap(prev => {
      const next = new Map(prev);
      if (next.has(item.uid)) {
        next.delete(item.uid);
      } else {
        next.set(item.uid, {
          source_kind: item.source_kind,
          source_id: item.id,
          transcript_id: item.transcript_id || null,
        });
      }
      return next;
    });
  };

  const toggleCheckPage = () => {
    const list = data.items || [];
    if (!list.length) return;
    const allIn = list.every(it => checkedMap.has(it.uid));
    setCheckedMap(prev => {
      const next = new Map(prev);
      list.forEach(it => {
        if (allIn) next.delete(it.uid);
        else next.set(it.uid, { source_kind: it.source_kind, source_id: it.id, transcript_id: it.transcript_id || null });
      });
      return next;
    });
  };

  const submitBatchExtract = async () => {
    const items = [...checkedMap.values()];
    if (!items.length) return;
    try {
      const res = await matrixApi("/api/transcripts/batch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          items,
          preset_id: presetId || "clean_copy",
        }),
      });
      matrixToast(`已创建批量文案提取队列（共 ${res.batch?.total_count || items.length} 条），可在顶栏「活动中心」查看实时进度`, "ok", 5000);
      setCheckedMap(new Map());
    } catch (e) {
      matrixToast("创建批量提取失败：" + e.message, "err");
    }
  };

  const extractCheckedToSignals = async () => {
    const tableBySource = { monitor: "contentrecord", collection: "keywordcollectioncontent", share: "sharedownloadrecord" };
    const groups = {};
    [...checkedMap.values()].forEach(item => {
      if (tableBySource[item.source_kind]) {
        const table = tableBySource[item.source_kind];
        (groups[table] ||= []).push(Number(item.source_id));
      }
    });
    const skipped = checkedMap.size - Object.values(groups).reduce((sum, ids) => sum + ids.length, 0);
    if (!Object.keys(groups).length) {
      setL1Receipt("仅竞品监控、关键词采集与链接下载可提炼为 L1；原创、二创与本地提取内容请进入 L2 内容仓库。");
      return;
    }
    setL1Busy(true); setL1Receipt("");
    try {
      const totals = { created: 0, updated: 0, skipped_duplicate: 0, rejected_dlp: 0 };
      for (const [source_table, source_ids] of Object.entries(groups)) {
        const result = await matrixApi("/api/l1/signals/from-hub", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ source_table, source_ids, region: l1Region }),
        });
        for (const key of Object.keys(totals)) totals[key] += Number(result[key] || 0);
      }
      setL1Receipt(`已提炼：新增 ${totals.created} 条 L1，更新 ${totals.updated}，去重 ${totals.skipped_duplicate}，DLP 拦截 ${totals.rejected_dlp}${skipped ? `；${skipped} 条非竞品记录未混入` : ""}。`);
      matrixToast("竞品参考已提炼为 L1 情报，尚未自动立项或派发", "ok");
    } catch (e) {
      setL1Receipt(`提炼失败：${e.message}。未创建 L2 母资产，请重试。`);
    } finally { setL1Busy(false); }
  };

  const exportTranscriptsExcel = async ({ selectedOnly = false } = {}) => {
    setExportingXlsx(true);
    try {
      const ids = selectedOnly
        ? [...checkedMap.values()].map(x => x.transcript_id).filter(Boolean)
        : [];
      if (selectedOnly && !ids.length) {
        matrixToast("所选记录中尚无已完成提取的文案，请先执行提取", "info");
        return;
      }
      const resp = await fetch("/api/transcripts/export.xlsx", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ids,
          platform: effectivePf === "all" ? "" : effectivePf,
          source_kind: sourceKind === "all" ? "" : sourceKind,
          q: query.trim(),
        }),
      });
      if (!resp.ok) {
        const errBody = await resp.json().catch(() => ({}));
        throw new Error(errBody.detail || `导出失败 (${resp.status})`);
      }
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `creatorhub_transcripts_${new Date().toISOString().slice(0, 10)}.xlsx`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1500);
      matrixToast("文案提取总表 Excel 已导出", "ok");
    } catch (e) {
      matrixToast("导出 Excel 失败：" + e.message, "err");
    } finally {
      setExportingXlsx(false);
    }
  };

  const uploadPlan = useMemo(() => classifyUploadFiles(uploadFiles), [uploadFiles]);

  const submitLocalUploadExtract = async e => {
    e.preventDefault();
    if (!uploadFiles.length) {
      matrixToast("请先选择本地视频、音频或图片文件", "err");
      return;
    }
    if (!uploadPlan.effectiveFiles.length) {
      matrixToast("所选文件中没有可用的视频、音频或有效图文图片（已自动忽略封面图 .cover.* 与非媒体文件）", "err", 5500);
      return;
    }
    if (uploadPlan.effectiveFiles.length > 200) {
      matrixToast(`单次最多上传 200 个有效媒体文件（当前 ${uploadPlan.effectiveFiles.length} 个），请分批导入`, "err", 5500);
      return;
    }
    setUploadBusy(true);
    try {
      const fd = new FormData();
      uploadPlan.effectiveFiles.forEach(f => fd.append("files", f));
      if (uploadTitle.trim()) fd.append("title", uploadTitle.trim());
      fd.append("platform", ctx.globalMode ? "generic" : (ctx.platform || "generic"));
      fd.append("preset_id", uploadPreset || presetId || "clean_copy");
      const res = typeof window.apiUploadWithProgress === "function"
        ? await window.apiUploadWithProgress("/api/transcripts/extract-upload", fd)
        : await matrixApi("/api/transcripts/extract-upload", { method: "POST", body: fd });
      const tr = res.transcript;
      const count = Number(res.count || 1);
      const skippedCount = uploadPlan.skippedTotal + (Array.isArray(res.skipped_files) ? res.skipped_files.length : 0);
      setUploadModalOpen(false);
      setUploadFiles([]);
      setUploadTitle("");
      setSourceKind("local");
      setPage(1);
      if (count <= 1 && tr?.id) {
        setLastViewedUid(`local:${tr.id}`);
        setSelected({ uid: `local:${tr.id}`, source_kind: "local", id: tr.id, keepSelection: true });
        matrixToast(
          skippedCount > 0 ? `本地文件已上传并开始提取文案（已自动跳过 ${skippedCount} 个封面/非媒体文件）` : "本地文件已上传并开始提取文案",
          "ok",
          4200
        );
      } else {
        matrixToast(
          `已拆分为 ${count} 个独立视频/音频任务并加入批量提取队列${skippedCount > 0 ? `（已自动过滤 ${skippedCount} 个封面/非媒体文件）` : ""}`,
          "ok",
          5200
        );
      }
      loadList({ silent: true });
    } catch (err) {
      matrixToast("上传提取失败：" + err.message, "err", 6000);
    } finally {
      setUploadBusy(false);
    }
  };

  const jumpToFullTranscriptSettings = () => {
    setQuickSetupOpen(false);
    if (typeof window.openTranscriptSettingsSection === "function") {
      window.openTranscriptSettingsSection();
    } else {
      bridge?.navigate?.("settings", true);
      setTimeout(() => window.CreatorHubWorkbench?.showSection?.("settings", "transcript"), 50);
    }
  };

  const openQuickSetupModal = async () => {
    let s = trMeta;
    try {
      s = await matrixApi("/api/transcripts/settings");
      setTrMeta(s);
    } catch (_) {}
    if (s) {
      const base = String(s.asr_base_url || "").toLowerCase();
      if (s.asr_mode === "subtitle_only" || (!base && s.asr_source === "custom")) {
        setQsScene("no_asr");
      } else if (base.includes("siliconflow.cn")) {
        setQsScene("siliconflow");
      } else if (base.includes("127.0.0.1") || base.includes("localhost")) {
        setQsScene("local");
        setQsLocalBase(s.asr_base_url || "http://127.0.0.1:8000/v1");
      } else {
        setQsScene("groq");
      }
      setQsChannelId(s.llm_channel_id || "");
      setQsModelOverride(s.llm_model_override || "");
      setQsLlmEnabled(s.llm_enabled !== false);
      setQsProxyMode(
        s.proxy_mode === "direct" && s.system_proxy_detected ? "system" : (s.proxy_mode || "direct")
      );
      setQsSfKey("");
      setQsGroqKey("");
    }
    setQsTestMsg(null);
    setQuickSetupOpen(true);
  };

  const buildQuickSetupPayload = () => {
    const base = trMeta ? { ...trMeta } : {};
    delete base.presets;
    delete base.ffmpeg_ready;
    delete base.ai_channels;
    delete base.auto_asr_candidate;
    delete base.resolved;
    delete base.asr_api_key_set;
    delete base.llm_api_key_set;

    const oldAsrBase = String(trMeta?.asr_base_url || "").trim();
    let asrMode = "subtitle_only";
    let asrBase = "";
    let asrModel = "FunAudioLLM/SenseVoiceSmall";
    let asrKey = "";
    let proxyMode = qsProxyMode || base.proxy_mode || "direct";

    if (qsScene === "siliconflow") {
      asrMode = "openai_whisper";
      asrBase = "https://api.siliconflow.cn/v1";
      asrModel = "FunAudioLLM/SenseVoiceSmall";
      asrKey = qsSfKey.trim();
    } else if (qsScene === "local") {
      asrMode = "openai_whisper";
      asrBase = qsLocalBase.trim() || "http://127.0.0.1:8000/v1";
      asrModel = "Systran/faster-whisper-small";
      asrKey = "";
    } else if (qsScene === "groq") {
      asrMode = "openai_whisper";
      asrBase = "https://api.groq.com/openai/v1";
      asrModel = "whisper-large-v3-turbo";
      asrKey = qsGroqKey.trim();
      if (proxyMode === "direct") proxyMode = "system";
    }

    const clearAsrKey = Boolean(trMeta?.asr_api_key_set && oldAsrBase && oldAsrBase !== asrBase && !asrKey);

    return {
      ...base,
      asr_mode: asrMode,
      asr_source: "custom",
      asr_base_url: asrBase,
      asr_model: asrModel,
      asr_api_key: asrKey,
      clear_asr_api_key: clearAsrKey,
      llm_enabled: Boolean(qsLlmEnabled),
      llm_source: "channel",
      llm_channel_id: qsChannelId || "",
      llm_model_override: qsModelOverride || "",
      llm_api_key: "",
      clear_llm_api_key: false,
      proxy_mode: proxyMode,
    };
  };

  const handleQuickSetupTest = async () => {
    setQsTesting(true);
    setQsTestMsg(null);
    const payload = buildQuickSetupPayload();
    try {
      let res;
      let needRestart = false;
      try {
        res = await matrixApi("/api/transcripts/test-setup", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ settings: payload }),
        });
      } catch (firstErr) {
        if (/Method Not Allowed|Not Found|404|405/i.test(String(firstErr?.message || ""))) {
          needRestart = true;
          if (payload.asr_mode === "subtitle_only" || !payload.asr_base_url) {
            res = { ok: true, detail: "免语音接口模式就绪（请重启 CreatorHub 后端进程加载最新接口）" };
          } else {
            res = await matrixApi("/api/transcripts/test-asr", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ settings: payload }),
            });
          }
        } else {
          throw firstErr;
        }
      }
      const suffix = needRestart ? "（建议重启后端进程以生效全部新优化）" : "";
      if (res.ok && res.warning) {
        setQsTestMsg({ ok: true, warn: true, text: `⚠ ${res.warning}${res.detail ? `（${res.detail}）` : ""}${suffix}` });
      } else if (res.ok) {
        setQsTestMsg({ ok: true, warn: false, text: "✓ " + (res.detail || "检测通过") + suffix });
      } else {
        setQsTestMsg({ ok: false, warn: false, text: "✗ " + (res.error || "检测未通过") + suffix });
      }
    } catch (e) {
      setQsTestMsg({ ok: false, text: "✗ " + e.message });
    } finally {
      setQsTesting(false);
    }
  };

  const handleQuickSetupSave = async e => {
    e?.preventDefault?.();
    setQsSaving(true);
    try {
      const saved = await matrixApi("/api/transcripts/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(buildQuickSetupPayload()),
      });
      setTrMeta(saved);
      setQuickSetupOpen(false);
      window.dispatchEvent(new CustomEvent("creatorhub:transcript-settings:updated", { detail: { from: "quick" } }));
      matrixToast("文案提取配置已保存，现在可直接点击「提取文案」", "ok", 3500);
    } catch (err) {
      matrixToast("保存失败：" + err.message, "err", 5500);
    } finally {
      setQsSaving(false);
    }
  };

  const openTranscriptSettings = openQuickSetupModal;

  // Assemble playable / viewable slides for Quick-Look right pane
  const mediaSlides = (() => {
    if (!detail) return [];
    if (detail.local_medias?.length) return detail.local_medias;
    if (detail.remote_medias?.length) return detail.remote_medias;
    if (detail.cover_url) return [{ kind: "image", url: detail.cover_url }];
    return [];
  })();

  const activeSlide = mediaSlides[Math.min(slideIdx, Math.max(0, mediaSlides.length - 1))];
  const counts = data.source_counts || {};
  const extUrl = detail ? (detail.source_url || platformExternalWorkUrl(detail.platform, detail.aweme_id)) : "";
  const isTrRunning = Boolean(transcript && ACTIVE_TR_STATES.has(transcript.status));
  const hasTrContent = Boolean(
    transcript && (transcript.polished_text || transcript.raw_transcript || transcript.visual_ocr_text)
  );
  const segments = useMemo(() => (Array.isArray(transcript?.segments) ? transcript.segments : []), [transcript]);
  const structured = transcript?.structured || {};
  const rewriteObj = structured.rewrite || {};
  const presetOptions = useMemo(
    () => presets.map(p => ({ value: p.id, label: p.name, icon: "sparkles" })),
    [presets]
  );

  const pageAllChecked = data.items.length > 0 && data.items.every(it => checkedMap.has(it.uid));
  const listItems = data.items || [];
  const selectedIndex = selected ? listItems.findIndex(it => it.uid === selected.uid) : -1;
  const selectedListItem = selectedIndex >= 0 ? listItems[selectedIndex] : null;
  const hasPrevItem = selectedIndex > 0;
  const hasNextItem = selectedIndex >= 0 && selectedIndex < listItems.length - 1;
  const hasStructuredBreakdown = Boolean(
    structured.summary ||
    structured.hook ||
    structured.pain_points?.length ||
    structured.sections?.length ||
    structured.comment_insights ||
    structured.storyboard?.length ||
    rewriteObj.title ||
    rewriteObj.body
  );
  const commentList = Array.isArray(detail?.comments) ? detail.comments : [];
  const detailMatchesSelected = Boolean(
    detail && selected && `${detail.source_kind}:${detail.id}` === selected.uid
  );
  const headPlatform = detail?.platform || selectedListItem?.platform || "";
  const headPf = PF_MAP[headPlatform] || { name: headPlatform === "generic" ? "本地素材" : headPlatform, color: "#64748b" };
  const headSourceLabel = selectedListItem?.source_label || SOURCE_TABS.find(t => t.key === (detail?.source_kind || selected?.source_kind))?.label || "";
  const headAuthor = selectedListItem?.author_name || "";
  const headTime = selectedListItem?.create_time || selectedListItem?.captured_at || 0;
  const headLikes = detail ? detail.like_count : (selectedListItem?.like_count || 0);
  const headComments = detail ? detail.comment_count : (selectedListItem?.comment_count || 0);
  const breakdownPresets = useMemo(
    () => presets.filter(p => p.id !== "clean_copy" && p.id !== "raw_verbatim"),
    [presets]
  );
  const trDiag = transcript?.diagnostics || {};
  const trDiagWarnings = useMemo(() => {
    const out = [];
    if (Array.isArray(trDiag.warnings)) {
      trDiag.warnings.forEach(w => { if (w && !out.includes(w)) out.push(w); });
    }
    if (
      transcript?.status === "done"
      && detail?.media_type === "video"
      && (transcript.extract_source === "ocr_vlm" || transcript.extract_source === "metadata_only")
      && !out.some(w => w.includes("语音转写") || w.includes("画面"))
    ) {
      out.push("当前视频未启用语音转写（ASR），仅基于关键帧画面文字或原作品描述生成，可能与完整口播逐字稿存在差异。");
    }
    return out;
  }, [trDiag.warnings, transcript?.status, transcript?.extract_source, detail?.media_type]);
  const isVerbatimView = Boolean(
    transcript && (transcript.analysis_preset === "raw_verbatim" || (hasTrContent && !transcript.llm_model))
  );

  return (
    <div className="mx-media-hub">
      {/* Source Tabs */}
      <div className="mx-source-tabs" role="tablist" aria-label="内容来源切换">
        {SOURCE_TABS.map(tab => (
          <button
            key={tab.key}
            type="button"
            role="tab"
            aria-selected={sourceKind === tab.key}
            className={`mx-stab ${sourceKind === tab.key ? "active" : ""}`}
            onClick={() => { setSourceKind(tab.key); setPage(1); }}
          >
            <span>{tab.label}</span>
            <b>{fmtCount(counts[tab.key] || 0)}</b>
          </button>
        ))}
        <span className="mx-kbd-hint">点击作品进入拆解工作台 · 弹窗内 <kbd>←</kbd> / <kbd>→</kbd> 连续翻页 · <kbd>Esc</kbd> 返回</span>
      </div>

      {/* Filter & View Bar */}
      <div className="mx-acc-toolbar">
        <label className="mx-search-box">
          <Icon name="search" />
          <input
            type="search"
            value={query}
            onChange={e => { setQuery(e.target.value); setPage(1); }}
            placeholder="搜文案关键词 / 作者 / 监控备注 / 作品 ID…"
            aria-label="搜索汇总素材"
          />
        </label>

        {ctx.globalMode && (
          <SelectBox
            value={effectivePf}
            onChange={val => { setPfFilter(val); setPage(1); }}
            ariaLabel="按平台筛选"
            options={[
              { value: "all", label: "全部平台", icon: "globe" },
              ...PLATFORMS.map(p => ({ value: p.id, label: p.name, dot: p.color })),
            ]}
          />
        )}

        <SelectBox
          value={mediaType}
          onChange={val => { setMediaType(val); setPage(1); }}
          ariaLabel="按媒体类型筛选"
          options={[
            { value: "", label: "全部载体" },
            { value: "video", label: "视频", icon: "film" },
            { value: "images", label: "图文 / 图集", icon: "image" },
          ]}
        />

        <input
          type="number"
          min="0"
          className="mx-num-input"
          value={minLikes}
          onChange={e => { setMinLikes(e.target.value); setPage(1); }}
          placeholder="最低赞数"
          aria-label="最低点赞数"
        />

        <label className="mx-inline-check">
          <input
            type="checkbox"
            checked={localOnly}
            onChange={e => { setLocalOnly(e.target.checked); setPage(1); }}
          />
          <span>仅已下载</span>
        </label>

        <label className="mx-inline-check">
          <input
            type="checkbox"
            checked={transcriptOnly}
            onChange={e => { setTranscriptOnly(e.target.checked); setPage(1); }}
          />
          <span>仅已提文案</span>
        </label>

        <SelectBox
          value={sort}
          onChange={val => { setSort(val); setPage(1); }}
          ariaLabel="排序方式"
          options={[
            { value: "latest", label: "最新抓取入库" },
            { value: "publish_desc", label: "最新发布时间" },
            { value: "likes_desc", label: "点赞从高到低" },
            { value: "comments_desc", label: "评论从高到低" },
          ]}
        />

        <button type="button" className="ghost sm" onClick={toggleCheckPage} disabled={!data.items.length}>
          {pageAllChecked ? "取消本页" : "全选本页"}
        </button>

        <button type="button" className="ghost sm" onClick={() => setUploadModalOpen(true)}>
          <Icon name="plus" /><span>本地文件提文案</span>
        </button>

        <button type="button" className="ghost sm" disabled={exportingXlsx} onClick={() => exportTranscriptsExcel({ selectedOnly: false })}>
          <Icon name="download" /><span>{exportingXlsx ? "导出中…" : "导出文案表"}</span>
        </button>

        <div className="mx-view-seg" ref={viewSegRef} role="group" aria-label="布局切换">
          <button type="button" className={layout === "grid" ? "active" : ""} onClick={() => setLayout("grid")}>
            <Icon name="grid" /><span>画廊</span>
          </button>
          <button type="button" className={layout === "table" ? "active" : ""} onClick={() => setLayout("table")}>
            <Icon name="list" /><span>表格</span>
          </button>
        </div>
      </div>

      {/* Batch Transcript Action Bar */}
      {checkedMap.size > 0 && (
        <div className="mx-batch-strip" role="region" aria-label="批量文案提取操作栏">
          <span className="mx-batch-cnt">已选 <b>{checkedMap.size}</b> 条素材</span>
          <SelectBox
            value={presetId}
            onChange={setPresetId}
            ariaLabel="批量分析预设模板"
            options={presetOptions}
          />
          <button type="button" className="sm" onClick={submitBatchExtract}>
            <Icon name="captions" />批量提取文案与拆解
          </button>
          <SelectBox value={l1Region} onChange={setL1Region} ariaLabel="提炼为 L1 的赛区" options={[{ value: "cn", label: "L1 · CN 中文" }, { value: "en", label: "L1 · EN 出海" }]} />
          <button type="button" className="ghost sm" disabled={l1Busy} onClick={extractCheckedToSignals} title="只提炼到 L1 情报池，不会直接混入 L2 原创仓库">
            <Icon name="target" />{l1Busy ? "正在提炼…" : "提炼为 L1 情报线索"}
          </button>
          <button type="button" className="ghost sm" disabled={exportingXlsx} onClick={() => exportTranscriptsExcel({ selectedOnly: true })}>
            <Icon name="download" />导出所选文案 (.xlsx)
          </button>
          <button
            type="button"
            className="ghost sm danger"
            onClick={() => {
              const byUid = new Map((data.items || []).map(it => [it.uid, it]));
              const items = [...checkedMap.entries()].map(([uid, ref]) => ({
                uid,
                source_kind: ref.source_kind,
                id: ref.source_id,
                desc: byUid.get(uid)?.desc || `${ref.source_kind}#${ref.source_id}`,
              }));
              requestDeleteItems(items);
            }}
          >
            <Icon name="trash" />批量删除
          </button>
          <button type="button" className="ghost sm" onClick={() => setCheckedMap(new Map())}>
            清空选择
          </button>
          {l1Receipt && <span role="status" style={{ flexBasis: "100%", fontSize: "12px", color: "var(--fg-2)" }}>{l1Receipt}</span>}
        </div>
      )}

      {/* Full-Width Gallery / Table Body */}
      <div className="mx-hub-body">
        {loading && !data.items.length ? (
          <div className="mx-empty-box"><span>{ctx.globalMode ? "正在汇聚多平台作品库…" : `正在加载 ${pfName} 作品库…`}</span></div>
        ) : data.items.length === 0 ? (
          <div className="mx-empty-box">
            <Icon name="image" />
            <b>没有匹配的内容记录</b>
            <span>调整筛选条件，点击上方「本地文件提文案」，或前往「主页作品监控 / 关键词采集 / 链接下载」捕获新内容。</span>
          </div>
        ) : layout === "grid" ? (
          <div className="mx-gallery-grid">
            {data.items.map(item => {
              const pf = PF_MAP[item.platform] || { short: item.platform === "generic" ? "本地" : item.platform, color: "#64748b" };
              const active = selected?.uid === item.uid || lastViewedUid === item.uid;
              const isChecked = checkedMap.has(item.uid);
              const trSt = item.transcript_status;
              return (
                <article
                  key={item.uid}
                  className={`mx-gcard ${active ? "is-active" : ""}`}
                  onClick={() => openItem(item)}
                  role="button"
                  tabIndex={0}
                  onKeyDown={e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openItem(item); } }}
                >
                  <div className="mx-gcard-cover">
                    <label className="mx-gcard-check" onClick={e => e.stopPropagation()} title="勾选用于批量提取文案">
                      <input
                        type="checkbox"
                        checked={isChecked}
                        onChange={e => toggleCheckItem(item, e)}
                        aria-label={`选择作品 ${item.desc}`}
                      />
                    </label>
                    {item.cover_url ? (
                      <>
                        <img
                          src={safeThumb(item.cover_url)}
                          alt=""
                          loading="lazy"
                          referrerPolicy="no-referrer"
                          onError={e => {
                            e.currentTarget.style.display = "none";
                            if (e.currentTarget.nextElementSibling) e.currentTarget.nextElementSibling.style.display = "";
                          }}
                        />
                        <div className="mx-mini-ph" style={{ display: "none" }}><Icon name={item.media_type === "images" ? "image" : "film"} /></div>
                      </>
                    ) : (item.platform === "twitter" || item.platform === "facebook") && !item.local_ready && item.media_type !== "video" ? (
                      <div className="mx-mini-ph" style={{ padding: "14px", textAlign: "left", alignItems: "flex-start" }}>
                        <span style={{ fontSize: "12.5px", lineHeight: 1.55, color: "var(--fg-2)", display: "-webkit-box", WebkitLineClamp: 5, WebkitBoxOrient: "vertical", overflow: "hidden" }}>
                          {item.desc}
                        </span>
                      </div>
                    ) : (
                      <div className="mx-mini-ph"><Icon name={item.media_type === "images" ? "image" : "film"} /></div>
                    )}
                    <span className="mx-mini-pf" style={{ "--pf-c": pf.color }}>{pf.short}</span>
                    <span className="mx-mini-kind">{(item.platform === "twitter" || item.platform === "facebook") && !item.cover_url && !item.local_ready && item.media_type !== "video" ? "纯文本" : (item.media_type === "images" ? "图集" : "视频")}</span>
                    <button
                      type="button"
                      className="mx-gcard-del"
                      onClick={e => { e.stopPropagation(); requestDeleteItems([item]); }}
                      title="删除此素材"
                      aria-label={`删除作品 ${item.desc}`}
                    >
                      <Icon name="trash" />
                    </button>
                    {trSt === "done" ? (
                      <span className="mx-mini-tr done"><Icon name="captions" />已提文案</span>
                    ) : ACTIVE_TR_STATES.has(trSt) ? (
                      <span className="mx-mini-tr running">提取中…</span>
                    ) : trSt === "failed" ? (
                      <span className="mx-mini-tr failed" title={item.transcript_error || "文案提取失败，点击查看详情"}>
                        <Icon name="alert" />提取失败
                      </span>
                    ) : item.local_ready ? (
                      <span className="mx-mini-local">已存本地</span>
                    ) : null}
                  </div>
                  <div className="mx-gcard-body">
                    <p className="mx-gcard-title">{item.desc}</p>
                    <div className="mx-gcard-sub">
                      <span className="mx-src-pill">{item.source_label}</span>
                      <span className="mut" title={item.author_name}>{item.author_name}</span>
                    </div>
                    <div className="mx-gcard-foot">
                      <span>{fmtShortTime(item.create_time || item.captured_at)}</span>
                      <span className="mx-metrics-inline">
                        <b><Icon name="heart" />{fmtCount(item.like_count)}</b>
                        <span><Icon name="msg" />{fmtCount(item.comment_count)}</span>
                      </span>
                    </div>
                  </div>
                </article>
              );
            })}
          </div>
        ) : (
          <div className="table-wrap">
            <table className="mx-dense-table">
              <thead>
                <tr>
                  <th style={{ width: "34px" }}>
                    <input type="checkbox" checked={pageAllChecked} onChange={toggleCheckPage} aria-label="全选本页" />
                  </th>
                  <th>平台 / 来源</th>
                  <th>作品内容</th>
                  <th>作者 / 任务</th>
                  <th>互动指标</th>
                  <th>媒体与文案状态</th>
                  <th style={{ width: "68px", textAlign: "right" }}>操作</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map(item => {
                  const pf = PF_MAP[item.platform] || { short: item.platform, color: "#64748b" };
                  const active = selected?.uid === item.uid || lastViewedUid === item.uid;
                  const isChecked = checkedMap.has(item.uid);
                  return (
                    <tr
                      key={item.uid}
                      className={active ? "is-selected" : ""}
                      style={{ cursor: "pointer" }}
                      onClick={() => openItem(item)}
                    >
                      <td onClick={e => e.stopPropagation()}>
                        <input type="checkbox" checked={isChecked} onChange={e => toggleCheckItem(item, e)} aria-label="选择此行" />
                      </td>
                      <td>
                        <span className="mx-mini-pf inline" style={{ "--pf-c": pf.color }}>{pf.short}</span>
                        <div className="mut" style={{ fontSize: "11px", marginTop: "2px" }}>{item.source_label}</div>
                      </td>
                      <td style={{ maxWidth: "360px" }}>
                        <div className="mx-clamp-2">{item.desc}</div>
                      </td>
                      <td>{item.author_name}</td>
                      <td>
                        <span className="mx-metrics-inline">
                          <b><Icon name="heart" />{fmtCount(item.like_count)}</b>
                          <span><Icon name="msg" />{fmtCount(item.comment_count)}</span>
                        </span>
                      </td>
                      <td>
                        <div style={{ display: "flex", gap: "5px", flexWrap: "wrap" }}>
                          <span className={`mx-st-pill ${item.local_ready ? "ok" : "muted"}`}>
                            {item.local_ready ? "已存本地" : (item.download_status === "own" ? "自有作品" : "仅元数据")}
                          </span>
                          {item.transcript_status === "done" && (
                            <span className="mx-st-pill tr-ok">已提文案</span>
                          )}
                          {ACTIVE_TR_STATES.has(item.transcript_status) && (
                            <span className="mx-st-pill tr-run">提取中</span>
                          )}
                          {item.transcript_status === "failed" && (
                            <span className="mx-st-pill danger" title={item.transcript_error || "提取失败"}>提取失败</span>
                          )}
                        </div>
                      </td>
                      <td style={{ textAlign: "right" }} onClick={e => e.stopPropagation()}>
                        <button
                          type="button"
                          className="ghost sm danger mx-icon-sq-btn"
                          onClick={() => requestDeleteItems([item])}
                          title="删除此素材"
                          aria-label="删除此素材"
                        >
                          <Icon name="trash" />
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        {/* Pagination */}
        {data.pages > 1 && (
          <div className="mx-pager">
            <button type="button" className="ghost sm" disabled={page <= 1} onClick={() => setPage(p => Math.max(1, p - 1))}>
              <Icon name="prev" />上一页
            </button>
            <span className="mut">第 {data.page} / {data.pages} 页 · 共 {fmtCount(data.total)} 条</span>
            <button type="button" className="ghost sm" disabled={page >= data.pages} onClick={() => setPage(p => Math.min(data.pages, p + 1))}>
              下一页<Icon name="next" />
            </button>
          </div>
        )}
      </div>

      {/* Wide Two-Column Studio Workbench Modal */}
      {studioOpen && createPortal(
        <div
          className="mx-studio-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label="作品详情与 AI 拆解工作台"
          onClick={e => { if (e.target === e.currentTarget) closeStudio(); }}
        >
          <div className="mx-studio-dialog">
            {/* Top Studio Header Bar */}
            <header className="mx-studio-head">
              <div className="mx-studio-head-meta">
                {headPlatform && (
                  <span className="mx-mini-pf inline" style={{ "--pf-c": headPf.color }}>
                    {headPf.name || headPlatform}
                  </span>
                )}
                {headSourceLabel && <span className="mx-src-pill">{headSourceLabel}</span>}
                {headAuthor && <span className="mx-studio-author" title={headAuthor}>{headAuthor}</span>}
                {headTime ? <span className="mut mx-studio-time">{fmtShortTime(headTime)}</span> : null}
                <span className="mx-metrics-inline">
                  <b><Icon name="heart" />{fmtCount(headLikes)}</b>
                  <span><Icon name="msg" />{fmtCount(headComments)}</span>
                </span>
                {detail?.local_file_paths?.length > 0 && (
                  <span className="mx-st-pill ok">本地文件 ({detail.local_file_paths.length})</span>
                )}
                {detailLoading && (
                  <span className="mx-st-pill tr-run">载入中…</span>
                )}
              </div>

              <div className="mx-studio-head-ctrl">
                {selectedIndex >= 0 && (
                  <div className="mx-studio-nav" role="group" aria-label="作品上下条切换">
                    <button
                      type="button"
                      className="ghost sm"
                      disabled={!hasPrevItem}
                      onClick={() => hasPrevItem && openItem(listItems[selectedIndex - 1])}
                      title="上一条作品 (← 或 K)"
                    >
                      <Icon name="prev" /><span>上一条</span>
                    </button>
                    <span className="mx-studio-counter">{selectedIndex + 1} / {listItems.length}</span>
                    <button
                      type="button"
                      className="ghost sm"
                      disabled={!hasNextItem}
                      onClick={() => hasNextItem && openItem(listItems[selectedIndex + 1])}
                      title="下一条作品 (→ 或 J)"
                    >
                      <span>下一条</span><Icon name="next" />
                    </button>
                  </div>
                )}
                <button
                  type="button"
                  className="ghost sm mx-studio-close"
                  onClick={closeStudio}
                  aria-label="关闭工作台"
                  title="关闭工作台 (Esc)"
                >
                  <Icon name="x" />
                </button>
              </div>
            </header>

            {/* Studio Main Body */}
            {detailLoading && !detail ? (
              <div className="mx-studio-loading">
                <span>正在载入媒体与文案详情…</span>
              </div>
            ) : detail ? (
              <div className={`mx-studio-body ${detailLoading && !detailMatchesSelected ? "is-switching" : ""}`}>
                {/* Left Fixed Media & Origin Column */}
                <section className="mx-studio-left" aria-label="媒体播放与原作品信息">
                  <div className="mx-studio-stage">
                    {activeSlide ? (
                      activeSlide.kind === "video" ? (
                        <video
                          ref={videoRef}
                          key={activeSlide.url}
                          src={activeSlide.url}
                          poster={safeThumb(detail.cover_url)}
                          controls
                          playsInline
                          preload="metadata"
                          onTimeUpdate={e => setVideoTime(e.currentTarget.currentTime || 0)}
                        />
                      ) : (
                        <img
                          key={activeSlide.url}
                          src={activeSlide.url.startsWith("/api/") ? activeSlide.url : safeThumb(activeSlide.url)}
                          alt=""
                          referrerPolicy="no-referrer"
                        />
                      )
                    ) : (
                      <div className="mx-detail-empty"><Icon name="image" /><span>暂无可播放媒体流</span></div>
                    )}

                    {mediaSlides.length > 1 && (
                      <div className="mx-slide-bar">
                        <button type="button" className="ghost sm" disabled={slideIdx <= 0} onClick={() => setSlideIdx(i => Math.max(0, i - 1))}>
                          <Icon name="prev" />
                        </button>
                        <span>{slideIdx + 1} / {mediaSlides.length}</span>
                        <button type="button" className="ghost sm" disabled={slideIdx >= mediaSlides.length - 1} onClick={() => setSlideIdx(i => Math.min(mediaSlides.length - 1, i + 1))}>
                          <Icon name="next" />
                        </button>
                      </div>
                    )}
                  </div>

                  <div className="mx-studio-origin">
                    {detail.desc && (
                      <div className="mx-studio-caption-wrap">
                        <div className={`mx-studio-caption ${captionExpanded ? "is-expanded" : ""}`}>
                          {detail.desc}
                        </div>
                        {detail.desc.length > 90 && (
                          <button
                            type="button"
                            className="mx-studio-cap-toggle"
                            onClick={() => setCaptionExpanded(v => !v)}
                          >
                            {captionExpanded ? "收起描述" : "展开全部描述"}
                          </button>
                        )}
                      </div>
                    )}

                    <div className="mx-detail-actions-grid">
                      <button type="button" className="ghost sm" onClick={() => copyText(detail.desc, "原作品描述已复制")} disabled={!detail.desc}>
                        <Icon name="copy" /><span>复制描述</span>
                      </button>
                      {detail.cover_url && (
                        <button type="button" className="ghost sm" onClick={downloadCoverImage} title="单独下载作品原始封面图">
                          <Icon name="image" /><span>下载封面</span>
                        </button>
                      )}
                      {detail.local_file_paths?.length > 0 && (
                        <button type="button" className="ghost sm" onClick={revealLocal}>
                          <Icon name="folder" /><span>定位文件</span>
                        </button>
                      )}
                      {extUrl && (
                        <a className="mx-btn-link ghost sm" href={extUrl} target="_blank" rel="noopener noreferrer">
                          <Icon name="external" /><span>原网页</span>
                        </a>
                      )}
                      <button
                        type="button"
                        className="ghost sm danger"
                        onClick={() => requestDeleteItems([{ source_kind: detail.source_kind, id: detail.id, desc: detail.desc }], { fromStudio: true })}
                        title="从汇总预览库删除此素材及本地文件"
                      >
                        <Icon name="trash" /><span>删除</span>
                      </button>
                    </div>
                  </div>
                </section>

                {/* Right Spacious AI Copywriting, Breakdown & Comments Workbench */}
                <section className="mx-studio-right" aria-label="AI 文案与拆解工作区">
                  {/* Pinned Top Controls & Tabs */}
                  <div className="mx-studio-toolbar">
                    <div className="mx-studio-ai-bar">
                      <div className="mx-tr-head-title">
                        <Icon name="captions" />
                        <h4>AI 文案与拆解</h4>
                        {transcript?.extract_source && (
                          <span className="mx-tr-src-badge">
                            {EXTRACT_SOURCE_LABELS[transcript.extract_source] || transcript.extract_source}
                          </span>
                        )}
                      </div>

                      <div className="mx-studio-ai-controls">
                        <SelectBox
                          value={presetId}
                          onChange={setPresetId}
                          ariaLabel="选择文案分析预设模板"
                          options={presetOptions}
                        />
                        <button
                          type="button"
                          className={`ghost sm ${showPromptBox || extraInstruction.trim() ? "is-active-tool" : ""}`}
                          onClick={() => setShowPromptBox(v => !v)}
                          title="添加自定义补充拆解要求"
                        >
                          <Icon name="edit" />
                          <span>{showPromptBox ? "收起指令" : "补充指令"}</span>
                        </button>
                        {(hasTrContent || trTab === "comments") && (
                          <button
                            type="button"
                            className="sm"
                            disabled={extractBusy || isTrRunning}
                            onClick={() => (hasTrContent ? triggerReanalyze() : triggerExtract(detail.source_kind, detail.id))}
                            title={hasTrContent ? "复用已提取文本，按所选预设重新 AI 拆解（0语音成本）" : "开始提取文案并执行 AI 拆解"}
                          >
                            <Icon name={hasTrContent ? "sparkles" : "captions"} />
                            <span>{isTrRunning ? "提取中…" : (hasTrContent ? "换模板解析" : "一键提取")}</span>
                          </button>
                        )}
                        {hasTrContent && (
                          <button
                            type="button"
                            className="ghost sm mx-icon-sq-btn"
                            disabled={extractBusy || isTrRunning}
                            onClick={() => triggerExtract(detail.source_kind, detail.id, { forceAsr: true })}
                            title="重新提取媒体字幕/语音与画面"
                            aria-label="重新提取媒体"
                          >
                            <Icon name="refresh" />
                          </button>
                        )}
                        {transcript && (
                          <button
                            type="button"
                            className={`ghost sm ${showDiagBox ? "is-active-tool" : ""}`}
                            onClick={() => setShowDiagBox(v => !v)}
                            title="查看本次文案提取路由、模型、字数与调试诊断详情"
                          >
                            <Icon name="info" />
                            <span>调试详情</span>
                          </button>
                        )}
                        <button
                          type="button"
                          className="ghost sm mx-tr-cfg-btn"
                          onClick={openQuickSetupModal}
                          title="极速配置语音与 AI 拆解模型"
                        >
                          <Icon name="settings" />
                          <span>接口配置</span>
                        </button>
                      </div>
                    </div>

                    {showPromptBox && (
                      <div className="mx-tr-extra-prompt">
                        <input
                          type="text"
                          value={extraInstruction}
                          onChange={e => setExtraInstruction(e.target.value)}
                          onKeyDown={e => {
                            if (e.key === "Enter" && !extractBusy && !isTrRunning) {
                              e.preventDefault();
                              if (hasTrContent) triggerReanalyze();
                              else triggerExtract(detail.source_kind, detail.id);
                            }
                          }}
                          placeholder="输入附加拆解要求（如“输出精炼干货清单，控制在 200 字内”），按回车直接执行…"
                        />
                      </div>
                    )}

                    {showDiagBox && transcript && (() => {
                      const rawChars = Number(trDiag.raw_chars ?? (transcript.raw_transcript || "").length);
                      const ocrChars = Number(trDiag.ocr_chars ?? (transcript.visual_ocr_text || "").length);
                      const polishedChars = Number(trDiag.polished_chars ?? (transcript.polished_text || "").length);
                      const asrSummary = transcript.asr_model
                        ? `${transcript.asr_provider || ""}${transcript.asr_provider ? " / " : ""}${transcript.asr_model}`
                        : (ASR_MODE_LABELS[trDiag.asr_mode] || trDiag.asr_mode || "未调用语音 ASR");
                      const llmSummary = transcript.llm_model
                        ? `${transcript.llm_provider || ""}${transcript.llm_provider ? " / " : ""}${transcript.llm_model}`
                        : (trDiag.llm_skipped_reason || "未调用 AI 改写（直出原文）");
                      const diagSnapshot = {
                        transcript_id: transcript.id,
                        status: transcript.status,
                        extract_source: transcript.extract_source,
                        analysis_preset: transcript.analysis_preset,
                        asr_provider: transcript.asr_provider,
                        asr_model: transcript.asr_model,
                        llm_provider: transcript.llm_provider,
                        llm_model: transcript.llm_model,
                        error: transcript.error,
                        diagnostics: trDiag,
                      };
                      return (
                        <div className="mx-tr-diag-box" role="region" aria-label="文案提取调试详情">
                          <div className="mx-tr-diag-head">
                            <b><Icon name="info" /> 提取路由与调试详情</b>
                            <div style={{ display: "flex", gap: "6px" }}>
                              <button
                                type="button"
                                className="ghost sm"
                                onClick={() => copyText(JSON.stringify(diagSnapshot, null, 2), "调试诊断 JSON 已复制")}
                              >
                                <Icon name="copy" /><span>复制诊断</span>
                              </button>
                              <button type="button" className="ghost sm" onClick={openQuickSetupModal}>
                                <Icon name="settings" /><span>检查配置</span>
                              </button>
                            </div>
                          </div>
                          <div className="mx-tr-diag-grid">
                            <div><span>提取来源</span><b>{EXTRACT_SOURCE_LABELS[transcript.extract_source] || transcript.extract_source || "—"}</b></div>
                            <div><span>语音路由</span><b>{asrSummary}</b></div>
                            <div><span>AI 拆解模型</span><b>{llmSummary}</b></div>
                            <div><span>字数统计</span><b>原文 {rawChars} · 画面 {ocrChars} · 展示 {polishedChars}</b></div>
                            <div>
                              <span>媒体处理</span>
                              <b>
                                音频分段 {Number(trDiag.asr_chunks || 0)} · 画面抽帧 {Number(trDiag.vision_frames || 0)}
                                {trDiag.reused_sha256 ? " · 复用缓存" : ""}
                              </b>
                            </div>
                            <div><span>当前模板</span><b>{presets.find(p => p.id === transcript.analysis_preset)?.name || transcript.analysis_preset || "—"}</b></div>
                          </div>
                          {(trDiag.asr_skipped_reason || trDiag.llm_skipped_reason || trDiag.asr_error || trDiag.vision_error) && (
                            <div className="mx-tr-diag-notes">
                              {trDiag.asr_skipped_reason && <div><b>语音跳过原因：</b>{trDiag.asr_skipped_reason}</div>}
                              {trDiag.asr_error && <div className="is-err"><b>语音转写报错：</b>{trDiag.asr_error}</div>}
                              {trDiag.vision_error && <div className="is-err"><b>画面识别报错：</b>{trDiag.vision_error}</div>}
                              {trDiag.llm_skipped_reason && <div><b>AI 处理说明：</b>{trDiag.llm_skipped_reason}</div>}
                            </div>
                          )}
                          {trDiagWarnings.length > 0 && (
                            <ul className="mx-tr-diag-warns">
                              {trDiagWarnings.map((w, idx) => <li key={idx}>{w}</li>)}
                            </ul>
                          )}
                        </div>
                      );
                    })()}

                    {/* 4-Tab Primary Navigation */}
                    <div className="mx-studio-tabs" ref={studioTabsRef} role="tablist" aria-label="工作区视图切换">
                      <button
                        type="button"
                        role="tab"
                        aria-selected={trTab === "polished"}
                        className={trTab === "polished" ? "active" : ""}
                        onClick={() => setTrTab("polished")}
                      >
                        <span>{isVerbatimView ? "纯原文稿" : "精校文案"}</span>
                        {polishedDirty && <em className="mx-studio-dirty-dot" title="有未保存修改" />}
                      </button>
                      <button
                        type="button"
                        role="tab"
                        aria-selected={trTab === "segments"}
                        className={trTab === "segments" ? "active" : ""}
                        onClick={() => setTrTab("segments")}
                      >
                        <span>{segments.length > 0 ? "逐字稿" : (transcript?.raw_transcript ? "原稿" : (transcript?.visual_ocr_text ? "画面文字" : "原稿"))}</span>
                        {segments.length > 0 && <b className="mx-studio-tab-cnt">{segments.length}</b>}
                      </button>
                      <button
                        type="button"
                        role="tab"
                        aria-selected={trTab === "breakdown"}
                        className={trTab === "breakdown" ? "active" : ""}
                        onClick={() => setTrTab("breakdown")}
                      >
                        <span>AI 拆解</span>
                        {hasStructuredBreakdown && <span className="mx-studio-tab-dot" aria-hidden="true" />}
                      </button>
                      <button
                        type="button"
                        role="tab"
                        aria-selected={trTab === "comments"}
                        className={trTab === "comments" ? "active" : ""}
                        onClick={() => setTrTab("comments")}
                      >
                        <span>高赞评论</span>
                        {commentList.length > 0 && <b className="mx-studio-tab-cnt">{commentList.length}</b>}
                      </button>
                    </div>
                  </div>

                  {/* Live Extraction Progress / Error / Diagnostic Warning Banner */}
                  {(isTrRunning || (!isTrRunning && transcript?.status === "failed") || (!isTrRunning && transcript?.status === "done" && trDiagWarnings.length > 0)) && (
                    <div className="mx-studio-status-slot">
                      {isTrRunning && (
                        <div className="mx-tr-prog-box" role="status" aria-live="polite">
                          <div className="mx-tr-prog-top">
                            <b>{liveProgress?.phase_label || (transcript?.status === "analyzing" ? "正在执行 AI 深度拆解…" : "正在快速采样媒体与识别内容…")}</b>
                            <button type="button" className="ghost sm danger" onClick={cancelRunningTranscript}>取消</button>
                          </div>
                          <div className={`progress-track is-compact ${liveProgress?.percent != null ? "" : "is-indeterminate"}`}>
                            <div className="progress-fill" style={liveProgress?.percent != null ? { width: `${Math.min(100, Math.max(3, liveProgress.percent))}%` } : undefined} />
                          </div>
                        </div>
                      )}

                      {!isTrRunning && transcript?.status === "failed" && (
                        <div className="mx-tr-err-box" role="alert">
                          <div className="mx-tr-err-msg">
                            <Icon name="alert" />
                            <span>{transcript.error || "提取未完成，请检查媒体文件或模型接口设置"}</span>
                          </div>
                          <div className="mx-tr-err-actions">
                            <button type="button" className="ghost sm" onClick={() => setShowDiagBox(true)}>
                              <Icon name="info" /><span>调试详情</span>
                            </button>
                            <button type="button" className="sm" onClick={() => triggerExtract(detail.source_kind, detail.id, { forceAsr: true })}>
                              <Icon name="refresh" /><span>立即重试</span>
                            </button>
                            <button type="button" className="ghost sm" onClick={openQuickSetupModal}>
                              <Icon name="settings" /><span>检查配置</span>
                            </button>
                          </div>
                        </div>
                      )}

                      {!isTrRunning && transcript?.status === "done" && trDiagWarnings.length > 0 && (
                        <div className="mx-tr-warn-banner" role="note">
                          <div className="mx-tr-warn-msg">
                            <Icon name="alert" />
                            <span>{trDiagWarnings[0]}</span>
                          </div>
                          <div className="mx-tr-warn-actions">
                            <button type="button" className="ghost sm" onClick={() => setShowDiagBox(v => !v)}>
                              {showDiagBox ? "收起详情" : "调试详情"}
                            </button>
                            {transcript.raw_transcript && trTab !== "segments" && (
                              <button type="button" className="ghost sm" onClick={() => setTrTab("segments")}>
                                查看原稿
                              </button>
                            )}
                            <button type="button" className="ghost sm" onClick={openQuickSetupModal}>
                              配置语音 ASR
                            </button>
                          </div>
                        </div>
                      )}
                    </div>
                  )}

                  {/* Single-Scroll Spacious Reading & Editing Canvas */}
                  <div className="mx-studio-canvas">
                    {trTab === "comments" ? (
                      commentList.length > 0 ? (
                        <div className="mx-studio-pane">
                          <div className="mx-tr-hint-row">
                            <span className="mut">已聚合本地高赞评论 {commentList.length} 条（AI 爆款拆解会自动对照观众痛点）</span>
                            <button
                              type="button"
                              className="ghost sm"
                              onClick={() => {
                                const text = commentList
                                  .map(c => `${c.user_nickname}${c.ip_label ? `(${c.ip_label})` : ""} [${fmtCount(c.like_count)}赞]: ${c.text}`)
                                  .join("\n");
                                copyText(text, `已复制全部 ${commentList.length} 条评论`);
                              }}
                            >
                              <Icon name="copy" /><span>复制全部评论</span>
                            </button>
                          </div>
                          <div className="mx-studio-cmt-list">
                            {commentList.map(c => (
                              <div key={c.id} className="mx-studio-cmt-row">
                                <div className="mx-cmt-top">
                                  <b>{c.user_nickname}</b>
                                  {c.ip_label && <span className="mut">· {c.ip_label}</span>}
                                  <span className="mx-cmt-like"><Icon name="heart" />{fmtCount(c.like_count)}</span>
                                </div>
                                <p>{c.is_reply ? "↳ " : ""}{c.text}</p>
                              </div>
                            ))}
                          </div>
                        </div>
                      ) : (
                        <div className="mx-studio-empty-cta">
                          <Icon name="msg" />
                          <b>暂无本地评论明细</b>
                          <p>抓取该作品评论后将自动汇聚至此，并在执行 AI 爆款拆解时自动融入评论区受众关注点分析。</p>
                        </div>
                      )
                    ) : !hasTrContent ? (
                      <div className="mx-studio-empty-cta">
                        <span className="mx-empty-ic-badge"><Icon name="captions" /></span>
                        <b>{isTrRunning ? "正在提取文案与 AI 拆解…" : "尚未提取该作品文案"}</b>
                        <p>
                          {isTrRunning
                            ? "完成后将自动呈现精校纯文案、可跳转时间轴逐字稿与结构化拆解报告，也可先切换到「高赞评论」浏览互动。"
                            : "支持直读原生字幕（0 成本）、ASR 高速语音转写与画面视觉文字识别；提取后可随时切换不同模板反复拆解。"}
                        </p>
                        {!isTrRunning && (
                          <div className="mx-studio-empty-actions">
                            <button
                              type="button"
                              className="mx-empty-primary-btn"
                              disabled={extractBusy}
                              onClick={() => triggerExtract(detail.source_kind, detail.id)}
                            >
                              <Icon name="captions" /><span>一键提取当前文案</span>
                            </button>
                          </div>
                        )}
                      </div>
                    ) : trTab === "polished" ? (
                      /* Tab 1: Full-Canvas Editable Polished Copy */
                      <div className="mx-studio-editor-wrap">
                        <div className="mx-tr-pane-actions">
                          <span className="mut" style={{ fontSize: "12px" }}>
                            共 {editedPolished.length} 字
                            {transcript.sidecar_md_path ? " · 已自动同步本地 .md" : ""}
                            {polishedDirty ? " · 有未保存修改" : ""}
                          </span>
                          <div style={{ display: "flex", gap: "8px", marginLeft: "auto" }}>
                            {polishedDirty && (
                              <button type="button" className="sm" disabled={savingPolished} onClick={saveEditedPolished}>
                                <Icon name="save" /><span>{savingPolished ? "保存中…" : "保存修改"}</span>
                              </button>
                            )}
                            <button type="button" className="ghost sm" onClick={() => copyText(editedPolished, "精校文案已复制")}>
                              <Icon name="copy" /><span>复制文案</span>
                            </button>
                          </div>
                        </div>
                        <textarea
                          className="mx-studio-editor"
                          value={editedPolished}
                          onChange={e => { setEditedPolished(e.target.value); setPolishedDirty(true); }}
                          placeholder="精校后的口播/图文纯文案，可直接在线微调并保存…"
                          aria-label="精校文案编辑框"
                        />
                      </div>
                    ) : trTab === "segments" ? (() => {
                      /* Tab 2: Interactive Timestamped Segments & Visual OCR */
                      const cleanOcr = String(transcript.visual_ocr_text || "")
                        .replace(/^#{1,4}\s*/gm, "【")
                        .replace(/^【(.+)$/gm, (_, rest) => (rest.includes("】") ? `【${rest}` : `【${rest.trim()}】`))
                        .replace(/\*\*(.*?)\*\*/g, "$1")
                        .trim();
                      return (
                        <div className="mx-studio-pane">
                          {segments.length > 0 ? (
                            <>
                              <div className="mx-tr-hint-row">
                                <span className="mut">
                                  点击任意时间戳立即联动左侧视频跳转播放{/sensevoice|mini-transcribe/i.test(transcript.asr_model || "") ? "（语速智能对轨）" : ""}
                                </span>
                                <button type="button" className="ghost sm" onClick={() => copyText(transcript.raw_transcript, "逐字稿已复制")}>
                                  <Icon name="copy" /><span>复制全文</span>
                                </button>
                              </div>
                              <div className="mx-studio-seg-list">
                                {segments.map((seg, idx) => {
                                  const st = Number(seg.start || 0);
                                  const ed = Number(seg.end || st + 2);
                                  const isCurrent = videoTime >= st && videoTime < ed && videoTime > 0;
                                  return (
                                    <div
                                      key={idx}
                                      className={`mx-tr-seg-item mx-studio-seg-item ${isCurrent ? "is-current" : ""}`}
                                      onClick={() => seekVideoTo(st)}
                                      role="button"
                                      tabIndex={0}
                                      onKeyDown={e => { if (e.key === "Enter") seekVideoTo(st); }}
                                    >
                                      <span className="mx-tr-time"><Icon name="play" />{fmtClock(st)}</span>
                                      <span className="mx-tr-seg-txt">{seg.text}</span>
                                    </div>
                                  );
                                })}
                              </div>
                              {cleanOcr && (
                                <details className="mx-tr-ocr-details">
                                  <summary>补充画面识别文字</summary>
                                  <div className="mx-tr-ocr-body">
                                    <pre>{cleanOcr}</pre>
                                  </div>
                                </details>
                              )}
                            </>
                          ) : transcript.raw_transcript ? (
                            <>
                              <div className="mx-tr-hint-row">
                                <span className="mut">原始转写逐字稿（共 {transcript.raw_transcript.length} 字，未经 AI 改写）</span>
                                <button type="button" className="ghost sm" onClick={() => copyText(transcript.raw_transcript, "原始逐字稿已复制")}>
                                  <Icon name="copy" /><span>复制原稿</span>
                                </button>
                              </div>
                              <div className="mx-studio-raw-box">
                                <pre>{transcript.raw_transcript}</pre>
                              </div>
                              {cleanOcr && (
                                <details className="mx-tr-ocr-details">
                                  <summary>补充画面识别文字</summary>
                                  <div className="mx-tr-ocr-body">
                                    <pre>{cleanOcr}</pre>
                                  </div>
                                </details>
                              )}
                            </>
                          ) : cleanOcr ? (
                            <div className="mx-tr-ocr-clean-card">
                              <div className="mx-tr-hint-row">
                                <span className="mut">关键帧画面文字与视觉要点</span>
                                <button type="button" className="ghost sm" onClick={() => copyText(cleanOcr, "画面文字已复制")}>
                                  <Icon name="copy" /><span>复制内容</span>
                                </button>
                              </div>
                              <div className="mx-studio-raw-box">
                                <pre>{cleanOcr}</pre>
                              </div>
                            </div>
                          ) : (
                            <div className="mx-studio-empty-cta">
                              <Icon name="captions" />
                              <b>暂无分段逐字稿</b>
                              <p>该素材未生成时间轴分段，请直接查看「精校文案」或「AI 拆解」。</p>
                            </div>
                          )}
                        </div>
                      );
                    })() : (
                      /* Tab 3: Spacious Structured AI Breakdown / Storyboard / Rewrite */
                      <div className="mx-studio-breakdown">
                        {structured.summary && (
                          <div className="mx-tr-card mx-studio-card">
                            <b>核心摘要</b>
                            <p>{structured.summary}</p>
                            {Array.isArray(structured.keywords) && structured.keywords.length > 0 && (
                              <div className="mx-tr-kws">
                                {structured.keywords.map((kw, i) => <span key={i}>#{kw}</span>)}
                              </div>
                            )}
                          </div>
                        )}

                        {structured.hook && (
                          <div className="mx-tr-card mx-studio-card accent">
                            <b>黄金前 3 秒钩子 (Hook)</b>
                            <p>{structured.hook}</p>
                          </div>
                        )}

                        {Array.isArray(structured.pain_points) && structured.pain_points.length > 0 && (
                          <div className="mx-tr-card mx-studio-card">
                            <b>核心痛点与高光价值点</b>
                            <ul>
                              {structured.pain_points.map((pt, i) => <li key={i}>{pt}</li>)}
                            </ul>
                          </div>
                        )}

                        {Array.isArray(structured.sections) && structured.sections.map((sec, i) => (
                          <div key={i} className="mx-tr-card mx-studio-card">
                            <b>{sec.title}</b>
                            <p style={{ whiteSpace: "pre-wrap" }}>{sec.content}</p>
                          </div>
                        ))}

                        {structured.comment_insights && (
                          <div className="mx-tr-card mx-studio-card">
                            <b>评论区观众关注点对照</b>
                            <p style={{ whiteSpace: "pre-wrap" }}>{structured.comment_insights}</p>
                          </div>
                        )}

                        {Array.isArray(structured.storyboard) && structured.storyboard.length > 0 && (
                          <div className="mx-tr-card mx-studio-card">
                            <b>分镜逐字脚本表（点击时间联动左侧播放器）</b>
                            <div className="mx-tr-sb-wrap">
                              <table className="mx-tr-sb-table mx-studio-sb-table">
                                <thead>
                                  <tr>
                                    <th style={{ width: "92px" }}>时间</th>
                                    <th style={{ width: "24%" }}>画面 / 花字</th>
                                    <th style={{ width: "44%" }}>口播台词</th>
                                    <th>剪辑建议</th>
                                  </tr>
                                </thead>
                                <tbody>
                                  {structured.storyboard.map((row, idx) => {
                                    const startSec = parseStartSecondsFromRange(row.time);
                                    return (
                                      <tr key={idx}>
                                        <td>
                                          {startSec !== null ? (
                                            <button type="button" className="mx-tr-time-btn" onClick={() => seekVideoTo(startSec)}>
                                              {row.time}
                                            </button>
                                          ) : (
                                            <span>{row.time}</span>
                                          )}
                                        </td>
                                        <td>{row.visual}</td>
                                        <td>{row.lines}</td>
                                        <td className="mut">{row.notes}</td>
                                      </tr>
                                    );
                                  })}
                                </tbody>
                              </table>
                            </div>
                          </div>
                        )}

                        {(rewriteObj.title || rewriteObj.body) && (
                          <div className="mx-tr-card mx-studio-card mx-tr-rw-box">
                            <div className="mx-tr-rw-head">
                              <b>跨平台二创改写成品</b>
                              <div style={{ display: "flex", gap: "6px" }}>
                                <button
                                  type="button"
                                  className="ghost sm"
                                  onClick={() => {
                                    const full = [
                                      rewriteObj.title,
                                      rewriteObj.body,
                                      Array.isArray(rewriteObj.topics) && rewriteObj.topics.length
                                        ? rewriteObj.topics.map(t => `#${t}`).join(" ")
                                        : "",
                                    ].filter(Boolean).join("\n\n");
                                    copyText(full, "二创标题+正文+话题已复制");
                                  }}
                                >
                                  <Icon name="copy" />复制全套
                                </button>
                                <button type="button" className="sm" onClick={() => sendToMatrixPublish("rewrite")}>
                                  <Icon name="send" />用此改写群发
                                </button>
                              </div>
                            </div>
                            {rewriteObj.title && <div className="mx-tr-rw-title">标题：{rewriteObj.title}</div>}
                            {rewriteObj.body && <p style={{ whiteSpace: "pre-wrap" }}>{rewriteObj.body}</p>}
                            {Array.isArray(rewriteObj.topics) && rewriteObj.topics.length > 0 && (
                              <div className="mx-tr-kws">
                                {rewriteObj.topics.map((t, i) => <span key={i}>#{t}</span>)}
                              </div>
                            )}
                          </div>
                        )}

                        {!hasStructuredBreakdown && (
                          <div className="mx-studio-empty-cta">
                            <Icon name="sparkles" />
                            <b>当前尚未生成结构化 AI 拆解</b>
                            <p>已复用本条语音转写缓存（0 语音成本），点选下方任意模板即可立即生成深度拆解报告：</p>
                            <div className="mx-studio-empty-actions">
                              {breakdownPresets.map(p => (
                                <button
                                  key={p.id}
                                  type="button"
                                  className="ghost sm"
                                  disabled={extractBusy || isTrRunning}
                                  onClick={() => triggerReanalyze(p.id)}
                                >
                                  <Icon name="sparkles" /><span>{p.name}</span>
                                </button>
                              ))}
                            </div>
                          </div>
                        )}
                      </div>
                    )}
                  </div>

                  {/* Pinned Studio Footer Bar */}
                  <div className="mx-studio-footer">
                    <div className="mx-tr-footer-bar">
                      {hasTrContent ? (
                        <div className="mx-tr-export-pills" role="group" aria-label="导出格式">
                          <span className="mut">导出</span>
                          <button type="button" className="ghost sm" onClick={() => exportSingleFormat("txt")}>TXT</button>
                          <button type="button" className="ghost sm" onClick={() => exportSingleFormat("srt")}>SRT</button>
                          <button type="button" className="ghost sm" onClick={() => exportSingleFormat("md")}>MD</button>
                          <button type="button" className="ghost sm" onClick={() => exportSingleFormat("json")}>JSON</button>
                        </div>
                      ) : (
                        <span className="mx-tr-export-hint">
                          <Icon name="download" />
                          <span>提取完成后支持导出 TXT / SRT / MD / JSON</span>
                        </span>
                      )}

                      <div className="mx-tr-footer-cta">
                        <button
                          type="button"
                          className="ghost sm rx-topbar-compare-btn"
                          onClick={sendToReplicateWizard}
                          title="拆解该作品的钩子与分镜节奏结构，结合新主题与自有素材生成原创作品"
                        >
                          <Icon name="sparkles" /><span>复刻爆款</span>
                        </button>
                        {detail.local_file_paths?.length > 0 && (
                          <button
                            type="button"
                            className={hasTrContent ? "sm" : "ghost sm mx-act-remix-btn"}
                            onClick={sendToRemixStudio}
                            title="进入视频二创工坊：自由画布排版、动态双语字幕、AI 配音或高光切片"
                          >
                            <Icon name="film" /><span>去视频二创</span>
                          </button>
                        )}
                        {hasTrContent ? (
                          <button type="button" className="ghost sm" onClick={() => sendToMatrixPublish("transcript")}>
                            <Icon name="send" /><span>带入群发</span>
                          </button>
                        ) : detail.can_repost ? (
                          <button type="button" className="ghost sm" onClick={() => sendToMatrixPublish("original")}>
                            <Icon name="send" /><span>原样群发</span>
                          </button>
                        ) : null}
                      </div>
                    </div>
                  </div>
                </section>
              </div>
            ) : (
              <div className="mx-studio-loading">
                <span>未找到该作品详情，请切换其他作品重试。</span>
              </div>
            )}
          </div>
        </div>,
        document.body
      )}

      {/* Local Media Upload for Transcript Modal */}
      {uploadModalOpen && createPortal(
        <div className="mx-modal-backdrop" role="dialog" aria-modal="true" aria-label="上传本地文件提取文案" onClick={e => { if (e.target === e.currentTarget && !uploadBusy) setUploadModalOpen(false); }}>
          <form className="mx-modal-card" onSubmit={submitLocalUploadExtract}>
            <div className="mx-modal-head">
              <h3>本地音视频 / 图集文案提取</h3>
              <button type="button" className="ghost sm" disabled={uploadBusy} onClick={() => setUploadModalOpen(false)} aria-label="关闭">
                <Icon name="x" />
              </button>
            </div>
            <div className="stack">
              <div className="form-field">
                <label>选择本地视频、音频、图集，或直接导入整个子目录</label>
                <div className="mx-upload-drop-row">
                  <label className="mx-file-drop">
                    <input
                      type="file"
                      multiple
                      accept="video/*,audio/*,image/*"
                      onChange={e => setUploadFiles(Array.from(e.target.files || []))}
                    />
                    <Icon name="upload" />
                    <span>选择文件（可多选）</span>
                  </label>
                  <label className="mx-file-drop" title="选择本地文件夹，自动递归识别全部子视频并跳过 .cover.jpg 等附属文件">
                    <input
                      ref={folderInputRef}
                      type="file"
                      multiple
                      webkitdirectory=""
                      directory=""
                      onChange={e => setUploadFiles(Array.from(e.target.files || []))}
                    />
                    <Icon name="folder" />
                    <span>选择整个目录</span>
                  </label>
                </div>
                {uploadFiles.length > 0 ? (
                  <div className="mx-upload-summary">
                    <div className="mx-upload-summary-top">
                      <span>
                        已选 <b>{uploadFiles.length}</b> 个文件：
                        {uploadPlan.mode === "av"
                          ? `识别到 ${uploadPlan.mediaFiles.length} 个音视频（将自动拆分为 ${uploadPlan.mediaFiles.length} 个独立提取任务）`
                          : uploadPlan.mode === "images"
                            ? `识别到 ${uploadPlan.imageFiles.length} 张图文图片（合并为 1 个图集任务）`
                            : "未识别到可用视频、音频或正文图片"}
                        {uploadPlan.skippedTotal > 0 ? `，已自动过滤 ${uploadPlan.skippedTotal} 个封面/非媒体文件` : ""}
                      </span>
                      <button
                        type="button"
                        className="ghost sm"
                        disabled={uploadBusy}
                        onClick={() => {
                          setUploadFiles([]);
                          if (folderInputRef.current) folderInputRef.current.value = "";
                        }}
                      >
                        清空
                      </button>
                    </div>
                  </div>
                ) : (
                  <div className="mut" style={{ fontSize: "12px", marginTop: "4px" }}>
                    支持批量多选 MP4 / MOV / MP3 / M4A / JPG / PNG；同目录下含多个子视频与 .cover.jpg 时，会自动按视频逐条拆解并过滤封面图。
                  </div>
                )}
              </div>
              <div className="form-grid">
                <div className="form-field">
                  <label>备注标题{uploadPlan.mode === "av" && uploadPlan.mediaFiles.length > 1 ? "前缀（可选）" : "（可选）"}</label>
                  <input
                    type="text"
                    value={uploadTitle}
                    onChange={e => setUploadTitle(e.target.value)}
                    placeholder="留空默认使用各文件名"
                  />
                </div>
                <div className="form-field">
                  <label>提取与拆解模板</label>
                  <SelectBox
                    full
                    value={uploadPreset}
                    onChange={setUploadPreset}
                    ariaLabel="选择拆解预设"
                    options={presetOptions}
                  />
                </div>
              </div>
            </div>
            <div className="mx-modal-foot">
              <button type="button" className="ghost" disabled={uploadBusy} onClick={() => setUploadModalOpen(false)}>取消</button>
              <button type="submit" disabled={uploadBusy || !uploadPlan.effectiveFiles.length}>
                <Icon name="captions" />
                <span>
                  {uploadBusy
                    ? "正在上传并提交…"
                    : (uploadPlan.mode === "av" && uploadPlan.mediaFiles.length > 1
                      ? `上传并批量提取 (${uploadPlan.mediaFiles.length} 个视频)`
                      : "上传并开始提取")}
                </span>
              </button>
            </div>
          </form>
        </div>,
        document.body
      )}

      {/* Delete Confirmation Modal */}
      {deleteModal && createPortal(
        <div className="mx-modal-backdrop" role="dialog" aria-modal="true" aria-label="确认删除素材" onClick={e => { if (e.target === e.currentTarget && !deleteBusy) setDeleteModal(null); }}>
          <div className="mx-modal-card">
            <div className="mx-modal-head">
              <h3><Icon name="trash" /> 确认删除素材</h3>
              <button type="button" className="ghost sm" disabled={deleteBusy} onClick={() => setDeleteModal(null)} aria-label="关闭">
                <Icon name="x" />
              </button>
            </div>
            <div className="stack" style={{ gap: "10px" }}>
              <p style={{ margin: 0, fontSize: "13.5px", lineHeight: 1.6, color: "var(--fg)" }}>
                确定从汇总预览库删除选中的 <b>{deleteModal.items.length}</b> 条素材吗？删除后对应的提取文案记录也会一并清除，不可恢复。
              </p>
              <div className="mx-del-preview-list">
                {deleteModal.items.slice(0, 4).map(it => (
                  <div key={it.uid} className="mx-del-preview-item" title={it.desc}>
                    <span className="mx-src-pill">{SOURCE_TABS.find(t => t.key === it.source_kind)?.label || it.source_kind}</span>
                    <span>{it.desc}</span>
                  </div>
                ))}
                {deleteModal.items.length > 4 && (
                  <div className="mut" style={{ fontSize: "12px" }}>…以及另外 {deleteModal.items.length - 4} 条素材</div>
                )}
              </div>
              {deleteModal.items.some(it => it.source_kind === "own") && (
                <div className="mx-del-confirm-note">
                  <Icon name="info" />
                  <span>所选记录包含「自有已发」作品：仅清理本地预览库记录，不会删除对应平台线上的原作品。</span>
                </div>
              )}
              <label className="mx-inline-check" style={{ justifySelf: "start" }}>
                <input
                  type="checkbox"
                  checked={deleteWithFiles}
                  disabled={deleteBusy}
                  onChange={e => setDeleteWithFiles(e.target.checked)}
                />
                <span>同时删除本地已下载的视频/图片、封面图（.cover.jpg）与旁路文案文件（.transcript.md / .srt）</span>
              </label>
            </div>
            <div className="mx-modal-foot">
              <button type="button" className="ghost" disabled={deleteBusy} onClick={() => setDeleteModal(null)}>取消</button>
              <button type="button" className="danger" disabled={deleteBusy} onClick={executeDeleteItems}>
                <Icon name="trash" /><span>{deleteBusy ? "正在删除…" : `确认删除 (${deleteModal.items.length})`}</span>
              </button>
            </div>
          </div>
        </div>,
        document.body
      )}

      {/* 免跳走极速配置向导弹窗 */}
      {quickSetupOpen && (() => {
        const chList = trMeta?.ai_channels?.channels || [];
        const activeChId = trMeta?.ai_channels?.active_channel_id || "default";
        const curCh = chList.find(c => c.id === (qsChannelId || activeChId)) || chList[0] || null;
        const llmModels = curCh?.llm_models || [];
        const exCount = curCh?.excluded_count || 0;
        const recModel = curCh?.recommended_llm_model || curCh?.model || "";
        const sfKeySaved = Boolean(trMeta?.asr_api_key_set && String(trMeta?.asr_base_url || "").includes("siliconflow.cn"));
        const groqKeySaved = Boolean(trMeta?.asr_api_key_set && String(trMeta?.asr_base_url || "").includes("groq.com"));

        return createPortal(
          <div className="mx-modal-backdrop" role="dialog" aria-modal="true" aria-label="文案提取极速配置" onClick={e => { if (e.target === e.currentTarget && !qsSaving) setQuickSetupOpen(false); }}>
            <form className="mx-modal-card mx-quick-setup-modal" onSubmit={handleQuickSetupSave}>
              <div className="mx-modal-head">
                <h3><Icon name="captions" /> 文案提取极速配置（选完即用）</h3>
                <button type="button" className="ghost sm" disabled={qsSaving} onClick={() => setQuickSetupOpen(false)} aria-label="关闭">
                  <Icon name="x" />
                </button>
              </div>
              <div className="stack" style={{ gap: "12px" }}>
                <div className="form-field" style={{ margin: 0 }}>
                  <label>1. 选择语音提取方式</label>
                  <div className="tr-scene-grid is-compact">
                    <button type="button" className={`tr-scene-card ${qsScene === "no_asr" ? "active" : ""}`} onClick={() => setQsScene("no_asr")}>
                      <div className="tr-scene-top"><b>✨ 仅用现有 AI 渠道</b><span className="tr-scene-badge warn">仅字幕 / 图文</span></div>
                      <p>不转写视频音频，仅读平台自带字幕或 8 帧画面文字；口播视频需 100% 原文稿请选右侧语音接口</p>
                    </button>
                    <button type="button" className={`tr-scene-card ${qsScene === "siliconflow" ? "active" : ""}`} onClick={() => setQsScene("siliconflow")}>
                      <div className="tr-scene-top"><b>🎙️ 硅基流动语音</b><span className="tr-scene-badge accent">国内口播推荐</span></div>
                      <p>内置 SenseVoice 高速中文逐字转写，只需粘贴 1 个硅基流动 Key</p>
                    </button>
                    <button type="button" className={`tr-scene-card ${qsScene === "local" ? "active" : ""}`} onClick={() => setQsScene("local")}>
                      <div className="tr-scene-top"><b>💻 本地离线服务</b><span className="tr-scene-badge">免费免 Key</span></div>
                      <p>连接本机 OpenAI 兼容离线语音转写服务端口（完整语音逐字稿）</p>
                    </button>
                    <button type="button" className={`tr-scene-card ${qsScene === "groq" ? "active" : ""}`} onClick={() => setQsScene("groq")}>
                      <div className="tr-scene-top"><b>🌐 Groq Whisper</b><span className="tr-scene-badge">海外极速</span></div>
                      <p>使用 Groq Whisper-Large-V3-Turbo 高速语音逐字转写</p>
                    </button>
                  </div>
                </div>

                {qsScene === "no_asr" && (() => {
                  const effModel = (qsModelOverride || recModel || "").trim();
                  const hit = llmModels.find(m => m.id === effModel);
                  const visionOk = hit
                    ? Boolean(hit.vision_likely)
                    : /(?:gpt-4o|gpt-4\.1|gpt-5|gpt-6|claude-3|claude-(?:sonnet|opus|haiku)-4|gemini|qwen.*vl|qvq|omni|vl\b|vision|pixtral|glm-4v|kimi|doubao.*(?:vision|pro|1\.5))/i.test(effModel);
                  return (
                    <div className="tr-scene-inline-box is-warn" style={{ marginTop: 0 }}>
                      <div>
                        ⚠️ 当前不识别音频，无法提取口播完整原文稿
                        {qsLlmEnabled && effModel && !visionOk
                          ? `；且所选模型「${effModel}」不支持画面识图，无软字幕视频将直接失败。`
                          : "。"}
                      </div>
                      <div className="tr-scene-note-actions">
                        <button type="button" className="sm" onClick={() => setQsScene("siliconflow")}>
                          🎙️ 切到硅基流动填语音 Key →
                        </button>
                      </div>
                    </div>
                  );
                })()}

                {qsScene === "siliconflow" && (
                  <div className="form-field" style={{ margin: 0 }}>
                    <label>粘贴硅基流动 API Key</label>
                    <input
                      type="password"
                      value={qsSfKey}
                      onChange={e => setQsSfKey(e.target.value)}
                      placeholder={sfKeySaved ? "✓ 已保存密钥（留空保持不变）" : "粘贴 sk-... 密钥"}
                    />
                  </div>
                )}

                {qsScene === "local" && (
                  <div className="form-field" style={{ margin: 0 }}>
                    <label>本机语音服务地址（免 API Key）</label>
                    <input
                      type="url"
                      value={qsLocalBase}
                      onChange={e => setQsLocalBase(e.target.value)}
                      placeholder="http://127.0.0.1:8000/v1"
                    />
                  </div>
                )}

                {qsScene === "groq" && (
                  <div className="form-field" style={{ margin: 0 }}>
                    <label>粘贴 Groq API Key</label>
                    <input
                      type="password"
                      value={qsGroqKey}
                      onChange={e => setQsGroqKey(e.target.value)}
                      placeholder={groqKeySaved ? "✓ 已保存密钥（留空保持不变）" : "粘贴 gsk_... 密钥"}
                    />
                  </div>
                )}

                <div className="form-grid" style={{ margin: 0 }}>
                  <div className="form-field" style={{ margin: 0 }}>
                    <label>2. AI 拆解共享渠道</label>
                    <SelectBox
                      full
                      value={qsChannelId}
                      onChange={val => { setQsChannelId(val); setQsModelOverride(""); }}
                      ariaLabel="选择共享模型渠道"
                      options={[
                        { value: "", label: `跟随当前激活渠道${curCh ? `（${curCh.display_name}）` : ""}` },
                        ...chList.map(c => ({ value: c.id, label: `${c.display_name} · ${c.recommended_llm_model || c.model || "未选模型"}` })),
                      ]}
                    />
                  </div>
                  <div className="form-field" style={{ margin: 0 }}>
                    <label>点选拆解模型{exCount > 0 ? `（已过滤 ${exCount} 个画图/专用模型）` : ""}</label>
                    <SelectBox
                      full
                      value={qsModelOverride}
                      onChange={setQsModelOverride}
                      ariaLabel="选择拆解模型"
                      options={[
                        { value: "", label: `自动推荐（${recModel || "渠道默认"}）` },
                        ...llmModels.map(m => ({
                          value: m.id,
                          label: `${m.id}${m.vision_likely ? " · 视觉" : ""}`,
                        })),
                      ]}
                    />
                  </div>
                </div>

                <label className="mx-inline-check" style={{ justifySelf: "start" }}>
                  <input
                    type="checkbox"
                    checked={!qsLlmEnabled}
                    onChange={e => setQsLlmEnabled(!e.target.checked)}
                  />
                  <span>仅保留纯原文稿（关闭 AI 精校改写与拆解，直接原样输出语音/字幕逐字稿）</span>
                </label>

                <div className="form-field" style={{ margin: 0 }}>
                  <label>3. 网络访问方式</label>
                  <SelectBox
                    full
                    value={qsProxyMode}
                    onChange={setQsProxyMode}
                    ariaLabel="选择网络访问方式"
                    options={[
                      {
                        value: "system",
                        label: trMeta?.system_proxy_detected
                          ? `跟随本机系统代理（已检测 ${trMeta.system_proxy_detected}，推荐）`
                          : "跟随本机系统代理（开启本地代理软件时必选）",
                      },
                      { value: "direct", label: "直连（未开代理软件时选用）" },
                    ]}
                  />
                </div>

                {qsTestMsg && (
                  <div className="ai-test-result" data-tone={qsTestMsg.warn ? "warn" : (qsTestMsg.ok ? "ok" : "err")} style={{ margin: 0 }}>
                    {qsTestMsg.text}
                  </div>
                )}
              </div>
              <div className="mx-modal-foot" style={{ justifyContent: "space-between" }}>
                <button type="button" className="ghost sm" onClick={jumpToFullTranscriptSettings}>
                  打开完整高级设置 →
                </button>
                <div style={{ display: "flex", gap: "8px" }}>
                  <button type="button" className="ghost" disabled={qsTesting || qsSaving} onClick={handleQuickSetupTest}>
                    <Icon name="bolt" /><span>{qsTesting ? "检测中…" : "一键检测"}</span>
                  </button>
                  <button type="submit" disabled={qsSaving}>
                    <Icon name="check" /><span>{qsSaving ? "保存中…" : "保存并应用"}</span>
                  </button>
                </div>
              </div>
            </form>
          </div>,
          document.body
        );
      })()}
    </div>
  );
}
