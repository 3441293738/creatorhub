import React, { useState, useEffect, useMemo, useRef, useCallback } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { Icon } from "./ui/primitives";
import bundledData from "../app/announcements.json";

const STORAGE_KEY = "creatorhub:announcements:read:v1";
const DIAG_URL = "https://creatorhub-help.chatgpt666.com/";

function readLocalState() {
  try {
    const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) || "{}");
    if (!raw || typeof raw !== "object") return { last_seen_seq: 0, last_seen_revision: "", read_ids: [] };
    return {
      last_seen_seq: Math.max(0, Number(raw.last_seen_seq) || 0),
      last_seen_revision: typeof raw.last_seen_revision === "string" ? raw.last_seen_revision : "",
      read_ids: Array.isArray(raw.read_ids) ? raw.read_ids.filter(x => typeof x === "string" && x) : [],
    };
  } catch {
    return { last_seen_seq: 0, last_seen_revision: "", read_ids: [] };
  }
}

function writeLocalState(state) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify({
      last_seen_seq: Math.max(0, Number(state.last_seen_seq) || 0),
      last_seen_revision: String(state.last_seen_revision || ""),
      read_ids: Array.isArray(state.read_ids) ? state.read_ids.slice(-200) : [],
    }));
  } catch {
    /* private mode remains usable */
  }
}

function mergeReadStates(a, b) {
  const seqA = Math.max(0, Number(a?.last_seen_seq) || 0);
  const seqB = Math.max(0, Number(b?.last_seen_seq) || 0);
  const ids = [...new Set([...(a?.read_ids || []), ...(b?.read_ids || [])])].slice(-200);
  const rev = seqB >= seqA
    ? (b?.last_seen_revision || a?.last_seen_revision || "")
    : (a?.last_seen_revision || b?.last_seen_revision || "");
  return {
    last_seen_seq: Math.max(seqA, seqB),
    last_seen_revision: rev,
    read_ids: ids,
  };
}

function decoratePayload(raw, readState, overrides = {}) {
  const base = raw && Array.isArray(raw.items) && raw.items.length ? raw : bundledData;
  const seq = Math.max(0, Number(base.seq) || 0);
  const revision = String(base.revision || "");
  const lastSeenSeq = Math.max(0, Number(readState?.last_seen_seq) || 0);
  const lastSeenRevision = String(readState?.last_seen_revision || "");
  const readSet = new Set(Array.isArray(readState?.read_ids) ? readState.read_ids : []);
  const isFirstVisit = lastSeenSeq === 0 && !lastSeenRevision;
  const isNewRevision = isFirstVisit || seq > lastSeenSeq || (lastSeenSeq === 0 && revision !== lastSeenRevision);

  let unreadCount = 0;
  const items = (base.items || []).map(item => {
    const unread = !readSet.has(item.id) || (isNewRevision && !!item.auto_popup);
    if (unread) unreadCount += 1;
    return { ...item, unread };
  });

  const shouldAutoPopup = Boolean(isNewRevision && base.auto_popup !== false && items.length > 0);
  return {
    seq,
    revision,
    updated_at: base.updated_at || "",
    auto_popup: base.auto_popup !== false,
    app_version: overrides.app_version ?? raw?.app_version ?? "",
    source: overrides.source ?? raw?.source ?? "bundled",
    remote_enabled: overrides.remote_enabled ?? raw?.remote_enabled ?? true,
    remote_status: overrides.remote_status ?? raw?.remote_status ?? "idle",
    remote_error: overrides.remote_error ?? raw?.remote_error ?? "",
    unread_count: unreadCount,
    should_auto_popup: shouldAutoPopup,
    read_state: readState,
    items,
  };
}

function formatVersionBadge(raw) {
  const text = String(raw || "").trim();
  if (!text) return "";
  if (/^v\d/i.test(text)) return text;
  if (/^\d+\.\d+/.test(text)) return `v${text}`;
  return text;
}

function sourceBadgeLabel(feed, demo) {
  if (demo) return "在线演示";
  if (feed.source === "remote") return "在线已同步";
  if (feed.source === "remote_cache") return "已缓存远程公告";
  if (feed.remote_status === "up_to_date") return "已是最新";
  if (feed.remote_status === "offline") return "内置公告";
  if (feed.remote_status === "disabled") return "仅本地内置";
  return "内置公告";
}

function PointCard({ point, onAction }) {
  const tone = point.tone || "info";
  return (
    <div className="wb-ann-point" data-tone={tone}>
      <div className="wb-ann-point-head">
        {point.tag && <span className="wb-ann-tag" data-tone={tone}>{point.tag}</span>}
        {point.title && <strong className="wb-ann-point-title">{point.title}</strong>}
      </div>
      {point.body && <p className="wb-ann-point-body">{point.body}</p>}
      {point.action && (
        <div className="wb-ann-point-actions">
          <button type="button" className="ghost sm wb-ann-inline-btn" onClick={() => onAction(point.action)}>
            <span>{point.action.label}</span>
            <Icon name="next" />
          </button>
        </div>
      )}
    </div>
  );
}

function AnnouncementCard({ item, defaultExpanded, expandTrigger, onAction }) {
  const isNotice = item.category === "notice";
  const pointCount = Array.isArray(item.points) ? item.points.length : 0;
  const collapsible = pointCount > 0 || Boolean(item.action || item.link);
  const [expanded, setExpanded] = useState(defaultExpanded);
  useEffect(() => { setExpanded(defaultExpanded); }, [defaultExpanded, expandTrigger, item.id]);

  return (
    <article
      className={`wb-ann-card ${isNotice ? "is-notice" : "is-update"} ${item.pinned ? "is-pinned" : ""} ${expanded ? "is-expanded" : "is-collapsed"}`}
      data-severity={item.severity || "info"}
    >
      <div className="wb-ann-card-head">
        <div className="wb-ann-card-meta">
          <span className="wb-ann-card-icon" aria-hidden="true">
            <Icon name={isNotice ? "warn" : "rocket"} />
          </span>
          {item.badge && (
            <span className={`wb-ann-pill ${isNotice ? "is-warn" : "is-info"}`}>{item.badge}</span>
          )}
          {item.pinned && (
            <span className="wb-ann-pin" title="置顶重要提醒">
              <Icon name="pin" />置顶
            </span>
          )}
          {item.unread && <span className="wb-ann-new">NEW</span>}
        </div>
        <div className="wb-ann-card-right">
          {item.published_at && <time className="wb-ann-date">{item.published_at}</time>}
          {collapsible && (
            <button
              type="button"
              className="ghost sm wb-ann-toggle"
              aria-expanded={expanded}
              onClick={() => setExpanded(v => !v)}
            >
              <span>{expanded ? "收起" : (pointCount > 0 ? `展开详情（${pointCount} 条）` : "展开详情")}</span>
              <Icon name="chevron" className={expanded ? "is-open" : ""} />
            </button>
          )}
        </div>
      </div>

      <h3 className="wb-ann-card-title">{item.title}</h3>
      {item.summary && <p className="wb-ann-card-summary">{item.summary}</p>}

      {expanded && Array.isArray(item.points) && item.points.length > 0 && (
        <div className="wb-ann-points">
          {item.points.map((point, idx) => (
            <PointCard key={`${item.id}-pt-${idx}`} point={point} onAction={onAction} />
          ))}
        </div>
      )}

      {expanded && (item.action || item.link) && (
        <div className="wb-ann-card-foot">
          {item.action && (
            <button type="button" className="ghost sm" onClick={() => onAction(item.action)}>
              <span>{item.action.label}</span>
              <Icon name="next" />
            </button>
          )}
          {item.link && (
            <a className="wb-ann-ext-link" href={item.link.url} target="_blank" rel="noopener noreferrer">
              <span>{item.link.label}</span>
              <Icon name="external" />
            </a>
          )}
        </div>
      )}
    </article>
  );
}

export function AnnouncementCenter() {
  const demo = document.documentElement.dataset.preview === "true";
  const guideBase = document.documentElement.dataset.guideBase || "https://3441293738.github.io/creatorhub/guide/";

  const [feed, setFeed] = useState(() => decoratePayload(bundledData, readLocalState()));
  const [open, setOpen] = useState(false);
  const [filter, setFilter] = useState("all");
  const [syncing, setSyncing] = useState(false);
  const [syncHint, setSyncHint] = useState("");
  const autoPopupHandledRef = useRef(false);
  const syncTimerRef = useRef(null);

  const applyServerPayload = useCallback((data, { allowAutoPopup = false } = {}) => {
    const localRead = readLocalState();
    const serverRead = data?.read_state || { last_seen_seq: 0, last_seen_revision: "", read_ids: [] };
    const mergedRead = mergeReadStates(localRead, serverRead);
    const sourcePayload = data?.use_bundled ? bundledData : data;
    const next = decoratePayload(sourcePayload, mergedRead, {
      app_version: data?.app_version || "",
      source: data?.source || (demo ? "bundled" : "bundled"),
      remote_enabled: data?.remote_enabled,
      remote_status: data?.remote_status,
      remote_error: data?.remote_error,
    });
    setFeed(next);
    if (allowAutoPopup && next.should_auto_popup && !autoPopupHandledRef.current) {
      const hasBlockingModal = Boolean(
        document.querySelector('.wb-sheet[data-state="open"],dialog[open],.pv-overlay[style*="display: flex"]')
      );
      if (!hasBlockingModal) {
        autoPopupHandledRef.current = true;
        setOpen(true);
      }
    }
    return next;
  }, [demo]);

  const acknowledgeCurrent = useCallback((currentFeed) => {
    const target = currentFeed || feed;
    const allIds = (target.items || []).map(item => item.id).filter(Boolean);
    const nextRead = mergeReadStates(readLocalState(), {
      last_seen_seq: target.seq,
      last_seen_revision: target.revision,
      read_ids: allIds,
    });
    writeLocalState(nextRead);
    setFeed(prev => decoratePayload(prev, nextRead, {
      app_version: prev.app_version,
      source: prev.source,
      remote_enabled: prev.remote_enabled,
      remote_status: prev.remote_status,
      remote_error: prev.remote_error,
    }));
    fetch("/api/announcements/read", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        seq: nextRead.last_seen_seq,
        revision: nextRead.last_seen_revision,
        read_ids: nextRead.read_ids,
      }),
    }).catch(() => {});
  }, [feed]);

  const handleOpenChange = useCallback((nextOpen) => {
    if (nextOpen) {
      autoPopupHandledRef.current = true;
      setOpen(true);
      return;
    }
    setOpen(false);
    acknowledgeCurrent(feed);
  }, [acknowledgeCurrent, feed]);

  const refreshRemote = useCallback(async ({ force = false, silent = false } = {}) => {
    if (demo) {
      if (!silent) {
        setSyncHint("在线演示模式 · 展示当前版本内置公告");
        clearTimeout(syncTimerRef.current);
        syncTimerRef.current = setTimeout(() => setSyncHint(""), 3000);
      }
      return;
    }
    if (!navigator.onLine) {
      if (!silent) {
        setSyncHint("当前网络离线，展示本地内置公告");
        clearTimeout(syncTimerRef.current);
        syncTimerRef.current = setTimeout(() => setSyncHint(""), 3000);
      }
      return;
    }
    if (!silent) {
      setSyncing(true);
      setSyncHint("");
    }
    try {
      const resp = await fetch(`/api/announcements/refresh?force=${force ? "1" : "0"}`, {
        method: "POST",
        credentials: "same-origin",
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      const next = applyServerPayload(data, { allowAutoPopup: silent });
      if (!silent) {
        if (next.remote_status === "synced") setSyncHint("已同步最新线上公告");
        else if (next.remote_status === "up_to_date") setSyncHint("当前已是最新公告");
        else if (next.remote_status === "disabled") setSyncHint("已关闭远程拉取，仅展示内置公告");
        else setSyncHint("暂无法连接远程公告源，当前展示内置公告");
        clearTimeout(syncTimerRef.current);
        syncTimerRef.current = setTimeout(() => setSyncHint(""), 3600);
      }
    } catch {
      if (!silent) {
        setSyncHint("检查失败，当前展示内置公告");
        clearTimeout(syncTimerRef.current);
        syncTimerRef.current = setTimeout(() => setSyncHint(""), 3600);
      }
    } finally {
      if (!silent) setSyncing(false);
    }
  }, [applyServerPayload, demo]);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const resp = await fetch("/api/announcements", { credentials: "same-origin" });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const data = await resp.json();
        if (!active) return;
        applyServerPayload(data, { allowAutoPopup: true });
      } catch {
        if (!active) return;
        const fallback = decoratePayload(bundledData, readLocalState());
        setFeed(fallback);
        if (fallback.should_auto_popup && !autoPopupHandledRef.current) {
          autoPopupHandledRef.current = true;
          setOpen(true);
        }
      }
      if (active && !demo && navigator.onLine) {
        refreshRemote({ force: false, silent: true });
      }
    })();

    const onExternalOpen = () => {
      autoPopupHandledRef.current = true;
      setOpen(true);
    };
    window.addEventListener("creatorhub:open-announcements", onExternalOpen);
    return () => {
      active = false;
      clearTimeout(syncTimerRef.current);
      window.removeEventListener("creatorhub:open-announcements", onExternalOpen);
    };
  }, [applyServerPayload, demo, refreshRemote]);

  const handleAction = useCallback((action) => {
    if (!action?.tab) return;
    const bridge = window.CreatorHubBridge;
    handleOpenChange(false);
    if (action.platform) bridge?.selectPlatform?.(action.platform);
    bridge?.navigate?.(action.tab, true);
    if (action.section) {
      requestAnimationFrame(() => {
        window.CreatorHubWorkbench?.showSection?.(action.tab, action.section);
      });
    }
  }, [handleOpenChange]);

  const noticeItems = useMemo(() => (feed.items || []).filter(i => i.category === "notice"), [feed.items]);
  const updateItems = useMemo(() => (feed.items || []).filter(i => i.category === "update"), [feed.items]);
  const visibleItems = useMemo(() => {
    if (filter === "notice") return noticeItems;
    if (filter === "update") return updateItems;
    return [
      ...noticeItems.filter(i => i.pinned),
      ...updateItems.slice(0, 1),
      ...noticeItems.filter(i => !i.pinned),
      ...updateItems.slice(1),
    ];
  }, [filter, noticeItems, updateItems]);

  const latestUpdateId = updateItems[0]?.id || "";
  const versionBadge = formatVersionBadge(feed.app_version);

  return (
    <Dialog.Root open={open} onOpenChange={handleOpenChange}>
      <Dialog.Trigger asChild>
        <button
          type="button"
          className={`ghost wb-ann-trigger ${feed.unread_count > 0 ? "has-unread" : ""}`}
          aria-label={feed.unread_count > 0 ? `系统公告（${feed.unread_count} 条未读）` : "系统公告与注意事项"}
          title="查看更新内容与使用注意事项"
        >
          <Icon name="megaphone" />
          <span>公告</span>
          {feed.unread_count > 0 && <span className="wb-ann-dot" aria-hidden="true" />}
        </button>
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="wb-sheet-overlay" />
        <Dialog.Content className="wb-announcement" aria-describedby="wb-ann-desc">
          <div className="wb-ann-head">
            <div className="wb-ann-eyebrow-row">
              <span className="wb-ann-eyebrow">CREATORHUB · 官方公告</span>
              {versionBadge && <span className="wb-ann-meta-pill">{versionBadge}</span>}
              <span className="wb-ann-meta-pill is-subtle">{sourceBadgeLabel(feed, demo)}</span>
            </div>
            <div className="wb-ann-head-actions">
              <button
                type="button"
                className="ghost sm wb-ann-sync-btn"
                onClick={() => refreshRemote({ force: true, silent: false })}
                disabled={syncing}
                title="检查是否有最新公告推送"
              >
                <Icon name="refresh" className={syncing ? "wb-spin" : ""} />
                <span>{syncing ? "检查中…" : "检查更新"}</span>
              </button>
              <Dialog.Close asChild>
                <button type="button" className="ghost sm" aria-label="关闭公告">关闭</button>
              </Dialog.Close>
            </div>
          </div>

          <div className="wb-ann-intro">
            <Dialog.Title className="wb-ann-title">更新推送与使用注意事项</Dialog.Title>
            <Dialog.Description id="wb-ann-desc" className="wb-ann-desc">
              {demo
                ? "当前为在线示例演示；以下为真实使用时的风控建议与近期版本更新摘要。"
                : "开始高频采集或大号发布前，建议先速览下方风控注意事项与最新更新内容。"}
            </Dialog.Description>
          </div>

          <div className="wb-ann-tabs" role="tablist" aria-label="公告分类">
            {[
              ["all", "全部公告", (feed.items || []).length],
              ["notice", "使用注意事项", noticeItems.length],
              ["update", "更新内容", updateItems.length],
            ].map(([key, label, count]) => (
              <button
                key={key}
                type="button"
                role="tab"
                className="ghost sm wb-ann-tab"
                aria-selected={filter === key}
                onClick={() => setFilter(key)}
              >
                <span>{label}</span>
                <span className="wb-ann-tab-count">{count}</span>
              </button>
            ))}
          </div>

          <div className="wb-ann-scroll">
            {visibleItems.length > 0 ? visibleItems.map(item => (
              <AnnouncementCard
                key={item.id}
                item={item}
                defaultExpanded={item.category === "notice" || item.id === latestUpdateId}
                expandTrigger={filter === item.category ? filter : "default"}
                onAction={handleAction}
              />
            )) : (
              <div className="wb-ann-empty">暂无公告内容。</div>
            )}
          </div>

          <div className="wb-ann-footer">
            <div className="wb-ann-footer-links">
              <a href={guideBase} target="_blank" rel="noopener noreferrer">使用指南 ↗</a>
              <a href={DIAG_URL} target="_blank" rel="noopener noreferrer">在线 AI 诊断 ↗</a>
              {syncHint
                ? <span className="wb-ann-sync-hint" role="status">{syncHint}</span>
                : feed.updated_at && <span className="wb-ann-sync-hint">公告更新于 {feed.updated_at}</span>}
            </div>
            <div className="wb-ann-footer-actions">
              <span className="wb-ann-ack-note">确认后本次不再弹出</span>
              <button type="button" onClick={() => handleOpenChange(false)}>我知道了</button>
            </div>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
