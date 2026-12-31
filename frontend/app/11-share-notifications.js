// 11-share-notifications.js — 通用分享链接无水印下载、下载历史管理及通知渠道与 Webhook。
// ─── 通用分享链接下载 ───
let SHARE_LINKS = [], SHARE_LINK_INDEX = 0, SHARE_SOURCE = "", SHARE_ACCOUNTS = [];
let SHARE_HISTORY = [], SHARE_HISTORY_PAGE = 1, SHARE_HISTORY_PAGE_SIZE = 10, SHARE_HISTORY_TOTAL = 0;
const selShareHistory = new Set();

async function loadShareAccounts() {
  const sel = $("sd-account");
  if (!sel) return;
  try {
    SHARE_ACCOUNTS = await api("/api/accounts");
    filterShareAccounts();
  } catch (e) {}
}

function setShareLinkIndex(index) {
  SHARE_LINK_INDEX = Number(index) || 0;
  filterShareAccounts();
}

function shareAccountPlatform() {
  const platform = (SHARE_LINKS[SHARE_LINK_INDEX] || {}).platform || "";
  // 链接识别名与账号表平台名的少量映射。
  return platform === "wechat" ? "shipinhao" : platform;
}

function filterShareAccounts() {
  const sel = $("sd-account");
  if (!sel) return;
  const old = sel.value;
  const platform = shareAccountPlatform();
  const hasDetectedLink = !!SHARE_LINKS.length;
  const knownAccountPlatform = ["douyin", "xhs", "rednote", "kuaishou", "shipinhao", "tiktok", "bilibili", "instagram", "twitter", "facebook", "youtube"].includes(platform);
  const siblingXhsPf = platform === "xhs" ? "rednote" : platform === "rednote" ? "xhs" : "";
  const rows = knownAccountPlatform
    ? [
        ...SHARE_ACCOUNTS.filter(a => a.platform === platform),
        ...(siblingXhsPf ? SHARE_ACCOUNTS.filter(a => a.platform === siblingXhsPf) : []),
      ]
    : [];
  const platformLabel = PF_NAME[platform] || platform || "";
  const emptyLabel = !hasDetectedLink
    ? "先识别链接，再选择对应平台账号"
    : knownAccountPlatform
      ? `不使用${platformLabel}账号登录态`
      : "该链接无需或暂无可复用账号";
  sel.innerHTML =
    `<option value="">${esc(emptyLabel)}</option>` +
    rows.map(a =>
      `<option value="${a.id}">${esc(PF_NAME[a.platform] || a.platform || "账号")} · ${esc(a.nickname || ("账号 " + a.id))}${a.status === "invalid" ? "（登录态可能失效）" : ""}</option>`
    ).join("");

  if (rows.some(a => String(a.id) === old)) {
    sel.value = old;
  } else {
    // 已识别为具体平台且只有一个可用账号时直接选中，图文下载无需用户再手选；小红书/海外小红书互通时优先当前匹配平台。
    const primaryActive = rows.filter(a => a.platform === platform && a.status !== "invalid");
    const active = primaryActive.length ? primaryActive : rows.filter(a => a.status !== "invalid");
    if (knownAccountPlatform && active.length === 1) sel.value = String(active[0].id);
  }
  csSyncAll();
}

async function convertShareCandidateLink(index, targetPlatform, button = null) {
  const link = SHARE_LINKS[index];
  if (!link || !link.url) return;
  const work = async () => {
    try {
      const res = await api("/api/links/convert", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          raw_input: link.url,
          target_platform: targetPlatform,
          keep_xsec_token: true,
          account_id: Number($("sd-account")?.value || 0) || null,
          limit: 1,
        }),
      });
      const item = Array.isArray(res?.items) ? res.items[0] : null;
      if (!item || !item.ok || !item.converted_url) {
        throw new Error(item?.error || res?.error || "链接转化失败");
      }
      const ta = $("sd-text");
      if (ta) {
        const cur = ta.value;
        ta.value = cur.includes(link.url) ? cur.replace(link.url, item.converted_url) : item.converted_url;
      }
      await parseShareLinks(null, { quiet: true, skipAutoConvert: true });
      $("sd-msg").textContent = `${item.summary || "链接已转化"} ✓`;
      toast(item.summary || "链接已转化", "ok", 2200);
    } catch (e) {
      toast("转化失败：" + e.message, "err");
    }
  };
  return button ? await withBusy(button, "转化中", work) : await work();
}

function renderShareLinks(links) {
  const box = $("sd-links");
  SHARE_LINKS = links || [];
  SHARE_LINK_INDEX = Math.min(SHARE_LINK_INDEX, Math.max(0, SHARE_LINKS.length - 1));
  filterShareAccounts();
  if (!SHARE_LINKS.length) {
    box.style.display = "block";
    box.innerHTML = `<b>未识别到链接。</b> 请检查是否粘贴了完整分享内容。`;
    return;
  }
  const labels = SHARE_LINKS.map((link, i) => {
    const canSwap = link.platform === "xhs" || link.platform === "rednote";
    const swapTarget = link.platform === "rednote" ? "xhs" : "rednote";
    const swapLabel = swapTarget === "rednote" ? "转为海外小红书" : "转为国内小红书";
    return `
    <label style="display:flex;align-items:flex-start;gap:8px;margin-top:8px;cursor:pointer">
      <input type="radio" name="sd-link" value="${i}" ${i === SHARE_LINK_INDEX ? "checked" : ""}
        onchange="setShareLinkIndex(this.value)" style="width:auto;margin-top:3px">
      <span style="flex:1;min-width:0">
        <span style="display:inline-flex;align-items:center;gap:8px;flex-wrap:wrap">
          <b>${esc(link.platform === "generic" ? "通用站点" : (PF_NAME[link.platform] || link.platform))}</b>
          <span>· ${esc(link.host)}</span>
          ${canSwap ? `<button type="button" class="ghost sm sd-convert-btn" onclick="event.preventDefault();event.stopPropagation();convertShareCandidateLink(${i}, '${swapTarget}', this)">${swapLabel}</button>` : ""}
        </span>
        <br><code style="word-break:break-all">${esc(link.url)}</code>
      </span>
    </label>`;
  }).join("");
  box.style.display = "block";
  const multiHint = SHARE_LINKS.length > 1
    ? ` <span class="mut" style="font-weight:400;font-size:12px">（当前仅下载选中的 1 条；若要全下请开启「全部链接」，或点右上角「清空」重新粘贴）</span>`
    : "";
  box.innerHTML = `<b>已识别 ${SHARE_LINKS.length} 条候选链接</b>${multiHint}${labels}`;
}

function clearShareText() {
  clearTimeout(_SD_PASTE_TIMER);
  const ta = $("sd-text");
  if (ta) {
    ta.value = "";
    ta.focus();
  }
  SHARE_LINKS = [];
  SHARE_LINK_INDEX = 0;
  SHARE_SOURCE = "";
  const box = $("sd-links");
  if (box) {
    box.style.display = "none";
    box.innerHTML = "";
  }
  const msg = $("sd-msg");
  if (msg) msg.textContent = "";
  filterShareAccounts();
}

let _SD_PASTE_TIMER = null;
function handleShareTextPaste() {
  clearTimeout(_SD_PASTE_TIMER);
  _SD_PASTE_TIMER = setTimeout(() => {
    const val = ($("sd-text")?.value || "").trim();
    if (val && /https?:\/\/|[a-z0-9-]+\.(com|cn|tv|be|co|watch|me)\//i.test(val)) {
      parseShareLinks(null, { quiet: true });
    }
  }, 60);
}

async function parseShareLinks(button = null, options = {}) {
  const quiet = !!options.quiet;
  const skipAutoConvert = !!options.skipAutoConvert;
  const text = $("sd-text").value.trim();
  if (!text) { if (!quiet) toast("请粘贴分享链接或完整分享文案", "err"); return null; }
  const btn = button || (quiet ? null : evtBtn());
  $("sd-msg").textContent = "正在清洗文案并识别链接…";
  const work = async () => {
    try {
      let result = await api("/api/share-download/links", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ share_text: text }),
      });
      let convertedNote = "";
      const activePf = !GLOBAL_MODE && (PLATFORM === "rednote" || PLATFORM === "xhs") ? PLATFORM : "";
      if (!skipAutoConvert && activePf && Array.isArray(result.links) && result.links.length) {
        const siblingPf = activePf === "rednote" ? "xhs" : "rednote";
        const convertible = result.links.filter(item => item.platform === siblingPf);
        if (convertible.length) {
          $("sd-msg").textContent = `正在将链接自动转化为${PF_NAME[activePf]}标准链接…`;
          try {
            const convRes = await api("/api/links/convert", {
              method: "POST", headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                raw_input: convertible.map(item => item.url).join("\n"),
                target_platform: activePf,
                keep_xsec_token: true,
                limit: convertible.length,
              }),
            });
            const okItems = (convRes?.items || []).filter(it => it.ok && it.converted_url);
            if (okItems.length) {
              let updated = $("sd-text").value;
              for (const it of okItems) {
                if (it.original_url && updated.includes(it.original_url)) {
                  updated = updated.replace(it.original_url, it.converted_url);
                } else if (okItems.length === 1 && result.links.length === 1) {
                  updated = it.converted_url;
                }
              }
              $("sd-text").value = updated;
              result = await api("/api/share-download/links", {
                method: "POST", headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ share_text: updated }),
              });
              convertedNote = okItems.length === 1
                ? `${okItems[0].summary} ✓`
                : `已自动转化 ${okItems.length} 条链接为${PF_NAME[activePf]}标准链接 ✓`;
            }
          } catch (convErr) {}
        }
      }
      SHARE_SOURCE = $("sd-text").value.trim();
      renderShareLinks(result.links);
      $("sd-msg").textContent = convertedNote || (result.count ? `已自动识别 ${result.count} 条链接 ✓` : "未识别到链接");
      if (!result.count && !quiet) toast("没有识别到 http(s) 链接", "err");
      return result;
    } catch (e) {
      $("sd-msg").textContent = "识别失败：" + e.message;
      if (!quiet) toast("识别失败：" + e.message, "err");
      return null;
    }
  };
  return btn ? await withBusy(btn, "识别中", work) : await work();
}

function shareRequestBody(download) {
  const text = $("sd-text").value.trim();
  const maxSize = Number($("sd-max-size").value || 0);
  const accountId = Number($("sd-account").value || 0);
  return {
    share_text: text,
    download,
    all_links: $("sd-all-links").checked,
    link_index: SHARE_LINK_INDEX,
    quality: $("sd-quality").value,
    output_dir: $("sd-dir").value.trim() || null,
    save_metadata: $("sd-metadata").checked,
    save_thumbnail: $("sd-thumbnail").checked,
    save_subtitles: $("sd-subtitles").checked,
    max_filesize_mb: Number.isFinite(maxSize) && maxSize > 0 ? Math.floor(maxSize) : 0,
    account_id: accountId || null,
  };
}

function fmtShareSize(bytes) {
  let n = Number(bytes || 0);
  if (n < 1024) return n + " B";
  const units = ["KB", "MB", "GB", "TB"];
  let i = -1;
  do { n /= 1024; i++; } while (n >= 1024 && i < units.length - 1);
  return n.toFixed(n >= 10 ? 1 : 2) + " " + units[i];
}

function copySharePath(button) {
  const value = button.dataset.path || "";
  navigator.clipboard.writeText(value).then(
    () => toast("本地路径已复制", "ok"),
    () => toast("复制失败，请手动复制路径", "err")
  );
}

function fmtShareHistoryTime(value) {
  if (!value) return "—";
  let text = String(value);
  if (!/[zZ]$|[+-]\d\d:\d\d$/.test(text)) text += "Z";
  const date = new Date(text);
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString();
}

function shareHistoryMetadata(row) {
  return row && row.metadata && typeof row.metadata === "object" ? row.metadata : {};
}
function shareHistoryNumber(row, key) {
  const raw = row && row[key] != null ? row[key] : shareHistoryMetadata(row)[key];
  const value = Number(raw || 0);
  return Number.isFinite(value) ? value : 0;
}
function shareHistoryTitle(row) {
  const metadata = shareHistoryMetadata(row);
  return String((row && (row.desc || row.title)) || metadata.title || metadata.description ||
    ((row && row.status) === "failed" ? "下载失败" : "未命名作品"));
}
function shareHistoryType(row) {
  const value = String((row && (row.media_type || row.type)) || shareHistoryMetadata(row).media_type || "").toLowerCase();
  if (value === "images" || value === "image" || value === "图文") return "images";
  if (value === "video" || value === "视频") return "video";
  const path = shareHistoryFirstPath(row).toLowerCase();
  if (/\.(?:mp4|mov|webm|mkv|m4v|flv|avi)(?:$|[?#])/.test(path) || shareHistoryNumber(row, "duration") > 0) return "video";
  if (/\.(?:jpe?g|png|webp|gif|avif|heic)(?:$|[?#])/.test(path)) return "images";
  return value;
}
function shareHistoryCreateTime(row) {
  const direct = Number(row && row.create_time || 0);
  if (Number.isFinite(direct) && direct > 0) return direct;
  const metadata = shareHistoryMetadata(row);
  const timestamp = Number(metadata.timestamp || 0);
  if (Number.isFinite(timestamp) && timestamp > 0) return timestamp;
  const uploadDate = String(metadata.upload_date || "");
  if (/^\d{8}$/.test(uploadDate)) {
    const date = new Date(`${uploadDate.slice(0, 4)}-${uploadDate.slice(4, 6)}-${uploadDate.slice(6, 8)}T00:00:00`);
    if (!Number.isNaN(date.getTime())) return Math.floor(date.getTime() / 1000);
  }
  return 0;
}
function shareHistoryQuality(row) {
  const metadata = shareHistoryMetadata(row);
  const raw = String((row && row.quality) || metadata.format || metadata.format_id || "").replace(/\s+/g, " ").trim();
  if (!raw) return "";
  const width = Number(row && row.width || metadata.width || 0);
  const height = Number(row && row.height || metadata.height || 0);
  if (Number.isFinite(width) && Number.isFinite(height) && width > 0 && height > 0) return `${width}×${height}`;
  const level = raw.match(/(?:^|[_\s-])(\d{3,4})p(?:$|[_\s-])/i);
  if (level) return `${level[1]}P`;
  return raw.length > 14 ? `${raw.slice(0, 13)}…` : raw;
}
function shareHistoryPlatform(row) {
  return String((row && row.platform) || shareHistoryMetadata(row).platform || "generic");
}
function normalizeShareHistoryPlatform(platform) {
  const p = String(platform || "").trim().toLowerCase();
  if (p === "wechat" || p === "channels") return "shipinhao";
  if (p === "x") return "twitter";
  return p || "generic";
}
function shareHistoryScopedRows() {
  if (GLOBAL_MODE) return SHARE_HISTORY;
  return SHARE_HISTORY.filter(row => normalizeShareHistoryPlatform(shareHistoryPlatform(row)) === PLATFORM);
}
function syncShareHistoryPlatformControl(notify = true) {
  const select = $("sd-history-platform");
  if (!select) return;
  const host = select.closest(".cs") || select;
  host.classList.toggle("hidden", !GLOBAL_MODE);
  if (!GLOBAL_MODE && select.value) {
    select.value = "";
    if (select._csSync) select._csSync();
    if (notify) select.dispatchEvent(new Event("change", { bubbles: true }));
  }
}
function shareHistoryFiles(row) {
  return Array.isArray(row && row.files) ? row.files.filter(file => file && typeof file === "object") : [];
}
function shareHistoryMediaFiles(row) {
  return shareHistoryFiles(row).filter(file => file.role === "media");
}
function shareHistoryFirstPath(row) {
  const files = shareHistoryMediaFiles(row);
  const first = files[0] || shareHistoryFiles(row)[0] || {};
  return String(first.path || first.relative_path || "");
}
function shareHistoryPathCell(row) {
  const path = shareHistoryFirstPath(row);
  if (!path) return "";
  const p = contentPathMeta({ local_path: path, aweme_id: row.item_id });
  const files = shareHistoryFiles(row);
  const totalSize = files.reduce((sum, file) => sum + Number(file.size || 0), 0);
  const fileHint = files.length > 1
    ? `${files.length} 个文件${totalSize ? ` · ${fmtShareSize(totalSize)}` : ""}`
    : (totalSize ? fmtShareSize(totalSize) : "");
  const dirLabel = [p ? (p.dir || "当前目录") : "当前目录", fileHint].filter(Boolean).join(" · ");
  return `<div class="local-path" title="${esc(path)}">
    <div class="local-path-info">
      <div class="local-path-file"><span class="local-path-name" title="${esc(path)}">${esc(p ? p.name : path)}</span>${p && p.ext ? `<span class="local-path-ext">${esc(p.ext)}</span>` : ""}</div>
      <div class="local-path-dir" title="${esc(dirLabel)}">${esc(dirLabel)}</div>
    </div>
  </div>`;
}
function populateShareHistoryFacets() {
  const select = $("sd-history-platform");
  if (!select) return;
  const old = select.value;
  const platforms = [...new Set(SHARE_HISTORY.map(shareHistoryPlatform).filter(Boolean))].sort((a, b) => a.localeCompare(b, "zh-CN"));
  const sharePf = { wechat: "视频号", channels: "视频号", youtube: "YouTube", weibo: "微博", twitter: "X", x: "X", facebook: "Facebook", generic: "通用站点" };
  select.innerHTML = `<option value="">全部平台</option>` + platforms.map(platform =>
    `<option value="${esc(platform)}">${esc(PF_NAME[platform] || sharePf[platform] || platform)}</option>`).join("");
  select.value = GLOBAL_MODE && platforms.includes(old) ? old : "";
  if (select._csSync) select._csSync();
  syncShareHistoryPlatformControl(false);
}
function shareHistoryFilteredRows() {
  const query = (($('sd-history-search') && $('sd-history-search').value) || "").trim().toLocaleLowerCase();
  const platform = GLOBAL_MODE ? (($('sd-history-platform') && $('sd-history-platform').value) || "") : "";
  const type = ($('sd-history-type') && $('sd-history-type').value) || "";
  const status = ($('sd-history-status') && $('sd-history-status').value) || "";
  return shareHistoryScopedRows().filter(row => {
    if (platform && shareHistoryPlatform(row) !== platform) return false;
    if (type && shareHistoryType(row) !== type) return false;
    if (status && (row.status || row.download_status) !== status) return false;
    if (!query) return true;
    const metadata = shareHistoryMetadata(row);
    return [shareHistoryTitle(row), row.author, row.item_id, row.source_url, metadata.uploader, metadata.channel]
      .filter(Boolean).join(" ").toLocaleLowerCase().includes(query);
  });
}
function shareHistoryStatus(row) {
  const value = String((row && (row.status || row.download_status)) || "failed");
  return ["done", "failed"].includes(value) ? value : "failed";
}
function shareHistoryRow(row) {
  const metadata = shareHistoryMetadata(row);
  const type = shareHistoryType(row);
  const typeName = type === "images" ? "图文" : type === "video" ? "视频" : (row.media_type || "媒体");
  const status = shareHistoryStatus(row);
  const platform = shareHistoryPlatform(row);
  const sharePf = { wechat: "视频号", channels: "视频号", youtube: "YouTube", weibo: "微博", twitter: "X", x: "X", facebook: "Facebook", generic: "通用站点" };
  const platformName = PF_NAME[platform] || sharePf[platform] || platform || "通用站点";
  const cover = row.cover_url || metadata.thumbnail || "";
  const title = shareHistoryTitle(row);
  const author = row.author || metadata.uploader || metadata.channel || "";
  const itemId = row.item_id || row.aweme_id || metadata.id || "";
  const createTime = shareHistoryCreateTime(row);
  const likeCount = shareHistoryNumber(row, "like_count");
  const commentCount = shareHistoryNumber(row, "comment_count");
  const duration = shareHistoryNumber(row, "duration");
  const mediaCount = shareHistoryMediaFiles(row).length || Number(row.media_count || 0);
  const files = shareHistoryFiles(row);
  const error = row.error ? `<span class="warn-ic" data-tip="${esc(row.error)}">${ic("i-info")}</span>` : "";
  const downloadTime = row.created_at ? fmtShareHistoryTime(row.created_at) : "";
  const descriptionMeta = `<div class="share-history-meta">
    <span class="src-chip" title="${esc(platformName)}">${ic("i-link")}${esc(platformName)}</span>
    ${author ? `<span class="share-history-author" title="${esc(author)}">${esc(author)}</span>` : ""}
    ${itemId ? `<span class="share-history-id" title="ID ${esc(itemId)}">ID ${esc(itemId)}</span>` : ""}
    ${downloadTime ? `<span class="share-history-download-time" title="下载于 ${esc(downloadTime)}">下载于 ${esc(downloadTime)}</span>` : ""}
  </div>`;
  const quality = shareHistoryQuality(row);
  const hasPath = Boolean(shareHistoryFirstPath(row));
  const durBadge = duration ? `<span class="thumb-dur">${esc(fmtDur(duration))}</span>` : "";
  const specSub = [quality, mediaCount > 1 ? `${mediaCount} 媒体` : (duration ? fmtDur(duration) : "")].filter(Boolean).join(" · ");
  return `<tr>
    <td class="content-check-cell"><input type="checkbox" data-id="${Number(row.id)}" onchange="shareHistoryToggleOne(${Number(row.id)},this.checked)" ${selShareHistory.has(row.id) ? "checked" : ""} aria-label="选择下载记录"></td>
    <td class="content-cover-cell"><span class="content-cover-box" onclick="openShareHistoryPreview(${Number(row.id)})" title="点击站内预览">${cover ? `<img class="thumb" src="${esc(safeMediaUrl(cover))}" alt="${esc(title.slice(0, 20))}" referrerpolicy="no-referrer" loading="lazy">` : `<span class="content-cover-empty">${ic(type === "images" ? "i-image" : "i-film")}</span>`}${durBadge}</span></td>
    <td class="content-desc-cell"><div class="content-desc-text clickable" title="${esc(title)}" onclick="openShareHistoryPreview(${Number(row.id)})">${esc(title)}</div>${descriptionMeta}</td>
    <td class="content-type-cell"><span class="content-kind">${esc(typeName)}</span>${specSub ? `<span class="content-quality">${esc(specSub)}</span>` : ""}</td>
    <td class="content-record-time mut num">${contentTimeCell(createTime)}</td>
    <td class="content-metrics num"><span class="metric like">${ic("i-heart")}${fmtNum(likeCount)}</span>${commentCount ? `<span class="metric">${ic("i-msg")}${fmtNum(commentCount)}</span>` : ""}</td>
    <td class="content-status-cell"><div class="content-status-row"><span class="pill ${status}">${contentStatusLabel(status)}</span>${error}</div>${shareHistoryPathCell(row)}${row.error ? `<div class="content-error-preview" data-tip="${esc(row.error)}" title="${esc(row.error)}">${esc(row.error)}</div>` : ""}</td>
    <td class="content-action-cell acttd"><div class="content-action-buttons"><button type="button" class="ghost sm content-icon-btn" onclick="openShareHistoryPreview(${Number(row.id)})" data-tip="站内预览" title="站内预览" aria-label="预览媒体">${ic("i-eye")}</button>${hasPath ? `<button type="button" class="ghost sm content-icon-btn" onclick="openMediaLibrary('share',${Number(row.id)})" title="复用素材" aria-label="复用素材">${ic("i-library")}</button><button type="button" class="ghost sm content-icon-btn" onclick="openMediaInHubForTranscript('share',${Number(row.id)})" data-tip="提取文案与AI拆解" title="提取文案与AI拆解" aria-label="提取文案">${ic("i-captions")}</button><button type="button" class="ghost sm content-icon-btn local-path-action reveal" onclick="revealShareHistoryPath(${Number(row.id)},this)" data-tip="在文件夹中显示" title="在文件夹中显示" aria-label="在文件夹中显示">${ic("i-folder")}</button>` : ""}<button type="button" class="ghost sm content-action-delete danger" onclick="deleteShareHistory(${Number(row.id)})" data-tip="删除记录" title="删除记录" aria-label="删除下载记录">${ic("i-trash")}</button></div></td>
  </tr>`;
}
function renderShareHistoryPager(total) {
  const pager = $("sd-history-pager");
  if (!pager) return;
  const pages = Math.max(1, Math.ceil(total / SHARE_HISTORY_PAGE_SIZE));
  if ($("sd-history-page-size")) $("sd-history-page-size").value = String(SHARE_HISTORY_PAGE_SIZE);
  if ($("sd-history-page-input")) {
    $("sd-history-page-input").value = String(SHARE_HISTORY_PAGE);
    $("sd-history-page-input").max = String(pages);
  }
  $("sd-history-page-info").textContent = `第 ${SHARE_HISTORY_PAGE} / ${pages} 页 · 共 ${fmtNum(total)} 条`;
  $("sd-history-first").disabled = SHARE_HISTORY_PAGE <= 1;
  $("sd-history-prev").disabled = SHARE_HISTORY_PAGE <= 1;
  $("sd-history-next").disabled = SHARE_HISTORY_PAGE >= pages;
  $("sd-history-last").disabled = SHARE_HISTORY_PAGE >= pages;
  pager.hidden = total <= SHARE_HISTORY_PAGE_SIZE;
}
function updateShareHistorySelBar() {
  const count = selShareHistory.size;
  $("sd-history-selcount").textContent = "已选 " + count + " 项";
  $("sd-history-selbar").style.display = count ? "inline-flex" : "none";
  const barWrap = $("sd-history-selbar")?.closest?.(".wb-bulk-bar");
  if (barWrap) barWrap.hidden = !count;
  const ids = [...document.querySelectorAll('#sd-history-body input[type="checkbox"]')].map(cb => +cb.dataset.id).filter(Boolean);
  const allSelected = ids.length > 0 && ids.every(id => selShareHistory.has(id));
  const selectedOnPage = ids.filter(id => selShareHistory.has(id)).length;
  const toggle = $("sd-history-selall-btn"); if (toggle) toggle.textContent = allSelected ? "取消全选" : "全选";
  const checkbox = $("sd-history-selall"); if (checkbox) { checkbox.checked = allSelected; checkbox.indeterminate = selectedOnPage > 0 && !allSelected; }
}
function renderShareHistoryRows(resetPage = false) {
  if (resetPage) SHARE_HISTORY_PAGE = 1;
  const body = $("sd-history-body");
  if (!body) return;
  syncShareHistoryPlatformControl(false);
  const scoped = shareHistoryScopedRows();
  const rows = shareHistoryFilteredRows();
  const pages = Math.max(1, Math.ceil(rows.length / SHARE_HISTORY_PAGE_SIZE));
  if (SHARE_HISTORY_PAGE > pages) { SHARE_HISTORY_PAGE = pages; return renderShareHistoryRows(); }
  SHARE_HISTORY_TOTAL = rows.length;
  const start = (SHARE_HISTORY_PAGE - 1) * SHARE_HISTORY_PAGE_SIZE;
  const pageRows = rows.slice(start, start + SHARE_HISTORY_PAGE_SIZE);
  $("sd-history-count").textContent = `${scoped.length} 条`;
  if ($("sd-history-filter-count")) $("sd-history-filter-count").textContent = `显示 ${rows.length} / ${scoped.length}`;
  body.innerHTML = pageRows.map(shareHistoryRow).join("") || empty(
    8,
    rows.length ? "暂无下载历史" : (scoped.length ? "没有匹配的下载历史" : (GLOBAL_MODE ? "暂无下载历史" : `暂无 ${PF_NAME[PLATFORM] || PLATFORM} 链接下载历史`)),
    "i-download",
    scoped.length ? "调整筛选条件" : "开始下载后会自动记录；旧下载会从元数据文件补录"
  );
  updateShareHistorySelBar();
  renderShareHistoryPager(rows.length);
}
async function refreshShareHistory() {
  const body = $("sd-history-body");
  if (!body) return;
  body.innerHTML = skeleton(8, 3);
  try {
    const rows = await api("/api/share-download/history?limit=500");
    SHARE_HISTORY = Array.isArray(rows) ? rows : [];
    populateShareHistoryFacets();
    const validIds = new Set(SHARE_HISTORY.map(row => row.id));
    [...selShareHistory].forEach(id => { if (!validIds.has(id)) selShareHistory.delete(id); });
    renderShareHistoryRows();
  } catch (e) {
    $("sd-history-count").textContent = "读取失败";
    if ($("sd-history-filter-count")) $("sd-history-filter-count").textContent = "";
    body.innerHTML = empty(8, "历史记录读取失败", "i-info", e.message);
  }
}

function _shareHistoryReportParams(full) {
  const params = new URLSearchParams();
  if (!GLOBAL_MODE) params.set("platform", PLATFORM);
  if (full) {
    params.set("full", "true");
    return params;
  }
  const put = (key, value) => {
    if (value !== undefined && value !== null && String(value).trim() !== "") {
      params.set(key, String(value).trim());
    }
  };
  put("q", $("sd-history-search") && $("sd-history-search").value);
  if (GLOBAL_MODE) put("platform", $("sd-history-platform") && $("sd-history-platform").value);
  put("media_type", $("sd-history-type") && $("sd-history-type").value);
  put("status", $("sd-history-status") && $("sd-history-status").value);
  return params;
}

async function exportShareHistoryReport(full = false, explicitBtn = null) {
  const btn = explicitBtn || evtBtn();
  const group = btn && btn.closest(".export-actions");
  const unlock = _lockExportGroup(group, btn);
  await withBusy(btn, full ? "全量导出" : "筛选导出", async () => {
    try {
      await _downloadExcelReport(
        "/api/reports/share-download-history.xlsx?" + _shareHistoryReportParams(full).toString(),
        "creatorhub_share_download_history.xlsx",
      );
      const count = $("sd-history-filter-count")?.textContent?.trim();
      toast(`链接下载历史 ${full ? "全量" : "筛选结果"} Excel 已导出${!full && count ? `（${count}）` : ""}`, "ok");
    } catch (e) {
      toast("下载历史导出失败: " + e.message, "err");
    } finally {
      unlock();
    }
  });
}

function shareHistoryToggleOne(id, on) { on ? selShareHistory.add(id) : selShareHistory.delete(id); updateShareHistorySelBar(); }
function shareHistoryToggleAll(on) {
  document.querySelectorAll('#sd-history-body input[type="checkbox"]').forEach(cb => {
    const id = +cb.dataset.id; if (!id) return;
    cb.checked = on; on ? selShareHistory.add(id) : selShareHistory.delete(id);
  });
  updateShareHistorySelBar();
}
function shareHistorySelAllToggle() {
  const ids = [...document.querySelectorAll('#sd-history-body input[type="checkbox"]')].map(cb => +cb.dataset.id).filter(Boolean);
  const allSelected = ids.length > 0 && ids.every(id => selShareHistory.has(id));
  shareHistoryToggleAll(!allSelected);
}
function shareHistorySelClear() { selShareHistory.clear(); renderShareHistoryRows(); }
async function shareHistoryBatchDelete() {
  if (!selShareHistory.size) return;
  if (!await uiConfirm({ title: "批量删除下载历史", message: `删除选中的 ${selShareHistory.size} 条历史记录?本地媒体文件会保留。`, okText: "删除记录", danger: true })) return;
  try {
    const result = await api("/api/share-download/history/batch-delete", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ids: [...selShareHistory] }),
    });
    toast(`已删除 ${result.deleted || 0} 条历史记录，本地文件未删除`, "ok");
    selShareHistory.clear();
    refreshShareHistory();
  } catch (e) { toast("批量删除失败:" + e.message, "err"); }
}
function goShareHistoryPage(page) {
  const pages = Math.max(1, Math.ceil(SHARE_HISTORY_TOTAL / SHARE_HISTORY_PAGE_SIZE));
  const target = page <= 0 ? pages : Math.min(pages, Math.max(1, Math.round(Number(page) || 1)));
  if (target === SHARE_HISTORY_PAGE) return;
  SHARE_HISTORY_PAGE = target; renderShareHistoryRows();
}
function changeShareHistoryPage(delta) { goShareHistoryPage(SHARE_HISTORY_PAGE + Number(delta || 0)); }
function jumpShareHistoryPage() {
  const input = $("sd-history-page-input");
  const value = input ? Number(input.value) : 1;
  if (!Number.isFinite(value) || value < 1) { if (input) input.value = String(SHARE_HISTORY_PAGE); return; }
  goShareHistoryPage(value);
}
function handleShareHistoryPageInput(event) { if (event && event.key === "Enter") { event.preventDefault(); jumpShareHistoryPage(); } }
function setShareHistoryPageSize() {
  const value = +(($('sd-history-page-size') && $('sd-history-page-size').value) || 10);
  SHARE_HISTORY_PAGE_SIZE = [10, 20, 50].includes(value) ? value : 10;
  SHARE_HISTORY_PAGE = 1; renderShareHistoryRows();
}
async function revealShareHistoryPath(id, btn) {
  const old = btn && btn.innerHTML;
  if (btn) { btn.disabled = true; btn.innerHTML = `<span class="spin"></span>`; }
  try {
    await api(`/api/share-download/history/${id}/reveal`, { method: "POST", headers: { "X-CreatorHub-Local-Action": "reveal" } });
    toast("已在文件夹中显示", "ok", 1800);
  } catch (e) { toast("打开文件夹失败:" + e.message, "err"); }
  finally { if (btn && btn.isConnected) { btn.disabled = false; btn.innerHTML = old; } }
}
function openShareHistoryPreview(id, startIdx) {
  return _pvOpen(() => api(`/api/share-download/history/${id}/preview`), startIdx || 0);
}
async function deleteShareHistory(id) {
  const ok = await uiConfirm({
    title: "删除下载历史",
    message: "只删除这条历史记录，本地媒体文件会保留。",
    okText: "删除记录",
    danger: true,
  });
  if (!ok) return;
  try {
    await api(`/api/share-download/history/${id}`, { method: "DELETE" });
    toast("历史记录已删除，本地文件未删除", "ok");
    selShareHistory.delete(id);
    refreshShareHistory();
  } catch (e) {
    toast("删除历史失败：" + e.message, "err");
  }
}

function renderShareResult(response, download) {
  const card = $("sd-result-card"), box = $("sd-result");
  const results = response.results || [];
  card.style.display = "block";
  $("sd-result-summary").textContent = `${results.filter(x => x.ok).length}/${results.length} 成功`;
  box.innerHTML = results.map((item, index) => {
    if (!item.ok) return `<div class="hint" style="margin-bottom:10px;border-color:var(--danger)">
      <b>第 ${index + 1} 条处理失败</b><br><span style="color:var(--danger)">${esc(item.error || "未知错误")}</span>
      <br><code style="word-break:break-all">${esc(item.url || "")}</code></div>`;
    const m = item.metadata || {};
    const files = item.files || [];
    const warnings = item.warnings || [];
    const dataBits = [
      m.uploader ? `作者：${esc(m.uploader)}` : "",
      m.duration ? `时长：${esc(fmtDur(Math.round(m.duration)))}` : "",
      m.width && m.height ? `画面：${m.width}×${m.height}` : "",
      m.view_count != null ? `播放：${fmtNum(m.view_count)}` : "",
      m.like_count != null ? `点赞：${fmtNum(m.like_count)}` : "",
    ].filter(Boolean).join(" · ");
    const fileHtml = files.length ? files.map(file => `
      <div style="display:flex;gap:10px;align-items:center;padding:7px 0;border-top:1px solid var(--line-soft)">
        <span class="pill bare">${esc(file.role || "file")}</span>
        <code style="flex:1;min-width:0;overflow-wrap:anywhere">${esc(file.relative_path || file.name)}</code>
        <span class="mut">${fmtShareSize(file.size)}</span>
        <button class="ghost sm" data-path="${esc(file.path || "")}" onclick="copySharePath(this)">复制路径</button>
      </div>`).join("") : "";
    return `<div style="margin-bottom:${index + 1 < results.length ? "18px" : "0"}">
      <div style="font-size:16px;font-weight:700;margin-bottom:5px">${esc(m.title || "作品信息")}</div>
      <div class="mut">${dataBits || esc(item.input_platform || "")}</div>
      ${m.description ? `<div class="hint" style="margin-top:9px;white-space:pre-wrap;max-height:130px;overflow:auto">${esc(m.description)}</div>` : ""}
      ${warnings.length ? `<div class="hint" style="margin-top:9px;color:var(--warn)">${warnings.map(esc).join("<br>")}</div>` : ""}
      ${download && item.history_id ? `<div style="margin-top:10px;display:flex;gap:8px;flex-wrap:wrap"><button type="button" class="ghost sm" onclick="openMediaInHubForTranscript('share',${Number(item.history_id)})">${ic("i-captions")}提取文案与 AI 拆解</button><button type="button" class="ghost sm" onclick="openShareHistoryPreview(${Number(item.history_id)})">${ic("i-eye")}站内预览</button></div>` : ""}
      ${download ? `<div class="mut" style="margin-top:10px">保存目录：<code>${esc(item.output_dir || "")}</code></div>${fileHtml}` : ""}
    </div>`;
  }).join("") || `<div class="hint">没有返回处理结果</div>`;
  card.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

const SHARE_LAST_SHOWN_RESULT = new Set();

function renderShareLiveJobs() {
  const card = $("sd-live-card");
  const box = $("sd-live-list");
  const summaryEl = $("sd-live-summary");
  if (!card || !box || !window.CreatorHubProgress) return;
  const P = window.CreatorHubProgress;
  const jobs = P.getTasks().filter(t => t.category === "share_download");
  if (!jobs.length) {
    card.style.display = "none";
    setHtmlIfChanged(box, "");
    return;
  }
  const activeCount = jobs.filter(j => ["queued", "running"].includes(j.status)).length;
  card.style.display = "block";
  if (summaryEl) {
    summaryEl.textContent = activeCount ? `${activeCount} 项进行中 · 共 ${jobs.length} 项` : `近期 ${jobs.length} 项`;
  }
  const html = jobs.map(task => {
    const items = Array.isArray(task.extra?.items) ? task.extra.items : [];
    const jobId = task.extra?.job_id || "";
    const tone = task.status === "completed" ? "ok" : task.status === "failed" ? "danger" : task.status === "canceled" ? "neutral" : "info";
    const statusText = { queued: "排队中", running: "下载中", completed: "已完成", failed: "失败", canceled: "已取消" }[task.status] || task.status;
    const speedTxt = P.fmtSpeed(task.speed_bps);
    const etaTxt = P.fmtEta(task.eta_seconds);
    const bytesTxt = task.unit === "bytes" && Number(task.total) > 0
      ? `${P.fmtBytes(task.current)} / ${P.fmtBytes(task.total)}`
      : (task.unit === "bytes" && Number(task.current) > 0 ? `已下载 ${P.fmtBytes(task.current)}` : "");
    const meta = [bytesTxt, speedTxt, etaTxt].filter(Boolean).join(" · ");
    const subHtml = items.length > 1 ? `<div class="share-live-items">${items.map(it => {
      const itTone = it.status === "completed" ? "ok" : it.status === "failed" ? "danger" : "info";
      const itPct = it.determinate && Number.isFinite(Number(it.percent)) ? `${Math.round(Number(it.percent))}%` : (it.phase_label || it.status);
      const itMeta = [
        it.total_bytes > 0 ? `${P.fmtBytes(it.downloaded_bytes)} / ${P.fmtBytes(it.total_bytes)}` : "",
        P.fmtSpeed(it.speed_bps),
        P.fmtEta(it.eta_seconds),
      ].filter(Boolean).join(" · ");
      return `<div class="share-live-subitem">
        <div class="share-live-subitem-row">
          <span style="min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap"><b>${esc(it.title || it.host || it.url)}</b></span>
          <span class="mut progress-num" style="flex:0 0 auto">${esc(itPct)}</span>
        </div>
        ${["queued", "running", "completed"].includes(it.status) ? P.renderProgressBar({ determinate: it.determinate, percent: it.percent, tone: itTone, label: it.title || it.url, compact: true }) : ""}
        ${itMeta ? `<div class="mut progress-num" style="font-size:11px">${esc(itMeta)}</div>` : ""}
        ${it.error ? `<div style="font-size:11px;color:var(--danger)">${esc(it.error)}</div>` : ""}
      </div>`;
    }).join("")}</div>` : "";
    const firstHistoryId = items.find(it => it.history_id)?.history_id;
    const hasResults = Array.isArray(task.extra?.results) && task.extra.results.length > 0;
    return `<article class="share-live-card${task.status === "failed" ? " is-failed" : ""}" data-share-job="${esc(jobId)}">
      <div class="share-live-head">
        <div class="share-live-title">${esc(task.title)}</div>
        <div style="display:flex;align-items:center;gap:6px;flex-shrink:0">
          <span class="pill ${tone === "ok" ? "done" : tone === "danger" ? "failed" : tone === "info" ? "downloading" : "skipped"} bare">${esc(statusText)}</span>
          ${task.determinate && Number.isFinite(Number(task.percent)) ? `<b class="progress-num" style="font-size:12px">${Math.round(Number(task.percent))}%</b>` : ""}
          ${task.cancelable ? `<button type="button" class="ghost sm danger" onclick="window.CreatorHubProgress.cancelTask(${jsArg(task.task_key)}, this)">${ic("i-x")}取消</button>` : ""}
          ${firstHistoryId ? `<button type="button" class="ghost sm" onclick="openShareHistoryPreview(${Number(firstHistoryId)})">${ic("i-eye")}预览</button><button type="button" class="ghost sm" onclick="openMediaInHubForTranscript('share',${Number(firstHistoryId)})">${ic("i-captions")}提文案</button><button type="button" class="ghost sm" onclick="revealShareHistoryPath(${Number(firstHistoryId)}, this)">${ic("i-folder")}文件夹</button>` : ""}
          ${hasResults ? `<button type="button" class="ghost sm" onclick="showShareJobResult(${jsArg(task.task_key)})">查看结果</button>` : ""}
        </div>
      </div>
      <div class="share-live-sub">
        <span>${esc(task.phase_label || statusText)}${task.detail ? ` · ${esc(task.detail)}` : ""}</span>
        ${meta ? `<span class="progress-num">${esc(meta)}</span>` : ""}
      </div>
      ${["queued", "running", "completed"].includes(task.status) ? P.renderProgressBar({ determinate: task.determinate, percent: task.percent, tone, label: task.title }) : ""}
      ${task.error ? `<div style="font-size:12px;color:var(--danger)">${esc(task.error)}</div>` : ""}
      ${subHtml}
    </article>`;
  }).join("");
  setHtmlIfChanged(box, html);

  // 最新完成且未自动展示过的任务自动刷新结果区与历史列表
  for (const task of jobs) {
    if (["completed", "failed"].includes(task.status) && Array.isArray(task.extra?.results) && task.extra.results.length && !SHARE_LAST_SHOWN_RESULT.has(task.task_key)) {
      SHARE_LAST_SHOWN_RESULT.add(task.task_key);
      renderShareResult({ results: task.extra.results }, task.extra?.download !== false);
      if (task.extra?.download !== false) refreshShareHistory();
    }
  }
}

function showShareJobResult(taskKey) {
  const task = window.CreatorHubProgress?.getTask(taskKey);
  if (task && Array.isArray(task.extra?.results)) {
    renderShareResult({ results: task.extra.results }, task.extra?.download !== false);
  }
}

if (typeof window !== "undefined") {
  window.addEventListener("creatorhub:progress:update", e => {
    const task = e.detail?.task;
    if (!task || task.category === "share_download") renderShareLiveJobs();
  });
}

async function runShareDownload(download, button = null) {
  const btn = button || evtBtn();
  const text = $("sd-text").value.trim();
  if (!text) { toast("请粘贴分享链接或完整分享文案", "err"); return; }
  // 文案发生变化时先在本地重新识别，确保单选下标对应当前输入。
  if (SHARE_SOURCE !== text || !SHARE_LINKS.length) {
    const parsed = await parseShareLinks(null);
    if (!parsed || !parsed.count) return;
  }
  if (download) {
    $("sd-msg").textContent = "正在提交后台下载任务…";
    await withBusy(btn, "提交中", async () => {
      try {
        const job = await api("/api/share-download/jobs", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify(shareRequestBody(true)),
        });
        $("sd-msg").textContent = `已提交后台下载（#${job.id}），可继续添加链接或切换页面 ✓`;
        toast("已加入后台下载队列，实时进度可在当前页或右上角活动中心查看", "ok", 4500);
        renderShareLiveJobs();
      } catch (e) {
        $("sd-msg").textContent = "提交失败：" + e.message;
        toast("提交失败：" + e.message, "err", 7000);
      }
    });
    return;
  }
  $("sd-msg").textContent = "正在读取远端作品信息…";
  await withBusy(btn, "读取中", async () => {
    try {
      const response = await api("/api/share-download", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(shareRequestBody(false)),
      });
      renderShareResult(response, false);
      if (response.ok) {
        $("sd-msg").textContent = "作品信息读取完成 ✓";
        toast("作品信息读取完成", "ok");
      } else {
        const first = (response.results || []).find(x => !x.ok);
        $("sd-msg").textContent = "处理完成，但有失败项：" + ((first && first.error) || "");
        toast("有链接处理失败，请查看结果", "err", 7000);
      }
    } catch (e) {
      $("sd-msg").textContent = "处理失败：" + e.message;
      toast("处理失败：" + e.message, "err", 7000);
    }
  });
}

function inspectShareLink(button = null) { return runShareDownload(false, button); }
function downloadShareLink(button = null) { return runShareDownload(true, button); }

// ─── 通知渠道（支持飞书 / 钉钉 / 企业微信 / Bark / Telegram · 结构化配置 · 事件订阅 · 推送记录）───
const N_MASK = "********";
const N_EVENT_META = [
  { key: "new_work", label: "主页新作品", group: "monitor" },
  { key: "new_comment", label: "新评论提醒", group: "monitor" },
  { key: "new_danmaku", label: "新弹幕提醒", group: "monitor" },
  { key: "publish_ok", label: "发布成功 / 草稿", group: "publish" },
  { key: "publish_fail", label: "发布失败 / 待确认", group: "alert" },
  { key: "account_invalid", label: "账号登录失效", group: "alert" },
  { key: "work_health", label: "作品异常 / 0播告警", group: "alert" },
  { key: "work_growth", label: "作品增长预警", group: "alert" },
];
const N_EVENT_LABEL = Object.fromEntries([
  ...N_EVENT_META.map(item => [item.key, item.label]),
  ["test", "测试通知"],
  ["general", "系统通知"],
]);

const N_CHANNEL_META = {
  feishu: {
    label: "飞书",
    fullLabel: "飞书机器人",
    badge: "飞",
    tone: "feishu",
    guide: "在飞书群 → 设置 → 群机器人 → 添加自定义机器人，复制 Webhook 地址（兼容飞书国内版与 Lark 国际版）。若开启了「签名校验」或「自定义关键词」，请在下方对应填写。",
    fields: [
      { key: "webhook", label: "Webhook 地址", required: true, sensitive: true, inputType: "url", full: true, placeholder: "https://open.feishu.cn/open-apis/bot/v2/hook/...", help: "支持 open.feishu.cn、open.larksuite.com 或私有化部署飞书 Webhook" },
      { key: "secret", label: "签名校验密钥（Secret）", sensitive: true, clearable: true, inputType: "password", placeholder: "未开启签名校验可留空", help: "飞书机器人安全设置中开启「签名校验」后生成" },
      { key: "keyword", label: "自定义关键词（选填）", inputType: "text", placeholder: "例如：CreatorHub 或 告警", help: "开启关键词安全校验时填写，推送将自动确保命中" },
      { key: "msg_type", label: "消息样式", inputType: "select", defaultValue: "interactive", options: [["interactive", "交互卡片（推荐 · 自动配色与链接按钮）"], ["post", "富文本消息（分段结构化排版）"], ["text", "纯文本消息"]] },
      { key: "header_color", label: "卡片头部配色", inputType: "select", defaultValue: "auto", showWhen: { msg_type: "interactive" }, options: [["auto", "自动（告警红 / 预警橙 / 成功绿 / 常规蓝）"], ["blue", "科技蓝"], ["turquoise", "青绿"], ["green", "翡翠绿"], ["orange", "活力橙"], ["red", "告警红"], ["purple", "优雅紫"], ["indigo", "靛蓝"], ["grey", "中性灰"]] },
      { key: "at_all", label: "@所有人提醒", inputType: "switch", full: true, defaultValue: false, desc: "发送通知时自动 @群内所有成员（需机器人具备群内 @所有人权限）" },
    ],
  },
  dingtalk: {
    label: "钉钉",
    fullLabel: "钉钉机器人",
    badge: "钉",
    tone: "dingtalk",
    guide: "在钉钉群 → 群设置 → 机器人 → 添加自定义机器人，复制 Webhook 地址，并至少配置「加签」或「自定义关键词」其中一项安全设置。",
    fields: [
      { key: "webhook", label: "Webhook 地址", required: true, sensitive: true, inputType: "url", full: true, placeholder: "https://oapi.dingtalk.com/robot/send?access_token=..." },
      { key: "secret", label: "加签密钥（Secret）", sensitive: true, clearable: true, inputType: "password", placeholder: "SEC...（开启加签时填写，选填）" },
      { key: "keyword", label: "自定义关键词（选填）", inputType: "text", placeholder: "开启关键词校验时填写（选填）" },
      { key: "msg_type", label: "消息格式", inputType: "select", defaultValue: "markdown", options: [["markdown", "Markdown 富格式（推荐）"], ["text", "纯文本消息"]] },
      { key: "at_mobiles", label: "@指定成员手机号（选填）", inputType: "text", placeholder: "多个手机号用逗号分隔" },
      { key: "at_all", label: "@所有人提醒", inputType: "switch", full: true, defaultValue: false, desc: "推送消息时自动 @群内所有成员" },
    ],
  },
  wecom: {
    label: "企业微信",
    fullLabel: "企业微信机器人",
    badge: "企",
    tone: "wecom",
    guide: "在企业微信群 → 右上角群设置 → 群机器人 → 添加机器人，复制 Webhook 地址（兼容官方 qyapi.weixin.qq.com 与私有化部署地址）。",
    fields: [
      { key: "webhook", label: "Webhook 地址", required: true, sensitive: true, inputType: "url", full: true, placeholder: "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=...", help: "在企业微信群机器人详情页复制完整 Webhook 地址" },
      { key: "msg_type", label: "消息格式", inputType: "select", defaultValue: "markdown", options: [["markdown", "Markdown 富格式（推荐 · 支持配色与链接）"], ["text", "纯文本消息（单条支持 @所有人 / @手机号）"]] },
      { key: "at_mobiles", label: "@指定成员手机号（选填）", inputType: "text", placeholder: "多个手机号用逗号分隔", help: "纯文本随消息直接 @；Markdown 模式将追加一条轻量 @ 提醒" },
      { key: "mentioned_list", label: "@成员 UserID（选填）", inputType: "text", full: true, placeholder: "企业微信成员账号 ID，多个用逗号分隔（如 zhangsan,lisi）", help: "Markdown 模式下将以 <@userid> 形式嵌入正文" },
      { key: "at_all", label: "@所有人提醒", inputType: "switch", full: true, defaultValue: false, desc: "纯文本随消息直接 @所有人；Markdown 模式因企业微信接口限制，开启后会追加一条轻量 @ 提醒" },
    ],
  },
  bark: {
    label: "Bark",
    fullLabel: "Bark (iOS)",
    badge: "B",
    tone: "bark",
    guide: "打开 iOS / macOS Bark App 复制设备 Key。现已升级为 JSON POST 推送，稳定支持长正文、换行与斜杠字符。",
    fields: [
      { key: "key", label: "设备 Key", required: true, sensitive: true, inputType: "password", placeholder: "从 Bark App 复制的设备 Key" },
      { key: "server", label: "推送服务器地址", inputType: "url", defaultValue: "https://api.day.app", placeholder: "https://api.day.app（支持自建 Bark 服务）" },
      { key: "group", label: "消息分组", inputType: "text", defaultValue: "CreatorHub", placeholder: "CreatorHub" },
      { key: "level", label: "通知提醒级别", inputType: "select", defaultValue: "", options: [["", "自动（告警类自动使用时效性通知）"], ["active", "默认亮屏 (active)"], ["timeSensitive", "时效性通知 · 可穿透专注模式 (timeSensitive)"], ["passive", "静默加入列表 (passive)"], ["critical", "重要警告 · 忽略静音 (critical)"]] },
      { key: "sound", label: "自定义铃声（选填）", inputType: "text", full: true, placeholder: "留空使用默认提示音，如 minuet / bell / anticipate" },
    ],
  },
  telegram: {
    label: "Telegram",
    fullLabel: "Telegram Bot",
    badge: "TG",
    tone: "telegram",
    guide: "通过 @BotFather 创建 Bot 获取 Token，填写目标用户或群组的 Chat ID；国内网络环境可直接配置下方代理或 API 反代地址。",
    fields: [
      { key: "bot_token", label: "Bot Token", required: true, sensitive: true, inputType: "password", placeholder: "例如：123456789:AAH..." },
      { key: "chat_id", label: "Chat ID", required: true, inputType: "text", placeholder: "个人、群组或频道 ID（如 -1001234567890）" },
      { key: "message_thread_id", label: "话题 Thread ID（选填）", inputType: "text", placeholder: "超级群开启 Topics 话题时填写数字 ID" },
      { key: "api_base", label: "API 地址（选填）", inputType: "url", placeholder: "https://api.telegram.org（可填自建反代）" },
      { key: "proxy", label: "网络代理（选填）", inputType: "text", full: true, placeholder: "http://127.0.0.1:7890 或 socks5://127.0.0.1:1080" },
      { key: "disable_notification", label: "静音推送", inputType: "switch", full: true, defaultValue: false, desc: "静默发送消息，不触发设备声音或震动" },
    ],
  },
};

let N_TYPE_FILTER = "";
let N_HISTORY_ITEMS = [];
let N_HISTORY_STATS = { total_24h: 0, ok_24h: 0, failed_24h: 0 };
let N_HISTORY_LOADED = false;

function nFieldId(prefix, key) { return `${prefix}-f-${key}`; }

function toggleSecretFieldVisibility(inputId, btn) {
  const input = $(inputId);
  if (!input) return;
  const reveal = input.type === "password";
  input.type = reveal ? "text" : "password";
  if (btn) {
    btn.setAttribute("aria-label", reveal ? "隐藏密钥" : "显示密钥");
    btn.title = reveal ? "隐藏密钥" : "显示密钥";
    btn.innerHTML = ic(reveal ? "i-eye-off" : "i-eye");
  }
}

function renderNotificationFormFields(prefix, type, config = {}, isEdit = false) {
  const meta = N_CHANNEL_META[type] || N_CHANNEL_META.feishu;
  const cfg = config && typeof config === "object" ? config : {};
  const parts = [];
  for (const field of meta.fields) {
    const id = nFieldId(prefix, field.key);
    const rawVal = cfg[field.key];
    const preserved = isEdit && field.sensitive && rawVal === N_MASK;
    const val = preserved ? "" : (rawVal !== undefined && rawVal !== null && rawVal !== "" ? rawVal : (isEdit ? "" : (field.defaultValue ?? "")));
    const showAttr = field.showWhen ? ` data-show-when="${esc(JSON.stringify(field.showWhen))}"` : "";
    const fullCls = field.full ? " is-full" : "";

    if (field.inputType === "switch") {
      const checked = typeof rawVal === "boolean" ? rawVal : (rawVal === undefined ? Boolean(field.defaultValue) : ["1", "true", "yes", "on"].includes(String(rawVal).toLowerCase()));
      parts.push(`
        <label class="switch-row n-field-item${fullCls}"${showAttr}>
          <input type="checkbox" id="${id}" data-nkey="${esc(field.key)}" ${checked ? "checked" : ""} onchange="onNotificationFieldChange('${prefix}')">
          <span class="switch-copy"><b>${esc(field.label)}</b><span>${esc(field.desc || "")}</span></span>
        </label>`);
      continue;
    }

    if (field.inputType === "select") {
      const current = String(val ?? field.defaultValue ?? "");
      const opts = (field.options || []).map(([ov, ol]) => `<option value="${esc(ov)}"${ov === current ? " selected" : ""}>${esc(ol)}</option>`).join("");
      parts.push(`
        <div class="form-field n-field-item${fullCls}"${showAttr}>
          <label for="${id}">${esc(field.label)}</label>
          <select id="${id}" data-nkey="${esc(field.key)}" onchange="onNotificationFieldChange('${prefix}')">${opts}</select>
          ${field.help ? `<div class="field-help">${esc(field.help)}</div>` : ""}
        </div>`);
      continue;
    }

    const reqMark = field.required ? ` <span class="n-req">*</span>` : "";
    const isSecretInput = field.inputType === "password" || field.sensitive;
    const effectiveType = field.inputType === "password" ? "password" : (field.inputType === "url" ? "url" : "text");
    const placeholder = preserved
      ? "已保存 · 留空不变，输入则替换"
      : (field.placeholder || "");
    const clearCtrl = preserved && field.clearable
      ? `<label class="n-clear-secret"><input type="checkbox" id="${id}-clear" data-clear-key="${esc(field.key)}" onchange="onNotificationFieldChange('${prefix}')"><span>清空原密钥</span></label>`
      : "";
    const badgeCtrl = preserved ? `<span class="n-saved-chip">已配置</span>` : "";
    const eyeBtn = field.inputType === "password"
      ? `<button type="button" class="ghost sm icon-only n-eye-btn" onclick="toggleSecretFieldVisibility('${id}', this)" aria-label="显示密钥" title="显示密钥">${ic("i-eye")}</button>`
      : "";

    parts.push(`
      <div class="form-field n-field-item${fullCls}"${showAttr}>
        <div class="n-field-label-row"><label for="${id}">${esc(field.label)}${reqMark}</label>${badgeCtrl}${clearCtrl}</div>
        <div class="${eyeBtn ? "n-secret-wrap" : ""}">
          <input id="${id}" type="${effectiveType}" data-nkey="${esc(field.key)}"${preserved ? ' data-preserved="1"' : ""}${field.required ? ' data-required="1"' : ""} autocomplete="${isSecretInput ? "new-password" : "off"}" value="${esc(String(val))}" placeholder="${esc(placeholder)}" oninput="onNotificationFieldChange('${prefix}', this)" onblur="onNotificationFieldChange('${prefix}', this)">
          ${eyeBtn}
        </div>
        ${field.help ? `<div class="field-help">${esc(field.help)}</div>` : ""}
      </div>`);
  }
  return `<div class="n-fields-grid">${parts.join("")}</div>`;
}

function updateNotificationConditionalFields(prefix) {
  const host = prefix === "add" ? $("n-fields-host") : $("ec-fields-host");
  if (!host) return;
  host.querySelectorAll("[data-show-when]").forEach(el => {
    try {
      const rule = JSON.parse(el.dataset.showWhen || "{}");
      const visible = Object.entries(rule).every(([k, expected]) => {
        const ctrl = $(nFieldId(prefix, k));
        return ctrl && String(ctrl.value) === String(expected);
      });
      el.hidden = !visible;
    } catch (_) {}
  });
}

function renderNotificationEventsPicker(prefix, events = ["*"]) {
  const normalized = Array.isArray(events) && events.length ? events : ["*"];
  const isAll = normalized.includes("*");
  const selectedSet = new Set(isAll ? N_EVENT_META.map(e => e.key) : normalized);
  return `
    <div class="n-events-panel" id="${prefix}-events-panel">
      <label class="switch-row n-events-all-row">
        <input type="checkbox" id="${prefix}-ev-all" ${isAll ? "checked" : ""} onchange="onNotificationAllEventsToggle('${prefix}')">
        <span class="switch-copy"><b>接收全部通知事件</b><span>关闭后可按需勾选该渠道订阅的具体事件类型</span></span>
      </label>
      <div class="n-events-custom" id="${prefix}-ev-custom" ${isAll ? "hidden" : ""}>
        <div class="n-events-preset-bar">
          <span class="mut">快捷预设：</span>
          <button type="button" class="ghost sm" onclick="applyNotificationEventPreset('${prefix}','alerts')">仅异常告警</button>
          <button type="button" class="ghost sm" onclick="applyNotificationEventPreset('${prefix}','publish')">发布相关</button>
          <button type="button" class="ghost sm" onclick="applyNotificationEventPreset('${prefix}','monitor')">监控采集</button>
          <button type="button" class="ghost sm" onclick="applyNotificationEventPreset('${prefix}','all')">全选</button>
        </div>
        <div class="n-event-chips">
          ${N_EVENT_META.map(ev => `
            <label class="n-event-chip${selectedSet.has(ev.key) ? " is-checked" : ""}">
              <input type="checkbox" data-nev="${esc(ev.key)}" ${selectedSet.has(ev.key) ? "checked" : ""} onchange="this.closest('.n-event-chip').classList.toggle('is-checked', this.checked)">
              <span>${esc(ev.label)}</span>
            </label>`).join("")}
        </div>
      </div>
    </div>`;
}

function onNotificationAllEventsToggle(prefix) {
  const allCb = $(`${prefix}-ev-all`);
  const box = $(`${prefix}-ev-custom`);
  if (!allCb || !box) return;
  box.hidden = allCb.checked;
}

function applyNotificationEventPreset(prefix, preset) {
  const presets = {
    alerts: ["account_invalid", "work_health", "work_growth", "publish_fail"],
    publish: ["publish_ok", "publish_fail"],
    monitor: ["new_work", "new_comment", "new_danmaku"],
    all: N_EVENT_META.map(e => e.key),
  };
  const wanted = new Set(presets[preset] || []);
  const box = $(`${prefix}-ev-custom`);
  if (!box) return;
  box.querySelectorAll("input[data-nev]").forEach(cb => {
    cb.checked = wanted.has(cb.dataset.nev);
    cb.closest(".n-event-chip")?.classList.toggle("is-checked", cb.checked);
  });
}

function readNotificationEvents(prefix) {
  const allCb = $(`${prefix}-ev-all`);
  if (!allCb || allCb.checked) return ["*"];
  const box = $(`${prefix}-ev-custom`);
  const picked = box ? [...box.querySelectorAll("input[data-nev]:checked")].map(cb => cb.dataset.nev) : [];
  return picked;
}

function collectNotificationFormConfig(prefix, type, isEdit = false) {
  const meta = N_CHANNEL_META[type] || N_CHANNEL_META.feishu;
  const config = {};
  for (const field of meta.fields) {
    const el = $(nFieldId(prefix, field.key));
    if (!el) continue;
    if (field.inputType === "switch") {
      config[field.key] = Boolean(el.checked);
      continue;
    }
    const val = String(el.value || "").trim();
    const clearCb = $(`${nFieldId(prefix, field.key)}-clear`);
    if (isEdit && el.dataset.preserved === "1") {
      if (clearCb && clearCb.checked) {
        config[field.key] = "";
      } else if (val) {
        config[field.key] = val;
      } else {
        config[field.key] = N_MASK;
      }
      continue;
    }
    if (val !== "") {
      config[field.key] = val;
    } else if (isEdit) {
      config[field.key] = "";
    }
  }
  return config;
}

function validateNotificationStructuredForm(prefix, type, isEdit = false) {
  const meta = N_CHANNEL_META[type] || N_CHANNEL_META.feishu;
  let firstBad = null;
  for (const field of meta.fields) {
    const el = $(nFieldId(prefix, field.key));
    if (!el || field.inputType === "switch" || field.inputType === "select") continue;
    const val = String(el.value || "").trim();
    const preserved = isEdit && el.dataset.preserved === "1";
    const clearCb = $(`${nFieldId(prefix, field.key)}-clear`);
    const effectiveEmpty = !val && (!preserved || (clearCb && clearCb.checked));
    let err = "";
    if (field.required && effectiveEmpty) {
      err = `请填写${field.label}`;
    } else if (val && field.inputType === "url") {
      try {
        const u = new URL(val);
        if (!/^https?:$/.test(u.protocol) || !u.hostname) err = "请输入以 http:// 或 https:// 开头的完整地址";
      } catch (_) {
        err = "请输入以 http:// 或 https:// 开头的完整地址";
      }
    } else if (val && field.key === "proxy") {
      try {
        const u = new URL(val);
        if (!/^(https?|socks5h?):$/.test(u.protocol) || !u.hostname) err = "代理须以 http://、https:// 或 socks5:// 开头";
      } catch (_) {
        err = "代理须以 http://、https:// 或 socks5:// 开头";
      }
    } else if (val && field.key === "message_thread_id" && !/^-?\d+$/.test(val)) {
      err = "话题 Thread ID 须为整数";
    }
    setFieldError(el, err);
    if (err && !firstBad) firstBad = { el, err };
  }
  if (firstBad) {
    firstBad.el.focus({ preventScroll: false });
    return { ok: false, error: firstBad.err, fieldId: firstBad.el.id };
  }
  const events = readNotificationEvents(prefix);
  if (!events.length) {
    return { ok: false, error: "请至少勾选 1 项订阅事件，或开启「接收全部通知事件」", fieldId: "" };
  }
  return { ok: true };
}

function syncNotificationFormToJson(prefix = "add") {
  updateNotificationConditionalFields(prefix);
  if (prefix !== "add") return;
  const type = $("n-type")?.value || "feishu";
  const cfg = collectNotificationFormConfig("add", type, false);
  const ta = $("n-config");
  if (ta) {
    ta.value = JSON.stringify(cfg, null, 2);
    setFieldError(ta, "");
  }
}

function syncJsonToNotificationForm(prefix = "add") {
  if (prefix !== "add") return;
  const ta = $("n-config");
  if (!ta) return;
  if (!validateNotificationConfig()) return;
  try {
    const parsed = JSON.parse(ta.value || "{}");
    const type = $("n-type")?.value || "feishu";
    const host = $("n-fields-host");
    if (host) {
      host.innerHTML = renderNotificationFormFields("add", type, parsed, false);
      enhanceAllSelects(host);
      updateNotificationConditionalFields("add");
    }
  } catch (_) {}
}

function onNotificationFieldChange(prefix, el = null) {
  if (el && el.getAttribute("aria-invalid") === "true") setFieldError(el, "");
  syncNotificationFormToJson(prefix);
}

function selectNotificationType(type) {
  const sel = $("n-type");
  if (!sel || !N_CHANNEL_META[type]) return;
  sel.value = type;
  onTypeChange();
}

function onTypeChange() {
  const type = ($("n-type")?.value || "feishu").toLowerCase();
  const meta = N_CHANNEL_META[type] || N_CHANNEL_META.feishu;
  document.querySelectorAll("#n-type-cards .n-type-card").forEach(btn => {
    const active = btn.dataset.ntype === type;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-checked", active ? "true" : "false");
  });
  if ($("n-type-guide-text")) $("n-type-guide-text").textContent = meta.guide;
  const host = $("n-fields-host");
  if (host) {
    host.innerHTML = renderNotificationFormFields("add", type, {}, false);
    enhanceAllSelects(host);
    updateNotificationConditionalFields("add");
  }
  const evHost = $("n-events-host");
  if (evHost && !evHost.dataset.ready) {
    evHost.innerHTML = renderNotificationEventsPicker("add", ["*"]);
    evHost.dataset.ready = "1";
  }
  syncNotificationFormToJson("add");
  if ($("n-msg")) $("n-msg").textContent = "";
}

async function testDraftChannel(mode = "add", btn = null, editCtx = null) {
  const isEdit = mode === "edit";
  const prefix = isEdit ? "ec" : "add";
  const type = isEdit ? (editCtx?.type || "feishu") : ($("n-type")?.value || "feishu");
  const check = validateNotificationStructuredForm(prefix, type, isEdit);
  if (!check.ok) {
    if (isEdit) uiEditorNotice(check.error, true);
    else if ($("n-msg")) $("n-msg").textContent = check.error;
    toast(check.error, "err");
    return;
  }
  const config = collectNotificationFormConfig(prefix, type, isEdit);
  const payload = { type, config };
  if (isEdit && editCtx?.id) payload.channel_id = editCtx.id;
  const trigger = btn || evtBtn();
  if (isEdit) uiEditorNotice("正在发送测试通知，请稍候…");
  else if ($("n-msg")) $("n-msg").textContent = "正在测试连通性…";
  await withBusy(trigger, "测试中", async () => {
    try {
      const r = await api("/api/notifications/test-draft", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const text = r.ok
        ? `测试发送成功 ✓（${r.latency_ms || 0}ms）`
        : `测试失败：${r.detail || "请检查配置与安全设置"}`;
      if (isEdit) uiEditorNotice(text, !r.ok);
      else if ($("n-msg")) $("n-msg").textContent = text;
      toast(text, r.ok ? "ok" : "err", r.ok ? 3500 : 6500);
    } catch (e) {
      const text = "测试失败：" + e.message;
      if (isEdit) uiEditorNotice(text, true);
      else if ($("n-msg")) $("n-msg").textContent = text;
      toast(text, "err", 6500);
    }
  });
}

async function addChannel() {
  const type = $("n-type")?.value || "feishu";
  const check = validateNotificationStructuredForm("add", type, false);
  if (!check.ok) {
    $("n-msg").textContent = check.error;
    toast(check.error, "err");
    return;
  }
  const config = collectNotificationFormConfig("add", type, false);
  const events = readNotificationEvents("add");
  $("n-msg").textContent = "添加中…";
  await withBusy(evtBtn(), "添加中", async () => {
    try {
      await api("/api/notifications", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: $("n-name").value.trim(),
          type,
          config,
          events,
        }),
      });
      $("n-name").value = "";
      onTypeChange();
      if ($("n-events-host")) {
        $("n-events-host").innerHTML = renderNotificationEventsPicker("add", ["*"]);
      }
      if ($("n-json-details")) $("n-json-details").open = false;
      $("n-msg").textContent = "";
      toast("通知渠道已添加", "ok");
      globalThis.CreatorHubWorkbench?.completed?.("notifications");
      refreshChannels();
    } catch (e) {
      $("n-msg").textContent = "失败: " + e.message;
      toast("添加失败:" + e.message, "err", 6000);
    }
  });
}

function fmtRelativeNotifyTime(iso) {
  if (!iso) return "";
  const text = /[zZ]$|[+-]\d\d:\d\d$/.test(String(iso)) ? String(iso) : `${iso}Z`;
  const ms = Date.now() - new Date(text).getTime();
  if (!Number.isFinite(ms)) return "";
  if (ms < 60000) return "刚刚";
  if (ms < 3600000) return `${Math.floor(ms / 60000)} 分钟前`;
  if (ms < 86400000) return `${Math.floor(ms / 3600000)} 小时前`;
  return `${Math.floor(ms / 86400000)} 天前`;
}

function renderNotificationStats() {
  const host = $("n-stats");
  if (!host) return;
  const total = CHANNELS.length;
  const enabled = CHANNELS.filter(c => c.enabled).length;
  const feishuCount = CHANNELS.filter(c => c.type === "feishu").length;
  const st = N_HISTORY_STATS || { total_24h: 0, ok_24h: 0, failed_24h: 0 };
  const rate = st.total_24h > 0 ? Math.round((st.ok_24h / st.total_24h) * 100) : null;
  const typeSet = new Set(CHANNELS.map(c => c.type));
  const totalTypes = Object.keys(N_CHANNEL_META).length;
  host.innerHTML = `
    <div class="n-kpi-card">
      <span class="n-kpi-label">已启用渠道</span>
      <div class="n-kpi-val num"><b>${enabled}</b><span class="mut">/ ${total}</span></div>
      <span class="n-kpi-sub">${feishuCount ? `含 ${feishuCount} 个飞书机器人` : "支持飞书 · 钉钉 · 企微 · Bark · TG"}</span>
    </div>
    <div class="n-kpi-card">
      <span class="n-kpi-label">近 24 小时推送</span>
      <div class="n-kpi-val num"><b>${st.total_24h || 0}</b><span class="mut">次</span></div>
      <span class="n-kpi-sub">${rate !== null ? `成功率 ${rate}%${st.failed_24h ? ` · ${st.failed_24h} 次失败` : ""}` : "暂无近 24 小时投递记录"}</span>
    </div>
    <div class="n-kpi-card">
      <span class="n-kpi-label">接入渠道类型</span>
      <div class="n-kpi-val num"><b>${typeSet.size}</b><span class="mut">/ ${totalTypes} 种</span></div>
      <span class="n-kpi-sub">${typeSet.size ? [...typeSet].map(t => N_CHANNEL_META[t]?.label || t).join(" · ") : "点击右上角添加渠道"}</span>
    </div>`;
}

const N_PAGERS = {
  channels: { prefix: "n-chan", page: 1, size: 10, total: 0, showSinglePage: false, render: () => renderChannelRows() },
  history:  { prefix: "n-hist", page: 1, size: 10, total: 0, showSinglePage: true,  render: () => renderNotificationHistoryRows() },
  whSubs:   { prefix: "wh-sub", page: 1, size: 10, total: 0, showSinglePage: false, render: () => renderWebhookSubRows() },
  whEvents: { prefix: "wh-ev",  page: 1, size: 10, total: 0, showSinglePage: true,  render: () => renderWebhookEventRows() },
};

function nPagerSlice(key, rows) {
  const st = N_PAGERS[key];
  if (!st) return rows;
  const total = rows.length;
  const pages = Math.max(1, Math.ceil(total / st.size));
  if (st.page > pages) st.page = pages;
  if (st.page < 1) st.page = 1;
  st.total = total;
  const start = (st.page - 1) * st.size;
  const pageRows = rows.slice(start, start + st.size);

  const p = st.prefix;
  const pager = $(`${p}-pager`);
  if (pager) {
    const info = $(`${p}-page-info`);
    const input = $(`${p}-page-input`);
    const sizeSel = $(`${p}-page-size`);
    if (info) info.textContent = `第 ${st.page} / ${pages} 页 · 共 ${fmtNum(total)} 条`;
    if (input) { input.value = String(st.page); input.max = String(pages); }
    if (sizeSel && sizeSel.value !== String(st.size)) {
      sizeSel.value = String(st.size);
      sizeSel._csSync?.();
    }
    const first = $(`${p}-first`), prev = $(`${p}-prev`), next = $(`${p}-next`), last = $(`${p}-last`);
    if (first) first.disabled = st.page <= 1;
    if (prev) prev.disabled = st.page <= 1;
    if (next) next.disabled = st.page >= pages;
    if (last) last.disabled = st.page >= pages;
    pager.hidden = st.showSinglePage ? total === 0 : total <= st.size;
  }
  return pageRows;
}

function nPagerGo(key, page) {
  const st = N_PAGERS[key];
  if (!st) return;
  const pages = Math.max(1, Math.ceil(st.total / st.size));
  const target = page <= 0 ? pages : Math.min(pages, Math.max(1, Math.round(Number(page) || 1)));
  if (target === st.page) return;
  st.page = target;
  st.render();
}
function nPagerStep(key, delta) { const st = N_PAGERS[key]; if (st) nPagerGo(key, st.page + Number(delta || 0)); }
function nPagerJump(key) {
  const st = N_PAGERS[key];
  if (!st) return;
  const input = $(`${st.prefix}-page-input`);
  const val = input ? Number(input.value) : 1;
  if (!Number.isFinite(val) || val < 1) { if (input) input.value = String(st.page); return; }
  nPagerGo(key, val);
}
function nPagerKey(key, event) { if (event && event.key === "Enter") { event.preventDefault(); nPagerJump(key); } }
function nPagerSetSize(key) {
  const st = N_PAGERS[key];
  if (!st) return;
  const sel = $(`${st.prefix}-page-size`);
  const val = Number(sel?.value || 10);
  st.size = [10, 20, 50].includes(val) ? val : 10;
  st.page = 1;
  st.render();
}

function bindChannelSearchPager() {
  const input = $("wb-channel-search");
  if (!input || input.dataset.nPagerBound) return;
  input.dataset.nPagerBound = "1";
  input.addEventListener("input", () => {
    N_PAGERS.channels.page = 1;
    renderChannelRows();
  });
}

function setNotificationTypeFilter(type) {
  N_TYPE_FILTER = type || "";
  N_PAGERS.channels.page = 1;
  document.querySelectorAll("#n-type-filter .n-filter-pill").forEach(btn => {
    btn.classList.toggle("active", (btn.dataset.filter || "") === N_TYPE_FILTER);
  });
  renderChannelRows();
}

function renderChannelEventBadges(events) {
  const list = Array.isArray(events) && events.length ? events : ["*"];
  if (list.includes("*")) {
    return `<span class="meta-chip n-ev-all">全部事件</span>`;
  }
  const head = list.slice(0, 2).map(k => `<span class="meta-chip">${esc(N_EVENT_LABEL[k] || k)}</span>`).join("");
  const rest = list.length > 2
    ? `<span class="meta-chip" title="${esc(list.slice(2).map(k => N_EVENT_LABEL[k] || k).join("、"))}">+${list.length - 2}</span>`
    : "";
  return `<div class="n-chip-wrap">${head}${rest}</div>`;
}

function renderChannelHealthCell(c) {
  if (!c.last_status) {
    return `<span class="mut n-health-idle">尚未推送</span>`;
  }
  const ago = fmtRelativeNotifyTime(c.last_sent_at);
  if (c.last_status === "ok") {
    return `<div class="n-health ok"><span class="n-health-dot"></span><span>正常${ago ? ` · ${esc(ago)}` : ""}</span></div>`;
  }
  const errText = c.last_error || "上次推送失败";
  return `<div class="n-health failed" title="${esc(errText)}"><span class="n-health-dot"></span><span>上次失败${ago ? ` · ${esc(ago)}` : ""}</span></div>
    <div class="n-health-err mut" title="${esc(errText)}">${esc(errText.slice(0, 48))}</div>`;
}

function renderChannelRows() {
  bindChannelSearchPager();
  const tbody = $("n-table")?.querySelector("tbody");
  if (!tbody) return;
  const query = ($("wb-channel-search")?.value || "").trim().toLocaleLowerCase();
  const filtered = CHANNELS.filter(c => {
    if (N_TYPE_FILTER && c.type !== N_TYPE_FILTER) return false;
    if (!query) return true;
    const meta = N_CHANNEL_META[c.type] || {};
    const hay = [c.name, c.type, meta.label, meta.fullLabel, ...(c.summary_tags || [])]
      .filter(Boolean).join(" ").toLocaleLowerCase();
    return hay.includes(query);
  });
  const rows = nPagerSlice("channels", filtered);
  tbody.innerHTML = rows.map(c => {
    const meta = N_CHANNEL_META[c.type] || { label: c.type, badge: "N", tone: "default" };
    const tags = Array.isArray(c.summary_tags) ? c.summary_tags : [];
    const tagHtml = tags.length
      ? `<div class="n-summary-tags">${tags.map(t => `<span class="n-summary-tag">${esc(t)}</span>`).join("")}</div>`
      : "";
    return `<tr>
      <td>
        <div class="n-chan-cell">
          <span class="n-type-badge is-${esc(meta.tone)} sm" aria-hidden="true">${esc(meta.badge)}</span>
          <div class="n-chan-info">
            <div class="n-chan-title"><b>${esc(c.name || meta.fullLabel || c.type)}</b><span class="n-type-tag is-${esc(meta.tone)}">${esc(meta.label)}</span></div>
            ${tagHtml}
          </div>
        </div>
      </td>
      <td>${renderChannelEventBadges(c.events)}</td>
      <td class="num">${renderChannelHealthCell(c)}</td>
      <td><span class="pill ${c.enabled ? "active" : "invalid"}">${c.enabled ? "启用" : "停用"}</span></td>
      <td class="acttd">
        <button type="button" class="ghost sm" onclick="testChannel(${c.id}, this)">测试</button>
        <button type="button" class="ghost sm" onclick="editChannel(${c.id})">编辑</button>
        <button type="button" class="ghost sm" onclick="toggleChannel(${c.id}, ${!c.enabled})">${c.enabled ? "停用" : "启用"}</button>
        <button type="button" class="ghost sm danger" onclick="delChannel(${c.id})">${ic("i-trash")}删除</button>
      </td>
    </tr>`;
  }).join("") || empty(
    5,
    N_TYPE_FILTER ? `暂无${N_CHANNEL_META[N_TYPE_FILTER]?.label || ""}通知渠道` : "还没有通知渠道",
    "i-bell",
    "配置飞书、钉钉、企业微信、Bark 或 Telegram，按事件接收新作品、评论、发布与账号告警。",
    "notifications",
  );
  renderNotificationStats();
}

async function refreshChannels() {
  const cs = await api("/api/notifications");
  CHANNELS = Array.isArray(cs) ? cs : [];
  if (typeof syncMonitorNotifyEditors === "function") syncMonitorNotifyEditors(true);
  renderChannelRows();
  if (!N_HISTORY_LOADED) refreshNotificationHistory(true);
}

function onNotificationHistoryFilterChange() {
  N_PAGERS.history.page = 1;
  refreshNotificationHistory();
}

function renderNotificationHistoryRows() {
  const tbody = $("n-history-table")?.querySelector("tbody");
  if (!tbody) return;
  if ($("n-hist-count")) $("n-hist-count").textContent = `共 ${N_HISTORY_ITEMS.length} 条记录`;
  const pageRows = nPagerSlice("history", N_HISTORY_ITEMS);
  tbody.innerHTML = pageRows.map(row => {
    const meta = N_CHANNEL_META[row.channel_type] || { label: row.channel_type, badge: "N", tone: "default" };
    const preview = (row.body_preview || "").replace(/\s+/g, " ").trim();
    return `<tr>
      <td class="num mut" title="${esc(fmtShareHistoryTime(row.created_at))}">${esc(fmtRelativeNotifyTime(row.created_at) || fmtShareHistoryTime(row.created_at))}</td>
      <td>
        <div class="n-hist-chan">
          <span class="n-type-badge is-${esc(meta.tone)} xs" aria-hidden="true">${esc(meta.badge)}</span>
          <span>${esc(row.channel_name || meta.label)}</span>
        </div>
      </td>
      <td><span class="meta-chip">${esc(row.event_label || N_EVENT_LABEL[row.event_type] || row.event_type)}</span></td>
      <td class="wrap n-hist-content">
        <div class="n-hist-title">${esc(row.title || "通知")}</div>
        ${preview ? `<div class="mut n-hist-preview" title="${esc(row.body_preview || "")}">${esc(preview.slice(0, 90))}</div>` : ""}
      </td>
      <td class="num">
        <div class="n-hist-res">
          <span class="pill ${row.ok ? "active" : "invalid"}">${row.ok ? "成功" : "失败"}</span>
          <span class="mut">${Number(row.latency_ms || 0)}ms</span>
        </div>
        ${!row.ok && row.detail ? `<div class="n-health-err mut" title="${esc(row.detail)}">${esc(row.detail.slice(0, 64))}</div>` : ""}
      </td>
      <td class="acttd">
        ${row.channel_id ? `<button type="button" class="ghost sm" onclick="resendNotificationLog(${row.id}, this)">${ic("i-refresh")}重发</button>` : `<span class="mut">—</span>`}
      </td>
    </tr>`;
  }).join("") || empty(6, "还没有推送记录", "i-clock", "触发监控提醒、发布通知或点击「测试」后，投递记录会自动显示在这里。");
}

async function refreshNotificationHistory(quiet = false) {
  const status = $("n-hist-status")?.value || "";
  const eventType = $("n-hist-event")?.value || "";
  const params = new URLSearchParams({ limit: "300" });
  if (status) params.set("status", status);
  if (eventType) params.set("event_type", eventType);
  try {
    const data = await api("/api/notifications/history?" + params.toString());
    N_HISTORY_LOADED = true;
    N_HISTORY_ITEMS = Array.isArray(data?.items) ? data.items : [];
    N_HISTORY_STATS = data?.stats || N_HISTORY_STATS;
    renderNotificationStats();
    renderNotificationHistoryRows();
  } catch (e) {
    if (!quiet) toast("加载推送记录失败：" + e.message, "err");
  }
}

async function resendNotificationLog(logId, btn = null) {
  const trigger = btn || evtBtn();
  await withBusy(trigger, "重发中", async () => {
    try {
      const r = await api(`/api/notifications/history/${logId}/resend`, { method: "POST" });
      toast(r.ok ? `已重新推送 ✓（${r.latency_ms || 0}ms）` : `重发失败：${r.detail || ""}`, r.ok ? "ok" : "err", r.ok ? 3000 : 6000);
      await Promise.all([refreshNotificationHistory(true), refreshChannels()]);
    } catch (e) {
      toast("重发失败：" + e.message, "err");
    }
  });
}

async function clearNotificationHistory() {
  if (!await uiConfirm({ title: "清空推送记录", message: "清空所有历史通知投递记录？不会影响已配置的通知渠道。", okText: "清空", danger: true })) return;
  try {
    await api("/api/notifications/history", { method: "DELETE" });
    toast("推送记录已清空", "ok");
    await refreshNotificationHistory(true);
  } catch (e) {
    toast("清空失败：" + e.message, "err");
  }
}

// ─── Webhook 事件中心（签名回调 / 通配符订阅 / 自定义请求头 / 连通性测试 / 载荷检视）───
const WH_EVENT_META = [
  { key: "account.operation", label: "账号执行日志", group: "账号与风控" },
  { key: "account.invalid", label: "账号登录失效", group: "账号与风控" },
  { key: "publish.completed", label: "发布成功 / 草稿", group: "发布与作品" },
  { key: "publish.failed", label: "发布失败 / 待核对", group: "发布与作品" },
  { key: "work.health_alert", label: "作品异常 / 0播告警", group: "发布与作品" },
  { key: "work.growth_alert", label: "作品增长预警", group: "发布与作品" },
  { key: "monitor.new_work", label: "主页新作品", group: "监控采集" },
  { key: "monitor.new_comment", label: "评论监控新评论", group: "监控采集" },
  { key: "monitor.new_danmaku", label: "弹幕监控新弹幕", group: "监控采集" },
  { key: "group.members.changed", label: "群成员变化", group: "社群与直播" },
  { key: "live.lead.created", label: "新增直播线索", group: "社群与直播" },
  { key: "live.lead.updated", label: "直播线索更新", group: "社群与直播" },
];
const WH_EVENT_LABEL = Object.fromEntries([
  ...WH_EVENT_META.map(item => [item.key, item.label]),
  ["webhook.test", "连通性测试"],
]);
const WH_KNOWN_EVENT_KEYS = new Set(WH_EVENT_META.map(item => item.key));

let WEBHOOK_EVENTS_CACHE = [];
let WEBHOOK_STATS_CACHE = { total_24h: 0, delivered_24h: 0, failed_24h: 0, skipped_24h: 0, pending_total: 0, failed_total: 0 };

function copyPlainText(text, okMsg = "已复制到剪贴板") {
  const value = String(text || "");
  if (!value) { toast("没有可复制的内容", "err"); return; }
  navigator.clipboard.writeText(value).then(
    () => toast(okMsg, "ok", 2000),
    () => toast("复制失败，请手动复制", "err"),
  );
}

function generateWebhookSecret() {
  const bytes = new Uint8Array(24);
  if (window.crypto && window.crypto.getRandomValues) {
    window.crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256);
  }
  const hex = [...bytes].map(b => b.toString(16).padStart(2, "0")).join("");
  const secret = "whsec_" + hex;
  const input = $("whm-secret");
  if (input) {
    input.value = secret;
    input.type = "text";
    const eyeBtn = $("whm-secret-eye");
    if (eyeBtn) {
      eyeBtn.setAttribute("aria-label", "隐藏密钥");
      eyeBtn.title = "隐藏密钥";
      eyeBtn.innerHTML = ic("i-eye-off");
    }
    const clearCb = $("whm-clear-secret");
    if (clearCb) clearCb.checked = false;
    input.focus();
    input.select();
  }
  toast("已生成新签名密钥，请及时保存并复制到接收端", "ok", 3500);
}

function renderWebhookStats() {
  const host = $("wh-stats");
  if (!host) return;
  const total = WEBHOOKS.length;
  const enabled = WEBHOOKS.filter(w => w.enabled).length;
  const signed = WEBHOOKS.filter(w => w.secret_configured).length;
  const st = WEBHOOK_STATS_CACHE || {};
  const queueBad = Number(st.pending_total || 0) + Number(st.failed_total || 0);
  host.innerHTML = `
    <div class="n-kpi-card">
      <span class="n-kpi-label">已启用订阅</span>
      <div class="n-kpi-val num"><b>${enabled}</b><span class="mut">/ ${total}</span></div>
      <span class="n-kpi-sub">${total ? `其中 ${signed} 个已配置 HMAC-SHA256 加签` : "点击右上角添加 Webhook 订阅"}</span>
    </div>
    <div class="n-kpi-card">
      <span class="n-kpi-label">近 24 小时事件</span>
      <div class="n-kpi-val num"><b>${Number(st.total_24h || 0)}</b><span class="mut">条</span></div>
      <span class="n-kpi-sub">已投递 ${Number(st.delivered_24h || 0)} · 跳过 ${Number(st.skipped_24h || 0)}${st.failed_24h ? ` · 失败 ${st.failed_24h}` : ""}</span>
    </div>
    <div class="n-kpi-card">
      <span class="n-kpi-label">待投递 / 异常队列</span>
      <div class="n-kpi-val num"><b>${queueBad}</b><span class="mut">条</span></div>
      <span class="n-kpi-sub">${queueBad ? `待投递 ${st.pending_total || 0} · 失败/部分 ${st.failed_total || 0}` : "后台每 15 秒自动巡检投递"}</span>
    </div>`;
}

function renderWebhookEventChips(eventTypes) {
  const list = Array.isArray(eventTypes) && eventTypes.length ? eventTypes : ["*"];
  if (list.includes("*")) return `<span class="meta-chip n-ev-all">全部事件 (*)</span>`;
  const head = list.slice(0, 2).map(ev => {
    const label = WH_EVENT_LABEL[ev];
    return `<span class="meta-chip" title="${esc(ev)}">${esc(label || ev)}</span>`;
  }).join("");
  const rest = list.length > 2
    ? `<span class="meta-chip" title="${esc(list.slice(2).map(ev => WH_EVENT_LABEL[ev] ? `${WH_EVENT_LABEL[ev]} (${ev})` : ev).join("、"))}">+${list.length - 2}</span>`
    : "";
  return `<div class="n-chip-wrap">${head}${rest}</div>`;
}

function renderWebhookHealthCell(row) {
  if (!row.last_status) return `<span class="mut n-health-idle">尚未投递</span>`;
  const ago = fmtRelativeNotifyTime(row.last_sent_at);
  const code = Number(row.last_status_code || 0);
  const codeText = code > 0 ? `HTTP ${code}` : (row.last_status === "ok" ? "成功" : "网络异常");
  if (row.last_status === "ok") {
    return `<div class="n-health ok"><span class="n-health-dot"></span><span>${esc(codeText)}${ago ? ` · ${esc(ago)}` : ""}</span></div>`;
  }
  const errText = row.last_error || codeText;
  return `<div class="n-health failed" title="${esc(errText)}"><span class="n-health-dot"></span><span>${esc(codeText)}${ago ? ` · ${esc(ago)}` : ""}</span></div>
    <div class="n-health-err mut" title="${esc(errText)}">${esc(errText.slice(0, 48))}</div>`;
}

async function fetchWebhookStatsSafe(fallbackEvents = []) {
  try {
    const resp = await fetch("/api/webhooks/stats", { credentials: "same-origin" });
    if (resp.ok) return await resp.json();
  } catch (_) {}
  const cutoff = Date.now() - 86400000;
  let total24 = 0, delivered24 = 0, failed24 = 0, skipped24 = 0, pendingTotal = 0, failedTotal = 0;
  for (const row of fallbackEvents) {
    const st = (row.status === "delivered" && Number(row.delivered_count || 0) === 0) ? "skipped" : row.status;
    if (st === "pending") pendingTotal++;
    if (st === "failed" || st === "partial") failedTotal++;
    const tsText = row.created_at && !/[zZ]$|[+-]\d\d:\d\d$/.test(String(row.created_at)) ? `${row.created_at}Z` : row.created_at;
    const ms = tsText ? new Date(tsText).getTime() : 0;
    if (ms >= cutoff) {
      total24++;
      if (st === "delivered") delivered24++;
      else if (st === "skipped") skipped24++;
      else if (st === "failed" || st === "partial") failed24++;
    }
  }
  return { total_24h: total24, delivered_24h: delivered24, failed_24h: failed24, skipped_24h: skipped24, pending_total: pendingTotal, failed_total: failedTotal };
}

function onWebhookEventFilterChange() {
  N_PAGERS.whEvents.page = 1;
  refreshWebhooks();
}

function renderWebhookSubRows() {
  const tbody = $("wh-table");
  if (!tbody) return;
  const pageRows = nPagerSlice("whSubs", WEBHOOKS);
  tbody.innerHTML = pageRows.map(row => {
    const tags = [
      row.secret_configured ? "HMAC-SHA256" : "未加签",
      row.headers_count ? `${row.headers_count} 个自定义头` : "",
      Number(row.timeout_seconds || 10) !== 10 ? `超时 ${row.timeout_seconds}s` : "",
    ].filter(Boolean);
    return `<tr>
      <td>
        <div class="wh-sub-cell">
          <div class="n-chan-title">
            <b>${esc(row.name || "Webhook")}</b>
            ${tags.map(t => `<span class="n-summary-tag">${esc(t)}</span>`).join("")}
          </div>
          <div class="wh-url-line">
            <code title="${esc(row.url)}">${esc(row.url)}</code>
            <button type="button" class="ghost sm icon-only wh-copy-btn" onclick="copyPlainText(${jsArg(row.url)}, 'Webhook 地址已复制')" aria-label="复制地址" title="复制地址">${ic("i-copy")}</button>
          </div>
        </div>
      </td>
      <td>${renderWebhookEventChips(row.event_types)}</td>
      <td class="num">${renderWebhookHealthCell(row)}</td>
      <td><span class="pill ${row.enabled ? "active" : "invalid"}">${row.enabled ? "启用" : "停用"}</span></td>
      <td class="acttd">
        <button type="button" class="ghost sm" onclick="testWebhook(${row.id}, this)">测试</button>
        <button type="button" class="ghost sm" onclick="openWebhookModal(${row.id})">编辑</button>
        <button type="button" class="ghost sm" onclick="toggleWebhook(${row.id},${!row.enabled})">${row.enabled ? "停用" : "启用"}</button>
        <button type="button" class="ghost sm danger" onclick="deleteWebhook(${row.id})">${ic("i-trash")}删除</button>
      </td>
    </tr>`;
  }).join("") || empty(5, "还没有 Webhook 订阅", "i-bolt", "点击右上角「添加订阅」，接入 CRM、n8n、Zapier 或自建回调服务。");
}

function renderWebhookEventRows() {
  const tbody = $("wh-event-table");
  if (!tbody) return;
  if ($("wh-ev-count")) $("wh-ev-count").textContent = `共 ${WEBHOOK_EVENTS_CACHE.length} 条事件`;
  const whSt = {
    delivered: { label: "已投递", cls: "active" },
    failed: { label: "投递失败", cls: "invalid" },
    partial: { label: "部分成功", cls: "pending" },
    pending: { label: "待投递", cls: "pending" },
    skipped: { label: "无订阅跳过", cls: "skipped" },
  };
  const pageRows = nPagerSlice("whEvents", WEBHOOK_EVENTS_CACHE);
  tbody.innerHTML = pageRows.map(row => {
    const st = whSt[row.status] || { label: row.status, cls: "pending" };
    const label = row.event_label || WH_EVENT_LABEL[row.event_type] || "";
    const hasDistinctLabel = label && label !== row.event_type;
    return `<tr>
      <td>
        <div class="wh-ev-type">
          <b>${esc(hasDistinctLabel ? label : row.event_type)}</b>
          ${hasDistinctLabel ? `<code class="mut">${esc(row.event_type)}</code>` : ""}
        </div>
      </td>
      <td>${esc([row.aggregate_type, row.aggregate_id].filter(Boolean).join(" / ") || "—")}</td>
      <td>
        <span class="pill ${st.cls}">${esc(st.label)}</span>
        ${row.last_error ? `<div class="n-health-err mut" title="${esc(row.last_error)}">${esc(row.last_error.slice(0, 80))}</div>` : ""}
      </td>
      <td class="num">${Number(row.delivered_count || 0)} 成功 / ${Number(row.attempts || 0)} 次</td>
      <td class="num mut" title="${esc(fmtShareHistoryTime(row.created_at))}">${esc(fmtRelativeNotifyTime(row.created_at) || collectionDate(row.created_at))}</td>
      <td class="acttd">
        <button type="button" class="ghost sm" onclick="inspectWebhookEvent(${row.id})">详情</button>
        <button type="button" class="ghost sm" onclick="dispatchWebhookEvent(${row.id}, this)">${ic("i-play")}重投</button>
      </td>
    </tr>`;
  }).join("") || empty(6, "没有匹配的事件记录", "i-inbox", "业务事件触发后会显示在这里，可随时查看载荷并重投。");
}

async function refreshWebhooks() {
  if (!$("wh-table")) return;
  const status = $("wh-ev-status")?.value || "";
  const eventType = $("wh-ev-type")?.value || "";
  const params = new URLSearchParams({ limit: "500" });
  if (status) params.set("status", status);
  if (eventType) params.set("event_type", eventType);
  try {
    const [subscriptions, events] = await Promise.all([
      api("/api/webhooks"),
      api("/api/webhook-events?" + params.toString()),
    ]);
    WEBHOOKS = Array.isArray(subscriptions) ? subscriptions : [];
    const normalizedEvents = (Array.isArray(events) ? events : []).map(row => ({
      ...row,
      status: (row.status === "delivered" && Number(row.delivered_count || 0) === 0) ? "skipped" : row.status,
    }));
    WEBHOOK_EVENTS_CACHE = normalizedEvents.filter(row => {
      if (status && row.status !== status) return false;
      if (eventType && row.event_type !== eventType) return false;
      return true;
    });
    WEBHOOK_STATS_CACHE = await fetchWebhookStatsSafe(normalizedEvents);
    renderWebhookStats();
    renderWebhookSubRows();
    renderWebhookEventRows();
  } catch (e) { toast("Webhook 事件中心加载失败：" + e.message, "err"); }
}

function webhookHeaderRowHtml(key = "", val = "", preserved = false) {
  return `
    <div class="wh-hdr-row">
      <input type="text" class="wh-hdr-key" value="${esc(key)}" placeholder="Header 名称，如 Authorization" maxlength="64" autocomplete="off">
      <input type="text" class="wh-hdr-val" value="${preserved ? "" : esc(val)}"${preserved ? ' data-preserved="1"' : ""} placeholder="${preserved ? "已保存 · 留空不变，输入则替换" : "Header 值，如 Bearer xxx"}" maxlength="1000" autocomplete="new-password">
      <button type="button" class="ghost sm icon-only danger" onclick="this.closest('.wh-hdr-row').remove()" aria-label="移除请求头" title="移除请求头">${ic("i-x")}</button>
    </div>`;
}

function addWebhookHeaderRow(key = "", val = "", preserved = false) {
  const list = $("whm-headers-list");
  if (!list) return;
  if (list.querySelectorAll(".wh-hdr-row").length >= 12) {
    toast("自定义请求头最多配置 12 项", "err");
    return;
  }
  list.insertAdjacentHTML("beforeend", webhookHeaderRowHtml(key, val, preserved));
}

function renderWebhookEventsPicker(eventTypes = ["*"]) {
  const list = Array.isArray(eventTypes) && eventTypes.length ? eventTypes : ["*"];
  const isAll = list.includes("*");
  const selected = new Set(isAll ? WH_EVENT_META.map(e => e.key) : list.filter(k => WH_KNOWN_EVENT_KEYS.has(k)));
  const customPatterns = isAll ? [] : list.filter(k => k !== "*" && !WH_KNOWN_EVENT_KEYS.has(k));
  const groups = [...new Set(WH_EVENT_META.map(e => e.group))];
  return `
    <div class="n-events-panel" id="whm-events-panel">
      <label class="switch-row n-events-all-row">
        <input type="checkbox" id="whm-ev-all" ${isAll ? "checked" : ""} onchange="$('whm-ev-custom').hidden = this.checked">
        <span class="switch-copy"><b>订阅全部业务事件 (*)</b><span>关闭后可按模块勾选具体事件，或填写通配符（如 <code>live.*</code>、<code>publish.*</code>）</span></span>
      </label>
      <div class="n-events-custom" id="whm-ev-custom" ${isAll ? "hidden" : ""}>
        <div class="n-events-preset-bar">
          <span class="mut">快捷预设：</span>
          <button type="button" class="ghost sm" onclick="applyWebhookEventPreset('alerts')">核心异常告警</button>
          <button type="button" class="ghost sm" onclick="applyWebhookEventPreset('publish')">发布与监控</button>
          <button type="button" class="ghost sm" onclick="applyWebhookEventPreset('crm')">直播与社群</button>
          <button type="button" class="ghost sm" onclick="applyWebhookEventPreset('all')">全选</button>
        </div>
        ${groups.map(group => `
          <div class="wh-ev-group">
            <div class="wh-ev-group-title">${esc(group)}</div>
            <div class="n-event-chips">
              ${WH_EVENT_META.filter(e => e.group === group).map(ev => `
                <label class="n-event-chip${selected.has(ev.key) ? " is-checked" : ""}" title="${esc(ev.key)}">
                  <input type="checkbox" data-whev="${esc(ev.key)}" ${selected.has(ev.key) ? "checked" : ""} onchange="this.closest('.n-event-chip').classList.toggle('is-checked', this.checked)">
                  <span>${esc(ev.label)}</span>
                </label>`).join("")}
            </div>
          </div>`).join("")}
        <div class="form-field" style="margin-top:4px">
          <label for="whm-custom-events">自定义事件或通配符（选填，逗号分隔）</label>
          <input id="whm-custom-events" value="${esc(customPatterns.join(", "))}" placeholder="例如：live.*, publish.*, custom.event">
        </div>
      </div>
    </div>`;
}

function applyWebhookEventPreset(preset) {
  const presets = {
    alerts: ["account.invalid", "publish.failed", "work.health_alert", "work.growth_alert"],
    publish: ["publish.completed", "publish.failed", "monitor.new_work", "monitor.new_comment", "monitor.new_danmaku"],
    crm: ["live.lead.created", "live.lead.updated", "group.members.changed"],
    all: WH_EVENT_META.map(e => e.key),
  };
  const wanted = new Set(presets[preset] || []);
  const box = $("whm-ev-custom");
  if (!box) return;
  box.querySelectorAll("input[data-whev]").forEach(cb => {
    cb.checked = wanted.has(cb.dataset.whev);
    cb.closest(".n-event-chip")?.classList.toggle("is-checked", cb.checked);
  });
}

function collectWebhookModalData(isEdit, existing) {
  const name = ($("whm-name")?.value || "").trim();
  const url = ($("whm-url")?.value || "").trim();
  const secretRaw = $("whm-secret")?.value || "";
  const clearSecret = Boolean($("whm-clear-secret")?.checked);
  const timeout = Math.max(3, Math.min(30, Math.round(Number($("whm-timeout")?.value || 10)) || 10));

  let eventTypes = ["*"];
  if (!$("whm-ev-all")?.checked) {
    const picked = [...document.querySelectorAll("#whm-ev-custom input[data-whev]:checked")].map(cb => cb.dataset.whev);
    const custom = ($("whm-custom-events")?.value || "").replace(/，/g, ",").split(",").map(s => s.trim()).filter(Boolean);
    eventTypes = [...new Set([...picked, ...custom])];
  }

  const headers = {};
  document.querySelectorAll("#whm-headers-list .wh-hdr-row").forEach(row => {
    const k = (row.querySelector(".wh-hdr-key")?.value || "").trim();
    const valInput = row.querySelector(".wh-hdr-val");
    const v = (valInput?.value || "").trim();
    if (!k) return;
    if (v) headers[k] = v;
    else if (valInput?.dataset.preserved === "1") headers[k] = N_MASK;
  });

  const payload = { name, url, event_types: eventTypes, headers, timeout_seconds: timeout };
  if (isEdit) {
    if (clearSecret) payload.clear_secret = true;
    else if (secretRaw) payload.secret = secretRaw;
  } else {
    payload.secret = secretRaw;
  }
  return payload;
}

function validateWebhookModalPayload(payload) {
  if (!payload.url) return { ok: false, error: "请填写 Webhook 接收地址", fieldId: "whm-url" };
  try {
    const u = new URL(payload.url);
    if (!/^https?:$/.test(u.protocol) || !u.hostname) throw new Error("proto");
  } catch (_) {
    return { ok: false, error: "接收地址必须是完整的 http:// 或 https:// 地址", fieldId: "whm-url" };
  }
  if (!payload.event_types || !payload.event_types.length) {
    return { ok: false, error: "请至少勾选 1 个订阅事件，或开启「订阅全部业务事件」", fieldId: "" };
  }
  return { ok: true };
}

async function testDraftWebhookModal(btn, webhookId = null, existing = null) {
  const isEdit = Boolean(webhookId);
  const data = collectWebhookModalData(isEdit, existing);
  const check = validateWebhookModalPayload(data);
  if (!check.ok) {
    uiEditorNotice(check.error, true);
    if (check.fieldId && $(check.fieldId)) setFieldError($(check.fieldId), check.error);
    toast(check.error, "err");
    return;
  }
  const reqBody = {
    url: data.url,
    name: data.name || "Webhook",
    headers: data.headers,
    timeout_seconds: data.timeout_seconds,
  };
  if (webhookId) reqBody.webhook_id = webhookId;
  if (data.clear_secret) reqBody.clear_secret = true;
  else if (data.secret) reqBody.secret = data.secret;

  uiEditorNotice("正在发送带签名的 webhook.test 测试请求…");
  await withBusy(btn, "测试中", async () => {
    try {
      const r = await api("/api/webhooks/test-draft", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(reqBody),
      });
      const msg = r.ok
        ? `测试回调成功 ✓（HTTP ${r.status_code} · ${r.latency_ms}ms）`
        : `测试失败：${r.error || `HTTP ${r.status_code || 0}`}`;
      uiEditorNotice(msg, !r.ok);
      toast(msg, r.ok ? "ok" : "err", r.ok ? 3500 : 6500);
    } catch (e) {
      uiEditorNotice("测试失败：" + e.message, true);
      toast("测试失败：" + e.message, "err", 6500);
    }
  });
}

async function openWebhookModal(id = 0) {
  const existing = id ? WEBHOOKS.find(w => w.id === Number(id)) : null;
  const isEdit = Boolean(existing);
  const headerEntries = Object.entries(existing?.headers || {});
  const hasAdvanced = headerEntries.length > 0 || (existing && Number(existing.timeout_seconds || 10) !== 10);

  const result = await new Promise(res => {
    _uiResolve = res; _uiCancelVal = null;
    _uiGetVal = () => collectWebhookModalData(isEdit, existing);
    $("ui-body").innerHTML = `
      <div class="stack n-edit-stack">
        <div class="n-fields-grid">
          <div class="form-field n-field-item is-full">
            <label for="whm-name">订阅名称</label>
            <input id="whm-name" value="${esc(existing?.name || "")}" maxlength="120" placeholder="例如：CRM 线索同步 / n8n 自动化">
          </div>
          <div class="form-field n-field-item is-full">
            <label for="whm-url">接收地址（Callback URL）<span class="n-req">*</span></label>
            <input id="whm-url" type="url" value="${esc(existing?.url || "")}" placeholder="https://example.com/webhooks/creatorhub">
            <div class="field-help">出站请求采用 <code>POST application/json</code>，不跟随重定向，并携带 <code>X-CreatorHub-Signature-256</code> 签名头。</div>
          </div>
          <div class="form-field n-field-item is-full">
            <div class="n-field-label-row">
              <label for="whm-secret">签名密钥（HMAC-SHA256）</label>
              ${existing?.secret_configured ? `<span class="n-saved-chip">已配置</span><label class="n-clear-secret"><input type="checkbox" id="whm-clear-secret"><span>清空原密钥</span></label>` : ""}
            </div>
            <div class="wh-secret-row">
              <div class="n-secret-wrap" style="flex:1;min-width:0">
                <input id="whm-secret" type="password" autocomplete="new-password" placeholder="${existing?.secret_configured ? "已保存 · 留空不变，输入则替换" : "选填 · 建议开启以校验回调来源"}">
                <button type="button" id="whm-secret-eye" class="ghost sm icon-only n-eye-btn" onclick="toggleSecretFieldVisibility('whm-secret', this)" aria-label="显示密钥" title="显示密钥">${ic("i-eye")}</button>
              </div>
              <button type="button" class="ghost sm" onclick="generateWebhookSecret()" title="生成随机高强度签名密钥">随机生成</button>
              <button type="button" class="ghost sm icon-only" onclick="copyPlainText($('whm-secret')?.value, '签名密钥已复制')" aria-label="复制签名密钥" title="复制签名密钥">${ic("i-copy")}</button>
            </div>
          </div>
        </div>
        ${renderWebhookEventsPicker(existing?.event_types || ["*"])}
        <details class="collection-advanced"${hasAdvanced ? " open" : ""}>
          <summary>高级选项（请求超时与自定义 HTTP 请求头）</summary>
          <div class="collection-advanced-body stack">
            <div class="form-field" style="max-width:220px">
              <label for="whm-timeout">单次投递超时（秒，3–30）</label>
              <input id="whm-timeout" type="number" min="3" max="30" value="${Number(existing?.timeout_seconds || 10)}">
            </div>
            <div class="form-field">
              <div class="n-field-label-row" style="margin-bottom:6px">
                <label>自定义 HTTP 请求头（选填，值自动脱敏保存）</label>
                <button type="button" class="ghost sm" style="margin-left:auto" onclick="addWebhookHeaderRow()">${ic("i-plus")}添加请求头</button>
              </div>
              <div id="whm-headers-list" class="wh-hdr-list">
                ${headerEntries.map(([k, v]) => webhookHeaderRowHtml(k, v, v === N_MASK)).join("")}
              </div>
              <div class="field-help">例如 <code>Authorization: Bearer ...</code> 或 <code>X-API-Key: ...</code>；系统保留头（<code>Host</code> / <code>Content-Type</code> / <code>X-CreatorHub-*</code>）不可覆盖。</div>
            </div>
          </div>
        </details>
      </div>`;
    _uiOpen(
      isEdit ? `编辑 Webhook · ${existing.name || "订阅"}` : "添加 Webhook 订阅",
      "支持按事件与通配符订阅，保存前可直接发送带签名的测试回调验证接收端。",
      {
        okText: isEdit ? "保存修改" : "添加订阅",
        wide: true,
        icon: "i-bolt",
        submit: payload => {
          const check = validateWebhookModalPayload(payload);
          if (!check.ok) uiEditorError(check.error, check.fieldId || "");
          return api(isEdit ? `/api/webhooks/${existing.id}` : "/api/webhooks", {
            method: isEdit ? "PATCH" : "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
          });
        },
      },
    );
    const actions = $("ui-actions");
    const okBtn = $("ui-ok");
    if (actions && okBtn) {
      const testBtn = document.createElement("button");
      testBtn.id = "ui-extra-action";
      testBtn.type = "button";
      testBtn.className = "ghost";
      testBtn.innerHTML = `${ic("i-send")}测试连通性`;
      testBtn.onclick = () => testDraftWebhookModal(testBtn, existing?.id || null, existing);
      actions.insertBefore(testBtn, okBtn);
    }
  });
  if (result === null) return;
  toast(isEdit ? "Webhook 订阅已更新" : "Webhook 订阅已添加", "ok");
  await refreshWebhooks();
}

function editWebhook(id) { return openWebhookModal(id); }

async function testWebhook(id, btn = null) {
  const trigger = btn || evtBtn();
  const oldHtml = trigger ? trigger.innerHTML : "";
  if (trigger) { trigger.disabled = true; trigger.textContent = "测试中…"; }
  try {
    const r = await api(`/api/webhooks/${id}/test`, { method: "POST" });
    if (trigger) trigger.textContent = r.ok ? "成功 ✓" : "失败";
    toast(
      r.ok ? `Webhook 测试成功（HTTP ${r.status_code} · ${r.latency_ms}ms）` : `测试失败：${r.error || `HTTP ${r.status_code}`}`,
      r.ok ? "ok" : "err",
      r.ok ? 3200 : 6500,
    );
    await refreshWebhooks();
  } catch (e) {
    if (trigger) trigger.textContent = "失败";
    toast("测试失败：" + e.message, "err");
  }
  setTimeout(() => {
    if (trigger && trigger.isConnected) {
      trigger.disabled = false;
      trigger.innerHTML = oldHtml || "测试";
    }
  }, 1400);
}

async function toggleWebhook(id, enabled) {
  try { await api(`/api/webhooks/${id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ enabled }) }); await refreshWebhooks(); }
  catch (e) { toast("更新订阅失败：" + e.message, "err"); }
}

async function deleteWebhook(id) {
  if (!await uiConfirm({ title: "删除 Webhook 订阅", message: "删除该 Webhook 订阅？历史事件记录仍会保留。", okText: "删除", danger: true })) return;
  try { await api(`/api/webhooks/${id}`, { method: "DELETE" }); toast("Webhook 订阅已删除", "ok"); await refreshWebhooks(); }
  catch (e) { toast("删除订阅失败：" + e.message, "err"); }
}

async function dispatchWebhookEvent(id, btn = null) {
  const trigger = btn || evtBtn();
  const work = async () => {
    try {
      const result = await api(`/api/webhook-events/${id}/dispatch`, { method: "POST" });
      const msg = result.skipped
        ? "当前没有启用且匹配该事件的订阅（已标记跳过）"
        : result.ok
          ? `事件已成功投递至 ${result.delivered || 0} 个订阅 ✓`
          : `投递失败（成功 ${result.delivered || 0}/${result.subscriptions || 0}）：${(result.errors || [])[0] || ""}`;
      toast(msg, result.ok ? "ok" : "err", result.ok ? 3200 : 6500);
      await refreshWebhooks();
    } catch (e) { toast("事件投递失败：" + e.message, "err"); }
  };
  return trigger ? await withBusy(trigger, "投递中", work) : await work();
}

async function dispatchPendingWebhooks(btn = null) {
  const trigger = btn || evtBtn();
  const work = async () => {
    try {
      const result = await api("/api/webhook-events/dispatch-pending", { method: "POST" });
      const count = Number(result.count ?? (result.results || []).length);
      toast(
        count === 0 ? "当前没有待处理的事件" : (result.ok ? `已处理 ${count} 条待投递事件 ✓` : `已处理 ${count} 条，部分投递失败`),
        result.ok ? "ok" : "err",
      );
      await refreshWebhooks();
    } catch (e) { toast("批量投递失败：" + e.message, "err"); }
  };
  return trigger ? await withBusy(trigger, "投递中", work) : await work();
}

async function clearWebhookEvents() {
  if (!await uiConfirm({ title: "清空 Webhook 历史事件", message: "清空已完成、跳过与失败的历史事件记录？待投递中的事件将保留。", okText: "清空历史", danger: true })) return;
  try {
    const r = await api("/api/webhook-events?scope=done", { method: "DELETE" });
    toast(`已清理 ${Number(r.deleted || 0)} 条历史事件`, "ok");
    await refreshWebhooks();
  } catch (e) { toast("清理失败：" + e.message, "err"); }
}

function inspectWebhookEvent(id) {
  const row = WEBHOOK_EVENTS_CACHE.find(item => item.id === Number(id));
  if (!row) return;
  const envelope = {
    id: row.id,
    type: row.event_type,
    aggregate_type: row.aggregate_type,
    aggregate_id: row.aggregate_id,
    created_at: row.created_at,
    data: row.payload || {},
  };
  const formatted = JSON.stringify(envelope, null, 2);
  const stMap = { delivered: "已投递", failed: "投递失败", partial: "部分成功", pending: "待投递", skipped: "无订阅跳过" };
  $("ui-body").innerHTML = `
    <div class="stack n-edit-stack">
      <div class="wh-inspect-meta">
        <span class="meta-chip">ID #${Number(row.id)}</span>
        <span class="meta-chip">${esc(row.event_label || row.event_type)}</span>
        <span class="meta-chip">状态：${esc(stMap[row.status] || row.status)}</span>
        <span class="meta-chip num">${Number(row.delivered_count || 0)} 成功 / ${Number(row.attempts || 0)} 次尝试</span>
        <span class="meta-chip num">${esc(fmtShareHistoryTime(row.created_at))}</span>
      </div>
      ${row.last_error ? `<div class="wh-inspect-err"><b>最近错误</b><pre>${esc(row.last_error)}</pre></div>` : ""}
      <div class="wh-code-card">
        <div class="wh-code-head">
          <span>完整回调 JSON 载荷（Envelope）</span>
          <button type="button" class="ghost sm" onclick="copyPlainText(${jsArg(formatted)}, 'JSON 载荷已复制')">${ic("i-copy")}复制 JSON</button>
        </div>
        <pre class="wh-code-pre">${esc(formatted)}</pre>
      </div>
    </div>`;
  _uiResolve = null; _uiCancelVal = null; _uiGetVal = null;
  _uiOpen(`事件详情 · ${row.event_type}`, `关联对象：${[row.aggregate_type, row.aggregate_id].filter(Boolean).join(" / ") || "无"}`, {
    okText: "关闭", wide: true, icon: "i-bolt", noticeText: "", hideCancel: true,
  });
  const actions = $("ui-actions");
  const okBtn = $("ui-ok");
  if (actions && okBtn) {
    const retryBtn = document.createElement("button");
    retryBtn.id = "ui-extra-action";
    retryBtn.type = "button";
    retryBtn.className = "ghost";
    retryBtn.innerHTML = `${ic("i-play")}立即重新投递`;
    retryBtn.onclick = async () => {
      await dispatchWebhookEvent(row.id, retryBtn);
      uiModalCancel();
    };
    actions.insertBefore(retryBtn, okBtn);
  }
}

function openWebhookSignGuide() {
  const pyCode = `import hashlib, hmac

def verify_creatorhub_signature(secret: str, raw_body: bytes, header_sig: str) -> bool:
    expected = "sha256=" + hmac.new(
        secret.encode("utf-8"), raw_body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, header_sig or "")`;
  const jsCode = `import crypto from "node:crypto";

export function verifySignature(secret, rawBodyBuffer, headerSig) {
  const expected = "sha256=" + crypto
    .createHmac("sha256", secret)
    .update(rawBodyBuffer)
    .digest("hex");
  return crypto.timingSafeEqual(Buffer.from(expected), Buffer.from(headerSig || ""));
}`;
  $("ui-body").innerHTML = `
    <div class="stack n-edit-stack">
      <div class="n-events-panel wh-hdr-doc">
        <div class="wh-hdr-doc-row"><code>X-CreatorHub-Event</code><span>事件类型（如 <code>publish.completed</code>、<code>live.lead.created</code>）</span></div>
        <div class="wh-hdr-doc-row"><code>X-CreatorHub-Delivery</code><span>唯一事件 ID，推荐接收端据此做幂等去重</span></div>
        <div class="wh-hdr-doc-row"><code>X-CreatorHub-Timestamp</code><span>发送时的 Unix 秒级时间戳</span></div>
        <div class="wh-hdr-doc-row"><code>X-CreatorHub-Signature-256</code><span>对原始请求体字节流计算的 <code>sha256=&lt;HMAC-SHA256&gt;</code></span></div>
      </div>
      <div class="wh-code-card">
        <div class="wh-code-head">
          <span>Python 验签示例</span>
          <button type="button" class="ghost sm" onclick="copyPlainText(${jsArg(pyCode)}, 'Python 验签代码已复制')">${ic("i-copy")}复制</button>
        </div>
        <pre class="wh-code-pre">${esc(pyCode)}</pre>
      </div>
      <div class="wh-code-card">
        <div class="wh-code-head">
          <span>Node.js 验签示例</span>
          <button type="button" class="ghost sm" onclick="copyPlainText(${jsArg(jsCode)}, 'Node.js 验签代码已复制')">${ic("i-copy")}复制</button>
        </div>
        <pre class="wh-code-pre">${esc(jsCode)}</pre>
      </div>
    </div>`;
  _uiResolve = null; _uiCancelVal = null; _uiGetVal = null;
  _uiOpen("Webhook 签名校验说明", "每次出站回调均以原始 UTF-8 JSON 请求体计算 HMAC-SHA256 签名。", {
    okText: "我知道了", wide: true, icon: "i-shield", noticeText: "", hideCancel: true,
  });
}

async function editChannel(id) {
  const c = CHANNELS.find(x => x.id === id);
  if (!c) return;
  const meta = N_CHANNEL_META[c.type] || { fullLabel: c.type, guide: "" };
  const value = await new Promise(res => {
    _uiResolve = res; _uiCancelVal = null;
    _uiGetVal = () => ({
      name: $("ec-name").value.trim(),
      config: collectNotificationFormConfig("ec", c.type, true),
      events: readNotificationEvents("ec"),
    });
    $("ui-body").innerHTML = `
      <div class="stack n-edit-stack">
        <div class="form-field">
          <label for="ec-name">渠道名称</label>
          <input id="ec-name" value="${esc(c.name || "")}" maxlength="60" placeholder="${esc(meta.fullLabel)}">
        </div>
        ${meta.guide ? `<div class="form-note n-type-guide">${ic("i-info")}<span>${esc(meta.guide)}</span></div>` : ""}
        <div id="ec-fields-host" class="stack">${renderNotificationFormFields("ec", c.type, c.config || {}, true)}</div>
        <div id="ec-events-host" class="n-events-box">${renderNotificationEventsPicker("ec", c.events || ["*"])}</div>
      </div>`;
    enhanceAllSelects($("ui-body"));
    updateNotificationConditionalFields("ec");
    _uiOpen(`编辑 · ${meta.fullLabel}`, "密钥不会回传到浏览器：敏感字段留空即保留原值，输入新值即替换。", {
      okText: "保存修改", wide: true, icon: "i-bell",
      submit: val => {
        const check = validateNotificationStructuredForm("ec", c.type, true);
        if (!check.ok) uiEditorError(check.error, check.fieldId || "");
        return api("/api/notifications/" + id, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            name: val.name || meta.fullLabel || c.type,
            config: val.config,
            events: val.events,
          }),
        });
      },
    });
    const actions = $("ui-actions");
    const okBtn = $("ui-ok");
    if (actions && okBtn) {
      const testBtn = document.createElement("button");
      testBtn.id = "ui-extra-action";
      testBtn.type = "button";
      testBtn.className = "ghost";
      testBtn.innerHTML = `${ic("i-send")}测试当前配置`;
      testBtn.onclick = () => testDraftChannel("edit", testBtn, { id: c.id, type: c.type });
      actions.insertBefore(testBtn, okBtn);
    }
  });
  if (value === null) return;
  toast("通知渠道已更新", "ok");
  refreshChannels();
}

async function testChannel(id, btn = null) {
  const trigger = btn || evtBtn();
  const oldHtml = trigger ? trigger.innerHTML : "";
  if (trigger) { trigger.disabled = true; trigger.textContent = "发送中…"; }
  try {
    const r = await api("/api/notifications/" + id + "/test", { method: "POST" });
    if (trigger) trigger.textContent = r.ok ? "成功 ✓" : "失败";
    toast(
      r.ok ? `测试推送已发送（${r.latency_ms || 0}ms）` : "发送失败：" + (r.detail || ""),
      r.ok ? "ok" : "err",
      r.ok ? 3200 : 6500,
    );
    await Promise.all([refreshChannels(), refreshNotificationHistory(true)]);
  } catch (e) {
    if (trigger) trigger.textContent = "失败";
    toast("发送失败：" + e.message, "err");
  }
  setTimeout(() => {
    if (trigger && trigger.isConnected) {
      trigger.disabled = false;
      trigger.innerHTML = oldHtml || "测试";
    }
  }, 1400);
}
async function toggleChannel(id, enabled) { try { await api("/api/notifications/" + id, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ enabled }) }); refreshChannels(); } catch (e) { toast("操作失败:" + e.message, "err"); } }
async function delChannel(id) { if (await uiConfirm({ title: "删除渠道", message: "删除该通知渠道?", okText: "删除", danger: true })) { try { await api("/api/notifications/" + id, { method: "DELETE" }); toast("渠道已删除", "ok"); refreshChannels(); } catch (e) { toast("删除失败:" + e.message, "err"); } } }
