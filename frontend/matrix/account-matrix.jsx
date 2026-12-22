import React, { useState, useEffect, useLayoutEffect, useMemo, useCallback, useRef } from "react";
import { createPortal } from "react-dom";
import { Icon, SelectBox, RichPager, paginateSlice } from "../ui/primitives";
import { selectionMarker } from "../ui/motion";
import {
  PLATFORMS,
  PF_MAP,
  ROLE_META,
  GROUP_COLOR_META,
  matrixApi,
  matrixToast,
  fmtCount,
  fmtDelta,
  safeThumb,
} from "./constants";

const adsProfileLabel = acc => {
  const name = String(acc?.external_profile_name || "").trim();
  const pid = String(acc?.external_profile_id || "").trim();
  if (name && name.toLowerCase() !== pid.toLowerCase()) return name;
  if (pid.length > 14) return `${pid.slice(0, 8)}…${pid.slice(-4)}`;
  return pid || "独立环境";
};

const HEALTH_FILTERS = [
  { key: "all", label: "全部账号", tone: "neutral" },
  { key: "invalid", label: "待登录 / 授权", tone: "danger" },
  { key: "proxy_issue", label: "代理故障", tone: "danger" },
  { key: "shared_proxy", label: "共用代理提醒", tone: "warn" },
  { key: "no_proxy", label: "直连风险提醒", tone: "warn" },
  { key: "risk", label: "风控冷却", tone: "warn" },
  { key: "unread_dm", label: "有未读私信", tone: "accent" },
  { key: "healthy", label: "健康可用", tone: "ok" },
];

const formatRiskReasonLabel = raw => {
  const txt = String(raw || "").trim();
  if (!txt) return "";
  return txt
    .replace(/^risk:verification_required$/i, "需完成人工安全验证")
    .replace(/^verification_required\s*[:：]\s*/i, "需人工验证：")
    .replace(/^risk:auth_invalid$/i, "账号登录态已失效")
    .replace(/^risk:cooldown$/i, "风控冷却中")
    .replace(/^risk:proxy_error$/i, "代理连接异常");
};

const HEALTH_BADGE = {
  healthy: { text: "健康正常", cls: "ok" },
  invalid: { text: "登录失效", cls: "danger" },
  proxy_issue: { text: "代理故障", cls: "danger" },
  shared_proxy: { text: "共用代理提醒", cls: "warn" },
  risk: { text: "风控/冷却", cls: "warn" },
  no_proxy: { text: "本机直连提醒", cls: "warn" },
};

// A missing role-specific session can coexist with a proxy or cooldown warning.
const loginIssue = acc => acc.login_issue || (acc.health_state === "invalid"
  ? { action: "重新登录", scope: "auto", label: "登录失效" } : null);

function accountBadge(acc, filter) {
  const issue = loginIssue(acc);
  if (issue && (filter === "invalid" || ["healthy", "invalid"].includes(acc.health_state))) {
    return { text: issue.label, cls: acc.status === "invalid" ? "danger" : "warn", hint: issue.hint || "" };
  }
  return HEALTH_BADGE[acc.health_state] || HEALTH_BADGE.healthy;
}

function AccountPrimaryAction({ acc, actions }) {
  const issue = loginIssue(acc);
  return issue
    ? <button type="button" className="sm warning-action" title={issue.hint || issue.label}
        onClick={() => actions?.relogin?.(acc.id, issue.scope)}>{issue.action}</button>
    : <button type="button" className="ghost sm" onClick={() => actions?.openBrowser?.(acc.id)}>开浏览器</button>;
}

function AccountMenuButton({ acc, open, onOpen }) {
  return (
    <button type="button" className={`mx-card-more-btn ${open ? "active" : ""}`}
      data-mx-ctx-trigger={acc.id} onClick={e => onOpen(acc, e, true)}
      title="更多操作" aria-label={`更多操作：${acc.display_name}`}
      aria-haspopup="menu" aria-expanded={open}>
      <Icon name="more" />
    </button>
  );
}

function AccountContextMenu({ menu, items, onClose }) {
  const menuRef = useRef(null);
  const [pos, setPos] = useState(() => ({ left: menu.x, top: menu.y, ready: false }));
  const [activeIdx, setActiveIdx] = useState(-1);

  const actionItems = useMemo(
    () => items.filter(it => it && it.type !== "separator" && !it.disabled),
    [items]
  );

  useLayoutEffect(() => {
    const el = menuRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const pad = 10;
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    let left;
    let top;
    if (menu.anchorRect) {
      left = menu.anchorRect.right - rect.width;
      top = menu.anchorRect.bottom + 6;
      if (top + rect.height > vh - pad) {
        top = menu.anchorRect.top - rect.height - 6;
      }
    } else {
      left = menu.x;
      top = menu.y;
      if (left + rect.width > vw - pad) left = menu.x - rect.width;
      if (top + rect.height > vh - pad) top = menu.y - rect.height;
    }
    left = Math.max(pad, Math.min(left, vw - rect.width - pad));
    top = Math.max(pad, Math.min(top, vh - rect.height - pad));
    setPos({ left, top, ready: true });
    setActiveIdx(-1);
    el.focus({ preventScroll: true });
  }, [menu.x, menu.y, menu.anchorRect, menu.acc.id]);

  const invokeItem = useCallback(item => {
    if (!item || item.disabled) return;
    onClose();
    setTimeout(() => item.onSelect?.(), 0);
  }, [onClose]);

  useEffect(() => {
    const onPointerDown = e => {
      if (menuRef.current?.contains(e.target)) return;
      const trigger = e.target?.closest?.("[data-mx-ctx-trigger]");
      if (trigger && menu.fromButton && Number(trigger.dataset.mxCtxTrigger) === menu.acc.id) return;
      onClose();
    };
    const onContextMenuOutside = e => {
      if (menuRef.current?.contains(e.target)) {
        e.preventDefault();
        return;
      }
      onClose();
    };
    const onScroll = e => {
      if (menuRef.current?.contains(e.target)) return;
      onClose();
    };
    const onResizeOrBlur = () => onClose();
    const onKeyDown = e => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
        return;
      }
      if (!actionItems.length) return;
      if (e.key === "ArrowDown") {
        e.preventDefault();
        setActiveIdx(prev => (prev + 1) % actionItems.length);
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        setActiveIdx(prev => (prev <= 0 ? actionItems.length - 1 : prev - 1));
      } else if (e.key === "Home") {
        e.preventDefault();
        setActiveIdx(0);
      } else if (e.key === "End") {
        e.preventDefault();
        setActiveIdx(actionItems.length - 1);
      } else if ((e.key === "Enter" || e.key === " ") && activeIdx >= 0 && actionItems[activeIdx]) {
        e.preventDefault();
        invokeItem(actionItems[activeIdx]);
      }
    };
    window.addEventListener("pointerdown", onPointerDown, true);
    window.addEventListener("contextmenu", onContextMenuOutside, true);
    window.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", onResizeOrBlur);
    window.addEventListener("blur", onResizeOrBlur);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("pointerdown", onPointerDown, true);
      window.removeEventListener("contextmenu", onContextMenuOutside, true);
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", onResizeOrBlur);
      window.removeEventListener("blur", onResizeOrBlur);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [onClose, actionItems, activeIdx, invokeItem, menu.acc.id, menu.fromButton]);

  const pf = PF_MAP[menu.acc.platform] || { name: menu.acc.platform, short: menu.acc.platform, color: "#64748b" };
  let cursor = -1;

  return createPortal(
    <div
      ref={menuRef}
      role="menu"
      tabIndex={-1}
      aria-label={`${menu.acc.display_name} 账号操作菜单`}
      className="wb-menu mx-context-menu"
      data-state="open"
      style={{
        left: `${pos.left}px`,
        top: `${pos.top}px`,
        visibility: pos.ready ? "visible" : "hidden",
      }}
      onContextMenu={e => e.preventDefault()}
    >
      <div className="wb-menu-label mx-ctx-head">
        <span className="mx-sel-dot" style={{ background: pf.color }} aria-hidden="true" />
        <span className="mx-ctx-title" title={menu.acc.display_name}>{menu.acc.display_name}</span>
        <span className="mx-ctx-pf">{pf.short}</span>
      </div>
      {items.map((item, idx) => {
        if (!item) return null;
        if (item.type === "separator") {
          return <div key={`sep-${idx}`} role="separator" className="wb-menu-separator" />;
        }
        const actionIndex = item.disabled ? -1 : ++cursor;
        const highlighted = actionIndex >= 0 && activeIdx === actionIndex;
        return (
          <div
            key={item.key || idx}
            role="menuitem"
            tabIndex={-1}
            className="wb-menu-item"
            data-danger={item.danger ? "" : undefined}
            data-disabled={item.disabled ? "" : undefined}
            data-highlighted={highlighted ? "" : undefined}
            aria-disabled={item.disabled || undefined}
            onPointerEnter={() => { if (actionIndex >= 0) setActiveIdx(actionIndex); }}
            onPointerLeave={() => { if (activeIdx === actionIndex) setActiveIdx(-1); }}
            onClick={e => {
              e.stopPropagation();
              invokeItem(item);
            }}
          >
            {item.icon && <Icon name={item.icon} />}
            <span className="mx-ctx-lbl">{item.label}</span>
          </div>
        );
      })}
    </div>,
    document.body
  );
}

export function AccountMatrixCenter({ ctx }) {
  const bridge = window.CreatorHubBridge;
  const actions = bridge?.accountActions;

  const [payload, setPayload] = useState({ items: [], groups: [], all_tags: [] });
  const [loading, setLoading] = useState(true);
  const [viewMode, setViewMode] = useState(() => {
    try { return localStorage.getItem("dym-acc-view") || "groups"; } catch { return "groups"; }
  });
  const [pfFilter, setPfFilter] = useState("auto"); // auto follows ctx, or explicit "all" / pf
  const [healthFilter, setHealthFilter] = useState(() => {
    const preset = window.__chAccountPresetFilter || "all";
    window.__chAccountPresetFilter = "";
    return preset;
  });
  const [groupFilter, setGroupFilter] = useState("");
  const [roleFilter, setRoleFilter] = useState("");
  const [query, setQuery] = useState("");
  const [sortBy, setSortBy] = useState("default");
  const [selectedIds, setSelectedIds] = useState(() => new Set());
  const [collapsedGroups, setCollapsedGroups] = useState(() => new Set());

  // Quick Add Account bar platform selector
  const [loginPf, setLoginPf] = useState(ctx.platform || "douyin");
  const viewSegRef = useRef(null);
  useLayoutEffect(() => selectionMarker(viewSegRef.current, "button.active"), []);

  // Modals / Inline Wizards
  const [editingMeta, setEditingMeta] = useState(null); // single account meta editor
  const [groupModal, setGroupModal] = useState(null); // { mode: 'create'|'edit', name, rename_to, color, description, preferred_country }
  const [ytChannelModal, setYtChannelModal] = useState(null); // { acc, items, loading, switching, error, source, selectedKey }
  const ytChannelSerialRef = useRef(0);
  const [contextMenu, setContextMenu] = useState(null); // { acc, x, y, anchorRect, fromButton }
  const contextMenuRef = useRef(null);
  contextMenuRef.current = contextMenu;
  const [batchTask, setBatchTask] = useState(null); // 同步自全局 SSE 的后端并发批处理任务
  const [dismissedBatchKey, setDismissedBatchKey] = useState("");
  const sseRefreshTimerRef = useRef(null);
  const completedBatchToastRef = useRef(new Set());
  const batchRunning = !!(batchTask && (batchTask.status === "queued" || batchTask.status === "running"));

  // Sequential Relogin Queue
  const [reloginQueue, setReloginQueue] = useState(null); // { list: [...], index: 0, statusText: '', running: false }
  const reloginPollRef = useRef(null);
  const reloginEpoch = useRef(0);

  useEffect(() => {
    setPfFilter("auto");
    setGroupFilter("");
    setSelectedIds(new Set());
    setContextMenu(null);
    if (!ctx.globalMode && ctx.platform) setLoginPf(ctx.platform);
  }, [ctx.globalMode, ctx.platform]);

  useEffect(() => {
    if (ctx.tab !== "accounts") setContextMenu(null);
  }, [ctx.tab]);

  const effectivePf = ctx.globalMode
    ? (pfFilter === "auto" ? "all" : pfFilter)
    : ctx.platform;
  const activeLoginPf = ctx.globalMode ? loginPf : (ctx.platform || "douyin");

  const loadSerial = useRef(0);
  const load = useCallback(async () => {
    const serial = ++loadSerial.current;
    try {
      const res = await matrixApi("/api/matrix/accounts");
      if (serial !== loadSerial.current) return;
      const items = Array.isArray(res.items) ? res.items : [];
      setPayload({
        items,
        groups: Array.isArray(res.groups) ? res.groups : [],
        all_tags: Array.isArray(res.all_tags) ? res.all_tags : [],
      });
      const validIds = new Set(items.map(item => item.id));
      setSelectedIds(prev => {
        if (!prev.size) return prev;
        let changed = false;
        const next = new Set();
        prev.forEach(id => {
          if (validIds.has(id)) next.add(id);
          else changed = true;
        });
        return changed ? next : prev;
      });
      setContextMenu(prev => {
        if (!prev) return prev;
        const updated = items.find(item => item.id === prev.acc.id);
        return updated ? { ...prev, acc: updated } : null;
      });
    } catch (_) {
      // keep existing items on transient failure
    } finally {
      if (serial === loadSerial.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
    const onRefresh = () => load();
    const onPreset = e => {
      if (e.detail) {
        setHealthFilter(e.detail);
        setViewMode("table");
      }
    };
    window.addEventListener("creatorhub:matrix:refresh", onRefresh);
    window.addEventListener("creatorhub:account-filter", onPreset);

    const syncBatchFromHub = () => {
      const list = (window.CreatorHubProgress?.getTasks?.() || []).filter(t => t.category === "matrix_batch");
      const active = list.find(t => t.status === "queued" || t.status === "running");
      const picked = active || list[0] || null;
      setBatchTask(picked);
      if (picked && ["completed", "failed", "canceled"].includes(picked.status) && !completedBatchToastRef.current.has(picked.task_key)) {
        completedBatchToastRef.current.add(picked.task_key);
        const m = picked.metrics || {};
        if (picked.status === "completed") {
          matrixToast(`${picked.title}完成：成功 ${m.ok || 0} 个${m.failed ? `，未通过/跳过 ${m.failed} 个` : ""}`, m.failed ? "info" : "ok", 5500);
        } else if (picked.status === "canceled") {
          matrixToast(`${picked.title}已停止（已完成 ${m.done || 0}/${m.total || 0}）`, "info", 4500);
        }
        const deletedIds = picked.extra?.deleted_ids || [];
        if (deletedIds.length) {
          const removedSet = new Set(deletedIds);
          setSelectedIds(prev => {
            const next = new Set();
            prev.forEach(id => { if (!removedSet.has(id)) next.add(id); });
            return next;
          });
          window.refreshMonitors?.();
          window.refreshCommentRules?.();
          window.refreshCommentTasks?.();
          window.refreshPublish?.();
        }
        load();
        window.refreshAccounts?.();
      }
    };
    const onProgressUpdate = e => {
      const t = e.detail?.task;
      if (!t || t.category === "matrix_batch") syncBatchFromHub();
    };
    const onAccountRowUpdated = () => {
      if (sseRefreshTimerRef.current) return;
      sseRefreshTimerRef.current = setTimeout(() => {
        sseRefreshTimerRef.current = null;
        load();
      }, 650);
    };
    syncBatchFromHub();
    window.addEventListener("creatorhub:progress:update", onProgressUpdate);
    window.addEventListener("creatorhub:sse:matrix.account_updated", onAccountRowUpdated);

    const timer = setInterval(() => {
      if (!document.hidden && ctx.tab === "accounts" && !editingMeta && !groupModal && !ytChannelModal && !contextMenuRef.current) load();
    }, 9000);
    return () => {
      clearInterval(timer);
      clearTimeout(sseRefreshTimerRef.current);
      sseRefreshTimerRef.current = null;
      loadSerial.current++;
      window.removeEventListener("creatorhub:matrix:refresh", onRefresh);
      window.removeEventListener("creatorhub:account-filter", onPreset);
      window.removeEventListener("creatorhub:progress:update", onProgressUpdate);
      window.removeEventListener("creatorhub:sse:matrix.account_updated", onAccountRowUpdated);
    };
  }, [load, ctx.tab, editingMeta, groupModal, ytChannelModal]);

  useEffect(() => {
    if (ctx.tab !== "accounts") setReloginQueue(null);
    return () => {
      reloginEpoch.current++;
      clearTimeout(reloginPollRef.current);
    };
  }, [ctx.tab]);

  const [tablePage, setTablePage] = useState(1);
  const [tablePageSize, setTablePageSize] = useState(15);
  useEffect(() => { setTablePage(1); }, [effectivePf, healthFilter, groupFilter, roleFilter, query, sortBy]);
  useEffect(() => { setSelectedIds(new Set()); }, [effectivePf, healthFilter, groupFilter, roleFilter, query]);

  // Hide legacy 3-column #acc-table UI while keeping DOM nodes intact
  useEffect(() => {
    const card = document.querySelector('[data-panel="accounts"] [data-section="accounts"]');
    if (!card) return;
    card.classList.add("mx-accounts-enhanced");
    return () => card.classList.remove("mx-accounts-enhanced");
  }, []);

  const switchView = mode => {
    setContextMenu(null);
    setViewMode(mode);
    try { localStorage.setItem("dym-acc-view", mode); } catch {}
  };

  // Scope accounts by platform first (for accurate health pill counts)
  const pfScopedItems = useMemo(() => {
    if (!effectivePf || effectivePf === "all") return payload.items;
    return payload.items.filter(a => a.platform === effectivePf);
  }, [payload.items, effectivePf]);

  const healthCounts = useMemo(() => {
    const c = { all: pfScopedItems.length, invalid: 0, proxy_issue: 0, shared_proxy: 0, risk: 0, no_proxy: 0, unread_dm: 0, healthy: 0 };
    pfScopedItems.forEach(a => {
      if (loginIssue(a)) c.invalid++;
      if (a.health_state !== "invalid" && c[a.health_state] !== undefined
        && !(a.health_state === "healthy" && loginIssue(a))) c[a.health_state]++;
      if (a.unread_dm > 0) c.unread_dm++;
    });
    return c;
  }, [pfScopedItems]);

  const filteredItems = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const list = pfScopedItems.filter(a => {
      if (healthFilter !== "all") {
        if (healthFilter === "unread_dm") {
          if (!(a.unread_dm > 0)) return false;
        } else if (healthFilter === "invalid") {
          if (!loginIssue(a)) return false;
        } else if (a.health_state !== healthFilter || (healthFilter === "healthy" && loginIssue(a))) {
          return false;
        }
      }
      if (groupFilter === "__ungrouped__" && a.group_name) return false;
      if (groupFilter && groupFilter !== "__ungrouped__" && a.group_name !== groupFilter) return false;
      if (roleFilter && a.account_role !== roleFilter) return false;
      if (!needle) return true;
      const hay = [
        a.display_name, a.nickname, a.alias, a.douyin_id, a.sec_uid,
        a.group_name, a.exit_ip, a.fp_country, a.fp_city, PF_MAP[a.platform]?.name,
        ...(a.tags || []),
      ].join(" ").toLowerCase();
      return hay.includes(needle);
    });

    const sorted = [...list];
    if (sortBy === "followers") sorted.sort((a, b) => b.follower_count - a.follower_count);
    else if (sortBy === "delta") sorted.sort((a, b) => b.fans_delta - a.fans_delta);
    else if (sortBy === "unread") sorted.sort((a, b) => b.unread_dm - a.unread_dm);
    else if (sortBy === "tasks") sorted.sort((a, b) => (b.tasks?.total || 0) - (a.tasks?.total || 0));
    else sorted.sort((a, b) => (Number(b.pinned) - Number(a.pinned)) || (a.sort_order - b.sort_order) || (a.id - b.id));
    return sorted;
  }, [pfScopedItems, healthFilter, groupFilter, roleFilter, query, sortBy]);

  // Group buckets for Group Matrix View
  const groupedBuckets = useMemo(() => {
    const groupMetaByName = new Map(payload.groups.map(g => [g.name, g]));
    const map = new Map();
    payload.groups.forEach(g => {
      map.set(g.name, { meta: g, accounts: [] });
    });
    const ungrouped = [];
    filteredItems.forEach(acc => {
      if (!acc.group_name) {
        ungrouped.push(acc);
      } else {
        if (!map.has(acc.group_name)) {
          map.set(acc.group_name, {
            meta: groupMetaByName.get(acc.group_name) || { name: acc.group_name, color: "blue", description: "" },
            accounts: [],
          });
        }
        map.get(acc.group_name).accounts.push(acc);
      }
    });
    const out = [...map.values()].filter(b => (
      b.accounts.length > 0
      || (ctx.globalMode && !query && healthFilter === "all" && !roleFilter && (!groupFilter || groupFilter === b.meta.name))
      || (!ctx.globalMode && groupFilter && groupFilter === b.meta.name)
    ));
    if (ungrouped.length > 0 || out.length === 0) {
      out.push({
        meta: {
          name: "",
          label: "未分组账号",
          color: "slate",
          description: ctx.globalMode
            ? "建议按跨平台 IP 人设或业务团队归入矩阵组，便于一键群发与批量运维"
            : "可按业务线或人设归入分组，便于批量管理与同平台多号群发",
        },
        accounts: ungrouped,
        isUngrouped: true,
      });
    }
    return out;
  }, [filteredItems, payload.groups, query, healthFilter, roleFilter, groupFilter, ctx.globalMode]);

  const toggleOne = id => {
    setSelectedIds(prev => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id); else next.add(id);
      return next;
    });
  };

  const toggleGroupSelection = accounts => {
    const ids = accounts.map(a => a.id);
    setSelectedIds(prev => {
      const next = new Set(prev);
      const allSelected = ids.length > 0 && ids.every(id => next.has(id));
      ids.forEach(id => { if (allSelected) next.delete(id); else next.add(id); });
      return next;
    });
  };

  const toggleSelectAllVisible = () => toggleGroupSelection(filteredItems);

  const refreshEverything = async () => {
    await load();
    actions?.refreshAll?.();
  };

  // Single account pin quick toggle
  const togglePin = async acc => {
    try {
      await matrixApi(`/api/accounts/${acc.id}/meta`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pinned: !acc.pinned }),
      });
      load();
    } catch (e) {
      matrixToast("置顶更新失败：" + e.message, "err");
    }
  };

  // Batch operations
  const runBatchApi = async (body, okMsg) => {
    const ids = [...selectedIds];
    if (!ids.length) return;
    try {
      const res = await matrixApi("/api/matrix/accounts/batch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ account_ids: ids, ...body }),
      });
      matrixToast(typeof okMsg === "function" ? okMsg(res) : okMsg, "ok");
      if (res && res.warning) {
        setTimeout(() => matrixToast("⚠️ " + res.warning, "info", 6500), 280);
      }
      await refreshEverything();
    } catch (e) {
      matrixToast("批量操作失败：" + e.message, "err");
    }
  };

  const handleBatchGroup = async () => {
    const options = [
      ...payload.groups.map(g => ({ value: g.name, label: g.name })),
      { value: "__new__", label: "输入新建矩阵分组…" },
      { value: "", label: "移出分组（设为未分组）" },
    ];
    const picked = await window.uiSelect?.({
      title: `批量分配矩阵分组（已选 ${selectedIds.size} 个账号）`,
      hint: "跨平台账号可归入同一个 IP 人设组或业务组，方便聚合对比与一键群发。",
      options,
      value: payload.groups[0]?.name || "__new__",
    });
    if (picked === null || picked === undefined) return;
    let groupName = picked;
    if (picked === "__new__") {
      const custom = await window.uiPrompt?.({
        title: "新建矩阵分组并移入所选账号",
        hint: "例如：户外露营-主IP、美妆矩阵A组、纯采集工具号池",
        placeholder: "输入矩阵分组名称",
      });
      if (!custom || !custom.trim()) return;
      groupName = custom.trim();
      await matrixApi("/api/matrix/groups", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: groupName, color: "blue" }),
      }).catch(() => {});
    }
    await runBatchApi({ action: "set_group", group_name: groupName }, groupName ? `已移入「${groupName}」` : "已移出分组");
  };

  const handleBatchRole = async () => {
    const picked = await window.uiSelect?.({
      title: `批量设置账号职能角色（已选 ${selectedIds.size} 个账号）`,
      hint: "将核心大号标为「创作主号」可避免误用于高频爬虫；工具小号标为「采集小号」。",
      options: [
        { value: "publish", label: "创作主号（专注发布 / 私信，避免高频抓取）" },
        { value: "crawler", label: "采集小号（专供监控 / 关键词与评论采集）" },
        { value: "hybrid", label: "综合通用（发布与采集通用）" },
      ],
      value: "publish",
    });
    if (!picked) return;
    await runBatchApi({ action: "set_role", account_role: picked }, `已批量设为「${ROLE_META[picked]?.label || picked}」`);
  };

  const handleBatchTags = async () => {
    const raw = await window.uiPrompt?.({
      title: `批量追加标签（已选 ${selectedIds.size} 个账号）`,
      hint: "多个标签用逗号分隔；输入 CLEAR 可清空所选账号标签。",
      placeholder: "例如：主力变现, 日更, 美区",
    });
    if (raw === null || raw === undefined || !raw.trim()) return;
    if (raw.trim().toUpperCase() === "CLEAR") {
      await runBatchApi({ action: "clear_tags" }, "已清空所选账号标签");
    } else {
      await runBatchApi({ action: "add_tags", tags: raw }, "已批量追加标签");
    }
  };

  const handleBatchRuntime = async () => {
    let catalog;
    try {
      catalog = await matrixApi("/api/browser-backends");
    } catch (e) {
      matrixToast("读取内核列表失败：" + e.message, "err");
      return;
    }
    const opts = typeof window.browserChoiceOptions === "function"
      ? window.browserChoiceOptions(catalog, { localOnly: false, includeAdspower: false })
      : [{ value: "default", label: "跟随全局默认" }, { value: "local", label: "系统 Chrome / Patchright" }];
    const selected = await window.uiSelect?.({
      title: `批量切换浏览器内核（已选 ${selectedIds.size} 个账号）`,
      hint: "支持批量切换本地 Chrome/Patchright 或 Fingerprint Chromium；AdsPower 需在单个账号中逐一绑定独立环境 ID。",
      options: opts,
      value: "default",
    });
    if (!selected) return;
    const [backend, runtimeId = ""] = String(selected).split("::", 2);
    await runBatchApi(
      { action: "set_browser_backend", browser_backend: backend || "default", browser_runtime_id: runtimeId },
      res => `已切换 ${res.updated} 个账号内核${res.skipped_xhs ? `（已自动跳过 ${res.skipped_xhs} 个小红书原生账号）` : ""}`
    );
  };

  const startBackendBatchJob = async (action, targetIds = null) => {
    const ids = Array.isArray(targetIds) ? targetIds : [...selectedIds];
    if (!ids.length || batchRunning) return;
    setDismissedBatchKey("");
    try {
      const job = await matrixApi("/api/matrix/batch-jobs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action, account_ids: ids }),
      });
      matrixToast(`已启动「${job.label}」（${job.total} 个账号 · 并发 ${job.concurrency}），切换页面也会在后台继续`, "info", 4200);
    } catch (e) {
      matrixToast("启动批量任务失败：" + e.message, "err");
    }
  };

  const handleBatchSequentialCheck = async kind => {
    await startBackendBatchJob(kind === "proxy" ? "test_proxy" : "refresh_profile");
  };

  const handleBatchDelete = async () => {
    const ids = [...selectedIds];
    if (!ids.length || batchRunning) return;
    const targets = ids.map(id => payload.items.find(a => a.id === id)).filter(Boolean);
    const preview = targets.slice(0, 5).map(a => a.display_name).join("、");
    const suffix = targets.length > 5 ? ` 等共 ${targets.length} 个账号` : `（共 ${ids.length} 个账号）`;
    const ok = await window.uiConfirm?.({
      title: `批量删除 ${ids.length} 个账号`,
      message: `即将删除：${preview || `所选账号`}${suffix}。\n删除后将取消未执行任务、停用关联规则与监控并清理独占登录环境，历史内容保留；有任务正在执行中的账号将自动跳过。`,
      okText: `确认删除 (${ids.length})`,
      danger: true,
    });
    if (!ok) return;
    await startBackendBatchJob("delete_accounts", ids);
  };

  const openEditMeta = useCallback(acc => {
    setEditingMeta({
      id: acc.id,
      nickname: acc.nickname,
      platform: acc.platform,
      alias: acc.alias || "",
      group_name: acc.group_name || "",
      account_role: acc.account_role || "hybrid",
      tagsText: (acc.tags || []).join(", "),
      pinned: !!acc.pinned,
    });
  }, []);

  const ytChannelKey = useCallback((ch, idx = 0) => {
    if (!ch) return "";
    if (ch.page_id) return `pg:${ch.page_id}`;
    if (ch.handle) return `h:${String(ch.handle).toLowerCase()}`;
    if (ch.channel_id) return `uc:${ch.channel_id}`;
    return `n:${String(ch.name || "").toLowerCase()}:${idx}`;
  }, []);

  const loadYtChannels = useCallback(async (acc, { forceBrowser = false } = {}) => {
    if (!acc) return;
    const serial = ++ytChannelSerialRef.current;
    setYtChannelModal(prev => ({
      acc,
      items: prev && prev.acc?.id === acc.id ? prev.items : [],
      loading: true,
      switching: false,
      error: "",
      source: prev && prev.acc?.id === acc.id ? prev.source : "",
      selectedKey: prev && prev.acc?.id === acc.id ? prev.selectedKey : "",
    }));
    try {
      const res = await matrixApi("/api/youtube/channels", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ account_id: acc.id, force_browser: !!forceBrowser }),
      });
      if (serial !== ytChannelSerialRef.current) return;
      const items = Array.isArray(res.items) ? res.items : [];
      const activeIdx = items.findIndex(ch => ch && ch.is_selected);
      const pickedIdx = activeIdx >= 0 ? activeIdx : (items.length ? 0 : -1);
      setYtChannelModal(prev => {
        if (!prev || prev.acc?.id !== acc.id) return prev;
        return {
          ...prev,
          items,
          loading: false,
          error: res.error || "",
          source: res.source || "",
          selectedKey: pickedIdx >= 0 ? ytChannelKey(items[pickedIdx], pickedIdx) : "",
        };
      });
    } catch (err) {
      if (serial !== ytChannelSerialRef.current) return;
      setYtChannelModal(prev => {
        if (!prev || prev.acc?.id !== acc.id) return prev;
        return {
          ...prev,
          loading: false,
          error: err.message || "读取 YouTube 频道列表失败",
        };
      });
    }
  }, [ytChannelKey]);

  const openYtChannelModal = useCallback(acc => {
    if (!acc) return;
    loadYtChannels(acc, { forceBrowser: false });
  }, [loadYtChannels]);

  const closeYtChannelModal = useCallback(() => {
    setYtChannelModal(prev => {
      if (prev?.switching) return prev;
      ytChannelSerialRef.current++;
      return null;
    });
  }, []);

  useEffect(() => {
    if (!ytChannelModal) return;
    const onKeyDown = e => {
      if (e.key === "Escape" && !ytChannelModal.switching) {
        e.preventDefault();
        closeYtChannelModal();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [ytChannelModal, closeYtChannelModal]);

  const confirmYtChannelSwitch = async e => {
    e?.preventDefault?.();
    if (!ytChannelModal || ytChannelModal.loading || ytChannelModal.switching) return;
    const { acc, items, selectedKey } = ytChannelModal;
    const chosenIdx = items.findIndex((ch, idx) => ytChannelKey(ch, idx) === selectedKey);
    const chosen = chosenIdx >= 0 ? items[chosenIdx] : null;
    if (!chosen) return;

    setYtChannelModal(prev => (prev ? { ...prev, switching: true, error: "" } : prev));
    try {
      const res = await matrixApi("/api/youtube/channels/switch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          account_id: acc.id,
          channel_name: chosen.name || "",
          handle: chosen.handle || "",
          page_id: chosen.page_id || "",
          is_brand: typeof chosen.is_brand === "boolean" ? chosen.is_brand : Boolean(chosen.page_id),
        }),
      });
      const label = res.nickname || chosen.name || chosen.handle || "目标频道";
      if (res.profile_error) {
        matrixToast(`已切换至「${label}」并保存登录态，资料刷新提示：${res.profile_error}`, "info", 6000);
      } else {
        matrixToast(`已切换至 YouTube 频道「${label}」并刷新资料`, "ok", 4800);
      }
      ytChannelSerialRef.current++;
      setYtChannelModal(null);
      await refreshEverything();
      window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
    } catch (err) {
      const msg = err.message || "切换 YouTube 频道失败";
      matrixToast("切换频道失败：" + msg, "err", 6500);
      setYtChannelModal(prev => (prev ? { ...prev, switching: false, error: msg } : prev));
    }
  };

  const closeSingleBrowser = useCallback(async acc => {
    try {
      await matrixApi("/api/matrix/accounts/batch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ account_ids: [acc.id], action: "close_browsers" }),
      });
      matrixToast("已关闭该账号浏览器窗口", "ok");
      load();
    } catch (e) {
      matrixToast("关闭浏览器失败：" + e.message, "err");
    }
  }, [load]);

  const closeContextMenu = useCallback(() => setContextMenu(null), []);

  const openAccountMenu = useCallback((acc, e, fromButton = false) => {
    if (!fromButton && e.shiftKey) return;
    e.preventDefault();
    e.stopPropagation();
    if (fromButton) {
      const rect = e.currentTarget.getBoundingClientRect();
      setContextMenu(prev => (
        prev && prev.fromButton && prev.acc.id === acc.id
          ? null
          : { acc, x: rect.right, y: rect.bottom + 6, anchorRect: rect, fromButton: true }
      ));
      return;
    }
    setContextMenu({ acc, x: e.clientX, y: e.clientY, anchorRect: null, fromButton: false });
  }, []);

  const contextMenuItems = useMemo(() => {
    if (!contextMenu?.acc) return [];
    const acc = contextMenu.acc;
    const checked = selectedIds.has(acc.id);
    const items = [];
    const issue = loginIssue(acc);
    if (issue) {
      items.push({ key: "relogin", icon: "qr", label: issue.action, onSelect: () => actions?.relogin?.(acc.id, issue.scope) });
    }
    if (acc.health_state !== "invalid") {
      items.push({
        key: "browser",
        icon: "external",
        label: acc.browser_open ? "前置 / 重开浏览器" : "唤起独立浏览器",
        onSelect: () => actions?.openBrowser?.(acc.id),
      });
    }
    if (acc.browser_open) {
      items.push({ key: "close-browser", icon: "x", label: "关闭浏览器窗口", onSelect: () => closeSingleBrowser(acc) });
    }
    items.push({ key: "hub", icon: "library", label: "查看数据 / 私信", onSelect: () => bridge?.openAccount?.(acc.id) });
    items.push({ key: "refresh", icon: "refresh", label: "刷新资料与登录态", onSelect: () => actions?.refreshProfile?.(acc.id) });
    if (!issue) {
      items.push({ key: "relogin-alt", icon: "qr", label: "重新扫码登录", onSelect: () => actions?.relogin?.(acc.id) });
    }
    if (acc.platform === "douyin") {
      items.push({
        key: "douyin-cli-auth",
        icon: "bolt",
        label: acc.open_cli_authorized ? "官方 CLI 授权管理（已授权）" : "官方 CLI 扫码授权",
        onSelect: () => window.CreatorHubDouyinCli?.openAuthModal?.(acc.id, { force: !!acc.open_cli_authorized }),
      });
    }
    if (acc.platform === "youtube" && acc.health_state !== "invalid") {
      items.push({
        key: "yt-switch-channel",
        icon: "user",
        label: "切换 YouTube 频道",
        onSelect: () => openYtChannelModal(acc),
      });
    }
    items.push({ type: "separator" });
    items.push({ key: "meta", icon: "edit", label: "编辑归类 / 备注 / 标签", onSelect: () => openEditMeta(acc) });
    items.push({ key: "pin", icon: "star", label: acc.pinned ? "取消置顶" : "置顶核心账号", onSelect: () => togglePin(acc) });
    items.push({ key: "select", icon: "check", label: checked ? "取消勾选" : "勾选此账号", onSelect: () => toggleOne(acc.id) });
    items.push({ type: "separator" });
    items.push({ key: "proxy", icon: "globe", label: "配置独立代理", onSelect: () => actions?.setProxy?.(acc.id) });
    if (acc.has_proxy) {
      items.push({ key: "test-proxy", icon: "network", label: "测试代理连通性", onSelect: () => actions?.testProxy?.(acc.id) });
    }
    items.push({ key: "fp", icon: "fingerprint", label: "设备指纹配置", onSelect: () => actions?.manageFingerprint?.(acc.id) });
    items.push({ key: "backend", icon: "settings", label: "切换浏览器内核", onSelect: () => actions?.setBrowserBackend?.(acc.id) });
    if (acc.browser_backend === "fingerprint_chromium" || acc.browser_backend === "adspower") {
      items.push({ key: "env-check", icon: "shield", label: "打开环境检测页", onSelect: () => actions?.checkEnvironment?.(acc.id) });
    }
    items.push({ type: "separator" });
    items.push({ key: "delete", icon: "trash", label: "删除账号", danger: true, onSelect: () => actions?.delAccount?.(acc.id) });
    return items;
  }, [contextMenu, selectedIds, actions, bridge, closeSingleBrowser, openEditMeta, openYtChannelModal]);

  // Sequential Relogin Wizard for invalid accounts
  const startSequentialRelogin = list => {
    const invalidList = list.filter(loginIssue);
    if (!invalidList.length) {
      matrixToast("当前没有需要补登的账号", "info");
      return;
    }
    const queueObj = { list: invalidList, index: 0, statusText: "准备唤起第 1 个账号登录窗口…", running: true };
    setReloginQueue(queueObj);
    triggerReloginStep(invalidList, 0);
  };

  const triggerReloginStep = async (list, idx) => {
    const epoch = ++reloginEpoch.current;
    clearTimeout(reloginPollRef.current);
    if (idx >= list.length) {
      setReloginQueue(null);
      matrixToast("补登向导已结束，请以账号列表最新状态为准", "info", 5000);
      refreshEverything();
      return;
    }
    const acc = list[idx];
    setReloginQueue({ list, index: idx, statusText: `正在打开「${acc.display_name}」(${PF_MAP[acc.platform]?.name}) 登录窗口…`, running: true });
    try {
      const issue = loginIssue(acc);
      const res = await matrixApi(`/api/accounts/${acc.id}/relogin/start?scope=${issue.scope}`, { method: "POST" });
      if (epoch !== reloginEpoch.current) return;
      setReloginQueue({
        list,
        index: idx,
        statusText: issue.scope === "creator"
          ? "请在弹出的创作平台窗口确认登录（若已自动登录请稍候自动同步），完成后将自动切换下一个账号…"
          : "请在弹出的独立浏览器窗口扫码登录，成功后将自动切换下一个账号…",
        running: true,
      });
      const poll = async () => {
        try {
          const st = await matrixApi(`/api/login/browser/poll?task_id=${encodeURIComponent(res.task_id)}`);
          if (epoch !== reloginEpoch.current) return;
          if (st.status === "confirmed" && st.profile_status === "invalid") {
            setReloginQueue({ list, index: idx, statusText: "登录校验未通过，请重试或跳过", running: false });
            refreshEverything();
            return;
          }
          if (st.status === "confirmed") {
            matrixToast(`「${acc.display_name}」补登成功`, "ok");
            refreshEverything();
            triggerReloginStep(list, idx + 1);
            return;
          }
          if (st.status === "cancelled") {
            setReloginQueue({ list, index: idx, statusText: "登录窗口已关闭，未完成补登，可点重试或跳到下一个", running: false });
            refreshEverything();
            return;
          }
          if (st.status === "expired" || st.status === "error") {
            setReloginQueue({ list, index: idx, statusText: `本次扫码未完成 (${st.error || st.status})，可点重试或跳到下一个`, running: false });
            return;
          }
          reloginPollRef.current = setTimeout(poll, 800);
        } catch (_) {
          if (epoch !== reloginEpoch.current) return;
          setReloginQueue({ list, index: idx, statusText: "状态轮询中断，可手动重试或进入下一个", running: false });
        }
      };
      poll();
    } catch (e) {
      if (epoch !== reloginEpoch.current) return;
      setReloginQueue({ list, index: idx, statusText: `启动失败：${e.message}`, running: false });
    }
  };

  const saveAccountMetaModal = async e => {
    e.preventDefault();
    if (!editingMeta) return;
    try {
      await matrixApi(`/api/accounts/${editingMeta.id}/meta`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          alias: editingMeta.alias,
          group_name: editingMeta.group_name,
          account_role: editingMeta.account_role,
          tags: editingMeta.tagsText,
          pinned: editingMeta.pinned,
        }),
      });
      matrixToast("账号矩阵归类信息已保存", "ok");
      setEditingMeta(null);
      refreshEverything();
    } catch (err) {
      matrixToast("保存失败：" + err.message, "err");
    }
  };

  const saveGroupModal = async e => {
    e.preventDefault();
    if (!groupModal) return;
    try {
      await matrixApi("/api/matrix/groups", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: groupModal.mode === "edit" ? groupModal.originalName : groupModal.name,
          rename_to: groupModal.name,
          color: groupModal.color,
          description: groupModal.description,
          preferred_country: groupModal.preferred_country,
        }),
      });
      matrixToast("矩阵分组已保存", "ok");
      setGroupModal(null);
      load();
    } catch (err) {
      matrixToast("分组保存失败：" + err.message, "err");
    }
  };

  const deleteGroup = async name => {
    const ok = await window.uiConfirm?.({
      title: `解散矩阵组「${name}」`,
      message: "仅移除该分组归类（组内账号将变为未分组，不会删除任何账号或登录态）。确认继续？",
      okText: "移除分组",
      danger: true,
    });
    if (!ok) return;
    try {
      await matrixApi(`/api/matrix/groups/${encodeURIComponent(name)}`, { method: "DELETE" });
      matrixToast(`已移除分组「${name}」`, "ok");
      setGroupModal(null);
      if (groupFilter === name) setGroupFilter("");
      load();
    } catch (err) {
      matrixToast("删除分组失败：" + err.message, "err");
    }
  };

  const jumpGroupPublish = accounts => {
    const scoped = ctx.globalMode ? accounts : accounts.filter(a => a.platform === ctx.platform);
    const validIds = scoped.filter(a => a.status !== "invalid").map(a => a.id);
    window.__chPublishPresetAccounts = validIds;
    window.dispatchEvent(new CustomEvent("creatorhub:publish-preset", { detail: { accountIds: validIds } }));
    bridge?.navigate?.("publish", true);
    setTimeout(() => window.CreatorHubWorkbench?.showSection?.("publish", "matrix"), 0);
  };

  const loginPfMeta = PF_MAP[activeLoginPf] || PLATFORMS[0];
  const openCount = pfScopedItems.filter(a => a.browser_open).length;
  const invalidInScope = filteredItems.filter(loginIssue);
  const visibleFilterGroups = useMemo(() => {
    if (ctx.globalMode) return payload.groups;
    const usedNames = new Set(pfScopedItems.map(a => a.group_name).filter(Boolean));
    return payload.groups.filter(g => usedNames.has(g.name) || g.name === groupFilter);
  }, [payload.groups, pfScopedItems, ctx.globalMode, groupFilter]);

  return (
    <div className="mx-acc-wrap">
      {/* Add Account & Fast Actions Ribbon */}
      <div className="mx-add-acc-bar">
        <div className="mx-add-acc-left">
          <span className="mx-bar-kicker"><Icon name="plus" />{ctx.globalMode ? "快速接入新账号" : `接入${loginPfMeta.name}账号`}</span>
          {ctx.globalMode && (
            <SelectBox
              value={loginPf}
              onChange={setLoginPf}
              ariaLabel="选择要添加账号的目标平台"
              options={PLATFORMS.map(p => ({ value: p.id, label: p.name, dot: p.color }))}
            />
          )}
          <button type="button" className="sm" onClick={() => bridge?.launchPlatformLogin?.(activeLoginPf, "main")}>
            <Icon name="qr" /><span>{loginPfMeta.name}扫码 / 网页登录</span>
          </button>
          {loginPfMeta.hasCreatorLogin && (
            <button type="button" className="ghost sm" onClick={() => bridge?.launchPlatformLogin?.(activeLoginPf, "creator")}>
              <Icon name="send" /><span>创作者中心登录</span>
            </button>
          )}
          {loginPfMeta.hasCookie && (
            <button type="button" className="ghost sm" onClick={() => bridge?.launchPlatformLogin?.(activeLoginPf, "cookie")}>
              <Icon name="cookie" /><span>Cookie / Token 导入</span>
            </button>
          )}
        </div>
        <div className="mx-add-acc-right">
          {!reloginQueue && invalidInScope.length > 1 && (
            <button
              type="button"
              className="sm warning-action"
              onClick={() => startSequentialRelogin(invalidInScope)}
            >
              <Icon name="scan" /><span>逐个补登 {invalidInScope.length} 个账号</span>
            </button>
          )}
          <button
            type="button"
            className="ghost sm"
            onClick={() => setGroupModal({ mode: "create", name: "", originalName: "", color: "blue", description: "", preferred_country: "" })}
          >
            <Icon name="folder" /><span>新建矩阵组</span>
          </button>
        </div>
      </div>
      <p className="field-help" style={{ margin: "-6px 0 2px", padding: "0 2px" }}>
        支持同平台依次添加并保存多个独立账号（浏览器环境与会话彼此隔离、互不覆盖），便于分摊监控任务或在监控列表中一键「批量换号」。
      </p>

      {/* Sequential Relogin Active Banner */}
      {reloginQueue && (
        <div className="mx-wizard-bar" role="region" aria-label="连续扫码补登向导">
          <div className="mx-wizard-info">
            <span className="mx-st-pill warn">补登进度 {reloginQueue.index + 1} / {reloginQueue.list.length}</span>
            <b>{reloginQueue.list[reloginQueue.index]?.display_name}</b>
            <span className="mut">({PF_MAP[reloginQueue.list[reloginQueue.index]?.platform]?.name})</span>
            <span className="mx-wizard-status">{reloginQueue.statusText}</span>
          </div>
          <div className="mx-wizard-actions">
            <button type="button" className="ghost sm" disabled={reloginQueue.running} onClick={() => triggerReloginStep(reloginQueue.list, reloginQueue.index)}>
              重试当前号
            </button>
            <button type="button" className="ghost sm" onClick={() => triggerReloginStep(reloginQueue.list, reloginQueue.index + 1)}>
              跳过，下一个
            </button>
            <button type="button" className="ghost sm danger" onClick={() => { reloginEpoch.current++; clearTimeout(reloginPollRef.current); setReloginQueue(null); refreshEverything(); }}>
              结束向导
            </button>
          </div>
        </div>
      )}

      {/* Backend Concurrent Batch Job Progress Card */}
      {batchTask && batchTask.task_key !== dismissedBatchKey && (() => {
        const m = batchTask.metrics || {};
        const pct = Math.max(0, Math.min(100, Math.round(Number(batchTask.percent || 0))));
        const failedIds = Array.isArray(batchTask.extra?.failed_ids) ? batchTask.extra.failed_ids : [];
        const failedSamples = Array.isArray(batchTask.extra?.failed_samples) ? batchTask.extra.failed_samples : [];
        const isActive = batchTask.status === "queued" || batchTask.status === "running";
        const canRetryFailed = !isActive && failedIds.length > 0 && batchTask.extra?.action !== "delete_accounts";
        const tone = batchTask.status === "completed" ? (failedIds.length ? "warn" : "ok") : batchTask.status === "failed" ? "danger" : "info";
        const etaTxt = isActive && batchTask.eta_seconds ? window.CreatorHubProgress?.fmtEta?.(batchTask.eta_seconds) : "";
        return (
          <div className="mx-batch-progress-card" role="status">
            <div className="mx-batch-progress-head">
              <div className="mx-wizard-info">
                <b>{batchTask.title}</b>
                <span className="pill bare">并发 {m.concurrency || 1}</span>
                <span>{batchTask.phase_label}</span>
              </div>
              <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
                <b className="progress-num" style={{ fontSize: "13px" }}>{pct}%</b>
                {isActive ? (
                  <button
                    type="button"
                    className="ghost sm danger"
                    onClick={() => window.CreatorHubProgress?.cancelTask?.(batchTask.task_key)}
                  >
                    停止批量任务
                  </button>
                ) : (
                  <>
                    {canRetryFailed && (
                      <button
                        type="button"
                        className="ghost sm"
                        onClick={() => startBackendBatchJob(batchTask.extra.action, failedIds)}
                      >
                        重试失败项 ({failedIds.length})
                      </button>
                    )}
                    {failedIds.length > 0 && (
                      <button
                        type="button"
                        className="ghost sm"
                        onClick={() => setSelectedIds(new Set(failedIds))}
                      >
                        仅勾选失败项
                      </button>
                    )}
                    <button
                      type="button"
                      className="ghost sm"
                      onClick={() => setDismissedBatchKey(batchTask.task_key)}
                    >
                      关闭
                    </button>
                  </>
                )}
              </div>
            </div>
            <div className="progress-track" role="progressbar" aria-label={batchTask.title} aria-valuemin="0" aria-valuemax="100" aria-valuenow={pct}>
              <div className={`progress-fill ${tone !== "info" ? `tone-${tone}` : ""}`} style={{ width: `${pct}%` }} />
            </div>
            <div className="mx-batch-progress-stats progress-num">
              <span>进度 <b>{m.done || 0} / {m.total || 0}</b></span>
              <span>成功 <b style={{ color: "var(--success)" }}>{m.ok || 0}</b></span>
              <span>失败/跳过 <b style={{ color: (m.failed || 0) ? "var(--danger)" : "inherit" }}>{m.failed || 0}</b></span>
              {etaTxt && <span>{etaTxt}</span>}
              {failedSamples.length > 0 && !isActive && (
                <span style={{ color: "var(--danger)" }} title={failedSamples.join("\n")}>
                  示例：{failedSamples[0]}
                </span>
              )}
            </div>
          </div>
        );
      })()}

      {/* Health Status Quick-Filter Pills */}
      <div className="mx-health-pills" role="tablist" aria-label="按账号健康状态快速筛选">
        {HEALTH_FILTERS.map(f => {
          const cnt = healthCounts[f.key] || 0;
          const active = healthFilter === f.key;
          if (!cnt && !active && !["all", "invalid"].includes(f.key)) return null;
          return (
            <button
              key={f.key}
              type="button"
              role="tab"
              aria-selected={active}
              className={`mx-hpill tone-${f.tone} ${active ? "active" : ""} ${cnt === 0 && f.key !== "all" ? "zero" : ""}`}
              onClick={() => setHealthFilter(f.key)}
            >
              <span>{f.label}</span>
              <b>{cnt}</b>
            </button>
          );
        })}
      </div>

      {/* Multi-Dimensional Filter Toolbar + View Switcher */}
      <div className="mx-acc-toolbar">
        <label className="mx-search-box">
          <Icon name="search" />
          <input
            type="search"
            value={query}
            onChange={e => setQuery(e.target.value)}
            placeholder="搜备注名 / 昵称 / 平台号 / 分组 / 标签 / 出口 IP…"
            aria-label="搜索矩阵账号"
          />
        </label>

        {ctx.globalMode && (
          <SelectBox
            value={effectivePf}
            onChange={setPfFilter}
            ariaLabel="平台筛选"
            options={[
              { value: "all", label: "全部平台", icon: "globe", count: payload.items.length },
              ...PLATFORMS.map(p => ({
                value: p.id,
                label: p.name,
                dot: p.color,
                count: payload.items.filter(x => x.platform === p.id).length,
              })),
            ]}
          />
        )}

        <SelectBox
          value={groupFilter}
          onChange={setGroupFilter}
          ariaLabel="矩阵分组筛选"
          options={[
            { value: "", label: "全部矩阵组", icon: "layers" },
            ...visibleFilterGroups.map(g => ({
              value: g.name,
              label: g.name,
              dot: GROUP_COLOR_META[g.color]?.dot || "#3b82f6",
            })),
            { value: "__ungrouped__", label: "未分组账号" },
          ]}
        />

        <SelectBox
          value={roleFilter}
          onChange={setRoleFilter}
          ariaLabel="职能角色筛选"
          options={[
            { value: "", label: "全部角色" },
            { value: "publish", label: "创作主号", icon: "film" },
            { value: "crawler", label: "采集小号", icon: "target" },
            { value: "hybrid", label: "综合通用", icon: "refresh" },
          ]}
        />

        <SelectBox
          value={sortBy}
          onChange={setSortBy}
          ariaLabel="账号排序"
          options={[
            { value: "default", label: "排序：置顶优先" },
            { value: "followers", label: "排序：粉丝从高到低" },
            { value: "delta", label: "排序：近期涨粉最快" },
            { value: "unread", label: "排序：未读私信优先" },
            { value: "tasks", label: "排序：任务负载优先" },
          ]}
        />

        <div className="mx-view-seg" ref={viewSegRef} role="group" aria-label="账号视图切换">
          <button type="button" className={viewMode === "groups" ? "active" : ""} onClick={() => switchView("groups")} title="按跨平台人设或业务分组折叠展示">
            <Icon name="layers" /><span>矩阵分组</span>
          </button>
          <button type="button" className={viewMode === "table" ? "active" : ""} onClick={() => switchView("table")} title="高密度百号巡检表格">
            <Icon name="list" /><span>高密表格</span>
          </button>
          <button type="button" className={viewMode === "browsers" ? "active" : ""} onClick={() => switchView("browsers")} title="实时浏览器窗口与工作会话网格">
            <Icon name="monitor" /><span>浏览器墙{openCount > 0 ? ` (${openCount})` : ""}</span>
          </button>
        </div>
      </div>

      {/* Floating / Sticky Batch Operations Bar */}
      {selectedIds.size > 0 && (
        <div className="mx-batch-bar" role="region" aria-label="账号批量运维工具栏">
          <div className="mx-batch-count">
            <b>已勾选 {selectedIds.size} 个账号</b>
            <button type="button" className="ghost sm" onClick={toggleSelectAllVisible}>
              {filteredItems.every(a => selectedIds.has(a.id)) ? "取消全选" : `全选筛选结果 (${filteredItems.length})`}
            </button>
            <button type="button" className="ghost sm" onClick={() => setSelectedIds(new Set())}>清空选择</button>
          </div>
          <div className="mx-batch-actions">
            <button type="button" className="ghost sm" onClick={handleBatchGroup}><Icon name="folder" />设矩阵组</button>
            <button type="button" className="ghost sm" onClick={handleBatchRole}><Icon name="shield" />设职能角色</button>
            <button type="button" className="ghost sm" onClick={handleBatchTags}><Icon name="hash" />打标签</button>
            <button
              type="button"
              className="ghost sm"
              onClick={() => runBatchApi(
                { action: "assign_proxies", overwrite_existing_proxy: false },
                r => `已为 ${r.assigned} 个无代理账号分配池节点${r.shared_assigned ? `（含复用 ${r.shared_assigned} 个）` : ""}${r.unassigned ? `，未分配 ${r.unassigned} 个` : ""}`
              )}
            >
              <Icon name="globe" />自动配代理
            </button>
            <button
              type="button"
              className="ghost sm"
              onClick={async () => {
                const ok = await window.uiConfirm?.({
                  title: `批量切换为本机直连（已选 ${selectedIds.size} 个账号）`,
                  message: "清除所选账号代理后将改走本机直连（不拦截任务，但暴露真实 IP，多账号同平台或海外平台存在关联风控风险）。确认清除？",
                  okText: "清除代理改直连",
                });
                if (!ok) return;
                await runBatchApi({ action: "clear_proxy" }, r => `已清除 ${r.updated} 个账号代理（当前改走本机直连）`);
              }}
            >
              <Icon name="x" />清除代理(直连)
            </button>
            <button type="button" className="ghost sm" onClick={handleBatchRuntime}><Icon name="settings" />切内核</button>
            <button type="button" className="ghost sm" disabled={batchRunning} onClick={() => handleBatchSequentialCheck("proxy")}>
              <Icon name="network" />批量测代理
            </button>
            <button type="button" className="ghost sm" disabled={batchRunning} onClick={() => handleBatchSequentialCheck("profile")}>
              <Icon name="refresh" />批量刷资料
            </button>
            <button
              type="button"
              className="sm"
              onClick={() => jumpGroupPublish(pfScopedItems.filter(a => selectedIds.has(a.id)))}
            >
              <Icon name="send" />{ctx.globalMode ? "去多号群发" : "同平台群发"}
            </button>
            <button
              type="button"
              className="ghost sm danger"
              disabled={batchRunning}
              onClick={handleBatchDelete}
            >
              <Icon name="trash" />批量删除
            </button>
          </div>
        </div>
      )}

      {/* Cross-Platform Matrix Group View */}
      {viewMode === "groups" && (
        <div className="mx-groups-stack">
          {loading && !payload.items.length ? (
            <div className="mx-empty-box"><span>{ctx.globalMode ? "正在读取多平台账号矩阵…" : `正在读取 ${loginPfMeta.name} 账号列表…`}</span></div>
          ) : filteredItems.length === 0 && pfScopedItems.length === 0 ? (
            <div className="mx-empty-box">
              <Icon name="card" />
              <b>{ctx.globalMode ? "尚未接入任何平台账号" : `尚未接入任何 ${loginPfMeta.name} 账号`}</b>
              <span>
                {ctx.globalMode
                  ? "在上方选择目标平台点击「扫码 / 网页登录」，建议将跨平台同一人设的账号归入同一矩阵组。"
                  : `点击上方「${loginPfMeta.name}扫码 / 网页登录」${loginPfMeta.hasCookie ? "或「Cookie / Token 导入」" : ""}即可接入账号。`}
              </span>
            </div>
          ) : (
            groupedBuckets.map(bucket => {
              const gKey = bucket.meta.name || "__ungrouped__";
              const collapsed = collapsedGroups.has(gKey);
              const colorDot = GROUP_COLOR_META[bucket.meta.color]?.dot || "#3b82f6";
              const followersSum = bucket.accounts.reduce((s, a) => s + (a.follower_count || 0), 0);
              const healthyCount = bucket.accounts.filter(a => a.health_state === "healthy" && !loginIssue(a)).length;
              const allGroupChecked = bucket.accounts.length > 0 && bucket.accounts.every(a => selectedIds.has(a.id));

              return (
                <section key={gKey} className="mx-group-card">
                  <header className="mx-group-head">
                    <div
                      className="mx-group-title"
                      onClick={() => setCollapsedGroups(prev => {
                        const next = new Set(prev);
                        if (next.has(gKey)) next.delete(gKey); else next.add(gKey);
                        return next;
                      })}
                      role="button"
                      tabIndex={0}
                    >
                      <span className="mx-group-dot" style={{ background: colorDot }} />
                      <h3>{bucket.meta.label || bucket.meta.name}</h3>
                      <span className="mx-group-badge">{bucket.accounts.length} 个账号</span>
                      <span className="mut" style={{ fontSize: "12px" }}>
                        {healthyCount}/{bucket.accounts.length} 健康 · 共 {fmtCount(followersSum)} 粉丝
                      </span>
                      {bucket.meta.description && <span className="mx-group-desc">· {bucket.meta.description}</span>}
                    </div>
                    <div className="mx-group-actions">
                      {bucket.accounts.length > 0 && (
                        <>
                          <button type="button" className="ghost sm" onClick={() => toggleGroupSelection(bucket.accounts)}>
                            {allGroupChecked ? "取消本组" : "全选本组"}
                          </button>
                          <button type="button" className="ghost sm" onClick={() => jumpGroupPublish(bucket.accounts)}>
                            <Icon name="send" />本组群发
                          </button>
                        </>
                      )}
                      {!bucket.isUngrouped && (
                        <button
                          type="button"
                          className="ghost sm"
                          onClick={() => setGroupModal({
                            mode: "edit",
                            originalName: bucket.meta.name,
                            name: bucket.meta.name,
                            color: bucket.meta.color || "blue",
                            description: bucket.meta.description || "",
                            preferred_country: bucket.meta.preferred_country || "",
                          })}
                        >
                          <Icon name="edit" />设置
                        </button>
                      )}
                    </div>
                  </header>

                  {!collapsed && (
                    bucket.accounts.length > 0 ? (
                      <div className="mx-acc-cards">
                        {bucket.accounts.map(acc => {
                          const pf = PF_MAP[acc.platform] || { short: acc.platform, name: acc.platform, color: "#64748b" };
                          const hb = accountBadge(acc, healthFilter);
                          const role = ROLE_META[acc.account_role] || ROLE_META.hybrid;
                          const checked = selectedIds.has(acc.id);
                          const menuOpenHere = contextMenu?.acc?.id === acc.id;
                          return (
                            <div
                              key={acc.id}
                              className={`mx-acc-card ${checked ? "is-selected" : ""} ${menuOpenHere ? "is-context-open" : ""} health-${acc.health_state}`}
                              onContextMenu={e => openAccountMenu(acc, e, false)}
                            >
                              <div className="mx-acc-card-top">
                                <input
                                  type="checkbox"
                                  checked={checked}
                                  onChange={() => toggleOne(acc.id)}
                                  aria-label={`勾选 ${acc.display_name}`}
                                />
                                <span className="mx-mini-pf inline" style={{ "--pf-c": pf.color }}>{pf.name}</span>
                                <span className={`mx-role-tag role-${acc.account_role}`} title={role.hint}>{role.label}</span>
                                {acc.platform === "douyin" && acc.open_cli_authorized && (
                                  <span className="pill done bare" style={{ fontSize: "10.5px", padding: "1px 6px" }} title="已完成抖音官方 CLI 扫码授权">CLI</span>
                                )}
                                <span className={`mx-st-pill ${hb.cls}`} style={{ marginLeft: "auto" }} title={hb.hint || undefined}>{hb.text}</span>
                              </div>

                              <div className="mx-acc-identity">
                                {acc.avatar ? (
                                  <>
                                    <img
                                      className="avatar"
                                      src={safeThumb(acc.avatar)}
                                      alt=""
                                      referrerPolicy="no-referrer"
                                      onError={e => {
                                        e.currentTarget.style.display = "none";
                                        if (e.currentTarget.nextElementSibling) e.currentTarget.nextElementSibling.style.display = "";
                                      }}
                                    />
                                    <span className="wb-avatar-fallback" style={{ display: "none" }}>{(acc.display_name || "号").slice(0, 1)}</span>
                                  </>
                                ) : (
                                  <span className="wb-avatar-fallback">{(acc.display_name || "号").slice(0, 1)}</span>
                                )}
                                <div className="mx-acc-names">
                                    <div className="mx-acc-title-row">
                                      <b title={acc.display_name}>{acc.display_name}</b>
                                      <button
                                        type="button"
                                        className={`mx-pin-btn ${acc.pinned ? "pinned" : ""}`}
                                        onClick={() => togglePin(acc)}
                                        title={acc.pinned ? "取消置顶" : "置顶核心账号"}
                                        aria-label={acc.pinned ? "取消置顶" : "置顶核心账号"}
                                      >
                                        <Icon name="star" />
                                      </button>
                                    </div>
                                    <small>
                                      {acc.alias && acc.nickname && acc.alias !== acc.nickname ? `原名:${acc.nickname} · ` : ""}
                                      {acc.douyin_id || `#${acc.id}`}
                                    </small>
                                  </div>
                                  <AccountMenuButton acc={acc} open={menuOpenHere} onOpen={openAccountMenu} />
                                </div>

                                <div className="mx-acc-stats-line">
                                  <span>粉丝 <b>{fmtCount(acc.follower_count)}</b>{acc.fans_delta ? <em className={acc.fans_delta > 0 ? "up" : "down"}>{fmtDelta(acc.fans_delta)}</em> : null}</span>
                                  <span>作品 <b>{fmtCount(acc.aweme_count)}</b></span>
                                  {acc.unread_dm > 0 && <span className="mx-dm-chip"><Icon name="msg" />{acc.unread_dm} 未读</span>}
                                </div>

                              <div className="mx-acc-env-line">
                                {acc.browser_backend === "adspower" ? (
                                  <span title={`网络代理与硬件指纹由 AdsPower 独立环境托管（ID: ${acc.external_profile_id || "-"}）`}>
                                    <Icon name="monitor" />
                                    AdsPower · {adsProfileLabel(acc)}
                                  </span>
                                ) : (
                                  <span title={(acc.proxy_warnings && acc.proxy_warnings.length) ? acc.proxy_warnings.join("；") : (acc.proxy || "当前走本机直连")}>
                                    <Icon name="globe" />
                                    {acc.has_proxy ? (acc.exit_country || acc.fp_city || acc.proxy) : "⚠️ 本机直连"}
                                  </span>
                                )}
                                {acc.shared_proxy && (
                                  <span className="mx-mini-tag warn" title={(acc.proxy_warnings || []).join("；") || "同平台多账号正共用该代理或出口 IP，建议尽量一号一代理"}>
                                    ⚠️ 共用({acc.shared_proxy_count || 2}号)
                                  </span>
                                )}
                                {!acc.shared_proxy && acc.cross_platform_shared && (
                                  <span className="mx-mini-tag info" title={(acc.proxy_warnings || []).join("；") || "跨平台复用同一代理"}>跨平台复用</span>
                                )}
                                {acc.browser_open && <span className="mx-open-chip">窗口已开</span>}
                                {(acc.tags || []).slice(0, 2).map(t => (
                                  <span key={t} className="mx-tag-chip">#{t}</span>
                                ))}
                              </div>

                              <div className="mx-acc-card-foot">
                                <AccountPrimaryAction acc={acc} actions={actions} />
                                <button type="button" className="ghost sm" onClick={() => bridge?.openAccount?.(acc.id)}>数据/私信</button>
                                <button
                                  type="button"
                                  className="ghost sm"
                                  onClick={() => openEditMeta(acc)}
                                  title="编辑备注别名、所属矩阵组、角色与标签"
                                >
                                  归类
                                </button>
                                <button type="button" className="ghost sm" onClick={() => actions?.setProxy?.(acc.id)} title="配置独立代理">代理</button>
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    ) : (
                      <div className="mx-empty-compact">本分组当前筛选条件下暂无账号，勾选其他账号点「设矩阵组」即可移入。</div>
                    )
                  )}
                </section>
              );
            })
          )}
        </div>
      )}

      {/* High-Density Operations DataGrid */}
      {viewMode === "table" && (() => {
        const tableSlice = paginateSlice(filteredItems, tablePage, tablePageSize);
        const selectedOnPage = tableSlice.items.filter(a => selectedIds.has(a.id)).length;
        return (
        <div className="mx-dense-table-section">
        <div className="table-wrap mx-dense-table-wrap">
          <table className="mx-dense-table" aria-label="多平台账号高密度运维表">
            <thead>
              <tr>
                <th style={{ width: "38px" }}>
                  <input
                    type="checkbox"
                    checked={selectedOnPage > 0 && selectedOnPage === tableSlice.items.length}
                    ref={node => { if (node) node.indeterminate = selectedOnPage > 0 && selectedOnPage < tableSlice.items.length; }}
                    disabled={!tableSlice.items.length}
                    onChange={() => toggleGroupSelection(tableSlice.items)}
                    aria-label="全选本页账号"
                  />
                </th>
                <th>平台 / 账号身份</th>
                <th>矩阵分组 / 角色</th>
                <th>健康与风控状态</th>
                <th>代理与网络环境</th>
                <th>粉丝 / 负载 / 私信</th>
                <th style={{ textAlign: "right" }}>快捷运维</th>
              </tr>
            </thead>
            <tbody>
              {tableSlice.items.length === 0 ? (
                <tr>
                  <td colSpan={7}>
                    <div className="mx-empty-compact">没有符合当前筛选条件的账号，可点击上方「全部账号」重置筛选。</div>
                  </td>
                </tr>
              ) : (
                tableSlice.items.map(acc => {
                  const pf = PF_MAP[acc.platform] || { name: acc.platform, short: acc.platform, color: "#64748b" };
                  const hb = accountBadge(acc, healthFilter);
                  const role = ROLE_META[acc.account_role] || ROLE_META.hybrid;
                  const checked = selectedIds.has(acc.id);
                  const menuOpenHere = contextMenu?.acc?.id === acc.id;
                  return (
                    <tr
                      key={acc.id}
                      className={`${checked ? "is-selected" : ""} ${menuOpenHere ? "is-context-open" : ""}`.trim() || undefined}
                      onContextMenu={e => openAccountMenu(acc, e, false)}
                    >
                      <td>
                        <input type="checkbox" checked={checked} onChange={() => toggleOne(acc.id)} aria-label={`勾选 ${acc.display_name}`} />
                      </td>
                      <td>
                        <div className="mx-td-acc">
                          <button type="button" className={`mx-pin-btn ${acc.pinned ? "pinned" : ""}`} onClick={() => togglePin(acc)} title="置顶" aria-label="置顶"><Icon name="star" /></button>
                          <span className="mx-mini-pf inline" style={{ "--pf-c": pf.color }}>{pf.short}</span>
                          {acc.avatar ? (
                            <>
                              <img
                                className="avatar sm"
                                src={safeThumb(acc.avatar)}
                                alt=""
                                referrerPolicy="no-referrer"
                                onError={e => {
                                  e.currentTarget.style.display = "none";
                                  if (e.currentTarget.nextElementSibling) e.currentTarget.nextElementSibling.style.display = "";
                                }}
                              />
                              <span className="wb-avatar-fallback sm" style={{ display: "none" }}>{(acc.display_name || "号").slice(0, 1)}</span>
                            </>
                          ) : (
                            <span className="wb-avatar-fallback sm">{(acc.display_name || "号").slice(0, 1)}</span>
                          )}
                          <div>
                            <div className="mx-td-name">
                              <b>{acc.display_name}</b>
                              {acc.alias && acc.nickname && acc.alias !== acc.nickname && <span className="mut">({acc.nickname})</span>}
                            </div>
                            <div className="mut" style={{ fontSize: "11.5px" }}>{acc.douyin_id || acc.sec_uid?.slice(0, 16) || `ID #${acc.id}`}</div>
                          </div>
                        </div>
                      </td>
                      <td>
                        <div className="mx-td-meta">
                          {acc.group_name ? <span className="mx-grp-chip"><Icon name="folder" />{acc.group_name}</span> : <span className="mut">未分组</span>}
                          <span className={`mx-role-tag role-${acc.account_role}`}>{role.label}</span>
                          {(acc.tags || []).map(t => <span key={t} className="mx-tag-chip">#{t}</span>)}
                        </div>
                      </td>
                      <td>
                        <span className={`mx-st-pill ${hb.cls}`} title={hb.hint || undefined}>{hb.text}</span>
                        {acc.risk_level > 0 && <span className="mx-mini-tag warn" style={{ marginLeft: "4px" }}>L{acc.risk_level}</span>}
                        {acc.risk_reason
                          ? <div className="mut mx-clamp-2" style={{ fontSize: "11px", marginTop: "3px", maxWidth: "220px" }} title={formatRiskReasonLabel(acc.risk_reason)}>{formatRiskReasonLabel(acc.risk_reason)}</div>
                          : hb.hint
                            ? <div className="mut mx-clamp-2" style={{ fontSize: "11px", marginTop: "3px", maxWidth: "240px" }} title={hb.hint}>{hb.hint}</div>
                            : null}
                      </td>
                      <td>
                        {acc.browser_backend === "adspower" ? (
                          <div title={`网络与指纹由 AdsPower 环境托管（ID: ${acc.external_profile_id || "-"}）`}>
                            <span className="mx-mini-tag info">AdsPower 托管</span>
                            <div className="mut" style={{ fontSize: "11px", marginTop: "2px" }}>
                              {adsProfileLabel(acc)}
                            </div>
                          </div>
                        ) : acc.has_proxy ? (
                          <div title={(acc.proxy_warnings || []).join("；")}>
                            <code style={{ fontSize: "11.5px" }}>{acc.proxy}</code>
                            <div className="mut" style={{ fontSize: "11px", display: "flex", alignItems: "center", gap: "4px", flexWrap: "wrap" }}>
                              <span>{acc.proxy_status}{acc.exit_ip ? ` · ${acc.exit_ip}` : ""}</span>
                              {acc.shared_proxy && <span className="mx-mini-tag warn">⚠️ 共用({acc.shared_proxy_count || 2}号)</span>}
                              {!acc.shared_proxy && acc.cross_platform_shared && <span className="mx-mini-tag info">跨平台复用</span>}
                              {!acc.ip_matches_exit && <span className="mx-mini-tag warn">出口漂移</span>}
                            </div>
                          </div>
                        ) : (
                          <div title={(acc.proxy_warnings || []).join("；") || "当前走本机直连（不拦截任务，多号或海外平台建议配置代理）"}>
                            <span className="mx-mini-tag warn">⚠️ 本机直连</span>
                          </div>
                        )}
                      </td>
                      <td>
                        <div style={{ fontSize: "12.5px" }}>
                          <b>{fmtCount(acc.follower_count)}</b> 粉
                          {acc.fans_delta ? <em className={`mx-delta ${acc.fans_delta > 0 ? "up" : "down"}`}>{fmtDelta(acc.fans_delta)}</em> : null}
                          <span className="mut"> · {acc.monitor_count} 监控</span>
                        </div>
                        <div className="mut" style={{ fontSize: "11px", display: "flex", alignItems: "center", gap: "6px", flexWrap: "wrap" }}>
                          <span>队列 {acc.tasks?.running || 0} 运行 / {acc.tasks?.pending || 0} 排队</span>
                          {acc.unread_dm > 0 && <span className="mx-dm-chip"><Icon name="msg" />{acc.unread_dm}</span>}
                        </div>
                      </td>
                      <td className="acttd">
                        <div className="mx-account-quick">
                          <AccountPrimaryAction acc={acc} actions={actions} />
                          <AccountMenuButton acc={acc} open={menuOpenHere} onOpen={openAccountMenu} />
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
        <RichPager
          page={tableSlice.page}
          pages={tableSlice.pages}
          total={tableSlice.total}
          pageSize={tableSlice.pageSize}
          pageSizes={[10, 15, 30, 50]}
          unitLabel="个账号"
          ariaLabel="账号高密度表格分页"
          onPage={setTablePage}
          onPageSize={sz => { setTablePageSize(sz); setTablePage(1); }}
        />
        </div>
        );
      })()}

      {/* Live Browser Session Grid Wall */}
      {viewMode === "browsers" && (
        <div>
          <div className="mx-browser-wall-head">
            <span className="mut">
              实时显示全部独立 Profile 浏览器状态：<b>{openCount}</b> 个手动窗口开启中。手动窗口开启时后台自动采集会自动礼让暂停，关窗自动持久化最新 Cookie。
            </span>
            {openCount > 0 && (
              <button
                type="button"
                className="ghost sm danger"
                onClick={async () => {
                  const openIds = pfScopedItems.filter(a => a.browser_open).map(a => a.id);
                  if (!openIds.length) return;
                  await matrixApi("/api/matrix/accounts/batch", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ account_ids: openIds, action: "close_browsers" }),
                  });
                  matrixToast(`已安全关闭并保存 ${openIds.length} 个浏览器会话`, "ok");
                  load();
                }}
              >
                <Icon name="x" />一键回收全部已开窗口 ({openCount})
              </button>
            )}
          </div>
          <div className="mx-browser-grid">
            {filteredItems.map(acc => {
              const pf = PF_MAP[acc.platform] || { name: acc.platform, color: "#64748b" };
              const state = acc.browser_open ? "open" : acc.worker_running ? "worker" : "idle";
              const menuOpenHere = contextMenu?.acc?.id === acc.id;
              return (
                <div
                  key={acc.id}
                  className={`mx-bcard state-${state} ${menuOpenHere ? "is-context-open" : ""}`.trim()}
                  onContextMenu={e => openAccountMenu(acc, e, false)}
                >
                  <div className="mx-bcard-head">
                    <span className="mx-mini-pf inline" style={{ "--pf-c": pf.color }}>{pf.name}</span>
                    <span className={`mx-st-pill ${state === "open" ? "ok" : state === "worker" ? "info" : "muted"}`}>
                      <span className="mx-st-dot" />
                      {state === "open" ? "窗口已打开" : state === "worker" ? "后台执行中" : "空闲待命"}
                    </span>
                  </div>
                  <div className="mx-bcard-main">
                    <b>{acc.display_name}</b>
                    <small>{acc.group_name ? `${acc.group_name} · ` : ""}{acc.browser_backend === "adspower" ? `AdsPower · ${adsProfileLabel(acc)}` : (acc.has_proxy ? acc.proxy : "本机网络")}</small>
                  </div>
                  <div className="mx-bcard-actions">
                    <button type="button" className="ghost sm" onClick={() => actions?.openBrowser?.(acc.id)}>
                      <Icon name="external" />{acc.browser_open ? "前置 / 重开窗口" : "唤起独立浏览器"}
                    </button>
                    {acc.browser_open && (
                      <button
                        type="button"
                        className="ghost sm"
                        onClick={() => closeSingleBrowser(acc)}
                      >
                        关闭
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Single Account Matrix Meta Editor */}
      {editingMeta && (
        <div className="mx-modal-backdrop" onClick={e => { if (e.target === e.currentTarget) setEditingMeta(null); }}>
          <form className="mx-modal-card" onSubmit={saveAccountMetaModal}>
            <div className="mx-modal-head">
              <h3>账号矩阵归类与角色设置</h3>
              <button type="button" className="ghost wb-icon-button" onClick={() => setEditingMeta(null)} aria-label="关闭"><Icon name="x" /></button>
            </div>
            <p className="mut" style={{ margin: "-4px 0 12px", fontSize: "12.5px" }}>
              平台：{PF_MAP[editingMeta.platform]?.name} · 原始昵称：{editingMeta.nickname || `#${editingMeta.id}`}
            </p>
            <div className="stack">
              <div>
                <label className="field">内部备注别名（优先展示，便于在几十个号里一眼识别）</label>
                <input
                  value={editingMeta.alias}
                  onChange={e => setEditingMeta({ ...editingMeta, alias: e.target.value })}
                  placeholder="例如：美妆主号-小雅-抖音01"
                  maxLength={60}
                  autoFocus
                />
              </div>
              <div className="form-grid">
                <div className="form-field">
                  <label>所属跨平台矩阵组</label>
                  <input
                    list="mx-group-datalist"
                    value={editingMeta.group_name}
                    onChange={e => setEditingMeta({ ...editingMeta, group_name: e.target.value })}
                    placeholder="选择已有或输入新组名"
                    maxLength={40}
                  />
                  <datalist id="mx-group-datalist">
                    {payload.groups.map(g => <option key={g.name} value={g.name} />)}
                  </datalist>
                </div>
                <div className="form-field">
                  <label>账号职能角色</label>
                  <SelectBox
                    full
                    value={editingMeta.account_role}
                    onChange={val => setEditingMeta({ ...editingMeta, account_role: val })}
                    ariaLabel="账号职能角色"
                    options={[
                      { value: "publish", label: "创作主号（核心发布/私信）", icon: "film" },
                      { value: "crawler", label: "采集小号（监控/批量抓取）", icon: "target" },
                      { value: "hybrid", label: "综合通用", icon: "refresh" },
                    ]}
                  />
                </div>
              </div>
              <div>
                <label className="field">多维标签（逗号分隔）</label>
                <input
                  value={editingMeta.tagsText}
                  onChange={e => setEditingMeta({ ...editingMeta, tagsText: e.target.value })}
                  placeholder="例如：主力变现, 日更, 广东IP"
                />
              </div>
              <label className="check-row">
                <input
                  type="checkbox"
                  checked={editingMeta.pinned}
                  onChange={e => setEditingMeta({ ...editingMeta, pinned: e.target.checked })}
                />
                <span>置顶此账号（在矩阵列表与数据大盘中优先排在最前）</span>
              </label>
            </div>
            <div className="mx-modal-foot">
              <button type="button" className="ghost" onClick={() => setEditingMeta(null)}>取消</button>
              <button type="submit"><Icon name="check" />保存设置</button>
            </div>
          </form>
        </div>
      )}

      {/* Create / Edit Matrix Group */}
      {groupModal && (
        <div className="mx-modal-backdrop" onClick={e => { if (e.target === e.currentTarget) setGroupModal(null); }}>
          <form className="mx-modal-card" onSubmit={saveGroupModal}>
            <div className="mx-modal-head">
              <h3>{groupModal.mode === "edit" ? `编辑矩阵组「${groupModal.originalName}」` : "新建跨平台矩阵分组"}</h3>
              <button type="button" className="ghost wb-icon-button" onClick={() => setGroupModal(null)} aria-label="关闭"><Icon name="x" /></button>
            </div>
            <div className="stack">
              <div>
                <label className="field">分组名称（如同一 IP 人设、业务线或采集号池）</label>
                <input
                  required
                  value={groupModal.name}
                  onChange={e => setGroupModal({ ...groupModal, name: e.target.value })}
                  placeholder="例如：户外穿搭-主IP组"
                  maxLength={40}
                  autoFocus
                />
              </div>
              <div className="form-grid">
                <div className="form-field">
                  <label>视觉色标</label>
                  <SelectBox
                    full
                    value={groupModal.color}
                    onChange={val => setGroupModal({ ...groupModal, color: val })}
                    ariaLabel="视觉色标"
                    options={Object.entries(GROUP_COLOR_META).map(([k, v]) => ({
                      value: k,
                      label: v.label,
                      dot: v.dot,
                    }))}
                  />
                </div>
                <div className="form-field">
                  <label>期望代理地区代码（可选）</label>
                  <input
                    value={groupModal.preferred_country}
                    onChange={e => setGroupModal({ ...groupModal, preferred_country: e.target.value })}
                    placeholder="如 CN / US / JP"
                    maxLength={8}
                  />
                </div>
              </div>
              <div>
                <label className="field">运营备注 / 人设说明（可选）</label>
                <input
                  value={groupModal.description}
                  onChange={e => setGroupModal({ ...groupModal, description: e.target.value })}
                  placeholder="例如：负责抖音+小红书+视频号同步日更"
                  maxLength={160}
                />
              </div>
            </div>
            <div className="mx-modal-foot">
              {groupModal.mode === "edit" && (
                <button type="button" className="ghost danger" style={{ marginRight: "auto" }} onClick={() => deleteGroup(groupModal.originalName)}>
                  解散此分组
                </button>
              )}
              <button type="button" className="ghost" onClick={() => setGroupModal(null)}>取消</button>
              <button type="submit"><Icon name="check" />保存分组</button>
            </div>
          </form>
        </div>
      )}
      {/* YouTube Brand / Personal Channel Switcher */}
      {ytChannelModal && (() => {
        const pickedIdx = ytChannelModal.items.findIndex((ch, idx) => ytChannelKey(ch, idx) === ytChannelModal.selectedKey);
        const pickedChannel = pickedIdx >= 0 ? ytChannelModal.items[pickedIdx] : null;
        const canSubmit = !ytChannelModal.loading && !ytChannelModal.switching && !!pickedChannel;
        return (
          <div
            className="mx-modal-backdrop"
            onClick={e => { if (e.target === e.currentTarget) closeYtChannelModal(); }}
          >
            <form
              className="mx-modal-card mx-yt-channel-modal"
              role="dialog"
              aria-modal="true"
              aria-labelledby="mx-yt-ch-title"
              onSubmit={confirmYtChannelSwitch}
            >
              <div className="mx-modal-head">
                <h3 id="mx-yt-ch-title">切换 YouTube 频道</h3>
                <button
                  type="button"
                  className="ghost wb-icon-button"
                  disabled={ytChannelModal.switching}
                  onClick={closeYtChannelModal}
                  aria-label="关闭"
                >
                  <Icon name="x" />
                </button>
              </div>

              <div className="mx-yt-channel-sub">
                <div className="mx-yt-channel-acc-info">
                  <b>{ytChannelModal.acc.display_name || ytChannelModal.acc.nickname || `账号 #${ytChannelModal.acc.id}`}</b>
                  <span>{ytChannelModal.acc.douyin_id || ytChannelModal.acc.sec_uid || `#${ytChannelModal.acc.id}`}</span>
                </div>
                <button
                  type="button"
                  className="ghost sm"
                  disabled={ytChannelModal.loading || ytChannelModal.switching}
                  onClick={() => loadYtChannels(ytChannelModal.acc, { forceBrowser: false })}
                >
                  <Icon name="refresh" />重新读取
                </button>
              </div>

              {ytChannelModal.error && (
                <div className="mx-yt-channel-err" role="alert">
                  <Icon name="alert" />
                  <span>{ytChannelModal.error}</span>
                  {!ytChannelModal.items.length && !ytChannelModal.loading && (
                    <button
                      type="button"
                      className="ghost sm"
                      disabled={ytChannelModal.switching}
                      onClick={() => loadYtChannels(ytChannelModal.acc, { forceBrowser: true })}
                    >
                      用浏览器读取
                    </button>
                  )}
                </div>
              )}

              {ytChannelModal.loading && !ytChannelModal.items.length ? (
                <div className="mx-yt-channel-state" role="status">
                  <span className="spin" aria-hidden="true" />
                  <span>正在读取该 Google 账号下的个人频道与品牌频道…</span>
                </div>
              ) : ytChannelModal.items.length > 0 ? (
                <div className="mx-yt-channel-list" role="radiogroup" aria-label="可切换的 YouTube 频道列表">
                  {ytChannelModal.items.map((ch, idx) => {
                    const key = ytChannelKey(ch, idx);
                    const isPicked = key === ytChannelModal.selectedKey;
                    const isBrand = typeof ch.is_brand === "boolean" ? ch.is_brand : Boolean(ch.page_id);
                    const subMeta = [
                      ch.handle || ch.channel_id || (isBrand ? "品牌频道" : "个人频道"),
                      ch.subscribers_text || (ch.subscribers_count ? `${fmtCount(ch.subscribers_count)} 位订阅者` : ""),
                    ].filter(Boolean).join(" · ");
                    return (
                      <button
                        key={key}
                        type="button"
                        role="radio"
                        aria-checked={isPicked}
                        disabled={ytChannelModal.switching}
                        className={`mx-yt-channel-row ${isPicked ? "is-picked" : ""} ${ch.is_selected ? "is-active" : ""}`}
                        onClick={() => setYtChannelModal(prev => (prev ? { ...prev, selectedKey: key, error: "" } : prev))}
                      >
                        {ch.avatar ? (
                          <img
                            className="mx-yt-channel-av"
                            src={safeThumb(ch.avatar)}
                            alt=""
                            referrerPolicy="no-referrer"
                          />
                        ) : (
                          <span className="wb-avatar-fallback mx-yt-channel-av" aria-hidden="true">
                            {(ch.name || "Y").slice(0, 1)}
                          </span>
                        )}
                        <span className="mx-yt-channel-body">
                          <span className="mx-yt-channel-title-line">
                            <b>{ch.name || ch.handle || "未命名频道"}</b>
                            <span className={`mx-yt-kind-pill ${isBrand ? "brand" : "personal"}`}>
                              {isBrand ? "品牌频道" : "个人频道"}
                            </span>
                            {ch.is_selected && <span className="mx-yt-kind-pill active">当前活动</span>}
                          </span>
                          <span className="mx-yt-channel-meta">{subMeta}</span>
                        </span>
                        <span className={`mx-yt-radio ${isPicked ? "checked" : ""}`} aria-hidden="true">
                          {isPicked && <Icon name="check" />}
                        </span>
                      </button>
                    );
                  })}
                </div>
              ) : (
                <div className="mx-yt-channel-state">
                  <Icon name="user" />
                  <span>未读取到可切换的频道列表，可尝试点击「用浏览器读取」或在独立浏览器确认登录状态。</span>
                  <button
                    type="button"
                    className="ghost sm"
                    disabled={ytChannelModal.loading || ytChannelModal.switching}
                    onClick={() => loadYtChannels(ytChannelModal.acc, { forceBrowser: true })}
                  >
                    用浏览器读取
                  </button>
                </div>
              )}

              <div className="mx-modal-foot mx-yt-channel-foot">
                <span className="mx-yt-channel-hint">
                  {ytChannelModal.switching
                    ? "正在独立浏览器切换频道并同步登录态与资料…"
                    : "切换后会持久化新频道登录态，协议采集与刷新资料自动生效"}
                </span>
                <div className="mx-yt-channel-foot-acts">
                  <button
                    type="button"
                    className="ghost"
                    disabled={ytChannelModal.switching}
                    onClick={closeYtChannelModal}
                  >
                    取消
                  </button>
                  <button type="submit" disabled={!canSubmit}>
                    {ytChannelModal.switching
                      ? <><span className="spin" aria-hidden="true" /><span>切换中…</span></>
                      : <><Icon name="check" /><span>{pickedChannel?.is_selected ? "同步当前频道" : "切换为该频道"}</span></>}
                  </button>
                </div>
              </div>
            </form>
          </div>
        );
      })()}

      {contextMenu && (
        <AccountContextMenu
          menu={contextMenu}
          items={contextMenuItems}
          onClose={closeContextMenu}
        />
      )}
    </div>
  );
}
