"""快手创作者服务平台浏览器发布。

当前快手把视频、图文、全景视频合并到了同一个 ``/article/publish/video``
页面；图文不再支持旧的 ``/article/publish/atlas`` 直达地址，需要先进入统一
发布页，再点击「上传图文」标签。上传入口还要求通过真实 file chooser 触发，
直接给旧页面上的第一个 file input 塞图片会命中隐藏的视频 input。
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Awaitable, Callable, List, Tuple
from urllib.parse import urlparse

from ...browser.human_interaction import (
    DEFAULT_HUMAN_ENGINE,
    human_click_first,
    human_fill_first,
    human_wait,
)
from ...browser.identity import Identity
from ...browser.manager import BrowserManager
from ...media_tools import prepared_cover_file
from .._submit import notify_stage as _notify_stage, notify_submit as _notify_submit
from .._upload_wait import (
    DEFAULT_UPLOAD_TIMEOUT_SECONDS,
    UploadProgressTracker,
    attach_upload_activity_monitor,
    format_media_size,
)

PUBLISH_URL = "https://cp.kuaishou.com/article/publish/video"
MANAGE_URL = "https://cp.kuaishou.com/article/manage/video"
VIDEO_URL = PUBLISH_URL
IMAGE_URL = PUBLISH_URL

_IMAGE_TAB = (
    '[role="tab"]:has-text("上传图文")',
    '.ant-tabs-tab:has-text("上传图文")',
    'text=上传图文',
)
_DESC_SEL = (
    '#work-description-edit',
    'div[contenteditable="true"][placeholder*="描述"]',
    'div[contenteditable="true"]',
    'textarea[placeholder*="描述"]',
    'textarea',
)
# 上传输入框兜底、引导跳过与进度/报错监测选择器
_VIDEO_INPUTS = (
    '#root-video-publish #rc-tabs-0-panel-1 input[type*="file"]',
    'input[type="file"][accept*="video"]',
    'input[type="file"]',
)
_IMAGE_INPUTS = (
    '#root-video-publish #rc-tabs-0-panel-2 input[accept*="image"]',
    'input[type="file"][accept*="image"]',
    'input[type="file"]',
)
_JOYRIDE_SKIP = (
    'div[data-action="skip"][aria-label="Skip"]',
    '[role="alertdialog"] [aria-label="Skip"]',
    'div[aria-label="Skip"][role="button"]',
    '[data-action="skip"]',
    '#react-joyride-step-0 div[aria-label="Skip"]',
    'button:has-text("跳过")',
    'button:has-text("我知道了")',
)
_PROGRESS_SEL = (
    '#root-video-publish main .ant-progress',
    '#preview-tours .ant-progress',
)
_UPLOAD_ERR_SEL = (
    '#main-container .error',
    '#preview-tours div[class*="phone-item"]',
)
_UPLOAD_ERR_KW = ("上传失败", "转码失败", "超过限制", "格式不支持")
_SUCCESS_KW = ("发布成功", "作品发布成功", "投稿成功", "提交成功", "审核中")
_DRAFT_SUCCESS_KW = ("草稿保存成功", "已存入草稿箱", "已保存至草稿箱", "暂存成功", "保存草稿成功", "保存成功")
_VERIFY_KW = ("安全验证", "扫码验证", "短信验证", "验证码", "拖动滑块", "身份验证")
_COVER_TRIGGER_SEL = (
    'div[class*="_cover-full-editor_"]',
    'div[class*="_default-cover_"]',
    'div[class*="_high-cover-editor-main_"] > div:first-child',
    'button:has-text("编辑封面")',
    'button:has-text("更换封面")',
    'div[class*="cover"] :text-is("编辑封面")',
    'div[class*="cover"] :text-is("更换封面")',
    'div[class*="cover"] :text-is("上传封面")',
    'button:has-text("设置封面")',
    'div[class*="cover-setting"] [class*="cover"]',
    'div[class*="cover-wrap"]',
    'div[class*="cover-preview"]',
    ':text-is("编辑封面")',
    ':text-is("更换封面")',
)
_COVER_MODAL_SEL = (
    'div[role="document"].ant-modal',
    '.ant-modal-content',
    '.ant-modal',
    '.el-dialog:not(.download-center-task-dialog)',
    '[role="dialog"]',
)
_COVER_UPLOAD_TAB_SEL = (
    ':text-is("上传封面")',
    ':text-is("本地上传")',
    ':text-is("自定义封面")',
)
_COVER_UPLOAD_ACTION_SEL = (
    ':text-is("上传图片")',
    ':text-is("拖拽图片到此或点击上传")',
    ':text-is("点击上传")',
    ':text-is("选择图片")',
    'button:has-text("上传图片")',
    'button:has-text("上传")',
)
_COVER_CONFIRM_SEL = (
    'button:has-text("确认")',
    'button:has-text("确定")',
    'button:has-text("完成")',
    'button:has-text("保存")',
    ':text-is("确认")',
    ':text-is("确定")',
)
_DEBUG_DIR = Path("./data/debug")


_pub_log = logging.getLogger("creatorhub.publish.kuaishou")


def _log(message: str) -> None:
    if any(k in message for k in ("失败", "超时", "异常", "验证", "拦截")):
        _pub_log.warning("%s", message)
    else:
        _pub_log.info("%s", message)


def _published_work_url(payload) -> str:
    """从发布成功回包中提取公开作品地址；字段缺失时由调用方回退管理页。"""
    if isinstance(payload, dict):
        for key in ("photoId", "photo_id", "photoIdStr", "photoID",
                    "workId", "work_id"):
            value = str(payload.get(key) or "").strip()
            if (not value.isdigit()
                    and re.fullmatch(r"[0-9A-Za-z_-]{8,}", value)):
                return f"https://www.kuaishou.com/short-video/{value}"
        for value in payload.values():
            found = _published_work_url(value)
            if found:
                return found
    elif isinstance(payload, list):
        for value in payload:
            found = _published_work_url(value)
            if found:
                return found
    return ""


async def _dump(page, tag: str) -> str:
    """保存当前发布页截图和文本，选择器再次改版时可直接定位。"""
    try:
        _DEBUG_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        base = _DEBUG_DIR / f"ks_publish_{tag}_{stamp}"
        png = str(base.with_suffix(".png"))
        try:
            await page.screenshot(path=png, full_page=True)
        except Exception:
            png = ""
        try:
            text = await page.locator("body").inner_text()
        except Exception:
            text = ""
        base.with_suffix(".txt").write_text(
            f"url: {page.url}\n\n{text[:6000]}", encoding="utf-8")
        return png
    except Exception as exc:
        _log(f"保存诊断快照失败: {exc!r}")
        return ""


async def _click_first_visible(page, selectors, timeout=3000) -> bool:
    return await human_click_first(page, selectors, timeout=timeout)


async def _fill_first(page, selectors, text, timeout=4000) -> bool:
    return bool(await human_fill_first(page, selectors, text, clear=True, timeout=timeout))


async def _visible_text(page, keywords) -> str:
    for keyword in keywords:
        try:
            loc = page.get_by_text(keyword, exact=False)
            for index in range(await loc.count()):
                if await loc.nth(index).is_visible():
                    return keyword
        except Exception:
            continue
    return ""


async def _upload_files(page, media_type: str, files: List[str]) -> bool:
    """优先通过上传按钮的 file chooser 选择文件；CSS input 只作兜底。"""
    label = "上传图片" if media_type == "images" else "上传视频"
    want = files if media_type == "images" else files[:1]
    try:
        async with page.expect_file_chooser(timeout=8000) as chooser_info:
            button = page.get_by_role("button", name=label, exact=True)
            clicked = False
            for index in range(await button.count()):
                candidate = button.nth(index)
                if await candidate.is_visible():
                    await DEFAULT_HUMAN_ENGINE.click_locator(candidate, page=page, timeout=4000)
                    clicked = True
                    break
            if not clicked:
                raise RuntimeError(f"未找到“{label}”按钮")
        chooser = await chooser_info.value
        await chooser.set_files(want)
        return True
    except Exception as chooser_error:
        _log(f"file chooser 上传未命中，尝试 input 兜底: {chooser_error!r}")

    selectors = _IMAGE_INPUTS if media_type == "images" else _VIDEO_INPUTS
    for selector in selectors:
        try:
            target = page.locator(selector).first
            if hasattr(target, "count") and not await target.count():
                continue
            await target.set_input_files(want, timeout=15000)
            return True
        except Exception:
            continue
    return False


async def _dismiss_guides(page) -> None:
    """跳过快手新手引导气泡/全屏 react-joyride 遮罩，防止遮挡编辑区、封面卡片或发布按钮。"""
    for _ in range(3):
        if await human_click_first(page, _JOYRIDE_SKIP, timeout=1500):
            await human_wait(page, 350)
            continue
        break


async def _upload_error_message(page) -> str:
    """读取页面或预览区上传失败提示文案。"""
    for sel in _UPLOAD_ERR_SEL:
        try:
            loc = page.locator(sel).first
            if await loc.count() and await loc.is_visible():
                txt = (await loc.inner_text() or "").strip()
                if txt and ("#main-container .error" in sel or "上传失败" in txt):
                    return txt
        except Exception:
            continue
    return await _visible_text(page, _UPLOAD_ERR_KW)


async def _wait_upload_complete(page, timeout_ms: int, on_stage=None,
                                net_monitor=None, size_label: str = "") -> str:
    """轮询 .ant-progress 上传进度与失败文案（进度推进自动续期），完成后再提交发布。"""
    tracker = UploadProgressTracker(max(30.0, timeout_ms / 1000.0))
    last_prog = ""
    verify_notified = ""
    while True:
        err = await _upload_error_message(page)
        if err:
            return f"快手媒体上传失败: {err}"
        verify_hit = await _visible_text(page, _VERIFY_KW)
        if verify_hit and verify_hit != verify_notified:
            verify_notified = verify_hit
            _log(f"快手上传阶段出现安全验证({verify_hit})，等待用户在浏览器窗口人工完成")
            await _notify_stage(
                on_stage,
                f"快手上传触发安全验证（{verify_hit}），请在弹出的浏览器窗口中人工完成验证…",
            )
        busy_prog = ""
        for sel in _PROGRESS_SEL:
            try:
                loc = page.locator(sel).first
                if await loc.count() and await loc.is_visible():
                    txt = (await loc.inner_text() or "").strip()
                    if txt and "100%" not in txt:
                        busy_prog = txt
                        break
            except Exception:
                continue
        if not busy_prog:
            return ""
        tracker.note_activity(f"uploading:{busy_prog}", phase="uploading", label=busy_prog)
        if busy_prog != last_prog:
            last_prog = busy_prog
            await _notify_stage(on_stage, f"正在上传媒体（{busy_prog}）…")
        if net_monitor is not None and net_monitor.consume_new():
            tracker.note_pulse(phase="uploading")
        reason = tracker.timeout_reason()
        if reason:
            if verify_hit or verify_notified:
                vkw = verify_hit or verify_notified
                return f"快手上传触发安全验证（{vkw}），请先在弹出的快手窗口完成人工验证后再重试"
            size_part = f"文件 {size_label}，" if size_label else ""
            prog_part = f"最后进度：{tracker.last_label}，" if tracker.last_label else ""
            hint = (
                "可在「系统设置 → 专家参数」调大「发布上传等待上限（秒）」后重试"
                if reason == "hard_cap"
                else "长时间无进展，请检查网络或视频格式/大小后重试"
            )
            return f"快手媒体上传超时（{size_part}{prog_part}已等待 {int(round(tracker.elapsed()))} 秒）；{hint}"
        await human_wait(page, 1200)


async def _wait_editor(page, timeout_ms: int) -> bool:
    deadline = asyncio.get_running_loop().time() + timeout_ms / 1000
    while asyncio.get_running_loop().time() < deadline:
        for selector in _DESC_SEL:
            try:
                loc = page.locator(selector).first
                if await loc.count() and await loc.is_visible():
                    return True
            except Exception:
                continue
        await human_wait(page, 500)
    return False


async def _primary_publish_button(page, *, save_as_draft: bool = False):
    """优先查找表单底部提交容器中的可用「发布」或「存草稿」控件。"""
    want_labels = (
        {"存草稿", "保存草稿", "暂存草稿", "暂存离开"}
        if save_as_draft
        else {"发布"}
    )
    selectors = (
        (
            '#onvideo_creator_platform div[class*="section-btns"] button',
            'div[class*="section-form-btns"] button',
            'div[class*="section-btns"] [role="button"]',
            'div[class*="button-default"]',
            '[role="button"]',
            'button',
            'div[class*="draft"]',
        )
        if save_as_draft
        else (
            '#onvideo_creator_platform div[class*="section-btns"] div[class*="button-primary"]',
            'div[class*="section-form-btns"] div[class*="button-primary"]',
            'div[class*="button-primary"]',
            '[role="button"]',
            'button',
            'div[class*="publish"]',
        )
    )
    for selector in selectors:
        try:
            loc = page.locator(selector)
            for index in range(await loc.count() - 1, -1, -1):
                candidate = loc.nth(index)
                if not await candidate.is_visible():
                    continue
                if ((await candidate.inner_text()) or "").strip() not in want_labels:
                    continue
                aria_disabled = await candidate.get_attribute("aria-disabled")
                classes = str(await candidate.get_attribute("class") or "").lower()
                if aria_disabled == "true" or "disabled" in classes:
                    continue
                try:
                    if not await candidate.is_enabled():
                        continue
                except Exception:
                    pass
                return candidate
        except Exception:
            continue
    return None


async def _kuaishou_cover_preview_src(page) -> str:
    """读取快手表单「封面设置」旁当前缩略图的 src，用于确认自定义封面已刷新。"""
    for img_sel in (
        'div[class*="_default-cover_"] img',
        'div[class*="_cover-full-editor_"] img',
        'div[class*="_high-cover-editor-main_"] img',
    ):
        try:
            img = page.locator(img_sel).first
            if await img.count():
                src = str(await img.get_attribute("src") or "")
                if src:
                    return src
        except Exception:
            continue
    try:
        label = page.locator("span, div").filter(has_text="封面设置").first
        if await label.count():
            sibling = label.locator("xpath=../following-sibling::div[1]")
            img = sibling.locator("img").first
            if await img.count():
                return str(await img.get_attribute("src") or "")
    except Exception:
        pass
    return ""


async def _find_kuaishou_cover_modal(page):
    """返回当前可见的快手封面编辑弹窗容器。"""
    for sel in _COVER_MODAL_SEL:
        try:
            loc = page.locator(sel)
            cnt = min(await loc.count(), 6)
        except Exception:
            continue
        for idx in range(cnt - 1, -1, -1):
            cand = loc.nth(idx)
            try:
                if not await cand.is_visible():
                    continue
                txt = str(await cand.inner_text() or "")
                if any(bad in txt for bad in ("扫码验证", "安全验证", "下载记录")):
                    continue
                if any(k in txt for k in ("封面", "上传封面", "截取", "上传图片", "清空上传", "加载中")):
                    return cand
                if await cand.locator('input[type="file"]').count():
                    return cand
            except Exception:
                continue
    return None


async def _try_set_kuaishou_modal_input(modal, upload_path: str) -> bool:
    """仅在已打开的封面弹窗内部定位非视频 file input 并注入封面图（避免误触图文页隐藏 input）。"""
    try:
        loc = modal.locator('input[type="file"]')
        cnt = min(await loc.count(), 8)
        for idx in range(cnt - 1, -1, -1):
            cand = loc.nth(idx)
            acc = str(await cand.get_attribute("accept") or "").lower()
            if any(k in acc for k in ("video", "mp4", "mov", "flv")):
                continue
            await cand.set_input_files(upload_path, timeout=10000)
            return True
    except Exception:
        pass
    return False


async def _click_kuaishou_cover_tab(page, modal) -> bool:
    """在快手封面弹窗中切换到「上传封面」Tab。"""
    for sel in _COVER_UPLOAD_TAB_SEL:
        try:
            loc = modal.locator(sel)
            cnt = min(await loc.count(), 4)
            for idx in range(cnt):
                cand = loc.nth(idx)
                if await cand.is_visible():
                    await DEFAULT_HUMAN_ENGINE.click_locator(cand, page=page, timeout=3000)
                    return True
        except Exception:
            continue
    return False


async def _click_kuaishou_modal_confirm(page, modal) -> bool:
    """点击快手封面弹窗内可见且可用的「确认/确定/完成/保存」按钮。"""
    for sel in _COVER_CONFIRM_SEL:
        try:
            loc = modal.locator(sel)
            cnt = min(await loc.count(), 6)
            for idx in range(cnt - 1, -1, -1):
                cand = loc.nth(idx)
                if not await cand.is_visible():
                    continue
                cls = str(await cand.get_attribute("class") or "").lower()
                aria_dis = str(await cand.get_attribute("aria-disabled") or "").lower()
                if "disabled" in cls or aria_dis == "true":
                    continue
                try:
                    if not await cand.is_enabled():
                        continue
                except Exception:
                    pass
                await DEFAULT_HUMAN_ENGINE.click_locator(cand, page=page, timeout=3500)
                return True
        except Exception:
            continue
    return False


async def _apply_kuaishou_cover(page, cover_path: str, on_stage=None) -> str:
    """上传快手视频自定义封面并确认，等待 coverKey/封面应用生效后再返回。"""
    try:
        cover_cm = prepared_cover_file(cover_path, max_bytes=10_000_000)
        upload_path, _dims = cover_cm.__enter__()
    except FileNotFoundError:
        return f"自定义封面文件不存在: {cover_path}"

    await _notify_stage(on_stage, "正在上传快手自定义视频封面…")
    fc_state = {"handled": 0, "error": ""}
    fc_tasks: list[asyncio.Task] = []

    async def _handle_fc(fc) -> None:
        try:
            await fc.set_files(upload_path)
            fc_state["handled"] += 1
        except Exception as exc:
            fc_state["error"] = repr(exc)

    def _on_fc(fc) -> None:
        fc_tasks.append(asyncio.ensure_future(_handle_fc(fc)))

    async def _flush_fc() -> None:
        if not fc_tasks:
            return
        pending = list(fc_tasks)
        fc_tasks.clear()
        await asyncio.gather(*pending, return_exceptions=True)

    cover_key_holder: dict[str, str] = {}

    async def _on_cover_upload(response) -> None:
        try:
            if str(getattr(response.request, "method", "") or "").upper() != "POST":
                return
            url = str(response.url or "").lower()
            if "cover/upload" not in url and "cover/edit/cover/upload" not in url:
                return
            payload = await response.json()
            if not isinstance(payload, dict):
                return
            data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
            key = str(data.get("coverKey") or data.get("cover_key") or "").strip()
            if key and payload.get("result") in (1, "1", 0, "0"):
                cover_key_holder["coverKey"] = key
        except Exception:
            pass

    page.on("filechooser", _on_fc)
    page.on("response", _on_cover_upload)
    try:
        await _dismiss_guides(page)
        before_src = await _kuaishou_cover_preview_src(page)

        # 1) 打开快手封面弹窗：「封面设置」本身是左侧静态标签，真正可点区域是新版封面卡片或紧邻兄弟容器
        modal = await _find_kuaishou_cover_modal(page)
        if modal is None:
            cover_anchor = page.locator(
                'div[class*="_high-cover-editor_"], div[class*="_high-cover-editor-label_"]'
            ).first
            cover_label = page.locator("span").filter(has_text="封面设置").first
            for anchor in (cover_anchor, cover_label):
                try:
                    if await anchor.count():
                        await anchor.wait_for(state="visible", timeout=10000)
                        await anchor.scroll_into_view_if_needed(timeout=3000)
                        break
                except Exception:
                    continue
            await human_wait(page, 400)

            for round_idx in range(3):
                # 优先点击新版封面卡片（_cover-full-editor_ / _default-cover_）及标签旁兄弟容器
                card_candidates = []
                for card_sel in (
                    'div[class*="_cover-full-editor_"]',
                    'div[class*="_default-cover_"]',
                    'div[class*="_high-cover-editor-main_"] > div:first-child',
                ):
                    card_candidates.append(page.locator(card_sel).first)
                try:
                    if await cover_label.count():
                        sib = cover_label.locator("xpath=../following-sibling::div[1]")
                        card_candidates.extend([
                            sib.locator("div").first,
                            sib.locator("img").first,
                            sib,
                        ])
                except Exception:
                    pass
                for cand in card_candidates:
                    try:
                        if await cand.count() and await cand.is_visible():
                            await DEFAULT_HUMAN_ENGINE.click_locator(cand, page=page, timeout=3500)
                            await human_wait(page, 900)
                            await _flush_fc()
                            modal = await _find_kuaishou_cover_modal(page)
                            if modal is not None or fc_state["handled"] > 0:
                                break
                    except Exception:
                        continue
                if modal is not None or fc_state["handled"] > 0:
                    break

                # 回退：遍历显式编辑/更换封面按钮，但每次都校验弹窗是否真的打开
                for sel in _COVER_TRIGGER_SEL:
                    try:
                        loc = page.locator(sel)
                        cnt = min(await loc.count(), 4)
                        for idx in range(cnt):
                            cand = loc.nth(idx)
                            if not await cand.is_visible():
                                continue
                            await DEFAULT_HUMAN_ENGINE.click_locator(cand, page=page, timeout=3000)
                            await human_wait(page, 900)
                            await _flush_fc()
                            modal = await _find_kuaishou_cover_modal(page)
                            if modal is not None or fc_state["handled"] > 0:
                                break
                        if modal is not None or fc_state["handled"] > 0:
                            break
                    except Exception:
                        continue
                if modal is not None or fc_state["handled"] > 0:
                    break
                if round_idx < 2:
                    await human_wait(page, 1000)

        if modal is None and fc_state["handled"] == 0:
            return "未成功打开快手「封面设置」弹窗，已停止提交以防使用默认封面"

        # 2) 等待弹窗内部「加载中」结束（视频帧列表初始化期间切 Tab 容易被弹回）
        if modal is not None:
            for _ in range(25):
                try:
                    loading = modal.locator('span:text-is("加载中")')
                    if not (await loading.count() and await loading.first.is_visible()):
                        break
                except Exception:
                    break
                await human_wait(page, 700)

        # 3) 切到「上传封面」Tab 并上传，同时防御快手 ~1s 后自动弹回「封面截取」的竞态
        uploaded = False
        if modal is not None:
            await _click_kuaishou_cover_tab(page, modal)
            await human_wait(page, 450)

            for attempt in range(3):
                try:
                    cur_txt = str(await modal.inner_text() or "")
                except Exception:
                    cur_txt = ""
                if "清空上传" in cur_txt or "重新上传" in cur_txt:
                    uploaded = True
                    break

                # 优先点击弹窗内可见「上传图片 / 拖拽图片到此或点击上传」触发 filechooser
                triggered = False
                for up_sel in _COVER_UPLOAD_ACTION_SEL:
                    try:
                        uloc = modal.locator(up_sel)
                        cnt = min(await uloc.count(), 4)
                        for idx in range(cnt):
                            cand = uloc.nth(idx)
                            if not await cand.is_visible():
                                continue
                            prev_fc = fc_state["handled"]
                            await DEFAULT_HUMAN_ENGINE.click_locator(cand, page=page, timeout=3000)
                            for _ in range(8):
                                await _flush_fc()
                                if fc_state["handled"] > prev_fc:
                                    triggered = not fc_state["error"]
                                    break
                                await human_wait(page, 180)
                            if triggered:
                                break
                        if triggered:
                            break
                    except Exception:
                        continue

                if not triggered:
                    triggered = await _try_set_kuaishou_modal_input(modal, upload_path)

                if not triggered:
                    await _click_kuaishou_cover_tab(page, modal)
                    await human_wait(page, 500)
                    triggered = await _try_set_kuaishou_modal_input(modal, upload_path)

                # 轮询确认自定义封面真正进入上传预览（出现「清空上传」或预览图），防止被弹回「封面截取」
                for _ in range(45):
                    await _flush_fc()
                    if fc_state["error"]:
                        return f"快手自定义封面选择文件失败: {fc_state['error']}"
                    try:
                        mtxt = str(await modal.inner_text() or "")
                    except Exception:
                        mtxt = ""
                    if "上传失败" in mtxt or "格式不支持" in mtxt:
                        return "快手封面上传失败（页面提示上传失败或格式不支持）"
                    if "清空上传" in mtxt or "重新上传" in mtxt:
                        uploaded = True
                        break
                    # 检测 Tab 是否被页面帧列表加载弹回「封面截取」
                    if (
                        triggered
                        and "拖拽图片到此" not in mtxt
                        and "上传图片" not in mtxt
                        and "清空上传" not in mtxt
                        and "上传中" not in mtxt
                        and ("封面截取" in mtxt or "选择封面" in mtxt)
                    ):
                        await _click_kuaishou_cover_tab(page, modal)
                        await human_wait(page, 350)
                        break
                    await human_wait(page, 220)

                if uploaded:
                    break
                _log(f"快手封面预览未就绪，重试上传 ({attempt + 1}/3)")

        if not uploaded:
            if fc_state["error"]:
                return f"快手自定义封面选择文件失败: {fc_state['error']}"
            return "已打开快手封面弹窗，但自定义封面图片未能加载到预览区"

        # 4) 点击「确认」提交封面，等待弹窗关闭以及 cover/upload 接口返回 coverKey
        confirmed = False
        for _ in range(5):
            modal = await _find_kuaishou_cover_modal(page)
            if modal is None:
                break
            if await _click_kuaishou_modal_confirm(page, modal):
                confirmed = True
                for _ in range(25):
                    await human_wait(page, 350)
                    if await _find_kuaishou_cover_modal(page) is None:
                        break
                if await _find_kuaishou_cover_modal(page) is None:
                    break
            elif confirmed:
                break
            else:
                await human_wait(page, 500)

        if not confirmed:
            return "已选择快手自定义封面图，但未找到弹窗「确认/完成」按钮"
        if await _find_kuaishou_cover_modal(page) is not None:
            return "已点击快手封面弹窗「确认」，但弹窗未关闭，已停止提交以防卡住"

        # 等待 cover/upload 返回 coverKey 或页面出现「封面应用成功」/缩略图刷新
        applied = False
        for _ in range(40):
            if cover_key_holder.get("coverKey"):
                applied = True
                break
            if await _visible_text(page, ("封面应用成功",)):
                applied = True
                break
            after_src = await _kuaishou_cover_preview_src(page)
            if after_src and before_src and after_src != before_src:
                applied = True
                break
            await human_wait(page, 250)

        # 若 toast/预览先于 coverKey 到达，再多留一小段窗口等 cover/upload 与 snapshot/save 落盘
        if not cover_key_holder.get("coverKey"):
            for _ in range(16):
                if cover_key_holder.get("coverKey"):
                    break
                await human_wait(page, 250)

        if not applied and not cover_key_holder.get("coverKey"):
            after_src = await _kuaishou_cover_preview_src(page)
            if after_src and after_src != before_src:
                applied = True
        if not applied and not cover_key_holder.get("coverKey"):
            _log("快手封面弹窗已确认关闭，但未捕获到 coverKey 响应（已等待落盘）")
        else:
            _log(f"已完成快手自定义视频封面设置 coverKey={cover_key_holder.get('coverKey', '')}")
        await human_wait(page, 1000)
        return ""
    except Exception as exc:
        return f"设置快手自定义封面异常: {exc!r}"
    finally:
        try:
            await _flush_fc()
        except Exception:
            pass
        try:
            page.remove_listener("filechooser", _on_fc)
        except Exception:
            pass
        try:
            page.remove_listener("response", _on_cover_upload)
        except Exception:
            pass
        try:
            if await _find_kuaishou_cover_modal(page) is not None:
                await page.keyboard.press("Escape")
        except Exception:
            pass
        try:
            cover_cm.__exit__(None, None, None)
        except Exception:
            pass


def _is_kuaishou_draft_path(path: str) -> bool:
    path_l = str(path or "").lower()
    if not path_l.startswith("/rest/cp/works/"):
        return False
    return "draft" in path_l and any(k in path_l for k in ("save", "submit", "create", "add", "update", "draft"))


async def _choose_visibility(page, visibility: str) -> bool:
    label = {
        "public": "所有人可见",
        "friends": "好友可见",
        "private": "仅自己可见",
    }.get(visibility, "所有人可见")
    if visibility == "public":
        return True  # 当前默认即所有人可见，少一次点击更稳。
    try:
        choices = page.get_by_text(label, exact=True)
        for index in range(await choices.count() - 1, -1, -1):
            choice = choices.nth(index)
            if await choice.is_visible():
                await choice.scroll_into_view_if_needed(timeout=2000)
                await DEFAULT_HUMAN_ENGINE.click_locator(choice, page=page, timeout=2500)
                return True
    except Exception:
        pass
    _log(f"未能设置查看权限“{label}”")
    return False


def _is_kuaishou_submit_path(path: str) -> bool:
    """Match both Kuaishou atlas (``/publish/submit``) and video (``/v2/video/pc/submit``) POSTs."""
    path_l = str(path or "").lower()
    if not path_l.startswith("/rest/cp/works/"):
        return False
    if any(word in path_l for word in ("config", "snapshot", "tips", "/upload/", "/pre")):
        return False
    return "/publish" in path_l or "/submit" in path_l


async def publish_kuaishou(mgr: BrowserManager, identity: Identity,
                           storage_state_json: str, media_type: str, title: str,
                           desc: str, media_paths: List[str], topics: str = "",
                           headed: bool = True, timeout_seconds: int = 180,
                           upload_timeout_seconds: int = DEFAULT_UPLOAD_TIMEOUT_SECONDS,
                           visibility: str = "public", allow_save: bool = True,
                           cover_path: str = "", save_as_draft: bool = False,
                           on_submit: Callable[[], object | Awaitable[object]] | None = None,
                           on_stage: Callable[[str], object | Awaitable[object]] | None = None,
                           ) -> Tuple[bool, str, str]:
    """发布一条快手作品（支持自定义视频封面与存草稿），返回 ``(ok, result_url, error)``。"""
    files = [str(Path(path).resolve()) for path in media_paths
             if path and Path(path).exists()]
    if not files:
        return False, "", "没有可用的本地媒体文件(路径不存在)"
    tags = [tag.strip().lstrip("#") for tag in (topics or "").split(",")
            if tag.strip()]
    body = ((title + "\n" if title else "") + (desc or "")
            + ("\n" + " ".join(f"#{tag}" for tag in tags) if tags else ""))
    # 当前发布页明确显示 0/500。
    body = body.strip()[:500]

    ctx = await mgr.open_headed(identity)
    page = await ctx.new_page()
    ok, result_url, error = False, "", ""
    submitted = {"clicked": False}
    publish_response = {"seen": False, "ok": False, "message": "", "url": ""}

    async def on_response(response):
        if publish_response["seen"] or not submitted["clicked"]:
            return
        if str(getattr(response.request, "method", "") or "").upper() != "POST":
            return
        path = urlparse(str(response.url or "")).path.lower()
        if save_as_draft:
            if not _is_kuaishou_draft_path(path):
                return
        elif not _is_kuaishou_submit_path(path):
            return
        status = int(getattr(response, "status", 200) or 200)
        if status >= 400:
            publish_response["seen"] = True
            publish_response["ok"] = False
            publish_response["message"] = f"HTTP {status}"
            return
        try:
            payload = await response.json()
        except Exception:
            return
        if not isinstance(payload, dict):
            return
        publish_response["seen"] = True
        publish_response["ok"] = payload.get("result") in (1, "1")
        publish_response["message"] = str(
            payload.get("message") or payload.get("error_msg")
            or payload.get("errorMsg") or "")
        if publish_response["ok"]:
            publish_response["url"] = _published_work_url(payload)

    page.on("response", on_response)
    try:
        _log(f"打开统一发布页 media_type={media_type}, files={len(files)}")
        await _notify_stage(on_stage, "正在打开快手发布页并上传媒体…")
        await page.goto(PUBLISH_URL, wait_until="domcontentloaded", timeout=40000)
        # cp.kuaishou.com 冷缓存加载或通过 passToken 静默换票时，会先显示齿轮动画并短暂闪现
        # 「立即登录」落地页 1~3 秒后再自动跳入上传页；轮询等待上传入口就绪，避免误判未登录。
        body_text = ""
        logged_out_streak = 0
        for _ in range(25):
            await human_wait(page, 900)
            try:
                body_text = await page.locator("body").inner_text()
            except Exception:
                body_text = ""
            has_upload_entry = False
            try:
                up_btn = page.get_by_role("button", name="上传视频", exact=True).first
                if await up_btn.count() and await up_btn.is_visible():
                    has_upload_entry = True
                elif await page.locator('#root-video-publish input[type="file"]').count():
                    has_upload_entry = True
            except Exception:
                pass
            if has_upload_entry:
                logged_out_streak = 0
                break
            if ("passport" in page.url or "/login" in page.url
                    or "立即登录" in body_text):
                logged_out_streak += 1
                if logged_out_streak >= 8:
                    break
            else:
                logged_out_streak = 0
        if logged_out_streak >= 8:
            await _dump(page, "loggedout")
            return False, "", "logged_out:快手创作平台未登录"

        await _dismiss_guides(page)
        if media_type == "images":
            if not await _click_first_visible(page, _IMAGE_TAB, timeout=3500):
                await _dump(page, "no-image-tab")
                return False, "", "未找到“上传图文”标签(发布页可能改版)"
            await human_wait(page, 700)

        eff_upload_timeout = max(60, int(upload_timeout_seconds or DEFAULT_UPLOAD_TIMEOUT_SECONDS))
        size_label = format_media_size(files)
        net_monitor = attach_upload_activity_monitor(page)
        try:
            if not await _upload_files(page, media_type, files):
                await _dump(page, "upload-failed")
                return False, "", "上传文件失败:未找到可用的快手上传入口"

            editor_timeout = (
                min(300_000, max(120_000, eff_upload_timeout * 1000 // 3))
                if media_type == "video"
                else 60_000
            )
            await _notify_stage(on_stage, "正在等待编辑页加载…")
            if not await _wait_editor(page, editor_timeout):
                await _dump(page, "no-editor")
                return False, "", ("文件已选择，但上传后未进入编辑页。请查看弹出的快手窗口，"
                                      "确认文件格式、尺寸或转码状态")

            await _dismiss_guides(page)
            await _notify_stage(on_stage, "正在填写快手描述与可见权限…")
            if body and not await _fill_first(page, _DESC_SEL, body):
                await _dump(page, "no-editor-fill")
                return False, "", "已上传媒体，但未找到作品描述输入框"
            if not await _choose_visibility(page, visibility):
                await _dump(page, "visibility-failed")
                return False, "", f"未能设置快手查看权限({visibility})，已停止提交以保留你的权限设置"
            # 当前快手图文页未提供稳定的“允许下载”控件；保留参数兼容队列模型。
            _ = allow_save
            await human_wait(page, 700)

            upload_wait_ms = (
                eff_upload_timeout * 1000
                if media_type == "video"
                else max(60_000, min(eff_upload_timeout, 180) * 1000)
            )
            upload_err = await _wait_upload_complete(
                page, upload_wait_ms, on_stage=on_stage,
                net_monitor=net_monitor, size_label=size_label)
        finally:
            net_monitor.detach()
        if upload_err:
            await _dump(page, "upload-err")
            return False, "", upload_err

        if cover_path and media_type == "video":
            cover_err = await _apply_kuaishou_cover(page, cover_path, on_stage=on_stage)
            if cover_err:
                await _dump(page, "cover-failed")
                return False, "", cover_err
            await human_wait(page, 600)

        await _dismiss_guides(page)
        action_label = "存草稿" if save_as_draft else "发布"
        await _notify_stage(on_stage, f"正在准备点击「{action_label}」…")
        button = None
        for _index in range(90):
            button = await _primary_publish_button(page, save_as_draft=save_as_draft)
            if button is not None:
                break
            await human_wait(page, 1000)
        if button is None:
            await _dump(page, "no-draft-button" if save_as_draft else "no-publish-button")
            return False, "", f"未找到可用的“{action_label}”按钮(已保存 data/debug 诊断快照)"
        await button.scroll_into_view_if_needed(timeout=3000)
        await _notify_submit(on_submit)
        submitted["clicked"] = True
        await DEFAULT_HUMAN_ENGINE.click_locator(button, page=page, timeout=5000)
        _log(f"已点击{action_label}，等待平台确认")
        await _notify_stage(on_stage, f"已点击「{action_label}」，等待快手确认…")

        waited, verify_notified = 0.0, False
        deadline = float(max(1, int(timeout_seconds)))
        success_kw = _DRAFT_SUCCESS_KW if save_as_draft else _SUCCESS_KW
        while waited < deadline:
            url_lower = str(page.url or "").lower()
            if publish_response["seen"]:
                if publish_response["ok"]:
                    ok = True
                    break
                error = (f"write_uncertain:快手返回{action_label}拒绝("
                         + (publish_response["message"] or "未知原因")
                         + ")，结果需到快手创作平台核对，系统不会自动重发")
                break
            if any(part in url_lower for part in (
                    "/article/manage", "/content/manage", "/article/list", "/article/draft")):
                ok = True
                break
            success = await _visible_text(page, success_kw)
            if success:
                ok = True
                break
            verification = await _visible_text(page, _VERIFY_KW)
            if verification and not verify_notified:
                verify_notified = True
                await _notify_stage(
                    on_stage,
                    f"需要人工安全验证（页面提示「{verification}」），请在弹出的快手窗口里完成验证",
                )
                _log(f"等待用户在可见窗口完成“{verification}”")
            waited += await human_wait(page, 1000)

        if ok:
            # 发布回包有 photoId 时直达作品；否则打开作品管理页。不能保存当前
            # /article/publish/video，否则“查看”只会重新回到上传页。
            current_url = str(page.url or "")
            current_path = urlparse(current_url).path.lower()
            if "/short-video/" in current_path or any(part in current_path for part in (
                    "/article/manage", "/content/manage", "/article/list", "/article/draft")):
                result_url = current_url
            else:
                result_url = ("" if save_as_draft else publish_response["url"]) or MANAGE_URL
        if not ok and not error:
            png = await _dump(page, "unconfirmed")
            error = (f"write_uncertain:已点击{action_label}但未收到成功回包；请先到快手创作平台核对是否已生效"
                     "(系统不会自动重发)。"
                     f"诊断截图: {png or 'data/debug'}")
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        try:
            await _dump(page, "exception")
        except Exception:
            pass
        prefix = "write_uncertain:" if submitted["clicked"] else ""
        error = f"{prefix}发布异常: {exc!r}"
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
