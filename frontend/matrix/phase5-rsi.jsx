import React, { useCallback, useEffect, useState } from "react";
import { Icon } from "../ui/primitives";
import { fmtCount, fmtShortTime, matrixApi, matrixToast } from "./constants";

const ACTION_LABELS = { boost_dispatch: "加投权重", remix_variant: "复刻变体", slice_shorts: "切片建议" };
const TRIGGER_LABELS = { manual: "手动", nightly: "21:00 复盘", morning: "09:30 读取", l1_dry_run: "L1 干跑" };

export function RsiControl() {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const reload = useCallback(async () => {
    setError("");
    try { setData(await matrixApi("/api/l5/rsi/state")); }
    catch (e) { setError(e.message || "RSI 状态读取失败"); }
    finally { setLoading(false); }
  }, []);
  useEffect(() => { reload(); }, [reload]);
  const cycle = async dryRun => {
    setBusy(true); setError("");
    try {
      const result = await matrixApi("/api/l5/rsi/cycle", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ dry_run: dryRun }) });
      matrixToast(dryRun ? "干跑决策已记录，当前策略未改动" : `本地策略已更新至 r${result.policy.revision}；放大任务仍待审核`, "ok");
      await reload();
    } catch (e) { setError(e.message || "RSI 周期执行失败"); }
    finally { setBusy(false); }
  };
  const policy = data?.policy;
  const cooling = policy?.cooling_set || [];
  const winners = policy?.top_roi_works || [];
  const tasks = policy?.amplification_tasks || [];
  const cycles = data?.recent_cycles || [];
  return <section className="wp3-section wp5-rsi" aria-label="RSI 递归自进化控制环">
    <div className="wp3-section-head"><div><h3>RSI 递归自进化控制环</h3><p>聚合观测 → 死路熔断 → 胜者放大 → 21:00 复盘 → 次日 09:30 产研读取</p></div><div className="wp3-form-actions"><button type="button" className="ghost sm" onClick={() => cycle(true)} disabled={busy || loading}>决策干跑</button><button type="button" className="ghost sm" onClick={() => cycle(false)} disabled={busy || loading}><Icon name="refresh" />{busy ? "计算中…" : "运行本地周期"}</button><button type="button" className="ghost sm" onClick={() => window.open("/api/l5/rsi/playbook", "_blank", "noopener")}><Icon name="external" />Playbook</button></div></div>
    {error && <div className="wp3-notice danger" role="alert">{error}<button type="button" className="ghost sm" onClick={reload}>重试</button></div>}
    {loading && !data ? <p role="status">正在读取本地 RSI 策略与周期日志…</p> : policy && <>
      <div className="wp5-metrics"><div><span>策略版本</span><b>r{policy.revision}</b><small>{policy.name}</small></div><div><span>活跃冷却</span><b>{cooling.length}</b><small>连续 3 篇低效 · 14 天</small></div><div><span>Top 20% 胜者</span><b>{winners.length}</b><small>ROI ≥ {policy.roi_threshold}x</small></div><div><span>待审放大动作</span><b>{tasks.length}</b><small>外部执行始终关闭</small></div></div>
      <div className="wp5-grid">
        <section><h4>死路熔断</h4>{cooling.length ? <div className="wp5-list">{cooling.map(item => <article key={item.key}><div><b>{item.region?.toUpperCase()} · {item.pillar} · {item.content_format}</b><span className="wp3-pill danger">冷却至 {fmtShortTime(item.until)}</span></div><p>{item.reason} · 证据资产 {(item.evidence_asset_ids || []).map(id => `#${id}`).join(" / ")}</p></article>)}</div> : <p className="wp3-muted">当前没有活跃冷却组合；不足连续 3 篇不会误判熔断。</p>}</section>
        <section><h4>高 ROI 胜者放大</h4>{winners.length ? <div className="wp5-list">{winners.map(item => <article key={item.asset_id}><div><b>#{item.rank} · 母资产 #{item.asset_id}</b><span className="wp3-pill ok">{item.roi_display}</span></div><p>{item.region?.toUpperCase()} · {item.pillar} · 净营收 ${Number(item.net_revenue_usd || 0).toFixed(2)} · 评分 {Number(item.score || 0).toFixed(1)}</p><div className="wp5-task-tags">{tasks.filter(task => task.asset_id === item.asset_id).map(task => <span key={task.task_key}>{ACTION_LABELS[task.action] || task.action}{task.action === "boost_dispatch" ? ` ${task.dispatch_weight}x` : ""} · 待审</span>)}</div></article>)}</div> : <p className="wp3-muted">尚无达到 ROI 阈值且有正净营收的作品，不生成放大动作。</p>}</section>
      </div>
      <details className="wp5-handoff"><summary>早晚策略闭环 <span>{data.schedule?.nightly_review} → {data.schedule?.morning_brief} · {data.schedule?.timezone}</span></summary><div className="wp5-handoff-grid"><p>明日策略：{data.tomorrow_strategy ? `${data.tomorrow_strategy.strategy_date} · r${data.tomorrow_strategy.policy_revision} · ${data.tomorrow_strategy.amplification_tasks?.length || 0} 个待审动作` : "尚未生成，21:00 自动写入 data/rsi/tomorrow_strategy.json"}</p><p>产研简报：{data.morning_brief ? `${data.morning_brief.strategy_date} · ${data.morning_brief.instructions?.length || 0} 条机器指令` : "尚未读取，次日 09:30 自动写入 data/rsi/morning_brief.json"}</p></div></details>
      <h4>最近周期日志</h4>{cycles.length ? <div className="wp3-table-wrap"><table className="wp3-table"><thead><tr><th>触发</th><th>时间</th><th>状态</th><th>观测</th><th>新增冷却 / 胜者 / 待审动作</th><th>外部发帖</th></tr></thead><tbody>{cycles.map(item => <tr key={item.cycle_uid}><td>{TRIGGER_LABELS[item.trigger_kind] || item.trigger_kind}</td><td>{fmtShortTime(item.triggered_at)}</td><td>{item.dry_run ? "干跑" : item.status}</td><td>{fmtCount(item.observed_state?.observation_count)}</td><td>{item.result?.new_cooling_count ?? item.decision?.new_cooling?.length ?? 0} / {item.result?.winner_count ?? item.decision?.top_roi_works?.length ?? 0} / {item.result?.amplification_task_count ?? item.decision?.amplification_tasks?.length ?? 0}</td><td>{item.result?.external_publish_calls ?? 0}</td></tr>)}</tbody></table></div> : <p className="wp3-muted">还没有 RSI 周期；可先运行一次决策干跑，不会改写当前策略。</p>}
      <p className="wp3-muted">RSI 只保存资产 ID 与聚合指标。复刻、切片和加投均为待审建议，仍需 DLP、赛区、内容和 dispatch 预检，不直接外部发布。</p>
    </>}
  </section>;
}
