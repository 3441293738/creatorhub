let WANGPO_OVERVIEW_SERIAL = 0;

function wangpoText(value, fallback = "—") {
  return value === undefined || value === null || value === "" ? fallback : String(value);
}

function wangpoNumber(value) {
  const number = Number(value || 0);
  return Number.isFinite(number) ? number.toLocaleString("zh-CN") : "0";
}

function wangpoMoney(value) {
  const number = Number(value || 0);
  return `$${Number.isFinite(number) ? number.toFixed(4) : "0.0000"}`;
}

function wangpoTime(value) {
  if (!value) return "—";
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return String(value);
  return date.toLocaleString("zh-CN", { hour12: false, month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

function wangpoState(row) {
  return String(row?.status || row?.state || "unknown").toLowerCase();
}

function wangpoStatusTotal(summary, predicate) {
  return Object.entries(summary?.by_status || {}).reduce((total, [status, counts]) => {
    return total + (predicate(status.toLowerCase()) ? Number(counts.total || 0) : 0);
  }, 0);
}

function wangpoKind(row, variant) {
  const kind = String(row?.kind || row?.type || row?.format || variant?.kind || variant?.type || variant?.format || "post").toLowerCase();
  return kind.includes("article") ? "原生 Article" : "推文";
}

function wangpoReceipt(row) {
  if (row.remote_url && safeHttpUrl(row.remote_url)) {
    return `<a class="content-source-link" href="${esc(safeHttpUrl(row.remote_url))}" target="_blank" rel="noopener noreferrer">查看回执</a>`;
  }
  return esc(wangpoText(row.remote_id || row.post_id || row.article_id));
}

function wangpoVariantRows(variants) {
  if (!variants.length) return '<p class="mut">暂无变体记录。</p>';
  return variants.map(variant => `<div class="wangpo-variant"><span>#${esc(variant.id)} · ${esc(wangpoKind(variant, variant))}</span><span class="pill bare">${esc(wangpoState(variant))}</span><small>Campaign ${esc(variant.campaign_id)}</small></div>`).join("");
}

function renderWangpoOverview(data) {
  const available = data.available === true;
  $("wangpo-empty").hidden = available;
  $("wangpo-content").hidden = !available;
  $("wangpo-connection").textContent = available ? "只读数据已连接" : "等待数据";
  $("wangpo-connection").className = `pill bare ${available ? "success" : "quiet"}`;
  if (!available) return;

  const targets = Array.isArray(data.targets) ? data.targets : [];
  const campaigns = Array.isArray(data.campaigns) ? data.campaigns : [];
  const variants = Array.isArray(data.variants) ? data.variants : [];
  const metrics = Array.isArray(data.metrics) ? data.metrics : [];
  const variantById = Object.fromEntries(variants.map(item => [String(item.id), item]));
  const campaignById = Object.fromEntries(campaigns.map(item => [String(item.id), item]));
  const targetSummary = data.summary?.targets || {};
  const campaignSummary = data.summary?.campaigns || {};
  const queuedStates = new Set(["queued", "scheduled", "pending", "leased", "submitting", "publishing", "processing", "retry_wait"]);
  const publishedStates = new Set(["published", "succeeded", "success", "complete", "completed", "sent"]);
  $("wangpo-stat-queue").textContent = wangpoNumber(wangpoStatusTotal(targetSummary, status => queuedStates.has(status)));
  $("wangpo-stat-published").textContent = wangpoNumber(wangpoStatusTotal(targetSummary, status => publishedStates.has(status)));
  $("wangpo-stat-spend").textContent = wangpoMoney(data.spend_today_usd);
  $("wangpo-stat-impressions").textContent = wangpoNumber(metrics.reduce((sum, row) => sum + (Number(row.impressions || row.views || 0) || 0), 0));
  $("wangpo-spend-total").textContent = wangpoMoney(data.spend_total_usd);
  $("wangpo-campaign-summary").innerHTML = `<div><b>${wangpoNumber(campaignSummary.total)}</b><span>累计母稿</span></div><div><b>${wangpoNumber(campaignSummary.today)}</b><span>今日新增</span></div><div><b>${wangpoNumber(targetSummary.total)}</b><span>累计发布目标</span></div><div><b>${wangpoNumber(targetSummary.today)}</b><span>今日新增目标</span></div>`;

  $("wangpo-targets").innerHTML = targets.length ? targets.map(row => {
    const variant = variantById[String(row.variant_id)] || {};
    const campaign = campaignById[String(row.campaign_id || variant.campaign_id)] || {};
    const title = row.title || variant.title || campaign.title || campaign.name || `发布目标 #${row.id}`;
    const status = wangpoState(row);
    return `<tr><td><b>${esc(title)}</b><small class="wangpo-cell-sub">Target ${esc(row.id)}</small></td><td>${esc(wangpoKind(row, variant))}</td><td><span class="pill bare">${esc(status)}</span></td><td>${esc(wangpoTime(row.scheduled_at || row.published_at || row.created_at))}</td><td>${wangpoReceipt(row)}</td></tr>`;
  }).join("") : empty(5, "暂无排期或发布目标", "i-inbox", "Autopilot 创建任务后会显示在这里。");
  $("wangpo-variants").innerHTML = wangpoVariantRows(variants);
  $("wangpo-metrics").innerHTML = metrics.length ? metrics.map(row => `<tr><td>${esc(wangpoText(row.post_id || row.delivery_target_id || row.target_id))}</td><td class="num">${wangpoNumber(row.likes)}</td><td class="num">${wangpoNumber(row.replies)}</td><td class="num">${wangpoNumber(row.reposts || row.retweets)}</td><td class="num">${wangpoNumber(row.impressions || row.views)}</td><td>${esc(wangpoTime(row.captured_at || row.created_at))}</td></tr>`).join("") : empty(6, "暂无互动快照", "i-inbox", "采集到平台指标后会显示最近 20 条。");
}

async function refreshWangpoOverview() {
  if (!$("wangpo-overview")) return;
  const serial = ++WANGPO_OVERVIEW_SERIAL;
  $("wangpo-overview").setAttribute("aria-busy", "true");
  $("wangpo-connection").textContent = "正在刷新…";
  try {
    const data = await api("/api/wangpo/overview");
    if (serial === WANGPO_OVERVIEW_SERIAL) renderWangpoOverview(data);
  } catch (error) {
    if (serial === WANGPO_OVERVIEW_SERIAL) {
      $("wangpo-content").hidden = true;
      $("wangpo-empty").hidden = false;
      $("wangpo-empty-detail").textContent = "暂时无法读取 Autopilot 总览，请稍后重试。";
      $("wangpo-connection").textContent = "读取失败";
      $("wangpo-connection").className = "pill bare danger";
    }
  } finally {
    if (serial === WANGPO_OVERVIEW_SERIAL) $("wangpo-overview").setAttribute("aria-busy", "false");
  }
}


async function syncWangpoXAccount() {
  const button = $("wangpo-sync-x") || evtBtn();
  await withBusy(button, "同步中", async () => {
    try {
      const result = await api("/api/wangpo/sync-x-account", { method: "POST" });
      toast(`已同步 X 账号「${result.nickname}」到 ${result.group_name}`, "ok");
      await Promise.allSettled([refreshWangpoOverview(), refreshAccounts()]);
      window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
    } catch (error) {
      toast(error.message || "X OAuth2 同步失败", "err");
    }
  });
}
