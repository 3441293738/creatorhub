import React, { useState, useEffect, useRef, useLayoutEffect, useMemo } from "react";
import { Icon, SelectBox } from "../ui/primitives";
import { matrixApi, matrixToast } from "./constants";
import { RemixTeleprompterModal } from "./remix-replicate-modal";
import { RemixSceneGenModal, RemixBatchGenModal } from "./remix-gen-modal";
import { buildRemixVoiceOptions } from "./remix-setup-modal";

const ACTIVE_GEN_STATES = new Set(["queued", "submitting", "running", "downloading"]);

function fmtClock(sec) {
  const s = Math.max(0, Math.floor(Number(sec || 0)));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${String(m).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
}

function AutoGrowTextarea({ value, onChange, placeholder, className, minRows = 2 }) {
  const ref = useRef(null);

  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.max(minRows * 20 + 8, el.scrollHeight)}px`;
  }, [value, minRows]);

  return (
    <textarea
      ref={ref}
      rows={minRows}
      className={className}
      value={value}
      onChange={onChange}
      placeholder={placeholder}
    />
  );
}

function isSeedOrEmptyPath(p) {
  if (!p) return true;
  return String(p).replace(/\\/g, "/").includes("replicated_seeds");
}

export function RemixStoryboard({
  projectId,
  projectTitle = "",
  spec = null,
  scenes,
  bilingual,
  activeSceneId,
  settings = null,
  asrBusy = false,
  onSelectScene,
  onSeekTo,
  onUpdateScenes,
  onApplyProjectVoice,
  onTranscribeAudio,
  onProjectSynced,
  onOpenHubPicker,
  onOpenMediaGenSettings,
  onOpenCanvas,
}) {
  const [dragIdx, setDragIdx] = useState(null);
  const [fileDropIdx, setFileDropIdx] = useState(null);
  const [ttsBusyId, setTtsBusyId] = useState("");
  const [brollBusyId, setBrollBusyId] = useState("");
  const [batchBusy, setBatchBusy] = useState(false);
  const [brollVerMap, setBrollVerMap] = useState({});
  const [ttsInfoMap, setTtsInfoMap] = useState({});
  const [tpOpen, setTpOpen] = useState(false);
  const [srtBusy, setSrtBusy] = useState(false);
  const [genTargetSceneId, setGenTargetSceneId] = useState("");
  const [batchGenOpen, setBatchGenOpen] = useState(false);
  const [liveGenByScene, setLiveGenByScene] = useState({});
  const audioPlayerRef = useRef(null);
  const fileInputRefs = useRef({});
  const batchInputRef = useRef(null);
  const srtInputRef = useRef(null);

  // 实时监听后端 SSE 的 AI 生视频/生图进度，自动在分镜卡片展示进度条并刷新入轨画面
  useEffect(() => {
    if (!projectId) return undefined;
    let alive = true;
    matrixApi(`/api/remix/mediagen/tasks?project_id=${projectId}&limit=40`)
      .then(res => {
        if (!alive || !Array.isArray(res.items)) return;
        const map = {};
        for (const t of res.items) {
          if (t.scene_id && ACTIVE_GEN_STATES.has(t.status) && !map[t.scene_id]) {
            map[t.scene_id] = t;
          }
        }
        setLiveGenByScene(map);
      })
      .catch(() => {});

    const onGenEvt = e => {
      const t = e.detail;
      if (!t || Number(t.project_id) !== Number(projectId) || !t.scene_id) return;
      setLiveGenByScene(prev => {
        const next = { ...prev };
        if (ACTIVE_GEN_STATES.has(t.status)) {
          next[t.scene_id] = t;
        } else {
          delete next[t.scene_id];
        }
        return next;
      });
      if (t.status === "completed") {
        setBrollVerMap(prev => ({ ...prev, [t.scene_id]: Date.now() }));
        matrixApi(`/api/remix/projects/${projectId}`)
          .then(p => p?.spec && onProjectSynced?.(p))
          .catch(() => {});
      }
    };
    window.addEventListener("creatorhub:sse:remix_gen_updated", onGenEvt);
    return () => {
      alive = false;
      window.removeEventListener("creatorhub:sse:remix_gen_updated", onGenEvt);
    };
  }, [projectId, onProjectSynced]);

  const list = Array.isArray(scenes) ? scenes : [];
  const primaryOrigSource = list.find(s => s.audio_source_path && !isSeedOrEmptyPath(s.audio_source_path))?.audio_source_path
    || list.find(s => s.visual?.source_path && !isSeedOrEmptyPath(s.visual.source_path))?.visual?.source_path
    || list.find(s => s.visual?.source_path)?.visual?.source_path
    || "";

  const patchScene = (idx, updater) => {
    const next = list.map((sc, i) => (i === idx ? updater(structuredClone(sc)) : sc));
    onUpdateScenes(next);
  };

  const toggleMultiCamFraming = () => {
    const hasCloseup = list.some(s => s.visual?.kind === "video_clip" && Number(s.visual?.zoom_ratio || 1) > 1.03);
    let vidSeq = 0;
    const next = list.map(sc => {
      const d = structuredClone(sc);
      if ((d.visual?.kind || "video_clip") === "video_clip") {
        vidSeq += 1;
        d.visual.zoom_ratio = hasCloseup ? 1.0 : (vidSeq % 2 === 0 ? 1.07 : 1.0);
      }
      return d;
    });
    onUpdateScenes(next);
    matrixToast(
      hasCloseup ? "已恢复全部镜头为 1.0x 原景画幅" : "已自动为偶数镜头开启 1.07x 轻推近景（清晰双机位切镜）",
      "ok",
      2600
    );
  };

  const insertChapterCardAfterSelected = () => {
    if (list.length >= 80) {
      matrixToast("单个工程最多支持 80 个分镜片段", "info");
      return;
    }
    const baseIdx = Math.max(0, list.findIndex(s => s.id === activeSceneId));
    const refSc = list[baseIdx] || list[0] || {};
    const newId = `sc_card_${Date.now().toString(36).slice(-4)}`;
    const refEnd = Number(refSc.visual?.end_sec || 3);
    const cardScene = {
      id: newId,
      label: "核心观点卡",
      enabled: true,
      visual: {
        kind: "title_card",
        source_path: primaryOrigSource,
        start_sec: Number(Math.max(0, refEnd - 1.0).toFixed(1)),
        end_sec: Number((Math.max(0, refEnd - 1.0) + 2.2).toFixed(1)),
        speed: 1.0,
        zoom_ratio: 1.0,
        ken_burns: "zoom_in",
        color_preset: "none",
        mirror: false,
        card_title: (refSc.label || "核心结论").slice(0, 24),
        card_body: (refSc.narration?.text || "输入本段章节核心金句…").slice(0, 60),
      },
      audio_mode: refSc.audio_mode === "tts_replace" ? "tts_replace" : "mute",
      audio_source_path: primaryOrigSource,
      original_volume: 0,
      narration: {
        text: "",
        bilingual_text: "",
        language: refSc.narration?.language || "zh",
        voice: refSc.narration?.voice || "",
        speed: refSc.narration?.speed || 1.0,
        pause_after_sec: 0.15,
      },
      callout: { enabled: false, text: "", position: "top_left" },
      transition_out: { type: "smoothleft", duration_sec: 0.22 },
    };
    const next = [...list];
    next.splice(baseIdx + 1, 0, cardScene);
    onUpdateScenes(next);
    onSelectScene?.(newId);
    matrixToast("已插入 2.2 秒动态章节观点卡，左侧画布已实时预览", "ok", 2600);
  };

  const insertVideoShotAfterSelected = () => {
    if (list.length >= 80) {
      matrixToast("单个工程最多支持 80 个分镜片段", "info");
      return;
    }
    const baseIdx = Math.max(0, list.findIndex(s => s.id === activeSceneId));
    const refSc = list[baseIdx] || list[0] || {};
    const newId = `sc_shot_${Date.now().toString(36).slice(-4)}`;
    const hasRealOrig = Boolean(primaryOrigSource && !isSeedOrEmptyPath(primaryOrigSource));
    const refEnd = Number(refSc.visual?.end_sec || 0);
    const shotScene = {
      id: newId,
      label: `镜头片段 ${String(list.length + 1).padStart(2, "0")}`,
      enabled: true,
      visual: {
        kind: hasRealOrig ? "video_clip" : "title_card",
        source_path: primaryOrigSource,
        start_sec: hasRealOrig ? Number(refEnd.toFixed(1)) : 0,
        end_sec: hasRealOrig ? Number((refEnd + 4.5).toFixed(1)) : 4.5,
        speed: 1.0,
        zoom_ratio: 1.0,
        ken_burns: hasRealOrig ? "none" : "zoom_in",
        color_preset: refSc.visual?.color_preset || "none",
        mirror: false,
        card_title: hasRealOrig ? "" : "待上传实拍画面",
        card_body: hasRealOrig ? "" : "点击缩略图右上角「换」或直接拖入视频/配图",
        shot_guide: "",
      },
      audio_mode: refSc.audio_mode || (hasRealOrig ? "original_keep" : "mute"),
      audio_source_path: "",
      original_volume: 1.0,
      narration: {
        text: "",
        bilingual_text: "",
        language: refSc.narration?.language || "zh",
        voice: refSc.narration?.voice || "",
        speed: refSc.narration?.speed || 1.0,
        pause_after_sec: 0.15,
      },
      callout: { enabled: false, text: "", position: "top_left" },
      transition_out: { type: "none", duration_sec: 0.2 },
    };
    const next = [...list];
    next.splice(baseIdx + 1, 0, shotScene);
    onUpdateScenes(next);
    onSelectScene?.(newId);
    matrixToast("已新增 1 个分镜槽位，可直接输入台词或拖入素材", "ok", 2400);
  };

  const handleUploadSceneBroll = async (idx, sc, file) => {
    if (!file || !projectId || !sc?.id) return;
    const wasSeedPlaceholder = isSeedOrEmptyPath(sc.visual?.source_path);
    setBrollBusyId(sc.id);
    try {
      const fd = new FormData();
      fd.append("file", file);
      if (spec) {
        fd.append("spec_json", JSON.stringify(spec));
      }
      const res = await matrixApi(`/api/remix/projects/${projectId}/scenes/${encodeURIComponent(sc.id)}/broll`, {
        method: "POST",
        body: fd,
      });
      if (res.project?.spec && onProjectSynced) {
        onProjectSynced(res.project);
      } else {
        patchScene(idx, d => {
          if (!d.audio_source_path && d.visual?.source_path && !isSeedOrEmptyPath(d.visual.source_path)) {
            d.audio_source_path = d.visual.source_path;
          } else if (!d.audio_source_path && primaryOrigSource && !isSeedOrEmptyPath(primaryOrigSource)) {
            d.audio_source_path = primaryOrigSource;
          }
          d.visual.kind = res.visual_kind || "video_clip";
          d.visual.source_path = res.source_path;
          if (res.visual_kind === "image_slide") {
            d.visual.ken_burns = "zoom_in";
          } else if (res.duration_sec > 0.8) {
            const curSpan = Math.max(1.5, Number(d.visual.end_sec || 4) - Number(d.visual.start_sec || 0));
            d.visual.start_sec = 0;
            d.visual.end_sec = Number(Math.min(res.duration_sec, curSpan).toFixed(2));
          }
          return d;
        });
      }
      setBrollVerMap(prev => ({ ...prev, [sc.id]: Date.now() }));
      onSelectScene?.(sc.id);
      if (res.visual_kind === "video_clip") {
        onSeekTo?.(0);
      }
      matrixToast(
        wasSeedPlaceholder
          ? `已将第 ${idx + 1} 段画面替换为「${res.filename}」，左侧舞台已实时同步！`
          : `已将该段画面替换为「${res.filename}」（人声解说自动保留不断流）`,
        "ok",
        3500
      );
    } catch (err) {
      matrixToast("上传替换素材失败：" + err.message, "err", 4500);
    } finally {
      setBrollBusyId("");
    }
  };

  const handleBatchUploadFiles = async fileList => {
    const arr = Array.from(fileList || []).filter(Boolean);
    if (!arr.length || !projectId) return;
    setBatchBusy(true);
    try {
      const fd = new FormData();
      arr.forEach(f => fd.append("files", f));
      if (spec) {
        fd.append("spec_json", JSON.stringify(spec));
      }
      const res = await matrixApi(`/api/remix/projects/${projectId}/scenes/batch-broll`, {
        method: "POST",
        body: fd,
      });
      if (res.project?.spec && onProjectSynced) {
        onProjectSynced(res.project);
      }
      const now = Date.now();
      setBrollVerMap(Object.fromEntries(list.map(s => [s.id, now])));
      if (list[0]?.id) {
        onSelectScene?.(list[0].id);
      }
      onSeekTo?.(0);
      matrixToast(
        `已将 ${res.files_count || arr.length} 个素材自动铺满全部 ${res.filled_scenes || list.length} 段分镜！`,
        "ok",
        3800
      );
    } catch (err) {
      matrixToast("批量填入素材失败：" + err.message, "err", 4500);
    } finally {
      setBatchBusy(false);
    }
  };

  const handleImportSrtFile = async file => {
    if (!file || !projectId) return;
    setSrtBusy(true);
    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("sync_timecodes", list.length <= 1 ? "true" : "false");
      if (spec) {
        fd.append("spec_json", JSON.stringify(spec));
      }
      const res = await matrixApi(`/api/remix/projects/${projectId}/subtitles/import-srt`, {
        method: "POST",
        body: fd,
      });
      if (res.project?.spec && onProjectSynced) {
        onProjectSynced(res.project);
      } else if (res.project?.spec?.scenes) {
        onUpdateScenes(res.project.spec.scenes);
      }
      matrixToast(`已成功导入 ${res.entries_count || 0} 条 SRT 字幕并对齐分镜！`, "ok", 3200);
    } catch (err) {
      matrixToast("导入字幕失败：" + err.message, "err", 4500);
    } finally {
      setSrtBusy(false);
    }
  };

  const handleExportSrt = async () => {
    if (!projectId) return;
    const hasText = list.some(s => (s.narration?.text || "").trim());
    if (!hasText) {
      matrixToast("当前分镜还没有台词文本，请先填写或生成后再导出 SRT", "info");
      return;
    }
    try {
      if (spec) {
        await matrixApi(`/api/remix/projects/${projectId}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ spec }),
        });
      }
      const a = document.createElement("a");
      a.href = `/api/remix/projects/${projectId}/subtitles.srt`;
      a.download = "";
      document.body.appendChild(a);
      a.click();
      a.remove();
    } catch (err) {
      matrixToast("导出 SRT 失败：" + err.message, "err");
    }
  };

  const moveScene = (fromIdx, toIdx) => {
    if (fromIdx === toIdx || fromIdx < 0 || toIdx < 0 || fromIdx >= list.length || toIdx >= list.length) return;
    const next = [...list];
    const [moved] = next.splice(fromIdx, 1);
    next.splice(toIdx, 0, moved);
    onUpdateScenes(next);
  };

  const duplicateScene = idx => {
    if (list.length >= 80) {
      matrixToast("单个工程最多支持 80 个分镜片段", "info");
      return;
    }
    const origin = structuredClone(list[idx]);
    const newId = `sc_${Date.now().toString(36).slice(-5)}`;
    origin.id = newId;
    origin.label = `${origin.label} (副本)`.slice(0, 40);
    const next = [...list];
    next.splice(idx + 1, 0, origin);
    onUpdateScenes(next);
    onSelectScene?.(newId);
  };

  const removeScene = idx => {
    if (list.length <= 1) {
      matrixToast("工程至少需保留 1 个分镜片段", "info");
      return;
    }
    const next = list.filter((_, i) => i !== idx);
    onUpdateScenes(next);
  };

  const previewSceneTts = async sc => {
    if (!projectId || !sc?.id) return;
    const txt = (sc.narration?.text || "").trim();
    if (!txt) {
      matrixToast("请先输入该分镜的口播配音台词", "info");
      return;
    }
    setTtsBusyId(sc.id);
    try {
      const res = await matrixApi(`/api/remix/projects/${projectId}/scenes/${encodeURIComponent(sc.id)}/preview-tts`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text: txt,
          voice: sc.narration?.voice || "",
          speed: Number(sc.narration?.speed || 1.0),
          language: sc.narration?.language || "zh",
        }),
      });
      setTtsInfoMap(prev => ({
        ...prev,
        [sc.id]: {
          duration: res.duration_sec,
          cached: res.cached,
        },
      }));
      if (res.audio_data_uri && audioPlayerRef.current) {
        audioPlayerRef.current.src = res.audio_data_uri;
        audioPlayerRef.current.play?.().catch(() => {});
      }
      matrixToast(
        res.cached
          ? `命中本地配音缓存（${res.duration_sec}s，0 成本复用）`
          : `单句配音已合成（时长 ${res.duration_sec}s）`,
        "ok",
        2600
      );
    } catch (e) {
      matrixToast("单句试听失败：" + e.message, "err", 5000);
    } finally {
      setTtsBusyId("");
    }
  };

  const allOriginal = list.length > 0 && list.every(s => (s.audio_mode || "original_keep") === "original_keep");
  const allTts = list.length > 0 && list.every(s => s.audio_mode === "tts_replace");
  const anyTts = list.some(s => s.audio_mode === "tts_replace");
  const voiceCatalog = useMemo(() => buildRemixVoiceOptions(settings), [settings]);
  const uniformVoice = useMemo(() => {
    if (!list.length) return "";
    const first = String(list[0]?.narration?.voice || "").trim();
    return list.every(s => String(s?.narration?.voice || "").trim() === first) ? first : "__mixed__";
  }, [list]);
  const batchVoiceOptions = useMemo(() => {
    const base = voiceCatalog.options;
    if (uniformVoice === "__mixed__") {
      return [{ value: "__mixed__", label: "多音色混排（点选统一全片）" }, ...base];
    }
    if (uniformVoice && !base.some(o => o.value === uniformVoice)) {
      return [...base, { value: uniformVoice, label: voiceCatalog.labelOf(uniformVoice) }];
    }
    return base;
  }, [voiceCatalog, uniformVoice]);
  const showBatchVoicePicker = voiceCatalog.customCount > 0 || anyTts || Boolean(settings?.tts_enabled);
  const totalSec = list.reduce((sum, s) => {
    if (s.enabled === false) return sum;
    const span = Math.max(0.5, Number(s.visual?.end_sec || 0) - Number(s.visual?.start_sec || 0));
    return sum + span / Math.max(0.5, Number(s.visual?.speed || 1));
  }, 0);

  return (
    <div className="rx-storyboard-wrap">
      <audio ref={audioPlayerRef} hidden />

      {/* Sleek Single-Row NLE Storyboard Toolbar */}
      <div className="rx-sb-head">
        <div className="rx-sb-head-copy">
          <b>分镜台本</b>
          <span className="rx-sub-count">{list.length} 镜 · {fmtClock(totalSec)}</span>
        </div>
        {list.length > 0 && (
          <div className="rx-sb-head-tools">
            <input
              ref={batchInputRef}
              type="file"
              multiple
              accept="video/*,image/*"
              style={{ display: "none" }}
              onChange={e => {
                const fs = Array.from(e.target.files || []);
                e.target.value = "";
                if (fs.length) handleBatchUploadFiles(fs);
              }}
            />

            <div className="rx-sb-tool-grp" role="group" aria-label="批量素材导入">
              <button
                type="button"
                disabled={batchBusy || Boolean(brollBusyId)}
                onClick={() => batchInputRef.current?.click()}
                title="多选拍好的视频/照片（或选 1 条完整长视频自动按分镜连续切片），一键铺满全片"
              >
                <Icon name="folder" />
                <span>{batchBusy ? "铺入中…" : "批量导入"}</span>
              </button>
              {onOpenHubPicker && (
                <button
                  type="button"
                  disabled={batchBusy || Boolean(brollBusyId)}
                  onClick={() => onOpenHubPicker("__all__")}
                  title="从汇总预览库选择已下载作品一键填入全部分镜"
                >
                  <Icon name="library" />
                  <span>素材库</span>
                </button>
              )}
              <button
                type="button"
                className="rx-sb-ai-gen-btn"
                disabled={!projectId || !list.length}
                onClick={() => setBatchGenOpen(true)}
                title="调用即梦 / 可灵 / MiniMax H3 / 聚合中转 API 批量为分镜生成全新原创画面"
              >
                <Icon name="sparkles" />
                <span>AI 生片</span>
              </button>
            </div>

            <div className="rx-sb-tool-grp" role="group" aria-label="分镜编排工具">
              <button
                type="button"
                onClick={insertVideoShotAfterSelected}
                title="在当前选中分镜后新增一个镜头段落"
              >
                <Icon name="plus" />
                <span>镜头</span>
              </button>
              <button
                type="button"
                onClick={insertChapterCardAfterSelected}
                title="在当前选中镜头后插入一张 2x 超清动态章节观点字卡"
              >
                <Icon name="sparkles" />
                <span>字卡</span>
              </button>
              <button
                type="button"
                onClick={toggleMultiCamFraming}
                title="自动在相邻镜头间交替 1.0x 原景与 1.15x 近景特写"
              >
                <Icon name="scan" />
                <span>双机位</span>
              </button>
              <button
                type="button"
                onClick={() => setTpOpen(true)}
                title="打开全屏大字滚屏提词器与逐镜拍摄指导单"
              >
                <Icon name="monitor" />
                <span>提词器</span>
              </button>
            </div>

            <div className="rx-sb-tool-grp" role="group" aria-label="标准字幕文件读写">
              <input
                ref={srtInputRef}
                type="file"
                accept=".srt,.vtt,text/plain"
                style={{ display: "none" }}
                onChange={e => {
                  const f = e.target.files?.[0];
                  e.target.value = "";
                  if (f) handleImportSrtFile(f);
                }}
              />
              {onTranscribeAudio && (
                <button
                  type="button"
                  disabled={asrBusy || srtBusy || !projectId}
                  onClick={() => onTranscribeAudio({ force: false })}
                  title="调用已配置的语音转写（ASR / 多模态音频）识别视频真实原声并回填精确时间轴字幕"
                >
                  <Icon name="sparkles" />
                  <span>{asrBusy ? "识别中…" : "识别字幕"}</span>
                </button>
              )}
              <button
                type="button"
                disabled={srtBusy || !projectId}
                onClick={() => srtInputRef.current?.click()}
                title="导入外部 .srt / .vtt 字幕文件（支持双语双行字幕自动识别对齐）"
              >
                <Icon name="captions" />
                <span>{srtBusy ? "导入中…" : "入 SRT"}</span>
              </button>
              <button
                type="button"
                disabled={!projectId}
                onClick={handleExportSrt}
                title="将当前分镜时间轴导出为标准 .srt 字幕文件"
              >
                <Icon name="download" />
                <span>导 SRT</span>
              </button>
            </div>

            {showBatchVoicePicker && (
              <div className="rx-sb-voice-picker" title="一键切换全片 AI 配音音色（含所有自定义复刻音色，无需去设置改默认音色）">
                <SelectBox
                  value={uniformVoice}
                  onChange={val => {
                    if (val === "__mixed__") return;
                    if (onApplyProjectVoice) {
                      onApplyProjectVoice(val, { enableTts: false });
                    } else {
                      onUpdateScenes(
                        list.map(s => ({
                          ...s,
                          narration: { ...(s.narration || {}), voice: val },
                        }))
                      );
                      matrixToast(`已将全片音色切换为「${voiceCatalog.labelOf(val)}」`, "ok", 2400);
                    }
                  }}
                  ariaLabel="全片 AI 配音音色快选"
                  options={batchVoiceOptions}
                />
              </div>
            )}

            <div className="rx-sb-batch-seg" role="group" aria-label="全片声音模式切换">
              <button
                type="button"
                className={allOriginal ? "active" : ""}
                onClick={() => {
                  onUpdateScenes(
                    list.map(s => ({
                      ...s,
                      audio_mode: "original_keep",
                      original_volume: s.original_volume > 0 ? s.original_volume : 1,
                    }))
                  );
                  matrixToast("已切换为全片「保留原声」", "ok", 2000);
                }}
                title="全片保留视频原声"
              >
                原声
              </button>
              <button
                type="button"
                className={allTts ? "active" : ""}
                onClick={() => {
                  onUpdateScenes(
                    list.map(s => ({
                      ...s,
                      audio_mode: "tts_replace",
                      original_volume: 0,
                    }))
                  );
                  matrixToast("已切换为全片「AI 配音」", "info", 2000);
                }}
                title="全片使用 AI 语音合成配音"
              >
                AI配音
              </button>
              <button
                type="button"
                className={list.length > 0 && list.every(s => s.audio_mode === "mute") ? "active" : ""}
                onClick={() => {
                  onUpdateScenes(list.map(s => ({ ...s, audio_mode: "mute", original_volume: 0 })));
                  matrixToast("已切换为全片「纯静音（仅配乐/画面）」", "info", 2000);
                }}
                title="全片人声静音（适合纯卡点配乐或图文感视频）"
              >
                静音
              </button>
            </div>
          </div>
        )}
      </div>

      {/* Scannable Storyboard Script Cards */}
      <div className="rx-sb-list">
        {list.map((sc, idx) => {
          const isSelected = sc.id === activeSceneId || (!activeSceneId && idx === 0);
          const startSec = Number(sc.visual?.start_sec || 0);
          const endSec = Number(sc.visual?.end_sec || startSec + 3);
          const clipSpan = Math.max(0.5, endSec - startSec).toFixed(1);
          const speedVal = Number(sc.visual?.speed || 1);
          const isTts = sc.audio_mode === "tts_replace";
          const isMuted = sc.audio_mode === "mute";
          const calloutTxt = (sc.callout?.text || "").trim();
          const visKind = sc.visual?.kind || "video_clip";
          const zoomVal = Number(sc.visual?.zoom_ratio || 1);
          const kbMode = sc.visual?.ken_burns || "none";
          const srcRaw = String(sc.visual?.source_path || "");
          const srcBaseSig = srcRaw ? srcRaw.split(/[\\/]/).pop() : "";
          const isSeedPlaceholder = isSeedOrEmptyPath(srcRaw);
          const hasCustomBroll = Boolean(
            sc.audio_source_path
            && !isSeedOrEmptyPath(sc.audio_source_path)
            && srcRaw
            && srcRaw !== sc.audio_source_path
          );
          const transType = sc.transition_out?.type || "none";
          const brollVer = brollVerMap[sc.id] || 0;
          const frameUrl = projectId && visKind !== "title_card"
            ? `/api/remix/projects/${projectId}/media-frame?sec=${startSec.toFixed(1)}&scene_id=${encodeURIComponent(sc.id)}&k=${encodeURIComponent(srcBaseSig)}${brollVer ? `&v=${brollVer}` : ""}`
            : "";
          const ttsStat = ttsInfoMap[sc.id];

          const camSelectValue = kbMode === "zoom_in" && visKind === "video_clip"
            ? "push_in"
            : kbMode === "zoom_out" && visKind === "video_clip"
              ? "pull_out"
              : zoomVal >= 1.22
                ? "zoom_126"
                : zoomVal >= 1.11
                  ? "zoom_115"
                  : zoomVal >= 1.04
                    ? "zoom_107"
                    : "wide_100";

          return (
            <article
              key={sc.id}
              className={`rx-sb-card ${isSelected ? "is-active" : ""} ${sc.enabled === false ? "is-disabled" : ""} ${fileDropIdx === idx ? "is-file-over" : ""}`}
              draggable
              onDragStart={() => setDragIdx(idx)}
              onDragOver={e => {
                e.preventDefault();
                const hasFiles = Array.from(e.dataTransfer?.types || []).includes("Files");
                if (hasFiles) {
                  e.dataTransfer.dropEffect = "copy";
                  if (fileDropIdx !== idx) setFileDropIdx(idx);
                }
              }}
              onDragLeave={e => {
                if (fileDropIdx === idx && !e.currentTarget.contains(e.relatedTarget)) {
                  setFileDropIdx(null);
                }
              }}
              onDrop={e => {
                e.preventDefault();
                setFileDropIdx(null);
                const droppedFiles = Array.from(e.dataTransfer?.files || []);
                if (droppedFiles.length > 1) {
                  setDragIdx(null);
                  handleBatchUploadFiles(droppedFiles);
                  return;
                }
                if (droppedFiles.length === 1) {
                  setDragIdx(null);
                  handleUploadSceneBroll(idx, sc, droppedFiles[0]);
                  return;
                }
                if (dragIdx !== null && dragIdx !== idx) moveScene(dragIdx, idx);
                setDragIdx(null);
              }}
              onClick={() => onSelectScene?.(sc.id)}
            >
              <div className="rx-sb-row-main">
                {/* Clean 16:10 Keyframe Thumbnail with Sleek Corner Overlay Tools */}
                <div className="rx-sb-vis">
                  <input
                    ref={el => { fileInputRefs.current[sc.id] = el; }}
                    type="file"
                    accept="video/*,image/*"
                    style={{ display: "none" }}
                    disabled={brollBusyId === sc.id || batchBusy}
                    onChange={e => {
                      const f = e.target.files?.[0];
                      e.target.value = "";
                      if (f) handleUploadSceneBroll(idx, sc, f);
                    }}
                  />
                  <div className="rx-sb-thumb-shell">
                    <button
                      type="button"
                      className={`rx-sb-thumb ${visKind === "title_card" ? "is-tcard" : ""}`}
                      onClick={e => {
                        e.stopPropagation();
                        onSelectScene?.(sc.id);
                        if (visKind === "video_clip") onSeekTo?.(startSec);
                      }}
                      title={visKind === "title_card" ? "点击在左侧画布预览观点卡；右上角或拖入文件可直接替换画面" : "点击在左侧画布跳播此镜头（支持直接拖入文件替换画面）"}
                    >
                      {visKind === "title_card" ? (
                        <div className="rx-sb-tcard-mini">
                          <span>✦ 观点卡</span>
                          <b>{(sc.visual?.card_title || sc.label || "核心观点").slice(0, 14)}</b>
                        </div>
                      ) : frameUrl ? (
                        <img
                          src={frameUrl}
                          alt=""
                          loading="lazy"
                          style={zoomVal > 1.02 ? { transform: `scale(${Math.min(1.22, zoomVal)})` } : undefined}
                        />
                      ) : (
                        <div className="rx-sb-thumb-ph"><Icon name="film" /></div>
                      )}
                      <span className="rx-sb-play-ic"><Icon name="play" /></span>
                      <span className="rx-sb-time-overlay">
                        {visKind === "title_card" ? `${clipSpan}s 字卡` : `${fmtClock(startSec)}–${fmtClock(endSec)}`}
                      </span>
                    </button>

                    <div
                      className={`rx-thumb-corner-acts ${visKind === "title_card" || brollBusyId === sc.id ? "is-pinned" : ""}`}
                      onClick={e => e.stopPropagation()}
                    >
                      <button
                        type="button"
                        disabled={brollBusyId === sc.id || batchBusy}
                        onClick={() => fileInputRefs.current[sc.id]?.click()}
                        title="上传本地视频或配图替换本段画面（也可直接拖拽文件到此卡片）"
                      >
                        {brollBusyId === sc.id ? "…" : (visKind === "title_card" ? "传画面" : "换")}
                      </button>
                      {onOpenHubPicker && (
                        <button
                          type="button"
                          disabled={brollBusyId === sc.id || batchBusy}
                          onClick={() => onOpenHubPicker(sc.id)}
                          title="从汇总预览库选用已下载作品替换本段画面"
                        >
                          库
                        </button>
                      )}
                      <button
                        type="button"
                        className="is-ai-gen"
                        disabled={!projectId || brollBusyId === sc.id || batchBusy}
                        onClick={() => setGenTargetSceneId(sc.id)}
                        title="用即梦 / 可灵 / MiniMax H3 / 中转 API 生成本镜视频或图片（支持沿用上一镜尾帧与多次抽卡）"
                      >
                        AI
                      </button>
                    </div>
                  </div>
                </div>

                {/* Right Clean Script Content */}
                <div className="rx-sb-content">
                  <div className="rx-sb-topline">
                    <span className="rx-sb-num">{String(idx + 1).padStart(2, "0")}</span>
                    <input
                      className="rx-sb-title-clean"
                      value={sc.label || ""}
                      onClick={e => e.stopPropagation()}
                      onChange={e => patchScene(idx, d => { d.label = e.target.value; return d; })}
                      placeholder={`镜头 ${idx + 1}`}
                      aria-label="分镜标题"
                    />

                    {/* Quiet Status Tags (shown concisely without form clutter) */}
                    <div className="rx-sb-meta-pills">
                      <span className="rx-meta-chip">{clipSpan}s</span>
                      {visKind === "title_card" && <span className="rx-meta-chip is-gold">大字金句卡</span>}
                      {sc.visual?.gen_meta?.model && (
                        <span className="rx-meta-chip is-accent" title={`由 ${sc.visual.gen_meta.model} 生成`}>
                          ✦ {sc.visual.gen_meta.model}
                        </span>
                      )}
                      {hasCustomBroll && <span className="rx-meta-chip is-accent">插播画面</span>}
                      {visKind === "video_clip" && zoomVal >= 1.08 && (
                        <span className="rx-meta-chip is-accent">特写 {zoomVal.toFixed(2)}x</span>
                      )}
                      {visKind === "video_clip" && kbMode !== "none" && (
                        <span className="rx-meta-chip is-accent">动态推拉</span>
                      )}
                      {transType !== "none" && <span className="rx-meta-chip">转场</span>}
                      {isTts && (
                        <span className="rx-meta-chip is-accent">
                          {sc.narration?.voice ? `🎙 ${voiceCatalog.labelOf(sc.narration.voice)}` : "AI 配音"}
                        </span>
                      )}
                      {isMuted && visKind !== "title_card" && <span className="rx-meta-chip">静音</span>}
                      {speedVal !== 1 && <span className="rx-meta-chip">{speedVal}x</span>}
                      {calloutTxt && <span className="rx-meta-chip is-gold">✦ {calloutTxt}</span>}
                      {sc.visual?.mirror && <span className="rx-meta-chip">镜像</span>}
                    </div>

                    {/* Hover / Active Subtle Reorder & Action Icons */}
                    <div className="rx-sb-quick-acts" onClick={e => e.stopPropagation()}>
                      <button type="button" disabled={idx === 0} onClick={() => moveScene(idx, idx - 1)} title="上移">↑</button>
                      <button type="button" disabled={idx >= list.length - 1} onClick={() => moveScene(idx, idx + 1)} title="下移">↓</button>
                      <button type="button" onClick={() => duplicateScene(idx)} title="复制片段"><Icon name="copy" /></button>
                      <button type="button" className="is-danger" disabled={list.length <= 1} onClick={() => removeScene(idx)} title="删除片段"><Icon name="trash" /></button>
                    </div>
                  </div>

                  {/* Chapter Card Dedicated Copy Inputs when visual.kind === "title_card" */}
                  {visKind === "title_card" && (
                    <div className="rx-sb-card-inputs" onClick={e => e.stopPropagation()}>
                      <input
                        value={sc.visual?.card_title || ""}
                        onChange={e => patchScene(idx, d => { d.visual.card_title = e.target.value; return d; })}
                        placeholder="章节卡片大标题（如：第二关：核实公告原件）…"
                      />
                      <input
                        value={sc.visual?.card_body || ""}
                        onChange={e => patchScene(idx, d => { d.visual.card_body = e.target.value; return d; })}
                        placeholder="卡片副文金句（精炼有力的一句话）…"
                      />
                    </div>
                  )}

                  {liveGenByScene[sc.id] && (
                    <div className="rx-sb-live-gen" onClick={e => e.stopPropagation()}>
                      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px" }}>
                        <span>✦ {liveGenByScene[sc.id].stage_label || "AI 云端生成中…"}</span>
                        <button type="button" className="rx-text-action" onClick={() => setGenTargetSceneId(sc.id)}>查看</button>
                      </div>
                      <div className="progress-track is-compact">
                        <div className="progress-fill" style={{ width: `${Math.max(8, liveGenByScene[sc.id].progress_pct || 12)}%` }} />
                      </div>
                    </div>
                  )}

                  {sc.visual?.shot_guide && (
                    <div className="rx-sb-shot-guide" onClick={e => e.stopPropagation()}>
                      <span>📷 跟拍/选材提示：</span>
                      <input
                        value={sc.visual.shot_guide}
                        onChange={e => patchScene(idx, d => { d.visual.shot_guide = e.target.value; return d; })}
                        placeholder="输入本镜拍摄动作或所需空镜说明…"
                      />
                    </div>
                  )}

                  {/* Full Auto-Height Primary Script (No Scrollbars!) */}
                  <div className="rx-sb-script-box" onClick={e => e.stopPropagation()}>
                    <AutoGrowTextarea
                      minRows={2}
                      className="rx-sb-clean-textarea"
                      value={sc.narration?.text || ""}
                      onChange={e => patchScene(idx, d => {
                        d.narration = d.narration || {};
                        d.narration.text = e.target.value;
                        return d;
                      })}
                      placeholder="输入该镜头的口播台词或屏幕主字幕（留空则不烧录字幕）…"
                    />

                    {bilingual && (
                      <div className="rx-sb-bi-block">
                        <span className="rx-sb-bi-badge">译</span>
                        <AutoGrowTextarea
                          minRows={1}
                          className="rx-sb-clean-textarea is-bilingual"
                          value={sc.narration?.bilingual_text || ""}
                          onChange={e => patchScene(idx, d => {
                            d.narration = d.narration || {};
                            d.narration.bilingual_text = e.target.value;
                            return d;
                          })}
                          placeholder="输入双语对照副字幕…"
                        />
                      </div>
                    )}
                  </div>
                </div>
              </div>

              {/* Progressive Disclosure: Parameter Inspector ONLY on Selected Scene */}
              {isSelected && (
                <div className="rx-sb-inspector" onClick={e => e.stopPropagation()}>
                  <div className="rx-ins-item">
                    <span className="rx-ins-lbl">画面</span>
                    <SelectBox
                      value={visKind === "title_card" ? "title_card" : "video_or_broll"}
                      onChange={val => {
                        if (val !== "title_card" && isSeedPlaceholder) {
                          matrixToast("请选择要放入该镜头的本地视频或配图文件", "info", 2800);
                          fileInputRefs.current[sc.id]?.click();
                          return;
                        }
                        patchScene(idx, d => {
                          if (val === "title_card") {
                            if (!d.audio_source_path && d.visual.source_path && !isSeedOrEmptyPath(d.visual.source_path)) {
                              d.audio_source_path = d.visual.source_path;
                            }
                            d.visual.kind = "title_card";
                            d.visual.ken_burns = "zoom_in";
                            if (!d.visual.card_title) d.visual.card_title = (d.label || "核心观点").slice(0, 24);
                            if (!d.visual.card_body) d.visual.card_body = (d.narration?.text || "").slice(0, 60);
                          } else {
                            d.visual.kind = d.visual.source_path?.match(/\.(jpg|jpeg|png|webp)$/i) ? "image_slide" : "video_clip";
                          }
                          return d;
                        });
                      }}
                      ariaLabel="该分镜画面形态"
                      options={[
                        {
                          value: "video_or_broll",
                          label: visKind === "image_slide"
                            ? "动态配图"
                            : (hasCustomBroll ? "插播画面" : "实拍视频"),
                        },
                        { value: "title_card", label: "观点字卡" },
                      ]}
                    />
                    {hasCustomBroll && (
                      <button
                        type="button"
                        className="rx-text-action"
                        onClick={() => patchScene(idx, d => {
                          d.visual.source_path = d.audio_source_path || primaryOrigSource;
                          d.visual.kind = "video_clip";
                          d.audio_source_path = "";
                          return d;
                        })}
                      >
                        还原
                      </button>
                    )}
                  </div>

                  {visKind !== "title_card" && (
                    <div className="rx-ins-item">
                      <span className="rx-ins-lbl">滤镜</span>
                      <SelectBox
                        value={sc.visual?.color_preset || "none"}
                        onChange={val => patchScene(idx, d => { d.visual.color_preset = val; return d; })}
                        ariaLabel="该分镜画面色调滤镜"
                        options={[
                          { value: "none", label: "原片直出" },
                          { value: "clean_vivid", label: "清透鲜明" },
                          { value: "warm_film", label: "暖调胶片" },
                          { value: "cool_tech", label: "冷调科技" },
                          { value: "high_contrast", label: "高反差" },
                        ]}
                      />
                    </div>
                  )}

                  {visKind === "video_clip" && (
                    <div className="rx-ins-item">
                      <span className="rx-ins-lbl">景别运镜</span>
                      <SelectBox
                        value={camSelectValue}
                        onChange={val => patchScene(idx, d => {
                          if (val === "zoom_107") {
                            d.visual.zoom_ratio = 1.07;
                            d.visual.ken_burns = "none";
                          } else if (val === "zoom_115") {
                            d.visual.zoom_ratio = 1.15;
                            d.visual.ken_burns = "none";
                          } else if (val === "zoom_126") {
                            d.visual.zoom_ratio = 1.26;
                            d.visual.ken_burns = "none";
                          } else if (val === "push_in") {
                            d.visual.zoom_ratio = 1.10;
                            d.visual.ken_burns = "zoom_in";
                          } else if (val === "pull_out") {
                            d.visual.zoom_ratio = 1.10;
                            d.visual.ken_burns = "zoom_out";
                          } else {
                            d.visual.zoom_ratio = 1.0;
                            d.visual.ken_burns = "none";
                          }
                          return d;
                        })}
                        ariaLabel="机位景别与推拉运镜"
                        options={[
                          { value: "wide_100", label: "1.0x 原景" },
                          { value: "zoom_107", label: "1.07x 轻推近景" },
                          { value: "zoom_115", label: "1.15x 近景特写" },
                          { value: "zoom_126", label: "1.26x 细节放大" },
                          { value: "push_in", label: "缓慢推进运镜" },
                          { value: "pull_out", label: "平缓拉远运镜" },
                        ]}
                      />
                    </div>
                  )}

                  <div className="rx-ins-item">
                    <span className="rx-ins-lbl">镜头截取</span>
                    <div className="rx-ins-time">
                      <input
                        type="number"
                        step="0.2"
                        min="0"
                        value={startSec}
                        aria-label="起始秒"
                        onChange={e => {
                          const v = Math.max(0, Number(e.target.value || 0));
                          patchScene(idx, draft => {
                            draft.visual.start_sec = v;
                            if (draft.visual.end_sec <= v + 0.4) draft.visual.end_sec = Number((v + 2.5).toFixed(1));
                            return draft;
                          });
                        }}
                      />
                      <span>s –</span>
                      <input
                        type="number"
                        step="0.2"
                        min="0.5"
                        value={endSec}
                        aria-label="结束秒"
                        onChange={e => {
                          const v = Math.max(startSec + 0.5, Number(e.target.value || startSec + 1));
                          patchScene(idx, draft => {
                            draft.visual.end_sec = v;
                            return draft;
                          });
                        }}
                      />
                      <span>s</span>
                    </div>
                  </div>

                  <div className="rx-ins-item">
                    <span className="rx-ins-lbl">音源</span>
                    <SelectBox
                      value={sc.audio_mode || "original_keep"}
                      onChange={val => patchScene(idx, d => {
                        d.audio_mode = val;
                        if (val === "tts_replace") d.original_volume = 0;
                        else if (val === "original_keep" && d.original_volume === 0) d.original_volume = 1;
                        return d;
                      })}
                      ariaLabel="该分镜声音模式"
                      options={[
                        { value: "original_keep", label: "保留原声" },
                        { value: "tts_replace", label: "AI 配音" },
                        { value: "mute", label: "静音" },
                      ]}
                    />
                  </div>

                  <div className="rx-ins-item">
                    <span className="rx-ins-lbl">倍速</span>
                    <SelectBox
                      value={String(sc.visual?.speed || 1)}
                      onChange={val => patchScene(idx, d => { d.visual.speed = Number(val); return d; })}
                      ariaLabel="画面倍速"
                      options={[
                        { value: "0.85", label: "0.85x" },
                        { value: "1", label: "1.0x" },
                        { value: "1.1", label: "1.1x" },
                        { value: "1.25", label: "1.25x" },
                        { value: "1.5", label: "1.5x" },
                      ]}
                    />
                  </div>

                  <div className="rx-ins-item">
                    <span className="rx-ins-lbl">转场</span>
                    <SelectBox
                      value={transType}
                      onChange={val => patchScene(idx, d => {
                        d.transition_out = { type: val, duration_sec: val === "none" ? 0.2 : 0.22 };
                        return d;
                      })}
                      ariaLabel="切入下一段转场"
                      options={[
                        { value: "none", label: "干脆硬切" },
                        { value: "smoothleft", label: "丝滑左推" },
                        { value: "fade", label: "柔和叠化" },
                        { value: "wipeleft", label: "快节奏擦除" },
                      ]}
                    />
                  </div>

                  <div className="rx-ins-item rx-ins-callout">
                    <span className="rx-ins-lbl">左上角标</span>
                    <input
                      value={sc.callout?.text || ""}
                      onChange={e => patchScene(idx, d => {
                        d.callout = d.callout || { position: "top_left" };
                        d.callout.text = e.target.value;
                        d.callout.enabled = Boolean(e.target.value.trim());
                        return d;
                      })}
                      placeholder="选填重点词（如 Verify）"
                    />
                  </div>

                  <div className="rx-ins-toggles">
                    <label className="rx-inline-switch">
                      <input
                        type="checkbox"
                        checked={Boolean(sc.visual?.mirror)}
                        onChange={e => patchScene(idx, d => { d.visual.mirror = e.target.checked; return d; })}
                      />
                      <span>镜像</span>
                    </label>
                    <label className="rx-inline-switch">
                      <input
                        type="checkbox"
                        checked={sc.enabled !== false}
                        onChange={e => patchScene(idx, d => { d.enabled = e.target.checked; return d; })}
                      />
                      <span>启用</span>
                    </label>
                  </div>

                  {isTts && (
                    <div className="rx-sb-tts-ctrl">
                      <div className="rx-ins-item rx-sb-scene-voice">
                        <span className="rx-ins-lbl">配音音色</span>
                        <SelectBox
                          value={String(sc.narration?.voice || "")}
                          onChange={val => patchScene(idx, d => {
                            d.narration = d.narration || {};
                            d.narration.voice = val;
                            return d;
                          })}
                          ariaLabel="该分镜配音音色"
                          options={buildRemixVoiceOptions(settings, sc.narration?.voice || "").options}
                        />
                      </div>
                      {ttsStat && (
                        <span className="mut" style={{ fontSize: "11px" }}>
                          {ttsStat.duration}s{ttsStat.cached ? "·缓存" : ""}
                        </span>
                      )}
                      <button
                        type="button"
                        className="ghost sm rx-compact-btn"
                        disabled={ttsBusyId === sc.id || !(sc.narration?.text || "").trim()}
                        onClick={() => previewSceneTts(sc)}
                      >
                        <Icon name="play" />
                        <span>{ttsBusyId === sc.id ? "合成中…" : "试听配音"}</span>
                      </button>
                    </div>
                  )}
                </div>
              )}
            </article>
          );
        })}
      </div>

      <RemixTeleprompterModal
        open={tpOpen}
        onClose={() => setTpOpen(false)}
        title={projectTitle || "分镜脚本滚屏提词跟拍器"}
        items={list.filter(s => s.enabled !== false)}
      />

      <RemixSceneGenModal
        open={Boolean(genTargetSceneId)}
        onClose={() => setGenTargetSceneId("")}
        projectId={projectId}
        scene={list.find(s => s.id === genTargetSceneId) || null}
        prevScene={(() => {
          const i = list.findIndex(s => s.id === genTargetSceneId);
          return i > 0 ? list[i - 1] : null;
        })()}
        aspect={spec?.canvas?.aspect || "9:16"}
        settings={settings}
        onOpenSettings={onOpenMediaGenSettings}
        onProjectSynced={proj => {
          setBrollVerMap(prev => ({ ...prev, [genTargetSceneId]: Date.now() }));
          onProjectSynced?.(proj);
        }}
      />

      <RemixBatchGenModal
        open={batchGenOpen}
        onClose={() => setBatchGenOpen(false)}
        projectId={projectId}
        scenes={list}
        aspect={spec?.canvas?.aspect || "9:16"}
        settings={settings}
        onOpenSettings={onOpenMediaGenSettings}
        onSubmitted={tasks => {
          const nextMap = {};
          (tasks || []).forEach(t => {
            if (t.scene_id && ACTIVE_GEN_STATES.has(t.status)) nextMap[t.scene_id] = t;
          });
          setLiveGenByScene(prev => ({ ...prev, ...nextMap }));
        }}
      />
    </div>
  );
}
