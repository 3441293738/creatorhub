import React, { useEffect, useRef, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { Icon, SelectBox } from "./ui/primitives";
import { PLATFORMS, PF_MAP } from "./matrix/constants";

const SOURCES = {
  monitor: "主页监控", collection: "关键词采集", feed: "推荐流采集",
  share: "链接下载", publish: "发布与草稿", attachment: "AI 历史附件",
  local: "本地导入", remix: "二创成品",
};
const sourceOptions = [{ value: "", label: "全部来源" }, ...Object.entries(SOURCES).map(([value, label]) => ({ value, label }))];
const platforms = [{ value: "", label: "全部平台" }, ...PLATFORMS.map(p => ({ value: p.id, label: p.name }))];
const types = [{ value: "", label: "全部类型" }, { value: "images", label: "仅图片" }, { value: "video", label: "仅视频" }];
export const pathKey = path => String(path || "").replace(/\\/g, "/").toLowerCase();
const formatBytes = bytes => !bytes ? "" : bytes < 1048576 ? Math.ceil(bytes / 1024) + " KB" : (bytes / 1048576).toFixed(1) + " MB";
export const supportsAI = path => /\.(jpg|jpeg|png|webp|gif|bmp|mp4|mov|mkv|webm|m4v|avi)$/i.test(path);

function Frame({ title, hint, children, onClose, preview = false }) {
  return <Dialog.Root open onOpenChange={open => { if (!open) onClose(); }}>
    <Dialog.Portal>
      <Dialog.Overlay className={"agent-picker-overlay" + (preview ? " ml-preview-overlay" : "")} />
      <Dialog.Content className={"agent-model-picker agent-media-picker agent-global agent-workspace" + (preview ? " ml-preview" : "")}
        data-agent-model-picker onEscapeKeyDown={event => event.stopPropagation()}
        onKeyDown={e => e.stopPropagation()} onClick={e => e.stopPropagation()}>
        <div className="agent-picker-heading">
          <div>
            <Dialog.Title>{title}</Dialog.Title>
            <Dialog.Description className="agent-media-picker-sub">{hint}</Dialog.Description>
          </div>
          <Dialog.Close className="ghost agent-icon-button" aria-label={preview ? "关闭预览" : "关闭素材库"}><Icon name="x" /></Dialog.Close>
        </div>
        {children}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}

const useLabels = { done: "已发布", queued: "队列中", uncertain: "待核对" };
function usageLabel(uses) {
  return Object.entries(useLabels).map(([state, label]) => {
    const count = uses.filter(item => item.status === state).length;
    return count ? count + " 个账号" + label : "";
  }).filter(Boolean).join(" · ");
}

export function MediaPreview({ files, index, setIndex, action }) {
  const file = files[index];
  const [error, setError] = useState("");
  if (!file || index == null) return null;
  const failed = () => setError(file.url || file.path);
  return <Frame preview onClose={() => setIndex(null)} title={"素材预览 · " + (index + 1) + " / " + files.length}
    hint={[file.name, formatBytes(file.size)].filter(Boolean).join(" · ")}>
    <div className="ml-view" key={file.url}>
      {!file.url || error === file.url ? <p role="alert">预览不可用，文件可能已移动或浏览器不支持该格式。请重新选择素材。</p>
        : file.media_type === "video" ? <video controls playsInline preload="metadata" src={file.url} onError={failed} />
        : <img src={file.url} alt={file.name} onError={failed} />}
    </div>
    {!!file.uses?.length && <details key={file.ref || file.path} className="ml-history">
      <summary>{usageLabel(file.uses)}</summary>
      {file.uses.map(item => <div key={item.platform + ":" + item.account_id + ":" + item.status}>
        <span>{PF_MAP[item.platform]?.name || item.platform} · {item.name}</span>
        <span>{useLabels[item.status]} · {new Date(item.at).toLocaleDateString()}</span>
      </div>)}
    </details>}
    <div className="agent-picker-footer agent-media-picker-footer">
      {files.length > 1 && <>
        <button type="button" className="ghost" disabled={!index} onClick={() => setIndex(index - 1)}>上一项</button>
        <button type="button" className="ghost" disabled={index === files.length - 1} onClick={() => setIndex(index + 1)}>下一项</button>
      </>}
      {action ? action(file) : <Dialog.Close className="ghost">完成</Dialog.Close>}
    </div>
  </Frame>;
}

export function FileThumb({ file }) {
  const [broken, setBroken] = useState(false);
  const video = file.media_type === "video";
  const target = useRef(null);
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    if (!target.current || !video) return;
    if (!window.IntersectionObserver) { setVisible(true); return; }
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) { setVisible(true); observer.disconnect(); }
    }, { rootMargin: "120px" });
    observer.observe(target.current);
    return () => observer.disconnect();
  }, [video, file.url]);
  if (!file.url || broken) return <span className="agent-media-card-fallback"><Icon name={video ? "film" : "image"} /></span>;
  return video ? <video ref={target} muted playsInline preload="metadata" src={visible ? file.url + "#t=0.1" : undefined} onError={() => setBroken(true)} />
    : <img src={file.url} loading="lazy" alt="" onError={() => setBroken(true)} />;
}

export function MediaLibraryPicker({ open, ...props }) {
  return open ? <LibraryDialog {...props} /> : null;
}

function LibraryDialog({
  onOpenChange, platform = "", accountId, fixedScope, existingPaths = [], maxMore = 20, onPick,
  purpose = "chat", allowedType = "", source, chatRoom = 9, ai = false, allowCarousel = false,
}) {
  const [query, setQuery] = useState("");
  const [pf, setPf] = useState(platform);
  const [kind, setKind] = useState(source?.kind || "");
  const [mediaType, setMediaType] = useState(allowedType);
  const [offset, setOffset] = useState(0);
  const [result, setResult] = useState(null);
  const [error, setError] = useState("");
  const [picked, setSelected] = useState(null);
  const [preview, setPreview] = useState(null);
  const [selectionOnly, setSelectionOnly] = useState(false);
  const [notice, setNotice] = useState("");
  const [request, setRequest] = useState(0);
  const transfer = purpose === "transfer";
  const cover = purpose === "cover";
  const subset = source?.ids?.length > 0;
  const scoped = !!(source?.id || source?.parent || subset);
  const close = () => onOpenChange(false);
  const params = new URLSearchParams({ limit: "12", offset: String(offset) });
  if (pf) params.set("platform", pf);
  if (kind) params.set("source_kind", kind);
  if (source?.id) params.set("source_id", source.id);
  if (subset) params.set("source_ids", source.ids.join(","));
  if (source?.parent) params.set("parent_id", source.parent);
  if (accountId) params.set("account_id", String(accountId));
  if (mediaType) params.set("media_type", mediaType);
  if (query.trim()) params.set("q", query.trim());
  const url = "/api/media-library?" + params;
  const reset = (fn, value) => { setOffset(0); setResult(null); setNotice(""); setSelectionOnly(false); fn(value); };
  useEffect(() => {
    const controller = new AbortController();
    setError("");
    const timer = setTimeout(async () => {
      try {
        const resp = await fetch(url, { credentials: "same-origin", signal: controller.signal });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok || !Array.isArray(data.items)) throw new Error(resp.status === 404
          ? "素材库接口未就绪，请重启后端并刷新" : typeof data.detail === "string" ? data.detail : "素材库加载失败");
        if (!controller.signal.aborted) setResult(old => ({
          ...data, items: offset ? [...(old?.items || []), ...data.items] : data.items, url,
        }));
      } catch (err) {
        if (!controller.signal.aborted) setError(err.message);
      }
    }, params.has("q") ? 220 : 0);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [url, request]);

  const existing = new Set(existingPaths.map(pathKey));
  const groups = (result?.items || []).map(item => item.files.map((f, i) => ({
    ...f, platform: item.platform, kind: item.source_kind, id: item.source_id,
    title: item.title, position: item.files.length > 1 ? (i + 1) + "/" + item.files.length : "",
  })));
  // A matrix batch often uses one physical file for many accounts. Show the
  // newest matching occurrence, but preserve each original group for selection.
  const unique = new Map();
  for (const group of groups) for (const file of group) {
    const key = pathKey(file.path);
    if (!unique.has(key)) unique.set(key, file);
  }
  // A single record with a single file needs no second selection. Clearing it
  // is an explicit choice, even when the source is refreshed.
  const singleSource = source?.id || (subset && source.ids.length === 1);
  const selected = picked ?? (transfer && singleSource && unique.size === 1 ? [...unique.values()] : []);
  const keys = selected.map(f => pathKey(f.path));
  const files = selectionOnly ? selected : [...unique.values()];
  const loading = !error && result?.url !== url;
  const single = maxMore === 1 && purpose !== "chat" && purpose !== "add";
  const invalid = file => {
    if (existing.has(pathKey(file.path))) return "已添加";
    if (cover && !/\.(jpg|jpeg|png|webp)$/i.test(file.path)) return "封面格式不符";
    if ((ai || purpose === "chat") && !supportsAI(file.path)) return "AI 不支持该格式";
    return "";
  };
  const mixed = list => !allowCarousel && list.length > 1 && list.some(f => f.media_type === "video");
  const choose = (group, toggle = true) => {
    setNotice("");
    const key = pathKey(group[0].path);
    if (toggle && keys.includes(key)) {
      setSelected(selected.filter(f => pathKey(f.path) !== key));
      if (selected.length === 1) setSelectionOnly(false);
      return;
    }
    const next = single ? [] : [...selected];
    for (const file of group) {
      if (!invalid(file) && !next.some(f => pathKey(f.path) === pathKey(file.path))) next.push(file);
    }
    if (next.length > maxMore) return setNotice("最多可选 " + maxMore + " 个文件，请按需选择。");
    if (!transfer && purpose !== "chat" && mixed(next)) return setNotice("请选一个视频或多张图片，不能混选。");
    setSelected(next);
  };
  const commit = target => {
    if (selected.length && onPick(selected, target) !== false) close();
  };
  const title = scoped ? SOURCES[kind] + " · 复用素材" : cover ? "从素材库选择封面" :
    purpose === "replace" ? "从素材库替换" : "历史素材库";
  const hint = subset ? `来自所选 ${source.ids.length} 条作品，仅显示本地可用素材。重复文件只显示一次。` :
    scoped ? "仅显示本地已有的文件。选择后可带入矩阵或附到 AI 对话。" :
    purpose === "chat" ? "选择本地图片或视频，确认后附到对话，不会自动发送。" :
    (fixedScope && (pf || accountId) ? "仅显示当前对话范围内的本地素材。" : "仅显示本地可用的文件。") +
    (cover ? "封面支持 JPG、PNG、WEBP。" : allowCarousel ? "Instagram 轮播支持图片和视频混选。" : "可选一个视频或多张图片。");
  const selectedText = selected.length ? "已选 " + selected.length + " / " + maxMore : "最多可选 " + maxMore + " 个文件";
  const chatDisabled = !selected.length || (transfer && (selected.length > chatRoom || selected.some(f => !supportsAI(f.path))));
  const submitText = { chat: "附到对话", transfer: "带入矩阵", cover: "用作封面", replace: "确认替换", add: "添加所选", use: "使用所选" }[purpose];
  return <Frame title={title} hint={hint} onClose={close}>
    {!singleSource && <div className="agent-media-picker-bar">
      <div className="agent-rail-search-wrap agent-media-search">
        <Icon name="search" />
        <input type="search" value={query} maxLength={100} placeholder="搜索标题、关键词或文件名" aria-label="搜索素材"
          onChange={e => reset(setQuery, e.target.value)} />
      </div>
      <div className="agent-media-picker-filters">
        <SelectBox value={pf} onChange={v => reset(setPf, v)} ariaLabel="素材来源平台" options={platforms} disabled={scoped || !!(pf && (fixedScope || accountId) && platform)} />
        {!scoped && <SelectBox value={kind} onChange={v => reset(setKind, v)} ariaLabel="素材来源" options={sourceOptions} />}
        <SelectBox value={mediaType} onChange={v => reset(setMediaType, v)} ariaLabel="素材类型" options={types} disabled={!!allowedType} />
      </div>
    </div>}
    <div className="agent-media-picker-body" key={selectionOnly ? "selected" : kind + pf + mediaType + query}>
      {!selectionOnly && loading && !files.length && <div className="agent-media-picker-empty" role="status">正在读取素材…</div>}
      {!selectionOnly && error && <div className="agent-media-picker-empty" role="alert">
        {error}<button type="button" className="ghost" onClick={() => setRequest(r => r + 1)}>重新加载</button>
      </div>}
      {!loading && !error && !files.length && <div className="agent-media-picker-empty">
        <Icon name="library" /><p>没有可用的本地素材</p>
        <small>{scoped ? "请在原记录中下载媒体。文件已移动或删除时，请重新下载。" : "请调整筛选，或先在采集、监控、推荐流或链接下载中保存媒体。"}</small>
      </div>}
      <div className="agent-media-grid">
        {files.map((f, i) => {
          const order = keys.indexOf(pathKey(f.path));
          const reason = invalid(f);
          const group = f.position && !selectionOnly && groups.find(g => g.includes(f));
          return <div className="ml-item" key={f.ref}>
            <button type="button" className="ghost agent-media-card" disabled={!!reason} data-selected={order >= 0 || undefined}
              aria-pressed={order >= 0} onClick={() => choose([f])}>
              <span className="agent-media-card-thumb">
                <FileThumb file={f} />
                <span className="agent-media-card-type">{f.media_type === "video" ? "视频" : "图片"} {f.position}</span>
                {order >= 0 && <span className="agent-media-card-check">{order + 1}</span>}
                {reason && <span className="agent-media-card-attached">{reason}</span>}
              </span>
              <span className="agent-media-card-meta">
                <strong className="agent-media-card-title">{f.title || f.name}</strong>
                <small>{PF_MAP[f.platform]?.name || "本地"} · {SOURCES[f.kind]}</small>
                {!!f.uses?.length && <small className="ml-usage">{usageLabel(f.uses)}</small>}
              </span>
            </button>
            <div className="ml-item-actions">
              <button type="button" className="ghost sm" onClick={() => setPreview(i)}>预览</button>
              {group && maxMore > 1 && <button type="button" className="ghost sm" onClick={() => choose(group, false)}>选整组</button>}
            </div>
          </div>;
        })}
      </div>
      {!selectionOnly && result?.next_offset != null && <button type="button" className="ghost ml-more" disabled={loading}
        onClick={() => setOffset(result.next_offset)}>{loading ? "读取中…" : "加载更多"}</button>}
    </div>
    {(notice || (transfer && (mixed(selected) || (!!selected.length && chatDisabled)))) &&
      <small role="status" className="ml-notice">{notice || (mixed(selected) ? "矩阵仅支持一个视频或多张图片。" : "请核对 AI 附件格式及剩余数量（" + chatRoom + "）。")}</small>}
    <div className="agent-picker-footer agent-media-picker-footer">
      {selected.length ? <button type="button" className="ghost sm ml-selected" onClick={() => setSelectionOnly(v => !v)}>
        {selectionOnly ? "返回素材库" : selectedText}</button> : <span className="agent-media-picker-hint">{selectedText}</span>}
      {!!selected.length && <button type="button" className="ghost sm" onClick={() => { setSelected([]); setSelectionOnly(false); setNotice(""); }}>清空</button>}
      {transfer ? <button type="button" className="ghost" disabled={chatDisabled} onClick={() => commit("chat")}>附到 AI</button>
        : <Dialog.Close className="ghost">取消</Dialog.Close>}
      <button type="button" disabled={!selected.length || (transfer && mixed(selected))} onClick={() => commit(purpose)}>{submitText}</button>
    </div>
    <MediaPreview files={files} index={preview} setIndex={setPreview} action={file =>
      <button type="button" disabled={!!invalid(file)} onClick={() => { choose([file]); setPreview(null); }}>
        {invalid(file) || (keys.includes(pathKey(file.path)) ? "取消选择" : "选中此项")}
      </button>} />
  </Frame>;
}
