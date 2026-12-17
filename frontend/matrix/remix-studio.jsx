import React, { useState, useEffect, useLayoutEffect, useCallback, useRef, useMemo } from "react";
import { createPortal } from "react-dom";
import { Icon, SelectBox, RichPager, paginateSlice } from "../ui/primitives";
import { selectionMarker } from "../ui/motion";
import { PLATFORMS, PF_MAP, matrixApi, matrixToast, fmtShortTime } from "./constants";
import { RemixStage } from "./remix-stage";
import { RemixStoryboard } from "./remix-storyboard";
import { RemixCompareModal } from "./remix-compare-modal";
import { RemixReplicateModal } from "./remix-replicate-modal";
import { RemixToolkitModal } from "./remix-toolkit-modal";
import { RemixCanvas } from "./remix-canvas";
import { RemixAssetVaultModal } from "./remix-asset-vault-modal";
import {
  RemixQuickSetupModal,
  RemixMediaPickerModal,
  RemixBrandKitModal,
  RemixRecipeModal,
  buildRemixVoiceOptions,
} from "./remix-setup-modal";

const ASPECT_DIMS = {
  "9:16": [1080, 1920],
  "3:4": [1080, 1440],
  "4:5": [1080, 1350],
  "1:1": [1080, 1080],
  "16:9": [1920, 1080],
};

const QUICK_PATCH_CHIPS = [
  { label: "高潮前置做3秒钩子", prompt: "把最具冲击力的高潮镜头提到前 3 秒，加快开篇节奏" },
  { label: "标题改悬念痛点", prompt: "把顶部标题改得更有痛点共鸣，控制在 16 字内" },
  { label: "提炼4个高亮关键词", prompt: "把字幕换成抖音醒目黄字高亮，并自动提炼 4 个重点词" },
  { label: "精简台词改口语化", prompt: "精简每段台词去掉废话，改成真诚口语化分享语气" },
  { label: "翻译英文双语出海", prompt: "将全片台词地道翻译为英文（保留中文做双语副字幕），适配 TikTok" },
];

const ACTIVE_JOB_STATES = new Set(["queued", "preparing", "synthesizing", "rendering"]);

function RemixProjectThumb({ proj }) {
  const candidates = useMemo(
    () => [proj?.cover_preview_url, proj?.source_frame_url].filter(Boolean),
    [proj?.cover_preview_url, proj?.source_frame_url]
  );
  const [srcIdx, setSrcIdx] = useState(0);

  useEffect(() => {
    setSrcIdx(0);
  }, [proj?.id, proj?.cover_preview_url, proj?.source_frame_url]);

  const activeUrl = candidates[srcIdx] || "";
  if (!activeUrl) {
    return (
      <div className="rx-proj-thumb-ph" aria-hidden="true">
        <Icon name={proj?.output_mode === "carousel" ? "image" : "film"} />
      </div>
    );
  }
  return (
    <img
      src={activeUrl}
      alt=""
      loading="lazy"
      onError={() => setSrcIdx(i => i + 1)}
    />
  );
}

export function VideoRemixStudio({ ctx }) {
  const bridge = window.CreatorHubBridge;
  const videoRef = useRef(null);

  const [settings, setSettings] = useState(null);
  const [projects, setProjects] = useState([]);
  const [project, setProject] = useState(null);
  const [spec, setSpec] = useState(null);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [creating, setCreating] = useState(false);

  const [viewLevel, setViewLevel] = useState("l1"); // 版式配方视图 | 分镜台本视图
  const [stageMode, setStageMode] = useState("source"); // source | preview | final
  const [activeSceneId, setActiveSceneId] = useState("");
  const [jobs, setJobs] = useState([]);
  const [liveJob, setLiveJob] = useState(null);

  // AI Director & Conversational Patch state
  const [directBusy, setDirectBusy] = useState(false);
  const [asrBusy, setAsrBusy] = useState(false);
  const [directLang, setDirectLang] = useState("zh");
  const [directInstruction, setDirectInstruction] = useState("");
  const [patchInput, setPatchInput] = useState("");
  const [patchBusy, setPatchBusy] = useState(false);
  const [pendingPatch, setPendingPatch] = useState(null); // { summary, ops, preview_spec }
  const [vlmBusy, setVlmBusy] = useState("");
  const [aiLiveStatus, setAiLiveStatus] = useState(null); // { kind, pct, label, startedAt }
  const [nowTick, setNowTick] = useState(() => Date.now());
  const aiAbortRef = useRef(null);
  const levelSegRef = useRef(null);
  useLayoutEffect(() => {
    if (!project || !spec) return undefined;
    return selectionMarker(levelSegRef.current, "button.active");
  }, [Boolean(project && spec)]);

  // Modals & pending render resume
  const [setupOpen, setSetupOpen] = useState(false);
  const [setupReason, setSetupReason] = useState("");
  const [setupFocus, setSetupFocus] = useState("");
  const [pendingRenderKind, setPendingRenderKind] = useState("");
  const [pickerOpen, setPickerOpen] = useState(false);
  const [pickerTargetScene, setPickerTargetScene] = useState(""); // "" = 新建工程 | "__all__" = 批量铺入全片 | "sc_xx" = 替换单段
  const [replacingMedia, setReplacingMedia] = useState(false);
  const [brandKitOpen, setBrandKitOpen] = useState(false);
  const [assetVaultOpen, setAssetVaultOpen] = useState(false);
  const [recipeModalOpen, setRecipeModalOpen] = useState(false);
  const [recipeEditTarget, setRecipeEditTarget] = useState(null);
  const [recipeSeedFromSpec, setRecipeSeedFromSpec] = useState(false);
  const [compareModalOpen, setCompareModalOpen] = useState(false);
  const [compareSeedTime, setCompareSeedTime] = useState(0);
  const [replicateOpen, setReplicateOpen] = useState(false);
  const [replicateRef, setReplicateRef] = useState(null);
  const [toolkitOpen, setToolkitOpen] = useState(false);
  const [toolkitTab, setToolkitTab] = useState("highlights");
  const [bgmUploading, setBgmUploading] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState(null); // { id, title }
  const [deleteCleanFiles, setDeleteCleanFiles] = useState(false);
  const [deletingProj, setDeletingProj] = useState(false);
  const [homeQuery, setHomeQuery] = useState("");
  const [homePage, setHomePage] = useState(1);
  const [homePageSize, setHomePageSize] = useState(12);
  const [homeDragOver, setHomeDragOver] = useState(false);

  const loadSettingsAndList = useCallback(async () => {
    try {
      const [sRes, pRes] = await Promise.all([
        matrixApi("/api/remix/settings"),
        matrixApi("/api/remix/projects?page_size=100"),
      ]);
      setSettings(sRes);
      const list = Array.isArray(pRes.items) ? pRes.items : [];
      setProjects(list);
      return { settings: sRes, projects: list };
    } catch (_) {
      return { settings: null, projects: [] };
    }
  }, []);

  const loadProjectDetail = useCallback(async projectId => {
    if (!projectId) return;
    try {
      const [projRes, jobsRes] = await Promise.all([
        matrixApi(`/api/remix/projects/${projectId}`),
        matrixApi(`/api/remix/jobs?project_id=${projectId}&limit=12`),
      ]);
      setProject(projRes);
      setSpec(projRes.spec || null);
      setDirty(false);
      setPendingPatch(null);
      setAiLiveStatus(null);
      setStageMode("source");
      const firstSc = projRes.spec?.scenes?.[0]?.id || "";
      setActiveSceneId(firstSc);
      const jList = Array.isArray(jobsRes.items) ? jobsRes.items : [];
      setJobs(jList);
      const running = jList.find(j => ACTIVE_JOB_STATES.has(j.status)) || null;
      setLiveJob(running);
    } catch (e) {
      matrixToast("加载二创工程失败：" + e.message, "err");
    }
  }, []);

  const createFromPresetPayload = useCallback(async preset => {
    if (!preset) return;
    setCreating(true);
    try {
      const targetPf = preset.platform && preset.platform !== "generic"
        ? preset.platform
        : (ctx.globalMode ? "douyin" : (ctx.platform || "douyin"));
      const recipeId = targetPf === "xhs" || targetPf === "rednote" ? "xhs_aesthetic_frame" : "vertical_title_frame";
      const res = await matrixApi("/api/remix/projects/from-source", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source_kind: preset.source_kind || "monitor",
          source_id: preset.source_id ? Number(preset.source_id) : null,
          local_paths: preset.local_paths || [],
          transcript_id: preset.transcript_id ? Number(preset.transcript_id) : null,
          recipe_id: recipeId,
          target_platform: targetPf,
          title: preset.title || "",
          auto_direct: false,
        }),
      });
      if (res.project?.id) {
        await loadSettingsAndList();
        await loadProjectDetail(res.project.id);
      }
    } catch (e) {
      matrixToast("创建视频二创工程失败：" + e.message, "err", 5500);
    } finally {
      setCreating(false);
    }
  }, [ctx.globalMode, ctx.platform, loadProjectDetail, loadSettingsAndList]);

  // Lazy-load initial project data only once the user actually visits remix-studio
  // (avoids preloading hidden <video> streams on #accounts/#overview and hogging HTTP/1.1 sockets).
  const initialLoadedRef = useRef(false);
  useEffect(() => {
    if (initialLoadedRef.current) return undefined;
    const hasPendingIntent = Boolean(
      window.__chReplicatePreset || window.__chRemixPreset || window.__chRemixProjectId
    );
    if (ctx.tab !== "remix-studio" && !hasPendingIntent) return undefined;
    initialLoadedRef.current = true;
    let mounted = true;
    (async () => {
      const { projects: initialList } = await loadSettingsAndList();
      if (!mounted) return;
      if (window.__chReplicatePreset) {
        const rep = window.__chReplicatePreset;
        window.__chReplicatePreset = null;
        if (initialList.length > 0) await loadProjectDetail(initialList[0].id);
        setReplicateRef(rep);
        setReplicateOpen(true);
      } else if (window.__chRemixPreset) {
        const p = window.__chRemixPreset;
        window.__chRemixPreset = null;
        await createFromPresetPayload(p);
      } else if (window.__chRemixProjectId) {
        const pid = window.__chRemixProjectId;
        window.__chRemixProjectId = null;
        await loadProjectDetail(pid);
      } else if (initialList.length > 0) {
        await loadProjectDetail(initialList[0].id);
      }
    })();
    return () => { mounted = false; };
  }, [ctx.tab, createFromPresetPayload, loadProjectDetail, loadSettingsAndList]);

  useEffect(() => {
    const onPreset = e => {
      window.__chRemixPreset = null;
      if (e.detail) createFromPresetPayload(e.detail);
    };
    const onReplicate = e => {
      window.__chReplicatePreset = null;
      setReplicateRef(e.detail || null);
      setReplicateOpen(true);
    };
    const onOpenProject = e => {
      window.__chRemixProjectId = null;
      if (e.detail?.project_id) loadProjectDetail(Number(e.detail.project_id));
    };
    const onRefresh = () => {
      loadSettingsAndList();
      if (project?.id) loadProjectDetail(project.id);
    };
    const onJobEvent = e => {
      const job = e.detail;
      if (!job || !project?.id || Number(job.project_id) !== Number(project.id)) return;
      setJobs(prev => {
        const exists = prev.some(x => x.id === job.id);
        return exists ? prev.map(x => (x.id === job.id ? job : x)) : [job, ...prev];
      });
      if (ACTIVE_JOB_STATES.has(job.status)) {
        setLiveJob(job);
      } else {
        setLiveJob(null);
        if (job.status === "completed") {
          if (job.job_kind === "render_preview") {
            setStageMode("preview");
            matrixToast("5 秒真实合成样片已就绪，可点击舞台「AB 对比」查看前后效果", "ok");
          } else if (job.job_kind === "export_jianying") {
            const synced = job.usage?.synced_jianying_dir;
            matrixToast(
              synced
                ? "剪映多轨草稿已导出并自动同步至本机剪映草稿箱，打开剪映即可直接精修！"
                : "剪映多轨本地草稿包已生成，可点击「定位成品」查看目录",
              "ok",
              5500
            );
          } else {
            setStageMode("final");
            matrixToast("高清二创成片渲染完成！可点击「原片对比 / AB 对比」同屏检验包装效果", "ok", 5000);
          }
          loadSettingsAndList();
        } else if (job.status === "failed") {
          matrixToast("二创任务未完成：" + (job.error || "请检查参数或配置"), "err", 6000);
        }
      }
    };
    const onProg = e => {
      const task = e.detail?.task;
      if (!task || task.category !== "remix" || Number(task.extra?.project_id) !== Number(project?.id)) return;
      const jk = task.extra?.job_kind || "";
      if (jk === "ai_direct" || jk === "ai_patch" || jk === "asr_transcribe") {
        if (task.status === "running" || task.status === "queued") {
          // 仅在前端确有进行中的 AI 请求时更新进度，防止接口已返回后迟到的 SSE 93% 帧把进度条重新拉起并永久卡死
          if (!aiAbortRef.current) return;
          setAiLiveStatus(prev => ({
            kind: jk,
            startedAt: prev?.startedAt || Date.now(),
            pct: Math.max(prev?.pct || 6, Number(task.percent || 12)),
            label: task.phase_label || prev?.label || "AI 正在处理…",
          }));
        } else {
          setAiLiveStatus(null);
        }
        return;
      }
      if (task.status === "running" || task.status === "queued") {
        setLiveJob(prev => ({
          ...(prev || { id: task.extra?.job_id, job_kind: jk, created_at: new Date().toISOString() }),
          status: "rendering",
          progress_pct: task.percent ?? prev?.progress_pct ?? 5,
          stage_label: task.phase_label || prev?.stage_label || "正在处理…",
        }));
      }
    };

    const onSettingsSync = e => {
      if (e?.detail?.resolved) {
        setSettings(e.detail);
      } else {
        loadSettingsAndList();
      }
    };

    window.addEventListener("creatorhub:remix:preset", onPreset);
    window.addEventListener("creatorhub:remix:replicate", onReplicate);
    window.addEventListener("creatorhub:remix:open-project", onOpenProject);
    window.addEventListener("creatorhub:remix:refresh", onRefresh);
    window.addEventListener("creatorhub:remix-settings:updated", onSettingsSync);
    window.addEventListener("creatorhub:sse:remix_updated", onJobEvent);
    window.addEventListener("creatorhub:progress:update", onProg);
    return () => {
      window.removeEventListener("creatorhub:remix:preset", onPreset);
      window.removeEventListener("creatorhub:remix:replicate", onReplicate);
      window.removeEventListener("creatorhub:remix:open-project", onOpenProject);
      window.removeEventListener("creatorhub:remix:refresh", onRefresh);
      window.removeEventListener("creatorhub:remix-settings:updated", onSettingsSync);
      window.removeEventListener("creatorhub:sse:remix_updated", onJobEvent);
      window.removeEventListener("creatorhub:progress:update", onProg);
    };
  }, [project?.id, createFromPresetPayload, loadProjectDetail, loadSettingsAndList]);

  // 1-second live elapsed timer & optimistic progress nudge when waiting on upstream buffering
  useEffect(() => {
    const hasRunningJob = Boolean(liveJob && ACTIVE_JOB_STATES.has(liveJob.status));
    if (!hasRunningJob && !aiLiveStatus) return undefined;
    const timer = setInterval(() => {
      setNowTick(Date.now());
      setAiLiveStatus(prev => {
        if (!prev) return null;
        const sec = Math.floor((Date.now() - prev.startedAt) / 1000);
        // 若上游中转站缓冲了流式块，平滑推进进度避免进度条静止不动
        const minExpected = Math.min(86, 10 + sec * 2.8);
        if (prev.pct < minExpected) {
          const fallbackLabel = prev.kind === "asr_transcribe"
            ? (sec < 5
              ? "正在抽取视频音频并按停顿切片…"
              : "正在识别视频原声并生成句级时间戳字幕（请稍候）…")
            : prev.kind === "ai_direct"
              ? (sec < 5
                ? "正在读取逐字稿并请求 AI 导演模型…"
                : sec < 14
                  ? "AI 导演正在构思黄金钩子、双语字幕与分镜时间轴…"
                  : "正在生成完整多分镜脚本（长视频内容较多，请稍候）…")
              : prev.label;
          return {
            ...prev,
            pct: Math.round(minExpected),
            label: prev.pct <= 16 ? fallbackLabel : prev.label,
          };
        }
        return prev;
      });
    }, 1000);
    return () => clearInterval(timer);
  }, [liveJob?.status, Boolean(aiLiveStatus)]);

  // Safety-net polling while a render/export job is active so progress & completion never stall
  useEffect(() => {
    const jid = liveJob?.id;
    if (!jid || !ACTIVE_JOB_STATES.has(liveJob?.status)) return undefined;
    let cancelled = false;
    const poll = setInterval(async () => {
      try {
        const latest = await matrixApi(`/api/remix/jobs/${jid}`);
        if (cancelled || !latest) return;
        setJobs(prev => {
          const exists = prev.some(x => x.id === latest.id);
          return exists ? prev.map(x => (x.id === latest.id ? latest : x)) : [latest, ...prev];
        });
        if (ACTIVE_JOB_STATES.has(latest.status)) {
          setLiveJob(prev => ({
            ...latest,
            progress_pct: Math.max(Number(prev?.progress_pct || 0), Number(latest.progress_pct || 0)),
          }));
        } else {
          setLiveJob(null);
          if (latest.status === "completed") {
            if (latest.job_kind === "render_preview") {
              setStageMode("preview");
              matrixToast("5 秒真实合成样片已就绪，可点击舞台「AB 对比」查看前后效果", "ok");
            } else if (latest.job_kind === "export_jianying") {
              matrixToast("剪映多轨草稿已导出完成！", "ok", 4500);
            } else {
              setStageMode("final");
              matrixToast("高清二创成片渲染完成！可点击「原片对比 / AB 对比」同屏检验包装效果", "ok", 5000);
            }
            loadSettingsAndList();
          } else if (latest.status === "failed") {
            matrixToast("二创任务未完成：" + (latest.error || "请检查参数"), "err", 6000);
          }
        }
      } catch (_) {}
    }, 1600);
    return () => {
      cancelled = true;
      clearInterval(poll);
    };
  }, [liveJob?.id, liveJob?.status, loadSettingsAndList]);

  const updateSpec = useCallback(mutator => {
    setSpec(prev => {
      if (!prev) return prev;
      const draft = structuredClone(prev);
      const res = mutator(draft) || draft;
      return res;
    });
    setDirty(true);
  }, []);

  const saveProjectSpec = async (overrideSpec = null, { quiet = false } = {}) => {
    const targetSpec = overrideSpec || spec;
    if (!project?.id || !targetSpec) return null;
    setSaving(true);
    try {
      const updated = await matrixApi(`/api/remix/projects/${project.id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: targetSpec.project_title,
          target_platform: targetSpec.target_platform,
          recipe_id: targetSpec.recipe_id,
          brand_kit_id: targetSpec.brand_kit_id,
          spec: targetSpec,
        }),
      });
      setProject(updated);
      if (!quiet) {
        setSpec(updated.spec);
      }
      setDirty(false);
      loadSettingsAndList();
      return updated;
    } catch (e) {
      if (!quiet) matrixToast("保存蓝图失败：" + e.message, "err");
      return null;
    } finally {
      setSaving(false);
    }
  };

  // 1.5s 无感防抖自动落盘：用户修改标题、台词、配色或分镜后自动静默保存，无需手动点保存
  useEffect(() => {
    if (!dirty || !project?.id || !spec || saving || directBusy || patchBusy) return undefined;
    const timer = setTimeout(() => {
      saveProjectSpec(spec, { quiet: true });
    }, 1500);
    return () => clearTimeout(timer);
  }, [dirty, project?.id, spec]);

  // 删除工程确认弹窗支持按 Escape 关闭
  useEffect(() => {
    if (!deleteTarget) return undefined;
    const onKey = e => {
      if (e.key === "Escape" && !deletingProj) {
        e.preventDefault();
        setDeleteTarget(null);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [deleteTarget, deletingProj]);

  const closeProjectToHome = async () => {
    if (aiAbortRef.current) {
      aiAbortRef.current.abort();
      aiAbortRef.current = null;
      setAiLiveStatus(null);
      setDirectBusy(false);
      setPatchBusy(false);
    }
    if (dirty && project?.id && spec && !saving) {
      await saveProjectSpec(spec, { quiet: true });
    }
    try { videoRef.current?.pause?.(); } catch (_) {}
    setProject(null);
    setSpec(null);
    setDirty(false);
    setPendingPatch(null);
    setJobs([]);
    setLiveJob(null);
    setActiveSceneId("");
    setStageMode("source");
    setViewLevel("l1");
    loadSettingsAndList();
  };

  const switchProject = async nextId => {
    const pid = Number(nextId);
    if (!pid || pid === Number(project?.id)) return;
    if (aiAbortRef.current) {
      aiAbortRef.current.abort();
      aiAbortRef.current = null;
      setAiLiveStatus(null);
      setDirectBusy(false);
      setPatchBusy(false);
    }
    if (dirty && project?.id && spec && !saving) {
      await saveProjectSpec(spec, { quiet: true });
    }
    await loadProjectDetail(pid);
  };

  const openDeleteConfirm = projObj => {
    if (!projObj?.id) return;
    setDeleteTarget({ id: projObj.id, title: projObj.title || `工程 #${projObj.id}` });
    setDeleteCleanFiles(false);
  };

  const confirmDeleteProject = async () => {
    if (!deleteTarget?.id || deletingProj) return;
    const targetId = Number(deleteTarget.id);
    const targetTitle = deleteTarget.title;
    setDeletingProj(true);
    try {
      await matrixApi(
        `/api/remix/projects/${targetId}?clean_files=${deleteCleanFiles ? "true" : "false"}`,
        { method: "DELETE" }
      );
      setDeleteTarget(null);
      const isCurrent = Number(project?.id) === targetId;
      if (isCurrent) {
        if (aiAbortRef.current) {
          aiAbortRef.current.abort();
          aiAbortRef.current = null;
          setAiLiveStatus(null);
          setDirectBusy(false);
          setPatchBusy(false);
        }
        try { videoRef.current?.pause?.(); } catch (_) {}
        setProject(null);
        setSpec(null);
        setDirty(false);
        setPendingPatch(null);
        setJobs([]);
        setLiveJob(null);
        setActiveSceneId("");
        setStageMode("source");
        setViewLevel("l1");
      }
      await loadSettingsAndList();
      matrixToast(
        deleteCleanFiles
          ? `已删除工程「${targetTitle}」并清理本地成片与缓存`
          : `已删除工程「${targetTitle}」`,
        "ok",
        3000
      );
    } catch (e) {
      matrixToast("删除工程失败：" + e.message, "err", 4800);
    } finally {
      setDeletingProj(false);
    }
  };

  const handleUploadBgmFile = async file => {
    if (!file) return;
    setBgmUploading(true);
    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await matrixApi("/api/remix/bgm/upload", {
        method: "POST",
        body: fd,
      });
      if (res.bgm_path) {
        updateSpec(d => {
          d.audio_global.bgm_path = res.bgm_path;
          return d;
        });
        matrixToast(`已选用背景音乐「${res.filename}」（说话时将自动压低配乐）`, "ok", 3000);
      }
    } catch (err) {
      matrixToast("上传背景音乐失败：" + err.message, "err", 4500);
    } finally {
      setBgmUploading(false);
    }
  };

  const applyRecipeCard = recipe => {
    if (!recipe || !spec) return;
    const [w, h] = ASPECT_DIMS[recipe.target_aspect] || [1080, 1920];
    if (recipe.target_language) setDirectLang(recipe.target_language);
    const ttsReadyNow = Boolean(settings?.resolved?.tts?.ready);
    const effAudioMode = recipe.audio_mode === "tts_replace" && !ttsReadyNow ? "original_keep" : recipe.audio_mode;
    const effTiming = effAudioMode === "original_keep" && recipe.timing_strategy === "match_narration"
      ? "original_keep"
      : recipe.timing_strategy;
    updateSpec(d => {
      d.recipe_id = recipe.id;
      d.output_mode = "video";
      d.editing_style = recipe.editing_style || "highlight_cut";
      d.timing_strategy = effTiming;
      d.canvas.aspect = recipe.target_aspect;
      d.canvas.width = w;
      d.canvas.height = h;
      d.canvas.fit_mode = recipe.fit_mode;
      d.header_bar.enabled = recipe.header_enabled;
      d.header_bar.theme = recipe.header_theme;
      d.footer_bar.enabled = recipe.footer_enabled;
      d.subtitles.style_preset = recipe.subtitle_preset;
      d.subtitles.bilingual = Boolean(recipe.bilingual_subtitles);
      d.subtitles.erase_original = recipe.erase_original_subtitles || "none";
      d.subtitles.font_size = recipe.target_aspect === "16:9" ? 46 : 54;
      d.subtitles.max_chars_per_line = recipe.target_aspect === "16:9" ? 24 : 14;
      d.scenes = (d.scenes || []).map(sc => ({
        ...sc,
        audio_mode: effAudioMode,
        original_volume: effAudioMode === "tts_replace" ? 0 : 1,
        visual: { ...sc.visual, color_preset: recipe.color_preset || sc.visual.color_preset },
        narration: { ...sc.narration, language: recipe.target_language || sc.narration.language || "zh" },
      }));
      return d;
    });
    setStageMode("source");
    matrixToast(
      recipe.audio_mode === "tts_replace" && !ttsReadyNow
        ? `已套用「${recipe.name}」版式（当前为免配音保留原声模式，如需 AI 配音可在顶部「配音/引擎配置」开启）`
        : `已套用「${recipe.name}」版式配方，左侧舞台已实时刷新`,
      "info",
      3200
    );
  };

  const applyBrandKit = kitId => {
    const kit = (settings?.all_brand_kits || []).find(k => k.id === kitId);
    if (!kit || !spec) return;
    updateSpec(d => {
      d.brand_kit_id = kit.id;
      d.canvas.bg_color = kit.bg_color;
      d.header_bar.theme = kit.header_theme;
      d.cover.theme = kit.header_theme;
      d.subtitles.style_preset = kit.subtitle_preset;
      d.subtitles.primary_color = kit.primary_color;
      d.subtitles.highlight_color = kit.highlight_color;
      if (kit.default_footer_text) {
        d.footer_bar.text = kit.default_footer_text;
        d.footer_bar.enabled = true;
      }
      if (kit.logo_path) {
        d.brand_assets.logo_path = kit.logo_path;
        d.brand_assets.logo_corner = kit.logo_corner || "top_right";
      }
      return d;
    });
  };

  const changeTargetPlatform = pf => {
    const sz = settings?.safe_zones?.[pf];
    updateSpec(d => {
      d.target_platform = pf;
      d.canvas.safe_zone = pf;
      if (sz) {
        d.header_bar.top_margin_pct = Number(Math.max(0.06, Number(sz.top_pct || 0.1)).toFixed(2));
        d.subtitles.y_pct = Number(Math.max(0.58, Math.min(0.84, 1 - Number(sz.bottom_pct || 0.22) - 0.04)).toFixed(2));
        if (sz.recommended_aspect && ASPECT_DIMS[sz.recommended_aspect]) {
          d.canvas.aspect = sz.recommended_aspect;
          const [w, h] = ASPECT_DIMS[sz.recommended_aspect];
          d.canvas.width = w;
          d.canvas.height = h;
        }
      }
      return d;
    });
  };

  const triggerRender = async (jobKind, specOverride = null, settingsOverride = null) => {
    const effSpec = specOverride || spec;
    const effSettings = settingsOverride || settings;
    if (!project?.id || !effSpec) return;

    const needsTts = effSpec.scenes?.some(
      s => s.enabled !== false && s.audio_mode === "tts_replace" && (s.narration?.text || "").trim()
    );
    if (needsTts && !effSettings?.resolved?.tts?.ready && jobKind !== "render_carousel") {
      setSetupReason("render_needs_tts");
      setPendingRenderKind(jobKind);
      setSetupOpen(true);
      return;
    }

    const startMap = {
      render_preview: "正在启动 5 秒极速样片合成…",
      render_video: "正在准备 1080p 成片渲染管线…",
      render_carousel: "正在排版高清图文轮播套图…",
      export_jianying: "正在生成剪映专业版多轨草稿…",
    };
    setNowTick(Date.now());
    setLiveJob({
      id: 0,
      project_id: project.id,
      job_kind: jobKind,
      status: "preparing",
      progress_pct: 3,
      stage_label: startMap[jobKind] || "正在提交任务…",
      started_at: new Date().toISOString(),
    });

    try {
      const res = await matrixApi(`/api/remix/projects/${project.id}/render`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          job_kind: jobKind,
          spec: effSpec,
        }),
      });
      setDirty(false);
      if (res.job) {
        setLiveJob(res.job);
        setJobs(prev => [res.job, ...prev.filter(x => x.id !== res.job.id)]);
      }
      const labelMap = {
        render_preview: "已开始合成 5 秒极速样片，上方可实时查看进度…",
        render_video: "已开始 1080p 成片渲染，上方可实时查看进度…",
        render_carousel: "已开始排版高清图文轮播套图…",
        export_jianying: "正在打包剪映专业版多轨本地草稿…",
      };
      matrixToast(labelMap[jobKind] || "任务已提交", "info", 2800);
    } catch (e) {
      setLiveJob(null);
      matrixToast("启动任务失败：" + e.message, "err", 5500);
    }
  };

  const convertSpecToOriginalAudio = baseSpec => {
    if (!baseSpec) return baseSpec;
    const draft = structuredClone(baseSpec);
    if (draft.timing_strategy === "match_narration") {
      draft.timing_strategy = "original_keep";
    }
    draft.scenes = (draft.scenes || []).map(s =>
      s.audio_mode === "tts_replace"
        ? { ...s, audio_mode: "original_keep", original_volume: s.original_volume > 0 ? s.original_volume : 1 }
        : s
    );
    return draft;
  };

  const handleSwitchOriginalAndRender = async () => {
    const resumeKind = pendingRenderKind || "render_video";
    setPendingRenderKind("");
    setSetupReason("");
    const nextSpec = convertSpecToOriginalAudio(spec);
    setSpec(nextSpec);
    setDirty(true);
    matrixToast("已将全部分镜切换为「保留原声」，立即开始合成成片！", "ok", 3200);
    await triggerRender(resumeKind, nextSpec, settings);
  };

  const handleSetupSaved = async (savedSettings, meta = {}) => {
    setSettings(savedSettings);
    if (meta?.keepOpen) {
      return;
    }
    const resumeKind = pendingRenderKind;
    setPendingRenderKind("");
    setSetupReason("");

    // 若用户选择了「免配音原声重制」(tts_enabled=false)，自动把当前工程中的 AI 配音分镜同步为「保留原声」
    if (!savedSettings?.tts_enabled && spec) {
      const hadTtsScenes = spec.scenes?.some(s => s.audio_mode === "tts_replace");
      const nextSpec = hadTtsScenes ? convertSpecToOriginalAudio(spec) : spec;
      if (hadTtsScenes) {
        setSpec(nextSpec);
        setDirty(true);
      }
      if (resumeKind) {
        matrixToast("已保存为「免配音原声重制」，立即开始合成成片！", "ok", 3200);
        await triggerRender(resumeKind, nextSpec, savedSettings);
        return;
      }
      matrixToast(
        hadTtsScenes
          ? "已保存为「免配音原声重制」并将分镜自动切为保留原声，现在可直接点击渲染成片！"
          : "视频二创配置已保存",
        "ok",
        3500
      );
      return;
    }

    if (savedSettings?.resolved?.tts?.ready && spec) {
      let nextSpec = spec;
      if (resumeKind) {
        matrixToast("TTS 配音配置已生效，立即开始合成！", "ok", 3000);
        await triggerRender(resumeKind, nextSpec, savedSettings);
        return;
      }
    }
    matrixToast("视频二创配音与渲染引擎配置已保存", "ok");
  };

  const cancelActiveJob = async () => {
    if (aiLiveStatus) {
      const wasAsr = aiLiveStatus.kind === "asr_transcribe";
      if (aiAbortRef.current) {
        aiAbortRef.current.abort();
        aiAbortRef.current = null;
        matrixToast(wasAsr ? "已取消当前语音识别请求" : "已取消当前 AI 编排请求", "info");
      }
      setAiLiveStatus(null);
      setDirectBusy(false);
      setAsrBusy(false);
      setPatchBusy(false);
      setVlmBusy("");
      return;
    }
    if (!liveJob?.id) return;
    try {
      await matrixApi(`/api/remix/jobs/${liveJob.id}/cancel`, { method: "POST" });
      setLiveJob(null);
      matrixToast("已中止当前二创任务并回收临时文件", "info");
    } catch (e) {
      matrixToast("取消失败：" + e.message, "err");
    }
  };

  const voiceCatalog = useMemo(() => buildRemixVoiceOptions(settings), [settings]);

  const isVideoProject = useMemo(() => {
    const scs = spec?.scenes || [];
    return scs.some(
      s => (s.visual?.kind || "video_clip") === "video_clip"
        && s.visual?.source_path
        && !String(s.visual.source_path).replace(/\\/g, "/").includes("replicated_seeds")
    );
  }, [spec?.scenes]);

  const projectHasSpeech = useMemo(() => {
    if (project?.has_transcript) return true;
    const scs = spec?.scenes || [];
    const titleNorms = new Set(
      [project?.title, spec?.project_title, spec?.header_bar?.title]
        .filter(Boolean)
        .map(t => String(t).replace(/\s+/g, "").toLowerCase())
    );
    const meaningful = scs
      .filter(s => s.enabled !== false)
      .map(s => String(s.narration?.text || "").trim())
      .filter(t => t && !titleNorms.has(t.replace(/\s+/g, "").toLowerCase()));
    return meaningful.length >= 2 || meaningful.reduce((sum, t) => sum + t.length, 0) >= 18;
  }, [project?.has_transcript, project?.title, spec?.project_title, spec?.header_bar?.title, spec?.scenes]);

  const projectUniformVoice = useMemo(() => {
    const scs = spec?.scenes || [];
    if (!scs.length) return "";
    const first = String(scs[0]?.narration?.voice || "").trim();
    return scs.every(s => String(s?.narration?.voice || "").trim() === first) ? first : "__mixed__";
  }, [spec?.scenes]);

  const triggerProjectTranscribe = async ({ force = false } = {}) => {
    if (!project?.id) return;
    const ctrl = new AbortController();
    aiAbortRef.current = ctrl;
    setAsrBusy(true);
    setNowTick(Date.now());
    setAiLiveStatus({
      kind: "asr_transcribe",
      pct: 10,
      label: force ? "正在重新抽取视频音频并识别原声字幕…" : "正在抽取视频音频并识别原声字幕…",
      startedAt: Date.now(),
    });
    try {
      const res = await matrixApi(`/api/remix/projects/${project.id}/transcribe`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: ctrl.signal,
        body: JSON.stringify({
          force: Boolean(force),
          spec: dirty && spec ? spec : null,
        }),
      });
      if (res.project) {
        setProject(res.project);
        if (res.project.spec) setSpec(res.project.spec);
        setDirty(false);
        const segCnt = res.segments_count || 0;
        const scCnt = res.scenes_count || res.project.spec?.scenes?.length || 0;
        matrixToast(
          res.reused
            ? `已自动复用本地转写缓存（${segCnt} 句时间戳 · ${scCnt} 段分镜），现在可直接渲染或一键改稿/译制！`
            : `原声字幕识别完成（${segCnt} 句时间戳 · ${scCnt} 段分镜），现在可直接渲染或一键改稿/译制！`,
          "ok",
          4800
        );
      }
    } catch (e) {
      if (e?.name !== "AbortError") {
        matrixToast("语音识别失败：" + e.message, "err", 6500);
      }
    } finally {
      aiAbortRef.current = null;
      setAsrBusy(false);
      setAiLiveStatus(null);
    }
  };

  const applyProjectVoice = async (nextVoice, { enableTts = false } = {}) => {
    if (!project?.id || !spec) return;
    const targetVoice = String(nextVoice || "").trim();
    try {
      const res = await matrixApi(`/api/remix/projects/${project.id}/voice`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          voice: targetVoice,
          enable_tts: Boolean(enableTts),
          spec,
        }),
      });
      if (res.project) {
        setProject(res.project);
        if (res.project.spec) setSpec(res.project.spec);
        setDirty(false);
      }
      const anyTtsNow = enableTts || (spec.scenes || []).some(s => s.audio_mode === "tts_replace");
      const vLbl = voiceCatalog.labelOf(targetVoice);
      matrixToast(
        anyTtsNow
          ? `已将全片 AI 配音音色切换为「${vLbl}」`
          : `已预设全片音色为「${vLbl}」（切至「AI配音」后即可试听与合成）`,
        "ok",
        3000
      );
    } catch (e) {
      matrixToast("切换工程音色失败：" + e.message, "err", 4500);
    }
  };

  const triggerAiDirector = async ({ localFast = false, styleOverride = "" } = {}) => {
    if (!project?.id) return;
    const chosenStyle = styleOverride || spec?.editing_style || "highlight_cut";

    // 若非本地极速模式且未配置 AI 渠道，自动无缝启用离线高可用智能重剪兜底并透明反馈
    const aiReady = Boolean(settings?.resolved?.director?.ready);
    const runAsLocal = localFast || !aiReady;

    const ctrl = new AbortController();
    aiAbortRef.current = ctrl;
    setDirectBusy(true);
    setNowTick(Date.now());
    setAiLiveStatus({
      kind: "ai_direct",
      pct: runAsLocal ? 35 : 8,
      label: runAsLocal
        ? "正在执行本地高光钩子提炼、双机位特写与混剪重排…"
        : `正在连接 AI 导演 (${settings?.resolved?.director?.model || "共享模型"}) 执行深度编排…`,
      startedAt: Date.now(),
    });
    try {
      if (dirty && spec) await saveProjectSpec(spec);
      const res = await matrixApi(`/api/remix/projects/${project.id}/ai-direct`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: ctrl.signal,
        body: JSON.stringify({
          recipe_id: spec?.recipe_id || "ai_narration_remix",
          editing_style: chosenStyle,
          local_fast: runAsLocal,
          target_platform: spec?.target_platform || "douyin",
          target_language: directLang,
          instruction: directInstruction.trim(),
        }),
      });
      if (res.project) {
        setProject(res.project);
        setSpec(res.project.spec);
        setDirty(false);
        setViewLevel("l2");
        const scCount = res.project.spec?.scenes?.length || 0;
        const usedFallback = Boolean(res.usage?.fallback);
        if (runAsLocal && !localFast && !aiReady) {
          matrixToast(`未配置大模型，已自动使用「本地智能快剪」生成 ${scCount} 段高光分镜！`, "ok", 4500);
        } else if (usedFallback) {
          matrixToast(`上游模型响应超时，已自动无缝降级为本地高可用快剪（共 ${scCount} 段）！`, "info", 5000);
        } else if (runAsLocal) {
          matrixToast(`极速智剪完成（共 ${scCount} 段镜头：已前置高光钩子并注入双机位切镜）！`, "ok", 4000);
        } else {
          matrixToast(`AI 导演已完成 ${scCount} 段深度编排！可直接点击顶部「5s 样片」或「渲染成片」`, "ok", 4500);
        }
      }
    } catch (e) {
      if (e?.name !== "AbortError") {
        matrixToast("编排失败：" + e.message, "err", 5500);
      }
    } finally {
      aiAbortRef.current = null;
      setDirectBusy(false);
      setAiLiveStatus(null);
    }
  };

  const submitAiPatch = async (customText = "") => {
    const instruction = (customText || patchInput).trim();
    if (!project?.id || !spec || !instruction) return;
    if (!settings?.resolved?.director?.ready) {
      matrixToast("请先配置可用的 AI 对话渠道后再使用自然语言修片", "info");
      setSetupReason("");
      setSetupOpen(true);
      return;
    }
    const ctrl = new AbortController();
    aiAbortRef.current = ctrl;
    setPatchBusy(true);
    setNowTick(Date.now());
    setAiLiveStatus({
      kind: "ai_patch",
      pct: 12,
      label: "AI 正在解析修片指令并生成非破坏预览…",
      startedAt: Date.now(),
    });
    try {
      const res = await matrixApi(`/api/remix/projects/${project.id}/ai-patch`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: ctrl.signal,
        body: JSON.stringify({
          instruction,
          spec,
        }),
      });
      setPendingPatch({
        summary: res.summary,
        ops: res.ops || [],
        preview_spec: res.preview_spec,
      });
      if (!customText) setPatchInput("");
    } catch (e) {
      if (e?.name !== "AbortError") {
        matrixToast("AI 局部修片请求失败：" + e.message, "err", 5000);
      }
    } finally {
      aiAbortRef.current = null;
      setPatchBusy(false);
      setAiLiveStatus(null);
    }
  };

  const confirmPendingPatch = async () => {
    if (!pendingPatch?.preview_spec) return;
    const nextSpec = pendingPatch.preview_spec;
    setSpec(nextSpec);
    setPendingPatch(null);
    await saveProjectSpec(nextSpec);
    matrixToast("已应用 AI 修改并刷新舞台预览", "ok");
  };

  const runVlmAssist = async action => {
    if (!project?.id) return;
    setVlmBusy(action);
    try {
      const res = await matrixApi(`/api/remix/projects/${project.id}/vlm-assist`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action, scene_id: activeSceneId }),
      });
      if (action === "pick_cover" && res.frame_sec !== undefined) {
        updateSpec(d => {
          d.cover.frame_sec = Number(res.frame_sec);
          if (res.headline) d.cover.headline = res.headline;
          return d;
        });
        matrixToast(`已定位最佳高表现力封面帧：${res.frame_sec}s`, "ok");
      } else if (action === "smart_reframe" && res.crop_x_bias !== undefined) {
        updateSpec(d => {
          d.scenes = (d.scenes || []).map(s => ({
            ...s,
            visual: { ...s.visual, crop_x_bias: Number(res.crop_x_bias) },
          }));
          return d;
        });
        matrixToast(`已完成主体横向居中校准（偏移 ${res.crop_x_bias}）`, "ok");
      } else if (action === "detect_subtitles" && res.erase_y_pct !== undefined) {
        updateSpec(d => {
          if (!d.subtitles.erase_original || d.subtitles.erase_original === "none") {
            d.subtitles.erase_original = "delogo_blur";
          }
          d.subtitles.erase_x_pct = Number(res.erase_x_pct ?? 0.04);
          d.subtitles.erase_y_pct = Number(res.erase_y_pct ?? 0.67);
          d.subtitles.erase_w_pct = Number(res.erase_w_pct ?? 0.92);
          d.subtitles.erase_h_pct = Number(res.erase_h_pct ?? 0.17);
          return d;
        });
        setStageMode("source");
        matrixToast(res.detail || "已自动定位原视频硬字幕区域并开启无痕擦除", "ok");
      } else if (action === "detect_watermark" && Array.isArray(res.masks) && res.masks.length) {
        updateSpec(d => {
          d.watermark_masks = res.masks;
          return d;
        });
        matrixToast(`已自动框定 ${res.masks.length} 处角标/水印模糊遮罩`, "ok");
      } else {
        matrixToast(res.detail || "视觉分析已完成", "info");
      }
    } catch (e) {
      matrixToast("视觉辅助未完成：" + e.message, "err");
    } finally {
      setVlmBusy("");
    }
  };

  const syncProjectState = useCallback(updatedProj => {
    if (!updatedProj) return;
    setProject(updatedProj);
    if (updatedProj.spec) setSpec(updatedProj.spec);
    setDirty(false);
    setStageMode("source");
  }, []);

  const handleUploadLocalFiles = async files => {
    if (!files?.length) return;
    // 若是从分镜台本打开的选择器，直接替换单段或批量铺入当前工程分镜
    if (pickerTargetScene && project?.id) {
      setReplacingMedia(true);
      try {
        const fd = new FormData();
        if (spec) fd.append("spec_json", JSON.stringify(spec));
        if (pickerTargetScene === "__all__" || files.length > 1) {
          files.forEach(f => fd.append("files", f));
          const res = await matrixApi(`/api/remix/projects/${project.id}/scenes/batch-broll`, {
            method: "POST",
            body: fd,
          });
          if (res.project) syncProjectState(res.project);
          matrixToast(`已将 ${res.files_count || files.length} 个素材自动铺入全部 ${res.filled_scenes || ""} 段分镜！`, "ok", 3500);
        } else {
          fd.append("file", files[0]);
          const res = await matrixApi(
            `/api/remix/projects/${project.id}/scenes/${encodeURIComponent(pickerTargetScene)}/broll`,
            { method: "POST", body: fd }
          );
          if (res.project) syncProjectState(res.project);
          setActiveSceneId(pickerTargetScene);
          matrixToast(`已将分镜画面替换为「${res.filename || files[0].name}」`, "ok", 3200);
        }
        setPickerOpen(false);
        setPickerTargetScene("");
      } catch (e) {
        matrixToast("替换分镜素材失败：" + e.message, "err", 4500);
      } finally {
        setReplacingMedia(false);
      }
      return;
    }

    setCreating(true);
    try {
      const fd = new FormData();
      files.forEach(f => fd.append("files", f));
      fd.append("target_platform", ctx.globalMode ? "douyin" : (ctx.platform || "douyin"));
      const res = typeof window.apiUploadWithProgress === "function"
        ? await window.apiUploadWithProgress("/api/remix/projects/upload", fd)
        : await matrixApi("/api/remix/projects/upload", { method: "POST", body: fd });
      setPickerOpen(false);
      setPickerTargetScene("");
      if (res.project?.id) {
        await loadSettingsAndList();
        await loadProjectDetail(res.project.id);
        matrixToast("已导入本地素材并创建二创工程", "ok");
      }
    } catch (e) {
      matrixToast("上传导入失败：" + e.message, "err");
    } finally {
      setCreating(false);
    }
  };

  const handlePickHubForScene = async it => {
    if (!it || !project?.id || !pickerTargetScene) return;
    setReplacingMedia(true);
    try {
      const applyAll = pickerTargetScene === "__all__";
      const targetId = applyAll ? (spec?.scenes?.[0]?.id || "sc_01") : pickerTargetScene;
      const res = await matrixApi(
        `/api/remix/projects/${project.id}/scenes/${encodeURIComponent(targetId)}/from-hub`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            source_kind: it.source_kind,
            source_id: Number(it.id),
            apply_all: applyAll,
            spec,
          }),
        }
      );
      if (res.project) syncProjectState(res.project);
      if (!applyAll) setActiveSceneId(targetId);
      setPickerOpen(false);
      setPickerTargetScene("");
      matrixToast(
        applyAll
          ? "已使用所选素材库作品自动铺满全部分镜画面！"
          : "已将该段分镜画面替换为所选素材库作品！",
        "ok",
        3200
      );
    } catch (e) {
      matrixToast("从素材库替换画面失败：" + e.message, "err", 4500);
    } finally {
      setReplacingMedia(false);
    }
  };

  const revealJobFile = async jobId => {
    try {
      await matrixApi(`/api/remix/jobs/${jobId}/reveal`, {
        method: "POST",
        headers: { "X-CreatorHub-Local-Action": "reveal" },
      });
      matrixToast("已在系统文件夹中定位该成品", "ok");
    } catch (e) {
      matrixToast("打开目录失败：" + e.message, "err");
    }
  };

  const latestPreviewJob = useMemo(
    () => jobs.find(j => j.job_kind === "render_preview" && j.status === "completed" && j.media_urls?.length),
    [jobs]
  );
  const latestFinalVideoJob = useMemo(
    () => jobs.find(j => j.job_kind === "render_video" && j.status === "completed" && j.media_urls?.length),
    [jobs]
  );
  const latestCarouselJob = useMemo(
    () => jobs.find(j => j.job_kind === "render_carousel" && j.status === "completed" && j.media_urls?.length),
    [jobs]
  );
  const latestCompletedAny = useMemo(
    () => jobs.find(j => j.status === "completed" && j.output_paths?.length),
    [jobs]
  );

  const sendFinishedToMatrixPublish = () => {
    const finJob = latestFinalVideoJob || latestCarouselJob;
    if (!finJob || !finJob.output_paths?.length) {
      matrixToast("请先点击「渲染高清成片」生成二创成品后，再一键带入矩阵群发", "info", 4000);
      return;
    }
    const isCarousel = finJob.job_kind === "render_carousel";
    const narrationBody = (spec?.scenes || [])
      .filter(s => s.enabled !== false && (s.narration?.text || "").trim())
      .map(s => s.narration.text.trim())
      .join("\n");
    const preset = {
      media_type: isCarousel ? "images" : "video",
      media_paths: finJob.output_paths,
      media_urls: finJob.output_paths.map((_, i) => "/api/matrix/media-hub/local-file?source_kind=remix&id=" + finJob.id + "&index=" + i),
      cover_path: finJob.cover_path || "",
      cover_preview_url: finJob.cover_url || "",
      title: (spec?.header_bar?.title || spec?.cover?.headline || spec?.project_title || "").slice(0, 40),
      desc: narrationBody || spec?.header_bar?.subtitle || spec?.project_title || "",
      topics: (spec?.subtitles?.highlight_keywords || []).slice(0, 5).join(", "),
      auto_variants: Boolean(spec?.variant_policy?.enabled),
    };
    window.__chPublishMediaPreset = preset;
    window.dispatchEvent(new CustomEvent("creatorhub:publish-preset", { detail: preset }));
    bridge?.navigate?.("publish", true);
    setTimeout(() => window.CreatorHubWorkbench?.showSection?.("publish", "matrix"), 0);
    matrixToast("已将二创成片、封面图与文案完整带入「矩阵多号群发」！", "ok", 4000);
  };

  const seekStageVideo = sec => {
    setStageMode("source");
    setTimeout(() => {
      const v = videoRef.current;
      if (v && Number.isFinite(Number(sec))) {
        try {
          v.currentTime = Math.max(0, Number(sec));
          v.play?.().catch(() => {});
        } catch (_) {}
      }
    }, 30);
  };

  const recipes = settings?.recipes || [];
  const customRecipesCount = recipes.filter(r => !r.builtin).length;
  const brandKits = settings?.all_brand_kits || [];
  const isJobRunning = Boolean(liveJob && ACTIVE_JOB_STATES.has(liveJob.status));
  const hasFinishedMedia = Boolean(latestFinalVideoJob || latestCarouselJob);
  const hasRealSourceVideo = useMemo(
    () => Boolean(
      project?.source_kind !== "multi"
      && (spec?.scenes || []).some(s => {
        const p = String(s.audio_source_path || s.visual?.source_path || "").toLowerCase();
        return /\.(mp4|mov|mkv|webm|avi|m4v)$/.test(p);
      })
    ),
    [project?.source_kind, spec?.scenes]
  );
  const hasComparableMedia = Boolean(
    hasRealSourceVideo && (latestFinalVideoJob || latestPreviewJob || latestCarouselJob)
  );
  const usesAiVoice = Boolean(spec?.scenes?.some(s => s.enabled !== false && s.audio_mode === "tts_replace"));

  const openCompareModal = useCallback(() => {
    const v = videoRef.current;
    const t = Number(v?.currentTime || 0);
    try { v?.pause?.(); } catch (_) {}
    setCompareSeedTime(Number.isFinite(t) && t > 0 ? t : 0);
    setCompareModalOpen(true);
  }, []);

  // 实时二创改造诊断指标：让用户渲染前一眼看清「动了哪些剪辑刀、浓缩了多少时长、原创度多高」
  const remixImpact = useMemo(() => {
    const enabled = (spec?.scenes || []).filter(s => s.enabled !== false);
    if (!enabled.length) return null;
    const fmtS = sec => {
      const n = Math.max(0, Math.round(Number(sec) || 0));
      return `${String(Math.floor(n / 60)).padStart(2, "0")}:${String(n % 60).padStart(2, "0")}`;
    };
    const estDur = enabled.reduce((acc, sc) => {
      const sp = Math.max(0.5, Number(sc.visual?.end_sec || 0) - Number(sc.visual?.start_sec || 0));
      return acc + sp / Math.max(0.5, Number(sc.visual?.speed || 1));
    }, 0);
    const maxEnd = Math.max(...enabled.map(s => Number(s.visual?.end_sec || 0)), 0);
    const srcDur = Math.max(Number(project?.source_duration_sec || 0), maxEnd, estDur);
    const condensePct = srcDur > 10 && estDur < srcDur * 0.88
      ? Math.round((1 - estDur / srcDur) * 100)
      : 0;
    const firstStart = Number(enabled[0]?.visual?.start_sec || 0);
    const hookMoved = firstStart >= 3.0;
    const closeupCnt = enabled.filter(
      s => (s.visual?.kind || "video_clip") === "video_clip"
        && (Number(s.visual?.zoom_ratio || 1) >= 1.05 || (s.visual?.ken_burns && s.visual.ken_burns !== "none"))
    ).length;
    const cardCnt = enabled.filter(s => s.visual?.kind === "title_card").length;
    const brollCnt = enabled.filter(s => {
      const sp = String(s.visual?.source_path || "").replace(/\\/g, "/");
      const ap = String(s.audio_source_path || "").replace(/\\/g, "/");
      return Boolean(
        (ap && !ap.includes("replicated_seeds") && sp && sp !== ap)
        || (sp && sp.includes("/broll/"))
      );
    }).length;
    const transCnt = enabled.slice(0, -1).filter(s => s.transition_out?.type && s.transition_out.type !== "none").length;
    const score =
      (condensePct >= 15 ? 2 : 0) +
      (hookMoved ? 2 : 0) +
      (closeupCnt >= 2 ? 2 : (closeupCnt === 1 ? 1 : 0)) +
      (cardCnt >= 1 ? 2 : 0) +
      (brollCnt >= 1 ? 2 : 0) +
      (usesAiVoice ? 3 : 0) +
      (transCnt >= 1 ? 1 : 0);

    const tier = score >= 5
      ? { label: "深度二创 · 高原创度", cls: "is-deep" }
      : score >= 2
        ? { label: "中度重剪", cls: "is-mid" }
        : { label: "基础包装（原片顺播）", cls: "is-light" };

    return {
      tier,
      score,
      srcClock: fmtS(srcDur),
      outClock: fmtS(estDur),
      condensePct,
      hookMoved,
      firstStart: Math.round(firstStart),
      closeupCnt,
      cardCnt,
      brollCnt,
      transCnt,
    };
  }, [spec?.scenes, project?.source_duration_sec, usesAiVoice]);

  const openRecipeCreatorFromSpec = () => {
    setRecipeEditTarget(null);
    setRecipeSeedFromSpec(true);
    setRecipeModalOpen(true);
  };

  const openRecipeManager = (targetRecipe = null) => {
    setRecipeEditTarget(targetRecipe);
    setRecipeSeedFromSpec(false);
    setRecipeModalOpen(true);
  };

  const filteredHomeProjects = useMemo(() => {
    const q = homeQuery.trim().toLowerCase();
    if (!q) return projects;
    return projects.filter(p => {
      const pfName = PF_MAP[p.target_platform]?.name || PF_MAP[p.platform]?.name || "";
      return `${p.title || ""} ${p.aspect || ""} ${pfName}`.toLowerCase().includes(q);
    });
  }, [projects, homeQuery]);

  const isEditing = Boolean(project && spec);
  const mgReadyCount = Number(settings?.resolved?.mediagen?.ready_count || 0);
  const engineReady = Boolean(settings?.resolved?.tts?.ready || mgReadyCount > 0);

  return (
    <div className={`rx-studio-shell ${isEditing && viewLevel === "canvas" ? "is-canvas-mode" : ""}`}>
      {/* Structured Studio Command Bar */}
      <div className="rx-topbar" role="region" aria-label="视频二创主控栏">
        <div className="rx-topbar-row1">
          <div className="rx-topbar-left">
            {isEditing && (
              <button
                type="button"
                className="ghost sm rx-compact-btn rx-home-back-btn"
                onClick={closeProjectToHome}
                title="退出当前工程并返回二创工坊首页（改动会自动保存，不会删除工程）"
              >
                <Icon name="back" />
                <span>首页</span>
              </button>
            )}

            <div className="rx-proj-select-wrap">
              <SelectBox
                full
                value={project?.id ? String(project.id) : ""}
                onChange={val => val && switchProject(Number(val))}
                placeholder={projects.length ? (isEditing ? "切换二创工程…" : "快速打开历史工程…") : "暂无工程"}
                ariaLabel="切换二创工程"
                prefixIcon="film"
                options={projects.map(p => ({
                  value: String(p.id),
                  label: `${p.title} (${p.aspect || "9:16"})`,
                }))}
              />
            </div>

            {isEditing && (
              <button
                type="button"
                className="ghost sm rx-icon-danger-btn"
                disabled={isJobRunning || deletingProj}
                onClick={() => openDeleteConfirm(project)}
                title="删除当前二创工程"
                aria-label="删除当前二创工程"
              >
                <Icon name="trash" />
              </button>
            )}

            <button
              type="button"
              className="ghost sm rx-compact-btn"
              disabled={creating}
              onClick={() => {
                setPickerTargetScene("");
                setPickerOpen(true);
              }}
            >
              <Icon name="plus" /><span>{creating ? "创建中…" : "选素材"}</span>
            </button>

            <button
              type="button"
              className="ghost sm rx-compact-btn rx-topbar-compare-btn"
              onClick={() => {
                setReplicateRef(null);
                setReplicateOpen(true);
              }}
              title="拆解参考爆款视频的钩子与分镜节奏骨架，结合新主题与自有素材生成原创视频"
            >
              <Icon name="sparkles" /><span>复刻爆款</span>
            </button>
          </div>

          {isEditing ? (
            <div key="editing-tabs" ref={levelSegRef} className="rx-level-seg" role="tablist" aria-label="编辑视图切换">
              <button
                type="button"
                role="tab"
                aria-selected={viewLevel === "l1"}
                className={viewLevel === "l1" ? "active" : ""}
                onClick={() => setViewLevel("l1")}
                title="切换到版式配方、标题栏、字幕样式与全局音频设置"
              >
                <span>版式与配方</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={viewLevel === "l2"}
                className={viewLevel === "l2" ? "active" : ""}
                onClick={() => setViewLevel("l2")}
                title="切换到逐镜台本、画面替换、单镜 AI 生片与字幕导入导出"
              >
                <span>分镜台本 ({spec.scenes?.length || 0})</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={viewLevel === "canvas"}
                className={viewLevel === "canvas" ? "active" : ""}
                onClick={() => setViewLevel("canvas")}
                title="即梦 / 可灵 / MiniMax H3 无限节点工作流画布：自由连线首尾帧、角色参考图、多模型并行抽卡并一键回写合成"
              >
                <Icon name="network" />
                <span>API 画布</span>
              </button>
            </div>
          ) : (
            <div key="home-actions" className="rx-topbar-right">
              <button
                type="button"
                className="ghost sm rx-compact-btn"
                onClick={() => setAssetVaultOpen(true)}
                title="管理跨工程复用的角色定妆图、产品主体图与固定场景资产库"
              >
                <Icon name="layers" /><span>资产库</span>
              </button>

              <button
                type="button"
                className="ghost sm rx-compact-btn"
                onClick={() => setBrandKitOpen(true)}
                title="管理品牌视觉套件与清理本地缓存"
              >
                <Icon name="palette" /><span>品牌</span>
              </button>

              <button
                type="button"
                className="ghost sm rx-compact-btn"
                onClick={() => {
                  setSetupReason("");
                  setPendingRenderKind("");
                  setSetupOpen(true);
                }}
                title="配置 AI 视频/生图（即梦 / 可灵 / MiniMax H3）、AI 配音、导演脚本与渲染加速"
              >
                <span className={`rx-mini-dot ${engineReady ? "is-ok" : ""}`} />
                <Icon name="settings" />
                <span>{mgReadyCount > 0 ? `引擎设置 (${mgReadyCount}路视频)` : "引擎设置"}</span>
              </button>
            </div>
          )}
        </div>

        {isEditing && viewLevel !== "canvas" && (
          <div className="rx-topbar-row2">
            <div className="rx-topbar-utils">
              <button
                type="button"
                className="ghost sm rx-compact-btn"
                onClick={() => {
                  setToolkitTab("highlights");
                  setToolkitOpen(true);
                }}
                title="打开通用创作工具箱：长视频拆高光切片、纯画面抽帧写解说、本地素材库智能配画、黄金前3秒多钩子裂变"
              >
                <Icon name="grid" /><span>工具箱</span>
              </button>

              <SelectBox
                value={spec.target_platform || "douyin"}
                onChange={changeTargetPlatform}
                ariaLabel="目标发布平台与安全区"
                options={PLATFORMS.map(p => ({ value: p.id, label: `适配 ${p.name}`, dot: p.color }))}
              />

              <button
                type="button"
                className="ghost sm rx-compact-btn"
                onClick={() => setAssetVaultOpen(true)}
                title="管理跨工程复用的角色定妆图、产品主体图与固定场景资产库"
              >
                <Icon name="layers" /><span>资产库</span>
              </button>

              <button
                type="button"
                className="ghost sm rx-compact-btn"
                onClick={() => setBrandKitOpen(true)}
                title="管理品牌视觉套件与清理本地缓存"
              >
                <Icon name="palette" /><span>品牌</span>
              </button>

              <button
                type="button"
                className="ghost sm rx-compact-btn"
                onClick={() => {
                  setSetupReason("");
                  setPendingRenderKind("");
                  setSetupOpen(true);
                }}
                title="配置 AI 视频/生图（即梦 / 可灵 / MiniMax H3）、AI 配音、导演脚本与渲染加速"
              >
                <span className={`rx-mini-dot ${engineReady ? "is-ok" : ""}`} />
                <Icon name="settings" />
                <span>{mgReadyCount > 0 ? `引擎 (${mgReadyCount}路视频)` : "引擎设置"}</span>
              </button>
            </div>

            <div className="rx-topbar-pipeline">
              {dirty && !saving ? (
                <button
                  type="button"
                  className="rx-dirty-save-btn"
                  onClick={() => saveProjectSpec(spec)}
                  title="点击立即保存当前工程修改（默认 1.5 秒自动保存）"
                >
                  <Icon name="save" />
                  <span>立即保存</span>
                </button>
              ) : (
                <span className="rx-autosave-hint" title="所有改动均会自动保存">
                  {saving ? "保存中…" : "✓ 已保存"}
                </span>
              )}
              <button
                type="button"
                className="ghost sm rx-compact-btn"
                disabled={isJobRunning}
                onClick={() => triggerRender("render_preview")}
                title="花几秒钟试看前 5 秒真实合成效果，满意再出完整成片"
              >
                <Icon name="play" /><span>试看 5 秒</span>
              </button>
              {hasComparableMedia && (
                <button
                  type="button"
                  className="ghost sm rx-compact-btn rx-topbar-compare-btn"
                  onClick={openCompareModal}
                  title="打开双屏同播或卷帘滑块，直观对比原片与二创成片效果"
                >
                  <Icon name="eye" /><span>原片对比</span>
                </button>
              )}
              <button
                type="button"
                className="ghost sm rx-compact-btn"
                disabled={isJobRunning}
                onClick={() => triggerRender("export_jianying")}
                title="导出剪映专业版多轨本地工程"
              >
                <Icon name="layers" /><span>剪映草稿</span>
              </button>
              <button
                type="button"
                className="sm rx-btn-render"
                disabled={isJobRunning}
                onClick={() => triggerRender(spec.output_mode === "carousel" ? "render_carousel" : "render_video")}
              >
                <Icon name="bolt" />
                <span>{spec.output_mode === "carousel" ? "生成图文" : "渲染成片"}</span>
              </button>
              <button
                type="button"
                className={`sm rx-btn-publish ${hasFinishedMedia ? "is-ready" : ""}`}
                onClick={sendFinishedToMatrixPublish}
                title="将渲染完成的二创成片、封面图与文案送入矩阵群发"
              >
                <Icon name="send" />
                <span>去群发</span>
              </button>
            </div>
          </div>
        )}
      </div>

      {/* Unified Live Render & AI Director Progress Strip */}
      {(isJobRunning || aiLiveStatus) && (() => {
        const activePct = aiLiveStatus
          ? Math.round(Number(aiLiveStatus.pct || 8))
          : Math.round(Number(liveJob?.progress_pct || 4));
        const activeLabel = aiLiveStatus
          ? aiLiveStatus.label
          : (liveJob?.stage_label || "正在执行二创合成…");
        const startTs = aiLiveStatus
          ? aiLiveStatus.startedAt
          : (liveJob?.started_at ? Date.parse(liveJob.started_at) : nowTick);
        const elapsedS = Number.isFinite(startTs) ? Math.max(0, Math.floor((nowTick - startTs) / 1000)) : 0;

        return (
          <div className="rx-live-job-bar" role="status" aria-live="polite">
            <div className="rx-live-job-info">
              <span className="dot live" />
              <b>{activeLabel}</b>
              <span className="mut progress-num">
                {activePct}%{elapsedS > 0 ? ` · 已用 ${elapsedS}s` : ""}
              </span>
            </div>
            <div className="progress-track is-compact" style={{ flex: 1, maxWidth: "420px" }}>
              <div className="progress-fill" style={{ width: `${Math.max(5, Math.min(100, activePct))}%` }} />
            </div>
            {(aiLiveStatus || liveJob?.id > 0) && (
              <button type="button" className="ghost sm danger" onClick={cancelActiveJob}>
                {aiLiveStatus ? (aiLiveStatus.kind === "asr_transcribe" ? "取消识别" : "取消编排") : "取消渲染"}
              </button>
            )}
          </div>
        );
      })()}

      {/* Studio Home Lobby (Empty Onboarding + Recent Projects Grid) */}
      {!isEditing ? (
        <div className="rx-home-shell">
          <div
            className={`rx-empty-hero ${projects.length > 0 ? "is-compact" : ""} ${homeDragOver ? "is-drag-over" : ""}`}
            onDragOver={e => {
              if (Array.from(e.dataTransfer?.types || []).includes("Files")) {
                e.preventDefault();
                e.dataTransfer.dropEffect = "copy";
                if (!homeDragOver) setHomeDragOver(true);
              }
            }}
            onDragLeave={e => {
              if (!e.currentTarget.contains(e.relatedTarget)) {
                setHomeDragOver(false);
              }
            }}
            onDrop={e => {
              const fs = Array.from(e.dataTransfer?.files || []).filter(
                f => f.type.startsWith("video/") || f.type.startsWith("image/") || /\.(mp4|mov|mkv|webm|avi|m4v|jpg|jpeg|png|webp)$/i.test(f.name)
              );
              setHomeDragOver(false);
              if (fs.length) {
                e.preventDefault();
                handleUploadLocalFiles(fs);
              }
            }}
          >
            <div className="rx-empty-card">
              <div className="rx-empty-head">
                <span className="rx-empty-ic" aria-hidden="true"><Icon name="film" /></span>
                <div className="rx-empty-copy">
                  <h3>{homeDragOver ? "松开鼠标，立即导入本地素材创建二创工程" : "开启全平台视频二创与出海译制闭环"}</h3>
                  <p>
                    {projects.length > 0
                      ? "选素材开剪、一键复刻爆款，或直接将本地视频 / 图片拖放到此处立即创建工程。"
                      : "无需安装复杂剪辑软件，0 配置即可完成横转竖高斯模糊标题框、平台安全区防遮挡字幕、BGM 自动侧链闪避混音与剪映草稿导出。"}
                  </p>
                </div>
              </div>
              <div className="rx-empty-actions">
                <div className="rx-empty-actions-primary">
                  <button
                    type="button"
                    className="rx-hero-btn-primary"
                    disabled={creating}
                    onClick={() => {
                      setPickerTargetScene("");
                      setPickerOpen(true);
                    }}
                  >
                    <Icon name="image" /><span>从汇总预览库选素材二创</span>
                  </button>
                  <button
                    type="button"
                    className="ghost rx-hero-btn-tinted"
                    disabled={creating}
                    onClick={() => {
                      setReplicateRef(null);
                      setReplicateOpen(true);
                    }}
                  >
                    <Icon name="sparkles" /><span>一键复刻爆款（100% 原创）</span>
                  </button>
                </div>
                <div className="rx-empty-actions-secondary">
                  <label className={`rx-upload-hero-btn rx-hero-btn-secondary ${creating ? "is-disabled" : ""}`}>
                    <input
                      type="file"
                      multiple
                      accept="video/*,image/*"
                      disabled={creating}
                      onChange={e => {
                        const fs = Array.from(e.target.files || []);
                        e.target.value = "";
                        if (fs.length) handleUploadLocalFiles(fs);
                      }}
                    />
                    <Icon name="upload" /><span>{creating ? "正在导入素材…" : "直接上传本地视频 / 图集"}</span>
                  </label>
                  <button type="button" className="ghost rx-hero-btn-secondary" onClick={() => setSetupOpen(true)}>
                    <Icon name="settings" /><span>配置配音与硬件加速</span>
                  </button>
                </div>
              </div>
              {projects.length === 0 && (
                <div className={`rx-empty-drop-hint ${homeDragOver ? "is-active" : ""}`}>
                  <Icon name="upload" />
                  <span>{homeDragOver ? "松开鼠标即可导入并创建二创工程" : "支持直接将本地视频或图片拖放到此区域立即开剪"}</span>
                </div>
              )}
            </div>
          </div>

          {projects.length > 0 && (
            <section className="rx-home-projects" aria-label="最近二创工程列表">
              <div className="rx-home-proj-head">
                <div className="rx-panel-title-wrap">
                  <b>最近二创工程</b>
                  <span className="rx-sub-count">共 {projects.length} 个工程 · 点击卡片继续编辑</span>
                </div>
                {projects.length >= 5 && (
                  <label className="rx-home-search">
                    <Icon name="search" />
                    <input
                      type="search"
                      value={homeQuery}
                      onChange={e => { setHomeQuery(e.target.value); setHomePage(1); }}
                      placeholder="搜索工程标题或平台…"
                    />
                  </label>
                )}
              </div>

              {filteredHomeProjects.length === 0 ? (
                <div className="mx-empty-compact">未找到匹配「{homeQuery}」的二创工程</div>
              ) : (() => {
                const pagedHome = paginateSlice(filteredHomeProjects, homePage, homePageSize);
                return (
                  <>
                    <div className="rx-home-proj-grid">
                      {pagedHome.items.map(p => {
                    const pfKey = p.target_platform || p.platform || "douyin";
                    const pfMeta = PF_MAP[pfKey] || { short: pfKey, color: "#64748b" };
                    const hasOut = Boolean(p.last_output_path);
                    const statusLabel = hasOut
                      ? (p.output_mode === "carousel" ? "已出图文" : "已出片")
                      : "草稿";
                    return (
                      <div
                        key={p.id}
                        role="button"
                        tabIndex={0}
                        className="rx-home-proj-card"
                        onClick={() => loadProjectDetail(p.id)}
                        onKeyDown={e => {
                          if (e.key === "Enter" || e.key === " ") {
                            e.preventDefault();
                            loadProjectDetail(p.id);
                          }
                        }}
                      >
                        <div className="rx-home-proj-thumb">
                          <RemixProjectThumb proj={p} />
                          <span className="rx-proj-aspect-tag">{p.aspect || "9:16"}</span>
                          <span className={`rx-proj-status-tag ${hasOut ? "is-ready" : ""}`}>
                            {statusLabel}
                          </span>
                          <button
                            type="button"
                            className="rx-proj-del-btn"
                            title="删除该工程"
                            aria-label={`删除工程 ${p.title}`}
                            onClick={e => {
                              e.stopPropagation();
                              openDeleteConfirm(p);
                            }}
                          >
                            <Icon name="trash" />
                          </button>
                        </div>
                        <div className="rx-home-proj-meta">
                          <b title={p.title}>{p.title || `工程 #${p.id}`}</b>
                          <div className="rx-home-proj-sub">
                            <span className="rx-home-proj-pf">
                              <i style={{ background: pfMeta.color }} aria-hidden="true" />
                              {pfMeta.short}
                            </span>
                            <span>{p.scenes_count || 0} 镜</span>
                            <span className="rx-home-proj-time">{fmtShortTime(p.updated_at || p.created_at)}</span>
                          </div>
                        </div>
                      </div>
                    );
                  })}
                    </div>
                    <RichPager
                      page={pagedHome.page}
                      pages={pagedHome.pages}
                      total={pagedHome.total}
                      pageSize={pagedHome.pageSize}
                      pageSizes={[12, 24, 48]}
                      unitLabel="个工程"
                      ariaLabel="二创工程分页"
                      onPage={setHomePage}
                      onPageSize={nextSize => {
                        setHomePageSize(nextSize);
                        setHomePage(1);
                      }}
                    />
                  </>
                );
              })()}
            </section>
          )}
        </div>
      ) : viewLevel === "canvas" ? (
        <RemixCanvas
          projectId={project.id}
          projectTitle={spec.project_title}
          spec={spec}
          settings={settings}
          onOpenSettings={() => {
            setSetupReason("");
            setPendingRenderKind("");
            setSetupFocus("mediagen");
            setSetupOpen(true);
          }}
          onProjectSynced={syncProjectState}
          onSyncAndRender={(syncedProj, renderKind) => {
            syncProjectState(syncedProj);
            setViewLevel("l2");
            triggerRender(renderKind, syncedProj?.spec || null);
          }}
        />
      ) : (
        /* Main Two/Three-Column Studio Body */
        <div className="rx-main-grid">
          {/* Left Column: Proportional WYSIWYG Stage */}
          <RemixStage
            project={project}
            spec={spec}
            onUpdateSpec={updateSpec}
            safeZones={settings?.safe_zones}
            activeSceneId={activeSceneId}
            videoRef={videoRef}
            stageMode={stageMode}
            setStageMode={setStageMode}
            previewUrl={latestPreviewJob?.media_urls?.[0] || ""}
            finalUrl={latestFinalVideoJob?.media_urls?.[0] || ""}
            carouselUrls={latestCarouselJob?.media_urls || []}
            latestCompletedJob={latestCompletedAny}
            onRevealOutput={revealJobFile}
            onOpenCompareModal={openCompareModal}
            compareModalOpen={compareModalOpen}
            allowVideoCompare={hasRealSourceVideo}
            onSetCoverFrame={sec => {
              updateSpec(d => {
                d.cover.frame_sec = sec;
                return d;
              });
              matrixToast(`已将 ${sec}s 设为成片封面截取帧`, "ok", 2200);
            }}
          />

          {/* Right Column: Recipe Layout / Storyboard Editor + Conversational AI Patch Bar */}
          <section className="rx-editor-col" aria-label="二创参数与分镜编辑区">
            {/* Real-Time Remix Modification Feedback Bar */}
            {remixImpact && (
              <div className="rx-impact-strip" role="status" aria-label="当前二创改造度实时反馈">
                <span className={`rx-impact-badge ${remixImpact.tier.cls}`}>
                  {remixImpact.tier.label}
                </span>
                <div className="rx-impact-metrics">
                  <span>
                    {remixImpact.condensePct > 0
                      ? `✂️ 时长浓缩 ${remixImpact.srcClock} → ${remixImpact.outClock} (-${remixImpact.condensePct}%)`
                      : `⏱ 预计成片 ${remixImpact.outClock}`}
                  </span>
                  {remixImpact.hookMoved && (
                    <span>⚡ 已前置 {remixImpact.firstStart}s 高潮做钩子</span>
                  )}
                  {remixImpact.closeupCnt > 0 && (
                    <span>🎥 {remixImpact.closeupCnt} 处远近景切镜</span>
                  )}
                  {remixImpact.cardCnt > 0 && (
                    <span>✦ {remixImpact.cardCnt} 张大字金句卡</span>
                  )}
                  {remixImpact.brollCnt > 0 && (
                    <span>🖼 {remixImpact.brollCnt} 段插播画面</span>
                  )}
                  {remixImpact.transCnt > 0 && (
                    <span>🎞 {remixImpact.transCnt} 处平滑转场</span>
                  )}
                  <span>{usesAiVoice ? "🎙 AI 配音替换原声" : "🔊 保留原声（自动稳音）"}</span>
                </div>
                {remixImpact.score < 2 && (
                  <button
                    type="button"
                    className="ghost sm rx-compact-btn rx-impact-upgrade-btn"
                    disabled={directBusy || isJobRunning}
                    onClick={() => triggerAiDirector({ localFast: true, styleOverride: "deep_mashup" })}
                    title="0 秒自动提炼高潮钩子前置、双机位远近切镜、插入章节观点卡与丝滑转场"
                  >
                    <Icon name="bolt" />
                    <span>一键升级深度混剪</span>
                  </button>
                )}
              </div>
            )}

            <div className="rx-editor-scroll">
              {viewLevel === "l1" ? (
                <div className="rx-l1-stack">
                  {/* 1. Scene Recipe Library + Dedicated AI Director Strip */}
                  <div className="rx-panel-card">
                    <div className="rx-panel-head">
                      <div className="rx-panel-title-wrap">
                        <b>场景配方</b>
                        <span className="rx-sub-count">点选即套用{customRecipesCount > 0 ? ` · 自定义 ${customRecipesCount}` : ""}</span>
                      </div>
                      <div className="rx-panel-actions">
                        <button
                          type="button"
                          className="ghost sm rx-compact-btn"
                          onClick={() => {
                            updateSpec(d => {
                              d.header_bar.enabled = false;
                              d.footer_bar.enabled = false;
                              d.canvas.fit_mode = "center_crop";
                              (d.scenes || []).forEach(sc => {
                                if (sc.callout) sc.callout.enabled = false;
                              });
                              return d;
                            });
                            setStageMode("source");
                            matrixToast("已切换为「纯净无框画布」：仅保留全屏画面与自由字幕，随时可在左侧画布按需开启图层", "ok", 3000);
                          }}
                          title="关掉预设标题框、底栏与贴纸，回到最干净的全屏原画+自由字幕模式"
                        >
                          <span>纯净无框</span>
                        </button>
                        <button
                          type="button"
                          className="ghost sm rx-compact-btn"
                          onClick={openRecipeCreatorFromSpec}
                          title="将当前画幅、皮肤、字幕位置与音源设置一键保存为可复用的专属配方"
                        >
                          <Icon name="save" /><span>存为配方</span>
                        </button>
                        <button
                          type="button"
                          className="ghost sm rx-compact-btn"
                          onClick={() => openRecipeManager(null)}
                          title="新建、编辑、克隆或导入导出自定义场景配方与 AI 导演提示词"
                        >
                          <Icon name="plus" /><span>管理配方</span>
                        </button>
                      </div>
                    </div>

                    <div className="rx-recipe-grid">
                      {recipes.map(rc => {
                        const active = spec.recipe_id === rc.id;
                        return (
                          <div
                            key={rc.id}
                            role="button"
                            tabIndex={0}
                            className={`rx-recipe-card ${active ? "active" : ""}`}
                            onClick={() => applyRecipeCard(rc)}
                            onKeyDown={e => {
                              if (e.key === "Enter" || e.key === " ") {
                                e.preventDefault();
                                applyRecipeCard(rc);
                              }
                            }}
                          >
                            <div className="rx-recipe-top">
                              <b>{rc.name}</b>
                              <div className="rx-recipe-tags">
                                {!rc.builtin && (
                                  <button
                                    type="button"
                                    className="rx-recipe-edit-ic"
                                    title="编辑此自定义配方"
                                    onClick={e => {
                                      e.stopPropagation();
                                      openRecipeManager(rc);
                                    }}
                                  >
                                    <Icon name="edit" />
                                  </button>
                                )}
                                {rc.badge && (
                                  <span className={`rx-recipe-badge ${!rc.builtin ? "custom" : (rc.requires_tts ? "ai" : "free")}`}>
                                    {rc.badge}
                                  </span>
                                )}
                              </div>
                            </div>
                            <p>{rc.description}</p>
                          </div>
                        );
                      })}
                    </div>

                    {/* Dedicated AI Director + Editing Depth Strategy Action Bar */}
                    <div className="rx-director-strip">
                      {isVideoProject && (
                        <div className={`rx-asr-notice ${projectHasSpeech ? "is-ready" : "is-missing"}`}>
                          <div className="rx-asr-notice-copy">
                            <Icon name={projectHasSpeech ? "check" : "captions"} />
                            <span>
                              {projectHasSpeech ? (
                                <>
                                  <b>已关联真实口播逐字稿</b>
                                  {project?.transcript_segments_count > 0
                                    ? `（${project.transcript_segments_count} 句精确时间戳，字幕将严格对齐原话）`
                                    : "（可直接一键改稿、出海译制或渲染成片）"}
                                </>
                              ) : (
                                <>
                                  <b>尚未识别该视频人声逐字稿</b> — 先识别原声字幕再改稿/译制，避免 AI 凭文件名臆测内容
                                </>
                              )}
                            </span>
                          </div>
                          <div className="rx-asr-notice-acts">
                            {!projectHasSpeech && (
                              <button
                                type="button"
                                className="ghost sm rx-compact-btn"
                                onClick={() => {
                                  window.CreatorHubBridge?.navigate?.("settings", true);
                                  requestAnimationFrame(() => {
                                    window.CreatorHubWorkbench?.showSection?.("settings", "transcript");
                                  });
                                }}
                                title="前往【设置 → 文案提取】配置硅基流动 SenseVoice / 本地 Whisper / 百炼 Qwen-Omni"
                              >
                                <Icon name="settings" />
                                <span>配置 ASR</span>
                              </button>
                            )}
                            <button
                              type="button"
                              className={`${projectHasSpeech ? "ghost" : ""} sm rx-compact-btn`}
                              disabled={asrBusy || directBusy || isJobRunning}
                              onClick={() => triggerProjectTranscribe({ force: projectHasSpeech })}
                              title="调用语音转写接口识别当前视频人声，自动按停顿切分精确字幕分镜"
                            >
                              <Icon name={projectHasSpeech ? "refresh" : "captions"} />
                              <span>
                                {asrBusy
                                  ? `识别中 (${Math.round(aiLiveStatus?.pct || 10)}%)…`
                                  : (projectHasSpeech ? "重新识别" : "识别原声字幕")}
                              </span>
                            </button>
                          </div>
                        </div>
                      )}

                      <div className="rx-director-copy">
                        <span className="rx-director-ic"><Icon name="sparkles" /></span>
                        <div>
                          <b>一键自动重剪与改稿（第 2 步核心操作）</b>
                          <small className="mut">
                            选好剪辑力度后点右侧按钮，自动把精彩片段提到开头、切远近景、加金句卡并改写/翻译台词
                          </small>
                        </div>
                      </div>

                      <div className="rx-ai-direct-bar">
                        <div className="rx-pill-group" role="group" aria-label="剪辑动刀深度">
                          {[
                            { id: "full_polish", label: "保留全片", tip: "不删减原视频时长，只升级标题框与字幕样式" },
                            { id: "highlight_cut", label: "精华快剪", tip: "挑精彩片段放前 3 秒吸引停留 + 删废话浓缩 + 远近景切换" },
                            { id: "deep_mashup", label: "深度混剪", tip: "精华快剪 + 自动穿插大字金句卡 + 平滑转场 + 电影调色" },
                          ].map(st => (
                            <button
                              key={st.id}
                              type="button"
                              title={st.tip}
                              className={(spec.editing_style || "highlight_cut") === st.id ? "active" : ""}
                              onClick={() => updateSpec(d => { d.editing_style = st.id; return d; })}
                            >
                              {st.label}
                            </button>
                          ))}
                        </div>

                        <SelectBox
                          value={directLang}
                          onChange={setDirectLang}
                          ariaLabel="AI 导演目标语种"
                          options={[
                            { value: "zh", label: "中文口播改写" },
                            { value: "en", label: "English 出海译制" },
                            { value: "ja", label: "日本語 译制" },
                            { value: "es", label: "Español 西语译制" },
                            { value: "ko", label: "한국어 韩语译制" },
                          ]}
                        />

                        <button
                          type="button"
                          className="ghost sm rx-compact-btn"
                          disabled={directBusy || asrBusy || isJobRunning}
                          onClick={() => triggerAiDirector({ localFast: true })}
                          title="不改写文案、无需等待大模型，0 秒直接完成画面钩子前置与远近景混剪"
                        >
                          <Icon name="bolt" />
                          <span>仅快剪画面</span>
                        </button>

                        <button
                          type="button"
                          className="sm"
                          disabled={directBusy || asrBusy || isJobRunning}
                          onClick={() => triggerAiDirector({ localFast: false })}
                          title="自动完成分镜重剪 + 口播改写/多语种翻译（未配模型时也会自动完成智能重剪）"
                        >
                          <Icon name="sparkles" />
                          <span>{directBusy ? `正在编排 (${Math.round(aiLiveStatus?.pct || 8)}%)…` : "一键智能剪辑改稿"}</span>
                        </button>
                      </div>

                      {(voiceCatalog.customCount > 0 || usesAiVoice || settings?.tts_enabled) && (
                        <div className="rx-voice-strip">
                          <span className="rx-vis-lbl">全片配音音色</span>
                          <div className="rx-voice-strip-ctrl">
                            <SelectBox
                              full
                              value={projectUniformVoice}
                              onChange={val => {
                                if (val === "__mixed__") return;
                                applyProjectVoice(val, { enableTts: false });
                              }}
                              ariaLabel="选择当前工程配音音色"
                              options={
                                projectUniformVoice === "__mixed__"
                                  ? [{ value: "__mixed__", label: "当前为多音色混排（点选统一全片）" }, ...voiceCatalog.options]
                                  : voiceCatalog.options
                              }
                            />
                            {!usesAiVoice && (
                              <button
                                type="button"
                                className="ghost sm rx-compact-btn"
                                onClick={() => applyProjectVoice(
                                  projectUniformVoice === "__mixed__" ? "" : projectUniformVoice,
                                  { enableTts: true }
                                )}
                                title="将全部分镜切换为使用所选 AI 音色替换原声"
                              >
                                <span>全片启用 AI 配音</span>
                              </button>
                            )}
                          </div>
                        </div>
                      )}

                      <div className="rx-director-custom-row">
                        <input
                          value={directInstruction}
                          onChange={e => setDirectInstruction(e.target.value)}
                          disabled={directBusy}
                          placeholder="自定义编导要求（选填）：如「控制在35秒内、保留行业术语、用第一人称干货口吻、分4镜讲透」…"
                        />
                      </div>
                    </div>

                    {(directBusy || asrBusy) && aiLiveStatus && (
                      <div className="rx-ai-live-banner" style={{ marginTop: "10px", marginBottom: 0 }} role="status">
                        <div className="rx-ai-live-head">
                          <span className="dot live" />
                          <b>{aiLiveStatus.label}</b>
                          <span className="mut" style={{ marginLeft: "auto", fontFamily: "var(--mono)", fontSize: "12px" }}>
                            {Math.round(aiLiveStatus.pct)}% · {Math.max(0, Math.floor((nowTick - aiLiveStatus.startedAt) / 1000))}s
                          </span>
                        </div>
                        <div className="progress-track is-compact">
                          <div
                            className="progress-fill"
                            style={{ width: `${Math.max(6, Math.min(100, Number(aiLiveStatus.pct || 8)))}%` }}
                          />
                        </div>
                      </div>
                    )}
                  </div>

                  {/* 2. Visual Canvas, Color Swatches & Header/Footer */}
                  <div className="rx-panel-card">
                    <div className="rx-panel-head">
                      <div className="rx-panel-title-wrap">
                        <b>画幅排版与标题包装</b>
                        <span className="rx-sub-count">实时预览</span>
                      </div>
                      <div className="rx-panel-actions">
                        <button type="button" className="ghost sm rx-compact-btn" disabled={Boolean(vlmBusy)} onClick={() => runVlmAssist("pick_cover")}>
                          <Icon name="sparkles" /><span>{vlmBusy === "pick_cover" ? "分析中…" : "AI 选封面帧"}</span>
                        </button>
                        <button type="button" className="ghost sm rx-compact-btn" disabled={Boolean(vlmBusy)} onClick={() => runVlmAssist("smart_reframe")}>
                          <Icon name="scan" /><span>{vlmBusy === "smart_reframe" ? "校准中…" : "主体居中"}</span>
                        </button>
                        <button type="button" className="ghost sm rx-compact-btn" disabled={Boolean(vlmBusy)} onClick={() => runVlmAssist("detect_watermark")}>
                          <Icon name="eye-off" /><span>{vlmBusy === "detect_watermark" ? "定位中…" : "智能去水印"}</span>
                        </button>
                      </div>
                    </div>

                    {/* Visual Aspect Ratio + Fit Mode Row */}
                    <div className="rx-visual-bar-row">
                      <div className="rx-vis-group">
                        <span className="rx-vis-lbl">画幅比例</span>
                        <div className="rx-pill-group">
                          {[
                            { id: "9:16", label: "9:16 竖屏" },
                            { id: "3:4", label: "3:4 小红书" },
                            { id: "4:5", label: "4:5 IG" },
                            { id: "1:1", label: "1:1 方屏" },
                            { id: "16:9", label: "16:9 横屏" },
                          ].map(it => (
                            <button
                              key={it.id}
                              type="button"
                              className={(spec.canvas?.aspect || "9:16") === it.id ? "active" : ""}
                              onClick={() => {
                                const [w, h] = ASPECT_DIMS[it.id] || [1080, 1920];
                                updateSpec(d => {
                                  d.canvas.aspect = it.id;
                                  d.canvas.width = w;
                                  d.canvas.height = h;
                                  return d;
                                });
                              }}
                            >
                              {it.label}
                            </button>
                          ))}
                        </div>
                      </div>

                      <div className="rx-vis-group">
                        <span className="rx-vis-lbl">画面填充</span>
                        <div className="rx-pill-group">
                          {[
                            { id: "blur_bg_card", label: "模糊底卡" },
                            { id: "center_crop", label: "铺满裁切" },
                            { id: "contain_pad", label: "纯色留边" },
                          ].map(it => (
                            <button
                              key={it.id}
                              type="button"
                              className={(spec.canvas?.fit_mode || "blur_bg_card") === it.id ? "active" : ""}
                              onClick={() => updateSpec(d => { d.canvas.fit_mode = it.id; return d; })}
                            >
                              {it.label}
                            </button>
                          ))}
                        </div>
                      </div>

                      <div className="rx-vis-group">
                        <span className="rx-vis-lbl">导出清晰度</span>
                        <div className="rx-pill-group">
                          {[
                            { id: "high", label: "超清 1080P" },
                            { id: "balanced", label: "极速 720P" },
                          ].map(q => (
                            <button
                              key={q.id}
                              type="button"
                              className={(spec.canvas?.quality_preset || "high") === q.id ? "active" : ""}
                              onClick={() => updateSpec(d => { d.canvas.quality_preset = q.id; return d; })}
                              title={q.id === "high" ? "单次 Lanczos 缩放 + 高清编码 + 智能轻锐化" : "720P 快速出片，文件更轻便"}
                            >
                              {q.label}
                            </button>
                          ))}
                        </div>
                      </div>
                    </div>

                    {/* Visual Theme Color Swatches (Full Single Row) */}
                    <div className="rx-visual-bar-row" style={{ marginTop: "10px" }}>
                      <div className="rx-vis-group" style={{ width: "100%" }}>
                        <span className="rx-vis-lbl">电影级配色</span>
                        <div className="rx-swatch-row">
                          {[
                            { id: "clean_editorial", label: "原片白金", dot: "#dfc192", bg: "#141413", pri: "#FAFAF8", hi: "#ECC268", out: "#141210" },
                            { id: "gold_dark", label: "黑胶流金", dot: "#d6b270", bg: "#131210", pri: "#F8F5EE", hi: "#D6B270", out: "#141210" },
                            { id: "crimson_pop", label: "朱砂燃点", dot: "#d6503e", bg: "#171314", pri: "#FAF7F2", hi: "#E57A66", out: "#171212" },
                            { id: "xhs_cream", label: "燕麦奶霜", dot: "#c46d52", bg: "#f6f1e9", pri: "#FAF7F2", hi: "#DF9A6E", out: "#221C18" },
                            { id: "cyber_cyan", label: "雾蓝深空", dot: "#7eb4d6", bg: "#11161f", pri: "#F3F6FA", hi: "#7EB4D6", out: "#11161F" },
                            { id: "minimal_glass", label: "烟熏纯白", dot: "#e4e4e7", bg: "#161719", pri: "#FFFFFF", hi: "#DFC192", out: "#141416" },
                          ].map(th => (
                            <button
                              key={th.id}
                              type="button"
                              className={`rx-swatch-pill ${(spec.header_bar?.theme || "clean_editorial") === th.id ? "active" : ""}`}
                              onClick={() => updateSpec(d => {
                                d.header_bar.theme = th.id;
                                d.cover.theme = th.id;
                                d.canvas.bg_color = th.id === "xhs_cream" ? "#2A2420" : th.bg.toUpperCase();
                                d.subtitles.primary_color = th.pri;
                                d.subtitles.highlight_color = th.hi;
                                d.subtitles.outline_color = th.out;
                                if (th.id === "xhs_cream" && !d.subtitles.bilingual) {
                                  d.subtitles.style_preset = "xhs_soft_box";
                                } else if (th.id === "cyber_cyan" && !d.subtitles.bilingual) {
                                  d.subtitles.style_preset = "neon_cyan";
                                } else if (d.subtitles.style_preset === "xhs_soft_box" || d.subtitles.style_preset === "neon_cyan") {
                                  d.subtitles.style_preset = "douyin_bold_yellow";
                                }
                                return d;
                              })}
                            >
                              <i style={{ background: th.bg, borderColor: th.dot }}>
                                <em style={{ background: th.dot }} />
                              </i>
                              <span>{th.label}</span>
                            </button>
                          ))}
                        </div>
                      </div>
                    </div>

                    {/* One-Click Packaging Intensity + Progress Bar Motion */}
                    <div className="rx-visual-bar-row" style={{ marginTop: "10px" }}>
                      <div className="rx-vis-group">
                        <span className="rx-vis-lbl">包装强度</span>
                        <div className="rx-pill-group">
                          {[
                            { id: "pure", label: "纯净全屏" },
                            { id: "light", label: "轻包装" },
                            { id: "full", label: "完整包装" },
                          ].map(lvl => {
                            const hasHdr = Boolean(spec.header_bar?.enabled);
                            const hasFootOrCo = Boolean(spec.footer_bar?.enabled || (spec.scenes || []).some(s => s.callout?.enabled));
                            const curLvl = !hasHdr && !hasFootOrCo ? "pure" : (hasHdr && !hasFootOrCo ? "light" : "full");
                            return (
                              <button
                                key={lvl.id}
                                type="button"
                                className={curLvl === lvl.id ? "active" : ""}
                                onClick={() => updateSpec(d => {
                                  if (lvl.id === "pure") {
                                    d.header_bar.enabled = false;
                                    d.footer_bar.enabled = false;
                                    (d.scenes || []).forEach(s => { if (s.callout) s.callout.enabled = false; });
                                  } else if (lvl.id === "light") {
                                    d.header_bar.enabled = true;
                                    if (!d.header_bar.title?.trim()) d.header_bar.title = (d.project_title || "核心看点").slice(0, 22);
                                    d.footer_bar.enabled = false;
                                    (d.scenes || []).forEach(s => { if (s.callout) s.callout.enabled = false; });
                                  } else {
                                    d.header_bar.enabled = true;
                                    if (!d.header_bar.title?.trim()) d.header_bar.title = (d.project_title || "核心看点").slice(0, 22);
                                    const firstSc = (d.scenes || [])[0];
                                    if (firstSc?.callout) {
                                      firstSc.callout.enabled = true;
                                      if (!firstSc.callout.text?.trim()) firstSc.callout.text = "重点看点";
                                    }
                                  }
                                  return d;
                                })}
                              >
                                {lvl.label}
                              </button>
                            );
                          })}
                        </div>
                      </div>

                      <div className="rx-vis-group">
                        <span className="rx-vis-lbl">完播动效</span>
                        <label className="rx-inline-switch" title="在画面最顶端叠加一条 4px 主题色动态流光进度条，提升完播节奏感">
                          <input
                            type="checkbox"
                            checked={spec.canvas?.show_progress_bar !== false}
                            onChange={e => updateSpec(d => { d.canvas.show_progress_bar = e.target.checked; return d; })}
                          />
                          <span>顶部进度条</span>
                        </label>
                      </div>
                    </div>

                    <div className="form-grid" style={{ marginTop: "12px" }}>
                      <div className="form-field">
                        <div className="rx-field-head">
                          <label>顶部主标题</label>
                          <div style={{ display: "inline-flex", alignItems: "center", gap: "10px" }}>
                            {spec.header_bar?.enabled && (
                              <div className="rx-hdr-mode-seg" role="group" aria-label="标题停留时长">
                                <button
                                  type="button"
                                  className={(spec.header_bar?.display_mode || "always") === "always" ? "active" : ""}
                                  onClick={() => updateSpec(d => { d.header_bar.display_mode = "always"; return d; })}
                                  title="标题全程显示（开篇带平滑入场动效）"
                                >
                                  全程
                                </button>
                                <button
                                  type="button"
                                  className={spec.header_bar?.display_mode === "hook_only" ? "active" : ""}
                                  onClick={() => updateSpec(d => { d.header_bar.display_mode = "hook_only"; return d; })}
                                  title="前 4 秒抓眼吸睛后自动平滑淡出，把完整干净画面还给观众"
                                >
                                  仅前4秒
                                </button>
                              </div>
                            )}
                            <label className="rx-inline-switch">
                              <input
                                type="checkbox"
                                checked={Boolean(spec.header_bar?.enabled)}
                                onChange={e => updateSpec(d => { d.header_bar.enabled = e.target.checked; return d; })}
                              />
                              <span>显示</span>
                            </label>
                          </div>
                        </div>
                        <input
                          value={spec.header_bar?.title || ""}
                          onChange={e => updateSpec(d => {
                            d.header_bar.title = e.target.value;
                            d.cover.headline = e.target.value;
                            return d;
                          })}
                          placeholder="输入顶部吸睛大标题…"
                        />
                      </div>
                      <div className="form-field">
                        <div className="rx-field-head">
                          <label>顶部副标题</label>
                          <span className="rx-field-hint">选填</span>
                        </div>
                        <input
                          value={spec.header_bar?.subtitle || ""}
                          onChange={e => updateSpec(d => {
                            d.header_bar.subtitle = e.target.value;
                            d.cover.subheadline = e.target.value;
                            return d;
                          })}
                          placeholder="补充一句核心价值点…"
                        />
                      </div>
                    </div>

                    <div className="form-grid" style={{ marginTop: "10px" }}>
                      <div className="form-field">
                        <div className="rx-field-head">
                          <label>底部互动引导词</label>
                          <label className="rx-inline-switch">
                            <input
                              type="checkbox"
                              checked={Boolean(spec.footer_bar?.enabled)}
                              onChange={e => updateSpec(d => { d.footer_bar.enabled = e.target.checked; return d; })}
                            />
                            <span>显示</span>
                          </label>
                        </div>
                        <input
                          value={spec.footer_bar?.text || ""}
                          onChange={e => updateSpec(d => { d.footer_bar.text = e.target.value; return d; })}
                          placeholder="如：建议先收藏 · 完整清单看主页"
                        />
                      </div>
                      <div className="form-field">
                        <div className="rx-field-head">
                          <label>工程标题与产物形态</label>
                          <button
                            type="button"
                            className="rx-text-action"
                            onClick={() => updateSpec(d => { d.output_mode = d.output_mode === "carousel" ? "video" : "carousel"; return d; })}
                          >
                            当前：{spec.output_mode === "carousel" ? "图文套图 (.jpg)" : "短视频 (.mp4)"} · 切换
                          </button>
                        </div>
                        <input
                          value={spec.project_title || ""}
                          onChange={e => updateSpec(d => { d.project_title = e.target.value; return d; })}
                          placeholder="输入工程归档名称…"
                        />
                      </div>
                    </div>
                  </div>

                  {/* 3. Subtitles & Collapsible Advanced Audio/Mask */}
                  <div className="rx-panel-card">
                    <div className="rx-panel-head">
                      <div className="rx-panel-title-wrap">
                        <b>字幕样式与原片硬字幕擦除</b>
                      </div>
                      <div className="rx-panel-actions" style={{ gap: "14px" }}>
                        <label className="rx-inline-switch">
                          <input
                            type="checkbox"
                            checked={Boolean(spec.subtitles?.enabled)}
                            onChange={e => updateSpec(d => { d.subtitles.enabled = e.target.checked; return d; })}
                          />
                          <span>烧录新二创字幕</span>
                        </label>
                        <label className="rx-inline-switch">
                          <input
                            type="checkbox"
                            checked={Boolean(spec.subtitles?.bilingual)}
                            onChange={e => updateSpec(d => { d.subtitles.bilingual = e.target.checked; return d; })}
                          />
                          <span>双语对照副字幕</span>
                        </label>
                      </div>
                    </div>

                    {/* 原片旧字幕 & 快捷预设：左标签严格垂直对齐 */}
                    <div className="rx-sub-rows-stack">
                      <div className="rx-sub-config-row">
                        <span className="rx-sub-row-lbl">原片旧字幕</span>
                        <div className="rx-sub-row-ctrl">
                          <div className="rx-pill-group">
                            {[
                              { id: "none", label: "不遮盖（无旧字幕）" },
                              { id: "delogo_blur", label: "柔化抹掉旧字幕" },
                              { id: "frosted_bar", label: "加磨砂黑底盖住" },
                            ].map(opt => (
                              <button
                                key={opt.id}
                                type="button"
                                className={(spec.subtitles?.erase_original || "none") === opt.id ? "active" : ""}
                                onClick={() => {
                                  updateSpec(d => {
                                    d.subtitles.erase_original = opt.id;
                                    return d;
                                  });
                                  setStageMode("source");
                                }}
                              >
                                {opt.label}
                              </button>
                            ))}
                          </div>
                          <button
                            type="button"
                            className="ghost sm rx-compact-btn"
                            disabled={Boolean(vlmBusy)}
                            onClick={() => runVlmAssist("detect_subtitles")}
                            title="自动寻找原视频下方旧字幕的位置并开启遮盖"
                          >
                            <Icon name="scan" />
                            <span>{vlmBusy === "detect_subtitles" ? "识别中…" : "自动识别位置"}</span>
                          </button>
                        </div>
                      </div>

                      {spec.subtitles?.erase_original && spec.subtitles.erase_original !== "none" && (
                        <div className="rx-orig-sub-tip">
                          💡 左侧画布已显示遮盖框，直接鼠标拖动框体或拉动右下角即可精准盖住原片旧字幕/旧标题。
                        </div>
                      )}

                      <div className="rx-sub-config-row">
                        <span className="rx-sub-row-lbl">快捷预设</span>
                        <div className="rx-sub-row-ctrl">
                          <div className="rx-pill-group">
                            {[
                              { id: "douyin_bold_yellow", label: "暖金高亮" },
                              { id: "clean_white_outline", label: "极简柔影" },
                              { id: "xhs_soft_box", label: "燕麦柔雾框" },
                              { id: "bilingual_cinema", label: "双语电影感" },
                              { id: "neon_cyan", label: "冰雾科技蓝" },
                            ].map(st => (
                              <button
                                key={st.id}
                                type="button"
                                className={(spec.subtitles?.style_preset || "douyin_bold_yellow") === st.id ? "active" : ""}
                                onClick={() => updateSpec(d => {
                                  d.subtitles.style_preset = st.id;
                                  if (st.id === "bilingual_cinema") d.subtitles.bilingual = true;
                                  return d;
                                })}
                              >
                                {st.label}
                              </button>
                            ))}
                          </div>
                        </div>
                      </div>
                    </div>

                    <div className="form-grid" style={{ marginTop: "12px" }}>
                      <div className="form-field">
                        <div className="rx-field-head">
                          <label>重点高亮关键词（逗号分隔，命中自动放大变色）</label>
                        </div>
                        <input
                          value={(spec.subtitles?.highlight_keywords || []).join(", ")}
                          onChange={e => {
                            const kws = e.target.value.split(/[,，、]+/).map(s => s.trim()).filter(Boolean);
                            updateSpec(d => { d.subtitles.highlight_keywords = kws; return d; });
                          }}
                          placeholder="例如：底层逻辑, 效率翻倍, 零成本"
                        />
                      </div>
                      <div className="form-field">
                        <div className="rx-field-head">
                          <label>自由字号、单行字数与配色</label>
                          <span className="rx-field-hint">
                            X:{Math.round((spec.subtitles?.x_pct ?? 0.5) * 100)}% Y:{Math.round((spec.subtitles?.y_pct ?? 0.74) * 100)}%（画布可拖）
                          </span>
                        </div>
                        <div className="rx-sub-style-bar">
                          <label className="rx-sub-seg-num" title="字幕字号 (24~110px)">
                            <span>字号</span>
                            <input
                              type="number"
                              min="24"
                              max="110"
                              step="2"
                              value={spec.subtitles?.font_size || 48}
                              onChange={e => updateSpec(d => { d.subtitles.font_size = Math.max(24, Math.min(110, Number(e.target.value || 48))); return d; })}
                            />
                          </label>
                          <i className="rx-sub-seg-div" aria-hidden="true" />
                          <label className="rx-sub-seg-num" title="每行最多字数 (6~38)">
                            <span>行宽</span>
                            <input
                              type="number"
                              min="6"
                              max="38"
                              value={spec.subtitles?.max_chars_per_line || 14}
                              onChange={e => updateSpec(d => { d.subtitles.max_chars_per_line = Math.max(6, Math.min(38, Number(e.target.value || 14))); return d; })}
                            />
                          </label>
                          <i className="rx-sub-seg-div" aria-hidden="true" />
                          <label className="rx-sub-seg-color" title="点击修改主字幕颜色">
                            <i className="rx-swatch-box" style={{ background: (spec.subtitles?.primary_color || "#FAFAF8").slice(0, 7) }} />
                            <span>主色</span>
                            <input
                              type="color"
                              value={(spec.subtitles?.primary_color || "#FAFAF8").slice(0, 7)}
                              onChange={e => updateSpec(d => { d.subtitles.primary_color = e.target.value.toUpperCase(); return d; })}
                            />
                          </label>
                          <label className="rx-sub-seg-color" title="点击修改重点词高亮颜色">
                            <i className="rx-swatch-box" style={{ background: (spec.subtitles?.highlight_color || "#ECC268").slice(0, 7) }} />
                            <span>高亮</span>
                            <input
                              type="color"
                              value={(spec.subtitles?.highlight_color || "#ECC268").slice(0, 7)}
                              onChange={e => updateSpec(d => { d.subtitles.highlight_color = e.target.value.toUpperCase(); return d; })}
                            />
                          </label>
                          <label className="rx-sub-seg-color" title="点击修改描边/底框颜色">
                            <i className="rx-swatch-box" style={{ background: (spec.subtitles?.outline_color || "#141210").slice(0, 7) }} />
                            <span>描边</span>
                            <input
                              type="color"
                              value={(spec.subtitles?.outline_color || "#141210").slice(0, 7)}
                              onChange={e => updateSpec(d => { d.subtitles.outline_color = e.target.value.toUpperCase(); return d; })}
                            />
                          </label>
                        </div>
                      </div>
                    </div>

                    <details className="rx-adv-details">
                      <summary>
                        <span>更多设置：添加背景音乐、说话自动压低配乐与去台标水印（选填）</span>
                      </summary>
                      <div className="rx-adv-body">
                        <div className="form-grid">
                          <div className="form-field">
                            <div className="rx-field-head">
                              <label>背景音乐配乐（选填，支持循环铺底）</label>
                              {spec.audio_global?.bgm_path && (
                                <button
                                  type="button"
                                  className="rx-text-action danger"
                                  onClick={() => updateSpec(d => { d.audio_global.bgm_path = ""; return d; })}
                                >
                                  移除配乐
                                </button>
                              )}
                            </div>
                            <div className="rx-bgm-picker-row">
                              <span className="rx-bgm-name">
                                {spec.audio_global?.bgm_path
                                  ? `🎵 ${spec.audio_global.bgm_path.split(/[\\/]/).pop()}`
                                  : "当前未添加背景音乐"}
                              </span>
                              <label className="rx-broll-upload-lbl">
                                <input
                                  type="file"
                                  accept=".mp3,.wav,.m4a,.aac,.flac,audio/*"
                                  disabled={bgmUploading}
                                  onChange={e => {
                                    const f = e.target.files?.[0];
                                    e.target.value = "";
                                    if (f) handleUploadBgmFile(f);
                                  }}
                                />
                                <Icon name="upload" />
                                <span>{bgmUploading ? "上传中…" : "选择本地音乐"}</span>
                              </label>
                            </div>
                          </div>
                          <div className="form-field">
                            <div className="rx-field-head">
                              <label>背景音乐音量</label>
                              <label className="rx-inline-switch">
                                <input
                                  type="checkbox"
                                  checked={Boolean(spec.audio_global?.bgm_ducking)}
                                  onChange={e => updateSpec(d => { d.audio_global.bgm_ducking = e.target.checked; return d; })}
                                />
                                <span>说话时自动压低配乐</span>
                              </label>
                            </div>
                            <div className="rx-range-box">
                              <input
                                type="range"
                                min="0"
                                max="60"
                                value={Math.round((spec.audio_global?.bgm_volume ?? 0.18) * 100)}
                                onChange={e => updateSpec(d => { d.audio_global.bgm_volume = Number(e.target.value) / 100; return d; })}
                              />
                              <span className="rx-range-val">{Math.round((spec.audio_global?.bgm_volume ?? 0.18) * 100)}%</span>
                            </div>
                          </div>
                          <div className="form-field">
                            <div className="rx-field-head"><label>音画对轨策略</label></div>
                            <SelectBox
                              full
                              value={spec.timing_strategy || "original_keep"}
                              onChange={val => updateSpec(d => { d.timing_strategy = val; return d; })}
                              options={[
                                { value: "original_keep", label: "保留原片剪辑节奏（原声二创默认）" },
                                { value: "match_narration", label: "按新配音时长伸缩/吸附切点（口播解说）" },
                                { value: "match_visual", label: "严守原镜头时长并微调语速（出海译制）" },
                              ]}
                            />
                          </div>
                          <div className="form-field">
                            <div className="rx-field-head">
                              <label>画面自由遮罩框（已添加 {spec.watermark_masks?.length || 0} 处）</label>
                              {spec.watermark_masks?.length > 0 && (
                                <button
                                  type="button"
                                  className="rx-text-action danger"
                                  onClick={() => updateSpec(d => { d.watermark_masks = []; return d; })}
                                >
                                  清空遮罩
                                </button>
                              )}
                            </div>
                            <div className="rx-bgm-picker-row">
                              <span className="rx-bgm-name">
                                {spec.watermark_masks?.length > 0
                                  ? `已在画布放置 ${spec.watermark_masks.length} 个遮罩（直接拖动/缩放）`
                                  : "可遮盖台标水印、原片旧标题或敏感信息"}
                              </span>
                              <button
                                type="button"
                                className="ghost sm rx-compact-btn"
                                style={{ height: "28px", padding: "0 10px" }}
                                onClick={() => {
                                  updateSpec(d => {
                                    d.watermark_masks = d.watermark_masks || [];
                                    const n = d.watermark_masks.length;
                                    const off = (n % 4) * 0.05;
                                    d.watermark_masks.push({
                                      x_pct: Number(Math.min(0.65, 0.18 + off).toFixed(2)),
                                      y_pct: Number(Math.min(0.72, 0.10 + off).toFixed(2)),
                                      w_pct: 0.64,
                                      h_pct: 0.11,
                                      mode: "blur",
                                    });
                                    return d;
                                  });
                                  setStageMode("source");
                                }}
                              >
                                <Icon name="plus" />
                                <span>新增遮罩框</span>
                              </button>
                            </div>
                          </div>
                        </div>
                      </div>
                    </details>
                  </div>
                </div>
              ) : (
                <RemixStoryboard
                  projectId={project.id}
                  projectTitle={spec.project_title}
                  spec={spec}
                  scenes={spec.scenes || []}
                  bilingual={Boolean(spec.subtitles?.bilingual)}
                  activeSceneId={activeSceneId}
                  settings={settings}
                  asrBusy={asrBusy}
                  onSelectScene={setActiveSceneId}
                  onSeekTo={seekStageVideo}
                  onUpdateScenes={nextScenes => updateSpec(d => { d.scenes = nextScenes; return d; })}
                  onApplyProjectVoice={applyProjectVoice}
                  onTranscribeAudio={triggerProjectTranscribe}
                  onProjectSynced={syncProjectState}
                  onOpenHubPicker={target => {
                    setPickerTargetScene(target || "__all__");
                    setPickerOpen(true);
                  }}
                  onOpenMediaGenSettings={() => {
                    setSetupReason("");
                    setPendingRenderKind("");
                    setSetupFocus("mediagen");
                    setSetupOpen(true);
                  }}
                  onOpenCanvas={() => setViewLevel("canvas")}
                />
              )}
            </div>

            {/* Non-destructive AI Patch Preview Confirmation Strip */}
            {pendingPatch && (
              <div className="rx-patch-confirm" role="region" aria-label="AI 修改预览确认">
                <div className="rx-patch-summary">
                  <Icon name="sparkles" />
                  <div>
                    <b>AI 修片草稿（共 {pendingPatch.ops?.length || 0} 项局部调整，确认后才落盘）：</b>
                    <span>{pendingPatch.summary}</span>
                  </div>
                </div>
                <div className="rx-patch-btns">
                  <button type="button" className="ghost sm" onClick={() => setPendingPatch(null)}>放弃</button>
                  <button type="button" className="sm" onClick={confirmPendingPatch}>
                    <Icon name="check" /><span>确认应用修改</span>
                  </button>
                </div>
              </div>
            )}

            {/* Persistent Bottom Conversational AI Patch Bar */}
            <div className="rx-ai-dock" role="region" aria-label="AI 自然语言修片栏">
              <div className="rx-ai-chips">
                {QUICK_PATCH_CHIPS.map((chip, idx) => (
                  <button
                    key={idx}
                    type="button"
                    disabled={patchBusy}
                    className="rx-chip"
                    onClick={() => submitAiPatch(chip.prompt)}
                    title={chip.prompt}
                  >
                    ✦ {chip.label}
                  </button>
                ))}
              </div>
              <form
                className="rx-ai-input-row"
                onSubmit={e => {
                  e.preventDefault();
                  submitAiPatch();
                }}
              >
                <Icon name="sparkles" className="rx-ai-ic" />
                <input
                  value={patchInput}
                  onChange={e => setPatchInput(e.target.value)}
                  disabled={patchBusy}
                  placeholder="自然语言对话修片（如：“把第 2 段删掉，标题改成悬念提问，全片加速到 1.15 倍”）…"
                />
                <button type="submit" className="sm" disabled={patchBusy || !patchInput.trim()}>
                  <span>{patchBusy ? "思考中…" : "AI 修片预览"}</span>
                </button>
              </form>
            </div>
          </section>
        </div>
      )}

      {/* Modals */}
      <RemixQuickSetupModal
        open={setupOpen}
        onClose={() => {
          setSetupOpen(false);
          setSetupReason("");
          setSetupFocus("");
          setPendingRenderKind("");
        }}
        settings={settings}
        promptReason={setupReason}
        initialFocus={setupFocus}
        onSwitchOriginalAndRender={handleSwitchOriginalAndRender}
        onSaved={handleSetupSaved}
      />

      <RemixMediaPickerModal
        open={pickerOpen}
        onClose={() => {
          setPickerOpen(false);
          setPickerTargetScene("");
        }}
        busy={creating || replacingMedia}
        titleOverride={
          pickerTargetScene === "__all__"
            ? "选择素材库作品批量填入全部分镜"
            : pickerTargetScene
              ? "选择素材库作品替换当前分镜画面"
              : ""
        }
        uploadLabel={
          pickerTargetScene === "__all__"
            ? "多选上传本地视频/图片铺满全片"
            : pickerTargetScene
              ? "上传本地视频/图片替换此段"
              : ""
        }
        onPickItem={it => {
          if (pickerTargetScene) {
            handlePickHubForScene(it);
            return;
          }
          setPickerOpen(false);
          createFromPresetPayload({
            source_kind: it.source_kind,
            source_id: it.id,
            platform: it.platform,
            title: (it.desc || "").split(/\r?\n/)[0].slice(0, 60),
          });
        }}
        onUploadFiles={handleUploadLocalFiles}
      />

      <RemixBrandKitModal
        open={brandKitOpen}
        onClose={() => setBrandKitOpen(false)}
        brandKits={brandKits}
        onSavedBrandKits={() => loadSettingsAndList()}
        onCacheCleared={() => loadSettingsAndList()}
      />

      <RemixAssetVaultModal
        open={assetVaultOpen}
        onClose={() => setAssetVaultOpen(false)}
        settings={settings}
        onOpenSettings={() => {
          setAssetVaultOpen(false);
          setSetupFocus("mediagen");
          setSetupOpen(true);
        }}
      />

      <RemixRecipeModal
        open={recipeModalOpen}
        onClose={() => {
          setRecipeModalOpen(false);
          setRecipeEditTarget(null);
          setRecipeSeedFromSpec(false);
        }}
        recipes={recipes}
        seedSpec={recipeSeedFromSpec ? spec : null}
        initialEditRecipe={recipeEditTarget}
        onSavedRecipes={() => loadSettingsAndList()}
        onSelectRecipe={rc => applyRecipeCard(rc)}
      />

      <RemixCompareModal
        open={compareModalOpen}
        onClose={() => setCompareModalOpen(false)}
        project={project}
        spec={spec}
        previewUrl={latestPreviewJob?.media_urls?.[0] || ""}
        finalUrl={latestFinalVideoJob?.media_urls?.[0] || ""}
        carouselUrls={latestCarouselJob?.media_urls || []}
        initialTime={compareSeedTime}
      />

      <RemixReplicateModal
        open={replicateOpen}
        onClose={() => setReplicateOpen(false)}
        initialRef={replicateRef}
        defaultPlatform={ctx.globalMode ? "douyin" : (ctx.platform || "douyin")}
        ttsReady={Boolean(settings?.resolved?.tts?.ready)}
        onProjectCreated={async (newProj, opts) => {
          await loadSettingsAndList();
          if (newProj?.id) {
            await loadProjectDetail(newProj.id);
            setViewLevel(opts?.openCanvas ? "canvas" : "l2");
          }
        }}
      />

      <RemixToolkitModal
        open={toolkitOpen}
        onClose={() => setToolkitOpen(false)}
        project={project}
        spec={spec}
        initialTab={toolkitTab}
        onSeekVideo={seekStageVideo}
        onProjectUpdated={(updatedProj, opts) => {
          setProject(updatedProj);
          if (updatedProj.spec) setSpec(updatedProj.spec);
          setDirty(false);
          if (opts?.switchToL2) setViewLevel("l2");
        }}
        onProjectsCreated={async (createdList, opts) => {
          await loadSettingsAndList();
          if (!opts?.stayOnCurrent && createdList?.[0]?.id) {
            await loadProjectDetail(createdList[0].id);
            setViewLevel("l2");
          }
        }}
        onOpenProject={async pid => {
          if (!pid) return;
          setToolkitOpen(false);
          await switchProject(pid);
        }}
      />

      {deleteTarget && createPortal(
        <div
          className="mx-modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label="确认删除二创工程"
          onClick={e => {
            if (e.target === e.currentTarget && !deletingProj) setDeleteTarget(null);
          }}
        >
          <div className="mx-modal-card rx-delete-confirm-modal">
            <div className="mx-modal-head">
              <h3><Icon name="trash" /> 删除二创工程</h3>
              <button
                type="button"
                className="ghost sm"
                disabled={deletingProj}
                onClick={() => setDeleteTarget(null)}
                aria-label="关闭"
              >
                <Icon name="x" />
              </button>
            </div>
            <div className="stack" style={{ gap: "10px" }}>
              <p className="rx-del-copy">
                确定要删除工程 <b>「{deleteTarget.title}」</b> 及其任务记录吗？删除后无法恢复（原始监控/下载素材库文件不受影响）。
              </p>
              <label className="rx-inline-switch">
                <input
                  type="checkbox"
                  checked={deleteCleanFiles}
                  disabled={deletingProj}
                  onChange={e => setDeleteCleanFiles(e.target.checked)}
                />
                <span>同时清理该工程已渲染的成片与临时缓存文件</span>
              </label>
            </div>
            <div className="mx-modal-foot">
              <button
                type="button"
                className="ghost"
                disabled={deletingProj}
                onClick={() => setDeleteTarget(null)}
              >
                取消
              </button>
              <button
                type="button"
                className="danger"
                disabled={deletingProj}
                onClick={confirmDeleteProject}
              >
                <Icon name="trash" />
                <span>{deletingProj ? "正在删除…" : "确认删除"}</span>
              </button>
            </div>
          </div>
        </div>,
        document.body
      )}
    </div>
  );
}
