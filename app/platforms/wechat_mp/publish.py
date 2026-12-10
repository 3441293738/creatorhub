"""微信公众号图文/小绿书编辑、草稿投递与带回执的正式发表。"""
from __future__ import annotations

import asyncio
from contextlib import suppress
import inspect
import json
import re
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from app.browser.human_interaction import DEFAULT_HUMAN_ENGINE, human_wait
from app.browser.identity import Identity
from app.browser.manager import BrowserManager
from app.platforms.wechat_mp.login import MP_HOME_URL, wechat_mp_compose_url, wechat_mp_draft_url, wechat_mp_publish_list_url, wechat_mp_session_ready, wechat_mp_token

MAX_WECHAT_MP_TITLE_LEN = 20
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
DRAFT_SUCCESS_TEXTS = ("保存成功", "草稿保存成功", "已保存到草稿箱", "已存入草稿箱", "已保存")


def validate_wechat_mp_publish(media_type: str, files, title: str, desc: str = "") -> tuple[list[Path], str]:
    if str(media_type or "").lower() != "images":
        return [], "微信公众号当前仅支持图文/小绿书图片消息，不支持视频发布"
    if len(str(title or "").strip()) > MAX_WECHAT_MP_TITLE_LEN:
        return [], f"微信公众号标题最多 {MAX_WECHAT_MP_TITLE_LEN} 字"
    if not str(title or "").strip() and not str(desc or "").strip():
        return [], "微信公众号标题或正文不能为空"
    paths = []
    for raw in files or []:
        path = Path(raw)
        if not path.is_file() or path.stat().st_size <= 0:
            return [], f"配图不存在或为空: {raw}"
        if path.suffix.lower() not in IMAGE_EXTENSIONS:
            return [], f"微信公众号配图仅支持 JPG/PNG/WEBP: {path.name}"
        paths.append(path)
    if not paths:
        return [], "微信公众号图文/小绿书至少需要 1 张配图"
    return paths, ""


async def _notify(callback, value: str) -> None:
    if callback is None:
        return
    result = callback(value)
    if inspect.isawaitable(result):
        await result


async def _notify_submit(callback) -> None:
    if callback is None:
        return
    result = callback()
    if inspect.isawaitable(result):
        await result


async def _visible_editors(page, selectors: tuple[str, ...]):
    visible = []
    for selector in selectors:
        try:
            locator = page.locator(selector)
            count = await locator.count()
        except Exception:
            continue
        for index in range(count):
            candidate = locator.nth(index)
            try:
                if await candidate.is_visible():
                    visible.append(candidate)
            except Exception:
                continue
    return visible


async def _fill_editor(page, selectors: tuple[str, ...], value: str, *, last_match: bool = False) -> bool:
    candidates = await _visible_editors(page, selectors)
    if last_match:
        candidates.reverse()
    for locator in candidates:
        try:
            tag = await locator.evaluate("el => el.tagName.toLowerCase()")
            if tag in {"input", "textarea"}:
                await locator.fill(value)
            else:
                await DEFAULT_HUMAN_ENGINE.click_locator(locator, page=page, timeout=4000)
                await page.keyboard.press("Meta+A" if sys.platform == "darwin" else "Control+A")
                await page.keyboard.insert_text(value)
            return True
        except Exception:
            try:
                await _dismiss_editor_guide(page)
                await locator.evaluate("el => el.focus()")
                await page.keyboard.press("Meta+A" if sys.platform == "darwin" else "Control+A")
                await page.keyboard.insert_text(value)
                return True
            except Exception:
                continue
    return False


async def _dismiss_editor_guide(page) -> None:
    selectors = (
        'button:has-text("我知道了")',
        'button:has-text("知道了")',
        'button:has-text("跳过")',
        'button:has-text("完成")',
        'div[weui="true"][data-transfer="true"] button',
        'div[weui="true"][data-transfer="true"] [role="button"]',
        '.weui-desktop-popover__close',
        '.weui-desktop-dialog__close_btn',
    )
    for _ in range(5):
        try:
            await page.keyboard.press("Escape")
        except Exception:
            pass
        clicked = False
        for selector in selectors:
            try:
                button = page.locator(selector).first
                if await button.count() and await button.is_visible():
                    await DEFAULT_HUMAN_ENGINE.click_locator(button, page=page, timeout=2500)
                    clicked = True
                    break
            except Exception:
                continue
        if not clicked:
            break
    try:
        await page.evaluate("""() => {
          const overlays = document.querySelectorAll('div[weui="true"][data-transfer="true"]');
          for (const overlay of overlays) {
            const hasEditor = Boolean(overlay.querySelector('.ProseMirror'));
            const text = String(overlay.innerText || '');
            const hasConfirmation = /保存为草稿|保存草稿|确定|确认/.test(text);
            const hasDialog = overlay.matches('.weui-desktop-dialog,[role="dialog"]')
              || Boolean(overlay.querySelector('.weui-desktop-dialog,[role="dialog"]'));
            const guideImage = overlay.querySelector('img[src*="res.wx.qq.com/op_res/"], [src*="res.wx.qq.com/op_res/"]');
            const guideClass = /popover|guide|intro|driver|shepherd|joyride/i.test(String(overlay.className || ''));
            if ((guideImage || guideClass) && !hasEditor && !hasConfirmation && !hasDialog) {
              overlay.style.pointerEvents = 'none';
              overlay.style.display = 'none';
            }
          }
        }""")
    except Exception:
        pass


async def _autosave_text(page) -> str:
    try:
        node = page.locator('span#js_autosave, #js_autosave').first
        if not await node.count():
            return ""
        text = await node.inner_text()
        return re.sub(r"\s+", " ", str(text or "")).strip()
    except Exception:
        return ""


async def _draft_error_text(page) -> str:
    ignored = {"自动保存", "已保存", "保存成功", "正在保存", "保存中"}
    for selector in ('.page_tips.error', '.weui-desktop-dialog__wrp [role="dialog"]', '.weui-dialog__bd', '.page_msg'):
        try:
            locator = page.locator(selector).first
            if not await locator.count() or not await locator.is_visible():
                continue
            text = re.sub(r"\s+", " ", str(await locator.inner_text() or "")).strip()
            if text and text not in ignored:
                return text[:500]
        except Exception:
            continue
    return ""


async def _upload_wechat_mp_images(page, paths) -> bool:
    files = [str(path) for path in paths]
    if not files:
        return False
    try:
        add_button = page.locator('.image-selector__add').first
        if await add_button.count() and await add_button.is_visible():
            with suppress(Exception):
                await add_button.hover()
    except Exception:
        pass
    for selector in (
        '.js_upload_btn_container .webuploader-pick',
        '.weui-desktop-upload__btn__wrp.webuploader-pick',
        '.image-selector__add',
    ):
        try:
            trigger = page.locator(selector).first
            if not await trigger.count():
                continue
            async with page.expect_file_chooser(timeout=4500) as chooser_info:
                await DEFAULT_HUMAN_ENGINE.click_locator(trigger, page=page, timeout=4500)
            chooser = await chooser_info.value
            await chooser.set_files(files)
            return True
        except Exception:
            continue
    for selector in (
        '.js_upload_btn_container input[type="file"], input[type="file"][multiple]',
        'input[type="file"][accept*="image"], input[type="file"]',
    ):
        try:
            file_input = page.locator(selector).first
            if await file_input.count():
                await file_input.set_input_files(files)
                return True
        except Exception:
            continue
    return False


async def _wait_wechat_mp_thumbnails(page, expected_count: int) -> bool:
    if expected_count <= 0:
        return True
    for attempt in range(20):
        thumbnail_count = 0
        ready_count = 0
        try:
            thumbnails = page.locator('.image-selector__bottom-list-item')
            thumbnail_count = await thumbnails.count()
            for index in range(thumbnail_count):
                style = await thumbnails.nth(index).evaluate("el => el.style.backgroundImage || ''")
                if "mmbiz" in str(style or "").lower():
                    ready_count += 1
        except Exception:
            pass
        if ready_count >= expected_count:
            return True
        if attempt >= 2 and thumbnail_count == 0 and "createType=8" not in str(getattr(page, "url", "") or ""):
            if await _visible_editors(page, ('.ProseMirror', '.ProseMirror[contenteditable="true"]')):
                return False
        await human_wait(page, 1000)
    return False


async def _fill_wechat_mp_body_fallback(page, value: str) -> bool:
    try:
        editors = page.locator('.ProseMirror')
        count = await editors.count()
    except Exception:
        return False
    for index in range(count - 1, -1, -1):
        locator = editors.nth(index)
        try:
            if not await locator.is_visible():
                continue
        except Exception:
            continue
        placeholder = ""
        data_placeholder = ""
        with suppress(Exception):
            placeholder = str(await locator.get_attribute("placeholder") or "")
        with suppress(Exception):
            data_placeholder = str(await locator.get_attribute("data-placeholder") or "")
        if "标题" in placeholder or "标题" in data_placeholder:
            continue
        try:
            await DEFAULT_HUMAN_ENGINE.click_locator(locator, page=page, timeout=4000)
            await page.keyboard.press("Meta+A" if sys.platform == "darwin" else "Control+A")
            await page.keyboard.insert_text(value)
            return True
        except Exception:
            try:
                await _dismiss_editor_guide(page)
                await locator.evaluate("el => el.focus()")
                await page.keyboard.press("Meta+A" if sys.platform == "darwin" else "Control+A")
                await page.keyboard.insert_text(value)
                return True
            except Exception:
                continue
    return False


async def _publish_wechat_mp_now(page, token: str, on_submit=None) -> tuple[bool, str, str]:
    deadline = asyncio.get_running_loop().time() + 30
    publish_button = None
    while asyncio.get_running_loop().time() < deadline:
        for selector in ('button:has-text("发表")', '[role="button"]:has-text("发表")'):
            try:
                buttons = page.locator(selector)
                for index in range(await buttons.count()):
                    candidate = buttons.nth(index)
                    try:
                        in_dialog = await candidate.evaluate('el => Boolean(el.closest(".weui-desktop-dialog,[role=dialog]"))')
                        if in_dialog is True:
                            continue
                        if await candidate.is_visible() and await candidate.is_enabled():
                            publish_button = candidate
                    except Exception:
                        continue
            except Exception:
                continue
        if publish_button is not None:
            break
        await human_wait(page, 500)
    if publish_button is None:
        return False, "", "未找到「发表」按钮，未执行群发或其他写操作"

    mass_sent = {"value": False}

    async def on_mass_response(response):
        try:
            url = str(response.url or "").lower()
            markers = ("/cgi-bin/masssend", "/cgi-bin/freepublish", "action=mass_send", "sub=masssend")
            if not any(marker in url for marker in markers):
                return
            if any(marker in url for marker in ("action=check", "check_", "get_appmsg_copyright_stat")):
                return
            if str(getattr(response.request, "method", "") or "").upper() != "POST":
                return
            if not 200 <= int(response.status) < 300:
                return
            with suppress(Exception):
                payload = await response.json()
                base_resp = payload.get("base_resp") or {}
                if base_resp.get("ret", payload.get("ret")) in (0, "0"):
                    mass_sent["value"] = True
        except Exception:
            pass

    with suppress(Exception):
        page.on("response", on_mass_response)
    try:
        await _notify_submit(on_submit)
        await DEFAULT_HUMAN_ENGINE.click_locator(publish_button, page=page, timeout=5000)
        last_confirmation = ""
        for _ in range(90):
            for selector in ('h3:has-text("扫码验证")', '.weui-desktop-dialog:has-text("扫码验证")'):
                try:
                    dialog = page.locator(selector).first
                    if await dialog.count() and await dialog.is_visible():
                        return False, "", "write_uncertain:公众号弹出了微信扫码验证，请到公众号「安全中心 → 风险操作保护」关闭「群发消息」保护后再自动直发"
                except Exception:
                    continue

            confirmation = None
            confirmation_signature = ""
            try:
                dialog_text = ""
                dialogs = await _visible_editors(page, ('.weui-desktop-dialog', '[role="dialog"]'))
                if dialogs:
                    dialog_text = re.sub(r"\s+", " ", str(await dialogs[-1].inner_text() or "")).strip()
                buttons = page.locator('.weui-desktop-dialog button, [role="dialog"] button')
                for index in range(await buttons.count()):
                    candidate = buttons.nth(index)
                    try:
                        if not await candidate.is_visible() or not await candidate.is_enabled():
                            continue
                        text = re.sub(r"\s+", " ", str(await candidate.inner_text() or "")).strip()
                        if any(marker in text for marker in ("取消", "返回", "关闭")):
                            continue
                        if any(marker in text for marker in ("继续发表", "确认发表", "发表", "群发", "确定")):
                            confirmation = candidate
                            confirmation_signature = f"{dialog_text}|{text}"
                            break
                    except Exception:
                        continue
            except Exception:
                pass
            if confirmation is not None:
                if confirmation_signature != last_confirmation:
                    await DEFAULT_HUMAN_ENGINE.click_locator(confirmation, page=page, timeout=5000)
                    last_confirmation = confirmation_signature
                await human_wait(page, 500)
                continue
            last_confirmation = ""

            current = str(page.url or "")
            if mass_sent["value"] or "appmsgpublish" in current.lower():
                return True, wechat_mp_publish_list_url(wechat_mp_token(current) or token), ""
            for text in ("发表成功", "群发成功", "已发表", "发送成功"):
                try:
                    node = page.get_by_text(text, exact=False).first
                    if await node.count() and await node.is_visible():
                        return True, wechat_mp_publish_list_url(wechat_mp_token(current) or token), ""
                except Exception:
                    continue
            error_hint = await _draft_error_text(page)
            if error_hint:
                return False, "", f"write_uncertain:公众号发表未确认：{error_hint}。请到公众号发表记录核对，系统不会自动重试"
            await human_wait(page, 500)
        return False, "", "write_uncertain:已点击「发表」，但未捕获发表成功回执，请到公众号发表记录核对"
    finally:
        with suppress(Exception):
            page.remove_listener("response", on_mass_response)


async def publish_wechat_mp(
    mgr: BrowserManager,
    identity: Identity,
    storage_state_json: str,
    media_type: str,
    title: str,
    desc: str,
    media_paths,
    topics: str = "",
    headed: bool = True,
    save_as_draft: bool = True,
    on_submit=None,
    on_stage=None,
) -> tuple[bool, str, str]:
    paths, error = validate_wechat_mp_publish(media_type, media_paths, title, desc)
    if error:
        return False, "", error
    final_title = str(title or "").strip() or str(desc or "").strip().splitlines()[0][:MAX_WECHAT_MP_TITLE_LEN]
    body = str(desc or "").strip() or final_title
    ctx = await mgr.open_headed(identity)
    page = await ctx.new_page()
    api_saved = {"value": False}

    async def on_save_response(response):
        try:
            if "/cgi-bin/operate_appmsg" not in str(response.url or "").lower():
                return
            if str(getattr(response.request, "method", "") or "").upper() != "POST":
                return
            if not 200 <= int(response.status) < 300:
                return
            with suppress(Exception):
                payload = await response.json()
                base_resp = payload.get("base_resp") or {}
                ret = base_resp.get("ret", payload.get("ret"))
                appmsgid = payload.get("appMsgId") or payload.get("appmsgid")
                if ret in (0, "0") or str(appmsgid or "").strip():
                    api_saved["value"] = True
        except Exception:
            pass

    try:
        await _notify(on_stage, "正在打开微信公众号图文编辑器…")
        token = ""
        current_url = ""
        for _ in range(3):
            try:
                cookies = await ctx.cookies()
                current_url = str(page.url or "")
                token = wechat_mp_token(current_url) or token
                ready = wechat_mp_session_ready(current_url, cookies)
                if ready and "appmsg_edit" in current_url:
                    break
                next_url = wechat_mp_compose_url(token) if ready else MP_HOME_URL
                await page.goto(next_url, wait_until="domcontentloaded", timeout=45000)
                await human_wait(page, 1200)
            except Exception:
                break
        if not wechat_mp_session_ready(page.url, await ctx.cookies()):
            return False, "", "logged_out:微信公众号登录态已失效，请重新扫码登录"
        token = wechat_mp_token(page.url) or token
        await _dismiss_editor_guide(page)
        if not await _upload_wechat_mp_images(page, paths):
            return False, "", "未找到微信公众号配图上传控件"
        await _wait_wechat_mp_thumbnails(page, len(paths))
        await _dismiss_editor_guide(page)
        await _notify(on_stage, "正在填写标题与正文…")
        await _dismiss_editor_guide(page)
        title_ok = await _fill_editor(page, (
            '.ProseMirror[contenteditable="true"][placeholder*="标题"]',
            '.ProseMirror[contenteditable="true"][data-placeholder*="标题"]',
            'textarea#title[name="title"]', '.js_title', 'input[name="title"]', '#title', 'input[placeholder*="标题"]',
        ), final_title)
        if not title_ok:
            title_ok = await _fill_editor(page, ('.ProseMirror[contenteditable="true"]',), final_title)
        await _dismiss_editor_guide(page)
        body_candidates = await _visible_editors(page, ('.ProseMirror[contenteditable="true"]',))
        if body_candidates:
            try:
                await DEFAULT_HUMAN_ENGINE.click_locator(body_candidates[-1], page=page, timeout=2500)
            except Exception:
                pass
        body_ok = await _fill_editor(page, (
            '.ProseMirror[contenteditable="true"]:has-text("填写描述信息")',
            '.ProseMirror[contenteditable="true"][placeholder*="填写描述信息"]',
            '.ProseMirror[contenteditable="true"][data-placeholder*="填写描述信息"]',
            '.ProseMirror[contenteditable="true"]:has-text("从这里开始写正文")',
            '.ProseMirror[contenteditable="true"][data-placeholder*="从这里开始写正文"]',
            '.ProseMirror[contenteditable="true"][placeholder*="从这里开始写正文"]',
            'textarea[name="content"]', '#ueditor_0',
        ), body)
        if not body_ok:
            body_ok = await _fill_editor(page, ('.ProseMirror[contenteditable="true"]:not(.js_title):not(#title):not([placeholder*="标题"]):not([data-placeholder*="标题"])',), body, last_match=True)
        if not body_ok:
            body_ok = await _fill_wechat_mp_body_fallback(page, body)
        if not title_ok or not body_ok:
            action = "草稿保存" if save_as_draft else "发表"
            return False, "", f"微信公众号编辑器缺少标题或正文输入框，未执行{action}"
        if not save_as_draft:
            await _notify(on_stage, "正在发表微信公众号贴图…")
            return await _publish_wechat_mp_now(page, token, on_submit)
        await _notify(on_stage, "正在保存到微信公众号草稿箱…")
        deadline = asyncio.get_running_loop().time() + 30
        save_button = None
        while asyncio.get_running_loop().time() < deadline:
            for selector in ('button:has-text("保存为草稿")', 'button:has-text("保存草稿")', '[role="button"]:has-text("保存为草稿")'):
                candidate = page.locator(selector).first
                try:
                    if await candidate.count() and await candidate.is_visible() and await candidate.is_enabled():
                        save_button = candidate
                        break
                except Exception:
                    continue
            if save_button is not None:
                break
            await human_wait(page, 500)
        if save_button is None:
            return False, "", "未找到「保存为草稿」按钮，未执行群发或其他写操作"
        autosave_before = await _autosave_text(page)
        before_url = str(page.url or "")
        before_appmsgid = parse_qs(urlsplit(before_url).query).get("appmsgid", [""])[0]
        with suppress(Exception):
            page.on("response", on_save_response)
        await _notify_submit(on_submit)
        await DEFAULT_HUMAN_ENGINE.click_locator(save_button, page=page, timeout=5000)
        for _ in range(40):
            current = str(page.url or "").lower()
            if api_saved["value"] or "appmsg_list" in current or "action=list_card" in current:
                return True, wechat_mp_draft_url(wechat_mp_token(current) or token), ""
            current_appmsgid = parse_qs(urlsplit(str(page.url or "")).query).get("appmsgid", [""])[0]
            if not before_appmsgid and current_appmsgid:
                return True, wechat_mp_draft_url(wechat_mp_token(current) or token), ""
            for selector in ('#js_save_success', '.page_tips.success'):
                try:
                    node = page.locator(selector).first
                    if await node.count() and await node.is_visible():
                        text = str(await node.inner_text() or "")
                        if any(marker in text for marker in DRAFT_SUCCESS_TEXTS):
                            return True, wechat_mp_draft_url(token), ""
                except Exception:
                    continue
            autosave = await _autosave_text(page)
            if autosave != autosave_before and any(text in autosave for text in DRAFT_SUCCESS_TEXTS):
                return True, wechat_mp_draft_url(token), ""
            for text in DRAFT_SUCCESS_TEXTS:
                try:
                    node = page.get_by_text(text, exact=False).first
                    if await node.count() and await node.is_visible():
                        return True, wechat_mp_draft_url(token), ""
                except Exception:
                    continue
            error_hint = await _draft_error_text(page)
            if error_hint:
                return False, "", f"write_uncertain:公众号草稿保存未确认：{error_hint}。请检查封面/正文并到草稿箱核对，系统不会自动重试"
            await human_wait(page, 500)
        return False, "", "write_uncertain:已点击「保存为草稿」但未捕获成功回执，请到公众号草稿箱核对"
    finally:
        with suppress(Exception):
            page.remove_listener("response", on_save_response)
        try:
            await page.close()
        except Exception:
            pass
