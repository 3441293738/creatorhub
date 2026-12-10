"""微信公众号扫码登录、设置页资料解析与持久会话校验。"""
from __future__ import annotations

import asyncio
from html import unescape
import json
import re
from urllib.parse import parse_qs, urlsplit

from app.browser.identity import Identity
from app.browser.login_common import _focus, _goto_login_page, _open_first_environment_check
from app.browser.manager import BrowserManager
from app.browser.storage_state import capture_context_storage_state

MP_HOME_URL = "https://mp.weixin.qq.com/"
MP_LOGIN_COOKIE_NAMES = {"slave_sid", "slave_user", "bizuin"}


def wechat_mp_token(url: str) -> str:
    try:
        return str(parse_qs(urlsplit(url).query).get("token", [""])[0] or "").strip()
    except (TypeError, ValueError):
        return ""


def wechat_mp_session_ready(url: str, cookies) -> bool:
    try:
        path = urlsplit(url).path
    except (TypeError, ValueError):
        return False
    if not path.startswith("/cgi-bin/") or not wechat_mp_token(url):
        return False
    names = {str(item.get("name") or "") for item in cookies or () if item.get("value")}
    return bool(names & MP_LOGIN_COOKIE_NAMES)


def _clean_html_text(html: str) -> str:
    text = re.sub(r"(?is)<(?:script|style)\b[^>]*>.*?</(?:script|style)>", " ", html or "")
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", unescape(text)).strip()


def _first_group(patterns: list[str], text: str, flags: int = re.I) -> str:
    for pattern in patterns:
        match = re.search(pattern, text, flags)
        if match and match.group(1).strip():
            value = match.group(1).strip()
            if "\\" in value:
                try:
                    return json.loads(f'"{value}"')
                except (TypeError, ValueError):
                    pass
            return unescape(value)
    return ""


def _clean_avatar_url(value: str) -> str:
    raw = str(value or "").strip()
    if any(mark in raw for mark in ("{", "}", "$")):
        return ""
    return raw if raw.startswith(("http://", "https://", "//", "data:image/")) else ""


def parse_wechat_mp_profile(html: str, page_url: str = "") -> dict:
    raw = html or ""
    text = _clean_html_text(raw)
    nickname = _first_group([
        r'class=["\'][^"\']*(?:account_nickname|account-nickname|nickname)[^"\']*["\'][^>]*>\s*([^<]+)',
        r'"(?:nickname|nick_name)"\s*:\s*"((?:\\.|[^"\\])+)"',
        r"(?:公众号名称|昵称)\s*[：:]\s*([^；;|]+)",
        r'"name"\s*:\s*"((?:\\.|[^"\\])+)"',
    ], raw)
    if not nickname and text:
        nickname = _first_group([r"(?:公众号名称|昵称)\s*[：:]\s*([^；;|]+)"], text)
    douyin_id = _first_group([
        r'"(?:alias|user_name|username)"\s*:\s*"((?:\\.|[^"\\])+)"',
        r"(?:微信号|公众号ID|原始ID|原始账号)\s*[：:]\s*([A-Za-z0-9_\-]+)",
    ], raw)
    if not douyin_id and text:
        douyin_id = _first_group([r"(?:微信号|公众号ID|原始ID|原始账号)\s*[：:]\s*([A-Za-z0-9_\-]+)"], text)
    uid = _first_group([
        r'"(?:appid|app_id|uin)"\s*:\s*"?([A-Za-z0-9_\-]+)"?',
        r"(?:AppID|uin)\s*[：:]\s*([A-Za-z0-9_\-]+)",
    ], raw)
    if not uid and text:
        uid = _first_group([r"(?:AppID|uin)\s*[：:]\s*([A-Za-z0-9_\-]+)"], text)
    avatar = _first_group([
        r'<img[^>]+class=["\'][^"\']*(?:avatar|head_img|headimg)[^"\']*["\'][^>]+src=["\']([^"\']+)',
        r'<img[^>]+src=["\']([^"\']+)["\'][^>]+class=["\'][^"\']*(?:avatar|head_img|headimg)',
        r'"(?:head_img|head_image|headimg|round_head_img|avatar)"\s*:\s*"((?:\\.|[^"\\])+)"',
    ], raw).replace("&amp;", "&")
    avatar = _clean_avatar_url(avatar)
    follower_text = _first_group([r"(?:粉丝数|粉丝人数|订阅人数)\s*[：:]\s*([0-9,，.万wW]+)"], text)
    followers = 0
    if follower_text:
        normalized = follower_text.replace(",", "").replace("，", "")
        try:
            followers = int(float(re.sub(r"[^0-9.]", "", normalized)) * (10000 if re.search(r"[万wW]", follower_text) else 1))
        except ValueError:
            followers = 0
    return {
        "nickname": nickname,
        "douyin_id": douyin_id,
        "uid": uid,
        "avatar": avatar,
        "follower_count": followers,
        "page_url": page_url,
    }


def wechat_mp_setting_url(token: str) -> str:
    return f"https://mp.weixin.qq.com/cgi-bin/settingpage?t=setting/index&action=index&token={token}&lang=zh_CN"


def wechat_mp_draft_url(token: str = "") -> str:
    suffix = f"&token={token}" if token else ""
    return f"https://mp.weixin.qq.com/cgi-bin/appmsg?begin=0&count=10&type=77&action=list_card{suffix}&lang=zh_CN"


def wechat_mp_publish_list_url(token: str = "") -> str:
    suffix = f"&token={token}" if token else ""
    return f"https://mp.weixin.qq.com/cgi-bin/appmsgpublish?sub=list&begin=0&count=10{suffix}&lang=zh_CN"


def wechat_mp_compose_url(token: str) -> str:
    return f"https://mp.weixin.qq.com/cgi-bin/appmsg?t=media/appmsg_edit_v2&action=edit&isNew=1&type=77&createType=8&token={token}&lang=zh_CN"


async def interactive_wechat_mp_login(
    mgr: BrowserManager,
    identity: Identity,
    timeout_seconds: int = 900,
    force_reauth: bool = False,
) -> tuple[bool, str, str]:
    ctx = await mgr.open_headed(identity)
    if force_reauth:
        await ctx.clear_cookies()
    await _open_first_environment_check(mgr, identity, ctx)
    page = await ctx.new_page()
    await _focus(page)
    logged = False
    nickname = ""
    state_json = ""
    profile = {}
    try:
        nav_state = await _goto_login_page(page, MP_HOME_URL, identity=identity)
        if nav_state == "closed":
            return False, "", ""
        waited = 0.0
        while waited < timeout_seconds:
            if page.is_closed():
                break
            try:
                cookies = await ctx.cookies()
            except Exception:
                break
            if wechat_mp_session_ready(page.url, cookies):
                logged = True
                break
            await asyncio.sleep(0.5)
            waited += 0.5
        if logged:
            token = wechat_mp_token(page.url)
            contents = []
            try:
                await page.goto(wechat_mp_setting_url(token), wait_until="domcontentloaded", timeout=45000)
                contents.append((await page.content(), page.url))
            except Exception:
                pass
            if not contents:
                try:
                    await page.goto(MP_HOME_URL, wait_until="domcontentloaded", timeout=30000)
                    contents.append((await page.content(), page.url))
                except Exception:
                    pass
            for html, url in contents:
                candidate = parse_wechat_mp_profile(html, url)
                for key in ("nickname", "douyin_id", "uid", "avatar", "follower_count"):
                    if candidate.get(key) and not profile.get(key):
                        profile[key] = candidate[key]
            nickname = profile.get("nickname") or "微信公众号"
            profile["nickname"] = nickname
            identity.observed_login_profile = dict(profile)
            state_json = json.dumps(
                await capture_context_storage_state(ctx, platform="wechat_mp"),
                ensure_ascii=False,
            )
    finally:
        closer = getattr(mgr, "close_context", None)
        if callable(closer):
            try:
                await closer(identity.key)
            except Exception:
                pass
        try:
            await ctx.close()
        except Exception:
            pass
    return logged, state_json, nickname


async def fetch_wechat_mp_profile(mgr: BrowserManager, identity: Identity) -> tuple[dict, str]:
    ctx = await mgr.open_headed(identity)
    page = await ctx.new_page()
    try:
        await page.goto(MP_HOME_URL, wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(1500)
        cookies = await ctx.cookies()
        if not wechat_mp_session_ready(page.url, cookies):
            return {}, "logged_out"
        profile = parse_wechat_mp_profile(await page.content(), page.url)
        if not all(profile.get(key) for key in ("nickname", "douyin_id", "uid", "avatar")):
            token = wechat_mp_token(page.url)
            if token:
                await page.goto(wechat_mp_setting_url(token), wait_until="domcontentloaded", timeout=45000)
                setting_profile = parse_wechat_mp_profile(await page.content(), page.url)
                for key in ("nickname", "douyin_id", "uid", "avatar", "follower_count"):
                    if setting_profile.get(key) and not profile.get(key):
                        profile[key] = setting_profile[key]
        if not any(profile.get(key) for key in ("nickname", "douyin_id", "uid", "avatar")):
            return {}, "profile_unavailable"
        return profile, ""
    except Exception:
        return {}, "error"
    finally:
        try:
            await page.close()
        except Exception:
            pass
