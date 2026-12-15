import React, { useState, useEffect, useLayoutEffect, useCallback, useMemo, useRef } from "react";
import { Icon, Sheet, SelectBox, RichPager, paginateSlice } from "../ui/primitives";
import { selectionMarker, reveal } from "../ui/motion";
import {
  PLATFORMS,
  PF_MAP,
  ROLE_META,
  matrixApi,
  matrixToast,
  fmtCount,
  fmtShortTime,
  safeThumb,
} from "./constants";

const DL_STATUS_META = {
  skipped: { label: "仅元数据", tone: "muted" },
  pending: { label: "排队下载", tone: "warn" },
  downloading: { label: "下载中", tone: "info" },
  done: { label: "已下载", tone: "ok" },
  failed: { label: "下载失败", tone: "err" },
};

const RISK_TONE = {
  low: "ok",
  medium: "info",
  high: "warn",
  critical: "err",
};

const INTERVAL_PRESETS = [
  { sec: 1800, label: "30 分钟" },
  { sec: 2700, label: "45 分钟" },
  { sec: 3600, label: "1 小时" },
  { sec: 5400, label: "1.5 小时" },
  { sec: 7200, label: "2 小时" },
  { sec: 10800, label: "3 小时" },
  { sec: 14400, label: "4 小时" },
  { sec: 21600, label: "6 小时" },
  { sec: 43200, label: "12 小时" },
  { sec: 86400, label: "24 小时" },
];

const SORT_OPTIONS = [
  { value: "last_seen_desc", label: "最近采集" },
  { value: "first_seen_desc", label: "首次发现" },
  { value: "accounts_desc", label: "多账号共现最多" },
  { value: "like_desc", label: "点赞最高" },
  { value: "collect_desc", label: "收藏最高" },
  { value: "comment_desc", label: "评论最高" },
  { value: "publish_desc", label: "最新发布" },
];

const WORK_PRESETS = [
  { value: "", label: "全部作品" },
  { value: "fresh_72h", label: "72h 新发" },
  { value: "high_collect", label: "高收藏干货" },
  { value: "high_discuss", label: "高评论热议" },
  { value: "multi_account", label: "多号共现" },
];

const INSIGHT_DAYS = [
  { value: 0, label: "全部时间" },
  { value: 1, label: "近 24h" },
  { value: 3, label: "近 3 天" },
  { value: 7, label: "近 7 天" },
  { value: 30, label: "近 30 天" },
];

const TOPIC_SORT_OPTIONS = [
  { value: "score", label: "综合效率分" },
  { value: "avg_likes", label: "平均点赞最高" },
  { value: "work_count", label: "出现频次最多" },
  { value: "collect_ratio", label: "收藏转化最高" },
  { value: "cooccur", label: "多号共现最多" },
];

const SUB_TAB_ORDER = ["works", "insights", "tasks"];

function fmtRatioPct(ratio) {
  const r = Number(ratio || 0);
  if (!r || r <= 0) return "—";
  return `${(r * 100).toFixed(1)}%`;
}

const QUALITY_OPTIONS = [
  { value: "highest", label: "最高画质" },
  { value: "1080", label: "1080P" },
  { value: "720", label: "720P" },
  { value: "lowest", label: "省流低画质" },
];

function fmtDuration(sec) {
  const s = Number(sec || 0);
  if (!s || s <= 0) return "";
  const m = Math.floor(s / 60);
  const r = Math.floor(s % 60);
  return `${m}:${String(r).padStart(2, "0")}`;
}

function fmtIntervalShort(sec) {
  const s = Number(sec || 0);
  if (!s) return "—";
  if (s < 3600) return `${Math.round(s / 60)} 分钟`;
  const h = s / 3600;
  return Number.isInteger(h) ? `${h} 小时` : `${h.toFixed(1)} 小时`;
}

function fmtOptMetric(val) {
  if (val === null || val === undefined) return "—";
  return fmtCount(val);
}

async function triggerExcelExport(url, fallbackName) {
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
    matrixToast(`已导出 ${filename}`, "ok");
  } catch (err) {
    matrixToast(err.message || "导出失败", "err");
  }
}

export function FeedCollectionsCenter({ ctx }) {
  const isActive = ctx?.tab === "feed-collections";
  const globalMode = Boolean(ctx?.globalMode);
  const activePf = globalMode ? "" : String(ctx?.platform || "douyin");

  const [subTab, setSubTab] = useState("works"); // works | insights | tasks
  const [viewMode, setViewMode] = useState("grid"); // grid | list
  const [caps, setCaps] = useState(null);
  const [summary, setSummary] = useState(null);
  const [tasks, setTasks] = useState([]);
  const [accounts, setAccounts] = useState([]);
  const [worksData, setWorksData] = useState({ items: [], total: 0, page: 1, pages: 1, page_size: 24 });
  const [loading, setLoading] = useState(false);
  const [runningTaskIds, setRunningTaskIds] = useState(() => new Set());
  const [trackingWorkIds, setTrackingWorkIds] = useState(() => new Set());

  // Insights state (zero-risk local analytics)
  const [insights, setInsights] = useState(null);
  const [insightsLoading, setInsightsLoading] = useState(false);
  const [insightDays, setInsightDays] = useState(0);
  const [insightGroup, setInsightGroup] = useState("");
  const [insightAccountId, setInsightAccountId] = useState("");
  const [topicKind, setTopicKind] = useState("hashtag"); // hashtag | all | keyword
  const [topicSort, setTopicSort] = useState("score");
  const [topicsExpanded, setTopicsExpanded] = useState(false);
  const [breakoutFilter, setBreakoutFilter] = useState("all"); // all | fresh_72h | high_collect | high_discuss

  // Filters
  const [filterPf, setFilterPf] = useState("");
  const [filterAccountId, setFilterAccountId] = useState("");
  const [filterGroup, setFilterGroup] = useState("");
  const [filterPreset, setFilterPreset] = useState("");
  const [filterMediaType, setFilterMediaType] = useState("");
  const [filterDlStatus, setFilterDlStatus] = useState("");
  const [filterMinAccounts, setFilterMinAccounts] = useState(0);
  const [filterMinLikes, setFilterMinLikes] = useState("");
  const [filterQuery, setFilterQuery] = useState("");
  const [sortBy, setSortBy] = useState("last_seen_desc");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(24);
  const [taskPage, setTaskPage] = useState(1);
  const [taskPageSize, setTaskPageSize] = useState(12);

  // Selection
  const [selectedIds, setSelectedIds] = useState(() => new Set());

  // Drawers & Modals
  const [editorOpen, setEditorOpen] = useState(false);
  const [editingTask, setEditingTask] = useState(null);
  const [formState, setFormState] = useState({
    platform: "douyin",
    account_id: "",
    name: "",
    feed_channel: "recommend",
    schedule_mode: "manual",
    enabled: true,
    interval_seconds: 7200,
    max_items_per_run: 20,
    download_dir: "",
    video_quality: "highest",
  });
  const [savingTask, setSavingTask] = useState(false);
  const [openingBrowserTaskId, setOpeningBrowserTaskId] = useState(null);

  const [discDrawerWork, setDiscDrawerWork] = useState(null);
  const [discRecords, setDiscRecords] = useState([]);
  const [discMeta, setDiscMeta] = useState({ page: 1, page_size: 20, total: 0, pages: 1 });
  const [discLoading, setDiscLoading] = useState(false);

  const [previewMedia, setPreviewMedia] = useState(null);

  const segRef = useRef(null);
  const panelRef = useRef(null);
  const prevSubTab = useRef(subTab);
  const watchedRunsRef = useRef(new Set());

  const effectivePf = globalMode ? filterPf : activePf;

  const specByPlatform = useMemo(() => {
    const map = {};
    for (const item of caps?.platforms || []) {
      map[item.platform] = item;
    }
    return map;
  }, [caps]);

  const pickSafeInterval = (spec) => {
    const floor = Number(spec?.min_interval_seconds || 1800);
    const pref = Math.max(floor, Number(spec?.default_interval_seconds || 7200));
    const hit = INTERVAL_PRESETS.find(p => p.sec >= pref);
    return hit ? hit.sec : INTERVAL_PRESETS[INTERVAL_PRESETS.length - 1].sec;
  };

  const buildWorksQueryParams = useCallback((overridePage, overrideSize) => {
    const p = new URLSearchParams();
    if (effectivePf) p.set("platform", effectivePf);
    if (filterAccountId !== "") p.set("account_id", String(filterAccountId));
    if (filterGroup) p.set("group_name", filterGroup);
    if (filterPreset) p.set("preset", filterPreset);
    if (filterMediaType) p.set("media_type", filterMediaType);
    if (filterDlStatus) p.set("download_status", filterDlStatus);
    if (Number(filterMinAccounts) >= 2) p.set("min_accounts", String(filterMinAccounts));
    const ml = Number(filterMinLikes || 0);
    if (ml > 0) p.set("min_likes", String(ml));
    if (filterQuery.trim()) p.set("q", filterQuery.trim());
    if (sortBy) p.set("sort", sortBy);
    p.set("page", String(overridePage || page));
    p.set("page_size", String(overrideSize || pageSize));
    return p;
  }, [effectivePf, filterAccountId, filterGroup, filterPreset, filterMediaType, filterDlStatus, filterMinAccounts, filterMinLikes, filterQuery, sortBy, page, pageSize]);

  const refreshInsights = useCallback(async () => {
    setInsightsLoading(true);
    try {
      const p = new URLSearchParams();
      if (activePf) p.set("platform", activePf);
      if (insightDays > 0) p.set("days", String(insightDays));
      if (insightGroup) p.set("group_name", insightGroup);
      if (insightAccountId !== "") p.set("account_id", String(insightAccountId));
      if (topicSort) p.set("sort_topics", topicSort);
      const data = await matrixApi(`/api/feed-works/insights?${p.toString()}`);
      setInsights(data || null);
    } catch (err) {
      if (isActive && subTab === "insights") {
        matrixToast(err.message || "加载选题洞察失败", "err");
      }
    } finally {
      setInsightsLoading(false);
    }
  }, [activePf, insightDays, insightGroup, insightAccountId, topicSort, isActive, subTab]);

  const refreshMeta = useCallback(async () => {
    try {
      const pfQuery = activePf ? `?platform=${encodeURIComponent(activePf)}` : "";
      const [capRes, sumRes, taskRes, accRes] = await Promise.all([
        matrixApi("/api/feed-tasks/capabilities"),
        matrixApi(`/api/feed-tasks/summary${pfQuery}`),
        matrixApi(`/api/feed-tasks${pfQuery}`),
        matrixApi("/api/accounts"),
      ]);
      setCaps(capRes || null);
      setSummary(sumRes || null);
      setTasks(Array.isArray(taskRes) ? taskRes : []);
      setAccounts(Array.isArray(accRes) ? accRes : []);
      const badge = document.getElementById("tb-feed");
      if (badge && sumRes) {
        badge.textContent = String(sumRes.task_active || sumRes.task_total || 0);
      }
    } catch (err) {
      if (isActive) matrixToast(err.message || "加载推荐流状态失败", "err");
    }
  }, [activePf, isActive]);

  const refreshWorks = useCallback(async (overridePage) => {
    setLoading(true);
    try {
      const params = buildWorksQueryParams(overridePage);
      const data = await matrixApi(`/api/feed-works?${params.toString()}`);
      setWorksData(data || { items: [], total: 0, page: 1, pages: 1, page_size: 24 });
    } catch (err) {
      if (isActive) matrixToast(err.message || "加载推荐流结果失败", "err");
    } finally {
      setLoading(false);
    }
  }, [buildWorksQueryParams, isActive]);

  const refreshAll = useCallback(async () => {
    const jobs = [refreshMeta(), refreshWorks()];
    if (subTab === "insights") jobs.push(refreshInsights());
    await Promise.all(jobs);
  }, [refreshMeta, refreshWorks, refreshInsights, subTab]);

  // Reset scoped filters when top platform bar switches
  useEffect(() => {
    setFilterPf("");
    setFilterAccountId("");
    setInsightAccountId("");
    setPage(1);
    setTaskPage(1);
  }, [activePf, globalMode]);

  // Coalesced meta load when tab is active or platform scope changes
  useEffect(() => {
    if (!isActive) return;
    const t = setTimeout(() => {
      refreshMeta();
    }, 45);
    return () => clearTimeout(t);
  }, [isActive, activePf]);

  // Single debounced works query when active or any filter/scope changes
  useEffect(() => {
    if (!isActive) return;
    const t = setTimeout(() => {
      refreshWorks(page);
    }, 90);
    return () => clearTimeout(t);
  }, [isActive, effectivePf, filterAccountId, filterGroup, filterPreset, filterMediaType, filterDlStatus, filterMinAccounts, filterMinLikes, filterQuery, sortBy, page, pageSize]);

  // Load Topic Insights on demand when entering the insights sub-tab
  useEffect(() => {
    if (!isActive || subTab !== "insights") return;
    const t = setTimeout(() => {
      refreshInsights();
    }, 60);
    return () => clearTimeout(t);
  }, [isActive, subTab, activePf, insightDays, insightGroup, insightAccountId, topicSort]);

  // Lightweight sidebar badge sync whenever platform scope changes while on another tab
  useEffect(() => {
    if (isActive) return;
    let cancelled = false;
    const t = setTimeout(async () => {
      try {
        const pfQuery = activePf ? `?platform=${encodeURIComponent(activePf)}` : "";
        const sumRes = await matrixApi(`/api/feed-tasks/summary${pfQuery}`);
        if (cancelled) return;
        const badge = document.getElementById("tb-feed");
        if (badge && sumRes) {
          badge.textContent = String(sumRes.task_active || sumRes.task_total || 0);
        }
      } catch (_) {}
    }, 140);
    return () => {
      cancelled = true;
      clearTimeout(t);
    };
  }, [isActive, activePf]);

  // FLIP sliding marker for segmented tab
  useLayoutEffect(() => {
    if (!isActive || !segRef.current) return;
    return selectionMarker(segRef.current, '[data-active="true"]', "pill");
  }, [isActive]);

  useLayoutEffect(() => {
    if (prevSubTab.current !== subTab && panelRef.current) {
      const prevIdx = SUB_TAB_ORDER.indexOf(prevSubTab.current);
      const nextIdx = SUB_TAB_ORDER.indexOf(subTab);
      reveal(panelRef.current, "x", nextIdx >= prevIdx ? 1 : -1);
      prevSubTab.current = subTab;
    }
  }, [subTab]);

  const openCreateDrawer = useCallback((presetPlatform) => {
    const pf = presetPlatform || activePf || "douyin";
    const spec = specByPlatform[pf] || {};
    const eligible = accounts.filter(
      a => a.platform === pf && a.status === "active" && String(a.account_role || "hybrid").toLowerCase() !== "publish"
    );
    setEditingTask(null);
    setFormState({
      platform: pf,
      account_id: pf === "shipinhao" ? "0" : (eligible[0] ? String(eligible[0].id) : ""),
      name: "",
      feed_channel: spec.channels?.[0]?.value || "recommend",
      schedule_mode: spec.default_schedule_mode || "manual",
      enabled: true,
      interval_seconds: pickSafeInterval(spec),
      max_items_per_run: spec.default_max_items || 20,
      download_dir: "",
      video_quality: "highest",
    });
    setEditorOpen(true);
  }, [activePf, specByPlatform, accounts]);

  // Listen to global workbench refresh, create & background progress events
  useEffect(() => {
    const syncLiveRunningTasks = () => {
      const list = window.CreatorHubProgress?.getTasks?.() || [];
      const activeIds = list
        .filter(t => t?.category === "feed_scan" && ["queued", "running"].includes(t.status))
        .map(t => Number(t.extra?.task_id || String(t.task_key || "").split(":")[1] || 0))
        .filter(Boolean);
      if (activeIds.length) {
        setRunningTaskIds(prev => {
          const next = new Set(prev);
          let changed = false;
          activeIds.forEach(id => {
            if (!next.has(id)) {
              next.add(id);
              changed = true;
            }
          });
          return changed ? next : prev;
        });
      }
    };
    syncLiveRunningTasks();

    const onRefresh = () => {
      if (isActive) refreshAll();
    };
    const onCreate = () => openCreateDrawer();
    const onProgress = (e) => {
      if (e?.detail?.kind === "snapshot") {
        syncLiveRunningTasks();
        return;
      }
      const t = e?.detail?.task;
      if (!t || t.category !== "feed_scan") return;
      const tid = Number(t.extra?.task_id || String(t.task_key || "").split(":")[1] || 0);
      if (["queued", "running"].includes(t.status)) {
        if (tid) {
          setRunningTaskIds(prev => (prev.has(tid) ? prev : new Set(prev).add(tid)));
        }
        return;
      }
      if (["completed", "failed", "canceled", "skipped"].includes(t.status)) {
        if (tid) {
          setRunningTaskIds(prev => {
            if (!prev.has(tid)) return prev;
            const next = new Set(prev);
            next.delete(tid);
            return next;
          });
        }
        if (watchedRunsRef.current.has(t.task_key)) {
          watchedRunsRef.current.delete(t.task_key);
          const res = t.extra?.result;
          const pfLbl = (PF_MAP[t.platform]?.name) || t.platform || "";
          if (t.status === "failed") {
            matrixToast(t.error || res?.error || "推荐流采集未完成", "err", 5200);
          } else if (t.status === "skipped") {
            matrixToast(res?.hint || t.error || "推荐流采集已暂缓", "info", 5200);
          } else if (res?.hint && !res?.fetched) {
            matrixToast(res.hint, "info", 5200);
          } else {
            matrixToast(
              `${pfLbl}推荐流采集完成：获取 ${res?.fetched || 0} 条（新增 ${res?.new_works || 0}，去重 ${res?.dedup_works || 0}）`,
              "ok",
              4500
            );
          }
        }
      }
    };
    window.addEventListener("creatorhub:feed:refresh", onRefresh);
    window.addEventListener("creatorhub:feed:create", onCreate);
    window.addEventListener("creatorhub:progress:update", onProgress);
    return () => {
      window.removeEventListener("creatorhub:feed:refresh", onRefresh);
      window.removeEventListener("creatorhub:feed:create", onCreate);
      window.removeEventListener("creatorhub:progress:update", onProgress);
    };
  }, [isActive, refreshAll, openCreateDrawer]);

  const openEditDrawer = (task) => {
    setEditingTask(task);
    setFormState({
      platform: task.platform,
      account_id: String(task.account_id ?? 0),
      name: task.name || "",
      feed_channel: task.feed_channel || "recommend",
      schedule_mode: task.schedule_mode || "manual",
      enabled: Boolean(task.enabled),
      interval_seconds: Number(task.interval_seconds || 3600),
      max_items_per_run: Number(task.max_items_per_run || 20),
      download_dir: task.download_dir || "",
      video_quality: task.video_quality || "highest",
    });
    setEditorOpen(true);
  };

  const onFormPlatformChange = (pf) => {
    const spec = specByPlatform[pf] || {};
    const eligible = accounts.filter(
      a => a.platform === pf && a.status === "active" && String(a.account_role || "hybrid").toLowerCase() !== "publish"
    );
    setFormState(prev => ({
      ...prev,
      platform: pf,
      account_id: pf === "shipinhao" ? "0" : (eligible[0] ? String(eligible[0].id) : ""),
      feed_channel: spec.channels?.[0]?.value || "recommend",
      schedule_mode: spec.default_schedule_mode || "manual",
      interval_seconds: pickSafeInterval(spec),
      max_items_per_run: Number(spec.default_max_items || 20),
    }));
  };

  const saveTaskForm = async (e) => {
    e.preventDefault();
    if (!editingTask && formState.platform !== "shipinhao" && !formState.account_id) {
      matrixToast("请先选择一个可用的「采集小号」或「混合号」", "err", 4200);
      return;
    }
    setSavingTask(true);
    try {
      const spec = specByPlatform[formState.platform] || {};
      const payload = {
        name: formState.name.trim(),
        schedule_mode: formState.schedule_mode,
        enabled: Boolean(formState.enabled),
        interval_seconds: Number(formState.interval_seconds || spec.default_interval_seconds || 7200),
        max_items_per_run: Number(formState.max_items_per_run || spec.default_max_items || 20),
        download_dir: formState.download_dir.trim(),
        video_quality: formState.video_quality || "highest",
      };
      if (editingTask) {
        await matrixApi(`/api/feed-tasks/${editingTask.id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        matrixToast("推荐流任务配置已更新", "ok");
      } else {
        await matrixApi("/api/feed-tasks", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            ...payload,
            platform: formState.platform,
            account_id: formState.account_id === "" ? null : Number(formState.account_id),
            feed_channel: formState.feed_channel,
          }),
        });
        matrixToast("已新建首页推荐流采集任务", "ok");
      }
      setEditorOpen(false);
      await refreshAll();
    } catch (err) {
      matrixToast(err.message || "保存任务失败", "err", 4800);
    } finally {
      setSavingTask(false);
    }
  };

  const handleRunTask = async (task) => {
    if (runningTaskIds.has(task.id)) return;
    setRunningTaskIds(prev => new Set(prev).add(task.id));
    let queuedInBg = false;
    try {
      const res = await matrixApi(`/api/feed-tasks/${task.id}/run?async_mode=true`, { method: "POST", quiet: true });
      if (res?.async && res?.queued) {
        queuedInBg = true;
        if (res.task_key) watchedRunsRef.current.add(res.task_key);
        matrixToast(
          res.already_running
            ? `「${task.name || task.platform_label}」正在后台采集中，可在顶栏「活动中心」查看进度`
            : `已开始后台采集「${task.name || task.platform_label}」，可在顶栏「活动中心」查看进度`,
          "info",
          4200
        );
        return;
      }
      if (res?.hint && !res?.fetched) {
        matrixToast(res.hint, "info", 5200);
      } else if (res?.ok) {
        matrixToast(
          `${task.platform_label}采集完成：获取 ${res.fetched || 0} 条（新增 ${res.new_works || 0}，去重 ${res.dedup_works || 0}）`,
          "ok",
          4200
        );
      } else {
        matrixToast(res?.error || "采集未完成", "err", 5200);
      }
      await refreshAll();
    } catch (err) {
      matrixToast(err.message || "触发采集失败", "err", 4800);
    } finally {
      if (!queuedInBg) {
        setRunningTaskIds(prev => {
          const next = new Set(prev);
          next.delete(task.id);
          return next;
        });
      }
    }
  };

  const handleToggleTask = async (task) => {
    try {
      const updated = await matrixApi(`/api/feed-tasks/${task.id}/toggle`, { method: "POST" });
      matrixToast(updated.enabled ? "已恢复推荐流任务" : "已暂停推荐流任务", "ok");
      await refreshMeta();
    } catch (err) {
      matrixToast(err.message || "切换任务状态失败", "err");
    }
  };

  const handleOpenTaskBrowser = async (task) => {
    if (!task) return;
    if (!task.account_id) {
      if (task.platform === "shipinhao") {
        window.switchTab?.("settings", true);
        setTimeout(() => window.CreatorHubWorkbench?.showSection?.("settings", "channels"), 60);
      } else {
        matrixToast("该任务未绑定登录账号，无法打开账号独立浏览器环境", "err");
      }
      return;
    }
    if (openingBrowserTaskId === task.id) return;
    setOpeningBrowserTaskId(task.id);
    try {
      const qs = task.verify_url ? `?url=${encodeURIComponent(task.verify_url)}` : "";
      const result = await matrixApi(`/api/accounts/${task.account_id}/open-browser${qs}`, { method: "POST" });
      if (result?.logged_out) {
        matrixToast("该账号登录态已失效，请关闭窗口后前往账号矩阵重新登录", "err", 7000);
      } else if (result?.login_state === "verification") {
        matrixToast("已打开该账号独立浏览器环境，请在窗口内完成安全验证后关窗", "info", 7000);
      } else {
        matrixToast("已使用该账号独立代理与指纹环境打开平台页（关窗自动保存登录态）", "ok", 6000);
      }
      window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
    } catch (err) {
      matrixToast(`打开账号浏览器失败：${err.message || "未知错误"}`, "err", 5200);
    } finally {
      setOpeningBrowserTaskId(null);
    }
  };

  const handleDeleteTask = async (task) => {
    if (!window.confirm(`确认删除推荐流任务「${task.name}」吗？（已采集的作品与发现记录仍会保留）`)) return;
    try {
      await matrixApi(`/api/feed-tasks/${task.id}`, { method: "DELETE" });
      matrixToast("已删除推荐流任务", "ok");
      await refreshMeta();
    } catch (err) {
      matrixToast(err.message || "删除任务失败", "err");
    }
  };

  const loadDiscoveries = async (workId, nextPage = 1, nextSize = discMeta.page_size || 20) => {
    setDiscLoading(true);
    try {
      const data = await matrixApi(`/api/feed-works/${workId}/discoveries?page=${nextPage}&page_size=${nextSize}`);
      const list = Array.isArray(data?.discoveries) ? data.discoveries : [];
      setDiscRecords(list);
      setDiscMeta({
        page: Number(data?.page || nextPage || 1),
        page_size: Number(data?.page_size || nextSize || 20),
        total: Number(data?.total ?? list.length),
        pages: Number(data?.pages || 1),
      });
    } catch (err) {
      matrixToast(err.message || "读取发现记录失败", "err");
    } finally {
      setDiscLoading(false);
    }
  };

  const openDiscoveries = async (work) => {
    setDiscDrawerWork(work);
    setDiscRecords([]);
    setDiscMeta(prev => ({ ...prev, page: 1, total: 0, pages: 1 }));
    await loadDiscoveries(work.id, 1, discMeta.page_size || 20);
  };

  const openMediaPreview = async (work) => {
    try {
      const media = await matrixApi(`/api/feed-works/${work.id}/media`);
      setPreviewMedia({ work, media });
    } catch (err) {
      matrixToast(err.message || "无法加载预览信息", "err");
    }
  };

  const handleSingleDownload = async (work) => {
    try {
      await matrixApi(`/api/feed-works/${work.id}/download`, { method: "POST" });
      matrixToast("已加入按需下载队列（单号串行防风控），可在顶栏活动中心查看进度", "ok");
      await refreshWorks(page);
    } catch (err) {
      matrixToast(err.message || "加入下载队列失败", "err");
    }
  };

  const handleBatchDownload = async () => {
    const ids = [...selectedIds];
    if (!ids.length) return;
    try {
      const res = await matrixApi("/api/feed-works/batch-download", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ work_ids: ids }),
      });
      matrixToast(`已将 ${res.queued || 0} 条作品加入错峰下载队列（跳过 ${res.skipped || 0} 条）`, "ok", 4200);
      setSelectedIds(new Set());
      await refreshWorks(page);
    } catch (err) {
      matrixToast(err.message || "批量下载失败", "err", 4800);
    }
  };

  const handleBatchDelete = async () => {
    const ids = [...selectedIds];
    if (!ids.length) return;
    if (!window.confirm(`确认删除选中的 ${ids.length} 条推荐流作品记录及其发现流水吗？（保留本地已下载文件）`)) return;
    try {
      const res = await matrixApi("/api/feed-works/batch-delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ work_ids: ids, with_file: false }),
      });
      matrixToast(`已删除 ${res.deleted || 0} 条记录`, "ok");
      setSelectedIds(new Set());
      await refreshAll();
    } catch (err) {
      matrixToast(err.message || "批量删除失败", "err");
    }
  };

  const handleRevealLocal = async (work) => {
    try {
      await matrixApi(`/api/feed-works/${work.id}/reveal`, { method: "POST" });
    } catch (err) {
      matrixToast(err.message || "无法打开本地目录", "err");
    }
  };

  const handleTrackGrowth = async (work) => {
    if (!work?.id) return;
    if (work.tracked_growth_watch_id) {
      window.switchTab?.("growth-monitor", true);
      return;
    }
    if (trackingWorkIds.has(work.id)) return;
    setTrackingWorkIds(prev => new Set(prev).add(work.id));
    try {
      const res = await matrixApi(`/api/feed-works/${work.id}/track-growth`, { method: "POST" });
      const wid = res?.watch_id || null;
      matrixToast(res?.message || "已转入「作品增长监控」", "ok", 4200);
      if (wid) {
        setWorksData(prev => ({
          ...prev,
          items: (prev.items || []).map(item => (item.id === work.id ? { ...item, tracked_growth_watch_id: wid } : item)),
        }));
        setInsights(prev => (prev ? {
          ...prev,
          breakouts: (prev.breakouts || []).map(item => (item.id === work.id ? { ...item, tracked_growth_watch_id: wid } : item)),
        } : prev));
        setPreviewMedia(prev => (prev && prev.work?.id === work.id
          ? { ...prev, work: { ...prev.work, tracked_growth_watch_id: wid } }
          : prev));
      }
      window.dispatchEvent(new Event("creatorhub:growth:refresh"));
    } catch (err) {
      matrixToast(err.message || "转入作品增长监控失败", "err", 4200);
    } finally {
      setTrackingWorkIds(prev => {
        const next = new Set(prev);
        next.delete(work.id);
        return next;
      });
    }
  };

  const jumpToWorksWithFilter = ({ q = "", preset = "", accountId = "", groupName = "", sort = "" } = {}) => {
    setFilterQuery(q);
    setFilterPreset(preset);
    setFilterMinAccounts(preset === "multi_account" ? 2 : 0);
    if (accountId !== undefined) setFilterAccountId(String(accountId));
    if (groupName !== undefined) setFilterGroup(String(groupName));
    if (sort) setSortBy(sort);
    setPage(1);
    setSubTab("works");
  };

  const toggleSelect = (id) => {
    setSelectedIds(prev => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const toggleSelectAllOnPage = () => {
    const pageIds = (worksData.items || []).map(w => w.id);
    const allSelected = pageIds.length > 0 && pageIds.every(id => selectedIds.has(id));
    setSelectedIds(prev => {
      const next = new Set(prev);
      if (allSelected) pageIds.forEach(id => next.delete(id));
      else pageIds.forEach(id => next.add(id));
      return next;
    });
  };

  const formSpec = specByPlatform[formState.platform] || {};
  const formAccounts = useMemo(() => {
    return accounts.filter(a => a.platform === formState.platform);
  }, [accounts, formState.platform]);
  const allowedIntervalPresets = useMemo(() => {
    const floor = Number(formSpec.min_interval_seconds || 1800);
    return INTERVAL_PRESETS.filter(p => p.sec >= floor);
  }, [formSpec]);

  const filterAccountOptions = useMemo(() => {
    const list = effectivePf ? accounts.filter(a => a.platform === effectivePf) : accounts;
    return list;
  }, [accounts, effectivePf]);

  const availableGroups = useMemo(() => {
    const seen = new Set();
    const out = [];
    for (const g of insights?.available_groups || []) {
      if (g?.name && !seen.has(g.name)) {
        seen.add(g.name);
        out.push(g.name);
      }
    }
    for (const a of accounts) {
      const gn = String(a.group_name || "").trim();
      if (gn && !seen.has(gn)) {
        seen.add(gn);
        out.push(gn);
      }
    }
    return out;
  }, [accounts, insights]);

  const selectedHere = (worksData.items || []).filter(w => selectedIds.has(w.id));
  const canReuseSelected = selectedHere.length < selectedIds.size || selectedHere.some(w => w.has_local_media);
  const hasActiveFilters = Boolean(
    filterQuery.trim()
    || (globalMode && filterPf)
    || filterAccountId !== ""
    || filterGroup
    || filterPreset
    || filterMediaType
    || filterDlStatus
    || Number(filterMinLikes || 0) > 0
    || Number(filterMinAccounts) >= 2
    || sortBy !== "last_seen_desc"
  );

  const resetAllFilters = () => {
    setFilterQuery("");
    setFilterPf("");
    setFilterAccountId("");
    setFilterGroup("");
    setFilterPreset("");
    setFilterMediaType("");
    setFilterDlStatus("");
    setFilterMinLikes("");
    setFilterMinAccounts(0);
    setSortBy("last_seen_desc");
    setPage(1);
  };

  const channelsProxy = caps?.channels_proxy || {};
  const showChannelsBanner =
    globalMode || activePf === "shipinhao" || tasks.some(t => t.platform === "shipinhao");

  if (!isActive) return null;

  return (
    <div className="fc-root">
      {/* ── Bento KPI Overview ── */}
      <div className="fc-kpi-grid">
        <div className="fc-kpi-card" onClick={() => setSubTab("tasks")} role="button" tabIndex={0}>
          <span className="fc-kpi-ic"><Icon name="target" /></span>
          <div className="fc-kpi-meta">
            <span className="fc-kpi-label">活跃推荐流任务</span>
            <strong className="fc-kpi-val">{summary ? `${summary.task_active} / ${summary.task_total}` : "—"}</strong>
            <span className="fc-kpi-sub">
              {summary?.task_paused_risk > 0
                ? `${summary.task_paused_risk} 个触发风控自动暂停`
                : "独立调度 · 风控自保开启"}
            </span>
          </div>
        </div>
        <div className="fc-kpi-card" onClick={() => { setSubTab("works"); setFilterMinAccounts(0); }} role="button" tabIndex={0}>
          <span className="fc-kpi-ic"><Icon name="library" /></span>
          <div className="fc-kpi-meta">
            <span className="fc-kpi-label">去重推荐作品</span>
            <strong className="fc-kpi-val">{summary ? fmtCount(summary.work_total) : "—"}</strong>
            <span className="fc-kpi-sub">累计发现 {summary ? fmtCount(summary.discovery_total) : "—"} 条记录</span>
          </div>
        </div>
        <div className="fc-kpi-card" onClick={() => { setSubTab("works"); setFilterMinAccounts(2); setPage(1); }} role="button" tabIndex={0}>
          <span className="fc-kpi-ic"><Icon name="sparkles" /></span>
          <div className="fc-kpi-meta">
            <span className="fc-kpi-label">多账号共现作品</span>
            <strong className="fc-kpi-val">{summary ? fmtCount(summary.multi_account_works) : "—"}</strong>
            <span className="fc-kpi-sub">≥ 2 账号同时刷到 · 点此筛选</span>
          </div>
        </div>
        <div className="fc-kpi-card" onClick={() => { setSubTab("works"); setFilterDlStatus("done"); setPage(1); }} role="button" tabIndex={0}>
          <span className="fc-kpi-ic"><Icon name="download" /></span>
          <div className="fc-kpi-meta">
            <span className="fc-kpi-label">按需已下载媒体</span>
            <strong className="fc-kpi-val">{summary ? fmtCount(summary.downloaded_works) : "—"}</strong>
            <span className="fc-kpi-sub">仅存元数据 · 勾选错峰下载</span>
          </div>
        </div>
      </div>

      {/* ── Local WeChat Channels Dual-Mode Banner ── */}
      {showChannelsBanner && (
        <div className="fc-notice-card fc-wechat-banner" data-state={channelsProxy.state || "stopped"}>
          <div className="fc-notice-main">
            <span className="fc-pill-dot" />
            <div>
              <strong>微信视频号 · 本机桌面微信通道</strong>
              <p className="mut">
                {channelsProxy.running
                  ? (channelsProxy.ready_pages > 0
                    ? (channelsProxy.has_recommend_protocol === false
                      ? `代理已连接 ${channelsProxy.ready_pages} 个微信页（旧版桥接脚本）；请在电脑微信中刷新当前桥接页或重新点开一次桥接链接，即可直接点击「立即采集」主动拉取视频号推荐流 / 关注流 / 朋友流。`
                      : `代理已就绪（已连 ${channelsProxy.ready_pages} 个微信页 · 原生推荐流协议已激活）· 支持点击「立即采集」主动拉取推荐流 / 关注流 / 朋友流，并自动去重入库${channelsProxy.passive_feed_items ? `（已旁路捕获 ${channelsProxy.passive_feed_items} 条）` : ""}。`)
                    : "本地微信代理运行中，请在电脑微信「文件传输助手」点开桥接链接建立连接，即可采集视频号推荐流。")
                  : "视频号网页创作者后台无首页推荐流；请前往「系统设置 → 视频号微信通道」一键开启本机微信本地代理并连接电脑微信。"}
              </p>
            </div>
          </div>
          <div className="fc-notice-actions">
            <button
              type="button"
              className="ghost sm"
              onClick={() => {
                window.switchTab?.("settings", true);
                setTimeout(() => window.CreatorHubWorkbench?.showSection?.("settings", "channels"), 60);
              }}
            >
              <Icon name="settings" />配置微信通道
            </button>
          </div>
        </div>
      )}

      {/* ── Shared Exit IP Risk Warning ── */}
      {(caps?.shared_exit_warnings || []).length > 0 && (
        <div className="fc-notice-card fc-risk-banner">
          <div className="fc-notice-main">
            <Icon name="shield" />
            <div>
              <strong>同出口 IP 关联风险提醒</strong>
              <p className="mut">
                {caps.shared_exit_warnings.map((w, idx) => (
                  <span key={`${w.platform}-${idx}`}>
                    {idx > 0 ? "；" : ""}
                    {w.platform_label} 有 {w.accounts.length} 个推荐流账号共用「{w.exit_label}」（{w.accounts.slice(0, 3).join("、")}）
                  </span>
                ))}
                。系统已强制同出口串行互斥，但仍建议为不同账号绑定独立住宅代理。
              </p>
            </div>
          </div>
        </div>
      )}

      {/* ── Sub-view Segmented Control & Primary Actions ── */}
      <div className="fc-topbar">
        <div className="fc-seg" ref={segRef} role="tablist" aria-label="首页推荐流视图切换">
          <button
            type="button"
            role="tab"
            aria-selected={subTab === "works"}
            data-active={subTab === "works" ? "true" : "false"}
            onClick={() => setSubTab("works")}
          >
            推荐结果 <span className="fc-seg-cnt">{summary?.work_total ?? worksData.total ?? 0}</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={subTab === "insights"}
            data-active={subTab === "insights" ? "true" : "false"}
            onClick={() => setSubTab("insights")}
          >
            <Icon name="sparkles" className="fc-seg-ic" />选题洞察
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={subTab === "tasks"}
            data-active={subTab === "tasks" ? "true" : "false"}
            onClick={() => setSubTab("tasks")}
          >
            采集任务 <span className="fc-seg-cnt">{tasks.length}</span>
          </button>
        </div>

        <div className="fc-topbar-right">
          {subTab === "works" && (
            <>
              <div className="fc-view-toggle" role="group" aria-label="展示方式">
                <button type="button" className={viewMode === "grid" ? "is-on" : ""} onClick={() => setViewMode("grid")} title="卡片画廊">
                  <Icon name="image" />
                </button>
                <button type="button" className={viewMode === "list" ? "is-on" : ""} onClick={() => setViewMode("list")} title="紧凑表格">
                  <Icon name="list" />
                </button>
              </div>
              <button
                type="button"
                className="ghost sm"
                onClick={() => triggerExcelExport(`/api/feed-works/export.xlsx?${buildWorksQueryParams(1).toString()}`, "creatorhub_feed.xlsx")}
              >
                <Icon name="download" />导出 Excel
              </button>
            </>
          )}
          {subTab === "insights" && (
            <span className="fc-zero-risk-badge">
              <Icon name="shield" />纯本地数据分析 · 零额外风控请求
            </span>
          )}
        </div>
      </div>

      {/* ── Main Content Switcher ── */}
      <div ref={panelRef}>
        {subTab === "works" ? (
          <div className="fc-works-section">
            {/* Filters — signal presets + search + balanced facet row */}
            <div className="fc-filters">
              <div className="fc-filter-row is-primary">
                <label className="wb-search-field fc-search">
                  <Icon name="search" />
                  <input
                    type="search"
                    value={filterQuery}
                    onChange={e => { setFilterQuery(e.target.value); setPage(1); }}
                    placeholder="搜索作品标题、#话题、作者或作品 ID"
                  />
                </label>

                <div className="fc-preset-pills" role="group" aria-label="爆款信号快捷筛选">
                  {WORK_PRESETS.map(p => {
                    const active = p.value === "multi_account"
                      ? (filterPreset === "multi_account" || filterMinAccounts >= 2)
                      : (filterPreset === p.value && !(p.value === "" && filterMinAccounts >= 2));
                    return (
                      <button
                        key={p.value || "all"}
                        type="button"
                        className={`fc-preset-pill ${active ? "is-on" : ""}`}
                        onClick={() => {
                          setFilterPreset(p.value);
                          setFilterMinAccounts(p.value === "multi_account" ? 2 : 0);
                          setPage(1);
                        }}
                      >
                        {p.label}
                      </button>
                    );
                  })}
                </div>

                <SelectBox
                  className="fc-sel fc-sel-sort"
                  value={sortBy}
                  onChange={v => { setSortBy(String(v)); setPage(1); }}
                  ariaLabel="排序方式"
                  options={SORT_OPTIONS}
                />
              </div>

              <div className="fc-filter-row is-facets">
                {globalMode && (
                  <SelectBox
                    className="fc-sel"
                    value={filterPf}
                    onChange={v => { setFilterPf(String(v)); setFilterAccountId(""); setPage(1); }}
                    ariaLabel="按平台筛选"
                    options={[
                      { value: "", label: "全部 11 平台" },
                      ...PLATFORMS.map(p => ({ value: p.id, label: p.name, dot: p.color })),
                    ]}
                  />
                )}

                {availableGroups.length > 0 && (
                  <SelectBox
                    className="fc-sel"
                    value={filterGroup}
                    onChange={v => { setFilterGroup(String(v)); setPage(1); }}
                    ariaLabel="按人设分组筛选"
                    options={[
                      { value: "", label: "全部人设分组" },
                      ...availableGroups.map(g => ({ value: g, label: g })),
                      { value: "__ungrouped__", label: "未分组账号" },
                    ]}
                  />
                )}

                <SelectBox
                  className="fc-sel fc-sel-acc"
                  value={filterAccountId}
                  onChange={v => { setFilterAccountId(String(v)); setPage(1); }}
                  ariaLabel="按发现账号筛选"
                  options={[
                    { value: "", label: "全部发现账号" },
                    ...(globalMode || activePf === "shipinhao"
                      ? [{ value: "0", label: "本机微信通道（视频号）", dot: PF_MAP.shipinhao?.color }]
                      : []),
                    ...filterAccountOptions.map(a => ({
                      value: String(a.id),
                      label: `${globalMode ? `[${PF_MAP[a.platform]?.short || a.platform}] ` : ""}${a.alias || a.nickname || a.douyin_id || `账号 #${a.id}`}`,
                      dot: PF_MAP[a.platform]?.color,
                    })),
                  ]}
                />

                <SelectBox
                  className="fc-sel"
                  value={filterMediaType}
                  onChange={v => { setFilterMediaType(String(v)); setPage(1); }}
                  ariaLabel="按类型筛选"
                  options={[
                    { value: "", label: "全部类型" },
                    { value: "video", label: "视频" },
                    { value: "images", label: "图文/图集" },
                    { value: "text", label: "纯文本" },
                  ]}
                />

                <SelectBox
                  className="fc-sel"
                  value={filterDlStatus}
                  onChange={v => { setFilterDlStatus(String(v)); setPage(1); }}
                  ariaLabel="按下载状态筛选"
                  options={[
                    { value: "", label: "全部下载状态" },
                    { value: "skipped", label: "仅元数据（未下）" },
                    { value: "done", label: "已下载到本地" },
                    { value: "downloading", label: "下载中" },
                    { value: "failed", label: "下载失败" },
                  ]}
                />

                <input
                  type="number"
                  min="0"
                  className="fc-min-likes"
                  value={filterMinLikes}
                  onChange={e => { setFilterMinLikes(e.target.value); setPage(1); }}
                  placeholder="最低赞数"
                  aria-label="最低点赞数"
                />

                {hasActiveFilters && (
                  <button type="button" className="ghost sm fc-filter-reset" onClick={resetAllFilters}>
                    <Icon name="x" />重置筛选
                  </button>
                )}
              </div>
            </div>

            {/* Sticky Liquid Glass Bulk Action Bar */}
            {selectedIds.size > 0 && (
              <div className="fc-bulk-bar">
                <div className="fc-bulk-left">
                  <strong>已勾选 {selectedIds.size} 条作品</strong>
                  <span className="mut">批量下载将按账号串行错峰执行，命中风控自动止损</span>
                </div>
                <div className="fc-bulk-actions">
                  {canReuseSelected && <button type="button" className="ghost sm" onClick={() => window.openMediaLibrary("feed", [...selectedIds])}>
                    <Icon name="library" />复用所选
                  </button>}
                  <button type="button" className="sm" onClick={handleBatchDownload}>
                    <Icon name="download" />批量下载所选
                  </button>
                  <button type="button" className="ghost sm" onClick={handleBatchDelete}>
                    <Icon name="trash" />删除记录
                  </button>
                  <button type="button" className="ghost sm" onClick={() => setSelectedIds(new Set())}>
                    取消勾选
                  </button>
                </div>
              </div>
            )}

            {/* Works Toolbar */}
            <div className="fc-list-meta">
              <label className="fc-check-all">
                <input
                  type="checkbox"
                  checked={(worksData.items || []).length > 0 && (worksData.items || []).every(w => selectedIds.has(w.id))}
                  onChange={toggleSelectAllOnPage}
                />
                <span>全选本页</span>
              </label>
              <span className="mut fc-num">
                共 {worksData.total || 0} 条去重作品 · 第 {worksData.page || 1} / {worksData.pages || 1} 页
              </span>
            </div>

            {/* Empty State */}
            {!loading && (!worksData.items || worksData.items.length === 0) ? (
              <div className="empty fc-empty">
                <div className="fc-empty-ic"><Icon name="library" /></div>
                <b>{hasActiveFilters ? "当前筛选条件下暂无匹配作品" : "还没有采集到首页推荐流作品"}</b>
                <span>
                  {hasActiveFilters
                    ? "可以放宽筛选条件或重置筛选，查看已入库的推荐作品与多账号发现记录。"
                    : "绑定「采集号 / 混合号」（主号受风控隔离保护），即可手动或定时采集账号真实的个性化首页推荐；微信视频号开启本机代理后支持边刷边采。"}
                </span>
                <div className="fc-empty-acts">
                  {hasActiveFilters ? (
                    <button type="button" className="sm" onClick={resetAllFilters}>
                      <Icon name="x" />重置全部筛选
                    </button>
                  ) : (
                    <>
                      <button type="button" className="sm" onClick={() => openCreateDrawer()}>
                        <Icon name="plus" />新建推荐流任务
                      </button>
                      <button type="button" className="ghost sm" onClick={() => setSubTab("tasks")}>
                        查看已有任务
                      </button>
                    </>
                  )}
                </div>
              </div>
            ) : viewMode === "grid" ? (
              <div className="fc-grid">
                {(worksData.items || []).map(w => {
                  const checked = selectedIds.has(w.id);
                  const pfInfo = PF_MAP[w.platform] || { short: w.platform, color: "var(--acc)" };
                  const dlMeta = DL_STATUS_META[w.download_status] || DL_STATUS_META.skipped;
                  return (
                    <article key={w.id} className={`fc-card ${checked ? "is-selected" : ""}`}>
                      <div className="fc-cover-wrap" onClick={() => openMediaPreview(w)} role="button" tabIndex={0}>
                        {w.cover_url ? (
                          <img src={safeThumb(w.cover_url)} alt="" loading="lazy" className="fc-cover-img" />
                        ) : (
                          <div className="fc-cover-placeholder"><Icon name={w.media_type === "images" ? "image" : "film"} /></div>
                        )}
                        <label className="fc-card-check" onClick={e => e.stopPropagation()}>
                          <input type="checkbox" checked={checked} onChange={() => toggleSelect(w.id)} />
                        </label>
                        <span className="fc-glass-pill fc-pf-pill" style={{ "--pf-dot": pfInfo.color }}>
                          <i></i>{pfInfo.short}
                        </span>
                        <span className="fc-glass-pill fc-type-pill">
                          {w.media_type === "images" ? "图文" : (w.media_type === "text" ? "文本" : (fmtDuration(w.duration) || "视频"))}
                        </span>
                        <span className={`fc-glass-pill fc-dl-pill tone-${dlMeta.tone}`}>{dlMeta.label}</span>
                      </div>

                      <div className="fc-card-body">
                        <div className="fc-card-title" title={w.desc || w.item_id}>
                          {w.desc || `（无标题 · ${w.item_id}）`}
                        </div>
                        <div className="fc-card-author">
                          <span className="fc-author-name">{w.author_name || w.author_id || "未知作者"}</span>
                          <span className="mut fc-num">{w.publish_time ? fmtShortTime(w.publish_time) : fmtShortTime(w.last_seen_at)}</span>
                        </div>

                        <div className="fc-metrics fc-num">
                          <span>赞 {fmtOptMetric(w.like_count)}</span>
                          <span>评 {fmtOptMetric(w.comment_count)}</span>
                          {Number(w.play_count || 0) > 0 && <span>播 {fmtOptMetric(w.play_count)}</span>}
                          {w.collect_count !== null && w.collect_count !== undefined && <span>藏 {fmtOptMetric(w.collect_count)}</span>}
                        </div>

                        {(w.signals || []).length > 0 && (
                          <div className="fc-signal-row">
                            {(w.signals || []).slice(0, 2).map(s => (
                              <span key={s.key} className={`fc-signal-chip tone-${s.tone}`}>{s.label}</span>
                            ))}
                          </div>
                        )}

                        <div className="fc-disc-row">
                          <button
                            type="button"
                            className={`fc-disc-pill ${w.distinct_account_count >= 2 ? "is-multi" : ""}`}
                            onClick={() => openDiscoveries(w)}
                            title="点击查看所有账号的发现记录与时间线"
                          >
                            <Icon name="user" />
                            <span>
                              {w.distinct_account_count >= 2
                                ? `${w.distinct_account_count} 个账号共现 · ${w.discovery_count} 次`
                                : `${w.discovered_accounts?.[0]?.account_label || "1 个账号"} · ${w.discovery_count} 次`}
                            </span>
                          </button>
                          <span className="mut fc-num" title="最近采集时间">{fmtShortTime(w.last_seen_at)}</span>
                        </div>

                        {w.download_status === "failed" && w.download_error && (
                          <div className="fc-err-line" title={w.download_error}>{w.download_error}</div>
                        )}

                        <div className="fc-card-foot">
                          {w.has_local_media && <button type="button" className="mx-gcard-foot-act"
                            onClick={() => window.openMediaLibrary("feed", w.id)}><Icon name="library" />复用素材</button>}
                          {w.has_local_media ? (
                            <button type="button" className="mx-gcard-foot-act" onClick={() => handleRevealLocal(w)}>
                              <Icon name="folder" />定位文件
                            </button>
                          ) : (
                            <button
                              type="button"
                              className="mx-gcard-foot-act"
                              disabled={w.download_status === "downloading" || w.download_status === "pending"}
                              onClick={() => handleSingleDownload(w)}
                            >
                              <Icon name="download" />{w.download_status === "downloading" ? "下载中" : "下载媒体"}
                            </button>
                          )}
                          <button
                            type="button"
                            className={`mx-gcard-foot-act ${w.tracked_growth_watch_id ? "is-tracked" : ""}`}
                            disabled={trackingWorkIds.has(w.id)}
                            onClick={() => handleTrackGrowth(w)}
                            title={w.tracked_growth_watch_id ? "已在「作品增长监控」追踪，点击前往查看" : "一键转入「作品增长监控」持续追踪每小时增速"}
                          >
                            <Icon name={w.tracked_growth_watch_id ? "check" : "trending"} />
                            {w.tracked_growth_watch_id ? "已追" : "追增长"}
                          </button>
                          {w.source_url && (
                            <a className="mx-gcard-foot-act" href={w.source_url} target="_blank" rel="noopener noreferrer">
                              <Icon name="external" />原链
                            </a>
                          )}
                        </div>
                      </div>
                    </article>
                  );
                })}
              </div>
            ) : (
              <div className="table-wrap fc-table-wrap">
                <table className="fc-table">
                  <colgroup>
                    <col className="fc-col-check" />
                    <col className="fc-col-work" />
                    <col className="fc-col-author" />
                    <col className="fc-col-metrics" />
                    <col className="fc-col-disc" />
                    <col className="fc-col-time" />
                    <col className="fc-col-status" />
                    <col className="fc-col-acts" />
                  </colgroup>
                  <thead>
                    <tr>
                      <th></th>
                      <th>作品 / 平台</th>
                      <th>作者</th>
                      <th>互动数据</th>
                      <th>发现账号</th>
                      <th>最近采集</th>
                      <th>状态</th>
                      <th style={{ textAlign: "right" }}>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(worksData.items || []).map(w => {
                      const checked = selectedIds.has(w.id);
                      const pfInfo = PF_MAP[w.platform] || { short: w.platform, color: "var(--acc)" };
                      const dlMeta = DL_STATUS_META[w.download_status] || DL_STATUS_META.skipped;
                      return (
                        <tr key={w.id}>
                          <td><input type="checkbox" className="fc-row-check" checked={checked} onChange={() => toggleSelect(w.id)} /></td>
                          <td>
                            <div className="fc-td-work">
                              <span className="fc-pf-tag" style={{ "--pf-dot": pfInfo.color }}><i></i>{pfInfo.short}</span>
                              <span className="fc-td-desc" title={w.desc || w.item_id}>{w.desc || w.item_id}</span>
                            </div>
                          </td>
                          <td><span className="fc-td-author" title={w.author_name || ""}>{w.author_name || "—"}</span></td>
                          <td className="fc-num fc-td-nowrap">赞 {fmtOptMetric(w.like_count)} / 评 {fmtOptMetric(w.comment_count)}</td>
                          <td>
                            <button type="button" className={`fc-disc-pill fc-disc-pill-tbl ${w.distinct_account_count >= 2 ? "is-multi" : ""}`} onClick={() => openDiscoveries(w)}>
                              {w.distinct_account_count} 账号 · {w.discovery_count} 次
                            </button>
                          </td>
                          <td className="fc-num mut fc-td-nowrap">{fmtShortTime(w.last_seen_at)}</td>
                          <td><span className={`fc-status-chip tone-${dlMeta.tone}`}>{dlMeta.label}</span></td>
                          <td style={{ textAlign: "right" }}>
                            <div className="fc-row-acts">
                              <button type="button" className="ghost sm" onClick={() => openMediaPreview(w)}>预览</button>
                              {w.has_local_media
                                ? <button type="button" className="ghost sm" onClick={() => handleRevealLocal(w)}>目录</button>
                                : <button type="button" className="ghost sm" onClick={() => handleSingleDownload(w)}>下载</button>}
                              {w.source_url && <a className="ghost sm" href={w.source_url} target="_blank" rel="noopener noreferrer">原链</a>}
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}

            {/* Pagination */}
            <RichPager
              page={worksData.page || page}
              pages={worksData.pages || 1}
              total={worksData.total || 0}
              pageSize={worksData.page_size || pageSize}
              pageSizes={[12, 24, 48, 96]}
              unitLabel="条作品"
              ariaLabel="推荐结果分页"
              onPage={next => {
                setPage(next);
                setSelectedIds(new Set());
              }}
              onPageSize={nextSize => {
                setPageSize(nextSize);
                setPage(1);
                setSelectedIds(new Set());
              }}
            />
          </div>
        ) : subTab === "insights" ? (
          /* ── Topic Insights & Multi-Account Persona Comparison View ── */
          <div className="fc-insights-section">
            <div className="fc-ins-toolbar">
              <div className="fc-preset-pills" role="group" aria-label="洞察时间范围">
                {INSIGHT_DAYS.map(d => (
                  <button
                    key={d.value}
                    type="button"
                    className={`fc-preset-pill ${insightDays === d.value ? "is-on" : ""}`}
                    onClick={() => setInsightDays(d.value)}
                  >
                    {d.label}
                  </button>
                ))}
              </div>

              <div className="fc-ins-toolbar-right">
                {availableGroups.length > 0 && (
                  <SelectBox
                    className="fc-sel"
                    value={insightGroup}
                    onChange={v => { setInsightGroup(String(v)); setInsightAccountId(""); }}
                    ariaLabel="按人设分组分析"
                    options={[
                      { value: "", label: "全部人设分组" },
                      ...availableGroups.map(g => ({ value: g, label: g })),
                      { value: "__ungrouped__", label: "未分组账号" },
                    ]}
                  />
                )}
                <SelectBox
                  className="fc-sel fc-sel-acc"
                  value={insightAccountId}
                  onChange={v => setInsightAccountId(String(v))}
                  ariaLabel="按单账号分析"
                  options={[
                    { value: "", label: "全部采集账号对比" },
                    ...(globalMode || activePf === "shipinhao"
                      ? [{ value: "0", label: "本机微信通道（视频号）", dot: PF_MAP.shipinhao?.color }]
                      : []),
                    ...filterAccountOptions.map(a => ({
                      value: String(a.id),
                      label: `${globalMode ? `[${PF_MAP[a.platform]?.short || a.platform}] ` : ""}${a.alias || a.nickname || a.douyin_id || `账号 #${a.id}`}`,
                      dot: PF_MAP[a.platform]?.color,
                    })),
                  ]}
                />
              </div>
            </div>

            {insightsLoading && !insights ? (
              <div className="empty fc-empty">
                <div className="fc-empty-ic"><Icon name="sparkles" /></div>
                <b>正在汇总推荐流选题与账号画像…</b>
              </div>
            ) : !insights || !insights.summary?.work_total ? (
              <div className="empty fc-empty">
                <div className="fc-empty-ic"><Icon name="sparkles" /></div>
                <b>当前范围内暂无可分析的推荐流样本</b>
                <span>先在「采集任务」执行一次推荐流采集（或放宽上方时间/分组筛选），即可自动生成话题效率榜、黑马信号与多账号画像对照。</span>
                <div className="fc-empty-acts">
                  <button type="button" className="sm" onClick={() => setSubTab("tasks")}>
                    <Icon name="play" />前往采集任务
                  </button>
                </div>
              </div>
            ) : (
              <>
                {/* Unified iOS Inset Grouped 4-Segment Signal Strip */}
                <div className="fc-ins-kpi-strip">
                  <button type="button" className="fc-ins-kpi-cell" onClick={() => jumpToWorksWithFilter({ preset: "fresh_72h", sort: "like_desc" })}>
                    <span className="fc-ins-kpi-lbl"><Icon name="clock" />72h 新发潜力</span>
                    <strong className="fc-num">{fmtCount(insights.summary.fresh_72h_works)}</strong>
                    <small>近期新推起量 · 点此筛选</small>
                  </button>
                  <button type="button" className="fc-ins-kpi-cell" onClick={() => jumpToWorksWithFilter({ preset: "high_collect", sort: "collect_desc" })}>
                    <span className="fc-ins-kpi-lbl"><Icon name="star" />高收藏干货</span>
                    <strong className="fc-num">{fmtCount(insights.summary.high_collect_works)}</strong>
                    <small>收藏/赞 ≥ 15% · 点此筛选</small>
                  </button>
                  <button type="button" className="fc-ins-kpi-cell" onClick={() => jumpToWorksWithFilter({ preset: "high_discuss", sort: "comment_desc" })}>
                    <span className="fc-ins-kpi-lbl"><Icon name="msg" />高评论热议</span>
                    <strong className="fc-num">{fmtCount(insights.summary.high_discuss_works)}</strong>
                    <small>评论/赞 ≥ 2.5% · 强钩子</small>
                  </button>
                  <button type="button" className="fc-ins-kpi-cell" onClick={() => jumpToWorksWithFilter({ preset: "multi_account", sort: "accounts_desc" })}>
                    <span className="fc-ins-kpi-lbl"><Icon name="bolt" />样本均赞 / 共现</span>
                    <strong className="fc-num">{fmtCount(insights.summary.avg_likes)}</strong>
                    <small>{insights.summary.account_count} 个账号 · 共现 {insights.summary.multi_account_works} 条</small>
                  </button>
                </div>

                {/* Main 2-Column Bento: Topics Efficiency + Breakout Works */}
                <div className="fc-ins-two-col">
                  {/* Left: Topic & Keyword Leaderboard */}
                  <section className="fc-ins-card">
                    <div className="fc-ins-card-head">
                      <h3><Icon name="hash" />热门话题与关键词效率榜</h3>
                      <p className="mut">点击任意词条直达对应推荐作品，对比均赞与共现表现</p>
                    </div>
                    <div className="fc-ins-subbar">
                      <div className="fc-mini-seg" role="group" aria-label="词条类型">
                        {[
                          { id: "hashtag", label: "#话题" },
                          { id: "all", label: "全部" },
                          { id: "keyword", label: "关键词" },
                        ].map(opt => (
                          <button
                            key={opt.id}
                            type="button"
                            className={topicKind === opt.id ? "is-on" : ""}
                            onClick={() => { setTopicKind(opt.id); setTopicsExpanded(false); }}
                          >
                            {opt.label}
                          </button>
                        ))}
                      </div>
                      <SelectBox
                        className="fc-sel fc-sel-compact"
                        value={topicSort}
                        onChange={v => setTopicSort(String(v))}
                        ariaLabel="话题排序"
                        options={TOPIC_SORT_OPTIONS}
                      />
                    </div>

                    {(() => {
                      const rawList = topicKind === "hashtag"
                        ? ((insights.hashtags || []).length ? insights.hashtags : (insights.topics || []))
                        : topicKind === "keyword"
                          ? (insights.keywords || [])
                          : (insights.topics || []);
                      const shown = topicsExpanded ? rawList.slice(0, 24) : rawList.slice(0, 12);
                      const vals = shown.map(r => (
                        topicSort === "avg_likes" ? r.avg_likes
                          : topicSort === "work_count" ? r.work_count
                            : topicSort === "collect_ratio" ? r.avg_collect_ratio
                              : topicSort === "cooccur" ? r.cooccur_count
                                : r.heat_score
                      ));
                      const maxVal = Math.max(0.0001, ...vals);
                      const minVal = Math.min(...vals, maxVal);
                      if (!shown.length) {
                        return <div className="mut fc-ins-empty-inline">当前样本标题未提取到足够话题词。</div>;
                      }
                      return (
                        <>
                          <div className="fc-topic-list">
                            {shown.map((row, idx) => {
                              const barVal = vals[idx];
                              const pct = maxVal === minVal
                                ? 72
                                : Math.max(16, Math.round(22 + ((barVal - minVal) / (maxVal - minVal)) * 78));
                              return (
                                <button
                                  key={`${row.kind}-${row.term}`}
                                  type="button"
                                  className="fc-topic-row"
                                  onClick={() => jumpToWorksWithFilter({ q: row.term })}
                                  title={`筛选包含「${row.display_term}」的推荐作品`}
                                >
                                  <span className={`fc-rank-dot ${idx < 3 ? "is-top" : ""}`}>{idx + 1}</span>
                                  <div className="fc-topic-main">
                                    <div className="fc-topic-top">
                                      <span className={`fc-topic-name ${row.kind === "hashtag" ? "is-tag" : ""}`}>{row.display_term}</span>
                                      <span className="fc-topic-stats fc-num">
                                        <span>均赞 <b>{fmtCount(row.avg_likes)}</b></span>
                                        <span>{row.work_count} 条</span>
                                        {row.cooccur_count > 0 && <em className="is-acc">共现 {row.cooccur_count}</em>}
                                        {row.avg_collect_ratio >= 0.15 && <em className="is-info">藏率 {fmtRatioPct(row.avg_collect_ratio)}</em>}
                                      </span>
                                    </div>
                                    <div className="fc-bar-track">
                                      <i style={{ width: `${pct}%` }} />
                                    </div>
                                  </div>
                                </button>
                              );
                            })}
                          </div>
                          {rawList.length > 12 && (
                            <button
                              type="button"
                              className="ghost sm fc-ins-more-btn"
                              onClick={() => setTopicsExpanded(v => !v)}
                            >
                              {topicsExpanded ? "收起榜单" : `展开更多词条（共 ${Math.min(24, rawList.length)} 项）`}
                            </button>
                          )}
                        </>
                      );
                    })()}
                  </section>

                  {/* Right: High-Potential Dark-Horse Candidates */}
                  <section className="fc-ins-card">
                    <div className="fc-ins-card-head">
                      <h3><Icon name="trending" />高潜黑马与爆款信号榜</h3>
                      <p className="mut">综合新发时效、赞量、收藏/评论转化与多号共现评分，可一键追增长</p>
                    </div>
                    <div className="fc-ins-subbar">
                      <div className="fc-mini-seg" role="group" aria-label="黑马信号筛选">
                        {[
                          { id: "all", label: "综合榜" },
                          { id: "fresh_72h", label: "72h 新发" },
                          { id: "high_collect", label: "高收藏" },
                          { id: "high_discuss", label: "高评论" },
                        ].map(opt => (
                          <button
                            key={opt.id}
                            type="button"
                            className={breakoutFilter === opt.id ? "is-on" : ""}
                            onClick={() => setBreakoutFilter(opt.id)}
                          >
                            {opt.label}
                          </button>
                        ))}
                      </div>
                      <span className="mut fc-num fc-ins-subbar-hint">满分 99 · 按潜力降序</span>
                    </div>

                    {(() => {
                      const allBo = insights.breakouts || [];
                      const filteredBo = breakoutFilter === "all"
                        ? allBo
                        : allBo.filter(item => (item.signals || []).some(s => (
                          breakoutFilter === "fresh_72h" ? (s.key === "fresh_72h" || s.key === "fresh_24h") : s.key === breakoutFilter
                        )));
                      if (!filteredBo.length) {
                        return <div className="mut fc-ins-empty-inline">该信号维度下暂无候选作品，可切换「综合榜」查看。</div>;
                      }
                      return (
                        <div className="fc-breakout-list">
                          {filteredBo.slice(0, 8).map(item => {
                            const pfInfo = PF_MAP[item.platform] || { short: item.platform, color: "var(--acc)" };
                            const busy = trackingWorkIds.has(item.id);
                            return (
                              <div key={item.id} className="fc-breakout-row">
                                <div className="fc-bo-thumb" onClick={() => openMediaPreview(item)} role="button" tabIndex={0}>
                                  {item.cover_url ? (
                                    <img src={safeThumb(item.cover_url)} alt="" loading="lazy" />
                                  ) : (
                                    <Icon name="film" />
                                  )}
                                  <span className="fc-bo-score fc-num" title="黑马潜力综合分">{Math.round(item.breakout_score)}</span>
                                </div>
                                <div className="fc-bo-body">
                                  <div className="fc-bo-title" title={item.desc} onClick={() => openMediaPreview(item)} role="button" tabIndex={0}>
                                    <span className="fc-pf-tag" style={{ "--pf-dot": pfInfo.color }}><i></i>{pfInfo.short}</span>
                                    <span>{item.desc}</span>
                                  </div>
                                  <div className="fc-bo-meta mut fc-num">
                                    <span>赞 <b>{fmtOptMetric(item.like_count)}</b></span>
                                    {item.collect_ratio > 0 && <span>藏率 {fmtRatioPct(item.collect_ratio)}</span>}
                                    {item.comment_ratio > 0 && <span>评率 {fmtRatioPct(item.comment_ratio)}</span>}
                                  </div>
                                  {(item.signals || []).length > 0 && (
                                    <div className="fc-bo-chips">
                                      {(item.signals || []).slice(0, 3).map(s => (
                                        <span key={s.key} className={`fc-signal-chip tone-${s.tone}`}>{s.label}</span>
                                      ))}
                                    </div>
                                  )}
                                </div>
                                <div className="fc-bo-acts">
                                  <button
                                    type="button"
                                    className={`ghost sm ${item.tracked_growth_watch_id ? "fc-tracked-btn" : ""}`}
                                    disabled={busy}
                                    onClick={() => handleTrackGrowth(item)}
                                    title={item.tracked_growth_watch_id ? "已在作品增长监控中，点击跳转" : "转入「作品增长监控」持续追踪每小时增速"}
                                  >
                                    <Icon name={item.tracked_growth_watch_id ? "check" : "trending"} />
                                    {item.tracked_growth_watch_id ? "已追" : "追增长"}
                                  </button>
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      );
                    })()}
                  </section>
                </div>

                {/* Multi-Account Persona Profiles & Drift Check */}
                <section className="fc-ins-card">
                  <div className="fc-ins-card-head">
                    <div>
                      <h3><Icon name="layers" />多账号推流画像与重合对比</h3>
                      <p className="mut">按账号（及账号矩阵人设分组）查看各自看到的 Top 推流话题，快速识别账号画像漂移与跨号破圈内容</p>
                    </div>
                  </div>

                  {(insights.group_profiles || []).length >= 2 && (
                    <div className="fc-group-strip">
                      {insights.group_profiles.map(g => (
                        <button
                          key={g.raw_group_name}
                          type="button"
                          className="fc-group-chip"
                          onClick={() => jumpToWorksWithFilter({ groupName: g.raw_group_name })}
                        >
                          <strong>{g.group_name}</strong>
                          <span className="mut fc-num">{g.account_count} 号 · {g.work_count} 条 · 均赞 {fmtCount(g.avg_likes)}</span>
                        </button>
                      ))}
                    </div>
                  )}

                  <div className="fc-acc-profile-grid">
                    {(insights.account_profiles || []).map(prof => {
                      const pfInfo = PF_MAP[prof.platform] || { short: prof.platform, color: "var(--acc)" };
                      return (
                        <div key={`${prof.platform}-${prof.account_id}`} className="fc-acc-card">
                          <div className="fc-acc-head">
                            <div className="fc-acc-id">
                              <span className="fc-pf-tag" style={{ "--pf-dot": pfInfo.color }}><i></i>{pfInfo.short}</span>
                              <strong>{prof.account_label}</strong>
                              {prof.group_name && <span className="fc-status-chip tone-info">{prof.group_name}</span>}
                              <span className="fc-status-chip tone-muted">{prof.focus_label}</span>
                            </div>
                            <button
                              type="button"
                              className="ghost sm"
                              onClick={() => jumpToWorksWithFilter({ accountId: String(prof.account_id) })}
                            >
                              仅看该号
                            </button>
                          </div>

                          <div className="fc-acc-metrics fc-num">
                            <span>发现 <b>{prof.work_count}</b> 条</span>
                            <span>均赞 <b>{fmtCount(prof.avg_likes)}</b></span>
                            <span>中位赞 <b>{fmtCount(prof.median_likes)}</b></span>
                            <span>72h 新发 <b>{prof.fresh_72h_pct}%</b></span>
                            {prof.avg_duration > 0 && <span>均时长 <b>{fmtDuration(prof.avg_duration)}</b></span>}
                            <span>跨号共现 <b>{prof.shared_work_count}</b> 条</span>
                          </div>

                          <div className="fc-acc-tags">
                            <span className="mut">Top 推流标签：</span>
                            {(prof.top_hashtags || []).length > 0 ? (
                              prof.top_hashtags.map(t => (
                                <button
                                  key={t.term}
                                  type="button"
                                  className="fc-tag-pill"
                                  onClick={() => jumpToWorksWithFilter({ q: t.term, accountId: String(prof.account_id) })}
                                >
                                  #{t.term} <i>{t.count}</i>
                                </button>
                              ))
                            ) : (prof.top_keywords || []).length > 0 ? (
                              prof.top_keywords.map(k => (
                                <button
                                  key={k.term}
                                  type="button"
                                  className="fc-tag-pill"
                                  onClick={() => jumpToWorksWithFilter({ q: k.term, accountId: String(prof.account_id) })}
                                >
                                  {k.term} <i>{k.count}</i>
                                </button>
                              ))
                            ) : (
                              <span className="mut">暂无足够标签样本</span>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>

                  {(insights.overlap_pairs || []).length > 0 ? (
                    <div className="fc-overlap-box">
                      <div className="fc-overlap-title">账号间推流重合矩阵（共现爆款信号）</div>
                      <div className="fc-overlap-list">
                        {insights.overlap_pairs.map((p, idx) => (
                          <div key={idx} className="fc-overlap-row">
                            <span className="fc-overlap-names">
                              <strong>{p.account_a_label}</strong>
                              <span className="mut">↔</span>
                              <strong>{p.account_b_label}</strong>
                            </span>
                            <span className={`fc-status-chip tone-${p.same_group ? "info" : "ok"}`}>{p.group_label}</span>
                            <span className="fc-num mut">共现 <b>{p.shared_works}</b> 条 · 重合度 {p.jaccard_pct}%</span>
                          </div>
                        ))}
                      </div>
                    </div>
                  ) : (insights.account_profiles || []).length <= 1 && (
                    <div className="fc-ins-tip">
                      <Icon name="info" />
                      <span>
                        当前仅 1 个账号有采集样本。建议在「账号矩阵」为不同赛道的采集小号设置「人设分组」（如垂类号 + 1 个空白冷启动对照号），再为第 2 个号建采集任务，即可自动解锁多账号共现爆款识别与推流重合度对照。
                      </span>
                    </div>
                  )}
                </section>

                {/* Duration & Format Performance Distribution */}
                <section className="fc-ins-card">
                  <div className="fc-ins-card-head">
                    <div>
                      <h3><Icon name="activity" />时长与体裁流量分布</h3>
                      <p className="mut">观察不同视频时长 / 图文在当前推荐池中的占比与平均点赞表现</p>
                    </div>
                  </div>
                  <div className="fc-dur-list">
                    {(insights.duration_buckets || []).map(b => (
                      <div key={b.key} className="fc-dur-row">
                        <span className="fc-dur-lbl">{b.label}</span>
                        <div className="fc-bar-track fc-dur-track">
                          <i style={{ width: `${Math.max(b.work_count > 0 ? 4 : 0, b.share_pct)}%` }} />
                        </div>
                        <span className="fc-dur-meta fc-num">
                          <b>{b.work_count}</b> 条 ({b.share_pct}%) · 均赞 <b>{fmtCount(b.avg_likes)}</b>
                        </span>
                      </div>
                    ))}
                  </div>
                </section>
              </>
            )}
          </div>
        ) : (
          /* ── Tasks View ── */
          <div className="fc-tasks-section">
            {tasks.length === 0 ? (
              <div className="empty fc-empty">
                <div className="fc-empty-ic"><Icon name="target" /></div>
                <b>尚未创建首页推荐流采集任务</b>
                <span>支持全部 11 个平台按登录账号分别独立采集与记录；高风险平台默认手动低频，命中风控自动暂停保护账号。</span>
                <div className="fc-empty-acts">
                  <button type="button" className="sm" onClick={() => openCreateDrawer()}>
                    <Icon name="plus" />新建推荐流任务
                  </button>
                </div>
              </div>
            ) : (() => {
              const pagedTasks = paginateSlice(tasks, taskPage, taskPageSize);
              return (
                <>
                  <div className="fc-task-list">
                    {pagedTasks.items.map(t => {
                  const pfInfo = PF_MAP[t.platform] || { short: t.platform, color: "var(--acc)" };
                  const running = runningTaskIds.has(t.id);
                  const riskTone = RISK_TONE[t.risk_level] || "info";
                  const accInvalid = Boolean(t.account_id && t.account_status && t.account_status !== "active");
                  const accInvalidText = t.account_status === "missing"
                    ? "绑定账号已删除，推荐流采集已拦截，请删除任务或重新创建"
                    : "绑定账号登录态已失效，推荐流采集已拦截，请先在「账号矩阵」重新登录";
                  const chipTone = accInvalid ? "err" : (t.enabled ? "ok" : (t.auto_paused_reason ? "err" : "muted"));
                  const chipLabel = accInvalid
                    ? (t.account_status === "missing" ? "账号已删" : "账号失效")
                    : (t.enabled ? (t.schedule_mode === "interval" ? "定时运行中" : "手动就绪") : (t.auto_paused_reason ? "风控已暂停" : "已暂停"));
                  return (
                    <div key={t.id} className={`fc-task-card ${(!t.enabled || accInvalid) ? "is-paused" : ""}`}>
                      <div className="fc-task-head">
                        <div className="fc-task-title-row">
                          <span className="fc-pf-tag" style={{ "--pf-dot": pfInfo.color }}><i></i>{pfInfo.short}</span>
                          <strong>{t.name}</strong>
                          <span className={`fc-status-chip tone-${chipTone}`}>
                            {chipLabel}
                          </span>
                          <span className={`fc-status-chip tone-${riskTone}`}>{t.risk_label}</span>
                        </div>
                        <div className="fc-task-actions">
                          <button type="button" className="sm" disabled={running} onClick={() => handleRunTask(t)}>
                            <Icon name="play" />{running ? "采集中…" : "立即采集"}
                          </button>
                          <button type="button" className="ghost sm" onClick={() => handleToggleTask(t)}>
                            {t.enabled ? "暂停" : "恢复"}
                          </button>
                          <button type="button" className="ghost sm" onClick={() => openEditDrawer(t)}>编辑</button>
                          <button type="button" className="ghost sm" onClick={() => handleDeleteTask(t)}>删除</button>
                        </div>
                      </div>

                      <div className="fc-task-meta fc-num">
                        <span style={accInvalid ? { color: "var(--danger)" } : undefined}>
                          账号：{t.account_label}{accInvalid ? (t.account_status === "missing" ? "（已删除）" : "（登录失效）") : ""}
                        </span>
                        <span>频道：{t.feed_channel}</span>
                        <span>频率：{t.schedule_mode === "interval" ? `每 ${fmtIntervalShort(t.interval_seconds)}` : "仅手动触发"}</span>
                        <span>单次上限：{t.max_items_per_run} 条</span>
                        <span>今日配额：{t.daily_run_used} / {t.daily_run_cap} 次</span>
                        <span>累计发现：{fmtCount(t.total_discovered)} 条</span>
                        <span>上次采集：{fmtShortTime(t.last_scan_at)}</span>
                        {t.next_auto_run_at && !accInvalid && <span>下次定时：{fmtShortTime(t.next_auto_run_at)}</span>}
                      </div>

                      <div className="fc-task-transport mut">{t.transport_label}</div>

                      {(accInvalid || t.auto_paused_reason || t.blocked_reason || t.last_error || t.manual_review_required) && (
                        <div className="fc-task-alert">
                          <Icon name="alert" />
                          <span>
                            {accInvalid ? accInvalidText : (t.auto_paused_reason || t.blocked_reason || t.last_error || "该账号在风控中心处于人工核验锁定")}
                            {!accInvalid && t.manual_review_required && t.account_risk_reason && !(t.auto_paused_reason || t.blocked_reason || "").includes(t.account_risk_reason.slice(0, 24))
                              ? ` · 原风控记录：${t.account_risk_reason}`
                              : ""}
                          </span>
                          {accInvalid ? (
                            <button
                              type="button"
                              className="ghost sm"
                              onClick={() => (window.CreatorHubBridge?.navigate?.("accounts", true) || window.switchTab?.("accounts", true))}
                            >
                              前往账号矩阵
                            </button>
                          ) : t.manual_review_required && (
                            <button
                              type="button"
                              className="ghost sm"
                              onClick={() => (window.CreatorHubBridge?.navigate?.("risk-control", true) || window.switchTab?.("risk-control", true))}
                            >
                              前往风控中心
                            </button>
                          )}
                          {(t.account_id > 0 || t.platform === "shipinhao") && (
                            <button
                              type="button"
                              className="ghost sm"
                              disabled={openingBrowserTaskId === t.id}
                              title={t.account_id > 0 ? "使用该账号的独立代理、指纹与登录态打开平台页（关窗自动保存登录态）" : "前往视频号微信通道设置"}
                              onClick={() => handleOpenTaskBrowser(t)}
                            >
                              {openingBrowserTaskId === t.id
                                ? "正在打开…"
                                : (t.account_id > 0 ? "打开账号环境" : "配置微信通道")}
                            </button>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
                  </div>
                  <RichPager
                    page={pagedTasks.page}
                    pages={pagedTasks.pages}
                    total={pagedTasks.total}
                    pageSize={pagedTasks.pageSize}
                    pageSizes={[8, 12, 24, 48]}
                    unitLabel="个任务"
                    ariaLabel="采集任务分页"
                    onPage={setTaskPage}
                    onPageSize={nextSize => {
                      setTaskPageSize(nextSize);
                      setTaskPage(1);
                    }}
                  />
                </>
              );
            })()}
          </div>
        )}
      </div>

      {/* ── Create / Edit Feed Task Sheet ── */}
      <Sheet
        open={editorOpen}
        title={editingTask ? "编辑推荐流采集任务" : "新建首页推荐流采集任务"}
        description="采集指定登录账号真实的首页个性化推荐流；仅保存元数据，下载完全解耦。"
        onOpenChange={setEditorOpen}
        busy={savingTask}
      >
        <form onSubmit={saveTaskForm} className="fc-form">
          <div className="wb-sheet-scroll fc-form-scroll">
            {/* Section 1: Target Platform & Account */}
            <div className="fc-form-section">
              <div className="fc-sec-title">1. 目标平台与执行账号</div>

              <div className="fc-form-row">
                <label>目标平台</label>
                <SelectBox
                  full
                  ariaLabel="目标平台"
                  value={formState.platform}
                  disabled={Boolean(editingTask)}
                  onChange={v => onFormPlatformChange(String(v))}
                  options={PLATFORMS.map(p => ({ value: p.id, label: p.name, dot: p.color }))}
                />
              </div>

              {formSpec.platform && (
                <div className={`fc-spec-box tone-${RISK_TONE[formSpec.risk_level] || "info"}`}>
                  <div className="fc-spec-head">
                    <span className="fc-spec-title">
                      <strong>{formSpec.label}</strong>
                      <span className={`fc-status-chip tone-${RISK_TONE[formSpec.risk_level] || "info"}`}>{formSpec.risk_label}</span>
                    </span>
                    <span className="fc-spec-quota fc-num">日上限 {formSpec.daily_run_cap} 次 · 最短间隔 {fmtIntervalShort(formSpec.min_interval_seconds)}</span>
                  </div>
                  <p className="fc-spec-transport">{formSpec.transport_label}</p>
                  <p className="mut fc-spec-note">{formSpec.note}</p>
                </div>
              )}

              <div className="fc-form-row">
                <label>{formState.platform === "shipinhao" ? "通道归属（本机桌面微信）" : "执行登录账号（物理隔离发布主号）"}</label>
                {formState.platform === "shipinhao" ? (
                  <SelectBox
                    full
                    ariaLabel="通道归属（本机桌面微信）"
                    value={formState.account_id}
                    disabled={Boolean(editingTask)}
                    onChange={v => setFormState(prev => ({ ...prev, account_id: String(v) }))}
                    options={[
                      { value: "0", label: "本机桌面微信通道（自动零风控被动捕获推荐流）", dot: PF_MAP.shipinhao?.color },
                    ]}
                  />
                ) : (
                  <SelectBox
                    full
                    ariaLabel="执行登录账号"
                    placeholder={formAccounts.length ? "请选择「采集小号」或「混合号」" : "当前平台暂无可用登录账号"}
                    value={formState.account_id}
                    disabled={Boolean(editingTask)}
                    onChange={v => setFormState(prev => ({ ...prev, account_id: String(v) }))}
                    options={[
                      { value: "", label: "请选择「采集小号」或「混合号」" },
                      ...formAccounts.map(a => {
                        const role = String(a.account_role || "hybrid").toLowerCase();
                        const isPub = role === "publish";
                        const disabled = isPub || a.status !== "active";
                        return {
                          value: String(a.id),
                          label: `${a.alias || a.nickname || a.douyin_id || `账号 #${a.id}`} · ${ROLE_META[role]?.label || role}${isPub ? "（发布主号已风控禁选）" : (a.status !== "active" ? "（登录失效）" : "")}`,
                          disabled,
                        };
                      }),
                    ]}
                  />
                )}
              </div>

              {(formSpec.channels || []).length > 1 ? (
                <div className="fc-form-two">
                  <div className="fc-form-row">
                    <label>推荐流频道</label>
                    <SelectBox
                      full
                      ariaLabel="推荐流频道"
                      value={formState.feed_channel}
                      disabled={Boolean(editingTask)}
                      onChange={v => setFormState(prev => ({ ...prev, feed_channel: String(v) }))}
                      options={(formSpec.channels || []).map(c => ({ value: c.value, label: c.label }))}
                    />
                  </div>
                  <div className="fc-form-row">
                    <label>任务名称（可选）</label>
                    <input
                      type="text"
                      value={formState.name}
                      onChange={e => setFormState(prev => ({ ...prev, name: e.target.value }))}
                      placeholder="留空自动按平台与账号命名"
                    />
                  </div>
                </div>
              ) : (
                <div className="fc-form-row">
                  <label>任务名称（可选）</label>
                  <input
                    type="text"
                    value={formState.name}
                    onChange={e => setFormState(prev => ({ ...prev, name: e.target.value }))}
                    placeholder="留空自动按平台与账号命名"
                  />
                </div>
              )}
            </div>

            {/* Section 2: Schedule & Risk Limits */}
            <div className="fc-form-section">
              <div className="fc-sec-title">2. 采集节奏与风控上限</div>

              <div className="fc-form-row">
                <label>采集触发方式</label>
                <div className="fc-mode-seg" role="group" aria-label="采集触发方式">
                  <button
                    type="button"
                    className={formState.schedule_mode === "manual" ? "is-active" : ""}
                    aria-pressed={formState.schedule_mode === "manual"}
                    onClick={() => setFormState(prev => ({ ...prev, schedule_mode: "manual" }))}
                  >
                    <b>仅手动启动（推荐）</b>
                    <small>风控最低，避免高频刷新洗偏推荐画像</small>
                  </button>
                  <button
                    type="button"
                    className={formState.schedule_mode === "interval" ? "is-active" : ""}
                    aria-pressed={formState.schedule_mode === "interval"}
                    onClick={() => setFormState(prev => ({ ...prev, schedule_mode: "interval" }))}
                  >
                    <b>定时自动采集</b>
                    <small>内置随机抖动、静默时段与连败自动暂停</small>
                  </button>
                </div>
              </div>

              <div className={formState.schedule_mode === "interval" ? "fc-form-two" : "fc-form-one"}>
                {formState.schedule_mode === "interval" && (
                  <div className="fc-form-row">
                    <label>定时频率（平台安全下限 {fmtIntervalShort(formSpec.min_interval_seconds)}）</label>
                    <SelectBox
                      full
                      ariaLabel="定时采集频率"
                      value={String(formState.interval_seconds)}
                      onChange={v => setFormState(prev => ({ ...prev, interval_seconds: Number(v) }))}
                      options={allowedIntervalPresets.map(p => ({ value: String(p.sec), label: `每 ${p.label}` }))}
                    />
                  </div>
                )}

                <div className="fc-form-row">
                  <label>单次采集数量上限（5 ~ {formSpec.max_items_cap || 30} 条）</label>
                  <input
                    type="number"
                    min="5"
                    max={formSpec.max_items_cap || 30}
                    value={formState.max_items_per_run}
                    onChange={e => setFormState(prev => ({ ...prev, max_items_per_run: Number(e.target.value) }))}
                  />
                </div>
              </div>
            </div>

            {/* Section 3: Collapsible Download Preferences */}
            <details className="collection-advanced fc-advanced">
              <summary>按需下载默认偏好（可选 · 采集阶段绝不自动下载）</summary>
              <div className="collection-advanced-body fc-advanced-body">
                <div className="fc-form-row">
                  <label>勾选下载画质偏好</label>
                  <SelectBox
                    full
                    ariaLabel="勾选下载画质偏好"
                    value={formState.video_quality}
                    onChange={v => setFormState(prev => ({ ...prev, video_quality: String(v) }))}
                    options={QUALITY_OPTIONS}
                  />
                </div>
                <div className="fc-form-row">
                  <label>自定义下载目录（留空用全局默认）</label>
                  <div className="dir-picker-row is-compact">
                    <input
                      type="text"
                      value={formState.download_dir}
                      onChange={e => setFormState(prev => ({ ...prev, download_dir: e.target.value }))}
                      placeholder="例如 D:\Videos\FeedWorks"
                      autoComplete="off"
                      spellCheck={false}
                    />
                    <button
                      type="button"
                      className="ghost sm dir-pick-btn"
                      title="选择外部文件夹"
                      onClick={async e => {
                        const res = await window.pickDownloadDirValue?.(formState.download_dir, {
                          title: "选择推荐流下载目录",
                          btn: e.currentTarget,
                        });
                        if (res && res.path) {
                          setFormState(prev => ({ ...prev, download_dir: res.path }));
                        }
                      }}
                    >
                      <svg aria-hidden="true"><use href="#i-folder" /></svg>
                      <span>选择</span>
                    </button>
                  </div>
                </div>
              </div>
            </details>
          </div>

          <div className="wb-sheet-footer">
            <span className="fc-sheet-hint">采下分离 · 仅保存元数据，下载由你勾选触发</span>
            <div className="fc-sheet-acts">
              <button type="button" className="ghost" disabled={savingTask} onClick={() => setEditorOpen(false)}>取消</button>
              <button type="submit" disabled={savingTask}>{savingTask ? "保存中…" : (editingTask ? "保存修改" : "创建任务")}</button>
            </div>
          </div>
        </form>
      </Sheet>

      {/* ── Per-Account Discoveries Timeline Sheet ── */}
      <Sheet
        open={Boolean(discDrawerWork)}
        title="多账号发现记录"
        description={discDrawerWork ? `${discDrawerWork.platform_label} · ${discDrawerWork.desc || discDrawerWork.item_id}` : ""}
        onOpenChange={open => { if (!open) setDiscDrawerWork(null); }}
      >
        <div className="wb-sheet-scroll fc-disc-sheet-scroll">
          {discLoading ? (
            <div className="mut" style={{ padding: 16 }}>加载发现记录中…</div>
          ) : discRecords.length === 0 ? (
            <div className="empty fc-empty"><b>暂无发现明细</b></div>
          ) : (
            <div className="fc-disc-timeline">
              {discRecords.map(d => (
                <div key={d.id} className="fc-disc-row-item">
                  <div className="fc-disc-row-top">
                    <strong>{d.account_label}</strong>
                    <span className={`fc-status-chip tone-${d.capture_mode === "passive" ? "ok" : "info"}`}>
                      {d.capture_mode === "passive" ? "本机微信被动捕获" : "主动采集"}
                    </span>
                    <span className="mut fc-num">{fmtShortTime(d.discovered_at)}</span>
                  </div>
                  <div className="fc-disc-row-sub mut fc-num">
                    <span>频道：{d.feed_channel}</span>
                    {d.position > 0 && <span>当轮顺位：第 {d.position} 条</span>}
                    {d.metrics?.like_count !== undefined && <span>当时赞：{fmtCount(d.metrics.like_count)}</span>}
                    {d.metrics?.comment_count !== undefined && <span>当时评：{fmtCount(d.metrics.comment_count)}</span>}
                    {Number(d.metrics?.play_count || 0) > 0 && <span>当时播：{fmtCount(d.metrics.play_count)}</span>}
                  </div>
                </div>
              ))}
            </div>
          )}
          {!discLoading && discMeta.total > 0 && discDrawerWork && (
            <RichPager
              compact
              page={discMeta.page}
              pages={discMeta.pages}
              total={discMeta.total}
              pageSize={discMeta.page_size}
              pageSizes={[10, 20, 50]}
              unitLabel="条发现"
              ariaLabel="发现记录分页"
              onPage={next => loadDiscoveries(discDrawerWork.id, next, discMeta.page_size)}
              onPageSize={nextSize => loadDiscoveries(discDrawerWork.id, 1, nextSize)}
            />
          )}
        </div>
        <div className="wb-sheet-footer">
          {discDrawerWork?.source_url && (
            <a className="ghost" href={discDrawerWork.source_url} target="_blank" rel="noopener noreferrer">
              <Icon name="external" />打开原作品
            </a>
          )}
          <button type="button" className="ghost" onClick={() => setDiscDrawerWork(null)}>关闭</button>
        </div>
      </Sheet>

      {/* ── Lightweight Media Preview Overlay ── */}
      {previewMedia && (
        <div className="fc-preview-backdrop" onClick={() => setPreviewMedia(null)}>
          <div className="fc-preview-dialog" onClick={e => e.stopPropagation()}>
            <div className="fc-preview-head">
              <strong>{previewMedia.work.desc || previewMedia.work.item_id}</strong>
              <button type="button" className="ghost sm icon-only" onClick={() => setPreviewMedia(null)} aria-label="关闭预览">
                <Icon name="x" />
              </button>
            </div>
            <div className="fc-preview-body">
              {previewMedia.media?.local_url ? (
                <video src={previewMedia.media.local_url} controls autoPlay playsInline className="fc-preview-video" />
              ) : (previewMedia.work?.cover_url || previewMedia.media?.cover_url) ? (
                <div className="fc-preview-fallback">
                  <img
                    src={safeThumb(previewMedia.work?.cover_url || previewMedia.media?.cover_url)}
                    alt=""
                  />
                  <div className="fc-preview-meta fc-num">
                    <span>{previewMedia.work.platform_label}</span>
                    {previewMedia.work.author_name && <span>作者：{previewMedia.work.author_name}</span>}
                    {previewMedia.work.duration > 0 && <span>时长：{fmtDuration(previewMedia.work.duration)}</span>}
                    <span>赞 {fmtOptMetric(previewMedia.work.like_count)}</span>
                    <span>评 {fmtOptMetric(previewMedia.work.comment_count)}</span>
                    {previewMedia.work.collect_count !== null && previewMedia.work.collect_count !== undefined && (
                      <span>藏 {fmtOptMetric(previewMedia.work.collect_count)}</span>
                    )}
                  </div>
                  <p className="mut">当前仅保存元数据（采下分离）；点击下方「按需下载媒体」落地后即可站内直接高清播放，或点「打开原链接」前往原平台查看。</p>
                </div>
              ) : (
                <div className="empty fc-empty"><b>无可用媒体预览</b></div>
              )}
            </div>
            <div className="fc-preview-foot">
              <button
                type="button"
                className={`ghost sm ${previewMedia.work.tracked_growth_watch_id ? "fc-tracked-btn" : ""}`}
                disabled={trackingWorkIds.has(previewMedia.work.id)}
                onClick={() => handleTrackGrowth(previewMedia.work)}
              >
                <Icon name={previewMedia.work.tracked_growth_watch_id ? "check" : "trending"} />
                {previewMedia.work.tracked_growth_watch_id ? "已在增长监控（去查看）" : "转入作品增长监控"}
              </button>
              <button type="button" className="sm" onClick={() => handleSingleDownload(previewMedia.work)}>
                <Icon name="download" />按需下载媒体
              </button>
              {previewMedia.work.source_url && (
                <a className="ghost sm" href={previewMedia.work.source_url} target="_blank" rel="noopener noreferrer">
                  <Icon name="external" />打开原链接
                </a>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
