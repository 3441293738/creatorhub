import React, { useState, useEffect, useRef, useMemo } from "react";
import { createPortal } from "react-dom";
import { Icon, SelectBox } from "../ui/primitives";
import { PLATFORMS, PF_MAP, matrixApi, matrixToast, safeThumb, fmtCount } from "./constants";

const TOPIC_EXAMPLES = [
  "跨境电商选品 SaaS 工具",
  "家用半自动意式咖啡机",
  "AI 办公提效实战课",
  "同城门店获客引流方案",
];

function fmtClock(sec) {
  const s = Math.max(0, Math.round(Number(sec) || 0));
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

export function normalizeTeleprompterBeats(rawItems = []) {
  return (rawItems || []).map((it, idx) => {
    // 兼容 ReplicationPlan.beats 与 RemixSpec.scenes 两种结构
    if (it.visual || it.narration) {
      const st = Number(it.visual?.start_sec || 0);
      const ed = Number(it.visual?.end_sec || st + 4);
      const dur = Math.max(1.5, Number((ed - st).toFixed(1)));
      return {
        id: it.id || `tp_${idx + 1}`,
        index: idx + 1,
        role: it.label || `镜头 ${idx + 1}`,
        duration_sec: dur,
        shot_guide: it.visual?.shot_guide || (it.visual?.kind === "title_card" ? "动态观点过场卡（免实拍）" : "自然面对镜头表达或搭配对应特写空镜"),
        narration_text: it.narration?.text || it.visual?.card_body || "",
        bilingual_text: it.narration?.bilingual_text || "",
      };
    }
    return {
      id: `beat_${idx + 1}`,
      index: idx + 1,
      role: it.role || `分镜 ${idx + 1}`,
      duration_sec: Math.max(1.5, Number(it.duration_sec || 4.5)),
      shot_guide: it.shot_guide || "中近景自然表达",
      narration_text: it.narration_text || "",
      bilingual_text: it.bilingual_text || "",
    };
  });
}

export function exportShootingMarkdown(title, formulaSummary, beats) {
  const lines = [
    `# 🎬 爆款复刻实拍跟拍单：${title || "未命名脚本"}`,
    "",
    formulaSummary ? `> **爆款流量公式**：${formulaSummary}` : "",
    `> **预计成片总长**：${beats.reduce((a, b) => a + Number(b.duration_sec || 0), 0).toFixed(1)} 秒（共 ${beats.length} 镜）`,
    "",
    "---",
    "",
  ].filter(Boolean);

  beats.forEach((b, i) => {
    lines.push(`### 镜头 #${String(i + 1).padStart(2, "0")}｜${b.role}（建议时长 ${b.duration_sec}s）`);
    lines.push(`- **📷 拍摄景别与动作指导**：${b.shot_guide || "中近景自然表达"}`);
    lines.push(`- **🎙️ 口播台词**：${b.narration_text || "（空镜/观点卡展示）"}`);
    if (b.bilingual_text) {
      lines.push(`- **🌐 中文对照**：${b.bilingual_text}`);
    }
    lines.push("");
  });

  const blob = new Blob([lines.join("\n")], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${(title || "爆款复刻跟拍单").replace(/[\\/:*?"<>|]/g, "_").slice(0, 40)}.md`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
}

/**
 * 全屏高对比度「分镜滚屏提词跟拍器」（支持 3-2-1 倒计时、语速调节、提词器光学镜像翻转、逐镜动作提示）。
 */
export function RemixTeleprompterModal({
  open,
  onClose,
  title = "爆款复刻跟拍提词器",
  formulaSummary = "",
  items = [],
}) {
  const beats = useMemo(() => normalizeTeleprompterBeats(items), [items]);
  const scrollBoxRef = useRef(null);
  const beatRefs = useRef({});

  const [scrolling, setScrolling] = useState(false);
  const [countdown, setCountdown] = useState(0);
  const [speed, setSpeed] = useState(1.0);
  const [fontSize, setFontSize] = useState(36);
  const [mirrored, setMirrored] = useState(false);
  const [activeIdx, setActiveIdx] = useState(0);
  const [elapsedSec, setElapsedSec] = useState(0);

  const totalSec = useMemo(
    () => beats.reduce((acc, b) => acc + Number(b.duration_sec || 4), 0),
    [beats]
  );

  useEffect(() => {
    if (!open) {
      setScrolling(false);
      setCountdown(0);
      setElapsedSec(0);
      setActiveIdx(0);
    }
  }, [open]);

  // 3-2-1 开拍倒计时
  useEffect(() => {
    if (!open || countdown <= 0) return undefined;
    const t = setTimeout(() => {
      if (countdown === 1) {
        setCountdown(0);
        setScrolling(true);
      } else {
        setCountdown(c => c - 1);
      }
    }, 850);
    return () => clearTimeout(t);
  }, [open, countdown]);

  // 平滑像素级自动滚屏与当前分镜联动高亮
  useEffect(() => {
    if (!open || !scrolling) return undefined;
    const stepMs = 40;
    const timer = setInterval(() => {
      const box = scrollBoxRef.current;
      if (!box) return;
      const maxScroll = Math.max(1, box.scrollHeight - box.clientHeight);
      // 按总时长与倍率自适应计算每帧滚动像素
      const pxPerSec = Math.max(26, maxScroll / Math.max(8, totalSec)) * speed;
      const nextTop = box.scrollTop + pxPerSec * (stepMs / 1000);
      if (nextTop >= maxScroll - 2) {
        box.scrollTop = maxScroll;
        setScrolling(false);
      } else {
        box.scrollTop = nextTop;
      }
      setElapsedSec(s => s + stepMs / 1000);

      // 检测当前处于视口上中部的分镜并同步左侧拍摄指导
      const midY = box.scrollTop + box.clientHeight * 0.34;
      for (let i = beats.length - 1; i >= 0; i -= 1) {
        const el = beatRefs.current[i];
        if (el && el.offsetTop <= midY) {
          setActiveIdx(i);
          break;
        }
      }
    }, stepMs);
    return () => clearInterval(timer);
  }, [open, scrolling, speed, totalSec, beats.length]);

  useEffect(() => {
    if (!open) return undefined;
    const onKey = e => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose?.();
      } else if (e.key === " ") {
        e.preventDefault();
        if (scrolling) {
          setScrolling(false);
        } else {
          setCountdown(0);
          setScrolling(true);
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, scrolling, onClose]);

  if (!open) return null;

  const activeBeat = beats[activeIdx] || beats[0] || {};

  const jumpToBeat = idx => {
    setActiveIdx(idx);
    const el = beatRefs.current[idx];
    const box = scrollBoxRef.current;
    if (el && box) {
      box.scrollTo({ top: Math.max(0, el.offsetTop - 40), behavior: "smooth" });
    }
  };

  const resetToTop = () => {
    setScrolling(false);
    setCountdown(0);
    setElapsedSec(0);
    setActiveIdx(0);
    if (scrollBoxRef.current) scrollBoxRef.current.scrollTop = 0;
  };

  return createPortal(
    <div className="mx-modal-backdrop rx-tp-backdrop" role="dialog" aria-modal="true" aria-label="滚屏提词跟拍器">
      <div className="rx-tp-shell">
        {/* Top Control Bar */}
        <div className="rx-tp-topbar">
          <div className="rx-tp-title">
            <Icon name="film" />
            <b>{title}</b>
            <span className="rx-tp-clock">
              {fmtClock(elapsedSec)} / 预计 {fmtClock(totalSec)}
            </span>
          </div>

          <div className="rx-tp-ctrls">
            <div className="rx-pill-group" role="group" aria-label="提词字号">
              {[
                { px: 28, label: "小字" },
                { px: 36, label: "标准" },
                { px: 46, label: "大字" },
                { px: 56, label: "特大" },
              ].map(f => (
                <button
                  key={f.px}
                  type="button"
                  className={fontSize === f.px ? "active" : ""}
                  onClick={() => setFontSize(f.px)}
                >
                  {f.label}
                </button>
              ))}
            </div>

            <div className="rx-tp-speed-box">
              <span>滚速 {speed.toFixed(1)}x</span>
              <input
                type="range"
                min="0.5"
                max="2.2"
                step="0.1"
                value={speed}
                onChange={e => setSpeed(Number(e.target.value))}
                aria-label="提词器滚动速度"
              />
            </div>

            <button
              type="button"
              className={`ghost sm rx-compact-btn ${mirrored ? "is-on" : ""}`}
              onClick={() => setMirrored(m => !m)}
              title="适配物理分光提词器镜片的水平镜像翻转"
            >
              <span>镜面翻转</span>
            </button>

            <button
              type="button"
              className="ghost sm rx-compact-btn"
              onClick={() => exportShootingMarkdown(title, formulaSummary, beats)}
            >
              <Icon name="download" />
              <span>导出跟拍单</span>
            </button>

            <button type="button" className="ghost sm" onClick={onClose} aria-label="退出提词器">
              <Icon name="x" />
            </button>
          </div>
        </div>

        {/* Main Split Body: Left Shot List + Right High-Contrast Teleprompter */}
        <div className="rx-tp-body">
          <aside className="rx-tp-sidebar" aria-label="分镜拍摄清单">
            <div className="rx-tp-side-head">
              <b>分镜跟拍清单（共 {beats.length} 镜）</b>
              <small>点选任一镜可跳转重拍</small>
            </div>
            <div className="rx-tp-beat-list">
              {beats.map((b, i) => (
                <button
                  key={b.id}
                  type="button"
                  className={`rx-tp-beat-item ${i === activeIdx ? "active" : ""}`}
                  onClick={() => jumpToBeat(i)}
                >
                  <div className="rx-tp-beat-top">
                    <span className="rx-tp-idx">#{String(i + 1).padStart(2, "0")}</span>
                    <b>{b.role}</b>
                    <em>{b.duration_sec}s</em>
                  </div>
                  <p>📷 {b.shot_guide}</p>
                </button>
              ))}
            </div>
          </aside>

          <div className="rx-tp-stage">
            {/* Pinned Current Camera Action Cue Banner */}
            <div className="rx-tp-cue-bar">
              <span className="rx-tp-cue-tag">
                当前第 {activeIdx + 1}/{beats.length} 镜 · {activeBeat.role || "准备开拍"}（{activeBeat.duration_sec}s）
              </span>
              <b>📷 拍摄提示：{activeBeat.shot_guide || "平视镜头自然表达"}</b>
            </div>

            {/* Eye-Line Focus Guide Marker */}
            <div className="rx-tp-eyeline" aria-hidden="true">
              <span>▶ 视线阅读基准线</span>
            </div>

            {countdown > 0 && (
              <div className="rx-tp-countdown" aria-live="assertive">
                <span>{countdown}</span>
                <small>准备看镜头开拍…</small>
              </div>
            )}

            <div
              ref={scrollBoxRef}
              className={`rx-tp-scroll ${mirrored ? "is-mirrored" : ""}`}
              style={{ fontSize: `${fontSize}px` }}
            >
              <div className="rx-tp-spacer-top" />
              {beats.map((b, idx) => (
                <div
                  key={b.id}
                  ref={el => { beatRefs.current[idx] = el; }}
                  className={`rx-tp-script-block ${idx === activeIdx ? "is-current" : ""}`}
                >
                  <div className="rx-tp-block-meta">
                    #{String(idx + 1).padStart(2, "0")} {b.role}（{b.duration_sec}s） · 📷 {b.shot_guide}
                  </div>
                  <div className="rx-tp-block-lines">
                    {b.narration_text || "（此段展示观点卡或空镜画面，无需口播）"}
                  </div>
                  {b.bilingual_text && (
                    <div className="rx-tp-block-bi">{b.bilingual_text}</div>
                  )}
                </div>
              ))}
              <div className="rx-tp-spacer-bot" />
            </div>

            {/* Bottom Floating Transport */}
            <div className="rx-tp-foot">
              <button type="button" className="ghost sm" onClick={resetToTop}>
                <Icon name="refresh" />
                <span>回到开头</span>
              </button>

              {scrolling ? (
                <button type="button" className="rx-tp-main-btn is-pause" onClick={() => setScrolling(false)}>
                  <span>❚❚ 暂停滚屏（空格键）</span>
                </button>
              ) : (
                <>
                  <button
                    type="button"
                    className="ghost sm"
                    disabled={countdown > 0}
                    onClick={() => setCountdown(3)}
                  >
                    <span>3秒倒计时开拍</span>
                  </button>
                  <button type="button" className="rx-tp-main-btn" onClick={() => { setCountdown(0); setScrolling(true); }}>
                    <Icon name="play" />
                    <span>立即开始滚屏（空格键）</span>
                  </button>
                </>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>,
    document.body
  );
}

/**
 * 三步极简「爆款复刻向导」（1. 选对标爆款填新主题 -> 2. 核对分镜脚本/提词跟拍 -> 3. 拖入自有素材合成 100% 原创工程）。
 */
export function RemixReplicateModal({
  open,
  onClose,
  initialRef = null,
  defaultPlatform = "douyin",
  ttsReady = false,
  onProjectCreated,
}) {
  const [step, setStep] = useState(1); // 1 | 2 | 3
  const [refMode, setRefMode] = useState("hub"); // hub | paste
  const [selectedRef, setSelectedRef] = useState(null);
  const [showHubPicker, setShowHubPicker] = useState(false);
  const [hubQuery, setHubQuery] = useState("");
  const [hubItems, setHubItems] = useState([]);
  const [hubLoading, setHubLoading] = useState(false);
  const [pastedRefText, setPastedRefText] = useState("");

  const [myTopic, setMyTopic] = useState("");
  const [myPoints, setMyPoints] = useState("");
  const [targetPf, setTargetPf] = useState("douyin");
  const [targetLang, setTargetLang] = useState("zh");
  const [structureMode, setStructureMode] = useState("follow_ref");
  const [beatCount, setBeatCount] = useState("0");
  const [targetDur, setTargetDur] = useState("0");
  const [customPrompt, setCustomPrompt] = useState("");

  const [planBusy, setPlanBusy] = useState(false);
  const [planElapsed, setPlanElapsed] = useState(0);
  const [plan, setPlan] = useState(null);
  const planAbortRef = useRef(null);

  const [ownAssets, setOwnAssets] = useState([]); // [{ source_path, filename, visual_kind, duration_sec }]
  const [uploadingAssets, setUploadingAssets] = useState(false);
  const [assetDragOver, setAssetDragOver] = useState(false);
  const [audioPref, setAudioPref] = useState("auto");
  const [visualTheme, setVisualTheme] = useState("clean_editorial");
  const [qualityPreset, setQualityPreset] = useState("high");
  const [insertCards, setInsertCards] = useState(false);
  const [cleanCanvas, setCleanCanvas] = useState(false);
  const [creatingProj, setCreatingProj] = useState(false);
  const [tpOpen, setTpOpen] = useState(false);

  useEffect(() => {
    if (!open) {
      if (planAbortRef.current) {
        planAbortRef.current.abort();
        planAbortRef.current = null;
      }
      setAssetDragOver(false);
      return;
    }
    setStep(1);
    setPlan(null);
    setOwnAssets([]);
    setAssetDragOver(false);
    setTargetPf(initialRef?.platform || defaultPlatform || "douyin");
    if (initialRef && (initialRef.source_id || initialRef.desc || initialRef.title)) {
      setSelectedRef(initialRef);
      setRefMode("hub");
      setShowHubPicker(false);
    } else {
      setSelectedRef(null);
      setShowHubPicker(true);
    }
  }, [open, initialRef, defaultPlatform]);

  // 支持按 Escape 快捷关闭复刻向导（提词器打开或请求进行中除外）
  useEffect(() => {
    if (!open) return undefined;
    const onKey = e => {
      if (e.key === "Escape" && !planBusy && !creatingProj && !tpOpen) {
        e.preventDefault();
        onClose?.();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, planBusy, creatingProj, tpOpen, onClose]);

  useEffect(() => {
    if (!open || refMode !== "hub" || (!showHubPicker && selectedRef)) return undefined;
    let cancelled = false;
    const timer = setTimeout(async () => {
      setHubLoading(true);
      try {
        const qs = new URLSearchParams({
          page: "1",
          page_size: "12",
          sort: "most_liked",
          q: hubQuery.trim(),
        });
        const res = await matrixApi(`/api/matrix/media-hub?${qs}`);
        if (!cancelled) setHubItems(Array.isArray(res.items) ? res.items : []);
      } catch (_) {
      } finally {
        if (!cancelled) setHubLoading(false);
      }
    }, hubQuery.trim() ? 240 : 0);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [open, refMode, showHubPicker, hubQuery, Boolean(selectedRef)]);

  useEffect(() => {
    if (!planBusy) {
      setPlanElapsed(0);
      return undefined;
    }
    const t0 = Date.now();
    const timer = setInterval(() => setPlanElapsed(Math.floor((Date.now() - t0) / 1000)), 1000);
    return () => clearInterval(timer);
  }, [planBusy]);

  if (!open) return null;

  const initBlankCustomPlan = () => {
    const titleSeed = myTopic.trim() || "自定义分镜创作";
    const count = Number(beatCount) >= 2 ? Number(beatCount) : 4;
    const tot = Number(targetDur) >= 8 ? Number(targetDur) : count * 5;
    const per = Number((tot / count).toFixed(1));
    const blankBeats = Array.from({ length: count }, (_, i) => ({
      index: i + 1,
      role: `镜头 ${String(i + 1).padStart(2, "0")}`,
      duration_sec: per,
      shot_scale: i % 2 === 0 ? "closeup" : "wide",
      shot_guide: "自由实拍画面或拖入空镜/配图",
      formula_hint: "",
      narration_text: "",
      bilingual_text: "",
      callout_text: "",
    }));
    setPlan({
      reference_title: "",
      my_topic: titleSeed,
      viral_formula_summary: "自由空白分镜模式（可随意增删镜头、填词跟拍或混剪铺轨）",
      project_title: titleSeed,
      target_platform: targetPf,
      target_language: targetLang,
      header_title: titleSeed.slice(0, 24),
      header_subtitle: "",
      footer_text: "",
      cover_headline: titleSeed.slice(0, 24),
      highlight_keywords: [],
      total_duration_sec: tot,
      beats: blankBeats,
    });
    setStep(2);
  };

  const generatePlan = async ({ localFast = false } = {}) => {
    if (!myTopic.trim()) {
      matrixToast("请先输入你要创作的「主题 / 产品 / 关键词」（或点左下角空白自建分镜）", "info");
      return;
    }
    if (planAbortRef.current) {
      planAbortRef.current.abort();
    }
    const ctrl = new AbortController();
    planAbortRef.current = ctrl;
    setPlanBusy(true);
    try {
      const payload = {
        source_kind: refMode === "hub" && selectedRef?.source_kind ? selectedRef.source_kind : "",
        source_id: refMode === "hub" && selectedRef?.source_id ? Number(selectedRef.source_id) : null,
        transcript_id: refMode === "hub" && selectedRef?.transcript_id ? Number(selectedRef.transcript_id) : null,
        raw_reference_text: refMode === "paste" ? pastedRefText : (selectedRef?.desc || selectedRef?.title || ""),
        my_topic: myTopic.trim(),
        my_selling_points: myPoints.trim(),
        target_platform: targetPf,
        target_language: targetLang,
        structure_mode: structureMode,
        beat_count: Number(beatCount || 0),
        target_duration_sec: Number(targetDur || 0),
        custom_instruction: customPrompt.trim(),
        local_fast: localFast,
      };
      const res = await matrixApi("/api/remix/replicate/plan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: ctrl.signal,
        body: JSON.stringify(payload),
      });
      if (res.plan) {
        setPlan(res.plan);
        setStep(2);
        if (res.usage?.fallback) {
          matrixToast("模型连接超时，已使用本地爆款公式引擎为你生成完整复刻脚本！", "info", 4200);
        } else {
          matrixToast(`已提取爆款骨架并生成 ${res.plan.beats?.length || 0} 段原创分镜脚本！`, "ok", 3000);
        }
      }
    } catch (e) {
      if (e?.name !== "AbortError") {
        matrixToast("生成复刻脚本失败：" + e.message, "err", 5000);
      }
    } finally {
      if (planAbortRef.current === ctrl) {
        planAbortRef.current = null;
      }
      setPlanBusy(false);
    }
  };

  const cancelPlanGeneration = () => {
    if (planAbortRef.current) {
      planAbortRef.current.abort();
      planAbortRef.current = null;
    }
    setPlanBusy(false);
    matrixToast("已取消复刻脚本生成", "info");
  };

  const moveOwnAsset = (fromIdx, toIdx) => {
    setOwnAssets(prev => {
      if (toIdx < 0 || toIdx >= prev.length || fromIdx === toIdx) return prev;
      const next = [...prev];
      const [moved] = next.splice(fromIdx, 1);
      next.splice(toIdx, 0, moved);
      return next;
    });
  };

  const recalcPlanTotal = draft => {
    draft.beats = (draft.beats || []).map((b, i) => ({ ...b, index: i + 1 }));
    draft.total_duration_sec = Number(
      draft.beats.reduce((acc, b) => acc + Number(b.duration_sec || 4), 0).toFixed(1)
    );
    return draft;
  };

  const patchBeat = (idx, updater) => {
    setPlan(prev => {
      if (!prev) return prev;
      const next = structuredClone(prev);
      next.beats = (next.beats || []).map((b, i) => (i === idx ? updater(b) : b));
      return recalcPlanTotal(next);
    });
  };

  const addBeatRow = () => {
    setPlan(prev => {
      if (!prev) return prev;
      const next = structuredClone(prev);
      if ((next.beats || []).length >= 24) return prev;
      next.beats.push({
        index: next.beats.length + 1,
        role: `镜头 ${String(next.beats.length + 1).padStart(2, "0")}`,
        duration_sec: 4.5,
        shot_scale: "closeup",
        shot_guide: "自由实拍或展示对应空镜画面",
        formula_hint: "",
        narration_text: "",
        bilingual_text: "",
        callout_text: "",
      });
      return recalcPlanTotal(next);
    });
  };

  const moveBeatRow = (fromIdx, toIdx) => {
    setPlan(prev => {
      if (!prev) return prev;
      const list = prev.beats || [];
      if (toIdx < 0 || toIdx >= list.length || fromIdx === toIdx) return prev;
      const next = structuredClone(prev);
      const [moved] = next.beats.splice(fromIdx, 1);
      next.beats.splice(toIdx, 0, moved);
      return recalcPlanTotal(next);
    });
  };

  const removeBeatRow = idx => {
    setPlan(prev => {
      if (!prev || (prev.beats || []).length <= 1) return prev;
      const next = structuredClone(prev);
      next.beats.splice(idx, 1);
      return recalcPlanTotal(next);
    });
  };

  const handleUploadOwnFiles = async fileList => {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    setUploadingAssets(true);
    try {
      const fd = new FormData();
      files.slice(0, 20).forEach(f => fd.append("files", f));
      const res = await matrixApi("/api/remix/replicate/upload-assets", {
        method: "POST",
        body: fd,
      });
      if (Array.isArray(res.assets)) {
        setOwnAssets(prev => [...prev, ...res.assets].slice(0, 24));
        matrixToast(`已添加 ${res.assets.length} 个自有素材到复刻素材池`, "ok", 2600);
      }
    } catch (e) {
      matrixToast("上传自有素材失败：" + e.message, "err", 4500);
    } finally {
      setUploadingAssets(false);
    }
  };

  const handleCreateProject = async ({ openCanvas = false } = {}) => {
    if (!plan?.beats?.length) return;
    setCreatingProj(true);
    try {
      const res = await matrixApi("/api/remix/replicate/create-project", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          plan,
          asset_paths: ownAssets.map(a => a.source_path),
          recipe_id: targetLang !== "zh" ? "global_dubbing" : "ai_narration_remix",
          audio_mode_pref: audioPref,
          insert_quote_cards: insertCards,
          clean_canvas: cleanCanvas,
          visual_theme: visualTheme,
          quality_preset: qualityPreset,
        }),
      });
      if (res.project) {
        matrixToast(
          openCanvas
            ? `已按 ${plan.beats.length} 段复刻分镜构建「无限 API 画布」，可直接连线调即梦 / 可灵 / H3 批量生片！`
            : res.pure_card_mode
              ? "已创建 100% 原创「动态观点卡 / 待跟拍」复刻工程！可直接渲染字卡成片或逐镜 AI 生片/拖入实拍"
              : `已用你的 ${res.assets_used} 个自有素材自动配轨生成 100% 原创复刻工程！`,
          "ok",
          4800
        );
        onProjectCreated?.(res.project, { openCanvas });
        onClose?.();
      }
    } catch (e) {
      matrixToast("创建复刻工程失败：" + e.message, "err", 5000);
    } finally {
      setCreatingProj(false);
    }
  };

  return createPortal(
    <>
      <div
        className="mx-modal-backdrop"
        role="dialog"
        aria-modal="true"
        aria-label="一键复刻爆款向导"
        onClick={e => {
          if (e.target === e.currentTarget && !planBusy && !creatingProj && !tpOpen) onClose?.();
        }}
      >
        <div className="mx-modal-card rx-replicate-modal">
          {/* Header + 3-Step Stepper */}
          <div className="mx-modal-head">
            <h3>
              <Icon name="sparkles" />
              <span>爆款复刻向导（借爆款骨架 · 造 100% 原创作品）</span>
            </h3>
            <button type="button" className="ghost sm" onClick={onClose} disabled={planBusy || creatingProj}>
              <Icon name="x" />
            </button>
          </div>

          <div className="rx-rep-stepper" role="tablist" aria-label="爆款复刻步骤">
            <button type="button" className={step === 1 ? "active" : (step > 1 ? "done" : "")} onClick={() => setStep(1)}>
              <span>1. 选对标爆款 & 新主题</span>
            </button>
            <button type="button" disabled={!plan} className={step === 2 ? "active" : (step > 2 ? "done" : "")} onClick={() => plan && setStep(2)}>
              <span>2. 复刻分镜脚本 & 提词跟拍</span>
            </button>
            <button type="button" disabled={!plan} className={step === 3 ? "active" : ""} onClick={() => plan && setStep(3)}>
              <span>3. 导入自有素材合成成片</span>
            </button>
          </div>

          {/* 选择参考样本与目标创作主题 */}
          {step === 1 && (
            <div className="rx-rep-body">
              <div className="rx-rep-section">
                <div className="rx-field-head">
                  <label>① 选择要借用结构的「对标爆款样本」（绝不引用原视频画面）</label>
                  <div className="rx-pill-group">
                    <button type="button" className={refMode === "hub" ? "active" : ""} onClick={() => setRefMode("hub")}>
                      从预览库选爆款
                    </button>
                    <button type="button" className={refMode === "paste" ? "active" : ""} onClick={() => setRefMode("paste")}>
                      直接粘贴爆款文案
                    </button>
                  </div>
                </div>

                {refMode === "paste" ? (
                  <textarea
                    rows={3}
                    value={pastedRefText}
                    onChange={e => setPastedRefText(e.target.value)}
                    placeholder="粘贴任意同行高赞作品的口播文案、标题或结构描述（留空也可直接按平台黄金漏斗公式生成）…"
                  />
                ) : selectedRef && !showHubPicker ? (
                  <div className="rx-rep-selected-ref">
                    <div className="rx-rep-ref-info">
                      <span className="rx-meta-chip is-accent">
                        {PF_MAP[selectedRef.platform]?.name || selectedRef.platform || "对标样本"}
                      </span>
                      <b>{(selectedRef.title || selectedRef.desc || `作品 #${selectedRef.source_id}`).slice(0, 68)}</b>
                      {selectedRef.author_name && <small className="mut">@{selectedRef.author_name}</small>}
                    </div>
                    <div className="rx-rep-ref-acts">
                      <button type="button" className="ghost sm rx-compact-btn" onClick={() => setShowHubPicker(true)}>
                        <span>更换样本</span>
                      </button>
                      <button
                        type="button"
                        className="ghost sm rx-compact-btn"
                        onClick={() => {
                          setSelectedRef(null);
                          setShowHubPicker(true);
                        }}
                        title="清除对标样本，直接按平台爆款公式创作"
                      >
                        <span>清除</span>
                      </button>
                    </div>
                  </div>
                ) : (
                  <div className="rx-rep-hub-box">
                    <div className="rx-rep-hub-search">
                      <Icon name="search" />
                      <input
                        value={hubQuery}
                        onChange={e => setHubQuery(e.target.value)}
                        placeholder="按关键词搜索汇总预览库中的高赞对标作品（按点赞排序）…"
                      />
                      {selectedRef && (
                        <button
                          type="button"
                          className="ghost sm rx-compact-btn"
                          onClick={() => setShowHubPicker(false)}
                        >
                          保持已选
                        </button>
                      )}
                    </div>
                    <div className="rx-rep-hub-grid">
                      {hubLoading ? (
                        <div className="mut" style={{ padding: "14px", fontSize: "12px" }}>正在加载高赞爆款样本…</div>
                      ) : hubItems.length === 0 ? (
                        <div className="mut" style={{ padding: "14px", fontSize: "12px" }}>
                          暂无匹配作品，可切换到右上角「直接粘贴爆款文案」或直接填写下方主题生成
                        </div>
                      ) : (
                        hubItems.map(it => {
                          const thumb = safeThumb(it.cover_url);
                          return (
                            <button
                              key={it.uid}
                              type="button"
                              className="rx-rep-hub-item"
                              onClick={() => {
                                setSelectedRef({
                                  source_kind: it.source_kind,
                                  source_id: it.id,
                                  transcript_id: it.transcript_id || null,
                                  platform: it.platform,
                                  title: (it.desc || "").split(/\r?\n/)[0],
                                  desc: it.desc || "",
                                  author_name: it.author_name || "",
                                });
                                setShowHubPicker(false);
                              }}
                            >
                              {thumb ? <img src={thumb} alt="" loading="lazy" /> : <span className="rx-rep-ph"><Icon name="film" /></span>}
                              <div className="rx-rep-hub-meta">
                                <b>{(it.desc || "无标题作品").slice(0, 38)}</b>
                                <small className="mut">
                                  {PF_MAP[it.platform]?.short || it.platform} · ♥ {fmtCount(it.like_count)}
                                  {it.transcript_status === "done" ? " · 已提逐字稿" : ""}
                                </small>
                              </div>
                            </button>
                          );
                        })
                      )}
                    </div>
                  </div>
                )}
              </div>

              <div className="rx-rep-section">
                <div className="rx-field-head" style={{ flexDirection: "column", alignItems: "flex-start", gap: "6px" }}>
                  <label>② 输入你要迁移复刻的「新赛道 / 产品 / 主题」*</label>
                  <div className="rx-rep-examples">
                    {TOPIC_EXAMPLES.map(ex => (
                      <button key={ex} type="button" className="rx-chip" onClick={() => setMyTopic(ex)}>
                        + {ex}
                      </button>
                    ))}
                  </div>
                </div>
                <input
                  value={myTopic}
                  onChange={e => setMyTopic(e.target.value)}
                  placeholder="例如：独立站跨境选品工具 / 门店团购引流 / 零基础 Python 自动化课…"
                  maxLength={120}
                />

                <div className="form-grid" style={{ marginTop: "10px" }}>
                  <div className="form-field" style={{ margin: 0 }}>
                    <div className="rx-field-head"><label>核心卖点 / 受众痛点 / 补充事实（选填）</label></div>
                    <input
                      value={myPoints}
                      onChange={e => setMyPoints(e.target.value)}
                      placeholder="例如：省去每天 3 小时手工扒数据；新客转化率提升 40%；评论区送清单…"
                    />
                  </div>
                  <div className="form-field" style={{ margin: 0 }}>
                    <div className="rx-field-head"><label>目标平台与输出语种</label></div>
                    <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "8px" }}>
                      <SelectBox
                        full
                        value={targetPf}
                        onChange={setTargetPf}
                        options={PLATFORMS.map(p => ({ value: p.id, label: `适配 ${p.name}` }))}
                      />
                      <SelectBox
                        full
                        value={targetLang}
                        onChange={setTargetLang}
                        options={[
                          { value: "zh", label: "中文原创口播" },
                          { value: "en", label: "English 出海复刻" },
                          { value: "ja", label: "日本語 复刻" },
                          { value: "es", label: "Español 西语复刻" },
                          { value: "ko", label: "한국어 韩语复刻" },
                        ]}
                      />
                    </div>
                  </div>
                </div>

                {/* Flexible Structure, Beat Count, Duration & Custom Instruction */}
                <div className="rx-rep-flex-bar" style={{ marginTop: "10px" }}>
                  <div className="rx-pill-group" role="group" aria-label="脚本组织方式">
                    {[
                      { id: "follow_ref", label: "紧跟样本结构" },
                      { id: "knowledge", label: "干货实操" },
                      { id: "pain_solution", label: "痛点种草" },
                      { id: "story_twist", label: "故事观点" },
                      { id: "free_custom", label: "完全自由" },
                    ].map(m => (
                      <button
                        key={m.id}
                        type="button"
                        className={structureMode === m.id ? "active" : ""}
                        onClick={() => setStructureMode(m.id)}
                      >
                        {m.label}
                      </button>
                    ))}
                  </div>

                  <div className="rx-rep-mini-selects">
                    <SelectBox
                      value={beatCount}
                      onChange={setBeatCount}
                      ariaLabel="分镜段数"
                      options={[
                        { value: "0", label: "镜数：自动跟随" },
                        { value: "3", label: "固定 3 镜（极简）" },
                        { value: "4", label: "固定 4 镜（紧凑）" },
                        { value: "5", label: "固定 5 镜" },
                        { value: "6", label: "固定 6 镜" },
                        { value: "8", label: "固定 8 镜（深度）" },
                        { value: "10", label: "固定 10 镜" },
                      ]}
                    />
                    <SelectBox
                      value={targetDur}
                      onChange={setTargetDur}
                      ariaLabel="预计成片时长"
                      options={[
                        { value: "0", label: "总长：自动匹配" },
                        { value: "18", label: "约 18s 短快" },
                        { value: "30", label: "约 30s 标准" },
                        { value: "45", label: "约 45s 中长" },
                        { value: "60", label: "约 60s 详尽" },
                        { value: "90", label: "约 90s 深度" },
                      ]}
                    />
                  </div>
                </div>

                <input
                  style={{ marginTop: "8px" }}
                  value={customPrompt}
                  onChange={e => setCustomPrompt(e.target.value)}
                  placeholder="自定义语气/人设/结构要求（选填）：如「口语化大实话，不要喊口号，直接讲 3 个避坑细节」…"
                  maxLength={500}
                />
              </div>

              {planBusy && (
                <div className="rx-ai-live-banner" style={{ marginBottom: 0 }}>
                  <div className="rx-ai-live-head">
                    <span className="dot live" />
                    <b>正在按你的设定拆解结构并生成可自由编辑的分镜脚本…</b>
                    <span className="mut" style={{ marginLeft: "auto", fontFamily: "var(--mono)" }}>{planElapsed}s</span>
                    <button type="button" className="ghost sm danger rx-compact-btn" onClick={cancelPlanGeneration}>
                      取消生成
                    </button>
                  </div>
                  <div className="progress-track is-compact">
                    <div className="progress-fill" style={{ width: `${Math.min(92, 14 + planElapsed * 4)}%` }} />
                  </div>
                </div>
              )}

              <div className="rx-rep-foot">
                <div className="rx-rep-foot-left">
                  <button type="button" className="ghost" onClick={onClose} disabled={planBusy}>取消</button>
                  <button
                    type="button"
                    className="ghost"
                    disabled={planBusy}
                    onClick={initBlankCustomPlan}
                    title="无需 AI，直接进入空白分镜台自由写词、提词跟拍或拖入素材混剪"
                  >
                    <Icon name="plus" />
                    <span>空白自建分镜</span>
                  </button>
                </div>
                <div className="rx-rep-foot-right">
                  <button
                    type="button"
                    className="ghost"
                    disabled={planBusy}
                    onClick={() => generatePlan({ localFast: true })}
                    title="免 API 零延迟快速生成初始分镜草稿"
                  >
                    <Icon name="bolt" />
                    <span>离线速生草稿</span>
                  </button>
                  <button type="button" disabled={planBusy} onClick={() => generatePlan({ localFast: false })}>
                    <Icon name="sparkles" />
                    <span>{planBusy ? "AI 生成中…" : "AI 生成复刻脚本"}</span>
                  </button>
                </div>
              </div>
            </div>
          )}

          {/* 核对分镜脚本与全屏提词跟拍 */}
          {step === 2 && plan && (
            <div className="rx-rep-body">
              <div className="rx-rep-formula-card">
                <div>
                  <span className="rx-meta-chip is-gold">创作结构</span>
                  <b>{plan.viral_formula_summary}</b>
                </div>
                <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                  <span className="rx-sub-count">
                    共 {plan.beats?.length || 0} 镜 · {plan.total_duration_sec}s
                  </span>
                  <button type="button" className="ghost sm rx-compact-btn" onClick={addBeatRow}>
                    <Icon name="plus" />
                    <span>新增一镜</span>
                  </button>
                </div>
              </div>

              <div className="form-grid">
                <div className="form-field" style={{ margin: 0 }}>
                  <label>顶部标题（选填，留空则不挂标题框）</label>
                  <input
                    value={plan.header_title || ""}
                    placeholder="可输入顶部标题，或留空保持纯净全屏…"
                    onChange={e => setPlan(p => ({ ...p, header_title: e.target.value, cover_headline: e.target.value }))}
                  />
                </div>
                <div className="form-field" style={{ margin: 0 }}>
                  <label>顶部副标题（选填）</label>
                  <input
                    value={plan.header_subtitle || ""}
                    placeholder="选填副标题…"
                    onChange={e => setPlan(p => ({ ...p, header_subtitle: e.target.value }))}
                  />
                </div>
              </div>

              <div className="rx-rep-beats-scroll">
                {(plan.beats || []).map((b, idx) => (
                  <div key={idx} className="rx-rep-beat-card">
                    <div className="rx-rep-beat-head">
                      <span className="rx-sb-num">#{String(idx + 1).padStart(2, "0")}</span>
                      <input
                        className="rx-rep-role-input"
                        value={b.role || ""}
                        onChange={e => patchBeat(idx, d => ({ ...d, role: e.target.value }))}
                        placeholder={`分镜 ${idx + 1}`}
                      />
                      <SelectBox
                        value={b.shot_scale || "closeup"}
                        onChange={val => patchBeat(idx, d => ({ ...d, shot_scale: val }))}
                        ariaLabel="镜头景别/类型"
                        options={[
                          { value: "closeup", label: "近景/特写" },
                          { value: "wide", label: "中全景/空镜" },
                          { value: "card", label: "观点字卡" },
                        ]}
                      />
                      <div className="rx-rep-beat-dur">
                        <span>时长</span>
                        <input
                          type="number"
                          step="0.5"
                          min="1.5"
                          max="30"
                          value={b.duration_sec}
                          onChange={e => patchBeat(idx, d => ({ ...d, duration_sec: Math.max(1.5, Number(e.target.value || 3)) }))}
                        />
                        <span>s</span>
                      </div>
                      <div className="rx-sb-quick-acts" style={{ opacity: 1, marginLeft: "4px" }}>
                        <button type="button" disabled={idx === 0} onClick={() => moveBeatRow(idx, idx - 1)} title="上移">↑</button>
                        <button type="button" disabled={idx >= (plan.beats?.length || 1) - 1} onClick={() => moveBeatRow(idx, idx + 1)} title="下移">↓</button>
                        <button type="button" className="is-danger" disabled={(plan.beats?.length || 1) <= 1} onClick={() => removeBeatRow(idx)} title="删除此镜">
                          <Icon name="trash" />
                        </button>
                      </div>
                    </div>
                    <div className="rx-rep-shot-cue">
                      <span>📷 画面/跟拍：</span>
                      <input
                        value={b.shot_guide || ""}
                        onChange={e => patchBeat(idx, d => ({ ...d, shot_guide: e.target.value }))}
                        placeholder="选填本镜拍摄动作或空镜备注…"
                      />
                    </div>
                    <textarea
                      rows={2}
                      value={b.narration_text || ""}
                      onChange={e => patchBeat(idx, d => ({ ...d, narration_text: e.target.value }))}
                      placeholder="输入该镜头的口播台词或屏幕字幕（留空则仅展示画面）…"
                    />
                    {(plan.target_language && plan.target_language !== "zh" || b.bilingual_text) && (
                      <div className="rx-rep-bilingual-row">
                        <span className="rx-sb-bi-badge">译</span>
                        <input
                          value={b.bilingual_text || ""}
                          onChange={e => patchBeat(idx, d => ({ ...d, bilingual_text: e.target.value }))}
                          placeholder="输入中文双语对照副字幕（选填）…"
                        />
                      </div>
                    )}
                  </div>
                ))}
              </div>

              <div className="rx-rep-foot">
                <div className="rx-rep-foot-left">
                  <button type="button" className="ghost sm" onClick={() => setStep(1)}>
                    <Icon name="prev" /><span>改主题重生成</span>
                  </button>
                  <button
                    type="button"
                    className="ghost sm rx-expand-compare-btn"
                    onClick={() => setTpOpen(true)}
                    title="打开全屏大字滚屏提词器与逐镜拍摄指导，直接对着拍！"
                  >
                    <Icon name="monitor" />
                    <span>打开全屏滚屏提词跟拍器</span>
                  </button>
                  <button
                    type="button"
                    className="ghost sm"
                    onClick={() => exportShootingMarkdown(plan.project_title, plan.viral_formula_summary, plan.beats)}
                  >
                    <Icon name="download" />
                    <span>导出跟拍单 (.md)</span>
                  </button>
                </div>

                <button type="button" onClick={() => setStep(3)}>
                  <span>下一步：导入自有素材合成成片</span>
                  <Icon name="next" />
                </button>
              </div>
            </div>
          )}

          {/* 放入自有素材池并创建原创工程 */}
          {step === 3 && plan && (
            <div className="rx-rep-body">
              <label
                className={`rx-rep-dropzone ${assetDragOver ? "is-drag-over" : ""}`}
                onDragOver={e => {
                  if (uploadingAssets || creatingProj) return;
                  if (Array.from(e.dataTransfer?.types || []).includes("Files")) {
                    e.preventDefault();
                    e.dataTransfer.dropEffect = "copy";
                    if (!assetDragOver) setAssetDragOver(true);
                  }
                }}
                onDragLeave={e => {
                  if (!e.currentTarget.contains(e.relatedTarget)) {
                    setAssetDragOver(false);
                  }
                }}
                onDrop={e => {
                  e.preventDefault();
                  setAssetDragOver(false);
                  if (uploadingAssets || creatingProj) return;
                  const fs = Array.from(e.dataTransfer?.files || []).filter(
                    f => f.type.startsWith("video/") || f.type.startsWith("image/") || /\.(mp4|mov|mkv|webm|avi|m4v|jpg|jpeg|png|webp)$/i.test(f.name)
                  );
                  if (fs.length) {
                    handleUploadOwnFiles(fs);
                  } else {
                    matrixToast("请拖入视频或图片格式文件", "info");
                  }
                }}
              >
                <input
                  type="file"
                  multiple
                  accept="video/*,image/*"
                  disabled={uploadingAssets || creatingProj}
                  onChange={e => {
                    const fs = e.target.files;
                    e.target.value = "";
                    if (fs?.length) handleUploadOwnFiles(fs);
                  }}
                />
                <Icon name="upload" />
                <b>
                  {uploadingAssets
                    ? "正在读取并校验你的自有素材…"
                    : assetDragOver
                      ? "松开鼠标，立即添加到复刻素材池"
                      : "点击或拖入你的自有实拍视频片段 / 产品配图（支持多选混排）"}
                </b>
                <small className="mut">
                  系统将按刚才的 {plan.beats?.length || 0} 段爆款节拍自动切分铺轨、注入双机位远近景切镜与丝滑转场，100% 不含对标原片任何画面！
                </small>
              </label>

              {ownAssets.length > 0 ? (
                <div className="rx-rep-asset-list">
                  {ownAssets.map((a, idx) => (
                    <div key={`${a.source_path}-${idx}`} className="rx-rep-asset-chip">
                      <span className="rx-asset-idx">#{idx + 1}</span>
                      <Icon name={a.visual_kind === "image_slide" ? "image" : "film"} />
                      <span className="rx-rep-asset-name" title={a.filename}>{a.filename}</span>
                      <small className="mut">
                        {a.visual_kind === "image_slide" ? "配图·动态运镜" : `${a.duration_sec || "?"}s 视频`}
                      </small>
                      {ownAssets.length > 1 && (
                        <div className="rx-asset-order-grp">
                          <button
                            type="button"
                            className="rx-asset-order-btn"
                            disabled={idx === 0}
                            onClick={() => moveOwnAsset(idx, idx - 1)}
                            title="前移一位"
                            aria-label="前移"
                          >
                            ←
                          </button>
                          <button
                            type="button"
                            className="rx-asset-order-btn"
                            disabled={idx === ownAssets.length - 1}
                            onClick={() => moveOwnAsset(idx, idx + 1)}
                            title="后移一位"
                            aria-label="后移"
                          >
                            →
                          </button>
                        </div>
                      )}
                      <button
                        type="button"
                        className="rx-asset-del"
                        onClick={() => setOwnAssets(prev => prev.filter((_, i) => i !== idx))}
                        aria-label="移除"
                      >
                        <Icon name="x" />
                      </button>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="rx-rep-zero-hint">
                  <b>💡 没拍实拍素材？支持「AI 生视频画布」无人全自动出片！</b>
                  <p>
                    不传素材时，既可直接点击右下角 <strong>「进入 API 无限画布（即梦 / 可灵 / H3）」</strong> 把 {plan.beats?.length || 0} 段复刻分镜一键连线铺成节点工作流直接生成原创视频，也可先生成 <strong>「2x 杂志级金句海报工程」</strong> 后续逐镜 AI 替换或实拍。
                  </p>
                </div>
              )}

              <div className="form-grid">
                <div className="form-field" style={{ margin: 0 }}>
                  <label>视觉风格（大众推荐）</label>
                  <SelectBox
                    full
                    value={visualTheme}
                    onChange={setVisualTheme}
                    options={[
                      { value: "clean_editorial", label: "原片白金（推荐 · 极简电影感）" },
                      { value: "gold_dark", label: "黑胶流金（商业 / 干货拆解）" },
                      { value: "crimson_pop", label: "朱砂燃点（观点 / 测评热点）" },
                      { value: "xhs_cream", label: "燕麦奶霜（小红书 / 杂志美学）" },
                      { value: "cyber_cyan", label: "雾蓝深空（AI / 科技 / 出海）" },
                      { value: "minimal_glass", label: "烟熏纯白（徕卡极简毛玻璃）" },
                    ]}
                  />
                </div>
                <div className="form-field" style={{ margin: 0 }}>
                  <label>成片声音配轨 & 清晰度</label>
                  <div style={{ display: "grid", gridTemplateColumns: "1.4fr 1fr", gap: "8px" }}>
                    <SelectBox
                      full
                      value={audioPref}
                      onChange={setAudioPref}
                      options={[
                        {
                          value: "auto",
                          label: ttsReady ? "智能优选（AI 配音）" : "智能优选（实拍原声 / 静音）",
                        },
                        { value: "tts_replace", label: "AI 配音朗读" },
                        { value: "original_keep", label: "保留实拍原声" },
                        { value: "mute", label: "静音（后期加 BGM）" },
                      ]}
                    />
                    <SelectBox
                      full
                      value={qualityPreset}
                      onChange={setQualityPreset}
                      options={[
                        { value: "high", label: "超清 1080P" },
                        { value: "balanced", label: "极速 720P" },
                      ]}
                    />
                  </div>
                </div>
              </div>

              <div className="form-grid">
                <div className="form-field" style={{ margin: 0, gridColumn: "1 / -1", gap: "6px" }}>
                  <label className="rx-inline-switch">
                    <input
                      type="checkbox"
                      checked={cleanCanvas}
                      onChange={e => setCleanCanvas(e.target.checked)}
                    />
                    <span>纯净全屏成片（隐藏顶部标题与贴纸，仅保留高清画面与精致字幕）</span>
                  </label>
                  <label className="rx-inline-switch">
                    <input
                      type="checkbox"
                      checked={insertCards}
                      onChange={e => setInsertCards(e.target.checked)}
                    />
                    <span>允许将标记为「观点字卡」的分镜生成为杂志级大字过场海报</span>
                  </label>
                </div>
              </div>

              <div className="rx-rep-foot">
                <button type="button" className="ghost" disabled={creatingProj} onClick={() => setStep(2)}>
                  <Icon name="prev" /><span>返回上一步</span>
                </button>
                <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
                  <button
                    type="button"
                    className="ghost"
                    disabled={creatingProj || uploadingAssets}
                    onClick={() => handleCreateProject({ openCanvas: false })}
                  >
                    <Icon name="film" />
                    <span>
                      {creatingProj
                        ? "正在组装工程…"
                        : ownAssets.length > 0
                          ? `用 ${ownAssets.length} 个自有素材创建工程`
                          : "生成分镜工程（字卡/待跟拍）"}
                    </span>
                  </button>
                  <button
                    type="button"
                    disabled={creatingProj || uploadingAssets}
                    onClick={() => handleCreateProject({ openCanvas: true })}
                    title="将全部复刻分镜自动编排为即梦/可灵/MiniMax H3 节点画布，一键批量生片并回写渲染"
                  >
                    <Icon name="network" />
                    <span>创建并进入 API 无限画布</span>
                  </button>
                </div>
              </div>
            </div>
          )}
        </div>
      </div>

      <RemixTeleprompterModal
        open={tpOpen}
        onClose={() => setTpOpen(false)}
        title={plan?.project_title || "爆款复刻跟拍提词器"}
        formulaSummary={plan?.viral_formula_summary || ""}
        items={plan?.beats || []}
      />
    </>,
    document.body
  );
}
