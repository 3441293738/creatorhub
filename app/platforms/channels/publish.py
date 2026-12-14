"""视频号发布入口(浏览器自动化视频号助手 channels.weixin.qq.com)。

视频号发布页是 wujie 微前端(内容在 shadowRoot 里)。Patchright 的定位器默认会穿透
**开放的** shadow DOM,故下面用普通 CSS 选择器即可;若视频号把 shadow root 设成 closed
则需改用 CDP pierce(参见 _CHANNELS_* 注释)。

"""
from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path
from typing import Any, Awaitable, Callable, List, Optional, Tuple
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
from .options import CHANNELS_LINK_TYPES, normalize_channels_options

log = logging.getLogger("creatorhub.channels")

# 视频号发布入口(实测):统一进入 create 页，视频/图文通过点击左侧「视频」「图文」导航切换。
CREATE_URL_VIDEO = "https://channels.weixin.qq.com/platform/post/create"
CREATE_URL = CREATE_URL_VIDEO   # 兼容旧引用

# 标题/描述编辑器(wujie shadowRoot 内)。视频号「短标题」与「描述」是两个框,
# 这里优先填描述编辑器;短标题选择器同时兼容新版 .form-item 结构。
_DESC_SEL = [
    '.post-view .post-desc-box .input-editor',
    '.post-desc-box .input-editor',
    'div.input-editor[contenteditable="true"]',
    'textarea[placeholder*="描述"]',
    'div[contenteditable="true"]',
]
_SHORT_TITLE_SEL = [
    '.form .form-item input[placeholder*="标题"]',
    '.post-view .short-title-wrap input',
    'input[placeholder*="标题"]',
]
# 文件上传 input(视频号发布页可能在 wujie iframe / shadowRoot 里)
_FILE_SEL = [
    '.post-view .upload input[type="file"]',
    '.upload input[type="file"]',
    '.post-view input[type="file"]',
    'input[type="file"][accept*="video"]',
    'input[type="file"]',
]
# 上传区(点击会弹原生文件对话框,必须用 expect_file_chooser 拦截,不能裸点)。
# 真实 UI:虚线「+」框,内含「上传时长8小时内…」提示文案。
_UPLOAD_ZONE = [
    'text=上传时长', 'text=上传图片', 'text=从这里上传',
    '.center-upload', '.finder-upload', '[class*="upload-entry"]',
    '[class*="upload"]',
]
# 左侧内容管理导航:视频 / 图文(点它进对应「列表页」)
_IMAGE_NAV = [
    'text=图文', 'a:has-text("图文")', 'li:has-text("图文")',
    '[class*="menu"]:has-text("图文")',
]
# 图文列表页里的「发表图文」按钮(在 micro/content iframe 内,必须跨 frame 点)
_CREATE_IMAGE_BTN = ['text=发表图文', 'button:has-text("发表图文")',
                     '[class*="btn"]:has-text("发表图文")']
# 发布按钮(兼容 .post-view 与新版 .form-btns 容器)
_PUBLISH_BTN = [
    '.post-view .form-btns button.weui-desktop-btn_primary',
    '.post-view .form-btns button',
    '.form-btns button.weui-desktop-btn_primary',
    '.form-btns button',
    'button:has-text("发表")',
    'button:has-text("发布")',
]
_DRAFT_BTN = [
    '.post-view .form-btns button:has-text("保存草稿")',
    '.form-btns button:has-text("保存草稿")',
    'button:has-text("保存草稿")',
    'button:has-text("存草稿")',
    'button:has-text("暂存草稿")',
]
_COVER_PORTRAIT_SEL = [
    'div.vertical-cover-wrap:has-text("个人主页卡片"):has-text("3:4")',
    'div.vertical-cover-wrap:has-text("3:4")',
    'div.vertical-cover-wrap',
    'div.cover-preview-wrap > div',
    'div.cover-preview-wrap',
]
_COVER_LANDSCAPE_SEL = [
    'div.horizontal-cover-wrap:has-text("4:3")',
    'div[class*="cover-wrap"]:has-text("4:3"):has-text("动态")',
    'div.horizontal-cover-wrap',
    'div.horizon-img-wrap div.edit-btn',
]
_COVER_TRIGGER_SEL = [
    'div.vertical-cover-wrap',
    'div.horizontal-cover-wrap',
    '[class*="cover-wrap"]:not([class*="video-cover"])',
    'div.cover-preview-wrap > div',
    'div.cover-preview-wrap',
    '[class*="cover-edit"]',
    '[class*="cover-trigger"]',
    '[class*="cover-area"]',
    '.post-view [class*="cover"] :text-is("更换封面")',
    '.post-view [class*="cover"] :text-is("编辑封面")',
    '.post-view [class*="cover"] :text-is("设置封面")',
    'text=编辑封面',
    'text=更换封面',
    'text=设置封面',
    'text=上传封面',
    '[class*="cover"] [class*="edit"]',
    '[class*="cover"] [class*="change"]',
    '[class*="cover"] [class*="upload"]',
    '.cover-edit',
    '.edit-cover',
    '[class*="video-cover-container"]',
    '[class*="video-cover"]',
    '[class*="poster-container"]',
]
_COVER_UPLOAD_SEL = [
    '.cover-slider-wrap:has-text("上传封面")',
    '.single-cover-uploader-wrap',
    ':text-is("上传封面")',
    ':text-is("本地上传")',
    ':text-is("从本地上传")',
    ':text-is("上传图片")',
]
_COVER_INPUT_SEL = [
    '.single-cover-uploader-wrap input[type="file"]',
    'div.cover-control-wrap input[type="file"]',
    '.weui-desktop-dialog__wrp:not([style*="display: none"]) input[type="file"]',
    'div.weui-desktop-dialog input[type="file"]',
    '[class*="cover"] input[type="file"][accept*="image"]',
]
_COVER_CONFIRM_SEL = [
    '.cover-set-footer button.weui-desktop-btn_primary',
    'div.finder-dialog-footer button:has-text("确认")',
    'div.finder-dialog-footer button:has-text("确定")',
    'div.weui-desktop-dialog__ft button.weui-desktop-btn_primary:has-text("确认")',
    'div.weui-desktop-dialog__ft button.weui-desktop-btn_primary:has-text("确定")',
    'div.weui-desktop-dialog__ft button.weui-desktop-btn_primary:has-text("完成")',
    'button.weui-desktop-btn_primary:has-text("确认")',
    'button.weui-desktop-btn_primary:has-text("确定")',
    'button.weui-desktop-btn_primary:has-text("完成")',
    'button:has-text("确认")',
    'button:has-text("确定")',
    'button:has-text("完成")',
]
# 原创声明提示拦截窗、校验/扫码弹窗及预览区进度/报错控件
_NO_TIP_SEL = ['.original-intercept-wrapper .intercept-original-dialog .no-tip-btn']
_PROGRESS_TEXT_SEL = ['.post-view .preview .ant-progress-text', '.preview .ant-progress-text']
_IMG_LOADING_MASK_SEL = ['.form .post-img-list-wrap .thumb-item .loading-mask']
_MEDIA_STATUS_ERR_SEL = ['.post-view .preview .media-status-content .error', '.preview .media-status-content .error']
_CHECK_DIALOG_SEL = ['.post-view .post-check-dialog .check-content', '.post-check-dialog .check-content']
_QR_GUIDE_SEL = ['.post-view .mobile-guide-qr-code .weui-desktop-dialog__title', '.mobile-guide-qr-code .weui-desktop-dialog__title']
# 发布成功判据(页面跳转/出现提示)
_OK_TEXTS = ["发表成功", "发布成功", "提交成功"]
_DRAFT_OK_TEXTS = ["保存成功", "草稿保存成功", "已保存到草稿箱", "保存草稿成功", "已存入草稿箱"]
_UPLOAD_BUSY_KW = ("正在上传", "上传中", "转码中", "处理中")
_UPLOAD_ERR_KW = ("上传失败", "转码失败", "格式不支持", "超出时长", "超过大小")
_VERIFY_KW = ("扫码验证", "人脸验证", "安全验证", "滑块验证", "身份验证", "请用官方发布页面完成验证")
MANAGE_URL = "https://channels.weixin.qq.com/platform/post/list"
DRAFT_URL = "https://channels.weixin.qq.com/platform/post/draft"

# ── 位置 POI(可选;选择器需真号校准,任何一步失败都跳过、不阻塞发布)──
_POI_TRIGGER = [
    '.post-position-wrap .position-display',
    'text=不显示位置', '[class*="position"]', '[class*="location"]',
    '.location-display', '.position-select',
]
_POI_INPUT = [
    '.post-position-wrap input[placeholder*="搜索"]',
    'input[placeholder*="搜索位置"]', 'input[placeholder*="搜索地点"]',
    'input[placeholder*="位置"]', '[class*="position"] input',
    '[class*="location"] input',
]
_POI_RESULT = [
    '.post-position-wrap .option-item',
    '[class*="position"] [class*="item"]', '[class*="location"] [class*="item"]',
    '[class*="poi"] [class*="item"]', '[class*="position"] li',
    '.dropdown-item', '[class*="option"]',
]

# ── 首页跳发表页按钮（冷启动访问 /platform/post/create 可能先落到 /platform 首页）──
_CREATE_VIDEO_BTN = [
    'button.weui-desktop-btn_primary:has-text("发表视频")',
    'button:has-text("发表视频")',
    '.weui-desktop-btn:has-text("发表视频")',
]


def _norm_label(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "").replace("\u3000", " ")).strip().casefold()


async def _is_box_visible(loc) -> bool:
    try:
        if not await loc.is_visible():
            return False
        box = await loc.bounding_box()
        return bool(box and box.get("width", 0) > 1 and box.get("height", 0) > 1)
    except Exception:
        return False


async def _find_visible_in_frames(page, selectors, *, max_check: int = 12):
    """在主页面与子 frame 中查找第一个真正可见（非隐藏/非零宽高）的定位器。"""
    for frame in page.frames:
        for sel in selectors:
            try:
                loc = frame.locator(sel)
                cnt = min(await loc.count(), max_check)
                for idx in range(cnt):
                    cand = loc.nth(idx)
                    if await _is_box_visible(cand):
                        return cand, frame
            except Exception:
                continue
    return None, None


async def _find_channels_link_form_item(page):
    """定位「链接」所在的 .form-item.post-with-link（排除同 class 的背景音乐控件）。"""
    for frame in page.frames:
        try:
            items = frame.locator('.form-item.post-with-link')
            cnt = min(await items.count(), 8)
            for idx in range(cnt):
                item = items.nth(idx)
                if not await _is_box_visible(item):
                    continue
                try:
                    lbl = (await item.locator('.label').first.inner_text() or "").strip()
                except Exception:
                    lbl = ""
                if lbl == "链接" or ("链接" in lbl and "音乐" not in lbl and "原创" not in lbl):
                    if await item.locator('.post-link-wrap').count() > 0:
                        return item, frame
        except Exception:
            continue
    return None, None


_DRAMA_FIELDS = (
    'input:not([type]), input[type="text"], input[type="search"], textarea, '
    '[contenteditable="true"], [contenteditable="plaintext-only"]'
)
_DRAMA_EXCLUDED_ATTRS = (
    ':not([role="combobox"]):not([aria-haspopup="listbox"])'
    ':not([class*="ant-select" i]):not([inputmode="numeric"])'
)
_DRAMA_SEARCH_PRIMARY = (
    f':is({_DRAMA_FIELDS}){_DRAMA_EXCLUDED_ATTRS}:is('
    '[role="searchbox"], [placeholder*="搜索"], [placeholder*="剧"], '
    '[placeholder*="名称"], [placeholder*="关键"], '
    '[aria-label*="搜索"], [aria-label*="剧"], '
    '[data-placeholder*="搜索"], [data-placeholder*="剧"]), '
    f'.search-wrap :is({_DRAMA_FIELDS}){_DRAMA_EXCLUDED_ATTRS}'
)
_DRAMA_SEARCH = (
    f'{_DRAMA_SEARCH_PRIMARY}, '
    f':is({_DRAMA_FIELDS}){_DRAMA_EXCLUDED_ATTRS}:is([type="search"], [class*="search" i]), '
    f'[class*="search" i] :is({_DRAMA_FIELDS}){_DRAMA_EXCLUDED_ATTRS}'
)
_DRAMA_SEARCH_UNLABELED = (
    f'input:is([type="text"], :not([type])){_DRAMA_EXCLUDED_ATTRS}'
    ':is([placeholder=""], :not([placeholder]))'
)
_DRAMA_ROWS = (
    '.drama-table-wrap tbody tr, .drama-row, .drama-row--disabled, '
    '.drama-list .item, .drama-list-item, .drama-item, .dialog-body .list .item'
)
_DRAMA_MARKERS = (
    '.drama-table-wrap, .drama-list, .drama-title, [placeholder*="剧"], [aria-label*="剧"], '
    '[data-placeholder*="剧"], .weui-desktop-dialog__title:has-text("剧"), '
    '.dialog-title:has-text("剧"), .ant-modal-title:has-text("剧"), [role="heading"]:has-text("剧"), '
    ':text("视频号剧集"), :text("小程序短剧")'
)
_DRAMA_DIALOG_HINTS = (
    f'{_DRAMA_MARKERS}, {_DRAMA_ROWS}, .component-dialog-tip, .dialog-body .list, '
    '.search-wrap input, input[placeholder*="搜索内容"]'
)
_COMPONENT_NEXT = (
    '.dialog-footer .weui-desktop-pagination__nav .weui-desktop-btn_mini:last-child, '
    '.dialog-footer button:has-text("下一页"), .ant-pagination-next'
)


async def _find_visible_component_dialog(page, *, drama: bool = False):
    """查找视频号当前真正打开的组件/短剧/小程序选择弹窗（跳过隐藏克隆 .weui-desktop-dialog__wrp）。"""
    dialog_sels = (
        '.add-commodity-dialog .weui-desktop-dialog__wrp:not([style*="display: none"]) .weui-desktop-dialog',
        '.weui-desktop-dialog__wrp:not([style*="display: none"]) .weui-desktop-dialog',
        '.add-commodity-dialog',
        'div.weui-desktop-dialog',
    )
    if drama:
        dialog_sels = ('.weui-desktop-dialog, .add-commodity-dialog, [role="dialog"], .ant-modal-content',)
    fallback = (None, None)
    for frame in page.frames:
        for sel in dialog_sels:
            try:
                loc = frame.locator(sel).filter(visible=True)
                cnt = min(await loc.count(), 10)
            except Exception:
                continue
            for idx in range(cnt - 1, -1, -1):
                cand = loc.nth(idx)
                if not await _is_box_visible(cand):
                    continue
                try:
                    if drama:
                        # 弹窗内容可能嵌在子 iframe 里，若已命中剧集控件直接返回。
                        if await _drama_content(cand) is not cand:
                            return cand, frame
                        in_commodity = bool(
                            await cand.evaluate("(el) => !!el.closest('.add-commodity-dialog')")
                        )
                        # 其它弹窗也可能有「名称」或「搜索」框，先确认属于挂载组件。
                        has_hint = bool(
                            await cand.locator(_DRAMA_DIALOG_HINTS).filter(visible=True).count()
                        )
                        if not has_hint and not (
                            in_commodity
                            and await cand.locator(f'iframe, {_DRAMA_FIELDS}').filter(visible=True).count()
                        ):
                            continue
                        # 外层提示可能先出现，优先取真正承载剧集控件的弹窗（也可能在另一个 frame）。
                        if await cand.locator(f'{_DRAMA_ROWS}, {_DRAMA_SEARCH}').filter(visible=True).count():
                            return cand, frame
                        if fallback[0] is None:
                            fallback = cand, frame
                        continue
                    has_marker = (
                        await cand.locator(
                            '.drama-table-wrap, .mini-app-path-config, .component-dialog-tip, '
                            'input[placeholder*="搜索内容"], input[placeholder*="短剧名称"], '
                            'input[placeholder*="搜索服务名称"], .dialog-body .list'
                        ).count() > 0
                    )
                    if has_marker:
                        return cand, frame
                except Exception:
                    continue
    return fallback


async def _close_active_component_dialog(page, *, drama: bool = False) -> None:
    dlg, _ = await _find_visible_component_dialog(page, drama=drama)
    if dlg is None:
        return
    for sel in (
        '.weui-desktop-dialog__close-btn',
        'button:has-text("取消")',
        'button:has-text("关闭")',
    ):
        try:
            btn = dlg.locator(sel).filter(visible=True).first
            if await btn.count() and await _is_box_visible(btn):
                await DEFAULT_HUMAN_ENGINE.click_locator(btn, page=page, timeout=2000)
                await human_wait(page, 350)
                return
        except Exception:
            continue
    try:
        await page.keyboard.press("Escape")
        await human_wait(page, 350)
    except Exception:
        pass


async def _apply_channels_collection(page, collection_name: str, on_stage=None) -> str:
    """选择视频号「添加到合集」中的指定合集并校验回显；成功返回空串，失败返回原因。"""
    target = str(collection_name or "").strip()
    if not target:
        return ""
    await _notify_stage(on_stage, f"正在关联视频号合集「{target}」…")
    wrap, frame = await _find_visible_in_frames(page, ('.post-album-wrap',))
    if wrap is None or frame is None:
        return "发布页未找到「添加到合集」控件（请确认该账号已开启合集功能且处于视频发布页）"

    display = wrap.locator('.post-album-display').first
    if not (await display.count() and await _is_box_visible(display)):
        return "发布页「添加到合集」控件当前不可见"
    try:
        cur_txt = (await display.inner_text() or "").strip()
        if cur_txt and "选择合集" not in cur_txt and _norm_label(cur_txt) == _norm_label(target):
            return ""
    except Exception:
        pass

    try:
        await display.scroll_into_view_if_needed(timeout=2000)
    except Exception:
        pass
    await DEFAULT_HUMAN_ENGINE.click_locator(display, page=page, timeout=4000)
    await human_wait(page, 700)

    # 等待下拉列表加载完毕
    filter_wrap = wrap.locator('.filter-wrap').first
    for _ in range(15):
        if await _is_box_visible(filter_wrap):
            loading = filter_wrap.locator('.loading').first
            if not (await loading.count() and await _is_box_visible(loading)):
                break
        await human_wait(page, 350)
    if not await _is_box_visible(filter_wrap):
        return "未能展开视频号「添加到合集」下拉列表"

    target_norm = _norm_label(target)
    seen_names: list[str] = []
    matched_item = None

    # 支持翻页滚动（最多滚动 8 次）
    list_wrap = filter_wrap.locator('.option-list-wrap, .common-option-list-wrap').first
    for scroll_round in range(8):
        items = filter_wrap.locator('.option-item')
        cnt = min(await items.count(), 120)
        exact_ci = None
        for idx in range(cnt):
            cand = items.nth(idx)
            try:
                name_el = cand.locator('.name').first
                raw_name = (
                    (await name_el.inner_text())
                    if await name_el.count()
                    else (await cand.inner_text())
                )
                name_clean = str(raw_name or "").strip()
                if not name_clean:
                    continue
                if name_clean not in seen_names:
                    seen_names.append(name_clean)
                if name_clean == target:
                    matched_item = cand
                    break
                if exact_ci is None and _norm_label(name_clean) == target_norm:
                    exact_ci = cand
            except Exception:
                continue
        if matched_item is not None:
            break
        if exact_ci is not None:
            matched_item = exact_ci
            break
        if scroll_round < 7 and await list_wrap.count():
            try:
                moved = await list_wrap.evaluate(
                    """(el) => {
                        const prev = el.scrollTop;
                        el.scrollTop = el.scrollTop + Math.max(180, el.clientHeight);
                        return el.scrollTop > prev;
                    }"""
                )
                if not moved:
                    break
                await human_wait(page, 600)
            except Exception:
                break

    if matched_item is None:
        try:
            await page.keyboard.press("Escape")
        except Exception:
            pass
        avail = "、".join(seen_names[:6]) if seen_names else "暂无合集"
        return f"未在当前账号合集中找到「{target}」（当前已有合集：{avail}）"

    try:
        await matched_item.scroll_into_view_if_needed(timeout=2000)
    except Exception:
        pass
    await DEFAULT_HUMAN_ENGINE.click_locator(matched_item, page=page, timeout=4000)
    await human_wait(page, 650)

    # 回显校验
    try:
        after_txt = (await display.inner_text() or "").strip()
    except Exception:
        after_txt = ""
    if not after_txt or "选择合集" in after_txt or target_norm not in _norm_label(after_txt):
        return f"已点击合集「{target}」，但界面回显异常（当前显示：{after_txt or '空'}）"
    log.info("[channels_publish] 已关联视频号合集: %s", after_txt)
    return ""


async def _drama_content(dialog):
    """有些弹窗只有外壳在主页面；仅进入弹窗内部可见且包含剧集控件的 iframe。"""
    try:
        frames = dialog.locator('iframe').filter(visible=True)
        cnt = min(await frames.count(), 6)
    except Exception:
        return dialog
    for idx in range(cnt):
        try:
            scope = frames.nth(idx).content_frame
            if await scope.locator(
                f'{_DRAMA_ROWS}, {_DRAMA_SEARCH}, {_DRAMA_MARKERS}, .drama-table-wrap, '
                '.primary-loading, .ant-spin-spinning, .loading, '
                '.non-text, .ant-empty-description, .empty-text'
            ).filter(visible=True).count():
                return scope
        except Exception:
            continue
    return dialog


async def _is_excluded_drama_field(cand) -> bool:
    """排除 AntD 下拉筛选框、翻页跳转框与只读/数字输入，避免干扰剧集搜索框定位。"""
    try:
        return bool(
            await cand.evaluate(
                """(el) => {
                    const role = (el.getAttribute('role') || '').toLowerCase();
                    if (role === 'combobox') return true;
                    if ((el.getAttribute('aria-haspopup') || '').toLowerCase() === 'listbox') return true;
                    if ((el.getAttribute('inputmode') || '').toLowerCase() === 'numeric') return true;
                    if (el.readOnly || el.hasAttribute('readonly')) return true;
                    let cur = el;
                    while (cur && cur.nodeType === 1) {
                        const cls = String(cur.className || '').toLowerCase();
                        if (cls.includes('ant-select') || cls.includes('pagination')) return true;
                        cur = cur.parentElement;
                    }
                    return false;
                }"""
            )
        )
    except Exception:
        return True


async def _pick_unique_drama_field(scope, selector: str):
    """在指定层级选择器中选取唯一可见可编辑的剧集搜索框；返回 (locator, should_abort)。"""
    try:
        fields = scope.locator(selector).filter(visible=True)
        cnt = min(await fields.count(), 12)
    except Exception:
        return None, True
    chosen = None
    for idx in range(cnt):
        cand = fields.nth(idx)
        try:
            if not await _is_box_visible(cand) or not await cand.is_editable(timeout=500):
                continue
        except Exception:
            # 弹窗重绘，等下一轮重新定位，避免向已换位的候选框输入。
            return None, True
        if await _is_excluded_drama_field(cand):
            continue
        if chosen is not None:
            return None, True
        chosen = cand
    return chosen, False


async def _summarize_drama_fields(scope) -> str:
    """超时诊断时输出可见输入框的脱敏元信息（不含输入值），便于排查新版 DOM。"""
    try:
        fields = scope.locator(_DRAMA_FIELDS).filter(visible=True)
        cnt = min(await fields.count(), 6)
    except Exception:
        return ""
    items: list[str] = []
    for idx in range(cnt):
        try:
            meta = await fields.nth(idx).evaluate(
                """(el) => {
                    const tag = (el.tagName || '').toLowerCase();
                    const type = el.getAttribute('type') || '';
                    const role = el.getAttribute('role') || '';
                    const ph = (el.getAttribute('placeholder') || el.getAttribute('data-placeholder') || '').slice(0, 24);
                    const cls = String(el.className || '').trim().replace(/\\s+/g, '.').slice(0, 40);
                    return `${tag}[type=${type},role=${role},ph=${ph},cls=${cls}]`;
                }"""
            )
            if meta:
                items.append(str(meta))
        except Exception:
            continue
    return "; ".join(items)


async def _search_drama(page, scope, target: str) -> bool:
    """按优先级定位剧集弹窗搜索框并输入剧名，排除 AntD 下拉筛选、隐藏副本与翻页输入框。"""
    tiers = [_DRAMA_SEARCH_PRIMARY, _DRAMA_SEARCH]
    if await scope.locator(_DRAMA_MARKERS).filter(visible=True).count():
        tiers.append(_DRAMA_SEARCH_UNLABELED)

    field = None
    for sel in tiers:
        cand, abort = await _pick_unique_drama_field(scope, sel)
        if cand is not None:
            field = cand
            break
        if abort:
            return False
    if field is None:
        return False

    await DEFAULT_HUMAN_ENGINE.type_text(field, target, page=page, clear=True, timeout=4000)
    search_btn = scope.get_by_role("button", name="搜索", exact=True).filter(visible=True).first
    if not await search_btn.count():
        search_btn = scope.locator(
            '.search-wrap .search-icon, .weui-desktop-search__submit-btn, '
            '.ant-input-search-button, .weui-desktop-form__input-append-in .weui-desktop-icon-search'
        ).filter(visible=True).first
    if await _is_box_visible(search_btn) and not await _component_disabled(search_btn):
        await DEFAULT_HUMAN_ENGINE.click_locator(search_btn, page=page, timeout=2500)
    await human_wait(page, 1100)  # 输入防抖
    return True


async def _component_disabled(item) -> bool:
    classes = str(await item.get_attribute("class") or "").lower()
    return (
        "disabled" in classes or "disable-cursor" in classes
        or await item.get_attribute("aria-disabled") == "true"
        or await item.get_attribute("disabled") is not None
        or not await item.is_enabled()
    )


async def _next_component_page(dialog):
    nxt = dialog.locator(_COMPONENT_NEXT).filter(visible=True).first
    if await _is_box_visible(nxt) and not await _component_disabled(nxt):
        return nxt
    return None


async def _match_drama_row(rows, target: str, menu_text: str):
    """同时支持短剧表格和无搜索框的剧集列表。按逻辑行去重固定列克隆，只认完整剧名。"""
    target_norm = _norm_label(target)
    has_text_q = re.sub(r"\s+", " ", target.replace("\u3000", " ")).strip()
    matching = rows.filter(has_text=has_text_q)
    logical_rows: dict[str, dict[str, Any]] = {}
    band_entries: list[tuple[float, float, bool, str]] = []

    for idx in range(await matching.count()):
        row = matching.nth(idx)
        if not await _is_box_visible(row):
            continue

        title = row.locator('.drama-title, .drama-name').filter(visible=True).first
        if not await title.count():
            title = row.locator('.title, .name').filter(visible=True).first
        if not await title.count():
            alt = row.locator('[class*="title" i], [class*="name" i]').filter(visible=True)
            matched_alt = None
            for a_idx in range(min(await alt.count(), 8)):
                cand_t = alt.nth(a_idx)
                try:
                    if _norm_label(await cand_t.inner_text(timeout=600)) == target_norm:
                        matched_alt = cand_t
                        break
                except Exception:
                    continue
            title = matched_alt if matched_alt is not None else row
        try:
            if _norm_label(await title.inner_text(timeout=1000)) != target_norm:
                continue
        except Exception:
            continue

        # AntD 固定列表格会把同一条记录渲染在主表与固定列两个 <tr> 中：
        # 优先按 data-row-key/data-id 归并；缺失时仅对处于固定列叠加的 <tr> 按同一垂直坐标带归并，
        # 避免把固定列克隆行误判为同名剧目，同时不误合并横向网格卡片。
        try:
            row_meta = await row.evaluate(
                """(el) => ({
                    key: String(el.getAttribute('data-row-key') || el.getAttribute('data-id') || '').trim(),
                    isTr: (el.tagName || '').toUpperCase() === 'TR',
                    inFixed: !!el.closest('.ant-table-fixed-left, .ant-table-fixed-right, [class*="table-fixed" i]'),
                })"""
            )
        except Exception:
            row_meta = {"key": "", "isTr": False, "inFixed": False}
        row_key = str(row_meta.get("key") or "").strip()
        is_tr = bool(row_meta.get("isTr"))
        in_fixed = bool(row_meta.get("inFixed"))
        if row_key:
            logical_key = f"key:{row_key}"
        else:
            box = await row.bounding_box()
            logical_key = ""
            if box and is_tr:
                ry, rh = float(box.get("y", 0.0)), float(box.get("height", 0.0))
                for py, ph, pfixed, pkey in band_entries:
                    if (in_fixed or pfixed) and abs(py - ry) <= 6.0 and abs(ph - rh) <= 6.0:
                        logical_key = pkey
                        break
                if not logical_key:
                    logical_key = f"row:{idx}"
                    band_entries.append((ry, rh, in_fixed, logical_key))
            else:
                logical_key = f"row:{idx}"

        entry = logical_rows.setdefault(
            logical_key,
            {"target": None, "prefer": False, "disabled": False, "disabled_reason": ""},
        )
        reason = row.locator('.drama-unusable_reason').filter(visible=True).first
        if await reason.count():
            entry["disabled"] = True
            reason_txt = (await reason.inner_text()).strip()
            if reason_txt:
                entry["disabled_reason"] = reason_txt
            elif not entry["disabled_reason"]:
                entry["disabled_reason"] = "当前状态不可挂载"
            continue
        if await _component_disabled(row):
            entry["disabled"] = True
            entry["disabled_reason"] = entry["disabled_reason"] or "当前状态不可挂载"
            continue

        cell = row.locator('.drama-info-cell').filter(visible=True).first
        click_el = cell if await cell.count() else title
        is_preferred = (await cell.count() > 0) and not in_fixed
        if entry["target"] is None or (is_preferred and not entry["prefer"]):
            entry["target"] = click_el
            entry["prefer"] = is_preferred

    usable = [
        e["target"]
        for e in logical_rows.values()
        if not e["disabled"] and e["target"] is not None
    ]
    if len(usable) > 1:
        return None, f"「{menu_text}」中有多个同名剧目「{target}」，请手动核对"
    if len(usable) == 1:
        return usable[0], ""
    disabled_reasons = [
        e["disabled_reason"]
        for e in logical_rows.values()
        if e["disabled"] and e["disabled_reason"]
    ]
    if disabled_reasons:
        return None, f"在「{menu_text}」找到「{target}」，但当前不可挂载：{disabled_reasons[0]}"
    return None, ""


async def _select_drama_in_dialog(page, dialog, link_target: str, menu_text: str) -> str:
    """等待弹窗内容就绪，支持搜索式表格和直接选择式分页列表。"""
    target = link_target.strip()
    loop = asyncio.get_running_loop()
    started_at = loop.time()
    deadline = started_at + 10
    searched = False
    searched_at = 0.0
    pre_search_rows = None
    page_num = 1
    previous_rows = None
    while True:
        if dialog is not None:
            scope = await _drama_content(dialog)
            loading = scope.locator('.primary-loading, .ant-spin-spinning, .loading').filter(visible=True)
            rows = scope.locator(_DRAMA_ROWS).filter(visible=True)
            if not searched:
                pre_snapshot = None
                try:
                    if await rows.count():
                        pre_snapshot = await rows.all_inner_texts()
                except Exception:
                    pre_snapshot = None
                if await _search_drama(page, scope, target):
                    searched = True
                    searched_at = loop.time()
                    pre_search_rows = pre_snapshot
                    page_num, previous_rows = 1, None
                    deadline = loop.time() + 12

            if not await loading.count() and await rows.count():
                chosen, err = await _match_drama_row(rows, target, menu_text)
                if err:
                    return err
                if chosen is not None:
                    await DEFAULT_HUMAN_ENGINE.click_locator(chosen, page=page, timeout=4000)
                    await human_wait(page, 500)
                    return ""

                nxt = await _next_component_page(scope) if page_num < 5 else None
                if nxt is not None:
                    try:
                        current = await rows.all_inner_texts()
                    except Exception:
                        current = []
                    # 搜索后若仍展示搜索前旧行（慢请求尚未刷新且无 loading 遮罩），暂不误点下一页；
                    # 首次加载尚未发现搜索框时，也短暂等待避免抢先翻页。
                    wait_search_settle = (
                        searched
                        and pre_search_rows is not None
                        and current == pre_search_rows
                        and (loop.time() - searched_at) < 3.5
                    )
                    wait_search_mount = (
                        not searched
                        and page_num == 1
                        and (loop.time() - started_at) < 1.5
                    )
                    # 翻页后旧列表可能暂留，内容变化前不要重复点下一页。
                    if not wait_search_settle and not wait_search_mount and current and current != previous_rows:
                        previous_rows = current
                        await DEFAULT_HUMAN_ENGINE.click_locator(nxt, page=page, timeout=3000)
                        page_num += 1
                        await human_wait(page, 700)
                        deadline = loop.time() + 8

        if loop.time() >= deadline:
            if dialog is None:
                return f"「{menu_text}」选择弹窗已消失，请重新确认挂载状态"
            if await loading.count():
                return f"「{menu_text}」剧目列表加载超时"
            if await scope.locator('.non-text, .ant-empty-description, .empty-text').filter(visible=True).count():
                return f"「{menu_text}」列表为空，未找到「{target}」"
            if await rows.count():
                return f"未在「{menu_text}」中找到可挂载的同名剧目「{target}」，请核对完整剧名及账号授权"
            field_count = await scope.locator(_DRAMA_FIELDS).filter(visible=True).count()
            field_diag = await _summarize_drama_fields(scope)
            log.warning(
                "[channels_publish/drama-dialog] frames=%d visible_fields=%d searched=%s page=%d rows=0 fields=[%s]",
                len(page.frames), field_count, searched, page_num, field_diag,
            )
            if searched:
                return f"「{menu_text}」搜索后未显示剧目列表，请检查弹窗加载状态"
            return f"已打开「{menu_text}」选择弹窗，但未找到可用的搜索框或剧目列表"
        await human_wait(page, 350)
        # Wujie 在弹窗打开后可能重新挂载组件，每轮重新定位，避免始终停留在外层提示。
        dialog, _ = await _find_visible_component_dialog(page, drama=True)


async def _confirm_drama_selection(page, dialog) -> bool:
    """部分弹窗点剧目即关闭，另一些需要等底部按钮可用后再确认。"""
    inner = await _drama_content(dialog)
    scopes = (inner, dialog) if inner is not dialog else (dialog,)
    for scope in scopes:
        btn = scope.locator(
            ':is(.dialog-footer, .weui-desktop-dialog__ft, .ant-modal-footer) button'
        ).filter(visible=True, has_text=re.compile(r"^\s*(添加|确定|确认)\s*$")).first
        if await _is_box_visible(btn) and not await _component_disabled(btn):
            await DEFAULT_HUMAN_ENGINE.click_locator(btn, page=page, timeout=3500)
            return True
    return False


async def _select_paid_list_in_dialog(page, dialog, link_target: str, menu_text: str) -> str:
    """在 CourseDialog / FinderDramaDialog 弹窗中按名称选择付费合集·课程或剧集。"""
    target = str(link_target or "").strip()
    target_norm = _norm_label(target)

    for page_idx in range(5):
        for _ in range(20):
            loading = dialog.locator('.primary-loading').first
            if not (await loading.count() and await _is_box_visible(loading)):
                break
            await human_wait(page, 400)

        items = dialog.locator('.dialog-body .list .item')
        cnt = min(await items.count(), 50)
        partial: list[tuple[str, Any]] = []
        for idx in range(cnt):
            cand = items.nth(idx)
            if not await _is_box_visible(cand):
                continue
            title_el = cand.locator('.title').first
            raw_title = str((await title_el.inner_text()) if await title_el.count() else (await cand.inner_text()) or "").strip()
            if not raw_title:
                continue
            norm_title = _norm_label(raw_title)
            if norm_title == target_norm:
                await DEFAULT_HUMAN_ENGINE.click_locator(cand, page=page, timeout=4000)
                await human_wait(page, 800)
                return ""
            if target_norm in norm_title:
                partial.append((raw_title, cand))

        if len(partial) == 1:
            await DEFAULT_HUMAN_ENGINE.click_locator(partial[0][1], page=page, timeout=4000)
            await human_wait(page, 800)
            return ""
        if len(partial) > 1:
            names = "、".join(t for t, _ in partial[:5])
            return f"「{target}」匹配到多个{menu_text}（{names}），请填写更精确名称"

        next_btn = await _next_component_page(dialog) if page_idx < 4 else None
        if next_btn is None:
            break
        await DEFAULT_HUMAN_ENGINE.click_locator(next_btn, page=page, timeout=3000)
        await human_wait(page, 700)

    return f"未在「{menu_text}」列表中找到「{target}」（仅可选择已上架的付费合集）"


async def _select_miniapp_in_dialog(
    page, dialog, link_target: str, link_miniapp_name: str = ""
) -> str:
    """在 MiniAppPathConfig 弹窗中选择已绑定的小程序服务路径并点确定。"""
    target = str(link_target or "").strip()
    target_norm = _norm_label(target)
    app_hint = str(link_miniapp_name or "").strip()
    app_hint_norm = _norm_label(app_hint)

    cfg_root = dialog.locator('.mini-app-path-config').first
    if not (await cfg_root.count() and await _is_box_visible(cfg_root)):
        cfg_root = dialog

    async def _wait_no_loading():
        for _ in range(20):
            loading = cfg_root.locator('.primary-loading').first
            if not (await loading.count() and await _is_box_visible(loading)):
                break
            await human_wait(page, 400)

    await _wait_no_loading()

    async def _match_path_items(scope, *, filter_app: bool = False):
        items = scope.locator('.path-item')
        cnt = min(await items.count(), 60)
        exact_hits = []
        partial_hits = []
        for idx in range(cnt):
            cand = items.nth(idx)
            if not await _is_box_visible(cand):
                continue
            full_txt = str(await cand.inner_text() or "").strip()
            if not full_txt:
                continue
            if filter_app and app_hint_norm:
                app_el = cand.locator('.miniapp-name').first
                app_txt = str(await app_el.inner_text() or "").strip() if await app_el.count() else ""
                if app_hint_norm not in _norm_label(app_txt or full_txt):
                    continue
            name_el = cand.locator('.path-name').first
            path_name = str(await name_el.inner_text() or "").strip() if await name_el.count() else ""
            sub_vals = []
            subs = cand.locator('.path-sub__value')
            for s_idx in range(min(await subs.count(), 6)):
                try:
                    sub_vals.append(str(await subs.nth(s_idx).inner_text() or "").strip())
                except Exception:
                    continue
            fields = [path_name, *sub_vals]
            label = path_name or (sub_vals[1] if len(sub_vals) > 1 else full_txt[:40])
            if any(_norm_label(f) == target_norm for f in fields if f):
                exact_hits.append((label, cand))
            elif target_norm in _norm_label(full_txt):
                partial_hits.append((label, cand))
        return exact_hits, partial_hits

    chosen_item = None
    # 1) 若指定了小程序名称，优先在左侧勾选对应小程序再于右侧路径列表匹配
    if app_hint_norm:
        apps = cfg_root.locator('.left-panel .app-item')
        for idx in range(min(await apps.count(), 50)):
            app_el = apps.nth(idx)
            if not await _is_box_visible(app_el):
                continue
            aname = str(await app_el.locator('.app-name').first.inner_text() or "").strip()
            if app_hint_norm == _norm_label(aname) or app_hint_norm in _norm_label(aname):
                await DEFAULT_HUMAN_ENGINE.click_locator(app_el, page=page, timeout=3500)
                await human_wait(page, 700)
                await _wait_no_loading()
                right = cfg_root.locator('.right-panel').first
                ex, pa = await _match_path_items(right, filter_app=False)
                if ex:
                    chosen_item = ex[0][1]
                elif len(pa) == 1:
                    chosen_item = pa[0][1]
                elif len(pa) > 1:
                    names = "、".join(t for t, _ in pa[:5])
                    return f"小程序「{aname}」下「{target}」匹配到多个服务路径（{names}），请填写更精确的服务名/备注/路径"
                break

    # 2) 使用顶部搜索框检索（支持按服务名称、链接、备注跨小程序搜索）
    if chosen_item is None:
        search_inp = cfg_root.locator('.search-inner input, input[placeholder*="搜索服务名称"]').first
        if await search_inp.count() and await _is_box_visible(search_inp):
            await DEFAULT_HUMAN_ENGINE.type_text(search_inp, target, page=page, clear=True, timeout=4000)
            search_btn = cfg_root.locator('.search-icon').first
            if await search_btn.count() and await _is_box_visible(search_btn):
                try:
                    await DEFAULT_HUMAN_ENGINE.click_locator(search_btn, page=page, timeout=2500)
                except Exception:
                    pass
            await human_wait(page, 1000)
            await _wait_no_loading()
            panel = cfg_root.locator('.search-panel').first
            if await panel.count() and await _is_box_visible(panel):
                ex, pa = await _match_path_items(panel, filter_app=bool(app_hint_norm))
                if ex:
                    chosen_item = ex[0][1]
                elif len(pa) == 1:
                    chosen_item = pa[0][1]
                elif len(pa) > 1:
                    names = "、".join(t for t, _ in pa[:5])
                    return f"小程序服务路径「{target}」匹配到多项（{names}），请补充「小程序名称」或填写精确服务路径/备注"

    if chosen_item is None:
        hint_part = f"（小程序：{app_hint}）" if app_hint else ""
        return f"未找到匹配的小程序服务路径「{target}」{hint_part}，请先在视频号助手「小程序服务配置」中绑定对应路径"

    await chosen_item.scroll_into_view_if_needed(timeout=2000)
    await DEFAULT_HUMAN_ENGINE.click_locator(chosen_item, page=page, timeout=3500)
    await human_wait(page, 450)

    confirm_btn = cfg_root.locator('.dialog-footer button:has-text("确定")').first
    if not (await confirm_btn.count() and await _is_box_visible(confirm_btn)):
        return "已选中目标小程序路径，但未找到弹窗「确定」按钮"
    if not await confirm_btn.is_enabled():
        return "已点击目标小程序路径，但「确定」按钮仍不可用"
    await DEFAULT_HUMAN_ENGINE.click_locator(confirm_btn, page=page, timeout=3500)
    await human_wait(page, 800)
    return ""


async def _apply_channels_link(
    page,
    link_type: str,
    link_target: str,
    *,
    link_miniapp_name: str = "",
    on_stage=None,
) -> str:
    """挂载视频号「链接」（视频号剧集 / 小程序短剧 / 小程序 / 付费合集 / 公众号文章 / 红包封面）。"""
    if not link_type or link_type == "none":
        return ""
    meta = CHANNELS_LINK_TYPES.get(link_type)
    if not meta or not meta.get("menu_text"):
        return f"不支持的视频号链接类型: {link_type}"
    menu_text = str(meta["menu_text"])
    target = str(link_target or "").strip()
    if not target:
        return f"视频号挂载「{menu_text}」缺少目标名称或链接"

    await _notify_stage(on_stage, f"正在挂载视频号「{menu_text}」…")
    link_item, _frame = await _find_channels_link_form_item(page)
    if link_item is None:
        return "发布页未找到「链接」挂载控件（请确认处于视频号发布表单页）"

    display = link_item.locator('.post-link-wrap .link-display-wrap').first
    if not (await display.count() and await _is_box_visible(display)):
        return "发布页「链接」下拉触发区不可见"
    try:
        await display.scroll_into_view_if_needed(timeout=2000)
    except Exception:
        pass
    await DEFAULT_HUMAN_ENGINE.click_locator(display, page=page, timeout=4000)
    await human_wait(page, 600)

    opts_box = link_item.locator('.post-link-wrap .link-list-options').first
    if not (await opts_box.count() and await _is_box_visible(opts_box)):
        return "未能展开视频号「链接」类型下拉菜单"

    option_els = opts_box.locator('.link-option-item')
    opt_cnt = min(await option_els.count(), 30)
    available_names: list[str] = []
    matched_opt = None
    disabled_tip = ""
    for idx in range(opt_cnt):
        cand = option_els.nth(idx)
        if not await _is_box_visible(cand):
            continue
        title_span = cand.locator('.title-wrap span').first
        opt_name = str(
            (await title_span.inner_text()) if await title_span.count() else (await cand.inner_text()) or ""
        ).strip()
        if not opt_name:
            continue
        available_names.append(opt_name)
        if opt_name == menu_text or _norm_label(opt_name) == _norm_label(menu_text):
            matched_opt = cand
            cls = str(await cand.get_attribute("class") or "")
            if "disable-cursor" in cls:
                tip_el = cand.locator('.disable-text').last
                disabled_tip = str(await tip_el.inner_text() or "").strip() if await tip_el.count() else "当前不可用"
            break

    if matched_opt is None:
        try:
            await page.keyboard.press("Escape")
        except Exception:
            pass
        avail_str = "、".join(available_names) if available_names else "无可用项"
        return (
            f"当前视频号账号未开放「{menu_text}」挂载入口"
            f"（当前账号仅可见：{avail_str}；请确认账号资质与授权）"
        )
    if disabled_tip:
        try:
            await page.keyboard.press("Escape")
        except Exception:
            pass
        return f"视频号「{menu_text}」当前不可挂载：{disabled_tip}"

    await DEFAULT_HUMAN_ENGINE.click_locator(matched_opt, page=page, timeout=4000)
    await human_wait(page, 700)

    kind = meta["kind"]
    if kind == "http_url":
        inp = link_item.locator('.link-input-wrap input').first
        for _ in range(10):
            if await inp.count() and await _is_box_visible(inp):
                break
            await human_wait(page, 300)
        if not (await inp.count() and await _is_box_visible(inp)):
            return f"已选择「{menu_text}」，但未出现链接输入框"
        await DEFAULT_HUMAN_ENGINE.type_text(inp, target, page=page, clear=True, timeout=4000)
        await human_wait(page, 1400)
        # 等待链接解析完成
        for _ in range(16):
            parsing = link_item.locator('.link-input-wrap .loading').first
            if not (await parsing.count() and await _is_box_visible(parsing)):
                break
            await human_wait(page, 500)
        err_el = link_item.locator('.link-input-wrap .error-link').first
        if await err_el.count() and await _is_box_visible(err_el):
            err_msg = str(await err_el.inner_text() or "").strip()
            if err_msg:
                return f"视频号「{menu_text}」链接校验失败：{err_msg}"
        try:
            val_now = str(await inp.input_value() or "").strip()
        except Exception:
            val_now = ""
        if target not in val_now:
            return f"视频号「{menu_text}」链接填写未生效"
        log.info("[channels_publish] 已挂载视频号%s链接", menu_text)
        return ""

    # 组件弹窗类型（视频号剧集 / 小程序短剧 / 小程序 / 付费合集）
    drama = kind == "drama"
    choose_btn = link_item.locator('.post-component-choose-wrap').filter(visible=True).first
    clicked_choose = False
    for _ in range(20):
        dialog, _ = await _find_visible_component_dialog(page, drama=drama)
        if dialog is not None:
            break
        if not clicked_choose and await _is_box_visible(choose_btn):
            await DEFAULT_HUMAN_ENGINE.click_locator(choose_btn, page=page, timeout=4000)
            clicked_choose = True
        await human_wait(page, 400)
    if dialog is None:
        if not clicked_choose:
            return f"已选择「{menu_text}」，但未出现组件选择入口"
        return f"已点击「{menu_text}」选择入口，但未打开关联弹窗"

    try:
        if drama:
            sel_err = await _select_drama_in_dialog(page, dialog, target, menu_text)
        elif kind == "paid_list":
            sel_err = await _select_paid_list_in_dialog(page, dialog, target, menu_text)
        elif kind == "miniapp":
            sel_err = await _select_miniapp_in_dialog(
                page, dialog, target, link_miniapp_name=link_miniapp_name
            )
        else:
            sel_err = f"未实现的链接组件类型: {kind}"
        if sel_err:
            await _close_active_component_dialog(page, drama=drama)
            return sel_err

        # 弹窗关闭和链接栏回显可能异步发生，合集名称或旧链接不代表剧集挂载成功。
        echo_el = choose_btn.locator('.choose-content .name').filter(visible=True).first
        echo_txt = ""
        confirmed = False
        still_open = None
        for _ in range(16):
            still_open, _ = await _find_visible_component_dialog(page, drama=drama)
            if still_open is not None:
                if drama and not confirmed:
                    confirmed = await _confirm_drama_selection(page, still_open)
            elif await _is_box_visible(echo_el):
                echo_txt = str(await echo_el.inner_text(timeout=1000) or "").strip()
                if echo_txt and (not drama or _norm_label(echo_txt) == _norm_label(target)):
                    log.info("[channels_publish] 已挂载视频号「%s」: %s", menu_text, echo_txt)
                    return ""
            await human_wait(page, 350)
    except Exception as exc:
        await _close_active_component_dialog(page, drama=drama)
        return f"选择视频号「{menu_text}」异常: {exc!r}"

    if still_open is not None:
        await _close_active_component_dialog(page, drama=drama)
        return f"已点击「{menu_text}」目标项，但弹窗未关闭，请检查是否挂载成功"
    if echo_txt:
        return f"「{menu_text}」回显剧名「{echo_txt}」与目标「{target}」不一致"
    return f"已选择「{menu_text}」，但表单未回显已关联名称，无法确认挂载成功"


async def _apply_channels_activity(page, activity_name: str, on_stage=None) -> str:
    """关联视频号「活动」并校验回显；成功返回空串，失败返回原因。"""
    target = str(activity_name or "").strip()
    if not target:
        return ""
    await _notify_stage(on_stage, f"正在关联视频号活动「{target}」…")
    wrap, frame = await _find_visible_in_frames(page, ('.post-activity-wrap',))
    if wrap is None or frame is None:
        return "发布页未找到「活动」选择控件"
    display = wrap.locator('.activity-display').first
    if not (await display.count() and await _is_box_visible(display)):
        return "发布页「活动」控件当前不可见"
    try:
        await display.scroll_into_view_if_needed(timeout=2000)
    except Exception:
        pass
    await DEFAULT_HUMAN_ENGINE.click_locator(display, page=page, timeout=4000)
    await human_wait(page, 600)

    inp = wrap.locator('input[placeholder*="搜索活动"], .search-input input').first
    if not (await inp.count() and await _is_box_visible(inp)):
        return "已展开「活动」下拉，但未找到搜索输入框"
    await DEFAULT_HUMAN_ENGINE.type_text(inp, target, page=page, clear=True, timeout=4000)
    await human_wait(page, 1200)
    for _ in range(16):
        loading = wrap.locator('.search-loading').first
        if not (await loading.count() and await _is_box_visible(loading)):
            break
        await human_wait(page, 400)

    target_norm = _norm_label(target)
    items = wrap.locator('.common-option-list-wrap .option-item')
    cnt = min(await items.count(), 40)
    exact_hit = None
    partial_hits = []
    for idx in range(cnt):
        cand = items.nth(idx)
        if not await _is_box_visible(cand):
            continue
        name_el = cand.locator('.name').first
        raw_name = str((await name_el.inner_text()) if await name_el.count() else (await cand.inner_text()) or "").strip()
        if not raw_name or raw_name == "不参与活动":
            continue
        norm_name = _norm_label(raw_name)
        if norm_name == target_norm:
            exact_hit = cand
            break
        if target_norm in norm_name:
            partial_hits.append((raw_name, cand))

    chosen = exact_hit or (partial_hits[0][1] if len(partial_hits) == 1 else None)
    if chosen is None:
        try:
            await page.keyboard.press("Escape")
        except Exception:
            pass
        if len(partial_hits) > 1:
            names = "、".join(t for t, _ in partial_hits[:5])
            return f"活动「{target}」匹配到多项（{names}），请填写更精确的活动名"
        return f"未搜索到视频号活动「{target}」"

    await DEFAULT_HUMAN_ENGINE.click_locator(chosen, page=page, timeout=4000)
    await human_wait(page, 600)
    echo_el = wrap.locator('.activity-display .activity-name').first
    echo_txt = str(await echo_el.inner_text() or "").strip() if await echo_el.count() else ""
    if not echo_txt:
        return f"已点击活动「{target}」，但界面未回显已选活动"
    log.info("[channels_publish] 已关联视频号活动: %s", echo_txt)
    return ""


async def _apply_channels_original(page, on_stage=None) -> str:
    """勾选视频号「声明原创」并确认条款弹窗；成功返回空串，失败返回原因。"""
    await _notify_stage(on_stage, "正在勾选视频号「声明原创」…")
    box, frame = await _find_visible_in_frames(page, ('.declare-original-checkbox',))
    if box is None or frame is None:
        return "当前视频号账号或当前作品未显示「声明原创」选项"

    try:
        if await box.locator('.ant-checkbox-checked, input:checked').count() > 0:
            return ""
        if await box.locator('.ant-checkbox-disabled, input[disabled]').count() > 0:
            reason = str(await box.inner_text() or "").strip()
            return f"当前作品不可声明原创：{reason or '选项已禁用'}"
    except Exception:
        pass

    try:
        await box.scroll_into_view_if_needed(timeout=2000)
    except Exception:
        pass
    await DEFAULT_HUMAN_ENGINE.click_locator(box, page=page, timeout=4000)
    await human_wait(page, 900)

    # 若弹出原创声明须知/条款确认窗，勾选协议并点「声明原创」
    dlg = None
    for fr in page.frames:
        for sel in (
            '.declare-original-dialog',
            '.weui-desktop-dialog__wrp:not([style*="display: none"]) .weui-desktop-dialog',
            'div.weui-desktop-dialog',
        ):
            loc = fr.locator(sel)
            for idx in range(min(await loc.count(), 8) - 1, -1, -1):
                cand = loc.nth(idx)
                if not await _is_box_visible(cand):
                    continue
                txt = str(await cand.inner_text() or "")
                if "原创声明" in txt or "原创权益" in txt or "使用条款" in txt:
                    dlg = cand
                    break
            if dlg is not None:
                break
        if dlg is not None:
            break

    if dlg is not None:
        for proto_sel in ('.protocol-text', '.dialog-checkbox', 'input[type="checkbox"]'):
            proto = dlg.locator(proto_sel).first
            if await proto.count() and await _is_box_visible(proto):
                try:
                    if await dlg.locator('.ant-checkbox-checked, input:checked').count() == 0:
                        await DEFAULT_HUMAN_ENGINE.click_locator(proto, page=page, timeout=3000)
                        await human_wait(page, 400)
                except Exception:
                    pass
                break
        confirm = dlg.locator('button.weui-desktop-btn_primary:has-text("声明原创"), button:has-text("声明原创")').first
        if not (await confirm.count() and await _is_box_visible(confirm)):
            return "已打开原创声明条款弹窗，但未找到确认按钮"
        await DEFAULT_HUMAN_ENGINE.click_locator(confirm, page=page, timeout=3500)
        await human_wait(page, 700)

    if await box.locator('.ant-checkbox-checked, input:checked').count() == 0:
        return "未能确认「声明原创」勾选状态"
    log.info("[channels_publish] 已勾选视频号声明原创")
    return ""


async def _apply_channels_mark_tag(page, mark_tag: str, on_stage=None) -> str:
    """设置视频号「视频标注」（如含AI生成内容、虚构剧情等）并校验回显。"""
    target = str(mark_tag or "").strip()
    if not target:
        return ""
    await _notify_stage(on_stage, f"正在设置视频标注「{target}」…")
    select_box, frame = await _find_visible_in_frames(
        page, ('.post-with-mark-tag .mark-tag-select',)
    )
    if select_box is None or frame is None:
        return "发布页未找到「视频标注」控件"

    try:
        await select_box.scroll_into_view_if_needed(timeout=2000)
    except Exception:
        pass
    await DEFAULT_HUMAN_ENGINE.click_locator(select_box, page=page, timeout=4000)
    await human_wait(page, 600)

    opts_box = select_box.locator('.mark-tag-options').first
    if not (await opts_box.count() and await _is_box_visible(opts_box)):
        return "未能展开「视频标注」下拉选项"

    target_norm = _norm_label(target)
    options = opts_box.locator('.mark-tag-option')
    matched = None
    for idx in range(min(await options.count(), 20)):
        cand = options.nth(idx)
        if not await _is_box_visible(cand):
            continue
        main_el = cand.locator('.option-main').first
        txt = str((await main_el.inner_text()) if await main_el.count() else (await cand.inner_text()) or "").strip()
        if _norm_label(txt) == target_norm:
            matched = cand
            break
    if matched is None:
        try:
            await page.keyboard.press("Escape")
        except Exception:
            pass
        return f"未在视频标注列表中找到「{target}」"

    await DEFAULT_HUMAN_ENGINE.click_locator(matched, page=page, timeout=4000)
    await human_wait(page, 600)
    val_el = select_box.locator('.select-display .select-value').first
    echo_txt = str(await val_el.inner_text() or "").strip() if await val_el.count() else ""
    if _norm_label(echo_txt) != target_norm:
        return f"已选择视频标注「{target}」，但回显异常（当前显示：{echo_txt or '空'}）"
    log.info("[channels_publish] 已设置视频号视频标注: %s", echo_txt)
    return ""


async def _apply_channels_options(
    page,
    opts: dict[str, Any],
    *,
    media_type: str,
    on_stage=None,
) -> list[str]:
    """按顺序应用视频号合集、链接挂载、活动、原创声明与视频标注，返回失败原因列表。"""
    errors: list[str] = []
    collection_name = str(opts.get("collection_name") or "").strip()
    link_type = str(opts.get("link_type") or "none").strip()
    link_target = str(opts.get("link_target") or "").strip()
    link_miniapp_name = str(opts.get("link_miniapp_name") or "").strip()
    activity_name = str(opts.get("activity_name") or "").strip()
    declare_original = bool(opts.get("declare_original"))
    mark_tag = str(opts.get("mark_tag") or "").strip()

    if collection_name:
        err = await _apply_channels_collection(page, collection_name, on_stage=on_stage)
        if err:
            errors.append(err)
            if opts.get("mount_strict", True):
                return errors

    if link_type != "none" and link_target:
        err = await _apply_channels_link(
            page,
            link_type,
            link_target,
            link_miniapp_name=link_miniapp_name,
            on_stage=on_stage,
        )
        if err:
            errors.append(err)
            if opts.get("mount_strict", True):
                return errors

    if activity_name:
        err = await _apply_channels_activity(page, activity_name, on_stage=on_stage)
        if err:
            errors.append(err)
            if opts.get("mount_strict", True):
                return errors

    if declare_original and media_type == "video":
        err = await _apply_channels_original(page, on_stage=on_stage)
        if err:
            errors.append(err)
            if opts.get("mount_strict", True):
                return errors

    if mark_tag and media_type == "video":
        err = await _apply_channels_mark_tag(page, mark_tag, on_stage=on_stage)
        if err:
            errors.append(err)
            if opts.get("mount_strict", True):
                return errors

    return errors


async def _fill_first(page, selectors, text, timeout=2500) -> bool:
    return bool(await human_fill_first(page, selectors, text, clear=True, timeout=timeout))


async def _click_first(page, selectors, timeout=3000) -> bool:
    return await human_click_first(page, selectors, timeout=timeout)


async def _click_in_frames(page, selectors, timeout=4000) -> bool:
    """在主页面 + 所有子 frame(micro/content iframe)里点第一个命中的可见元素。
    视频号发布 UI 在 iframe 里,普通 page.click 点不到,必须遍历 frames。"""
    for frame in page.frames:
        for sel in selectors:
            try:
                loc = frame.locator(sel)
                count = min(await loc.count(), 8)
                for idx in range(count):
                    cand = loc.nth(idx)
                    try:
                        if await cand.is_visible():
                            await DEFAULT_HUMAN_ENGINE.click_locator(
                                cand, page=page, timeout=timeout
                            )
                            return True
                    except Exception:
                        continue
            except Exception:
                continue
    return False


async def _set_location(page, location: str):
    """设置视频号位置 POI(可选,best-effort)。任何一步失败都只记日志、跳过,不影响发布。
    流程:点开位置控件 -> 输入搜索 -> 点第一个结果。选择器需真号校准(见 _POI_*)。"""
    if not location:
        return
    try:
        if not await _click_in_frames(page, _POI_TRIGGER, timeout=3000):
            log.warning("[channels_publish] 未找到位置控件,跳过位置设置")
            return
        await human_wait(page, 1200)
        inp, _fr = await _find_in_frames(page, _POI_INPUT)
        if inp is None:
            log.warning("[channels_publish] 未找到位置搜索框,跳过位置(位置选择器需校准 _POI_INPUT)")
            return
        await DEFAULT_HUMAN_ENGINE.type_text(inp, location, page=page, clear=True, timeout=3000)
        await human_wait(page, 2200)      # 等搜索结果回来
        if not await _click_in_frames(page, _POI_RESULT, timeout=3000):
            log.warning("[channels_publish] 位置「%s」无匹配结果或结果选择器需校准 _POI_RESULT", location)
        else:
            log.info("[channels_publish] 已设置位置: %s", location)
    except Exception as e:
        log.warning("[channels_publish] 设置位置异常(已跳过): %r", e)


async def _find_in_frames(page, selectors):
    """在主页面 + 所有子 frame(wujie iframe)里找第一个命中的定位器。
    Patchright 定位器默认穿透**开放** shadowRoot,但不穿 iframe,故需遍历 page.frames。
    返回 (locator, frame) 或 (None, None)。"""
    for frame in page.frames:                # page.frames[0] 即主 frame
        for sel in selectors:
            try:
                loc = frame.locator(sel).first
                if await loc.count():
                    return loc, frame
            except Exception:
                continue
    return None, None


async def _collect_diag(page, tag: str) -> str:
    """采集发布页真实 DOM 诊断,返回**紧凑单行摘要**(会拼进 UI 错误文案,你不用翻控制台),
    同时打到服务端日志。每个 frame 报:普通/shadow 里的 file input 数、upload 元素数、
    .post-view 数、按钮文案。"""
    parts = []
    try:
        for i, fr in enumerate(page.frames):
            try:
                info = await fr.evaluate("""() => {
                    const q = (s) => document.querySelectorAll(s).length;
                    let sf = 0;
                    const walk = (root) => root.querySelectorAll('*').forEach(el => {
                        if (el.shadowRoot) { sf += el.shadowRoot.querySelectorAll('input[type=file]').length; walk(el.shadowRoot); }
                    });
                    try { walk(document); } catch(e){}
                    const btns = [...document.querySelectorAll('button,[role=button],.weui-desktop-btn')]
                        .map(b => (b.innerText||'').trim()).filter(Boolean).slice(0, 8);
                    const host = (location.host||'') + (location.pathname||'');
                    return `${host} fi=${q('input[type=file]')} sf=${sf} up=${q('[class*=upload]')} pv=${q('.post-view')} btn=[${btns.join('/')}]`;
                }""")
                parts.append(f"f{i}:{info}")
            except Exception:
                parts.append(f"f{i}:eval_err")
    except Exception:
        pass
    summary = " | ".join(parts) or "无 frame 信息"
    log.warning("[channels_publish/%s] %s", tag, summary)
    return summary


async def _any_text_in_frames(page, keywords) -> str:
    for frame in page.frames:
        for keyword in keywords:
            try:
                loc = frame.get_by_text(keyword, exact=False)
                for index in range(await loc.count()):
                    if await loc.nth(index).is_visible():
                        return keyword
            except Exception:
                continue
    return ""


async def _find_enabled_publish_button(page, *, save_as_draft: bool = False):
    """Find a visible and enabled publish or save-draft button across main/child frames."""
    selectors = _DRAFT_BTN if save_as_draft else _PUBLISH_BTN
    for frame in page.frames:
        for sel in selectors:
            try:
                loc = frame.locator(sel)
                for index in range(await loc.count() - 1, -1, -1):
                    cand = loc.nth(index)
                    if not await cand.is_visible():
                        continue
                    txt = ((await cand.inner_text()) or "").strip()
                    if save_as_draft:
                        if "草稿" not in txt or "发表" in txt or "发布" in txt:
                            continue
                    else:
                        if "草稿" in txt:
                            continue
                    disabled_attr = await cand.get_attribute("disabled")
                    aria_disabled = await cand.get_attribute("aria-disabled")
                    classes = str(await cand.get_attribute("class") or "").lower()
                    if (disabled_attr is not None or aria_disabled == "true"
                            or "disabled" in classes):
                        continue
                    try:
                        if not await cand.is_enabled():
                            continue
                    except Exception:
                        pass
                    return cand, frame
            except Exception:
                continue
    return None, None


async def _channels_cover_is_generating(page) -> bool:
    """检查视频号封面区域是否仍处于「生成中」或被竖封面蒙层遮挡（穿透 wujie shadowRoot 与子 frame）。"""
    for frame in page.frames:
        try:
            mask = frame.locator("div.vertical-mask-layer").first
            if await mask.count() and await mask.is_visible():
                return True
        except Exception:
            pass
        try:
            busy = await frame.evaluate(
                """() => {
                    const checkRoot = (root) => {
                        if (!root || !root.querySelectorAll) return false;
                        for (const el of root.querySelectorAll('[class*="cover"]')) {
                            const rect = el.getBoundingClientRect ? el.getBoundingClientRect() : null;
                            if (!rect || rect.width <= 0 || rect.height <= 0) continue;
                            if ((el.innerText || '').includes('生成中')) return true;
                        }
                        for (const el of root.querySelectorAll('*')) {
                            if (el.shadowRoot && checkRoot(el.shadowRoot)) return true;
                        }
                        return false;
                    };
                    return checkRoot(document);
                }"""
            )
            if busy:
                return True
        except Exception:
            pass
    return False


async def _wait_channels_cover_ready(page, *, timeout_seconds: float = 60.0) -> None:
    """等待视频号封面区域「生成中」/蒙层消失，确保封面卡片可点击且已生成完毕。"""
    deadline = asyncio.get_running_loop().time() + max(5.0, float(timeout_seconds))
    while asyncio.get_running_loop().time() < deadline:
        if not await _channels_cover_is_generating(page):
            return
        await human_wait(page, 1500)


async def _dismiss_channels_switch_dialog(page) -> None:
    """关闭偶发遮挡表单的「切换视频号」非强制提示框。"""
    for frame in page.frames:
        for sel in (
            '.changeAccount-dialog button:has-text("取消")',
            '.changeAccount-dialog .weui-desktop-dialog__close-btn',
        ):
            try:
                loc = frame.locator(sel).first
                if await loc.count() and await loc.is_visible():
                    await DEFAULT_HUMAN_ENGINE.click_locator(loc, page=page, timeout=1800)
                    await human_wait(page, 300)
                    return
            except Exception:
                continue


async def _find_channels_cover_dialog(page):
    """跨 frame 查找当前真正可见的视频号封面编辑弹窗，跳过隐藏的 weui-desktop-dialog。"""
    for frame in page.frames:
        for sel in (
            '.weui-desktop-dialog__wrp:not([style*="display: none"]) .weui-desktop-dialog',
            'div.cover-control-wrap',
            'div.weui-desktop-dialog',
        ):
            try:
                loc = frame.locator(sel)
                cnt = min(await loc.count(), 8)
            except Exception:
                continue
            for idx in range(cnt - 1, -1, -1):
                cand = loc.nth(idx)
                try:
                    if not await cand.is_visible():
                        continue
                    txt = str(await cand.inner_text() or "")
                    has_uploader = (
                        await cand.locator('.single-cover-uploader-wrap, div.cover-control-wrap, .cover-set-footer, div.finder-dialog-footer').count() > 0
                    )
                    has_clue = any(k in txt for k in ("封面", "上传封面", "裁剪", "个人主页卡片", "动态封面"))
                    if has_uploader or has_clue:
                        return cand, frame
                except Exception:
                    continue
    return None, None


async def _confirm_channels_crop_dialog(page) -> bool:
    """处理视频号上传自定义封面后可能弹出的「裁剪封面图」二级弹窗。"""
    for frame in page.frames:
        try:
            dialogs = frame.locator('div.weui-desktop-dialog')
            cnt = min(await dialogs.count(), 8)
            for idx in range(cnt - 1, -1, -1):
                dlg = dialogs.nth(idx)
                if not await dlg.is_visible():
                    continue
                txt = str(await dlg.inner_text() or "")
                if "裁剪封面图" not in txt and "裁剪" not in txt:
                    continue
                for bsel in (
                    'div.weui-desktop-dialog__ft button.weui-desktop-btn_primary:has-text("确定")',
                    'div.weui-desktop-dialog__ft button.weui-desktop-btn_primary:has-text("确认")',
                    'div.weui-desktop-dialog__ft button.weui-desktop-btn_primary:has-text("完成")',
                    'button.weui-desktop-btn_primary',
                ):
                    btn = dlg.locator(bsel).first
                    if await btn.count() and await btn.is_visible():
                        await DEFAULT_HUMAN_ENGINE.click_locator(btn, page=page, timeout=3000)
                        await human_wait(page, 900)
                        return True
        except Exception:
            continue
    return False


async def _try_set_channels_cover_input(dialog, frame, upload_path: str) -> bool:
    """在已打开的封面弹窗/所属 frame 中定位非视频 `<input type="file">` 并注入图片。"""
    for scope, sels in (
        (dialog, ('.single-cover-uploader-wrap input[type="file"]', 'div.cover-control-wrap input[type="file"]', 'input[type="file"]')),
        (frame, ('.single-cover-uploader-wrap input[type="file"]', 'div.cover-control-wrap input[type="file"]', '.weui-desktop-dialog__wrp:not([style*="display: none"]) input[type="file"]')),
    ):
        if scope is None:
            continue
        for sel in sels:
            try:
                loc = scope.locator(sel)
                cnt = min(await loc.count(), 8)
                for idx in range(cnt - 1, -1, -1):
                    cand = loc.nth(idx)
                    acc = str(await cand.get_attribute("accept") or "").lower()
                    if any(k in acc for k in ("video", "mp4", "mov", "flv")):
                        continue
                    await cand.set_input_files(upload_path, timeout=10000)
                    return True
            except Exception:
                continue
    return False


async def _click_channels_dialog_confirm(page, dialog, frame) -> bool:
    """点击视频号封面弹窗的「确认/确定/完成」主按钮。"""
    for scope in (dialog, frame):
        if scope is None:
            continue
        for sel in _COVER_CONFIRM_SEL:
            try:
                loc = scope.locator(sel)
                cnt = min(await loc.count(), 6)
                for idx in range(cnt - 1, -1, -1):
                    cand = loc.nth(idx)
                    if not await cand.is_visible():
                        continue
                    cls = str(await cand.get_attribute("class") or "").lower()
                    aria_dis = str(await cand.get_attribute("aria-disabled") or "").lower()
                    dis = await cand.get_attribute("disabled")
                    if dis is not None or aria_dis == "true" or "disabled" in cls:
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


async def _apply_single_channels_cover_slot(
    page,
    upload_path: str,
    trigger_selectors: list[str],
    slot_label: str,
    fc_state: dict,
    flush_fc,
) -> str:
    """打开单个视频号封面槽位弹窗、注入封面图、处理裁剪确认并等待封面生成完毕。"""
    dialog, frame = await _find_channels_cover_dialog(page)

    if dialog is None:
        for round_idx in range(2):
            for fr in page.frames:
                for sel in trigger_selectors:
                    try:
                        loc = fr.locator(sel)
                        cnt = min(await loc.count(), 4)
                        for idx in range(cnt):
                            cand = loc.nth(idx)
                            if not await cand.is_visible():
                                continue
                            try:
                                await cand.scroll_into_view_if_needed(timeout=2000)
                            except Exception:
                                pass
                            await DEFAULT_HUMAN_ENGINE.click_locator(cand, page=page, timeout=3500)
                            await human_wait(page, 1000)
                            await flush_fc()
                            # 横封面入口点开后可能先出现「直接编辑」中间按钮
                            try:
                                direct_btn = fr.locator('div.btn-directly-edit > button, button:has-text("直接编辑")').first
                                if await direct_btn.count() and await direct_btn.is_visible():
                                    await DEFAULT_HUMAN_ENGINE.click_locator(direct_btn, page=page, timeout=2500)
                                    await human_wait(page, 900)
                                    await flush_fc()
                            except Exception:
                                pass
                            dialog, frame = await _find_channels_cover_dialog(page)
                            if dialog is not None or fc_state["handled"] > 0:
                                break
                        if dialog is not None or fc_state["handled"] > 0:
                            break
                    except Exception:
                        continue
                if dialog is not None or fc_state["handled"] > 0:
                    break
            if dialog is not None or fc_state["handled"] > 0:
                break
            if round_idx == 0:
                await _wait_channels_cover_ready(page, timeout_seconds=10.0)

    if dialog is None and fc_state["handled"] == 0:
        return f"未成功打开视频号{slot_label}封面弹窗，已停止提交以防使用默认封面"

    uploaded = fc_state["handled"] > 0 and not fc_state["error"]
    if not uploaded:
        for _ in range(6):
            if await _try_set_channels_cover_input(dialog, frame, upload_path):
                uploaded = True
                break
            await human_wait(page, 350)
            dialog, frame = await _find_channels_cover_dialog(page)

    if not uploaded and dialog is not None:
        for up_sel in _COVER_UPLOAD_SEL:
            try:
                uloc = dialog.locator(up_sel)
                cnt = min(await uloc.count(), 4)
                for idx in range(cnt):
                    cand = uloc.nth(idx)
                    if not await cand.is_visible():
                        continue
                    prev_fc = fc_state["handled"]
                    await DEFAULT_HUMAN_ENGINE.click_locator(cand, page=page, timeout=2500)
                    for _ in range(8):
                        await flush_fc()
                        if fc_state["handled"] > prev_fc:
                            uploaded = not fc_state["error"]
                            break
                        await human_wait(page, 200)
                    if uploaded:
                        break
                if uploaded:
                    break
            except Exception:
                continue
        if not uploaded:
            uploaded = await _try_set_channels_cover_input(dialog, frame, upload_path)

    await flush_fc()
    if not uploaded:
        if fc_state["error"]:
            return f"视频号{slot_label}封面选择文件失败: {fc_state['error']}"
        return f"已打开视频号{slot_label}封面弹窗，但未找到封面图片上传控件"

    # 等待上传渲染，并处理可能弹出的「裁剪封面图」二级弹窗
    await human_wait(page, 1800)
    await _confirm_channels_crop_dialog(page)

    # 等待预览图就绪（最多 ~12s）
    if frame is not None:
        for _ in range(20):
            try:
                err_txt = await _any_text_in_frames(page, ("上传失败", "格式不支持", "图片过大"))
                if err_txt:
                    return f"视频号{slot_label}封面上传失败({err_txt})"
                preview_img = frame.locator('.single-cover-uploader-wrap .finish-wrap img').first
                if await preview_img.count() and await preview_img.is_visible():
                    break
            except Exception:
                pass
            await human_wait(page, 500)
    await human_wait(page, 600)

    # 点击主封面弹窗「确认/确定」并等待弹窗真正关闭
    confirmed = False
    for _ in range(6):
        dialog, frame = await _find_channels_cover_dialog(page)
        if dialog is None:
            break
        if await _confirm_channels_crop_dialog(page):
            confirmed = True
            continue
        if await _click_channels_dialog_confirm(page, dialog, frame):
            confirmed = True
            for _ in range(20):
                await human_wait(page, 350)
                cur_dlg, _ = await _find_channels_cover_dialog(page)
                if cur_dlg is None:
                    break
            cur_dlg, _ = await _find_channels_cover_dialog(page)
            if cur_dlg is None:
                break
        elif confirmed:
            break
        else:
            await human_wait(page, 500)

    if not confirmed:
        return f"已选择视频号{slot_label}自定义封面图，但未找到弹窗「确认/完成」按钮"
    still_open, _ = await _find_channels_cover_dialog(page)
    if still_open is not None:
        return f"已点击视频号{slot_label}封面弹窗「确认」，但封面弹窗未关闭"

    # 等待视频号后台生成/应用新封面（避免直接点发表提交旧封面）
    await _wait_channels_cover_ready(page, timeout_seconds=60.0)
    await human_wait(page, 800)
    return ""


async def _apply_channels_cover(page, cover_path: str, on_stage=None) -> str:
    """跨 frame / wujie shadowRoot 为视频号视频上传自定义封面并确认，成功返回空串。"""
    try:
        cover_cm = prepared_cover_file(cover_path, max_bytes=10_000_000)
        upload_path, (cov_w, cov_h) = cover_cm.__enter__()
    except FileNotFoundError:
        return f"自定义封面文件不存在: {cover_path}"

    await _notify_stage(on_stage, "正在等待视频号封面区域就绪并上传自定义封面…")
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

    page.on("filechooser", _on_fc)
    try:
        await _dismiss_original_intercept(page)
        await _dismiss_channels_switch_dialog(page)
        # 关键：视频上传完成后封面槽位会显示「生成中」且带蒙层，必须等就绪再点
        await _wait_channels_cover_ready(page, timeout_seconds=60.0)
        await human_wait(page, 800)

        # 检查是否同时存在竖版(3:4)与横版(4:3)两个独立封面槽位
        has_portrait, _ = await _find_in_frames(page, ['div.vertical-cover-wrap'])
        has_landscape, _ = await _find_in_frames(page, ['div.horizontal-cover-wrap'])
        dual_slots = False
        try:
            dual_slots = bool(
                has_portrait is not None
                and has_landscape is not None
                and await has_portrait.is_visible()
                and await has_landscape.is_visible()
            )
        except Exception:
            dual_slots = False

        if dual_slots:
            is_landscape_img = cov_w > cov_h > 0
            slot_plan = (
                [("横版(4:3)", _COVER_LANDSCAPE_SEL), ("竖版(3:4)", _COVER_PORTRAIT_SEL)]
                if is_landscape_img
                else [("竖版(3:4)", _COVER_PORTRAIT_SEL), ("横版(4:3)", _COVER_LANDSCAPE_SEL)]
            )
            applied_any = False
            first_err = ""
            for slot_label, sels in slot_plan:
                fc_state["handled"] = 0
                fc_state["error"] = ""
                err = await _apply_single_channels_cover_slot(
                    page, upload_path, sels, slot_label, fc_state, _flush_fc
                )
                if not err:
                    applied_any = True
                    log.info("[channels_publish] 已完成视频号%s自定义封面设置", slot_label)
                else:
                    if not first_err:
                        first_err = err
                    log.warning("[channels_publish] %s", err)
                    # 关闭残留弹窗后再尝试另一槽位
                    still_open, _ = await _find_channels_cover_dialog(page)
                    if still_open is not None:
                        try:
                            await page.keyboard.press("Escape")
                            await human_wait(page, 400)
                        except Exception:
                            pass
            if not applied_any:
                return first_err or "视频号自定义封面上传失败"
            return ""

        err = await _apply_single_channels_cover_slot(
            page, upload_path, _COVER_TRIGGER_SEL, "", fc_state, _flush_fc
        )
        if err:
            return err
        log.info("[channels_publish] 已完成视频号自定义封面设置")
        return ""
    except Exception as exc:
        return f"设置视频号自定义封面异常: {exc!r}"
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
            still_open, _ = await _find_channels_cover_dialog(page)
            if still_open is not None:
                await page.keyboard.press("Escape")
        except Exception:
            pass
        try:
            cover_cm.__exit__(None, None, None)
        except Exception:
            pass


async def _first_text_in_frames(page, selectors) -> str:
    for frame in page.frames:
        for sel in selectors:
            try:
                loc = frame.locator(sel).first
                if await loc.count() and await loc.is_visible():
                    txt = (await loc.inner_text() or "").strip()
                    if txt:
                        return txt
            except Exception:
                continue
    return ""


async def _dismiss_original_intercept(page) -> None:
    """自动关闭原创声明提示弹窗，避免遮挡后续操作。"""
    for frame in page.frames:
        for sel in _NO_TIP_SEL:
            try:
                loc = frame.locator(sel).first
                if await loc.count() and await loc.is_visible():
                    await DEFAULT_HUMAN_ENGINE.click_locator(loc, page=page, timeout=1500)
                    await human_wait(page, 200)
                    return
            except Exception:
                continue


async def _wait_upload_ready(page, media_type: str, timeout_seconds: int,
                             on_stage=None, net_monitor=None,
                             size_label: str = "") -> Tuple[bool, str]:
    """监听预览区上传进度、图文加载遮罩与媒体报错状态（支持进度推进自动续期）。"""
    budget = max(30, int(timeout_seconds)) if media_type == "video" else max(30, min(int(timeout_seconds), 180))
    tracker = UploadProgressTracker(budget)
    last_prog = ""
    last_prog_busy = False
    last_busy_kw = ""
    last_mask_count = 0
    while True:
        await _dismiss_original_intercept(page)
        media_err = await _first_text_in_frames(page, _MEDIA_STATUS_ERR_SEL)
        if media_err:
            return False, f"视频号媒体处理失败({media_err})"
        err_kw = await _any_text_in_frames(page, _UPLOAD_ERR_KW)
        if err_kw:
            return False, f"视频号媒体上传失败({err_kw})"
        prog_txt = await _first_text_in_frames(page, _PROGRESS_TEXT_SEL)
        mask_count = 0
        if media_type == "images":
            for frame in page.frames:
                for sel in _IMG_LOADING_MASK_SEL:
                    try:
                        c = await frame.locator(sel).count()
                        if c:
                            mask_count = max(mask_count, int(c))
                    except Exception:
                        continue
        prog_busy = bool(prog_txt and "%" in prog_txt and "100%" not in prog_txt)
        busy_kw = await _any_text_in_frames(page, _UPLOAD_BUSY_KW)
        last_prog_busy = prog_busy
        last_busy_kw = busy_kw
        last_mask_count = mask_count

        if prog_busy:
            tracker.note_activity(f"uploading:{prog_txt}", phase="uploading", label=prog_txt)
            if prog_txt != last_prog:
                last_prog = prog_txt
                await _notify_stage(on_stage, f"正在上传视频（{prog_txt}）…")
        elif mask_count > 0:
            msg = f"正在上传图片（还剩 {mask_count} 张）…"
            tracker.note_activity(f"images:{mask_count}", phase="uploading", label=f"剩余 {mask_count} 张")
            if msg != last_prog:
                last_prog = msg
                await _notify_stage(on_stage, msg)
        elif busy_kw:
            tracker.note_activity(f"busy:{busy_kw}", phase="processing", label=busy_kw)
            if busy_kw != last_prog:
                last_prog = busy_kw
                await _notify_stage(on_stage, f"视频号正在{busy_kw}…")

        if net_monitor is not None and net_monitor.consume_new():
            tracker.note_pulse(phase="uploading")

        desc_el, _ = await _find_in_frames(page, _DESC_SEL)
        title_el, _ = await _find_in_frames(page, _SHORT_TITLE_SEL)
        editor = desc_el or title_el
        if editor is not None and not prog_busy and mask_count == 0 and not busy_kw:
            return True, ""

        reason = tracker.timeout_reason()
        if reason:
            break
        await human_wait(page, 1000)

    if not last_prog_busy and not last_busy_kw and last_mask_count == 0:
        desc_el, _ = await _find_in_frames(page, _DESC_SEL)
        title_el, _ = await _find_in_frames(page, _SHORT_TITLE_SEL)
        if desc_el is not None or title_el is not None:
            return True, ""
    size_part = f"文件 {size_label}，" if size_label else ""
    prog_part = f"最后进度：{tracker.last_label}，" if tracker.last_label else ""
    return False, f"视频号媒体上传或转码超时（{size_part}{prog_part}已等待 {int(round(tracker.elapsed()))} 秒）"


async def _clear_and_fill(el, page, text: str, *, use_keyboard_fallback: bool = True) -> None:
    _ = use_keyboard_fallback
    await DEFAULT_HUMAN_ENGINE.type_text(el, text, page=page, clear=True, timeout=4000)


def _parse_channels_post_create(payload: object) -> tuple[bool, str, str]:
    """Parse ``post/post_create`` JSON -> ``(accepted, export_id, reject_msg)``."""
    if not isinstance(payload, dict):
        return False, "", ""
    err_code = payload.get("errCode")
    base_resp = payload.get("baseResp") if isinstance(payload.get("baseResp"), dict) else {}
    if err_code is None:
        err_code = base_resp.get("errcode")
    export_id = str(payload.get("exportId") or "").strip()
    if not export_id and isinstance(payload.get("data"), dict):
        export_id = str(payload["data"].get("exportId") or "").strip()
    if err_code in (0, "0") or (err_code is None and export_id):
        return True, export_id, ""
    if err_code is not None:
        msg = str(payload.get("errMsg") or base_resp.get("errmsg") or f"errCode={err_code}")
        return False, "", msg
    return False, "", ""


async def publish_channels(mgr: BrowserManager, identity: Identity,
                           storage_state_json: str, media_type: str, title: str,
                           desc: str, media_paths: List[str], topics: str = "",
                           headed: bool = True, timeout_seconds: int = 180,
                           upload_timeout_seconds: int = DEFAULT_UPLOAD_TIMEOUT_SECONDS,
                           location: str = "",
                           cover_path: str = "", save_as_draft: bool = False,
                           channels_options: Optional[dict[str, Any]] = None,
                           on_submit: Callable[[], object | Awaitable[object]] | None = None,
                           on_stage: Callable[[str], object | Awaitable[object]] | None = None,
                           ) -> Tuple[bool, str, str]:
    """发布一条视频号作品（支持自定义视频封面、合集/剧集/小程序/公众号链接挂载、活动/原创/标注与保存草稿）。
    返回 (ok, result_url, error)。
    location:可选,视频号位置 POI(best-effort,设不上不影响发布)。
    channels_options:可选,视频号扩展挂载配置(默认严格模式 mount_strict=True,挂载失败阻止裸发)。
    storage_state_json 仅校验用,实际登录态在该账号持久 profile 里。"""
    files = [str(Path(p)) for p in media_paths if p and Path(p).exists()]
    if not files:
        return False, "", "没有可用的本地媒体文件(路径不存在)"
    ch_opts = normalize_channels_options(channels_options)
    short_title = (title or "").strip()[:16]
    tags = [t.strip().lstrip("#") for t in (topics or "").split(",") if t.strip()]
    # 视频号正文:描述 + 话题(标题另填短标题框)
    body = ((desc or "")
            + ("\n" + " ".join(f"#{t}" for t in tags) if tags else "")).strip()[:1000]

    ctx = await mgr.open_headed(identity)
    page = await ctx.new_page()
    ok, result_url, error = False, "", ""
    submitted = {"clicked": False}
    submit_mode = {"save_as_draft": bool(save_as_draft)}
    draft_fallback_note = ""
    channels_state = {
        "accepted": False,
        "export_id": "",
        "rejected": "",
        "verify_hint": "",
        "logged_out": False,
    }

    async def on_response(response):
        try:
            url = str(response.url or "")
            url_l = url.lower()
            path = urlparse(url).path.lower()
            method = str(getattr(response.request, "method", "") or "").upper()
        except Exception:
            return
        if "/cgi-bin/mmfinderassistant-bin/auth/auth_login_code" in path:
            channels_state["logged_out"] = True
            return
        if "weixin110.qq.com/security/acct/commverifycodecgi" in url_l:
            channels_state["verify_hint"] = "触发视频号滑块/安全验证"
            return
        if "check_finder_comm_face" in path:
            try:
                data = await response.json()
                inner = data.get("data") if isinstance(data, dict) else None
                if isinstance(inner, dict) and inner.get("blockLevel"):
                    channels_state["verify_hint"] = "视频号要求管理员扫码/过脸验证"
            except Exception:
                pass
            return
        if "finder_author_get_post_verify_info" in path:
            try:
                data = await response.json()
                if isinstance(data, dict) and (data.get("qrCodeToken") or (isinstance(data.get("data"), dict) and data["data"].get("qrCodeToken"))):
                    channels_state["verify_hint"] = "视频号发布需要扫码/过脸验证"
            except Exception:
                pass
            return
        if not submitted["clicked"] or method != "POST":
            return
        if submit_mode["save_as_draft"]:
            if not any(seg in path for seg in ("/post/post_draft", "/post/save_draft", "/post/draft")):
                return
        elif "/cgi-bin/mmfinderassistant-bin/post/post_create" not in path:
            return
        try:
            payload = await response.json()
        except Exception:
            if int(getattr(response, "status", 200) or 200) >= 400:
                channels_state["rejected"] = f"HTTP {response.status}"
            return
        accepted, export_id, reject_msg = _parse_channels_post_create(payload)
        if accepted:
            channels_state["accepted"] = True
            if export_id:
                channels_state["export_id"] = export_id
        elif reject_msg:
            channels_state["rejected"] = reject_msg

    try:
        page.on("response", on_response)
    except Exception:
        pass

    try:
        await _notify_stage(on_stage, "正在打开视频号助手发布页…")
        # 视频号发布入口就是 create 页;冷启动偶发先落到 /platform 首页,需自动点「发表视频」进入表单
        await page.goto(CREATE_URL_VIDEO, wait_until="domcontentloaded", timeout=40000)
        await human_wait(page, 4000)
        if ("login.html" in page.url or page.url.rstrip("/").endswith("/login")
                or channels_state["logged_out"]):
            return False, "", f"logged_out:视频号助手未登录(落到 {page.url})"

        if media_type != "images" and "/post/create" not in str(page.url or ""):
            if await _click_in_frames(page, _CREATE_VIDEO_BTN, timeout=5000):
                await human_wait(page, 3000)

        # 图文:点左侧「图文」→ 图文列表页 → 点「发表图文」→ 图文发布表单
        # (视频号 UI 在 micro/content iframe 里,按钮要跨 frame 点)
        if media_type == "images":
            await _click_in_frames(page, _IMAGE_NAV, timeout=4000)
            await human_wait(page, 2000)
            if await _click_in_frames(page, _CREATE_IMAGE_BTN, timeout=5000):
                await human_wait(page, 2500)
            else:
                diag = await _collect_diag(page, "no-create-image-btn")
                return False, "", f"未找到「发表图文」按钮,无法进图文发布页。DOM诊断: {diag}"

        await _notify_stage(on_stage, "正在上传媒体并等待处理…")
        want = files if media_type == "images" else files[:1]
        uploaded = False
        # 首选:直接给隐藏 <input type=file> 塞文件(不弹原生对话框,最稳)
        up, _fr = await _find_in_frames(page, _FILE_SEL)
        if up is not None:
            try:
                await up.set_input_files(want, timeout=20000)
                uploaded = True
            except Exception:
                uploaded = False
        # 兜底:input 是点击时按需创建 —— 用 expect_file_chooser 拦截原生文件框(关键!
        # 裸点上传区会弹 Windows「打开」对话框把 Patchright 卡死,必须这样接管)
        if not uploaded:
            try:
                async with page.expect_file_chooser(timeout=10000) as fc_info:
                    if not await _click_in_frames(page, _UPLOAD_ZONE, timeout=4000):
                        raise RuntimeError("未点到上传区")
                chooser = await fc_info.value
                await chooser.set_files(want)
                uploaded = True
            except Exception:
                uploaded = False
        if not uploaded:
            diag = await _collect_diag(page, "upload-failed")
            return False, "", (f"上传失败(未找到可用上传入口/文件选择器)。DOM诊断: {diag}")

        # 主动等待上传/转码就绪并监测上传失败提示
        eff_upload_timeout = max(60, int(upload_timeout_seconds or DEFAULT_UPLOAD_TIMEOUT_SECONDS))
        size_label = format_media_size(want)
        net_monitor = attach_upload_activity_monitor(page)
        try:
            ready, upload_err = await _wait_upload_ready(
                page, media_type, eff_upload_timeout,
                on_stage=on_stage, net_monitor=net_monitor, size_label=size_label)
        finally:
            net_monitor.detach()
        if not ready:
            diag = await _collect_diag(page, "upload-not-ready")
            return False, "", f"{upload_err}。DOM诊断: {diag}"

        await _notify_stage(on_stage, "正在填写视频号标题、描述与位置…")
        if short_title:
            el, _tf = await _find_in_frames(page, _SHORT_TITLE_SEL)
            if el is not None:
                try:
                    await _clear_and_fill(el, page, short_title, use_keyboard_fallback=True)
                except Exception as exc:
                    diag = await _collect_diag(page, "title-fill-failed")
                    return False, "", f"填入视频号短标题失败: {exc!r}。DOM诊断: {diag}"
            elif short_title and short_title not in body:
                body = f"{short_title}\n{body}".strip()[:1000]
        if body:
            el, _df = await _find_in_frames(page, _DESC_SEL)
            if el is None:
                diag = await _collect_diag(page, "no-desc-input")
                return False, "", f"已上传媒体，但未找到视频号描述输入框。DOM诊断: {diag}"
            try:
                await _clear_and_fill(el, page, body, use_keyboard_fallback=True)
            except Exception as exc:
                diag = await _collect_diag(page, "desc-fill-failed")
                return False, "", f"填入视频号描述失败: {exc!r}。DOM诊断: {diag}"

        # 位置 POI(可选,best-effort)
        await _set_location(page, location)
        if cover_path and media_type == "video":
            cover_err = await _apply_channels_cover(page, cover_path, on_stage=on_stage)
            if cover_err:
                diag = await _collect_diag(page, "cover-failed")
                return False, "", f"{cover_err}。DOM诊断: {diag}"

        # 合集 / 链接挂载（剧集/小程序短剧/小程序/付费合集/公众号文章）/ 活动 / 原创 / 视频标注
        mount_errs = await _apply_channels_options(
            page, ch_opts, media_type=media_type, on_stage=on_stage
        )
        if mount_errs:
            joined_err = "；".join(mount_errs)
            if ch_opts.get("mount_strict", True):
                if ch_opts.get("fallback_draft_on_mount_fail") and not submit_mode["save_as_draft"]:
                    log.warning(
                        "[channels_publish] 挂载失败，将尝试保存草稿: %s", joined_err
                    )
                    draft_fallback_note = f"视频号挂载失败（{joined_err}），未点击发表。"
                    submit_mode["save_as_draft"] = True
                    await _notify_stage(
                        on_stage,
                        f"挂载失败（{joined_err}），将尝试保存到平台草稿箱…",
                    )
                else:
                    diag = await _collect_diag(page, "mount-failed")
                    return (
                        False,
                        "",
                        f"视频号挂载失败，已阻止发表：{joined_err}。DOM诊断: {diag}",
                    )
            else:
                log.warning(
                    "[channels_publish] 挂载存在失败项(宽松模式继续提交): %s", joined_err
                )

        await _dismiss_original_intercept(page)
        await human_wait(page, 800)

        eff_draft = submit_mode["save_as_draft"]
        action_label = "保存草稿" if eff_draft else "发表"
        await _notify_stage(on_stage, f"正在准备点击「{action_label}」…")
        pub = None
        btn_tracker = UploadProgressTracker(max(120, min(eff_upload_timeout, 600)))
        while True:
            err_kw = (await _first_text_in_frames(page, _MEDIA_STATUS_ERR_SEL)
                      or await _any_text_in_frames(page, _UPLOAD_ERR_KW))
            if err_kw:
                diag = await _collect_diag(page, "upload-err")
                return False, "", f"视频号媒体校验/上传失败({err_kw})。DOM诊断: {diag}"
            pub, _pf = await _find_enabled_publish_button(page, save_as_draft=eff_draft)
            if pub is not None:
                break
            prog_txt = await _first_text_in_frames(page, _PROGRESS_TEXT_SEL)
            busy_kw = await _any_text_in_frames(page, _UPLOAD_BUSY_KW)
            if prog_txt and "%" in prog_txt and "100%" not in prog_txt:
                btn_tracker.note_activity(f"uploading:{prog_txt}", phase="uploading", label=prog_txt)
            elif busy_kw:
                btn_tracker.note_activity(f"busy:{busy_kw}", phase="processing", label=busy_kw)
            if btn_tracker.timeout_reason():
                break
            await human_wait(page, 1000)
        if pub is None:
            diag = await _collect_diag(page, "no-draft-btn" if eff_draft else "no-publish-btn")
            extra = f"，最后状态：{btn_tracker.last_label}" if btn_tracker.last_label else ""
            return False, "", (f"上传/填写已完成但等待 {int(round(btn_tracker.elapsed()))} 秒后仍未出现可用的「{action_label}」按钮(可能仍在转码或缺少必填项{extra})。DOM诊断: {diag}")

        await _notify_submit(on_submit)
        submitted["clicked"] = True
        try:
            await DEFAULT_HUMAN_ENGINE.click_locator(pub, page=page, timeout=5000)
            await _notify_stage(on_stage, f"已点击「{action_label}」，等待视频号确认…")
        except Exception as e:
            return False, "", (
                f"write_uncertain:{draft_fallback_note}点{action_label}后连接或点击状态异常({e!r})，"
                "请先到视频号助手核对，系统不会自动重发"
            )

        # 等成功:监听接口回执、跳到管理/草稿页或出现 toast；同时识别扫码/过脸/滑块验证
        poll_deadline = asyncio.get_running_loop().time() + max(1, int(timeout_seconds))
        verify_notified = False
        ok_texts = _DRAFT_OK_TEXTS if eff_draft else _OK_TEXTS
        while asyncio.get_running_loop().time() < poll_deadline:
            if channels_state["accepted"]:
                ok = True
                break
            url_l = str(page.url or "").lower()
            at_result = (
                "/post/draft" in urlparse(url_l).path if eff_draft
                else "postlist" in url_l or "/post/list" in url_l
            )
            if at_result:
                ok = True
                break
            if await _any_text_in_frames(page, ok_texts):
                ok = True
                break
            qr_title = await _first_text_in_frames(page, _QR_GUIDE_SEL)
            check_msg = await _first_text_in_frames(page, _CHECK_DIALOG_SEL)
            v_kw = await _any_text_in_frames(page, _VERIFY_KW)
            verify_detail = channels_state["verify_hint"] or qr_title or v_kw
            if verify_detail and not verify_notified:
                verify_notified = True
                await _notify_stage(
                    on_stage,
                    f"需要人工安全验证（{verify_detail}），请在弹出的视频号窗口里完成扫码/滑块/人脸验证",
                )
                log.warning("[channels_publish] %s", verify_detail)
            elif check_msg and not verify_notified:
                verify_notified = True
                await _notify_stage(on_stage, f"需要人工安全验证或确认（{check_msg}），请查看弹出的视频号窗口")
                channels_state["verify_hint"] = channels_state["verify_hint"] or check_msg
                log.warning("[channels_publish] check-dialog: %s", check_msg)
            if channels_state["rejected"] and not verify_notified and not channels_state["verify_hint"]:
                diag = await _collect_diag(page, "rejected")
                error = (f"write_uncertain:视频号返回{action_label}异常({channels_state['rejected']})，"
                         f"请到视频号助手确认状态。DOM诊断: {diag}")
                break
            await human_wait(page, 2000)

        if ok:
            current = str(page.url or "")
            if eff_draft:
                result_url = current if "/post/draft" in current.lower() else DRAFT_URL
            else:
                result_url = current if ("postlist" in current.lower() or "/post/list" in current.lower()) else MANAGE_URL
        elif not error:
            diag = await _collect_diag(page, "no-success")
            hint = channels_state["verify_hint"] or "可能要求封面/实名/扫码或过脸验证"
            error = (f"write_uncertain:已点{action_label}但未确认成功({hint})，请先到视频号助手核对(系统不会自动重发)。"
                     f"当前页: {page.url}; DOM诊断: {diag}")
    except asyncio.CancelledError:
        raise
    except Exception as e:
        prefix = "write_uncertain:" if submitted["clicked"] else ""
        error = f"{prefix}发布异常: {e!r}"
    finally:
        try:
            page.remove_listener("response", on_response)
        except Exception:
            pass
        try:
            await ctx.close()
        except Exception:
            pass
    if draft_fallback_note and submitted["clicked"]:
        # 原任务是发表，回退的页面跳转或提示并不证明这条作品已经落入草稿箱。
        # 显式标注待核对，避免引擎按通用提交标记补上“发布已提交”。
        detail = error.removeprefix("write_uncertain:") or (
            "已尝试保存草稿，请先到视频号助手草稿箱核对，确认存在后再补挂并手动发表。系统不会自动重发"
        )
        return False, result_url, f"write_uncertain:{draft_fallback_note}{detail}"
    return ok, result_url, error
