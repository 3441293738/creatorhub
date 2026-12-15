// 12-collections.js — 十一平台关键词采集任务管理、结果筛选与报表导出。
// ═══════════ 关键词采集 ═══════════
function parseCollectionKeywords(raw) {
  const seen = new Set();
  return String(raw || "")
    .split(/[,，、;；\n]+/).map(x => x.trim()).filter(x => {
      const key = x.toLocaleLowerCase();
      if (!x || seen.has(key)) return false;
      seen.add(key); return true;
    }).slice(0, 21);
}
function collectionKeywords() {
  return parseCollectionKeywords($("col-keywords") ? $("col-keywords").value : "");
}
// 普通表单与 AI 确认卡显示相同口径的上限，不把预计条数当成实际结果。
function taskSummary(step) {
  const parts = [];
  if (step.kind === "create_collection") {
    const count = step.keywords.length;
    if (!count) return "";
    if (count > (step.keywordLimit || 20)) return "关键词过多，请分批采集";
    if (step.keywords.some(k => [...k].length > 80)) return "单个关键词最多 80 个字符";
    if (!(step.max_contents > 0) || step.max_comments_per_content == null) return "";
    parts.push(count + " 个关键词", "最多 " + count * step.max_contents + " 条作品",
      step.max_comments_per_content ? "每条最多 " + step.max_comments_per_content + " 条评论" : "不采集评论");
  } else {
    if (!step.interval_seconds) return "";
    parts.push("每 " + monitorIntervalText(step.interval_seconds) + "检查一次");
    if (step.max_contents) parts.push("每轮最多 " + step.max_contents + " 条");
    if (step.recent_days) parts.push("近 " + step.recent_days + " 天");
  }
  parts.push(step.download_media ? (step.download_label || "自动下载") : "仅记录，不下载");
  return parts.join(" · ");
}

function updateTaskSummary(event) {
  const field = event?.target;
  if (field) {
    const message = field.closest(".stack")?.querySelector(".task-feedback .status-text");
    if (message) message.textContent = "";
    if ($(field.id + "-error")) {
      if (field.type === "number" && field.min && field.max) checkTaskNumbers([field.id]);
      else setFieldError(field, "");
    }
  }
  const col = $("col-estimate"), monitor = $("t-estimate");
  if (col) {
    const limits = [$("col-content-limit"), $("col-comment-limit")];
    col.textContent = limits.every(el => el.value && el.validity.valid) ? taskSummary({
      kind: "create_collection", keywords: collectionKeywords(),
      max_contents: +limits[0].value, max_comments_per_content: +limits[1].value,
      download_media: $("col-download").checked,
      download_label: $("col-dl-keywords").value.trim() ? "按关键词下载" : "",
    }) : "";
  }
  if (monitor) {
    const mode = $("t-download").value;
    const days = $("t-recent-days");
    monitor.textContent = days.validity.valid ? taskSummary({
      kind: "create_monitor", interval_seconds: monitorIntervalSeconds("t-interval", true),
      max_contents: +$("t-max-items").value, recent_days: +days.value, download_media: mode !== "none",
      download_label: $("t-dl-keywords").value.trim() ? "按关键词下载" : ({video: "仅下载视频", images: "仅下载图集"})[mode],
    }) : "";
  }
}

function checkTaskNumbers(ids) {
  let first;
  for (const id of ids) {
    const field = $(id);
    const valid = field.value !== "" && field.validity.valid && Number.isInteger(field.valueAsNumber);
    setFieldError(field, valid ? "" : "请输入 " + field.min + "–" + field.max + " 的整数");
    if (!valid && !first) first = field;
  }
  const details = first?.closest("details");
  if (details) details.open = true;
  return first;
}

function applyCollectionForm() {
  const downloadOn = !!($("col-download") && $("col-download").checked);
  const contentType = $("col-content-type")?.value || "all";
  const commentLimit = Number($("col-comment-limit")?.value ?? 20);
  const channels = PLATFORM === "shipinhao";
  const platformName = PF_NAME[PLATFORM] || "平台";
  populateCollectionAccount();
  if ($("col-dl-keywords-wrap")) $("col-dl-keywords-wrap").style.display = downloadOn ? "" : "none";
  if ($("col-dir-wrap")) $("col-dir-wrap").style.display = downloadOn ? "" : "none";
  if ($("col-quality-wrap")) {
    const showQuality = QUALITY_PLATFORMS.includes(PLATFORM) && downloadOn && contentType !== "images";
    $("col-quality-wrap").style.display = showQuality ? "" : "none";
  }
  const repliesCb = $("col-replies");
  const repliesRow = $("col-replies-row");
  const commentsOff = !(Number.isFinite(commentLimit) && commentLimit > 0);
  if (repliesCb) {
    repliesCb.disabled = commentsOff;
    if (commentsOff) repliesCb.checked = false;
  }
  if (repliesRow) repliesRow.style.opacity = commentsOff ? "0.55" : "";
  if ($("col-replies-help")) {
    $("col-replies-help").textContent = commentsOff
      ? "评论数为 0，已跳过回复"
      : `采集${platformName}当前可返回的回复`;
  }
  if ($("collection-create-title")) {
    $("collection-create-title").textContent = `新建${platformName}关键词采集`;
  }
  if ($("collection-create-sub")) $("collection-create-sub").textContent = channels
    ? "请先登录本机微信" : "按关键词查找作品，可选评论和下载";
  if ($("nav-collections-label")) $("nav-collections-label").textContent = "关键词采集";
  updateTaskSummary();
}
function collectionStatus(status) {
  const labels = { pending: "等待中", running: "采集中", done: "已完成", partial: "部分完成", failed: "失败", canceled: "已取消" };
  const classes = { pending: "pending", running: "downloading", done: "done", partial: "pending", failed: "failed", canceled: "skipped" };
  return { label: labels[status] || status, cls: classes[status] || "skipped" };
}
function collectionLastError(job) {
  const lines = String(job && job.error || "").split(/\r?\n/).map(line => line.trim()).filter(Boolean);
  return lines.length ? lines[lines.length - 1] : "";
}
function collectionDate(value) {
  if (!value) return "—";
  const parsed = new Date(value.endsWith && value.endsWith("Z") ? value : value + "Z");
  return Number.isNaN(parsed.getTime()) ? esc(value) : parsed.toLocaleString();
}
async function createCollection() {
  const keywords = collectionKeywords();
  const requiresAccount = collectionRequiresAccount(PLATFORM);
  const accountId = requiresAccount ? Number($("col-account").value || 0) : 0;
  const contentLimit = Number($("col-content-limit").value || 0);
  const commentLimit = Number($("col-comment-limit").value || 0);
  const pageLimit = Number($("col-page-limit").value || 0);
  const stagnantPages = Number($("col-stagnant-pages").value || 0);
  const minLikes = Number($("col-min-likes").value || 0);
  const minComments = Number($("col-min-comments").value || 0);
  const keywordsValid = setFieldError($("col-keywords"), !keywords.length ? "请至少填写一个关键词"
    : keywords.length > 20 ? "单个任务最多 20 个关键词"
    : keywords.some(k => [...k].length > 80) ? "单个关键词最多 80 个字符" : "");
  const accountValid = setFieldError($("col-account"), requiresAccount && !accountId
    ? "请先在账号矩阵登录采集号或混合号" : "");
  const invalidNumber = checkTaskNumbers(["col-content-limit", "col-comment-limit", "col-min-likes",
    "col-min-comments", "col-page-limit", "col-stagnant-pages"]);
  if (!keywordsValid || !accountValid || invalidNumber) {
    (!keywordsValid ? $("col-keywords") : !accountValid ? $("col-account") : invalidNumber).focus();
    return;
  }
  const btn = evtBtn();
  await withBusy(btn, "创建中", async () => {
    try {
      const job = await api("/api/collections", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          platform: PLATFORM, account_id: accountId, keywords,
          source_type: "keyword", source_ref: "", source_name: "",
          max_contents_per_keyword: contentLimit,
          max_pages_per_keyword: pageLimit,
          stagnant_pages: stagnantPages,
          search_sort: $("col-sort").value || "general",
          publish_time: $("col-publish-time").value || "all",
          content_type: $("col-content-type").value || "all",
          min_likes: minLikes,
          min_comments: minComments,
          max_comments_per_content: commentLimit,
          include_replies: commentLimit > 0 && $("col-replies").checked,
          download_media: $("col-download").checked,
          download_keywords: $("col-download").checked ? parseDownloadKeywords($("col-dl-keywords")?.value) : [],
          video_quality: $("col-quality-wrap").style.display !== "none" ? ($("col-quality").value || "highest") : "highest",
          download_dir: $("col-download").checked ? $("col-download-dir").value.trim() : "",
        }),
      });
      $("col-create-msg").textContent = `任务 #${job.id} 已进入队列`;
      $("col-keywords").value = "";
      if ($("col-dl-keywords")) $("col-dl-keywords").value = "";
      updateTaskSummary();
      toast("关键词采集任务已创建", "ok");
      globalThis.CreatorHubWorkbench?.completed?.("collections");
      await refreshCollections();
    } catch (e) {
      $("col-create-msg").textContent = "创建失败：" + e.message;
      toast("创建失败：" + e.message, "err");
    }
  });
}
function collectionTaskSkeleton(count = 3) {
  return Array.from({ length: count }, () => `<div class="collection-task-skeleton" aria-hidden="true">
    <span class="sk" style="height:28px"></span><span class="sk" style="height:42px"></span>
    <span class="sk" style="height:42px"></span><span class="sk" style="height:52px"></span>
  </div>`).join("");
}
function collectionTaskEmpty() {
  return `<div class="empty collection-task-empty"><div class="empty-ic">${ic("i-hash")}</div>
    <div class="empty-t">还没有关键词采集任务</div><div class="empty-sub">输入搜索关键词即可批量采集作品、评论与媒体。</div><button class="ghost sm" data-open-composer="collections">新建关键词采集</button></div>`;
}
function collectionProgress(job) {
  if (job.status === "done") return 100;
  const totalKeywords = Math.max(0, Number(job.total_keyword_count || 0));
  if (!totalKeywords) return 0;
  const processedKeywords = Math.min(totalKeywords, Math.max(0, Number(job.processed_keyword_count || 0)));
  const itemTotal = Math.max(0, Number(job.current_item_total || 0));
  const itemIndex = Math.min(itemTotal, Math.max(0, Number(job.current_item_index || 0)));
  const currentFraction = itemTotal && processedKeywords < totalKeywords ? itemIndex / itemTotal : 0;
  return Math.min(100, Math.round((processedKeywords + currentFraction) * 100 / totalKeywords));
}
function collectionNeedsVerify(job) {
  if (!job || !(Number(job.account_id) > 0)) return false;
  if (job.manual_review_required || job.verification_required) return true;
  if (!["pending", "partial", "failed"].includes(job.status)) return false;
  const text = `${job.blocked_signal || ""} ${job.blocked_reason || ""} ${job.error_detail || ""} ${job.error || ""}`.toLowerCase();
  return /verification_required|checkpoint_required|challenge_required|安全验证|人机验证|滑块|验证码|captcha|verifycenter/.test(text);
}
function openCollectionVerifyBrowser(jobId) {
  const job = COLLECTION_JOBS.find(item => item.id === Number(jobId));
  if (!job || !job.account_id) {
    toast("该任务未绑定账号，无法打开验证页", "err");
    return;
  }
  let targetUrl = String(job.verify_url || "").trim();
  if (!targetUrl && job.platform === "douyin" && job.source_type === "keyword") {
    const kw = String(job.current_keyword || (job.keywords && job.keywords[0]) || "").trim();
    if (kw) targetUrl = "https://www.douyin.com/search/" + encodeURIComponent(kw);
  }
  return openAccountBrowser(job.account_id, targetUrl);
}
let COLLECTION_RENDERED_JOB_ID = 0;
let COLLECTION_RENDERED_SIG = "";
function collectionJobResultSig(job, page = COLLECTION_PAGE) {
  if (!job) return "";
  const q = ($("col-result-search")?.value || "").trim();
  const dlStatus = ($("col-result-status")?.value || "").trim();
  return [
    job.id,
    Math.max(1, Number(page) || 1),
    COLLECTION_PAGE_SIZE,
    job.status,
    Number(job.content_count || 0),
    Number(job.comment_count || 0),
    Number(job.error_count || 0),
    Number(job.current_item_index || 0),
    q,
    dlStatus,
  ].join(":");
}
const selCollection = new Set();
function collectionSelectableCheckboxes() {
  return [...document.querySelectorAll('#collection-job-table .collection-task:not([hidden]) input[type="checkbox"][data-id]:not(:disabled)')];
}
function collectionToggleOne(id, on) {
  const numId = Number(id);
  if (!numId) return;
  on ? selCollection.add(numId) : selCollection.delete(numId);
  const card = document.querySelector(`#collection-job-table .collection-task[data-job-id="${numId}"]`);
  if (card) card.classList.toggle("is-selected", !!on);
  updateCollectionSelBar();
}
function collectionToggleAll(on) {
  collectionSelectableCheckboxes().forEach(cb => {
    const id = Number(cb.dataset.id);
    if (!id) return;
    cb.checked = !!on;
    on ? selCollection.add(id) : selCollection.delete(id);
    cb.closest(".collection-task")?.classList.toggle("is-selected", !!on);
  });
  updateCollectionSelBar();
}
function collectionSelAllToggle() {
  const ids = collectionSelectableCheckboxes().map(cb => Number(cb.dataset.id)).filter(Boolean);
  const allSel = ids.length > 0 && ids.every(id => selCollection.has(id));
  collectionToggleAll(!allSel);
}
function collectionSelClear() {
  selCollection.clear();
  document.querySelectorAll('#collection-job-table input[type="checkbox"][data-id]').forEach(cb => {
    cb.checked = false;
    cb.closest(".collection-task")?.classList.remove("is-selected");
  });
  updateCollectionSelBar();
}
function updateCollectionSelBar() {
  const n = selCollection.size;
  const ids = collectionSelectableCheckboxes().map(cb => Number(cb.dataset.id)).filter(Boolean);
  const selectedInView = ids.filter(id => selCollection.has(id)).length;
  const allSel = ids.length > 0 && selectedInView === ids.length;
  const countEl = $("collection-selcount"), bar = $("collection-selbar");
  if (countEl) {
    countEl.textContent = (n && selectedInView !== n)
      ? `已选 ${n} 项（当前视图 ${selectedInView} 项）`
      : `已选 ${n} 项`;
  }
  if (bar) bar.style.display = n ? "inline-flex" : "none";
  const barWrap = $("collection-bulk-bar") || bar?.closest?.(".wb-bulk-bar");
  if (barWrap) barWrap.hidden = !n;
  const btn = $("collection-selall-btn");
  if (btn) {
    btn.textContent = allSel ? "取消全选" : "全选";
    btn.disabled = ids.length === 0;
  }
}
async function collectionBatchDelete() {
  if (!selCollection.size) return;
  const ids = [...selCollection];
  const btn = evtBtn();
  if (!await uiConfirm({
    title: "批量删除采集任务",
    message: `确认删除选中的 ${ids.length} 个采集任务及其作品、评论记录吗？本地已下载文件不会被删除。`,
    okText: "删除",
    danger: true,
  })) return;
  await withBusy(btn, "删除中", async () => {
    try {
      const r = await api("/api/collections/batch-delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids }),
      });
      const deletedIds = new Set(Array.isArray(r.deleted_ids) ? r.deleted_ids.map(Number) : ids);
      const skipped = Array.isArray(r.skipped_running) ? r.skipped_running.length : 0;
      const deleted = Number(r.deleted || 0);
      selCollection.clear();
      if (COLLECTION_RENDERED_JOB_ID && deletedIds.has(Number(COLLECTION_RENDERED_JOB_ID))) {
        COLLECTION_RENDERED_JOB_ID = 0;
        COLLECTION_RENDERED_SIG = "";
      }
      if (COLLECTION_JOB_ID && deletedIds.has(Number(COLLECTION_JOB_ID))) {
        closeCollectionResults();
      }
      if (deleted > 0 && skipped > 0) {
        toast(`已删除 ${deleted} 个采集任务，另有 ${skipped} 个正在执行中已跳过（请先取消）`, "info", 6000);
      } else if (deleted === 0 && skipped > 0) {
        toast(`所选 ${skipped} 个任务正在执行中，请先取消后再删除`, "err", 5000);
      } else {
        toast(`已删除 ${deleted} 个采集任务，本地文件已保留`, "ok");
      }
      await refreshCollections();
    } catch (e) {
      toast("批量删除失败：" + e.message, "err");
    }
  });
}
function renderCollectionJobs() {
  const body = $("collection-job-table"); if (!body) return;
  const html = COLLECTION_JOBS.map(job => {
    const status = collectionStatus(job.status);
    const percent = collectionProgress(job);
    const isLegacySource = (job.source_type || "keyword") !== "keyword";
    const sourceLabel = isLegacySource ? "历史来源（已下线）" : "关键词";
    const keywordProgress = `${Number(job.processed_keyword_count || 0)}/${Number(job.total_keyword_count || 0)} ${isLegacySource ? "来源" : "关键词"}`;
    const itemProgress = Number(job.current_item_total || 0) > 0
      ? ` · 当前作品 ${Number(job.current_item_index || 0)}/${Number(job.current_item_total || 0)}` : "";
    const sourceValues = !isLegacySource ? (job.keywords || []) : [job.source_name || "历史采集来源"];
    const keywords = sourceValues.slice(0, 5).map(k => `<span class="meta-chip">${esc(k)}</span>`).join("") +
      (sourceValues.length > 5 ? `<span class="meta-chip more">+${sourceValues.length - 5}</span>` : "");
    const canCancel = ["pending", "running"].includes(job.status);
    const canRetry = !isLegacySource && ["done", "partial", "failed", "canceled"].includes(job.status);
    const canEdit = canRetry && ["douyin", "xhs", "rednote", "kuaishou", "shipinhao", "tiktok", "bilibili", "instagram", "twitter", "facebook", "youtube"].includes(job.platform);
    const isRunning = job.status === "running";
    const isSelected = !isRunning && selCollection.has(job.id);
    const needsManualClear = !!(job.manual_review_required && Number(job.account_id) > 0);
    const needsVerify = collectionNeedsVerify(job);
    const errorText = collectionLastError(job);
    const sortLabel = { general: "综合", latest: "最新", most_liked: "最多点赞" }[job.search_sort] || "综合";
    const timeLabel = { all: "不限时间", day: "一天内", week: "一周内", half_year: "半年内" }[job.publish_time] || "不限时间";
    const typeLabel = { all: "全部类型", video: "视频", images: "图文" }[job.content_type] || "全部类型";
    const threshold = [Number(job.min_likes) > 0 ? `≥${fmtNum(job.min_likes)} 赞` : "", Number(job.min_comments) > 0 ? `≥${fmtNum(job.min_comments)} 评` : ""].filter(Boolean).join(" · ");
    const dlKwSummary = job.download_media && Array.isArray(job.download_keywords) && job.download_keywords.length
      ? `（下载词：${esc(job.download_keywords.join("/"))}）` : "";
    const live = window.CreatorHubProgress?.getTask?.("collection:" + job.id);
    const useLive = live && ["queued", "running", "blocked", "waiting_user"].includes(live.status) && ["pending", "running"].includes(job.status);
    const livePct = useLive && live.determinate && live.percent !== null && live.percent !== undefined && Number.isFinite(Number(live.percent))
      ? Math.max(0, Math.min(100, Math.round(Number(live.percent))))
      : null;
    const isIndeterminate = isRunning && (useLive ? !live.determinate : (percent === 0 && !Number(job.current_item_total || 0)));
    const displayPercent = livePct !== null ? livePct : percent;
    const stepText = (useLive && live.phase_label) ? live.phase_label : (job.current_step || "等待执行");
    const liveEta = useLive && live.eta_seconds ? (window.CreatorHubProgress?.fmtEta?.(live.eta_seconds) || "") : "";
    const dlInfo = (useLive && live.metrics && Number(live.metrics.dl_total || 0) > 0)
      ? ` · 媒体 ${Number(live.metrics.dl_done || 0)}/${Number(live.metrics.dl_total || 0)}` : "";
    const liveMetaParts = [
      keywordProgress + itemProgress,
      `已采 ${fmtNum(useLive && live.metrics ? live.metrics.content_count : job.content_count)} 作品 / ${fmtNum(useLive && live.metrics ? live.metrics.comment_count : job.comment_count)} 评论`,
      dlInfo ? dlInfo.slice(3) : "",
      liveEta,
    ].filter(Boolean).join(" · ");
    return `<article class="collection-task${isSelected ? " is-selected" : ""}" role="listitem" data-job-id="${job.id}" aria-label="任务 ${job.id}，${status.label}">
      <div class="collection-task-meta"><div class="collection-task-meta-head"><label class="collection-task-check${isRunning ? " is-disabled" : ""}" title="${isRunning ? "正在执行中的任务需先取消后再删除" : `选择采集任务 #${job.id}`}"><input type="checkbox" data-id="${job.id}" aria-label="选择采集任务 #${job.id}" onchange="collectionToggleOne(${job.id}, this.checked)"${isSelected ? " checked" : ""}${isRunning ? " disabled" : ""}></label><div><span class="collection-task-label">任务状态</span><span class="pill ${status.cls}">${status.label}</span></div></div><time class="collection-task-created" datetime="${esc(job.created_at || "")}">${collectionDate(job.created_at)}</time></div>
      <div class="collection-task-keywords"><span class="collection-task-label">${sourceLabel}</span><div class="keyword-stack">${keywords}</div>${job.current_keyword ? `<div class="collection-step" data-col-kw>当前：${esc(job.current_keyword)}</div>` : ""}</div>
      <div class="collection-task-config"><span class="collection-task-label">采集配置</span><div class="collection-task-config-main">${job.max_contents_per_keyword} 作品/${job.source_type === "keyword" ? "词" : "来源"} · ${job.max_pages_per_keyword || 12} 深度页${job.source_type === "keyword" ? ` · ${sortLabel}` : ""}</div><div class="collection-task-config-sub">${timeLabel} · ${typeLabel}${threshold ? ` · ${threshold}` : ""} · ${job.max_comments_per_content} 评论/作品<br>${job.include_replies ? "含二级评论 · " : ""}${job.download_media ? "下载媒体" : "仅采数据"}${dlKwSummary} · 连续 ${job.stagnant_pages || 3} 页无新增停止</div></div>
      <div class="collection-task-progress"><span class="collection-task-label">执行进度</span><div class="job-progress"><div class="job-progress-head"><span data-col-step>${esc(stepText)}</span><b class="progress-num" data-col-pct>${isIndeterminate ? "进行中" : `${displayPercent}%`}</b></div><div class="progress-track${isIndeterminate ? " is-indeterminate" : ""}" data-col-track role="progressbar" aria-label="任务 ${job.id} 进度" aria-valuemin="0" aria-valuemax="100"${isIndeterminate ? "" : ` aria-valuenow="${displayPercent}"`}><div class="progress-fill" data-col-fill style="${isIndeterminate ? "" : `width:${displayPercent}%`}"></div></div><div class="collection-step progress-num" data-col-meta>${esc(liveMetaParts)}</div></div></div>
      ${job.error_count ? `<button type="button" class="collection-task-error" onclick="openCollectionResults(${job.id})" title="${esc(errorText)}">${ic("i-info")}<span class="collection-task-error-text">${job.error_count} 条异常 · ${esc(errorText)}</span><span class="collection-task-error-link">查看详情</span></button>` : ""}
      <div class="collection-task-actions" aria-label="任务 ${job.id} 操作">
        <button type="button" class="sm collection-task-primary" onclick="openCollectionResults(${job.id})">${ic("i-eye")}查看结果</button>
        <button type="button" class="ghost sm" onclick="openMediaLibrary('collection',null,${job.id})">${ic("i-library")}任务素材</button>
        ${needsVerify ? `<button type="button" class="ghost sm" onclick="openCollectionVerifyBrowser(${job.id})" title="直接打开对应搜索/站点页面检查并完成验证">${ic("i-external")}打开验证页</button>` : ""}
        ${needsManualClear ? `<button type="button" class="ghost sm" onclick="clearRiskAccount(${job.account_id})" title="确认验证已完成或无需验证后，解除风控并立即恢复任务">解除风控继续</button>` : ""}
        ${canEdit ? `<button type="button" class="ghost sm" onclick="editCollection(${job.id})">${ic("i-settings")}编辑</button>` : ""}
        <button type="button" class="ghost sm" onclick="exportCollection(${job.id}, this)"${job.content_count ? "" : " disabled"}>${ic("i-download")}导出</button>
        ${canCancel ? `<button type="button" class="ghost sm" onclick="cancelCollection(${job.id})">${ic("i-x")}取消任务</button>` : ""}
        ${canRetry ? `<button type="button" class="ghost sm" onclick="retryCollection(${job.id})">${ic("i-play")}续跑</button>` : ""}
        ${job.status !== "running" ? `<button type="button" class="ghost sm danger collection-task-delete" onclick="deleteCollection(${job.id})" aria-label="删除任务 ${job.id}">${ic("i-trash")}删除</button>` : ""}
      </div>
    </article>`;
  }).join("") || collectionTaskEmpty();
  setHtmlIfChanged(body, html);
  updateCollectionSelBar();
}
let _COL_DL_REFRESH_TIMER = null;
window.addEventListener("creatorhub:progress:update", e => {
  const task = e?.detail?.task;
  if (!task) return;
  if (task.category === "collection_download" && typeof CURRENT_TAB !== "undefined" && CURRENT_TAB === "collections") {
    const jobId = Number(task.extra?.job_id || 0);
    if (COLLECTION_JOB_ID && (!jobId || jobId === COLLECTION_JOB_ID) && ["completed", "failed"].includes(task.status)) {
      clearTimeout(_COL_DL_REFRESH_TIMER);
      _COL_DL_REFRESH_TIMER = setTimeout(() => {
        if (COLLECTION_JOB_ID && typeof CURRENT_TAB !== "undefined" && CURRENT_TAB === "collections") {
          COLLECTION_RENDERED_SIG = "";
          loadCollectionContents(COLLECTION_PAGE, true);
        }
      }, 500);
    }
    return;
  }
  if (task.category !== "collection") return;
  if (typeof CURRENT_TAB !== "undefined" && CURRENT_TAB !== "collections") return;
  const jobId = Number(task.extra?.job_id || String(task.task_key || "").split(":")[1] || 0);
  if (!jobId) return;
  const card = document.querySelector(`#collection-job-table .collection-task[data-job-id="${jobId}"]`);
  if (!card) return;
  const job = COLLECTION_JOBS.find(j => j.id === jobId);
  const isRunning = task.status === "running" || task.status === "queued";
  const hasPct = task.determinate && task.percent !== null && task.percent !== undefined && Number.isFinite(Number(task.percent));
  const pct = hasPct ? Math.max(0, Math.min(100, Math.round(Number(task.percent)))) : 0;
  const indet = isRunning && !hasPct;
  const stepEl = card.querySelector("[data-col-step]");
  if (stepEl && task.phase_label) stepEl.textContent = task.phase_label;
  const pctEl = card.querySelector("[data-col-pct]");
  if (pctEl) pctEl.textContent = indet ? "进行中" : `${pct}%`;
  const trackEl = card.querySelector("[data-col-track]");
  const fillEl = card.querySelector("[data-col-fill]");
  if (trackEl) {
    trackEl.classList.toggle("is-indeterminate", indet);
    if (indet) trackEl.removeAttribute("aria-valuenow");
    else trackEl.setAttribute("aria-valuenow", String(pct));
  }
  if (fillEl) fillEl.style.width = indet ? "" : `${pct}%`;
  const metaEl = card.querySelector("[data-col-meta]");
  if (metaEl && task.metrics) {
    const m = task.metrics;
    const sourceLabel = job?.source_type === "keyword" ? "关键词" : "来源";
    const kwStr = `${Number(m.processed_keyword_count || 0)}/${Number(m.total_keyword_count || 1)} ${sourceLabel}`;
    const itemStr = Number(m.current_item_total || 0) > 0
      ? ` · 当前作品 ${Number(m.current_item_index || 0)}/${Number(m.current_item_total || 0)}` : "";
    const dlStr = Number(m.dl_total || 0) > 0 ? `媒体 ${Number(m.dl_done || 0)}/${Number(m.dl_total || 0)}` : "";
    const etaStr = task.eta_seconds ? (window.CreatorHubProgress?.fmtEta?.(task.eta_seconds) || "") : "";
    metaEl.textContent = [
      kwStr + itemStr,
      `已采 ${fmtNum(m.content_count || 0)} 作品 / ${fmtNum(m.comment_count || 0)} 评论`,
      dlStr,
      etaStr,
    ].filter(Boolean).join(" · ");
  }
  const kwEl = card.querySelector("[data-col-kw]");
  if (kwEl && task.extra?.current_keyword) kwEl.textContent = "当前：" + task.extra.current_keyword;
});
async function refreshCollections() {
  const isCurrent = beginViewRequest("collections");
  if (!$("collection-job-table") || !["douyin", "xhs", "rednote", "kuaishou", "shipinhao", "tiktok", "bilibili", "instagram", "twitter", "facebook", "youtube"].includes(PLATFORM)) return;
  try {
    const requestedPlatform = PLATFORM;
    const jobs = await api("/api/collections?platform=" + encodeURIComponent(requestedPlatform));
    if (!isCurrent()) return;
    // Keep platform data isolated even if an older backend ignores the filter.
    COLLECTION_JOBS = (Array.isArray(jobs) ? jobs : [])
      .filter(job => job.platform === requestedPlatform);
    pruneSel(selCollection, COLLECTION_JOBS.filter(j => j.status !== "running").map(j => j.id));
    const active = COLLECTION_JOBS.filter(j => ["pending", "running"].includes(j.status)).length;
    if ($("tb-col")) $("tb-col").textContent = active || COLLECTION_JOBS.length;
    renderCollectionJobs();
    if (COLLECTION_JOB_ID) {
      const job = COLLECTION_JOBS.find(j => j.id === COLLECTION_JOB_ID);
      if (job) {
        updateCollectionResultStats(job);
        const nextSig = collectionJobResultSig(job, COLLECTION_PAGE);
        if (CURRENT_TAB === "collections" && nextSig !== COLLECTION_RENDERED_SIG) {
          await loadCollectionContents(COLLECTION_PAGE, true);
        }
      }
      else closeCollectionResults();
    }
  } catch (e) {
    if (isCurrent() && CURRENT_TAB === "collections") toast("采集任务刷新失败：" + e.message, "err");
  }
}
async function editCollection(jobId, draft = null) {
  const job = COLLECTION_JOBS.find(item => item.id === Number(jobId));
  if (!job) return;
  if ((job.source_type || "keyword") !== "keyword") {
    toast("历史非关键词采集任务已下线，请新建关键词采集或前往「主页作品监控」", "info", 4500);
    return;
  }
  const platformName = PF_NAME[job.platform] || "平台";
  const accounts = collectionAccounts(job.platform);
  const supportsQuality = QUALITY_PLATFORMS.includes(job.platform);
  const initial = draft || {
    account_id: job.account_id,
    keywords: (job.keywords || []).join("\n"),
    max_contents_per_keyword: job.max_contents_per_keyword,
    max_pages_per_keyword: job.max_pages_per_keyword || 12,
    stagnant_pages: job.stagnant_pages || 3,
    search_sort: job.search_sort || "general",
    publish_time: job.publish_time || "all",
    content_type: job.content_type || "all",
    min_likes: Number(job.min_likes || 0),
    min_comments: Number(job.min_comments || 0),
    max_comments_per_content: job.max_comments_per_content,
    include_replies: !!job.include_replies,
    download_media: !!job.download_media,
    download_keywords: Array.isArray(job.download_keywords) ? job.download_keywords.join(", ") : "",
    video_quality: job.video_quality || "highest",
    download_dir: job.download_dir || "",
  };
  const syncEditCollectionLinkage = () => {
    const dlOn = !!$("ecol-download")?.checked;
    const cType = $("ecol-content-type")?.value || "all";
    const cmtLimit = Number($("ecol-comment-limit")?.value ?? 0);
    if ($("ecol-dl-keywords-wrap")) $("ecol-dl-keywords-wrap").style.display = dlOn ? "" : "none";
    if ($("ecol-dir-wrap")) $("ecol-dir-wrap").style.display = dlOn ? "" : "none";
    if ($("ecol-quality-wrap")) $("ecol-quality-wrap").style.display = (supportsQuality && dlOn && cType !== "images") ? "" : "none";
    const rep = $("ecol-replies");
    const repRow = $("ecol-replies-row");
    const cmtOff = !(Number.isFinite(cmtLimit) && cmtLimit > 0);
    if (rep) {
      rep.disabled = cmtOff;
      if (cmtOff) rep.checked = false;
    }
    if (repRow) repRow.style.opacity = cmtOff ? "0.55" : "";
  };
  const value = await new Promise(resolve => {
    _uiResolve = resolve; _uiCancelVal = null;
    $("ui-body").innerHTML = `
      <fieldset class="ui-form-group"><legend>关键词与账号</legend>
      <div class="form-field"><label for="ecol-keywords">关键词 <span class="field-scope">最多 20 个</span></label>
        <textarea id="ecol-keywords" rows="5" placeholder="每行一个关键词">${esc(initial.keywords)}</textarea></div>
      <div class="form-grid">
        ${collectionRequiresAccount(job.platform)
          ? `<div class="form-field"><label for="ecol-account">使用账号</label><select id="ecol-account">${accOptions(accounts, accounts.length ? `请选择${platformName}账号` : `暂无可用${platformName}账号`, { preferCrawler: true })}</select></div>`
          : ""}
        ${supportsQuality ? '<div class="form-field" id="ecol-quality-wrap"><label for="ecol-quality">视频画质</label><select id="ecol-quality"><option value="highest">原画 / 最高</option><option value="1080">1080P</option><option value="720">720P</option><option value="540">540P</option><option value="lowest">最低省流</option></select></div>' : ""}
        <div class="form-field"><label for="ecol-content-limit">每词作品上限</label><input id="ecol-content-limit" type="number" min="1" max="100" value="${Number(initial.max_contents_per_keyword) || 20}"></div>
        <div class="form-field"><label for="ecol-comment-limit">每作品评论上限</label><input id="ecol-comment-limit" type="number" min="0" max="200" value="${Number(initial.max_comments_per_content) || 0}"></div>
      </div>
      </fieldset>
      <fieldset class="ui-form-group"><legend>搜索与停止条件</legend>
      <div class="form-grid collection-filter-grid">
        <div class="form-field"><label for="ecol-page-limit">每词采集深度</label><input id="ecol-page-limit" type="number" min="1" max="40" value="${Number(initial.max_pages_per_keyword) || 12}"></div>
        <div class="form-field"><label for="ecol-sort">搜索排序</label><select id="ecol-sort"><option value="general">综合排序</option><option value="latest">最新发布</option><option value="most_liked">最多点赞</option></select></div>
        <div class="form-field"><label for="ecol-publish-time">发布时间</label><select id="ecol-publish-time"><option value="all">不限</option><option value="day">一天内</option><option value="week">一周内</option><option value="half_year">半年内</option></select></div>
        <div class="form-field"><label for="ecol-content-type">内容类型</label><select id="ecol-content-type"><option value="all">全部作品</option><option value="video">视频</option><option value="images">图文 / 图集</option></select></div>
        <div class="form-field"><label for="ecol-min-likes">最低点赞数</label><input id="ecol-min-likes" type="number" min="0" value="${Number(initial.min_likes) || 0}"></div>
        <div class="form-field"><label for="ecol-min-comments">最低评论数</label><input id="ecol-min-comments" type="number" min="0" value="${Number(initial.min_comments) || 0}"></div>
        <div class="form-field"><label for="ecol-stagnant-pages">连续无新增停止</label><input id="ecol-stagnant-pages" type="number" min="1" max="8" value="${Number(initial.stagnant_pages) || 3}"></div>
      </div>
      </fieldset>
      <fieldset class="ui-form-group"><legend>评论与下载</legend>
      <div class="option-grid" aria-label="采集选项">
        <label class="switch-row"><input type="checkbox" id="ecol-download"${initial.download_media ? " checked" : ""}><span class="switch-copy"><b>下载媒体</b><span>保存视频、图集和封面来源</span></span></label>
        <label class="switch-row" id="ecol-replies-row"><input type="checkbox" id="ecol-replies"${initial.include_replies ? " checked" : ""}><span class="switch-copy"><b>包含二级评论</b><span>采集${platformName}当前可返回的回复</span></span></label>
      </div>
      <div class="form-field" id="ecol-dl-keywords-wrap" style="display:${initial.download_media ? "" : "none"}"><label for="ecol-dl-keywords">下载关键词过滤（可选） <span class="field-scope">留空下载全部</span></label><input id="ecol-dl-keywords" maxlength="600" value="${esc(initial.download_keywords || "")}" placeholder="多个词用逗号分隔，任一命中即下载，不区分大小写"></div>
      <div class="form-field" id="ecol-dir-wrap" style="display:${initial.download_media ? "" : "none"}"><label for="ecol-download-dir">下载目录（可选）</label><div class="dir-picker-row is-compact"><input id="ecol-download-dir" value="${esc(initial.download_dir)}" placeholder="留空跟随全局默认目录 / keyword-collections" autocomplete="off" spellcheck="false"><button type="button" class="ghost sm dir-pick-btn" onclick="pickDownloadDir('ecol-download-dir', { title: '选择关键词采集下载目录' })" title="选择外部文件夹"><svg aria-hidden="true"><use href="#i-folder"/></svg><span>选择</span></button></div></div>
      </fieldset>`;
    if ($("ecol-account")) $("ecol-account").value = String(initial.account_id || "");
    if ($("ecol-quality")) $("ecol-quality").value = initial.video_quality || "highest";
    $("ecol-sort").value = initial.search_sort || "general";
    $("ecol-publish-time").value = initial.publish_time || "all";
    $("ecol-content-type").value = initial.content_type || "all";
    $("ecol-download")?.addEventListener("change", syncEditCollectionLinkage);
    $("ecol-content-type")?.addEventListener("change", syncEditCollectionLinkage);
    $("ecol-comment-limit")?.addEventListener("input", syncEditCollectionLinkage);
    enhanceAllSelects($("ui-body")); csSyncAll();
    syncEditCollectionLinkage();
    _uiGetVal = () => {
      const cmtLim = Number($("ecol-comment-limit").value || 0);
      const dlOn = $("ecol-download").checked;
      return {
        account_id: $("ecol-account") ? Number($("ecol-account").value || 0) : 0,
        source_type: "keyword",
        source_ref: "",
        source_name: "",
        keywords: $("ecol-keywords") ? $("ecol-keywords").value : "",
        max_contents_per_keyword: Number($("ecol-content-limit").value || 0),
        max_pages_per_keyword: Number($("ecol-page-limit").value || 0),
        stagnant_pages: Number($("ecol-stagnant-pages").value || 0),
        search_sort: $("ecol-sort").value || "general",
        publish_time: $("ecol-publish-time").value || "all",
        content_type: $("ecol-content-type").value || "all",
        min_likes: Number($("ecol-min-likes").value || 0),
        min_comments: Number($("ecol-min-comments").value || 0),
        max_comments_per_content: cmtLim,
        include_replies: cmtLim > 0 && $("ecol-replies").checked,
        download_media: dlOn,
        download_keywords: dlOn ? parseDownloadKeywords($("ecol-dl-keywords")?.value) : [],
        video_quality: $("ecol-quality") ? ($("ecol-quality").value || "highest") : "highest",
        download_dir: dlOn ? $("ecol-download-dir").value.trim() : "",
      };
    };
    _uiOpen(`编辑关键词采集任务 #${job.id}`, "已有作品和评论会保留。保存后点击「续跑」应用新配置，系统会自动去重。", {
      okText: "保存配置", wide: true, icon: "i-library",
      submit: value => {
        const keywords = parseCollectionKeywords(value.keywords);
        if (!keywords.length) uiEditorError("请至少填写一个关键词", "ecol-keywords");
        if (keywords.length > 20) uiEditorError("单个任务最多 20 个关键词", "ecol-keywords");
        if (collectionRequiresAccount(job.platform) && !value.account_id) uiEditorError(`请选择一个可用${platformName}账号`, "ecol-account");
        if (value.max_contents_per_keyword < 1 || value.max_contents_per_keyword > 100) uiEditorError("每词作品上限须为 1–100", "ecol-content-limit");
        if (value.max_pages_per_keyword < 1 || value.max_pages_per_keyword > 40) uiEditorError("每词采集深度须为 1–40 页", "ecol-page-limit");
        if (value.stagnant_pages < 1 || value.stagnant_pages > 8) uiEditorError("连续无新增停止阈值须为 1–8 页", "ecol-stagnant-pages");
        if (value.min_likes < 0 || value.min_comments < 0) uiEditorError("点赞和评论门槛须为非负整数", "ecol-min-likes");
        if (value.max_comments_per_content < 0 || value.max_comments_per_content > 200) uiEditorError("每作品评论上限须为 0–200", "ecol-comment-limit");
        return api(`/api/collections/${job.id}`, {
          method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...value, platform: job.platform, keywords }),
        });
      },
    });
  });
  if (value === null) return;
  toast("任务配置已保存，点击“续跑”后生效", "ok"); refreshCollections();
}
function updateCollectionResultStats(job) {
  if (!job) return;
  const commentCount = Number(job.comment_count || 0);
  const kpiBtn = $("col-stat-comments-btn");
  if (kpiBtn) kpiBtn.disabled = commentCount <= 0;
  const allCmtBtn = $("col-result-all-comments");
  if (allCmtBtn) {
    allCmtBtn.disabled = commentCount <= 0;
    allCmtBtn.innerHTML = `${ic("i-msg")}全部评论${commentCount > 0 ? ` (${fmtNum(commentCount)})` : ""}`;
  }
  $("col-stat-content").textContent = fmtNum(job.content_count);
  $("col-stat-comments").textContent = fmtNum(job.comment_count);
  $("col-stat-errors").textContent = fmtNum(job.error_count);
  const errorBox = $("collection-results-error");
  const errorText = collectionLastError(job);
  const needsManualClear = !!(job.manual_review_required && Number(job.account_id) > 0);
  const needsVerify = collectionNeedsVerify(job);
  const isLegacySource = (job.source_type || "keyword") !== "keyword";
  const canRetry = !isLegacySource && ["done", "partial", "failed", "canceled"].includes(job.status);
  const bannerText = errorText
    ? `最近异常：${errorText}`
    : (needsManualClear ? `当前受阻：${job.blocked_reason || "平台要求人工验证，请先打开验证页完成验证后解除风控继续"}` : "");
  errorBox.style.display = bannerText ? "" : "none";
  if (bannerText) {
    const actions = [];
    if (needsVerify) {
      actions.push(`<button type="button" class="sm" onclick="openCollectionVerifyBrowser(${job.id})" title="直接打开对应搜索/站点页面检查并完成验证">${ic("i-external")}打开验证页</button>`);
    }
    if (needsManualClear) {
      actions.push(`<button type="button" class="ghost sm" onclick="clearRiskAccount(${job.account_id})" title="确认验证已完成或无需验证后，解除风控并立即恢复任务">解除风控继续</button>`);
    } else if (needsVerify && canRetry) {
      actions.push(`<button type="button" class="ghost sm" onclick="retryCollection(${job.id})" title="完成验证后点击继续采集剩余关键词（若验证窗口未关将自动同步登录态并关闭）">${ic("i-play")}续跑</button>`);
    }
    setHtmlIfChanged(
      errorBox,
      `<div class="collection-error-text">${esc(bannerText)}</div>${actions.length ? `<div class="collection-error-actions">${actions.join("")}</div>` : ""}`,
    );
  } else {
    setHtmlIfChanged(errorBox, "");
  }
  $("collection-results-title").childNodes[0].nodeValue = `任务 #${job.id} 采集结果 `;
  $("collection-results-sub").textContent = `${job.source_type === "keyword" ? (job.keywords || []).join("、") : (job.source_name || "收藏来源")} · ${collectionStatus(job.status).label}`;
}
async function openCollectionResults(jobId) {
  const btn = evtBtn();
  const nextJobId = Number(jobId);
  const sameRenderedJob = COLLECTION_RENDERED_JOB_ID === nextJobId;
  if (!sameRenderedJob) {
    if ($("col-result-search")) $("col-result-search").value = "";
    if ($("col-result-status")) { $("col-result-status").value = ""; $("col-result-status")._csSync?.(); }
    COLLECTION_PAGE_ITEMS = [];
    $("col-result-reuse").hidden = true;
  }
  COLLECTION_JOB_ID = nextJobId; COLLECTION_PAGE = 1;
  window.dispatchEvent(new Event("creatorhub:agent-context"));
  const job = COLLECTION_JOBS.find(j => j.id === COLLECTION_JOB_ID);
  if (job) updateCollectionResultStats(job);
  $("collection-results-card").style.display = "";
  globalThis.CreatorHubWorkbench?.collectionDetail?.(true);
  const targetSig = collectionJobResultSig(job, 1);
  const hasCachedDom = sameRenderedJob && targetSig && targetSig === COLLECTION_RENDERED_SIG
    && Boolean($("collection-content-list")?.querySelector(".collection-result-item"));
  if (hasCachedDom) {
    const reducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    $("collection-results-card").scrollIntoView({ behavior: reducedMotion ? "auto" : "smooth", block: "start" });
    return;
  }
  await withBusy(btn, "加载中", async () => {
    await loadCollectionContents(1, sameRenderedJob);
    const reducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    $("collection-results-card").scrollIntoView({ behavior: reducedMotion ? "auto" : "smooth", block: "start" });
  });
}
function closeCollectionResults() {
  COLLECTION_JOB_ID = 0; COLLECTION_PAGE = 1; COLLECTION_PAGE_ITEMS = [];
  COLLECTION_RENDERED_SIG = "";
  $("col-result-reuse").hidden = true;
  if ($("col-result-search")) $("col-result-search").value = "";
  if ($("col-result-status")) { $("col-result-status").value = ""; $("col-result-status")._csSync?.(); }
  window.dispatchEvent(new Event("creatorhub:agent-context"));
  if ($("collection-results-card")) $("collection-results-card").style.display = "none";
  globalThis.CreatorHubWorkbench?.collectionDetail?.(false);
}
function collectionResultSkeleton(count = 4) {
  return Array.from({ length: count }, () => `<div class="collection-result-skeleton" aria-hidden="true">
    <span class="sk" style="height:120px"></span><span class="sk" style="width:72%;margin-top:14px"></span>
    <span class="sk" style="width:92%;margin-top:10px"></span><span class="sk" style="height:42px;margin-top:18px"></span>
  </div>`).join("");
}
function collectionEmpty(title, detail = "") {
  return `<div class="empty collection-result-empty"><div class="empty-ic">${ic("i-film")}</div>
    <div class="empty-t">${esc(title)}</div>${detail ? `<div class="empty-sub">${esc(detail)}</div>` : ""}</div>`;
}
function collectionFileDisplay(item) {
  const path = String(item.local_path || "").trim();
  const pathMeta = contentPathMeta(item);
  const count = Number(item.media_count || 0);
  const name = count > 1 ? `${count} 个媒体文件` : (pathMeta ? pathMeta.name + (pathMeta.ext ? `.${pathMeta.ext}` : "") : "本地媒体");
  const bits = [item.file_size ? fmtShareSize(item.file_size) : "", pathMeta && pathMeta.dir ? pathMeta.dir : ""].filter(Boolean);
  return { path, name, meta: bits.join(" · ") || "本地文件可用" };
}
function collectionResultCard(item) {
  const title = item.desc || item.aweme_id || "未命名作品";
  const isGallery = item.media_type === "images";
  const isTextOnly = (item.platform === "twitter" || item.platform === "facebook") && !item.media_count && !item.cover_url && item.media_type !== "video";
  const typeLabel = isTextOnly ? "纯文本" : (isGallery ? `图集${item.media_count > 1 ? ` · ${item.media_count} 张` : ""}` : "视频");
  const canPreview = Boolean(item.preview_available);
  const file = collectionFileDisplay(item);
  const fileExists = Boolean(item.local_exists);
  const liveDl = window.CreatorHubProgress?.getTask?.("download:collection:" + item.id);
  const isLiveDownloading = !fileExists && (
    ["pending", "downloading"].includes(item.download_status)
    || Boolean(liveDl && ["queued", "running"].includes(liveDl.status))
  );
  const downloadClass = fileExists ? "done" : isLiveDownloading ? "downloading" : (!isTextOnly && item.download_status === "failed") ? "failed" : "skipped";
  const downloadLabel = fileExists ? "已下载" : isLiveDownloading ? (liveDl?.status === "queued" ? "排队下载" : "下载中") : isTextOnly ? "纯文字帖" : item.download_status === "failed" ? "下载失败" : item.download_status === "done" ? "文件缺失" : "未下载";
  const byline = [item.author_name || "未知作者", item.create_time ? fmtTime(item.create_time) : "", item.aweme_id || ""].filter(Boolean);
  const authorId = String(item.author_id || "").trim();
  const authorRow = authorId
    ? `<div class="collection-author-row"><button type="button" class="collection-author-chip" data-author-id="${esc(authorId)}" onclick="copyCollectionAuthorId(this)" title="点击复制创作者 ID：${esc(authorId)}" aria-label="复制创作者 ID：${esc(authorId)}"><span>创作者 ID: ${esc(authorId)}</span>${ic("i-copy")}</button></div>`
    : "";
  const cover = item.cover_url
    ? `<img src="${esc(safeMediaUrl(item.cover_url))}" alt="${esc(title.slice(0, 60))}封面" loading="lazy" referrerpolicy="no-referrer">`
    : `<span class="collection-cover-empty">${ic(isGallery ? "i-image" : "i-film")}</span>`;
  const filePanel = fileExists ? `<div class="collection-file-panel" title="${esc(file.path)}">
    <div class="collection-file-main">${ic("i-folder")}<div class="collection-file-info">
      <div class="collection-file-name">${esc(file.name)}</div><div class="collection-file-meta">${esc(file.meta)}</div>
    </div></div>
    <div class="collection-file-actions">
      <button type="button" class="ghost collection-icon-action" onclick="openCollectionFile(${item.job_id},${item.id},this)" data-tip="用本机默认程序打开" aria-label="用本机默认程序打开">${ic("i-external")}</button>
      <button type="button" class="ghost collection-icon-action" onclick="revealCollectionFile(${item.job_id},${item.id},this)" data-tip="在文件夹中显示" aria-label="在文件夹中显示">${ic("i-folder")}</button>
      <button type="button" class="ghost collection-icon-action" data-path="${esc(file.path)}" onclick="copyCollectionPath(this)" data-tip="复制本地路径" aria-label="复制本地路径">${ic("i-copy")}</button>
    </div>
  </div>` : `<div class="collection-download-note${(!isTextOnly && item.download_status === "failed") ? " failed" : ""}">${isTextOnly ? "纯文字推文（无图片/视频附件），已完整采集正文与评论" : (item.error ? esc(item.error) : "本地文件尚不可用，可先预览平台媒体或打开原作品")}</div>`;
  return `<article class="collection-result-item">
    <button type="button" class="collection-result-cover" onclick="openCollectionPreview(${item.job_id},${item.id})" aria-label="预览：${esc(title.slice(0, 80))}"${canPreview ? "" : " disabled"}>
      ${cover}<span class="collection-cover-type">${esc(typeLabel)}</span>
      <span class="collection-cover-preview">${ic("i-play")}${canPreview ? "站内预览" : "暂无预览"}</span>
    </button>
    <div class="collection-result-body">
      <div class="collection-result-tags"><span class="meta-chip group">#${esc(item.keyword)}</span><span class="pill ${downloadClass}" title="${esc(item.error || "")}">${downloadLabel}</span></div>
      <a class="collection-result-title" href="${esc(item.url)}" target="_blank" rel="noopener noreferrer" title="${esc(title)}">${esc(title)}</a>
      <div class="collection-result-byline">${byline.map((part, index) => `<span${index === byline.length - 1 ? ' class="collection-result-id"' : ""}>${esc(part)}</span>`).join("<span>·</span>")}</div>
      ${authorRow}
      <div class="collection-result-metrics" aria-label="作品数据">
        <div class="collection-result-metric"><b>${ic("i-heart")}${fmtNum(item.like_count)}</b><span>点赞</span></div>
        <div class="collection-result-metric"><b>${ic("i-msg")}${fmtNum(item.comment_count)}</b><span>平台评论</span></div>
        <div class="collection-result-metric"><b>${ic("i-inbox")}${fmtNum(item.collected_comment_count)}</b><span>已采评论</span></div>
      </div>
      ${filePanel}
      <div class="collection-result-actions">
        <button type="button" class="sm collection-preview-primary" onclick="openCollectionPreview(${item.job_id},${item.id})"${canPreview ? "" : " disabled"}>${ic("i-eye")}预览</button>
        ${fileExists && !isTextOnly ? `<button type="button" class="ghost sm" onclick="openMediaLibrary('collection',${item.id})">${ic("i-library")}复用素材</button>` : ""}
        ${(fileExists || isTextOnly) ? `<button type="button" class="ghost sm" onclick="openMediaInHubForTranscript('collection',${item.id})">${ic("i-captions")}提文案</button>` : ""}
        ${!fileExists && !isTextOnly && !isLiveDownloading ? `
          <button type="button" class="ghost sm" onclick="downloadCollectionContent(${item.job_id},${item.id},this,true)">${ic("i-library")}下载并复用</button>
          <button type="button" class="ghost sm" onclick="downloadCollectionContent(${item.job_id},${item.id},this)">${ic("i-download")}${item.download_status === "failed" ? "重试下载" : "仅下载"}</button>` : isLiveDownloading ? `<button type="button" class="ghost sm" disabled><span class="spin"></span>后台下载中</button>` : ""}
        <button type="button" class="ghost sm" onclick="showCollectionComments(${item.id})"${item.collected_comment_count ? "" : " disabled"}>${ic("i-msg")}评论 ${item.collected_comment_count}</button>
        <a class="collection-source-link" href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">${ic("i-external")}原作品</a>
      </div>
    </div>
  </article>`;
}
function openCollectionPreview(jobId, contentId, startIdx = 0) {
  return _pvOpen(() => api(`/api/collections/${jobId}/contents/${contentId}/media`), startIdx);
}
async function collectionLocalAction(jobId, contentId, action, button) {
  const old = button && button.innerHTML;
  if (button) { button.disabled = true; button.innerHTML = `<span class="spin"></span>`; }
  try {
    await api(`/api/collections/${jobId}/contents/${contentId}/${action}`, {
      method: "POST", headers: { "X-CreatorHub-Local-Action": action },
    });
    toast(action === "open" ? "已调用本机默认程序打开文件" : "已在文件夹中显示", "ok", 1800);
  } catch (e) {
    toast((action === "open" ? "打开文件失败：" : "打开文件夹失败：") + e.message, "err");
  } finally {
    if (button && button.isConnected) { button.disabled = false; button.innerHTML = old; }
  }
}
function openCollectionFile(jobId, contentId, button) { return collectionLocalAction(jobId, contentId, "open", button); }
function revealCollectionFile(jobId, contentId, button) { return collectionLocalAction(jobId, contentId, "reveal", button); }
function copyCollectionAuthorId(button) {
  return copyTextValue(
    button?.dataset?.authorId || "",
    "创作者 ID 已复制，可用于主页作品监控",
    "复制失败，请手动复制创作者 ID",
  );
}
function copyCollectionPath(button) {
  return copyTextValue(
    button?.dataset?.path || "",
    "本地路径已复制",
    "复制失败，请手动复制路径",
  );
}
let COLLECTION_PAGE_ITEMS = [];
let COLLECTION_RESULT_FILTER_TIMER = null;
function scheduleCollectionContentFilter() {
  clearTimeout(COLLECTION_RESULT_FILTER_TIMER);
  COLLECTION_RESULT_FILTER_TIMER = setTimeout(() => loadCollectionContents(1), 220);
}
function reuseCollectionPage() {
  const ids = COLLECTION_PAGE_ITEMS.filter(item => item.local_exists && item.download_status === "done").map(item => item.id);
  if (COLLECTION_JOB_ID && ids.length) openMediaLibrary("collection", ids, COLLECTION_JOB_ID);
}
const _WATCHED_COLLECTION_DOWNLOADS = new Map();
window.addEventListener("creatorhub:progress:update", e => {
  const task = e?.detail?.task;
  if (!task || task.category !== "collection_download") return;
  if (!["completed", "failed", "canceled"].includes(task.status)) return;
  const watched = _WATCHED_COLLECTION_DOWNLOADS.get(task.task_key);
  if (watched) {
    _WATCHED_COLLECTION_DOWNLOADS.delete(task.task_key);
    if (task.status === "completed") {
      toast(watched.reuse ? "媒体下载完成，已打开素材库" : "媒体下载完成 ✓", "ok");
      if (watched.reuse && CURRENT_TAB === "collections" && PLATFORM === watched.platform && COLLECTION_JOB_ID === watched.jobId) {
        openMediaLibrary("collection", watched.contentId, watched.jobId);
      }
    } else if (task.status === "failed") {
      toast("下载失败：" + (task.error || "下载未完成"), "err", 7000);
    }
  }
  if (CURRENT_TAB === "collections" && COLLECTION_JOB_ID > 0) {
    COLLECTION_RENDERED_SIG = "";
    loadCollectionContents(COLLECTION_PAGE, true);
  }
});
async function downloadCollectionContent(jobId, contentId, button, reuse = false) {
  const platform = PLATFORM;
  const card = button?.closest?.(".collection-result-item");
  if (card?.getAttribute("aria-busy") === "true") return;
  card?.setAttribute("aria-busy", "true");
  const restore = btnLoading(button, "提交中");
  try {
    const r = await api(`/api/collections/${jobId}/contents/${contentId}/download?async_mode=true`, { method: "POST", quiet: true });
    if (r && r.async && r.queued) {
      if (r.task_key) {
        _WATCHED_COLLECTION_DOWNLOADS.set(r.task_key, { jobId, contentId, platform, reuse });
      }
      toast(
        r.already_running
          ? "该采集作品正在后台下载中，可在右上角「活动中心」查看进度"
          : (reuse ? "已加入后台下载队列，完成后将自动打开素材库" : "已加入后台下载队列，可在右上角「活动中心」查看实时进度"),
        "info",
        4200,
      );
      if (CURRENT_TAB === "collections" && PLATFORM === platform && COLLECTION_JOB_ID === jobId) {
        COLLECTION_RENDERED_SIG = "";
        await loadCollectionContents(COLLECTION_PAGE, true);
      }
      return;
    }
    if (!r || !r.ok) throw new Error((r && r.error) || "下载未完成");
    toast("媒体下载完成", "ok");
    if (CURRENT_TAB !== "collections" || PLATFORM !== platform || COLLECTION_JOB_ID !== jobId) return;
    COLLECTION_RENDERED_SIG = "";
    if (reuse) openMediaLibrary("collection", contentId, jobId);
    await loadCollectionContents(COLLECTION_PAGE, true);
  } catch (e) {
    toast("下载失败：" + e.message, "err", 7000);
  } finally {
    restore();
    card?.removeAttribute("aria-busy");
  }
}
async function batchDownloadCurrentCollectionPage(button) {
  if (!COLLECTION_JOB_ID) return;
  const targets = COLLECTION_PAGE_ITEMS.filter(item => {
    const isTextOnly = (item.platform === "twitter" || item.platform === "facebook") && !item.media_count && !item.cover_url && item.media_type !== "video";
    return !item.local_exists && !isTextOnly && item.download_status !== "downloading";
  });
  if (!targets.length) {
    toast("当前页没有待下载的媒体作品", "info");
    return;
  }
  await withBusy(button, "提交中", async () => {
    try {
      const r = await api(`/api/collections/${COLLECTION_JOB_ID}/contents/batch-download`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids: targets.map(item => item.id) }),
      });
      const queued = Number(r.queued || 0);
      if (queued > 0) {
        toast(`已将 ${queued} 条采集作品加入后台下载队列，可在右上角「活动中心」查看进度`, "ok", 5500);
      } else {
        toast("所选采集作品已在下载队列或已完成", "info");
      }
      COLLECTION_RENDERED_SIG = "";
      await loadCollectionContents(COLLECTION_PAGE, true);
    } catch (e) {
      toast("批量下载失败：" + e.message, "err");
    }
  });
}
function buildPagerRange(current, totalPages) {
  const pages = Math.max(1, Number(totalPages) || 1);
  const page = Math.min(pages, Math.max(1, Number(current) || 1));
  if (pages <= 7) {
    return Array.from({ length: pages }, (_, idx) => idx + 1);
  }
  const result = [1];
  let start = Math.max(2, page - 1);
  let end = Math.min(pages - 1, page + 1);
  if (page <= 3) {
    start = 2;
    end = 5;
  } else if (page >= pages - 2) {
    start = pages - 4;
    end = pages - 1;
  }
  if (start > 2) result.push("...");
  for (let p = start; p <= end; p++) result.push(p);
  if (end < pages - 1) result.push("...");
  result.push(pages);
  return result;
}
function renderRichPager(container, {
  page = 1,
  pages = 1,
  total = 0,
  pageSize = 20,
  pageSizes = [10, 20, 40, 50, 100],
  unitLabel = "条",
  ariaLabel = "分页导航",
  onPage = null,
  onPageSize = null,
} = {}) {
  if (!container) return;
  const safeTotal = Math.max(0, Number(total) || 0);
  const safeSize = Math.max(1, Number(pageSize) || 20);
  const safePages = Math.max(1, Number(pages) || Math.ceil(safeTotal / safeSize) || 1);
  const safePage = Math.min(safePages, Math.max(1, Number(page) || 1));
  if (safeTotal === 0) {
    container.hidden = true;
    container.innerHTML = "";
    return;
  }
  const startIdx = (safePage - 1) * safeSize + 1;
  const endIdx = Math.min(safeTotal, safePage * safeSize);
  const pageNums = buildPagerRange(safePage, safePages);
  const sizeOptions = [...new Set([...pageSizes, safeSize])].sort((a, b) => a - b);
  const numButtons = pageNums.map(token => {
    if (token === "...") {
      return `<span class="rich-pager-ellipsis" aria-hidden="true">…</span>`;
    }
    const active = token === safePage;
    return `<button type="button" class="ghost sm rich-pager-num${active ? " is-active" : ""}" data-rich-page="${token}"${active ? ' aria-current="page"' : ""}>${token}</button>`;
  }).join("");
  const navHtml = safePages > 1 ? `
    <nav class="rich-pager-nav" aria-label="${esc(ariaLabel)}">
      <button type="button" class="ghost sm rich-pager-icon" data-rich-page="1" title="第一页" aria-label="第一页"${safePage <= 1 ? " disabled" : ""}>${ic("i-first")}</button>
      <button type="button" class="ghost sm rich-pager-step" data-rich-page="${safePage - 1}" title="上一页" aria-label="上一页"${safePage <= 1 ? " disabled" : ""}>${ic("i-prev")}<span>上一页</span></button>
      <div class="rich-pager-pages">${numButtons}</div>
      <button type="button" class="ghost sm rich-pager-step" data-rich-page="${safePage + 1}" title="下一页" aria-label="下一页"${safePage >= safePages ? " disabled" : ""}><span>下一页</span>${ic("i-next")}</button>
      <button type="button" class="ghost sm rich-pager-icon" data-rich-page="${safePages}" title="最后一页" aria-label="最后一页"${safePage >= safePages ? " disabled" : ""}>${ic("i-last")}</button>
    </nav>` : "";
  const jumpHtml = safePages > 1 ? `
    <label class="rich-pager-jump">
      <span>跳至</span>
      <input type="number" class="rich-pager-input" min="1" max="${safePages}" step="1" value="${safePage}" inputmode="numeric" aria-label="跳转页码">
      <span>页</span>
      <button type="button" class="ghost sm rich-pager-go">确定</button>
    </label>` : "";
  const sizeHtml = onPageSize ? `
    <label class="rich-pager-size-wrap">
      <select class="rich-pager-size" aria-label="每页显示条数">
        ${sizeOptions.map(size => `<option value="${size}"${size === safeSize ? " selected" : ""}>每页 ${size} ${esc(unitLabel)}</option>`).join("")}
      </select>
    </label>` : "";
  container.hidden = false;
  container.innerHTML = `
    <div class="rich-pager-summary">
      <span class="rich-pager-range"><b>${fmtNum(startIdx)}–${fmtNum(endIdx)}</b> / 共 <b>${fmtNum(safeTotal)}</b> ${esc(unitLabel)}</span>
      ${safePages <= 1 ? `<span class="rich-pager-page-tag">第 1 / 1 页</span>` : ""}
      ${sizeHtml}
    </div>
    ${navHtml}
    ${jumpHtml ? `<div class="rich-pager-tools">${jumpHtml}</div>` : ""}`;
  const goTo = target => {
    if (typeof onPage !== "function") return;
    const clamped = Math.min(safePages, Math.max(1, Math.round(Number(target) || 1)));
    if (clamped !== safePage) onPage(clamped);
  };
  container.querySelectorAll("[data-rich-page]").forEach(btn => {
    btn.addEventListener("click", () => {
      if (btn.disabled) return;
      goTo(btn.dataset.richPage);
    });
  });
  const jumpInput = container.querySelector(".rich-pager-input");
  const jumpBtn = container.querySelector(".rich-pager-go");
  const commitJump = () => {
    if (!jumpInput) return;
    const val = Number(jumpInput.value);
    if (!Number.isFinite(val) || val < 1) {
      jumpInput.value = String(safePage);
      jumpInput.focus();
      return;
    }
    const clamped = Math.min(safePages, Math.max(1, Math.round(val)));
    jumpInput.value = String(clamped);
    goTo(clamped);
  };
  if (jumpBtn) jumpBtn.addEventListener("click", commitJump);
  if (jumpInput) {
    jumpInput.addEventListener("keydown", e => {
      if (e.key === "Enter") { e.preventDefault(); commitJump(); }
    });
  }
  const sizeSel = container.querySelector(".rich-pager-size");
  if (sizeSel && typeof onPageSize === "function") {
    if (typeof enhanceSelect === "function") enhanceSelect(sizeSel);
    sizeSel.addEventListener("change", () => {
      const next = Number(sizeSel.value) || safeSize;
      if (next !== safeSize) onPageSize(next);
    });
  }
}
const COLLECTION_COMMENT_UID_META = {
  douyin: { inputLabel: "用户 sec_uid", placeholder: "输入 sec_uid 片段", dedupeLabel: "按 sec_uid 去重", prefix: "sec_uid: " },
  tiktok: { inputLabel: "用户 sec_uid", placeholder: "输入 sec_uid / UID 片段", dedupeLabel: "按用户去重", prefix: "ID: " },
  instagram: { inputLabel: "用户 @用户名 / ID", placeholder: "输入用户名或 ID 片段", dedupeLabel: "按用户去重", prefix: "@" },
  twitter: { inputLabel: "用户 @handle / ID", placeholder: "输入 @handle 或 ID 片段", dedupeLabel: "按用户去重", prefix: "@" },
  youtube: { inputLabel: "频道 ID / @handle", placeholder: "输入频道 ID 或 @handle", dedupeLabel: "按用户去重", prefix: "ID: " },
  bilibili: { inputLabel: "用户 UID / mid", placeholder: "输入用户 UID", dedupeLabel: "按 UID 去重", prefix: "UID: " },
  xhs: { inputLabel: "用户 ID", placeholder: "输入小红书用户 ID", dedupeLabel: "按用户去重", prefix: "ID: " },
  rednote: { inputLabel: "用户 ID", placeholder: "输入用户 ID 片段", dedupeLabel: "按用户去重", prefix: "ID: " },
  kuaishou: { inputLabel: "用户 ID", placeholder: "输入快手用户 ID", dedupeLabel: "按用户去重", prefix: "ID: " },
  facebook: { inputLabel: "用户 ID / 标识", placeholder: "输入用户 ID 或主页标识", dedupeLabel: "按用户去重", prefix: "ID: " },
  shipinhao: { inputLabel: "用户标识", placeholder: "输入视频号用户标识", dedupeLabel: "按用户去重", prefix: "ID: " },
};
function collectionCommentUidMeta(platform) {
  return COLLECTION_COMMENT_UID_META[platform] || {
    inputLabel: "用户 ID / sec_uid",
    placeholder: "输入用户标识片段",
    dedupeLabel: "按用户去重",
    prefix: "ID: ",
  };
}
function formatCommentUidChip(uid, platform) {
  const raw = String(uid || "").trim();
  if (!raw) return "";
  const meta = collectionCommentUidMeta(platform);
  if (meta.prefix === "@") return raw.startsWith("@") ? raw : `@${raw}`;
  return `${meta.prefix}${raw}`;
}
function commentAvatarHtml(name) {
  const text = String(name || "").trim() || "匿";
  const chars = Array.from(text);
  const initial = (chars[0] || "匿").toUpperCase();
  let hash = 0;
  for (let i = 0; i < text.length; i++) hash = ((hash << 5) - hash + text.charCodeAt(i)) | 0;
  const tone = Math.abs(hash) % 6;
  return `<span class="cc-avatar tone-${tone}" aria-hidden="true">${esc(initial)}</span>`;
}
function formatCommentTimeShort(unix) {
  if (!unix) return "—";
  const d = new Date(Number(unix) * 1000);
  if (Number.isNaN(d.getTime())) return "—";
  const pad = n => String(n).padStart(2, "0");
  return `${d.getFullYear()}/${pad(d.getMonth() + 1)}/${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}
function commentListSkeleton(count = 5) {
  return `<div class="cc-list-group cc-skeleton-group" aria-hidden="true">${Array.from({ length: count }, (_, i) => `
    <div class="cc-item cc-skeleton-item">
      <span class="sk cc-sk-avatar"></span>
      <div class="cc-sk-body">
        <div class="cc-sk-head"><span class="sk" style="width:${22 + (i % 3) * 10}%"></span><span class="sk" style="width:96px"></span></div>
        <span class="sk" style="width:${68 + (i % 3) * 10}%;height:14px;margin-top:8px"></span>
        ${i % 2 === 0 ? `<span class="sk" style="width:44%;height:13px;margin-top:6px"></span>` : ""}
      </div>
    </div>`).join("")}</div>`;
}
function renderUnifiedCommentItem(comment, {
  platform = "",
  showSource = false,
  allowUserFilter = false,
} = {}) {
  const nickname = comment.user_nickname || "匿名用户";
  const uid = String(comment.user_sec_uid || "").trim();
  const uidDisplay = uid ? formatCommentUidChip(uid, platform) : "";
  const isReply = Boolean(comment.reply_to || comment.is_reply);
  const likeCount = Number(comment.like_count || 0);
  const fullTime = fmtTime(comment.create_time);
  const shortTime = formatCommentTimeShort(comment.create_time);
  const rawText = String(comment.text || "");
  const sourceKw = String(comment.source_keyword || "").trim();
  const sourceDesc = String(comment.source_desc || "").trim();
  const sourceTitle = [sourceKw ? `#${sourceKw}` : "", sourceDesc].filter(Boolean).join(" · ");
  const hasSourceFoot = showSource && Boolean(sourceTitle || comment.content_id);
  const uidChip = uid
    ? `<button type="button" class="cc-uid-chip" data-uid="${esc(uid)}" onclick="copyCommentUidValue(this)" title="点击复制用户标识：${esc(uid)}"><span>${esc(uidDisplay)}</span>${ic("i-copy")}</button>`
    : "";
  const sourceBtn = hasSourceFoot
    ? `<button type="button" class="cc-source-pill" onclick="focusCollectionCommentWork(${Number(comment.content_id || 0)})" title="仅查看该作品评论：${esc(sourceTitle)}">${ic("i-film")}${sourceKw ? `<span class="cc-source-kw">#${esc(sourceKw)}</span>` : ""}<span class="cc-source-desc">${esc(sourceDesc || `作品 #${comment.content_id}`)}</span></button>`
    : "";
  const quickActions = `
    <div class="cc-item-actions">
      ${rawText ? `<button type="button" class="cc-mini-action" data-copy-text="${esc(rawText)}" onclick="copyCommentBodyText(this)" title="复制评论内容">${ic("i-copy")}<span>复制</span></button>` : ""}
      ${allowUserFilter && uid ? `<button type="button" class="cc-mini-action" data-uid="${esc(uid)}" onclick="filterCollectionCommentsByUser(this)" title="筛选该用户的全部评论">${ic("i-filter")}<span>只看 TA</span></button>` : ""}
    </div>`;
  return `<article class="collection-comment cc-item${isReply ? " is-reply" : ""}">
    ${commentAvatarHtml(nickname)}
    <div class="cc-item-main">
      <div class="collection-comment-head cc-item-head">
        <div class="cc-author-wrap">
          <div class="cc-author-line">
            <b class="cc-author-name">${esc(nickname)}</b>
            ${comment.ip_label ? `<span class="cc-badge region">${esc(comment.ip_label)}</span>` : ""}
            ${isReply ? `<span class="cc-badge reply">回复</span>` : ""}
          </div>
          ${uidChip}
        </div>
        <div class="cc-item-meta">
          <time class="cc-time" title="${esc(fullTime)}">${esc(shortTime)}</time>
          <span class="cc-likes${likeCount > 0 ? " has-likes" : ""}" title="${fmtNum(likeCount)} 赞">${ic("i-heart")}<span>${fmtNum(likeCount)}</span></span>
        </div>
      </div>
      <p class="cc-item-text${rawText ? "" : " is-empty"}">${rawText ? esc(rawText) : "（空评论）"}</p>
      <div class="cc-item-foot${hasSourceFoot ? " has-source" : ""}">
        ${sourceBtn}
        ${quickActions}
      </div>
    </div>
  </article>`;
}
function copyCommentUidValue(btn) {
  return copyTextValue(btn?.dataset?.uid || "", "用户标识已复制", "复制失败，请手动复制");
}
function copyCommentBodyText(btn) {
  return copyTextValue(btn?.dataset?.copyText || "", "评论内容已复制", "复制失败，请手动复制");
}
function filterCollectionCommentsByUser(btn) {
  const uid = String(btn?.dataset?.uid || "").trim();
  if (!uid) return;
  const input = $("collection-comments-secuid");
  if (input) input.value = uid;
  COLLECTION_COMMENT_PAGE = 1;
  loadCollectionComments(1);
}
function focusCollectionCommentWork(contentId) {
  const id = Number(contentId || 0);
  if (!id) return;
  COLLECTION_COMMENT_CONTENT_ID = id;
  COLLECTION_COMMENT_WORK_EXPANDED = false;
  const scope = $("collection-comments-scope");
  if (scope) {
    const matched = COLLECTION_PAGE_ITEMS.find(item => Number(item.id) === id);
    const label = matched && matched.desc
      ? `当前作品 #${id} · ${matched.desc.slice(0, 22)}${matched.desc.length > 22 ? "…" : ""}`
      : `当前作品 #${id}`;
    scope.innerHTML = `<option value="">全部作品</option><option value="${id}">${esc(label)}</option>`;
    scope.value = String(id);
    scope._csSync?.();
  }
  COLLECTION_COMMENT_PAGE = 1;
  loadCollectionComments(1);
}
function toggleCollectionWorkBanner() {
  COLLECTION_COMMENT_WORK_EXPANDED = !COLLECTION_COMMENT_WORK_EXPANDED;
  renderCollectionWorkBanner(COLLECTION_COMMENT_WORK);
}
function renderCollectionWorkBanner(contentInfo) {
  const banner = $("collection-comments-work-banner");
  if (!banner) return;
  const scopeVal = Number($("collection-comments-scope")?.value || COLLECTION_COMMENT_CONTENT_ID || 0);
  if (!scopeVal || !contentInfo) {
    banner.hidden = true;
    banner.innerHTML = "";
    return;
  }
  const desc = String(contentInfo.desc || "").trim();
  const isLong = desc.length > 68;
  const kw = String(contentInfo.keyword || "").trim();
  const author = String(contentInfo.author_name || "").trim();
  const url = String(contentInfo.url || "").trim();
  banner.hidden = false;
  banner.innerHTML = `
    <div class="cc-work-banner-main">
      <div class="cc-work-banner-tags">
        <span class="cc-work-tag-id">作品 #${Number(contentInfo.id || scopeVal)}</span>
        ${kw ? `<span class="meta-chip group">#${esc(kw)}</span>` : ""}
        ${author ? `<span class="cc-work-author">${esc(author)}</span>` : ""}
      </div>
      <div class="cc-work-banner-desc${COLLECTION_COMMENT_WORK_EXPANDED ? " is-expanded" : ""}" title="${esc(desc)}">${esc(desc || contentInfo.aweme_id || "未命名作品")}</div>
    </div>
    <div class="cc-work-banner-actions">
      ${isLong ? `<button type="button" class="ghost sm cc-banner-btn" onclick="toggleCollectionWorkBanner()">${COLLECTION_COMMENT_WORK_EXPANDED ? "收起文案" : "展开文案"}</button>` : ""}
      ${url ? `<a class="cc-banner-link" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${ic("i-external")}原作品</a>` : ""}
      <button type="button" class="ghost sm cc-banner-btn" onclick="switchCollectionCommentsToAll()">看全部作品</button>
    </div>`;
}
function switchCollectionCommentsToAll() {
  COLLECTION_COMMENT_CONTENT_ID = 0;
  COLLECTION_COMMENT_WORK = null;
  COLLECTION_COMMENT_WORK_EXPANDED = false;
  const scope = $("collection-comments-scope");
  if (scope) {
    scope.value = "";
    scope._csSync?.();
  }
  COLLECTION_COMMENT_PAGE = 1;
  loadCollectionComments(1);
}
async function loadCollectionContents(page = COLLECTION_PAGE, quiet = false) {
  if (!COLLECTION_JOB_ID) return;
  const targetJobId = COLLECTION_JOB_ID;
  COLLECTION_PAGE = Math.max(1, Number(page) || 1);
  const q = ($("col-result-search")?.value || "").trim();
  const dlStatus = ($("col-result-status")?.value || "").trim();
  const isCurrent = beginViewRequest("collection-contents", () => `${COLLECTION_JOB_ID}:${COLLECTION_PAGE}:${COLLECTION_PAGE_SIZE}:${q}:${dlStatus}`);
  const body = $("collection-content-list");
  if (!quiet) {
    $("col-result-reuse").hidden = true;
    $("col-result-batch-dl").disabled = true;
    setHtmlIfChanged(body, collectionResultSkeleton(4));
  }
  try {
    const params = new URLSearchParams({ page: String(COLLECTION_PAGE), page_size: String(COLLECTION_PAGE_SIZE) });
    if (q) params.set("q", q);
    if (dlStatus) params.set("download_status", dlStatus);
    const result = await api(`/api/collections/${targetJobId}/contents?${params.toString()}`);
    if (!isCurrent()) return;
    COLLECTION_PAGE = Number(result.page || 1);
    COLLECTION_PAGE_ITEMS = Array.isArray(result.items) ? result.items : [];
    $("col-result-reuse").hidden = !COLLECTION_PAGE_ITEMS.some(item => item.local_exists && item.download_status === "done");
    const pendingCount = COLLECTION_PAGE_ITEMS.filter(item => {
      const isTextOnly = (item.platform === "twitter" || item.platform === "facebook") && !item.media_count && !item.cover_url && item.media_type !== "video";
      return !item.local_exists && !isTextOnly && item.download_status !== "downloading";
    }).length;
    const batchBtn = $("col-result-batch-dl");
    if (batchBtn) {
      batchBtn.disabled = pendingCount === 0;
      batchBtn.innerHTML = `${ic("i-download")}批量下载本页未下载${pendingCount ? ` (${pendingCount})` : ""}`;
    }
    const html = COLLECTION_PAGE_ITEMS.map(collectionResultCard).join("") || collectionEmpty(q || dlStatus ? "没有符合筛选条件的采集作品" : "任务暂时没有作品结果", q || dlStatus ? "调整关键词或下载状态筛选后重试" : "采集中可稍后刷新；失败任务可查看错误并续跑");
    setHtmlIfChanged(body, html);
    const job = COLLECTION_JOBS.find(j => j.id === targetJobId);
    COLLECTION_RENDERED_JOB_ID = targetJobId;
    COLLECTION_RENDERED_SIG = collectionJobResultSig(job, COLLECTION_PAGE);
    $("collection-result-count").textContent = `共 ${fmtNum(result.total)} 个作品`;
    renderRichPager($("collection-pager"), {
      page: result.page,
      pages: result.pages,
      total: result.total,
      pageSize: result.page_size || COLLECTION_PAGE_SIZE,
      pageSizes: [10, 20, 40, 50, 100],
      unitLabel: "个作品",
      ariaLabel: "采集作品分页",
      onPage: nextPage => {
        loadCollectionContents(nextPage);
        const card = $("collection-results-card");
        if (card) {
          const reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
          card.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "start" });
        }
      },
      onPageSize: nextSize => {
        COLLECTION_PAGE_SIZE = nextSize;
        COLLECTION_PAGE = 1;
        loadCollectionContents(1);
      },
    });
  } catch (e) {
    if (!isCurrent()) return;
    COLLECTION_RENDERED_SIG = "";
    COLLECTION_PAGE_ITEMS = [];
    $("col-result-reuse").hidden = true;
    $("col-result-batch-dl").disabled = true;
    setHtmlIfChanged(body, collectionEmpty("结果加载失败", e.message));
    $("collection-result-count").textContent = "";
    const pager = $("collection-pager");
    if (pager) { pager.hidden = true; pager.innerHTML = ""; }
  }
}
function collectionCommentParams({ exportMode = false } = {}) {
  const params = new URLSearchParams();
  const scope = $("collection-comments-scope");
  const contentId = scope ? String(scope.value || "") : String(COLLECTION_COMMENT_CONTENT_ID || "");
  const q = $("collection-comments-q")?.value.trim() || "";
  const region = $("collection-comments-region")?.value.trim() || "";
  const secUid = $("collection-comments-secuid")?.value.trim() || "";
  const replyType = $("collection-comments-reply-type")?.value || "";
  const sort = $("collection-comments-sort")?.value || "latest";
  const dedupe = Boolean($("collection-comments-dedupe")?.checked);
  if (contentId) params.set("content_id", contentId);
  if (q) params.set("q", q);
  if (region) params.set("ip_label", region);
  if (secUid) params.set("user_sec_uid", secUid);
  if (replyType) params.set("reply_type", replyType);
  if (sort && sort !== "latest") params.set("sort", sort);
  if (dedupe) params.set("dedupe_users", "true");
  if (!exportMode) {
    params.set("paginate", "true");
    params.set("page", String(COLLECTION_COMMENT_PAGE));
    params.set("page_size", String(COLLECTION_COMMENT_PAGE_SIZE));
  }
  return params;
}
function applyCollectionCommentPlatformUI(platform) {
  const pf = platform || PLATFORM || "";
  COLLECTION_COMMENT_PLATFORM = pf;
  const pfName = PF_NAME[pf] || "";
  const meta = collectionCommentUidMeta(pf);
  const pill = $("collection-comments-platform");
  if (pill) {
    pill.textContent = pfName;
    pill.hidden = !pfName;
  }
  const uidLabel = $("collection-comments-secuid-label");
  if (uidLabel) uidLabel.textContent = meta.inputLabel;
  const uidInput = $("collection-comments-secuid");
  if (uidInput) uidInput.placeholder = meta.placeholder;
  const dedupeLabel = $("collection-comments-dedupe-label");
  if (dedupeLabel) dedupeLabel.textContent = meta.dedupeLabel;
}
function updateCollectionCommentFilterState() {
  const q = $("collection-comments-q")?.value.trim() || "";
  const region = $("collection-comments-region")?.value.trim() || "";
  const secUid = $("collection-comments-secuid")?.value.trim() || "";
  const replyType = $("collection-comments-reply-type")?.value || "";
  const sort = $("collection-comments-sort")?.value || "latest";
  const dedupe = Boolean($("collection-comments-dedupe")?.checked);
  const activeCount = [q, region, secUid, replyType, sort !== "latest" ? sort : "", dedupe ? "1" : ""].filter(Boolean).length;
  const badge = $("collection-comments-active-badge");
  if (badge) {
    badge.hidden = activeCount === 0;
    badge.textContent = activeCount > 0 ? `已启用 ${activeCount} 项筛选` : "";
  }
  const resetBtn = $("collection-comments-reset");
  if (resetBtn) resetBtn.disabled = activeCount === 0;
}
function collectionCommentMarkup(comment) {
  const scopeVal = Number($("collection-comments-scope")?.value || COLLECTION_COMMENT_CONTENT_ID || 0);
  return renderUnifiedCommentItem(comment, {
    platform: comment.platform || COLLECTION_COMMENT_PLATFORM || PLATFORM,
    showSource: !scopeVal,
    allowUserFilter: true,
  });
}
async function loadCollectionComments(page = COLLECTION_COMMENT_PAGE) {
  const modal = $("collection-comments-modal");
  const list = $("collection-comments-list");
  if (!modal || !list || !COLLECTION_JOB_ID) return;
  COLLECTION_COMMENT_PAGE = Math.max(1, Number(page) || 1);
  updateCollectionCommentFilterState();
  const request = ++COLLECTION_COMMENT_REQUEST;
  list.innerHTML = commentListSkeleton(5);
  try {
    const result = await api(`/api/collections/${COLLECTION_JOB_ID}/comments?${collectionCommentParams().toString()}`);
    if (request !== COLLECTION_COMMENT_REQUEST || modal.style.display === "none") return;
    const payload = Array.isArray(result)
      ? { items: result, total: result.length, page: 1, page_size: COLLECTION_COMMENT_PAGE_SIZE, pages: 1, has_prev: false, has_next: false }
      : result;
    COLLECTION_COMMENT_PAGE = Number(payload.page || 1);
    COLLECTION_COMMENT_TOTAL = Number(payload.total || 0);
    COLLECTION_COMMENT_PAGES = Math.max(1, Number(payload.pages || 1));
    if (payload.platform) applyCollectionCommentPlatformUI(payload.platform);
    const scopeVal = Number($("collection-comments-scope")?.value || 0);
    const subtitle = $("collection-comments-subtitle");
    if (subtitle) {
      subtitle.textContent = scopeVal
        ? `采集任务 #${COLLECTION_JOB_ID} · 当前作品 #${scopeVal} 的评论明细`
        : `采集任务 #${COLLECTION_JOB_ID} · 跨作品全部已采评论`;
    }
    COLLECTION_COMMENT_WORK = payload.content || (scopeVal ? COLLECTION_PAGE_ITEMS.find(item => Number(item.id) === scopeVal) : null) || null;
    if (scopeVal && COLLECTION_COMMENT_WORK) {
      const scope = $("collection-comments-scope");
      const opt = scope?.querySelector(`option[value="${scopeVal}"]`);
      if (opt && COLLECTION_COMMENT_WORK.desc) {
        const cleanDesc = String(COLLECTION_COMMENT_WORK.desc).replace(/\s+/g, " ").trim();
        opt.textContent = `当前作品 #${scopeVal} · ${cleanDesc.slice(0, 22)}${cleanDesc.length > 22 ? "…" : ""}`;
        scope._csSync?.();
      }
    }
    renderCollectionWorkBanner(COLLECTION_COMMENT_WORK);
    $("collection-comments-count").textContent = `共 ${fmtNum(COLLECTION_COMMENT_TOTAL)} 条符合条件的评论`;
    const exportBtn = $("collection-comments-export");
    if (exportBtn) exportBtn.disabled = COLLECTION_COMMENT_TOTAL === 0;
    const items = Array.isArray(payload.items) ? payload.items : [];
    list.innerHTML = items.length
      ? `<div class="cc-list-group">${items.map(collectionCommentMarkup).join("")}</div>`
      : `<div class="empty cc-empty"><div class="empty-ic">${ic("i-msg")}</div><div class="empty-t">没有符合条件的评论</div><div class="empty-sub">调整关键词、地区或筛选条件后重试</div></div>`;
    list.scrollTop = 0;
    renderRichPager($("collection-comments-pager"), {
      page: COLLECTION_COMMENT_PAGE,
      pages: COLLECTION_COMMENT_PAGES,
      total: COLLECTION_COMMENT_TOTAL,
      pageSize: Number(payload.page_size || COLLECTION_COMMENT_PAGE_SIZE),
      pageSizes: [10, 20, 40, 50, 100],
      unitLabel: "条评论",
      ariaLabel: "采集评论分页",
      onPage: nextPage => loadCollectionComments(nextPage),
      onPageSize: nextSize => {
        COLLECTION_COMMENT_PAGE_SIZE = nextSize;
        COLLECTION_COMMENT_PAGE = 1;
        loadCollectionComments(1);
      },
    });
  } catch (e) {
    if (request !== COLLECTION_COMMENT_REQUEST) return;
    list.innerHTML = `<div class="empty cc-empty"><div class="empty-ic">${ic("i-alert")}</div><div class="empty-t">加载失败</div><div class="empty-sub">${esc(e.message)}</div></div>`;
    const pager = $("collection-comments-pager");
    if (pager) { pager.hidden = true; pager.innerHTML = ""; }
  }
}
function scheduleCollectionCommentFilter(immediate = false) {
  const scope = $("collection-comments-scope");
  const nextScope = Number(scope?.value || 0);
  if (nextScope !== COLLECTION_COMMENT_CONTENT_ID) {
    COLLECTION_COMMENT_CONTENT_ID = nextScope;
    COLLECTION_COMMENT_WORK_EXPANDED = false;
  }
  COLLECTION_COMMENT_PAGE = 1;
  clearTimeout(COLLECTION_COMMENT_TIMER);
  if (immediate) {
    loadCollectionComments(1);
    return;
  }
  COLLECTION_COMMENT_TIMER = setTimeout(() => loadCollectionComments(1), 220);
}
function resetCollectionCommentFilters({ reload = true } = {}) {
  ["collection-comments-q", "collection-comments-region", "collection-comments-secuid"].forEach(id => { const el = $(id); if (el) el.value = ""; });
  const replySel = $("collection-comments-reply-type");
  if (replySel) { replySel.value = ""; replySel._csSync?.(); }
  const sortSel = $("collection-comments-sort");
  if (sortSel) { sortSel.value = "latest"; sortSel._csSync?.(); }
  const dedupe = $("collection-comments-dedupe");
  if (dedupe) dedupe.checked = false;
  const scope = $("collection-comments-scope");
  if (scope) { scope.value = String(COLLECTION_COMMENT_CONTENT_ID || ""); scope._csSync?.(); }
  COLLECTION_COMMENT_PAGE = 1;
  updateCollectionCommentFilterState();
  if (reload) loadCollectionComments(1);
}
async function showCollectionComments(contentId = 0) {
  const modal = $("collection-comments-modal");
  const scope = $("collection-comments-scope");
  if (!modal || !COLLECTION_JOB_ID) return;
  COLLECTION_COMMENT_CONTENT_ID = Number(contentId) || 0;
  COLLECTION_COMMENT_WORK_EXPANDED = false;
  const job = COLLECTION_JOBS.find(j => j.id === COLLECTION_JOB_ID);
  applyCollectionCommentPlatformUI(job?.platform || PLATFORM);
  const matched = COLLECTION_COMMENT_CONTENT_ID
    ? COLLECTION_PAGE_ITEMS.find(item => Number(item.id) === COLLECTION_COMMENT_CONTENT_ID)
    : null;
  COLLECTION_COMMENT_WORK = matched || null;
  if (scope) {
    let optionsHtml = `<option value="">全部作品</option>`;
    if (COLLECTION_COMMENT_CONTENT_ID > 0) {
      const cleanDesc = matched && matched.desc ? String(matched.desc).replace(/\s+/g, " ").trim() : "";
      const label = cleanDesc
        ? `当前作品 #${COLLECTION_COMMENT_CONTENT_ID} · ${cleanDesc.slice(0, 22)}${cleanDesc.length > 22 ? "…" : ""}`
        : `当前作品 #${COLLECTION_COMMENT_CONTENT_ID}`;
      optionsHtml += `<option value="${COLLECTION_COMMENT_CONTENT_ID}">${esc(label)}</option>`;
    }
    scope.innerHTML = optionsHtml;
    scope.value = COLLECTION_COMMENT_CONTENT_ID > 0 ? String(COLLECTION_COMMENT_CONTENT_ID) : "";
    scope._csSync?.();
  }
  resetCollectionCommentFilters({ reload: false });
  renderCollectionWorkBanner(COLLECTION_COMMENT_WORK);
  modal.style.display = "flex"; modalOpened(modal);
  setTimeout(() => modal.querySelector(".pv-close")?.focus(), 0);
  await loadCollectionComments(1);
}
async function exportFilteredCollectionComments(button) {
  if (!COLLECTION_JOB_ID) return;
  await withBusy(button, "导出中", async () => {
    try {
      const params = collectionCommentParams({ exportMode: true });
      await _downloadExcelReport(`/api/collections/${COLLECTION_JOB_ID}/export.xlsx?${params.toString()}`, `keyword-collection-${COLLECTION_JOB_ID}-filtered.xlsx`);
      toast("当前筛选结果已导出", "ok");
    } catch (e) { toast("导出失败：" + e.message, "err"); }
  });
}
function hideCollectionComments() {
  if (typeof _openSelectClose === "function") _openSelectClose();
  const modal = $("collection-comments-modal");
  ++COLLECTION_COMMENT_REQUEST;
  clearTimeout(COLLECTION_COMMENT_TIMER);
  modal.style.display = "none"; modalClosed(modal);
}
async function cancelCollection(jobId) {
  const btn = evtBtn();
  if (!await uiConfirm({ title: "取消采集任务", message: "任务会在当前请求完成后安全停止，已经保存的结果会保留。", okText: "取消任务", danger: true })) return;
  await withBusy(btn, "取消中", async () => {
    try { await api(`/api/collections/${jobId}/cancel`, { method: "POST" }); toast("已请求停止任务", "ok"); await refreshCollections(); }
    catch (e) { toast("取消失败：" + e.message, "err"); }
  });
}
async function retryCollection(jobId) {
  const btn = evtBtn();
  await withBusy(btn, "提交中", async () => {
    try {
      const r = await api(`/api/collections/${jobId}/retry`, { method: "POST" });
      toast(
        r && r.browser_synced
          ? "已同步验证窗口登录态，任务已继续排队（已有结果会自动去重）"
          : "任务已重新进入队列，已有结果会自动去重",
        "ok",
      );
      await refreshCollections();
    } catch (e) { toast("续跑失败：" + e.message, "err"); }
  });
}
async function deleteCollection(jobId) {
  const btn = evtBtn();
  if (!await uiConfirm({ title: "删除采集任务", message: "将删除任务及其作品、评论记录；本地已下载文件不会被删除。", okText: "删除", danger: true })) return;
  await withBusy(btn, "删除中", async () => {
    try { await api(`/api/collections/${jobId}`, { method: "DELETE" }); selCollection.delete(Number(jobId)); if (COLLECTION_RENDERED_JOB_ID === Number(jobId)) { COLLECTION_RENDERED_JOB_ID = 0; COLLECTION_RENDERED_SIG = ""; } if (COLLECTION_JOB_ID === jobId) closeCollectionResults(); toast("任务记录已删除，本地文件已保留", "ok"); await refreshCollections(); }
    catch (e) { toast("删除失败：" + e.message, "err"); }
  });
}
async function exportCollection(jobId, explicitBtn = null) {
  const btn = explicitBtn || evtBtn();
  await withBusy(btn, "导出中", async () => {
    try {
      await _downloadExcelReport(
        `/api/collections/${jobId}/export.xlsx`,
        `keyword-collection-${jobId}.xlsx`,
      );
      toast("采集报告已导出", "ok");
    } catch (e) {
      toast("导出失败：" + e.message, "err");
    }
  });
}
