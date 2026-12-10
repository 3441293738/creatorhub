import hashlib
from datetime import datetime, timezone

import pytest

from app.platforms.youtube.extract import (
    extract_ytcfg,
    parse_youtube_aweme,
    parse_youtube_comment,
    parse_youtube_creator_work,
    parse_youtube_timestamp,
    parse_youtube_user,
)

pytestmark = pytest.mark.unit


def test_extract_ytcfg_merges_blocks():
    html = (
        'ytcfg.set({"INNERTUBE_API_KEY":"k1"});'
        'ytcfg.set({"VISITOR_DATA":"v1"});'
        "ytcfg.set(not-json);"
    )
    out = extract_ytcfg(html)
    assert out["INNERTUBE_API_KEY"] == "k1"
    assert out["VISITOR_DATA"] == "v1"
    assert extract_ytcfg("no cfg here") == {}

def test_parse_youtube_timestamp_variants():
    assert parse_youtube_timestamp(None) == 0
    assert parse_youtube_timestamp("") == 0
    assert parse_youtube_timestamp("   ") == 0
    assert parse_youtube_timestamp(1700000000) == 1700000000
    assert parse_youtube_timestamp(1700000000.0) == 1700000000
    assert parse_youtube_timestamp(1700000000000) == 1700000000
    assert parse_youtube_timestamp("1700000000") == 1700000000

    iso = int(datetime(2025, 11, 1, 12, tzinfo=timezone.utc).timestamp())
    assert parse_youtube_timestamp("2025-11-01T12:00:00Z") == iso
    assert parse_youtube_timestamp("2025-11-01") == int(
        datetime(2025, 11, 1, tzinfo=timezone.utc).timestamp()
    )

    english = int(datetime(2025, 11, 15, tzinfo=timezone.utc).timestamp())
    assert parse_youtube_timestamp("Premiered Nov 15, 2025") == english
    assert parse_youtube_timestamp("Nov 15, 2025") == english

    assert parse_youtube_timestamp("2 days ago") > 0
    assert parse_youtube_timestamp("3小时前") > 0
    assert parse_youtube_timestamp("not a time") == 0


def test_parse_youtube_aweme_maps_formats_and_fallbacks():
    assert parse_youtube_aweme(None) is None
    assert parse_youtube_aweme({"title": "x"}) is None

    raw = {
        "video_id": "abc12345678",
        "title": "T",
        "author_name": "A",
        "channel_handle": "@chan",
        "like_count": "7",
        "comment_count": 2,
        "duration": "1:02",
        "is_short": True,
        "direct_formats": [
            {"url": "https://x/low.mp4", "height": 360, "quality": "360p"},
            {"url": "https://x/hi.mp4", "height": 720, "quality": "720p"},
            {"url": "", "height": 1080},
        ],
    }
    aw = parse_youtube_aweme(raw, quality="highest")
    assert aw.aweme_id == "abc12345678"
    assert aw.medias[0].url == "https://x/hi.mp4"
    assert aw.quality_label == "720p"
    assert aw.author_unique_id == "@chan"
    assert aw.duration == 62

    low = parse_youtube_aweme(raw, quality="lowest")
    assert low.medias[0].url == "https://x/low.mp4"

    watch = parse_youtube_aweme(
        {"source_url": "https://www.youtube.com/watch?v=xyz12345678", "is_short": True}
    )
    assert watch.aweme_id == "xyz12345678"
    assert watch.quality_label == "shorts"
    assert watch.medias[0].url.startswith("https://")
    assert watch.cover.endswith("xyz12345678/hqdefault.jpg")

    bare = parse_youtube_aweme({"video_id": "onlyid12345"})
    assert bare.medias[0].url.endswith("onlyid12345")


def test_parse_youtube_creator_work_and_comment():
    assert parse_youtube_creator_work(None) is None
    work = parse_youtube_creator_work({"video_id": "v1", "title": "t"})
    assert work["item_id"] == "v1"
    assert work["media_type"] == "video"
    assert work["status"] == "公开"

    assert parse_youtube_comment(None) is None
    assert parse_youtube_comment({}) is None

    comment = parse_youtube_comment(
        {"text": "hello", "user_nickname": "u"}, reply_to="p"
    )
    assert comment["comment_id"] == hashlib.md5(b"u:hello").hexdigest()[:16]
    assert comment["reply_to"] == "p"
    assert comment["user_nickname"] == "u"

    child = parse_youtube_comment({"comment_id": "abc.def", "text": "a&amp;b"})
    assert child["reply_to"] == "abc"
    assert child["text"] == "a&b"
    assert child["user_nickname"] == "abc.def"


def test_youtube_text_and_thumbnail_helpers():
    from app.platforms.youtube.extract import _pick_thumbnail, _text_of

    assert _text_of(None) == ""
    assert _text_of(" hi ") == "hi"
    assert _text_of({"simpleText": "a "}) == "a"
    assert _text_of({"content": "b"}) == "b"
    assert _text_of({"text": "c"}) == "c"
    assert _text_of({"runs": [{"text": "a"}, {"text": "b"}, "x"]}) == "ab"
    assert _text_of(123) == ""

    assert _pick_thumbnail("//i.ytimg.com/x.jpg") == "https://i.ytimg.com/x.jpg"
    assert _pick_thumbnail("plain.jpg") == "plain.jpg"
    assert _pick_thumbnail(None) == ""
    assert _pick_thumbnail(
        {
            "thumbnails": [
                {"url": "//a.jpg", "width": 100},
                {"url": "", "width": 500},
                "bad",
                {"url": "//b.jpg", "width": 200},
            ]
        }
    ) == "https://b.jpg"
    assert _pick_thumbnail({"url": "//c.jpg"}) == "https://c.jpg"
    assert _pick_thumbnail({"src": "d.jpg"}) == "d.jpg"


def test_youtube_balanced_json_and_js_var():
    from app.platforms.youtube.extract import (
        _extract_balanced_json,
        _extract_js_var_json,
    )

    assert _extract_balanced_json("no", 0) is None
    assert _extract_balanced_json('{"a":1}', 0) == {"a": 1}
    assert _extract_balanced_json("[1,2]", 0) == [1, 2]
    assert _extract_balanced_json('{"a":"x\\\\y"}', 0) == {"a": "x\\y"}
    assert _extract_balanced_json('{"a":}', 0) is None
    assert _extract_balanced_json('{"unterminated', 0) is None

    assert _extract_js_var_json("", ("var x =",)) is None
    assert _extract_js_var_json(
        'var ytInitialData = {"x":1};', ("var ytInitialData =",)
    ) == {"x": 1}
    assert _extract_js_var_json(
        "var ytInitialData = '{\"x\":2}';", ("var ytInitialData =",)
    ) == {"x": 2}
    assert _extract_js_var_json(
        'var ytInitialData = "not-json";', ("var ytInitialData =",)
    ) is None


def test_clean_youtube_handle_canonical_paths():
    from app.platforms.youtube.resolve import clean_youtube_handle

    assert clean_youtube_handle("/@name") == "@name"
    assert (
        clean_youtube_handle("/channel/UC1234567890abcdefghijkl")
        == "UC1234567890abcdefghijkl"
    )
    assert clean_youtube_handle("/c/SomeName") == "c/SomeName"
    assert clean_youtube_handle("/user/SomeUser") == "user/SomeUser"
    assert clean_youtube_handle("https://www.youtube.com/@name") == "@name"


def test_parse_youtube_user_normalizes_handle():
    assert parse_youtube_user(None) == {}

    user = parse_youtube_user(
        {
            "channel_id": "UC123",
            "handle": "creator",
            "name": "C",
            "subscribers": "5",
            "video_count": "9",
        }
    )
    assert user["uid"] == "UC123"
    assert user["unique_id"] == "@creator"
    assert user["follower_count"] == 5
    assert user["aweme_count"] == 9

    uc = parse_youtube_user({"uid": "UC9", "channel_handle": "UC9"})
    assert uc["unique_id"] == "UC9"
    assert uc["nickname"] == "UC9"


def test_extract_search_channels_returns_channel_entries():
    from app.platforms.youtube.extract import extract_search_channels

    payload = {
        "contents": {
            "sectionListRenderer": {
                "contents": [
                    {
                        "itemSectionRenderer": {
                            "contents": [
                                {
                                    "channelRenderer": {
                                        "channelId": "UCsearchchannel00001",
                                        "title": {"simpleText": "Search Chan"},
                                        "navigationEndpoint": {
                                            "browseEndpoint": {
                                                "canonicalBaseUrl": "/@searchchan"
                                            }
                                        },
                                        "subscriberCountText": {
                                            "simpleText": "1.2K subscribers"
                                        },
                                        "videoCountText": {"simpleText": "34 videos"},
                                        "thumbnail": {
                                            "thumbnails": [
                                                {"url": "//search.jpg", "width": 88}
                                            ]
                                        },
                                        "descriptionSnippet": {
                                            "runs": [{"text": "chan "}, {"text": "bio"}]
                                        },
                                    }
                                },
                                {
                                    "gridChannelRenderer": {
                                        "channelId": "UCgridchannel0000001",
                                        "title": {"runs": [{"text": "Grid Chan"}]},
                                        "subscriberCountText": {
                                            "simpleText": "@gridchan · 2.5K subscribers"
                                        },
                                        "videoCountText": {
                                            "simpleText": "3.5K subscribers"
                                        },
                                    }
                                },
                                {
                                    "channelRenderer": {
                                        "channelId": "",
                                        "title": {"simpleText": "No Key"},
                                    }
                                },
                            ]
                        }
                    },
                    {
                        "continuationItemRenderer": {
                            "continuationEndpoint": {
                                "continuationCommand": {"token": "SEARCH_TOK"}
                            }
                        }
                    },
                ]
            }
        }
    }

    items, token = extract_search_channels(payload)
    assert token == "SEARCH_TOK"
    by_id = {it["uid"]: it for it in items}
    assert set(by_id) == {"UCsearchchannel00001", "UCgridchannel0000001"}

    first = by_id["UCsearchchannel00001"]
    assert first["sec_uid"] == "@searchchan"
    assert first["unique_id"] == "@searchchan"
    assert first["douyin_id"] == "@searchchan"
    assert first["nickname"] == "Search Chan"
    assert first["avatar"] == "https://search.jpg"
    assert first["signature"] == "chan bio"
    assert first["follower_count"] == 1200
    assert first["aweme_count"] == 34
    assert first["url"] == "https://www.youtube.com/@searchchan"

    grid = by_id["UCgridchannel0000001"]
    assert grid["unique_id"] == "@gridchan"
    assert grid["nickname"] == "Grid Chan"
    assert grid["avatar"] == ""
    assert grid["signature"] == ""
    assert grid["follower_count"] == 3500
    assert grid["aweme_count"] == 0
    assert grid["url"] == "https://www.youtube.com/@gridchan"

    assert extract_search_channels(None) == ([], "")
    assert extract_search_channels("bad") == ([], "")


def test_extract_managed_channels_from_account_items():
    from app.platforms.youtube.extract import extract_managed_channels

    payload = {
        "contents": [
            {
                "accountItemSectionRenderer": {
                    "contents": [
                        {
                            "accountItemRenderer": {
                                "accountName": {"simpleText": "Chan A"},
                                "channelHandle": {"simpleText": "@chana"},
                                "accountByline": [
                                    {"simpleText": "1.2K subscribers"},
                                    {"simpleText": ""},
                                ],
                                "serviceEndpoint": {
                                    "selectActiveIdentityEndpoint": {
                                        "supportedTokens": [
                                            {
                                                "accountSigninToken": {
                                                    "signinUrl": "https://accounts.google.com/signin"
                                                }
                                            },
                                            {"pageIdToken": {"pageId": "UCpage000000000000001"}},
                                            "bad",
                                        ]
                                    }
                                },
                                "accountPhoto": {
                                    "thumbnails": [{"url": "//chana.jpg", "width": 88}]
                                },
                                "isSelected": True,
                            }
                        },
                        {
                            "accountItem": {
                                "accountName": {"simpleText": "Chan B"},
                                "navigationEndpoint": {
                                    "selectActiveIdentityEndpoint": {
                                        "supportedTokens": [
                                            {"pageIdToken": {"pageId": "UCpage000000000000002"}}
                                        ]
                                    }
                                },
                            }
                        },
                        {"accountItemRenderer": {"accountName": {"simpleText": "Chan B"}}},
                    ]
                }
            }
        ]
    }

    channels = extract_managed_channels(payload)
    assert len(channels) == 2
    by_name = {c["name"]: c for c in channels}
    assert set(by_name) == {"Chan A", "Chan B"}

    a = by_name["Chan A"]
    assert a["handle"] == "@chana"
    assert a["channel_id"] == "UCpage000000000000001"
    assert a["link"] == "https://www.youtube.com/@chana"
    assert a["subscribers_text"] == "1.2K subscribers"
    assert a["subscribers_count"] == 1200
    assert a["avatar"] == "https://chana.jpg"
    assert a["is_selected"] is True

    b = by_name["Chan B"]
    assert b["handle"] == ""
    assert b["channel_id"] == "UCpage000000000000002"
    assert b["link"] == "https://www.youtube.com/channel/UCpage000000000000002"
    assert b["subscribers_text"] == ""
    assert b["subscribers_count"] == 0
    assert b["avatar"] == ""
    assert b["is_selected"] is False

    assert extract_managed_channels(None) == []


def test_extract_account_menu_self_variants():
    from app.platforms.youtube.extract import extract_account_menu_self

    payload = {
        "actions": [
            {
                "openPopupAction": {
                    "popup": {
                        "multiPageMenuRenderer": {
                            "sections": [
                                {
                                    "accountItemSectionRenderer": {
                                        "contents": [
                                            {
                                                "activeAccountHeaderRenderer": {
                                                    "accountName": {"simpleText": "Self Name"},
                                                    "channelHandle": {"simpleText": "@selfhandle"},
                                                    "email": {"simpleText": "me@example.com"},
                                                    "accountPhoto": {
                                                        "thumbnails": [
                                                            {"url": "//self.jpg", "width": 88}
                                                        ]
                                                    },
                                                    "manageAccountTitle": {
                                                        "navigationEndpoint": {
                                                            "browseEndpoint": {
                                                                "browseId": "UCself0000000000000001"
                                                            }
                                                        }
                                                    },
                                                }
                                            }
                                        ]
                                    }
                                }
                            ]
                        }
                    }
                }
            }
        ]
    }

    me = extract_account_menu_self(payload)
    assert me["uid"] == "UCself0000000000000001"
    assert me["sec_uid"] == "@selfhandle"
    assert me["unique_id"] == "@selfhandle"
    assert me["douyin_id"] == "@selfhandle"
    assert me["nickname"] == "Self Name"
    assert me["avatar"] == "https://self.jpg"
    assert me["email"] == "me@example.com"
    assert me["follower_count"] == 0
    assert me["aweme_count"] == 0

    compact_only = {
        "menu": {
            "compactLinkRenderer": {
                "navigationEndpoint": {
                    "browseEndpoint": {
                        "browseId": "UCcompact00000000001",
                        "canonicalBaseUrl": "/@compactname",
                    }
                }
            }
        }
    }
    compact = extract_account_menu_self(compact_only)
    assert compact["uid"] == "UCcompact00000000001"
    assert compact["unique_id"] == "@compactname"
    assert compact["sec_uid"] == "@compactname"
    assert compact["nickname"] == "compactname"
    assert compact["email"] == ""

    email_handle = {
        "header": {
            "activeAccountHeaderRenderer": {
                "accountName": {"simpleText": "N"},
                "channelHandle": {"simpleText": "me@example.com"},
            }
        }
    }
    e = extract_account_menu_self(email_handle)
    assert e["unique_id"] == ""
    assert e["sec_uid"] == ""
    assert e["nickname"] == "N"
    assert e["email"] == ""

    assert extract_account_menu_self(None) == {}
    assert extract_account_menu_self({}) == {}


def test_normalize_video_renderer_shorts_and_lockup():
    from app.platforms.youtube.extract import _normalize_video_renderer

    short = _normalize_video_renderer(
        {
            "entityId": "shorts-entity",
            "onTap": {"innertubeCommand": {"reelWatchEndpoint": {"videoId": "shortvid001"}}},
            "overlayMetadata": {
                "primaryText": {"content": "Short Title"},
                "secondaryText": {"content": "5K views"},
            },
            "thumbnail": {"sources": [{"url": "//short.jpg", "width": 200}]},
        }
    )
    assert short["video_id"] == "shortvid001"
    assert short["title"] == "Short Title"
    assert short["desc"] == "Short Title"
    assert short["cover"] == "https://short.jpg"
    assert short["play_count"] == 5000
    assert short["duration"] == 0
    assert short["is_short"] is True
    assert short["source_url"] == "https://www.youtube.com/shorts/shortvid001"
    assert short["author_name"] == ""
    assert short["channel_id"] == ""

    # shorts 卡片通过 webCommandMetadata.url 兜底取视频 ID
    fallback = _normalize_video_renderer(
        {
            "onTap": {
                "innertubeCommand": {
                    "commandMetadata": {
                        "webCommandMetadata": {
                            "url": "https://www.youtube.com/shorts/fallbackv01"
                        }
                    }
                }
            },
            "overlayMetadata": {"primaryText": {"content": "F"}},
        }
    )
    assert fallback["video_id"] == "fallbackv01"
    assert fallback["cover"].endswith("fallbackv01/hqdefault.jpg")
    assert fallback["is_short"] is True

    # 无任何可用视频 ID → None
    assert _normalize_video_renderer({"onTap": {}, "entityId": "e"}) is None

    # 非视频类型 lockup / 过短 ID → None
    assert (
        _normalize_video_renderer(
            {
                "contentId": "lockupvid001",
                "contentType": "LOCKUP_CONTENT_TYPE_PLAYLIST",
                "contentImage": {},
            }
        )
        is None
    )
    assert (
        _normalize_video_renderer(
            {"contentId": "abc", "contentType": "", "contentImage": {}}
        )
        is None
    )

    lockup = _normalize_video_renderer(
        {
            "contentId": "lockupvid001",
            "contentType": "LOCKUP_CONTENT_TYPE_VIDEO",
            "contentImage": {
                "thumbnailViewModel": {
                    "image": {"sources": [{"url": "//thumb1.jpg", "width": 320}]},
                    "overlays": [
                        "bad",
                        {
                            "thumbnailBottomOverlayViewModel": {
                                "badges": [
                                    "bad-badge",
                                    {"thumbnailBadgeViewModel": {"text": "LIVE"}},
                                    {"thumbnailBadgeViewModel": {"text": "3:45"}},
                                ]
                            }
                        },
                    ],
                }
            },
            "metadata": {
                "lockupMetadataViewModel": {
                    "title": {"content": "Lockup Title"},
                    "image": {
                        "decoratedAvatarViewModel": {
                            "avatar": {
                                "avatarViewModel": {
                                    "image": {"sources": [{"url": "//av.jpg", "width": 48}]}
                                }
                            },
                            "rendererContext": {
                                "commandContext": {
                                    "onTap": {
                                        "innertubeCommand": {
                                            "browseEndpoint": {
                                                "browseId": "UClockup000000000000001",
                                                "canonicalBaseUrl": "/@lockchan",
                                            }
                                        }
                                    }
                                }
                            },
                        }
                    },
                    "metadata": {
                        "contentMetadataViewModel": {
                            "metadataRows": [
                                {
                                    "metadataParts": [
                                        {"text": {"content": "Some Author"}},
                                        {
                                            "text": {"content": "1.2K views"},
                                            "leadingIcon": {"name": "PLAY_ARROW_OUTLINED"},
                                        },
                                    ]
                                },
                                {
                                    "metadataParts": [
                                        {
                                            "text": {"content": "2 days ago"},
                                            "accessibilityLabel": "2 days ago",
                                        }
                                    ]
                                },
                            ]
                        }
                    },
                }
            },
            "rendererContext": {
                "commandContext": {
                    "onTap": {
                        "innertubeCommand": {
                            "watchEndpoint": {"videoId": "lockupvid001"},
                            "commandMetadata": {
                                "webCommandMetadata": {"url": "/watch?v=lockupvid001"}
                            },
                        }
                    }
                }
            },
        }
    )
    assert lockup["video_id"] == "lockupvid001"
    assert lockup["title"] == "Lockup Title"
    assert lockup["desc"] == "Lockup Title"
    assert lockup["cover"] == "https://thumb1.jpg"
    assert lockup["duration"] == 225
    assert lockup["play_count"] == 1200
    assert lockup["create_time"] > 0
    assert lockup["published_text"] == "2 days ago"
    assert lockup["author_name"] == "Some Author"
    assert lockup["channel_id"] == "UClockup000000000000001"
    assert lockup["channel_handle"] == "@lockchan"
    assert lockup["avatar"] == "https://av.jpg"
    assert lockup["is_short"] is False
    assert lockup["source_url"] == "https://www.youtube.com/watch?v=lockupvid001"

    shorts_lockup = _normalize_video_renderer(
        {
            "contentId": "shortlock01",
            "contentType": "LOCKUP_CONTENT_TYPE_SHORTS",
            "contentImage": {
                "thumbnailViewModel": {
                    "image": {"sources": [{"url": "//sl.jpg", "width": 320}]}
                }
            },
            "metadata": {"lockupMetadataViewModel": {"title": {"content": "S"}}},
            "rendererContext": {
                "commandContext": {
                    "onTap": {
                        "innertubeCommand": {
                            "reelWatchEndpoint": {"videoId": "shortlock01"},
                            "commandMetadata": {
                                "webCommandMetadata": {"url": "/shorts/shortlock01"}
                            },
                        }
                    }
                }
            },
        }
    )
    assert shorts_lockup["video_id"] == "shortlock01"
    assert shorts_lockup["title"] == "S"
    assert shorts_lockup["cover"] == "https://sl.jpg"
    assert shorts_lockup["duration"] == 0
    assert shorts_lockup["play_count"] == 0
    assert shorts_lockup["create_time"] == 0
    assert shorts_lockup["is_short"] is True
    assert shorts_lockup["source_url"] == "https://www.youtube.com/shorts/shortlock01"

    # contentId 缺失时通过 watchEndpoint 取视频 ID，封面走默认兜底
    from_watch = _normalize_video_renderer(
        {
            "contentType": "LOCKUP_CONTENT_TYPE_VIDEO",
            "contentImage": {},
            "rendererContext": {
                "commandContext": {
                    "onTap": {
                        "innertubeCommand": {
                            "watchEndpoint": {"videoId": "lockupvid002"}
                        }
                    }
                }
            },
            "metadata": {"lockupMetadataViewModel": {"title": {"content": "W"}}},
        }
    )
    assert from_watch["video_id"] == "lockupvid002"
    assert from_watch["cover"].endswith("lockupvid002/hqdefault.jpg")
    assert from_watch["author_name"] == ""
    assert from_watch["is_short"] is False


def test_normalize_video_renderer_legacy_variants():
    from app.platforms.youtube.extract import _normalize_video_renderer

    legacy = _normalize_video_renderer(
        {
            "videoId": "legacyvid001",
            "title": {"runs": [{"text": "Legacy "}, {"text": "Title"}]},
            "detailedMetadataSnippets": [
                {"snippetText": {"simpleText": "snippet text"}}
            ],
            "thumbnail": {"thumbnails": [{"url": "//legacy.jpg", "width": 480}]},
            "lengthText": {"simpleText": "1:02"},
            "viewCountText": {"simpleText": "12K views"},
            "publishedTimeText": {"simpleText": "3 days ago"},
            "ownerText": {
                "runs": [
                    {
                        "text": "Legacy Author",
                        "navigationEndpoint": {
                            "browseEndpoint": {
                                "browseId": "UClegacy00000000000001",
                                "canonicalBaseUrl": "/@legacyauthor",
                            }
                        },
                    }
                ]
            },
            "channelThumbnailSupportedRenderers": {
                "channelThumbnailWithLinkRenderer": {
                    "thumbnail": {"thumbnails": [{"url": "//legacyav.jpg", "width": 48}]}
                }
            },
            "navigationEndpoint": {
                "commandMetadata": {
                    "webCommandMetadata": {"url": "/watch?v=legacyvid001"}
                }
            },
            "like_count": "1.5K",
            "comment_count": "7",
        }
    )
    assert legacy["video_id"] == "legacyvid001"
    assert legacy["title"] == "Legacy Title"
    assert legacy["desc"] == "Legacy Title\nsnippet text"
    assert legacy["cover"] == "https://legacy.jpg"
    assert legacy["duration"] == 62
    assert legacy["play_count"] == 12000
    assert legacy["published_text"] == "3 days ago"
    assert legacy["create_time"] > 0
    assert legacy["author_name"] == "Legacy Author"
    assert legacy["channel_id"] == "UClegacy00000000000001"
    assert legacy["channel_handle"] == "@legacyauthor"
    assert legacy["avatar"] == "https://legacyav.jpg"
    assert legacy["like_count"] == 1500
    assert legacy["comment_count"] == 7
    assert legacy["is_short"] is False
    assert legacy["source_url"] == "https://www.youtube.com/watch?v=legacyvid001"

    # navigationEndpoint.watchEndpoint 兜底视频 ID；无标题时 descriptionSnippet 作为描述
    nav = _normalize_video_renderer(
        {
            "navigationEndpoint": {"watchEndpoint": {"videoId": "navvid00001"}},
            "title": {"simpleText": "Nav"},
            "descriptionSnippet": {"runs": [{"text": "d"}]},
            "view_count": 5,
            "channelThumbnail": {"thumbnails": [{"url": "//navav.jpg", "width": 24}]},
            "author_name": "X",
        }
    )
    assert nav["video_id"] == "navvid00001"
    assert nav["title"] == "Nav"
    assert nav["desc"] == "Nav\nd"
    assert nav["play_count"] == 5
    assert nav["author_name"] == "X"
    assert nav["channel_id"] == ""
    assert nav["avatar"] == "https://navav.jpg"
    assert nav["source_url"] == "https://www.youtube.com/watch?v=navvid00001"

    only_desc = _normalize_video_renderer(
        {"videoId": "nodesc00001", "descriptionSnippet": {"simpleText": "only desc"}}
    )
    assert only_desc["title"] == ""
    assert only_desc["desc"] == "only desc"

    # 默认值注入 + reelWatchEndpoint 判定为 Shorts
    defaults = _normalize_video_renderer(
        {"videoId": "defaultvid01", "title": {"simpleText": "D"}},
        default_author="DA",
        default_channel_id="UCDEF",
        default_handle="@def",
        default_avatar="https://def.jpg",
    )
    assert defaults["author_name"] == "DA"
    assert defaults["channel_id"] == "UCDEF"
    assert defaults["channel_handle"] == "@def"
    assert defaults["avatar"] == "https://def.jpg"

    reel = _normalize_video_renderer(
        {
            "videoId": "reelvid00001",
            "title": {"simpleText": "R"},
            "navigationEndpoint": {"reelWatchEndpoint": {"videoId": "reelvid00001"}},
            "source_url": "https://www.youtube.com/shorts/reelvid00001",
        }
    )
    assert reel["is_short"] is True
    assert reel["source_url"] == "https://www.youtube.com/shorts/reelvid00001"

    assert _normalize_video_renderer({"title": {"simpleText": "x"}}) is None
    assert _normalize_video_renderer({"videoId": "short"}) is None
    assert _normalize_video_renderer({}) is None


def test_extract_comments_modern_and_legacy():
    from app.platforms.youtube.extract import extract_comments

    payload = {
        "frameworkUpdates": {
            "entityBatchUpdate": {
                "mutations": [
                    {
                        "payload": {
                            "commentEntityPayload": {
                                "properties": {
                                    "commentId": "c1",
                                    "content": {"content": "hello <b>&amp;</b>"},
                                    "publishedTime": "2 days ago",
                                },
                                "author": {
                                    "displayName": "Alice",
                                    "channelId": "UCalice",
                                },
                                "toolbar": {"likeCountNotliked": "12"},
                            }
                        }
                    },
                    {
                        "payload": {
                            "commentEntityPayload": {
                                "properties": {
                                    "commentId": "c1",
                                    "content": {"content": "dup"},
                                },
                                "author": {"displayName": "Alice"},
                                "toolbar": {},
                            }
                        }
                    },
                    {
                        "payload": {
                            "commentEntityPayload": {
                                "properties": {"commentId": "", "content": "no id"}
                            }
                        }
                    },
                    "bad",
                    {
                        "payload": {
                            "commentEntityPayload": {
                                "properties": {
                                    "commentId": "c2.r1",
                                    "content": {"content": "reply"},
                                    "publishedTime": "1700000000",
                                },
                                "author": {
                                    "displayName": "",
                                    "channelId": "UCbob",
                                },
                                "toolbar": {"likeCountLiked": "3"},
                            }
                        }
                    },
                ]
            }
        },
        "contents": [
            {
                "commentRenderer": {
                    "commentId": "t1",
                    "contentText": {"runs": [{"text": "legacy &amp; text"}]},
                    "authorText": {"simpleText": "Bob"},
                    "authorEndpoint": {"browseEndpoint": {"browseId": "UCbob"}},
                    "voteCount": {"simpleText": "5"},
                    "publishedTimeText": {"simpleText": "1 day ago"},
                }
            },
            {"commentRenderer": {"commentId": "t1", "contentText": {"simpleText": "dup"}}},
            {
                "commentRenderer": {
                    "commentId": "t2",
                    "contentText": {"simpleText": "no vote"},
                    "likeCount": 4,
                }
            },
        ],
        "continuationContents": {
            "commentSectionRenderer": {
                "continuations": [
                    {"nextContinuationData": {"continuation": "CMT_TOK"}}
                ]
            }
        },
    }

    comments, token = extract_comments(payload, video_id="cmtvid00001")
    assert token == "CMT_TOK"
    by_id = {c["comment_id"]: c for c in comments}
    assert set(by_id) == {"c1", "c2.r1", "t1", "t2"}

    c1 = by_id["c1"]
    assert c1["text"] == "hello <b>&</b>"
    assert c1["user_nickname"] == "Alice"
    assert c1["user_sec_uid"] == "UCalice"
    assert c1["like_count"] == 12
    assert c1["create_time"] > 0
    assert c1["reply_to"] == ""
    assert c1["comment_url"] == "https://www.youtube.com/watch?v=cmtvid00001&lc=c1"

    reply = by_id["c2.r1"]
    assert reply["user_nickname"] == "UCbob"
    assert reply["like_count"] == 3
    assert reply["create_time"] == 1700000000
    assert reply["reply_to"] == "c2"
    assert reply["comment_url"].endswith("&lc=c2.r1")

    legacy = by_id["t1"]
    assert legacy["text"] == "legacy & text"
    assert legacy["user_nickname"] == "Bob"
    assert legacy["user_sec_uid"] == "UCbob"
    assert legacy["like_count"] == 5
    assert legacy["create_time"] > 0
    assert legacy["comment_url"].endswith("&lc=t1")

    fallback = by_id["t2"]
    assert fallback["user_nickname"] == "t2"
    assert fallback["like_count"] == 4
    assert fallback["reply_to"] == ""

    no_video, _ = extract_comments(
        {
            "contents": [
                {"commentRenderer": {"commentId": "z", "contentText": {"simpleText": "t"}}}
            ]
        }
    )
    assert no_video[0]["comment_url"] == ""
    assert extract_comments(None) == ([], "")


def test_extract_video_detail_merges_metadata_and_tokens():
    from app.platforms.youtube.extract import extract_video_detail

    initial_data = {
        "engagementPanels": [
            {
                "engagementPanelSectionListRenderer": {
                    "targetId": "comments-section",
                    "content": {
                        "sectionListRenderer": {
                            "contents": [
                                {
                                    "continuationItemRenderer": {
                                        "continuationEndpoint": {
                                            "continuationCommand": {"token": "PREFERRED"}
                                        }
                                    }
                                }
                            ]
                        }
                    },
                }
            }
        ],
        "contents": {
            "contents": [
                {
                    "videoPrimaryInfoRenderer": {
                        "videoActions": {
                            "menuRenderer": {
                                "topLevelButtons": [
                                    {
                                        "segmentedLikeDislikeButtonRenderer": {
                                            "likeButton": {
                                                "toggleButtonRenderer": {
                                                    "defaultText": {"simpleText": "1.1K"},
                                                    "accessibilityData": {
                                                        "accessibilityData": {
                                                            "label": "1.1K likes"
                                                        }
                                                    },
                                                }
                                            }
                                        }
                                    },
                                    {
                                        "likeButtonViewModel": {
                                            "toggleButtonViewModel": {
                                                "toggleButtonViewModel": {
                                                    "defaultButtonViewModel": {
                                                        "buttonViewModel": {"title": "1.2K"}
                                                    }
                                                }
                                            }
                                        }
                                    },
                                ]
                            }
                        }
                    }
                },
                {
                    "videoSecondaryInfoRenderer": {
                        "owner": {
                            "videoOwnerRenderer": {
                                "thumbnail": {
                                    "thumbnails": [
                                        {"url": "//owner.jpg", "width": 48}
                                    ]
                                },
                                "navigationEndpoint": {
                                    "browseEndpoint": {
                                        "canonicalBaseUrl": "/@ownerhandle"
                                    }
                                },
                            }
                        }
                    }
                },
                {
                    "commentsEntryPointHeaderRenderer": {
                        "commentCount": {"simpleText": "42"}
                    }
                },
                {
                    "engagementPanelSectionListRenderer": {
                        "panelIdentifier": "engagement-panel-comments-section",
                        "header": {
                            "engagementPanelTitleHeaderRenderer": {
                                "contextualInfo": {"simpleText": "5.6K"}
                            }
                        },
                    }
                },
                {
                    "sectionListRenderer": {
                        "contents": [
                            {
                                "itemSectionRenderer": {
                                    "sectionIdentifier": "comment-item-section",
                                    "contents": [
                                        {
                                            "continuationItemRenderer": {
                                                "continuationEndpoint": {
                                                    "continuationCommand": {
                                                        "token": "CMT_TOK"
                                                    }
                                                }
                                            }
                                        }
                                    ],
                                }
                            }
                        ]
                    }
                },
            ]
        },
    }
    player_response = {
        "videoDetails": {
            "videoId": "detailvid02",
            "title": "Detail Two",
            "shortDescription": "Desc Two",
            "author": "Author Two",
            "channelId": "UCdetail0000000000002",
            "lengthSeconds": "125",
            "viewCount": "1234",
            "keywords": "not-a-list",
        },
        "microformat": {
            "playerMicroformatRenderer": {
                "publishDate": "2025-11-01",
                "thumbnail": {"thumbnails": [{"url": "//mf.jpg", "width": 480}]},
            }
        },
        "streamingData": {
            "formats": [
                {
                    "url": "https://cdn/f.mp4",
                    "qualityLabel": "720p",
                    "mimeType": "video/mp4",
                    "height": 720,
                },
                "bad",
                {"url": "blob:foo"},
                {"url": "https://cdn/g.mp4", "quality": "medium"},
            ]
        },
    }

    video, comments_token = extract_video_detail(initial_data, player_response)
    assert video is not None
    assert video["video_id"] == "detailvid02"
    assert video["title"] == "Detail Two"
    assert video["desc"] == "Detail Two\n\nDesc Two"
    assert video["author_name"] == "Author Two"
    assert video["channel_id"] == "UCdetail0000000000002"
    assert video["channel_handle"] == "@ownerhandle"
    assert video["avatar"] == "https://owner.jpg"
    assert video["duration"] == 125
    assert video["play_count"] == 1234
    assert video["like_count"] == 1200
    assert video["comment_count"] == 5600
    assert video["cover"] == "https://mf.jpg"
    assert video["create_time"] == int(
        datetime(2025, 11, 1, tzinfo=timezone.utc).timestamp()
    )
    assert video["keywords"] == []
    assert video["is_short"] is False
    assert video["source_url"] == "https://www.youtube.com/watch?v=detailvid02"
    assert video["direct_formats"] == [
        {
            "url": "https://cdn/f.mp4",
            "quality": "720p",
            "mime": "video/mp4",
            "height": 720,
        },
        {
            "url": "https://cdn/g.mp4",
            "quality": "medium",
            "mime": "",
            "height": 0,
        },
    ]
    assert comments_token == "PREFERRED"

    assert extract_video_detail({}, {}) == (None, "")

    from_source, token = extract_video_detail(
        {},
        None,
        source_url="https://www.youtube.com/shorts/shortdet001",
    )
    assert token == ""
    assert from_source["video_id"] == "shortdet001"
    assert from_source["title"] == ""
    assert from_source["desc"] == "shortdet001"
    assert from_source["cover"].endswith("shortdet001/maxresdefault.jpg")
    assert from_source["is_short"] is True
    assert from_source["source_url"] == "https://www.youtube.com/shorts/shortdet001"
    assert from_source["direct_formats"] == []
    assert from_source["comment_count"] == 0
    assert from_source["create_time"] == 0


def test_extract_channel_profile_variants():
    from app.platforms.youtube.extract import extract_channel_profile

    modern = extract_channel_profile(
        {
            "metadata": {
                "channelMetadataRenderer": {
                    "externalId": "UCmodern0000000000001",
                    "title": "Modern Channel",
                    "description": "Bio",
                    "avatar": {"thumbnails": [{"url": "//modav.jpg", "width": 176}]},
                    "vanityChannelUrl": "https://www.youtube.com/@modernchan",
                }
            },
            "header": {
                "pageHeaderRenderer": {
                    "pageTitle": "Modern Channel",
                    "content": {
                        "pageHeaderViewModel": {
                            "title": {
                                "dynamicTextViewModel": {
                                    "text": {"content": "Modern Channel"}
                                }
                            },
                            "image": {
                                "decoratedAvatarViewModel": {
                                    "avatar": {
                                        "avatarViewModel": {
                                            "image": {
                                                "sources": [
                                                    {"url": "//vmav.jpg", "width": 88}
                                                ]
                                            }
                                        }
                                    }
                                }
                            },
                            "metadata": {
                                "contentMetadataViewModel": {
                                    "metadataRows": [
                                        {
                                            "metadataParts": [
                                                {"text": {"content": "@modernchan"}},
                                                {"text": {"content": "12K subscribers"}},
                                                {"text": {"content": "345 videos"}},
                                            ]
                                        }
                                    ]
                                }
                            },
                            "description": {
                                "descriptionPreviewViewModel": {
                                    "description": {"content": "Bio from header"}
                                }
                            },
                        }
                    },
                }
            },
        }
    )
    assert modern["uid"] == "UCmodern0000000000001"
    assert modern["sec_uid"] == "@modernchan"
    assert modern["unique_id"] == "@modernchan"
    assert modern["nickname"] == "Modern Channel"
    assert modern["avatar"] == "https://modav.jpg"
    assert modern["signature"] == "Bio"
    assert modern["follower_count"] == 12000
    assert modern["aweme_count"] == 345
    assert modern["following_count"] == 0

    header_only = extract_channel_profile(
        {
            "header": {
                "pageHeaderRenderer": {
                    "content": {
                        "pageHeaderViewModel": {
                            "title": {
                                "dynamicTextViewModel": {
                                    "text": {"simpleText": "Header Only"}
                                }
                            },
                            "image": {
                                "decoratedAvatarViewModel": {
                                    "avatar": {
                                        "avatarViewModel": {
                                            "image": {
                                                "sources": [
                                                    {"url": "//hav.jpg", "width": 88}
                                                ]
                                            }
                                        }
                                    }
                                }
                            },
                            "metadata": {
                                "contentMetadataViewModel": {
                                    "metadataRows": [
                                        "bad",
                                        {
                                            "metadataParts": [
                                                {"text": {"content": "@hhandle"}},
                                                {"text": {"content": "1.2K subscribers"}},
                                                {"text": {"content": "7 videos"}},
                                            ]
                                        },
                                    ]
                                }
                            },
                            "description": {
                                "descriptionPreviewViewModel": {
                                    "description": {
                                        "runs": [{"text": "Header bio"}]
                                    }
                                }
                            },
                        }
                    }
                }
            }
        }
    )
    assert header_only["uid"] == ""
    assert header_only["unique_id"] == "@hhandle"
    assert header_only["sec_uid"] == "@hhandle"
    assert header_only["nickname"] == "Header Only"
    assert header_only["avatar"] == "https://hav.jpg"
    assert header_only["signature"] == "Header bio"
    assert header_only["follower_count"] == 1200
    assert header_only["aweme_count"] == 7

    legacy = extract_channel_profile(
        {
            "header": {
                "c4TabbedHeaderRenderer": {
                    "channelId": "UClegacy0000000000001",
                    "title": "Legacy Chan",
                    "channelHandleText": {"simpleText": "@legacychan"},
                    "avatar": {"thumbnails": [{"url": "//legav.jpg", "width": 176}]},
                    "subscriberCountText": {"simpleText": "9.8K subscribers"},
                    "videosCountText": {"simpleText": "77 videos"},
                }
            }
        }
    )
    assert legacy["uid"] == "UClegacy0000000000001"
    assert legacy["unique_id"] == "@legacychan"
    assert legacy["nickname"] == "Legacy Chan"
    assert legacy["avatar"] == "https://legav.jpg"
    assert legacy["follower_count"] == 9800
    assert legacy["aweme_count"] == 77

    micro = extract_channel_profile(
        {
            "microformat": {
                "microformatDataRenderer": {
                    "title": "Micro Title",
                    "description": "Micro bio",
                    "urlCanonical": "https://www.youtube.com/@microchan",
                    "thumbnail": {"thumbnails": [{"url": "//microav.jpg", "width": 176}]},
                }
            }
        }
    )
    assert micro["uid"] == ""
    assert micro["unique_id"] == "@microchan"
    assert micro["nickname"] == "Micro Title"
    assert micro["signature"] == "Micro bio"
    assert micro["avatar"] == "https://microav.jpg"

    noname = extract_channel_profile(
        {
            "metadata": {
                "channelMetadataRenderer": {
                    "vanityChannelUrl": "https://www.youtube.com/@noname"
                }
            }
        }
    )
    assert noname["nickname"] == "noname"
    assert noname["unique_id"] == "@noname"

    assert extract_channel_profile({}) == {}
    assert extract_channel_profile(None) == {}


def test_extract_channel_videos_collects_items_and_token():
    from app.platforms.youtube.extract import (
        extract_channel_videos,
        extract_search_videos,
    )

    payload = {
        "metadata": {
            "channelMetadataRenderer": {
                "externalId": "UCchan00000000000001",
                "title": "Chan",
                "vanityChannelUrl": "https://www.youtube.com/@chan",
                "avatar": {"thumbnails": [{"url": "//av.jpg", "width": 88}]},
            }
        },
        "contents": [
            {"videoRenderer": {"videoId": "chanvid00001", "title": {"simpleText": "V1"}}},
            {"videoRenderer": {"videoId": "chanvid00001", "title": {"simpleText": "dup"}}},
            {"gridVideoRenderer": {"videoId": "chanvid00002", "title": {"simpleText": "V2"}}},
        ],
        "continuationItemRenderer": {
            "continuationEndpoint": {"continuationCommand": {"token": "NEXT1"}}
        },
    }

    items, token = extract_channel_videos(payload)
    assert token == "NEXT1"
    assert [it["video_id"] for it in items] == ["chanvid00001", "chanvid00002"]
    first = items[0]
    assert first["title"] == "V1"
    assert first["author_name"] == "Chan"
    assert first["channel_id"] == "UCchan00000000000001"
    assert first["channel_handle"] == "@chan"
    assert first["avatar"] == "https://av.jpg"
    assert first["is_short"] is False
    assert first["source_url"] == "https://www.youtube.com/watch?v=chanvid00001"

    overridden, _ = extract_channel_videos(
        payload,
        default_author="Ov",
        default_channel_id="UCOV",
        default_handle="@ov",
        default_avatar="https://ov.jpg",
    )
    assert overridden[0]["author_name"] == "Ov"
    assert overridden[0]["channel_id"] == "UCOV"
    assert overridden[0]["channel_handle"] == "@ov"
    assert overridden[0]["avatar"] == "https://ov.jpg"

    assert extract_channel_videos(None) == ([], "")
    assert extract_search_videos(payload) == extract_channel_videos(payload)
    assert extract_search_videos("bad") == ([], "")
