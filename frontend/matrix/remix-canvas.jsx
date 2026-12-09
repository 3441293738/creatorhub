import React, { useState, useEffect, useRef, useMemo, useCallback } from "react";
import { Icon, SelectBox } from "../ui/primitives";
import { matrixApi, matrixToast } from "./constants";
import { RemixAssetVaultModal } from "./remix-asset-vault-modal";

const ASSET_KIND_BADGE = {
  character: "角色定妆",
  product: "产品主体",
  scene: "固定场景",
  style: "画风基准",
};

const ACTIVE_GEN = new Set(["queued", "submitting", "running", "downloading"]);

const NODE_WIDTH = {
  script_hub: 262,
  asset_ref: 244,
  image_gen: 264,
  video_gen: 274,
  compose_out: 276,
};

const PORT_SPECS = {
  script_hub: {
    in: [],
    out: [{ id: "style", label: "画风", y: 62, tone: "purple" }],
  },
  asset_ref: {
    in: [],
    out: [{ id: "asset", label: "参考", y: 74, tone: "cyan" }],
  },
  image_gen: {
    in: [
      { id: "prompt_in", label: "画风", y: 58, tone: "purple" },
      { id: "ref_in", label: "参考", y: 90, tone: "cyan" },
    ],
    out: [{ id: "image", label: "成图", y: 74, tone: "cyan" }],
  },
  video_gen: {
    in: [
      { id: "first_frame", label: "首帧", y: 66, tone: "cyan" },
      { id: "last_frame", label: "尾帧", y: 98, tone: "gold" },
      { id: "refs_in", label: "参考", y: 130, tone: "purple", multi: true },
    ],
    out: [
      { id: "video", label: "视频", y: 72, tone: "acc" },
      { id: "tail_frame", label: "尾帧", y: 108, tone: "gold" },
    ],
  },
  compose_out: {
    in: [{ id: "clips_in", label: "汇入", y: 74, tone: "acc", multi: true }],
    out: [],
  },
};

const ROLE_TEXT = {
  image_ref: "角色 / 产品参考图",
  first_frame: "首帧参考图",
  last_frame: "尾帧参考图",
  video_ref: "参考视频 (H3/即梦)",
  audio_ref: "参考音频 (H3)",
};

function getPortPosition(node, side, portId) {
  const spec = PORT_SPECS[node.type] || { in: [], out: [] };
  const list = side === "out" ? spec.out : spec.in;
  const matched = list.find(p => p.id === portId) || list[0] || { y: 64 };
  const w = NODE_WIDTH[node.type] || 270;
  return {
    x: Number(node.x || 0) + (side === "out" ? w : 0),
    y: Number(node.y || 0) + matched.y,
    tone: matched.tone || "acc",
  };
}

function makeBezierPath(x1, y1, x2, y2) {
  // 折行跨排连线（如第 3 镜尾帧 -> 第 4 镜首帧）：沿两排卡片之间的安全空隙丝滑绕行，不横切卡片
  if (x2 < x1 + 16 && Math.abs(y2 - y1) > 90) {
    const midY = (y1 + y2) / 2;
    const outX = x1 + 36;
    const inX = x2 - 36;
    const midX = (x1 + x2) / 2;
    return `M ${x1} ${y1} C ${outX} ${y1}, ${outX} ${midY}, ${midX} ${midY} C ${inX} ${midY}, ${inX} ${y2}, ${x2} ${y2}`;
  }
  const dx = Math.max(48, Math.min(180, Math.abs(x2 - x1) * 0.46));
  return `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
}

function isRealMediaPath(p) {
  if (!p) return false;
  return !String(p).replace(/\\/g, "/").includes("replicated_seeds");
}

function sortClipsOrder(a, b) {
  const rowA = Math.round(Number(a.y || 0) / 140);
  const rowB = Math.round(Number(b.y || 0) / 140);
  if (rowA !== rowB) return rowA - rowB;
  return Number(a.x || 0) - Number(b.x || 0);
}

const PROVIDER_DURATIONS = {
  volcengine_jimeng: [5, 10],
  kling: [5, 10],
  volcengine_ark: [4, 5, 6, 8, 10, 12],
  minimax_h3: [4, 5, 6, 8, 10, 12, 15],
  openai_compatible: [4, 5, 6, 8, 10, 12, 15],
};

function getAllowedDurations(providerType) {
  return PROVIDER_DURATIONS[providerType] || [4, 5, 6, 8, 10, 12, 15];
}

function clampDurationForProvider(dur, providerType) {
  const allowed = getAllowedDurations(providerType);
  const val = Number(dur || 5);
  if (allowed.includes(val)) return val;
  return allowed.reduce((best, cur) => (Math.abs(cur - val) < Math.abs(best - val) ? cur : best), allowed[0]);
}

function isModelFromOtherProvider(modelId, currentProviderType, presets) {
  const m = String(modelId || "").trim();
  if (!m || !currentProviderType || currentProviderType === "openai_compatible") return false;
  const curPreset = presets?.[currentProviderType] || {};
  const curIds = new Set([
    ...(curPreset.video_models || []).map(x => x.id),
    ...(curPreset.image_models || []).map(x => x.id),
  ]);
  if (curIds.has(m)) return false;
  for (const [ptype, pinfo] of Object.entries(presets || {})) {
    if (ptype === currentProviderType || ptype === "openai_compatible") continue;
    const otherIds = [
      ...(pinfo?.video_models || []).map(x => x.id),
      ...(pinfo?.image_models || []).map(x => x.id),
    ];
    if (otherIds.includes(m)) return true;
  }
  return false;
}

function resolveNodeEffectiveModel(node, chObj, presets) {
  const nd = node?.data || {};
  const isImg = node?.type === "image_gen";
  const rawModel = String(nd.model || "").trim();
  if (!chObj) return rawModel;
  const fallback = String(isImg ? (chObj.default_image_model || "") : (chObj.default_video_model || "")).trim();
  if (!rawModel) return fallback;
  if (isModelFromOtherProvider(rawModel, chObj.provider_type, presets)) {
    return fallback;
  }
  return rawModel;
}

/**
 * 极简可视化的无限节点 AI 工作流画布（TapNow / 即梦画布风格）：
 * - 画布上每张卡片只呈现标题、画面预览、模型徽标与一键生成，彻底告别密密麻麻的表单墙；
 * - 点击任意节点在右侧安静的「属性检查器」里编辑提示词、选模型、切抽卡版本与高级参数；
 * - 端口文字默认静默隐藏，悬停节点或拖线时才柔滑浮现，保证连线清爽易读。
 */
export function RemixCanvas({
  projectId,
  projectTitle = "",
  spec = null,
  settings = null,
  onOpenSettings,
  onProjectSynced,
  onSyncAndRender,
}) {
  const channels = useMemo(
    () => (Array.isArray(settings?.mediagen_channels) ? settings.mediagen_channels : []),
    [settings?.mediagen_channels]
  );
  const readyChannels = useMemo(() => channels.filter(c => c.ready), [channels]);
  const presets = settings?.mediagen_presets || {};

  const stageRef = useRef(null);
  const saveTimerRef = useRef(null);
  const graphRef = useRef(null);
  const tasksRef = useRef([]);
  const uploadNodeIdRef = useRef("");
  const uploadRoleRef = useRef("");
  const assetFileInputRef = useRef(null);

  const [graph, setGraph] = useState({
    version: 1,
    viewport: { x: 24, y: 16, zoom: 0.76 },
    nodes: [],
    edges: [],
  });
  const [tasks, setTasks] = useState([]);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [selectedNodeId, setSelectedNodeId] = useState("");
  const [inspectorOpen, setInspectorOpen] = useState(true);
  const [selectedEdgeId, setSelectedEdgeId] = useState("");
  const [optNodeId, setOptNodeId] = useState("");
  const [runningPipeline, setRunningPipeline] = useState(false);
  const [runningKeyframes, setRunningKeyframes] = useState(false);
  const [vaultOpen, setVaultOpen] = useState(false);
  const [vaultSeedNode, setVaultSeedNode] = useState(null);

  const [panDrag, setPanDrag] = useState(null);
  const [nodeDrag, setNodeDrag] = useState(null);
  const [wireDrag, setWireDrag] = useState(null);

  graphRef.current = graph;
  tasksRef.current = tasks;

  const scheduleSaveGraph = useCallback(nextGraph => {
    if (!projectId) return;
    clearTimeout(saveTimerRef.current);
    saveTimerRef.current = setTimeout(async () => {
      setSaving(true);
      try {
        await matrixApi(`/api/remix/projects/${projectId}/canvas`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ graph: nextGraph }),
        });
      } catch (_) {
      } finally {
        setSaving(false);
      }
    }, 800);
  }, [projectId]);

  const mutateGraph = useCallback((updater, { persist = true } = {}) => {
    setGraph(prev => {
      const next = updater(structuredClone(prev));
      if (persist) scheduleSaveGraph(next);
      return next;
    });
  }, [scheduleSaveGraph]);

  const loadCanvas = useCallback(async ({ rebuild = false } = {}) => {
    if (!projectId) return;
    setLoading(true);
    try {
      const res = await matrixApi(`/api/remix/projects/${projectId}/canvas${rebuild ? "?rebuild=true" : ""}`);
      if (res.graph) {
        const nextNodes = Array.isArray(res.graph.nodes) ? res.graph.nodes : [];
        setGraph({
          version: 1,
          viewport: res.graph.viewport || { x: 24, y: 16, zoom: 0.74 },
          nodes: nextNodes,
          edges: Array.isArray(res.graph.edges) ? res.graph.edges : [],
        });
        setSelectedNodeId(prev => (nextNodes.some(n => n.id === prev) ? prev : (nextNodes.find(n => n.type === "video_gen")?.id || nextNodes[0]?.id || "")));
      }
      if (Array.isArray(res.tasks)) {
        setTasks(res.tasks);
      }
      if (rebuild) {
        matrixToast("已按当前最新分镜重新构建横向故事板画布！", "ok", 2600);
      }
    } catch (e) {
      matrixToast("加载画布失败：" + e.message, "err");
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    loadCanvas({ rebuild: false });
    return () => clearTimeout(saveTimerRef.current);
  }, [projectId, loadCanvas]);

  // 当用户后配了渠道（如先开画布后配即梦）时，自动把未绑定渠道或残留跨厂商模型的节点同步为新渠道与对应模型
  useEffect(() => {
    if (!readyChannels.length || !graph.nodes?.length) return;
    const defV = channels.find(c => c.id === settings?.resolved?.mediagen?.default_video_channel_id && c.ready) || readyChannels[0];
    const defI = channels.find(c => c.id === settings?.resolved?.mediagen?.default_image_channel_id && c.ready) || readyChannels[0];
    let changed = false;
    const nextNodes = graph.nodes.map(n => {
      if (n.type !== "video_gen" && n.type !== "image_gen") return n;
      const nd = n.data || {};
      const boundCh = channels.find(c => c.id === nd.channel_id && c.ready);
      const targetCh = boundCh || (n.type === "image_gen" ? defI : defV);
      if (!targetCh) return n;
      const effModel = resolveNodeEffectiveModel(n, targetCh, presets);
      const effDur = n.type === "video_gen" ? clampDurationForProvider(nd.duration_sec, targetCh.provider_type) : nd.duration_sec;
      const needsFix = (
        nd.channel_id !== targetCh.id ||
        nd.provider_type !== targetCh.provider_type ||
        (nd.model || "") !== effModel ||
        (n.type === "video_gen" && Number(nd.duration_sec || 5) !== Number(effDur))
      );
      if (!needsFix) return n;
      changed = true;
      return {
        ...n,
        data: {
          ...nd,
          channel_id: targetCh.id,
          provider_type: targetCh.provider_type,
          model: effModel,
          ...(n.type === "video_gen" ? { duration_sec: effDur } : {}),
        },
      };
    });
    if (changed) {
      mutateGraph(g => ({ ...g, nodes: nextNodes }), { persist: true });
    }
  }, [readyChannels, channels, presets, settings?.resolved?.mediagen?.default_video_channel_id, settings?.resolved?.mediagen?.default_image_channel_id, graph.nodes.length, mutateGraph]);

  useEffect(() => {
    if (!projectId) return undefined;
    const onGenEvt = e => {
      const t = e.detail;
      if (!t || Number(t.project_id) !== Number(projectId)) return;
      setTasks(prev => {
        const exists = prev.some(x => x.id === t.id);
        return exists ? prev.map(x => (x.id === t.id ? t : x)) : [t, ...prev];
      });
      if (t.status === "completed" && (t.node_id || t.scene_id)) {
        // 两段式「先出首帧关键帧图」完成：自动挂入对应视频节点的 first_frame 槽位，直接呈现在画布卡片上供验脸确认
        if (t.node_id && String(t.node_id).endsWith("__kf") && t.kind === "image" && t.output_path) {
          const targetId = String(t.node_id).slice(0, -4);
          mutateGraph(g => {
            g.nodes = (g.nodes || []).map(n => {
              if (n.id !== targetId) return n;
              const curRefs = Array.isArray(n.data?.ref_inputs) ? [...n.data.ref_inputs] : [];
              const nextRefs = [
                {
                  role: "first_frame",
                  path: t.output_path,
                  name: "AI首帧关键帧",
                  preview_url: t.media_url || `/api/remix/mediagen/tasks/${t.id}/media`,
                  task_id: t.id,
                },
                ...curRefs.filter(r => r.role !== "first_frame"),
              ].slice(0, 12);
              return { ...n, data: { ...(n.data || {}), ref_inputs: nextRefs } };
            });
            return g;
          });
          return;
        }
        mutateGraph(g => {
          g.nodes = (g.nodes || []).map(n => {
            const matchByNode = t.node_id && n.id === t.node_id;
            const matchByScene = !t.node_id && t.scene_id && n.data?.scene_id === t.scene_id && n.type === (t.kind === "image" ? "image_gen" : "video_gen");
            if (matchByNode || matchByScene) {
              return {
                ...n,
                data: {
                  ...n.data,
                  active_task_id: t.id,
                  output_path: t.output_path || n.data?.output_path || "",
                  tail_frame_path: t.tail_frame_path || n.data?.tail_frame_path || "",
                  use_native_audio: Boolean(t.generate_audio && t.has_audio),
                },
              };
            }
            return n;
          });
          return g;
        });
      }
    };
    window.addEventListener("creatorhub:sse:remix_gen_updated", onGenEvt);
    return () => window.removeEventListener("creatorhub:sse:remix_gen_updated", onGenEvt);
  }, [projectId, mutateGraph]);

  useEffect(() => {
    if (!panDrag && !nodeDrag && !wireDrag) return undefined;
    const onMove = e => {
      const curVp = graphRef.current?.viewport || { x: 0, y: 0, zoom: 1 };
      if (panDrag) {
        const dx = e.clientX - panDrag.startX;
        const dy = e.clientY - panDrag.startY;
        mutateGraph(g => {
          g.viewport = { ...g.viewport, x: panDrag.origX + dx, y: panDrag.origY + dy };
          return g;
        }, { persist: false });
      } else if (nodeDrag) {
        const z = Math.max(0.25, Number(curVp.zoom || 1));
        const dx = (e.clientX - nodeDrag.startX) / z;
        const dy = (e.clientY - nodeDrag.startY) / z;
        mutateGraph(g => {
          g.nodes = (g.nodes || []).map(n =>
            n.id === nodeDrag.nodeId
              ? { ...n, x: Math.round(nodeDrag.origX + dx), y: Math.round(nodeDrag.origY + dy) }
              : n
          );
          return g;
        }, { persist: false });
      } else if (wireDrag && stageRef.current) {
        const rect = stageRef.current.getBoundingClientRect();
        const z = Math.max(0.25, Number(curVp.zoom || 1));
        const cx = (e.clientX - rect.left - (curVp.x || 0)) / z;
        const cy = (e.clientY - rect.top - (curVp.y || 0)) / z;
        setWireDrag(prev => (prev ? { ...prev, curX: cx, curY: cy } : null));
      }
    };
    const onUp = () => {
      if (panDrag || nodeDrag) scheduleSaveGraph(graphRef.current);
      setPanDrag(null);
      setNodeDrag(null);
      setWireDrag(null);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
  }, [panDrag, nodeDrag, wireDrag, mutateGraph, scheduleSaveGraph]);

  useEffect(() => {
    const el = stageRef.current;
    if (!el) return undefined;
    const onWheel = e => {
      if (e.target.closest?.("textarea, .rx-cv-clip-list")) return;
      e.preventDefault();
      const rect = el.getBoundingClientRect();
      const curVp = graphRef.current?.viewport || { x: 24, y: 16, zoom: 0.74 };
      const curZoom = Number(curVp.zoom || 0.74);
      const factor = e.deltaY < 0 ? 1.09 : 0.92;
      const nextZoom = Math.max(0.35, Math.min(1.65, Number((curZoom * factor).toFixed(3))));
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      const worldX = (mx - (curVp.x || 0)) / curZoom;
      const worldY = (my - (curVp.y || 0)) / curZoom;
      mutateGraph(g => {
        g.viewport = {
          x: Math.round(mx - worldX * nextZoom),
          y: Math.round(my - worldY * nextZoom),
          zoom: nextZoom,
        };
        return g;
      }, { persist: false });
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [mutateGraph]);

  useEffect(() => {
    const onKey = e => {
      if ((e.key === "Delete" || e.key === "Backspace") && selectedEdgeId) {
        const tag = (document.activeElement?.tagName || "").toLowerCase();
        if (tag === "input" || tag === "textarea") return;
        mutateGraph(g => {
          g.edges = (g.edges || []).filter(ed => ed.id !== selectedEdgeId);
          return g;
        });
        setSelectedEdgeId("");
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [selectedEdgeId, mutateGraph]);

  const nodes = graph.nodes || [];
  const edges = graph.edges || [];
  const vp = graph.viewport || { x: 24, y: 16, zoom: 0.74 };

  const nodesById = useMemo(() => {
    const map = {};
    nodes.forEach(n => { map[n.id] = n; });
    return map;
  }, [nodes]);

  const tasksByNode = useMemo(() => {
    const map = {};
    tasks.forEach(t => {
      if (t.node_id) {
        if (!map[t.node_id]) map[t.node_id] = [];
        map[t.node_id].push(t);
      }
    });
    return map;
  }, [tasks]);

  const getNodeTasks = useCallback(node => {
    if (!node) return [];
    const direct = tasksByNode[node.id] || [];
    if (direct.length) return direct;
    if (node.data?.scene_id) {
      const wantKind = node.type === "image_gen" ? "image" : "video";
      return tasks.filter(t => t.scene_id === node.data.scene_id && t.kind === wantKind);
    }
    return [];
  }, [tasksByNode, tasks]);

  const getActiveTaskForNode = useCallback(node => {
    const list = getNodeTasks(node);
    if (node?.data?.active_task_id) {
      const hit = list.find(t => Number(t.id) === Number(node.data.active_task_id));
      if (hit) return hit;
    }
    return list.find(t => t.status === "completed") || list[0] || null;
  }, [getNodeTasks]);

  const patchNodeData = useCallback((nodeId, updater) => {
    mutateGraph(g => {
      g.nodes = (g.nodes || []).map(n =>
        n.id === nodeId ? { ...n, data: updater({ ...(n.data || {}) }) } : n
      );
      return g;
    });
  }, [mutateGraph]);

  // 自动收集节点直传参考图 + 上游连线（含资产图与特征锁定词 Prompt DNA）+ 全局画风总纲
  const resolveUpstreamInputs = useCallback((node, currentGraph, currentTasks) => {
    const gNodes = currentGraph.nodes || [];
    const gEdges = currentGraph.edges || [];
    const byId = Object.fromEntries(gNodes.map(n => [n.id, n]));
    const inEdges = gEdges.filter(e => e.target === node.id);

    const styleSnippets = [];
    const dnaSnippets = [];
    const directRefs = Array.isArray(node?.data?.ref_inputs)
      ? node.data.ref_inputs.filter(r => r && (r.path || r.url)).map(r => ({
          role: r.role || "image_ref",
          path: r.path || "",
          url: r.url || "",
          label: r.name || "参考素材",
          preview_url: r.preview_url || "",
          source: "direct",
        }))
      : [];
    const hasDirectFirst = directRefs.some(r => r.role === "first_frame");
    const hasDirectLast = directRefs.some(r => r.role === "last_frame");
    const refInputs = [...directRefs];
    const globalHub = gNodes.find(n => n.type === "script_hub");
    if (globalHub?.data?.style_prompt) {
      styleSnippets.push(globalHub.data.style_prompt.trim());
    }

    for (const edge of inEdges) {
      const src = byId[edge.source];
      if (!src) continue;
      if (src.type === "script_hub" && src.data?.style_prompt) {
        if (!styleSnippets.includes(src.data.style_prompt.trim())) {
          styleSnippets.push(src.data.style_prompt.trim());
        }
        continue;
      }
      if (src.type === "asset_ref") {
        const dna = String(src.data?.prompt_dna || "").trim();
        if (dna && !dnaSnippets.includes(dna)) {
          dnaSnippets.push(dna);
        }
        if (src.data?.path) {
          let role = src.data.role || "image_ref";
          if (edge.targetPort === "first_frame") role = "first_frame";
          else if (edge.targetPort === "last_frame") role = "last_frame";
          if (!((role === "first_frame" && hasDirectFirst) || (role === "last_frame" && hasDirectLast))) {
            refInputs.push({ role, path: src.data.path, label: src.data.title || "参考资产", source: "wire" });
          }
        }
        continue;
      }
      if (src.type === "image_gen") {
        const srcTask = currentTasks.find(t => Number(t.id) === Number(src.data?.active_task_id))
          || currentTasks.find(t => t.node_id === src.id && t.status === "completed");
        const imgPath = srcTask?.output_path || src.data?.output_path || "";
        if (imgPath && isRealMediaPath(imgPath)) {
          const role = edge.targetPort === "last_frame"
            ? "last_frame"
            : (edge.targetPort === "refs_in" ? "image_ref" : "first_frame");
          if ((role === "first_frame" && hasDirectFirst) || (role === "last_frame" && hasDirectLast)) continue;
          refInputs.push({ role, path: imgPath, label: src.data?.title || "生图", source: "wire" });
        }
        continue;
      }
      if (src.type === "video_gen") {
        const srcTask = currentTasks.find(t => Number(t.id) === Number(src.data?.active_task_id))
          || currentTasks.find(t => t.node_id === src.id && t.status === "completed");
        if (edge.sourcePort === "tail_frame") {
          const tailPath = srcTask?.tail_frame_path || src.data?.tail_frame_path || "";
          if (tailPath) {
            const role = edge.targetPort === "last_frame"
              ? "last_frame"
              : (edge.targetPort === "refs_in" ? "image_ref" : "first_frame");
            if ((role === "first_frame" && hasDirectFirst) || (role === "last_frame" && hasDirectLast)) continue;
            refInputs.push({ role, path: tailPath, label: `${src.data?.title || "上镜"}·尾帧`, source: "wire" });
          }
        } else {
          const vidPath = srcTask?.output_path || src.data?.output_path || "";
          if (vidPath && isRealMediaPath(vidPath)) {
            refInputs.push({ role: "video_ref", path: vidPath, label: src.data?.title || "参考视频", source: "wire" });
          }
        }
      }
    }

    return {
      styleHint: styleSnippets.join("；"),
      assetDnaHint: dnaSnippets.join("；"),
      refInputs: refInputs.slice(0, 12),
    };
  }, []);

  const handleRunNode = useCallback(async (node, { forceRegenerate = false, silent = false } = {}) => {
    if (!readyChannels.length) {
      matrixToast("请先配置至少一个 AI 视频/生图渠道（即梦 / 可灵 / MiniMax H3 / 中转）", "info", 4200);
      onOpenSettings?.();
      return null;
    }
    const nd = node.data || {};
    const kind = node.type === "image_gen" ? "image" : "video";
    const { styleHint, assetDnaHint, refInputs } = resolveUpstreamInputs(node, graphRef.current, tasksRef.current);
    const basePrompt = (nd.prompt || "").trim() || (nd.narration || "").trim() || (nd.title || "").trim();
    if (!basePrompt) {
      if (!silent) matrixToast(`节点「${nd.title || node.id}」提示词为空`, "info");
      return null;
    }
    const promptParts = [];
    if (assetDnaHint && !basePrompt.includes(assetDnaHint)) promptParts.push(assetDnaHint);
    promptParts.push(basePrompt);
    if (styleHint && !basePrompt.includes(styleHint)) promptParts.push(styleHint);
    const finalPrompt = promptParts.join("。");

    const chosenCh = channels.find(c => c.id === nd.channel_id && c.ready) || readyChannels[0];
    const effModel = resolveNodeEffectiveModel(node, chosenCh, presets);
    const effDur = kind === "video" ? clampDurationForProvider(nd.duration_sec, chosenCh?.provider_type) : Number(nd.duration_sec || 5);

    try {
      const res = await matrixApi("/api/remix/mediagen/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          project_id: Number(projectId),
          scene_id: nd.scene_id || "",
          node_id: node.id,
          kind,
          channel_id: chosenCh?.id || "",
          model: effModel,
          prompt: finalPrompt,
          negative_prompt: nd.negative_prompt || "",
          aspect_ratio: nd.aspect_ratio || spec?.canvas?.aspect || "9:16",
          duration_sec: effDur,
          resolution: nd.resolution || "",
          generate_audio: Boolean(nd.generate_audio),
          ref_inputs: refInputs.map(r => ({ role: r.role, path: r.path })),
          force_regenerate: forceRegenerate,
          auto_apply_scene: false,
        }),
      });
      if (res.task) {
        setTasks(prev => {
          const exists = prev.some(x => x.id === res.task.id);
          return exists ? prev.map(x => (x.id === res.task.id ? res.task : x)) : [res.task, ...prev];
        });
        if (res.task.status === "completed") {
          patchNodeData(node.id, d => {
            d.active_task_id = res.task.id;
            d.output_path = res.task.output_path || d.output_path;
            d.tail_frame_path = res.task.tail_frame_path || d.tail_frame_path;
            return d;
          });
          if (!silent) matrixToast(`节点「${nd.title}」命中本地缓存，0 费用复用完成！`, "ok", 2800);
        } else if (!silent) {
          matrixToast(`已向 ${chosenCh?.name} 提交「${nd.title}」…`, "ok", 2800);
        }
        return res.task;
      }
    } catch (e) {
      if (!silent) matrixToast(`节点「${nd.title}」提交失败：${e.message}`, "err", 5000);
    }
    return null;
  }, [readyChannels, channels, projectId, spec?.canvas?.aspect, onOpenSettings, resolveUpstreamInputs, patchNodeData]);

  // 两段式阶段一：为单个视频节点先生成低成本首帧关键帧图（自动融合角色/场景资产），满意后再图生视频
  const handleGenerateKeyframeForNode = useCallback(async (node, { forceRegenerate = false, silent = false } = {}) => {
    if (!readyChannels.length) {
      matrixToast("请先配置至少一个支持生图的 AI 渠道（即梦 / Seedream / MiniMax / 可灵）", "info", 4200);
      onOpenSettings?.();
      return null;
    }
    const nd = node.data || {};
    const { styleHint, assetDnaHint, refInputs } = resolveUpstreamInputs(node, graphRef.current, tasksRef.current);
    const basePrompt = (nd.prompt || "").trim() || (nd.narration || "").trim() || (nd.title || "").trim();
    if (!basePrompt) {
      if (!silent) matrixToast(`节点「${nd.title || node.id}」提示词为空`, "info");
      return null;
    }
    const parts = [];
    if (assetDnaHint && !basePrompt.includes(assetDnaHint)) parts.push(assetDnaHint);
    parts.push(basePrompt);
    if (styleHint && !basePrompt.includes(styleHint)) parts.push(styleHint);
    const kfPrompt = parts.join("。");

    const defImgCh =
      channels.find(c => c.id === settings?.resolved?.mediagen?.default_image_channel_id && c.ready) ||
      channels.find(c => c.id === nd.channel_id && c.ready && c.default_image_model) ||
      readyChannels[0];
    const effImgModel = (defImgCh?.default_image_model || "").trim();
    const assetRefsOnly = refInputs.filter(r => r.role === "image_ref" || r.role === "subject_ref");

    try {
      const res = await matrixApi("/api/remix/mediagen/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          project_id: Number(projectId),
          scene_id: nd.scene_id || "",
          node_id: `${node.id}__kf`,
          kind: "image",
          channel_id: defImgCh?.id || "",
          model: effImgModel,
          prompt: kfPrompt,
          negative_prompt: nd.negative_prompt || "",
          aspect_ratio: nd.aspect_ratio || spec?.canvas?.aspect || "9:16",
          ref_inputs: assetRefsOnly.map(r => ({ role: r.role, path: r.path })),
          force_regenerate: forceRegenerate,
          auto_apply_scene: false,
        }),
      });
      if (res.task) {
        setTasks(prev => {
          const exists = prev.some(x => x.id === res.task.id);
          return exists ? prev.map(x => (x.id === res.task.id ? res.task : x)) : [res.task, ...prev];
        });
        if (res.task.status === "completed" && res.task.output_path) {
          patchNodeData(node.id, d => {
            const cur = Array.isArray(d.ref_inputs) ? [...d.ref_inputs] : [];
            d.ref_inputs = [
              {
                role: "first_frame",
                path: res.task.output_path,
                name: "AI首帧关键帧",
                preview_url: res.task.media_url || `/api/remix/mediagen/tasks/${res.task.id}/media`,
                task_id: res.task.id,
              },
              ...cur.filter(r => r.role !== "first_frame"),
            ].slice(0, 12);
            return d;
          });
          if (!silent) matrixToast(`「${nd.title}」首帧图命中缓存，已挂载就绪！`, "ok", 2600);
        } else if (!silent) {
          matrixToast(`正在用 ${defImgCh?.name} 生成「${nd.title}」首帧图，完成后自动挂入首帧槽…`, "ok", 3000);
        }
        return res.task;
      }
    } catch (e) {
      if (!silent) matrixToast(`首帧生图失败：${e.message}`, "err", 4800);
    }
    return null;
  }, [readyChannels, channels, settings?.resolved?.mediagen?.default_image_channel_id, projectId, spec?.canvas?.aspect, onOpenSettings, resolveUpstreamInputs, patchNodeData]);

  // 两段式批量出全片首帧图：一次性把所有未定帧的视频镜头先出静态首帧图，方便统一核对人脸/服化道后再转视频
  const handleBatchGenerateKeyframes = async () => {
    if (!readyChannels.length) {
      onOpenSettings?.();
      return;
    }
    const vidNodes = nodes.filter(n => n.type === "video_gen");
    const todo = vidNodes.filter(n => {
      const at = getActiveTaskForNode(n);
      const hasVid = Boolean(at && at.status === "completed" && at.output_path);
      const hasFirst = Array.isArray(n.data?.ref_inputs) && n.data.ref_inputs.some(r => r.role === "first_frame" && r.path);
      return !hasVid && !hasFirst;
    });
    if (!todo.length) {
      matrixToast("所有待生视频镜头都已有首帧图或成片！可直接点「运行全画布」批量图生视频", "info", 3800);
      return;
    }
    setRunningKeyframes(true);
    try {
      matrixToast(`开始为 ${todo.length} 个镜头批量生成首帧关键帧图（先核对人物/场景一致性再转视频）…`, "ok", 3800);
      await Promise.all(todo.map(n => handleGenerateKeyframeForNode(n, { forceRegenerate: false, silent: true })));
    } finally {
      setRunningKeyframes(false);
    }
  };

  // 将资产库里的「角色/产品/场景」挂为画布资产节点，并可选一键复用到全部分镜
  const attachVaultAsset = useCallback((asset, { wireAll = false } = {}) => {
    if (!asset) return;
    let targetAssetNodeId = "";
    let wiredCount = 0;
    mutateGraph(g => {
      const curNodes = g.nodes || [];
      const curEdges = g.edges || [];
      const existing = curNodes.find(n => n.type === "asset_ref" && Number(n.data?.asset_id) === Number(asset.id));
      if (existing) {
        targetAssetNodeId = existing.id;
        existing.data = {
          ...existing.data,
          asset_id: asset.id,
          asset_kind: asset.kind || "character",
          title: asset.name || existing.data?.title || "参考资产",
          role: "image_ref",
          path: asset.image_path || existing.data?.path || "",
          preview_url: asset.preview_url || existing.data?.preview_url || "",
          prompt_dna: asset.prompt_dna || "",
          voice_uri: asset.voice_uri || "",
        };
      } else {
        const topRowCount = curNodes.filter(n => n.type === "script_hub" || n.type === "asset_ref").length;
        const emptyPlaceholder = curNodes.find(n => n.type === "asset_ref" && !n.data?.path && !n.data?.asset_id && !n.data?.prompt_dna);
        if (emptyPlaceholder) {
          targetAssetNodeId = emptyPlaceholder.id;
          emptyPlaceholder.data = {
            ...emptyPlaceholder.data,
            asset_id: asset.id,
            asset_kind: asset.kind || "character",
            title: asset.name,
            role: "image_ref",
            path: asset.image_path || "",
            preview_url: asset.preview_url || "",
            prompt_dna: asset.prompt_dna || "",
            voice_uri: asset.voice_uri || "",
          };
        } else {
          targetAssetNodeId = `n_asset_${asset.id}_${Date.now().toString(36).slice(-4)}`;
          curNodes.push({
            id: targetAssetNodeId,
            type: "asset_ref",
            x: 40 + topRowCount * 320,
            y: 24,
            data: {
              asset_id: asset.id,
              asset_kind: asset.kind || "character",
              title: asset.name,
              role: "image_ref",
              path: asset.image_path || "",
              preview_url: asset.preview_url || "",
              prompt_dna: asset.prompt_dna || "",
              voice_uri: asset.voice_uri || "",
            },
          });
        }
      }
      if (wireAll && targetAssetNodeId) {
        curNodes.forEach(tn => {
          if (tn.type !== "video_gen" && tn.type !== "image_gen") return;
          const tPort = tn.type === "image_gen" ? "ref_in" : "refs_in";
          const dup = curEdges.some(e => e.source === targetAssetNodeId && e.target === tn.id && e.targetPort === tPort);
          if (!dup) {
            curEdges.push({
              id: `e_va_${targetAssetNodeId}_${tn.id}`,
              source: targetAssetNodeId,
              sourcePort: "asset",
              target: tn.id,
              targetPort: tPort,
            });
          }
          wiredCount += 1;
        });
      }
      g.nodes = curNodes;
      g.edges = curEdges;
      return g;
    });
    if (targetAssetNodeId) {
      setSelectedNodeId(targetAssetNodeId);
      setInspectorOpen(true);
    }
    if (wireAll) {
      matrixToast(`已将「${asset.name}」挂成画布节点并复用到全部 ${wiredCount} 个镜头！`, "ok", 3200);
    } else {
      matrixToast(`已将资产「${asset.name}」挂入画布，可拖线复用到任意镜头`, "ok", 2600);
    }
  }, [mutateGraph]);

  // 对画布上任意 asset_ref 节点一键连入或取消连入全部生成镜头
  const wireAssetNodeToAll = useCallback((assetNodeId, { disconnect = false } = {}) => {
    let count = 0;
    mutateGraph(g => {
      const curNodes = g.nodes || [];
      let curEdges = g.edges || [];
      if (disconnect) {
        const before = curEdges.length;
        curEdges = curEdges.filter(e => e.source !== assetNodeId);
        count = before - curEdges.length;
      } else {
        curNodes.forEach(tn => {
          if (tn.type !== "video_gen" && tn.type !== "image_gen") return;
          const tPort = tn.type === "image_gen" ? "ref_in" : "refs_in";
          if (!curEdges.some(e => e.source === assetNodeId && e.target === tn.id && e.targetPort === tPort)) {
            curEdges.push({
              id: `e_va_${assetNodeId}_${tn.id}`,
              source: assetNodeId,
              sourcePort: "asset",
              target: tn.id,
              targetPort: tPort,
            });
          }
          count += 1;
        });
      }
      g.edges = curEdges;
      return g;
    });
    matrixToast(
      disconnect ? `已断开该资产的 ${count} 条镜头复用连线` : `已将该资产一键复用到全部 ${count} 个生成镜头！`,
      "ok",
      2600
    );
  }, [mutateGraph]);

  const handleRunConnectedPipeline = async () => {
    if (!readyChannels.length) {
      onOpenSettings?.();
      return;
    }
    const genNodes = nodes.filter(n => n.type === "image_gen" || n.type === "video_gen");
    if (!genNodes.length) {
      matrixToast("画布上还没有可运行的 AI 生图或生视频节点", "info");
      return;
    }
    setRunningPipeline(true);
    try {
      const remaining = new Map(genNodes.map(n => [n.id, n]));
      const completedIds = new Set(
        genNodes
          .filter(n => {
            const at = getActiveTaskForNode(n);
            return at && at.status === "completed" && at.output_path;
          })
          .map(n => n.id)
      );
      const todoIds = genNodes.filter(n => !completedIds.has(n.id)).map(n => n.id);
      if (!todoIds.length) {
        matrixToast("所有生成节点均已有成片！如需重绘请选中节点点击「重新抽卡」", "info", 3800);
        return;
      }

      const todoSet = new Set(todoIds);
      const waitTaskFinished = async (taskId, maxMs = 420000) => {
        const t0 = Date.now();
        while (Date.now() - t0 < maxMs) {
          const hit = tasksRef.current.find(x => Number(x.id) === Number(taskId));
          if (hit && !ACTIVE_GEN.has(hit.status)) return hit;
          await new Promise(r => setTimeout(r, 2000));
        }
        return null;
      };

      matrixToast(`开始按连线顺序生成 ${todoIds.length} 个待生节点…`, "ok", 3600);
      let guard = 0;
      while (todoSet.size > 0 && guard < 24) {
        guard += 1;
        const readyBatch = [...todoSet].filter(nid => {
          const deps = (graphRef.current.edges || [])
            .filter(e => e.target === nid && (e.targetPort === "first_frame" || e.targetPort === "last_frame" || e.targetPort === "refs_in" || e.targetPort === "ref_in"))
            .map(e => e.source)
            .filter(srcId => todoSet.has(srcId));
          return deps.length === 0;
        });
        const batchIds = readyBatch.length ? readyBatch : [[...todoSet][0]];
        const launched = await Promise.all(
          batchIds.map(async nid => {
            const nodeObj = (graphRef.current.nodes || []).find(x => x.id === nid) || remaining.get(nid);
            const task = await handleRunNode(nodeObj, { forceRegenerate: false, silent: true });
            return { nid, task };
          })
        );
        batchIds.forEach(nid => todoSet.delete(nid));
        const hasPendingDownstream = [...todoSet].some(downId =>
          (graphRef.current.edges || []).some(e => e.target === downId && batchIds.includes(e.source))
        );
        if (hasPendingDownstream) {
          await Promise.all(
            launched
              .filter(item => item.task && ACTIVE_GEN.has(item.task.status))
              .map(item => waitTaskFinished(item.task.id))
          );
        }
      }
      matrixToast("画布流水线已全部调度完成！", "ok", 3500);
    } finally {
      setRunningPipeline(false);
    }
  };

  const handleOptimizeNodePrompt = async node => {
    setOptNodeId(node.id);
    try {
      const nd = node.data || {};
      const ch = channels.find(c => c.id === nd.channel_id) || readyChannels[0];
      const { styleHint, assetDnaHint, refInputs } = resolveUpstreamInputs(node, graphRef.current, tasksRef.current);
      const res = await matrixApi("/api/remix/mediagen/optimize-prompt", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          shot_guide: nd.prompt || "",
          narration_text: nd.narration || "",
          role: nd.title || "",
          style_hint: [assetDnaHint, styleHint].filter(Boolean).join("；"),
          provider_type: ch?.provider_type || nd.provider_type || "volcengine_jimeng",
          kind: node.type === "image_gen" ? "image" : "video",
          has_ref_image: refInputs.length > 0,
          aspect_ratio: nd.aspect_ratio || spec?.canvas?.aspect || "9:16",
          duration_sec: Number(nd.duration_sec || 5),
        }),
      });
      if (res.prompt) {
        patchNodeData(node.id, d => { d.prompt = res.prompt; return d; });
        matrixToast("已润色为电影级画面提示词", "ok", 2200);
      }
    } catch (e) {
      matrixToast("润色失败：" + e.message, "err");
    } finally {
      setOptNodeId("");
    }
  };

  const handleCloneCompareNode = node => {
    const newId = `${node.type}_${Date.now().toString(36).slice(-5)}`;
    const altCh = readyChannels.find(c => c.id !== node.data?.channel_id) || readyChannels[0] || null;
    const clone = structuredClone(node);
    clone.id = newId;
    clone.x = Number(node.x || 0) + 28;
    clone.y = Number(node.y || 0) + 260;
    clone.data = {
      ...clone.data,
      title: `${(node.data?.title || "镜头").slice(0, 14)} · 对比`,
      active_task_id: null,
      output_path: "",
      tail_frame_path: "",
      ...(altCh ? {
        channel_id: altCh.id,
        provider_type: altCh.provider_type,
        model: node.type === "image_gen" ? altCh.default_image_model : altCh.default_video_model,
      } : {}),
    };
    mutateGraph(g => {
      g.nodes.push(clone);
      (g.edges || []).filter(e => e.target === node.id).forEach((e, i) => {
        g.edges.push({
          id: `e_dup_${newId}_${i}`,
          source: e.source,
          sourcePort: e.sourcePort,
          target: newId,
          targetPort: e.targetPort,
        });
      });
      return g;
    });
    setSelectedNodeId(newId);
    setInspectorOpen(true);
    matrixToast("已克隆对比节点并切换对照模型，可并行抽卡对比！", "ok", 3000);
  };

  const addNewNode = type => {
    const defV = channels.find(c => c.id === settings?.resolved?.mediagen?.default_video_channel_id) || readyChannels[0] || channels[0];
    const defI = channels.find(c => c.id === settings?.resolved?.mediagen?.default_image_channel_id) || readyChannels[0] || channels[0];
    const nid = `n_${type}_${Date.now().toString(36).slice(-5)}`;
    const baseX = Math.round((220 - (vp.x || 0)) / Math.max(0.4, vp.zoom || 1) + (nodes.length % 3) * 32);
    const baseY = Math.round((120 - (vp.y || 0)) / Math.max(0.4, vp.zoom || 1) + (nodes.length % 4) * 36);
    let nodeObj;
    if (type === "asset_ref") {
      nodeObj = {
        id: nid, type: "asset_ref", x: baseX, y: baseY,
        data: { title: "参考资产", role: "image_ref", path: "", preview_url: "" },
      };
    } else if (type === "image_gen") {
      nodeObj = {
        id: nid, type: "image_gen", x: baseX, y: baseY,
        data: {
          title: `AI 生图 ${nodes.filter(n => n.type === "image_gen").length + 1}`,
          prompt: "",
          channel_id: defI?.id || "",
          provider_type: defI?.provider_type || "volcengine_jimeng",
          model: defI?.default_image_model || "jimeng_t2i_v30",
          aspect_ratio: spec?.canvas?.aspect || "9:16",
          active_task_id: null,
          output_path: "",
        },
      };
    } else {
      nodeObj = {
        id: nid, type: "video_gen", x: baseX, y: baseY,
        data: {
          title: `AI 镜头 ${nodes.filter(n => n.type === "video_gen").length + 1}`,
          scene_id: "",
          narration: "",
          prompt: "",
          channel_id: defV?.id || "",
          provider_type: defV?.provider_type || "volcengine_jimeng",
          model: defV?.default_video_model || "jimeng_t2v_v30",
          aspect_ratio: spec?.canvas?.aspect || "9:16",
          duration_sec: defV?.default_duration || 5,
          resolution: defV?.default_resolution || "",
          generate_audio: Boolean(defV?.default_generate_audio),
          active_task_id: null,
          output_path: "",
          tail_frame_path: "",
          use_native_audio: false,
        },
      };
    }
    mutateGraph(g => { g.nodes.push(nodeObj); return g; });
    setSelectedNodeId(nid);
    setInspectorOpen(true);
  };

  const deleteNode = nid => {
    mutateGraph(g => {
      g.nodes = (g.nodes || []).filter(n => n.id !== nid);
      g.edges = (g.edges || []).filter(e => e.source !== nid && e.target !== nid);
      return g;
    });
    if (selectedNodeId === nid) setSelectedNodeId("");
  };

  const autoLayoutCanvas = () => {
    mutateGraph(g => {
      const topRow = [];
      const imgNodes = [];
      const vidNodes = [];
      const outNodes = [];
      (g.nodes || []).forEach(n => {
        if (n.type === "script_hub") topRow.unshift(n);
        else if (n.type === "asset_ref") topRow.push(n);
        else if (n.type === "image_gen") imgNodes.push(n);
        else if (n.type === "video_gen") vidNodes.push(n);
        else outNodes.push(n);
      });
      const perRow = 3;
      const colStep = 320;
      const rowStep = 304;
      const startY = 272;
      topRow.forEach((n, i) => { n.x = 40 + i * colStep; n.y = 24; });
      imgNodes.forEach((n, i) => { n.x = 40 + (topRow.length + i) * colStep; n.y = 24; });
      vidNodes.forEach((n, i) => {
        n.x = 40 + (i % perRow) * colStep;
        n.y = startY + Math.floor(i / perRow) * rowStep;
      });
      const nVid = vidNodes.length;
      const rem = nVid % perRow;
      const rowsUsed = Math.max(1, Math.ceil(nVid / perRow));
      outNodes.forEach((n, i) => {
        if (i === 0 && nVid > perRow && rem > 0) {
          n.x = 40 + rem * colStep;
          n.y = startY + (rowsUsed - 1) * rowStep;
        } else {
          n.x = 40 + Math.min(perRow, Math.max(1, nVid)) * colStep;
          n.y = startY + i * rowStep;
        }
      });
      g.viewport = { x: 14, y: 24, zoom: 0.72 };
      return g;
    });
    matrixToast("已整理为 3 列紧凑故事板布局", "ok", 1800);
  };

  const fitViewport = () => {
    const box = stageRef.current;
    if (!box || !nodes.length) return;
    const minX = Math.min(...nodes.map(n => Number(n.x || 0)));
    const minY = Math.min(...nodes.map(n => Number(n.y || 0)));
    const maxX = Math.max(...nodes.map(n => Number(n.x || 0) + (NODE_WIDTH[n.type] || 274)));
    const maxY = Math.max(...nodes.map(n => Number(n.y || 0) + (n.type === "compose_out" ? 310 : 250)));
    const contentW = Math.max(300, maxX - minX);
    const contentH = Math.max(220, maxY - minY);
    const padX = 36;
    const padY = 32;
    const availW = Math.max(240, box.clientWidth - padX * 2);
    const availH = Math.max(200, box.clientHeight - padY * 2 - 28);
    const zoom = Math.max(0.38, Math.min(1.0, Math.min(availW / contentW, availH / contentH)));
    const x = Math.round((box.clientWidth - contentW * zoom) / 2 - minX * zoom);
    const y = Math.round((box.clientHeight - 24 - contentH * zoom) / 2 - minY * zoom);
    mutateGraph(g => { g.viewport = { x, y, zoom: Number(zoom.toFixed(2)) }; return g; });
  };

  const handleUploadAssetForNode = async file => {
    const nid = uploadNodeIdRef.current;
    const reqRole = uploadRoleRef.current;
    if (!file || !nid) return;
    const targetNode = nodesById[nid];
    if (!targetNode) return;
    try {
      const fd = new FormData();
      fd.append("file", file);
      const sendRole = targetNode.type === "asset_ref"
        ? (targetNode.data?.role || "image_ref")
        : (reqRole || "image_ref");
      fd.append("role", sendRole);
      const res = await matrixApi("/api/remix/mediagen/upload-ref", { method: "POST", body: fd });
      if (res.path) {
        if (targetNode.type === "asset_ref") {
          patchNodeData(nid, d => {
            d.path = res.path;
            d.name = res.name;
            d.role = res.role || d.role;
            d.preview_url = res.preview_url;
            return d;
          });
          matrixToast(`已载入参考素材「${res.name}」`, "ok", 2200);
        } else {
          const finalRole = res.role || sendRole;
          patchNodeData(nid, d => {
            const cur = Array.isArray(d.ref_inputs) ? [...d.ref_inputs] : [];
            const filtered = (finalRole === "first_frame" || finalRole === "last_frame")
              ? cur.filter(r => r.role !== finalRole)
              : cur;
            filtered.push({
              role: finalRole,
              path: res.path,
              name: res.name,
              preview_url: res.preview_url,
            });
            d.ref_inputs = filtered.slice(0, 12);
            return d;
          });
          const roleZh = finalRole === "first_frame" ? "首帧图" : finalRole === "last_frame" ? "尾帧图" : "参考素材";
          matrixToast(`已挂载${roleZh}「${res.name}」，生成时自动走图生/首尾帧模式！`, "ok", 2600);
        }
      }
    } catch (e) {
      matrixToast("上传参考素材失败：" + e.message, "err");
    } finally {
      uploadRoleRef.current = "";
    }
  };

  const handleSyncToSpec = async ({ renderKind = "" } = {}) => {
    if (!projectId) return;
    setSyncing(true);
    try {
      const res = await matrixApi(`/api/remix/projects/${projectId}/canvas/sync-to-spec`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ graph: graphRef.current }),
      });
      if (res.project) {
        onProjectSynced?.(res.project);
        if (renderKind) {
          matrixToast(`已同步 ${res.applied_count || 0} 段画布镜头并启动${renderKind === "export_jianying" ? "剪映导出" : "高清渲染"}…`, "ok", 3800);
          onSyncAndRender?.(res.project, renderKind);
        } else {
          matrixToast(`已同步回写分镜轨道（${res.applied_count || 0} 段已就绪 / 共 ${res.scenes_count || 0} 镜）`, "ok", 3500);
        }
      }
    } catch (e) {
      matrixToast("同步回写失败：" + e.message, "err", 4800);
    } finally {
      setSyncing(false);
    }
  };

  const startWireFromPort = (e, node, port) => {
    e.stopPropagation();
    const pos = getPortPosition(node, "out", port.id);
    setWireDrag({
      sourceId: node.id,
      sourcePort: port.id,
      tone: port.tone || "acc",
      x1: pos.x,
      y1: pos.y,
      curX: pos.x + 20,
      curY: pos.y,
    });
  };

  const completeWireToPort = (e, targetNode, port) => {
    e.stopPropagation();
    if (!wireDrag || wireDrag.sourceId === targetNode.id) {
      setWireDrag(null);
      return;
    }
    const edgeId = `e_${wireDrag.sourceId}_${wireDrag.sourcePort}_${targetNode.id}_${port.id}`;
    mutateGraph(g => {
      const existing = g.edges || [];
      if (existing.some(ed => ed.source === wireDrag.sourceId && ed.sourcePort === wireDrag.sourcePort && ed.target === targetNode.id && ed.targetPort === port.id)) {
        return g;
      }
      const nextEdges = port.multi
        ? [...existing]
        : existing.filter(ed => !(ed.target === targetNode.id && ed.targetPort === port.id));
      nextEdges.push({
        id: edgeId,
        source: wireDrag.sourceId,
        sourcePort: wireDrag.sourcePort,
        target: targetNode.id,
        targetPort: port.id,
      });
      g.edges = nextEdges;
      return g;
    });
    setWireDrag(null);
  };

  const composeNode = nodes.find(n => n.type === "compose_out");
  const composeClips = useMemo(() => {
    if (!composeNode) return [];
    const srcIds = edges.filter(e => e.target === composeNode.id).map(e => e.source);
    return srcIds
      .map(id => nodesById[id])
      .filter(n => n && (n.type === "video_gen" || n.type === "image_gen" || n.type === "asset_ref"))
      .sort(sortClipsOrder);
  }, [composeNode, edges, nodesById]);

  const readyClipsCount = composeClips.filter(n => {
    const at = getActiveTaskForNode(n);
    return Boolean((at && at.status === "completed" && at.output_path) || (n.data?.output_path && isRealMediaPath(n.data.output_path)) || n.data?.path);
  }).length;

  const selectedNode = nodesById[selectedNodeId] || null;
  const selData = selectedNode?.data || {};
  const selTasks = getNodeTasks(selectedNode);
  const selActiveTask = getActiveTaskForNode(selectedNode);
  const selRunningTask = selTasks.find(t => ACTIVE_GEN.has(t.status));
  const selDoneTasks = selTasks.filter(t => t.status === "completed" && t.media_url);
  const selCh = channels.find(c => c.id === selData.channel_id) || readyChannels[0] || null;
  const selPreset = presets[selCh?.provider_type || selData.provider_type] || {};
  const selUpstream = selectedNode ? resolveUpstreamInputs(selectedNode, graph, tasks) : { styleHint: "", assetDnaHint: "", refInputs: [] };
  const selKfRunningTask = selectedNode ? tasks.find(t => t.node_id === `${selectedNode.id}__kf` && ACTIVE_GEN.has(t.status)) : null;
  const selModelsList = selectedNode?.type === "image_gen" ? (selPreset.image_models || []) : (selPreset.video_models || []);
  const selEffectiveModel = resolveNodeEffectiveModel(selectedNode, selCh, presets);
  const selAllowedDurations = getAllowedDurations(selCh?.provider_type || selData.provider_type);
  const selEffectiveDur = clampDurationForProvider(selData.duration_sec, selCh?.provider_type || selData.provider_type);

  return (
    <div className="rx-canvas-shell">
      <input
        ref={assetFileInputRef}
        type="file"
        accept="image/*,video/*,audio/*"
        style={{ display: "none" }}
        onChange={e => {
          const f = e.target.files?.[0];
          e.target.value = "";
          if (f) handleUploadAssetForNode(f);
        }}
      />

      {/* Single Clean Canvas Action Bar */}
      <div className="rx-cv-topbar">
        <div className="rx-cv-tb-left">
          <button
            type="button"
            className="ghost sm rx-compact-btn rx-sb-ai-gen-btn"
            onClick={() => {
              setVaultSeedNode(null);
              setVaultOpen(true);
            }}
            title="打开持久化角色定妆 / 产品主体 / 固定场景资产库，一键挂成节点跨镜头复用"
          >
            <Icon name="layers" /><span>资产库</span>
          </button>
          <button type="button" className="ghost sm rx-compact-btn" onClick={() => addNewNode("image_gen")}>
            <Icon name="palette" /><span>+ 生图</span>
          </button>
          <button type="button" className="ghost sm rx-compact-btn" onClick={() => addNewNode("video_gen")}>
            <Icon name="film" /><span>+ 生视频</span>
          </button>
          <span className="rx-cv-sep" />
          <button type="button" className="ghost sm rx-compact-btn" onClick={autoLayoutCanvas} title="自动整理画布节点排版">
            <Icon name="grid" /><span>排版</span>
          </button>
          <button type="button" className="ghost sm rx-compact-btn" disabled={loading} onClick={() => loadCanvas({ rebuild: true })} title="按当前最新分镜重新构建画布">
            <Icon name="refresh" /><span>重建</span>
          </button>
        </div>

        <div className="rx-cv-tb-right">
          <button type="button" className="ghost sm rx-compact-btn" onClick={onOpenSettings}>
            <span className={`rx-mini-dot ${readyChannels.length ? "is-ok" : ""}`} />
            <Icon name="settings" />
            <span>{readyChannels.length ? `${readyChannels.length} 路模型` : "配置模型"}</span>
          </button>

          <button
            type="button"
            className="ghost sm rx-compact-btn"
            disabled={runningKeyframes || !readyChannels.length}
            onClick={handleBatchGenerateKeyframes}
            title="两段式第一步：基于挂载的角色/场景资产先为全部待生镜头批量生成静态首帧图，确认人物不崩脸后再一键转图生视频"
          >
            <Icon name="image" />
            <span>{runningKeyframes ? "出帧中…" : "先出首帧"}</span>
          </button>

          <button
            type="button"
            className="ghost sm rx-compact-btn rx-topbar-compare-btn"
            disabled={runningPipeline || !readyChannels.length}
            onClick={handleRunConnectedPipeline}
            title="按连线顺序批量生成全部待生镜头视频"
          >
            <Icon name="play" />
            <span>{runningPipeline ? "运行中…" : "全片生成"}</span>
          </button>

          <button
            type="button"
            className="sm rx-btn-render"
            disabled={syncing}
            onClick={() => handleSyncToSpec({ renderKind: "" })}
          >
            <Icon name="check" />
            <span>{syncing ? "回写中…" : `同步分镜 (${readyClipsCount}/${composeClips.length})`}</span>
          </button>

          <button
            type="button"
            className={`ghost sm rx-compact-btn ${inspectorOpen ? "is-on" : ""}`}
            onClick={() => setInspectorOpen(v => !v)}
            title="展开/收起右侧节点属性面板"
          >
            <Icon name="filter" />
            <span>属性</span>
          </button>
        </div>
      </div>

      {/* Main Canvas + Right Inspector Split */}
      <div className={`rx-cv-workspace ${inspectorOpen ? "has-inspector" : ""}`}>
        {/* Infinite Viewport */}
        <div
          ref={stageRef}
          className={`rx-cv-stage ${panDrag ? "is-panning" : ""} ${wireDrag ? "is-wiring" : ""}`}
          onPointerDown={e => {
            if (
              e.target === e.currentTarget ||
              e.target.classList.contains("rx-cv-edges-svg") ||
              e.target.classList.contains("rx-cv-pan-layer") ||
              e.target.classList.contains("rx-cv-world")
            ) {
              setSelectedEdgeId("");
              setPanDrag({ startX: e.clientX, startY: e.clientY, origX: vp.x || 0, origY: vp.y || 0 });
            }
          }}
          style={{
            backgroundPosition: `${Math.round(vp.x || 0)}px ${Math.round(vp.y || 0)}px`,
            backgroundSize: `${Math.max(12, Math.round(24 * (vp.zoom || 1)))}px ${Math.max(12, Math.round(24 * (vp.zoom || 1)))}px`,
          }}
        >
          {!readyChannels.length && (
            <div className="rx-cv-empty-banner">
              <Icon name="sparkles" />
              <span>填入即梦 / 可灵 / H3 密钥后，即可在画布直接生成视频</span>
              <button type="button" className="sm" onClick={onOpenSettings}>去配置</button>
            </div>
          )}

          {/* 外层仅做整像素平移，内层采用原生 CSS zoom 矢量重排，彻底避免 Chromium transform scale 字体发虚 */}
          <div
            className="rx-cv-pan-layer"
            style={{
              left: `${Math.round(vp.x || 0)}px`,
              top: `${Math.round(vp.y || 0)}px`,
            }}
          >
            <div
              className="rx-cv-world"
              style={{
                zoom: Number(vp.zoom || 0.74),
              }}
            >
            {/* Bezier Edges */}
            <svg className="rx-cv-edges-svg" overflow="visible">
              {edges.map(ed => {
                const sNode = nodesById[ed.source];
                const tNode = nodesById[ed.target];
                if (!sNode || !tNode) return null;
                const p1 = getPortPosition(sNode, "out", ed.sourcePort);
                const p2 = getPortPosition(tNode, "in", ed.targetPort);
                const dPath = makeBezierPath(p1.x, p1.y, p2.x, p2.y);
                const midX = (p1.x + p2.x) / 2;
                const midY = (p1.y + p2.y) / 2;
                const isSel = selectedEdgeId === ed.id;
                const isLinkedSelected = selectedNodeId && (ed.source === selectedNodeId || ed.target === selectedNodeId);
                const isComposeEdge = ed.targetPort === "clips_in";
                const isAssetBroadcast = ed.sourcePort === "asset";
                return (
                  <g key={ed.id} className={`rx-cv-edge tone-${p1.tone} ${isComposeEdge ? "is-compose-edge" : ""} ${isAssetBroadcast ? "is-asset-edge" : ""} ${isSel ? "is-selected" : ""} ${isLinkedSelected ? "is-linked" : ""}`}>
                    <path
                      d={dPath}
                      className="rx-cv-edge-hit"
                      onClick={e => {
                        e.stopPropagation();
                        setSelectedEdgeId(isSel ? "" : ed.id);
                      }}
                    />
                    <path d={dPath} className="rx-cv-edge-line" />
                    {isSel && (
                      <g
                        className="rx-cv-edge-del"
                        transform={`translate(${midX}, ${midY})`}
                        onClick={e => {
                          e.stopPropagation();
                          mutateGraph(g => {
                            g.edges = (g.edges || []).filter(item => item.id !== ed.id);
                            return g;
                          });
                          setSelectedEdgeId("");
                        }}
                      >
                        <circle r="11" />
                        <text textAnchor="middle" dominantBaseline="central">×</text>
                      </g>
                    )}
                  </g>
                );
              })}

              {wireDrag && (
                <path
                  d={makeBezierPath(wireDrag.x1, wireDrag.y1, wireDrag.curX, wireDrag.curY)}
                  className={`rx-cv-edge-draft tone-${wireDrag.tone}`}
                />
              )}
            </svg>

            {/* Clean Visual Node Cards */}
            {nodes.map(node => {
              const nd = node.data || {};
              const pSpec = PORT_SPECS[node.type] || { in: [], out: [] };
              const isSel = selectedNodeId === node.id;
              const nodeTasks = getNodeTasks(node);
              const activeTask = getActiveTaskForNode(node);
              const kfRunningTask = node.type === "video_gen" ? tasks.find(t => t.node_id === `${node.id}__kf` && ACTIVE_GEN.has(t.status)) : null;
              const runningTask = nodeTasks.find(t => ACTIVE_GEN.has(t.status)) || kfRunningTask;
              const doneTasks = nodeTasks.filter(t => t.status === "completed" && t.media_url);
              const chObj = channels.find(c => c.id === nd.channel_id) || readyChannels[0] || null;
              const isReadyMedia = Boolean(activeTask && activeTask.status === "completed" && activeTask.media_url);
              const firstFrameRef = Array.isArray(nd.ref_inputs) ? nd.ref_inputs.find(r => r.role === "first_frame" && r.preview_url) : null;
              const assetLinkedCount = node.type === "asset_ref" ? edges.filter(e => e.source === node.id).length : 0;

              return (
                <div
                  key={node.id}
                  className={`rx-cv-node type-${node.type} ${isSel ? "is-selected" : ""} ${runningTask ? "is-running" : ""} ${isReadyMedia ? "is-done" : ""}`}
                  style={{
                    left: `${node.x || 0}px`,
                    top: `${node.y || 0}px`,
                    width: `${NODE_WIDTH[node.type] || 270}px`,
                  }}
                  onPointerDown={e => {
                    e.stopPropagation();
                    setSelectedNodeId(node.id);
                    setSelectedEdgeId("");
                    setInspectorOpen(true);
                  }}
                >
                  {/* Ports (clean dots; labels appear subtly on hover/select/wiring) */}
                  {pSpec.in.map(port => (
                    <div
                      key={port.id}
                      className={`rx-cv-port is-in tone-${port.tone}`}
                      style={{ top: `${port.y}px` }}
                      onPointerUp={e => completeWireToPort(e, node, port)}
                      title={`连入：${port.label}`}
                    >
                      <span className="rx-cv-port-dot" />
                      <span className="rx-cv-port-lbl">{port.label}</span>
                    </div>
                  ))}
                  {pSpec.out.map(port => (
                    <div
                      key={port.id}
                      className={`rx-cv-port is-out tone-${port.tone}`}
                      style={{ top: `${port.y}px` }}
                      onPointerDown={e => startWireFromPort(e, node, port)}
                      title={`拖出连线：${port.label}`}
                    >
                      <span className="rx-cv-port-lbl">{port.label}</span>
                      <span className="rx-cv-port-dot" />
                    </div>
                  ))}

                  {/* Minimal Card Header */}
                  <div
                    className="rx-cv-node-head"
                    onPointerDown={e => {
                      if (e.target.closest?.("button")) return;
                      e.stopPropagation();
                      setSelectedNodeId(node.id);
                      setInspectorOpen(true);
                      setNodeDrag({
                        nodeId: node.id,
                        startX: e.clientX,
                        startY: e.clientY,
                        origX: Number(node.x || 0),
                        origY: Number(node.y || 0),
                      });
                    }}
                  >
                    <span className="rx-cv-node-badge">
                      {node.type === "script_hub" && "画风总线"}
                      {node.type === "asset_ref" && (ASSET_KIND_BADGE[nd.asset_kind] || "参考资产")}
                      {node.type === "image_gen" && "AI 生图"}
                      {node.type === "video_gen" && "AI 视频"}
                      {node.type === "compose_out" && "输出"}
                    </span>
                    <b className="rx-cv-card-title" title={nd.title}>
                      {node.type === "compose_out" && (!nd.title || nd.title === "合片输出")
                        ? `成片时间线 (${composeClips.length} 镜)`
                        : (nd.title || node.id)}
                    </b>
                    {node.type !== "script_hub" && node.type !== "compose_out" && (
                      <div className="rx-cv-node-hacts">
                        {(node.type === "video_gen" || node.type === "image_gen") && (
                          <button type="button" onClick={() => handleCloneCompareNode(node)} title="克隆对照模型节点并行抽卡">
                            <Icon name="copy" />
                          </button>
                        )}
                        <button type="button" className="is-danger" onClick={() => deleteNode(node.id)} title="删除节点">
                          <Icon name="x" />
                        </button>
                      </div>
                    )}
                  </div>

                  {/* Minimal Card Body */}
                  <div className="rx-cv-node-body is-clean">
                    {node.type === "script_hub" && (
                      <div className="stack" style={{ gap: "6px" }}>
                        <div style={{ display: "flex", gap: "5px" }}>
                          <span className="rx-meta-chip is-accent">{nd.aspect || spec?.canvas?.aspect || "9:16"}</span>
                          <span className="rx-meta-chip">{spec?.scenes?.length || nd.scenes_count || 0} 镜</span>
                        </div>
                        <p className="rx-cv-card-excerpt">{nd.style_prompt || "点击在右侧编辑全局画风…"}</p>
                      </div>
                    )}

                    {node.type === "asset_ref" && (
                      <div className="stack" style={{ gap: "6px" }}>
                        {nd.preview_url && nd.role !== "video_ref" && nd.role !== "audio_ref" ? (
                          <div className="rx-cv-media-box">
                            <img src={nd.preview_url} alt="" />
                            {assetLinkedCount > 0 && (
                              <span className="rx-cv-count-pill">已复用 {assetLinkedCount} 镜</span>
                            )}
                          </div>
                        ) : (
                          <button
                            type="button"
                            className="rx-cv-upload-drop"
                            onClick={e => {
                              e.stopPropagation();
                              setVaultSeedNode(null);
                              setVaultOpen(true);
                            }}
                          >
                            <Icon name="layers" />
                            <span>{nd.path ? (nd.name || "已载入参考素材") : "从资产库挑选或上传定妆图"}</span>
                          </button>
                        )}
                        {nd.prompt_dna ? (
                          <p className="rx-cv-card-excerpt" style={{ minHeight: "auto", WebkitLineClamp: 2, fontSize: "11px", color: "var(--mut)" }}>
                            {nd.prompt_dna}
                          </p>
                        ) : (
                          <span className="mut" style={{ fontSize: "11px" }}>{ROLE_TEXT[nd.role] || "参考资产"}</span>
                        )}
                      </div>
                    )}

                    {(node.type === "image_gen" || node.type === "video_gen") && (
                      <div className="stack" style={{ gap: "7px" }}>
                        {runningTask ? (
                          <div className="rx-cv-running-box">
                            <span>{runningTask.stage_label || "云端生成中…"}</span>
                            <div className="progress-track is-compact">
                              <div className="progress-fill" style={{ width: `${Math.max(10, runningTask.progress_pct || 14)}%` }} />
                            </div>
                          </div>
                        ) : isReadyMedia ? (
                          <div className="rx-cv-media-box">
                            {activeTask.kind === "image" ? (
                              <img src={activeTask.media_url} alt="" />
                            ) : (
                              <video src={activeTask.media_url} poster={activeTask.thumb_url || undefined} controls playsInline preload="metadata" />
                            )}
                            {doneTasks.length > 1 && (
                              <span className="rx-cv-count-pill">{doneTasks.length} 版可选</span>
                            )}
                            {activeTask.tail_frame_url && node.type === "video_gen" && (
                              <span className="rx-cv-tail-dot" title="已抽取尾帧，可拖出右侧金色「尾帧接力」线">尾帧 ✓</span>
                            )}
                          </div>
                        ) : firstFrameRef && node.type === "video_gen" ? (
                          <div className="rx-cv-media-box">
                            <img src={firstFrameRef.preview_url} alt="" />
                            <span className="rx-cv-count-pill">首帧就绪 · 待生视频</span>
                          </div>
                        ) : (
                          <p className="rx-cv-card-excerpt">
                            {nd.prompt || nd.narration || "点击在右侧输入画面提示词…"}
                          </p>
                        )}

                        {activeTask?.status === "failed" && !runningTask && (
                          <div className="rx-gen-take-err" style={{ fontSize: "11px" }}>
                            {(activeTask.error || "生成失败").slice(0, 72)}
                          </div>
                        )}

                        {Array.isArray(nd.ref_inputs) && nd.ref_inputs.length > 0 && (
                          <div style={{ display: "flex", gap: "4px", flexWrap: "wrap" }}>
                            {nd.ref_inputs.some(r => r.role === "first_frame") && nd.ref_inputs.some(r => r.role === "last_frame") ? (
                              <span className="rx-meta-chip is-gold">首尾帧图生</span>
                            ) : nd.ref_inputs.some(r => r.role === "first_frame") ? (
                              <span className="rx-meta-chip is-accent">首帧图生</span>
                            ) : nd.ref_inputs.some(r => r.role === "last_frame") ? (
                              <span className="rx-meta-chip is-gold">含尾帧图</span>
                            ) : null}
                            {nd.ref_inputs.filter(r => r.role !== "first_frame" && r.role !== "last_frame").length > 0 && (
                              <span className="rx-meta-chip">
                                参考素材 ×{nd.ref_inputs.filter(r => r.role !== "first_frame" && r.role !== "last_frame").length}
                              </span>
                            )}
                          </div>
                        )}

                        <div className="rx-cv-card-foot">
                          {(() => {
                            const cardModel = resolveNodeEffectiveModel(node, chObj, presets);
                            const cardDur = clampDurationForProvider(nd.duration_sec, chObj?.provider_type);
                            return (
                              <span className="rx-cv-model-pill" title={`${chObj?.name || "待配置渠道"} · ${cardModel || "未选模型"}`}>
                                {cardModel ? cardModel.slice(0, 18) : "待配置渠道"}
                                {node.type === "video_gen" && cardModel ? ` · ${cardDur}s` : ""}
                              </span>
                            );
                          })()}
                          <button
                            type="button"
                            className="sm rx-compact-btn"
                            disabled={Boolean(runningTask)}
                            onClick={e => {
                              e.stopPropagation();
                              handleRunNode(node, { forceRegenerate: false });
                            }}
                          >
                            <Icon name="play" />
                            <span>{runningTask ? "生成中" : (isReadyMedia ? "复用" : "生成")}</span>
                          </button>
                        </div>
                      </div>
                    )}

                    {node.type === "compose_out" && (
                      <div className="stack" style={{ gap: "7px" }}>
                        <div className="rx-cv-clip-list">
                          {composeClips.length === 0 ? (
                            <div className="mut" style={{ fontSize: "11.5px", padding: "6px" }}>
                              从视频节点右侧拖线连入此处
                            </div>
                          ) : (
                            composeClips.map((cn, idx) => {
                              const at = getActiveTaskForNode(cn);
                              const ready = Boolean((at && at.status === "completed" && at.output_path) || (cn.data?.output_path && isRealMediaPath(cn.data.output_path)) || cn.data?.path);
                              return (
                                <div key={cn.id} className={`rx-cv-clip-row ${ready ? "is-ready" : ""}`}>
                                  <span className="rx-sb-num">{String(idx + 1).padStart(2, "0")}</span>
                                  <b>{cn.data?.title || cn.id}</b>
                                  <em>{ready ? "✓" : "待生"}</em>
                                </div>
                              );
                            })
                          )}
                        </div>
                        <button
                          type="button"
                          className="sm rx-btn-render"
                          disabled={syncing || !composeClips.length}
                          onClick={e => { e.stopPropagation(); handleSyncToSpec({ renderKind: "render_video" }); }}
                        >
                          <Icon name="bolt" /><span>同步并渲染成片</span>
                        </button>
                        <button
                          type="button"
                          className="ghost sm rx-compact-btn"
                          disabled={syncing || !composeClips.length}
                          onClick={e => { e.stopPropagation(); handleSyncToSpec({ renderKind: "export_jianying" }); }}
                        >
                          <Icon name="layers" /><span>同步并导剪映草稿</span>
                        </button>
                      </div>
                    )}
                  </div>
                </div>
              );
            })}
            </div>
          </div>

          {/* Bottom-Left Compact Zoom HUD */}
          <div className="rx-cv-hud">
            <div className="rx-cv-zoom-grp">
              <button
                type="button"
                onClick={() => mutateGraph(g => { g.viewport.zoom = Math.max(0.35, Number(((g.viewport.zoom || 0.74) - 0.1).toFixed(2))); return g; }, { persist: false })}
                title="缩小"
              >
                −
              </button>
              <button
                type="button"
                className="rx-cv-zoom-val"
                onClick={() => mutateGraph(g => { g.viewport.zoom = 1; return g; }, { persist: false })}
                title="点击重置为 100% 原始尺寸"
              >
                {Math.round((vp.zoom || 0.74) * 100)}%
              </button>
              <button
                type="button"
                onClick={() => mutateGraph(g => { g.viewport.zoom = Math.min(1.65, Number(((g.viewport.zoom || 0.74) + 0.1).toFixed(2))); return g; }, { persist: false })}
                title="放大"
              >
                +
              </button>
              <button type="button" onClick={fitViewport}>适应</button>
            </div>
            <span className="rx-cv-hud-tip">
              点选卡片在右侧编辑 · 悬停节点可拖圆点连线 {saving ? " · 保存中…" : ""}
            </span>
          </div>
        </div>

        {/* Calm Dedicated Right Inspector Panel */}
        {inspectorOpen && (
          <aside className="rx-cv-inspector" aria-label="节点属性检查器">
            {!selectedNode ? (
              <div className="rx-cv-ins-empty">
                <Icon name="sparkles" />
                <b>点击画布上任意节点</b>
                <p>在右侧安静编辑画面提示词、切换即梦 / 可灵 / MiniMax H3 模型、管理参考素材与多次抽卡版本。</p>
              </div>
            ) : (
              <>
                <div className="rx-cv-ins-head">
                  <span className="rx-cv-node-badge">
                    {selectedNode.type === "script_hub" && "全局画风"}
                    {selectedNode.type === "asset_ref" && (ASSET_KIND_BADGE[selData.asset_kind] || "参考资产")}
                    {selectedNode.type === "image_gen" && "AI 生图"}
                    {selectedNode.type === "video_gen" && "AI 生视频"}
                    {selectedNode.type === "compose_out" && "输出"}
                  </span>
                  <input
                    className="rx-cv-ins-title"
                    value={selData.title || ""}
                    onChange={e => patchNodeData(selectedNode.id, d => { d.title = e.target.value; return d; })}
                    aria-label="节点名称"
                  />
                  <button type="button" className="ghost sm rx-compact-btn" onClick={() => setInspectorOpen(false)} aria-label="收起属性面板">
                    <Icon name="x" />
                  </button>
                </div>

                <div className="rx-cv-ins-body">
                  {selectedNode.type === "script_hub" && (
                    <div className="form-field" style={{ margin: 0 }}>
                      <label>全局统一画风（自动附加到所有生成节点）</label>
                      <textarea
                        rows={4}
                        value={selData.style_prompt || ""}
                        onChange={e => patchNodeData(selectedNode.id, d => { d.style_prompt = e.target.value; return d; })}
                        placeholder="如：电影级真实自然光影、浅景深、4K 无水印…"
                      />
                    </div>
                  )}

                  {selectedNode.type === "asset_ref" && (
                    <>
                      <div className="form-field" style={{ margin: 0 }}>
                        <label>参考用途</label>
                        <SelectBox
                          full
                          value={selData.role || "image_ref"}
                          onChange={val => patchNodeData(selectedNode.id, d => { d.role = val; return d; })}
                          options={[
                            { value: "image_ref", label: "角色 / 产品 / 场景参考图（锁一致性）" },
                            { value: "first_frame", label: "首帧图" },
                            { value: "last_frame", label: "尾帧图" },
                            { value: "video_ref", label: "参考视频（H3 / Seedance）" },
                            { value: "audio_ref", label: "参考音频（MiniMax H3）" },
                          ]}
                        />
                      </div>
                      {selData.preview_url && selData.role !== "video_ref" && selData.role !== "audio_ref" && (
                        <div className="rx-cv-media-box"><img src={selData.preview_url} alt="" /></div>
                      )}
                      <div style={{ display: "flex", gap: "6px", flexWrap: "wrap" }}>
                        <button
                          type="button"
                          className="ghost sm rx-compact-btn"
                          style={{ flex: 1 }}
                          onClick={() => {
                            uploadNodeIdRef.current = selectedNode.id;
                            assetFileInputRef.current?.click();
                          }}
                        >
                          <Icon name="upload" />
                          <span>{selData.path ? "更换本地图" : "上传参考图"}</span>
                        </button>
                        <button
                          type="button"
                          className="ghost sm rx-compact-btn"
                          style={{ flex: 1 }}
                          onClick={() => {
                            setVaultSeedNode(null);
                            setVaultOpen(true);
                          }}
                        >
                          <Icon name="layers" />
                          <span>从资产库选用</span>
                        </button>
                      </div>
                      <div className="form-field" style={{ margin: 0 }}>
                        <label>特征锁定词（连线到分镜时自动注入提示词）</label>
                        <textarea
                          rows={3}
                          value={selData.prompt_dna || ""}
                          onChange={e => patchNodeData(selectedNode.id, d => { d.prompt_dna = e.target.value; return d; })}
                          placeholder="如：25岁亚洲女性，齐肩黑直发，米色风衣，暖木咖啡馆…"
                        />
                      </div>
                      <div style={{ display: "flex", gap: "6px", flexWrap: "wrap" }}>
                        <button
                          type="button"
                          className="sm"
                          style={{ flex: 1 }}
                          onClick={() => wireAssetNodeToAll(selectedNode.id, { disconnect: false })}
                        >
                          <Icon name="link" />
                          <span>应用到全部分镜</span>
                        </button>
                        {edges.some(e => e.source === selectedNode.id) && (
                          <button
                            type="button"
                            className="ghost sm rx-compact-btn"
                            onClick={() => wireAssetNodeToAll(selectedNode.id, { disconnect: true })}
                          >
                            <span>断开全镜</span>
                          </button>
                        )}
                      </div>
                      {!selData.asset_id && (selData.path || selData.prompt_dna) && (
                        <button
                          type="button"
                          className="ghost sm"
                          onClick={() => {
                            setVaultSeedNode({
                              name: selData.title || "我的定妆资产",
                              kind: selData.asset_kind || "character",
                              path: selData.path || "",
                              preview_url: selData.preview_url || "",
                              prompt_dna: selData.prompt_dna || "",
                              voice_uri: selData.voice_uri || "",
                            });
                            setVaultOpen(true);
                          }}
                        >
                          <Icon name="save" />
                          <span>存入持久化资产库（跨工程复用）</span>
                        </button>
                      )}
                    </>
                  )}

                  {(selectedNode.type === "video_gen" || selectedNode.type === "image_gen") && (
                    <>
                      {/* 1. 渠道与模型 */}
                      <div className="form-field" style={{ margin: 0 }}>
                        <label>生成渠道</label>
                        <SelectBox
                          full
                          value={selData.channel_id || selCh?.id || ""}
                          onChange={cid => {
                            const nextCh = channels.find(c => c.id === cid);
                            patchNodeData(selectedNode.id, d => {
                              d.channel_id = cid;
                              if (nextCh) {
                                d.provider_type = nextCh.provider_type;
                                d.model = selectedNode.type === "image_gen" ? nextCh.default_image_model : nextCh.default_video_model;
                                d.duration_sec = clampDurationForProvider(d.duration_sec, nextCh.provider_type);
                                d.resolution = nextCh.default_resolution || "";
                                d.generate_audio = Boolean(nextCh.default_generate_audio);
                              }
                              return d;
                            });
                          }}
                          placeholder="请先配置渠道…"
                          options={channels.map(c => ({ value: c.id, label: `${c.ready ? "● " : "○ "}${c.name}` }))}
                        />
                      </div>

                      <div className="rx-cv-row2" style={{ gridTemplateColumns: selectedNode.type === "video_gen" ? "1.45fr 84px" : "1fr" }}>
                        <div className="form-field" style={{ margin: 0 }}>
                          <label>模型</label>
                          <SelectBox
                            full
                            value={selModelsList.some(m => m.id === selEffectiveModel) ? selEffectiveModel : "__custom__"}
                            onChange={val => {
                              if (val !== "__custom__") patchNodeData(selectedNode.id, d => { d.model = val; return d; });
                            }}
                            placeholder={selCh ? "选择模型…" : "请先配置渠道"}
                            options={[
                              ...selModelsList.map(m => ({ value: m.id, label: m.label })),
                              ...(selEffectiveModel && !selModelsList.some(m => m.id === selEffectiveModel)
                                ? [{ value: "__custom__", label: selEffectiveModel }]
                                : []),
                            ]}
                          />
                        </div>
                        {selectedNode.type === "video_gen" && (
                          <div className="form-field" style={{ margin: 0 }}>
                            <label>时长</label>
                            <SelectBox
                              full
                              value={String(selEffectiveDur)}
                              onChange={val => patchNodeData(selectedNode.id, d => { d.duration_sec = Number(val); return d; })}
                              options={selAllowedDurations.map(s => ({ value: String(s), label: `${s}s` }))}
                            />
                          </div>
                        )}
                      </div>

                      {/* 2. 画面提示词 + 润色 */}
                      <div className="form-field" style={{ margin: 0 }}>
                        <div className="rx-field-head">
                          <label>画面提示词</label>
                          <button
                            type="button"
                            className="rx-text-action"
                            disabled={optNodeId === selectedNode.id}
                            onClick={() => handleOptimizeNodePrompt(selectedNode)}
                          >
                            {optNodeId === selectedNode.id ? "润色中…" : "✨ AI 润色"}
                          </button>
                        </div>
                        <textarea
                          rows={4}
                          value={selData.prompt || ""}
                          onChange={e => patchNodeData(selectedNode.id, d => { d.prompt = e.target.value; return d; })}
                          placeholder="描述画面主体、动作、运镜与光影…"
                        />
                        {selData.narration && (
                          <div className="mut" style={{ fontSize: "11px", lineHeight: 1.4 }}>
                            对应口播：{selData.narration}
                          </div>
                        )}
                      </div>

                      {/* 3. 首帧 / 尾帧 / 参考图（支持直传，也自动合并画布连线） */}
                      <div className="rx-cv-ins-refs">
                        <div className="rx-field-head" style={{ marginBottom: "2px" }}>
                          <span className="rx-cv-mini-lbl" style={{ fontWeight: 650, color: "var(--fg-strong)", whiteSpace: "nowrap", flexShrink: 0 }}>
                            首尾帧 / 参考
                          </span>
                          <div className="rx-cv-ref-acts">
                            {selectedNode.type === "video_gen" && (
                              <button
                                type="button"
                                className="rx-text-action"
                                disabled={Boolean(selKfRunningTask)}
                                onClick={() => handleGenerateKeyframeForNode(selectedNode, {
                                  forceRegenerate: Boolean(Array.isArray(selData.ref_inputs) && selData.ref_inputs.some(r => r.role === "first_frame")),
                                })}
                                title="两段式第一步：先结合已挂载角色/场景资产生成本镜静态首帧图，核对人脸构图无误后再图生视频"
                              >
                                {selKfRunningTask
                                  ? "出帧中…"
                                  : (Array.isArray(selData.ref_inputs) && selData.ref_inputs.some(r => r.role === "first_frame") ? "✨ 重绘首帧" : "✨ 先出首帧")}
                              </button>
                            )}
                            <button
                              type="button"
                              className="rx-text-action"
                              onClick={() => {
                                uploadNodeIdRef.current = selectedNode.id;
                                uploadRoleRef.current = "first_frame";
                                assetFileInputRef.current?.click();
                              }}
                            >
                              + 首帧
                            </button>
                            {selectedNode.type === "video_gen" && (
                              <button
                                type="button"
                                className="rx-text-action"
                                onClick={() => {
                                  uploadNodeIdRef.current = selectedNode.id;
                                  uploadRoleRef.current = "last_frame";
                                  assetFileInputRef.current?.click();
                                }}
                              >
                                + 尾帧
                              </button>
                            )}
                            <button
                              type="button"
                              className="rx-text-action"
                              onClick={() => {
                                uploadNodeIdRef.current = selectedNode.id;
                                uploadRoleRef.current = "image_ref";
                                assetFileInputRef.current?.click();
                              }}
                            >
                              + 参考
                            </button>
                          </div>
                        </div>

                        {selUpstream.assetDnaHint && (
                          <div className="rx-cv-dna-pill" title={selUpstream.assetDnaHint}>
                            <span>🔒 已注入资产特征词：{selUpstream.assetDnaHint}</span>
                          </div>
                        )}

                        {Array.isArray(selData.ref_inputs) && selData.ref_inputs.length > 0 && (
                          <div className="rx-cv-direct-refs">
                            {selData.ref_inputs.map((r, idx) => (
                              <div key={`${r.path || r.name}-${idx}`} className="rx-cv-direct-ref-row">
                                {r.preview_url && (r.role === "first_frame" || r.role === "last_frame" || r.role === "image_ref") ? (
                                  <img src={r.preview_url} alt="" />
                                ) : (
                                  <span className="rx-cv-direct-ref-ic"><Icon name="film" /></span>
                                )}
                                <span className={`rx-meta-chip ${r.role === "last_frame" ? "is-gold" : "is-accent"}`}>
                                  {r.role === "first_frame" ? "首帧" : r.role === "last_frame" ? "尾帧" : r.role === "video_ref" ? "视频" : r.role === "audio_ref" ? "音频" : "参考"}
                                </span>
                                <b title={r.name}>{r.name || "参考图"}</b>
                                <button
                                  type="button"
                                  className="rx-asset-del"
                                  onClick={() => patchNodeData(selectedNode.id, d => {
                                    d.ref_inputs = (d.ref_inputs || []).filter((_, i) => i !== idx);
                                    return d;
                                  })}
                                  aria-label="移除参考"
                                >
                                  <Icon name="x" />
                                </button>
                              </div>
                            ))}
                          </div>
                        )}

                        {selUpstream.refInputs.some(r => r.source === "wire") && (
                          <div style={{ display: "flex", gap: "5px", flexWrap: "wrap", marginTop: "2px" }}>
                            {selUpstream.refInputs.filter(r => r.source === "wire").map((r, i) => (
                              <span key={i} className="rx-meta-chip">
                                连线 · {r.label} ({r.role === "first_frame" ? "首帧" : r.role === "last_frame" ? "尾帧" : "参考"})
                              </span>
                            ))}
                          </div>
                        )}

                        {!(Array.isArray(selData.ref_inputs) && selData.ref_inputs.length > 0) && !selUpstream.refInputs.some(r => r.source === "wire") && (
                          <span className="mut" style={{ fontSize: "11px", lineHeight: 1.45 }}>
                            留空走纯文生；直传首帧/首尾帧/参考图（或拖入「参考资产」节点连线）自动切换图生视频。
                          </span>
                        )}
                      </div>

                      {/* 4. 折叠更多参数 */}
                      <details className="rx-mg-adv-details">
                        <summary>更多参数（自定义模型 / 画质 / 原生音效）</summary>
                        <div className="stack" style={{ gap: "8px", paddingTop: "8px" }}>
                          <div className="form-field" style={{ margin: 0 }}>
                            <label>手动覆盖模型 ID</label>
                            <input
                              value={selData.model || ""}
                              onChange={e => patchNodeData(selectedNode.id, d => { d.model = e.target.value; return d; })}
                              placeholder="如 jimeng_t2v_v30 / MiniMax-H3 / kling-v3"
                            />
                          </div>
                          {selectedNode.type === "video_gen" && (
                            <>
                              <div className="form-field" style={{ margin: 0 }}>
                                <label>画质档位</label>
                                <SelectBox
                                  full
                                  value={selData.resolution || ""}
                                  onChange={val => patchNodeData(selectedNode.id, d => { d.resolution = val; return d; })}
                                  options={[
                                    { value: "", label: "渠道默认" },
                                    ...(selPreset.resolutions || ["720P", "768P", "1080P", "2K", "pro", "std"]).map(r => ({ value: r, label: r })),
                                  ]}
                                />
                              </div>
                              <label className="rx-inline-switch">
                                <input
                                  type="checkbox"
                                  checked={Boolean(selData.generate_audio)}
                                  onChange={e => patchNodeData(selectedNode.id, d => { d.generate_audio = e.target.checked; return d; })}
                                />
                                <span>开启模型原生音效 / 对白</span>
                              </label>
                            </>
                          )}
                        </div>
                      </details>

                      {/* 5. 生成 / 重抽 / 克隆对比 */}
                      <div style={{ display: "flex", alignItems: "center", gap: "6px", flexWrap: "wrap" }}>
                        <button
                          type="button"
                          className="sm"
                          style={{ flex: 1 }}
                          disabled={Boolean(selRunningTask)}
                          onClick={() => handleRunNode(selectedNode, { forceRegenerate: false })}
                        >
                          <Icon name="play" />
                          <span>{selRunningTask ? "生成中…" : "生成本节点"}</span>
                        </button>
                        <button
                          type="button"
                          className="ghost sm rx-compact-btn"
                          disabled={Boolean(selRunningTask)}
                          onClick={() => handleRunNode(selectedNode, { forceRegenerate: true })}
                          title="跳过缓存重新向云端抽一版"
                        >
                          <Icon name="refresh" /><span>重抽</span>
                        </button>
                        <button
                          type="button"
                          className="ghost sm rx-compact-btn"
                          onClick={() => handleCloneCompareNode(selectedNode)}
                          title="克隆相同输入的对比节点并行跑另一模型"
                        >
                          <Icon name="copy" /><span>比对</span>
                        </button>
                      </div>

                      {selRunningTask && (
                        <div className="rx-cv-running-box">
                          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                            <span>{selRunningTask.stage_label || "云端生成中…"}</span>
                            <button
                              type="button"
                              className="rx-text-action danger"
                              onClick={() => matrixApi(`/api/remix/mediagen/tasks/${selRunningTask.id}/cancel`, { method: "POST" }).catch(() => {})}
                            >
                              取消
                            </button>
                          </div>
                          <div className="progress-track is-compact">
                            <div className="progress-fill" style={{ width: `${Math.max(10, selRunningTask.progress_pct || 14)}%` }} />
                          </div>
                        </div>
                      )}

                      {selActiveTask?.status === "failed" && !selRunningTask && (
                        <div className="rx-gen-take-err">
                          <span>{selActiveTask.error}</span>
                          {selActiveTask.can_refresh_remote && (
                            <button
                              type="button"
                              className="rx-text-action"
                              style={{ marginLeft: "6px" }}
                              onClick={() => matrixApi(`/api/remix/mediagen/tasks/${selActiveTask.id}/refresh`, { method: "POST" })
                                .then(() => matrixToast("已拉取远端状态", "ok"))
                                .catch(err => matrixToast(err.message, "err"))}
                            >
                              拉取远端(免扣费)
                            </button>
                          )}
                        </div>
                      )}

                      {/* 6. 多版抽卡挑选 */}
                      {selDoneTasks.length > 0 && (
                        <div className="stack" style={{ gap: "6px", borderTop: "1px solid var(--line-soft)", paddingTop: "9px" }}>
                          <span className="rx-cv-mini-lbl">抽卡版本（共 {selDoneTasks.length} 版，点选切换当前生效）</span>
                          <div className="rx-cv-take-grid">
                            {selDoneTasks.map((t, i) => {
                              const picked = Number(selActiveTask?.id) === Number(t.id);
                              return (
                                <button
                                  key={t.id}
                                  type="button"
                                  className={`rx-cv-take-thumb ${picked ? "is-picked" : ""}`}
                                  onClick={() => patchNodeData(selectedNode.id, d => {
                                    d.active_task_id = t.id;
                                    d.output_path = t.output_path;
                                    d.tail_frame_path = t.tail_frame_path;
                                    return d;
                                  })}
                                >
                                  {t.thumb_url ? <img src={t.thumb_url} alt="" /> : <span>#{i + 1}</span>}
                                  <em>{t.model.slice(0, 12)}</em>
                                </button>
                              );
                            })}
                          </div>
                        </div>
                      )}
                    </>
                  )}

                  {selectedNode.type === "compose_out" && (
                    <div className="stack" style={{ gap: "8px" }}>
                      <p className="mut" style={{ fontSize: "12px", margin: 0, lineHeight: 1.5 }}>
                        当前已连入 <b>{composeClips.length}</b> 个镜头（已就绪 <b>{readyClipsCount}</b> 个），按画布从左到右、从上到下排序回写到二创工程。
                      </p>
                      <button
                        type="button"
                        className="sm rx-btn-render"
                        disabled={syncing || !composeClips.length}
                        onClick={() => handleSyncToSpec({ renderKind: "render_video" })}
                      >
                        <Icon name="bolt" /><span>同步并渲染高清成片</span>
                      </button>
                      <button
                        type="button"
                        className="ghost sm"
                        disabled={syncing || !composeClips.length}
                        onClick={() => handleSyncToSpec({ renderKind: "export_jianying" })}
                      >
                        <Icon name="layers" /><span>同步并导出剪映草稿</span>
                      </button>
                    </div>
                  )}
                </div>
              </>
            )}
          </aside>
        )}
      </div>
      <RemixAssetVaultModal
        open={vaultOpen}
        onClose={() => {
          setVaultOpen(false);
          setVaultSeedNode(null);
        }}
        settings={settings}
        onOpenSettings={onOpenSettings}
        seedFromNode={vaultSeedNode}
        onAttachToCanvas={asset => attachVaultAsset(asset, { wireAll: false })}
        onApplyAllScenes={asset => attachVaultAsset(asset, { wireAll: true })}
      />
    </div>
  );
}
