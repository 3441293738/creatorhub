"""浏览器自动化门面：保持原有导出，但改为按需加载。

导入 ``app.browser`` 本身不再拉起 Patchright；只有真正访问某个导出名时，
才会加载对应的子模块。这样 ``app.risk`` / ``app.netfp`` 等纯逻辑模块的单元
测试无需安装浏览器运行时。
"""
from __future__ import annotations

from importlib import import_module
from typing import Any

_EXPORTS: dict[str, str] = {
    # identity
    "Identity": "identity",
    "generate_identity_fields": "identity",
    "seed_from_id": "identity",
    "fingerprint_script": "identity",
    # manager
    "BrowserManager": "manager",
    "cookie_string_to_state": "manager",
    # login
    "interactive_login": "login",
    "interactive_creator_login": "login",
    "interactive_xhs_login": "login",
    "interactive_xhs_creator_login": "login",
    "interactive_rednote_login": "login",
    "interactive_rednote_creator_login": "login",
    "interactive_ks_login": "login",
    "interactive_ks_creator_login": "login",
    "interactive_channels_login": "login",
    "interactive_channels_creator_login": "login",
    "interactive_tiktok_login": "login",
    "interactive_bilibili_login": "login",
    "interactive_bilibili_creator_login": "login",
    "interactive_instagram_login": "login",
    "interactive_instagram_creator_login": "login",
    "interactive_twitter_login": "login",
    "interactive_twitter_creator_login": "login",
    "interactive_facebook_login": "login",
    "interactive_facebook_creator_login": "login",
    "interactive_youtube_login": "login",
    "interactive_youtube_creator_login": "login",
    # 抖音
    "fetch_videos": "fetcher",
    "fetch_douyin_search": "fetcher",
    "fetch_comments": "fetcher",
    "fetch_creator_comments": "fetcher",
    "fetch_danmaku": "fetcher",
    "fetch_creator_danmaku": "fetcher",
    "fetch_self_profile": "fetcher",
    "post_comment_browser": "fetcher",
    # 小红书
    "fetch_xhs_notes": "xhs_fetcher",
    "fetch_xhs_search": "xhs_fetcher",
    "fetch_xhs_note_detail": "xhs_fetcher",
    "fetch_xhs_comments": "xhs_fetcher",
    "fetch_xhs_self_profile": "xhs_fetcher",
    "fetch_xhs_creator_profile": "xhs_fetcher",
    "fetch_creator_published": "xhs_fetcher",
    "fetch_xhs_favorite_boards": "xhs_fetcher",
    "fetch_xhs_favorites": "xhs_fetcher",
    # 海外小红书
    "fetch_rednote_notes": "rednote_fetcher",
    "fetch_rednote_search": "rednote_fetcher",
    "fetch_rednote_note_detail": "rednote_fetcher",
    "fetch_rednote_comments": "rednote_fetcher",
    "fetch_rednote_self_profile": "rednote_fetcher",
    "fetch_rednote_creator_published": "rednote_fetcher",
    "fetch_rednote_favorite_boards": "rednote_fetcher",
    "fetch_rednote_favorites": "rednote_fetcher",
    # 快手
    "fetch_ks_search": "ks_fetcher",
    "fetch_ks_videos": "ks_fetcher",
    "fetch_ks_comments": "ks_fetcher",
    "fetch_ks_self_profile": "ks_fetcher",
    "fetch_ks_creator_profile": "ks_fetcher",
    "post_ks_comment": "ks_fetcher",
    # 视频号
    "fetch_channels_works": "channels_fetcher",
    "fetch_channels_comments": "channels_fetcher",
    "fetch_channels_self_profile": "channels_fetcher",
    "post_channels_comment": "channels_fetcher",
    # 哔哩哔哩
    "fetch_bili_videos": "bili_fetcher",
    "fetch_bili_search": "bili_fetcher",
    "fetch_bili_comments": "bili_fetcher",
    "fetch_bili_self_profile": "bili_fetcher",
    "post_bili_comment": "bili_fetcher",
    # Instagram
    "fetch_ig_posts": "ig_fetcher",
    "fetch_ig_search": "ig_fetcher",
    "fetch_ig_comments": "ig_fetcher",
    "fetch_ig_self_profile": "ig_fetcher",
    "post_ig_comment": "ig_fetcher",
    # Twitter / X
    "fetch_twitter_user_tweets": "twitter_fetcher",
    "fetch_twitter_search": "twitter_fetcher",
    "fetch_twitter_tweet_detail": "twitter_fetcher",
    "fetch_twitter_comments": "twitter_fetcher",
    "fetch_twitter_self_profile": "twitter_fetcher",
    "fetch_twitter_users": "twitter_fetcher",
    "fetch_twitter_follows": "twitter_fetcher",
    "fetch_twitter_dm_conversations": "twitter_fetcher",
    "fetch_twitter_dm_history": "twitter_fetcher",
    "post_twitter_comment": "twitter_actions",
    "do_twitter_like": "twitter_actions",
    "do_twitter_retweet": "twitter_actions",
    "do_twitter_follow": "twitter_actions",
    "send_twitter_dm": "twitter_actions",
    # Facebook
    "fetch_facebook_user_posts": "facebook_fetcher",
    "fetch_facebook_search": "facebook_fetcher",
    "fetch_facebook_entities_search": "facebook_fetcher",
    "fetch_facebook_post_detail": "facebook_fetcher",
    "fetch_facebook_comments": "facebook_fetcher",
    "fetch_facebook_self_profile": "facebook_fetcher",
    "fetch_facebook_pages": "facebook_fetcher",
    "fetch_facebook_groups": "facebook_fetcher",
    "fetch_facebook_follows": "facebook_fetcher",
    "fetch_facebook_dm_conversations": "facebook_fetcher",
    "fetch_facebook_dm_history": "facebook_fetcher",
    "post_facebook_comment": "facebook_actions",
    "do_facebook_like": "facebook_actions",
    "do_facebook_share": "facebook_actions",
    "do_facebook_follow": "facebook_actions",
    "do_facebook_group_membership": "facebook_actions",
    "send_facebook_dm": "facebook_actions",
    # YouTube
    "fetch_youtube_channel_videos": "youtube_fetcher",
    "fetch_youtube_search": "youtube_fetcher",
    "fetch_youtube_channels_search": "youtube_fetcher",
    "fetch_youtube_video_detail": "youtube_fetcher",
    "fetch_youtube_comments": "youtube_fetcher",
    "fetch_youtube_self_profile": "youtube_fetcher",
    "fetch_youtube_managed_channels": "youtube_fetcher",
    "fetch_youtube_subscriptions": "youtube_fetcher",
    "post_youtube_comment": "youtube_actions",
    "do_youtube_like_video": "youtube_actions",
    "do_youtube_like_comment": "youtube_actions",
    "do_youtube_subscribe": "youtube_actions",
    "do_youtube_watch_video": "youtube_actions",
    "do_youtube_warmup": "youtube_actions",
    "do_youtube_change_profile_name": "youtube_actions",
    # 账号中枢 / 抖音官方 CLI
    "fetch_account_works": "account_hub",
    "fetch_douyin_account_works_api": "account_hub",
    "fetch_follows": "account_hub",
    "fetch_dm_conversations": "account_hub",
    "fetch_dm_history": "account_hub",
    "do_follow": "account_hub",
    "send_dm": "account_hub",
    "send_dm_api": "account_hub",
    "douyin_secure_post_api": "douyin_secure_api",
    "douyin_secure_search_api": "douyin_secure_api",
}

__all__ = list(_EXPORTS)


def __getattr__(name: str) -> Any:
    """按需加载子模块并缓存结果，避免导入包时拉起重依赖。"""
    module_name = _EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f"{__name__}.{module_name}"), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *_EXPORTS})
