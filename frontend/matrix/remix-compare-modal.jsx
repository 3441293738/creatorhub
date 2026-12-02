import React, { useState, useEffect, useRef, useMemo, useCallback } from "react";
import { createPortal } from "react-dom";
import { Icon } from "../ui/primitives";

const ASPECT_CSS_RATIO = {
  "9:16": "9 / 16",
  "3:4": "3 / 4",
  "4:5": "4 / 5",
  "1:1": "1 / 1",
  "16:9": "16 / 9",
};

export function formatMediaClock(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
}

/**
 * Maps a timestamp on the rendered Remix timeline back to the corresponding
 * timestamp in the original source video, respecting trimmed/reordered scenes
 * and speed multipliers while remaining exact 1:1 on sequential timelines.
 */
export function mapRemixTimeToSourceTime(
  remixSec,
  scenes,
  remixDuration = 0,
  origDuration = 0,
  syncMode = "scene",
  isPreviewClip = false
) {
  const t = Math.max(0, Number(remixSec) || 0);
  const clampOrig = val => (origDuration > 0 ? Math.min(origDuration, Math.max(0, val)) : Math.max(0, val));

  if (syncMode !== "scene" || !Array.isArray(scenes) || !scenes.length) {
    return clampOrig(t);
  }

  const enabled = scenes.filter(sc => sc && sc.enabled !== false);
  if (!enabled.length) return clampOrig(t);

  const segs = enabled.map(sc => {
    const s0 = Math.max(0, Number(sc.visual?.start_sec || 0));
    const s1 = Math.max(s0 + 0.05, Number(sc.visual?.end_sec || s0 + 5));
    const spd = Math.max(0.25, Math.min(4, Number(sc.visual?.speed || 1) || 1));
    return { s0, s1, spd, estOutDur: (s1 - s0) / spd };
  });

  const totalEst = segs.reduce((acc, it) => acc + it.estOutDur, 0);
  if (totalEst <= 0.05) return clampOrig(t);

  // 5s preview clips only cover the opening seconds; full renders span all enabled scenes.
  let targetEstPos = t;
  if (!isPreviewClip && remixDuration > 0.5 && Math.abs(remixDuration - totalEst) / totalEst < 0.45) {
    targetEstPos = (t / remixDuration) * totalEst;
  }

  let acc = 0;
  for (let i = 0; i < segs.length; i += 1) {
    const seg = segs[i];
    if (targetEstPos <= acc + seg.estOutDur || i === segs.length - 1) {
      const localOut = Math.max(0, targetEstPos - acc);
      const mapped = seg.s0 + Math.min(seg.s1 - seg.s0, localOut * seg.spd);
      return clampOrig(mapped);
    }
    acc += seg.estOutDur;
  }
  return clampOrig(t);
}

export function useSyncedCompareController({
  origSrc,
  remixSrc,
  scenes,
  isPreviewClip = false,
  initialTime = 0,
  active = true,
}) {
  const origVideoRef = useRef(null);
  const remixVideoRef = useRef(null);
  const wipeBoxRef = useRef(null);
  const draggingRef = useRef(false);

  const [playing, setPlaying] = useState(false);
  const [curTime, setCurTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [origTime, setOrigTime] = useState(0);
  const [origDuration, setOrigDuration] = useState(0);
  const [audioSide, setAudioSide] = useState("remix"); // remix | orig | mute
  const [syncMode, setSyncMode] = useState("scene"); // scene | linear | free
  const [splitPct, setSplitPct] = useState(50);
  const [peekOriginal, setPeekOriginal] = useState(false);

  const getTargetOrigTime = useCallback(
    (rSec, rDur = duration, oDur = origDuration) =>
      mapRemixTimeToSourceTime(rSec, scenes, rDur, oDur, syncMode, isPreviewClip),
    [scenes, duration, origDuration, syncMode, isPreviewClip]
  );

  // Pause both players cleanly when deactivated or media source switches
  useEffect(() => {
    const ov = origVideoRef.current;
    const rv = remixVideoRef.current;
    if (!active) {
      try { ov?.pause?.(); } catch (_) {}
      try { rv?.pause?.(); } catch (_) {}
      setPlaying(false);
      setPeekOriginal(false);
    }
  }, [active, origSrc, remixSrc]);

  // Keep mute flags strictly synchronized so dual audio tracks never clash
  useEffect(() => {
    const ov = origVideoRef.current;
    const rv = remixVideoRef.current;
    if (rv) rv.muted = audioSide !== "remix";
    if (ov) ov.muted = audioSide !== "orig";
  }, [audioSide, origSrc, remixSrc, active]);

  const syncOrigToRemix = useCallback(
    (rSec, force = false) => {
      if (syncMode === "free") return;
      const ov = origVideoRef.current;
      const rv = remixVideoRef.current;
      if (!ov) return;
      const rDur = Number(rv?.duration) || duration || 0;
      const oDur = Number(ov?.duration) || origDuration || 0;
      const target = mapRemixTimeToSourceTime(rSec, scenes, rDur, oDur, syncMode, isPreviewClip);
      const drift = Math.abs((Number(ov.currentTime) || 0) - target);
      if (force || drift > 0.38) {
        try {
          ov.currentTime = target;
          setOrigTime(target);
        } catch (_) {}
      }
    },
    [syncMode, duration, origDuration, scenes, isPreviewClip]
  );

  const togglePlay = useCallback(() => {
    const rv = remixVideoRef.current;
    const ov = origVideoRef.current;
    if (!rv) return;
    if (rv.paused) {
      if (rv.ended) {
        try { rv.currentTime = 0; } catch (_) {}
      }
      syncOrigToRemix(rv.currentTime || 0, true);
      rv.muted = audioSide !== "remix";
      if (ov) ov.muted = audioSide !== "orig";
      rv.play?.().catch(() => {});
      if (syncMode !== "free") {
        ov?.play?.().catch(() => {});
      }
      setPlaying(true);
    } else {
      rv.pause?.();
      ov?.pause?.();
      setPlaying(false);
    }
  }, [audioSide, syncMode, syncOrigToRemix]);

  const seekTo = useCallback(
    nextSec => {
      const rv = remixVideoRef.current;
      const rDur = Number(rv?.duration) || duration || 0;
      const clamped = rDur > 0 ? Math.max(0, Math.min(rDur, Number(nextSec) || 0)) : Math.max(0, Number(nextSec) || 0);
      if (rv) {
        try { rv.currentTime = clamped; } catch (_) {}
      }
      setCurTime(clamped);
      syncOrigToRemix(clamped, true);
    },
    [duration, syncOrigToRemix]
  );

  const stepBy = useCallback(
    deltaSec => {
      const rv = remixVideoRef.current;
      const base = Number(rv?.currentTime ?? curTime) || 0;
      seekTo(base + deltaSec);
    },
    [curTime, seekTo]
  );

  const restart = useCallback(() => {
    seekTo(0);
    const rv = remixVideoRef.current;
    const ov = origVideoRef.current;
    if (rv && rv.paused) {
      rv.play?.().catch(() => {});
      if (syncMode !== "free") ov?.play?.().catch(() => {});
      setPlaying(true);
    }
  }, [seekTo, syncMode]);

  const updateSplitFromClientX = useCallback(clientX => {
    const box = wipeBoxRef.current;
    if (!box) return;
    const rect = box.getBoundingClientRect();
    if (!rect.width) return;
    const pct = ((clientX - rect.left) / rect.width) * 100;
    setSplitPct(Math.max(2, Math.min(98, Number(pct.toFixed(1)))));
  }, []);

  const wipePointerProps = useMemo(
    () => ({
      onPointerDown: e => {
        if (e.button !== undefined && e.button !== 0) return;
        draggingRef.current = true;
        try { e.currentTarget.setPointerCapture?.(e.pointerId); } catch (_) {}
        updateSplitFromClientX(e.clientX);
      },
      onPointerMove: e => {
        if (!draggingRef.current) return;
        updateSplitFromClientX(e.clientX);
      },
      onPointerUp: e => {
        if (!draggingRef.current) return;
        draggingRef.current = false;
        try { e.currentTarget.releasePointerCapture?.(e.pointerId); } catch (_) {}
      },
      onPointerCancel: e => {
        draggingRef.current = false;
        try { e.currentTarget.releasePointerCapture?.(e.pointerId); } catch (_) {}
      },
    }),
    [updateSplitFromClientX]
  );

  const remixVideoEvents = useMemo(
    () => ({
      onLoadedMetadata: e => {
        const el = e.currentTarget;
        const d = Number(el.duration) || 0;
        if (d > 0) setDuration(d);
        el.muted = audioSide !== "remix";
        // 解码真实视频首帧（或进入对比时的当前秒数），避免未播放时显示静态封面海报导致左右画面雷同
        if ((Number(el.currentTime) || 0) < 0.02 && d > 0.15) {
          const seed = initialTime > 0.2 ? Math.min(d - 0.05, initialTime) : 0.06;
          try {
            el.currentTime = seed;
            setCurTime(seed);
          } catch (_) {}
        }
      },
      onTimeUpdate: e => {
        const t = Number(e.currentTarget.currentTime) || 0;
        setCurTime(t);
        syncOrigToRemix(t, false);
      },
      onPlay: () => {
        setPlaying(true);
        if (syncMode !== "free") {
          const ov = origVideoRef.current;
          if (ov && ov.paused) ov.play?.().catch(() => {});
        }
      },
      onPause: () => {
        const rv = remixVideoRef.current;
        if (rv?.ended) return;
        setPlaying(false);
        if (syncMode !== "free") {
          origVideoRef.current?.pause?.();
        }
      },
      onEnded: () => {
        setPlaying(false);
        origVideoRef.current?.pause?.();
      },
    }),
    [audioSide, syncMode, syncOrigToRemix, initialTime]
  );

  const origVideoEvents = useMemo(
    () => ({
      onLoadedMetadata: e => {
        const el = e.currentTarget;
        const d = Number(el.duration) || 0;
        if (d > 0) setOrigDuration(d);
        el.muted = audioSide !== "orig";
        if ((Number(el.currentTime) || 0) < 0.02 && d > 0.15) {
          const baseSeed = initialTime > 0.2 ? initialTime : 0.06;
          const rDur = Number(remixVideoRef.current?.duration) || duration || 0;
          const mappedSeed = mapRemixTimeToSourceTime(baseSeed, scenes, rDur, d, syncMode, isPreviewClip);
          try {
            el.currentTime = Math.max(0.05, Math.min(d - 0.05, mappedSeed));
            setOrigTime(el.currentTime);
          } catch (_) {}
        }
      },
      onTimeUpdate: e => {
        setOrigTime(Number(e.currentTarget.currentTime) || 0);
      },
    }),
    [audioSide, initialTime, duration, scenes, syncMode, isPreviewClip]
  );

  const effectiveSplit = peekOriginal ? 100 : splitPct;

  return {
    origVideoRef,
    remixVideoRef,
    wipeBoxRef,
    playing,
    curTime,
    duration,
    origTime,
    origDuration,
    audioSide,
    setAudioSide,
    syncMode,
    setSyncMode,
    splitPct,
    setSplitPct,
    effectiveSplit,
    peekOriginal,
    setPeekOriginal,
    getTargetOrigTime,
    togglePlay,
    seekTo,
    stepBy,
    restart,
    wipePointerProps,
    remixVideoEvents,
    origVideoEvents,
  };
}

/**
 * Interactive Split-Curtain Wipe Canvas (Original clipped on left vs Finished Remix on right).
 */
export function RemixWipeCanvas({
  ctrl,
  origSrc,
  origPoster,
  remixSrc,
  remixLabel = "二创成片",
  carouselUrl = "",
  origFit = "contain",
}) {
  const effectiveSplit = ctrl.effectiveSplit;

  return (
    <div
      ref={ctrl.wipeBoxRef}
      className="rx-compare-wipe"
      role="slider"
      aria-label="拖动滑块对比原片与二创成品"
      aria-valuemin={2}
      aria-valuemax={98}
      aria-valuenow={Math.round(effectiveSplit)}
      tabIndex={0}
      onKeyDown={e => {
        if (e.key === "ArrowLeft") {
          e.preventDefault();
          ctrl.setSplitPct(p => Math.max(2, p - 4));
        } else if (e.key === "ArrowRight") {
          e.preventDefault();
          ctrl.setSplitPct(p => Math.min(98, p + 4));
        } else if (e.key === " ") {
          e.preventDefault();
          ctrl.togglePlay();
        }
      }}
      {...ctrl.wipePointerProps}
    >
      {/* Bottom Layer: Finished Remix Video or Rendered Carousel Card */}
      <div className="rx-compare-layer is-remix">
        {carouselUrl && !remixSrc ? (
          <img src={carouselUrl} alt={remixLabel} draggable={false} />
        ) : (
          <video
            ref={ctrl.remixVideoRef}
            key={`wipe-remix-${remixSrc}`}
            src={remixSrc}
            playsInline
            preload="auto"
            {...ctrl.remixVideoEvents}
          />
        )}
      </div>

      {/* Top Clipped Layer: Original Source Media */}
      <div
        className={`rx-compare-layer is-orig fit-${origFit}`}
        style={{ clipPath: `inset(0 ${(100 - effectiveSplit).toFixed(2)}% 0 0)` }}
      >
        {carouselUrl && !remixSrc ? (
          <img src={origPoster || origSrc} alt="原始素材" draggable={false} />
        ) : (
          <video
            ref={ctrl.origVideoRef}
            key={`wipe-orig-${origSrc}`}
            src={origSrc}
            playsInline
            preload="auto"
            {...ctrl.origVideoEvents}
          />
        )}
      </div>

      {/* Corner Badges */}
      <span
        className={`rx-compare-tag is-orig ${effectiveSplit < 14 ? "is-dim" : ""}`}
        aria-hidden="true"
      >
        原片{ctrl.audioSide === "orig" ? " · 🔊" : ""}
      </span>
      <span
        className={`rx-compare-tag is-remix ${effectiveSplit > 86 ? "is-dim" : ""}`}
        aria-hidden="true"
      >
        {remixLabel}{ctrl.audioSide === "remix" ? " · 🔊" : ""}
      </span>

      {/* Vertical Curtain Divider & Center Handle */}
      <div
        className="rx-compare-divider"
        style={{ left: `${effectiveSplit.toFixed(2)}%` }}
        onDoubleClick={e => {
          e.stopPropagation();
          ctrl.setSplitPct(50);
        }}
        title="左右拖动对比画面细节，双击居中归位"
      >
        <span className="rx-compare-handle" aria-hidden="true">
          <svg viewBox="0 0 20 20" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round">
            <polyline points="7 5 3 10 7 15" />
            <polyline points="13 5 17 10 13 15" />
          </svg>
        </span>
      </div>
    </div>
  );
}

/**
 * Full-Studio Cinema A/B Comparison Modal supporting Side-by-Side Dual Screen & Split Curtain Wipe.
 */
export function RemixCompareModal({
  open,
  onClose,
  project,
  spec,
  previewUrl,
  finalUrl,
  carouselUrls = [],
  initialTime = 0,
}) {
  const [layout, setLayout] = useState("sbs"); // sbs (左右双屏并排) | wipe (重叠卷帘滑块)
  const [targetKind, setTargetKind] = useState("final"); // final | preview
  const [origFit, setOrigFit] = useState("contain"); // contain | cover
  const [carouselIdx, setCarouselIdx] = useState(0);

  useEffect(() => {
    if (!open) return;
    if (finalUrl || carouselUrls?.length) {
      setTargetKind("final");
    } else if (previewUrl) {
      setTargetKind("preview");
    }
  }, [open, finalUrl, previewUrl, carouselUrls?.length]);

  const isPreviewClip = targetKind === "preview" && Boolean(previewUrl) && (!finalUrl || targetKind === "preview");
  const activeRemixVideoUrl = targetKind === "preview" && previewUrl ? previewUrl : (finalUrl || previewUrl || "");
  const activeCarouselUrl = !activeRemixVideoUrl && carouselUrls?.length
    ? carouselUrls[Math.min(carouselIdx, carouselUrls.length - 1)]
    : "";
  const origSrc = project?.id ? `${project.source_media_url}` : "";
  const origFrameUrl = project?.id
    ? (project.source_frame_url || `/api/remix/projects/${project.id}/media-frame?sec=0.8`)
    : "";
  const remixLabel = targetKind === "preview" && previewUrl && (!finalUrl || targetKind === "preview")
    ? "5s 合成样片"
    : (activeCarouselUrl ? `二创套图 (${carouselIdx + 1}/${carouselUrls.length})` : "1080p 二创成片");

  const ctrl = useSyncedCompareController({
    origSrc,
    remixSrc: activeRemixVideoUrl,
    scenes: spec?.scenes,
    isPreviewClip: Boolean(targetKind === "preview" && previewUrl),
    initialTime,
    active: open,
  });

  useEffect(() => {
    if (!open || !activeRemixVideoUrl || !(initialTime > 0.2)) return undefined;
    const t = setTimeout(() => {
      ctrl.seekTo(initialTime);
    }, 80);
    return () => clearTimeout(t);
  }, [open, activeRemixVideoUrl]);

  // Keyboard shortcuts inside modal (Esc to close, Space to toggle play/pause, Left/Right to step)
  useEffect(() => {
    if (!open) return undefined;
    const onKey = e => {
      const tag = (e.target?.tagName || "").toLowerCase();
      if (tag === "input" || tag === "select" || tag === "textarea") return;
      if (e.key === "Escape") {
        e.preventDefault();
        onClose?.();
      } else if (e.key === " " && activeRemixVideoUrl) {
        e.preventDefault();
        ctrl.togglePlay();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose, activeRemixVideoUrl, ctrl.togglePlay]);

  const diffBadges = useMemo(() => {
    if (!spec) return [];
    const items = [];
    const aspect = spec.canvas?.aspect || "9:16";
    const fitLabel = {
      blur_bg_card: "高斯模糊底卡",
      center_crop: "居中铺满裁切",
      contain_pad: "纯色留边",
    }[spec.canvas?.fit_mode || "blur_bg_card"] || "画幅重构";
    items.push(`画幅：${aspect} (${spec.canvas?.width || 1080}×${spec.canvas?.height || 1920}) · ${fitLabel}`);
    if (spec.header_bar?.enabled && (spec.header_bar?.title || spec.header_bar?.subtitle)) {
      items.push("2x 超清标题框");
    }
    if (spec.subtitles?.erase_original === "delogo_blur") {
      items.push("原片硬字幕无痕擦除");
    } else if (spec.subtitles?.erase_original === "frosted_bar") {
      items.push("深色毛玻璃原字幕遮盖");
    }
    if (spec.subtitles?.enabled && spec.subtitles?.mode !== "none") {
      items.push(spec.subtitles.bilingual ? "中英/多语种双行字幕" : "安全区动态高亮字幕");
    }
    const hasTts = (spec.scenes || []).some(s => s.enabled !== false && s.audio_mode === "tts_replace");
    items.push(hasTts ? "AI 配音重制 + -14 LUFS 响度" : "原声保留 + -14 LUFS 响度");
    if (spec.audio_global?.bgm_path) {
      items.push(spec.audio_global?.bgm_ducking ? "BGM 自动侧链闪避" : "BGM 铺底混音");
    }
    if (spec.watermark_masks?.length) {
      items.push(`去水印柔化 ×${spec.watermark_masks.length}`);
    }
    return items;
  }, [spec]);

  if (!open || !project) return null;

  const canvasAspectCss = ASPECT_CSS_RATIO[spec?.canvas?.aspect || "9:16"] || "9 / 16";
  const hasBothVideos = Boolean(finalUrl && previewUrl);

  return createPortal(
    <div
      className="mx-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="原片与二创成品效果对比"
      onClick={e => {
        if (e.target === e.currentTarget) onClose?.();
      }}
    >
      <div className="mx-modal-card rx-compare-modal">
        {/* Top Modal Bar */}
        <div className="rx-compare-modal-head">
          <div className="rx-compare-title-grp">
            <h3>
              <Icon name="eye" />
              <span>原片 vs 二创成品效果对比</span>
            </h3>
            <span className="rx-sub-count">{project.title}</span>
          </div>

          <div className="rx-compare-head-ctrls">
            {hasBothVideos && (
              <div className="rx-pill-group" role="group" aria-label="选择对比产物">
                <button
                  type="button"
                  className={targetKind === "final" ? "active" : ""}
                  onClick={() => setTargetKind("final")}
                >
                  1080p 成片
                </button>
                <button
                  type="button"
                  className={targetKind === "preview" ? "active" : ""}
                  onClick={() => setTargetKind("preview")}
                >
                  5s 样片
                </button>
              </div>
            )}

            <div className="rx-pill-group" role="tablist" aria-label="对比视图模式">
              <button
                type="button"
                role="tab"
                aria-selected={layout === "sbs"}
                className={layout === "sbs" ? "active" : ""}
                onClick={() => setLayout("sbs")}
              >
                左右双屏并排
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={layout === "wipe"}
                className={layout === "wipe" ? "active" : ""}
                onClick={() => setLayout("wipe")}
              >
                重叠卷帘滑块
              </button>
            </div>

            <button type="button" className="ghost sm" onClick={onClose} aria-label="关闭对比窗口">
              <Icon name="x" />
            </button>
          </div>
        </div>

        {/* 二创加工项一览摘要 */}
        {diffBadges.length > 0 && (
          <div className="rx-compare-diff-strip" aria-label="当前二创增益清单">
            <span className="rx-compare-diff-lbl">二创加工增益</span>
            {diffBadges.map((b, i) => (
              <span key={i} className="rx-compare-diff-chip">✓ {b}</span>
            ))}
          </div>
        )}

        {/* Main Comparison Stage */}
        <div className="rx-compare-body">
          {layout === "sbs" ? (
            <div className="rx-compare-sbs-grid">
              {/* Left Card: Original Source */}
              <div className={`rx-compare-pane ${ctrl.audioSide === "orig" ? "is-audio-active" : ""}`}>
                <div className="rx-compare-pane-head">
                  <div className="rx-compare-pane-title">
                    <span className="rx-pane-dot is-orig" />
                    <b>原始素材 (Original)</b>
                    {(project.source_duration_sec || ctrl.origDuration) > 0 && (
                      <small className="mut">原长 {formatMediaClock(project.source_duration_sec || ctrl.origDuration)}</small>
                    )}
                  </div>
                  <div className="rx-compare-pane-meta">
                    {activeRemixVideoUrl && (
                      <span className="rx-pane-clock">{formatMediaClock(ctrl.origTime)}</span>
                    )}
                    <button
                      type="button"
                      className={`rx-audio-mini-btn ${ctrl.audioSide === "orig" ? "active" : ""}`}
                      onClick={() => ctrl.setAudioSide(ctrl.audioSide === "orig" ? "mute" : "orig")}
                      title="切换试听原片原始人声"
                    >
                      {ctrl.audioSide === "orig" ? "🔊 正在听原声" : "🔈 听原声"}
                    </button>
                  </div>
                </div>
                <div className="rx-compare-pane-viewport">
                  {activeCarouselUrl ? (
                    <img src={origFrameUrl || origSrc} alt="原始素材帧" />
                  ) : (
                    <video
                      ref={ctrl.origVideoRef}
                      key={`sbs-orig-${origSrc}`}
                      src={origSrc}
                      playsInline
                      preload="auto"
                      controls={ctrl.syncMode === "free"}
                      onClick={() => ctrl.syncMode !== "free" && ctrl.togglePlay()}
                      {...ctrl.origVideoEvents}
                    />
                  )}
                </div>
              </div>

              {/* Right Card: Finished Remix */}
              <div className={`rx-compare-pane is-remix ${ctrl.audioSide === "remix" ? "is-audio-active" : ""}`}>
                <div className="rx-compare-pane-head">
                  <div className="rx-compare-pane-title">
                    <span className="rx-pane-dot is-remix" />
                    <b>{remixLabel} (Remix)</b>
                    <small className="mut">
                      {spec?.canvas?.aspect || "9:16"} · {spec?.canvas?.width || 1080}×{spec?.canvas?.height || 1920}
                    </small>
                  </div>
                  <div className="rx-compare-pane-meta">
                    {activeRemixVideoUrl && (
                      <span className="rx-pane-clock">{formatMediaClock(ctrl.curTime)}</span>
                    )}
                    {activeRemixVideoUrl && (
                      <button
                        type="button"
                        className={`rx-audio-mini-btn ${ctrl.audioSide === "remix" ? "active" : ""}`}
                        onClick={() => ctrl.setAudioSide(ctrl.audioSide === "remix" ? "mute" : "remix")}
                        title="切换试听二创成片配音与混音"
                      >
                        {ctrl.audioSide === "remix" ? "🔊 正在听成片" : "🔈 听成片"}
                      </button>
                    )}
                  </div>
                </div>
                <div className="rx-compare-pane-viewport">
                  {activeCarouselUrl ? (
                    <div className="rx-carousel-viewer">
                      <img src={activeCarouselUrl} alt={remixLabel} />
                      {carouselUrls.length > 1 && (
                        <div className="rx-carousel-nav">
                          <button type="button" className="ghost sm" disabled={carouselIdx <= 0} onClick={() => setCarouselIdx(i => Math.max(0, i - 1))}>
                            <Icon name="prev" />
                          </button>
                          <span>{carouselIdx + 1} / {carouselUrls.length}</span>
                          <button type="button" className="ghost sm" disabled={carouselIdx >= carouselUrls.length - 1} onClick={() => setCarouselIdx(i => Math.min(carouselUrls.length - 1, i + 1))}>
                            <Icon name="next" />
                          </button>
                        </div>
                      )}
                    </div>
                  ) : (
                    <video
                      ref={ctrl.remixVideoRef}
                      key={`sbs-remix-${activeRemixVideoUrl}`}
                      src={activeRemixVideoUrl}
                      playsInline
                      preload="auto"
                      controls={ctrl.syncMode === "free"}
                      onClick={() => ctrl.syncMode !== "free" && ctrl.togglePlay()}
                      {...ctrl.remixVideoEvents}
                    />
                  )}
                </div>
              </div>
            </div>
          ) : (
            <div className="rx-compare-wipe-stage">
              <div
                className="rx-compare-wipe-frame"
                style={{
                  aspectRatio: canvasAspectCss,
                  background: spec?.canvas?.bg_color || "#090c14",
                }}
              >
                <RemixWipeCanvas
                  ctrl={ctrl}
                  origSrc={origSrc}
                  origPoster={origFrameUrl}
                  remixSrc={activeRemixVideoUrl}
                  remixLabel={remixLabel}
                  carouselUrl={activeCarouselUrl}
                  origFit={origFit}
                />
              </div>

              <div className="rx-compare-wipe-subbar">
                <span className="mut">左右拖动中间滑块对比包装前后细节（双击滑块回到 50%）</span>
                <div className="rx-compare-wipe-presets">
                  <button type="button" className="ghost sm rx-compact-btn" onClick={() => setOrigFit(f => (f === "contain" ? "cover" : "contain"))}>
                    <span>原片填充：{origFit === "contain" ? "完整适应" : "铺满对照"}</span>
                  </button>
                  {[25, 50, 75].map(p => (
                    <button
                      key={p}
                      type="button"
                      className={`ghost sm rx-compact-btn ${Math.round(ctrl.splitPct) === p ? "is-on" : ""}`}
                      onClick={() => ctrl.setSplitPct(p)}
                    >
                      {p}%
                    </button>
                  ))}
                  <button
                    type="button"
                    className={`ghost sm rx-compact-btn ${ctrl.peekOriginal ? "is-on" : ""}`}
                    onPointerDown={() => ctrl.setPeekOriginal(true)}
                    onPointerUp={() => ctrl.setPeekOriginal(false)}
                    onPointerLeave={() => ctrl.setPeekOriginal(false)}
                    onPointerCancel={() => ctrl.setPeekOriginal(false)}
                  >
                    <Icon name="eye" />
                    <span>按住全屏看原片</span>
                  </button>
                </div>
              </div>
            </div>
          )}
        </div>

        {/* Unified Synchronized Cinema Transport Bar */}
        {activeRemixVideoUrl && (
          <div className="rx-compare-transport">
            <div className="rx-transport-left">
              <button
                type="button"
                className="sm rx-play-toggle-btn"
                onClick={ctrl.togglePlay}
                title="同步播放 / 暂停（空格键）"
              >
                {ctrl.playing ? (
                  <span className="rx-pause-glyph" aria-hidden="true">❚❚</span>
                ) : (
                  <Icon name="play" />
                )}
                <span>{ctrl.playing ? "暂停对比" : "同步播放"}</span>
              </button>

              <button type="button" className="ghost sm rx-compact-btn" onClick={() => ctrl.stepBy(-3)} title="后退 3 秒">
                <span>-3s</span>
              </button>
              <button type="button" className="ghost sm rx-compact-btn" onClick={() => ctrl.stepBy(3)} title="前进 3 秒">
                <span>+3s</span>
              </button>
              <button type="button" className="ghost sm rx-compact-btn" onClick={ctrl.restart} title="从头同步重播">
                <Icon name="refresh" />
              </button>
            </div>

            <div className="rx-transport-scrubber">
              <span className="rx-scrubber-time">{formatMediaClock(ctrl.curTime)}</span>
              <input
                type="range"
                min="0"
                max={Math.max(0.1, ctrl.duration || 1)}
                step="0.05"
                value={Math.min(ctrl.curTime, Math.max(0.1, ctrl.duration || 1))}
                onChange={e => ctrl.seekTo(Number(e.target.value))}
                aria-label="同步对比播放进度条"
              />
              <span className="rx-scrubber-time mut">{formatMediaClock(ctrl.duration)}</span>
            </div>

            <div className="rx-transport-right">
              <div className="rx-pill-group" role="group" aria-label="对比音源切换">
                <button
                  type="button"
                  className={ctrl.audioSide === "remix" ? "active" : ""}
                  onClick={() => ctrl.setAudioSide("remix")}
                  title="播放二创成片声音（原片静音）"
                >
                  🔊 听成片
                </button>
                <button
                  type="button"
                  className={ctrl.audioSide === "orig" ? "active" : ""}
                  onClick={() => ctrl.setAudioSide("orig")}
                  title="播放原片原始人声（成片静音）"
                >
                  🔈 听原片
                </button>
                <button
                  type="button"
                  className={ctrl.audioSide === "mute" ? "active" : ""}
                  onClick={() => ctrl.setAudioSide("mute")}
                  title="双侧静音，仅对比画面包装"
                >
                  静音
                </button>
              </div>

              <div className="rx-pill-group" role="group" aria-label="时间轴同步模式">
                <button
                  type="button"
                  className={ctrl.syncMode === "scene" ? "active" : ""}
                  onClick={() => ctrl.setSyncMode("scene")}
                  title="按分镜镜头区间智能对齐原片对应画面（即使调整过分镜顺序也能对齐）"
                >
                  镜头对齐
                </button>
                <button
                  type="button"
                  className={ctrl.syncMode === "linear" ? "active" : ""}
                  onClick={() => ctrl.setSyncMode("linear")}
                  title="原片与成片按相同秒数 1:1 同步"
                >
                  1:1 同秒
                </button>
                {layout === "sbs" && (
                  <button
                    type="button"
                    className={ctrl.syncMode === "free" ? "active" : ""}
                    onClick={() => ctrl.setSyncMode("free")}
                    title="解除联动，左右两侧播放器独立拖动控制"
                  >
                    独立控制
                  </button>
                )}
              </div>
            </div>
          </div>
        )}
      </div>
    </div>,
    document.body
  );
}
