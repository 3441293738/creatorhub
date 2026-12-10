"""Reviewed Xiaohongshu selector catalog with secret-free diagnostics."""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Literal, Mapping
from urllib.parse import urlsplit


@dataclass(frozen=True)
class SelectorCandidate:
    name: str
    kind: Literal["css", "text"]
    value: str
    exact: bool = False


def _css(name: str, value: str) -> SelectorCandidate:
    return SelectorCandidate(name=name, kind="css", value=value)


def _text(name: str, value: str, *, exact: bool = False) -> SelectorCandidate:
    return SelectorCandidate(
        name=name, kind="text", value=value, exact=exact)


SELECTOR_GROUPS: Mapping[str, tuple[SelectorCandidate, ...]] = MappingProxyType({
    "publish.kind.image": (
        _text("image_upload_text", "上传图文"),
        _css("image_tab_role", '[role="tab"]:has-text("图文")'),
        _text("image_text", "图文"),
    ),
    "publish.kind.video": (
        _text("video_upload_text", "上传视频"),
        _css("video_tab_role", '[role="tab"]:has-text("视频")'),
        _text("video_text", "视频"),
    ),
    "publish.file": (
        # Current creator builds mount more than one hidden file input. Prefer
        # the upload input selected by class/accept before the generic fallback.
        _css("publish_upload_input", "input.upload-input"),
        _css("publish_image_accept", 'input[type="file"][accept*="image"]'),
        _css("publish_video_accept", 'input[type="file"][accept*="video"]'),
        _css("publish_file_input", 'input[type="file"]'),
    ),
    "publish.title": (
        _css("title_placeholder", 'input[placeholder*="标题"]'),
        _css("title_textarea_id", "#title-textarea"),
        _css("title_textarea_placeholder", 'textarea[placeholder*="标题"]'),
        _css("title_d_input_container", "div.d-input input"),
        _css("title_d_input", "input.d-text"),
        _css("title_d_text_input", ".d-text input"),
        _css("title_c_input_inner", "input.c-input_inner"),
    ),
    "publish.body": (
        # Part of the July/August 2026 rollout moved from Quill to TipTap.
        # Specific editor selectors must precede the broad contenteditable
        # fallback so title scaffolding is never selected as the body.
        _css(
            "body_role_textbox",
            'div[role="textbox"][contenteditable="true"]',
        ),
        _css("body_tiptap", 'div.tiptap[contenteditable="true"]'),
        _css(
            "body_tiptap_prosemirror",
            'div.tiptap.ProseMirror[contenteditable="true"]',
        ),
        _css(
            "body_prosemirror",
            'div.ProseMirror[contenteditable="true"]',
        ),
        _css(
            "body_description_placeholder",
            '[contenteditable="true"][data-placeholder*="正文"]',
        ),
        _css("body_ql_editor", ".ql-editor"),
        _css("body_post_textarea", "#post-textarea"),
        _css("body_contenteditable", '[contenteditable="true"]'),
        _css("body_textarea", "textarea"),
    ),
    "publish.submit": (
        _css("publish_web_component", "xhs-publish-btn"),
        _css("publish_page_red_button", ".publish-page-publish-btn button.bg-red"),
        _css("publish_page_button", '.publish-page-publish-btn button:has-text("发布"):not(:has-text("暂存")):not(:has-text("笔记"))'),
        _css("publish_submit_red_button", "div.submit button.bg-red"),
        _css("publish_submit_button", 'div.submit button:has-text("发布"):not(:has-text("暂存"))'),
        _css("publish_button", 'button:text-is("发布")'),
        _text("publish_note_text", "发布笔记"),
    ),
    "publish.draft": (
        _css("publish_draft_web_component", 'xhs-publish-btn[is-save-draft="true"], xhs-publish-btn, rednote-publish-btn'),
        _css("publish_draft_leave_btn", 'button:has-text("暂存离开")'),
        _css("publish_draft_save_btn", 'button:has-text("存草稿")'),
        _css("publish_draft_save2_btn", 'button:has-text("保存草稿")'),
        _css("publish_draft_submit_btn", '.submit button.cancel, .publish-page-publish-btn button.cancel'),
        _text("publish_draft_leave_text", "暂存离开", exact=True),
        _text("publish_draft_save_text", "存草稿", exact=True),
    ),
    "publish.cover_trigger": (
        # 2026 creator.xiaohongshu.com video publish page:
        # Static heading is `div.cover-plugin-title` ("设置封面"); clickable cover card
        # is `div.cover-plugin-preview div.default` whose hover reveals `div.cover-edit-entry` ("编辑封面").
        # Legacy layouts use `div.upload-cover` or `div.noCover.uploadCover`.
        _css("cover_edit_entry", "div.cover-edit-entry"),
        _css("cover_plugin_default", "div.cover-plugin-preview div.default"),
        _css("cover_upload_div", "div.upload-cover"),
        _css("cover_nocover_upload", "div.noCover.uploadCover"),
        _css("cover_plugin_default_pointer", "div.cover-plugin-preview div.default.pointer"),
        _css("cover_edit_btn", '.cover-container :text-is("编辑封面"), .cover-container :text-is("修改封面")'),
        _css("cover_change_btn", '.cover-container :text-is("更换封面")'),
        _css("cover_upload_btn", '.cover-container :text-is("上传封面")'),
        _css("cover_any_edit_btn", 'button:has-text("编辑封面"), button:has-text("修改封面")'),
        _css("cover_any_change_btn", 'button:has-text("更换封面")'),
        _css("cover_class_upload", '[class*="upload-cover"], [class*="uploadCover"]'),
        _css("cover_class_edit", '[class*="cover-edit-entry"], [class*="cover-edit"], [class*="edit-cover"]'),
        _text("cover_edit_new_text", "编辑封面", exact=True),
        _text("cover_edit_text", "修改封面", exact=True),
        _text("cover_change_text", "更换封面", exact=True),
        _text("cover_upload_cover_text", "上传封面", exact=True),
    ),
    "publish.cover_upload": (
        _css("cover_modal_upload_tab", '.d-modal :text-is("上传封面"), [role="dialog"] :text-is("上传封面")'),
        _css("cover_modal_local_btn", '.d-modal :text-is("本地上传"), [role="dialog"] :text-is("本地上传")'),
        _css("cover_modal_upload_img", '.d-modal :text-is("上传图片"), [role="dialog"] :text-is("上传图片")'),
        _css("cover_modal_custom_tab", '.d-modal :text-is("自定义封面"), [role="dialog"] :text-is("自定义封面")'),
        _text("cover_upload_text", "上传封面", exact=True),
        _text("cover_local_text", "本地上传", exact=True),
    ),
    "publish.cover_confirm": (
        _css("cover_modal_footer_confirm", 'div.d-modal-footer :text-is("确定"), div.d-modal-footer button:has-text("确定")'),
        _css("cover_modal_footer_done", 'div.d-modal-footer :text-is("完成"), div.d-modal-footer button:has-text("完成")'),
        _css("cover_modal_footer_ok", 'div.d-modal-footer :text-is("确认"), div.d-modal-footer button:has-text("确认")'),
        _css("cover_modal_confirm_btn", '.d-modal button:has-text("确定"), [role="dialog"] button:has-text("确定")'),
        _css("cover_modal_done_btn", '.d-modal button:has-text("完成"), [role="dialog"] button:has-text("完成")'),
        _css("cover_modal_ok_btn", '.d-modal button:has-text("确认"), [role="dialog"] button:has-text("确认")'),
        _css("cover_modal_confirm_span", '.d-modal :text-is("确定"), [role="dialog"] :text-is("确定")'),
        _css("cover_modal_done_span", '.d-modal :text-is("完成"), [role="dialog"] :text-is("完成")'),
        _text("cover_confirm_text", "确定", exact=True),
        _text("cover_done_text", "完成", exact=True),
    ),
    "publish.progress": (
        _css(
            "upload_progress_class",
            '[class*="upload"][class*="progress"]',
        ),
        _css("upload_progress_role", '[role="progressbar"]'),
        _css("img_upload_area_uploading", ".img-upload-area .uploading"),
        _css("img_list_uploading", ".img-list .img-container .uploading"),
        _text("upload_in_progress_text", "上传中"),
        _text("upload_processing_text", "处理中"),
    ),
    "comment.trigger": (
        # Xiaohongshu's explore note detail page renders a collapsed .engage-bar
        # where .not-active.inner-when-not-active overlays p#content-textarea
        # until clicked to expand the composer and reveal button.submit.
        _css(
            "comment_trigger_not_active",
            ".engage-bar .not-active.inner-when-not-active",
        ),
        _css(
            "comment_trigger_inner_not_active",
            ".engage-bar .inner-when-not-active",
        ),
        _css(
            "comment_trigger_content_edit_not_active",
            "div.input-box div.content-edit .not-active",
        ),
        _css(
            "comment_trigger_say_something",
            '.engage-bar .content-edit:has-text("说点什么")',
        ),
        _css(
            "comment_trigger_chat_wrapper",
            ".engage-bar .chat-wrapper",
        ),
    ),
    "comment.editor": (
        # Live Xiaohongshu explore detail pages mount p#content-textarea.content-input
        # inside .engage-bar > .input-box > .content-edit without a placeholder attribute.
        _css(
            "comment_editor_content_textarea_id",
            '#content-textarea[contenteditable="true"]',
        ),
        _css(
            "comment_editor_content_textarea",
            "#content-textarea",
        ),
        _css(
            "comment_editor_content_input",
            'div.input-box div.content-edit p.content-input[contenteditable="true"]',
        ),
        _css(
            "comment_editor_engage_bar_contenteditable",
            '.engage-bar .content-edit [contenteditable="true"]',
        ),
        _css(
            "comment_editor_input_box_contenteditable",
            'div.input-box [contenteditable="true"]',
        ),
        _css(
            "comment_editor_contenteditable_say",
            '[contenteditable="true"][placeholder*="说点什么"]',
        ),
        _css(
            "comment_editor_contenteditable_data_placeholder",
            '[contenteditable="true"][data-placeholder*="说点什么"], '
            '[contenteditable="true"][data-placeholder*="评论"]',
        ),
        _css(
            "comment_editor_contenteditable",
            '[contenteditable="true"][placeholder*="评论"]',
        ),
        _css("comment_editor_textarea", 'textarea[placeholder*="评论"]'),
        _css(
            "comment_input_contenteditable",
            '[class*="comment-input"] [contenteditable="true"]',
        ),
        _css("comment_textarea", '[class*="comment"] textarea'),
    ),
    "comment.submit": (
        _css("comment_engage_bar_submit", ".engage-bar button.submit"),
        _css("comment_bottom_submit", "div.bottom button.submit"),
        _css("comment_engage_bar_send", '.engage-bar button:has-text("发送")'),
        _css("comment_submit_class", "button.btn.submit"),
        _css("comment_send_button", 'button:has-text("发送")'),
        _css("comment_send_class", '[class*="comment-send"]'),
        _css("comment_submit_button", 'button[type="submit"]'),
        _text("comment_send_text", "发送"),
    ),
    "dm.entry": (
        _text("dm_entry_private_message", "私信"),
        _text("dm_entry_send_message", "发消息"),
        _text("dm_entry_send_private_message", "发私信"),
    ),
    "dm.editor": (
        _css("dm_editor_web_chat", '.xhs-im-input-bar-editor[contenteditable="true"]'),
        _css("dm_editor_web_chat_class", '[class*="xhs-im-input-bar-editor"][contenteditable="true"]'),
        _css("dm_editor_send_textarea", 'textarea[placeholder*="发送"]'),
        _css(
            "dm_editor_send_contenteditable",
            'div[contenteditable="true"][placeholder*="发送"]',
        ),
        _css("dm_editor_private_textarea", 'textarea[placeholder*="私信"]'),
        _css("dm_editor_contenteditable", 'div[contenteditable="true"]'),
        _css("dm_editor_textarea", "textarea"),
        _css("dm_editor_text_input", 'input[type="text"]'),
    ),
    "dm.submit": (
        _css("dm_submit_web_chat", '[class*="xhs-im-input-bar"] [class*="send"]'),
        _css("dm_submit_button", 'button:has-text("发送")'),
        _css("dm_submit_text", 'span:has-text("发送")'),
        _css("dm_submit_class", ".send-btn"),
    ),
})


def selector_candidates(group: str) -> tuple[SelectorCandidate, ...]:
    try:
        return SELECTOR_GROUPS[group]
    except KeyError as exc:
        raise KeyError(f"未知的小红书选择器语义组: {group}") from exc


def candidate_locator(page: Any, candidate: SelectorCandidate) -> Any:
    if candidate.kind == "text":
        return page.get_by_text(
            candidate.value, exact=candidate.exact).first
    return page.locator(candidate.value).first


async def find_present(page: Any, group: str) -> tuple[Any | None, str]:
    for candidate in selector_candidates(group):
        try:
            locator = candidate_locator(page, candidate)
            if int(await locator.count()) > 0:
                return locator, candidate.name
        except Exception:
            continue
    return None, ""


async def find_visible(
        page: Any, group: str, *,
        require_enabled: bool = False) -> tuple[Any | None, str]:
    for candidate in selector_candidates(group):
        try:
            locator = candidate_locator(page, candidate)
            if int(await locator.count()) <= 0 or not await locator.is_visible():
                continue
            if require_enabled and not await locator.is_enabled():
                continue
            return locator, candidate.name
        except Exception:
            continue
    return None, ""


def _safe_page_location(page: Any) -> str:
    try:
        raw_url = str(getattr(page, "url", "") or "")
        parsed = urlsplit(raw_url)
        host = parsed.hostname or ""
        path = parsed.path or "/"
        return f"{host}{path}" if host else path
    except Exception:
        return "?"


async def selector_diagnostic(page: Any, group: str) -> str:
    entries: list[str] = []
    for candidate in selector_candidates(group):
        count_text = "?"
        visible_text = "?"
        try:
            locator = candidate_locator(page, candidate)
            count = max(0, int(await locator.count()))
            count_text = "99+" if count > 99 else str(count)
            visible_text = (
                "true" if count > 0 and await locator.is_visible() else "false")
        except Exception:
            pass
        entries.append(
            f"{candidate.name}(count={count_text},visible={visible_text})")

    try:
        closed = "true" if bool(page.is_closed()) else "false"
    except Exception:
        closed = "?"
    diagnostic = (
        f"selector_diag group={group} page={_safe_page_location(page)} "
        f"closed={closed} candidates=[{','.join(entries)}]"
    )
    return diagnostic[:1200]
