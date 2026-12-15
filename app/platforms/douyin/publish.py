"""抖音发布入口(浏览器自动化抖音创作者服务平台 creator.douyin.com)。

抖音 PC 端上传要分片传 upload 节点 + a_bogus 签名 + create_aweme,纯 HTTP 直发链路长、
易随改版失效;发布是低频写操作,和快手一样走浏览器自动化性价比最高,也贴合本项目
「登录态浏览器 + 免手写签名」的路线:用账号专属持久 profile(已含创作者登录态)打开
发布页,上传文件、填标题/正文、点发布。

⚠️ 实验性:发布页选择器随抖音改版可能失效,集中在下面的 _* 选择器常量;
   发布时弹真实窗口,遇滑块验证 / 需补封面 / 定位话题必填可在窗口里手动处理。

调试:失败(含「已点发布但未确认成功」)时会把截图 + 页面 URL/文本快照写到
   data/debug/dy_publish_*.{png,txt},并在服务端控制台打印 [dy-publish] 日志。
   抖音创作平台改版频繁,首次真机发布基本都要据此把选择器校准一次。
"""
from __future__ import annotations

import asyncio
import json
import logging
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

UPLOAD_URL = "https://creator.douyin.com/creator-micro/content/upload"
MANAGE_URL = "https://creator.douyin.com/creator-micro/content/manage"
# 图文发布入口(default-tab=3 直达「发布图文」;失败再退回点 tab)
IMAGE_URL = "https://creator.douyin.com/creator-micro/content/upload?default-tab=3"
_TAB_IMAGE = [
    '#root div[class^="tab-container"] div[class^="tab-item"]:has-text("发布图文")',
    'div:has-text("发布图文")', 'text=发布图文', 'text=图文',
]
_IMAGE_INPUTS = (
    '#root div[class*="container-drag"] input[accept^="image"]',
    'input[type="file"][accept*="image"]',
    'input[type="file"]',
)
_VIDEO_INPUTS = (
    '#root div[class*="container-drag"] input[accept^="video"]',
    'input[type="file"][accept*="video"]',
    'input[type="file"]',
)
# 视频有独立「标题」短标题输入;图文有「作品标题」
_TITLE_SEL = ['input[placeholder*="填写作品标题"]', 'input[placeholder*="作品标题"]',
              'input[placeholder*="标题"]', '.title-input input', 'input.semi-input']
# 正文/简介富文本(抖音创作者用 editor-kit 富文本,contenteditable)
_DESC_SEL = ['.editor-kit-editor-container [contenteditable="true"]',
             'div[data-placeholder*="简介"]', 'div[data-placeholder*="作品"]',
             'div[contenteditable="true"]', '.zone-container',
             'textarea[placeholder*="简介"]', 'textarea']
# 最终提交按钮(优先确认栏/表单底栏精确文案匹配，避免位置序号 .nth(i) 因动态挂载「继续添加」漂移)
_PUBLISH_CONTAINER_BTN = 'div[class*="form-container"] div[class*="container-"] button'
_PUBLISH_SCOPES = (
    'div[class*="content-confirm"]',
    'div[class*="form-container"] div[class*="container-"]',
    'div[class*="form-container"]',
    '',
)
_PUBLISH_LABELS = ("发布", "发布作品", "发布视频", "发布图文")
_DRAFT_LABELS = ("暂存离开", "存草稿", "保存草稿", "存为草稿")
_PUBLISH_BTN = [
    'div[class*="content-confirm"] button:text-is("发布")',
    'div[class*="form-container"] div[class*="container-"] button:text-is("发布")',
    'button:text-is("发布")',
    'button:text-is("发布作品")',
    '.publish-btn button',
    '.button-publish',
]

_DEBUG_DIR = Path("./data/debug")

# 仅匹配明确提交完成文案(剔除"已发布/审核中/发布完成"等易与静态提示「等待上传发布完成」冲突的词)
_SUCCESS_KW = ("发布成功", "作品发布成功", "投稿成功")
_DRAFT_SUCCESS_KW = ("草稿保存成功", "已保存至草稿箱", "已暂存至草稿箱", "暂存成功", "保存草稿成功", "已存入草稿箱")
_COVER_MODAL_SEL = (
    'div.dy-creator-content-modal',
    '.semi-modal-content',
    '.semi-modal',
    '[role="dialog"]',
)
_COVER_TRIGGER_SEL = (
    'div[class*="cover"] :text-is("编辑封面")',
    'div[class*="cover"] :text-is("选择封面")',
    'div[class*="cover"] :text-is("设置封面")',
    'div[class*="cover"] :text-is("修改封面")',
    'div[class*="cover"] :text-is("更换封面")',
    'button:has-text("编辑封面")',
    'button:has-text("选择封面")',
    'button:has-text("设置封面")',
    'button:has-text("修改封面")',
    'button:has-text("更换封面")',
    'div.content-upload-new',
    'div[class*="coverControl"] :text-is("选择封面")',
    'div[class*="cover-container"] :text-is("选择封面")',
    ':text-is("编辑封面")',
    ':text-is("选择封面")',
    ':text-is("设置封面")',
    ':text-is("修改封面")',
    ':text-is("更换封面")',
)
_COVER_UPLOAD_TAB_SEL = (
    'div.dy-creator-content-modal :text-is("上传封面")',
    '.semi-modal :text-is("上传封面")',
    '[role="dialog"] :text-is("上传封面")',
    'div.dy-creator-content-modal :text-is("本地上传")',
    '.semi-modal :text-is("本地上传")',
    '[role="dialog"] :text-is("本地上传")',
)
_COVER_INPUT_SEL = (
    # 抖音封面弹窗含 2 个 input.semi-upload-hidden-input：① AI 参考图槽(drag-area-custom)、② 真上传封面(drag-area-main-text)
    'div.dy-creator-content-modal .semi-upload:has(.semi-upload-drag-area-main-text) input.semi-upload-hidden-input',
    '.semi-modal .semi-upload:has(.semi-upload-drag-area-main-text) input.semi-upload-hidden-input',
    'div.dy-creator-content-modal input.semi-upload-hidden-input',
    '.semi-modal input.semi-upload-hidden-input',
    'div.dy-creator-content-modal input[type="file"][accept*="image"]',
    '.semi-modal input[type="file"][accept*="image"]',
    '[role="dialog"] input[type="file"][accept*="image"]',
    'div.dy-creator-content-modal input[type="file"]',
    '.semi-modal input[type="file"]',
    '[role="dialog"] input[type="file"]',
)
_COVER_CONFIRM_SEL = (
    'div.dy-creator-content-modal button:has-text("完成")',
    '.semi-modal button:has-text("完成")',
    '[role="dialog"] button:has-text("完成")',
    'div.dy-creator-content-modal button:has-text("确定")',
    '.semi-modal button:has-text("确定")',
    '[role="dialog"] button:has-text("确定")',
    'div.dy-creator-content-modal button:has-text("确认")',
    '.semi-modal button:has-text("确认")',
    '[role="dialog"] button:has-text("确认")',
    '.semi-modal button:has-text("保存")',
    '[role="dialog"] button:has-text("保存")',
)
# 仅阻塞真正未完成上传/转码的状态，不等待封面推荐生成与发布助手检测
# 注意：不要放入泛化词「上传中」，否则会命中底栏静态提示「如作品还在上传中，请勿关闭页面」
_UPLOAD_BUSY_KW = (
    "正在上传",
    "上传过程中请不要删除",
    "取消上传",
    "转码中",
    "视频处理中",
    "图片上传中",
)
_VIDEO_READY_KW = ("重新上传",)
_IMAGE_READY_KW = ("清空并重新上传", "继续添加")
_UPLOAD_ERR_KW = ("上传失败", "转码失败", "视频过大", "文件过大", "超过限制", "格式不支持", "不支持该格式")
_BLOCKED_KW = (
    "请选择封面",
    "请上传封面",
    "请添加封面",
    "没有选择封面",
    "存在未上传完成的图片",
    "未上传文件",
    "请等待视频上传",
    "视频上传中",
    "标题不能为空",
    "标题超出",
    "描述超出",
    "字数超出",
    "超过字数",
    "距离定时发布时间",
    "发布失败",
)
# 抖音风控人工验证(短信验证码 / 扫码 / 滑块):需用户在弹出窗口里手动完成,不能自动化
_VERIFY_KW = ("接收短信验证码", "短信验证码", "为确保是本人操作", "输入验证码",
              "安全验证", "完成验证", "拖动滑块", "使用原设备扫码", "身份验证")
_VERIFY_WAY_LABELS = {
    "mobile_sms_verify": "短信验证",
    "qr_code_verify": "扫码验证",
    "face_verify": "人脸验证",
}


_pub_log = logging.getLogger("creatorhub.publish.douyin")


def _log(msg: str) -> None:
    if any(k in msg for k in ("失败", "超时", "异常", "验证", "拦截")):
        _pub_log.warning("%s", msg)
    else:
        _pub_log.info("%s", msg)


async def _visible_any(page, keywords) -> str:
    """返回第一个当前可见的关键词文案(无则空串);用于快速轮询,不阻塞等待。"""
    for kw in keywords:
        try:
            if await page.get_by_text(kw, exact=False).first.is_visible():
                return kw
        except Exception:
            continue
    return ""


async def _dump(page, tag: str) -> str:
    """把当前页面截图 + URL/可见文本快照落盘,返回截图路径(供日志/前端提示)。"""
    try:
        _DEBUG_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        base = _DEBUG_DIR / f"dy_publish_{tag}_{stamp}"
        png = str(base.with_suffix(".png"))
        try:
            await page.screenshot(path=png, full_page=True)
        except Exception:
            png = ""
        try:
            txt = await page.inner_text("body")
        except Exception:
            txt = ""
        base.with_suffix(".txt").write_text(
            f"url: {page.url}\n\n{txt[:4000]}", encoding="utf-8")
        _log(f"已存诊断快照 tag={tag} url={page.url} png={png}")
        return png
    except Exception as e:
        _log(f"存快照失败: {e!r}")
        return ""


async def _click_first(page, selectors, timeout=2500) -> bool:
    return await human_click_first(page, selectors, timeout=timeout)


async def _fill_first(page, selectors, text, timeout=3000) -> bool:
    sel = await human_fill_first(page, selectors, text, clear=True, timeout=timeout)
    if sel:
        _log(f"填入文本用选择器 {sel!r}")
        return True
    return False


async def _wait_editor(page, timeout_ms: int) -> bool:
    """并发轮询所有编辑器候选(= 表单已挂载),避免单选择器顺序阻塞完整超时。"""
    deadline = asyncio.get_running_loop().time() + max(2.0, timeout_ms / 1000)
    while asyncio.get_running_loop().time() < deadline:
        for sel in _DESC_SEL:
            try:
                loc = page.locator(sel).first
                if await loc.count() and await loc.is_visible():
                    return True
            except Exception:
                continue
        await human_wait(page, 500)
    return False


async def _read_upload_progress(page) -> str:
    """读取视频预览区与图文上传进度百分比文本。"""
    for sel in (
        'div[class*="phone-screen"] div[class*="upload-progress-"] span[class*="text-"]',
        'div[class*="phone-screen"] div[class*="upload-progress"]',
        'div[class*="progress-container-"]',
    ):
        try:
            prog = page.locator(sel).first
            if await prog.count() and await prog.is_visible():
                txt = (await prog.inner_text() or "").strip()
                if txt and "%" in txt:
                    return txt
        except Exception:
            continue
    return ""


async def _is_upload_busy(page) -> tuple[str, str]:
    """返回当前是否处于上传/转码忙碌态 -> ``(prog_txt_if_busy, busy_kw)``。"""
    prog_txt = await _read_upload_progress(page)
    prog_busy = prog_txt if (prog_txt and "%" in prog_txt and "100%" not in prog_txt) else ""
    busy_kw = await _visible_any(page, _UPLOAD_BUSY_KW)
    return prog_busy, busy_kw


async def _is_media_ready(page, media_type: str) -> bool:
    """检查视频/图文上传完成后应出现的就绪控件，避免在 100%→转码中 间隙提前放行。"""
    ready_kw = _IMAGE_READY_KW if media_type == "images" else _VIDEO_READY_KW
    if await _visible_any(page, ready_kw):
        return True
    if media_type == "video":
        try:
            has_video = await page.evaluate(
                "() => { const v = document.querySelector('video'); return Boolean(v && (v.currentSrc || v.src)); }"
            )
            if has_video:
                return True
        except Exception:
            pass
    return False


async def _wait_upload_complete(page, timeout_ms: int, on_stage=None,
                                net_monitor=None, size_label: str = "",
                                media_type: str = "video") -> str:
    """等待视频/图文真实上传进度与转码完成（进度推进自动续期）；忽略封面推荐生成及底部静态提示。"""
    tracker = UploadProgressTracker(max(30.0, timeout_ms / 1000.0))
    last_prog = ""
    idle_since: float | None = None
    media_label = "图片" if media_type == "images" else "视频"
    while True:
        err_kw = await _visible_any(page, _UPLOAD_ERR_KW)
        if err_kw:
            return f"抖音媒体上传失败({err_kw})"
        prog_busy, busy_kw = await _is_upload_busy(page)
        if prog_busy:
            idle_since = None
            tracker.note_activity(f"uploading:{prog_busy}", phase="uploading", label=prog_busy)
            if prog_busy != last_prog:
                last_prog = prog_busy
                await _notify_stage(on_stage, f"正在上传{media_label}（{prog_busy}）…")
        elif busy_kw:
            idle_since = None
            tracker.note_activity(f"busy:{busy_kw}", phase="processing", label=busy_kw)
            if last_prog != busy_kw:
                last_prog = busy_kw
                stage_msg = (
                    f"正在上传{media_label}…"
                    if busy_kw in ("取消上传", "上传过程中请不要删除")
                    else f"正在{busy_kw}…"
                )
                await _notify_stage(on_stage, stage_msg)
        if net_monitor is not None and net_monitor.consume_new():
            tracker.note_pulse(phase="uploading")
        if not prog_busy and not busy_kw:
            now = asyncio.get_running_loop().time()
            ready = await _is_media_ready(page, media_type)
            if ready:
                # 二次短稳态复核，防止刚从 100% 切换进入转码或按钮尚未稳定时抢点
                await human_wait(page, 700)
                prog_recheck, busy_recheck = await _is_upload_busy(page)
                if not prog_recheck and not busy_recheck:
                    return ""
                idle_since = None
                continue
            if idle_since is None:
                idle_since = now
            elif now - idle_since >= 10.0:
                # 兼容抖音未来改版文案变更：连续 10s 无任何上传/转码信号则放行
                return ""
            await human_wait(page, 800)
            continue
        reason = tracker.timeout_reason()
        if reason:
            size_part = f"文件 {size_label}，" if size_label else ""
            prog_part = f"最后进度：{tracker.last_label}，" if tracker.last_label else ""
            hint = (
                "可在「系统设置 → 专家参数」调大「发布上传等待上限（秒）」后重试"
                if reason == "hard_cap"
                else "长时间无进展，请检查网络或文件状态后重试"
            )
            return f"抖音{media_label}上传或转码超时（{size_part}{prog_part}已等待 {int(round(tracker.elapsed()))} 秒）；{hint}"
        await human_wait(page, 1200)


async def _dismiss_mention_suggest(page) -> None:
    """输入含 # 话题后通过真实键盘 Escape 尝试收起联想浮层（不使用合成 JS blur）。"""
    try:
        sug = page.locator('div.mention-suggest-mount-dom, div[class*="mention-suggest"]').first
        if await sug.count() and await sug.is_visible():
            await page.keyboard.press("Escape")
            await human_wait(page, 220)
    except Exception:
        pass


async def _dismiss_guides(page) -> None:
    """关闭遮挡表单按钮的轻量新手气泡(如「我知道了」)，不碰验证弹窗。"""
    for label in ("我知道了",):
        for finder in (
            lambda lbl: page.get_by_role("button", name=lbl, exact=True),
            lambda lbl: page.get_by_text(lbl, exact=True),
        ):
            try:
                loc = finder(label)
                for idx in range(await loc.count()):
                    b = loc.nth(idx)
                    if await b.is_visible():
                        await DEFAULT_HUMAN_ENGINE.click_locator(b, page=page, timeout=1500)
                        await human_wait(page, 300)
                        return
            except Exception:
                continue


async def _button_is_clickable(b, want_labels: tuple[str, ...]) -> bool:
    try:
        if not await b.is_visible():
            return False
        t = ((await b.inner_text()) or "").strip()
        if t not in want_labels:
            return False
        disabled_attr = await b.get_attribute("disabled")
        aria_disabled = await b.get_attribute("aria-disabled")
        classes = str(await b.get_attribute("class") or "").lower()
        if disabled_attr is not None or aria_disabled == "true" or "disabled" in classes:
            return False
        return bool(await b.is_enabled())
    except Exception:
        return False


async def _primary_publish_button(page, *, save_as_draft: bool = False):
    """挑最终「发布」或「暂存离开/存草稿」按钮(按精确文案绑定，防动态插拔按钮引发索引漂移)。"""
    want_labels = _DRAFT_LABELS if save_as_draft else _PUBLISH_LABELS
    for scope in _PUBLISH_SCOPES:
        for label in want_labels:
            sel = f'{scope} button:text-is("{label}")'.strip()
            try:
                btns = page.locator(sel)
                n = await btns.count()
            except Exception:
                continue
            for idx in range(n - 1, -1, -1):
                b = btns.first if n == 1 else btns.nth(idx)
                if await _button_is_clickable(b, want_labels):
                    return b
    return None


async def _find_douyin_cover_modal(page):
    """返回当前可见的抖音封面编辑弹窗（兼容 dy-creator-content-modal 与 semi-modal）。"""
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
                if any(k in txt for k in ("封面", "上传封面", "设置竖封面", "设置横封面", "点击上传", "完成")):
                    return cand
                if await cand.locator('input.semi-upload-hidden-input, input[type="file"]').count():
                    return cand
            except Exception:
                continue
    return None


async def _apply_douyin_cover(page, cover_path: str, fc_state: dict, on_stage=None) -> str:
    """上传抖音视频自定义封面并确认保存，精准避开 AI 参考图槽位并等待「完成」解禁。"""
    try:
        cover_cm = prepared_cover_file(cover_path, max_bytes=10_000_000)
        upload_path, (cov_w, cov_h) = cover_cm.__enter__()
    except FileNotFoundError:
        return f"自定义封面文件不存在: {cover_path}"

    await _notify_stage(on_stage, "正在上传抖音自定义视频封面…")
    fc_state["cover_file"] = upload_path
    fc_state["handled"] = 0

    async def _inject_douyin_cover_in_modal() -> bool:
        for sel in _COVER_INPUT_SEL:
            try:
                loc = page.locator(sel)
                cnt = min(await loc.count(), 8)
                for idx in range(cnt - 1, -1, -1):
                    cand = loc.nth(idx)
                    acc = str(await cand.get_attribute("accept") or "").lower()
                    if "video" in acc or "mp4" in acc:
                        continue
                    is_ai_ref = False
                    try:
                        is_ai_ref = bool(await cand.evaluate(
                            "el => Boolean(el.closest && el.closest('.semi-upload-drag-area-custom'))"
                        ))
                    except Exception:
                        is_ai_ref = False
                    if is_ai_ref:
                        continue
                    await cand.set_input_files(upload_path, timeout=10000)
                    return True
            except Exception:
                continue
        return False

    async def _apply_one_orientation(orient_tab: str) -> str:
        fc_state["handled"] = 0
        modal = await _find_douyin_cover_modal(page)
        if modal is None:
            for _attempt in range(3):
                for area_sel in (
                    'div[class*="cover-"]:has(img)',
                    'div.content-upload-new',
                    'div[class*="cover-container"]',
                    'div[class*="cover"]',
                ):
                    try:
                        area = page.locator(area_sel).first
                        if await area.count() and await area.is_visible():
                            await area.scroll_into_view_if_needed(timeout=2000)
                            await area.hover(timeout=2000)
                            await human_wait(page, 400)
                            break
                    except Exception:
                        continue

                for sel in _COVER_TRIGGER_SEL:
                    try:
                        loc = page.locator(sel)
                        cnt = min(await loc.count(), 4)
                        for idx in range(cnt):
                            cand = loc.nth(idx)
                            if not await cand.is_visible():
                                continue
                            await DEFAULT_HUMAN_ENGINE.click_locator(cand, page=page, timeout=3000)
                            await human_wait(page, 1000)
                            modal = await _find_douyin_cover_modal(page)
                            if modal is not None or fc_state["handled"] > 0:
                                break
                        if modal is not None or fc_state["handled"] > 0:
                            break
                    except Exception:
                        continue
                if modal is not None or fc_state["handled"] > 0:
                    break
                try:
                    fallback_area = page.locator('div[class*="cover-"]:has(img), div.content-upload-new').first
                    if await fallback_area.count() and await fallback_area.is_visible():
                        await DEFAULT_HUMAN_ENGINE.click_locator(fallback_area, page=page, timeout=3000)
                        await human_wait(page, 1000)
                        modal = await _find_douyin_cover_modal(page)
                        if modal is not None or fc_state["handled"] > 0:
                            break
                except Exception:
                    pass

        if modal is None and fc_state["handled"] == 0:
            return "未成功打开抖音「选择封面 / 编辑封面」弹窗，已停止提交以防使用默认封面"

        await human_wait(page, 600)
        # 每次弹窗仅切一次目标方向 Tab，避免在未保存前跨 Tab 切换导致上传被重置
        if modal is not None and orient_tab:
            try:
                otab = modal.get_by_text(orient_tab, exact=True).first
                if await otab.count() and await otab.is_visible():
                    await DEFAULT_HUMAN_ENGINE.click_locator(otab, page=page, timeout=2500)
                    await human_wait(page, 700)
            except Exception:
                pass

        uploaded = fc_state["handled"] > 0
        if not uploaded:
            uploaded = await _inject_douyin_cover_in_modal()

        if not uploaded:
            await _click_first(page, _COVER_UPLOAD_TAB_SEL, timeout=2500)
            await human_wait(page, 900)
            uploaded = fc_state["handled"] > 0

        if not uploaded:
            uploaded = await _inject_douyin_cover_in_modal()

        if not uploaded:
            prev = fc_state["handled"]
            await _click_first(
                page,
                (
                    'div.dy-creator-content-modal .semi-upload-drag-area-main-text',
                    '.semi-modal .semi-upload-drag-area-main-text',
                    '.semi-modal :text-is("点击上传")',
                    '[role="dialog"] :text-is("点击上传")',
                ),
                timeout=2000,
            )
            for _ in range(8):
                if fc_state["handled"] > prev:
                    uploaded = True
                    break
                await human_wait(page, 250)

        if not uploaded:
            return "已打开抖音封面编辑弹窗，但未找到封面图片上传控件"

        # 等待图片加载且「完成」按钮解除禁用态（semi-button-disabled）
        await human_wait(page, 1800)
        for _ in range(25):
            modal = await _find_douyin_cover_modal(page)
            if modal is None:
                break
            try:
                fin = modal.locator('button:has-text("完成"), button:has-text("确定"), button:has-text("确认")').first
                if await fin.count() and await fin.is_visible():
                    cls = str(await fin.get_attribute("class") or "").lower()
                    dis = await fin.get_attribute("disabled")
                    if dis is None and "disabled" not in cls:
                        break
            except Exception:
                pass
            await human_wait(page, 500)

        confirmed = False
        closed = False
        for _ in range(6):
            modal = await _find_douyin_cover_modal(page)
            if modal is None and confirmed:
                closed = True
                break
            clicked = await _click_first(page, _COVER_CONFIRM_SEL, timeout=2500)
            if clicked:
                confirmed = True
                await human_wait(page, 1200)
                if await _find_douyin_cover_modal(page) is None:
                    closed = True
                    break
            for cname in ("确定", "确认", "仍然完成", "仍要完成", "继续"):
                try:
                    cbtn = page.locator(".semi-modal-content").get_by_role("button", name=cname, exact=True).first
                    if await cbtn.count() and await cbtn.is_visible():
                        await DEFAULT_HUMAN_ENGINE.click_locator(cbtn, page=page, timeout=2500)
                        confirmed = True
                        await human_wait(page, 1000)
                        break
                except Exception:
                    continue
            if await _find_douyin_cover_modal(page) is None and confirmed:
                closed = True
                break
            await human_wait(page, 500)

        if not confirmed:
            return "已选择抖音自定义封面图，但未找到弹窗「完成/确定」按钮"
        if not closed and await _find_douyin_cover_modal(page) is not None:
            return "已点击抖音封面弹窗「完成」，但封面弹窗未关闭，已停止提交以防遮挡发布"
        return ""

    try:
        try:
            await page.evaluate(
                "() => document.querySelectorAll('.shepherd-element, .shepherd-modal-overlay-container').forEach(e => e.remove())"
            )
        except Exception:
            pass
        await _dismiss_guides(page)
        await human_wait(page, 600)

        # 优先设置与主信息流匹配的方向（默认竖封面 3:4；横版图片优先横封面 4:3，若页面有竖封面槽位再独立开窗补齐）
        primary_tab = "设置横封面" if (cov_w > cov_h > 0) else "设置竖封面"
        err = await _apply_one_orientation(primary_tab)
        if err:
            return err
        # 若优先设置了横封面，再独立开窗补齐主信息流展示的「设置竖封面」（best-effort，不影响主封面成功）
        if primary_tab == "设置横封面":
            await human_wait(page, 800)
            sec_err = await _apply_one_orientation("设置竖封面")
            if sec_err:
                _log(f"补设抖音竖封面未完全命中(已保留横封面): {sec_err}")
                try:
                    if await _find_douyin_cover_modal(page) is not None:
                        await page.keyboard.press("Escape")
                        await human_wait(page, 300)
                except Exception:
                    pass
        _log("已完成抖音自定义视频封面设置")
        return ""
    except Exception as exc:
        return f"设置抖音自定义封面异常: {exc!r}"
    finally:
        fc_state["cover_file"] = ""
        try:
            if await _find_douyin_cover_modal(page) is not None:
                await page.keyboard.press("Escape")
                await human_wait(page, 300)
        except Exception:
            pass
        try:
            cover_cm.__exit__(None, None, None)
        except Exception:
            pass


async def _confirm_published_on_manage(page, title: str, *, attempts: int = 4) -> bool:
    """当只看到 toast 而未收到 create_v2/跳转时，进作品管理页核实是否真实入库。"""
    needle = str(title or "").strip()[:30]
    if not needle:
        return False
    try:
        await page.goto(MANAGE_URL, wait_until="domcontentloaded", timeout=30000)
    except Exception:
        return False
    for index in range(max(1, attempts)):
        try:
            loc = page.get_by_text(needle, exact=False).first
            if await loc.count() and await loc.is_visible():
                return True
        except Exception:
            pass
        if index + 1 < attempts:
            await human_wait(page, 2000)
    return False


async def _dump_radios(page) -> None:
    """把页面上疑似单选项/可点标签的真实文案打出来,便于按实际文案校准。"""
    try:
        texts = await page.eval_on_selector_all(
            'label, [role="radio"], .semi-radio, .semi-radio-addon, [class*="radio"]',
            "els => els.map(e => (e.innerText||'').trim()).filter(t => t && t.length <= 12)")
        seen, out = set(), []
        for t in texts:
            if t not in seen:
                seen.add(t); out.append(t)
        _log(f"页面可选项文案候选: {out[:40]}")
    except Exception as e:
        _log(f"枚举单选项失败: {e!r}")


async def _choose_radio(page, label: str) -> bool:
    """点一个单选项。**只走安全精确策略**,绝不 force / 不点任意祖先 ——
    否则可能误点「继续添加/封面」等触发系统选图框的按钮,卡死自动化。"""
    # 1) 无障碍 role=radio(Semi 给单选组件挂 role)
    try:
        loc = page.get_by_role("radio", name=label, exact=True)
        if await loc.count():
            first_radio = loc.first
            await first_radio.scroll_into_view_if_needed(timeout=2000)
            try:
                if await first_radio.is_checked():
                    _log(f"已选发布设置「{label}」(role-checked)")
                    return True
            except Exception:
                pass
            await DEFAULT_HUMAN_ENGINE.click_locator(first_radio, page=page, timeout=2500)
            _log(f"已选发布设置「{label}」(role)")
            return True
    except Exception:
        pass
    # 2) 仅在 Semi 单选组件内、且整项文本恰等于 label 的元素上点(不碰其它任何东西)
    try:
        radios = page.locator('label.semi-radio, .semi-radio, label[class*="radio"]')
        n = await radios.count()
        for i in range(n):
            r = radios.nth(i)
            try:
                txt = ((await r.inner_text()) or "").strip()
            except Exception:
                continue
            if txt == label:
                await r.scroll_into_view_if_needed(timeout=2000)
                await DEFAULT_HUMAN_ENGINE.click_locator(r, page=page, timeout=2000)
                _log(f"已选发布设置「{label}」(semi-radio)")
                return True
    except Exception:
        pass
    _log(f"⚠️ 未点中发布设置「{label}」(已安全跳过,不乱点)—— 打印页面实际可选项供校准:")
    await _dump_radios(page)
    return False


def _fix_latin1_utf8(text: str) -> str:
    """Repair HTTP header UTF-8 bytes decoded as Latin-1."""
    raw = str(text or "").strip()
    if not raw or any(ord(ch) > 0xFF for ch in raw):
        return raw
    try:
        return raw.encode("latin1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return raw


def _parse_passport_decision(headers: dict) -> str:
    """Parse Douyin create response's ``x-tt-verify-passport-decision`` header."""
    raw = ""
    for key, value in (headers or {}).items():
        if str(key).lower() == "x-tt-verify-passport-decision":
            raw = str(value or "").strip()
            break
    if not raw:
        return ""
    decision = None
    for candidate in (_fix_latin1_utf8(raw), raw):
        try:
            parsed_top = json.loads(candidate)
        except Exception:
            continue
        if isinstance(parsed_top, dict):
            decision = parsed_top
            break
    if not isinstance(decision, dict):
        return "需要安全验证"
    hint = ""
    common = decision.get("common_params")
    if isinstance(common, dict) and common.get("copywriting"):
        copy_raw = str(common.get("copywriting") or "")
        for candidate in (
            _fix_latin1_utf8(copy_raw),
            copy_raw,
            copy_raw.encode("latin1", errors="ignore").decode("utf-8", errors="ignore"),
        ):
            try:
                parsed = json.loads(candidate)
            except Exception:
                continue
            if isinstance(parsed, dict):
                t = _fix_latin1_utf8(parsed.get("title") or "")
                d = _fix_latin1_utf8(parsed.get("desc") or "")
                hint = f"{t}：{d}" if (t and d) else (t or d)
                break
    ways = decision.get("verify_way_name_list")
    if isinstance(ways, str) and ways.strip():
        labels = [_VERIFY_WAY_LABELS.get(w.strip(), w.strip())
                  for w in ways.split(",") if w.strip()]
        if labels:
            way_txt = "、".join(labels)
            hint = f"{hint}（可通过 {way_txt} 完成验证）" if hint else f"可通过 {way_txt} 完成验证"
    return hint or "需要安全验证"


def _parse_create_payload(payload: object) -> tuple[bool, str, str]:
    """Parse ``aweme/create(_v2)`` JSON response -> ``(accepted, post_id, reject_msg)``."""
    if not isinstance(payload, dict):
        return False, "", ""
    status_code = payload.get("status_code")
    status_msg = str(payload.get("status_msg") or "").strip()
    if status_code == 0 or status_code == "0" or status_msg == "视频已发布":
        post_id = str(payload.get("item_id") or "").strip()
        if not post_id and isinstance(payload.get("aweme"), dict):
            post_id = str(payload["aweme"].get("aweme_id") or "").strip()
        if not post_id:
            post_id = str(payload.get("postId") or "").strip()
        return True, post_id, ""
    reject_msg = status_msg or (f"status_code={status_code}" if status_code is not None else "")
    return False, "", reject_msg


async def _set_upload_files(page, media_type: str, want: List[str]) -> None:
    selectors = _IMAGE_INPUTS if media_type == "images" else _VIDEO_INPUTS
    last_error = None
    for selector in selectors:
        try:
            locator = page.locator(selector).first
            if await locator.count():
                await locator.set_input_files(want, timeout=15000)
                return
        except Exception as exc:
            last_error = exc
            continue
    if last_error is not None:
        raise last_error
    await page.locator('input[type="file"]').first.set_input_files(want, timeout=15000)


async def _apply_publish_settings(page, visibility: str, allow_save: bool) -> str:
    """设置「谁可以看」「保存权限」。公开 / 允许为抖音默认值；非默认失败时阻止提交。"""
    vis_label = {"friends": "好友可见", "private": "仅自己可见"}.get(visibility, "")
    if vis_label and not await _choose_radio(page, vis_label):
        return f"未能设置抖音可见范围「{vis_label}」，已停止提交以保留你的权限设置"
    if not allow_save and not await _choose_radio(page, "不允许"):
        return "未能设置抖音「不允许保存」，已停止提交以保留你的权限设置"
    return ""


def _is_submit_api_path(path: str, *, save_as_draft: bool) -> bool:
    if save_as_draft:
        return any(seg in path for seg in (
            "/web/api/media/draft/",
            "/aweme/v1/creator/item/draft",
            "/web/api/media/aweme/draft",
            "/draft/save",
        ))
    return any(seg in path for seg in (
        "/web/api/media/aweme/create",
        "/aweme/v1/creator/item/create",
        "/web/api/media/item/create",
    ))


def _is_publish_redirect_url(url: str, *, save_as_draft: bool) -> bool:
    cur = str(url or "")
    if "/content/manage" in cur or "/publish-result" in cur:
        return True
    if save_as_draft and "/content/draft" in cur:
        return True
    return False


async def publish_douyin(mgr: BrowserManager, identity: Identity,
                         storage_state_json: str, media_type: str, title: str,
                         desc: str, media_paths: List[str], topics: str = "",
                         visibility: str = "public", allow_save: bool = True,
                         cover_path: str = "", save_as_draft: bool = False,
                         headed: bool = True, timeout_seconds: int = 300,
                         upload_timeout_seconds: int = DEFAULT_UPLOAD_TIMEOUT_SECONDS,
                         on_submit: Callable[[], object | Awaitable[object]] | None = None,
                         on_stage: Callable[[str], object | Awaitable[object]] | None = None,
                         ) -> Tuple[bool, str, str]:
    """发布一条抖音作品（支持自定义视频封面与暂存草稿箱）。返回 (ok, result_url, error)。
    storage_state_json 仅用于校验(实际登录态在该账号持久 profile 里)。
    visibility: public 公开 | friends 好友可见 | private 仅自己可见;allow_save: 是否允许他人保存。"""
    files = [str(Path(p)) for p in media_paths if p and Path(p).exists()]
    if not files:
        return False, "", "没有可用的本地媒体文件(路径不存在)"
    tags = [t.strip().lstrip("#") for t in (topics or "").split(",") if t.strip()]
    # 抖音正文 = 简介 + 话题(话题写进正文,发布时自动识别 #; 抖音视频与图文作品描述上限均为 1000 字)
    body = ((desc or "") + ("\n" + " ".join(f"#{t}" for t in tags) if tags else "")).strip()[:1000]

    ctx = await mgr.open_headed(identity)
    page = await ctx.new_page()

    # 保险:平时用 set_input_files(不触发 filechooser),意外 filechooser 自动取消避免卡死；
    # 主动上传自定义封面期间由 fc_state["cover_file"] 接管并注入封面图。
    fc_state = {"cover_file": "", "handled": 0}

    def _fc_guard(fc):
        async def _handle():
            try:
                target_cover = fc_state.get("cover_file") or ""
                if target_cover:
                    fc_state["handled"] += 1
                    await fc.set_files(target_cover)
                else:
                    await fc.set_files([])
            except Exception:
                pass
        asyncio.ensure_future(_handle())
    try:
        page.on("filechooser", _fc_guard)
    except Exception:
        pass

    submitted = {"clicked": False}
    create_state = {
        "request_seen": False,
        "submitting_seen": False,
        "seen": False,
        "accepted": False,
        "post_id": "",
        "rejected": "",
        "verify_hint": "",
    }

    def on_request(request):
        try:
            if not submitted["clicked"]:
                return
            if str(getattr(request, "method", "") or "").upper() != "POST":
                return
            path = urlparse(str(request.url or "")).path.lower()
            if _is_submit_api_path(path, save_as_draft=save_as_draft):
                create_state["request_seen"] = True
        except Exception:
            return

    async def on_response(response):
        try:
            if not submitted["clicked"]:
                return
            if str(getattr(response.request, "method", "") or "").upper() != "POST":
                return
            path = urlparse(str(response.url or "")).path.lower()
            if not _is_submit_api_path(path, save_as_draft=save_as_draft):
                return
            create_state["request_seen"] = True
        except Exception:
            return
        try:
            hint = _parse_passport_decision(getattr(response, "headers", None) or {})
            if hint:
                create_state["seen"] = True
                create_state["verify_hint"] = hint
        except Exception:
            pass
        try:
            payload = await response.json()
        except Exception:
            if int(getattr(response, "status", 200) or 200) >= 400 and not create_state["verify_hint"]:
                create_state["seen"] = True
                create_state["rejected"] = f"HTTP {response.status}"
            return
        if save_as_draft and isinstance(payload, dict):
            code = payload.get("status_code")
            if code is None:
                code = payload.get("err_no")
            if code in (0, "0", None):
                create_state["seen"] = True
                create_state["accepted"] = True
                return
        accepted, post_id, reject_msg = _parse_create_payload(payload)
        create_state["seen"] = True
        if accepted:
            create_state["accepted"] = True
            if post_id:
                create_state["post_id"] = post_id
        elif reject_msg:
            create_state["rejected"] = reject_msg

    try:
        page.on("request", on_request)
    except Exception:
        pass
    try:
        page.on("response", on_response)
    except Exception:
        pass

    ok, result_url, error = False, "", ""
    try:
        url = IMAGE_URL if media_type == "images" else UPLOAD_URL
        _log(f"打开发布页 {url} (media_type={media_type}, files={len(files)})")
        await page.goto(url, wait_until="domcontentloaded", timeout=40000)
        await human_wait(page, 3000)
        if "passport" in page.url or "/login" in page.url:
            await _dump(page, "loggedout")
            return False, "", "logged_out:抖音创作平台未登录,请先在账号页点「创作者登录」"
        await _notify_stage(on_stage, "正在打开发布页并上传媒体…")
        if media_type == "images":
            await _click_first(page, _TAB_IMAGE, timeout=2000)
            await human_wait(page, 1200)
        eff_upload_timeout = max(60, int(upload_timeout_seconds or DEFAULT_UPLOAD_TIMEOUT_SECONDS))
        target_files = files if media_type == "images" else files[:1]
        size_label = format_media_size(target_files)
        net_monitor = attach_upload_activity_monitor(page)
        try:
            await _set_upload_files(page, media_type, target_files)
            _log("已提交文件,等待上传/转码…")
        except Exception as e:
            net_monitor.detach()
            await _dump(page, "nofileinput")
            return False, "", f"上传文件失败(未找到文件输入框?): {e!r}"

        try:
            # 等表单编辑器挂载后先关闭引导气泡并填表，再确认上传进度条完成
            await _notify_stage(on_stage, "正在等待编辑表单加载…")
            edit_timeout = (
                min(300_000, max(120_000, eff_upload_timeout * 1000 // 3))
                if media_type == "video"
                else 60_000
            )
            if not await _wait_editor(page, edit_timeout):
                await _dump(page, "noeditor")
                return False, "", ("上传后未进入编辑页(视频可能仍在转码或上传失败)。"
                                   "请在弹出的窗口里查看,或到抖音创作平台重试。")
            _log(f"已进入编辑页 url={page.url}")
            await _notify_stage(on_stage, "正在填写作品标题、简介与发布设置…")
            await human_wait(page, 800)
            await _dismiss_guides(page)

            if title:
                title_cap = 20 if media_type == "images" else 30
                await _fill_first(page, _TITLE_SEL, title.strip()[:title_cap])
                await human_wait(page, 400)
            if body:
                if not await _fill_first(page, _DESC_SEL, body):
                    await _dump(page, "nodesc")
                    return False, "", "已进入发布页，但未能填入作品简介(选择器可能改版)"
                await _dismiss_mention_suggest(page)
            await human_wait(page, 800)

            # 发布设置:谁可以看 / 保存权限(非默认设置失败时阻止提交，防止隐私外泄)
            setting_err = await _apply_publish_settings(page, visibility, allow_save)
            if setting_err:
                await _dump(page, "settingsfail")
                return False, "", setting_err
            await human_wait(page, 600)

            upload_wait_ms = (
                eff_upload_timeout * 1000
                if media_type == "video"
                else max(60_000, min(eff_upload_timeout, 180) * 1000)
            )
            upload_err = await _wait_upload_complete(
                page, upload_wait_ms, on_stage=on_stage,
                net_monitor=net_monitor, size_label=size_label,
                media_type=media_type)
        finally:
            net_monitor.detach()
        if upload_err:
            await _dump(page, "uploaderr")
            return False, "", upload_err

        if cover_path and media_type == "video":
            cover_err = await _apply_douyin_cover(page, cover_path, fc_state, on_stage=on_stage)
            if cover_err:
                await _dump(page, "coverfail")
                return False, "", cover_err
            await human_wait(page, 600)

        await _dismiss_guides(page)
        await _dismiss_mention_suggest(page)
        action_label = "暂存离开" if save_as_draft else "发布"
        want_labels = _DRAFT_LABELS if save_as_draft else _PUBLISH_LABELS
        await _notify_stage(on_stage, f"正在准备自动点击「{action_label}」…")
        # 轮询等目标按钮真正可用(排除 Semi 禁用态),最多 ~90s
        btn = None
        btn_polls = max(2, min(45, int(timeout_seconds)))
        for _ in range(btn_polls):
            btn = await _primary_publish_button(page, save_as_draft=save_as_draft)
            if btn is not None:
                break
            await human_wait(page, 2000)
        if btn is None:
            await _dump(page, "nodraftbtn" if save_as_draft else "nobtn")
            return False, "", f"未找到可用的「{action_label}」按钮(可能仍在上传或发布页改版)。已存诊断截图到 data/debug/。"
        # 用自然滚轮脉冲将底栏滚入视口，避免 0ms 瞬移滚屏；滚轮未到位时再温和回退
        scrolled = await DEFAULT_HUMAN_ENGINE.scroll_to_locator(btn, page=page, timeout=3000)
        if not scrolled:
            try:
                await btn.scroll_into_view_if_needed(timeout=3000)
            except Exception:
                pass
        # 模拟真人在点「发布」前扫一眼发布设置与底栏的审阅停顿
        await DEFAULT_HUMAN_ENGINE.pause(0.95, 2.25)
        # 滚动与停顿后若页面动态变化，再次核验目标按钮仍为预期文案且未失效
        if not await _button_is_clickable(btn, want_labels):
            btn = await _primary_publish_button(page, save_as_draft=save_as_draft)
            if btn is None:
                await _dump(page, "nodraftbtn" if save_as_draft else "nobtn")
                return False, "", f"滚动后未找到可用的「{action_label}」按钮，已停止提交。已存诊断截图到 data/debug/。"
        await _notify_submit(on_submit)
        submitted["clicked"] = True
        try:
            await DEFAULT_HUMAN_ENGINE.click_locator(btn, page=page, timeout=5000)
            _log(f"已点击{action_label}按钮")
            await _notify_stage(on_stage, f"已点击「{action_label}」，等待抖音确认…")
        except Exception:
            await _dump(page, "clickfail")
            return False, "", (f"write_uncertain:{action_label}按钮点击状态未知(可能已被触发或被弹层遮挡)，"
                               "请先到抖音创作平台核对，系统不会自动重发。")

        # 成功判定 + 风控验证等待:必须依赖服务端响应、页面真实跳转 /content/manage(/publish-result)，
        # 或严格成功文案+管理页实查，绝不单靠页面宽泛文本("已发布/审核中")假阳性结束。
        ok = False
        deadline = float(max(1, int(timeout_seconds)))
        waited, verify_notified, toast_seen_at, retried_click = 0.0, False, None, False
        retry_after = float(DEFAULT_HUMAN_ENGINE.rng.uniform(8.5, 12.5))
        success_kw = _DRAFT_SUCCESS_KW if save_as_draft else _SUCCESS_KW
        while waited < deadline:
            if create_state["accepted"] and (save_as_draft or create_state["post_id"]):
                ok = True
                _log(f"命中抖音{action_label}响应 postId={create_state['post_id']}")
                break
            if _is_publish_redirect_url(page.url, save_as_draft=save_as_draft):
                # 留短窗口让同批 response.json() 完成读取，避免误判或丢失 postId
                await human_wait(page, 500)
                if not create_state["rejected"]:
                    ok = True
                    _log(f"页面已跳转管理页 url={page.url}")
                    break
            if not create_state["submitting_seen"] and await _visible_any(page, ("正在发布",)):
                create_state["submitting_seen"] = True
            if create_state["verify_hint"] and not verify_notified:
                verify_notified = True
                await _dump(page, "verify")
                msg = (f"需要人工安全验证（{create_state['verify_hint']}），"
                       "请在弹出的浏览器窗口里完成短信验证码或原设备扫码")
                await _notify_stage(on_stage, msg)
                _log(f"⚠️ 抖音要求人工验证: {create_state['verify_hint']}")
            vkw = await _visible_any(page, _VERIFY_KW)
            if vkw and not verify_notified:
                verify_notified = True
                await _dump(page, "verify")
                await _notify_stage(
                    on_stage,
                    f"需要人工安全验证（页面提示「{vkw}」），请在弹出的浏览器窗口里完成短信验证码或原设备扫码",
                )
                _log(f"⚠️ 抖音要求人工验证「{vkw}」—— 请在弹出的浏览器窗口里完成"
                     f"(输入短信验证码 / 扫码 / 滑块),完成后本流程会自动继续,最多等 {int(deadline)}s")
            if create_state["rejected"] and not verify_notified and not create_state["verify_hint"]:
                await _dump(page, "rejected")
                error = (f"write_uncertain:抖音返回{action_label}异常({create_state['rejected']})，"
                         "请到创作中心确认后再操作，系统不会自动重发")
                break
            blocked = await _visible_any(page, _BLOCKED_KW)
            if blocked and not verify_notified and not create_state["verify_hint"] and not create_state["accepted"]:
                png = await _dump(page, "blocked")
                error = (f"write_uncertain:抖音{action_label}受阻（页面提示：{blocked}），"
                         f"请到抖音创作中心确认（系统不会自动重发）。"
                         f"{'诊断截图: ' + png if png else ''}")
                break
            hit = await _visible_any(page, success_kw)
            if hit and not create_state["rejected"]:
                if save_as_draft or create_state["accepted"]:
                    ok = True
                    _log(f"命中成功文案「{hit}」")
                    break
                if toast_seen_at is None:
                    toast_seen_at = waited
                    _log(f"看到提示「{hit}」，继续等待跳转或 postId 确认…")
                elif waited - toast_seen_at >= 6:
                    if await _confirm_published_on_manage(page, title):
                        ok = True
                        _log(f"已在作品管理页核实标题「{title[:12]}」")
                    else:
                        png = await _dump(page, "unconfirmed")
                        error = ("write_uncertain:页面出现提示「" + hit
                                 + "」但未收到 postId 且作品管理未检出本次标题，"
                                 "请到抖音「作品管理」手动核对（系统不会自动重发）。"
                                 + (f"诊断截图: {png}" if png else ""))
                    break
            # 若点击后 8.5~12.5s 既无提交 POST、也无「正在发布」/验证弹窗/成功提示/页面跳转，且页面仍停在编辑页且按钮可用，
            # 说明初次点击可能因页面重排或轻弹层吞点未生效，安全重新定位并补点一次（绝不在已发请求时重发）。
            if (
                not retried_click
                and waited >= retry_after
                and not create_state["request_seen"]
                and not create_state["seen"]
                and not create_state["submitting_seen"]
                and not verify_notified
                and not create_state["verify_hint"]
                and toast_seen_at is None
                and "/content/post/" in str(page.url or "")
            ):
                prog_now, busy_now = await _is_upload_busy(page)
                if not prog_now and not busy_now:
                    retried_click = True
                    await _dismiss_guides(page)
                    await _dismiss_mention_suggest(page)
                    retry_btn = await _primary_publish_button(page, save_as_draft=save_as_draft)
                    if retry_btn is not None:
                        try:
                            await DEFAULT_HUMAN_ENGINE.pause(0.35, 0.85)
                            await DEFAULT_HUMAN_ENGINE.click_locator(retry_btn, page=page, timeout=5000)
                            _log(f"初次点击「{action_label}」后未收到提交请求或状态变化，已重新定位并补点一次")
                            await _notify_stage(on_stage, f"未检测到提交响应，已重新点击「{action_label}」，等待抖音确认…")
                        except Exception as exc:
                            _log(f"补点「{action_label}」异常: {exc!r}")
            poll_ms = 700 if waited < 12.0 else 2000
            waited += await human_wait(page, poll_ms)
        if ok:
            if not save_as_draft and create_state["post_id"].isdigit() and visibility != "private":
                result_url = f"https://www.douyin.com/video/{create_state['post_id']}"
            elif _is_publish_redirect_url(page.url, save_as_draft=save_as_draft):
                result_url = str(page.url)
            else:
                result_url = MANAGE_URL
            _log(f"{action_label}成功 url={result_url}")
        elif not error and (verify_notified or create_state["verify_hint"]):
            hint = create_state["verify_hint"] or "短信验证码/扫码"
            error = (f"write_uncertain:发布被抖音风控拦下,需人工验证({hint}),"
                     "但在等待时间内未完成。请先到抖音创作平台核对是否已发布，系统不会自动重发。")
        elif not error:
            png = await _dump(page, "unconfirmed")
            error = ("write_uncertain:已点发布但未在页面确认到成功信号。请到抖音创作平台「作品管理」看是否已在列表"
                     "(视频常直接进审核中)；若确实没发出去,把 data/debug 里最新一张 "
                     f"dy_publish_unconfirmed_*.png {'('+png+') ' if png else ''}发我校准选择器。")
    except asyncio.CancelledError:
        raise
    except Exception as e:
        try:
            await _dump(page, "exception")
        except Exception:
            pass
        prefix = "write_uncertain:" if submitted["clicked"] else ""
        error = f"{prefix}发布异常: {e!r}"
    finally:
        try:
            page.remove_listener("request", on_request)
        except Exception:
            pass
        try:
            page.remove_listener("response", on_response)
        except Exception:
            pass
        try:
            page.remove_listener("filechooser", _fc_guard)
        except Exception:
            pass
        try:
            await ctx.close()
        except Exception:
            pass
    return ok, result_url, error
