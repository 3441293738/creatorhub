"""多平台交互式浏览器登录启动、状态轮询与 Cookie/Token 导入接口。"""
from __future__ import annotations

from typing import Any
import asyncio
import re
import uuid

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlmodel import select

from app import runtime as app_runtime
from app.browser import cookie_string_to_state
from app.db import get_session
from app.models import DouyinAccount
from app.platforms.facebook import (
    FacebookClient,
    build_facebook_storage_state,
    cookie_str_from_state as facebook_cookie_str_from_state,
    extract_c_user_uid,
    has_facebook_login_cookies,
    parse_facebook_credential_input,
)
from app.platforms.twitter import TwitterClient, build_twitter_storage_state, parse_twitter_credential_input, cookie_str_from_state as twitter_cookie_str_from_state
from app.platforms.youtube import (
    YouTubeClient,
    build_youtube_storage_state,
    cookie_str_from_state as youtube_cookie_str_from_state,
    has_youtube_login_cookies,
    parse_youtube_credential_input,
)
from app.profiles import assign_proxy_from_pool, ensure_identity, inspect_account_proxy_risk
from app.services import account_profiles as account_profiles_service
from app.services import login_flows as login_flows_service
from app.services import login_sessions as login_sessions_service

router = APIRouter()


def _finalize_imported_account_identity(acc: DouyinAccount) -> None:
    """为 Cookie 导入的账号绑定稳定的指纹内核运行时，并同步一致的初始 UA。"""
    browser = app_runtime.browser
    if browser is None:
        return
    try:
        ident = browser.identity_for(acc)
        if (
            not acc.browser_runtime_id
            and browser.effective_browser_backend(ident) == "fingerprint_chromium"
        ):
            picker = getattr(browser, "pick_runtime_for_seed", None)
            if callable(picker):
                picked = picker(acc.fp_seed)
                if picked:
                    acc.browser_runtime_id = picked
                    ident = browser.identity_for(acc)
        if not acc.ua:
            acc.ua = browser.direct_request_user_agent(ident)
    except Exception:
        pass


@router.post("/api/login/browser/start")
async def login_browser_start(proxy: str = "auto", browser_backend: str = "default",
                              browser_runtime_id: str = "",
                              fingerprint: dict[str, Any] | None = None):
    if app_runtime.browser is None:
        raise HTTPException(503, "浏览器未就绪")
    browser_backend, browser_runtime_id = login_flows_service._validate_login_browser_backend(
        browser_backend, browser_runtime_id)
    fingerprint_overrides = login_flows_service._validate_prelogin_fingerprint(
        fingerprint, browser_backend, browser_runtime_id)
    reused = await login_sessions_service._reuse_or_reject_interactive_login("douyin", False)
    if reused is not None:
        return reused
    task_id = uuid.uuid4().hex
    app_runtime.login_tasks[task_id] = login_sessions_service._login_task_state(
        status="opening", platform="douyin", creator=False, account_id=None)
    asyncio.create_task(login_flows_service._run_login(
        task_id, proxy_choice=proxy, browser_backend=browser_backend,
        browser_runtime_id=browser_runtime_id,
        fingerprint_overrides=fingerprint_overrides))
    return {"task_id": task_id, "status": "opening",
            "hint": "已打开浏览器窗口,请在其中点击“登录”并用抖音 App 扫码"}


@router.post("/api/login/creator/start")
async def login_creator_start(proxy: str = "auto", browser_backend: str = "default",
                              browser_runtime_id: str = "",
                              fingerprint: dict[str, Any] | None = None):
    """创作中心登录(用于自有账号评论模式;其登录态同样可用于公开抓取)。"""
    if app_runtime.browser is None:
        raise HTTPException(503, "浏览器未就绪")
    browser_backend, browser_runtime_id = login_flows_service._validate_login_browser_backend(
        browser_backend, browser_runtime_id)
    fingerprint_overrides = login_flows_service._validate_prelogin_fingerprint(
        fingerprint, browser_backend, browser_runtime_id)
    reused = await login_sessions_service._reuse_or_reject_interactive_login("douyin", True)
    if reused is not None:
        return reused
    task_id = uuid.uuid4().hex
    app_runtime.login_tasks[task_id] = login_sessions_service._login_task_state(
        status="opening", platform="douyin", creator=True, account_id=None)
    asyncio.create_task(login_flows_service._run_login(
        task_id, creator=True, proxy_choice=proxy,
        browser_backend=browser_backend,
        browser_runtime_id=browser_runtime_id,
        fingerprint_overrides=fingerprint_overrides))
    return {"task_id": task_id, "status": "opening",
            "hint": "已打开创作中心窗口,请在其中扫码登录你的抖音号"}


@router.post("/api/login/xhs/start")
async def login_xhs_start(proxy: str = "auto", browser_backend: str = "default",
                          browser_runtime_id: str = "",
                          fingerprint: dict[str, Any] | None = None):
    """小红书扫码登录(用于监控/读取)。"""
    if app_runtime.browser is None:
        raise HTTPException(503, "浏览器未就绪")
    browser_backend, browser_runtime_id = login_flows_service._validate_login_browser_backend(
        browser_backend, browser_runtime_id, platform="xhs")
    fingerprint_overrides = login_flows_service._validate_prelogin_fingerprint(
        fingerprint, browser_backend, browser_runtime_id)
    reused = await login_sessions_service._reuse_or_reject_interactive_login("xhs", False)
    if reused is not None:
        return reused
    task_id = uuid.uuid4().hex
    app_runtime.login_tasks[task_id] = login_sessions_service._login_task_state(
        status="opening", platform="xhs", creator=False, account_id=None)
    asyncio.create_task(login_flows_service._run_login(
        task_id, platform="xhs", proxy_choice=proxy,
        browser_backend=browser_backend,
        browser_runtime_id=browser_runtime_id,
        fingerprint_overrides=fingerprint_overrides))
    return {"task_id": task_id, "status": "opening",
            "hint": "已打开小红书官网首页,请在窗口中点击登录并用小红书 App 扫码"}


@router.post("/api/login/xhs-creator/start")
async def login_xhs_creator_start(proxy: str = "auto", browser_backend: str = "default",
                                  browser_runtime_id: str = "",
                                  fingerprint: dict[str, Any] | None = None):
    """小红书「创作服务平台」登录(用于发布/已发布列表)。"""
    if app_runtime.browser is None:
        raise HTTPException(503, "浏览器未就绪")
    browser_backend, browser_runtime_id = login_flows_service._validate_login_browser_backend(
        browser_backend, browser_runtime_id, platform="xhs")
    fingerprint_overrides = login_flows_service._validate_prelogin_fingerprint(
        fingerprint, browser_backend, browser_runtime_id)
    reused = await login_sessions_service._reuse_or_reject_interactive_login("xhs", True)
    if reused is not None:
        return reused
    task_id = uuid.uuid4().hex
    app_runtime.login_tasks[task_id] = login_sessions_service._login_task_state(
        status="opening", platform="xhs", creator=True, account_id=None)
    asyncio.create_task(login_flows_service._run_login(
        task_id, creator=True, platform="xhs", proxy_choice=proxy,
        browser_backend=browser_backend,
        browser_runtime_id=browser_runtime_id,
        fingerprint_overrides=fingerprint_overrides))
    return {"task_id": task_id, "status": "opening",
            "hint": "已打开小红书创作平台窗口,请扫码登录(发布用)"}


@router.post("/api/login/kuaishou/start")
async def login_ks_start(proxy: str = "auto", browser_backend: str = "default",
                         browser_runtime_id: str = "",
                         fingerprint: dict[str, Any] | None = None):
    """快手扫码登录(用于监控/读取)。"""
    if app_runtime.browser is None:
        raise HTTPException(503, "浏览器未就绪")
    browser_backend, browser_runtime_id = login_flows_service._validate_login_browser_backend(
        browser_backend, browser_runtime_id)
    fingerprint_overrides = login_flows_service._validate_prelogin_fingerprint(
        fingerprint, browser_backend, browser_runtime_id)
    reused = await login_sessions_service._reuse_or_reject_interactive_login("kuaishou", False)
    if reused is not None:
        return reused
    task_id = uuid.uuid4().hex
    app_runtime.login_tasks[task_id] = login_sessions_service._login_task_state(
        status="opening", platform="kuaishou", creator=False,
        account_id=None)
    asyncio.create_task(login_flows_service._run_login(
        task_id, platform="kuaishou", proxy_choice=proxy,
        browser_backend=browser_backend,
        browser_runtime_id=browser_runtime_id,
        fingerprint_overrides=fingerprint_overrides))
    return {"task_id": task_id, "status": "opening",
            "hint": "已打开快手窗口,请在其中用快手 App 扫码登录"}


@router.post("/api/login/kuaishou-creator/start")
async def login_ks_creator_start(proxy: str = "auto", browser_backend: str = "default",
                                 browser_runtime_id: str = "",
                                 fingerprint: dict[str, Any] | None = None):
    """快手「创作者服务平台」登录(用于发布)。"""
    if app_runtime.browser is None:
        raise HTTPException(503, "浏览器未就绪")
    browser_backend, browser_runtime_id = login_flows_service._validate_login_browser_backend(
        browser_backend, browser_runtime_id)
    fingerprint_overrides = login_flows_service._validate_prelogin_fingerprint(
        fingerprint, browser_backend, browser_runtime_id)
    reused = await login_sessions_service._reuse_or_reject_interactive_login("kuaishou", True)
    if reused is not None:
        return reused
    task_id = uuid.uuid4().hex
    app_runtime.login_tasks[task_id] = login_sessions_service._login_task_state(
        status="opening", platform="kuaishou", creator=True,
        account_id=None)
    asyncio.create_task(login_flows_service._run_login(
        task_id, creator=True, platform="kuaishou", proxy_choice=proxy,
        browser_backend=browser_backend,
        browser_runtime_id=browser_runtime_id,
        fingerprint_overrides=fingerprint_overrides))
    return {"task_id": task_id, "status": "opening",
            "hint": "已打开快手创作平台窗口,请扫码登录(发布用)"}


@router.post("/api/login/shipinhao/start")
async def login_channels_start(proxy: str = "auto", browser_backend: str = "default",
                               browser_runtime_id: str = "",
                               fingerprint: dict[str, Any] | None = None):
    """视频号扫码登录(读取/发布共用,微信扫码)。"""
    if app_runtime.browser is None:
        raise HTTPException(503, "浏览器未就绪")
    browser_backend, browser_runtime_id = login_flows_service._validate_login_browser_backend(
        browser_backend, browser_runtime_id)
    fingerprint_overrides = login_flows_service._validate_prelogin_fingerprint(
        fingerprint, browser_backend, browser_runtime_id)
    reused = await login_sessions_service._reuse_or_reject_interactive_login("shipinhao", False)
    if reused is not None:
        return reused
    task_id = uuid.uuid4().hex
    app_runtime.login_tasks[task_id] = login_sessions_service._login_task_state(
        status="opening", platform="shipinhao", creator=False,
        account_id=None)
    asyncio.create_task(login_flows_service._run_login(
        task_id, platform="shipinhao", proxy_choice=proxy,
        browser_backend=browser_backend,
        browser_runtime_id=browser_runtime_id,
        fingerprint_overrides=fingerprint_overrides))
    return {"task_id": task_id, "status": "opening",
            "hint": "已打开视频号助手窗口,请用微信扫码登录"}


@router.post("/api/login/tiktok/start")
async def login_tiktok_start(proxy: str = "auto", browser_backend: str = "default",
                             browser_runtime_id: str = "",
                             fingerprint: dict[str, Any] | None = None):
    """TikTok Web 登录；页面内动态签名和后续读写共用此 Profile。"""
    if app_runtime.browser is None:
        raise HTTPException(503, "浏览器未就绪")
    browser_backend, browser_runtime_id = login_flows_service._validate_login_browser_backend(
        browser_backend, browser_runtime_id)
    fingerprint_overrides = login_flows_service._validate_prelogin_fingerprint(
        fingerprint, browser_backend, browser_runtime_id)
    reused = await login_sessions_service._reuse_or_reject_interactive_login("tiktok", False)
    if reused is not None:
        return reused
    task_id = uuid.uuid4().hex
    app_runtime.login_tasks[task_id] = login_sessions_service._login_task_state(
        status="opening", platform="tiktok", creator=False, account_id=None)
    asyncio.create_task(login_flows_service._run_login(
        task_id, platform="tiktok", proxy_choice=proxy,
        browser_backend=browser_backend,
        browser_runtime_id=browser_runtime_id,
        fingerprint_overrides=fingerprint_overrides))
    return {"task_id": task_id, "status": "opening",
            "hint": "已打开 TikTok 窗口，请完成登录"}


@router.post("/api/login/bilibili/start")
async def login_bilibili_start(proxy: str = "auto", browser_backend: str = "default",
                               browser_runtime_id: str = "",
                               fingerprint: dict[str, Any] | None = None):
    """哔哩哔哩扫码/网页登录；主站、创作中心与私信共用同一 `.bilibili.com` 会话。"""
    if app_runtime.browser is None:
        raise HTTPException(503, "浏览器未就绪")
    browser_backend, browser_runtime_id = login_flows_service._validate_login_browser_backend(
        browser_backend, browser_runtime_id)
    fingerprint_overrides = login_flows_service._validate_prelogin_fingerprint(
        fingerprint, browser_backend, browser_runtime_id)
    reused = await login_sessions_service._reuse_or_reject_interactive_login("bilibili", False)
    if reused is not None:
        return reused
    task_id = uuid.uuid4().hex
    app_runtime.login_tasks[task_id] = login_sessions_service._login_task_state(
        status="opening", platform="bilibili", creator=False, account_id=None)
    asyncio.create_task(login_flows_service._run_login(
        task_id, platform="bilibili", proxy_choice=proxy,
        browser_backend=browser_backend,
        browser_runtime_id=browser_runtime_id,
        fingerprint_overrides=fingerprint_overrides))
    return {"task_id": task_id, "status": "opening",
            "hint": "已打开哔哩哔哩登录窗口，请使用 B 站 App 扫码或完成网页登录"}


@router.post("/api/login/rednote/start")
async def login_rednote_start(proxy: str = "auto", browser_backend: str = "default",
                              browser_runtime_id: str = "",
                              fingerprint: dict[str, Any] | None = None):
    """海外小红书（Rednote）主站扫码/网页登录（www.rednote.com/zh）。"""
    if app_runtime.browser is None:
        raise HTTPException(503, "浏览器未就绪")
    browser_backend, browser_runtime_id = login_flows_service._validate_login_browser_backend(
        browser_backend, browser_runtime_id, platform="rednote")
    fingerprint_overrides = login_flows_service._validate_prelogin_fingerprint(
        fingerprint, browser_backend, browser_runtime_id)
    reused = await login_sessions_service._reuse_or_reject_interactive_login("rednote", False)
    if reused is not None:
        return reused
    task_id = uuid.uuid4().hex
    app_runtime.login_tasks[task_id] = login_sessions_service._login_task_state(
        status="opening", platform="rednote", creator=False, account_id=None)
    asyncio.create_task(login_flows_service._run_login(
        task_id, platform="rednote", proxy_choice=proxy,
        browser_backend=browser_backend,
        browser_runtime_id=browser_runtime_id,
        fingerprint_overrides=fingerprint_overrides))
    return {"task_id": task_id, "status": "opening",
            "hint": "已打开海外小红书（www.rednote.com）窗口，请扫码或完成登录"}


@router.post("/api/login/rednote-creator/start")
async def login_rednote_creator_start(proxy: str = "auto", browser_backend: str = "default",
                                      browser_runtime_id: str = "",
                                      fingerprint: dict[str, Any] | None = None):
    """海外小红书创作服务平台登录（creator.rednote.com/login，发布与笔记管理用）。"""
    if app_runtime.browser is None:
        raise HTTPException(503, "浏览器未就绪")
    browser_backend, browser_runtime_id = login_flows_service._validate_login_browser_backend(
        browser_backend, browser_runtime_id, platform="rednote")
    fingerprint_overrides = login_flows_service._validate_prelogin_fingerprint(
        fingerprint, browser_backend, browser_runtime_id)
    reused = await login_sessions_service._reuse_or_reject_interactive_login("rednote", True)
    if reused is not None:
        return reused
    task_id = uuid.uuid4().hex
    app_runtime.login_tasks[task_id] = login_sessions_service._login_task_state(
        status="opening", platform="rednote", creator=True, account_id=None)
    asyncio.create_task(login_flows_service._run_login(
        task_id, creator=True, platform="rednote", proxy_choice=proxy,
        browser_backend=browser_backend,
        browser_runtime_id=browser_runtime_id,
        fingerprint_overrides=fingerprint_overrides))
    return {"task_id": task_id, "status": "opening",
            "hint": "已打开海外小红书创作服务平台（creator.rednote.com）窗口，请扫码登录"}


@router.post("/api/login/instagram/start")
async def login_instagram_start(proxy: str = "auto", browser_backend: str = "default",
                                browser_runtime_id: str = "",
                                fingerprint: dict[str, Any] | None = None):
    """Instagram 独立浏览器登录；`.instagram.com` 会话同时用于 Mobile API 与 Web 端。"""
    if app_runtime.browser is None:
        raise HTTPException(503, "浏览器未就绪")
    browser_backend, browser_runtime_id = login_flows_service._validate_login_browser_backend(
        browser_backend, browser_runtime_id)
    fingerprint_overrides = login_flows_service._validate_prelogin_fingerprint(
        fingerprint, browser_backend, browser_runtime_id)
    reused = await login_sessions_service._reuse_or_reject_interactive_login("instagram", False)
    if reused is not None:
        return reused
    task_id = uuid.uuid4().hex
    app_runtime.login_tasks[task_id] = login_sessions_service._login_task_state(
        status="opening", platform="instagram", creator=False, account_id=None)
    asyncio.create_task(login_flows_service._run_login(
        task_id, platform="instagram", proxy_choice=proxy,
        browser_backend=browser_backend,
        browser_runtime_id=browser_runtime_id,
        fingerprint_overrides=fingerprint_overrides))
    return {"task_id": task_id, "status": "opening",
            "hint": "已打开 Instagram 登录窗口，请完成登录及双重验证(如有)"}


@router.post("/api/login/twitter/start")
async def login_twitter_start(proxy: str = "auto", browser_backend: str = "default",
                              browser_runtime_id: str = "",
                              fingerprint: dict[str, Any] | None = None):
    """X (Twitter) 独立浏览器登录；`.x.com` 会话同时用于采集、互动、私信与发布。"""
    if app_runtime.browser is None:
        raise HTTPException(503, "浏览器未就绪")
    browser_backend, browser_runtime_id = login_flows_service._validate_login_browser_backend(
        browser_backend, browser_runtime_id)
    fingerprint_overrides = login_flows_service._validate_prelogin_fingerprint(
        fingerprint, browser_backend, browser_runtime_id)
    reused = await login_sessions_service._reuse_or_reject_interactive_login("twitter", False)
    if reused is not None:
        return reused
    task_id = uuid.uuid4().hex
    app_runtime.login_tasks[task_id] = login_sessions_service._login_task_state(
        status="opening", platform="twitter", creator=False, account_id=None)
    asyncio.create_task(login_flows_service._run_login(
        task_id, platform="twitter", proxy_choice=proxy,
        browser_backend=browser_backend,
        browser_runtime_id=browser_runtime_id,
        fingerprint_overrides=fingerprint_overrides))
    return {"task_id": task_id, "status": "opening",
            "hint": "已打开 X (Twitter) 登录窗口，请完成登录及两步验证(如有)"}


@router.post("/api/login/facebook/start")
async def login_facebook_start(proxy: str = "auto", browser_backend: str = "default",
                               browser_runtime_id: str = "",
                               fingerprint: dict[str, Any] | None = None):
    """Facebook 独立浏览器登录；`.facebook.com` 会话同时用于采集、互动、私信与发布。"""
    if app_runtime.browser is None:
        raise HTTPException(503, "浏览器未就绪")
    browser_backend, browser_runtime_id = login_flows_service._validate_login_browser_backend(
        browser_backend, browser_runtime_id)
    fingerprint_overrides = login_flows_service._validate_prelogin_fingerprint(
        fingerprint, browser_backend, browser_runtime_id)
    reused = await login_sessions_service._reuse_or_reject_interactive_login("facebook", False)
    if reused is not None:
        return reused
    task_id = uuid.uuid4().hex
    app_runtime.login_tasks[task_id] = login_sessions_service._login_task_state(
        status="opening", platform="facebook", creator=False, account_id=None)
    asyncio.create_task(login_flows_service._run_login(
        task_id, platform="facebook", proxy_choice=proxy,
        browser_backend=browser_backend,
        browser_runtime_id=browser_runtime_id,
        fingerprint_overrides=fingerprint_overrides))
    return {"task_id": task_id, "status": "opening",
            "hint": "已打开 Facebook 登录窗口，请完成登录及双重验证/安全检查(如有)"}


@router.post("/api/login/youtube/start")
async def login_youtube_start(proxy: str = "auto", browser_backend: str = "default",
                              browser_runtime_id: str = "",
                              fingerprint: dict[str, Any] | None = None):
    """YouTube 独立浏览器登录；`.youtube.com` / Google 会话同时用于采集、互动与 Studio 发布。"""
    if app_runtime.browser is None:
        raise HTTPException(503, "浏览器未就绪")
    browser_backend, browser_runtime_id = login_flows_service._validate_login_browser_backend(
        browser_backend, browser_runtime_id)
    fingerprint_overrides = login_flows_service._validate_prelogin_fingerprint(
        fingerprint, browser_backend, browser_runtime_id)
    reused = await login_sessions_service._reuse_or_reject_interactive_login("youtube", False)
    if reused is not None:
        return reused
    task_id = uuid.uuid4().hex
    app_runtime.login_tasks[task_id] = login_sessions_service._login_task_state(
        status="opening", platform="youtube", creator=False, account_id=None)
    asyncio.create_task(login_flows_service._run_login(
        task_id, platform="youtube", proxy_choice=proxy,
        browser_backend=browser_backend,
        browser_runtime_id=browser_runtime_id,
        fingerprint_overrides=fingerprint_overrides))
    return {"task_id": task_id, "status": "opening",
            "hint": "已打开 YouTube / Google 登录窗口，请完成登录及两步验证/通行密钥(如有)"}


@router.get("/api/login/browser/poll")
async def login_browser_poll(task_id: str):
    info = app_runtime.login_tasks.get(task_id)
    if not info:
        raise HTTPException(404, "task 不存在")
    if info.get("status") in ("confirmed", "error", "expired"):
        # 终态:取走后清理
        app_runtime.login_tasks.pop(task_id, None)
    return info


class CookieIn(BaseModel):
    cookie: str
    nickname: str = ""
    platform: str = "douyin"            # douyin | xhs


@router.post("/api/login/cookie")
async def login_cookie(body: CookieIn):
    """Cookie / Token 粘贴兜底登录:转成浏览器登录态（Twitter 支持 auth_token，Facebook 支持 c_user/xs，YouTube 支持 SAPISID/SID Cookie 字符串或 JSON Cookie）。"""
    platform = body.platform if body.platform in ("douyin", "xhs", "rednote", "kuaishou", "shipinhao", "tiktok", "bilibili", "instagram", "twitter", "facebook", "youtube") else "douyin"
    if platform == "youtube":
        cookie_raw = (body.cookie or "").strip()
        yt_cookies, yt_hint = parse_youtube_credential_input(cookie_raw)
        if not has_youtube_login_cookies(yt_cookies):
            raise HTTPException(
                400,
                "未识别到有效的 YouTube 登录 Cookie（需包含 SAPISID/__Secure-3PAPISID 以及 SID/__Secure-3PSID/HSID），可粘贴浏览器 Cookie 字符串、Netscape/JSON Cookie 或 Playwright storage_state",
            )
        initial_state = build_youtube_storage_state(yt_cookies)
        with get_session() as s:
            probe_proxy = assign_proxy_from_pool(s, app_runtime.cfg, platform="youtube")
            probe_ua = app_runtime.cfg.engine.user_agent
        ycli = YouTubeClient(
            initial_state,
            probe_ua,
            proxy=probe_proxy,
            timeout=15.0,
        )
        try:
            async with ycli.session_scope():
                prof, err = await ycli.fetch_self_profile()
        except Exception as exc:
            prof, err = {}, str(exc)
        prof = prof if isinstance(prof, dict) else {}

        if err.startswith("logged_out:"):
            raise HTTPException(400, "该 YouTube Cookie 无效或已过期，请核对后重试")

        final_cookies = ycli.cookies if has_youtube_login_cookies(ycli.cookies) else yt_cookies
        final_state = build_youtube_storage_state(final_cookies)
        final_cookie_str = youtube_cookie_str_from_state(final_state)
        resolved_uid = str(prof.get("uid") or prof.get("sec_uid") or "").strip()
        resolved_handle = str(prof.get("douyin_id") or prof.get("unique_id") or yt_hint or resolved_uid).strip()
        resolved_nick = (
            body.nickname.strip()
            or str(prof.get("nickname") or "").strip()
            or (resolved_handle if resolved_handle else "YouTube账号")
        )

        with get_session() as s:
            acc = None
            if resolved_uid:
                acc = s.exec(
                    select(DouyinAccount).where(
                        DouyinAccount.platform == "youtube",
                        DouyinAccount.uid == resolved_uid,
                    )
                ).first()
            if acc is None and resolved_handle:
                acc = s.exec(
                    select(DouyinAccount).where(
                        DouyinAccount.platform == "youtube",
                        DouyinAccount.sec_uid == resolved_handle,
                    )
                ).first()
            if acc is None:
                acc = DouyinAccount(
                    nickname=resolved_nick,
                    platform="youtube",
                    identity_mode="native",
                )
            elif body.nickname.strip():
                acc.nickname = body.nickname.strip()
            elif prof.get("nickname"):
                acc.nickname = str(prof["nickname"]).strip()

            acc.cookie = final_cookie_str
            acc.storage_state = final_state
            acc.creator_storage_state = final_state
            if resolved_uid:
                acc.uid = resolved_uid
            if resolved_handle:
                acc.sec_uid = resolved_handle
                acc.douyin_id = resolved_handle
            if prof.get("avatar"):
                acc.avatar = str(prof["avatar"])
            if prof:
                acc.follower_count = int(prof.get("follower_count") or 0)
                acc.following_count = int(prof.get("following_count") or 0)
                acc.aweme_count = int(prof.get("aweme_count") or 0)
                acc.status = "active"
            elif err.startswith("verification_required:"):
                acc.status = "verify"
            if not acc.proxy and probe_proxy:
                acc.proxy = probe_proxy
            s.add(acc); s.commit(); s.refresh(acc)
            ensure_identity(acc, app_runtime.cfg, session=s, assign_proxy=True)
            _finalize_imported_account_identity(acc)
            s.add(acc); s.commit(); s.refresh(acc)
            proxy_warns = inspect_account_proxy_risk(
                s,
                platform="youtube",
                proxy_url=acc.proxy or "",
                exclude_account_id=acc.id,
                candidate_exit_ip=acc.exit_ip or "",
            )
            return {
                "account_id": acc.id,
                "nickname": acc.nickname,
                "warning": err if err.startswith("verification_required:") else "",
                "proxy_warning": "；".join(proxy_warns),
            }
    if platform == "facebook":
        cookie_raw = (body.cookie or "").strip()
        fb_cookies, fb_hint = parse_facebook_credential_input(cookie_raw)
        if not has_facebook_login_cookies(fb_cookies):
            raise HTTPException(
                400,
                "未识别到有效的 Facebook 登录 Cookie（必须同时包含 c_user 和 xs），可粘贴浏览器 Cookie 字符串、JSON Cookie 数组或含 c_user/xs 的账号导出行",
            )
        initial_state = build_facebook_storage_state(fb_cookies)
        c_user = extract_c_user_uid(fb_cookies)
        with get_session() as s:
            existing_acc = None
            if c_user:
                existing_acc = s.exec(
                    select(DouyinAccount).where(
                        DouyinAccount.platform == "facebook",
                        DouyinAccount.uid == c_user,
                    )
                ).first()
            probe_proxy = (
                (existing_acc.proxy or "")
                if existing_acc and existing_acc.proxy
                else assign_proxy_from_pool(s, app_runtime.cfg, platform="facebook")
            )
            probe_ua = (
                account_profiles_service._direct_request_ua(existing_acc)
                if existing_acc is not None
                else app_runtime.cfg.engine.user_agent
            )
        fcli = FacebookClient(
            initial_state,
            probe_ua,
            proxy=probe_proxy,
            timeout=15.0,
        )
        try:
            async with fcli.session_scope():
                prof, err = await fcli.fetch_self_profile()
        except Exception as exc:
            prof, err = {}, str(exc)
        prof = prof if isinstance(prof, dict) else {}

        if err.startswith("logged_out:"):
            raise HTTPException(400, "该 Facebook Cookie (c_user/xs) 无效或已过期，请核对后重试")

        final_cookies = fcli.cookies if has_facebook_login_cookies(fcli.cookies) else fb_cookies
        final_state = build_facebook_storage_state(final_cookies)
        final_cookie_str = facebook_cookie_str_from_state(final_state)
        resolved_uid = str(prof.get("uid") or c_user or "").strip()
        resolved_handle = str(prof.get("douyin_id") or prof.get("unique_id") or fb_hint or resolved_uid).strip()
        resolved_nick = (
            body.nickname.strip()
            or str(prof.get("nickname") or "").strip()
            or (f"FB {resolved_uid}" if resolved_uid else "Facebook账号")
        )

        with get_session() as s:
            acc = None
            if resolved_uid:
                acc = s.exec(
                    select(DouyinAccount).where(
                        DouyinAccount.platform == "facebook",
                        DouyinAccount.uid == resolved_uid,
                    )
                ).first()
            if acc is None and resolved_handle:
                acc = s.exec(
                    select(DouyinAccount).where(
                        DouyinAccount.platform == "facebook",
                        DouyinAccount.sec_uid == resolved_handle,
                    )
                ).first()
            if acc is None:
                acc = DouyinAccount(
                    nickname=resolved_nick,
                    platform="facebook",
                    identity_mode="native",
                )
            elif body.nickname.strip():
                acc.nickname = body.nickname.strip()
            elif prof.get("nickname"):
                acc.nickname = str(prof["nickname"]).strip()

            acc.cookie = final_cookie_str
            acc.storage_state = final_state
            acc.creator_storage_state = final_state
            if resolved_uid:
                acc.uid = resolved_uid
            if resolved_handle:
                acc.sec_uid = resolved_handle
                acc.douyin_id = resolved_handle
            if prof.get("avatar"):
                acc.avatar = str(prof["avatar"])
            if prof:
                acc.follower_count = int(prof.get("follower_count") or 0)
                acc.following_count = int(prof.get("following_count") or 0)
                acc.aweme_count = int(prof.get("aweme_count") or 0)
                acc.status = "active"
            elif err.startswith("verification_required:"):
                acc.status = "verify"
            if not acc.proxy and probe_proxy:
                acc.proxy = probe_proxy
            s.add(acc); s.commit(); s.refresh(acc)
            ensure_identity(acc, app_runtime.cfg, session=s, assign_proxy=True)
            _finalize_imported_account_identity(acc)
            s.add(acc); s.commit(); s.refresh(acc)
            proxy_warns = inspect_account_proxy_risk(
                s,
                platform="facebook",
                proxy_url=acc.proxy or "",
                exclude_account_id=acc.id,
                candidate_exit_ip=acc.exit_ip or "",
            )
            return {
                "account_id": acc.id,
                "nickname": acc.nickname,
                "warning": err if err.startswith("verification_required:") else "",
                "proxy_warning": "；".join(proxy_warns),
            }
    if platform == "twitter":
        cookie_raw = (body.cookie or "").strip()
        tw_cookies, hint_user = parse_twitter_credential_input(cookie_raw)
        if not tw_cookies.get("auth_token"):
            if re.search(r"[0-9a-fA-F]{6,}\s*(?:\.{2,}|…)\s*[0-9a-fA-F]{4,}", cookie_raw):
                raise HTTPException(
                    400,
                    "检测到粘贴的 Token 带有省略号(...)，请复制并粘贴完整的 40 位 auth_token",
                )
            raise HTTPException(
                400,
                "未识别到有效的 Twitter Token (auth_token)，可直接粘贴 40 位 Token、账号----密码----Token 文本或完整 Cookie",
            )
        initial_state = build_twitter_storage_state(tw_cookies)
        bare_token_import = not bool(tw_cookies.get("ct0") and (tw_cookies.get("kdt") or tw_cookies.get("guest_id")))
        pre_fields: dict[str, Any] = {}
        pre_runtime_id = ""
        with get_session() as s:
            existing_acc = None
            if hint_user:
                existing_acc = s.exec(
                    select(DouyinAccount).where(
                        DouyinAccount.platform == "twitter",
                        DouyinAccount.douyin_id == hint_user,
                    )
                ).first()
            probe_proxy = (
                (existing_acc.proxy or "")
                if existing_acc and existing_acc.proxy
                else assign_proxy_from_pool(s, app_runtime.cfg, platform="twitter")
            )
            if existing_acc is not None:
                probe_ua = account_profiles_service._direct_request_ua(existing_acc)
                probe_locale = existing_acc.locale or "en-US"
            else:
                from app.browser.identity import Identity, generate_identity_fields
                pre_fields = generate_identity_fields(platform="twitter")
                probe_locale = pre_fields["locale"]
                browser = app_runtime.browser
                if browser is not None:
                    tmp_ident = Identity(
                        account_id=None,
                        profile_dir="",
                        identity_mode="native",
                        platform="twitter",
                        proxy=probe_proxy,
                        ua="",
                        viewport_w=pre_fields["viewport_w"],
                        viewport_h=pre_fields["viewport_h"],
                        timezone_id=pre_fields["timezone_id"],
                        locale=probe_locale,
                        fp_seed=pre_fields["fp_seed"],
                    )
                    if browser.effective_browser_backend(tmp_ident) == "fingerprint_chromium":
                        picker = getattr(browser, "pick_runtime_for_seed", None)
                        if callable(picker):
                            pre_runtime_id = str(picker(pre_fields["fp_seed"]) or "")
                            tmp_ident.browser_runtime_id = pre_runtime_id
                    probe_ua = browser.direct_request_user_agent(tmp_ident)
                else:
                    probe_ua = app_runtime.cfg.engine.user_agent
        tcli = TwitterClient(
            initial_state,
            probe_ua,
            proxy=probe_proxy,
            locale=probe_locale,
            timeout=15.0,
        )
        try:
            async with tcli.session_scope():
                prof, err = await tcli.fetch_self_profile(hint_screen_name=hint_user)
        except Exception as exc:
            prof, err = {}, str(exc)

        if err.startswith("logged_out:"):
            raise HTTPException(400, "该 Twitter Token (auth_token) 无效或已过期，请核对后重试")

        final_cookies = tcli.cookies if tcli.cookies.get("auth_token") else tw_cookies
        final_state = build_twitter_storage_state(final_cookies)
        final_cookie_str = twitter_cookie_str_from_state(final_state)
        resolved_uid = str(prof.get("uid") or tcli.self_uid or "").strip()
        resolved_sn = str(prof.get("douyin_id") or prof.get("unique_id") or hint_user or "").strip()
        resolved_nick = (
            body.nickname.strip()
            or str(prof.get("nickname") or "").strip()
            or (f"@{resolved_sn}" if resolved_sn else "Twitter账号")
        )

        with get_session() as s:
            acc = None
            if resolved_uid:
                acc = s.exec(
                    select(DouyinAccount).where(
                        DouyinAccount.platform == "twitter",
                        DouyinAccount.uid == resolved_uid,
                    )
                ).first()
            if acc is None and resolved_sn:
                acc = s.exec(
                    select(DouyinAccount).where(
                        DouyinAccount.platform == "twitter",
                        DouyinAccount.douyin_id == resolved_sn,
                    )
                ).first()
            if acc is None:
                acc = DouyinAccount(
                    nickname=resolved_nick,
                    platform="twitter",
                    identity_mode="native",
                    ua=probe_ua,
                    viewport_w=pre_fields.get("viewport_w", 1280),
                    viewport_h=pre_fields.get("viewport_h", 800),
                    timezone_id=pre_fields.get("timezone_id", "America/New_York"),
                    locale=pre_fields.get("locale", "en-US"),
                    fp_seed=pre_fields.get("fp_seed", ""),
                    browser_runtime_id=pre_runtime_id,
                )
            elif body.nickname.strip():
                acc.nickname = body.nickname.strip()
            elif prof.get("nickname"):
                acc.nickname = str(prof["nickname"]).strip()

            acc.cookie = final_cookie_str
            acc.storage_state = final_state
            acc.creator_storage_state = final_state
            if resolved_uid:
                acc.uid = resolved_uid
            if resolved_sn:
                acc.sec_uid = resolved_sn
                acc.douyin_id = resolved_sn
            if prof.get("avatar"):
                acc.avatar = str(prof["avatar"])
            if prof:
                acc.follower_count = int(prof.get("follower_count") or 0)
                acc.following_count = int(prof.get("following_count") or 0)
                acc.aweme_count = int(prof.get("aweme_count") or 0)
                acc.total_favorited = int(prof.get("total_favorited") or 0)
                acc.status = "active"
            elif err.startswith("verification_required:"):
                acc.status = "verify"
            if not acc.proxy and probe_proxy:
                acc.proxy = probe_proxy
            s.add(acc); s.commit(); s.refresh(acc)
            ensure_identity(acc, app_runtime.cfg, session=s, assign_proxy=True)
            _finalize_imported_account_identity(acc)
            s.add(acc); s.commit(); s.refresh(acc)
            proxy_warns = inspect_account_proxy_risk(
                s,
                platform="twitter",
                proxy_url=acc.proxy or "",
                exclude_account_id=acc.id,
                candidate_exit_ip=acc.exit_ip or "",
            )
            import_warns: list[str] = []
            if err.startswith("verification_required:"):
                import_warns.append(err)
            if bare_token_import:
                import_warns.append(
                    "裸 Token 导入缺少完整浏览器会话 Cookie，建议先点击「打开浏览器」正常浏览数分钟补全会话，再低频发推或先推至 X 草稿箱"
                )
            return {
                "account_id": acc.id,
                "nickname": acc.nickname,
                "warning": "；".join(import_warns),
                "proxy_warning": "；".join(proxy_warns),
            }

    state = cookie_string_to_state(body.cookie, platform)
    with get_session() as s:
        allocated_proxy = assign_proxy_from_pool(s, app_runtime.cfg, platform=platform)
        acc = DouyinAccount(
            nickname=body.nickname or "Cookie账号", platform=platform,
            identity_mode="native", cookie=body.cookie.strip(), storage_state=state,
            proxy=allocated_proxy,
            require_proxy=False,
            creator_storage_state=(state if platform in {"bilibili", "rednote", "instagram", "twitter", "facebook", "youtube"} else ""))
        s.add(acc); s.commit(); s.refresh(acc)
        ensure_identity(acc, app_runtime.cfg, session=s, assign_proxy=True)
        _finalize_imported_account_identity(acc)
        s.add(acc); s.commit(); s.refresh(acc)
        proxy_warns = inspect_account_proxy_risk(
            s,
            platform=platform,
            proxy_url=acc.proxy or "",
            exclude_account_id=acc.id,
        )
        return {
            "account_id": acc.id,
            "nickname": acc.nickname,
            "proxy_warning": "；".join(proxy_warns),
        }
