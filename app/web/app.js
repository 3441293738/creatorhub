/* AUTO-GENERATED FROM frontend/app/*.js BY npm run build:ui — EDIT SOURCE MODULES IN frontend/app/ */
// 01-core-modals.js — 核心网络请求封装、全局忙碌指示器、表单辅助与通用对话框模态。
const $ = (id) => document.getElementById(id);
// 有用户发起的慢操作(开浏览器抓评论/发评论/解析链接等)在进行时,暂停 8 秒轮询刷新,
// 否则定时重渲染会把按钮的「…中」加载态冲掉。
let INFLIGHT = 0;
// 全局忙碌徽章:>350ms 才显示(快速轮询不闪),圆环转圈 + 已等待秒数 + 并发数。
// 拿不到真实进度百分比(浏览器自动化/接口都是不透明操作),用计时给"在进行"的清晰感知。
// 判忙 = 有未完成请求(_apiActive)或有用户慢操作(INFLIGHT);并发数用 INFLIGHT(用户点的操作数)。
let _apiActive = 0, _apiFailures = 0, _barTimer = null, _busyStart = 0, _busyTick = null, _busyHint = "";
function _isBusy() { return _apiActive > 0 || INFLIGHT > 0; }
function _busyShow() {
  const sp = $("busy-spinner");
  if (sp && _isBusy()) { sp.classList.add("on"); sp.setAttribute("aria-hidden", "false"); }
}
function _busyLabel() {
  const l = $("bs-label"); if (!l) return;
  const sec = Math.floor((Date.now() - _busyStart) / 1000);
  l.textContent = "处理中 " + (INFLIGHT > 1 ? "×" + INFLIGHT + " · " : "") + sec + " 秒" + (_busyHint ? " · " + _busyHint : "");
}
function _barSync() {
  if (_isBusy()) {
    if (!_barTimer) {                 // 空闲 -> 忙:启动计时,350ms 后才真正显示
      _busyStart = Date.now();
      _barTimer = setTimeout(_busyShow, 350);
      _busyTick = setInterval(_busyLabel, 250);
    }
  } else {                            // 全部结束:清理并隐藏
    clearTimeout(_barTimer); _barTimer = null;
    clearInterval(_busyTick); _busyTick = null;
    _busyHint = "";
    const sp = $("busy-spinner"); if (sp) { sp.classList.remove("on"); sp.setAttribute("aria-hidden", "true"); }
    const l = $("bs-label"); if (l) l.textContent = "处理中";
  }
}
// A late response must never repaint another platform/account or an older query.
const VIEW_REQUESTS = new Map();
let VIEW_SERIAL = 0;
function beginViewRequest(key, scope = () => "") {
  const serial = ++VIEW_SERIAL, platform = PLATFORM, extra = scope();
  VIEW_REQUESTS.set(key, serial);
  return () => VIEW_REQUESTS.get(key) === serial && PLATFORM === platform && scope() === extra;
}
function apiErrorMessage(detail, status) {
  if (Array.isArray(detail)) return detail.map(item => {
    const field = (item.loc || []).filter(x => x !== "body").join(".");
    return `${field ? field + ": " : ""}${item.msg || "输入格式有误"}`;
  }).join("；");
  return typeof detail === "string" ? detail : `请求失败（${status}）`;
}
function scheduleToApi(value) {
  if (!value) return null;
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) throw new Error("预约时间格式无效");
  if (localDateTimeValue(date.toISOString()) !== value.slice(0, 16)) throw new Error("该本地时间不存在，请重新选择");
  return date.toISOString();
}
function localDateTimeValue(value) {
  if (!value) return "";
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return "";
  const pad = n => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}
function safeHttpUrl(value) {
  const raw = String(value || "").trim();
  if (!raw) return "";
  try {
    const url = new URL(raw, typeof location === "undefined" ? "http://localhost" : location.href);
    if (!["http:", "https:"].includes(url.protocol)) return "";
    return url.href;
  } catch (_) { return ""; }
}
function safeMediaUrl(value) {
  const raw = String(value || "").trim();
  if (!raw) return "";
  if (raw.startsWith("/api/") || raw.startsWith("blob:") || raw.startsWith("data:image/")) return raw;
  try {
    const baseHref = typeof location === "undefined" ? "http://localhost" : location.href;
    const pageOrigin = typeof location === "undefined" ? "http://localhost" : location.origin;
    const url = new URL(raw, baseHref);
    if (!["http:", "https:"].includes(url.protocol)) return "";
    const host = (url.hostname || "").toLowerCase();
    const isPreview = typeof document !== "undefined" && document.documentElement?.dataset?.preview === "true";
    if (!isPreview && url.protocol === "https:" && (host === "twimg.com" || host.endsWith(".twimg.com"))) {
      return `/api/tw-media-thumb?url=${encodeURIComponent(url.href)}`;
    }
    if (!isPreview && url.protocol === "https:" && (host.endsWith(".cdninstagram.com") || host.endsWith(".fbcdn.net"))) {
      return `/api/ig-media-thumb?url=${encodeURIComponent(url.href)}`;
    }
    if (!isPreview && url.origin !== pageOrigin) {
      return `/api/thumb?url=${encodeURIComponent(url.href)}`;
    }
    return url.href;
  } catch (_) { return ""; }
}
function setHtmlIfChanged(el, nextHtml) {
  if (!el) return false;
  const html = String(nextHtml ?? "");
  if (el._lastHtml === html && el._lastDomHtml === el.innerHTML && el.childNodes.length > 0) return false;
  el._lastHtml = html;
  el.innerHTML = html;
  el._lastDomHtml = el.innerHTML;
  return true;
}
// JSON encoding handles the JS string, then HTML encoding handles the attribute.
function jsArg(value) { return esc(JSON.stringify(String(value ?? ""))); }

function apiFetch(path, options) {
  return fetch(path, { ...options, credentials: "same-origin" });
}

// 支持真实上传字节进度、速率与取消的 FormData 上传封装（替代无进度的 fetch 上传）。
function apiUploadWithProgress(path, formData, { onProgress = null, signal = null } = {}) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", path, true);
    xhr.withCredentials = true;
    try {
      const adminToken = sessionStorage.getItem("creatorhub-risk-admin-token") || "";
      if (adminToken) xhr.setRequestHeader("X-CreatorHub-Admin-Token", adminToken);
    } catch (e) {}
    xhr.setRequestHeader("X-CreatorHub-Actor", "creatorhub-web");
    const startedAt = Date.now();
    if (xhr.upload && typeof onProgress === "function") {
      xhr.upload.onprogress = e => {
        const loaded = Number(e.loaded || 0);
        const total = e.lengthComputable ? Number(e.total || 0) : 0;
        const elapsedSec = Math.max(0.1, (Date.now() - startedAt) / 1000);
        const speedBps = loaded / elapsedSec;
        const percent = total > 0 ? Math.min(99, Math.round((loaded * 100) / total)) : null;
        const etaSeconds = (total > loaded && speedBps > 0) ? Math.max(1, Math.round((total - loaded) / speedBps)) : null;
        try { onProgress({ loaded, total, percent, speedBps, etaSeconds }); } catch (_) {}
      };
    }
    const onAbort = () => { try { xhr.abort(); } catch (_) {} };
    if (signal) {
      if (signal.aborted) { onAbort(); reject(new Error("上传已取消")); return; }
      signal.addEventListener("abort", onAbort, { once: true });
    }
    const cleanup = () => { if (signal) signal.removeEventListener("abort", onAbort); };
    xhr.onload = () => {
      cleanup();
      let body = {};
      try { body = JSON.parse(xhr.responseText || "{}"); } catch (_) {}
      if (xhr.status >= 200 && xhr.status < 300) {
        if (typeof onProgress === "function") {
          try { onProgress({ loaded: 1, total: 1, percent: 100, speedBps: 0, etaSeconds: 0 }); } catch (_) {}
        }
        resolve(body);
        return;
      }
      const err = new Error(apiErrorMessage(body.detail, xhr.status));
      err.status = xhr.status;
      err.detail = body.detail;
      reject(err);
    };
    xhr.onerror = () => { cleanup(); reject(new Error("上传网络异常，请重试")); };
    xhr.onabort = () => { cleanup(); reject(new Error("上传已取消")); };
    xhr.send(formData);
  });
}
window.apiUploadWithProgress = apiUploadWithProgress;

const api = async (path, opts) => {
  const workbenchRequest = globalThis.CreatorHubWorkbench?.requestStarted?.({ path, method: (opts?.method || "GET").toUpperCase() });
  _apiActive++; _barSync();
  let timeout = null, timedOut = false;
  try {
    opts = { ...(opts || {}) };
    if (typeof navigator !== "undefined" && !navigator.onLine && opts.method && opts.method.toUpperCase() !== "GET") {
      throw new Error("当前离线，内容已保留；连接恢复后请手动提交");
    }
    // Bound read-only refreshes; never abort a write and imply it was not sent.
    if ((!opts.method || opts.method.toUpperCase() === "GET") && !opts.signal) {
      const controller = new AbortController();
      opts.signal = controller.signal;
      timeout = setTimeout(() => { timedOut = true; controller.abort(); }, 60000);
    }
    const headers = new Headers(opts.headers || {});
    try {
      const adminToken = sessionStorage.getItem("creatorhub-risk-admin-token") || "";
      if (adminToken) headers.set("X-CreatorHub-Admin-Token", adminToken);
    } catch (e) {}
    headers.set("X-CreatorHub-Actor", "creatorhub-web");
    opts.headers = headers;
    const send = async options => {
      const r = await apiFetch(path, options);
      if (!r.ok) {
        const body = await r.json().catch(() => ({}));
        const error = new Error(apiErrorMessage(body.detail, r.status));
        error.status = r.status;
        error.detail = body.detail;
        throw error;
      }
      return await r.json();
    };
    const result = window.CreatorHubSubmissions ? await window.CreatorHubSubmissions.run(path, opts, send) : await send(opts);
    globalThis.CreatorHubWorkbench?.requestResult?.({ path, request: workbenchRequest, ok: true, method: (opts.method || "GET").toUpperCase() });
    return result;
  } catch (e) {
    _apiFailures++;
    globalThis.CreatorHubWorkbench?.requestResult?.({ path, request: workbenchRequest, ok: false, method: (opts?.method || "GET").toUpperCase() });
    if (timedOut) throw new Error("读取超时，请稍后重试");
    throw e;
  } finally { clearTimeout(timeout); _apiActive--; _barSync(); }
};

// ─── UI helpers ───
const ic = (id) => `<svg aria-hidden="true"><use href="#${id}"/></svg>`;
// 按钮加载态:换成 spinner+label,返回 restore()。配合 INFLIGHT 暂停轮询,加载态不会被重渲染冲掉。
function btnLoading(btn, label) {
  if (!btn) return () => {};
  const html = btn.innerHTML, dis = btn.disabled;
  // Preserve occupied width through nested busy states, without freezing mobile layout.
  const minWidth = btn.style.minWidth, width = btn.style.width;
  const measured = typeof btn.getBoundingClientRect === "function" ? Math.ceil(btn.getBoundingClientRect().width) : 0;
  if (measured) btn.style.width = btn.style.minWidth = `min(${measured}px, 100%)`;
  const busy = btn.getAttribute("aria-busy");
  btn.setAttribute("aria-busy", "true");
  btn.disabled = true; btn.classList.add("busy");
  btn.innerHTML = `<span class="spin"></span>${label ? `<span>${esc(label)}</span>` : ""}`;
  return () => { try {
    btn.innerHTML = html; btn.disabled = dis; btn.style.minWidth = minWidth; btn.style.width = width; btn.classList.remove("busy");
    if (busy === null) btn.removeAttribute("aria-busy"); else btn.setAttribute("aria-busy", busy);
  } catch (e) {} };
}
// 包裹一个用户发起的慢操作:按钮转圈 + 暂停轮询(避免 8 秒重渲染冲掉加载态)。
// btn 可为 null(无按钮场景);fn 为实际 async 逻辑。
async function withBusy(btn, label, fn) {
  const restore = btnLoading(btn, label);
  INFLIGHT++; _barSync();
  try { return await fn(); }
  finally { INFLIGHT--; restore(); _barSync(); }
}
// 从内联 onclick 处理器里拿到被点的按钮(event 在同步阶段有效)
function evtBtn() { try { return event.target.closest("button"); } catch (e) { return null; } }
function toast(msg, type = "info", ms = 3600) {
  const rawText = String(msg ?? "");
  const displayMsg = rawText.length > 360
    ? rawText.slice(0, 340).trimEnd() + "…（详细报错请查看页面提示或日志）"
    : rawText;
  // Composer errors belong beside its return action, not over the retry button.
  if (globalThis.CreatorHubWorkbench?.feedback?.({ message: displayMsg, type })) return;
  const box = $("toasts");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.setAttribute("role", type === "err" ? "alert" : "status");
  const sym = type === "ok" ? "i-check" : type === "err" ? "i-x" : "i-info";
  el.innerHTML = `${ic(sym)}<span>${esc(displayMsg)}</span>` +
    `<button class="toast-close" type="button" aria-label="关闭提示">${ic("i-x")}</button>`;
  box.appendChild(el);
  let timer = null;
  const dismiss = () => {
    if (!el.isConnected || el.classList.contains("hide")) return;
    clearTimeout(timer); el.classList.add("hide"); setTimeout(() => el.remove(), 250);
  };
  el.querySelector(".toast-close").addEventListener("click", dismiss);
  // Long errors remain readable; pointer/keyboard interaction pauses dismissal.
  const duration = type === "err" ? Math.max(ms, 8000) : ms;
  const resume = () => {
    clearTimeout(timer);
    if (!el.matches(":hover") && !el.contains(document.activeElement)) timer = setTimeout(dismiss, duration);
  };
  el.addEventListener("mouseenter", () => clearTimeout(timer));
  el.addEventListener("mouseleave", resume);
  el.addEventListener("focusin", () => clearTimeout(timer));
  el.addEventListener("focusout", resume);
  timer = setTimeout(dismiss, duration);
}
const empty = (cols, text, icon = "i-inbox", sub = "", composer = "") =>
  `<tr><td colspan="${cols}"><div class="empty">` +
  `<div class="empty-ic">${ic(icon)}</div><div class="empty-t">${esc(text)}</div>` +
  `${sub ? `<div class="empty-sub">${esc(sub)}</div>` : ""}${composer ? `<button type="button" class="ghost sm" data-open-composer="${esc(composer)}">${ic("i-plus")}新建</button>` : ""}</div></td></tr>`;
const skeleton = (cols, rows = 3) => {
  let out = "";
  for (let i = 0; i < rows; i++) {
    let tds = "";
    for (let c = 0; c < cols; c++) tds += `<td><span class="sk" style="width:${40 + ((i + c) % 4) * 18}%"></span></td>`;
    out += `<tr>${tds}</tr>`;
  }
  return out;
};

// ─── form interaction helpers ───
function setFieldError(el, message = "") {
  if (!el) return false;
  const field = el.closest(".form-field") || el.parentElement;
  const errorId = el.id ? el.id + "-error" : "";
  let error = errorId ? $(errorId) : field && field.querySelector(".field-error");
  if (message) {
    el.setAttribute("aria-invalid", "true");
    if (!error && field) {
      error = document.createElement("p");
      error.className = "field-error";
      if (errorId) error.id = errorId;
      error.setAttribute("role", "alert");
      field.appendChild(error);
    }
    if (error) {
      error.textContent = message;
      if (errorId) {
        const ids = new Set((el.getAttribute("aria-describedby") || "").split(/\s+/).filter(Boolean));
        ids.add(errorId); el.setAttribute("aria-describedby", [...ids].join(" "));
      }
    }
    return false;
  }
  el.removeAttribute("aria-invalid");
  if (errorId) {
    const ids = (el.getAttribute("aria-describedby") || "").split(/\s+/).filter(id => id && id !== errorId);
    if (ids.length) el.setAttribute("aria-describedby", ids.join(" "));
    else el.removeAttribute("aria-describedby");
  }
  if (error) error.remove();
  return true;
}
function toggleSecretInput(id, btn) {
  const input = $(id);
  if (!input) return;
  const show = input.type === "password";
  input.type = show ? "text" : "password";
  if (btn) {
    btn.setAttribute("aria-pressed", show ? "true" : "false");
    btn.setAttribute("aria-label", show ? "隐藏 API Key" : "显示 API Key");
    btn.innerHTML = ic(show ? "i-eye-off" : "i-eye");
  }
  input.focus({ preventScroll: true });
}
function insertTextVar(inputId, token) {
  const el = $(inputId);
  if (!el) return;
  const start = el.selectionStart ?? el.value.length;
  const end = el.selectionEnd ?? el.value.length;
  el.value = el.value.slice(0, start) + token + el.value.slice(end);
  const next = start + token.length;
  el.focus();
  try { el.setSelectionRange(next, next); } catch (e) {}
  el.dispatchEvent(new Event("input", { bubbles: true }));
}
function isAiCustomSource() {
  return Boolean($("ai-source-custom")?.checked);
}
function isAiCustomRequired() {
  return isAiCustomSource() && Boolean($("ai-enabled")?.checked);
}
function validateAiField(el, required = false) {
  if (!el) return true;
  const value = el.value.trim();
  if (required && !value) return setFieldError(el, el.id === "ai-model" ? "请输入模型名称" : "请输入接口地址");
  if (el.id === "ai-base" && value) {
    try {
      const url = new URL(value);
      if (!/^https?:$/.test(url.protocol)) throw new Error("protocol");
    } catch (e) { return setFieldError(el, "请输入以 http:// 或 https:// 开头的有效地址"); }
  }
  if (el.id === "ai-proxy-url" && $("ai-proxy-mode")?.value === "custom") {
    if (!value) return setFieldError(el, "选择自定义代理时请填写代理地址");
    try {
      const url = new URL(value);
      if (!/^(https?|socks5h?):$/.test(url.protocol)) throw new Error("protocol");
    } catch (e) { return setFieldError(el, "请输入合法代理地址（http:// 或 socks5://）"); }
  }
  if (el.id === "ai-temp" && value) {
    const n = Number(value);
    if (!Number.isFinite(n) || n < 0 || n > 2) return setFieldError(el, "温度需填写 0–2 之间的数字，或留空");
  }
  return setFieldError(el, "");
}
function validateAiSettings(requireConfigured = false) {
  const custom = isAiCustomSource();
  const required = requireConfigured || Boolean($("ai-enabled")?.checked);
  const fields = [$("ai-temp"), $("ai-proxy-url")];
  if (custom) fields.unshift($("ai-base"), $("ai-model"));
  else {
    setFieldError($("ai-base"), "");
    setFieldError($("ai-model"), "");
  }
  const valid = fields.filter(Boolean).map(el =>
    validateAiField(el, custom && required && (el.id === "ai-base" || el.id === "ai-model"))
  ).every(Boolean);
  if (!valid) {
    const first = fields.find(el => el && el.getAttribute("aria-invalid") === "true");
    if (first) first.focus({ preventScroll: false });
    if ($("ai-msg")) $("ai-msg").textContent = "请先修正标红的配置项";
  }
  return valid;
}
function validateNotificationConfig() {
  const el = $("n-config");
  try {
    const value = JSON.parse(el.value || "{}");
    if (!value || Array.isArray(value) || typeof value !== "object") throw new Error("object");
    return setFieldError(el, "");
  } catch (e) {
    return setFieldError(el, "请输入合法的 JSON 对象，例如 {\"token\":\"...\"}");
  }
}

// ─── dialog focus / scroll management ───
const _modalTriggers = new WeakMap();
function _visibleModal() {
  return [...document.querySelectorAll(".pv-overlay[role='dialog']")].reverse()
    .find(el => !el.hasAttribute("data-ui-closing") && getComputedStyle(el).display !== "none");
}
function modalOpened(el) {
  if (!el) return;
  const active = document.activeElement;
  if (active && active !== document.body) _modalTriggers.set(el, active);
  document.body.classList.add("modal-open");
  globalThis.CreatorHubMotion?.modalOpened?.(el);
}
function modalClosed(el) {
  if (!el) return;
  globalThis.CreatorHubMotion?.modalClosed?.(el);
  if (!_visibleModal()) document.body.classList.remove("modal-open");
  const trigger = _modalTriggers.get(el);
  _modalTriggers.delete(el);
  if (trigger && trigger.isConnected && typeof trigger.focus === "function") {
    setTimeout(() => { if (!_visibleModal()) trigger.focus({ preventScroll: true }); }, 0);
  }
}
function _modalFocusables(el) {
  return [...el.querySelectorAll(
    'button:not([disabled]),a[href],input:not([disabled]),textarea:not([disabled]),select:not([disabled]),[tabindex]:not([tabindex="-1"])'
  )].filter(node => node.offsetParent !== null);
}

// ─── 通用模态(替代原生 prompt / confirm:下拉 / 文本输入 / 确认)───
let _uiResolve = null, _uiGetVal = null, _uiCancelVal = null, _uiSubmit = null, _uiBusy = false, _uiBusyText = "保存中";
function _uiClose(val) {
  if (_uiBusy) return;
  if (typeof _openSelectClose === "function") _openSelectClose();
  if (typeof _openDateClose === "function") _openDateClose();
  if (typeof OPEN_META_COMBO !== "undefined" && OPEN_META_COMBO) OPEN_META_COMBO.close();
  const modal = $("uimodal");
  modal.style.display = "none";
  modalClosed(modal);
  document.removeEventListener("keydown", _uiKey);
  const r = _uiResolve; _uiResolve = null; _uiGetVal = null; _uiSubmit = null;
  if (r) r(val);
}
function _uiKey(e) {
  if (e.isComposing || e.defaultPrevented) return;
  if (e.key === "Escape") uiModalCancel();
  else if (e.key === "Enter" && document.activeElement
      && !["TEXTAREA", "BUTTON"].includes(document.activeElement.tagName)) uiModalOk();
}
function uiModalCancel() { _uiClose(_uiCancelVal); }
function uiEditorError(message, fieldId = "") {
  const error = new Error(message); error.fieldId = fieldId; throw error;
}
function uiEditorNotice(message, error = false) {
  const feedback = $("ui-feedback");
  feedback.hidden = !message;
  feedback.dataset.tone = error ? "error" : "neutral";
  feedback.setAttribute("role", error ? "alert" : "status");
  feedback.textContent = message;
}
async function uiModalOk() {
  if (_uiBusy) return;
  if (!_uiSubmit) { _uiClose(_uiGetVal ? _uiGetVal() : ""); return; }
  const body = $("ui-body"), modal = $("uimodal");
  let value, success = false;
  try {
    const invalid = [...body.querySelectorAll("input,textarea,select")].find(el => el.willValidate && !el.validity.valid);
    if (invalid) uiEditorError(invalid.validationMessage, invalid.id);
    value = _uiGetVal ? _uiGetVal() : "";
    _uiBusy = true; body.inert = true; modal.setAttribute("aria-busy", "true");
    modal.querySelectorAll(".pv-close,#ui-actions .ghost").forEach(button => { button.disabled = true; });
    uiEditorNotice(_uiBusyText === "保存中" ? "正在保存，请稍候…" : `${_uiBusyText}，请稍候…`);
    $("ui-feedback").focus({ preventScroll: true });
    success = await withBusy($("ui-ok"), _uiBusyText, () => _uiSubmit(value)) !== false;
  } catch (error) {
    uiEditorNotice(error.fieldId ? error.message : (_uiBusyText === "保存中" ? "保存未完成：" : "") + error.message, true);
    body.inert = false;
    const field = error.fieldId && $(error.fieldId);
    if (field) {
      setFieldError(field, error.message);
      const details = field.closest("details"); if (details) details.open = true;
      const target = field.closest(".cs,.dt")?.querySelector(".cs-trg,.dt-trg") || field;
      if (target !== field) {
        target.setAttribute("aria-invalid", "true");
        target.setAttribute("aria-describedby", field.getAttribute("aria-describedby") || "");
      }
      target.focus();
    } else $("ui-feedback").focus({ preventScroll: true });
  } finally {
    _uiBusy = false; body.inert = false; modal.removeAttribute("aria-busy");
    modal.querySelectorAll(".pv-close,#ui-actions .ghost").forEach(button => { button.disabled = false; });
  }
  if (success) _uiClose(value);
}
function _uiOpen(title, hint, { okText = "确定", danger = false, wide = false, submit = null, icon = "i-edit", busyText = "保存中", noticeText = undefined } = {}) {
  const previousExtraAction = $("ui-extra-action");
  if (previousExtraAction) previousExtraAction.remove();
  $("ui-title").textContent = title || "";
  $("ui-hint").textContent = hint || "";
  $("ui-hint").hidden = !hint;
  $("ui-icon").setAttribute("href", "#" + (danger ? "i-trash" : icon));
  _uiSubmit = submit; _uiBusy = false; _uiBusyText = busyText || "保存中";
  uiEditorNotice(noticeText !== undefined ? noticeText : (submit ? "更改仅在保存后生效" : ""));
  const ok = $("ui-ok");
  ok.innerHTML = `<svg aria-hidden="true"><use href="#${danger ? "i-trash" : "i-check"}"/></svg>` + esc(okText);
  ok.classList.toggle("danger", !!danger);
  ok.style.cssText = "flex:0 0 auto";
  const modal = $("uimodal");
  modal.dataset.editor = String(wide);
  modal.dataset.danger = String(!!danger);
  modal.querySelector(".rp-box").style.width = wide ? "min(94vw,720px)" : "min(94vw,480px)";
  const body = $("ui-body"); body.inert = false; body.scrollTop = 0;
  body.oninput = body.onchange = event => {
    const field = event.target;
    if (field.getAttribute("aria-invalid") !== "true") return;
    setFieldError(field, "");
    const target = field.closest(".cs,.dt")?.querySelector(".cs-trg,.dt-trg");
    if (target) {
      target.removeAttribute("aria-invalid");
      if (field.getAttribute("aria-describedby")) target.setAttribute("aria-describedby", field.getAttribute("aria-describedby"));
      else target.removeAttribute("aria-describedby");
    }
  };
  modal.style.display = "flex";
  modalOpened(modal);
  document.addEventListener("keydown", _uiKey);
  setTimeout(() => {
    if (modal.style.display === "none" || modal.dataset.uiClosing || _uiBusy) return;
    const el = [...body.querySelectorAll("input,textarea,.cs-trg,.dt-trg,select,button")]
      .find(node => node.offsetParent !== null && !node.classList.contains("cs-native") && !node.classList.contains("dt-native"));
    if (wide) { $("ui-title").tabIndex = -1; $("ui-title").focus({ preventScroll: true }); }
    else if (el) el.focus({ preventScroll: true });
    else (danger ? modal.querySelector("#ui-actions .ghost") : ok).focus();
  }, 30);
}
// 确认框。返回 true / false。danger=true 时确定按钮红色(危险操作)
function uiConfirm({ title = "确认", message = "", okText = "确定", danger = false } = {}) {
  return new Promise(res => {
    _uiResolve = res; _uiGetVal = () => true; _uiCancelVal = false;
    $("ui-body").innerHTML = "";
    _uiOpen(title, message, { okText, danger, icon: "i-info" });
  });
}
// 下拉选择。options:[{value,label,disabled}]。返回选中 value 或 null(取消)
function uiSelect({ title, hint, options, value }) {
  return new Promise(res => {
    _uiResolve = res; _uiCancelVal = null;
    _uiGetVal = () => { const el = $("ui-body").querySelector("select,input,textarea"); return el ? el.value : ""; };
    $("ui-body").innerHTML =
      `<select id="ui-sel" style="width:100%" aria-labelledby="ui-title">` +
      options.map(o => `<option value="${esc(o.value)}"${o.value === value ? " selected" : ""}${o.disabled ? " disabled" : ""}>${esc(o.label)}</option>`).join("") +
      `</select>`;
    enhanceSelect($("ui-sel"));
    _uiOpen(title, hint, { icon: "i-list" });
  });
}
// 文本输入(单行或多行)。返回字符串或 null(取消)
function uiPrompt({ title, hint, value, placeholder, multiline, rows, secret = false, submit = null }) {
  return new Promise(res => {
    _uiResolve = res; _uiCancelVal = null;
    _uiGetVal = () => { const el = $("ui-body").querySelector("select,input,textarea"); return el ? el.value : ""; };
    $("ui-body").innerHTML = multiline
      ? `<textarea id="ui-inp" aria-labelledby="ui-title" rows="${rows || 6}" placeholder="${esc(placeholder || "")}">${esc(value || "")}</textarea>`
      : `<input id="ui-inp" aria-labelledby="ui-title" type="${secret ? "password" : "text"}" value="${esc(value || "")}" placeholder="${esc(placeholder || "")}" autocomplete="${secret ? "current-password" : "off"}">`;
    _uiOpen(title, hint, { submit, wide: !!multiline, okText: submit ? "保存修改" : "确定" });
  });
}

// 01b-progress-center.js — 全局统一 SSE 实时进度总线与顶栏「活动任务中心」浮层。
(() => {
  const ACTIVE_STATES = new Set(["queued", "running", "waiting_user", "blocked"]);
  const TERMINAL_STATES = new Set(["completed", "failed", "canceled", "skipped"]);
  const CATEGORY_META = {
    collection: { label: "关键词采集", tab: "collections" },
    share_download: { label: "链接下载", tab: "share-download" },
    publish: { label: "内容发布", tab: "publish" },
    monitor_download: { label: "监控下载", tab: "monitors" },
    collection_download: { label: "采集下载", tab: "collections" },
    monitor_scan: { label: "主页作品监控", tab: "monitors" },
    follow_sync: { label: "关注/粉丝", tab: "hub" },
    matrix_batch: { label: "矩阵批处理", tab: "accounts" },
    works_sync: { label: "作品同步", tab: "hub" },
    comment_rule: { label: "自动评论", tab: "autocomment" },
    transcript: { label: "文案提取", tab: "media-hub" },
    transcript_batch: { label: "批量提文案", tab: "media-hub" },
    remix: { label: "视频二创", tab: "remix-studio" },
    remix_gen: { label: "AI 生成画面", tab: "remix-studio" },
    remix_variant: { label: "多号变体", tab: "publish" },
    runtime: { label: "系统组件", tab: "accounts" },
    task: { label: "后台任务", tab: "queue" },
  };
  const STATUS_META = {
    queued: { label: "排队中", tone: "neutral" },
    running: { label: "执行中", tone: "info" },
    waiting_user: { label: "需人工处理", tone: "warn" },
    blocked: { label: "风控延后", tone: "warn" },
    completed: { label: "已完成", tone: "ok" },
    failed: { label: "失败", tone: "danger" },
    skipped: { label: "已暂缓", tone: "warn" },
    canceled: { label: "已取消", tone: "neutral" },
  };

  const tasks = new Map();
  const listeners = new Set();
  const eventListeners = new Map();
  let es = null;
  let connected = false;
  let reconnectTimer = null;
  let fallbackTimer = null;
  let tickTimer = null;
  let drawerOpen = false;
  let started = false;

  function fmtBytes(bytes) {
    let n = Number(bytes || 0);
    if (!Number.isFinite(n) || n <= 0) return "0 B";
    if (n < 1024) return `${Math.round(n)} B`;
    const units = ["KB", "MB", "GB", "TB"];
    let i = -1;
    do { n /= 1024; i++; } while (n >= 1024 && i < units.length - 1);
    return `${n.toFixed(n >= 100 ? 0 : n >= 10 ? 1 : 2)} ${units[i]}`;
  }

  function fmtSpeed(bps) {
    const n = Number(bps || 0);
    if (!Number.isFinite(n) || n <= 0) return "";
    return `${fmtBytes(n)}/s`;
  }

  function fmtDuration(sec) {
    const s = Math.max(0, Math.round(Number(sec || 0)));
    if (s < 60) return `${s}s`;
    const m = Math.floor(s / 60);
    const rem = s % 60;
    if (m < 60) return rem ? `${m}分${String(rem).padStart(2, "0")}秒` : `${m}分`;
    const h = Math.floor(m / 60);
    return `${h}小时${m % 60}分`;
  }

  function fmtEta(sec) {
    const n = Number(sec);
    if (!Number.isFinite(n) || n <= 0) return "";
    return `剩余约 ${fmtDuration(n)}`;
  }

  function fmtCountdown(iso) {
    if (!iso) return "";
    const ts = Date.parse(iso.endsWith("Z") ? iso : iso + "Z");
    if (!Number.isFinite(ts)) return "";
    const diff = Math.ceil((ts - Date.now()) / 1000);
    if (diff <= 0) return "即将恢复";
    const m = Math.floor(diff / 60);
    const s = diff % 60;
    if (m >= 60) return `${Math.floor(m / 60)}:${String(m % 60).padStart(2, "0")}:${String(s).padStart(2, "0")} 后恢复`;
    return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")} 后恢复`;
  }

  function elapsedSeconds(task) {
    if (TERMINAL_STATES.has(task.status)) return Math.max(0, Number(task.elapsed_seconds || 0));
    const startedTs = task.started_at ? Date.parse(task.started_at.endsWith("Z") ? task.started_at : task.started_at + "Z") : NaN;
    if (Number.isFinite(startedTs)) return Math.max(0, Math.floor((Date.now() - startedTs) / 1000));
    return Math.max(0, Number(task.elapsed_seconds || 0));
  }

  function renderProgressBar({ determinate = false, percent = null, tone = "info", label = "任务进度", compact = false } = {}) {
    const hasPct = determinate && percent !== null && percent !== undefined && Number.isFinite(Number(percent));
    const pct = hasPct ? Math.max(0, Math.min(100, Number(percent))) : 0;
    const cls = [
      "progress-track",
      compact ? "is-compact" : "",
      hasPct ? "" : "is-indeterminate",
    ].filter(Boolean).join(" ");
    const fillCls = ["progress-fill", tone && tone !== "info" ? `tone-${tone}` : ""].filter(Boolean).join(" ");
    const widthStyle = hasPct ? `width:${pct.toFixed(1)}%` : "";
    const ariaVal = hasPct ? ` aria-valuenow="${Math.round(pct)}"` : "";
    return `<div class="${cls}" role="progressbar" aria-label="${esc(label)}" aria-valuemin="0" aria-valuemax="100"${ariaVal}><div class="${fillCls}" style="${widthStyle}"></div></div>`;
  }

  function sortedTasks() {
    const rank = { waiting_user: 0, running: 1, queued: 2, blocked: 3, failed: 4, skipped: 5, canceled: 6, completed: 7 };
    return [...tasks.values()].sort((a, b) => {
      const ra = rank[a.status] ?? 9;
      const rb = rank[b.status] ?? 9;
      if (ra !== rb) return ra - rb;
      return String(b.updated_at || "").localeCompare(String(a.updated_at || ""));
    });
  }

  function notify(changedTask = null, kind = "update") {
    for (const fn of listeners) {
      try { fn(changedTask, kind); } catch (_) {}
    }
    renderTrigger();
    if (drawerOpen) renderDrawer();
    ensureTickLoop();
    try {
      window.dispatchEvent(new CustomEvent("creatorhub:progress:update", { detail: { task: changedTask, kind } }));
    } catch (_) {}
  }

  function emitBusinessEvent(name, payload) {
    const set = eventListeners.get(name);
    if (set) {
      for (const fn of set) {
        try { fn(payload); } catch (_) {}
      }
    }
    try {
      window.dispatchEvent(new CustomEvent(`creatorhub:sse:${name}`, { detail: payload }));
    } catch (_) {}
  }

  function applyTask(task) {
    if (!task || !task.task_key) return;
    const prev = tasks.get(task.task_key);
    tasks.set(task.task_key, task);
    if (prev && ACTIVE_STATES.has(prev.status) && TERMINAL_STATES.has(task.status)) {
      onTaskFinished(task);
    }
    if (task.category === "follow_sync") {
      syncFollowUiFromTask(task);
    }
    notify(task, "task");
  }

  function syncFollowUiFromTask(task) {
    if (typeof renderFollowSyncStatus !== "function") return;
    const dir = task.extra?.direction;
    if (!dir || String(task.account_id || "") !== String(typeof HUB_ACC !== "undefined" ? HUB_ACC : "")) return;
    const stMap = { queued: "queued", running: "running", blocked: "deferred", skipped: "deferred", completed: "completed", failed: "failed", canceled: "canceled" };
    const view = {
      id: task.extra?.job_id || "",
      account_id: task.account_id,
      direction: dir,
      status: task.extra?.job_status || stMap[task.status] || task.status,
      phase: task.phase,
      pages: task.metrics?.pages || 0,
      fetched: task.metrics?.fetched || 0,
      saved: task.metrics?.saved || 0,
      added: task.metrics?.added || 0,
      expected_total: task.total || 0,
      percent: task.percent,
      capped: !!task.extra?.capped,
      source: task.extra?.source || "",
      error: task.error || "",
      cancelable: !!task.cancelable,
    };
    renderFollowSyncStatus(dir, view);
    if (task.status === "completed" && typeof refreshFollows === "function") {
      refreshFollows(dir, 1);
      if (typeof refreshHubSummary === "function") refreshHubSummary();
    }
  }

  function onTaskFinished(task) {
    // 重要后台任务完成时刷新相关视图角标；避免与用户当前操作冲突。
    if (typeof refreshTaskQueueBadge === "function") refreshTaskQueueBadge();
    if (typeof CURRENT_TAB !== "undefined" && CURRENT_TAB === "queue" && typeof refreshTaskQueue === "function") {
      refreshTaskQueue();
    }
    if (task.category === "share_download" && task.status === "completed") {
      if (typeof refreshShareHistory === "function") refreshShareHistory();
    } else if (task.category === "collection") {
      if (typeof CURRENT_TAB !== "undefined" && CURRENT_TAB === "collections" && typeof refreshCollections === "function") {
        refreshCollections();
      }
    } else if (task.category === "publish") {
      if (typeof CURRENT_TAB !== "undefined" && CURRENT_TAB === "publish" && typeof refreshPublish === "function") {
        refreshPublish();
      }
    } else if (task.category === "monitor_scan" || task.category === "monitor_download") {
      if (typeof CURRENT_TAB !== "undefined" && CURRENT_TAB === "monitors") {
        if (typeof refreshMonitors === "function") refreshMonitors();
        if (typeof refreshContents === "function") refreshContents();
      }
    } else if (task.category === "works_sync" && task.status === "completed") {
      if (typeof CURRENT_TAB !== "undefined" && CURRENT_TAB === "hub") {
        if (typeof refreshMyWorks === "function") refreshMyWorks();
        if (typeof refreshHubSummary === "function") refreshHubSummary();
      }
    }
  }

  function applySnapshot(list) {
    tasks.clear();
    if (Array.isArray(list)) {
      list.forEach(item => { if (item && item.task_key) tasks.set(item.task_key, item); });
    }
    notify(null, "snapshot");
  }

  function renderTrigger() {
    const btn = $("activity-trigger");
    if (!btn) return;
    const all = [...tasks.values()];
    const active = all.filter(t => ACTIVE_STATES.has(t.status));
    const waiting = active.filter(t => t.status === "waiting_user");
    const running = active.filter(t => t.status === "running" || t.status === "queued");
    const failedRecent = all.filter(t => t.status === "failed");

    const labelEl = $("activity-trigger-label");
    const countEl = $("activity-trigger-count");
    const barEl = $("activity-trigger-bar");

    const isIdle = active.length === 0 && failedRecent.length === 0;
    btn.classList.toggle("is-idle", isIdle);
    btn.classList.toggle("is-active", active.length > 0);
    btn.classList.toggle("is-warn", waiting.length > 0);
    btn.classList.toggle("is-error", waiting.length === 0 && active.length === 0 && failedRecent.length > 0);
    btn.title = active.length > 0
      ? `活动任务中心 · ${active.length} 项进行中`
      : (failedRecent.length > 0 ? `活动任务中心 · ${failedRecent.length} 项失败` : "活动任务中心 · 查看后台实时进度");

    const detTasks = running.filter(t => t.determinate && Number.isFinite(Number(t.percent)));
    const avgPct = detTasks.length
      ? Math.round(detTasks.reduce((sum, t) => sum + Math.max(0, Math.min(100, Number(t.percent))), 0) / detTasks.length)
      : null;

    if (waiting.length > 0) {
      if (labelEl) labelEl.textContent = `需处理 ${waiting.length}`;
    } else if (running.length > 0) {
      if (labelEl) labelEl.textContent = avgPct !== null ? `进行中 · ${avgPct}%` : `进行中`;
    } else if (active.length > 0) {
      if (labelEl) labelEl.textContent = `等待恢复 ${active.length}`;
    } else if (failedRecent.length > 0) {
      if (labelEl) labelEl.textContent = `失败 ${failedRecent.length}`;
    } else {
      if (labelEl) labelEl.textContent = "活动中心";
    }

    if (countEl) {
      const badgeNum = active.length || all.length;
      countEl.hidden = badgeNum <= 0;
      countEl.textContent = String(badgeNum);
    }

    if (barEl) {
      const inner = barEl.firstElementChild;
      if (running.length > 0 && inner) {
        barEl.classList.add("on");
        barEl.classList.toggle("indeterminate", avgPct === null);
        inner.style.width = avgPct !== null ? `${avgPct}%` : "";
      } else {
        barEl.classList.remove("on", "indeterminate");
        if (inner) inner.style.width = "0%";
      }
    }
  }

  function taskMetaLine(task) {
    const bits = [];
    if (task.unit === "bytes" && Number(task.total) > 0) {
      bits.push(`${fmtBytes(task.current)} / ${fmtBytes(task.total)}`);
    } else if (task.unit === "bytes" && Number(task.current) > 0) {
      bits.push(`已下载 ${fmtBytes(task.current)}`);
    } else if (Number(task.total) > 0 && task.unit === "items") {
      bits.push(`${fmtNum(task.current)} / ${fmtNum(task.total)}`);
    }
    const spd = fmtSpeed(task.speed_bps);
    if (spd) bits.push(spd);
    const eta = fmtEta(task.eta_seconds);
    if (eta) bits.push(eta);
    if (task.status === "blocked" && task.next_allowed_at) {
      const cd = fmtCountdown(task.next_allowed_at);
      if (cd) bits.push(cd);
    }
    const sec = elapsedSeconds(task);
    if (sec > 0 && ACTIVE_STATES.has(task.status)) bits.push(`已用 ${fmtDuration(sec)}`);
    return bits.join(" · ");
  }

  function renderDrawerItem(task) {
    const cat = CATEGORY_META[task.category] || CATEGORY_META.task;
    const st = STATUS_META[task.status] || STATUS_META.running;
    const pfName = task.platform && typeof PF_NAME !== "undefined" ? (PF_NAME[task.platform] || task.platform) : "";
    const barTone = st.tone === "danger" ? "danger" : st.tone === "warn" ? "warn" : st.tone === "ok" ? "ok" : "info";
    const hasPct = task.determinate && task.percent !== null && task.percent !== undefined && Number.isFinite(Number(task.percent));
    const pctText = hasPct ? `${Math.round(Number(task.percent))}%` : (ACTIVE_STATES.has(task.status) ? "进行中" : st.label);
    const meta = taskMetaLine(task);
    const showBar = ACTIVE_STATES.has(task.status) || task.status === "completed";
    const actionBtn = task.action_required
      ? `<button type="button" class="sm" onclick="window.CreatorHubProgress.handleTaskAction(${jsArg(task.task_key)})">${esc(task.action_required.label || "去处理")}</button>`
      : "";
    return `<article class="act-item tone-${st.tone}" data-task-key="${esc(task.task_key)}">
      <div class="act-item-head">
        <div class="act-item-badges">
          <span class="pill bare">${esc(cat.label)}</span>
          ${pfName ? `<span class="pill bare">${esc(pfName)}</span>` : ""}
          <span class="pill ${st.tone === "ok" ? "done" : st.tone === "danger" ? "failed" : st.tone === "warn" ? "pending" : "downloading"} bare">${esc(st.label)}</span>
        </div>
        <span class="act-item-pct progress-num">${esc(pctText)}</span>
      </div>
      <div class="act-item-title" title="${esc(task.title)}">${esc(task.title)}</div>
      <div class="act-item-phase">
        <span>${esc(task.phase_label || st.label)}</span>
        ${task.detail ? `<span class="mut"> · ${esc(task.detail)}</span>` : ""}
      </div>
      ${showBar ? renderProgressBar({ determinate: task.determinate, percent: task.percent, tone: barTone, label: task.title, compact: true }) : ""}
      ${meta ? `<div class="act-item-meta progress-num">${esc(meta)}</div>` : ""}
      ${task.error ? `<div class="act-item-err" title="${esc(task.error)}">${esc(task.error)}</div>` : ""}
      <div class="act-item-actions">
        ${actionBtn}
        ${task.cancelable ? `<button type="button" class="ghost sm danger" onclick="window.CreatorHubProgress.cancelTask(${jsArg(task.task_key)}, this)">取消</button>` : ""}
        <button type="button" class="ghost sm" onclick="window.CreatorHubProgress.jumpToTask(${jsArg(task.task_key)})">定位</button>
      </div>
    </article>`;
  }

  function renderDrawer() {
    const body = $("activity-drawer-body");
    const sub = $("activity-drawer-sub");
    const clearBtn = $("activity-clear-btn");
    if (!body) return;
    const all = sortedTasks();
    const active = all.filter(t => ACTIVE_STATES.has(t.status));
    const finished = all.filter(t => TERMINAL_STATES.has(t.status));
    if (clearBtn) clearBtn.hidden = finished.length === 0;
    if (sub) {
      const connHint = connected ? "实时推送已连接" : "自动重连中";
      sub.textContent = active.length
        ? `${active.length} 项进行中 · ${connHint}`
        : (finished.length ? `近期 ${finished.length} 项已结束 · ${connHint}` : `当前无后台活动任务 · ${connHint}`);
    }
    if (!all.length) {
      setHtmlIfChanged(body, `<div class="act-empty"><div class="empty-ic">${ic("i-check")}</div><b>一切空闲</b><span>发起采集、链接下载、发布或批量检测后，可在这里跨页查看实时进度。</span></div>`);
      return;
    }
    const groups = [
      ["需要处理", all.filter(t => t.status === "waiting_user" || t.status === "blocked")],
      ["正在执行", all.filter(t => t.status === "running" || t.status === "queued")],
      ["最近结束", finished],
    ].filter(([, list]) => list.length > 0);
    const html = groups.map(([title, list]) =>
      `<section class="act-group"><h4 class="act-group-title">${esc(title)} <span>${list.length}</span></h4><div class="act-list">${list.map(renderDrawerItem).join("")}</div></section>`
    ).join("");
    setHtmlIfChanged(body, html);
  }

  function toggleDrawer(force) {
    const drawer = $("activity-drawer");
    const trigger = $("activity-trigger");
    if (!drawer) return;
    drawerOpen = typeof force === "boolean" ? force : !drawerOpen;
    drawer.hidden = !drawerOpen;
    if (trigger) trigger.setAttribute("aria-expanded", String(drawerOpen));
    if (drawerOpen) {
      renderDrawer();
      ensureTickLoop();
    }
  }

  function ensureTickLoop() {
    const hasLive = [...tasks.values()].some(t => ACTIVE_STATES.has(t.status));
    if (drawerOpen && hasLive) {
      if (!tickTimer) {
        tickTimer = setInterval(() => {
          if (drawerOpen && !document.hidden) renderDrawer();
        }, 1000);
      }
    } else if (tickTimer) {
      clearInterval(tickTimer);
      tickTimer = null;
    }
  }

  async function cancelTask(taskKey, btn = null) {
    if (!taskKey) return;
    const run = async () => {
      try {
        const res = await api(`/api/progress/tasks/${encodeURIComponent(taskKey)}/cancel`, { method: "POST" });
        if (res && res.ok) toast("已发送取消请求", "info", 3000);
      } catch (e) {
        toast("取消失败：" + e.message, "err");
      }
    };
    if (btn) await withBusy(btn, "取消中", run);
    else await run();
  }

  async function clearFinished() {
    try {
      await api("/api/progress/clear-finished", { method: "POST" });
      for (const [key, item] of [...tasks.entries()]) {
        if (TERMINAL_STATES.has(item.status)) tasks.delete(key);
      }
      notify(null, "clear_finished");
    } catch (e) {
      toast("清理失败：" + e.message, "err");
    }
  }

  function jumpToTask(taskKey) {
    const task = tasks.get(taskKey);
    if (!task) return;
    const cat = CATEGORY_META[task.category] || CATEGORY_META.task;
    const targetTab = task.source_tab || cat.tab || "queue";
    if (task.platform && typeof PLATFORM !== "undefined" && task.platform !== PLATFORM && !["share-download", "accounts", "queue", "media-hub", "remix-studio"].includes(targetTab)) {
      if (typeof switchPlatform === "function") switchPlatform(task.platform);
    }
    if ((task.category === "remix" || task.category === "remix_gen") && task.extra?.project_id) {
      const pid = Number(task.extra.project_id);
      window.__chRemixProjectId = pid;
      if (typeof switchTab === "function") switchTab("remix-studio", true);
      setTimeout(() => {
        window.dispatchEvent(new CustomEvent("creatorhub:remix:open-project", { detail: { project_id: pid } }));
      }, 60);
      toggleDrawer(false);
      return;
    }
    if (task.category === "transcript" && task.extra?.source_kind && task.extra?.source_id) {
      const preset = {
        uid: `${task.extra.source_kind}:${task.extra.source_id}`,
        source_kind: task.extra.source_kind,
        id: Number(task.extra.source_id),
      };
      window.__chMediaPreset = preset;
      if (typeof switchTab === "function") switchTab("media-hub", true);
      setTimeout(() => {
        window.dispatchEvent(new CustomEvent("creatorhub:media-select", { detail: preset }));
      }, 60);
      toggleDrawer(false);
      return;
    }
    if (typeof switchTab === "function") switchTab(targetTab, true);
    toggleDrawer(false);
  }

  function handleTaskAction(taskKey) {
    const task = tasks.get(taskKey);
    const act = task && task.action_required;
    if (!act) { jumpToTask(taskKey); return; }
    if (act.kind === "open_browser" && act.account_id && typeof openAccountBrowser === "function") {
      openAccountBrowser(act.account_id, act.url || "");
      return;
    }
    if (act.kind === "close_and_publish" && act.task_id && typeof runPublish === "function") {
      toggleDrawer(false);
      runPublish(act.task_id, true);
      return;
    }
    jumpToTask(taskKey);
  }

  async function fetchSnapshotFallback() {
    if (document.documentElement?.dataset?.preview === "true") return;
    try {
      const r = await apiFetch("/api/progress/tasks");
      if (!r.ok) return;
      const data = await r.json();
      if (data && Array.isArray(data.tasks)) applySnapshot(data.tasks);
    } catch (_) {}
  }

  function connect() {
    if (document.documentElement?.dataset?.preview === "true") return;
    if (typeof EventSource === "undefined") {
      fetchSnapshotFallback();
      if (!fallbackTimer) fallbackTimer = setInterval(fetchSnapshotFallback, 3000);
      return;
    }
    if (es) { try { es.close(); } catch (_) {} es = null; }
    clearTimeout(reconnectTimer);
    try {
      es = new EventSource("/api/progress/stream");
      es.addEventListener("snapshot", e => {
        connected = true;
        if (fallbackTimer) { clearInterval(fallbackTimer); fallbackTimer = null; }
        try {
          const data = JSON.parse(e.data || "{}");
          applySnapshot(data.tasks || []);
        } catch (_) {}
      });
      es.addEventListener("task", e => {
        connected = true;
        try { applyTask(JSON.parse(e.data || "{}")); } catch (_) {}
      });
      es.addEventListener("remove", e => {
        try {
          const data = JSON.parse(e.data || "{}");
          if (data.task_key && tasks.delete(data.task_key)) notify(null, "remove");
        } catch (_) {}
      });
      es.addEventListener("clear_finished", e => {
        try {
          const data = JSON.parse(e.data || "{}");
          (data.task_keys || []).forEach(k => tasks.delete(k));
          notify(null, "clear_finished");
        } catch (_) {}
      });
      es.addEventListener("event", e => {
        try {
          const data = JSON.parse(e.data || "{}");
          if (data.name) emitBusinessEvent(data.name, data.payload || {});
        } catch (_) {}
      });
      es.onerror = () => {
        connected = false;
        if (drawerOpen) renderDrawer();
        if (es) { try { es.close(); } catch (_) {} es = null; }
        if (!fallbackTimer) fallbackTimer = setInterval(fetchSnapshotFallback, 4000);
        clearTimeout(reconnectTimer);
        reconnectTimer = setTimeout(connect, 3500);
      };
    } catch (_) {
      connected = false;
      if (!fallbackTimer) fallbackTimer = setInterval(fetchSnapshotFallback, 4000);
    }
  }

  function start() {
    if (started) return;
    started = true;
    document.addEventListener("click", e => {
      if (!drawerOpen) return;
      const drawer = $("activity-drawer");
      const trigger = $("activity-trigger");
      if (drawer && !drawer.contains(e.target) && (!trigger || !trigger.contains(e.target))) {
        toggleDrawer(false);
      }
    });
    document.addEventListener("keydown", e => {
      if (e.key === "Escape" && drawerOpen) toggleDrawer(false);
    });
    const spinner = $("busy-spinner");
    if (spinner) {
      spinner.style.cursor = "pointer";
      spinner.title = "点击打开活动任务中心";
      spinner.addEventListener("click", () => {
        if (tasks.size > 0) toggleDrawer(true);
      });
    }
    connect();
  }

  window.CreatorHubProgress = {
    start,
    isConnected: () => connected,
    getTasks: sortedTasks,
    getTask: key => tasks.get(key) || null,
    getActiveCount: () => [...tasks.values()].filter(t => ACTIVE_STATES.has(t.status)).length,
    subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn); },
    onEvent(name, fn) {
      if (!eventListeners.has(name)) eventListeners.set(name, new Set());
      eventListeners.get(name).add(fn);
      return () => eventListeners.get(name)?.delete(fn);
    },
    toggleDrawer,
    cancelTask,
    clearFinished,
    jumpToTask,
    handleTaskAction,
    fmtBytes,
    fmtSpeed,
    fmtDuration,
    fmtEta,
    fmtCountdown,
    renderProgressBar,
  };
})();

// 02-ui-controls.js — 渐进增强下拉框、自定义悬浮提示、日期时间选择器与总览趋势图。
// ─── 自定义下拉:渐进增强原生 <select>(美化展开列表)───
// 弹层挂到 body 以避开卡片 overflow；Tab 时显式回到文档顺序，避免焦点落到 body 末尾。
let _openSelectClose = null;
function focusPopupItem(item, panel) {
  if (!item || !panel) return;
  item.focus({ preventScroll: true });
  // scrollIntoView can also scroll the document while the popup is entering.
  // Scroll only the popup; its anchor and the user's page position stay stable.
  const target = item.getBoundingClientRect(), bounds = panel.getBoundingClientRect();
  if (target.top < bounds.top + 6) panel.scrollTop -= bounds.top + 6 - target.top;
  else if (target.bottom > bounds.bottom - 6) panel.scrollTop += target.bottom - bounds.bottom + 6;
}
function focusAdjacentControl(origin, backwards = false) {
  const nodes = [...document.querySelectorAll(
    'button:not([disabled]),a[href],input:not([disabled]),textarea:not([disabled]),select:not([disabled]),[tabindex]:not([tabindex="-1"])'
  )].filter(node => node.offsetParent !== null && !node.classList.contains("cs-native") && !node.classList.contains("dt-native") && !node.closest(".cs-panel,.dt-panel"));
  const index = nodes.indexOf(origin);
  const next = nodes[index + (backwards ? -1 : 1)];
  if (next) requestAnimationFrame(() => next.focus({ preventScroll: true }));
}
function enhanceSelect(sel) {
  // React owns the assistant and matrix islands' native controls; reparenting them breaks updates.
  if (sel.dataset.cs || sel.closest(".agent-workspace,.wb-react-island")) return;
  sel.dataset.cs = "1";
  const wrap = document.createElement("div");
  wrap.className = "cs" + (sel.className ? " " + sel.className : "");
  const st = sel.getAttribute("style");
  if (st) wrap.setAttribute("style", st);
  sel.parentNode.insertBefore(wrap, sel);
  wrap.appendChild(sel);
  sel.className = "cs-native";
  sel.removeAttribute("style");
  sel.tabIndex = -1;
  sel.setAttribute("aria-hidden", "true");

  const trg = document.createElement("button");
  trg.type = "button";
  trg.className = "cs-trg";
  trg.innerHTML = `<span class="cs-lbl"></span>` +
    `<svg class="cs-arr" aria-hidden="true"><use href="#i-chevron"/></svg>`;
  trg.setAttribute("aria-haspopup", "listbox");
  trg.setAttribute("aria-expanded", "false");
  const labelEl = sel.id ? document.querySelector(`label[for="${sel.id}"]`) : null;
  const selectLabel = sel.getAttribute("aria-label") || (labelEl || {}).textContent || "选择选项";
  if (labelEl) {
    if (!labelEl.id) labelEl.id = `label-${sel.id}`;
    trg.setAttribute("aria-labelledby", labelEl.id);
    labelEl.addEventListener("click", e => { e.preventDefault(); trg.focus(); });
  } else trg.setAttribute("aria-label", selectLabel.trim());
  wrap.appendChild(trg);
  let panel = null, typeBuffer = "", typeTimer = null, anchor = null;

  function sync() {
    const o = sel.options[sel.selectedIndex];
    trg.querySelector(".cs-lbl").textContent = o ? o.textContent : "";
    trg.classList.toggle("ph", !o || o.value === "");
    trg.disabled = !!sel.disabled;
    trg.setAttribute("aria-disabled", sel.disabled ? "true" : "false");
  }
  function close() {
    if (panel) { panel.remove(); panel = null; }
    if (_openSelectClose === close) _openSelectClose = null;
    wrap.classList.remove("open");
    trg.setAttribute("aria-expanded", "false");
    trg.removeAttribute("aria-controls");
    window.removeEventListener("scroll", onScroll, true);
    window.removeEventListener("resize", close);
    document.removeEventListener("mousedown", onDoc, true);
  }
  function onDoc(e) { if (!wrap.contains(e.target) && (!panel || !panel.contains(e.target))) close(); }
  function onScroll(e) {
    if (!panel || panel.contains(e.target)) return;
    const now = trg.getBoundingClientRect();
    if (anchor && (Math.abs(now.top - anchor.top) > 1 || Math.abs(now.left - anchor.left) > 1)) position();
  }
  function position() {
    if (!panel) return;
    const r = trg.getBoundingClientRect(); anchor = r;
    if (r.bottom < 0 || r.top > window.innerHeight) { close(); return; }
    const viewportWidth = document.documentElement.clientWidth;
    panel.style.left = Math.max(6, Math.min(r.left, viewportWidth - r.width - 6)) + "px";
    panel.style.width = Math.min(r.width, viewportWidth - 12) + "px";
    const below = window.innerHeight - r.bottom - 6, above = r.top - 6;
    const placeAbove = below < 280 && above > below;
    panel.style.top = placeAbove ? "auto" : (r.bottom + 5) + "px";
    panel.style.bottom = placeAbove ? (window.innerHeight - r.top + 5) + "px" : "auto";
    panel.style.maxHeight = Math.max(80, Math.min(280, placeAbove ? above : below)) + "px";
    panel.style.maxWidth = Math.max(180, viewportWidth - 12) + "px";
  }
  function choose(i) {
    if (sel.selectedIndex !== i) {
      sel.selectedIndex = i;
      sel.dispatchEvent(new Event("input", { bubbles: true }));
      sel.dispatchEvent(new Event("change", { bubbles: true }));
    }
    sync(); close(); trg.focus({ preventScroll: true });
  }
  function focusTyped(char) {
    clearTimeout(typeTimer);
    typeBuffer += char.toLocaleLowerCase();
    typeTimer = setTimeout(() => { typeBuffer = ""; }, 650);
    if (!panel) open(false);
    requestAnimationFrame(() => {
      if (!panel) return;
      const options = [...panel.querySelectorAll('.cs-opt:not(.dis)')];
      const from = Math.max(0, options.indexOf(document.activeElement) + 1);
      const ordered = options.slice(from).concat(options.slice(0, from));
      const target = ordered.find(option => option.textContent.trim().toLocaleLowerCase().startsWith(typeBuffer));
      if (target) focusPopupItem(target, panel);
    });
  }
  function open(focusSelected = false) {
    if (sel.disabled) return;
    if (_openSelectClose && _openSelectClose !== close) _openSelectClose();
    panel = document.createElement("div");
    panel.className = "cs-panel";
    panel.id = `cs-panel-${sel.id || Math.random().toString(36).slice(2)}`;
    panel.setAttribute("role", "listbox");
    panel.setAttribute("aria-label", selectLabel.trim());
    Array.from(sel.options).forEach((o, i) => {
      if (o.hidden || o.classList.contains("hidden")) return;
      const it = document.createElement("div");
      it.className = "cs-opt" + (i === sel.selectedIndex ? " sel" : "") + (o.disabled ? " dis" : "");
      const optionLabel = document.createElement("span");
      optionLabel.className = "cs-opt-label";
      optionLabel.textContent = o.textContent;
      it.appendChild(optionLabel);
      it.setAttribute("role", "option");
      it.setAttribute("aria-selected", i === sel.selectedIndex ? "true" : "false");
      it.id = `${panel.id}-option-${i}`;
      it.tabIndex = o.disabled ? -1 : 0;
      if (!o.disabled) it.addEventListener("click", ev => { ev.preventDefault(); choose(i); });
      if (!o.disabled) it.addEventListener("keydown", ev => {
        const options = [...panel.querySelectorAll('.cs-opt:not(.dis)')];
        const index = options.indexOf(it);
        if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
          ev.preventDefault();
          focusPopupItem(options[(index + (ev.key === "ArrowDown" ? 1 : -1) + options.length) % options.length], panel);
        } else if (ev.key === "Home" || ev.key === "End") {
          ev.preventDefault(); focusPopupItem(options[ev.key === "Home" ? 0 : options.length - 1], panel);
        } else if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault(); choose(i);
        } else if (ev.key === "Escape") {
          ev.preventDefault(); ev.stopPropagation(); close(); trg.focus({ preventScroll: true });
        } else if (ev.key === "Tab") {
          ev.preventDefault(); close(); focusAdjacentControl(trg, ev.shiftKey);
        } else if (ev.key.length === 1 && !ev.altKey && !ev.ctrlKey && !ev.metaKey) {
          focusTyped(ev.key);
        }
      });
      panel.appendChild(it);
    });
    (trg.closest('.wb-sheet,[role="dialog"]') || document.body).appendChild(panel);
    position();
    wrap.classList.add("open");
    _openSelectClose = close;
    trg.setAttribute("aria-expanded", "true");
    trg.setAttribute("aria-controls", panel.id);
    window.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", close);
    setTimeout(() => document.addEventListener("mousedown", onDoc, true), 0);
    if (focusSelected) setTimeout(() => {
      const target = panel && (panel.querySelector(".cs-opt.sel:not(.dis)") || panel.querySelector(".cs-opt:not(.dis)"));
      if (target) focusPopupItem(target, panel);
    }, 0);
  }
  trg.addEventListener("click", e => { e.preventDefault(); panel ? close() : open(false); });
  trg.addEventListener("keydown", e => {
    if (["ArrowDown", "ArrowUp", "Enter", " "].includes(e.key)) {
      e.preventDefault(); if (!panel) open(true);
    } else if (e.key === "Escape" && panel) {
      e.preventDefault(); close();
    } else if (e.key.length === 1 && !e.altKey && !e.ctrlKey && !e.metaKey) {
      e.preventDefault(); focusTyped(e.key);
    }
  });
  sel.addEventListener("change", sync);
  sel._csSync = sync;
  new MutationObserver(sync).observe(sel, { childList: true, attributes: true, attributeFilter: ["disabled"] });
  sync();
}
function enhanceAllSelects(root) {
  const scope = root || document;
  if (scope.matches && scope.matches("select:not([data-cs])")) enhanceSelect(scope);
  if (scope.querySelectorAll) scope.querySelectorAll("select:not([data-cs])").forEach(enhanceSelect);
}
function csSyncAll() { document.querySelectorAll("select[data-cs]").forEach(s => s._csSync && s._csSync()); }

// ─── 自定义 tooltip:接管原生 title(首次 hover 时把 title 转 data-tip,避免系统提示)───
const _tip = document.createElement("div"); _tip.className = "tip"; document.body.appendChild(_tip);
let _tipTarget = null, _tipTimer = null;
function _tipShow(el) {
  const text = el.getAttribute("data-tip");
  if (!text || !el.isConnected) { _tipHide(); return; }
  _tip.textContent = text;
  const r = el.getBoundingClientRect(), tr = _tip.getBoundingClientRect();
  let below = false, top = r.top - tr.height - 8;
  if (top < 6) { below = true; top = r.bottom + 8; }
  const left = Math.max(6, Math.min(r.left + r.width / 2 - tr.width / 2, window.innerWidth - tr.width - 6));
  _tip.style.left = left + "px"; _tip.style.top = top + "px";
  _tip.classList.toggle("below", below);
  _tip.classList.add("show");
}
function _tipHide() { _tip.classList.remove("show"); _tipTarget = null; clearTimeout(_tipTimer); }
const _tipNoHover = () => window.matchMedia && window.matchMedia("(hover: none), (pointer: coarse)").matches;
document.addEventListener("mouseover", e => {
  const el = e.target.closest && e.target.closest("[title],[data-tip]");
  if (!el || el === _tip) return;
  if (el.hasAttribute("title")) {       // 把原生 title 搬到 data-tip,从此不再弹系统提示
    const t = el.getAttribute("title");
    if (t) { el.setAttribute("data-tip", t); if (!el.hasAttribute("aria-label")) el.setAttribute("aria-label", t); }
    el.removeAttribute("title");
  }
  if (_tipNoHover()) return;
  if (el === _tipTarget) return;
  _tipTarget = el;
  clearTimeout(_tipTimer);
  _tipTimer = setTimeout(() => { if (_tipTarget === el) _tipShow(el); }, 300);
});
document.addEventListener("mouseout", e => {
  if (_tipTarget && (!e.relatedTarget || !_tipTarget.contains(e.relatedTarget))) _tipHide();
});
document.addEventListener("focusin", e => {
  const el = e.target.closest && e.target.closest("[title],[data-tip]");
  if (!el) return;
  if (el.hasAttribute("title")) {
    const t = el.getAttribute("title");
    if (t) { el.setAttribute("data-tip", t); if (!el.hasAttribute("aria-label")) el.setAttribute("aria-label", t); }
    el.removeAttribute("title");
  }
  if (!el.matches(":focus-visible")) return;
  _tipTarget = el; clearTimeout(_tipTimer); _tipTimer = setTimeout(() => { if (_tipTarget === el && el.matches(":focus-visible")) _tipShow(el); }, 180);
});
document.addEventListener("focusout", e => {
  if (_tipTarget === e.target) _tipHide();
});
window.addEventListener("scroll", _tipHide, true);
document.addEventListener("pointerdown", _tipHide, true);
document.addEventListener("click", _tipHide);
document.addEventListener("keydown", e => { if (e.key === "Escape") _tipHide(); });

// ─── 自定义日期时间选择器:渐进增强 <input type=datetime-local> ───
const _pad2 = n => String(n).padStart(2, "0");
let _openDateClose = null;
function _dtFmt(d) { return `${d.getFullYear()}-${_pad2(d.getMonth() + 1)}-${_pad2(d.getDate())}T${_pad2(d.getHours())}:${_pad2(d.getMinutes())}`; }
function _dtDisp(d) { return `${d.getFullYear()}-${_pad2(d.getMonth() + 1)}-${_pad2(d.getDate())} ${_pad2(d.getHours())}:${_pad2(d.getMinutes())}`; }
function _dtParse(v) { const m = (v || "").match(/(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/); return m ? new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]) : null; }
function enhanceDateTime(inp) {
  if (inp.dataset.dt || inp.closest(".agent-workspace,.wb-react-island")) return; inp.dataset.dt = "1";
  const wrap = document.createElement("div");
  wrap.className = "dt" + (inp.className ? " " + inp.className : "");
  const st = inp.getAttribute("style"); if (st) wrap.setAttribute("style", st);
  inp.parentNode.insertBefore(wrap, inp); wrap.appendChild(inp);
  inp.className = "dt-native"; inp.removeAttribute("style");
  inp.tabIndex = -1; inp.setAttribute("aria-hidden", "true");
  const labelEl = inp.id ? document.querySelector(`label[for="${inp.id}"]`) : null;
  const ph = inp.getAttribute("aria-label") || (labelEl || {}).textContent || "选择日期时间";
  const trg = document.createElement("button");
  trg.type = "button"; trg.className = "dt-trg";
  trg.innerHTML = `<span class="dt-lbl"></span>` +
    `<svg class="dt-ic" aria-hidden="true"><use href="#i-calendar"/></svg>`;
  trg.setAttribute("aria-haspopup", "dialog"); trg.setAttribute("aria-expanded", "false");
  if (labelEl) {
    if (!labelEl.id) labelEl.id = `label-${inp.id}`;
    trg.setAttribute("aria-labelledby", labelEl.id);
    labelEl.addEventListener("click", e => { e.preventDefault(); trg.focus(); });
  } else trg.setAttribute("aria-label", ph.trim());
  wrap.appendChild(trg);
  let panel = null, anchor = null;
  function sync() { const d = _dtParse(inp.value); trg.querySelector(".dt-lbl").textContent = d ? _dtDisp(d) : ph; trg.classList.toggle("ph", !d); trg.disabled = !!inp.disabled; }
  function close() { if (panel) { panel.remove(); panel = null; } if (_openDateClose === close) _openDateClose = null; wrap.classList.remove("open"); trg.setAttribute("aria-expanded", "false"); trg.removeAttribute("aria-controls"); window.removeEventListener("scroll", onScroll, true); window.removeEventListener("resize", close); document.removeEventListener("mousedown", onDoc, true); }
  function onDoc(e) { if (!wrap.contains(e.target) && (!panel || !panel.contains(e.target))) close(); }
  function onScroll(e) {
    if (!panel || panel.contains(e.target)) return;
    const now = trg.getBoundingClientRect();
    if (anchor && (Math.abs(now.top - anchor.top) > 1 || Math.abs(now.left - anchor.left) > 1)) position();
  }
  function position() {
    if (!panel) return;
    const r = trg.getBoundingClientRect(); anchor = r;
    if (r.bottom < 0 || r.top > window.innerHeight) { close(); return; }
    panel.style.maxHeight = "";
    const viewportWidth = document.documentElement.clientWidth;
    panel.style.maxWidth = (viewportWidth - 12) + "px";
    const popupWidth = Math.min(panel.getBoundingClientRect().width || 280, viewportWidth - 12);
    panel.style.left = Math.max(6, Math.min(r.left, viewportWidth - popupWidth - 6)) + "px";
    const below = window.innerHeight - r.bottom - 6, above = r.top - 6;
    const placeAbove = panel.getBoundingClientRect().height > below && above > below;
    panel.style.top = placeAbove ? "auto" : (r.bottom + 5) + "px";
    panel.style.bottom = placeAbove ? (window.innerHeight - r.top + 5) + "px" : "auto";
    panel.style.maxHeight = Math.max(120, placeAbove ? above : below) + "px";
  }
  function open() {
    if (inp.disabled) return;
    if (_openSelectClose) _openSelectClose();
    if (_openDateClose && _openDateClose !== close) _openDateClose();
    const init = _dtParse(inp.value) || new Date();
    let view = new Date(init.getFullYear(), init.getMonth(), 1);
    let chosen = _dtParse(inp.value);
    let h = init.getHours(), mi = init.getMinutes();
    panel = document.createElement("div"); panel.className = "dt-panel";
    panel.id = `dt-panel-${inp.id || Math.random().toString(36).slice(2)}`;
    panel.setAttribute("role", "dialog"); panel.setAttribute("aria-label", ph.trim());
    const getH = () => { const v = parseInt(panel.querySelector(".dt-h").value, 10); return isNaN(v) ? 0 : Math.max(0, Math.min(23, v)); };
    const getM = () => { const v = parseInt(panel.querySelector(".dt-m").value, 10); return isNaN(v) ? 0 : Math.max(0, Math.min(59, v)); };
    function render() {
      const y = view.getFullYear(), m = view.getMonth();
      const lead = (new Date(y, m, 1).getDay() + 6) % 7;   // 周一为首列
      const days = new Date(y, m + 1, 0).getDate();
      const t = new Date();
      const chosenHere = chosen && chosen.getFullYear() === y && chosen.getMonth() === m;
      let cells = "";
      for (let i = 0; i < lead; i++) cells += `<span class="dt-day off"></span>`;
      for (let d = 1; d <= days; d++) {
        const today = t.getFullYear() === y && t.getMonth() === m && t.getDate() === d;
        const sel = chosen && chosen.getFullYear() === y && chosen.getMonth() === m && chosen.getDate() === d;
        cells += `<button type="button" class="dt-day${today ? " today" : ""}${sel ? " sel" : ""}" data-d="${d}" tabindex="${sel || (!chosenHere && d === 1) ? 0 : -1}" aria-label="${y} 年 ${m + 1} 月 ${d} 日${today ? "，今天" : ""}"${sel ? ' aria-current="date"' : ""}>${d}</button>`;
      }
      panel.innerHTML =
        `<div class="dt-head"><button type="button" class="dt-nav" data-nav="-1" aria-label="上个月">${ic("i-prev")}</button>` +
        `<span class="dt-title">${y} 年 ${m + 1} 月</span>` +
        `<button type="button" class="dt-nav" data-nav="1" aria-label="下个月">${ic("i-next")}</button></div>` +
        `<div class="dt-wk"><span>一</span><span>二</span><span>三</span><span>四</span><span>五</span><span>六</span><span>日</span></div>` +
        `<div class="dt-grid">${cells}</div>` +
        `<div class="dt-time"><span>时间</span><input type="number" class="dt-h" min="0" max="23" value="${_pad2(h)}" aria-label="小时"><b>:</b><input type="number" class="dt-m" min="0" max="59" value="${_pad2(mi)}" aria-label="分钟"></div>` +
        `<div class="dt-foot"><button type="button" class="ghost sm" data-act="clear">清除</button><button type="button" class="ghost sm" data-act="now">现在</button><button type="button" class="sm" data-act="ok">确定</button></div>`;
      panel.querySelectorAll(".dt-nav").forEach(b => b.onclick = () => { h = getH(); mi = getM(); view.setMonth(view.getMonth() + (+b.dataset.nav)); render(); });
      panel.querySelectorAll(".dt-day[data-d]").forEach(c => c.onclick = () => { h = getH(); mi = getM(); chosen = new Date(view.getFullYear(), view.getMonth(), +c.dataset.d, h, mi); render(); });
      if (panel.isConnected) requestAnimationFrame(() => {
        const day = panel && (panel.querySelector(".dt-day.sel") || panel.querySelector(".dt-day[data-d]"));
        if (day) focusPopupItem(day, panel);
      });
    }
    function commit(d) { inp.value = d ? _dtFmt(d) : ""; inp.dispatchEvent(new Event("change", { bubbles: true })); sync(); close(); trg.focus({ preventScroll: true }); }
    render();
    panel.addEventListener("click", e => {
      const a = e.target.closest("[data-act]"); if (!a) return;
      if (a.dataset.act === "clear") commit(null);
      else if (a.dataset.act === "now") commit(new Date());
      else { const base = chosen || new Date(); base.setHours(getH(), getM(), 0, 0); commit(base); }
    });
    (trg.closest('.wb-sheet,[role="dialog"]') || document.body).appendChild(panel);
    position();
    wrap.classList.add("open");
    _openDateClose = close;
    trg.setAttribute("aria-expanded", "true"); trg.setAttribute("aria-controls", panel.id);
    panel.addEventListener("keydown", e => {
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); trg.focus({ preventScroll: true }); return; }
      if (["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End"].includes(e.key) && e.target.classList.contains("dt-day")) {
        e.preventDefault();
        const days = [...panel.querySelectorAll(".dt-day[data-d]")];
        const index = days.indexOf(e.target);
        const delta = e.key === "ArrowLeft" ? -1 : e.key === "ArrowRight" ? 1 : e.key === "ArrowUp" ? -7 : e.key === "ArrowDown" ? 7 : 0;
        const target = e.key === "Home" ? days[0] : e.key === "End" ? days[days.length - 1] : days[Math.max(0, Math.min(days.length - 1, index + delta))];
        if (target) focusPopupItem(target, panel);
        return;
      }
      if (e.key === "Tab") {
        const focusables = [...panel.querySelectorAll('button:not([disabled]):not([tabindex="-1"]),input:not([disabled])')];
        const first = focusables[0], last = focusables[focusables.length - 1];
        if ((!e.shiftKey && e.target === last) || (e.shiftKey && e.target === first)) {
          e.preventDefault(); close(); focusAdjacentControl(trg, e.shiftKey);
        }
      }
    });
    window.addEventListener("scroll", onScroll, true); window.addEventListener("resize", close);
    setTimeout(() => document.addEventListener("mousedown", onDoc, true), 0);
    setTimeout(() => { const day = panel && (panel.querySelector(".dt-day.sel") || panel.querySelector(".dt-day[data-d]")); if (day) focusPopupItem(day, panel); }, 0);
  }
  trg.addEventListener("click", e => { e.preventDefault(); panel ? close() : open(); });
  inp.addEventListener("change", sync);
  inp._dtSync = sync;
  new MutationObserver(sync).observe(inp, { attributes: true, attributeFilter: ["disabled"] });
  sync();
}
function enhanceAllDateTime(root) {
  const scope = root || document;
  if (scope.matches && scope.matches("input[type=datetime-local]:not([data-dt])")) enhanceDateTime(scope);
  if (scope.querySelectorAll) scope.querySelectorAll("input[type=datetime-local]:not([data-dt])").forEach(enhanceDateTime);
}
function dtSyncAll() { document.querySelectorAll("input[type=datetime-local][data-dt]").forEach(i => i._dtSync && i._dtSync()); }

// ─── 总览迷你图表(近 7 天采集,纯 SVG 分组柱状)───
async function refreshOverviewChart() {
  const isCurrent = beginViewRequest("overview-chart");
  const box = $("overview-chart");
  if (!box) return;
  let d;
  try { d = await api("/api/stats/series?days=7&platform=" + PLATFORM); }
  catch (e) { if (isCurrent()) box.innerHTML = `<div class="chart-empty"><b>趋势暂未加载</b><button class="ghost sm" onclick="refreshOverviewChart()">重新加载</button></div>`; return; }
  if (!isCurrent()) return;
  const days = d.days || [], A = d.contents || [], B = d.comments || [];
  const total = A.reduce((s, n) => s + n, 0) + B.reduce((s, n) => s + n, 0);
  if (!days.length || total === 0) {
    box.innerHTML = `<div class="chart-empty">${ic("i-film")}<b>近 7 天还没有新增采集</b><span>开始采集后，这里会记录作品与评论的变化。</span></div>`;
    return;
  }
  // viewBox 坐标系,响应式缩放
  const W = Math.max(320, Math.round(box.clientWidth) || 720), H = 180, padL = 36, padR = 12, padT = 14, padB = 30;
  const iw = W - padL - padR, ih = H - padT - padB;
  const n = days.length, slot = iw / n;
  const maxV = Math.max(1, ...A, ...B);
  // y 轴参考线(0 / 中 / 顶)
  const ticks = [0, Math.round(maxV / 2), maxV].filter((v, i, a) => a.indexOf(v) === i);
  const y = v => padT + ih - (v / maxV) * ih;
  let gl = "", axt = "";
  ticks.forEach(t => {
    const yy = y(t).toFixed(1);
    gl += `<line class="gl" x1="${padL}" y1="${yy}" x2="${W - padR}" y2="${yy}"/>`;
    axt += `<text class="axt" x="${padL - 6}" y="${(+yy + 3).toFixed(1)}" text-anchor="end">${t}</text>`;
  });
  const bw = Math.max(5, Math.min(16, slot / 2 - 4));   // 每根柱宽
  let bars = "", labels = "";
  const md = (s) => s.slice(5);   // MM-DD
  for (let i = 0; i < n; i++) {
    const cx = padL + slot * i + slot / 2;
    const xa = cx - bw - 1, xb = cx + 1;
    const ha = (A[i] / maxV) * ih, hb = (B[i] / maxV) * ih;
    bars += `<rect class="bar" x="${xa.toFixed(1)}" y="${y(A[i]).toFixed(1)}" width="${bw}" height="${ha.toFixed(1)}" rx="2" fill="var(--acc)"><title>${md(days[i])} · 作品 ${A[i]}</title></rect>`;
    bars += `<rect class="bar" x="${xb.toFixed(1)}" y="${y(B[i]).toFixed(1)}" width="${bw}" height="${hb.toFixed(1)}" rx="2" fill="var(--chart-secondary)"><title>${md(days[i])} · 评论 ${B[i]}</title></rect>`;
    labels += `<text class="axt" x="${cx.toFixed(1)}" y="${H - 8}" text-anchor="middle">${md(days[i])}</text>`;
  }
  box.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="近 7 天每日新增作品与评论柱状图">${gl}${axt}${bars}${labels}</svg><details class="wb-chart-data"><summary>查看每日数据</summary><table><caption class="sr-only">每日新增作品与评论</caption><thead><tr><th>日期</th><th>作品</th><th>评论</th></tr></thead><tbody>${days.map((day, i) => `<tr><th>${esc(day)}</th><td>${Number(A[i]) || 0}</td><td>${Number(B[i]) || 0}</td></tr>`).join("")}</tbody></table></details>`;
}

// 03-navigation-platform.js — 十一平台上下文切换、平台差异化表单显隐与工作台标签页导航。
// ─── 平台切换(抖音 / 小红书) ───

async function exportMonitorReport(explicitBtn = null) {
  const btn = explicitBtn || evtBtn();
  const params = new URLSearchParams({ platform: PLATFORM });
  await withBusy(btn, "导出中", async () => {
    try {
      const response = await apiFetch("/api/reports/monitor.xlsx?" + params.toString());
      if (!response.ok) {
        let message = response.status;
        try {
          const body = await response.json();
          message = body.detail || message;
        } catch (e) { }
        throw new Error(message);
      }
      const blob = await response.blob();
      const disposition = response.headers.get("content-disposition") || "";
      const matched = disposition.match(/filename="?([^";]+)"?/i);
      const filename = matched ? matched[1] :
        `creatorhub_monitor_report_${new Date().toISOString().slice(0, 19).replace(/[-:T]/g, "")}.xlsx`;
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      toast("Excel 监控报告已导出", "ok");
    } catch (e) {
      toast("报告导出失败: " + e.message, "err");
    }
  });
}


async function _downloadExcelReport(path, fallbackName) {
  const response = await apiFetch(path);
  if (!response.ok) {
    let message = response.status >= 500 ? `服务端异常 (${response.status})` : `HTTP ${response.status}`;
    try {
      const body = await response.json();
      message = body.detail || message;
    } catch (e) { }
    throw new Error(message);
  }
  const blob = await response.blob();
  const disposition = response.headers.get("content-disposition") || "";
  const matched = disposition.match(/filename="?([^";]+)"?/i);
  const filename = matched ? matched[1] : fallbackName;
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function _moduleReportParams(module, full) {
  const params = new URLSearchParams({ platform: PLATFORM });
  if (full) {
    params.set("full", "true");
    return params;
  }
  const put = (key, value) => {
    if (value !== undefined && value !== null && String(value).trim() !== "") {
      params.set(key, String(value).trim());
    }
  };
  if (module === "monitors") {
    put("q", $("mon-search") && $("mon-search").value);
    put("group_name", $("mon-group") && $("mon-group").value);
    put("tag", $("mon-tag") && $("mon-tag").value);
  } else if (module === "contents") {
    put("target_id", CONTENT_SRC);
    put("group_name", CONTENT_GROUP);
    put("tag", CONTENT_TAG);
    put("q", $("content-search") && $("content-search").value);
    put("media_type", $("content-type") && $("content-type").value);
    put("download_status", $("content-status") && $("content-status").value);
    put("min_like_count", $("content-min-likes") && $("content-min-likes").value);
    put("min_comment_count", $("content-min-comments") && $("content-min-comments").value);
    put("sort", $("content-sort") && $("content-sort").value);
    for (const [key, value] of Object.entries(contentCaptureBounds())) put(key, value);
  } else if (module === "comment-watches") {
    put("q", $("watch-search") && $("watch-search").value);
    put("group_name", $("watch-group") && $("watch-group").value);
    put("tag", $("watch-tag") && $("watch-tag").value);
  } else if (module === "comments") {
    put("watch_id", COMMENT_SRC);
    put("group_name", COMMENT_GROUP);
    put("tag", COMMENT_TAG);
    put("q", $("comment-query") && $("comment-query").value);
    put("ip_label", $("comment-ip-label") && $("comment-ip-label").value);
    put("reply_type", $("comment-type") && $("comment-type").value);
    put("min_like_count", $("comment-min-likes") && $("comment-min-likes").value);
    put("sort", $("comment-sort") && $("comment-sort").value);
    for (const [key, value] of Object.entries(contentCaptureBounds("comment"))) put(key, value);
  } else if (module === "danmaku-watches") {
    put("q", $("danmaku-watch-search") && $("danmaku-watch-search").value);
    put("group_name", $("danmaku-watch-group") && $("danmaku-watch-group").value);
    put("tag", $("danmaku-watch-tag") && $("danmaku-watch-tag").value);
  } else if (module === "danmaku") {
    put("watch_id", DANMAKU_SRC);
    put("q", $("danmaku-query") && $("danmaku-query").value);
    const start = +(($("danmaku-time-start") && $("danmaku-time-start").value) || 0);
    const end = +(($("danmaku-time-end") && $("danmaku-time-end").value) || 0);
    if (start > 0) put("min_video_time_ms", Math.round(start * 1000));
    if (end > 0) put("max_video_time_ms", Math.round(end * 1000));
    put("sort", $("danmaku-sort") && $("danmaku-sort").value);
    for (const [key, value] of Object.entries(contentCaptureBounds("danmaku"))) put(key, value);
  }
  return params;
}

const _reportLabels = {
  monitors: "监控列表",
  contents: "作品数据",
  "comment-watches": "评论监控",
  comments: "评论数据",
  "danmaku-watches": "弹幕监控",
  danmaku: "弹幕数据",
};
const _reportCountIds = {
  monitors: "mon-filter-count",
  contents: "content-filter-count",
  "comment-watches": "watch-filter-count",
  comments: "comment-filter-count",
  "danmaku-watches": "danmaku-watch-filter-count",
  danmaku: "danmaku-filter-count",
};
function _lockExportGroup(group, active) {
  if (!group) return () => {};
  const siblings = [...group.querySelectorAll("button")].filter(button => button !== active);
  const states = siblings.map(button => button.disabled);
  siblings.forEach(button => { button.disabled = true; });
  group.classList.add("is-busy");
  group.setAttribute("aria-busy", "true");
  return () => {
    siblings.forEach((button, index) => { button.disabled = states[index]; });
    group.classList.remove("is-busy");
    group.removeAttribute("aria-busy");
  };
}

async function exportModuleReport(module, full = false, explicitBtn = null) {
  const paths = {
    monitors: "/api/reports/monitors.xlsx",
    contents: "/api/reports/contents.xlsx",
    "comment-watches": "/api/reports/comment-watches.xlsx",
    comments: "/api/reports/comments.xlsx",
    "danmaku-watches": "/api/reports/danmaku-watches.xlsx",
    danmaku: "/api/reports/danmaku.xlsx",
  };
  const path = paths[module];
  if (!path) return;
  const btn = explicitBtn || evtBtn();
  const group = btn && btn.closest(".export-actions");
  const unlock = _lockExportGroup(group, btn);
  const label = _reportLabels[module] || "模块数据";
  const params = _moduleReportParams(module, full);
  await withBusy(btn, full ? "全量导出" : "筛选导出", async () => {
    try {
      await _downloadExcelReport(
        path + "?" + params.toString(),
        "creatorhub_" + module + "_report.xlsx",
      );
      const count = $( _reportCountIds[module] )?.textContent?.trim();
      const scope = full ? "全量" : "筛选结果";
      toast(`${label} ${scope} Excel 已导出${!full && count ? `（${count}）` : ""}`, "ok");
    } catch (e) {
      toast("报告导出失败: " + e.message, "err");
    } finally {
      unlock();
    }
  });
}

let PLATFORM = "douyin";
let GLOBAL_MODE = true;
const PF_NAME = { douyin: "抖音", xhs: "小红书", rednote: "海外小红书", kuaishou: "快手", shipinhao: "视频号", tiktok: "TikTok", bilibili: "哔哩哔哩", instagram: "Instagram", twitter: "Twitter", facebook: "Facebook", youtube: "YouTube" };
let CURRENT_TAB = "overview";
const PAGE_META = {
  overview: {
    title: "指挥概览", desc: "跨平台查看账号健康态势、高赞内容快览与今日发布排期。"
  },
  "media-hub": {
    title: "汇总预览库", desc: "跨平台统一画廊预览主页作品监控、关键词采集、自有作品与本地下载素材，支持右侧分栏快览。"
  },
  "remix-studio": {
    title: "视频二创工坊", desc: "一键横转竖标题框、安全区防遮挡字幕、AI 口播重制、出海多语种译制、剪映多轨草稿导出与矩阵防重变体。"
  },
  accounts: {
    title: "账号矩阵", desc: "按跨平台人设组管理多账号，支持异常快筛、批量配代理与连续扫码补登。"
  },
  "risk-control": {
    title: "风控中心", desc: "统一管理风控规则，查看账号状态、触发原因、恢复进度与事件记录。"
  },
  monitors: {
    title: "主页作品监控", desc: "持续追踪关注的创作者主页新作品，检查采集进度与自动下载（单条作品请用「链接下载」）。"
  },
  collections: {
    title: "关键词采集", desc: "按关键词批量搜索作品、抓取评论并按需下载媒体。"
  },
  comments: {
    title: "评论监控", desc: "订阅作品或账号评论，按来源、分组和标签筛选。"
  },
  danmaku: {
    title: "弹幕监控", desc: "监控短视频播放器内的弹幕，保留每条弹幕在视频中的时间点。"
  },
  hub: {
    title: "矩阵数据与私信", desc: "横向对比全部账号涨粉、播放、0播异常与全平台聚合私信，或下钻单账号明细。"
  },
  "tiktok-tools": {
    title: "用户互动", desc: "搜索其他 TikTok 用户并创建关注、取关、私信、评论或回复任务。"
  },
  "youtube-tools": {
    title: "互动与养号", desc: "执行 YouTube 视频/评论互动、按真实播放进度观看、关键词搜索养号、筛选发现与多品牌频道管理。"
  },
  publish: {
    title: "内容发布", desc: "支持单账号精细发布或跨平台多账号错峰矩阵群发。"
  },
  queue: {
    title: "任务队列", desc: "统一查看采集、发布、评论、账号动作与下载任务的排队、执行和阻塞状态。"
  },
  autocomment: {
    title: "自动评论", desc: "配置评论与回复规则，并审核待发布文案。"
  },
  "share-download": {
    title: "链接下载", desc: "从分享文案识别链接，检查媒体信息并下载到本地。"
  },
  notifications: {
    title: "通知渠道", desc: "配置 Bark、钉钉或 Telegram，及时接收任务提醒。"
  },
  settings: {
    title: "设置", desc: "管理外观、下载、AI 文案与采集运行配置。"
  },
};
const SINGLE_PF_ONLY_TABS = ["monitors", "collections", "comments", "danmaku", "tiktok-tools", "youtube-tools", "autocomment"];
function updatePageContext(name = CURRENT_TAB) {
  const meta = PAGE_META[name] || PAGE_META.overview;
  const showGlobalLabel = GLOBAL_MODE && !SINGLE_PF_ONLY_TABS.includes(name);
  const pfName = PF_NAME[PLATFORM] || "当前平台";
  let effectiveTitle = meta.title;
  let effectiveDesc = meta.desc;
  if (GLOBAL_MODE) {
    if (name === "publish") {
      effectiveTitle = "矩阵群发与排期";
      effectiveDesc = "一次上传素材与主文案，按跨平台矩阵组一键错峰群发，并统一追踪全平台发布进度。";
    }
  } else {
    if (name === "overview") {
      effectiveDesc = `查看 ${pfName} 账号健康态势、高赞内容快览与今日发布排期。`;
    } else if (name === "media-hub") {
      effectiveDesc = `统一画廊预览 ${pfName} 主页作品监控、关键词采集、自有作品与本地下载素材，支持右侧分栏快览。`;
    } else if (name === "remix-studio") {
      effectiveDesc = `按照 ${pfName} 画幅与安全区标准，一键完成视频二创、动态字幕烧录、AI 配音重制并直通群发。`;
    } else if (name === "accounts") {
      effectiveDesc = `管理 ${pfName} 账号登录态、分组归类、独立代理与浏览器指纹环境。`;
    } else if (name === "hub") {
      effectiveTitle = "数据与私信";
      effectiveDesc = `对比 ${pfName} 各账号涨粉、播放、0播异常与聚合私信，或下钻单账号明细。`;
    } else if (name === "publish") {
      effectiveDesc = `支持 ${pfName} 单账号精细发布或同平台多账号错峰群发。`;
    }
  }
  if ($("page-title")) $("page-title").textContent = effectiveTitle;
  if ($("page-desc")) $("page-desc").textContent = effectiveDesc;
  if ($("page-platform")) $("page-platform").textContent = showGlobalLabel ? "全平台矩阵" : pfName;
  if ($("page-kicker")) $("page-kicker").textContent = showGlobalLabel ? "跨 11 大平台全局视角" : (pfIsChannels(PLATFORM) ? "本账号工作台" : "单平台精细工作台");
  document.title = `${effectiveTitle} · ${showGlobalLabel ? "全平台" : (PF_NAME[PLATFORM] || "")} | CreatorHub`;
  globalThis.CreatorHubWorkbench?.navigate?.();
}
// 是否支持「发布」面板
function pfHasPublish(pf) { return ["xhs", "rednote", "kuaishou", "douyin", "shipinhao", "tiktok", "bilibili", "instagram", "twitter", "facebook", "youtube"].includes(pf); }
// 视频号只有「本账号」数据(助手接口本账号),不支持监控他人作品/评论
function pfIsChannels(pf) { return pf === "shipinhao"; }
function switchPlatform(pf) {
  const wantGlobal = pf === "all";
  if (!wantGlobal && !["douyin", "xhs", "rednote", "kuaishou", "shipinhao", "tiktok", "bilibili", "instagram", "twitter", "facebook", "youtube"].includes(pf)) pf = "douyin";
  if (!wantGlobal) globalThis.CreatorHubWorkbench?.platformChanging?.(pf);
  GLOBAL_MODE = wantGlobal;
  if (!wantGlobal) PLATFORM = pf;
  VIEW_REQUESTS.clear();
  CONTENT_PAGE = COMMENT_PAGE = 1;
  COLLECTION_JOBS = []; selCollection.clear(); closeCollectionResults(); renderCollectionJobs(); if ($("tb-col")) $("tb-col").textContent = "0";
  selContent.clear(); selComment.clear();
  monSelClear(); watchSelClear(); danmakuWatchSelClear();
  CONTENT_SRC = CONTENT_GROUP = CONTENT_TAG = "";
  CONTENT_SOURCE_CACHE.clear();
  ["content-captured-from", "content-captured-to"].forEach(id => { if ($(id)) $(id).value = ""; });
  for (const kind of ["comment", "danmaku"]) {
    WATCH_RECORD_STATE[kind].cache.clear();
    [kind + "-captured-from", kind + "-captured-to"].forEach(id => { if ($(id)) $(id).value = ""; });
  }
  COMMENT_SRC = COMMENT_GROUP = COMMENT_TAG = "";
  DANMAKU_SRC = "";
  DANMAKU_PAGE = 1;
  if (OPEN_META_COMBO) OPEN_META_COMBO.close();
  ["t-group", "t-tags", "w-group", "w-tags", "d-w-group", "d-w-tags"].forEach(id => setMetaValue(id, ""));
  ["mon-search", "watch-search", "danmaku-query", "danmaku-time-start", "danmaku-time-end"].forEach(id => { if ($(id)) $(id).value = ""; });
  ["mon-group", "mon-tag", "content-group", "content-tag", "content-src",
    "watch-group", "watch-tag", "comment-group", "comment-tag", "comment-src",
    "danmaku-watch-group", "danmaku-watch-tag", "danmaku-src"].forEach(id => {
    const select = $(id);
    if (select) { select.value = ""; if (select._csSync) select._csSync(); }
  });
  try {
    localStorage.setItem("dym-global", wantGlobal ? "1" : "0");
    if (!wantGlobal) localStorage.setItem("dym-pf", pf);
  } catch (e) {}
  if ($("queue-platform")) {
    $("queue-platform").value = wantGlobal ? "all" : PLATFORM;
    $("queue-platform")._csSync?.();
  }
  if (typeof selShareHistory !== "undefined") selShareHistory.clear();
  applyPlatformUI();
  ["t-interval", "w-interval", "d-w-interval"].forEach(id => $(id)?._monitorIntervalSync?.());
  // 切换后立刻刷新对应数据
  refreshAccounts(); refreshMonitors(); refreshContents(); refreshWatches(); refreshComments(); refreshDanmakuWatches(); refreshDanmaku(); refreshCollections();
  updateTaskQueuePlatformLabel();
  if (CURRENT_TAB === "queue") refreshTaskQueue(true); else refreshTaskQueueBadge();
  if (CURRENT_TAB === "share-download" && typeof renderShareHistoryRows === "function") renderShareHistoryRows(true);
  if (CURRENT_TAB === "risk-control") refreshRiskCenter(true, false);
  resetAcReviewDefaultForPlatform(PLATFORM);
  populateAcAccount(); onAcMode(); refreshCommentRules(); refreshCommentTasks();
  if (pfHasPublish(PLATFORM)) refreshPublish();
  if (CURRENT_TAB === "overview") loop();
}
function applyPlatformUI() {
  document.body.classList.toggle("pf-all", GLOBAL_MODE);
  document.body.classList.toggle("pf-douyin", !GLOBAL_MODE && PLATFORM === "douyin");
  document.body.classList.toggle("pf-xhs", !GLOBAL_MODE && PLATFORM === "xhs");
  document.body.classList.toggle("pf-kuaishou", !GLOBAL_MODE && PLATFORM === "kuaishou");
  document.body.classList.toggle("pf-shipinhao", !GLOBAL_MODE && PLATFORM === "shipinhao");
  document.body.classList.toggle("pf-tiktok", !GLOBAL_MODE && PLATFORM === "tiktok");
  document.body.classList.toggle("pf-bilibili", !GLOBAL_MODE && PLATFORM === "bilibili");
  document.body.classList.toggle("pf-rednote", !GLOBAL_MODE && PLATFORM === "rednote");
  document.body.classList.toggle("pf-instagram", !GLOBAL_MODE && PLATFORM === "instagram");
  document.body.classList.toggle("pf-twitter", !GLOBAL_MODE && PLATFORM === "twitter");
  document.body.classList.toggle("pf-facebook", !GLOBAL_MODE && PLATFORM === "facebook");
  document.body.classList.toggle("pf-youtube", !GLOBAL_MODE && PLATFORM === "youtube");
  // 视频号:只有本账号数据,隐藏「监控他人作品/评论」相关入口(.notsh-only)
  document.body.classList.toggle("pf-channels", !GLOBAL_MODE && pfIsChannels(PLATFORM));
  if (!["douyin", "bilibili"].includes(PLATFORM) && CURRENT_TAB === "danmaku") switchTab("overview");
  document.querySelectorAll(".pswitch button").forEach(b => {
    const active = GLOBAL_MODE ? b.dataset.pf === "all" : b.dataset.pf === PLATFORM;
    b.classList.toggle("active", active);
    b.setAttribute("aria-selected", active ? "true" : "false");
    b.tabIndex = active ? 0 : -1;
    if (active) {
      try {
        b.scrollIntoView({ behavior: "smooth", block: "nearest", inline: "nearest" });
      } catch (_) {}
    }
  });
  if (typeof window._syncPlatformStripOverflow === "function") {
    requestAnimationFrame(window._syncPlatformStripOverflow);
  }
  document.querySelectorAll(".dy-only").forEach(e => e.classList.toggle("hidden", PLATFORM !== "douyin"));
  document.querySelectorAll(".xhs-only").forEach(e => e.classList.toggle("hidden", PLATFORM !== "xhs"));
  document.querySelectorAll(".ks-only").forEach(e => e.classList.toggle("hidden", PLATFORM !== "kuaishou"));
  document.querySelectorAll(".sh-only").forEach(e => e.classList.toggle("hidden", PLATFORM !== "shipinhao"));
  document.querySelectorAll(".tk-only").forEach(e => e.classList.toggle("hidden", PLATFORM !== "tiktok"));
  document.querySelectorAll(".tk-hide").forEach(e => e.classList.toggle("hidden", PLATFORM === "tiktok"));
  document.querySelectorAll(".bili-only").forEach(e => e.classList.toggle("hidden", PLATFORM !== "bilibili"));
  document.querySelectorAll(".bili-hide").forEach(e => e.classList.toggle("hidden", PLATFORM === "bilibili"));
  document.querySelectorAll(".rn-only").forEach(e => e.classList.toggle("hidden", PLATFORM !== "rednote"));
  document.querySelectorAll(".rn-hide").forEach(e => e.classList.toggle("hidden", PLATFORM === "rednote"));
  document.querySelectorAll(".xhs-rn-only").forEach(e => e.classList.toggle("hidden", !["xhs", "rednote"].includes(PLATFORM)));
  document.querySelectorAll(".ig-only").forEach(e => e.classList.toggle("hidden", PLATFORM !== "instagram"));
  document.querySelectorAll(".ig-hide").forEach(e => e.classList.toggle("hidden", PLATFORM === "instagram"));
  document.querySelectorAll(".tw-only").forEach(e => e.classList.toggle("hidden", PLATFORM !== "twitter"));
  document.querySelectorAll(".tw-hide").forEach(e => e.classList.toggle("hidden", PLATFORM === "twitter"));
  document.querySelectorAll(".fb-only").forEach(e => e.classList.toggle("hidden", PLATFORM !== "facebook"));
  document.querySelectorAll(".fb-hide").forEach(e => e.classList.toggle("hidden", PLATFORM === "facebook"));
  document.querySelectorAll(".yt-only").forEach(e => e.classList.toggle("hidden", PLATFORM !== "youtube"));
  document.querySelectorAll(".yt-hide").forEach(e => e.classList.toggle("hidden", PLATFORM === "youtube"));
  document.querySelectorAll(".danmaku-only").forEach(e => e.classList.toggle("hidden", !["douyin", "bilibili"].includes(PLATFORM)));
  document.querySelectorAll(".notsh-only").forEach(e => {
    const allowOnChannels = pfIsChannels(PLATFORM) && (
      e.dataset?.tab === "monitors"
      || e.dataset?.tab === "comments"
      || (e.classList.contains("quick-action") && (e.getAttribute("onclick") || "").includes("'monitors'"))
    );
    const hideByPlatform = (e.classList.contains("tk-hide") && PLATFORM === "tiktok") || (e.classList.contains("bili-hide") && PLATFORM === "bilibili") || (e.classList.contains("rn-hide") && PLATFORM === "rednote") || (e.classList.contains("yt-hide") && PLATFORM === "youtube");
    e.classList.toggle("hidden", hideByPlatform || (pfIsChannels(PLATFORM) && !allowOnChannels));
  });
  document.querySelectorAll(".collect-only").forEach(e => e.classList.toggle(
    "hidden", !["douyin", "xhs", "rednote", "kuaishou", "shipinhao", "tiktok", "bilibili", "instagram", "twitter", "facebook", "youtube"].includes(PLATFORM)));
  // 全平台模式下隐藏所有单平台专属采集/监控/互动入口与分组标题
  if (GLOBAL_MODE) {
    document.querySelectorAll(".single-pf-only").forEach(e => e.classList.add("hidden"));
  } else {
    document.querySelectorAll("#nav-sep-collect").forEach(e => e.classList.remove("hidden"));
  }
  if ($("nav-publish-label")) $("nav-publish-label").textContent = GLOBAL_MODE ? "矩阵群发" : "内容发布";
  if ($("nav-hub-label")) $("nav-hub-label").textContent = GLOBAL_MODE ? "矩阵数据与私信" : "数据与私信";
  document.querySelectorAll(".meta-scope").forEach(e => {
    e.textContent = (PF_NAME[PLATFORM] || "当前平台") + "内独立";
  });
  // 发布面板入口
  document.querySelectorAll(".pub-only").forEach(e => e.classList.toggle("hidden", !GLOBAL_MODE && !pfHasPublish(PLATFORM)));
  // 发布面板文案随平台切换
  const ks = PLATFORM === "kuaishou", dy = PLATFORM === "douyin", sph = PLATFORM === "shipinhao", tk = PLATFORM === "tiktok", bili = PLATFORM === "bilibili", rn = PLATFORM === "rednote", ig = PLATFORM === "instagram", tw = PLATFORM === "twitter", fb = PLATFORM === "facebook", yt = PLATFORM === "youtube";
  const pubType = $("pub-type");
  if (pubType) {
    const before = pubType.value;
    if (tk || yt) pubType.innerHTML = '<option value="video">视频</option>';
    else if (![...pubType.options].some(o => o.value === "images")) {
      pubType.innerHTML = '<option value="images">图文（图集）</option><option value="video">视频</option>';
      pubType.value = before === "video" ? "video" : "images";
    }
    if (tk || yt) pubType.value = "video";
    if (pubType.value !== before) onPubType();
  }
  const pubSub = $("pub-head-sub");
  if (pubSub) pubSub.textContent = dy ? "上传图集 / 视频到抖音创作平台"
    : ks ? "上传图集 / 视频到快手创作平台"
    : sph ? "上传图集 / 视频到视频号助手（支持合集、剧集/小程序/公众号链接挂载与草稿箱）"
    : tk ? "上传视频到 TikTok Studio"
    : bili ? "上传图文动态 / 视频稿件到哔哩哔哩创作中心"
    : ig ? "上传单图 / 轮播 / Reels / Story 到 Instagram"
    : tw ? "发布纯文本 / 图集（最多 4 图） / 视频推文到 X (Twitter)"
    : fb ? "发布纯文本 / 图集（最多 20 图） / 视频到 Facebook 个人主页、公共主页、群组或 Story"
    : yt ? "通过 YouTube Studio 上传常规视频或 Shorts（支持品牌频道切换、标签/播单/缩略图与首评）"
    : rn ? "上传图集 / 视频到海外小红书 creator.rednote.com"
    : "上传图集 / 视频到小红书创作平台";
  if ($("pub-head-lead")) $("pub-head-lead").textContent = tw ? "发布推文" : fb ? "发布帖子" : yt ? "上传视频" : (ks || dy || sph || tk || bili || ig) ? "发布作品" : "发布笔记";
  const titleCap = fb ? 5000 : tw ? ($("pub-tw-long")?.value === "1" ? 4000 : 280) : ig ? 2200 : yt ? 100 : bili ? 80 : rn ? 40 : dy ? 30 : sph ? 16 : 20;
  if ($("pub-title-label-text")) $("pub-title-label-text").textContent = fb ? `首行标题（可选，正文与话题合并 ≤${titleCap} 字）` : tw ? `推文首行标题（可选，合并总重 ≤${titleCap}）` : yt ? `视频标题（必填，≤${titleCap} 字符）` : rn ? "标题(≤20 汉字 / 40 英文字符)" : `标题(≤${titleCap} 字)`;
  if ($("pub-title")) {
    $("pub-title").maxLength = titleCap;
    $("pub-title").placeholder = fb ? "帖子首行标题（可选，正文与话题会自动合并，可纯文本发布）" : tw ? "推文首行（可选，直接填正文也可；URL 固定计 23 权重）" : yt ? "填写 YouTube 视频标题（最多 100 字符，Shorts 形态会自动追加 #Shorts）" : ig ? "Caption 首行标题（可选，正文与话题自动合并）" : bili ? "填写视频稿件标题（图文动态可选）" : tk ? "视频说明的首行标题" : (ks || dy || sph) ? "给作品起个标题" : "给笔记起个标题";
  }
  if ($("pub-dy-opts")) $("pub-dy-opts").classList.toggle("hidden", !["douyin", "xhs", "rednote", "kuaishou"].includes(PLATFORM));
  if (bili) { onBiliCopyrightChange(); if ($("pub-acc")?.value) loadBiliPartitions($("pub-acc").value); }
  const pubHintText = dy
    ? "发布通过自动化抖音创作平台完成。首次登录或触发验证时，请在弹出窗口中完成短信验证或扫码；视频上传后还需等待转码。注意：定时发布可能因本人验证而暂停，建议发布时在场。"
    : ks
    ? "发布通过自动化快手创作平台完成。若遇验证码或需要补充封面，请在弹出窗口中手动处理；定时任务由后台引擎按计划执行。"
    : sph
    ? "发布通过自动化视频号助手完成。视频需等待转码，发布前可能要求补充封面、实名或人脸验证，请在弹出窗口中处理。注意：平台页面改版后可能需要重新适配。"
    : tk
    ? "发布通过账号独立的可见 TikTok Studio 页面完成，目前支持单视频、话题、可见范围、评论、Duet 与 Stitch。提交只点击一次；若显示“结果待确认”，请先到 TikTok Studio 核对，系统不会自动重发。"
    : bili
    ? "视频稿件通过哔哩哔哩创作中心完成上传，并按所选分区、自制/转载、创作者声明及弹幕/评论权限提交；图文通过动态页发布。提交只执行一次；若显示“结果待确认”，请先到创作中心核对，系统不会自动重发。"
    : ig
    ? "支持单图、混合多图轮播（最多 10 项）、Reels 短视频与 Story 快拍。默认优先走两阶段 rupload + configure 直连协议，并在普通兼容失败时回退独立浏览器 Create 弹窗；若显示“结果待确认”，请先到 Instagram 主页核对。"
    : tw
    ? "支持纯文本推文、最多 4 张图片或单个视频/GIF，可配置回复权限与首评自回复串推。通过独立可见浏览器窗口完成上传并拦截 CreateTweet 响应确认，提交只执行一次；若显示“结果待确认”，请先到 x.com 主页核对。"
    : fb
    ? "支持纯文本、最多 20 张图片或单个视频，可发布到个人动态、公共主页（自动通过 i_user 切换身份并在完成后恢复）、Facebook 群组或 Story，支持可见范围与发布后自动首评。提交只执行一次；若显示“结果待确认”，请先到 facebook.com 主页核对。"
    : yt
    ? "通过账号独立的可见浏览器窗口在 YouTube Studio 上传单个视频或 Shorts，支持切换品牌频道、设置标题/简介/Tags/播放列表/缩略图/儿童向声明/公开·不公开·私享·即时首映及发布后自动追加首评。提交只执行一次；若显示“结果待确认”，请先到 studio.youtube.com 核对。"
    : rn
    ? "发布通过海外小红书 creator.rednote.com 独立可见浏览器窗口完成（拦截 webapi.rednote.com/web_api/sns/v2/note 确认），不混用国内小红书会话。提交只点击一次；若显示“结果待确认”，请先到平台核对。"
    : "发布通过账号独立的可见 Chrome 页面完成。提交只点击一次；若显示“结果待确认”，请先到小红书核对，系统不会自动重发。";
  const pubHint = $("pub-hint");
  if (pubHint) {
    const copy = pubHint.querySelector("span");
    if (copy) copy.textContent = pubHintText;
    else pubHint.textContent = pubHintText;
  }
  if (typeof updatePubCoverHelp === "function") updatePubCoverHelp();
  if (typeof onPubActionChange === "function") onPubActionChange();
  if (typeof syncPublishPlatformFields === "function") syncPublishPlatformFields();
  // 评论监控「类型」下拉随平台改写文案
  const wk = $("w-kind");
  if (wk) {
    const cur = wk.value;
    const isNotePf = PLATFORM === "xhs" || PLATFORM === "rednote";
    const isTweetPf = PLATFORM === "twitter";
    const isPostPf = PLATFORM === "instagram" || PLATFORM === "facebook";
    const isYtPf = PLATFORM === "youtube";
    const videoText = isNotePf ? "单条笔记" : isTweetPf ? "单条推文" : isPostPf ? "单条帖子" : "单条视频";
    const userText = isNotePf ? "创作者近期笔记" : isTweetPf ? "账号近期推文" : isPostPf ? "主页近期帖子" : isYtPf ? "频道近期视频" : "账号近期作品";
    wk.innerHTML = `<option value="auto">自动识别（粘贴链接自动联动）</option><option value="video">${videoText}</option><option value="user">${userText}</option>`;
    if ([...wk.options].some(o => o.value === cur)) wk.value = cur;
    wk._csSync?.();
  }
  const wl = $("w-url-label");
  if (wl) wl.textContent = (PLATFORM === "xhs" || PLATFORM === "rednote")
    ? "笔记 / 创作者主页 / 完整分享文案 / ID"
    : PLATFORM === "kuaishou" ? "作品 / 创作者主页 / 完整分享文案 / ID"
    : PLATFORM === "shipinhao" ? "分享链接 / 作品 objectId / 创作者 v2_...@finder"
    : PLATFORM === "bilibili" ? "视频 BV/av / 图文动态 / 空间主页 / 完整分享文案"
    : PLATFORM === "instagram" ? "帖子 /p/ / Reels /reel/ / 创作者 @username / 主页链接"
    : PLATFORM === "twitter" ? "推文 /status/ / 创作者 @username / x.com 主页链接"
    : PLATFORM === "facebook" ? "帖子 / Reel / Watch 链接或个人/公共主页/群组链接"
    : PLATFORM === "youtube" ? "视频 watch / Shorts / youtu.be 或频道 /@handle 链接"
    : "视频 / 账号主页 / 完整分享文案 / ID";
  if ($("w-url")) $("w-url").placeholder = PLATFORM === "xhs"
    ? "直接粘贴整段小红书分享文案，将自动提取笔记或主页链接"
    : PLATFORM === "kuaishou" ? "直接粘贴整段快手分享文案，将自动提取作品或主页链接"
    : PLATFORM === "shipinhao" ? "粘贴 weixin.qq.com/sph/... 分享链、视频号作品链接、objectId 或 v2_...@finder"
    : PLATFORM === "tiktok" ? "直接粘贴整段 TikTok 分享文案，将自动提取视频或主页链接"
    : PLATFORM === "rednote" ? "粘贴 www.rednote.com/zh/discovery/item/... 笔记链接、user/profile/... 主页链接或 24 位 ID"
    : PLATFORM === "bilibili" ? "直接粘贴整段哔哩哔哩分享文案、BV/av 号、opus 动态链接或 space 主页"
    : PLATFORM === "instagram" ? "粘贴 instagram.com/p/...、/reel/...、创作者主页链接或 @username"
    : PLATFORM === "twitter" ? "粘贴 x.com/.../status/...、创作者主页链接或 @username"
    : PLATFORM === "facebook" ? "粘贴 facebook.com 帖子/Reel/Watch 链接、fb.watch 短链、公共主页或群组链接"
    : PLATFORM === "youtube" ? "粘贴 youtube.com/watch?v=...、youtu.be/...、/shorts/... 或频道 /@handle 链接"
    : "直接粘贴整段抖音分享文案，将自动提取视频或主页链接";
  if (typeof applyWatchForm === "function") applyWatchForm(true);
  else resetWatchTargetState();
  const ckl = $("ck-label");
  if (ckl) ckl.textContent = PLATFORM === "xhs"
    ? "完整 Cookie(含 a1;发布需创作者会话)"
    : PLATFORM === "kuaishou" ? "完整 Cookie(含 userId 与 web_st)"
    : PLATFORM === "rednote" ? "完整 rednote.com Cookie(含 web_session / a1;禁混用 xiaohongshu.com)"
    : PLATFORM === "bilibili" ? "完整 Cookie(含 SESSDATA 与 bili_jct)"
    : PLATFORM === "instagram" ? "完整 Cookie(含 sessionid、ds_user_id 与 csrftoken)"
    : PLATFORM === "twitter" ? "Token (auth_token) / 多字段凭证 / 完整 Cookie"
    : PLATFORM === "facebook" ? "完整 Facebook Cookie(必须含 c_user 与 xs)"
    : PLATFORM === "youtube" ? "完整 YouTube Cookie(含 SAPISID / SID 等登录项)"
    : "完整 Cookie(含 sessionid)";
  if ($("ck-val")) $("ck-val").placeholder = PLATFORM === "xhs"
    ? "从 creator.xiaohongshu.com 登录后复制完整 Cookie"
    : PLATFORM === "kuaishou" ? "从 www.kuaishou.com 登录后复制完整 Cookie"
    : PLATFORM === "rednote" ? "从 www.rednote.com 或 creator.rednote.com 登录后复制完整 Cookie"
    : PLATFORM === "bilibili" ? "从 www.bilibili.com 或 member.bilibili.com 登录后复制完整 Cookie"
    : PLATFORM === "instagram" ? "从 www.instagram.com 登录后复制完整 Cookie(含 sessionid)"
    : PLATFORM === "twitter" ? "可直接粘贴 40 位 auth_token、账号----密码----Token 文本、JSON 数组或 x.com 完整 Cookie"
    : PLATFORM === "facebook" ? "从 www.facebook.com 登录后复制完整 Cookie（含 c_user 与 xs）或粘贴 JSON Cookie 数组"
    : PLATFORM === "youtube" ? "从 www.youtube.com 复制完整 Cookie（含 SAPISID 与 SID）、Netscape Cookie 文本或 JSON 数组"
    : "从浏览器开发者工具复制完整 Cookie";
  applyMonitorForm();
  applyCollectionForm();
  if (["douyin", "bilibili"].includes(PLATFORM)) applyDanmakuForm(true);
  // 全平台视角下不展示单平台专属面板：若当前停留在单平台页，自动回到指挥概览
  if (GLOBAL_MODE && SINGLE_PF_ONLY_TABS.includes(CURRENT_TAB)) {
    switchTab("overview");
    return;
  }
  // 视频号不支持自动评论规则:若正停在自动评论面板,切回本账号管理
  if (!GLOBAL_MODE && pfIsChannels(PLATFORM)) {
    const cur = (document.querySelector('.navitem.active') || {}).dataset;
    if (cur && cur.tab === "autocomment") switchTab("hub");
    // 视频号本账号只有「我的作品 / 数据」;若停在关注/粉丝/私信子页,切回我的作品
    if (["following", "fans", "dm"].includes(HUB_TAB)) switchHubTab("myworks");
  }
  if (!GLOBAL_MODE && PLATFORM === "tiktok" && CURRENT_TAB === "autocomment") switchTab("hub");
  if (!GLOBAL_MODE && PLATFORM !== "tiktok" && CURRENT_TAB === "tiktok-tools") switchTab("accounts");
  if (!GLOBAL_MODE && PLATFORM !== "youtube" && CURRENT_TAB === "youtube-tools") switchTab("accounts");
  if (!GLOBAL_MODE && PLATFORM === "tiktok" && ["following", "fans", "dm"].includes(HUB_TAB)) switchHubTab("myworks");
  if (!GLOBAL_MODE && PLATFORM === "rednote" && CURRENT_TAB === "autocomment") switchTab("hub");
  if (!GLOBAL_MODE && PLATFORM === "rednote" && ["following", "fans", "dm"].includes(HUB_TAB)) switchHubTab("myworks");
  if (!GLOBAL_MODE && PLATFORM === "youtube" && ["fans", "dm"].includes(HUB_TAB)) switchHubTab("myworks");
  if (!GLOBAL_MODE && !["douyin", "xhs", "rednote", "kuaishou", "shipinhao", "tiktok", "bilibili", "instagram", "twitter", "facebook", "youtube"].includes(PLATFORM) && CURRENT_TAB === "collections") switchTab("overview");
  // 不支持发布的平台:若正停在该面板则回到总览(当前十一平台均支持,兜底保留)
  if (!GLOBAL_MODE && !pfHasPublish(PLATFORM)) {
    const pub = document.querySelector('[data-panel="publish"]');
    if (pub && pub.style.display !== "none") switchTab("overview");
  }
  csSyncAll();   // 平台切换可能改了下拉选项/值,同步自定义下拉显示
  if (typeof syncShareHistoryPlatformControl === "function") syncShareHistoryPlatformControl();
  if (typeof updateTaskQueuePlatformLabel === "function") updateTaskQueuePlatformLabel();
  requestAnimationFrame(() => window.dispatchEvent(new Event("creatorhub:layout")));
  updatePageContext();
}
const SMART_TARGET_PARSE_SEQ = Object.create(null);

function smartTargetPlatformName(platform = PLATFORM) {
  return PF_NAME[platform] || (platform === "wechat" ? "微信/视频号" : platform === "generic" ? "其他站点" : String(platform || "当前平台"));
}

function setSmartTargetFeedback(feedbackId, message, state = "") {
  const feedback = $(feedbackId);
  if (!feedback) return;
  feedback.textContent = message;
  feedback.className = `smart-target-feedback${state ? ` ${state}` : ""}`;
}

function resetSmartTargetState(inputId, feedbackId, message) {
  const input = $(inputId);
  if (input) input.removeAttribute("aria-invalid");
  SMART_TARGET_PARSE_SEQ[inputId] = (SMART_TARGET_PARSE_SEQ[inputId] || 0) + 1;
  setSmartTargetFeedback(feedbackId, message);
}

function isChannelsWorkUrl(value) {
  const text = String(value || "").trim();
  return /(?:^https?:\/\/)?(?:www\.)?weixin\.qq\.com\/sph\//i.test(text)
    || /(?:^https?:\/\/)?channels\.weixin\.qq\.com\/(?:finder-preview\/pages\/(?:sph|feed)|web\/pages\/feed)/i.test(text)
    || /^\d{16,20}$/.test(text);
}

function isChannelsCreatorId(value) {
  const text = String(value || "").trim();
  return /^v2_[0-9a-f]{16,}(?:@finder)?$/i.test(text) || /^sph[0-9a-z_]{5,}$/i.test(text);
}

async function copyTextValue(value, okMsg = "已复制", errMsg = "复制失败，请手动复制") {
  const text = String(value || "").trim();
  if (!text) return false;
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      await navigator.clipboard.writeText(text);
      toast(okMsg, "ok", 1800);
      return true;
    }
  } catch (e) {}
  try {
    const field = document.createElement("textarea");
    field.value = text;
    field.style.position = "fixed";
    field.style.opacity = "0";
    document.body.appendChild(field);
    field.select();
    const copied = document.execCommand("copy");
    field.remove();
    toast(copied ? okMsg : errMsg, copied ? "ok" : "err", copied ? 1800 : 2800);
    return copied;
  } catch (e) {
    toast(errMsg, "err");
    return false;
  }
}

const QUALITY_PLATFORMS = ["douyin", "kuaishou", "tiktok", "shipinhao", "bilibili", "youtube"];

async function normalizePlatformShareTarget({
  inputId, feedbackId, platform, button = null, quiet = false, toastErrors = false,
  resolveChannelsCreator = false, mode = "generic", accountSelectId = "",
}) {
  const showErrorToast = !quiet || toastErrors;
  const input = $(inputId);
  if (!input) return null;
  const raw = input.value.trim();
  if (!raw) return raw;

  const seq = (SMART_TARGET_PARSE_SEQ[inputId] || 0) + 1;
  SMART_TARGET_PARSE_SEQ[inputId] = seq;
  const old = button && button.innerHTML;
  if (button) {
    button.disabled = true;
    button.innerHTML = `<span class="spin"></span><span>识别中</span>`;
  }
  input.removeAttribute("aria-invalid");
  setSmartTargetFeedback(feedbackId, "正在识别链接与对象类型…", "parsing");
  try {
    const accountId = accountSelectId && $(accountSelectId)?.value ? Number($(accountSelectId).value) : null;
    const result = await api("/api/targets/detect", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        raw_input: raw,
        platform,
        account_id: accountId || null,
        expand_short_links: true,
      }),
    });
    if (seq !== SMART_TARGET_PARSE_SEQ[inputId]) return input.value.trim();
    if (result.mismatch) {
      const message = result.error || `识别到其他平台链接，与当前${smartTargetPlatformName(platform)}页面不匹配`;
      input.setAttribute("aria-invalid", "true");
      setSmartTargetFeedback(feedbackId, message, "error");
      if (showErrorToast) toast(message, "err");
      return null;
    }
    const links = Array.isArray(result.links) ? result.links : [];
    const candidate = String(result.cleaned || raw).trim() || raw;
    const changed = candidate !== raw;
    if (changed) input.value = candidate;
    const detectedKind = String(result.target_kind || "unknown");
    const kindLabel = String(result.kind_label || "");
    const canExtractCreator = Boolean(result.can_extract_creator);
    const pfLabel = result.platform_name || smartTargetPlatformName(platform);

    // 1) 视频号单条作品在「主页作品监控」或「账号评论监控」里自动反查创作者
    if (platform === "shipinhao" && resolveChannelsCreator && (isChannelsWorkUrl(candidate) || detectedKind === "video")) {
      if (quiet) {
        setSmartTargetFeedback(
          feedbackId,
          "已识别视频号作品链接，点击「识别」或提交后将自动反查作者 v2_...@finder ✓",
          "success",
        );
        return candidate;
      }
      setSmartTargetFeedback(feedbackId, "正在从视频号作品反查创作者 finderUsername…", "parsing");
      try {
        const resolved = await api("/api/channels/resolve-creator", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ target: candidate }),
        });
        if (seq !== SMART_TARGET_PARSE_SEQ[inputId]) return input.value.trim();
        const username = String(resolved?.username || "").trim();
        const nickname = String(resolved?.nickname || "").trim();
        if (username) {
          input.value = username;
          const label = nickname ? `${nickname} (${username})` : username;
          setSmartTargetFeedback(feedbackId, `已反查到创作者：${label} ✓`, "success");
          toast(`已反查到创作者：${label}`, "ok", 2400);
          return username;
        }
      } catch (resolveErr) {
        if (seq !== SMART_TARGET_PARSE_SEQ[inputId]) return input.value.trim();
        input.setAttribute("aria-invalid", "true");
        setSmartTargetFeedback(feedbackId, resolveErr.message, "error");
        toast(resolveErr.message, "err");
        return null;
      }
    }

    // 2) 主页作品监控联动：误贴单条作品链接给出明确提醒与引导
    if (mode === "monitor") {
      if (detectedKind === "video" && !canExtractCreator) {
        const msg = `检测到${pfLabel}${kindLabel || "单条作品"}链接，不是创作者主页；主页作品监控请粘贴创作者主页链接（单条作品下载请用「链接下载」，单条评论请用「评论监控」）`;
        input.setAttribute("aria-invalid", "true");
        setSmartTargetFeedback(feedbackId, msg, "error");
        if (showErrorToast) toast(msg, "err", 5500);
        return null;
      }
      if (detectedKind === "video" && canExtractCreator) {
        setSmartTargetFeedback(
          feedbackId,
          `已识别${pfLabel}${kindLabel || "作品"}链接，提交后将自动提取创作者主页并监控 ✓`,
          "success",
        );
        return candidate;
      }
      if (detectedKind === "user") {
        setSmartTargetFeedback(
          feedbackId,
          `${changed ? "已清洗文案并" : ""}识别为${pfLabel}${kindLabel || "创作者主页"} ✓`,
          "success",
        );
        return candidate;
      }
      if (!links.length) {
        if (platform === "shipinhao" && isChannelsCreatorId(raw)) {
          setSmartTargetFeedback(feedbackId, "视频号创作者标识已识别 ✓", "success");
          return raw;
        }
        setSmartTargetFeedback(feedbackId, "未发现链接，将按创作者 ID 或主页标识直接解析");
        if (!quiet) toast("未发现链接；也可以直接填写创作者 ID 或 @用户名", "info");
        return raw;
      }
    }

    // 3) 评论监控联动：按识别出的单条作品/创作者主页自动切换「监控对象类型」并联动相关表单项
    if (mode === "watch") {
      const wk = $("w-kind");
      if (wk && (detectedKind === "video" || detectedKind === "user")) {
        const prevKind = wk.value;
        wk.value = detectedKind;
        wk._csSync?.();
        if (typeof applyWatchForm === "function") applyWatchForm(false);
        const optText = wk.selectedOptions?.[0]?.textContent || (detectedKind === "video" ? "单条作品" : "账号近期作品");
        const switchedHint = prevKind !== detectedKind ? `，已自动切换监控对象为「${optText}」` : `（${optText}）`;
        setSmartTargetFeedback(
          feedbackId,
          `已识别为${pfLabel}${kindLabel || (detectedKind === "video" ? "单条作品" : "创作者主页")}${switchedHint} ✓`,
          "success",
        );
        return candidate;
      }
      if (!links.length) {
        setSmartTargetFeedback(feedbackId, "未发现链接，将按作品或用户 ID 自动解析");
        if (!quiet) toast("没有发现链接；也可以直接填写作品或用户 ID", "info");
        return raw;
      }
    }

    // 4) 弹幕监控联动：按识别出的视频/账号自动切换「监控对象」，并拦截 B 站图文动态
    if (mode === "danmaku") {
      if (result.is_bili_opus) {
        const msg = "检测到哔哩哔哩图文动态链接；弹幕监控仅支持 BV 视频或 UP 主空间主页";
        input.setAttribute("aria-invalid", "true");
        setSmartTargetFeedback(feedbackId, msg, "error");
        if (showErrorToast) toast(msg, "err", 4500);
        return null;
      }
      const dk = $("d-w-kind");
      if (dk && (detectedKind === "video" || detectedKind === "user")) {
        const prevKind = dk.value;
        dk.value = detectedKind;
        dk._csSync?.();
        if (typeof applyDanmakuForm === "function") applyDanmakuForm(false);
        const optText = dk.selectedOptions?.[0]?.textContent || (detectedKind === "video" ? "单条视频" : "账号近期作品");
        const switchedHint = prevKind !== detectedKind ? `，已自动切换监控对象为「${optText}」` : `（${optText}）`;
        setSmartTargetFeedback(
          feedbackId,
          `已识别为${pfLabel}${kindLabel || (detectedKind === "video" ? "单条视频" : "创作者主页")}${switchedHint} ✓`,
          "success",
        );
        return candidate;
      }
      if (!links.length) {
        setSmartTargetFeedback(feedbackId, "未发现链接，将按视频 BV/ID 或账号 UID 自动解析");
        if (!quiet) toast("没有发现链接；也可以直接填写 BV 号、视频 ID 或账号 UID", "info");
        return raw;
      }
    }

    setSmartTargetFeedback(
      feedbackId,
      changed
        ? `已去除无关文案，提取出${pfLabel}链接 ✓`
        : `${pfLabel}链接已识别 ✓`,
      "success",
    );
    return candidate || raw;
  } catch (e) {
    if (seq !== SMART_TARGET_PARSE_SEQ[inputId]) return input.value.trim();
    setSmartTargetFeedback(feedbackId, "自动识别暂未完成，提交时仍会在服务端解析", "error");
    if (!quiet) toast("识别失败：" + e.message, "err");
    return raw;
  } finally {
    if (button && button.isConnected) {
      button.disabled = false;
      button.innerHTML = old;
    }
  }
}

function resetMonitorTargetState() {
  resetSmartTargetState("t-url", "t-url-feedback",
    PLATFORM === "shipinhao"
    ? "支持视频号主页链接、v2_...@finder、sph 标识，或单条视频 weixin.qq.com/sph/... 链接（自动反查作者）"
    : PLATFORM === "tiktok"
    ? "支持 TikTok 创作者主页链接、@username，或单条视频分享链接（自动提取作者）"
    : PLATFORM === "bilibili"
    ? "请粘贴 UP 主空间主页链接（space.bilibili.com/<mid>）、b23.tv 空间短链或纯数字 UID"
    : "请粘贴创作者主页完整分享文案、主页长链、平台短链或用户 ID（单条作品请前往「链接下载」）");
}

async function normalizeMonitorTarget(button = null, { quiet = false, toastErrors = false } = {}) {
  return normalizePlatformShareTarget({
    inputId: "t-url", feedbackId: "t-url-feedback", platform: PLATFORM, button, quiet, toastErrors,
    resolveChannelsCreator: PLATFORM === "shipinhao",
    mode: "monitor",
    accountSelectId: "t-acc",
  });
}

function handleMonitorTargetPaste() {
  setTimeout(() => normalizeMonitorTarget(null, { quiet: true }), 0);
}

function handleMonitorTargetKeydown(event) {
  if (!event || event.key !== "Enter" || event.isComposing) return;
  event.preventDefault();
  addMonitor();
}

function resetWatchTargetState() {
  resetSmartTargetState(
    "w-url", "w-url-feedback",
    PLATFORM === "shipinhao" && $("w-kind")?.value === "user"
      ? "已选「账号近期作品」：可粘贴 v2_...@finder、主页链接或单条视频 weixin.qq.com/sph/...（自动反查作者）"
      : "粘贴单条作品或创作者主页链接，将自动识别并联动下方「监控对象类型」",
  );
}

function normalizeWatchTarget(button = null, options = {}) {
  return normalizePlatformShareTarget({
    inputId: "w-url", feedbackId: "w-url-feedback", platform: PLATFORM,
    button, quiet: !!options.quiet, toastErrors: !!options.toastErrors,
    resolveChannelsCreator: PLATFORM === "shipinhao" && $("w-kind")?.value === "user",
    mode: "watch",
    accountSelectId: "w-acc",
  });
}

function handleWatchTargetPaste() {
  setTimeout(() => normalizeWatchTarget(null, { quiet: true }), 0);
}

function handleWatchTargetKeydown(event) {
  if (!event || event.key !== "Enter" || event.isComposing) return;
  event.preventDefault();
  addWatch();
}

function resetDanmakuTargetState() {
  resetSmartTargetState(
    "d-w-url", "d-w-url-feedback",
    PLATFORM === "bilibili"
      ? "粘贴哔哩哔哩 BV 视频链接或 UP 主空间链接，将自动联动下方「监控对象」"
      : "粘贴抖音视频或账号主页分享文案，将自动联动下方「监控对象」",
  );
}

function normalizeDanmakuTarget(button = null, options = {}) {
  return normalizePlatformShareTarget({
    inputId: "d-w-url", feedbackId: "d-w-url-feedback", platform: PLATFORM,
    button, quiet: !!options.quiet, toastErrors: !!options.toastErrors,
    mode: "danmaku",
    accountSelectId: "d-w-acc",
  });
}

function handleDanmakuTargetPaste() {
  setTimeout(() => normalizeDanmakuTarget(null, { quiet: true }), 0);
}

function handleDanmakuTargetKeydown(event) {
  if (!event || event.key !== "Enter" || event.isComposing) return;
  event.preventDefault();
  addDanmakuWatch();
}

let _LAST_MONITOR_PLATFORM = "";

function applyMonitorDownloadLinkage() {
  const dlMode = $("t-download")?.value || "all";
  const recMedia = $("t-record-media")?.value || "all";
  const isNone = dlMode === "none";
  const showQuality = QUALITY_PLATFORMS.includes(PLATFORM) && !isNone && dlMode !== "images";
  if ($("t-dir-wrap")) $("t-dir-wrap").style.display = isNone ? "none" : "";
  if ($("t-quality-wrap")) $("t-quality-wrap").style.display = showQuality ? "" : "none";
  if ($("t-dl-keywords-wrap")) $("t-dl-keywords-wrap").style.display = isNone ? "none" : "";
  const conflictEl = $("t-download-conflict");
  if (conflictEl) {
    const warnings = [];
    if (!isNone && ((recMedia === "video" && dlMode === "images") || (recMedia === "images" && dlMode === "video"))) {
      warnings.push(`高级筛选设为「${recMedia === "video" ? "仅视频入库" : "仅图文入库"}」，与自动下载范围「${dlMode === "images" ? "仅图集" : "仅视频"}」互斥，将不会下载任何媒体。`);
    }
    if (!isNone && typeof parseDownloadKeywords === "function" && typeof parseDanmakuKeywords === "function") {
      const dlTerms = parseDownloadKeywords($("t-dl-keywords")?.value);
      const excTerms = parseDanmakuKeywords($("t-exclude-keywords")?.value);
      if (dlTerms.length && excTerms.length) {
        const excSet = new Set(excTerms.map(x => x.toLocaleLowerCase()));
        const overlap = dlTerms.filter(x => excSet.has(x.toLocaleLowerCase()));
        if (overlap.length) {
          warnings.push(`下载关键词「${overlap.join("、")}」同时位于入库排除关键词中，命中作品将在入库阶段被直接丢弃。`);
        }
      }
    }
    conflictEl.hidden = !warnings.length;
    conflictEl.textContent = warnings.length ? "提示：" + warnings.join(" ") : "";
  }
}

function applyMonitorForm(resetFeedback = true) {
  const title = $("mon-add-title");
  const lbl = $("t-url-label");
  const parseButton = document.querySelector('[data-panel="monitors"] .smart-target-action');
  const isSph = PLATFORM === "shipinhao";
  if ($("t-acc-wrap")) $("t-acc-wrap").style.display = isSph ? "none" : "";
  if (isSph && $("t-acc")) $("t-acc").value = "";
  const supportsBackfill = !["xhs", "rednote"].includes(PLATFORM);
  if ($("t-backfill-wrap")) $("t-backfill-wrap").style.display = supportsBackfill ? "" : "none";
  if ($("t-backfill") && _LAST_MONITOR_PLATFORM !== PLATFORM) {
    $("t-backfill").value = ["shipinhao", "kuaishou", "tiktok", "bilibili", "instagram", "twitter", "facebook", "youtube"].includes(PLATFORM) ? "5" : "";
    $("t-backfill")._csSync?.();
  }
  _LAST_MONITOR_PLATFORM = PLATFORM;

  const isKs = PLATFORM === "kuaishou";
  const isTikTok = PLATFORM === "tiktok";
  const isBili = PLATFORM === "bilibili";
  const isIg = PLATFORM === "instagram";
  const isTw = PLATFORM === "twitter";
  const isFb = PLATFORM === "facebook";
  const isYt = PLATFORM === "youtube";
  const isXhs = PLATFORM === "xhs";
  const isRn = PLATFORM === "rednote";
  if (title) title.innerHTML = '添加主页作品监控 <span class="sub">持续追踪创作者主页新作品，单条作品请用「链接下载」</span>';
  if (lbl) lbl.textContent = isTikTok
    ? "创作者主页 / 完整分享文案 / @username"
    : isIg
    ? "Instagram 主页链接 / @username / 数字 UID"
    : isTw
    ? "Twitter (X) 主页链接 / @username / 数字 UID"
    : isFb
    ? "Facebook 个人主页 / 公共主页 / 群组链接或数字 ID"
    : isYt
    ? "YouTube 频道链接 / @handle / UC... 频道 ID"
    : isSph
    ? "创作者主页 / v2_...@finder / 单条视频分享链接"
    : isKs
    ? "创作者主页 / 完整分享文案 / user_id"
    : isBili
    ? "UP 主空间主页 / mid"
    : (isXhs || isRn)
    ? "创作者主页 / 完整分享文案 / user_id"
    : "创作者主页 / 完整分享文案 / sec_uid";
  $("t-url").placeholder = isTikTok
    ? "粘贴 TikTok 主页或作品分享文案，将自动提取 @username"
    : isIg
    ? "粘贴 https://www.instagram.com/<username>/ 或填写 @username"
    : isTw
    ? "粘贴 https://x.com/<username> 或填写 @username"
    : isFb
    ? "粘贴 https://www.facebook.com/<page>、/groups/<id> 或 profile.php?id=..."
    : isYt
      ? "粘贴 https://www.youtube.com/@handle、/channel/UC... 或填写 @handle"
      : isSph
      ? "粘贴视频号主页链接、v2_...@finder、sph 标识或单条视频 weixin.qq.com/sph/... 链接"
      : isKs
      ? "直接粘贴整段快手主页分享文案，将自动提取有效链接"
      : isBili
      ? "粘贴 https://space.bilibili.com/<mid> 空间主页链接、b23.tv 空间短链或填写数字 mid"
      : isRn
      ? "粘贴 www.rednote.com/zh/user/profile/... 主页链接或 24 位 user_id"
      : isXhs
      ? "直接粘贴整段小红书主页分享文案，将自动提取有效链接"
      : "直接粘贴整段抖音主页分享文案，将自动提取有效链接";
  if (parseButton) parseButton.classList.remove("hidden");
  applyMonitorDownloadLinkage();
  if (resetFeedback) resetMonitorTargetState();
}

// ─── 标签页切换 ───
function switchTab(name, pushHistory = false) {
  if (name === "agent") {
    window.dispatchEvent(new Event("creatorhub:assistant:open"));
    return;
  }
  if (!PAGE_META[name]) name = "overview";
  // 若从全平台入口主动跳转到某个单平台功能（如去添加作品监控），自动退出全平台模式聚焦当前底层平台
  if (GLOBAL_MODE && SINGLE_PF_ONLY_TABS.includes(name)) {
    GLOBAL_MODE = false;
    try { localStorage.setItem("dym-global", "0"); } catch (e) {}
    CURRENT_TAB = name;
    applyPlatformUI();
  }
  globalThis.CreatorHubWorkbench?.beforeNavigate?.();
  const changed = CURRENT_TAB !== name;
  CURRENT_TAB = name;
  if (_openSelectClose) _openSelectClose();
  if (_openDateClose) _openDateClose();
  if (OPEN_META_COMBO) OPEN_META_COMBO.close();
  let activePanel = null;
  document.querySelectorAll("[data-panel]").forEach(p => {
    const active = p.dataset.panel === name;
    p.style.display = active ? "" : "none";
    p.classList.remove("panel-enter");
    if (active) activePanel = p;
  });
  if (changed && activePanel) requestAnimationFrame(() => {
    activePanel.classList.add("panel-enter");
    activePanel.addEventListener("animationend", () => activePanel.classList.remove("panel-enter"), { once: true });
  });
  document.querySelectorAll(".navitem").forEach(t => {
    const active = t.dataset.tab === name;
    t.classList.toggle("active", active);
    if (active) t.setAttribute("aria-current", "page");
    else t.removeAttribute("aria-current");
  });
  try { localStorage.setItem("dym-tab", name); } catch (e) {}
  try {
    if (pushHistory && changed) history.pushState(null, "", "#" + name);
    else if (location.hash !== "#" + name) history.replaceState(null, "", "#" + name);
  } catch (e) {}
  updatePageContext(name);
  requestAnimationFrame(() => window.dispatchEvent(new Event("creatorhub:layout")));
  window.scrollTo({ top: 0, behavior: "auto" });
  if (changed) requestAnimationFrame(() => {
    const title = $("page-title");
    if (title && (!activePanel || !activePanel.contains(document.activeElement))) title.focus({ preventScroll: true });
  });
  if (name === "hub") { refreshHubSummary(); refreshHubPanel(); }
  else stopDmStream();   // 离开本账号管理即断开私信实时流
  if (name === "share-download") {
    loadShareAccounts();
    refreshShareHistory();
  }
  if (name === "collections") { populateCollectionAccount(); refreshCollections(); }
  if (name === "tiktok-tools") populateTikTokAccounts();
  if (name === "youtube-tools") populateYouTubeToolsAccounts();
  if (name === "queue") refreshTaskQueue();
  if (name === "risk-control") refreshRiskCenter();
  if (changed && !["hub", "share-download", "collections", "queue", "risk-control"].includes(name)) loop();
}


// ── 单行自适应 Priority+ 平台栏：空间充足全展开，窄屏自动折叠尾部到「+N ▾」并始终保留当前平台可见 ──
(() => {
  const host = document.getElementById("pswitch-host");
  const list = host ? host.querySelector(".pswitch") : document.querySelector(".pswitch");
  const moreBtn = document.getElementById("pswitch-more-btn");
  const moreLabel = document.getElementById("pswitch-more-label");
  const moreDot = document.getElementById("pswitch-more-dot");
  const popover = document.getElementById("pswitch-popover");
  if (!host || !list || !moreBtn) return;

  let popOpen = false;
  let rafId = 0;
  let lastLayoutSig = "";
  const moOpts = { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ["class"] };
  const mo = new MutationObserver(() => { lastLayoutSig = ""; scheduleLayout(); });

  function tabButtons() {
    return [...list.querySelectorAll('button[role="tab"][data-pf]')];
  }

  function layoutPriority() {
    rafId = 0;
    const available = Math.floor(host.clientWidth);
    if (available <= 0) return;
    const allBtns = tabButtons();
    const activePf = allBtns.find(b => b.classList.contains("active"))?.dataset.pf || "";
    const sig = `${available}:${activePf}:${allBtns.map(b => b.classList.contains("ps-idle-hidden") ? "0" : b.textContent.trim()).join("|")}`;
    if (sig === lastLayoutSig) return;
    lastLayoutSig = sig;

    mo.disconnect();
    try {
      const candidates = allBtns.filter(b => !b.classList.contains("ps-idle-hidden"));
      // 1. 先恢复全部可见以便准确测量自然宽度
      allBtns.forEach(b => b.classList.remove("ps-overflow-hidden"));
      moreBtn.hidden = true;

      const widths = candidates.map(b => Math.ceil(b.getBoundingClientRect().width));
      const gap = 2;
      const pad = 8;
      const totalW = pad + widths.reduce((sum, w) => sum + w, 0) + Math.max(0, candidates.length - 1) * gap;

      if (totalW <= available) {
        if (popOpen) togglePopover(false);
        window.dispatchEvent(new Event("creatorhub:layout"));
        return;
      }

      // 2. 空间不足：按 Priority+ 折叠，保留「全平台」+ 尽可能多的平台 + 当前选中平台 + 「+N ▾」
      moreBtn.hidden = false;
      if (moreLabel) moreLabel.textContent = `+${candidates.length}`;
      const moreW = Math.max(54, Math.ceil(moreBtn.getBoundingClientRect().width) + gap);
      const budget = Math.max(120, available - pad - moreW);

      const activeIdx = candidates.findIndex(b => b.classList.contains("active"));
      const keep = new Set();
      let used = 0;

      if (candidates.length > 0) {
        keep.add(0);
        used += widths[0];
      }
      if (activeIdx > 0 && used + gap + widths[activeIdx] <= budget) {
        keep.add(activeIdx);
        used += gap + widths[activeIdx];
      }
      for (let i = 1; i < candidates.length; i++) {
        if (keep.has(i)) continue;
        if (used + gap + widths[i] <= budget) {
          keep.add(i);
          used += gap + widths[i];
        } else {
          break;
        }
      }

      let hiddenCount = 0;
      let hiddenDanger = false;
      let hiddenWarn = false;
      candidates.forEach((b, idx) => {
        const hide = !keep.has(idx);
        b.classList.toggle("ps-overflow-hidden", hide);
        if (hide) {
          hiddenCount++;
          const cnt = b.querySelector(".ps-cnt");
          if (cnt?.classList.contains("danger")) hiddenDanger = true;
          else if (cnt?.classList.contains("warn")) hiddenWarn = true;
        }
      });

      if (hiddenCount <= 0) {
        moreBtn.hidden = true;
        if (popOpen) togglePopover(false);
      } else {
        moreBtn.hidden = false;
        if (moreLabel) moreLabel.textContent = `+${hiddenCount}`;
        moreBtn.title = `展开其余 ${hiddenCount} 个平台`;
        if (moreDot) {
          moreDot.hidden = !(hiddenDanger || hiddenWarn);
          moreDot.className = "ps-more-dot" + (hiddenDanger ? " danger" : hiddenWarn ? " warn" : "");
        }
      }
      if (popOpen) renderPopover();
      window.dispatchEvent(new Event("creatorhub:layout"));
    } finally {
      mo.observe(list, moOpts);
    }
  }

  function scheduleLayout() {
    if (rafId) cancelAnimationFrame(rafId);
    rafId = requestAnimationFrame(layoutPriority);
  }

  function renderPopover() {
    if (!popover) return;
    const btns = tabButtons().filter(b => !b.classList.contains("ps-idle-hidden"));
    const items = btns.map(b => {
      const pf = b.dataset.pf || "";
      const active = b.classList.contains("active");
      const folded = b.classList.contains("ps-overflow-hidden");
      const label = b.querySelector(".ps-lbl")?.textContent?.trim() || b.dataset.baseLabel || b.textContent.trim();
      const cntEl = b.querySelector(".ps-cnt");
      const cntHtml = cntEl ? cntEl.outerHTML : "";
      return `<button type="button" class="pswitch-pop-item${active ? " active" : ""}${folded ? " is-folded" : ""}" data-pf="${esc(pf)}"><span class="pswitch-pop-name">${esc(label)}</span>${cntHtml}</button>`;
    }).join("");
    popover.innerHTML = `<div class="pswitch-pop-head"><b>全部平台</b><span class="mut">共 ${btns.length} 项</span></div><div class="pswitch-pop-grid">${items}</div>`;
    popover.querySelectorAll(".pswitch-pop-item").forEach(btn => {
      btn.addEventListener("click", () => {
        const pf = btn.dataset.pf;
        togglePopover(false);
        if (pf && typeof switchPlatform === "function") switchPlatform(pf);
      });
    });
  }

  function positionPopover() {
    if (!popover || !moreBtn) return;
    const rect = moreBtn.getBoundingClientRect();
    const popW = Math.min(420, window.innerWidth - 24);
    const left = Math.max(12, Math.min(window.innerWidth - popW - 12, rect.right - popW));
    popover.style.left = `${left}px`;
    popover.style.right = "auto";
    popover.style.top = `${Math.round(rect.bottom + 8)}px`;
  }

  function togglePopover(force) {
    if (!popover) return;
    popOpen = typeof force === "boolean" ? force : !popOpen;
    popover.hidden = !popOpen;
    moreBtn.setAttribute("aria-expanded", String(popOpen));
    if (popOpen) {
      renderPopover();
      positionPopover();
    }
  }

  moreBtn.addEventListener("click", e => {
    e.stopPropagation();
    togglePopover();
  });

  document.addEventListener("click", e => {
    if (!popOpen) return;
    if (popover && !popover.contains(e.target) && !moreBtn.contains(e.target)) {
      togglePopover(false);
    }
  });
  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && popOpen) togglePopover(false);
  });

  if (typeof ResizeObserver !== "undefined") {
    const ro = new ResizeObserver(scheduleLayout);
    ro.observe(host);
  }
  window.addEventListener("resize", () => {
    scheduleLayout();
    if (popOpen) positionPopover();
  }, { passive: true });
  // 当 syncHeaderPlatformBadges 更新计数徽标后重新计算一次折叠
  mo.observe(list, moOpts);

  window._syncPlatformStripOverflow = () => { lastLayoutSig = ""; scheduleLayout(); };
  scheduleLayout();
})();

// 04-auth-login.js — 多平台浏览器扫码登录、预登录指纹选择与 Cookie/Token 凭证导入。
// ─── 扫码登录(真实浏览器窗口) ───
let qrTimer = null;
let preLoginBrowserBackend = "default";
let preLoginBrowserCatalog = null;
function browserChoiceParts(choice) {
  const parts = String(choice || "default").split("::");
  const backend = parts[0] || "default";
  if (backend === "bitbrowser") {
    return {
      backend: "bitbrowser",
      runtimeId: "",
      externalProfileId: parts[1] || "",
      externalProfileName: parts.slice(2).join("::") || "",
    };
  }
  return { backend, runtimeId: parts[1] || "", externalProfileId: "", externalProfileName: "" };
}
function browserChoiceOptions(catalog, { localOnly = false, includeBitbrowser = true } = {}) {
  const backends = catalog.backends || [];
  const defaultBackend = backends.find(item => item.name === catalog.default);
  const local = backends.find(item => item.name === "local");
  const fingerprint = backends.find(item => item.name === "fingerprint_chromium");
  const bitbrowser = backends.find(item => item.name === "bitbrowser");
  const runtimes = catalog.runtimes || [];
  const options = [];
  if (!localOnly || catalog.default === "local") options.push({
      value: "default",
      label: `跟随全局（${defaultBackend ? defaultBackend.label : catalog.default}）`,
      disabled: !!defaultBackend && !defaultBackend.available,
  });
  if (local) options.push({
    value: "local", label: local.label,
    disabled: !local.available,
  });
  if (!localOnly) runtimes.forEach(runtime => options.push({
    value: `fingerprint_chromium::${runtime.runtime_id}`,
    label: `${runtime.name}${runtime.version ? ` · ${runtime.version}` : ""}${runtime.is_default ? " · 默认" : ""}`
      + (runtime.available ? "" : ` · 不可用：${runtime.detail || "未配置"}`),
    disabled: !runtime.available,
  }));
  if (!localOnly && !runtimes.length && fingerprint) options.push({
    value: "fingerprint_chromium",
    label: fingerprint.label + (fingerprint.available ? "" : ` · 不可用：${fingerprint.detail || "未配置"}`),
    disabled: !fingerprint.available,
  });
  if (!localOnly && includeBitbrowser && bitbrowser) options.push({
    value: "bitbrowser",
    label: "比特浏览器（接管外部已养窗口）" + (bitbrowser.available ? "" : ` · 不可用：${bitbrowser.detail || "未配置"}`),
    disabled: !bitbrowser.available,
  });
  return options;
}
// 新账号尚未落库，扫码前先确定浏览器内核；成功后该选择随账号持久化。
function isDomesticPlatform(pf) {
  return !["tiktok", "rednote", "instagram", "twitter", "facebook", "youtube"].includes(pf || "douyin");
}
function isMainlandGeoClient(country, region, city) {
  const c = String(country || "").trim().toUpperCase();
  const r = `${region || ""} ${city || ""}`.toLowerCase();
  if (!c) return false;
  if (["HK", "MO", "TW", "HONG KONG", "MACAU", "MACAO", "TAIWAN"].includes(c)) return false;
  if (/(hong\s*kong|香港|macau|macao|澳门|taiwan|台湾)/i.test(r)) return false;
  return c === "CN" || c === "CHINA" || /中国/.test(String(country || ""));
}
function proxyEndpointSummary(p) {
  const sample = String(p.masked || p.url || "").trim();
  const m = sample.match(/^([a-zA-Z0-9+.-]+):\/\/(?:[^@]*@)?([^/?#]+)/);
  const scheme = m ? m[1].toUpperCase() : "HTTP";
  const hostPort = m ? m[2] : sample;
  const rawLabel = String(p.raw_label ?? "").trim()
    || ((p.label && p.label !== p.masked) ? String(p.label).trim() : "");
  return {
    scheme,
    hostPort,
    rawLabel,
    displayName: rawLabel || hostPort || p.masked || p.label || "未命名代理",
  };
}
function proxyOptionMeta(p, platform = PLATFORM, { currentProxy = "", currentProxyId = null } = {}) {
  const pf = platform || "douyin";
  const domestic = isDomesticPlatform(pf);
  const ep = proxyEndpointSummary(p);
  const isCurrent = Boolean(
    (currentProxyId && Number(p.id) === Number(currentProxyId))
    || (currentProxy && p.masked && p.masked === currentProxy)
  );
  const rawSamePf = Number((p.used_by_platform || {})[pf] || 0);
  const rawTotal = Number(p.used_by || 0);
  const otherSamePf = Math.max(0, rawSamePf - (isCurrent ? 1 : 0));
  const otherTotal = Math.max(0, rawTotal - (isCurrent ? 1 : 0));
  const healthy = p.enabled !== false && !["bad", "auth_error", "blocked"].includes(p.status);
  const geoChecked = Boolean(p.geo_checked || p.exit_ip || p.country);
  const geoMatched = !geoChecked ? null : (domestic ? Boolean(p.is_mainland) : !p.is_mainland);
  const rank = [
    isCurrent ? 0 : 1,
    p.enabled === false ? 2 : (healthy ? 0 : 1),
    geoMatched === true ? 0 : (geoMatched === null ? 1 : 2),
    otherSamePf === 0 ? 0 : 1,
    otherSamePf,
    otherTotal,
    Number(p.id || 0),
  ];
  return { ...ep, pf, domestic, isCurrent, otherSamePf, otherTotal, healthy, geoChecked, geoMatched, rank };
}
function compareProxyRank(a, b) {
  for (let i = 0; i < a.length; i++) {
    if (a[i] !== b[i]) return a[i] - b[i];
  }
  return 0;
}
function formatProxyOptionLabel(p, platform = PLATFORM) {
  const meta = proxyOptionMeta(p, platform);
  const stTxt = { ok: "可连接", bad: "连接失败", auth_error: "认证失败", blocked: "检测受限", unknown: "未测" };
  const geo = p.geo_loc ? ` · ${p.geo_loc}` : "";
  const geoWarn = meta.geoMatched === false
    ? (meta.domestic ? " · ⚠️非大陆" : " · ⚠️大陆节点")
    : "";
  const usageTag = meta.otherSamePf > 0
    ? `⚠️同平台共用(${meta.otherSamePf})`
    : (meta.otherTotal > 0 ? `跨平台(${meta.otherTotal})` : "空闲独立");
  return `${meta.displayName}${geo}${geoWarn} · ${usageTag} · ${stTxt[p.status] || p.status}${p.enabled === false ? " · 已停用" : ""}`;
}
function renderProxyNodeCard(p, meta, { selected = false, preview = false } = {}) {
  const stMap = {
    ok: { cls: "active", txt: "可连接" },
    bad: { cls: "invalid", txt: "连接失败" },
    auth_error: { cls: "invalid", txt: "认证失败" },
    blocked: { cls: "invalid", txt: "检测受限" },
    unknown: { cls: "bare", txt: "未测" },
  };
  const st = p.enabled === false ? { cls: "bare", txt: "已停用" } : (stMap[p.status] || stMap.unknown);
  const geoBadge = !meta.geoChecked
    ? `<span class="pill bare">地区未测</span>`
    : meta.geoMatched
      ? `<span class="pill active bare">${meta.domestic ? "大陆匹配" : "境外匹配"}</span>`
      : `<span class="pill pending bare">⚠️ ${meta.domestic ? "非大陆节点" : "大陆节点"}</span>`;
  const usageBadge = meta.otherSamePf > 0
    ? `<span class="pill pending bare" title="同平台已有 ${meta.otherSamePf} 个其他账号绑定该代理，共用出口 IP 存在关联风险">⚠️ 同平台共用(${meta.otherSamePf})</span>`
    : meta.otherTotal > 0
      ? `<span class="pill bare" title="其他平台有 ${meta.otherTotal} 个账号使用，当前平台内独立">跨平台(${meta.otherTotal})</span>`
      : `<span class="pill active bare">空闲独立</span>`;
  const curBadge = meta.isCurrent && !preview ? `<span class="pill downloading bare">当前绑定</span>` : "";
  const subParts = [p.masked || p.url];
  if (p.exit_ip) subParts.push(`出口 ${p.exit_ip}`);
  if (p.note) subParts.push(p.note);
  const testBtn = p.id && !preview
    ? `<button type="button" class="ghost sm pxp-test-btn" data-pxp-test="${p.id}" title="检测该节点连通性与出口归属地">测试</button>`
    : "";
  const cls = ["pxp-item", selected ? "selected" : "", preview ? "preview" : "", p.enabled === false ? "disabled-node" : ""]
    .filter(Boolean).join(" ");
  const attrs = preview
    ? ""
    : ` data-pxp-url="${esc(p.url)}" role="option" tabindex="0" aria-selected="${selected ? "true" : "false"}"`;
  return `<div class="${cls}"${attrs}>
    <div class="pxp-main">
      ${preview ? "" : `<span class="pxp-radio" aria-hidden="true"></span>`}
      <div class="pxp-copy">
        <div class="pxp-title-line">
          <span class="pxp-name" title="${esc(meta.displayName)}">${esc(meta.displayName)}</span>
          <span class="pxp-proto">${esc(meta.scheme)}</span>
          ${p.geo_loc ? `<span class="pxp-geo">${esc(p.geo_loc)}</span>` : ""}
        </div>
        <div class="pxp-sub-line" title="${esc(subParts.join(" · "))}">${esc(subParts.join(" · "))}</div>
      </div>
    </div>
    <div class="pxp-badges">${curBadge}${geoBadge}${usageBadge}<span class="pill ${st.cls}">${esc(st.txt)}</span>${testBtn}</div>
  </div>`;
}
function mountProxyPickerControl(container, {
  opts = [],
  platform = PLATFORM,
  currentProxy = "",
  currentProxyId = null,
  isAccountEdit = false,
  onSummary = null,
} = {}) {
  const pf = platform || "douyin";
  const domestic = isDomesticPlatform(pf);
  const pfName = (typeof PF_NAME !== "undefined" && PF_NAME[pf]) ? PF_NAME[pf] : pf;
  const computeItems = () => opts
    .map(p => ({ p, meta: proxyOptionMeta(p, pf, { currentProxy, currentProxyId }) }))
    .sort((a, b) => compareProxyRank(a.meta.rank, b.meta.rank));

  let items = computeItems();
  const initialCurrent = items.find(x => x.meta.isCurrent);
  const hasEnabledHealthy = items.some(x => x.meta.healthy);
  const hasCompatibleHealthy = items.some(x => x.meta.healthy && x.meta.geoMatched !== false);
  let mode = isAccountEdit
    ? (initialCurrent
        ? "pool"
        : (currentProxy ? "custom" : (hasCompatibleHealthy ? "auto" : (items.length ? "pool" : "custom"))))
    : (hasCompatibleHealthy
        ? "auto"
        : (domestic ? "direct" : (items.length ? "pool" : "custom")));
  let selectedUrl = initialCurrent
    ? initialCurrent.p.url
    : ((items.find(x => x.meta.healthy && x.meta.geoMatched !== false) || items.find(x => x.meta.healthy) || items[0])?.p?.url || "");
  let filter = "all";
  let query = "";
  let detected = null;

  const currentBarHtml = isAccountEdit ? (() => {
    if (initialCurrent) {
      return `<div class="pxp-cur-bar"><span>当前状态：已绑定代理池节点 <b>${esc(initialCurrent.meta.displayName)}</b></span><code>${esc(initialCurrent.p.masked)}</code></div>`;
    }
    if (currentProxy) {
      return `<div class="pxp-cur-bar"><span>当前状态：使用独立手动代理</span><code>${esc(currentProxy)}</code></div>`;
    }
    return `<div class="pxp-cur-bar"><span>当前状态：<b>本机直连</b>（尚未绑定代理）</span><span>建议绑定独立代理防多号关联</span></div>`;
  })() : "";

  container.innerHTML = `<div class="pxp-wrap">
    ${currentBarHtml}
    <div class="pxp-modes" role="tablist" aria-label="代理分配模式">
      <button type="button" class="pxp-mode-btn" data-pxp-mode="auto"><span class="pxp-mode-dot" id="pxp-auto-dot"></span><span>自动分配</span></button>
      <button type="button" class="pxp-mode-btn" data-pxp-mode="pool" id="pxp-tab-pool">代理池 (${opts.length})</button>
      <button type="button" class="pxp-mode-btn" data-pxp-mode="custom">手动输入</button>
      <button type="button" class="pxp-mode-btn" data-pxp-mode="direct">${isAccountEdit && currentProxy ? "清除(直连)" : "本机直连"}</button>
    </div>
    <div id="pxp-panel-auto" class="pxp-card"></div>
    <div id="pxp-panel-pool" class="stack" style="gap:8px">
      <div class="pxp-toolbar">
        <div class="pxp-filters" id="pxp-filters">
          <button type="button" class="pxp-flt-btn" data-pxp-flt="all" id="pxp-flt-all">全部</button>
          <button type="button" class="pxp-flt-btn" data-pxp-flt="idle" id="pxp-flt-idle">本平台空闲</button>
          <button type="button" class="pxp-flt-btn" data-pxp-flt="match" id="pxp-flt-match">${domestic ? "大陆匹配" : "境外匹配"}</button>
        </div>
        <input id="pxp-search" class="pxp-search" type="search" placeholder="搜索备注、地区、IP 或端口…" aria-label="搜索代理池节点" autocomplete="off">
      </div>
      <div id="pxp-list" class="pxp-list" role="listbox" aria-label="代理池节点列表"></div>
      <div id="pxp-pool-warn" hidden></div>
    </div>
    <div id="pxp-panel-custom" class="pxp-card">
      <div class="pxp-card-head">
        <b>填写指定代理地址</b>
        <span class="mut" style="font-size:11px">支持 HTTP / SOCKS5 及裸 host:port:user:pass</span>
      </div>
      <div class="pxp-custom-row">
        <input id="pxp-custom-url" type="text" placeholder="http://user:pass@host:port 或 socks5://host:port" autocomplete="off" aria-label="代理地址">
        <button type="button" class="ghost sm" id="pxp-btn-detect">${ic("i-network")}检测连通性</button>
      </div>
      <div id="pxp-detect-msg" class="pxp-detect-msg">可点击「检测连通性」自动识别 HTTP/SOCKS5 协议并核验出口归属地。${isAccountEdit && currentProxy && !initialCurrent ? `留空请切至「清除(直连)」。` : ""}</div>
      <div class="pxp-save-row">
        <label class="pxp-save-chk">
          <input type="checkbox" id="pxp-save-pool" checked>
          <span>同时保存到代理池（方便后续一键选用）</span>
        </label>
        <input id="pxp-custom-label" class="pxp-label-inp" type="text" placeholder="代理池备注（可选，如 住宅-广东-01）" autocomplete="off" aria-label="代理池备注名">
      </div>
    </div>
    <div id="pxp-panel-direct" class="pxp-card">
      <div class="pxp-card-head">
        <b>${isAccountEdit && currentProxy ? "清除代理并改用本机直连" : "使用本机网络直连（不走代理）"}</b>
        <span class="pill pending bare">⚠️ 暴露本机真实出口 IP</span>
      </div>
      <div id="pxp-direct-guard" hidden></div>
      <p>${domestic
        ? `系统不强制拦截本机直连，单账号本地运营可正常使用；但若在「${esc(pfName)}」下同时运营多个账号，共用本机真实出口 IP 容易触发关联限流或设备安全验证。`
        : `⚠️ 「${esc(pfName)}」属于海外平台，强烈建议绑定境外独立代理。本机直连可能受本地网络环境限制导致连接超时，且多账号共用同一 IP 易触发风控。`}</p>
    </div>
  </div>`;

  const searchInp = container.querySelector("#pxp-search");
  const customUrlInp = container.querySelector("#pxp-custom-url");
  const customLblInp = container.querySelector("#pxp-custom-label");
  const savePoolChk = container.querySelector("#pxp-save-pool");
  const detectMsgEl = container.querySelector("#pxp-detect-msg");
  const detectBtn = container.querySelector("#pxp-btn-detect");

  const updateUI = () => {
    items = computeItems();
    const healthyItems = items.filter(x => x.meta.healthy);
    const compatibleHealthyItems = healthyItems.filter(x => x.meta.geoMatched !== false);
    const idleItems = items.filter(x => x.p.enabled !== false && x.meta.otherSamePf === 0);
    const matchItems = items.filter(x => x.p.enabled !== false && x.meta.geoMatched === true);
    const idealAutoItems = compatibleHealthyItems.filter(x => x.meta.otherSamePf === 0);
    const autoCandidate = idealAutoItems[0] || compatibleHealthyItems[0] || null;

    const directGuard = container.querySelector("#pxp-direct-guard");
    if (directGuard) {
      const showGuard = !isAccountEdit && domestic && healthyItems.length > 0 && !compatibleHealthyItems.length;
      directGuard.hidden = !showGuard;
      directGuard.innerHTML = showGuard
        ? `<div class="pxp-inline-warn">${ic("i-shield")}<span>已自动防呆切至「本机直连」：检测到代理池内现有可用节点均为境外 IP，海外住宅代理商通常会屏蔽「${esc(pfName)}」等大陆域名导致连接失败（ERR_SOCKS_CONNECTION_FAILED）。如需多号防关联，请点「手动输入」添加中国大陆代理。</span></div>`
        : "";
    }

    container.querySelectorAll("[data-pxp-mode]").forEach(btn => {
      btn.classList.toggle("active", btn.dataset.pxpMode === mode);
    });
    const dot = container.querySelector("#pxp-auto-dot");
    if (dot) dot.className = "pxp-mode-dot " + (idealAutoItems.length > 0 ? "ok" : "warn");
    const tabPool = container.querySelector("#pxp-tab-pool");
    if (tabPool) tabPool.textContent = `代理池 (${items.length})`;

    ["auto", "pool", "custom", "direct"].forEach(m => {
      const panel = container.querySelector(`#pxp-panel-${m}`);
      if (panel) panel.hidden = mode !== m;
    });

    // Auto panel content
    const autoPanel = container.querySelector("#pxp-panel-auto");
    if (autoPanel) {
      const statsHtml = `<div style="display:flex;flex-wrap:wrap;gap:5px">
        <span class="pill ${healthyItems.length ? "active" : "bare"} bare">可用 ${healthyItems.length}/${items.length}</span>
        <span class="pill ${idleItems.length ? "active" : "pending"} bare">本平台空闲 ${idleItems.length}</span>
        <span class="pill ${matchItems.length ? "active" : "bare"} bare">${domestic ? "大陆匹配" : "境外匹配"} ${matchItems.length}</span>
      </div>`;
      if (!items.length || !healthyItems.length) {
        autoPanel.innerHTML = `<div class="pxp-card-head"><b>自动分配策略</b>${statsHtml}</div>
          <p>${!items.length
            ? `当前代理池为空，${isAccountEdit ? "无法自动分配，请先在「手动输入」中填写代理并勾选保存到代理池。" : "继续登录将自动回退为本机直连；建议切换至「手动输入」添加首个代理节点。"}`
            : `代理池内暂无启用且连通正常的节点，${isAccountEdit ? "请切换至「代理池」测试启用节点或使用「手动输入」。" : "继续登录将回退为本机直连，也可去「代理池」重测节点。"}`}</p>
          <div class="row" style="gap:8px">
            <button type="button" class="ghost sm" data-pxp-jump="custom">${ic("i-plus")}手动输入新代理</button>
            ${items.length ? `<button type="button" class="ghost sm" data-pxp-jump="pool">查看池内节点 (${items.length})</button>` : ""}
          </div>`;
      } else if (!compatibleHealthyItems.length) {
        autoPanel.innerHTML = `<div class="pxp-card-head"><b>自动分配策略（地区防错配保护）</b>${statsHtml}</div>
          <p>${domestic
            ? `⚠️ 代理池内现有 ${healthyItems.length} 个可用节点均为境外出口 IP（无中国大陆节点）。由于海外代理商普遍屏蔽大陆网站，自动分配已启用防呆保护，${isAccountEdit ? "不会强行绑定境外节点，请添加大陆代理或切至「清除(直连)」。" : "继续登录将自动走「本机直连」，避免出现 ERR_SOCKS_CONNECTION_FAILED。"}`
            : `⚠️ 代理池内现有可用节点均为中国大陆出口 IP，无法直达「${esc(pfName)}」，请切换至「手动输入」添加境外独立代理。`}</p>
          <div class="row" style="gap:8px">
            <button type="button" class="ghost sm" data-pxp-jump="custom">${ic("i-plus")}手动输入${domestic ? "大陆" : "境外"}代理</button>
            ${domestic ? `<button type="button" class="ghost sm" data-pxp-jump="direct">改选本机直连</button>` : ""}
          </div>`;
      } else {
        const desc = idealAutoItems.length > 0
          ? `将优先从池内分配「空闲独立 + 地区匹配」节点，确保「${esc(pfName)}」一号一独立出口 IP。`
          : `⚠️ 池内暂无空闲的匹配地区节点，自动分配将按最少占用原则复用现有同区可用节点；也可切换「手动输入」补充新节点。`;
        autoPanel.innerHTML = `<div class="pxp-card-head"><b>自动分配最优节点</b>${statsHtml}</div>
          <p>${desc}</p>
          <div style="display:grid;gap:6px">
            <div style="display:flex;align-items:center;justify-content:space-between;font-size:11.5px;color:var(--mut)">
              <span>预计优先命中节点预览：</span>
              <button type="button" class="ghost sm" style="min-height:24px;padding:2px 8px;font-size:11px" data-pxp-jump="pool">手动指定其他节点 →</button>
            </div>
            ${renderProxyNodeCard(autoCandidate.p, autoCandidate.meta, { preview: true })}
          </div>`;
      }
      autoPanel.querySelectorAll("[data-pxp-jump]").forEach(btn => {
        btn.onclick = () => { mode = btn.dataset.pxpJump; updateUI(); };
      });
    }

    // Pool panel filters & list
    const fltAll = container.querySelector("#pxp-flt-all");
    const fltIdle = container.querySelector("#pxp-flt-idle");
    const fltMatch = container.querySelector("#pxp-flt-match");
    if (fltAll) fltAll.textContent = `全部 (${items.length})`;
    if (fltIdle) fltIdle.textContent = `本平台空闲 (${idleItems.length})`;
    if (fltMatch) fltMatch.textContent = `${domestic ? "大陆匹配" : "境外匹配"} (${matchItems.length})`;
    container.querySelectorAll("[data-pxp-flt]").forEach(btn => {
      btn.classList.toggle("active", btn.dataset.pxpFlt === filter);
    });

    if (selectedUrl && !items.some(x => x.p.url === selectedUrl)) {
      selectedUrl = (items.find(x => x.meta.healthy) || items[0])?.p?.url || "";
    }
    const q = query.trim().toLowerCase();
    const filtered = items.filter(({ p, meta }) => {
      if (filter === "idle" && !(p.enabled !== false && meta.otherSamePf === 0)) return false;
      if (filter === "match" && !(p.enabled !== false && meta.geoMatched === true)) return false;
      if (q) {
        const hay = `${meta.displayName} ${p.masked || ""} ${p.geo_loc || ""} ${p.exit_ip || ""} ${p.note || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    const listEl = container.querySelector("#pxp-list");
    if (listEl) {
      if (!items.length) {
        listEl.innerHTML = `<div class="pxp-empty">
          <span>代理池暂无节点，可在「手动输入」中添加并勾选保存到代理池</span>
          <button type="button" class="ghost sm" id="pxp-empty-to-custom">${ic("i-plus")}切换至手动输入</button>
        </div>`;
        const jumpBtn = listEl.querySelector("#pxp-empty-to-custom");
        if (jumpBtn) jumpBtn.onclick = () => { mode = "custom"; updateUI(); customUrlInp?.focus(); };
      } else if (!filtered.length) {
        listEl.innerHTML = `<div class="pxp-empty">
          <span>当前筛选条件下没有匹配的代理节点</span>
          <button type="button" class="ghost sm" id="pxp-reset-flt">显示全部节点 (${items.length})</button>
        </div>`;
        const rst = listEl.querySelector("#pxp-reset-flt");
        if (rst) rst.onclick = () => { filter = "all"; query = ""; if (searchInp) searchInp.value = ""; updateUI(); };
      } else {
        listEl.innerHTML = filtered.map(({ p, meta }) =>
          renderProxyNodeCard(p, meta, { selected: p.url === selectedUrl })
        ).join("");
        listEl.querySelectorAll("[data-pxp-url]").forEach(row => {
          const pickRow = () => { selectedUrl = row.dataset.pxpUrl; updateUI(); };
          row.addEventListener("click", ev => {
            if (ev.target.closest("[data-pxp-test]")) return;
            pickRow();
          });
          row.addEventListener("keydown", ev => {
            if (ev.target.closest("[data-pxp-test]")) return;
            if (ev.key === " " || ev.key === "Enter") { ev.preventDefault(); ev.stopPropagation(); pickRow(); }
          });
        });
        listEl.querySelectorAll("[data-pxp-test]").forEach(btn => {
          btn.addEventListener("click", async ev => {
            ev.preventDefault(); ev.stopPropagation();
            const pid = Number(btn.dataset.pxpTest);
            const target = opts.find(o => Number(o.id) === pid);
            if (!target || btn.disabled) return;
            btn.disabled = true; btn.textContent = "测试中…";
            try {
              const r = await api(`/api/proxies/${pid}/test`, { method: "POST" });
              target.status = r.ok ? "ok" : "bad";
              if (r.geo) {
                target.exit_ip = r.geo.ip || target.exit_ip || "";
                target.country = r.geo.country || target.country || "";
                target.region = r.geo.region || target.region || "";
                target.city = r.geo.city || target.city || "";
                target.isp = r.geo.isp || target.isp || "";
                target.geo_loc = [target.country, target.region, target.city].filter(Boolean).join(" · ");
                target.geo_checked = Boolean(target.exit_ip || target.country);
                target.is_mainland = isMainlandGeoClient(target.country, target.region, target.city);
              }
              if (typeof refreshProxies === "function") refreshProxies();
            } catch (e) {
              toast("节点测试失败：" + e.message, "err");
            } finally {
              updateUI();
            }
          });
        });
      }
    }

    // Selected pool node inline warning
    const warnEl = container.querySelector("#pxp-pool-warn");
    const pickedItem = items.find(x => x.p.url === selectedUrl);
    if (warnEl) {
      const reasons = [];
      if (pickedItem) {
        if (pickedItem.p.enabled === false) reasons.push("该节点当前处于「已停用」状态");
        if (["bad", "auth_error", "blocked"].includes(pickedItem.p.status)) reasons.push("最近一次连通性检测未通过，建议先点右侧「测试」确认可用");
        if (pickedItem.meta.geoMatched === false) reasons.push(domestic ? "该节点为境外出口 IP，绝大多数海外住宅代理商（如 IPWO 等）会直接屏蔽大陆网站导致报 ERR_SOCKS_CONNECTION_FAILED，建议改选本机直连或大陆代理" : "该节点为中国大陆出口 IP，通常无法直达海外平台，建议更换境外代理");
        if (pickedItem.meta.otherSamePf > 0) reasons.push(`同平台已有 ${pickedItem.meta.otherSamePf} 个其他账号共用此代理，存在同 IP 关联风险`);
      }
      warnEl.hidden = !reasons.length;
      warnEl.innerHTML = reasons.length
        ? `<div class="pxp-inline-warn">${ic("i-alert")}<span>${esc(reasons.join("；"))}（系统不强制拦截，仍可继续使用）。</span></div>`
        : "";
    }

    if (customLblInp && savePoolChk) {
      customLblInp.disabled = !savePoolChk.checked;
      customLblInp.style.opacity = savePoolChk.checked ? "1" : "0.5";
    }

    if (typeof onSummary === "function") {
      let summary = "";
      if (mode === "auto") {
        summary = autoCandidate
          ? `当前策略：自动分配（预计优先：${autoCandidate.meta.displayName}）`
          : `当前策略：自动分配${!items.length && !isAccountEdit ? "（池空将走本机直连）" : ""}`;
      } else if (mode === "pool") {
        summary = pickedItem
          ? `已选池节点：${pickedItem.meta.displayName}${pickedItem.p.geo_loc ? " · " + pickedItem.p.geo_loc : ""}`
          : "请从列表中选择一个代理节点";
      } else if (mode === "custom") {
        const raw = customUrlInp?.value.trim() || "";
        summary = raw ? "已填写手动代理地址" : "请输入代理服务器地址";
      } else {
        summary = isAccountEdit && currentProxy ? "将清除代理并改走本机直连" : "当前策略：本机直连（无代理隔离）";
      }
      onSummary(summary);
    }
  };

  container.querySelectorAll("[data-pxp-mode]").forEach(btn => {
    btn.addEventListener("click", () => {
      mode = btn.dataset.pxpMode;
      updateUI();
      if (mode === "custom") requestAnimationFrame(() => customUrlInp?.focus());
    });
  });
  container.querySelectorAll("[data-pxp-flt]").forEach(btn => {
    btn.addEventListener("click", () => { filter = btn.dataset.pxpFlt; updateUI(); });
  });
  if (searchInp) {
    searchInp.addEventListener("input", () => { query = searchInp.value; updateUI(); });
    searchInp.addEventListener("keydown", ev => { if (ev.key === "Enter") ev.preventDefault(); });
  }
  if (customUrlInp) {
    customUrlInp.addEventListener("input", () => updateUI());
  }
  if (savePoolChk) {
    savePoolChk.addEventListener("change", () => updateUI());
  }
  if (detectBtn && customUrlInp && detectMsgEl) {
    detectBtn.addEventListener("click", async () => {
      const raw = customUrlInp.value.trim();
      if (!raw) {
        detectMsgEl.dataset.tone = "err";
        detectMsgEl.textContent = "请先输入代理地址后再点击检测";
        customUrlInp.focus();
        return;
      }
      detectBtn.disabled = true;
      const oldHtml = detectBtn.innerHTML;
      detectBtn.textContent = "检测中…";
      detectMsgEl.removeAttribute("data-tone");
      detectMsgEl.textContent = "正在自动探测协议与出口 IP 归属地…";
      try {
        const r = await api("/api/proxies/detect", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ url: raw }),
        });
        if (!r.ok) {
          detectMsgEl.dataset.tone = "err";
          detectMsgEl.textContent = "检测未通过：" + (r.error || "连接失败");
          return;
        }
        customUrlInp.value = r.recommend || raw;
        detected = { url: customUrlInp.value, geo: r.geo || null };
        if (customLblInp && !customLblInp.value.trim() && r.geo) {
          const g = r.geo;
          customLblInp.value = [g.country, g.region, g.city].filter(Boolean).join("·");
        }
        const tag = String(r.scheme || "http").toUpperCase() + (r.auth === "required" ? " · 含认证" : " · 免密");
        detectMsgEl.dataset.tone = "ok";
        detectMsgEl.textContent = `✓ 连通正常（${tag}）${r.geo_text ? " · " + r.geo_text : ""}`;
        updateUI();
      } catch (e) {
        detectMsgEl.dataset.tone = "err";
        detectMsgEl.textContent = "检测失败：" + e.message;
      } finally {
        detectBtn.disabled = false;
        detectBtn.innerHTML = oldHtml;
      }
    });
  }

  updateUI();

  return {
    getValue() {
      if (mode === "auto") return { mode: "auto", proxy: "auto", pickedNode: null };
      if (mode === "direct") return { mode: "direct", proxy: "", pickedNode: null };
      if (mode === "pool") {
        const found = items.find(x => x.p.url === selectedUrl);
        return { mode: "pool", proxy: found ? found.p.url : "", pickedNode: found ? found.p : null, pickedMeta: found ? found.meta : null };
      }
      return {
        mode: "custom",
        proxy: customUrlInp ? customUrlInp.value.trim() : "",
        saveToPool: Boolean(savePoolChk && savePoolChk.checked),
        customLabel: customLblInp ? customLblInp.value.trim() : "",
        pickedNode: null,
      };
    },
    async validateAndCommitCustom(choice) {
      if (choice.mode === "pool" && !choice.proxy) {
        uiEditorError("请先从代理池列表中选择一个节点，或切换其他代理模式");
      }
      if (choice.mode === "custom") {
        if (!choice.proxy) {
          uiEditorError("请填写代理地址，或切换为「自动分配 / 本机直连」", "pxp-custom-url");
        }
        if (choice.saveToPool) {
          const geo = (detected && detected.url === choice.proxy) ? detected.geo : null;
          try {
            const created = await api("/api/proxies", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ url: choice.proxy, label: choice.customLabel || "", geo }),
            });
            if (created && created.url_full) choice.proxy = created.url_full;
            if (typeof refreshProxies === "function") refreshProxies();
          } catch (err) {
            if (err && err.status === 409) {
              // 已存在于代理池中，无需中断后续绑定/登录
            } else {
              uiEditorError(err.message || "代理格式无效", "pxp-custom-url");
            }
          }
        }
      }
      return choice;
    },
  };
}
async function uiProxyPicker({
  title = "选择代理",
  hint = "",
  platform = PLATFORM,
  currentProxy = "",
  currentProxyId = null,
  isAccountEdit = false,
  okText = "确定",
  busyText = "保存中",
  submit = null,
} = {}) {
  let opts = [];
  try { opts = await api("/api/proxies/options"); } catch (e) { }
  return new Promise(resolve => {
    _uiResolve = resolve; _uiCancelVal = null;
    let latestSummary = "";
    const body = $("ui-body");
    body.innerHTML = `<div id="pxp-standalone-mount"></div>`;
    const picker = mountProxyPickerControl($("pxp-standalone-mount"), {
      opts, platform, currentProxy, currentProxyId, isAccountEdit,
      onSummary: text => {
        latestSummary = text;
        if (!_uiBusy && $("ui-feedback")) uiEditorNotice(text, false);
      },
    });
    _uiGetVal = () => picker.getValue();
    _uiOpen(title, hint, {
      okText,
      wide: true,
      icon: "i-globe",
      busyText,
      noticeText: latestSummary,
      submit: async choice => {
        await picker.validateAndCommitCustom(choice);
        if (submit) return await submit(choice);
      },
    });
  });
}
async function choosePreLoginBrowserBackend({ platform = "" } = {}) {
  let catalog;
  try {
    catalog = await api("/api/browser-backends");
    preLoginBrowserCatalog = catalog;
  } catch (e) {
    toast("读取登录环境失败：" + e.message, "err");
    return null;
  }
  const isXhs = platform === "xhs";
  const options = browserChoiceOptions(catalog, { localOnly: false });
  const selected = await uiSelect({
    title: "选择扫码登录环境",
    hint: isXhs
      ? "单号推荐使用系统 Chrome/CDP 原生环境；同机运营多个小红书号时可选 Fingerprint Chromium 实现底层硬件指纹隔离。"
      : "扫码、Cookie 落地和后续账号任务将使用同一浏览器内核。新的指纹环境会同时打开环境体检标签。",
    options,
    value: isXhs && preLoginBrowserBackend === "default" ? "local" : preLoginBrowserBackend,
  });
  if (selected !== null) preLoginBrowserBackend = selected;
  return selected;
}
function notifyProxyChoiceRisk(choice, pf) {
  if (!choice) return;
  if (choice.proxy === "") {
    toast("⚠️ 提醒：本次登录使用本机直连，多账号或海外平台请注意真实 IP 关联与网络风控风险", "info", 5500);
  } else if (choice.mode === "pool" && choice.pickedMeta && choice.pickedMeta.otherSamePf > 0) {
    toast(`⚠️ 提醒：所选代理已在同平台绑定 ${choice.pickedMeta.otherSamePf} 个账号，共用同一出口 IP 存在关联风险`, "info", 6000);
  }
}
// 登录前选代理(兼容独立调用):返回 "" (不用) | "auto" | 具体url | null(取消)
async function choosePreLoginProxy({ platform = PLATFORM } = {}) {
  const pf = platform || "douyin";
  const domestic = isDomesticPlatform(pf);
  const hint = domestic
    ? "建议尽量保持「一号一独立代理」。系统不强制拦截本机直连或多号共用代理，但同平台多号共用出口 IP 容易触发关联限流。"
    : "⚠️ 海外平台强烈建议绑定境外独立代理；系统不强制拦截本机直连或多号共用代理，但直连易受网络限制或触发风控。";
  const choice = await uiProxyPicker({
    title: "选择本次登录使用的代理",
    hint,
    platform: pf,
    isAccountEdit: false,
    okText: "确认代理并继续",
    busyText: "校验中",
  });
  if (!choice) return null;
  notifyProxyChoiceRisk(choice, pf);
  return choice.proxy;
}
function freshPreLoginFingerprint(browserBackend, platform = PLATFORM) {
  const choice = browserChoiceParts(browserBackend);
  const runtimes = (preLoginBrowserCatalog || {}).runtimes || [];
  const runtime = runtimes.find(item => item.runtime_id === choice.runtimeId)
    || runtimes.find(item => item.is_default) || {};
  const seed = (globalThis.crypto && typeof globalThis.crypto.randomUUID === "function")
    ? globalThis.crypto.randomUUID().replaceAll("-", "")
    : `${Date.now().toString(16)}${Math.random().toString(16).slice(2)}`;
  const overseas = !isDomesticPlatform(platform || "");
  return {
    seed, engine_seed: "", fingerprint_id: seed.slice(0, 12),
    source_ip: "", country: "", region: "", city: "",
    timezone: overseas ? "America/New_York" : "Asia/Shanghai",
    locale: overseas ? "en-US" : "zh-CN",
    accept_languages: "",
    viewport_w: 1280, viewport_h: 800, geo_lat: 0, geo_lon: 0,
    platform: "", platform_version: "", brand: "", brand_version: "",
    hardware_concurrency: 0, gpu_vendor: "", gpu_renderer: "",
    disable_spoofing: [], language_mode: "auto", timezone_mode: "auto",
    viewport_mode: "auto", location_mode: "auto",
    geolocation_permission: "allow", webrtc_mode: "conceal", extra_args: "",
    runtime_version: runtime.version || "",
    compat_auto_disable_spoofing: Array.isArray(runtime.compat_auto_disable_spoofing)
      ? runtime.compat_auto_disable_spoofing : [],
    compat_note: runtime.compat_note || "",
  };
}
async function configurePreLoginFingerprint(browserBackend, platform = PLATFORM) {
  const choice = browserChoiceParts(browserBackend);
  const effectiveBackend = choice.backend === "default"
    ? (preLoginBrowserCatalog || {}).default
    : choice.backend;
  if (effectiveBackend !== "fingerprint_chromium") return "";
  const draft = freshPreLoginFingerprint(browserBackend, platform);
  const account = {
    nickname: "新账号",
    environment: {
      runtime_version: draft.runtime_version,
      compat_auto_disable_spoofing: draft.compat_auto_disable_spoofing,
      compat_note: draft.compat_note,
    },
  };
  const action = await uiFingerprintEditor(account, draft, { preLogin: true });
  if (!action) return null;
  return action.action === "auto" ? "" : action.data;
}
function bitbrowserShortId(profileId) {
  const pid = String(profileId || "").trim();
  if (pid.length <= 14) return pid;
  return `${pid.slice(0, 8)}…${pid.slice(-4)}`;
}
function bitbrowserProfileDisplay(item) {
  const pid = String(item?.profile_id || "").trim();
  const rawName = String(item?.name || "").trim();
  const seq = String(item?.serial_number || "").trim();
  const remark = String(item?.remark || "").trim();
  const groupName = String(item?.group_name || "").trim();
  const ipCountry = String(item?.ip_country || "").trim();
  const ip = String(item?.ip || "").trim();
  const proxyLabel = String(item?.proxy_label || "").trim();
  const isRawIdName = !rawName || rawName.toLowerCase() === pid.toLowerCase();
  const title = !isRawIdName
    ? rawName
    : (remark ? remark : (seq ? `窗口 #${seq}` : `窗口 ${bitbrowserShortId(pid)}`));
  const saveName = !isRawIdName
    ? rawName
    : (remark ? remark : (seq ? `窗口 #${seq}` : bitbrowserShortId(pid)));
  const subParts = [];
  if (pid) subParts.push(`ID ${bitbrowserShortId(pid)}`);
  if (groupName) subParts.push(groupName);
  if (remark && remark !== title) subParts.push(remark);
  if (proxyLabel) subParts.push(proxyLabel);
  else if (ip) subParts.push(`IP ${ip}`);
  else subParts.push("窗口内托管网络");
  return {
    pid,
    shortId: bitbrowserShortId(pid),
    seq,
    title,
    saveName,
    ipCountry,
    groupName,
    remark,
    ip,
    proxyLabel,
    subText: subParts.join(" · "),
    searchHay: [seq ? `#${seq}` : "", seq, rawName, title, pid, groupName, remark, ipCountry, ip, proxyLabel]
      .filter(Boolean).join(" ").toLowerCase(),
  };
}
function bitbrowserGeoLooksMainland(ipCountry) {
  const txt = String(ipCountry || "").trim();
  if (!txt) return null;
  const first = txt.split(/[·/\s,-]+/).filter(Boolean)[0] || txt;
  return isMainlandGeoClient(first, txt, txt);
}
function mountBitbrowserPickerControl(container, {
  platform = PLATFORM,
  excludeAccountId = null,
  initialProfileId = "",
  initialProfileName = "",
  onSummary = null,
} = {}) {
  const pf = platform || "douyin";
  const domestic = isDomesticPlatform(pf);
  const pfName = (typeof PF_NAME !== "undefined" && PF_NAME[pf]) ? PF_NAME[pf] : pf;
  const excludeNum = excludeAccountId === null || excludeAccountId === undefined ? null : Number(excludeAccountId);
  let profiles = [];
  let loaded = false;
  let loading = false;
  let loadError = "";
  let filter = "all";
  let query = "";
  let selectedId = String(initialProfileId || "").trim();
  let selectedName = String(initialProfileName || "").trim();
  let manualOpen = false;

  container.innerHTML = `<div class="pxp-wrap bitp-wrap">
    <div class="pxp-toolbar">
      <div class="pxp-filters">
        <button type="button" class="pxp-flt-btn active" data-bitp-flt="all" id="bitp-flt-all">全部</button>
        <button type="button" class="pxp-flt-btn" data-bitp-flt="available" id="bitp-flt-avail">本平台可用</button>
      </div>
      <div class="bitp-tools-right">
        <input id="bitp-search" class="pxp-search" type="search" placeholder="搜索 #序号、名称、地区、分组或 ID…" aria-label="搜索比特浏览器窗口" autocomplete="off">
        <button type="button" class="ghost sm bitp-refresh-btn" id="bitp-refresh" title="重新从比特浏览器 Local API 读取窗口列表">${ic("i-refresh")}刷新</button>
      </div>
    </div>
    <div id="bitp-list" class="pxp-list bitp-list" role="listbox" aria-label="比特浏览器窗口列表"></div>
    <div id="bitp-warn" hidden></div>
    <div class="bitp-manual-bar">
      <button type="button" class="ghost sm bitp-manual-toggle" id="bitp-manual-toggle" aria-expanded="false">手动填写窗口 ID</button>
      <span class="mut bitp-tip">网络代理、WebRTC 与硬件指纹由所选比特窗口全权托管</span>
    </div>
    <div id="bitp-manual-panel" class="pxp-card bitp-manual-panel" hidden>
      <div class="form-grid cols-2">
        <div class="form-field">
          <label for="bitp-manual-id">窗口 ID（id）</label>
          <input id="bitp-manual-id" value="${esc(selectedId)}" placeholder="粘贴比特浏览器窗口 ID" autocomplete="off">
        </div>
        <div class="form-field">
          <label for="bitp-manual-name">窗口备注名（可选）</label>
          <input id="bitp-manual-name" value="${esc(selectedName)}" placeholder="便于账号列表展示，如 窗口 #22" autocomplete="off">
        </div>
      </div>
    </div>
  </div>`;

  const fltAllBtn = container.querySelector("#bitp-flt-all");
  const fltAvailBtn = container.querySelector("#bitp-flt-avail");
  const searchInp = container.querySelector("#bitp-search");
  const refreshBtn = container.querySelector("#bitp-refresh");
  const listEl = container.querySelector("#bitp-list");
  const warnEl = container.querySelector("#bitp-warn");
  const manualToggle = container.querySelector("#bitp-manual-toggle");
  const manualPanel = container.querySelector("#bitp-manual-panel");
  const manualIdInp = container.querySelector("#bitp-manual-id");
  const manualNameInp = container.querySelector("#bitp-manual-name");

  const boundStateFor = item => {
    const allBound = Array.isArray(item.bound_accounts) ? item.bound_accounts : [];
    const boundSelf = excludeNum !== null
      ? allBound.find(b => b.platform === pf && Number(b.id) === excludeNum) || null
      : null;
    const boundSameOther = allBound.find(
      b => b.platform === pf && (excludeNum === null || Number(b.id) !== excludeNum)
    ) || null;
    const boundOtherPf = allBound.filter(b => b.platform !== pf);
    return { boundSelf, boundSameOther, boundOtherPf };
  };

  const syncManualVisibility = () => {
    if (manualPanel) manualPanel.hidden = !manualOpen;
    if (manualToggle) {
      manualToggle.setAttribute("aria-expanded", manualOpen ? "true" : "false");
      manualToggle.textContent = manualOpen ? "收起手动填写" : "手动填写窗口 ID";
    }
  };

  const emitSummary = () => {
    if (typeof onSummary !== "function") return;
    if (!selectedId) {
      onSummary("请从上方列表选择一个比特浏览器窗口（或点击「手动填写窗口 ID」）");
      return;
    }
    const found = profiles.find(p => p.profile_id === selectedId);
    if (found) {
      const m = bitbrowserProfileDisplay(found);
      const seqPrefix = m.seq && !m.title.includes(`#${m.seq}`) ? `#${m.seq} ` : "";
      onSummary(`已选比特窗口：${seqPrefix}${m.title}${m.ipCountry ? ` · ${m.ipCountry}` : ""}`);
    } else {
      onSummary(`已填写比特窗口 ID：${bitbrowserShortId(selectedId)}`);
    }
  };

  const render = () => {
    const decorated = profiles.map((item, idx) => ({
      item,
      idx,
      meta: bitbrowserProfileDisplay(item),
      bound: boundStateFor(item),
    }));
    const availableCount = decorated.filter(x => !x.bound.boundSameOther).length;
    if (fltAllBtn) fltAllBtn.textContent = loaded ? `全部 (${decorated.length})` : "全部";
    if (fltAvailBtn) fltAvailBtn.textContent = loaded ? `本平台可用 (${availableCount})` : "本平台可用";
    container.querySelectorAll("[data-bitp-flt]").forEach(btn => {
      btn.classList.toggle("active", btn.dataset.bitpFlt === filter);
    });
    if (refreshBtn) refreshBtn.disabled = loading;

    if (loading && !loaded) {
      listEl.innerHTML = `<div class="pxp-empty"><span>正在连接比特浏览器 Local API 读取窗口列表…</span></div>`;
    } else if (loadError) {
      listEl.innerHTML = `<div class="pxp-empty">
        <span>无法读取比特浏览器窗口：${esc(loadError)}</span>
        <span class="mut" style="font-size:11px">请确认比特浏览器已启动并登录，在「账号管理 → 浏览器内核」核对 Local API 地址/Token，或直接下方手动填写窗口 ID。</span>
        <button type="button" class="ghost sm" id="bitp-retry-btn">${ic("i-refresh")}重新连接</button>
      </div>`;
      const retryBtn = listEl.querySelector("#bitp-retry-btn");
      if (retryBtn) retryBtn.onclick = () => fetchProfiles(true);
    } else if (!decorated.length) {
      listEl.innerHTML = `<div class="pxp-empty">
        <span>未读取到比特浏览器窗口</span>
        <span class="mut" style="font-size:11px">请先在比特浏览器客户端创建窗口后点击刷新，或在下方手动粘贴窗口 ID。</span>
      </div>`;
    } else {
      const q = query.trim().toLowerCase();
      const sorted = decorated
        .filter(({ meta, bound }) => {
          if (filter === "available" && bound.boundSameOther) return false;
          if (q && !meta.searchHay.includes(q)) return false;
          return true;
        })
        .sort((a, b) => {
          const rank = x => (x.bound.boundSelf ? 0 : (x.bound.boundSameOther ? 2 : 1));
          return rank(a) - rank(b) || a.idx - b.idx;
        });

      if (!sorted.length) {
        listEl.innerHTML = `<div class="pxp-empty">
          <span>没有匹配「${esc(query.trim() || "本平台可用")}」的比特浏览器窗口</span>
          <button type="button" class="ghost sm" id="bitp-reset-flt">显示全部窗口 (${decorated.length})</button>
        </div>`;
        const rst = listEl.querySelector("#bitp-reset-flt");
        if (rst) rst.onclick = () => { filter = "all"; query = ""; if (searchInp) searchInp.value = ""; render(); };
      } else {
        listEl.innerHTML = sorted.map(({ meta, bound }) => {
          const isSel = meta.pid === selectedId && !bound.boundSameOther;
          const isDis = Boolean(bound.boundSameOther);
          const curBadge = bound.boundSelf ? `<span class="pill downloading bare">当前绑定</span>` : "";
          const sameBadge = bound.boundSameOther
            ? `<span class="pill bare" title="同平台已绑定账号：${esc(bound.boundSameOther.nickname)}">已绑 · ${esc(bound.boundSameOther.nickname)}</span>`
            : "";
          const otherBadge = bound.boundOtherPf.length
            ? `<span class="pill bare" title="已绑定其他平台：${esc(bound.boundOtherPf.map(b => `${(typeof PF_NAME !== "undefined" && PF_NAME[b.platform]) || b.platform}·${b.nickname}`).join("、"))}">跨平台(${bound.boundOtherPf.length})</span>`
            : "";
          const availBadge = !isDis ? `<span class="pill active bare">可用</span>` : "";
          const showSeq = meta.seq && !meta.title.includes(`#${meta.seq}`);
          const cls = ["pxp-item", "bitp-item", isSel ? "selected" : "", isDis ? "disabled-node bitp-disabled" : ""]
            .filter(Boolean).join(" ");
          return `<div class="${cls}" data-bitp-id="${esc(meta.pid)}" role="option" tabindex="${isDis ? "-1" : "0"}" aria-selected="${isSel ? "true" : "false"}" aria-disabled="${isDis ? "true" : "false"}">
            <div class="pxp-main">
              <span class="pxp-radio" aria-hidden="true"></span>
              <div class="pxp-copy">
                <div class="pxp-title-line">
                  ${showSeq ? `<span class="pxp-proto bitp-seq">#${esc(meta.seq)}</span>` : ""}
                  <span class="pxp-name" title="${esc(meta.title)}">${esc(meta.title)}</span>
                  ${meta.ipCountry ? `<span class="pxp-geo" title="${esc(meta.ipCountry)}">${esc(meta.ipCountry)}</span>` : ""}
                </div>
                <div class="pxp-sub-line" title="${esc(meta.pid)} · ${esc(meta.subText)}">${esc(meta.subText)}</div>
              </div>
            </div>
            <div class="pxp-badges">${curBadge}${sameBadge}${otherBadge}${availBadge}</div>
          </div>`;
        }).join("");

        listEl.querySelectorAll("[data-bitp-id]").forEach(row => {
          if (row.getAttribute("aria-disabled") === "true") return;
          const pick = () => {
            const pid = row.dataset.bitpId || "";
            const found = profiles.find(p => p.profile_id === pid);
            const m = found ? bitbrowserProfileDisplay(found) : null;
            selectedId = pid;
            selectedName = m ? m.saveName : "";
            if (manualIdInp) manualIdInp.value = selectedId;
            if (manualNameInp) manualNameInp.value = selectedName;
            render();
          };
          row.addEventListener("click", pick);
          row.addEventListener("keydown", ev => {
            if (ev.key === " " || ev.key === "Enter") { ev.preventDefault(); ev.stopPropagation(); pick(); }
          });
        });
      }
    }

    if (warnEl) {
      const picked = profiles.find(p => p.profile_id === selectedId);
      const geo = picked ? String(picked.ip_country || "").trim() : "";
      const isMainland = bitbrowserGeoLooksMainland(geo);
      let warnMsg = "";
      if (geo && domestic && isMainland === false) {
        warnMsg = `提示：该窗口上次记录出口地区为「${geo}」，国内平台（${pfName}）使用境外出口可能触发异地风控或验证码，请确认是否符合运营预期（不拦截启动）。`;
      } else if (geo && !domestic && isMainland === true) {
        warnMsg = `提示：该窗口上次记录出口地区为「${geo}」，海外平台（${pfName}）使用大陆出口可能无法直连，请确认窗口内代理设置（不拦截启动）。`;
      }
      warnEl.hidden = !warnMsg;
      warnEl.innerHTML = warnMsg
        ? `<div class="pxp-inline-warn">${ic("i-alert")}<span>${esc(warnMsg)}</span></div>`
        : "";
    }
    syncManualVisibility();
    emitSummary();
  };

  const fetchProfiles = async (force = false) => {
    if (loading || (loaded && !force)) return;
    loading = true;
    loadError = "";
    render();
    try {
      const res = await api("/api/external-browsers/bitbrowser/profiles?page=1&page_size=100");
      profiles = res.profiles || [];
      loaded = true;
      loadError = "";
      if (selectedId && !profiles.some(p => p.profile_id === selectedId)) {
        manualOpen = true;
      }
    } catch (err) {
      loadError = err.message || "连接失败";
      manualOpen = true;
    } finally {
      loading = false;
      render();
    }
  };

  container.querySelectorAll("[data-bitp-flt]").forEach(btn => {
    btn.addEventListener("click", () => { filter = btn.dataset.bitpFlt; render(); });
  });
  if (searchInp) {
    searchInp.addEventListener("input", () => { query = searchInp.value; render(); });
    searchInp.addEventListener("keydown", ev => { if (ev.key === "Enter") ev.preventDefault(); });
  }
  if (refreshBtn) refreshBtn.addEventListener("click", () => fetchProfiles(true));
  if (manualToggle) {
    manualToggle.addEventListener("click", () => {
      manualOpen = !manualOpen;
      syncManualVisibility();
      if (manualOpen) requestAnimationFrame(() => manualIdInp?.focus());
    });
  }
  if (manualIdInp) {
    manualIdInp.addEventListener("input", () => {
      selectedId = manualIdInp.value.trim();
      const found = profiles.find(p => p.profile_id === selectedId);
      if (found && manualNameInp && !manualNameInp.value.trim()) {
        selectedName = bitbrowserProfileDisplay(found).saveName;
      }
      render();
    });
  }
  if (manualNameInp) {
    manualNameInp.addEventListener("input", () => {
      selectedName = manualNameInp.value.trim();
    });
  }

  render();
  return {
    ensureLoaded: () => fetchProfiles(false),
    refresh: () => fetchProfiles(true),
    getValue() {
      const pid = String((manualIdInp ? manualIdInp.value : selectedId) || "").trim();
      const found = profiles.find(p => p.profile_id === pid);
      const customName = String((manualNameInp ? manualNameInp.value : selectedName) || "").trim();
      const resolvedName = customName || (found ? bitbrowserProfileDisplay(found).saveName : "");
      return { profileId: pid, profileName: resolvedName };
    },
    emitSummary,
  };
}
// 扫码前一体化环境与代理配置：将「选浏览器内核 + 指纹模式 + 选代理」合并为单步弹窗
async function preparePreLoginEnvironment({ platform = PLATFORM } = {}) {
  const pf = platform || "douyin";
  const domestic = isDomesticPlatform(pf);
  const isXhs = pf === "xhs";
  const pfName = (typeof PF_NAME !== "undefined" && PF_NAME[pf]) ? PF_NAME[pf] : pf;
  let catalog, opts = [];
  try {
    [catalog, opts] = await Promise.all([
      api("/api/browser-backends"),
      api("/api/proxies/options").catch(() => []),
    ]);
    preLoginBrowserCatalog = catalog;
  } catch (e) {
    toast("读取登录环境失败：" + e.message, "err");
    return null;
  }
  const backendOpts = browserChoiceOptions(catalog, { localOnly: false, includeBitbrowser: true });
  const initialRaw = browserChoiceParts(preLoginBrowserBackend).backend === "bitbrowser"
    ? "bitbrowser" : preLoginBrowserBackend;
  const initialBackend = initialRaw;
  const effectiveFor = val => {
    const parts = browserChoiceParts(val);
    return parts.backend === "default" ? catalog.default : parts.backend;
  };

  const result = await new Promise(resolve => {
    _uiResolve = resolve; _uiCancelVal = null;
    let fpMode = "auto";
    let latestSummary = "";
    const body = $("ui-body");
    body.innerHTML = `
      <div class="prelogin-section">
        <div class="prelogin-sec-head">
          <span class="prelogin-sec-title">${ic("i-monitor")}<span>浏览器内核与指纹隔离</span></span>
          <span class="pill ${domestic ? "bare" : "pending bare"}">${esc(pfName)} · ${domestic ? "国内平台" : "海外平台"}</span>
        </div>
        <select id="pl-backend" style="width:100%" aria-label="浏览器内核">
          ${backendOpts.map(o => `<option value="${esc(o.value)}"${o.value === initialBackend ? " selected" : ""}${o.disabled ? " disabled" : ""}>${esc(o.label)}</option>`).join("")}
        </select>
        <p class="prelogin-env-hint">${isXhs
          ? "单号推荐使用系统 Chrome/CDP 原生环境；同机多小红书号推荐 Fingerprint Chromium 或直接接管比特浏览器独立窗口。"
          : "扫码、Cookie 落地与后续任务共用同一独立 Profile，确保登录态与环境一致。"}</p>
        <p class="prelogin-env-hint" id="pl-compat-note" hidden style="color:var(--warn,#d97706)"></p>
        <div class="prelogin-fp-row" id="pl-fp-row" hidden>
          <div>
            <b>硬件与环境指纹</b>
            <span>默认按代理/本机出口 IP 自动匹配时区、语言与硬件种子，无需额外弹窗</span>
          </div>
          <div class="fp-segment" role="group" aria-label="指纹生成方式">
            <button type="button" class="active" data-pl-fp="auto">跟随出口 IP 自动</button>
            <button type="button" data-pl-fp="custom">下一步手动设置…</button>
          </div>
        </div>
      </div>
      <div class="prelogin-section" id="pl-bitbrowser-section" hidden style="margin-bottom:0">
        <div class="prelogin-sec-head">
          <span class="prelogin-sec-title">${ic("i-monitor")}<span>选择比特浏览器窗口</span></span>
          <span class="mut" style="font-size:11px">已登录窗口也可在「浏览器内核」免扫码导入</span>
        </div>
        <div id="pl-bitbrowser-mount"></div>
      </div>
      <div class="prelogin-section" id="pl-proxy-section" style="margin-bottom:0">
        <div class="prelogin-sec-head">
          <span class="prelogin-sec-title">${ic("i-globe")}<span>本次登录使用的代理</span></span>
          <span class="mut" style="font-size:11px">建议一号一独立代理防关联</span>
        </div>
        <div id="pl-proxy-mount"></div>
      </div>`;

    const backendSel = $("pl-backend");
    enhanceSelect(backendSel);
    const fpRow = $("pl-fp-row");
    const compatNoteEl = $("pl-compat-note");
    const bitSection = $("pl-bitbrowser-section");
    const proxySection = $("pl-proxy-section");

    const bitPicker = mountBitbrowserPickerControl($("pl-bitbrowser-mount"), {
      platform: pf,
      onSummary: text => {
        if (!_uiBusy && $("ui-feedback") && effectiveFor(backendSel.value) === "bitbrowser") {
          uiEditorNotice(text, false);
        }
      },
    });

    const selectedRuntimeFor = val => {
      const parts = browserChoiceParts(val);
      const runtimes = (catalog || {}).runtimes || [];
      if (effectiveFor(val) !== "fingerprint_chromium") return null;
      return runtimes.find(item => item.runtime_id === parts.runtimeId)
        || runtimes.find(item => item.is_default) || null;
    };
    const syncOkLabel = () => {
      const eff = effectiveFor(backendSel.value);
      const isFp = eff === "fingerprint_chromium";
      const isBit = eff === "bitbrowser";
      if (fpRow) fpRow.hidden = !isFp;
      if (bitSection) bitSection.hidden = !isBit;
      if (proxySection) proxySection.hidden = isBit;
      if (isBit) bitPicker.ensureLoaded();
      if (compatNoteEl) {
        const rt = selectedRuntimeFor(backendSel.value);
        const note = rt && rt.compat_note ? String(rt.compat_note) : "";
        compatNoteEl.textContent = note;
        compatNoteEl.hidden = !note;
      }
      if (!_uiBusy && $("ui-feedback")) {
        if (isBit) {
          bitPicker.emitSummary();
        } else if (latestSummary) {
          uiEditorNotice(latestSummary, false);
        }
      }
      const okBtn = $("ui-ok");
      if (okBtn && !_uiBusy) {
        const nextTxt = (isFp && fpMode === "custom")
          ? "下一步：配置指纹"
          : (isBit ? "启动比特浏览器并登录" : "开始扫码登录");
        okBtn.innerHTML = `<svg aria-hidden="true"><use href="#${(isFp && fpMode === "custom") ? "i-fingerprint" : "i-qr"}"/></svg>${esc(nextTxt)}`;
      }
    };
    backendSel.addEventListener("change", syncOkLabel);
    if (fpRow) {
      fpRow.querySelectorAll("[data-pl-fp]").forEach(btn => {
        btn.addEventListener("click", () => {
          fpMode = btn.dataset.plFp;
          fpRow.querySelectorAll("[data-pl-fp]").forEach(b => b.classList.toggle("active", b === btn));
          syncOkLabel();
        });
      });
    }

    const picker = mountProxyPickerControl($("pl-proxy-mount"), {
      opts,
      platform: pf,
      isAccountEdit: false,
      onSummary: text => {
        latestSummary = text;
        if (!_uiBusy && $("ui-feedback") && effectiveFor(backendSel.value) !== "bitbrowser") {
          uiEditorNotice(text, false);
        }
      },
    });

    _uiGetVal = () => {
      const eff = effectiveFor(backendSel.value);
      let resolvedBackend = backendSel.value;
      let bitId = "";
      if (eff === "bitbrowser") {
        const picked = bitPicker.getValue();
        bitId = picked.profileId;
        resolvedBackend = `bitbrowser::${picked.profileId}::${picked.profileName}`;
      }
      return {
        browserBackend: resolvedBackend,
        isBitBrowser: eff === "bitbrowser",
        bitId,
        fpMode: eff === "fingerprint_chromium" ? fpMode : "off",
        choice: eff === "bitbrowser" ? { proxy: "", mode: "direct" } : picker.getValue(),
      };
    };
    _uiOpen(
      `配置扫码登录环境 · ${pfName}`,
      domestic
        ? "一次确认浏览器内核与独立代理即可直接弹出扫码窗口。"
        : "海外平台建议绑定境外独立代理，确认后直接打开独立登录窗口。",
      {
        okText: "开始扫码登录",
        wide: true,
        icon: "i-qr",
        busyText: "准备中",
        noticeText: latestSummary,
        submit: async payload => {
          if (payload.isBitBrowser) {
            if (!payload.bitId) {
              throw new Error("请先选择一个比特浏览器窗口或手动输入窗口 ID");
            }
            return;
          }
          await picker.validateAndCommitCustom(payload.choice);
        },
      },
    );
    syncOkLabel();
  });

  if (!result) return null;
  preLoginBrowserBackend = result.isBitBrowser ? "bitbrowser" : result.browserBackend;
  if (!result.isBitBrowser) notifyProxyChoiceRisk(result.choice, pf);
  let fingerprint = "";
  if (result.fpMode === "custom") {
    fingerprint = await configurePreLoginFingerprint(result.browserBackend, pf);
    if (fingerprint === null) return null;
  }
  return {
    browserBackend: result.browserBackend,
    proxy: result.choice.proxy,
    fingerprint,
  };
}
function loginStartUrl(path, proxy, browserBackend) {
  const choice = browserChoiceParts(browserBackend);
  let url = path + "?proxy=" + encodeURIComponent(choice.backend === "bitbrowser" ? "" : proxy)
    + "&browser_backend=" + encodeURIComponent(choice.backend)
    + "&browser_runtime_id=" + encodeURIComponent(choice.runtimeId);
  if (choice.backend === "bitbrowser" && choice.externalProfileId) {
    url += "&external_profile_id=" + encodeURIComponent(choice.externalProfileId)
      + "&external_profile_name=" + encodeURIComponent(choice.externalProfileName || "");
  }
  return url;
}
function loginStartOptions(fingerprint) {
  if (!fingerprint || typeof fingerprint !== "object") return { method: "POST" };
  return {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(fingerprint),
  };
}
async function startLogin() {
  const session = await preparePreLoginEnvironment({ platform: "douyin" });
  if (!session) return;
  const { browserBackend, proxy, fingerprint } = session;
  $("cookiebox").style.display = "none";
  $("qrbox").style.display = "block";
  $("qrstatus").textContent = "正在打开浏览器窗口…";
  try {
    const res = await api(loginStartUrl("/api/login/browser/start", proxy, browserBackend), loginStartOptions(fingerprint));
    $("qrstatus").innerHTML = `${ic("i-eye")} <b>浏览器窗口已打开</b>，请在该窗口点击「登录」并使用抖音 App 扫码。<br>完成后这里会自动刷新。`;
    pollLogin(res.task_id);
  } catch (e) { $("qrstatus").textContent = "启动失败: " + e.message; toast("登录启动失败:" + e.message, "err"); }
}
function loginEnvironmentText(env) {
  if (!env || !env.backend_label) return "";
  let text = env.backend_label;
  if (env.runtime_version && !text.includes(env.runtime_version)) text += " · " + env.runtime_version;
  text += env.browser === "bitbrowser"
    ? " · 窗口独立代理/指纹"
    : (env.has_proxy ? " · 账号代理" : " · 本机直连");
  if (env.fallback_reason) text += "（" + env.fallback_reason + "）";
  return text;
}
function pollLogin(tid) {
  clearInterval(qrTimer);
  clearTimeout(qrTimer);
  let accountShown = false;
  const tick = async () => {
    try {
      const res = await api("/api/login/browser/poll?task_id=" + tid);
      const envText = loginEnvironmentText(res.environment);
      const pxWarn = res.warning || res.environment?.proxy_warning || "";
      const warnHtml = pxWarn ? `<div style="margin-top:6px;color:var(--warn);font-size:12px">⚠️ ${esc(pxWarn)}</div>` : "";
      if (res.status === "opening") {
        const label = envText ? ` · <b>${esc(envText)}</b>` : "";
        $("qrstatus").innerHTML = `${ic("i-refresh")} 正在启动浏览器窗口${label}<br>${esc(res.hint || "正在拉起独立窗口，请稍候…")}${warnHtml}`;
      } else if (res.status === "waiting" && envText) {
        $("qrstatus").innerHTML = `${ic("i-eye")} 浏览器已打开 · <b>${esc(envText)}</b><br>请在可见窗口完成登录。${warnHtml}`;
      }
      if (res.status === "verification") {
        $("qrstatus").innerHTML = `${ic("i-info")} <b>需要完成一次设备安全验证</b><br>${esc(res.hint || "请扫描浏览器中的验证二维码，验证通过后会自动继续登录。")}${warnHtml}`;
      } else if (res.status === "persisted") {
        $("qrstatus").textContent = "扫码已确认，正在校验登录态并同步账号资料…";
        if (!accountShown) {
          accountShown = true;
          toast("扫码已确认，正在校验登录态", "info");
          refreshAccounts();
        }
      } else if (res.status === "confirmed") {
        clearTimeout(qrTimer);
        if (res.profile_status === "invalid") {
          $("qrstatus").textContent = "登录校验未通过，请重新扫码";
          toast((PF_NAME[PLATFORM] || "账号") + "登录校验未通过，请重新扫码", "err");
        } else {
          const suffix = ["error", "deferred"].includes(res.profile_status) ? "（资料可稍后刷新）" : "";
          $("qrstatus").textContent = "登录成功 ✓ " + (res.nickname || "") + suffix;
          toast("登录成功 " + (res.nickname || "") + suffix, res.profile_status === "error" ? "info" : "ok");
          if (pxWarn) setTimeout(() => toast("⚠️ " + pxWarn, "info", 6500), 350);
          setTimeout(() => { $("qrbox").style.display = "none"; }, 650);
        }
        refreshAccounts();
        return;
      } else if (res.status === "expired") {
        clearTimeout(qrTimer); $("qrstatus").textContent = "超时未登录,请重试"; toast("二维码超时,请重试", "err");
        return;
      } else if (res.status === "error") {
        clearTimeout(qrTimer); $("qrstatus").textContent = "出错: " + (res.error || ""); toast("登录出错:" + (res.error || ""), "err");
        return;
      }
      qrTimer = setTimeout(tick, 600);
    } catch (e) { clearTimeout(qrTimer); $("qrstatus").textContent = e.message; }
  };
  tick();
}

// ─── 创作者登录(自有账号评论模式用) ───
async function startCreatorLogin() {
  const session = await preparePreLoginEnvironment({ platform: "douyin" });
  if (!session) return;
  const { browserBackend, proxy, fingerprint } = session;
  $("cookiebox").style.display = "none";
  $("qrbox").style.display = "block";
  $("qrstatus").textContent = "正在打开创作中心窗口…";
  try {
    const res = await api(loginStartUrl("/api/login/creator/start", proxy, browserBackend), loginStartOptions(fingerprint));
    $("qrstatus").innerHTML = `${ic("i-eye")} <b>创作中心窗口已打开</b>，请在该窗口扫码登录抖音账号。<br>此登录态也可用于公开抓取。`;
    pollLogin(res.task_id);
  } catch (e) { $("qrstatus").textContent = "启动失败: " + e.message; toast("创作者登录启动失败:" + e.message, "err"); }
}

// ─── 小红书扫码登录 ───
async function startXhsLogin() {
  const session = await preparePreLoginEnvironment({ platform: "xhs" });
  if (!session) return;
  const { browserBackend, proxy, fingerprint } = session;
  $("cookiebox").style.display = "none";
  $("qrbox").style.display = "block";
  $("qrstatus").textContent = "正在打开小红书窗口…";
  try {
    const res = await api(loginStartUrl("/api/login/xhs/start", proxy, browserBackend), loginStartOptions(fingerprint));
    if (res.reused) {
      $("qrstatus").innerHTML = `${ic("i-eye")} <b>已有小红书扫码窗口</b>，已尝试切换到前台，请直接在该窗口继续。`;
      toast("已有扫码窗口，已切换到前台", "info");
    } else if (browserChoiceParts(browserBackend).backend === "bitbrowser") {
      $("qrstatus").innerHTML = `${ic("i-refresh")} <b>正在调用比特浏览器打开窗口…</b><br>首次启动新内核或代理测速可能需要 10~90 秒，窗口拉起后会自动打开小红书页面。`;
    } else {
      $("qrstatus").innerHTML = `${ic("i-refresh")} <b>正在启动小红书登录窗口…</b><br>窗口弹出后请在页面中点击「登录」并使用小红书 App 扫码。`;
    }
    pollLogin(res.task_id);
  } catch (e) { $("qrstatus").textContent = "启动失败: " + e.message; toast("小红书登录启动失败:" + e.message, "err"); }
}

// ─── 小红书创作者登录(发布用) ───
async function startXhsCreatorLogin() {
  const session = await preparePreLoginEnvironment({ platform: "xhs" });
  if (!session) return;
  const { browserBackend, proxy, fingerprint } = session;
  $("cookiebox").style.display = "none";
  $("qrbox").style.display = "block";
  $("qrstatus").textContent = "正在打开小红书创作平台窗口…";
  try {
    const res = await api(loginStartUrl("/api/login/xhs-creator/start", proxy, browserBackend), loginStartOptions(fingerprint));
    if (res.reused) {
      $("qrstatus").innerHTML = `${ic("i-eye")} <b>已有小红书创作平台扫码窗口</b>，已尝试切换到前台，请直接在该窗口继续。`;
      toast("已有创作者扫码窗口，已切换到前台", "info");
    } else {
      $("qrstatus").innerHTML = `${ic("i-eye")} <b>小红书创作平台窗口已打开</b>，请扫码登录，此登录态用于发布。<br>登录成功后请稍等片刻再关闭窗口。`;
    }
    pollLogin(res.task_id);
  } catch (e) { $("qrstatus").textContent = "启动失败: " + e.message; toast("创作者登录启动失败:" + e.message, "err"); }
}

// ─── 快手扫码登录 ───
async function startKsLogin() {
  const session = await preparePreLoginEnvironment({ platform: "kuaishou" });
  if (!session) return;
  const { browserBackend, proxy, fingerprint } = session;
  $("cookiebox").style.display = "none";
  $("qrbox").style.display = "block";
  $("qrstatus").textContent = "正在打开快手窗口…";
  try {
    const res = await api(loginStartUrl("/api/login/kuaishou/start", proxy, browserBackend), loginStartOptions(fingerprint));
    $("qrstatus").innerHTML = `${ic("i-eye")} <b>快手扫码窗口已打开</b>，登录二维码会自动弹出，请使用快手 App 扫码。<br>完成后这里会自动识别并刷新资料。`;
    pollLogin(res.task_id);
  } catch (e) { $("qrstatus").textContent = "启动失败: " + e.message; toast("快手登录启动失败:" + e.message, "err"); }
}

// ─── 快手创作者登录(发布用) ───
async function startKsCreatorLogin() {
  const session = await preparePreLoginEnvironment({ platform: "kuaishou" });
  if (!session) return;
  const { browserBackend, proxy, fingerprint } = session;
  $("cookiebox").style.display = "none";
  $("qrbox").style.display = "block";
  $("qrstatus").textContent = "正在打开快手创作平台窗口…";
  try {
    const res = await api(loginStartUrl("/api/login/kuaishou-creator/start", proxy, browserBackend), loginStartOptions(fingerprint));
    $("qrstatus").innerHTML = `${ic("i-eye")} <b>快手创作平台窗口已打开</b>。普通快手扫码登录已可同时用于发布；仅在创作平台仍提示登录时使用此备用入口。`;
    pollLogin(res.task_id);
  } catch (e) { $("qrstatus").textContent = "启动失败: " + e.message; toast("创作者登录启动失败:" + e.message, "err"); }
}

// ─── 视频号扫码登录(读取/发布共用,微信扫码) ───
async function startChannelsLogin() {
  const session = await preparePreLoginEnvironment({ platform: "shipinhao" });
  if (!session) return;
  const { browserBackend, proxy, fingerprint } = session;
  $("cookiebox").style.display = "none";
  $("qrbox").style.display = "block";
  $("qrstatus").textContent = "正在打开视频号助手窗口…";
  try {
    const res = await api(loginStartUrl("/api/login/shipinhao/start", proxy, browserBackend), loginStartOptions(fingerprint));
    $("qrstatus").innerHTML = `${ic("i-eye")} <b>视频号助手窗口已打开</b>，请使用微信扫码登录，读取和发布共用此登录态。<br>登录成功后请稍等片刻再关闭窗口。`;
    pollLogin(res.task_id);
  } catch (e) { $("qrstatus").textContent = "启动失败: " + e.message; toast("视频号登录启动失败:" + e.message, "err"); }
}

// ─── TikTok Web 登录（读取、采集和写操作共用） ───
async function startTikTokLogin() {
  const session = await preparePreLoginEnvironment({ platform: "tiktok" });
  if (!session) return;
  const { browserBackend, proxy, fingerprint } = session;
  $("cookiebox").style.display = "none";
  $("qrbox").style.display = "block";
  $("qrstatus").textContent = "正在打开 TikTok 窗口…";
  try {
    const res = await api(loginStartUrl("/api/login/tiktok/start", proxy, browserBackend), loginStartOptions(fingerprint));
    $("qrstatus").innerHTML = `${ic("i-eye")} <b>TikTok Web 窗口已打开</b>，请在该窗口完成登录。<br>登录成功后，此账号 Profile 会用于页面动态签名、批量采集、关注、私信和评论。`;
    pollLogin(res.task_id);
  } catch (e) { $("qrstatus").textContent = "启动失败: " + e.message; toast("TikTok 登录启动失败:" + e.message, "err"); }
}

// ─── 哔哩哔哩扫码登录（读取、创作中心与写操作共用） ───
async function startBilibiliLogin() {
  const session = await preparePreLoginEnvironment({ platform: "bilibili" });
  if (!session) return;
  const { browserBackend, proxy, fingerprint } = session;
  $("cookiebox").style.display = "none";
  $("qrbox").style.display = "block";
  $("qrstatus").textContent = "正在打开哔哩哔哩窗口…";
  try {
    const res = await api(loginStartUrl("/api/login/bilibili/start", proxy, browserBackend), loginStartOptions(fingerprint));
    $("qrstatus").innerHTML = `${ic("i-eye")} <b>哔哩哔哩窗口已打开</b>，请使用哔哩哔哩 App 扫码完成登录。<br>登录成功后会自动同步创作中心会话，可用于采集、弹幕、互动与投稿。`;
    pollLogin(res.task_id);
  } catch (e) { $("qrstatus").textContent = "启动失败: " + e.message; toast("哔哩哔哩登录启动失败:" + e.message, "err"); }
}

// ─── 海外小红书（Rednote）登录 ───
async function startRednoteLogin() {
  const session = await preparePreLoginEnvironment({ platform: "rednote" });
  if (!session) return;
  const { browserBackend, proxy, fingerprint } = session;
  $("cookiebox").style.display = "none";
  $("qrbox").style.display = "block";
  $("qrstatus").textContent = "正在打开海外小红书（www.rednote.com）窗口…";
  try {
    const res = await api(loginStartUrl("/api/login/rednote/start", proxy, browserBackend), loginStartOptions(fingerprint));
    $("qrstatus").innerHTML = `${ic("i-eye")} <b>海外小红书（www.rednote.com）窗口已打开</b>，请使用 Rednote / 小红书海外版扫码或网页登录。<br>会话严格隔离在 <code>.rednote.com</code> 域，绝不混用国内小红书 Cookie。`;
    pollLogin(res.task_id);
  } catch (e) { $("qrstatus").textContent = "启动失败: " + e.message; toast("海外小红书登录启动失败:" + e.message, "err"); }
}

async function startRednoteCreatorLogin() {
  const session = await preparePreLoginEnvironment({ platform: "rednote" });
  if (!session) return;
  const { browserBackend, proxy, fingerprint } = session;
  $("cookiebox").style.display = "none";
  $("qrbox").style.display = "block";
  $("qrstatus").textContent = "正在打开海外小红书创作服务平台（creator.rednote.com）窗口…";
  try {
    const res = await api(loginStartUrl("/api/login/rednote-creator/start", proxy, browserBackend), loginStartOptions(fingerprint));
    $("qrstatus").innerHTML = `${ic("i-eye")} <b>海外小红书创作平台（creator.rednote.com）窗口已打开</b>，请完成创作者扫码登录，用于图文/视频笔记发布与作品管理。`;
    pollLogin(res.task_id);
  } catch (e) { $("qrstatus").textContent = "启动失败: " + e.message; toast("创作者登录启动失败:" + e.message, "err"); }
}

// ─── Instagram 独立浏览器登录（Mobile API 与 Web 端共用会话） ───
async function startInstagramLogin() {
  const session = await preparePreLoginEnvironment({ platform: "instagram" });
  if (!session) return;
  const { browserBackend, proxy, fingerprint } = session;
  $("cookiebox").style.display = "none";
  $("qrbox").style.display = "block";
  $("qrstatus").textContent = "正在打开 Instagram 窗口…";
  try {
    const res = await api(loginStartUrl("/api/login/instagram/start", proxy, browserBackend), loginStartOptions(fingerprint));
    $("qrstatus").innerHTML = `${ic("i-eye")} <b>Instagram 窗口已打开</b>，请在该窗口完成登录（含两步验证/TOTP）。<br>登录成功后会自动同步 <code>sessionid</code> 与令牌，支持采集、互动、私信与发布。`;
    pollLogin(res.task_id);
  } catch (e) { $("qrstatus").textContent = "启动失败: " + e.message; toast("Instagram 登录启动失败:" + e.message, "err"); }
}

// ─── Twitter (X) 独立浏览器登录（Web 与 Syndication/REST 共用会话） ───
async function startTwitterLogin() {
  const session = await preparePreLoginEnvironment({ platform: "twitter" });
  if (!session) return;
  const { browserBackend, proxy, fingerprint } = session;
  $("cookiebox").style.display = "none";
  $("qrbox").style.display = "block";
  $("qrstatus").textContent = "正在打开 X (Twitter) 登录窗口…";
  try {
    const res = await api(loginStartUrl("/api/login/twitter/start", proxy, browserBackend), loginStartOptions(fingerprint));
    $("qrstatus").innerHTML = `${ic("i-eye")} <b>X (Twitter) 窗口已打开</b>，请在该窗口完成账号登录（含两步验证/TOTP）。<br>登录成功后会自动同步 <code>auth_token</code> 与 <code>ct0</code>，支持采集、互动、私信与发推。`;
    pollLogin(res.task_id);
  } catch (e) { $("qrstatus").textContent = "启动失败: " + e.message; toast("Twitter 登录启动失败:" + e.message, "err"); }
}

// ─── Facebook 独立浏览器登录（含个人号与公共主页 Profile+ 会话） ───
async function startFacebookLogin() {
  const session = await preparePreLoginEnvironment({ platform: "facebook" });
  if (!session) return;
  const { browserBackend, proxy, fingerprint } = session;
  $("cookiebox").style.display = "none";
  $("qrbox").style.display = "block";
  $("qrstatus").textContent = "正在打开 Facebook 登录窗口…";
  try {
    const res = await api(loginStartUrl("/api/login/facebook/start", proxy, browserBackend), loginStartOptions(fingerprint));
    $("qrstatus").innerHTML = `${ic("i-eye")} <b>Facebook 窗口已打开</b>，请在该窗口完成账号登录及安全验证/2FA。<br>登录成功后会自动同步 <code>c_user</code> 与 <code>xs</code>，支持采集、公共主页/群组发布、多表情互动与 Messenger 私信。`;
    pollLogin(res.task_id);
  } catch (e) { $("qrstatus").textContent = "启动失败: " + e.message; toast("Facebook 登录启动失败:" + e.message, "err"); }
}

// ─── YouTube 独立浏览器登录（含 Google 账户与品牌频道会话） ───
async function startYouTubeLogin() {
  const session = await preparePreLoginEnvironment({ platform: "youtube" });
  if (!session) return;
  const { browserBackend, proxy, fingerprint } = session;
  $("cookiebox").style.display = "none";
  $("qrbox").style.display = "block";
  $("qrstatus").textContent = "正在打开 YouTube / Google 登录窗口…";
  try {
    const res = await api(loginStartUrl("/api/login/youtube/start", proxy, browserBackend), loginStartOptions(fingerprint));
    $("qrstatus").innerHTML = `${ic("i-eye")} <b>YouTube 窗口已打开</b>，请在该窗口完成 Google 账号登录及两步验证/通行密钥。<br>登录成功后会自动同步 <code>SAPISID</code> / <code>SID</code> 会话，支持频道采集、视频下载、Studio 上传发布、多频道切换与互动养号。`;
    pollLogin(res.task_id);
  } catch (e) { $("qrstatus").textContent = "启动失败: " + e.message; toast("YouTube 登录启动失败:" + e.message, "err"); }
}

// ─── Cookie 登录 ───
function toggleCookie() {
  $("qrbox").style.display = "none";
  clearInterval(qrTimer);
  const b = $("cookiebox");
  b.style.display = b.style.display === "none" ? "block" : "none";
}
async function saveCookie() {
  const cookie = $("ck-val").value.trim();
  if (!cookie) { toast("请先粘贴 Cookie", "err"); return; }
  try {
    const res = await api("/api/login/cookie", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cookie, nickname: $("ck-nick").value.trim(), platform: PLATFORM }),
    });
    $("ck-val").value = ""; $("cookiebox").style.display = "none";
    if (res && res.warning) toast(`账号已保存(${res.nickname || ""})，但状态异常：${res.warning}`, "err");
    else toast((PLATFORM === "twitter" || PLATFORM === "facebook" || PLATFORM === "youtube") && res && res.nickname ? `Cookie 已导入：${res.nickname}` : "Cookie 已保存", "ok");
    if (res && res.proxy_warning) setTimeout(() => toast("⚠️ " + res.proxy_warning, "info", 6500), 300);
    refreshAccounts();
  } catch (e) { toast("保存失败:" + e.message, "err"); }
}

// 05-accounts.js — 账号列表渲染、环境指纹编辑、浏览器内核目录与账号级操作。
// ─── 账号 ───
let ACCOUNTS = [], ALL_ACCOUNTS = [];
function findAnyAccount(id) {
  const num = Number(id);
  return ALL_ACCOUNTS.find(x => Number(x.id) === num) || ACCOUNTS.find(x => Number(x.id) === num);
}
let BROWSER_RUNTIMES = [];
let BROWSER_RUNTIME_ROOT = "";
let MONITORS = [], WATCHES = [], CONTENTS = [];
let COLLECTION_JOBS = [], COLLECTION_JOB_ID = 0, COLLECTION_PAGE = 1;
let COLLECTION_COMMENT_CONTENT_ID = 0, COLLECTION_COMMENT_PAGE = 1;
let COLLECTION_COMMENT_TIMER = null, COLLECTION_COMMENT_REQUEST = 0;
let DANMAKU_WATCHES = [];
let CHANNELS = [], PUBLISH_TASKS = [], WEBHOOKS = [], WEBHOOK_EDIT_ID = 0;
let CONTENT_SRC = "", CONTENT_GROUP = "", CONTENT_TAG = "";
const CONTENT_SOURCE_CACHE = new Map();
let CONTENT_RENDER_SCOPE = "";
const WATCH_RECORD_STATE = { comment: { cache: new Map(), scope: "" }, danmaku: { cache: new Map(), scope: "" } };
let COMMENT_SRC = "", COMMENT_GROUP = "", COMMENT_TAG = "";
let DANMAKU_SRC = "";
let CONTENT_PAGE = 1, CONTENT_PAGE_SIZE = 10, CONTENT_TOTAL = 0;
let COMMENT_PAGE = 1, COMMENT_PAGE_SIZE = 10, COMMENT_TOTAL = 0;
let DANMAKU_PAGE = 1, DANMAKU_PAGE_SIZE = 10, DANMAKU_TOTAL = 0;
function parseTags(raw) {
  const seen = new Set();
  return String(raw || "").split(/[,，、;；\s]+/).map(x => x.trim()).filter(x => {
    const key = x.toLocaleLowerCase();
    if (!x || seen.has(key)) return false;
    seen.add(key); return true;
  }).slice(0, 12);
}
function parseDanmakuKeywords(raw) {
  const seen = new Set();
  return String(raw || "").split(/[,，、;；\n]+/).map(x => x.trim()).filter(x => {
    const key = x.toLocaleLowerCase();
    if (!x || seen.has(key)) return false;
    seen.add(key); return true;
  }).slice(0, 12);
}
function parseDownloadKeywords(raw) {
  const seen = new Set();
  return String(raw || "").split(/[,，、;；\n]+/).map(x => x.trim()).filter(x => {
    const key = x.toLocaleLowerCase();
    if (!x || seen.has(key)) return false;
    seen.add(key); return true;
  }).slice(0, 30);
}
function itemTags(item) { return Array.isArray(item && item.tags) ? item.tags : []; }
let OPEN_META_COMBO = null;
function metaCatalog(kind) {
  // 两类监控共享当前平台的分类词库；切换平台后不会带入其他平台的数据。
  const items = [...MONITORS, ...WATCHES, ...DANMAKU_WATCHES].filter(item => item.platform === PLATFORM);
  const values = kind === "group"
    ? items.map(item => item.group_name)
    : items.flatMap(itemTags);
  return [...new Set(values.filter(Boolean))]
    .sort((a, b) => a.localeCompare(b, "zh-CN"));
}
function getMetaValue(id) {
  const input = typeof id === "string" ? $(id) : id;
  if (!input) return "";
  if (input._metaControl) return input._metaControl.value();
  return input.value || "";
}
function setMetaValue(id, value) {
  const input = typeof id === "string" ? $(id) : id;
  if (!input) return;
  if (input._metaControl) input._metaControl.set(value);
  else input.value = value || "";
}
function enhanceMetaControl(input, kind) {
  if (!input || input._metaControl) return;
  kind = kind || input.dataset.metaCombo || "group";
  const initial = input.value || "";
  const wrap = document.createElement("div");
  wrap.className = "meta-combo";
  input.parentNode.insertBefore(wrap, input);
  wrap.appendChild(input);
  input.type = "hidden";

  const box = document.createElement("div");
  box.className = "meta-combo-box";
  const query = document.createElement("input");
  query.type = "text";
  query.className = "meta-combo-query";
  query.autocomplete = "off";
  query.maxLength = kind === "group" ? 40 : 24;
  query.placeholder = input.getAttribute("placeholder") || (kind === "group" ? "选择或输入新分组" : "选择或输入新标签");
  query.setAttribute("aria-label", kind === "group" ? "选择或新建分组" : "选择或新建标签");
  const arrow = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  arrow.setAttribute("class", "meta-combo-arr");
  arrow.setAttribute("viewBox", "0 0 24 24");
  arrow.setAttribute("fill", "none");
  arrow.setAttribute("stroke", "currentColor");
  arrow.setAttribute("stroke-width", "2");
  arrow.innerHTML = '<path d="m6 9 6 6 6-6"/>';
  const panel = document.createElement("div");
  panel.className = "meta-combo-panel";
  panel.hidden = true;
  panel.setAttribute("role", "listbox");
  if (kind === "tags") panel.setAttribute("aria-multiselectable", "true");
  box.appendChild(query);
  wrap.appendChild(box);
  wrap.appendChild(arrow);
  wrap.appendChild(panel);

  let selected = kind === "tags" ? parseTags(initial) : String(initial || "").trim();
  function syncHidden() {
    input.value = kind === "tags" ? selected.join(",") : selected;
  }
  function renderTokens() {
    box.querySelectorAll(".meta-token").forEach(node => node.remove());
    if (kind !== "tags") return;
    selected.forEach(tag => {
      const chip = document.createElement("span");
      chip.className = "meta-token";
      const label = document.createElement("span");
      label.textContent = tag;
      const remove = document.createElement("button");
      remove.type = "button";
      remove.textContent = "×";
      remove.setAttribute("aria-label", "移除标签 " + tag);
      remove.addEventListener("click", event => {
        event.stopPropagation();
        selected = selected.filter(value => value !== tag);
        syncHidden(); renderTokens(); renderPanel();
        input.dispatchEvent(new Event("change", { bubbles: true }));
      });
      chip.append(label, remove);
      box.insertBefore(chip, query);
    });
  }
  function choose(value, create = false) {
    value = String(value || "").trim().slice(0, kind === "group" ? 40 : 24);
    if (kind === "group") {
      selected = value;
      query.value = value;
      syncHidden();
      close();
    } else if (value) {
      selected = selected.includes(value)
        ? selected.filter(item => item !== value)
        : [...selected, value].slice(0, 12);
      query.value = "";
      syncHidden(); renderTokens(); renderPanel();
      query.focus();
    }
    input.dispatchEvent(new Event("change", { bubbles: true }));
  }
  function addOption(value, label, { isSelected = false, create = false, clear = false } = {}) {
    const option = document.createElement("button");
    option.type = "button";
    option.className = "meta-combo-opt" + (isSelected ? " selected" : "") + (create ? " create" : "");
    option.setAttribute("role", "option");
    option.setAttribute("aria-selected", isSelected ? "true" : "false");
    const mark = document.createElement("span");
    mark.className = "mark";
    mark.textContent = clear ? "×" : create ? "+" : isSelected ? "✓" : "";
    const text = document.createElement("span");
    text.textContent = label;
    option.append(mark, text);
    option.addEventListener("mousedown", event => event.preventDefault());
    option.addEventListener("click", () => choose(value, create));
    panel.appendChild(option);
  }
  function renderPanel() {
    panel.innerHTML = "";
    const rawQuery = query.value.trim();
    const needle = (kind === "group" && rawQuery === selected)
      ? "" : rawQuery.toLocaleLowerCase();
    let values = metaCatalog(kind);
    if (kind === "tags") values = [...new Set([...selected, ...values])];
    values = values.filter(value => !needle || value.toLocaleLowerCase().includes(needle));
    if (kind === "group" && !needle && selected) {
      addOption("", "不设置分组", { clear: true });
    }
    values.forEach(value => addOption(value, value, {
      isSelected: kind === "group" ? selected === value : selected.includes(value),
    }));
    const raw = rawQuery;
    const exact = metaCatalog(kind).some(value => value.toLocaleLowerCase() === raw.toLocaleLowerCase());
    if (raw && !exact && (kind === "group" ? raw !== selected : !selected.includes(raw))) {
      addOption(raw, `新建${kind === "group" ? "分组" : "标签"}“${raw}”`, { create: true });
    }
    if (!panel.children.length) {
      const empty = document.createElement("div");
      empty.className = "meta-combo-empty";
      empty.textContent = `暂无可选${kind === "group" ? "分组" : "标签"}，输入名称即可新建`;
      panel.appendChild(empty);
    }
  }
  function open() {
    if (OPEN_META_COMBO && OPEN_META_COMBO !== control) OPEN_META_COMBO.close();
    OPEN_META_COMBO = control;
    renderPanel();
    panel.hidden = false;
    wrap.classList.add("open");
  }
  function close() {
    panel.hidden = true;
    wrap.classList.remove("open");
    if (OPEN_META_COMBO === control) OPEN_META_COMBO = null;
  }
  function commit() {
    const raw = query.value.trim();
    if (kind === "tags" && raw) {
      const tag = raw.slice(0, 24);
      if (!selected.includes(tag) && selected.length < 12) selected.push(tag);
      query.value = "";
      syncHidden(); renderTokens();
      input.dispatchEvent(new Event("change", { bubbles: true }));
    }
    else if (kind === "group") {
      selected = raw.slice(0, 40);
      syncHidden();
    }
  }
  const control = {
    close,
    value() { commit(); return input.value || ""; },
    set(value) {
      selected = kind === "tags" ? parseTags(value) : String(value || "").trim().slice(0, 40);
      query.value = kind === "group" ? selected : "";
      syncHidden(); renderTokens();
      if (!panel.hidden) renderPanel();
    },
  };
  input._metaControl = control;
  query.addEventListener("focus", open);
  query.addEventListener("input", () => {
    if (kind === "group") {
      selected = query.value.trim().slice(0, 40);
      syncHidden();
    } else if (/[,，、;；]$/.test(query.value)) {
      parseTags(query.value).forEach(tag => {
        if (!selected.includes(tag) && selected.length < 12) selected.push(tag);
      });
      query.value = ""; syncHidden(); renderTokens();
    }
    open();
  });
  query.addEventListener("keydown", event => {
    if (event.key === "Enter") {
      event.preventDefault(); event.stopPropagation();
      const raw = query.value.trim();
      if (raw) choose(raw, true);
      else if (kind === "group") close();
    } else if (event.key === "Backspace" && kind === "tags" && !query.value && selected.length) {
      selected.pop(); syncHidden(); renderTokens(); renderPanel();
    } else if (event.key === "Escape") {
      close();
    }
  });
  box.addEventListener("mousedown", event => {
    if (event.target !== query && !event.target.closest(".meta-token button")) {
      event.preventDefault(); query.focus(); open();
    }
  });
  if (input.id) {
    const label = document.querySelector(`label[for="${input.id}"]`);
    if (label) label.addEventListener("click", event => {
      event.preventDefault(); query.focus(); open();
    });
  }
  control.set(initial);
}
function enhanceAllMetaControls(root) {
  (root || document).querySelectorAll("input[data-meta-combo]").forEach(input =>
    enhanceMetaControl(input, input.dataset.metaCombo));
}
document.addEventListener("mousedown", event => {
  if (OPEN_META_COMBO && !event.target.closest(".meta-combo")) OPEN_META_COMBO.close();
}, true);
function monitorBaseName(t) { return t.target_kind === "keyword" ? "#" + t.keyword : (t.nickname || (t.sec_uid || "").slice(0, 12)); }
function watchBaseName(w) { return w.title || w.aweme_id || (w.sec_uid || "").slice(0, 12); }
function monitorName(t) { const base = monitorBaseName(t); return t.alias ? `${t.alias} · ${base}` : base; }
function watchName(w) { const base = watchBaseName(w); return w.alias ? `${w.alias} · ${base}` : base; }
function monitorById(id) { return MONITORS.find(t => t.id === id); }
function watchById(id) { return WATCHES.find(w => w.id === id); }
function srcChip(name) { return `<span class="src-chip" title="来源监控:${esc(name)}">${ic("i-target")}${esc(name)}</span>`; }
function metaChips(item, limit = 2) {
  const tags = itemTags(item), shown = tags.slice(0, limit), rest = tags.length - shown.length;
  const parts = [];
  if (item && item.group_name) parts.push(`<span class="meta-chip group" title="分组:${esc(item.group_name)}">${esc(item.group_name)}</span>`);
  shown.forEach(tag => parts.push(`<span class="meta-chip tag" title="标签:${esc(tag)}">#${esc(tag)}</span>`));
  if (rest > 0) parts.push(`<span class="meta-chip more" title="${esc(tags.slice(limit).join("、"))}">+${rest}</span>`);
  return parts.length ? `<div class="meta-stack">${parts.join("")}</div>` : `<span class="meta-empty">未分组</span>`;
}
function sourceMeta(item) {
  if (!item) return "";
  const meta = (item.group_name || itemTags(item).length) ? metaChips(item, 1) : "";
  return `<div style="margin-top:4px">${srcChip(item.alias || (item.target_kind !== undefined ? monitorBaseName(item) : watchBaseName(item)))}</div>${meta ? `<div style="margin-top:4px">${meta}</div>` : ""}`;
}
function setFacetOptions(id, emptyLabel, values) {
  const sel = $(id); if (!sel) return "";
  const old = sel.value;
  const unique = [...new Set(values.filter(Boolean))].sort((a, b) => a.localeCompare(b, "zh-CN"));
  sel.innerHTML = `<option value="">${emptyLabel}</option>` +
    unique.map(v => `<option value="${esc(v)}">${esc(v)}</option>`).join("");
  sel.value = unique.includes(old) ? old : "";
  if (sel._csSync) sel._csSync();
  return sel.value;
}
function populateMonitorFacets() {
  setFacetOptions("mon-group", "全部分组", MONITORS.map(x => x.group_name));
  setFacetOptions("mon-tag", "全部标签", MONITORS.flatMap(itemTags));
  CONTENT_GROUP = setFacetOptions("content-group", "全部分组", MONITORS.map(x => x.group_name));
  CONTENT_TAG = setFacetOptions("content-tag", "全部标签", MONITORS.flatMap(itemTags));
}
function populateWatchFacets() {
  setFacetOptions("watch-group", "全部分组", WATCHES.map(x => x.group_name));
  setFacetOptions("watch-tag", "全部标签", WATCHES.flatMap(itemTags));
  COMMENT_GROUP = setFacetOptions("comment-group", "全部分组", WATCHES.map(x => x.group_name));
  COMMENT_TAG = setFacetOptions("comment-tag", "全部标签", WATCHES.flatMap(itemTags));
}
function populateContentSrc() {
  const sel = $("content-src"); if (!sel) return;
  const sources = new Map(CONTENT_SOURCE_CACHE);
  MONITORS.filter(t => t.platform === PLATFORM).forEach(t => sources.set(String(t.id), {
    id: t.id, name: monitorName(t), deleted: false, target_kind: t.target_kind,
  }));
  if (CONTENT_SRC && !sources.has(CONTENT_SRC)) sources.set(CONTENT_SRC, {
    id: CONTENT_SRC, name: `任务 #${CONTENT_SRC}（来源待确认）`,
  });
  sel.innerHTML = `<option value="">全部监控任务</option>` +
    [...sources.values()].map(t => `<option value="${esc(String(t.id))}">${esc(t.name)}${t.deleted ? "" : ` · #${esc(String(t.id))}`}</option>`).join("");
  sel.value = CONTENT_SRC;
  if (sel._csSync) sel._csSync();
  updateContentScope();
}

function contentSource(r) {
  if (r.source && String(r.source.id) === String(r.target_id)) return r.source;
  const cached = CONTENT_SOURCE_CACHE.get(String(r.target_id));
  if (cached) return cached;
  const t = MONITORS.find(item => item.platform === PLATFORM && String(item.id) === String(r.target_id));
  return t ? { id: t.id, name: monitorName(t), deleted: false, target_kind: t.target_kind }
    : CONTENT_SOURCE_CACHE.get(String(r.target_id)) || { id: r.target_id, name: `任务 #${r.target_id}（来源待确认）` };
}
function contentSourceMarkup(r) {
  const source = contentSource(r), id = Number(source.id);
  const kind = source.deleted ? "原任务已删除，历史记录保留" : source.target_kind === "keyword" ? "历史关键词监控（已下线）" : "主页作品监控";
  const label = esc(source.name || `任务 #${id}`);
  return `<div class="content-origin"><span class="content-origin-label">来源任务</span>
    ${Number.isSafeInteger(id) && id > 0 ? `<button type="button" class="content-source-link" onclick="showMonitorRecords(${id})" title="查看此任务的记录">${label}</button>` : `<span>${label}</span>`}
    <span class="content-origin-meta">${id > 0 ? `任务 #${esc(String(source.id))} · ${kind}` : "来源任务信息未记录"}</span></div>`;
}
function updateContentScope() {
  const title = $("content-scope-name"), hint = $("content-scope-hint");
  const source = CONTENT_SRC ? contentSource({ target_id: CONTENT_SRC }) : null;
  if (title) title.textContent = source ? source.name : "全部监控任务";
  if (hint) hint.textContent = source
    ? `仅查看任务 #${CONTENT_SRC} 的记录${source.deleted ? " · 原任务已删除" : ""}；抓取时间指首次入库，重试不会改写。`
    : "当前平台的任务汇总；点击来源任务可单独查看。抓取时间与作品发布时间分开记录。";
  if ($("content-show-all")) $("content-show-all").hidden = !CONTENT_SRC;
}
function showMonitorRecords(id) {
  const value = id == null ? "" : String(id);
  if (value && !/^[1-9]\d*$/.test(value)) return;
  CONTENT_SRC = value; CONTENT_GROUP = CONTENT_TAG = "";
  ["content-group", "content-tag", "content-search", "content-type", "content-status",
    "content-min-likes", "content-min-comments", "content-captured-from", "content-captured-to"].forEach(key => {
    const node = $(key); if (node) { node.value = ""; if (node._csSync) node._csSync(); }
  });
  if ($("content-sort")) { $("content-sort").value = "captured_desc"; $("content-sort")._csSync?.(); }
  selContent.clear(); populateContentSrc();
  globalThis.CreatorHubBridge?.navigate?.("monitors", true);
  globalThis.CreatorHubWorkbench?.showSection?.("monitors", "records");
  refreshContents(true);
  requestAnimationFrame(() => $("content-scope-name")?.focus({ preventScroll: true }));
}
function backToMonitorTasks() {
  globalThis.CreatorHubWorkbench?.showSection?.("monitors", "targets");
  requestAnimationFrame(() => document.querySelector(`[data-monitor-records="${CONTENT_SRC}"]`)?.focus({ preventScroll: true }));
}
function contentCaptureBounds(prefix = "content") {
  const from = $(prefix + "-captured-from")?.value || "", to = $(prefix + "-captured-to")?.value || "";
  if (from && to && from > to) throw new Error("抓取开始日期应早于或等于结束日期");
  const bounds = {};
  for (const [key, value] of [["captured_from", from], ["captured_before", to]]) {
    if (!value) continue;
    const date = new Date(value + "T00:00:00");
    if (!Number.isFinite(date.getTime())) throw new Error("请填写有效的抓取日期");
    if (key === "captured_before") date.setDate(date.getDate() + 1);
    bounds[key] = date.toISOString();
  }
  return bounds;
}
function contentCapturedTime(raw, milliseconds = false) {
  if (!raw) return `<span class="mut">未记录</span>`;
  const value = String(raw), date = new Date(/(?:Z|[+-]\d{2}:?\d{2})$/i.test(value) ? value : value + "Z");
  if (!Number.isFinite(date.getTime())) return `<span class="mut">未记录</span>`;
  return `<time class="content-captured-time" datetime="${esc(date.toISOString())}"><span>${esc(date.toLocaleDateString("zh-CN", { year: "numeric", month: "2-digit", day: "2-digit" }))}</span><span>${esc(date.toLocaleTimeString("zh-CN", { hour12: false }))}${milliseconds ? "." + String(date.getMilliseconds()).padStart(3, "0") : ""}</span></time>`;
}
function populateCommentSrc() {
  populateWatchRecordSource("comment");
}

// Shared task provenance for comments and danmaku; acquisition channel remains separate.
function watchRecordConfig(kind) {
  if (kind !== "comment" && kind !== "danmaku") throw new Error("未知记录类型");
  return kind === "comment"
    ? { module: "comments", label: "评论", src: COMMENT_SRC, watches: WATCHES, refresh: refreshComments,
        pager: renderCommentPager, pageSize: COMMENT_PAGE_SIZE, state: WATCH_RECORD_STATE.comment }
    : { module: "danmaku", label: "弹幕", src: DANMAKU_SRC, watches: DANMAKU_WATCHES, refresh: refreshDanmaku,
        pager: renderDanmakuPager, pageSize: DANMAKU_PAGE_SIZE, state: WATCH_RECORD_STATE.danmaku };
}
function watchRecordSource(kind, row) {
  const view = watchRecordConfig(kind), id = Number(row.watch_id || 0), source = row.watch_source;
  if (source && source.module === view.module && source.platform === PLATFORM && Number(source.id) === id) return source;
  const watch = view.watches.find(w => w.platform === PLATFORM && Number(w.id) === id);
  if (watch) return { id, module: view.module, platform: PLATFORM, name: watchName(watch), kind: watch.kind, deleted: false };
  const cached = view.state.cache.get(String(id));
  if (cached && cached.module === view.module && cached.platform === PLATFORM) return cached;
  return { id, module: view.module, platform: PLATFORM, unassigned: id === 0,
    name: id > 0 ? `${view.label}任务 #${id}（来源待确认）` : `未关联${view.label}监控` };
}
function updateWatchRecordScope(kind) {
  const view = watchRecordConfig(kind), source = view.src !== "" ? watchRecordSource(kind, { watch_id: view.src }) : null;
  if ($(kind + "-scope-name")) $(kind + "-scope-name").textContent = source ? source.name : `全部${view.label}监控任务`;
  if ($(kind + "-scope-hint")) $(kind + "-scope-hint").textContent = source
    ? `${source.unassigned ? "仅查看未关联监控的记录" : `仅查看${view.label}任务 #${view.src} 的记录`}${source.deleted ? " · 原任务已删除" : ""}；抓取时间指首次入库，不是${view.label}发送时间。`
    : `当前平台的${view.label}记录汇总；点击来源任务可单独查看。抓取时间指首次入库。`;
  if ($(kind + "-show-all")) $(kind + "-show-all").hidden = view.src === "";
}
function populateWatchRecordSource(kind) {
  const view = watchRecordConfig(kind), sel = $(kind + "-src"); if (!sel) return;
  const sources = new Map([...view.state.cache].filter(([, s]) => s.platform === PLATFORM && s.module === view.module));
  view.watches.filter(w => w.platform === PLATFORM).forEach(w => sources.set(String(w.id), watchRecordSource(kind, { watch_id: w.id })));
  sources.set("0", watchRecordSource(kind, { watch_id: 0 }));
  if (view.src !== "" && !sources.has(view.src)) sources.set(view.src, watchRecordSource(kind, { watch_id: view.src }));
  sel.innerHTML = `<option value="">全部${view.label}监控任务</option>` + [...sources.values()].map(s =>
    `<option value="${esc(String(s.id))}">${esc(s.name)}${s.id > 0 && !s.deleted ? ` · #${esc(String(s.id))}` : ""}</option>`).join("");
  sel.value = view.src; sel._csSync?.(); updateWatchRecordScope(kind);
}
function showWatchRecords(kind, id) {
  if (kind !== "comment" && kind !== "danmaku") return;
  const value = id == null ? "" : String(id);
  if (value !== "" && (!/^\d+$/.test(value) || !Number.isSafeInteger(Number(value)))) return;
  const view = watchRecordConfig(kind);
  if (kind === "comment") { COMMENT_SRC = value; COMMENT_GROUP = COMMENT_TAG = ""; selComment.clear(); }
  else DANMAKU_SRC = value;
  for (const suffix of ["query", "ip-label", "group", "tag", "type", "min-likes", "time-start", "time-end", "captured-from", "captured-to"]) {
    const node = $(kind + "-" + suffix); if (node) { node.value = ""; node._csSync?.(); }
  }
  if ($(kind + "-sort")) { $(kind + "-sort").value = "captured_desc"; $(kind + "-sort")._csSync?.(); }
  populateWatchRecordSource(kind);
  globalThis.CreatorHubBridge?.navigate?.(view.module, true);
  globalThis.CreatorHubWorkbench?.showSection?.(view.module, "records");
  view.refresh(true);
  requestAnimationFrame(() => $(kind + "-scope-name")?.focus({ preventScroll: true }));
}
function backToWatchTasks(kind) {
  const view = watchRecordConfig(kind);
  globalThis.CreatorHubWorkbench?.showSection?.(view.module, "targets");
  requestAnimationFrame(() => document.querySelector(`[data-${kind}-records="${view.src}"]`)?.focus({ preventScroll: true }));
}
function watchRecordSourceMarkup(kind, row) {
  const view = watchRecordConfig(kind), source = watchRecordSource(kind, row), id = Number(source.id);
  const label = esc(source.name), linked = Number.isSafeInteger(id) && id >= 0;
  const detail = source.unassigned ? "来源监控信息未记录" : `${view.label}任务 #${id}${source.deleted ? " · 原任务已删除，历史记录保留" : source.kind === "user" ? " · 账号监控" : " · 单条作品"}`;
  return `<div class="content-origin"><span class="content-origin-label">来源任务</span>
    ${linked ? `<button type="button" class="content-source-link" onclick="showWatchRecords('${kind}',${id})" title="查看此来源的记录">${label}</button>` : `<span>${label}</span>`}
    <span class="content-origin-meta">${esc(detail)}</span>
    ${row.aweme_id ? `<span class="watch-record-work">作品 ID：${esc(row.aweme_id)}</span>` : ""}</div>`;
}
function watchRecordTimeMarkup(kind, row) {
  const captured = row.captured_at !== undefined ? row.captured_at : row.created_at;
  return `<span class="content-origin-label">抓取入库</span>${contentCapturedTime(captured, kind === "danmaku")}
    <div class="content-published-time">${kind === "comment" ? "评论发布" : "弹幕发送"} · ${fmtTime(row.create_time)}</div>`;
}
function prepareWatchRecordLoad(kind, resetPage) {
  const view = watchRecordConfig(kind), scope = PLATFORM + ":" + view.src;
  const clear = resetPage || view.state.scope !== scope; view.state.scope = scope;
  updateWatchRecordScope(kind);
  if (clear) {
    if (kind === "comment") { COMMENT_PAGE = 1; selComment.clear(); updateCommentSelBar(); }
    else DANMAKU_PAGE = 1;
    $(kind + "-table").innerHTML = empty(6, "正在读取当前来源的记录…", "i-clock");
    view.pager({ total: 0, page: 1, page_size: view.pageSize });
    if ($(kind + "-filter-count")) $(kind + "-filter-count").textContent = "正在读取…";
  }
  const hint = $(kind + "-capture-help");
  try {
    const bounds = contentCaptureBounds(kind);
    if (hint) { hint.textContent = "按当前设备时区筛选，包含结束当天；抓取时间为首次入库时间。"; delete hint.dataset.error; }
    ["from", "to"].forEach(end => $(kind + "-captured-" + end)?.removeAttribute("aria-invalid"));
    return { bounds, clear };
  } catch (e) {
    if (hint) { hint.textContent = e.message; hint.dataset.error = "true"; }
    ["from", "to"].forEach(end => $(kind + "-captured-" + end)?.setAttribute("aria-invalid", "true"));
    $(kind + "-table").innerHTML = empty(6, e.message, "i-info");
    if ($(kind + "-filter-count")) $(kind + "-filter-count").textContent = "请检查日期范围";
    toast(e.message, "err"); return null;
  }
}
function watchRecordLoadError(kind, error, clear) {
  if (clear) {
    $(kind + "-table").innerHTML = empty(6, "记录加载失败，请重新加载", "i-info");
    if ($(kind + "-filter-count")) $(kind + "-filter-count").textContent = "加载失败";
  }
  toast("记录加载失败：" + error.message, "err");
}
function cacheWatchRecordSources(kind, meta, rows) {
  const view = watchRecordConfig(kind);
  const sources = rows.filter(r => r.watch_source && Number(r.watch_source.id) === Number(r.watch_id || 0)).map(r => r.watch_source);
  if (meta.watch_source && view.src !== "" && String(meta.watch_source.id) === view.src) sources.push(meta.watch_source);
  for (const source of sources) {
    if (source && source.platform === PLATFORM && source.module === view.module && Number.isSafeInteger(Number(source.id)) && Number(source.id) >= 0)
      view.state.cache.set(String(source.id), source);
  }
  populateWatchRecordSource(kind);
}
function onContentSrc() { CONTENT_SRC = $("content-src").value; selContent.clear(); updateContentScope(); refreshContents(true); }
function onCommentSrc() { COMMENT_SRC = $("comment-src").value; selComment.clear(); refreshComments(true); }
function onContentMetaFilter() {
  CONTENT_GROUP = $("content-group").value; CONTENT_TAG = $("content-tag").value;
  selContent.clear(); refreshContents(true);
}
function onCommentMetaFilter() {
  COMMENT_GROUP = $("comment-group").value; COMMENT_TAG = $("comment-tag").value;
  selComment.clear(); refreshComments(true);
}
function matchesMeta(item, groupName, tag) {
  return (!groupName || item.group_name === groupName) && (!tag || itemTags(item).includes(tag));
}
function onMonitorFilter() { renderMonitorRows(); }
function onWatchFilter() { renderWatchRows(); }
// A late refresh must not replace the row underneath an open menu or its dialog.
// Resume on real DOM/focus changes instead of polling or delaying the user's action.
function waitForAccountPaint(isCurrent) {
  const interacting = () => globalThis.CreatorHubWorkbench?.isInteracting?.()
    || !!_visibleModal() || !!document.querySelector("[data-ui-closing]")
    || !!document.activeElement?.closest("[data-account-menu]");
  if (!interacting() || !isCurrent()) return Promise.resolve();
  return new Promise(resolve => {
    const finish = () => {
      if (isCurrent() && interacting()) return;
      observer.disconnect(); document.removeEventListener("focusin", finish);
      document.removeEventListener("focusout", focusChanged); window.removeEventListener("hashchange", finish); resolve();
    };
    const focusChanged = () => queueMicrotask(finish);
    const observer = new MutationObserver(finish);
    observer.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["style", "class", "data-state", "data-ui-closing"] });
    document.addEventListener("focusin", finish); document.addEventListener("focusout", focusChanged);
    window.addEventListener("hashchange", finish); finish();
  });
}
async function refreshAccounts() {
  const isCurrent = beginViewRequest("accounts");
  let allAccs, workbench = [];
  const scopePf = GLOBAL_MODE ? "" : PLATFORM;
  try {
    [allAccs, workbench] = await Promise.all([
      api("/api/accounts"),
      api("/api/accounts/workbench" + (scopePf ? "?platform=" + scopePf : "")).catch(() => []),
    ]);
  }
  catch (e) {
    if (isCurrent() && !$("acc-table").querySelector("[data-account-id]")) $("acc-table").querySelector("tbody").innerHTML = empty(3, "账号暂未加载", "i-info", "检查连接后，点击页面右上角刷新。");
    return;
  }
  if (!isCurrent()) return;
  await waitForAccountPaint(isCurrent);
  if (!isCurrent()) return;
  ALL_ACCOUNTS = Array.isArray(allAccs) ? allAccs : [];
  ACCOUNTS = ALL_ACCOUNTS.filter(a => a.platform === PLATFORM);
  const accs = GLOBAL_MODE ? ALL_ACCOUNTS : ACCOUNTS;
  const accountWork = new Map((workbench || []).map(value => [Number(value.account_id), value]));
  $("stat-acc").textContent = accs.length;
  $("acc-table").querySelector("tbody").innerHTML = accs.map(a => {
    const work = accountWork.get(Number(a.id)) || { tasks: {}, unread_dm: 0, browser_open: false };
    const task = work.tasks || {};
    const isXhs = a.platform === "xhs";
    const isKs = a.platform === "kuaishou";
    const isChannels = a.platform === "shipinhao";
    const isTikTok = a.platform === "tiktok";
    const isBili = a.platform === "bilibili";
    const isIg = a.platform === "instagram";
    const isTw = a.platform === "twitter";
    const isFb = a.platform === "facebook";
    const isYt = a.platform === "youtube";
    const idName = isXhs ? "小红书号 " : isKs ? "快手号 " : isChannels ? "视频号 " : isTikTok ? "TikTok号 " : isBili ? "UID " : (isIg || isTw || isYt) ? "@ " : isFb ? "FB " : "抖音号 ";
    const secName = isChannels ? "finder_id " : isKs ? "主页ID " : isXhs ? "user_id " : isTikTok ? "unique_id " : isBili ? "mid " : isIg ? "pk " : isTw ? "screen_name " : isFb ? "UID " : isYt ? "频道ID " : "sec_uid ";
    const rawSecUid = String(a.sec_uid || "");
    const shortSecUid = rawSecUid.length > 18 ? rawSecUid.slice(0, 18) + "…" : rawSecUid;
    const idline = [
      a.douyin_id ? idName + esc(a.douyin_id) : null,
      a.sec_uid ? secName + esc(shortSecUid) : null,
    ].filter(Boolean).join(" · ");
    const loginDetails = isXhs
      ? [a.has_read_login ? "读取登录已保存" : "读取登录未配置",
         a.has_creator ? "创作登录已保存" : "创作登录未配置"]
      : [a.has_storage
          ? (a.status === "invalid" ? "登录态已保存但校验失效" : "登录态有效")
          : "无登录态"];
    const ksGender = ({ M: "男", F: "女", MALE: "男", FEMALE: "女" })[
      String(a.gender || "").toUpperCase()
    ] || String(a.gender || "");
    const detail = [
      isKs || a.aweme_count ? fmtNum(a.aweme_count || 0) + (isXhs ? " 笔记" : " 作品") : null,
      isKs ? fmtNum(a.following_count || 0) + " 关注" : null,
      isKs || a.follower_count ? fmtNum(a.follower_count || 0) + " 粉丝" : null,
      isKs ? fmtNum(a.total_favorited || 0) + " 获赞" : null,
      isKs && ksGender ? "性别 " + ksGender : null,
      isXhs ? "扫码登录" : (a.login_type === "cookie" ? "Cookie 登录" : "扫码登录"),
      ...loginDetails,
      `被 ${a.monitor_count} 个监控使用`,
      `任务 ${Number(task.pending || 0)} 待执行 / ${Number(task.running || 0)} 执行中 / ${Number(task.blocked || 0)} 受阻 / ${Number(task.failed || 0)} 失败`,
      work.unread_dm ? `${Number(work.unread_dm)} 条未读私信` : null,
      a.created_at ? "登录于 " + new Date(a.created_at + "Z").toLocaleString() : null,
    ].filter(Boolean).join(" · ");
    const pill = isXhs
      ? (a.has_creator
          ? `<span class="pill active has-ic ic-text" title="已完成创作者登录,可发布">${ic("i-film")}创作者号</span>`
          : `<span class="pill bare has-ic ic-text" title="仅监控/读取,未授权创作平台,不能发布">${ic("i-eye")}读取号</span>`)
      : `<span class="pill ${a.has_creator ? "active" : "bare"} has-ic ic-text" title="${a.has_creator ? "创作者登录,可用于创作中心评论模式,也可抓取" : "普通抓取账号"}">${a.has_creator ? ic("i-film") + "创作者号" : ic("i-card") + "抓取号"}</span>`;
    // 代理(风控隔离):有代理显示脱敏地址 + 状态 + 共用提醒;无代理高亮提醒直连风险(均不强制拦截)
    const pxText = { ok: "代理正常", rotating: "代理正常（轮换出口）", drifted: "代理正常（出口已变化）", bad: "代理不可用", disabled: "池节点已停用", bound: "代理已绑定（待检测）", unknown: "代理已绑定（未检测）", auth_error: "代理认证失败", blocked: "代理被拦截" };
    const pxCls = ["ok", "rotating", "drifted"].includes(a.proxy_status) ? "active" : ["bad", "auth_error", "blocked", "disabled"].includes(a.proxy_status) ? "invalid" : "bare";
    const pxWarnings = Array.isArray(a.proxy_warnings) ? a.proxy_warnings : [];
    const pxWarnTitle = pxWarnings.join("；");
    const sharedBadge = a.shared_proxy
      ? `<span class="pill pending" title="${esc(pxWarnTitle || "同平台多账号正共用此代理或出口 IP，建议尽量一号一独立代理")}">⚠️ 共用代理(${Number(a.shared_proxy_count || 2)}号)</span>`
      : (a.cross_platform_shared_proxy ? `<span class="pill bare" title="${esc(pxWarnTitle || "跨平台复用同一代理")}">跨平台复用</span>` : "");
    const directPill = pxWarnings.length
      ? `<span class="pill pending" title="${esc(pxWarnTitle)}">⚠️ 本机直连</span>`
      : `<span class="mut" title="当前走本机真实网络，多号或海外平台建议配置独立代理">本机直连</span>`;
    const proxyWarnDetail = pxWarnings.length
      ? `<div class="ic-text" style="font-size:11px;margin-top:3px;color:var(--warn)">${ic("i-info")}${esc(pxWarnTitle)}</div>`
      : "";
    const isBitBrowser = a.browser_backend === "bitbrowser";
    const bitShortId = typeof bitbrowserShortId === "function"
      ? bitbrowserShortId(a.external_profile_id)
      : String(a.external_profile_id || "");
    const bitDisplayName = (a.external_profile_name && a.external_profile_name !== a.external_profile_id)
      ? a.external_profile_name
      : (bitShortId || "已绑定");
    const proxyLine = isBitBrowser
      ? `<div class="mut" style="font-size:11px;margin-top:2px">网络与代理 <span class="pill active">比特浏览器窗口托管</span>（${esc(bitDisplayName)}）</div>`
      : a.has_proxy
      ? `<div class="mut" style="font-size:11px;margin-top:2px">代理 <code>${esc(a.proxy)}</code> <span class="pill ${pxCls}">${pxText[a.proxy_status] || a.proxy_status}</span> ${sharedBadge}</div>${proxyWarnDetail}`
      : `<div class="ic-text" style="font-size:11px;margin-top:2px;color:var(--warn)">${ic("i-info")}${esc(pxWarnTitle || "未配置代理（当前走本机直连；不拦截任务，同平台多账号建议配置独立代理防关联）")}</div>`;
    const browserLine = a.environment
      ? `<div class="mut" style="font-size:11px;margin-top:2px">浏览器 ${esc(loginEnvironmentText(a.environment))}</div>`
      : "";
    const fingerprintPlace = [a.fingerprint_country, a.fingerprint_region, a.fingerprint_city]
      .filter(Boolean).join(" · ");
    const fingerprintLine = isBitBrowser
      ? `<div class="mut" style="font-size:11px;margin-top:2px">指纹与 WebRTC <span class="pill active">比特浏览器内核托管</span> · ID <code title="${esc(a.external_profile_id || "")}">${esc(bitShortId || "-")}</code></div>`
      : a.fingerprint_ip
      ? `<div class="mut" style="font-size:11px;margin-top:2px">指纹 ${esc(a.fingerprint_id || "-")} · IP ${esc(a.fingerprint_ip)} · ${esc(fingerprintPlace || a.fingerprint_timezone || "未知地区")}${a.exit_ip && !a.fingerprint_ip_matches_exit ? ' <span class="pill invalid">与当前出口不一致</span>' : ""}</div>`
      : `<div class="mut" style="font-size:11px;margin-top:2px">指纹尚未按出口 IP 生成</div>`;
    const isolationLine = isBitBrowser
      ? `<div class="mut" style="font-size:11px;margin-top:2px">环境隔离 <span class="pill active" title="${esc(a.external_profile_id || "")}">比特浏览器独立窗口 ${esc(bitDisplayName)}</span></div>`
      : a.profile_isolated
      ? `<div class="mut" style="font-size:11px;margin-top:2px">环境隔离 <span class="pill active">独立 Profile ${esc(a.profile_isolation_id || "")}</span></div>`
      : `<div class="ic-text" style="font-size:11px;margin-top:2px;color:var(--danger)">${ic("i-info")}环境隔离异常：Profile 与其他账号重复或尚未分配</div>`;
    const environmentCheck = a.environment_check;
    const checkLine = environmentCheck && environmentCheck.enabled
      ? `<div class="mut" style="font-size:11px;margin-top:2px">环境体检 <span class="pill ${environmentCheck.required ? "pending" : "active"}">${environmentCheck.required ? "待打开" : (isBitBrowser ? "可手动体检" : "已提示")}</span>${environmentCheck.last_opened_at ? ` · ${new Date(environmentCheck.last_opened_at).toLocaleString()}` : (isBitBrowser ? " · 支持随时打开 BrowserScan 自检" : " · 新环境首次启动自动打开")}</div>`
      : "";
    const reloginButton = isXhs && !a.has_read_login
      ? `<button class="sm warning-action" onclick="relogin(${a.id},'read')">补读取登录</button>`
      : (a.status === "invalid"
          ? `<button class="sm warning-action" onclick="relogin(${a.id})">重新登录</button>`
          : `<button class="ghost sm" onclick="relogin(${a.id})" title="${isXhs ? "重新扫码登录当前授权" : "重新扫码登录"}">重新登录</button>`);
    const creatorLoginButton = isXhs && !a.has_creator
      ? `<button class="ghost sm" onclick="relogin(${a.id},'creator')">补创作登录</button>` : "";
    const accountStatusLabel = a.status === "invalid"
      ? "登录失效" : (isXhs && !a.has_read_login && a.has_creator ? "创作登录正常" : "正常");
    return `<tr data-account-id="${a.id}">
      <td>
        <div class="user-cell">
          ${a.avatar ? `<img class="avatar" src="${esc(safeMediaUrl(a.avatar))}" alt="" referrerpolicy="no-referrer">` : `<span class="wb-avatar-fallback" aria-hidden="true">${esc((a.nickname || "账").slice(0, 1))}</span>`}
          <div>
            <button type="button" class="wb-account-name" data-account-detail="${a.id}" aria-haspopup="dialog">${esc(a.nickname || "未命名账号")}${ic("i-next")}</button>
            <div class="wb-account-meta">${idline || `账号 #${a.id}`} · ${a.monitor_count || 0} 个监控</div>
            <div class="wb-account-pills">${pill}${isBitBrowser ? `<span class="pill active" title="网络与硬件指纹由比特浏览器独立窗口托管（ID: ${esc(a.external_profile_id || "-")}）">比特浏览器 · ${esc(bitDisplayName)}</span>` : (!a.has_proxy ? directPill : `<span class="pill ${pxCls}">${pxText[a.proxy_status] || "代理状态未知"}</span>${sharedBadge}`)}</div>
          </div>
        </div>
        <div data-account-info hidden><div class="wb-inspector-block"><h3>账号资料</h3><p>${idline}</p><p>${esc(detail)}</p></div>
          <div class="wb-inspector-block"><h3>网络与环境</h3>${proxyLine}${browserLine}${fingerprintLine}${isolationLine}${checkLine}</div></div>
      </td>
      <td><span class="pill ${a.status}">${accountStatusLabel}</span>${work.browser_open ? '<div class="mut" style="margin-top:6px"><span class="pill downloading">浏览器已打开</span></div>' : ""}${Number(task.total || 0) ? `<div class="mut" style="margin-top:6px">${Number(task.running || 0)} 执行中 · ${Number(task.blocked || 0)} 受阻 · ${Number(task.failed || 0)} 失败</div>` : ""}${work.unread_dm ? `<div class="mut" style="margin-top:4px">${Number(work.unread_dm)} 条未读私信</div>` : ""}</td>
      <td class="acttd wb-account-actions">
        <button class="ghost sm" onclick="openAccountHub(${a.id})" title="查看该账号自己的作品与数据">本账号管理</button>
        ${a.status === "invalid" ? reloginButton : `<button class="ghost sm" onclick="openAccountBrowser(${a.id})">打开浏览器</button>`}
        <span data-account-menu></span>
        <div data-account-actions>
        ${reloginButton}
        ${creatorLoginButton}
        <button class="ghost sm" onclick="refreshProfile(${a.id})">刷新资料</button>
        <button class="ghost sm" onclick="openAccountHub(${a.id})" title="查看该账号自己的作品与数据">本账号管理</button>
        <button class="ghost sm" onclick="openAccountBrowser(${a.id})" title="用该账号登录态弹出真实浏览器窗口,手动收发私信 / 维护 / 抓接口(关窗即保存)">打开浏览器</button>
        <button class="ghost sm" onclick="setBrowserBackend(${a.id})" title="选择本地 Chrome/Patchright 或开源 Fingerprint Chromium 内核">环境</button>
        <button class="ghost sm" onclick="manageFingerprint(${a.id})" title="根据账号当前出口 IP 生成稳定指纹、时区、语言和地理位置">指纹</button>
        ${environmentCheck && environmentCheck.enabled ? `<button class="ghost sm" onclick="checkBrowserEnvironment(${a.id})" title="在该账号独立 Profile 中打开环境检测页，查看实际 IP、时区、WebRTC 和指纹">环境检测</button>` : ""}
        <button class="ghost sm" onclick="setProxy(${a.id})" title="设置/分配该账号专属代理(防多账号关联)">代理</button>
        ${a.has_proxy ? `<button class="ghost sm" onclick="testProxy(${a.id})" title="经该代理实连一次,验证可用">测代理</button>` : ""}
        <button class="ghost sm danger" onclick="delAccount(${a.id})" aria-label="删除账号">${ic("i-trash")}删除</button>
        </div>
      </td>
    </tr>`;
  }).join("") || empty(3, "还没有账号", "i-user", "用上方按钮扫码登录,或粘贴 Cookie 添加一个账号");
  globalThis.CreatorHubWorkbench?.accountsUpdated?.();
  if ($("tb-acc")) $("tb-acc").textContent = accs.length;
  populateAccountSelect();
  if (typeof applyWatchForm === "function") applyWatchForm(false);
  else populateWatchAccount();
  populateCollectionAccount();
  if (["douyin", "bilibili"].includes(PLATFORM)) applyDanmakuForm(false);
  else populateDanmakuAccount();
  populatePubAcc();
  populateAcAccount();
  populateHubAccounts();
  populateTikTokAccounts();
  populateYouTubeToolsAccounts();
  const at = document.querySelector('.navitem.active');
  if (at && at.dataset.tab === "hub") refreshHubPanel();
}

let TIKTOK_USERS = [];
function populateTikTokAccounts() {
  const accounts = ACCOUNTS.filter(a => a.platform === "tiktok" && a.status !== "invalid" && a.has_storage);
  const options = accOptions(accounts, accounts.length ? "请选择 TikTok 账号" : "暂无可用 TikTok 账号");
  for (const id of ["tk-account", "tk-comment-account"]) {
    const select = $(id);
    if (!select) continue;
    const previous = select.value;
    select.innerHTML = options;
    if (accounts.some(account => String(account.id) === previous)) select.value = previous;
    else if (accounts.length) select.value = String(accounts[0].id);
    select._csSync?.();
  }
  if (!TIKTOK_USERS.length) renderTikTokUsers();
}
function renderTikTokUsers() {
  const body = $("tk-user-results");
  if (!body) return;
  body.innerHTML = TIKTOK_USERS.map((user, index) => {
    const uniqueId = String(user.unique_id || "");
    const secUid = String(user.sec_uid || "");
    const avatar = user.avatar
      ? '<img class="avatar" src="' + esc(safeMediaUrl(user.avatar)) + '" alt="" referrerpolicy="no-referrer">'
      : '<span class="wb-avatar-fallback" aria-hidden="true">' + esc((user.nickname || uniqueId || "T").slice(0, 1)) + '</span>';
    const disabled = uniqueId ? "" : " disabled";
    return '<tr><td><div class="user-cell">' + avatar + '<div><b>'
      + esc(user.nickname || uniqueId || "未命名用户") + '</b><div class="mut">'
      + (uniqueId ? "@" + esc(uniqueId) : "缺少 unique_id") + '</div></div></div></td>'
      + '<td><code>' + esc(user.uid || "—") + '</code><div class="mut" title="' + esc(secUid)
      + '">sec_uid ' + esc(secUid ? secUid.slice(0, 22) + (secUid.length > 22 ? "…" : "") : "—") + '</div></td>'
      + '<td>' + fmtNum(user.follower_count || 0) + ' 粉丝<div class="mut">'
      + fmtNum(user.following_count || 0) + ' 关注 · ' + fmtNum(user.video_count || 0) + ' 视频</div></td>'
      + '<td class="wrap" style="max-width:260px" title="' + esc(user.signature || "") + '">' + esc((user.signature || "—").slice(0, 120)) + '</td>'
      + '<td class="acttd"><button class="ghost sm"' + disabled + ' onclick="runTikTokUserAction(' + index + ',\'follow\')">关注</button>'
      + '<button class="ghost sm"' + disabled + ' onclick="runTikTokUserAction(' + index + ',\'unfollow\')">取关</button>'
      + '<button class="ghost sm"' + disabled + ' onclick="runTikTokUserAction(' + index + ',\'send_dm\')">私信</button></td></tr>';
  }).join("") || empty(5, "暂无 TikTok 用户结果", "i-user", "选择已登录账号并输入昵称或 unique_id 搜索");
}
async function searchTikTokUsers() {
  const accountId = Number($("tk-account")?.value || 0);
  const keyword = $("tk-user-query")?.value.trim() || "";
  const maxResults = Math.max(1, Math.min(100, Number($("tk-user-limit")?.value || 30)));
  let valid = true;
  valid = setFieldError($("tk-account"), !accountId ? "请选择 TikTok 账号" : "") && valid;
  valid = setFieldError($("tk-user-query"), !keyword ? "请输入用户关键词" : "") && valid;
  if (!valid) return;
  const status = $("tk-user-status");
  if (status) status.textContent = "正在通过已登录页面搜索…";
  await withBusy(evtBtn(), "搜索中", async () => {
    try {
      const result = await api("/api/tiktok/users/search", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ account_id: accountId, keyword, max_results: maxResults }),
      });
      TIKTOK_USERS = Array.isArray(result.items) ? result.items : [];
      renderTikTokUsers();
      if (status) status.textContent = result.error
        ? "返回 " + TIKTOK_USERS.length + " 个结果；" + result.error
        : "找到 " + TIKTOK_USERS.length + " 个用户";
    } catch (e) {
      TIKTOK_USERS = [];
      renderTikTokUsers();
      if (status) status.textContent = "搜索失败：" + e.message;
      toast("TikTok 用户搜索失败：" + e.message, "err");
    }
  });
}
async function runTikTokUserAction(index, action) {
  const user = TIKTOK_USERS[index];
  if (!user) return;
  const accountId = Number($("tk-account")?.value || 0);
  if (!accountId) { toast("请选择 TikTok 执行账号", "err"); return; }
  const labels = { follow: "关注", unfollow: "取关", send_dm: "私信" };
  let content = "";
  if (action === "send_dm") {
    const value = await uiPrompt({
      title: "私信 @" + (user.unique_id || user.nickname || "TikTok 用户"),
      hint: "任务提交后受统一限速和风控控制；无明确回执时需人工核对。",
      multiline: true, rows: 4,
    });
    if (value === null) return;
    content = value.trim();
    if (!content) { toast("私信内容不能为空", "err"); return; }
  } else if (!await uiConfirm({
    title: labels[action] + "确认",
    message: "确认对 @" + (user.unique_id || user.nickname || "该用户") + " 执行" + labels[action] + "？",
    danger: action === "unfollow",
  })) return;
  const runNow = Boolean($("tk-action-run-now")?.checked);
  try {
    const result = await api("/api/account-actions", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        account_id: accountId, action, target_uid: user.uid || "",
        target_sec_uid: user.unique_id || "", target_nick: user.nickname || user.unique_id || "",
        content, run_now: runNow,
      }),
    });
    const uncertain = result.status === "uncertain"
      || String(result.execution_error || "").startsWith("write_uncertain:");
    const message = uncertain
      ? labels[action] + "已提交，结果待核对：" + (result.execution_error || "请到 TikTok 查看")
      : result.ran ? labels[action] + "成功" : labels[action] + "任务 #" + result.id + " 已进入队列";
    toast(message, uncertain ? "info" : result.ran ? "ok" : "info", 7000);
    refreshTaskQueueBadge();
  } catch (e) { toast(labels[action] + "失败：" + e.message, "err"); }
}
async function createTikTokCommentTask() {
  const accountId = Number($("tk-comment-account")?.value || 0);
  const awemeId = $("tk-aweme-id")?.value.trim() || "";
  const authorUniqueId = $("tk-author-id")?.value.trim() || "";
  const content = $("tk-comment-content")?.value.trim() || "";
  const targetCommentId = $("tk-target-comment-id")?.value.trim() || "";
  const targetText = $("tk-target-text")?.value.trim() || "";
  let valid = true;
  valid = setFieldError($("tk-comment-account"), !accountId ? "请选择 TikTok 账号" : "") && valid;
  valid = setFieldError($("tk-aweme-id"), !awemeId ? "请输入作品链接或 ID" : "") && valid;
  valid = setFieldError($("tk-author-id"), /^\d+$/.test(awemeId) && !authorUniqueId ? "只填作品 ID 时需填写作者 @username" : "") && valid;
  valid = setFieldError($("tk-comment-content"), !content ? "请输入评论内容" : "") && valid;
  valid = setFieldError($("tk-target-text"), targetCommentId && !targetText ? "回复任务需填写目标评论原文" : "") && valid;
  if (!valid) return;
  await withBusy(evtBtn(), "提交中", async () => {
    try {
      const result = await api("/api/tiktok/comment-tasks", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          account_id: accountId, aweme_id: awemeId, author_unique_id: authorUniqueId, content,
          target_comment_id: targetCommentId, target_text: targetText,
          target_nick: $("tk-target-nick")?.value.trim() || "",
          run_now: Boolean($("tk-comment-run-now")?.checked),
        }),
      });
      const uncertain = result.status === "uncertain"
        || String(result.execution_error || "").startsWith("write_uncertain:");
      const message = uncertain
        ? "评论已提交，结果待核对：" + (result.execution_error || "请到 TikTok 查看")
        : result.ran ? "评论已发布" : "评论任务 #" + result.id + " 已进入队列";
      toast(message, uncertain ? "info" : result.ran ? "ok" : "info", 7000);
      if (!uncertain) {
        $("tk-comment-content").value = "";
        $("tk-target-comment-id").value = "";
        $("tk-target-text").value = "";
        $("tk-target-nick").value = "";
      }
      refreshCommentTasks();
      refreshTaskQueueBadge();
    } catch (e) { toast("TikTok 评论任务创建失败：" + e.message, "err"); }
  });
}

// ── YouTube 互动、真实观看、养号与多频道工具 ──
let YT_SEARCH_ITEMS = [];
let YT_SEARCH_SCOPE = "videos";
let YT_MANAGED_CHANNELS = [];
let YT_WARMUP_ITEMS = [];

function populateYouTubeToolsAccounts() {
  const accounts = ACCOUNTS.filter(a => a.platform === "youtube" && a.status !== "invalid" && a.has_storage);
  const options = accOptions(accounts, accounts.length ? "请选择 YouTube 账号" : "暂无可用 YouTube 账号");
  for (const id of ["yt-act-account", "yt-watch-account", "yt-warmup-account", "yt-search-account"]) {
    const select = $(id);
    if (!select) continue;
    const previous = select.value;
    select.innerHTML = options;
    if (accounts.some(account => String(account.id) === previous)) select.value = previous;
    else if (accounts.length) select.value = String(accounts[0].id);
    select._csSync?.();
  }
  syncYouTubeInteractForm();
  syncYouTubeWatchForm();
  syncYouTubeSearchForm();
  if (!YT_SEARCH_ITEMS.length) renderYouTubeSearchResults();
  if (!YT_MANAGED_CHANNELS.length) renderYouTubeManagedChannels();
  if (!YT_WARMUP_ITEMS.length) renderYouTubeWarmupResults();
}

function syncYouTubeInteractForm() {
  const act = $("yt-act-type")?.value || "like";
  const isRename = act === "change_profile_name";
  const isComment = act === "comment" || act === "reply_comment";
  const isReply = act === "reply_comment";
  const isBatchLike = act === "like_video_comments";
  const isSub = act === "subscribe" || act === "unsubscribe";
  const isCommentLike = act === "like_comment" || act === "unlike_comment";

  $("yt-act-target-row")?.classList.toggle("hidden", isRename);
  $("yt-act-cid-row")?.classList.toggle("hidden", !isReply);
  $("yt-act-comment-row")?.classList.toggle("hidden", !isComment);
  $("yt-act-batch-row")?.classList.toggle("hidden", !isBatchLike);
  $("yt-act-name-row")?.classList.toggle("hidden", !isRename);

  const lbl = $("yt-act-target-label");
  const inp = $("yt-act-target");
  if (lbl && inp) {
    if (isSub) {
      lbl.textContent = "目标频道或视频链接";
      inp.placeholder = "https://www.youtube.com/@handle、/channel/UC... 或该频道任一视频链接";
    } else if (isCommentLike || isReply) {
      lbl.textContent = "目标评论链接或视频链接";
      inp.placeholder = "含 ?lc=... 的评论直链，或粘贴视频链接并在下方填入目标评论 ID";
    } else {
      lbl.textContent = "目标视频 / Shorts 链接或 11 位 ID";
      inp.placeholder = "https://www.youtube.com/watch?v=...、youtu.be/...、/shorts/... 或 11 位视频 ID";
    }
  }
}

function syncYouTubeWatchForm() {
  const pctMode = ($("yt-watch-mode")?.value || "seconds") === "percentage";
  $("yt-watch-sec-row")?.classList.toggle("hidden", pctMode);
  $("yt-watch-pct-row")?.classList.toggle("hidden", !pctMode);
  $("yt-watch-limit-row")?.classList.toggle("hidden", !pctMode);
}

function syncYouTubeSearchForm() {
  const isVideos = ($("yt-search-scope")?.value || "videos") === "videos";
  for (const id of ["yt-search-date-row", "yt-search-dur-row", "yt-search-sort-row"]) {
    $(id)?.classList.toggle("hidden", !isVideos);
  }
}

async function runYouTubeInteract() {
  const accountId = Number($("yt-act-account")?.value || 0);
  const action = $("yt-act-type")?.value || "like";
  const targetUrl = $("yt-act-target")?.value.trim() || "";
  const commentText = $("yt-act-comment")?.value.trim() || "";
  const targetCommentId = $("yt-act-cid")?.value.trim() || "";
  const likeCount = Math.max(1, Math.min(20, Number($("yt-act-like-count")?.value || 3)));
  const isRandom = Boolean($("yt-act-random")?.checked);
  const newName = $("yt-act-new-name")?.value.trim() || "";
  const channelName = $("yt-act-channel")?.value.trim() || "";

  let valid = true;
  valid = setFieldError($("yt-act-account"), !accountId ? "请选择可用的 YouTube 账号" : "") && valid;
  if (action !== "change_profile_name") {
    valid = setFieldError($("yt-act-target"), !targetUrl ? "请输入目标链接或 ID" : "") && valid;
  } else {
    setFieldError($("yt-act-target"), "");
    valid = setFieldError($("yt-act-new-name"), !newName ? "请输入新的频道展示名称" : "") && valid;
  }
  if (action === "comment" || action === "reply_comment") {
    valid = setFieldError($("yt-act-comment"), !commentText ? "请输入评论或回复内容" : "") && valid;
  } else {
    setFieldError($("yt-act-comment"), "");
  }
  if (!valid) return;

  const actionLabels = {
    like: "视频点赞", unlike: "取消点赞", dislike: "视频点踩", undislike: "取消点踩",
    subscribe: "订阅频道", unsubscribe: "取消订阅",
    comment: "发表评论", reply_comment: "回复评论",
    like_comment: "点赞评论", unlike_comment: "取消评论点赞",
    like_video_comments: "批量点赞评论", change_profile_name: "修改频道名称",
  };
  const label = actionLabels[action] || action;
  const status = $("yt-act-status");
  if (status) status.textContent = `正在打开隔离浏览器执行「${label}」…`;

  await withBusy(evtBtn(), "执行中", async () => {
    try {
      const res = await api("/api/youtube/interact", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          account_id: accountId, action, target_url: targetUrl,
          comment_text: commentText, target_comment_id: targetCommentId,
          like_count: likeCount, is_random: isRandom,
          new_name: newName, channel_name: channelName,
        }),
      });
      let extra = "";
      if (res.result && typeof res.result === "object") {
        if (typeof res.result.liked_count === "number") extra = `（共点赞 ${res.result.liked_count} 条评论）`;
        else if (res.result.comment_id) extra = `（评论链接/ID：${res.result.comment_id}）`;
        else if (res.result.new_name) extra = `（新名称：${res.result.new_name}）`;
      }
      if (status) status.textContent = `${label}执行成功${extra}`;
      toast(`YouTube ${label}成功${extra}`, "ok", 6000);
      if (action === "comment" || action === "reply_comment") $("yt-act-comment").value = "";
      refreshTaskQueueBadge();
    } catch (e) {
      if (status) status.textContent = `${label}失败：${e.message}`;
      toast(`YouTube ${label}失败：${e.message}`, "err", 7000);
    }
  });
}

async function runYouTubeWatch() {
  const accountId = Number($("yt-watch-account")?.value || 0);
  const videoUrl = $("yt-watch-url")?.value.trim() || "";
  const usePercentage = ($("yt-watch-mode")?.value || "seconds") === "percentage";
  const durationSeconds = Math.max(5, Math.min(600, Number($("yt-watch-seconds")?.value || 35)));
  const percentage = Math.max(5, Math.min(100, Number($("yt-watch-pct")?.value || 50)));
  const percentageLimit = Math.max(10, Math.min(600, Number($("yt-watch-pct-limit")?.value || 120)));
  const skipAds = Boolean($("yt-watch-skip-ads")?.checked);
  const likeVideo = Boolean($("yt-watch-like")?.checked);
  const subscribeChannel = Boolean($("yt-watch-sub")?.checked);
  const commentText = $("yt-watch-comment")?.value.trim() || "";
  const channelName = $("yt-watch-channel")?.value.trim() || "";

  let valid = true;
  valid = setFieldError($("yt-watch-account"), !accountId ? "请选择可用的 YouTube 账号" : "") && valid;
  valid = setFieldError($("yt-watch-url"), !videoUrl ? "请输入视频/Shorts 链接或 11 位 ID" : "") && valid;
  if (!valid) return;

  const status = $("yt-watch-status");
  const resultBox = $("yt-watch-result");
  if (status) status.textContent = "正在隔离浏览器中真实播放视频，请勿提前关闭窗口…";
  if (resultBox) { resultBox.classList.add("hidden"); resultBox.innerHTML = ""; }

  await withBusy(evtBtn(), "观看中", async () => {
    try {
      const res = await api("/api/youtube/watch", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          account_id: accountId, video_url: videoUrl,
          duration_seconds: durationSeconds, use_percentage: usePercentage,
          percentage, percentage_limit: percentageLimit,
          like_video: likeVideo, subscribe_channel: subscribeChannel,
          comment_text: commentText, skip_ads: skipAds, channel_name: channelName,
        }),
      });
      const st = res.stats || {};
      const pctText = st.view_percentage != null ? `${st.view_percentage}%` : "—";
      const durText = st.video_duration ? `${st.video_duration}s` : "未知";
      if (status) status.textContent = `观看完成：已看 ${st.view_time || 0} 秒（约 ${pctText}）`;
      if (resultBox) {
        resultBox.classList.remove("hidden");
        resultBox.innerHTML =
          `<div class="platform-callout" role="status"><svg aria-hidden="true"><use href="#i-check"/></svg>`
          + `<div><b>真实观看完成 · ${esc(res.video_id || "")}</b>`
          + `<p>实际观看 <b>${esc(String(st.view_time || 0))} 秒</b>（完播占比 ${esc(pctText)} / 视频总长 ${esc(durText)}）`
          + ` · 点赞：${st.liked ? "已赞" : "未执行"} · 订阅：${st.subscribed ? "已订阅" : "未执行"} · 评论：${st.commented ? "已发布" : "未执行"}</p></div></div>`;
      }
      toast("YouTube 视频观看完成", "ok", 6000);
      refreshTaskQueueBadge();
    } catch (e) {
      if (status) status.textContent = "观看失败：" + e.message;
      toast("YouTube 视频观看失败：" + e.message, "err", 7000);
    }
  });
}

function renderYouTubeWarmupResults() {
  const body = $("yt-warmup-results");
  if (!body) return;
  body.innerHTML = YT_WARMUP_ITEMS.map(item => {
    const url = String(item.url || "");
    const safe = safeUrl(url);
    const linkHtml = safe
      ? `<a href="${esc(safe)}" target="_blank" rel="noopener noreferrer">${esc(url)}</a>`
      : esc(url || "—");
    return `<tr><td class="wrap">${linkHtml}</td>`
      + `<td>${esc(String(item.watched_seconds || 0))} 秒</td>`
      + `<td><span class="pill ${item.liked ? "ok" : ""}">${item.liked ? "已随机点赞" : "仅观看"}</span></td></tr>`;
  }).join("") || empty(3, "暂无养号记录", "i-sparkles", "输入兴趣关键词后点击「启动养号浏览」执行");
}

async function runYouTubeWarmup() {
  const accountId = Number($("yt-warmup-account")?.value || 0);
  const keyword = $("yt-warmup-keyword")?.value.trim() || "";
  const maxVideos = Math.max(1, Math.min(8, Number($("yt-warmup-count")?.value || 2)));
  const watchSeconds = Math.max(5, Math.min(180, Number($("yt-warmup-sec")?.value || 20)));
  const likeProbability = Math.max(0, Math.min(100, Number($("yt-warmup-prob")?.value || 50))) / 100;

  let valid = true;
  valid = setFieldError($("yt-warmup-account"), !accountId ? "请选择可用的 YouTube 账号" : "") && valid;
  valid = setFieldError($("yt-warmup-keyword"), !keyword ? "请输入养号搜索关键词" : "") && valid;
  if (!valid) return;

  const status = $("yt-warmup-status");
  if (status) status.textContent = `正在搜索「${keyword}」并模拟浏览观看（共 ${maxVideos} 条）…`;

  await withBusy(evtBtn(), "养号中", async () => {
    try {
      const res = await api("/api/youtube/warmup", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          account_id: accountId, keyword,
          max_videos: maxVideos, watch_seconds: watchSeconds, like_probability: likeProbability,
        }),
      });
      const sum = res.summary || {};
      YT_WARMUP_ITEMS = Array.isArray(sum.videos) ? sum.videos : [];
      renderYouTubeWarmupResults();
      const likedN = sum.liked_count != null ? sum.liked_count : YT_WARMUP_ITEMS.filter(v => v.liked).length;
      if (status) status.textContent = `养号完成：观看 ${sum.watched_count || YT_WARMUP_ITEMS.length} 条视频，随机点赞 ${likedN} 条`;
      toast(`YouTube 养号完成（观看 ${sum.watched_count || YT_WARMUP_ITEMS.length} 条 / 点赞 ${likedN} 条）`, "ok", 6000);
      refreshTaskQueueBadge();
    } catch (e) {
      if (status) status.textContent = "养号失败：" + e.message;
      toast("YouTube 养号失败：" + e.message, "err", 7000);
    }
  });
}

function renderYouTubeSearchResults() {
  const body = $("yt-search-results");
  if (!body) return;
  if (YT_SEARCH_SCOPE === "channels") {
    body.innerHTML = YT_SEARCH_ITEMS.map((ch, idx) => {
      const handle = String(ch.unique_id || ch.sec_uid || ch.uid || "");
      const url = String(ch.url || (handle ? `https://www.youtube.com/${handle.startsWith("@") ? handle : "channel/" + handle}` : ""));
      const safe = safeUrl(url);
      const av = ch.avatar
        ? `<img class="avatar" src="${esc(safeMediaUrl(ch.avatar))}" alt="" referrerpolicy="no-referrer">`
        : `<span class="wb-avatar-fallback" aria-hidden="true">${esc((ch.nickname || "Y").slice(0, 1))}</span>`;
      return `<tr><td><div class="user-cell">${av}<div><b>${esc(ch.nickname || handle || "未命名频道")}</b><div class="mut">${esc((ch.signature || "").slice(0, 80))}</div></div></div></td>`
        + `<td><code>${esc(handle || "—")}</code></td>`
        + `<td>${fmtNum(ch.follower_count || 0)} 订阅<div class="mut">${fmtNum(ch.aweme_count || 0)} 视频</div></td>`
        + `<td class="acttd"><button class="ghost sm" onclick="quickYouTubeResultAction(${idx},'subscribe')">订阅</button>`
        + (safe ? `<a class="btn ghost sm" href="${esc(safe)}" target="_blank" rel="noopener noreferrer">主页</a>` : "")
        + `</td></tr>`;
    }).join("") || empty(4, "暂无频道搜索结果", "i-search", "输入关键词并选择「频道」范围搜索");
    return;
  }

  body.innerHTML = YT_SEARCH_ITEMS.map((v, idx) => {
    const vid = String(v.video_id || "");
    const title = String(v.title || v.desc || vid || "未命名视频");
    const author = String(v.author_name || "");
    const handle = String(v.channel_handle || v.channel_id || "");
    const url = String(v.source_url || (vid ? `https://www.youtube.com/watch?v=${vid}` : ""));
    const safe = safeUrl(url);
    const dur = v.duration ? `${Math.floor(v.duration / 60)}:${String(v.duration % 60).padStart(2, "0")}` : "";
    return `<tr><td class="wrap" style="max-width:340px"><b>${esc(title.slice(0, 96))}</b><div class="mut">${esc(vid)}${dur ? " · " + esc(dur) : ""}${v.published_text ? " · " + esc(v.published_text) : ""}</div></td>`
      + `<td>${esc(author || "—")}<div class="mut"><code>${esc(handle || "—")}</code></div></td>`
      + `<td>${fmtNum(v.play_count || 0)} 播放</td>`
      + `<td class="acttd">`
      + `<button class="ghost sm" onclick="quickYouTubeResultAction(${idx},'like')">点赞</button>`
      + `<button class="ghost sm" onclick="quickYouTubeResultAction(${idx},'watch')">观看</button>`
      + `<button class="ghost sm" onclick="quickYouTubeResultAction(${idx},'comment')">评论</button>`
      + (safe ? `<a class="btn ghost sm" href="${esc(safe)}" target="_blank" rel="noopener noreferrer">打开</a>` : "")
      + `</td></tr>`;
  }).join("") || empty(4, "暂无 YouTube 搜索结果", "i-search", "输入关键词可筛选搜索视频或频道，并一键带入点赞 / 观看 / 评论");
}

async function searchYouTubeTools() {
  const accountId = Number($("yt-search-account")?.value || 0);
  const keyword = $("yt-search-query")?.value.trim() || "";
  const scope = $("yt-search-scope")?.value || "videos";
  const uploadDate = $("yt-search-date")?.value || "";
  const duration = $("yt-search-dur")?.value || "";
  const sortBy = $("yt-search-sort")?.value || "";
  const limit = Math.max(1, Math.min(120, Number($("yt-search-limit")?.value || 20)));

  let valid = true;
  valid = setFieldError($("yt-search-account"), !accountId ? "请选择可用的 YouTube 账号" : "") && valid;
  valid = setFieldError($("yt-search-query"), !keyword ? "请输入搜索关键词" : "") && valid;
  if (!valid) return;

  const status = $("yt-search-status");
  if (status) status.textContent = "正在搜索 YouTube…";

  await withBusy(evtBtn(), "搜索中", async () => {
    try {
      const res = await api("/api/youtube/search", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          account_id: accountId, keyword, scope,
          upload_date: scope === "videos" ? uploadDate : "",
          duration: scope === "videos" ? duration : "",
          sort_by: scope === "videos" ? sortBy : "",
          limit, max_pages: Math.max(1, Math.min(6, Math.ceil(limit / 15))),
        }),
      });
      YT_SEARCH_SCOPE = scope;
      YT_SEARCH_ITEMS = Array.isArray(res.items) ? res.items : [];
      renderYouTubeSearchResults();
      if (status) {
        status.textContent = res.error
          ? `返回 ${YT_SEARCH_ITEMS.length} 条（${res.source || "api"}）；${res.error}`
          : `共找到 ${YT_SEARCH_ITEMS.length} 条${scope === "channels" ? "频道" : "视频"}（通道：${res.source || "api"}）`;
      }
    } catch (e) {
      YT_SEARCH_ITEMS = [];
      renderYouTubeSearchResults();
      if (status) status.textContent = "搜索失败：" + e.message;
      toast("YouTube 搜索失败：" + e.message, "err");
    }
  });
}

async function quickYouTubeResultAction(index, mode) {
  const item = YT_SEARCH_ITEMS[index];
  if (!item) return;
  const accountId = Number($("yt-search-account")?.value || 0);
  if (!accountId) { toast("请先选择 YouTube 执行账号", "err"); return; }
  const isCh = YT_SEARCH_SCOPE === "channels";
  const targetUrl = isCh
    ? String(item.url || (item.unique_id ? `https://www.youtube.com/${item.unique_id}` : item.sec_uid || ""))
    : String(item.source_url || (item.video_id ? `https://www.youtube.com/watch?v=${item.video_id}` : ""));
  if (!targetUrl) { toast("该条目缺少有效链接", "err"); return; }

  if (mode === "watch") {
    if ($("yt-watch-account")) { $("yt-watch-account").value = String(accountId); $("yt-watch-account")._csSync?.(); }
    if ($("yt-watch-url")) $("yt-watch-url").value = targetUrl;
    globalThis.CreatorHubWorkbench?.showSection?.("youtube-tools", "yt-watch");
    toast("已带入「真实观看」表单，可调整时长后开始观看", "info");
    return;
  }
  if (mode === "comment") {
    if ($("yt-act-account")) { $("yt-act-account").value = String(accountId); $("yt-act-account")._csSync?.(); }
    if ($("yt-act-type")) { $("yt-act-type").value = "comment"; $("yt-act-type")._csSync?.(); }
    syncYouTubeInteractForm();
    if ($("yt-act-target")) $("yt-act-target").value = targetUrl;
    globalThis.CreatorHubWorkbench?.showSection?.("youtube-tools", "yt-interact");
    $("yt-act-comment")?.focus();
    toast("已带入「互动操作 → 发表主评论」，填写内容后执行", "info");
    return;
  }
  const label = mode === "subscribe" ? "订阅该频道" : "点赞该视频";
  const okConfirm = await uiConfirm({
    title: `确认${label}`,
    message: `确认使用当前所选 YouTube 账号对「${item.title || item.nickname || targetUrl}」执行${label}？`,
  });
  if (!okConfirm) return;
  try {
    await api("/api/youtube/interact", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        account_id: accountId,
        action: mode === "subscribe" ? "subscribe" : "like",
        target_url: targetUrl,
        channel_name: $("yt-act-channel")?.value.trim() || "",
      }),
    });
    toast(`YouTube ${label}成功`, "ok", 5000);
    refreshTaskQueueBadge();
  } catch (e) {
    toast(`YouTube ${label}失败：${e.message}`, "err", 7000);
  }
}

function renderYouTubeManagedChannels() {
  const body = $("yt-channel-results");
  if (!body) return;
  body.innerHTML = YT_MANAGED_CHANNELS.map((ch, idx) => {
    const name = String(ch.name || ch.title || "");
    const handle = String(ch.handle || ch.channel_id || "");
    const av = ch.avatar
      ? `<img class="avatar" src="${esc(safeMediaUrl(ch.avatar))}" alt="" referrerpolicy="no-referrer">`
      : `<span class="wb-avatar-fallback" aria-hidden="true">${esc((name || "C").slice(0, 1))}</span>`;
    return `<tr><td><div class="user-cell">${av}<div><b>${esc(name || "未命名频道")}</b></div></div></td>`
      + `<td><code>${esc(handle || "—")}</code></td>`
      + `<td>${esc(ch.subscribers_text || (ch.subscribers_count ? fmtNum(ch.subscribers_count) : "—"))}</td>`
      + `<td><span class="pill ${ch.is_selected ? "ok" : ""}">${ch.is_selected ? "当前默认" : "可切换"}</span></td>`
      + `<td class="acttd"><button class="ghost sm" onclick="applyYouTubeBrandChannel(${idx})">设为操作频道</button></td></tr>`;
  }).join("") || empty(5, "尚未同步多频道列表", "i-user", "点击「同步账号下多频道」读取该 Google 账号下全部个人与品牌频道");
}

function applyYouTubeBrandChannel(index) {
  const ch = YT_MANAGED_CHANNELS[index];
  if (!ch) return;
  const name = String(ch.name || ch.title || ch.handle || "").trim();
  if (!name) return;
  for (const id of ["yt-act-channel", "yt-watch-channel", "pub-yt-channel"]) {
    if ($(id)) $(id).value = name;
  }
  toast(`已将「${name}」设为当前操作品牌频道（互动 / 观看 / 发布已同步填入）`, "ok", 5000);
}

async function syncYouTubeManagedChannels() {
  const accountId = Number($("yt-search-account")?.value || $("yt-act-account")?.value || 0);
  if (!accountId) { toast("请先选择可用的 YouTube 账号", "err"); return; }
  const status = $("yt-search-status");
  if (status) status.textContent = "正在读取当前 Google 账号下的可管理频道列表…";
  await withBusy(evtBtn(), "同步中", async () => {
    try {
      const res = await api("/api/youtube/channels", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ account_id: accountId }),
      });
      YT_MANAGED_CHANNELS = Array.isArray(res.items) ? res.items : [];
      renderYouTubeManagedChannels();
      if (status) {
        status.textContent = res.error
          ? `已读取 ${YT_MANAGED_CHANNELS.length} 个频道；${res.error}`
          : `已同步 ${YT_MANAGED_CHANNELS.length} 个可管理频道（通道：${res.source || "api"}）`;
      }
      toast(`已同步 ${YT_MANAGED_CHANNELS.length} 个 YouTube 频道`, "ok");
    } catch (e) {
      if (status) status.textContent = "同步多频道失败：" + e.message;
      toast("同步多频道失败：" + e.message, "err");
    }
  });
}

// 06-risk-center.js — 风控中心看板、场景方案与分项规则开关、人工验证解除与审计日志。
// ═══════════ 风控中心 ═══════════
let RISK_ACCOUNTS = [];
let RISK_CONFIG = null;
let RISK_DIRTY = false;

function riskDate(value) {
  if (!value) return null;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}
function riskTime(value) {
  const date = riskDate(value);
  return date ? date.toLocaleString() : "—";
}
function autoRunHint(value) {
  const date = riskDate(value);
  if (!date) return "";
  const label = date.getTime() > Date.now() ? `下次最早 ${riskTime(value)}` : "已到期，等待调度";
  return `<div class="mut" title="自动任务的最早调度时间；仍需满足账号风控、并发和队列条件">${esc(label)}</div>`;
}
function riskDuration(seconds) {
  let left = Math.max(0, Math.ceil(Number(seconds) || 0));
  if (!left) return "已到期";
  const days = Math.floor(left / 86400); left %= 86400;
  const hours = Math.floor(left / 3600); left %= 3600;
  const minutes = Math.floor(left / 60), remainder = left % 60;
  return [days ? `${days}天` : "", hours ? `${hours}小时` : "", minutes ? `${minutes}分钟` : "",
    !days && !hours && remainder ? `${remainder}秒` : ""].filter(Boolean).join("");
}
function riskRemaining(value) {
  const date = riskDate(value);
  return date ? riskDuration((date.getTime() - Date.now()) / 1000) : "—";
}
function riskPlatformLabel(platform) { return PF_NAME[platform] || platform || "—"; }
const RISK_KIND_LABELS = {
  read_light: "轻量读取", read_heavy: "重读取", download: "下载", publish: "发布",
  comment: "评论", social: "关注操作", dm: "私信", login: "登录",
};
const RISK_OUTCOME_LABELS = {
  success: "成功", risk: "平台风控", auth: "登录失效", network: "网络异常",
  business: "业务异常", manual: "人工操作",
};
const RISK_MODULE_LABELS = {
  cooldown: "异常冷却恢复",
  write_limits: "写操作频控",
  pacing: "读写防抖休息",
  quiet_hours: "夜间休眠",
  network_guard: "同出口防连坐",
  jitter: "随机错峰",
  native_write_gate: "写入环境门禁",
};

const RISK_PRESETS = {
  off: {
    label: "关闭风控",
    risk_control: {
      enabled: false,
      cooldown_enabled: false,
      write_limits_enabled: false,
      pacing_enabled: false,
      network_guard_enabled: false,
      jitter_enabled: false,
    },
    schedule: {
      quiet_hours_enabled: false,
      quiet_hours_include_reads: false,
      native_write_gate_enabled: false,
    },
  },
  light: {
    label: "轻度防护",
    risk_control: {
      enabled: true,
      mode: "custom",
      cooldown_enabled: true,
      write_limits_enabled: false,
      pacing_enabled: true,
      network_guard_enabled: false,
      jitter_enabled: true,
      cooldown_steps_seconds: [900, 3600, 10800, 43200],
      recovery_probe_gap_seconds: 600,
      recovery_successes: 2,
      read_light_gap_seconds: 5,
      read_heavy_gap_seconds: 15,
      operation_gap_min_seconds: 3,
      operation_gap_max_seconds: 8,
      session_operation_limit: 0,
      session_rest_min_seconds: 120,
      session_rest_max_seconds: 300,
      network_retry_jitter_seconds: 15,
    },
    schedule: {
      quiet_hours_enabled: false,
      quiet_hours_include_reads: false,
      quiet_hours_wake_jitter_minutes: 0,
      scan_jitter: 0.1,
      comment_jitter: 0.2,
      xhs_dm_poll_jitter: 0.15,
      initial_scan_spread_seconds: 20,
      native_write_gate_enabled: false,
    },
  },
  balanced: {
    label: "稳妥防护",
    risk_control: {
      enabled: true,
      mode: "custom",
      cooldown_enabled: true,
      write_limits_enabled: true,
      pacing_enabled: true,
      network_guard_enabled: true,
      jitter_enabled: true,
      cooldown_steps_seconds: [1800, 7200, 21600, 86400],
      recovery_probe_gap_seconds: 600,
      recovery_successes: 3,
      read_light_gap_seconds: 15,
      read_heavy_gap_seconds: 45,
      operation_gap_min_seconds: 6,
      operation_gap_max_seconds: 18,
      session_operation_limit: 15,
      session_rest_min_seconds: 120,
      session_rest_max_seconds: 300,
      network_group_concurrency: 1,
      network_group_risk_accounts: 2,
      network_group_risk_window_seconds: 900,
      network_group_cooldown_seconds: 7200,
      shared_write_gap_seconds: 180,
      comment_min_gap_seconds: 300, comment_hourly_cap: 6, comment_daily_cap: 20,
      social_min_gap_seconds: 480, social_hourly_cap: 4, social_daily_cap: 15,
      dm_min_gap_seconds: 480, dm_hourly_cap: 4, dm_daily_cap: 15,
      publish_min_gap_seconds: 3600, publish_hourly_cap: 2, publish_daily_cap: 5,
      combined_action_hourly_cap: 6, combined_action_daily_cap: 20,
      network_retry_jitter_seconds: 30,
    },
    schedule: {
      quiet_hours_enabled: true,
      quiet_hours_include_reads: true,
      active_hours_start: 8,
      active_hours_end: 24,
      quiet_hours_wake_jitter_minutes: 30,
      scan_jitter: 0.15,
      comment_jitter: 0.3,
      xhs_dm_poll_jitter: 0.25,
      initial_scan_spread_seconds: 45,
      native_write_gate_enabled: false,
    },
  },
  strict: {
    label: "严格保守",
    risk_control: {
      enabled: true,
      mode: "custom",
      cooldown_enabled: true,
      write_limits_enabled: true,
      pacing_enabled: true,
      network_guard_enabled: true,
      jitter_enabled: true,
      cooldown_steps_seconds: [1800, 7200, 21600, 86400],
      recovery_probe_gap_seconds: 600,
      recovery_successes: 3,
      read_light_gap_seconds: 20,
      read_heavy_gap_seconds: 60,
      operation_gap_min_seconds: 8,
      operation_gap_max_seconds: 25,
      session_operation_limit: 12,
      session_rest_min_seconds: 180,
      session_rest_max_seconds: 480,
      network_group_concurrency: 1,
      network_group_risk_accounts: 2,
      network_group_risk_window_seconds: 900,
      network_group_cooldown_seconds: 7200,
      shared_write_gap_seconds: 300,
      comment_min_gap_seconds: 600, comment_hourly_cap: 3, comment_daily_cap: 10,
      social_min_gap_seconds: 900, social_hourly_cap: 2, social_daily_cap: 8,
      dm_min_gap_seconds: 900, dm_hourly_cap: 2, dm_daily_cap: 8,
      publish_min_gap_seconds: 7200, publish_hourly_cap: 1, publish_daily_cap: 3,
      combined_action_hourly_cap: 3, combined_action_daily_cap: 10,
      network_retry_jitter_seconds: 30,
    },
    schedule: {
      quiet_hours_enabled: true,
      quiet_hours_include_reads: true,
      active_hours_start: 8,
      active_hours_end: 24,
      quiet_hours_wake_jitter_minutes: 35,
      scan_jitter: 0.15,
      comment_jitter: 0.4,
      xhs_dm_poll_jitter: 0.35,
      initial_scan_spread_seconds: 60,
      native_write_gate_enabled: true,
      native_write_require_system_chrome: true,
      native_write_require_verified_proxy: true,
      native_write_proxy_max_age_seconds: 86400,
    },
  },
};

function openRiskRulesSection() {
  if (typeof switchTab === "function") switchTab("risk-control", true);
  globalThis.CreatorHubWorkbench?.showSection?.("risk-control", "rules");
}

function setRiskConfigMsg(text, state = "") {
  const el = $("risk-config-msg");
  if (!el) return;
  el.textContent = text || "";
  if (state) el.dataset.state = state;
  else el.removeAttribute("data-state");
}

async function refreshRiskCenter(force = false, announce = force) {
  const isCurrent = beginViewRequest("risk-center");
  try {
    const shouldFillConfig = (!RISK_CONFIG || (force && !RISK_DIRTY));
    const configPromise = shouldFillConfig ? api("/api/risk-control/config") : Promise.resolve(RISK_CONFIG);
    const platformQuery = GLOBAL_MODE ? "" : ("?platform=" + encodeURIComponent(PLATFORM));
    const [summary, accounts, config] = await Promise.all([
      api("/api/risk-control/summary" + platformQuery),
      api("/api/risk-control/accounts" + platformQuery),
      configPromise,
    ]);
    if (!isCurrent()) return;
    RISK_ACCOUNTS = accounts;
    RISK_CONFIG = config;
    renderRiskSummary(summary);
    renderRiskAccounts();
    if (shouldFillConfig) fillRiskConfig(config);
    if (announce) toast("风控状态已刷新", "ok");
  } catch (e) {
    if (isCurrent() && (force || CURRENT_TAB === "risk-control")) toast("风控中心加载失败：" + e.message, "err");
  }
}

function renderRiskSummary(summary) {
  const counts = summary.counts || {};
  $("risk-stat-normal").textContent = counts.normal || 0;
  $("risk-stat-cooldown").textContent = (counts.cooldown || 0) + (counts.network_circuit || 0) + (counts.write_paused || 0) + (counts.network_backoff || 0);
  $("risk-stat-recovering").textContent = counts.recovering || 0;
  $("risk-stat-invalid").textContent = (counts.auth_invalid || 0) + (counts.proxy_error || 0) + (counts.verification_required || 0);
  $("risk-stat-blocked").textContent = summary.blocked_tasks || 0;
  $("risk-stat-today").textContent = summary.risk_events_today || 0;
  if ($("tb-risk")) $("tb-risk").textContent = summary.abnormal || 0;

  const banner = $("risk-status-policy-banner");
  if (banner) {
    const modules = Array.isArray(summary.active_modules) ? summary.active_modules : [];
    const enabled = Boolean(summary.policy_enabled);
    const active = (enabled && modules.length > 0) || Boolean(summary.native_write_gate_enabled);
    banner.dataset.state = active ? "on" : "off";
    const titleEl = $("risk-status-policy-title");
    const descEl = $("risk-status-policy-desc");
    if (!active) {
      if (titleEl) titleEl.textContent = "风控规则当前未开启";
      if (descEl) descEl.textContent = "所有采集、发布、评论与互动任务将直接执行，不做额外拦截或冷却。";
    } else {
      const names = modules.map(key => RISK_MODULE_LABELS[key] || key);
      if (titleEl) titleEl.textContent = `风控保护运行中（${names.length} 项）`;
      if (descEl) descEl.textContent = "已生效：" + names.join(" · ");
    }
  }
}

function riskAccountWait(account, now = Date.now()) {
  if (account.manual_review_required || account.status === "verification_required") {
    return { label: "等待人工验证", until: null, waiting: true, manual: true,
      title: "请在账号浏览器中处理平台验证，确认完成后填写原因并人工解除暂停" };
  }
  const deadlines = [
    [account.cooldown_until, "风险冷却"], [account.next_probe_at, "下次探测"],
    [account.retry_not_before, "网络退避"], [account.session_rest_until, "连续操作休息"],
    [account.operation_not_before, "操作间隔"],
  ].map(([until, label]) => ({ until, label, time: riskDate(until)?.getTime() || 0 }))
    .filter(item => item.time > now).sort((a, b) => b.time - a.time);
  const hold = deadlines[0];
  return hold ? { ...hold, waiting: true, manual: false,
    title: `${hold.label}，最早 ${riskTime(hold.until)} 再探测` }
    : { label: account.status === "recovering" ? "已到探测时间" : "无需等待",
      until: null, waiting: false, manual: false, title: "执行一次受风控闸门约束的轻量账号探测" };
}

function renderRiskAccounts() {
  const tbody = $("risk-account-table");
  if (!tbody) return;
  const query = ($("risk-account-search")?.value || "").trim().toLowerCase();
  const status = $("risk-status-filter")?.value || "";
  const rows = RISK_ACCOUNTS.filter(account => {
    if (status && account.status !== status) return false;
    if (!query) return true;
    return [account.nickname, account.reason, account.proxy, account.status_label]
      .some(value => String(value || "").toLowerCase().includes(query));
  });
  if ($("risk-filter-count")) $("risk-filter-count").textContent = `显示 ${rows.length} / ${RISK_ACCOUNTS.length}`;
  tbody.innerHTML = rows.map(account => {
    const progress = account.risk_level > 0
      ? Math.min(100, Math.round((account.recovery_successes || 0) * 100 / Math.max(1, account.recovery_target || 1)))
      : 100;
    const wait = riskAccountWait(account);
    const timing = wait.until
      ? `<b>${esc(wait.label)} · ${esc(riskRemaining(wait.until))}</b><small>最早 ${esc(riskTime(wait.until))}</small>`
      : `<span class="mut">${esc(wait.label)}</span>${wait.manual ? "<small>浏览器处理后人工解除</small>" : ""}`;
    const queue = account.queued_tasks || { total: 0 };
    const reason = account.reason || "未检测到风险信号";
    const actualAccountId = account.platform_account_id
      ? `${account.platform_account_id_label || "账号 ID"} ${account.platform_account_id}`
      : "尚未获取平台账号 ID";
    return `<tr>
      <td><div class="risk-account"><b>${esc(account.nickname || "未命名账号")}</b><small title="${esc(actualAccountId)}">${esc(riskPlatformLabel(account.platform))} · ${esc(actualAccountId)}</small></div></td>
      <td><div style="display:flex;align-items:center;gap:5px;flex-wrap:wrap"><span class="risk-status ${esc(account.status_tone)}">${esc(account.status_label)}</span><span class="pill bare num">L${Number(account.risk_level) || 0}</span></div></td>
      <td><div class="risk-reason"><span title="${esc(reason)}">${esc(reason)}</span><small>${account.last_risk_at ? "触发于 " + esc(riskTime(account.last_risk_at)) : "暂无风险记录"}</small></div></td>
      <td><div class="risk-account">${timing}<div class="risk-progress" style="margin-top:4px"><div class="risk-progress-track"><i style="width:${progress}%"></i></div><span>${account.risk_level > 0 ? `${account.recovery_successes}/${account.recovery_target}` : "完成"}</span></div></div></td>
      <td><b class="num">${account.blocked_tasks || 0} / ${queue.total || 0}</b><div class="mut" style="font-size:11px" title="${esc(account.latest_block_reason || "")}">受阻 / 待执行${account.task_next_allowed_at ? ` · ${esc(riskRemaining(account.task_next_allowed_at))}` : ""}</div></td>
      <td><div class="risk-account"><span>${account.proxy ? `<code>${esc(account.proxy)}</code>` : '<span style="color:var(--warn)">⚠️ 本机直连</span>'}</span><small>${esc(account.proxy_status || "unknown")} · ${esc(account.network_key || "—")}</small>${account.proxy_warning ? `<small style="color:var(--warn)" title="${esc(account.proxy_warning)}">⚠️ ${esc(account.proxy_warning)}</small>` : ""}</div></td>
      <td class="acttd">
        <button class="ghost sm" onclick="probeRiskAccount(${account.account_id})" ${wait.waiting ? "disabled" : ""} title="${esc(wait.title)}">${wait.manual ? "待验证" : wait.waiting ? "等待探测" : "探测"}</button>
        <button class="ghost sm" onclick="showRiskEvents(${account.account_id})">记录</button>
        <button class="ghost sm" onclick="openAccountBrowser(${account.account_id})">浏览器</button>
        ${account.status !== "normal" ? `<button class="ghost sm danger" onclick="clearRiskAccount(${account.account_id})">解除</button>` : ""}
      </td>
    </tr>`;
  }).join("") || empty(7, "没有匹配的账号状态", "i-shield", "调整筛选条件或先添加平台账号");
}

function _riskValNum(id, fallback = 0) {
  const v = Number($(id)?.value);
  return Number.isFinite(v) ? v : fallback;
}
function _riskFmtHour(hour) {
  const h = Number(hour) || 0;
  if (h <= 24) return `${String(h).padStart(2, "0")}:00`;
  return `次日${String(h - 24).padStart(2, "0")}:00`;
}

function detectRiskPreset() {
  const enabled = !!$("risk-enabled")?.checked;
  const nativeGate = !!$("risk-native-gate-enabled")?.checked;
  if (!enabled && !nativeGate) return "off";
  if (!enabled) return "";
  const flags = {
    cooldown: !!$("risk-cooldown-enabled")?.checked,
    write_limits: !!$("risk-write-limits-enabled")?.checked,
    pacing: !!$("risk-pacing-enabled")?.checked,
    quiet_hours: !!$("risk-quiet-enabled")?.checked,
    network_guard: !!$("risk-network-guard-enabled")?.checked,
    jitter: !!$("risk-jitter-enabled")?.checked,
    native_gate: nativeGate,
  };
  if (flags.cooldown && !flags.write_limits && flags.pacing && !flags.quiet_hours && !flags.network_guard && flags.jitter && !flags.native_gate
      && _riskValNum("risk-read-light") === 5 && _riskValNum("risk-session-limit") === 0) {
    return "light";
  }
  if (flags.cooldown && flags.write_limits && flags.pacing && flags.quiet_hours && flags.network_guard && flags.jitter && !flags.native_gate
      && _riskValNum("risk-comment-gap") === 5 && _riskValNum("risk-publish-gap") === 60) {
    return "balanced";
  }
  if (flags.cooldown && flags.write_limits && flags.pacing && flags.quiet_hours && flags.network_guard && flags.jitter && flags.native_gate
      && _riskValNum("risk-comment-gap") === 10 && _riskValNum("risk-publish-gap") === 120) {
    return "strict";
  }
  return "";
}

function syncRiskConfigUI() {
  const enabled = !!$("risk-enabled")?.checked;
  const modulesGrid = $("risk-modules-grid");
  if (modulesGrid) modulesGrid.classList.toggle("is-master-off", !enabled);
  const offHint = $("risk-master-off-hint");
  if (offHint) offHint.hidden = enabled;

  const nativeOn = !!$("risk-native-gate-enabled")?.checked;
  const nativeSub = $("risk-native-gate-sub");
  if (nativeSub) nativeSub.classList.toggle("is-disabled", !nativeOn);

  const moduleChecks = [
    ["cooldown", "risk-cooldown-enabled"],
    ["write_limits", "risk-write-limits-enabled"],
    ["pacing", "risk-pacing-enabled"],
    ["quiet_hours", "risk-quiet-enabled"],
    ["network_guard", "risk-network-guard-enabled"],
    ["jitter", "risk-jitter-enabled"],
  ];

  const activeNames = [];
  moduleChecks.forEach(([key, id]) => {
    const checked = !!$(id)?.checked;
    const effective = enabled && checked;
    const card = document.querySelector(`.risk-module[data-risk-module="${key}"]`);
    if (card) card.classList.toggle("is-active", effective);
    const badge = $(`risk-badge-${key}`);
    if (badge) {
      badge.textContent = effective ? "生效中" : (checked && !enabled ? "总开关已关" : "未开启");
    }
    if (effective) activeNames.push(key);
  });

  // 各模块精简参数预览
  const stepsStr = ($("risk-cooldown-steps")?.value || "").split(/[,，\s]+/).filter(Boolean).join("/");
  if ($("risk-summary-cooldown")) {
    $("risk-summary-cooldown").textContent =
      `阶梯 ${stepsStr || "—"} 分 · 探测间隔 ${_riskValNum("risk-probe-gap")} 分 · 成功 ${_riskValNum("risk-recovery-count")} 次恢复`;
  }
  if ($("risk-summary-write_limits")) {
    const cGap = _riskValNum("risk-comment-gap"), cH = _riskValNum("risk-comment-hourly"), cD = _riskValNum("risk-comment-daily");
    const pGap = _riskValNum("risk-publish-gap"), pD = _riskValNum("risk-publish-daily");
    const sh = _riskValNum("risk-shared-write");
    const parts = [];
    if (sh > 0) parts.push(`共享写间隔 ${sh}分`);
    parts.push(`评论 ${cGap ? cGap + "分" : "不限"}/${cH ? cH + "次/时" : "不限"}/${cD ? cD + "次/日" : "不限"}`);
    parts.push(`发布 ${pGap ? pGap + "分" : "不限"}/${pD ? pD + "次/日" : "不限"}`);
    $("risk-summary-write_limits").textContent = parts.join(" · ");
  }
  if ($("risk-summary-pacing")) {
    const rl = _riskValNum("risk-read-light"), rh = _riskValNum("risk-read-heavy");
    const omin = _riskValNum("risk-operation-min"), omax = _riskValNum("risk-operation-max");
    const slim = _riskValNum("risk-session-limit"), rmin = _riskValNum("risk-rest-min"), rmax = _riskValNum("risk-rest-max");
    $("risk-summary-pacing").textContent =
      `轻/重读 ${rl}/${rh}秒 · 跨功能 ${omin}–${omax}秒 · ${slim > 0 ? `连续 ${slim}次休 ${rmin}–${rmax}秒` : "关闭连续休息"}`;
  }
  if ($("risk-summary-quiet_hours")) {
    const st = _riskFmtHour(_riskValNum("risk-active-start", 8));
    const ed = _riskFmtHour(_riskValNum("risk-active-end", 24));
    const inc = !!$("risk-quiet-include-reads")?.checked;
    const jit = _riskValNum("risk-quiet-jitter");
    $("risk-summary-quiet_hours").textContent =
      `活跃 ${st}–${ed} · ${inc ? "含后台监控与采集" : "仅限制自动写操作"}${jit > 0 ? ` · ±${jit}分错峰` : ""}`;
  }
  if ($("risk-summary-network_guard")) {
    const conc = _riskValNum("risk-network-concurrency", 1);
    const accs = _riskValNum("risk-network-accounts");
    const win = _riskValNum("risk-network-window");
    const cd = _riskValNum("risk-network-cooldown");
    $("risk-summary-network_guard").textContent =
      `同出口并发 ${conc} · ${accs >= 2 ? `${win}分内 ${accs}号命中熔断 ${cd}分` : "关闭多号熔断"}`;
  }
  if ($("risk-summary-jitter")) {
    const sj = _riskValNum("risk-scan-jitter"), cj = _riskValNum("risk-comment-jitter");
    const dj = _riskValNum("risk-dm-poll-jitter"), sp = _riskValNum("risk-initial-spread");
    const rj = _riskValNum("risk-retry-jitter");
    $("risk-summary-jitter").textContent =
      `扫描 +${sj}% · 评论 +${cj}% · 私信 +${dj}% · 首跑 ${sp}秒 · 重试 ${rj}秒`;
  }

  // 场景方案高亮
  const activePreset = detectRiskPreset();
  document.querySelectorAll(".risk-preset[data-risk-preset]").forEach(btn => {
    btn.classList.toggle("active", btn.dataset.riskPreset === activePreset);
  });

  // 顶部态势 Hero
  const hero = $("risk-rules-hero");
  const titleEl = $("risk-hero-title");
  const pillEl = $("risk-hero-pill");
  const descEl = $("risk-hero-desc");
  const chipsEl = $("risk-hero-chips");
  if (!hero) return;

  if (!enabled && !nativeOn) {
    hero.dataset.state = "off";
    titleEl.textContent = "风控规则当前全部关闭";
    pillEl.textContent = "默认不拦截";
    descEl.textContent = "所有采集、发布、评论与互动任务将直接按计划执行，不做额外拦截、冷却或随机延迟。如需防护，可在下方一键套用方案或单独勾选规则。";
    if (chipsEl) { chipsEl.hidden = true; chipsEl.innerHTML = ""; }
  } else if (!enabled && nativeOn) {
    hero.dataset.state = "empty";
    titleEl.textContent = "统一风控已关闭（仅 native 写入环境门禁开启）";
    pillEl.textContent = "1 项环境门禁";
    descEl.textContent = "统一频控、冷却与休眠均未开启；仅高级维护中的 native 写入环境门禁生效，可在下方「高级与维护参数」中关闭。";
    if (chipsEl) {
      chipsEl.hidden = false;
      chipsEl.innerHTML = `<span class="risk-active-chip env">native 写入环境门禁</span>`;
    }
  } else if (enabled && activeNames.length === 0 && !nativeOn) {
    hero.dataset.state = "empty";
    titleEl.textContent = "总开关已开启，但尚未启用任何子规则";
    pillEl.textContent = "0 项生效";
    descEl.textContent = "当前仍不会对任务做额外拦截或延迟。请点击下方快捷方案，或勾选需要的分项规则开关后保存。";
    if (chipsEl) { chipsEl.hidden = true; chipsEl.innerHTML = ""; }
  } else {
    hero.dataset.state = "on";
    const totalActive = activeNames.length + (nativeOn ? 1 : 0);
    const presetLabel = activePreset && RISK_PRESETS[activePreset] ? RISK_PRESETS[activePreset].label : "自定义组合";
    titleEl.textContent = `统一风控已开启 · ${presetLabel}`;
    pillEl.textContent = `已启用 ${totalActive} 项规则`;
    descEl.textContent = "仅下方标注「生效中」的规则会参与后台调度；所有参数所见即所得，保存后立即生效。";
    if (chipsEl) {
      chipsEl.hidden = false;
      const chipHtml = activeNames.map(key => `<span class="risk-active-chip">${esc(RISK_MODULE_LABELS[key] || key)}</span>`);
      if (nativeOn) chipHtml.push(`<span class="risk-active-chip env">写入环境门禁</span>`);
      chipsEl.innerHTML = chipHtml.join("");
    }
  }
}

function onRiskMasterToggle() {
  RISK_DIRTY = true;
  syncRiskConfigUI();
  setRiskConfigMsg("有未保存修改 · 点击「保存并立即生效」应用", "dirty");
}

function onRiskModuleToggle(moduleKey) {
  const idMap = {
    cooldown: "risk-cooldown-enabled",
    write_limits: "risk-write-limits-enabled",
    pacing: "risk-pacing-enabled",
    quiet_hours: "risk-quiet-enabled",
    network_guard: "risk-network-guard-enabled",
    jitter: "risk-jitter-enabled",
  };
  const checked = !!$(idMap[moduleKey])?.checked;
  if (checked && $("risk-enabled") && !$("risk-enabled").checked) {
    $("risk-enabled").checked = true;
  }
  // 首次单独开启随机错峰时若参数全为 0，自动填入温和默认错峰参数，避免开启后无效果
  if (checked && moduleKey === "jitter") {
    const allZero = ["risk-scan-jitter", "risk-comment-jitter", "risk-dm-poll-jitter", "risk-initial-spread", "risk-retry-jitter"]
      .every(id => _riskValNum(id) <= 0);
    if (allZero) {
      $("risk-scan-jitter").value = 15;
      $("risk-comment-jitter").value = 30;
      $("risk-dm-poll-jitter").value = 25;
      $("risk-initial-spread").value = 45;
      $("risk-retry-jitter").value = 30;
    }
  }
  if (checked && moduleKey === "quiet_hours") {
    if (_riskValNum("risk-active-end") <= _riskValNum("risk-active-start")) {
      $("risk-active-start").value = 8;
      $("risk-active-end").value = 24;
    }
  }
  RISK_DIRTY = true;
  syncRiskConfigUI();
  setRiskConfigMsg("有未保存修改 · 点击「保存并立即生效」应用", "dirty");
}

function onRiskFieldChange() {
  RISK_DIRTY = true;
  syncRiskConfigUI();
  setRiskConfigMsg("有未保存修改 · 点击「保存并立即生效」应用", "dirty");
}

function applyRiskPreset(presetKey) {
  const preset = RISK_PRESETS[presetKey];
  if (!preset) return;
  const r = preset.risk_control || {};
  const s = preset.schedule || {};
  const setVal = (id, val) => { const el = $(id); if (el && val !== undefined) el.value = val; };
  const setChk = (id, val) => { const el = $(id); if (el && val !== undefined) el.checked = !!val; };

  setChk("risk-enabled", r.enabled);
  setChk("risk-cooldown-enabled", r.cooldown_enabled);
  setChk("risk-write-limits-enabled", r.write_limits_enabled);
  setChk("risk-pacing-enabled", r.pacing_enabled);
  setChk("risk-network-guard-enabled", r.network_guard_enabled);
  setChk("risk-jitter-enabled", r.jitter_enabled);

  if (Array.isArray(r.cooldown_steps_seconds)) setVal("risk-cooldown-steps", r.cooldown_steps_seconds.map(v => v / 60).join(", "));
  if (r.recovery_probe_gap_seconds !== undefined) setVal("risk-probe-gap", r.recovery_probe_gap_seconds / 60);
  setVal("risk-recovery-count", r.recovery_successes);
  setVal("risk-read-light", r.read_light_gap_seconds);
  setVal("risk-read-heavy", r.read_heavy_gap_seconds);
  setVal("risk-operation-min", r.operation_gap_min_seconds);
  setVal("risk-operation-max", r.operation_gap_max_seconds);
  setVal("risk-session-limit", r.session_operation_limit);
  setVal("risk-rest-min", r.session_rest_min_seconds);
  setVal("risk-rest-max", r.session_rest_max_seconds);
  setVal("risk-retry-jitter", r.network_retry_jitter_seconds);
  setVal("risk-network-concurrency", r.network_group_concurrency);
  setVal("risk-network-accounts", r.network_group_risk_accounts);
  if (r.network_group_risk_window_seconds !== undefined) setVal("risk-network-window", r.network_group_risk_window_seconds / 60);
  if (r.network_group_cooldown_seconds !== undefined) setVal("risk-network-cooldown", r.network_group_cooldown_seconds / 60);
  if (r.shared_write_gap_seconds !== undefined) setVal("risk-shared-write", r.shared_write_gap_seconds / 60);
  setVal("risk-combined-hourly", r.combined_action_hourly_cap);
  setVal("risk-combined-daily", r.combined_action_daily_cap);
  ["comment", "social", "dm", "publish"].forEach(key => {
    if (r[`${key}_min_gap_seconds`] !== undefined) setVal(`risk-${key}-gap`, r[`${key}_min_gap_seconds`] / 60);
    setVal(`risk-${key}-hourly`, r[`${key}_hourly_cap`]);
    setVal(`risk-${key}-daily`, r[`${key}_daily_cap`]);
  });

  setChk("risk-quiet-enabled", s.quiet_hours_enabled);
  setChk("risk-quiet-include-reads", s.quiet_hours_include_reads);
  setVal("risk-active-start", s.active_hours_start);
  setVal("risk-active-end", s.active_hours_end);
  setVal("risk-quiet-jitter", s.quiet_hours_wake_jitter_minutes);
  if (s.scan_jitter !== undefined) setVal("risk-scan-jitter", Math.round(s.scan_jitter * 100));
  if (s.comment_jitter !== undefined) setVal("risk-comment-jitter", Math.round(s.comment_jitter * 100));
  if (s.xhs_dm_poll_jitter !== undefined) setVal("risk-dm-poll-jitter", Math.round(s.xhs_dm_poll_jitter * 100));
  setVal("risk-initial-spread", s.initial_scan_spread_seconds);
  setChk("risk-native-gate-enabled", s.native_write_gate_enabled);
  setChk("risk-native-chrome", s.native_write_require_system_chrome);
  setChk("risk-native-proxy", s.native_write_require_verified_proxy);
  if (s.native_write_proxy_max_age_seconds !== undefined) setVal("risk-native-proxy-age", Math.round(s.native_write_proxy_max_age_seconds / 3600));

  RISK_DIRTY = true;
  syncRiskConfigUI();
  setRiskConfigMsg(`已套用「${preset.label}」方案 · 点击「保存并立即生效」应用`, "dirty");
}

function resetRiskConfigToOff() {
  applyRiskPreset("off");
}

function fillRiskConfig(config) {
  if (!config) return;
  const r = config.risk_control || {}, s = config.schedule || {};
  const set = (id, value) => { const el = $(id); if (el) { el.value = value ?? ""; if (el._csSync) el._csSync(); } };
  const setChk = (id, value) => { const el = $(id); if (el) el.checked = !!value; };

  setChk("risk-enabled", r.enabled);
  setChk("risk-cooldown-enabled", r.cooldown_enabled);
  setChk("risk-write-limits-enabled", r.write_limits_enabled);
  setChk("risk-pacing-enabled", r.pacing_enabled);
  setChk("risk-network-guard-enabled", r.network_guard_enabled);
  setChk("risk-jitter-enabled", r.jitter_enabled);

  set("risk-retention", r.event_retention_days);
  set("risk-read-light", r.read_light_gap_seconds);
  set("risk-read-heavy", r.read_heavy_gap_seconds);
  set("risk-operation-min", r.operation_gap_min_seconds);
  set("risk-operation-max", r.operation_gap_max_seconds);
  set("risk-session-limit", r.session_operation_limit);
  set("risk-rest-min", r.session_rest_min_seconds);
  set("risk-rest-max", r.session_rest_max_seconds);
  set("risk-retry-jitter", r.network_retry_jitter_seconds);
  set("risk-scan-jitter", Math.round((s.scan_jitter || 0) * 100));
  set("risk-comment-jitter", Math.round((s.comment_jitter || 0) * 100));
  set("risk-dm-poll-jitter", Math.round((s.xhs_dm_poll_jitter || 0) * 100));
  set("risk-initial-spread", s.initial_scan_spread_seconds);
  set("risk-recovery-count", r.recovery_successes);
  set("risk-probe-gap", (r.recovery_probe_gap_seconds || 0) / 60);
  set("risk-cooldown-steps", (r.cooldown_steps_seconds || []).map(v => v / 60).join(", "));
  set("risk-network-concurrency", r.network_group_concurrency);
  set("risk-network-accounts", r.network_group_risk_accounts);
  set("risk-network-window", (r.network_group_risk_window_seconds || 0) / 60);
  set("risk-network-cooldown", (r.network_group_cooldown_seconds || 0) / 60);
  set("risk-account-check", (s.account_check_interval_seconds || 0) / 60);
  set("risk-captcha-wait", (s.douyin_captcha_wait_seconds || 0) / 60);
  setChk("risk-quiet-enabled", s.quiet_hours_enabled);
  setChk("risk-quiet-include-reads", s.quiet_hours_include_reads);
  set("risk-active-start", s.active_hours_start);
  set("risk-active-end", s.active_hours_end);
  set("risk-quiet-jitter", s.quiet_hours_wake_jitter_minutes ?? 0);
  setChk("risk-native-gate-enabled", s.native_write_gate_enabled);
  setChk("risk-native-chrome", s.native_write_require_system_chrome !== false);
  setChk("risk-native-proxy", s.native_write_require_verified_proxy !== false);
  set("risk-native-proxy-age", Math.round((s.native_write_proxy_max_age_seconds ?? 86400) / 3600));
  [["comment", "comment"], ["social", "social"], ["dm", "dm"], ["publish", "publish"]].forEach(([id, key]) => {
    set(`risk-${id}-gap`, (r[`${key}_min_gap_seconds`] || 0) / 60);
    set(`risk-${id}-hourly`, r[`${key}_hourly_cap`]);
    set(`risk-${id}-daily`, r[`${key}_daily_cap`]);
  });
  set("risk-shared-write", (r.shared_write_gap_seconds || 0) / 60);
  set("risk-combined-hourly", r.combined_action_hourly_cap);
  set("risk-combined-daily", r.combined_action_daily_cap);

  const legacyNote = $("risk-legacy-mode-note");
  if (legacyNote) legacyNote.hidden = !(r.enabled && r.mode === "conservative");

  if ($("risk-admin-token-btn")) {
    $("risk-admin-token-btn").style.display = config.admin_token_required ? "" : "none";
    let configured = false;
    try { configured = !!sessionStorage.getItem("creatorhub-risk-admin-token"); } catch (e) {}
    $("risk-admin-token-btn").innerHTML = `${ic("i-shield")}${configured ? "管理口令已设置" : "设置管理口令"}`;
  }
  RISK_DIRTY = false;
  syncRiskConfigUI();
}

async function setRiskAdminToken() {
  const token = await uiPrompt({
    title: "设置本次会话的风控管理口令",
    hint: "口令只保存在当前浏览器标签会话中。留空会清除已经保存的口令。",
    placeholder: "CREATORHUB_ADMIN_TOKEN", secret: true,
  });
  if (token === null) return;
  try {
    if (token.trim()) sessionStorage.setItem("creatorhub-risk-admin-token", token.trim());
    else sessionStorage.removeItem("creatorhub-risk-admin-token");
  } catch (e) {}
  fillRiskConfig(RISK_CONFIG);
  toast(token.trim() ? "管理口令已保存到当前会话" : "管理口令已清除", "ok");
}

function _revealRiskField(field) {
  if (!field) return;
  for (let d = field.closest("details"); d; d = d.parentElement?.closest("details")) d.open = true;
  field.focus?.();
}

function riskNumber(id, multiplier = 1) {
  const field = $(id), raw = String(field.value ?? "").trim(), value = Number(raw);
  field.removeAttribute("aria-invalid");
  if (!raw || !Number.isFinite(value) || value < Number(field.min || 0)
      || (field.max !== undefined && field.max !== "" && value > Number(field.max))) {
    field.setAttribute("aria-invalid", "true");
    _revealRiskField(field);
    throw new Error((field.labels?.[0]?.textContent || id) + "填写不正确，请检查取值范围");
  }
  return Math.round(value * multiplier);
}

async function saveRiskConfig() {
  const restore = btnLoading(evtBtn() || $("risk-save-btn"), "保存中");
  INFLIGHT++; _barSync();
  try {
    const stepsField = $("risk-cooldown-steps");
    const steps = stepsField.value.split(/[,，\s]+/).filter(Boolean).map(Number);
    if (!steps.length || steps.length > 8 || steps.some(v => !Number.isFinite(v) || v <= 0)) {
      _revealRiskField(stepsField);
      throw new Error("阶梯冷却时长需要填写 1–8 个正数（分钟）");
    }
    const stepSeconds = steps.map(v => Math.round(v * 60));
    for (let i = 1; i < stepSeconds.length; i++) {
      if (stepSeconds[i] < stepSeconds[i - 1]) {
        _revealRiskField(stepsField);
        throw new Error("阶梯冷却时长须按由短到长排列（例如 30, 120, 360, 1440）");
      }
    }
    const r = {
      enabled: $("risk-enabled").checked,
      mode: "custom",
      cooldown_enabled: $("risk-cooldown-enabled").checked,
      write_limits_enabled: $("risk-write-limits-enabled").checked,
      pacing_enabled: $("risk-pacing-enabled").checked,
      network_guard_enabled: $("risk-network-guard-enabled").checked,
      jitter_enabled: $("risk-jitter-enabled").checked,
      network_group_concurrency: riskNumber("risk-network-concurrency"),
      read_light_gap_seconds: riskNumber("risk-read-light"),
      read_heavy_gap_seconds: riskNumber("risk-read-heavy"),
      operation_gap_min_seconds: riskNumber("risk-operation-min"),
      operation_gap_max_seconds: riskNumber("risk-operation-max"),
      session_operation_limit: riskNumber("risk-session-limit"),
      session_rest_min_seconds: riskNumber("risk-rest-min"),
      session_rest_max_seconds: riskNumber("risk-rest-max"),
      network_retry_jitter_seconds: riskNumber("risk-retry-jitter"),
      shared_write_gap_seconds: riskNumber("risk-shared-write", 60),
      cooldown_steps_seconds: stepSeconds,
      recovery_successes: riskNumber("risk-recovery-count"),
      recovery_probe_gap_seconds: riskNumber("risk-probe-gap", 60),
      event_retention_days: riskNumber("risk-retention"),
      network_group_risk_accounts: riskNumber("risk-network-accounts"),
      network_group_risk_window_seconds: riskNumber("risk-network-window", 60),
      network_group_cooldown_seconds: riskNumber("risk-network-cooldown", 60),
      combined_action_hourly_cap: riskNumber("risk-combined-hourly"),
      combined_action_daily_cap: riskNumber("risk-combined-daily"),
    };
    if (r.operation_gap_max_seconds < r.operation_gap_min_seconds) {
      _revealRiskField($("risk-operation-max"));
      throw new Error("跨功能最大间隔应不小于最小间隔");
    }
    if (r.session_rest_max_seconds < r.session_rest_min_seconds) {
      _revealRiskField($("risk-rest-max"));
      throw new Error("休息最长时长应不小于最短时长");
    }
    ["comment", "social", "dm", "publish"].forEach(key => {
      r[`${key}_min_gap_seconds`] = riskNumber(`risk-${key}-gap`, 60);
      r[`${key}_hourly_cap`] = riskNumber(`risk-${key}-hourly`);
      r[`${key}_daily_cap`] = riskNumber(`risk-${key}-daily`);
    });
    const schedule = {
      quiet_hours_enabled: $("risk-quiet-enabled").checked,
      quiet_hours_include_reads: $("risk-quiet-include-reads").checked,
      quiet_hours_wake_jitter_minutes: riskNumber("risk-quiet-jitter"),
      active_hours_start: riskNumber("risk-active-start"),
      active_hours_end: riskNumber("risk-active-end"),
      account_check_interval_seconds: riskNumber("risk-account-check", 60),
      douyin_captcha_wait_seconds: riskNumber("risk-captcha-wait", 60),
      scan_jitter: riskNumber("risk-scan-jitter") / 100,
      comment_jitter: riskNumber("risk-comment-jitter") / 100,
      xhs_dm_poll_jitter: riskNumber("risk-dm-poll-jitter") / 100,
      initial_scan_spread_seconds: riskNumber("risk-initial-spread"),
      native_write_gate_enabled: $("risk-native-gate-enabled").checked,
      native_write_require_system_chrome: $("risk-native-chrome").checked,
      native_write_require_verified_proxy: $("risk-native-proxy").checked,
      native_write_proxy_max_age_seconds: riskNumber("risk-native-proxy-age", 3600),
    };
    if (schedule.active_hours_end <= schedule.active_hours_start) {
      _revealRiskField($("risk-active-end"));
      throw new Error("活跃结束小时必须晚于开始小时");
    }
    setRiskConfigMsg("保存中…");
    RISK_CONFIG = await api("/api/risk-control/config", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ risk_control: r, schedule }),
    });
    const woken = Number(RISK_CONFIG.woken_tasks || 0);
    fillRiskConfig(RISK_CONFIG);
    setRiskConfigMsg(woken ? `已保存并生效（已放行 ${woken} 条等待任务）` : "已保存并生效", "ok");
    toast(woken ? `风控规则已保存并生效，已自动放行 ${woken} 条等待任务` : "风控规则已保存并立即生效", "ok");
    globalThis.CreatorHubEngineSettings?.load?.();
    await refreshRiskCenter();
  } catch (e) {
    setRiskConfigMsg(e.message, "err");
    toast("保存失败：" + e.message, "err");
  }
  finally { INFLIGHT--; restore(); _barSync(); }
}

async function probeRiskAccount(accountId) {
  const button = evtBtn();
  await withBusy(button, "探测中", async () => {
    try {
      const response = await api(`/api/risk-control/accounts/${accountId}/probe`, { method: "POST" });
      const result = response.result || {};
      if (result.skipped) toast("当前尚未放行探测：" + (result.reason || "仍处于冷却期"), "info", 7000);
      else toast(`轻量探测成功，恢复进度已更新${response.woken_tasks ? `，已唤醒 ${response.woken_tasks} 条任务` : ""}`, "ok");
    } catch (e) { toast("探测失败：" + e.message, "err", 7000); }
    await refreshRiskCenter();
  });
}

async function clearRiskAccount(accountId) {
  const nickname = RISK_ACCOUNTS.find(account => account.account_id === accountId)?.nickname
    || ACCOUNTS.find(account => account.id === accountId)?.nickname
    || `账号 ${accountId}`;
  const reason = await uiPrompt({
    title: "填写解除原因",
    hint: `请说明已对「${nickname}」完成的人工检查。该内容会进入审计记录。`,
    placeholder: "例如：已完成验证码并确认代理出口正常", multiline: true, rows: 4,
  });
  if (reason === null) return;
  if (reason.trim().length < 3) { toast("请填写至少 3 个字符的解除原因", "err"); return; }
  if (!await uiConfirm({ title: "解除账号风控状态", message: `请确认已人工检查「${nickname}」的登录态、验证码和网络出口。解除后待执行任务可能继续运行。`, okText: "确认解除", danger: true })) return;
  try {
    const result = await api(`/api/risk-control/accounts/${accountId}/clear`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ confirmed: true, reason: reason.trim() }),
    });
    toast(`账号风控状态已解除${result.woken_tasks ? `，已唤醒 ${result.woken_tasks} 条任务` : ""}`, "ok");
    await refreshRiskCenter();
    if (CURRENT_TAB === "collections") await refreshCollections();
  } catch (e) { toast("解除失败：" + e.message, "err"); }
}

async function showRiskEvents(accountId) {
  const nickname = RISK_ACCOUNTS.find(account => account.account_id === accountId)?.nickname || `账号 ${accountId}`;
  const modal = $("risk-event-modal");
  $("risk-event-title").textContent = `${nickname || "账号"} · 风险事件`;
  $("risk-event-subtitle").textContent = "正在加载最近事件…";
  $("risk-event-list").innerHTML = '<div class="hint">正在加载事件记录…</div>';
  modal.style.display = "flex"; modalOpened(modal);
  try {
    const data = await api(`/api/risk-control/accounts/${accountId}/events?limit=100`);
    $("risk-event-subtitle").textContent = `最近 ${data.events.length} 条 · 不保存响应正文或账号凭据`;
    $("risk-event-list").innerHTML = data.events.map(event => `<div class="risk-event">
      <time>${esc(riskTime(event.occurred_at))}</time>
      <span class="risk-status ${event.outcome === "success" ? "success" : event.outcome === "manual" || event.outcome === "business" ? "warn" : "danger"}">${esc(RISK_OUTCOME_LABELS[event.outcome] || event.outcome)}</span>
      <b>${esc(RISK_KIND_LABELS[event.operation_kind] || event.operation_kind)}</b>
      <div class="risk-event-detail">${esc(event.detail || event.signal || "无补充说明")}<small>${esc(event.signal || "—")} · ${esc(event.network_key || "—")}</small></div>
    </div>`).join("") || '<div class="hint">暂无风险事件；账号发生平台操作后会在这里形成记录。</div>';
  } catch (e) { $("risk-event-list").innerHTML = `<div class="hint">加载失败：${esc(e.message)}</div>`; }
}
function hideRiskEvents() { const modal = $("risk-event-modal"); modal.style.display = "none"; modalClosed(modal); }
async function showRiskAudit() {
  const modal = $("risk-event-modal");
  $("risk-event-title").textContent = "风控管理变更记录";
  $("risk-event-subtitle").textContent = "正在加载审计记录…";
  $("risk-event-list").innerHTML = '<div class="hint">正在加载变更记录…</div>';
  modal.style.display = "flex"; modalOpened(modal);
  try {
    const rows = await api("/api/risk-control/audit?limit=100");
    $("risk-event-subtitle").textContent = `最近 ${rows.length} 条 · 包含规则修改、人工探测和解除操作`;
    const labels = { policy_updated: "规则修改", manual_probe: "人工探测", account_risk_cleared: "人工解除", task_result_resolved: "任务结果核对" };
    $("risk-event-list").innerHTML = rows.map(row => {
      const detail = row.detail || {};
      const changeCount = Object.values(detail.changes || {}).reduce((sum, section) => sum + Object.keys(section || {}).length, 0);
      const summary = detail.note || detail.reason || (changeCount ? `修改 ${changeCount} 项规则` : detail.skipped ? `探测延后：${detail.reason || "风控闸门未放行"}` : "操作完成");
      return `<div class="risk-event"><time>${esc(riskTime(row.created_at))}</time><span class="risk-status warn">${esc(labels[row.action] || row.action)}</span><b>${row.account_id ? `账号 ${row.account_id}` : "全局"}</b><div class="risk-event-detail">${esc(summary)}<small>${esc(row.actor || "local-ui")}</small></div></div>`;
    }).join("") || '<div class="hint">暂无风控管理变更记录。</div>';
  } catch (e) { $("risk-event-list").innerHTML = `<div class="hint">加载失败：${esc(e.message)}</div>`; }
}
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && $("risk-event-modal")?.style.display !== "none") hideRiskEvents();
});

// 07-account-hub.js — 账号中心（本账号作品、关注列表、粉丝列表与异步同步进度）。
// ═══════════ 账号管理(独立面板:我的作品 / 关注 / 粉丝 / 私信)═══════════
// 当前操作的账号 id —— 按平台各记各的,切平台不串号、不串数
let HUB_ACC = "";
let HUB_TAB = (() => { try { return localStorage.getItem("dym-hubtab") || "myworks"; } catch (e) { return "myworks"; } })();
let DM_CONV = null;     // 当前打开的会话 id
let DM_CONVS = [];      // 会话缓存(供发送时取 peer 信息)
let DM_NEW_TARGET = ""; // 尚未建会的抖音号或 sec_uid
function hubAccKey() { return "dym-hubacc:" + PLATFORM; }
function loadHubAcc() { try { HUB_ACC = localStorage.getItem(hubAccKey()) || ""; } catch (e) { HUB_ACC = ""; } }
function setHubAcc(id) { HUB_ACC = String(id || ""); try { localStorage.setItem(hubAccKey(), HUB_ACC); } catch (e) {} if (HUB_TAB === "dm") startDmStream(); }

// 用该账号登录态弹出真实浏览器窗口,留给用户手动操作(收发私信 / 维护 / F12 抓接口)
async function openAccountBrowser(id, url = "") {
  await withBusy(evtBtn(), "打开中", async () => {
    try {
      const qs = url ? "?url=" + encodeURIComponent(url) : "";
      const result = await api("/api/accounts/" + id + "/open-browser" + qs, { method: "POST" });
      const checkHint = result.environment_check_opened
        ? " 已同时打开浏览器环境体检标签。" : "";
      if (result.logged_out) {
        toast("该账号登录态已失效，请关闭当前窗口后点「重新登录」完成扫码。" + checkHint, "err", 8000);
        refreshAccounts();
      } else if (result.login_state === "verification") {
        toast("浏览器已打开；小红书要求安全验证，请在窗口中按提示完成。" + checkHint, "info", 8000);
      } else if (result.login_state === "unconfirmed") {
        toast("浏览器已打开；页面尚未返回登录校验结果，不会因此把账号标记为登录失败。" + checkHint, "info", 7000);
      } else {
        const scope = result.login_scope === "creator" ? "创作平台" : "主站读取";
        toast("已弹出该账号" + scope + "浏览器窗口;用完请关窗(关窗即保存登录态)。窗口开着时该账号后台同步会暂停。" + checkHint, "ok", 7000);
      }
      window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
    } catch (e) { toast("打开失败:" + e.message, "err"); }
  });
}

async function checkBrowserEnvironment(id) {
  const btn = evtBtn();
  const confirmed = await uiConfirm({
    title: "打开浏览器环境检测",
    message: "将在该账号的独立指纹环境中打开外部环境检测页。检测站点会读取当前出口 IP 和浏览器特征；结果仅用于环境核对，不代表平台风控一定通过。",
    okText: "打开检测页",
  });
  if (!confirmed) return;
  await withBusy(btn, "打开中", async () => {
    try {
      await api("/api/accounts/" + id + "/environment-check", { method: "POST" });
      toast("环境检测页已在该账号独立环境中打开，请核对 IP、时区、WebRTC 与指纹一致性", "ok", 8000);
      await refreshAccounts();
    } catch (e) {
      toast("环境检测打开失败:" + e.message, "err", 8000);
    }
  });
}

// 私信页:用当前选中账号打开真实浏览器手动收发。
function openHubAccountBrowser() {
  if (!HUB_ACC) { toast("请先选择账号", "err"); return; }
  openAccountBrowser(+HUB_ACC);
}

// 从「账号」面板或跨平台矩阵跳转查看该账号的本账号数据(作品/关注/粉丝/私信)
function openAccountHub(id) {
  const targetAcc = typeof findAnyAccount === "function" ? findAnyAccount(id) : null;
  if (targetAcc && targetAcc.platform && (GLOBAL_MODE || targetAcc.platform !== PLATFORM)) {
    GLOBAL_MODE = false;
    PLATFORM = targetAcc.platform;
    try {
      localStorage.setItem("dym-global", "0");
      localStorage.setItem("dym-pf", PLATFORM);
    } catch (e) {}
    ACCOUNTS = ALL_ACCOUNTS.filter(a => a.platform === PLATFORM);
    applyPlatformUI();
    populateHubAccounts();
  }
  setHubAcc(id);
  const s = $("hub-acc"); if (s) { s.value = HUB_ACC; if (s._csSync) s._csSync(); }
  DM_CONV = null;
  DM_NEW_TARGET = "";
  window.dispatchEvent(new CustomEvent("creatorhub:hub-mode", { detail: { mode: "single", accountId: Number(id) } }));
  refreshHubSummary();
  switchTab("hub", true);
  switchHubTab("myworks");   // 默认落到「我的作品」,可再切关注/粉丝/私信
}
function openAggregatedDm(accountId, convId) {
  const targetAcc = typeof findAnyAccount === "function" ? findAnyAccount(accountId) : null;
  if (targetAcc && targetAcc.platform && (GLOBAL_MODE || targetAcc.platform !== PLATFORM)) {
    GLOBAL_MODE = false;
    PLATFORM = targetAcc.platform;
    try {
      localStorage.setItem("dym-global", "0");
      localStorage.setItem("dym-pf", PLATFORM);
    } catch (e) {}
    ACCOUNTS = ALL_ACCOUNTS.filter(a => a.platform === PLATFORM);
    applyPlatformUI();
    populateHubAccounts();
  }
  setHubAcc(accountId);
  const select = $("hub-acc"); if (select) { select.value = HUB_ACC; select._csSync?.(); }
  window.dispatchEvent(new CustomEvent("creatorhub:hub-mode", { detail: { mode: "single", accountId: Number(accountId) } }));
  switchTab("hub", true);
  switchHubTab("dm");
  setTimeout(async () => { await refreshDmConvs(); await openDmConv(convId); }, 0);
}

function populateHubAccounts() {
  const sel = $("hub-acc"); if (!sel) return;
  const list = ACCOUNTS;
  loadHubAcc();   // 账号按平台各记各的:先取当前平台上次选中的
  if (!list.some(a => String(a.id) === HUB_ACC)) setHubAcc(list.length ? list[0].id : "");
  sel.innerHTML = list.length
    ? list.map(a => `<option value="${a.id}">${esc(a.nickname || ("账号#" + a.id))}${a.status === "invalid" ? " · 登录失效" : ""}</option>`).join("")
    : `<option value="">无已登录账号</option>`;
  sel.value = HUB_ACC;
  if (sel._csSync) sel._csSync();
  refreshHubSummary();   // 账号列表/选中账号变了(含切平台)→ 立刻刷新计数徽章
}
function onHubAcc() {
  const sel = $("hub-acc"); if (!sel) return;
  setHubAcc(sel.value);
  for (const direction of ["following", "fan"]) {
    if (typeof FOLLOW_STATE !== "undefined") {
      FOLLOW_STATE[direction] = { page: 1, pages: 1, total: 0, query: "" };
      FOLLOW_JOB_IDS[direction] = "";
    }
    const search = $(`${direction}-search`); if (search) search.value = "";
  }
  DM_CONV = null;
  DM_NEW_TARGET = "";
  refreshHubSummary();
  refreshHubPanel();
}
// 面板内子标签(我的作品/关注/粉丝/私信)切换
function switchHubTab(name) {
  if (PLATFORM === "tiktok" && ["following", "fans", "dm"].includes(name)) name = "myworks";
  if (PLATFORM === "youtube" && ["fans", "dm"].includes(name)) name = "myworks";
  HUB_TAB = name;
  try { localStorage.setItem("dym-hubtab", name); } catch (e) {}
  document.querySelectorAll("[data-hubpanel]").forEach(p => { p.style.display = p.dataset.hubpanel === name ? "" : "none"; });
  document.querySelectorAll("[data-hubtab]").forEach(t => t.classList.toggle("active", t.dataset.hubtab === name));
  if (name === "dm") startDmStream(); else stopDmStream();
  refreshHubPanel();
}
// 计数徽章:纯查库汇总,进面板/换账号/切平台即刷新,不用点进子页才有数
async function refreshHubSummary() {
  const isCurrent = beginViewRequest("hub-summary", () => String(HUB_ACC));
  const ids = { works: "hb-myworks", following: "hb-following", fans: "hb-fans", dm: "hb-dm", stats: "hb-stats" };
  const setAll = r => Object.entries(ids).forEach(([k, i]) => { const el = $(i); if (el) el.textContent = (r && r[k]) || 0; });
  if (!HUB_ACC) { setAll(null); return; }
  try { const data = await api("/api/hub/summary?account_id=" + HUB_ACC); if (isCurrent()) setAll(data); }
  catch (e) { if (isCurrent()) setAll(null); }
}
function refreshHubPanel() {
  const active = document.querySelector('.navitem.active');
  if (!active || active.dataset.tab !== "hub") return;
  if (HUB_TAB === "myworks") refreshMyWorks();
  else if (HUB_TAB === "following") refreshFollows("following");
  else if (HUB_TAB === "fans") refreshFollows("fan");
  else if (HUB_TAB === "dm") { refreshDmConvs(); refreshDmAutomation(); startDmStream(); }
  else if (HUB_TAB === "stats") loadHubStats();
}

// ── 本账号数据分析 ──
function _kpiCard(label, val, delta) {
  const d = (delta === undefined || delta === null || delta === 0) ? ""
    : `<span class="kpi-delta ${delta > 0 ? "pos" : "neg"}">较上次 ${delta > 0 ? "+" : "−"}${fmtNum(Math.abs(delta))}</span>`;
  return `<div class="kpi-card"><div class="kpi-label">${esc(label)}</div>`
    + `<div class="kpi-value">${fmtNum(val)}${d}</div></div>`;
}
function _spark(vals) {
  // 极简 SVG 折线(粉丝趋势),无外部依赖
  vals = vals.filter(v => typeof v === "number");
  if (vals.length < 2) return '<div class="empty" style="padding:18px 8px"><div class="empty-t">趋势数据不足</div><div class="empty-sub">运行几天后会生成连续曲线</div></div>';
  const w = 480, h = 60, mn = Math.min(...vals), mx = Math.max(...vals), rng = (mx - mn) || 1;
  const points = vals.map((v, i) => ({ x: +(i / (vals.length - 1) * w).toFixed(1), y: +(h - (v - mn) / rng * (h - 10) - 5).toFixed(1) }));
  const pts = points.map(p => `${p.x},${p.y}`).join(" "), last = points[points.length - 1];
  return `<svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">
    <defs><linearGradient id="spark-fill" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="var(--acc)" stop-opacity=".24"/><stop offset="1" stop-color="var(--acc)" stop-opacity="0"/></linearGradient></defs>
    <line x1="0" y1="${h - 5}" x2="${w}" y2="${h - 5}" stroke="var(--line-soft)" stroke-width="1"/>
    <polygon points="0,${h} ${pts} ${w},${h}" fill="url(#spark-fill)"/>
    <polyline fill="none" stroke="var(--acc)" stroke-width="2.4" vector-effect="non-scaling-stroke" points="${pts}"/>
    <circle cx="${last.x}" cy="${last.y}" r="3.5" fill="var(--surface)" stroke="var(--acc)" stroke-width="2" vector-effect="non-scaling-stroke"/>
  </svg>`;
}
async function loadHubStats() {
  const isCurrent = beginViewRequest("hub-stats", () => String(HUB_ACC));
  const kpi = $("stats-kpi"), tr = $("stats-trend"), wb = $("stats-works");
  if (!kpi) return;
  if (!HUB_ACC) { kpi.innerHTML = ""; if (tr) tr.innerHTML = ""; if (wb) wb.innerHTML = `<tr><td colspan="5" class="mut">请先选择账号</td></tr>`; return; }
  try {
    const d = await api("/api/account-stats/" + HUB_ACC + "?days=30");
    if (!isCurrent()) return;
    if ($("hb-stats")) $("hb-stats").textContent = (d.works || []).length;
    kpi.innerHTML = _kpiCard("粉丝", d.account.follower_count || 0, d.fans_delta)
      + _kpiCard("作品数", d.account.aweme_count || 0)
      + _kpiCard("近30天快照", (d.trend || []).length);
    if (tr) {
      const vals = (d.trend || []).map(x => x.follower_count);
      const summary = vals.length > 1 ? `粉丝数从 ${fmtNum(vals[0])} 变化到 ${fmtNum(vals[vals.length - 1])}` : "粉丝趋势数据不足";
      tr.innerHTML = `<div class="trend-panel"><div class="trend-head"><b>粉丝趋势</b><span>近 30 天</span></div>`
        + `<div class="spark-wrap" role="img" aria-label="${summary}">${_spark(vals)}</div></div>`;
    }
    if (wb) wb.innerHTML = (d.works || []).length
      ? d.works.map(w => {
        const fullTitle = w.desc || w.item_id || "无描述";
        return `<tr><td class="wrap" style="max-width:340px"><span class="content-desc-text clickable" title="${esc(fullTitle)}" onclick="openWork(${jsArg(w.platform || PLATFORM)},${jsArg(w.item_id)})">${esc(fullTitle)}</span></td>`
          + `<td class="num">${fmtNum(w.play_count || 0)}</td><td class="num">${fmtNum(w.like_count || 0)}</td><td class="num">${fmtNum(w.comment_count || 0)}</td>`
          + `<td><span class="pill bare">${esc(w.status || "—")}</span></td></tr>`;
      }).join("")
      : `<tr><td colspan="5" class="mut">暂无作品数据,先到「我的作品」点「同步作品」</td></tr>`;
  } catch (e) { if (!isCurrent()) return;
    kpi.innerHTML = `<div class="mut">加载失败:${esc(e.message)}</div>`;
  }
}
function hubGridEmpty(text, sub = "") {
  return `<div class="empty" style="width:100%;column-span:all;break-inside:avoid"><div class="empty-ic">${ic("i-inbox")}</div>` +
    `<div class="empty-t">${esc(text)}</div>${sub ? `<div class="empty-sub">${esc(sub)}</div>` : ""}</div>`;
}

// ── 我的作品 ──
async function refreshMyWorks() {
  const isCurrent = beginViewRequest("my-works", () => String(HUB_ACC));
  const grid = $("mw-grid"); if (!grid) return;
  if (!HUB_ACC) { grid.innerHTML = hubGridEmpty("请先选择已登录账号"); return; }
  try {
    const list = await api("/api/account-works?account_id=" + HUB_ACC);
    if (!isCurrent()) return;
    if ($("hb-myworks")) $("hb-myworks").textContent = list.length;
    grid.innerHTML = list.length ? list.map(workCard).join("")
      : hubGridEmpty("暂无作品", "点右上「同步作品」抓取本账号已发布作品");
  } catch (e) { if (!isCurrent()) return; grid.innerHTML = hubGridEmpty("加载失败:" + e.message); }
}
function workLink(platform, id) {
  id = encodeURIComponent(id);
  if (platform === "xhs") return "https://www.xiaohongshu.com/explore/" + id;
  if (platform === "rednote") return "https://www.rednote.com/zh/discovery/item/" + id;
  if (platform === "kuaishou") return "https://www.kuaishou.com/short-video/" + id;
  if (platform === "shipinhao") return "https://channels.weixin.qq.com/platform/post/list";
  if (platform === "tiktok") {
    const account = ACCOUNTS.find(a => String(a.id) === String(HUB_ACC));
    const author = String(account?.douyin_id || "").replace(/^@/, "");
    return author ? `https://www.tiktok.com/@${encodeURIComponent(author)}/video/${id}`
      : `https://www.tiktok.com/search?q=${id}`;
  }
  if (platform === "bilibili") {
    const raw = decodeURIComponent(id);
    if (/^BV[0-9A-Za-z]+$/i.test(raw)) return "https://www.bilibili.com/video/" + encodeURIComponent(raw);
    if (/^av\d+$/i.test(raw)) return "https://www.bilibili.com/video/" + encodeURIComponent(raw.toLowerCase());
    if (/^\d{15,}$/.test(raw)) return "https://www.bilibili.com/opus/" + encodeURIComponent(raw);
    return "https://www.bilibili.com/video/av" + id;
  }
  if (platform === "twitter") {
    return "https://x.com/i/web/status/" + id;
  }
  if (platform === "facebook") {
    const raw = decodeURIComponent(id);
    if (/^https?:\/\//i.test(raw)) return raw;
    return "https://www.facebook.com/" + id;
  }
  if (platform === "youtube") {
    const raw = decodeURIComponent(id);
    if (/^https?:\/\//i.test(raw)) return raw;
    return "https://www.youtube.com/watch?v=" + id;
  }
  if (platform === "instagram") {
    return "https://www.instagram.com/p/" + id + "/";
  }
  return "https://www.douyin.com/video/" + id;
}
function openWork(platform, id) { try { window.open(workLink(platform, id), "_blank", "noopener"); } catch (e) {} }
function workCard(w) {
  const oc = `onclick="openWork(${jsArg(w.platform)},${jsArg(w.item_id)})"`;
  // 图裂时回退占位(onerror 换成灰底图标),避免绝对角标压到标题
  const cover = w.cover_url
    ? `<img class="ncard-cover" src="${esc(safeMediaUrl(w.cover_url))}" referrerpolicy="no-referrer" loading="lazy" alt="" ${oc}
         onerror="this.onerror=null;this.removeAttribute('src');this.style.visibility='hidden'">`
    : `<div class="ncard-cover ph" ${oc}>${ic("i-image")}</div>`;
  const title = esc(w.desc || "无描述");
  return `<div class="ncard">
    ${cover}
    <span class="ncard-type">${ic(w.media_type === "video" ? "i-play" : "i-image")}${w.media_type === "video" ? "视频" : "图文"}</span>
    <div class="ncard-body">
      <p class="ncard-title" style="cursor:pointer" title="${title}" ${oc}>${title}</p>
      <div class="ncard-foot">
        <span class="metric like">${ic("i-heart")}${fmtNum(w.like_count)}</span>
        <span class="metric">${ic("i-msg")}${fmtNum(w.comment_count)}</span>
        ${w.play_count ? `<span class="metric">${ic("i-play")}${fmtNum(w.play_count)}</span>` : ""}
        <span class="like">${fmtTime(w.create_time)}</span>
      </div>
      <div class="ncard-actions">
        ${w.platform === "douyin" ? `<button class="ghost sm" onclick="monitorOwnWorkDanmaku(${jsArg(w.item_id)},${Number(w.account_id) || "null"})">${ic("i-msg")}弹幕</button>` : ""}
        <button class="ghost sm" onclick="openWorkComments(${Number(w.id)},${jsArg(w.platform)},${jsArg(w.desc || "无描述")})">${ic("i-msg")}评论</button>
        ${w.platform === "rednote" ? `<button class="ghost sm" onclick="toggleRednoteWorkVisibility(${Number(w.id)},${jsArg(w.status || "")})">${w.status === "仅自己可见" ? "设为公开" : "设为私密"}</button><button type="button" class="ghost sm danger ncard-icon-btn" onclick="deleteRednoteWork(${Number(w.id)})" title="删除" aria-label="删除">${ic("i-trash")}</button>` : ""}
      </div>
    </div>
  </div>`;
}
function monitorOwnWorkDanmaku(itemId, accountId) {
  if (PLATFORM !== "douyin") switchPlatform("douyin");
  switchTab("danmaku");
  if ($("d-w-url")) $("d-w-url").value = itemId || "";
  if ($("d-w-kind")) $("d-w-kind").value = "video";
  if ($("d-w-mode")) $("d-w-mode").value = "creator";
  applyDanmakuForm();
  if ($("d-w-acc") && accountId) $("d-w-acc").value = String(accountId);
  toast("已填入作品 ID，请确认后开始弹幕监控", "info", 5000);
}
async function toggleRednoteWorkVisibility(workId, currentStatus) {
  const nextVis = currentStatus === "仅自己可见" ? "public" : "private";
  try {
    await api(`/api/account-works/${workId}/rednote-visibility`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ visibility: nextVis }),
    });
    toast(nextVis === "private" ? "已设为仅自己可见" : "已设为公开可见", "ok");
    refreshMyWorks();
  } catch (e) { toast("修改可见性失败:" + e.message, "err"); }
}
async function deleteRednoteWork(workId) {
  if (!await uiConfirm({ title: "删除海外小红书笔记", message: "确定从海外小红书平台删除这条已发布笔记吗？删除后不可恢复。", okText: "删除笔记", danger: true })) return;
  try {
    await api(`/api/account-works/${workId}/rednote-delete`, { method: "DELETE" });
    toast("已从海外小红书删除该笔记", "ok");
    refreshMyWorks();
  } catch (e) { toast("删除失败:" + e.message, "err"); }
}
const _WATCHED_WORKS_SYNCS = new Set();
window.addEventListener("creatorhub:progress:update", e => {
  const task = e?.detail?.task;
  if (!task || task.category !== "works_sync") return;
  if (!_WATCHED_WORKS_SYNCS.has(task.task_key)) return;
  if (!["completed", "failed", "canceled", "skipped"].includes(task.status)) return;
  _WATCHED_WORKS_SYNCS.delete(task.task_key);
  const r = task.extra?.result;
  if (task.status === "failed") {
    toast("同步失败:" + (task.error || task.phase_label || "未知错误"), "err", 7000);
  } else if (task.status === "skipped" || (r && r.skipped)) {
    toast(`同步暂缓:${r?.reason || task.error || "操作间隔尚未结束"}`, "info", 5000);
    return;
  } else if (r) {
    toast(`同步完成:抓到 ${Number(r.fetched) || 0} 条,新增 ${Number(r.added) || 0}${transportSourceSuffix(r.source)}`, "ok");
  }
  refreshMyWorks();
  refreshHubSummary();
  if (typeof refreshAccounts === "function") refreshAccounts();
  window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
});
async function syncMyWorks() {
  if (!HUB_ACC) { toast("请先选择账号", "err"); return; }
  await withBusy(evtBtn(), "发起中", async () => {
    try {
      const r = await api("/api/accounts/" + HUB_ACC + "/works/sync?async_mode=true", { method: "POST" });
      if (r.async && r.queued) {
        if (r.task_key) _WATCHED_WORKS_SYNCS.add(r.task_key);
        toast("已开始后台同步本账号作品，可在右上角「活动中心」查看进度", "info", 4500);
        return;
      }
      if (r.skipped) { toast(`同步暂缓:${r.reason || "操作间隔尚未结束"}`, "info", 5000); return; }
      toast(`同步完成:抓到 ${Number(r.fetched) || 0} 条,新增 ${Number(r.added) || 0}${transportSourceSuffix(r.source)}`, "ok");
      refreshMyWorks();
      refreshHubSummary();
      if (typeof refreshAccounts === "function") refreshAccounts();
      window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
    }
    catch (e) { toast("同步失败:" + e.message, "err"); }
  });
}

// ── 作品评论(弹窗:抖音直连分页 / 小红书客户端 / 快手拦截,落库后展示)──
let WC_WORK = null;   // 当前查看评论的作品 {id, platform, title}
async function openWorkComments(workId, platform, title) {
  WC_WORK = { id: workId, platform, title: title || "" };
  $("wc-title").textContent = "评论 · " + (title || "");
  $("wc-count").textContent = "加载中…";
  $("wc-list").innerHTML = "";
  $("wcmodal").style.display = "flex";
  modalOpened($("wcmodal"));
  setTimeout(() => $("wcmodal").querySelector(".pv-close").focus(), 0);
  await loadWorkComments();
}
function hideWorkComments() {
  $("wcmodal").style.display = "none"; WC_WORK = null;
  modalClosed($("wcmodal"));
}
async function loadWorkComments() {
  if (!WC_WORK) return;
  try {
    const list = await api("/api/account-works/" + WC_WORK.id + "/comments");
    $("wc-count").textContent = list.length ? (list.length + " 条(含回复)") : "暂无评论";
    $("wc-list").innerHTML = list.length ? list.map(cmtRow).join("")
      : `<div class="empty" style="padding:26px"><div class="empty-ic">${ic("i-msg")}</div><div class="empty-t">还没抓到评论</div><div class="empty-sub">点右上「抓取评论」用该账号登录态拉取</div></div>`;
  } catch (e) {
    $("wc-count").textContent = "—";
    $("wc-list").innerHTML = `<div class="empty" style="padding:24px"><div class="empty-t">加载失败:${esc(e.message)}</div></div>`;
  }
}
function cmtRow(c) {
  return `<div class="wc-item${c.is_reply ? " reply" : ""}">
    <div class="wc-head"><b>${esc(c.user_nickname || "匿名")}</b><span class="wc-time">${fmtTime(c.create_time)}</span></div>
    ${c.user_sec_uid ? `<div class="comment-user-sec" title="${esc(c.user_sec_uid)}">sec_uid: ${esc(c.user_sec_uid)}</div>` : ""}
    <div class="wc-text">${esc(c.text || "")}</div>
    <div class="wc-meta">${ic("i-heart")}${fmtNum(c.like_count)}${c.is_reply ? " · 回复" : ""}</div>
  </div>`;
}
async function syncWorkComments() {
  if (!WC_WORK) return;
  await withBusy(evtBtn(), "抓取中", async () => {
    try {
      const r = await api("/api/account-works/" + WC_WORK.id + "/comments/sync", { method: "POST" });
      if (r.skipped) { toast(`抓取暂缓:${r.reason || "操作间隔尚未结束"}`, "info", 5000); return; }
      toast(`抓到 ${Number(r.fetched) || 0} 条,新增 ${Number(r.added) || 0}${transportSourceSuffix(r.source)}`, "ok");
    }
    catch (e) { toast("抓取失败:" + e.message, "err"); }
  });
  await loadWorkComments();
}

// ── 关注 / 粉丝 ──
// 小红书网页端不提供关注/粉丝列表(App 专属:实测无接口、无弹层),不做无用的同步
const XHS_FOLLOW_NA = "小红书网页端不提供关注 / 粉丝列表(仅 App 可见),无法同步。抖音 / 快手可正常同步。";
const FOLLOW_PAGE_SIZE = 50;
const FOLLOW_STATE = {
  following: { page: 1, pages: 1, total: 0, query: "" },
  fan: { page: 1, pages: 1, total: 0, query: "" },
};
const FOLLOW_JOB_IDS = { following: "", fan: "" };
const FOLLOW_JOB_POLLING = { following: "", fan: "" };
const FOLLOW_SEARCH_TIMERS = { following: null, fan: null };

function followElementPrefix(direction) { return direction === "fan" ? "fan" : "following"; }
function queueFollowSearch(direction) {
  clearTimeout(FOLLOW_SEARCH_TIMERS[direction]);
  FOLLOW_SEARCH_TIMERS[direction] = setTimeout(() => {
    const input = $(`${followElementPrefix(direction)}-search`);
    FOLLOW_STATE[direction].query = String(input?.value || "").trim();
    refreshFollows(direction, 1);
  }, 250);
}
function renderFollowPager(direction, payload) {
  const prefix = followElementPrefix(direction), state = FOLLOW_STATE[direction];
  state.page = Math.max(1, Number(payload.page || 1));
  state.pages = Math.max(1, Number(payload.pages || 1));
  state.total = Math.max(0, Number(payload.total || 0));
  const pager = $(`${prefix}-pager`), info = $(`${prefix}-page-info`);
  if (!pager || !info) return;
  info.textContent = `第 ${state.page} / ${state.pages} 页 · 共 ${fmtNum(state.total)} 条`;
  const buttons = pager.querySelectorAll("button");
  if (buttons[0]) buttons[0].disabled = state.page <= 1;
  if (buttons[1]) buttons[1].disabled = state.page >= state.pages;
  const synced = $(`${prefix}-synced-at`);
  if (synced) synced.textContent = payload.synced_at ? `同步于 ${fmtTime(payload.synced_at)}` : "";
  pager.hidden = state.total <= 0;
}
function changeFollowPage(direction, delta) {
  const state = FOLLOW_STATE[direction];
  refreshFollows(direction, Math.max(1, Math.min(state.pages, state.page + Number(delta || 0))));
}
function renderFollowSyncStatus(direction, job) {
  const box = $(`${followElementPrefix(direction)}-sync-status`); if (!box) return;
  if (!job || job.status === "idle") {
    FOLLOW_JOB_IDS[direction] = "";
    box.hidden = true; box.innerHTML = ""; return;
  }
  FOLLOW_JOB_IDS[direction] = job.id || FOLLOW_JOB_IDS[direction];
  const phase = {
    queued: "等待同步", fetching: "正在获取", saving: "正在写入",
    completed: "同步完成", failed: "同步失败", canceled: "已取消",
    canceling: "正在取消", deferred: "同步暂缓",
  }[job.phase || job.status] || "同步中";
  const fetched = Math.max(0, Number(job.fetched || 0));
  const expected = Math.max(0, Number(job.expected_total || 0));
  const saved = Math.max(0, Number(job.saved || 0));
  const cappedNote = job.status === "completed" && (job.capped || (expected > fetched && fetched > 0))
    ? "（平台仅返回可见用户）" : "";
  const detail = job.phase === "saving"
    ? `已写入 ${fmtNum(saved)} / ${fmtNum(fetched)} 条`
    : expected ? `已获取 ${fmtNum(fetched)} / 约 ${fmtNum(expected)} 条${cappedNote} · ${fmtNum(job.pages || 0)} 页`
      : `已获取 ${fmtNum(fetched)} 条 · ${fmtNum(job.pages || 0)} 页`;
  const percent = job.percent == null ? 0 : Math.max(0, Math.min(100, Number(job.percent)));
  const error = job.error ? `<div class="mut" style="margin-top:6px;color:var(--danger)">${esc(job.error)}</div>` : "";
  box.innerHTML = `<div><div class="follow-sync-copy"><b>${esc(phase)}</b><span>${esc(detail)}</span></div>`
    + `<div class="progress-track" role="progressbar" aria-label="${esc(phase)}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${percent}"><div class="progress-fill" style="width:${percent}%"></div></div>${error}</div>`
    + (job.cancelable ? `<button class="ghost sm danger" onclick="cancelFollowSync(${jsArg(direction)})">${ic("i-x")}取消</button>` : "");
  box.hidden = false;
}
async function pollFollowSync(direction, jobId) {
  if (!jobId || FOLLOW_JOB_POLLING[direction] === jobId) return;
  FOLLOW_JOB_POLLING[direction] = jobId;
  const accountId = HUB_ACC;
  try {
    while (FOLLOW_JOB_IDS[direction] === jobId && HUB_ACC === accountId) {
      const job = await api(`/api/follow-sync-jobs/${encodeURIComponent(jobId)}`);
      renderFollowSyncStatus(direction, job);
      if (["completed", "failed", "canceled", "deferred"].includes(job.status)) {
        if (job.status === "completed") {
          toast(`同步完成:共 ${fmtNum(job.saved || job.fetched || 0)} 条,新增 ${fmtNum(job.added || 0)}${transportSourceSuffix(job.source)}`, "ok", 5000);
          await refreshFollows(direction, 1);
          refreshHubSummary();
          if (typeof refreshAccounts === "function") refreshAccounts();
          window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
        } else if (job.status === "failed") toast("同步失败:" + (job.error || "未知错误"), "err");
        else if (job.status === "deferred") toast("同步暂缓:" + (job.error || "操作间隔尚未结束"), "info", 5000);
        return;
      }
      await new Promise(resolve => setTimeout(resolve, 1200));
    }
  } catch (e) {
    if (HUB_ACC === accountId) toast("读取同步进度失败:" + e.message, "err");
  } finally {
    if (FOLLOW_JOB_POLLING[direction] === jobId) FOLLOW_JOB_POLLING[direction] = "";
  }
}
async function refreshFollowSyncJob(direction) {
  if (!HUB_ACC) return;
  try {
    const job = await api(`/api/accounts/${HUB_ACC}/follows/sync-job?direction=${direction}`);
    renderFollowSyncStatus(direction, job);
    if (["queued", "running", "canceling"].includes(job.status)) pollFollowSync(direction, job.id);
  } catch (e) {}
}
async function refreshFollows(direction, page = null) {
  const isCurrent = beginViewRequest(`follows:${direction}`, () => String(HUB_ACC));
  const tbody = $(direction === "fan" ? "fans-table" : "following-table"); if (!tbody) return;
  if (PLATFORM === "xhs") {
    const badge = $(direction === "fan" ? "hb-fans" : "hb-following");
    if (badge) badge.textContent = "—";
    const pager = $(`${followElementPrefix(direction)}-pager`); if (pager) pager.hidden = true;
    tbody.innerHTML = empty(3, direction === "fan" ? "粉丝列表网页端不可用" : "关注列表网页端不可用",
      "i-info", XHS_FOLLOW_NA);
    return;
  }
  if (!HUB_ACC) { tbody.innerHTML = empty(3, "请先选择已登录账号", "i-user"); return; }
  const state = FOLLOW_STATE[direction];
  if (page != null) state.page = Math.max(1, Number(page || 1));
  try {
    const params = new URLSearchParams({ account_id: HUB_ACC, direction,
      page: String(state.page), page_size: String(FOLLOW_PAGE_SIZE) });
    if (state.query) params.set("query", state.query);
    const payload = await api(`/api/follows?${params}`);
    if (!isCurrent()) return;
    const list = payload.items || [];
    const badge = $(direction === "fan" ? "hb-fans" : "hb-following");
    if (badge && !state.query) badge.textContent = payload.total || 0;
    tbody.innerHTML = list.length ? list.map(f => followRow(f, direction)).join("")
      : empty(3, state.query ? "没有匹配用户" : (direction === "fan" ? "暂无粉丝数据" : "暂无关注数据"), "i-user");
    renderFollowPager(direction, payload);
    refreshFollowSyncJob(direction);
  } catch (e) { if (!isCurrent()) return; tbody.innerHTML = empty(3, "加载失败:" + e.message, "i-info"); }
}
function followRow(f, direction) {
  const rel = f.is_mutual ? `<span class="pill active bare">互相关注</span>`
    : f.is_following ? `<span class="pill bare">已关注</span>`
      : `<span class="pill bare" style="color:var(--mut)">未关注</span>`;
  const act = f.is_following
    ? `<button class="ghost sm" onclick="actFollow('unfollow',${f.id})">取关</button>`
    : `<button class="ghost sm" onclick="actFollow('follow',${f.id})">回关</button>`;
  return `<tr>
    <td><div class="fu-cell">
      ${f.avatar ? `<img class="avatar" src="${esc(safeMediaUrl(f.avatar))}" referrerpolicy="no-referrer" alt="">` : `<span class="wb-avatar-fallback" style="width:36px;height:36px;flex:0 0 36px;font-size:15px" aria-hidden="true">${esc((f.nickname || "用").slice(0, 1))}</span>`}
      <div><div><b>${esc(f.nickname)}</b></div>${f.signature ? `<div class="fu-sign">${esc(f.signature)}</div>` : ""}</div>
    </div></td>
    <td>${rel}</td>
    <td class="acttd">${act}</td>
  </tr>`;
}
async function syncFollows(direction) {
  if (PLATFORM === "xhs") { toast(XHS_FOLLOW_NA, "info", 6000); return; }
  if (!HUB_ACC) { toast("请先选择账号", "err"); return; }
  let job = null;
  try {
    await withBusy(evtBtn(), "启动中", async () => {
      job = await api(`/api/accounts/${HUB_ACC}/follows/sync-jobs?direction=${direction}`, { method: "POST" });
    });
  } catch (e) { toast("同步失败:" + e.message, "err"); return; }
  renderFollowSyncStatus(direction, job);
  toast(job.status === "queued" ? "同步任务已创建" : "同步任务正在运行", "info");
  pollFollowSync(direction, job.id);
}
async function cancelFollowSync(direction) {
  const jobId = FOLLOW_JOB_IDS[direction]; if (!jobId) return;
  try {
    const job = await api(`/api/follow-sync-jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST" });
    renderFollowSyncStatus(direction, job);
  } catch (e) { toast("取消失败:" + e.message, "err"); }
}
async function actFollow(action, edgeId) {
  // 取该行 follow 边的目标信息(从已渲染列表里拿)
  const accountId = HUB_ACC;
  const dir = HUB_TAB === "fans" ? "fan" : "following";
  let edge = null;
  try { edge = await api(`/api/follows/${edgeId}?account_id=${accountId}`); } catch (e) {}
  if (HUB_ACC !== accountId) return;
  if (!edge) { toast("找不到该用户,请重新同步", "err"); return; }
  const label = action === "unfollow" ? "取关" : "回关";
  // Keep the confirmation flow usable in lightweight/offline embeds where
  // the optional transport-matrix module has not been loaded yet.
  const route = typeof transportRoute === "function"
    ? transportRoute("douyin", "follow_write") : null;
  const routeHint = route?.effective_mode === "api"
    ? "将通过该账号的独立 API 会话执行，不会打开浏览器。"
    : route?.effective_mode === "hybrid"
      ? "将优先通过该账号的独立 API 会话执行；仅明确拒绝时回退账号浏览器。"
      : "将打开该账号自己的浏览器 Profile 执行。";
  if (!await uiConfirm({ title: label + "确认", message: `确认对「${edge.nickname}」${label}?${routeHint}`, danger: action === "unfollow" })) return;
  if (HUB_ACC !== accountId) { toast("账号已切换，本次操作已取消", "info"); return; }
  await withBusy(evtBtn(), label + "中", async () => {
    try {
      const result = await api("/api/account-actions", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ account_id: +accountId, action, target_uid: edge.uid, target_sec_uid: edge.sec_uid || "", target_nick: edge.nickname, run_now: true })
      });
      toast(result.ran ? `${label}成功${transportSourceSuffix(result.method)}` : `任务 #${result.id} 已保留：${result.execution_error || "等待队列执行"}`, result.ran ? "ok" : "info", 6000);
    } catch (e) { toast(label + "失败:" + e.message, "err"); }
  });
  if (HUB_ACC === accountId) refreshFollows(dir);
}

// 08-dm-center.js — 私信会话收件箱、SSE 实时消息流、历史消息拉取与自动回复规则。
// ── 私信 ──
// ─── 私信实时接收(SSE):进 DM 面板订阅,新消息即时刷新;离开断开 ───
let DM_SSE = null, DM_SSE_ACC = "", DM_AUTO_TASKS = [], DM_AUTO_RULES = [], DM_REFRESH_TIMER = null;
function startDmStream() {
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
    DM_SSE.onerror = () => { /* EventSource 自带重连 */ };
  } catch (_) {}
}
function stopDmStream() {
  if (DM_SSE) { try { DM_SSE.close(); } catch (_) {} DM_SSE = null; }
  if (DM_REFRESH_TIMER) { clearInterval(DM_REFRESH_TIMER); DM_REFRESH_TIMER = null; }
  DM_SSE_ACC = "";
}

async function refreshDmConvs() {
  const isCurrent = beginViewRequest("dm-convs", () => String(HUB_ACC));
  const box = $("dm-convs"); if (!box) return;
  if (!HUB_ACC) { box.innerHTML = `<div class="empty" style="padding:24px"><div class="empty-t">请先选择账号</div></div>`; return; }
  try {
    const list = await api("/api/dm/conversations?account_id=" + HUB_ACC);
    if (!isCurrent()) return;
    DM_CONVS = list;
    if ($("hb-dm")) $("hb-dm").textContent = list.length;
    box.innerHTML = list.length ? list.map(convRow).join("")
      : `<div class="empty" style="padding:24px"><div class="empty-ic">${ic("i-send")}</div><div class="empty-t">暂无会话</div><div class="empty-sub">点右上「同步私信」</div></div>`;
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
async function syncDm() {
  if (!HUB_ACC) { toast("请先选择账号", "err"); return; }
  await withBusy(evtBtn(), "同步中", async () => {
    try {
      const r = await api("/api/accounts/" + HUB_ACC + "/dm/sync", { method: "POST" });
      if (r.skipped && r.cached) toast(`检查间隔保护中，已展示 ${r.fetched} 个现有会话`, "ok");
      else if (r.skipped) toast(`检查间隔保护中，请稍后再试`, "ok");
      else toast(`同步完成：${r.fetched} 个会话，新增消息 ${r.added}`, "ok");
    }
    catch (e) { toast("同步失败:" + e.message, "err"); }
  });
  refreshDmConvs();
  refreshDmAutomation();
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
function populateAccountSelect() {
  const sel = $("t-acc"); if (!sel) return;
  const current = sel.value;
  const required = MONITOR_ACCOUNT_REQUIRED.includes(PLATFORM);
  const channels = PLATFORM === "shipinhao";
  const platformName = PF_NAME[PLATFORM] || "当前平台";
  const list = required
    ? _preferCrawlAccounts(ACCOUNTS.filter(a => a.status === "active" && (a.has_storage || a.has_creator)))
    : _preferCrawlAccounts(ACCOUNTS);
  sel.innerHTML = accOptions(
    list,
    required ? (list.length ? `请选择${platformName}账号(必选)` : `暂无可用${platformName}账号`) : channels ? "默认走本机微信客户端（无需账号）" : "不指定账号（匿名抓取）",
    { preferCrawler: true },
  );
  // 需登录平台默认优先选中非 publish 角色的活跃账号
  if (channels) sel.value = "";
  else if (list.some(a => String(a.id) === current)) sel.value = current;
  else if (required && list.length) sel.value = String(list[0].id);
  else sel.value = "";
  if ($("t-acc-wrap")) $("t-acc-wrap").style.display = channels ? "none" : "";
  if (sel._csSync) sel._csSync();
}
function collectionRequiresAccount(platform = PLATFORM) {
  return platform !== "shipinhao";
}
function populateCollectionAccount() {
  const sel = $("col-account"); if (!sel) return;
  const current = sel.value;
  const platformName = PF_NAME[PLATFORM] || "平台";
  const requiresAccount = collectionRequiresAccount(PLATFORM);
  const channels = PLATFORM === "shipinhao";
  const list = _preferCrawlAccounts(ACCOUNTS.filter(a => a.platform === PLATFORM && a.status !== "invalid" && a.has_storage));
  const placeholder = requiresAccount
    ? (list.length ? `请选择${platformName}账号` : `暂无可用${platformName}账号`)
    : "使用本机微信通道（无需网页账号）";
  sel.innerHTML = accOptions(list, placeholder, { preferCrawler: true });
  sel.required = requiresAccount;
  if ($("col-account-wrap")) $("col-account-wrap").style.display = (channels && !requiresAccount) ? "none" : "";
  if (!requiresAccount) {
    setFieldError(sel, "");
    sel.value = "";
  } else if (list.some(a => String(a.id) === current)) sel.value = current;
  else if (list.length) sel.value = String(list[0].id);
  else sel.value = "";
  if (sel._csSync) sel._csSync();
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
  const current = sel.value;
  const channels = PLATFORM === "shipinhao";
  const required = WATCH_ACCOUNT_REQUIRED.includes(PLATFORM);
  const creatorOnly = PLATFORM === "douyin" && $("w-mode") && $("w-mode").value === "creator";
  const baseList = required
    ? ACCOUNTS.filter(a => a.status === "active" && (a.has_storage || a.has_creator))
    : creatorOnly ? ACCOUNTS.filter(a => a.has_creator) : ACCOUNTS;
  const list = creatorOnly ? baseList : _preferCrawlAccounts(baseList);
  const ph = required
    ? (list.length ? `请选择${PF_NAME[PLATFORM] || "当前平台"}账号(必选)` : `暂无可用${PF_NAME[PLATFORM] || "当前平台"}账号`)
    : (creatorOnly ? (list.length ? "请选择创作者账号(必选)" : "无创作者账号,请先创作者登录") : channels ? "默认走本机微信客户端（无需账号）" : "不指定账号");
  sel.innerHTML = accOptions(list, ph, { preferCrawler: !creatorOnly });
  if (channels) sel.value = "";
  else if (list.some(a => String(a.id) === current)) sel.value = current;
  else if ((required || creatorOnly) && list.length) sel.value = String(list[0].id);
  else sel.value = "";
  if ($("w-acc-wrap")) $("w-acc-wrap").style.display = channels ? "none" : "";
  if (sel._csSync) sel._csSync();
}
function populateDanmakuAccount() {
  const sel = $("d-w-acc"); if (!sel) return;
  const current = sel.value;
  const pf = PLATFORM === "bilibili" ? "bilibili" : "douyin";
  const creatorOnly = pf === "douyin" && $("d-w-mode") && $("d-w-mode").value === "creator";
  const baseList = creatorOnly
    ? ACCOUNTS.filter(a => a.platform === "douyin" && a.has_creator)
    : ACCOUNTS.filter(a => a.platform === pf);
  const list = creatorOnly ? baseList : _preferCrawlAccounts(baseList);
  const ph = creatorOnly ? (list.length ? "请选择创作者账号(必选)" : "无创作者账号,请先创作者登录") : "不指定账号";
  sel.innerHTML = accOptions(list, ph, { preferCrawler: !creatorOnly });
  if (list.some(a => String(a.id) === current)) sel.value = current;
  else if (creatorOnly && list.length) sel.value = String(list[0].id);
  else sel.value = "";
  if (sel._csSync) sel._csSync();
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
async function refreshProfile(id) {
  const btn = evtBtn();
  await withBusy(btn, "\u83b7\u53d6\u4e2d", async () => {
    try {
      const r = await api("/api/accounts/" + id + "/refresh-profile", { method: "POST" });
      if (r.skipped) {
        toast("\u672c\u6b21\u672a\u6267\u884c\u8d44\u6599\u5237\u65b0:" + (r.reason || "\u8d26\u53f7\u5f53\u524d\u4e0d\u53ef\u63a2\u6d4b"), "info");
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
      toast("\u8d44\u6599\u5df2\u66f4\u65b0\uff0c\u767b\u5f55\u72b6\u6001\u5df2\u6062\u590d:" + (r.nickname || "") + (r.douyin_id ? idLbl + r.douyin_id : ""), "ok");
    } catch (e) {
      toast("\u5237\u65b0\u5931\u8d25:" + e.message, "err");
    }
  });
  await refreshAccounts();
  window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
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
  const options = browserChoiceOptions(catalog, { localOnly: false, includeBitbrowser: true });
  const currentChoice = account.browser_backend === "bitbrowser"
    ? "bitbrowser"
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
      <div class="prelogin-section" id="acc-be-bit-box" hidden style="margin-bottom:0">
        <div class="prelogin-sec-head">
          <span class="prelogin-sec-title">${ic("i-monitor")}<span>绑定比特浏览器窗口</span></span>
          <span class="mut" style="font-size:11px">小红书读写将自动走比特浏览器通道</span>
        </div>
        <div id="acc-be-bit-mount"></div>
      </div>`;
    const sel = $("acc-be-select");
    const bitBox = $("acc-be-bit-box");
    enhanceSelect(sel);

    const bitPicker = mountBitbrowserPickerControl($("acc-be-bit-mount"), {
      platform: account.platform,
      excludeAccountId: account.id,
      initialProfileId: account.external_profile_id || "",
      initialProfileName: account.external_profile_name || "",
      onSummary: text => {
        if (!_uiBusy && $("ui-feedback") && browserChoiceParts(sel.value).backend === "bitbrowser") {
          uiEditorNotice(text, false);
        }
      },
    });

    const syncBitBox = () => {
      const isBit = browserChoiceParts(sel.value).backend === "bitbrowser";
      bitBox.hidden = !isBit;
      if (isBit) {
        bitPicker.ensureLoaded();
        bitPicker.emitSummary();
      } else if (!$("ui-feedback")?.hidden && !_uiBusy && $("ui-feedback")) {
        uiEditorNotice("", false);
      }
    };
    sel.addEventListener("change", syncBitBox);

    _uiGetVal = () => {
      const choice = browserChoiceParts(sel.value);
      const picked = choice.backend === "bitbrowser" ? bitPicker.getValue() : { profileId: "", profileName: "" };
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
        ? `${account.nickname} · 单号推荐系统 Chrome/CDP；多号推荐 Fingerprint Chromium 或绑定比特浏览器独立窗口。`
        : `${account.nickname} · 切换时会关闭该账号当前浏览器，下次任务使用新内核。`,
      {
        okText: "保存切换",
        wide: true,
        submit: async val => {
          if (val.browser_backend === "bitbrowser" && !val.external_profile_id) {
            throw new Error("请先选择或填写一个比特浏览器窗口 ID");
          }
        },
      },
    );
    syncBitBox();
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

let BITBROWSER_PROFILES = [];
async function refreshBitbrowserPanel() {
  const urlInput = $("bitbrowser-api-url");
  if (!urlInput) return;
  try {
    const cfg = await api("/api/external-browsers/bitbrowser/config");
    urlInput.value = cfg.api_url || "http://127.0.0.1:54345";
    const keyInput = $("bitbrowser-api-key");
    if (keyInput) {
      keyInput.value = "";
      keyInput.placeholder = cfg.api_key_set ? "已保存 Token（留空保持不变）" : "未开启接口 Token 校验可留空";
    }
    const closeIdle = $("bitbrowser-close-idle");
    if (closeIdle) closeIdle.checked = cfg.close_on_idle !== false;
  } catch (e) {
    // 忽略初始化读取失败，保持默认值
  }
}

async function saveBitbrowserConfig() {
  const button = evtBtn();
  const apiUrl = ($("bitbrowser-api-url") || {}).value || "";
  const apiKey = ($("bitbrowser-api-key") || {}).value || "";
  const closeIdle = Boolean(($("bitbrowser-close-idle") || {}).checked);
  await withBusy(button, "保存中", async () => {
    try {
      await api("/api/external-browsers/bitbrowser/config", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          api_url: apiUrl.trim(),
          api_key: apiKey.trim() || null,
          close_on_idle: closeIdle,
        }),
      });
      toast("比特浏览器配置已保存", "ok");
      await refreshBitbrowserPanel();
    } catch (e) {
      toast("保存失败：" + e.message, "err");
    }
  });
}

async function testBitbrowserConnection() {
  const button = evtBtn();
  const pill = $("bitbrowser-status-pill");
  const apiUrl = ($("bitbrowser-api-url") || {}).value || "";
  const apiKey = ($("bitbrowser-api-key") || {}).value || "";
  await withBusy(button, "检测中", async () => {
    try {
      const res = await api("/api/external-browsers/bitbrowser/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          api_url: apiUrl.trim() || null,
          api_key: apiKey.trim() || null,
        }),
      });
      if (pill) {
        pill.className = "pill active";
        pill.textContent = "已连接";
      }
      toast(res.message || "比特浏览器 Local API 连接正常", "ok");
    } catch (e) {
      if (pill) {
        pill.className = "pill invalid";
        pill.textContent = "未连接";
      }
      toast("检测失败：" + e.message, "err", 7000);
    }
  });
}

function renderBitbrowserProfiles() {
  const table = $("bitbrowser-profiles-table");
  if (!table) return;
  const query = String(($("bitbrowser-profile-search") || {}).value || "").trim().toLowerCase();
  const rows = BITBROWSER_PROFILES
    .map(item => ({ item, meta: bitbrowserProfileDisplay(item) }))
    .filter(({ meta }) => !query || meta.searchHay.includes(query));
  table.querySelector("tbody").innerHTML = rows.map(({ item, meta }) => {
    const boundHtml = (item.bound_accounts || []).map(
      b => `<span class="pill active" style="margin-right:4px">${esc((typeof PF_NAME !== "undefined" && PF_NAME[b.platform]) || b.platform)} · ${esc(b.nickname)}</span>`
    ).join("");
    const safeId = esc(meta.pid);
    const showSeq = meta.seq && !meta.title.includes(`#${meta.seq}`);
    const netText = [meta.ipCountry, meta.proxyLabel || meta.ip].filter(Boolean).join(" · ") || "代理由窗口内配置";
    return `<tr>
      <td>
        <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap">
          ${showSeq ? `<span class="pill bare" style="font-family:var(--mono);font-size:11px">#${esc(meta.seq)}</span>` : ""}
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
        <button type="button" class="ghost sm" data-bit-import-id="${safeId}" data-bit-import-name="${esc(meta.saveName)}" onclick="importBitbrowserAccount(this.dataset.bitImportId, this.dataset.bitImportName, this)">${ic("i-plus")}免扫码导入</button>
      </td>
    </tr>`;
  }).join("") || empty(3, "未匹配到比特浏览器窗口", "i-inbox", "请确认比特浏览器已创建窗口或清空搜索词");
}

async function loadBitbrowserProfiles({ silent = false } = {}) {
  const button = silent ? null : evtBtn();
  const wrap = $("bitbrowser-profiles-wrap");
  const pill = $("bitbrowser-status-pill");
  const pfSel = $("bitbrowser-import-platform");
  if (!silent && pfSel && typeof PLATFORM === "string" && [...pfSel.options].some(o => o.value === PLATFORM)) {
    pfSel.value = PLATFORM;
  }
  const run = async () => {
    try {
      const res = await api("/api/external-browsers/bitbrowser/profiles?page=1&page_size=100");
      BITBROWSER_PROFILES = res.profiles || [];
      if (wrap) wrap.hidden = false;
      if (pill) {
        pill.className = "pill active";
        pill.textContent = `已连接 · ${BITBROWSER_PROFILES.length} 个窗口`;
      }
      renderBitbrowserProfiles();
      if (!silent) toast(`已读取 ${BITBROWSER_PROFILES.length} 个比特浏览器窗口`, "ok");
    } catch (e) {
      if (pill) {
        pill.className = "pill invalid";
        pill.textContent = "连接失败";
      }
      if (!silent) toast("拉取比特浏览器窗口失败：" + e.message, "err", 7000);
    }
  };
  if (button) await withBusy(button, "拉取中", run);
  else await run();
}

async function importBitbrowserAccount(profileId, profileName, button) {
  const pfSel = $("bitbrowser-import-platform");
  const roleSel = $("bitbrowser-import-role");
  const platform = (pfSel && pfSel.value) || (typeof PLATFORM === "string" ? PLATFORM : "xhs");
  const accountRole = (roleSel && roleSel.value) || "publish";
  await withBusy(button || evtBtn(), "导入中", async () => {
    try {
      const res = await api("/api/external-browsers/bitbrowser/import-account", {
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
      toast(`已免扫码导入比特浏览器账号：${acc.nickname || profileId}`, "ok", 6000);
      await Promise.all([
        refreshAccounts(),
        loadBitbrowserProfiles({ silent: true }),
      ]);
      window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
    } catch (e) {
      toast("导入失败：" + e.message, "err", 8000);
    }
  });
}

async function refreshBrowserRuntimes() {
  refreshBitbrowserPanel();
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
  if (account.browser_backend === "bitbrowser") {
    toast("该账号已绑定比特浏览器独立窗口，硬件指纹与 WebRTC 由比特浏览器内核托管，请在比特浏览器客户端中修改窗口配置", "info", 6000);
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

// 09-proxies-settings.js — 代理池增删改查、连通性归属地探测、兼容矩阵与全局下载/AI 设置。
// ─── 代理池 ───
let PROXIES = [];
let LAST_DETECT = null;   // {url, geo} 判别结果,加入池时一并带上归属地
let PROXY_FILTER = "all";
const SELECTED_PROXY_IDS = new Set();
const PROXY_TESTING_IDS = new Set();

function dismissProxyFormatHelp(event) {
  const help = $("px-format-help");
  if (!help?.open) return;
  if (event.type === "keydown") {
    if (event.key !== "Escape" || event.isComposing) return;
    help.open = false;
    $("px-format-toggle")?.focus();
    event.preventDefault();
    event.stopPropagation();
  }
}
function syncProxyFormatHelp(help) {
  const method = help.open ? "addEventListener" : "removeEventListener";
  document[method]("keydown", dismissProxyFormatHelp, true);
}
function proxyInputOptions() {
  return {
    default_scheme: $("px-proto")?.value || "http",
    input_format: $("px-format")?.value || "auto",
  };
}
function suggestGeoLabel(g, existingLabels = new Set()) {
  if (!g) return "";
  const parts = [g.country, g.city || g.region].map(x => String(x || "").trim()).filter(Boolean);
  const base = parts.join("·");
  if (!base) return "";
  if (!existingLabels.has(base)) return base;
  let seq = 2;
  while (existingLabels.has(`${base}-${String(seq).padStart(2, "0")}`)) seq++;
  return `${base}-${String(seq).padStart(2, "0")}`;
}
function showProxyDetectBanner(message, tone = "neutral") {
  const el = $("px-detect-banner");
  if (!el) return;
  if (!message) { el.hidden = true; el.innerHTML = ""; return; }
  el.hidden = false;
  if (tone === "ok" || tone === "err") el.dataset.tone = tone;
  else el.removeAttribute("data-tone");
  el.innerHTML = `<span>${esc(message)}</span><button type="button" class="ghost sm" style="min-height:22px;padding:1px 6px" onclick="showProxyDetectBanner('')">关闭</button>`;
}
function filteredPoolProxies() {
  return PROXIES.filter(p => {
    if (PROXY_FILTER === "ok") return p.enabled !== false && p.status === "ok";
    if (PROXY_FILTER === "idle") return p.enabled !== false && !Number(p.used_by || 0);
    if (PROXY_FILTER === "bound") return Number(p.used_by || 0) > 0;
    if (PROXY_FILTER === "mainland") return Boolean(p.geo_checked && p.is_mainland);
    if (PROXY_FILTER === "overseas") return Boolean(p.geo_checked && !p.is_mainland);
    if (PROXY_FILTER === "issue") return p.enabled === false || ["bad", "auth_error", "blocked", "unknown"].includes(p.status);
    return true;
  });
}
function syncProxyBatchBar() {
  const validIds = new Set(PROXIES.map(p => p.id));
  for (const id of [...SELECTED_PROXY_IDS]) {
    if (!validIds.has(id)) SELECTED_PROXY_IDS.delete(id);
  }
  const bar = $("px-batch-bar");
  const cnt = $("px-sel-count");
  if (cnt) cnt.textContent = String(SELECTED_PROXY_IDS.size);
  if (bar) bar.hidden = SELECTED_PROXY_IDS.size === 0;
  const checkAll = $("px-check-all");
  if (checkAll) {
    const visible = filteredPoolProxies();
    const selVisible = visible.filter(p => SELECTED_PROXY_IDS.has(p.id)).length;
    checkAll.checked = visible.length > 0 && selVisible === visible.length;
    checkAll.indeterminate = selVisible > 0 && selVisible < visible.length;
  }
}
function setProxyPoolFilter(flt) {
  PROXY_FILTER = flt || "all";
  renderProxyPoolView();
}
function onRowProxySelect(id, checked) {
  if (checked) SELECTED_PROXY_IDS.add(Number(id));
  else SELECTED_PROXY_IDS.delete(Number(id));
  syncProxyBatchBar();
}
function toggleSelectAllProxies(checked) {
  filteredPoolProxies().forEach(p => {
    if (checked) SELECTED_PROXY_IDS.add(p.id);
    else SELECTED_PROXY_IDS.delete(p.id);
  });
  renderProxyPoolView();
}
function clearProxySelection() {
  SELECTED_PROXY_IDS.clear();
  renderProxyPoolView();
}
async function copyPoolProxyUrl(id) {
  const p = PROXIES.find(x => x.id === id);
  const text = p && (p.url_full || p.url);
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    toast("已复制完整代理地址", "ok", 2200);
  } catch (e) {
    toast("复制失败，可在「编辑」中查看完整地址", "err");
  }
}
function renderProxyPoolView() {
  const tb = $("proxy-table");
  if (!tb) return;
  const kpiEl = $("px-kpi-bar");
  if (kpiEl) {
    const counts = {
      all: PROXIES.length,
      ok: PROXIES.filter(p => p.enabled !== false && p.status === "ok").length,
      idle: PROXIES.filter(p => p.enabled !== false && !Number(p.used_by || 0)).length,
      bound: PROXIES.filter(p => Number(p.used_by || 0) > 0).length,
      mainland: PROXIES.filter(p => p.geo_checked && p.is_mainland).length,
      overseas: PROXIES.filter(p => p.geo_checked && !p.is_mainland).length,
      issue: PROXIES.filter(p => p.enabled === false || ["bad", "auth_error", "blocked", "unknown"].includes(p.status)).length,
    };
    const specs = [
      ["all", "全部节点", counts.all],
      ["ok", "连通正常", counts.ok],
      ["idle", "空闲未绑", counts.idle],
      ["bound", "已绑账号", counts.bound],
      ["mainland", "大陆节点", counts.mainland],
      ["overseas", "境外节点", counts.overseas],
      ["issue", "待测 / 异常", counts.issue],
    ];
    kpiEl.innerHTML = specs.map(([key, label, num]) =>
      `<button type="button" class="px-kpi-chip${PROXY_FILTER === key ? " active" : ""}" onclick="setProxyPoolFilter('${key}')"><span>${esc(label)}</span><b>${num}</b></button>`
    ).join("");
  }

  const stCls = s => s === "ok" ? "active" : ["bad", "auth_error", "blocked"].includes(s) ? "invalid" : "bare";
  const stTxt = { ok: "可连接", bad: "连接失败", auth_error: "认证失败", blocked: "检测受限", unknown: "未测" };
  const geoCell = p => {
    if (!p.geo_checked) {
      return `<span class="pill bare">尚未检测</span><div class="mut" style="font-size:11px;margin-top:3px">点击右侧「测试」获取出口 IP</div>`;
    }
    const regionBadge = p.is_mainland
      ? `<span class="pill active bare">大陆 · ${esc(p.geo_loc || "CN")}</span>`
      : `<span class="pill downloading bare" title="境外/港澳台出口 IP，适配 TikTok / Instagram / Twitter / Rednote；国内平台登录可能触发异地验证">境外 · ${esc(p.geo_loc || "境外")}</span>`;
    return `<div>${regionBadge}</div>` +
      (p.exit_ip ? `<div class="mut" style="font-size:11px;margin-top:3px"><code>${esc(p.exit_ip)}</code>${p.isp ? " · " + esc(p.isp) : ""}</div>` : "");
  };
  const boundCell = p => {
    const accs = Array.isArray(p.bound_accounts) ? p.bound_accounts : [];
    const count = Number(p.used_by || accs.length || 0);
    if (!count) return `<span class="pill bare">空闲独立</span>`;
    if (!accs.length) {
      return `<span class="pill ${count > 1 ? "pending" : "active"}">${count > 1 ? `⚠️ 共用 ${count} 号` : `${count} 个账号`}</span>`;
    }
    const visibleAccs = accs.slice(0, 3);
    const rest = accs.length - visibleAccs.length;
    const allNames = accs.map(a => `${(typeof PF_NAME !== "undefined" && PF_NAME[a.platform]) || a.platform} · ${a.nickname}`).join("；");
    return `<div class="px-acc-list" title="${esc(allNames)}">
      ${visibleAccs.map(a => `<span class="px-acc-chip"><small>${esc((typeof PF_NAME !== "undefined" && PF_NAME[a.platform]) || a.platform)}</small>${esc(a.nickname)}</span>`).join("")}
      ${rest > 0 ? `<span class="pill bare">+${rest}</span>` : ""}
      ${p.same_platform_shared ? `<span class="pill pending bare" title="同平台下有多个账号共用该代理，建议尽量一号一独立代理">⚠️ 同平台共用</span>` : ""}
    </div>`;
  };

  const rows = filteredPoolProxies();
  if (!PROXIES.length) {
    tb.querySelector("tbody").innerHTML = empty(5, "代理池为空", "i-shield", "在上方粘贴地址快速添加，或点击右上角「批量导入」");
  } else if (!rows.length) {
    tb.querySelector("tbody").innerHTML = `<tr><td colspan="5"><div class="empty"><div class="empty-t">当前筛选条件下暂无节点</div><div class="empty-sub"><button type="button" class="ghost sm" onclick="setProxyPoolFilter('all')">查看全部节点 (${PROXIES.length})</button></div></div></td></tr>`;
  } else {
    tb.querySelector("tbody").innerHTML = rows.map(p => {
      const testing = PROXY_TESTING_IDS.has(p.id);
      const checked = SELECTED_PROXY_IDS.has(p.id);
      const scheme = String(p.scheme || (String(p.url || "").split("://")[0]) || "http").toUpperCase();
      const autoHint = !p.label && p.geo_checked ? suggestGeoLabel(p) : "";
      const titleHtml = p.label
        ? `<b>${esc(p.label)}</b>`
        : `<span class="mut"><b>${esc(autoHint || p.host_port || "(未命名)")}</b> <small>(未设备注)</small></span>`;
      return `<tr>
        <td><input type="checkbox" ${checked ? "checked" : ""} onchange="onRowProxySelect(${p.id}, this.checked)" aria-label="选择代理 ${esc(p.label || p.url)}"></td>
        <td>
          <div class="px-node-head">
            ${titleHtml}
            <span class="pxp-proto">${esc(scheme)}</span>
            <span class="pill ${stCls(p.status)}">${stTxt[p.status] || p.status}</span>
            ${p.enabled === false ? '<span class="pill bare">已停用</span>' : ""}
          </div>
          <div class="px-node-sub">
            <code>${esc(p.url)}</code>
            ${p.user_hint ? `<span class="px-user-hint" title="认证用户名首尾特征（密码已脱敏），用于区分同一网关下的不同通道">账号 ${esc(p.user_hint)}</span>` : ""}
            <button type="button" class="ghost sm px-mini-copy" onclick="copyPoolProxyUrl(${p.id})" title="复制含账密的完整代理地址">复制</button>
          </div>
          ${p.note ? `<div class="mut" style="font-size:11px;margin-top:3px">${esc(p.note)}</div>` : ""}
        </td>
        <td>${geoCell(p)}</td>
        <td>${boundCell(p)}</td>
        <td class="acttd">
          <button class="ghost sm" ${testing ? "disabled" : ""} onclick="testPoolProxy(${p.id})">${testing ? "测试中…" : "测试"}</button>
          <button class="ghost sm" onclick="editPoolProxy(${p.id})">编辑</button>
          <button class="ghost sm" onclick="togglePoolProxy(${p.id},${p.enabled})">${p.enabled ? "停用" : "启用"}</button>
          <button class="ghost sm danger" onclick="delPoolProxy(${p.id},${p.used_by})">${ic("i-trash")}删除</button>
        </td>
      </tr>`;
    }).join("");
  }
  syncProxyBatchBar();
}
async function refreshProxies() {
  const tb = $("proxy-table"); if (!tb) return;
  let rows = [];
  try { rows = await api("/api/proxies"); } catch (e) { return; }
  PROXIES = rows;
  renderProxyPoolView();
}
async function detectProxy() {
  const raw = $("px-url").value.trim();
  if (!raw) { toast("请先填写代理地址", "err"); $("px-url").focus(); return; }
  const btn = $("px-btn-detect") || (typeof event !== "undefined" && event?.target?.closest?.("button"));
  const oldHtml = btn ? btn.innerHTML : "";
  if (btn) { btn.disabled = true; btn.textContent = "检测中…"; }
  showProxyDetectBanner("正在自动探测 HTTP / SOCKS5 协议并查询出口 IP 归属地…");
  try {
    const r = await api("/api/proxies/detect", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: raw, ...proxyInputOptions() }) });
    if (!r.ok) {
      showProxyDetectBanner("检测未通过：" + (r.error || "连接失败"), "err");
      return;
    }
    if ($("px-proto") && (r.scheme === "http" || r.scheme === "socks5")) $("px-proto").value = r.scheme;
    $("px-url").value = r.recommend;
    if ($("px-format")) $("px-format").value = "auto";
    if (typeof csSyncAll === "function") csSyncAll();
    LAST_DETECT = { url: r.recommend, geo: r.geo || null };
    if (r.geo && $("px-label") && !$("px-label").value.trim()) {
      const existing = new Set(PROXIES.map(x => x.label).filter(Boolean));
      $("px-label").value = suggestGeoLabel(r.geo, existing) || "已验证节点";
    }
    const tag = r.scheme.toUpperCase() + (r.auth === "required" ? " · 含认证" : " · 免密");
    showProxyDetectBanner(`✓ 连通正常（${tag}）${r.geo_text ? " · " + r.geo_text : ""} — 点击「加入代理池」即可保存`, "ok");
    if (!r.browser_ok && r.note) toast("⚠️ " + r.note, "err", 8000);
  } catch (e) {
    showProxyDetectBanner("检测失败：" + e.message, "err");
  } finally {
    if (btn) { btn.disabled = false; btn.innerHTML = oldHtml; }
  }
}
async function addProxy() {
  const url = $("px-url").value.trim();
  if (!url) { toast("请先粘贴代理地址", "err"); $("px-url").focus(); return; }
  const matchedDetect = (LAST_DETECT && LAST_DETECT.url === url) ? LAST_DETECT : null;
  const geo = matchedDetect ? matchedDetect.geo : null;
  const existingLabels = new Set(PROXIES.map(x => x.label).filter(Boolean));
  let label = $("px-label").value.trim();
  if (!label && geo) label = suggestGeoLabel(geo, existingLabels);
  const note = $("px-note") ? $("px-note").value.trim() : "";
  try {
    const created = await api("/api/proxies", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, label, note, geo, ...proxyInputOptions() }) });
    $("px-url").value = "";
    $("px-label").value = "";
    if ($("px-note")) $("px-note").value = "";
    LAST_DETECT = null;
    showProxyDetectBanner("");
    toast("已加入代理池" + (!geo ? "，正在后台自动检测出口…" : ""), "ok");
    await refreshProxies();
    // 未提前点「检测并识别」时，加入后自动探测一次出口与归属地（若无备注顺手按地区补齐）
    if (created && created.id && !geo) {
      runConcurrentProxyTests([created.id], { autoNameUnnamed: !label, quiet: true });
    }
  } catch (e) { toast("添加失败：" + e.message, "err"); }
}
async function delPoolProxy(id, used) {
  if (!await uiConfirm({ title: "删除代理节点", okText: "确认删除", danger: true,
    message: "确认从代理池删除该节点？" + (used ? `\n⚠️ 当前有 ${used} 个账号正在引用该代理，删除后请及时核对这些账号的代理设置。` : "") })) return;
  try {
    const res = await api("/api/proxies/" + id, { method: "DELETE" });
    SELECTED_PROXY_IDS.delete(id);
    toast("已从代理池删除", "ok");
    if (res && res.warning) setTimeout(() => toast("⚠️ " + res.warning, "info", 6500), 260);
    refreshProxies(); refreshAccounts();
  } catch (e) { toast("删除失败：" + e.message, "err"); }
}
async function editPoolProxy(id) {
  const p = PROXIES.find(x => x.id === id);
  if (!p) return;
  let detectedGeo = null;
  const saved = await new Promise(resolve => {
    _uiResolve = resolve; _uiCancelVal = null;
    const body = $("ui-body");
    const canSuggest = Boolean(p.country || p.city || p.region);
    body.innerHTML = `
      <div class="stack" style="gap:12px">
        <div class="form-field">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:6px">
            <label for="pxe-label" style="margin:0;color:var(--mut);font-size:12px;font-weight:550">节点备注</label>
            ${canSuggest ? `<button type="button" class="ghost sm" id="pxe-auto-lbl" style="min-height:22px;padding:1px 8px;font-size:11px">按当前归属地生成</button>` : ""}
          </div>
          <input id="pxe-label" value="${esc(p.label || "")}" placeholder="例如：美区静态-01 / 住宅-广东深圳">
        </div>
        <div class="form-field">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:6px">
            <label for="pxe-url" style="margin:0;color:var(--mut);font-size:12px;font-weight:550">代理地址（修改后会自动同步给已绑定的账号）</label>
            <button type="button" class="ghost sm" id="pxe-toggle-eye" style="min-height:22px;padding:1px 8px;font-size:11px">显示完整账密</button>
          </div>
          <div class="pxp-custom-row">
            <input id="pxe-url" type="password" value="${esc(p.url_full || "")}" placeholder="http://user:pass@host:port 或 socks5://host:port" autocomplete="off" spellcheck="false">
            <button type="button" class="ghost sm" id="pxe-detect">${ic("i-network")}检测连通性</button>
          </div>
          <div id="pxe-detect-msg" class="pxp-detect-msg" style="margin-top:8px">${p.geo_checked ? `当前记录出口：${esc(p.exit_ip || "-")} · ${esc(p.geo_loc || "未知")}` : "尚未记录出口 IP，可点击「检测连通性」核验"}</div>
        </div>
        <div class="form-field">
          <label for="pxe-note">补充说明（可选）</label>
          <input id="pxe-note" value="${esc(p.note || "")}" placeholder="如：独享静态住宅 / 2026-12 到期 / TikTok 主号专用">
        </div>
        <label class="pxp-save-chk" style="padding-top:2px">
          <input type="checkbox" id="pxe-enabled" ${p.enabled !== false ? "checked" : ""}>
          <span>启用该节点（允许参与自动分配与健康调度）</span>
        </label>
      </div>`;

    const urlInp = $("pxe-url");
    const lblInp = $("pxe-label");
    const eyeBtn = $("pxe-toggle-eye");
    const detBtn = $("pxe-detect");
    const detMsg = $("pxe-detect-msg");
    const autoLblBtn = $("pxe-auto-lbl");
    if (autoLblBtn) {
      autoLblBtn.onclick = () => {
        const existing = new Set(PROXIES.filter(x => x.id !== id).map(x => x.label).filter(Boolean));
        lblInp.value = suggestGeoLabel(detectedGeo || p, existing) || lblInp.value;
      };
    }
    if (eyeBtn && urlInp) {
      eyeBtn.onclick = () => {
        const hidden = urlInp.type === "password";
        urlInp.type = hidden ? "text" : "password";
        eyeBtn.textContent = hidden ? "隐藏账密" : "显示完整账密";
      };
    }
    if (detBtn && urlInp && detMsg) {
      detBtn.onclick = async () => {
        const raw = urlInp.value.trim();
        if (!raw) { detMsg.dataset.tone = "err"; detMsg.textContent = "请先填写代理地址"; urlInp.focus(); return; }
        detBtn.disabled = true; const old = detBtn.innerHTML; detBtn.textContent = "检测中…";
        detMsg.removeAttribute("data-tone"); detMsg.textContent = "正在检测协议连通性与出口归属地…";
        try {
          const r = await api("/api/proxies/detect", {
            method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ url: raw }) });
          if (!r.ok) { detMsg.dataset.tone = "err"; detMsg.textContent = "检测未通过：" + (r.error || "连接失败"); return; }
          urlInp.value = r.recommend || raw;
          detectedGeo = r.geo || null;
          if (!lblInp.value.trim() && r.geo) {
            const existing = new Set(PROXIES.filter(x => x.id !== id).map(x => x.label).filter(Boolean));
            lblInp.value = suggestGeoLabel(r.geo, existing);
          }
          detMsg.dataset.tone = "ok";
          detMsg.textContent = `✓ 连通正常（${String(r.scheme || "").toUpperCase()}）${r.geo_text ? " · " + r.geo_text : ""}`;
        } catch (e) {
          detMsg.dataset.tone = "err"; detMsg.textContent = "检测失败：" + e.message;
        } finally { detBtn.disabled = false; detBtn.innerHTML = old; }
      };
    }
    _uiGetVal = () => ({
      label: $("pxe-label").value.trim(),
      url: $("pxe-url").value.trim(),
      note: $("pxe-note").value.trim(),
      enabled: $("pxe-enabled").checked,
    });
    _uiOpen("编辑代理节点", p.used_by ? `当前已关联 ${p.used_by} 个账号，保存后会自动同步最新配置。` : "可同时修改备注、代理地址、账密或启用状态。", {
      okText: "保存修改",
      wide: true,
      icon: "i-edit",
      submit: async val => {
        if (!val.url) uiEditorError("代理地址不能为空", "pxe-url");
        await api("/api/proxies/" + id, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ...val, geo: detectedGeo }),
        });
      },
    });
  });
  if (!saved) return;
  toast("代理节点已更新", "ok");
  refreshProxies();
  refreshAccounts();
  window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
}
async function togglePoolProxy(id, enabled) {
  try {
    await api("/api/proxies/" + id, {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled: !enabled }) });
    refreshProxies(); refreshAccounts();
  } catch (e) { toast("操作失败：" + e.message, "err"); }
}
async function runConcurrentProxyTests(ids, { autoNameUnnamed = false, quiet = false, triggerBtn = null } = {}) {
  const targetIds = [...new Set(ids.map(Number).filter(Boolean))];
  if (!targetIds.length) return { okCount: 0, failCount: 0 };
  targetIds.forEach(id => PROXY_TESTING_IDS.add(id));
  renderProxyPoolView();
  const oldHtml = triggerBtn ? triggerBtn.innerHTML : "";
  if (triggerBtn) triggerBtn.disabled = true;
  let done = 0, okCount = 0, failCount = 0;
  const syncProgress = () => {
    if (triggerBtn) triggerBtn.textContent = `测试中 ${done}/${targetIds.length}…`;
  };
  syncProgress();
  const queue = [...targetIds];
  const existingLabels = new Set(PROXIES.map(x => x.label).filter(Boolean));
  const worker = async () => {
    while (queue.length) {
      const pid = queue.shift();
      try {
        const r = await api("/api/proxies/" + pid + "/test", { method: "POST" });
        if (r.ok) okCount++; else failCount++;
        const row = PROXIES.find(x => x.id === pid);
        if (row) {
          row.status = r.ok ? "ok" : "bad";
          if (r.geo) {
            row.exit_ip = r.geo.ip || row.exit_ip || "";
            row.country = r.geo.country || row.country || "";
            row.region = r.geo.region || row.region || "";
            row.city = r.geo.city || row.city || "";
            row.isp = r.geo.isp || row.isp || "";
            row.geo_loc = [row.country, row.region, row.city].filter(Boolean).join(" · ");
            row.geo_checked = Boolean(row.exit_ip || row.country);
            if (typeof isMainlandGeoClient === "function") {
              row.is_mainland = isMainlandGeoClient(row.country, row.region, row.city);
            }
            if (autoNameUnnamed && !row.label) {
              const newLabel = suggestGeoLabel(r.geo, existingLabels);
              if (newLabel) {
                existingLabels.add(newLabel);
                row.label = newLabel;
                await api("/api/proxies/" + pid, {
                  method: "PUT", headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ label: newLabel }),
                }).catch(() => {});
              }
            }
          }
        }
      } catch (e) {
        failCount++;
      } finally {
        done++;
        PROXY_TESTING_IDS.delete(pid);
        syncProgress();
        renderProxyPoolView();
      }
    }
  };
  await Promise.all(Array.from({ length: Math.min(3, targetIds.length) }, () => worker()));
  if (triggerBtn) { triggerBtn.disabled = false; triggerBtn.innerHTML = oldHtml; }
  await refreshProxies();
  if (!quiet) {
    toast(`检测完成：可连接 ${okCount} 个${failCount ? ` · 未通过 ${failCount} 个` : ""}`, failCount && !okCount ? "err" : "ok");
  }
  return { okCount, failCount };
}
async function testPoolProxy(id) {
  if (PROXY_TESTING_IDS.has(id)) return;
  PROXY_TESTING_IDS.add(id);
  renderProxyPoolView();
  try {
    const r = await api("/api/proxies/" + id + "/test", { method: "POST" });
    toast((r.ok ? "连接可用 ✓ " : "检测未通过 ✗ ") + (r.geo_text || r.detail || ""), r.ok ? "ok" : "err");
  } catch (e) {
    toast("测试失败：" + e.message, "err");
  } finally {
    PROXY_TESTING_IDS.delete(id);
    refreshProxies();
  }
}
async function testAllProxies() {
  if (!PROXIES.length) { toast("代理池为空，请先添加节点", "info"); return; }
  const targets = filteredPoolProxies();
  const list = targets.length ? targets : PROXIES;
  await runConcurrentProxyTests(list.map(p => p.id), { triggerBtn: $("px-btn-test-all") });
}
async function batchTestPoolProxies() {
  const ids = [...SELECTED_PROXY_IDS];
  if (!ids.length) return;
  await runConcurrentProxyTests(ids, { triggerBtn: typeof event !== "undefined" ? event?.target?.closest?.("button") : null });
}
async function batchAutoNameProxies() {
  const targets = PROXIES.filter(p => SELECTED_PROXY_IDS.has(p.id) && !p.label && p.geo_checked);
  if (!targets.length) {
    toast("所选节点均已有备注，或尚未检测出归属地（可先执行批量测试）", "info");
    return;
  }
  const usedLabels = new Set(PROXIES.map(x => x.label).filter(Boolean));
  let updated = 0;
  for (const p of targets) {
    const nextLbl = suggestGeoLabel(p, usedLabels);
    if (!nextLbl) continue;
    usedLabels.add(nextLbl);
    try {
      await api("/api/proxies/" + p.id, {
        method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ label: nextLbl }) });
      updated++;
    } catch (e) {}
  }
  toast(`已按归属地自动命名 ${updated} 个节点`, "ok");
  refreshProxies();
}
async function batchTogglePoolProxies(enabled) {
  const ids = [...SELECTED_PROXY_IDS];
  if (!ids.length) return;
  let count = 0;
  for (const id of ids) {
    try {
      await api("/api/proxies/" + id, {
        method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ enabled: !!enabled }) });
      count++;
    } catch (e) {}
  }
  toast(`已批量${enabled ? "启用" : "停用"} ${count} 个节点`, "ok");
  refreshProxies(); refreshAccounts();
}
async function batchDeletePoolProxies() {
  const rows = PROXIES.filter(p => SELECTED_PROXY_IDS.has(p.id));
  if (!rows.length) return;
  const boundTotal = rows.reduce((s, p) => s + Number(p.used_by || 0), 0);
  if (!await uiConfirm({
    title: `批量删除代理（共 ${rows.length} 个）`,
    okText: "确认批量删除",
    danger: true,
    message: `确定从代理池删除已选的 ${rows.length} 个节点？` + (boundTotal ? `\n⚠️ 其中关联了 ${boundTotal} 个账号引用，删除后请核对相关账号代理设置。` : ""),
  })) return;
  let deleted = 0;
  for (const p of rows) {
    try {
      await api("/api/proxies/" + p.id, { method: "DELETE" });
      SELECTED_PROXY_IDS.delete(p.id);
      deleted++;
    } catch (e) {}
  }
  toast(`已删除 ${deleted} 个代理节点`, "ok");
  refreshProxies(); refreshAccounts();
}
async function importProxies() {
  const defaults = proxyInputOptions();
  let importRes = null;
  const result = await new Promise(resolve => {
    _uiResolve = resolve; _uiCancelVal = null;
    const body = $("ui-body");
    body.innerHTML = `
      <div class="stack" style="gap:12px">
        <div class="form-grid" style="grid-template-columns:1fr 1.3fr;gap:10px">
          <div class="form-field">
            <label for="pxi-proto">未带协议时默认按</label>
            <select id="pxi-proto">
              <option value="http"${defaults.default_scheme === "http" ? " selected" : ""}>HTTP</option>
              <option value="socks5"${defaults.default_scheme === "socks5" ? " selected" : ""}>SOCKS5</option>
            </select>
          </div>
          <div class="form-field">
            <label for="pxi-format">账密分隔格式</label>
            <select id="pxi-format">
              <option value="auto"${defaults.input_format === "auto" ? " selected" : ""}>自动识别（推荐）</option>
              <option value="host_colon">主机:端口:用户名:密码</option>
              <option value="host_csv">主机,端口,用户名,密码</option>
              <option value="host_at">主机:端口@用户名:密码</option>
              <option value="auth_colon">用户名:密码:主机:端口</option>
              <option value="auth_at">用户名:密码@主机:端口</option>
              <option value="host_hash">主机:端口##用户名##密码</option>
            </select>
          </div>
        </div>
        <div class="form-field">
          <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:6px">
            <label for="pxi-text" style="margin:0;color:var(--mut);font-size:12px;font-weight:550">粘贴代理列表（每行一条，可写「备注 | 地址」）</label>
            <span class="mut" id="pxi-count" style="font-size:11.5px">待粘贴</span>
          </div>
          <textarea id="pxi-text" rows="7" spellcheck="false" style="font-family:var(--mono);font-size:12px" placeholder="美区静态-01 | socks5://user:pass@us.example.com:1080&#10;proxy.example.com:8080:USER:TOKEN&#10;proxy.example.com,8080,USER,TOKEN"></textarea>
        </div>
        <label class="pxp-save-chk">
          <input type="checkbox" id="pxi-autotest" checked>
          <span>导入后自动并发检测连通性与归属地（并为空备注节点自动按地区命名）</span>
        </label>
      </div>`;
    enhanceSelect($("pxi-proto"));
    enhanceSelect($("pxi-format"));
    const txt = $("pxi-text"), cnt = $("pxi-count");
    txt.addEventListener("input", () => {
      const n = txt.value.split(/\r?\n/).map(l => l.trim()).filter(l => l && !l.startsWith("#")).length;
      cnt.textContent = n ? `已识别 ${n} 行待导入` : "待粘贴";
    });
    _uiGetVal = () => ({
      text: txt.value,
      default_scheme: $("pxi-proto").value,
      input_format: $("pxi-format").value,
      autoTest: $("pxi-autotest").checked,
    });
    _uiOpen("批量导入代理", "自动校验格式并过滤池内重复节点；已带 http:// 或 socks5:// 前缀的行会保留原协议。", {
      okText: "开始导入",
      wide: true,
      icon: "i-plus",
      busyText: "导入中",
      noticeText: "",
      submit: async payload => {
        if (!payload.text.trim()) uiEditorError("请先粘贴至少一条代理记录", "pxi-text");
        importRes = await api("/api/proxies/import", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            text: payload.text,
            default_scheme: payload.default_scheme,
            input_format: payload.input_format,
          }),
        });
      },
    });
  });
  if (!result || !importRes) return;
  let msg = `导入完成：新增 ${importRes.added} 条`;
  if (importRes.skipped) msg += ` · 重复跳过 ${importRes.skipped} 条`;
  if (importRes.invalid) msg += ` · 格式无效 ${importRes.invalid} 条`;
  toast(msg, importRes.added ? "ok" : "info");
  if (importRes.invalid_samples?.length) toast(importRes.invalid_samples.join("\n"), "err", 10000);
  await refreshProxies();
  if (result.autoTest && Array.isArray(importRes.added_ids) && importRes.added_ids.length) {
    runConcurrentProxyTests(importRes.added_ids, { autoNameUnnamed: true, triggerBtn: $("px-btn-test-all") });
  }
}
async function assignAllProxies() {
  const poolTargets = (ALL_ACCOUNTS && ALL_ACCOUNTS.length) ? ALL_ACCOUNTS : ACCOUNTS;
  const noProxy = poolTargets.filter(a => !a.has_proxy).length;
  if (!noProxy) { toast("所有账号都已配置代理", "info"); return; }
  if (!await uiConfirm({ title: "批量分配代理", message: `将为 ${noProxy} 个尚未配置代理的账号从池内自动分配（优先空闲独立且地区匹配的节点，池余量不足时按最少占用复用）。是否继续？` })) return;
  const btn = typeof event !== "undefined" ? event?.target?.closest?.("button") : null;
  const oldHtml = btn ? btn.innerHTML : "";
  if (btn) { btn.disabled = true; btn.textContent = "分配中…"; }
  try {
    const r = await api("/api/accounts/assign-proxies-all", { method: "POST" });
    let msg = `已为 ${r.assigned} 个账号分配代理`;
    if (r.unassigned) msg += `，仍有 ${r.unassigned} 个未分到`;
    toast(msg, r.unassigned ? "info" : "ok");
    if (r.warning) setTimeout(() => toast("⚠️ " + r.warning, "info", 7000), 280);
    refreshAccounts(); refreshProxies();
    window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
  } catch (e) { toast("分配失败：" + e.message, "err"); }
  finally { if (btn) { btn.disabled = false; btn.innerHTML = oldHtml; } }
}
async function testProxy(id) {
  const btn = evtBtn();
  await withBusy(btn, "测试中", async () => {
    try {
      const r = await api("/api/accounts/" + id + "/test-proxy", { method: "POST" });
      toast((r.ok ? "代理可用 ✓ " : "代理不可用 ✗ ") + (r.detail || ""), r.ok ? "ok" : "err");
    } catch (e) { toast("测试失败:" + e.message, "err"); }
  });
  refreshAccounts();
  window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
}
async function relogin(id, scope = "auto") {
  const btn = evtBtn();
  await withBusy(btn, "启动中", async () => {
    try {
      const res = await api("/api/accounts/" + id + "/relogin/start?scope=" + encodeURIComponent(scope), { method: "POST" });
      const label = res.login_scope === "creator" ? "创作平台" : "主站读取";
      toast("已打开" + label + "浏览器窗口,请扫码登录该账号", "info");
      pollReloginTask(res.task_id);
    } catch (e) { toast("启动失败:" + e.message, "err"); }
  });
}
function pollReloginTask(tid) {
  let t = null;
  let persistedShown = false;
  const tick = async () => {
    try {
      const r = await api("/api/login/browser/poll?task_id=" + tid);
      if (r.status === "persisted" && !persistedShown) {
        persistedShown = true;
        toast("扫码已确认，正在校验登录态", "info");
        refreshAccounts();
        window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
      } else if (r.status === "confirmed") {
        clearTimeout(t);
        if (r.profile_status === "invalid") {
          toast("登录校验未通过，请重新扫码", "err");
        } else {
          const suffix = ["error", "deferred"].includes(r.profile_status) ? "（资料可稍后刷新）" : "";
          toast("重新登录成功 " + (r.nickname || "") + suffix, r.profile_status === "error" ? "info" : "ok");
          const pxWarn = r.warning || r.environment?.proxy_warning || "";
          if (pxWarn) setTimeout(() => toast("⚠️ " + pxWarn, "info", 6500), 320);
        }
        refreshAccounts();
        window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
        return;
      } else if (r.status === "expired") {
        clearTimeout(t); toast("超时未登录,请重试", "err"); return;
      } else if (r.status === "error") {
        clearTimeout(t); toast("出错:" + (r.error || ""), "err"); return;
      }
      t = setTimeout(tick, 600);
    } catch (e) { clearTimeout(t); }
  };
  tick();
}
async function delAccount(id) {
  const a = findAnyAccount(id);
  const warn = a && a.monitor_count > 0 ? `\n关联的 ${a.monitor_count} 个主页作品监控也会暂停。` : "";
  if (!await uiConfirm({ title: "删除账号", message: "删除该账号将取消未执行任务、停用关联规则并清理独占登录环境；历史内容保留。执行中的操作需要先结束。" + warn, okText: "删除并停止关联任务", danger: true })) return;
  try {
    const result = await api("/api/accounts/" + id, { method: "DELETE" });
    toast(`账号已删除，取消 ${result.canceled_tasks || 0} 个任务，暂停 ${(result.disabled_rules || 0) + (result.disabled_monitors || 0)} 项规则/监控`, "ok", 6000);
    if (result.profile_cleanup_error) toast(result.profile_cleanup_error, "info", 7000);
    refreshAccounts(); refreshMonitors(); refreshCommentRules(); refreshCommentTasks(); refreshPublish();
    window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
  }
  catch (e) { toast("删除失败:" + e.message, "err"); }
}

// ─── API 兼容矩阵 / 多账号环境隔离 ───
let TRANSPORT_MATRIX = null;
function transportModeLabel(mode) {
  return ({ api: "API 直连", browser: "浏览器", hybrid: "API → 浏览器回退",
    auto: "原生协议优先", protocol: "仅原生协议",
    manual: "人工草稿", unavailable: "当前不可用", deferred: "已暂缓" })[mode] || mode || "未知";
}
function transportModeTag(mode) {
  const safe = ["api", "browser", "hybrid", "manual", "unavailable", "deferred"].includes(mode)
    ? mode
    : "manual";
  return `<span class="transport-mode ${safe}">${esc(transportModeLabel(mode))}</span>`;
}
function transportSupportTag(enabled, label) {
  return enabled
    ? `<span class="pill done bare">${esc(label)}可用</span>`
    : `<span class="pill skipped bare">${esc(label)}—</span>`;
}
function transportRoute(platform, operation) {
  return TRANSPORT_MATRIX?.rows?.find(row => row.platform === platform && row.operation === operation) || null;
}
function transportSourceSuffix(source) {
  const labels = { api: "API 直连", web_api: "API 直连", open_cli: "官方 CLI", browser: "浏览器",
    browser_fallback: "浏览器回退", api_browser_context: "浏览器上下文 API" };
  return labels[source] ? ` · ${labels[source]}` : "";
}
function renderTransportMatrix(data) {
  const body = $("transport-matrix-body"), isolation = $("transport-isolation-body");
  if (!body || !isolation) return;
  const platformNames = { douyin: "抖音", xhs: "小红书", rednote: "海外小红书", kuaishou: "快手", shipinhao: "视频号", tiktok: "TikTok", bilibili: "哔哩哔哩", instagram: "Instagram", twitter: "Twitter", facebook: "Facebook", youtube: "YouTube" };
  const rows = Array.isArray(data?.rows) ? data.rows : [];
  body.innerHTML = rows.length ? rows.map(row => `<tr>
    <td><b>${esc(platformNames[row.platform] || row.platform)}</b></td>
    <td>${esc(row.label || row.operation)}</td>
    <td>${transportSupportTag(!!(row.api || row.cli), row.cli && !row.api ? "官方 CLI" : "API")}</td>
    <td>${transportSupportTag(!!row.browser, "浏览器")}</td>
    <td>${transportModeTag(row.effective_mode)}${row.configured_mode !== row.effective_mode ? `<div class="isolation-note">配置：${esc(transportModeLabel(row.configured_mode))}</div>` : ""}</td>
    <td>${esc(row.reason || row.note || (row.fallback === "browser_on_confirmed_failure" ? "明确失败时回退；不确定写结果不重试" : "—"))}${row.platform === "shipinhao" && row.requires_channels_cdp ? `<div class="isolation-note"><a class="channels-inline-jump" href="#channels-protocol-card" onclick="event.preventDefault();openChannelsProtocolSettings()">${data?.settings?.channels_cdp_ready ? "管理本机微信通道 →" : "去配置本机微信通道 →"}</a></div>` : ""}${row.platform === "douyin" && row.cli ? `<div class="isolation-note"><a class="channels-inline-jump" href="#douyin-cli-card" onclick="event.preventDefault();openDouyinCliSettings()">${data?.settings?.douyin_open_cli_ready ? "管理抖音官方 CLI →" : "去配置抖音官方 CLI →"}</a></div>` : ""}</td>
  </tr>`).join("") : empty(6, "尚无兼容矩阵", "i-info");
  const accounts = Array.isArray(data?.accounts) ? data.accounts : [];
  isolation.innerHTML = accounts.length ? accounts.map(account => {
    const badge = (ok, yes, no) => `<span class="pill ${ok ? "done" : "pending"} bare">${esc(ok ? yes : no)}</span>`;
    return `<tr>
      <td><b>${esc(account.nickname || `账号 #${account.account_id}`)}</b><div class="isolation-note">${esc(platformNames[account.platform] || account.platform)} · #${Number(account.account_id) || "-"}</div></td>
      <td>${badge(account.profile_isolated, "独立", "缺失/重复")}</td>
      <td><div class="isolation-stack">${badge(account.credential_isolated, "登录态独立", "登录态待检查")}${badge(account.api_session_isolated, "会话独立", "会话共享")}${badge(account.api_environment_aligned, "参数对齐", "参数未对齐")}</div></td>
      <td>${badge(account.network_isolated, "专属代理", account.network_scope || "共享出口")}</td>
      <td><code>${esc(account.environment_id || "-")}</code>${account.warnings?.length ? `<div class="isolation-note">${account.warnings.map(esc).join("；")}</div>` : ""}</td>
    </tr>`;
  }).join("") : empty(5, "尚未添加账号", "i-user");
}
async function refreshTransportMatrix() {
  const status = $("transport-matrix-status");
  try {
    const data = await api("/api/settings/transport-matrix");
    TRANSPORT_MATRIX = data;
    renderTransportMatrix(data);
    globalThis.CreatorHubEngineSettings?.syncPlatforms?.(data?.accounts);
    if (status) status.textContent = `已核对 ${data.rows?.length || 0} 项能力、${data.accounts?.length || 0} 个账号环境`;
    return data;
  } catch (error) {
    if (status) status.textContent = "兼容矩阵读取失败：" + error.message;
    return null;
  }
}
globalThis.CreatorHubTransportMatrix = { load: refreshTransportMatrix, route: transportRoute };

// ─── 下载与统一 AI 文案设置 ───
let AI_CONFIG_STATE = null;
let AI_CHANNELS_STATE = { active_channel_id: "default", channels: [] };
let AI_CUSTOM_PRESETS = [];
let AI_ALL_PRESETS = [];

const AI_PROTO_LABELS = {
  openai_compatible: "Chat Completions",
  openai_responses: "OpenAI Responses",
  anthropic: "Anthropic Messages",
};

function openAiChannelsManager() {
  window.dispatchEvent(new Event("creatorhub:assistant:open-settings"));
}
function openAiSettingsSection() {
  if (typeof switchTab === "function") switchTab("settings", true);
  globalThis.CreatorHubWorkbench?.showSection?.("settings", "ai");
}
function openEngineSettingsSection(focusFieldId = "") {
  if (typeof switchTab === "function") switchTab("settings", true);
  globalThis.CreatorHubWorkbench?.showSection?.("settings", "engine");
  if (focusFieldId) {
    setTimeout(() => {
      const el = $(focusFieldId);
      if (!el) return;
      for (let d = el.closest("details"); d; d = d.parentElement?.closest("details")) d.open = true;
      el.scrollIntoView({ behavior: "smooth", block: "center" });
    }, 140);
  }
}
function _aiSelectedChannel() {
  const cid = $("ai-channel-id")?.value || AI_CHANNELS_STATE.active_channel_id || "default";
  return (AI_CHANNELS_STATE.channels || []).find(c => c.id === cid) || null;
}
function populateAiChannelSelectors(selectedId = "") {
  const sel = $("ai-channel-id");
  if (!sel) return;
  const channels = AI_CHANNELS_STATE.channels || [];
  const active = channels.find(c => c.id === AI_CHANNELS_STATE.active_channel_id);
  const activeHint = active
    ? `${active.display_name}${active.model ? `（${active.model}）` : "（未配模型）"}`
    : "默认渠道";
  const opts = [`<option value="">跟随 AI 助手当前渠道 · ${esc(activeHint)}</option>`];
  channels.forEach(c => {
    const status = c.configured ? (AI_PROTO_LABELS[c.provider] || c.provider) : "未完成配置";
    opts.push(`<option value="${esc(c.id)}">${esc(c.display_name)} · ${esc(c.model || "未选模型")}（${esc(status)}）</option>`);
  });
  sel.innerHTML = opts.join("");
  if (selectedId && [...sel.options].some(o => o.value === selectedId)) sel.value = selectedId;
  else sel.value = "";
  onAiChannelChange();
}
function onAiChannelChange() {
  const ch = _aiSelectedChannel();
  const dl = $("ai-channel-models-datalist");
  if (dl) {
    const models = ch?.models || [];
    dl.innerHTML = models.map(m => `<option value="${esc(m.id)}">${esc(m.name && m.name !== m.id ? `${m.name} (${m.id})` : m.id)}</option>`).join("");
  }
  const help = $("ai-channel-help");
  if (help) {
    if (!ch) {
      help.textContent = "暂无可用共享渠道，请点击右上角「添加/编辑渠道」在 AI 助手中先配置一个模型渠道。";
    } else if (!ch.configured) {
      help.textContent = `当前渠道「${ch.display_name}」尚未配置接口地址或模型 ID，请先到 AI 助手模型设置中补全保存。`;
    } else {
      help.textContent = `当前指向：${ch.display_name} · ${AI_PROTO_LABELS[ch.provider] || ch.provider} · 默认模型 ${ch.model}。`;
    }
  }
  syncAiStatusBanner();
  csSyncAll();
}
function populateAiPresetSelect(selectedId = "") {
  const sel = $("ai-default-preset");
  if (!sel) return;
  sel.innerHTML = (AI_ALL_PRESETS || []).map(p =>
    `<option value="${esc(p.id)}">${esc(p.name)}${p.builtin ? "" : "（自定义）"}</option>`
  ).join("");
  if (selectedId && [...sel.options].some(o => o.value === selectedId)) sel.value = selectedId;
  onAiPresetChange();
}
function onAiPresetChange() {
  const pid = $("ai-default-preset")?.value || "natural_cn";
  const preset = (AI_ALL_PRESETS || []).find(p => p.id === pid);
  const desc = $("ai-preset-desc");
  if (desc && preset) {
    desc.textContent = `${preset.description || preset.style_prompt.slice(0, 80)}（建议 ≤${preset.max_chars} 字；单条规则可单独覆盖）`;
  }
}
function onAiSourceChange() {
  const isCustom = Boolean($("ai-source-custom")?.checked);
  if ($("ai-panel-channel")) $("ai-panel-channel").hidden = isCustom;
  if ($("ai-panel-custom")) $("ai-panel-custom").hidden = !isCustom;
  syncAiStatusBanner();
  csSyncAll();
}
function onAiProxyModeChange() {
  const mode = $("ai-proxy-mode")?.value || "direct";
  const wrap = $("ai-proxy-url-wrap");
  if (wrap) wrap.hidden = mode !== "custom";
  if (mode !== "custom") setFieldError($("ai-proxy-url"), "");
}
function onAiClearKeyToggle() {
  const keyEl = $("ai-key");
  const clr = Boolean($("ai-clear-key")?.checked);
  if (keyEl) {
    keyEl.disabled = clr;
    if (clr) keyEl.value = "";
  }
}
function syncAiStatusBanner() {
  const strip = $("ai-status-strip");
  const title = $("ai-status-title");
  const desc = $("ai-status-desc");
  if (!strip || !title || !desc) return;
  const enabled = Boolean($("ai-enabled")?.checked);
  const isCustom = Boolean($("ai-source-custom")?.checked);
  let ready = false, routeText = "", reason = "";
  if (isCustom) {
    const base = ($("ai-base")?.value || "").trim();
    const model = ($("ai-model")?.value || "").trim();
    const proto = AI_PROTO_LABELS[$("ai-provider")?.value || "openai_compatible"] || "OpenAI";
    ready = Boolean(base && model);
    routeText = ready ? `独立接口 · ${proto} · ${model}` : "独立接口尚未填完地址或模型";
    reason = ready ? "" : "请填写接口基础地址与模型名称";
  } else {
    const ch = _aiSelectedChannel();
    const ovModel = ($("ai-channel-model-override")?.value || "").trim();
    const model = ovModel || ch?.model || "";
    ready = Boolean(ch?.base_url && model);
    const proto = AI_PROTO_LABELS[ch?.provider || "openai_compatible"] || "";
    routeText = ch
      ? `复用共享渠道「${ch.display_name}」· ${proto} · ${model || "未选模型"}`
      : "尚未配置共享模型渠道";
    reason = ready ? "" : "请先在「管理共享模型渠道」中配置接口地址与模型";
  }
  if (!enabled) {
    strip.dataset.state = "off";
    title.textContent = "AI 文案生成当前未启用";
    desc.textContent = `当前路由：${routeText}。开启下方总开关并保存后，勾选 AI 的自动评论规则即可生效。`;
  } else if (ready) {
    strip.dataset.state = "ready";
    title.textContent = `AI 文案已就绪 · ${routeText}`;
    desc.textContent = "自动评论规则可直接使用此配置，也可按单条规则覆盖人设预设或指定模型。";
  } else {
    strip.dataset.state = "warn";
    title.textContent = "AI 文案已开启但模型未就绪";
    desc.textContent = `${routeText} — ${reason}。`;
  }
}
function buildAiConfigDraft() {
  const isCustom = Boolean($("ai-source-custom")?.checked);
  const rawTemp = ($("ai-temp")?.value ?? "").trim();
  const tempVal = rawTemp === "" ? null : Number(rawTemp);
  return {
    enabled: Boolean($("ai-enabled")?.checked),
    source: isCustom ? "custom" : "channel",
    channel_id: $("ai-channel-id")?.value || "",
    model_override: ($("ai-channel-model-override")?.value || "").trim(),
    provider: $("ai-provider")?.value || "openai_compatible",
    base_url: ($("ai-base")?.value || "").trim(),
    api_key: ($("ai-key")?.value || "").trim(),
    clear_api_key: Boolean($("ai-clear-key")?.checked),
    api_path_mode: $("ai-path-mode")?.value || "auto",
    model: ($("ai-model")?.value || "").trim(),
    output_token_parameter: $("ai-token-param")?.value || "max_tokens",
    temperature: Number.isFinite(tempVal) ? tempVal : null,
    max_output_tokens: Math.max(64, Math.min(2048, Number($("ai-max-output-tokens")?.value) || 256)),
    timeout_seconds: Math.max(5, Math.min(90, Number($("ai-timeout")?.value) || 25)),
    max_chars: Math.max(15, Math.min(300, Number($("ai-max-chars")?.value) || 60)),
    language_mode: $("ai-language-mode")?.value || "auto",
    disable_thinking: Boolean($("ai-disable-thinking")?.checked),
    proxy_mode: $("ai-proxy-mode")?.value || "direct",
    proxy_url: ($("ai-proxy-url")?.value || "").trim(),
    default_preset_id: $("ai-default-preset")?.value || "natural_cn",
    custom_prompt: $("ai-prompt")?.value || "",
    custom_presets: AI_CUSTOM_PRESETS || [],
  };
}
function applyAiSettingsData(s, { force = false } = {}) {
  if (!s) return;
  AI_CHANNELS_STATE = s.ai_channels || AI_CHANNELS_STATE;
  const cfg = s.ai_config || {};
  AI_CONFIG_STATE = cfg;
  AI_ALL_PRESETS = Array.isArray(cfg.presets) ? cfg.presets : [];
  AI_CUSTOM_PRESETS = Array.isArray(cfg.custom_presets) ? cfg.custom_presets : [];
  if (!$("ai-enabled")) return;
  const assign = (id, prop, val) => {
    const el = $(id);
    if (!el) return;
    if (force) {
      delete el.dataset.wbEdited;
      el[prop] = val;
    } else if (!globalThis.CreatorHubWorkbench?.isDirty?.(id)) {
      el[prop] = val;
    }
  };
  assign("ai-enabled", "checked", !!cfg.enabled);
  const isCustom = cfg.source === "custom";
  if ($("ai-source-channel")) $("ai-source-channel").checked = !isCustom;
  if ($("ai-source-custom")) $("ai-source-custom").checked = isCustom;
  populateAiChannelSelectors(cfg.channel_id || "");
  assign("ai-channel-model-override", "value", cfg.model_override || "");
  assign("ai-provider", "value", cfg.provider || "openai_compatible");
  assign("ai-path-mode", "value", cfg.api_path_mode || "auto");
  assign("ai-base", "value", cfg.base_url || "");
  assign("ai-model", "value", cfg.model || "");
  assign("ai-token-param", "value", cfg.output_token_parameter || "max_tokens");
  assign("ai-temp", "value", cfg.temperature === null || cfg.temperature === undefined ? "" : String(cfg.temperature));
  assign("ai-max-chars", "value", String(cfg.max_chars || 60));
  assign("ai-language-mode", "value", cfg.language_mode || "auto");
  assign("ai-max-output-tokens", "value", String(cfg.max_output_tokens || 256));
  assign("ai-timeout", "value", String(cfg.timeout_seconds || 25));
  assign("ai-proxy-mode", "value", cfg.proxy_mode || "direct");
  assign("ai-proxy-url", "value", cfg.proxy_url || "");
  assign("ai-disable-thinking", "checked", cfg.disable_thinking !== false);
  assign("ai-prompt", "value", cfg.custom_prompt || "");
  populateAiPresetSelect(cfg.default_preset_id || "natural_cn");
  if ($("ai-key")) {
    $("ai-key").value = "";
    $("ai-key").disabled = false;
    $("ai-key").placeholder = cfg.api_key_set ? "已保存（留空保留原密钥）" : "输入 API Key；本地无鉴权服务可留空";
  }
  if ($("ai-clear-key")) $("ai-clear-key").checked = false;
  if ($("ai-clear-key-wrap")) $("ai-clear-key-wrap").style.display = cfg.api_key_set ? "flex" : "none";
  if ($("ai-migrate-btn")) $("ai-migrate-btn").hidden = !(isCustom && cfg.base_url && cfg.model);
  onAiProxyModeChange();
  onAiSourceChange();
  csSyncAll();
}
async function refreshAiSharedChannels() {
  try {
    const s = await api("/api/settings");
    AI_CHANNELS_STATE = s.ai_channels || AI_CHANNELS_STATE;
    populateAiChannelSelectors($("ai-channel-id")?.value || "");
    toast("已刷新共享模型渠道列表", "ok", 2200);
  } catch (e) { toast("刷新渠道失败：" + e.message, "err"); }
}
async function loadSettings() {
  globalThis.CreatorHubEngineSettings?.load();
  globalThis.CreatorHubDouyinCli?.load?.();
  globalThis.CreatorHubChannelsProtocol?.load?.();
  globalThis.CreatorHubDiagnostics?.load?.();
  if (typeof loadTranscriptSettings === "function") loadTranscriptSettings();
  refreshTransportMatrix();
  try {
    const s = await api("/api/settings");
    const assign = (id, property, value) => {
      if ($(id) && !globalThis.CreatorHubWorkbench?.isDirty?.(id)) $(id)[property] = value;
    };
    assign("dl-dir", "value", s.download_dir || "");
    assign("dl-quality", "value", s.video_quality || "highest");
    assign("dl-cover", "checked", s.download_cover !== false);
    applyAiSettingsData(s);
    csSyncAll();
  } catch (e) {}
}
async function saveAiSettings() {
  if (!validateAiSettings(false)) return;
  $("ai-msg").textContent = "保存中…";
  const ai_config = buildAiConfigDraft();
  await withBusy(evtBtn(), "保存中", async () => {
    try {
      const s = await api("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ai_config }),
      });
      applyAiSettingsData(s, { force: true });
      $("ai-msg").textContent = "已保存 ✓ " + (s.ai_config?.enabled ? "（已生效于自动评论规则）" : "（当前总开关未启用）");
      toast("AI 文案设置已保存", "ok");
      window.dispatchEvent(new Event("creatorhub:ai-config:updated"));
    } catch (e) {
      $("ai-msg").textContent = "保存失败：" + e.message;
      toast("保存失败：" + e.message, "err", 7000);
    }
  });
}
async function migrateAiToChannel() {
  const name = await uiPrompt({
    title: "转存为共享模型渠道",
    hint: "将把当前独立接口的地址、协议、密钥和模型保存为一个共享渠道（与 AI 助手互通），并自动切换为「复用共享渠道」模式。",
    value: "AI 文案渠道",
    placeholder: "输入渠道显示名称",
  });
  if (name === null) return;
  try {
    const res = await api("/api/settings/ai-migrate-to-channel", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ display_name: name.trim() || "AI 文案渠道" }),
    });
    applyAiSettingsData({ ai_config: res.ai_config, ai_channels: res.ai_channels }, { force: true });
    toast("已转存为共享渠道并自动切换 ✓", "ok", 5000);
    window.dispatchEvent(new Event("creatorhub:ai-config:updated"));
  } catch (e) {
    toast("转存失败：" + e.message, "err", 7000);
  }
}
async function testAi() {
  const btn = evtBtn();
  if (!validateAiSettings(true)) return;
  if ($("ai-test-drawer")) $("ai-test-drawer").open = true;
  $("ai-msg").textContent = "实景测试生成中…";
  const out = $("ai-test-output");
  if (out) { out.hidden = false; out.removeAttribute("data-tone"); out.textContent = "正在调用模型生成样例文案…"; }
  const payload = {
    ai_config: buildAiConfigDraft(),
    preset_id: $("ai-default-preset")?.value || "natural_cn",
    sample_platform: $("ai-test-platform")?.value || "douyin",
    sample_mode: $("ai-test-mode")?.value || "auto_reply",
    sample_work_desc: $("ai-test-work")?.value || "",
    sample_source_text: $("ai-test-source")?.value || "",
  };
  await withBusy(btn, "测试中", async () => {
    try {
      const r = await api("/api/settings/ai-test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (r.ok) {
        const meta = [r.source_label, r.model, r.preset_name, r.elapsed_ms ? `${r.elapsed_ms}ms` : ""].filter(Boolean).join(" · ");
        $("ai-msg").textContent = `测试成功 ✓（${r.elapsed_ms || 0}ms）`;
        if (out) {
          out.dataset.tone = "ok";
          out.innerHTML = `<div class="mut" style="font-size:11.5px;margin-bottom:4px">${esc(meta)}</div><b>${esc(r.sample || "")}</b>`;
        }
        toast("AI 实景生成正常 ✓", "ok", 5000);
      } else {
        $("ai-msg").textContent = "生成失败：" + (r.error || "");
        if (out) { out.dataset.tone = "err"; out.textContent = "测试失败：" + (r.error || ""); }
        toast("AI 测试失败：" + (r.error || ""), "err", 8000);
      }
    } catch (e) {
      $("ai-msg").textContent = "失败：" + e.message;
      if (out) { out.dataset.tone = "err"; out.textContent = "测试失败：" + e.message; }
      toast("测试失败：" + e.message, "err", 8000);
    }
  });
}
async function manageAiPresets() {
  let working = (AI_CUSTOM_PRESETS || []).map(x => ({ ...x }));
  const builtins = (AI_ALL_PRESETS || []).filter(p => p.builtin);
  let editingIndex = -1;

  const renderModalBody = () => {
    const body = $("ui-body");
    if (!body) return;
    body.innerHTML = `
      <div class="stack" style="gap:12px">
        <div class="ac-section-box">
          <div class="ac-section-title"><span>${editingIndex >= 0 ? "编辑自定义人设" : "新建自定义人设"}</span></div>
          <div class="form-grid">
            <div class="form-field"><label for="ap-name">人设名称</label><input id="ap-name" maxlength="60" placeholder="例如：美妆博主闺蜜口吻 / 跨境独立站客服"></div>
            <div class="form-field"><label for="ap-lang">语种</label><select id="ap-lang"><option value="auto">自动匹配</option><option value="zh">中文</option><option value="en">英文</option></select></div>
            <div class="form-field"><label for="ap-chars">建议字数上限</label><input id="ap-chars" type="number" min="15" max="300" value="60"></div>
            <div class="form-field"><label for="ap-desc">简短说明</label><input id="ap-desc" maxlength="200" placeholder="说明适用场景（可选）"></div>
          </div>
          <div class="form-field"><label for="ap-style">风格与人设要求</label><textarea id="ap-style" rows="3" maxlength="2000" placeholder="描述语气、口吻、禁忌词与互动策略…"></textarea></div>
          <div style="display:flex;gap:8px;justify-content:flex-end">
            ${editingIndex >= 0 ? `<button type="button" class="ghost sm" id="ap-cancel-edit">取消编辑</button>` : ""}
            <button type="button" class="sm" id="ap-add-btn">${editingIndex >= 0 ? "更新此人设" : "添加到自定义人设"}</button>
          </div>
        </div>
        <div class="ac-section-box">
          <div class="ac-section-title"><span>已保存的自定义人设（${working.length} / 20）</span></div>
          ${working.length ? `<ul class="ai-preset-list">${working.map((p, idx) => `
            <li class="ai-preset-item">
              <div style="min-width:0;flex:1"><b>${esc(p.name)}</b> <span class="mut" style="font-size:11px">≤${p.max_chars}字 · ${p.language_mode}</span><p>${esc(p.style_prompt || p.description || "")}</p></div>
              <div style="display:flex;gap:6px;flex:0 0 auto">
                <button type="button" class="ghost sm" data-ap-edit="${idx}">编辑</button>
                <button type="button" class="ghost sm danger" data-ap-del="${idx}">删除</button>
              </div>
            </li>`).join("")}</ul>` : `<div class="mut" style="font-size:12px">还没有自定义人设；内置的 ${builtins.length} 套常用预设可直接使用。</div>`}
        </div>
      </div>`;
    if (editingIndex >= 0 && working[editingIndex]) {
      const cur = working[editingIndex];
      $("ap-name").value = cur.name || "";
      $("ap-lang").value = cur.language_mode || "auto";
      $("ap-chars").value = String(cur.max_chars || 60);
      $("ap-desc").value = cur.description || "";
      $("ap-style").value = cur.style_prompt || "";
    }
    enhanceSelect($("ap-lang"));
    if ($("ap-cancel-edit")) $("ap-cancel-edit").onclick = () => { editingIndex = -1; renderModalBody(); };
    $("ap-add-btn").onclick = () => {
      const name = ($("ap-name").value || "").trim();
      const style = ($("ap-style").value || "").trim();
      if (!name) { toast("请填写人设名称", "err"); $("ap-name").focus(); return; }
      if (!style) { toast("请填写风格与人设要求", "err"); $("ap-style").focus(); return; }
      const item = {
        id: editingIndex >= 0 ? working[editingIndex].id : `custom_${Date.now().toString(36)}`,
        name: name.slice(0, 60),
        description: ($("ap-desc").value || "").trim().slice(0, 200),
        style_prompt: style.slice(0, 2000),
        max_chars: Math.max(15, Math.min(300, Number($("ap-chars").value) || 60)),
        temperature: 0.85,
        language_mode: $("ap-lang").value || "auto",
        builtin: false,
      };
      if (editingIndex >= 0) { working[editingIndex] = item; editingIndex = -1; }
      else {
        if (working.length >= 20) { toast("最多创建 20 个自定义人设", "err"); return; }
        working.push(item);
      }
      renderModalBody();
    };
    body.querySelectorAll("[data-ap-edit]").forEach(btn => {
      btn.onclick = () => { editingIndex = Number(btn.dataset.apEdit); renderModalBody(); };
    });
    body.querySelectorAll("[data-ap-del]").forEach(btn => {
      btn.onclick = () => {
        const idx = Number(btn.dataset.apDel);
        working.splice(idx, 1);
        if (editingIndex === idx) editingIndex = -1;
        renderModalBody();
      };
    });
  };

  const saved = await new Promise(resolve => {
    _uiResolve = resolve; _uiCancelVal = null;
    _uiGetVal = () => working;
    renderModalBody();
    _uiOpen("管理自定义文案人设", "保存后会立即同步到 AI 文案设置与所有自动评论规则的人设下拉列表。", {
      okText: "保存人设列表",
      wide: true,
      icon: "i-sparkles",
      submit: async list => {
        AI_CUSTOM_PRESETS = list;
        const draft = buildAiConfigDraft();
        draft.custom_presets = list;
        const s = await api("/api/settings", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ai_config: draft }),
        });
        applyAiSettingsData(s, { force: true });
      },
    });
  });
  if (saved) {
    toast("自定义人设已保存 ✓", "ok");
    window.dispatchEvent(new Event("creatorhub:ai-config:updated"));
  }
}
window.addEventListener("creatorhub:ai-channels:updated", () => {
  api("/api/settings").then(s => {
    AI_CHANNELS_STATE = s.ai_channels || AI_CHANNELS_STATE;
    populateAiChannelSelectors($("ai-channel-id")?.value || "");
  }).catch(() => {});
});
async function saveSettings() {
  $("dl-msg").textContent = "保存中…";
  await withBusy(evtBtn(), "保存中", async () => {
  try {
    const s = await api("/api/settings", {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        download_dir: $("dl-dir").value.trim(),
        video_quality: $("dl-quality").value,
        download_cover: $("dl-cover") ? Boolean($("dl-cover").checked) : true,
      }),
    });
    $("dl-dir").value = s.download_dir || "";
    $("dl-quality").value = s.video_quality || "highest";
    if ($("dl-cover")) $("dl-cover").checked = s.download_cover !== false;
    csSyncAll();
    $("dl-msg").textContent = "已保存 ✓ 新作品将按此设置下载";
    toast("下载设置已保存", "ok");
  } catch (e) { $("dl-msg").textContent = "失败: " + e.message; toast("保存失败:" + e.message, "err"); }
  });
}

// 10-channels-bridge.js — 微信视频号本地通道引导、系统代理与证书安装及桌面微信控制。
// ─── 视频号本机微信通道可视化配置 ───
function openChannelsProtocolSettings() {
  switchTab("settings");
  globalThis.CreatorHubWorkbench?.showSection?.("settings", "channels");
  globalThis.CreatorHubChannelsProtocol?.load?.();
}

const CreatorHubChannelsProtocol = (() => {
  const dirtyIds = [
    "ch-proto-read-mode",
    "ch-proto-mode",
    "ch-proto-proxy-port",
    "ch-proto-endpoint",
    "ch-proto-endpoint-file",
  ];
  const _STRIP_QUERY_KEYS = new Set([
    "exportkey", "pass_ticket", "wx_header", "uin", "key",
    "ascene", "devicetype", "version", "nettype", "abtest_cookie", "lang", "fontgear",
  ]);
  let lastStatus = null;
  let pollTimer = null;
  let pollInFlight = false;
  let prevReadyPages = 0;

  function cleanFinderUrl(rawUrl) {
    const text = String(rawUrl || "").trim();
    const qIdx = text.indexOf("?");
    if (qIdx === -1) return text.split("#")[0];
    const base = text.slice(0, qIdx);
    const queryRaw = text.slice(qIdx + 1).split("#")[0];
    const kept = queryRaw.split("&").filter(part => {
      if (!part) return false;
      const eq = part.indexOf("=");
      const k = (eq === -1 ? part : part.slice(0, eq)).trim().toLowerCase();
      return k && !_STRIP_QUERY_KEYS.has(k);
    });
    return kept.length ? `${base}?${kept.join("&")}` : base;
  }

  function stopAutoPoll() {
    if (pollTimer !== null && typeof clearTimeout === "function") {
      clearTimeout(pollTimer);
    }
    pollTimer = null;
  }

  function isCardVisibleForPoll() {
    if (typeof document === "undefined" || document.visibilityState === "hidden") return false;
    const card = $("channels-protocol-card");
    if (!card || card.hidden) return false;
    if (typeof card.closest === "function" && card.closest("[hidden]")) return false;
    return true;
  }

  async function pollOnce() {
    pollTimer = null;
    if (pollInFlight) return;
    if (!isCardVisibleForPoll()) {
      if (lastStatus?.proxy?.running && Number(lastStatus?.proxy?.ready_pages || 0) === 0 && typeof setTimeout === "function" && typeof document !== "undefined") {
        pollTimer = setTimeout(pollOnce, 3000);
      }
      return;
    }
    pollInFlight = true;
    try {
      const data = await api("/api/channels/protocol/status");
      const wasWaiting = prevReadyPages === 0;
      const nowReady = Number(data?.proxy?.ready_pages || 0);
      applyConfigToForm(data, false);
      renderStatus(data);
      if (wasWaiting && nowReady > 0) {
        setMsg("已自动检测到微信桥接页面接入 ✓ 现在可直接使用搜索、主页采集、二级评论与视频解密", "success");
        toast("微信视频号通道已自动连通 ✓", "ok");
        globalThis.CreatorHubTransportMatrix?.load?.();
      }
    } catch {
      // Ignore transient network hiccups during background poll
    } finally {
      pollInFlight = false;
    }
  }

  function syncAutoPoll(proxy) {
    const running = !!proxy?.running;
    const readyPages = Number(proxy?.ready_pages || 0);
    prevReadyPages = readyPages;
    if (!running || readyPages > 0) {
      stopAutoPoll();
      return;
    }
    if (pollTimer === null && typeof setTimeout === "function" && typeof document !== "undefined") {
      pollTimer = setTimeout(pollOnce, 1800);
    }
  }

  function setMsg(text, state = "") {
    const el = $("ch-proto-msg");
    if (!el) return;
    el.textContent = text;
    el.dataset.state = state;
  }

  function clearDirtyFlags() {
    for (const id of dirtyIds) {
      const el = $(id);
      if (el) el.dataset.wbEdited = "false";
    }
  }

  function onModeChange() {
    const mode = $("ch-proto-mode")?.value || "none";
    const proxyWrap = $("ch-proto-proxy-wrap");
    const epWrap = $("ch-proto-endpoint-wrap");
    const fileWrap = $("ch-proto-file-wrap");
    if (proxyWrap) proxyWrap.hidden = mode !== "proxy";
    if (epWrap) epWrap.hidden = mode !== "endpoint";
    if (fileWrap) fileWrap.hidden = mode !== "endpoint_file";
    const proxyPanel = $("channels-proxy-panel");
    const bridgePanel = $("channels-bridge-panel");
    const advDetails = $("channels-advanced-details");
    if (mode === "proxy" && proxyPanel) proxyPanel.open = true;
    if (mode === "endpoint_file" && bridgePanel) bridgePanel.open = true;
    if ((mode === "endpoint" || mode === "endpoint_file") && advDetails) advDetails.open = true;
  }

  function renderCapabilities(caps, readMode) {
    const box = $("ch-proto-caps");
    if (!box) return;
    const c = caps || {};
    const items = [
      ["account_works", "本账号作品同步"],
      ["keyword_search", "关键词搜索"],
      ["creator_works", "任意创作者主页"],
      ["full_comment_threads", "全量二级评论"],
      ["encrypted_video_decode", "WxIsaac64 视频解密"],
      ["share_preview", "公开分享预览"],
    ];
    box.innerHTML = items.map(([key, label]) => {
      const ok = !!c[key];
      const cls = ok ? "done" : "skipped";
      const suffix = !ok && readMode === "browser" && ["keyword_search", "creator_works", "full_comment_threads"].includes(key)
        ? " · 浏览器模式禁用"
        : "";
      return `<span class="pill ${cls} bare">${esc(label)}${esc(suffix)}</span>`;
    }).join("");
  }

  function renderProbeBox(probe) {
    const box = $("ch-proto-probe-box");
    if (!box) return;
    if (!probe) {
      box.hidden = true;
      box.innerHTML = "";
      box.dataset.state = "";
      return;
    }
    box.hidden = false;
    if (probe.ok && probe.ready) {
      box.dataset.state = "ready";
      if (probe.transport === "channels-local-proxy") {
        const rawCaps = probe.capabilities;
        const capList = Array.isArray(rawCaps)
          ? rawCaps.map(x => String(x || "").trim()).filter(Boolean)
          : Object.entries(rawCaps || {}).filter(([, v]) => !!v).map(([k]) => k);
        const cleanProbeUrl = cleanFinderUrl(probe.url || "https://channels.weixin.qq.com/web/pages/");
        box.innerHTML = `<b>握手成功 · 内置微信视频号代理已就绪</b>`
          + `<div>页面：<code>${esc(cleanProbeUrl)}</code>`
          + (probe.title ? ` · 标题：<b>${esc(probe.title)}</b>` : "")
          + ` · 已连接页面数：<b>${Number(probe.connected_pages || 1)}</b></div>`
          + (capList.length ? `<div>已挂载服务：<code>${esc(capList.join(" / "))}</code></div>` : "");
        return;
      }
      const env = probe.environment || {};
      const methods = Array.isArray(probe.service?.capabilities) ? probe.service.capabilities : [];
      box.innerHTML = `<b>握手成功 · 微信原生视频号页面就绪</b>`
        + `<div>页面：<code>${esc((env.host || "channels.weixin.qq.com") + (env.path || ""))}</code>`
        + ` · WeixinJSBridge：<b>${env.nativeBridge ? "可用" : "缺失"}</b>`
        + ` · 微信 UA：<b>${env.wechatUA ? "匹配" : "不匹配"}</b></div>`
        + (methods.length ? `<div>已挂载服务：<code>${esc(methods.join(" / "))}</code></div>` : "");
    } else {
      box.dataset.state = "error";
      box.innerHTML = `<b>通道未就绪</b><div>${esc(probe.error || "无法连接本地微信 Finder 通道")}</div>`;
    }
  }

  function renderProcesses(procs) {
    const box = $("ch-bridge-procs");
    if (!box) return;
    const list = Array.isArray(procs) ? procs : [];
    if (!list.length) {
      box.innerHTML = '<span class="field-help" style="margin:0">当前未检测到运行中的桌面微信（Weixin.exe / WeChat.exe / WeChatAppEx.exe）进程。</span>';
      return;
    }
    const preview = list.slice(0, 12).map(p =>
      `<span class="pill bare">${esc(p.name)} · PID ${Number(p.pid)}</span>`
    ).join("");
    const extra = list.length > 12 ? `<span class="field-help" style="margin:0">等共 ${list.length} 个微信相关进程</span>` : "";
    box.innerHTML = preview + extra;
  }

  function renderProxy(proxy) {
    if (!proxy) return;
    const badge = $("ch-proxy-badge");
    const statusText = $("ch-proxy-status-text");
    const startBtn = $("ch-proxy-start-btn");
    const stopBtn = $("ch-proxy-stop-btn");
    const caBadge = $("ch-proxy-ca-badge");
    const caText = $("ch-proxy-ca-text");
    const caInstallBtn = $("ch-proxy-ca-install-btn");
    const caUninstallBtn = $("ch-proxy-ca-uninstall-btn");
    const pagesBox = $("ch-proxy-pages");

    const running = !!proxy.running;
    const readyPages = Number(proxy.ready_pages || 0);
    const connectedPages = Number(proxy.connected_pages || 0);
    const ca = proxy.ca || {};
    const caTrusted = !!ca.trusted;

    if (badge) {
      if (!running) {
        badge.className = "pill skipped";
        badge.textContent = "未启动";
      } else if (readyPages > 0) {
        badge.className = "pill done";
        badge.textContent = "运行中 · 页面就绪";
      } else if (connectedPages > 0) {
        badge.className = "pill pending";
        badge.textContent = "运行中 · 加载中";
      } else {
        badge.className = "pill pending";
        badge.textContent = "运行中 · 待开微信";
      }
    }
    if (statusText) {
      if (running) {
        const sysProxy = proxy.system_proxy || {};
        const sysLabel = proxy.system_proxy_managed && sysProxy.proxy_enable
          ? `WinINet 系统代理已指向 ${sysProxy.proxy_server || ("127.0.0.1:" + (proxy.proxy_port || 2023))}`
          : "系统代理未托管（手动模式）";
        const upProxy = proxy.upstream_proxy || {};
        const upLabel = upProxy.enabled && upProxy.server
          ? ` · 链式上游 ${upProxy.server}`
          : "";
        const connLabel = readyPages > 0
          ? `已就绪 ${readyPages} 个视频号页面`
          : (connectedPages > 0 ? `已接入 ${connectedPages} 页，等待模块加载` : "请在微信内打开桥接链接或视频号网页");
        statusText.textContent = `监听 127.0.0.1:${proxy.proxy_port || 2023} · ${sysLabel}${upLabel} · ${connLabel} · 已转发 ${Number(proxy.commands_forwarded || 0)} 条请求`;
      } else if (proxy.system_proxy?.low_integrity) {
        statusText.textContent = "检测到后端处于 Windows 低完整性级别（Low IL），无法自动改写系统代理；建议用外部 Python 启动 uvicorn，或取消勾选下方开关后手动将系统代理指向 127.0.0.1:" + (proxy.proxy_port || 2023) + "。";
      } else {
        statusText.textContent = "仅拦截 channels.weixin.qq.com，其余网站流量原样加密直通（自动链式复用原本地代理），停止或退出软件时自动恢复系统代理。";
      }
    }
    if (startBtn) {
      startBtn.disabled = running;
      if (!running) {
        startBtn.innerHTML = '<svg aria-hidden="true"><use href="#i-play"/></svg>一键连接本机微信';
      } else if (readyPages > 0) {
        startBtn.innerHTML = '<svg aria-hidden="true"><use href="#i-check"/></svg>已连通（重启自动恢复）';
      } else {
        startBtn.innerHTML = '<svg aria-hidden="true"><use href="#i-refresh"/></svg>正在自动等待微信接入…';
      }
    }
    if (stopBtn) {
      stopBtn.disabled = !running;
      stopBtn.hidden = !running;
    }

    if (caBadge) {
      if (caTrusted) {
        caBadge.className = "pill done";
        caBadge.textContent = "根证书已受信任";
      } else if (ca.exists) {
        caBadge.className = "pill pending";
        caBadge.textContent = "证书已生成 · 未信任";
      } else {
        caBadge.className = "pill skipped";
        caBadge.textContent = "根证书未安装";
      }
    }
    if (caText) {
      if (caTrusted) {
        caText.textContent = `已安装到 ${ca.store || "CurrentUser\\Root"}（指纹 ${String(ca.thumbprint || "").slice(0, 12)}…）。`;
      } else {
        caText.textContent = "点击上方「一键连接本机微信」会自动安装本机根证书；安装时请在 Windows 安全弹窗点击「是」。";
      }
    }
    if (caInstallBtn) caInstallBtn.disabled = caTrusted;
    if (caUninstallBtn) caUninstallBtn.disabled = !caTrusted;

    if (pagesBox) {
      const pages = Array.isArray(proxy.pages) ? proxy.pages : [];
      const bridgeUrl = String(proxy.bridge_entry_url || "https://channels.weixin.qq.com/platform/bridge");
      if (!running && !pages.length) {
        pagesBox.hidden = true;
        pagesBox.innerHTML = "";
      } else if (!pages.length) {
        pagesBox.hidden = false;
        if (!caTrusted && proxy.system_proxy_managed) {
          pagesBox.innerHTML = `<div class="channels-proxy-page-row" data-guide="waiting"><div class="channels-proxy-page-copy"><span class="field-help" style="margin:0"><b>需要信任本机证书</b>：点击右侧按钮并在系统弹窗点击「是」，即可让微信信任本地视频号桥接。</span></div><div class="channels-proxy-page-meta"><button type="button" class="sm" onclick="CreatorHubChannelsProtocol.installProxyCert()"><svg aria-hidden="true"><use href="#i-shield"/></svg>安装根证书</button></div></div>`;
        } else if (proxy.wechat_needs_restart) {
          const tipHtml = `<b>开启前微信已在运行 · 按顺序点右侧两步即可</b>：先点「<b>① 一键重开微信</b>」让微信加载新代理，登录后点「<b>② 复制桥接链接并打开微信</b>」发到「文件传输助手」点开一次（点开即自动变绿，以后重启自动恢复）。`;
          pagesBox.innerHTML = `<div class="channels-proxy-page-row" data-guide="waiting"><div class="channels-proxy-page-copy"><span class="field-help" style="margin:0">${tipHtml}</span></div><div class="channels-proxy-page-meta"><button type="button" class="ghost sm" onclick="CreatorHubChannelsProtocol.restartWechat()">① 一键重开微信</button><button type="button" class="sm" onclick="CreatorHubChannelsProtocol.copyAndOpenWechat(${jsArg(bridgeUrl)})"><svg aria-hidden="true"><use href="#i-copy"/></svg>② 复制桥接链接并打开微信</button></div></div>`;
        } else {
          const tipHtml = proxy.liteapp_detected
            ? `<b>已检测到微信 4.2+ LiteApp 流量 · 最后一步</b>：点击右侧按钮自动复制 <code>${esc(bridgeUrl)}</code> 并唤起微信，粘贴到「文件传输助手」发送并点开一次即可（点开后本页自动变绿，保持窗口最小化即可）。`
            : `<b>最后一步：在电脑微信点开一次桥接链接</b>：点击右侧按钮自动复制 <code>${esc(bridgeUrl)}</code> 并唤起微信，粘贴到「文件传输助手」发送并点开一次即可（点开后本页自动变绿；保留该链接下次点一下即可连）。`;
          const restartBtn = proxy.wechat_running
            ? `<button type="button" class="ghost sm" onclick="CreatorHubChannelsProtocol.restartWechat()">重开微信</button>`
            : "";
          pagesBox.innerHTML = `<div class="channels-proxy-page-row" data-guide="waiting"><div class="channels-proxy-page-copy"><span class="field-help" style="margin:0">${tipHtml}</span></div><div class="channels-proxy-page-meta"><button type="button" class="sm" onclick="CreatorHubChannelsProtocol.copyAndOpenWechat(${jsArg(bridgeUrl)})"><svg aria-hidden="true"><use href="#i-copy"/></svg>复制桥接链接并打开微信</button>${restartBtn}<button type="button" class="ghost sm" onclick="CreatorHubChannelsProtocol.copyPageUrl(${jsArg(bridgeUrl)})">仅复制链接</button></div></div>`;
        }
      } else {
        pagesBox.hidden = false;
        pagesBox.innerHTML = pages.map(p => {
          const cleanUrl = cleanFinderUrl(p.url);
          const pill = p.ready
            ? '<span class="pill done bare">协议就绪 · 自动重连</span>'
            : `<span class="pill pending bare">${esc(p.reason || "等待加载")}</span>`;
          const copyBtn = cleanUrl
            ? `<button type="button" class="ghost sm" onclick="CreatorHubChannelsProtocol.copyPageUrl(${jsArg(cleanUrl)})">复制链接</button>`
            : "";
          return `<div class="channels-proxy-page-row" data-guide="${p.ready ? "ready" : "waiting"}"><div class="channels-proxy-page-copy"><b>${esc(p.title || "微信视频号页面")}</b> <code>${esc(cleanUrl)}</code></div><div class="channels-proxy-page-meta">${copyBtn}${pill}</div></div>`;
        }).join("");
      }
    }
  }

  function renderBridge(bridge) {
    if (!bridge) return;
    const badge = $("ch-bridge-badge");
    const statusText = $("ch-bridge-status-text");
    const startBtn = $("ch-bridge-start-btn");
    const stopBtn = $("ch-bridge-stop-btn");
    const running = !!bridge.running;
    if (badge) {
      badge.className = `pill ${running ? "done" : "skipped"}`;
      badge.textContent = running ? "运行中" : "未启动";
    }
    if (statusText) {
      if (running) {
        const nativeState = bridge.native_connected ? "微信已接入" : "等待微信接入";
        statusText.textContent = `监听 127.0.0.1:${bridge.debug_listening_port || "-"} → CDP :${bridge.cdp_listening_port || "-"} · ${nativeState} · 已转发 ${Number(bridge.commands_forwarded || 0)} 条命令 / ${Number(bridge.results_forwarded || 0)} 条结果`;
      } else {
        statusText.textContent = "仅在需要由 CreatorHub 托管本机 127.0.0.1 WMPF 转发桥时启动。";
      }
    }
    if (startBtn) startBtn.disabled = running;
    if (stopBtn) stopBtn.disabled = !running;
    if (Array.isArray(bridge.wechat_processes)) renderProcesses(bridge.wechat_processes);
  }

  function renderStatus(data, probeOverride = null) {
    if (!data) return;
    lastStatus = data;
    const cfgState = data.config || {};
    const epInfo = cfgState.endpoint_file_info;
    const proxyState = data.proxy || {};
    const badge = $("ch-proto-badge");
    const summaryText = $("ch-proto-summary-text");
    const probe = probeOverride || data.probe || null;

    if (badge && summaryText) {
      const proxyReady = cfgState.connection_mode === "proxy" && proxyState.running && Number(proxyState.ready_pages || 0) > 0;
      if ((probe && probe.ok && probe.ready) || proxyReady) {
        badge.className = "pill done";
        badge.textContent = "已连通微信视频号";
        summaryText.textContent = "本机桌面微信通道运行正常，可执行搜索、创作者主页采集、全量二级评论与视频解密（下次打开软件自动恢复）。";
      } else if (probe && !probe.ok) {
        badge.className = "pill failed";
        badge.textContent = "连接未就绪";
        summaryText.textContent = probe.error || "本地微信 Finder 通道暂不可达";
      } else if (data.configured) {
        if (cfgState.connection_mode === "proxy") {
          if (proxyState.running) {
            badge.className = "pill pending";
            badge.textContent = "等待微信点开链接";
            summaryText.textContent = "本地代理已就绪并正在实时监听，请在电脑微信「文件传输助手」点开桥接链接（点开后自动变绿，无需手动检测）。";
          } else {
            badge.className = "pill pending";
            badge.textContent = "已保存 · 未启动";
            summaryText.textContent = "点击下方「一键连接本机微信」即可立即开启通道。";
          }
        } else if (cfgState.connection_mode === "endpoint_file" && epInfo && !epInfo.exists) {
          badge.className = "pill pending";
          badge.textContent = "口令文件未就绪";
          summaryText.textContent = "已配置口令文件路径，但文件尚不存在；请先启动对应 WMPF 桥接。";
        } else if (cfgState.connection_mode === "endpoint_file" && epInfo && !epInfo.valid) {
          badge.className = "pill failed";
          badge.textContent = "口令文件无效";
          summaryText.textContent = epInfo.error || "口令文件未通过回环校验";
        } else {
          badge.className = "pill pending";
          badge.textContent = "已配置 · 待测试";
          summaryText.textContent = cfgState.connection_mode === "endpoint_file"
            ? "已绑定 WMPF 控制口令文件；点击「测试通道连接」校验桌面微信页面。"
            : `已配置端点 ${cfgState.cdp_endpoint}；点击「测试通道连接」校验桌面微信页面。`;
        }
      } else {
        badge.className = "pill skipped";
        badge.textContent = "未配置";
        summaryText.textContent = "点击下方「一键连接本机微信」，一键完成证书检查、本地代理与开机恢复（仅本账号同步与发布可直接使用创作者助手）。";
      }
    }

    const fileHelp = $("ch-proto-file-help");
    if (fileHelp) {
      if (epInfo && epInfo.path) {
        fileHelp.textContent = epInfo.exists
          ? (epInfo.valid ? `口令文件有效（server PID ${epInfo.server_pid || "未知"}${epInfo.server_running === false ? "，进程已退出" : ""}）。` : `口令文件异常：${epInfo.error}`)
          : "当前路径尚未生成口令文件；可先启动下方 WMPF 托管桥接。";
      } else {
        fileHelp.innerHTML = "指向 <code>wmpf_cdp.LoopbackBridge</code> 生成的 JSON 描述文件；若使用下方托管桥接会自动填入。";
      }
    }

    renderCapabilities(data.capabilities, data.read_mode || cfgState.read_mode);
    renderProbeBox(probe);
    renderProxy(data.proxy);
    renderBridge(data.bridge);
    syncAutoPoll(data.proxy);
  }

  function applyConfigToForm(data, force = false) {
    const cfgState = data?.config || {};
    const assign = (id, val) => {
      const el = $(id);
      if (!el) return;
      if (force || !globalThis.CreatorHubWorkbench?.isDirty?.(id)) el.value = val;
    };
    assign("ch-proto-read-mode", cfgState.read_mode || data?.read_mode || "auto");
    assign("ch-proto-mode", cfgState.connection_mode || "none");
    assign("ch-proto-proxy-port", String(cfgState.proxy_port || data?.proxy?.proxy_port || 2023));
    assign("ch-proto-endpoint", cfgState.cdp_endpoint || "");
    assign("ch-proto-endpoint-file", cfgState.cdp_endpoint_file || "");
    const sysCheck = $("ch-proxy-manage-sysproxy");
    if (sysCheck && force && typeof cfgState.proxy_manage_sysproxy === "boolean") {
      sysCheck.checked = cfgState.proxy_manage_sysproxy;
    }
    if (force) {
      clearDirtyFlags();
    }
    onModeChange();
    csSyncAll();
  }

  async function load(force = false) {
    if (!$("channels-protocol-card")) return null;
    try {
      const data = await api("/api/channels/protocol/status");
      applyConfigToForm(data, force);
      renderStatus(data);
      return data;
    } catch (e) {
      setMsg("读取通道状态失败：" + e.message, "error");
      return null;
    }
  }

  function fillEndpoint(url) {
    if ($("ch-proto-mode")) $("ch-proto-mode").value = "endpoint";
    if ($("ch-proto-endpoint")) $("ch-proto-endpoint").value = url;
    onModeChange();
    csSyncAll();
    setMsg(`已填入端点 ${url}，点击「测试通道连接」或「保存通道配置」`, "warning");
  }

  async function discover() {
    const btn = $("ch-proto-scan-btn");
    const box = $("ch-proto-discovered");
    await withBusy(btn, "扫描中", async () => {
      try {
        const res = await api("/api/channels/protocol/discover");
        renderProcesses(res.wechat_processes);
        renderBridge(res.bridge);
        const list = Array.isArray(res.endpoints) ? res.endpoints : [];
        if (box) {
          box.hidden = false;
          if (!list.length) {
            box.innerHTML = '<div class="field-help" style="margin:0">未扫描到本机回环 CDP HTTP 端口（已检查 9222/9223/9229/9333）。标准零售版桌面微信默认不开放 CDP 端口，建议直接使用「内置本机微信代理桥接」。</div>';
          } else {
            box.innerHTML = list.map(item => {
              const targets = Array.isArray(item.finder_targets) ? item.finder_targets : [];
              const tag = item.has_finder_page
                ? `<span class="pill done bare">发现 ${targets.length} 个视频号页</span>`
                : `<span class="pill skipped bare">${Number(item.total_pages || 0)} 个非视频号页</span>`;
              const detail = targets.length
                ? targets.map(t => `${t.title || "视频号"} (${t.path})`).join("、")
                : "当前端口暂无 channels.weixin.qq.com/web/pages/* 页面";
              return `<div class="channels-proto-port">
                <div class="channels-proto-port-copy"><div><code>${esc(item.endpoint)}</code> ${tag}</div><div class="field-help" style="margin:2px 0 0">${esc(detail)}</div></div>
                <button type="button" class="ghost sm" onclick="CreatorHubChannelsProtocol.fillEndpoint(${jsArg(item.endpoint)})">选用此端点</button>
              </div>`;
            }).join("");
          }
        }
        setMsg(list.some(x => x.has_finder_page) ? "已发现本机微信视频号 CDP 端口" : "端口扫描完成", list.some(x => x.has_finder_page) ? "success" : "");
      } catch (e) {
        setMsg("端口扫描失败：" + e.message, "error");
      }
    });
  }

  async function probe(explicitMode = null) {
    const useProxyDirect = explicitMode === "proxy";
    const btn = useProxyDirect
      ? ($("ch-proxy-probe-btn") || $("ch-proto-probe-btn"))
      : $("ch-proto-probe-btn");
    const mode = useProxyDirect ? "proxy" : ($("ch-proto-mode")?.value || "none");
    const endpoint = $("ch-proto-endpoint")?.value.trim() || "";
    const endpointFile = $("ch-proto-endpoint-file")?.value.trim() || "";
    setMsg("正在握手探测本机微信 Finder 页面…");
    await withBusy(btn, "探测中", async () => {
      try {
        const res = await api("/api/channels/protocol/probe", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            connection_mode: mode,
            cdp_endpoint: useProxyDirect ? "" : endpoint,
            cdp_endpoint_file: useProxyDirect ? "" : endpointFile,
          }),
        });
        const probeObj = res.probe || { ok: !!res.ok, ready: !!res.ready, error: res.error || "" };
        if (lastStatus) {
          if (res.proxy) lastStatus = { ...lastStatus, proxy: res.proxy };
          renderStatus(lastStatus, probeObj);
        } else {
          if (res.proxy) renderProxy(res.proxy);
          renderProbeBox(probeObj);
        }
        if (probeObj.ok && probeObj.ready) {
          setMsg("通道握手成功 ✓ 已命中微信原生视频号页面", "success");
          toast("微信视频号通道连通正常 ✓", "ok");
        } else {
          setMsg(probeObj.error || "通道未就绪", "error");
          toast(probeObj.error || "通道未就绪", "err", 6000);
        }
      } catch (e) {
        setMsg("探测失败：" + e.message, "error");
        toast("探测失败：" + e.message, "err", 6000);
      }
    });
  }

  async function save() {
    const btn = $("ch-proto-save-btn");
    const mode = $("ch-proto-mode")?.value || "none";
    const readMode = $("ch-proto-read-mode")?.value || "auto";
    const proxyPort = Number($("ch-proto-proxy-port")?.value || 2023);
    const endpoint = $("ch-proto-endpoint")?.value.trim() || "";
    const endpointFile = $("ch-proto-endpoint-file")?.value.trim() || "";

    if (mode === "proxy" && (!Number.isInteger(proxyPort) || proxyPort < 1024 || proxyPort > 65535)) {
      setMsg("内置代理端口必须是 1024-65535 之间的整数", "error");
      $("ch-proto-proxy-port")?.focus();
      return;
    }
    if (mode === "endpoint" && !endpoint) {
      setMsg("直连模式下请先填写本机回环 CDP 端点地址", "error");
      $("ch-proto-endpoint")?.focus();
      return;
    }
    if (mode === "endpoint_file" && !endpointFile) {
      setMsg("口令文件模式下请填写 WMPF 控制口令文件路径", "error");
      $("ch-proto-endpoint-file")?.focus();
      return;
    }

    setMsg("正在保存…");
    await withBusy(btn, "保存中", async () => {
      try {
        const payload = {
          channels_read_mode: readMode,
          connection_mode: mode,
          channels_cdp_endpoint: mode === "endpoint" ? endpoint : "",
          channels_cdp_endpoint_file: mode === "endpoint_file" ? endpointFile : "",
        };
        if (mode === "proxy" || Number.isInteger(proxyPort)) {
          payload.channels_proxy_port = proxyPort;
        }
        const data = await api("/api/channels/protocol/config", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        applyConfigToForm(data, true);
        renderStatus(data);
        setMsg("已保存 ✓ 后续视频号采集、监控与分享下载将按此配置执行", "success");
        toast("视频号微信通道配置已保存", "ok");
        globalThis.CreatorHubEngineSettings?.load?.();
        globalThis.CreatorHubTransportMatrix?.load?.();
      } catch (e) {
        setMsg("保存失败：" + e.message, "error");
        toast("保存失败：" + e.message, "err", 6000);
      }
    });
    if (lastStatus?.proxy) renderProxy(lastStatus.proxy);
    if (lastStatus?.bridge) renderBridge(lastStatus.bridge);
  }

  async function reset() {
    const btn = $("ch-proto-reset-btn");
    setMsg("正在恢复默认配置…");
    await withBusy(btn, "恢复中", async () => {
      try {
        const data = await api("/api/channels/protocol/config", { method: "DELETE" });
        applyConfigToForm(data, true);
        renderStatus(data);
        setMsg("已恢复 config.yaml / 环境变量默认配置", "success");
        toast("已恢复默认配置", "ok");
        globalThis.CreatorHubEngineSettings?.load?.();
        globalThis.CreatorHubTransportMatrix?.load?.();
      } catch (e) {
        setMsg("恢复失败：" + e.message, "error");
      }
    });
    if (lastStatus?.proxy) renderProxy(lastStatus.proxy);
    if (lastStatus?.bridge) renderBridge(lastStatus.bridge);
  }

  async function silentCopyText(text) {
    const clean = String(text || "").trim();
    if (!clean) return false;
    try {
      if (navigator?.clipboard?.writeText) {
        await navigator.clipboard.writeText(clean);
        return true;
      }
    } catch {}
    return false;
  }

  async function startProxy() {
    const btn = $("ch-proxy-start-btn");
    const proxyPort = Number($("ch-proto-proxy-port")?.value || 2023);
    const sysProxyCheck = $("ch-proxy-manage-sysproxy");
    const manageSysProxy = sysProxyCheck ? !!sysProxyCheck.checked : true;
    if (!Number.isInteger(proxyPort) || proxyPort < 1024 || proxyPort > 65535) {
      setMsg("内置代理端口必须是 1024-65535 之间的整数", "error");
      $("ch-proto-proxy-port")?.focus();
      return;
    }
    const caAlreadyTrusted = !!lastStatus?.proxy?.ca?.trusted;
    setMsg(
      manageSysProxy && !caAlreadyTrusted
        ? "正在自动检查根证书（首次请在系统弹窗点「是」）并开启微信通道…"
        : (manageSysProxy ? "正在一键开启本地视频号通道并保存自动恢复…" : "正在启动内置本地视频号代理（不修改系统代理）…")
    );
    await withBusy(btn, "连接中", async () => {
      try {
        const data = await api("/api/channels/protocol/proxy/start", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            proxy_port: proxyPort,
            enable_system_proxy: manageSysProxy,
            apply_to_config: true,
            auto_install_cert: true,
          }),
        });
        applyConfigToForm(data, true);
        renderStatus(data);
        const readyNow = Number(data?.proxy?.ready_pages || 0) > 0;
        const bridgeUrl = String(data?.proxy?.bridge_entry_url || "https://channels.weixin.qq.com/platform/bridge");
        if (readyNow) {
          setMsg("微信视频号通道已连通 ✓ 下次打开软件将自动恢复", "success");
          toast("微信视频号通道已连通 ✓", "ok");
        } else {
          const copied = await silentCopyText(bridgeUrl);
          const copyNote = copied ? "（桥接链接已自动复制）" : "";
          if (!manageSysProxy) {
            setMsg(`内置视频号代理已监听 127.0.0.1:${proxyPort}${copyNote}，请将 channels.weixin.qq.com 分流至该端口`, "success");
          } else if (data?.proxy?.wechat_needs_restart) {
            setMsg(`通道已开启${copyNote} ✓ 请按上方引导点「① 一键重开微信」→「② 复制桥接链接并打开微信」`, "success");
          } else {
            setMsg(`通道已开启${copyNote} ✓ 点击上方「复制桥接链接并打开微信」，在「文件传输助手」粘贴点开即自动连通`, "success");
          }
          toast("本地通道已开启，请在微信点开桥接链接", "ok");
        }
        globalThis.CreatorHubEngineSettings?.load?.();
        globalThis.CreatorHubTransportMatrix?.load?.();
      } catch (e) {
        setMsg("一键连接失败：" + e.message, "error");
        toast("一键连接失败：" + e.message, "err", 7000);
      }
    });
    if (lastStatus?.proxy) renderProxy(lastStatus.proxy);
  }

  async function stopProxy() {
    const btn = $("ch-proxy-stop-btn");
    stopAutoPoll();
    setMsg("正在断开通道并恢复 Windows 系统代理…");
    await withBusy(btn, "断开中", async () => {
      try {
        const data = await api("/api/channels/protocol/proxy/stop", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ disable_auto_start: true }),
        });
        applyConfigToForm(data, true);
        renderStatus(data);
        setMsg("已关闭视频号微信通道，系统代理已恢复原状", "");
        toast("视频号微信通道已关闭", "info");
        globalThis.CreatorHubEngineSettings?.load?.();
        globalThis.CreatorHubTransportMatrix?.load?.();
      } catch (e) {
        setMsg("关闭通道失败：" + e.message, "error");
      }
    });
    if (lastStatus?.proxy) renderProxy(lastStatus.proxy);
  }

  async function copyAndOpenWechat(url) {
    const bridgeUrl = String(url || lastStatus?.proxy?.bridge_entry_url || "https://channels.weixin.qq.com/platform/bridge").trim();
    const copied = await silentCopyText(bridgeUrl);
    try {
      const res = await api("/api/channels/protocol/wechat/open", { method: "POST" });
      if (lastStatus && res?.proxy) {
        lastStatus = { ...lastStatus, proxy: res.proxy };
        renderStatus(lastStatus);
      }
      if (res?.ok) {
        setMsg(
          (copied ? "桥接链接已复制，已唤起电脑微信 ✓ " : "已唤起电脑微信 ✓ ")
            + "请在「文件传输助手」粘贴发送并点击打开一次，本页将自动变绿",
          "success"
        );
        toast("链接已复制并已打开微信，请在「文件传输助手」粘贴点开", "ok", 4500);
      } else {
        setMsg(
          (copied ? "桥接链接已复制 ✓ " : "")
            + (res?.error || "请手动切换到电脑微信，在「文件传输助手」粘贴发送并点开"),
          copied ? "success" : "warning"
        );
        toast(copied ? "桥接链接已复制，请切到微信粘贴点开" : (res?.error || "请手动打开电脑微信"), copied ? "ok" : "err", 4500);
      }
    } catch (e) {
      if (copied) {
        setMsg("桥接链接已复制 ✓ 请切换到电脑微信「文件传输助手」粘贴发送并点开", "success");
        toast("桥接链接已复制，请切到微信粘贴点开", "ok", 4000);
      } else {
        setMsg("唤起微信失败：" + e.message, "error");
      }
    }
  }

  async function restartWechat() {
    const bridgeUrl = String(lastStatus?.proxy?.bridge_entry_url || "https://channels.weixin.qq.com/platform/bridge").trim();
    await silentCopyText(bridgeUrl);
    setMsg("正在重启电脑微信以应用新代理…");
    try {
      const res = await api("/api/channels/protocol/wechat/restart", { method: "POST" });
      if (lastStatus && res?.proxy) {
        lastStatus = { ...lastStatus, proxy: res.proxy };
        renderStatus(lastStatus);
      }
      if (res?.ok) {
        setMsg(res.message || "已重开电脑微信 ✓ 点击「进入微信」后在「文件传输助手」粘贴并点开桥接链接", "success");
        toast("电脑微信已重开（桥接链接已复制）✓", "ok", 5000);
      } else {
        setMsg(res?.error || "未能自动重开微信，请手动在右下角托盘退出微信后重新打开", "warning");
        toast(res?.error || "请手动退出并重开电脑微信", "err", 6000);
      }
    } catch (e) {
      setMsg("重启微信失败：" + e.message, "error");
      toast("重启微信失败：" + e.message, "err", 6000);
    }
  }

  async function installProxyCert() {
    const btn = $("ch-proxy-ca-install-btn");
    setMsg("正在请求安装本地 CA 根证书（请在 Windows 安全弹窗点击「是」）…");
    await withBusy(btn, "安装中", async () => {
      try {
        const res = await api("/api/channels/protocol/proxy/cert/install", { method: "POST" });
        if (lastStatus && res.proxy) {
          lastStatus = { ...lastStatus, proxy: res.proxy };
          renderStatus(lastStatus);
        } else if (res.proxy) {
          renderProxy(res.proxy);
        }
        if (res.ok) {
          setMsg(res.message || "本地 CA 根证书已受信任 ✓", "success");
          toast("根证书安装成功 ✓", "ok");
        } else {
          setMsg(res.error || "根证书未完成安装", "error");
          toast(res.error || "根证书未完成安装", "err", 7000);
        }
      } catch (e) {
        setMsg("安装根证书失败：" + e.message, "error");
        toast("安装根证书失败：" + e.message, "err", 7000);
      }
    });
    if (lastStatus?.proxy) renderProxy(lastStatus.proxy);
  }

  async function uninstallProxyCert() {
    const btn = $("ch-proxy-ca-uninstall-btn");
    setMsg("正在从当前用户受信任根证书卸载…");
    await withBusy(btn, "卸载中", async () => {
      try {
        const res = await api("/api/channels/protocol/proxy/cert/uninstall", { method: "POST" });
        if (lastStatus && res.proxy) {
          lastStatus = { ...lastStatus, proxy: res.proxy };
          renderStatus(lastStatus);
        } else if (res.proxy) {
          renderProxy(res.proxy);
        }
        if (res.ok) {
          setMsg(res.message || "已卸载本地根证书", "");
          toast("已卸载本地根证书", "info");
        } else {
          setMsg(res.error || "卸载根证书失败", "error");
          toast(res.error || "卸载根证书失败", "err", 7000);
        }
      } catch (e) {
        setMsg("卸载根证书失败：" + e.message, "error");
      }
    });
    if (lastStatus?.proxy) renderProxy(lastStatus.proxy);
  }

  function downloadProxyCert() {
    const a = document.createElement("a");
    a.href = "/api/channels/protocol/proxy/ca.cer";
    a.download = "creatorhub-channels-ca.cer";
    document.body.appendChild(a);
    a.click();
    a.remove();
  }

  async function startBridge() {
    const btn = $("ch-bridge-start-btn");
    const debugPort = Number($("ch-bridge-debug-port")?.value || 9421);
    const cdpPort = Number($("ch-bridge-cdp-port")?.value || 9422);
    const rawPids = ($("ch-bridge-pids")?.value || "").trim();
    let allowedPids = null;
    if (rawPids) {
      const parts = rawPids.split(/[\s,，]+/).filter(Boolean);
      const parsed = parts.map(Number);
      if (parsed.some(n => !Number.isInteger(n) || n <= 0)) {
        setMsg("允许的 PID 格式有误，请填写正整数（多个用逗号分隔）", "error");
        $("ch-bridge-pids")?.focus();
        return;
      }
      allowedPids = parsed;
    }
    setMsg("正在启动本地 WMPF 回环桥接…");
    await withBusy(btn, "启动中", async () => {
      try {
        const data = await api("/api/channels/protocol/bridge/start", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            debug_port: debugPort,
            cdp_port: cdpPort,
            allowed_pids: allowedPids,
            apply_to_config: true,
          }),
        });
        applyConfigToForm(data, true);
        renderStatus(data);
        setMsg("WMPF 本地回环桥接已启动并写入当前配置 ✓", "success");
        toast("WMPF 本地桥接已启动", "ok");
        globalThis.CreatorHubTransportMatrix?.load?.();
      } catch (e) {
        setMsg("启动桥接失败：" + e.message, "error");
        toast("启动桥接失败：" + e.message, "err", 7000);
      }
    });
    if (lastStatus?.bridge) renderBridge(lastStatus.bridge);
  }

  async function stopBridge() {
    const btn = $("ch-bridge-stop-btn");
    setMsg("正在停止桥接…");
    await withBusy(btn, "停止中", async () => {
      try {
        const data = await api("/api/channels/protocol/bridge/stop", { method: "POST" });
        applyConfigToForm(data, true);
        renderStatus(data);
        setMsg("WMPF 本地回环桥接已停止", "");
        toast("WMPF 本地桥接已停止", "info");
        globalThis.CreatorHubTransportMatrix?.load?.();
      } catch (e) {
        setMsg("停止桥接失败：" + e.message, "error");
      }
    });
    if (lastStatus?.bridge) renderBridge(lastStatus.bridge);
  }

  async function copyPageUrl(url) {
    const text = String(url || "").trim();
    if (!text) return false;
    if (typeof copyTextValue === "function") {
      return copyTextValue(text, "视频号页面链接已复制", "复制失败，请手动复制链接");
    }
    try {
      await navigator.clipboard.writeText(text);
      toast("视频号页面链接已复制", "ok", 1800);
      return true;
    } catch (e) {
      toast("复制失败，请手动复制链接", "err");
      return false;
    }
  }

  return {
    load,
    onModeChange,
    fillEndpoint,
    discover,
    probe,
    save,
    reset,
    startProxy,
    stopProxy,
    installProxyCert,
    uninstallProxyCert,
    downloadProxyCert,
    copyPageUrl,
    copyAndOpenWechat,
    restartWechat,
    pollOnce,
    stopAutoPoll,
    startBridge,
    stopBridge,
  };
})();
globalThis.CreatorHubChannelsProtocol = CreatorHubChannelsProtocol;
const QMAP = { "": "默认", highest: "原画", "1080": "1080P", "720": "720P", "540": "540P", lowest: "省流" };

// 10b-diagnostics.js — 系统精简日志查看、运行期调试级别切换、一键复制排查摘要与脱敏诊断包导出。
function openDiagnosticsSettings() {
  switchTab("settings");
  globalThis.CreatorHubWorkbench?.showSection?.("settings", "diagnostics");
  globalThis.CreatorHubDiagnostics?.load?.();
}

const CreatorHubDiagnostics = (() => {
  let filterLevel = "warn";
  let logSource = "memory";
  let searchTimer = null;
  let lastLogDir = "";
  let cachedEntries = [];

  function fmtBytes(bytes) {
    const n = Number(bytes || 0);
    if (n < 1024) return n + " B";
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
    return (n / (1024 * 1024)).toFixed(2) + " MB";
  }

  function compactTimestamp(ts) {
    const s = String(ts || "").trim();
    // 2026-11-23 17:43:13.931 -> 11-23 17:43:13.931 (保留完整时间供悬浮提示)
    return /^\d{4}-\d{2}-\d{2}\s+/.test(s) ? s.slice(5) : (s || "-");
  }

  function levelBadge(level) {
    const lv = String(level || "INFO").toUpperCase();
    if (lv === "ERROR" || lv === "CRITICAL") return `<span class="pill failed bare">${esc(lv === "CRITICAL" ? "CRIT" : "ERROR")}</span>`;
    if (lv === "WARNING" || lv === "WARN") return `<span class="pill pending bare">WARN</span>`;
    if (lv === "DEBUG") return `<span class="pill skipped bare">DEBUG</span>`;
    return `<span class="pill downloading bare">INFO</span>`;
  }

  function rowToneClass(level) {
    const lv = String(level || "").toUpperCase();
    if (lv === "ERROR" || lv === "CRITICAL") return " lvl-error";
    if (lv === "WARNING" || lv === "WARN") return " lvl-warn";
    return "";
  }

  function syncFilterButtons() {
    document.querySelectorAll("#diagnostics-card [data-diag-lvl]").forEach(btn => {
      btn.classList.toggle("active", btn.dataset.diagLvl === filterLevel);
    });
    const warnCard = $("diag-card-warn");
    const errCard = $("diag-card-err");
    if (warnCard) warnCard.classList.toggle("is-active-filter", filterLevel === "warn");
    if (errCard) errCard.classList.toggle("is-active-filter", filterLevel === "error");
  }

  function syncSearchClearButton() {
    const input = $("diag-search-input");
    const clearBtn = $("diag-search-clear");
    if (clearBtn && input) clearBtn.hidden = !input.value.length;
  }

  function renderMeta(data) {
    const counts = data?.memory_counts || {};
    const warns = Number(counts.warnings || 0);
    const errs = Number(counts.errors || 0);
    const total = Number(counts.total || 0);
    const warnPlusErr = warns + errs;
    const activeLvl = String(data?.level || "info").toLowerCase();

    // 1. 记录模式卡片与分段开关
    const lvlPill = $("diag-level-pill");
    if (lvlPill) {
      const modeMap = {
        info: ["is-info", "INFO 精简"],
        debug: ["is-debug", "DEBUG 调试"],
        warning: ["is-warn", "WARN 仅告警"],
      };
      const [tone, label] = modeMap[activeLvl] || modeMap.info;
      lvlPill.className = "diag-mode-pill " + tone;
      lvlPill.innerHTML = `<i class="diag-dot"></i>${esc(label)}`;
    }
    document.querySelectorAll("#diagnostics-card [data-diag-mode]").forEach(btn => {
      btn.classList.toggle("active", btn.dataset.diagMode === activeLvl);
    });
    const modeHint = $("diag-mode-hint");
    if (modeHint) {
      modeHint.textContent = activeLvl === "debug"
        ? "正在记录详细调试信息，复现后建议切回精简"
        : activeLvl === "warning"
          ? "仅记录告警与异常错误，常规操作静默"
          : "默认静默高频轮询，仅留存关键轨迹与异常";
    }

    // 2. 告警与错误指标卡
    const warnNum = $("diag-warn-num");
    if (warnNum) warnNum.textContent = String(warns);
    const errNum = $("diag-err-num");
    if (errNum) errNum.textContent = String(errs);
    const warnCard = $("diag-card-warn");
    if (warnCard) warnCard.classList.toggle("has-warn", warns > 0);
    const errCard = $("diag-card-err");
    if (errCard) errCard.classList.toggle("has-err", errs > 0);

    // 3. 本地存储占用卡
    const filesCount = Array.isArray(data?.files) ? data.files.length : 0;
    const fileCntEl = $("diag-file-cnt");
    if (fileCntEl) fileCntEl.textContent = `${filesCount} 个文件`;
    const sizeValEl = $("diag-size-val");
    if (sizeValEl) sizeValEl.textContent = fmtBytes(data?.total_bytes || 0);

    // 4. 控制台顶栏计数胶囊
    const cntWarn = $("diag-cnt-warn");
    if (cntWarn) cntWarn.textContent = String(warnPlusErr);
    const cntErr = $("diag-cnt-err");
    if (cntErr) cntErr.textContent = String(errs);
    const cntAll = $("diag-cnt-all");
    if (cntAll) cntAll.textContent = String(total);

    // 5. 底部目录路径展示
    if (data?.log_dir) {
      lastLogDir = String(data.log_dir);
      const dirCode = $("diag-dir-code");
      if (dirCode) {
        dirCode.textContent = lastLogDir;
        dirCode.title = lastLogDir;
      }
    }
  }

  function renderEntries(entries, totalMemoryCount = 0) {
    const box = $("diag-log-list");
    if (!box) return;
    cachedEntries = Array.isArray(entries) ? entries : [];

    if (!cachedEntries.length) {
      const hasQuery = Boolean($("diag-search-input")?.value?.trim());
      if (hasQuery) {
        box.innerHTML = `<div class="diag-empty-state">
          <div class="diag-empty-halo is-neutral"><svg aria-hidden="true"><use href="#i-search"/></svg></div>
          <div class="diag-empty-title">没有匹配的日志记录</div>
          <div class="diag-empty-sub">请尝试缩短搜索关键字，或切换日志读取来源后重试。</div>
          <div class="diag-empty-act"><button type="button" class="ghost sm" onclick="CreatorHubDiagnostics.clearSearch()">清除搜索条件</button></div>
        </div>`;
        return;
      }
      const isFiltered = filterLevel !== "all";
      const actionBtn = isFiltered
        ? `<div class="diag-empty-act"><button type="button" class="ghost sm" onclick="CreatorHubDiagnostics.setFilter('all')">查看全部精简运行记录${totalMemoryCount ? ` (${totalMemoryCount} 条)` : ""}</button></div>`
        : "";
      box.innerHTML = `<div class="diag-empty-state">
        <div class="diag-empty-halo"><svg aria-hidden="true"><use href="#i-check"/></svg></div>
        <div class="diag-empty-title">${filterLevel === "error" ? "当前暂无错误记录" : isFiltered ? "当前运行健康，暂无告警或错误" : "暂无运行日志"}</div>
        <div class="diag-empty-sub">服务启动、写操作轨迹与后台调度均正常运作；高频页面轮询已自动静默，不会产生冗余刷屏。</div>
        ${actionBtn}
      </div>`;
      return;
    }

    box.innerHTML = cachedEntries.map((item, idx) => {
      const reqBadge = item.req_id ? `<span class="diag-log-req">req=${esc(item.req_id)}</span>` : "";
      const excBlock = item.exception
        ? `<details class="diag-log-exc"><summary>展开异常堆栈详情</summary><pre>${esc(item.exception)}</pre></details>`
        : "";
      return `<div class="diag-log-row${rowToneClass(item.level)}">
        <span class="diag-log-ts" title="${esc(item.timestamp || "")}">${esc(compactTimestamp(item.timestamp))}</span>
        <span>${levelBadge(item.level)}</span>
        <span><span class="diag-log-mod" title="${esc(item.logger || "")}">${esc(item.logger || "app")}</span></span>
        <span class="diag-log-msg">${reqBadge}${esc(item.message || "")}</span>
        <button type="button" class="diag-row-copy" onclick="CreatorHubDiagnostics.copyEntry(${idx})" title="复制此条日志">复制</button>
        ${excBlock}
      </div>`;
    }).join("");
  }

  async function load() {
    if (!$("diagnostics-card")) return;
    syncFilterButtons();
    syncSearchClearButton();
    const q = $("diag-search-input")?.value?.trim() || "";
    const params = new URLSearchParams({
      level: filterLevel,
      source: logSource,
      limit: "150",
    });
    if (q) params.set("q", q);
    try {
      const data = await api("/api/diagnostics/logs?" + params.toString());
      renderMeta(data);
      renderEntries(data.entries || [], Number(data?.memory_counts?.total || 0));
    } catch (e) {
      const box = $("diag-log-list");
      if (box) {
        box.innerHTML = `<div class="diag-empty-state">
          <div class="diag-empty-halo is-neutral"><svg aria-hidden="true"><use href="#i-alert"/></svg></div>
          <div class="diag-empty-title">读取日志失败</div>
          <div class="diag-empty-sub">${esc(e.message)}</div>
        </div>`;
      }
    }
  }

  function setFilter(nextLevel) {
    filterLevel = ["all", "warn", "error"].includes(nextLevel) ? nextLevel : "warn";
    syncFilterButtons();
    load();
  }

  function setSource(nextSource) {
    logSource = ["memory", "error.log", "app.log"].includes(nextSource) ? nextSource : "memory";
    load();
  }

  function onSearchInput() {
    syncSearchClearButton();
    clearTimeout(searchTimer);
    searchTimer = setTimeout(load, 200);
  }

  function clearSearch() {
    const input = $("diag-search-input");
    if (!input) return;
    input.value = "";
    syncSearchClearButton();
    input.focus();
    load();
  }

  async function changeLevel(nextLevel) {
    const msgEl = $("diag-status-msg");
    try {
      const res = await api("/api/diagnostics/log-level", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ level: nextLevel }),
      });
      if (msgEl) msgEl.textContent = res.note || "";
      toast(res.note || "日志级别已更新", nextLevel === "debug" ? "info" : "ok", 4200);
      await load();
    } catch (e) {
      toast("切换日志级别失败：" + e.message, "err");
      await load();
    }
  }

  async function openDir() {
    try {
      await api("/api/diagnostics/open-dir", { method: "POST" });
      toast("已在文件管理器打开日志目录", "ok", 2200);
    } catch (e) {
      toast("打开日志目录失败：" + e.message, "err");
    }
  }

  async function clearLogs() {
    if (!await uiConfirm({
      title: "清理本地历史日志",
      message: "确认清空当前 app.log、error.log 及历史滚动备份日志？不会影响任何账号资料、数据库或媒体文件。",
      okText: "确认清理",
      danger: true,
    })) return;
    try {
      await api("/api/diagnostics/clear-logs", { method: "POST" });
      toast("已清理历史日志文件", "ok");
      await load();
    } catch (e) {
      toast("清理日志失败：" + e.message, "err");
    }
  }

  async function copyTextFallback(text) {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return;
    }
    const area = document.createElement("textarea");
    area.value = text;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    document.execCommand("copy");
    area.remove();
  }

  async function copyDirPath() {
    if (!lastLogDir) return;
    try {
      await copyTextFallback(lastLogDir);
      toast("已复制日志目录路径", "ok", 2000);
    } catch {
      toast("复制路径失败", "err");
    }
  }

  async function copyEntry(index) {
    const item = cachedEntries[index];
    if (!item) return;
    const reqPart = item.req_id ? `[req=${item.req_id}] ` : "";
    const text = `${item.timestamp || ""} | ${item.level || "INFO"} | ${item.logger || "app"} | ${reqPart}${item.message || ""}`
      + (item.exception ? `\n${item.exception}` : "");
    try {
      await copyTextFallback(text);
      toast("已复制该条日志", "ok", 1800);
    } catch {
      toast("复制失败", "err");
    }
  }

  async function copyReport() {
    const btn = $("diag-copy-report-btn");
    const note = $("diag-issue-note")?.value?.trim() || "";
    await withBusy(btn, "正在生成", async () => {
      try {
        const res = await api("/api/diagnostics/report-text", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ note }),
        });
        await copyTextFallback(res.text || "");
        toast("已复制脱敏排查摘要，可直接粘贴发送给开发者", "ok", 4000);
      } catch (e) {
        toast("复制排查摘要失败：" + e.message, "err");
      }
    });
  }

  function exportZip() {
    const note = $("diag-issue-note")?.value?.trim() || "";
    const params = new URLSearchParams();
    if (note) params.set("note", note);
    const url = "/api/diagnostics/export.zip" + (params.toString() ? "?" + params.toString() : "");
    const link = document.createElement("a");
    link.href = url;
    link.rel = "noopener";
    document.body.appendChild(link);
    link.click();
    link.remove();
    toast("正在导出脱敏诊断压缩包 (.zip)…", "ok", 3200);
  }

  return {
    load,
    setFilter,
    setSource,
    onSearchInput,
    clearSearch,
    changeLevel,
    openDir,
    clearLogs,
    copyDirPath,
    copyEntry,
    copyReport,
    exportZip,
  };
})();

globalThis.CreatorHubDiagnostics = CreatorHubDiagnostics;

// 10c-douyin-cli.js — 抖音官方开放 CLI (`douyin-open-cli`) 三步向导、自动保存配置、分账号扫码授权与连通实测。
function openDouyinCliSettings() {
  if (typeof switchTab === "function") switchTab("settings", true);
  globalThis.CreatorHubWorkbench?.showSection?.("settings", "douyin-cli");
  globalThis.CreatorHubDouyinCli?.load?.();
}

const CreatorHubDouyinCli = (() => {
  let state = null;
  let authPollTimer = null;
  let authAccountId = 0;
  let authPollingInFlight = false;
  let lastVerificationUrl = "";
  let accFilter = "all";
  let accSearch = "";
  let batchProbeRunning = false;
  const probeResults = new Map();

  function setMsg(text, tone = "") {
    const el = $("dy-cli-msg");
    if (!el) return;
    el.textContent = text || "";
    if (tone) el.dataset.tone = tone;
    else el.removeAttribute("data-tone");
  }

  function setAuthMsg(text, tone = "") {
    const el = $("dy-cli-auth-status");
    const wrap = $("dy-cli-auth-status-wrap");
    if (el) el.textContent = text || "";
    if (wrap) {
      if (tone) wrap.dataset.tone = tone;
      else wrap.removeAttribute("data-tone");
    }
  }

  function clearAuthPoll() {
    if (authPollTimer) {
      clearTimeout(authPollTimer);
      authPollTimer = null;
    }
    authPollingInFlight = false;
  }

  function updateStep(stepIdx, statusClass, numText, descText) {
    const box = $(`dy-cli-step-${stepIdx}`);
    const num = $(`dy-cli-step-${stepIdx}-num`);
    const desc = $(`dy-cli-step-${stepIdx}-desc`);
    if (box) box.className = `dy-cli-step${statusClass ? ` ${statusClass}` : ""}`;
    if (num) num.textContent = numText;
    if (desc) desc.textContent = descText;
  }

  function renderStatus(data) {
    state = data || null;
    const card = $("douyin-cli-card");
    if (!card || !data) return;

    const cfg = data.config || {};
    const installed = Boolean(data.installed);
    const enabled = Boolean(cfg.enabled);
    const authCount = Number(data.authorized_count || 0);
    const worksOn = cfg.use_for_account_works !== false;
    const transcriptOn = cfg.use_for_transcript !== false;
    const worksActive = enabled && worksOn;
    const transcriptActive = enabled && transcriptOn;
    const anyReadActive = worksActive || transcriptActive;

    // 1. 三步进度条
    updateStep(
      1,
      installed ? "is-done" : "is-warn",
      installed ? "✓" : "1",
      installed ? `已就绪${data.version ? ` v${data.version}` : ""}` : "点击下方按钮一键安装"
    );
    updateStep(
      2,
      authCount > 0 ? "is-done" : (installed ? "is-warn" : ""),
      authCount > 0 ? "✓" : "2",
      authCount > 0 ? `已有 ${authCount} 个抖音号授权` : "点击账号右侧「扫码授权」"
    );
    const step3Desc = !enabled
      ? "总开关未开启"
      : (worksActive && transcriptActive)
        ? "作品同步与文案直取已开启"
        : worksActive
          ? "已开启本账号作品同步"
          : transcriptActive
            ? "已开启视频文案直取"
            : "未勾选任何加速场景";
    updateStep(
      3,
      (enabled && anyReadActive && authCount > 0)
        ? "is-done"
        : (installed && authCount > 0 ? "is-warn" : ""),
      (enabled && anyReadActive && authCount > 0) ? "✓" : "3",
      step3Desc
    );

    // 2. 顶部环境状态条
    const badge = $("dy-cli-badge");
    const verTag = $("dy-cli-ver-tag");
    const summary = $("dy-cli-summary-text");
    const installBtn = $("dy-cli-install-btn");

    if (badge) {
      if (installed && enabled && authCount > 0 && anyReadActive) {
        badge.className = "pill active";
        badge.textContent = `已生效 · ${authCount} 号已授权`;
      } else if (installed && authCount > 0 && (!enabled || !anyReadActive)) {
        badge.className = "pill pending";
        badge.textContent = "已授权 · 待开启场景";
      } else if (installed && enabled) {
        badge.className = "pill downloading";
        badge.textContent = "已启用 · 待扫码授权";
      } else if (installed) {
        badge.className = "pill bare";
        badge.textContent = "已安装 · 未启用";
      } else {
        badge.className = "pill pending";
        badge.textContent = "未安装官方 CLI";
      }
    }
    if (verTag) {
      if (installed && data.version) {
        verTag.textContent = `v${data.version}`;
        verTag.hidden = false;
      } else {
        verTag.hidden = true;
      }
    }
    if (summary) {
      if (installed) {
        const p = data.binary_path || "默认安装路径";
        summary.textContent = p;
        summary.title = p;
      } else {
        summary.textContent = "本机尚未检测到 douyin-open-cli，点击右侧按钮即可自动从官方源下载并完成 SHA-256 校验安装。";
        summary.title = "";
      }
    }
    if (installBtn) {
      if (installed) {
        installBtn.className = "ghost sm";
        installBtn.innerHTML = `<svg aria-hidden="true"><use href="#i-download"/></svg>检查 / 更新`;
      } else {
        installBtn.className = "sm";
        installBtn.innerHTML = `<svg aria-hidden="true"><use href="#i-download"/></svg>一键安装官方 CLI`;
      }
    }

    // 3. 场景开关卡片
    const setChecked = (id, val) => {
      const el = $(id);
      if (el) el.checked = Boolean(val);
    };
    setChecked("dy-cli-enabled", enabled);
    setChecked("dy-cli-cap-works", worksOn);
    setChecked("dy-cli-cap-transcript", transcriptOn);

    const setCardState = (cardId, tagId, on, labelText) => {
      const c = $(cardId);
      const t = $(tagId);
      if (c) c.classList.toggle("is-on", Boolean(on));
      if (t) t.textContent = labelText;
    };
    setCardState("dy-cli-card-works", "dy-cli-tag-works", worksActive, worksActive ? "CLI 优先" : "未启用");
    setCardState("dy-cli-card-transcript", "dy-cli-tag-transcript", transcriptActive, transcriptActive ? "免 ASR 加速" : "未启用");

    // 4. 高级表单同步
    if ($("dy-cli-path")) $("dy-cli-path").value = cfg.binary_path || "";
    if ($("dy-cli-timeout")) $("dy-cli-timeout").value = String(cfg.timeout_seconds || 120);
    if (typeof csSyncAll === "function") csSyncAll();

    renderAccounts(Array.isArray(data.accounts) ? data.accounts : [], installed);
  }

  function sortAccountsForDisplay(accounts) {
    return accounts
      .map((acc, idx) => ({ acc, idx }))
      .sort((a, b) => {
        const aAuth = a.acc.cli_logged_in ? 1 : 0;
        const bAuth = b.acc.cli_logged_in ? 1 : 0;
        if (aAuth !== bAuth) return bAuth - aAuth;
        return a.idx - b.idx;
      })
      .map(x => x.acc);
  }

  function renderAccounts(accounts, installed, { preserveScroll = true } = {}) {
    const box = $("dy-cli-accounts-list");
    const toolbar = $("dy-cli-acc-toolbar");
    const filtersEl = $("dy-cli-acc-filters");
    const summaryEl = $("dy-cli-acc-toolbar-summary");
    const searchEl = $("dy-cli-acc-search");
    const probeAllBtn = $("dy-cli-probe-all-btn");
    const footEl = $("dy-cli-acc-foot");
    if (!box) return;

    const prevScroll = preserveScroll ? box.scrollTop : 0;

    if (!accounts.length) {
      if (toolbar) toolbar.hidden = true;
      if (footEl) footEl.hidden = true;
      box.classList.remove("is-compact", "is-scrollable");
      box.innerHTML = `<div class="empty"><b>尚未添加抖音账号</b><span>请先在「账号矩阵」添加抖音账号，再回到这里一键扫码授权官方 CLI。</span></div>`;
      return;
    }

    const sorted = sortAccountsForDisplay(accounts);
    const totalCount = sorted.length;
    const authedCount = sorted.filter(a => Boolean(a.cli_logged_in)).length;
    const unauthedCount = totalCount - authedCount;

    const showFilterTools = totalCount > 3;
    const showBatchProbe = authedCount >= 2;

    if (!showFilterTools) {
      accFilter = "all";
      accSearch = "";
    }

    if (toolbar) toolbar.hidden = !(showFilterTools || showBatchProbe);
    if (filtersEl) {
      filtersEl.hidden = !showFilterTools;
      if (showFilterTools) {
        if ($("dy-cli-cnt-all")) $("dy-cli-cnt-all").textContent = String(totalCount);
        if ($("dy-cli-cnt-authed")) $("dy-cli-cnt-authed").textContent = String(authedCount);
        if ($("dy-cli-cnt-unauthed")) $("dy-cli-cnt-unauthed").textContent = String(unauthedCount);
        filtersEl.querySelectorAll(".dy-cli-filter-tab").forEach(btn => {
          btn.classList.toggle("is-active", btn.dataset.filter === accFilter);
        });
      }
    }
    if (summaryEl) {
      const showSummaryOnly = !showFilterTools && showBatchProbe;
      summaryEl.hidden = !showSummaryOnly;
      if (showSummaryOnly) {
        summaryEl.textContent = `共 ${totalCount} 个抖音号 · ${authedCount} 个已授权（已授权账号已置前）`;
      }
    }
    if (searchEl) {
      searchEl.hidden = !showFilterTools;
      if (showFilterTools && searchEl.value !== accSearch) searchEl.value = accSearch;
    }
    if (probeAllBtn) {
      probeAllBtn.hidden = !showBatchProbe;
      probeAllBtn.disabled = !installed || batchProbeRunning;
    }

    const kw = accSearch.trim().toLowerCase();
    const filtered = sorted.filter(acc => {
      if (accFilter === "authed" && !acc.cli_logged_in) return false;
      if (accFilter === "unauthed" && acc.cli_logged_in) return false;
      if (kw) {
        const hay = [
          acc.display_name,
          acc.nickname,
          acc.alias,
          acc.douyin_id,
          `#${acc.id}`,
        ].filter(Boolean).join(" ").toLowerCase();
        if (!hay.includes(kw)) return false;
      }
      return true;
    });

    const expandedProbeCount = filtered.reduce(
      (n, acc) => n + (probeResults.get(Number(acc.id))?.checks?.length ? 1 : 0),
      0
    );
    const isCompact = totalCount > 3;
    const isScrollable = filtered.length > 4 || (filtered.length >= 3 && expandedProbeCount >= 2);
    box.classList.toggle("is-compact", isCompact);
    box.classList.toggle("is-scrollable", isScrollable);

    if (!filtered.length) {
      box.innerHTML = `<div class="dy-cli-acc-empty-filter">
        <span>当前筛选条件下没有匹配的抖音账号（共 ${totalCount} 个账号）。</span>
        <button type="button" class="ghost sm" onclick="CreatorHubDouyinCli.resetAccountFilters()">显示全部账号</button>
      </div>`;
      if (footEl) footEl.hidden = true;
      return;
    }

    box.innerHTML = filtered.map(acc => {
      const ok = Boolean(acc.cli_logged_in);
      const expired = Boolean(acc.cli_token_expired);
      const name = acc.display_name || acc.nickname || `抖音账号 #${acc.id}`;
      const nickHint = (acc.alias && acc.nickname && acc.alias !== acc.nickname) ? `${acc.nickname} · ` : "";
      const avatarHtml = acc.avatar
        ? `<img class="dy-cli-avatar" src="${esc(acc.avatar)}" alt="" referrerpolicy="no-referrer" onerror="this.style.display='none';this.nextElementSibling.style.display='inline-grid'"><span class="dy-cli-avatar-ph" style="display:none">${esc(name.slice(0, 1))}</span>`
        : `<span class="dy-cli-avatar-ph">${esc(name.slice(0, 1))}</span>`;
      const pill = ok
        ? (expired
          ? `<span class="pill pending">已授权 · 待自动续期</span>`
          : `<span class="pill active">CLI 已授权</span>`)
        : `<span class="pill bare">未授权</span>`;
      const oidText = acc.cli_open_id ? ` · OpenID ${acc.cli_open_id.slice(0, 12)}…` : "";
      const caps = acc.cli_capabilities || {};
      const capLabels = [
        ["video_list", "作品列表"],
        ["video_text", "文案直取"],
      ];
      const capHtml = ok
        ? capLabels.map(([k, lb]) =>
          `<span class="dy-cli-cap-chip${caps[k] ? "" : " is-off"}">${caps[k] ? "✓" : "–"} ${esc(lb)}</span>`
        ).join("")
        : `<span class="mut" style="font-size:12px">点击右侧「扫码授权」后自动解锁本账号作品同步与视频文案直取</span>`;

      const disableAttr = installed ? "" : "disabled";
      const actionsHtml = ok
        ? `<button type="button" class="sm" ${disableAttr} onclick="CreatorHubDouyinCli.probeAccount(${acc.id})"><svg aria-hidden="true"><use href="#i-bolt"/></svg>检测连通</button>
           <button type="button" class="ghost sm" ${disableAttr} onclick="CreatorHubDouyinCli.openAuthModal(${acc.id}, { force: true })">重新授权</button>
           <button type="button" class="ghost sm danger" onclick="CreatorHubDouyinCli.logoutAccount(${acc.id})">退出</button>`
        : `<button type="button" class="sm" ${disableAttr} onclick="CreatorHubDouyinCli.openAuthModal(${acc.id}, { force: false })"><svg aria-hidden="true"><use href="#i-qr"/></svg>扫码授权</button>`;

      const probe = probeResults.get(Number(acc.id));
      let probeHtml = "";
      if (probe && Array.isArray(probe.checks) && probe.checks.length) {
        probeHtml = `<div class="dy-cli-probe-box">${probe.checks.map(chk => `
          <div class="dy-cli-probe-item">
            <span class="dy-cli-probe-dot ${chk.ok ? "ok" : "err"}">${chk.ok ? "✓" : "!"}</span>
            <div><b>${esc(chk.label)}</b>：<span class="mut">${esc(chk.detail)}</span></div>
          </div>
        `).join("")}</div>`;
      }

      return `<div class="dy-cli-acc-card${ok ? " is-authed" : ""}">
        <div class="dy-cli-acc-main">
          <div class="dy-cli-acc-id">
            ${avatarHtml}
            <div class="dy-cli-acc-names">
              <div class="dy-cli-acc-name-row"><b>${esc(name)}</b>${pill}</div>
              <div class="dy-cli-acc-sub">${esc(nickHint)}${esc(acc.douyin_id || `#${acc.id}`)}${esc(oidText)}</div>
            </div>
          </div>
          <div class="dy-cli-acc-caps">${capHtml}</div>
          <div class="dy-cli-acc-acts">${actionsHtml}</div>
        </div>
        ${probeHtml}
      </div>`;
    }).join("");

    if (preserveScroll) box.scrollTop = prevScroll;

    if (footEl) {
      if (isScrollable) {
        footEl.hidden = false;
        const filterNote = (accFilter !== "all" || kw)
          ? `当前显示 ${filtered.length} / ${totalCount} 个抖音号`
          : `共 ${totalCount} 个抖音号（${authedCount} 已授权，已置前）`;
        footEl.textContent = `${filterNote} · 列表区域可独立上下滚动，不影响下方场景配置`;
      } else {
        footEl.hidden = true;
      }
    }
  }

  function setAccountFilter(filter) {
    accFilter = ["all", "authed", "unauthed"].includes(filter) ? filter : "all";
    if (state) renderAccounts(Array.isArray(state.accounts) ? state.accounts : [], Boolean(state.installed), { preserveScroll: false });
  }

  function setAccountSearch(query) {
    accSearch = String(query || "");
    if (state) renderAccounts(Array.isArray(state.accounts) ? state.accounts : [], Boolean(state.installed), { preserveScroll: false });
  }

  function resetAccountFilters() {
    accFilter = "all";
    accSearch = "";
    const searchEl = $("dy-cli-acc-search");
    if (searchEl) searchEl.value = "";
    if (state) renderAccounts(Array.isArray(state.accounts) ? state.accounts : [], Boolean(state.installed), { preserveScroll: false });
  }

  async function patchConfig(patch, okToast = "配置已保存并生效") {
    try {
      const data = await api("/api/douyin/open-cli/config", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patch),
      });
      renderStatus(data);
      setMsg(okToast + " ✓", "ok");
      toast(okToast, "ok", 2600);
      globalThis.CreatorHubEngineSettings?.load?.();
      globalThis.CreatorHubTransportMatrix?.load?.();
      return data;
    } catch (e) {
      setMsg("保存失败：" + e.message, "err");
      toast("保存失败：" + e.message, "err", 6000);
      await load();
      return null;
    }
  }

  async function onMasterToggle(checked) {
    await patchConfig(
      { enabled: Boolean(checked) },
      checked ? "已开启抖音官方 CLI（作品同步与文案直取优先走官方 CLI，未命中自动回退）" : "已关闭抖音官方 CLI 通道"
    );
  }

  async function onSceneToggle(scene, checked) {
    const on = Boolean(checked);
    const patch = {};
    if (on && !state?.config?.enabled) {
      patch.enabled = true;
    }
    if (scene === "works") {
      patch.use_for_account_works = on;
    } else if (scene === "transcript") {
      patch.use_for_transcript = on;
    } else {
      return;
    }
    const labels = {
      works: on ? "已开启本账号作品官方 CLI 同步" : "已关闭本账号作品官方 CLI 同步",
      transcript: on ? "已开启抖音视频文案快速通道" : "已关闭抖音视频文案快速通道",
    };
    await patchConfig(patch, labels[scene] || "已更新场景设置");
  }

  async function load({ refresh = false } = {}) {
    if (!$("douyin-cli-card")) return null;
    try {
      const url = refresh ? "/api/douyin/open-cli/status?refresh=true" : "/api/douyin/open-cli/status";
      const data = await api(url);
      renderStatus(data);
      return data;
    } catch (e) {
      setMsg("读取官方 CLI 状态失败：" + e.message, "err");
      return null;
    }
  }

  async function save() {
    const payload = {
      enabled: Boolean($("dy-cli-enabled")?.checked),
      binary_path: String($("dy-cli-path")?.value || "").trim(),
      timeout_seconds: Math.max(15, Math.min(600, Number($("dy-cli-timeout")?.value || 120) || 120)),
    };
    const btn = $("dy-cli-save-btn");
    await withBusy(btn, "保存中", async () => {
      await patchConfig(payload, "抖音官方 CLI 高级配置已保存");
    });
  }

  async function reset() {
    if (!await uiConfirm({
      title: "恢复默认配置",
      message: "将重置抖音官方 CLI 开关与路径配置（不会删除已扫码授权的账号凭据）。确认继续？",
      okText: "恢复默认",
    })) return;
    try {
      const data = await api("/api/douyin/open-cli/config", { method: "DELETE" });
      renderStatus(data);
      setMsg("已恢复默认配置", "ok");
      toast("已恢复抖音官方 CLI 默认配置", "ok");
      globalThis.CreatorHubTransportMatrix?.load?.();
    } catch (e) {
      toast("重置失败：" + e.message, "err");
    }
  }

  async function install() {
    const btn = $("dy-cli-install-btn");
    setMsg("正在从抖音开放平台官方源下载并校验 SHA-256，请稍候…");
    await withBusy(btn, "安装中…", async () => {
      try {
        const res = await api("/api/douyin/open-cli/install", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ enable_after_install: true }),
        });
        if (res.status) renderStatus(res.status);
        else await load();
        const msg = `安装成功：douyin-open-cli v${res.version || ""}（SHA-256 校验通过）`;
        setMsg(msg, "ok");
        toast(msg, "ok", 5000);
        globalThis.CreatorHubEngineSettings?.load?.();
        globalThis.CreatorHubTransportMatrix?.load?.();
      } catch (e) {
        setMsg("安装失败：" + e.message, "err");
        toast("安装失败：" + e.message, "err", 8000);
      }
    });
  }

  function closeAuthModal() {
    clearAuthPoll();
    authAccountId = 0;
    lastVerificationUrl = "";
    const modal = $("douyin-cli-auth-modal");
    if (modal) modal.style.display = "none";
  }

  async function copyVerificationUrl() {
    if (!lastVerificationUrl) return;
    try {
      await navigator.clipboard.writeText(lastVerificationUrl);
      toast("已复制官方授权链接", "ok", 2200);
    } catch (_) {
      toast("复制失败，请直接用抖音 App 扫码", "err");
    }
  }

  function scheduleAuthPoll(delaySec) {
    clearAuthPoll();
    if (!authAccountId) return;
    const ms = Math.max(2000, Math.min(15000, (Number(delaySec) || 3) * 1000));
    authPollTimer = setTimeout(() => checkAuthOnce({ silentPending: true }), ms);
  }

  async function checkAuthOnce({ silentPending = false } = {}) {
    if (!authAccountId || authPollingInFlight) return;
    authPollingInFlight = true;
    try {
      const res = await api(`/api/douyin/open-cli/accounts/${authAccountId}/auth/complete`, { method: "POST" });
      if (res.status === "logged_in") {
        clearAuthPoll();
        setAuthMsg("授权成功 ✓ 已自动保存到该账号独占凭据目录", "ok");
        toast(`抖音官方 CLI 授权成功：${res.account?.nickname || `#${authAccountId}`}`, "ok", 4500);
        await load();
        if (typeof refreshAccounts === "function") refreshAccounts();
        window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
        setTimeout(() => closeAuthModal(), 800);
        return;
      }
      if (res.status === "pending") {
        if (!silentPending) setAuthMsg("尚未检测到手机端确认，请在抖音 App 内点击「确认授权」…");
        scheduleAuthPoll(res.retry_after_seconds || 3);
        return;
      }
      clearAuthPoll();
      setAuthMsg(res.error || "二维码已失效，请点击左下角「换一个码」", "err");
    } catch (e) {
      clearAuthPoll();
      setAuthMsg("核对授权状态失败：" + e.message, "err");
    } finally {
      authPollingInFlight = false;
    }
  }

  async function openAuthModal(accountId, { force = false } = {}) {
    clearAuthPoll();
    authAccountId = Number(accountId || 0);
    lastVerificationUrl = "";
    if (!authAccountId) return;
    const modal = $("douyin-cli-auth-modal");
    if (!modal) {
      openDouyinCliSettings();
      return;
    }
    const title = $("dy-cli-auth-title");
    const img = $("dy-cli-auth-qr");
    const ph = $("dy-cli-auth-qr-loading");
    const copyBtn = $("dy-cli-copy-url-btn");
    if (title) title.textContent = `抖音官方 CLI 扫码授权 · 账号 #${authAccountId}`;
    if (img) { img.hidden = true; img.src = ""; }
    if (ph) { ph.hidden = false; ph.textContent = "正在生成官方二维码…"; }
    if (copyBtn) copyBtn.hidden = true;
    setAuthMsg("正在向抖音开放平台申请授权二维码…");
    modal.style.display = "flex";

    try {
      const res = await api(`/api/douyin/open-cli/accounts/${authAccountId}/auth/begin`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ force: Boolean(force) }),
      });
      if (title && res.account?.nickname) {
        title.textContent = `扫码授权 · ${res.account.nickname}`;
      }
      if (res.status === "logged_in") {
        if (ph) ph.textContent = "该账号已授权 ✓";
        setAuthMsg("该账号已有有效官方 CLI 授权，可直接复用 ✓", "ok");
        await load();
        if (typeof refreshAccounts === "function") refreshAccounts();
        window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
        return;
      }
      if (img && res.qr_data_url) {
        img.src = res.qr_data_url;
        img.hidden = false;
        if (ph) ph.hidden = true;
      } else if (ph) {
        ph.textContent = "二维码生成异常，请点击「换一个码」";
      }
      if (res.verification_url) {
        lastVerificationUrl = res.verification_url;
        if (copyBtn) copyBtn.hidden = false;
      }
      setAuthMsg("正在自动检测扫码结果，请在手机端点击确认…");
      scheduleAuthPoll(res.retry_after_seconds || 3);
    } catch (e) {
      if (ph) ph.textContent = "加载失败";
      setAuthMsg("发起授权失败：" + e.message, "err");
      toast("发起官方 CLI 授权失败：" + e.message, "err", 6000);
    }
  }

  async function refreshQr() {
    if (!authAccountId) return;
    await openAuthModal(authAccountId, { force: true });
  }

  async function probeAccount(accountId) {
    const btn = evtBtn();
    await withBusy(btn, "实测中…", async () => {
      try {
        const res = await api(`/api/douyin/open-cli/accounts/${accountId}/probe`, { method: "POST" });
        probeResults.set(Number(accountId), res);
        if (res.ok) {
          toast("官方 CLI 实测通过 ✓ 可正常读取本账号作品与视频文案", "ok", 5000);
        } else {
          toast(`官方 CLI 探测未通过：${res.error || res.own_works_error || res.video_text_error || "请查看下方明细"}`, "err", 6500);
        }
        await load();
      } catch (e) {
        toast("探测失败：" + e.message, "err");
      }
    });
  }

  async function probeAllAuthorized() {
    if (batchProbeRunning || !state?.installed) return;
    const targets = sortAccountsForDisplay(Array.isArray(state.accounts) ? state.accounts : [])
      .filter(a => Boolean(a.cli_logged_in));
    if (!targets.length) {
      toast("当前没有已授权的抖音账号可检测", "err");
      return;
    }
    const btn = $("dy-cli-probe-all-btn");
    const origHtml = btn ? btn.innerHTML : "";
    batchProbeRunning = true;
    if (btn) btn.disabled = true;
    let okCount = 0;
    let failCount = 0;
    try {
      for (let i = 0; i < targets.length; i++) {
        const acc = targets[i];
        if (btn) btn.textContent = `实测中 ${i + 1}/${targets.length}…`;
        try {
          const res = await api(`/api/douyin/open-cli/accounts/${acc.id}/probe`, { method: "POST" });
          probeResults.set(Number(acc.id), res);
          if (res.ok) okCount++;
          else failCount++;
        } catch (e) {
          failCount++;
          probeResults.set(Number(acc.id), {
            ok: false,
            checks: [{ key: "error", label: "连通探测", ok: false, detail: e.message || "请求失败" }],
          });
        }
        if (state) {
          renderAccounts(Array.isArray(state.accounts) ? state.accounts : [], Boolean(state.installed), { preserveScroll: true });
        }
      }
      await load();
      if (failCount === 0) {
        toast(`全部实测通过 ✓ 共 ${okCount}/${targets.length} 个已授权账号接口正常`, "ok", 5000);
      } else {
        toast(`批量实测完成：${okCount} 个正常，${failCount} 个异常（请查看各卡片明细）`, "err", 6500);
      }
    } finally {
      batchProbeRunning = false;
      if (btn) {
        btn.innerHTML = origHtml;
        btn.disabled = !state?.installed;
      }
    }
  }

  async function logoutAccount(accountId) {
    if (!await uiConfirm({
      title: "退出官方 CLI 授权",
      message: "将退出并删除该账号本地独占的 douyin-open-cli 凭据目录（不影响主站/创作者浏览器登录态）。确认继续？",
      okText: "退出授权",
      danger: true,
    })) return;
    try {
      await api(`/api/douyin/open-cli/accounts/${accountId}/auth/logout`, { method: "POST" });
      probeResults.delete(Number(accountId));
      toast("已退出该账号的抖音官方 CLI 授权", "ok");
      await load();
      if (typeof refreshAccounts === "function") refreshAccounts();
      window.dispatchEvent(new Event("creatorhub:matrix:refresh"));
    } catch (e) {
      toast("退出失败：" + e.message, "err");
    }
  }

  return {
    load,
    save,
    reset,
    install,
    onMasterToggle,
    onSceneToggle,
    openAuthModal,
    closeAuthModal,
    copyVerificationUrl,
    checkAuthOnce,
    refreshQr,
    probeAccount,
    probeAllAuthorized,
    setAccountFilter,
    setAccountSearch,
    resetAccountFilters,
    logoutAccount,
  };
})();

globalThis.openDouyinCliSettings = openDouyinCliSettings;
globalThis.CreatorHubDouyinCli = CreatorHubDouyinCli;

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
  const rows = knownAccountPlatform
    ? SHARE_ACCOUNTS.filter(a => a.platform === platform)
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
    // 已识别为具体平台且只有一个可用账号时直接选中，图文下载无需用户再手选。
    const active = rows.filter(a => a.status !== "invalid");
    if (knownAccountPlatform && active.length === 1) sel.value = String(active[0].id);
  }
  csSyncAll();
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
  const labels = SHARE_LINKS.map((link, i) => `
    <label style="display:flex;align-items:flex-start;gap:8px;margin-top:8px;cursor:pointer">
      <input type="radio" name="sd-link" value="${i}" ${i === SHARE_LINK_INDEX ? "checked" : ""}
        onchange="setShareLinkIndex(this.value)" style="width:auto;margin-top:3px">
      <span><b>${esc(link.platform === "generic" ? "通用站点" : (PF_NAME[link.platform] || link.platform))}</b>
      · ${esc(link.host)}<br><code style="word-break:break-all">${esc(link.url)}</code></span>
    </label>`).join("");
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
  const text = $("sd-text").value.trim();
  if (!text) { if (!quiet) toast("请粘贴分享链接或完整分享文案", "err"); return null; }
  const btn = button || (quiet ? null : evtBtn());
  $("sd-msg").textContent = "正在清洗文案并识别链接…";
  const work = async () => {
    try {
      const result = await api("/api/share-download/links", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ share_text: text }),
      });
      SHARE_SOURCE = text;
      renderShareLinks(result.links);
      $("sd-msg").textContent = result.count ? `已自动识别 ${result.count} 条链接 ✓` : "未识别到链接";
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
    <td class="content-action-cell acttd"><div class="content-action-buttons"><button type="button" class="ghost sm content-icon-btn" onclick="openShareHistoryPreview(${Number(row.id)})" data-tip="站内预览" title="站内预览" aria-label="预览媒体">${ic("i-eye")}</button>${hasPath ? `<button type="button" class="ghost sm content-icon-btn" onclick="openMediaInHubForTranscript('share',${Number(row.id)})" data-tip="提取文案与AI拆解" title="提取文案与AI拆解" aria-label="提取文案">${ic("i-captions")}</button><button type="button" class="ghost sm content-icon-btn local-path-action reveal" onclick="revealShareHistoryPath(${Number(row.id)},this)" data-tip="在文件夹中显示" title="在文件夹中显示" aria-label="在文件夹中显示">${ic("i-folder")}</button>` : ""}<button type="button" class="ghost sm content-action-delete danger" onclick="deleteShareHistory(${Number(row.id)})" data-tip="删除记录" title="删除记录" aria-label="删除下载记录">${ic("i-trash")}</button></div></td>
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

// ─── 通知渠道 ───
const N_TEMPLATES = {
  bark: '{\n  "key": "你的Bark设备key",\n  "server": "https://api.day.app"\n}',
  dingtalk: '{\n  "webhook": "https://oapi.dingtalk.com/robot/send?access_token=xxx",\n  "secret": "加签密钥(可选)",\n  "keyword": "关键词(可选)"\n}',
  telegram: '{\n  "bot_token": "123:abc",\n  "chat_id": "你的chat_id"\n}',
};
function onTypeChange() {
  $("n-config").value = N_TEMPLATES[$("n-type").value] || "";
  setFieldError($("n-config"), "");
}
async function addChannel() {
  if (!validateNotificationConfig()) { $("n-msg").textContent = "请先修正渠道配置"; return; }
  let config;
  try { config = JSON.parse($("n-config").value || "{}"); }
  catch (e) { $("n-msg").textContent = "配置不是合法 JSON"; toast("配置不是合法 JSON", "err"); return; }
  $("n-msg").textContent = "添加中…";
  await withBusy(evtBtn(), "添加中", async () => {
  try {
    await api("/api/notifications", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: $("n-name").value.trim(), type: $("n-type").value, config }),
    });
    $("n-name").value = ""; $("n-msg").textContent = "已添加 ✓"; toast("通知渠道已添加", "ok");
    globalThis.CreatorHubWorkbench?.completed?.("notifications");
    refreshChannels();
  } catch (e) { $("n-msg").textContent = "失败: " + e.message; toast("添加失败:" + e.message, "err"); }
  });
}
async function refreshChannels() {
  const cs = await api("/api/notifications");
  CHANNELS = cs;
  $("n-table").querySelector("tbody").innerHTML = cs.map(c => `<tr>
    <td>${esc(c.name)} <span class="mut">${c.type}</span></td>
    <td><span class="pill ${c.enabled ? "active" : "invalid"}">${c.enabled ? "启用" : "停用"}</span></td>
    <td class="acttd">
      <button class="ghost sm" onclick="editChannel(${c.id})">编辑</button>
      <button class="ghost sm" onclick="testChannel(${c.id})">测试</button>
      <button class="ghost sm" onclick="toggleChannel(${c.id}, ${!c.enabled})">${c.enabled ? "停用" : "启用"}</button>
      <button class="ghost sm danger" onclick="delChannel(${c.id})">${ic("i-trash")}删除</button>
    </td></tr>`).join("") || empty(3, "还没有通知渠道", "i-bell", "配置 Bark、钉钉或 Telegram，接收新作品与评论提醒。", "notifications");
}
async function refreshWebhooks() {
  if (!$("wh-table")) return;
  try {
    const [subscriptions, events] = await Promise.all([
      api("/api/webhooks"), api("/api/webhook-events?limit=30"),
    ]);
    WEBHOOKS = subscriptions || [];
    $("wh-table").innerHTML = WEBHOOKS.map(row => `<tr>
      <td><b>${esc(row.name || "Webhook")}</b><div class="mut">${row.secret_configured ? "签名密钥已配置" : "未配置签名密钥"}</div></td>
      <td class="wrap" style="max-width:280px;word-break:break-all"><code title="${esc(row.url)}">${esc(row.url)}</code></td>
      <td>${(row.event_types || []).map(value => `<span class="meta-chip">${esc(value)}</span>`).join("")}</td>
      <td><span class="pill ${row.enabled ? "active" : "invalid"}">${row.enabled ? "启用" : "停用"}</span></td>
      <td class="acttd"><button class="ghost sm" onclick="editWebhook(${row.id})">编辑</button><button class="ghost sm" onclick="toggleWebhook(${row.id},${!row.enabled})">${row.enabled ? "停用" : "启用"}</button><button class="ghost sm danger" onclick="deleteWebhook(${row.id})">${ic("i-trash")}删除</button></td></tr>`).join("") || empty(5, "还没有 Webhook 订阅", "i-bolt", "添加订阅后，账号操作和业务变化会进入事件投递队列");
    const whSt = { delivered: "已投递", failed: "投递失败", pending: "待投递", sending: "投递中" };
    $("wh-event-table").innerHTML = (events || []).map(row => `<tr>
      <td><b>${esc(row.event_type)}</b></td><td>${esc([row.aggregate_type, row.aggregate_id].filter(Boolean).join(" / ") || "—")}</td>
      <td><span class="pill ${row.status === "delivered" ? "active" : row.status === "failed" ? "invalid" : "pending"}">${esc(whSt[row.status] || row.status)}</span>${row.last_error ? `<div class="mut" title="${esc(row.last_error)}">${esc(row.last_error.slice(0, 100))}</div>` : ""}</td>
      <td>${Number(row.delivered_count || 0)} 成功 / ${Number(row.attempts || 0)} 次</td><td>${collectionDate(row.created_at)}</td>
      <td class="acttd"><button class="ghost sm" onclick="dispatchWebhookEvent(${row.id})">${ic("i-play")}投递</button></td></tr>`).join("") || empty(6, "还没有事件", "i-inbox", "业务事件产生后会显示在这里");
  } catch (e) { toast("Webhook 事件中心加载失败：" + e.message, "err"); }
}
function cancelWebhookEdit() {
  WEBHOOK_EDIT_ID = 0;
  ["wh-name", "wh-url", "wh-secret"].forEach(id => { if ($(id)) $(id).value = ""; });
  if ($("wh-events")) $("wh-events").value = "*";
  $("wh-cancel").hidden = true; $("wh-save").lastChild.textContent = "添加订阅";
  $("wh-msg").textContent = "";
}
function editWebhook(id) {
  const row = WEBHOOKS.find(value => value.id === Number(id)); if (!row) return;
  WEBHOOK_EDIT_ID = row.id;
  $("wh-name").value = row.name || ""; $("wh-url").value = row.url || "";
  $("wh-events").value = (row.event_types || ["*"]).join(","); $("wh-secret").value = "";
  $("wh-cancel").hidden = false; $("wh-save").lastChild.textContent = "保存订阅";
  $("wh-url").focus();
}
async function saveWebhook() {
  const url = $("wh-url").value.trim();
  if (!url) { setFieldError($("wh-url"), "请填写接收地址"); return; }
  setFieldError($("wh-url"), "");
  const payload = { name: $("wh-name").value.trim(), url,
    event_types: parseCollectionKeywords($("wh-events").value) };
  const secret = $("wh-secret").value;
  if (!WEBHOOK_EDIT_ID || secret) payload.secret = secret;
  try {
    await api(WEBHOOK_EDIT_ID ? `/api/webhooks/${WEBHOOK_EDIT_ID}` : "/api/webhooks", {
      method: WEBHOOK_EDIT_ID ? "PATCH" : "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
    });
    toast(WEBHOOK_EDIT_ID ? "Webhook 订阅已更新" : "Webhook 订阅已添加", "ok");
    cancelWebhookEdit(); await refreshWebhooks();
  } catch (e) { $("wh-msg").textContent = "保存失败：" + e.message; }
}
async function toggleWebhook(id, enabled) {
  try { await api(`/api/webhooks/${id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ enabled }) }); await refreshWebhooks(); }
  catch (e) { toast("更新订阅失败：" + e.message, "err"); }
}
async function deleteWebhook(id) {
  if (!await uiConfirm({ title: "删除 Webhook 订阅", message: "历史事件仍会保留。", okText: "删除", danger: true })) return;
  try { await api(`/api/webhooks/${id}`, { method: "DELETE" }); if (WEBHOOK_EDIT_ID === id) cancelWebhookEdit(); await refreshWebhooks(); }
  catch (e) { toast("删除订阅失败：" + e.message, "err"); }
}
async function dispatchWebhookEvent(id) {
  try { const result = await api(`/api/webhook-events/${id}/dispatch`, { method: "POST" }); toast(result.ok ? "事件已投递" : "事件部分投递失败", result.ok ? "ok" : "err"); await refreshWebhooks(); }
  catch (e) { toast("事件投递失败：" + e.message, "err"); }
}
async function dispatchPendingWebhooks() {
  try { const result = await api("/api/webhook-events/dispatch-pending", { method: "POST" }); toast(result.ok ? "待处理事件已投递" : "部分事件投递失败", result.ok ? "ok" : "err"); await refreshWebhooks(); }
  catch (e) { toast("批量投递失败：" + e.message, "err"); }
}
async function editChannel(id, draft = null) {
  const c = CHANNELS.find(x => x.id === id); if (!c) return;
  const initial = draft || { name: c.name || "", raw: JSON.stringify(c.config || {}, null, 2) };
  const value = await new Promise(res => {
    _uiResolve = res; _uiCancelVal = null;
    _uiGetVal = () => ({
      name: $("ec-name").value.trim(),
      raw: $("ec-config").value.trim(),
    });
    $("ui-body").innerHTML = `
      <div><label class="field" for="ec-name">渠道名称</label>
        <input id="ec-name" value="${esc(initial.name)}" maxlength="60"></div>
      <div><label class="field" for="ec-config">配置 JSON</label>
        <textarea id="ec-config" rows="9" spellcheck="false" aria-describedby="ec-config-hint">${esc(initial.raw)}</textarea>
        <p id="ec-config-hint" class="mut">密钥以 ******** 显示。保留占位或省略字段即保留原值；填写新值则替换，填写空字符串或 null 才会清空。</p></div>`;
    _uiOpen("编辑通知渠道", `类型：${c.type} · 密钥不回传到页面。修改后可发送测试通知。`, {
      okText: "保存修改", wide: true, icon: "i-bell",
      submit: value => {
        let config;
        try { config = JSON.parse(value.raw || "{}"); }
        catch (_) { uiEditorError("配置不是合法 JSON，请修正后再保存", "ec-config"); }
        if (!config || Array.isArray(config) || typeof config !== "object") uiEditorError("请使用 JSON 对象填写配置", "ec-config");
        return api("/api/notifications/" + id, {
          method: "PUT", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name: value.name || c.type, config }),
        });
      },
    });
  });
  if (value === null) return;
  toast("通知渠道已更新", "ok"); refreshChannels();
}
async function testChannel(id) {
  const btn = event.target.closest("button"); btn.disabled = true; btn.textContent = "发送中…";
  try { const r = await api("/api/notifications/" + id + "/test", { method: "POST" }); btn.textContent = r.ok ? "成功 ✓" : "失败"; toast(r.ok ? "测试推送已发送" : "发送失败:" + (r.detail || ""), r.ok ? "ok" : "err"); }
  catch (e) { btn.textContent = "失败"; toast("发送失败:" + e.message, "err"); }
  setTimeout(() => { btn.disabled = false; btn.textContent = "测试"; }, 1500);
}
async function toggleChannel(id, enabled) { try { await api("/api/notifications/" + id, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ enabled }) }); refreshChannels(); } catch (e) { toast("操作失败:" + e.message, "err"); } }
async function delChannel(id) { if (await uiConfirm({ title: "删除渠道", message: "删除该通知渠道?", okText: "删除", danger: true })) { try { await api("/api/notifications/" + id, { method: "DELETE" }); toast("渠道已删除", "ok"); refreshChannels(); } catch (e) { toast("删除失败:" + e.message, "err"); } } }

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
function applyCollectionForm() {
  const downloadOn = !!($("col-download") && $("col-download").checked);
  const contentType = $("col-content-type")?.value || "all";
  const commentLimit = Number($("col-comment-limit")?.value ?? 20);
  const xhs = PLATFORM === "xhs";
  const channels = PLATFORM === "shipinhao";
  const tiktok = PLATFORM === "tiktok";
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
      ? "当前每作品评论上限为 0，已自动跳过二级评论"
      : `采集${platformName}当前可返回的回复`;
  }
  if ($("collection-create-title")) {
    $("collection-create-title").textContent = `新建${platformName}关键词采集`;
  }
  if ($("collection-create-sub")) $("collection-create-sub").textContent = channels
    ? "通过微信原生 Finder 协议按关键词搜索作品、解密视频并拉取评论线程"
    : xhs || PLATFORM === "rednote"
    ? "按关键词批量搜索笔记并抓取评论"
    : tiktok
    ? "通过离线签名 API 按关键词批量搜索 TikTok 视频并抓取评论"
    : PLATFORM === "bilibili"
    ? "通过离线 WBI 签名接口按关键词批量搜索视频并抓取评论"
    : PLATFORM === "instagram"
    ? "通过 Instagram 双栈协议按关键词/话题批量搜索帖子并抓取评论"
    : PLATFORM === "twitter"
    ? "通过 Twitter 混合协议按关键词搜索推文并采集回复线程"
    : PLATFORM === "facebook"
    ? "通过 Facebook 协议/隔离浏览器按关键词搜索帖子并采集评论"
    : PLATFORM === "youtube"
    ? "通过 YouTube SSR + Innertube 协议按关键词批量搜索视频并抓取评论，下载自动无损合流"
    : "按关键词批量搜索视频并抓取评论";
  if ($("nav-collections-label")) $("nav-collections-label").textContent = "关键词采集";
  if ($("col-content-limit-label")) $("col-content-limit-label").textContent = "每词作品上限";
  if ($("col-page-limit-label")) $("col-page-limit-label").innerHTML = '每词采集深度 <span class="field-scope">1–40 页</span>';
  if ($("col-page-help")) $("col-page-help").textContent = channels
    ? "一页对应一次微信原生 Finder 关键词搜索翻页请求。"
    : (xhs || PLATFORM === "rednote") ? "一页对应一次搜索结果下滑或接口翻页。"
    : PLATFORM === "bilibili" ? "一页对应一次 WBI 搜索接口翻页。"
    : PLATFORM === "instagram" ? "一页对应一次 tags/sections 搜索接口翻页。"
    : PLATFORM === "twitter" ? "一页对应一次 SearchTimeline 翻页。"
    : PLATFORM === "facebook" ? "一页对应一次 Facebook 关键词搜索分页。"
    : PLATFORM === "youtube" ? "一页对应一次 Innertube 搜索翻页请求。"
    : "一页对应一次搜索结果下滑。";
  if ($("collection-callout-title")) $("collection-callout-title").textContent = channels
    ? "连接本机已登录微信即可按关键词搜索、抓评论与解密下载（无需网页账号）"
    : "作品上限、采集深度和停止条件任一满足即结束";
  if ($("collection-callout-copy")) $("collection-callout-copy").textContent = channels
    ? "视频号关键词搜索直接走「设置 → 视频号微信通道」一键连接的本机微信，无需登录创作者助手；如需追踪创作者主页请前往「主页作品监控」，查看自有作品请前往「数据与私信」。"
    : tiktok
    ? "TikTok 当前默认 native：关键词、评论和二级回复均由离线签名 API 直连，全程不打开浏览器；只有在设置中手动选择 auto/browser 才会使用页面。持续追踪博主请前往「主页作品监控」。"
    : PLATFORM === "bilibili"
    ? "哔哩哔哩默认使用离线 WBI 签名 API 直连搜索视频、抓取主评论与楼中楼回复，并携带 Referer 下载渐进式 MP4 媒体；持续追踪 UP 主请前往「主页作品监控」。"
    : PLATFORM === "instagram"
    ? "Instagram 默认使用 Mobile v1 / Web API 直连搜索标签与关键词、抓取评论与回复，并按序号保存单帖或混合轮播原图/视频；持续追踪创作者请前往「主页作品监控」。"
    : PLATFORM === "twitter"
    ? "Twitter 默认结合轻量 Syndication/REST 与独立浏览器拦截 GraphQL 时间线，支持关键词搜索与回复线程采集，并自动选取最高码率 MP4 与 ?name=orig 原图下载；持续追踪创作者请前往「主页作品监控」。"
    : PLATFORM === "facebook"
    ? "Facebook 采用 SSR/RelayModern 协议优先与独立隔离浏览器回退，支持关键词帖子搜索与评论抓取；纯文字帖子将自动标记跳过媒体下载。持续追踪主页/群组请前往「主页作品监控」。"
    : PLATFORM === "youtube"
    ? "YouTube 优先通过 SSR ytInitialData 与 Innertube Web (/youtubei/v1/*) 协议批量采集关键词视频及评论区，勾选下载后使用 yt-dlp + 内置 FFmpeg 无损合流保存 MP4；持续追踪频道请前往「主页作品监控」。"
    : xhs || PLATFORM === "rednote"
    ? `${platformName}关键词采集复用所选账号的可见浏览器或 API 读取模式；最新、类型、时间和数据门槛会在入库前复核；持续追踪博主请前往「主页作品监控」。`
    : PLATFORM === "kuaishou"
      ? "快手关键词采集复用所选账号的登录浏览器，拦截页面签名后的搜索和评论响应；类型、时间和数据门槛会在入库前复核；持续追踪博主请前往「主页作品监控」。"
      : "抖音关键词采集优先按全局读取模式执行，平台筛选后会在本地复核类型、时间和数据门槛；任务串行执行，可随时取消，已入库结果会保留。";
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
  let valid = true;
  valid = setFieldError($("col-keywords"), !keywords.length ? "请至少填写一个关键词" : keywords.length > 20 ? "单个任务最多 20 个关键词" : "") && valid;
  valid = requiresAccount
    ? setFieldError($("col-account"), !accountId ? "请选择一个已登录账号" : "") && valid
    : setFieldError($("col-account"), "") && valid;
  valid = setFieldError($("col-content-limit"), contentLimit < 1 || contentLimit > 100 ? "请输入 1–100" : "") && valid;
  valid = setFieldError($("col-comment-limit"), commentLimit < 0 || commentLimit > 200 ? "请输入 0–200" : "") && valid;
  valid = setFieldError($("col-page-limit"), pageLimit < 1 || pageLimit > 40 ? "请输入 1–40" : "") && valid;
  valid = setFieldError($("col-stagnant-pages"), stagnantPages < 1 || stagnantPages > 8 ? "请输入 1–8" : "") && valid;
  valid = setFieldError($("col-min-likes"), minLikes < 0 ? "请输入非负整数" : "") && valid;
  valid = setFieldError($("col-min-comments"), minComments < 0 ? "请输入非负整数" : "") && valid;
  if (!valid) {
    const form = $("col-keywords").closest(".card");
    const first = form?.querySelector('[aria-invalid="true"]');
    if (first) first.focus();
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
          video_quality: QUALITY_PLATFORMS.includes(PLATFORM) ? ($("col-quality").value || "highest") : "highest",
          download_dir: $("col-download").checked ? $("col-download-dir").value.trim() : "",
        }),
      });
      $("col-create-msg").textContent = `任务 #${job.id} 已进入队列`;
      $("col-keywords").value = "";
      if ($("col-dl-keywords")) $("col-dl-keywords").value = "";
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
  const accounts = _preferCrawlAccounts(ACCOUNTS.filter(a => a.platform === job.platform && a.status !== "invalid" && a.has_storage));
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
      <div class="form-field" id="ecol-dir-wrap" style="display:${initial.download_media ? "" : "none"}"><label for="ecol-download-dir">下载目录（可选）</label><input id="ecol-download-dir" value="${esc(initial.download_dir)}" placeholder="留空使用默认目录"></div>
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
  const downloadClass = fileExists ? "done" : (!isTextOnly && item.download_status === "failed") ? "failed" : "skipped";
  const downloadLabel = fileExists ? "已下载" : isTextOnly ? "纯文字帖" : item.download_status === "failed" ? "下载失败" : item.download_status === "done" ? "文件缺失" : "未下载";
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
        ${(fileExists || isTextOnly) ? `<button type="button" class="ghost sm" onclick="openMediaInHubForTranscript('collection',${item.id})">${ic("i-captions")}提文案</button>` : ""}
        ${fileExists ? `<button type="button" class="ghost sm" onclick="openCollectionFile(${item.job_id},${item.id},this)">${ic("i-external")}打开文件</button>` : (!isTextOnly ? `<button type="button" class="ghost sm" onclick="downloadCollectionContent(${item.job_id},${item.id},this)">${ic("i-download")}${item.download_status === "failed" ? "重试下载" : "下载媒体"}</button>` : "")}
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
async function downloadCollectionContent(jobId, contentId, button) {
  await withBusy(button, "下载中", async () => {
    try {
      const r = await api(`/api/collections/${jobId}/contents/${contentId}/download`, { method: "POST" });
      if (!r || !r.ok) throw new Error((r && r.error) || "下载未完成");
      toast("媒体下载完成", "ok");
      COLLECTION_RENDERED_SIG = "";
      await loadCollectionContents(COLLECTION_PAGE, true);
    } catch (e) {
      toast("下载失败：" + e.message, "err", 7000);
    }
  });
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
async function loadCollectionContents(page = COLLECTION_PAGE, quiet = false) {
  if (!COLLECTION_JOB_ID) return;
  const targetJobId = COLLECTION_JOB_ID;
  COLLECTION_PAGE = Math.max(1, Number(page) || 1);
  const q = ($("col-result-search")?.value || "").trim();
  const dlStatus = ($("col-result-status")?.value || "").trim();
  const isCurrent = beginViewRequest("collection-contents", () => `${COLLECTION_JOB_ID}:${COLLECTION_PAGE}:${q}:${dlStatus}`);
  const body = $("collection-content-list");
  if (!quiet) setHtmlIfChanged(body, collectionResultSkeleton(4));
  try {
    const params = new URLSearchParams({ page: String(COLLECTION_PAGE), page_size: "20" });
    if (q) params.set("q", q);
    if (dlStatus) params.set("download_status", dlStatus);
    const result = await api(`/api/collections/${targetJobId}/contents?${params.toString()}`);
    if (!isCurrent()) return;
    COLLECTION_PAGE = result.page;
    COLLECTION_PAGE_ITEMS = Array.isArray(result.items) ? result.items : [];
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
    const pager = $("collection-pager");
    setHtmlIfChanged(pager, `<button class="ghost sm" onclick="loadCollectionContents(${result.page - 1})"${result.page <= 1 ? " disabled" : ""}>${ic("i-prev")}上一页</button><span class="mut">第 ${result.page} / ${result.pages} 页 · 共 ${fmtNum(result.total)} 条</span><button class="ghost sm" onclick="loadCollectionContents(${result.page + 1})"${result.page >= result.pages ? " disabled" : ""}>下一页${ic("i-next")}</button>`);
    pager.hidden = result.pages <= 1;
  } catch (e) {
    if (!isCurrent()) return;
    COLLECTION_RENDERED_SIG = "";
    setHtmlIfChanged(body, collectionEmpty("结果加载失败", e.message));
    $("collection-result-count").textContent = "";
  }
}
function collectionCommentParams({ exportMode = false } = {}) {
  const params = new URLSearchParams();
  const scope = $("collection-comments-scope");
  const contentId = scope ? String(scope.value || "") : String(COLLECTION_COMMENT_CONTENT_ID || "");
  const q = $("collection-comments-q")?.value.trim() || "";
  const region = $("collection-comments-region")?.value.trim() || "";
  const secUid = $("collection-comments-secuid")?.value.trim() || "";
  const dedupe = Boolean($("collection-comments-dedupe")?.checked);
  if (contentId) params.set("content_id", contentId);
  if (q) params.set("q", q);
  if (region) params.set("ip_label", region);
  if (secUid) params.set("user_sec_uid", secUid);
  if (dedupe) params.set("dedupe_users", "true");
  if (!exportMode) {
    params.set("paginate", "true");
    params.set("page", String(COLLECTION_COMMENT_PAGE));
    params.set("page_size", "40");
  }
  return params;
}
function collectionCommentMarkup(comment) {
  const source = [comment.source_keyword ? `#${comment.source_keyword}` : "", comment.source_desc || ""]
    .filter(Boolean).join(" · ");
  return `<article class="collection-comment"><div class="collection-comment-head"><div><b>${esc(comment.user_nickname || "匿名用户")}</b>${comment.ip_label ? ` · ${esc(comment.ip_label)}` : ""}${comment.user_sec_uid ? `<div class="comment-user-sec" title="${esc(comment.user_sec_uid)}">sec_uid: ${esc(comment.user_sec_uid)}</div>` : ""}${source ? `<div class="collection-comment-source">${esc(source)}</div>` : ""}</div><span>${fmtTime(comment.create_time)} · ${fmtNum(comment.like_count)} 赞${comment.reply_to ? " · 回复" : ""}</span></div><p>${esc(comment.text || "（空评论）")}</p></article>`;
}
async function loadCollectionComments(page = COLLECTION_COMMENT_PAGE) {
  const modal = $("collection-comments-modal");
  const list = $("collection-comments-list");
  if (!modal || !list || !COLLECTION_JOB_ID) return;
  COLLECTION_COMMENT_PAGE = Math.max(1, Number(page) || 1);
  const request = ++COLLECTION_COMMENT_REQUEST;
  list.innerHTML = `<div class="empty"><div class="empty-t">加载中…</div></div>`;
  try {
    const result = await api(`/api/collections/${COLLECTION_JOB_ID}/comments?${collectionCommentParams().toString()}`);
    if (request !== COLLECTION_COMMENT_REQUEST || modal.style.display === "none") return;
    const payload = Array.isArray(result)
      ? { items: result, total: result.length, page: 1, pages: 1, has_prev: false, has_next: false }
      : result;
    COLLECTION_COMMENT_PAGE = Number(payload.page || 1);
    $("collection-comments-count").textContent = `共 ${fmtNum(payload.total || 0)} 条符合条件的评论`;
    list.innerHTML = (payload.items || []).map(collectionCommentMarkup).join("") || `<div class="empty"><div class="empty-t">没有符合条件的评论</div><div class="empty-sub">调整筛选条件后重试</div></div>`;
    const pager = $("collection-comments-pager");
    if (pager) {
      pager.hidden = Number(payload.pages || 1) <= 1;
      pager.innerHTML = `<button type="button" class="ghost sm" onclick="loadCollectionComments(${Math.max(1, Number(payload.page || 1) - 1)})"${payload.has_prev ? "" : " disabled"}>${ic("i-prev")}上一页</button><span class="mut">第 ${payload.page || 1} / ${payload.pages || 1} 页</span><button type="button" class="ghost sm" onclick="loadCollectionComments(${Number(payload.page || 1) + 1})"${payload.has_next ? "" : " disabled"}>下一页${ic("i-next")}</button>`;
    }
  } catch (e) {
    if (request !== COLLECTION_COMMENT_REQUEST) return;
    list.innerHTML = `<div class="empty"><div class="empty-t">加载失败</div><div class="empty-sub">${esc(e.message)}</div></div>`;
  }
}
function scheduleCollectionCommentFilter() {
  const scope = $("collection-comments-scope");
  COLLECTION_COMMENT_CONTENT_ID = Number(scope?.value || 0);
  COLLECTION_COMMENT_PAGE = 1;
  clearTimeout(COLLECTION_COMMENT_TIMER);
  COLLECTION_COMMENT_TIMER = setTimeout(() => loadCollectionComments(1), 220);
}
function resetCollectionCommentFilters({ reload = true } = {}) {
  ["collection-comments-q", "collection-comments-region", "collection-comments-secuid"].forEach(id => { const el = $(id); if (el) el.value = ""; });
  const dedupe = $("collection-comments-dedupe");
  if (dedupe) dedupe.checked = false;
  const scope = $("collection-comments-scope");
  if (scope) scope.value = String(COLLECTION_COMMENT_CONTENT_ID || "");
  COLLECTION_COMMENT_PAGE = 1;
  if (reload) loadCollectionComments(1);
}
async function showCollectionComments(contentId) {
  const modal = $("collection-comments-modal");
  const scope = $("collection-comments-scope");
  COLLECTION_COMMENT_CONTENT_ID = Number(contentId) || 0;
  if (scope) {
    scope.innerHTML = `<option value="">全部作品</option><option value="${COLLECTION_COMMENT_CONTENT_ID}">当前作品 #${COLLECTION_COMMENT_CONTENT_ID}</option>`;
    scope.value = String(COLLECTION_COMMENT_CONTENT_ID || "");
  }
  resetCollectionCommentFilters({ reload: false });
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

// 13-monitors-contents.js — 主页作品监控目标管理、已捕获内容库检索、批量操作与本地文件定位。
async function addMonitor() {
  const btn = evtBtn() || document.querySelector('button[onclick="addMonitor()"]');
  if (btn?.disabled) return;
  await withBusy(btn, "识别中", async () => {
  const normalizedTarget = await normalizeMonitorTarget(null, { quiet: true, toastErrors: true });
  if (normalizedTarget === null) return;
  const url_or_secuid = $("t-url").value.trim();
  if (!url_or_secuid) { toast("请输入创作者主页链接 / 短链 / ID", "err"); return; }
  if (MONITOR_ACCOUNT_REQUIRED.includes(PLATFORM) && !$("t-acc").value) {
    const platformName = PF_NAME[PLATFORM] || "当前平台";
    const available = ACCOUNTS.filter(a => a.status === "active" && (a.has_storage || a.has_creator));
    if (!available.length) { toast(`请先在「账号矩阵」里完成${platformName}登录`, "err"); switchTab("accounts"); return; }
    toast(`${platformName}主页作品监控必须选择一个已登录账号`, "err"); return;
  }
  const downloadMode = $("t-download").value;
  $("add-msg").textContent = "解析中…";
  await withBusy(btn, "解析中", async () => {
    try {
      await api("/api/monitors", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          url_or_secuid, platform: PLATFORM, target_kind: "creator",
          account_id: PLATFORM === "shipinhao" ? null : ($("t-acc").value ? +$("t-acc").value : null),
          interval_seconds: monitorIntervalSeconds("t-interval"),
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
          alias: $("t-alias").value.trim(), group_name: getMetaValue("t-group").trim(),
          tags: parseTags(getMetaValue("t-tags")),
        }),
      });
      ["t-url", "t-dir", "t-alias", "t-dl-keywords"].forEach(id => { if ($(id)) $(id).value = ""; });
      setMetaValue("t-group", ""); setMetaValue("t-tags", "");
      resetMonitorTargetState();
      $("add-msg").textContent = "已添加 ✓";
      toast("已开始主页作品监控", "ok");
      globalThis.CreatorHubWorkbench?.completed?.("monitors");
    } catch (e) { $("add-msg").textContent = "失败: " + e.message; toast("添加失败:" + e.message, "err"); }
  });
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
function monitorIntervalOptions(current, allowGlobal = false) {
  const choices = [1, 5, 10, 15, 30, 60, 300, 600, 1800, 3600, 21600, 86400]
    .map(seconds => [seconds, `每 ${monitorIntervalText(seconds)}`]);
  if (allowGlobal) choices.unshift([0, "跟随全局设置"]);
  const selected = choices.some(([seconds]) => seconds === Number(current)) ? String(current) : "custom";
  choices.push(["custom", "自定义…"]);
  return choices.map(([value, label]) =>
    `<option value="${value}"${String(value) === selected ? " selected" : ""}>${esc(label)}</option>`).join("");
}
function setupMonitorInterval(id, seconds, allowGlobal = false) {
  const select = $(id);
  select.innerHTML = monitorIntervalOptions(seconds, allowGlobal);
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
function monitorIntervalSeconds(id) {
  const select = $(id), custom = select.value === "custom";
  const input = custom ? $(id + "-amount") : select;
  const raw = input.value.trim();
  const scale = custom ? Number($(id + "-unit").value) : 1;
  const seconds = Number(raw) * scale, rounded = Math.round(seconds);
  if (!custom && raw === "0" && select.dataset.allowGlobalInterval === "true") return 0;
  if (!raw || ![1, 60].includes(scale) || !Number.isFinite(seconds)
      || rounded < 1 || rounded > 86400 || Math.abs(seconds - rounded) > 1e-6) {
    const message = "请输入 1–86400 秒的间隔，换算后须为整秒";
    setFieldError(input, message); input.focus();
    uiEditorError(message, input.id);
  }
  setFieldError(input, "");
  return rounded;
}
async function editMonitor(id) {
  const item = monitorById(id); if (!item) return;
  const accounts = _preferCrawlAccounts(ACCOUNTS.filter(a => a.platform === item.platform && a.status !== "invalid"));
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
          <input id="em-dir" value="${esc(item.download_dir || "")}" placeholder="留空跟随全局默认"></div>
      </fieldset>`;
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
function monRow(t) {
  const isLegacyKeyword = (t.target_kind || "creator") !== "creator";
  const plainLabel = isLegacyKeyword
    ? `#${t.keyword || ""}` : (t.nickname || (t.sec_uid || "").slice(0, 12));
  const label = isLegacyKeyword
    ? `<span class="ic-text">${ic("i-hash")}${esc(t.keyword)}</span> <span class="pill q bare" title="关键词监控已下线，仅保留历史记录查看与删除；按词搜索请使用关键词采集">历史关键词(已下线)</span>`
    : esc(t.nickname || (t.sec_uid || "").slice(0, 12));
  const acc = ACCOUNTS.find(a => a.id === t.account_id);
  const accRequired = MONITOR_ACCOUNT_REQUIRED.includes(t.platform);
  const accTag = t.platform === "shipinhao"
    ? `<div class="mut" style="font-size:11px;margin-top:2px">${acc ? `通道：本机微信客户端（附账号:${esc(acc.nickname)}）` : "通道：本机微信客户端"}</div>`
    : acc
    ? `<div class="mut" style="font-size:11px;margin-top:2px">账号:${esc(acc.nickname)}</div>`
    : accRequired
    ? `<div class="ic-text" style="font-size:11px;margin-top:2px;color:var(--danger)">${ic("i-info")}未绑定账号</div>`
    : `<div class="mut" style="font-size:11px;margin-top:2px">匿名抓取（未绑号）</div>`;
  const downloadLabel = t.download_enabled === false ? "仅记录"
    : ({ all: "全部下载", video: "仅视频", images: "仅图集" }[t.media_filter] || "全部下载");
  const showQualityPill = QUALITY_PLATFORMS.includes(t.platform) && t.download_enabled !== false && t.media_filter !== "images";
  const selected = selMon.has(t.id);
  return `<tr${selected ? ' class="is-selected"' : ""}>
    <td class="task-check-cell"><label class="task-selection" title="选择此主页作品监控"><input type="checkbox" data-id="${t.id}" aria-label="选择主页作品监控 ${esc(plainLabel)}" onchange="monToggleOne(${t.id}, this.checked)"${selected ? " checked" : ""}></label></td>
    <td><div class="user-cell">${t.avatar ? `<img class="avatar" src="${esc(safeMediaUrl(t.avatar))}" alt="" referrerpolicy="no-referrer">` : `<span class="wb-avatar-fallback" style="width:30px;height:30px;flex:0 0 30px;font-size:13px;border-radius:50%" aria-hidden="true">${esc((plainLabel || "监").replace(/^#/, "").slice(0, 1))}</span>`}<div><span title="${esc(plainLabel)}">${label}</span>${t.alias ? `<div class="alias-line" title="${esc(t.alias)}">${esc(t.alias)}</div>` : ""}${accTag}</div></div></td>
    <td>${metaChips(t)}</td>
    <td class="num"><button type="button" class="ghost sm monitor-record-link" data-monitor-records="${t.id}" onclick="showMonitorRecords(${t.id})">查看记录 <span>${t.content_count || 0}</span></button></td>
    <td class="num">${monitorIntervalText(t.interval_seconds)}</td>
    <td class="wrap" style="max-width:240px">
      <div style="display:flex;gap:4px;flex-wrap:wrap;align-items:center"><span class="pill q bare">${downloadLabel}</span>${showQualityPill ? `<span class="pill q bare">${QMAP[t.video_quality] || "默认画质"}</span>` : ""}${monitorStrategySummary(t)}</div>
      ${t.download_dir ? `<div class="mut" title="${esc(t.download_dir)}" style="font-size:11px;margin-top:3px;max-width:210px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">目录：${esc(t.download_dir)}</div>` : ""}</td>
    <td class="mut">${t.last_scan_at ? new Date(t.last_scan_at + "Z").toLocaleString() : "—"}${t.last_error ? ` <span class="warn-ic" title="${esc(t.last_error)}">${ic("i-info")}</span>` : ""}${isLegacyKeyword ? "" : autoRunHint(t.next_auto_run_at)}</td>
    <td><span class="pill ${isLegacyKeyword ? "paused" : (t.enabled ? "active" : "paused")}">${isLegacyKeyword ? "已下线" : (t.enabled ? "监控中" : "已暂停")}</span></td>
    <td class="acttd">
      ${isLegacyKeyword ? "" : `<button class="ghost sm" onclick="runNow(${t.id})">立即抓取</button>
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
  if ($("mon-filter-count")) $("mon-filter-count").textContent = `显示 ${rows.length} / ${MONITORS.length}`;
  $("mon-table").innerHTML = rows.map(monRow).join("")
    || empty(9, "没有匹配的监控", "i-target", MONITORS.length ? "调整分组、标签或搜索条件" : "添加目标后，在这里查看采集进度。", MONITORS.length ? "" : "monitors");
  updateMonSelBar();
}
async function refreshMonitors() {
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
    return;
  }
  if (task.category === "monitor_download" && typeof CURRENT_TAB !== "undefined" && CURRENT_TAB === "monitors") {
    const recId = Number(task.extra?.record_id || String(task.task_key || "").split(":")[2] || 0);
    if (!recId) return;
    syncInlineDownloadPill(recId, task.status);
    document.querySelectorAll(`[data-dl-prog="${recId}"]`).forEach(slot => {
      slot.innerHTML = renderInlineDownloadProgHtml(recId, ["queued", "running"].includes(task.status) ? "downloading" : "", task);
    });
    if (["completed", "failed", "canceled"].includes(task.status)) {
      scheduleLiveContentsRefresh(450);
    }
  }
});
async function runNow(id) {
  const btn = evtBtn();
  await withBusy(btn, "发起中", async () => {
    try {
      const r = await api("/api/monitors/" + id + "/run-now?async_mode=true", { method: "POST" });
      if (r.async && r.queued) {
        if (r.task_key) _WATCHED_MONITOR_SCANS.add(r.task_key);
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
    } catch (e) { toast("抓取失败:" + e.message, "err"); }
  });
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
  if (!await uiConfirm({ title: "批量删除评论", message: `删除选中的 ${selComment.size} 条评论?`, okText: "删除", danger: true })) return;
  try { const r = await api("/api/comments/batch-delete", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ids: [...selComment] }) }); toast(`已删除 ${r.deleted} 条评论`, "ok"); selComment.clear(); refreshComments(); }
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
  if ($("content-page-size")) $("content-page-size").value = String(pageSize);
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
  pager.hidden = total <= pageSize;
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
  await withBusy(btn, "重试中", async () => {
    try {
      const result = await api("/api/contents/" + id + "/retry-download", { method: "POST" });
      if (!result.ok) throw new Error(result.error || "下载未完成");
      toast("重试成功，作品已下载", "ok");
    } catch (e) { toast("重试失败:" + e.message, "err", 7000); }
  });
  await refreshContents();
}
async function delContent(id) {
  if (!await uiConfirm({ title: "删除作品", message: "删除这条作品记录及其已下载的本地文件?", okText: "删除", danger: true })) return;
  try { const r = await api("/api/contents/" + id + "?with_file=true", { method: "DELETE" }); toast(`已删除(清理 ${r.files_removed} 个文件)`, "ok"); refreshContents(); }
  catch (e) { toast("删除失败:" + e.message, "err"); }
}

// 13b-transcripts.js — 全平台视频/图文内容文案提取极简配置向导与跨页面一键提取联动。
let TR_SETTINGS_STATE = null;
let TR_ALL_PRESETS = [];
let TR_CUSTOM_PRESETS = [];
let TR_CHANNELS_STATE = { active_channel_id: "default", channels: [] };
let TR_ACTIVE_SCENE = "no_asr"; // no_asr | siliconflow | local | custom_asr

const TR_ASR_QUICK_PRESETS = {
  siliconflow: {
    base_url: "https://api.siliconflow.cn/v1",
    model: "FunAudioLLM/SenseVoiceSmall",
    hint: "已选「硅基流动 SenseVoice」，粘贴硅基流动 API Key 保存即可",
  },
  groq: {
    base_url: "https://api.groq.com/openai/v1",
    model: "whisper-large-v3-turbo",
    hint: "已填入 Groq Whisper（如在国内网络环境，已在高级选项自动切为跟随系统代理）",
  },
  openai: {
    base_url: "https://api.openai.com/v1",
    model: "gpt-4o-mini-transcribe",
    hint: "已填入 OpenAI 官方语音转写接口，请填写 OpenAI API Key",
  },
  local: {
    base_url: "http://127.0.0.1:8000/v1",
    model: "Systran/faster-whisper-small",
    hint: "已切为本地离线服务模式（无需填写 API Key）",
  },
};

function openTranscriptSettingsSection() {
  if (typeof switchTab === "function") switchTab("settings", true);
  globalThis.CreatorHubWorkbench?.showSection?.("settings", "transcript");
}
window.openTranscriptSettingsSection = openTranscriptSettingsSection;

function openMediaInHubForTranscript(sourceKind, sourceId, { autoExtract = true, presetId = "" } = {}) {
  const sid = Number(sourceId || 0);
  if (!sourceKind || !sid) return;
  const target = {
    uid: `${sourceKind}:${sid}`,
    source_kind: sourceKind,
    id: sid,
    autoExtract: Boolean(autoExtract),
    preset_id: presetId || "",
    keepSelection: true,
  };
  window.__chMediaPreset = target;
  if (typeof switchTab === "function") switchTab("media-hub", true);
  setTimeout(() => {
    window.dispatchEvent(new CustomEvent("creatorhub:media-select", { detail: target }));
  }, 60);
}
window.openMediaInHubForTranscript = openMediaInHubForTranscript;

async function batchExtractFromModule(sourceKind, idsIterable) {
  const ids = [...(idsIterable || [])].map(Number).filter(n => n > 0);
  if (!ids.length) {
    toast("请先勾选至少 1 条记录", "info");
    return;
  }
  if (!TR_ALL_PRESETS.length) {
    await loadTranscriptSettings().catch(() => {});
  }
  const presets = TR_ALL_PRESETS.length
    ? TR_ALL_PRESETS
    : [
        { id: "clean_copy", name: "口播精校纯文案" },
        { id: "viral_breakdown", name: "爆款结构拆解" },
        { id: "storyboard_script", name: "分镜逐字脚本表" },
        { id: "cross_platform_rewrite", name: "跨平台二创改写" },
      ];
  const chosenPreset = await uiSelect({
    title: `批量提取文案与 AI 拆解（共 ${ids.length} 条）`,
    hint: "系统优先直读原生字幕（0成本），相同视频自动复用缓存；提交后可在右上角「活动中心」查看实时进度。",
    value: TR_SETTINGS_STATE?.default_preset_id || "clean_copy",
    options: presets.map(p => ({ value: p.id, label: p.name })),
  });
  if (!chosenPreset) return;

  const btn = evtBtn();
  await withBusy(btn, "入队中", async () => {
    try {
      const res = await api("/api/transcripts/batch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          items: ids.map(id => ({ source_kind: sourceKind, source_id: id })),
          preset_id: chosenPreset,
        }),
      });
      toast(
        `已加入批量文案提取队列（共 ${res.batch?.total_count || ids.length} 条），可在顶栏「活动中心」查看进度或前往「汇总预览库」审阅`,
        "ok",
        5500
      );
    } catch (e) {
      toast("批量提取提交失败：" + e.message, "err", 6500);
    }
  });
}
window.batchExtractFromModule = batchExtractFromModule;

// ─────────────────── 场景卡片判定与极简联动 ───────────────────

function inferTrSceneFromSettings(s) {
  if (!s) return "no_asr";
  if (s.asr_mode === "subtitle_only") return "no_asr";
  if (s.asr_mode === "multimodal_audio") return "custom_asr";
  if (s.asr_source === "channel") return "custom_asr";
  const base = String(s.asr_base_url || "").trim().toLowerCase();
  if (!base) return "no_asr";
  if (base.includes("siliconflow.cn")) return "siliconflow";
  if (base.includes("127.0.0.1") || base.includes("localhost")) return "local";
  return "custom_asr";
}

function renderTrSceneCards() {
  document.querySelectorAll("[data-tr-scene]").forEach(btn => {
    const active = btn.dataset.trScene === TR_ACTIVE_SCENE;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-checked", active ? "true" : "false");
  });
  if ($("tr-scene-no-asr-note")) $("tr-scene-no-asr-note").hidden = TR_ACTIVE_SCENE !== "no_asr";
  if ($("tr-scene-sf-box")) $("tr-scene-sf-box").hidden = TR_ACTIVE_SCENE !== "siliconflow";
  if ($("tr-scene-local-box")) $("tr-scene-local-box").hidden = TR_ACTIVE_SCENE !== "local";
  if ($("tr-scene-custom-box")) $("tr-scene-custom-box").hidden = TR_ACTIVE_SCENE !== "custom_asr";
}

function maybePrepareAsrKeyChange(nextBaseUrl) {
  const savedBase = String(TR_SETTINGS_STATE?.asr_base_url || "").trim();
  if (TR_SETTINGS_STATE?.asr_api_key_set && savedBase && savedBase !== String(nextBaseUrl || "").trim()) {
    if ($("tr-clear-asr-key")) $("tr-clear-asr-key").checked = true;
  }
}

function selectTrQuickScene(scene) {
  TR_ACTIVE_SCENE = scene;
  if (scene === "no_asr") {
    if ($("tr-asr-mode")) $("tr-asr-mode").value = "subtitle_only";
    if ($("tr-asr-source")) $("tr-asr-source").value = "custom";
  } else if (scene === "siliconflow") {
    const sfBase = TR_ASR_QUICK_PRESETS.siliconflow.base_url;
    maybePrepareAsrKeyChange(sfBase);
    if ($("tr-asr-mode")) $("tr-asr-mode").value = "openai_whisper";
    if ($("tr-asr-source")) $("tr-asr-source").value = "custom";
    if ($("tr-asr-base")) $("tr-asr-base").value = sfBase;
    if ($("tr-asr-model")) $("tr-asr-model").value = TR_ASR_QUICK_PRESETS.siliconflow.model;
    if ($("tr-sf-key") && $("tr-asr-key")) $("tr-sf-key").value = $("tr-asr-key").value;
    if (TR_SETTINGS_STATE?.system_proxy_detected && $("tr-proxy-mode") && $("tr-proxy-mode").value === "direct") {
      $("tr-proxy-mode").value = "system";
      onTrProxyModeChange();
    }
  } else if (scene === "local") {
    const locBase = ($("tr-local-base")?.value || "").trim() || TR_ASR_QUICK_PRESETS.local.base_url;
    const locModel = ($("tr-local-model")?.value || "").trim() || TR_ASR_QUICK_PRESETS.local.model;
    maybePrepareAsrKeyChange(locBase);
    if ($("tr-asr-mode")) $("tr-asr-mode").value = "openai_whisper";
    if ($("tr-asr-source")) $("tr-asr-source").value = "custom";
    if ($("tr-local-base")) $("tr-local-base").value = locBase;
    if ($("tr-local-model")) $("tr-local-model").value = locModel;
    if ($("tr-asr-base")) $("tr-asr-base").value = locBase;
    if ($("tr-asr-model")) $("tr-asr-model").value = locModel;
    if (TR_SETTINGS_STATE?.asr_api_key_set && $("tr-clear-asr-key")) {
      $("tr-clear-asr-key").checked = true;
    }
  } else if (scene === "custom_asr") {
    if ($("tr-asr-mode") && $("tr-asr-mode").value === "subtitle_only") {
      $("tr-asr-mode").value = "openai_whisper";
    }
  }
  renderTrSceneCards();
  onTrAsrModeChange();
  csSyncAll();
}
window.selectTrQuickScene = selectTrQuickScene;

function syncTrInlineKeyToMain(val) {
  if ($("tr-asr-key")) {
    $("tr-asr-key").disabled = false;
    $("tr-asr-key").value = val;
  }
  if (val && $("tr-clear-asr-key")) $("tr-clear-asr-key").checked = false;
  syncTrStatusBanner();
}
window.syncTrInlineKeyToMain = syncTrInlineKeyToMain;

function syncTrLocalFields() {
  const b = ($("tr-local-base")?.value || "").trim();
  const m = ($("tr-local-model")?.value || "").trim();
  maybePrepareAsrKeyChange(b);
  if ($("tr-asr-base")) $("tr-asr-base").value = b;
  if ($("tr-asr-model")) $("tr-asr-model").value = m;
  syncTrStatusBanner();
}
window.syncTrLocalFields = syncTrLocalFields;

function syncTrMirrorModel(val) {
  if ($("tr-asr-model")) $("tr-asr-model").value = val;
  syncTrStatusBanner();
}

function applyTrAutoAsrChannel() {
  const cand = TR_SETTINGS_STATE?.auto_asr_candidate;
  if (!cand) return;
  TR_ACTIVE_SCENE = "custom_asr";
  if ($("tr-asr-mode")) $("tr-asr-mode").value = "openai_whisper";
  if ($("tr-asr-source")) $("tr-asr-source").value = "channel";
  if ($("tr-asr-channel-id")) $("tr-asr-channel-id").value = cand.channel_id;
  if ($("tr-asr-model-ch")) $("tr-asr-model-ch").value = cand.model;
  if ($("tr-asr-model")) $("tr-asr-model").value = cand.model;
  renderTrSceneCards();
  onTrAsrModeChange();
  csSyncAll();
  toast(`已复用共享渠道「${cand.channel_name}」的语音模型 ${cand.model}，点底部「保存设置」即可`, "ok", 4500);
}
window.applyTrAutoAsrChannel = applyTrAutoAsrChannel;

function applyTrAsrQuickPreset(key) {
  TR_ACTIVE_SCENE = "custom_asr";
  if (key === "reuse_channel") {
    if ($("tr-asr-mode")) $("tr-asr-mode").value = "openai_whisper";
    if ($("tr-asr-source")) $("tr-asr-source").value = "channel";
    onTrAsrChannelChange();
    renderTrSceneCards();
    onTrAsrModeChange();
    csSyncAll();
    toast("已切为复用共享模型渠道，请确认该渠道服务商支持 /audio/transcriptions", "info", 4200);
    return;
  }
  const spec = TR_ASR_QUICK_PRESETS[key];
  if (!spec) return;
  maybePrepareAsrKeyChange(spec.base_url);
  if ($("tr-asr-mode")) $("tr-asr-mode").value = "openai_whisper";
  if ($("tr-asr-source")) $("tr-asr-source").value = "custom";
  if ($("tr-asr-base")) $("tr-asr-base").value = spec.base_url;
  if ($("tr-asr-model")) $("tr-asr-model").value = spec.model;
  if ($("tr-asr-model-ch")) $("tr-asr-model-ch").value = spec.model;
  if (key === "groq" && $("tr-proxy-mode") && $("tr-proxy-mode").value === "direct") {
    $("tr-proxy-mode").value = "system";
    onTrProxyModeChange();
  }
  renderTrSceneCards();
  onTrAsrModeChange();
  csSyncAll();
  toast(spec.hint, "info", 4500);
}

// ─────────────────── 共享渠道与智能过滤模型选择器 ───────────────────

function getSelectedTrLlmChannel() {
  const channels = TR_CHANNELS_STATE.channels || [];
  const chosenId = $("tr-llm-channel-id")?.value || TR_CHANNELS_STATE.active_channel_id || "default";
  return channels.find(c => c.id === chosenId) || channels[0] || null;
}

function populateTrChannelSelectors(asrChId = "", llmChId = "") {
  const channels = TR_CHANNELS_STATE.channels || [];
  const active = channels.find(c => c.id === TR_CHANNELS_STATE.active_channel_id) || channels[0];
  const activeRecModel = active?.recommended_llm_model || active?.model || "";
  const activeHint = active
    ? `${active.display_name}${activeRecModel ? `（${activeRecModel}）` : ""}`
    : "默认渠道";

  const llmOptsHtml =
    `<option value="">跟随当前激活渠道 · ${esc(activeHint)}</option>` +
    channels
      .map(c => {
        const mLabel = c.recommended_llm_model || c.model || "未选模型";
        return `<option value="${esc(c.id)}">${esc(c.display_name)} · ${esc(mLabel)}</option>`;
      })
      .join("");

  const asrOptsHtml =
    `<option value="">跟随当前激活渠道 · ${esc(active?.display_name || "默认渠道")}</option>` +
    channels
      .map(c => {
        const asrTag = c.asr_models?.length ? `（含语音模型 ${c.asr_models[0].id}）` : "";
        return `<option value="${esc(c.id)}">${esc(c.display_name)}${esc(asrTag)}</option>`;
      })
      .join("");

  const asrSel = $("tr-asr-channel-id");
  if (asrSel) {
    asrSel.innerHTML = asrOptsHtml;
    asrSel.value = asrChId && [...asrSel.options].some(o => o.value === asrChId) ? asrChId : "";
  }
  const llmSel = $("tr-llm-channel-id");
  if (llmSel) {
    llmSel.innerHTML = llmOptsHtml;
    llmSel.value = llmChId && [...llmSel.options].some(o => o.value === llmChId) ? llmChId : "";
  }
}

function populateTrLlmModelPicker(preferredModelOverride = "") {
  const picker = $("tr-llm-model-select");
  const manualWrap = $("tr-llm-override-wrap");
  const manualInput = $("tr-llm-model-override");
  const hintEl = $("tr-model-filter-hint");
  if (!picker) return;

  const ch = getSelectedTrLlmChannel();
  const llmModels = Array.isArray(ch?.llm_models) ? ch.llm_models : [];
  const excludedModels = Array.isArray(ch?.excluded_models) ? ch.excluded_models : [];
  const recModel = ch?.recommended_llm_model || ch?.model || "";

  let html = `<option value="">自动使用渠道推荐模型${recModel ? `（${esc(recModel)}）` : ""}</option>`;
  for (const m of llmModels) {
    const vBadge = m.vision_likely ? " · 支持图文/画面字幕识别" : "";
    html += `<option value="${esc(m.id)}">${esc(m.id)}${esc(vBadge)}</option>`;
  }
  html += `<option value="__custom__">手动输入其他模型 ID…</option>`;
  picker.innerHTML = html;

  const overrideVal = String(preferredModelOverride || "").trim();
  if (!overrideVal) {
    picker.value = "";
    if (manualWrap) manualWrap.hidden = true;
    if (manualInput) manualInput.value = "";
  } else if (llmModels.some(m => m.id === overrideVal)) {
    picker.value = overrideVal;
    if (manualWrap) manualWrap.hidden = true;
    if (manualInput) manualInput.value = overrideVal;
  } else {
    picker.value = "__custom__";
    if (manualWrap) manualWrap.hidden = false;
    if (manualInput) manualInput.value = overrideVal;
  }

  if (hintEl) {
    if (!ch || !ch.base_url) {
      hintEl.textContent = "提示：所选共享渠道尚未配置接口地址，可点击右上角「管理共享模型渠道」添加。";
    } else if (llmModels.length > 0) {
      const exNames = excludedModels.slice(0, 3).map(x => x.id).join("、");
      const exNote = excludedModels.length > 0
        ? `（已自动隐藏 ${excludedModels.length} 个画图/专用模型：${exNames}${excludedModels.length > 3 ? " 等" : ""}）`
        : "";
      hintEl.textContent = `✓ 已从「${ch.display_name}」识别出 ${llmModels.length} 个可用拆解模型${exNote}，点选即可使用。`;
    } else if (recModel) {
      hintEl.textContent = `当前将使用渠道模型「${recModel}」；如需从列表点选，可在「管理共享模型渠道」中拉取模型目录。`;
    } else {
      hintEl.textContent = "该渠道暂未拉取模型列表，可选择「手动输入其他模型 ID」填写模型名称。";
    }
  }
  csSyncAll();
}

function onTrLlmChannelSelectChange() {
  populateTrLlmModelPicker("");
  syncTrStatusBanner();
}
window.onTrLlmChannelSelectChange = onTrLlmChannelSelectChange;

function onTrLlmModelPickerChange() {
  const picker = $("tr-llm-model-select");
  const manualWrap = $("tr-llm-override-wrap");
  const manualInput = $("tr-llm-model-override");
  if (!picker) return;
  if (picker.value === "__custom__") {
    if (manualWrap) manualWrap.hidden = false;
    if (manualInput) manualInput.focus();
  } else {
    if (manualWrap) manualWrap.hidden = true;
    if (manualInput) manualInput.value = picker.value || "";
  }
  syncTrStatusBanner();
}
window.onTrLlmModelPickerChange = onTrLlmModelPickerChange;

function onTrAsrChannelChange() {
  const cid = $("tr-asr-channel-id")?.value || TR_CHANNELS_STATE.active_channel_id || "default";
  const ch = (TR_CHANNELS_STATE.channels || []).find(c => c.id === cid);
  if (ch?.asr_models?.length && $("tr-asr-model-ch")) {
    $("tr-asr-model-ch").value = ch.asr_models[0].id;
    syncTrMirrorModel(ch.asr_models[0].id);
  }
  syncTrStatusBanner();
}
window.onTrAsrChannelChange = onTrAsrChannelChange;

async function refreshTrSharedChannels() {
  await loadTranscriptSettings();
  toast("已刷新共享渠道与可用模型列表", "ok", 2200);
}
window.refreshTrSharedChannels = refreshTrSharedChannels;

function populateTrPresetSelector(selectedId = "") {
  const sel = $("tr-default-preset");
  if (!sel) return;
  sel.innerHTML = (TR_ALL_PRESETS || [])
    .map(p => `<option value="${esc(p.id)}">${esc(p.name)}${p.builtin ? "" : "（自定义）"}</option>`)
    .join("");
  if (selectedId && [...sel.options].some(o => o.value === selectedId)) sel.value = selectedId;
  onTrPresetSelectChange();
}

function onTrPresetSelectChange() {
  const pid = $("tr-default-preset")?.value || "clean_copy";
  const found = (TR_ALL_PRESETS || []).find(p => p.id === pid);
  if ($("tr-preset-desc") && found) {
    $("tr-preset-desc").textContent = found.description || found.system_prompt?.slice(0, 90) || "";
  }
}

function onTrAsrModeChange() {
  const mode = $("tr-asr-mode")?.value || "openai_whisper";
  const src = $("tr-asr-source")?.value || "custom";
  const isWhisper = mode === "openai_whisper";
  if ($("tr-asr-source-wrap")) $("tr-asr-source-wrap").hidden = !isWhisper;
  if ($("tr-asr-channel-box")) $("tr-asr-channel-box").hidden = !(isWhisper && src === "channel");
  if ($("tr-asr-custom-box")) $("tr-asr-custom-box").hidden = !(isWhisper && src === "custom");
  syncTrStatusBanner();
  csSyncAll();
}

function onTrLlmSourceChange() {
  const isCustom = ($("tr-llm-source")?.value || "channel") === "custom";
  if ($("tr-llm-channel-wrap")) $("tr-llm-channel-wrap").hidden = isCustom;
  if ($("tr-llm-picker-wrap")) $("tr-llm-picker-wrap").hidden = isCustom;
  if ($("tr-llm-custom-box")) $("tr-llm-custom-box").hidden = !isCustom;
  syncTrStatusBanner();
  csSyncAll();
}

function onTrProxyModeChange() {
  const mode = $("tr-proxy-mode")?.value || "direct";
  if ($("tr-proxy-url-wrap")) $("tr-proxy-url-wrap").hidden = mode !== "custom";
}

function onTrClearKeyToggle(kind) {
  if (kind === "asr") {
    const clr = Boolean($("tr-clear-asr-key")?.checked);
    const inp = $("tr-asr-key");
    if (inp) { inp.disabled = clr; if (clr) inp.value = ""; }
    if (clr && $("tr-sf-key")) $("tr-sf-key").value = "";
  } else {
    const clr = Boolean($("tr-clear-llm-key")?.checked);
    const inp = $("tr-llm-key");
    if (inp) { inp.disabled = clr; if (clr) inp.value = ""; }
  }
}

const TR_VISION_LIKELY_RE = /(?:gpt-4o|gpt-4\.1|gpt-5|gpt-6|claude-3|claude-(?:sonnet|opus|haiku)-4|gemini|qwen.*vl|qvq|omni|vl\b|vision|pixtral|glm-4v|kimi|doubao.*(?:vision|pro|1\.5))/i;

function isTrVisionModelLikely(modelId, ch = null) {
  const mid = String(modelId || "").trim();
  if (!mid) return false;
  const hit = Array.isArray(ch?.llm_models) ? ch.llm_models.find(m => m.id === mid) : null;
  if (hit && typeof hit.vision_likely === "boolean") return hit.vision_likely;
  return TR_VISION_LIKELY_RE.test(mid);
}

function syncTrStatusBanner() {
  const strip = $("tr-status-strip");
  const title = $("tr-status-title");
  const desc = $("tr-status-desc");
  const reuseBtn = $("tr-auto-reuse-btn");
  const reuseLbl = $("tr-auto-reuse-label");
  if (!strip || !title || !desc) return;

  const autoCand = TR_SETTINGS_STATE?.auto_asr_candidate;
  if (reuseBtn && reuseLbl) {
    if (autoCand && TR_ACTIVE_SCENE === "no_asr") {
      reuseBtn.hidden = false;
      reuseLbl.textContent = `一键复用「${autoCand.channel_name}」语音能力`;
    } else {
      reuseBtn.hidden = true;
    }
  }

  const channels = TR_CHANNELS_STATE.channels || [];
  let asrReady = false;
  let asrLabel = "";

  if (TR_ACTIVE_SCENE === "no_asr" || $("tr-asr-mode")?.value === "subtitle_only") {
    asrReady = true;
    asrLabel = autoCand ? `自动复用 ${autoCand.channel_name}` : "仅软字幕/抽帧画面文字（口播原稿请配语音转写）";
  } else if (TR_ACTIVE_SCENE === "siliconflow") {
    const hasKey = Boolean(($("tr-sf-key")?.value || $("tr-asr-key")?.value || "").trim()) ||
      (TR_SETTINGS_STATE?.asr_api_key_set && String(TR_SETTINGS_STATE?.asr_base_url || "").includes("siliconflow.cn"));
    asrReady = hasKey;
    asrLabel = hasKey ? "硅基流动 SenseVoice" : "请粘贴硅基流动 API Key";
  } else if (TR_ACTIVE_SCENE === "local") {
    const lb = ($("tr-local-base")?.value || $("tr-asr-base")?.value || "").trim();
    asrReady = Boolean(lb);
    asrLabel = asrReady ? "本机离线语音服务" : "请填写本机服务地址";
  } else {
    const asrMode = $("tr-asr-mode")?.value || "openai_whisper";
    const asrSrc = $("tr-asr-source")?.value || "custom";
    if (asrMode === "multimodal_audio") {
      asrReady = true;
      asrLabel = "多模态原生音频直出";
    } else if (asrSrc === "channel") {
      const cid = $("tr-asr-channel-id")?.value || TR_CHANNELS_STATE.active_channel_id || "default";
      const ch = channels.find(c => c.id === cid);
      const m = ($("tr-asr-model-ch")?.value || $("tr-asr-model")?.value || "").trim();
      asrReady = Boolean(ch?.base_url && m);
      asrLabel = asrReady ? `${ch.display_name} · ${m}` : "请选择渠道并填写语音模型";
    } else {
      const b = ($("tr-asr-base")?.value || "").trim();
      const m = ($("tr-asr-model")?.value || "").trim();
      asrReady = Boolean(b && m);
      asrLabel = asrReady ? `ASR · ${m}` : "请补全语音接口地址与模型";
    }
  }

  const llmOn = $("tr-llm-enabled") ? Boolean($("tr-llm-enabled").checked) : true;
  let llmReady = !llmOn;
  let llmLabel = "AI 拆解已关闭";
  let effectiveLlmModel = "";
  let effectiveLlmCh = null;
  if (llmOn) {
    if (($("tr-llm-source")?.value || "channel") === "custom") {
      const lb = ($("tr-llm-base")?.value || "").trim();
      const lm = ($("tr-llm-model")?.value || "").trim();
      effectiveLlmModel = lm;
      llmReady = Boolean(lb && lm);
      llmLabel = llmReady ? `独立解析 · ${lm}` : "独立解析接口未填完";
    } else {
      const lch = getSelectedTrLlmChannel();
      effectiveLlmCh = lch;
      const pickerVal = $("tr-llm-model-select")?.value || "";
      const chosenModel = pickerVal === "__custom__"
        ? ($("tr-llm-model-override")?.value || "").trim()
        : (pickerVal || lch?.recommended_llm_model || lch?.model || "").trim();
      effectiveLlmModel = chosenModel;
      llmReady = Boolean(lch?.base_url && chosenModel);
      llmLabel = llmReady ? `AI 拆解 · ${lch.display_name} (${chosenModel})` : "请先在共享渠道配好对话模型";
    }
  }

  const isNoAsrMode = (TR_ACTIVE_SCENE === "no_asr" || $("tr-asr-mode")?.value === "subtitle_only") && !autoCand;
  const visionOverride = ($("tr-vision-model")?.value || "").trim();
  const effectiveVisionModel = visionOverride || effectiveLlmModel;
  const visionLikely = effectiveVisionModel
    ? isTrVisionModelLikely(effectiveVisionModel, visionOverride ? null : effectiveLlmCh)
    : false;

  if (asrReady && llmReady && isNoAsrMode && (!llmOn || (effectiveVisionModel && !visionLikely))) {
    strip.dataset.state = "warn";
    title.textContent = !llmOn
      ? "未配语音转写且已关闭 AI 拆解 · 仅支持自带软字幕视频"
      : `未配语音转写 · 当前模型（${effectiveVisionModel}）不支持画面识图，无字幕视频将提取失败`;
    desc.textContent = "如需提取抖音/快手口播完整文案，请在第一步点选「硅基流动 SenseVoice / 本地离线 / Groq」填写语音 API；或更换支持视觉识图的多模态模型。";
  } else if (asrReady && llmReady) {
    strip.dataset.state = "ready";
    title.textContent = `已就绪 · ${asrLabel} ＋ ${llmLabel}`;
    desc.textContent = "保存设置后，即可在「汇总预览库 / 链接下载 / 作品监控 / 关键词采集」中一键提文案与爆款拆解。";
  } else {
    strip.dataset.state = "warn";
    title.textContent = `待完成最后一步 · ${asrLabel} / ${llmLabel}`;
    desc.textContent = !llmReady
      ? "请先点击右上角「管理共享模型渠道」配置一个对话大模型，或在第二步点选可用模型。"
      : "请补全上方提示的语音 API 密钥或接口地址，再点击底部「一键检测当前配置」与「保存设置」。";
  }
}

function buildTranscriptSettingsDraft() {
  let asrMode = $("tr-asr-mode")?.value || "openai_whisper";
  let asrSrc = $("tr-asr-source")?.value || "custom";
  let asrBase = ($("tr-asr-base")?.value || "").trim();
  let asrModel = ($("tr-asr-model")?.value || "").trim();
  let asrKey = ($("tr-asr-key")?.value || "").trim();

  if (TR_ACTIVE_SCENE === "no_asr") {
    asrMode = "subtitle_only";
    asrSrc = "custom";
  } else if (TR_ACTIVE_SCENE === "siliconflow") {
    asrMode = "openai_whisper";
    asrSrc = "custom";
    asrBase = TR_ASR_QUICK_PRESETS.siliconflow.base_url;
    asrModel = TR_ASR_QUICK_PRESETS.siliconflow.model;
    asrKey = ($("tr-sf-key")?.value || asrKey).trim();
  } else if (TR_ACTIVE_SCENE === "local") {
    asrMode = "openai_whisper";
    asrSrc = "custom";
    asrBase = ($("tr-local-base")?.value || TR_ASR_QUICK_PRESETS.local.base_url).trim();
    asrModel = ($("tr-local-model")?.value || TR_ASR_QUICK_PRESETS.local.model).trim();
    asrKey = "";
  } else if (asrSrc === "channel") {
    asrModel = ($("tr-asr-model-ch")?.value || asrModel).trim();
  }

  const pickerVal = $("tr-llm-model-select")?.value || "";
  const llmOverride = pickerVal === "__custom__"
    ? ($("tr-llm-model-override")?.value || "").trim()
    : pickerVal.trim();

  let clearAsr = Boolean($("tr-clear-asr-key")?.checked);
  const oldBase = String(TR_SETTINGS_STATE?.asr_base_url || "").trim();
  if (asrSrc === "custom" && TR_SETTINGS_STATE?.asr_api_key_set && oldBase && oldBase !== asrBase && !asrKey) {
    clearAsr = true;
  }

  return {
    asr_mode: asrMode,
    asr_source: asrSrc,
    asr_channel_id: $("tr-asr-channel-id")?.value || "",
    asr_base_url: asrBase,
    asr_api_key: asrKey,
    clear_asr_api_key: clearAsr,
    asr_api_path_mode: "auto",
    asr_model: asrModel || "FunAudioLLM/SenseVoiceSmall",
    asr_language: $("tr-asr-lang")?.value || "",
    asr_prompt: "",
    asr_timeout_seconds: 120,
    asr_concurrency: 2,
    llm_enabled: $("tr-llm-enabled") ? Boolean($("tr-llm-enabled").checked) : true,
    llm_source: $("tr-llm-source")?.value || "channel",
    llm_channel_id: $("tr-llm-channel-id")?.value || "",
    llm_model_override: llmOverride,
    llm_provider: $("tr-llm-provider")?.value || "openai_compatible",
    llm_base_url: ($("tr-llm-base")?.value || "").trim(),
    llm_api_key: ($("tr-llm-key")?.value || "").trim(),
    clear_llm_api_key: Boolean($("tr-clear-llm-key")?.checked),
    llm_api_path_mode: "auto",
    llm_model: ($("tr-llm-model")?.value || "").trim(),
    llm_output_token_parameter: "max_tokens",
    vision_enabled: true,
    vision_channel_id: "",
    vision_model: ($("tr-vision-model")?.value || "").trim(),
    temperature: 0.35,
    max_output_tokens: Math.max(256, Math.min(8192, Number($("tr-max-tokens")?.value) || 3072)),
    llm_timeout_seconds: 90,
    proxy_mode: $("tr-proxy-mode")?.value || "direct",
    proxy_url: ($("tr-proxy-url")?.value || "").trim(),
    default_preset_id: $("tr-default-preset")?.value || "clean_copy",
    custom_prompt: $("tr-custom-prompt")?.value || "",
    custom_presets: TR_CUSTOM_PRESETS || [],
    include_comments: Boolean($("tr-include-comments")?.checked),
    auto_sidecar_md: Boolean($("tr-sidecar-md")?.checked),
    auto_sidecar_srt: Boolean($("tr-sidecar-srt")?.checked),
    sidecar_dir: ($("tr-sidecar-dir")?.value || "").trim(),
    max_concurrent_jobs: Math.max(1, Math.min(4, Number($("tr-concurrency")?.value) || 2)),
  };
}

function applyTranscriptSettingsData(s, { force = false } = {}) {
  if (!s) return;
  TR_SETTINGS_STATE = s;
  TR_CHANNELS_STATE = s.ai_channels || TR_CHANNELS_STATE;
  TR_ALL_PRESETS = Array.isArray(s.presets) ? s.presets : [];
  TR_CUSTOM_PRESETS = Array.isArray(s.custom_presets) ? s.custom_presets : [];
  if (!$("tr-asr-mode")) return;

  const assign = (id, prop, val) => {
    const el = $(id);
    if (!el) return;
    if (force) {
      delete el.dataset.wbEdited;
      el[prop] = val;
    } else if (!globalThis.CreatorHubWorkbench?.isDirty?.(id)) {
      el[prop] = val;
    }
  };

  TR_ACTIVE_SCENE = inferTrSceneFromSettings(s);

  assign("tr-asr-mode", "value", s.asr_mode || "openai_whisper");
  assign("tr-asr-source", "value", s.asr_source || "custom");
  populateTrChannelSelectors(s.asr_channel_id || "", s.llm_channel_id || "");
  assign("tr-asr-base", "value", s.asr_base_url || "");
  assign("tr-asr-model", "value", s.asr_model || "FunAudioLLM/SenseVoiceSmall");
  assign("tr-asr-model-ch", "value", s.asr_model || "FunAudioLLM/SenseVoiceSmall");
  assign("tr-asr-lang", "value", s.asr_language || "");

  assign("tr-local-base", "value", TR_ACTIVE_SCENE === "local" ? (s.asr_base_url || TR_ASR_QUICK_PRESETS.local.base_url) : TR_ASR_QUICK_PRESETS.local.base_url);
  assign("tr-local-model", "value", TR_ACTIVE_SCENE === "local" ? (s.asr_model || TR_ASR_QUICK_PRESETS.local.model) : TR_ASR_QUICK_PRESETS.local.model);

  const sfSaved = s.asr_api_key_set && String(s.asr_base_url || "").includes("siliconflow.cn");
  if ($("tr-sf-key")) {
    $("tr-sf-key").value = "";
    $("tr-sf-key").placeholder = sfSaved
      ? "✓ 已保存硅基流动密钥（留空不修改，直接可用）"
      : "粘贴硅基流动 sk-... API Key";
  }

  if ($("tr-asr-key")) {
    $("tr-asr-key").value = "";
    $("tr-asr-key").disabled = false;
    $("tr-asr-key").placeholder = s.asr_api_key_set
      ? "已保存（留空保留原密钥）"
      : "输入 ASR API Key；本地离线服务可留空";
  }
  if ($("tr-clear-asr-key")) $("tr-clear-asr-key").checked = false;
  if ($("tr-clear-asr-key-wrap")) $("tr-clear-asr-key-wrap").style.display = s.asr_api_key_set ? "flex" : "none";

  assign("tr-llm-enabled", "checked", s.llm_enabled !== false);
  assign("tr-llm-source", "value", s.llm_source || "channel");
  populateTrLlmModelPicker(s.llm_model_override || "");
  assign("tr-vision-model", "value", s.vision_model || "");
  assign("tr-llm-provider", "value", s.llm_provider || "openai_compatible");
  assign("tr-llm-base", "value", s.llm_base_url || "");
  assign("tr-llm-model", "value", s.llm_model || "");

  if ($("tr-llm-key")) {
    $("tr-llm-key").value = "";
    $("tr-llm-key").disabled = false;
    $("tr-llm-key").placeholder = s.llm_api_key_set ? "已保存（留空保留原密钥）" : "输入解析接口 API Key";
  }
  if ($("tr-clear-llm-key")) $("tr-clear-llm-key").checked = false;
  if ($("tr-clear-llm-key-wrap")) $("tr-clear-llm-key-wrap").style.display = s.llm_api_key_set ? "flex" : "none";

  populateTrPresetSelector(s.default_preset_id || "clean_copy");
  assign("tr-sidecar-dir", "value", s.sidecar_dir || "");
  assign("tr-custom-prompt", "value", s.custom_prompt || "");
  assign("tr-include-comments", "checked", s.include_comments !== false);
  assign("tr-sidecar-md", "checked", s.auto_sidecar_md !== false);
  assign("tr-sidecar-srt", "checked", s.auto_sidecar_srt !== false);
  if ($("tr-proxy-sys-opt")) {
    $("tr-proxy-sys-opt").textContent = s.system_proxy_detected
      ? `跟随本机系统代理（已检测到 ${s.system_proxy_detected}，推荐）`
      : "跟随本机系统代理（开启代理软件时必选）";
  }
  assign("tr-proxy-mode", "value", s.proxy_mode || "direct");
  assign("tr-proxy-url", "value", s.proxy_url || "");
  assign("tr-concurrency", "value", String(s.max_concurrent_jobs || 2));
  assign("tr-max-tokens", "value", String(s.max_output_tokens || 3072));

  renderTrSceneCards();
  onTrProxyModeChange();
  onTrLlmSourceChange();
  onTrAsrModeChange();
  csSyncAll();
}

async function loadTranscriptSettings() {
  try {
    const s = await api("/api/transcripts/settings");
    applyTranscriptSettingsData(s);
    return s;
  } catch (_) {
    return null;
  }
}
window.loadTranscriptSettings = loadTranscriptSettings;

async function saveTranscriptSettings() {
  const draft = buildTranscriptSettingsDraft();
  if ($("tr-msg")) $("tr-msg").textContent = "保存中…";
  await withBusy(evtBtn(), "保存中", async () => {
    try {
      const saved = await api("/api/transcripts/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(draft),
      });
      applyTranscriptSettingsData(saved, { force: true });
      if ($("tr-msg")) $("tr-msg").textContent = "已保存 ✓ 新提取任务立即生效";
      toast("文案提取设置已保存 ✓", "ok");
      window.dispatchEvent(new Event("creatorhub:transcript-settings:updated"));
    } catch (e) {
      if ($("tr-msg")) $("tr-msg").textContent = "保存失败：" + e.message;
      toast("保存失败：" + e.message, "err", 6500);
    }
  });
}

async function testTranscriptSetup() {
  const btn = evtBtn();
  const out = $("tr-asr-test-out");
  if (out) {
    out.hidden = false;
    out.removeAttribute("data-tone");
    out.textContent = "正在同时检测语音提取模式与 AI 拆解模型连通性…";
  }
  await withBusy(btn, "检测中", async () => {
    const draft = buildTranscriptSettingsDraft();
    try {
      let res;
      let needBackendRestart = false;
      try {
        res = await api("/api/transcripts/test-setup", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ settings: draft }),
        });
      } catch (firstErr) {
        if (/Method Not Allowed|Not Found|404|405/i.test(String(firstErr?.message || ""))) {
          needBackendRestart = true;
          if (draft.asr_mode === "subtitle_only" || !draft.asr_base_url) {
            res = {
              ok: true,
              detail: "免语音接口模式无需测 ASR（提示：检测到 Python 后端尚未重启，请重启 CreatorHub 进程以加载最新双链路自检与长视频极速采样）",
            };
          } else {
            res = await api("/api/transcripts/test-asr", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ settings: draft }),
            });
          }
        } else {
          throw firstErr;
        }
      }
      const restartHint = needBackendRestart ? "（请顺便重启一次 CreatorHub 后端进程以加载最新长视频优化与模型列表）" : "";
      if (res.ok) {
        if (out) {
          out.dataset.tone = "ok";
          out.textContent = "✓ " + (res.detail || "配置检测通过") + restartHint;
        }
        toast("配置连通检测通过 ✓" + restartHint, "ok", 5500);
      } else {
        if (out) {
          out.dataset.tone = "err";
          out.textContent = "✗ " + (res.error || res.detail || "配置检测未通过") + restartHint;
        }
        toast("检测未通过：" + (res.error || ""), "err", 7000);
      }
    } catch (e) {
      if (out) {
        out.dataset.tone = "err";
        out.textContent = "✗ " + e.message;
      }
      toast("检测失败：" + e.message, "err", 7000);
    }
  });
}
window.testTranscriptSetup = testTranscriptSetup;
window.testTranscriptAsr = testTranscriptSetup;

async function manageTranscriptPresets() {
  let working = (TR_CUSTOM_PRESETS || []).map(x => ({ ...x }));
  const builtins = (TR_ALL_PRESETS || []).filter(p => p.builtin);
  let editingIndex = -1;

  const renderModalBody = () => {
    const body = $("ui-body");
    if (!body) return;
    body.innerHTML = `
      <div class="stack" style="gap:12px">
        <div class="ac-section-box">
          <div class="ac-section-title"><span>${editingIndex >= 0 ? "编辑自定义拆解预设" : "新建自定义拆解预设"}</span></div>
          <div class="form-grid">
            <div class="form-field"><label for="tp-name">预设名称</label><input id="tp-name" maxlength="60" placeholder="例如：知识口播思维导图 / 带货话术提炼"></div>
            <div class="form-field"><label for="tp-desc">简短说明</label><input id="tp-desc" maxlength="200" placeholder="说明该预设输出侧重点（可选）"></div>
          </div>
          <div class="form-field"><label for="tp-prompt">系统分析指令</label><textarea id="tp-prompt" rows="4" maxlength="3500" placeholder="详细描述需要大模型如何精校文案、拆解哪些维度或如何改写…"></textarea></div>
          <div style="display:flex;gap:8px;justify-content:flex-end">
            ${editingIndex >= 0 ? `<button type="button" class="ghost sm" id="tp-cancel">取消编辑</button>` : ""}
            <button type="button" class="sm" id="tp-add">${editingIndex >= 0 ? "更新此预设" : "添加到自定义预设"}</button>
          </div>
        </div>
        <div class="ac-section-box">
          <div class="ac-section-title"><span>已保存的自定义预设（${working.length} / 20）</span></div>
          ${working.length ? `<ul class="ai-preset-list">${working.map((p, idx) => `
            <li class="ai-preset-item">
              <div style="min-width:0;flex:1"><b>${esc(p.name)}</b><p>${esc(p.description || p.system_prompt || "")}</p></div>
              <div style="display:flex;gap:6px;flex:0 0 auto">
                <button type="button" class="ghost sm" data-tp-edit="${idx}">编辑</button>
                <button type="button" class="ghost sm danger" data-tp-del="${idx}">删除</button>
              </div>
            </li>`).join("")}</ul>` : `<div class="mut" style="font-size:12px">还没有自定义预设；内置的 ${builtins.length} 套预设（精校文案 / 爆款拆解 / 分镜脚本 / 二创改写）可直接选用。</div>`}
        </div>
      </div>`;
    if (editingIndex >= 0 && working[editingIndex]) {
      const cur = working[editingIndex];
      $("tp-name").value = cur.name || "";
      $("tp-desc").value = cur.description || "";
      $("tp-prompt").value = cur.system_prompt || "";
    }
    if ($("tp-cancel")) $("tp-cancel").onclick = () => { editingIndex = -1; renderModalBody(); };
    $("tp-add").onclick = () => {
      const name = ($("tp-name").value || "").trim();
      const prompt = ($("tp-prompt").value || "").trim();
      if (!name) { toast("请填写预设名称", "err"); $("tp-name").focus(); return; }
      if (!prompt) { toast("请填写系统分析指令", "err"); $("tp-prompt").focus(); return; }
      const item = {
        id: editingIndex >= 0 ? working[editingIndex].id : `tr_${Date.now().toString(36)}`,
        name: name.slice(0, 60),
        description: ($("tp-desc").value || "").trim().slice(0, 240),
        system_prompt: prompt.slice(0, 4000),
        output_kind: "custom",
        builtin: false,
      };
      if (editingIndex >= 0) { working[editingIndex] = item; editingIndex = -1; }
      else {
        if (working.length >= 20) { toast("最多创建 20 个自定义预设", "err"); return; }
        working.push(item);
      }
      renderModalBody();
    };
    body.querySelectorAll("[data-tp-edit]").forEach(b => {
      b.onclick = () => { editingIndex = Number(b.dataset.tpEdit); renderModalBody(); };
    });
    body.querySelectorAll("[data-tp-del]").forEach(b => {
      b.onclick = () => {
        const idx = Number(b.dataset.tpDel);
        working.splice(idx, 1);
        if (editingIndex === idx) editingIndex = -1;
        renderModalBody();
      };
    });
  };

  const saved = await new Promise(resolve => {
    _uiResolve = resolve; _uiCancelVal = null;
    _uiGetVal = () => working;
    renderModalBody();
    _uiOpen("管理自定义拆解预设", "保存后会立即同步到「设置 → 文案提取」与「汇总预览库」的模板选择器中。", {
      okText: "保存预设列表",
      wide: true,
      icon: "i-captions",
      submit: async list => {
        TR_CUSTOM_PRESETS = list;
        const draft = buildTranscriptSettingsDraft();
        draft.custom_presets = list;
        const res = await api("/api/transcripts/settings", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(draft),
        });
        applyTranscriptSettingsData(res, { force: true });
      },
    });
  });
  if (saved) {
    toast("自定义拆解预设已保存 ✓", "ok");
    window.dispatchEvent(new Event("creatorhub:transcript-settings:updated"));
  }
}

window.addEventListener("creatorhub:ai-channels:updated", () => {
  loadTranscriptSettings();
});
window.addEventListener("creatorhub:transcript-settings:updated", e => {
  if (e?.detail?.from === "quick") loadTranscriptSettings();
});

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
function danmakuWatchRow(w) {
  const base = esc(danmakuWatchBaseName(w));
  const source = w.mode === "creator" ? "创作中心" : "公开视频";
  const error = w.last_error
    ? ' <span class="warn-ic" title="' + esc(w.last_error) + '">' + ic("i-info") + "</span>" : "";
  const avatar = w.avatar
    ? '<img class="avatar" src="' + esc(safeMediaUrl(w.avatar)) + '" referrerpolicy="no-referrer">' : "";
  const alias = w.alias ? '<div class="alias-line">' + esc(w.alias) + "</div>" : "";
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
    '<td><div class="user-cell">' + avatar + '<div><span title="' + base + '">' + base + "</span>" + alias + scope + "</div></div></td>" +
    "<td>" + metaChips(w) + "</td>" +
    "<td>" + (w.kind === "video" ? "单条视频" : "账号作品") + ' · <span class="mut">' + source + "</span></td>" +
    `<td class="num"><button type="button" class="ghost sm monitor-record-link" data-danmaku-records="${w.id}" onclick="showWatchRecords('danmaku',${w.id})">查看记录 <span>${fmtNum(w.danmaku_count || 0)}</span></button></td>` +
    '<td class="num">' + interval + "</td>" +
    '<td class="mut">' + (w.last_scan_at ? new Date(w.last_scan_at + "Z").toLocaleString() : "—") + error + autoRunHint(w.next_auto_run_at) + "</td>" +
    '<td><span class="pill ' + (w.enabled ? "active" : "paused") + '">' +
      (w.enabled ? "监控中" : "已暂停") + "</span></td>" +
    '<td class="acttd">' +
      '<button class="ghost sm" onclick="scanDanmakuWatch(' + w.id + ')">立即抓取</button>' +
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
        }),
      });
      ["d-w-url", "d-w-alias", "d-w-include", "d-w-exclude"].forEach(id => $(id).value = "");
      ["d-w-time-start", "d-w-time-end", "d-w-min-len", "d-w-max-len", "d-w-min-like", "d-w-scan-cap", "d-w-total-cap"].forEach(id => $(id).value = "0");
      setMetaValue("d-w-group", ""); setMetaValue("d-w-tags", "");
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
  const isCurrent = beginViewRequest("danmaku-watches");
  if (!["douyin", "bilibili"].includes(PLATFORM)) return;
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
      </fieldset>`;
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
  toast("抓取中…正在加载视频弹幕", "info", 7000);
  await withBusy(btn, "抓取中", async () => {
    try {
      const result = await api("/api/danmaku-watches/" + id + "/scan-now", { method: "POST" });
      toast("弹幕抓取完成,新增 " + (result.new_danmaku ?? 0) + " 条", "ok");
    } catch (e) { toast("抓取失败:" + e.message, "err"); }
  });
  refreshDanmakuWatches(); refreshDanmaku();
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
  if ($("danmaku-page-size")) $("danmaku-page-size").value = String(pageSize);
  if ($("danmaku-page-input")) {
    $("danmaku-page-input").value = String(page);
    $("danmaku-page-input").max = String(pages);
  }
  $("danmaku-page-info").textContent = "第 " + page + " / " + pages + " 页 · 共 " + fmtNum(total) + " 条";
  if ($("danmaku-first")) $("danmaku-first").disabled = page <= 1;
  $("danmaku-prev").disabled = page <= 1;
  $("danmaku-next").disabled = page >= pages;
  if ($("danmaku-last")) $("danmaku-last").disabled = page >= pages;
  pager.hidden = total <= pageSize;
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
async function addWatch() {
  const btn = evtBtn() || document.querySelector('button[onclick="addWatch()"]');
  if (btn?.disabled) return;
  await withBusy(btn, "识别中", async () => {
  const normalizedTarget = await normalizeWatchTarget(null, { quiet: true, toastErrors: true });
  if (normalizedTarget === null) return;
  const url_or_id = $("w-url").value.trim();
  if (!url_or_id) { toast("请粘贴作品链接 / 账号主页 / ID", "err"); return; }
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
  $("w-msg").textContent = "解析中…";
  await withBusy(btn, "解析中", async () => {
    try {
      await api("/api/comment-watches", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          url_or_id, platform: PLATFORM, kind,
          mode,
          account_id: PLATFORM === "shipinhao" ? null : ($("w-acc").value ? +$("w-acc").value : null),
          interval_seconds: monitorIntervalSeconds("w-interval"),
          recent_works: kind === "video" ? 0 : +$("w-recent").value,
          recent_days: kind === "video" ? 0 : +$("w-days").value,
          max_scrolls: +$("w-depth").value,
          alias: $("w-alias").value.trim(), group_name: getMetaValue("w-group").trim(),
          tags: parseTags(getMetaValue("w-tags")),
        }),
      });
      ["w-url", "w-alias"].forEach(id => $(id).value = "");
      setMetaValue("w-group", ""); setMetaValue("w-tags", "");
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
  const selected = selWatch.has(w.id);
  return `<tr${selected ? ' class="is-selected"' : ""}>
    <td class="task-check-cell"><label class="task-selection" title="选择此评论监控"><input type="checkbox" data-id="${w.id}" aria-label="选择评论监控 ${base}" onchange="watchToggleOne(${w.id}, this.checked)"${selected ? " checked" : ""}></label></td>
    <td><div class="user-cell">${w.avatar ? `<img class="avatar" src="${esc(safeMediaUrl(w.avatar))}" referrerpolicy="no-referrer">` : `<span class="wb-avatar-fallback" style="width:30px;height:30px;flex:0 0 30px;font-size:13px;border-radius:50%" aria-hidden="true">${esc((watchBaseName(w) || "评").slice(0, 1))}</span>`}<div><span title="${base}">${base}</span>${w.alias ? `<div class="alias-line" title="${esc(w.alias)}">${esc(w.alias)}</div>` : ""}</div></div></td>
    <td>${metaChips(w)}</td>
    <td>${kindLabel} · <span class="mut">${srcLabel}</span></td>
    <td class="num"><button type="button" class="ghost sm monitor-record-link" data-comment-records="${w.id}" onclick="showWatchRecords('comment',${w.id})">查看记录 <span>${fmtNum(w.comment_count || 0)}</span></button></td>
    <td class="num">${monitorIntervalText(w.interval_seconds)}
      ${w.kind === "user" && (w.recent_works || w.recent_days) ? `<div class="mut" style="font-size:11px">${w.recent_works ? `近 ${w.recent_works} 个` : "全局作品数"} · ${w.recent_days ? `${w.recent_days} 天` : "全局天数"}</div>` : ""}</td>
    <td class="mut">${w.last_scan_at ? new Date(w.last_scan_at + "Z").toLocaleString() : "—"}${w.last_error ? ` <span class="warn-ic" title="${esc(w.last_error)}">${ic("i-info")}</span>` : ""}${autoRunHint(w.next_auto_run_at)}</td>
    <td><span class="pill ${w.enabled ? "active" : "paused"}">${w.enabled ? "监控中" : "已暂停"}</span></td>
    <td class="acttd">
      <button class="ghost sm" onclick="scanWatch(${w.id})">立即抓取</button>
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
      </fieldset>`;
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
    ["ew-interval", "ew-account", "ew-mode", "ew-recent", "ew-days", "ew-depth"]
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
  toast("抓取中…正在拉取评论区", "info", 7000);
  await withBusy(btn, "抓取中", async () => {
    try { const r = await api("/api/comment-watches/" + id + "/scan-now", { method: "POST" }); toast(`评论抓取完成,新增 ${r.new_comments ?? 0} 条`, "ok"); }
    catch (e) { toast("抓取失败:" + e.message, "err"); }
  });
  refreshWatches(); refreshComments();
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
  if ($("comment-page-size")) $("comment-page-size").value = String(pageSize);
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
  pager.hidden = total <= pageSize;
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
  if (!await uiConfirm({ title: "删除评论记录", message: "确认删除这条评论记录吗？", okText: "删除", danger: true })) return;
  try { await api("/api/comments/" + id, { method: "DELETE" }); toast("评论记录已删除", "ok"); selComment.delete(id); refreshComments(); }
  catch (e) { toast("删除失败:" + e.message, "err"); }
}
async function clearComments() {
  if (!await uiConfirm({ title: "清空评论", message: "清空所有评论记录?", okText: "清空", danger: true })) return;
  try { const r = await api("/api/comments", { method: "DELETE" }); toast(`已清空 ${r.deleted} 条评论`, "ok"); refreshComments(); }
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
});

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
  // 小红书发布需创作者号;其余平台有登录态即可(走浏览器自动化)
  const list = PLATFORM === "xhs" ? ACCOUNTS.filter(a => a.has_creator) : ACCOUNTS;
  const ph = list.length ? "选择发布账号"
    : (PLATFORM === "kuaishou" ? "请先完成「快手扫码登录」"
      : PLATFORM === "douyin" ? "请先完成「抖音扫码/创作者登录」"
      : PLATFORM === "tiktok" ? "请先完成「TikTok 登录」"
      : PLATFORM === "bilibili" ? "请先完成「哔哩哔哩扫码登录」"
      : PLATFORM === "instagram" ? "请先完成「Instagram 登录」"
      : PLATFORM === "twitter" ? "请先完成「Twitter 登录」"
      : PLATFORM === "facebook" ? "请先完成「Facebook 登录」"
      : PLATFORM === "youtube" ? "请先完成「YouTube 登录」"
      : PLATFORM === "rednote" ? "请先完成「海外小红书创作者登录」"
      : "请先完成「小红书创作者登录」");
  sel.innerHTML = accOptions(list, ph);
  if (list.length) sel.value = String(list[0].id);
  if (!sel._biliBound) {
    sel._biliBound = true;
    sel.addEventListener("change", () => {
      if (PLATFORM === "bilibili" && sel.value) loadBiliPartitions(sel.value);
      if (PLATFORM === "shipinhao" && sel.value) loadChannelsPublishMeta(sel.value);
    });
  }
  if (PLATFORM === "bilibili" && sel.value) loadBiliPartitions(sel.value);
  if (PLATFORM === "shipinhao" && sel.value) loadChannelsPublishMeta(sel.value);
}
let pubFilesDT = new DataTransfer();
let pubCoverFile = null;
let pubCoverPreviewUrl = "";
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

function pubSetCover(file) {
  if (!file) { pubCoverClear(); return; }
  const ext = (file.name || "").split(".").pop().toLowerCase();
  if (!["jpg", "jpeg", "png", "webp"].includes(ext) && !(file.type || "").startsWith("image/")) {
    toast("自定义封面仅支持 JPG / PNG / WEBP 图片", "err");
    return;
  }
  pubCoverFile = file;
  PUB_COVER_UPLOAD_CACHE = null;
  renderPubCover();
}

function pubCoverClear() {
  pubCoverFile = null;
  PUB_COVER_UPLOAD_CACHE = null;
  const inp = $("pub-cover");
  if (inp) inp.value = "";
  renderPubCover();
}

function renderPubCover() {
  const box = $("pub-cover-list");
  if (!box) return;
  if (pubCoverPreviewUrl) { URL.revokeObjectURL(pubCoverPreviewUrl); pubCoverPreviewUrl = ""; }
  if (!pubCoverFile) { box.innerHTML = ""; return; }
  pubCoverPreviewUrl = URL.createObjectURL(pubCoverFile);
  box.innerHTML = `<span class="fp-chip"><img src="${pubCoverPreviewUrl}" alt="自定义封面"><span title="${esc(pubCoverFile.name)}">${esc(pubCoverFile.name)}</span><button type="button" onclick="pubCoverClear()" aria-label="移除封面">${ic("i-x")}</button></span>`;
}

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
function pubFilesClear() { pubFilesDT = new DataTransfer(); _pubSync(); }
function _pubSync() { const inp = $("pub-files"); if (inp) inp.files = pubFilesDT.files; renderPubFiles(); }
function pubAddFiles(files) {
  const isVideo = $("pub-type").value === "video";
  const ig = PLATFORM === "instagram", tw = PLATFORM === "twitter", fb = PLATFORM === "facebook";
  const maxItems = tw ? 4 : ig ? 10 : fb ? 20 : 18;
  for (const f of files) {
    if (isVideo && !ig) { pubFilesDT = new DataTransfer(); pubFilesDT.items.add(f); break; }
    if ([...pubFilesDT.files].some(x => x.name === f.name && x.size === f.size)) continue;
    if (pubFilesDT.files.length >= maxItems) break;
    pubFilesDT.items.add(f);
  }
  _pubSync();
}
function pubRemoveFile(i) {
  const dt = new DataTransfer();
  [...pubFilesDT.files].forEach((f, idx) => { if (idx !== i) dt.items.add(f); });
  pubFilesDT = dt; _pubSync();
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
function publishFormPayload(opts = {}) {
  const saveAsDraft = Boolean(opts && opts.saveAsDraft);
  const tiktok = PLATFORM === "tiktok", bili = PLATFORM === "bilibili", ig = PLATFORM === "instagram", tw = PLATFORM === "twitter", fb = PLATFORM === "facebook", yt = PLATFORM === "youtube", sh = PLATFORM === "shipinhao";
  const mediaType = $("pub-type").value;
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
    const groupUrl = ($("pub-fb-group-url")?.value || "").trim();
    const pageId = ($("pub-fb-page-id")?.value || "").trim();
    if (!saveAsDraft && targetType === "group" && !groupUrl) {
      throw new Error("发布到 Facebook 群组时请填写目标群组链接或群组 ID");
    }
    fbOptions = {
      target_type: targetType,
      page_id: pageId,
      group_url: groupUrl,
      privacy: $("pub-fb-privacy")?.value || "public",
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
    visibility: yt ? ($("pub-yt-visibility")?.value || "public") : fb ? (($("pub-fb-privacy")?.value || "public") === "only_me" ? "private" : ($("pub-fb-privacy")?.value || "public")) : bili ? ($("pub-bili-visibility")?.value || "public") : (tiktok ? $("pub-tk-visibility").value : $("pub-visibility") ? $("pub-visibility").value : "public"),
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
  const hasText = Boolean($("pub-title").value.trim() || $("pub-desc").value.trim() || $("pub-topics").value.trim());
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
      await api("/api/publish", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...body, media_paths: paths, cover_path: coverPath, save_as_draft: saveAsDraft }),
      });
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
function pubIsRemovableTask(t) {
  return Boolean(t && !["publishing", "uncertain"].includes(t.status));
}
function pubFilteredRows() {
  const filter = $("pub-status-filter")?.value || "";
  const query = ($("pub-task-search")?.value || "").trim().toLocaleLowerCase();
  const allRows = Array.isArray(PUBLISH_TASKS) ? PUBLISH_TASKS : [];
  return allRows.filter(t => {
    if (filter && t.status !== filter) return false;
    if (!query) return true;
    const accObj = (typeof findAnyAccount === "function" && findAnyAccount(t.account_id)) || ACCOUNTS.find(a => a.id === t.account_id);
    const accName = accObj ? (accObj.alias || accObj.nickname || "") : "";
    const pfName = PF_NAME[t.platform] || t.platform || "";
    const stName = pubStatusLabel(t);
    return [t.title, t.desc, t.topics, accName, pfName, stName, t.error].filter(Boolean).join(" ").toLocaleLowerCase().includes(query);
  });
}
function syncPubSelectionBar() {
  const allRows = Array.isArray(PUBLISH_TASKS) ? PUBLISH_TASKS : [];
  const validIds = new Set(allRows.filter(pubIsRemovableTask).map(t => t.id));
  for (const id of [...PUB_SELECTED_TASKS]) { if (!validIds.has(id)) PUB_SELECTED_TASKS.delete(id); }
  const bar = $("pub-sel-bar"), info = $("pub-sel-info"), delBtn = $("pub-sel-delete-btn");
  if (bar) bar.hidden = PUB_SELECTED_TASKS.size === 0;
  if (info) info.textContent = `已选择 ${PUB_SELECTED_TASKS.size} 条发布记录`;
  if (delBtn) delBtn.innerHTML = `${ic("i-trash")}批量删除${PUB_SELECTED_TASKS.size ? `（${PUB_SELECTED_TASKS.size}）` : ""}`;
  const clearBtn = $("pub-clear-btn");
  if (clearBtn) clearBtn.disabled = validIds.size === 0;
  const allChk = $("pub-check-all");
  if (allChk) {
    const visibleRemovable = pubFilteredRows().filter(pubIsRemovableTask);
    const chosen = visibleRemovable.filter(t => PUB_SELECTED_TASKS.has(t.id)).length;
    allChk.disabled = visibleRemovable.length === 0;
    allChk.checked = visibleRemovable.length > 0 && chosen === visibleRemovable.length;
    allChk.indeterminate = chosen > 0 && chosen < visibleRemovable.length;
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
  pubFilteredRows().filter(pubIsRemovableTask).forEach(t => {
    if (checked) PUB_SELECTED_TASKS.add(t.id); else PUB_SELECTED_TASKS.delete(t.id);
  });
  renderPublishRows();
}
function clearPubSelection() {
  PUB_SELECTED_TASKS.clear();
  renderPublishRows();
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
async function editPublish(id) {
  const task = PUBLISH_TASKS.find(x => x.id === id); if (!task) return;
  const accounts = (ALL_ACCOUNTS.length ? ALL_ACCOUNTS : ACCOUNTS).filter(a => a.platform === task.platform);
  const accountOptions = accounts.map(a =>
    `<option value="${a.id}">${esc(a.nickname)}${a.has_creator ? " · 创作号" : ""}</option>`
  ).join("");
  const isLocalDraft = task.status === "draft" && !task.schedule_needs_confirmation;
  let epCoverRemoved = false;
  let epPreviewBlobUrl = "";
  const value = await new Promise(res => {
    _uiResolve = res; _uiCancelVal = null;
    const curBili = task.bili_options || {};
    const curSh = task.channels_options || {};
    const curShPolicy = curSh.mount_strict === false ? "lenient" : (curSh.fallback_draft_on_mount_fail ? "fallback_draft" : "strict");
    _uiGetVal = () => ({
      account_id: +$("ep-account").value,
      title: $("ep-title").value.trim(),
      desc: $("ep-desc").value,
      topics: $("ep-topics").value.trim(),
      scheduled_at: $("ep-when").value || null,
      publish_action: $("ep-action") ? $("ep-action").value : (task.publish_action || "publish"),
      keep_draft: $("ep-save-mode") ? $("ep-save-mode").value === "draft" : false,
      location: $("ep-location") ? $("ep-location").value.trim() : "",
      visibility: $("ep-visibility") ? $("ep-visibility").value : "public",
      allow_save: $("ep-allowsave") ? $("ep-allowsave").value !== "0" : true,
      allow_comment: $("ep-tk-comment") ? $("ep-tk-comment").value !== "0" : true,
      allow_duet: $("ep-tk-duet") ? $("ep-tk-duet").value !== "0" : true,
      allow_stitch: $("ep-tk-stitch") ? $("ep-tk-stitch").value !== "0" : true,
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
    const showVisOpts = ["douyin", "xhs", "rednote", "kuaishou"].includes(task.platform);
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
        <div class="ep-cover-row">
          ${task.has_cover ? `<img id="ep-cover-img" class="ep-cover-preview" src="${esc(task.cover_url || (`/api/publish/${task.id}/cover`))}?t=${Date.now()}" alt="当前封面" title="点击预览" onclick="openPubCoverPreview(${task.id}, ${jsArg(task.title || '自定义封面')})">` : `<img id="ep-cover-img" class="ep-cover-preview" style="display:none" alt="封面预览">`}
          <div class="ep-cover-meta">
            <b id="ep-cover-name">${task.has_cover ? esc(task.cover_name || "已设置自定义封面") : "未设置自定义封面（使用平台默认）"}</b>
            <div class="row" style="gap:8px;flex-wrap:wrap">
              <input type="file" id="ep-cover-file" accept=".jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp" style="max-width:220px;font-size:12px">
              <button type="button" class="ghost sm danger" id="ep-cover-clear" style="${task.has_cover ? "" : "display:none"}">移除封面</button>
            </div>
          </div>
        </div>
      </div>
      <div>
        <label class="field" for="ep-media-files">${task.media_count ? `替换媒体附件（当前已附 ${task.media_count} 个；留空则保持不变）` : "补充媒体附件（当前无附件，入队发布前请先上传）"}</label>
        <input type="file" id="ep-media-files" accept="${mediaAccept}" ${mediaMulti ? "multiple" : ""}>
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
          <select id="ep-visibility"><option value="public">公开</option><option value="friends">好友可见</option><option value="private">仅自己可见</option></select></div>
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
    $("ep-account").value = task.account_id ? String(task.account_id) : "";
    $("ep-when").value = localDateTimeValue(task.scheduled_at);
    if ($("ep-action")) $("ep-action").value = task.publish_action === "draft" ? "draft" : "publish";
    if ($("ep-save-mode")) $("ep-save-mode").value = isLocalDraft ? "draft" : "enqueue";
    if ($("ep-visibility")) $("ep-visibility").value = task.visibility || "public";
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
    const epCoverName = $("ep-cover-name");
    const epCoverClear = $("ep-cover-clear");
    if (epCoverInput) {
      epCoverInput.addEventListener("change", () => {
        const f = epCoverInput.files && epCoverInput.files[0];
        if (!f) return;
        epCoverRemoved = false;
        if (epPreviewBlobUrl) URL.revokeObjectURL(epPreviewBlobUrl);
        epPreviewBlobUrl = URL.createObjectURL(f);
        if (epCoverImg) { epCoverImg.src = epPreviewBlobUrl; epCoverImg.style.display = ""; epCoverImg.onclick = null; }
        if (epCoverName) epCoverName.textContent = `新封面：${f.name}`;
        if (epCoverClear) epCoverClear.style.display = "";
      });
    }
    if (epCoverClear) {
      epCoverClear.addEventListener("click", () => {
        epCoverRemoved = true;
        if (epCoverInput) epCoverInput.value = "";
        if (epCoverImg) epCoverImg.style.display = "none";
        if (epCoverName) epCoverName.textContent = "已移除自定义封面（保存后生效）";
        epCoverClear.style.display = "none";
      });
    }
    ["ep-account", "ep-action", "ep-save-mode", "ep-visibility", "ep-allowsave", "ep-tk-comment", "ep-tk-duet", "ep-tk-stitch", "ep-bili-copyright", "ep-sh-link-type", "ep-sh-mark-tag", "ep-sh-original", "ep-sh-mount-policy"].forEach(key => { const el = $(key); if (el) enhanceSelect(el); });
    enhanceDateTime($("ep-when"));
    _uiOpen(isLocalDraft ? "编辑本地草稿" : "编辑发布任务", `当前已附 ${task.media_count || 0} 个媒体文件。可调整文案、自定义封面、草稿/发布模式与附件。`, {
      okText: "保存修改", wide: true, icon: "i-send",
      submit: async value => {
        if (!value.account_id) uiEditorError("请选择发布账号", "ep-account");
        const payload = { ...value, scheduled_at: scheduleToApi(value.scheduled_at) };
        const newCoverFile = epCoverInput && epCoverInput.files && epCoverInput.files[0];
        if (newCoverFile) {
          payload.cover_path = await uploadSingleCoverFile(newCoverFile);
        } else if (epCoverRemoved) {
          payload.cover_path = "";
        }
        const newMediaFiles = Array.from(($("ep-media-files") && $("ep-media-files").files) || []);
        if (newMediaFiles.length) {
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
  toast(value.keep_draft ? "本地草稿已保存" : "发布任务已更新", "ok"); refreshPublish();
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

function renderPublishRows() {
  const tbody = $("pub-table");
  if (!tbody) return;
  const filter = $("pub-status-filter")?.value || "";
  const query = ($("pub-task-search")?.value || "").trim();
  const allRows = Array.isArray(PUBLISH_TASKS) ? PUBLISH_TASKS : [];
  const rows = pubFilteredRows();
  if ($("tb-pub")) $("tb-pub").textContent = allRows.length;
  if ($("pub-task-count")) {
    $("pub-task-count").textContent = !allRows.length
      ? ""
      : (query || filter)
        ? `显示 ${fmtNum(rows.length)} / ${fmtNum(allRows.length)} 条`
        : `共 ${fmtNum(allRows.length)} 条`;
  }
  tbody.innerHTML = rows.map(t => {
    const accObj = (typeof findAnyAccount === "function" && findAnyAccount(t.account_id)) || ACCOUNTS.find(a => a.id === t.account_id);
    const pubAcc = accObj ? (accObj.alias || accObj.nickname || `账号 #${t.account_id}`) : (t.account_id ? `账号 #${t.account_id}` : "—");
    const pfBadge = GLOBAL_MODE ? `<span class="mx-mini-pf inline" style="margin-right:6px">${esc(PF_NAME[t.platform] || t.platform)}</span>` : "";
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
      metaBadges.push(`<img class="pub-cover-thumb" src="${coverSrc}" alt="自定义封面" title="点击预览自定义封面" onclick="openPubCoverPreview(${t.id}, ${jsArg(t.title || '自定义封面')})">`);
      metaBadges.push(`<span class="pub-badge-mini cover" title="${esc(t.cover_name || '已设置自定义封面')}">自定义封面</span>`);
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
      ? `<span class="mut">未选素材（草稿）</span>`
      : ((t.platform === "twitter" || t.platform === "facebook") && !(t.media_count || 0)
        ? "纯文本"
        : `${t.media_type === "video" ? "视频" : "图文"} · <span class="mut num">${t.media_count || 0}</span>`);
    const openInCreatorBrowser = Boolean(
      isPlatformDraft
      || ["kuaishou", "shipinhao", "tiktok"].includes(t.platform)
      || (t.platform === "bilibili" && String(t.result_url || "").includes("member.bilibili.com"))
    );
    const resultLink = t.result_url
      ? (openInCreatorBrowser
        ? ` <a href="javascript:void(0)" onclick="openPubInBrowser(${Number(t.account_id)}, ${jsArg(t.result_url)}, ${jsArg(t.platform)}, ${jsArg(t.publish_action || 'publish')})">${isPlatformDraft ? "打开草稿箱" : "查看"}</a>`
        : ` <a href="${esc(safeHttpUrl(t.result_url))}" target="_blank" rel="noopener noreferrer">查看</a>`)
      : "";
    const runLabel = isPlatformDraft ? "立即存草稿" : "立即发布";
    const selectable = pubIsRemovableTask(t);
    const checked = PUB_SELECTED_TASKS.has(t.id);
    return `<tr data-pub-id="${t.id}"${checked ? ' class="is-selected"' : ""}>
    <td class="task-check-cell"><input type="checkbox" ${selectable ? "" : "disabled"} ${checked ? "checked" : ""} onchange="onPubTaskSelect(${t.id}, this.checked)" aria-label="选择发布任务 #${t.id}"></td>
    <td class="wrap" style="max-width:250px"><b>${esc(t.title || "(无标题)")}</b>${metaBadges.length ? `<div class="pub-meta-badges">${metaBadges.join("")}</div>` : ""}</td>
    <td>${pfBadge}${esc(pubAcc)}</td>
    <td>${mediaCell}</td>
    <td>${t.source_platform ? esc(PF_NAME[t.source_platform] || t.source_platform) + " 转发" : "手动"}</td>
    <td class="mut num">${t.scheduled_at ? new Date(t.scheduled_at).toLocaleString() : "尽快"}${t.next_allowed_at ? `<div class="mut" title="预约保持不变，同时等待风控间隔结束">风控最早 ${esc(riskTime(t.next_allowed_at))}</div>` : ""}</td>
    <td><span class="pill ${pubStatusPill(t)}">${pubStatusLabel(t)}</span>${t.error ? ` <span class="warn-ic" title="${esc(t.error)}">${ic("i-info")}</span>` : ""}${resultLink}${t.status === "publishing" ? `<div class="mut" id="pub-stage-${t.id}" style="margin-top:4px;white-space:normal;max-width:240px">${esc(stageText)}</div>${stepsHtml}` : (t.status === "pending" && t.blocked_reason ? `<div class="mut" style="margin-top:4px;white-space:normal;max-width:220px;color:var(--warn)">${esc(t.blocked_reason)}</div>` : "")}</td>
    <td class="acttd">
      ${isLocalDraft ? `<button class="ghost sm" onclick="enqueuePublish(${t.id})">${isPlatformDraft ? "加入草稿队列" : "入队发布"}</button>` : ""}
      ${(isLocalDraft || ["pending", "failed"].includes(t.status)) ? `<button class="ghost sm" onclick="runPublish(${t.id})">${runLabel}</button>` : ""}
      ${["draft", "pending", "failed", "canceled"].includes(t.status) ? `<button class="ghost sm" onclick="editPublish(${t.id})">${t.schedule_needs_confirmation ? "确认预约时间" : "编辑"}</button>` : ""}
      ${t.status === "uncertain" ? `<button class="ghost sm" onclick="resolveTaskResult('publishes',${t.id})">核对结果</button>` : t.status === "publishing" ? "" : `<button class="ghost sm danger" onclick="delPublish(${t.id})">${ic("i-trash")}删除</button>`}
    </td></tr>`;
  }).join("") || empty(8, (query || filter) ? "没有匹配的发布任务" : "暂无发布任务", "i-send",
      (query || filter) ? "可调整搜索关键词或切换状态筛选"
      : PLATFORM === "kuaishou" ? "上传图集/视频加入队列或存为本地草稿(发布到快手创作平台)"
      : PLATFORM === "douyin" ? "上传图集/视频加入队列或存为本地草稿(发布到抖音创作平台)"
      : PLATFORM === "tiktok" ? "上传单个视频加入队列或存为本地草稿(发布到 TikTok Studio)"
      : PLATFORM === "bilibili" ? "上传视频稿件或图文动态加入队列或存为本地草稿(发布到哔哩哔哩创作中心)"
      : PLATFORM === "instagram" ? "上传单图 / 轮播 / Reels / Story 加入队列(发布到 Instagram)"
      : PLATFORM === "twitter" ? "编写纯文本推文，或上传最多 4 图 / 单个视频加入队列(发布到 X / Twitter)"
      : PLATFORM === "facebook" ? "编写纯文本帖子，或上传最多 20 图 / 单个视频加入队列(发布到 Facebook 主页/公共主页/群组/Story)"
      : PLATFORM === "youtube" ? "上传视频或 Shorts 加入队列(通过 YouTube Studio 自动完成填写与发布)"
      : "上传图集/视频加入队列、存为本地草稿，或在作品列表一键跨平台转发");
  syncPubSelectionBar();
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
  const allRows = Array.isArray(PUBLISH_TASKS) ? PUBLISH_TASKS : [];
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
  const accs = target === "xhs"
    ? all.filter(a => a.has_creator)
    : all.filter(a => a.has_storage || a.has_creator);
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
    visibility: $("rp-visibility") ? $("rp-visibility").value : "public",
    allow_save: $("rp-allowsave") ? $("rp-allowsave").value !== "0" : true,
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

// 16-autocomment-queue-boot.js — 自动评论规则、试跑预览、审核重写、统一任务队列、轮询主循环及 CreatorHubBridge。
// ─── 自动评论 ───
let AC_RULES = [];
let AC_TASKS = [];
let AC_TASK_STATS = null;
let AC_POLICY_META = null;
let AC_REVIEW_USER_CHOICE = null;
let AC_REVIEW_PLATFORM = "";
const AC_SELECTED_TASKS = new Set();

const AC_MODE_T = { auto_reply: "自动回复", auto_comment: "自动评论" };
const AC_KIND_T = { self: "自己近期作品", work: "指定作品", creator: "指定博主", keyword: "关键词" };
const AC_COMPOSE_T = {
  template_only: "本地模板",
  ai_with_fallback: "AI 优先",
  ai_only_draft: "纯 AI (草稿兜底)",
  ai_only_skip: "纯 AI (失败跳过)",
};
const AC_SCOPE_T = { all: "全部评论", top_only: "仅一级评论", reply_only: "仅二级回复" };
const AC_SRC_META = {
  ai: ["AI 生成", "ai"],
  template: ["本地模板", ""],
  ai_fallback: ["AI 失败回退模板", "fallback"],
  ai_empty_draft: ["AI 失败待填", "empty"],
  manual: ["人工编辑", ""],
};
const AC_TASK_ST = { draft: "草稿待审", pending: "排队中", doing: "发送中", uncertain: "结果待确认", done: "已发送", failed: "失败", canceled: "已取消" };
const AC_TASK_PILL = { draft: "downloading", pending: "pending", doing: "downloading", uncertain: "downloading", done: "done", failed: "failed", canceled: "invalid" };
const AC_KEYWORD_PLATFORMS = ["xhs", "bilibili", "instagram", "twitter", "facebook", "youtube"];

function acKindOptionsFor(platform, mode) {
  if (mode === "auto_comment") {
    let html = '<option value="creator">指定博主</option>';
    if (AC_KEYWORD_PLATFORMS.includes(platform)) html += '<option value="keyword">搜索关键词</option>';
    return html;
  }
  return '<option value="self">自己近期作品</option><option value="work">指定作品</option>';
}
function acTargetMeta(platform, mode, kind) {
  const xhs = platform === "xhs", bili = platform === "bilibili", ig = platform === "instagram", tw = platform === "twitter", fb = platform === "facebook", yt = platform === "youtube";
  if (mode === "auto_reply") {
    if (kind === "self") return { show: false, label: "目标", ph: "" };
    return {
      show: true,
      label: xhs ? "笔记链接 / id" : tw ? "推文链接 / status_id" : fb ? "帖子 / Reel / Watch 链接" : yt ? "YouTube 视频 / Shorts 链接" : "作品链接 / id",
      ph: xhs ? "explore 链接 / xhslink / note_id" : bili ? "视频链接 / BV或av号 / opus链接" : ig ? "instagram.com/p/... 或 /reel/... 链接" : tw ? "x.com/.../status/... 链接或数字推文 ID" : fb ? "facebook.com 帖子/Reel/Watch 链接或 fb.watch 短链" : yt ? "youtube.com/watch?v=...、youtu.be/... 或 /shorts/..." : "作品链接 / 短链 / 数字 id",
    };
  }
  if (kind === "keyword") {
    return {
      show: true,
      label: "搜索关键词",
      ph: tw ? "例如:AI agent / #buildinpublic" : fb ? "例如:跨境电商 / marketing tips" : yt ? "例如:AI tutorial / tech review" : ig ? "例如:#travel / skincare" : "例如:露营装备 / 口红试色",
    };
  }
  return {
    show: true,
    label: xhs ? "博主主页 / id" : bili ? "UP 主空间主页 / mid" : (ig || tw) ? "创作者主页 / @username" : fb ? "主页 / 公共主页 / 群组链接" : yt ? "YouTube 频道 / @handle" : "博主主页 / sec_uid",
    ph: xhs ? "主页链接 / xhslink / user_id" : bili ? "space.bilibili.com 链接 / mid" : ig ? "instagram.com/<username> 或 @username" : tw ? "x.com/<username> 或 @username" : fb ? "facebook.com/<page>、/groups/<id> 或 profile.php?id=..." : yt ? "youtube.com/@handle 或 /channel/UC..." : "主页链接 / 短链 / sec_uid",
  };
}
function acParseKwInput(text) {
  return String(text || "").split(/[,，、;；\r\n]+/).map(s => s.trim()).filter(Boolean);
}
function acNeedsTemplates(composeMode) {
  return composeMode === "template_only" || composeMode === "ai_with_fallback";
}
function acUsesAi(composeMode) {
  return composeMode !== "template_only";
}
function acPresetOptionsHtml(selectedId = "") {
  const presets = AC_POLICY_META?.ai_presets || [];
  const defId = AC_POLICY_META?.ai_default_preset_id || "natural_cn";
  const defName = (presets.find(p => p.id === defId) || {}).name || "默认人设";
  const opts = [`<option value="">跟随全局默认（${esc(defName)}）</option>`];
  presets.forEach(p => {
    opts.push(`<option value="${esc(p.id)}"${p.id === selectedId ? " selected" : ""}>${esc(p.name)}${p.builtin ? "" : "（自定义）"}</option>`);
  });
  if (selectedId && !presets.some(p => p.id === selectedId)) {
    opts.push(`<option value="${esc(selectedId)}" selected>${esc(selectedId)}</option>`);
  }
  return opts.join("");
}
function acChannelOptionsHtml(selectedId = "") {
  const channels = AC_POLICY_META?.ai_channels?.channels || [];
  const opts = [`<option value="">跟随「设置 → AI 文案」默认路由</option>`];
  channels.forEach(c => {
    opts.push(`<option value="${esc(c.id)}"${c.id === selectedId ? " selected" : ""}>${esc(c.display_name)} · ${esc(c.model || "未选模型")}</option>`);
  });
  if (selectedId && !channels.some(c => c.id === selectedId)) {
    opts.push(`<option value="${esc(selectedId)}" selected>渠道 ${esc(selectedId)}</option>`);
  }
  return opts.join("");
}
function populateAcAiSelectors() {
  if ($("ac-ai-preset")) {
    const prev = $("ac-ai-preset").value;
    $("ac-ai-preset").innerHTML = acPresetOptionsHtml(prev);
  }
  if ($("ac-ai-channel")) {
    const prev = $("ac-ai-channel").value;
    $("ac-ai-channel").innerHTML = acChannelOptionsHtml(prev);
  }
  csSyncAll();
}
function openAcEngineReviewSettings(policyOverride = null) {
  const p = policyOverride || AC_POLICY_META?.policy;
  const pf = p?.platform || PLATFORM;
  const focusId = p?.xhs_manual_only
    ? "engine-xhs_comment_write_mode"
    : (pf === "xhs" ? "engine-xhs_comment_review_before_publish" : "");
  if ($("uimodal") && getComputedStyle($("uimodal")).display !== "none" && typeof _uiClose === "function") {
    _uiClose(null);
  }
  if (typeof openEngineSettingsSection === "function") {
    openEngineSettingsSection(focusId);
  }
}
function resetAcReviewDefaultForPlatform(pf = PLATFORM) {
  AC_REVIEW_PLATFORM = pf;
  AC_REVIEW_USER_CHOICE = null;
  const cb = $("ac-review");
  if (cb) {
    cb.disabled = false;
    cb.checked = pf === "xhs";
  }
  syncAcCreatePolicySummary();
}
function onAcReviewToggle() {
  AC_REVIEW_PLATFORM = PLATFORM;
  AC_REVIEW_USER_CHOICE = Boolean($("ac-review")?.checked);
  syncAcCreatePolicySummary();
}
function renderAcPolicyBars() {
  const p = AC_POLICY_META?.policy;
  if (!p || p.platform !== PLATFORM) return;
  const aiTxt = !p.ai_enabled
    ? "AI 文案总开关未开启"
    : p.ai_route?.ready
      ? `AI 已就绪（${p.ai_route.label}）`
      : `AI 未就绪（${p.ai_route?.reason || "未配置模型"}）`;
  const capParts = [];
  if (p.account_daily_cap > 0) capParts.push(`账号每日上限 ${p.account_daily_cap} 条`);
  if (p.account_hourly_cap > 0) capParts.push(`每小时 ${p.account_hourly_cap} 条`);
  if (p.risk_comment_min_gap_seconds > 0 || p.legacy_comment_min_gap_seconds > 0) {
    capParts.push(`全局最小间隔 ${Math.max(p.risk_comment_min_gap_seconds, p.legacy_comment_min_gap_seconds)} 秒`);
  }
  const limitTxt = capParts.length ? capParts.join(" · ") : "风控评论限额未开启（仅按规则自身参数）";
  const xhsLocked = Boolean(p.xhs_manual_only || p.xhs_review_forced);
  const reviewTxt = p.xhs_manual_only
    ? "小红书当前为「仅保存草稿」模式，不会自动发送（可在采集与运行设置修改）"
    : p.xhs_review_forced
      ? "小红书已开启「全局强制先审」，将覆盖单条规则设置并全部先入草稿（可在采集与运行设置关闭）"
      : "审核状态由各规则自身「发布前审核」开关决定";

  const rulesBar = $("ac-rules-policy-bar");
  if (rulesBar) {
    rulesBar.dataset.state = ((p.ai_enabled && !p.ai_route?.ready) || xhsLocked) ? "warn" : "ok";
    if ($("ac-rules-policy-title")) $("ac-rules-policy-title").textContent = `${PF_NAME[PLATFORM] || PLATFORM} 生效策略 · ${aiTxt}`;
    if ($("ac-rules-policy-desc")) $("ac-rules-policy-desc").textContent = `${limitTxt} · ${reviewTxt}`;
  }
  syncAcCreatePolicySummary();
}
function syncAcCreatePolicySummary() {
  const rawPolicy = AC_POLICY_META?.policy;
  const p = (rawPolicy && rawPolicy.platform === PLATFORM) ? rawPolicy : null;
  if (AC_REVIEW_PLATFORM !== PLATFORM) {
    AC_REVIEW_PLATFORM = PLATFORM;
    AC_REVIEW_USER_CHOICE = null;
  }
  const userReviewChoice = AC_REVIEW_USER_CHOICE !== null ? AC_REVIEW_USER_CHOICE : (PLATFORM === "xhs");
  const xhsManualOnly = Boolean(p?.xhs_manual_only);
  const xhsReviewForced = Boolean(p?.xhs_review_forced);
  const reviewLocked = xhsManualOnly || xhsReviewForced;

  const reviewCb = $("ac-review");
  if (reviewCb) {
    reviewCb.disabled = reviewLocked;
    reviewCb.checked = reviewLocked ? true : userReviewChoice;
  }
  if ($("ac-review-row")) $("ac-review-row").classList.toggle("is-locked", reviewLocked);
  if ($("ac-review-title")) {
    $("ac-review-title").textContent = reviewLocked
      ? "发布前先存草稿人工审核（已被全局设置锁定）"
      : "发布前先存草稿人工审核";
  }
  if ($("ac-review-unlock-btn")) {
    $("ac-review-unlock-btn").hidden = !reviewLocked;
    $("ac-review-unlock-btn").textContent = xhsManualOnly ? "去修改发送方式 →" : "去设置关闭 →";
  }
  if ($("ac-review-help")) {
    $("ac-review-help").textContent = xhsManualOnly
      ? "当前小红书评论通道为「仅保存草稿」，无论单条规则如何设置，所有任务均只存草稿不会自动发送。"
      : xhsReviewForced
        ? "当前「设置 → 采集与运行」开启了小红书全局强制先审，将覆盖单条规则设置；关闭全局锁后即可自由切换。"
        : PLATFORM === "xhs"
          ? "小红书新建规则默认勾选以降低风控；取消勾选后，新生成的评论将直接排队发送。"
          : "推荐开启：生成后进入「任务与审核」核对原文与拟发文案，通过后再按节流发出。";
  }

  const banner = $("ac-create-policy-banner");
  if (!banner || !p) return;
  const cm = $("ac-compose-mode")?.value || "template_only";
  const ruleGap = Math.max(1, Number($("ac-gap")?.value) || 90);
  const ruleCap = Math.max(0, Number($("ac-cap")?.value) || 0);
  const effGap = Math.max(ruleGap, p.risk_comment_min_gap_seconds || 0, p.legacy_comment_min_gap_seconds || 0);
  const reviewOn = reviewLocked || userReviewChoice;
  const warnReasons = [];
  if (acUsesAi(cm) && !p.ai_enabled) warnReasons.push("当前选了 AI 生成，但「设置 → AI 文案」总开关尚未开启");
  else if (acUsesAi(cm) && !p.ai_route?.ready) warnReasons.push(`AI 模型未就绪（${p.ai_route?.reason || "请先配置"}）`);

  const accId = Number($("ac-acc")?.value || 0);
  const acc = ACCOUNTS.find(a => a.id === accId);
  if ($("ac-mode")?.value === "auto_comment" && acc && String(acc.account_role || "hybrid").toLowerCase() === "publish") {
    warnReasons.push("所选账号为「发布主号 (publish)」，不允许创建主动评论规则");
  }
  if (xhsManualOnly) {
    warnReasons.push("小红书评论发送方式为「仅保存草稿」，生成的任务不会自动发送");
  } else if (xhsReviewForced) {
    warnReasons.push("小红书已开启「全局强制先审」，将覆盖单条规则设置并全部先入草稿");
  }
  banner.dataset.state = warnReasons.length ? "warn" : "ok";
  if ($("ac-create-policy-title")) {
    $("ac-create-policy-title").textContent = warnReasons.length
      ? `配置提醒：${warnReasons[0]}`
      : `生效预览：最小间隔 ${effGap} 秒 · ${ruleCap === 0 ? "规则日限不单独限制" : `规则日限 ${ruleCap} 条`}${p.account_daily_cap ? `（账号总上限 ${p.account_daily_cap} 条）` : ""} · ${reviewOn ? "先审后发" : "生成即排队"}`;
  }
  if ($("ac-create-policy-desc")) {
    $("ac-create-policy-desc").textContent = warnReasons.length > 1
      ? warnReasons.join("；")
      : `AI 路由：${p.ai_enabled ? (p.ai_route?.label || "未配置") : "未启用"} · 扫描范围默认最近 ${p.global_recent_works} 条作品 / ${p.global_recent_days} 天。`;
  }
}
async function refreshAcPolicyMeta() {
  const reqPlatform = PLATFORM;
  try {
    const data = await api("/api/comment-rules/effective-policy?platform=" + encodeURIComponent(reqPlatform));
    if (reqPlatform !== PLATFORM) return;
    AC_POLICY_META = data;
    populateAcAiSelectors();
    renderAcPolicyBars();
  } catch (e) {}
}
function onAcComposeModeChange() {
  const cm = $("ac-compose-mode")?.value || "template_only";
  if ($("ac-ai-opts")) $("ac-ai-opts").hidden = !acUsesAi(cm);
  if ($("ac-tpl-label")) {
    $("ac-tpl-label").textContent = acNeedsTemplates(cm)
      ? (cm === "ai_with_fallback" ? "本地回退模板（必填，AI 失败时自动回退）" : "本地文案模板（每行一条，必填）")
      : "本地文案模板（当前纯 AI 模式可留空）";
  }
  syncAcCreatePolicySummary();
  csSyncAll();
}
function previewAcTemplates(textareaId) {
  const raw = ($(textareaId)?.value || "").split("\n").map(s => s.trim()).filter(Boolean);
  if (!raw.length) { toast("请先输入至少一条模板再预览", "info"); return; }
  const picked = raw[Math.floor(Math.random() * raw.length)];
  const expanded = picked.replace(/\{([^{}|]+(?:\|[^{}|]+)+)\}/g, (_, g) => {
    const parts = g.split("|"); return parts[Math.floor(Math.random() * parts.length)];
  }).replaceAll("{nick}", "山风旅人").replaceAll("{kw}", "露营").replaceAll("{author}", "户外达人").replaceAll("{work_title}", "轻量化天幕实测");
  toast("随机渲染示例：" + expanded, "info", 5500);
}
function onAcMode() {
  const k = $("ac-kind"); if (!k) return;
  const prev = k.value;
  k.innerHTML = acKindOptionsFor(PLATFORM, $("ac-mode").value);
  if ([...k.options].some(o => o.value === prev)) k.value = prev;
  onAcKind();
}
function syncAcFilterLinkage() {
  const matchMode = $("ac-match-mode")?.value || "any";
  const kwInput = $("ac-include-kw");
  const kwWrap = $("ac-include-kw-wrap");
  const disabled = matchMode === "all";
  if (kwInput) {
    kwInput.disabled = disabled;
    kwInput.placeholder = disabled
      ? "当前为「不过滤」模式，包含关键词不生效"
      : "例如：链接, 哪里买, 教程, 多少钱（留空=不限）";
  }
  if (kwWrap) kwWrap.style.opacity = disabled ? "0.55" : "";
  const isSingleWork = $("ac-mode")?.value === "auto_reply" && $("ac-kind")?.value === "work";
  if ($("ac-recent-works-wrap")) $("ac-recent-works-wrap").style.display = isSingleWork ? "none" : "";
  if ($("ac-recent-days-wrap")) $("ac-recent-days-wrap").style.display = isSingleWork ? "none" : "";
}
function onAcKind() {
  const mode = $("ac-mode").value, kind = $("ac-kind").value;
  const meta = acTargetMeta(PLATFORM, mode, kind);
  $("ac-target-wrap").style.display = meta.show ? "" : "none";
  $("ac-target-label").textContent = meta.label;
  $("ac-target").placeholder = meta.ph;
  if ($("ac-scope-wrap")) $("ac-scope-wrap").style.display = mode === "auto_reply" ? "" : "none";
  onAcComposeModeChange();
  syncAcFilterLinkage();
  syncAcCreatePolicySummary();
  csSyncAll();
}
function populateAcAccount() {
  const sel = $("ac-acc"); if (!sel) return;
  sel.innerHTML = accOptions(ACCOUNTS, `请选择${PF_NAME[PLATFORM] || "当前平台"}账号(必选)`);
  if (ACCOUNTS.length) sel.value = String(ACCOUNTS[0].id);
  syncAcCreatePolicySummary();
  csSyncAll();
}
async function addCommentRule() {
  const acc = $("ac-acc").value;
  if (!acc) { toast("请选择账号", "err"); return; }
  const compose_mode = $("ac-compose-mode")?.value || "template_only";
  const templates = $("ac-templates").value.split("\n").map(s => s.trim()).filter(Boolean);
  if (acNeedsTemplates(compose_mode) && !templates.length) {
    toast("当前文案模式需至少写一条模板（如只需 AI 可切换为「仅用 AI」）", "err");
    return;
  }
  const inc = acParseKwInput($("ac-include-kw")?.value || "");
  const exc = acParseKwInput($("ac-skip")?.value || "");
  const activePolicy = (AC_POLICY_META?.policy?.platform === PLATFORM) ? AC_POLICY_META.policy : null;
  const reviewLocked = Boolean(activePolicy && (activePolicy.xhs_review_forced || activePolicy.xhs_manual_only));
  const requireReviewVal = reviewLocked
    ? Boolean(AC_REVIEW_USER_CHOICE !== null ? AC_REVIEW_USER_CHOICE : (PLATFORM === "xhs"))
    : Boolean($("ac-review").checked);
  const body = {
    platform: PLATFORM,
    name: ($("ac-name")?.value || "").trim(),
    mode: $("ac-mode").value,
    account_id: +acc,
    target_kind: $("ac-kind").value,
    target: $("ac-target").value.trim(),
    templates,
    compose_mode,
    use_ai: acUsesAi(compose_mode),
    ai_channel_id: $("ac-ai-channel")?.value || "",
    ai_model: ($("ac-ai-model")?.value || "").trim(),
    ai_preset_id: $("ac-ai-preset")?.value || "",
    ai_prompt: ($("ac-ai-prompt")?.value || "").trim(),
    ai_max_chars: Math.max(0, Number($("ac-ai-max-chars")?.value) || 0),
    require_review: requireReviewVal,
    match_mode: $("ac-match-mode")?.value || "any",
    include_keywords: inc,
    exclude_keywords: exc,
    reply_filter: inc.join(", "),
    skip_keywords: exc.join(", "),
    comment_scope: $("ac-comment-scope")?.value || "all",
    min_source_length: Math.max(0, Number($("ac-min-len")?.value) || 0),
    max_source_age_hours: Math.max(0, Number($("ac-max-age")?.value) || 0),
    recent_works: Math.max(0, Number($("ac-recent-works")?.value) || 0),
    recent_days: Math.max(0, Number($("ac-recent-days")?.value) || 0),
    daily_cap: Math.max(0, Number($("ac-cap").value) || 0),
    min_gap_seconds: Math.max(1, Number($("ac-gap").value) || 90),
    max_per_run: Math.max(1, Number($("ac-max").value) || 5),
    interval_seconds: Math.max(60, Number($("ac-interval").value) || 1800),
    enabled: false,
  };
  await withBusy(evtBtn(), "创建中", async () => {
    try {
      await api("/api/comment-rules", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      if ($("ac-name")) $("ac-name").value = "";
      $("ac-templates").value = ""; $("ac-target").value = "";
      if ($("ac-ai-prompt")) $("ac-ai-prompt").value = "";
      if ($("ac-include-kw")) $("ac-include-kw").value = "";
      if ($("ac-skip")) $("ac-skip").value = "";
      resetAcReviewDefaultForPlatform(PLATFORM);
      $("ac-msg").textContent = "规则已创建（默认关闭），点「试跑预览」核对命中与文案后再启用 ✓";
      toast("规则已创建", "ok"); refreshCommentRules();
      globalThis.CreatorHubWorkbench?.completed?.("autocomment");
    } catch (e) { $("ac-msg").textContent = "失败: " + e.message; toast("创建失败:" + e.message, "err"); }
  });
}

// ─── 编辑规则:独立弹窗（与新建完全同源，支持全平台与全部新字段）───
let EM_PF = "douyin";
function emOnMode() {
  const k = $("em-kind"); if (!k) return;
  const prev = k.value;
  k.innerHTML = acKindOptionsFor(EM_PF, $("em-mode").value);
  if ([...k.options].some(o => o.value === prev)) k.value = prev;
  emOnKind();
}
function emSyncFilterLinkage() {
  const disabled = ($("em-match-mode")?.value || "any") === "all";
  const kwInput = $("em-include-kw");
  const kwWrap = $("em-include-kw-wrap");
  if (kwInput) {
    kwInput.disabled = disabled;
    kwInput.placeholder = disabled ? "当前为「不过滤」模式，包含关键词不生效" : "逗号/中文逗号/换行分隔，留空不限";
  }
  if (kwWrap) kwWrap.style.opacity = disabled ? "0.55" : "";
  const isSingleWork = $("em-mode")?.value === "auto_reply" && $("em-kind")?.value === "work";
  if ($("em-recent-works-wrap")) $("em-recent-works-wrap").style.display = isSingleWork ? "none" : "";
  if ($("em-recent-days-wrap")) $("em-recent-days-wrap").style.display = isSingleWork ? "none" : "";
}
function emOnKind() {
  const mode = $("em-mode").value, kind = $("em-kind").value;
  const meta = acTargetMeta(EM_PF, mode, kind);
  $("em-target-wrap").style.display = meta.show ? "" : "none";
  $("em-target-label").textContent = meta.label;
  $("em-target").placeholder = meta.ph;
  if ($("em-scope-wrap")) $("em-scope-wrap").style.display = mode === "auto_reply" ? "" : "none";
  emSyncFilterLinkage();
  csSyncAll();
}
function emOnComposeMode() {
  const cm = $("em-compose-mode")?.value || "template_only";
  if ($("em-ai-opts")) $("em-ai-opts").hidden = !acUsesAi(cm);
  if ($("em-tpl-label")) {
    $("em-tpl-label").textContent = acNeedsTemplates(cm)
      ? (cm === "ai_with_fallback" ? "本地回退模板（必填）" : "本地文案模板（必填）")
      : "本地文案模板（纯 AI 模式可留空）";
  }
  csSyncAll();
}
function editRule(id) {
  const r = AC_RULES.find(x => x.id === id); if (!r) return;
  EM_PF = r.platform;
  const accOpts = accOptions(ACCOUNTS.filter(a => a.platform === EM_PF), `请选择${PF_NAME[EM_PF] || "对应平台"}账号`);
  const activePolicy = (AC_POLICY_META?.policy?.platform === EM_PF) ? AC_POLICY_META.policy : null;
  const emManualOnly = EM_PF === "xhs" && Boolean(activePolicy?.xhs_manual_only);
  const emReviewForced = EM_PF === "xhs" && Boolean(activePolicy?.xhs_review_forced);
  const emReviewLocked = emManualOnly || emReviewForced;
  new Promise(res => {
    _uiResolve = res; _uiCancelVal = null;
    _uiGetVal = () => {
      const compose_mode = $("em-compose-mode").value || "template_only";
      const inc = acParseKwInput($("em-include-kw").value);
      const exc = acParseKwInput($("em-skip").value);
      return {
        name: $("em-name").value.trim(),
        mode: $("em-mode").value,
        target_kind: $("em-kind").value,
        target: $("em-target").value.trim(),
        account_id: +$("em-acc").value || null,
        templates: $("em-templates").value.split("\n").map(s => s.trim()).filter(Boolean),
        compose_mode,
        use_ai: acUsesAi(compose_mode),
        ai_channel_id: $("em-ai-channel").value || "",
        ai_model: $("em-ai-model").value.trim(),
        ai_preset_id: $("em-ai-preset").value || "",
        ai_prompt: $("em-ai-prompt").value.trim(),
        ai_max_chars: Math.max(0, Number($("em-ai-max-chars").value) || 0),
        require_review: emReviewLocked ? !!r.require_review : $("em-review").checked,
        match_mode: $("em-match-mode").value || "any",
        include_keywords: inc,
        exclude_keywords: exc,
        reply_filter: inc.join(", "),
        skip_keywords: exc.join(", "),
        comment_scope: $("em-comment-scope").value || "all",
        min_source_length: Math.max(0, Number($("em-min-len").value) || 0),
        max_source_age_hours: Math.max(0, Number($("em-max-age").value) || 0),
        recent_works: Math.max(0, Number($("em-recent-works").value) || 0),
        recent_days: Math.max(0, Number($("em-recent-days").value) || 0),
        daily_cap: Math.max(0, Number($("em-cap").value) || 0),
        min_gap_seconds: Math.max(1, Number($("em-gap").value) || 90),
        max_per_run: Math.max(1, Number($("em-max").value) || 5),
        interval_seconds: Math.max(60, Number($("em-interval").value) || 1800),
      };
    };
    $("ui-body").innerHTML = `
      <fieldset class="ui-form-group"><legend>规则与对象</legend>
        <div><label class="field" for="em-name">规则名称</label><input id="em-name" maxlength="100" placeholder="便于识别这条规则"></div>
        <div class="form-grid">
          <div><label class="field" for="em-mode">互动方式</label><select id="em-mode" onchange="emOnMode()"><option value="auto_reply">回复自己作品的评论</option><option value="auto_comment">评论其他人的作品</option></select></div>
          <div><label class="field" for="em-kind">目标范围</label><select id="em-kind" onchange="emOnKind()"></select></div>
        </div>
        <div><label class="field" for="em-acc">使用账号</label><select id="em-acc">${accOpts}</select></div>
        <div id="em-target-wrap"><label class="field" id="em-target-label" for="em-target">目标</label><input id="em-target"></div>
      </fieldset>
      <fieldset class="ui-form-group"><legend>文案与 AI</legend>
        <div><label class="field" for="em-compose-mode">生成方式</label><select id="em-compose-mode" onchange="emOnComposeMode()">
          <option value="template_only">仅使用本地模板库</option>
          <option value="ai_with_fallback">AI 生成优先，失败回退模板</option>
          <option value="ai_only_draft">仅用 AI，失败存空草稿待人工处理</option>
          <option value="ai_only_skip">仅用 AI，失败跳过</option>
        </select></div>
        <div id="em-ai-opts" class="stack" style="gap:10px" hidden>
          <div class="form-grid">
            <div><label class="field" for="em-ai-preset">文案人设预设</label><select id="em-ai-preset">${acPresetOptionsHtml(r.ai_preset_id || "")}</select></div>
            <div><label class="field" for="em-ai-max-chars">回复字数上限（0=跟随预设）</label><input type="number" id="em-ai-max-chars" min="0" max="300"></div>
            <div><label class="field" for="em-ai-channel">指定模型渠道</label><select id="em-ai-channel">${acChannelOptionsHtml(r.ai_channel_id || "")}</select></div>
            <div><label class="field" for="em-ai-model">指定模型 ID（可选）</label><input id="em-ai-model" maxlength="160" placeholder="留空跟随默认"></div>
          </div>
          <div><label class="field" for="em-ai-prompt">规则专属 AI 指令</label><textarea id="em-ai-prompt" rows="2" maxlength="2000" placeholder="可选补充指令"></textarea></div>
        </div>
        <div>
          <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:4px"><label class="field" id="em-tpl-label" for="em-templates" style="margin:0">文案模板</label><button type="button" class="ghost sm" onclick="previewAcTemplates('em-templates')">随机预览</button></div>
          <textarea id="em-templates" rows="4" aria-describedby="em-templates-hint"></textarea>
          <p class="field-help" id="em-templates-hint">每行一条，支持 {nick}、{kw}、{author}、{work_title} 和随机词组 {好|不错|赞}。</p>
        </div>
      </fieldset>
      <fieldset class="ui-form-group"><legend>筛选与发现范围</legend>
        <div class="form-grid">
          <div><label class="field" for="em-match-mode">包含词匹配方式</label><select id="em-match-mode" onchange="emSyncFilterLinkage()">
            <option value="any">命中任一包含词</option><option value="all_terms">同时命中全部词</option><option value="regex">正则匹配</option><option value="all">不过滤</option>
          </select></div>
          <div id="em-scope-wrap"><label class="field" for="em-comment-scope">评论层级</label><select id="em-comment-scope">
            <option value="all">全部评论</option><option value="top_only">仅一级顶层评论</option><option value="reply_only">仅二级子评论</option>
          </select></div>
          <div id="em-include-kw-wrap"><label class="field" for="em-include-kw">包含关键词</label><input id="em-include-kw" placeholder="逗号/中文逗号/换行分隔，留空不限"></div>
          <div><label class="field" for="em-skip">排除 / 跳过关键词</label><input id="em-skip" placeholder="命中任一即跳过"></div>
          <div><label class="field" for="em-min-len">最少字数（0=不限）</label><input type="number" id="em-min-len" min="0" max="500"></div>
          <div><label class="field" for="em-max-age">最近 N 小时内（0=按天）</label><input type="number" id="em-max-age" min="0" max="8760"></div>
          <div id="em-recent-works-wrap"><label class="field" for="em-recent-works">扫描近期作品数（0=全局）</label><input type="number" id="em-recent-works" min="0" max="50"></div>
          <div id="em-recent-days-wrap"><label class="field" for="em-recent-days">扫描近期天数（0=全局）</label><input type="number" id="em-recent-days" min="0" max="365"></div>
        </div>
      </fieldset>
      <fieldset class="ui-form-group"><legend>审核与执行频率</legend>
        <label class="ui-toggle${emReviewLocked ? " is-locked" : ""}">
          <span>
            <b>发布前审核${emReviewLocked ? "（已被全局设置锁定）" : ""}</b>
            <small>${emManualOnly
              ? `当前小红书评论通道为「仅保存草稿」，所有任务均只存草稿；本规则原设置为「${r.require_review ? "开启" : "关闭"}」。`
              : emReviewForced
                ? `当前「设置 → 采集与运行」开启了小红书全局强制先审，将覆盖此开关；本规则原设置为「${r.require_review ? "开启" : "关闭"}」。`
                : "先生成草稿，由你核对原文后通过再发送"}</small>
          </span>
          <input type="checkbox" role="switch" id="em-review"${emReviewLocked ? " disabled" : ""}>
        </label>
        ${emReviewLocked ? `<div class="ac-lock-notice">
          <span>如需按本规则设置直接排队发送，请先前往「设置 → 采集与运行」关闭全局限制。</span>
          <button type="button" class="ghost sm" onclick="openAcEngineReviewSettings()">${emManualOnly ? "去修改发送方式 →" : "去关闭全局强制先审 →"}</button>
        </div>` : ""}
        <div class="form-grid">
          <div><label class="field" for="em-cap">每日上限（0=跟随账号风控）</label><input type="number" id="em-cap" min="0" inputmode="numeric"></div>
          <div><label class="field" for="em-gap">最小间隔（秒）</label><input type="number" id="em-gap" min="1" inputmode="numeric"></div>
          <div><label class="field" for="em-max">每轮上限（条）</label><input type="number" id="em-max" min="1" max="100" inputmode="numeric"></div>
          <div><label class="field" for="em-interval">检查频率</label><select id="em-interval">${numericSelectOptions(r.interval_seconds || 1800, [[900, "每 15 分钟"], [1800, "每 30 分钟"], [3600, "每小时"], [7200, "每 2 小时"]], " 秒")}</select></div>
        </div>
      </fieldset>`;
    $("em-name").value = r.name || "";
    $("em-mode").value = r.mode; emOnMode();
    $("em-kind").value = r.target_kind; emOnKind();
    if ($("em-acc").querySelector(`option[value="${r.account_id}"]`)) $("em-acc").value = String(r.account_id);
    $("em-target").value = r.mode === "auto_comment"
      ? (r.target_kind === "keyword" ? r.keyword : r.sec_uid)
      : (r.target_kind === "work" ? r.aweme_id : "");
    $("em-compose-mode").value = r.compose_mode || (r.use_ai ? "ai_with_fallback" : "template_only");
    $("em-ai-model").value = r.ai_model || "";
    $("em-ai-prompt").value = r.ai_prompt || "";
    $("em-ai-max-chars").value = String(r.ai_max_chars || 0);
    $("em-templates").value = (r.templates || []).join("\n");
    emOnComposeMode();
    $("em-match-mode").value = r.match_mode || "any";
    $("em-comment-scope").value = r.comment_scope || "all";
    $("em-include-kw").value = (r.include_keywords && r.include_keywords.length ? r.include_keywords.join(", ") : r.reply_filter) || "";
    $("em-skip").value = (r.exclude_keywords && r.exclude_keywords.length ? r.exclude_keywords.join(", ") : r.skip_keywords) || "";
    $("em-min-len").value = String(r.min_source_length || 0);
    $("em-max-age").value = String(r.max_source_age_hours || 0);
    $("em-recent-works").value = String(r.recent_works || 0);
    $("em-recent-days").value = String(r.recent_days || 0);
    emSyncFilterLinkage();
    $("em-review").checked = emReviewLocked ? true : !!r.require_review;
    $("em-cap").value = r.daily_cap; $("em-gap").value = r.min_gap_seconds;
    $("em-max").value = r.max_per_run;
    if ([...$("em-interval").options].some(o => o.value === String(r.interval_seconds))) $("em-interval").value = String(r.interval_seconds);
    _uiOpen("编辑规则 #" + id, "调整互动对象、AI 策略、筛选条件与执行频率。", {
      okText: "保存修改", wide: true, icon: "i-automation",
      submit: val => {
        if (acNeedsTemplates(val.compose_mode) && !val.templates.length) uiEditorError("当前文案模式需至少写一条模板", "em-templates");
        if (!val.account_id) uiEditorError("请选择与规则平台一致的账号", "em-acc");
        return api("/api/comment-rules/" + id, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(val) });
      },
    });
    ["em-mode", "em-kind", "em-acc", "em-compose-mode", "em-ai-preset", "em-ai-channel", "em-match-mode", "em-comment-scope", "em-interval"].forEach(idd => { const el = $(idd); if (el) enhanceSelect(el); });
  }).then(async val => {
    if (!val) return;
    toast("规则已更新", "ok"); refreshCommentRules();
  });
}
async function duplicateRule(id) {
  const r = AC_RULES.find(x => x.id === id); if (!r) return;
  const pfAccs = ACCOUNTS.filter(a => a.platform === r.platform);
  const targetAcc = await uiSelect({
    title: `复制规则「${r.name}」`,
    hint: "选择新规则绑定的账号（支持快速复制到同平台其他账号，新规则默认关闭）。",
    value: String(r.account_id || (pfAccs[0]?.id || "")),
    options: pfAccs.map(a => ({ value: String(a.id), label: `${a.nickname || `账号 #${a.id}`}${a.id === r.account_id ? "（当前账号）" : ""}` })),
  });
  if (!targetAcc) return;
  try {
    await api(`/api/comment-rules/${id}/duplicate`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ account_id: Number(targetAcc) }),
    });
    toast("规则已复制（默认关闭）✓", "ok");
    refreshCommentRules();
  } catch (e) { toast("复制失败：" + e.message, "err"); }
}
async function refreshCommentRules() {
  const isCurrent = beginViewRequest("comment-rules");
  if (!$("ac-rule-table")) return;
  const [, rows] = await Promise.all([
    refreshAcPolicyMeta(),
    api("/api/comment-rules?platform=" + PLATFORM),
  ]);
  if (!isCurrent()) return;
  if ($("tb-ac")) $("tb-ac").textContent = rows.length;
  AC_RULES = rows;
  const presets = AC_POLICY_META?.ai_presets || [];
  const policy = (AC_POLICY_META?.policy?.platform === PLATFORM) ? AC_POLICY_META.policy : null;
  const xhsLocked = Boolean(policy && (policy.xhs_manual_only || policy.xhs_review_forced));
  $("ac-rule-table").innerHTML = rows.map(r => {
    const tgt = r.mode === "auto_comment"
      ? (r.target_kind === "keyword" ? "#" + esc(r.keyword) : esc((r.sec_uid || "").slice(0, 14)))
      : (r.target_kind === "work" ? esc(r.aweme_id) : "");
    const acc = (ACCOUNTS.find(a => a.id === r.account_id) || {}).nickname || ("#" + r.account_id);
    const cm = r.compose_mode || (r.use_ai ? "ai_with_fallback" : "template_only");
    const presetName = r.ai_preset_id ? (presets.find(p => p.id === r.ai_preset_id)?.name || r.ai_preset_id) : "";
    const badges = [
      `<span class="pill ${acUsesAi(cm) ? "downloading" : "skipped"} bare" style="font-size:10px">${esc(AC_COMPOSE_T[cm] || cm)}</span>`,
      presetName ? `<span class="pill bare" style="font-size:10px">${esc(presetName)}</span>` : "",
      r.require_review
        ? `<span class="pill pending bare" style="font-size:10px">草稿审核</span>`
        : (r.platform === "xhs" && xhsLocked)
          ? `<span class="pill downloading bare" style="font-size:10px" title="该规则未勾选审核，但正被小红书全局设置强制转草稿">${policy.xhs_manual_only ? "全局仅存草稿" : "全局强制先审"}</span>`
          : "",
      (r.include_keywords?.length) ? `<span class="pill bare" style="font-size:10px">含 ${r.include_keywords.length} 词</span>` : "",
      (r.comment_scope && r.comment_scope !== "all" && r.mode === "auto_reply") ? `<span class="pill bare" style="font-size:10px">${esc(AC_SCOPE_T[r.comment_scope] || r.comment_scope)}</span>` : "",
    ].filter(Boolean).join("");
    const capTxt = r.daily_cap > 0 ? `${r.daily_cap}/日` : "不限(随风控)";
    return `<tr>
      <td><b>${esc(r.name)}</b><div class="ac-rule-meta">${badges}</div></td>
      <td>${AC_MODE_T[r.mode] || r.mode}</td>
      <td class="wrap" style="max-width:180px">${AC_KIND_T[r.target_kind] || r.target_kind}${tgt ? `<div class="mut">${tgt}</div>` : ""}</td>
      <td>${esc(acc)}</td>
      <td class="mut num">${esc(capTxt)} · ${Math.round(r.interval_seconds / 60)}分<div class="mut">单轮≤${r.max_per_run} · ≥${r.min_gap_seconds}s</div></td>
      <td class="mut num">${r.last_run_at ? new Date(r.last_run_at + "Z").toLocaleString() : "—"}${r.last_error ? ` <span class="warn-ic" title="${esc(r.last_error)}">${ic("i-info")}</span>` : ""}${autoRunHint(r.next_auto_run_at)}</td>
      <td><span class="pill ${r.enabled ? "done" : "paused"}">${r.enabled ? "运行中" : "已停用"}</span></td>
      <td class="acttd">
        <button class="ghost sm" onclick="previewRule(${r.id})">试跑预览</button>
        <button class="ghost sm" onclick="editRule(${r.id})">编辑</button>
        <button class="ghost sm" onclick="duplicateRule(${r.id})">复制</button>
        <button class="ghost sm" onclick="toggleRule(${r.id}, ${r.enabled ? "false" : "true"})">${r.enabled ? "停用" : "启用"}</button>
        <button class="ghost sm danger" onclick="delRule(${r.id})">${ic("i-trash")}删除</button>
      </td></tr>`;
  }).join("") || empty(8, "暂无评论规则", "i-msg", "创建规则后可先「试跑预览」核对命中与文案，确认无误再启用。", "autocomment");
}
async function toggleRule(id, en) {
  try { await api("/api/comment-rules/" + id, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ enabled: en }) }); toast(en ? "已启用" : "已停用", "ok"); refreshCommentRules(); }
  catch (e) { toast("操作失败:" + e.message, "err"); }
}
async function previewRule(id) {
  const btn = evtBtn();
  const rule = AC_RULES.find(x => x.id === id);
  toast("正在试跑预览（不会写入队列或发送评论），可能需十余秒…", "info", 8000);
  let res = null;
  await withBusy(btn, "预览中", async () => {
    try { res = await api(`/api/comment-rules/${id}/preview?limit=8`, { method: "POST" }); }
    catch (e) { toast("预览失败：" + e.message, "err", 7000); }
  });
  if (!res) return;
  if (!res.ok) { toast("预览未通过：" + (res.error || "未知原因"), "err", 8000); return; }

  const items = res.items || [];
  const ep = res.effective_policy || {};
  const willReview = Boolean(res.review || res.manual_only);
  const forcedByGlobal = Boolean(ep.xhs_manual_only || ep.xhs_review_forced);
  const action = await new Promise(resolve => {
    _uiResolve = resolve; _uiCancelVal = null; _uiGetVal = () => (willReview ? "draft" : "live");
    $("ui-body").innerHTML = `
      <div class="stack" style="gap:10px">
        <div class="ac-policy-strip" data-state="${(res.ai_warning || forcedByGlobal) ? "warn" : "ok"}">
          <div class="ac-policy-copy">
            <b>发现 ${res.candidates || 0} 个候选 · 本次命中 ${items.length} 条（纯预览，未发任何评论）</b>
            <p>${esc(res.note || "所有候选均已按当前筛选与去重条件过滤。")}${res.ai_warning ? ` ⚠️ ${esc(res.ai_warning)}` : ""}</p>
          </div>
        </div>
        ${forcedByGlobal && !(rule && rule.require_review) ? `<div class="ac-lock-notice">
          <span>${ep.xhs_manual_only ? "当前小红书评论通道为「仅保存草稿」，正式运行也只会保存草稿。" : "本规则未勾选审核，但「设置 → 采集与运行」已开启小红书全局强制先审，因此仍会先入草稿。"}</span>
          <button type="button" class="ghost sm" id="ac-prev-open-engine">${ep.xhs_manual_only ? "去修改发送方式 →" : "去关闭全局强制先审 →"}</button>
        </div>` : ""}
        ${items.length ? `<div class="ac-preview-list">${items.map(it => {
          const [srcLabel, srcCls] = AC_SRC_META[it.content_source] || ["模板", ""];
          return `<div class="ac-preview-item">
            <div class="ac-preview-meta">
              <code>${esc((it.aweme_id || "").slice(0, 20))}</code>
              ${it.target_nick ? `<span>@${esc(it.target_nick)}</span>` : ""}
              <span class="ac-src-tag ${srcCls}">${esc(srcLabel)}</span>
              <span class="pill ${it.would_status === "draft" ? "downloading" : "pending"} bare" style="font-size:10px">${it.would_status === "draft" ? "正式运行将入草稿" : "正式运行将直接排队"}</span>
            </div>
            ${it.work_desc ? `<div class="mut" style="font-size:11px">作品：${esc(it.work_desc.slice(0, 90))}</div>` : ""}
            <div class="ac-task-origin"><b>对方内容：</b>${esc(it.source_text || "（无正文）")}</div>
            <div class="ac-task-reply${it.content ? "" : " empty-reply"}"><b>拟发文案：</b>${esc(it.content || "（空草稿，需人工补充）")}</div>
            ${it.ai_error ? `<div class="mut" style="color:var(--warn);font-size:11px">AI 提示：${esc(it.ai_error)}</div>` : ""}
          </div>`;
        }).join("")}</div>` : `<div class="empty"><div class="empty-t">本次未命中可生成的目标</div><div class="empty-sub">${esc(res.note || "可检查关键词筛选或近期作品范围")}</div></div>`}
        ${items.length && !willReview ? `<div style="display:flex;justify-content:flex-end;gap:8px;padding-top:4px">
          <button type="button" class="ghost sm" id="ac-prev-run-draft">本次仅存草稿待审</button>
        </div>` : ""}
      </div>`;
    if ($("ac-prev-run-draft")) {
      $("ac-prev-run-draft").onclick = () => { _uiClose("draft"); };
    }
    if ($("ac-prev-open-engine")) {
      $("ac-prev-open-engine").onclick = () => { openAcEngineReviewSettings(ep); };
    }
    _uiOpen(`试跑预览 · ${rule ? rule.name : "#" + id}`, "仅抓取与生成样例，不写入队列也不发送。确认满意后再执行本轮。", {
      okText: items.length ? (willReview ? (res.manual_only ? "生成人工发布草稿" : "生成草稿待审") : "按规则正式执行一轮") : "关闭",
      wide: true,
      icon: "i-sparkles",
    });
  });
  if (!action || !items.length) return;
  await runRule(id, action === "draft");
}
async function runRule(id, asDraft = false) {
  toast(asDraft ? "正在生成草稿待审…" : "正在正式执行规则…", "info", 8000);
  try {
    const r = await api(`/api/comment-rules/${id}/run-now${asDraft ? "?as_draft=true" : ""}`, { method: "POST" });
    if (!r.ok) toast("未生成:" + (r.error || ""), "err", 7000);
    else if (r.created > 0) toast(`已生成 ${r.created} 条${r.manual_only ? "人工发布草稿" : r.review ? "待审草稿" : "待发任务"}（发现 ${r.candidates} 个目标）`, "ok", 6000);
    else toast(`发现 ${r.candidates} 个目标，生成 0 条` + (r.note ? `：${r.note}` : ""), "info", 9000);
  } catch (e) { toast("执行失败:" + e.message, "err"); }
  refreshCommentRules(); refreshCommentTasks();
}
async function delRule(id) {
  if (!await uiConfirm({ title: "删除规则", message: "删除该规则及其未发送任务?", okText: "删除", danger: true })) return;
  try { await api("/api/comment-rules/" + id, { method: "DELETE" }); toast("已删除", "ok"); refreshCommentRules(); refreshCommentTasks(); }
  catch (e) { toast("删除失败:" + e.message, "err"); }
}
function acIsRemovableTask(t) {
  return Boolean(t && !["doing", "uncertain"].includes(t.status));
}
function acFilteredTasks() {
  const query = (($("ac-task-search") && $("ac-task-search").value) || "").trim().toLocaleLowerCase();
  if (!query) return AC_TASKS;
  return AC_TASKS.filter(t => {
    const accName = (ACCOUNTS.find(a => a.id === t.account_id) || {}).nickname || "";
    return [t.content, t.target_text, t.work_desc, t.aweme_id, t.target_nick, accName].filter(Boolean).join(" ").toLocaleLowerCase().includes(query);
  });
}
function syncAcTaskSelectionBar() {
  const validIds = new Set(AC_TASKS.filter(acIsRemovableTask).map(t => t.id));
  for (const id of [...AC_SELECTED_TASKS]) { if (!validIds.has(id)) AC_SELECTED_TASKS.delete(id); }
  const bar = $("ac-sel-bar"), info = $("ac-sel-info");
  if (bar) bar.hidden = AC_SELECTED_TASKS.size === 0;
  const selectedRows = AC_TASKS.filter(t => AC_SELECTED_TASKS.has(t.id));
  const draftReadyCnt = selectedRows.filter(t => t.status === "draft" && (t.content || "").trim()).length;
  const draftCnt = selectedRows.filter(t => t.status === "draft").length;
  const cancelableCnt = selectedRows.filter(t => ["draft", "pending", "failed"].includes(t.status)).length;
  const finishedCnt = selectedRows.filter(t => ["done", "canceled"].includes(t.status)).length;
  if (info) {
    const parts = [];
    if (draftCnt) parts.push(`草稿 ${draftCnt}`);
    if (finishedCnt) parts.push(`已结束 ${finishedCnt}`);
    const otherCnt = selectedRows.length - draftCnt - finishedCnt;
    if (otherCnt > 0) parts.push(`其他 ${otherCnt}`);
    info.textContent = `已选择 ${selectedRows.length} 条任务${parts.length ? `（${parts.join(" · ")}）` : ""}`;
  }
  const approveBtn = $("ac-sel-approve-btn");
  if (approveBtn) approveBtn.hidden = draftReadyCnt === 0;
  const cancelBtn = $("ac-sel-cancel-btn");
  if (cancelBtn) cancelBtn.hidden = cancelableCnt === 0;
  const delBtn = $("ac-sel-delete-btn");
  if (delBtn) delBtn.innerHTML = `${ic("i-trash")}批量删除${selectedRows.length ? `（${selectedRows.length}）` : ""}`;

  const allChk = $("ac-task-check-all");
  if (allChk) {
    const selectable = acFilteredTasks().filter(acIsRemovableTask);
    const chosen = selectable.filter(t => AC_SELECTED_TASKS.has(t.id)).length;
    allChk.disabled = selectable.length === 0;
    allChk.checked = selectable.length > 0 && chosen === selectable.length;
    allChk.indeterminate = chosen > 0 && chosen < selectable.length;
  }
}
function onAcTaskSelect(id, checked) {
  if (checked) AC_SELECTED_TASKS.add(Number(id));
  else AC_SELECTED_TASKS.delete(Number(id));
  const row = document.querySelector(`#ac-task-table tr[data-ac-id="${Number(id)}"]`);
  if (row) row.classList.toggle("is-selected", checked);
  syncAcTaskSelectionBar();
}
function toggleSelectAllAcTasks(checked) {
  acFilteredTasks().filter(acIsRemovableTask).forEach(t => {
    if (checked) AC_SELECTED_TASKS.add(t.id); else AC_SELECTED_TASKS.delete(t.id);
  });
  renderCommentTaskRows();
}
function clearAcTaskSelection() {
  AC_SELECTED_TASKS.clear();
  renderCommentTaskRows();
}
async function refreshCommentTasks() {
  const isCurrent = beginViewRequest("comment-tasks");
  if (!$("ac-task-table")) return;
  const st = $("ac-task-filter") ? $("ac-task-filter").value : "";
  const [rows, stats] = await Promise.all([
    api("/api/comment-tasks?platform=" + encodeURIComponent(PLATFORM) + (st ? "&status=" + encodeURIComponent(st) : "")),
    api("/api/comment-tasks/stats?platform=" + encodeURIComponent(PLATFORM)).catch(() => null),
  ]);
  if (!isCurrent()) return;
  AC_TASKS = rows;
  AC_TASK_STATS = stats;
  const clearBtn = $("ac-clear-btn");
  if (clearBtn) {
    const removable = stats ? Number(stats.removable || 0) : rows.filter(acIsRemovableTask).length;
    clearBtn.disabled = removable === 0;
  }
  const drafts = rows.filter(t => t.status === "draft");
  const readyDrafts = drafts.filter(t => (t.content || "").trim());
  const emptyDrafts = drafts.length - readyDrafts.length;
  if ($("ac-draft-bar")) {
    $("ac-draft-bar").style.display = drafts.length ? "flex" : "none";
    if (drafts.length) {
      $("ac-draft-count").textContent = `有 ${drafts.length} 条草稿待审核（可发送 ${readyDrafts.length} 条${emptyDrafts ? ` · ${emptyDrafts} 条 AI 失败空草稿待编辑/重写` : ""}）`;
    }
  }
  renderCommentTaskRows();
}
function renderCommentTaskRows() {
  if (!$("ac-task-table")) return;
  const query = (($("ac-task-search") && $("ac-task-search").value) || "").trim();
  const statusFilter = $("ac-task-filter") ? $("ac-task-filter").value : "";
  const filtered = acFilteredTasks();
  if ($("ac-task-count")) {
    const dbTotal = AC_TASK_STATS
      ? (statusFilter ? Number(AC_TASK_STATS.counts?.[statusFilter] || 0) : Number(AC_TASK_STATS.total || 0))
      : AC_TASKS.length;
    if (!AC_TASKS.length && !dbTotal) {
      $("ac-task-count").textContent = "";
    } else if (query) {
      $("ac-task-count").textContent = `匹配 ${filtered.length} / 已加载 ${AC_TASKS.length}${dbTotal > AC_TASKS.length ? `（总计 ${fmtNum(dbTotal)}）` : ""}`;
    } else if (dbTotal > AC_TASKS.length) {
      $("ac-task-count").textContent = `显示最新 ${AC_TASKS.length} / 共 ${fmtNum(dbTotal)} 条`;
    } else {
      $("ac-task-count").textContent = `共 ${fmtNum(filtered.length)} 条`;
    }
  }
  $("ac-task-table").innerHTML = filtered.map(t => {
    const isDraft = t.status === "draft", canSend = t.status === "pending" || t.status === "failed";
    const editable = isDraft || canSend;
    const selectable = acIsRemovableTask(t);
    const checked = AC_SELECTED_TASKS.has(t.id);
    const accName = (ACCOUNTS.find(a => a.id === t.account_id) || {}).nickname || (t.account_id ? `账号 #${t.account_id}` : "");
    const [srcLabel, srcCls] = AC_SRC_META[t.content_source] || (t.content_source ? [t.content_source, ""] : ["", ""]);
    const hasContent = Boolean((t.content || "").trim());
    return `<tr data-ac-id="${t.id}"${checked ? ' class="is-selected"' : ""}>
    <td class="task-check-cell"><input type="checkbox" ${selectable ? "" : "disabled"} ${checked ? "checked" : ""} onchange="onAcTaskSelect(${t.id}, this.checked)" aria-label="选择任务 #${t.id}"></td>
    <td class="wrap"><div class="ac-task-pair">
      ${(t.target_text || t.work_desc) ? `<div class="ac-task-origin">${t.target_text ? `<b>${t.target_comment_id ? "对方评论：" : "目标作品："}</b>${esc(t.target_text)}` : ""}${t.work_desc && t.work_desc !== t.target_text ? `<div style="margin-top:2px;opacity:.85">作品：${esc(t.work_desc.slice(0, 70))}</div>` : ""}</div>` : ""}
      <div class="ac-task-reply${hasContent ? "" : " empty-reply"}">${hasContent ? esc(t.content) : "（文案为空，请点击「AI 重写」或「编辑」补充）"}</div>
      <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap">
        ${srcLabel ? `<span class="ac-src-tag ${srcCls}"${t.ai_error ? ` title="${esc(t.ai_error)}"` : ""}>${esc(srcLabel)}</span>` : ""}
        ${t.ai_error ? `<span class="mut" style="font-size:11px;color:var(--warn)" title="${esc(t.ai_error)}">${esc(t.ai_error.slice(0, 48))}</span>` : ""}
      </div>
    </div></td>
    <td><code title="${esc(t.aweme_id || "")}">${esc((t.aweme_id || "—").slice(0, 18))}</code>${accName ? `<div class="mut">${esc(accName)}</div>` : ""}</td>
    <td>${t.target_comment_id ? "回复 " + esc(t.target_nick || "") : "顶层评论"}</td>
    <td class="mut num">${t.scheduled_at ? new Date(t.scheduled_at + "Z").toLocaleString() : "尽快"}${t.next_allowed_at ? `<div class="mut" title="预约保持不变，同时等待风控间隔结束">风控最早 ${esc(riskTime(t.next_allowed_at))}</div>` : ""}</td>
    <td class="mut">${t.method === "browser" ? "浏览器页面" : t.method === "api" ? "API 兼容模式" : t.method === "manual" ? "人工草稿" : "—"}</td>
    <td><span class="pill ${AC_TASK_PILL[t.status] || "pending"}">${AC_TASK_ST[t.status] || t.status}</span>${t.error ? ` <span class="warn-ic" title="${esc(t.error)}">${ic("i-info")}</span>` : ""}</td>
    <td class="acttd">
      ${isDraft && hasContent ? `<button class="sm" onclick="approveTask(${t.id})">通过</button>` : ""}
      ${editable ? `<button class="ghost sm" onclick="regenerateTask(${t.id})">AI 重写</button>` : ""}
      ${editable ? `<button class="ghost sm" onclick="editTaskContent(${t.id})">编辑</button>` : ""}
      ${canSend && hasContent ? `<button class="ghost sm" onclick="runTask(${t.id})">立即发</button>` : ""}
      ${editable ? `<button class="ghost sm" onclick="cancelTask(${t.id})">${isDraft ? "弃用" : "取消"}</button>` : ""}
      ${t.status === "uncertain" ? `<button class="ghost sm" onclick="resolveTaskResult('comments',${t.id})">核对结果</button>` : t.status !== "doing" ? `<button class="ghost sm danger" onclick="delTask(${t.id})">${ic("i-trash")}删除</button>` : ""}
    </td></tr>`;
  }).join("") || empty(8, query ? "没有匹配的评论任务" : "暂无评论任务", "i-msg", query ? "调整搜索词或清除筛选" : "启用规则或点「试跑预览」后，这里会出现待审与待发评论");
  syncAcTaskSelectionBar();
}
async function regenerateTask(id) {
  const btn = evtBtn();
  await withBusy(btn, "重写中", async () => {
    try {
      await api(`/api/comment-tasks/${id}/regenerate`, { method: "POST" });
      toast("已用 AI 生成新文案 ✓", "ok");
      refreshCommentTasks();
    } catch (e) { toast("AI 重写失败：" + e.message, "err", 7000); }
  });
}
async function approveTask(id) {
  try { await api("/api/comment-tasks/" + id + "/approve", { method: "POST" }); toast("已通过,转入待发队列", "ok"); refreshCommentTasks(); }
  catch (e) { toast("操作失败:" + e.message, "err"); }
}
async function approveSelectedDrafts() {
  const platform = PLATFORM;
  const ids = AC_TASKS.filter(t => AC_SELECTED_TASKS.has(t.id) && t.status === "draft" && (t.content || "").trim()).map(t => t.id);
  if (!ids.length) { toast("所选任务中没有可发送的非空草稿", "info"); return; }
  if (!await uiConfirm({ title: "批量通过所选草稿", message: `通过已选的 ${ids.length} 条草稿？通过后引擎按风控上限与最小间隔陆续发出。`, okText: "确认通过" })) return;
  try {
    const r = await api("/api/comment-tasks/batch-approve", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ids, platform }) });
    ids.forEach(id => AC_SELECTED_TASKS.delete(id));
    toast(`已通过 ${r.approved} 条`, "ok"); refreshCommentTasks();
  } catch (e) { toast("操作失败:" + e.message, "err"); }
}
async function cancelSelectedTasks() {
  const ids = AC_TASKS.filter(t => AC_SELECTED_TASKS.has(t.id) && ["draft", "pending", "failed"].includes(t.status)).map(t => t.id);
  if (!ids.length) return;
  if (!await uiConfirm({ title: "批量弃用/取消", message: `确认取消已选的 ${ids.length} 条任务？`, okText: "确认取消", danger: true })) return;
  try {
    const r = await api("/api/comment-tasks/batch-cancel", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ids }) });
    ids.forEach(id => AC_SELECTED_TASKS.delete(id));
    toast(`已取消 ${r.canceled} 条`, "ok"); refreshCommentTasks();
  } catch (e) { toast("操作失败:" + e.message, "err"); }
}
async function approveAllDrafts() {
  const platform = PLATFORM;
  const ids = AC_TASKS.filter(t => t.status === "draft" && (t.content || "").trim()).map(t => t.id);
  if (!ids.length) { toast("当前没有可发送的非空草稿（空草稿请先编辑或 AI 重写）", "info"); return; }
  if (!await uiConfirm({ title: "审核当前列表草稿", message: `通过当前列表中 ${PF_NAME[platform] || platform} 的 ${ids.length} 条可发草稿？通过后引擎按每账号每日上限和最小间隔陆续发出。`, okText: "通过这些草稿" })) return;
  try { const r = await api("/api/comment-tasks/batch-approve", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ids, platform }) }); toast(`已通过 ${r.approved} 条`, "ok"); refreshCommentTasks(); }
  catch (e) { toast("操作失败:" + e.message, "err"); }
}
async function editTaskContent(id) {
  const t = AC_TASKS.find(x => x.id === id); if (!t) return;
  const originHint = t.target_text ? `对方原文：「${t.target_text.slice(0, 120)}」` : "保存只更新文案，不会发送评论。";
  const v = await uiPrompt({ title: "编辑评论文案", hint: originHint, value: t.content || "", multiline: true, rows: 3,
    submit: value => {
      if (!value.trim()) uiEditorError("文案不能为空", "ui-inp");
      return api("/api/comment-tasks/" + id, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ content: value.trim() }) });
    },
  });
  if (v === null) return;
  toast("文案已更新", "ok"); refreshCommentTasks();
}
async function runTask(id) {
  const btn = evtBtn();
  toast("发送中…正在开浏览器发评论(有头窗口会弹出)", "info", 8000);
  await withBusy(btn, "发送中", async () => {
    try { const r = await api("/api/comment-tasks/" + id + "/run-now", { method: "POST" }); toast(r.ok ? "已发送 ✓" : "未成功:" + (r.error || ""), r.ok ? "ok" : "err", 7000); }
    catch (e) { toast("发送失败:" + e.message, "err"); }
  });
  refreshCommentTasks();
}
async function cancelTask(id) {
  try { await api("/api/comment-tasks/" + id + "/cancel", { method: "POST" }); AC_SELECTED_TASKS.delete(id); toast("已取消", "ok"); refreshCommentTasks(); }
  catch (e) { toast("操作失败:" + e.message, "err"); }
}
async function delTask(id) {
  if (!await uiConfirm({ title: "删除评论任务", message: "确认从列表清理这条评论任务吗？已发送记录会自动归档以保留当日限额与去重保护。", okText: "确认清理", danger: true })) return;
  try {
    await api("/api/comment-tasks/" + id, { method: "DELETE" });
    AC_SELECTED_TASKS.delete(id);
    toast("已清理", "ok");
    await refreshCommentTasks();
    refreshTaskQueueBadge();
  } catch (e) { toast("删除失败:" + e.message, "err"); }
}
async function batchDeleteSelectedAcTasks() {
  const selected = AC_TASKS.filter(t => AC_SELECTED_TASKS.has(t.id) && acIsRemovableTask(t));
  if (!selected.length) { toast("请先勾选要删除的任务", "info"); return; }
  const ids = selected.map(t => t.id);
  const doneCnt = selected.filter(t => t.status === "done").length;
  const pendingCnt = selected.filter(t => t.status === "pending").length;
  const nonDoneCnt = selected.length - doneCnt;
  let apiResult = null;
  const choice = await new Promise(resolve => {
    _uiResolve = resolve; _uiCancelVal = null;
    _uiGetVal = () => ({ keep_dedupe: nonDoneCnt > 0 ? Boolean($("ac-batch-keep-dedupe")?.checked) : true });
    $("ui-body").innerHTML = `
      <div class="stack" style="gap:10px">
        <div class="cleanup-scope-banner">
          <span>即将清理已选的 <b>${selected.length} 条</b>评论任务</span>
          <span>${esc(PF_NAME[PLATFORM] || PLATFORM)}</span>
        </div>
        ${pendingCnt > 0 ? `<div class="cleanup-guard-note">${ic("i-info")}<span>其中包含 <b>${pendingCnt} 条排队中任务</b>，清理后将取消发送计划。</span></div>` : ""}
        ${doneCnt > 0 ? `<div class="cleanup-guard-note">${ic("i-info")}<span>其中 <b>${doneCnt} 条已发送记录</b>将自动归档隐藏，确保当日/每小时风控限额与去重保护不受影响。</span></div>` : ""}
        ${nonDoneCnt > 0 ? `<label class="cleanup-check-row" for="ac-batch-keep-dedupe">
          <input type="checkbox" id="ac-batch-keep-dedupe" checked>
          <span class="cleanup-check-copy">
            <b>保留去重保护（推荐）</b>
            <small>归档隐藏这些未发送记录，避免启用中的规则在下一轮扫描时重新抓取同一批目标；取消勾选则会彻底移除，允许规则重新生成。</small>
          </span>
        </label>` : ""}
      </div>`;
    _uiOpen(`批量删除 ${selected.length} 条任务`, "正在发送或结果待确认的任务会自动跳过保护。", {
      okText: "确认清理", danger: true, icon: "i-trash", busyText: "清理中",
      noticeText: "",
      submit: async val => {
        apiResult = await api("/api/comment-tasks/batch-delete", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ids, keep_dedupe: val.keep_dedupe }),
        });
        return true;
      },
    });
  });
  if (!choice || !apiResult) return;
  ids.forEach(id => AC_SELECTED_TASKS.delete(id));
  const deleted = Number(apiResult.deleted || 0);
  const skipped = Number(apiResult.skipped || 0);
  toast(
    `已清理 ${fmtNum(deleted)} 条任务${choice.keep_dedupe ? "（已保留去重保护）" : ""}${skipped ? `，自动跳过 ${fmtNum(skipped)} 条执行中/待确认任务` : ""}`,
    skipped && !deleted ? "info" : "ok",
    5000,
  );
  await refreshCommentTasks();
  refreshTaskQueueBadge();
}
async function openAcClearModal() {
  const pf = PLATFORM;
  const pfLabel = PF_NAME[pf] || pf;
  let stats = null;
  try {
    stats = await api("/api/comment-tasks/stats?platform=" + encodeURIComponent(pf));
  } catch (e) {
    toast("读取任务统计失败：" + e.message, "err");
    return;
  }
  if (!stats || !stats.removable) {
    toast(`${pfLabel}当前没有可清理的评论任务`, "info");
    return;
  }
  const scopes = [
    {
      value: "canceled_failed",
      title: "已取消与失败任务",
      count: Number(stats.canceled_failed || 0),
      desc: "清理全部已弃用/取消与发送失败的淤积记录。",
    },
    {
      value: "finished",
      title: "全部已结束记录（已发送 + 失败 + 已取消）",
      count: Number(stats.finished || 0),
      desc: "一键清空历史记录，仅保留待审草稿与排队中任务；已发送记录自动归档保限额。",
    },
    {
      value: "draft",
      title: "全部待审草稿",
      count: Number(stats.draft || 0),
      desc: "清空积压的草稿待审任务，不影响已排队或历史记录。",
    },
    {
      value: "all",
      title: "全部可清理任务（草稿 + 排队中 + 历史）",
      count: Number(stats.removable || 0),
      desc: stats.pending
        ? `包含 ${stats.pending} 条排队中任务，清理后将取消发送计划（不触碰发送中/待确认任务）。`
        : "清空当前平台全部非执行中任务记录。",
      warn: Number(stats.pending || 0) > 0,
    },
  ];
  const defaultScope = (scopes.find(s => s.count > 0) || scopes[0]).value;
  let apiResult = null;
  const confirmed = await new Promise(resolve => {
    _uiResolve = resolve; _uiCancelVal = null;
    _uiGetVal = () => {
      const checked = $("ui-body").querySelector('input[name="ac-clear-scope"]:checked');
      return {
        scope: checked ? checked.value : defaultScope,
        keep_dedupe: Boolean($("ac-clear-keep-dedupe")?.checked),
      };
    };
    $("ui-body").innerHTML = `
      <div class="stack" style="gap:10px">
        <div class="cleanup-scope-banner">
          <span>清理范围仅限当前平台：<b>${esc(pfLabel)}</b></span>
          <span>可清理共 <b>${fmtNum(stats.removable)}</b> 条</span>
        </div>
        <div class="cleanup-scope-list" role="radiogroup" aria-label="选择清理范围">
          ${scopes.map(s => `
            <label class="cleanup-scope-opt${s.count === 0 ? " is-disabled" : ""}">
              <input type="radio" name="ac-clear-scope" value="${esc(s.value)}"${s.value === defaultScope ? " checked" : ""}${s.count === 0 ? " disabled" : ""}>
              <span class="cleanup-scope-copy">
                <span class="cleanup-scope-head"><b>${esc(s.title)}</b><span class="cleanup-scope-count">${fmtNum(s.count)} 条</span></span>
                <small${s.warn ? ' class="is-warn"' : ""}>${esc(s.desc)}</small>
              </span>
            </label>`).join("")}
        </div>
        <label class="cleanup-check-row" for="ac-clear-keep-dedupe">
          <input type="checkbox" id="ac-clear-keep-dedupe" checked>
          <span class="cleanup-check-copy">
            <b>保留去重与风控保护（推荐）</b>
            <small>已发送记录始终自动归档以保留当日限额与去重；勾选时，未发送的草稿/取消/失败任务也会归档隐藏，防止启用中的规则下轮重新抓取同一批目标。</small>
          </span>
        </label>
        ${stats.protected > 0 ? `<div class="cleanup-guard-note">${ic("i-info")}<span>已自动保护 <b>${fmtNum(stats.protected)} 条</b>「发送中 / 结果待确认」任务，本次清理不会触碰。</span></div>` : ""}
      </div>`;
    _uiOpen(`一键清理「任务与审核」`, `按状态批量清理 ${pfLabel} 的评论任务，列表与任务队列将同步更新。`, {
      okText: "确认清理", danger: true, icon: "i-trash", busyText: "清理中",
      noticeText: "",
      submit: async val => {
        apiResult = await api("/api/comment-tasks/clear", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ platform: pf, scope: val.scope, keep_dedupe: val.keep_dedupe }),
        });
        return true;
      },
    });
  });
  if (!confirmed || !apiResult) return;
  AC_SELECTED_TASKS.clear();
  const cleared = Number(apiResult.cleared || 0);
  const prot = Number(apiResult.skipped_protected || 0);
  toast(
    `已清理 ${fmtNum(cleared)} 条评论任务${prot ? `（已自动保留 ${fmtNum(prot)} 条执行中/待确认任务）` : ""}`,
    "ok",
    5000,
  );
  await refreshCommentTasks();
  refreshTaskQueueBadge();
}
window.addEventListener("creatorhub:ai-config:updated", () => refreshAcPolicyMeta());
window.addEventListener("creatorhub:ai-channels:updated", () => refreshAcPolicyMeta());
window.addEventListener("creatorhub:engine-settings:updated", () => refreshAcPolicyMeta());

// ─── 统一任务队列 ───
let TASK_QUEUE_PAGE = 1;
let TASK_QUEUE_PAGE_SIZE = 20;
let TASK_QUEUE_PAGES = 1;
let TASK_QUEUE_LOADING = false;
let TASK_QUEUE_REFRESH_PENDING = false;
let TASK_QUEUE_BADGE_LOADING = false;
const TASK_QUEUE_SELECTED = new Set();
const TASK_QUEUE_SELECTED_META = new Map();
let TASK_QUEUE_PAGE_ITEMS = new Map();

const TASK_QUEUE_RAW_STATUS = {
  draft: "草稿待审", pending: "等待执行", running: "采集中", publishing: "发布中",
  doing: "执行中", downloading: "下载中", done: "已完成", failed: "失败",
  partial: "部分完成", uncertain: "结果待确认", canceled: "已取消", skipped: "已跳过",
};
const TASK_QUEUE_STATE_META = {
  pending: ["等待执行", "pending"], running: ["正在执行", "queue-running"],
  blocked: ["风控延后", "queue-blocked"], failed: ["执行失败", "failed"],
  completed: ["已完成", "queue-completed"],
};

function updateTaskQueuePlatformLabel() {
  const wrap = $("queue-platform-wrap");
  if (wrap) wrap.classList.toggle("hidden", !GLOBAL_MODE);
  const select = $("queue-platform");
  if (!select) return;
  if (GLOBAL_MODE) {
    const prev = select.value;
    const opts = ['<option value="all">全部平台</option>']
      .concat(Object.entries(PF_NAME).map(([pf, label]) => `<option value="${esc(pf)}">${esc(label)}</option>`));
    select.innerHTML = opts.join("");
    select.value = (prev === "all" || PF_NAME[prev]) ? prev : "all";
  } else {
    select.innerHTML = `<option value="${esc(PLATFORM)}">当前平台（${esc(PF_NAME[PLATFORM] || PLATFORM)}）</option>`;
    select.value = PLATFORM;
  }
  if (select._csSync) select._csSync();
}

function taskQueuePlatform() {
  if (!GLOBAL_MODE) return PLATFORM;
  const value = $("queue-platform")?.value || "all";
  return value === "current" ? PLATFORM : value;
}

function taskQueueDate(value) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString("zh-CN", {
    month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
    hour12: false,
  });
}

function taskQueueSourceLabel(tab) {
  return ({
    collections: "关键词采集", publish: "发布任务", autocomment: "评论任务",
    hub: "账号管理", monitors: "主页作品监控",
  })[tab] || "查看";
}

function queueProgressTaskKey(item) {
  const id = Number(item?.id || 0);
  if (!id) return "";
  if (item.queue_type === "collections") return `collection:${id}`;
  if (item.queue_type === "publishes") return `publish:${id}`;
  if (item.queue_type === "monitor_downloads") return `download:content:${id}`;
  if (item.queue_type === "collection_downloads") return `download:collection:${id}`;
  return "";
}

function renderTaskQueueProgressHtml(item, liveTask = null) {
  const prog = window.CreatorHubProgress;
  if (item.stuck && !liveTask) {
    return `<div class="queue-progress-cell"><div class="queue-progress-meta is-stuck">已中断 / 无后台任务</div></div>`;
  }
  const p = liveTask
    ? {
        percent: liveTask.percent,
        determinate: !!liveTask.determinate,
        phase_label: liveTask.phase_label || "",
        speed_bps: liveTask.speed_bps,
        eta_seconds: liveTask.eta_seconds,
        current: liveTask.current,
        total: liveTask.total,
        unit: liveTask.unit,
        status: liveTask.status,
        next_allowed_at: liveTask.next_allowed_at || item.next_allowed_at,
      }
    : (item.progress || null);
  const st = liveTask?.status === "running"
    ? "running"
    : liveTask?.status === "waiting_user" || liveTask?.status === "blocked"
      ? "blocked"
      : liveTask?.status === "completed"
        ? "completed"
        : liveTask?.status === "failed"
          ? "failed"
          : (item.state || "pending");
  const nextAt = p?.next_allowed_at || item.next_allowed_at;
  if (st === "blocked" && nextAt) {
    const cd = prog?.fmtCountdown?.(nextAt) || "等待恢复";
    const phase = p?.phase_label || "冷却中";
    return `<div class="queue-progress-cell"><div class="queue-progress-head"><span>${esc(phase)}</span></div><div class="queue-progress-meta progress-num" data-countdown-iso="${esc(nextAt)}">${esc(cd)}</div></div>`;
  }
  if (st === "running") {
    const det = !!(p && p.determinate && p.percent !== null && p.percent !== undefined && Number.isFinite(Number(p.percent)));
    const pct = det ? Math.max(0, Math.min(100, Math.round(Number(p.percent)))) : null;
    const bar = prog?.renderProgressBar
      ? prog.renderProgressBar({ determinate: det, percent: pct, tone: "info", label: item.title || "执行进度", compact: true })
      : `<div class="progress-track is-compact${det ? "" : " is-indeterminate"}"><div class="progress-fill" style="${det ? `width:${pct}%` : ""}"></div></div>`;
    const meta = [];
    if (p?.unit === "bytes" && Number(p.total) > 0) {
      meta.push(`${prog?.fmtBytes?.(p.current) || ""} / ${prog?.fmtBytes?.(p.total) || ""}`);
    } else if (p?.unit === "bytes" && Number(p.current) > 0) {
      meta.push(prog?.fmtBytes?.(p.current) || "");
    }
    const spd = p?.speed_bps ? (prog?.fmtSpeed?.(p.speed_bps) || "") : "";
    if (spd) meta.push(spd);
    const eta = p?.eta_seconds ? (prog?.fmtEta?.(p.eta_seconds) || "") : "";
    if (eta) meta.push(eta);
    return `<div class="queue-progress-cell"><div class="queue-progress-head"><span title="${esc(p?.phase_label || "执行中")}">${esc(p?.phase_label || "执行中")}</span><b class="progress-num">${det ? `${pct}%` : "进行中"}</b></div>${bar}${meta.length ? `<div class="queue-progress-meta progress-num">${esc(meta.join(" · "))}</div>` : ""}</div>`;
  }
  if (st === "completed") {
    return `<div class="queue-progress-cell"><div class="queue-progress-meta">${esc(p?.phase_label || (item.status === "canceled" ? "已取消" : item.status === "skipped" ? "已跳过" : "100% · 已完成"))}</div></div>`;
  }
  if (st === "failed") {
    return `<div class="queue-progress-cell"><div class="queue-progress-meta" style="color:var(--danger)">${esc(p?.phase_label || "执行中断")}</div></div>`;
  }
  if (p && p.determinate && Number.isFinite(Number(p.percent)) && Number(p.percent) > 0) {
    const pct = Math.max(0, Math.min(100, Math.round(Number(p.percent))));
    const bar = prog?.renderProgressBar
      ? prog.renderProgressBar({ determinate: true, percent: pct, tone: "warn", label: item.title || "任务进度", compact: true })
      : `<div class="progress-track is-compact"><div class="progress-fill tone-warn" style="width:${pct}%"></div></div>`;
    return `<div class="queue-progress-cell"><div class="queue-progress-head"><span>${esc(p.phase_label || "等待继续")}</span><b class="progress-num">${pct}%</b></div>${bar}</div>`;
  }
  return `<div class="queue-progress-cell"><div class="queue-progress-meta">${esc(p?.phase_label || "等待调度")}</div></div>`;
}

function taskQueueRow(item) {
  const stateMeta = TASK_QUEUE_STATE_META[item.state] || [item.state || "未知", "skipped"];
  const rawStatus = TASK_QUEUE_RAW_STATUS[item.status] || item.status || "未知";
  const account = item.account_name || (item.account_id ? `账号 #${item.account_id}` : item.platform === "shipinhao" ? "本机微信客户端" : "未绑定账号");
  const scheduled = item.scheduled_at ? `<b>计划 ${taskQueueDate(item.scheduled_at)}${item.schedule_needs_confirmation ? "（待确认时区）" : ""}</b>` : "";
  const created = item.created_at ? `<small>创建 ${taskQueueDate(item.created_at)}</small>` : "";
  const nextAllowed = item.next_allowed_at ? `<small>最早继续：${taskQueueDate(item.next_allowed_at)}</small>` : "";
  const reason = item.blocked_reason || item.error || "—";
  const reasonClass = item.error && !item.blocked_reason ? " has-error" : "";
  const signal = item.blocked_signal ? `<small>信号：${esc(item.blocked_signal)}</small>` : "";
  const stopKey = `${item.queue_type}:${Number(item.id)}`;
  const progKey = queueProgressTaskKey(item);
  const liveTask = progKey ? window.CreatorHubProgress?.getTask?.(progKey) : null;
  const canStop = item.can_stop !== undefined
    ? Boolean(item.can_stop)
    : (!["done", "canceled", "skipped", "uncertain"].includes(item.status));
  const canDelete = item.can_delete !== undefined
    ? Boolean(item.can_delete)
    : !["publishing", "doing", "uncertain"].includes(item.status);
  const selectable = canStop || canDelete;
  const stuckBadge = item.stuck ? `<span class="queue-stuck-tag">已卡死</span>` : "";
  const actionsHtml = [
    item.status === "uncertain"
      ? `<button type="button" class="ghost sm" onclick="resolveTaskResult(${jsArg(item.queue_type)},${Number(item.id)})">核对结果</button>`
      : "",
    canStop
      ? `<button type="button" class="ghost sm" onclick="stopSingleTaskQueueItem(${jsArg(item.queue_type)},${Number(item.id)})">停止</button>`
      : "",
    canDelete
      ? `<button type="button" class="ghost sm danger" onclick="deleteSingleTaskQueueItem(${jsArg(item.queue_type)},${Number(item.id)})" title="删除任务" aria-label="删除任务">删除</button>`
      : "",
    `<button type="button" class="ghost sm" onclick="openTaskQueueSource(${jsArg(item.source_tab)})">${esc(taskQueueSourceLabel(item.source_tab))}</button>`,
  ].filter(Boolean).join("");
  return `<tr data-queue-key="${esc(stopKey)}"${progKey ? ` data-progress-key="${esc(progKey)}"` : ""}>
    <td class="task-check-cell"><input type="checkbox" class="queue-select" data-queue-type="${esc(item.queue_type)}" data-task-id="${Number(item.id)}" aria-label="选择任务 ${Number(item.id)}" onchange="toggleTaskQueueItem(this)"${selectable ? "" : " disabled"}${TASK_QUEUE_SELECTED.has(stopKey) ? " checked" : ""}></td>
    <td><span class="pill q bare">${esc(item.queue_label)}</span><small class="mut" style="display:block;margin-top:5px">${esc(PF_NAME[item.platform] || item.platform || "—")}</small></td>
    <td><div class="queue-copy"><b title="${esc(item.title)}">${esc(item.title)}</b>${item.detail ? `<small title="${esc(item.detail)}">${esc(item.detail)}</small>` : ""}</div></td>
    <td><div class="queue-account"><b>${esc(account)}</b>${item.account_id ? `<small>ID ${Number(item.account_id)}</small>` : ""}</div></td>
    <td><div class="queue-time">${scheduled || "尽快执行"}${created}</div></td>
    <td><span class="pill ${stateMeta[1]}">${esc(stateMeta[0])}</span><small class="mut" style="display:block;margin-top:5px">${esc(rawStatus)}</small>${stuckBadge}</td>
    <td class="queue-col-progress" data-queue-prog-cell="${esc(progKey || stopKey)}">${renderTaskQueueProgressHtml(item, liveTask)}</td>
    <td><div class="queue-reason${reasonClass}">${esc(reason)}${signal}${nextAllowed}</div></td>
    <td class="acttd"><div class="queue-row-actions">${actionsHtml}</div></td>
  </tr>`;
}

window.addEventListener("creatorhub:progress:update", e => {
  const task = e?.detail?.task;
  if (!task || !task.task_key) return;
  if (typeof CURRENT_TAB !== "undefined" && CURRENT_TAB !== "queue") return;
  const cells = document.querySelectorAll(`#queue-table td[data-queue-prog-cell]`);
  for (const cell of cells) {
    if (cell.dataset.queueProgCell === task.task_key) {
      cell.innerHTML = renderTaskQueueProgressHtml({ title: task.title, state: task.status, status: task.status, next_allowed_at: task.next_allowed_at }, task);
    }
  }
});

setInterval(() => {
  if (document.hidden || typeof CURRENT_TAB === "undefined" || CURRENT_TAB !== "queue") return;
  const prog = window.CreatorHubProgress;
  if (!prog?.fmtCountdown) return;
  document.querySelectorAll("#queue-table [data-countdown-iso]").forEach(el => {
    const iso = el.dataset.countdownIso;
    if (iso) el.textContent = prog.fmtCountdown(iso) || "即将恢复";
  });
}, 1000);

function _taskQueueSelectedEntries() {
  return [...TASK_QUEUE_SELECTED].map(key => {
    const meta = TASK_QUEUE_SELECTED_META.get(key) || TASK_QUEUE_PAGE_ITEMS.get(key);
    if (meta) return { key, ...meta };
    const split = key.lastIndexOf(":");
    return {
      key,
      queue_type: key.slice(0, split),
      id: Number(key.slice(split + 1)),
      can_stop: true,
      can_delete: true,
    };
  });
}

function updateTaskQueueSelection() {
  const entries = _taskQueueSelectedEntries();
  const stoppableCnt = entries.filter(it => it.can_stop !== false).length;
  const deletableCnt = entries.filter(it => it.can_delete !== false).length;
  const stopBtn = $("queue-batch-stop");
  if (stopBtn) {
    stopBtn.disabled = stoppableCnt === 0;
    stopBtn.lastChild.textContent = stoppableCnt ? `停止所选（${stoppableCnt}）` : "停止所选";
  }
  const delBtn = $("queue-batch-delete");
  if (delBtn) {
    delBtn.disabled = deletableCnt === 0;
    delBtn.lastChild.textContent = deletableCnt ? `删除所选（${deletableCnt}）` : "删除所选";
  }
  const selectAll = $("queue-select-all");
  if (selectAll) {
    const inputs = [...document.querySelectorAll("#queue-table .queue-select:not(:disabled)")];
    const checkedCnt = inputs.filter(el => el.checked).length;
    selectAll.disabled = inputs.length === 0;
    selectAll.checked = inputs.length > 0 && checkedCnt === inputs.length;
    selectAll.indeterminate = checkedCnt > 0 && checkedCnt < inputs.length;
  }
}
function toggleTaskQueueItem(input) {
  const key = `${input.dataset.queueType}:${Number(input.dataset.taskId)}`;
  if (input.checked) {
    TASK_QUEUE_SELECTED.add(key);
    const meta = TASK_QUEUE_PAGE_ITEMS.get(key);
    if (meta) TASK_QUEUE_SELECTED_META.set(key, meta);
  } else {
    TASK_QUEUE_SELECTED.delete(key);
    TASK_QUEUE_SELECTED_META.delete(key);
  }
  updateTaskQueueSelection();
}
function toggleTaskQueuePage(checked) {
  document.querySelectorAll("#queue-table .queue-select:not(:disabled)").forEach(input => {
    input.checked = checked;
    const key = `${input.dataset.queueType}:${Number(input.dataset.taskId)}`;
    if (checked) {
      TASK_QUEUE_SELECTED.add(key);
      const meta = TASK_QUEUE_PAGE_ITEMS.get(key);
      if (meta) TASK_QUEUE_SELECTED_META.set(key, meta);
    } else {
      TASK_QUEUE_SELECTED.delete(key);
      TASK_QUEUE_SELECTED_META.delete(key);
    }
  });
  updateTaskQueueSelection();
}
async function stopSingleTaskQueueItem(queueType, id) {
  const key = `${queueType}:${Number(id)}`;
  const item = TASK_QUEUE_PAGE_ITEMS.get(key);
  const isDl = queueType === "monitor_downloads" || queueType === "collection_downloads";
  const msg = isDl
    ? "将立即停止该下载任务并移出任务队列（保留作品元数据记录，不会删除已下载文件，可稍后重新下载）。"
    : "将安全停止该任务。正在执行中的发布、评论或账号写操作不会被强制中断；若检测到已中断则转为结果待确认。";
  if (!await uiConfirm({ title: "停止任务", message: msg, okText: "确认停止", danger: true })) return;
  try {
    const result = await api("/api/task-queue/batch-stop", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items: [{ queue_type: queueType, id: Number(id) }] }),
    });
    TASK_QUEUE_SELECTED.delete(key);
    TASK_QUEUE_SELECTED_META.delete(key);
    if (result.stopped_count) {
      toast(isDl ? "已停止下载并移出队列" : "任务已停止", "ok");
    } else {
      const reason = result.skipped?.[0]?.reason || "当前状态不支持停止";
      toast(reason, "info");
    }
    updateTaskQueueSelection();
    await refreshTaskQueue();
    refreshTaskQueueBadge();
  } catch (e) { toast("停止任务失败：" + e.message, "err"); }
}
async function deleteSingleTaskQueueItem(queueType, id) {
  const key = `${queueType}:${Number(id)}`;
  const item = TASK_QUEUE_PAGE_ITEMS.get(key);
  const isDl = queueType === "monitor_downloads" || queueType === "collection_downloads";
  const msg = isDl
    ? `确认删除「${(item?.title || `任务 #${id}`).slice(0, 48)}」的下载任务与记录吗？正在进行的下载会先取消，不会删除本地磁盘文件。`
    : queueType === "collections"
      ? `确认删除该关键词采集任务（含其采集的作品与评论记录）吗？`
      : "确认从任务队列删除该任务记录吗？已完成的发布/评论记录将自动归档以保留风控限额计数。";
  if (!await uiConfirm({ title: "删除任务", message: msg, okText: "确认删除", danger: true })) return;
  try {
    const result = await api("/api/task-queue/batch-delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        items: [{ queue_type: queueType, id: Number(id) }],
        delete_download_records: true,
      }),
    });
    TASK_QUEUE_SELECTED.delete(key);
    TASK_QUEUE_SELECTED_META.delete(key);
    if (result.deleted_count) {
      toast("任务已删除", "ok");
    } else {
      const reason = result.skipped?.[0]?.reason || "该任务受保护，无法删除";
      toast(reason, "info");
    }
    updateTaskQueueSelection();
    await refreshTaskQueue();
    refreshTaskQueueBadge();
  } catch (e) { toast("删除任务失败：" + e.message, "err"); }
}
async function batchStopSelectedTasks() {
  const stoppable = _taskQueueSelectedEntries().filter(it => it.can_stop !== false);
  if (!stoppable.length) return;
  const dlCnt = stoppable.filter(it => it.queue_type === "monitor_downloads" || it.queue_type === "collection_downloads").length;
  const msg = `将安全停止 ${stoppable.length} 个所选任务。`
    + (dlCnt ? `其中 ${dlCnt} 个下载任务将取消下载并移出队列（保留作品元数据）。` : "")
    + "执行中的发布、评论和私信不会被强制中断。";
  if (!await uiConfirm({ title: "批量停止任务", message: msg, okText: "停止所选", danger: true })) return;
  const items = stoppable.map(it => ({ queue_type: it.queue_type, id: Number(it.id) }));
  try {
    const result = await api("/api/task-queue/batch-stop", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ items }),
    });
    (result.stopped || []).forEach(item => {
      const k = `${item.queue_type}:${item.id}`;
      TASK_QUEUE_SELECTED.delete(k);
      TASK_QUEUE_SELECTED_META.delete(k);
    });
    toast(`已停止 ${result.stopped_count || 0} 个任务${result.skipped_count ? `，跳过 ${result.skipped_count} 个受保护任务` : ""}`, result.skipped_count ? "info" : "ok");
    updateTaskQueueSelection();
    await refreshTaskQueue();
    refreshTaskQueueBadge();
  } catch (e) { toast("批量停止失败：" + e.message, "err"); }
}
async function batchDeleteSelectedTasks() {
  const deletable = _taskQueueSelectedEntries().filter(it => it.can_delete !== false);
  if (!deletable.length) return;
  const dlCnt = deletable.filter(it => it.queue_type === "monitor_downloads" || it.queue_type === "collection_downloads").length;
  const items = deletable.map(it => ({ queue_type: it.queue_type, id: Number(it.id) }));
  let apiResult = null;
  if (dlCnt > 0) {
    const choice = await new Promise(resolve => {
      _uiResolve = resolve; _uiCancelVal = null;
      _uiGetVal = () => ({ delete_download_records: Boolean($("queue-batch-del-dl-rows")?.checked) });
      $("ui-body").innerHTML = `
        <div class="stack" style="gap:10px">
          <div class="cleanup-scope-banner">
            <span>即将处理已选的 <b>${fmtNum(deletable.length)} 条</b>任务</span>
            <span>含 ${fmtNum(dlCnt)} 条下载任务</span>
          </div>
          <label class="cleanup-check-row" for="queue-batch-del-dl-rows">
            <input type="checkbox" id="queue-batch-del-dl-rows" checked>
            <span class="cleanup-check-copy">
              <b>同时删除未下载的监控/采集作品记录</b>
              <small>勾选：直接从数据库移除这些作品记录（不删除本地磁盘文件）；取消勾选：仅停止下载并移出任务队列，保留作品元数据，避免监控下次重复抓取。</small>
            </span>
          </label>
          <div class="cleanup-guard-note">${ic("i-info")}<span>执行中的发布/评论/账号动作与待核对任务将自动跳过保护；已完成发布与评论会自动归档保限额。</span></div>
        </div>`;
      _uiOpen(`批量删除 ${deletable.length} 条任务`, "正在进行的下载会先取消，再执行清理。", {
        okText: "确认删除", danger: true, icon: "i-trash", busyText: "删除中",
        noticeText: "",
        submit: async val => {
          apiResult = await api("/api/task-queue/batch-delete", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ items, delete_download_records: val.delete_download_records }),
          });
          return true;
        },
      });
    });
    if (!choice || !apiResult) return;
  } else {
    if (!await uiConfirm({
      title: `批量删除 ${deletable.length} 条任务`,
      message: `确认清理所选的 ${deletable.length} 条任务吗？执行中写操作与待核对任务将自动跳过；已完成发布/评论记录会自动归档以保留风控计数。`,
      okText: "确认删除", danger: true,
    })) return;
    try {
      apiResult = await api("/api/task-queue/batch-delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ items, delete_download_records: true }),
      });
    } catch (e) { toast("批量删除失败：" + e.message, "err"); return; }
  }
  (apiResult.deleted || []).forEach(item => {
    const k = `${item.queue_type}:${item.id}`;
    TASK_QUEUE_SELECTED.delete(k);
    TASK_QUEUE_SELECTED_META.delete(k);
  });
  const okCnt = Number(apiResult.deleted_count || 0);
  const skCnt = Number(apiResult.skipped_count || 0);
  toast(
    `已清理 ${fmtNum(okCnt)} 条任务${skCnt ? `，跳过 ${fmtNum(skCnt)} 条受保护任务` : ""}`,
    skCnt && !okCnt ? "info" : "ok",
    5000,
  );
  updateTaskQueueSelection();
  await refreshTaskQueue();
  refreshTaskQueueBadge();
}
async function openTaskQueueClearModal() {
  const pf = taskQueuePlatform();
  const qType = $("queue-type")?.value || "";
  const pfLabel = pf === "all" ? "全部平台" : (PF_NAME[pf] || pf);
  const qtLabels = {
    "": "全部队列", collections: "关键词采集", publishes: "内容发布", comments: "自动评论",
    actions: "账号动作", monitor_downloads: "监控下载", collection_downloads: "采集下载",
  };
  let stats = null;
  try {
    const params = new URLSearchParams({ platform: pf, queue_type: qType });
    stats = await api("/api/task-queue/clear-stats?" + params.toString());
  } catch (e) {
    toast("读取队列统计失败：" + e.message, "err");
    return;
  }
  if (!stats || !Number(stats.all || 0)) {
    toast(`${pfLabel}（${qtLabels[qType] || "全部队列"}）当前没有可清理的任务`, "info");
    return;
  }
  const scopes = [
    {
      value: "stuck",
      title: "卡死 / 已中断任务（推荐）",
      count: Number(stats.stuck || 0),
      desc: "清理已无后台协程在跑的卡死下载、异常中断采集或失联任务，不影响正常执行中的任务。",
    },
    {
      value: "active_downloads",
      title: "全部排队 / 下载中任务",
      count: Number(stats.active_downloads || 0),
      desc: "一键停止并清空全部监控下载与采集下载排队/下载中任务。",
      warn: Number(stats.active_downloads || 0) > Number(stats.stuck || 0),
    },
    {
      value: "failed_canceled",
      title: "失败与已取消任务",
      count: Number(stats.failed_canceled || 0),
      desc: "清理执行失败与已取消记录（保留含已采集作品/评论的采集任务成果）。",
    },
    {
      value: "all",
      title: "全部可清理任务（卡死 + 排队 + 下载 + 失败）",
      count: Number(stats.all || 0),
      desc: "一次性清空当前筛选范围内的所有可清理任务，自动跳过执行中写操作与待核对任务。",
      warn: true,
    },
  ];
  const defaultScope = (scopes.find(s => s.count > 0) || scopes[0]).value;
  const hasAnyDownloads = Number(stats.download_counts?.all || 0) > 0;
  let apiResult = null;
  const confirmed = await new Promise(resolve => {
    _uiResolve = resolve; _uiCancelVal = null;
    _uiGetVal = () => {
      const checked = $("ui-body").querySelector('input[name="queue-clear-scope"]:checked');
      return {
        scope: checked ? checked.value : defaultScope,
        delete_download_records: Boolean($("queue-clear-delete-dl")?.checked),
      };
    };
    $("ui-body").innerHTML = `
      <div class="stack" style="gap:10px">
        <div class="cleanup-scope-banner">
          <span>清理范围：<b>${esc(pfLabel)} · ${esc(qtLabels[qType] || "全部队列")}</b></span>
          <span>可清理共 <b>${fmtNum(stats.all)}</b> 条</span>
        </div>
        <div class="cleanup-scope-list" role="radiogroup" aria-label="选择任务队列清理范围">
          ${scopes.map(s => `
            <label class="cleanup-scope-opt${s.count === 0 ? " is-disabled" : ""}">
              <input type="radio" name="queue-clear-scope" value="${esc(s.value)}"${s.value === defaultScope ? " checked" : ""}${s.count === 0 ? " disabled" : ""}>
              <span class="cleanup-scope-copy">
                <span class="cleanup-scope-head"><b>${esc(s.title)}</b><span class="cleanup-scope-count">${fmtNum(s.count)} 条</span></span>
                <small${s.warn ? ' class="is-warn"' : ""}>${esc(s.desc)}</small>
              </span>
            </label>`).join("")}
        </div>
        ${hasAnyDownloads ? `<label class="cleanup-check-row" for="queue-clear-delete-dl">
          <input type="checkbox" id="queue-clear-delete-dl">
          <span class="cleanup-check-copy">
            <b>同时彻底删除未下载的监控/采集作品记录</b>
            <small>不勾选（推荐）：取消下载并移出任务队列，保留作品元数据以防下次监控重复抓取；勾选：直接删除这些未下载数据库记录（不会删除磁盘已有文件）。</small>
          </span>
        </label>` : ""}
        ${stats.protected > 0 ? `<div class="cleanup-guard-note">${ic("i-info")}<span>已自动保护 <b>${fmtNum(stats.protected)} 条</b>执行中写操作或结果待核对任务，本次清理不会触碰。</span></div>` : ""}
      </div>`;
    _uiOpen("一键清理「任务队列」", "批量清理卡死、积压或失败的队列任务，列表与侧边栏角标将同步更新。", {
      okText: "确认清理", danger: true, icon: "i-trash", busyText: "清理中",
      noticeText: "",
      submit: async val => {
        apiResult = await api("/api/task-queue/clear", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            platform: pf,
            queue_type: qType,
            scope: val.scope,
            delete_download_records: val.delete_download_records,
          }),
        });
        return true;
      },
    });
  });
  if (!confirmed || !apiResult) return;
  TASK_QUEUE_SELECTED.clear();
  TASK_QUEUE_SELECTED_META.clear();
  const cleared = Number(apiResult.cleared || 0);
  const prot = Number(apiResult.skipped_protected || 0);
  const unc = Number(apiResult.resolved_uncertain || 0);
  toast(
    `已清理 ${fmtNum(cleared)} 条任务${unc ? `（其中 ${fmtNum(unc)} 条中断写操作已转为待核对）` : ""}${prot ? `，已保护 ${fmtNum(prot)} 条受保护任务` : ""}`,
    "ok",
    5500,
  );
  updateTaskQueueSelection();
  await refreshTaskQueue(true);
  refreshTaskQueueBadge();
}

async function resolveTaskResult(queueType, id) {
  const outcome = await uiSelect({
    title: `核对任务 #${id} 的平台结果`,
    hint: "请先到平台检查是否已生效。本操作只记录核对结果，不会发送或重试。尚未查清请取消。",
    value: "",
    options: [{ value: "", label: "请选择核对结论", disabled: true },
      { value: "done", label: "已核实：平台操作已成功" },
      { value: "canceled", label: "取消后续处理，不再重试" }],
  });
  if (!["done", "canceled"].includes(outcome)) return;
  const note = await uiPrompt({ title: "填写核对说明", hint: "例如平台作品链接、核对时间和结果；请勿填写账号凭据。", placeholder: "必填，最多 500 字" });
  if (note === null) return;
  if (!note.trim() || note.trim().length > 500) { toast("核对说明需填写 1–500 字", "err"); return; }
  try {
    await api(`/api/task-queue/${encodeURIComponent(queueType)}/${Number(id)}/resolve`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ outcome, note: note.trim() }),
    });
    toast("核对结果已保存，任务不会自动重试", "ok");
    if (CURRENT_TAB === "publish") await refreshPublish();
    else if (CURRENT_TAB === "autocomment") await refreshCommentTasks();
    else if (CURRENT_TAB === "queue") await refreshTaskQueue();
    await refreshTaskQueueBadge();
  } catch (e) { toast("保存核对结果失败：" + e.message, "err"); }
}

function renderTaskQueuePager(data) {
  const pager = $("queue-pager");
  if (!pager) return;
  TASK_QUEUE_PAGE = Math.max(1, Number(data.page || 1));
  TASK_QUEUE_PAGE_SIZE = Math.max(1, Number(data.page_size || TASK_QUEUE_PAGE_SIZE));
  TASK_QUEUE_PAGES = Math.max(1, Number(data.pages || 1));
  $("queue-page-info").textContent = `第 ${TASK_QUEUE_PAGE} / ${TASK_QUEUE_PAGES} 页 · 共 ${fmtNum(data.total || 0)} 条`;
  $("queue-first").disabled = TASK_QUEUE_PAGE <= 1;
  $("queue-prev").disabled = TASK_QUEUE_PAGE <= 1;
  $("queue-next").disabled = TASK_QUEUE_PAGE >= TASK_QUEUE_PAGES;
  $("queue-last").disabled = TASK_QUEUE_PAGE >= TASK_QUEUE_PAGES;
  if ($("queue-page-size")) $("queue-page-size").value = String(TASK_QUEUE_PAGE_SIZE);
  pager.hidden = Number(data.total || 0) <= TASK_QUEUE_PAGE_SIZE && TASK_QUEUE_PAGES <= 1;
}

function renderTaskQueueSummary(summary = {}) {
  if (taskQueuePlatform() === PLATFORM) globalThis.CreatorHubWorkbench?.queueSummary?.(summary);
  ["active", "pending", "running", "blocked", "failed"].forEach(name => {
    const el = $(`queue-stat-${name}`);
    if (el) el.textContent = fmtNum(Number(summary[name] || 0));
  });
  const badge = $("tb-queue");
  if (badge) badge.textContent = fmtNum(Number(summary.active || 0));
  const clearBtn = $("queue-clear-btn");
  if (clearBtn) {
    const stuckCnt = Number(summary.stuck || 0);
    clearBtn.lastChild.textContent = stuckCnt > 0 ? `清理卡死（${fmtNum(stuckCnt)}）` : "一键清理";
  }
  const selected = $("queue-state")?.value || "active";
  document.querySelectorAll("[data-queue-state]").forEach(button =>
    button.classList.toggle("active", button.dataset.queueState === selected));
}

async function refreshTaskQueue(resetPage = false) {
  const body = $("queue-table");
  if (resetPage) {
    TASK_QUEUE_PAGE = 1;
    TASK_QUEUE_SELECTED.clear();
    TASK_QUEUE_SELECTED_META.clear();
  }
  if (!body) return;
  if (TASK_QUEUE_LOADING) { VIEW_REQUESTS.delete("task-queue"); TASK_QUEUE_REFRESH_PENDING = true; return; }
  const isCurrent = beginViewRequest("task-queue");
  TASK_QUEUE_LOADING = true;
  $("queue-table-wrap")?.classList.add("stale");
  const params = new URLSearchParams({
    platform: taskQueuePlatform(),
    queue_type: $("queue-type")?.value || "",
    state: $("queue-state")?.value || "active",
    q: $("queue-query")?.value.trim() || "",
    page: String(TASK_QUEUE_PAGE),
    page_size: String(TASK_QUEUE_PAGE_SIZE),
  });
  try {
    const data = await api("/api/task-queue?" + params.toString());
    if (!isCurrent()) return;
    TASK_QUEUE_PAGE_ITEMS = new Map();
    for (const it of (data.items || [])) {
      const k = `${it.queue_type}:${Number(it.id)}`;
      TASK_QUEUE_PAGE_ITEMS.set(k, it);
      if (TASK_QUEUE_SELECTED.has(k)) TASK_QUEUE_SELECTED_META.set(k, it);
    }
    const html = data.items?.length
      ? data.items.map(taskQueueRow).join("")
      : empty(9, "当前筛选范围内没有任务", "i-inbox", GLOBAL_MODE ? "切换状态或平台范围后再查看" : "切换任务状态或队列类型后再查看");
    setHtmlIfChanged(body, html);
    updateTaskQueueSelection();
    renderTaskQueueSummary(data.summary || {});
    renderTaskQueuePager(data);
  } catch (e) {
    if (!isCurrent()) return;
    setHtmlIfChanged(body, empty(9, "任务队列加载失败", "i-info", e.message || "请稍后重试"));
    if (CURRENT_TAB === "queue") toast("任务队列加载失败：" + e.message, "err");
  } finally {
    TASK_QUEUE_LOADING = false;
    $("queue-table-wrap")?.classList.remove("stale");
    if (TASK_QUEUE_REFRESH_PENDING) {
      TASK_QUEUE_REFRESH_PENDING = false;
      setTimeout(() => refreshTaskQueue(), 0);
    }
  }
}

async function refreshTaskQueueBadge() {
  if (TASK_QUEUE_BADGE_LOADING || CURRENT_TAB === "queue") return;
  const isCurrent = beginViewRequest("task-queue-badge");
  TASK_QUEUE_BADGE_LOADING = true;
  try {
    const params = new URLSearchParams({ platform: GLOBAL_MODE ? "all" : PLATFORM });
    const data = await api("/api/task-queue/summary?" + params.toString());
    if (!isCurrent() || CURRENT_TAB === "queue") return;
    globalThis.CreatorHubWorkbench?.queueSummary?.(data.summary || {});
    const badge = $("tb-queue");
    if (badge) badge.textContent = fmtNum(Number(data.summary?.active || 0));
  } catch (e) {
    // 导航徽章是辅助信息，失败时保留上次值，不打断当前页面操作。
  } finally { TASK_QUEUE_BADGE_LOADING = false; }
}

function setTaskQueueState(state) {
  const select = $("queue-state");
  if (!select) return;
  select.value = state;
  if (select._csSync) select._csSync();
  refreshTaskQueue(true);
}

function goTaskQueuePage(page) {
  const target = Math.max(1, Math.min(TASK_QUEUE_PAGES, Number(page) || 1));
  if (target === TASK_QUEUE_PAGE) return;
  TASK_QUEUE_PAGE = target;
  refreshTaskQueue();
}

function setTaskQueuePageSize(value) {
  TASK_QUEUE_PAGE_SIZE = Math.max(10, Math.min(100, Number(value) || 20));
  refreshTaskQueue(true);
}

function openTaskQueueSource(tab) {
  if (!PAGE_META[tab]) return;
  switchTab(tab, true);
}

function esc(s) { return (s || "").toString().replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }

async function refreshOverviewSummary() {
  const isCurrent = beginViewRequest("overview-summary");
  const data = await api("/api/overview/summary?platform=" + PLATFORM);
  if (!isCurrent()) return;
  for (const [key, id] of Object.entries({ accounts: "stat-acc", monitors: "stat-mon", downloaded: "stat-dl", comments: "stat-cmt" })) {
    if ($(id)) $(id).textContent = fmtNum(data[key]);
  }
}
let POLL_RUNNING = false, POLL_TIMER = null, POLL_DELAY = 8000;
async function loop() {
  if (POLL_RUNNING) return;
  clearTimeout(POLL_TIMER);
  if (INFLIGHT > 0 || document.hidden || globalThis.CreatorHubWorkbench?.isInteracting?.()) {
    POLL_TIMER = setTimeout(loop, POLL_DELAY);
    return;
  }
  POLL_RUNNING = true;
  const tab = CURRENT_TAB, platform = PLATFORM;
  const failuresBefore = _apiFailures;
  const focused = document.activeElement;
  const editing = focused && focused.matches("input, textarea, select, .cs-trg, .dt-trg, [contenteditable='true']");
  const refreshers = {
    overview: [refreshOverviewSummary, refreshOverviewChart],
    accounts: [refreshAccounts],
    monitors: [refreshMonitors, refreshContents],
    comments: [refreshWatches, refreshComments],
    danmaku: [refreshDanmakuWatches, refreshDanmaku],
    autocomment: [refreshCommentRules, refreshCommentTasks],
    publish: [refreshPublish],
    collections: [refreshCollections],
    "risk-control": [refreshRiskCenter],
    queue: [refreshTaskQueue],
    hub: [refreshHubSummary],
  };
  const jobs = editing ? [] : (refreshers[tab] || []);
  if (tab !== "queue") jobs.push(refreshTaskQueueBadge);
  try {
    const results = await Promise.allSettled(jobs.map(fn => Promise.resolve().then(() => fn())));
    const failed = _apiFailures > failuresBefore || results.some(result => result.status === "rejected");
    POLL_DELAY = failed ? Math.min(POLL_DELAY * 2, 60000) : 8000;
    const panel = document.querySelector(`[data-panel="${tab}"]`);
    if (panel && CURRENT_TAB === tab && PLATFORM === platform) {
      panel.dataset.refreshState = failed ? "stale" : "ready";
      if (failed) panel.setAttribute("aria-label", "刷新暂时失败，显示上次结果，将自动重试");
      else panel.removeAttribute("aria-label");
    }
  } finally {
    POLL_RUNNING = false;
    POLL_TIMER = setTimeout(loop, CURRENT_TAB !== tab || PLATFORM !== platform ? 0 : POLL_DELAY);
  }
}

// initial skeletons while data loads
$("mon-table").innerHTML = skeleton(8);
$("content-table").innerHTML = skeleton(8);
$("sd-history-body").innerHTML = skeleton(8);
$("watch-table").innerHTML = skeleton(8);
$("comment-table").innerHTML = skeleton(6);
$("danmaku-watch-table").innerHTML = skeleton(8);
$("danmaku-table").innerHTML = skeleton(6);
$("collection-job-table").innerHTML = collectionTaskSkeleton(3);
$("collection-content-list").innerHTML = collectionResultSkeleton(4);
$("queue-table").innerHTML = skeleton(9);

// restore last-selected platform & global mode BEFORE restoring tab so global-mode tab guards apply cleanly
PLATFORM = (() => { try { const p = localStorage.getItem("dym-pf"); return ["xhs", "rednote", "douyin", "kuaishou", "shipinhao", "tiktok", "bilibili", "instagram", "twitter", "facebook", "youtube"].includes(p) ? p : "douyin"; } catch (e) { return "douyin"; } })();
GLOBAL_MODE = (() => { try { const g = localStorage.getItem("dym-global"); return g === null ? true : g === "1"; } catch (e) { return true; } })();
if ($("queue-platform") && GLOBAL_MODE) $("queue-platform").value = "all";

// restore last-selected section (default: 总览);旧版四个独立页已并入「账号管理」
const VALID_TABS = ["overview", "media-hub", "remix-studio", "accounts", "risk-control", "queue", "collections", "monitors", "comments", "danmaku", "hub", "tiktok-tools", "youtube-tools", "publish", "autocomment", "share-download", "notifications", "settings"];
const LEGACY_HUB_TABS = ["myworks", "following", "fans", "dm"];
switchTab((() => {
  try {
    const hashTab = decodeURIComponent(location.hash.replace(/^#/, ""));
    if (hashTab === "agent" || (!hashTab && localStorage.getItem("dym-tab") === "agent")) {
      window.CreatorHubOpenAssistant = true;
      return "overview";
    }
    const candidate = VALID_TABS.includes(hashTab)
      ? hashTab
      : (() => {
          const t = localStorage.getItem("dym-tab");
          if (LEGACY_HUB_TABS.includes(t)) { HUB_TAB = t; return "hub"; }
          return VALID_TABS.includes(t) ? t : "overview";
        })();
    if (GLOBAL_MODE && SINGLE_PF_ONLY_TABS.includes(candidate)) return "overview";
    return candidate;
  } catch (e) { return "overview"; }
})());
switchHubTab(HUB_TAB);   // 恢复上次停留的子标签(我的作品/关注/粉丝/私信)
applyPlatformUI();
updateTaskQueuePlatformLabel();

setupMonitorInterval("t-interval", 300);
setupMonitorInterval("w-interval", 600);
setupMonitorInterval("d-w-interval", 0, true);
onTypeChange(); bindPubFilePicker(); onPubType(); populateWatchAccount(); applyDanmakuForm(); resetAcReviewDefaultForPlatform(PLATFORM); onAcMode(); loadSettings(); refreshAccounts(); refreshBrowserRuntimes(); refreshProxies(); refreshChannels(); window.CreatorHubProgress?.start?.(); loop();
enhanceAllSelects();   // 把所有原生 <select> 升级为美化下拉
if (typeof syncShareHistoryPlatformControl === "function") syncShareHistoryPlatformControl();
enhanceAllMetaControls(); // 分组/标签：当前平台词库下拉，可搜索并新增
enhanceAllDateTime();  // 把 datetime-local 升级为自定义日期选择器
// 编辑弹窗和异步列表会动态插入控件；统一做渐进增强，避免新旧样式混用。
const controlEnhancer = new MutationObserver(records => {
  records.forEach(record => record.addedNodes.forEach(node => {
    if (node.nodeType !== 1) return;
    enhanceAllSelects(node);
    enhanceAllDateTime(node);
  }));
});
controlEnhancer.observe(document.body, { childList: true, subtree: true });

// shell 交互：浏览器前进/后退、平台键盘切换、长页面返回顶部。
window.addEventListener("hashchange", () => {
  const tab = decodeURIComponent(location.hash.replace(/^#/, ""));
  if (tab === "agent") {
    history.replaceState(null, "", "#" + CURRENT_TAB);
    window.dispatchEvent(new Event("creatorhub:assistant:open"));
    return;
  }
  if (VALID_TABS.includes(tab) && tab !== CURRENT_TAB) {
    switchTab(tab);
    globalThis.CreatorHubWorkbench?.restoreScroll?.();
  }
});
document.querySelector(".pswitch").addEventListener("keydown", e => {
  if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
  const buttons = [...document.querySelectorAll('.pswitch button[role="tab"]:not(.ps-overflow-hidden):not(.ps-idle-hidden)')];
  if (!buttons.length) return;
  let index = buttons.indexOf(document.activeElement);
  if (index < 0) return;
  e.preventDefault();
  if (e.key === "Home") index = 0;
  else if (e.key === "End") index = buttons.length - 1;
  else index = (index + (e.key === "ArrowRight" ? 1 : -1) + buttons.length) % buttons.length;
  buttons[index].focus();
  switchPlatform(buttons[index].dataset.pf);
});
let _backTopTick = false;
window.addEventListener("scroll", () => {
  if (_backTopTick) return;
  _backTopTick = true;
  requestAnimationFrame(() => {
    const visible = window.scrollY > 520, button = $("backtop");
    button.classList.toggle("show", visible);
    button.tabIndex = visible ? 0 : -1;
    button.setAttribute("aria-hidden", String(!visible));
    _backTopTick = false;
  });
}, { passive: true });
document.addEventListener("visibilitychange", () => { if (!document.hidden) loop(); });

function launchPlatformLogin(pf, mode = "main") {
  if (pf && pf !== "all" && PLATFORM !== pf) {
    PLATFORM = pf;
    ACCOUNTS = ALL_ACCOUNTS.filter(a => a.platform === PLATFORM);
    applyPlatformUI();
  }
  if (mode === "cookie") {
    toggleCookie();
    requestAnimationFrame(() => $("ck-val")?.focus());
    return;
  }
  const creator = mode === "creator";
  if (pf === "xhs") return creator ? startXhsCreatorLogin() : startXhsLogin();
  if (pf === "rednote") return creator ? startRednoteCreatorLogin() : startRednoteLogin();
  if (pf === "kuaishou") return creator ? startKsCreatorLogin() : startKsLogin();
  if (pf === "shipinhao") return startChannelsLogin();
  if (pf === "tiktok") return startTikTokLogin();
  if (pf === "bilibili") return startBilibiliLogin();
  if (pf === "instagram") return startInstagramLogin();
  if (pf === "twitter") return startTwitterLogin();
  if (pf === "facebook") return startFacebookLogin();
  if (pf === "youtube") return startYouTubeLogin();
  return creator ? startCreatorLogin() : startLogin();
}

// Narrow bridge for React islands; business mutations remain in their original handlers.
window.CreatorHubBridge = {
  selectPlatform: switchPlatform,
  getContext: () => ({ tab: CURRENT_TAB, platform: PLATFORM, scope: GLOBAL_MODE ? "all" : PLATFORM, globalMode: GLOBAL_MODE }),
  getAgentContext() {
    const job = CURRENT_TAB === "collections" && COLLECTION_JOB_ID
      ? COLLECTION_JOBS.find(item => item.id === COLLECTION_JOB_ID && item.platform === PLATFORM) : null;
    return { tab: CURRENT_TAB, platform: GLOBAL_MODE ? "all" : PLATFORM, title: (PAGE_META[CURRENT_TAB] || PAGE_META.overview).title,
      task: job ? { task_type: "collections", id: job.id, platform: job.platform, status: job.status } : null };
  },
  navigate: switchTab,
  openAccount: openAccountHub,
  openAggregatedDm,
  launchPlatformLogin,
  accountActions: {
    openBrowser: id => openAccountBrowser(Number(id)),
    relogin: (id, scope = "auto") => relogin(Number(id), scope),
    refreshProfile: id => refreshProfile(Number(id)),
    setProxy: id => setProxy(Number(id)),
    testProxy: id => testProxy(Number(id)),
    setBrowserBackend: id => setBrowserBackend(Number(id)),
    manageFingerprint: id => manageFingerprint(Number(id)),
    checkEnvironment: id => checkBrowserEnvironment(Number(id)),
    delAccount: id => delAccount(Number(id)),
    refreshAll: () => { refreshAccounts(); refreshProxies(); },
  },
  openQueue(state, allPlatforms = GLOBAL_MODE) {
    updateTaskQueuePlatformLabel();
    if ($("queue-platform")) {
      $("queue-platform").value = GLOBAL_MODE ? (allPlatforms ? "all" : PLATFORM) : PLATFORM;
      $("queue-platform")._csSync?.();
    }
    $("queue-state").value = state; $("queue-state")._csSync?.();
    $("queue-query").value = ""; $("queue-type").value = ""; $("queue-type")._csSync?.();
    TASK_QUEUE_PAGE = 1;
    switchTab("queue", true);
  },
  async retry() {
    const refreshers = {
      overview: [refreshOverviewSummary, refreshOverviewChart, refreshTaskQueueBadge, () => window.dispatchEvent(new Event("creatorhub:matrix:refresh"))],
      "media-hub": [() => window.dispatchEvent(new Event("creatorhub:matrix:refresh"))],
      "remix-studio": [() => window.dispatchEvent(new Event("creatorhub:remix:refresh"))],
      accounts: [refreshAccounts, refreshBrowserRuntimes, refreshProxies, () => window.dispatchEvent(new Event("creatorhub:matrix:refresh"))],
      monitors: [refreshMonitors, refreshContents], comments: [refreshWatches, refreshComments],
      danmaku: [refreshDanmakuWatches, refreshDanmaku], collections: [refreshCollections],
      queue: [refreshTaskQueue], publish: [refreshPublish, () => window.dispatchEvent(new Event("creatorhub:matrix:refresh"))],
      autocomment: [refreshCommentRules, refreshCommentTasks],
      notifications: [refreshChannels, refreshWebhooks], settings: [loadSettings],
      "risk-control": [refreshRiskCenter], hub: [refreshHubSummary, refreshHubPanel, () => window.dispatchEvent(new Event("creatorhub:matrix:refresh"))],
      "share-download": [refreshShareHistory],
    };
    await Promise.allSettled((refreshers[CURRENT_TAB] || []).map(fn => Promise.resolve().then(() => fn())));
  },
};
