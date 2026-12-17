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

function markerLayout(selected, container) {
  let left = selected.offsetLeft;
  let top = selected.offsetTop;
  let parent = selected.offsetParent;
  while (parent && parent !== container) {
    left += parent.offsetLeft + parent.clientLeft - parent.scrollLeft;
    top += parent.offsetTop + parent.clientTop - parent.scrollTop;
    parent = parent.offsetParent;
  }
  if (parent === container) {
    return { left, top, width: selected.offsetWidth, height: selected.offsetHeight };
  }
  const target = selected.getBoundingClientRect(), box = container.getBoundingClientRect();
  const sx = container.offsetWidth ? box.width / container.offsetWidth : 1;
  const sy = container.offsetHeight ? box.height / container.offsetHeight : 1;
  return {
    left: (target.left - box.left) / (sx || 1) + container.scrollLeft - container.clientLeft,
    top: (target.top - box.top) / (sy || 1) + container.scrollTop - container.clientTop,
    width: target.width / (sx || 1),
    height: target.height / (sy || 1),
  };
}

// The selected control always changes immediately. Only its decorative marker
// travels. FLIP animates transform, never layout width/left, and rebases on resize.
export function selectionMarker(container, selector, variant = "segment") {
  if (!container || container.dataset.marker) return () => {};
  const marker = document.createElement("span");
  marker.className = `wb-selection-marker wb-marker-${variant}`;
  marker.setAttribute("aria-hidden", "true");
  container.prepend(marker); container.dataset.marker = variant;
  let previous = null, prevBox = null, frame = null;
  const update = (motion = true) => {
    const selected = container.querySelector(selector);
    if (!selected || !container.getClientRects().length || !selected.getClientRects().length) {
      marker.hidden = true; previous = null; prevBox = null; return;
    }
    const oldRect = previous && !marker.hidden ? marker.getBoundingClientRect() : null;
    byElement.get(marker)?.cancel();
    const box = markerLayout(selected, container);
    const width = box.width, height = variant === "line" ? 2.5 : box.height;
    if (!width) { marker.hidden = true; previous = null; prevBox = null; return; }
    const left = box.left;
    const top = variant === "line" ? Math.max(0, container.clientHeight - height) : box.top;
    marker.hidden = false;
    marker.style.cssText = `left:${left}px;top:${top}px;width:${width}px;height:${height}px`;
    const moved = prevBox && (
      previous !== selected
      || Math.abs(prevBox.left - left) > 1
      || Math.abs(prevBox.top - top) > 1
      || Math.abs(prevBox.width - width) > 1
    );
    if (oldRect && oldRect.width > 0 && motion && moved) {
      const nextRect = marker.getBoundingClientRect();
      const parentRect = container.getBoundingClientRect();
      const sx = container.offsetWidth ? parentRect.width / container.offsetWidth : 1;
      const sy = container.offsetHeight ? parentRect.height / container.offsetHeight : 1;
      const dx = (oldRect.left - nextRect.left) / (sx || 1);
      const dy = (oldRect.top - nextRect.top) / (sy || 1);
      const scaleX = nextRect.width > 0 ? oldRect.width / nextRect.width : 1;
      if (Math.abs(dx) > .5 || Math.abs(dy) > .5 || Math.abs(scaleX - 1) > .01) {
        animate(marker, [{ transform: `translate(${dx}px,${dy}px) scaleX(${scaleX})` }, { transform: "none" }], 300, ease);
      }
    } else if (!motion) byElement.get(marker)?.cancel();
    previous = selected;
    prevBox = { left, top, width, height };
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
