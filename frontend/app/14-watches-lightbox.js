// 14-watches-lightbox.js — 独立弹幕监控、独立评论监控及作品图集/视频预览灯箱。
// ─── 短视频弹幕监控(独立) ───
function danmakuWatchBaseName(w) {
  return w.title || w.aweme_id || (w.sec_uid || "").slice(0, 12);
}
function populateDanmakuFacets() {
  setFacetOptions("danmaku-watch-group", "全部分组", DANMAKU_WATCHES.map(x => x.group_name));
  setFacetOptions("danmaku-watch-tag", "全部标签", DANMAKU_WATCHES.flatMap(itemTags));
  populateWatchRecordSource("danmaku");
}
const selDanmakuWatch = new Set();
const _WATCHED_COMMENT_SCANS = new Set();
const _WATCHED_DANMAKU_SCANS = new Set();
function _renderWatchScanBtnHtml(kind, id) {
  const taskKey = (kind === "danmaku" ? "danmaku_watch_scan:" : "comment_watch_scan:") + id;
  const live = window.CreatorHubProgress?.getTask?.(taskKey);
  const running = Boolean(live && ["queued", "running"].includes(live.status));
  const dataAttr = kind === "danmaku" ? `data-danmaku-scan-btn="${id}"` : `data-watch-scan-btn="${id}"`;
  const fnName = kind === "danmaku" ? `scanDanmakuWatch(${id})` : `scanWatch(${id})`;
  if (running) {
    const tip = esc(live.phase_label || "正在后台抓取中，可在右上角「活动中心」查看进度");
    return `<button class="ghost sm busy" ${dataAttr} disabled aria-busy="true" title="${tip}"><span class="spin"></span><span>后台抓取中</span></button>`;
  }
  return `<button class="ghost sm" ${dataAttr} onclick="${fnName}">立即抓取</button>`;
}
function _syncWatchScanBtnDom(kind, id, task) {
  const attr = kind === "danmaku" ? `data-danmaku-scan-btn="${id}"` : `data-watch-scan-btn="${id}"`;
  const running = Boolean(task && ["queued", "running"].includes(task.status));
  document.querySelectorAll(`button[${attr}]`).forEach(btn => {
    if (running) {
      btn.disabled = true;
      btn.classList.add("busy");
      btn.setAttribute("aria-busy", "true");
      btn.title = task.phase_label || "正在后台抓取中，可在右上角「活动中心」查看进度";
      btn.innerHTML = `<span class="spin"></span><span>后台抓取中</span>`;
    } else {
      btn.disabled = false;
      btn.classList.remove("busy");
      btn.removeAttribute("aria-busy");
      btn.removeAttribute("title");
      btn.textContent = "立即抓取";
    }
  });
}
window.addEventListener("creatorhub:progress:update", e => {
  const task = e?.detail?.task;
  if (!task) return;
  if (task.category === "comment_watch_scan") {
    const wid = Number(task.extra?.watch_id || String(task.task_key || "").split(":")[1] || 0);
    if (wid) _syncWatchScanBtnDom("comment", wid, task);
    if (_WATCHED_COMMENT_SCANS.has(task.task_key) && ["completed", "failed", "canceled", "skipped"].includes(task.status)) {
      _WATCHED_COMMENT_SCANS.delete(task.task_key);
      const r = task.extra?.result;
      if (task.status === "failed") {
        toast("评论抓取未成功：" + (task.error || task.phase_label || "未知错误"), "err", 8000);
      } else if (task.status === "skipped") {
        toast(r?.reason || task.error || task.phase_label || "本轮抓取已跳过", "info", 6000);
      } else {
        const added = r?.new_comments ?? 0;
        const suffix = (!added && r?.hint) ? `（${r.hint}）` : "";
        toast(`评论抓取完成，新增 ${added} 条${suffix}`, "ok");
      }
      if (typeof CURRENT_TAB !== "undefined" && CURRENT_TAB === "comments") {
        refreshWatches();
        refreshComments();
      }
    }
  } else if (task.category === "danmaku_watch_scan") {
    const wid = Number(task.extra?.watch_id || String(task.task_key || "").split(":")[1] || 0);
    if (wid) _syncWatchScanBtnDom("danmaku", wid, task);
    if (_WATCHED_DANMAKU_SCANS.has(task.task_key) && ["completed", "failed", "canceled", "skipped"].includes(task.status)) {
      _WATCHED_DANMAKU_SCANS.delete(task.task_key);
      const r = task.extra?.result;
      if (task.status === "failed") {
        toast("弹幕抓取未成功：" + (task.error || task.phase_label || "未知错误"), "err", 8000);
      } else if (task.status === "skipped") {
        toast(r?.reason || task.error || task.phase_label || "本轮抓取已跳过", "info", 6000);
      } else {
        toast("弹幕抓取完成，新增 " + (r?.new_danmaku ?? 0) + " 条", "ok");
      }
      if (typeof CURRENT_TAB !== "undefined" && CURRENT_TAB === "danmaku") {
        refreshDanmakuWatches();
        refreshDanmaku();
      }
    }
  }
});
const DANMAKU_WATCH_CBS = '#danmaku-watch-table input[type="checkbox"][data-id]';
function danmakuWatchToggleOne(id, on) {
  on ? selDanmakuWatch.add(id) : selDanmakuWatch.delete(id);
  const cb = document.querySelector(`#danmaku-watch-table input[type="checkbox"][data-id="${id}"]`);
  cb?.closest("tr")?.classList.toggle("is-selected", !!on);
  updateDanmakuWatchSelBar();
}
function danmakuWatchToggleAll(on) {
  document.querySelectorAll(DANMAKU_WATCH_CBS).forEach(cb => {
    const id = +cb.dataset.id; if (!id) return;
    cb.checked = !!on;
    on ? selDanmakuWatch.add(id) : selDanmakuWatch.delete(id);
    cb.closest("tr")?.classList.toggle("is-selected", !!on);
  });
  updateDanmakuWatchSelBar();
}
function danmakuWatchSelAllToggle() {
  const ids = [...document.querySelectorAll(DANMAKU_WATCH_CBS)].map(cb => +cb.dataset.id).filter(Boolean);
  const allSel = ids.length > 0 && ids.every(id => selDanmakuWatch.has(id));
  danmakuWatchToggleAll(!allSel);
}
function danmakuWatchSelClear() {
  selDanmakuWatch.clear();
  document.querySelectorAll(DANMAKU_WATCH_CBS).forEach(cb => {
    cb.checked = false;
    cb.closest("tr")?.classList.remove("is-selected");
  });
  updateDanmakuWatchSelBar();
}
function updateDanmakuWatchSelBar() {
  const n = selDanmakuWatch.size;
  const ids = [...document.querySelectorAll(DANMAKU_WATCH_CBS)].map(cb => +cb.dataset.id).filter(Boolean);
  const selectedInView = ids.filter(id => selDanmakuWatch.has(id)).length;
  const allSel = ids.length > 0 && selectedInView === ids.length;
  const countEl = $("danmaku-watch-selcount"), bar = $("danmaku-watch-selbar");
  if (countEl) {
    countEl.textContent = (n && selectedInView !== n)
      ? `已选 ${n} 项（当前视图 ${selectedInView} 项）`
      : `已选 ${n} 项`;
  }
  if (bar) bar.style.display = n ? "inline-flex" : "none";
  const barWrap = bar?.closest?.(".wb-bulk-bar");
  if (barWrap) barWrap.hidden = !n;
  const btn = $("danmaku-watch-selall-btn");
  if (btn) { btn.textContent = allSel ? "取消全选" : "全选"; btn.disabled = ids.length === 0; }
  const sa = $("danmaku-watch-selall");
  if (sa) { sa.checked = allSel; sa.indeterminate = selectedInView > 0 && !allSel; sa.disabled = ids.length === 0; }
}
async function danmakuWatchBatchDelete() {
  if (!selDanmakuWatch.size) return;
  const ids = [...selDanmakuWatch];
  const btn = evtBtn();
  if (!await uiConfirm({
    title: "批量删除弹幕监控",
    message: `确认删除选中的 ${ids.length} 个弹幕监控配置吗？已抓取的弹幕记录会保留，并标注原任务已删除。`,
    okText: "删除",
    danger: true,
  })) return;
  await withBusy(btn, "删除中", async () => {
    try {
      const r = await api("/api/danmaku-watches/batch-delete", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids, with_records: false }),
      });
      toast(`已删除 ${r.deleted || 0} 个弹幕监控，弹幕记录已保留`, "ok");
      selDanmakuWatch.clear();
      await refreshDanmakuWatches();
      await refreshDanmaku(true);
    } catch (e) { toast("批量删除失败:" + e.message, "err"); }
  });
}
function _watchAccountMeta(w, requiredPlatforms) {
  const acc = w.account_id ? ACCOUNTS.find(a => a.id === w.account_id) : null;
  const status = w.account_id
    ? (w.account_status || (acc ? acc.status : "missing"))
    : "";
  const nickname = (acc && acc.nickname) || w.account_nickname || "";
  const invalid = Boolean(w.account_id && status && status !== "active");
  const missingRequired = !w.account_id && Array.isArray(requiredPlatforms) && requiredPlatforms.includes(w.platform);
  const blocked = invalid || missingRequired;
  const invalidReason = status === "missing" ? "账号已删除" : "登录失效";
  let accTag = "";
  if (w.account_id && invalid) {
    accTag = `<div class="ic-text" style="font-size:11.5px;margin-top:2px;color:var(--danger)" title="绑定账号登录态已失效或已删除，自动采集已拦截，请先重新登录或在「编辑」中更换账号">${ic("i-info")}账号:${esc(nickname || "#" + w.account_id)} · ${invalidReason}</div>`;
  } else if (w.account_id && nickname) {
    accTag = `<div class="mut" style="font-size:11.5px;margin-top:2px">账号:${esc(nickname)}</div>`;
  } else if (missingRequired) {
    accTag = `<div class="ic-text" style="font-size:11.5px;margin-top:2px;color:var(--danger)">${ic("i-info")}未绑定账号</div>`;
  }
  const statusPill = (w.enabled && blocked)
    ? `<span class="pill invalid" title="绑定账号登录态已失效或未绑定，已暂停自动采集，请先重新登录或更换账号">${missingRequired ? "未绑账号" : (status === "missing" ? "账号已删" : "账号失效")}</span>`
    : `<span class="pill ${w.enabled ? "active" : "paused"}">${w.enabled ? "监控中" : "已暂停"}</span>`;
  return { accTag, statusPill, blocked };
}
function danmakuWatchRow(w) {
  const base = esc(danmakuWatchBaseName(w));
  const source = w.mode === "creator" ? "创作中心" : "公开视频";
  const error = w.last_error
    ? ' <span class="warn-ic" title="' + esc(w.last_error) + '">' + ic("i-info") + "</span>" : "";
  const avatar = w.avatar
    ? '<img class="avatar" src="' + esc(safeMediaUrl(w.avatar)) + '" referrerpolicy="no-referrer">' : "";
  const alias = w.alias ? '<div class="alias-line">' + esc(w.alias) + "</div>" : "";
  const { accTag, statusPill, blocked } = _watchAccountMeta(w, w.mode === "creator" ? ["douyin"] : []);
  const interval = w.interval_seconds
    ? monitorIntervalText(w.interval_seconds)
    : "跟随全局" + (w.effective_interval_seconds ? "（" + monitorIntervalText(w.effective_interval_seconds) + "）" : "");
  const scope = w.kind === "user"
    ? '<div class="mut" style="font-size:11px;margin-top:2px">' +
      (w.recent_works ? "近 " + w.recent_works + " 个" : "全局 " + (w.effective_recent_works || "") + " 个") +
      " · " + (w.recent_days ? "近 " + w.recent_days + " 天" : "全局 " + (w.effective_recent_days || "") + " 天") +
      "</div>" : "";
  const selected = selDanmakuWatch.has(w.id);
  return '<tr' + (selected ? ' class="is-selected"' : '') + '>' +
    '<td class="task-check-cell"><label class="task-selection" title="选择此弹幕监控"><input type="checkbox" data-id="' + w.id + '" aria-label="选择弹幕监控 ' + base + '" onchange="danmakuWatchToggleOne(' + w.id + ', this.checked)"' + (selected ? ' checked' : '') + '></label></td>' +
    '<td><div class="user-cell">' + avatar + '<div><span title="' + base + '">' + base + "</span>" + alias + accTag + scope + monitorNotifyRowBadge(w) + "</div></div></td>" +
    "<td>" + metaChips(w) + "</td>" +
    "<td>" + (w.kind === "video" ? "单条视频" : "账号作品") + ' · <span class="mut">' + source + "</span></td>" +
    `<td class="num"><button type="button" class="ghost sm monitor-record-link" data-danmaku-records="${w.id}" onclick="showWatchRecords('danmaku',${w.id})">查看记录 <span>${fmtNum(w.danmaku_count || 0)}</span></button></td>` +
    '<td class="num">' + interval + "</td>" +
    '<td class="mut">' + (w.last_scan_at ? new Date(w.last_scan_at + "Z").toLocaleString() : "—") + error + (blocked ? "" : autoRunHint(w.next_auto_run_at)) + "</td>" +
    "<td>" + statusPill + "</td>" +
    '<td class="acttd">' +
      _renderWatchScanBtnHtml("danmaku", w.id) +
      '<button class="ghost sm" onclick="editDanmakuWatch(' + w.id + ')">编辑</button>' +
      '<button class="ghost sm" onclick="toggleDanmakuWatch(' + w.id + ", " + (!w.enabled) + ')">' +
        (w.enabled ? "暂停" : "启用") + "</button>" +
      '<button class="ghost sm danger" onclick="delDanmakuWatch(' + w.id + ')">' +
        ic("i-trash") + "删除</button></td></tr>";
}
function renderDanmakuWatchRows() {
  const group = $("danmaku-watch-group") ? $("danmaku-watch-group").value : "";
  const tag = $("danmaku-watch-tag") ? $("danmaku-watch-tag").value : "";
  const status = $("danmaku-watch-status") ? $("danmaku-watch-status").value : "";
  const query = (($("danmaku-watch-search") && $("danmaku-watch-search").value) || "").trim().toLocaleLowerCase();
  const rows = DANMAKU_WATCHES.filter(w => {
    if (!matchesMeta(w, group, tag)) return false;
    if (status === "enabled" && !w.enabled) return false;
    if (status === "paused" && w.enabled) return false;
    if (status === "error" && !w.last_error) return false;
    if (!query) return true;
    return [danmakuWatchBaseName(w), w.alias, w.group_name, ...itemTags(w)]
      .join(" ").toLocaleLowerCase().includes(query);
  });
  if ($("danmaku-watch-filter-count")) {
    $("danmaku-watch-filter-count").textContent =
      "显示 " + rows.length + " / " + DANMAKU_WATCHES.length;
  }
  $("danmaku-watch-table").innerHTML = rows.map(danmakuWatchRow).join("") ||
    empty(9, "没有匹配的弹幕监控", "i-msg",
          DANMAKU_WATCHES.length ? "调整筛选条件" : "添加目标后，在这里查看弹幕监控状态。", DANMAKU_WATCHES.length ? "" : "danmaku");
  updateDanmakuWatchSelBar();
}
async function addDanmakuWatch() {
  const btn = evtBtn() || document.querySelector('button[onclick="addDanmakuWatch()"]');
  if (btn?.disabled) return;
  await withBusy(btn, "识别中", async () => {
  const normalizedTarget = await normalizeDanmakuTarget(null, { quiet: true, toastErrors: true });
  if (normalizedTarget === null) return;
  const url = $("d-w-url").value.trim();
  if (!url) { toast("请粘贴视频链接 / 账号主页 / aweme_id", "err"); return; }
  const mode = $("d-w-mode").value;
  if (mode === "creator" && !$("d-w-acc").value) {
    toast("创作中心模式需要选择创作者账号", "err"); return;
  }
  $("d-w-msg").textContent = "解析中…";
  await withBusy(btn, "解析中", async () => {
    try {
      await api("/api/danmaku-watches", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          url_or_id: url, platform: PLATFORM, kind: $("d-w-kind").value, mode: PLATFORM === "douyin" ? mode : "public",
          account_id: $("d-w-acc").value ? +$("d-w-acc").value : null,
          interval_seconds: monitorIntervalSeconds("d-w-interval"),
          recent_works: +$("d-w-recent").value, recent_days: +$("d-w-days").value,
          max_scrolls: +$("d-w-depth").value, alias: $("d-w-alias").value.trim(),
          time_start_ms: Math.round(Math.max(0, +$("d-w-time-start").value || 0) * 1000),
          time_end_ms: Math.round(Math.max(0, +$("d-w-time-end").value || 0) * 1000),
          probe_step_seconds: +$("d-w-probe-step").value || 0,
          include_keywords: parseDanmakuKeywords($("d-w-include").value),
          exclude_keywords: parseDanmakuKeywords($("d-w-exclude").value),
          min_text_length: Math.max(0, +$("d-w-min-len").value || 0),
          max_text_length: Math.max(0, +$("d-w-max-len").value || 0),
          min_like_count: Math.max(0, +$("d-w-min-like").value || 0),
          max_records_per_scan: Math.max(0, +$("d-w-scan-cap").value || 0),
          max_records_total: Math.max(0, +$("d-w-total-cap").value || 0),
          group_name: getMetaValue("d-w-group").trim(),
          tags: parseTags(getMetaValue("d-w-tags")),
          ...readMonitorNotifyEditor("d-w-notify-cfg"),
        }),
      });
      ["d-w-url", "d-w-alias", "d-w-include", "d-w-exclude"].forEach(id => $(id).value = "");
      ["d-w-time-start", "d-w-time-end", "d-w-min-len", "d-w-max-len", "d-w-min-like", "d-w-scan-cap", "d-w-total-cap"].forEach(id => $(id).value = "0");
      setMetaValue("d-w-group", ""); setMetaValue("d-w-tags", "");
      resetMonitorNotifyEditor("d-w-notify-cfg", "danmaku");
      resetDanmakuTargetState();
      $("d-w-msg").textContent = "已添加 ✓";
      toast("已开始监控弹幕", "ok");
      globalThis.CreatorHubWorkbench?.completed?.("danmaku");
    } catch (e) {
      $("d-w-msg").textContent = "失败: " + e.message;
      toast("添加失败:" + e.message, "err");
    }
  });
  refreshDanmakuWatches();
  });
}
async function refreshDanmakuWatches() {
  if (typeof initInlineMonitorNotifyEditors === "function") initInlineMonitorNotifyEditors();
  const isCurrent = beginViewRequest("danmaku-watches");
  if (!["douyin", "bilibili"].includes(PLATFORM)) {
    DANMAKU_WATCHES = [];
    if ($("tb-danmaku")) $("tb-danmaku").textContent = "0";
    return;
  }
  const rows = await api("/api/danmaku-watches?platform=" + encodeURIComponent(PLATFORM));
  if (!isCurrent()) return;
  DANMAKU_WATCHES = rows;
  pruneSel(selDanmakuWatch, rows.map(w => w.id));
  populateDanmakuFacets();
  if ($("tb-danmaku")) $("tb-danmaku").textContent = rows.length;
  renderDanmakuWatchRows();
}
function onDanmakuSrc() {
  DANMAKU_SRC = $("danmaku-src").value;
  refreshDanmaku(true);
}
async function editDanmakuWatch(id) {
  const item = DANMAKU_WATCHES.find(x => x.id === id);
  if (!item) return;
  const intervalOptions = monitorIntervalOptions(item.interval_seconds || 0, true);
  const recentOptions = numericSelectOptions(item.recent_works || 0, [
    [0, "跟随全局设置"], [3, "最近 3 个作品"], [5, "最近 5 个作品"],
    [10, "最近 10 个作品"], [20, "最近 20 个作品"], [50, "最近 50 个作品"],
  ]);
  const dayOptions = numericSelectOptions(item.recent_days || 0, [
    [0, "跟随全局设置"], [3, "最近 3 天"], [7, "最近 7 天"],
    [14, "最近 14 天"], [30, "最近 30 天"], [90, "最近 90 天"],
  ]);
  const depthOptions = numericSelectOptions(item.max_scrolls || 0, [
    [0, "跟随全局设置"], [3, "浅层"], [6, "标准"], [12, "深度"], [20, "最大"],
  ]);
  const probeOptions = numericSelectOptions(item.probe_step_seconds || 0, [
    [0, "跟随全局设置"], [0.5, "每 0.5 秒"], [1, "每 1 秒"], [2, "每 2 秒"], [5, "每 5 秒"],
  ], " 秒");
  const isUserKind = item.kind === "user";
  const showProbe = item.platform === "douyin" && item.mode !== "creator";
  const value = await new Promise(res => {
    _uiResolve = res; _uiCancelVal = null;
    _uiGetVal = () => ({
      interval_seconds: monitorIntervalSeconds("edw-interval"),
      recent_works: $("edw-recent") ? +$("edw-recent").value : (item.recent_works || 0),
      recent_days: $("edw-days") ? +$("edw-days").value : (item.recent_days || 0),
      max_scrolls: +$("edw-depth").value,
      time_start_ms: Math.round(Math.max(0, +$("edw-start").value || 0) * 1000),
      time_end_ms: Math.round(Math.max(0, +$("edw-end").value || 0) * 1000),
      probe_step_seconds: $("edw-probe") ? (+$("edw-probe").value || 0) : (item.probe_step_seconds || 0),
      include_keywords: parseDanmakuKeywords($("edw-include").value),
      exclude_keywords: parseDanmakuKeywords($("edw-exclude").value),
      min_text_length: Math.max(0, +$("edw-min-len").value || 0),
      max_text_length: Math.max(0, +$("edw-max-len").value || 0),
      min_like_count: Math.max(0, +$("edw-min-like").value || 0),
      max_records_per_scan: Math.max(0, +$("edw-scan-cap").value || 0),
      max_records_total: Math.max(0, +$("edw-total-cap").value || 0),
      ...readMonitorNotifyEditor("edw-notify-cfg"),
    });
    $("ui-body").innerHTML = `
      <fieldset class="monitor-config-group"><legend>扫描范围</legend>
        <div class="row">
          <div><label class="field" for="edw-start">视频内起点(秒)</label><input id="edw-start" type="number" min="0" step="0.1" value="${(item.time_start_ms || 0) / 1000}"></div>
          <div><label class="field" for="edw-end">视频内终点(秒)</label><input id="edw-end" type="number" min="0" step="0.1" value="${(item.time_end_ms || 0) / 1000}"></div>
          ${showProbe ? `<div><label class="field" for="edw-probe">时间轴扫描步长</label><select id="edw-probe">${probeOptions}</select></div>` : ""}
          <div><label class="field" for="edw-interval">检查频率</label><select id="edw-interval">${intervalOptions}</select></div>
        </div>
      </fieldset>
      <fieldset class="monitor-config-group"><legend>${isUserKind ? "账号模式与容量" : "抓取深度与容量"}</legend>
        <div class="row">
          ${isUserKind ? `<div><label class="field" for="edw-recent">近期作品数</label><select id="edw-recent">${recentOptions}</select></div>
          <div><label class="field" for="edw-days">作品时间范围</label><select id="edw-days">${dayOptions}</select></div>` : ""}
          <div><label class="field" for="edw-depth">${item.mode === "creator" ? "创作中心翻页深度" : "弹幕加载轮次"}</label><select id="edw-depth">${depthOptions}</select></div>
        </div>
        <div class="row">
          <div><label class="field" for="edw-scan-cap">单轮入库上限</label><input id="edw-scan-cap" type="number" min="0" value="${item.max_records_per_scan || 0}"></div>
          <div><label class="field" for="edw-total-cap">总保留上限</label><input id="edw-total-cap" type="number" min="0" value="${item.max_records_total || 0}"></div>
          <div><label class="field" for="edw-min-like">最少点赞数</label><input id="edw-min-like" type="number" min="0" value="${item.min_like_count || 0}"></div>
        </div>
      </fieldset>
      <fieldset class="monitor-config-group"><legend>内容过滤</legend>
        <div class="row">
          <div><label class="field" for="edw-min-len">最短文本长度</label><input id="edw-min-len" type="number" min="0" max="200" value="${item.min_text_length || 0}"></div>
          <div><label class="field" for="edw-max-len">最长文本长度</label><input id="edw-max-len" type="number" min="0" max="200" value="${item.max_text_length || 0}"></div>
        </div>
        <div><label class="field" for="edw-include">包含关键词</label><input id="edw-include" value="${esc((item.include_keywords || []).join(","))}" placeholder="逗号分隔，命中任一项才保留"></div>
        <div><label class="field" for="edw-exclude">排除关键词</label><input id="edw-exclude" value="${esc((item.exclude_keywords || []).join(","))}" placeholder="逗号分隔，命中任一项则丢弃"></div>
      </fieldset>
      <fieldset class="monitor-config-group"><legend>通知渠道与推送内容</legend>
        <div id="edw-notify-cfg"></div>
      </fieldset>`;
    mountMonitorNotifyEditor("edw-notify-cfg", "danmaku", item);
    setupMonitorInterval("edw-interval", item.interval_seconds || 0, true);
    ["edw-interval", "edw-recent", "edw-days", "edw-depth", "edw-probe"].forEach(key => {
      const el = $(key); if (el) enhanceSelect(el);
    });
    if ($("edw-recent")) $("edw-recent").value = String(item.recent_works || 0);
    if ($("edw-days")) $("edw-days").value = String(item.recent_days || 0);
    $("edw-depth").value = String(item.max_scrolls || 0);
    if ($("edw-probe")) $("edw-probe").value = String(item.probe_step_seconds || 0);
    ["edw-interval", "edw-recent", "edw-days", "edw-depth", "edw-probe"].forEach(key => {
      const el = $(key); if (el && el._csSync) el._csSync();
    });
    _uiOpen("编辑弹幕监控", "监控对象保持不变。调整抓取范围、过滤条件和容量上限。", {
      okText: "保存修改", wide: true, icon: "i-captions",
      submit: value => api("/api/danmaku-watches/" + id, {
        method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(value),
      }),
    });
  });
  if (value === null) return;
  toast("弹幕监控配置已更新", "ok"); refreshDanmakuWatches(); refreshDanmaku();
}
async function scanDanmakuWatch(id) {
  const btn = evtBtn();
  if (btn?.disabled) return;
  const restore = btnLoading(btn, "发起中");
  let queuedBg = false;
  try {
    const result = await api("/api/danmaku-watches/" + id + "/scan-now?async_mode=true", {
      method: "POST",
      quiet: true,
    });
    if (result && result.async && result.queued) {
      queuedBg = true;
      if (result.task_key) _WATCHED_DANMAKU_SCANS.add(result.task_key);
      _syncWatchScanBtnDom("danmaku", id, {
        status: "running",
        phase_label: "正在后台加载视频弹幕…",
      });
      toast(
        result.already_running
          ? "该弹幕监控已在后台抓取中，可在右上角「活动中心」查看进度"
          : "已转入后台抓取弹幕，可在右上角「活动中心」查看实时进度",
        "info",
        4200,
      );
      return;
    }
    toast("弹幕抓取完成，新增 " + (result.new_danmaku ?? 0) + " 条", "ok");
    refreshDanmakuWatches();
    refreshDanmaku();
  } catch (e) {
    toast("抓取失败:" + e.message, "err");
  } finally {
    if (!queuedBg) restore();
  }
}
async function toggleDanmakuWatch(id, on) {
  try {
    await api("/api/danmaku-watches/" + id, {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled: on }),
    });
    refreshDanmakuWatches();
  } catch (e) { toast("操作失败:" + e.message, "err"); }
}
async function delDanmakuWatch(id) {
  if (!await uiConfirm({ title: "删除弹幕监控", message: "仅删除该监控配置，已抓取的弹幕记录会保留，并标注原任务已删除。",
                         okText: "删除", danger: true })) return;
  try {
    await api("/api/danmaku-watches/" + id + "?with_records=false", { method: "DELETE" });
    selDanmakuWatch.delete(id);
    toast("监控已删除，弹幕记录已保留", "ok"); await refreshDanmakuWatches(); await refreshDanmaku(true);
  } catch (e) { toast("删除失败:" + e.message, "err"); }
}
function danmakuTime(ms) {
  const value = Math.max(0, Math.floor(ms || 0));
  const sec = Math.floor(value / 1000);
  const base = Math.floor(sec / 60) + ":" + String(sec % 60).padStart(2, "0");
  const fraction = value % 1000;
  return fraction ? base + "." + String(fraction).padStart(3, "0") : base;
}
function danmakuCapturedAt(value) {
  if (!value) return "—";
  const raw = String(value);
  const d = new Date(/[zZ]$/.test(raw) ? raw : raw + "Z");
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleString() + "." + String(d.getMilliseconds()).padStart(3, "0");
}
function renderDanmakuPager(meta) {
  const pager = $("danmaku-pager");
  if (!pager) return;
  const total = Math.max(0, Number(meta && meta.total || 0));
  const pageSize = Math.max(1, Number(meta && meta.page_size || DANMAKU_PAGE_SIZE));
  const pages = Math.max(1, Number(meta && meta.pages || Math.ceil(total / pageSize) || 1));
  const page = Math.max(1, Number(meta && meta.page || DANMAKU_PAGE));
  DANMAKU_TOTAL = total;
  DANMAKU_PAGE_SIZE = pageSize;
  DANMAKU_PAGE = page;
  if ($("danmaku-page-size")) { $("danmaku-page-size").value = String(pageSize); $("danmaku-page-size")._csSync?.(); }
  if ($("danmaku-page-input")) {
    $("danmaku-page-input").value = String(page);
    $("danmaku-page-input").max = String(pages);
  }
  $("danmaku-page-info").textContent = "第 " + page + " / " + pages + " 页 · 共 " + fmtNum(total) + " 条";
  if ($("danmaku-first")) $("danmaku-first").disabled = page <= 1;
  $("danmaku-prev").disabled = page <= 1;
  $("danmaku-next").disabled = page >= pages;
  if ($("danmaku-last")) $("danmaku-last").disabled = page >= pages;
  pager.hidden = total === 0;
}
async function refreshDanmaku(resetPage = false) {
  const isCurrent = beginViewRequest("danmaku");
  if (!["douyin", "bilibili"].includes(PLATFORM) || !$("danmaku-table")) return;
  const load = prepareWatchRecordLoad("danmaku", resetPage); if (!load) return;
  const params = new URLSearchParams({
    platform: PLATFORM, page: String(DANMAKU_PAGE),
    page_size: String(DANMAKU_PAGE_SIZE), paginate: "true",
  });
  if (DANMAKU_SRC) params.set("watch_id", DANMAKU_SRC);
  for (const [key, value] of Object.entries(load.bounds)) params.set(key, value);
  const query = ($("danmaku-query") && $("danmaku-query").value || "").trim();
  const start = +(($('danmaku-time-start') && $('danmaku-time-start').value) || 0);
  const end = +(($('danmaku-time-end') && $('danmaku-time-end').value) || 0);
  if (query) params.set("q", query);
  if (start > 0) params.set("min_video_time_ms", String(Math.round(start * 1000)));
  if (end > 0) params.set("max_video_time_ms", String(Math.round(end * 1000)));
  params.set("sort", ($("danmaku-sort") && $("danmaku-sort").value) || "captured_desc");
  let payload;
  try { payload = await api("/api/danmaku?" + params.toString()); }
  catch (e) { if (isCurrent()) watchRecordLoadError("danmaku", e, load.clear); return; }
  if (!isCurrent()) return;
  const meta = Array.isArray(payload)
    ? { items: payload, total: payload.length, page: 1, page_size: DANMAKU_PAGE_SIZE,
        pages: Math.max(1, Math.ceil(payload.length / DANMAKU_PAGE_SIZE)) }
    : (payload || {});
  const pages = Math.max(1, Number(meta.pages || 1));
  if (DANMAKU_PAGE > pages) {
    DANMAKU_PAGE = pages;
    return refreshDanmaku();
  }
  const rows = Array.isArray(meta.items) ? meta.items : [];
  cacheWatchRecordSources("danmaku", meta, rows);
  if ($("danmaku-filter-count")) {
    $("danmaku-filter-count").textContent = `显示 ${rows.length} / ${Number(meta.total || rows.length)}`;
  }
  $("danmaku-table").innerHTML = rows.map(r => '<tr>' +
    '<td class="watch-record-main"><div class="watch-record-text">' + esc(r.text || "") + "</div>" + watchRecordSourceMarkup("danmaku", r) + "</td>" +
    '<td class="mut watch-record-user" data-label="用户" title="' + esc(r.user_id || "") + '">' +
      esc(r.user_nickname || (r.user_id ? "用户 ID " + r.user_id : "用户")) + "</td>" +
    '<td class="num watch-record-point" data-label="视频内时间"><code>' + danmakuTime(r.video_time_ms) + "</code></td>" +
    '<td class="watch-record-channel" data-label="获取渠道">' + (r.source === "creator" ? "创作中心" : r.source === "public" ? "播放页" : "未记录") + "</td>" +
    '<td class="watch-record-time">' + watchRecordTimeMarkup("danmaku", r) + "</td>" +
    '<td class="acttd watch-record-actions"><button class="ghost sm danger" onclick="deleteDanmaku(' + r.id + ')" aria-label="删除这条弹幕">' +
      ic("i-trash") + "删除</button></td></tr>").join("") ||
    empty(6, "暂无弹幕", "i-msg", "添加弹幕监控后，带视频时间点的弹幕会显示在这里");
  renderDanmakuPager(meta);
}
function danmakuPageCount() {
  return Math.max(1, Math.ceil(DANMAKU_TOTAL / DANMAKU_PAGE_SIZE));
}
function goDanmakuPage(page) {
  const pages = danmakuPageCount();
  const target = page <= 0 ? pages : Math.min(pages, Math.max(1, Math.round(Number(page) || 1)));
  if (target === DANMAKU_PAGE) return;
  DANMAKU_PAGE = target;
  refreshDanmaku();
}
function changeDanmakuPage(delta) {
  goDanmakuPage(DANMAKU_PAGE + Number(delta || 0));
}
function jumpDanmakuPage() {
  const input = $("danmaku-page-input");
  const value = input ? Number(input.value) : 1;
  if (!Number.isFinite(value) || value < 1) {
    if (input) { input.value = String(DANMAKU_PAGE); input.focus(); }
    return;
  }
  goDanmakuPage(value);
}
function handleDanmakuPageInput(event) {
  if (event && event.key === "Enter") {
    event.preventDefault();
    jumpDanmakuPage();
  }
}
function setDanmakuPageSize() {
  const value = +(($('danmaku-page-size') && $('danmaku-page-size').value) || 10);
  DANMAKU_PAGE_SIZE = [10, 20, 50, 100, 200].includes(value) ? value : 10;
  DANMAKU_PAGE = 1;
  refreshDanmaku();
}
async function deleteDanmaku(id) {
  if (!await uiConfirm({ title: "删除弹幕记录", message: "确认删除这条弹幕记录吗？", okText: "删除", danger: true })) return;
  try { await api("/api/danmaku/" + id, { method: "DELETE" }); toast("弹幕记录已删除", "ok"); refreshDanmaku(); }
  catch (e) { toast("删除失败:" + e.message, "err"); }
}
async function clearDanmaku() {
  if (!await uiConfirm({ title: "清空弹幕", message: "清空所有弹幕记录?",
                         okText: "清空", danger: true })) return;
  try {
    const result = await api("/api/danmaku?platform=" + encodeURIComponent(PLATFORM), { method: "DELETE" });
    toast("已清空 " + result.deleted + " 条弹幕", "ok");
    refreshDanmaku(); refreshDanmakuWatches();
  } catch (e) { toast("清空失败:" + e.message, "err"); }
}

// ─── 评论监控(独立) ───
const SRC = { public: "公开", creator: "创作中心" };
let _WATCH_BATCH_MODE = false;
function _formatCommentAgeBadge(mins) {
  const m = Number(mins || 0);
  if (!Number.isFinite(m) || m <= 0) return "";
  if (m % 1440 === 0) return `${m / 1440}天内`;
  if (m % 60 === 0) return `${m / 60}小时内`;
  return `${m}分钟内`;
}
function _watchFilterSummaryHtml(w) {
  const parts = [];
  if (w.baseline_only) parts.push("首扫基线");
  const ageText = _formatCommentAgeBadge(w.max_comment_age_minutes);
  if (ageText) parts.push(ageText);
  if (w.comment_scope === "top_only") parts.push("仅主评");
  else if (w.comment_scope === "reply_only") parts.push("仅回复");
  if (w.exclude_author_self) parts.push("排作者");
  const inc = Array.isArray(w.include_keywords) ? w.include_keywords : [];
  const exc = Array.isArray(w.exclude_keywords) ? w.exclude_keywords : [];
  if (inc.length) parts.push(`含词(${inc.length})`);
  if (exc.length) parts.push(`排词(${exc.length})`);
  if (!parts.length) return "";
  const fullTip = [
    w.baseline_only ? "首次扫描仅建立基线" : "",
    ageText ? `仅保留发表于 ${ageText} 的评论` : "",
    w.comment_scope === "top_only" ? "仅采集一级主评论" : (w.comment_scope === "reply_only" ? "仅采集二级回复" : ""),
    w.exclude_author_self ? "排除作者本人评论/回复" : "",
    inc.length ? `包含关键词：${inc.join("、")}` : "",
    exc.length ? `排除关键词：${exc.join("、")}` : "",
  ].filter(Boolean).join(" · ");
  return `<div class="mut" style="font-size:11px;margin-top:2px" title="${esc(fullTip)}">过滤：${esc(parts.join(" · "))}</div>`;
}
function toggleWatchBatchMode(force) {
  _WATCH_BATCH_MODE = typeof force === "boolean" ? force : !_WATCH_BATCH_MODE;
  const singleWrap = $("w-single-wrap"), batchWrap = $("w-batch-wrap"), btn = $("w-batch-toggle");
  const aliasInput = $("w-alias"), feedback = $("w-url-feedback");
  if (singleWrap) singleWrap.hidden = _WATCH_BATCH_MODE;
  if (batchWrap) batchWrap.hidden = !_WATCH_BATCH_MODE;
  if (btn) {
    btn.classList.toggle("is-active", _WATCH_BATCH_MODE);
    const label = btn.querySelector("span");
    if (label) label.textContent = _WATCH_BATCH_MODE ? "返回单条输入" : "多行批量导入";
  }
  if (aliasInput) {
    aliasInput.disabled = _WATCH_BATCH_MODE;
    if (_WATCH_BATCH_MODE) aliasInput.value = "";
    aliasInput.placeholder = _WATCH_BATCH_MODE ? "批量导入时跳过管理别名" : "如：618活动评论";
  }
  if (feedback) {
    feedback.textContent = _WATCH_BATCH_MODE
      ? "每行一条链接、分享文案或 ID（最多 100 条），共用下方账号、频率、过滤与通知配置，重复项自动跳过"
      : "支持完整分享文案、作品链接、创作者主页、平台短链或 ID";
  }
  if (_WATCH_BATCH_MODE) $("w-urls-batch")?.focus();
  else $("w-url")?.focus();
}
function _readWatchFilterForm() {
  return {
    baseline_only: ($("w-baseline-only")?.value || "0") === "1",
    max_comment_age_minutes: Math.max(0, +($("w-max-age")?.value || 0) || 0),
    comment_scope: $("w-comment-scope")?.value || "all",
    exclude_author_self: Boolean($("w-exclude-author")?.checked),
    include_keywords: parseDanmakuKeywords($("w-include-keywords")?.value || ""),
    exclude_keywords: parseDanmakuKeywords($("w-exclude-keywords")?.value || ""),
  };
}
async function addWatch() {
  const btn = evtBtn() || document.querySelector('button[onclick="addWatch()"]');
  if (btn?.disabled) return;
  const kind = $("w-kind").value;
  const mode = PLATFORM === "douyin" && kind !== "video" ? $("w-mode").value : "public";
  if (mode === "creator" && !$("w-acc").value) {
    toast("创作中心模式必须选择一个已完成创作者登录的抖音账号", "err"); return;
  }
  if (WATCH_ACCOUNT_REQUIRED.includes(PLATFORM) && !$("w-acc").value) {
    const platformName = PF_NAME[PLATFORM] || "当前平台";
    const available = ACCOUNTS.filter(a => a.status === "active" && (a.has_storage || a.has_creator));
    if (!available.length) { toast("请先在「账号矩阵」里完成" + platformName + "登录", "err"); switchTab("accounts"); return; }
    toast(platformName + "评论监控必须选择一个已登录账号", "err"); return;
  }
  let intervalSeconds;
  try { intervalSeconds = monitorIntervalSeconds("w-interval"); }
  catch (e) { toast(e.message, "err"); return; }
  const filterFields = _readWatchFilterForm();

  if (_WATCH_BATCH_MODE) {
    const rawLines = [...new Set(
      ($("w-urls-batch")?.value || "").split(/\r?\n/).map(s => s.trim()).filter(Boolean)
    )];
    if (!rawLines.length) {
      toast("请在文本框内每行粘贴一个作品链接、主页链接或 ID", "err");
      $("w-urls-batch")?.focus();
      return;
    }
    if (rawLines.length > 100) {
      toast(`单次批量导入最多 100 条（当前 ${rawLines.length} 条），请分批提交`, "err");
      return;
    }
    $("w-msg").textContent = `正在批量解析 ${rawLines.length} 条目标…`;
    await withBusy(btn, "批量导入中", async () => {
      try {
        const r = await api("/api/comment-watches/batch", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            url_or_ids: rawLines,
            platform: PLATFORM, kind, mode,
            account_id: PLATFORM === "shipinhao" ? null : ($("w-acc").value ? +$("w-acc").value : null),
            interval_seconds: intervalSeconds,
            recent_works: kind === "video" ? 0 : +$("w-recent").value,
            recent_days: kind === "video" ? 0 : +$("w-days").value,
            max_scrolls: +$("w-depth").value,
            ...filterFields,
            group_name: getMetaValue("w-group").trim(),
            tags: parseTags(getMetaValue("w-tags")),
            ...readMonitorNotifyEditor("w-notify-cfg"),
          }),
        });
        const created = Number(r.created || 0);
        const dup = Number(r.skipped_duplicate || 0);
        const failed = Number(r.failed || 0);
        const failedInputs = Array.isArray(r.errors) ? r.errors.map(e => e.input).filter(Boolean) : [];
        if ($("w-urls-batch")) $("w-urls-batch").value = failed > 0 ? failedInputs.join("\n") : "";
        const summary = `新增 ${created} 条` + (dup ? `，跳过重复 ${dup} 条` : "") + (failed ? `，失败 ${failed} 条` : "");
        $("w-msg").textContent = summary;
        const firstErr = failed > 0 && r.errors?.[0]?.error ? `（首个失败原因：${r.errors[0].error}）` : "";
        toast(`批量导入完成：${summary}${firstErr}`, failed && !created ? "err" : (failed ? "info" : "ok"), failed ? 7000 : 4000);
        if (created > 0) globalThis.CreatorHubWorkbench?.completed?.("comments");
      } catch (e) {
        $("w-msg").textContent = "批量导入失败: " + e.message;
        toast("批量导入失败:" + e.message, "err");
      }
      refreshWatches();
    });
    return;
  }

  await withBusy(btn, "识别中", async () => {
  const normalizedTarget = await normalizeWatchTarget(null, { quiet: true, toastErrors: true });
  if (normalizedTarget === null) return;
  const url_or_id = $("w-url").value.trim();
  if (!url_or_id) { toast("请粘贴作品链接 / 账号主页 / ID", "err"); return; }
  $("w-msg").textContent = "解析中…";
  await withBusy(btn, "解析中", async () => {
    try {
      await api("/api/comment-watches", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          url_or_id, platform: PLATFORM, kind,
          mode,
          account_id: PLATFORM === "shipinhao" ? null : ($("w-acc").value ? +$("w-acc").value : null),
          interval_seconds: intervalSeconds,
          recent_works: kind === "video" ? 0 : +$("w-recent").value,
          recent_days: kind === "video" ? 0 : +$("w-days").value,
          max_scrolls: +$("w-depth").value,
          ...filterFields,
          alias: $("w-alias").value.trim(), group_name: getMetaValue("w-group").trim(),
          tags: parseTags(getMetaValue("w-tags")),
          ...readMonitorNotifyEditor("w-notify-cfg"),
        }),
      });
      ["w-url", "w-alias"].forEach(id => $(id).value = "");
      setMetaValue("w-group", ""); setMetaValue("w-tags", "");
      resetMonitorNotifyEditor("w-notify-cfg", "comment");
      resetWatchTargetState();
      $("w-msg").textContent = "已添加 ✓"; toast("已开始监控评论", "ok");
      globalThis.CreatorHubWorkbench?.completed?.("comments");
    } catch (e) { $("w-msg").textContent = "失败: " + e.message; toast("添加失败:" + e.message, "err"); }
  });
  refreshWatches();
  });
}
const selWatch = new Set();
const WATCH_CBS = '#watch-table input[type="checkbox"][data-id]';
function watchToggleOne(id, on) {
  on ? selWatch.add(id) : selWatch.delete(id);
  const cb = document.querySelector(`#watch-table input[type="checkbox"][data-id="${id}"]`);
  cb?.closest("tr")?.classList.toggle("is-selected", !!on);
  updateWatchSelBar();
}
function watchToggleAll(on) {
  document.querySelectorAll(WATCH_CBS).forEach(cb => {
    const id = +cb.dataset.id; if (!id) return;
    cb.checked = !!on;
    on ? selWatch.add(id) : selWatch.delete(id);
    cb.closest("tr")?.classList.toggle("is-selected", !!on);
  });
  updateWatchSelBar();
}
function watchSelAllToggle() {
  const ids = [...document.querySelectorAll(WATCH_CBS)].map(cb => +cb.dataset.id).filter(Boolean);
  const allSel = ids.length > 0 && ids.every(id => selWatch.has(id));
  watchToggleAll(!allSel);
}
function watchSelClear() {
  selWatch.clear();
  document.querySelectorAll(WATCH_CBS).forEach(cb => {
    cb.checked = false;
    cb.closest("tr")?.classList.remove("is-selected");
  });
  updateWatchSelBar();
}
function updateWatchSelBar() {
  const n = selWatch.size;
  const ids = [...document.querySelectorAll(WATCH_CBS)].map(cb => +cb.dataset.id).filter(Boolean);
  const selectedInView = ids.filter(id => selWatch.has(id)).length;
  const allSel = ids.length > 0 && selectedInView === ids.length;
  const countEl = $("watch-selcount"), bar = $("watch-selbar");
  if (countEl) {
    countEl.textContent = (n && selectedInView !== n)
      ? `已选 ${n} 项（当前视图 ${selectedInView} 项）`
      : `已选 ${n} 项`;
  }
  if (bar) bar.style.display = n ? "inline-flex" : "none";
  const barWrap = bar?.closest?.(".wb-bulk-bar");
  if (barWrap) barWrap.hidden = !n;
  const btn = $("watch-selall-btn");
  if (btn) { btn.textContent = allSel ? "取消全选" : "全选"; btn.disabled = ids.length === 0; }
  const sa = $("watch-selall");
  if (sa) { sa.checked = allSel; sa.indeterminate = selectedInView > 0 && !allSel; sa.disabled = ids.length === 0; }
}
async function watchBatchToggle(enabled) {
  if (!selWatch.size) return;
  const ids = [...selWatch];
  const btn = evtBtn();
  const label = enabled ? "启用" : "暂停";
  await withBusy(btn, `${label}中`, async () => {
    try {
      const r = await api("/api/comment-watches/batch-update", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids, enabled: Boolean(enabled) }),
      });
      const updated = Number(r.updated || 0);
      const skipped = Number(r.skipped || 0);
      const firstErr = skipped && r.errors?.[0]?.error ? `（${r.errors[0].error}）` : "";
      toast(`已批量${label} ${updated} 个评论监控` + (skipped ? `，跳过 ${skipped} 个${firstErr}` : ""), skipped && !updated ? "err" : "ok", skipped ? 6000 : 3500);
      await refreshWatches();
    } catch (e) { toast(`批量${label}失败:` + e.message, "err"); }
  });
}
async function watchBatchReplaceAccount() {
  if (!selWatch.size) return;
  if (PLATFORM === "shipinhao") {
    toast("视频号评论监控走本机微信通道，无需切换网页账号", "info");
    return;
  }
  const ids = [...selWatch];
  const selectedRows = WATCHES.filter(w => selWatch.has(w.id));
  const hasCreator = selectedRows.some(w => w.mode === "creator");
  const allCreator = selectedRows.length > 0 && selectedRows.every(w => w.mode === "creator");
  const required = WATCH_ACCOUNT_REQUIRED.includes(PLATFORM) || hasCreator;
  const allActive = ACCOUNTS.filter(a => a.platform === PLATFORM && a.status === "active"
    && (!WATCH_ACCOUNT_REQUIRED.includes(PLATFORM) || a.has_storage || a.has_creator));
  const list = allCreator
    ? allActive.filter(a => a.has_creator)
    : _preferCrawlAccounts(allActive.filter(a => hasCreator || String(a.account_role || "hybrid").toLowerCase() !== "publish"));
  if (required && !list.length) {
    toast(`当前平台暂无可用的${allCreator ? "创作者" : "采集/混合"}账号，请先在「账号矩阵」中登录`, "err");
    return;
  }
  const placeholder = required
    ? `请选择新的${PF_NAME[PLATFORM] || ""}账号`
    : "解绑账号（改为匿名公开抓取）";
  const value = await new Promise(res => {
    _uiResolve = res; _uiCancelVal = null;
    _uiGetVal = () => {
      const raw = $("bw-account")?.value || "";
      if (!raw) {
        if (required) uiEditorError("请先选择一个可用账号", "bw-account");
        return { clear_account: true };
      }
      return { account_id: +raw };
    };
    $("ui-body").innerHTML = `
      <div>
        <label class="field" for="bw-account">为选中的 ${ids.length} 个评论监控更换抓取账号</label>
        <select id="bw-account">${accOptions(list, placeholder, { preferCrawler: !allCreator })}</select>
        <p class="field-help" style="margin-top:8px">更换后将立即按新账号执行后续轮询，历史评论记录与去重游标完整保留。</p>
      </div>`;
    if (required && list.length) $("bw-account").value = String(list[0].id);
    enhanceSelect($("bw-account"));
    _uiOpen("批量更换抓取账号", `将同时修改选中的 ${ids.length} 条评论监控的绑定账号。`, {
      okText: "确认换号", icon: "i-user",
      submit: payload => api("/api/comment-watches/batch-update", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids, ...payload }),
      }),
    });
  });
  if (value === null) return;
  const updated = Number(value.updated || 0);
  const skipped = Number(value.skipped || 0);
  const firstErr = skipped && value.errors?.[0]?.error ? `（${value.errors[0].error}）` : "";
  toast(`已为 ${updated} 个评论监控更换账号` + (skipped ? `，跳过 ${skipped} 个${firstErr}` : ""), skipped && !updated ? "err" : "ok", skipped ? 6000 : 3500);
  await refreshWatches();
}
async function watchBatchDelete() {
  if (!selWatch.size) return;
  const ids = [...selWatch];
  const btn = evtBtn();
  if (!await uiConfirm({
    title: "批量删除评论监控",
    message: `确认删除选中的 ${ids.length} 个评论监控配置吗？已抓取的评论记录会保留，并标注原任务已删除。`,
    okText: "删除",
    danger: true,
  })) return;
  await withBusy(btn, "删除中", async () => {
    try {
      const r = await api("/api/comment-watches/batch-delete", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids, with_comments: false }),
      });
      toast(`已删除 ${r.deleted || 0} 个评论监控，评论记录已保留`, "ok");
      selWatch.clear();
      await refreshWatches();
      await refreshComments(true);
    } catch (e) { toast("批量删除失败:" + e.message, "err"); }
  });
}
function watchRow(w) {
  const base = esc(watchBaseName(w));
  const isNotePlatform = w.platform === "xhs" || w.platform === "rednote";
  const kindLabel = w.kind === "video" ? (isNotePlatform ? "笔记" : "视频") : (isNotePlatform ? "创作者" : "账号");
  const srcLabel = isNotePlatform ? "公开" : (SRC[w.mode] || w.mode);
  const { accTag, statusPill, blocked } = _watchAccountMeta(w, WATCH_ACCOUNT_REQUIRED);
  const selected = selWatch.has(w.id);
  return `<tr${selected ? ' class="is-selected"' : ""}>
    <td class="task-check-cell"><label class="task-selection" title="选择此评论监控"><input type="checkbox" data-id="${w.id}" aria-label="选择评论监控 ${base}" onchange="watchToggleOne(${w.id}, this.checked)"${selected ? " checked" : ""}></label></td>
    <td><div class="user-cell">${w.avatar ? `<img class="avatar" src="${esc(safeMediaUrl(w.avatar))}" referrerpolicy="no-referrer">` : `<span class="wb-avatar-fallback" style="width:30px;height:30px;flex:0 0 30px;font-size:13px;border-radius:50%" aria-hidden="true">${esc((watchBaseName(w) || "评").slice(0, 1))}</span>`}<div><span title="${base}">${base}</span>${w.alias ? `<div class="alias-line" title="${esc(w.alias)}">${esc(w.alias)}</div>` : ""}${accTag}${_watchFilterSummaryHtml(w)}${monitorNotifyRowBadge(w)}</div></div></td>
    <td>${metaChips(w)}</td>
    <td>${kindLabel} · <span class="mut">${srcLabel}</span></td>
    <td class="num"><button type="button" class="ghost sm monitor-record-link" data-comment-records="${w.id}" onclick="showWatchRecords('comment',${w.id})">查看记录 <span>${fmtNum(w.comment_count || 0)}</span></button></td>
    <td class="num">${monitorIntervalText(w.interval_seconds)}
      ${w.kind === "user" && (w.recent_works || w.recent_days) ? `<div class="mut" style="font-size:11px">${w.recent_works ? `近 ${w.recent_works} 个` : "全局作品数"} · ${w.recent_days ? `${w.recent_days} 天` : "全局天数"}</div>` : ""}</td>
    <td class="mut">${w.last_scan_at ? new Date(w.last_scan_at + "Z").toLocaleString() : "—"}${w.last_error ? ` <span class="warn-ic" title="${esc(w.last_error)}">${ic("i-info")}</span>` : ""}${blocked ? "" : autoRunHint(w.next_auto_run_at)}</td>
    <td>${statusPill}</td>
    <td class="acttd">
      ${_renderWatchScanBtnHtml("comment", w.id)}
      <button class="ghost sm" onclick="editWatchMeta(${w.id})">编辑</button>
      <button class="ghost sm" onclick="toggleWatch(${w.id}, ${!w.enabled})">${w.enabled ? "暂停" : "启用"}</button>
      <button class="ghost sm danger" onclick="delWatch(${w.id})">${ic("i-trash")}删除</button>
    </td></tr>`;
}
function renderWatchRows() {
  const groupName = $("watch-group") ? $("watch-group").value : "";
  const tag = $("watch-tag") ? $("watch-tag").value : "";
  const status = $("watch-status") ? $("watch-status").value : "";
  const query = (($("watch-search") && $("watch-search").value) || "").trim().toLocaleLowerCase();
  const rows = WATCHES.filter(w => {
    if (!matchesMeta(w, groupName, tag)) return false;
    if (status === "enabled" && !w.enabled) return false;
    if (status === "paused" && w.enabled) return false;
    if (status === "error" && !w.last_error) return false;
    if (!query) return true;
    return [watchBaseName(w), w.alias, w.group_name, ...itemTags(w)]
      .join(" ").toLocaleLowerCase().includes(query);
  });
  if ($("watch-filter-count")) $("watch-filter-count").textContent = `显示 ${rows.length} / ${WATCHES.length}`;
  $("watch-table").innerHTML = rows.map(watchRow).join("")
    || empty(9, "没有匹配的评论监控", "i-msg", WATCHES.length ? "调整分组、标签或搜索条件" : "添加作品或账号，开始收集新评论。", WATCHES.length ? "" : "comments");
  updateWatchSelBar();
}
async function refreshWatches() {
  if (typeof initInlineMonitorNotifyEditors === "function") initInlineMonitorNotifyEditors();
  const isCurrent = beginViewRequest("watches");
  const ws = await api("/api/comment-watches?platform=" + PLATFORM);
  if (!isCurrent()) return;
  WATCHES = ws; pruneSel(selWatch, ws.map(w => w.id)); populateWatchFacets(); populateCommentSrc();
  if ($("tb-watch")) $("tb-watch").textContent = ws.length;
  renderWatchRows();
}
async function editWatchMeta(id) {
  const item = watchById(id); if (!item) return;
  const allAccounts = ACCOUNTS.filter(a => a.platform === item.platform && a.status !== "invalid");
  const canCreator = item.platform === "douyin" && item.kind === "user";
  const buildWatchAccountOptions = (modeVal) => {
    const creatorOnly = canCreator && modeVal === "creator";
    const list = creatorOnly ? allAccounts.filter(a => a.has_creator) : _preferCrawlAccounts(allAccounts);
    const ph = creatorOnly
      ? (list.length ? "请选择创作者账号(必选)" : "无创作者账号，请先创作者登录")
      : (item.account_id ? "保持当前绑定" : "不指定账号");
    return accOptions(list, ph, { preferCrawler: !creatorOnly });
  };
  const initialMode = canCreator ? (item.mode || "public") : "public";
  const intervalOptions = monitorIntervalOptions(item.interval_seconds || 600);
  const recentOptions = numericSelectOptions(item.recent_works || 0, [
    [0, "跟随全局设置"], [3, "最近 3 个作品"], [5, "最近 5 个作品"],
    [10, "最近 10 个作品"], [20, "最近 20 个作品"], [50, "最近 50 个作品"],
  ]);
  const dayOptions = numericSelectOptions(item.recent_days || 0, [
    [0, "跟随全局设置"], [3, "最近 3 天"], [7, "最近 7 天"],
    [14, "最近 14 天"], [30, "最近 30 天"], [90, "最近 90 天"],
  ]);
  const depthOptions = numericSelectOptions(item.max_scrolls || 0, [
    [0, "跟随全局设置"], [3, "浅层抓取"], [6, "标准抓取"],
    [12, "深度抓取"], [20, "最大抓取"],
  ]);
  const ageOptions = numericSelectOptions(item.max_comment_age_minutes || 0, [
    [0, "不限时间"], [15, "仅保留 15 分钟内"], [30, "仅保留 30 分钟内"],
    [60, "仅保留 1 小时内"], [180, "仅保留 3 小时内"], [360, "仅保留 6 小时内"],
    [1440, "仅保留 24 小时内"], [4320, "仅保留 3 天内"], [10080, "仅保留 7 天内"],
  ], " 分钟内");
  const value = await new Promise(res => {
    _uiResolve = res; _uiCancelVal = null;
    _uiGetVal = () => ({
      alias: $("ew-alias").value.trim(),
      group_name: getMetaValue("ew-group").trim(),
      tags: parseTags(getMetaValue("ew-tags")),
      interval_seconds: monitorIntervalSeconds("ew-interval"),
      account_id: item.platform === "shipinhao"
        ? null
        : ($("ew-account") && $("ew-account").value ? +$("ew-account").value : null),
      mode: $("ew-mode") ? $("ew-mode").value : "public",
      recent_works: $("ew-recent") ? +$("ew-recent").value : item.recent_works || 0,
      recent_days: $("ew-days") ? +$("ew-days").value : item.recent_days || 0,
      max_scrolls: $("ew-depth") ? +$("ew-depth").value : item.max_scrolls || 0,
      baseline_only: ($("ew-baseline-only")?.value || "0") === "1",
      max_comment_age_minutes: Math.max(0, +($("ew-max-age")?.value || 0) || 0),
      comment_scope: $("ew-comment-scope")?.value || "all",
      exclude_author_self: Boolean($("ew-exclude-author")?.checked),
      include_keywords: parseDanmakuKeywords($("ew-include-keywords")?.value || ""),
      exclude_keywords: parseDanmakuKeywords($("ew-exclude-keywords")?.value || ""),
      ...readMonitorNotifyEditor("ew-notify-cfg"),
    });
    $("ui-body").innerHTML = `
      <fieldset class="monitor-config-group">
        <legend>标识与归类</legend>
        <div><label class="field" for="ew-alias">管理别名</label>
          <input id="ew-alias" maxlength="60" value="${esc(item.alias || "")}" placeholder="便于快速识别"></div>
        <div class="row">
          <div><label class="field" for="ew-group">分组</label><input id="ew-group" data-meta-combo="group"></div>
          <div><label class="field" for="ew-tags">标签</label><input id="ew-tags" data-meta-combo="tags"></div>
        </div>
      </fieldset>
      <fieldset class="monitor-config-group">
        <legend>抓取策略</legend>
        <div class="row">
          <div><label class="field" for="ew-interval">抓取频率</label>
            <select id="ew-interval">${intervalOptions}</select></div>
          ${item.platform === "shipinhao"
            ? ""
            : `<div><label class="field" for="ew-account">抓取账号</label><select id="ew-account">${buildWatchAccountOptions(initialMode)}</select></div>`}
        </div>
        ${canCreator ? `<div><label class="field" for="ew-mode">评论来源</label>
          <select id="ew-mode"><option value="public">公开评论区</option><option value="creator">创作中心（仅自有账号）</option></select></div>` : ""}
        ${item.kind === "user" ? `<div class="row">
          <div><label class="field" for="ew-recent">检查近期作品数</label><select id="ew-recent">${recentOptions}</select></div>
          <div><label class="field" for="ew-days">作品时间范围</label><select id="ew-days">${dayOptions}</select></div>
        </div>` : ""}
        ${item.platform === "xhs" ? "" : `<div><label class="field" for="ew-depth">评论区抓取深度</label>
          <select id="ew-depth">${depthOptions}</select></div>`}
      </fieldset>
      <fieldset class="monitor-config-group">
        <legend>评论过滤与基线策略</legend>
        <div class="form-grid cols-auto">
          <div><label class="field" for="ew-baseline-only">首次扫描策略</label>
            <select id="ew-baseline-only"><option value="0">入库历史评论（默认）</option><option value="1">仅建立基线（不入库旧评）</option></select></div>
          <div><label class="field" for="ew-max-age">评论发表时效</label>
            <select id="ew-max-age">${ageOptions}</select></div>
          <div><label class="field" for="ew-comment-scope">评论层级</label>
            <select id="ew-comment-scope"><option value="all">全部（主评 + 回复）</option><option value="top_only">仅一级主评论</option><option value="reply_only">仅二级回复</option></select></div>
        </div>
        <label class="switch-row" for="ew-exclude-author" style="margin:10px 0">
          <input type="checkbox" id="ew-exclude-author"${item.exclude_author_self ? " checked" : ""}>
          <span class="switch-copy"><b>排除作者本人评论/回复</b><span>自动忽略创作者自己在评论区发表的评论或回复。</span></span>
        </label>
        <div class="row">
          <div><label class="field" for="ew-include-keywords">必须包含关键词</label>
            <input id="ew-include-keywords" maxlength="600" value="${esc((item.include_keywords || []).join(", "))}" placeholder="逗号分隔，命中任一项才保留"></div>
          <div><label class="field" for="ew-exclude-keywords">排除关键词</label>
            <input id="ew-exclude-keywords" maxlength="600" value="${esc((item.exclude_keywords || []).join(", "))}" placeholder="逗号分隔，命中任一项则忽略"></div>
        </div>
      </fieldset>
      <fieldset class="monitor-config-group">
        <legend>通知渠道与推送内容</legend>
        <div id="ew-notify-cfg"></div>
      </fieldset>`;
    mountMonitorNotifyEditor("ew-notify-cfg", "comment", item);
    enhanceMetaControl($("ew-group"), "group"); enhanceMetaControl($("ew-tags"), "tags");
    setMetaValue("ew-group", item.group_name || ""); setMetaValue("ew-tags", itemTags(item).join(","));
    setupMonitorInterval("ew-interval", item.interval_seconds || 600);
    if ($("ew-account")) $("ew-account").value = item.account_id ? String(item.account_id) : "";
    if ($("ew-mode")) {
      $("ew-mode").value = initialMode;
      $("ew-mode").addEventListener("change", () => {
        const accSel = $("ew-account");
        if (!accSel) return;
        const prev = accSel.value;
        const m = $("ew-mode").value;
        accSel.innerHTML = buildWatchAccountOptions(m);
        if ([...accSel.options].some(o => o.value === prev)) accSel.value = prev;
        else if (m === "creator" && accSel.options.length > 1) accSel.value = accSel.options[1].value;
        accSel._csSync?.();
      });
    }
    if ($("ew-recent")) $("ew-recent").value = String(item.recent_works || 0);
    if ($("ew-days")) $("ew-days").value = String(item.recent_days || 0);
    if ($("ew-depth")) $("ew-depth").value = String(item.max_scrolls || 0);
    if ($("ew-baseline-only")) $("ew-baseline-only").value = item.baseline_only ? "1" : "0";
    if ($("ew-max-age")) $("ew-max-age").value = String(item.max_comment_age_minutes || 0);
    if ($("ew-comment-scope")) $("ew-comment-scope").value = item.comment_scope || "all";
    ["ew-interval", "ew-account", "ew-mode", "ew-recent", "ew-days", "ew-depth",
      "ew-baseline-only", "ew-max-age", "ew-comment-scope"]
      .forEach(key => { const el = $(key); if (el) enhanceSelect(el); });
    _uiOpen("编辑评论监控", "监控对象保持不变。更换作品或创作者，请新建评论监控。", {
      okText: "保存修改", wide: true, icon: "i-msg",
      submit: value => api("/api/comment-watches/" + id, {
        method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(value),
      }),
    });
  });
  if (value === null) return;
  toast("评论监控配置已更新", "ok"); refreshWatches(); refreshComments();
}
async function scanWatch(id) {
  const btn = evtBtn();
  if (btn?.disabled) return;
  const restore = btnLoading(btn, "发起中");
  let queuedBg = false;
  try {
    const r = await api("/api/comment-watches/" + id + "/scan-now?async_mode=true", {
      method: "POST",
      quiet: true,
    });
    if (r && r.async && r.queued) {
      queuedBg = true;
      if (r.task_key) _WATCHED_COMMENT_SCANS.add(r.task_key);
      _syncWatchScanBtnDom("comment", id, {
        status: "running",
        phase_label: r.is_adspower
          ? "正在通过 AdsPower 浏览器后台拉取评论区…"
          : "正在后台拉取评论区…",
      });
      const msg = r.already_running
        ? "该评论监控已在后台抓取中，可在右上角「活动中心」查看实时进度"
        : r.is_adspower
          ? "已转入后台通过 AdsPower 浏览器抓取，不影响页面操作（右上角「活动中心」可看进度）"
          : "已转入后台抓取评论，可在右上角「活动中心」查看实时进度";
      toast(msg, "info", 4500);
      return;
    }
    const added = r.new_comments ?? 0;
    const suffix = (!added && r.hint) ? `（${r.hint}）` : "";
    toast(`评论抓取完成，新增 ${added} 条${suffix}`, "ok");
    refreshWatches();
    refreshComments();
  } catch (e) {
    toast("抓取失败:" + e.message, "err");
  } finally {
    if (!queuedBg) restore();
  }
}
async function toggleWatch(id, on) { try { await api("/api/comment-watches/" + id, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ enabled: on }) }); refreshWatches(); } catch (e) { toast("操作失败:" + e.message, "err"); } }
async function delWatch(id) {
  if (!await uiConfirm({ title: "删除评论监控", message: "仅删除该监控配置，已抓取的评论记录会保留，并标注原任务已删除。", okText: "删除", danger: true })) return;
  try {
    await api("/api/comment-watches/" + id + "?with_comments=false", { method: "DELETE" });
    selWatch.delete(id);
    toast("监控已删除，评论记录已保留", "ok"); await refreshWatches(); await refreshComments(true);
  } catch (e) { toast("删除失败:" + e.message, "err"); }
}

function renderCommentPager(meta) {
  const pager = $("comment-pager");
  if (!pager) return;
  const total = Math.max(0, Number(meta && meta.total || 0));
  const pageSize = Math.max(1, Number(meta && meta.page_size || COMMENT_PAGE_SIZE));
  const pages = Math.max(1, Number(meta && meta.pages || Math.ceil(total / pageSize) || 1));
  const page = Math.max(1, Number(meta && meta.page || COMMENT_PAGE));
  COMMENT_TOTAL = total;
  COMMENT_PAGE_SIZE = pageSize;
  COMMENT_PAGE = page;
  if ($("comment-page-size")) { $("comment-page-size").value = String(pageSize); $("comment-page-size")._csSync?.(); }
  if ($("comment-page-input")) {
    $("comment-page-input").value = String(page);
    $("comment-page-input").max = String(pages);
  }
  if ($("comment-page-info")) $("comment-page-info").textContent =
    "第 " + page + " / " + pages + " 页 · 共 " + fmtNum(total) + " 条";
  if ($("comment-first")) $("comment-first").disabled = page <= 1;
  if ($("comment-prev")) $("comment-prev").disabled = page <= 1;
  if ($("comment-next")) $("comment-next").disabled = page >= pages;
  if ($("comment-last")) $("comment-last").disabled = page >= pages;
  pager.hidden = total === 0;
}
function commentPageCount() {
  return Math.max(1, Math.ceil(COMMENT_TOTAL / COMMENT_PAGE_SIZE));
}
function goCommentPage(page) {
  const pages = commentPageCount();
  const target = page <= 0 ? pages : Math.min(pages, Math.max(1, Math.round(Number(page) || 1)));
  if (target === COMMENT_PAGE) return;
  COMMENT_PAGE = target;
  refreshComments();
}
function changeCommentPage(delta) { goCommentPage(COMMENT_PAGE + Number(delta || 0)); }
function jumpCommentPage() {
  const input = $("comment-page-input");
  const value = input ? Number(input.value) : 1;
  if (!Number.isFinite(value) || value < 1) {
    if (input) { input.value = String(COMMENT_PAGE); input.focus(); }
    return;
  }
  goCommentPage(value);
}
function handleCommentPageInput(event) {
  if (event && event.key === "Enter") { event.preventDefault(); jumpCommentPage(); }
}
function setCommentPageSize() {
  const value = +(($('comment-page-size') && $('comment-page-size').value) || 10);
  COMMENT_PAGE_SIZE = [10, 20, 50, 100, 200].includes(value) ? value : 10;
  COMMENT_PAGE = 1;
  refreshComments();
}
async function refreshComments(resetPage = false) {
  const isCurrent = beginViewRequest("comments");
  const load = prepareWatchRecordLoad("comment", resetPage); if (!load) return;
  const params = new URLSearchParams({
    platform: PLATFORM, page: String(COMMENT_PAGE),
    page_size: String(COMMENT_PAGE_SIZE), paginate: "true",
  });
  if (COMMENT_SRC) params.set("watch_id", COMMENT_SRC);
  for (const [key, value] of Object.entries(load.bounds)) params.set(key, value);
  if (COMMENT_GROUP) params.set("group_name", COMMENT_GROUP);
  if (COMMENT_TAG) params.set("tag", COMMENT_TAG);
  const query = (($('comment-query') && $('comment-query').value) || "").trim();
  const ipLabel = (($('comment-ip-label') && $('comment-ip-label').value) || "").trim();
  const replyType = ($('comment-type') && $('comment-type').value) || "";
  const minLikes = +(($('comment-min-likes') && $('comment-min-likes').value) || 0);
  if (query) params.set("q", query);
  if (ipLabel) params.set("ip_label", ipLabel);
  if (replyType) params.set("reply_type", replyType);
  if (Number.isFinite(minLikes) && minLikes > 0) params.set("min_like_count", String(Math.floor(minLikes)));
  params.set("sort", ($('comment-sort') && $('comment-sort').value) || "captured_desc");
  let payload;
  try { payload = await api("/api/comments?" + params.toString()); }
  catch (e) { if (isCurrent()) watchRecordLoadError("comment", e, load.clear); return; }
  if (!isCurrent()) return;
  const meta = Array.isArray(payload)
    ? { items: payload, total: payload.length, page: 1, page_size: COMMENT_PAGE_SIZE,
        pages: Math.max(1, Math.ceil(payload.length / COMMENT_PAGE_SIZE)) }
    : (payload || {});
  const pages = Math.max(1, Number(meta.pages || 1));
  if (COMMENT_PAGE > pages) { COMMENT_PAGE = pages; return refreshComments(); }
  const rows = Array.isArray(meta.items) ? meta.items : [];
  cacheWatchRecordSources("comment", meta, rows);
  if ($("comment-filter-count")) $("comment-filter-count").textContent =
    `显示 ${rows.length} / ${Number(meta.total || rows.length)}`;
  $("comment-table").innerHTML = rows.map(r => {
    return `<tr>
    <td class="watch-record-check"><label class="watch-record-selection" title="选择这条评论"><input type="checkbox" data-id="${r.id}" aria-label="选择这条评论" onchange="commentToggleOne(${r.id}, this.checked)" ${selComment.has(r.id) ? "checked" : ""}></label></td>
    <td class="watch-record-main"><div class="watch-record-text">${r.is_reply ? '<span class="mut">回复 · </span>' : ""}${esc(r.text || "")}</div>${watchRecordSourceMarkup("comment", r)}</td>
    <td class="mut comment-user watch-record-user" data-label="用户"><div>${esc(r.user_nickname || "")}${r.ip_label ? ` · ${esc(r.ip_label)}` : ""}</div>${r.user_sec_uid ? `<div class="comment-user-sec" title="${esc(r.user_sec_uid)}">sec_uid: ${esc(r.user_sec_uid)}</div>` : ""}</td>
    <td class="mut num watch-record-likes" data-label="赞">${fmtNum(r.like_count)}</td>
    <td class="watch-record-time">${watchRecordTimeMarkup("comment", r)}</td>
    <td class="acttd watch-record-actions"><button class="ghost sm danger" onclick="delComment(${r.id})">${ic("i-trash")}删除</button></td>
  </tr>`;
  }).join("") || empty(6, "暂无评论", "i-msg", "添加评论监控后,抓到的新评论会显示在这里,并可推送通知");
  updateCommentSelBar(); renderCommentPager(meta);
}
async function delComment(id) {
  if (!await uiConfirm({ title: "删除评论记录", message: "确认删除这条评论记录吗？已去重游标会保留，不会重复采集旧评论。", okText: "删除", danger: true })) return;
  try { await api("/api/comments/" + id, { method: "DELETE" }); toast("评论记录已删除", "ok"); selComment.delete(id); refreshComments(); refreshWatches(); }
  catch (e) { toast("删除失败:" + e.message, "err"); }
}
async function clearComments() {
  const pfName = (typeof PF_NAME !== "undefined" && PF_NAME[PLATFORM]) || PLATFORM;
  const scopedWatch = COMMENT_SRC ? watchById(Number(COMMENT_SRC)) : null;
  const scopeLabel = scopedWatch
    ? `监控「${watchBaseName(scopedWatch)}」的评论记录`
    : `当前平台（${pfName}）的全部评论记录`;
  if (!await uiConfirm({
    title: "清空评论记录",
    message: `确认清空${scopeLabel}吗？其他平台的数据不受影响；已去重游标会自动保留，清空后不会重复采集或重推旧评论。`,
    okText: "清空",
    danger: true,
  })) return;
  try {
    const params = new URLSearchParams({ platform: PLATFORM });
    if (COMMENT_SRC && /^\d+$/.test(String(COMMENT_SRC))) params.set("watch_id", String(COMMENT_SRC));
    const r = await api("/api/comments?" + params.toString(), { method: "DELETE" });
    selComment.clear();
    toast(`已清空 ${r.deleted} 条评论（去重游标已保留）`, "ok");
    refreshComments(true);
    refreshWatches();
  }
  catch (e) { toast("清空失败:" + e.message, "err"); }
}

// ─── 预览 lightbox(图集左右翻动)───
let PV_N = 0, PV_I = 0, PV_REQ = 0;
function _pvRender(d) {
  const box = $("pv-media"), cap = $("pv-cap");
  const vid = (d.medias || []).find(m => m.kind === "video");
  if (d.media_type === "video" && (d.local_url || vid)) {
    const videoUrl = d.local_url || vid.url;
    box.innerHTML = `<video src="${esc(videoUrl)}" controls autoplay playsinline preload="metadata" poster="${esc(safeMediaUrl(d.cover_url || ""))}" referrerpolicy="no-referrer"></video>`;
    const video = box.querySelector("video");
    let triedRemote = !d.local_url || !vid || !vid.url;
    video.addEventListener("error", () => {
      if (video !== box.querySelector("video")) return;
      if (!triedRemote) {
        triedRemote = true;
        video.src = vid.url;
        video.load();
        return;
      }
      const reason = d.local_url && vid && vid.url
        ? "本地文件和原始链接均不可用"
        : (d.local_url ? "请检查本地文件是否完整" : "原始视频链接可能已失效");
      box.innerHTML = `<div class="pv-loading">视频加载失败,${reason}</div>`;
    });
  } else {
    const imgs = (d.medias || []).filter(m => m.kind === "image");
    const list = imgs.length ? imgs : (d.cover_url ? [{ url: d.cover_url }] : []);
    if (!list.length) {
      box.innerHTML = `<div class="pv-loading">暂无可预览的媒体</div>`;
    } else {
      PV_N = list.length; PV_I = 0;
      const slides = list.map(m => `<div class="pv-slide"><img src="${esc(safeMediaUrl(m.url))}" referrerpolicy="no-referrer" alt=""></div>`).join("");
      const nav = PV_N > 1 ? `
        <button class="pv-arrow left" id="pv-prev" onclick="pvNav(-1)" aria-label="上一张">${ic("i-prev")}</button>
        <button class="pv-arrow right" id="pv-next" onclick="pvNav(1)" aria-label="下一张">${ic("i-next")}</button>
        <div class="pv-counter" id="pv-counter"></div>` : "";
      box.innerHTML = `<div class="pv-carousel"><div class="pv-track" id="pv-track">${slides}</div>${nav}</div>`;
      _pvBindSwipe();
      pvUpdate();
    }
  }
  cap.textContent = d.desc || "";
}
async function _pvOpen(fetcher, startIdx) {
  const ov = $("preview"), box = $("pv-media");
  const req = ++PV_REQ;
  PV_N = 0; PV_I = 0;
  box.innerHTML = `<div class="pv-loading">加载中…</div>`; $("pv-cap").textContent = "";
  ov.style.display = "flex";
  modalOpened(ov);
  setTimeout(() => ov.querySelector(".pv-close").focus(), 0);
  try {
    const data = await fetcher();
    if (req !== PV_REQ) return;
    _pvRender(data);
    if (startIdx && PV_N > 1) { PV_I = Math.max(0, Math.min(startIdx, PV_N - 1)); pvUpdate(); }
  }
  catch (e) {
    if (req === PV_REQ) box.innerHTML = `<div class="pv-loading">预览失败:${esc(e.message)}</div>`;
  }
}
function openPreview(id, startIdx) {
  return _pvOpen(() => api("/api/contents/" + id + "/media"), startIdx || 0);
}
function openPubPreview(accId, noteId, tok, src) {
  return _pvOpen(() => api(`/api/publish/note-media?account_id=${accId}&note_id=${encodeURIComponent(noteId)}&xsec_token=${encodeURIComponent(tok || "")}&xsec_source=${encodeURIComponent(src || "")}`));
}
async function openPubComments(accId, noteId, tok, src) {
  const ov = $("preview"), box = $("pv-media"), cap = $("pv-cap");
  const req = ++PV_REQ;
  PV_N = 0; PV_I = 0;
  box.innerHTML = `<div class="pv-loading">加载评论…</div>`; cap.textContent = ""; ov.style.display = "flex";
  modalOpened(ov);
  setTimeout(() => ov.querySelector(".pv-close").focus(), 0);
  try {
    const d = await api(`/api/publish/note-comments?account_id=${accId}&note_id=${encodeURIComponent(noteId)}&xsec_token=${encodeURIComponent(tok || "")}&xsec_source=${encodeURIComponent(src || "")}`);
    if (req !== PV_REQ) return;
    cap.textContent = `共 ${d.total} 条评论` + (d.has_more ? "(仅首页)" : "");
    box.innerHTML = `<div class="cmt-wrap">` + ((d.comments || []).map(c => `
      <div class="cmt-item">
        <div class="cmt-head"><b>${esc(c.user_nickname || "用户")}</b><span class="like">${ic("i-heart")}${fmtNum(c.like_count)}</span></div>
        <div class="cmt-text">${c.is_reply ? '<span class="mut">↳ </span>' : ""}${esc(c.text || "")}</div>
        <div class="cmt-time">${fmtTime(c.create_time)}</div>
      </div>`).join("") || `<div class="pv-loading">暂无评论</div>`) + `</div>`;
  } catch (e) {
    if (req === PV_REQ) box.innerHTML = `<div class="pv-loading">加载失败:${esc(e.message)}</div>`;
  }
}
function pvUpdate() {
  const tr = $("pv-track"); if (!tr) return;
  tr.style.transform = `translateX(-${PV_I * 100}%)`;
  const c = $("pv-counter"); if (c) c.textContent = `${PV_I + 1} / ${PV_N}`;
  const p = $("pv-prev"), n = $("pv-next");
  if (p) p.disabled = PV_I <= 0;
  if (n) n.disabled = PV_I >= PV_N - 1;
}
function pvNav(delta) {
  if (!PV_N) return;
  PV_I = Math.max(0, Math.min(PV_N - 1, PV_I + delta));
  pvUpdate();
}
function _pvBindSwipe() {
  const tr = $("pv-track"); if (!tr) return;
  let x0 = null;
  tr.addEventListener("touchstart", e => { x0 = e.touches[0].clientX; }, { passive: true });
  tr.addEventListener("touchend", e => {
    if (x0 === null) return;
    const dx = e.changedTouches[0].clientX - x0;
    if (Math.abs(dx) > 40) pvNav(dx < 0 ? 1 : -1);
    x0 = null;
  }, { passive: true });
}
function hidePreview() {
  PV_REQ++;
  const v = $("pv-media").querySelector("video"); if (v) { try { v.pause(); } catch (e) {} }
  $("preview").style.display = "none"; $("pv-media").innerHTML = ""; $("pv-cap").textContent = "";
  PV_N = 0; PV_I = 0;
  modalClosed($("preview"));
}
document.addEventListener("keydown", e => {
  const modal = _visibleModal();
  if (!modal) return;
  if (e.key === "Tab") {
    const items = _modalFocusables(modal);
    if (!items.length) { e.preventDefault(); modal.focus(); return; }
    const first = items[0], last = items[items.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    return;
  }
  if (modal === $("uimodal")) return; // 通用模态由 _uiKey 处理确认与取消
  if (e.key === "Escape") {
    e.preventDefault();
    if (modal === $("repost")) hideRepost();
    else if (modal === $("wcmodal")) hideWorkComments();
    else if (modal === $("collection-comments-modal")) hideCollectionComments();
    else if (modal === $("risk-event-modal")) hideRiskEvents();
    else if (modal === $("preview")) hidePreview();
    return;
  }
  if (modal === $("preview") && e.key === "ArrowLeft") pvNav(-1);
  else if (modal === $("preview") && e.key === "ArrowRight") pvNav(1);
  else if (!["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName || "")) {
    if (modal === $("collection-comments-modal")) {
      if (e.key === "ArrowLeft" && COLLECTION_COMMENT_PAGE > 1) {
        e.preventDefault();
        loadCollectionComments(COLLECTION_COMMENT_PAGE - 1);
      } else if (e.key === "ArrowRight" && COLLECTION_COMMENT_PAGE < COLLECTION_COMMENT_PAGES) {
        e.preventDefault();
        loadCollectionComments(COLLECTION_COMMENT_PAGE + 1);
      }
    } else if (modal === $("wcmodal")) {
      if (e.key === "ArrowLeft" && WC_PAGE > 1) {
        e.preventDefault();
        loadWorkComments(WC_PAGE - 1);
      } else if (e.key === "ArrowRight" && WC_PAGE < WC_PAGES) {
        e.preventDefault();
        loadWorkComments(WC_PAGE + 1);
      }
    }
  }
});
