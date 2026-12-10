import React, { useCallback, useEffect, useState } from "react";
import { Icon } from "../ui/primitives";
import { fmtCount, matrixApi, matrixToast } from "./constants";

const FIELDS = [
  ["followers_gain_target", "净涨粉"], ["impressions_target", "阅读 / 播放"],
  ["engagements_target", "有效互动"], ["conversions_target", "软件购买"],
  ["revenue_usd_target", "净营收目标（美元）"], ["min_roi_target", "最低 ROI（倍）"],
];
const GOAL_INPUT_KEYS = ["scope_kind", "region", "account_id", "period_kind", "period_label", "window_days", "active", ...FIELDS.map(([key]) => key)];
const number = value => Number(value || 0);

function GoalEditor({ goal, onSaved, onCancel }) {
  const [draft, setDraft] = useState({ ...goal });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const submit = async event => {
    event.preventDefault();
    setBusy(true); setError("");
    try {
      const payload = Object.fromEntries(GOAL_INPUT_KEYS.map(key => [key, draft[key]]));
      FIELDS.forEach(([key]) => { payload[key] = number(payload[key]); });
      await matrixApi(`/api/l5/goals/${goal.id}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
      matrixToast("目标已保存，三端快照已刷新", "ok");
      await onSaved();
      onCancel();
    } catch (e) { setError(e.message || "目标保存失败"); }
    finally { setBusy(false); }
  };
  return <form className="wp4-goal-editor" onSubmit={submit}>
    <div className="wp4-goal-edit-grid">{FIELDS.map(([key, label]) => <label key={key}>{label}<input required type="number" min="0" step={key.includes("target") && ["revenue_usd_target", "min_roi_target"].includes(key) ? "0.01" : "1"} value={draft[key]} aria-label={`${goal.label} ${label}`} onChange={event => setDraft(value => ({ ...value, [key]: event.target.value }))} /></label>)}</div>
    {error && <p className="wp3-action-error" role="alert">{error}；原目标未改动，请修正后重试。</p>}
    <div className="wp3-form-actions"><button type="submit" disabled={busy}>{busy ? "正在保存目标…" : "保存目标"}</button><button className="ghost" type="button" onClick={onCancel} disabled={busy}>取消</button></div>
  </form>;
}

function GoalCard({ goal, roi, onSaved }) {
  const [editing, setEditing] = useState(false);
  const actual = goal.actual || {};
  const progress = goal.progress || {};
  const rows = [
    ["净涨粉", actual.followers_gained, goal.followers_gain_target, progress.followers_gained],
    ["阅读 / 播放", actual.impressions, goal.impressions_target, progress.impressions],
    ["有效互动", actual.engagements, goal.engagements_target, progress.engagements],
    ["软件购买", actual.conversions, goal.conversions_target, progress.conversions],
  ];
  return <article className="wp4-goal" data-goal-id={goal.id}>
    <div className="wp4-goal-head"><div><h4>{goal.label}</h4><p>{goal.window_days} 天窗口 · {goal.overall_status === "achieved" ? "已达成" : goal.overall_status === "not_started" ? "尚未开始" : "推进中"}</p></div><button type="button" className="ghost sm" onClick={() => setEditing(value => !value)}>{editing ? "收起" : "调整目标"}</button></div>
    {editing ? <GoalEditor goal={goal} onSaved={onSaved} onCancel={() => setEditing(false)} /> : <>
      <div className="wp4-goal-rows">{rows.map(([label, value, target, pct]) => <div className="wp4-progress" key={label} data-metric={label}><div><span>{label}</span><b>{fmtCount(value)} <small>/ {fmtCount(target)}</small></b><em>{pct == null ? "未设目标" : `${number(pct).toFixed(1)}%`}</em></div><progress max="100" value={Math.max(0, Math.min(100, number(pct)))} aria-label={`${goal.label} ${label}达成率`} /></div>)}</div>
      <div className="wp4-roi"><span>软件净营收 <b>${number(actual.net_revenue_usd).toFixed(2)}</b><small> / ${number(goal.revenue_usd_target).toFixed(2)}</small></span><span>购买 ROI <b>{roi?.roi_display || "0.00x"}</b><small>{goal.min_roi_target > 0 ? ` / ${goal.min_roi_target}x` : " · 观察中"}</small></span></div>
    </>}
  </article>;
}

export function GrowthGoals({ snapshot, loading = false, error = "", onSaved }) {
  const growth = snapshot?.growth;
  return <section className="wp3-section wp4-goals" aria-label="四大运维目标达成进度"><div className="wp3-section-head"><div><h3>四大运维目标</h3><p>净涨粉 · 阅读 / 播放 · 有效互动 · 软件购买 ROI</p></div><span className="wp3-muted">{growth ? `近 ${growth.window_days} 天真实快照` : "正在读取目标"}</span></div>
    {error && <div className="wp3-notice danger" role="alert">{error}<button type="button" className="ghost sm" onClick={onSaved}>重新加载</button></div>}
    {loading && !snapshot ? <p role="status">正在读取真实目标与转化账本…</p> : !growth ? !error && <p className="wp3-muted">目标暂不可用，请重试。</p> : <div className="wp4-goal-grid">{(growth.goals_progress || []).map(goal => <GoalCard key={goal.id} goal={goal} roi={growth.by_region?.[goal.region]?.roi_summary || growth.roi_summary} onSaved={onSaved} />)}</div>}
    {growth && !(growth.goals_progress || []).length && <p className="wp3-muted">尚未设置活跃目标；默认基线会在本地数据库初始化时建立。</p>}
  </section>;
}

export function RoiFunnel({ growth }) {
  if (!growth) return null;
  const funnel = growth.conversion_funnel || {};
  const roi = growth.roi_summary || {};
  const stages = [["落地点击", funnel.landing_click], ["试用下载", funnel.trial_download], ["发起结算", funnel.checkout_init], ["购买", funnel.purchase]];
  return <section className="wp3-section wp4-conversions"><div className="wp3-section-head"><div><h4>软件购买 ROI 转化漏斗</h4><p>归因来自公开 UTM；不保存买家身份、邮箱或账单信息。</p></div></div>
    <div className="wp4-funnel">{stages.map(([label, count], index) => <React.Fragment key={label}><div><span>{label}</span><b>{fmtCount(count)}</b></div>{index < stages.length - 1 && <span className="wp4-arrow">→</span>}</React.Fragment>)}<div><span>净营收</span><b>${number(roi.net_revenue_usd).toFixed(2)}</b></div><span className="wp4-arrow">→</span><div><span>ROI</span><b>{roi.roi_display || "0.00x"}</b></div></div>
    <p className="wp3-muted">购买 ${number(roi.gross_revenue_usd).toFixed(2)} − 退款 ${number(roi.refund_usd).toFixed(2)} · 直接 API 花费 ${number(roi.direct_spend_usd).toFixed(4)}{growth.follower_attribution ? ` · ${growth.follower_attribution}` : ""}</p>
    <h4>高 ROI 作品榜</h4>{growth.top_roi_works?.length ? <div className="wp3-table-wrap"><table className="wp3-table"><thead><tr><th>母资产</th><th>赛区 / 平台</th><th>购买</th><th>净营收</th><th>ROI</th></tr></thead><tbody>{growth.top_roi_works.map(item => <tr key={`${item.asset_id}-${item.platform}`}><td><button type="button" className="ghost sm" onClick={() => { window.__chVaultAssetId = item.asset_id; window.dispatchEvent(new CustomEvent("creatorhub:vault-open", { detail: { assetId: item.asset_id } })); window.CreatorHubBridge?.navigate?.("vault", true); }}>{item.title || `母资产 #${item.asset_id}`}<Icon name="external" /></button></td><td>{String(item.region || "").toUpperCase()} / {item.platform}</td><td>{item.purchases}</td><td>${number(item.net_revenue_usd).toFixed(2)}</td><td>{item.roi_display}</td></tr>)}</tbody></table></div> : <p className="wp3-muted">尚无脱敏转化回传，漏斗保持真实零值，不会填入演示订单。</p>}
  </section>;
}

export function GrowthOverview() {
  const [snapshot, setSnapshot] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const reload = useCallback(async () => {
    setLoading(true); setError("");
    try { setSnapshot(await matrixApi("/api/l6/report/snapshot?window_days=7&region=all")); }
    catch (e) { setError(e.message || "目标读取失败"); }
    finally { setLoading(false); }
  }, []);
  useEffect(() => { reload(); }, [reload]);
  return <GrowthGoals snapshot={snapshot} loading={loading} error={error} onSaved={reload} />;
}
