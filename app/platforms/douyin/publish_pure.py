from __future__ import annotations

import json

_VERIFY_WAY_LABELS = {
    "mobile_sms_verify": "短信验证",
    "qr_code_verify": "扫码验证",
    "face_verify": "人脸验证",
}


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
        labels = [
            _VERIFY_WAY_LABELS.get(w.strip(), w.strip())
            for w in ways.split(",") if w.strip()
        ]
        if labels:
            way_txt = "、".join(labels)
            hint = (
                f"{hint}（可通过 {way_txt} 完成验证）"
                if hint else f"可通过 {way_txt} 完成验证"
            )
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
    reject_msg = status_msg or (
        f"status_code={status_code}" if status_code is not None else ""
    )
    return False, "", reject_msg
