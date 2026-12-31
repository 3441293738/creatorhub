import React, { useState, useEffect, useLayoutEffect, useCallback, useMemo, useRef } from "react";
import { Icon, Sheet, SelectBox, RichPager, paginateSlice } from "../ui/primitives";
import { selectionMarker, reveal } from "../ui/motion";
import {
  PLATFORMS,
  PF_MAP,
  ROLE_META,
  matrixApi,
  matrixToast,
  fmtShortTime,
  safeThumb,
  platformExternalWorkUrl,
} from "./constants";

const SCOPE_META = {
  account: { label: "本账号作品", short: "本账号", desc: "监控已登录账号自己发布的作品" },
  creator: { label: "创作者主页", short: "创作者主页", desc: "监控指定博主/频道主页近期作品" },
  work: { label: "指定作品链接", short: "单作品", desc: "直接粘贴单条视频/笔记链接追踪" },
};

const METRIC_META = [
  { key: "play_count", deltaKey: "play_delta", rateKey: "play_rate_per_hour", label: "播放量", short: "播放" },
  { key: "like_count", deltaKey: "like_delta", rateKey: "like_rate_per_hour", label: "点赞量", short: "点赞" },
  { key: "comment_count", deltaKey: "comment_delta", rateKey: "comment_rate_per_hour", label: "评论数", short: "评论" },
  { key: "collect_count", deltaKey: "collect_delta", rateKey: "collect_rate_per_hour", label: "收藏数", short: "收藏" },
  { key: "share_count", deltaKey: "share_delta", rateKey: "share_rate_per_hour", label: "分享数", short: "分享" },
];
const METRIC_MAP = Object.fromEntries(METRIC_META.map(m => [m.key, m]));

const CONDITION_OPTIONS = [
  { value: "total", label: "累计达到" },
  { value: "window_delta", label: "滑动窗口新增达到" },
  { value: "rate_per_hour", label: "每小时增速达到" },
  { value: "delta", label: "单次新增达到" },
];

const WINDOW_PRESETS = [
  { mins: 60, label: "1 小时" },
  { mins: 360, label: "6 小时" },
  { mins: 720, label: "12 小时" },
  { mins: 1440, label: "24 小时" },
];

const WORK_SORT_OPTIONS = [
  { value: "latest", label: "最新发布" },
  { value: "play_desc", label: "播放最高" },
  { value: "like_desc", label: "点赞最高" },
  { value: "delta_desc", label: "本次新增最快" },
  { value: "rate_desc", label: "每小时增速最快" },
];

const COMPARE_COLORS = [
  "var(--acc)",
  "#3b82f6",
  "#10b981",
  "#f59e0b",
  "#8b5cf6",
];

const INTERVAL_PRESETS = [
  { sec: 600, label: "10 分钟" },
  { sec: 1800, label: "30 分钟" },
  { sec: 3600, label: "1 小时" },
  { sec: 10800, label: "3 小时" },
  { sec: 21600, label: "6 小时" },
];

const REPEAT_PRESETS = [
  { sec: 0, label: "不冷却" },
  { sec: 1800, label: "30 分钟" },
  { sec: 3600, label: "1 小时" },
  { sec: 21600, label: "6 小时" },
  { sec: 86400, label: "24 小时" },
];

const GROWTH_NOTIFY_FALLBACK_SCHEMA = {
  kind: "growth",
  label: "作品增长监控",
  event_key: "work_growth",
  event_label: "作品增长预警",
  default_max_items: 12,
  default_text_limit: 80,
  default_fields: [
    "platform",
    "task_name",
    "work_title",
    "rule_label",
    "current_value",
    "delta_value",
    "rate_per_hour",
    "work_url",
  ],
  fields: [
    { key: "platform", label: "平台标签", desc: "标题显示平台名", default: true },
    { key: "task_name", label: "监控任务名", desc: "正文展示所属增长监控任务名", default: true },
    { key: "work_title", label: "目标作品标题", desc: "命中预警的作品标题", default: true },
    { key: "work_id", label: "目标作品 ID", desc: "作品唯一编号", default: false },
    { key: "rule_label", label: "命中规则", desc: "触发本次预警的规则条件", default: true },
    { key: "current_value", label: "当前指标值", desc: "作品当前播放/点赞/评论等数据", default: true },
    { key: "delta_value", label: "本次新增增量", desc: "相邻两次采集的变化量及间隔", default: true },
    { key: "rate_per_hour", label: "增长速率", desc: "每小时增长速度", default: true },
    { key: "work_url", label: "作品直达链接", desc: "附带渠道原生直达链接 /「查看详情」按钮（不重复拼接正文）", default: true },
    { key: "monitor_meta", label: "监控分组/标签", desc: "附带管理别名、分组与标签信息", default: false },
  ],
};

function normalizeGrowthNotifyPayload(raw, schema = GROWTH_NOTIFY_FALLBACK_SCHEMA) {
  const src = raw && typeof raw === "object" ? raw : {};
  const defFields = Array.isArray(schema?.default_fields) && schema.default_fields.length
    ? schema.default_fields
    : GROWTH_NOTIFY_FALLBACK_SCHEMA.default_fields;
  const validKeys = new Set((schema?.fields || GROWTH_NOTIFY_FALLBACK_SCHEMA.fields).map(f => f.key));
  const rawFields = Array.isArray(src.fields) ? src.fields.filter(k => validKeys.has(k)) : [];
  const fields = rawFields.length ? [...new Set(rawFields)] : [...defFields];
  const defMax = Number(schema?.default_max_items || 12);
  const defLimit = Number(schema?.default_text_limit || 80);
  const maxItems = Math.max(1, Math.min(20, Math.round(Number(src.max_items) || defMax)));
  const textLimit = Math.max(20, Math.min(300, Math.round(Number(src.text_limit) || defLimit)));
  return {
    title_prefix: String(src.title_prefix || "").trim().slice(0, 40),
    max_items: maxItems,
    text_limit: textLimit,
    fields,
  };
}

function buildGrowthNotifyPreview(form, schema = GROWTH_NOTIFY_FALLBACK_SCHEMA) {
  const pf = form?.platform || "douyin";
  const pfName = PF_MAP[pf]?.name || pf;
  const cfg = normalizeGrowthNotifyPayload(form?.notify_payload, schema);
  const fset = new Set(cfg.fields);
  const maxItems = Math.max(1, Math.min(20, Number(cfg.max_items || 12) || 12));
  const trim = (s, lim) => {
    const t = String(s || "").trim();
    return t.length <= lim ? t : `${t.slice(0, Math.max(1, lim - 1)).trimEnd()}…`;
  };
  const prefix = cfg.title_prefix ? `【${cfg.title_prefix}】` : "";
  const pfTag = fset.has("platform") ? `[${pfName}] ` : "";
  const sampleUrl = ({
    xhs: "https://www.xiaohongshu.com/explore/67a1b2c3d4e5f6a7b8c9d0e1",
    rednote: "https://www.rednote.com/zh/discovery/item/67a1b2c3d4e5f6a7b8c9d0e1",
    douyin: "https://www.douyin.com/video/7481234567890123456",
    kuaishou: "https://www.kuaishou.com/short-video/3xabc123def456",
    bilibili: "https://www.bilibili.com/video/BV1xx411c7mD",
    tiktok: "https://www.tiktok.com/@creator/video/7481234567890123456",
    instagram: "https://www.instagram.com/p/C8Example01/",
    twitter: "https://x.com/creator/status/1890123456789012345",
    facebook: "https://www.facebook.com/permalink.php?story_fbid=1234567890",
    youtube: "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    shipinhao: "https://channels.weixin.qq.com/web/pages/feed?oid=123456&nid=abc",
  })[pf] || "https://example.com/work/123";
  const hasUrl = fset.has("work_url");
  const taskName = (form?.alias || "").trim() || `${pfName}示例监控`;

  if (form?.merge_notifications !== false) {
    const samples = [
      { title: "春季爆款实测分享，附完整避坑指南与购买建议", wid: "67a1b2c3", rule: "点赞量 累计 ≥ 1万", cur: "1.28万", delta: "+2,450", rate: "4,900/小时" },
      { title: "2026 通勤穿搭 6 套实拍合集", wid: "67a1b2c4", rule: "播放量 滑窗新增 ≥ 5万", cur: "8.6万", delta: "+5.2万", rate: "2.6万/小时" },
    ];
    const title = `${prefix}📈 ${pfTag}增长预警 · ${samples.length} 项命中`;
    const headerLines = [];
    if (fset.has("task_name")) headerLines.push(`任务：${taskName}`);
    if (fset.has("monitor_meta")) headerLines.push(`归类：别名 ${taskName}`);
    const sections = [];
    if (headerLines.length) sections.push(headerLines.join("\n"));
    const shown = samples.slice(0, maxItems);
    for (const s of shown) {
      const block = [];
      const tStr = fset.has("work_title") ? trim(s.title, cfg.text_limit) : "";
      const widStr = fset.has("work_id") ? s.wid : "";
      const ruleStr = fset.has("rule_label") ? s.rule : "";
      if (tStr) {
        block.push(`▸ ${tStr}`);
        const sub = [];
        if (ruleStr) sub.push(`命中 ${ruleStr}`);
        if (widStr) sub.push(`ID ${widStr}`);
        if (sub.length) block.push(sub.join(" · "));
      } else {
        const lead = [];
        if (widStr) lead.push(`ID ${widStr}`);
        if (ruleStr) lead.push(`命中 ${ruleStr}`);
        block.push(`▸ ${lead.join(" · ") || `作品 ${s.wid}`}`);
      }
      const metrics = [];
      if (fset.has("current_value")) metrics.push(`当前 ${s.cur}`);
      if (fset.has("delta_value")) metrics.push(`本次 ${s.delta}`);
      if (fset.has("rate_per_hour")) metrics.push(`增速 ${s.rate}`);
      if (metrics.length) block.push(metrics.join(" · "));
      sections.push(block.join("\n"));
    }
    if (samples.length > shown.length) {
      sections.push(`… 另有 ${samples.length - shown.length} 项未展开（共 ${samples.length} 项）`);
    }
    return { title, body: sections.join("\n\n") || title, hasUrl, url: hasUrl ? sampleUrl : "" };
  }

  const title = `${prefix}📈 ${pfTag}点赞量 累计 ≥ 1万 · ${trim("春季爆款实测分享，附完整避坑指南", Math.min(22, cfg.text_limit))}`;
  const headerLines = [];
  if (fset.has("task_name")) headerLines.push(`任务：${taskName}`);
  if (fset.has("monitor_meta")) headerLines.push(`归类：别名 ${taskName}`);
  if (fset.has("work_title")) headerLines.push(`作品：${trim("春季爆款实测分享，附完整避坑指南与购买建议", Math.min(48, cfg.text_limit))}`);
  if (fset.has("work_id")) headerLines.push("ID：67a1b2c3d4e5f6a7b8c9d0e1");
  if (fset.has("rule_label")) headerLines.push("规则：点赞量 累计 ≥ 1万");
  const metricLines = [];
  if (fset.has("current_value")) metricLines.push("当前点赞量：1.28万");
  if (fset.has("delta_value")) metricLines.push("本次新增：+2,450（约 30 分钟）");
  if (fset.has("rate_per_hour")) metricLines.push("当前增速：4,900 / 小时");
  const sections = [];
  if (headerLines.length) sections.push(headerLines.join("\n"));
  if (metricLines.length) sections.push(metricLines.join("\n"));
  return { title, body: sections.join("\n\n") || title, hasUrl, url: hasUrl ? sampleUrl : "" };
}

const BAD_STATUS_HINTS = ["违规", "删除", "下架", "限流", "私密", "仅自己", "审核不", "屏蔽", "封禁", "不可见", "异常"];

function isBadWorkStatus(st) {
  const s = String(st || "").trim();
  if (!s) return false;
  return BAD_STATUS_HINTS.some(k => s.includes(k));
}

function fmtOptNum(v) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
  const n = Number(v);
  const abs = Math.abs(n);
  const sign = n < 0 ? "−" : "";
  if (abs >= 100000000) return `${sign}${(abs / 100000000).toFixed(2).replace(/\.?0+$/, "")}亿`;
  if (abs >= 10000) return `${sign}${(abs / 10000).toFixed(2).replace(/\.?0+$/, "")}万`;
  if (Number.isInteger(n)) return `${sign}${Math.round(abs).toLocaleString()}`;
  return `${sign}${abs.toFixed(1).replace(/\.0$/, "")}`;
}

function fmtSignedDelta(v) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "";
  const n = Number(v);
  if (n === 0) return "0";
  return (n > 0 ? "+" : "−") + fmtOptNum(Math.abs(n));
}

function fmtInterval(sec) {
  const s = Number(sec || 0);
  if (!s) return "—";
  if (s < 3600) return `${Math.round(s / 60)} 分钟`;
  const h = s / 3600;
  return Number.isInteger(h) ? `${h} 小时` : `${h.toFixed(1)} 小时`;
}

function fmtClock(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  const pad = n => String(n).padStart(2, "0");
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function fmtFullTime(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  const pad = n => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

async function downloadExportFile(url, fallbackName) {
  try {
    const res = await fetch(url);
    if (!res.ok) {
      let msg = `导出失败 (${res.status})`;
      try {
        const j = await res.json();
        if (j?.detail) msg = String(j.detail);
      } catch (_) {}
      throw new Error(msg);
    }
    const blob = await res.blob();
    const disp = res.headers.get("content-disposition") || "";
    const match = disp.match(/filename\*?=(?:UTF-8'')?"?([^";\n]+)"?/i);
    const filename = match ? decodeURIComponent(match[1]) : fallbackName;
    const objUrl = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = objUrl;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(objUrl), 4000);
    matrixToast(`已开始下载 ${filename}`, "ok");
  } catch (err) {
    matrixToast(err.message || "导出失败", "err");
  }
}

function defaultRule(platform, scopeKind, caps) {
  const cap = caps?.[platform]?.[scopeKind] || {};
  const metric = cap.play_count === "supported" ? "play_count" : "like_count";
  return {
    _key: `r_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
    id: null,
    name: "",
    metric,
    condition_type: "total",
    threshold: metric === "play_count" ? 10000 : 500,
    window_minutes: 60,
    once_per_work: true,
    enabled: true,
  };
}

function GrowthTrendChart({ points = [], alerts = [], metricKey, chartMode, onPointClick }) {
  const [hoverIdx, setHoverIdx] = useState(null);
  const svgRef = useRef(null);
  const meta = METRIC_MAP[metricKey] || METRIC_META[1];

  const series = useMemo(() => {
    const out = [];
    for (let i = 0; i < points.length; i++) {
      const p = points[i];
      let val = null;
      if (chartMode === "total") val = p[meta.key];
      else if (chartMode === "delta") val = p[meta.deltaKey];
      else val = p[meta.rateKey];
      if (val === null || val === undefined || !Number.isFinite(Number(val))) continue;
      const ts = new Date(p.captured_at).getTime();
      if (Number.isNaN(ts)) continue;
      out.push({
        idx: i,
        ts,
        val: Number(val),
        point: p,
      });
    }
    return out;
  }, [points, meta, chartMode]);

  const alertMarkers = useMemo(() => {
    if (!series.length || !alerts.length) return [];
    const matched = [];
    for (const al of alerts) {
      if (al.metric !== metricKey) continue;
      const ats = new Date(al.created_at).getTime();
      if (Number.isNaN(ats)) continue;
      let best = null;
      let bestDiff = Infinity;
      for (let i = 0; i < series.length; i++) {
        const diff = Math.abs(series[i].ts - ats);
        if (diff < bestDiff) {
          bestDiff = diff;
          best = i;
        }
      }
      if (best !== null && bestDiff <= 600000) {
        matched.push({ seriesIdx: best, alert: al });
      }
    }
    return matched;
  }, [series, alerts, metricKey]);

  const W = 720;
  const H = 256;
  const PAD = { top: 20, right: 20, bottom: 32, left: 62 };
  const plotW = W - PAD.left - PAD.right;
  const plotH = H - PAD.top - PAD.bottom;

  if (!points.length) {
    return (
      <div className="gm-chart-empty">
        <Icon name="activity" />
        <b>暂无历史快照</b>
        <span>首次采集完成后将建立基线数据，第 2 次采集起自动绘制增长曲线与增速。</span>
      </div>
    );
  }

  if (!series.length) {
    return (
      <div className="gm-chart-empty">
        <Icon name="info" />
        <b>{chartMode === "total" ? `当前作品未获取到「${meta.label}」数据` : `尚无「${meta.label}」增量数据`}</b>
        <span>
          {chartMode === "total"
            ? "该平台或当前接口未返回此指标（系统严格以空值记录，不填充虚假 0 值）。请切换其他可用指标查看。"
            : "首次采集仅作为基线，第 2 次有效采集后将自动计算相邻新增量与每小时增速。"}
        </span>
      </div>
    );
  }

  const values = series.map(s => s.val);
  let minV = Math.min(...values);
  let maxV = Math.max(...values);
  if (chartMode !== "total" && minV > 0) minV = 0;
  if (minV === maxV) {
    const padVal = maxV === 0 ? 10 : Math.max(1, Math.abs(maxV) * 0.15);
    minV = chartMode === "total" ? Math.max(0, minV - padVal) : minV - padVal;
    maxV = maxV + padVal;
  } else {
    const span = maxV - minV;
    maxV += span * 0.1;
    if (chartMode === "total") minV = Math.max(0, minV - span * 0.08);
    else minV -= span * 0.08;
  }
  const rangeV = Math.max(1e-6, maxV - minV);

  const minT = series[0].ts;
  const maxT = series[series.length - 1].ts;
  const rangeT = Math.max(1, maxT - minT);

  const coords = series.map((s, i) => {
    const x = series.length === 1
      ? PAD.left + plotW / 2
      : PAD.left + ((s.ts - minT) / rangeT) * plotW;
    const y = PAD.top + (1 - (s.val - minV) / rangeV) * plotH;
    return { ...s, x, y, i };
  });

  // 拆分实线段与跨停机断档的虚线段
  const solidPaths = [];
  const gapPaths = [];
  let curSeg = [];
  for (let i = 0; i < coords.length; i++) {
    const c = coords[i];
    if (i > 0 && c.point.is_gap_break) {
      if (curSeg.length > 1) solidPaths.push(curSeg);
      gapPaths.push([coords[i - 1], c]);
      curSeg = [c];
    } else {
      curSeg.push(c);
    }
  }
  if (curSeg.length > 1) solidPaths.push(curSeg);

  const toPath = seg => seg.map((p, idx) => `${idx === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
  const baselineY = PAD.top + (1 - (Math.max(minV, Math.min(maxV, 0)) - minV) / rangeV) * plotH;
  const areaPaths = solidPaths.map(seg => {
    const line = toPath(seg);
    return `${line} L${seg[seg.length - 1].x.toFixed(1)},${baselineY.toFixed(1)} L${seg[0].x.toFixed(1)},${baselineY.toFixed(1)} Z`;
  });

  const yTicks = [0, 0.25, 0.5, 0.75, 1].map(ratio => {
    const val = minV + rangeV * (1 - ratio);
    const y = PAD.top + plotH * ratio;
    return { val, y };
  });

  const xTickCount = Math.min(5, coords.length);
  const xTicks = [];
  for (let k = 0; k < xTickCount; k++) {
    const idx = xTickCount === 1 ? 0 : Math.round((k * (coords.length - 1)) / (xTickCount - 1));
    xTicks.push(coords[idx]);
  }

  const handleMove = e => {
    const rect = svgRef.current?.getBoundingClientRect();
    if (!rect || !coords.length) return;
    const relX = ((e.clientX - rect.left) / rect.width) * W;
    let best = 0;
    let bestDist = Infinity;
    for (let i = 0; i < coords.length; i++) {
      const dist = Math.abs(coords[i].x - relX);
      if (dist < bestDist) {
        bestDist = dist;
        best = i;
      }
    }
    setHoverIdx(best);
  };

  const active = hoverIdx !== null && coords[hoverIdx] ? coords[hoverIdx] : null;
  const gradId = `gmAreaGrad_${metricKey}_${chartMode}`;

  return (
    <div className="gm-chart-stage" onMouseLeave={() => setHoverIdx(null)}>
      <svg
        ref={svgRef}
        className="gm-chart-svg"
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label={`${meta.label}变化趋势图`}
        onMouseMove={handleMove}
      >
        <defs>
          <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--acc)" stopOpacity="0.26" />
            <stop offset="100%" stopColor="var(--acc)" stopOpacity="0.01" />
          </linearGradient>
        </defs>

        {yTicks.map((t, i) => (
          <g key={i}>
            <line x1={PAD.left} y1={t.y} x2={W - PAD.right} y2={t.y} className="gm-chart-grid" />
            <text x={PAD.left - 10} y={t.y + 4} textAnchor="end" className="gm-chart-axis">
              {fmtOptNum(t.val)}
            </text>
          </g>
        ))}

        {xTicks.map((t, i) => (
          <text key={i} x={t.x} y={H - 8} textAnchor="middle" className="gm-chart-axis">
            {fmtClock(t.point.captured_at)}
          </text>
        ))}

        {chartMode === "delta" ? (
          coords.map(c => {
            const barW = Math.max(6, Math.min(22, (plotW / Math.max(coords.length, 4)) * 0.56));
            const topY = Math.min(c.y, baselineY);
            const h = Math.max(2, Math.abs(baselineY - c.y));
            const neg = c.val < 0;
            return (
              <rect
                key={c.i}
                x={c.x - barW / 2}
                y={topY}
                width={barW}
                height={h}
                rx={Math.min(5, barW / 2)}
                className={`gm-chart-bar ${neg ? "is-neg" : ""} ${hoverIdx === c.i ? "is-hover" : ""}`}
                onClick={() => onPointClick?.(c.point)}
              />
            );
          })
        ) : (
          <>
            {areaPaths.map((d, i) => (
              <path key={`a-${i}`} d={d} fill={`url(#${gradId})`} />
            ))}
            {gapPaths.map((seg, i) => (
              <path key={`g-${i}`} d={toPath(seg)} className="gm-chart-line is-gap" fill="none" />
            ))}
            {solidPaths.map((seg, i) => (
              <path key={`s-${i}`} d={toPath(seg)} className="gm-chart-line" fill="none" />
            ))}
          </>
        )}

        {active && (
          <line x1={active.x} y1={PAD.top} x2={active.x} y2={H - PAD.bottom} className="gm-chart-crosshair" />
        )}

        {coords.map(c => (
          <circle
            key={`pt-${c.i}`}
            cx={c.x}
            cy={c.y}
            r={hoverIdx === c.i ? 5.2 : coords.length <= 24 ? 3.2 : 2.2}
            className={`gm-chart-dot ${c.point.is_baseline ? "is-base" : ""} ${hoverIdx === c.i ? "is-hover" : ""}`}
          />
        ))}

        {alertMarkers.map((m, idx) => {
          const c = coords[m.seriesIdx];
          if (!c) return null;
          return (
            <g key={`al-${idx}`} transform={`translate(${c.x},${c.y})`}>
              <circle r="9" className="gm-chart-alert-halo" />
              <circle r="4.5" className="gm-chart-alert-dot" />
            </g>
          );
        })}
      </svg>

      {active && (
        <div
          className="gm-chart-tooltip"
          style={{
            left: `${Math.min(74, Math.max(8, (active.x / W) * 100))}%`,
          }}
        >
          <div className="gm-tt-time">{fmtFullTime(active.point.captured_at)}</div>
          <div className="gm-tt-main">
            <span>{meta.label}</span>
            <strong>
              {fmtOptNum(active.point[meta.key])}
              {active.point.is_approx ? <em className="gm-tt-approx">约</em> : null}
            </strong>
          </div>
          {active.point[meta.deltaKey] !== null && active.point[meta.deltaKey] !== undefined && (
            <div className="gm-tt-row">
              <span>本次新增</span>
              <b className={active.point[meta.deltaKey] > 0 ? "is-up" : active.point[meta.deltaKey] < 0 ? "is-down" : ""}>
                {fmtSignedDelta(active.point[meta.deltaKey])}
              </b>
            </div>
          )}
          {active.point[meta.rateKey] !== null && active.point[meta.rateKey] !== undefined && (
            <div className="gm-tt-row">
              <span>增长速度</span>
              <b>{fmtOptNum(active.point[meta.rateKey])}/小时</b>
            </div>
          )}
          <div className="gm-tt-tags">
            {active.point.is_baseline && <span className="gm-mini-tag">基线点</span>}
            {active.point.is_gap_break && <span className="gm-mini-tag warn">停机断档</span>}
            {active.point.interval_seconds > 0 && <span className="gm-mini-tag">间隔 {fmtInterval(active.point.interval_seconds)}</span>}
            {active.point.source && <span className="gm-mini-tag">{active.point.source}</span>}
          </div>
        </div>
      )}
    </div>
  );
}

function GrowthCompareChart({ series = [], metricKey, chartMode }) {
  const [hiddenIds, setHiddenIds] = useState({});
  const [hoverTs, setHoverTs] = useState(null);
  const svgRef = useRef(null);
  const meta = METRIC_MAP[metricKey] || METRIC_META[1];

  const prepared = useMemo(() => {
    return series.map((entry, idx) => {
      const color = COMPARE_COLORS[idx % COMPARE_COLORS.length];
      const pts = [];
      for (const p of entry.points || []) {
        let val = null;
        if (chartMode === "total") val = p[meta.key];
        else if (chartMode === "delta") val = p[meta.deltaKey];
        else val = p[meta.rateKey];
        if (val === null || val === undefined || !Number.isFinite(Number(val))) continue;
        const ts = new Date(p.captured_at).getTime();
        if (Number.isNaN(ts)) continue;
        pts.push({ ts, val: Number(val), point: p });
      }
      return {
        item: entry.item,
        itemId: entry.item?.item_id || String(idx),
        title: entry.item?.title || entry.item?.item_id || `作品 ${idx + 1}`,
        color,
        pts,
        hidden: Boolean(hiddenIds[entry.item?.item_id]),
      };
    });
  }, [series, meta, chartMode, hiddenIds]);

  const visible = useMemo(() => prepared.filter(s => !s.hidden && s.pts.length > 0), [prepared]);

  const W = 720;
  const H = 268;
  const PAD = { top: 20, right: 20, bottom: 32, left: 62 };
  const plotW = W - PAD.left - PAD.right;
  const plotH = H - PAD.top - PAD.bottom;

  const toggleLine = iid => {
    setHiddenIds(prev => ({ ...prev, [iid]: !prev[iid] }));
  };

  if (!prepared.length) {
    return (
      <div className="gm-chart-empty">
        <Icon name="layers" />
        <b>尚未选择对比作品</b>
        <span>在左侧列表勾选 2~5 条作品，即可同屏叠加比较增长曲线与起量速度。</span>
      </div>
    );
  }

  const allPts = visible.flatMap(s => s.pts);
  if (!allPts.length) {
    return (
      <div className="gm-compare-wrap">
        <div className="gm-compare-legend">
          {prepared.map(s => (
            <button
              key={s.itemId}
              type="button"
              className={`gm-legend-pill ${s.hidden ? "is-hidden" : ""}`}
              onClick={() => toggleLine(s.itemId)}
            >
              <i style={{ background: s.color }} />
              <span>{s.title}</span>
            </button>
          ))}
        </div>
        <div className="gm-chart-empty">
          <Icon name="info" />
          <b>所选作品在当前维度下暂无可对比数据</b>
          <span>
            {chartMode === "total"
              ? `这些作品尚未采集到「${meta.label}」有效值，请切换其他可用指标。`
              : "第 2 次有效采集后才会计算相邻增量与每小时增速，可先切换为「累计总量」查看。"}
          </span>
        </div>
      </div>
    );
  }

  let minV = Math.min(...allPts.map(p => p.val));
  let maxV = Math.max(...allPts.map(p => p.val));
  if (chartMode !== "total" && minV > 0) minV = 0;
  if (minV === maxV) {
    const padVal = maxV === 0 ? 10 : Math.max(1, Math.abs(maxV) * 0.15);
    minV = chartMode === "total" ? Math.max(0, minV - padVal) : minV - padVal;
    maxV = maxV + padVal;
  } else {
    const span = maxV - minV;
    maxV += span * 0.1;
    if (chartMode === "total") minV = Math.max(0, minV - span * 0.08);
    else minV -= span * 0.08;
  }
  const rangeV = Math.max(1e-6, maxV - minV);

  const minT = Math.min(...allPts.map(p => p.ts));
  const maxT = Math.max(...allPts.map(p => p.ts));
  const rangeT = Math.max(1, maxT - minT);

  const mapX = ts => (minT === maxT ? PAD.left + plotW / 2 : PAD.left + ((ts - minT) / rangeT) * plotW);
  const mapY = val => PAD.top + (1 - (val - minV) / rangeV) * plotH;

  const lines = visible.map(s => {
    const coords = s.pts.map(p => ({ ...p, x: mapX(p.ts), y: mapY(p.val) }));
    const solid = [];
    const gaps = [];
    let seg = [];
    for (let i = 0; i < coords.length; i++) {
      const c = coords[i];
      if (i > 0 && c.point.is_gap_break) {
        if (seg.length > 1) solid.push(seg);
        gaps.push([coords[i - 1], c]);
        seg = [c];
      } else {
        seg.push(c);
      }
    }
    if (seg.length > 1) solid.push(seg);
    return { ...s, coords, solid, gaps };
  });

  const toPath = seg => seg.map((p, idx) => `${idx === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");

  const yTicks = [0, 0.25, 0.5, 0.75, 1].map(ratio => ({
    val: minV + rangeV * (1 - ratio),
    y: PAD.top + plotH * ratio,
  }));

  const xTickCount = minT === maxT ? 1 : 5;
  const xTicks = [];
  for (let k = 0; k < xTickCount; k++) {
    const ts = xTickCount === 1 ? minT : minT + (rangeT * k) / (xTickCount - 1);
    xTicks.push({ ts, x: mapX(ts) });
  }

  const handleMove = e => {
    const rect = svgRef.current?.getBoundingClientRect();
    if (!rect) return;
    const relX = ((e.clientX - rect.left) / rect.width) * W;
    const clamped = Math.max(PAD.left, Math.min(W - PAD.right, relX));
    const ts = minT === maxT ? minT : minT + ((clamped - PAD.left) / plotW) * rangeT;
    setHoverTs(ts);
  };

  const hoverSnapshot = useMemo(() => {
    if (hoverTs === null) return null;
    const matches = [];
    for (const ln of lines) {
      let best = null;
      let bestDiff = Infinity;
      for (const c of ln.coords) {
        const diff = Math.abs(c.ts - hoverTs);
        if (diff < bestDiff) {
          bestDiff = diff;
          best = c;
        }
      }
      if (best) matches.push({ line: ln, coord: best });
    }
    if (!matches.length) return null;
    const anchorX = mapX(hoverTs);
    return { ts: hoverTs, x: anchorX, matches };
  }, [hoverTs, lines]);

  return (
    <div className="gm-compare-wrap">
      <div className="gm-compare-legend" role="group" aria-label="对比曲线图例（点击显示或隐藏）">
        {prepared.map(s => (
          <button
            key={s.itemId}
            type="button"
            className={`gm-legend-pill ${s.hidden ? "is-hidden" : ""}`}
            onClick={() => toggleLine(s.itemId)}
            title={s.title}
          >
            <i style={{ background: s.color }} />
            <span>{s.title}</span>
          </button>
        ))}
      </div>

      <div className="gm-chart-stage" onMouseLeave={() => setHoverTs(null)}>
        <svg
          ref={svgRef}
          className="gm-chart-svg gm-compare-svg"
          viewBox={`0 0 ${W} ${H}`}
          role="img"
          aria-label={`多作品${meta.label}同屏对比图`}
          onMouseMove={handleMove}
        >
          {yTicks.map((t, i) => (
            <g key={i}>
              <line x1={PAD.left} y1={t.y} x2={W - PAD.right} y2={t.y} className="gm-chart-grid" />
              <text x={PAD.left - 10} y={t.y + 4} textAnchor="end" className="gm-chart-axis">
                {fmtOptNum(t.val)}
              </text>
            </g>
          ))}

          {xTicks.map((t, i) => (
            <text key={i} x={t.x} y={H - 8} textAnchor="middle" className="gm-chart-axis">
              {fmtClock(new Date(t.ts).toISOString())}
            </text>
          ))}

          {lines.map(ln => (
            <g key={ln.itemId}>
              {ln.gaps.map((seg, gi) => (
                <path
                  key={`g-${gi}`}
                  d={toPath(seg)}
                  className="gm-chart-line is-gap"
                  style={{ stroke: ln.color }}
                  fill="none"
                />
              ))}
              {ln.solid.map((seg, si) => (
                <path
                  key={`s-${si}`}
                  d={toPath(seg)}
                  className="gm-chart-line"
                  style={{ stroke: ln.color }}
                  fill="none"
                />
              ))}
              {ln.coords.length <= 28 && ln.coords.map((c, ci) => (
                <circle
                  key={`d-${ci}`}
                  cx={c.x}
                  cy={c.y}
                  r={2.8}
                  className="gm-chart-dot"
                  style={{ stroke: ln.color }}
                />
              ))}
            </g>
          ))}

          {hoverSnapshot && (
            <>
              <line
                x1={hoverSnapshot.x}
                y1={PAD.top}
                x2={hoverSnapshot.x}
                y2={H - PAD.bottom}
                className="gm-chart-crosshair"
              />
              {hoverSnapshot.matches.map(m => (
                <circle
                  key={`hv-${m.line.itemId}`}
                  cx={m.coord.x}
                  cy={m.coord.y}
                  r={5}
                  style={{ fill: m.line.color, stroke: "var(--surface)", strokeWidth: 2 }}
                />
              ))}
            </>
          )}
        </svg>

        {hoverSnapshot && (
          <div
            className="gm-chart-tooltip gm-compare-tooltip"
            style={{ left: `${Math.min(68, Math.max(6, (hoverSnapshot.x / W) * 100))}%` }}
          >
            <div className="gm-tt-time">{fmtFullTime(new Date(hoverSnapshot.ts).toISOString())}</div>
            <div className="gm-tt-compare-list">
              {hoverSnapshot.matches.map(m => (
                <div key={m.line.itemId} className="gm-tt-compare-row">
                  <span className="gm-tt-compare-name">
                    <i style={{ background: m.line.color }} />
                    <em>{m.line.title}</em>
                  </span>
                  <strong>
                    {chartMode === "delta" ? fmtSignedDelta(m.coord.val) : fmtOptNum(m.coord.val)}
                    {chartMode === "rate_per_hour" ? "/h" : ""}
                  </strong>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

export function WorkGrowthMonitor({ ctx }) {
  const [subTab, setSubTab] = useState("watches"); // watches | trend | health | alerts
  const [statusFilter, setStatusFilter] = useState("all"); // all | active | paused | error
  const [pfFilter, setPfFilter] = useState("auto");
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(false);

  const [kpi, setKpi] = useState({});
  const [watches, setWatches] = useState([]);
  const [watchPage, setWatchPage] = useState(1);
  const [watchPageSize, setWatchPageSize] = useState(12);
  const [alerts, setAlerts] = useState([]);
  const [alertPage, setAlertPage] = useState(1);
  const [alertPageSize, setAlertPageSize] = useState(20);
  const [alertsMeta, setAlertsMeta] = useState({ page: 1, page_size: 20, total: 0, pages: 1 });
  const [caps, setCaps] = useState({});
  const [channels, setChannels] = useState([]);
  const [notifySchema, setNotifySchema] = useState(GROWTH_NOTIFY_FALLBACK_SCHEMA);
  const [allAccounts, setAllAccounts] = useState([]);

  // 二期：自有账号统一健康收口视图状态
  const [healthData, setHealthData] = useState(null);
  const [healthPage, setHealthPage] = useState(1);
  const [healthPageSize, setHealthPageSize] = useState(12);
  const [adoptingIds, setAdoptingIds] = useState({});

  // 趋势视图状态（含二期排行榜排序、搜索与多作品同屏对比）
  const [selectedWatchId, setSelectedWatchId] = useState(null);
  const [watchDetail, setWatchDetail] = useState(null);
  const [selectedItemId, setSelectedItemId] = useState("");
  const [workSearch, setWorkSearch] = useState("");
  const [workSort, setWorkSort] = useState("latest");
  const [workPage, setWorkPage] = useState(1);
  const [workPageSize, setWorkPageSize] = useState(12);
  const [trendViewMode, setTrendViewMode] = useState("single"); // single | compare
  const [compareIds, setCompareIds] = useState([]);
  const [compareData, setCompareData] = useState(null);
  const [loadingCompare, setLoadingCompare] = useState(false);

  const [trendData, setTrendData] = useState(null);
  const [trendMetric, setTrendMetric] = useState("like_count");
  const [trendMode, setTrendMode] = useState("total"); // total | delta | rate_per_hour
  const [trendDays, setTrendDays] = useState(30);
  const [loadingTrend, setLoadingTrend] = useState(false);
  const [titleExpanded, setTitleExpanded] = useState(false);

  // 正在手动采集的任务集合
  const [scanningIds, setScanningIds] = useState({});

  // 新建 / 编辑抽屉状态
  const [sheetOpen, setSheetOpen] = useState(false);
  const [editingWatch, setEditingWatch] = useState(null);
  const [saving, setSaving] = useState(false);
  const [parsingLink, setParsingLink] = useState(false);
  const [form, setForm] = useState(null);

  const segRef = useRef(null);
  const contentRef = useRef(null);
  const prevSubTab = useRef(subTab);
  const watchedScansRef = useRef(new Set());

  const effectivePf = ctx.globalMode ? (pfFilter === "auto" ? "all" : pfFilter) : ctx.platform;

  useEffect(() => {
    setPfFilter("auto");
    setWatchPage(1);
    setAlertPage(1);
    setHealthPage(1);
  }, [ctx.platform, ctx.globalMode]);

  useEffect(() => {
    setWatchPage(1);
  }, [effectivePf, statusFilter, query]);

  useEffect(() => {
    setAlertPage(1);
    setHealthPage(1);
  }, [effectivePf]);

  useEffect(() => {
    setWorkPage(1);
  }, [selectedWatchId, workSearch, workSort]);

  useEffect(() => {
    setTitleExpanded(false);
  }, [selectedWatchId, selectedItemId]);

  // FLIP 滑动指示器：切回页面、抽屉开关或角标数字变化时强制重算几何位置，防止 stale 偏移
  useLayoutEffect(() => {
    if (!segRef.current) return undefined;
    return selectionMarker(segRef.current, '[aria-pressed="true"]', "segment");
  }, []);

  useEffect(() => {
    if (ctx.tab !== "growth-monitor") return undefined;
    const id = requestAnimationFrame(() => {
      window.dispatchEvent(new Event("creatorhub:layout"));
    });
    const timer = setTimeout(() => {
      window.dispatchEvent(new Event("creatorhub:layout"));
    }, 280);
    return () => {
      cancelAnimationFrame(id);
      clearTimeout(timer);
    };
  }, [ctx.tab, sheetOpen, watches.length, healthData, alerts.length, ctx.globalMode]);

  useLayoutEffect(() => {
    if (prevSubTab.current !== subTab) {
      const order = ["watches", "trend", "health", "alerts"];
      const dir = order.indexOf(subTab) > order.indexOf(prevSubTab.current) ? 1 : -1;
      reveal(contentRef.current, "x", dir);
      prevSubTab.current = subTab;
    }
  }, [subTab]);

  // 加载基础元数据（能力表、渠道、账号、通知字段 Schema）
  const loadMeta = useCallback(async () => {
    try {
      const [capRes, chRes, accRes, metaRes] = await Promise.all([
        matrixApi("/api/growth-watches/capabilities").catch(() => ({ capabilities: {} })),
        matrixApi("/api/notifications").catch(() => []),
        matrixApi("/api/matrix/accounts").catch(() => ({ items: [] })),
        matrixApi("/api/notifications/meta").catch(() => null),
      ]);
      if (capRes?.capabilities) setCaps(capRes.capabilities);
      if (Array.isArray(chRes)) setChannels(chRes);
      else if (Array.isArray(chRes?.items)) setChannels(chRes.items);
      if (Array.isArray(accRes?.items)) setAllAccounts(accRes.items);
      if (metaRes?.monitor_notify_schemas?.growth) {
        setNotifySchema(metaRes.monitor_notify_schemas.growth);
      }
    } catch (_) {}
  }, []);

  // 加载账号健康统一收口汇总
  const loadHealthSummary = useCallback(async () => {
    if (ctx.tab !== "growth-monitor") return;
    try {
      const params = new URLSearchParams();
      if (effectivePf && effectivePf !== "all") params.set("platform", effectivePf);
      const qs = params.toString();
      const res = await matrixApi(`/api/growth-watches/health-summary${qs ? `?${qs}` : ""}`);
      if (res && typeof res === "object") setHealthData(res);
    } catch (_) {}
  }, [ctx.tab, effectivePf]);

  const loadAlerts = useCallback(async (overridePage, overrideSize) => {
    if (ctx.tab !== "growth-monitor") return;
    try {
      const targetPage = Math.max(1, Number(overridePage ?? alertPage) || 1);
      const targetSize = Math.max(1, Number(overrideSize ?? alertPageSize) || 20);
      const alertParams = new URLSearchParams({
        page: String(targetPage),
        page_size: String(targetSize),
      });
      if (effectivePf && effectivePf !== "all") alertParams.set("platform", effectivePf);
      const aRes = await matrixApi(`/api/growth-watches/alerts?${alertParams.toString()}`).catch(() => ({
        items: [],
        page: 1,
        page_size: targetSize,
        total: 0,
        pages: 1,
      }));
      const list = Array.isArray(aRes?.items) ? aRes.items : [];
      setAlerts(list);
      setAlertsMeta({
        page: Number(aRes?.page || targetPage || 1),
        page_size: Number(aRes?.page_size || targetSize || 20),
        total: Number(aRes?.total ?? list.length),
        pages: Number(aRes?.pages || 1),
      });
    } catch (_) {}
  }, [ctx.tab, effectivePf, alertPage, alertPageSize]);

  // 加载监控列表与预警
  const loadWatches = useCallback(async () => {
    if (ctx.tab !== "growth-monitor") return;
    setLoading(true);
    try {
      const params = new URLSearchParams();
      if (effectivePf && effectivePf !== "all") params.set("platform", effectivePf);
      if (statusFilter === "active") params.set("enabled", "true");
      else if (statusFilter === "paused") params.set("enabled", "false");
      else if (statusFilter === "error") params.set("enabled", "error");
      if (query.trim()) params.set("q", query.trim());

      const wRes = await matrixApi(`/api/growth-watches?${params.toString()}`);
      const list = Array.isArray(wRes?.items) ? wRes.items : [];
      setWatches(list);
      setKpi(wRes?.kpi || {});

      // 同步侧边栏任务角标（仅当与顶栏平台范围一致时更新）
      const badge = document.getElementById("tb-growth");
      if (badge && (!ctx.globalMode || pfFilter === "auto")) {
        const cnt = Number(wRes?.kpi?.active_watches || wRes?.kpi?.total_watches || 0);
        badge.textContent = String(cnt);
      }

      if (list.length) {
        setSelectedWatchId(prev => (prev && list.some(w => w.id === prev) ? prev : list[0].id));
      } else {
        setSelectedWatchId(null);
        setWatchDetail(null);
        setTrendData(null);
        setCompareIds([]);
        setCompareData(null);
      }
    } catch (err) {
      matrixToast(`加载增长监控失败: ${err.message}`, "err");
    } finally {
      setLoading(false);
    }
  }, [ctx.tab, effectivePf, statusFilter, query]);

  const loadWatchDetail = useCallback(async wid => {
    if (!wid) {
      setWatchDetail(null);
      return;
    }
    try {
      const data = await matrixApi(`/api/growth-watches/${wid}`);
      setWatchDetail(data);
      const items = Array.isArray(data?.items) ? data.items : [];
      if (items.length) {
        setSelectedItemId(prev => (prev && items.some(it => it.item_id === prev) ? prev : items[0].item_id));
      } else {
        setSelectedItemId("");
        setTrendData(null);
      }
    } catch (_) {}
  }, []);

  const loadTrend = useCallback(async (wid, itemId, days) => {
    if (!wid || !itemId) {
      setTrendData(null);
      return;
    }
    setLoadingTrend(true);
    try {
      const data = await matrixApi(
        `/api/growth-watches/${wid}/items/${encodeURIComponent(itemId)}/trend?days=${days}`
      );
      setTrendData(data);
      const avail = Array.isArray(data?.available_metrics) ? data.available_metrics : [];
      if (avail.length) {
        setTrendMetric(prev => (avail.includes(prev) ? prev : (avail.includes("play_count") ? "play_count" : avail[0])));
      }
    } catch (_) {
      setTrendData(null);
    } finally {
      setLoadingTrend(false);
    }
  }, []);

  const loadCompare = useCallback(async (wid, ids, days) => {
    if (!wid || !ids || ids.length < 2) {
      setCompareData(null);
      return;
    }
    setLoadingCompare(true);
    try {
      const qs = new URLSearchParams({ item_ids: ids.join(","), days: String(days) });
      const data = await matrixApi(`/api/growth-watches/${wid}/compare?${qs.toString()}`);
      setCompareData(data);
    } catch (err) {
      matrixToast(`加载多作品对比失败: ${err.message}`, "err");
      setCompareData(null);
    } finally {
      setLoadingCompare(false);
    }
  }, []);

  // ─── 打开新建 / 编辑抽屉（支持跨页预设参数） ───
  const openCreateSheet = useCallback((preset = null) => {
    loadMeta();
    const p = preset && typeof preset === "object" ? preset : null;
    const initPf = (p?.platform && PF_MAP[p.platform])
      ? p.platform
      : (!ctx.globalMode && PF_MAP[ctx.platform] ? ctx.platform : "douyin");
    const pfAccs = allAccounts.filter(a => a.platform === initPf && a.status === "active");
    const initScope = p?.scope_kind || (pfAccs.length ? "account" : "work");
    const initAccId = p?.account_id !== undefined && p?.account_id !== null && p?.account_id !== ""
      ? String(p.account_id)
      : (pfAccs[0]?.id ? String(pfAccs[0].id) : "");

    setEditingWatch(null);
    setForm({
      platform: initPf,
      scope_kind: initScope,
      account_id: initAccId,
      url_or_id: p?.url_or_id || "",
      alias: p?.alias || "",
      recent_works: p?.recent_works !== undefined ? Number(p.recent_works) : 10,
      recent_days: p?.recent_days !== undefined ? Number(p.recent_days) : 14,
      enrich_detail_metrics: Boolean(p?.enrich_detail_metrics),
      enrich_detail_limit: 10,
      health_alert_enabled: p?.health_alert_enabled !== undefined ? Boolean(p.health_alert_enabled) : false,
      zero_play_hours: 6,
      interval_minutes: 30,
      notify_enabled: true,
      notify_channel_ids: [],
      notify_payload: normalizeGrowthNotifyPayload(null, notifySchema),
      repeat_minutes: 60,
      alert_on_baseline: false,
      merge_notifications: true,
      scan_now: true,
      rules: [defaultRule(initPf, initScope, caps)],
    });
    setSheetOpen(true);
  }, [loadMeta, ctx.globalMode, ctx.platform, allAccounts, caps, notifySchema]);

  useEffect(() => {
    if (ctx.tab === "growth-monitor") {
      loadMeta();
      loadWatches();
      loadHealthSummary();
      if (window.__chGrowthPreset) {
        const pending = window.__chGrowthPreset;
        window.__chGrowthPreset = null;
        openCreateSheet(pending);
      }
    }
  }, [ctx.tab, loadMeta, loadWatches, loadHealthSummary, openCreateSheet]);

  useEffect(() => {
    if (ctx.tab === "growth-monitor") {
      loadAlerts();
    }
  }, [ctx.tab, loadAlerts]);

  // 后台按当前顶栏平台范围同步角标（切平台时实时刷新，防止串显全平台总数）
  useEffect(() => {
    if (ctx.tab === "growth-monitor") return;
    let cancelled = false;
    const scopePf = ctx.globalMode ? "" : String(ctx.platform || "");
    const t = setTimeout(() => {
      const qs = scopePf && scopePf !== "all" ? `?platform=${encodeURIComponent(scopePf)}` : "";
      matrixApi(`/api/growth-watches${qs}`)
        .then(res => {
          if (cancelled) return;
          const badge = document.getElementById("tb-growth");
          if (badge) {
            badge.textContent = String(Number(res?.kpi?.active_watches || res?.kpi?.total_watches || 0));
          }
        })
        .catch(() => {});
    }, 140);
    return () => {
      cancelled = true;
      clearTimeout(t);
    };
  }, [ctx.tab, ctx.globalMode, ctx.platform]);

  useEffect(() => {
    const syncLiveScanning = () => {
      const list = window.CreatorHubProgress?.getTasks?.() || [];
      const activeIds = list
        .filter(t => t?.category === "growth_scan" && ["queued", "running"].includes(t.status))
        .map(t => Number(t.extra?.watch_id || String(t.task_key || "").split(":")[1] || 0))
        .filter(Boolean);
      if (activeIds.length) {
        setScanningIds(prev => {
          let changed = false;
          const next = { ...prev };
          activeIds.forEach(id => {
            if (!next[id]) {
              next[id] = true;
              changed = true;
            }
          });
          return changed ? next : prev;
        });
      }
    };
    syncLiveScanning();

    const onRefresh = () => {
      if (ctx.tab !== "growth-monitor") return;
      loadMeta();
      loadWatches();
      loadAlerts();
      loadHealthSummary();
      if (selectedWatchId) {
        loadWatchDetail(selectedWatchId);
        if (subTab === "trend" && trendViewMode === "single" && selectedItemId) {
          loadTrend(selectedWatchId, selectedItemId, trendDays);
        }
        if (subTab === "trend" && trendViewMode === "compare" && compareIds.length >= 2) {
          loadCompare(selectedWatchId, compareIds, trendDays);
        }
      }
    };
    const onCreate = e => {
      const preset = (e && e.detail && typeof e.detail === "object") ? e.detail : (window.__chGrowthPreset || null);
      if (window.__chGrowthPreset) window.__chGrowthPreset = null;
      openCreateSheet(preset);
    };
    const onProgress = e => {
      if (e?.detail?.kind === "snapshot") {
        syncLiveScanning();
        return;
      }
      const t = e?.detail?.task;
      if (!t || t.category !== "growth_scan") return;
      const wid = Number(t.extra?.watch_id || String(t.task_key || "").split(":")[1] || 0);
      if (["queued", "running"].includes(t.status)) {
        if (wid) setScanningIds(prev => (prev[wid] ? prev : { ...prev, [wid]: true }));
        return;
      }
      if (["completed", "failed", "canceled", "skipped"].includes(t.status)) {
        if (wid) {
          setScanningIds(prev => {
            if (!prev[wid]) return prev;
            const next = { ...prev };
            delete next[wid];
            return next;
          });
        }
        if (watchedScansRef.current.has(t.task_key)) {
          watchedScansRef.current.delete(t.task_key);
          const res = t.extra?.result;
          if (t.status === "failed") {
            matrixToast(`采集未完成：${t.error || res?.error || "未知错误"}（未写入脏数据）`, "err", 5200);
          } else if (t.status === "skipped" || res?.skipped) {
            matrixToast(`采集已延后：${res?.reason || res?.skipped || t.error || "风控暂缓"}`, "info", 5000);
          } else if (res) {
            const alertNote = res.alerts_triggered ? `，命中 ${res.alerts_triggered} 条预警` : "";
            matrixToast(`采集完成：已记录 ${res.saved ?? 0} 条作品快照${alertNote}`, "ok", 4500);
          }
        }
      }
    };
    window.addEventListener("creatorhub:growth:refresh", onRefresh);
    window.addEventListener("creatorhub:growth:create", onCreate);
    window.addEventListener("creatorhub:progress:update", onProgress);
    return () => {
      window.removeEventListener("creatorhub:growth:refresh", onRefresh);
      window.removeEventListener("creatorhub:growth:create", onCreate);
      window.removeEventListener("creatorhub:progress:update", onProgress);
    };
  });

  // 切换监控任务时重置对比选择与搜索词
  useEffect(() => {
    setCompareIds([]);
    setCompareData(null);
    setTrendViewMode("single");
    setWorkSearch("");
  }, [selectedWatchId]);

  useEffect(() => {
    if (ctx.tab === "growth-monitor" && subTab === "trend" && selectedWatchId) {
      loadWatchDetail(selectedWatchId);
    }
  }, [ctx.tab, subTab, selectedWatchId, loadWatchDetail]);

  useEffect(() => {
    if (ctx.tab === "growth-monitor" && subTab === "trend" && trendViewMode === "single" && selectedWatchId && selectedItemId) {
      loadTrend(selectedWatchId, selectedItemId, trendDays);
    }
  }, [ctx.tab, subTab, trendViewMode, selectedWatchId, selectedItemId, trendDays, loadTrend]);

  useEffect(() => {
    if (ctx.tab === "growth-monitor" && subTab === "trend" && trendViewMode === "compare" && selectedWatchId && compareIds.length >= 2) {
      loadCompare(selectedWatchId, compareIds, trendDays);
    }
  }, [ctx.tab, subTab, trendViewMode, selectedWatchId, compareIds, trendDays, loadCompare]);

  const openEditSheet = w => {
    loadMeta();
    setEditingWatch(w);
    setForm({
      platform: w.platform,
      scope_kind: w.scope_kind,
      account_id: w.account_id ? String(w.account_id) : "",
      url_or_id: w.target_url || w.target_id_ref || "",
      alias: w.alias || "",
      recent_works: Number(w.recent_works || 0),
      recent_days: Number(w.recent_days || 0),
      enrich_detail_metrics: Boolean(w.enrich_detail_metrics),
      enrich_detail_limit: Math.max(1, Math.min(20, Number(w.enrich_detail_limit || 10))),
      health_alert_enabled: Boolean(w.health_alert_enabled),
      zero_play_hours: Number(w.zero_play_hours || 6),
      interval_minutes: Math.max(5, Math.round(Number(w.interval_seconds || 1800) / 60)),
      notify_enabled: Boolean(w.notify_enabled),
      notify_channel_ids: Array.isArray(w.notify_channel_ids) ? [...w.notify_channel_ids] : [],
      notify_payload: normalizeGrowthNotifyPayload(w.notify_payload, notifySchema),
      repeat_minutes: Math.round(Number(w.repeat_interval_seconds || 0) / 60),
      alert_on_baseline: Boolean(w.alert_on_baseline),
      merge_notifications: Boolean(w.merge_notifications),
      scan_now: false,
      rules: (w.rules || []).map((r, i) => ({
        _key: `e_${r.id || i}`,
        id: r.id || null,
        name: r.name || "",
        metric: r.metric || "like_count",
        condition_type: r.condition_type || "total",
        threshold: Number(r.threshold || 0),
        window_minutes: Number(r.window_minutes || 60),
        once_per_work: Boolean(r.once_per_work),
        enabled: Boolean(r.enabled),
      })),
    });
    setSheetOpen(true);
  };

  const handleParseLink = async () => {
    if (!form?.url_or_id?.trim() || parsingLink) return;
    setParsingLink(true);
    try {
      const preferredPf = form.platform || (!ctx.globalMode ? ctx.platform : "");
      const res = await matrixApi("/api/growth-watches/parse-link", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text: form.url_or_id.trim(),
          platform: "",
          preferred_platform: preferredPf,
          account_id: form.account_id ? Number(form.account_id) : null,
        }),
      });
      if (res?.ok) {
        const nextPf = res.platform || form.platform;
        const pfAccs = allAccounts.filter(a => a.platform === nextPf && a.status === "active");
        const keepAcc = pfAccs.some(a => String(a.id) === String(form.account_id));
        const safeAcc = res.scope_kind === "creator"
          ? (pfAccs.find(a => a.account_role !== "publish") || pfAccs[0])
          : pfAccs[0];
        setForm(prev => ({
          ...prev,
          platform: nextPf,
          scope_kind: res.scope_kind || prev.scope_kind,
          url_or_id: res.converted && res.target_url ? res.target_url : prev.url_or_id,
          account_id: keepAcc ? prev.account_id : (safeAcc ? String(safeAcc.id) : ""),
        }));
        const verb = res.converted ? "已自动转化并识别" : "已识别";
        matrixToast(
          `${verb}：${res.platform_label} · ${SCOPE_META[res.scope_kind]?.label || res.scope_kind}（${res.title || res.target_id_ref}）`,
          "ok"
        );
      }
    } catch (err) {
      matrixToast(`链接识别失败: ${err.message}`, "err");
    } finally {
      setParsingLink(false);
    }
  };

  const handleSaveForm = async () => {
    if (!form || saving) return;
    const intervalSec = Math.round(Number(form.interval_minutes || 30) * 60);
    if (intervalSec < 300 || intervalSec > 86400) {
      matrixToast("监控频率须在 5 分钟 ~ 1440 分钟（24 小时）之间", "err");
      return;
    }
    const enrichLimit = Math.round(Number(form.enrich_detail_limit || 10));
    if (enrichLimit < 1 || enrichLimit > 20) {
      matrixToast("单轮深度补全上限须在 1~20 条作品之间", "err");
      return;
    }
    const zeroHours = Number(form.zero_play_hours || 6);
    if (!Number.isFinite(zeroHours) || zeroHours < 0.5 || zeroHours > 168) {
      matrixToast("持续 0 播预警小时数须在 0.5 ~ 168 小时之间", "err");
      return;
    }
    const repeatSec = Math.max(0, Math.round(Number(form.repeat_minutes || 0) * 60));
    const rulesPayload = (form.rules || []).map(r => ({
      id: r.id || null,
      name: (r.name || "").trim(),
      metric: r.metric,
      condition_type: r.condition_type,
      threshold: Number(r.threshold || 0),
      window_minutes: r.condition_type === "window_delta" ? Math.round(Number(r.window_minutes || 60)) : 60,
      once_per_work: r.condition_type === "total" ? Boolean(r.once_per_work) : false,
      enabled: Boolean(r.enabled),
    }));
    for (let i = 0; i < rulesPayload.length; i++) {
      if (!Number.isFinite(rulesPayload[i].threshold) || rulesPayload[i].threshold <= 0) {
        matrixToast(`第 ${i + 1} 条预警规则的目标值须大于 0`, "err");
        return;
      }
      if (
        rulesPayload[i].condition_type === "window_delta" &&
        (rulesPayload[i].window_minutes < 15 || rulesPayload[i].window_minutes > 10080)
      ) {
        matrixToast(`第 ${i + 1} 条规则滑动时间窗须在 15 ~ 10080 分钟之间`, "err");
        return;
      }
    }

    setSaving(true);
    try {
      if (editingWatch) {
        await matrixApi(`/api/growth-watches/${editingWatch.id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            account_id: form.account_id ? Number(form.account_id) : 0,
            recent_works: Number(form.recent_works || 0),
            recent_days: Number(form.recent_days || 0),
            enrich_detail_metrics: Boolean(form.enrich_detail_metrics),
            enrich_detail_limit: enrichLimit,
            health_alert_enabled: Boolean(form.health_alert_enabled),
            zero_play_hours: zeroHours,
            interval_seconds: intervalSec,
            notify_enabled: Boolean(form.notify_enabled),
            notify_channel_ids: form.notify_channel_ids || [],
            notify_payload: normalizeGrowthNotifyPayload(form.notify_payload, notifySchema),
            repeat_interval_seconds: repeatSec,
            alert_on_baseline: Boolean(form.alert_on_baseline),
            merge_notifications: Boolean(form.merge_notifications),
            alias: (form.alias || "").trim(),
            rules: rulesPayload,
          }),
        });
        matrixToast("增长监控配置已更新", "ok");
      } else {
        const res = await matrixApi("/api/growth-watches", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            platform: form.platform,
            scope_kind: form.scope_kind,
            account_id: form.account_id ? Number(form.account_id) : null,
            url_or_id: (form.url_or_id || "").trim(),
            recent_works: Number(form.recent_works || 0),
            recent_days: Number(form.recent_days || 0),
            enrich_detail_metrics: Boolean(form.enrich_detail_metrics),
            enrich_detail_limit: enrichLimit,
            health_alert_enabled: Boolean(form.health_alert_enabled),
            zero_play_hours: zeroHours,
            interval_seconds: intervalSec,
            enabled: true,
            notify_enabled: Boolean(form.notify_enabled),
            notify_channel_ids: form.notify_channel_ids || [],
            notify_payload: normalizeGrowthNotifyPayload(form.notify_payload, notifySchema),
            repeat_interval_seconds: repeatSec,
            alert_on_baseline: Boolean(form.alert_on_baseline),
            merge_notifications: Boolean(form.merge_notifications),
            alias: (form.alias || "").trim(),
            rules: rulesPayload,
            scan_now: Boolean(form.scan_now),
          }),
        });
        matrixToast(
          form.scan_now ? "已创建监控任务并开始首次基线采集" : "已创建作品增长监控任务",
          "ok"
        );
        if (res?.item?.id) setSelectedWatchId(res.item.id);
      }
      setSheetOpen(false);
      await Promise.all([loadWatches(), loadHealthSummary()]);
      if (editingWatch && selectedWatchId === editingWatch.id) {
        loadWatchDetail(editingWatch.id);
      }
    } catch (err) {
      matrixToast(err.message || "保存失败", "err");
    } finally {
      setSaving(false);
    }
  };

  const handleToggleEnabled = async w => {
    try {
      await matrixApi(`/api/growth-watches/${w.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: !w.enabled }),
      });
      matrixToast(w.enabled ? `已暂停「${w.display_title}」` : `已恢复「${w.display_title}」`, "ok");
      loadWatches();
      loadHealthSummary();
    } catch (err) {
      matrixToast(`操作失败: ${err.message}`, "err");
    }
  };

  const handleScanNow = async w => {
    if (scanningIds[w.id]) return;
    setScanningIds(prev => ({ ...prev, [w.id]: true }));
    let queuedInBg = false;
    try {
      const res = await matrixApi(`/api/growth-watches/${w.id}/scan?async_mode=true`, { method: "POST", quiet: true });
      if (res?.async && res?.queued) {
        queuedInBg = true;
        if (res.task_key) watchedScansRef.current.add(res.task_key);
        matrixToast(
          res.already_running
            ? `「${w.display_title}」正在后台采集中，可在顶栏「活动中心」查看进度`
            : `已开始后台采集「${w.display_title}」，可在顶栏「活动中心」查看实时进度`,
          "info",
          4200
        );
        return;
      }
      if (res?.skipped) {
        matrixToast(`采集已延后：${res.reason || res.skipped}`, "info");
      } else if (!res?.ok) {
        matrixToast(`采集未完成：${res?.error || "未知错误"}（未写入脏数据）`, "err");
      } else {
        const alertNote = res.alerts_triggered ? `，命中 ${res.alerts_triggered} 条预警` : "";
        matrixToast(`采集完成：已记录 ${res.saved} 条作品快照${alertNote}`, "ok");
      }
      await Promise.all([loadWatches(), loadHealthSummary()]);
      if (selectedWatchId === w.id) {
        await loadWatchDetail(w.id);
        if (trendViewMode === "single" && selectedItemId) await loadTrend(w.id, selectedItemId, trendDays);
        if (trendViewMode === "compare" && compareIds.length >= 2) await loadCompare(w.id, compareIds, trendDays);
      }
    } catch (err) {
      matrixToast(`采集失败: ${err.message}`, "err");
    } finally {
      if (!queuedInBg) {
        setScanningIds(prev => {
          const next = { ...prev };
          delete next[w.id];
          return next;
        });
      }
    }
  };

  const handleDeleteWatch = async w => {
    const ok = typeof window.uiConfirm === "function"
      ? await window.uiConfirm({
          title: "删除增长监控任务",
          message: `确定删除「${w.display_title}」及其全部历史快照、预警规则与触发记录吗？此操作不可撤销。`,
          confirmText: "确认删除",
          danger: true,
        })
      : window.confirm(`确定删除「${w.display_title}」及其全部历史快照吗？`);
    if (!ok) return;
    try {
      await matrixApi(`/api/growth-watches/${w.id}`, { method: "DELETE" });
      matrixToast("已删除监控任务", "ok");
      loadWatches();
      loadHealthSummary();
    } catch (err) {
      matrixToast(`删除失败: ${err.message}`, "err");
    }
  };

  const handleAdoptAccount = async row => {
    if (adoptingIds[row.account_id]) return;
    setAdoptingIds(prev => ({ ...prev, [row.account_id]: true }));
    try {
      const res = await matrixApi("/api/growth-watches/adopt-account", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          account_id: row.account_id,
          interval_seconds: 1800,
          recent_works: 15,
          recent_days: 14,
          zero_play_hours: 6.0,
          enrich_detail_metrics: Boolean(row.can_enrich),
          scan_now: true,
        }),
      });
      matrixToast(
        res?.created
          ? `已为「${row.display_name}」创建增长+健康监控并开始首次采集`
          : `已为「${row.display_name}」开启作品健康与 0 播预警`,
        "ok"
      );
      await Promise.all([loadWatches(), loadHealthSummary()]);
    } catch (err) {
      matrixToast(`接入失败: ${err.message}`, "err");
    } finally {
      setAdoptingIds(prev => {
        const next = { ...prev };
        delete next[row.account_id];
        return next;
      });
    }
  };

  const toggleCompareItem = (itemId, e) => {
    if (e) e.stopPropagation();
    setCompareIds(prev => {
      if (prev.includes(itemId)) {
        const next = prev.filter(x => x !== itemId);
        if (next.length < 2 && trendViewMode === "compare") setTrendViewMode("single");
        return next;
      }
      if (prev.length >= 5) {
        matrixToast("最多同时选择 5 条作品同屏对比", "info");
        return prev;
      }
      return [...prev, itemId];
    });
  };

  const openTrendForWatch = w => {
    const wid = typeof w === "object" ? w.id : w;
    setSelectedWatchId(wid);
    setSubTab("trend");
  };

  const formPlatformAccounts = useMemo(() => {
    if (!form) return [];
    return allAccounts.filter(a => a.platform === form.platform);
  }, [allAccounts, form]);

  const formCaps = useMemo(() => {
    if (!form) return {};
    return caps?.[form.platform]?.[form.scope_kind] || {};
  }, [caps, form]);

  const selectedWatchObj = useMemo(
    () => watches.find(w => w.id === selectedWatchId) || watchDetail?.watch || null,
    [watches, selectedWatchId, watchDetail]
  );

  // 过滤 & 排序追踪作品（排行榜）
  const filteredSortedWorks = useMemo(() => {
    const raw = Array.isArray(watchDetail?.items) ? [...watchDetail.items] : [];
    const kw = workSearch.trim().toLowerCase();
    const list = kw
      ? raw.filter(it =>
          String(it.title || "").toLowerCase().includes(kw) ||
          String(it.item_id || "").toLowerCase().includes(kw)
        )
      : raw;

    const numVal = v => (v === null || v === undefined || Number.isNaN(Number(v)) ? -Infinity : Number(v));
    const bestDelta = it => {
      const pd = numVal(it.play_delta);
      const ld = numVal(it.like_delta);
      return pd > -Infinity ? pd : ld;
    };
    const bestRate = it => {
      const pr = numVal(it.play_rate_per_hour);
      const lr = numVal(it.like_rate_per_hour);
      return pr > -Infinity ? pr : lr;
    };

    if (workSort === "play_desc") {
      list.sort((a, b) => numVal(b.play_count) - numVal(a.play_count));
    } else if (workSort === "like_desc") {
      list.sort((a, b) => numVal(b.like_count) - numVal(a.like_count));
    } else if (workSort === "delta_desc") {
      list.sort((a, b) => bestDelta(b) - bestDelta(a));
    } else if (workSort === "rate_desc") {
      list.sort((a, b) => bestRate(b) - bestRate(a));
    }
    return list;
  }, [watchDetail, workSearch, workSort]);

  const selectedTrackedItem = useMemo(
    () => (watchDetail?.items || []).find(it => it.item_id === selectedItemId) || trendData?.item || null,
    [watchDetail, selectedItemId, trendData]
  );

  const healthAbnormalCount = useMemo(() => {
    const sm = healthData?.summary;
    if (!sm) return 0;
    return Number(sm.zero_play_works || 0) + Number(sm.bad_status_works || 0);
  }, [healthData]);

  const handleExportOverview = () => {
    const qs = effectivePf && effectivePf !== "all" ? `?platform=${encodeURIComponent(effectivePf)}` : "";
    downloadExportFile(`/api/growth-watches/export.xlsx${qs}`, "creatorhub_growth_overview.xlsx");
  };

  const handleExportWatch = () => {
    if (!selectedWatchObj) return;
    downloadExportFile(
      `/api/growth-watches/${selectedWatchObj.id}/export.xlsx?days=${trendDays}`,
      `creatorhub_growth_watch_${selectedWatchObj.id}.xlsx`
    );
  };

  const handleExportWorkCsv = () => {
    if (!selectedWatchObj || !selectedTrackedItem) return;
    downloadExportFile(
      `/api/growth-watches/${selectedWatchObj.id}/items/${encodeURIComponent(selectedTrackedItem.item_id)}/trend.csv?days=${Math.max(trendDays, 90)}`,
      `creatorhub_trend_${selectedTrackedItem.item_id}.csv`
    );
  };

  return (
    <div className="gm-root">
      {/* 1. 顶部 Bento KPI 卡（4 格，Apple HIG 静谧层次 + tabular-nums） */}
      <div className="gm-kpi-grid" aria-label="增长监控概览统计">
        <div className="gm-kpi-card">
          <div className="gm-kpi-ic is-acc"><Icon name="activity" /></div>
          <div className="gm-kpi-body">
            <span className="gm-kpi-label">运行中任务</span>
            <strong className="gm-kpi-val">{Number(kpi.active_watches || 0).toLocaleString()}</strong>
            <span className="gm-kpi-sub">共 {Number(kpi.total_watches || 0)} 个 · 暂停 {Number(kpi.paused_watches || 0)}</span>
          </div>
        </div>
        <div className="gm-kpi-card">
          <div className="gm-kpi-ic is-blue"><Icon name="film" /></div>
          <div className="gm-kpi-body">
            <span className="gm-kpi-label">追踪作品数</span>
            <strong className="gm-kpi-val">{Number(kpi.tracked_works || 0).toLocaleString()}</strong>
            <span className="gm-kpi-sub">
              {Number(kpi.error_watches || 0) > 0
                ? `${kpi.error_watches} 个任务最近采集有报错`
                : "采集失败不写脏点"}
            </span>
          </div>
        </div>
        <div className="gm-kpi-card">
          <div className="gm-kpi-ic is-emerald"><Icon name="trending" /></div>
          <div className="gm-kpi-body">
            <span className="gm-kpi-label">历史有效快照</span>
            <strong className="gm-kpi-val">{Number(kpi.total_snapshots || 0).toLocaleString()}</strong>
            <span className="gm-kpi-sub">自动保留近 90 天记录</span>
          </div>
        </div>
        <div className="gm-kpi-card">
          <div className="gm-kpi-ic is-amber"><Icon name="bell" /></div>
          <div className="gm-kpi-body">
            <span className="gm-kpi-label">近 24 小时预警</span>
            <strong className="gm-kpi-val">{Number(kpi.alerts_24h || 0).toLocaleString()}</strong>
            <span className="gm-kpi-sub">飞书 / 钉钉 / 企微 / Bark / TG</span>
          </div>
        </div>
      </div>

      {/* 2. 主导航工具栏（4 标签 Segmented Control + 筛选与导出） */}
      <div className="gm-toolbar">
        <div className="gm-seg" ref={segRef} role="group" aria-label="增长监控视图切换">
          {[
            { id: "watches", label: "监控任务", count: watches.length },
            { id: "trend", label: "数据与趋势" },
            { id: "health", label: "账号健康", count: healthAbnormalCount > 0 ? healthAbnormalCount : undefined, warn: healthAbnormalCount > 0 },
            { id: "alerts", label: "预警记录", count: alertsMeta.total || alerts.length },
          ].map(tab => (
            <button
              key={tab.id}
              type="button"
              className="gm-seg-btn"
              aria-pressed={subTab === tab.id}
              onClick={() => setSubTab(tab.id)}
            >
              <span>{tab.label}</span>
              {tab.count !== undefined && tab.count > 0 && (
                <b className={`gm-seg-cnt ${tab.warn ? "is-warn" : ""}`}>{tab.count}</b>
              )}
            </button>
          ))}
        </div>

        <div className="gm-toolbar-right">
          {subTab === "watches" && (
            <>
              <label className="wb-search-field gm-search">
                <Icon name="search" />
                <input
                  type="search"
                  value={query}
                  onChange={e => setQuery(e.target.value)}
                  placeholder="搜索任务 / 账号"
                  aria-label="搜索增长监控任务"
                />
              </label>
              {ctx.globalMode && (
                <SelectBox
                  value={pfFilter}
                  onChange={setPfFilter}
                  ariaLabel="按平台筛选"
                  options={[
                    { value: "auto", label: "全部平台" },
                    ...PLATFORMS.map(p => ({ value: p.id, label: p.name, dot: p.color })),
                  ]}
                />
              )}
              <div className="gm-filter-pills" role="group" aria-label="状态筛选">
                {[
                  { id: "all", label: "全部" },
                  { id: "active", label: "运行中" },
                  { id: "paused", label: "已暂停" },
                  { id: "error", label: "有异常" },
                ].map(f => (
                  <button
                    key={f.id}
                    type="button"
                    className={`gm-pill ${statusFilter === f.id ? "is-active" : ""}`}
                    onClick={() => setStatusFilter(f.id)}
                  >
                    {f.label}
                  </button>
                ))}
              </div>
              <button
                type="button"
                className="ghost sm"
                onClick={handleExportOverview}
                data-tip="导出全部监控任务、追踪作品与预警记录（Excel）"
                aria-label="导出汇总报表"
              >
                <Icon name="download" />导出
              </button>
            </>
          )}

          {subTab === "health" && (
            <>
              {ctx.globalMode && (
                <SelectBox
                  value={pfFilter}
                  onChange={setPfFilter}
                  ariaLabel="按平台筛选账号"
                  options={[
                    { value: "auto", label: "全部平台" },
                    ...PLATFORMS.map(p => ({ value: p.id, label: p.name, dot: p.color })),
                  ]}
                />
              )}
              <button type="button" className="ghost sm" onClick={loadHealthSummary}>
                <Icon name="refresh" />刷新状态
              </button>
            </>
          )}
        </div>
      </div>

      {/* 3. 主内容区 */}
      <div className="gm-stage" ref={contentRef}>
        {/* ══ 视图 1：监控任务列表 ══ */}
        {subTab === "watches" && (
          watches.length === 0 ? (
            <div className="gm-empty-card">
              <div className="gm-empty-ic"><Icon name="trending" /></div>
              <h3>还没有作品增长监控任务</h3>
              <p>
                支持监控已登录账号作品、创作者主页近期作品或单条作品链接，定时保存播放量与点赞量快照，
                自动计算真实新增、滑动窗口累计增量与每小时增速，并在起量、0 播或状态异常时发送预警。
              </p>
              <div className="gm-empty-actions">
                <button type="button" onClick={() => openCreateSheet()}>
                  <Icon name="plus" />新建第一个增长监控
                </button>
                <button type="button" className="ghost" onClick={() => setSubTab("health")}>
                  <Icon name="shield" />从自有账号一键接入
                </button>
                <button type="button" className="ghost" onClick={() => window.CreatorHubBridge?.navigate?.("notifications", true)}>
                  <Icon name="bell" />配置通知渠道
                </button>
              </div>
            </div>
          ) : (() => {
            const pagedWatches = paginateSlice(watches, watchPage, watchPageSize);
            return (
              <>
                <div className="gm-watch-grid">
                  {pagedWatches.items.map(w => {
                const pf = PF_MAP[w.platform] || { name: w.platform, color: "var(--acc)" };
                const scopeInfo = SCOPE_META[w.scope_kind] || SCOPE_META.account;
                const isScanning = Boolean(scanningIds[w.id]);
                const activeRules = (w.rules || []).filter(r => r.enabled);
                return (
                  <article key={w.id} className={`gm-watch-card ${!w.enabled ? "is-paused" : ""}`}>
                    <div className="gm-wc-head">
                      <div className="gm-wc-identity">
                        {w.avatar ? (
                          <img className="gm-wc-avatar" src={safeThumb(w.avatar)} alt="" loading="lazy" />
                        ) : (
                          <div className="gm-wc-avatar is-fallback" style={{ "--pf-color": pf.color }}>
                            <Icon name={w.scope_kind === "work" ? "film" : "user"} />
                          </div>
                        )}
                        <div className="gm-wc-titles">
                          <div className="gm-wc-badges">
                            <span className="gm-pf-chip" style={{ "--pf-color": pf.color }}>
                              <i />{pf.name}
                            </span>
                            <span className="gm-scope-chip">{scopeInfo.short}</span>
                            <span className={`gm-status-chip ${w.enabled ? "is-live" : "is-paused"}`}>
                              {w.enabled ? "运行中" : "已暂停"}
                            </span>
                            {w.enrich_detail_metrics && (
                              <span className="gm-feature-chip is-enrich">
                                <Icon name="sparkles" />深度补全
                              </span>
                            )}
                            {w.health_alert_enabled && (
                              <span className="gm-feature-chip is-health">
                                <Icon name="shield" />0播/健康预警
                              </span>
                            )}
                          </div>
                          <h3 className="gm-wc-name" title={w.display_title}>{w.display_title}</h3>
                          <div className="gm-wc-sub">
                            {w.account_name ? (
                              <span className={w.account_status === "invalid" ? "is-danger" : ""}>
                                账号：{w.account_name}{w.account_status === "invalid" ? "（登录失效）" : ""}
                              </span>
                            ) : (
                              <span>匿名 / 协议直采</span>
                            )}
                            {w.scope_kind !== "work" && (
                              <span>
                                范围：{w.recent_works ? `最新 ${w.recent_works} 条` : "最多 100 条"}
                                {w.recent_days ? ` · 近 ${w.recent_days} 天` : ""}
                              </span>
                            )}
                          </div>
                        </div>
                      </div>

                      <div className="gm-wc-actions">
                        <button type="button" className="ghost sm" onClick={() => openTrendForWatch(w)}>
                          <Icon name="trending" />趋势
                        </button>
                        <button
                          type="button"
                          className="ghost sm"
                          disabled={isScanning}
                          onClick={() => handleScanNow(w)}
                          data-tip="立即执行一次实时采集"
                          aria-label="立即执行一次实时采集"
                        >
                          <Icon name="refresh" className={isScanning ? "gm-spin" : ""} />
                          {isScanning ? "采集中" : "采集"}
                        </button>
                        <button
                          type="button"
                          className="ghost sm"
                          onClick={() => handleToggleEnabled(w)}
                          data-tip={w.enabled ? "暂停定时任务" : "恢复定时任务"}
                          aria-label={w.enabled ? "暂停定时任务" : "恢复定时任务"}
                        >
                          <Icon name={w.enabled ? "pause" : "play"} />
                          {w.enabled ? "暂停" : "恢复"}
                        </button>
                        <button type="button" className="ghost sm" onClick={() => openEditSheet(w)} aria-label="编辑任务">
                          <Icon name="edit" />
                        </button>
                        <button type="button" className="ghost sm danger" onClick={() => handleDeleteWatch(w)} aria-label="删除任务">
                          <Icon name="trash" />
                        </button>
                      </div>
                    </div>

                    <div className="gm-wc-stats">
                      <div><span>追踪作品</span><b>{Number(w.tracked_work_count || 0)}</b></div>
                      <div><span>有效快照</span><b>{Number(w.snapshot_count || 0)}</b></div>
                      <div><span>触发预警</span><b>{Number(w.alert_count || 0)}</b></div>
                      <div><span>采集频率</span><b>每 {fmtInterval(w.interval_seconds)}</b></div>
                      <div><span>最近成功</span><b>{fmtShortTime(w.last_success_at)}</b></div>
                      <div><span>下次采集</span><b>{w.enabled ? fmtShortTime(w.next_auto_run_at) : "已暂停"}</b></div>
                    </div>

                    <div className="gm-wc-rules">
                      {activeRules.length > 0 ? (
                        activeRules.map(r => (
                          <span key={r.id} className="gm-rule-pill">
                            <Icon name="bell" />
                            <span>{r.label}</span>
                            {r.condition_type === "total" && r.once_per_work && <em>单次</em>}
                            {r.condition_type === "window_delta" && <em>滑窗</em>}
                          </span>
                        ))
                      ) : (
                        <span className="gm-rule-pill is-muted">
                          {w.health_alert_enabled ? "已开启作品健康/0播预警（暂未设增长阈值）" : "仅定时记录趋势（暂未启用预警规则）"}
                        </span>
                      )}
                      <span className={`gm-notify-pill ${w.notify_enabled ? "" : "is-off"}`}>
                        {w.notify_enabled
                          ? `通知：${w.bound_channels?.length ? w.bound_channels.map(c => c.name).join("、") : (w.notify_channel_ids?.length ? "指定渠道已失效" : "全部订阅渠道")}${w.notify_payload?.title_prefix ? ` · ${w.notify_payload.title_prefix}` : ""} · 冷却 ${w.repeat_interval_seconds ? fmtInterval(w.repeat_interval_seconds) : "无"}`
                          : "通知已关闭"}
                      </span>
                    </div>

                    {w.last_error && (
                      <div className="gm-wc-error" role="status">
                        <Icon name="warn" />
                        <span>最近采集未成功：{w.last_error}（已跳过写快照，不会产生虚假增量或误报）</span>
                      </div>
                    )}
                  </article>
                );
              })}
                </div>
                <RichPager
                  page={pagedWatches.page}
                  pages={pagedWatches.pages}
                  total={pagedWatches.total}
                  pageSize={pagedWatches.pageSize}
                  pageSizes={[8, 12, 24, 48]}
                  unitLabel="个任务"
                  ariaLabel="增长监控任务分页"
                  onPage={setWatchPage}
                  onPageSize={nextSize => {
                    setWatchPageSize(nextSize);
                    setWatchPage(1);
                  }}
                />
              </>
            );
          })()
        )}

        {/* ══ 视图 2：作品数据与历史趋势（含榜单排行 + 多作品同屏对比 + 报表导出） ══ */}
        {subTab === "trend" && (
          <div className="gm-trend-layout">
            <div className="gm-trend-bar">
              <div className="gm-trend-watch-pick">
                <span className="gm-field-lbl">监控任务</span>
                <SelectBox
                  value={selectedWatchId ? String(selectedWatchId) : ""}
                  onChange={v => setSelectedWatchId(Number(v))}
                  placeholder="请选择监控任务"
                  options={watches.map(w => ({
                    value: String(w.id),
                    label: `[${PF_MAP[w.platform]?.short || w.platform}] ${String(w.display_title || "").replace(/\s+/g, " ").trim()}`,
                    dot: PF_MAP[w.platform]?.color,
                    count: w.tracked_work_count,
                  }))}
                />
              </div>
              {selectedWatchObj && (
                <div className="gm-trend-bar-actions">
                  <button
                    type="button"
                    className="ghost sm"
                    onClick={handleExportWatch}
                    data-tip="导出当前任务的 4-Sheet 专业 Excel 分析报表"
                    aria-label="导出 Excel 报表"
                  >
                    <Icon name="download" />导出 Excel
                  </button>
                  <button
                    type="button"
                    className="ghost sm"
                    disabled={Boolean(scanningIds[selectedWatchObj.id])}
                    onClick={() => handleScanNow(selectedWatchObj)}
                  >
                    <Icon name="refresh" className={scanningIds[selectedWatchObj.id] ? "gm-spin" : ""} />
                    {scanningIds[selectedWatchObj.id] ? "正在采集…" : "立即采集一次"}
                  </button>
                  <button type="button" className="ghost sm" onClick={() => openEditSheet(selectedWatchObj)}>
                    <Icon name="settings" />规则与范围
                  </button>
                </div>
              )}
            </div>

            {!selectedWatchObj ? (
              <div className="gm-empty-card">
                <div className="gm-empty-ic"><Icon name="trending" /></div>
                <h3>请先新建或选择一个增长监控任务</h3>
                <p>创建并完成采集后，即可在这里查看每条作品的播放量与点赞量趋势曲线、多作品对比、相邻新增与每小时增速。</p>
                <button type="button" onClick={() => openCreateSheet()}><Icon name="plus" />新建增长监控</button>
              </div>
            ) : (
              <div className="gm-trend-split">
                {/* 左侧：作品排行榜 + 多选对比栏 + Inset Grouped 作品列表 */}
                <aside className="gm-work-list-panel" aria-label="追踪作品列表">
                  <div className="gm-panel-head">
                    <b>追踪作品 ({filteredSortedWorks.length}/{(watchDetail?.items || []).length})</b>
                    {selectedWatchObj.capabilities?.note && (
                      <span className="gm-cap-tip" data-tip={selectedWatchObj.capabilities.note} aria-label={selectedWatchObj.capabilities.note}>
                        <Icon name="info" />口径说明
                      </span>
                    )}
                  </div>

                  {(watchDetail?.items || []).length > 0 && (
                    <div className="gm-work-tools">
                      <label className="gm-work-search">
                        <Icon name="search" />
                        <input
                          type="search"
                          value={workSearch}
                          onChange={e => setWorkSearch(e.target.value)}
                          placeholder="筛选作品标题或 ID"
                          aria-label="筛选追踪作品"
                        />
                      </label>
                      <SelectBox
                        value={workSort}
                        onChange={setWorkSort}
                        ariaLabel="追踪作品排序"
                        options={WORK_SORT_OPTIONS}
                      />
                    </div>
                  )}

                  {compareIds.length > 0 && (
                    <div className="gm-compare-bar">
                      <span>已勾选 <b>{compareIds.length}/5</b> 条</span>
                      <div className="gm-compare-bar-btns">
                        <button
                          type="button"
                          className={`gm-pill sm ${trendViewMode === "compare" ? "is-active" : ""}`}
                          disabled={compareIds.length < 2}
                          onClick={() => setTrendViewMode(prev => (prev === "compare" ? "single" : "compare"))}
                        >
                          <Icon name="layers" />{trendViewMode === "compare" ? "看单作品" : "同屏对比"}
                        </button>
                        <button
                          type="button"
                          className="ghost sm"
                          onClick={() => { setCompareIds([]); setTrendViewMode("single"); }}
                        >
                          清空
                        </button>
                      </div>
                    </div>
                  )}

                  {filteredSortedWorks.length === 0 ? (
                    <div className="gm-work-empty">
                      <span>
                        {(watchDetail?.items || []).length === 0
                          ? "暂无作品数据，点击上方「立即采集一次」建立基线。"
                          : "没有匹配当前搜索词的作品。"}
                      </span>
                    </div>
                  ) : (() => {
                    const pagedWorks = paginateSlice(filteredSortedWorks, workPage, workPageSize);
                    return (
                      <>
                        <div className="gm-inset-list gm-work-scroll">
                          {pagedWorks.items.map(it => {
                        const isSel = trendViewMode === "single" && it.item_id === selectedItemId;
                        const cmpIdx = compareIds.indexOf(it.item_id);
                        const isCmp = cmpIdx >= 0;
                        const badStatus = isBadWorkStatus(it.work_status);
                        return (
                          <div
                            key={it.item_id}
                            role="button"
                            tabIndex={0}
                            className={`gm-work-row ${isSel ? "is-selected" : ""} ${isCmp ? "is-compared" : ""}`}
                            onClick={() => {
                              setSelectedItemId(it.item_id);
                              if (trendViewMode === "compare") setTrendViewMode("single");
                            }}
                            onKeyDown={e => {
                              if (e.key === "Enter" || e.key === " ") {
                                e.preventDefault();
                                setSelectedItemId(it.item_id);
                                if (trendViewMode === "compare") setTrendViewMode("single");
                              }
                            }}
                          >
                            <label
                              className="gm-work-check"
                              onClick={e => e.stopPropagation()}
                              data-tip="勾选参与多作品同屏趋势对比（2~5条）"
                              aria-label={`勾选对比 ${it.title || it.item_id}`}
                            >
                              <input
                                type="checkbox"
                                checked={isCmp}
                                onChange={e => toggleCompareItem(it.item_id, e)}
                              />
                              {isCmp && (
                                <i
                                  className="gm-cmp-dot"
                                  style={{ background: COMPARE_COLORS[cmpIdx % COMPARE_COLORS.length] }}
                                />
                              )}
                            </label>
                            <div className="gm-work-thumb-wrap">
                              {it.cover_url ? (
                                <img className="gm-work-thumb" src={safeThumb(it.cover_url)} alt="" loading="lazy" />
                              ) : (
                                <div className="gm-work-thumb is-fallback"><Icon name="film" /></div>
                              )}
                            </div>
                            <div className="gm-work-meta">
                              <div className="gm-work-title-row">
                                <span className="gm-work-title" title={it.title}>{it.title || it.item_id}</span>
                                {!it.active_in_scope && <em className="gm-mini-tag">归档</em>}
                                {it.zero_play_alerted && <em className="gm-mini-tag danger">0播</em>}
                                {badStatus && <em className="gm-mini-tag warn">{it.work_status}</em>}
                                {it.detail_enriched && <em className="gm-mini-tag ok">已补全</em>}
                              </div>
                              <div className="gm-work-nums">
                                <span>
                                  播放 <b>{fmtOptNum(it.play_count)}</b>
                                  {it.play_delta !== null && it.play_delta !== 0 && (
                                    <i className={it.play_delta > 0 ? "is-up" : "is-down"}>{fmtSignedDelta(it.play_delta)}</i>
                                  )}
                                </span>
                                <span>
                                  点赞 <b>{fmtOptNum(it.like_count)}</b>
                                  {it.like_delta !== null && it.like_delta !== 0 && (
                                    <i className={it.like_delta > 0 ? "is-up" : "is-down"}>{fmtSignedDelta(it.like_delta)}</i>
                                  )}
                                </span>
                              </div>
                              <div className="gm-work-foot">
                                <span>{it.snapshot_count} 次快照</span>
                                <span>{it.last_captured_at ? fmtShortTime(it.last_captured_at) : "—"}</span>
                              </div>
                            </div>
                          </div>
                        );
                      })}
                        </div>
                        <RichPager
                          compact
                          page={pagedWorks.page}
                          pages={pagedWorks.pages}
                          total={pagedWorks.total}
                          pageSize={pagedWorks.pageSize}
                          pageSizes={[8, 12, 24, 48]}
                          unitLabel="条作品"
                          ariaLabel="追踪作品列表分页"
                          onPage={setWorkPage}
                          onPageSize={nextSize => {
                            setWorkPageSize(nextSize);
                            setWorkPage(1);
                          }}
                        />
                      </>
                    );
                  })()}
                </aside>

                {/* 右侧：单作品详情趋势 OR 多作品同屏对比 */}
                <section className="gm-chart-panel">
                  {trendViewMode === "compare" && compareIds.length >= 2 ? (
                    <>
                      <div className="gm-chart-work-head">
                        <div className="gm-chart-work-copy">
                          <h3>多作品同屏趋势对比（已选 {compareIds.length} 条）</h3>
                          <div className="gm-chart-work-sub">
                            <span>点击图例可隐藏/显示单条曲线 · 鼠标悬停可同屏查看各作品数值</span>
                          </div>
                        </div>
                        <button type="button" className="ghost sm" onClick={() => setTrendViewMode("single")}>
                          <Icon name="back" />返回单作品详情
                        </button>
                      </div>

                      <div className="gm-chart-controls">
                        <div className="gm-mini-seg" role="group" aria-label="对比指标">
                          {METRIC_META.map(m => (
                            <button
                              key={m.key}
                              type="button"
                              className={trendMetric === m.key ? "is-active" : ""}
                              onClick={() => setTrendMetric(m.key)}
                            >
                              {m.short}
                            </button>
                          ))}
                        </div>
                        <div className="gm-compare-right-ctrls">
                          <div className="gm-mini-seg" role="group" aria-label="图表指标维度">
                            {[
                              { id: "total", label: "累计总量" },
                              { id: "delta", label: "单次新增" },
                              { id: "rate_per_hour", label: "每小时增速" },
                            ].map(m => (
                              <button
                                key={m.id}
                                type="button"
                                className={trendMode === m.id ? "is-active" : ""}
                                onClick={() => setTrendMode(m.id)}
                              >
                                {m.label}
                              </button>
                            ))}
                          </div>
                          <div className="gm-mini-seg" role="group" aria-label="时间范围">
                            {[7, 30, 90].map(d => (
                              <button
                                key={d}
                                type="button"
                                className={trendDays === d ? "is-active" : ""}
                                onClick={() => setTrendDays(d)}
                              >
                                近 {d} 天
                              </button>
                            ))}
                          </div>
                        </div>
                      </div>

                      <div className={`gm-chart-box ${loadingCompare ? "is-loading" : ""}`}>
                        <GrowthCompareChart
                          series={compareData?.series || []}
                          metricKey={trendMetric}
                          chartMode={trendMode}
                        />
                      </div>

                      {/* 对比作品横向指标速览表 */}
                      {(compareData?.series || []).length > 0 && (
                        <div className="gm-history-block">
                          <div className="gm-panel-head">
                            <b>对比作品最新数据速览</b>
                            <span className="mut">点击任意作品名称可切回该作品完整明细</span>
                          </div>
                          <div className="gm-history-table-wrap">
                            <table className="gm-history-table">
                              <thead>
                                <tr>
                                  <th>作品</th>
                                  <th>播放量 / 新增 / 增速</th>
                                  <th>点赞量 / 新增 / 增速</th>
                                  <th>评论 / 收藏 / 分享</th>
                                  <th>快照数</th>
                                </tr>
                              </thead>
                              <tbody>
                                {(compareData?.series || []).map((entry, idx) => {
                                  const it = entry.item || {};
                                  const color = COMPARE_COLORS[idx % COMPARE_COLORS.length];
                                  return (
                                    <tr key={it.item_id || idx}>
                                      <td>
                                        <button
                                          type="button"
                                          className="gm-inline-link-btn"
                                          onClick={() => {
                                            setSelectedItemId(it.item_id);
                                            setTrendViewMode("single");
                                          }}
                                        >
                                          <i className="gm-cmp-dot" style={{ background: color }} />
                                          <span>{it.title || it.item_id}</span>
                                        </button>
                                      </td>
                                      <td className="gm-td-num">
                                        <b>{fmtOptNum(it.play_count)}</b>
                                        {it.play_delta !== null && it.play_delta !== undefined && (
                                          <span className={`gm-td-delta ${it.play_delta > 0 ? "is-up" : it.play_delta < 0 ? "is-down" : ""}`}>
                                            {fmtSignedDelta(it.play_delta)}
                                          </span>
                                        )}
                                        {it.play_rate_per_hour !== null && it.play_rate_per_hour !== undefined && (
                                          <span className="gm-td-rate">{fmtOptNum(it.play_rate_per_hour)}/h</span>
                                        )}
                                      </td>
                                      <td className="gm-td-num">
                                        <b>{fmtOptNum(it.like_count)}</b>
                                        {it.like_delta !== null && it.like_delta !== undefined && (
                                          <span className={`gm-td-delta ${it.like_delta > 0 ? "is-up" : it.like_delta < 0 ? "is-down" : ""}`}>
                                            {fmtSignedDelta(it.like_delta)}
                                          </span>
                                        )}
                                        {it.like_rate_per_hour !== null && it.like_rate_per_hour !== undefined && (
                                          <span className="gm-td-rate">{fmtOptNum(it.like_rate_per_hour)}/h</span>
                                        )}
                                      </td>
                                      <td className="gm-td-num">
                                        {fmtOptNum(it.comment_count)} / {fmtOptNum(it.collect_count)} / {fmtOptNum(it.share_count)}
                                      </td>
                                      <td className="gm-td-num">{it.snapshot_count || 0}</td>
                                    </tr>
                                  );
                                })}
                              </tbody>
                            </table>
                          </div>
                        </div>
                      )}
                    </>
                  ) : selectedTrackedItem ? (
                    <>
                      <div className="gm-chart-work-head">
                        <div className="gm-chart-work-copy">
                          {(() => {
                            const fullTitle = String(selectedTrackedItem.title || selectedTrackedItem.item_id || "").trim();
                            const isLong = fullTitle.length > 68 || fullTitle.includes("\n");
                            return (
                              <>
                                <h3
                                  className={`gm-chart-work-title ${titleExpanded ? "is-expanded" : ""}`}
                                  title={fullTitle}
                                >
                                  {fullTitle}
                                </h3>
                                {isLong && (
                                  <button
                                    type="button"
                                    className="gm-title-toggle"
                                    onClick={() => setTitleExpanded(v => !v)}
                                  >
                                    {titleExpanded ? "收起标题" : "展开完整标题"}
                                  </button>
                                )}
                              </>
                            );
                          })()}
                          <div className="gm-chart-work-sub">
                            {selectedTrackedItem.author_name && <span>作者：{selectedTrackedItem.author_name}</span>}
                            {selectedTrackedItem.publish_time > 0 && <span>发布：{fmtShortTime(selectedTrackedItem.publish_time)}</span>}
                            <span>已采集 {selectedTrackedItem.snapshot_count} 个有效点</span>
                            {selectedTrackedItem.detail_enriched && <span className="gm-mini-tag ok">已深度补全</span>}
                            {selectedTrackedItem.zero_play_alerted && <span className="gm-mini-tag danger">触发 0 播预警</span>}
                            {selectedTrackedItem.work_status && (
                              <span className={`gm-mini-tag ${isBadWorkStatus(selectedTrackedItem.work_status) ? "warn" : ""}`}>
                                状态：{selectedTrackedItem.work_status}
                              </span>
                            )}
                            {selectedTrackedItem.last_gap_break && <span className="gm-mini-tag warn">最近一次含停机断档</span>}
                          </div>
                        </div>
                        <div className="gm-chart-work-actions">
                          {compareIds.length >= 2 && (
                            <button type="button" className="ghost sm" onClick={() => setTrendViewMode("compare")}>
                              <Icon name="layers" />查看对比 ({compareIds.length})
                            </button>
                          )}
                          <button
                            type="button"
                            className="ghost sm"
                            onClick={handleExportWorkCsv}
                            data-tip="导出该作品全部历史快照为 CSV（UTF-8 BOM）"
                            aria-label="导出单作品 CSV"
                          >
                            <Icon name="download" />导出 CSV
                          </button>
                          {(selectedTrackedItem.source_url || platformExternalWorkUrl(selectedTrackedItem.platform, selectedTrackedItem.item_id)) && (
                            <a
                              className="ghost sm gm-ext-link"
                              href={selectedTrackedItem.source_url || platformExternalWorkUrl(selectedTrackedItem.platform, selectedTrackedItem.item_id)}
                              target="_blank"
                              rel="noopener noreferrer"
                            >
                              <Icon name="external" />原作品
                            </a>
                          )}
                        </div>
                      </div>

                      {/* 5 项指标卡片 */}
                      <div className="gm-metric-strip">
                        {METRIC_META.map(m => {
                          const val = selectedTrackedItem[m.key];
                          const delta = selectedTrackedItem[m.deltaKey];
                          const rate = selectedTrackedItem[m.rateKey];
                          const approx = Boolean(selectedTrackedItem.approx_metrics?.[m.key]);
                          const avail = val !== null && val !== undefined;
                          const isCur = trendMetric === m.key;
                          return (
                            <button
                              key={m.key}
                              type="button"
                              className={`gm-metric-tile ${isCur ? "is-active" : ""} ${!avail ? "is-na" : ""}`}
                              onClick={() => setTrendMetric(m.key)}
                            >
                              <div className="gm-mt-top">
                                <span>{m.label}</span>
                                {approx && <em className="gm-mini-tag">约</em>}
                              </div>
                              <strong className="gm-mt-val">{fmtOptNum(val)}</strong>
                              <div className="gm-mt-delta">
                                {delta !== null && delta !== undefined ? (
                                  <span className={delta > 0 ? "is-up" : delta < 0 ? "is-down" : ""}>
                                    本次 {fmtSignedDelta(delta)}
                                  </span>
                                ) : (
                                  <span>{avail ? "首采基线" : "平台未提供"}</span>
                                )}
                                {rate !== null && rate !== undefined && (
                                  <span className="gm-mt-rate">{fmtOptNum(rate)}/h</span>
                                )}
                              </div>
                            </button>
                          );
                        })}
                      </div>

                      {/* 图表模式 + 时间窗口切换 */}
                      <div className="gm-chart-controls">
                        <div className="gm-mini-seg" role="group" aria-label="图表指标维度">
                          {[
                            { id: "total", label: "累计总量" },
                            { id: "delta", label: "单次新增" },
                            { id: "rate_per_hour", label: "每小时增速" },
                          ].map(m => (
                            <button
                              key={m.id}
                              type="button"
                              className={trendMode === m.id ? "is-active" : ""}
                              onClick={() => setTrendMode(m.id)}
                            >
                              {m.label}
                            </button>
                          ))}
                        </div>
                        <div className="gm-mini-seg" role="group" aria-label="时间范围">
                          {[7, 30, 90].map(d => (
                            <button
                              key={d}
                              type="button"
                              className={trendDays === d ? "is-active" : ""}
                              onClick={() => setTrendDays(d)}
                            >
                              近 {d} 天
                            </button>
                          ))}
                        </div>
                      </div>

                      {/* SVG 交互式趋势图 */}
                      <div className={`gm-chart-box ${loadingTrend ? "is-loading" : ""}`}>
                        <GrowthTrendChart
                          points={trendData?.points || []}
                          alerts={trendData?.alerts || []}
                          metricKey={trendMetric}
                          chartMode={trendMode}
                        />
                      </div>

                      {/* 历史采样明细（最新在前） */}
                      <div className="gm-history-block">
                        <div className="gm-panel-head">
                          <b>历史快照明细（最近 {Math.min(50, (trendData?.points || []).length)} 条）</b>
                          <span className="mut">仅记录成功采集样本 · 缺失指标以 — 表示</span>
                        </div>
                        <div className="gm-history-table-wrap">
                          <table className="gm-history-table">
                            <thead>
                              <tr>
                                <th>采集时间</th>
                                <th>播放量 / 新增 / 增速</th>
                                <th>点赞量 / 新增 / 增速</th>
                                <th>评论 / 收藏 / 分享</th>
                                <th>状态标记</th>
                              </tr>
                            </thead>
                            <tbody>
                              {[...(trendData?.points || [])].reverse().slice(0, 50).map(pt => (
                                <tr key={pt.id}>
                                  <td className="gm-td-time">{fmtClock(pt.captured_at)}</td>
                                  <td className="gm-td-num">
                                    <b>{fmtOptNum(pt.play_count)}</b>
                                    {pt.play_delta !== null && (
                                      <span className={`gm-td-delta ${pt.play_delta > 0 ? "is-up" : pt.play_delta < 0 ? "is-down" : ""}`}>
                                        {fmtSignedDelta(pt.play_delta)}
                                      </span>
                                    )}
                                    {pt.play_rate_per_hour !== null && (
                                      <span className="gm-td-rate">{fmtOptNum(pt.play_rate_per_hour)}/h</span>
                                    )}
                                  </td>
                                  <td className="gm-td-num">
                                    <b>{fmtOptNum(pt.like_count)}</b>
                                    {pt.like_delta !== null && (
                                      <span className={`gm-td-delta ${pt.like_delta > 0 ? "is-up" : pt.like_delta < 0 ? "is-down" : ""}`}>
                                        {fmtSignedDelta(pt.like_delta)}
                                      </span>
                                    )}
                                    {pt.like_rate_per_hour !== null && (
                                      <span className="gm-td-rate">{fmtOptNum(pt.like_rate_per_hour)}/h</span>
                                    )}
                                  </td>
                                  <td className="gm-td-num">
                                    {fmtOptNum(pt.comment_count)} / {fmtOptNum(pt.collect_count)} / {fmtOptNum(pt.share_count)}
                                  </td>
                                  <td>
                                    <div className="gm-td-tags">
                                      {pt.is_baseline && <span className="gm-mini-tag">基线</span>}
                                      {pt.is_gap_break && <span className="gm-mini-tag warn">断档</span>}
                                      {pt.is_approx && <span className="gm-mini-tag">近似</span>}
                                      {pt.interval_seconds > 0 && <span className="gm-mini-tag">{fmtInterval(pt.interval_seconds)}</span>}
                                    </div>
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    </>
                  ) : (
                    <div className="gm-chart-empty">
                      <Icon name="film" />
                      <b>选择左侧任意作品查看趋势</b>
                      <span>勾选左侧 2~5 条作品可切换同屏趋势对比；系统按实际采样间隔计算增量与增速。</span>
                    </div>
                  )}
                </section>
              </div>
            )}
          </div>
        )}

        {/* ══ 视图 3：自有账号健康与增长统一收口 ══ */}
        {subTab === "health" && (
          <div className="gm-health-stage">
            <div className="gm-health-banner">
              <div className="gm-health-banner-ic"><Icon name="shield" /></div>
              <div className="gm-health-banner-copy">
                <b>自有账号「作品增长 + 0 播限流 / 异常状态」统一收口</b>
                <p>
                  将自有账号一键接入本账号增长监控后，每次采集会自动回写创作者中心作品表与每日统计快照，并统一触发 0 播限流与违规/下架预警，避免多套定时任务重复抓取平台接口或重复推送通知。
                  {healthData?.legacy_work_health_enabled
                    ? " 当前系统旧版作品健康巡检已开启，已接入此处的账号会自动共享最新状态并去重防重复预警。"
                    : ""}
                </p>
              </div>
              {healthData?.summary && (
                <div className="gm-health-summary-pills">
                  <span>已接入 <b>{healthData.summary.adopted_accounts}/{healthData.summary.total_accounts}</b></span>
                  <span>健康预警 <b>{healthData.summary.health_enabled_accounts}</b></span>
                  <span className={healthData.summary.zero_play_works > 0 ? "is-danger" : ""}>
                    0 播 <b>{healthData.summary.zero_play_works}</b>
                  </span>
                  <span className={healthData.summary.bad_status_works > 0 ? "is-warn" : ""}>
                    异常状态 <b>{healthData.summary.bad_status_works}</b>
                  </span>
                </div>
              )}
            </div>

            {(!healthData?.items || healthData.items.length === 0) ? (
              <div className="gm-empty-card">
                <div className="gm-empty-ic"><Icon name="user" /></div>
                <h3>当前平台范围暂无已登录自有账号</h3>
                <p>请先前往「账号矩阵」添加并登录自有创作账号，即可在此一键开启作品增长曲线追踪与 0 播/异常健康预警。</p>
                <div className="gm-empty-actions">
                  <button type="button" onClick={() => window.CreatorHubBridge?.navigate?.("accounts", true)}>
                    <Icon name="user" />前往账号矩阵
                  </button>
                </div>
              </div>
            ) : (() => {
              const pagedHealth = paginateSlice(healthData.items, healthPage, healthPageSize);
              return (
                <div className="gm-alert-list-card">
                  <div className="gm-panel-head">
                    <b>自有账号健康与监控覆盖（{healthData.items.length} 个账号）</b>
                    <span className="mut">接入后每 30 分钟自动同步近 14 天最新 15 条作品</span>
                  </div>
                  <div className="gm-inset-list">
                    {pagedHealth.items.map(row => {
                    const pf = PF_MAP[row.platform] || { name: row.platform_label || row.platform, color: "var(--acc)" };
                    const roleLbl = ROLE_META[row.account_role]?.label || "通用号";
                    const isAdopting = Boolean(adoptingIds[row.account_id]);
                    const linkedWatch = row.watch_id ? watches.find(w => w.id === row.watch_id) : null;
                    const fullyCovered = Boolean(row.watch_id && row.watch_enabled && row.health_alert_enabled);
                    return (
                      <div key={row.account_id} className="gm-health-row">
                        <div className="gm-health-left">
                          {row.avatar ? (
                            <img className="gm-health-avatar" src={safeThumb(row.avatar)} alt="" loading="lazy" />
                          ) : (
                            <div className="gm-health-avatar is-fallback" style={{ "--pf-color": pf.color }}>
                              <Icon name="user" />
                            </div>
                          )}
                          <div className="gm-health-info">
                            <div className="gm-health-title-row">
                              <span className="gm-pf-chip" style={{ "--pf-color": pf.color }}><i />{pf.name}</span>
                              <b className="gm-health-name">{row.display_name}</b>
                              <span className="gm-scope-chip">{roleLbl}</span>
                              {row.status === "invalid" && <span className="gm-mini-tag danger">登录失效</span>}
                              {fullyCovered ? (
                                <span className="gm-status-chip is-live">增长 + 健康监控中</span>
                              ) : row.watch_id ? (
                                <span className="gm-mini-tag warn">
                                  {row.watch_enabled ? "未开启健康预警" : "监控已暂停"}
                                </span>
                              ) : (
                                <span className="gm-mini-tag">未接入</span>
                              )}
                            </div>
                            <div className="gm-health-metrics">
                              <span>已同步作品 <b>{row.synced_works_count}</b></span>
                              <span>追踪中 <b>{row.tracked_work_count}</b></span>
                              <span className={row.zero_play_count > 0 ? "is-danger" : ""}>
                                0 播异常 <b>{row.zero_play_count}</b>
                              </span>
                              <span className={row.bad_status_count > 0 ? "is-warn" : ""}>
                                状态异常 <b>{row.bad_status_count}</b>
                              </span>
                              {row.last_success_at && <span>最近同步 {fmtShortTime(row.last_success_at)}</span>}
                              {row.can_enrich && <span className="gm-mini-tag ok">支持深度补全</span>}
                            </div>
                          </div>
                        </div>

                        <div className="gm-health-actions">
                          {!fullyCovered && (
                            <button
                              type="button"
                              className="sm"
                              disabled={isAdopting || row.status === "invalid"}
                              onClick={() => handleAdoptAccount(row)}
                            >
                              <Icon name={isAdopting ? "refresh" : "shield"} className={isAdopting ? "gm-spin" : ""} />
                              {isAdopting
                                ? "接入中…"
                                : row.watch_id
                                  ? "开启健康预警并恢复"
                                  : "一键开启增长+健康监控"}
                            </button>
                          )}
                          {row.watch_id && (
                            <>
                              <button
                                type="button"
                                className="ghost sm"
                                onClick={() => openTrendForWatch(row.watch_id)}
                              >
                                <Icon name="trending" />查看趋势
                              </button>
                              {linkedWatch && (
                                <button
                                  type="button"
                                  className="ghost sm"
                                  onClick={() => openEditSheet(linkedWatch)}
                                >
                                  <Icon name="settings" />规则
                                </button>
                              )}
                            </>
                          )}
                        </div>
                      </div>
                    );
                  })}
                  </div>
                  <RichPager
                    page={pagedHealth.page}
                    pages={pagedHealth.pages}
                    total={pagedHealth.total}
                    pageSize={pagedHealth.pageSize}
                    pageSizes={[8, 12, 24, 48]}
                    unitLabel="个账号"
                    ariaLabel="自有账号健康分页"
                    onPage={setHealthPage}
                    onPageSize={nextSize => {
                      setHealthPageSize(nextSize);
                      setHealthPage(1);
                    }}
                  />
                </div>
              );
            })()}
          </div>
        )}

        {/* ══ 视图 4：预警触发记录 ══ */}
        {subTab === "alerts" && (
          alerts.length === 0 ? (
            <div className="gm-empty-card">
              <div className="gm-empty-ic"><Icon name="bell" /></div>
              <h3>暂无预警触发记录</h3>
              <p>当追踪作品的播放量、点赞量、滑动窗口增量或增速达到设定规则，或检测到 0 播限流/异常状态时，系统会在此留存完整触发明细与通知投递状态。</p>
            </div>
          ) : (
            <div className="gm-alert-list-card">
              <div className="gm-panel-head">
                <b>历史预警触发记录（共 {alertsMeta.total || alerts.length} 条）</b>
                <div style={{ display: "flex", gap: "8px" }}>
                  <button type="button" className="ghost sm" onClick={handleExportOverview}>
                    <Icon name="download" />导出 Excel
                  </button>
                  <button type="button" className="ghost sm" onClick={() => loadAlerts(alertPage, alertPageSize)}>
                    <Icon name="refresh" />刷新
                  </button>
                </div>
              </div>
              <div className="gm-inset-list">
                {alerts.map(al => {
                  const pf = PF_MAP[al.platform] || { name: al.platform, color: "var(--acc)" };
                  const isHealthAlert = al.condition_type === "zero_play" || al.condition_type === "work_status" || al.metric === "work_status";
                  return (
                    <div key={al.id} className="gm-alert-row">
                      <div className="gm-alert-main">
                        <div className="gm-alert-top">
                          <span className="gm-pf-chip" style={{ "--pf-color": pf.color }}><i />{pf.name}</span>
                          <span className={`gm-rule-pill ${isHealthAlert ? "is-warn" : ""}`}>
                            <Icon name={isHealthAlert ? "warn" : "bell"} />{al.rule_label}
                          </span>
                          {al.watch_title && <span className="mut">任务：{al.watch_title}</span>}
                        </div>
                        <div className="gm-alert-title">
                          {al.work_url ? (
                            <a href={al.work_url} target="_blank" rel="noopener noreferrer">
                              {al.work_title}<Icon name="external" />
                            </a>
                          ) : (
                            <span>{al.work_title}</span>
                          )}
                        </div>
                        <div className="gm-alert-metrics">
                          {!isHealthAlert && (
                            <span>当前值 <b>{fmtOptNum(al.current_value)}</b></span>
                          )}
                          {al.delta_value !== null && al.delta_value !== undefined && (
                            <span>
                              {al.condition_type === "window_delta" ? "窗口新增" : "本次新增"}{" "}
                              <b className="is-up">{fmtSignedDelta(al.delta_value)}</b>
                            </span>
                          )}
                          {al.rate_per_hour !== null && al.rate_per_hour !== undefined && (
                            <span>增速 <b>{fmtOptNum(al.rate_per_hour)}/小时</b></span>
                          )}
                        </div>
                      </div>
                      <div className="gm-alert-side">
                        <span className="gm-alert-time">{fmtFullTime(al.created_at)}</span>
                        <span className={`gm-delivery-chip ${al.notify_sent ? "is-ok" : "is-muted"}`} title={al.notify_detail}>
                          {al.notify_sent ? "已推送" : "未推送"}
                        </span>
                        {al.notify_detail && <small className="gm-delivery-detail">{al.notify_detail}</small>}
                      </div>
                    </div>
                  );
                })}
              </div>
              <RichPager
                page={alertsMeta.page || alertPage}
                pages={alertsMeta.pages || 1}
                total={alertsMeta.total || alerts.length}
                pageSize={alertsMeta.page_size || alertPageSize}
                pageSizes={[10, 20, 50, 100]}
                unitLabel="条预警"
                ariaLabel="历史预警记录分页"
                onPage={next => setAlertPage(next)}
                onPageSize={nextSize => {
                  setAlertPageSize(nextSize);
                  setAlertPage(1);
                }}
              />
            </div>
          )
        )}
      </div>

      {/* 4. 新建 / 编辑增长监控抽屉（复用工作台 Liquid Glass Sheet） */}
      <Sheet
        open={sheetOpen}
        onOpenChange={v => { if (!saving) setSheetOpen(v); }}
        title={editingWatch ? `编辑增长监控 · ${editingWatch.display_title}` : "新建作品增长监控"}
        description="持续记录播放量/点赞量历史变化，支持累计阈值、滑动窗口新增、每小时增速及作品健康/0播预警。"
        busy={saving}
      >
        {form && (
          <>
            <div className="wb-sheet-scroll gm-form-scroll">
              {/* 模块 A：监控目标与范围 */}
              <div className="gm-form-section">
                <div className="gm-sec-title">1. 监控对象与范围</div>

                {!editingWatch && (
                  <>
                    <div className="gm-form-row">
                      <label>平台</label>
                      <SelectBox
                        full
                        value={form.platform}
                        onChange={pf => {
                          const accs = allAccounts.filter(a => a.platform === pf && a.status === "active");
                          const safeAcc = form.scope_kind === "creator"
                            ? (accs.find(a => a.account_role !== "publish") || accs[0])
                            : accs[0];
                          setForm(prev => ({
                            ...prev,
                            platform: pf,
                            account_id: safeAcc ? String(safeAcc.id) : "",
                          }));
                        }}
                        options={PLATFORMS.map(p => ({ value: p.id, label: p.name, dot: p.color }))}
                      />
                    </div>

                    <div className="gm-form-row">
                      <label>监控模式</label>
                      <div className="gm-scope-seg" role="group" aria-label="监控模式">
                        {Object.entries(SCOPE_META).map(([k, info]) => (
                          <button
                            key={k}
                            type="button"
                            className={form.scope_kind === k ? "is-active" : ""}
                            onClick={() => setForm(prev => ({ ...prev, scope_kind: k }))}
                          >
                            <b>{info.label}</b>
                            <small>{info.desc}</small>
                          </button>
                        ))}
                      </div>
                    </div>
                  </>
                )}

                {form.scope_kind !== "account" && !editingWatch && (
                  <div className="gm-form-row">
                    <label>{form.scope_kind === "work" ? "作品链接 / 分享文案 / 作品 ID" : "创作者主页链接 / ID"}</label>
                    <div className="gm-link-input-row">
                      <input
                        type="text"
                        value={form.url_or_id}
                        onChange={e => setForm(prev => ({ ...prev, url_or_id: e.target.value }))}
                        placeholder={
                          form.scope_kind === "work"
                            ? "粘贴视频/笔记链接、分享文案或作品 ID（支持自动识别平台）"
                            : "粘贴创作者主页链接、短链或 @username / UID"
                        }
                      />
                      <button
                        type="button"
                        className="ghost sm"
                        disabled={parsingLink || !form.url_or_id.trim()}
                        onClick={handleParseLink}
                      >
                        <Icon name="scan" />{parsingLink ? "识别中…" : "智能识别"}
                      </button>
                    </div>
                  </div>
                )}

                <div className="gm-form-row">
                  <label>
                    {form.scope_kind === "account" ? "已登录本账号（必选）" : "执行采集的登录账号"}
                  </label>
                  <SelectBox
                    full
                    value={form.account_id}
                    onChange={v => setForm(prev => ({ ...prev, account_id: v }))}
                    placeholder={formPlatformAccounts.length ? "请选择已登录账号" : "当前平台暂无已登录账号"}
                    options={[
                      ...(form.scope_kind !== "account" ? [{ value: "", label: "不绑定账号（仅支持公开直采的平台）" }] : []),
                      ...formPlatformAccounts.map(a => {
                        const roleLbl = ROLE_META[a.account_role]?.label || "";
                        const stLbl = a.status === "invalid" ? " · 登录失效" : "";
                        return {
                          value: String(a.id),
                          label: `${a.alias || a.nickname || a.douyin_id || `账号#${a.id}`}${roleLbl ? ` [${roleLbl}]` : ""}${stLbl}`,
                          disabled: a.status === "invalid",
                        };
                      }),
                    ]}
                  />
                  {form.scope_kind === "creator" && (() => {
                    const picked = formPlatformAccounts.find(a => String(a.id) === String(form.account_id));
                    if (picked?.account_role === "publish") {
                      return (
                        <div className="gm-inline-warn">
                          <Icon name="warn" />所选账号为「创作主号 (publish)」，系统禁止用发布主号高频监控外部竞品主页，请改选采集小号或综合通用号。
                        </div>
                      );
                    }
                    return null;
                  })()}
                </div>

                {/* 平台实际可获取指标提示卡 */}
                <div className="gm-cap-card">
                  <div className="gm-cap-badges">
                    {METRIC_META.map(m => {
                      const st = formCaps[m.key] || "partial";
                      const stLabel = st === "supported" ? "可用" : st === "partial" ? "视接口" : "无公开数据";
                      return (
                        <span key={m.key} className={`gm-cap-pill is-${st}`}>
                          <b>{m.short}</b><i>{stLabel}</i>
                        </span>
                      );
                    })}
                  </div>
                  <p className="gm-cap-note">{formCaps.note || "不同平台以接口实际返回的指标为准；未返回的指标保持空值，不误记为 0。"}</p>
                </div>

                {/* 二期：详情指标深度补全（YouTube 点赞、B站主页点赞/收藏、小红书创作中心浏览量） */}
                {form.scope_kind !== "work" && formCaps.can_enrich && (
                  <div className="gm-enrich-box">
                    <label className="switch-row gm-switch">
                      <div>
                        <b>深度补全完整互动指标</b>
                        <small>{formCaps.enrich_note || "对最新作品额外拉取详情页接口，补齐列表页缺失的播放/点赞/收藏指标"}</small>
                      </div>
                      <input
                        type="checkbox"
                        checked={Boolean(form.enrich_detail_metrics)}
                        onChange={e => setForm(prev => ({ ...prev, enrich_detail_metrics: e.target.checked }))}
                      />
                    </label>
                    {form.enrich_detail_metrics && (
                      <div className="gm-inline-num-row">
                        <span>单轮最多补全最新</span>
                        <input
                          type="number"
                          min={1}
                          max={20}
                          value={form.enrich_detail_limit}
                          onChange={e => setForm(prev => ({ ...prev, enrich_detail_limit: Number(e.target.value) }))}
                        />
                        <span>条作品（1~20 条，逐条礼貌节流以降低风控）</span>
                      </div>
                    )}
                  </div>
                )}

                {form.scope_kind !== "work" && (
                  <div className="gm-form-two">
                    <div className="gm-form-row">
                      <label>最新作品数量（0=上限 100）</label>
                      <input
                        type="number"
                        min={0}
                        max={100}
                        value={form.recent_works}
                        onChange={e => setForm(prev => ({ ...prev, recent_works: Number(e.target.value) }))}
                      />
                    </div>
                    <div className="gm-form-row">
                      <label>最近发布天数（0=不限天数）</label>
                      <input
                        type="number"
                        min={0}
                        max={3650}
                        value={form.recent_days}
                        onChange={e => setForm(prev => ({ ...prev, recent_days: Number(e.target.value) }))}
                      />
                    </div>
                  </div>
                )}

                <div className="gm-form-row">
                  <label>任务备注名（可选）</label>
                  <input
                    type="text"
                    value={form.alias}
                    onChange={e => setForm(prev => ({ ...prev, alias: e.target.value }))}
                    placeholder="如：主号爆款起量追踪 / 竞品 A 爆款监控"
                  />
                </div>
              </div>

              {/* 模块 B：采集频率 */}
              <div className="gm-form-section">
                <div className="gm-sec-title">2. 定时采集频率</div>
                <div className="gm-preset-row">
                  {INTERVAL_PRESETS.map(p => (
                    <button
                      key={p.sec}
                      type="button"
                      className={`gm-pill ${Number(form.interval_minutes) * 60 === p.sec ? "is-active" : ""}`}
                      onClick={() => setForm(prev => ({ ...prev, interval_minutes: p.sec / 60 }))}
                    >
                      {p.label}
                    </button>
                  ))}
                  <label className="gm-custom-min">
                    <span>自定义</span>
                    <input
                      type="number"
                      min={5}
                      max={1440}
                      value={form.interval_minutes}
                      onChange={e => setForm(prev => ({ ...prev, interval_minutes: Number(e.target.value) }))}
                    />
                    <span>分钟</span>
                  </label>
                </div>
                <p className="field-help">最低 5 分钟以降低风控风险；运行期会自动叠加风控闸门与随机节奏抖动。应用关闭期间不采样，重启后自动识别断档防误报。</p>
              </div>

              {/* 模块 C：多预警目标（含二期滑动时间窗） */}
              <div className="gm-form-section">
                <div className="gm-sec-head">
                  <div className="gm-sec-title">3. 预警目标（可设多条）</div>
                  <button
                    type="button"
                    className="ghost sm"
                    onClick={() => setForm(prev => ({
                      ...prev,
                      rules: [...(prev.rules || []), defaultRule(prev.platform, prev.scope_kind, caps)],
                    }))}
                  >
                    <Icon name="plus" />添加规则
                  </button>
                </div>

                {(!form.rules || form.rules.length === 0) ? (
                  <div className="gm-rules-empty">暂未配置增长预警目标（任务仍会定时采集并绘制增长曲线）。</div>
                ) : (
                  <div className="gm-rules-editor">
                    {form.rules.map((r, idx) => {
                      const metricCap = formCaps[r.metric] || "partial";
                      return (
                        <div key={r._key} className="gm-rule-item">
                          <div className="gm-rule-grid">
                            <SelectBox
                              value={r.metric}
                              onChange={val => setForm(prev => ({
                                ...prev,
                                rules: prev.rules.map((x, i) => i === idx ? { ...x, metric: val } : x),
                              }))}
                              options={METRIC_META.map(m => ({
                                value: m.key,
                                label: `${m.label}${formCaps[m.key] === "unsupported" ? "（该平台无）" : ""}`,
                              }))}
                            />
                            <SelectBox
                              value={r.condition_type}
                              onChange={val => setForm(prev => ({
                                ...prev,
                                rules: prev.rules.map((x, i) => i === idx ? { ...x, condition_type: val } : x),
                              }))}
                              options={CONDITION_OPTIONS}
                            />
                            <input
                              type="number"
                              min={1}
                              step="any"
                              value={r.threshold}
                              onChange={e => setForm(prev => ({
                                ...prev,
                                rules: prev.rules.map((x, i) => i === idx ? { ...x, threshold: Number(e.target.value) } : x),
                              }))}
                              placeholder="目标值"
                              aria-label="预警目标值"
                            />
                            <button
                              type="button"
                              className="ghost sm danger gm-rule-del"
                              aria-label="删除规则"
                              onClick={() => setForm(prev => ({
                                ...prev,
                                rules: prev.rules.filter((_, i) => i !== idx),
                              }))}
                            >
                              <Icon name="trash" />
                            </button>
                          </div>

                          {r.condition_type === "window_delta" && (
                            <div className="gm-window-row">
                              <span className="gm-window-lbl">滑动窗口</span>
                              <div className="gm-window-presets">
                                {WINDOW_PRESETS.map(wp => (
                                  <button
                                    key={wp.mins}
                                    type="button"
                                    className={`gm-pill sm ${Number(r.window_minutes) === wp.mins ? "is-active" : ""}`}
                                    onClick={() => setForm(prev => ({
                                      ...prev,
                                      rules: prev.rules.map((x, i) => i === idx ? { ...x, window_minutes: wp.mins } : x),
                                    }))}
                                  >
                                    {wp.label}
                                  </button>
                                ))}
                                <label className="gm-custom-min sm">
                                  <input
                                    type="number"
                                    min={15}
                                    max={10080}
                                    value={r.window_minutes}
                                    onChange={e => setForm(prev => ({
                                      ...prev,
                                      rules: prev.rules.map((x, i) => i === idx ? { ...x, window_minutes: Number(e.target.value) } : x),
                                    }))}
                                    aria-label="滑动窗口分钟数"
                                  />
                                  <span>分钟</span>
                                </label>
                              </div>
                            </div>
                          )}

                          <div className="gm-rule-foot">
                            {r.condition_type === "total" ? (
                              <label className="gm-check-inline">
                                <input
                                  type="checkbox"
                                  checked={Boolean(r.once_per_work)}
                                  onChange={e => setForm(prev => ({
                                    ...prev,
                                    rules: prev.rules.map((x, i) => i === idx ? { ...x, once_per_work: e.target.checked } : x),
                                  }))}
                                />
                                <span>每条作品达标仅提醒一次（里程碑模式）</span>
                              </label>
                            ) : r.condition_type === "window_delta" ? (
                              <span className="gm-rule-hint">与采集频率解耦，按过去窗口内首尾快照真实增量判定</span>
                            ) : (
                              <span />
                            )}
                            <label className="gm-check-inline">
                              <input
                                type="checkbox"
                                checked={Boolean(r.enabled)}
                                onChange={e => setForm(prev => ({
                                  ...prev,
                                  rules: prev.rules.map((x, i) => i === idx ? { ...x, enabled: e.target.checked } : x),
                                }))}
                              />
                              <span>启用</span>
                            </label>
                          </div>
                          {metricCap === "unsupported" && !(form.enrich_detail_metrics && formCaps.can_enrich) && (
                            <div className="gm-inline-warn">
                              <Icon name="info" />当前平台在该模式下通常不返回「{METRIC_MAP[r.metric]?.label}」，该规则可能不会触发{formCaps.can_enrich ? "（可开启上方「深度补全完整互动指标」）" : ""}。
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>

              {/* 模块 D：通知渠道、作品健康预警与防打扰 */}
              <div className="gm-form-section">
                <div className="gm-sec-title">4. 作品健康预警与通知渠道</div>

                <label className="switch-row gm-switch">
                  <div>
                    <b>开启作品健康与 0 播限流预警</b>
                    <small>
                      检测违规/下架/限流/仅自己可见等状态异常，以及发布超过设定时长仍为 0 播放的作品
                      {form.scope_kind === "account" ? "（并同步回写创作者中心作品表）" : ""}
                    </small>
                  </div>
                  <input
                    type="checkbox"
                    checked={Boolean(form.health_alert_enabled)}
                    onChange={e => setForm(prev => ({ ...prev, health_alert_enabled: e.target.checked }))}
                  />
                </label>

                {form.health_alert_enabled && (
                  <div className="gm-inline-num-row">
                    <span>作品发布超过</span>
                    <input
                      type="number"
                      min={0.5}
                      max={168}
                      step={0.5}
                      value={form.zero_play_hours}
                      onChange={e => setForm(prev => ({ ...prev, zero_play_hours: Number(e.target.value) }))}
                    />
                    <span>小时仍为 0 播放时触发预警（仅针对可获取真实播放量的平台）</span>
                  </div>
                )}

                <label className="switch-row gm-switch">
                  <div>
                    <b>开启预警通知</b>
                    <small>关闭后仅在工作台记录历史数据与预警日志，不向外推送</small>
                  </div>
                  <input
                    type="checkbox"
                    checked={Boolean(form.notify_enabled)}
                    onChange={e => setForm(prev => ({ ...prev, notify_enabled: e.target.checked }))}
                  />
                </label>

                {form.notify_enabled && (
                  <>
                    <div className="gm-form-row">
                      <div className="gm-sec-head">
                        <label>
                          指定通知渠道（{(form.notify_channel_ids || []).length
                            ? `已定向选择 ${form.notify_channel_ids.length} 个渠道`
                            : "不选则推送给所有订阅「作品增长预警」的已启用渠道"}）
                        </label>
                        <div className="mn-sec-actions">
                          {(form.notify_channel_ids || []).length > 0 && (
                            <button
                              type="button"
                              className="ghost sm"
                              onClick={() => setForm(prev => ({ ...prev, notify_channel_ids: [] }))}
                            >
                              改为全部订阅
                            </button>
                          )}
                          <button
                            type="button"
                            className="ghost sm"
                            onClick={() => {
                              setSheetOpen(false);
                              window.CreatorHubBridge?.navigate?.("notifications", true);
                            }}
                          >
                            管理渠道
                          </button>
                        </div>
                      </div>
                      {channels.length === 0 ? (
                        <div className="gm-rules-empty">
                          尚未配置外部通知渠道（飞书 / 钉钉 / 企业微信 / Bark / Telegram），请先前往「通知渠道」添加。
                        </div>
                      ) : (
                        <div className="gm-channel-chips">
                          {channels.map(ch => {
                            const selected = (form.notify_channel_ids || []).includes(ch.id);
                            return (
                              <button
                                key={ch.id}
                                type="button"
                                disabled={!ch.enabled}
                                className={`gm-pill sm ${selected ? "is-active" : ""}`}
                                onClick={() => setForm(prev => {
                                  const list = prev.notify_channel_ids || [];
                                  const next = list.includes(ch.id) ? list.filter(x => x !== ch.id) : [...list, ch.id];
                                  return { ...prev, notify_channel_ids: next };
                                })}
                              >
                                <Icon name={selected ? "check" : "bell"} />
                                <span>{ch.name || ch.type}{!ch.enabled ? "（已停用）" : ""}</span>
                              </button>
                            );
                          })}
                        </div>
                      )}
                    </div>

                    {(() => {
                      const payload = normalizeGrowthNotifyPayload(form.notify_payload, notifySchema);
                      const fieldSet = new Set(payload.fields);
                      const preview = buildGrowthNotifyPreview(form, notifySchema);
                      const updatePayload = patch => setForm(prev => ({
                        ...prev,
                        notify_payload: {
                          ...normalizeGrowthNotifyPayload(prev.notify_payload, notifySchema),
                          ...(prev.notify_payload || {}),
                          ...patch,
                        },
                      }));
                      const defMax = Number(notifySchema.default_max_items || 12);
                      const defLimit = Number(notifySchema.default_text_limit || 80);
                      return (
                        <div className="mn-section is-sheet">
                          <div className="mn-sec-head">
                            <span className="mn-sec-title">
                              通知内容数据信息 <small>自由勾选推送消息里携带的数据项（已选 {payload.fields.length} 项）</small>
                            </span>
                            <button
                              type="button"
                              className="ghost sm"
                              onClick={() => setForm(prev => ({
                                ...prev,
                                notify_payload: normalizeGrowthNotifyPayload(null, notifySchema),
                              }))}
                            >
                              恢复默认
                            </button>
                          </div>
                          <div className="mn-field-chips">
                            {(notifySchema.fields || GROWTH_NOTIFY_FALLBACK_SCHEMA.fields).map(f => {
                              const active = fieldSet.has(f.key);
                              return (
                                <button
                                  key={f.key}
                                  type="button"
                                  title={f.desc || f.label}
                                  className={`gm-pill sm ${active ? "is-active" : ""}`}
                                  onClick={() => {
                                    if (active && payload.fields.length <= 1) {
                                      matrixToast("请至少保留一项通知内容数据字段", "err");
                                      return;
                                    }
                                    const order = (notifySchema.fields || GROWTH_NOTIFY_FALLBACK_SCHEMA.fields).map(x => x.key);
                                    const nextSet = new Set(payload.fields);
                                    if (active) nextSet.delete(f.key);
                                    else nextSet.add(f.key);
                                    updatePayload({ fields: order.filter(k => nextSet.has(k)) });
                                  }}
                                >
                                  <Icon name={active ? "check" : "plus"} />
                                  <span>{f.label}</span>
                                </button>
                              );
                            })}
                          </div>
                          <div className="form-grid cols-3 mn-payload-inputs">
                            <div className="form-field">
                              <label>自定义标题前缀（可选）</label>
                              <input
                                maxLength={40}
                                value={form.notify_payload?.title_prefix ?? ""}
                                placeholder="如：重点爆款 / 投放复盘"
                                onChange={e => updatePayload({ title_prefix: e.target.value.slice(0, 40) })}
                              />
                            </div>
                            <div className="form-field">
                              <label>合并摘要最多展示条数</label>
                              <input
                                type="number"
                                min={1}
                                max={20}
                                step={1}
                                value={form.notify_payload?.max_items ?? payload.max_items}
                                onChange={e => updatePayload({ max_items: e.target.value })}
                                onBlur={e => {
                                  const v = Number(e.target.value);
                                  updatePayload({ max_items: Number.isFinite(v) && v >= 1 ? Math.max(1, Math.min(20, Math.round(v))) : defMax });
                                }}
                              />
                              <div className="field-help">1 ~ 20 条，超出自动汇总</div>
                            </div>
                            <div className="form-field">
                              <label>单条标题字数上限</label>
                              <input
                                type="number"
                                min={20}
                                max={300}
                                step={10}
                                value={form.notify_payload?.text_limit ?? payload.text_limit}
                                onChange={e => updatePayload({ text_limit: e.target.value })}
                                onBlur={e => {
                                  const v = Number(e.target.value);
                                  updatePayload({ text_limit: Number.isFinite(v) && v >= 1 ? Math.max(20, Math.min(300, Math.round(v))) : defLimit });
                                }}
                              />
                              <div className="field-help">20 ~ 300 字，避免刷屏</div>
                            </div>
                          </div>
                          <div className="mn-preview" aria-live="polite">
                            <div className="mn-preview-head">
                              <span><Icon name="eye" /> 推送样式实时预览（与 Bark / 飞书 / 钉钉 / 企微 / TG 实收一致）</span>
                              <span className={`mn-preview-tag ${preview.hasUrl ? "" : "is-mut"}`}>
                                {preview.hasUrl ? <><Icon name="link" /> 底部附带直达跳转</> : "不附带外链"}
                              </span>
                            </div>
                            <div className="mn-preview-card">
                              <div className="mn-preview-title">{preview.title}</div>
                              <pre className="mn-preview-body">{preview.body}</pre>
                              {preview.hasUrl && (
                                <div className="mn-preview-link">
                                  <Icon name="link" />
                                  <span className="mn-preview-link-label">查看详情</span>
                                  <span className="mn-preview-link-url">{preview.url}</span>
                                </div>
                              )}
                            </div>
                          </div>
                        </div>
                      );
                    })()}

                    <div className="gm-form-row">
                      <label>重复通知冷却间隔</label>
                      <div className="gm-preset-row">
                        {REPEAT_PRESETS.map(p => (
                          <button
                            key={p.sec}
                            type="button"
                            className={`gm-pill ${Number(form.repeat_minutes) * 60 === p.sec ? "is-active" : ""}`}
                            onClick={() => setForm(prev => ({ ...prev, repeat_minutes: p.sec / 60 }))}
                          >
                            {p.label}
                          </button>
                        ))}
                        <label className="gm-custom-min">
                          <span>自定义</span>
                          <input
                            type="number"
                            min={0}
                            max={10080}
                            value={form.repeat_minutes}
                            onChange={e => setForm(prev => ({ ...prev, repeat_minutes: Number(e.target.value) }))}
                          />
                          <span>分钟</span>
                        </label>
                      </div>
                    </div>

                    <label className="switch-row gm-switch">
                      <div>
                        <b>同轮多条命中合并为摘要推送</b>
                        <small>推荐开启，避免同轮多作品同时起量触发飞书/钉钉/企微机器人限频</small>
                      </div>
                      <input
                        type="checkbox"
                        checked={Boolean(form.merge_notifications)}
                        onChange={e => setForm(prev => ({ ...prev, merge_notifications: e.target.checked }))}
                      />
                    </label>

                    <label className="switch-row gm-switch">
                      <div>
                        <b>首采建基线时累计值超阈立即预警</b>
                        <small>默认关闭，避免刚添加已有高赞老作品时立刻产生大量通知</small>
                      </div>
                      <input
                        type="checkbox"
                        checked={Boolean(form.alert_on_baseline)}
                        onChange={e => setForm(prev => ({ ...prev, alert_on_baseline: e.target.checked }))}
                      />
                    </label>
                  </>
                )}

                {!editingWatch && (
                  <label className="switch-row gm-switch">
                    <div>
                      <b>创建后立即执行首次基线采集</b>
                      <small>立即抓取当前数据作为基线快照，便于快速验证配置是否生效</small>
                    </div>
                    <input
                      type="checkbox"
                      checked={Boolean(form.scan_now)}
                      onChange={e => setForm(prev => ({ ...prev, scan_now: e.target.checked }))}
                    />
                  </label>
                )}
              </div>
            </div>

            <div className="wb-sheet-footer">
              <span className="wb-sheet-status">采集失败不会写 0 值或误触发预警</span>
              <div style={{ display: "flex", gap: "8px" }}>
                <button type="button" className="ghost" disabled={saving} onClick={() => setSheetOpen(false)}>取消</button>
                <button type="button" disabled={saving} onClick={handleSaveForm}>
                  <Icon name="save" />{saving ? "保存中…" : editingWatch ? "保存修改" : "创建监控任务"}
                </button>
              </div>
            </div>
          </>
        )}
      </Sheet>
    </div>
  );
}
