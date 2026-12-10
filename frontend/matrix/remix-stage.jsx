import React, { useState, useMemo, useRef, useEffect, useLayoutEffect, useCallback } from "react";
import { Icon } from "../ui/primitives";
import { selectionMarker } from "../ui/motion";
import { PF_MAP } from "./constants";
import {
  formatMediaClock,
  useSyncedCompareController,
  RemixWipeCanvas,
} from "./remix-compare-modal";

const STAGE_THEMES = {
  clean_editorial: {
    headerStyle: "frameless",
    cardBg: "transparent",
    border: "transparent",
    accent: "#dfc192",
    progressColor: "#dfc192",
    titleFg: "#fafaf8",
    subFg: "rgba(242, 239, 233, 0.9)",
    pillBg: "rgba(20, 19, 18, 0.76)",
    pillBorder: "rgba(255, 252, 245, 0.22)",
    pillFg: "#fafaf8",
    pillDot: "#dfc192",
    posterBg: "radial-gradient(circle at 84% 22%, rgba(196, 154, 98, 0.24), transparent 52%), radial-gradient(circle at 14% 78%, rgba(196, 154, 98, 0.14), transparent 48%), linear-gradient(180deg, #141413 0%, #1f1e1c 100%)",
    posterLight: false,
    posterTitle: "#fafaf8",
    posterBody: "rgba(228, 224, 217, 0.94)",
    posterMuted: "rgba(186, 178, 166, 0.9)",
  },
  gold_dark: {
    headerStyle: "editorial_gold",
    cardBg: "transparent",
    border: "rgba(214, 178, 112, 0.52)",
    accent: "#d6b270",
    progressColor: "#d6b270",
    titleFg: "#f8f5ee",
    subFg: "#e5cca0",
    pillBg: "#d6b270",
    pillBorder: "rgba(245, 230, 198, 0.42)",
    pillFg: "#161412",
    pillDot: "#161412",
    posterBg: "radial-gradient(circle at 84% 22%, rgba(198, 160, 92, 0.24), transparent 52%), radial-gradient(circle at 14% 78%, rgba(198, 160, 92, 0.14), transparent 48%), linear-gradient(180deg, #131210 0%, #201c17 100%)",
    posterLight: false,
    posterTitle: "#f6eacc",
    posterBody: "rgba(235, 231, 224, 0.94)",
    posterMuted: "rgba(192, 174, 140, 0.9)",
  },
  crimson_pop: {
    headerStyle: "punch_badge",
    cardBg: "transparent",
    border: "rgba(214, 80, 62, 0.46)",
    accent: "#d6503e",
    progressColor: "#d6503e",
    titleFg: "#faf7f2",
    subFg: "#faf7f2",
    pillBg: "#d6503e",
    pillBorder: "rgba(250, 247, 242, 0.26)",
    pillFg: "#faf7f2",
    pillDot: "#faf7f2",
    posterBg: "radial-gradient(circle at 84% 22%, rgba(198, 80, 64, 0.26), transparent 52%), radial-gradient(circle at 14% 78%, rgba(198, 80, 64, 0.15), transparent 48%), linear-gradient(180deg, #171314 0%, #261b1b 100%)",
    posterLight: false,
    posterTitle: "#faf7f2",
    posterBody: "rgba(238, 229, 224, 0.94)",
    posterMuted: "rgba(228, 168, 158, 0.9)",
  },
  xhs_cream: {
    headerStyle: "soft_card",
    cardBg: "rgba(248, 244, 237, 0.94)",
    border: "rgba(176, 152, 128, 0.28)",
    accent: "#c46d52",
    progressColor: "#c46d52",
    titleFg: "#2a2420",
    subFg: "#7a6858",
    pillBg: "rgba(248, 244, 237, 0.94)",
    pillBorder: "rgba(176, 152, 128, 0.36)",
    pillFg: "#2a2420",
    pillDot: "#c46d52",
    posterBg: "radial-gradient(circle at 84% 22%, rgba(216, 174, 142, 0.24), transparent 54%), radial-gradient(circle at 14% 78%, rgba(216, 174, 142, 0.16), transparent 48%), linear-gradient(180deg, #f6f1e9 0%, #ebe3d6 100%)",
    posterLight: true,
    posterTitle: "#2a2420",
    posterBody: "#52473f",
    posterMuted: "#8a7260",
  },
  cyber_cyan: {
    headerStyle: "frosted_bar",
    cardBg: "rgba(17, 22, 31, 0.74)",
    border: "rgba(165, 185, 206, 0.24)",
    accent: "#7eb4d6",
    progressColor: "#7eb4d6",
    titleFg: "#f3f6fa",
    subFg: "#a9c2d8",
    pillBg: "rgba(19, 27, 39, 0.84)",
    pillBorder: "rgba(126, 180, 214, 0.36)",
    pillFg: "#eaf3fa",
    pillDot: "#7eb4d6",
    posterBg: "radial-gradient(circle at 84% 22%, rgba(108, 160, 198, 0.24), transparent 52%), radial-gradient(circle at 14% 78%, rgba(108, 160, 198, 0.14), transparent 48%), linear-gradient(180deg, #11161f 0%, #1b2433 100%)",
    posterLight: false,
    posterTitle: "#f3f6fa",
    posterBody: "rgba(206, 217, 228, 0.94)",
    posterMuted: "rgba(146, 184, 212, 0.9)",
  },
  minimal_glass: {
    headerStyle: "frosted_bar",
    cardBg: "rgba(22, 22, 24, 0.58)",
    border: "rgba(255, 255, 255, 0.22)",
    accent: "#e4e4e7",
    progressColor: "#e4e4e7",
    titleFg: "#ffffff",
    subFg: "rgba(228, 228, 231, 0.88)",
    pillBg: "rgba(248, 248, 250, 0.9)",
    pillBorder: "rgba(255, 255, 255, 0.62)",
    pillFg: "#18181b",
    pillDot: "#18181b",
    posterBg: "radial-gradient(circle at 84% 22%, rgba(168, 174, 184, 0.2), transparent 52%), linear-gradient(180deg, #161719 0%, #242629 100%)",
    posterLight: false,
    posterTitle: "#fcfcfd",
    posterBody: "rgba(224, 226, 230, 0.94)",
    posterMuted: "rgba(168, 172, 180, 0.9)",
  },
};

const ASPECT_CSS_RATIO = {
  "9:16": "9 / 16",
  "3:4": "3 / 4",
  "4:5": "4 / 5",
  "1:1": "1 / 1",
  "16:9": "16 / 9",
};

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

function renderHighlightedLine(text, keywords, highlightColor) {
  const raw = String(text || "").trim();
  if (!raw) return null;
  const kws = Array.isArray(keywords)
    ? keywords.map(k => String(k || "").trim()).filter(k => k.length >= 2)
    : [];
  if (!kws.length) return raw;
  const escaped = kws.map(k => k.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const re = new RegExp(`(${escaped.join("|")})`, "gi");
  const parts = raw.split(re);
  return parts.map((part, idx) => {
    const matched = kws.some(k => k.toLowerCase() === part.toLowerCase());
    return matched ? (
      <mark key={idx} style={{ color: highlightColor || "#ecc268", background: "transparent", fontWeight: 800 }}>
        {part}
      </mark>
    ) : (
      <React.Fragment key={idx}>{part}</React.Fragment>
    );
  });
}

export function RemixStage({
  project,
  spec,
  onUpdateSpec,
  safeZones,
  activeSceneId,
  videoRef,
  stageMode,
  setStageMode,
  previewUrl,
  finalUrl,
  carouselUrls,
  onSetCoverFrame,
  onRevealOutput,
  onOpenCompareModal,
  compareModalOpen = false,
  allowVideoCompare = true,
  latestCompletedJob,
}) {
  const [showSafeZone, setShowSafeZone] = useState(false);
  const [videoTime, setVideoTime] = useState(0);
  const [carouselIdx, setCarouselIdx] = useState(0);
  const [selectedLayer, setSelectedLayer] = useState(""); // "" | "header" | "subtitle" | "callout" | "footer" | "erase" | "mask:0"
  const [editingLayer, setEditingLayer] = useState("");
  const [snapCenterX, setSnapCenterX] = useState(false);

  const canvasFrameRef = useRef(null);
  const dragSessionRef = useRef(null);
  const modePillsRef = useRef(null);
  useLayoutEffect(() => selectionMarker(modePillsRef.current, "button.active"), []);

  const canvas = spec?.canvas || { aspect: "9:16", fit_mode: "blur_bg_card", bg_color: "#141413", safe_zone: "douyin" };
  const headerBar = spec?.header_bar || {};
  const footerBar = spec?.footer_bar || {};
  const subtitles = spec?.subtitles || {};
  const masks = Array.isArray(spec?.watermark_masks) ? spec.watermark_masks : [];
  const scenes = useMemo(() => (Array.isArray(spec?.scenes) ? spec.scenes.filter(s => s.enabled !== false) : []), [spec?.scenes]);

  const activeScene = useMemo(() => {
    if (!scenes.length) return null;
    if (activeSceneId) {
      const byId = scenes.find(s => s.id === activeSceneId);
      if (byId) return byId;
    }
    const byTime = scenes.find(s => videoTime >= Number(s.visual?.start_sec || 0) && videoTime <= Number(s.visual?.end_sec || 0));
    return byTime || scenes[0];
  }, [scenes, activeSceneId, videoTime]);

  const szKey = canvas.safe_zone || spec?.target_platform || "douyin";
  const szInfo = (safeZones && safeZones[szKey]) || {
    label: PF_MAP[szKey]?.name || "抖音",
    top_pct: 0.1,
    bottom_pct: 0.22,
    right_pct: 0.15,
    max_duration_hint: "建议 15~90s",
  };

  const palette = STAGE_THEMES[headerBar.theme] || STAGE_THEMES.clean_editorial;
  const headerStyle = palette.headerStyle || "frameless";
  const canCompare = Boolean(allowVideoCompare && (finalUrl || previewUrl || carouselUrls?.length));
  const isCompareMode = stageMode === "compare" && canCompare;
  const isSourceLive =
    stageMode === "source" ||
    (!previewUrl && stageMode === "preview") ||
    (!finalUrl && !carouselUrls?.length && stageMode === "final") ||
    (!canCompare && stageMode === "compare");
  const canInteractiveEdit = Boolean(isSourceLive && project && typeof onUpdateSpec === "function");

  const activeSrcPath = String(activeScene?.visual?.source_path || "");
  const activeSrcSig = activeSrcPath ? activeSrcPath.split(/[\\/]/).pop() : "default";
  const repSceneForSrc = useMemo(() => {
    if (!activeSrcPath) return activeScene?.id || "";
    const firstSame = scenes.find(s => String(s.visual?.source_path || "") === activeSrcPath);
    return firstSame?.id || activeScene?.id || "";
  }, [scenes, activeSrcPath, activeScene?.id]);

  const sourceVideoSrc = project?.id
    ? `${project.source_media_url}?scene_id=${encodeURIComponent(repSceneForSrc)}&k=${encodeURIComponent(activeSrcSig)}`
    : "";
  const sourceFrameUrl = project?.id
    ? `/api/remix/projects/${project.id}/media-frame?sec=${Number(activeScene?.visual?.start_sec || 0.5).toFixed(1)}&scene_id=${encodeURIComponent(activeScene?.id || "")}&k=${encodeURIComponent(activeSrcSig)}`
    : "";
  const activePlayUrl = stageMode === "preview" && previewUrl
    ? previewUrl
    : (stageMode === "final" && finalUrl ? finalUrl : sourceVideoSrc);

  const compareVideoUrl = finalUrl || previewUrl || "";
  const compareCarouselUrl = !compareVideoUrl && carouselUrls?.length
    ? carouselUrls[Math.min(carouselIdx, carouselUrls.length - 1)]
    : "";
  const compareLabel = finalUrl
    ? "二创成片"
    : (previewUrl ? "5s 样片" : "二创套图");

  const compareCtrl = useSyncedCompareController({
    origSrc: sourceVideoSrc,
    remixSrc: compareVideoUrl,
    scenes: spec?.scenes,
    isPreviewClip: Boolean(!finalUrl && previewUrl),
    active: isCompareMode && !compareModalOpen,
  });

  const sampleSubLine = useMemo(() => {
    const raw = (activeScene?.narration?.text || "").trim();
    if (!raw) return "双击改台词 · 按住可拖到任意位置";
    const firstClause = raw.split(/[。！？!?；;，,\n]/).map(s => s.trim()).find(Boolean) || raw;
    return firstClause.slice(0, Math.max(8, Number(subtitles.max_chars_per_line || 14) + 2));
  }, [activeScene, subtitles.max_chars_per_line]);

  const sampleBiLine = useMemo(() => {
    if (!subtitles.bilingual) return "";
    const bi = (activeScene?.narration?.bilingual_text || "").trim();
    if (!bi) return "";
    return bi.split(/[。！？!?；;，,、.\n]/).map(s => s.trim()).find(Boolean)?.slice(0, 24) || "";
  }, [activeScene, subtitles.bilingual]);

  // 计算角标默认百分比锚点（兼容旧 position 枚举与新 x_pct/y_pct 自由拖拽坐标）
  const calloutCoords = useMemo(() => {
    const co = activeScene?.callout || {};
    if (co.x_pct != null && co.y_pct != null) {
      return { x: Number(co.x_pct), y: Number(co.y_pct) };
    }
    const defY = headerBar.enabled ? 0.28 : 0.14;
    const p = co.position || "top_left";
    if (p === "top_right") return { x: 0.78, y: defY };
    if (p === "bottom_left") return { x: 0.22, y: 0.65 };
    if (p === "center_top") return { x: 0.50, y: defY };
    return { x: 0.22, y: defY };
  }, [activeScene?.callout, headerBar.enabled]);

  // 全局指针拖拽与缩放会话（60fps 丝滑跟随 + 中轴线磁吸对齐）
  useEffect(() => {
    const onMove = e => {
      const sess = dragSessionRef.current;
      const frame = canvasFrameRef.current;
      if (!sess || !frame || !onUpdateSpec) return;
      const rect = frame.getBoundingClientRect();
      if (rect.width < 20 || rect.height < 20) return;

      const dx = (e.clientX - sess.startClientX) / rect.width;
      const dy = (e.clientY - sess.startClientY) / rect.height;
      const maybeSnapX = rawX => {
        if (!e.altKey && Math.abs(rawX - 0.5) <= 0.024) {
          setSnapCenterX(true);
          return 0.5;
        }
        setSnapCenterX(false);
        return Number(rawX.toFixed(3));
      };

      if (sess.kind === "header") {
        const nx = maybeSnapX(clamp(sess.origX + dx, 0.08, 0.92));
        const ny = Number(clamp(sess.origY + dy, 0.015, 0.86).toFixed(3));
        onUpdateSpec(d => {
          d.header_bar.x_pct = nx;
          d.header_bar.top_margin_pct = ny;
          return d;
        });
      } else if (sess.kind === "subtitle") {
        const nx = maybeSnapX(clamp(sess.origX + dx, 0.08, 0.92));
        const ny = Number(clamp(sess.origY + dy, 0.06, 0.94).toFixed(3));
        onUpdateSpec(d => {
          d.subtitles.x_pct = nx;
          d.subtitles.y_pct = ny;
          return d;
        });
      } else if (sess.kind === "footer") {
        const nx = maybeSnapX(clamp(sess.origX + dx, 0.08, 0.92));
        const nb = Number(clamp(sess.origBottom - dy, 0.015, 0.88).toFixed(3));
        onUpdateSpec(d => {
          d.footer_bar.x_pct = nx;
          d.footer_bar.bottom_margin_pct = nb;
          return d;
        });
      } else if (sess.kind === "callout") {
        const nx = maybeSnapX(clamp(sess.origX + dx, 0.06, 0.94));
        const ny = Number(clamp(sess.origY + dy, 0.04, 0.94).toFixed(3));
        onUpdateSpec(d => {
          const target = (d.scenes || []).find(s => s.id === sess.sceneId);
          if (target) {
            target.callout = target.callout || { enabled: true, text: "重点", position: "top_left" };
            target.callout.x_pct = nx;
            target.callout.y_pct = ny;
          }
          return d;
        });
      } else if (sess.kind === "erase") {
        setSnapCenterX(false);
        if (sess.mode === "resize") {
          const nw = Number(clamp(sess.origW + dx, 0.08, 1.0 - sess.origX).toFixed(3));
          const nh = Number(clamp(sess.origH + dy, 0.035, 0.65).toFixed(3));
          onUpdateSpec(d => {
            d.subtitles.erase_w_pct = nw;
            d.subtitles.erase_h_pct = nh;
            return d;
          });
        } else {
          const nx = Number(clamp(sess.origX + dx, 0.0, 1.0 - sess.origW).toFixed(3));
          const ny = Number(clamp(sess.origY + dy, 0.02, 1.0 - sess.origH).toFixed(3));
          onUpdateSpec(d => {
            d.subtitles.erase_x_pct = nx;
            d.subtitles.erase_y_pct = ny;
            return d;
          });
        }
      } else if (sess.kind === "mask") {
        setSnapCenterX(false);
        const mIdx = sess.maskIdx;
        if (sess.mode === "resize") {
          const nw = Number(clamp(sess.origW + dx, 0.05, 0.96 - sess.origX).toFixed(3));
          const nh = Number(clamp(sess.origH + dy, 0.03, 0.50).toFixed(3));
          onUpdateSpec(d => {
            if (d.watermark_masks?.[mIdx]) {
              d.watermark_masks[mIdx].w_pct = nw;
              d.watermark_masks[mIdx].h_pct = nh;
            }
            return d;
          });
        } else {
          const nx = Number(clamp(sess.origX + dx, 0.0, 0.98 - sess.origW).toFixed(3));
          const ny = Number(clamp(sess.origY + dy, 0.0, 0.98 - sess.origH).toFixed(3));
          onUpdateSpec(d => {
            if (d.watermark_masks?.[mIdx]) {
              d.watermark_masks[mIdx].x_pct = nx;
              d.watermark_masks[mIdx].y_pct = ny;
            }
            return d;
          });
        }
      }
    };

    const onUp = () => {
      if (dragSessionRef.current) {
        dragSessionRef.current = null;
        setSnapCenterX(false);
      }
    };

    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onUp);
    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onUp);
    };
  }, [onUpdateSpec]);

  const startDrag = useCallback((e, payload) => {
    if (!canInteractiveEdit || editingLayer) return;
    e.stopPropagation();
    e.preventDefault();
    setSelectedLayer(payload.layerKey);
    dragSessionRef.current = {
      startClientX: e.clientX,
      startClientY: e.clientY,
      ...payload,
    };
  }, [canInteractiveEdit, editingLayer]);

  // 选中画布图层后支持键盘方向键精细微调位置（Shift 精调 0.3%）、Esc 取消选中、Del 快速隐藏/删除
  useEffect(() => {
    if (!canInteractiveEdit || !selectedLayer || editingLayer) return undefined;
    const onKey = e => {
      if (document.querySelector(".mx-modal-backdrop")) return;
      const tag = (e.target?.tagName || "").toLowerCase();
      if (tag === "input" || tag === "textarea" || tag === "select" || tag === "video" || tag === "audio" || e.target?.isContentEditable) return;
      if (e.key === "Escape") {
        e.preventDefault();
        setSelectedLayer("");
        return;
      }
      if (e.key === "Delete" || e.key === "Backspace") {
        e.preventDefault();
        if (selectedLayer.startsWith("mask:")) {
          const mIdx = Number(selectedLayer.split(":")[1]);
          onUpdateSpec(d => {
            d.watermark_masks = (d.watermark_masks || []).filter((_, i) => i !== mIdx);
            return d;
          });
        } else if (selectedLayer === "erase") {
          onUpdateSpec(d => { d.subtitles.erase_original = "none"; return d; });
        } else if (selectedLayer === "header") {
          onUpdateSpec(d => { d.header_bar.enabled = false; return d; });
        } else if (selectedLayer === "footer") {
          onUpdateSpec(d => { d.footer_bar.enabled = false; return d; });
        } else if (selectedLayer === "callout" && activeScene?.id) {
          onUpdateSpec(d => {
            const sc = (d.scenes || []).find(s => s.id === activeScene.id);
            if (sc?.callout) sc.callout.enabled = false;
            return d;
          });
        } else if (selectedLayer === "subtitle") {
          onUpdateSpec(d => { d.subtitles.enabled = false; d.subtitles.mode = "none"; return d; });
        }
        setSelectedLayer("");
        return;
      }

      const step = e.shiftKey ? 0.003 : 0.01;
      let dx = 0;
      let dy = 0;
      if (e.key === "ArrowLeft") dx = -step;
      else if (e.key === "ArrowRight") dx = step;
      else if (e.key === "ArrowUp") dy = -step;
      else if (e.key === "ArrowDown") dy = step;
      else return;

      e.preventDefault();
      if (selectedLayer === "header") {
        onUpdateSpec(d => {
          d.header_bar.x_pct = Number(clamp(Number(d.header_bar.x_pct ?? 0.5) + dx, 0.08, 0.92).toFixed(3));
          d.header_bar.top_margin_pct = Number(clamp(Number(d.header_bar.top_margin_pct ?? 0.09) + dy, 0.015, 0.86).toFixed(3));
          return d;
        });
      } else if (selectedLayer === "subtitle") {
        onUpdateSpec(d => {
          d.subtitles.x_pct = Number(clamp(Number(d.subtitles.x_pct ?? 0.5) + dx, 0.08, 0.92).toFixed(3));
          d.subtitles.y_pct = Number(clamp(Number(d.subtitles.y_pct ?? 0.74) + dy, 0.06, 0.94).toFixed(3));
          return d;
        });
      } else if (selectedLayer === "footer") {
        onUpdateSpec(d => {
          d.footer_bar.x_pct = Number(clamp(Number(d.footer_bar.x_pct ?? 0.5) + dx, 0.08, 0.92).toFixed(3));
          d.footer_bar.bottom_margin_pct = Number(clamp(Number(d.footer_bar.bottom_margin_pct ?? 0.14) - dy, 0.015, 0.88).toFixed(3));
          return d;
        });
      } else if (selectedLayer === "callout" && activeScene?.id) {
        onUpdateSpec(d => {
          const sc = (d.scenes || []).find(s => s.id === activeScene.id);
          if (sc) {
            sc.callout = sc.callout || { enabled: true, text: "重点", position: "top_left" };
            const bx = sc.callout.x_pct != null ? Number(sc.callout.x_pct) : calloutCoords.x;
            const by = sc.callout.y_pct != null ? Number(sc.callout.y_pct) : calloutCoords.y;
            sc.callout.x_pct = Number(clamp(bx + dx, 0.06, 0.94).toFixed(3));
            sc.callout.y_pct = Number(clamp(by + dy, 0.04, 0.94).toFixed(3));
          }
          return d;
        });
      } else if (selectedLayer === "erase") {
        onUpdateSpec(d => {
          const w = Number(d.subtitles.erase_w_pct ?? 0.88);
          const h = Number(d.subtitles.erase_h_pct ?? 0.11);
          d.subtitles.erase_x_pct = Number(clamp(Number(d.subtitles.erase_x_pct ?? 0.06) + dx, 0, 1 - w).toFixed(3));
          d.subtitles.erase_y_pct = Number(clamp(Number(d.subtitles.erase_y_pct ?? 0.71) + dy, 0.02, 1 - h).toFixed(3));
          return d;
        });
      } else if (selectedLayer.startsWith("mask:")) {
        const mIdx = Number(selectedLayer.split(":")[1]);
        onUpdateSpec(d => {
          const m = d.watermark_masks?.[mIdx];
          if (m) {
            const w = Number(m.w_pct || 0.2);
            const h = Number(m.h_pct || 0.08);
            m.x_pct = Number(clamp(Number(m.x_pct || 0) + dx, 0, 0.98 - w).toFixed(3));
            m.y_pct = Number(clamp(Number(m.y_pct || 0) + dy, 0, 0.98 - h).toFixed(3));
          }
          return d;
        });
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [canInteractiveEdit, selectedLayer, editingLayer, onUpdateSpec, activeScene?.id, calloutCoords.x, calloutCoords.y]);

  const resetCanvasLayout = () => {
    if (!onUpdateSpec) return;
    const defSubY = Number(clamp(1 - Number(szInfo.bottom_pct || 0.22) - 0.04, 0.58, 0.82).toFixed(2));
    onUpdateSpec(d => {
      d.header_bar.x_pct = 0.50;
      d.header_bar.top_margin_pct = Number(Math.max(0.06, Number(szInfo.top_pct || 0.09)).toFixed(2));
      d.header_bar.width_pct = 0.89;
      d.header_bar.font_scale = 1.0;
      d.subtitles.x_pct = 0.50;
      d.subtitles.y_pct = defSubY;
      d.subtitles.font_size = d.canvas.aspect === "16:9" ? 46 : 54;
      d.footer_bar.x_pct = 0.50;
      d.footer_bar.bottom_margin_pct = 0.14;
      d.footer_bar.font_scale = 1.0;
      (d.scenes || []).forEach(s => {
        if (s.callout) {
          s.callout.x_pct = null;
          s.callout.y_pct = null;
          s.callout.font_scale = 1.0;
        }
      });
      return d;
    });
    setSelectedLayer("");
    setEditingLayer("");
  };

  const addBlurMaskBox = () => {
    if (!onUpdateSpec) return;
    const curLen = masks.length;
    const offset = (curLen % 4) * 0.05;
    onUpdateSpec(d => {
      d.watermark_masks = d.watermark_masks || [];
      d.watermark_masks.push({
        x_pct: Number(clamp(0.18 + offset, 0.05, 0.65).toFixed(2)),
        y_pct: Number(clamp(0.12 + offset, 0.04, 0.72).toFixed(2)),
        w_pct: 0.64,
        h_pct: 0.11,
        mode: "blur",
      });
      return d;
    });
    setSelectedLayer(`mask:${curLen}`);
  };

  const isLandscapeStage = canvas.aspect === "16:9";
  const activeVisKind = activeScene?.visual?.kind || "video_clip";
  const isPosterCardScene = isSourceLive && activeVisKind === "title_card";
  const activeSceneIdx = Math.max(0, scenes.findIndex(s => s.id === activeScene?.id));
  const liveZoom = isSourceLive ? Math.max(1, Math.min(1.6, Number(activeScene?.visual?.zoom_ratio || 1))) : 1;
  const liveMirror = Boolean(isSourceLive && activeScene?.visual?.mirror);
  const brollSlideUrl = isSourceLive && activeVisKind === "image_slide" && project?.id && activeScene?.id
    ? `/api/remix/projects/${project.id}/media-frame?sec=0&scene_id=${encodeURIComponent(activeScene.id)}&k=${encodeURIComponent(activeSrcSig)}`
    : "";

  const subStagePx = Math.max(10.5, Math.min(26, Math.round(Number(subtitles.font_size || 48) * 0.27)));
  const hdrScale = clamp(Number(headerBar.font_scale || 1), 0.55, 1.8);
  const selectedMaskIdx = selectedLayer.startsWith("mask:") ? Number(selectedLayer.split(":")[1]) : -1;

  return (
    <section className="rx-stage-col" aria-label="实时画布舞台预览">
      <div className="rx-stage-mode-bar">
        <div className="rx-mode-pills" ref={modePillsRef} role="tablist" aria-label="预览源切换">
          <button
            type="button"
            role="tab"
            aria-selected={isSourceLive}
            className={isSourceLive ? "active" : ""}
            onClick={() => setStageMode("source")}
          >
            <span>自由画布</span>
          </button>
          <button
            type="button"
            role="tab"
            disabled={!previewUrl}
            aria-selected={stageMode === "preview" && Boolean(previewUrl)}
            className={stageMode === "preview" && previewUrl ? "active" : ""}
            onClick={() => previewUrl && setStageMode("preview")}
            title={previewUrl ? "播放最近生成的 5 秒真实合成样片" : "点击顶部「试看 5 秒」后可播放"}
          >
            <span>5s 样片</span>
          </button>
          <button
            type="button"
            role="tab"
            disabled={!finalUrl && !carouselUrls?.length}
            aria-selected={stageMode === "final" && Boolean(finalUrl || carouselUrls?.length)}
            className={stageMode === "final" && (finalUrl || carouselUrls?.length) ? "active" : ""}
            onClick={() => (finalUrl || carouselUrls?.length) && setStageMode("final")}
            title={finalUrl || carouselUrls?.length ? "查看真实 1080p 成片或轮播套图" : "点击顶部「渲染成片」完成后可查看"}
          >
            <span>最终成片</span>
          </button>
          <button
            type="button"
            role="tab"
            disabled={!canCompare}
            aria-selected={isCompareMode}
            className={isCompareMode ? "active" : ""}
            onClick={() => canCompare && setStageMode("compare")}
            title={canCompare ? "左右拖动卷帘滑块同步对比原片与二创成品" : "生成 5s 样片或最终成片后可与原片对比"}
          >
            <span>AB 对比</span>
          </button>
        </div>
      </div>

      {/* Direct Canvas Layer Toggles & Selected-Layer Quick Inspector */}
      {canInteractiveEdit && (
        <div className="rx-canvas-quickbar" role="toolbar" aria-label="画布图层开关与快捷调节">
          <div className="rx-cq-layers">
            <button
              type="button"
              className={headerBar.enabled ? "is-on" : ""}
              onClick={() => {
                onUpdateSpec(d => {
                  const nextOn = !d.header_bar.enabled;
                  d.header_bar.enabled = nextOn;
                  if (nextOn && !d.header_bar.title.trim()) {
                    d.header_bar.title = (d.project_title || "核心看点").slice(0, 20);
                  }
                  return d;
                });
                setSelectedLayer(headerBar.enabled ? "" : "header");
              }}
              title="开启/关闭顶部标题卡（画布上可直接拖拽移动、双击改字）"
            >
              标题卡
            </button>
            <button
              type="button"
              className={subtitles.enabled && subtitles.mode !== "none" ? "is-on" : ""}
              onClick={() => {
                onUpdateSpec(d => {
                  const nextOn = !(d.subtitles.enabled && d.subtitles.mode !== "none");
                  d.subtitles.enabled = nextOn;
                  d.subtitles.mode = nextOn ? "burn_ass" : "none";
                  return d;
                });
                setSelectedLayer(subtitles.enabled ? "" : "subtitle");
              }}
              title="开启/关闭动态字幕（画布上可任意上下左右拖拽位置）"
            >
              字幕
            </button>
            <button
              type="button"
              className={activeScene?.callout?.enabled ? "is-on" : ""}
              onClick={() => {
                if (!activeScene?.id) return;
                const wasOn = Boolean(activeScene.callout?.enabled);
                onUpdateSpec(d => {
                  const sc = (d.scenes || []).find(s => s.id === activeScene.id);
                  if (sc) {
                    sc.callout = sc.callout || { position: "top_left" };
                    sc.callout.enabled = !wasOn;
                    if (!wasOn && !(sc.callout.text || "").trim()) {
                      sc.callout.text = "重点关注";
                    }
                  }
                  return d;
                });
                setSelectedLayer(wasOn ? "" : "callout");
              }}
              title="开启/关闭当前分镜角标贴纸（画布上可自由拖拽）"
            >
              贴纸
            </button>
            <button
              type="button"
              className={footerBar.enabled ? "is-on" : ""}
              onClick={() => {
                onUpdateSpec(d => {
                  const nextOn = !d.footer_bar.enabled;
                  d.footer_bar.enabled = nextOn;
                  if (nextOn && !(d.footer_bar.text || "").trim()) {
                    d.footer_bar.text = "欢迎点赞收藏 · 评论区交流";
                  }
                  return d;
                });
                setSelectedLayer(footerBar.enabled ? "" : "footer");
              }}
              title="开启/关闭底部互动胶囊（画布上可自由拖拽）"
            >
              底栏
            </button>
            <button
              type="button"
              onClick={addBlurMaskBox}
              title="在画面上新建一个可自由拖动、拉大缩小的模糊遮罩框（用来遮原片旧标题/旧字幕/台标水印）"
            >
              + 遮罩框
            </button>
            <button
              type="button"
              className="is-muted"
              onClick={resetCanvasLayout}
              title="将标题、字幕、贴纸与底栏一键恢复到默认居中安全位置"
            >
              归位
            </button>
          </div>

          {selectedLayer && (
            <div className="rx-cq-inspector">
              {selectedLayer === "subtitle" && (
                <>
                  <span className="rx-cq-tag">字幕</span>
                  <button
                    type="button"
                    onClick={() => onUpdateSpec(d => { d.subtitles.font_size = clamp(Number(d.subtitles.font_size || 48) - 4, 26, 110); return d; })}
                    title="缩小字幕字号"
                  >
                    A-
                  </button>
                  <em>{subtitles.font_size || 48}</em>
                  <button
                    type="button"
                    onClick={() => onUpdateSpec(d => { d.subtitles.font_size = clamp(Number(d.subtitles.font_size || 48) + 4, 26, 110); return d; })}
                    title="放大字幕字号"
                  >
                    A+
                  </button>
                  <button
                    type="button"
                    onClick={() => onUpdateSpec(d => { d.subtitles.x_pct = 0.50; return d; })}
                    title="水平居中对齐"
                  >
                    居中
                  </button>
                  <button type="button" onClick={() => setEditingLayer("subtitle")}>改词</button>
                </>
              )}

              {selectedLayer === "header" && (
                <>
                  <span className="rx-cq-tag">标题卡</span>
                  <button
                    type="button"
                    onClick={() => onUpdateSpec(d => { d.header_bar.font_scale = Number(clamp(Number(d.header_bar.font_scale || 1) - 0.1, 0.6, 1.6).toFixed(2)); return d; })}
                  >
                    A-
                  </button>
                  <button
                    type="button"
                    onClick={() => onUpdateSpec(d => { d.header_bar.font_scale = Number(clamp(Number(d.header_bar.font_scale || 1) + 0.1, 0.6, 1.6).toFixed(2)); return d; })}
                  >
                    A+
                  </button>
                  <button
                    type="button"
                    onClick={() => onUpdateSpec(d => { d.header_bar.width_pct = Number(clamp(Number(d.header_bar.width_pct || 0.89) - 0.08, 0.42, 0.95).toFixed(2)); return d; })}
                    title="收窄标题框宽度"
                  >
                    收窄
                  </button>
                  <button
                    type="button"
                    onClick={() => onUpdateSpec(d => { d.header_bar.width_pct = Number(clamp(Number(d.header_bar.width_pct || 0.89) + 0.08, 0.42, 0.95).toFixed(2)); return d; })}
                    title="加宽标题框宽度"
                  >
                    加宽
                  </button>
                  <button type="button" onClick={() => onUpdateSpec(d => { d.header_bar.x_pct = 0.50; return d; })}>居中</button>
                  <button type="button" onClick={() => setEditingLayer("header")}>改字</button>
                </>
              )}

              {selectedLayer === "callout" && activeScene?.id && (
                <>
                  <span className="rx-cq-tag">贴纸</span>
                  <button
                    type="button"
                    onClick={() => onUpdateSpec(d => {
                      const sc = (d.scenes || []).find(s => s.id === activeScene.id);
                      if (sc?.callout) sc.callout.font_scale = Number(clamp(Number(sc.callout.font_scale || 1) - 0.1, 0.65, 1.7).toFixed(2));
                      return d;
                    })}
                  >
                    A-
                  </button>
                  <button
                    type="button"
                    onClick={() => onUpdateSpec(d => {
                      const sc = (d.scenes || []).find(s => s.id === activeScene.id);
                      if (sc?.callout) sc.callout.font_scale = Number(clamp(Number(sc.callout.font_scale || 1) + 0.1, 0.65, 1.7).toFixed(2));
                      return d;
                    })}
                  >
                    A+
                  </button>
                  <button type="button" onClick={() => setEditingLayer("callout")}>改字</button>
                </>
              )}

              {selectedLayer === "footer" && (
                <>
                  <span className="rx-cq-tag">底栏</span>
                  <button
                    type="button"
                    onClick={() => onUpdateSpec(d => { d.footer_bar.font_scale = Number(clamp(Number(d.footer_bar.font_scale || 1) - 0.1, 0.65, 1.6).toFixed(2)); return d; })}
                  >
                    A-
                  </button>
                  <button
                    type="button"
                    onClick={() => onUpdateSpec(d => { d.footer_bar.font_scale = Number(clamp(Number(d.footer_bar.font_scale || 1) + 0.1, 0.65, 1.6).toFixed(2)); return d; })}
                  >
                    A+
                  </button>
                  <button type="button" onClick={() => onUpdateSpec(d => { d.footer_bar.x_pct = 0.50; return d; })}>居中</button>
                  <button type="button" onClick={() => setEditingLayer("footer")}>改字</button>
                </>
              )}

              {selectedMaskIdx >= 0 && masks[selectedMaskIdx] && (
                <>
                  <span className="rx-cq-tag">遮罩 #{selectedMaskIdx + 1}</span>
                  <button
                    type="button"
                    className={masks[selectedMaskIdx].mode !== "solid" ? "is-on" : ""}
                    onClick={() => onUpdateSpec(d => {
                      if (d.watermark_masks?.[selectedMaskIdx]) d.watermark_masks[selectedMaskIdx].mode = "blur";
                      return d;
                    })}
                  >
                    高斯模糊
                  </button>
                  <button
                    type="button"
                    className={masks[selectedMaskIdx].mode === "solid" ? "is-on" : ""}
                    onClick={() => onUpdateSpec(d => {
                      if (d.watermark_masks?.[selectedMaskIdx]) d.watermark_masks[selectedMaskIdx].mode = "solid";
                      return d;
                    })}
                  >
                    纯色遮挡
                  </button>
                  <button
                    type="button"
                    className="is-danger"
                    onClick={() => {
                      onUpdateSpec(d => {
                        d.watermark_masks = (d.watermark_masks || []).filter((_, i) => i !== selectedMaskIdx);
                        return d;
                      });
                      setSelectedLayer("");
                    }}
                  >
                    删除
                  </button>
                </>
              )}

              {selectedLayer === "erase" && (
                <>
                  <span className="rx-cq-tag">旧字幕擦除框</span>
                  <button
                    type="button"
                    className={subtitles.erase_original === "delogo_blur" ? "is-on" : ""}
                    onClick={() => onUpdateSpec(d => { d.subtitles.erase_original = "delogo_blur"; return d; })}
                  >
                    柔化抹除
                  </button>
                  <button
                    type="button"
                    className={subtitles.erase_original === "frosted_bar" ? "is-on" : ""}
                    onClick={() => onUpdateSpec(d => { d.subtitles.erase_original = "frosted_bar"; return d; })}
                  >
                    磨砂暗底
                  </button>
                  <button
                    type="button"
                    className="is-danger"
                    onClick={() => {
                      onUpdateSpec(d => { d.subtitles.erase_original = "none"; return d; });
                      setSelectedLayer("");
                    }}
                  >
                    关闭
                  </button>
                </>
              )}
            </div>
          )}
        </div>
      )}

      <div
        className={`rx-stage-viewport ${isLandscapeStage ? "is-landscape" : ""}`}
        onPointerDown={e => {
          if (e.target === e.currentTarget) {
            setSelectedLayer("");
            setEditingLayer("");
          }
        }}
      >
        {!isCompareMode && (
          <span className="rx-stage-dim-tag">
            {canvas.aspect} · {canvas.width || 1080}×{canvas.height || 1920}
          </span>
        )}
        <div
          ref={canvasFrameRef}
          className={`rx-canvas-frame fit-${canvas.fit_mode || "blur_bg_card"}`}
          style={{
            aspectRatio: ASPECT_CSS_RATIO[canvas.aspect] || "9 / 16",
            background: canvas.bg_color || "#141413",
          }}
          onPointerDown={() => {
            if (selectedLayer || editingLayer) {
              setSelectedLayer("");
              setEditingLayer("");
            }
          }}
        >
          {/* Interactive Curtain Wipe A/B Compare Mode */}
          {isCompareMode ? (
            <RemixWipeCanvas
              ctrl={compareCtrl}
              origSrc={sourceVideoSrc}
              origPoster={sourceFrameUrl}
              remixSrc={compareVideoUrl}
              remixLabel={compareLabel}
              carouselUrl={compareCarouselUrl}
            />
          ) : stageMode === "final" && carouselUrls?.length > 0 ? (
            <div className="rx-carousel-viewer">
              <img src={carouselUrls[Math.min(carouselIdx, carouselUrls.length - 1)]} alt={`图文卡 ${carouselIdx + 1}`} />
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
          ) : activePlayUrl ? (
            <>
              {isSourceLive && canvas.fit_mode === "blur_bg_card" && (
                <div
                  className="rx-blur-backdrop"
                  style={{
                    backgroundImage: (brollSlideUrl || sourceFrameUrl) ? `url(${brollSlideUrl || sourceFrameUrl})` : "none",
                    filter: `blur(${Math.round((canvas.bg_blur_sigma || 28) * 0.45)}px) brightness(0.75)`,
                  }}
                  aria-hidden="true"
                />
              )}
              {isSourceLive && activeVisKind === "title_card" ? (
                <div
                  className={`rx-stage-title-card ${palette.posterLight ? "is-light" : ""}`}
                  style={{ background: palette.posterBg || canvas.bg_color || "#0b1120" }}
                >
                  <div className="rx-stage-poster-frame" aria-hidden="true" />
                  <div className="rx-stage-poster-inner">
                    <span className="rx-stage-poster-kicker" style={{ color: palette.posterMuted }}>
                      <i style={{ background: palette.accent }} />
                      {scenes.length > 1
                        ? `${String(activeSceneIdx + 1).padStart(2, "0")} / ${String(scenes.length).padStart(2, "0")}${activeScene?.label ? ` · ${activeScene.label.slice(0, 12)}` : ""}`
                        : (activeScene?.label || "KEY INSIGHT")}
                    </span>
                    <h4 style={{ color: palette.posterTitle }}>
                      {activeScene?.visual?.card_title || activeScene?.callout?.text || activeScene?.label || "核心观点"}
                    </h4>
                    <i className="rx-stage-poster-div" style={{ background: palette.accent }} />
                    <p style={{ color: palette.posterBody }}>
                      {activeScene?.visual?.card_body || activeScene?.narration?.text || "提炼关键转折与核心结论"}
                    </p>
                  </div>
                  {scenes.length >= 2 && (
                    <div className="rx-stage-poster-prog" aria-hidden="true">
                      {scenes.map((scItem, sIdx) => (
                        <span
                          key={scItem.id || sIdx}
                          style={{
                            background: sIdx === activeSceneIdx
                              ? palette.accent
                              : (sIdx < activeSceneIdx ? `${palette.accent}88` : undefined),
                          }}
                        />
                      ))}
                    </div>
                  )}
                </div>
              ) : brollSlideUrl ? (
                <img
                  src={brollSlideUrl}
                  alt={activeScene?.label || "空镜配图"}
                  className="rx-stage-video fit-contain_pad"
                  style={liveMirror ? { transform: "scaleX(-1)" } : undefined}
                />
              ) : (
                <video
                  ref={videoRef}
                  key={activePlayUrl}
                  src={activePlayUrl}
                  poster={isSourceLive ? (sourceFrameUrl || undefined) : undefined}
                  controls
                  playsInline
                  preload="metadata"
                  className={`rx-stage-video fit-${isSourceLive ? (canvas.fit_mode || "blur_bg_card") : "contain_pad"}`}
                  style={
                    liveZoom > 1.01 || liveMirror
                      ? {
                          transform: `${liveZoom > 1.01 ? `scale(${liveZoom})` : ""} ${liveMirror ? "scaleX(-1)" : ""}`.trim(),
                          transformOrigin: "50% 40%",
                        }
                      : undefined
                  }
                  onTimeUpdate={e => setVideoTime(e.currentTarget.currentTime || 0)}
                />
              )}
            </>
          ) : (
            <div className="rx-stage-empty">
              <Icon name="film" />
              <span>选择或上传视频后在此实时预览</span>
            </div>
          )}

          {/* Interactive Direct-Manipulation WYSIWYG Canvas Layer */}
          {isSourceLive && project && (
            <div className="rx-live-overlay">
              {snapCenterX && <i className="rx-snap-guide-v" aria-hidden="true" />}

              {/* Top 4px Dynamic Sweeping Progress Bar Preview */}
              {!isPosterCardScene && canvas.show_progress_bar !== false && (
                <div className="rx-ov-progress-bar" aria-hidden="true">
                  <i
                    style={{
                      width: `${clamp(videoTime > 0 && project?.source_duration_sec > 0 ? (videoTime / project.source_duration_sec) * 100 : 34, 6, 100).toFixed(1)}%`,
                      background: palette.progressColor || palette.accent,
                    }}
                  />
                </div>
              )}

              {/* Draggable & Resizable Blur / Cover Masks */}
              {masks.map((m, idx) => {
                const lKey = `mask:${idx}`;
                const isSel = selectedLayer === lKey;
                return (
                  <div
                    key={idx}
                    className={`rx-wm-box mode-${m.mode || "blur"} ${canInteractiveEdit ? "is-draggable" : ""} ${isSel ? "is-selected" : ""}`}
                    style={{
                      left: `${(Number(m.x_pct || 0) * 100).toFixed(1)}%`,
                      top: `${(Number(m.y_pct || 0) * 100).toFixed(1)}%`,
                      width: `${(Number(m.w_pct || 0.2) * 100).toFixed(1)}%`,
                      height: `${(Number(m.h_pct || 0.08) * 100).toFixed(1)}%`,
                    }}
                    onPointerDown={e => startDrag(e, {
                      layerKey: lKey,
                      kind: "mask",
                      mode: "move",
                      maskIdx: idx,
                      origX: Number(m.x_pct || 0),
                      origY: Number(m.y_pct || 0),
                      origW: Number(m.w_pct || 0.2),
                      origH: Number(m.h_pct || 0.08),
                    })}
                    title="按住拖动遮罩位置，右下角拖拽调整遮挡大小"
                  >
                    <span>遮罩 #{idx + 1}</span>
                    {canInteractiveEdit && (
                      <>
                        <button
                          type="button"
                          className="rx-ov-del-dot"
                          onPointerDown={e => e.stopPropagation()}
                          onClick={e => {
                            e.stopPropagation();
                            onUpdateSpec?.(d => {
                              d.watermark_masks = (d.watermark_masks || []).filter((_, i) => i !== idx);
                              return d;
                            });
                            if (isSel) setSelectedLayer("");
                          }}
                          title="删除此遮罩框"
                        >
                          ×
                        </button>
                        <i
                          className="rx-resize-se"
                          onPointerDown={e => startDrag(e, {
                            layerKey: lKey,
                            kind: "mask",
                            mode: "resize",
                            maskIdx: idx,
                            origX: Number(m.x_pct || 0),
                            origY: Number(m.y_pct || 0),
                            origW: Number(m.w_pct || 0.2),
                            origH: Number(m.h_pct || 0.08),
                          })}
                        />
                      </>
                    )}
                  </div>
                );
              })}

              {/* Draggable & Resizable Original Burned-in Subtitle Erasure Box */}
              {subtitles.erase_original && subtitles.erase_original !== "none" && (
                <div
                  className={`rx-orig-sub-mask mode-${subtitles.erase_original} ${canInteractiveEdit ? "is-draggable" : ""} ${selectedLayer === "erase" ? "is-selected" : ""}`}
                  style={{
                    left: `${(Number(subtitles.erase_x_pct ?? 0.06) * 100).toFixed(1)}%`,
                    top: `${(Number(subtitles.erase_y_pct ?? 0.71) * 100).toFixed(1)}%`,
                    width: `${(Number(subtitles.erase_w_pct ?? 0.88) * 100).toFixed(1)}%`,
                    height: `${(Number(subtitles.erase_h_pct ?? 0.11) * 100).toFixed(1)}%`,
                  }}
                  onPointerDown={e => startDrag(e, {
                    layerKey: "erase",
                    kind: "erase",
                    mode: "move",
                    origX: Number(subtitles.erase_x_pct ?? 0.06),
                    origY: Number(subtitles.erase_y_pct ?? 0.71),
                    origW: Number(subtitles.erase_w_pct ?? 0.88),
                    origH: Number(subtitles.erase_h_pct ?? 0.11),
                  })}
                  title="拖动覆盖原视频旧字幕或标题区域，右下角可缩放范围"
                >
                  <span className="rx-orig-sub-mask-tag">
                    {subtitles.erase_original === "frosted_bar" ? "磨砂遮盖区（可拖拉缩放）" : "柔化抹除区（可拖拉缩放）"}
                  </span>
                  {canInteractiveEdit && (
                    <>
                      <button
                        type="button"
                        className="rx-ov-del-dot"
                        onPointerDown={e => e.stopPropagation()}
                        onClick={e => {
                          e.stopPropagation();
                          onUpdateSpec?.(d => { d.subtitles.erase_original = "none"; return d; });
                          setSelectedLayer("");
                        }}
                        title="关闭旧字幕擦除"
                      >
                        ×
                      </button>
                      <i
                        className="rx-resize-se"
                        onPointerDown={e => startDrag(e, {
                          layerKey: "erase",
                          kind: "erase",
                          mode: "resize",
                          origX: Number(subtitles.erase_x_pct ?? 0.06),
                          origY: Number(subtitles.erase_y_pct ?? 0.71),
                          origW: Number(subtitles.erase_w_pct ?? 0.88),
                          origH: Number(subtitles.erase_h_pct ?? 0.11),
                        })}
                      />
                    </>
                  )}
                </div>
              )}

              {/* Free-Draggable Top Header (Frameless / Soft Card / Frosted Glass — hidden on poster cards to match render 1:1) */}
              {!isPosterCardScene && headerBar.enabled && (headerBar.title || headerBar.subtitle || editingLayer === "header") && (
                <>
                  {(headerStyle === "frameless" || headerStyle === "editorial_gold" || headerStyle === "punch_badge") && (
                    <div className="rx-ov-top-scrim" aria-hidden="true" />
                  )}
                  <div
                    className={`rx-ov-header style-${headerStyle} ${headerBar.theme === "cyber_cyan" ? "is-cyber" : ""} ${canInteractiveEdit ? "is-draggable" : ""} ${selectedLayer === "header" ? "is-selected" : ""}`}
                    style={{
                      left: `${(Number(headerBar.x_pct ?? 0.50) * 100).toFixed(1)}%`,
                      top: `${(Number(headerBar.top_margin_pct ?? 0.09) * 100).toFixed(1)}%`,
                      width: `${(Number(headerBar.width_pct ?? 0.89) * 100).toFixed(1)}%`,
                      background: palette.cardBg,
                      borderColor: palette.border,
                      transform: "translateX(-50%)",
                    }}
                    onPointerDown={e => startDrag(e, {
                      layerKey: "header",
                      kind: "header",
                      origX: Number(headerBar.x_pct ?? 0.50),
                      origY: Number(headerBar.top_margin_pct ?? 0.09),
                    })}
                    onDoubleClick={e => {
                      if (!canInteractiveEdit) return;
                      e.stopPropagation();
                      setSelectedLayer("header");
                      setEditingLayer("header");
                    }}
                    title="按住随意拖动位置 · 双击直接修改主副标题"
                  >
                    {headerBar.theme === "cyber_cyan" && (
                      <i className="rx-ov-top-sheen" style={{ background: palette.accent }} aria-hidden="true" />
                    )}
                    {editingLayer === "header" ? (
                      <div className="rx-ov-inline-editor" onPointerDown={e => e.stopPropagation()}>
                        <input
                          autoFocus
                          value={headerBar.title || ""}
                          placeholder="输入主标题…"
                          onChange={e => onUpdateSpec?.(d => { d.header_bar.title = e.target.value; return d; })}
                          onKeyDown={e => { if (e.key === "Enter" || e.key === "Escape") setEditingLayer(""); }}
                        />
                        <input
                          value={headerBar.subtitle || ""}
                          placeholder="副标题（选填）…"
                          onChange={e => onUpdateSpec?.(d => { d.header_bar.subtitle = e.target.value; return d; })}
                          onKeyDown={e => { if (e.key === "Enter" || e.key === "Escape") setEditingLayer(""); }}
                          onBlur={() => setEditingLayer("")}
                        />
                      </div>
                    ) : (
                      <div className="rx-ov-header-copy">
                        {headerBar.subtitle && (headerStyle === "punch_badge" || headerStyle === "editorial_gold") && (
                          <span
                            className={`rx-ov-kicker-pill is-${headerStyle}`}
                            style={
                              headerStyle === "punch_badge"
                                ? { background: palette.accent, color: "#ffffff", fontSize: `${(9.5 * hdrScale).toFixed(1)}px` }
                                : { borderColor: palette.border, color: palette.subFg, fontSize: `${(9.5 * hdrScale).toFixed(1)}px` }
                            }
                          >
                            {headerBar.subtitle}
                          </span>
                        )}
                        {headerBar.title && (
                          <b style={{ color: palette.titleFg, fontSize: `${(14 * hdrScale).toFixed(1)}px` }}>
                            {headerBar.title}
                          </b>
                        )}
                        {headerStyle === "frameless" && (
                          <i className="rx-ov-underline-bar" style={{ background: palette.accent }} aria-hidden="true" />
                        )}
                        {headerBar.subtitle && headerStyle !== "punch_badge" && headerStyle !== "editorial_gold" && (
                          <small style={{ color: palette.subFg, fontSize: `${(10 * hdrScale).toFixed(1)}px` }}>
                            {headerBar.subtitle}
                          </small>
                        )}
                      </div>
                    )}
                    {canInteractiveEdit && selectedLayer === "header" && editingLayer !== "header" && (
                      <button
                        type="button"
                        className="rx-ov-del-dot"
                        onPointerDown={e => e.stopPropagation()}
                        onClick={e => {
                          e.stopPropagation();
                          onUpdateSpec?.(d => { d.header_bar.enabled = false; return d; });
                          setSelectedLayer("");
                        }}
                        title="隐藏标题"
                      >
                        ×
                      </button>
                    )}
                  </div>
                </>
              )}

              {/* Free-Draggable Scene Callout Pill */}
              {!isPosterCardScene && activeScene?.callout?.enabled && (activeScene?.callout?.text || editingLayer === "callout") && (
                <div
                  className={`rx-ov-callout is-free ${canInteractiveEdit ? "is-draggable" : ""} ${selectedLayer === "callout" ? "is-selected" : ""}`}
                  style={{
                    left: `${(calloutCoords.x * 100).toFixed(1)}%`,
                    top: `${(calloutCoords.y * 100).toFixed(1)}%`,
                    background: palette.pillBg,
                    borderColor: palette.pillBorder || palette.border,
                    color: palette.pillFg,
                    transform: `translate(-50%, -50%) scale(${clamp(Number(activeScene.callout.font_scale || 1), 0.65, 1.7)})`,
                  }}
                  onPointerDown={e => startDrag(e, {
                    layerKey: "callout",
                    kind: "callout",
                    sceneId: activeScene.id,
                    origX: calloutCoords.x,
                    origY: calloutCoords.y,
                  })}
                  onDoubleClick={e => {
                    if (!canInteractiveEdit) return;
                    e.stopPropagation();
                    setSelectedLayer("callout");
                    setEditingLayer("callout");
                  }}
                  title="按住任意拖动贴纸位置 · 双击修改文字"
                >
                  {editingLayer === "callout" ? (
                    <input
                      autoFocus
                      className="rx-ov-pill-input"
                      value={activeScene.callout.text || ""}
                      onPointerDown={e => e.stopPropagation()}
                      onChange={e => onUpdateSpec?.(d => {
                        const sc = (d.scenes || []).find(s => s.id === activeScene.id);
                        if (sc?.callout) sc.callout.text = e.target.value;
                        return d;
                      })}
                      onBlur={() => setEditingLayer("")}
                      onKeyDown={e => { if (e.key === "Enter" || e.key === "Escape") setEditingLayer(""); }}
                    />
                  ) : (
                    <span className="rx-ov-callout-inner">
                      <i className="rx-ov-callout-dot" style={{ background: palette.pillDot || palette.pillFg }} />
                      {activeScene.callout.text}
                    </span>
                  )}
                  {canInteractiveEdit && selectedLayer === "callout" && editingLayer !== "callout" && (
                    <button
                      type="button"
                      className="rx-ov-del-dot"
                      onPointerDown={e => e.stopPropagation()}
                      onClick={e => {
                        e.stopPropagation();
                        onUpdateSpec?.(d => {
                          const sc = (d.scenes || []).find(s => s.id === activeScene.id);
                          if (sc?.callout) sc.callout.enabled = false;
                          return d;
                        });
                        setSelectedLayer("");
                      }}
                      title="隐藏此贴纸"
                    >
                      ×
                    </button>
                  )}
                </div>
              )}

              {/* Free-Draggable & Scalable Dynamic Subtitle */}
              {!isPosterCardScene && subtitles.enabled && subtitles.mode !== "none" && (
                <div
                  className={`rx-ov-subtitle is-free preset-${subtitles.style_preset || "douyin_bold_yellow"} ${canInteractiveEdit ? "is-draggable" : ""} ${selectedLayer === "subtitle" ? "is-selected" : ""}`}
                  style={{
                    left: `${(Number(subtitles.x_pct ?? 0.50) * 100).toFixed(1)}%`,
                    top: `${(Number(subtitles.y_pct ?? 0.74) * 100).toFixed(1)}%`,
                    transform: "translate(-50%, -50%)",
                    color: subtitles.primary_color || "#fafaf8",
                  }}
                  onPointerDown={e => startDrag(e, {
                    layerKey: "subtitle",
                    kind: "subtitle",
                    origX: Number(subtitles.x_pct ?? 0.50),
                    origY: Number(subtitles.y_pct ?? 0.74),
                  })}
                  onDoubleClick={e => {
                    if (!canInteractiveEdit || !activeScene?.id) return;
                    e.stopPropagation();
                    setSelectedLayer("subtitle");
                    setEditingLayer("subtitle");
                  }}
                  onWheel={e => {
                    if (!canInteractiveEdit || selectedLayer !== "subtitle") return;
                    e.preventDefault();
                    const delta = e.deltaY < 0 ? 2 : -2;
                    onUpdateSpec?.(d => {
                      d.subtitles.font_size = clamp(Number(d.subtitles.font_size || 56) + delta, 26, 110);
                      return d;
                    });
                  }}
                  title="按住任意拖动字幕位置（成片 1:1 同步）· 选中后滚轮可缩放字号 · 双击直接改当前镜头台词"
                >
                  {editingLayer === "subtitle" && activeScene?.id ? (
                    <input
                      autoFocus
                      className="rx-ov-sub-input"
                      value={activeScene.narration?.text || ""}
                      placeholder="输入当前分镜台词/字幕…"
                      onPointerDown={e => e.stopPropagation()}
                      onChange={e => onUpdateSpec?.(d => {
                        const sc = (d.scenes || []).find(s => s.id === activeScene.id);
                        if (sc) {
                          sc.narration = sc.narration || {};
                          sc.narration.text = e.target.value;
                        }
                        return d;
                      })}
                      onBlur={() => setEditingLayer("")}
                      onKeyDown={e => { if (e.key === "Enter" || e.key === "Escape") setEditingLayer(""); }}
                    />
                  ) : (
                    <>
                      <span
                        className="rx-ov-sub-line"
                        style={{
                          fontSize: `${subStagePx}px`,
                          ...(subtitles.style_preset === "xhs_soft_box"
                            ? { background: `rgba(28, 25, 23, ${Number(subtitles.box_bg_alpha ?? 0.55)})` }
                            : {}),
                        }}
                      >
                        {renderHighlightedLine(sampleSubLine, subtitles.highlight_keywords, subtitles.highlight_color)}
                      </span>
                      {sampleBiLine && (
                        <small className="rx-ov-sub-bi" style={{ fontSize: `${Math.max(9.5, Math.round(subStagePx * 0.72))}px` }}>
                          {sampleBiLine}
                        </small>
                      )}
                    </>
                  )}
                </div>
              )}

              {/* Free-Draggable Bottom Footer Pill */}
              {!isPosterCardScene && footerBar.enabled && (footerBar.text || editingLayer === "footer") && (
                <div
                  className={`rx-ov-footer is-free ${canInteractiveEdit ? "is-draggable" : ""} ${selectedLayer === "footer" ? "is-selected" : ""}`}
                  style={{
                    left: `${(Number(footerBar.x_pct ?? 0.50) * 100).toFixed(1)}%`,
                    bottom: `${(Number(footerBar.bottom_margin_pct ?? 0.14) * 100).toFixed(1)}%`,
                    borderColor: palette.border,
                    transform: `translateX(-50%) scale(${clamp(Number(footerBar.font_scale || 1), 0.65, 1.6)})`,
                  }}
                  onPointerDown={e => startDrag(e, {
                    layerKey: "footer",
                    kind: "footer",
                    origX: Number(footerBar.x_pct ?? 0.50),
                    origBottom: Number(footerBar.bottom_margin_pct ?? 0.14),
                  })}
                  onDoubleClick={e => {
                    if (!canInteractiveEdit) return;
                    e.stopPropagation();
                    setSelectedLayer("footer");
                    setEditingLayer("footer");
                  }}
                  title="按住任意拖动底栏位置 · 双击直接改文字"
                >
                  {editingLayer === "footer" ? (
                    <input
                      autoFocus
                      className="rx-ov-pill-input"
                      value={footerBar.text || ""}
                      onPointerDown={e => e.stopPropagation()}
                      onChange={e => onUpdateSpec?.(d => { d.footer_bar.text = e.target.value; return d; })}
                      onBlur={() => setEditingLayer("")}
                      onKeyDown={e => { if (e.key === "Enter" || e.key === "Escape") setEditingLayer(""); }}
                    />
                  ) : (
                    <span>{footerBar.text}</span>
                  )}
                  {canInteractiveEdit && selectedLayer === "footer" && editingLayer !== "footer" && (
                    <button
                      type="button"
                      className="rx-ov-del-dot"
                      onPointerDown={e => e.stopPropagation()}
                      onClick={e => {
                        e.stopPropagation();
                        onUpdateSpec?.(d => { d.footer_bar.enabled = false; return d; });
                        setSelectedLayer("");
                      }}
                      title="隐藏底部引导条"
                    >
                      ×
                    </button>
                  )}
                </div>
              )}
            </div>
          )}

          {/* Platform Safe-Zone Reference Guides */}
          {showSafeZone && project && (
            <div className="rx-safezone-layer" aria-hidden="true">
              <div className="rx-sz-top" style={{ height: `${(Number(szInfo.top_pct || 0.1) * 100).toFixed(1)}%` }}>
                <span>顶部状态栏留白 {Math.round(Number(szInfo.top_pct || 0.1) * 100)}%</span>
              </div>
              <div
                className="rx-sz-right"
                style={{
                  width: `${(Number(szInfo.right_pct || 0.15) * 100).toFixed(1)}%`,
                  top: `${(Number(szInfo.top_pct || 0.1) * 100).toFixed(1)}%`,
                  bottom: `${(Number(szInfo.bottom_pct || 0.22) * 100).toFixed(1)}%`,
                }}
              >
                <span>右侧互动栏</span>
              </div>
              <div className="rx-sz-bottom" style={{ height: `${(Number(szInfo.bottom_pct || 0.22) * 100).toFixed(1)}%` }}>
                <span>{szInfo.label} 底部文案遮挡区 {Math.round(Number(szInfo.bottom_pct || 0.22) * 100)}%</span>
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Inline Compare Synchronized Controls (shown in AB Compare mode) */}
      {isCompareMode && (
        <div className="rx-stage-compare-ctrl" role="region" aria-label="AB 对比同步控制栏">
          {compareVideoUrl ? (
            <div className="rx-stage-compare-row1">
              <button
                type="button"
                className="sm rx-stage-play-btn"
                onClick={compareCtrl.togglePlay}
                title="同步播放 / 暂停原片与二创成品"
              >
                {compareCtrl.playing ? (
                  <span className="rx-pause-glyph" aria-hidden="true">❚❚</span>
                ) : (
                  <Icon name="play" />
                )}
              </button>
              <input
                type="range"
                min="0"
                max={Math.max(0.1, compareCtrl.duration || 1)}
                step="0.05"
                value={Math.min(compareCtrl.curTime, Math.max(0.1, compareCtrl.duration || 1))}
                onChange={e => compareCtrl.seekTo(Number(e.target.value))}
                aria-label="同步拖动对比进度"
              />
              <span className="rx-stage-compare-clock">
                {formatMediaClock(compareCtrl.curTime)} / {formatMediaClock(compareCtrl.duration)}
              </span>
            </div>
          ) : carouselUrls?.length > 1 ? (
            <div className="rx-stage-compare-row1" style={{ justifyContent: "space-between" }}>
              <button type="button" className="ghost sm rx-compact-btn" disabled={carouselIdx <= 0} onClick={() => setCarouselIdx(i => Math.max(0, i - 1))}>
                <Icon name="prev" /><span>上一张</span>
              </button>
              <span className="rx-stage-compare-clock">第 {carouselIdx + 1} / {carouselUrls.length} 张</span>
              <button type="button" className="ghost sm rx-compact-btn" disabled={carouselIdx >= carouselUrls.length - 1} onClick={() => setCarouselIdx(i => Math.min(carouselUrls.length - 1, i + 1))}>
                <span>下一张</span><Icon name="next" />
              </button>
            </div>
          ) : null}

          <div className="rx-stage-compare-row2">
            {compareVideoUrl && (
              <div className="rx-stage-audio-seg" role="group" aria-label="对比音源切换">
                <button
                  type="button"
                  className={compareCtrl.audioSide === "remix" ? "active" : ""}
                  onClick={() => compareCtrl.setAudioSide("remix")}
                >
                  听成片
                </button>
                <button
                  type="button"
                  className={compareCtrl.audioSide === "orig" ? "active" : ""}
                  onClick={() => compareCtrl.setAudioSide("orig")}
                >
                  听原片
                </button>
                <button
                  type="button"
                  className={compareCtrl.audioSide === "mute" ? "active" : ""}
                  onClick={() => compareCtrl.setAudioSide("mute")}
                >
                  静音
                </button>
              </div>
            )}

            <div className="rx-stage-compare-acts">
              <button
                type="button"
                className={`ghost sm rx-compact-btn ${compareCtrl.peekOriginal ? "is-on" : ""}`}
                onPointerDown={() => compareCtrl.setPeekOriginal(true)}
                onPointerUp={() => compareCtrl.setPeekOriginal(false)}
                onPointerLeave={() => compareCtrl.setPeekOriginal(false)}
                onPointerCancel={() => compareCtrl.setPeekOriginal(false)}
                title="按住临时显示 100% 原始画面，松开恢复对比"
              >
                <span>按住原片</span>
              </button>
              {onOpenCompareModal && (
                <button
                  type="button"
                  className="ghost sm rx-compact-btn rx-expand-compare-btn"
                  onClick={onOpenCompareModal}
                  title="打开大窗左右双屏并排与卷帘精校对比视图"
                >
                  <Icon name="monitor" />
                  <span>大窗双屏</span>
                </button>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Stage Bottom Quick Controls */}
      <div className="rx-stage-foot">
        <label className="rx-inline-switch" title={`显示 ${szInfo.label} 官方界面遮挡参考线（${szInfo.max_duration_hint || ""}）`}>
          <input type="checkbox" checked={showSafeZone} onChange={e => setShowSafeZone(e.target.checked)} />
          <span>{szInfo.label}安全区</span>
        </label>

        <div className="rx-stage-foot-btns">
          {!isCompareMode && canCompare && onOpenCompareModal && (
            <button
              type="button"
              className="ghost sm rx-compact-btn rx-expand-compare-btn"
              onClick={onOpenCompareModal}
              title="打开大窗左右双屏并排或滑块对比原片与成品"
            >
              <Icon name="eye" />
              <span>对比原片</span>
            </button>
          )}
          {project && !isCompareMode && (
            <button
              type="button"
              className="ghost sm rx-compact-btn"
              onClick={() => onSetCoverFrame?.(Number((videoRef.current?.currentTime || videoTime || 1.2).toFixed(2)))}
              title="将当前播放器停留的时间点设为爆款封面底图帧"
            >
              <Icon name="image" />
              <span>设封面 ({(videoTime || spec?.cover?.frame_sec || 1.2).toFixed(1)}s)</span>
            </button>
          )}
          {latestCompletedJob?.id && (
            <button
              type="button"
              className="ghost sm rx-compact-btn"
              onClick={() => onRevealOutput?.(latestCompletedJob.id)}
              title="在系统文件管理器中打开成片或草稿文件夹"
            >
              <Icon name="folder" />
              <span>定位目录</span>
            </button>
          )}
        </div>
      </div>
    </section>
  );
}
