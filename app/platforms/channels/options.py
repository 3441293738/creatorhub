"""视频号发布扩展参数规范化、校验与创作者元数据（合集列表/权限探测）读取。"""
from __future__ import annotations

import json
import logging
from typing import Any

import httpx

log = logging.getLogger("creatorhub.channels")

CHANNELS_COLLECTION_LIST_URL = (
    "https://channels.weixin.qq.com/micro/content/cgi-bin/"
    "mmfinderassistant-bin/collection/get_collection_list"
)
CHANNELS_AUTH_DATA_URL = (
    "https://channels.weixin.qq.com/cgi-bin/mmfinderassistant-bin/auth/auth_data"
)

CHANNELS_LINK_TYPES: dict[str, dict[str, Any]] = {
    "none": {
        "label": "不挂载链接",
        "menu_text": "",
        "kind": "none",
        "video_only": False,
    },
    "native_drama": {
        "label": "视频号剧集",
        "menu_text": "视频号剧集",
        "kind": "drama",
        "video_only": True,
    },
    "mini_drama": {
        "label": "小程序短剧",
        "menu_text": "小程序短剧",
        "kind": "drama",
        "video_only": True,
    },
    "miniapp": {
        "label": "小程序",
        "menu_text": "小程序",
        "kind": "miniapp",
        "video_only": False,
    },
    "finder_drama": {
        "label": "付费合集·剧集",
        "menu_text": "付费合集·剧集",
        "kind": "paid_list",
        "video_only": True,
    },
    "course": {
        "label": "付费合集·课程",
        "menu_text": "付费合集·课程",
        "kind": "paid_list",
        "video_only": True,
    },
    "mp_article": {
        "label": "公众号文章",
        "menu_text": "公众号文章",
        "kind": "http_url",
        "video_only": False,
    },
    "red_envelope": {
        "label": "红包封面",
        "menu_text": "红包封面",
        "kind": "http_url",
        "video_only": False,
    },
}

_LINK_TYPE_ALIASES: dict[str, str] = {
    "": "none",
    "none": "none",
    "unset": "none",
    "native_drama": "native_drama",
    "nativedrama": "native_drama",
    "sph_series": "native_drama",
    "series": "native_drama",
    "视频号剧集": "native_drama",
    "mini_drama": "mini_drama",
    "minidrama": "mini_drama",
    "drama": "mini_drama",
    "小程序短剧": "mini_drama",
    "miniapp": "miniapp",
    "mini_app": "miniapp",
    "miniprogram": "miniapp",
    "mini_program": "miniapp",
    "小程序": "miniapp",
    "finder_drama": "finder_drama",
    "finderdrama": "finder_drama",
    "付费合集·剧集": "finder_drama",
    "course": "course",
    "付费合集·课程": "course",
    "mp_article": "mp_article",
    "mp": "mp_article",
    "article": "mp_article",
    "公众号文章": "mp_article",
    "red_envelope": "red_envelope",
    "redenvelope": "red_envelope",
    "红包封面": "red_envelope",
}

CHANNELS_MARK_TAGS: tuple[str, ...] = (
    "无需标注",
    "含AI生成内容",
    "内容为虚构剧情，仅供娱乐",
    "个人观点，仅供参考",
    "内容包含营销广告",
)


def _as_bool(value: Any, *, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off", ""}:
        return False
    return default


def normalize_channels_options(raw: Any) -> dict[str, Any]:
    """规范化视频号发布扩展参数，兼容旧任务空对象与别名字段。"""
    src = raw if isinstance(raw, dict) else {}
    raw_link_type = str(src.get("link_type") or "none").strip()
    link_type = _LINK_TYPE_ALIASES.get(
        raw_link_type.lower(),
        _LINK_TYPE_ALIASES.get(raw_link_type, "none"),
    )
    if link_type not in CHANNELS_LINK_TYPES:
        link_type = "none"

    collection_name = str(src.get("collection_name") or "").strip()[:60]
    link_target = str(src.get("link_target") or "").strip()[:500]
    link_miniapp_name = str(src.get("link_miniapp_name") or "").strip()[:80]
    activity_name = str(src.get("activity_name") or "").strip()[:80]
    mark_tag = str(src.get("mark_tag") or "").strip()[:40]
    mount_strict = _as_bool(src.get("mount_strict"), default=True)
    fallback_draft = _as_bool(src.get("fallback_draft_on_mount_fail"), default=False)
    declare_original = _as_bool(src.get("declare_original"), default=False)

    if link_type == "none":
        link_target = ""
        link_miniapp_name = ""

    return {
        "collection_name": collection_name,
        "link_type": link_type,
        "link_target": link_target,
        "link_miniapp_name": link_miniapp_name,
        "mount_strict": mount_strict,
        "fallback_draft_on_mount_fail": fallback_draft,
        "activity_name": activity_name,
        "declare_original": declare_original,
        "mark_tag": mark_tag,
    }


def validate_channels_options(
    raw: Any,
    *,
    media_type: str = "video",
    allow_incomplete_for_draft: bool = False,
) -> tuple[dict[str, Any], str]:
    """校验视频号发布扩展参数，返回 (规范化结果, 错误提示)。"""
    opts = normalize_channels_options(raw)
    link_type = opts["link_type"]
    link_target = opts["link_target"]
    meta = CHANNELS_LINK_TYPES.get(link_type, CHANNELS_LINK_TYPES["none"])

    if link_type != "none":
        if media_type == "images" and meta.get("video_only"):
            return opts, f"视频号「{meta['label']}」挂载仅支持视频作品，不支持图文"
        if not allow_incomplete_for_draft and not link_target:
            if meta["kind"] == "http_url":
                return opts, f"视频号挂载「{meta['label']}」时请填写完整链接地址"
            if link_type == "miniapp":
                return opts, "视频号挂载「小程序」时请填写服务名称、路径或备注关键词"
            return opts, f"视频号挂载「{meta['label']}」时请填写对应的名称"
        if link_target:
            low = link_target.lower()
            if link_type == "mp_article" and not (
                low.startswith("https://mp.weixin.qq.com/")
                or low.startswith("http://mp.weixin.qq.com/")
            ):
                return opts, "公众号文章链接须以 https://mp.weixin.qq.com/ 开头"
            if link_type == "red_envelope" and not (
                low.startswith("https://") or low.startswith("http://")
            ):
                return opts, "红包封面链接须以 https:// 或 http:// 开头"

    mark_tag = opts["mark_tag"]
    if mark_tag and mark_tag not in CHANNELS_MARK_TAGS:
        return opts, f"暂不支持的视频号视频标注: {mark_tag}"

    return opts, ""


def _cookies_from_storage_state(storage_state_json: str) -> dict[str, str]:
    try:
        parsed = json.loads(storage_state_json or "{}")
    except Exception:
        return {}
    cookies: dict[str, str] = {}
    for item in parsed.get("cookies") or []:
        if not isinstance(item, dict):
            continue
        domain = str(item.get("domain") or "").lower()
        name = str(item.get("name") or "").strip()
        value = str(item.get("value") or "")
        if name and "weixin.qq.com" in domain:
            cookies[name] = value
    return cookies


async def fetch_channels_publish_meta(
    storage_state_json: str,
    user_agent: str,
    *,
    proxy: str = "",
    timeout: float = 15.0,
) -> tuple[dict[str, Any], str]:
    """轻量读取视频号创作者助手的已有合集列表与挂载能力提示（不启浏览器）。"""
    base_result: dict[str, Any] = {
        "collections": [],
        "capabilities": {
            "collection": True,
            "mp_article": True,
            "red_envelope": True,
            "native_drama": None,
            "mini_drama": None,
            "miniapp": None,
            "finder_drama": None,
            "course": None,
        },
        "mark_tags": list(CHANNELS_MARK_TAGS),
        "link_types": [
            {
                "value": k,
                "label": v["label"],
                "video_only": bool(v.get("video_only")),
            }
            for k, v in CHANNELS_LINK_TYPES.items()
        ],
    }
    cookies = _cookies_from_storage_state(storage_state_json)
    if not cookies:
        return base_result, "缺少视频号登录态 Cookie"

    headers = {
        "User-Agent": user_agent
        or (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36"
        ),
        "Referer": "https://channels.weixin.qq.com/platform/post/create",
        "Origin": "https://channels.weixin.qq.com",
        "Content-Type": "application/json",
    }

    client_kwargs: dict[str, Any] = {
        "cookies": cookies,
        "headers": headers,
        "timeout": max(5.0, float(timeout or 15.0)),
        "trust_env": False,
    }
    if proxy and proxy.strip():
        client_kwargs["proxy"] = proxy.strip()

    errors: list[str] = []
    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            # 1) 合集列表
            try:
                resp = await client.post(
                    CHANNELS_COLLECTION_LIST_URL,
                    json={"pageNum": 1, "pageSize": 50},
                )
                payload = resp.json() if resp.status_code < 400 else {}
                err_code = payload.get("errCode")
                if err_code in (0, "0"):
                    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
                    raw_list = data.get("collectionList") or []
                    collections = []
                    for item in raw_list:
                        if not isinstance(item, dict):
                            continue
                        name = str(item.get("name") or "").strip()
                        if not name:
                            continue
                        collections.append({
                            "id": str(item.get("id") or ""),
                            "name": name,
                            "feed_count": int(item.get("feedCount") or 0),
                            "collection_type": int(item.get("collectionType") or 0),
                        })
                    base_result["collections"] = collections
                elif err_code is not None:
                    errors.append(
                        str(payload.get("errMsg") or f"合集接口 errCode={err_code}")
                    )
            except Exception as exc:
                log.debug("[channels_meta] get_collection_list failed: %r", exc)
                errors.append(f"读取合集列表失败: {exc!r}")

            # 2) 账号发布能力提示
            try:
                resp_auth = await client.post(CHANNELS_AUTH_DATA_URL, json={})
                payload_auth = resp_auth.json() if resp_auth.status_code < 400 else {}
                if payload_auth.get("errCode") in (0, "0"):
                    data = (
                        payload_auth.get("data")
                        if isinstance(payload_auth.get("data"), dict)
                        else {}
                    )
                    sw = data.get("switchInfo") if isinstance(data.get("switchInfo"), dict) else {}
                    ent = (
                        data.get("entranceInfo")
                        if isinstance(data.get("entranceInfo"), dict)
                        else {}
                    )
                    base_result["capabilities"].update({
                        "collection": bool(ent.get("collectionEntrance", 1)),
                        "native_drama": bool(ent.get("nativeDramaSelfOperatedEntrance")),
                        "mini_drama": bool(sw.get("enablePostWithDrama")),
                        "miniapp": bool(ent.get("postWithMiniApp")),
                    })
            except Exception as exc:
                log.debug("[channels_meta] auth_data failed: %r", exc)
    except Exception as exc:
        return base_result, f"请求视频号元数据异常: {exc!r}"

    return base_result, ("; ".join(errors) if errors else "")
