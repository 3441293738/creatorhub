// 13-monitors-contents.js — 主页作品监控目标管理、已捕获内容库检索、批量操作与本地文件定位。
let _MON_BATCH_MODE = false;
function toggleMonitorBatchMode(force) {
  _MON_BATCH_MODE = typeof force === "boolean" ? force : !_MON_BATCH_MODE;
  const singleWrap = $("t-single-wrap"), batchWrap = $("t-batch-wrap"), btn = $("t-batch-toggle");
  const aliasInput = $("t-alias"), feedback = $("t-url-feedback");
  if (singleWrap) singleWrap.hidden = _MON_BATCH_MODE;
  if (batchWrap) batchWrap.hidden = !_MON_BATCH_MODE;
  if (btn) {
    btn.classList.toggle("is-active", _MON_BATCH_MODE);
    const label = btn.querySelector("span");
    if (label) label.textContent = _MON_BATCH_MODE ? "返回单条输入" : "多行批量导入";
  }
  if (aliasInput) {
    aliasInput.disabled = _MON_BATCH_MODE;
    if (_MON_BATCH_MODE) aliasInput.value = "";
    aliasInput.placeholder = _MON_BATCH_MODE ? "批量导入时跳过管理别名" : "如：体育主号";
  }
  if (feedback) {
    feedback.textContent = _MON_BATCH_MODE
      ? "每行一条创作者主页链接、分享文案或 ID（最多 100 条），共用下方账号、频率、下载与通知配置，重复项自动跳过"
      : "支持完整分享文案、主页长链、平台短链或用户 ID";
  }
  if (_MON_BATCH_MODE) $("t-urls-batch")?.focus();
  else $("t-url")?.focus();
}
async function addMonitor() {
  const btn = evtBtn() || document.querySelector('button[onclick="addMonitor()"]');
  if (btn?.disabled) return;
  const platform = PLATFORM;
  const account = $("t-acc").value;
  if (MONITOR_ACCOUNT_REQUIRED.includes(platform) && !account) {
    toast($("t-acc").options.length > 1 ? "请选择监控账号" : "请先在账号矩阵登录" + PF_NAME[platform] + "账号", "err");
    return;
  }
  let interval;
  try { interval = monitorIntervalSeconds("t-interval"); }
  catch (error) { toast(error.message, "err"); return; }
  const invalid = checkTaskNumbers(["t-recent-days", "t-min-likes", "t-min-comments"]);
  if (invalid) { invalid.focus(); return; }
  const downloadMode = $("t-download").value;
  const sharedPayload = {
    platform: PLATFORM, target_kind: "creator",
    account_id: PLATFORM === "shipinhao" ? null : ($("t-acc").value ? +$("t-acc").value : null),
    interval_seconds: interval,
    initial_backfill_count: !["xhs", "rednote"].includes(PLATFORM)
      ? ($("t-backfill").value === "" ? null : +$("t-backfill").value) : 0,
    download_dir: downloadMode === "none" ? "" : $("t-dir").value.trim(),
    video_quality: QUALITY_PLATFORMS.includes(PLATFORM) && downloadMode !== "none" && downloadMode !== "images" ? $("t-quality").value : "",
    download_enabled: downloadMode !== "none",
    media_filter: downloadMode === "none" ? "all" : downloadMode,
    download_keywords: downloadMode === "none" ? [] : parseDownloadKeywords($("t-dl-keywords")?.value),
    max_scrolls: +$("t-max-scrolls").value,
    max_items_per_scan: +$("t-max-items").value,
    record_media_filter: $("t-record-media").value,
    recent_days: Math.max(0, +$("t-recent-days").value || 0),
    min_like_count: Math.max(0, +$("t-min-likes").value || 0),
    min_comment_count: Math.max(0, +$("t-min-comments").value || 0),
    include_keywords: parseDanmakuKeywords($("t-include-keywords").value),
    exclude_keywords: parseDanmakuKeywords($("t-exclude-keywords").value),
    group_name: getMetaValue("t-group").trim(),
    tags: parseTags(getMetaValue("t-tags")),
    ...readMonitorNotifyEditor("t-notify-cfg"),
  };

  if (_MON_BATCH_MODE) {
    const rawLines = [...new Set(
      ($("t-urls-batch")?.value || "").split(/\r?\n/).map(s => s.trim()).filter(Boolean)
    )];
    if (!rawLines.length) {
      toast("请在文本框内每行粘贴一个创作者主页链接、短链或 ID", "err");
      $("t-urls-batch")?.focus();
      return;
    }
    if (rawLines.length > 100) {
      toast(`单次批量导入最多 100 条（当前 ${rawLines.length} 条），请分批提交`, "err");
      return;
    }
    $("add-msg").textContent = `正在批量解析 ${rawLines.length} 条主页目标…`;
    await withBusy(btn, "批量导入中", async () => {
      try {
        const r = await api("/api/monitors/batch", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ url_or_secuids: rawLines, ...sharedPayload }),
        });
        const created = Number(r.created || 0);
        const dup = Number(r.skipped_duplicate || 0);
        const failed = Number(r.failed || 0);
        const failedInputs = Array.isArray(r.errors) ? r.errors.map(e => e.input).filter(Boolean) : [];
        if ($("t-urls-batch")) $("t-urls-batch").value = failed > 0 ? failedInputs.join("\n") : "";
        const summary = `新增 ${created} 条` + (dup ? `，跳过重复 ${dup} 条` : "") + (failed ? `，失败 ${failed} 条` : "");
        $("add-msg").textContent = summary;
        const firstErr = failed > 0 && r.errors?.[0]?.error ? `（首个失败原因：${r.errors[0].error}）` : "";
        toast(`批量导入完成：${summary}${firstErr}`, failed && !created ? "err" : (failed ? "info" : "ok"), failed ? 7000 : 4000);
        if (created > 0) globalThis.CreatorHubWorkbench?.completed?.("monitors");
      } catch (e) {
        $("add-msg").textContent = "批量导入失败: " + e.message;
        toast("批量导入失败:" + e.message, "err");
      }
      refreshMonitors();
    });
    return;
  }

  if (!$("t-url").value.trim()) { toast("请输入创作者主页链接 / 短链 / ID", "err"); $("t-url").focus(); return; }
  await withBusy(btn, "识别中", async () => {
    try {
      const normalizedTarget = await normalizeMonitorTarget(null, { quiet: true, toastErrors: true });
      if (!normalizedTarget || platform !== PLATFORM || account !== $("t-acc").value) return;
      const url_or_secuid = $("t-url").value.trim();
      $("add-msg").textContent = "解析中…";
      await api("/api/monitors", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          url_or_secuid,
          ...sharedPayload,
          alias: $("t-alias").value.trim(),
        }),
      });
      ["t-url", "t-dir", "t-alias", "t-dl-keywords"].forEach(id => { if ($(id)) $(id).value = ""; });
      setMetaValue("t-group", ""); setMetaValue("t-tags", "");
      resetMonitorNotifyEditor("t-notify-cfg", "monitor");
      resetMonitorTargetState();
      updateTaskSummary();
      $("add-msg").textContent = "已添加 ✓";
      toast("已开始主页作品监控", "ok");
      globalThis.CreatorHubWorkbench?.completed?.("monitors");
    } catch (e) { $("add-msg").textContent = "失败: " + e.message; toast("添加失败:" + e.message, "err"); }
    refreshMonitors();
  });
}
function numericSelectOptions(current, choices, unit = "") {
  const values = choices.map(([value]) => String(value));
  const rows = values.includes(String(current)) || current == null
    ? choices : [[current, `${current}${unit}（当前）`], ...choices];
  return rows.map(([value, label]) =>
    `<option value="${value}">${esc(label)}</option>`).join("");
}
function monitorIntervalText(seconds) {
  let left = Number(seconds);
  if (!Number.isFinite(left) || left <= 0) return "—";
  const parts = [];
  for (const [size, unit] of [[86400, "天"], [3600, "小时"], [60, "分钟"]]) {
    const count = Math.floor(left / size);
    if (count) parts.push(`${count} ${unit}`);
    left %= size;
  }
  if (left) parts.push(`${left} 秒`);
  return parts.join(" ");
}
const HOME_INTERVALS = [60, 300, 600, 900, 1800, 3600, 21600, 86400];
function monitorIntervalOptions(current, allowGlobal = false, home = false) {
  const choices = (home ? HOME_INTERVALS
    : [1, 5, 10, 15, 30, 60, 300, 600, 1800, 3600, 21600, 86400])
    .map(seconds => [seconds, `每 ${monitorIntervalText(seconds)}`]);
  if (allowGlobal) choices.unshift([0, "跟随全局设置"]);
  const selected = choices.some(([seconds]) => seconds === Number(current)) ? String(current) : "custom";
  choices.push(["custom", "自定义…"]);
  return choices.map(([value, label]) =>
    `<option value="${value}"${String(value) === selected ? " selected" : ""}>${esc(label)}</option>`).join("");
}
function setupMonitorInterval(id, seconds, allowGlobal = false) {
  const select = $(id);
  select.innerHTML = monitorIntervalOptions(seconds, allowGlobal, ["t-interval", "em-interval"].includes(id));
  select.dataset.allowGlobalInterval = String(allowGlobal);
  select.insertAdjacentHTML("afterend", `<div id="${id}-custom" class="monitor-interval-custom" hidden>
    <div class="form-field"><label for="${id}-amount">间隔数值</label>
      <input id="${id}-amount" type="number" inputmode="decimal" required aria-describedby="${id}-custom-help"></div>
    <div class="form-field"><label for="${id}-unit">时间单位</label>
      <select id="${id}-unit"><option value="1">秒</option><option value="60">分钟</option></select></div>
    <p id="${id}-custom-help" class="field-help">范围 1–86400 秒；分钟支持小数，换算后须为整秒。</p>
  </div>`);
  const amount = $(id + "-amount"), unit = $(id + "-unit"), custom = $(id + "-custom");
  const initial = seconds > 0 ? seconds : 300;
  let previousScale = initial % 60 === 0 ? 60 : 1;
  unit.value = String(previousScale); amount.value = String(initial / previousScale);
  const sync = () => {
    const active = select.value === "custom", scale = Number(unit.value);
    custom.hidden = !active; amount.disabled = unit.disabled = !active;
    amount.min = String(1 / scale); amount.max = String(86400 / scale);
    amount.step = scale === 1 ? "1" : "any";
    previousScale = scale;
    setFieldError(amount, "");
    unit._csSync?.(); select._csSync?.();
  };
  select._monitorIntervalSync = sync;
  select.addEventListener("change", sync);
  unit.addEventListener("change", () => {
    if (amount.value.trim() && Number.isFinite(Number(amount.value))) {
      amount.value = String(Number(amount.value) * previousScale / Number(unit.value));
    }
    sync();
  });
  amount.addEventListener("input", () => setFieldError(amount, ""));
  sync();
}
function monitorIntervalSeconds(id, quiet = false) {
  const select = $(id), custom = select.value === "custom";
  const input = custom ? $(id + "-amount") : select;
  if (!input && quiet) return null;
  const raw = input.value.trim();
  const scale = custom ? Number($(id + "-unit").value) : 1;
  const seconds = Number(raw) * scale, rounded = Math.round(seconds);
  if (!custom && raw === "0" && select.dataset.allowGlobalInterval === "true") return 0;
  if (!raw || ![1, 60].includes(scale) || !Number.isFinite(seconds)
      || rounded < 1 || rounded > 86400 || Math.abs(seconds - rounded) > 1e-6) {
    if (quiet) return null;
    const message = "请输入 1–86400 秒的间隔，换算后须为整秒";
    setFieldError(input, message); input.focus();
    uiEditorError(message, input.id);
  }
  if (!quiet) setFieldError(input, "");
  return rounded;
}
async function editMonitor(id) {
  const item = monitorById(id); if (!item) return;
  const accounts = monitorAccounts(item.platform);
  const supportsQuality = QUALITY_PLATFORMS.includes(item.platform);
  const accountOptions = accOptions(accounts, item.account_id ? "保持当前绑定" : "不指定账号", { preferCrawler: true });
  const intervalOptions = monitorIntervalOptions(item.interval_seconds || 300);
  const backfillOptions = numericSelectOptions(item.initial_backfill_count ?? 0, [
    [0, "不回填历史"], [5, "最近 5 条"], [20, "最近 20 条"], [-1, "尽可能全量"],
  ], " 条");
  const depthOptions = numericSelectOptions(item.max_scrolls ?? 0, [
    [0, "平台默认"], [3, "3 次下滑"], [6, "6 次下滑"],
    [12, "12 次下滑"], [20, "20 次下滑"], [30, "30 次下滑"],
    [50, "50 次下滑"], [100, "100 次下滑"],
  ]);
  const itemLimitOptions = numericSelectOptions(item.max_items_per_scan ?? 0, [
    [0, "平台默认"], [5, "5 条"], [12, "12 条"], [20, "20 条"],
    [50, "50 条"], [100, "100 条"], [200, "200 条"], [500, "500 条"], [1000, "1000 条"],
  ]);
  const syncEditMonitorDownload = () => {
    const dlMode = $("em-download")?.value || "all";
    const recMedia = $("em-record-media")?.value || "all";
    const isNone = dlMode === "none";
    if ($("em-dir-wrap")) $("em-dir-wrap").style.display = isNone ? "none" : "";
    if ($("em-quality-wrap")) $("em-quality-wrap").style.display = (supportsQuality && !isNone && dlMode !== "images") ? "" : "none";
    if ($("em-dl-keywords-wrap")) $("em-dl-keywords-wrap").style.display = isNone ? "none" : "";
    const warnEl = $("em-download-conflict");
    if (warnEl) {
      const warnings = [];
      if (!isNone && ((recMedia === "video" && dlMode === "images") || (recMedia === "images" && dlMode === "video"))) {
        warnings.push(`入库类型（${recMedia === "video" ? "仅视频" : "仅图文"}）与自动下载范围（${dlMode === "images" ? "仅图集" : "仅视频"}）互斥，将不会触发媒体下载。`);
      }
      if (!isNone) {
        const dlTerms = parseDownloadKeywords($("em-dl-keywords")?.value);
        const excTerms = parseDanmakuKeywords($("em-exclude-keywords")?.value);
        if (dlTerms.length && excTerms.length) {
          const excSet = new Set(excTerms.map(x => x.toLocaleLowerCase()));
          const overlap = dlTerms.filter(x => excSet.has(x.toLocaleLowerCase()));
          if (overlap.length) {
            warnings.push(`下载关键词「${overlap.join("、")}」同时位于入库排除关键词中，命中作品将被入库阶段丢弃。`);
          }
        }
      }
      warnEl.hidden = !warnings.length;
      warnEl.textContent = warnings.length ? "提示：" + warnings.join(" ") : "";
    }
  };
  const value = await new Promise(res => {
    _uiResolve = res; _uiCancelVal = null;
    _uiGetVal = () => {
      const downloadMode = $("em-download").value;
      const result = {
        alias: $("em-alias").value.trim(),
        group_name: getMetaValue("em-group").trim(),
        tags: parseTags(getMetaValue("em-tags")),
        interval_seconds: monitorIntervalSeconds("em-interval"),
        account_id: item.platform === "shipinhao"
          ? null
          : ($("em-account") && $("em-account").value ? +$("em-account").value : null),
        download_dir: downloadMode === "none" ? "" : $("em-dir").value.trim(),
        video_quality: $("em-quality") ? $("em-quality").value : "",
        download_enabled: downloadMode !== "none",
        media_filter: downloadMode === "none" ? "all" : downloadMode,
        download_keywords: downloadMode === "none" ? [] : parseDownloadKeywords($("em-dl-keywords")?.value),
        max_scrolls: +$("em-max-scrolls").value,
        max_items_per_scan: +$("em-max-items").value,
        record_media_filter: $("em-record-media").value,
        recent_days: Math.max(0, +$("em-recent-days").value || 0),
        min_like_count: Math.max(0, +$("em-min-likes").value || 0),
        min_comment_count: Math.max(0, +$("em-min-comments").value || 0),
        include_keywords: parseDanmakuKeywords($("em-include-keywords").value),
        exclude_keywords: parseDanmakuKeywords($("em-exclude-keywords").value),
        ...readMonitorNotifyEditor("em-notify-cfg"),
      };
      if ($("em-backfill")) result.initial_backfill_count = +$("em-backfill").value;
      return result;
    };
    $("ui-body").innerHTML = `
      <fieldset class="monitor-config-group">
        <legend>标识与归类</legend>
        <div><label class="field" for="em-alias">管理别名</label>
          <input id="em-alias" maxlength="60" value="${esc(item.alias || "")}" placeholder="便于快速识别"></div>
        <div class="row">
          <div><label class="field" for="em-group">分组</label><input id="em-group" data-meta-combo="group"></div>
          <div><label class="field" for="em-tags">标签</label><input id="em-tags" data-meta-combo="tags"></div>
        </div>
      </fieldset>
      <fieldset class="monitor-config-group">
        <legend>抓取策略</legend>
        <div class="row">
          <div><label class="field" for="em-interval">抓取频率</label>
            <select id="em-interval">${intervalOptions}</select></div>
          ${item.platform === "shipinhao"
            ? ""
            : `<div><label class="field" for="em-account">抓取账号</label><select id="em-account">${accountOptions}</select></div>`}
        </div>
        ${(!["xhs", "rednote"].includes(item.platform) && (!item.last_scan_at || !(item.content_count > 0))) ? `<div><label class="field" for="em-backfill">首次历史回填</label>
          <select id="em-backfill">${backfillOptions}</select></div>` : ""}
        <div class="form-grid cols-4">
          <div><label class="field" for="em-max-scrolls">抓取深度</label><select id="em-max-scrolls">${depthOptions}</select></div>
          <div><label class="field" for="em-max-items">每轮作品上限</label><select id="em-max-items">${itemLimitOptions}</select></div>
          <div><label class="field" for="em-record-media">入库作品类型</label><select id="em-record-media"><option value="all">全部入库</option><option value="video">仅视频</option><option value="images">仅图文/图集</option></select></div>
          <div><label class="field" for="em-recent-days">发布时间范围</label><input id="em-recent-days" type="number" min="0" max="3650" inputmode="numeric"><div class="field-help">最近 N 天；0 表示不限</div></div>
        </div>
        <div class="form-grid cols-4">
          <div><label class="field" for="em-min-likes">最低点赞数</label><input id="em-min-likes" type="number" min="0" max="1000000000" inputmode="numeric"></div>
          <div><label class="field" for="em-min-comments">最低评论数</label><input id="em-min-comments" type="number" min="0" max="1000000000" inputmode="numeric"></div>
          <div><label class="field" for="em-include-keywords">入库必须包含</label><input id="em-include-keywords" maxlength="320" placeholder="多个词用逗号分隔"></div>
          <div><label class="field" for="em-exclude-keywords">入库排除关键词</label><input id="em-exclude-keywords" maxlength="320" placeholder="多个词用逗号分隔"></div>
        </div>
        <div class="field-help">此处筛选决定是否入库；抓取深度越高，单轮耗时和账号访问频率越高。</div>
      </fieldset>
      <fieldset class="monitor-config-group">
        <legend>记录与下载</legend>
        <div class="row">
          <div><label class="field" for="em-download">自动下载范围</label>
            <select id="em-download"><option value="all">全部作品</option><option value="video">仅视频</option><option value="images">仅图集</option><option value="none">仅记录，不下载</option></select>
            <div class="field-help" id="em-download-conflict" style="color:var(--warn)" hidden></div></div>
          ${supportsQuality ? `<div id="em-quality-wrap"><label class="field" for="em-quality">视频画质</label>
            <select id="em-quality"><option value="">跟随全局默认</option><option value="highest">原画/最高</option><option value="1080">1080P</option><option value="720">720P</option><option value="540">540P</option><option value="lowest">最低省流</option></select></div>` : ""}
        </div>
        <div id="em-dl-keywords-wrap"><label class="field" for="em-dl-keywords">下载关键词过滤(可选) <span class="field-scope">留空下载全部</span></label>
          <input id="em-dl-keywords" maxlength="600" placeholder="多个词用逗号分隔，任一命中即下载，不区分大小写">
          <div class="field-help">未命中关键词的作品照常入库元数据（仅记录），不下载媒体。</div></div>
        <div id="em-dir-wrap"><label class="field" for="em-dir">下载目录</label>
          <div class="dir-picker-row is-compact">
            <input id="em-dir" value="${esc(item.download_dir || "")}" placeholder="留空跟随全局默认" autocomplete="off" spellcheck="false">
            <button type="button" class="ghost sm dir-pick-btn" onclick="pickDownloadDir('em-dir', { title: '选择监控目标下载目录' })" title="选择外部文件夹"><svg aria-hidden="true"><use href="#i-folder"/></svg><span>选择</span></button>
          </div></div>
      </fieldset>
      <fieldset class="monitor-config-group">
        <legend>通知渠道与推送内容</legend>
        <div id="em-notify-cfg"></div>
      </fieldset>`;
    mountMonitorNotifyEditor("em-notify-cfg", "monitor", item);
    enhanceMetaControl($("em-group"), "group"); enhanceMetaControl($("em-tags"), "tags");
    setMetaValue("em-group", item.group_name || ""); setMetaValue("em-tags", itemTags(item).join(","));
    setupMonitorInterval("em-interval", item.interval_seconds || 300);
    if ($("em-account")) $("em-account").value = item.account_id ? String(item.account_id) : "";
    if ($("em-backfill")) $("em-backfill").value = String(item.initial_backfill_count ?? 0);
    if ($("em-quality")) $("em-quality").value = item.video_quality || "";
    $("em-download").value = item.download_enabled === false ? "none" : (item.media_filter || "all");
    $("em-dl-keywords").value = (item.download_keywords || []).join(", ");
    $("em-max-scrolls").value = String(item.max_scrolls ?? 0);
    $("em-max-items").value = String(item.max_items_per_scan ?? 0);
    $("em-record-media").value = item.record_media_filter || "all";
    $("em-recent-days").value = String(item.recent_days || 0);
    $("em-min-likes").value = String(item.min_like_count || 0);
    $("em-min-comments").value = String(item.min_comment_count || 0);
    $("em-include-keywords").value = (item.include_keywords || []).join(", ");
    $("em-exclude-keywords").value = (item.exclude_keywords || []).join(", ");
    $("em-download")?.addEventListener("change", syncEditMonitorDownload);
    $("em-record-media")?.addEventListener("change", syncEditMonitorDownload);
    $("em-dl-keywords")?.addEventListener("input", syncEditMonitorDownload);
    $("em-exclude-keywords")?.addEventListener("input", syncEditMonitorDownload);
    ["em-interval", "em-account", "em-backfill", "em-quality", "em-download",
      "em-max-scrolls", "em-max-items", "em-record-media"]
      .forEach(key => { const el = $(key); if (el) enhanceSelect(el); });
    syncEditMonitorDownload();
    _uiOpen("编辑主页作品监控", "监控对象保持不变。更换创作者主页，请新建主页作品监控。", {
      okText: "保存修改", wide: true, icon: "i-eye",
      submit: value => api("/api/monitors/" + id, {
        method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(value),
      }),
    });
  });
  if (value === null) return;
  toast("主页作品监控配置已更新", "ok"); refreshMonitors(); refreshContents();
}
function monitorStrategySummary(t) {
  const defaultDepthByPlatform = {
    xhs: 6, rednote: 6, shipinhao: 10,
    bilibili: 4, instagram: 4, twitter: 4, facebook: 4, youtube: 4,
  };
  const depth = t.max_scrolls || defaultDepthByPlatform[t.platform] || 12;
  const limit = t.max_items_per_scan || (["xhs", "rednote"].includes(t.platform) ? 12 : 0);
  const filters = [];
  if (t.record_media_filter && t.record_media_filter !== "all") filters.push(t.record_media_filter === "video" ? "视频" : "图文");
  if (t.recent_days) filters.push(`${t.recent_days}天内`);
  if (t.min_like_count) filters.push(`赞≥${fmtNum(t.min_like_count)}`);
  if (t.min_comment_count) filters.push(`评≥${fmtNum(t.min_comment_count)}`);
  if ((t.include_keywords || []).length) filters.push(`含 ${t.include_keywords.join("/")}`);
  if ((t.exclude_keywords || []).length) filters.push(`排除 ${t.exclude_keywords.join("/")}`);
  const dlKw = t.download_enabled !== false && Array.isArray(t.download_keywords) ? t.download_keywords : [];
  const dlKwText = dlKw.length ? `下载词 ${dlKw.join("/")}` : "";
  const filterLabel = filters.length ? filters.join(" · ") : "无入库筛选";
  return `${dlKwText ? `<span class="pill q bare" title="${esc(dlKwText)}">${esc(dlKwText)}</span>` : ""}<span class="pill q bare" title="${esc(filterLabel)}">深度 ${depth}</span><span class="pill q bare" title="${esc(filterLabel)}">上限 ${limit || "不限"}</span>${filters.length ? `<span class="pill q bare" title="${esc(filterLabel)}">${esc(filterLabel)}</span>` : ""}`;
}
const selMon = new Set();
const MON_CBS = '#mon-table input[type="checkbox"][data-id]';
function monToggleOne(id, on) {
  on ? selMon.add(id) : selMon.delete(id);
  const cb = document.querySelector(`#mon-table input[type="checkbox"][data-id="${id}"]`);
  cb?.closest("tr")?.classList.toggle("is-selected", !!on);
  updateMonSelBar();
}
function monToggleAll(on) {
  document.querySelectorAll(MON_CBS).forEach(cb => {
    const id = +cb.dataset.id; if (!id) return;
    cb.checked = !!on;
    on ? selMon.add(id) : selMon.delete(id);
    cb.closest("tr")?.classList.toggle("is-selected", !!on);
  });
  updateMonSelBar();
}
function monSelAllToggle() {
  const ids = [...document.querySelectorAll(MON_CBS)].map(cb => +cb.dataset.id).filter(Boolean);
  const allSel = ids.length > 0 && ids.every(id => selMon.has(id));
  monToggleAll(!allSel);
}
function monSelClear() {
  selMon.clear();
  document.querySelectorAll(MON_CBS).forEach(cb => {
    cb.checked = false;
    cb.closest("tr")?.classList.remove("is-selected");
  });
  updateMonSelBar();
}
function updateMonSelBar() {
  const n = selMon.size;
  const ids = [...document.querySelectorAll(MON_CBS)].map(cb => +cb.dataset.id).filter(Boolean);
  const selectedInView = ids.filter(id => selMon.has(id)).length;
  const allSel = ids.length > 0 && selectedInView === ids.length;
  const countEl = $("mon-selcount"), bar = $("mon-selbar");
  if (countEl) {
    countEl.textContent = (n && selectedInView !== n)
      ? `已选 ${n} 项（当前视图 ${selectedInView} 项）`
      : `已选 ${n} 项`;
  }
  if (bar) bar.style.display = n ? "inline-flex" : "none";
  const barWrap = bar?.closest?.(".wb-bulk-bar");
  if (barWrap) barWrap.hidden = !n;
  const btn = $("mon-selall-btn");
  if (btn) { btn.textContent = allSel ? "取消全选" : "全选"; btn.disabled = ids.length === 0; }
  const sa = $("mon-selall");
  if (sa) { sa.checked = allSel; sa.indeterminate = selectedInView > 0 && !allSel; sa.disabled = ids.length === 0; }
}
async function monBatchToggle(enabled) {
  if (!selMon.size) return;
  const ids = [...selMon];
  const btn = evtBtn();
  const label = enabled ? "启用" : "暂停";
  await withBusy(btn, `${label}中`, async () => {
    try {
      const r = await api("/api/monitors/batch-update", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids, enabled: Boolean(enabled) }),
      });
      const updated = Number(r.updated || 0);
      const skipped = Number(r.skipped || 0);
      const firstErr = skipped && r.errors?.[0]?.error ? `（${r.errors[0].error}）` : "";
      toast(`已批量${label} ${updated} 个主页监控` + (skipped ? `，跳过 ${skipped} 个${firstErr}` : ""), skipped && !updated ? "err" : "ok", skipped ? 6000 : 3500);
      await refreshMonitors();
    } catch (e) { toast(`批量${label}失败:` + e.message, "err"); }
  });
}
async function monBatchReplaceAccount() {
  if (!selMon.size) return;
  if (PLATFORM === "shipinhao") {
    toast("视频号主页监控走本机微信通道，无需切换网页账号", "info");
    return;
  }
  const ids = [...selMon];
  const required = MONITOR_ACCOUNT_REQUIRED.includes(PLATFORM);
  const list = monitorAccounts(PLATFORM);
  if (required && !list.length) {
    toast(`当前平台暂无可用的${PF_NAME[PLATFORM] || ""}账号，请先在「账号矩阵」中登录`, "err");
    return;
  }
  const placeholder = required
    ? `请选择新的${PF_NAME[PLATFORM] || ""}账号`
    : "解绑账号（改为匿名抓取）";
  const value = await new Promise(res => {
    _uiResolve = res; _uiCancelVal = null;
    _uiGetVal = () => {
      const raw = $("bm-account")?.value || "";
      if (!raw) {
        if (required) uiEditorError("请先选择一个可用账号", "bm-account");
        return { clear_account: true };
      }
      return { account_id: +raw };
    };
    $("ui-body").innerHTML = `
      <div>
        <label class="field" for="bm-account">为选中的 ${ids.length} 个主页作品监控更换抓取账号</label>
        <select id="bm-account">${accOptions(list, placeholder, { preferCrawler: true })}</select>
        <p class="field-help" style="margin-top:8px">更换后将按新账号执行后续轮询，已采作品与本地素材保持不变；若目标账号下已存在同一主页监控将自动跳过。</p>
      </div>`;
    if (required && list.length) {
      const preferred = list.find(a => String(a.account_role || "hybrid").toLowerCase() !== "publish") || list[0];
      $("bm-account").value = String(preferred.id);
    }
    enhanceSelect($("bm-account"));
    _uiOpen("批量更换抓取账号", `将同时修改选中的 ${ids.length} 条主页作品监控的绑定账号。`, {
      okText: "确认换号", icon: "i-user",
      submit: payload => api("/api/monitors/batch-update", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids, ...payload }),
      }),
    });
  });
  if (value === null) return;
  const updated = Number(value.updated || 0);
  const skipped = Number(value.skipped || 0);
  const firstErr = skipped && value.errors?.[0]?.error ? `（${value.errors[0].error}）` : "";
  toast(`已为 ${updated} 个主页监控更换账号` + (skipped ? `，跳过 ${skipped} 个${firstErr}` : ""), skipped && !updated ? "err" : "ok", skipped ? 6000 : 3500);
  await refreshMonitors();
}
async function monBatchDelete() {
  if (!selMon.size) return;
  const ids = [...selMon];
  const btn = evtBtn();
  if (!await uiConfirm({
    title: "批量删除主页作品监控",
    message: `确认删除选中的 ${ids.length} 个主页作品监控任务吗？已抓取的作品记录与本地文件会保留。`,
    okText: "删除",
    danger: true,
  })) return;
  await withBusy(btn, "删除中", async () => {
    try {
      const r = await api("/api/monitors/batch-delete", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids }),
      });
      toast(`已删除 ${r.deleted || 0} 个主页作品监控`, "ok");
      selMon.clear();
      await refreshMonitors();
      refreshContents();
    } catch (e) { toast("批量删除失败:" + e.message, "err"); }
  });
}
function _monitorAccountState(t) {
  const acc = t.account_id ? ACCOUNTS.find(a => a.id === t.account_id) : null;
  const accRequired = MONITOR_ACCOUNT_REQUIRED.includes(t.platform);
  const status = t.account_id
    ? (t.account_status || (acc ? acc.status : "missing"))
    : "";
  const nickname = (acc && acc.nickname) || t.account_nickname || "";
  const invalid = Boolean(t.account_id && status && status !== "active");
  const missingRequired = !t.account_id && accRequired;
  const blocked = (t.target_kind || "creator") === "creator" && (invalid || missingRequired);
  return { acc, accRequired, status, nickname, invalid, missingRequired, blocked };
}
function monRow(t) {
  const isLegacyKeyword = (t.target_kind || "creator") !== "creator";
  const plainLabel = isLegacyKeyword
    ? `#${t.keyword || ""}` : (t.nickname || (t.sec_uid || "").slice(0, 12));
  const label = isLegacyKeyword
    ? `<span class="ic-text">${ic("i-hash")}${esc(t.keyword)}</span> <span class="pill q bare" title="关键词监控已下线，仅保留历史记录查看与删除；按词搜索请使用关键词采集">历史关键词(已下线)</span>`
    : esc(t.nickname || (t.sec_uid || "").slice(0, 12));
  const { acc, accRequired, status: accStatus, nickname: accName, invalid: accInvalid, missingRequired: accMissingRequired, blocked: accBlocked } = _monitorAccountState(t);
  const invalidReason = accStatus === "missing" ? "账号已删除" : "登录失效";
  const accTag = t.platform === "shipinhao"
    ? (t.account_id && accInvalid
      ? `<div class="ic-text" style="font-size:11.5px;margin-top:2px;color:var(--danger)" title="附带账号登录态已失效或已删除，自动采集已拦截，请重新登录或编辑解绑/更换账号">${ic("i-info")}通道：本机微信客户端（附账号:${esc(accName || "#" + t.account_id)} · ${invalidReason}）</div>`
      : `<div class="mut" style="font-size:11.5px;margin-top:2px">${acc || accName ? `通道：本机微信客户端（附账号:${esc(accName)}）` : "通道：本机微信客户端"}</div>`)
    : t.account_id && accInvalid
    ? `<div class="ic-text" style="font-size:11.5px;margin-top:2px;color:var(--danger)" title="绑定账号登录态已失效或已删除，自动采集已拦截，请先重新登录或在「编辑」中更换账号">${ic("i-info")}账号:${esc(accName || "#" + t.account_id)} · ${invalidReason}</div>`
    : acc || accName
    ? `<div class="mut" style="font-size:11.5px;margin-top:2px">账号:${esc(accName)}</div>`
    : accRequired
    ? `<div class="ic-text" style="font-size:11.5px;margin-top:2px;color:var(--danger)">${ic("i-info")}未绑定账号</div>`
    : `<div class="mut" style="font-size:11.5px;margin-top:2px">匿名抓取（未绑号）</div>`;
  const downloadLabel = t.download_enabled === false ? "仅记录"
    : ({ all: "全部下载", video: "仅视频", images: "仅图集" }[t.media_filter] || "全部下载");
  const showQualityPill = QUALITY_PLATFORMS.includes(t.platform) && t.download_enabled !== false && t.media_filter !== "images";
  const selected = selMon.has(t.id);
  const statusPill = isLegacyKeyword
    ? `<span class="pill paused">已下线</span>`
    : (t.enabled && accBlocked)
    ? `<span class="pill invalid" title="绑定账号登录态已失效或未绑定，已暂停自动采集，请先重新登录或在「编辑」中更换账号">${accMissingRequired ? "未绑账号" : (accStatus === "missing" ? "账号已删" : "账号失效")}</span>`
    : t.enabled
    ? `<span class="pill active">监控中</span>`
    : `<span class="pill paused">已暂停</span>`;
  const liveScan = window.CreatorHubProgress?.getTask?.("monitor_scan:" + t.id);
  const scanRunning = _WATCHED_MONITOR_SCANS.has("monitor_scan:" + t.id)
    || Boolean(liveScan && ["queued", "running"].includes(liveScan.status));
  return `<tr${selected ? ' class="is-selected"' : ""}>
    <td class="task-check-cell"><label class="task-selection" title="选择此主页作品监控"><input type="checkbox" data-id="${t.id}" aria-label="选择主页作品监控 ${esc(plainLabel)}" onchange="monToggleOne(${t.id}, this.checked)"${selected ? " checked" : ""}></label></td>
    <td><div class="user-cell">${t.avatar ? `<img class="avatar" src="${esc(safeMediaUrl(t.avatar))}" alt="" referrerpolicy="no-referrer">` : `<span class="wb-avatar-fallback" style="width:30px;height:30px;flex:0 0 30px;font-size:13px;border-radius:50%" aria-hidden="true">${esc((plainLabel || "监").replace(/^#/, "").slice(0, 1))}</span>`}<div><span title="${esc(plainLabel)}">${label}</span>${t.alias ? `<div class="alias-line" title="${esc(t.alias)}">${esc(t.alias)}</div>` : ""}${accTag}${monitorNotifyRowBadge(t)}</div></div></td>
    <td>${metaChips(t)}</td>
    <td class="num"><button type="button" class="ghost sm monitor-record-link" data-monitor-records="${t.id}" onclick="showMonitorRecords(${t.id})">查看记录 <span>${t.content_count || 0}</span></button>
      ${t.content_count ? `<button type="button" class="ghost sm" onclick="openMediaLibrary('monitor',null,${t.id})" title="查看该监控的本地素材">任务素材</button>` : ""}</td>
    <td class="num">${monitorIntervalText(t.interval_seconds)}</td>
    <td class="wrap" style="max-width:240px">
      <div style="display:flex;gap:4px;flex-wrap:wrap;align-items:center"><span class="pill q bare">${downloadLabel}</span>${showQualityPill ? `<span class="pill q bare">${QMAP[t.video_quality] || "默认画质"}</span>` : ""}${monitorStrategySummary(t)}</div>
      ${t.download_dir ? `<div class="mut" title="${esc(t.download_dir)}" style="font-size:11px;margin-top:3px;max-width:210px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">目录：${esc(t.download_dir)}</div>` : ""}</td>
    <td class="mut">${t.last_scan_at ? new Date(t.last_scan_at + "Z").toLocaleString() : "—"}${t.last_error ? ` <span class="warn-ic" title="${esc(t.last_error)}">${ic("i-info")}</span>` : ""}${isLegacyKeyword || accBlocked ? "" : autoRunHint(t.next_auto_run_at)}</td>
    <td>${statusPill}</td>
    <td class="acttd">
      ${isLegacyKeyword ? "" : `<button class="ghost sm"${scanRunning ? " disabled" : ""} onclick="runNow(${t.id})">${scanRunning ? '<span class="spin"></span>后台抓取中' : "立即抓取"}</button>
      <button class="ghost sm" onclick="editMonitor(${t.id})">编辑</button>
      <button class="ghost sm" onclick="toggleMon(${t.id})">${t.enabled ? "暂停" : "启用"}</button>`}
      <button class="ghost sm danger" onclick="delMon(${t.id})">${ic("i-trash")}删除</button>
    </td></tr>`;
}
function renderMonitorRows() {
  const groupName = $("mon-group") ? $("mon-group").value : "";
  const tag = $("mon-tag") ? $("mon-tag").value : "";
  const status = $("mon-status") ? $("mon-status").value : "";
  const query = (($("mon-search") && $("mon-search").value) || "").trim().toLocaleLowerCase();
  const rows = MONITORS.filter(t => {
    if (!matchesMeta(t, groupName, tag)) return false;
    if (status === "enabled" && !t.enabled) return false;
    if (status === "paused" && t.enabled) return false;
    if (status === "error" && !t.last_error) return false;
    if (!query) return true;
    return [monitorBaseName(t), t.alias, t.group_name, ...itemTags(t)]
      .join(" ").toLocaleLowerCase().includes(query);
  });
  const subEl = $("mon-list-sub");
  if (subEl) {
    const creatorTargets = MONITORS.filter(t => (t.target_kind || "creator") === "creator");
    let runningCount = 0;
    let blockedEnabledCount = 0;
    for (const t of creatorTargets) {
      if (!t.enabled) continue;
      if (_monitorAccountState(t).blocked) blockedEnabledCount += 1;
      else runningCount += 1;
    }
    if (runningCount && blockedEnabledCount) subEl.textContent = `${runningCount} 运行中 · ${blockedEnabledCount} 账号失效`;
    else if (runningCount) subEl.textContent = `${runningCount} 运行中`;
    else if (blockedEnabledCount) subEl.textContent = `${blockedEnabledCount} 账号失效已拦截`;
    else subEl.textContent = creatorTargets.length ? "已暂停" : "";
  }
  if ($("mon-filter-count")) $("mon-filter-count").textContent = `显示 ${rows.length} / ${MONITORS.length}`;
  $("mon-table").innerHTML = rows.map(monRow).join("")
    || empty(9, "没有匹配的监控", "i-target", MONITORS.length ? "调整分组、标签或搜索条件" : "添加目标后，在这里查看采集进度。", MONITORS.length ? "" : "monitors");
  updateMonSelBar();
}
async function refreshMonitors() {
  if (typeof initInlineMonitorNotifyEditors === "function") initInlineMonitorNotifyEditors();
  const isCurrent = beginViewRequest("monitors");
  let ts;
  try { ts = await api("/api/monitors?platform=" + PLATFORM); }
  catch (e) {
    if (isCurrent() && !MONITORS.length) $("mon-table").innerHTML = empty(9, "监控暂未加载", "i-info", "请检查连接并重新加载。");
    return;
  }
  if (!isCurrent()) return;
  MONITORS = ts; pruneSel(selMon, ts.map(t => t.id)); populateMonitorFacets(); populateContentSrc();
  $("stat-mon").textContent = ts.filter(t => t.enabled).length;
  if ($("tb-mon")) $("tb-mon").textContent = ts.length;
  renderMonitorRows();
}
const _WATCHED_MONITOR_SCANS = new Set();
const _WATCHED_CONTENT_DOWNLOADS = new Set();
function renderInlineDownloadProgHtml(recordId, downloadStatus = "", liveTask = null) {
  const prog = window.CreatorHubProgress;
  const task = liveTask || prog?.getTask?.("download:content:" + recordId);
  const active = task && ["queued", "running"].includes(task.status);
  if (!active && downloadStatus !== "downloading") return "";
  const det = !!(task && task.determinate && task.percent !== null && task.percent !== undefined && Number.isFinite(Number(task.percent)));
  const pct = det ? Math.max(0, Math.min(100, Math.round(Number(task.percent)))) : null;
  const bar = prog?.renderProgressBar
    ? prog.renderProgressBar({ determinate: det, percent: pct, tone: "info", label: "媒体下载进度", compact: true })
    : `<div class="progress-track is-compact${det ? "" : " is-indeterminate"}"><div class="progress-fill" style="${det ? `width:${pct}%` : ""}"></div></div>`;
  const parts = [];
  if (task?.phase_label) parts.push(task.phase_label);
  if (det) parts.push(`${pct}%`);
  if (task && task.unit === "bytes" && Number(task.total) > 0) {
    parts.push(`${prog?.fmtBytes?.(task.current) || ""} / ${prog?.fmtBytes?.(task.total) || ""}`);
  } else if (task && task.unit === "bytes" && Number(task.current) > 0) {
    parts.push(prog?.fmtBytes?.(task.current) || "");
  }
  const spd = task?.speed_bps ? (prog?.fmtSpeed?.(task.speed_bps) || "") : "";
  if (spd) parts.push(spd);
  const eta = task?.eta_seconds ? (prog?.fmtEta?.(task.eta_seconds) || "") : "";
  if (eta) parts.push(eta);
  return `<div class="dl-inline-prog">${bar}<div class="dl-inline-prog-meta progress-num">${esc(parts.join(" · ") || "正在下载…")}</div></div>`;
}
let _CONTENT_DL_REFRESH_TIMER = null;
let _LAST_LIVE_CONTENT_REFRESH_AT = 0;
const _SCAN_DL_REFRESHED = new Set();
const _SCAN_LIVE_COUNT = new Map();
function scheduleLiveContentsRefresh(minGapMs = 1100) {
  if (typeof CURRENT_TAB === "undefined" || CURRENT_TAB !== "monitors") return;
  const now = Date.now();
  const elapsed = now - _LAST_LIVE_CONTENT_REFRESH_AT;
  if (elapsed >= minGapMs && !_CONTENT_DL_REFRESH_TIMER) {
    _LAST_LIVE_CONTENT_REFRESH_AT = now;
    refreshContents(false);
    return;
  }
  if (_CONTENT_DL_REFRESH_TIMER) return;
  const wait = Math.max(250, minGapMs - Math.max(0, elapsed));
  _CONTENT_DL_REFRESH_TIMER = setTimeout(() => {
    _CONTENT_DL_REFRESH_TIMER = null;
    if (typeof CURRENT_TAB !== "undefined" && CURRENT_TAB === "monitors") {
      _LAST_LIVE_CONTENT_REFRESH_AT = Date.now();
      refreshContents(false);
    }
  }, wait);
}
function effectiveContentDlStatus(recordId, dbStatus) {
  const live = window.CreatorHubProgress?.getTask?.("download:content:" + recordId);
  if (live) {
    if (live.status === "running") return "downloading";
    if (live.status === "queued" && (!dbStatus || dbStatus === "pending" || dbStatus === "skipped" || dbStatus === "failed")) return "pending";
  }
  return dbStatus || "pending";
}
function syncInlineDownloadPill(recId, taskStatus) {
  const nextStatus = taskStatus === "running"
    ? "downloading"
    : taskStatus === "queued"
      ? "pending"
      : taskStatus === "completed"
        ? "done"
        : taskStatus === "failed"
          ? "failed"
          : "";
  if (!nextStatus) return;
  document.querySelectorAll(`[data-dl-pill="${recId}"]`).forEach(pill => {
    pill.className = `pill ${nextStatus}`;
    pill.textContent = contentStatusLabel(nextStatus);
  });
}
window.addEventListener("creatorhub:progress:update", e => {
  const task = e?.detail?.task;
  if (!task) return;
  if (task.category === "monitor_scan") {
    if (
      task.status === "running"
      && typeof CURRENT_TAB !== "undefined"
      && CURRENT_TAB === "monitors"
    ) {
      const taskPf = String(task.platform || "");
      const taskTid = String(task.extra?.target_id || String(task.task_key || "").split(":")[1] || "");
      const matchesView = (!taskPf || taskPf === PLATFORM) && (!CONTENT_SRC || !taskTid || String(CONTENT_SRC) === taskTid);
      if (matchesView) {
        const stamp = `${task.task_key}:${task.started_at || ""}`;
        const liveCount = Number(task.metrics?.saved || 0) + Number(task.metrics?.updated || 0);
        const prevCount = _SCAN_LIVE_COUNT.get(stamp) || 0;
        if (liveCount > prevCount) {
          _SCAN_LIVE_COUNT.set(stamp, liveCount);
          scheduleLiveContentsRefresh(1100);
        } else if (task.phase === "downloading" && !_SCAN_DL_REFRESHED.has(stamp)) {
          _SCAN_DL_REFRESHED.add(stamp);
          scheduleLiveContentsRefresh(350);
        }
      }
    }
    if (_WATCHED_MONITOR_SCANS.has(task.task_key) && ["completed", "failed", "canceled", "skipped"].includes(task.status)) {
      _WATCHED_MONITOR_SCANS.delete(task.task_key);
      const r = task.extra?.result;
      const tid = Number(task.extra?.target_id || 0);
      if (task.status === "failed") {
        toast("抓取未成功:" + (task.error || task.phase_label || "未知错误"), "err", 10000);
      } else if (task.status === "skipped") {
        toast(r?.reason || task.phase_label || "本轮已跳过，请查看监控状态", "info", 6000);
      } else if (r) {
        if (r.skipped) toast(r.reason || "本轮已跳过，请查看监控状态", "info", 6000);
        else if (r.partial) toast(`部分完成：已获取 ${r.captured ?? r.new} 条作品，${r.failed || 0} 条详情失败。${r.error || ""}`, "info", 10000);
        else if (r.error) toast("抓取未成功:" + r.error, "err", 10000);
        else if (r.refreshed) toast(`抓取完成，新增 ${r.new} 条记录；已刷新 ${r.refreshed} 条失败记录的访问参数，可在作品记录中手动重试。`, "info", 10000);
        else if ((r.scanned ?? 0) === 0 && (r.new ?? 0) === 0 && !r.filtered && (r.backfill_count === 0 || monitorById(tid)?.initial_backfill_count === 0)) {
          toast("未抓取到作品：当前「首次历史回填」为“不回填历史(0 条)”，仅监控新建之后的新发布；可在「编辑」中改为“最近 5 条”后重抓。", "info", 8000);
        }
        else toast(`抓取完成,检查 ${r.scanned ?? r.new} 条，筛除 ${r.filtered || 0} 条，新增 ${r.new} 条`, "ok");
      }
    }
    if (typeof CURRENT_TAB !== "undefined" && CURRENT_TAB === "monitors" && MONITORS.length) {
      renderMonitorRows();
    }
    return;
  }
  if (task.category === "monitor_download") {
    const recId = Number(task.extra?.record_id || String(task.task_key || "").split(":")[2] || 0);
    if (_WATCHED_CONTENT_DOWNLOADS.has(task.task_key) && ["completed", "failed", "canceled"].includes(task.status)) {
      _WATCHED_CONTENT_DOWNLOADS.delete(task.task_key);
      if (task.status === "completed") toast("作品下载完成 ✓", "ok");
      else if (task.status === "failed") toast("下载失败:" + (task.error || "下载未完成"), "err", 7000);
    }
    if (typeof CURRENT_TAB !== "undefined" && CURRENT_TAB === "monitors" && recId) {
      syncInlineDownloadPill(recId, task.status);
      document.querySelectorAll(`[data-dl-prog="${recId}"]`).forEach(slot => {
        slot.innerHTML = renderInlineDownloadProgHtml(recId, ["queued", "running"].includes(task.status) ? "downloading" : "", task);
      });
      if (["completed", "failed", "canceled"].includes(task.status)) {
        scheduleLiveContentsRefresh(450);
      }
    }
  }
});
async function runNow(id) {
  const btn = evtBtn();
  const restore = btnLoading(btn, "提交中");
  try {
    const r = await api("/api/monitors/" + id + "/run-now?async_mode=true", { method: "POST", quiet: true });
    if (r.async && r.queued) {
      if (r.task_key) _WATCHED_MONITOR_SCANS.add(r.task_key);
      renderMonitorRows();
      toast(r.already_running ? "该监控正在后台抓取中，可在右上角「活动中心」查看进度" : "已开始后台抓取，可在右上角「活动中心」查看实时进度", "info", 4500);
      return;
    }
    if (r.skipped) toast(r.reason || "本轮已跳过，请查看监控状态", "info", 6000);
    else if (r.partial) toast(`部分完成：已获取 ${r.captured ?? r.new} 条作品，${r.failed || 0} 条详情失败。${r.error || ""}`, "info", 10000);
    else if (r.error) toast("抓取未成功:" + r.error, "err", 10000);
    else if (r.refreshed) toast(`抓取完成，新增 ${r.new} 条记录；已刷新 ${r.refreshed} 条失败记录的访问参数，可在作品记录中手动重试。`, "info", 10000);
    else if ((r.scanned ?? 0) === 0 && (r.new ?? 0) === 0 && !r.filtered && (r.backfill_count === 0 || monitorById(id)?.initial_backfill_count === 0)) {
      toast("未抓取到作品：当前「首次历史回填」为“不回填历史(0 条)”，仅监控新建之后的新发布；可在「编辑」中改为“最近 5 条”后重抓。", "info", 8000);
    }
    else toast(`抓取完成,检查 ${r.scanned ?? r.new} 条，筛除 ${r.filtered || 0} 条，新增 ${r.new} 条`, "ok");
    refreshMonitors(); refreshContents();
  } catch (e) {
    toast("抓取失败:" + e.message, "err");
  } finally {
    restore();
  }
}
async function toggleMon(id) { try { await api("/api/monitors/" + id + "/toggle", { method: "POST" }); refreshMonitors(); } catch (e) { toast("操作失败:" + e.message, "err"); } }
async function delMon(id) { if (await uiConfirm({ title: "删除监控", message: "删除该监控?", okText: "删除", danger: true })) { try { await api("/api/monitors/" + id, { method: "DELETE" }); selMon.delete(id); toast("监控已删除", "ok"); refreshMonitors(); } catch (e) { toast("删除失败:" + e.message, "err"); } } }

// ─── 内容 ───
function fmtTime(unix) { return unix ? new Date(unix * 1000).toLocaleString() : "—"; }
function fmtDur(sec) { if (!sec) return ""; const m = Math.floor(sec / 60), s = sec % 60; return `${m}:${String(s).padStart(2, "0")}`; }
function fmtNum(n) { return n >= 10000 ? (n / 10000).toFixed(1) + "w" : (n || 0); }
function contentTimeCell(unix) {
  if (!unix) return `<span class="mut">—</span>`;
  const date = new Date(unix * 1000);
  const day = date.toLocaleDateString("zh-CN", { year: "numeric", month: "2-digit", day: "2-digit" });
  const time = date.toLocaleTimeString("zh-CN", { hour12: false });
  return `<div class="content-time"><span>${esc(day)}</span><span>${esc(time)}</span></div>`;
}
function contentStatusLabel(status) {
  return ({ pending: "等待中", downloading: "下载中", done: "已下载", failed: "失败", skipped: "仅记录" })[status] || status || "未知";
}

function contentPathMeta(r) {
  const raw = String(r.local_path || "").trim();
  if (!raw) return null;
  const splitAt = Math.max(raw.lastIndexOf("\\"), raw.lastIndexOf("/"));
  const parent = splitAt >= 0 ? raw.slice(0, splitAt) : "";
  let leaf = splitAt >= 0 ? raw.slice(splitAt + 1) : raw;
  const prefix = String(r.aweme_id || "") + "_";
  if (r.aweme_id && leaf.startsWith(prefix)) leaf = leaf.slice(prefix.length);
  const dot = leaf.lastIndexOf(".");
  const hasExt = dot > 0 && leaf.length - dot <= 10;
  const name = hasExt ? leaf.slice(0, dot) : leaf;
  const ext = hasExt ? leaf.slice(dot + 1).toUpperCase() : "";
  const dirs = parent.split(/[\\/]+/).filter(Boolean);
  return { name: name || leaf, ext, dir: dirs.slice(-2).join("\\") };
}
function contentPathCell(r) {
  const p = contentPathMeta(r);
  if (!p) return "";
  const rawPath = String(r.local_path || "").trim();
  return `<div class="local-path" title="${esc(rawPath)}">
    <div class="local-path-info">
      <div class="local-path-file"><span class="local-path-name" title="${esc(rawPath)}">${esc(p.name)}</span>${p.ext ? `<span class="local-path-ext">${esc(p.ext)}</span>` : ""}</div>
      <div class="local-path-dir" title="${esc(p.dir || "当前目录")}">${esc(p.dir || "当前目录")}</div>
    </div>
  </div>`;
}
async function revealContentPath(id, btn) {
  const old = btn && btn.innerHTML;
  if (btn) { btn.disabled = true; btn.innerHTML = `<span class="spin"></span>`; }
  try {
    await api(`/api/contents/${id}/reveal`, {
      method: "POST", headers: { "X-CreatorHub-Local-Action": "reveal" },
    });
    toast("已在文件夹中显示", "ok", 1800);
  } catch (e) {
    toast("打开文件夹失败:" + e.message, "err");
  } finally {
    if (btn && btn.isConnected) { btn.disabled = false; btn.innerHTML = old; }
  }
}

// ─── 批量选择 ───
const selContent = new Set(), selComment = new Set();
function pruneSel(set, ids) { const p = new Set(ids); [...set].forEach(id => { if (!p.has(id)) set.delete(id); }); }
const CONTENT_CBS = '#content-table input[type="checkbox"], #content-cards input[type="checkbox"]';
function contentToggleOne(id, on) { on ? selContent.add(id) : selContent.delete(id); updateContentSelBar(); }
function contentToggleAll(on) { document.querySelectorAll(CONTENT_CBS).forEach(cb => { const id = +cb.dataset.id; if (!id) return; cb.checked = on; on ? selContent.add(id) : selContent.delete(id); }); updateContentSelBar(); }
function contentSelAllToggle() {
  const ids = [...document.querySelectorAll(CONTENT_CBS)].map(cb => +cb.dataset.id).filter(Boolean);
  const allSel = ids.length > 0 && ids.every(id => selContent.has(id));
  contentToggleAll(!allSel);
}
function contentSelClear() { selContent.clear(); const sa = $("content-selall"); if (sa) sa.checked = false; refreshContents(); }
function updateContentSelBar() {
  const n = selContent.size;
  $("content-selcount").textContent = "已选 " + n + " 项";
  $("content-selbar").style.display = n ? "inline-flex" : "none";
  const barWrap = $("content-selbar")?.closest?.(".wb-bulk-bar");
  if (barWrap) barWrap.hidden = !n;
  const ids = [...document.querySelectorAll(CONTENT_CBS)].map(cb => +cb.dataset.id).filter(Boolean);
  const allSel = ids.length > 0 && ids.every(id => selContent.has(id));
  const selectedOnPage = ids.filter(id => selContent.has(id)).length;
  $("content-reuse").hidden = selectedOnPage === n && !CONTENTS.some(r => selContent.has(r.id) && r.download_status === "done" && r.local_path?.trim());
  const btn = $("content-selall-btn"); if (btn) btn.textContent = allSel ? "取消全选" : "全选";
  const sa = $("content-selall"); if (sa) { sa.checked = allSel; sa.indeterminate = selectedOnPage > 0 && !allSel; }
}
async function contentBatchDownload() {
  if (!selContent.size) return;
  const ids = [...selContent];
  const btn = evtBtn() || $("content-batch-dl-btn");
  await withBusy(btn, "提交中", async () => {
    try {
      const r = await api("/api/contents/batch-download", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids }),
      });
      const queued = Number(r.queued || 0);
      const skipDone = Number(r.skipped_done || 0);
      const skipRun = Number(r.skipped_running || 0);
      const extras = [];
      if (skipDone) extras.push(`跳过已下载 ${skipDone} 条`);
      if (skipRun) extras.push(`下载中 ${skipRun} 条`);
      if (queued > 0) {
        toast(`已将 ${queued} 条作品加入后台下载队列${extras.length ? `（${extras.join("，")}）` : ""}，可在右上角「活动中心」查看进度`, "ok", 6000);
      } else {
        toast(`所选作品无需重复下载${extras.length ? `（${extras.join("，")}）` : ""}`, "info", 4500);
      }
      selContent.clear();
      refreshContents(false);
    } catch (e) { toast("批量下载失败:" + e.message, "err"); }
  });
}
async function contentBatchDelete() {
  if (!selContent.size) return;
  if (!await uiConfirm({ title: "批量删除作品", message: `删除选中的 ${selContent.size} 条作品及其本地文件?`, okText: "删除", danger: true })) return;
  try { const r = await api("/api/contents/batch-delete", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ids: [...selContent], with_file: true }) }); toast(`已删除 ${r.deleted} 条(清理 ${r.files_removed} 个文件)`, "ok"); selContent.clear(); refreshContents(); }
  catch (e) { toast("批量删除失败:" + e.message, "err"); }
}
const COMMENT_CBS = '#comment-table input[type="checkbox"]';
function commentToggleOne(id, on) { on ? selComment.add(id) : selComment.delete(id); updateCommentSelBar(); }
function commentToggleAll(on) { document.querySelectorAll(COMMENT_CBS).forEach(cb => { const id = +cb.dataset.id; if (!id) return; cb.checked = on; on ? selComment.add(id) : selComment.delete(id); }); updateCommentSelBar(); }
function commentSelAllToggle() {
  const ids = [...document.querySelectorAll(COMMENT_CBS)].map(cb => +cb.dataset.id).filter(Boolean);
  const allSel = ids.length > 0 && ids.every(id => selComment.has(id));
  commentToggleAll(!allSel);
}
function commentSelClear() { selComment.clear(); const sa = $("comment-selall"); if (sa) sa.checked = false; refreshComments(); }
function updateCommentSelBar() {
  const n = selComment.size; const c = $("comment-selcount"), bar = $("comment-selbar");
  if (c) c.textContent = "已选 " + n + " 项";
  if (bar) bar.style.display = n ? "inline-flex" : "none";
  const barWrap = bar?.closest?.(".wb-bulk-bar");
  if (barWrap) barWrap.hidden = !n;
  const ids = [...document.querySelectorAll(COMMENT_CBS)].map(cb => +cb.dataset.id).filter(Boolean);
  const allSel = ids.length > 0 && ids.every(id => selComment.has(id));
  const selectedOnPage = ids.filter(id => selComment.has(id)).length;
  const btn = $("comment-selall-btn"); if (btn) btn.textContent = allSel ? "取消全选" : "全选";
  const sa = $("comment-selall"); if (sa) { sa.checked = allSel; sa.indeterminate = selectedOnPage > 0 && !allSel; }
}
async function commentBatchDelete() {
  if (!selComment.size) return;
  if (!await uiConfirm({ title: "批量删除评论", message: `确认删除选中的 ${selComment.size} 条评论吗？已去重游标会保留，不会重复采集旧评论。`, okText: "删除", danger: true })) return;
  try { const r = await api("/api/comments/batch-delete", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ids: [...selComment] }) }); toast(`已删除 ${r.deleted} 条评论（去重游标已保留）`, "ok"); selComment.clear(); refreshComments(); refreshWatches(); }
  catch (e) { toast("批量删除失败:" + e.message, "err"); }
}

function srcOf(r) {
  return contentSourceMarkup(r);
}
let CONTENT_VIEW_MODE = (() => {
  try { return localStorage.getItem("dym-content-view") || "auto"; } catch (e) { return "auto"; }
})();
function effectiveContentViewMode() {
  if (CONTENT_VIEW_MODE === "cards" || CONTENT_VIEW_MODE === "table") return CONTENT_VIEW_MODE;
  return PLATFORM === "xhs" ? "cards" : "cards";
}
function setContentViewMode(mode) {
  CONTENT_VIEW_MODE = mode === "table" ? "table" : "cards";
  try { localStorage.setItem("dym-content-view", CONTENT_VIEW_MODE); } catch (e) {}
  refreshContents(false);
}
function noteCard(r) {
  const typeIc = r.media_type === "images" ? "i-image" : "i-play";
  const durText = r.duration ? (typeof fmtDur === "function" ? " " + fmtDur(r.duration) : "") : "";
  const typeLabel = (r.media_type === "images" ? "图文" : "视频") + durText;
  const cover = r.cover_url
    ? `<img class="ncard-cover" src="${esc(safeMediaUrl(r.cover_url))}" alt="${esc((r.desc || "作品").slice(0, 20))}" referrerpolicy="no-referrer" loading="lazy" onclick="openPreview(${r.id})">`
    : `<div class="ncard-cover ph" onclick="openPreview(${r.id})">${ic(r.media_type === "images" ? "i-image" : "i-film")}</div>`;
  const hasLocal = Boolean(String(r.local_path || "").trim());
  const canPickRepost = ["douyin", "bilibili", "instagram", "twitter", "facebook", "youtube"].includes(PLATFORM) && r.download_status === "done";
  const effStatus = effectiveContentDlStatus(r.id, r.download_status);
  return `<div class="ncard">
    ${cover}
    <span class="ncard-type">${ic(typeIc)}${esc(typeLabel)}</span>
    <label class="ncard-selection" title="选择这条作品"><input type="checkbox" class="ncard-sel" data-id="${r.id}" aria-label="选择这条作品" onchange="contentToggleOne(${r.id}, this.checked)" ${selContent.has(r.id) ? "checked" : ""}></label>
    <div class="ncard-body">
      <p class="ncard-title" style="cursor:pointer" onclick="openPreview(${r.id})">${esc(r.desc || "(无标题)")}</p>
      ${srcOf(r)}
      <div class="ncard-captured"><span class="content-origin-label">抓取入库</span>${contentCapturedTime(r.captured_at)}</div>
      <div class="ncard-foot">
        <span>${fmtTime(r.create_time)}</span>
        <span class="like">${ic("i-heart")}${fmtNum(r.like_count)} · 💬${fmtNum(r.comment_count)}</span>
      </div>
      <div data-dl-prog="${r.id}">${renderInlineDownloadProgHtml(r.id, effStatus)}</div>
      <div class="ncard-actions">
        <span class="pill ${effStatus}" data-dl-pill="${r.id}" title="${esc(r.error || "")}">${contentStatusLabel(effStatus)}${r.error ? " ⓘ" : ""}</span>
        ${(hasLocal || ((PLATFORM === "twitter" || PLATFORM === "facebook") && r.desc)) ? `<button type="button" class="ghost sm ncard-icon-btn" onclick="openMediaInHubForTranscript('monitor',${r.id})" title="提取文案与AI拆解" aria-label="提取文案">${ic("i-captions")}</button>` : ""}
        ${hasLocal ? `<button type="button" class="ghost sm ncard-icon-btn" onclick="revealContentPath(${r.id},this)" title="打开文件夹" aria-label="打开文件夹">${ic("i-folder")}</button>` : ""}
        ${["failed", "skipped"].includes(r.download_status) ? `<button type="button" class="ghost sm" onclick="retryDl(${r.id})">${r.download_status === "skipped" ? "下载" : "重试"}</button>` : ""}
        ${hasLocal ? `<button type="button" class="ghost sm" onclick="openMediaLibrary('monitor',${r.id})">复用素材</button>` : ""}
        ${canPickRepost ? `<button type="button" class="ghost sm" onclick="pickRepostTarget(${r.id})">转发</button>` : ""}
        ${(PLATFORM === "xhs" && r.download_status === "done") ? `<button type="button" class="ghost sm" onclick="repostDouyin(${r.id})">发抖音</button>` : ""}
        <button type="button" class="ghost sm danger ncard-icon-btn" onclick="delContent(${r.id})" title="删除" aria-label="删除">${ic("i-trash")}</button>
      </div>
    </div>
  </div>`;
}
function renderContentPager(meta) {
  const pager = $("content-pager");
  if (!pager) return;
  const total = Math.max(0, Number(meta && meta.total || 0));
  const pageSize = Math.max(1, Number(meta && meta.page_size || CONTENT_PAGE_SIZE));
  const pages = Math.max(1, Number(meta && meta.pages || Math.ceil(total / pageSize) || 1));
  const page = Math.max(1, Number(meta && meta.page || CONTENT_PAGE));
  CONTENT_TOTAL = total;
  CONTENT_PAGE_SIZE = pageSize;
  CONTENT_PAGE = page;
  if ($("content-page-size")) { $("content-page-size").value = String(pageSize); $("content-page-size")._csSync?.(); }
  if ($("content-page-input")) {
    $("content-page-input").value = String(page);
    $("content-page-input").max = String(pages);
  }
  if ($("content-page-info")) $("content-page-info").textContent =
    "第 " + page + " / " + pages + " 页 · 共 " + fmtNum(total) + " 条";
  if ($("content-first")) $("content-first").disabled = page <= 1;
  if ($("content-prev")) $("content-prev").disabled = page <= 1;
  if ($("content-next")) $("content-next").disabled = page >= pages;
  if ($("content-last")) $("content-last").disabled = page >= pages;
  pager.hidden = total === 0;
}
function contentPageCount() {
  return Math.max(1, Math.ceil(CONTENT_TOTAL / CONTENT_PAGE_SIZE));
}
function goContentPage(page) {
  const pages = contentPageCount();
  const target = page <= 0 ? pages : Math.min(pages, Math.max(1, Math.round(Number(page) || 1)));
  if (target === CONTENT_PAGE) return;
  CONTENT_PAGE = target;
  refreshContents();
}
function changeContentPage(delta) { goContentPage(CONTENT_PAGE + Number(delta || 0)); }
function jumpContentPage() {
  const input = $("content-page-input");
  const value = input ? Number(input.value) : 1;
  if (!Number.isFinite(value) || value < 1) {
    if (input) { input.value = String(CONTENT_PAGE); input.focus(); }
    return;
  }
  goContentPage(value);
}
function handleContentPageInput(event) {
  if (event && event.key === "Enter") { event.preventDefault(); jumpContentPage(); }
}
function setContentPageSize() {
  const value = +(($('content-page-size') && $('content-page-size').value) || 10);
  CONTENT_PAGE_SIZE = [10, 20, 50, 100, 200].includes(value) ? value : 10;
  CONTENT_PAGE = 1;
  refreshContents();
}
async function refreshContents(resetPage = false) {
  const isCurrent = beginViewRequest("contents");
  const scope = PLATFORM + ":" + CONTENT_SRC;
  const clearResults = resetPage || scope !== CONTENT_RENDER_SCOPE;
  CONTENT_RENDER_SCOPE = scope;
  if (clearResults) {
    CONTENT_PAGE = 1;
    CONTENTS = []; selContent.clear();
    $("content-cards").innerHTML = `<div class="empty" role="status">正在读取当前任务的记录…</div>`;
    $("content-table").innerHTML = empty(8, "正在读取当前任务的记录…", "i-clock");
    renderContentPager({total:0, page:1, page_size:CONTENT_PAGE_SIZE});
    if ($("content-filter-count")) $("content-filter-count").textContent = "正在读取…";
    updateContentSelBar();
  }
  let captureBounds;
  const dateHint = $("content-capture-help");
  try { captureBounds = contentCaptureBounds(); }
  catch (e) {
    if (dateHint) { dateHint.textContent = e.message; dateHint.dataset.error = "true"; }
    ["content-captured-from", "content-captured-to"].forEach(id => $(id)?.setAttribute("aria-invalid", "true"));
    if (clearResults) {
      $("content-cards").innerHTML = `<div class="empty" role="status">${esc(e.message)}</div>`;
      $("content-table").innerHTML = empty(8, e.message, "i-info");
      if ($("content-filter-count")) $("content-filter-count").textContent = "请检查日期范围";
    }
    toast(e.message, "err"); return;
  }
  if (dateHint) {
    dateHint.textContent = "按当前设备时区筛选，包含结束当天；抓取时间为首次入库时间。";
    delete dateHint.dataset.error;
  }
  ["content-captured-from", "content-captured-to"].forEach(id => $(id)?.removeAttribute("aria-invalid"));
  const params = new URLSearchParams({
    platform: PLATFORM, page: String(CONTENT_PAGE),
    page_size: String(CONTENT_PAGE_SIZE), paginate: "true",
  });
  if (CONTENT_SRC) params.set("target_id", CONTENT_SRC);
  if (CONTENT_GROUP) params.set("group_name", CONTENT_GROUP);
  if (CONTENT_TAG) params.set("tag", CONTENT_TAG);
  for (const [key, value] of Object.entries(captureBounds)) params.set(key, value);
  const query = (($('content-search') && $('content-search').value) || "").trim();
  const mediaType = ($('content-type') && $('content-type').value) || "";
  const status = ($('content-status') && $('content-status').value) || "";
  const minLikes = +(($('content-min-likes') && $('content-min-likes').value) || 0);
  const minComments = +(($('content-min-comments') && $('content-min-comments').value) || 0);
  if (query) params.set("q", query);
  if (mediaType) params.set("media_type", mediaType);
  if (status) params.set("download_status", status);
  if (Number.isFinite(minLikes) && minLikes > 0) params.set("min_like_count", String(Math.floor(minLikes)));
  if (Number.isFinite(minComments) && minComments > 0) params.set("min_comment_count", String(Math.floor(minComments)));
  params.set("sort", ($('content-sort') && $('content-sort').value) || "captured_desc");
  let payload;
  try { payload = await api("/api/contents?" + params.toString()); }
  catch (e) {
    if (isCurrent()) {
      if (clearResults) {
        $("content-cards").innerHTML = `<div class="empty" role="status">记录加载失败，请重新加载。</div>`;
        $("content-table").innerHTML = empty(8, "记录加载失败，请重新加载", "i-info");
        if ($("content-filter-count")) $("content-filter-count").textContent = "加载失败";
      }
      toast("记录加载失败：" + e.message, "err");
    }
    return;
  }
  if (!isCurrent()) return;
  const meta = Array.isArray(payload)
    ? { items: payload, total: payload.length, page: 1, page_size: CONTENT_PAGE_SIZE,
        pages: Math.max(1, Math.ceil(payload.length / CONTENT_PAGE_SIZE)) }
    : (payload || {});
  const pages = Math.max(1, Number(meta.pages || 1));
  if (CONTENT_PAGE > pages) { CONTENT_PAGE = pages; return refreshContents(); }
  const rows = Array.isArray(meta.items) ? meta.items : [];
  rows.forEach(row => {
    if (row.source && row.source.platform === PLATFORM && String(row.source.id) === String(row.target_id))
      CONTENT_SOURCE_CACHE.set(String(row.target_id), row.source);
  });
  if (meta.source && meta.source.platform === PLATFORM && String(meta.source.id) === CONTENT_SRC)
    CONTENT_SOURCE_CACHE.set(CONTENT_SRC, meta.source);
  populateContentSrc();
  CONTENTS = rows;
  if ($("content-filter-count")) $("content-filter-count").textContent =
    `显示 ${rows.length} / ${Number(meta.total || rows.length)}`;
  const xhs = PLATFORM === "xhs";
  const useCards = effectiveContentViewMode() === "cards";
  $("content-title").textContent = xhs ? "笔记记录" : "作品记录";
  if ($("content-view-cards")) $("content-view-cards").classList.toggle("active", useCards);
  if ($("content-view-table")) $("content-view-table").classList.toggle("active", !useCards);
  $("content-table-wrap").style.display = useCards ? "none" : "";
  $("content-cards").style.display = useCards ? "" : "none";
  if (useCards) {
    setHtmlIfChanged($("content-cards"), rows.map(noteCard).join("")
      || `<div class="empty" style="columns:1">${ic("i-image")}<div class="empty-t">暂无作品记录</div></div>`);
    updateContentSelBar(); renderContentPager(meta);
    return;
  }
  const tableHtml = rows.map(r => {
    const description = esc(r.desc || "（未填写作品文案）");
    const durText = r.duration ? (typeof fmtDur === "function" ? fmtDur(r.duration) : String(r.duration)) : "";
    const durBadge = durText ? `<span class="thumb-dur">${esc(durText)}</span>` : "";
    const specSub = [r.quality, durText].filter(Boolean).join(" · ");
    const hasLocal = Boolean(String(r.local_path || "").trim());
    const effStatus = effectiveContentDlStatus(r.id, r.download_status);
    return `<tr>
      <td class="content-check-cell"><label class="content-selection" title="选择这条作品"><input type="checkbox" data-id="${r.id}" aria-label="选择这条作品" onchange="contentToggleOne(${r.id}, this.checked)" ${selContent.has(r.id) ? "checked" : ""}></label></td>
      <td class="content-cover-cell"><span class="content-cover-box" onclick="openPreview(${r.id})" title="点击站内预览">${r.cover_url ? `<img class="thumb" src="${esc(safeMediaUrl(r.cover_url))}" alt="封面" loading="lazy" referrerpolicy="no-referrer">` : `<span class="content-cover-empty">${ic(r.media_type === "images" ? "i-image" : "i-film")}</span>`}${durBadge}</span></td>
      <td class="content-desc-cell">
        <div class="content-desc-text clickable" title="${description}" onclick="openPreview(${r.id})">${description}</div>
        ${contentSourceMarkup(r)}
      </td>
      <td class="content-type-cell"><span class="content-kind">${((PLATFORM === "twitter" || PLATFORM === "facebook") && r.media_type === "images" && !r.cover_url && !hasLocal && !r.quality) ? "纯文本" : (r.media_type === "images" ? "图集" : "视频")}</span>${specSub ? `<span class="content-quality">${esc(specSub)}</span>` : ""}</td>
      <td class="content-record-time"><span class="content-origin-label">抓取入库</span>${contentCapturedTime(r.captured_at)}<div class="content-published-time">发布 · ${fmtTime(r.create_time)}</div></td>
      <td class="content-metrics num"><span class="metric like">${ic("i-heart")}${fmtNum(r.like_count)}</span><span class="metric">${ic("i-msg")}${fmtNum(r.comment_count)}</span></td>
      <td class="content-status-cell">
        <div class="content-status-row"><span class="pill ${effStatus}" data-dl-pill="${r.id}">${contentStatusLabel(effStatus)}</span>${r.error ? `<span class="warn-ic" data-tip="${esc(r.error)}" title="${esc(r.error)}">${ic("i-info")}</span>` : ""}</div>
        <div data-dl-prog="${r.id}">${renderInlineDownloadProgHtml(r.id, effStatus)}</div>
        ${contentPathCell(r)}
      </td>
      <td class="content-action-cell acttd">
        <div class="content-action-buttons">
          <button type="button" class="ghost sm content-icon-btn" onclick="openPreview(${r.id})" data-tip="站内预览" title="站内预览" aria-label="预览作品">${ic("i-eye")}</button>
          ${hasLocal ? `<button type="button" class="ghost sm content-icon-btn" onclick="openMediaLibrary('monitor',${r.id})" title="复用素材" aria-label="复用素材">${ic("i-library")}</button>` : ""}
          ${(hasLocal || ((PLATFORM === "twitter" || PLATFORM === "facebook") && r.desc)) ? `<button type="button" class="ghost sm content-icon-btn" onclick="openMediaInHubForTranscript('monitor',${r.id})" data-tip="提取文案与AI拆解" title="提取文案与AI拆解" aria-label="提取文案">${ic("i-captions")}</button>` : ""}
          ${hasLocal ? `<button type="button" class="ghost sm content-icon-btn local-path-action reveal" onclick="revealContentPath(${r.id},this)" data-tip="在文件夹中显示" title="在文件夹中显示" aria-label="在文件夹中显示">${ic("i-folder")}</button>` : ""}
          ${["failed", "skipped"].includes(r.download_status) ? `<button type="button" class="ghost sm" onclick="retryDl(${r.id})">${r.download_status === "skipped" ? "下载" : "重试"}</button>` : ""}
          ${(["douyin", "bilibili", "instagram", "twitter", "facebook", "youtube"].includes(PLATFORM) && r.download_status === "done") ? `<button type="button" class="ghost sm content-action-primary" onclick="pickRepostTarget(${r.id})">${ic("i-send")}转发</button>` : ""}
          ${(PLATFORM === "xhs" && r.download_status === "done") ? `<button class="ghost sm content-action-primary" onclick="repostDouyin(${r.id})">${ic("i-send")}发抖音</button>` : ""}
          <button type="button" class="ghost sm content-action-delete danger" onclick="delContent(${r.id})" data-tip="删除作品" title="删除作品" aria-label="删除作品">${ic("i-trash")}</button>
        </div>
      </td>
    </tr>`;
  }).join("") || empty(8, "暂无作品", "i-film", "监控目标有新作品时会自动抓取并下载,显示在这里");
  setHtmlIfChanged($("content-table"), tableHtml);
  updateContentSelBar(); renderContentPager(meta);
}
async function retryDl(id) {
  const btn = evtBtn();
  const restore = btnLoading(btn, "提交中");
  try {
    const result = await api("/api/contents/" + id + "/retry-download?async_mode=true", { method: "POST", quiet: true });
    if (result?.async && result?.queued) {
      if (result.task_key) _WATCHED_CONTENT_DOWNLOADS.add(result.task_key);
      syncInlineDownloadPill(id, "queued");
      document.querySelectorAll(`[data-dl-prog="${id}"]`).forEach(slot => {
        slot.innerHTML = renderInlineDownloadProgHtml(id, "downloading");
      });
      toast(
        result.already_running
          ? "该作品正在后台下载队列中，可在右上角「活动中心」查看进度"
          : "已加入后台下载队列，可在右上角「活动中心」查看实时进度",
        "info",
        4000,
      );
      return;
    }
    if (!result.ok) throw new Error(result.error || "下载未完成");
    toast("重试成功，作品已下载", "ok");
    await refreshContents();
  } catch (e) {
    toast("重试失败:" + e.message, "err", 7000);
  } finally {
    restore();
  }
}
async function delContent(id) {
  if (!await uiConfirm({ title: "删除作品", message: "删除这条作品记录及其已下载的本地文件?", okText: "删除", danger: true })) return;
  try { const r = await api("/api/contents/" + id + "?with_file=true", { method: "DELETE" }); toast(`已删除(清理 ${r.files_removed} 个文件)`, "ok"); refreshContents(); }
  catch (e) { toast("删除失败:" + e.message, "err"); }
}
