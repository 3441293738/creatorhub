"""Central, human-dynamics semantics for visible XHS & Rednote page actions."""
from __future__ import annotations

import asyncio
import inspect
import logging
import random
import re
import sys
import unicodedata
from contextlib import asynccontextmanager
from typing import Any, Awaitable, Callable

from .human_interaction import HumanInteractionEngine

_log = logging.getLogger("creatorhub.browser.xhs_interaction")

_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u2060\ufeff]")
_VARIATION_SELECTOR_RE = re.compile(r"[\ufe0e\ufe0f]")
_INLINE_SPACES_RE = re.compile(r"[ \t]+")
_TOPIC_TRIGGER_RE = re.compile(r"[#@][^\s#@]{1,40}$")
_XHS_TOPIC_CHIP_RE = re.compile(r"(#[^\s#\[\]]+)\[话题\]#")
_LINE_BREAK_RE = re.compile(r"[\r\n]+")
_GUIDE_DISMISS_SELECTORS = (
    ".d-popover button.feature-guide__btn",
    '[class*="feature-guide"] button.feature-guide__btn',
    '.d-popover button:has-text("我知道了")',
    '.d-popover button:has-text("知道了")',
    '.d-popover button:has-text("Got it")',
    '[class*="feature-guide"] button:has-text("我知道了")',
    '[class*="feature-guide"] button:has-text("知道了")',
    '[class*="feature-guide"] button:has-text("Got it")',
)


def iter_typing_units(text: str) -> list[str]:
    """Split text into user-perceived units without tearing apart compound emojis."""
    raw = str(text or "")
    if not raw:
        return []
    units: list[str] = []
    idx = 0
    length = len(raw)
    while idx < length:
        ch = raw[idx]
        if ch == "\r" and idx + 1 < length and raw[idx + 1] == "\n":
            units.append("\n")
            idx += 2
            continue
        if ch == "\r":
            units.append("\n")
            idx += 1
            continue
        end = idx + 1
        # Keep regional indicator flag pairs together (e.g. 🇨🇳).
        if 0x1F1E6 <= ord(ch) <= 0x1F1FF and end < length and 0x1F1E6 <= ord(raw[end]) <= 0x1F1FF:
            end += 1
        while end < length:
            nxt = raw[end]
            code = ord(nxt)
            if (
                nxt in ("\ufe0e", "\ufe0f", "\u20e3")
                or 0x1F3FB <= code <= 0x1F3FF
                or unicodedata.category(nxt) in ("Mn", "Mc")
            ):
                end += 1
                continue
            if nxt == "\u200d" and end + 1 < length:
                end += 2
                continue
            break
        units.append(raw[idx:end])
        idx = end
    return units


def utf16_len(text: str) -> int:
    """Return JavaScript String.prototype.length (UTF-16 code units)."""
    return len(str(text or "").encode("utf-16-le")) // 2


def truncate_utf16(text: str, max_units: int) -> str:
    """Truncate text to at most max_units UTF-16 code units on grapheme boundaries."""
    budget = max(0, int(max_units or 0))
    raw = str(text or "")
    if budget <= 0 or not raw:
        return ""
    if utf16_len(raw) <= budget:
        return raw
    used = 0
    out: list[str] = []
    for unit in iter_typing_units(raw):
        cost = utf16_len(unit)
        if used + cost > budget:
            break
        out.append(unit)
        used += cost
    return "".join(out)


class XhsVisibleActionGate:
    """Permit one active, user-visible Xiaohongshu action on the machine."""

    def __init__(self):
        self._semaphore = asyncio.Semaphore(1)
        self.active_account: Any = None
        self._owner_task: asyncio.Task | None = None
        self._depth = 0

    @property
    def owned_by_current_task(self) -> bool:
        return self._owner_task is asyncio.current_task()

    @asynccontextmanager
    async def acquire(self, account_key: Any):
        current = asyncio.current_task()
        if self._owner_task is current:
            if self.active_account != account_key:
                raise RuntimeError("同一可见操作不可嵌套切换小红书账号")
            self._depth += 1
            try:
                yield
            finally:
                self._depth -= 1
            return
        acquired = False
        try:
            await self._semaphore.acquire()
            acquired = True
            self.active_account = account_key
            self._owner_task = current
            self._depth = 1
            yield
        finally:
            if acquired:
                self._depth = 0
                self._owner_task = None
                self.active_account = None
                self._semaphore.release()


class XhsInteractionPolicy:
    """Page-native clicks, input and finite scrolling with human Bezier/keystroke cadence."""

    def __init__(
            self, *, rng: random.Random | None = None,
            sleep: Callable[[float], Awaitable[None]] | None = None):
        self.rng = rng or random.SystemRandom()
        self.sleep = sleep or asyncio.sleep
        self._human = HumanInteractionEngine(rng=self.rng, sleep=self.sleep)
        self._action_count = 0
        self._next_rest_at = int(self.rng.randint(14, 24))

    async def _pause(self, low: float, high: float) -> None:
        await self.sleep(float(self.rng.uniform(low, high)))

    async def pause(self, low: float, high: float) -> None:
        """Public bounded pause for condition-polling loops."""
        if low < 0 or high < low:
            raise ValueError("交互停顿范围无效")
        await self._pause(low, high)

    async def _after_action(self) -> None:
        """Occasionally insert a longer bounded break between action bursts."""
        self._action_count += 1
        if self._action_count < self._next_rest_at:
            return
        self._action_count = 0
        self._next_rest_at = int(self.rng.randint(14, 24))
        await self._pause(1.4, 3.8)

    async def reading_pause(self, *, content_length: int = 0) -> float:
        """Pause after navigation using a bounded content-aware dwell time."""
        length = max(0, min(4000, int(content_length or 0)))
        base = 0.9 + min(5.5, length / 600)
        delay = float(self.rng.uniform(base * 0.85, base * 1.2))
        await self.sleep(delay)
        await self._after_action()
        return delay

    async def dismiss_guide_popovers(
        self, page: Any, *, max_rounds: int = 3
    ) -> int:
        """Close non-blocking XHS/Rednote feature-guide popovers (e.g. 我知道了)."""
        locator_fn = getattr(page, "locator", None)
        if not callable(locator_fn):
            return 0
        dismissed = 0
        for _ in range(max(1, int(max_rounds))):
            closed_this_round = False
            for sel in _GUIDE_DISMISS_SELECTORS:
                try:
                    btn = locator_fn(sel).first
                    if not (await btn.count() and await btn.is_visible()):
                        continue
                    await self.click_visible(btn, timeout=3000, dismiss_guides=False)
                    dismissed += 1
                    closed_this_round = True
                    await self._pause(0.15, 0.32)
                    break
                except Exception:
                    continue
            if not closed_this_round:
                break
        if dismissed:
            _log.info("已自动关闭 %s 个小红书页面功能引导浮层", dismissed)
        return dismissed

    async def click_visible(
        self,
        locator: Any,
        *,
        timeout: int = 10_000,
        dismiss_guides: bool = True,
    ) -> None:
        await locator.wait_for(state="visible", timeout=timeout)
        await locator.scroll_into_view_if_needed(timeout=timeout)
        enabled = getattr(locator, "is_enabled", None)
        if callable(enabled):
            for _ in range(20):
                if await enabled():
                    break
                await self._pause(0.05, 0.12)
            else:
                raise RuntimeError("小红书页面控件当前不可用")

        target_page = getattr(locator, "page", None)
        box = await self._human._read_box(locator, timeout=min(timeout, 3000))
        # Keep custom facade locators (_SubmitLocator / _PublishWebComponentLocator)
        # working via their overridden .click(), while adding Bezier approach first.
        is_custom_facade = locator.__class__.__name__.startswith("_")
        if (
            box is not None
            and target_page is not None
            and getattr(target_page, "mouse", None) is not None
        ):
            vw, vh = 0.0, 0.0
            eval_fn = getattr(target_page, "evaluate", None)
            if callable(eval_fn):
                try:
                    vp = await eval_fn(
                        "() => ({w: window.innerWidth || 0, h: window.innerHeight || 0})"
                    )
                    vw = float((vp or {}).get("w") or 0)
                    vh = float((vp or {}).get("h") or 0)
                except Exception:
                    vw, vh = 0.0, 0.0

            def _in_vp(px: float, py: float) -> bool:
                return not (vw > 0 and vh > 0) or (
                    1.0 <= px <= vw - 1.0 and 1.0 <= py <= vh - 1.0
                )

            tx, ty = self._human.sample_box_point(box)
            hit_ok = _in_vp(tx, ty) and await self._human._point_hits_locator(
                locator, box, tx, ty
            )
            if not hit_ok and dismiss_guides and not is_custom_facade:
                if await self.dismiss_guide_popovers(target_page):
                    box_g = await self._human._read_box(
                        locator, timeout=min(timeout, 2000)
                    )
                    if box_g is not None:
                        box = box_g
                        tx, ty = self._human.sample_box_point(box)
                    hit_ok = _in_vp(tx, ty) and await self._human._point_hits_locator(
                        locator, box, tx, ty
                    )
            if not hit_ok:
                await self._human._scroll_locator_to_center(locator)
                await self._pause(0.10, 0.20)
                box2 = await self._human._read_box(locator, timeout=min(timeout, 2000))
                if box2 is not None:
                    box = box2
                    tx, ty = self._human.sample_box_point(box)
                hit_ok = _in_vp(tx, ty) and await self._human._point_hits_locator(
                    locator, box, tx, ty
                )

            if hit_ok:
                await self._human.move_mouse(target_page, tx, ty)
                await self._pause(0.14, 0.42)
                if not is_custom_facade:
                    box_now = await self._human._read_box(
                        locator, timeout=min(timeout, 1500)
                    )
                    if box_now is not None:
                        if not self._human._point_inside_box(box_now, tx, ty):
                            box = box_now
                            tx, ty = self._human.sample_box_point(box)
                            if not _in_vp(tx, ty):
                                await self._human._scroll_locator_to_center(locator)
                                await self._pause(0.08, 0.16)
                                box_re = await self._human._read_box(
                                    locator, timeout=min(timeout, 1500)
                                )
                                if box_re is not None:
                                    box = box_re
                                    tx, ty = self._human.sample_box_point(box)
                            if _in_vp(tx, ty):
                                await self._human.move_mouse(target_page, tx, ty)
                        else:
                            box = box_now
                    mouse = target_page.mouse
                    if (
                        _in_vp(tx, ty)
                        and await self._human._point_hits_locator(locator, box, tx, ty)
                        and hasattr(mouse, "down")
                        and hasattr(mouse, "up")
                    ):
                        await mouse.down(button="left")
                        await self._pause(0.055, 0.135)
                        await mouse.up(button="left")
                        await self._after_action()
                        return
        else:
            hover_fn = getattr(locator, "hover", None)
            if callable(hover_fn):
                await hover_fn()
                await self._pause(0.18, 0.48)

        if dismiss_guides and not is_custom_facade and target_page is not None:
            await self.dismiss_guide_popovers(target_page)

        click_pos = None
        if box is not None:
            px, py = self._human.sample_box_point(box)
            if "tx" in locals() and "ty" in locals() and self._human._point_inside_box(box, tx, ty):
                px, py = tx, ty
            rel_x = round(max(1.0, min(float(box["width"]) - 1.0, px - float(box["x"]))), 2)
            rel_y = round(max(1.0, min(float(box["height"]) - 1.0, py - float(box["y"]))), 2)
            click_pos = {"x": rel_x, "y": rel_y}

        hold_ms = int(self.rng.uniform(55, 132))
        try:
            if click_pos is not None:
                await locator.click(delay=hold_ms, position=click_pos)
            else:
                await locator.click(delay=hold_ms)
        except TypeError:
            try:
                await locator.click(delay=hold_ms)
            except TypeError:
                await locator.click()
        await self._after_action()

    @staticmethod
    def _strip_empty_markers(text: str) -> str:
        return _ZERO_WIDTH_RE.sub("", str(text or "")).strip()

    async def _inspect_editable(self, locator: Any) -> dict[str, Any]:
        meta: dict[str, Any] = {
            "is_input": False,
            "is_textarea": False,
            "is_contenteditable": False,
            "focused": True,
            "has_existing": True,
            "max_length": 0,
            "from_dom": False,
        }
        eval_fn = getattr(locator, "evaluate", None)
        if callable(eval_fn):
            try:
                info = await eval_fn(
                    """el => {
                        const tag = String(el.tagName || '').toUpperCase();
                        const isInput = tag === 'INPUT';
                        const isTextarea = tag === 'TEXTAREA';
                        const isContentEditable = !!(
                            el.isContentEditable
                            || (typeof el.getAttribute === 'function'
                                && String(el.getAttribute('contenteditable') || '').toLowerCase() === 'true')
                        );
                        const doc = el.ownerDocument;
                        const active = doc ? doc.activeElement : null;
                        const focused = !active ? true : !!(
                            active === el
                            || (typeof el.contains === 'function' && el.contains(active))
                        );
                        const raw = (isInput || isTextarea)
                            ? String(el.value ?? '')
                            : String(el.innerText ?? el.textContent ?? '');
                        const ml = typeof el.getAttribute === 'function'
                            ? Number(el.getAttribute('maxlength') ?? -1)
                            : -1;
                        return {
                            isInput,
                            isTextarea,
                            isContentEditable,
                            focused,
                            text: raw,
                            maxLength: Number.isFinite(ml) && ml > 0 ? ml : 0,
                        };
                    }"""
                )
                if isinstance(info, dict) and "text" in info:
                    is_input = bool(info.get("isInput"))
                    is_textarea = bool(info.get("isTextarea"))
                    is_ce = bool(info.get("isContentEditable")) or not (
                        is_input or is_textarea
                    )
                    raw_text = str(info.get("text") or "")
                    meta.update(
                        {
                            "is_input": is_input,
                            "is_textarea": is_textarea,
                            "is_contenteditable": is_ce,
                            "focused": bool(info.get("focused", True)),
                            "has_existing": bool(
                                raw_text
                                if (is_input or is_textarea)
                                else self._strip_empty_markers(raw_text)
                            ),
                            "max_length": int(info.get("maxLength") or 0),
                            "from_dom": is_ce,
                        }
                    )
                    return meta
            except Exception:
                pass

        try:
            val = await locator.input_value()
            meta["is_input"] = True
            meta["has_existing"] = bool(str(val or ""))
            return meta
        except Exception:
            meta["is_contenteditable"] = True
            meta["from_dom"] = True
            try:
                dom_txt = await locator.evaluate(
                    "el => String(el.value ?? el.innerText ?? el.textContent ?? '')"
                )
                meta["has_existing"] = bool(self._strip_empty_markers(dom_txt))
            except Exception:
                meta["has_existing"] = True
            return meta

    async def _ensure_focus(
        self, locator: Any, *, move_caret_to_end: bool = False
    ) -> None:
        if move_caret_to_end:
            eval_fn = getattr(locator, "evaluate", None)
            if callable(eval_fn):
                try:
                    await eval_fn(
                        """el => {
                            if (typeof el.focus === 'function') el.focus();
                            if (el.isContentEditable) {
                                const doc = el.ownerDocument;
                                const sel = doc && typeof doc.getSelection === 'function'
                                    ? doc.getSelection() : null;
                                if (sel) {
                                    const ps = el.querySelectorAll('p');
                                    const target = ps.length ? ps[ps.length - 1] : el;
                                    const range = doc.createRange();
                                    range.selectNodeContents(target);
                                    range.collapse(false);
                                    sel.removeAllRanges();
                                    sel.addRange(range);
                                }
                            } else if (typeof el.setSelectionRange === 'function') {
                                const n = String(el.value ?? '').length;
                                el.setSelectionRange(n, n);
                            }
                        }"""
                    )
                    await self._pause(0.03, 0.08)
                    return
                except Exception:
                    pass
        focus_fn = getattr(locator, "focus", None)
        if callable(focus_fn):
            try:
                await focus_fn()
                await self._pause(0.03, 0.08)
                return
            except Exception:
                pass
        try:
            await locator.click()
            await self._pause(0.03, 0.08)
        except Exception:
            pass

    async def _press_key(
        self,
        locator: Any,
        key: str,
        *,
        target_page: Any | None = None,
    ) -> None:
        keyboard = getattr(target_page, "keyboard", None) if target_page is not None else None
        if keyboard is not None and hasattr(keyboard, "press"):
            try:
                await keyboard.press(key)
                return
            except Exception:
                pass
        await locator.press(key)

    async def _clear_editable(
        self,
        locator: Any,
        *,
        meta: dict[str, Any],
        page: Any | None = None,
        aggressive: bool = False,
    ) -> None:
        target_page = page or getattr(locator, "page", None)
        modifier = "Meta" if sys.platform == "darwin" else "Control"
        await self._press_key(locator, f"{modifier}+A", target_page=target_page)
        await self._pause(0.04, 0.11)
        await self._press_key(locator, "Backspace", target_page=target_page)
        await self._pause(0.05, 0.14)
        after = await self._inspect_editable(locator)
        if not after["has_existing"]:
            return
        if not meta.get("is_contenteditable") and callable(getattr(locator, "fill", None)):
            try:
                await locator.fill("")
                await self._pause(0.04, 0.10)
                return
            except Exception:
                pass
        if aggressive or after["has_existing"]:
            await self._ensure_focus(locator)
            await self._press_key(locator, f"{modifier}+A", target_page=target_page)
            await self._pause(0.04, 0.10)
            await self._press_key(locator, "Backspace", target_page=target_page)
            await self._pause(0.03, 0.08)
            await self._press_key(locator, "Delete", target_page=target_page)
            await self._pause(0.04, 0.10)

    async def _prepare_input(
        self, locator: Any, *, page: Any | None = None
    ) -> dict[str, Any]:
        await self.click_visible(locator, timeout=10_000)
        await self._pause(0.06, 0.16)
        meta = await self._inspect_editable(locator)
        if not meta["focused"]:
            await self._ensure_focus(locator)
            meta = await self._inspect_editable(locator)
        if meta["has_existing"]:
            await self._clear_editable(locator, meta=meta, page=page)
        return meta

    async def _send_typing_unit(
        self,
        locator: Any,
        unit: str,
        *,
        hold_ms: int,
        target_page: Any | None = None,
    ) -> None:
        keyboard = getattr(target_page, "keyboard", None) if target_page is not None else None
        is_complex = len(unit) > 1 or ord(unit[0]) > 0xFFFF
        if is_complex and keyboard is not None and hasattr(keyboard, "insert_text"):
            await keyboard.insert_text(unit)
            return
        if keyboard is not None and hasattr(keyboard, "type"):
            await keyboard.type(unit, delay=hold_ms)
            return
        await locator.press_sequentially(unit, delay=hold_ms)

    async def _insert_line_chunk(
        self,
        locator: Any,
        chunk: str,
        *,
        target_page: Any | None = None,
    ) -> None:
        if not chunk:
            return
        keyboard = getattr(target_page, "keyboard", None) if target_page is not None else None
        if keyboard is not None and hasattr(keyboard, "insert_text"):
            await keyboard.insert_text(chunk)
            return
        await locator.press_sequentially(chunk, delay=0)

    async def _editor_newline_state(self, locator: Any) -> dict[str, Any] | None:
        """Inspect block/paragraph count and trailing emptiness to verify Enter split."""
        eval_fn = getattr(locator, "evaluate", None)
        if not callable(eval_fn):
            return None
        try:
            state = await eval_fn(
                """el => {
                    const tag = String(el.tagName || '').toUpperCase();
                    if (tag === 'INPUT') {
                        return null;
                    }
                    if (tag === 'TEXTAREA') {
                        const val = String(el.value ?? '');
                        return {
                            kind: 'textarea',
                            count: val.split('\\n').length,
                            last_empty: val.endsWith('\\n'),
                        };
                    }
                    const ps = el.querySelectorAll('p');
                    if (ps.length > 0) {
                        const lastP = ps[ps.length - 1];
                        const lastTxt = String(lastP.innerText ?? lastP.textContent ?? '')
                            .replace(/[\\u200b\\u200c\\u2060\\ufeff\\s]+/g, '');
                        return {
                            kind: 'p',
                            count: ps.length,
                            last_empty: lastTxt.length === 0,
                        };
                    }
                    const txt = String(el.innerText ?? '');
                    return {
                        kind: 'other',
                        count: el.querySelectorAll('div, br').length,
                        last_empty: txt.endsWith('\\n'),
                    };
                }"""
            )
            if isinstance(state, dict) and "count" in state:
                return {
                    "kind": str(state.get("kind") or "other"),
                    "count": int(state.get("count") or 0),
                    "last_empty": bool(state.get("last_empty")),
                }
            return None
        except Exception:
            return None

    @staticmethod
    def _newline_took_effect(
        before: dict[str, Any] | None, after: dict[str, Any] | None
    ) -> bool:
        if before is None or after is None:
            return True
        if after["count"] <= before["count"]:
            return False
        if after["kind"] == "p":
            return bool(after["last_empty"])
        return True

    async def _dismiss_editor_suggestion(
        self, locator: Any, *, refocus: bool = True
    ) -> None:
        """Blur the editor briefly so TipTap's #topic/@mention popover closes cleanly."""
        eval_fn = getattr(locator, "evaluate", None)
        if callable(eval_fn):
            try:
                await eval_fn("el => { if (typeof el.blur === 'function') el.blur(); }")
                await self._pause(0.10, 0.18)
            except Exception:
                pass
        if refocus:
            await self._ensure_focus(locator, move_caret_to_end=True)
            await self._pause(0.06, 0.12)

    async def _press_newline(
        self,
        locator: Any,
        *,
        target_page: Any | None = None,
        enter_for_newline: bool = False,
        preceding_line: str = "",
    ) -> None:
        has_topic_trigger = bool(
            enter_for_newline and _TOPIC_TRIGGER_RE.search(preceding_line)
        )
        before_state = (
            await self._editor_newline_state(locator) if enter_for_newline else None
        )
        if has_topic_trigger:
            # Close Xiaohongshu's TipTap #topic/@mention autocomplete popover
            # via blur+refocus so Enter splits the paragraph instead of racing
            # with an async topic conversion.
            await self._dismiss_editor_suggestion(locator, refocus=True)
        key = "Enter" if enter_for_newline else "Shift+Enter"
        await self._press_key(locator, key, target_page=target_page)
        await self._pause(
            0.14 if has_topic_trigger else 0.06,
            0.24 if has_topic_trigger else 0.16,
        )

        if enter_for_newline and before_state is not None:
            after_state = await self._editor_newline_state(locator)
            if not self._newline_took_effect(before_state, after_state):
                _log.info(
                    "小红书编辑器首个 Enter 未切出新段落，补按 Enter: before=%s after=%s",
                    before_state,
                    after_state,
                )
                await self._pause(0.18, 0.28)
                await self._ensure_focus(locator, move_caret_to_end=True)
                await self._press_key(locator, "Enter", target_page=target_page)
                await self._pause(0.10, 0.18)
                after_retry = await self._editor_newline_state(locator)
                if not self._newline_took_effect(before_state, after_retry):
                    _log.info(
                        "小红书编辑器二次 Enter 仍未切段，尝试 Shift+Enter: before=%s after=%s",
                        before_state,
                        after_retry,
                    )
                    await self._ensure_focus(locator, move_caret_to_end=True)
                    await self._press_key(
                        locator, "Shift+Enter", target_page=target_page
                    )
                    await self._pause(0.08, 0.15)

    async def _set_caret_in_paragraph(
        self, locator: Any, *, from_end: int = 1
    ) -> bool:
        """Place caret at the end of the Nth paragraph from the end (1=last, 2=prev)."""
        eval_fn = getattr(locator, "evaluate", None)
        if not callable(eval_fn):
            return False
        try:
            ok = await eval_fn(
                """(el, fromEnd) => {
                    if (typeof el.focus === 'function') el.focus();
                    const ps = el.querySelectorAll('p');
                    const idx = ps.length - Number(fromEnd || 1);
                    if (idx < 0 || idx >= ps.length) return false;
                    const target = ps[idx];
                    const doc = el.ownerDocument;
                    const sel = doc && typeof doc.getSelection === 'function'
                        ? doc.getSelection() : null;
                    if (!sel) return false;
                    const range = doc.createRange();
                    range.selectNodeContents(target);
                    range.collapse(false);
                    sel.removeAllRanges();
                    sel.addRange(range);
                    return true;
                }""",
                int(from_end),
            )
            return bool(ok)
        except Exception:
            return False

    async def _caret_in_paragraph(
        self, locator: Any, *, from_end: int = 1
    ) -> bool:
        eval_fn = getattr(locator, "evaluate", None)
        if not callable(eval_fn):
            return False
        try:
            ok = await eval_fn(
                """(el, fromEnd) => {
                    const ps = el.querySelectorAll('p');
                    const idx = ps.length - Number(fromEnd || 1);
                    if (idx < 0 || idx >= ps.length) return false;
                    const target = ps[idx];
                    const doc = el.ownerDocument;
                    const sel = doc && typeof doc.getSelection === 'function'
                        ? doc.getSelection() : null;
                    if (!sel || !sel.anchorNode) return false;
                    return target === sel.anchorNode || target.contains(sel.anchorNode);
                }""",
                int(from_end),
            )
            return bool(ok)
        except Exception:
            return False

    async def _precreate_next_paragraph(
        self, locator: Any, *, target_page: Any | None = None
    ) -> bool:
        """Create the following empty <p> BEFORE typing a #topic/@mention line.

        Pressing Enter while the current <p> is still empty avoids Xiaohongshu's
        TipTap #topic popover intercepting Enter or converting/swallowing the break.
        """
        before = await self._editor_newline_state(locator)
        if before is None or before["kind"] != "p" or not before["last_empty"]:
            return False
        await self._press_key(locator, "Enter", target_page=target_page)
        await self._pause(0.06, 0.14)
        after = await self._editor_newline_state(locator)
        if not self._newline_took_effect(before, after):
            return False
        await self._press_key(locator, "ArrowUp", target_page=target_page)
        await self._pause(0.04, 0.09)
        if not await self._caret_in_paragraph(locator, from_end=2):
            await self._set_caret_in_paragraph(locator, from_end=2)
            await self._pause(0.03, 0.07)
        return True

    async def _advance_to_precreated_paragraph(
        self, locator: Any, *, target_page: Any | None = None
    ) -> bool:
        """Move caret out of a #topic line into the pre-created empty next <p>.

        Prefers a real Bezier mouse click on an unoccluded clear point of the
        empty next paragraph (genuine isTrusted pointer/selection events) and
        falls back to blur + DOM selection only if the topic popover physically
        covers the paragraph.
        """
        page = target_page or getattr(locator, "page", None)
        loc_fn = getattr(locator, "locator", None)
        mouse = getattr(page, "mouse", None) if page is not None else None
        if callable(loc_fn) and mouse is not None and hasattr(mouse, "down") and hasattr(mouse, "up"):
            try:
                last_p = loc_fn("p").last
                box = await self._human._read_box(last_p, timeout=1200)
                if box is not None:
                    bx = float(box.get("x") or 0.0)
                    by = float(box.get("y") or 0.0)
                    bw = float(box.get("width") or 0.0)
                    bh = float(box.get("height") or 0.0)
                    # Sample on the right-side clear area to avoid left-aligned #topic popovers.
                    ratios = (0.76, 0.86, 0.62, 0.45)
                    for ratio in ratios:
                        tx = round(
                            bx + max(4.0, min(bw - 4.0, bw * ratio + self.rng.uniform(-12.0, 12.0))),
                            2,
                        )
                        ty = round(
                            by + max(2.0, min(bh - 2.0, bh * self.rng.uniform(0.32, 0.68))),
                            2,
                        )
                        if await self._human._point_hits_locator(last_p, box, tx, ty):
                            await self._human.move_mouse(page, tx, ty)
                            await self._pause(0.08, 0.18)
                            await mouse.down(button="left")
                            await self._pause(0.055, 0.135)
                            await mouse.up(button="left")
                            await self._pause(0.07, 0.15)
                            if await self._caret_in_paragraph(locator, from_end=1):
                                return True
                            break
            except Exception:
                pass

        eval_fn = getattr(locator, "evaluate", None)
        if callable(eval_fn):
            try:
                await eval_fn("el => { if (typeof el.blur === 'function') el.blur(); }")
                await self._pause(0.06, 0.12)
            except Exception:
                pass
        moved = await self._set_caret_in_paragraph(locator, from_end=1)
        await self._pause(0.08, 0.14)
        if moved and not await self._caret_in_paragraph(locator, from_end=1):
            moved = await self._set_caret_in_paragraph(locator, from_end=1)
            await self._pause(0.06, 0.12)
        return moved

    async def _maybe_dismiss_trailing_popover(
        self,
        locator: Any,
        text: str,
        *,
        target_page: Any | None = None,
        enter_for_newline: bool = False,
    ) -> None:
        if not enter_for_newline or not text:
            return
        last_line = text.rsplit("\n", 1)[-1]
        if _TOPIC_TRIGGER_RE.search(last_line):
            await self._dismiss_editor_suggestion(locator, refocus=False)

    async def _fallback_reenter(
        self,
        locator: Any,
        expected: str,
        *,
        meta: dict[str, Any],
        target_page: Any | None = None,
        enter_for_newline: bool = False,
    ) -> None:
        await self.click_visible(locator, timeout=10_000)
        await self._pause(0.06, 0.14)
        await self._ensure_focus(locator)
        await self._clear_editable(
            locator, meta=meta, page=target_page, aggressive=True
        )
        await self._ensure_focus(locator)

        lines = expected.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        skip_next_newline = False
        for idx, line in enumerate(lines):
            if idx > 0 and not skip_next_newline:
                await self._press_newline(
                    locator,
                    target_page=target_page,
                    enter_for_newline=enter_for_newline,
                    preceding_line=lines[idx - 1],
                )
            skip_next_newline = False
            precreated = False
            if (
                enter_for_newline
                and meta.get("is_contenteditable")
                and line
                and idx + 1 < len(lines)
                and _TOPIC_TRIGGER_RE.search(line)
            ):
                precreated = await self._precreate_next_paragraph(
                    locator, target_page=target_page
                )
            if line:
                await self._insert_line_chunk(locator, line, target_page=target_page)
                await self._pause(0.04, 0.10)
            if precreated:
                skip_next_newline = await self._advance_to_precreated_paragraph(
                    locator, target_page=target_page
                )
        await self._maybe_dismiss_trailing_popover(
            locator,
            expected,
            target_page=target_page,
            enter_for_newline=enter_for_newline,
        )
        await self._pause(0.15, 0.28)

        actual, is_multiline = await self._read_editable_text(locator, meta=meta)
        effective_multiline = is_multiline or bool(meta.get("is_contenteditable"))
        if self._texts_match(actual, expected, multiline=effective_multiline):
            return

        # Last-resort recovery for standard <input>/<textarea> controls.
        if not meta.get("is_contenteditable") and callable(getattr(locator, "fill", None)):
            try:
                await locator.fill(expected)
                await self._pause(0.12, 0.24)
            except Exception:
                pass

    async def type_short(
        self,
        locator: Any,
        text: str,
        *,
        page: Any | None = None,
        field_name: str = "",
        enter_for_newline: bool = False,
    ) -> None:
        target_page = page or getattr(locator, "page", None)
        meta = await self._prepare_input(locator, page=target_page)
        content = str(text).replace("\r\n", "\n").replace("\r", "\n")
        if meta.get("is_input") and "\n" in content:
            content = _LINE_BREAK_RE.sub(" ", content).strip()
        lines = content.split("\n")
        burst_left = int(self.rng.randint(3, 7))
        skip_next_newline = False
        for line_idx, line in enumerate(lines):
            if line_idx > 0 and not skip_next_newline:
                await self._press_newline(
                    locator,
                    target_page=target_page,
                    enter_for_newline=enter_for_newline,
                    preceding_line=lines[line_idx - 1],
                )
                burst_left = int(self.rng.randint(3, 7))
            skip_next_newline = False
            precreated = False
            if (
                enter_for_newline
                and meta.get("is_contenteditable")
                and line
                and line_idx + 1 < len(lines)
                and _TOPIC_TRIGGER_RE.search(line)
            ):
                precreated = await self._precreate_next_paragraph(
                    locator, target_page=target_page
                )
            for unit in iter_typing_units(line):
                hold_ms = int(self.rng.triangular(24, 76, 42))
                await self._send_typing_unit(
                    locator, unit, hold_ms=hold_ms, target_page=target_page
                )
                await self._pause(0.05, 0.16)
                burst_left -= 1
                if unit in ",，。.!！?？;；:：":
                    await self._pause(0.2, 0.55)
                elif unit.isspace() or burst_left <= 0:
                    await self._pause(0.1, 0.3)
                    burst_left = int(self.rng.randint(3, 7))
            if precreated:
                skip_next_newline = await self._advance_to_precreated_paragraph(
                    locator, target_page=target_page
                )
        await self._maybe_dismiss_trailing_popover(
            locator,
            content,
            target_page=target_page,
            enter_for_newline=enter_for_newline,
        )
        await self._pause(0.06, 0.14)
        await self._verify_or_recover(
            locator,
            content,
            meta=meta,
            target_page=target_page,
            field_name=field_name,
            enter_for_newline=enter_for_newline,
        )
        await self.reading_pause(content_length=len(content))

    async def insert_long(
        self,
        locator: Any,
        text: str,
        *,
        page: Any | None = None,
        field_name: str = "",
        enter_for_newline: bool = False,
    ) -> None:
        target_page = page or getattr(locator, "page", None)
        if target_page is None or not hasattr(target_page, "keyboard"):
            raise RuntimeError("长文本输入缺少活动页面")
        meta = await self._prepare_input(locator, page=target_page)
        content = str(text).replace("\r\n", "\n").replace("\r", "\n")
        if meta.get("is_input") and "\n" in content:
            content = _LINE_BREAK_RE.sub(" ", content).strip()

        # 变化前缀长度与分段字数，混合思考停顿，避免形成固定字数切片指纹；
        # 换行显式走按键而不塞进 insert_text，兼容 TipTap / ProseMirror 编辑器。
        head_budget = int(self.rng.randint(5, 18))
        paused_after_head = False
        lines = content.split("\n")
        skip_next_newline = False
        for line_idx, line in enumerate(lines):
            if line_idx > 0 and not skip_next_newline:
                await self._press_newline(
                    locator,
                    target_page=target_page,
                    enter_for_newline=enter_for_newline,
                    preceding_line=lines[line_idx - 1],
                )
            skip_next_newline = False
            if not line:
                continue

            precreated = False
            if (
                enter_for_newline
                and meta.get("is_contenteditable")
                and line_idx + 1 < len(lines)
                and _TOPIC_TRIGGER_RE.search(line)
            ):
                precreated = await self._precreate_next_paragraph(
                    locator, target_page=target_page
                )

            units = iter_typing_units(line)
            u_idx = 0
            if head_budget > 0:
                take = min(len(units), head_budget)
                for unit in units[:take]:
                    hold_ms = int(self.rng.triangular(22, 82, 44))
                    await self._send_typing_unit(
                        locator, unit, hold_ms=hold_ms, target_page=target_page
                    )
                    await self._pause(0.04, 0.14)
                head_budget -= take
                u_idx = take

            if u_idx < len(units):
                if not paused_after_head:
                    await self._pause(0.18, 0.48)
                    paused_after_head = True
                    # Confirm focus stayed inside the editor before chunked insert_text.
                    cur = await self._inspect_editable(locator)
                    if not cur["focused"]:
                        if precreated:
                            await self._set_caret_in_paragraph(locator, from_end=2)
                        else:
                            await self._ensure_focus(locator, move_caret_to_end=True)
                rest_units = units[u_idx:]
                pos = 0
                while pos < len(rest_units):
                    step = int(self.rng.triangular(18, 86, 46))
                    end = min(len(rest_units), pos + step)
                    for idx in range(end - 1, pos + 10, -1):
                        if rest_units[idx] in "。！？；，,!?;":
                            end = idx + 1
                            break
                    chunk = "".join(rest_units[pos:end])
                    await self._insert_line_chunk(
                        locator, chunk, target_page=target_page
                    )
                    pos = end
                    if pos < len(rest_units) or (
                        not precreated and line_idx + 1 < len(lines)
                    ):
                        if self.rng.random() < 0.22:
                            await self._pause(0.45, 0.95)
                        else:
                            await self._pause(0.16, 0.48)

            if precreated:
                skip_next_newline = await self._advance_to_precreated_paragraph(
                    locator, target_page=target_page
                )
                if self.rng.random() < 0.22:
                    await self._pause(0.45, 0.95)
                else:
                    await self._pause(0.16, 0.48)

        await self._maybe_dismiss_trailing_popover(
            locator,
            content,
            target_page=target_page,
            enter_for_newline=enter_for_newline,
        )
        await self._pause(0.08, 0.18)
        await self._verify_or_recover(
            locator,
            content,
            meta=meta,
            target_page=target_page,
            field_name=field_name,
            enter_for_newline=enter_for_newline,
        )
        await self.reading_pause(content_length=len(content))

    @staticmethod
    def _normalize_verified_text(value: str, *, multiline: bool) -> str:
        text = unicodedata.normalize("NFC", str(value or ""))
        text = _ZERO_WIDTH_RE.sub("", text)
        text = _VARIATION_SELECTOR_RE.sub("", text)
        text = (
            text.replace("\r\n", "\n")
            .replace("\r", "\n")
            .replace("\xa0", " ")
        )
        if multiline:
            text = _XHS_TOPIC_CHIP_RE.sub(r"\1", text)
            lines = [_INLINE_SPACES_RE.sub(" ", line).strip() for line in text.split("\n")]
            return "\n".join(line for line in lines if line)
        return _INLINE_SPACES_RE.sub(" ", text).strip()

    @classmethod
    def _texts_match(cls, actual: str, expected: str, *, multiline: bool) -> bool:
        return cls._normalize_verified_text(
            actual, multiline=multiline
        ) == cls._normalize_verified_text(expected, multiline=multiline)

    @classmethod
    def _mismatch_diagnostic(
        cls,
        actual: str,
        expected: str,
        *,
        multiline: bool,
        field_name: str = "",
        max_length: int = 0,
    ) -> tuple[str, str]:
        norm_exp = cls._normalize_verified_text(expected, multiline=multiline)
        norm_act = cls._normalize_verified_text(actual, multiline=multiline)
        diff_at = 0
        limit = min(len(norm_exp), len(norm_act))
        while diff_at < limit and norm_exp[diff_at] == norm_act[diff_at]:
            diff_at += 1
        label = field_name or ("正文" if multiline else "输入框")
        parts = [
            f"字段={label}",
            f"期望长度={len(norm_exp)}",
            f"实际长度={len(norm_act)}",
            f"首个差异位置={diff_at}",
        ]
        if max_length > 0:
            parts.append(f"maxlength={max_length}")
        summary = ", ".join(parts)
        exp_ctx = repr(norm_exp[max(0, diff_at - 12): diff_at + 20])
        act_ctx = repr(norm_act[max(0, diff_at - 12): diff_at + 20])
        detail = f"{summary}, exp_ctx={exp_ctx}, act_ctx={act_ctx}"
        return summary, detail

    async def _read_editable_text(
        self,
        locator: Any,
        *,
        meta: dict[str, Any] | None = None,
    ) -> tuple[str, bool]:
        from_dom = False
        try:
            actual = await locator.input_value()
            is_multiline = bool(
                (meta or {}).get("is_textarea")
                or "\n" in str(actual or "")
            )
            return str(actual or ""), is_multiline
        except Exception:
            from_dom = True
            actual = await locator.evaluate(
                "el => el.value ?? el.innerText ?? el.textContent ?? ''"
            )
            return str(actual or ""), from_dom

    async def _verify_or_recover(
        self,
        locator: Any,
        expected: str,
        *,
        meta: dict[str, Any],
        target_page: Any | None = None,
        field_name: str = "",
        enter_for_newline: bool = False,
    ) -> None:
        actual, is_multiline = await self._read_editable_text(locator, meta=meta)
        effective_multiline = is_multiline or bool(meta.get("is_contenteditable"))
        if self._texts_match(actual, expected, multiline=effective_multiline):
            return

        # Give SPA/TipTap one brief settle window before concluding a mismatch.
        await self._pause(0.18, 0.30)
        actual, is_multiline = await self._read_editable_text(locator, meta=meta)
        effective_multiline = is_multiline or bool(meta.get("is_contenteditable"))
        if self._texts_match(actual, expected, multiline=effective_multiline):
            return

        _summary, detail = self._mismatch_diagnostic(
            actual,
            expected,
            multiline=effective_multiline,
            field_name=field_name,
            max_length=int(meta.get("max_length") or 0),
        )
        _log.warning("小红书文本首次输入校验不一致，尝试清空兜底重填: %s", detail)

        await self._fallback_reenter(
            locator,
            expected,
            meta=meta,
            target_page=target_page,
            enter_for_newline=enter_for_newline,
        )
        await self._verify_text(
            locator,
            expected,
            field_name=field_name,
            meta=meta,
        )

    async def _verify_text(
        self,
        locator: Any,
        expected: str,
        *,
        field_name: str = "",
        meta: dict[str, Any] | None = None,
    ) -> None:
        actual, is_multiline = await self._read_editable_text(locator, meta=meta)
        effective_multiline = is_multiline or bool((meta or {}).get("is_contenteditable"))
        if not self._texts_match(actual, expected, multiline=effective_multiline):
            summary, detail = self._mismatch_diagnostic(
                actual,
                expected,
                multiline=effective_multiline,
                field_name=field_name,
                max_length=int((meta or {}).get("max_length") or 0),
            )
            _log.warning("小红书文本输入校验仍不一致: %s", detail)
            raise RuntimeError(f"小红书文本输入结果与预期不一致（{summary}）")

    async def scroll_step(
        self,
        page: Any,
        *,
        direction: int = 1,
        distance: int | None = None,
        settle: bool = True,
    ) -> int:
        amount = (
            int(distance)
            if distance is not None and int(distance) > 0
            else int(self.rng.triangular(350, 900, 610))
        )
        return await self._human.scroll_wheel(
            page, distance=amount, direction=direction, settle=settle
        )

    async def scroll_until(
            self, page: Any,
            predicate: Callable[[], bool | Awaitable[bool]],
            *, max_steps: int, direction: int = 1) -> bool:
        if await self._resolve(predicate()):
            return True
        for _ in range(max(0, int(max_steps))):
            await self.scroll_step(page, direction=direction)
            if await self._resolve(predicate()):
                return True
        return False

    @staticmethod
    async def _resolve(value: bool | Awaitable[bool]) -> bool:
        if inspect.isawaitable(value):
            value = await value
        return bool(value)
