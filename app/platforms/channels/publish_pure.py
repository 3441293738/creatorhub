from __future__ import annotations

import re


def _norm_label(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "").replace("\u3000", " ")).strip().casefold()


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
