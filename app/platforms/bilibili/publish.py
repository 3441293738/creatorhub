"""哔哩哔哩创作中心视频投稿 (`member.bilibili.com`) 与图文动态 (`t.bilibili.com`) 浏览器发布器。

核心流程与安全边界：
- 监测 `preupload` 校验响应，遇到人机安全验证立即提示人工处理，不强行绕过；
- 通过 `.bcc-upload input` 提交本地视频并轮询 `.file-item-content-status-text` 上传完成状态；
- 支持双比例封面裁剪确认、必填创作声明选择、自制/转载切换与标签回车录入；
- 拦截 `POST /x/vu/web/add/v3` 合并标准化 `formData` 字段（分区/标签/互动开关/可见性/定时/话题）；
- 在实际提交请求发出时调用 `notify_submit`，提交后任何异常统一标记 `write_uncertain:`。
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Mapping, Optional, Tuple
from urllib.parse import urlparse

from ...browser.human_interaction import (
    DEFAULT_HUMAN_ENGINE,
    human_click_first,
    human_fill_first,
    human_scroll,
    human_wait,
)
from ...browser.identity import Identity
from ...browser.manager import BrowserManager
from ...media_tools import cover_to_data_uri, prepared_cover_file, video_cover_and_meta
from .._submit import notify_stage as _notify_stage, notify_submit as _notify_submit
from .._upload_wait import (
    DEFAULT_UPLOAD_TIMEOUT_SECONDS,
    UploadProgressTracker,
    attach_upload_activity_monitor,
    format_media_size,
)
from .formatter import (
    CREATION_STATEMENT_OPTIONS,
    build_bili_form_from_task,
    format_bili_form,
)

VIDEO_UPLOAD_URL = (
    "https://member.bilibili.com/platform/upload/video/frame?page_from=creative_home_top_upload"
)
VIDEO_MANAGE_URL = "https://member.bilibili.com/platform/upload-manager/article"
VIDEO_DRAFT_URL = "https://member.bilibili.com/platform/upload-manager/draft"
DYNAMIC_PUBLISH_URL = "https://t.bilibili.com/"

_VIDEO_INPUT_SELECTORS = (
    ".bcc-upload input[type='file']",
    ".bcc-upload input",
    "input[type='file'][accept*='mp4']",
    "input[type='file'][accept*='video']",
    "input[type='file']",
)
_UPLOAD_STATUS_SELECTORS = (
    ".upload-queue .file-item .file-item-content-status-text",
    ".file-item-content-status-text",
    ".file-block-status-text",
    ".upload-status-intro",
)
_TITLE_SELECTORS = (
    ".video-title-content input",
    "input[placeholder*='标题']",
    "input[maxlength='80']",
)
_TAG_INPUT_SELECTORS = (
    ".tag-input-wrp input",
    "input[placeholder*='按回车键Enter创建标签']",
    "input[placeholder*='创建标签']",
    "input[placeholder*='标签']",
)
_DESC_SELECTORS = (
    ".archive-info-editor .ql-editor",
    ".ql-editor[contenteditable='true']",
    "textarea[placeholder*='简介']",
    "div[contenteditable='true'][placeholder*='简介']",
)
_SUBMIT_BUTTON_SELECTORS = (
    ".submit-container .submit-add",
    "span.submit-add",
    "button:has-text('立即投稿')",
    "div[role='button']:has-text('立即投稿')",
    "button:has-text('定时发布')",
)
_DRAFT_BUTTON_SELECTORS = (
    ".submit-container .submit-draft",
    "span.submit-draft",
    ".submit-container :text-is('存草稿')",
    "button:has-text('存草稿')",
    "div[role='button']:has-text('存草稿')",
    "span:has-text('存草稿')",
    "button:has-text('保存草稿')",
)
_DISMISS_GUIDE_SELECTORS = (
    "button:has-text('我知道了')",
    "button:has-text('知道了')",
    "button:has-text('跳过')",
    ".guide-close",
)
_SUCCESS_KEYWORDS = ("稿件投递成功", "投稿成功", "已提交审核", "修改稿件")
_DRAFT_SUCCESS_KEYWORDS = ("草稿保存成功", "已存入草稿箱", "已保存至草稿箱", "保存草稿成功", "保存成功")
_VERIFY_KEYWORDS = ("安全验证", "请完成验证", "拖动滑块", "极验", "验证码", "身份验证")
_UPLOAD_ERROR_KEYWORDS = ("上传失败", "转码失败", "文件损坏", "格式不支持", "超出大小限制")
_FORM_ERROR_KEYWORDS = (
    "请先上传封面",
    "请上传封面",
    "请选择创作声明",
    "请选择符合您视频内容的创作声明",
    "请选择分区",
    "请添加标签",
    "请填写标签",
    "请输入标题",
    "标题不能为空",
    "请填写转载来源",
)
_DEBUG_DIR = Path("./data/debug")


_pub_log = logging.getLogger("creatorhub.publish.bilibili")


def _log(msg: str) -> None:
    if any(k in msg for k in ("失败", "超时", "异常", "验证", "拦截")):
        _pub_log.warning("%s", msg)
    else:
        _pub_log.info("%s", msg)


async def _dump(page, tag: str) -> str:
    try:
        _DEBUG_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        base = _DEBUG_DIR / f"bili_publish_{tag}_{stamp}"
        png = str(base.with_suffix(".png"))
        try:
            await page.screenshot(path=png, full_page=True)
        except Exception:
            png = ""
        try:
            txt = await page.locator("body").inner_text()
        except Exception:
            txt = ""
        base.with_suffix(".txt").write_text(
            f"url: {page.url}\n\n{txt[:6000]}", encoding="utf-8"
        )
        return png
    except Exception as exc:
        _log(f"保存诊断快照失败: {exc!r}")
        return ""


async def _visible_text(page, keywords) -> str:
    for kw in keywords:
        try:
            loc = page.get_by_text(kw, exact=False)
            for idx in range(await loc.count()):
                if await loc.nth(idx).is_visible():
                    return kw
        except Exception:
            continue
    return ""


async def _dismiss_guides(page) -> None:
    for _ in range(3):
        clicked = await human_click_first(page, _DISMISS_GUIDE_SELECTORS, timeout=1500)
        if not clicked:
            break
        await human_wait(page, 220)


async def _fill_first_visible(page, selectors, text: str, timeout: int = 3500) -> bool:
    matched = await human_fill_first(
        page, selectors, text, clear=True, timeout=timeout
    )
    return bool(matched)


async def _ensure_dom_tags(page, tag_csv: str) -> None:
    """在页面标签输入框录入至少前几个标签，通过 B 站前端表单非空校验。"""
    tags = [t.strip() for t in (tag_csv or "").split(",") if t.strip()][:10]
    if not tags:
        return
    for sel in _TAG_INPUT_SELECTORS:
        try:
            loc = page.locator(sel)
            for idx in range(await loc.count()):
                inp = loc.nth(idx)
                if not await inp.is_visible():
                    continue
                for tag in tags[:5]:
                    await DEFAULT_HUMAN_ENGINE.type_text(
                        inp, tag[:20], page=page, clear=False, timeout=2500
                    )
                    await human_wait(page, 90)
                    await page.keyboard.press("Enter")
                    await human_wait(page, 220)
                return
        except Exception:
            continue


async def _page_has_cover(page, cover_state: Mapping[str, str], *, ignore_state_url: bool = False) -> bool:
    """检查主表单封面槽位是否已渲染有效封面（排除推荐帧列表与封面弹窗内预览图）。"""
    if not ignore_state_url and (cover_state.get("custom_url") or cover_state.get("url")):
        return True
    try:
        return bool(
            await page.evaluate(
                """() => {
                    const isVis = (el) => {
                        if (!el) return false;
                        const st = window.getComputedStyle(el);
                        if (!st || st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0') return false;
                        const r = el.getBoundingClientRect();
                        return r.width > 4 && r.height > 4;
                    };
                    const empty = document.querySelector('.cover-main .cover-empty, .cover-empty');
                    if (isVis(empty)) return false;
                    const selectors = [
                        '.cover-main-img img',
                        '.cover-main .cover-img',
                        '.cover-main img',
                        '.cover-preview img',
                        '.bcc-upload-cover img',
                    ];
                    for (const sel of selectors) {
                        for (const el of document.querySelectorAll(sel)) {
                            if (!isVis(el)) continue;
                            if (el.closest('.cover-recommend-list, .bcc-dialog, .cover-editor, .cover-select, .videoup-confirm-modal')) {
                                continue;
                            }
                            const src = el.currentSrc || el.getAttribute('src') || '';
                            const bg = (window.getComputedStyle(el).backgroundImage || '');
                            if (
                                src.includes('hdslb.com') || src.includes('biliimg.com') || src.startsWith('data:image') || src.startsWith('blob:') ||
                                bg.includes('hdslb.com') || bg.includes('biliimg.com') || bg.includes('data:image')
                            ) {
                                return true;
                            }
                        }
                    }
                    return false;
                }"""
            )
        )
    except Exception:
        return False


async def _find_cover_file_input(page):
    """定位非视频类的图片封面 `<input type="file">`（优先新版 `div.bcc-upload-wrapper` 与弹窗内控件）。"""
    for sel in (
        "div.bcc-upload-wrapper > input[type='file']",
        "div.bcc-upload-wrapper input[type='file']",
        ".cover-select input[type='file']",
        ".cover-editor .cover-editor-panel-select input[type='file']",
        ".cover-editor input[type='file']",
        ".bcc-dialog input[type='file']",
        ".cover-main input[type='file']",
        ".cover-upload input[type='file']",
        "input[type='file'][accept*='image']",
        "input[type='file'][accept*='png']",
        "input[type='file'][accept*='jpg']",
        "input[type='file'][accept*='jpeg']",
    ):
        try:
            loc = page.locator(sel)
            cnt = min(await loc.count(), 8)
            for idx in range(cnt - 1, -1, -1):
                cand = loc.nth(idx)
                accept = str(await cand.get_attribute("accept") or "").lower()
                if "mp4" in accept or "flv" in accept or "video" in accept:
                    continue
                return cand
        except Exception:
            continue
    return None


async def _upload_cover_via_api_and_bind_vue(
    page,
    cover_file: str,
    *,
    force_overwrite: bool = True,
) -> str:
    """回退方案：同源直传 `/x/vu/web/cover/up`（使用真实 MIME 并自动转码 WEBP/超限图）并同步 Vue 封面状态。"""
    try:
        data_uri = await asyncio.to_thread(cover_to_data_uri, cover_file, max_bytes=4_800_000)
    except Exception as exc:
        _log(f"编码封面图片为 DataURI 失败: {exc!r}")
        return ""
    try:
        res = await page.evaluate(
            """async ({ dataUri, forceOverwrite }) => {
                const m = document.cookie.match(/(?:^|;\\s*)bili_jct=([^;]+)/);
                const csrf = m ? decodeURIComponent(m[1]) : '';
                if (!csrf) return { url: '', err: 'no_csrf' };
                const body = 'cover=' + encodeURIComponent(dataUri);
                const resp = await fetch(
                    'https://member.bilibili.com/x/vu/web/cover/up?t=' + Date.now() + '&csrf=' + encodeURIComponent(csrf),
                    {
                        method: 'POST',
                        credentials: 'include',
                        headers: { 'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8' },
                        body
                    }
                );
                const json = await resp.json();
                const url = (json && json.code === 0 && json.data && json.data.url) ? String(json.data.url) : '';
                if (!url) return { url: '', err: (json && json.message) || 'cover_up_failed' };

                // 尝试同步写入 Vue 2 / Vue 3 / Store 组件实例中的 cover 字段，消除前端“请先上传封面”拦截
                const visited = new Set();
                const patchObj = (obj, depth = 0) => {
                    if (!obj || typeof obj !== 'object' || depth > 6 || visited.has(obj)) return;
                    visited.add(obj);
                    try {
                        if ('cover' in obj && ('title' in obj || 'tid' in obj || 'videos' in obj || 'copyright' in obj || 'cover43' in obj)) {
                            if (forceOverwrite || !obj.cover) obj.cover = url;
                            if ('cover43' in obj && (forceOverwrite || !obj.cover43)) obj.cover43 = url;
                        }
                        for (const k of ['archive', 'form', 'formData', 'videoInfo', 'submitData', 'modelValue', 'state', 'data']) {
                            if (obj[k] && typeof obj[k] === 'object') patchObj(obj[k], depth + 1);
                        }
                    } catch (_) {}
                };
                for (const el of document.querySelectorAll('*')) {
                    if (el.__vue__) {
                        patchObj(el.__vue__.$data || el.__vue__);
                        if (el.__vue__.$store && el.__vue__.$store.state) {
                            patchObj(el.__vue__.$store.state);
                        }
                    }
                    if (el.__vueParentComponent) {
                        const c = el.__vueParentComponent;
                        patchObj(c.setupState);
                        patchObj(c.data);
                        patchObj(c.ctx);
                    }
                }
                return { url, err: '' };
            }""",
            {"dataUri": data_uri, "forceOverwrite": bool(force_overwrite)},
        )
        if isinstance(res, Mapping) and res.get("url"):
            return str(res["url"])
        if isinstance(res, Mapping) and res.get("err"):
            _log(f"API 直传封面返回失败: {res['err']}")
    except Exception as exc:
        _log(f"API 直传封面回退异常: {exc!r}")
    return ""


async def _bili_cover_modal_state(page) -> Dict[str, Any]:
    """检测 B 站新版/旧版封面裁剪、选择与同步弹窗的真实可见状态与可用按钮文案。"""
    try:
        res = await page.evaluate(
            """() => {
                const isVis = (el) => {
                    if (!el) return false;
                    const st = window.getComputedStyle(el);
                    if (!st || st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0') return false;
                    const r = el.getBoundingClientRect();
                    return r.width > 8 && r.height > 8;
                };
                const syncModal = document.querySelector('.videoup-confirm-modal');
                const editorModal = document.querySelector('.cover-editor, .cover-editor-button');
                const selectModal = document.querySelector('.cover-select, .cover-select-header-tab, .cover-select-footer-pick');
                let dialogVis = false;
                for (const dlg of document.querySelectorAll('.bcc-dialog, .bcc-dialog__wrap')) {
                    if (!isVis(dlg)) continue;
                    const txt = (dlg.innerText || '');
                    if (txt.includes('封面') || dlg.querySelector('.cover-select, .cover-editor, .bcc-upload-wrapper, canvas')) {
                        dialogVis = true;
                        break;
                    }
                }
                const syncVis = isVis(syncModal);
                const editorVis = isVis(editorModal) || isVis(selectModal) || dialogVis;
                const modalRoots = Array.from(document.querySelectorAll(
                    '.videoup-confirm-modal, .cover-editor, .cover-editor-button, .cover-select, .cover-select-footer-pick, .bcc-dialog'
                )).filter(isVis);
                const visTexts = [];
                const targetSet = new Set(['确认同步', '不同步，手动编辑', '完成', '确定', '确认']);
                for (const root of modalRoots) {
                    for (const el of root.querySelectorAll('button, div.submit, div.button, span')) {
                        if (!isVis(el)) continue;
                        const t = (el.innerText || '').trim();
                        if (targetSet.has(t) && !visTexts.includes(t)) {
                            visTexts.push(t);
                        }
                    }
                }
                return { syncVis, editorVis, visTexts };
            }"""
        )
        if isinstance(res, dict):
            return res
    except Exception:
        pass
    return {"syncVis": False, "editorVis": False, "visTexts": []}


async def _close_residual_cover_modals(page) -> None:
    """兜底关闭未退出的封面裁剪/选择/同步弹窗，防止遮挡后续标题与声明输入。"""
    for _ in range(3):
        try:
            st = await _bili_cover_modal_state(page)
            if not st.get("syncVis") and not st.get("editorVis"):
                return
            cancel_loc = page.locator(
                ".cover-editor-button :text-is('取消'), .videoup-confirm-modal :text-is('取消'), "
                ".cover-select :text-is('取消'), .bcc-dialog :text-is('取消'), .bcc-dialog__close"
            )
            for idx in range(await cancel_loc.count()):
                btn = cancel_loc.nth(idx)
                if await btn.is_visible():
                    await DEFAULT_HUMAN_ENGINE.click_locator(btn, page=page, timeout=1500)
                    await human_wait(page, 300)
                    break
            else:
                await page.keyboard.press("Escape")
                await human_wait(page, 300)
        except Exception:
            return


async def _apply_custom_cover(
    page,
    cover_file: str,
    cover_state: Dict[str, str],
    *,
    is_custom: bool = True,
) -> bool:
    """上传封面并完成 B 站新版/旧版单双比例确认流程，DOM 失败时再走同源 API 直传兜底。"""
    if not cover_file or not Path(cover_file).exists():
        return False

    try:
        cover_cm = prepared_cover_file(cover_file, max_bytes=4_800_000)
        upload_path, _dims = cover_cm.__enter__()
    except FileNotFoundError:
        return False

    seq_before = int(cover_state.get("up_seq") or "0")
    fc_handled = {"count": 0, "error": ""}
    fc_tasks: List[asyncio.Task] = []

    async def _handle_fc(fc) -> None:
        try:
            await fc.set_files(upload_path)
            fc_handled["count"] += 1
        except Exception as exc:
            fc_handled["error"] = repr(exc)

    def _on_unexpected_fc(fc) -> None:
        fc_tasks.append(asyncio.ensure_future(_handle_fc(fc)))

    async def _flush_fc() -> None:
        if not fc_tasks:
            return
        pending = list(fc_tasks)
        fc_tasks.clear()
        await asyncio.gather(*pending, return_exceptions=True)

    page.on("filechooser", _on_unexpected_fc)
    try:
        try:
            scroll_y = int(await page.evaluate("() => window.scrollY || 0") or 0)
            if scroll_y > 80:
                await human_scroll(page, distance=min(scroll_y, 700), direction=-1, settle=False)
        except Exception:
            pass
        await human_wait(page, 250)

        # 1) 打开封面设置弹窗（兼容「+ 添加封面」空槽位、已有封面图 div.cover-main-img > div.img 及「更换/更改封面」）
        modal_opened = False
        for _round in range(2):
            for trigger_sel in (
                ".cover-main .cover-empty",
                "div.cover-main-img > div.img",
                ".cover-main .cover-img",
                "div.cover-main :text-is('添加封面')",
                "div.cover-main :text-is('更改封面')",
                "div.cover-main :text-is('更换封面')",
                "div.cover-main :text-is('封面设置')",
                ".cover-slot",
                ".bcc-upload-cover",
                ":text-is('添加封面')",
                ":text-is('更改封面')",
                ":text-is('更换封面')",
                ":text-is('封面设置')",
            ):
                try:
                    loc = page.locator(trigger_sel)
                    cnt = min(await loc.count(), 4)
                    for idx in range(cnt):
                        cand = loc.nth(idx)
                        if not await cand.is_visible():
                            continue
                        await DEFAULT_HUMAN_ENGINE.click_locator(cand, page=page, timeout=2500)
                        await human_wait(page, 850)
                        await _flush_fc()
                        st = await _bili_cover_modal_state(page)
                        if st.get("editorVis") or st.get("syncVis") or fc_handled["count"] > 0:
                            modal_opened = True
                            break
                    if modal_opened:
                        break
                except Exception:
                    continue
            if modal_opened:
                break
            await human_wait(page, 600)

        uploaded_to_cropper = fc_handled["count"] > 0 and not fc_handled["error"]

        # 2) 先切换到弹窗顶部的「上传封面」Tab（新版在 div.cover-select-header-tab 第 2 项），再注入文件
        if modal_opened and not uploaded_to_cropper:
            tab_clicked = False
            for tab_sel in (
                "div.cover-select-header-tab :text-is('上传封面')",
                ".cover-editor :text-is('上传封面')",
                ".bcc-dialog :text-is('上传封面')",
                ":text-is('上传封面')",
                ":text-is('本地上传')",
            ):
                try:
                    tloc = page.locator(tab_sel)
                    for idx in range(min(await tloc.count(), 4)):
                        cand = tloc.nth(idx)
                        if await cand.is_visible():
                            await DEFAULT_HUMAN_ENGINE.click_locator(cand, page=page, timeout=2500)
                            tab_clicked = True
                            await human_wait(page, 700)
                            await _flush_fc()
                            break
                    if tab_clicked:
                        break
                except Exception:
                    continue
            if not tab_clicked:
                try:
                    second_tab = page.locator("div.cover-select-header-tab > *").nth(1)
                    if await second_tab.count() and await second_tab.is_visible():
                        await DEFAULT_HUMAN_ENGINE.click_locator(second_tab, page=page, timeout=2500)
                        await human_wait(page, 700)
                        await _flush_fc()
                except Exception:
                    pass
            uploaded_to_cropper = fc_handled["count"] > 0 and not fc_handled["error"]

        # 3) 优先直接给 div.bcc-upload-wrapper > input[type="file"] 注入已转码的 PNG/JPG 封面图
        if not uploaded_to_cropper:
            for _ in range(5):
                file_inp = await _find_cover_file_input(page)
                if file_inp is not None:
                    await file_inp.set_input_files(upload_path, timeout=10000)
                    uploaded_to_cropper = True
                    break
                await human_wait(page, 300)

        # 4) 回退：点击弹窗内上传区域触发 FileChooser
        if not uploaded_to_cropper:
            for up_sel in (
                "div.bcc-upload-wrapper",
                ".cover-editor-panel-select-item",
                ".bcc-dialog :text-is('上传图片')",
                ".bcc-dialog :text-is('点击上传')",
                ":text-is('上传封面')",
                ":text-is('本地上传')",
            ):
                try:
                    uloc = page.locator(up_sel)
                    target_btn = None
                    for idx in range(min(await uloc.count(), 4)):
                        cand = uloc.nth(idx)
                        if await cand.is_visible():
                            target_btn = cand
                            break
                    if target_btn is None:
                        continue
                    prev_count = fc_handled["count"]
                    await DEFAULT_HUMAN_ENGINE.click_locator(target_btn, page=page, timeout=2500)
                    for _ in range(10):
                        await _flush_fc()
                        if fc_handled["count"] > prev_count:
                            uploaded_to_cropper = not fc_handled["error"]
                            break
                        await human_wait(page, 180)
                    if uploaded_to_cropper:
                        break
                except Exception:
                    continue

        if uploaded_to_cropper:
            await human_wait(page, 1600)
            clicked_confirm = False
            # 依次推进「完成 -> 确认同步 -> 完成 / 确定」，直到所有封面弹窗真正关闭且捕获新上传回包
            for _ in range(24):
                state = await _bili_cover_modal_state(page)
                got_new_upload = int(cover_state.get("up_seq") or "0") > seq_before
                if not state.get("syncVis") and not state.get("editorVis"):
                    if got_new_upload or (clicked_confirm and await _page_has_cover(page, cover_state, ignore_state_url=True)):
                        if is_custom and cover_state.get("url"):
                            cover_state["custom_url"] = cover_state["url"]
                            cover_state["api_fallback"] = ""
                        return True
                    if clicked_confirm:
                        await human_wait(page, 500)
                        continue
                    break

                vis_texts = state.get("visTexts") or []
                clicked_step = False
                if "确认同步" in vis_texts:
                    sync_btn = page.locator(".videoup-confirm-modal :text-is('确认同步'), button:has-text('确认同步')")
                    for idx in range(min(await sync_btn.count(), 4)):
                        if await sync_btn.nth(idx).is_visible():
                            await DEFAULT_HUMAN_ENGINE.click_locator(sync_btn.nth(idx), page=page, timeout=2500)
                            clicked_confirm = True
                            clicked_step = True
                            break
                elif "完成" in vis_texts:
                    done_loc = page.locator(
                        "div.cover-select-footer-pick button:has-text('完成'), "
                        ".cover-editor-button .submit, div.submit:has-text('完成'), "
                        ".bcc-dialog button:has-text('完成'), button:has-text('完成')"
                    )
                    for idx in range(min(await done_loc.count(), 6) - 1, -1, -1):
                        cand = done_loc.nth(idx)
                        if await cand.is_visible():
                            cls = str(await cand.get_attribute("class") or "").lower()
                            if "disabled" in cls:
                                continue
                            await DEFAULT_HUMAN_ENGINE.click_locator(cand, page=page, timeout=2500)
                            clicked_confirm = True
                            clicked_step = True
                            break
                elif "确定" in vis_texts or "确认" in vis_texts:
                    ok_loc = page.locator(
                        "div.cover-select-footer-pick button:has-text('确定'), "
                        ".bcc-dialog button:has-text('确定'), .bcc-dialog button:has-text('确认'), "
                        ".cover-editor button:has-text('确定')"
                    )
                    for idx in range(min(await ok_loc.count(), 6) - 1, -1, -1):
                        cand = ok_loc.nth(idx)
                        if await cand.is_visible():
                            cls = str(await cand.get_attribute("class") or "").lower()
                            if "disabled" in cls:
                                continue
                            await DEFAULT_HUMAN_ENGINE.click_locator(cand, page=page, timeout=2500)
                            clicked_confirm = True
                            clicked_step = True
                            break
                await human_wait(page, 900 if clicked_step else 650)

            got_new_upload = int(cover_state.get("up_seq") or "0") > seq_before
            st_end = await _bili_cover_modal_state(page)
            if not st_end.get("syncVis") and not st_end.get("editorVis") and (
                got_new_upload or (clicked_confirm and await _page_has_cover(page, cover_state, ignore_state_url=True))
            ):
                if is_custom and cover_state.get("url"):
                    cover_state["custom_url"] = cover_state["url"]
                    cover_state["api_fallback"] = ""
                return True
    except Exception as exc:
        _log(f"DOM 上传封面未完全命中，尝试同源 API 兜底: {exc!r}")
    finally:
        try:
            await _flush_fc()
        except Exception:
            pass
        try:
            page.remove_listener("filechooser", _on_unexpected_fc)
        except Exception:
            pass
        await _close_residual_cover_modals(page)
        try:
            cover_cm.__exit__(None, None, None)
        except Exception:
            pass

    try:
        api_url = await _upload_cover_via_api_and_bind_vue(
            page, cover_file, force_overwrite=is_custom
        )
        if api_url:
            cover_state["url"] = api_url
            if is_custom:
                cover_state["custom_url"] = api_url
                cover_state["api_fallback"] = "1"
            _log(f"已通过同源 API 上传封面: {api_url}")
            return True
    except Exception as exc:
        _log(f"读取封面文件回退上传失败: {exc!r}")
    return False


async def _ensure_bili_cover(
    page,
    *,
    video_file: str,
    cover_candidate: str,
    cover_state: Dict[str, str],
    on_stage=None,
) -> bool:
    """确保视频稿件具备有效封面（支持自定义封面、内置 FFmpeg 自动抽帧封面及页面推荐封面兜底）。"""
    if cover_candidate and Path(cover_candidate).exists():
        await _notify_stage(on_stage, "正在上传自定义视频封面…")
        applied = await _apply_custom_cover(page, cover_candidate, cover_state, is_custom=True)
        if applied:
            cover_state["custom"] = "1"
            return True
        return False

    for _ in range(4):
        if await _page_has_cover(page, cover_state):
            return True
        await human_wait(page, 500)

    await _notify_stage(on_stage, "正在从视频自动提取封面并上传…")
    jpeg_bytes = b""
    try:
        jpeg_bytes, _meta = await asyncio.to_thread(video_cover_and_meta, video_file)
    except Exception as exc:
        _log(f"FFmpeg 自动提取视频首帧封面失败: {exc!r}")

    if jpeg_bytes:
        with tempfile.TemporaryDirectory(prefix="bili-cover-") as tmp_dir:
            auto_cover = Path(tmp_dir) / "cover.jpg"
            auto_cover.write_bytes(jpeg_bytes)
            if await _apply_custom_cover(page, str(auto_cover), cover_state, is_custom=False):
                return True

    # 兜底：若页面已生成系统推荐封面缩略图，直接点选第一张非 AI 推荐帧
    try:
        rec_cards = page.locator(".cover-recommend-list .img-item-cover")
        for idx in range(await rec_cards.count()):
            card = rec_cards.nth(idx)
            if await card.is_visible():
                await DEFAULT_HUMAN_ENGINE.click_locator(card, page=page, timeout=2000)
                await human_wait(page, 800)
                if await _page_has_cover(page, cover_state):
                    return True
    except Exception:
        pass
    return False


def _resolve_creation_statement_id(opts: Mapping[str, Any], copyright_type: int) -> int:
    """将表单 `creation_statement_id` / 旧版 `declaration_index` 归一化为 B 站创作声明枚举值。"""
    if int(copyright_type or 1) == 2:
        return -2
    valid_values = {-1, 1, 2, 3, 4, -2}
    raw_csid = opts.get("creation_statement_id")
    if raw_csid is not None and str(raw_csid).strip() != "":
        try:
            csid = int(raw_csid)
            if csid in valid_values:
                return csid
        except (TypeError, ValueError):
            pass
    raw_decl = opts.get("declaration_index", opts.get("statement"))
    if raw_decl is not None and str(raw_decl).strip() != "":
        try:
            dval = int(raw_decl)
            if dval in {-1, -2}:
                return dval
            legacy_map = {0: -1, 1: 2, 2: 4, 3: 1, 4: 4, 5: 4}
            return legacy_map.get(dval, -1)
        except (TypeError, ValueError):
            pass
    return -1


async def _apply_creation_statement(page, statement_id: int) -> None:
    """选择 B 站必填项「* 创作声明」（默认 `-1` 即「内容无需标注」）。"""
    sid = int(statement_id if statement_id is not None else -1)
    if sid == 0:
        sid = -1
    label = next(
        (str(it.get("label") or "") for it in CREATION_STATEMENT_OPTIONS if it.get("value") == sid),
        "内容无需标注",
    )
    try:
        wrap = page.locator(".creation-statement-container .bcc-select-input-wrap").first
        if not await wrap.count() or not await wrap.is_visible():
            return
        await DEFAULT_HUMAN_ENGINE.click_locator(wrap, page=page, timeout=2500)
        await human_wait(page, 350)
        opts = page.locator(
            ".creation-statement-container .bcc-select-option-list .bcc-option, "
            ".bcc-select-option-list .bcc-option, .bcc-option"
        )
        for idx in range(await opts.count()):
            opt = opts.nth(idx)
            if not await opt.is_visible():
                continue
            txt = ((await opt.inner_text()) or "").strip()
            if label in txt:
                await DEFAULT_HUMAN_ENGINE.click_locator(opt, page=page, timeout=2500)
                await human_wait(page, 250)
                return
    except Exception as exc:
        _log(f"设置创作声明未命中(不阻断发布): {exc!r}")


def _merge_add_v3_payload(
    raw_post_data: Optional[str],
    form_data: Mapping[str, Any],
    *,
    explicit_tid: bool,
    cover_url: str = "",
    force_cover: bool = False,
) -> Optional[str]:
    """将标准化 `formData` 合并进页面发往 `/x/vu/web/add/v3` 或草稿接口的 JSON 请求体。"""
    if not raw_post_data:
        return None
    try:
        payload = json.loads(raw_post_data)
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None

    merged = dict(payload)
    merged["title"] = form_data["title"]
    if isinstance(merged.get("videos"), list) and len(merged["videos"]) == 1 and isinstance(merged["videos"][0], dict):
        merged["videos"] = [{**merged["videos"][0], "title": form_data["title"]}]
    merged["desc"] = form_data["desc"]
    merged["desc_format_id"] = 9999
    if cover_url and (force_cover or not str(merged.get("cover") or "").strip()):
        merged["cover"] = cover_url
        if force_cover and "cover43" in merged:
            merged["cover43"] = cover_url
    if form_data.get("tag"):
        merged["tag"] = form_data["tag"]

    section_id = int(form_data.get("human_type2") or form_data.get("tid") or 0)
    if explicit_tid and section_id > 0:
        if section_id >= 1000 or "human_type2" in merged:
            merged["human_type2"] = section_id
        if section_id < 1000:
            merged["tid"] = section_id
        elif not int(merged.get("tid") or 0):
            merged["tid"] = 21
    elif not int(merged.get("tid") or 0):
        merged["tid"] = section_id if (0 < section_id < 1000) else 21

    if int(form_data["copyright"]) == 2:
        merged["copyright"] = 2
        merged["source"] = str(form_data.get("source") or "")
        merged.pop("no_reprint", None)
    else:
        # B 站新版前端搭配 creation_statement 时发送 copyright=3，切勿覆盖回 1
        if int(payload.get("copyright") or 0) != 3:
            merged["copyright"] = int(form_data["copyright"])
        merged["no_reprint"] = int(form_data.get("no_reprint", 1))
        merged.pop("source", None)

    for key in (
        "recreate",
        "up_close_reply",
        "up_close_danmu",
        "up_selection_reply",
        "is_only_self",
        "dolby",
        "lossless_music",
    ):
        if key in form_data:
            merged[key] = form_data[key]

    if form_data.get("dynamic"):
        merged["dynamic"] = form_data["dynamic"]
    if form_data.get("topic_id"):
        merged["topic_id"] = form_data["topic_id"]
        if form_data.get("topic_detail"):
            merged["topic_detail"] = form_data["topic_detail"]
        if form_data.get("mission_id"):
            merged["mission_id"] = form_data["mission_id"]

    now_sec = int(time.time())
    dtime = int(form_data.get("dtime") or 0)
    if dtime > now_sec + 7500:
        merged["dtime"] = dtime
    else:
        merged.pop("dtime", None)

    return json.dumps(merged, ensure_ascii=False, separators=(",", ":"))


async def _wait_bili_video_uploaded(
    page,
    *,
    timeout_ms: int,
    preupload_state: Dict[str, str],
    on_stage=None,
    net_monitor=None,
    size_label: str = "",
) -> str:
    """轮询 `.file-item-content-status-text` 直到视频分片上传完成（进度推进自动续期）。"""
    tracker = UploadProgressTracker(max(30.0, timeout_ms / 1000.0))
    last_status = ""
    saw_progress = False
    while True:
        if preupload_state.get("error"):
            return preupload_state["error"]
        err_kw = await _visible_text(page, _UPLOAD_ERROR_KEYWORDS)
        if err_kw:
            return f"B 站视频上传失败: {err_kw}"

        status_text = ""
        for sel in _UPLOAD_STATUS_SELECTORS:
            try:
                loc = page.locator(sel).first
                if await loc.count() and await loc.is_visible():
                    status_text = ((await loc.inner_text()) or "").strip()
                    if status_text:
                        break
            except Exception:
                continue

        if status_text:
            saw_progress = True
            tracker.note_activity(f"uploading:{status_text}", phase="uploading", label=status_text)
            if status_text != last_status:
                last_status = status_text
                await _notify_stage(on_stage, f"正在上传 B 站视频（{status_text}）…")
            if any(done_kw in status_text for done_kw in ("上传完成", "Complete")):
                if "上传中" not in status_text and "暂停" not in status_text:
                    return ""
            if "失败" in status_text or "错误" in status_text:
                return f"B 站视频上传异常: {status_text}"
        elif saw_progress:
            # 上传状态条收起且标题编辑框已就绪
            for tsel in _TITLE_SELECTORS:
                try:
                    if await page.locator(tsel).count():
                        return ""
                except Exception:
                    continue

        if net_monitor is not None and net_monitor.consume_new():
            tracker.note_pulse(phase="uploading")

        reason = tracker.timeout_reason()
        if reason:
            size_part = f"文件 {size_label}，" if size_label else ""
            prog_part = f"最后进度：{tracker.last_label}，" if tracker.last_label else ""
            hint = (
                "可在「系统设置 → 专家参数」调大「发布上传等待上限（秒）」后重试"
                if reason == "hard_cap"
                else "长时间无上传进展，请检查网络或视频大小后重试"
            )
            return f"B 站视频上传超时（{size_part}{prog_part}已等待 {int(round(tracker.elapsed()))} 秒）；{hint}"

        await human_wait(page, 1200)


async def _find_submit_button(page, *, save_as_draft: bool = False):
    selectors = _DRAFT_BUTTON_SELECTORS if save_as_draft else _SUBMIT_BUTTON_SELECTORS
    for sel in selectors:
        try:
            loc = page.locator(sel)
            for idx in range(await loc.count()):
                cand = loc.nth(idx)
                if not await cand.is_visible():
                    continue
                txt = ((await cand.inner_text()) or "").strip()
                if save_as_draft and ("投稿" in txt or "发布" in txt):
                    continue
                if not save_as_draft and "草稿" in txt:
                    continue
                cls = str(await cand.get_attribute("class") or "").lower()
                aria_dis = await cand.get_attribute("aria-disabled")
                if "disabled" in cls or aria_dis == "true":
                    continue
                return cand
        except Exception:
            continue
    return None


async def _publish_bilibili_dynamic_images(
    mgr: BrowserManager,
    identity: Identity,
    *,
    title: str,
    desc: str,
    files: List[str],
    topics: str,
    timeout_seconds: int,
    on_submit=None,
    on_stage=None,
) -> Tuple[bool, str, str]:
    """在 `t.bilibili.com` 发布 B 站图文动态。"""
    tags = [t.strip().lstrip("#").rstrip("#") for t in (topics or "").split(",") if t.strip()]
    tag_line = " ".join(f"#{t}#" for t in tags[:8])
    body_parts = [p.strip() for p in (title, desc, tag_line) if p and p.strip()]
    body_text = "\n".join(body_parts)[:1000] or "分享图片"

    ctx = await mgr.open_headed(identity)
    page = await ctx.new_page()
    ok, result_url, error = False, "", ""
    submitted = {"clicked": False}
    dyn_resp = {"seen": False, "ok": False, "url": "", "message": ""}

    async def on_response(response):
        if dyn_resp["seen"] or not submitted["clicked"]:
            return
        if str(getattr(response.request, "method", "") or "").upper() != "POST":
            return
        url_l = str(response.url or "").lower()
        if "/x/dynamic/feed/create/dyn" not in url_l and "dynamic_svr/create" not in url_l:
            return
        try:
            payload = await response.json()
        except Exception:
            return
        if not isinstance(payload, dict):
            return
        dyn_resp["seen"] = True
        code = payload.get("code")
        dyn_resp["ok"] = code in (0, "0")
        dyn_resp["message"] = str(payload.get("message") or f"code={code}")
        data = payload.get("data") if isinstance(payload.get("data"), Mapping) else {}
        dyn_id = str(data.get("dyn_id_str") or data.get("dynamic_id_str") or "")
        if dyn_resp["ok"] and dyn_id:
            dyn_resp["url"] = f"https://www.bilibili.com/opus/{dyn_id}"

    page.on("response", on_response)
    try:
        await _notify_stage(on_stage, "正在打开 B 站动态页…")
        await page.goto(DYNAMIC_PUBLISH_URL, wait_until="domcontentloaded", timeout=40000)
        await human_wait(page, 3000)
        body_dom = ""
        try:
            body_dom = await page.locator("body").inner_text()
        except Exception:
            pass
        if "passport.bilibili.com" in page.url or "/login" in page.url or "立即登录" in body_dom[:400]:
            await _dump(page, "dyn-loggedout")
            return False, "", "logged_out:哔哩哔哩账号未登录，请先在账号页扫码或网页登录"

        await _notify_stage(on_stage, "正在填写动态正文并上传图片…")
        filled = await _fill_first_visible(
            page,
            (
                ".bili-rich-textarea__inner",
                "div[contenteditable='true']",
                "textarea",
            ),
            body_text,
        )
        if not filled:
            await _dump(page, "dyn-no-editor")
            return False, "", "未找到 B 站动态正文输入框"

        uploaded = False
        for img_sel in (
            ".bili-pics-uploader input[type='file']",
            "input[type='file'][accept*='image']",
            "input[type='file']",
        ):
            try:
                loc = page.locator(img_sel).first
                if await loc.count():
                    await loc.set_input_files(files[:9], timeout=15000)
                    uploaded = True
                    break
            except Exception:
                continue
        if not uploaded:
            try:
                icon = page.locator(".bili-dyn-publishing__image-upload, [title*='图片']").first
                if await icon.count():
                    await DEFAULT_HUMAN_ENGINE.click_locator(icon, page=page, timeout=3000)
                    await human_wait(page, 500)
                    loc = page.locator("input[type='file']").first
                    if await loc.count():
                        await loc.set_input_files(files[:9], timeout=15000)
                        uploaded = True
            except Exception:
                pass
        if not uploaded:
            await _dump(page, "dyn-no-upload")
            return False, "", "未找到 B 站动态图片上传入口"

        await human_wait(page, 3500)
        pub_btn = None
        for bsel in (
            ".bili-dyn-publishing__action.launcher",
            "div.bili-dyn-publishing__action:has-text('发布')",
            "button:has-text('发布')",
        ):
            loc = page.locator(bsel)
            for idx in range(await loc.count()):
                cand = loc.nth(idx)
                if await cand.is_visible():
                    cls = str(await cand.get_attribute("class") or "").lower()
                    if "disabled" not in cls:
                        pub_btn = cand
                        break
            if pub_btn is not None:
                break

        if pub_btn is None:
            await _dump(page, "dyn-no-btn")
            return False, "", "未找到可用的 B 站动态「发布」按钮"

        await _notify_submit(on_submit)
        submitted["clicked"] = True
        await DEFAULT_HUMAN_ENGINE.click_locator(pub_btn, page=page, timeout=5000)
        await _notify_stage(on_stage, "已点击动态「发布」，等待 B 站确认…")

        for _ in range(max(10, int(timeout_seconds))):
            if dyn_resp["seen"]:
                if dyn_resp["ok"]:
                    ok = True
                    result_url = dyn_resp["url"] or DYNAMIC_PUBLISH_URL
                else:
                    error = (
                        f"write_uncertain:B 站动态返回错误({dyn_resp['message']})，"
                        "请先在动态主页核对是否已发出"
                    )
                break
            await human_wait(page, 1000)

        if not ok and not error:
            png = await _dump(page, "dyn-unconfirmed")
            error = (
                "write_uncertain:已点击动态发布但未收到确认回包，请到 t.bilibili.com 核对"
                f"（快照: {png or 'data/debug'}）"
            )
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        prefix = "write_uncertain:" if submitted["clicked"] else ""
        error = f"{prefix}B 站动态发布异常: {exc!r}"
    finally:
        try:
            page.remove_listener("response", on_response)
        except Exception:
            pass
        try:
            await ctx.close()
        except Exception:
            pass
    return ok, result_url, error


async def publish_bilibili(
    mgr: BrowserManager,
    identity: Identity,
    storage_state_json: str,
    media_type: str,
    title: str,
    desc: str,
    media_paths: List[str],
    *,
    topics: str = "",
    visibility: str = "public",
    allow_comment: bool = True,
    cover_path: str = "",
    save_as_draft: bool = False,
    bili_options: Optional[Mapping[str, Any]] = None,
    headed: bool = True,
    timeout_seconds: int = 240,
    upload_timeout_seconds: int = DEFAULT_UPLOAD_TIMEOUT_SECONDS,
    on_submit: Callable[[], object | Awaitable[object]] | None = None,
    on_stage: Callable[[str], object | Awaitable[object]] | None = None,
    **_unused_kwargs: Any,
) -> Tuple[bool, str, str]:
    """发布一条哔哩哔哩视频稿件（支持自定义封面与存草稿）或图文动态，返回 ``(ok, result_url, error)``。"""
    _ = storage_state_json, headed
    files = [str(Path(p).resolve()) for p in (media_paths or []) if p and Path(p).exists()]
    if not files:
        return False, "", "没有可用的本地媒体文件(路径不存在)"

    if media_type == "images":
        if save_as_draft:
            return (
                False,
                "",
                "哔哩哔哩图文动态页（t.bilibili.com）原生不支持草稿箱；请改用视频投稿，或先存为 CreatorHub 本地草稿",
            )
        return await _publish_bilibili_dynamic_images(
            mgr,
            identity,
            title=title,
            desc=desc,
            files=files,
            topics=topics,
            timeout_seconds=timeout_seconds,
            on_submit=on_submit,
            on_stage=on_stage,
        )

    opts = dict(bili_options or {})
    if not allow_comment and "up_close_reply" not in opts:
        opts["up_close_reply"] = True
    if opts.get("closeReply") and "up_close_reply" not in opts:
        opts["up_close_reply"] = True
    if opts.get("closeDanmu") and "up_close_danmu" not in opts:
        opts["up_close_danmu"] = True
    if opts.get("selectionReply") and "up_selection_reply" not in opts:
        opts["up_selection_reply"] = True
    explicit_tid = bool(opts.get("tid") or opts.get("human_type2"))
    if not explicit_tid:
        opts["tid"] = 21  # 默认分区：日常(21)，页面自动推荐有值时保持页面推荐
    tag_list = [t.strip() for t in (topics or "").split(",") if t.strip()]
    if isinstance(opts.get("tags"), list):
        tag_list = [str(t).strip() for t in opts["tags"] if str(t).strip()] or tag_list

    try:
        raw_form = build_bili_form_from_task(
            title=title,
            desc=desc,
            tags=tag_list,
            bili_options=opts,
        )
        built = format_bili_form(raw_form)
    except ValueError as exc:
        return False, "", f"B 站投稿表单参数校验未通过: {exc}"
    form_data = dict(built["formData"])
    form_data["is_only_self"] = (
        1 if (visibility == "private" or opts.get("is_only_self")) else 0
    )

    cover_candidate = str(cover_path or opts.get("cover") or "").strip()
    if not cover_candidate and len(files) >= 2:
        ext2 = Path(files[1]).suffix.lower()
        if ext2 in {".jpg", ".jpeg", ".png", ".webp"}:
            cover_candidate = files[1]

    ctx = await mgr.open_headed(identity)
    page = await ctx.new_page()
    ok, result_url, error = False, "", ""
    submitted = {"clicked": False, "sent": False}
    preupload_state: Dict[str, str] = {"error": ""}
    cover_state: Dict[str, str] = {"url": "", "custom": "", "custom_url": "", "api_fallback": "", "up_seq": "0"}
    publish_response: Dict[str, Any] = {"seen": False, "ok": False, "message": "", "url": ""}

    async def handle_add_v3(route):
        req = route.request
        if str(req.method or "").upper() == "POST":
            if not submitted["sent"]:
                submitted["sent"] = True
                await _notify_submit(on_submit)
            eff_cover_url = cover_state.get("custom_url") or cover_state.get("url", "")
            # API 直传兜底或前端未填入自定义封面时强行覆盖 cover；DOM 双比例裁剪已写入时尊重页面原生裁剪结果
            force_cov = bool(cover_state.get("api_fallback") == "1" and cover_state.get("custom_url"))
            merged_body = _merge_add_v3_payload(
                req.post_data,
                form_data,
                explicit_tid=explicit_tid,
                cover_url=eff_cover_url,
                force_cover=force_cov,
            )
            if merged_body is not None:
                await route.continue_(post_data=merged_body)
                return
        await route.continue_()

    async def on_response(response):
        url_str = str(response.url or "")
        path_l = urlparse(url_str).path.lower()
        if "/x/vu/web/cover/up" in path_l:
            try:
                cov_json = await response.json()
                if isinstance(cov_json, Mapping) and cov_json.get("code") in (0, "0"):
                    cdata = cov_json.get("data") if isinstance(cov_json.get("data"), Mapping) else {}
                    if cdata.get("url"):
                        cover_state["url"] = str(cdata["url"])
                        cover_state["up_seq"] = str(int(cover_state.get("up_seq") or "0") + 1)
            except Exception:
                pass
            return

        if "preupload" in path_l:
            try:
                pre_json = await response.json()
                if (
                    isinstance(pre_json, Mapping)
                    and int(pre_json.get("code") or 0) > 0
                    and pre_json.get("message")
                ):
                    preupload_state["error"] = (
                        f"{pre_json['message']}: 请用官方页面发布，完成验证后再操作"
                    )
            except Exception:
                pass
            return

        if publish_response["seen"] or not (submitted["clicked"] or submitted["sent"]):
            return
        if str(getattr(response.request, "method", "") or "").upper() != "POST":
            return
        is_draft_endpoint = "/x/vu/web/draft" in path_l or "/draft/add" in path_l or "/add/draft" in path_l
        if save_as_draft:
            if not is_draft_endpoint:
                return
        else:
            if "/x/vu/web/add" not in path_l or is_draft_endpoint:
                return
        status = int(getattr(response, "status", 200) or 200)
        if status >= 500:
            publish_response["seen"] = True
            publish_response["ok"] = False
            publish_response["message"] = f"HTTP {status}"
            return
        try:
            payload = await response.json()
        except Exception:
            return
        if not isinstance(payload, Mapping):
            return
        publish_response["seen"] = True
        code = payload.get("code")
        publish_response["ok"] = code in (0, "0")
        publish_response["message"] = str(payload.get("message") or f"code={code}")
        data = payload.get("data") if isinstance(payload.get("data"), Mapping) else {}
        if save_as_draft:
            if publish_response["ok"]:
                publish_response["url"] = VIDEO_DRAFT_URL
        else:
            bvid = str(data.get("bvid") or "").strip()
            if publish_response["ok"]:
                publish_response["url"] = (
                    f"https://www.bilibili.com/video/{bvid}" if bvid else VIDEO_MANAGE_URL
                )

    await page.route("**/x/vu/web/add**", handle_add_v3)
    if save_as_draft:
        await page.route("**/x/vu/web/draft**", handle_add_v3)
    page.on("response", on_response)

    try:
        _log(f"打开创作中心视频投稿页 video={files[0]}")
        await _notify_stage(on_stage, "正在打开 B 站创作中心投稿页…")
        await page.goto(VIDEO_UPLOAD_URL, wait_until="domcontentloaded", timeout=45000)
        await human_wait(page, 3500)
        body_text = ""
        try:
            body_text = await page.locator("body").inner_text()
        except Exception:
            pass
        if (
            "passport.bilibili.com" in page.url
            or "/login" in page.url
            or "账密登录" in body_text
            or "扫码登录" in body_text
        ):
            await _dump(page, "loggedout")
            return False, "", "logged_out:哔哩哔哩创作中心未登录，请先在账号页登录"

        await _dismiss_guides(page)

        uploaded = False
        for sel in _VIDEO_INPUT_SELECTORS:
            try:
                loc = page.locator(sel).first
                if await loc.count():
                    await loc.set_input_files(files[0], timeout=20000)
                    uploaded = True
                    break
            except Exception:
                continue
        if not uploaded:
            await _dump(page, "no-video-input")
            return False, "", "未找到 B 站创作中心视频上传输入框(.bcc-upload input)"

        eff_upload_timeout = max(60, int(upload_timeout_seconds or DEFAULT_UPLOAD_TIMEOUT_SECONDS))
        size_label = format_media_size(files[:1])
        await _notify_stage(on_stage, "正在上传视频分片并等待编辑表单…")
        net_monitor = attach_upload_activity_monitor(page)
        try:
            up_err = await _wait_bili_video_uploaded(
                page,
                timeout_ms=max(120_000, eff_upload_timeout * 1000),
                preupload_state=preupload_state,
                on_stage=on_stage,
                net_monitor=net_monitor,
                size_label=size_label,
            )
        finally:
            net_monitor.detach()
        if up_err:
            await _dump(page, "upload-error")
            return False, "", up_err

        await _dismiss_guides(page)
        cover_ok = await _ensure_bili_cover(
            page,
            video_file=files[0],
            cover_candidate=cover_candidate,
            cover_state=cover_state,
            on_stage=on_stage,
        )
        if cover_candidate and not cover_ok:
            await _dump(page, "custom-cover-failed")
            return False, "", "B 站自定义封面上传失败，已停止提交以防误用默认封面"
        await _notify_stage(on_stage, "正在填写 B 站稿件标题、标签与声明…")

        await _fill_first_visible(page, _TITLE_SELECTORS, form_data["title"])
        if form_data.get("desc"):
            await _fill_first_visible(page, _DESC_SELECTORS, form_data["desc"])

        copyright_num = int(form_data.get("copyright") or 1)
        statement_id = _resolve_creation_statement_id(opts, copyright_num)
        await _apply_creation_statement(page, statement_id)

        if copyright_num == 2:
            try:
                repost_radio = page.get_by_text("转载", exact=True).first
                if await repost_radio.count() and await repost_radio.is_visible():
                    await DEFAULT_HUMAN_ENGINE.click_locator(
                        repost_radio, page=page, timeout=2000
                    )
                    await human_wait(page, 200)
                await _fill_first_visible(
                    page,
                    (
                        "input[placeholder*='转载']",
                        "input[placeholder*='来源']",
                        "input[placeholder*='出处']",
                        "input[placeholder*='链接']",
                    ),
                    str(form_data.get("source") or ""),
                )
            except Exception:
                pass

        await _ensure_dom_tags(page, form_data.get("tag", ""))

        await _dismiss_guides(page)
        action_label = "存草稿" if save_as_draft else "立即投稿"
        await _notify_stage(on_stage, f"正在准备点击「{action_label}」…")
        submit_btn = None
        for _ in range(45):
            submit_btn = await _find_submit_button(page, save_as_draft=save_as_draft)
            if submit_btn is not None:
                break
            await human_wait(page, 1000)
        if submit_btn is None:
            await _dump(page, "no-draft-btn" if save_as_draft else "no-submit-btn")
            return False, "", f"未找到可用的「{action_label}」按钮（已保存 data/debug 诊断快照）"

        submitted["clicked"] = True
        await DEFAULT_HUMAN_ENGINE.click_locator(submit_btn, page=page, timeout=5000)
        _log(f"已点击{action_label}，等待平台请求与响应")
        await _notify_stage(on_stage, f"已点击「{action_label}」，等待 B 站确认…")

        waited = 0
        verify_notified = False
        retried_cover = False
        deadline = max(20, int(timeout_seconds))
        success_keywords = _DRAFT_SUCCESS_KEYWORDS if save_as_draft else _SUCCESS_KEYWORDS
        default_result_url = VIDEO_DRAFT_URL if save_as_draft else VIDEO_MANAGE_URL
        while waited < deadline:
            if publish_response["seen"]:
                if publish_response["ok"]:
                    ok = True
                    result_url = publish_response["url"] or default_result_url
                    break
                error = (
                    f"write_uncertain:B 站返回{action_label}拒绝({publish_response['message']})，"
                    "请先到创作中心核对是否已生成稿件/草稿（系统不会自动重发）"
                )
                break

            succ_kw = await _visible_text(page, success_keywords)
            if succ_kw:
                ok = True
                result_url = publish_response["url"] or default_result_url
                break

            if not submitted["sent"]:
                form_err_kw = await _visible_text(page, _FORM_ERROR_KEYWORDS)
                if form_err_kw:
                    if "封面" in form_err_kw and not retried_cover:
                        retried_cover = True
                        if cover_state.get("custom_url") and cover_state.get("api_fallback") == "1":
                            # 自定义封面已直传至 B 站图床，仅 Vue 前端未解除空校验：借用推荐帧解锁提交，
                            # handle_add_v3 会在 POST /x/vu/web/add/v3 强行写入 custom_url。
                            _log("检测到前端「请先上传封面」拦截，使用占位推荐帧解锁提交并保持自定义封面 URL")
                            try:
                                rec_cards = page.locator(".cover-recommend-list .img-item-cover")
                                for idx in range(await rec_cards.count()):
                                    card = rec_cards.nth(idx)
                                    if await card.is_visible():
                                        await DEFAULT_HUMAN_ENGINE.click_locator(card, page=page, timeout=2000)
                                        await human_wait(page, 600)
                                        break
                            except Exception:
                                pass
                        else:
                            _log("检测到「请先上传封面」提示，立即自动补传视频封面并重试点击")
                            await _ensure_bili_cover(
                                page,
                                video_file=files[0],
                                cover_candidate=cover_candidate,
                                cover_state=cover_state,
                                on_stage=on_stage,
                            )
                        await human_wait(page, 800)
                        await _dismiss_guides(page)
                        btn_retry = await _find_submit_button(page, save_as_draft=save_as_draft)
                        if btn_retry is not None:
                            await DEFAULT_HUMAN_ENGINE.click_locator(
                                btn_retry, page=page, timeout=5000
                            )
                        waited += 1
                        continue
                    png = await _dump(page, "form-rejected")
                    return (
                        False,
                        "",
                        f"B 站投稿页面校验未通过（{form_err_kw}），请求尚未发出，可直接修改后重试"
                        f"（快照: {png or 'data/debug'}）",
                    )

            verify_kw = await _visible_text(page, _VERIFY_KEYWORDS)
            if verify_kw and not verify_notified:
                verify_notified = True
                await _notify_stage(
                    on_stage,
                    f"需要人工安全验证（页面提示「{verify_kw}」），请在弹出的 B 站窗口完成验证",
                )
                _log(f"检测到人机验证提示：{verify_kw}，等待人工操作")

            await human_wait(page, 1000)
            waited += 1

        if not ok and not error:
            png = await _dump(page, "unconfirmed")
            if submitted["sent"]:
                error = (
                    f"write_uncertain:已发出{action_label}请求但未收到成功回包；请先到 B 站创作中心核对状态"
                    f"（系统不会自动重发）。诊断截图: {png or 'data/debug'}"
                )
            else:
                error = (
                    f"点击{action_label}后页面未发出提交请求（可能仍有必填项提示未通过），可检查后重试"
                    f"（诊断截图: {png or 'data/debug'}）"
                )
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        try:
            await _dump(page, "exception")
        except Exception:
            pass
        prefix = "write_uncertain:" if submitted["sent"] else ""
        error = f"{prefix}B 站发布异常: {exc!r}"
    finally:
        try:
            await page.unroute("**/x/vu/web/add**", handle_add_v3)
        except Exception:
            pass
        if save_as_draft:
            try:
                await page.unroute("**/x/vu/web/draft**", handle_add_v3)
            except Exception:
                pass
        try:
            page.remove_listener("response", on_response)
        except Exception:
            pass
        try:
            await ctx.close()
        except Exception:
            pass
    return ok, result_url, error
