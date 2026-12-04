"""TikTok Studio video publishing through an account-scoped visible browser."""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Awaitable, Callable, Iterable, List, Tuple

from ...browser.human_interaction import DEFAULT_HUMAN_ENGINE, human_wait
from ...browser.identity import Identity
from ...browser.manager import BrowserManager
from .._submit import notify_stage as _notify_stage, notify_submit as _notify_submit
from .._upload_wait import (
    DEFAULT_UPLOAD_TIMEOUT_SECONDS,
    UploadNetworkMonitor,
    UploadProgressTracker,
    attach_upload_activity_monitor,
    format_media_size,
)

PUBLISH_URL = "https://www.tiktok.com/creator-center/upload?lang=en"
PUBLISH_URLS = (
    PUBLISH_URL,
    "https://www.tiktok.com/tiktokstudio/upload?from=webapp",
)
MANAGE_URL = "https://www.tiktok.com/tiktokstudio/content"
UPLOAD_PAGE_TIMEOUT_SECONDS = 90

_VIDEO_INPUTS = (
    'input[type="file"][accept*="video"]',
    'input[type="file"][accept*="mp4"]',
    'input[type="file"]',
)
_CAPTION_SELECTORS = (
    '[data-e2e="caption-editor"] [contenteditable="true"]',
    '[data-e2e="video-caption"] [contenteditable="true"]',
    '[contenteditable="true"][role="textbox"]',
    '[contenteditable="true"][data-lexical-editor="true"]',
    '.public-DraftEditor-content[contenteditable="true"]',
    'div[contenteditable="true"][data-placeholder]',
    'div[contenteditable="true"][aria-label*="caption" i]',
    'div[contenteditable="true"]',
    'textarea[placeholder*="caption" i]',
)
_DISMISS_DIALOG_ACTIONS = (
    ("确定取消上传", ("继续上传", "上传", "取消")),
    ("確定取消上傳", ("繼續上傳", "上傳", "取消")),
    ("Discard this upload", ("Continue uploading", "Cancel")),
    ("开启自动内容检查", ("取消", "暂不", "以后再说")),
    ("開啟自動內容檢查", ("取消", "稍後再說")),
    ("Turn on automatic content checks", ("Cancel", "Not now", "Later")),
    ("automatic content checks", ("Cancel", "Not now", "Later")),
    ("Automatische Inhaltsprüfung", ("Abbrechen", "Nicht jetzt")),
    ("vérifications automatiques", ("Annuler", "Pas maintenant")),
    ("verificações automáticas", ("Cancelar", "Agora não")),
    ("comprobaciones automáticas", ("Cancelar", "Ahora no")),
    ("在手机上预览你的视频", ("知道了", "取消", "关闭")),
    ("在手機上預覽你的影片", ("知道了", "了解", "關閉")),
    ("preview your video on mobile", ("Got it", "Cancel", "Close")),
    ("全新编辑功能已上线", ("知道了", "了解", "关闭")),
    ("全新編輯功能已上線", ("知道了", "了解", "關閉")),
    ("New editing features", ("Got it", "OK", "Close")),
    ("Neue Bearbeitungsfunktionen", ("Verstanden", "OK")),
    ("Nouvelles fonctionnalités", ("Compris", "OK")),
    ("Novos recursos de edição", ("Entendi", "OK")),
    ("Nuevas funciones de edición", ("Entendido", "OK")),
)
_SAFE_NON_COVER_MODAL_DISMISS_RE = re.compile(
    r"^\s*(?:Cancel|Not now|Got it|Skip|Dismiss|Later|Close|OK|"
    r"取消|暂不|知道了|了解|关闭|稍后|稍後|關閉|"
    r"Abbrechen|Nicht jetzt|Verstanden|Schließen|"
    r"Annuler|Pas maintenant|Compris|Fermer|"
    r"Cancelar|Agora não|Entendi|Fechar|Ahora no|Entendido|Cerrar)\s*$",
    re.IGNORECASE,
)
_SUCCESS_TEXT = (
    "Video published",
    "Your post is being processed",
    "Manage your posts",
    "Upload another video",
    "视频已发布",
    "发布成功",
    "管理作品",
)
_DRAFT_SUCCESS_TEXT = (
    "Saved to drafts",
    "Draft saved",
    "Saved as draft",
    "已保存到草稿箱",
    "草稿保存成功",
    "已存草稿",
    "保存成功",
)
def _compile_text_re(phrases: Iterable[str], *, exact: bool = True) -> re.Pattern[str]:
    body = "|".join(re.escape(p) for p in phrases)
    return re.compile(rf"^\s*(?:{body})\s*$" if exact else rf"(?:{body})", re.IGNORECASE)


_COVER_TRIGGER_TEXTS = (
    "Edit cover",
    "Change cover",
    "Select cover",
    "Upload cover",
    "编辑封面",
    "修改封面",
    "更换封面",
    "选择封面",
    "设置封面",
    "上传封面",
    "編輯封面",
    "更換封面",
    "選擇封面",
    "設定封面",
    "上傳封面",
    "カバーを編集",
    "カバーを変更",
    "カバーを選択",
    "커버 편집",
    "커버 수정",
    "커버 변경",
    "커버 선택",
    "Editar portada",
    "Cambiar portada",
    "Seleccionar portada",
    "Subir portada",
    "Modifier la couverture",
    "Changer la couverture",
    "Sélectionner une couverture",
    "Choisir une couverture",
    "Modifier l'image de couverture",
    "Modifier la miniature",
    "Cover bearbeiten",
    "Titelbild bearbeiten",
    "Cover ändern",
    "Cover auswählen",
    "Cover hochladen",
    "Editar capa",
    "Alterar capa",
    "Selecionar capa",
    "Escolher capa",
    "Carregar capa",
    "Edit sampul",
    "Ubah sampul",
    "Pilih sampul",
    "Chỉnh sửa ảnh bìa",
    "Sửa ảnh bìa",
    "Thay đổi ảnh bìa",
    "แก้ไขหน้าปก",
    "เปลี่ยนหน้าปก",
    "Изменить обложку",
    "Редактировать обложку",
    "Modifica copertina",
    "Kapağı düzenle",
    "تعديل الغلاف",
)
_COVER_TRIGGER_EXACT_RE = _compile_text_re(_COVER_TRIGGER_TEXTS, exact=True)
_COVER_TRIGGER_CONTAINS_RE = _compile_text_re(_COVER_TRIGGER_TEXTS, exact=False)

_COVER_SECTION_TEXTS = (
    "Cover",
    "封面",
    "カバー",
    "커버",
    "Portada",
    "Couverture",
    "Titelbild",
    "Capa",
    "Sampul",
    "Ảnh bìa",
    "หน้าปก",
    "Обложка",
    "Copertina",
    "Kapak",
    "الغلاف",
)
_COVER_SECTION_RE = _compile_text_re(_COVER_SECTION_TEXTS, exact=True)

_COVER_TRIGGER_SELECTORS = (
    'button[data-e2e*="edit-cover" i], button[data-e2e*="edit_cover" i], '
    'button[data-e2e*="cover-edit" i], button[data-e2e*="upload-cover" i], '
    'button[data-e2e*="select-cover" i], '
    'button[data-e2e*="cover" i]:not([data-e2e*="discover" i]):not([data-e2e*="recover" i])',
    '[role="button"][data-e2e*="edit-cover" i], [role="button"][data-e2e*="edit_cover" i], '
    '[role="button"][data-e2e*="cover-edit" i], [role="button"][data-e2e*="upload-cover" i], '
    '[role="button"][data-e2e*="cover" i]:not([data-e2e*="discover" i]):not([data-e2e*="recover" i])',
    'button[data-testid*="cover" i]:not([data-testid*="discover" i]):not([data-testid*="recover" i]), '
    '[role="button"][data-testid*="cover" i]:not([data-testid*="discover" i]):not([data-testid*="recover" i])',
    '[data-e2e*="edit-cover" i], [data-e2e*="edit_cover" i], [data-e2e*="cover-edit" i]',
    '[class*="edit-cover" i], [class*="editCover" i], '
    '[class*="cover-edit" i], [class*="coverEdit" i], '
    '[class*="change-cover" i], [class*="changeCover" i], '
    '[class*="cover-btn" i], [class*="coverBtn" i]',
)
_COVER_PREVIEW_CONTAINER_SELECTORS = (
    '[data-e2e*="cover" i]:not([data-e2e*="discover" i]):not([data-e2e*="recover" i])',
    '[class*="cover-container" i], [class*="coverContainer" i], '
    '[class*="cover-wrapper" i], [class*="coverWrapper" i], '
    '[class*="cover-preview" i], [class*="coverPreview" i], '
    '[class*="cover-card" i], [class*="coverCard" i], '
    '[class*="cover-box" i], [class*="coverBox" i], '
    '[class*="cover-image" i], [class*="coverImage" i]',
)
_COVER_MODAL_SCOPES = (
    '[role="dialog"]',
    '[aria-modal="true"]',
    '[class*="TUXModal" i]',
    '[class*="TUXSheet" i]',
    '[class*="TUXPortal" i]',
    '[class*="cover-modal" i]',
    '[class*="coverModal" i]',
    '[class*="dialog" i]',
    '[class*="modal" i]',
)
_COVER_UPLOAD_TAB_TEXTS = (
    "Upload cover",
    "Upload image",
    "上传封面",
    "上传图片",
    "本地上传",
    "上傳封面",
    "上傳圖片",
    "本機上傳",
    "カバーをアップロード",
    "画像をアップロード",
    "커버 업로드",
    "이미지 업로드",
    "Subir portada",
    "Cargar portada",
    "Subir imagen",
    "Cargar imagen",
    "Téléverser une couverture",
    "Importer une couverture",
    "Télécharger une couverture",
    "Téléverser une image",
    "Importer une image",
    "Cover hochladen",
    "Titelbild hochladen",
    "Bild hochladen",
    "Carregar capa",
    "Enviar capa",
    "Fazer upload da capa",
    "Fazer upload de capa",
    "Carregar imagem",
    "Enviar imagem",
    "Unggah sampul",
    "Tải lên ảnh bìa",
    "อัปโหลดหน้าปก",
    "Загрузить обложку",
    "Carica copertina",
    "Kapak yükle",
    "تحميل الغلاف",
)
_COVER_UPLOAD_TAB_RE = _compile_text_re(_COVER_UPLOAD_TAB_TEXTS, exact=True)
_COVER_MODAL_SHORT_UPLOAD_TAB_RE = _compile_text_re(
    (
        "Upload", "上传", "上傳", "アップロード", "업로드",
        "Hochladen", "Téléverser", "Importer", "Carregar", "Enviar",
        "Fazer upload", "Subir", "Cargar", "Carica",
    ),
    exact=True,
)

_COVER_UPLOAD_ACTION_TEXTS = (
    "Upload cover",
    "Upload image",
    "Select image",
    "Select file",
    "Choose image",
    "Choose file",
    "Click to upload",
    "Drop image here",
    "Drag and drop",
    "Replace",
    "上传封面",
    "上传图片",
    "选择图片",
    "点击上传",
    "上傳封面",
    "上傳圖片",
    "選擇圖片",
    "點擊上傳",
    "画像をアップロード",
    "画像を選択",
    "이미지 업로드",
    "이미지 선택",
    "Bild hochladen",
    "Cover hochladen",
    "Datei auswählen",
    "Bild auswählen",
    "Téléverser une image",
    "Importer une image",
    "Sélectionner une image",
    "Sélectionner un fichier",
    "Carregar imagem",
    "Enviar imagem",
    "Selecionar imagem",
    "Selecionar arquivo",
    "Subir imagen",
    "Seleccionar imagen",
    "Seleccionar archivo",
)
_COVER_UPLOAD_ACTION_RE = _compile_text_re(_COVER_UPLOAD_ACTION_TEXTS, exact=False)
_COVER_IMAGE_ONLY_ACTION_RE = _compile_text_re(
    (
        "Upload image", "Select image", "Choose image", "Drop image",
        "上传图片", "选择图片", "上傳圖片", "選擇圖片",
        "Bild hochladen", "Bild auswählen",
        "Téléverser une image", "Importer une image", "Sélectionner une image",
        "Carregar imagem", "Enviar imagem", "Selecionar imagem",
        "Subir imagen", "Seleccionar imagen",
    ),
    exact=False,
)

_COVER_INPUT_SELECTORS = (
    '[role="dialog"] input[type="file"]',
    '[aria-modal="true"] input[type="file"]',
    '[class*="TUXModal" i] input[type="file"]',
    '[class*="TUXSheet" i] input[type="file"]',
    '[class*="TUXPortal" i] input[type="file"]',
    '[class*="dialog" i] input[type="file"]',
    '[class*="modal" i] input[type="file"]',
    '[class*="cover" i]:not([class*="discover" i]):not([class*="recover" i]) input[type="file"]',
    'input[type="file"][accept*="image" i]',
    'input[type="file"][accept*="png" i]',
    'input[type="file"][accept*="jpg" i]',
    'input[type="file"][accept*="jpeg" i]',
    'input[type="file"][accept*="webp" i]',
)
_COVER_CONFIRM_TEXTS = (
    "Confirm",
    "Save",
    "Done",
    "Apply",
    "确认",
    "确定",
    "保存",
    "完成",
    "確認",
    "確定",
    "儲存",
    "完了",
    "확인",
    "저장",
    "완료",
    "Confirmar",
    "Guardar",
    "Salvar",
    "Concluir",
    "Listo",
    "Confirmer",
    "Enregistrer",
    "Terminé",
    "Valider",
    "Bestätigen",
    "Speichern",
    "Fertig",
    "Konfirmasi",
    "Simpan",
    "Xác nhận",
    "Lưu",
    "ยืนยัน",
    "บันทึก",
    "Подтвердить",
    "Сохранить",
    "Conferma",
    "Salva",
    "Onayla",
    "Kaydet",
    "تأكيد",
    "حفظ",
)
_COVER_CONFIRM_RE = _compile_text_re(_COVER_CONFIRM_TEXTS, exact=True)
_UPLOADED_MODAL_TEXT = ("Your video has been uploaded",)
_VERIFY_TEXT = (
    "Verify to continue",
    "Security verification",
    "Complete verification",
    "验证码",
    "安全验证",
    "拖动滑块",
    "身份验证",
)
_REJECT_TEXT = (
    "Couldn't upload",
    "Upload failed",
    "Post failed",
    "Video is too long",
    "File is too large",
    "Unsupported file format",
    "Format not supported",
    "Format isn't supported",
    "Video couldn't be processed",
    "上传失败",
    "转码失败",
    "发布失败",
    "视频过长",
    "文件过大",
    "格式不支持",
    "不支持该格式",
    "超出时长限制",
    "超出大小限制",
    "上傳失敗",
    "發佈失敗",
)
_DEBUG_DIR = Path("./data/debug")


_pub_log = logging.getLogger("creatorhub.publish.tiktok")


def _log(message: str) -> None:
    if any(k in message for k in ("失败", "超时", "异常", "验证", "拦截", "failed", "Failed")):
        _pub_log.warning("%s", message)
    else:
        _pub_log.info("%s", message)


def build_caption(title: str, desc: str, topics: str, limit: int = 2200) -> str:
    """Build one caption while keeping topic order and removing duplicates."""
    parts = []
    title = (title or "").strip()
    desc = (desc or "").strip()
    if title:
        parts.append(title)
    if desc and desc != title:
        parts.append(desc)
    tags, seen = [], set()
    for raw in (topics or "").replace("，", ",").split(","):
        tag = raw.strip().lstrip("#").strip()
        key = tag.casefold()
        if tag and key not in seen:
            seen.add(key)
            tags.append(f"#{tag}")
    if tags:
        parts.append(" ".join(tags))
    return "\n".join(parts).strip()[:limit]


def _video_file(media_type: str, media_paths: Iterable[str]) -> Tuple[str, str]:
    if media_type != "video":
        return "", "TikTok 网页发布当前仅支持单个视频"
    files = [str(Path(path).resolve()) for path in media_paths
             if path and Path(path).is_file()]
    if not files:
        return "", "没有可用的本地视频文件(路径不存在)"
    return files[0], ""


async def _dump(page, tag: str) -> str:
    try:
        _DEBUG_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        base = _DEBUG_DIR / f"tiktok_publish_{tag}_{stamp}"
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


async def _visible_text(page, values) -> str:
    for value in values:
        try:
            candidates = page.get_by_text(value, exact=False)
            for index in range(await candidates.count()):
                if await candidates.nth(index).is_visible():
                    return value
        except Exception:
            continue
    return ""


def _candidate_scopes(page) -> List:
    """Return the main page first, followed by any attached child frames."""
    scopes = [page]
    try:
        main_frame = getattr(page, "main_frame", None)
        frames = getattr(page, "frames", None) or ()
        for frame in frames:
            if frame is None or frame == main_frame:
                continue
            is_detached = getattr(frame, "is_detached", None)
            if callable(is_detached) and is_detached():
                continue
            scopes.append(frame)
    except Exception:
        pass
    return scopes


async def _is_locator_enabled(candidate) -> bool:
    try:
        if await candidate.get_attribute("disabled") is not None:
            return False
        if (await candidate.get_attribute("aria-disabled") or "").strip().lower() == "true":
            return False
    except Exception:
        pass
    try:
        is_enabled = getattr(candidate, "is_enabled", None)
        if callable(is_enabled):
            return bool(await is_enabled())
    except Exception:
        pass
    return True


async def _first_visible_in_locator(
        locator, *, require_enabled: bool = False, limit: int = 16):
    try:
        count = min(await locator.count(), limit)
    except Exception:
        return None
    for index in range(count):
        try:
            candidate = locator.nth(index)
            if not await candidate.is_visible():
                continue
            if require_enabled and not await _is_locator_enabled(candidate):
                continue
            return candidate
        except Exception:
            continue
    return None


async def _scan_first_visible(
        page, selectors, *, require_enabled: bool = False,
        include_frames: bool = False):
    scopes = _candidate_scopes(page) if include_frames else [page]
    for scope in scopes:
        for selector in selectors:
            try:
                found = await _first_visible_in_locator(
                    scope.locator(selector), require_enabled=require_enabled)
                if found is not None:
                    return found
            except Exception:
                continue
    return None


async def _first_visible(
        page, selectors, timeout=1500, *,
        require_enabled: bool = False, include_frames: bool = False):
    """Poll across all candidate selectors up to ``timeout`` ms without short-circuiting on hidden matches."""
    found = await _scan_first_visible(
        page, selectors, require_enabled=require_enabled,
        include_frames=include_frames)
    if found is not None or not timeout or timeout <= 0:
        return found
    loop = asyncio.get_running_loop()
    deadline = loop.time() + (float(timeout) / 1000.0)
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            return None
        await asyncio.sleep(min(0.25, remaining))
        found = await _scan_first_visible(
            page, selectors, require_enabled=require_enabled,
            include_frames=include_frames)
        if found is not None:
            return found


async def _first_attached(page, selectors):
    """Return an attached control even when the page intentionally hides it."""
    for selector in selectors:
        try:
            candidates = page.locator(selector)
            for index in range(await candidates.count()):
                candidate = candidates.nth(index)
                try:
                    await candidate.wait_for(state="attached", timeout=500)
                except Exception:
                    continue
                if await candidate.get_attribute("disabled") is None:
                    return candidate
        except Exception:
            continue
    return None


def _page_state(url: str, body_text: str) -> Tuple[str, str]:
    current = (url or "").lower()
    text = (body_text or "").lower()
    if ("/login" in current or "log in to tiktok" in text
            or "登录 tiktok" in text):
        return "logged_out", ""
    for value in _VERIFY_TEXT:
        if value.lower() in text:
            return "verification", value
    for value in _REJECT_TEXT:
        if value.lower() in text:
            return "rejected", value
    return "loading", ""


async def _wait_for_upload_input(page, timeout_seconds: int):
    """Wait through the Studio shell until its hidden file input is attached."""
    deadline = asyncio.get_running_loop().time() + max(1, timeout_seconds)
    state, detail = "loading", ""
    while asyncio.get_running_loop().time() < deadline:
        upload = await _first_attached(page, _VIDEO_INPUTS)
        if upload is not None:
            return upload, "ready", ""
        try:
            body_text = await page.locator("body").inner_text(timeout=1500)
        except Exception:
            body_text = ""
        state, detail = _page_state(str(page.url or ""), body_text)
        if state != "loading":
            return None, state, detail
        await human_wait(page, 750)
    return None, state, detail


async def _open_upload_page(page, timeout_seconds: int):
    """Open Studio with one route fallback and wait for the SPA to become ready."""
    total = max(30, int(timeout_seconds))
    primary_wait = max(20, min(60, total - 20))
    waits = (primary_wait, max(20, total - primary_wait))
    last_state, last_detail = "loading", ""
    for index, url in enumerate(PUBLISH_URLS):
        try:
            await page.goto(
                url, wait_until="domcontentloaded", timeout=60000)
        except Exception as exc:
            _log(f"发布页导航尚未完成，继续等待页面控件: {exc!r}")
        upload, state, detail = await _wait_for_upload_input(
            page, waits[min(index, len(waits) - 1)])
        if upload is not None:
            return upload, "ready", ""
        last_state, last_detail = state, detail
        if state in {"logged_out", "verification", "rejected"}:
            break
        _log("当前发布入口持续加载，切换备用 Studio 入口")
    return None, last_state, last_detail


async def _set_caption(page, text: str) -> bool:
    if not text:
        return True
    editor = await _first_visible(page, _CAPTION_SELECTORS, timeout=4000)
    if editor is None:
        return False
    try:
        await DEFAULT_HUMAN_ENGINE.type_text(
            editor, text, page=page, clear=True, timeout=5000
        )
        return True
    except Exception:
        return False


async def _dismiss_upload_dialogs(page) -> int:
    """Dismiss optional Studio onboarding without changing account settings."""
    dismissed = 0
    for _ in range(8):
        clicked = False
        for marker, actions in _DISMISS_DIALOG_ACTIONS:
            action_list = (actions,) if isinstance(actions, str) else tuple(actions)
            action_re = _compile_text_re(action_list, exact=True)
            try:
                markers = page.get_by_text(marker, exact=False)
                mcount = min(await markers.count(), 6)
            except Exception:
                continue
            for marker_index in range(mcount):
                try:
                    visible_marker = markers.nth(marker_index)
                    if not await visible_marker.is_visible():
                        continue
                    # 优先沿弹窗/浮层根节点查找，避免停在仅含右上角关闭图标的标题行导致漏掉底部 Cancel/Got it 按钮
                    ancestors = visible_marker.locator(
                        "xpath=ancestor::*[(self::div or self::section)"
                        " and not(.//*[@contenteditable='true']) and .//button]"
                    )
                    acount = min(await ancestors.count(), 8)
                    target_btn = None
                    for aidx in range(acount - 1, -1, -1):
                        container = ancestors.nth(aidx)
                        target_btn = await _first_visible_in_locator(
                            container.get_by_role("button", name=action_re),
                            require_enabled=True,
                        )
                        if target_btn is None:
                            target_btn = await _first_visible_in_locator(
                                container.locator('button, [role="button"]').filter(
                                    has_text=action_re
                                ),
                                require_enabled=True,
                            )
                        if target_btn is not None:
                            break
                    if target_btn is None and acount > 0:
                        # 兜底尝试关闭该弹窗右上角 × 按钮
                        root_box = ancestors.nth(0)
                        target_btn = await _first_visible_in_locator(
                            root_box.locator(
                                'button[aria-label*="close" i], [role="button"][aria-label*="close" i], '
                                'button[aria-label*="关闭"], button[aria-label*="關閉"]'
                            ),
                            require_enabled=True,
                        )
                    if target_btn is None:
                        continue
                    await DEFAULT_HUMAN_ENGINE.click_locator(
                        target_btn, page=page, timeout=2500
                    )
                    await human_wait(page, 450)
                    dismissed += 1
                    clicked = True
                    break
                except Exception:
                    continue
            if clicked:
                break
        if not clicked:
            break
    return dismissed


async def _dismiss_blocking_non_cover_modals(page) -> int:
    """清理遮挡 Edit cover 的非封面引导弹窗（如自动内容检查/新功能提示），绝不触碰安全验证或封面弹窗。"""
    dismissed = await _dismiss_upload_dialogs(page)
    for _ in range(3):
        if await _cover_modal_is_open(page):
            break
        closed_one = False
        for scope in _candidate_scopes(page):
            for sel in ('[role="dialog"]', '[aria-modal="true"]', '[class*="TUXModal" i]'):
                try:
                    loc = scope.locator(sel)
                    count = min(await loc.count(), 6)
                except Exception:
                    continue
                for idx in range(count - 1, -1, -1):
                    dlg = loc.nth(idx)
                    try:
                        if not await dlg.is_visible():
                            continue
                        txt = str(await dlg.inner_text() or "")
                        txt_l = txt.lower()
                        if any(v.lower() in txt_l for v in _VERIFY_TEXT):
                            continue
                        if await _first_visible_in_locator(
                                dlg.get_by_text(_COVER_UPLOAD_TAB_RE), limit=2) is not None:
                            continue
                        btn = await _first_visible_in_locator(
                            dlg.get_by_role("button", name=_SAFE_NON_COVER_MODAL_DISMISS_RE),
                            require_enabled=True,
                        )
                        if btn is None:
                            btn = await _first_visible_in_locator(
                                dlg.locator('button, [role="button"]').filter(
                                    has_text=_SAFE_NON_COVER_MODAL_DISMISS_RE
                                ),
                                require_enabled=True,
                            )
                        if btn is None:
                            btn = await _first_visible_in_locator(
                                dlg.locator(
                                    'button[aria-label*="close" i], [role="button"][aria-label*="close" i], '
                                    'button[aria-label*="关闭"], button[aria-label*="關閉"]'
                                ),
                                require_enabled=True,
                            )
                        if btn is None:
                            continue
                        await DEFAULT_HUMAN_ENGINE.click_locator(btn, page=page, timeout=2500)
                        await human_wait(page, 450)
                        dismissed += 1
                        closed_one = True
                        break
                    except Exception:
                        continue
                if closed_one:
                    break
            if closed_one:
                break
        if not closed_one:
            break
    if dismissed:
        _log(f"已关闭 {dismissed} 个遮挡封面操作的 TikTok 引导弹窗")
    return dismissed


async def _privacy_button(page):
    for label in ("Who can watch this video", "Who can view this post",
                  "Who can view", "谁可以看"):
        try:
            markers = page.get_by_text(label, exact=True)
            for index in range(await markers.count()):
                marker = markers.nth(index)
                if not await marker.is_visible():
                    continue
                container = marker.locator(
                    "xpath=ancestor::*[.//*[@role='combobox']][1]")
                if not await container.count():
                    continue
                controls = container.locator('[role="combobox"]')
                for control_index in range(await controls.count()):
                    control = controls.nth(control_index)
                    if await control.is_visible():
                        return control
        except Exception:
            continue
    selectors = (
        '[data-e2e="video_visibility_container"] [role="combobox"]',
        '[data-e2e="privacy-level"] [role="combobox"]',
        'button[role="combobox"][aria-label*="view" i]',
        'button[role="combobox"][aria-label*="privacy" i]',
        '[role="combobox"]',
    )
    return await _first_visible(page, selectors)


async def _set_visibility(page, visibility: str) -> bool:
    """Non-public intent is strict; public may keep TikTok's default."""
    if visibility == "public":
        return True
    labels = {
        "friends": ("Friends", "Mutual followers", "好友", "好友可见",
                    "互相关注的朋友", "互相关注的好友"),
        "private": ("Only you", "Private", "仅自己可见", "仅你可见",
                    "仅限自己", "仅自己", "私密"),
    }.get(visibility, ())
    button = await _privacy_button(page)
    if button is None or not labels:
        return False
    try:
        await DEFAULT_HUMAN_ENGINE.click_locator(button, page=page, timeout=3000)
        await human_wait(page, 400)
        for label in labels:
            for role in ("option", "radio", "menuitem"):
                options = page.get_by_role(role, name=label, exact=False)
                for index in range(await options.count()):
                    option = options.nth(index)
                    if await option.is_visible():
                        await DEFAULT_HUMAN_ENGINE.click_locator(
                            option, page=page, timeout=3000
                        )
                        return True
            options = page.get_by_text(label, exact=False)
            for index in range(await options.count()):
                option = options.nth(index)
                if await option.is_visible():
                    await DEFAULT_HUMAN_ENGINE.click_locator(
                        option, page=page, timeout=3000
                    )
                    return True
    except Exception:
        pass
    return False


async def _set_toggle(page, labels, desired: bool) -> bool:
    for label in labels:
        for role in ("checkbox", "switch"):
            try:
                options = page.get_by_role(role, name=label, exact=False)
                for index in range(await options.count()):
                    option = options.nth(index)
                    if not await option.is_visible():
                        continue
                    try:
                        checked = await option.is_checked()
                    except Exception:
                        checked = await option.get_attribute("aria-checked") == "true"
                    if checked != desired:
                        await DEFAULT_HUMAN_ENGINE.click_locator(
                            option, page=page, timeout=2500
                        )
                    return True
            except Exception:
                continue
    # TikTok defaults these controls to enabled. Missing controls are only an
    # error when the requested state differs from that default.
    return desired


async def _apply_interactions(page, allow_comment: bool, allow_duet: bool,
                              allow_stitch: bool) -> str:
    settings = (
        (("Comment", "Allow comments", "评论", "允许评论"), allow_comment, "评论"),
        (("Duet", "Allow Duet", "合拍", "允许合拍"), allow_duet, "Duet"),
        (("Stitch", "Allow Stitch", "拼接", "允许拼接"), allow_stitch, "Stitch"),
    )
    missing = []
    for labels, desired, display in settings:
        if not await _set_toggle(page, labels, desired):
            missing.append(display)
    return "、".join(missing)


async def _iter_visible_modals(page) -> List:
    modals: List = []
    for scope in _candidate_scopes(page):
        for selector in _COVER_MODAL_SCOPES:
            try:
                loc = scope.locator(selector)
                count = min(await loc.count(), 8)
            except Exception:
                continue
            for index in range(count):
                try:
                    cand = loc.nth(index)
                    if await cand.is_visible():
                        modals.append(cand)
                except Exception:
                    continue
        if not modals:
            # 兜底：当弹窗门户容器使用完全混淆的类名且无 role="dialog" 时，从弹窗内标志按钮反查其容器
            for probe in (
                lambda s=scope: s.get_by_text(_COVER_UPLOAD_TAB_RE),
                lambda s=scope: s.get_by_role("button", name=_COVER_CONFIRM_RE),
            ):
                try:
                    anchor = await _first_visible_in_locator(probe(), require_enabled=False, limit=4)
                    if anchor is None:
                        continue
                    box_root = anchor.locator(
                        "xpath=ancestor::*[(self::div or self::section)"
                        " and not(.//*[@contenteditable='true'])"
                        " and count(.//button | .//*[@role='button'] | .//*[@role='tab']) >= 2][1]"
                    )
                    if await box_root.count() and await box_root.first.is_visible():
                        modals.append(box_root.first)
                except Exception:
                    continue
        if modals:
            break
    return modals


async def _count_file_inputs(page) -> int:
    total = 0
    for scope in _candidate_scopes(page):
        try:
            total += await scope.locator('input[type="file"]').count()
        except Exception:
            continue
    return total


async def _find_explicit_cover_trigger(page):
    for scope in _candidate_scopes(page):
        try:
            btn = await _first_visible_in_locator(
                scope.get_by_role("button", name=_COVER_TRIGGER_EXACT_RE),
                require_enabled=True,
            )
            if btn is not None:
                return btn
        except Exception:
            pass
        try:
            btn = await _first_visible_in_locator(
                scope.get_by_role("button", name=_COVER_TRIGGER_CONTAINS_RE),
                require_enabled=True,
            )
            if btn is not None:
                return btn
        except Exception:
            pass
        for selector in _COVER_TRIGGER_SELECTORS:
            try:
                cand = await _first_visible_in_locator(
                    scope.locator(selector), require_enabled=True)
                if cand is not None:
                    return cand
            except Exception:
                continue
        try:
            txt = await _first_visible_in_locator(
                scope.get_by_text(_COVER_TRIGGER_EXACT_RE),
                require_enabled=True,
            )
            if txt is not None:
                return txt
        except Exception:
            pass
    return None


async def _find_cover_containers(page) -> List:
    containers: List = []
    for scope in _candidate_scopes(page):
        for selector in _COVER_PREVIEW_CONTAINER_SELECTORS:
            try:
                loc = scope.locator(selector)
                count = min(await loc.count(), 6)
            except Exception:
                continue
            for index in range(count):
                try:
                    cand = loc.nth(index)
                    if not await cand.is_visible():
                        continue
                    box = await cand.bounding_box()
                    if not box or box.get("width", 0) < 24 or box.get("height", 0) < 24:
                        continue
                    containers.append(cand)
                except Exception:
                    continue
        try:
            labels = scope.get_by_text(_COVER_SECTION_RE)
            count = min(await labels.count(), 6)
        except Exception:
            count = 0
        for index in range(count):
            try:
                label = labels.nth(index)
                if not await label.is_visible():
                    continue
                sec = label.locator(
                    "xpath=ancestor::*[(self::div or self::section)"
                    " and not(.//*[@contenteditable='true'])"
                    " and (.//img or .//canvas or .//button or .//*[@role='button'])][1]"
                )
                if await sec.count() and await sec.first.is_visible():
                    containers.append(sec.first)
            except Exception:
                continue
        if containers:
            break
    return containers


async def _reveal_cover_area(page, attempt_index: int = 0) -> None:
    """将封面区块滚入视口并悬停预览缩略图，触发懒渲染或 Hover 才显示的 Edit cover 浮层。"""
    containers = await _find_cover_containers(page)
    if not containers:
        return
    target = containers[attempt_index % len(containers)]
    try:
        await target.scroll_into_view_if_needed(timeout=2000)
    except Exception:
        pass
    hover_target = target
    try:
        media = await _first_visible_in_locator(target.locator("img, canvas"), limit=4)
        if media is not None:
            mbox = await media.bounding_box()
            if mbox and mbox.get("width", 0) >= 32 and mbox.get("height", 0) >= 32:
                hover_target = media
    except Exception:
        pass
    try:
        box = await hover_target.bounding_box()
        if box and box.get("width", 0) >= 10 and box.get("height", 0) >= 10:
            tx, ty = DEFAULT_HUMAN_ENGINE.sample_box_point(box)
            await DEFAULT_HUMAN_ENGINE.move_mouse(page, tx, ty)
        else:
            await hover_target.hover(timeout=1500)
        await human_wait(page, 350)
    except Exception:
        pass


async def _find_cover_section_fallbacks(page) -> List:
    """当界面为未收录语种或纯图标按钮时，从封面区块内提取安全的可点击兜底候选。"""
    fallbacks: List = []
    containers = await _find_cover_containers(page)
    for container in containers[:3]:
        try:
            buttons = container.locator('button, [role="button"]')
            bcount = min(await buttons.count(), 8)
            for idx in range(bcount):
                cand = buttons.nth(idx)
                try:
                    if not await cand.is_visible() or not await _is_locator_enabled(cand):
                        continue
                    aria = str(await cand.get_attribute("aria-label") or "").lower()
                    if any(k in aria for k in ("info", "help", "tip", "tooltip", "question", "close", "关闭")):
                        continue
                    text = str(await cand.inner_text() or "").strip()
                    box = await cand.bounding_box()
                    if not text and box and box.get("width", 0) <= 26 and box.get("height", 0) <= 26:
                        continue
                    fallbacks.append(cand)
                except Exception:
                    continue
        except Exception:
            pass
        try:
            medias = container.locator("img, canvas")
            mcount = min(await medias.count(), 4)
            for idx in range(mcount):
                cand = medias.nth(idx)
                try:
                    if not await cand.is_visible():
                        continue
                    box = await cand.bounding_box()
                    if (box and 48 <= box.get("width", 0) <= 420
                            and 48 <= box.get("height", 0) <= 600):
                        fallbacks.append(cand)
                except Exception:
                    continue
        except Exception:
            pass
        if len(fallbacks) >= 4:
            break
    return fallbacks[:4]


async def _is_video_file_input(cand) -> bool:
    try:
        if await cand.get_attribute("disabled") is not None:
            return True
        acc = str(await cand.get_attribute("accept") or "").lower()
        return any(tok in acc for tok in ("video", "mp4", ".mov", ".avi", ".mkv", ".webm"))
    except Exception:
        return False


async def _find_cover_upload_tab(page, timeout: int = 4000):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(0.0, float(timeout) / 1000.0)
    while True:
        modals = await _iter_visible_modals(page)
        for modal in modals:
            for probe in (
                lambda m=modal: m.get_by_role("tab", name=_COVER_UPLOAD_TAB_RE),
                lambda m=modal: m.get_by_role("tab", name=_COVER_MODAL_SHORT_UPLOAD_TAB_RE),
                lambda m=modal: m.get_by_role("button", name=_COVER_UPLOAD_TAB_RE),
                lambda m=modal: m.get_by_text(_COVER_UPLOAD_TAB_RE),
                lambda m=modal: m.get_by_text(_COVER_MODAL_SHORT_UPLOAD_TAB_RE),
            ):
                try:
                    cand = await _first_visible_in_locator(probe(), require_enabled=True)
                    if cand is not None:
                        return cand
                except Exception:
                    continue
        for scope in _candidate_scopes(page):
            for probe in (
                lambda s=scope: s.get_by_role("tab", name=_COVER_UPLOAD_TAB_RE),
                lambda s=scope: s.get_by_text(_COVER_UPLOAD_TAB_RE),
            ):
                try:
                    cand = await _first_visible_in_locator(probe(), require_enabled=True)
                    if cand is not None:
                        return cand
                except Exception:
                    continue
        remaining = deadline - loop.time()
        if remaining <= 0:
            return None
        await asyncio.sleep(min(0.25, remaining))


async def _try_set_cover_file_input(
        page, resolved: str, timeout: int = 4000, *,
        initial_file_inputs: int = 0) -> bool:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(0.0, float(timeout) / 1000.0)
    while True:
        # 1) 优先在已识别的弹窗容器内找非视频 file input
        for modal in await _iter_visible_modals(page):
            try:
                loc = modal.locator('input[type="file"]')
                count = min(await loc.count(), 10)
            except Exception:
                continue
            for idx in range(count - 1, -1, -1):
                try:
                    cand = loc.nth(idx)
                    if await _is_video_file_input(cand):
                        continue
                    await cand.set_input_files(resolved, timeout=10000)
                    return True
                except Exception:
                    continue
        # 2) 按弹窗/封面/图片 accept 属性查找
        for scope in _candidate_scopes(page):
            for sel in _COVER_INPUT_SELECTORS:
                try:
                    loc = scope.locator(sel)
                    count = min(await loc.count(), 10)
                except Exception:
                    continue
                for idx in range(count - 1, -1, -1):
                    try:
                        cand = loc.nth(idx)
                        if await _is_video_file_input(cand):
                            continue
                        await cand.set_input_files(resolved, timeout=10000)
                        return True
                    except Exception:
                        continue
        # 3) 兜底：若打开封面弹窗后页面新增了 input[type="file"]（即使门户类名混淆且 accept 为空），逆序匹配新挂载的非视频控件
        cur_total = await _count_file_inputs(page)
        if cur_total > max(1, initial_file_inputs):
            for scope in _candidate_scopes(page):
                try:
                    loc = scope.locator('input[type="file"]')
                    count = await loc.count()
                except Exception:
                    continue
                for idx in range(count - 1, 0, -1):
                    try:
                        cand = loc.nth(idx)
                        if await _is_video_file_input(cand):
                            continue
                        await cand.set_input_files(resolved, timeout=10000)
                        return True
                    except Exception:
                        continue
        remaining = deadline - loop.time()
        if remaining <= 0:
            return False
        await asyncio.sleep(min(0.25, remaining))


async def _find_cover_upload_action(page, timeout: int = 2500, *, extra_container=None):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(0.0, float(timeout) / 1000.0)
    while True:
        containers = list(await _iter_visible_modals(page))
        if extra_container is not None:
            containers.append(extra_container)
        for modal in containers:
            for probe in (
                lambda m=modal: m.get_by_role("button", name=_COVER_UPLOAD_ACTION_RE),
                lambda m=modal: m.get_by_text(_COVER_UPLOAD_ACTION_RE),
                lambda m=modal: m.locator(
                    '[class*="upload-drag" i], [class*="upload-drop" i], '
                    '[class*="upload-box" i], [class*="upload-area" i], '
                    '[class*="upload-btn" i], [class*="uploadBtn" i], '
                    '[class*="dropzone" i], [class*="drop-zone" i]'
                ),
            ):
                try:
                    cand = await _first_visible_in_locator(probe(), require_enabled=True, limit=8)
                    if cand is not None:
                        return cand
                except Exception:
                    continue
        for scope in _candidate_scopes(page):
            for probe in (
                lambda s=scope: s.get_by_role("button", name=_COVER_IMAGE_ONLY_ACTION_RE),
                lambda s=scope: s.get_by_text(_COVER_IMAGE_ONLY_ACTION_RE),
            ):
                try:
                    cand = await _first_visible_in_locator(probe(), require_enabled=True, limit=8)
                    if cand is not None:
                        return cand
                except Exception:
                    continue
        remaining = deadline - loop.time()
        if remaining <= 0:
            return None
        await asyncio.sleep(min(0.25, remaining))


async def _find_cover_confirm_button(page, timeout: int = 12000):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(0.0, float(timeout) / 1000.0)
    while True:
        for modal in await _iter_visible_modals(page):
            for probe in (
                lambda m=modal: m.get_by_role("button", name=_COVER_CONFIRM_RE),
                lambda m=modal: m.locator('button, [role="button"]').filter(
                    has_text=_COVER_CONFIRM_RE
                ),
            ):
                try:
                    cand = await _first_visible_in_locator(probe(), require_enabled=True)
                    if cand is not None:
                        return cand
                except Exception:
                    continue
        for scope in _candidate_scopes(page):
            try:
                cand = await _first_visible_in_locator(
                    scope.get_by_role("button", name=_COVER_CONFIRM_RE),
                    require_enabled=True,
                )
                if cand is not None:
                    return cand
            except Exception:
                continue
        remaining = deadline - loop.time()
        if remaining <= 0:
            return None
        await asyncio.sleep(min(0.3, remaining))


async def _cover_modal_is_open(page) -> bool:
    if await _find_cover_upload_tab(page, timeout=0) is not None:
        return True
    for modal in await _iter_visible_modals(page):
        try:
            file_inputs = modal.locator('input[type="file"]')
            for idx in range(min(await file_inputs.count(), 4)):
                if not await _is_video_file_input(file_inputs.nth(idx)):
                    return True
            if await _first_visible_in_locator(
                    modal.get_by_role("button", name=_COVER_CONFIRM_RE),
                    require_enabled=False) is not None:
                return True
        except Exception:
            continue
    return False


async def _apply_tiktok_cover(page, cover_path: str, on_stage=None) -> str:
    """在 TikTok Studio 中打开 Edit cover 弹窗上传自定义封面并确认，成功返回空串。"""
    resolved = str(Path(cover_path).resolve())
    if not Path(resolved).is_file():
        return f"自定义封面文件不存在: {cover_path}"
    await _notify_stage(on_stage, "正在上传 TikTok 自定义视频封面…")
    fc_state = {"handled": 0, "error": ""}
    fc_tasks: List[asyncio.Task] = []

    async def _handle_fc(fc) -> None:
        try:
            await fc.set_files(resolved)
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
        await _dismiss_blocking_non_cover_modals(page)
        initial_file_inputs = await _count_file_inputs(page)
        loop = asyncio.get_running_loop()
        start_time = loop.time()
        deadline = start_time + 30.0
        trigger = None
        opened_by_fallback = False
        fallback_tried = False
        attempt = 0

        while loop.time() < deadline:
            attempt += 1
            trigger = await _find_explicit_cover_trigger(page)
            if trigger is not None:
                break
            rejected = await _visible_text(page, _REJECT_TEXT)
            if rejected:
                return f"TikTok 拒绝上传:{rejected}"
            if attempt in (1, 4, 8, 12):
                await _dismiss_blocking_non_cover_modals(page)
                await _reveal_cover_area(page, attempt_index=attempt // 4)
                trigger = await _find_explicit_cover_trigger(page)
                if trigger is not None:
                    break
            if not fallback_tried and (loop.time() - start_time) >= 8.0:
                fallback_tried = True
                for cand in await _find_cover_section_fallbacks(page):
                    try:
                        await DEFAULT_HUMAN_ENGINE.click_locator(cand, page=page, timeout=3500)
                        await human_wait(page, 900)
                        await _flush_fc()
                        if (fc_state["handled"] > 0
                                or await _cover_modal_is_open(page)
                                or await _count_file_inputs(page) > initial_file_inputs):
                            opened_by_fallback = True
                            break
                    except Exception:
                        continue
                if opened_by_fallback:
                    break
            await human_wait(page, 600)

        if trigger is None and not opened_by_fallback:
            return "未找到 TikTok Studio「Edit cover / 编辑封面」入口，已停止提交以防使用默认封面"

        modal_opened = opened_by_fallback
        if not opened_by_fallback:
            await _dismiss_blocking_non_cover_modals(page)
            await DEFAULT_HUMAN_ENGINE.click_locator(trigger, page=page, timeout=4000)
            await human_wait(page, 1000)
            await _flush_fc()
            modal_opened = (
                fc_state["handled"] > 0
                or await _cover_modal_is_open(page)
                or await _count_file_inputs(page) > initial_file_inputs
            )
            if not modal_opened:
                await _dismiss_blocking_non_cover_modals(page)
                await _reveal_cover_area(page)
                retry_trigger = await _find_explicit_cover_trigger(page)
                if retry_trigger is not None:
                    await DEFAULT_HUMAN_ENGINE.click_locator(retry_trigger, page=page, timeout=4000)
                    await human_wait(page, 1000)
                    await _flush_fc()
                    modal_opened = (
                        fc_state["handled"] > 0
                        or await _cover_modal_is_open(page)
                        or await _count_file_inputs(page) > initial_file_inputs
                    )
            if not modal_opened:
                for cand in await _find_cover_section_fallbacks(page):
                    try:
                        await DEFAULT_HUMAN_ENGINE.click_locator(cand, page=page, timeout=3500)
                        await human_wait(page, 900)
                        await _flush_fc()
                        if (fc_state["handled"] > 0
                                or await _cover_modal_is_open(page)
                                or await _count_file_inputs(page) > initial_file_inputs):
                            modal_opened = True
                            break
                    except Exception:
                        continue

        uploaded = fc_state["handled"] > 0 and not fc_state["error"]
        up_tab_container = None
        if not uploaded:
            up_tab = await _find_cover_upload_tab(page, timeout=4000)
            if up_tab is not None:
                modal_opened = True
                try:
                    anc = up_tab.locator(
                        "xpath=ancestor::*[(self::div or self::section)"
                        " and not(.//*[@contenteditable='true'])"
                        " and count(.//button | .//*[@role='button'] | .//input) >= 1][1]"
                    )
                    if await anc.count() and await anc.first.is_visible():
                        up_tab_container = anc.first
                except Exception:
                    up_tab_container = None
                try:
                    selected = str(await up_tab.get_attribute("aria-selected") or "").lower()
                except Exception:
                    selected = ""
                if selected != "true":
                    await DEFAULT_HUMAN_ENGINE.click_locator(up_tab, page=page, timeout=3500)
                    await human_wait(page, 850)
                    await _flush_fc()
                    uploaded = fc_state["handled"] > 0 and not fc_state["error"]

        if not uploaded:
            uploaded = await _try_set_cover_file_input(
                page, resolved, timeout=4000,
                initial_file_inputs=initial_file_inputs)

        if not uploaded:
            upload_action = await _find_cover_upload_action(
                page, timeout=2500, extra_container=up_tab_container)
            if upload_action is not None:
                modal_opened = True
                prev_handled = fc_state["handled"]
                try:
                    await DEFAULT_HUMAN_ENGINE.click_locator(upload_action, page=page, timeout=3500)
                except Exception:
                    pass
                for _ in range(8):
                    await _flush_fc()
                    if fc_state["handled"] > prev_handled:
                        uploaded = not fc_state["error"]
                        break
                    await human_wait(page, 300)
                if not uploaded:
                    uploaded = await _try_set_cover_file_input(
                        page, resolved, timeout=3000,
                        initial_file_inputs=initial_file_inputs)

        await _flush_fc()
        if not uploaded:
            if fc_state["error"]:
                return f"TikTok 自定义封面选择文件失败: {fc_state['error']}"
            if not modal_opened:
                return "点击 TikTok「Edit cover / 编辑封面」后未弹出封面编辑窗口（可能被页面提示弹窗遮挡）"
            return "已打开 TikTok Edit cover 弹窗，但未找到封面图片上传控件"

        _log(
            "已选择 TikTok 自定义封面文件（"
            + ("filechooser" if fc_state["handled"] > 0 else "input")
            + "），准备点击保存/确认"
        )
        await human_wait(page, 1200)

        modal_closed = False
        clicked_confirm_once = False
        for step in range(3):
            confirm = await _find_cover_confirm_button(
                page, timeout=12000 if step == 0 else 4000)
            if confirm is None:
                if not await _cover_modal_is_open(page):
                    modal_closed = True
                    break
                if not clicked_confirm_once:
                    return "已选择 TikTok 自定义封面图，但未找到弹窗「Confirm / Save / 保存」按钮"
                break

            # TikTok 新版 Edit cover 弹窗的 Save 按钮位于弹窗顶部，若页面或弹窗曾向下滚动可能被顶出视口（y < 0），先滚回视口
            try:
                await confirm.evaluate(
                    """el => {
                        let p = el.parentElement;
                        while (p) {
                            const st = getComputedStyle(p);
                            if (/(auto|scroll)/i.test(st.overflowY) && p.scrollHeight > p.clientHeight + 4) {
                                const er = el.getBoundingClientRect();
                                const pr = p.getBoundingClientRect();
                                if (er.top < pr.top + 8) {
                                    p.scrollTop = Math.max(0, p.scrollTop + (er.top - pr.top) - 24);
                                } else if (er.bottom > pr.bottom - 8) {
                                    p.scrollTop += (er.bottom - pr.bottom) + 24;
                                }
                            }
                            p = p.parentElement;
                        }
                        const rect = el.getBoundingClientRect();
                        if (rect.top < 8) {
                            window.scrollTo(0, 0);
                        }
                        el.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'});
                    }"""
                )
                await human_wait(page, 220)
            except Exception:
                pass

            clicked_this_step = False
            try:
                await DEFAULT_HUMAN_ENGINE.click_locator(confirm, page=page, timeout=4000)
                clicked_this_step = True
            except Exception:
                # 兜底：若 fixed 弹窗本身高于当前浏览器窗口导致顶栏按钮仍被裁切在视口外，用原生聚焦 + Enter 触发真实键盘提交
                try:
                    await confirm.focus(timeout=2000)
                    await human_wait(page, 180)
                    await page.keyboard.press("Enter")
                    clicked_this_step = True
                except Exception:
                    pass

            if not clicked_this_step:
                continue
            clicked_confirm_once = True
            await human_wait(page, 900)

            close_deadline = asyncio.get_running_loop().time() + 5.0
            while asyncio.get_running_loop().time() < close_deadline:
                if not await _cover_modal_is_open(page):
                    modal_closed = True
                    break
                await human_wait(page, 350)
            if modal_closed:
                break

            # 若弹窗仍未关闭且处于第二次尝试，补一次聚焦 + Enter 防止顶栏按钮被遮挡/裁切未生效
            if step == 1:
                try:
                    await confirm.focus(timeout=1500)
                    await human_wait(page, 180)
                    await page.keyboard.press("Enter")
                    await human_wait(page, 900)
                    if not await _cover_modal_is_open(page):
                        modal_closed = True
                        break
                except Exception:
                    pass

        if not modal_closed and await _cover_modal_is_open(page):
            return "已点击 TikTok 封面弹窗「Confirm / Save」，但封面编辑弹窗未关闭，已停止提交以防卡住"

        _log("已完成 TikTok 自定义视频封面设置")
        return ""
    except Exception as exc:
        return f"设置 TikTok 自定义封面异常: {exc!r}"
    finally:
        try:
            await _flush_fc()
        except Exception:
            pass
        try:
            page.remove_listener("filechooser", _on_fc)
        except Exception:
            pass


_PUBLISH_BUTTON_TEXTS = frozenset({
    "post", "publish", "post now",
    "发布", "立即发布", "發佈", "立即發佈",
    "posten", "veröffentlichen",
    "publier", "publicar", "pubblica",
    "投稿", "게시", "posting", "đăng", "โพสต์",
    "опубликовать", "yayınla", "نشر",
})
_DRAFT_BUTTON_TEXTS = frozenset({
    "save draft", "save as draft",
    "存草稿", "保存草稿", "暂存草稿", "儲存草稿", "存為草稿",
    "entwurf speichern", "als entwurf speichern",
    "enregistrer le brouillon", "enregistrer comme brouillon",
    "salvar rascunho", "guardar rascunho",
    "guardar borrador", "salva bozza",
    "下書きに保存", "下書き保存", "초안 저장", "임시 저장",
    "simpan draf", "lưu bản nháp", "บันทึกร่าง",
    "сохранить черновик", "taslak olarak kaydet", "حفظ المسودة",
})


async def _is_publish_button_disabled(candidate) -> bool:
    try:
        if await candidate.get_attribute("disabled") is not None:
            return True
        if (await candidate.get_attribute("aria-disabled") or "").strip().lower() == "true":
            return True
        if (await candidate.get_attribute("data-disabled") or "").strip().lower() == "true":
            return True
        if (await candidate.get_attribute("data-loading") or "").strip().lower() == "true":
            return True
        cls = (await candidate.get_attribute("class") or "").lower()
        if any(tok in cls for tok in ("button--disabled", "is-disabled", "btn-disabled")):
            return True
    except Exception:
        pass
    try:
        is_enabled = getattr(candidate, "is_enabled", None)
        if callable(is_enabled) and not await is_enabled():
            return True
    except Exception:
        pass
    return False


async def _inspect_publish_button(page, *, save_as_draft: bool = False):
    """Return ``(locator, state)`` where ``state`` is ``'ready'``, ``'disabled'``, or ``'missing'``."""
    exact_selectors = (
        (
            'button[data-e2e="save_draft_button"]',
            '[role="button"][data-e2e="save_draft_button"]',
            'button[data-e2e="draft-button"]',
            '[role="button"][data-e2e="draft-button"]',
            'button[data-e2e*="draft" i]',
            '[role="button"][data-e2e*="draft" i]',
        )
        if save_as_draft
        else (
            'button[data-e2e="post_video_button"]',
            '[role="button"][data-e2e="post_video_button"]',
            'button[data-e2e="publish-button"]',
            '[role="button"][data-e2e="publish-button"]',
        )
    )
    fallback_selectors = (
        ('button', '[role="button"]')
        if save_as_draft
        else ('button[type="submit"]', 'button', '[role="button"]')
    )
    want_texts = _DRAFT_BUTTON_TEXTS if save_as_draft else _PUBLISH_BUTTON_TEXTS

    disabled_candidate = None
    for is_exact, group in ((True, exact_selectors), (False, fallback_selectors)):
        for selector in group:
            try:
                candidates = page.locator(selector)
                count = await candidates.count()
                for index in range(count - 1, -1, -1):
                    candidate = candidates.nth(index)
                    if not await candidate.is_visible():
                        continue
                    text = " ".join(((await candidate.inner_text()) or "").split()).strip().lower()
                    data_e2e = (await candidate.get_attribute("data-e2e") or "").lower()
                    if save_as_draft:
                        if "draft" not in data_e2e and text not in want_texts:
                            continue
                        if text in _PUBLISH_BUTTON_TEXTS:
                            continue
                    else:
                        if ("post_video_button" not in data_e2e
                                and "publish-button" not in data_e2e
                                and text not in want_texts):
                            continue
                    if await _is_publish_button_disabled(candidate):
                        if disabled_candidate is None:
                            disabled_candidate = candidate
                        continue
                    return candidate, "ready"
            except Exception:
                continue
        if is_exact and disabled_candidate is not None:
            # 精准 data-e2e 目标按钮已在 DOM 中但处于禁用态，无需每秒全量扫普通 button
            return disabled_candidate, "disabled"

    if disabled_candidate is not None:
        return disabled_candidate, "disabled"
    return None, "missing"


async def _publish_button(page, *, save_as_draft: bool = False):
    button, state = await _inspect_publish_button(page, save_as_draft=save_as_draft)
    return button if state == "ready" else None


async def _read_tiktok_upload_state(page) -> dict:
    """Inspect TikTok Studio upload/transcode/check indicators in one fast DOM pass."""
    default = {
        "phase": "idle",
        "percent": None,
        "bytes_text": "",
        "eta_text": "",
        "label": "",
        "signature": "",
    }
    try:
        data = await page.evaluate(
            """() => {
                const isVisible = (el) => {
                    if (!el) return false;
                    const st = getComputedStyle(el);
                    if (st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) === 0) return false;
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                };
                const insideExcluded = (el) => {
                    return Boolean(el.closest('[contenteditable="true"], textarea, input, script, style'));
                };

                let percent = null;
                const bars = document.querySelectorAll('[role="progressbar"], progress');
                for (const bar of bars) {
                    if (!isVisible(bar) || insideExcluded(bar)) continue;
                    const raw = bar.getAttribute('aria-valuenow') ?? bar.getAttribute('value');
                    if (raw !== null && raw !== '') {
                        const n = Number(raw);
                        if (Number.isFinite(n) && n >= 0 && n <= 100) {
                            percent = n;
                            break;
                        }
                    }
                    const sw = (bar.style && bar.style.width) || '';
                    const m = sw.match(/(\\d{1,3}(?:\\.\\d+)?)%/);
                    if (m) {
                        const n = Number(m[1]);
                        if (Number.isFinite(n) && n >= 0 && n <= 100) {
                            percent = n;
                            break;
                        }
                    }
                }

                const statusSelectors = [
                    '[class*="upload" i]',
                    '[class*="progress" i]',
                    '[class*="status" i]',
                    '[class*="info-card" i]',
                    '[class*="infoCard" i]',
                    '[class*="check" i]',
                    '[data-e2e*="upload" i]',
                    '[data-e2e*="video" i]',
                    '[data-e2e*="status" i]',
                    '[data-e2e*="check" i]',
                ].join(', ');

                const uploadingKws = [
                    'uploading', '正在上传', '上传中', '正在上傳', '上傳中',
                    'アップロード中', '업로드 중', 'subiendo', 'téléversement',
                    'wird hochgeladen', 'carregando', 'mengunggah', 'đang tải lên',
                    'загрузка',
                ];
                const processingKws = [
                    'running a copyright check', 'copyright check', 'checking',
                    'processing', 'transcoding', 'converting', 'preparing',
                    '转码中', '处理中', '正在处理', '正在检查', '检测中', '版权检测',
                    '内容检查', '處理中', '檢查中', '処理中', '확인 중',
                    'verificando', 'comprobando', 'vérification', 'überprüfung', 'processando',
                ];
                const doneCheckKws = [
                    'no issues found', 'checks complete', 'check complete',
                    '未发现问题', '检测通过', '检查完成', '无问题',
                ];
                const uploadedKws = [
                    'uploaded', '已上传', '上传完成', '上传成功', '已上傳',
                    'アップロード完了', '업로드 완료', 'subido', 'téléversé',
                    'hochgeladen', 'carregado',
                ];

                let bytesText = '';
                let etaText = '';
                let sawUploading = false;
                let sawProcessing = false;
                let sawUploaded = false;
                let snippet = '';

                const nodes = document.querySelectorAll(statusSelectors);
                let scanned = 0;
                for (const node of nodes) {
                    if (scanned >= 120) break;
                    if (!isVisible(node) || insideExcluded(node)) continue;
                    if (node.querySelector('[contenteditable="true"]')) continue;
                    const txt = (node.innerText || '').replace(/\\s+/g, ' ').trim();
                    if (!txt || txt.length > 260) continue;
                    scanned += 1;
                    const low = txt.toLowerCase();

                    if (percent === null) {
                        const pm = txt.match(/(\\d{1,3}(?:\\.\\d+)?)\\s*%/);
                        if (pm) {
                            const n = Number(pm[1]);
                            if (Number.isFinite(n) && n >= 0 && n <= 100) {
                                percent = n;
                                if (!snippet) snippet = txt.slice(0, 80);
                            }
                        }
                    }
                    if (!bytesText) {
                        const bm = txt.match(/(\\d+(?:\\.\\d+)?\\s*(?:KB|MB|GB)\\s*\\/\\s*\\d+(?:\\.\\d+)?\\s*(?:KB|MB|GB))/i);
                        if (bm) bytesText = bm[1].replace(/\\s+/g, ' ').trim();
                    }
                    if (!etaText) {
                        const em = txt.match(/(\\d+\\s*(?:hr|h|min|m|sec|s|小时|分钟|分|秒)(?:\\s*\\d+\\s*(?:min|m|sec|s|分|秒))?\\s*(?:left|remaining))|(剩余\\s*\\d+[^,，。;；]{0,16})/i);
                        if (em) etaText = (em[0] || '').trim();
                    }
                    if (uploadingKws.some(k => low.includes(k))) {
                        sawUploading = true;
                        if (!snippet) snippet = txt.slice(0, 80);
                    }
                    if (processingKws.some(k => low.includes(k)) && !doneCheckKws.some(k => low.includes(k))) {
                        sawProcessing = true;
                        if (!snippet) snippet = txt.slice(0, 80);
                    }
                    if (uploadedKws.some(k => low.includes(k))) {
                        sawUploaded = true;
                    }
                }

                let phase = 'idle';
                if ((percent !== null && percent < 100) || (sawUploading && percent !== 100)) {
                    phase = 'uploading';
                } else if (sawProcessing) {
                    phase = 'processing';
                } else if (sawUploaded || percent === 100) {
                    phase = 'uploaded';
                }

                return {
                    phase,
                    percent,
                    bytes_text: bytesText,
                    eta_text: etaText,
                    snippet,
                };
            }"""
        )
    except Exception:
        return default

    if not isinstance(data, dict):
        return default
    phase = str(data.get("phase") or "idle")
    pct_raw = data.get("percent")
    percent = float(pct_raw) if isinstance(pct_raw, (int, float)) else None
    bytes_text = str(data.get("bytes_text") or "").strip()
    eta_text = str(data.get("eta_text") or "").strip()

    parts = []
    if percent is not None:
        pct_str = f"{int(percent)}%" if abs(percent - round(percent)) < 0.05 else f"{percent:.1f}%"
        parts.append(pct_str)
    if bytes_text:
        parts.append(bytes_text)
    if eta_text and phase == "uploading":
        parts.append(eta_text)
    if not parts:
        if phase == "uploading":
            parts.append("上传中")
        elif phase == "processing":
            parts.append("转码/内容检测中")
        elif phase == "uploaded":
            parts.append("已上传")

    label = " · ".join(parts)
    sig_parts = [phase]
    if percent is not None:
        sig_parts.append(f"{round(percent, 1)}")
    if bytes_text:
        sig_parts.append(bytes_text.lower())
    signature = ":".join(sig_parts) if phase != "idle" else ""
    return {
        "phase": phase,
        "percent": percent,
        "bytes_text": bytes_text,
        "eta_text": eta_text,
        "label": label,
        "signature": signature,
    }


def _format_tiktok_wait_timeout(
    *,
    timeout_reason: str,
    tracker: UploadProgressTracker,
    btn_state: str,
    action_label: str,
    size_label: str,
) -> str:
    elapsed = int(round(tracker.elapsed()))
    stall = int(round(tracker.stall_timeout))
    size_part = f"文件 {size_label}，" if size_label else ""
    prog_part = f"最后进度 {tracker.last_label}，" if tracker.last_label else ""

    if tracker.last_phase == "uploading":
        if timeout_reason == "hard_cap":
            return (
                f"TikTok 视频上传超过总等待上限（{size_part}{prog_part}已等待 {elapsed} 秒）；"
                "网速较慢或视频较大，可在「系统设置 → 专家参数」调大「发布上传等待上限（秒）」后重试。"
            )
        return (
            f"TikTok 视频上传停滞超时（{size_part}{prog_part}已等待 {elapsed} 秒且超过 {stall} 秒无进展）；"
            "请检查账号代理带宽或网络连接稳定性后重试。"
        )

    if tracker.last_phase in {"processing", "uploaded"} or btn_state == "disabled":
        stage_hint = (
            "服务端转码/内容检测超时"
            if tracker.last_phase in {"processing", "uploaded"}
            else f"「{action_label}」按钮持续处于禁用状态"
        )
        detail = f"最后状态：{tracker.last_label}，" if tracker.last_label else ""
        return (
            f"TikTok 视频已上传，但{stage_hint}（{size_part}{detail}已等待 {elapsed} 秒）；"
            "可能仍在转码、版权检测未结束，或触发了时长/文案/合规限制，请查看诊断截图核对。"
        )

    return (
        f"等待 {elapsed} 秒后未在 TikTok 页面找到「{action_label}」按钮"
        "（页面可能未加载完整、存在弹窗遮挡或界面改版），请查看诊断截图核对。"
    )


async def _wait_publish_button(
        page,
        *,
        save_as_draft: bool = False,
        timeout_seconds: int = DEFAULT_UPLOAD_TIMEOUT_SECONDS,
        on_stage=None,
        net_monitor: UploadNetworkMonitor | None = None,
        size_label: str = "",
        action_label: str = "发布",
):
    """Wait until the Post/Draft button becomes enabled using progress-aware dual timeouts.

    Returns ``(button, status, detail)`` where ``status`` is one of:
    ``'ready'``, ``'logged_out'``, ``'rejected'``, ``'timeout'``.
    """
    tracker = UploadProgressTracker(timeout_seconds)
    last_stage_msg = ""
    last_pulse_stage_at = 0.0
    last_dismiss_at = 0.0
    verify_notified = False
    last_btn_state = "missing"

    while True:
        button, btn_state = await _inspect_publish_button(
            page, save_as_draft=save_as_draft)
        last_btn_state = btn_state
        if button is not None and btn_state == "ready":
            return button, "ready", ""

        current_url = str(getattr(page, "url", "") or "").lower()
        if "/login" in current_url:
            return None, "logged_out", ""

        rejected = await _visible_text(page, _REJECT_TEXT)
        if rejected:
            return None, "rejected", rejected

        verification = await _visible_text(page, _VERIFY_TEXT)
        if verification:
            tracker.pause_stall()
            if not verify_notified:
                verify_notified = True
                await _notify_stage(
                    on_stage,
                    f"需要人工安全验证（页面提示「{verification}」），请在弹出的 TikTok 窗口里完成验证",
                )
                _log(f"等待上传期间触发安全验证“{verification}”，暂停停滞计时等待人工处理")
            await human_wait(page, 1200)
            continue

        up_state = await _read_tiktok_upload_state(page)
        phase = up_state["phase"]
        label = up_state["label"]
        sig = up_state["signature"]
        net_active = bool(net_monitor is not None and net_monitor.consume_new())

        if sig:
            tracker.note_activity(sig, phase=phase, label=label)
        if net_active:
            tracker.note_pulse(
                phase="uploading" if phase in ("", "idle") else phase,
                label=label,
            )

        stage_msg = ""
        if phase == "uploading":
            size_hint = f" · {size_label}" if (size_label and not up_state["bytes_text"]) else ""
            stage_msg = f"正在上传 TikTok 视频（{label}{size_hint}）…"
        elif phase == "processing":
            stage_msg = f"TikTok 视频已上传，正在转码与内容检测（{label}）…"
        elif phase == "uploaded":
            stage_msg = f"TikTok 视频已上传完成，等待「{action_label}」按钮就绪…"
        elif net_active:
            now_elapsed = tracker.elapsed()
            if now_elapsed - last_pulse_stage_at >= 10.0:
                last_pulse_stage_at = now_elapsed
                size_hint = f"（{size_label}，已耗时 {int(now_elapsed)} 秒）" if size_label else f"（已耗时 {int(now_elapsed)} 秒）"
                stage_msg = f"正在上传 TikTok 视频，数据持续传输中{size_hint}…"

        if stage_msg and stage_msg != last_stage_msg:
            last_stage_msg = stage_msg
            await _notify_stage(on_stage, stage_msg)

        # 周期性关闭等待上传/检测期间晚弹出的引导浮层（如自动内容检查提示），不触碰安全验证弹窗
        now_elapsed = tracker.elapsed()
        if now_elapsed - last_dismiss_at >= 6.0:
            last_dismiss_at = now_elapsed
            dismissed = await _dismiss_upload_dialogs(page)
            if dismissed:
                _log(f"等待上传期间自动关闭 {dismissed} 个 TikTok 引导弹窗")

        reason = tracker.timeout_reason()
        if reason:
            detail = _format_tiktok_wait_timeout(
                timeout_reason=reason,
                tracker=tracker,
                btn_state=last_btn_state,
                action_label=action_label,
                size_label=size_label,
            )
            return None, "timeout", detail

        await human_wait(page, 1200)


async def publish_tiktok(
        mgr: BrowserManager, identity: Identity, storage_state_json: str,
        media_type: str, title: str, desc: str, media_paths: List[str],
        topics: str = "", visibility: str = "public",
        allow_comment: bool = True, allow_duet: bool = True,
        allow_stitch: bool = True, cover_path: str = "",
        save_as_draft: bool = False, headed: bool = True,
        timeout_seconds: int = 180,
        upload_timeout_seconds: int = DEFAULT_UPLOAD_TIMEOUT_SECONDS,
        on_submit: Callable[[], object | Awaitable[object]] | None = None,
        on_stage: Callable[[str], object | Awaitable[object]] | None = None,
        ) -> Tuple[bool, str, str]:
    """Publish one video (or save to TikTok Studio drafts) and return ``(ok, result_url, error)``."""
    _ = storage_state_json, headed
    video, validation_error = _video_file(media_type, media_paths)
    if validation_error:
        return False, "", validation_error
    caption = build_caption(title, desc, topics)
    size_label = format_media_size([video])
    effective_upload_timeout = max(60, int(upload_timeout_seconds or DEFAULT_UPLOAD_TIMEOUT_SECONDS))

    ctx = await mgr.open_headed(identity)
    page = await ctx.new_page()
    net_monitor: UploadNetworkMonitor | None = None
    clicked = False
    try:
        await _notify_stage(on_stage, "正在打开 TikTok Studio 并加载上传页…")
        upload, page_state, page_detail = await _open_upload_page(
            page, min(UPLOAD_PAGE_TIMEOUT_SECONDS, max(30, int(timeout_seconds))))
        if page_state == "logged_out":
            await _dump(page, "logged-out")
            return False, "", "logged_out:TikTok 登录态已失效，请先重新登录"
        if page_state == "verification":
            png = await _dump(page, "verification")
            return False, "", ("TikTok 发布页要求安全验证，请在账号浏览器完成验证后重试。"
                                f"页面提示:{page_detail}；诊断截图:{png or 'data/debug'}")
        if page_state == "rejected":
            await _dump(page, "upload-rejected")
            return False, "", f"TikTok 发布页拒绝继续:{page_detail}"
        if upload is None:
            png = await _dump(page, "no-upload-input")
            return False, "", ("TikTok Studio 持续加载，等待后仍未出现视频上传入口；"
                                "请检查该账号代理访问 TikTok Studio 是否完整。"
                                f"诊断截图:{png or 'data/debug'}")
        size_hint = f"（{size_label}）" if size_label else ""
        await _notify_stage(on_stage, f"正在上传视频到 TikTok Studio{size_hint}…")
        net_monitor = attach_upload_activity_monitor(page)
        await upload.set_input_files(video, timeout=15000)

        editor = None
        editor_budget = min(300, max(120, effective_upload_timeout // 3))
        editor_tracker = UploadProgressTracker(editor_budget, min_stall=90.0, max_stall=180.0)
        editor_stage = ""
        editor_verify_notified = False
        while True:
            editor = await _first_visible(page, _CAPTION_SELECTORS, timeout=500)
            if editor is not None:
                break
            if "/login" in str(getattr(page, "url", "") or "").lower():
                await _dump(page, "logged-out")
                return False, "", "logged_out:TikTok 登录态已失效，请先重新登录"
            rejected = await _visible_text(page, _REJECT_TEXT)
            if rejected:
                await _dump(page, "upload-rejected")
                return False, "", f"TikTok 拒绝上传:{rejected}"
            verification = await _visible_text(page, _VERIFY_TEXT)
            if verification:
                editor_tracker.pause_stall()
                if not editor_verify_notified:
                    editor_verify_notified = True
                    await _notify_stage(
                        on_stage,
                        f"需要人工安全验证（页面提示「{verification}」），请在弹出的 TikTok 窗口里完成验证",
                    )
                await human_wait(page, 1000)
                continue
            up_state = await _read_tiktok_upload_state(page)
            if up_state["signature"]:
                editor_tracker.note_activity(
                    up_state["signature"], phase=up_state["phase"], label=up_state["label"]
                )
                msg = f"正在上传视频并加载编辑表单（{up_state['label']}）…"
                if msg != editor_stage:
                    editor_stage = msg
                    await _notify_stage(on_stage, msg)
            if net_monitor.consume_new():
                editor_tracker.note_pulse(phase="uploading")
            if editor_tracker.timeout_reason():
                break
            await human_wait(page, 750)
        if editor is None:
            png = await _dump(page, "no-editor")
            prog = f"最后状态：{editor_tracker.last_label}，" if editor_tracker.last_label else ""
            return False, "", (
                f"视频已选择，但等待 {int(round(editor_tracker.elapsed()))} 秒后仍未进入编辑状态"
                f"（{prog}请核对代理网速、视频格式或大小限制）。"
                f"诊断截图:{png or 'data/debug'}"
            )

        await _notify_stage(on_stage, "正在填写说明、可见范围与互动设置…")
        dismissed = await _dismiss_upload_dialogs(page)
        if dismissed:
            _log(f"已关闭 {dismissed} 个发布页引导弹窗")
        if not await _set_caption(page, caption):
            await _dump(page, "caption")
            return False, "", "已上传视频，但未找到 TikTok 说明输入框"
        if not await _set_visibility(page, visibility):
            png = await _dump(page, "visibility")
            return False, "", ("未能设置 TikTok 可见范围，已停止提交以保留你的权限选择。"
                                f"诊断截图:{png or 'data/debug'}")
        missing = await _apply_interactions(
            page, allow_comment, allow_duet, allow_stitch)
        if missing:
            return False, "", f"未能设置 TikTok 互动权限:{missing}，已停止提交"

        action_label = "Save draft / 存草稿" if save_as_draft else "发布"
        await _notify_stage(on_stage, f"正在等待视频上传、转码与「{action_label}」按钮就绪…")
        button, wait_status, wait_detail = await _wait_publish_button(
            page,
            save_as_draft=save_as_draft,
            timeout_seconds=effective_upload_timeout,
            on_stage=on_stage,
            net_monitor=net_monitor,
            size_label=size_label,
            action_label=action_label,
        )
        if wait_status == "logged_out":
            await _dump(page, "logged-out")
            return False, "", "logged_out:TikTok 登录态已失效，请先重新登录"
        if wait_status == "rejected":
            await _dump(page, "upload-rejected")
            return False, "", f"TikTok 拒绝上传:{wait_detail}"
        if button is None:
            png = await _dump(page, "draft-not-ready" if save_as_draft else "not-ready")
            return False, "", f"{wait_detail}诊断截图:{png or 'data/debug'}"

        if cover_path:
            cover_err = await _apply_tiktok_cover(page, cover_path, on_stage=on_stage)
            if cover_err:
                png = await _dump(page, "cover-failed")
                return False, "", f"{cover_err}。诊断截图:{png or 'data/debug'}"
            await _notify_stage(on_stage, f"自定义封面已应用，确认「{action_label}」按钮就绪…")
            button, wait_status, wait_detail = await _wait_publish_button(
                page,
                save_as_draft=save_as_draft,
                timeout_seconds=max(60, min(180, effective_upload_timeout // 4)),
                on_stage=on_stage,
                net_monitor=net_monitor,
                size_label=size_label,
                action_label=action_label,
            )
            if wait_status == "logged_out":
                await _dump(page, "logged-out")
                return False, "", "logged_out:TikTok 登录态已失效，请先重新登录"
            if wait_status == "rejected":
                await _dump(page, "upload-rejected")
                return False, "", f"TikTok 拒绝上传:{wait_detail}"
            if button is None:
                png = await _dump(page, "post-cover-not-ready")
                return False, "", f"设置自定义封面后未就绪：{wait_detail}诊断截图:{png or 'data/debug'}"

        await _dismiss_blocking_non_cover_modals(page)
        await _notify_submit(on_submit)
        clicked = True
        await DEFAULT_HUMAN_ENGINE.click_locator(button, page=page, timeout=5000)
        _log(f"已点击{action_label}，等待平台确认")
        await _notify_stage(on_stage, f"已点击「{action_label}」，等待 TikTok 确认…")

        if save_as_draft:
            await human_wait(page, 1200)
            # 若弹出「Save to drafts?」二次确认对话框，自动确认保存草稿
            confirm_draft = await _first_visible(
                page,
                (
                    '[role="dialog"] button:has-text("Save draft")',
                    '[role="dialog"] button:has-text("Save")',
                    '[role="dialog"] button:has-text("存草稿")',
                    '[role="dialog"] button:has-text("保存")',
                ),
                timeout=2000,
            )
            if confirm_draft is not None:
                try:
                    await DEFAULT_HUMAN_ENGINE.click_locator(confirm_draft, page=page, timeout=3000)
                except Exception:
                    pass

        deadline = asyncio.get_running_loop().time() + max(90, int(timeout_seconds))
        verify_notified = False
        success_texts = _DRAFT_SUCCESS_TEXT if save_as_draft else _SUCCESS_TEXT
        while asyncio.get_running_loop().time() < deadline:
            current = str(page.url or "").lower()
            if any(part in current for part in (
                    "/tiktokstudio/content", "/creator-center/content",
                    "/creator-center/manage", "/draft")):
                return True, str(page.url or MANAGE_URL), ""
            success = await _visible_text(page, success_texts)
            if success:
                return True, MANAGE_URL, ""
            if not save_as_draft and await _visible_text(page, _UPLOADED_MODAL_TEXT):
                # Distinguish post-submit confirmation modal from pre-submit upload state.
                still_editing = (
                    await _publish_button(page) is not None
                    or await _first_visible(page, _CAPTION_SELECTORS, timeout=200) is not None
                )
                if not still_editing:
                    return True, MANAGE_URL, ""
            rejected = await _visible_text(page, _REJECT_TEXT)
            if rejected:
                return False, "", f"write_uncertain:TikTok 已接收{action_label}操作，但页面显示:{rejected}"
            verification = await _visible_text(page, _VERIFY_TEXT)
            if verification and not verify_notified:
                verify_notified = True
                await _notify_stage(
                    on_stage,
                    f"需要人工安全验证（页面提示「{verification}」），请在弹出的 TikTok 窗口里完成验证",
                )
                _log(f"等待用户在可见窗口完成“{verification}”")
            await human_wait(page, 1000)

        png = await _dump(page, "unconfirmed")
        return False, "", (f"write_uncertain:已点击 TikTok {action_label}，但未收到最终确认；"
                            "请先在 TikTok Studio 核对，系统不会自动重发。"
                            f"诊断截图:{png or 'data/debug'}")
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        try:
            await _dump(page, "exception")
        except Exception:
            pass
        prefix = "write_uncertain:" if clicked else ""
        return False, "", f"{prefix}TikTok 发布异常:{exc!r}"
    finally:
        if net_monitor is not None:
            net_monitor.detach()
        try:
            await ctx.close()
        except Exception:
            pass
