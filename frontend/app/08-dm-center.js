// 08-dm-center.js — 私信会话收件箱、SSE 实时消息流、历史消息拉取与自动回复规则。
// ── 私信 ──
// ─── 私信实时接收(SSE):进 DM 面板订阅,新消息即时刷新;离开断开 ───
let DM_SSE = null, DM_SSE_ACC = "", DM_AUTO_TASKS = [], DM_AUTO_RULES = [], DM_REFRESH_TIMER = null;
function startDmStream() {
  if (document.hidden) return;
  // 幂等:同账号已连就不重连(避免每次面板刷新/收到消息都断开重来)
  if ((DM_SSE || DM_REFRESH_TIMER) && DM_SSE_ACC === HUB_ACC &&
      (!DM_SSE || DM_SSE.readyState !== 2)) return;
  stopDmStream();
  if (!HUB_ACC) return;
  DM_SSE_ACC = HUB_ACC;
  if (PLATFORM !== "douyin" && PLATFORM !== "xhs") return;
  try {
    DM_SSE = new EventSource(`/api/dm/stream?account_id=${HUB_ACC}`);
    DM_SSE.onmessage = (e) => {
      let evt; try { evt = JSON.parse(e.data); } catch (_) { return; }
      if (!evt || !evt.conv_id) return;
      // 当前打开的会话:实时刷新线程 + 标记已读(不让红点冒出来);否则只刷列表(会有红点)
      if (evt.conv_id === DM_CONV) { refreshDmMessages(); markDmRead(evt.conv_id); }
      else refreshDmConvs();
      if (PLATFORM === "xhs" && evt.type === "auto_reply") refreshDmAutomation();
    };
    DM_SSE.addEventListener("superseded", () => { stopDmStream(); });
    DM_SSE.onerror = () => {
      if (document.hidden) stopDmStream();
    };
  } catch (_) {}
}
function stopDmStream() {
  if (DM_SSE) { try { DM_SSE.close(); } catch (_) {} DM_SSE = null; }
  if (DM_REFRESH_TIMER) { clearInterval(DM_REFRESH_TIMER); DM_REFRESH_TIMER = null; }
  DM_SSE_ACC = "";
}
if (typeof document !== "undefined") {
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      stopDmStream();
    } else if (typeof CURRENT_TAB !== "undefined" && CURRENT_TAB === "hub" && typeof HUB_TAB !== "undefined" && HUB_TAB === "dm" && HUB_ACC) {
      startDmStream();
    }
  });
  window.addEventListener("pagehide", stopDmStream);
  window.addEventListener("beforeunload", stopDmStream);
}

const DM_UNSUPPORTED_SYNC_REASON = {
  kuaishou: "快手普通账号网页端未开放完整私信收件箱，暂不支持自动同步；请点右侧「打开浏览器收发」或使用快手 App。",
  shipinhao: "视频号网页端暂不支持私信会话同步，请在桌面微信中收发。",
  tiktok: "TikTok 暂未开放网页私信同步，请点右侧「打开浏览器收发」手动操作。",
  rednote: "海外小红书暂未开放国内私信协议通道，暂不支持自动同步。",
  youtube: "YouTube 平台暂不提供站内私信功能。",
};
function dmUnsupportedReason(platform = PLATFORM) {
  return DM_UNSUPPORTED_SYNC_REASON[platform] || "";
}
function syncDmPlatformUI() {
  const hint = $("dm-platform-hint");
  const syncBtn = $("dm-sync-btn");
  const unsupported = dmUnsupportedReason(PLATFORM);
  if (hint) {
    const text = unsupported
      ? unsupported
      : PLATFORM === "douyin"
        ? "支持同步会话和历史消息，并可在面板内直接回复或发起新私信。"
        : PLATFORM === "xhs"
          ? "支持同步会话和历史，复用账号 Chrome 的原生实时推送，并以低频检查补偿漏推；自动回复默认先生成待审核草稿。"
          : "支持同步当前平台的私信会话与发送回复，也可点右侧「打开浏览器收发」手动处理。";
    hint.innerHTML = `<span class="ic-text"><svg aria-hidden="true"><use href="#i-msg"/></svg><b>网页私信</b></span>：${esc(text)}`;
  }
  if (syncBtn) {
    const liveDm = HUB_ACC ? window.CreatorHubProgress?.getTask?.("dm_sync:" + HUB_ACC) : null;
    const dmSyncing = Boolean(HUB_ACC && (_WATCHED_DM_SYNCS.has("dm_sync:" + HUB_ACC) || (liveDm && ["queued", "running"].includes(liveDm.status))));
    syncBtn.disabled = !!unsupported || dmSyncing;
    syncBtn.title = unsupported || (dmSyncing ? "正在后台同步当前账号私信…" : "同步当前账号的私信会话");
    syncBtn.innerHTML = dmSyncing ? `<span class="spin"></span>后台同步中` : `${ic("i-refresh")}同步私信`;
  }
}

async function refreshDmConvs() {
  syncDmPlatformUI();
  const isCurrent = beginViewRequest("dm-convs", () => String(HUB_ACC));
  const box = $("dm-convs"); if (!box) return;
  if (!HUB_ACC) { box.innerHTML = `<div class="empty" style="padding:24px"><div class="empty-t">请先选择账号</div></div>`; return; }
  const unsupported = dmUnsupportedReason(PLATFORM);
  try {
    const list = await api("/api/dm/conversations?account_id=" + HUB_ACC);
    if (!isCurrent()) return;
    DM_CONVS = list;
    if ($("hb-dm")) $("hb-dm").textContent = list.length;
    const emptySub = unsupported
      ? (PLATFORM === "shipinhao" ? "请在桌面微信中查看或回复私信"
        : PLATFORM === "youtube" ? "YouTube 暂不提供站内私信"
        : "请点右上「打开浏览器收发」或使用官方 App")
      : "点右上「同步私信」";
    box.innerHTML = list.length ? list.map(convRow).join("")
      : `<div class="empty" style="padding:24px"><div class="empty-ic">${ic("i-send")}</div><div class="empty-t">${unsupported ? "暂不支持自动同步" : "暂无会话"}</div><div class="empty-sub">${esc(emptySub)}</div></div>`;
    if (DM_CONV) { const el = box.querySelector(`.dm-conv[data-conv="${cssAttr(DM_CONV)}"]`); if (el) el.classList.add("active"); }
  } catch (e) { if (!isCurrent()) return; box.innerHTML = `<div class="empty" style="padding:24px"><div class="empty-t">加载失败:${esc(e.message)}</div></div>`; }
}
function cssAttr(s) { return (s || "").toString().replace(/"/g, '\\"'); }
function convRow(c) {
  return `<div class="dm-conv" data-conv="${esc(c.conv_id)}" onclick="openDmConv(this.dataset.conv)">
    ${c.peer_avatar ? `<img class="avatar" src="${esc(safeMediaUrl(c.peer_avatar))}" referrerpolicy="no-referrer" alt="">` : `<span class="avatar"></span>`}
    <div class="meta"><b>${esc(c.peer_nickname)}</b><div class="last">${esc(c.last_text || "")}</div></div>
    ${c.unread_count ? `<span class="unread">${c.unread_count}</span>` : ""}
  </div>`;
}
const _WATCHED_DM_SYNCS = new Set();
window.addEventListener("creatorhub:progress:update", e => {
  const task = e?.detail?.task;
  if (!task || task.category !== "dm_sync") return;
  if (typeof CURRENT_TAB !== "undefined" && CURRENT_TAB === "hub") {
    syncDmPlatformUI();
  }
  if (!["completed", "failed", "canceled", "skipped"].includes(task.status)) return;
  if (_WATCHED_DM_SYNCS.has(task.task_key)) {
    _WATCHED_DM_SYNCS.delete(task.task_key);
    const r = task.extra?.result;
    if (task.status === "failed") {
      toast("私信同步失败:" + (task.error || "未知错误"), "err", 7000);
    } else if (task.status === "skipped" || r?.skipped) {
      if (r?.cached) toast(`检查间隔保护中，已展示 ${r.fetched} 个现有会话`, "ok");
      else toast(`检查间隔保护中：${r?.reason || task.error || "请稍后再试"}`, "info");
    } else if (r) {
      toast(`同步完成：${r.fetched} 个会话，新增消息 ${r.added}`, "ok");
    }
  }
  if (typeof CURRENT_TAB !== "undefined" && CURRENT_TAB === "hub" && String(HUB_ACC) === String(task.account_id)) {
    syncDmPlatformUI();
    refreshDmConvs();
    refreshDmAutomation();
  }
});
async function syncDm() {
  if (!HUB_ACC) { toast("请先选择账号", "err"); return; }
  const unsupported = dmUnsupportedReason(PLATFORM);
  if (unsupported) { toast(unsupported, "info", 6000); return; }
  const btn = evtBtn() || $("dm-sync-btn");
  const restore = btnLoading(btn, "提交中");
  try {
    const r = await api("/api/accounts/" + HUB_ACC + "/dm/sync?async_mode=true", { method: "POST", quiet: true });
    if (r && r.async && r.queued) {
      if (r.task_key) _WATCHED_DM_SYNCS.add(r.task_key);
      restore();
      syncDmPlatformUI();
      toast(
        r.already_running
          ? "该账号私信正在后台同步中，可在顶栏「活动中心」查看进度"
          : "已开始后台同步私信，可在顶栏「活动中心」查看进度",
        "info",
        4200,
      );
      return;
    }
    if (r.skipped && r.cached) toast(`检查间隔保护中，已展示 ${r.fetched} 个现有会话`, "ok");
    else if (r.skipped) toast(`检查间隔保护中，请稍后再试`, "ok");
    else toast(`同步完成：${r.fetched} 个会话，新增消息 ${r.added}`, "ok");
    refreshDmConvs();
    refreshDmAutomation();
  } catch (e) {
    toast("同步失败:" + e.message, "err");
  } finally {
    restore();
    syncDmPlatformUI();
  }
}
async function openDmConv(convId) {
  DM_CONV = convId;
  DM_NEW_TARGET = "";
  const isCurrent = beginViewRequest("open-dm-conv", () => `${HUB_ACC}:${DM_CONV}`);
  const accountId = HUB_ACC;
  document.querySelectorAll("#dm-convs .dm-conv").forEach(e => e.classList.toggle("active", e.dataset.conv === convId));
  const thread = $("dm-thread");
  if (thread) thread.innerHTML = `<div class="empty"><div class="empty-t">加载聊天记录…</div></div>`;
  // 抖音:点开会话时无头拉历史(imapi get_by_conversation),落库后再渲染
  if (PLATFORM === "douyin" || PLATFORM === "xhs") {
    try { await api(`/api/accounts/${accountId}/dm/conversations/${encodeURIComponent(convId)}/fetch-history`, { method: "POST" }); }
    catch (e) { /* 拉取失败也照常显示库里已有的(最后一条) */ }
  }
  if (!isCurrent()) return;
  markDmRead(convId);
  await refreshDmMessages();
}

function normalizeDmTarget(value) {
  let target = String(value || "").trim();
  if (!target) return "";
  try {
    const url = new URL(target);
    if (url.protocol !== "https:" || !/(^|\.)douyin\.com$/i.test(url.hostname)) return "";
    const match = url.pathname.match(/\/user\/([^/?#]+)/);
    if (!match) return "";
    target = decodeURIComponent(match[1]);
  } catch (_) {}
  return target.replace(/^@/, "").trim();
}

async function startNewDm() {
  if (!HUB_ACC) { toast("请先选择账号", "err"); return; }
  if (PLATFORM !== "douyin") return;
  const raw = await uiPrompt({
    title: "发起新私信",
    hint: "填写对方抖音号、主页链接或 sec_uid。抖音号会先精确解析为内部 UID。",
    placeholder: "抖音号 / https://www.douyin.com/user/...",
  });
  if (raw === null) return;
  const target = normalizeDmTarget(raw);
  if (!target) { toast("目标用户不能为空", "err"); return; }
  DM_CONV = null;
  DM_NEW_TARGET = target;
  document.querySelectorAll("#dm-convs .dm-conv").forEach(e => e.classList.remove("active"));
  const thread = $("dm-thread");
  if (thread) thread.innerHTML = `<div class="empty"><div class="empty-ic">${ic("i-send")}</div><div class="empty-t">新私信</div><div class="empty-sub">目标 ${esc(target)}</div></div>`;
  const input = $("dm-input");
  if (input) { input.placeholder = "输入第一条私信…"; input.focus(); }
}

function dmRuleSummary(rule) {
  const trigger = rule.match_mode === "all" ? "全部文本消息" : (rule.keywords || []).join("、");
  const mode = rule.review_before_send ? "先审核" : "自动入队";
  return `<div class="dm-auto-row">
    <div class="grow"><b>${esc(rule.name)}</b>${rule.enabled ? "" : " · 已停用"}<div class="sub">${esc(trigger)} · ${mode} · 延迟 ${rule.min_delay_seconds}-${rule.max_delay_seconds} 秒 · 冷却 ${Math.round(rule.cooldown_seconds / 3600)} 小时</div></div>
    <button class="ghost sm" onclick="toggleDmRule(${rule.id})">${rule.enabled ? "停用" : "启用"}</button>
    <button class="ghost sm" onclick="deleteDmRule(${rule.id})">删除</button>
  </div>`;
}
function dmDraftSummary(task) {
  return `<div class="dm-auto-row">
    <div class="grow"><b>${esc(task.target_nick || "私信会话")}</b><div class="sub">${esc(task.content || "")}</div></div>
    <button class="ghost sm" onclick="editDmDraft(${task.id})">编辑</button>
    <button class="sm" onclick="approveDmDraft(${task.id})">通过</button>
    <button class="ghost sm" onclick="cancelDmDraft(${task.id})">取消</button>
  </div>`;
}
async function refreshDmAutomation() {
  const isCurrent = beginViewRequest("dm-automation", () => HUB_ACC);
  const panel = $("dm-auto-panel"), rulesBox = $("dm-auto-rules"), tasksBox = $("dm-auto-tasks");
  if (!panel || !rulesBox || !tasksBox) return;
  panel.style.display = PLATFORM === "xhs" ? "" : "none";
  if (PLATFORM !== "xhs" || !HUB_ACC) return;
  try {
    const [rules, tasks, monitor] = await Promise.all([
      api(`/api/dm/auto-reply-rules?account_id=${HUB_ACC}`),
      api(`/api/account-actions?account_id=${HUB_ACC}&limit=100`),
      api(`/api/accounts/${HUB_ACC}/dm/automation/status`)
    ]);
    if (!isCurrent()) return;
    const statusBox = $("dm-monitor-status");
    if (statusBox) {
      const live = monitor.realtime || {};
      const state = live.connected ? "实时监听已连接" : (live.state === "reconnecting" ? "实时监听重连中" : "低频补偿监听");
      statusBox.innerHTML = `<b>${state}</b> · 账号级监控 · 新会话自动纳入 · ${Math.round((monitor.fallback_interval_seconds || 600) / 60)} 分钟完整补偿检查`;
    }
    DM_AUTO_RULES = rules;
    rulesBox.innerHTML = rules.length ? rules.map(dmRuleSummary).join("") : `<div class="hint">暂无规则。建议先使用“先审核”观察一段时间。</div>`;
    DM_AUTO_TASKS = tasks;
    const drafts = tasks.filter(t => t.action === "send_dm" && t.source_rule_id && t.status === "draft");
    tasksBox.innerHTML = drafts.length ? drafts.map(dmDraftSummary).join("") : `<div class="hint">暂无待审核回复</div>`;
  } catch (e) { if (isCurrent()) rulesBox.innerHTML = `<div class="hint">加载失败：${esc(e.message)}</div>`; }
}
async function saveDmRule() {
  if (!HUB_ACC) { toast("请先选择账号", "err"); return; }
  const keywords = ($("dm-rule-keywords").value || "").split(/[，,]/).map(x => x.trim()).filter(Boolean);
  const excludes = ($("dm-rule-excludes").value || "").split(/[，,]/).map(x => x.trim()).filter(Boolean);
  const templates = ($("dm-rule-templates").value || "").split(/\r?\n/).map(x => x.trim()).filter(Boolean);
  const body = {
    account_id: +HUB_ACC, name: ($("dm-rule-name").value || "自动回复").trim(),
    enabled: true, match_mode: "keywords", keywords, exclude_keywords: excludes,
    reply_templates: templates, review_before_send: !$("dm-rule-auto").checked,
    min_delay_seconds: +$("dm-rule-delay-min").value || 75,
    max_delay_seconds: +$("dm-rule-delay-max").value || 300,
    cooldown_seconds: (+$("dm-rule-cooldown").value || 6) * 3600,
    max_message_age_seconds: 1800
  };
  try {
    await api("/api/dm/auto-reply-rules", { method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body) });
    toast("自动回复规则已保存", "ok"); refreshDmAutomation();
  } catch (e) { toast("保存失败：" + e.message, "err"); }
}
async function deleteDmRule(id) {
  try { await api(`/api/dm/auto-reply-rules/${id}`, {method:"DELETE"}); toast("规则已删除", "ok"); refreshDmAutomation(); }
  catch (e) { toast("删除失败：" + e.message, "err"); }
}
async function toggleDmRule(id) {
  const rule = DM_AUTO_RULES.find(r => +r.id === +id); if (!rule) return;
  const body = Object.assign({}, rule, {enabled: !rule.enabled});
  try {
    await api(`/api/dm/auto-reply-rules/${id}`, {method:"PUT", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)});
    toast(body.enabled ? "规则已启用" : "规则已停用", "ok"); refreshDmAutomation();
  } catch (e) { toast("更新失败：" + e.message, "err"); }
}
async function approveDmDraft(id) {
  try { await api(`/api/account-actions/${id}/approve`, {method:"POST"}); toast("已进入限速发送队列", "ok"); refreshDmAutomation(); }
  catch (e) { toast("通过失败：" + e.message, "err"); }
}
async function cancelDmDraft(id) {
  try { await api(`/api/account-actions/${id}/cancel`, {method:"POST"}); toast("草稿已取消", "ok"); refreshDmAutomation(); }
  catch (e) { toast("取消失败：" + e.message, "err"); }
}
async function editDmDraft(id) {
  const current = (DM_AUTO_TASKS.find(t => +t.id === +id) || {}).content || "";
  const content = await uiPrompt({ title: "编辑回复内容", hint: "保存只更新草稿，不会发送消息。", value: current, multiline: true, rows: 4,
    submit: value => {
      if (!value.trim()) uiEditorError("回复内容不能为空", "ui-inp");
      return api(`/api/account-actions/${id}`, {method:"PUT", headers:{"Content-Type":"application/json"}, body:JSON.stringify({content:value.trim()})});
    },
  });
  if (content === null) return;
  toast("草稿已更新", "ok"); refreshDmAutomation();
}
// 标记已读:清红点,刷新左侧列表
function markDmRead(convId) {
  if (!HUB_ACC || !convId) return;
  api(`/api/accounts/${HUB_ACC}/dm/conversations/${convId}/mark-read`, { method: "POST" })
    .then(() => refreshDmConvs()).catch(() => {});
}
// 分享视频卡片(msg_type=8):封面+标题+作者,点击跳抖音该视频
function dmVideoCard(c) {
  const url = c.item_id ? `https://www.douyin.com/video/${encodeURIComponent(c.item_id)}` : "#";
  const cover = c.cover
    ? `<img src="${esc(safeMediaUrl(c.cover))}" loading="lazy" referrerpolicy="no-referrer" onerror="this.style.display='none'">`
    : "";
  const avatar = c.avatar
    ? `<img class="av" src="${esc(safeMediaUrl(c.avatar))}" loading="lazy" referrerpolicy="no-referrer" onerror="this.style.display='none'">`
    : "";
  return `<a class="dm-vcard" href="${url}" target="_blank" rel="noopener">
    <div class="cov">${cover}<span class="play">▶</span></div>
    <div class="meta">
      <div class="ttl">${esc(c.title || "[视频]")}</div>
      <div class="au">${avatar}<span>${esc(c.author || "")}</span></div>
    </div>
  </a>`;
}
function dmBody(m) {
  if (m.card && m.card.kind === "video") return dmVideoCard(m.card);
  return esc(m.text);
}
async function refreshDmMessages() {
  const isCurrent = beginViewRequest("dm-messages", () => `${HUB_ACC}:${DM_CONV}`);
  const thread = $("dm-thread"); if (!thread || !HUB_ACC || !DM_CONV) return;
  try {
    const msgs = await api(`/api/dm/messages?account_id=${HUB_ACC}&conv_id=${encodeURIComponent(DM_CONV)}`);
    if (!isCurrent()) return;
    thread.innerHTML = msgs.length
      ? msgs.map(m => `<div class="dm-bubble ${m.direction === "out" ? "out" : "in"}${m.card ? " card" : ""}">${dmBody(m)}<span class="t">${fmtTime(m.create_time)}</span></div>`).join("")
      : `<div class="empty"><div class="empty-t">暂无消息记录</div><div class="empty-sub">该会话没有可拉取的历史(或对方为系统号)</div></div>`;
    thread.scrollTop = thread.scrollHeight;
  } catch (e) { if (!isCurrent()) return; thread.innerHTML = `<div class="empty"><div class="empty-t">加载失败:${esc(e.message)}</div></div>`; }
}
async function sendDm() {
  const inp = $("dm-input"); const text = (inp.value || "").trim();
  if (!HUB_ACC) { toast("请先选择账号", "err"); return; }
  if (!DM_CONV && !DM_NEW_TARGET) { toast("请选择会话或点“新私信”", "err"); return; }
  if (!text) return;
  const c = DM_CONVS.find(x => x.conv_id === DM_CONV) || {};
  const accountId = HUB_ACC, conversationId = DM_CONV, newTarget = DM_NEW_TARGET;
  const numericTarget = /^\d+$/.test(newTarget);
  await withBusy(evtBtn(), "发送中", async () => {
    try {
      const result = await api("/api/account-actions", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          account_id: +accountId, action: "send_dm",
          target_uid: c.peer_uid || (numericTarget ? newTarget : ""),
          target_sec_uid: c.peer_sec_uid || (!numericTarget ? newTarget : ""),
          target_nick: c.peer_nickname || "", conv_id: conversationId || "",
          content: text, run_now: true,
        })
      });
      if (HUB_ACC === accountId && DM_CONV === conversationId && inp.value.trim() === text) inp.value = "";
      toast(result.ran ? "已发送" : `任务 #${result.id} 已保留：${result.execution_error || "等待队列发送"}`, result.ran ? "ok" : "info", 6000);
      // 发完重拉历史,展示刚发出的消息(imapi 有短暂延迟,稍等再拉)
      await new Promise(r => setTimeout(r, 700));
      if (HUB_ACC !== accountId || DM_CONV !== conversationId) return;
      if (conversationId) await openDmConv(conversationId);
      else {
        await refreshDmConvs();
        const created = DM_CONVS.find(row =>
          String(row.peer_uid || "") === newTarget || String(row.peer_sec_uid || "") === newTarget);
        if (created) {
          DM_NEW_TARGET = "";
          inp.placeholder = "输入私信内容…";
          await openDmConv(created.conv_id);
        }
      }
    } catch (e) { toast("发送失败:" + e.message, "err"); }
  });
}
const MONITOR_ACCOUNT_REQUIRED = ["douyin", "xhs", "rednote", "tiktok", "instagram", "twitter", "facebook", "youtube"];
const WATCH_ACCOUNT_REQUIRED = ["xhs", "rednote", "tiktok", "instagram", "twitter", "facebook", "youtube"];

function _accountRoleTag(a, showCrawlWarn = false) {
  const role = String(a?.account_role || "hybrid").toLowerCase();
  if (role === "publish") return showCrawlWarn ? " · 发布主号(禁外采)" : " · 发布主号";
  if (role === "crawler") return " · 仅采集号";
  return "";
}
function _preferCrawlAccounts(list) {
  return [...list].sort((a, b) => {
    const aPub = String(a?.account_role || "hybrid").toLowerCase() === "publish" ? 1 : 0;
    const bPub = String(b?.account_role || "hybrid").toLowerCase() === "publish" ? 1 : 0;
    if (aPub !== bPub) return aPub - bPub;
    const aAct = a?.status === "active" ? 0 : 1;
    const bAct = b?.status === "active" ? 0 : 1;
    return aAct - bAct;
  });
}
function accOptions(list, ph, opts = {}) {
  const ordered = opts.preferCrawler ? _preferCrawlAccounts(list) : list;
  return `<option value="">${ph}</option>` +
    ordered.map(a => `<option value="${a.id}">${esc(a.nickname)}${a.has_creator ? " · 创作号" : ""}${_accountRoleTag(a, !!opts.preferCrawler)}${a.status === "invalid" ? "（登录失效）" : ""}</option>`).join("");
}
// 首次进入平台才默认选第一个账号。后台同步时保留选择；原账号失效则留空，避免悄悄换号。
function syncAccountOptions(sel, list, placeholder, { preferCrawler = false, defaultId = "", localOnly = false } = {}) {
  const current = sel.value;
  const firstLoad = sel.dataset.accountPlatform !== PLATFORM;
  const options = accOptions(list, placeholder, { preferCrawler });
  if (!firstLoad && sel._accountOptions === options && sel._localOnly === localOnly) return;
  sel._accountOptions = options;
  sel._localOnly = localOnly;
  sel.innerHTML = options;
  sel.value = localOnly ? "" : list.some(a => String(a.id) === current) ? current
    : firstLoad ? String(defaultId || "") : "";
  if (list.length || localOnly) sel.dataset.accountPlatform = PLATFORM;
  sel._csSync?.();
}
function monitorAccounts(platform) {
  return _preferCrawlAccounts(ACCOUNTS.filter(a => a.platform === platform && a.status === "active"
    && (a.has_monitor_session ?? (!MONITOR_ACCOUNT_REQUIRED.includes(platform) || platform === "douyin" || a.has_storage || a.has_creator))));
}
function collectionAccounts(platform, accounts = ACCOUNTS) {
  return _preferCrawlAccounts(accounts.filter(a => a.platform === platform && a.status === "active"
    && a.has_storage && a.account_role !== "publish"));
}
function populateAccountSelect() {
  const sel = $("t-acc"); if (!sel) return;
  const required = MONITOR_ACCOUNT_REQUIRED.includes(PLATFORM);
  const channels = PLATFORM === "shipinhao";
  const platformName = PF_NAME[PLATFORM] || "当前平台";
  const list = monitorAccounts(PLATFORM);
  syncAccountOptions(sel, list,
    required ? (list.length ? `请选择${platformName}账号(必选)` : `暂无可用${platformName}账号`) : channels ? "默认走本机微信客户端（无需账号）" : "不指定账号（匿名抓取）",
    { preferCrawler: true, localOnly: channels, defaultId: required && list.find(a => a.account_role !== "publish")?.id },
  );
  if ($("t-acc-wrap")) $("t-acc-wrap").style.display = channels ? "none" : "";
}
function collectionRequiresAccount(platform = PLATFORM) {
  return platform !== "shipinhao";
}
function populateCollectionAccount() {
  const sel = $("col-account"); if (!sel) return;
  const platformName = PF_NAME[PLATFORM] || "平台";
  const requiresAccount = collectionRequiresAccount(PLATFORM);
  const channels = PLATFORM === "shipinhao";
  const list = collectionAccounts(PLATFORM);
  const placeholder = requiresAccount
    ? (list.length ? `请选择${platformName}账号` : "请先登录采集号或混合号")
    : "使用本机微信通道（无需网页账号）";
  syncAccountOptions(sel, list, placeholder, { preferCrawler: true, localOnly: !requiresAccount, defaultId: list[0]?.id });
  sel.required = requiresAccount;
  if ($("col-account-wrap")) $("col-account-wrap").style.display = (channels && !requiresAccount) ? "none" : "";
  if (!requiresAccount) setFieldError(sel, "");
}
function onWatchKindChange() {
  applyWatchForm(true);
}
function onWatchModeChange() {
  if (PLATFORM === "douyin" && $("w-mode")?.value === "creator" && $("w-kind")?.value === "video") {
    $("w-kind").value = "user";
    $("w-kind")._csSync?.();
  }
  applyWatchForm(false);
}
function applyWatchForm(resetFeedback = false) {
  const kind = $("w-kind")?.value || "auto";
  const isVideo = kind === "video";
  const isDouyin = PLATFORM === "douyin";
  if ($("w-recent-wrap")) $("w-recent-wrap").hidden = isVideo;
  if ($("w-days-wrap")) $("w-days-wrap").hidden = isVideo;
  // 抖音创作中心模式只支持「账号」类型；切为单条视频时自动回退到公开评论区并隐藏来源切换
  if (isDouyin && isVideo && $("w-mode") && $("w-mode").value === "creator") {
    $("w-mode").value = "public";
    $("w-mode")._csSync?.();
  }
  if ($("w-mode-wrap")) {
    $("w-mode-wrap").style.display = (isDouyin && !isVideo) ? "" : "none";
  }
  populateWatchAccount();
  if (resetFeedback && typeof resetWatchTargetState === "function") resetWatchTargetState();
}
function populateWatchAccount() {
  const sel = $("w-acc"); if (!sel) return;
  const channels = PLATFORM === "shipinhao";
  const required = WATCH_ACCOUNT_REQUIRED.includes(PLATFORM);
  const creatorOnly = PLATFORM === "douyin" && $("w-mode") && $("w-mode").value === "creator";
  const baseList = ACCOUNTS.filter(a => a.status === "active" && (creatorOnly ? a.has_creator
    : !required || a.has_storage || a.has_creator));
  const list = creatorOnly ? baseList : _preferCrawlAccounts(baseList);
  const ph = required
    ? (list.length ? `请选择${PF_NAME[PLATFORM] || "当前平台"}账号(必选)` : `暂无可用${PF_NAME[PLATFORM] || "当前平台"}账号`)
    : (creatorOnly ? (list.length ? "请选择创作者账号(必选)" : "无创作者账号,请先创作者登录") : channels ? "默认走本机微信客户端（无需账号）" : "不指定账号");
  syncAccountOptions(sel, list, ph, { preferCrawler: !creatorOnly, localOnly: channels, defaultId: (required || creatorOnly) && list[0]?.id });
  if ($("w-acc-wrap")) $("w-acc-wrap").style.display = channels ? "none" : "";
}
function populateDanmakuAccount() {
  const sel = $("d-w-acc"); if (!sel) return;
  const pf = PLATFORM === "bilibili" ? "bilibili" : "douyin";
  const creatorOnly = pf === "douyin" && $("d-w-mode") && $("d-w-mode").value === "creator";
  const baseList = ACCOUNTS.filter(a => a.platform === pf && a.status === "active" && (!creatorOnly || a.has_creator));
  const list = creatorOnly ? baseList : _preferCrawlAccounts(baseList);
  const ph = creatorOnly ? (list.length ? "请选择创作者账号(必选)" : "无创作者账号,请先创作者登录") : "不指定账号";
  syncAccountOptions(sel, list, ph, { preferCrawler: !creatorOnly, defaultId: creatorOnly && list[0]?.id });
}
function applyDanmakuForm(resetFeedback = false) {
  const isBili = PLATFORM === "bilibili";
  if (isBili && $("d-w-mode") && $("d-w-mode").value === "creator") {
    $("d-w-mode").value = "public";
    $("d-w-mode")._csSync?.();
  }
  if ($("d-w-mode-wrap")) $("d-w-mode-wrap").style.display = isBili ? "none" : "";
  const kind = $("d-w-kind") ? $("d-w-kind").value : "auto";
  const mode = !isBili && $("d-w-mode") ? $("d-w-mode").value : "public";
  const isVideo = kind === "video";
  const recentWrap = $("d-w-recent-wrap");
  const daysWrap = $("d-w-days-wrap");
  if (recentWrap) recentWrap.hidden = isVideo;
  if (daysWrap) daysWrap.hidden = isVideo;
  const urlLabel = $("d-w-url-label");
  if (urlLabel) urlLabel.textContent = isBili
    ? (isVideo ? "视频链接 / 完整分享文案 / BV 或 av 号" : kind === "user" ? "UP 主空间主页 / 完整分享文案 / mid" : "视频 BV/av / 空间主页 / 完整分享文案")
    : (isVideo ? "视频 / 完整分享文案 / aweme_id" : kind === "user" ? "账号主页 / 完整分享文案 / sec_uid" : "视频 / 账号主页 / 完整分享文案 / ID");
  if ($("d-w-url")) $("d-w-url").placeholder = isBili
    ? (isVideo ? "粘贴哔哩哔哩视频分享文案、链接或 BV/av 号" : kind === "user" ? "粘贴空间主页链接或 UP 主 mid" : "直接粘贴整段哔哩哔哩分享文案，将自动识别视频或 UP 主")
    : (isVideo ? "粘贴视频分享文案、作品链接或 aweme_id" : kind === "user" ? "粘贴主页分享文案、账号主页或 sec_uid" : "直接粘贴整段抖音分享文案，将自动识别视频或账号");
  if (resetFeedback) resetDanmakuTargetState();
  const accLabel = $("d-w-acc-label");
  if (accLabel) accLabel.textContent = mode === "creator"
    ? "创作中心账号（必选）" : "播放页账号（可选）";
  const depthLabel = $("d-w-depth-label");
  if (depthLabel) depthLabel.textContent = mode === "creator"
    ? "创作中心翻页深度" : "弹幕加载轮次";
  const probeWrap = $("d-w-probe-wrap");
  if (probeWrap) probeWrap.hidden = mode === "creator" || isBili;
  populateDanmakuAccount();
}
const _WATCHED_PROFILE_REFRESHES = new Set();
function _toastProfileRefreshResult(r) {
  if (!r) return;
  if (r.skipped) {
    toast("本次未执行资料刷新:" + (r.reason || "账号当前不可探测"), "info");
    return;
  }
  if (["xhs", "rednote"].includes(r.platform || PLATFORM) && r.login_scope === "creator" && !r.has_read_login) {
    toast("创作平台登录有效，资料已更新；主站读取登录尚未配置", "info", 8000);
    return;
  }
  const refreshedPlatform = r.platform || PLATFORM;
  const idLbl = refreshedPlatform === "xhs" ? " · 小红书号 "
    : refreshedPlatform === "kuaishou" ? " · 快手号 "
    : refreshedPlatform === "shipinhao" ? " · 视频号 "
    : refreshedPlatform === "tiktok" ? " · TikTok号 "
    : refreshedPlatform === "rednote" ? " · Rednote号 " : refreshedPlatform === "bilibili" ? " · UID " : " · 抖音号 ";
  toast("资料已更新，登录状态已恢复:" + (r.nickname || "") + (r.douyin_id ? idLbl + r.douyin_id : ""), "ok");
}
window.addEventListener("creatorhub:progress:update", e => {
  const task = e?.detail?.task;
  if (!task || task.category !== "account_probe" || task.extra?.kind !== "account_refresh") return;
  if (!["completed", "failed", "canceled", "skipped"].includes(task.status)) return;
  if (_WATCHED_PROFILE_REFRESHES.has(task.task_key)) {
    _WATCHED_PROFILE_REFRESHES.delete(task.task_key);
    const r = task.extra?.result;
    if (task.status === "failed") {
      toast("刷新失败:" + (task.error || "未知错误"), "err", 7000);
    } else if (task.status === "skipped") {
      toast("本次未执行资料刷新:" + (r?.reason || task.error || "账号当前不可探测"), "info");
    } else {
      _toastProfileRefreshResult(r);
    }
  }
  refreshAccounts({ quiet: true });
  window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
});
async function refreshProfile(id) {
  const btn = evtBtn();
  const restore = btnLoading(btn, "提交中");
  try {
    const r = await api("/api/accounts/" + id + "/refresh-profile?async_mode=true", { method: "POST", quiet: true });
    if (r && r.async && r.queued) {
      if (r.task_key) _WATCHED_PROFILE_REFRESHES.add(r.task_key);
      toast(
        r.already_running
          ? "该账号正在后台刷新资料，可在顶栏「活动中心」查看进度"
          : "已开始后台刷新账号资料，可在顶栏「活动中心」查看实时进度",
        "info",
        4200,
      );
      return;
    }
    _toastProfileRefreshResult(r);
    await refreshAccounts({ quiet: true });
    window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
  } catch (e) {
    toast("刷新失败:" + e.message, "err");
  } finally {
    restore();
  }
}
async function setProxy(id) {
  const a = findAnyAccount(id);
  const cur = a && a.has_proxy ? a.proxy : "";
  const curId = a ? a.proxy_id : null;
  const pf = a ? a.platform : PLATFORM;
  const pfLabel = (typeof PF_NAME !== "undefined" && PF_NAME[pf]) ? PF_NAME[pf] : (pf || "当前平台");
  let apiResult = null;
  const choice = await uiProxyPicker({
    title: `账号代理配置${a && a.nickname ? " · " + a.nickname : ""}`,
    hint: `所属平台：${pfLabel}。建议尽量保持「一号一独立代理」；切换代理后会自动关闭该账号当前常驻浏览器上下文，下次任务使用新网络出口。`,
    platform: pf,
    currentProxy: cur,
    currentProxyId: curId,
    isAccountEdit: true,
    okText: "保存代理配置",
    busyText: "保存中",
    submit: async picked => {
      if (picked.mode === "auto") {
        apiResult = await api("/api/accounts/" + id + "/assign-proxy", { method: "POST" });
      } else {
        apiResult = await api("/api/accounts/" + id + "/proxy", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ proxy: picked.proxy }),
        });
      }
    },
  });
  if (!choice || !apiResult) return;
  if (choice.mode === "auto") {
    toast("已从代理池分配：" + apiResult.proxy, "ok");
  } else {
    toast(choice.proxy ? "代理已设置：" + apiResult.proxy : "已清除代理，当前改用本机直连", "ok");
  }
  if (apiResult.warning) {
    setTimeout(() => toast("⚠️ " + apiResult.warning, "info", 7000), 280);
  }
  refreshAccounts();
  refreshProxies();
  window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
}

async function setBrowserBackend(id) {
  const account = findAnyAccount(id);
  if (!account) return;
  let catalog;
  try {
    catalog = await api("/api/browser-backends");
  } catch (e) {
    toast("读取浏览器环境失败:" + e.message, "err");
    return;
  }
  const isXhs = account.platform === "xhs";
  const options = browserChoiceOptions(catalog, { localOnly: false, includeAdspower: true });
  const currentChoice = account.browser_backend === "adspower"
    ? "adspower"
    : account.browser_backend === "fingerprint_chromium" && account.browser_runtime_id
      ? `fingerprint_chromium::${account.browser_runtime_id}`
      : (account.browser_backend || "default");

  const payload = await new Promise(resolve => {
    _uiResolve = resolve; _uiCancelVal = null;
    $("ui-body").innerHTML = `
      <div class="prelogin-section">
        <div class="prelogin-sec-head">
          <span class="prelogin-sec-title">${ic("i-monitor")}<span>浏览器内核 / 外部环境</span></span>
        </div>
        <select id="acc-be-select" style="width:100%" aria-label="浏览器内核">
          ${options.map(o => `<option value="${esc(o.value)}"${o.value === currentChoice ? " selected" : ""}${o.disabled ? " disabled" : ""}>${esc(o.label)}</option>`).join("")}
        </select>
      </div>
      <div class="prelogin-section" id="acc-be-ads-box" hidden style="margin-bottom:0">
        <div class="prelogin-sec-head">
          <span class="prelogin-sec-title">${ic("i-monitor")}<span>绑定 AdsPower 环境</span></span>
          <a class="adsp-inline-link" style="font-size:11px" href="${ADSPOWER_REFERRAL_URL}" target="_blank" rel="noopener noreferrer">获取 AdsPower ${ic("i-external")}</a>
        </div>
        <div id="acc-be-ads-mount"></div>
      </div>`;
    const sel = $("acc-be-select");
    const adsBox = $("acc-be-ads-box");
    enhanceSelect(sel);

    const adsPicker = mountAdspowerPickerControl($("acc-be-ads-mount"), {
      platform: account.platform,
      excludeAccountId: account.id,
      initialProfileId: account.external_profile_id || "",
      initialProfileName: account.external_profile_name || "",
      onSummary: text => {
        if (!_uiBusy && $("ui-feedback") && browserChoiceParts(sel.value).backend === "adspower") {
          uiEditorNotice(text, false);
        }
      },
    });

    const syncAdsBox = () => {
      const isAds = browserChoiceParts(sel.value).backend === "adspower";
      adsBox.hidden = !isAds;
      if (isAds) {
        adsPicker.ensureLoaded();
        adsPicker.emitSummary();
      } else if (!$("ui-feedback")?.hidden && !_uiBusy && $("ui-feedback")) {
        uiEditorNotice("", false);
      }
    };
    sel.addEventListener("change", syncAdsBox);

    _uiGetVal = () => {
      const choice = browserChoiceParts(sel.value);
      const picked = choice.backend === "adspower" ? adsPicker.getValue() : { profileId: "", profileName: "" };
      return {
        browser_backend: choice.backend,
        browser_runtime_id: choice.runtimeId,
        external_profile_id: picked.profileId,
        external_profile_name: picked.profileName,
      };
    };
    _uiOpen(
      "账号浏览器环境",
      isXhs
        ? `${account.nickname} · 单号推荐系统 Chrome/CDP；多号推荐 Fingerprint Chromium 或绑定 AdsPower 独立环境。`
        : `${account.nickname} · 切换时会关闭该账号当前浏览器，下次任务使用新内核。`,
      {
        okText: "保存切换",
        wide: true,
        submit: async val => {
          if (val.browser_backend === "adspower" && !val.external_profile_id) {
            throw new Error("请先选择或填写一个 AdsPower 环境 ID");
          }
        },
      },
    );
    syncAdsBox();
  });
  if (!payload) return;
  try {
    const result = await api(`/api/accounts/${id}/browser-backend`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    toast("浏览器环境已切换：" + loginEnvironmentText(result.environment), "ok");
    refreshAccounts();
    window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
  } catch (e) {
    toast("切换失败:" + e.message, "err");
  }
}

let ADSPOWER_PROFILES = [];
let ADSPOWER_SAVED_CFG = {
  api_url: "http://127.0.0.1:50325",
  api_key_set: false,
  close_on_idle: true,
};

function _readAdspowerFormState() {
  const apiUrl = String(($("adspower-api-url") || {}).value || "").trim();
  const apiKey = String(($("adspower-api-key") || {}).value || "").trim();
  const closeIdle = Boolean(($("adspower-close-idle") || {}).checked);
  return { apiUrl, apiKey, closeIdle };
}

function _hasUnsavedAdspowerChanges() {
  const { apiUrl, apiKey, closeIdle } = _readAdspowerFormState();
  if (apiKey) return true;
  const savedUrl = String(ADSPOWER_SAVED_CFG.api_url || "http://127.0.0.1:50325").trim().replace(/\/+$/, "");
  const curUrl = (apiUrl || "http://127.0.0.1:50325").replace(/\/+$/, "");
  if (curUrl !== savedUrl) return true;
  if (closeIdle !== Boolean(ADSPOWER_SAVED_CFG.close_on_idle)) return true;
  return false;
}

function _applyAdspowerConfigUI(cfg) {
  const next = {
    api_url: (cfg && cfg.api_url) || "http://127.0.0.1:50325",
    api_key_set: Boolean(cfg && cfg.api_key_set),
    close_on_idle: !cfg || cfg.close_on_idle !== false,
  };
  ADSPOWER_SAVED_CFG = next;
  const urlInput = $("adspower-api-url");
  if (urlInput) urlInput.value = next.api_url;
  const keyInput = $("adspower-api-key");
  if (keyInput) {
    keyInput.value = "";
    keyInput.type = "password";
    keyInput.placeholder = next.api_key_set
      ? "已保存 API Key（留空保持不变）"
      : "在 AdsPower「API」页复制，免密可留空";
  }
  const eyeBtn = $("adspower-key-eye");
  if (eyeBtn) {
    eyeBtn.setAttribute("aria-pressed", "false");
    eyeBtn.setAttribute("aria-label", "显示 API Key");
    eyeBtn.innerHTML = ic("i-eye");
  }
  const keyBadge = $("adspower-key-badge");
  if (keyBadge) keyBadge.hidden = !next.api_key_set;
  const clearBtn = $("adspower-clear-key-btn");
  if (clearBtn) clearBtn.hidden = !next.api_key_set;
  const closeIdle = $("adspower-close-idle");
  if (closeIdle) closeIdle.checked = next.close_on_idle;
}

async function _persistAdspowerConfig({ clearApiKey = false } = {}) {
  const { apiUrl, apiKey, closeIdle } = _readAdspowerFormState();
  const res = await api("/api/external-browsers/adspower/config", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      api_url: apiUrl || "http://127.0.0.1:50325",
      api_key: clearApiKey ? null : (apiKey || null),
      clear_api_key: Boolean(clearApiKey),
      close_on_idle: closeIdle,
    }),
  });
  _applyAdspowerConfigUI(res.config || {
    api_url: apiUrl || "http://127.0.0.1:50325",
    api_key_set: clearApiKey ? false : (Boolean(apiKey) || ADSPOWER_SAVED_CFG.api_key_set),
    close_on_idle: closeIdle,
  });
  return res;
}

async function refreshAdspowerPanel() {
  const urlInput = $("adspower-api-url");
  if (!urlInput) return;
  try {
    const cfg = await api("/api/external-browsers/adspower/config");
    _applyAdspowerConfigUI(cfg);
  } catch (e) {
    // 忽略初始化读取失败，保持默认值
  }
}

async function saveAdspowerConfig({ silent = false } = {}) {
  const button = silent ? null : evtBtn();
  const run = async () => {
    try {
      await _persistAdspowerConfig();
      if (!silent) toast("AdsPower 配置已保存", "ok");
    } catch (e) {
      toast("保存失败：" + e.message, "err");
    }
  };
  if (button) await withBusy(button, "保存中", run);
  else await run();
}

async function clearAdspowerApiKey() {
  const button = evtBtn();
  await withBusy(button, "清除中", async () => {
    try {
      await _persistAdspowerConfig({ clearApiKey: true });
      const pill = $("adspower-status-pill");
      if (pill) {
        pill.className = "pill bare";
        pill.textContent = "未检测";
      }
      toast("已清除保存的 AdsPower API Key", "info");
    } catch (e) {
      toast("清除失败：" + e.message, "err");
    }
  });
}

async function testAdspowerConnection() {
  const button = evtBtn();
  const pill = $("adspower-status-pill");
  const { apiUrl, apiKey } = _readAdspowerFormState();
  const hadUnsaved = _hasUnsavedAdspowerChanges();
  await withBusy(button, "检测中", async () => {
    try {
      const res = await api("/api/external-browsers/adspower/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          api_url: apiUrl || null,
          api_key: apiKey || null,
        }),
      });
      let autoSaved = false;
      if (hadUnsaved) {
        try {
          await _persistAdspowerConfig();
          autoSaved = true;
        } catch (_) {}
      }
      if (pill) {
        pill.className = "pill active";
        pill.textContent = "已连接";
      }
      toast(
        autoSaved
          ? "AdsPower 连接通过，已自动保存接口与 API Key"
          : (res.message || "AdsPower Local API 连接正常"),
        "ok",
      );
    } catch (e) {
      if (pill) {
        pill.className = "pill invalid";
        pill.textContent = "未连接";
      }
      toast("检测失败：" + e.message, "err", 7000);
    }
  });
}

function renderAdspowerProfiles() {
  const table = $("adspower-profiles-table");
  if (!table) return;
  const query = String(($("adspower-profile-search") || {}).value || "").trim().toLowerCase();
  const rows = ADSPOWER_PROFILES
    .map(item => ({ item, meta: adspowerProfileDisplay(item) }))
    .filter(({ meta }) => !query || meta.searchHay.includes(query));
  table.querySelector("tbody").innerHTML = rows.map(({ item, meta }) => {
    const boundHtml = (item.bound_accounts || []).map(
      b => `<span class="pill active" style="margin-right:4px">${esc((typeof PF_NAME !== "undefined" && PF_NAME[b.platform]) || b.platform)} · ${esc(b.nickname)}</span>`
    ).join("");
    const safeId = esc(meta.pid);
    const showSeq = meta.seq && !meta.title.includes(`#${meta.seq}`);
    const netText = [meta.ipCountry, meta.proxyLabel || meta.ip].filter(Boolean).join(" · ") || "代理由环境内配置";
    return `<tr>
      <td>
        <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap">
          ${showSeq ? `<span class="pill bare" style="font-family:var(--mono);font-size:11px;font-variant-numeric:tabular-nums">#${esc(meta.seq)}</span>` : ""}
          <b>${esc(meta.title)}</b>
          <code style="font-size:11px" title="${safeId}">${esc(meta.shortId)}</code>
        </div>
        ${meta.remark && meta.remark !== meta.title ? `<div class="mut" style="font-size:11px;margin-top:2px">${esc(meta.remark)}</div>` : ""}
        ${boundHtml ? `<div style="margin-top:4px">${boundHtml}</div>` : ""}
      </td>
      <td>
        <div style="font-size:12px">${esc(meta.groupName || "默认分组")}</div>
        <div class="mut" style="font-size:11px;margin-top:2px">${esc(netText)}</div>
      </td>
      <td class="acttd">
        <button type="button" class="ghost sm" data-ads-import-id="${safeId}" data-ads-import-name="${esc(meta.saveName)}" onclick="importAdspowerAccount(this.dataset.adsImportId, this.dataset.adsImportName, this)">${ic("i-plus")}免扫码导入</button>
      </td>
    </tr>`;
  }).join("") || empty(3, "未匹配到 AdsPower 环境", "i-inbox", "请确认 AdsPower 已创建 SunBrowser 环境或清空搜索词");
}

async function loadAdspowerProfiles({ silent = false } = {}) {
  const button = silent ? null : evtBtn();
  const wrap = $("adspower-profiles-wrap");
  const pill = $("adspower-status-pill");
  const pfSel = $("adspower-import-platform");
  if (!silent && pfSel && typeof PLATFORM === "string" && [...pfSel.options].some(o => o.value === PLATFORM)) {
    pfSel.value = PLATFORM;
  }
  const run = async () => {
    try {
      // 若输入框中刚填写了 API Key 或修改了地址但尚未点击「保存」，先自动保存再拉取，避免出现测通后拉取仍报 Require api-key。
      if (!silent && _hasUnsavedAdspowerChanges()) {
        await _persistAdspowerConfig();
      }
      const res = await api("/api/external-browsers/adspower/profiles?page=1&page_size=100");
      ADSPOWER_PROFILES = res.profiles || [];
      if (wrap) wrap.hidden = false;
      if (pill) {
        pill.className = "pill active";
        pill.textContent = `已连接 · ${ADSPOWER_PROFILES.length} 个环境`;
      }
      renderAdspowerProfiles();
      if (!silent) toast(`已读取 ${ADSPOWER_PROFILES.length} 个 AdsPower 环境`, "ok");
    } catch (e) {
      if (pill) {
        pill.className = "pill invalid";
        pill.textContent = "连接失败";
      }
      if (!silent) toast("拉取 AdsPower 环境失败：" + e.message, "err", 7000);
    }
  };
  if (button) await withBusy(button, "拉取中", run);
  else await run();
}

async function importAdspowerAccount(profileId, profileName, button) {
  const pfSel = $("adspower-import-platform");
  const roleSel = $("adspower-import-role");
  const platform = (pfSel && pfSel.value) || (typeof PLATFORM === "string" ? PLATFORM : "xhs");
  const accountRole = (roleSel && roleSel.value) || "publish";
  await withBusy(button || evtBtn(), "导入中", async () => {
    try {
      const res = await api("/api/external-browsers/adspower/import-account", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          profile_id: profileId,
          profile_name: profileName || "",
          platform,
          account_role: accountRole,
        }),
      });
      const acc = res.account || {};
      toast(`已免扫码导入 AdsPower 账号：${acc.nickname || profileId}`, "ok", 6000);
      await Promise.all([
        refreshAccounts(),
        loadAdspowerProfiles({ silent: true }),
      ]);
      window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
    } catch (e) {
      toast("导入失败：" + e.message, "err", 8000);
    }
  });
}

async function refreshBrowserRuntimes() {
  refreshAdspowerPanel();
  const table = $("runtime-table");
  if (!table) return;
  try {
    const result = await api("/api/browser-runtimes");
    BROWSER_RUNTIMES = result.runtimes || [];
    let rememberedRoot = "";
    try { rememberedRoot = localStorage.getItem("creatorhub-browser-runtime-root") || ""; } catch (e) {}
    BROWSER_RUNTIME_ROOT = rememberedRoot || result.root || "";
    const rootLabel = $("runtime-root");
    if (rootLabel) rootLabel.textContent = BROWSER_RUNTIME_ROOT || "尚未设置，扫描时输入";
    table.querySelector("tbody").innerHTML = BROWSER_RUNTIMES.map(runtime => {
      const state = !runtime.enabled ? "已停用" : runtime.available
        ? (runtime.status === "ok" ? "测试通过" : "可用") : "文件缺失";
      const stateClass = runtime.enabled && runtime.available
        ? "active" : runtime.status === "bad" ? "invalid" : "bare";
      return `<tr>
        <td>
          <div><b>${esc(runtime.name || runtime.runtime_id)}</b>
            ${runtime.is_default ? '<span class="pill active">默认</span>' : ""}
            <span class="pill ${stateClass}">${esc(state)}</span>
          </div>
          <div class="mut" style="font-size:11px;margin-top:3px">版本 ${esc(runtime.version || "未知")} · ${esc(runtime.runtime_id)}</div>
          <div class="mut" style="font-size:11px;margin-top:3px;word-break:break-all"><code>${esc(runtime.executable_path)}</code></div>
          ${runtime.compat_note ? `<div style="font-size:11px;margin-top:3px;color:var(--warn,#d97706)">${esc(runtime.compat_note)}</div>` : ""}
          ${runtime.last_error ? `<div style="font-size:11px;margin-top:3px;color:var(--danger)">${esc(runtime.last_error)}</div>` : ""}
        </td>
        <td class="acttd">
          <button class="ghost sm" onclick="testBrowserRuntime('${esc(runtime.runtime_id)}')">测试启动</button>
          ${runtime.is_default ? "" : `<button class="ghost sm" onclick="setDefaultBrowserRuntime('${esc(runtime.runtime_id)}')" ${runtime.enabled ? "" : "disabled"}>设为默认</button>`}
          <button class="ghost sm" onclick="toggleBrowserRuntime('${esc(runtime.runtime_id)}', ${runtime.enabled ? "false" : "true"})">${runtime.enabled ? "停用" : "启用"}</button>
          <button class="ghost sm danger" onclick="deleteBrowserRuntime('${esc(runtime.runtime_id)}')">${ic("i-trash")}移除</button>
        </td>
      </tr>`;
    }).join("") || empty(2, "尚未发现指纹内核", "i-inbox", "点击扫描目录，或手动添加 chrome.exe");
  } catch (e) {
    table.querySelector("tbody").innerHTML = empty(2, "读取内核列表失败", "i-info", e.message);
  }
}

async function scanBrowserRuntimes() {
  const button = evtBtn();
  const root = await uiPrompt({
    title: "扫描 Chromium 内核目录",
    hint: "输入当前机器上存放一个或多个 Chromium 版本的目录。路径按本机配置，不限定盘符或操作系统。",
    value: BROWSER_RUNTIME_ROOT,
    placeholder: "例如：浏览器安装目录或统一内核目录",
  });
  if (root === null) return;
  if (!root.trim()) { toast("请输入要扫描的目录", "err"); return; }
  await withBusy(button, "扫描中", async () => {
    try {
      const result = await api("/api/browser-runtimes/scan", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ root: root.trim() }),
      });
      BROWSER_RUNTIME_ROOT = result.root || root.trim();
      try { localStorage.setItem("creatorhub-browser-runtime-root", BROWSER_RUNTIME_ROOT); } catch (e) {}
      toast(`扫描完成：发现 ${result.found} 个内核，新增 ${result.created} 个`, "ok");
      await refreshBrowserRuntimes();
    } catch (e) { toast("扫描失败：" + e.message, "err"); }
  });
}

async function addBrowserRuntime() {
  const path = await uiPrompt({
    title: "添加 Chromium 内核",
    hint: "填写当前机器上 chrome/chromium 主程序的完整路径。程序只记录路径，不复制或移动浏览器文件。",
    value: "",
    placeholder: "chrome.exe、chrome 或 chromium 的完整路径",
  });
  if (path === null || !path.trim()) return;
  try {
    const result = await api("/api/browser-runtimes", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ executable_path: path.trim() }),
    });
    toast(`${result.created ? "已添加" : "已更新"}：${result.runtime.name}`, "ok");
    await refreshBrowserRuntimes();
  } catch (e) { toast("添加失败：" + e.message, "err"); }
}

async function testBrowserRuntime(runtimeId) {
  const button = evtBtn();
  await withBusy(button, "测试中", async () => {
    try {
      const result = await api(`/api/browser-runtimes/${encodeURIComponent(runtimeId)}/test`, { method: "POST" });
      const readback = result.canvas_readback_ok
        ? (result.webgl_readback_ok === false ? "Canvas 正常 / WebGL 受限" : "Canvas/WebGL 读回正常")
        : "Canvas 读回异常";
      const extras = [readback, result.compat_note || ""].filter(Boolean).join(" · ");
      toast(`内核启动正常（${extras}）：${result.user_agent || runtimeId}`, "ok", 8000);
    } catch (e) { toast("内核测试失败：" + e.message, "err", 8000); }
    await refreshBrowserRuntimes();
  });
}

async function setDefaultBrowserRuntime(runtimeId) {
  try {
    await api(`/api/browser-runtimes/${encodeURIComponent(runtimeId)}`, {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ is_default: true }),
    });
    toast("默认指纹内核已切换", "ok");
    await refreshBrowserRuntimes(); await refreshAccounts();
  } catch (e) { toast("切换失败：" + e.message, "err"); }
}

async function toggleBrowserRuntime(runtimeId, enabled) {
  try {
    await api(`/api/browser-runtimes/${encodeURIComponent(runtimeId)}`, {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled }),
    });
    toast(enabled ? "内核已启用" : "内核已停用", "ok");
    await refreshBrowserRuntimes(); await refreshAccounts();
  } catch (e) { toast("操作失败：" + e.message, "err"); }
}

async function deleteBrowserRuntime(runtimeId) {
  if (!await uiConfirm({
    title: "移除内核记录",
    message: "仅移除 CreatorHub 中的内核记录，不会删除原安装目录中的浏览器文件。",
    okText: "移除",
  })) return;
  try {
    await api(`/api/browser-runtimes/${encodeURIComponent(runtimeId)}`, { method: "DELETE" });
    toast("内核记录已移除", "ok");
    await refreshBrowserRuntimes();
  } catch (e) { toast("移除失败：" + e.message, "err"); }
}

function uiFingerprintEditor(account, fp, options = {}) {
  const preLogin = Boolean(options.preLogin);
  const disabled = new Set(fp.disable_spoofing || []);
  const env = account.environment || {};
  const compatDisabled = new Set(fp.compat_auto_disable_spoofing || env.compat_auto_disable_spoofing || []);
  const compatNote = String(fp.compat_note || env.compat_note || "");
  const runtimeVersion = String(env.runtime_version || fp.runtime_version || "");
  const runtimeMajor = Number(runtimeVersion.split(".")[0]) || 0;
  const gpuCustomSupported = runtimeMajor >= 139 && runtimeMajor < 144;
  const modeButtons = (name, options, current) => `<div class="fp-segment" data-fp-mode="${esc(name)}" role="group">` +
    options.map(option => `<button type="button" class="${option.value === current ? "active" : ""}" data-value="${esc(option.value)}" aria-pressed="${option.value === current ? "true" : "false"}"${option.disabled ? " disabled" : ""}>${esc(option.label)}</button>`).join("") + `</div>`;
  const surfaceMode = (name, label, custom = false) => {
    let current = disabled.has(name) ? "off" : "random";
    if (custom && gpuCustomSupported && (fp.gpu_vendor || fp.gpu_renderer)) current = "custom";
    const options = [{ value: "random", label: "随机" }];
    if (custom) options.push({ value: "custom", label: "自定义", disabled: !gpuCustomSupported });
    options.push({ value: "off", label: "关闭" });
    const desc = (name === "canvas" && compatDisabled.has("canvas"))
      ? "当前 150 内核已自动启用防崩保护（启动时自动附加 --disable-spoofing=canvas）"
      : "每个账号使用稳定且不同的取值";
    return `<div class="fp-config-row"><div><b>${esc(label)}</b><span>${esc(desc)}</span></div>${modeButtons(name, options, current)}</div>`;
  };
  const platformMode = fp.platform ? "custom" : "auto";
  const brandMode = fp.brand ? "custom" : "auto";
  const cpuMode = Number(fp.hardware_concurrency) > 0 ? "custom" : "auto";
  return new Promise(resolve => {
    _uiResolve = resolve; _uiCancelVal = null;
    $("ui-body").innerHTML = `
      <div class="hint" style="margin:0 0 14px">${preLogin
        ? "自动项会在启动前根据所选代理或本机出口 IP 生成；切换为自定义后可在第一次登录前逐项覆盖。登录成功后，此配置会随账号和独立 Profile 一起保存。"
        : "自动项会跟随来源 IP 生成；切换为自定义后可逐项编辑。保存后关闭该账号当前浏览器，下次启动应用新配置。"}</div>
      <div class="fp-edit-tabs" role="tablist" aria-label="浏览器指纹设置">
        <button type="button" class="ghost sm active" role="tab" id="fp-tab-basic" aria-controls="fp-panel-basic" tabindex="0" aria-selected="true" data-fp-tab="basic">基础设置</button>
        <button type="button" class="ghost sm" role="tab" id="fp-tab-advanced" aria-controls="fp-panel-advanced" tabindex="-1" aria-selected="false" data-fp-tab="advanced">高级设置</button>
      </div>
      <div class="fp-edit-panel active" id="fp-panel-basic" role="tabpanel" aria-labelledby="fp-tab-basic" data-fp-panel="basic">
        <div class="fp-runtime-summary">
          <div><span>浏览器内核</span><b>${esc(runtimeVersion || "跟随所选运行时")}</b></div>
          <div><span>设备类型</span><b>桌面设备</b></div>
          <div><span>指纹编号</span><b>${esc(fp.fingerprint_id || "-")}</b></div>
        </div>
        ${compatNote ? `<div class="hint" style="margin:0 0 12px">${esc(compatNote)}</div>` : ""}
        <div class="fp-settings">
          <div class="fp-config-row"><div><b>操作系统</b><span>影响 navigator.platform 与 Client Hints</span></div>${modeButtons("platform", [{value:"auto",label:"自动"},{value:"custom",label:"自定义"}], platformMode)}</div>
          <div class="form-grid fp-mode-fields" data-fp-custom="platform">
            <div class="form-field"><label for="fp-edit-platform">系统类型</label><select id="fp-edit-platform"><option value="windows"${fp.platform === "windows" ? " selected" : ""}>Windows</option><option value="macos"${fp.platform === "macos" ? " selected" : ""}>macOS</option><option value="linux"${fp.platform === "linux" ? " selected" : ""}>Linux</option></select></div>
            <div class="form-field"><label for="fp-edit-platform-version">系统版本</label><input id="fp-edit-platform-version" value="${esc(fp.platform_version || "")}" placeholder="例如 10.0.19045"></div>
          </div>
          <div class="fp-config-row"><div><b>浏览器品牌与版本</b><span>影响 User-Agent 与 UA Data</span></div>${modeButtons("brand", [{value:"auto",label:"自动"},{value:"custom",label:"自定义"}], brandMode)}</div>
          <div class="form-grid fp-mode-fields" data-fp-custom="brand">
            <div class="form-field"><label for="fp-edit-brand">浏览器品牌</label><input id="fp-edit-brand" value="${esc(fp.brand || "")}" placeholder="Chrome / Edge"></div>
            <div class="form-field"><label for="fp-edit-brand-version">浏览器版本</label><input id="fp-edit-brand-version" value="${esc(fp.brand_version || "")}" placeholder="例如 150.0.0.0"></div>
          </div>
          ${fp.actual_ua ? `<div class="fp-readonly"><span>User Agent</span><code>${esc(fp.actual_ua)}</code></div>` : ""}
          <div class="fp-config-row"><div><b>语言</b><span>可跟随来源 IP 自动匹配</span></div>${modeButtons("language", [{value:"auto",label:"跟随 IP"},{value:"custom",label:"自定义"}], fp.language_mode || "auto")}</div>
          <div class="form-grid fp-mode-fields" data-fp-custom="language">
            <div class="form-field"><label for="fp-edit-locale">浏览器语言</label><input id="fp-edit-locale" value="${esc(fp.locale || "zh-CN")}"></div>
            <div class="form-field"><label for="fp-edit-accept">Accept-Language</label><input id="fp-edit-accept" value="${esc(fp.accept_languages || "")}" placeholder="例如 zh-CN,zh"></div>
          </div>
          <div class="fp-config-row"><div><b>时区</b><span>可跟随来源 IP 匹配 IANA 时区</span></div>${modeButtons("timezone", [{value:"auto",label:"跟随 IP"},{value:"custom",label:"自定义"}], fp.timezone_mode || "auto")}</div>
          <div class="fp-mode-fields" data-fp-custom="timezone"><div class="form-field"><label for="fp-edit-timezone">IANA 时区</label><input id="fp-edit-timezone" value="${esc(fp.timezone || "Asia/Shanghai")}"></div></div>
          <div class="fp-config-row"><div><b>WebRTC</b><span>隐藏模式阻止非代理 UDP 暴露真实 IP（推荐）；禁用模式同时屏蔽页面 WebRTC 与设备枚举接口</span></div>${modeButtons("webrtc", [{value:"conceal",label:"隐藏"},{value:"disable",label:"禁用"},{value:"allow",label:"允许"}], fp.webrtc_mode || "conceal")}</div>
          <div class="fp-config-row"><div><b>地理位置权限</b><span>控制网站读取浏览器定位的权限</span></div>${modeButtons("geo-permission", [{value:"ask",label:"询问"},{value:"allow",label:"允许"},{value:"deny",label:"禁止"}], fp.geolocation_permission || "allow")}</div>
          <div class="fp-config-row"><div><b>地理位置数据</b><span>可跟随来源 IP 自动生成坐标</span></div>${modeButtons("location", [{value:"auto",label:"跟随 IP"},{value:"custom",label:"自定义"}], fp.location_mode || "auto")}</div>
          <div class="form-grid fp-mode-fields" data-fp-custom="location">
            <div class="form-field"><label for="fp-edit-ip">来源 IP</label><input id="fp-edit-ip" value="${esc(fp.source_ip || "")}"></div>
            <div class="form-field"><label for="fp-edit-country">国家/地区</label><input id="fp-edit-country" value="${esc(fp.country || "")}"></div>
            <div class="form-field"><label for="fp-edit-region">区域</label><input id="fp-edit-region" value="${esc(fp.region || "")}"></div>
            <div class="form-field"><label for="fp-edit-city">城市</label><input id="fp-edit-city" value="${esc(fp.city || "")}"></div>
            <div class="form-field"><label for="fp-edit-lat">纬度</label><input id="fp-edit-lat" type="number" min="-90" max="90" step="0.000001" value="${Number(fp.geo_lat) || 0}"></div>
            <div class="form-field"><label for="fp-edit-lon">经度</label><input id="fp-edit-lon" type="number" min="-180" max="180" step="0.000001" value="${Number(fp.geo_lon) || 0}"></div>
          </div>
          <div class="fp-config-row"><div><b>窗口尺寸</b><span>设置浏览器窗口打开时的大小</span></div>${modeButtons("viewport", [{value:"auto",label:"自动"},{value:"custom",label:"自定义"}], fp.viewport_mode || "auto")}</div>
          <div class="form-grid fp-mode-fields" data-fp-custom="viewport">
            <div class="form-field"><label for="fp-edit-vw">宽度</label><input id="fp-edit-vw" type="number" min="320" max="7680" value="${Number(fp.viewport_w) || 1280}"></div>
            <div class="form-field"><label for="fp-edit-vh">高度</label><input id="fp-edit-vh" type="number" min="240" max="4320" value="${Number(fp.viewport_h) || 800}"></div>
          </div>
        </div>
      </div>
      <div class="fp-edit-panel" id="fp-panel-advanced" role="tabpanel" aria-labelledby="fp-tab-advanced" data-fp-panel="advanced">
        <div class="fp-settings">
          <div class="fp-config-row"><div><b>指纹种子</b><span>Canvas、Audio 等随机值由种子稳定派生</span></div><div class="fp-seed-badge">${preLogin ? "内核启动时生成" : `uint32 ${esc(String(fp.engine_seed ?? ""))}`}</div></div>
          <div class="form-field"><label for="fp-edit-seed">种子值</label><input id="fp-edit-seed" value="${esc(fp.seed || "")}" maxlength="128"></div>
          ${surfaceMode("font", "字体")}
          ${surfaceMode("canvas", "Canvas")}
          ${surfaceMode("gpu", "WebGL / GPU", true)}
          <div class="form-grid fp-mode-fields" data-fp-custom="gpu">
            <div class="form-field"><label for="fp-edit-gpu-vendor">WebGL Vendor</label><input id="fp-edit-gpu-vendor" value="${esc(fp.gpu_vendor || "")}" placeholder="例如 Google Inc. (Intel)"></div>
            <div class="form-field"><label for="fp-edit-gpu-renderer">WebGL Renderer</label><input id="fp-edit-gpu-renderer" value="${esc(fp.gpu_renderer || "")}" placeholder="仅 139–143 内核支持"></div>
          </div>
          ${surfaceMode("audio", "AudioContext")}
          ${surfaceMode("clientrects", "ClientRects")}
          <div class="fp-config-row"><div><b>硬件并发数</b><span>navigator.hardwareConcurrency</span></div>${modeButtons("cpu", [{value:"auto",label:"自动"},{value:"custom",label:"自定义"}], cpuMode)}</div>
          <div class="fp-mode-fields" data-fp-custom="cpu"><div class="form-field"><label for="fp-edit-cpu">CPU 逻辑核心</label><input id="fp-edit-cpu" type="number" min="1" max="256" value="${Number(fp.hardware_concurrency) || 8}"></div></div>
          <div class="form-field"><label for="fp-edit-extra">附加启动参数</label><textarea id="fp-edit-extra" rows="3" placeholder="每行一个安全参数，例如 --mute-audio">${esc(fp.extra_args || "")}</textarea><div class="mut" style="font-size:11px">仅接受安全的 Chromium 参数；代理、调试端口、用户目录和指纹核心参数由系统统一管理。</div></div>
        </div>
      </div>
      `;
    enhanceAllSelects($("ui-body"));
    const body = $("ui-body");
    const selectedMode = name => {
      const active = body.querySelector(`[data-fp-mode="${name}"] button.active`);
      return active ? active.dataset.value : "";
    };
    const syncCustomFields = name => {
      const enabled = selectedMode(name) === "custom";
      body.querySelectorAll(`[data-fp-custom="${name}"] input,[data-fp-custom="${name}"] select,[data-fp-custom="${name}"] textarea`).forEach(control => {
        control.disabled = !enabled;
        if (control._csSync) control._csSync();
      });
      body.querySelectorAll(`[data-fp-custom="${name}"]`).forEach(group => group.classList.toggle("enabled", enabled));
    };
    body.querySelectorAll("[data-fp-mode] button").forEach(button => {
      button.addEventListener("click", () => {
        if (button.disabled) return;
        const segment = button.closest("[data-fp-mode]");
        segment.querySelectorAll("button").forEach(item => {
          const active = item === button;
          item.classList.toggle("active", active);
          item.setAttribute("aria-pressed", active ? "true" : "false");
        });
        syncCustomFields(segment.dataset.fpMode);
        globalThis.CreatorHubMotion?.reveal?.(body.querySelector(`[data-fp-custom="${segment.dataset.fpMode}"].enabled`));
      });
    });
    ["platform", "brand", "language", "timezone", "location", "viewport", "gpu", "cpu"].forEach(syncCustomFields);
    body.querySelectorAll("[data-fp-mode]").forEach(segment => {
      const label = segment.closest(".fp-config-row")?.querySelector("b");
      if (label) { label.id = "fp-label-" + segment.dataset.fpMode; segment.setAttribute("aria-labelledby", label.id); }
    });
    body.querySelectorAll("[data-fp-tab]").forEach(tab => {
      tab.addEventListener("keydown", event => {
        if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
        event.preventDefault();
        const tabs = [...body.querySelectorAll("[data-fp-tab]")], index = tabs.indexOf(tab);
        const next = event.key === "Home" ? tabs[0] : event.key === "End" ? tabs[tabs.length - 1] : tabs[(index + (event.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length];
        next.click(); next.focus({ preventScroll: true });
      });
      tab.addEventListener("click", () => {
        const selected = tab.dataset.fpTab;
        body.querySelectorAll("[data-fp-tab]").forEach(item => {
          const active = item.dataset.fpTab === selected;
          item.classList.toggle("active", active);
          item.setAttribute("aria-selected", active ? "true" : "false");
          item.tabIndex = active ? 0 : -1;
        });
        body.querySelectorAll("[data-fp-panel]").forEach(panel => panel.classList.toggle("active", panel.dataset.fpPanel === selected));
        body.scrollTo({ top: 0, behavior: "instant" });
        globalThis.CreatorHubMotion?.reveal?.(body.querySelector(`[data-fp-panel="${selected}"]`), "x", selected === "basic" ? -1 : 1);
      });
    });
    const value = id => ($(id) || {}).value || "";
    const number = (id, fallback = 0) => { const parsed = Number(value(id)); return Number.isFinite(parsed) ? parsed : fallback; };
    _uiGetVal = () => {
      const platformCustom = selectedMode("platform") === "custom";
      const brandCustom = selectedMode("brand") === "custom";
      const gpuCustom = selectedMode("gpu") === "custom";
      const surfaces = ["font", "audio", "canvas", "clientrects", "gpu"];
      return { action: "save", data: {
        seed: value("fp-edit-seed"), source_ip: value("fp-edit-ip"),
        country: value("fp-edit-country"), region: value("fp-edit-region"), city: value("fp-edit-city"),
        timezone: value("fp-edit-timezone"), locale: value("fp-edit-locale"), accept_languages: value("fp-edit-accept"),
        viewport_w: number("fp-edit-vw", 1280), viewport_h: number("fp-edit-vh", 800),
        geo_lat: number("fp-edit-lat"), geo_lon: number("fp-edit-lon"),
        platform: platformCustom ? value("fp-edit-platform") : "",
        platform_version: platformCustom ? value("fp-edit-platform-version") : "",
        brand: brandCustom ? value("fp-edit-brand") : "",
        brand_version: brandCustom ? value("fp-edit-brand-version") : "",
        hardware_concurrency: selectedMode("cpu") === "custom" ? number("fp-edit-cpu", 8) : 0,
        gpu_vendor: gpuCustom ? value("fp-edit-gpu-vendor") : "",
        gpu_renderer: gpuCustom ? value("fp-edit-gpu-renderer") : "",
        disable_spoofing: surfaces.filter(name => selectedMode(name) === "off"),
        language_mode: selectedMode("language") || "auto",
        timezone_mode: selectedMode("timezone") || "auto",
        viewport_mode: selectedMode("viewport") || "auto",
        location_mode: selectedMode("location") || "auto",
        geolocation_permission: selectedMode("geo-permission") || "allow",
        webrtc_mode: selectedMode("webrtc") || "conceal",
        extra_args: value("fp-edit-extra"),
      }};
    };
    _uiOpen(
      `${account.nickname} · ${preLogin ? "登录前指纹配置" : "浏览器指纹"}`,
      preLogin ? "确认后使用这套指纹创建独立登录环境" : `指纹 ${fp.fingerprint_id || "-"}`,
      { okText: preLogin ? "使用此指纹登录" : "保存配置", wide: true, icon: "i-fingerprint", submit: options.submit || null },
    );
    const autoButton = document.createElement("button");
    autoButton.id = "ui-extra-action";
    autoButton.type = "button";
    autoButton.className = "ghost";
    autoButton.textContent = preLogin ? "使用出口 IP 自动配置" : "按 IP 自动生成";
    autoButton.addEventListener("click", () => _uiClose({ action: "auto" }));
    $("ui-actions").insertBefore(autoButton, $("ui-actions").firstElementChild);
  });
}

async function manageFingerprint(id) {
  const account = findAnyAccount(id);
  if (!account) return;
  if (account.browser_backend === "adspower") {
    toast("该账号已绑定 AdsPower 独立环境，硬件指纹与 WebRTC 由 AdsPower 内核托管，请在 AdsPower 客户端中修改环境配置", "info", 6000);
    return;
  }
  let current;
  try { current = await api(`/api/accounts/${id}/fingerprint`); }
  catch (e) { toast("读取指纹失败:" + e.message, "err"); return; }
  let savedFingerprint;
  const action = await uiFingerprintEditor(account, current, {
    submit: async action => {
      savedFingerprint = await api(`/api/accounts/${id}/fingerprint`, {
        method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(action.data),
      });
    },
  });
  if (!action) return;
  if (action.action === "auto") {
    const confirmed = await uiConfirm({
      title: "恢复自动指纹",
      message: "将根据账号当前代理或本机出口 IP 重新计算地域、时区、语言、窗口与种子派生项，并清除手动覆盖。",
      okText: "恢复自动",
    });
    if (!confirmed) return;
    try {
      const result = await api(`/api/accounts/${id}/fingerprint/from-ip`, { method: "POST" });
      toast(`已恢复自动指纹：${result.fingerprint.fingerprint_id || "-"}`, "ok", 7000);
      await refreshAccounts();
      window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
    } catch (e) { toast("自动生成失败:" + e.message, "err", 8000); }
    return;
  }
  toast(`指纹已保存：${savedFingerprint?.fingerprint?.fingerprint_id || "-"}`, "ok", 7000);
  await refreshAccounts();
  window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
}
