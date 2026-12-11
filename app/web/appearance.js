// Run before styles/first paint. Appearance is local to this browser, not an account.
(function () {
  "use strict";
  const root = document.documentElement;
  const key = "creatorhub-appearance";
  const defaults = { theme: "system", density: "comfortable", motion: "system", transparency: "system" };
  const media = typeof window.matchMedia === "function" ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  let saved = true;
  function normalize(value) {
    value = value && typeof value === "object" ? value : {};
    return {
      theme: ["light", "dark", "system"].includes(value.theme) ? value.theme : defaults.theme,
      density: ["comfortable", "compact"].includes(value.density) ? value.density : defaults.density,
      motion: ["system", "reduced"].includes(value.motion) ? value.motion : defaults.motion,
      transparency: ["system", "reduced"].includes(value.transparency) ? value.transparency : defaults.transparency,
    };
  }
  function read() {
    try { return normalize(JSON.parse(localStorage.getItem(key))); }
    catch (_) { return { ...defaults }; }
  }
  let preference = read();
  function snapshot() {
    return { ...preference, resolvedTheme: preference.theme === "system" ? (media && media.matches ? "dark" : "light") : preference.theme, saved };
  }
  function syncControls() {
    const state = snapshot();
    document.querySelectorAll("[data-theme-choice]").forEach(button => {
      button.setAttribute("aria-pressed", String(button.dataset.themeChoice === state.theme));
    });
    const cycleBtn = document.getElementById("theme-cycle-btn");
    if (cycleBtn) {
      const iconId = state.theme === "light" ? "#i-sun" : state.theme === "dark" ? "#i-moon" : "#i-monitor";
      const label = state.theme === "light" ? "日间主题" : state.theme === "dark" ? "夜间主题" : `跟随系统（当前${state.resolvedTheme === "dark" ? "夜间" : "日间"}）`;
      const useEl = cycleBtn.querySelector("use");
      if (useEl) useEl.setAttribute("href", iconId);
      cycleBtn.title = `画面主题：${label}（点击切换）`;
      cycleBtn.setAttribute("aria-label", `切换画面主题，当前${label}`);
    }
    document.querySelectorAll('input[name="appearance-theme"]').forEach(input => { input.checked = input.value === state.theme; });
    document.querySelectorAll('input[name="appearance-density"]').forEach(input => { input.checked = input.value === state.density; });
    const motion = document.getElementById("appearance-motion");
    if (motion) motion.checked = state.motion === "reduced";
    const transparency = document.getElementById("appearance-transparency");
    if (transparency && typeof transparency.addEventListener === "function") transparency.checked = state.transparency === "reduced";
    const status = document.getElementById("appearance-status");
    if (status) status.textContent = `${state.theme === "system" ? "跟随系统 · 当前" : "当前"}${state.resolvedTheme === "dark" ? "夜间" : "日间"}主题 · ${saved ? "偏好自动保存在此浏览器" : "已应用于当前页面，浏览器未保存偏好"}`;
  }
  function syncBrowserChrome() {
    const meta = document.querySelector('meta[name="theme-color"]');
    if (!meta) return;
    const background = document.body && window.getComputedStyle
      ? window.getComputedStyle(document.body).getPropertyValue("--bg").trim() : "";
    meta.content = background || (snapshot().resolvedTheme === "dark" ? "#090b10" : "#f5f5f7");
  }
  let _themeFrame = 0;
  function apply() {
    const state = snapshot();
    const prevTheme = root.dataset.theme;
    const themeChanged = Boolean(prevTheme && prevTheme !== state.resolvedTheme && document.body);
    if (themeChanged) {
      if (_themeFrame) cancelAnimationFrame(_themeFrame);
      root.classList.add("theme-switching");
    }
    root.dataset.theme = state.resolvedTheme;
    root.dataset.themeMode = state.theme;
    root.dataset.density = state.density;
    root.dataset.motion = state.motion;
    root.dataset.transparency = state.transparency;
    root.style.colorScheme = state.resolvedTheme;
    if (themeChanged) {
      void root.offsetHeight;
      _themeFrame = requestAnimationFrame(() => {
        _themeFrame = 0;
        root.classList.remove("theme-switching");
      });
    }
    syncBrowserChrome();
    syncControls();
    window.dispatchEvent(new CustomEvent("creatorhub:appearance", { detail: state }));
  }
  function set(changes) {
    preference = normalize({ ...preference, ...changes });
    try { localStorage.setItem(key, JSON.stringify(preference)); saved = true; }
    catch (_) { saved = false; }
    apply();
  }
  window.CreatorHubAppearance = Object.freeze({ set, get: snapshot });
  apply();
  function bind() {
    syncControls();
    syncBrowserChrome();
    if (document.body && window.MutationObserver) {
      new window.MutationObserver(syncBrowserChrome).observe(document.body, { attributes: true, attributeFilter: ["class"] });
    }
    document.querySelectorAll("[data-theme-choice]").forEach(button => {
      button.addEventListener("click", () => set({ theme: button.dataset.themeChoice }));
    });
    const cycleBtn = document.getElementById("theme-cycle-btn");
    if (cycleBtn) {
      const order = ["light", "dark", "system"];
      cycleBtn.addEventListener("click", () => {
        const cur = snapshot().theme;
        const next = order[(order.indexOf(cur) + 1) % order.length];
        set({ theme: next });
      });
    }
    document.querySelectorAll('input[name="appearance-theme"]').forEach(input => {
      input.addEventListener("change", () => { if (input.checked) set({ theme: input.value }); });
    });
    document.querySelectorAll('input[name="appearance-density"]').forEach(input => {
      input.addEventListener("change", () => { if (input.checked) set({ density: input.value }); });
    });
    const motion = document.getElementById("appearance-motion");
    if (motion) motion.addEventListener("change", () => set({ motion: motion.checked ? "reduced" : "system" }));
    const transparency = document.getElementById("appearance-transparency");
    if (transparency && typeof transparency.addEventListener === "function") {
      transparency.addEventListener("change", () => set({ transparency: transparency.checked ? "reduced" : "system" }));
    }
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", bind, { once: true });
  else bind();
  const onSystemChange = () => { if (preference.theme === "system") apply(); };
  if (media && media.addEventListener) media.addEventListener("change", onSystemChange);
  else if (media && media.addListener) media.addListener(onSystemChange);
  window.addEventListener("storage", event => {
    if (event.key !== key && event.key !== null) return;
    preference = read(); saved = true; apply();
  });
})();
