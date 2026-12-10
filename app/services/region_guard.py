"""Fail-closed CN/EN region and language guards for L2/L3 dispatch."""
from __future__ import annotations

import re
from typing import Any

from fastapi import HTTPException

ERROR_CODE = "ERR_REGION_ISOLATION_VIOLATION"
CN_ONLY = {"douyin", "xhs", "shipinhao", "wechat_mp"}
EN_ONLY = {"tiktok", "youtube", "facebook"}
DUAL_REGION = {"twitter"}
REGIONS = {"cn", "en"}
SLOT_REGION = {"default": "cn", "x-en": "en"}
_URL_RE = re.compile(r"https?://[^\s]+", re.IGNORECASE)
_CODE_RE = re.compile(r"```.*?```|`[^`]*`", re.DOTALL)
_HANDLE_RE = re.compile(r"(?<!\w)@[A-Za-z0-9_]{1,32}")
_HASHTAG_RE = re.compile(r"(?<!\w)#[\w\-]+", re.UNICODE)
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_LATIN_RE = re.compile(r"[A-Za-z]")


def _value(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _raise(gate: str, message: str, **details: Any):
    raise HTTPException(
        status_code=422,
        detail={"code": ERROR_CODE, "gate": gate, "message": message, "details": details},
    )


def language_metrics(text: str) -> dict[str, float | int]:
    cleaned = _CODE_RE.sub(" ", str(text or ""))
    cleaned = _URL_RE.sub(" ", cleaned)
    cleaned = _HANDLE_RE.sub(" ", cleaned)
    cleaned = _HASHTAG_RE.sub(" ", cleaned)
    cjk_chars = len(_CJK_RE.findall(cleaned))
    latin_chars = len(_LATIN_RE.findall(cleaned))
    effective_chars = len(re.sub(r"\s+", "", cleaned))
    denominator = cjk_chars + latin_chars
    return {
        "cjk_chars": cjk_chars,
        "latin_chars": latin_chars,
        "effective_chars": effective_chars,
        "cjk_ratio": (cjk_chars / denominator) if denominator else 0.0,
    }


def assert_language(region: str, text: str, *, allow_bilingual_quote: bool = False) -> dict:
    metrics = language_metrics(text)
    cjk_run = re.search(r"[\u3400-\u4dbf\u4e00-\u9fff]{2}", _URL_RE.sub(" ", str(text or "")))
    if region == "en" and not allow_bilingual_quote and (cjk_run or metrics["cjk_ratio"] > 0.03):
        _raise("language", "英文赛区正文含连续中文或 CJK 占比超过 3%", **metrics)
    if region == "cn" and metrics["effective_chars"] >= 40 and metrics["cjk_ratio"] < 0.12:
        _raise("language", "中文赛区正文疑似整篇英文", **metrics)
    return metrics


def assert_platform_region(platform: str, region: str, account: Any = None, *, oauth_slot: str = "") -> None:
    platform = str(platform or "").strip().lower()
    if region not in REGIONS:
        _raise("platform", f"非法赛区 {region!r}", platform=platform, region=region)
    if platform in CN_ONLY and region != "cn":
        _raise("platform", f"{platform} 仅允许中文赛区", platform=platform, region=region)
    if platform in EN_ONLY and region != "en":
        _raise("platform", f"{platform} 仅允许英文赛区", platform=platform, region=region)
    if platform not in CN_ONLY | EN_ONLY | DUAL_REGION:
        _raise("platform", f"未登记的平台 {platform!r}", platform=platform, region=region)
    if platform == "twitter" and (account is not None or str(oauth_slot or "").strip()):
        account_slot = str(oauth_slot or _value(account, "oauth_slot", "") or "").strip()
        expected = SLOT_REGION.get(account_slot)
        if expected is None or expected != region:
            _raise("platform", "X 账号 OAuth 槽位与赛区不一致", platform=platform, region=region, oauth_slot=account_slot)
        account_id = _value(account, "id")
        if account_id == 4 and account_slot != "default":
            _raise("platform", "中区 X #4 必须使用 default 槽位", oauth_slot=account_slot)
        if account_id == 5 and account_slot != "x-en":
            _raise("platform", "英区 X #5 必须使用 x-en 槽位", oauth_slot=account_slot)


def assert_region_isolation(
    asset: Any,
    variant: Any,
    account: Any,
    *,
    region: str | None = None,
    execution_channel: str | None = None,
    oauth_slot: str = "",
    text: str | None = None,
    allow_bilingual_quote: bool = False,
) -> dict:
    job_region = str(region or _value(variant, "region", ""))
    platform = str(_value(variant, "platform", ""))
    assert_platform_region(platform, job_region, account, oauth_slot=oauth_slot)
    asset_region = _value(asset, "region")
    variant_region = _value(variant, "region")
    account_region = _value(account, "region")
    if not (asset_region == variant_region == account_region == job_region):
        _raise(
            "hierarchy",
            "母资产、派生稿、账号与派发单赛区不一致",
            asset_region=asset_region,
            variant_region=variant_region,
            account_region=account_region,
            dispatch_region=job_region,
        )
    body = text if text is not None else "\n".join(
        str(_value(variant, key, "") or "") for key in ("title", "body", "first_comment_text")
    )
    metrics = assert_language(job_region, body, allow_bilingual_quote=allow_bilingual_quote)
    if execution_channel is not None:
        assert_submit_time(account, {
            "region": job_region,
            "platform": platform,
            "execution_channel": execution_channel,
            "x_oauth_slot": oauth_slot or _value(account, "oauth_slot", ""),
        })
    return {"ok": True, "region": job_region, "metrics": metrics}


def assert_submit_time(account: Any, job: Any) -> None:
    account_region = _value(account, "region")
    job_region = _value(job, "region")
    if not account_region or account_region != job_region:
        _raise("submit", "执行前账号赛区与派发单不一致", account_region=account_region, dispatch_region=job_region)
    channel = _value(job, "execution_channel")
    platform = _value(job, "platform")
    if channel == "x_oauth_api":
        if platform != "twitter":
            _raise("submit", "X OAuth 执行器仅允许 Twitter 任务", platform=platform)
        account_slot = str(_value(account, "oauth_slot", "") or "")
        job_slot = str(_value(job, "x_oauth_slot", "") or "")
        if not job_slot or account_slot != job_slot or SLOT_REGION.get(job_slot) != job_region:
            _raise("submit", "执行前 OAuth 槽位与账号或赛区不一致", account_slot=account_slot, job_slot=job_slot)
    elif channel != "hub_browser_publish":
        _raise("submit", f"未知执行通道 {channel!r}")
