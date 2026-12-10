from __future__ import annotations

import json
import time
from typing import Any, Mapping, Optional


def _resolve_creation_statement_id(
    opts: Mapping[str, Any], copyright_type: int
) -> int:
    """将表单 ``creation_statement_id`` / 旧版 ``declaration_index`` 归一化为 B 站创作声明枚举值。"""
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
    if (
        isinstance(merged.get("videos"), list)
        and len(merged["videos"]) == 1
        and isinstance(merged["videos"][0], dict)
    ):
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
