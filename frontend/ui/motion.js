// Feedback follows real state; no write, focus, or selected value waits for motion.
const media = window.matchMedia("(prefers-reduced-motion: reduce)");
const running = new Set();
const byElement = new WeakMap();
const closing = new Map();
const legacy = new WeakMap();
const modalMarkers = new WeakMap();
export const reducedMotion = () => media.matches || document.documentElement.dataset.motion === "reduced";
const ease = "cubic-bezier(.32,.72,0,1)";
const springEase = "cubic-bezier(.22,1.14,.36,1)";

export function animate(element, frames, duration = 240, easing = ease) {
  if (!element) return null;
  byElement.get(element)?.cancel();
  if (reducedMotion() || !element.animate || !element.isConnected) return null;
  const animation = element.animate(frames, { duration, easing });
  byElement.set(element, animation); running.add(animation);
  const clean = () => { running.delete(animation); if (byElement.get(element) === animation) byElement.delete(element); };
  animation.finished.then(clean, clean);
  return animation;
}

export function reveal(element, axis = "y", direction = 1) {
  return animate(element, [
    { opacity: 0, transform: `translate${axis.toUpperCase()}(${direction * 8}px) scale(.992)` },
    { opacity: 1, transform: "none" },
  ], 260, ease);
}

// Cancellation is explicit and has a timeout fallback. Required cleanup never
// depends solely on animationend (including mid-animation preference changes).
export function cancelExit(element) {
  if (!element) return;
  const state = closing.get(element);
  if (!state) return;
  clearTimeout(state.timer); closing.delete(element); state.animation?.cancel();
  element.inert = state.inert;
  element.removeAttribute("data-ui-closing");
}
export function exit(element, finish, { transform = "translateY(4px)", duration = 120 } = {}) {
  cancelExit(element);
  if (!element || reducedMotion() || !element.animate) { finish(); return; }
  const state = { inert: element.inert, animation: null, timer: null, finish: null };
  element.dataset.uiClosing = "true"; element.inert = true;
  state.finish = () => {
    if (closing.get(element) !== state) return;
    cancelExit(element); finish();
  };
  closing.set(element, state);
  state.animation = animate(element, [{ opacity: 1, transform: "none" }, { opacity: 0, transform }], duration);
  state.timer = setTimeout(state.finish, duration + 50);
  state.animation?.finished.then(state.finish, () => {});
}

function applyMotionPreference() {
  if (!reducedMotion()) return;
  [...closing.values()].forEach(state => state.finish());
  [...running].forEach(animation => animation.cancel());
}
media.addEventListener("change", applyMotionPreference);
window.addEventListener("creatorhub:appearance", applyMotionPreference);

// The selected control always changes immediately. Only its decorative marker
// travels. FLIP animates transform, never layout width/left, and rebases on resize.
export function selectionMarker(container, selector, variant = "segment") {
  if (!container || container.dataset.marker) return () => {};
  const marker = document.createElement("span");
  marker.className = `wb-selection-marker wb-marker-${variant}`;
  marker.setAttribute("aria-hidden", "true");
  container.prepend(marker); container.dataset.marker = variant;
  let previous = null, frame = null;
  const update = (motion = true) => {
    const selected = container.querySelector(selector);
    if (!selected || !container.getClientRects().length) { marker.hidden = true; previous = null; return; }
    const old = previous && marker.getBoundingClientRect();
    byElement.get(marker)?.cancel();
    const target = selected.getBoundingClientRect(), parent = container.getBoundingClientRect();
    const width = target.width, height = variant === "line" ? 2.5 : target.height;
    if (!width) { marker.hidden = true; previous = null; return; }
    const left = target.left - parent.left + container.scrollLeft - container.clientLeft;
    const top = variant === "line" ? Math.max(0, container.clientHeight - height) : target.top - parent.top + container.scrollTop - container.clientTop;
    marker.hidden = false;
    marker.style.cssText = `left:${left}px;top:${top}px;width:${width}px;height:${height}px`;
    if (old && old.width > 0 && motion && (previous !== selected || Math.abs(old.left - target.left) > 1)) {
      const next = marker.getBoundingClientRect();
      animate(marker, [{ transform: `translate(${old.left - next.left}px,${old.top - next.top}px) scaleX(${old.width / width})` }, { transform: "none" }], 300, ease);
    } else if (!motion) byElement.get(marker)?.cancel();
    previous = selected;
  };
  const observer = new MutationObserver(() => {
    cancelAnimationFrame(frame); frame = requestAnimationFrame(() => update());
  });
  observer.observe(container, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ["class", "aria-pressed", "aria-selected", "data-state"] });
  const resize = new ResizeObserver(() => update(false)); resize.observe(container);
  const layout = () => update(false);
  window.addEventListener("creatorhub:appearance", layout);
  window.addEventListener("creatorhub:layout", layout);
  update(false);
  return () => { observer.disconnect(); resize.disconnect(); cancelAnimationFrame(frame); window.removeEventListener("creatorhub:appearance", layout); window.removeEventListener("creatorhub:layout", layout); byElement.get(marker)?.cancel(); marker.remove(); delete container.dataset.marker; };
}

export function installMotion() {
  selectionMarker(document.querySelector(".theme-switch"), '[aria-pressed="true"]');
  selectionMarker(document.querySelector(".pswitch"), '[aria-selected="true"]');
  document.querySelectorAll(".tabbar").forEach(bar => selectionMarker(bar, ".tab.active"));
  document.querySelectorAll(".wb-tablist").forEach(bar => selectionMarker(bar, '[data-state="active"]', "line"));
  document.addEventListener("toggle", event => {
    const details = event.target;
    if (details.tagName !== "DETAILS" || !details.open) return;
    reveal(details.querySelector(".collection-advanced-body,.wb-filter-body") || details.querySelector(":scope > :not(summary)"));
  }, true);
  document.addEventListener("click", event => {
    const theme = event.target.closest("[data-theme-choice]");
    if (theme) animate(theme.querySelector("svg"), [{ opacity: .55, transform: "rotate(-22deg) scale(.82)" }, { opacity: 1, transform: "none" }], 320, springEase);
  });
  // All existing dialogs use these hooks, retaining their business/focus logic.
  window.CreatorHubMotion = {
    reveal, exit, cancelExit, selectionMarker,
    modalOpened(element) {
      cancelExit(element);
      modalMarkers.get(element)?.forEach(clean => clean());
      const cleanups = [...element.querySelectorAll(".fp-segment,.pxp-modes")]
        .map(seg => selectionMarker(seg, "button.active"));
      if (cleanups.length) modalMarkers.set(element, cleanups);
      legacy.set(element, { display: element.style.display || "flex" });
      animate(element, [{ opacity: 0 }, { opacity: 1 }], 220, ease);
      const mobile = element.dataset.editor === "true" && matchMedia("(max-width:600px)").matches;
      const box = element.querySelector(".rp-box,.pv-box");
      const isLightbox = element.id === "preview";
      animate(box, [{
        opacity: isLightbox ? .35 : .65,
        transform: mobile ? "translateY(32px) scale(.985)" : isLightbox ? "scale(.945)" : "translateY(14px) scale(.958)",
      }, { opacity: 1, transform: "none" }], isLightbox ? 340 : 320, ease);
    },
    modalClosed(element) {
      modalMarkers.get(element)?.forEach(clean => clean());
      modalMarkers.delete(element);
      const state = legacy.get(element);
      if (!state || reducedMotion()) return;
      element.style.display = state.display;
      const isLightbox = element.id === "preview";
      animate(element.querySelector(".rp-box,.pv-box"), [
        { opacity: 1, transform: "none" },
        { opacity: 0, transform: isLightbox ? "scale(.96)" : "translateY(10px) scale(.975)" },
      ], 160, "cubic-bezier(.4,0,1,1)");
      exit(element, () => { element.style.display = "none"; legacy.delete(element); }, { transform: "none", duration: 160 });
    },
  };
}
