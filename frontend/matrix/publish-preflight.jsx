import React, { useEffect, useState } from "react";
import { PF_MAP } from "./constants";

// Match results to the exact request on render, not just in the effect. A keystroke
// therefore invalidates the submit button before the next request is dispatched.
export function usePublishPreflight(path, payload) {
  const [result, setResult] = useState(null);
  const [revision, refresh] = useState(0);
  const body = payload ? JSON.stringify(payload) : "";
  useEffect(() => {
    if (!body) return;
    const onChange = e => {
      const ids = JSON.parse(body).account_ids;
      if (!ids || ids.some(id => e.detail.ids.includes(id))) refresh(v => v + 1);
    };
    window.addEventListener("creatorhub:accounts-changed", onChange);
    return () => window.removeEventListener("creatorhub:accounts-changed", onChange);
  }, [body]);
  useEffect(() => {
    setResult(null);
    if (!body) return;
    const controller = new AbortController();
    let timeout;
    const timer = setTimeout(async () => {
      timeout = setTimeout(() => {
        controller.abort();
        setResult({ path, body, revision, error: "预检超时，请重试" });
      }, 20000);
      try {
        const response = await fetch(path, {
          method: "POST", credentials: "same-origin", signal: controller.signal,
          headers: { "Content-Type": "application/json" }, body,
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok || !Array.isArray(data.rows)) {
          const msg = typeof data.detail === "string" ? data.detail : data.detail?.[0]?.msg;
          throw new Error(response.status === 404 ? "预检接口未就绪，请重启后端并刷新" : msg || "预检失败，请重试");
        }
        if (!controller.signal.aborted) setResult({ path, body, revision, data });
      } catch (err) {
        if (!controller.signal.aborted) setResult({ path, body, revision, error: err.message });
      } finally {
        clearTimeout(timeout);
      }
    }, 280);
    return () => { clearTimeout(timer); clearTimeout(timeout); controller.abort(); };
  }, [path, body, revision]);
  const current = result?.path === path && result.body === body && result.revision === revision ? result : null;
  return {
    active: !!body, loading: !!body && !current, error: current?.error,
    data: current?.data, ready: current?.data?.ok === true,
    refresh: () => refresh(v => v + 1),
  };
}

export const visibilityText = { public: "公开可见", friends: "仅好友可见", private: "仅自己可见", unlisted: "不公开列出（链接可见）" };
const labels = { ok: "通过", warn: "请核对", blocked: "需修正" };

function schedule(row) {
  if (row.status === "blocked") return "暂不可提交";
  if (row.mode === "local") return "仅存本地，不执行";
  if (row.relative) return row.delay_minutes ? "入队后 +" + row.delay_minutes + " 分钟" : "尽快执行";
  try {
    const text = new Date(row.scheduled_at).toLocaleString("zh-CN", {
      timeZone: row.timezone, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
    });
    return text + " · " + row.timezone;
  } catch { return row.scheduled_at; }
}

function AccountCheck({ row }) {
  const { platform, account_id: id, status, issues } = row;
  const name = PF_MAP[platform]?.name || platform || "未知平台";
  const problem = area => issues.find(it => it.area === area && it.level === "blocked");
  const media = row.media_count ? (row.media_type === "video" ? "视频" : row.media_count + " 张图片") : "无素材";
  return <li data-level={status} className="pub-check-row">
    <div className="pub-check-line">
      <b>{row.step && "步骤 " + row.step + " · "}{name} · {row.name || "账号"} #{id}</b>
      <span className="pub-check-badge">{labels[status]}</span>
    </div>
    <div className="pub-check-meta">
      <span>{problem("账号") ? "账号异常" : issues.some(it => it.area === "账号") ? "核对登录" : "账号可用"}</span>
      <span>{problem("素材") ? "素材不符" : media}{row.has_cover && " + 封面"}</span>
      <span>{issues.some(it => it.area === "文案") ? "核对文案" : "文案通过"}</span>
      <span>{row.platform_default_visibility ? "平台默认可见范围" : visibilityText[row.visibility]}</span>
    </div>
    <div className="pub-check-when">{row.mode === "draft" && "平台草稿 · "}{schedule(row)}</div>
    {issues.map((it, i) => <div className="pub-check-issue" data-level={it.level} key={i}>{it.area}：{it.message}</div>)}
  </li>;
}

export function PublishPreflight({ check, disabled, children }) {
  const { active, data, loading, error, refresh } = check;
  const rows = data?.rows || [];
  const blocked = rows.filter(r => r.status === "blocked").length;
  const warns = rows.filter(r => r.status === "warn").length;
  return <section className="pub-check" aria-label="发布前预检" aria-busy={loading}>
    <div className="pub-check-line">
      <strong>发布前预检</strong>
      {active && <button type="button" className="ghost sm" disabled={loading || disabled} onClick={refresh}>重新检查</button>}
    </div>
    <div className="pub-check-summary" role="status">
      {!active ? "勾选账号后自动检查，预检不会创建任务。" : error ? <span data-level="blocked">{error}</span>
        : loading ? "正在核对账号、素材和排期…" : !rows.length ? "暂无需要新建的发布任务" : <>
          <span data-level="ok">{rows.length - blocked - warns} 通过</span>
          {warns > 0 && <span data-level="warn">{warns} 请核对</span>}
          {blocked > 0 && <span data-level="blocked">{blocked} 需修正</span>}
        </>}
    </div>
    {rows.length > 0 && <ul className="pub-check-list">{rows.map(row =>
      <AccountCheck row={row} key={(row.step || 0) + ":" + row.account_id} />)}</ul>}
    {data?.warnings?.map(msg => <small data-level="warn" key={msg}>{msg}</small>)}
    {blocked > 0 && <small>请修正问题或移除异常账号，本次不会只提交部分账号。</small>}
    {data && !blocked && rows.some(row => row.mode !== "local") && <small>按本地登录记录和文件检查。排期为预计时间，实际执行以队列为准。</small>}
    {children}
  </section>;
}
