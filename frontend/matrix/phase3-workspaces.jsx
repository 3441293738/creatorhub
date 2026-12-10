import React, { useState, useEffect, useCallback, useMemo } from "react";
import { Icon, SelectBox } from "../ui/primitives";
import { PF_MAP, matrixApi, matrixToast, fmtCount, fmtShortTime, publicHttpUrl } from "./constants";
import { GrowthGoals, RoiFunnel } from "./phase4-growth";

const FORMATS = [
  ["short_text", "短文"], ["long_text", "长文"], ["image_set", "图文"],
  ["short_video", "短视频"], ["long_video", "长视频"],
];
const PILLARS = [["audit", "审计 / 拆解"], ["build_in_public", "Build in Public"], ["product", "产品信号"]];
const REGION_PLATFORMS = {
  cn: ["twitter", "douyin", "xhs", "shipinhao", "wechat_mp"],
  en: ["twitter", "tiktok", "youtube", "facebook"],
};
const PENDING = new Set(["SCHEDULED", "RETRY_WAIT", "LEASED", "SUBMITTING"]);
const STATUS_LABELS = { SCHEDULED: "待发布", RETRY_WAIT: "重试等待", LEASED: "派发中", SUBMITTING: "提交中", SUCCEEDED: "已发出", FAILED: "失败", FAILED_BUDGET: "预算拦截", AUTH_PAUSED: "授权暂停", UNCERTAIN: "待核对", CANCELLED: "已撤单", DRAFT: "草稿", GATED: "已过闸" };
const REGION_LABELS = { all: "全部赛区", cn: "CN 中文赛区", en: "EN 英文出海赛区" };
const targetFormat = (platform, format) => ({
  twitter: format === "long_text" ? "x_article" : "x_post",
  douyin: format === "image_set" ? "douyin_images" : "douyin_video",
  xhs: format === "image_set" ? "xhs_cards" : "xhs_video",
  shipinhao: "shipinhao_video",
  wechat_mp: format === "long_text" ? "wechat_mp_article" : "wechat_mp_images",
  tiktok: "tiktok_video",
  youtube: format === "short_video" ? "youtube_shorts" : "youtube_video",
  facebook: format === "short_video" || format === "long_video" ? "fb_video" : format === "image_set" ? "fb_images" : "fb_post",
}[platform] || "x_post");
const localSchedule = () => {
  const date = new Date(Date.now() + 2 * 3600 * 1000);
  date.setMinutes(date.getMinutes() - date.getTimezoneOffset(), 0, 0);
  return date.toISOString().slice(0, 16);
};
const option = (value, label) => ({ value, label });
const pfName = id => PF_MAP[id]?.name || id;

function useApi(path, deps, enabled = true) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(enabled);
  const load = useCallback(async () => {
    if (!enabled) { setLoading(false); return null; }
    setLoading(true); setError("");
    try {
      const result = await matrixApi(path);
      setData(result); return result;
    } catch (e) {
      setError(e.message || "读取失败"); return null;
    } finally { setLoading(false); }
  }, deps);
  useEffect(() => { load(); }, [load, enabled]);
  return { data, error, loading, reload: load, setData };
}

function Workspace({ kind, title, description, actions, children, loading, error, retry, hasData = false }) {
  return <div className="wp3-workspace wb-react-island" data-workspace={kind}>
    <header className="wp3-task-head">
      <div><span className="wp3-eyebrow">WANGPO · 真实数据工作区</span><h3>{title}</h3><p>{description}</p></div>
      <div className="wp3-actions">{actions}<button type="button" className="ghost sm" onClick={retry} disabled={loading} aria-label={`刷新${title}`}><Icon name="refresh" />{loading ? "读取中…" : "刷新"}</button></div>
    </header>
    {error && <div className="wp3-notice danger" role="alert"><Icon name="alert" /><span>数据读取失败：{error}。已保留当前内容，请重试。</span><button type="button" className="ghost sm" onClick={retry}>重新加载</button></div>}
    {loading && !hasData ? <div className="wp3-empty" role="status"><Icon name="refresh" /><b>正在读取真实工作状态…</b><span>不会用演示数据填充。</span></div> : children}
  </div>;
}

function Empty({ title, detail, action }) {
  return <div className="wp3-empty"><Icon name="inbox" /><b>{title}</b><span>{detail}</span>{action}</div>;
}
function RegionBadge({ region }) {
  return <span className={`wp3-region ${region}`}>{region === "cn" ? "CN 中文" : region === "en" ? "EN 出海" : "双赛区"}</span>;
}
function Section({ title, aside, children, className = "" }) {
  return <section className={`wp3-section ${className}`}><div className="wp3-section-head"><h4>{title}</h4>{aside}</div>{children}</section>;
}
function MutationError({ message }) {
  return message ? <p className="wp3-action-error" role="alert">{message}</p> : null;
}
function Pill({ children, tone = "neutral" }) {
  return <span className={`wp3-pill ${tone}`}>{children}</span>;
}

function PromoteForm({ signal, currentRegion, onDone }) {
  const initialRegion = signal.region === "both" ? (currentRegion === "all" ? "cn" : currentRegion) : signal.region;
  const [region, setRegion] = useState(initialRegion);
  const [format, setFormat] = useState(signal.suggested_formats?.[0] || "short_text");
  const [pillar, setPillar] = useState(signal.suggested_pillar || "audit");
  const [title, setTitle] = useState(signal.title);
  const [targets, setTargets] = useState([]);
  const [crossAdapt, setCrossAdapt] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const submit = async event => {
    event.preventDefault(); setError("");
    if (!targets.length) { setError("至少选择一个派生平台，母稿与派生稿才能一次立项。"); return; }
    setBusy(true);
    try {
      const result = await matrixApi(`/api/l1/signals/${signal.id}/promote`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ region, content_format: format, pillar, title: title.trim(), slug: `signal-${signal.id}`, target_platforms: targets, cross_region_adapt: crossAdapt }),
      });
      matrixToast(`已创建 L2 母资产 #${result.asset_id} 与 ${result.variant_ids?.length || 0} 份派生稿`, "ok");
      onDone(result);
    } catch (e) { setError(e.message); }
    finally { setBusy(false); }
  };
  return <form className="wp3-inline-form" onSubmit={submit}>
    <div className="wp3-form-grid">
      <label>立项标题<input value={title} maxLength={160} required onChange={e => setTitle(e.target.value)} /></label>
      <label>赛区<SelectBox full value={region} onChange={setRegion} options={[option("cn", "CN 中文"), option("en", "EN 出海")]} ariaLabel="立项赛区" /></label>
      <label>母稿体裁<SelectBox full value={format} onChange={setFormat} options={FORMATS.map(([value, label]) => option(value, label))} ariaLabel="母稿体裁" /></label>
      <label>内容支柱<SelectBox full value={pillar} onChange={setPillar} options={PILLARS.map(([value, label]) => option(value, label))} ariaLabel="内容支柱" /></label>
    </div>
    <fieldset><legend>同时创建平台派生草稿</legend><div className="wp3-check-row">{REGION_PLATFORMS[region].map(pf => <label key={pf}><input type="checkbox" checked={targets.includes(pf)} onChange={e => setTargets(list => e.target.checked ? [...list, pf] : list.filter(item => item !== pf))} />{pfName(pf)}</label>)}</div></fieldset>
    {signal.region !== "both" && region !== signal.region && <label className="wp3-confirm"><input type="checkbox" checked={crossAdapt} onChange={e => setCrossAdapt(e.target.checked)} />我确认这是跨赛区人工改写，不是原稿跨区直发</label>}
    <MutationError message={error} />
    <div className="wp3-form-actions"><button type="submit" disabled={busy || !title.trim()}>{busy ? "正在创建母稿与目录…" : "确认立项并打开内容仓库"}</button></div>
  </form>;
}

export function SignalsPool({ ctx }) {
  const region = ctx.region || "all";
  const [status, setStatus] = useState("new");
  const [query, setQuery] = useState("");
  const path = `/api/l1/signals?region=${encodeURIComponent(region)}&status=${encodeURIComponent(status === "all" ? "" : status)}&q=${encodeURIComponent(query)}&page_size=100`;
  const resource = useApi(path, [region, status, query]);
  const [syncing, setSyncing] = useState(false);
  const [selected, setSelected] = useState(null);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const sync = async () => {
    setSyncing(true); setError(""); setMessage("");
    try {
      const result = await matrixApi("/api/l1/signals/sync-feed", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
      setMessage(`供料同步完成：新增 ${result.created || 0}，更新 ${result.updated || 0}，30 天去重 ${result.skipped_duplicate || 0}，DLP 拦截 ${result.rejected_dlp || 0}。`);
      await resource.reload();
    } catch (e) { setError(e.message); }
    finally { setSyncing(false); }
  };
  const dismiss = async signal => {
    setError("");
    try {
      await matrixApi(`/api/l1/signals/${signal.id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status: "dismissed" }) });
      setSelected(null); await resource.reload();
    } catch (e) { setError(e.message); }
  };
  const items = resource.data?.items || [];
  return <Workspace kind="signals" title="先选题，再创作" description="百晓生、热榜与竞品采集在这里去重；立项后才会进入 L2 原创内容仓库。" loading={resource.loading} hasData={!!resource.data} error={resource.error} retry={resource.reload} actions={<button type="button" className="ghost sm" onClick={sync} disabled={syncing}><Icon name="refresh" />{syncing ? "正在同步供料…" : "同步百晓生供料"}</button>}>
    <div className="wp3-toolbar">
      <SelectBox value={status} onChange={setStatus} options={[["new", "待筛选"], ["triaged", "已分流"], ["promoted", "已立项"], ["dismissed", "已忽略"], ["all", "全部状态"]].map(([value, label]) => option(value, label))} ariaLabel="情报状态" />
      <input type="search" value={query} onChange={e => setQuery(e.target.value)} placeholder="搜索已入库情报标题" aria-label="搜索情报标题" />
      <span className="wp3-scope"><RegionBadge region={region} />共 {resource.data?.total ?? "—"} 条</span>
    </div>
    {message && <p className="wp3-notice ok" role="status">{message}</p>}<MutationError message={error} />
    {!resource.loading && !items.length ? <Empty title="当前筛选下没有情报" detail="可切换状态或赛区，也可点击上方同步供料；重复与命中 DLP 的内容不会入库。" /> : <div className="wp3-record-list">{items.map(item => <article className="wp3-record" key={item.id} data-signal-id={item.id}>
      <div className="wp3-record-main"><div className="wp3-badges"><RegionBadge region={item.region} /><Pill>{item.pool_key}</Pill><Pill tone="info">热度 {Number(item.heat_score || 0).toFixed(1)}</Pill><Pill>{item.status}</Pill></div><h4>{item.title}</h4><p>{item.summary || "暂无摘要"}</p><div className="wp3-record-meta">{item.source_platform || "公开供料"} · {item.author_name || "未署名"} · {fmtShortTime(item.observed_at)}</div>{publicHttpUrl(item.canonical_url) && <a href={publicHttpUrl(item.canonical_url)} target="_blank" rel="noopener noreferrer">查看公开来源<Icon name="external" /></a>}
        {selected === item.id && <PromoteForm key={item.id} signal={item} currentRegion={region} onDone={result => { window.__chVaultAssetId = result.asset_id; window.dispatchEvent(new CustomEvent("creatorhub:vault-open", { detail: { assetId: result.asset_id } })); window.CreatorHubBridge?.navigate?.("vault", true); }} />}</div>
      <div className="wp3-record-actions">{item.promoted_asset_id ? <button type="button" className="ghost sm" onClick={() => { window.__chVaultAssetId = item.promoted_asset_id; window.dispatchEvent(new CustomEvent("creatorhub:vault-open", { detail: { assetId: item.promoted_asset_id } })); window.CreatorHubBridge?.navigate?.("vault", true); }}>打开母资产 #{item.promoted_asset_id}</button> : <button type="button" className="sm" onClick={() => setSelected(selected === item.id ? null : item.id)}>{selected === item.id ? "收起立项" : "一键立项 L2"}</button>}
        {item.status !== "dismissed" && <button type="button" className="ghost sm" onClick={() => dismiss(item)}>忽略</button>}</div>
    </article>)}</div>}
  </Workspace>;
}

export function VaultWorkspace({ ctx }) {
  const region = ctx.region || "all";
  const [format, setFormat] = useState("");
  const [requestedId] = useState(() => { const id = window.__chVaultAssetId || null; window.__chVaultAssetId = null; return id; });
  const list = useApi(`/api/l2/assets?region=${encodeURIComponent(region === "all" ? "" : region)}&content_format=${encodeURIComponent(format)}&page_size=100`, [region, format]);
  const accounts = useApi("/api/matrix/accounts?platform=all", []);
  const [detail, setDetail] = useState(null);
  const [activeId, setActiveId] = useState(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [master, setMaster] = useState("");
  const [variant, setVariant] = useState(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [selectedVariants, setSelectedVariants] = useState([]);
  const [accountMap, setAccountMap] = useState({});
  const [schedule, setSchedule] = useState(localSchedule);
  const [publishAction, setPublishAction] = useState("publish");
  const [autoUtm, setAutoUtm] = useState(false);
  const [preflight, setPreflight] = useState([]);
  const openAsset = useCallback(async id => {
    if (!id) return;
    setActiveId(id); setDetailLoading(true); setError(""); setMessage(""); setVariant(null); setSelectedVariants([]); setPreflight([]);
    try {
      const result = await matrixApi(`/api/l2/assets/${id}`);
      setDetail(result); setMaster(result.asset.raw_markdown || "");
    } catch (e) { setError(e.message); setDetail(null); }
    finally { setDetailLoading(false); }
  }, []);
  useEffect(() => { if (requestedId) openAsset(requestedId); }, [requestedId, openAsset]);
  useEffect(() => {
    const open = event => openAsset(Number(event.detail?.assetId || event.detail));
    window.addEventListener("creatorhub:vault-open", open);
    return () => window.removeEventListener("creatorhub:vault-open", open);
  }, [openAsset]);
  useEffect(() => { setDetail(null); setActiveId(null); setVariant(null); setSelectedVariants([]); }, [region]);
  const saveMaster = async () => {
    setBusy("master"); setError(""); setMessage("");
    try {
      await matrixApi(`/api/l2/assets/${activeId}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ raw_markdown: master }) });
      setMessage("master.md 已保存，并同步更新母资产 manifest。"); await openAsset(activeId); await list.reload();
    } catch (e) { setError(e.message); }
    finally { setBusy(""); }
  };
  const saveVariant = async () => {
    if (!variant) return;
    setBusy("variant"); setError(""); setMessage("");
    const payload = { platform: variant.platform, target_format: variant.target_format, title: variant.title, body: variant.body, topics: variant.topics || "", first_comment_text: variant.first_comment_text || "", media_file_ids: variant.media_file_ids || [], cover_media_id: variant.cover_media_id || null, platform_options: variant.platform_options || {}, allow_bilingual_quote: false };
    try {
      await matrixApi(variant.id ? `/api/l2/variants/${variant.id}` : `/api/l2/assets/${activeId}/variants`, { method: variant.id ? "PUT" : "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
      setMessage("派生稿已保存；赛区与语言硬闸已通过。"); await openAsset(activeId);
    } catch (e) { setError(e.message); }
    finally { setBusy(""); }
  };
  const dispatch = async () => {
    setError(""); setMessage("");
    if (region !== "all" && detail?.asset.region !== region) { setError("当前赛区与母资产不一致，已阻止跨区派发。"); return; }
    if (!schedule || Number.isNaN(new Date(schedule).getTime())) { setError("请先选择有效的排期时间。"); return; }
    const targets = selectedVariants.map(variantId => ({ variant_id: variantId, account_id: Number(accountMap[variantId]), scheduled_at: new Date(schedule).toISOString(), publish_action: publishAction })).filter(item => item.account_id);
    if (!targets.length || targets.length !== selectedVariants.length) { setError("请为每份派生稿选择同赛区账号与排期。"); return; }
    setBusy("dispatch");
    try {
      const check = await matrixApi("/api/l3/dispatch/preflight", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ asset_id: activeId, targets }) });
      setPreflight(check.results || []);
      if (!check.ok) { setError("预检未通过：请修正赛区、语言、DLP 或重复排期问题，未创建派发任务。"); return; }
      const result = await matrixApi("/api/l3/dispatch/batch", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ asset_id: activeId, targets, auto_utm: autoUtm }) });
      setMessage(`已创建 ${result.created_jobs?.length || 0} 条真实派发任务${result.rejected?.length ? `，${result.rejected.length} 条重复任务未入队` : ""}。`);
      window.CreatorHubBridge?.navigate?.("dispatch", true);
    } catch (e) { setError(e.message); }
    finally { setBusy(""); }
  };
  const assets = (list.data?.items || []).filter(item => !format || item.content_format === format);
  const accountItems = accounts.data?.items || [];
  const regionMismatch = detail && region !== "all" && detail.asset.region !== region;
  return <Workspace kind="vault" title="一份母稿，多平台派生" description="这里只放原创内容；母稿、媒体、派生稿与真实派发一一关联，竞品素材不会混入。" loading={list.loading} hasData={!!list.data} error={list.error} retry={list.reload} actions={<button type="button" className="ghost sm" onClick={() => window.CreatorHubBridge?.navigate?.("signals", true)}><Icon name="plus" />从情报立项</button>}>
    <div className="wp3-toolbar"><div className="wp3-segments" aria-label="按母稿体裁筛选">{[["", "全部体裁"], ...FORMATS].map(([value, label]) => <button type="button" key={value} className={format === value ? "active" : ""} onClick={() => setFormat(value)}>{label}</button>)}</div><span className="wp3-scope"><RegionBadge region={region} />{list.data?.total || 0} 份母资产</span></div>
    <div className="wp3-vault-layout">
      <div className="wp3-asset-list">{!list.loading && !assets.length ? <Empty title="仓库还没有匹配内容" detail="请先从情报线索池立项，或到视频二创工坊把成片一键入仓。" action={<button type="button" className="ghost sm" onClick={() => window.CreatorHubBridge?.navigate?.("signals", true)}>去情报线索池</button>} /> : assets.map(item => <button type="button" className={`wp3-asset-row ${activeId === item.id ? "active" : ""}`} key={item.id} onClick={() => openAsset(item.id)} data-asset-id={item.id}><span className="wp3-badges"><RegionBadge region={item.region} /><Pill>{FORMATS.find(([key]) => key === item.content_format)?.[1] || item.content_format}</Pill></span><b>{item.title}</b><small>{item.media_count} 个媒体 · {Object.keys(item.variant_summary || {}).length} 平台派生 · {item.status}</small></button>)}</div>
      <div className="wp3-asset-detail">{detailLoading ? <div className="wp3-empty" role="status">正在读取母稿、媒体与派生稿…</div> : !detail ? <Empty title="选择一份母资产开始工作" detail="左侧列表按赛区与体裁过滤。选中后可编辑母稿、派生稿并预检派发。" /> : <>
        <div className="wp3-detail-title"><div><div className="wp3-badges"><RegionBadge region={detail.asset.region} /><Pill>{detail.asset.status}</Pill><Pill>#{detail.asset.id}</Pill></div><h4>{detail.asset.title}</h4><p>{detail.asset.summary || detail.asset.vault_rel_dir}</p></div><button type="button" className="ghost sm" onClick={() => openAsset(activeId)}>重新读取</button></div>
        {regionMismatch && <p className="wp3-notice danger">母资产属于 {detail.asset.region.toUpperCase()}，当前筛选为 {region.toUpperCase()}；已阻止跨区派发。</p>}
        <Section title="母稿 master.md" aside={<button type="button" className="ghost sm" onClick={saveMaster} disabled={busy === "master"}>{busy === "master" ? "保存中…" : "保存母稿"}</button>}><textarea className="wp3-master" value={master} onChange={e => setMaster(e.target.value)} aria-label="母稿 Markdown" rows={10} /></Section>
        <Section title={`本地媒体 · ${detail.media_files.length}`}><div className="wp3-media-grid">{detail.media_files.map(media => <figure key={media.id}>{media.mime_type.startsWith("image/") ? <img src={`/api/l2/assets/${activeId}/media/${media.id}`} alt={media.role} loading="lazy" /> : media.mime_type.startsWith("video/") ? <video src={`/api/l2/assets/${activeId}/media/${media.id}`} controls preload="metadata" aria-label={media.role} /> : <Icon name="file" />}<figcaption>{media.role} · {media.file_size_bytes} B</figcaption></figure>)}</div></Section>
        <Section title={`平台派生稿 · ${detail.variants.length}`} aside={<button type="button" className="ghost sm" onClick={() => { const pf = REGION_PLATFORMS[detail.asset.region][0]; setVariant({ platform: pf, target_format: targetFormat(pf, detail.asset.content_format), title: detail.asset.title, body: master, topics: "", first_comment_text: "", media_file_ids: detail.media_files.map(item => item.id), cover_media_id: null, platform_options: {} }); }}><Icon name="plus" />添加派生稿</button>}>
          <div className="wp3-variant-list">{detail.variants.map(item => <div className="wp3-variant" key={item.id}><button type="button" className="ghost sm" onClick={() => setVariant({ ...item })}><b>{pfName(item.platform)}</b><span>{item.target_format} · {item.status}</span></button><label title="选择用于本次派发的派生稿"><input type="checkbox" checked={selectedVariants.includes(item.id)} onChange={e => setSelectedVariants(list => e.target.checked ? [...list, item.id] : list.filter(id => id !== item.id))} />派发</label></div>)}</div>
          {variant && <div className="wp3-inline-form"><div className="wp3-form-grid"><label>平台<SelectBox full value={variant.platform} onChange={value => setVariant(v => ({ ...v, platform: value, target_format: targetFormat(value, detail.asset.content_format) }))} options={REGION_PLATFORMS[detail.asset.region].map(pf => option(pf, pfName(pf)))} ariaLabel="派生平台" /></label><label>目标形态<input value={variant.target_format} readOnly aria-label="目标形态" /></label></div><label>标题<input value={variant.title || ""} onChange={e => setVariant(v => ({ ...v, title: e.target.value }))} /></label><label>正文<textarea rows={7} value={variant.body || ""} onChange={e => setVariant(v => ({ ...v, body: e.target.value }))} /></label><label>首评（可选，批准后才发送）<textarea rows={2} value={variant.first_comment_text || ""} onChange={e => setVariant(v => ({ ...v, first_comment_text: e.target.value }))} /></label><label>话题（逗号分隔）<input value={variant.topics || ""} onChange={e => setVariant(v => ({ ...v, topics: e.target.value }))} /></label><fieldset><legend>关联本资产媒体</legend><div className="wp3-check-row">{detail.media_files.map(media => <label key={media.id}><input type="checkbox" checked={(variant.media_file_ids || []).includes(media.id)} onChange={e => setVariant(v => ({ ...v, media_file_ids: e.target.checked ? [...(v.media_file_ids || []), media.id] : (v.media_file_ids || []).filter(id => id !== media.id) }))} />{media.role} #{media.id}</label>)}</div></fieldset><div className="wp3-form-actions"><button type="button" onClick={saveVariant} disabled={busy === "variant"}>{busy === "variant" ? "正在校验并保存…" : "校验赛区与语言并保存"}</button><button type="button" className="ghost" onClick={() => setVariant(null)}>收起编辑</button></div></div>}
        </Section>
        <Section title="一键多端派发" aside={<Pill tone="info">先预检，后入队</Pill>}>
          <div className="wp3-form-grid"><label>统一排期（本机时间）<input type="datetime-local" value={schedule} onChange={e => setSchedule(e.target.value)} /></label><label>发布方式<SelectBox full value={publishAction} onChange={setPublishAction} options={[option("publish", "公开发布"), option("draft", "存平台草稿箱")]} ariaLabel="发布方式" /></label></div>
          <label className="wp3-confirm"><input type="checkbox" checked={autoUtm} onChange={e => setAutoUtm(e.target.checked)} />为首评中的公开产品链接补充本任务 UTM 归因（不改共享母稿）</label>
          {!selectedVariants.length ? <p className="wp3-muted">请先在上方勾选要派发的派生稿。X 走官方 API，其余平台走浏览器队列。</p> : selectedVariants.map(id => { const item = detail.variants.find(v => v.id === id); const choices = accountItems.filter(a => a.platform === item.platform && a.region === detail.asset.region && a.status === "active"); return <div className="wp3-dispatch-target" key={id}><span>{pfName(item.platform)} · 派生 #{id}</span><SelectBox value={accountMap[id] || ""} onChange={value => setAccountMap(map => ({ ...map, [id]: Number(value) }))} placeholder={choices.length ? "选择同赛区账号" : "暂无同赛区可用账号"} options={choices.map(a => option(a.id, `#${a.id} ${a.display_name} · ${a.douyin_id || "未登记 handle"}`))} ariaLabel={`${pfName(item.platform)}派发账号`} /></div>; })}
          <div className="wp3-form-actions"><button type="button" onClick={dispatch} disabled={busy === "dispatch" || !selectedVariants.length || regionMismatch}>{busy === "dispatch" ? "预检与入队中…" : "预检并创建派发任务"}</button></div>
          {preflight.length > 0 && <div className="wp3-preflight">{preflight.map(row => <p key={row.variant_id} className={row.errors.length ? "wp3-action-error" : "wp3-success"}>派生 #{row.variant_id}：{row.errors.length ? row.errors.map(e => `${e.gate || e.code} ${e.message || e.code}`).join("；") : "赛区、语言、DLP 与去重检查通过"}</p>)}</div>}
        </Section>
      </>}<MutationError message={error} />{message && <p className="wp3-notice ok" role="status">{message}</p>}</div>
    </div>
  </Workspace>;
}

export function DispatchWorkspace({ ctx }) {
  const region = ctx.region || "all";
  const resource = useApi(`/api/l3/dispatch?region=${encodeURIComponent(region)}&limit=500`, [region]);
  const [channel, setChannel] = useState("all");
  const [state, setState] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const accounts = useMemo(() => Object.fromEntries((resource.data?.accounts || []).map(a => [a.id, a])), [resource.data]);
  const items = (resource.data?.items || []).filter(item => (channel === "all" || item.execution_channel === channel) && (!state || item.state === state));
  const mutate = async (path, body, key) => {
    setBusy(key); setError("");
    try {
      await matrixApi(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      await resource.reload();
    } catch (e) { setError(e.message); }
    finally { setBusy(""); }
  };
  return <Workspace kind="dispatch" title="两条通道，一套队列" description="X 官方 API 与其他平台浏览器发布统一排期、预算、撤单与急停；旧发布入口仍可使用。" loading={resource.loading} hasData={!!resource.data} error={resource.error} retry={resource.reload} actions={<><button type="button" className="ghost sm" onClick={() => window.CreatorHubBridge?.navigate?.("publish", true)}>浏览器精细发布</button><button type="button" className="ghost sm" onClick={() => window.CreatorHubBridge?.navigate?.("wangpo", true)}>X API 运行详情</button><button type="button" className={resource.data?.paused ? "sm" : "ghost sm danger"} disabled={busy === "pause" || !resource.data} onClick={() => { const paused = !resource.data.paused; if (paused && !window.confirm("确认开启全局急停？新任务将暂停，已发内容不受影响。")) return; mutate("/api/l3/system/kill-switch", { paused }, "pause"); }}>{resource.data?.paused ? "解除全局急停" : "全局急停"}</button></>}>
    <div className="wp3-metrics"><div><span>今日 X API 花费</span><b>${Number(resource.data?.budget?.spend_today_usd || 0).toFixed(4)}</b><small>预算 $0.50 · 剩余 ${Number(resource.data?.budget?.remaining_usd ?? 0.5).toFixed(4)}</small></div><div><span>当前筛选任务</span><b>{items.length}</b><small>{REGION_LABELS[region]}</small></div><div><span>运行状态</span><b className={resource.data?.paused ? "wp3-danger-text" : "wp3-success"}>{resource.data?.paused ? "已急停" : "正常"}</b><small>急停只影响后续提交</small></div></div>
    <div className="wp3-toolbar"><div className="wp3-segments">{[["all", "全部通道"], ["x_oauth_api", "X 官方 API"], ["hub_browser_publish", "浏览器发布"]].map(([value, label]) => <button type="button" key={value} className={channel === value ? "active" : ""} onClick={() => setChannel(value)}>{label}</button>)}</div><SelectBox value={state} onChange={setState} options={[option("", "全部状态"), ...Object.entries(STATUS_LABELS).map(([value, label]) => option(value, label))]} ariaLabel="派发状态" /></div>
    <MutationError message={error} />
    {!resource.loading && !items.length ? <Empty title="当前筛选没有派发任务" detail="从 L2 原创内容仓库勾选派生稿，预检后即可进入此队列。" action={<button type="button" className="ghost sm" onClick={() => window.CreatorHubBridge?.navigate?.("vault", true)}>去内容仓库</button>} /> : <div className="wp3-table-wrap"><table className="wp3-table"><thead><tr><th>母稿 / 账号</th><th>通道</th><th>状态</th><th>排期</th><th>回执</th><th>操作</th></tr></thead><tbody>{items.map(job => { const account = accounts[job.account_id] || {}; const url = publicHttpUrl(job.remote_url); return <tr key={job.id} data-job-id={job.id}><td><b>{job.asset_title || `母资产 #${job.asset_id}`}</b><small>#{job.id} · {pfName(job.platform)} · {account.display_name || account.alias || account.nickname || `账号 #${job.account_id}`} {account.douyin_id ? `@${account.douyin_id}` : ""}</small></td><td><Pill>{job.execution_channel === "x_oauth_api" ? `X API · ${job.x_oauth_slot}` : "浏览器"}</Pill><small>{job.publish_action === "draft" ? "存草稿" : "公开发布"}</small></td><td><Pill tone={job.state === "SUCCEEDED" ? "ok" : job.state.startsWith("FAILED") || job.state === "UNCERTAIN" ? "danger" : "info"}>{STATUS_LABELS[job.state] || job.state}</Pill></td><td>{fmtShortTime(job.scheduled_at)}</td><td>{url ? <a href={url} target="_blank" rel="noopener noreferrer">查看作品</a> : job.remote_post_id || "—"}{job.last_error && <details><summary>异常记录</summary><p>{job.last_error}</p></details>}</td><td>{PENDING.has(job.state) && <button type="button" className="ghost sm danger" disabled={busy === `cancel-${job.id}`} onClick={() => mutate(`/api/l3/dispatch/${job.id}/cancel`, { reason: "操作员在统一分发队列撤单" }, `cancel-${job.id}`)}>{busy === `cancel-${job.id}` ? "撤单中…" : "撤单"}</button>}</td></tr>; })}</tbody></table></div>}
  </Workspace>;
}

export function OpsInboxWorkspace({ ctx }) {
  const region = ctx.region || "all";
  const resource = useApi(`/api/l4/ops/inbox?region=${encodeURIComponent(region)}&limit=100`, [region]);
  const [kind, setKind] = useState("all");
  const [selectedKey, setSelectedKey] = useState("");
  const [edits, setEdits] = useState({});
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const items = (resource.data?.items || []).filter(item => kind === "all" || item.kind === kind);
  const selected = items.find(item => item.item_key === selectedKey) || items[0] || null;
  const act = async (action, item) => {
    if (!item) return;
    setBusy(action); setError(""); setMessage("");
    const content = (edits[item.item_key] ?? item.draft_reply ?? "").trim();
    if (action === "approve" && !content) { setError("回复内容不能为空；批准只会进入待执行队列，不会直接外发。"); setBusy(""); return; }
    try {
      const result = await matrixApi(`/api/l4/ops/inbox/${item.kind}/${item.id}/${action}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(action === "approve" ? { edited_text: content } : { reason: "操作员在运维收件箱驳回" }) });
      if (action === "approve" && !result.ok) { setError(`风控冷却中：${result.reason || "暂不能发送"}${result.next_allowed_at ? `，可在 ${fmtShortTime(result.next_allowed_at)} 后重试` : ""}。草稿已保留。`); return; }
      setMessage(action === "approve" ? "已批准并进入待执行队列，DLP、防重与风控检查已通过。" : "草稿已驳回，未进入发送队列。");
      setSelectedKey(""); await resource.reload();
    } catch (e) { setError(e.message); }
    finally { setBusy(""); }
  };
  const sync = async () => {
    setBusy("sync"); setError(""); setMessage("");
    try {
      const result = await matrixApi("/api/l4/ops/sync-now", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ region }) });
      setMessage(`已为 ${result.queued_accounts?.length || 0} 个账号登记错峰巡检，新增提及 ${result.mention_records || 0} 条；草稿仍需人工批准。`);
      await resource.reload();
    } catch (e) { setError(e.message); }
    finally { setBusy(""); }
  };
  return <Workspace kind="ops-inbox" title="先审稿，再互动" description="评论与私信 AI 拟稿集中待审；支持改字批准、驳回、防重与冷却提示，未批准内容绝不自动外发。" loading={resource.loading} hasData={!!resource.data} error={resource.error} retry={resource.reload} actions={<button type="button" className="ghost sm" onClick={sync} disabled={busy === "sync"}><Icon name="refresh" />{busy === "sync" ? "登记巡检中…" : "错峰同步互动"}</button>}>
    <div className="wp3-toolbar"><div className="wp3-segments">{[["all", "全部待审"], ["comment", "评论"], ["dm", "私信"]].map(([value, label]) => <button type="button" key={value} className={kind === value ? "active" : ""} onClick={() => setKind(value)}>{label}</button>)}</div><span className="wp3-scope"><RegionBadge region={region} />{items.length} 条草稿</span></div>
    <MutationError message={error} />{message && <p className="wp3-notice ok" role="status">{message}</p>}
    {!resource.loading && !items.length ? <Empty title="没有待人工处理的草稿" detail="已批准内容会进入统一任务队列；这里不会自动发送任何 AI 拟稿。" action={<button type="button" className="ghost sm" onClick={() => window.CreatorHubBridge?.navigate?.("queue", true)}>查看任务队列</button>} /> : <div className="wp3-inbox-layout"><div className="wp3-inbox-list">{items.map(item => <button type="button" className={`wp3-inbox-item ${selected?.item_key === item.item_key ? "active" : ""}`} key={item.item_key} onClick={() => setSelectedKey(item.item_key)}><span><b>{item.item_key}</b><RegionBadge region={item.region} /><Pill tone={item.risk_level > 0 ? "danger" : "neutral"}>{item.risk_level > 0 ? `风险 L${item.risk_level}` : "风险正常"}</Pill></span><strong>{item.asset_title || item.inbound_text || "未附原文"}</strong><small>{pfName(item.platform)} · {item.task_kind} · {item.kind === "comment" ? "评论" : "私信"}</small></button>)}</div>{selected && <div className="wp3-review"><div className="wp3-badges"><Pill>{selected.item_key}</Pill><Pill>{pfName(selected.platform)} · 账号 #{selected.account_id}</Pill><Pill tone={selected.risk_state === "cooldown" ? "danger" : "ok"}>{selected.risk_state === "cooldown" ? "冷却中" : "可提交风控预检"}</Pill></div><Section title="对方原文 / 上下文"><p className="wp3-inbound">{selected.inbound_text || "暂无原文，请结合所属母稿判断。"}</p>{selected.asset_title && <p className="wp3-muted">所属母稿：{selected.asset_title}</p>}</Section><Section title="待审回复（可直接修改）"><textarea rows={7} value={edits[selected.item_key] ?? selected.draft_reply ?? ""} onChange={e => setEdits(map => ({ ...map, [selected.item_key]: e.target.value }))} aria-label="待审回复" /><p className="wp3-muted">{selected.next_allowed_at ? `当前允许执行时间：${fmtShortTime(selected.next_allowed_at)} · ` : ""}批准前强跑 DLP、防重与风控；批准后进入 pending，不会绕过队列。</p><div className="wp3-form-actions"><button type="button" onClick={() => act("approve", selected)} disabled={!!busy}>{busy === "approve" ? "正在风控预检…" : "批准并进入待执行队列"}</button><button type="button" className="ghost danger" onClick={() => act("reject", selected)} disabled={!!busy}>驳回草稿</button></div></Section></div>}</div>}
  </Workspace>;
}

export function AnalyticsBattleWorkspace({ ctx }) {
  const region = ctx.region || "all";
  const resource = useApi(`/api/l6/report/snapshot?window_days=7&region=${encodeURIComponent(region)}`, [region]);
  const [daily, setDaily] = useState("");
  const [dailyError, setDailyError] = useState("");
  const [assetId, setAssetId] = useState("");
  const [assetDetail, setAssetDetail] = useState(null);
  const [assetBusy, setAssetBusy] = useState(false);
  const [assetError, setAssetError] = useState("");
  const loadDaily = useCallback(async () => {
    setDailyError("");
    try {
      const res = await fetch(`/api/l6/report/render?format=daily_md&window_days=7&region=${encodeURIComponent(region)}`, { credentials: "same-origin" });
      if (!res.ok) throw new Error(`战报读取失败 (${res.status})`);
      setDaily(await res.text());
    } catch (e) { setDailyError(e.message); }
  }, [region]);
  useEffect(() => { setDaily(""); loadDaily(); }, [loadDaily]);
  const loadAsset = async () => {
    if (!assetId) return;
    setAssetBusy(true); setAssetError(""); setAssetDetail(null);
    try {
      const result = await matrixApi(`/api/l5/analytics/asset/${encodeURIComponent(assetId)}`);
      if (!result.asset) throw new Error("母资产不存在或已移除");
      setAssetDetail(result);
    } catch (e) { setAssetError(e.message); }
    finally { setAssetBusy(false); }
  };
  const analytics = resource.data?.analytics_7d;
  return <Workspace kind="analytics" title="让下一条内容有依据" description="同一作品窗口内只取最新快照；CN / EN 独立计算体裁、支柱与 4-4-2 配比，无曝光平台不伪造互动率。" loading={resource.loading} hasData={!!resource.data} error={resource.error} retry={() => { resource.reload(); loadDaily(); }} actions={<><button type="button" className="ghost sm" onClick={() => window.open(`/api/l6/report/render?format=daily_html&window_days=7&region=${encodeURIComponent(region)}`, "_blank", "noopener")}><Icon name="external" />21:00 HTML 战报</button><button type="button" className="ghost sm" onClick={() => { const a = document.createElement("a"); a.href = `/api/l6/report/render?format=daily_md&window_days=7&region=${encodeURIComponent(region)}`; a.download = `wangpo-daily-${region}.md`; a.click(); }}><Icon name="download" />下载 Markdown</button></>}>
    <GrowthGoals snapshot={resource.data} loading={resource.loading} error={resource.error} onSaved={resource.reload} />
    <RoiFunnel growth={resource.data?.growth} />
    <div className="wp3-region-kpis">{["cn", "en"].map(key => { const totals = analytics?.battle_regions?.[key]?.totals || {}; const kpi = resource.data?.region_kpis?.[key] || {}; return <section key={key} className={`wp3-battle ${key}`}><div className="wp3-section-head"><h4>{key === "cn" ? "CN 中文赛区" : "EN 英文出海赛区"}</h4><RegionBadge region={key} /></div><div className="wp3-metrics compact"><div><span>曝光</span><b>{fmtCount(totals.impressions)}</b></div><div><span>互动</span><b>{fmtCount(totals.engagements)}</b></div><div><span>点击</span><b>{fmtCount(totals.clicks)}</b></div><div><span>今日已发 / 待发</span><b>{kpi.today_sent || 0} / {kpi.pending || 0}</b></div></div><div className="wp3-mix">{PILLARS.map(([pillar, label]) => <div key={pillar}><span>{label} · 建议 {Math.round((analytics?.battle_regions?.[key]?.recommended_mix?.[pillar] || 0) * 100)}%</span><div><i style={{ width: `${Math.round((analytics?.battle_regions?.[key]?.recommended_mix?.[pillar] || 0) * 100)}%` }} /></div></div>)}</div></section>; })}</div>
    <Section title="账号 × 5 体裁 × 内容支柱" aside={<span className="wp3-muted">曝光为 0 / unknown 时互动率显示 —</span>}><div className="wp3-table-wrap"><table className="wp3-table"><thead><tr><th>赛区 / 账号</th><th>平台</th><th>作品</th><th>曝光</th><th>互动</th><th>互动率</th></tr></thead><tbody>{(analytics?.by_account || []).map(row => <tr key={`${row.region}-${row.account_id}`}><td><RegionBadge region={row.region} /> {row.account_name || `#${row.account_id}`}</td><td>{pfName(row.platform)}</td><td>{row.posts}</td><td>{fmtCount(row.impressions)}</td><td>{fmtCount(row.engagements)}</td><td>{row.engagement_rate == null ? "—" : `${(row.engagement_rate * 100).toFixed(2)}%`}</td></tr>)}</tbody></table>{resource.data && !(analytics?.by_account || []).length && <Empty title="窗口内还没有指标快照" detail="先让已发作品完成指标采集；空数据不会被填成虚假的零曝光互动率。" />}</div></Section>
    <Section title="体裁与支柱归因"><div className="wp3-table-wrap"><table className="wp3-table"><thead><tr><th>赛区</th><th>体裁</th><th>支柱</th><th>作品</th><th>曝光 / 互动</th><th>加权效率</th></tr></thead><tbody>{(analytics?.by_format || []).map((row, index) => <tr key={`${row.region}-${row.content_format}-${row.pillar}-${index}`}><td><RegionBadge region={row.region} /></td><td>{FORMATS.find(([key]) => key === row.content_format)?.[1] || row.content_format}</td><td>{PILLARS.find(([key]) => key === row.pillar)?.[1] || row.pillar}</td><td>{row.posts}</td><td>{fmtCount(row.impressions)} / {fmtCount(row.engagements)}</td><td>{row.efficiency_score == null ? "—" : Number(row.efficiency_score).toFixed(4)}</td></tr>)}</tbody></table></div></Section>
    <Section title="单母资产跨端对比"><div className="wp3-toolbar"><input type="number" min="1" value={assetId} onChange={e => setAssetId(e.target.value)} placeholder="输入 L2 母资产 ID" aria-label="L2 母资产 ID" /><button type="button" className="ghost sm" onClick={loadAsset} disabled={!assetId || assetBusy}>{assetBusy ? "读取中…" : "载入跨端对比"}</button></div><MutationError message={assetError} />{assetDetail && <><h4>#{assetDetail.asset.id} {assetDetail.asset.title}</h4><div className="wp3-table-wrap"><table className="wp3-table"><thead><tr><th>平台 / 账号</th><th>曝光</th><th>赞 / 评 / 转 / 藏</th><th>点击</th><th>加权分</th></tr></thead><tbody>{assetDetail.cross_platform_matrix.map(row => <tr key={`${row.platform}-${row.account_id}`}><td>{pfName(row.platform)} · {row.nickname || `#${row.account_id}`}</td><td>{row.impressions}</td><td>{row.likes} / {row.comments} / {row.shares} / {row.saves}</td><td>{row.clicks}</td><td>{row.weighted_score}</td></tr>)}</tbody></table>{!assetDetail.cross_platform_matrix.length && <Empty title="此母资产还没有跨端指标" detail="发布并采集指标后，这里会按平台显示最新快照。" />}</div></>}</Section>
    <Section title="21:00 战报预览" aside={<button type="button" className="ghost sm" onClick={loadDaily}>重新生成</button>}><MutationError message={dailyError} />{daily ? <pre className="wp3-daily">{daily}</pre> : !dailyError && <p className="wp3-muted">正在生成与手机、桌面同源的 Markdown 战报…</p>}</Section>
  </Workspace>;
}

export function L6Funnel({ ctx }) {
  const region = ctx.region || "all";
  const resource = useApi(`/api/l6/report/snapshot?window_days=7&region=${encodeURIComponent(region)}`, [region]);
  const destinations = { l1: "signals", l2: "vault", l3: "dispatch", l4: "ops-inbox", l5: "analytics", l6: "analytics" };
  return <section className="wp3-funnel" aria-label="王婆六层流水线"><div className="wp3-section-head"><div><h3>王婆六层流水线</h3><p>同一 SQLite 快照 · 桌面 / 手机 / 每日战报</p></div><span className="wp3-scope">{resource.data?.paused ? <Pill tone="danger">全局急停</Pill> : <Pill tone="ok">运行正常</Pill>} X API 今日 ${Number(resource.data?.budget?.spend_today_usd || 0).toFixed(4)}</span></div>{resource.error && <div className="wp3-notice danger">L6 快照读取失败：{resource.error}<button type="button" className="ghost sm" onClick={resource.reload}>重试</button></div>}<div className="wp3-funnel-grid">{(resource.data?.funnel_6layer || Array.from({ length: 6 }, (_, i) => ({ id: `loading-${i}`, name: "读取中", count: "—", note: "正在获取真实状态" }))).map(item => <button type="button" key={item.id} onClick={() => destinations[item.id] && window.CreatorHubBridge?.navigate?.(destinations[item.id], true)} disabled={!destinations[item.id]}><span>{item.name}</span><b>{item.count}</b><small>{item.note}</small></button>)}</div></section>;
}

export function Phase3Workspace({ kind, ctx }) {
  if (kind === "signals") return <SignalsPool ctx={ctx} />;
  if (kind === "vault") return <VaultWorkspace ctx={ctx} />;
  if (kind === "dispatch") return <DispatchWorkspace ctx={ctx} />;
  if (kind === "ops-inbox") return <OpsInboxWorkspace ctx={ctx} />;
  if (kind === "analytics") return <AnalyticsBattleWorkspace ctx={ctx} />;
  return <Empty title="未知工作区" detail="请从左侧导航重新选择。" />;
}
