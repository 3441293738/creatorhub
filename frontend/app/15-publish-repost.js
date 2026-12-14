// 15-publish-repost.js — 多平台图文/视频发布编辑器、已发布作品管理与跨平台转发。
// ─── 多平台发布 ───
const BILI_PARTITION_CACHE = new Map();
const CHANNELS_META_CACHE = new Map();
const CHANNELS_LINK_META = {
  none: { label: "不挂载链接", targetLabel: "挂载目标", placeholder: "", videoOnly: false },
  native_drama: { label: "视频号剧集", targetLabel: "视频号剧集全名（精确匹配）", placeholder: "输入视频号剧集完整剧名，例如：下山归来，赘婿变神医", videoOnly: true },
  mini_drama: { label: "小程序短剧", targetLabel: "小程序短剧全名（精确匹配）", placeholder: "输入已授权的小程序短剧完整名称", videoOnly: true },
  miniapp: { label: "小程序", targetLabel: "小程序服务名称 / 路径 / 备注", placeholder: "输入在视频号助手已配置的小程序服务名、路径或备注", videoOnly: false },
  finder_drama: { label: "付费合集·剧集", targetLabel: "付费剧集名称", placeholder: "输入已上架的付费合集·剧集名称", videoOnly: true },
  course: { label: "付费合集·课程", targetLabel: "付费课程名称", placeholder: "输入已上架的付费合集·课程名称", videoOnly: true },
  mp_article: { label: "公众号文章", targetLabel: "公众号文章链接", placeholder: "粘贴 https://mp.weixin.qq.com/s/...", videoOnly: false },
  red_envelope: { label: "红包封面", targetLabel: "红包封面链接", placeholder: "粘贴微信红包封面链接", videoOnly: false },
};
function pickChannelsCollection(name) {
  const inp = $("pub-sh-collection");
  if (!inp) return;
  inp.value = String(name || "");
  inp.focus();
}
function renderChannelsMetaHint(data) {
  const listEl = $("pub-sh-collection-list");
  const chipsEl = $("pub-sh-collection-chips");
  const hintEl = $("pub-sh-cap-hint");
  const cols = Array.isArray(data?.collections) ? data.collections : [];
  if (listEl) {
    listEl.innerHTML = cols.map(c => `<option value="${esc(c.name)}"></option>`).join("");
  }
  if (chipsEl) {
    if (cols.length) {
      chipsEl.innerHTML = `<span class="mut">本号已有合集：</span>` + cols.slice(0, 12).map(c =>
        `<button type="button" class="sh-chip" onclick="pickChannelsCollection(${jsArg(c.name)})">${esc(c.name)} <small class="mut">(${Number(c.feed_count || 0)})</small></button>`
      ).join("");
      chipsEl.style.display = "flex";
    } else {
      chipsEl.innerHTML = "";
      chipsEl.style.display = "none";
    }
  }
  if (hintEl) {
    const cap = data?.capabilities || {};
    const unlocked = [];
    if (cap.native_drama === true) unlocked.push("视频号剧集");
    if (cap.mini_drama === true) unlocked.push("小程序短剧");
    if (cap.miniapp === true) unlocked.push("小程序");
    unlocked.push("公众号文章", "红包封面");
    const colMsg = cols.length ? `已同步 ${cols.length} 个已有合集` : "当前账号暂未拉取到合集（可手动填写或先在视频号助手创建）";
    const errPart = data?.error ? `（${data.error}）` : "";
    hintEl.textContent = `${colMsg}${errPart}；已探测可用挂载：${unlocked.join(" / ")}。`;
  }
}
async function loadChannelsPublishMeta(accountId, { force = false } = {}) {
  if (!accountId || PLATFORM !== "shipinhao") return;
  const aid = Number(accountId);
  let data = force ? null : CHANNELS_META_CACHE.get(aid);
  if (!data) {
    try {
      data = await api(`/api/accounts/${aid}/channels/publish-meta`);
      if (data && !data.error) CHANNELS_META_CACHE.set(aid, data);
    } catch (e) {
      data = { collections: [], capabilities: {}, error: e.message || "拉取失败" };
    }
  }
  renderChannelsMetaHint(data);
}
function syncRepostChannelsFields() {
  const lt = $("rp-sh-link-type")?.value || "none";
  const meta = CHANNELS_LINK_META[lt] || CHANNELS_LINK_META.none;
  const wrap = $("rp-sh-link-target-wrap");
  if (wrap) wrap.style.display = lt === "none" ? "none" : "";
  if ($("rp-sh-link-target-label")) $("rp-sh-link-target-label").textContent = meta.targetLabel;
  if ($("rp-sh-link-target")) $("rp-sh-link-target").placeholder = meta.placeholder || "输入精确名称或链接";
}
function onBiliCopyrightChange() {
  const wrap = $("pub-bili-source-wrap");
  const isVideo = ($("pub-type")?.value || "video") === "video";
  if (wrap) wrap.style.display = (isVideo && $("pub-bili-copyright")?.value === "2") ? "" : "none";
}
function syncPublishPlatformFields() {
  const mediaType = $("pub-type")?.value || "images";
  // B站：图文动态隐藏仅视频投稿适用的分区/自制转载/二创/弹幕项
  if (PLATFORM === "bilibili") {
    const isVideo = mediaType === "video";
    ["pub-bili-tid-wrap", "pub-bili-copyright-wrap", "pub-bili-statement-wrap", "pub-bili-recreate-wrap", "pub-bili-close-danmu-wrap"].forEach(id => {
      if ($(id)) $(id).style.display = isVideo ? "" : "none";
    });
    onBiliCopyrightChange();
  }
  // Facebook：按发布目标（个人动态/公共主页/群组/快拍）联动 Page ID、群组链接、可见范围与首评
  if (PLATFORM === "facebook") {
    const target = $("pub-fb-target")?.value || "profile";
    if ($("pub-fb-page-wrap")) $("pub-fb-page-wrap").style.display = target === "profile" ? "none" : "";
    if ($("pub-fb-group-wrap")) $("pub-fb-group-wrap").style.display = target === "group" ? "" : "none";
    if ($("pub-fb-privacy-wrap")) $("pub-fb-privacy-wrap").style.display = target === "profile" ? "" : "none";
    if ($("pub-fb-first-comment-wrap")) $("pub-fb-first-comment-wrap").style.display = target === "story" ? "none" : "";
  }
  // YouTube：即时首映仅公开常规视频有效；切为 Shorts 或非公开时自动重置并隐藏
  if (PLATFORM === "youtube") {
    const ytKind = $("pub-yt-kind")?.value || "video";
    const ytVis = $("pub-yt-visibility")?.value || "public";
    const allowPremiere = ytKind === "video" && ytVis === "public";
    if ($("pub-yt-premiere-wrap")) $("pub-yt-premiere-wrap").style.display = allowPremiere ? "" : "none";
    if (!allowPremiere && $("pub-yt-premiere") && $("pub-yt-premiere").value !== "0") {
      $("pub-yt-premiere").value = "0";
      $("pub-yt-premiere")._csSync?.();
    }
  }
  // Instagram：Reels 同步主页仅 auto/reels 显示；Story 快拍隐藏评论开关
  if (PLATFORM === "instagram") {
    const igKind = $("pub-ig-kind")?.value || "auto";
    if ($("pub-ig-share-feed-wrap")) $("pub-ig-share-feed-wrap").style.display = (igKind === "auto" || igKind === "reels") ? "" : "none";
    if ($("pub-ig-comment-wrap")) $("pub-ig-comment-wrap").style.display = igKind === "story" ? "none" : "";
  }
  // 视频号：按链接挂载类型与媒体类型联动目标输入框、小程序名辅助框及视频专属字段
  if (PLATFORM === "shipinhao") {
    const isVideo = mediaType === "video";
    const lt = $("pub-sh-link-type")?.value || "none";
    const meta = CHANNELS_LINK_META[lt] || CHANNELS_LINK_META.none;
    if ($("pub-sh-link-target-wrap")) $("pub-sh-link-target-wrap").style.display = lt === "none" ? "none" : "";
    if ($("pub-sh-link-target-label")) $("pub-sh-link-target-label").textContent = meta.targetLabel;
    if ($("pub-sh-link-target")) $("pub-sh-link-target").placeholder = meta.placeholder || "输入精确名称或链接";
    if ($("pub-sh-miniapp-wrap")) $("pub-sh-miniapp-wrap").style.display = lt === "miniapp" ? "" : "none";
    if ($("pub-sh-mark-tag-wrap")) $("pub-sh-mark-tag-wrap").style.display = isVideo ? "" : "none";
    if ($("pub-sh-original-wrap")) $("pub-sh-original-wrap").style.display = isVideo ? "" : "none";
  }
  onPubActionChange();
}
async function loadBiliPartitions(accountId) {
  const sel = $("pub-bili-tid");
  if (!sel || !accountId || PLATFORM !== "bilibili") return;
  const matched = Array.isArray(ACCOUNTS) ? ACCOUNTS.find(a => Number(a.id) === Number(accountId)) : null;
  if (matched && matched.platform && matched.platform !== "bilibili") return;
  const current = sel.value || "21";
  let data = BILI_PARTITION_CACHE.get(Number(accountId));
  if (!data) {
    try {
      data = await api("/api/accounts/" + Number(accountId) + "/bili/partitions");
      if (data && Array.isArray(data.partitions) && data.partitions.length) {
        BILI_PARTITION_CACHE.set(Number(accountId), data);
      }
    } catch (_) { return; }
  }
  const groups = Array.isArray(data?.partitions) ? data.partitions : [];
  const opts = [];
  for (const g of groups) {
    const pName = String(g.name || "");
    const children = Array.isArray(g.children) && g.children.length ? g.children : [g];
    for (const c of children) {
      const tid = Number(c.tid || c.id || 0);
      if (!tid) continue;
      const cName = String(c.name || "");
      opts.push({ tid: String(tid), label: pName && pName !== cName ? `${pName} · ${cName}` : cName });
    }
  }
  if (!opts.length) return;
  sel.innerHTML = opts.map(o => `<option value="${esc(o.tid)}">${esc(o.label)}</option>`).join("");
  sel.value = opts.some(o => o.tid === String(current)) ? String(current) : opts[0].tid;
  sel._csSync?.();
}
function populatePubAcc() {
  const sel = $("pub-acc"); if (!sel) return;
  const list = ACCOUNTS.filter(a => a.status === "active" && a.account_role !== "crawler" && a.has_publish_session);
  const ph = list.length ? "选择发布账号" : ACCOUNTS.length && ACCOUNTS.every(a => a.account_role === "crawler")
    ? "当前只有采集号，请添加发布号或混合号"
    : "请先完成" + (PF_NAME[PLATFORM] || "当前平台") + "发布登录或授权";
  const previous = sel.value;
  syncAccountOptions(sel, list, ph, { defaultId: list[0]?.id });
  if (!sel._biliBound) {
    sel._biliBound = true;
    sel.addEventListener("change", () => {
      if (PLATFORM === "bilibili" && sel.value) loadBiliPartitions(sel.value);
      if (PLATFORM === "shipinhao" && sel.value) loadChannelsPublishMeta(sel.value);
    });
  }
  if (sel.value === previous) return;
  if (PLATFORM === "bilibili" && sel.value) loadBiliPartitions(sel.value);
  if (PLATFORM === "shipinhao" && sel.value) loadChannelsPublishMeta(sel.value);
}
let pubFilesDT = new DataTransfer();
let pubCoverFile = null;
let pubCoverPreviewUrl = "";
let pubCoverMeta = null;
let PUB_COVER_UPLOAD_CACHE = null;

function updatePubCoverHelp() {
  const help = $("pub-cover-help");
  if (!help) return;
  const mediaType = $("pub-type")?.value || "images";
  if (mediaType === "images") {
    help.textContent = ["xhs", "rednote"].includes(PLATFORM)
      ? "图文默认以首图为封面；如额外上传自定义封面，小红书/海外小红书将尝试设为封面图。"
      : "图文发布默认以首图为封面；视频发布时自动上传为自定义封面（留空使用平台默认）。";
    return;
  }
  if (PLATFORM === "twitter") {
    help.textContent = "提示：X / Twitter 标准网页发推页通常不支持单独修改视频缩略图；若当前账号支持媒体编辑将自动尝试设置，否则沿用默认首帧。";
  } else if (PLATFORM === "youtube") {
    help.textContent = "YouTube Studio 将自动上传为自定义缩略图（与下方本地路径二选一，优先使用此处上传的封面）。";
  } else if (PLATFORM === "bilibili") {
    help.textContent = "哔哩哔哩创作中心将自动上传自定义封面并覆盖默认视频帧。";
  } else {
    help.textContent = "视频发布时自动上传为自定义封面（全平台适用，留空则使用平台默认/视频首帧）。";
  }
}

function onPubActionChange() {
  const action = $("pub-action")?.value || "publish";
  const lbl = $("pub-submit-label");
  if (lbl) lbl.textContent = action === "draft" ? "加入平台草稿队列" : "加入发布队列";
  const help = $("pub-action-help");
  if (!help) return;
  const mediaType = $("pub-type")?.value || "images";
  if (action === "draft") {
    if (PLATFORM === "bilibili" && mediaType === "images") {
      help.textContent = "提示：哔哩哔哩图文动态无官方草稿箱，仅视频稿件支持「暂存到平台草稿箱」；如需本地暂存请点下方「存为本地草稿」。";
    } else if (PLATFORM === "facebook" && ($("pub-fb-target")?.value || "profile") === "story") {
      help.textContent = "提示：Facebook Story 快拍不支持平台草稿箱，请改选帖子形态或使用下方「存为本地草稿」。";
    } else if (PLATFORM === "youtube") {
      help.textContent = "将在 YouTube Studio 上传视频、自定义封面并填完元数据后关闭弹窗，自动保存为 YouTube 草稿（不公开发布）。";
    } else if (["xhs", "rednote", "instagram"].includes(PLATFORM)) {
      help.textContent = "将自动切换独立浏览器模式，上传素材与封面并填好文案后点击平台存草稿按钮，不公开发布。";
    } else {
      help.textContent = "将自动上传素材与封面、填好文案后点击目标平台存草稿按钮，不会公开发布。";
    }
  } else {
    help.textContent = "按计划时间自动上传素材与封面并直接发布；若只想先保存在 CreatorHub 本地稍后编辑，请点下方「存为本地草稿」。";
  }
}

function pubSetCover(file, meta = { source: "upload" }) {
  if (!file) { pubCoverClear(); return; }
  const ext = (file.name || "").split(".").pop().toLowerCase();
  if (!["jpg", "jpeg", "png", "webp"].includes(ext) && !(file.type || "").startsWith("image/")) {
    toast("自定义封面仅支持 JPG / PNG / WEBP 图片", "err");
    return;
  }
  pubCoverFile = file;
  pubCoverMeta = meta || { source: "upload" };
  PUB_COVER_UPLOAD_CACHE = null;
  renderPubCover();
}

function pubCoverClear() {
  pubCoverFile = null;
  pubCoverMeta = null;
  PUB_COVER_UPLOAD_CACHE = null;
  const inp = $("pub-cover");
  if (inp) inp.value = "";
  renderPubCover();
}

function renderPubCover() {
  const box = $("pub-cover-list");
  if (!box) return;
  if (pubCoverPreviewUrl) { URL.revokeObjectURL(pubCoverPreviewUrl); pubCoverPreviewUrl = ""; }
  if (!pubCoverFile) {
    box.innerHTML = "";
    globalThis.CreatorHubWorkbench?.previewUpdated?.();
    return;
  }
  pubCoverPreviewUrl = URL.createObjectURL(pubCoverFile);
  box.innerHTML = `<span class="fp-chip"><img src="${pubCoverPreviewUrl}" alt="自定义封面"><span title="${esc(pubCoverFile.name)}">${esc(pubCoverFile.name)}</span><button type="button" onclick="pubCoverClear()" aria-label="移除封面">${ic("i-x")}</button></span>`;
  globalThis.CreatorHubWorkbench?.previewUpdated?.();
}

globalThis.CreatorHubSinglePublishCover = {
  getState: () => (pubCoverFile
    ? {
        name: pubCoverFile.name,
        previewUrl: pubCoverPreviewUrl,
        source: pubCoverMeta?.source || "upload",
        sec: pubCoverMeta?.sec,
      }
    : null),
  setFrameCover: (file, meta) => {
    if (meta?.previewUrl && meta.previewUrl.startsWith("blob:")) {
      try { URL.revokeObjectURL(meta.previewUrl); } catch (_) {}
    }
    pubSetCover(file, { source: "video-frame", sec: meta?.sec });
  },
  clearCover: () => pubCoverClear(),
};

function bindPubCoverPicker() {
  const inp = $("pub-cover"), zone = $("pub-cover-drop");
  if (!inp || !zone || inp._coverBound) return;
  inp._coverBound = true;
  inp.addEventListener("change", e => {
    const f = e.target.files && e.target.files[0];
    if (f) pubSetCover(f);
  });
  ["dragenter", "dragover"].forEach(ev => zone.addEventListener(ev, e => { e.preventDefault(); zone.classList.add("drag"); }));
  ["dragleave", "drop"].forEach(ev => zone.addEventListener(ev, e => {
    e.preventDefault();
    if (ev === "dragleave" && zone.contains(e.relatedTarget)) return;
    zone.classList.remove("drag");
  }));
  zone.addEventListener("drop", e => {
    const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
    if (f) pubSetCover(f);
  });
  const fbTarget = $("pub-fb-target");
  if (fbTarget && !fbTarget._draftHelpBound) {
    fbTarget._draftHelpBound = true;
    fbTarget.addEventListener("change", () => onPubActionChange());
  }
}

async function uploadSingleCoverFile(file) {
  if (!file) return "";
  if (PUB_COVER_UPLOAD_CACHE && PUB_COVER_UPLOAD_CACHE.file === file && PUB_COVER_UPLOAD_CACHE.path) {
    return PUB_COVER_UPLOAD_CACHE.path;
  }
  const fd = new FormData();
  fd.append("files", file);
  const up = await api("/api/publish/upload", { method: "POST", body: fd });
  const path = (up.files && up.files[0] && up.files[0].path) || "";
  if (!path) throw new Error("自定义封面上传失败，未返回有效路径");
  PUB_COVER_UPLOAD_CACHE = { file, path };
  return path;
}

function onPubType() {
  const v = $("pub-type").value, inp = $("pub-files"), lbl = $("pub-files-label");
  if (!inp) return;
  const ig = PLATFORM === "instagram", tw = PLATFORM === "twitter", fb = PLATFORM === "facebook";
  if (v === "video") {
    inp.accept = ig ? "video/*,image/*" : "video/*";
    inp.multiple = ig;
    lbl.textContent = ig ? "选择视频文件（单个 Reels/Story，或多选最多 10 项混合轮播）" : tw ? "选择视频或 GIF（单个，留空可发纯文本推文）" : fb ? "选择视频文件（单个，留空可发纯文本帖子）" : "选择视频文件(单个)";
  } else {
    inp.accept = ig ? "image/*,video/*" : "image/*";
    inp.multiple = true;
    lbl.textContent = ig ? "选择图片/视频（可多选，最多 10 项轮播）" : tw ? "选择图片（可多选，最多 4 张；留空可发纯文本推文）" : fb ? "选择图片（可多选，最多 20 张；留空可发纯文本帖子）" : "选择图片(可多选,最多 18 张)";
  }
  pubFilesClear();
  updatePubCoverHelp();
  syncPublishPlatformFields();
}
function pubFilesClear() {
  pubFilesDT = new DataTransfer();
  if (pubCoverMeta?.source === "video-frame") pubCoverClear();
  _pubSync();
}
function _pubSync() { const inp = $("pub-files"); if (inp) inp.files = pubFilesDT.files; renderPubFiles(); }
function pubAddFiles(files) {
  const isVideo = $("pub-type").value === "video";
  const ig = PLATFORM === "instagram", tw = PLATFORM === "twitter", fb = PLATFORM === "facebook";
  const maxItems = tw ? 4 : ig ? 10 : fb ? 20 : 18;
  for (const f of files) {
    if (isVideo && !ig) {
      pubFilesDT = new DataTransfer();
      pubFilesDT.items.add(f);
      if (pubCoverMeta?.source === "video-frame") pubCoverClear();
      break;
    }
    if ([...pubFilesDT.files].some(x => x.name === f.name && x.size === f.size)) continue;
    if (pubFilesDT.files.length >= maxItems) break;
    pubFilesDT.items.add(f);
  }
  _pubSync();
}
function pubRemoveFile(i) {
  const dt = new DataTransfer();
  [...pubFilesDT.files].forEach((f, idx) => { if (idx !== i) dt.items.add(f); });
  pubFilesDT = dt;
  if (!pubFilesDT.files.length && pubCoverMeta?.source === "video-frame") pubCoverClear();
  _pubSync();
}
let PUB_THUMB_URLS = [];
function renderPubFiles() {
  const box = $("pub-filelist"); if (!box) return;
  PUB_THUMB_URLS.forEach(url => URL.revokeObjectURL(url)); PUB_THUMB_URLS = [];
  box.innerHTML = [...pubFilesDT.files].map((f, i) => {
    const url = f.type.startsWith("image/") ? URL.createObjectURL(f) : "";
    if (url) PUB_THUMB_URLS.push(url);
    const thumb = f.type.startsWith("image/")
      ? `<img src="${url}" alt="">`
      : `<span class="fp-ph">${ic("i-play")}</span>`;
    return `<span class="fp-chip">${thumb}<span title="${esc(f.name)}">${esc(f.name)}</span><button type="button" onclick="pubRemoveFile(${i})" aria-label="移除">${ic("i-x")}</button></span>`;
  }).join("");
  globalThis.CreatorHubWorkbench?.previewUpdated?.();
}
function bindPubFilePicker() {
  const inp = $("pub-files"), zone = $("pub-drop");
  if (inp && zone && !inp._pubBound) {
    inp._pubBound = true;
    inp.addEventListener("change", e => { pubAddFiles(e.target.files); });
    ["dragenter", "dragover"].forEach(ev => zone.addEventListener(ev, e => { e.preventDefault(); zone.classList.add("drag"); }));
    ["dragleave", "drop"].forEach(ev => zone.addEventListener(ev, e => { e.preventDefault(); if (ev === "dragleave" && zone.contains(e.relatedTarget)) return; zone.classList.remove("drag"); }));
    zone.addEventListener("drop", e => { if (e.dataTransfer && e.dataTransfer.files.length) pubAddFiles(e.dataTransfer.files); });
  }
  bindPubCoverPicker();
  bindRepostCoverPicker();
  updatePubCoverHelp();
  syncPublishPlatformFields();
}
let PUB_SUBMITTING = false, PUB_UPLOAD_CACHE = null, PUB_UPLOAD_ABORT = null;
function renderPubUploadProgress(info) {
  const box = $("pub-upload-progress");
  if (!box) return;
  if (!info) { box.hidden = true; box.innerHTML = ""; return; }
  const P = window.CreatorHubProgress;
  const pct = info.percent != null ? `${Math.round(info.percent)}%` : "上传中";
  const bytes = info.total > 0 && P ? `${P.fmtBytes(info.loaded)} / ${P.fmtBytes(info.total)}` : "";
  const spd = info.speedBps > 0 && P ? P.fmtSpeed(info.speedBps) : "";
  const eta = info.etaSeconds > 0 && P ? P.fmtEta(info.etaSeconds) : "";
  const meta = [bytes, spd, eta].filter(Boolean).join(" · ");
  box.innerHTML = `
    <div class="pub-upload-progress-head">
      <span>正在上传素材${meta ? ` · <span class="mut progress-num">${esc(meta)}</span>` : ""}</span>
      <span style="display:inline-flex;align-items:center;gap:8px">
        <b class="progress-num">${esc(pct)}</b>
        ${info.percent < 100 ? `<button type="button" class="ghost sm danger" style="min-height:22px;padding:1px 7px" onclick="cancelPubUpload()">取消</button>` : ""}
      </span>
    </div>
    ${P ? P.renderProgressBar({ determinate: info.percent != null, percent: info.percent, tone: info.percent === 100 ? "ok" : "info", label: "素材上传进度", compact: true }) : ""}`;
  box.hidden = false;
}
function cancelPubUpload() {
  if (PUB_UPLOAD_ABORT) { try { PUB_UPLOAD_ABORT.abort(); } catch (_) {} }
}
function instagramMediaType(files) {
  return files.length === 1 && /\.(mp4|mov|m4v|webm)$/i.test(files[0].name) ? "video" : "images";
}
function publishFormPayload(opts = {}) {
  const saveAsDraft = Boolean(opts && opts.saveAsDraft);
  const tiktok = PLATFORM === "tiktok", bili = PLATFORM === "bilibili", ig = PLATFORM === "instagram", tw = PLATFORM === "twitter", fb = PLATFORM === "facebook", yt = PLATFORM === "youtube", sh = PLATFORM === "shipinhao";
  const mediaType = ig && $("pub-files").files.length ? instagramMediaType($("pub-files").files) : $("pub-type").value;
  const publishAction = $("pub-action")?.value === "draft" ? "draft" : "publish";
  let biliOptions, igOptions, twOptions, fbOptions, ytOptions, channelsOptions;
  if (bili) {
    const copyright = +($("pub-bili-copyright")?.value || 1);
    const source = ($("pub-bili-source")?.value || "").trim();
    if (!saveAsDraft && mediaType === "video" && copyright === 2 && !source) {
      throw new Error("转载稿件请填写转载来源");
    }
    const stmtVal = +($("pub-bili-statement")?.value || -1);
    biliOptions = {
      tid: +($("pub-bili-tid")?.value || 21),
      copyright,
      source,
      creation_statement_id: stmtVal,
      declaration_index: stmtVal,
      recreate: +($("pub-bili-recreate")?.value || -1),
      up_close_danmu: $("pub-bili-close-danmu")?.value === "1",
      up_close_reply: $("pub-bili-close-reply")?.value === "1",
      up_selection_reply: $("pub-bili-selection-reply")?.value === "1",
      is_only_self: $("pub-bili-visibility")?.value === "private" ? 1 : 0,
    };
  }
  if (tw) {
    twOptions = {
      reply_permission: $("pub-tw-reply-perm")?.value || "everyone",
      long_text: $("pub-tw-long")?.value === "1",
      first_comment: ($("pub-tw-first-comment")?.value || "").trim(),
    };
  }
  if (fb) {
    const targetType = $("pub-fb-target")?.value || "profile";
    const groupUrl = targetType === "group" ? ($("pub-fb-group-url")?.value || "").trim() : "";
    const pageId = targetType !== "profile" ? ($("pub-fb-page-id")?.value || "").trim() : "";
    const privacy = targetType === "profile" ? $("pub-fb-privacy")?.value : "public";
    if (!saveAsDraft && targetType === "group" && !groupUrl) {
      throw new Error("发布到 Facebook 群组时请填写目标群组链接或群组 ID");
    }
    fbOptions = {
      target_type: targetType,
      page_id: pageId,
      group_url: groupUrl,
      privacy: privacy === "only_me" ? "private" : privacy || "public",
      first_comment: ($("pub-fb-first-comment")?.value || "").trim(),
    };
  }
  if (yt) {
    const rawTags = ($("pub-yt-tags")?.value || "").trim();
    const rawPlaylists = ($("pub-yt-playlists")?.value || "").trim();
    ytOptions = {
      post_kind: $("pub-yt-kind")?.value || "video",
      visibility: $("pub-yt-visibility")?.value || "public",
      made_for_kids: $("pub-yt-mfk")?.value === "1",
      channel_name: ($("pub-yt-channel")?.value || "").trim(),
      tags: rawTags ? rawTags.split(/[,，\n]/).map(s => s.trim()).filter(Boolean) : [],
      playlists: rawPlaylists ? rawPlaylists.split(/[,，\n]/).map(s => s.trim()).filter(Boolean) : [],
      thumbnail_path: ($("pub-yt-thumbnail")?.value || "").trim(),
      premiere: $("pub-yt-premiere")?.value === "1",
      first_comment: ($("pub-yt-first-comment")?.value || "").trim(),
    };
  }
  if (ig) {
    igOptions = {
      post_kind: $("pub-ig-kind")?.value || "auto",
      share_to_feed: $("pub-ig-share-feed")?.value !== "0",
    };
  }
  if (sh) {
    const linkType = $("pub-sh-link-type")?.value || "none";
    const linkTarget = ($("pub-sh-link-target")?.value || "").trim();
    const linkMeta = CHANNELS_LINK_META[linkType] || CHANNELS_LINK_META.none;
    if (linkType !== "none") {
      if (mediaType === "images" && linkMeta.videoOnly) {
        throw new Error(`视频号「${linkMeta.label}」挂载仅支持视频作品，不支持图文`);
      }
      if (!saveAsDraft && !linkTarget) {
        throw new Error(`挂载「${linkMeta.label}」时请填写${linkMeta.targetLabel}`);
      }
      if (linkTarget && linkType === "mp_article" && !/^https?:\/\/mp\.weixin\.qq\.com\//i.test(linkTarget)) {
        throw new Error("公众号文章链接须以 https://mp.weixin.qq.com/ 开头");
      }
      if (linkTarget && linkType === "red_envelope" && !/^https?:\/\//i.test(linkTarget)) {
        throw new Error("红包封面链接须以 https:// 或 http:// 开头");
      }
    }
    const policy = $("pub-sh-mount-policy")?.value || "strict";
    channelsOptions = {
      collection_name: ($("pub-sh-collection")?.value || "").trim(),
      link_type: linkType,
      link_target: linkType === "none" ? "" : linkTarget,
      link_miniapp_name: linkType === "miniapp" ? ($("pub-sh-miniapp-name")?.value || "").trim() : "",
      activity_name: ($("pub-sh-activity")?.value || "").trim(),
      declare_original: mediaType === "video" && ($("pub-sh-original")?.value === "1"),
      mark_tag: mediaType === "video" ? ($("pub-sh-mark-tag")?.value || "") : "",
      mount_strict: policy !== "lenient",
      fallback_draft_on_mount_fail: policy === "fallback_draft",
    };
  }
  return { account_id: +$("pub-acc").value, media_type: mediaType,
    publish_action: publishAction,
    title: $("pub-title").value.trim(), desc: $("pub-desc").value,
    topics: $("pub-topics").value.trim(), scheduled_at: scheduleToApi($("pub-when").value || null),
    location: $("pub-location") ? $("pub-location").value.trim() : "",
    visibility: yt ? ytOptions.visibility : fb ? fbOptions.privacy : bili ? ($("pub-bili-visibility")?.value || "public")
      : tiktok ? $("pub-tk-visibility").value : ig || tw || sh ? "public" : $("pub-visibility")?.value || "public",
    allow_save: $("pub-allowsave") ? $("pub-allowsave").value !== "0" : true,
    allow_comment: bili ? ($("pub-bili-close-reply")?.value !== "1") : ig ? ($("pub-ig-comment")?.value !== "0") : tw ? (($("pub-tw-reply-perm")?.value || "everyone") !== "mentioned") : (tiktok ? $("pub-tk-comment").value !== "0" : true),
    allow_duet: tiktok ? $("pub-tk-duet").value !== "0" : true,
    allow_stitch: tiktok ? $("pub-tk-stitch").value !== "0" : true,
    ...(bili ? { bili_options: biliOptions } : {}),
    ...(ig ? { ig_options: igOptions } : {}),
    ...(tw ? { tw_options: twOptions } : {}),
    ...(fb ? { fb_options: fbOptions } : {}),
    ...(yt ? { yt_options: ytOptions } : {}),
    ...(sh ? { channels_options: channelsOptions } : {}) };
}
async function addPublish(opts = {}) {
  if (PUB_SUBMITTING) return;
  const saveAsDraft = Boolean(opts && opts.saveAsDraft);
  const acc = $("pub-acc").value;
  if (!acc) { toast("请选择" + (PF_NAME[PLATFORM] || "发布") + "账号", "err"); return; }
  const files = Array.from($("pub-files").files);
  const coverSnap = pubCoverFile;
  const hasText = Boolean($("pub-title").value.trim() || $("pub-desc").value.trim());
  const ytThumbText = PLATFORM === "youtube" ? ($("pub-yt-thumbnail")?.value || "").trim() : "";
  if (saveAsDraft) {
    if (!files.length && !coverSnap && !ytThumbText && !hasText) {
      toast("暂存本地草稿请至少填写标题/正文，或选择媒体/封面文件", "err");
      return;
    }
  } else {
    if (!files.length && PLATFORM !== "twitter" && PLATFORM !== "facebook") { toast("请先选择要发布的文件", "err"); return; }
    if (!files.length && (PLATFORM === "twitter" || PLATFORM === "facebook") && !hasText) { toast(PLATFORM === "facebook" ? "请填写帖子文案或选择媒体文件" : "请填写推文文案或选择媒体文件", "err"); return; }
  }
  let body;
  try { body = publishFormPayload({ saveAsDraft }); }
  catch (e) { $("pub-msg").textContent = e.message; toast(e.message, "err"); return; }
  const btn = evtBtn() || (saveAsDraft ? $("pub-draft-btn") : $("pub-submit-btn"));
  PUB_SUBMITTING = true;
  $("pub-msg").textContent = files.length || coverSnap ? "上传中…" : "保存中…";
  try { await withBusy(btn, saveAsDraft ? "暂存中" : "提交中", async () => {
    try {
      if (!files.length) {
        PUB_UPLOAD_CACHE = { files: [], paths: [] };
      } else if (!PUB_UPLOAD_CACHE || PUB_UPLOAD_CACHE.files.length !== files.length ||
          !PUB_UPLOAD_CACHE.files.every((file, index) => file === files[index])) {
        const fd = new FormData(); for (const f of files) fd.append("files", f);
        PUB_UPLOAD_ABORT = new AbortController();
        renderPubUploadProgress({ loaded: 0, total: files.reduce((s, f) => s + (f.size || 0), 0), percent: 0, speedBps: 0 });
        try {
          const up = await apiUploadWithProgress("/api/publish/upload", fd, {
            signal: PUB_UPLOAD_ABORT.signal,
            onProgress: prog => {
              renderPubUploadProgress(prog);
              if (prog.percent != null) $("pub-msg").textContent = `上传素材中 ${prog.percent}%…`;
            },
          });
          PUB_UPLOAD_CACHE = { files, paths: (up.files || []).map(f => f.path) };
        } finally {
          PUB_UPLOAD_ABORT = null;
          renderPubUploadProgress(null);
        }
      }
      let coverPath = ytThumbText;
      if (coverSnap) {
        $("pub-msg").textContent = "上传自定义封面…";
        coverPath = await uploadSingleCoverFile(coverSnap);
      }
      const paths = PUB_UPLOAD_CACHE.paths;
      if (paths.length !== files.length) throw new Error("上传文件数量不完整，请重新选择素材");
      const submission = {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...body, media_paths: paths, cover_path: coverPath, save_as_draft: saveAsDraft }),
      };
      $("pub-msg").textContent = "正在预检…";
      const preview = await api("/api/publish/preflight", submission);
      const row = preview.rows[0];
      const notes = row.issues.map(it => it.area + "：" + it.message).join("；");
      if (!preview.ok) throw new Error(notes || "预检未通过");
      if (!saveAsDraft || notes) {
        const when = saveAsDraft ? "仅存本地，不执行" : row.scheduled_at
          ? new Date(row.scheduled_at).toLocaleString("zh-CN", { timeZone: row.timezone }) + " · " + row.timezone
          : "尽快执行";
        const vis = row.platform_default_visibility ? "沿用平台设置"
          : ({ public: "公开", private: "仅自己", friends: "仅好友", unlisted: "不公开列出" })[row.visibility];
        const accepted = await uiConfirm({
          title: "发布前预检 · " + (PF_NAME[row.platform] || row.platform),
          message: [row.name + " #" + row.account_id, row.media_count + " 个素材", vis, when, row.title, notes].filter(Boolean).join(" · "),
          okText: saveAsDraft ? "确认存草稿" : body.publish_action === "draft" ? "确认推送平台草稿" : "确认入队发布",
        });
        if (!accepted) { $("pub-msg").textContent = "已取消，保留表单内容"; return; }
      }
      await api("/api/publish", submission);
      // A late response must not erase edits made during a slow upload.
      let unchanged = false;
      try { unchanged = JSON.stringify(publishFormPayload({ saveAsDraft })) === JSON.stringify(body) &&
          Array.from($("pub-files").files).length === files.length &&
          Array.from($("pub-files").files).every((file, index) => file === files[index]) &&
          pubCoverFile === coverSnap; } catch (_) {}
      if (unchanged) {
        pubFilesClear(); pubCoverClear();
        $("pub-title").value = ""; $("pub-desc").value = ""; $("pub-topics").value = ""; $("pub-when").value = "";
        if ($("pub-location")) $("pub-location").value = "";
        if ($("pub-sh-collection")) $("pub-sh-collection").value = "";
        if ($("pub-sh-link-type")) { $("pub-sh-link-type").value = "none"; $("pub-sh-link-type")._csSync?.(); }
        if ($("pub-sh-link-target")) $("pub-sh-link-target").value = "";
        if ($("pub-sh-miniapp-name")) $("pub-sh-miniapp-name").value = "";
        if ($("pub-sh-activity")) $("pub-sh-activity").value = "";
        if ($("pub-sh-mark-tag")) { $("pub-sh-mark-tag").value = ""; $("pub-sh-mark-tag")._csSync?.(); }
        if ($("pub-sh-original")) { $("pub-sh-original").value = "0"; $("pub-sh-original")._csSync?.(); }
        syncPublishPlatformFields();
        if ($("pub-tw-first-comment")) $("pub-tw-first-comment").value = "";
        if ($("pub-fb-first-comment")) $("pub-fb-first-comment").value = "";
        if ($("pub-yt-first-comment")) $("pub-yt-first-comment").value = "";
        if ($("pub-yt-thumbnail")) $("pub-yt-thumbnail").value = "";
        dtSyncAll();
        PUB_UPLOAD_CACHE = null;
        PUB_COVER_UPLOAD_CACHE = null;
      }
      if (saveAsDraft) {
        $("pub-msg").textContent = "已存为本地草稿 ✓";
        toast("已存为本地草稿（可随时编辑或入队执行）", "ok");
      } else if (body.publish_action === "draft") {
        $("pub-msg").textContent = body.scheduled_at ? "已加入定时平台草稿队列 ✓" : "已加入平台草稿队列 ✓";
        toast("已加入平台草稿队列", "ok");
      } else {
        $("pub-msg").textContent = body.scheduled_at ? "已加入定时队列 ✓" : "已加入发布队列 ✓";
        toast("已加入发布队列", "ok");
      }
    } catch (e) { $("pub-msg").textContent = "提交未确认: " + e.message + "；重试相同内容会沿用原提交编号。"; toast("提交未确认:" + e.message, "err"); }
  }); } finally { PUB_SUBMITTING = false; }
  refreshPublish();
}
const PUB_ST = { draft: "本地草稿", pending: "排队中", publishing: "发布中", uncertain: "结果待确认", done: "已发布", failed: "失败", canceled: "已取消" };
const PUB_PILL = { draft: "draft", pending: "pending", publishing: "downloading", uncertain: "downloading", done: "done", failed: "failed", canceled: "invalid" };
const PUB_SELECTED_TASKS = new Set();
let PUB_PAGE = 1, PUB_PAGE_SIZE = 10, PUB_CURRENT_PAGE_IDS = [];
function pubIsRemovableTask(t) {
  return Boolean(t && !["publishing", "uncertain"].includes(t.status));
}
function pubSyncPlatformFilterOptions() {
  const sel = $("pub-platform-filter");
  if (!sel) return;
  const wrap = sel.closest(".cs") || sel;
  wrap.style.display = GLOBAL_MODE ? "" : "none";
  if (!GLOBAL_MODE) {
    if (sel.value) { sel.value = ""; sel._csSync?.(); }
    return;
  }
  const allRows = Array.isArray(PUBLISH_TASKS) ? PUBLISH_TASKS : [];
  const counts = {};
  for (const t of allRows) {
    if (t.platform) counts[t.platform] = (counts[t.platform] || 0) + 1;
  }
  const cur = sel.value || "";
  const pfs = Object.keys(PF_NAME).filter(k => counts[k] > 0 || k === cur);
  const nextHtml = `<option value="">全部平台（${allRows.length}）</option>` + pfs.map(k => `<option value="${esc(k)}">${esc(PF_NAME[k] || k)}（${counts[k] || 0}）</option>`).join("");
  if (sel.dataset.optsKey !== nextHtml) {
    sel.dataset.optsKey = nextHtml;
    sel.innerHTML = nextHtml;
    sel.value = cur;
    sel._csSync?.();
  }
}
function pubSetStatusFilter(st) {
  const sel = $("pub-status-filter");
  if (!sel) return;
  sel.value = st || "";
  sel._csSync?.();
  renderPublishRows(true);
}
function renderPubStatusSummary() {
  const box = $("pub-status-summary");
  if (!box) return;
  const allRows = Array.isArray(PUBLISH_TASKS) ? PUBLISH_TASKS : [];
  if (!allRows.length) { box.innerHTML = ""; return; }
  const cur = $("pub-status-filter")?.value || "";
  const counts = { "": allRows.length, draft: 0, pending: 0, publishing: 0, done: 0, failed: 0, uncertain: 0 };
  for (const t of allRows) {
    if (t.status in counts) counts[t.status]++;
  }
  const items = [
    { v: "", label: "全部", n: counts[""] },
    { v: "draft", label: "草稿", n: counts.draft, tone: "draft" },
    { v: "pending", label: "排队", n: counts.pending, tone: "warn" },
    { v: "publishing", label: "执行中", n: counts.publishing, tone: "info" },
    { v: "done", label: "已发布", n: counts.done, tone: "ok" },
    { v: "failed", label: "失败", n: counts.failed, tone: "err" },
    { v: "uncertain", label: "待核对", n: counts.uncertain, tone: "warn" },
  ].filter(it => it.v === "" || it.n > 0 || it.v === cur);
  box.innerHTML = items.map(it =>
    `<button type="button" class="pub-stat-chip${it.v === cur ? " is-active" : ""}${it.tone ? ` tone-${it.tone}` : ""}" onclick="pubSetStatusFilter(${jsArg(it.v)})"><span>${it.label}</span><b class="num">${it.n}</b></button>`
  ).join("");
}
function pubHasFilters() {
  return Boolean($("pub-status-filter")?.value || (GLOBAL_MODE && $("pub-platform-filter")?.value)
    || $("pub-task-search")?.value.trim());
}
function pubFilteredRows() {
  const filter = $("pub-status-filter")?.value || "";
  const pfFilter = GLOBAL_MODE ? ($("pub-platform-filter")?.value || "") : "";
  const query = ($("pub-task-search")?.value || "").trim().toLocaleLowerCase();
  const allRows = Array.isArray(PUBLISH_TASKS) ? PUBLISH_TASKS : [];
  const exactIds = /^#\d+(?:,\d+)*$/.test(query) ? new Set(query.slice(1).split(",").map(Number)) : null;
  return allRows.filter(t => {
    if (pfFilter && t.platform !== pfFilter) return false;
    if (filter && t.status !== filter) return false;
    if (!query) return true;
    if (exactIds) return exactIds.has(t.id);
    const accObj = (typeof findAnyAccount === "function" && findAnyAccount(t.account_id)) || ACCOUNTS.find(a => a.id === t.account_id);
    const accName = accObj ? (accObj.alias || accObj.nickname || "") : "";
    const pfName = PF_NAME[t.platform] || t.platform || "";
    const stName = pubStatusLabel(t);
    return [t.title, t.desc, t.topics, accName, pfName, stName, t.error, t.blocked_reason].filter(Boolean).join(" ").toLocaleLowerCase().includes(query);
  });
}
function syncPubSelectionBar() {
  const allRows = pubFilteredRows();
  const validIds = new Set(allRows.filter(pubIsRemovableTask).map(t => t.id));
  for (const id of [...PUB_SELECTED_TASKS]) { if (!validIds.has(id)) PUB_SELECTED_TASKS.delete(id); }
  const bar = $("pub-sel-bar"), info = $("pub-sel-info"), delBtn = $("pub-sel-delete-btn"), enqBtn = $("pub-sel-enqueue-btn");
  if (bar) bar.hidden = PUB_SELECTED_TASKS.size === 0;
  const draftSelected = allRows.filter(t => PUB_SELECTED_TASKS.has(t.id) && t.status === "draft" && !t.schedule_needs_confirmation);
  if (info) info.textContent = `已选择 ${PUB_SELECTED_TASKS.size} 条发布记录${draftSelected.length ? `（含 ${draftSelected.length} 条本地草稿）` : ""}`;
  if (enqBtn) {
    enqBtn.hidden = draftSelected.length === 0;
    enqBtn.innerHTML = `${ic("i-send")}批量入队（${draftSelected.length}）`;
  }
  if (delBtn) delBtn.innerHTML = `${ic("i-trash")}批量删除${PUB_SELECTED_TASKS.size ? `（${PUB_SELECTED_TASKS.size}）` : ""}`;
  const clearBtn = $("pub-clear-btn");
  if (clearBtn) {
    const filtered = pubHasFilters();
    clearBtn.disabled = filtered || validIds.size === 0;
    clearBtn.title = filtered ? "筛选中请勾选需要清理的记录，再使用批量删除" : "按状态清理当前平台范围的记录";
  }
  const allChk = $("pub-check-all");
  if (allChk) {
    const pageRemovable = PUB_CURRENT_PAGE_IDS.filter(id => validIds.has(id));
    const chosen = pageRemovable.filter(id => PUB_SELECTED_TASKS.has(id)).length;
    allChk.disabled = pageRemovable.length === 0;
    allChk.checked = pageRemovable.length > 0 && chosen === pageRemovable.length;
    allChk.indeterminate = chosen > 0 && chosen < pageRemovable.length;
  }
}
function onPubTaskSelect(id, checked) {
  if (checked) PUB_SELECTED_TASKS.add(Number(id));
  else PUB_SELECTED_TASKS.delete(Number(id));
  const row = document.querySelector(`#pub-table tr[data-pub-id="${Number(id)}"]`);
  if (row) row.classList.toggle("is-selected", checked);
  syncPubSelectionBar();
}
function toggleSelectAllPubTasks(checked) {
  const allRows = Array.isArray(PUBLISH_TASKS) ? PUBLISH_TASKS : [];
  const validIds = new Set(allRows.filter(pubIsRemovableTask).map(t => t.id));
  PUB_CURRENT_PAGE_IDS.filter(id => validIds.has(id)).forEach(id => {
    if (checked) PUB_SELECTED_TASKS.add(id); else PUB_SELECTED_TASKS.delete(id);
  });
  renderPublishRows();
}
function clearPubSelection() {
  PUB_SELECTED_TASKS.clear();
  renderPublishRows();
}
async function batchEnqueueSelectedPubTasks() {
  const allRows = pubFilteredRows();
  const drafts = allRows.filter(t => PUB_SELECTED_TASKS.has(t.id) && t.status === "draft" && !t.schedule_needs_confirmation);
  if (!drafts.length) { toast("所选记录中没有可入队的本地草稿", "info"); return; }
  const toPlatform = drafts.filter(t => t.publish_action === "draft").length;
  const destinations = [drafts.length > toPlatform && `正式发布 ${drafts.length - toPlatform} 条`,
    toPlatform > 0 && `存入平台草稿箱 ${toPlatform} 条`].filter(Boolean).join("，");
  if (!await uiConfirm({
    title: `批量入队 ${drafts.length} 条本地草稿`,
    message: `${destinations}。任务将按预约时间与账号风控间隔自动执行，确认入队吗？`,
    okText: "确认入队",
  })) return;
  const btn = $("pub-sel-enqueue-btn");
  let okCnt = 0, failCnt = 0;
  await withBusy(btn, "入队中", async () => {
    for (const d of drafts) {
      try {
        await api("/api/publish/" + d.id + "/enqueue", { method: "POST" });
        PUB_SELECTED_TASKS.delete(d.id);
        okCnt++;
      } catch (_) {
        failCnt++;
      }
    }
  });
  toast(failCnt ? `已入队 ${okCnt} 条，${failCnt} 条未成功` : `已批量入队 ${okCnt} 条草稿 ✓`, failCnt ? "info" : "ok");
  await refreshPublish();
  refreshTaskQueueBadge();
}
function pubStatusLabel(t) {
  if (!t) return "";
  if (t.status === "draft") return t.schedule_needs_confirmation ? "待确认预约" : "本地草稿";
  if (t.status === "done" && t.publish_action === "draft") return "已存平台草稿";
  if (t.status === "publishing" && t.publish_action === "draft") return "存草稿中";
  return PUB_ST[t.status] || t.status;
}
function pubStatusPill(t) {
  if (!t) return "pending";
  if (t.status === "draft") return t.schedule_needs_confirmation ? "pending" : "draft";
  return PUB_PILL[t.status] || "pending";
}
function openPubCoverPreview(taskId, title = "自定义封面") {
  return _pvOpen(async () => ({
    media_type: "images",
    desc: title || "自定义封面",
    medias: [{ url: `/api/publish/${taskId}/cover?t=${Date.now()}`, kind: "image", ext: "jpg", index: 0 }],
  }));
}
async function enqueuePublish(id) {
  const btn = evtBtn();
  await withBusy(btn, "入队中", async () => {
    try {
      await api("/api/publish/" + id + "/enqueue", { method: "POST" });
      toast("草稿已加入执行队列 ✓", "ok");
    } catch (e) {
      toast("入队失败:" + e.message, "err");
    }
  });
  refreshPublish();
}
async function editPublish(id, fromQueue = null) {
  const task = fromQueue?.task || PUBLISH_TASKS.find(x => x.id === id); if (!task) return;
  const pool = fromQueue?.accounts || (ALL_ACCOUNTS.length ? ALL_ACCOUNTS : ACCOUNTS);
  const accounts = pool.filter(a => a.platform === task.platform && a.account_role !== "crawler" && a.status === "active"
    && a.has_publish_session);
  if (fromQueue && !accounts.length) return suggestQueueLogin(task.platform, "发布");
  const accountOptions = '<option value="" disabled>请选择发布账号</option>' + accounts.map(a =>
    `<option value="${a.id}">${esc(a.alias || a.nickname || "账号")} #${a.id}${a.has_creator ? " · 创作号" : ""}</option>`
  ).join("");
  const isLocalDraft = task.status === "draft" && !task.schedule_needs_confirmation;
  let epCoverRemoved = false;
  let epPreviewBlobUrl = "";
  const value = await new Promise(res => {
    _uiResolve = res; _uiCancelVal = null;
    const curBili = task.bili_options || {};
    const curSh = task.channels_options || {};
    const fb = task.fb_options || {};
    const yt = task.yt_options || {};
    const fbProfile = task.platform === "facebook" && (fb.target_type || "profile") === "profile" && !fb.page_id && !fb.group_url;
    const visChoices = task.visibility_options || (["douyin", "kuaishou"].includes(task.platform)
      ? ["public", "friends", "private"] : ["xhs", "rednote"].includes(task.platform) ? ["public", "private"] : []);
    const visLabels = { public: "公开", friends: "好友可见", unlisted: "不公开（凭链接查看）", private: "仅自己可见" };
    const nestedVis = task.platform === "youtube" ? (yt.publish_as_private ? "private" : yt.visibility)
      : fbProfile ? (["only_me", "self"].includes(fb.privacy) ? "private" : fb.privacy)
        : task.platform === "bilibili" && curBili.is_only_self ? "private" : null;
    const curShPolicy = curSh.mount_strict === false ? "lenient" : (curSh.fallback_draft_on_mount_fail ? "fallback_draft" : "strict");
    _uiGetVal = () => ({
      account_id: +$("ep-account").value,
      title: $("ep-title").value.trim(),
      desc: $("ep-desc").value,
      topics: $("ep-topics").value.trim(),
      scheduled_at: $("ep-when").value || null,
      publish_action: $("ep-action") ? $("ep-action").value : (task.publish_action || "publish"),
      keep_draft: $("ep-save-mode") ? $("ep-save-mode").value === "draft" : false,
      ...($("ep-location") && { location: $("ep-location").value.trim() }),
      ...($("ep-visibility") && { visibility: $("ep-visibility").value }),
      ...($("ep-allowsave") && { allow_save: $("ep-allowsave").value !== "0" }),
      ...($("ep-tk-comment") && { allow_comment: $("ep-tk-comment").value !== "0" }),
      ...($("ep-tk-duet") && { allow_duet: $("ep-tk-duet").value !== "0" }),
      ...($("ep-tk-stitch") && { allow_stitch: $("ep-tk-stitch").value !== "0" }),
      ...(task.platform === "bilibili" ? {
        bili_options: {
          ...curBili,
          tid: +($("ep-bili-tid")?.value || curBili.tid || 21),
          copyright: +($("ep-bili-copyright")?.value || curBili.copyright || 1),
          source: ($("ep-bili-source")?.value ?? curBili.source ?? "").trim(),
          is_only_self: ($("ep-visibility")?.value || "public") === "private" ? 1 : 0,
        },
      } : {}),
      ...(task.platform === "shipinhao" ? {
        channels_options: {
          collection_name: ($("ep-sh-collection")?.value || "").trim(),
          link_type: $("ep-sh-link-type")?.value || "none",
          link_target: ($("ep-sh-link-type")?.value || "none") === "none" ? "" : ($("ep-sh-link-target")?.value || "").trim(),
          link_miniapp_name: ($("ep-sh-link-type")?.value || "none") === "miniapp" ? ($("ep-sh-miniapp-name")?.value || "").trim() : "",
          activity_name: ($("ep-sh-activity")?.value || "").trim(),
          declare_original: $("ep-sh-original")?.value === "1",
          mark_tag: $("ep-sh-mark-tag")?.value || "",
          mount_strict: ($("ep-sh-mount-policy")?.value || "strict") !== "lenient",
          fallback_draft_on_mount_fail: ($("ep-sh-mount-policy")?.value || "strict") === "fallback_draft",
        },
      } : {}),
    });
    const editCap = task.platform === "facebook" ? 5000 : task.platform === "twitter" ? (task.tw_options?.long_text ? 4000 : 280) : task.platform === "instagram" ? 2200 : task.platform === "youtube" ? 100 : task.platform === "bilibili" ? 80 : task.platform === "rednote" ? 40 : task.platform === "douyin" ? 30 : task.platform === "shipinhao" ? 16 : 20;
    const showVisOpts = visChoices.length > 1 && !["tiktok", "bilibili"].includes(task.platform)
      && (task.platform !== "facebook" || fbProfile);
    const mediaAccept = task.media_type === "video"
      ? (task.platform === "instagram" ? "video/*,image/*" : "video/*")
      : (task.platform === "instagram" ? "image/*,video/*" : "image/*");
    const mediaMulti = task.media_type !== "video" || task.platform === "instagram";
    $("ui-body").innerHTML = `
      <div><label class="field" for="ep-account">发布账号</label>
        <select id="ep-account">${accountOptions}</select></div>
      <div><label class="field" for="ep-title">标题（≤${editCap} 字）</label>
        <input id="ep-title" maxlength="${editCap}" value="${esc(task.title || "")}"></div>
      <div><label class="field" for="ep-desc">正文</label>
        <textarea id="ep-desc" rows="4">${esc(task.desc || "")}</textarea></div>
      <div><label class="field" for="ep-topics">话题</label>
        <input id="ep-topics" value="${esc(task.topics || "")}" placeholder="逗号分隔，不用带 #"></div>
      <div class="form-grid">
        <div><label class="field" for="ep-when">定时发布</label>
          <input type="datetime-local" id="ep-when" aria-label="定时发布（留空=尽快发）"></div>
        <div><label class="field" for="ep-action">提交模式</label>
          <select id="ep-action">
            <option value="publish">直接发布作品</option>
            <option value="draft">暂存到平台草稿箱</option>
          </select></div>
      </div>
      <div>
        <label class="field" for="ep-save-mode">保存后的队列状态</label>
        <select id="ep-save-mode">
          <option value="enqueue">保存并加入执行队列（排队等待执行）</option>
          <option value="draft">保存为 CreatorHub 本地草稿（暂不自动执行）</option>
        </select>
      </div>
      <div>
        <label class="field" for="ep-cover-file">自定义封面（JPG / PNG / WEBP，可选）</label>
        <div class="ep-cover-row" id="ep-cover-drop">
          <div class="ep-cover-thumb-wrap">
            ${task.has_cover ? `<img id="ep-cover-img" class="ep-cover-preview" src="${esc(task.cover_url || (`/api/publish/${task.id}/cover`))}?t=${Date.now()}" alt="当前封面" title="点击预览" onclick="openPubCoverPreview(${task.id}, ${jsArg(task.title || '自定义封面')})" onerror="this.style.display='none';if(this.nextElementSibling)this.nextElementSibling.style.display='grid'">` : `<img id="ep-cover-img" class="ep-cover-preview" style="display:none" alt="封面预览">`}
            <span class="ep-cover-ph" id="ep-cover-ph" style="${task.has_cover ? "display:none" : ""}">${ic("i-image")}</span>
          </div>
          <div class="ep-cover-meta">
            <b id="ep-cover-name">${task.has_cover ? esc(task.cover_name || "已设置自定义封面") : "未设置自定义封面（使用平台默认）"}</b>
            <small class="mut">支持点击选择或拖拽 JPG / PNG / WEBP 图片到此</small>
          </div>
          <div class="ep-cover-acts">
            <input type="file" id="ep-cover-file" accept=".jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp" hidden>
            <button type="button" class="ghost sm" id="ep-cover-pick">${ic("i-image")}<span>${task.has_cover ? "更换封面" : "选择封面"}</span></button>
            <button type="button" class="ghost sm danger" id="ep-cover-clear" style="${task.has_cover ? "" : "display:none"}">移除</button>
          </div>
        </div>
      </div>
      <div>
        <label class="field" for="ep-media-files">${task.media_count ? `替换媒体附件（当前已附 ${task.media_count} 个；留空则保持不变）` : "补充媒体附件（当前无附件，入队发布前请先上传）"}</label>
        <div class="filepick ep-media-drop" id="ep-media-drop">
          <input type="file" id="ep-media-files" class="filepick-input" accept="${mediaAccept}" ${mediaMulti ? "multiple" : ""} aria-label="选择替换媒体附件">
          <div class="filepick-cta">${ic("i-download")}<span><b>点击选择</b> 或拖拽${task.media_type === "video" ? "视频" : "图片/素材"}文件到此${task.media_count ? "替换原附件" : ""}</span></div>
          <div class="filepick-list" id="ep-media-list"></div>
        </div>
      </div>
      ${task.platform === "shipinhao" ? `<fieldset class="publish-permissions">
        <legend>视频号合集、链接挂载与发布设置</legend>
        <div class="publish-permission"><label class="field" for="ep-location">位置</label>
          <input id="ep-location" value="${esc(task.location || "")}" placeholder="城市或地点名"></div>
        <div class="publish-permission"><label class="field" for="ep-sh-collection">添加到合集</label>
          <input id="ep-sh-collection" list="pub-sh-collection-list" maxlength="60" value="${esc(curSh.collection_name || "")}" placeholder="填写账号已有合集名"></div>
        <div class="publish-permission"><label class="field" for="ep-sh-link-type">链接挂载</label>
          <select id="ep-sh-link-type">
            <option value="none">不挂载链接</option>
            <option value="native_drama">视频号剧集</option>
            <option value="mini_drama">小程序短剧</option>
            <option value="miniapp">小程序</option>
            <option value="finder_drama">付费合集·剧集</option>
            <option value="course">付费合集·课程</option>
            <option value="mp_article">公众号文章</option>
            <option value="red_envelope">红包封面</option>
          </select></div>
        <div class="publish-permission" id="ep-sh-link-target-wrap"><label class="field" for="ep-sh-link-target">挂载目标名称 / 链接</label>
          <input id="ep-sh-link-target" maxlength="500" value="${esc(curSh.link_target || "")}" placeholder="剧集/短剧/小程序名或文章链接"></div>
        <div class="publish-permission" id="ep-sh-miniapp-wrap"><label class="field" for="ep-sh-miniapp-name">小程序名称（可选）</label>
          <input id="ep-sh-miniapp-name" maxlength="80" value="${esc(curSh.link_miniapp_name || "")}" placeholder="辅助定位绑定小程序"></div>
        <div class="publish-permission"><label class="field" for="ep-sh-activity">参与活动</label>
          <input id="ep-sh-activity" maxlength="80" value="${esc(curSh.activity_name || "")}" placeholder="活动名（可选）"></div>
        <div class="publish-permission"><label class="field" for="ep-sh-mark-tag">视频标注</label>
          <select id="ep-sh-mark-tag">
            <option value="">默认不设置</option>
            <option value="无需标注">无需标注</option>
            <option value="含AI生成内容">含AI生成内容</option>
            <option value="内容为虚构剧情，仅供娱乐">内容为虚构剧情，仅供娱乐</option>
            <option value="个人观点，仅供参考">个人观点，仅供参考</option>
            <option value="内容包含营销广告">内容包含营销广告</option>
          </select></div>
        <div class="publish-permission"><label class="field" for="ep-sh-original">声明原创</label>
          <select id="ep-sh-original"><option value="0">不声明</option><option value="1">勾选声明原创</option></select></div>
        <div class="publish-permission"><label class="field" for="ep-sh-mount-policy">挂载失败策略</label>
          <select id="ep-sh-mount-policy">
            <option value="strict">严格拦截（推荐）</option>
            <option value="fallback_draft">失败自动转草稿</option>
            <option value="lenient">宽松继续发表</option>
          </select></div>
      </fieldset>` : ""}
      ${showVisOpts ? `<fieldset class="publish-permissions">
        <legend>互动与权限</legend>
        <div class="publish-permission"><label class="field" for="ep-visibility">谁可以看</label>
          <select id="ep-visibility">${visChoices.map(v => `<option value="${esc(v)}">${esc(visLabels[v] || v)}</option>`).join("")}</select></div>
        ${task.platform === "douyin" ? `<div class="publish-permission"><label class="field" for="ep-allowsave">保存权限</label>
          <select id="ep-allowsave"><option value="1">允许他人保存</option><option value="0">不允许</option></select></div>` : ""}
      </fieldset>` : ""}
      ${task.platform === "tiktok" ? `<fieldset class="publish-permissions">
        <legend>TikTok 可见范围与互动</legend>
        <div class="publish-permission"><label class="field" for="ep-visibility">谁可以看</label>
          <select id="ep-visibility"><option value="public">所有人</option><option value="friends">好友</option><option value="private">仅自己</option></select></div>
        <div class="publish-permission"><label class="field" for="ep-tk-comment">评论</label>
          <select id="ep-tk-comment"><option value="1">允许</option><option value="0">关闭</option></select></div>
        <div class="publish-permission"><label class="field" for="ep-tk-duet">Duet</label>
          <select id="ep-tk-duet"><option value="1">允许</option><option value="0">关闭</option></select></div>
        <div class="publish-permission"><label class="field" for="ep-tk-stitch">Stitch</label>
          <select id="ep-tk-stitch"><option value="1">允许</option><option value="0">关闭</option></select></div>
      </fieldset>` : ""}
      ${task.platform === "bilibili" ? `<fieldset class="publish-permissions">
        <legend>哔哩哔哩投稿设置</legend>
        <div class="publish-permission"><label class="field" for="ep-bili-tid">分区 tid</label>
          <input id="ep-bili-tid" type="number" min="1" value="${Number(curBili.tid || 21)}"></div>
        <div class="publish-permission"><label class="field" for="ep-bili-copyright">稿件类型</label>
          <select id="ep-bili-copyright"><option value="1">自制</option><option value="2">转载</option></select></div>
        <div class="publish-permission"><label class="field" for="ep-bili-source">转载来源</label>
          <input id="ep-bili-source" value="${esc(curBili.source || "")}" placeholder="转载时填写出处"></div>
        <div class="publish-permission"><label class="field" for="ep-visibility">可见范围</label>
          <select id="ep-visibility"><option value="public">公开可见</option><option value="private">仅自己可见</option></select></div>
      </fieldset>` : ""}`;
    $("ep-account").value = accounts.some(a => a.id === task.account_id) ? String(task.account_id) : "";
    $("ep-when").value = localDateTimeValue(task.scheduled_at);
    if ($("ep-action")) $("ep-action").value = task.publish_action === "draft" ? "draft" : "publish";
    if ($("ep-save-mode")) $("ep-save-mode").value = isLocalDraft || fromQueue ? "draft" : "enqueue";
    const visSelect = $("ep-visibility");
    if (visSelect) {
      const conflict = nestedVis && task.visibility && nestedVis !== task.visibility;
      visSelect.value = conflict ? "" : nestedVis || task.visibility || "";
      if (!visSelect.value) {
        const pending = new Option("请重新确认可见范围", "", true, true);
        pending.disabled = true;
        visSelect.prepend(pending);
      }
    }
    if ($("ep-allowsave")) $("ep-allowsave").value = task.allow_save === false ? "0" : "1";
    if ($("ep-tk-comment")) $("ep-tk-comment").value = task.allow_comment === false ? "0" : "1";
    if ($("ep-tk-duet")) $("ep-tk-duet").value = task.allow_duet === false ? "0" : "1";
    if ($("ep-tk-stitch")) $("ep-tk-stitch").value = task.allow_stitch === false ? "0" : "1";
    if ($("ep-bili-copyright")) $("ep-bili-copyright").value = String(curBili.copyright || 1);
    if ($("ep-sh-link-type")) {
      $("ep-sh-link-type").value = curSh.link_type || "none";
      const syncEpSh = () => {
        const lt = $("ep-sh-link-type")?.value || "none";
        if ($("ep-sh-link-target-wrap")) $("ep-sh-link-target-wrap").style.display = lt === "none" ? "none" : "";
        if ($("ep-sh-miniapp-wrap")) $("ep-sh-miniapp-wrap").style.display = lt === "miniapp" ? "" : "none";
      };
      $("ep-sh-link-type").addEventListener("change", syncEpSh);
      syncEpSh();
    }
    if ($("ep-sh-mark-tag")) $("ep-sh-mark-tag").value = curSh.mark_tag || "";
    if ($("ep-sh-original")) $("ep-sh-original").value = curSh.declare_original ? "1" : "0";
    if ($("ep-sh-mount-policy")) $("ep-sh-mount-policy").value = curShPolicy;
    const epCoverInput = $("ep-cover-file");
    const epCoverImg = $("ep-cover-img");
    const epCoverPh = $("ep-cover-ph");
    const epCoverName = $("ep-cover-name");
    const epCoverClear = $("ep-cover-clear");
    const epCoverPick = $("ep-cover-pick");
    const epCoverDrop = $("ep-cover-drop");
    let epPickedCoverFile = null;
    const applyEpCoverFile = f => {
      if (!f) return;
      epPickedCoverFile = f;
      epCoverRemoved = false;
      if (epPreviewBlobUrl) URL.revokeObjectURL(epPreviewBlobUrl);
      epPreviewBlobUrl = URL.createObjectURL(f);
      if (epCoverImg) { epCoverImg.src = epPreviewBlobUrl; epCoverImg.style.display = ""; epCoverImg.onclick = null; }
      if (epCoverPh) epCoverPh.style.display = "none";
      if (epCoverName) epCoverName.textContent = `新封面：${f.name}`;
      if (epCoverPick) { const sp = epCoverPick.querySelector("span"); if (sp) sp.textContent = "更换封面"; }
      if (epCoverClear) epCoverClear.style.display = "";
    };
    if (epCoverPick && epCoverInput) epCoverPick.addEventListener("click", () => epCoverInput.click());
    if (epCoverInput) {
      epCoverInput.addEventListener("change", () => applyEpCoverFile(epCoverInput.files && epCoverInput.files[0]));
    }
    if (epCoverDrop) {
      epCoverDrop.addEventListener("dragover", e => { e.preventDefault(); epCoverDrop.classList.add("drag"); });
      epCoverDrop.addEventListener("dragleave", e => { if (!epCoverDrop.contains(e.relatedTarget)) epCoverDrop.classList.remove("drag"); });
      epCoverDrop.addEventListener("drop", e => {
        e.preventDefault(); epCoverDrop.classList.remove("drag");
        const f = [...(e.dataTransfer?.files || [])].find(x => /^image\/(jpeg|png|webp)$/i.test(x.type) || /\.(jpe?g|png|webp)$/i.test(x.name));
        if (f) applyEpCoverFile(f);
      });
    }
    if (epCoverClear) {
      epCoverClear.addEventListener("click", () => {
        epCoverRemoved = true;
        epPickedCoverFile = null;
        if (epCoverInput) epCoverInput.value = "";
        if (epCoverImg) epCoverImg.style.display = "none";
        if (epCoverPh) epCoverPh.style.display = "";
        if (epCoverName) epCoverName.textContent = "已移除自定义封面（保存后生效）";
        if (epCoverPick) { const sp = epCoverPick.querySelector("span"); if (sp) sp.textContent = "选择封面"; }
        epCoverClear.style.display = "none";
      });
    }
    const epMediaInput = $("ep-media-files");
    const epMediaDrop = $("ep-media-drop");
    const epMediaList = $("ep-media-list");
    let epPickedMediaFiles = [];
    const epMediaBlobUrls = [];
    const renderEpMediaList = () => {
      while (epMediaBlobUrls.length) URL.revokeObjectURL(epMediaBlobUrls.pop());
      if (!epMediaList) return;
      if (!epPickedMediaFiles.length) { epMediaList.innerHTML = ""; return; }
      epMediaList.innerHTML = epPickedMediaFiles.map((f, idx) => {
        let thumb = `<span class="fp-ph">${ic(f.type?.startsWith("video/") ? "i-film" : "i-image")}</span>`;
        if (f.type?.startsWith("image/")) {
          const u = URL.createObjectURL(f);
          epMediaBlobUrls.push(u);
          thumb = `<img src="${u}" alt="">`;
        }
        return `<span class="fp-chip">${thumb}<span title="${esc(f.name)}">${esc(f.name)}</span><button type="button" data-ep-rm="${idx}" aria-label="移除 ${esc(f.name)}">${ic("i-x")}</button></span>`;
      }).join("");
      epMediaList.querySelectorAll("[data-ep-rm]").forEach(btn => {
        btn.addEventListener("click", e => {
          e.preventDefault(); e.stopPropagation();
          const i = Number(btn.dataset.epRm);
          epPickedMediaFiles.splice(i, 1);
          if (!epPickedMediaFiles.length && epMediaInput) epMediaInput.value = "";
          renderEpMediaList();
        });
      });
    };
    if (epMediaInput) {
      epMediaInput.addEventListener("change", () => {
        const picked = Array.from(epMediaInput.files || []);
        if (picked.length) { epPickedMediaFiles = mediaMulti ? picked : picked.slice(0, 1); renderEpMediaList(); }
      });
    }
    if (epMediaDrop) {
      epMediaDrop.addEventListener("dragover", e => { e.preventDefault(); epMediaDrop.classList.add("drag"); });
      epMediaDrop.addEventListener("dragleave", e => { if (!epMediaDrop.contains(e.relatedTarget)) epMediaDrop.classList.remove("drag"); });
      epMediaDrop.addEventListener("drop", e => {
        e.preventDefault(); epMediaDrop.classList.remove("drag");
        const dropped = Array.from(e.dataTransfer?.files || []);
        if (dropped.length) { epPickedMediaFiles = mediaMulti ? dropped : dropped.slice(0, 1); renderEpMediaList(); }
      });
    }
    ["ep-account", "ep-action", "ep-save-mode", "ep-visibility", "ep-allowsave", "ep-tk-comment", "ep-tk-duet", "ep-tk-stitch", "ep-bili-copyright", "ep-sh-link-type", "ep-sh-mark-tag", "ep-sh-original", "ep-sh-mount-policy"].forEach(key => { const el = $(key); if (el) enhanceSelect(el); });
    enhanceDateTime($("ep-when"));
    _uiOpen(fromQueue ? "修正发布任务 #" + id : isLocalDraft ? "编辑本地草稿" : "编辑发布任务",
      fromQueue ? "默认仅保存到本地。请先核对平台是否已发布，确定需要重试后再选择「保存并加入执行队列」。"
        : `当前已附 ${task.media_count || 0} 个媒体文件。可调整文案、自定义封面、草稿/发布模式与附件。`, {
      okText: "保存修改", wide: true, icon: "i-send",
      submit: async value => {
        if (!value.account_id) uiEditorError("请选择发布账号", "ep-account");
        if ($("ep-visibility") && !value.visibility) uiEditorError("请重新选择可见范围", "ep-visibility");
        const payload = { ...value, scheduled_at: scheduleToApi(value.scheduled_at) };
        if (value.visibility && nestedVis && value.visibility !== nestedVis) {
          if (task.platform === "youtube") payload.yt_options = { ...yt, visibility: value.visibility, publish_as_private: false };
          if (fbProfile) payload.fb_options = { ...fb, privacy: value.visibility };
        }
        if (fromQueue) payload.retry_failed = true;
        const newCoverFile = epPickedCoverFile || (epCoverInput && epCoverInput.files && epCoverInput.files[0]);
        if (newCoverFile) {
          payload.cover_path = await uploadSingleCoverFile(newCoverFile);
        } else if (epCoverRemoved) {
          payload.cover_path = "";
        }
        const newMediaFiles = epPickedMediaFiles.length ? epPickedMediaFiles : Array.from((epMediaInput && epMediaInput.files) || []);
        if (newMediaFiles.length) {
          if (task.platform === "instagram") payload.media_type = instagramMediaType(newMediaFiles);
          const fd = new FormData();
          for (const f of newMediaFiles) fd.append("files", f);
          const up = await api("/api/publish/upload", { method: "POST", body: fd });
          payload.media_paths = (up.files || []).map(f => f.path);
        }
        return api("/api/publish/" + id, {
          method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
        });
      },
    });
  });
  if (epPreviewBlobUrl) { URL.revokeObjectURL(epPreviewBlobUrl); epPreviewBlobUrl = ""; }
  if (value === null) return;
  toast(value.keep_draft ? "本地草稿已保存" : "发布任务已更新", "ok");
  if (!fromQueue) refreshPublish();
}
function renderPublishStepsHtml(steps = []) {
  if (!Array.isArray(steps) || !steps.length) return "";
  return `<div class="pub-stepper">${steps.map(st => {
    const cls = st.state === "done" ? "done" : st.state === "warn" ? "warn" : st.state === "active" ? "active" : "";
    return `<span class="pub-step ${cls}">${esc(st.label)}</span>`;
  }).join("")}</div>`;
}
function inferPublishStepsClient(stage) {
  const labels = ["准备环境", "上传媒体", "填写文案", "校验/验证", "提交确认"];
  const text = String(stage || "");
  let idx = 0;
  if (/提交|点击发布|确认发布|完成发布|等待结果/.test(text)) idx = 4;
  else if (/验证|滑块|扫码|验证码|校验|风控/.test(text)) idx = 3;
  else if (/标题|正文|文案|话题|分区|标签|填写/.test(text)) idx = 2;
  else if (/上传|素材|视频|图片|封面|转码/.test(text)) idx = 1;
  const warn = /安全验证|验证码|滑块|扫码/.test(text);
  return labels.map((label, i) => ({
    label,
    state: i < idx ? "done" : i === idx ? (warn ? "warn" : "active") : "pending",
  }));
}
const PUB_VERIFY_TOASTED = new Set();
if (typeof window !== "undefined") {
  window.addEventListener("creatorhub:progress:update", e => {
    const task = e.detail?.task;
    if (!task || task.category !== "publish") return;
    const tid = Number(task.extra?.task_id || 0);
    if (!tid) return;
    const stageText = String(task.phase_label || "").trim();
    const rowStage = $(`pub-stage-${tid}`);
    if (rowStage && stageText) rowStage.textContent = stageText;
    const rowStepper = $(`pub-stepper-${tid}`);
    if (rowStepper) {
      rowStepper.innerHTML = renderPublishStepsHtml(task.steps?.length ? task.steps : inferPublishStepsClient(stageText));
    }
    if (task.status === "waiting_user" && stageText && !PUB_VERIFY_TOASTED.has(`${tid}:${stageText}`)) {
      PUB_VERIFY_TOASTED.add(`${tid}:${stageText}`);
      toast(stageText, "info", 10000);
    }
    if (["completed", "failed", "canceled"].includes(task.status)) {
      const isDraftTask = task.extra?.publish_action === "draft" || /草稿/.test(stageText);
      if (task.status === "completed") toast(`「${task.title}」${isDraftTask ? "已存平台草稿 ✓" : "发布成功 ✓"}`, "ok", 5500);
      else if (task.status === "failed" && task.error) toast(`${isDraftTask ? "平台草稿保存" : "发布"}未成功：${task.error}`, "err", 7000);
      if (typeof CURRENT_TAB !== "undefined" && CURRENT_TAB === "publish") refreshPublish();
    }
  });
}

function renderPublishRows(resetPage = false) {
  const tbody = $("pub-table");
  if (!tbody) return;
  if (resetPage) {
    PUB_PAGE = 1;
    PUB_SELECTED_TASKS.clear();
  }
  pubSyncPlatformFilterOptions();
  renderPubStatusSummary();
  const filter = $("pub-status-filter")?.value || "";
  const pfFilter = GLOBAL_MODE ? ($("pub-platform-filter")?.value || "") : "";
  const query = ($("pub-task-search")?.value || "").trim();
  const allRows = Array.isArray(PUBLISH_TASKS) ? PUBLISH_TASKS : [];
  const rows = pubFilteredRows();
  const pages = Math.max(1, Math.ceil(rows.length / PUB_PAGE_SIZE));
  if (PUB_PAGE > pages) PUB_PAGE = pages;
  const start = (PUB_PAGE - 1) * PUB_PAGE_SIZE;
  const pageRows = rows.slice(start, start + PUB_PAGE_SIZE);
  PUB_CURRENT_PAGE_IDS = pageRows.map(t => t.id);
  if ($("tb-pub")) $("tb-pub").textContent = allRows.length;
  if ($("pub-task-count")) {
    $("pub-task-count").textContent = !allRows.length
      ? ""
      : (query || filter || pfFilter)
        ? `筛选 ${fmtNum(rows.length)} / ${fmtNum(allRows.length)} 条`
        : `共 ${fmtNum(allRows.length)} 条`;
  }
  tbody.innerHTML = pageRows.map(t => {
    const accObj = (typeof findAnyAccount === "function" && findAnyAccount(t.account_id)) || ACCOUNTS.find(a => a.id === t.account_id);
    const pubAcc = accObj ? (accObj.alias || accObj.nickname || `账号 #${t.account_id}`) : (t.account_id ? `账号 #${t.account_id}` : "—");
    const pfColor = (typeof PF_BRAND_COLOR !== "undefined" && PF_BRAND_COLOR[t.platform]) || "#64748b";
    const pfBadge = GLOBAL_MODE ? `<span class="mx-mini-pf inline pub-pf-pill" style="--pf-c:${pfColor}">${esc(PF_NAME[t.platform] || t.platform)}</span>` : "";
    const liveTask = window.CreatorHubProgress?.getTask?.(`publish:${t.id}`);
    const stageText = String(liveTask?.phase_label || t.live_stage || "执行中，请等待结果");
    const stepsHtml = t.status === "publishing"
      ? `<div id="pub-stepper-${t.id}">${renderPublishStepsHtml(liveTask?.steps?.length ? liveTask.steps : inferPublishStepsClient(stageText))}</div>`
      : "";
    const isLocalDraft = t.status === "draft" && !t.schedule_needs_confirmation;
    const isPlatformDraft = t.publish_action === "draft";
    const metaBadges = [];
    if (isPlatformDraft) {
      metaBadges.push(`<span class="pub-badge-mini draft" title="执行后保存到目标平台草稿箱，不公开发布">平台草稿</span>`);
    }
    if (t.has_cover) {
      const coverSrc = esc(t.cover_url || `/api/publish/${t.id}/cover`);
      metaBadges.push(`<button type="button" class="pub-cover-chip" title="点击预览自定义封面：${esc(t.cover_name || '')}" onclick="openPubCoverPreview(${t.id}, ${jsArg(t.title || '自定义封面')})"><img class="pub-cover-thumb" src="${coverSrc}" alt="" loading="lazy" onerror="this.style.display='none'"><span>自定义封面</span></button>`);
    }
    if (t.platform === "shipinhao" && t.channels_options) {
      const ch = t.channels_options;
      if (ch.collection_name) {
        metaBadges.push(`<span class="pub-badge-mini mount" title="视频号合集：${esc(ch.collection_name)}">合集 · ${esc(ch.collection_name.slice(0, 14))}</span>`);
      }
      if (ch.link_type && ch.link_type !== "none") {
        const lm = CHANNELS_LINK_META[ch.link_type] || { label: ch.link_type };
        const shortTarget = ch.link_target ? ` · ${ch.link_target.slice(0, 14)}` : "";
        metaBadges.push(`<span class="pub-badge-mini mount" title="${esc(lm.label + (ch.link_target ? '：' + ch.link_target : ''))}">${esc(lm.label + shortTarget)}</span>`);
      }
      if (ch.declare_original) {
        metaBadges.push(`<span class="pub-badge-mini" title="勾选视频号声明原创">原创</span>`);
      }
      if (ch.mark_tag) {
        metaBadges.push(`<span class="pub-badge-mini" title="视频标注：${esc(ch.mark_tag)}">${esc(ch.mark_tag.slice(0, 10))}</span>`);
      }
    }
    const mediaCell = isLocalDraft && !(t.media_count || 0) && t.platform !== "twitter" && t.platform !== "facebook"
      ? `<span class="pub-media-tag is-empty">未选素材</span>`
      : ((t.platform === "twitter" || t.platform === "facebook") && !(t.media_count || 0)
        ? `<span class="pub-media-tag">纯文本</span>`
        : `<span class="pub-media-tag">${t.media_type === "video" ? "视频" : "图文"} <b class="num">${t.media_count || 0}</b></span>`);
    const openInCreatorBrowser = Boolean(
      isPlatformDraft
      || ["kuaishou", "shipinhao", "tiktok"].includes(t.platform)
      || (t.platform === "bilibili" && String(t.result_url || "").includes("member.bilibili.com"))
    );
    const resultLink = t.result_url
      ? (openInCreatorBrowser
        ? `<a class="pub-ext-link" href="javascript:void(0)" onclick="openPubInBrowser(${Number(t.account_id)}, ${jsArg(t.result_url)}, ${jsArg(t.platform)}, ${jsArg(t.publish_action || 'publish')})">${isPlatformDraft ? "打开草稿箱" : "查看"}</a>`
        : `<a class="pub-ext-link" href="${esc(safeHttpUrl(t.result_url))}" target="_blank" rel="noopener noreferrer">查看</a>`)
      : "";
    const cleanErr = cleanLogText(t.error || "");
    const cleanBlocked = cleanLogText(t.blocked_reason || "");
    const statusNoteHtml = t.status === "publishing"
      ? `<div class="pub-row-note is-info" id="pub-stage-${t.id}">${esc(stageText)}</div>${stepsHtml}`
      : (t.status === "pending" && cleanBlocked
        ? `<div class="pub-row-note is-warn" title="${esc(cleanBlocked)}（点击展开/收起）" onclick="this.classList.toggle('is-expanded')">${esc(cleanBlocked)}</div>`
        : (t.status === "failed" && cleanErr
          ? `<div class="pub-row-note is-err" title="${esc(cleanErr)}（点击展开/收起）" onclick="this.classList.toggle('is-expanded')">${esc(cleanErr)}</div>`
          : ""));
    const runLabel = isPlatformDraft ? "立即存草稿" : "立即发布";
    const selectable = pubIsRemovableTask(t);
    const checked = PUB_SELECTED_TASKS.has(t.id);
    const titleStr = t.title || "(无标题)";
    return `<tr data-pub-id="${t.id}"${query.startsWith("#") ? ' data-located="true" tabindex="-1"' : ""}${checked ? ' class="is-selected"' : ""}>
    <td class="task-check-cell"><input type="checkbox" ${selectable ? "" : "disabled"} ${checked ? "checked" : ""} onchange="onPubTaskSelect(${t.id}, this.checked)" aria-label="选择发布任务 #${t.id}"></td>
    <td class="pub-title-cell"><div class="pub-title-main" title="${esc(titleStr)}">${esc(titleStr)}</div>${metaBadges.length ? `<div class="pub-meta-badges">${metaBadges.join("")}</div>` : ""}</td>
    <td class="pub-acc-cell"><div class="pub-acc-wrap">${pfBadge}<span class="pub-acc-name" title="${esc(pubAcc)}">${esc(pubAcc)}</span></div></td>
    <td>${mediaCell}</td>
    <td><span class="pub-src-text">${t.source_platform ? esc(PF_NAME[t.source_platform] || t.source_platform) + " 转发" : "手动"}</span></td>
    <td class="pub-time-cell mut num"><div>${t.scheduled_at ? new Date(t.scheduled_at).toLocaleString(undefined, { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }) : "尽快"}</div>${t.next_allowed_at ? `<div class="pub-risk-eta" title="预约保持不变，同时等待风控间隔结束 · ${esc(riskTime(t.next_allowed_at))}">风控 ${esc(riskTime(t.next_allowed_at))}</div>` : ""}</td>
    <td class="pub-status-cell"><div class="pub-status-row"><span class="pill ${pubStatusPill(t)}">${pubStatusLabel(t)}</span>${cleanErr && t.status !== "failed" ? `<span class="warn-ic" title="${esc(cleanErr)}">${ic("i-info")}</span>` : ""}${resultLink}</div>${statusNoteHtml}</td>
    <td class="acttd"><div class="pub-row-actions">
      ${t.media_count ? `<button type="button" class="ghost sm" onclick="openMediaLibrary('publish',${t.id})">复用素材</button>` : ""}
      ${isLocalDraft ? `<button type="button" class="ghost sm pub-act-primary" onclick="enqueuePublish(${t.id})">${isPlatformDraft ? "入草稿队列" : "入队发布"}</button>` : ""}
      ${(isLocalDraft || ["pending", "failed"].includes(t.status)) ? `<button type="button" class="ghost sm" onclick="runPublish(${t.id})">${runLabel}</button>` : ""}
      ${["draft", "pending", "failed", "canceled"].includes(t.status) ? `<button type="button" class="ghost sm" onclick="editPublish(${t.id})">${t.schedule_needs_confirmation ? "确认预约" : "编辑"}</button>` : ""}
      ${t.status === "uncertain" ? `<button type="button" class="ghost sm pub-act-primary" onclick="resolveTaskResult('publishes',${t.id})">核对结果</button>` : t.status === "publishing" ? "" : `<button type="button" class="ghost sm pub-icon-del" onclick="delPublish(${t.id})" title="删除发布任务" aria-label="删除发布任务 #${t.id}">${ic("i-trash")}</button>`}
    </div></td></tr>`;
  }).join("") || empty(8, (query || filter || pfFilter) ? "没有匹配的发布任务" : "暂无发布任务", "i-send",
      (query || filter || pfFilter) ? "可调整搜索关键词、平台或状态筛选"
      : PLATFORM === "kuaishou" ? "上传图集/视频加入队列或存为本地草稿(发布到快手创作平台)"
      : PLATFORM === "douyin" ? "上传图集/视频加入队列或存为本地草稿(发布到抖音创作平台)"
      : PLATFORM === "tiktok" ? "上传单个视频加入队列或存为本地草稿(发布到 TikTok Studio)"
      : PLATFORM === "bilibili" ? "上传视频稿件或图文动态加入队列或存为本地草稿(发布到哔哩哔哩创作中心)"
      : PLATFORM === "instagram" ? "上传单图 / 轮播 / Reels / Story 加入队列(发布到 Instagram)"
      : PLATFORM === "twitter" ? "编写纯文本推文，或上传最多 4 图 / 单个视频加入队列(发布到 X / Twitter)"
      : PLATFORM === "facebook" ? "编写纯文本帖子，或上传最多 20 图 / 单个视频加入队列(发布到 Facebook 主页/公共主页/群组/Story)"
      : PLATFORM === "youtube" ? "上传视频或 Shorts 加入队列(通过 YouTube Studio 自动完成填写与发布)"
      : "上传图集/视频加入队列、存为本地草稿，或在作品列表一键跨平台转发");
  if (typeof renderRichPager === "function") {
    renderRichPager($("pub-pager"), {
      page: PUB_PAGE,
      pages,
      total: rows.length,
      pageSize: PUB_PAGE_SIZE,
      pageSizes: [10, 20, 50],
      unitLabel: "条",
      ariaLabel: "发布记录分页导航",
      onPage: p => { PUB_PAGE = p; renderPublishRows(); },
      onPageSize: sz => { PUB_PAGE_SIZE = sz; PUB_PAGE = 1; renderPublishRows(); },
    });
  }
  syncPubSelectionBar();
}

function openPublishRecords(ids, platform = "") {
  const target = String(ids || "");
  if (!GLOBAL_MODE && platform && platform !== PLATFORM) switchPlatform(platform);
  switchTab("publish", true);
  for (const name of ["pub-platform-filter", "pub-status-filter"]) {
    const control = $(name);
    if (control) { control.value = ""; control._csSync?.(); }
  }
  $("pub-task-search").value = /^\d+(?:,\d+)*$/.test(target) ? "#" + target : "";
  renderPublishRows(true);
  requestAnimationFrame(() => {
    if (CURRENT_TAB !== "publish") return;
    window.CreatorHubWorkbench?.showSection?.("publish", "records");
    refreshPublish().then(() => {
      if (CURRENT_TAB !== "publish") return;
      const row = $("pub-table")?.querySelector("tr[data-located]");
      row?.focus({ preventScroll: true });
      row?.scrollIntoView({ block: "center" });
    }).catch(e => toast("发布记录加载失败：" + e.message, "err"));
  });
}

async function refreshPublish() {
  const isCurrent = beginViewRequest("publish");
  if (!$("pub-table")) return;
  const rows = await api("/api/publish" + (GLOBAL_MODE ? "" : "?platform=" + (pfHasPublish(PLATFORM) ? PLATFORM : "xhs")));
  if (!isCurrent()) return;
  PUBLISH_TASKS = rows;
  renderPublishRows();
}
// 创作平台管理页/草稿箱必须复用账号自己的登录态，不能交给系统浏览器。
async function openPubInBrowser(accountId, url, platform = "shipinhao", publishAction = "publish") {
  if (!accountId) { toast("缺少账号信息", "err"); return; }
  const isDraft = publishAction === "draft";
  const pfLabel = PF_NAME[platform] || "创作平台";
  const pageName = isDraft
    ? `${pfLabel}草稿箱`
    : (platform === "kuaishou" ? "快手作品管理页"
      : platform === "tiktok" ? "TikTok Studio 内容页"
      : platform === "bilibili" ? "哔哩哔哩稿件管理页"
      : platform === "shipinhao" ? "视频号管理页" : `${pfLabel}创作页`);
  toast("正在用该账号浏览器打开" + pageName + "…", "info", 5000);
  try {
    await api("/api/accounts/" + accountId + "/open-browser?url=" + encodeURIComponent(url || ""), { method: "POST" });
  } catch (e) { toast("打开失败:" + e.message, "err"); }
}
async function runPublish(id, closeOpenBrowser = false) {
  const btn = closeOpenBrowser ? null : evtBtn();
  const taskMeta = PUBLISH_TASKS.find(item => item.id === id);
  const isPlatformDraft = taskMeta?.publish_action === "draft";
  let res = null;
  await withBusy(btn, "启动中", async () => {
    try {
      const qs = `?async_mode=true${closeOpenBrowser ? "&close_open_browser=true" : ""}`;
      res = await api("/api/publish/" + id + "/run-now" + qs, { method: "POST" });
      if (!res?.ok && res?.blocked_by === "open_browser" && !closeOpenBrowser) {
        return;
      }
      if (res?.ok && res?.queued) {
        toast(closeOpenBrowser
          ? `已关闭手动窗口并启动后台${isPlatformDraft ? "保存平台草稿" : "发布"}，步骤进度将实时推送`
          : `已启动后台${isPlatformDraft ? "保存平台草稿" : "发布"}，步骤进度可在列表与右上角活动中心实时查看`, "info", 5500);
      } else {
        toast(res.ok ? (isPlatformDraft ? "已存平台草稿 ✓" : "发布成功 ✓") : "执行未成功:" + (res.error || ""), res.ok ? "ok" : "err", 6000);
      }
    } catch (e) { toast("启动失败:" + e.message, "err"); }
  });
  if (res && !res.ok && res.blocked_by === "open_browser" && !closeOpenBrowser) {
    const task = PUBLISH_TASKS.find(item => item.id === id);
    const aid = res.account_id || task?.account_id;
    const accObj = aid ? ((typeof findAnyAccount === "function" && findAnyAccount(aid)) || ACCOUNTS.find(a => a.id === aid)) : null;
    const accLabel = accObj ? (accObj.alias || accObj.nickname || `账号 #${aid}`) : (aid ? `账号 #${aid}` : "该账号");
    const ok = await uiConfirm({
      title: "该账号的浏览器窗口仍开着",
      message: `账号「${accLabel}」手动打开的独立浏览器窗口尚未关闭，为避免 Profile 冲突当前无法同时执行。是否先自动保存登录态并关闭该窗口，然后立即${isPlatformDraft ? "保存平台草稿" : "发布"}？`,
      okText: isPlatformDraft ? "关闭窗口并存草稿" : "关闭窗口并发布",
    });
    if (ok) {
      return runPublish(id, true);
    }
    toast("已暂缓执行，关闭该账号浏览器窗口后将自动执行", "info", 5000);
  }
  refreshPublish();
}
async function delPublish(id) {
  if (!await uiConfirm({ title: "删除发布任务", message: "确认从列表清理这条发布任务吗？已完成记录将自动归档以保留发布风控计数，不会删除本地源素材。", okText: "确认清理", danger: true })) return;
  try {
    await api("/api/publish/" + id, { method: "DELETE" });
    PUB_SELECTED_TASKS.delete(id);
    toast("已清理", "ok");
    await refreshPublish();
    refreshTaskQueueBadge();
  } catch (e) { toast("删除失败:" + e.message, "err"); }
}
async function batchDeleteSelectedPubTasks() {
  const allRows = pubFilteredRows();
  const selected = allRows.filter(t => PUB_SELECTED_TASKS.has(t.id) && pubIsRemovableTask(t));
  if (!selected.length) { toast("请先勾选要清理的发布记录", "info"); return; }
  const ids = selected.map(t => t.id);
  const pendingCnt = selected.filter(t => t.status === "pending").length;
  const doneCnt = selected.filter(t => t.status === "done").length;
  const msg = `即将清理已选的 ${selected.length} 条发布记录。`
    + (pendingCnt ? `其中包含 ${pendingCnt} 条排队中任务，清理后将取消发布计划。` : "")
    + (doneCnt ? `其中 ${doneCnt} 条已完成记录将自动归档以保留当日发布风控计数。` : "")
    + "本操作不会删除本地源素材文件。";
  if (!await uiConfirm({ title: `批量删除 ${selected.length} 条发布记录`, message: msg, okText: "确认清理", danger: true })) return;
  try {
    const res = await api("/api/publish/batch-delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ids }),
    });
    ids.forEach(id => PUB_SELECTED_TASKS.delete(id));
    toast(`已清理 ${res.deleted || 0} 条发布记录${res.skipped ? `（跳过 ${res.skipped} 条执行中/待确认任务）` : ""}`, "ok");
    await refreshPublish();
    refreshTaskQueueBadge();
  } catch (e) { toast("批量删除失败:" + e.message, "err"); }
}
async function openPubClearModal() {
  if (pubHasFilters()) {
    toast("请先清空搜索与筛选，或勾选需要清理的记录使用批量删除", "info");
    return;
  }
  const allRows = Array.isArray(PUBLISH_TASKS) ? PUBLISH_TASKS : [];
  const removable = allRows.filter(pubIsRemovableTask);
  if (!removable.length) {
    toast("当前没有可清理的发布记录", "info");
    return;
  }
  const scopePlatform = GLOBAL_MODE ? "" : (pfHasPublish(PLATFORM) ? PLATFORM : "xhs");
  const scopeLabel = GLOBAL_MODE ? "全平台（当前全局模式）" : (PF_NAME[scopePlatform] || scopePlatform);
  const failedCanceledCnt = allRows.filter(t => t.status === "failed" || t.status === "canceled").length;
  const finishedCnt = allRows.filter(t => ["done", "failed", "canceled"].includes(t.status)).length;
  const draftCnt = allRows.filter(t => t.status === "draft").length;
  const pendingCnt = allRows.filter(t => t.status === "pending").length;
  const protectedCnt = allRows.length - removable.length;
  const scopes = [
    {
      value: "failed_canceled",
      title: "失败与已取消记录",
      count: failedCanceledCnt,
      desc: "清理发布失败或已取消的历史记录。",
    },
    {
      value: "finished",
      title: "全部已结束记录（已完成 + 失败 + 已取消）",
      count: finishedCnt,
      desc: "一键清空已结束记录，保留本地草稿与排队中任务；已完成记录自动归档保风控计数。",
    },
    {
      value: "draft",
      title: "全部本地草稿",
      count: draftCnt,
      desc: "删除当前范围内暂存的 CreatorHub 本地草稿。",
    },
    {
      value: "all",
      title: "全部可清理记录（草稿 + 排队中 + 历史）",
      count: removable.length,
      desc: pendingCnt
        ? `包含 ${pendingCnt} 条排队中任务，清理后将取消发布计划（不触碰执行中/待确认任务）。`
        : "清空当前范围全部非执行中发布记录。",
      warn: pendingCnt > 0,
    },
  ];
  const defaultScope = (scopes.find(s => s.count > 0) || scopes[0]).value;
  let apiResult = null;
  const confirmed = await new Promise(resolve => {
    _uiResolve = resolve; _uiCancelVal = null;
    _uiGetVal = () => {
      const checked = $("ui-body").querySelector('input[name="pub-clear-scope"]:checked');
      return { scope: checked ? checked.value : defaultScope };
    };
    $("ui-body").innerHTML = `
      <div class="stack" style="gap:10px">
        <div class="cleanup-scope-banner">
          <span>清理范围：<b>${esc(scopeLabel)}</b></span>
          <span>可清理共 <b>${fmtNum(removable.length)}</b> 条</span>
        </div>
        <div class="cleanup-scope-list" role="radiogroup" aria-label="选择发布记录清理范围">
          ${scopes.map(s => `
            <label class="cleanup-scope-opt${s.count === 0 ? " is-disabled" : ""}">
              <input type="radio" name="pub-clear-scope" value="${esc(s.value)}"${s.value === defaultScope ? " checked" : ""}${s.count === 0 ? " disabled" : ""}>
              <span class="cleanup-scope-copy">
                <span class="cleanup-scope-head"><b>${esc(s.title)}</b><span class="cleanup-scope-count">${fmtNum(s.count)} 条</span></span>
                <small${s.warn ? ' class="is-warn"' : ""}>${esc(s.desc)}</small>
              </span>
            </label>`).join("")}
        </div>
        <div class="cleanup-guard-note">${ic("i-info")}<span>仅清理任务记录，不删除本地源素材；已完成记录自动归档保留当日风控计数${protectedCnt ? `，并自动保护 <b>${fmtNum(protectedCnt)} 条</b>执行中/待确认任务` : ""}。</span></div>
      </div>`;
    _uiOpen("一键清理「发布记录」", "按状态批量清理发布任务记录，任务队列与总览排期将同步更新。", {
      okText: "确认清理", danger: true, icon: "i-trash", busyText: "清理中",
      noticeText: "",
      submit: async val => {
        apiResult = await api("/api/publish/clear", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ platform: scopePlatform, scope: val.scope }),
        });
        return true;
      },
    });
  });
  if (!confirmed || !apiResult) return;
  PUB_SELECTED_TASKS.clear();
  const cleared = Number(apiResult.cleared || 0);
  const prot = Number(apiResult.skipped_protected || 0);
  toast(
    `已清理 ${fmtNum(cleared)} 条发布记录${prot ? `（已自动保留 ${fmtNum(prot)} 条执行中/待确认任务）` : ""}`,
    "ok",
    5000,
  );
  await refreshPublish();
  refreshTaskQueueBadge();
}

let PUB_NOTES = [], PUB_ACC = "", PUB_GOOD = false;
async function loadPublished() {
  const acc = $("pub-acc").value;
  if (!acc) { toast("请先选择" + (PF_NAME[PLATFORM] || "小红书") + "账号", "err"); return; }
  PUB_ACC = acc;
  const btn = evtBtn();
  $("published-msg").textContent = "拉取中…(走创作平台,可能需几秒)";
  $("published-grid").innerHTML = "";
  await withBusy(btn, "拉取中", async () => {
    try {
      const d = await api("/api/publish/published?account_id=" + acc);
      PUB_NOTES = d.notes || []; PUB_GOOD = !!d.good_tokens;
      $("published-msg").innerHTML = `共 ${d.total} 条` + (PUB_GOOD ? "" :
        ` · <span style="color:var(--warn)">视频预览/评论需先对该账号做「小红书扫码登录」(读取登录)</span>`);
      $("published-grid").innerHTML = PUB_NOTES.map((n, i) => `<div class="ncard">
        ${n.cover ? `<img class="ncard-cover" src="${esc(safeMediaUrl(n.cover))}" referrerpolicy="no-referrer" loading="lazy" alt="" onclick="pubPreview(${i})">` : `<div class="ncard-cover ph" onclick="pubPreview(${i})">${ic("i-image")}</div>`}
        <span class="ncard-type">${ic(n.type === "video" ? "i-play" : "i-image")}${n.type === "video" ? "视频" : "图文"}</span>
        <div class="ncard-body"><p class="ncard-title">${esc(n.title || "(无标题)")}</p>
          <div class="ncard-foot"><span>${n.time ? new Date((n.time + "").length > 10 ? n.time : n.time * 1000).toLocaleDateString() : ""}</span><span class="like">${ic("i-heart")}${fmtNum(n.like)}</span></div>
          <div class="ncard-actions"><button class="ghost sm" onclick="pubComments(${i})">${ic("i-msg")}评论</button></div>
        </div></div>`).join("") || `<div class="mut" style="columns:1">该账号暂无已发布作品</div>`;
    } catch (e) { $("published-msg").textContent = "失败:" + e.message; toast("拉取失败:" + e.message, "err"); }
  });
}
function pubPreview(i) {
  const n = PUB_NOTES[i]; if (!n) return;
  if (n.images && n.images.length) {   // 图文:直接用列表里的全图,无需再请求
    return _pvOpen(async () => ({
      media_type: "images", desc: n.title || "",
      medias: n.images.map((u, idx) => ({ url: u, kind: "image", ext: "jpeg", index: idx })),
    }));
  }
  return openPubPreview(PUB_ACC, n.note_id, n.xsec_token, n.xsec_source);  // 视频走详情接口
}
function pubComments(i) {
  const n = PUB_NOTES[i]; if (!n) return;
  return openPubComments(PUB_ACC, n.note_id, n.xsec_token, n.xsec_source);
}

// ─── 跨平台:抖音作品 → 小红书 ───
let REPOST_ID = null;
let REPOST_TARGET = "xhs";           // xhs / douyin / shipinhao
const repostXhs = (id) => openRepost(id, "xhs");
const repostDouyin = (id) => openRepost(id, "douyin");
const repostChannels = (id) => openRepost(id, "shipinhao");
const repostKuaishou = (id) => openRepost(id, "kuaishou");
const repostTiktok = (id) => openRepost(id, "tiktok");
const repostBilibili = (id) => openRepost(id, "bilibili");
const repostRednote = (id) => openRepost(id, "rednote");
const repostInstagram = (id) => openRepost(id, "instagram");
const repostTwitter = (id) => openRepost(id, "twitter");
const repostFacebook = (id) => openRepost(id, "facebook");
const repostYouTube = (id) => openRepost(id, "youtube");
async function pickRepostTarget(id) {
  const rec = CONTENTS.find(r => r.id === id);
  const options = [
    { value: "xhs", label: "小红书" },
    { value: "rednote", label: "海外小红书" },
    { value: "douyin", label: "抖音" },
    { value: "kuaishou", label: "快手" },
    { value: "shipinhao", label: "视频号" },
    { value: "bilibili", label: "哔哩哔哩" },
    { value: "instagram", label: "Instagram" },
    { value: "twitter", label: "Twitter" },
    { value: "facebook", label: "Facebook" },
  ];
  if (!rec || rec.media_type === "video") {
    options.push({ value: "tiktok", label: "TikTok" });
    options.push({ value: "youtube", label: "YouTube" });
  }
  const target = await uiSelect({
    title: "转发作品",
    hint: "选择要发布到的平台，下一步可以继续编辑标题、文案和发布时间。",
    options,
    value: "shipinhao",
  });
  if (target === null) return;
  openRepost(id, target);
}
let rpCoverFile = null;
let rpCoverPreviewUrl = "";
function rpSetCover(file) {
  if (!file) { rpClearCover(); return; }
  const ext = (file.name || "").split(".").pop().toLowerCase();
  if (!["jpg", "jpeg", "png", "webp"].includes(ext) && !(file.type || "").startsWith("image/")) {
    toast("自定义封面仅支持 JPG / PNG / WEBP 图片", "err");
    return;
  }
  rpCoverFile = file;
  renderRpCover();
}
function rpClearCover() {
  rpCoverFile = null;
  const inp = $("rp-cover");
  if (inp) inp.value = "";
  renderRpCover();
}
function renderRpCover() {
  const box = $("rp-cover-list");
  if (!box) return;
  if (rpCoverPreviewUrl) { URL.revokeObjectURL(rpCoverPreviewUrl); rpCoverPreviewUrl = ""; }
  if (!rpCoverFile) { box.innerHTML = ""; return; }
  rpCoverPreviewUrl = URL.createObjectURL(rpCoverFile);
  box.innerHTML = `<span class="fp-chip"><img src="${rpCoverPreviewUrl}" alt="自定义封面"><span title="${esc(rpCoverFile.name)}">${esc(rpCoverFile.name)}</span><button type="button" onclick="rpClearCover()" aria-label="移除封面">${ic("i-x")}</button></span>`;
}
function onRpActionChange() {
  const action = $("rp-action")?.value || "publish";
  const btn = $("rp-submit");
  if (btn && !btn.disabled) {
    btn.innerHTML = `<svg aria-hidden="true"><use href="#i-send"/></svg>${action === "draft" ? "推送至平台草稿" : "确认推送"}`;
  }
  const msg = $("rp-msg");
  if (msg && msg.dataset.tone === "neutral") {
    msg.textContent = action === "draft" ? "确认后加入目标平台草稿队列（不公开发布）" : "确认后加入发布队列";
  }
}
function bindRepostCoverPicker() {
  const inp = $("rp-cover"), zone = $("rp-cover-drop");
  if (inp && zone && !inp._rpCoverBound) {
    inp._rpCoverBound = true;
    inp.addEventListener("change", e => {
      const f = e.target.files && e.target.files[0];
      if (f) rpSetCover(f);
    });
    ["dragenter", "dragover"].forEach(ev => zone.addEventListener(ev, e => { e.preventDefault(); zone.classList.add("drag"); }));
    ["dragleave", "drop"].forEach(ev => zone.addEventListener(ev, e => {
      e.preventDefault();
      if (ev === "dragleave" && zone.contains(e.relatedTarget)) return;
      zone.classList.remove("drag");
    }));
    zone.addEventListener("drop", e => {
      const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      if (f) rpSetCover(f);
    });
  }
  const actionSel = $("rp-action");
  if (actionSel && !actionSel._rpActionBound) {
    actionSel._rpActionBound = true;
    actionSel.addEventListener("change", () => onRpActionChange());
  }
}
async function openRepost(id, target) {
  const rec = CONTENTS.find(r => r.id === id);
  // 拉取目标平台可发布账号:小红书需创作号;其余平台需任一登录态
  const all = await api("/api/accounts?platform=" + target);
  const accs = all.filter(a => a.account_role !== "crawler" && a.has_publish_session);
  if (!accs.length) {
    const loginHint = target === "xhs"
      ? "请先在小红书账号页完成「创作者登录」(发布用)"
      : target === "rednote"
        ? "请先在海外小红书账号页完成登录"
        : target === "shipinhao"
        ? "请先在视频号账号页完成「视频号登录」"
        : target === "kuaishou"
          ? "请先在快手账号页完成登录"
          : target === "tiktok"
            ? "请先在 TikTok 账号页完成登录"
            : target === "bilibili"
              ? "请先在哔哩哔哩账号页完成登录"


              : target === "instagram" ? "请先在 Instagram 账号页完成登录"
                : target === "twitter"
                  ? "请先在 Twitter 账号页完成登录"
                  : target === "facebook"
                    ? "请先在 Facebook 账号页完成登录"
                  : target === "youtube"
                    ? "请先在 YouTube 账号页完成登录"
                : "请先在抖音账号页完成登录(扫码/创作者/Cookie)";
    toast(loginHint, "err");
    return;
  }
  REPOST_ID = id; REPOST_TARGET = target;
  const isDy = target === "douyin";
  const isChannels = target === "shipinhao";
  const isKs = target === "kuaishou";
  const isTk = target === "tiktok";
  const isBili = target === "bilibili";
  const isRn = target === "rednote";
  const isIg = target === "instagram";
  const isTw = target === "twitter";
  const isFb = target === "facebook";
  const isYt = target === "youtube";
  const cap = isFb ? 5000 : isTw ? 280 : isIg ? 2200 : isYt ? 100 : isBili ? 80 : isRn ? 40 : isDy ? 30 : isChannels ? 16 : 20;
  const pname = isDy ? "抖音" : isChannels ? "视频号" : isKs ? "快手" : isTk ? "TikTok" : isBili ? "哔哩哔哩" : isIg ? "Instagram" : isTw ? "Twitter" : isFb ? "Facebook" : isYt ? "YouTube" : isRn ? "海外小红书" : "小红书";
  $("rp-head").textContent = "发" + pname + " · 编辑后推送";
  $("rp-title-label").textContent = `标题(≤${cap} 字)`;
  $("rp-title").maxLength = cap;
  $("rp-title").placeholder = target === "xhs" ? "给笔记起个标题" : "给作品起个标题";
  $("rp-acc").innerHTML = accs.map(a => `<option value="${a.id}">${esc(a.nickname)}</option>`).join("");
  const desc = (rec && rec.desc) || "";
  $("rp-title").value = desc.slice(0, cap);   // 默认用作品描述前若干字当标题
  $("rp-desc").value = desc;
  $("rp-topics").value = "";
  $("rp-when").value = ""; dtSyncAll();
  if ($("rp-action")) { $("rp-action").value = "publish"; $("rp-action")._csSync?.(); }
  rpClearCover();
  $("rp-msg").textContent = "确认后加入发布队列";
  $("rp-msg").dataset.tone = "neutral";
  $("rp-msg").setAttribute("role", "status");
  $("rp-src").textContent = rec ? `来源:${rec.media_type === "images" ? "图集" : "视频"} · ${esc((rec.desc || "(无描述)").slice(0, 30))}` : "";
  // 抖音发布设置(可见性 / 保存权限)仅目标为抖音时显示
  if ($("rp-dy-opts")) $("rp-dy-opts").style.display = isDy ? "flex" : "none";
  if (isDy) { if ($("rp-visibility")) $("rp-visibility").value = "public"; if ($("rp-allowsave")) $("rp-allowsave").value = "1"; }
  // 视频号转发合集/链接挂载设置
  if ($("rp-sh-opts")) $("rp-sh-opts").style.display = isChannels ? "grid" : "none";
  if (isChannels) {
    if ($("rp-sh-collection")) $("rp-sh-collection").value = "";
    if ($("rp-sh-link-type")) { $("rp-sh-link-type").value = "none"; $("rp-sh-link-type")._csSync?.(); }
    if ($("rp-sh-link-target")) $("rp-sh-link-target").value = "";
    syncRepostChannelsFields();
  }
  renderRepostThumbs(id);   // 异步拉媒体缩略图,不阻塞弹窗
  $("rp-submit").disabled = false;
  if ($("rp-save-draft")) $("rp-save-draft").disabled = false;
  onRpActionChange();
  $("repost").style.display = "flex";
  $("rp-body").scrollTop = 0;
  modalOpened($("repost"));
  $("rp-head").focus({ preventScroll: true });
}
let RP_MEDIA = [];         // 可编辑图集:[{url, idx}](idx=原始序号,提交时回传)
let RP_MEDIA_LEN = 0;      // 原始图片总数(判断是否被编辑过)
let RP_IS_VIDEO = false;
async function renderRepostThumbs(id) {
  const box = $("rp-thumbs"); if (!box) return;
  RP_MEDIA = []; RP_MEDIA_LEN = 0; RP_IS_VIDEO = false;
  box.style.display = "none"; box.innerHTML = "";
  try {
    const d = await api("/api/contents/" + id + "/media");
    if (REPOST_ID !== id) return;   // 弹窗已切换/关闭
    const vid = (d.medias || []).find(m => m.kind === "video");
    if (d.media_type === "video" && (d.local_url || vid)) {
      RP_IS_VIDEO = true;
      box.innerHTML = `<div class="rp-th-ph" onclick="openPreview(${id})" title="点击预览视频">${ic("i-play")}</div>`;
      box.style.display = "flex";
      return;
    }
    const imgs = (d.medias || []).filter(m => m.kind === "image").map(m => m.url);
    const all = imgs.length ? imgs : (d.cover_url ? [d.cover_url] : []);
    RP_MEDIA = all.map((u, i) => ({ url: u, idx: i }));
    RP_MEDIA_LEN = RP_MEDIA.length;
    rpDrawThumbs();
  } catch (e) { /* 预览失败不影响转发 */ }
}
function rpDrawThumbs() {
  const box = $("rp-thumbs"); if (!box) return;
  if (!RP_MEDIA.length) { box.style.display = "none"; box.innerHTML = ""; return; }
  const n = RP_MEDIA.length;
  box.innerHTML = RP_MEDIA.map((m, pos) => `
    <div class="rp-th" draggable="true" data-pos="${pos}"
         ondragstart="rpDragStart(${pos},event)" ondragover="rpDragOver(${pos},event)"
         ondragleave="rpDragLeave(event)" ondrop="rpDrop(${pos},event)" ondragend="rpDragEnd()">
      <img src="${esc(safeMediaUrl(m.url))}" referrerpolicy="no-referrer" draggable="false" alt="" title="点击看大图" onclick="openPreview(${REPOST_ID},${m.idx})">
      <span class="rp-th-badge${pos === 0 ? " cover" : ""}">${pos === 0 ? "封面" : pos + 1}</span>
      <button type="button" class="rp-th-x" title="移除这张" aria-label="移除这张" onclick="rpImgRemove(${pos})">${ic("i-x")}</button>
      <div class="rp-th-mv">
        <button type="button" onclick="rpImgMove(${pos},-1)" ${pos === 0 ? "disabled" : ""} title="前移(移到最前=封面)" aria-label="前移">${ic("i-prev")}</button>
        <button type="button" onclick="rpImgMove(${pos},1)" ${pos === n - 1 ? "disabled" : ""} title="后移" aria-label="后移">${ic("i-next")}</button>
      </div>
    </div>`).join("") + `<span class="rp-th-more">共 ${n} 张 · 拖拽排序 · 首图为封面</span>`;
  box.style.display = "flex";
}
let RP_DRAG = -1;
function rpDragStart(pos, ev) {
  RP_DRAG = pos;
  try { ev.dataTransfer.effectAllowed = "move"; ev.dataTransfer.setData("text/plain", String(pos)); } catch (e) {}
}
function rpDragOver(pos, ev) {
  ev.preventDefault();
  try { ev.dataTransfer.dropEffect = "move"; } catch (e) {}
  if (RP_DRAG !== -1 && pos !== RP_DRAG && ev.currentTarget) ev.currentTarget.classList.add("dragover");
}
function rpDragLeave(ev) { if (ev.currentTarget) ev.currentTarget.classList.remove("dragover"); }
function rpDrop(pos, ev) {
  ev.preventDefault();
  const from = RP_DRAG; RP_DRAG = -1;
  if (from < 0 || from >= RP_MEDIA.length || from === pos) { rpDrawThumbs(); return; }
  const [item] = RP_MEDIA.splice(from, 1);
  RP_MEDIA.splice(pos, 0, item);   // 拖到目标位置(其余顺延)
  rpDrawThumbs();
}
function rpDragEnd() {
  RP_DRAG = -1;
  document.querySelectorAll("#rp-thumbs .rp-th.dragover").forEach(e => e.classList.remove("dragover"));
}
function rpImgRemove(pos) {
  if (RP_MEDIA.length <= 1) { toast("至少保留一张图片", "err"); return; }
  RP_MEDIA.splice(pos, 1); rpDrawThumbs();
}
function rpImgMove(pos, dir) {
  const j = pos + dir;
  if (j < 0 || j >= RP_MEDIA.length) return;
  [RP_MEDIA[pos], RP_MEDIA[j]] = [RP_MEDIA[j], RP_MEDIA[pos]];
  rpDrawThumbs();
}
// 图片被编辑过(删了 / 调了序)才回传 media_order;未动则 null 用全部原序
function rpMediaOrder() {
  if (RP_IS_VIDEO || !RP_MEDIA.length) return null;
  const order = RP_MEDIA.map(m => m.idx);
  const unchanged = order.length === RP_MEDIA_LEN && order.every((v, i) => v === i);
  return unchanged ? null : order;
}
function hideRepost() {
  if ($("rp-submit").disabled || $("rp-save-draft")?.disabled) return;
  rpClearCover();
  $("repost").style.display = "none"; REPOST_ID = null;
  modalClosed($("repost"));
}
async function submitRepost(opts = {}) {
  const saveAsDraft = Boolean(opts && opts.saveAsDraft);
  if (REPOST_ID === null || $("rp-submit").disabled || $("rp-save-draft")?.disabled) return;
  const accId = +$("rp-acc").value;
  if (!accId) { toast("请选择发布账号", "err"); return; }
  const btn = saveAsDraft ? ($("rp-save-draft") || $("rp-submit")) : $("rp-submit");
  const modal = $("repost");
  let success = false;
  $("rp-body").inert = true; modal.setAttribute("aria-busy", "true");
  modal.querySelectorAll(".pv-close,#rp-actions button").forEach(button => { button.disabled = true; });
  $("rp-msg").dataset.tone = "neutral"; $("rp-msg").setAttribute("role", "status");
  $("rp-msg").textContent = rpCoverFile ? "上传自定义封面…" : "提交中…";
  $("rp-msg").focus({ preventScroll: true });
  const publishAction = $("rp-action")?.value === "draft" ? "draft" : "publish";
  const rpShLinkType = REPOST_TARGET === "shipinhao" ? ($("rp-sh-link-type")?.value || "none") : "none";
  const body = {
    account_id: accId,
    title: $("rp-title").value.trim(),
    desc: $("rp-desc").value,
    topics: $("rp-topics").value.trim(),
    scheduled_at: $("rp-when").value,
    visibility: REPOST_TARGET === "douyin" ? $("rp-visibility")?.value || "public" : "public",
    allow_save: REPOST_TARGET !== "douyin" || $("rp-allowsave")?.value !== "0",
    media_order: rpMediaOrder(),
    cover_path: "",
    publish_action: publishAction,
    save_as_draft: saveAsDraft,
    ...(REPOST_TARGET === "shipinhao" ? {
      channels_options: {
        collection_name: ($("rp-sh-collection")?.value || "").trim(),
        link_type: rpShLinkType,
        link_target: rpShLinkType === "none" ? "" : ($("rp-sh-link-target")?.value || "").trim(),
        mount_strict: true,
        fallback_draft_on_mount_fail: false,
      },
    } : {}),
  };
  const pname = REPOST_TARGET === "douyin" ? "抖音"
    : REPOST_TARGET === "shipinhao" ? "视频号"
    : REPOST_TARGET === "kuaishou" ? "快手"
    : REPOST_TARGET === "tiktok" ? "TikTok"
    : REPOST_TARGET === "bilibili" ? "哔哩哔哩"
    : REPOST_TARGET === "instagram" ? "Instagram"
    : REPOST_TARGET === "twitter" ? "Twitter"
    : REPOST_TARGET === "facebook" ? "Facebook"
    : REPOST_TARGET === "youtube" ? "YouTube"
    : REPOST_TARGET === "rednote" ? "海外小红书" : "小红书";
  try {
    body.scheduled_at = scheduleToApi(body.scheduled_at);
    const r = await withBusy(btn, saveAsDraft ? "暂存中" : "提交中", async () => {
      if (rpCoverFile) {
        body.cover_path = await uploadSingleCoverFile(rpCoverFile);
        $("rp-msg").textContent = "提交中…";
      }
      return api("/api/contents/" + REPOST_ID + "/repost-" + REPOST_TARGET, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
    });
    if (saveAsDraft) {
      toast(`已存为${pname}本地草稿 (任务 #${r.task_id})`, "ok");
    } else if (publishAction === "draft") {
      toast(`已加入${pname}平台草稿队列 (任务 #${r.task_id})`, "ok");
    } else {
      toast((body.scheduled_at ? "已加入定时发布队列" : `已加入${pname}发布队列`) + "(任务 #" + r.task_id + ")", "ok");
    }
    success = true;
  } catch (e) {
    $("rp-msg").textContent = "提交未完成：" + e.message;
    $("rp-msg").dataset.tone = "error"; $("rp-msg").setAttribute("role", "alert");
    $("rp-msg").focus({ preventScroll: true });
  } finally {
    $("rp-body").inert = false; modal.removeAttribute("aria-busy");
    modal.querySelectorAll(".pv-close,#rp-actions button").forEach(button => { button.disabled = false; });
  }
  if (success) { hideRepost(); if (typeof refreshPublish === "function") refreshPublish(); }
}
