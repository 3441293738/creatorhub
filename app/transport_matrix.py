"""Transport capability matrix and per-account isolation diagnostics.

The matrix is the single source of truth for UI labels and routes that must
honour an explicit API-only/browser-only selection.  It deliberately contains
no credentials or proxy addresses.
"""
from __future__ import annotations

import hashlib
import json
import os
from collections import Counter
from pathlib import Path
from typing import Any, Iterable


TRANSPORT_SPECS: tuple[dict[str, Any], ...] = (
    # Douyin reads controlled by douyin_read_mode.
    {"platform": "douyin", "operation": "keyword_collection", "label": "关键词采集",
     "setting": "douyin_read_mode", "api": True, "browser": True, "cli": True,
     "hybrid_order": "api_first",
     "note": "已启用并授权官方 CLI 时优先走 OpenAPI V3 搜索与评论抓取（零验证码）；未命中时回退网页 API/浏览器"},
    {"platform": "douyin", "operation": "public_monitor", "label": "公开作品/评论/弹幕监控",
     "setting": "douyin_read_mode", "api": True, "browser": True, "cli": True,
     "auth_protocol": "douyin-open-cli OAuth / a_bogus + account-bound webSign",
     "wire_protocol": "OpenAPI HTTPS JSON / WebSocket protobuf",
     "note": "评论监控在已启用官方 CLI 时优先走 OpenAPI 稳定分页，其余监控保持原生通道"},
    {"platform": "douyin", "operation": "account_works", "label": "本账号作品同步",
     "setting": "douyin_read_mode", "api": True, "browser": True, "cli": True},
    {"platform": "douyin", "operation": "share_download", "label": "通用链接下载详情",
     "setting": "douyin_read_mode", "api": True, "browser": True,
     "hybrid_order": "api_first",
     "note": "默认优先 API，普通读取失败时回退账号浏览器；登录失效或安全验证时停止"},
    {"platform": "douyin", "operation": "own_work_comments", "label": "本账号作品评论抓取",
     "setting": "douyin_read_mode", "api": True, "browser": True, "cli": True},
    {"platform": "douyin", "operation": "following_list", "label": "关注列表同步",
     "setting": "douyin_read_mode", "api": True, "browser": True},
    {"platform": "douyin", "operation": "account_profile", "label": "账号资料/登录态体检",
     "setting": "douyin_profile_mode", "api": True, "browser": True, "cli": True,
     "note": "已授权官方 CLI 的抖音号体检与每日粉丝快照优先走 OpenAPI user profile（免开浏览器）"},
    {"platform": "douyin", "operation": "followers_list", "label": "粉丝列表同步",
     "setting": "douyin_followers_mode", "api": True, "browser": True,
     "note": "直连接口受账号风控影响时，混合模式会回退浏览器"},
    {"platform": "douyin", "operation": "dm_sync", "label": "私信会话/历史同步",
     "setting": "douyin_dm_sync_mode", "api": True, "browser": True,
     "auth_protocol": "account Cookie", "wire_protocol": "imapi protobuf",
     "note": "API 使用 imapi protobuf 初始化会话并按需读取历史"},
    {"platform": "douyin", "operation": "creator_danmaku", "label": "本账号创作中心弹幕",
     "setting": "douyin_creator_danmaku_mode", "api": True, "browser": True,
     "note": "API 按本账号作品 ID 读取弹幕；浏览器模式保留创作中心流程"},
    # Douyin writes controlled by douyin_write_mode.
    {"platform": "douyin", "operation": "comment_write", "label": "评论/回复发送",
     "setting": "douyin_write_mode", "api": True, "browser": True, "cli": True,
     "hybrid_order": "api_first",
     "note": "支持浏览器、网页 API 或抖音官方 CLI（开启并完成 CLI 扫码授权后自动生效）"},
    {"platform": "douyin", "operation": "follow_write", "label": "关注/取关",
     "setting": "douyin_write_mode", "api": True, "browser": True,
     "hybrid_order": "api_first"},
    {"platform": "douyin", "operation": "dm_send", "label": "已有会话私信发送",
     "setting": "douyin_write_mode", "api": True, "browser": True,
     "hybrid_order": "api_first", "auth_protocol": "account Cookie",
     "wire_protocol": "imapi protobuf"},
    {"platform": "douyin", "operation": "publish", "label": "发布作品",
     "setting": "douyin_publish_mode", "api": False, "browser": True, "cli": True,
     "requires_douyin_open_cli": True,
     "auth_protocol": "douyin-open-cli OAuth (video.create) / creator.douyin.com RPA",
     "wire_protocol": "OpenAPI HTTPS JSON + multipart / Browser RPA",
     "note": "视频与封面支持抖音官方 CLI 直发；图文与存草稿箱固定走创作中心浏览器"},

    # XHS modes that are actually configurable today.
    {"platform": "xhs", "operation": "public_monitor", "label": "作品/关键词/公开评论读取",
     "setting": "xhs_read_mode", "api": True, "browser": True,
     "auth_protocol": "x-s / x-t / x-s-common + a1",
     "wire_protocol": "JSON", "signer_runtime": "persistent_node"},
    {"platform": "xhs", "operation": "comment_write", "label": "评论/回复发送",
     "setting": "xhs_comment_write_mode", "api": True, "browser": True,
     "manual": True, "native_browser_override": True},
    {"platform": "xhs", "operation": "publish", "label": "发布作品",
     "setting": "xhs_publish_mode", "api": True, "browser": True,
     "native_browser_override": True,
     "auth_protocol": "x-s / x-t / x-rap-param + COS HMAC-SHA1",
     "wire_protocol": "JSON + binary upload"},
    {"platform": "xhs", "operation": "follows", "label": "关注/粉丝列表",
     "setting": "", "fixed": "unavailable", "api": False, "browser": False,
     "note": "网页端未提供该列表"},
    # Rednote (海外小红书): strictly isolated rednote.com 4-domain boundary + XYS/XYW+b1 API & RPA.
    {"platform": "rednote", "operation": "public_monitor", "label": "作品/关键词/收藏与公开评论读取",
     "setting": "rednote_read_mode", "default": "hybrid", "api": True, "browser": True,
     "hybrid_order": "api_first",
     "auth_protocol": "rednote.com Cookie + XYS / XYW + b1 / dsllt + a1",
     "wire_protocol": "HTTPS JSON + SSR __INITIAL_STATE__"},
    {"platform": "rednote", "operation": "account_works", "label": "本账号资料/作品同步与可见性删除管理",
     "setting": "rednote_read_mode", "default": "hybrid", "api": True, "browser": True,
     "hybrid_order": "api_first",
     "auth_protocol": "webapi.rednote.com + creator.rednote.com XYS/XYW + b1",
     "wire_protocol": "HTTPS JSON"},
    {"platform": "rednote", "operation": "publish", "label": "图文与视频笔记发布",
     "setting": "rednote_publish_mode", "default": "browser", "api": True, "browser": True,
     "auth_protocol": "creator.rednote.com RPA / 实验性 XYS + b1 + x-rap-param (//webapi.rednote.com)",
     "wire_protocol": "COS upload + HTTPS JSON"},
    {"platform": "rednote", "operation": "comment_write", "label": "评论写入与自动计划",
     "setting": "", "fixed": "unavailable", "api": False, "browser": False,
     "note": "海外小红书暂未开放评论写入与自动计划"},
    {"platform": "rednote", "operation": "dm_sync", "label": "私信会话/自动回复",
     "setting": "", "fixed": "unavailable", "api": False, "browser": False,
     "note": "海外小红书暂未开放国内 RWP 私信协议通道"},
    {"platform": "rednote", "operation": "follows", "label": "关注/粉丝列表",
     "setting": "", "fixed": "unavailable", "api": False, "browser": False,
     "note": "网页端未提供该列表"},
    # Platforms without a supported direct transport remain explicit rather
    # than being silently grouped under a global API selector.
    {"platform": "kuaishou", "operation": "account_management", "label": "作品/评论/关注/写入",
     "setting": "", "fixed": "browser", "api": False, "browser": True},
    {"platform": "shipinhao", "operation": "account_management", "label": "作品/评论/发布",
     "setting": "", "fixed": "browser", "api": False, "browser": True,
     "auth_protocol": "X-WECHAT-UIN + device fingerprint + plugin session",
     "wire_protocol": "JSON / form requests"},
    {"platform": "shipinhao", "operation": "finder_protocol", "label": "搜索/创作者/全量评论协议采集",
     "setting": "channels_read_mode", "api": True, "browser": True,
     "hybrid_order": "api_first",
     "requires_channels_cdp": True,
     "auth_protocol": "WeixinJSBridge finderH5ExtTransfer (cmdid 10753) + WMPF loopback CDP",
     "wire_protocol": "Loopback CDP / WMPF protobuf + JSON",
     "note": "auto 模式优先复用已登录桌面微信原生 Finder 服务，不可达时回退创作者助手页面"},
    {"platform": "shipinhao", "operation": "share_download", "label": "分享解析与加密视频 WxIsaac64 解码",
     "setting": "channels_read_mode", "api": True, "browser": True,
     "hybrid_order": "api_first",
     "requires_channels_cdp": True,
     "auth_protocol": "finderGetCommentDetail + finder-preview API + WxIsaac64 128KiB XOR",
     "wire_protocol": "HTTPS JSON + encrypted MP4 stream"},
    # Bilibili WBI / Cookie / Broadcast Protobuf + member.bilibili.com RPA.
    {"platform": "bilibili", "operation": "public_monitor", "label": "空间/搜索/评论/弹幕读取",
     "setting": "bilibili_read_mode", "api": True, "browser": True,
     "hybrid_order": "api_first",
     "auth_protocol": "WBI w_rid/wts + buvid3/4 + SESSDATA",
     "wire_protocol": "HTTPS JSON + deflate XML danmaku"},
    {"platform": "bilibili", "operation": "account_works", "label": "本账号资料/创作中心稿件/统计",
     "setting": "bilibili_read_mode", "api": True, "browser": True,
     "hybrid_order": "api_first",
     "auth_protocol": "SESSDATA + bili_jct + RSA-OAEP correspond refresh",
     "wire_protocol": "HTTPS JSON"},
    {"platform": "bilibili", "operation": "following_list", "label": "关注列表同步",
     "setting": "bilibili_read_mode", "api": True, "browser": True,
     "hybrid_order": "api_first",
     "auth_protocol": "SESSDATA + /x/relation/followings",
     "wire_protocol": "HTTPS JSON"},
    {"platform": "bilibili", "operation": "followers_list", "label": "粉丝列表同步",
     "setting": "bilibili_read_mode", "api": True, "browser": True,
     "hybrid_order": "api_first",
     "auth_protocol": "SESSDATA + /x/relation/followers",
     "wire_protocol": "HTTPS JSON"},
    {"platform": "bilibili", "operation": "dm_sync", "label": "私信会话/历史与 Broadcast 推送",
     "setting": "bilibili_read_mode", "api": True, "browser": False,
     "auth_protocol": "SESSDATA + WBI new_sessions + Broadcast AuthReq",
     "wire_protocol": "HTTPS JSON + WSS 8-type Protobuf WatchNotify"},
    {"platform": "bilibili", "operation": "comment_write", "label": "评论/回复/点赞/删除与关注",
     "setting": "bilibili_write_mode", "api": True, "browser": True,
     "hybrid_order": "api_first",
     "auth_protocol": "bili_jct CSRF + SESSDATA",
     "wire_protocol": "x-www-form-urlencoded"},
    {"platform": "bilibili", "operation": "dm_send", "label": "私信发送",
     "setting": "bilibili_write_mode", "api": True, "browser": False,
     "auth_protocol": "WBI (w_sender_uid/w_receiver_id/w_dev_id) + bili_jct",
     "wire_protocol": "x-www-form-urlencoded"},
    {"platform": "bilibili", "operation": "publish", "label": "视频投稿与图文动态发布",
     "setting": "", "fixed": "browser", "api": False, "browser": True,
     "auth_protocol": "member.bilibili.com RPA + add/v3 payload merge",
     "wire_protocol": "UPOS + HTTPS JSON"},
    # Instagram Mobile API v1 (Bearer IGT:2 + SIGNATURE.) + Web Session HTTP + Web RPA.
    {"platform": "instagram", "operation": "public_monitor", "label": "主页/话题/Reels/评论读取",
     "setting": "instagram_read_mode", "api": True, "browser": True,
     "hybrid_order": "api_first",
     "auth_protocol": "Bearer IGT:2 + Web Cookie / X-CSRFToken",
     "wire_protocol": "HTTPS JSON + chunked NDJSON (clips/user)"},
    {"platform": "instagram", "operation": "account_works", "label": "本账号资料与作品列表同步",
     "setting": "instagram_read_mode", "api": True, "browser": True,
     "hybrid_order": "api_first",
     "auth_protocol": "Bearer IGT:2 + response header token writeback",
     "wire_protocol": "HTTPS JSON"},
    {"platform": "instagram", "operation": "following_list", "label": "关注列表同步",
     "setting": "instagram_read_mode", "api": True, "browser": True,
     "hybrid_order": "api_first",
     "auth_protocol": "Bearer IGT:2 + RankTokenCache (/friendships/following/)",
     "wire_protocol": "HTTPS JSON"},
    {"platform": "instagram", "operation": "followers_list", "label": "粉丝列表同步",
     "setting": "instagram_read_mode", "api": True, "browser": True,
     "hybrid_order": "api_first",
     "auth_protocol": "Bearer IGT:2 + RankTokenCache (/friendships/followers/)",
     "wire_protocol": "HTTPS JSON"},
    {"platform": "instagram", "operation": "dm_sync", "label": "Direct v2 私信收件箱与历史同步",
     "setting": "instagram_read_mode", "api": True, "browser": False,
     "auth_protocol": "Bearer IGT:2 + Web direct_v2/inbox fallback",
     "wire_protocol": "HTTPS JSON (microsecond timestamp)"},
    {"platform": "instagram", "operation": "comment_write", "label": "评论/回复/点赞与关注",
     "setting": "instagram_write_mode", "api": True, "browser": True,
     "hybrid_order": "api_first",
     "auth_protocol": "signed_body=SIGNATURE. + HMAC-SHA256 user_breadcrumb",
     "wire_protocol": "x-www-form-urlencoded"},
    {"platform": "instagram", "operation": "dm_send", "label": "Direct v2 私信发送(文本/链接/图视)",
     "setting": "instagram_write_mode", "api": True, "browser": False,
     "auth_protocol": "Bearer IGT:2 + unique_time_id client_context",
     "wire_protocol": "x-www-form-urlencoded (broadcast/text | link | configure_*)"},
    {"platform": "instagram", "operation": "publish", "label": "图文/轮播/Reels/快拍发布",
     "setting": "instagram_write_mode", "api": True, "browser": True,
     "hybrid_order": "api_first", "native_browser_override": True,
     "auth_protocol": "rupload_igphoto/igvideo + %20 SIGNATURE. configure + Web RPA",
     "wire_protocol": "Binary stream + x-www-form-urlencoded"},
    # X (Twitter): Syndication/REST v1.1 lightweight HTTP + isolated Browser GraphQL interception & RPA.
    {"platform": "twitter", "operation": "public_monitor", "label": "主页/关键词/推文详情与评论读取",
     "setting": "twitter_read_mode", "api": True, "browser": True,
     "hybrid_order": "api_first",
     "auth_protocol": "Syndication token + auth_token/ct0 + Browser GraphQL interception",
     "wire_protocol": "HTTPS JSON (UserTweets / SearchTimeline / TweetDetail)"},
    {"platform": "twitter", "operation": "account_works", "label": "本账号资料与推文列表同步",
     "setting": "twitter_read_mode", "api": True, "browser": True,
     "hybrid_order": "api_first",
     "auth_protocol": "OAuth2Session Bearer + ct0 CSRF + Browser UserTweets",
     "wire_protocol": "HTTPS JSON"},
    {"platform": "twitter", "operation": "following_list", "label": "关注列表同步",
     "setting": "twitter_read_mode", "api": False, "browser": True,
     "note": "X Following GraphQL 需浏览器 x-client-transaction-id 签名",
     "auth_protocol": "Isolated Browser Session (Following GraphQL + UserCell)",
     "wire_protocol": "HTTPS JSON"},
    {"platform": "twitter", "operation": "followers_list", "label": "粉丝列表同步",
     "setting": "twitter_read_mode", "api": False, "browser": True,
     "note": "X Followers GraphQL 需浏览器 x-client-transaction-id 签名",
     "auth_protocol": "Isolated Browser Session (Followers GraphQL + UserCell)",
     "wire_protocol": "HTTPS JSON"},
    {"platform": "twitter", "operation": "dm_sync", "label": "X 私信收件箱与会话历史同步",
     "setting": "twitter_read_mode", "api": True, "browser": True,
     "hybrid_order": "api_first",
     "auth_protocol": "OAuth2Session Bearer + ct0 (/i/api/1.1/dm/inbox_initial_state) + Browser fallback",
     "wire_protocol": "HTTPS JSON"},
    {"platform": "twitter", "operation": "comment_write", "label": "回复/点赞/转推/引用与关注",
     "setting": "twitter_write_mode", "fixed": "browser", "api": False, "browser": True,
     "auth_protocol": "Isolated Browser RPA + CreateTweet/FavoriteTweet/CreateRetweet confirm",
     "wire_protocol": "Browser GraphQL JSON"},
    {"platform": "twitter", "operation": "dm_send", "label": "X 私信发送",
     "setting": "twitter_write_mode", "fixed": "browser", "api": False, "browser": True,
     "auth_protocol": "Isolated Browser RPA + dm/new2.json confirm",
     "wire_protocol": "Browser REST/GraphQL JSON"},
    {"platform": "twitter", "operation": "publish", "label": "纯文本/图集(≤4)/视频推文发布与首评",
     "setting": "twitter_write_mode", "fixed": "browser", "api": False, "browser": True,
     "auth_protocol": "x.com/compose/post RPA + CreateTweet rest_id interception",
     "wire_protocol": "Chunked media upload + GraphQL CreateTweet"},
    # Facebook: Pure-HTTP SSR + dynamic live-learned RelayModern /api/graphql/ + isolated Browser fallback & RPA.
    {"platform": "facebook", "operation": "public_monitor", "label": "主页/群组/关键词/帖子详情与评论读取",
     "setting": "facebook_read_mode", "api": True, "browser": True,
     "hybrid_order": "api_first",
     "auth_protocol": "c_user/xs + dynamic fb_dtsg/lsd + live GraphQL Registry + Browser fallback",
     "wire_protocol": "HTTPS SSR + RelayModern /api/graphql/ (NDJSON)"},
    {"platform": "facebook", "operation": "account_works", "label": "本账号资料、公共主页、群组与帖子同步",
     "setting": "facebook_read_mode", "api": True, "browser": True,
     "hybrid_order": "api_first",
     "auth_protocol": "c_user/xs + dynamic GraphQL Registry + i_user Page Switch + Browser fallback",
     "wire_protocol": "HTTPS SSR + RelayModern /api/graphql/"},
    {"platform": "facebook", "operation": "following_list", "label": "好友/关注列表同步",
     "setting": "facebook_read_mode", "api": False, "browser": True,
     "auth_protocol": "Isolated Browser Session (me/friends & following)",
     "wire_protocol": "Browser DOM / GraphQL"},
    {"platform": "facebook", "operation": "followers_list", "label": "粉丝列表同步",
     "setting": "facebook_read_mode", "api": False, "browser": True,
     "auth_protocol": "Isolated Browser Session (me/followers)",
     "wire_protocol": "Browser DOM / GraphQL"},
    {"platform": "facebook", "operation": "dm_sync", "label": "Messenger 私信收件箱与会话历史同步",
     "setting": "facebook_read_mode", "api": False, "browser": True,
     "auth_protocol": "Isolated Browser Session (/messages/t/)",
     "wire_protocol": "Browser DOM / Messenger"},
    {"platform": "facebook", "operation": "comment_write", "label": "评论/回复/7种表情点赞/分享/关注与入群",
     "setting": "facebook_write_mode", "fixed": "browser", "api": False, "browser": True,
     "auth_protocol": "Isolated Browser RPA + Optional i_user Page Identity",
     "wire_protocol": "Browser Comet GraphQL"},
    {"platform": "facebook", "operation": "dm_send", "label": "Messenger 私信发送(文本/图片)",
     "setting": "facebook_write_mode", "fixed": "browser", "api": False, "browser": True,
     "auth_protocol": "Isolated Browser RPA (/messages/t/ & Profile Message)",
     "wire_protocol": "Browser Messenger"},
    {"platform": "facebook", "operation": "publish", "label": "个人主页/公共主页/群组/快拍发布与首评",
     "setting": "facebook_write_mode", "fixed": "browser", "api": False, "browser": True,
     "auth_protocol": "Isolated Browser RPA + i_user Page Switch + ComposerStoryCreate interception",
     "wire_protocol": "Browser Media Upload + Comet GraphQL"},
    # YouTube: SSR ytInitialData + Innertube Web (/youtubei/v1/*) + isolated Browser fallback & Studio RPA.
    {"platform": "youtube", "operation": "public_monitor", "label": "频道/Shorts/关键词搜索与评论读取",
     "setting": "youtube_read_mode", "api": True, "browser": True,
     "hybrid_order": "api_first",
     "auth_protocol": "Google/YouTube Cookie + SAPISIDHASH + Innertube Web + Browser fallback",
     "wire_protocol": "HTTPS SSR (ytInitialData) + Innertube JSON"},
    {"platform": "youtube", "operation": "account_works", "label": "本账号频道资料、多频道切换列表与视频同步",
     "setting": "youtube_read_mode", "api": True, "browser": True,
     "hybrid_order": "api_first",
     "auth_protocol": "SAPISIDHASH + account_menu / channel_switcher + Browser fallback",
     "wire_protocol": "HTTPS SSR + Innertube JSON"},
    {"platform": "youtube", "operation": "following_list", "label": "已订阅频道列表同步",
     "setting": "youtube_read_mode", "api": True, "browser": True,
     "hybrid_order": "api_first",
     "auth_protocol": "Google/YouTube Cookie (/feed/channels) + Browser fallback",
     "wire_protocol": "HTTPS SSR + Innertube browse"},
    {"platform": "youtube", "operation": "followers_list", "label": "订阅者(粉丝)名单",
     "setting": "", "fixed": "unavailable", "api": False, "browser": False,
     "note": "YouTube 网页端不公开完整订阅者名单"},
    {"platform": "youtube", "operation": "dm_sync", "label": "站内私信",
     "setting": "", "fixed": "unavailable", "api": False, "browser": False,
     "note": "YouTube 平台无站内私信功能"},
    {"platform": "youtube", "operation": "comment_write", "label": "评论/回复/点赞/点踩/订阅与观看养号",
     "setting": "youtube_write_mode", "fixed": "browser", "api": False, "browser": True,
     "auth_protocol": "Isolated Browser RPA + Optional channel_switcher Identity",
     "wire_protocol": "Browser YouTube Web / Shorts DOM"},
    {"platform": "youtube", "operation": "publish", "label": "YouTube Studio 视频/Shorts 发布与首评",
     "setting": "youtube_write_mode", "fixed": "browser", "api": False, "browser": True,
     "auth_protocol": "studio.youtube.com RPA + channel_switcher + Custom Thumbnail & Playlists",
     "wire_protocol": "Browser Studio Upload + Visibility Review"},
    {"platform": "youtube", "operation": "share_download", "label": "单条视频/Shorts 识别与高清音视频下载",
     "setting": "youtube_read_mode", "api": True, "browser": True,
     "hybrid_order": "api_first",
     "auth_protocol": "yt-dlp + Account Cookies + FFmpeg 无损封装",
     "wire_protocol": "HTTPS Adaptive DASH / Progressive MP4"},
)


def _setting_value(cfg: Any, name: str, default: str = "browser") -> str:
    engine = getattr(cfg, "engine", cfg)
    return str(getattr(engine, name, default) or default).strip().lower()


def _channels_cdp_readiness(cfg: Any) -> dict[str, Any]:
    engine = getattr(cfg, "engine", cfg)
    proxy_enabled = bool(getattr(engine, "channels_proxy_enabled", False))
    endpoint = str(getattr(engine, "channels_cdp_endpoint", "") or "").strip()
    endpoint_file = str(getattr(engine, "channels_cdp_endpoint_file", "") or "").strip()
    if proxy_enabled:
        from .platforms.channels.proxy_bridge import get_active_proxy_manager

        mgr = get_active_proxy_manager()
        if mgr is None or not mgr.running:
            return {
                "configured": True,
                "ready": False,
                "source": "proxy",
                "error": "已启用内置视频号代理模式，但本地代理尚未启动",
            }
        st = mgr.status()
        if int(st.get("ready_pages") or 0) > 0:
            return {
                "configured": True,
                "ready": True,
                "source": "proxy",
                "error": "",
            }
        if int(st.get("connected_pages") or 0) > 0:
            return {
                "configured": True,
                "ready": False,
                "source": "proxy",
                "error": "已连接微信视频号页面，正在等待协议运行时加载完成",
            }
        return {
            "configured": True,
            "ready": False,
            "source": "proxy",
            "error": "内置视频号代理已运行，请在桌面微信中打开一次视频号页面",
        }
    if endpoint_file:
        from .platforms.channels.wmpf_cdp import inspect_endpoint_file

        info = inspect_endpoint_file(endpoint_file)
        ready = bool(info.get("exists") and info.get("valid"))
        return {
            "configured": True,
            "ready": ready,
            "source": "endpoint_file",
            "error": "" if ready else str(info.get("error") or "口令文件不可用"),
        }
    if endpoint:
        return {
            "configured": True,
            "ready": True,
            "source": "endpoint",
            "error": "",
        }
    return {
        "configured": False,
        "ready": False,
        "source": "none",
        "error": "",
    }


def _douyin_open_cli_readiness(cfg: Any) -> dict[str, Any]:
    from .platforms.douyin.open_cli import find_douyin_open_cli

    engine = getattr(cfg, "engine", cfg)
    enabled = bool(getattr(engine, "douyin_open_cli_enabled", False))
    custom_path = str(getattr(engine, "douyin_open_cli_path", "") or "").strip()
    binary = find_douyin_open_cli(custom_path)
    installed = bool(binary)
    return {
        "enabled": enabled,
        "installed": installed,
        "ready": bool(enabled and installed),
        "binary_path": binary,
    }


def transport_spec(platform: str, operation: str) -> dict[str, Any]:
    for spec in TRANSPORT_SPECS:
        if spec["platform"] == platform and spec["operation"] == operation:
            return spec
    raise KeyError(f"unknown transport operation: {platform}/{operation}")


def resolve_transport(cfg: Any, platform: str, operation: str,
                      account: Any = None) -> dict[str, Any]:
    """Return configured and effective transport for one operation."""
    spec = transport_spec(platform, operation)
    setting = str(spec.get("setting") or "")
    fallback_default = str(spec.get("default") or "browser")
    configured = str(spec.get("fixed") or (
        _setting_value(cfg, setting, fallback_default) if setting else fallback_default))
    effective = configured
    reason = ""

    if (spec.get("native_browser_override") and account is not None
            and getattr(account, "identity_mode", "") == "native"
            and configured == "api"):
        effective = "browser"
        reason = "原生身份账号固定使用浏览器通道"
    elif configured in {"protocol", "native"}:
        if spec.get("api"):
            effective = "api"
        else:
            effective = "unavailable"
            reason = str(spec.get("note") or "该操作不支持原生协议")
    elif configured == "cli":
        if spec.get("cli"):
            cli_state = _douyin_open_cli_readiness(cfg)
            if cli_state["ready"]:
                effective = "cli"
                reason = "使用抖音官方 CLI（需目标账号已完成官方 CLI 扫码授权）"
            else:
                effective = "unavailable"
                reason = (
                    "未检测到 douyin-open-cli，请前往「设置 → 抖音官方 CLI」安装或指定路径"
                    if not cli_state["installed"]
                    else "尚未启用抖音官方 CLI 通道，请在「设置 → 抖音官方 CLI」开启"
                )
        elif spec.get("browser"):
            effective = "browser"
            reason = "抖音官方 CLI 暂不支持该操作，继续使用浏览器通道"
        else:
            effective = "unavailable"
            reason = "该操作不支持官方 CLI"
    elif configured == "manual" and spec.get("manual"):
        effective = "manual"
    elif configured in {"hybrid", "auto"}:
        if spec.get("requires_douyin_open_cli") and spec.get("cli") and spec.get("browser"):
            cli_state = _douyin_open_cli_readiness(cfg)
            if cli_state["ready"]:
                effective = "hybrid"
                reason = "视频投稿优先走抖音官方 CLI，图文/存草稿或未授权时自动回退浏览器"
            else:
                effective = "browser"
                reason = (
                    "抖音官方 CLI 未启用或未安装，当前回退创作中心浏览器发布"
                )
        elif spec.get("api") and spec.get("browser"):
            effective = "hybrid"
        elif spec.get("api"):
            effective = "api"
        elif spec.get("browser"):
            effective = "browser"
            reason = str(spec.get("note") or "该操作仅支持浏览器")
        else:
            effective = "unavailable"
    elif configured == "api" and not spec.get("api"):
        effective = "unavailable"
        reason = str(spec.get("note") or "该操作不支持 API")
    elif configured == "browser" and not spec.get("browser"):
        effective = "unavailable"
        reason = str(spec.get("note") or "该操作不支持浏览器")
    elif configured not in {"api", "browser", "cli", "manual", "unavailable"}:
        effective = "unavailable"
        reason = "配置值无效"

    if spec.get("requires_channels_cdp") and effective not in {"browser", "unavailable"}:
        readiness = _channels_cdp_readiness(cfg)
        if not readiness["ready"]:
            prefix = f"{readiness['error']}；" if readiness["error"] else "未配置本机微信 CDP 端点；"
            if configured in {"protocol", "native"}:
                effective = "unavailable"
                reason = readiness["error"] or "未配置本机微信 Finder CDP 端点，请在「设置 → 视频号微信通道」配置"
            elif operation == "finder_protocol":
                effective = "browser"
                reason = prefix + "当前仅回退创作者助手读取本账号作品与评论"
            else:
                effective = "api"
                reason = prefix + "分享解析仅走公开预览接口（加密视频解码需连接微信通道）"
        elif not reason:
            if readiness["source"] == "proxy":
                reason = "已通过内置本机代理连接桌面微信视频号协议通道"
            elif readiness["source"] == "endpoint_file":
                reason = "已就绪 WMPF 控制口令文件，可连接本机微信 Finder 协议"
            else:
                reason = "已配置本机微信 Finder CDP 端点"

    fallback = (
        "browser_on_confirmed_failure" if effective == "hybrid" else "none")
    if effective == "hybrid" and spec.get("hybrid_order") == "browser_first":
        fallback = "api_on_inconclusive_browser_failure"
    return {
        **spec,
        "configured_mode": configured,
        "effective_mode": effective,
        "fallback": fallback,
        "opens_browser": effective in {"browser", "hybrid"},
        "reason": reason,
    }


def douyin_client_environment(source: Any) -> dict[str, Any]:
    """Map an account/Identity to direct-request browser parameters."""
    locale = str(getattr(source, "locale", "") or "zh-CN")
    accept = str(getattr(source, "fp_accept_languages", "") or "").strip()
    if not accept:
        accept = f"{locale},{locale.split('-', 1)[0]};q=0.9"
    return {
        "locale": locale,
        "accept_language": accept,
        "screen_width": max(320, int(getattr(source, "viewport_w", 0) or 1536)),
        "screen_height": max(240, int(getattr(source, "viewport_h", 0) or 864)),
    }


def _normalized_path(value: str) -> str:
    if not value:
        return ""
    return os.path.normcase(str(Path(value).expanduser().resolve()))


def _state_fingerprint(account: Any) -> str:
    raw = str(getattr(account, "storage_state", "") or
              getattr(account, "creator_storage_state", "") or "")
    if not raw:
        return ""
    # Normalize JSON when possible so formatting differences do not hide a
    # duplicate login state.  Only the digest is retained.
    try:
        raw = json.dumps(json.loads(raw), ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"))
    except (TypeError, ValueError):
        pass
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def build_transport_matrix(cfg: Any, accounts: Iterable[Any]) -> dict[str, Any]:
    from app.browser.manager import normalize_proxy

    accounts = list(accounts)
    rows = [resolve_transport(cfg, spec["platform"], spec["operation"])
            for spec in TRANSPORT_SPECS]
    profile_keys = [_normalized_path(str(getattr(a, "profile_dir", "") or ""))
                    for a in accounts]
    proxy_keys = [normalize_proxy(str(getattr(a, "proxy", "") or "").strip()) for a in accounts]
    exit_keys = [str(getattr(a, "exit_ip", "") or "").strip() for a in accounts]
    state_keys = [_state_fingerprint(a) for a in accounts]
    profile_counts = Counter(value for value in profile_keys if value)
    proxy_counts = Counter(value for value in proxy_keys if value)
    exit_counts = Counter(value for value in exit_keys if value)
    same_pf_proxy_counts = Counter(
        (str(getattr(a, "platform", "") or ""), p)
        for a, p in zip(accounts, proxy_keys)
        if p
    )
    same_pf_exit_counts = Counter(
        (str(getattr(a, "platform", "") or ""), ip)
        for a, ip in zip(accounts, exit_keys)
        if ip
    )
    state_counts = Counter(value for value in state_keys if value)
    isolation = []
    for account, profile_key, proxy_key, exit_key, state_key in zip(
            accounts, profile_keys, proxy_keys, exit_keys, state_keys):
        pf = str(getattr(account, "platform", "") or "")
        profile_isolated = bool(profile_key and profile_counts[profile_key] == 1)
        credential_isolated = bool(state_key and state_counts[state_key] == 1)
        same_pf_shared = bool(
            (proxy_key and same_pf_proxy_counts[(pf, proxy_key)] > 1)
            or (exit_key and same_pf_exit_counts[(pf, exit_key)] > 1)
        )
        network_isolated = bool(
            proxy_key
            and proxy_counts[proxy_key] == 1
            and (not exit_key or exit_counts[exit_key] == 1)
            and not same_pf_shared
        )
        environment_seed = "|".join((
            str(getattr(account, "id", "") or ""), state_key,
            str(getattr(account, "ua", "") or ""), proxy_key, exit_key,
            str(getattr(account, "locale", "") or ""),
            str(getattr(account, "viewport_w", "") or ""),
            str(getattr(account, "viewport_h", "") or ""),
        ))
        warnings: list[str] = []
        if not profile_isolated:
            warnings.append("浏览器 Profile 缺失或重复")
        if not credential_isolated:
            warnings.append("登录态缺失或与其他账号重复")
        if not proxy_key:
            warnings.append("风险提醒：未绑定代理（当前走本机直连，海外或多号同平台建议配置独立代理防关联）")
        elif same_pf_shared:
            warnings.append("风险提醒：同平台多个账号正共用同一代理或相同出口 IP（未拦截，建议尽量一号一代理）")
        elif not network_isolated:
            warnings.append("提醒：跨平台多个账号复用同一代理或出口 IP")
        isolation.append({
            "account_id": getattr(account, "id", None),
            "platform": pf,
            "nickname": str(getattr(account, "nickname", "") or ""),
            "status": str(getattr(account, "status", "") or ""),
            "profile_isolated": profile_isolated,
            "credential_isolated": credential_isolated,
            "api_session_isolated": True,
            "network_isolated": network_isolated,
            "network_scope": (
                "专属代理" if network_isolated
                else "未配代理" if not proxy_key
                else "同平台共享出口" if same_pf_shared
                else "跨平台复用代理"
            ),
            "api_environment_aligned": bool(
                getattr(account, "ua", "") and getattr(account, "locale", "")
                and getattr(account, "viewport_w", 0)
                and getattr(account, "viewport_h", 0)),
            "environment_id": hashlib.sha256(
                environment_seed.encode("utf-8")).hexdigest()[:12],
            "warnings": warnings,
        })
    channels_readiness = _channels_cdp_readiness(cfg)
    douyin_cli_readiness = _douyin_open_cli_readiness(cfg)
    return {
        "settings": {
            "douyin_read_mode": _setting_value(cfg, "douyin_read_mode", "hybrid"),
            "douyin_profile_mode": _setting_value(cfg, "douyin_profile_mode", "hybrid"),
            "douyin_followers_mode": _setting_value(cfg, "douyin_followers_mode", "hybrid"),
            "douyin_dm_sync_mode": _setting_value(cfg, "douyin_dm_sync_mode", "hybrid"),
            "douyin_creator_danmaku_mode": _setting_value(
                cfg, "douyin_creator_danmaku_mode", "hybrid"),
            "douyin_publish_mode": _setting_value(cfg, "douyin_publish_mode", "browser"),
            "douyin_write_mode": _setting_value(cfg, "douyin_write_mode", "browser"),
            "douyin_open_cli_enabled": douyin_cli_readiness["enabled"],
            "douyin_open_cli_installed": douyin_cli_readiness["installed"],
            "douyin_open_cli_ready": douyin_cli_readiness["ready"],
            "xhs_read_mode": _setting_value(cfg, "xhs_read_mode", "api"),
            "rednote_read_mode": _setting_value(cfg, "rednote_read_mode", "hybrid"),
            "rednote_publish_mode": _setting_value(cfg, "rednote_publish_mode", "browser"),
            "xhs_publish_mode": _setting_value(cfg, "xhs_publish_mode", "browser"),
            "xhs_comment_write_mode": _setting_value(
                cfg, "xhs_comment_write_mode", "browser"),
            "channels_read_mode": _setting_value(cfg, "channels_read_mode", "auto"),
            "bilibili_read_mode": _setting_value(cfg, "bilibili_read_mode", "hybrid"),
            "bilibili_write_mode": _setting_value(cfg, "bilibili_write_mode", "hybrid"),
            "instagram_read_mode": _setting_value(cfg, "instagram_read_mode", "hybrid"),
            "instagram_write_mode": _setting_value(cfg, "instagram_write_mode", "hybrid"),
            "twitter_read_mode": _setting_value(cfg, "twitter_read_mode", "hybrid"),
            "twitter_write_mode": _setting_value(cfg, "twitter_write_mode", "browser"),
            "facebook_read_mode": _setting_value(cfg, "facebook_read_mode", "hybrid"),
            "facebook_write_mode": _setting_value(cfg, "facebook_write_mode", "browser"),
            "channels_cdp_configured": channels_readiness["configured"],
            "channels_cdp_ready": channels_readiness["ready"],
            "channels_cdp_source": channels_readiness["source"],
        },
        "rows": rows,
        "accounts": isolation,
    }
