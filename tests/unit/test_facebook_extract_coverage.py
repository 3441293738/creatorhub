"""Facebook extract.py 覆盖率补充测试（仅测试，不修改生产代码）。"""
import hashlib
import json
from datetime import datetime, timezone

import pytest

from app.platforms.facebook.extract import (
    _clean_fb_url,
    _decode_json_str,
    _extract_actor,
    _extract_counts,
    _extract_media_from_story,
    _extract_permalink_and_time,
    _extract_story_message,
    _pick_uri,
    extract_graphql_comments,
    extract_graphql_groups,
    extract_graphql_pages,
    extract_graphql_posts,
    extract_pages_from_html,
    extract_pagination_info,
    extract_sjs_json_from_html,
    extract_target_post_from_sjs,
    parse_facebook_aweme,
    parse_facebook_comment,
    parse_facebook_creator_work,
    parse_facebook_timestamp,
    parse_ndjson_payloads,
)

pytestmark = pytest.mark.unit

FB = "https://www.facebook.com"


# ---------------------------------------------------------------------------
# 基础工具函数
# ---------------------------------------------------------------------------
def test_parse_ndjson_payloads_edge_cases():
    assert parse_ndjson_payloads("") == []
    assert parse_ndjson_payloads("   ") == []
    assert parse_ndjson_payloads("for (;;);") == []

    text = (
        'for (;;);{"a":1}\n'
        'for (;;);{"b":2}\n'
        "bad\n"
        "plain\n"
        '{"c":3}\n'
        "{broken"
    )
    assert parse_ndjson_payloads(text) == [{"a": 1}, {"b": 2}, {"c": 3}]


def test_clean_fb_url_variants():
    assert _clean_fb_url(None) == ""
    assert _clean_fb_url("") == ""
    assert _clean_fb_url("//cdn.example.com/a.jpg") == "https://cdn.example.com/a.jpg"
    assert _clean_fb_url("/groups/1") == FB + "/groups/1"
    assert _clean_fb_url("https:\\/\\/x\\/y") == "https://x/y"
    assert _clean_fb_url("https://x/a?b=1&amp;c=2") == "https://x/a?b=1&c=2"


def test_decode_json_str_variants():
    assert _decode_json_str('Page \\"One\\"') == 'Page "One"'
    assert _decode_json_str("a\\") == "a\\"


def test_pick_uri_variants():
    assert _pick_uri("//cdn/x.jpg") == "https://cdn/x.jpg"
    assert _pick_uri({"uri": "/u/1"}) == FB + "/u/1"
    assert _pick_uri({"url": "https://x"}) == "https://x"
    assert _pick_uri({"src": "https://s"}) == "https://s"
    assert _pick_uri({"href": "https://h"}) == "https://h"
    assert _pick_uri({"image_uri": "https://y"}) == "https://y"
    assert _pick_uri({"url": {"uri": "https://z"}}) == "https://z"
    assert _pick_uri({"nothing": 1}) == ""
    assert _pick_uri(None) == ""


def test_parse_facebook_timestamp_whitespace():
    assert parse_facebook_timestamp("   ") == 0


# ---------------------------------------------------------------------------
# _extract_actor
# ---------------------------------------------------------------------------
def test_extract_actor_from_actors_list_and_vanity_from_url():
    actor = _extract_actor(
        {
            "actors": [
                {"id": "9", "name": "Alice", "url": "https://www.facebook.com/alice"}
            ],
            "author": {"id": "should-not-win"},
        }
    )
    assert actor["uid"] == "9"
    assert actor["unique_id"] == "alice"
    assert actor["name"] == "Alice"
    assert actor["url"] == "https://www.facebook.com/alice"


def test_extract_actor_from_author_key():
    actor = _extract_actor({"author": {"id": "5", "name": "Bob", "username": "bob"}})
    assert actor["uid"] == "5"
    assert actor["unique_id"] == "bob"
    assert actor["name"] == "Bob"


def test_extract_actor_from_comet_context_layout():
    node = {
        "comet_sections": {
            "context_layout": {
                "story": {
                    "comet_sections": {
                        "actor_photo": {
                            "story": {"actors": [{"id": "7", "name": "Carol"}]}
                        }
                    }
                }
            }
        }
    }
    actor = _extract_actor(node)
    assert actor["uid"] == "7"
    assert actor["name"] == "Carol"


def test_extract_actor_from_comet_content():
    node = {
        "comet_sections": {
            "content": {"story": {"actors": [{"id": "8", "name": "Dave"}]}}
        }
    }
    actor = _extract_actor(node)
    assert actor["uid"] == "8"
    assert actor["unique_id"] == "8"


def test_extract_actor_empty_and_reserved_url():
    empty = _extract_actor({})
    assert empty == {"uid": "", "unique_id": "", "name": "", "avatar": "", "url": ""}

    reserved = _extract_actor(
        {"author": {"id": "12", "url": "https://www.facebook.com/profile.php?id=12"}}
    )
    assert reserved["uid"] == "12"
    assert reserved["unique_id"] == "12"


# ---------------------------------------------------------------------------
# _extract_story_message
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "node, expected",
    [
        ({"message": {"text": " hi "}}, "hi"),
        ({"message": " plain "}, "plain"),
        ({"desc": {"text": "desc"}}, "desc"),
        ({"text": "t"}, "t"),
        ({"caption": "cap"}, "cap"),
        ({"title": "ti"}, "ti"),
        ({"body": "bo"}, "bo"),
        (
            {"comet_sections": {"content": {"story": {"message": {"text": "nested"}}}}},
            "nested",
        ),
        (
            {"comet_sections": {"message_container": {"story": {"message": "str"}}}},
            "str",
        ),
        (
            {
                "comet_sections": {
                    "content": {
                        "story": {
                            "comet_sections": {
                                "message": {"story": {"message": {"text": "deep"}}}
                            }
                        }
                    }
                }
            },
            "deep",
        ),
        (
            {
                "comet_sections": {
                    "content": {
                        "story": {
                            "comet_sections": {
                                "attached_story": {
                                    "story": {"message": {"text": "comet-att"}}
                                }
                            }
                        }
                    }
                }
            },
            "comet-att",
        ),
        (
            {
                "comet_sections": {
                    "content": {"story": {"attached_story": {"message": {"text": "att"}}}}
                }
            },
            "att",
        ),
        ({"attached_story": {"message": {"text": "root-att"}}}, "root-att"),
        ({"comet_sections": {"content": {"story": {"message": "  "}}}}, ""),
        ({}, ""),
    ],
)
def test_extract_story_message_variants(node, expected):
    assert _extract_story_message(node) == expected


# ---------------------------------------------------------------------------
# _extract_permalink_and_time
# ---------------------------------------------------------------------------
def test_extract_permalink_direct_fields():
    iso_ts = int(datetime(2025, 11, 1, 12, tzinfo=timezone.utc).timestamp())
    url, ts, pid = _extract_permalink_and_time(
        {
            "source_url": "/alice/posts/1",
            "created_time": "2025-11-01T12:00:00Z",
            "legacy_fbid": "1",
        }
    )
    assert url == FB + "/alice/posts/1"
    assert ts == iso_ts
    assert pid == "1"


def test_extract_permalink_direct_alternate_fields():
    url, ts, pid = _extract_permalink_and_time(
        {"permalink_url": "https://x/y", "publish_time": 1700000001, "story_fbid": "2"}
    )
    assert url == "https://x/y"
    assert ts == 1700000001
    assert pid == "2"

    url2, ts2, pid2 = _extract_permalink_and_time(
        {"wwwURL": "https://x/z", "creation_time": 1700000002, "aweme_id": "3"}
    )
    assert url2 == "https://x/z"
    assert ts2 == 1700000002
    assert pid2 == "3"


def test_extract_permalink_context_layout_direct_and_metadata():
    node = {
        "comet_sections": {
            "context_layout": {
                "story": {
                    "url": "https://www.facebook.com/alice/posts/2",
                    "creation_time": 1700000003,
                    "post_id": "2",
                }
            }
        }
    }
    assert _extract_permalink_and_time(node) == (
        "https://www.facebook.com/alice/posts/2",
        1700000003,
        "2",
    )

    node_meta = {
        "comet_sections": {
            "context_layout": {
                "story": {
                    "comet_sections": {
                        "metadata": [
                            "skip",
                            {"no_story": 1},
                            {
                                "story": {
                                    "url": "https://www.facebook.com/alice/posts/4",
                                    "creation_time": 1700000004,
                                    "post_id": "4",
                                }
                            },
                        ]
                    }
                }
            }
        }
    }
    assert _extract_permalink_and_time(node_meta) == (
        "https://www.facebook.com/alice/posts/4",
        1700000004,
        "4",
    )


def test_extract_permalink_timestamp_sections_and_ufi():
    node = {
        "comet_sections": {
            "timestamp": {
                "story": {
                    "permalink_url": "https://www.facebook.com/alice/posts/5",
                    "publish_time": 1700000005,
                    "legacy_fbid": "5",
                    "story_ufi_container": {
                        "story": {"url": "https://x/ignored", "post_id": "ignored"}
                    },
                }
            },
            "content": {"story": {"wwwURL": "https://x/ignored", "post_id": "ignored"}},
            "feedback": {"story": {"url": "https://x/ignored", "post_id": "ignored"}},
        }
    }
    assert _extract_permalink_and_time(node) == (
        "https://www.facebook.com/alice/posts/5",
        1700000005,
        "5",
    )


def test_extract_permalink_ufi_only_and_non_mapping_sections():
    node = {
        "comet_sections": {
            "timestamp": {"story": {"story_ufi_container": {"story": {"url": "https://x/ufi", "post_id": "6"}}}},
            "content": "not-a-mapping",
            "feedback": {"story": "not-a-mapping"},
        }
    }
    assert _extract_permalink_and_time(node) == ("https://x/ufi", 0, "6")


# ---------------------------------------------------------------------------
# _extract_media_from_story
# ---------------------------------------------------------------------------
def test_media_from_pre_normalized_video_url():
    media_type, medias, cover, duration, quality = _extract_media_from_story(
        {
            "video_url": "https://www.facebook.com/watch/?v=1",
            "browser_native_hd_url": "https://cdn/v.mp4",
            "playable_duration_in_ms": 120,
            "cover": "//cdn/cover.jpg",
        }
    )
    assert media_type == "video"
    assert quality == "HD"
    assert duration == 120
    assert cover == "https://cdn/cover.jpg"
    assert [m.url for m in medias] == ["https://cdn/v.mp4"]
    assert medias[0].kind == "video"
    assert medias[0].ext == "mp4"


def test_media_from_images_list_variants():
    media_type, medias, cover, duration, quality = _extract_media_from_story(
        {
            "images": [
                {"viewer_image": {"uri": "https://cdn/a.png"}},
                {"photo_image": {"url": "https://cdn/b.webp"}},
                {"image": {"uri": "https://cdn/c.jpg"}},
                {"large_share_image": {"uri": "https://cdn/d.jpg"}},
                {"thumbnailImage": {"uri": "https://cdn/e.jpg"}},
                {"src": "https://cdn/f.jpg"},
                {"unknown": {"uri": "https://cdn/skip.jpg"}},
                "https://cdn/g.jpg",
                "data:image/png;base64,xx",
                "https://cdn/a.png",
            ]
        }
    )
    assert media_type == "images"
    assert quality == ""
    assert duration == 0
    assert [m.url for m in medias] == [
        "https://cdn/a.png",
        "https://cdn/b.webp",
        "https://cdn/c.jpg",
        "https://cdn/d.jpg",
        "https://cdn/e.jpg",
        "https://cdn/f.jpg",
        "https://cdn/g.jpg",
    ]
    assert [m.ext for m in medias] == ["png", "webp", "jpg", "jpg", "jpg", "jpg", "jpg"]
    assert cover == "https://cdn/a.png"


def test_media_video_hd_plus_sd_backup_and_thumbnail():
    media_type, medias, cover, duration, quality = _extract_media_from_story(
        {
            "attachments": [
                {
                    "media": {
                        "__typename": "Video",
                        "browser_native_hd_url": "https://cdn/hd.mp4",
                        "browser_native_sd_url": "https://cdn/sd.mp4",
                        "preferred_thumbnail": {"image": {"uri": "https://cdn/thumb.jpg"}},
                        "length_in_second": 90,
                    }
                }
            ]
        }
    )
    assert media_type == "video"
    assert quality == "HD"
    assert duration == 90
    assert cover == "https://cdn/thumb.jpg"
    assert len(medias) == 1
    assert medias[0].url == "https://cdn/hd.mp4"
    assert medias[0].backup_urls == ["https://cdn/sd.mp4"]


def test_media_video_progressive_urls_fallback():
    media_type, medias, _cover, _duration, quality = _extract_media_from_story(
        {
            "attachments": [
                {
                    "media": {
                        "__typename": "Video",
                        "videoDeliveryResponseFragment": {
                            "videoDeliveryResponseResult": {
                                "progressive_urls": [
                                    {
                                        "progressive_url": "https://cdn/sd.mp4",
                                        "metadata": {"quality": "SD"},
                                    },
                                    {
                                        "progressive_url": "https://cdn/hd.mp4",
                                        "metadata": {"quality": "HD"},
                                    },
                                    {"progressive_url": "", "metadata": {}},
                                    "not-a-mapping",
                                ]
                            }
                        },
                    }
                }
            ]
        }
    )
    assert media_type == "video"
    assert quality == "HD"
    assert [m.url for m in medias] == ["https://cdn/hd.mp4"]
    assert medias[0].backup_urls == ["https://cdn/sd.mp4"]


def test_media_playable_url_detected_as_video():
    media_type, medias, _cover, _duration, quality = _extract_media_from_story(
        {"attachments": [{"media": {"playable_url": "https://cdn/p.mp4"}}]}
    )
    assert media_type == "video"
    assert quality == "SD"
    assert medias[0].url == "https://cdn/p.mp4"


def test_media_walk_attachments_styles_and_subattachments():
    media_type, medias, _cover, _duration, _quality = _extract_media_from_story(
        {
            "attachments": [
                {"media": {"__typename": "Photo", "image": {"uri": "https://cdn/p1.jpg"}}},
                {
                    "styles": {
                        "attachment": {
                            "media": {"__typename": "Photo", "image": {"uri": "https://cdn/p2.jpg"}}
                        }
                    }
                },
                {
                    "all_subattachments": {
                        "nodes": [
                            {"media": {"__typename": "Photo", "image": {"uri": "https://cdn/p3.jpg"}}}
                        ]
                    }
                },
                {
                    "subattachments": [
                        {"media": {"__typename": "Photo", "image": {"uri": "https://cdn/p4.jpg"}}}
                    ]
                },
            ]
        }
    )
    assert media_type == "images"
    assert [m.url for m in medias] == [
        "https://cdn/p1.jpg",
        "https://cdn/p2.jpg",
        "https://cdn/p3.jpg",
        "https://cdn/p4.jpg",
    ]


def test_media_walk_attachments_depth_guard():
    deep = {"media": {"__typename": "Photo", "image": {"uri": "https://cdn/deep.jpg"}}}
    for _ in range(6):
        deep = {"styles": {"attachment": deep}}
    media_type, medias, cover, _duration, _quality = _extract_media_from_story(
        {"attachments": [deep]}
    )
    assert media_type == "images"
    assert medias == []
    assert cover == ""


def test_media_explicit_video_type_without_video_keeps_images():
    media_type, medias, _cover, _duration, _quality = _extract_media_from_story(
        {"media_type": "video", "images": [{"uri": "https://cdn/i.jpg"}]}
    )
    assert media_type == "video"
    assert [m.kind for m in medias] == ["image"]


def test_media_video_filters_out_images():
    media_type, medias, _cover, _duration, _quality = _extract_media_from_story(
        {
            "attachments": [
                {"media": {"__typename": "Video", "browser_native_sd_url": "https://cdn/v.mp4"}},
                {"media": {"__typename": "Photo", "image": {"uri": "https://cdn/x.jpg"}}},
            ]
        }
    )
    assert media_type == "video"
    assert len(medias) == 1
    assert medias[0].kind == "video"


def test_media_duplicate_video_not_added_twice():
    _media_type, medias, _cover, _duration, _quality = _extract_media_from_story(
        {
            "attachments": [
                {"media": {"__typename": "Video", "browser_native_sd_url": "https://cdn/v.mp4"}},
                {"media": {"__typename": "Video", "browser_native_sd_url": "https://cdn/v.mp4"}},
            ]
        }
    )
    assert [m.url for m in medias] == ["https://cdn/v.mp4"]


def test_media_from_comet_content_and_attached_story():
    media_type, medias, _cover, _duration, _quality = _extract_media_from_story(
        {
            "comet_sections": {
                "content": {
                    "story": {
                        "attachments": [
                            {"media": {"__typename": "Photo", "image": {"uri": "https://cdn/c1.jpg"}}}
                        ],
                        "attached_story": {
                            "attachments": [
                                {
                                    "media": {
                                        "__typename": "Photo",
                                        "image": {"uri": "https://cdn/c2.jpg"},
                                    }
                                }
                            ]
                        },
                    }
                }
            }
        }
    )
    assert media_type == "images"
    assert [m.url for m in medias] == ["https://cdn/c1.jpg", "https://cdn/c2.jpg"]


def test_media_node_cover_ignored_when_image_cover_present():
    _media_type, _medias, cover, _duration, _quality = _extract_media_from_story(
        {
            "images": [{"uri": "https://cdn/img.jpg"}],
            "cover": "https://cdn/other.jpg",
        }
    )
    assert cover == "https://cdn/img.jpg"


# ---------------------------------------------------------------------------
# _extract_counts
# ---------------------------------------------------------------------------
def test_extract_counts_direct_fields():
    assert _extract_counts(
        {
            "like_count": "1.2K",
            "comment_count": 3,
            "share_count": 2,
            "view_count": "100",
        }
    ) == (1200, 3, 2, 100)
    # bool 不应被当作计数
    assert _extract_counts({"like_count": True})[0] == 0


def test_extract_counts_bfs_nested_ufi():
    node = {
        "feedback": {
            "reaction_count": {"count": 50},
            "comment_rendering_instance": {"comments": {"total_count": 9}},
            "share_count": {"count": 4},
            "video_view_count": 777,
            "adaptive_ufi_action_renderers": [
                {"reactors": {"count": 55}},
                {"unified_reactors": {"count": 60}},
                {"aggregated_reaction_count": 80},
                {"i18n_reaction_count": "70"},
                {"comments_count_summary_renderer": {"total_count": 11}},
                {"comment_rendering_instance": {"count": 13}},
                {"total_comment_count": 12},
                {"i18n_share_count": "5"},
                {"share_count_reduced": "6"},
                {"video_view_count": 888},
            ],
            "top_reactions": {"edges": [{"reaction_count": 1}, {"reaction_count": 2}]},
        }
    }
    assert _extract_counts(node) == (80, 13, 6, 888)


def test_extract_counts_alternate_roots():
    node = {
        "fb_reel_react_button": {"reaction_count": {"count": 20}},
        "comet_sections": {"feedback": {"share_count": {"count": 3}}},
    }
    assert _extract_counts(node) == (20, 0, 3, 0)


def test_extract_counts_top_reactions_fallback():
    assert _extract_counts(
        {
            "feedback": {
                "top_reactions": {
                    "edges": [
                        {"reaction_count": 5},
                        "skip",
                        {"reaction_count": 7},
                    ]
                }
            }
        }
    )[0] == 12

    assert _extract_counts({"feedback": {"top_reactions": {"edges": "nope"}}})[0] == 0


def test_extract_counts_depth_guard():
    deep = {}
    cur = deep
    for _ in range(16):
        nxt = {}
        cur["child"] = nxt
        cur = nxt
    cur["reaction_count"] = {"count": 999}
    assert _extract_counts({"feedback": deep})[0] == 0


def test_extract_counts_share_and_comment_scalar_paths():
    assert _extract_counts(
        {"feedback": {"share_count_reduced": "9", "comments": {"total_count": 4}}}
    ) == (0, 4, 9, 0)


# ---------------------------------------------------------------------------
# parse_facebook_aweme
# ---------------------------------------------------------------------------
def test_aweme_post_id_from_source_url_ref():
    aw = parse_facebook_aweme(
        {"permalink_url": "https://www.facebook.com/alice/posts/12345", "message": "m"}
    )
    assert aw is not None
    assert aw.aweme_id == "12345"
    assert aw.source_url == "https://www.facebook.com/alice/posts/12345"


def test_aweme_post_id_from_video_id():
    aw = parse_facebook_aweme({"video": {"id": "777"}, "message": "v"})
    assert aw is not None
    assert aw.aweme_id == "777"
    assert aw.source_url.startswith(FB)


def test_aweme_post_id_from_attachment_media_id():
    aw = parse_facebook_aweme(
        {
            "message": "x",
            "attachments": [
                {
                    "media": {
                        "id": "888",
                        "__typename": "Photo",
                        "image": {"uri": "https://cdn/p.jpg"},
                    }
                }
            ],
        }
    )
    assert aw is not None
    assert aw.aweme_id == "888"
    assert [m.url for m in aw.medias] == ["https://cdn/p.jpg"]


def test_aweme_post_id_and_time_from_tracking():
    tracking = json.dumps(
        {
            "top_level_post_id": "999",
            "page_insights": {"p": {"post_context": {"publish_time": 1700000005}}},
        }
    )
    aw = parse_facebook_aweme({"message": "t", "tracking": tracking})
    assert aw is not None
    assert aw.aweme_id == "999"
    assert aw.create_time == 1700000005


def test_aweme_invalid_tracking_json_falls_back_to_id():
    aw = parse_facebook_aweme({"id": "abc", "message": "t", "tracking": "{bad json"})
    assert aw is not None
    assert aw.aweme_id == "abc"


def test_aweme_long_raw_id_is_hashed():
    long_id = "Uzpf" + "a" * 60
    aw = parse_facebook_aweme({"id": long_id, "message": "m"})
    assert aw is not None
    assert aw.aweme_id == "fb_" + hashlib.md5(long_id.encode("utf-8")).hexdigest()[:16]


def test_aweme_long_post_id_from_permalink_is_hashed():
    pid = "9" * 70
    aw = parse_facebook_aweme(
        {"permalink_url": f"https://www.facebook.com/alice/posts/{pid}", "message": "m"}
    )
    assert aw is not None
    assert aw.aweme_id == "fb_" + hashlib.md5(pid.encode("utf-8")).hexdigest()[:16]


def test_aweme_post_id_from_source_url_md5():
    aw = parse_facebook_aweme({"url": FB + "/", "message": "m"})
    assert aw is not None
    assert aw.aweme_id == hashlib.md5((FB + "/").encode("utf-8")).hexdigest()[:16]


@pytest.mark.parametrize(
    "raw, kind_part",
    [
        ({"post_id": "321", "message": "m"}, "story_fbid=321"),
        ({"post_id": "322", "message": "m", "media_type": "video"}, "watch/?v=322"),
    ],
)
def test_aweme_source_url_constructed_when_missing(raw, kind_part):
    aw = parse_facebook_aweme(raw)
    assert aw is not None
    assert kind_part in aw.source_url


def test_aweme_node_wrapper_and_author_overrides():
    aw = parse_facebook_aweme(
        {
            "node": {
                "id": "1",
                "message": {"text": "m"},
                "author_name": "Override",
                "author_unique_id": "override",
                "avatar": "https://cdn/a.jpg",
            }
        }
    )
    assert aw is not None
    assert aw.aweme_id == "1"
    assert aw.author_name == "Override"
    assert aw.author_unique_id == "override"
    assert aw.avatar == "https://cdn/a.jpg"


# ---------------------------------------------------------------------------
# parse_facebook_creator_work / parse_facebook_comment
# ---------------------------------------------------------------------------
def test_creator_work_invalid_returns_none():
    assert parse_facebook_creator_work(None) is None
    assert parse_facebook_creator_work("nope") is None


def test_creator_work_custom_status_and_counts():
    work = parse_facebook_creator_work(
        {
            "id": "1",
            "message": "m",
            "status": "私密",
            "feedback": {"reaction_count": {"count": 3}},
        }
    )
    assert work is not None
    assert work["status"] == "私密"
    assert work["like_count"] == 3


@pytest.mark.parametrize(
    "raw, expected_id, expected_text",
    [
        (
            {"legacy_fbid": "c_legacy", "body": {"text": "body text"}},
            "c_legacy",
            "body text",
        ),
        ({"id": "c_text", "text": "plain text"}, "c_text", "plain text"),
        (
            {"id": "c_pref", "preferred_body": {"text": "pref body"}},
            "c_pref",
            "pref body",
        ),
    ],
)
def test_comment_id_and_text_variants(raw, expected_id, expected_text):
    comment = parse_facebook_comment(raw)
    assert comment is not None
    assert comment["comment_id"] == expected_id
    assert comment["text"] == expected_text


def test_comment_generated_id_and_empty_returns_none():
    generated = parse_facebook_comment({"body": "text only", "user_nickname": "Nick"})
    assert generated is not None
    assert generated["comment_id"] == hashlib.md5(b"Nick:text only").hexdigest()[:16]

    assert parse_facebook_comment({"body": {"text": ""}}) is None
    assert parse_facebook_comment("nope") is None


def test_comment_profile_url_and_feedback_counts():
    comment = parse_facebook_comment(
        {
            "id": "c1",
            "body": "hi",
            "author": {"url": "https://example.com/profile.php?id=123"},
            "feedback": {"reaction_count": {"count": 4}},
            "created_time": 1700000009,
            "ip_label": "x" * 50,
            "parent_comment_id": "p1",
        }
    )
    assert comment is not None
    assert comment["user_sec_uid"] == "123"
    assert comment["like_count"] == 4
    assert comment["create_time"] == 1700000009
    assert comment["ip_label"] == "x" * 40
    assert comment["reply_to"] == "p1"

    profile_php = parse_facebook_comment(
        {
            "id": "c2",
            "body": "hi",
            "author": {"url": "https://www.facebook.com/profile.php?id=456"},
        }
    )
    assert profile_php["user_sec_uid"] == "456"

    vanity = parse_facebook_comment(
        {
            "id": "c3",
            "body": "hi",
            "author": {"url": "https://www.facebook.com/some.user"},
        }
    )
    assert vanity["user_sec_uid"] == "some.user"


# ---------------------------------------------------------------------------
# extract_pages_from_html
# ---------------------------------------------------------------------------
def test_extract_pages_from_html_edge_cases():
    assert extract_pages_from_html("") == []

    html = (
        '<script>{"is_profile_plus":true,"id":"1234","name":"Page \\"One\\""}</script>'
        '<script>{"is_profile_plus":true,"id":"1234","name":"Dup"}</script>'
        '<script>{"is_profile_plus":true,"id":"5678","name":""}</script>'
    )
    pages = extract_pages_from_html(html)
    assert len(pages) == 2
    assert pages[0]["page_id"] == "1234"
    assert pages[0]["name"] == 'Page "One"'
    assert pages[1]["page_id"] == "5678"
    assert pages[1]["name"] == "5678"


# ---------------------------------------------------------------------------
# extract_graphql_posts / comments / groups / pages
# ---------------------------------------------------------------------------
def test_extract_graphql_posts_lists_and_typenames():
    payload = [
        {"__typename": "Story", "post_id": "s1", "message": {"text": "story"}},
        {"__typename": "Video", "post_id": "v1", "message": {"text": "video"}},
        {"__typename": "Reel", "post_id": "r1", "message": {"text": "reel"}},
        {"__typename": "Photo", "id": "ph1", "message": {"text": "photo"}},
        5,
        "x",
    ]
    posts = extract_graphql_posts(payload)
    ids = {parse_facebook_aweme(p).aweme_id for p in posts}
    assert ids == {"s1", "v1", "r1", "ph1"}


def test_extract_graphql_posts_story_shape_variants():
    message_story = {"post_id": "p1", "message": {"text": "msg"}}
    attachment_story = {
        "post_id": "p2",
        "attachments": [
            {"media": {"__typename": "Video", "browser_native_sd_url": "https://cdn/v.mp4"}}
        ],
    }
    feedback_story = {"post_id": "p3", "feedback": {"reaction_count": {"count": 2}}, "message": {"text": "fb"}}
    posts = extract_graphql_posts(
        {"data": {"a": message_story, "b": attachment_story, "c": feedback_story}}
    )
    assert {parse_facebook_aweme(p).aweme_id for p in posts} == {"p1", "p2", "p3"}


def test_extract_graphql_posts_comet_only_without_id_returns_empty():
    payload = {"comet_sections": {"content": {"story": {"message": {"text": "x"}}}}}
    assert extract_graphql_posts(payload) == []


def test_extract_graphql_posts_skips_empty_story_and_dedup_richer():
    empty = {"__typename": "Story", "post_id": "10"}
    poor = {"__typename": "Story", "post_id": "same", "message": {"text": "p"}}
    rich = {
        "__typename": "Story",
        "post_id": "same",
        "message": {"text": "r"},
        "attachments": [
            {"media": {"__typename": "Video", "browser_native_sd_url": "https://cdn/v.mp4"}}
        ],
    }
    posts = extract_graphql_posts({"data": {"empty": empty, "poor": poor, "rich": rich}})
    assert len(posts) == 1
    assert posts[0]["message"]["text"] == "r"
    assert parse_facebook_aweme(posts[0]).media_type == "video"


def test_extract_graphql_posts_outer_comet_stops_descent():
    inner = {"post_id": "inner", "message": {"text": "inner"}}
    outer = {
        "post_id": "outer",
        "message": {"text": "outer"},
        "comet_sections": {"content": {"story": inner}},
    }
    posts = extract_graphql_posts({"data": {"node": outer}})
    assert len(posts) == 1
    assert parse_facebook_aweme(posts[0]).aweme_id == "outer"


def test_extract_graphql_comments_variants():
    payload = {
        "data": {
            "a": {"__typename": "Comment", "id": "c1", "body": {"text": "hi"}, "author": {"id": "u1"}},
            "b": {"body": {"text": "second"}, "author": {"id": "u2"}, "legacy_fbid": "c2"},
            "c": {"preferred_body": {"text": "third"}, "author": {"id": "u3"}, "id": "c3"},
            "d": {"body": {"text": ""}, "author": {"id": "u4"}, "id": "c4"},
            "e": {"__typename": "Comment", "id": "c5"},
            "f": 5,
            "g": [1, 2],
        }
    }
    comments = extract_graphql_comments(payload)
    by_id = {c["comment_id"]: c for c in comments}
    assert set(by_id) == {"c1", "c2", "c3"}
    assert by_id["c1"]["text"] == "hi"
    assert by_id["c2"]["text"] == "second"
    assert by_id["c3"]["text"] == "third"


def test_extract_graphql_groups_variants():
    payload = {
        "data": {
            "g1": {
                "__typename": "Group",
                "id": "g1",
                "name": "G1",
                "url": "https://www.facebook.com/groups/g1",
                "group_member_profiles": {"count": 42},
                "viewer_admin_type": "ADMIN",
                "privacy_info": {"title": {"text": "Private"}},
            },
            "g2": {
                "url": "https://www.facebook.com/groups/g2",
                "name": "G2",
                "members_text": "10",
            },
            "bad": {"__typename": "Group", "name": "NoKey"},
            "noname": {"__typename": "Group", "id": "x", "name": ""},
            "s": "str",
            "l": [1, 2],
        }
    }
    groups = extract_graphql_groups(payload)
    by_id = {g["group_id"]: g for g in groups}
    assert set(by_id) == {"g1", ""}
    g1 = by_id["g1"]
    assert g1["members_count"] == 42
    assert g1["is_admin"] is True
    assert g1["privacy"] == "Private"
    g2 = [g for g in groups if g["group_id"] == ""][0]
    assert g2["link"] == "https://www.facebook.com/groups/g2"
    assert g2["members_count"] == 10
    assert g2["is_admin"] is False


def test_extract_graphql_pages_variants():
    payload = {
        "data": {
            "p1": {
                "__typename": "AdditionalProfilePlus",
                "id": "1",
                "name": "P1",
                "profile_picture": {"uri": "https://cdn/a.jpg"},
                "followers_count": 120,
            },
            "p2": {"id": "2", "name": "P2", "is_profile_plus": True},
            "p3": {"__typename": "Page", "id": "3", "name": ""},
            "p4": {"__typename": "Page", "name": "NoKey"},
        }
    }
    pages = extract_graphql_pages(payload)
    by_id = {p["page_id"]: p for p in pages}
    assert set(by_id) == {"1", "2"}
    assert by_id["1"]["link"] == FB + "/profile.php?id=1"
    assert by_id["1"]["avatar"] == "https://cdn/a.jpg"
    assert by_id["1"]["is_profile_plus"] is True
    assert by_id["1"]["members_count"] == 120
    assert by_id["2"]["is_profile_plus"] is True


# ---------------------------------------------------------------------------
# extract_sjs_json_from_html
# ---------------------------------------------------------------------------
def test_extract_sjs_json_from_html_custom_markers():
    payload = {"whatever": "x" * 100}
    html = (
        '<script type="application/json">' + json.dumps(payload) + "</script>"
    )
    assert extract_sjs_json_from_html(html, markers=()) == [payload]
    assert extract_sjs_json_from_html(html) == []
    assert extract_sjs_json_from_html("") == []


# ---------------------------------------------------------------------------
# extract_pagination_info
# ---------------------------------------------------------------------------
def test_pagination_empty_payload():
    info = extract_pagination_info(None)
    assert info == {
        "end_cursor": "",
        "has_next_page": False,
        "feedback_id": "",
        "target_id": "",
        "bsid": "",
    }
    assert extract_pagination_info({})["end_cursor"] == ""


def test_pagination_posts_preferred_container():
    payload = {
        "data": {
            "page_info": {"end_cursor": "FB_CURSOR", "has_next_page": True},
            "results": {"page_info": {"end_cursor": "C1", "has_next_page": True}},
        }
    }
    info = extract_pagination_info(payload, kind="posts")
    assert info["end_cursor"] == "C1"
    assert info["has_next_page"] is True


def test_pagination_comments_container_feedback_and_target():
    payload = {
        "data": {
            "profileID": "abc",
            "userID": "12345",
            "bsid": "short",
            "session_id": "session-123",
            "top_level_comments": {
                "page_info": {"end_cursor": "C2", "has_next_page": False}
            },
            "feedback": {
                "id": "ZmVlZGJhY2s6MQ==",
                "comment_rendering_instance": {},
            },
        }
    }
    info = extract_pagination_info(payload, kind="comments")
    assert info["end_cursor"] == "C2"
    assert info["has_next_page"] is False
    assert info["feedback_id"] == "ZmVlZGJhY2s6MQ=="
    assert info["target_id"] == "12345"
    assert info["bsid"] == "session-123"


def test_pagination_target_from_typename_and_feedback_typename():
    payload = {
        "a": {"__typename": "Group", "id": "999"},
        "b": {"__typename": "Feedback", "id": "fb-id"},
    }
    info = extract_pagination_info(payload, kind="comments")
    assert info["target_id"] == "999"
    assert info["feedback_id"] == "fb-id"


def test_pagination_has_next_only_and_fallback_cursor():
    preferred = {
        "results": {"page_info": {"end_cursor": "", "has_next_page": True}}
    }
    info = extract_pagination_info(preferred, kind="posts")
    assert info["end_cursor"] == ""
    assert info["has_next_page"] is True

    fallback = {"node": {"page_info": {"end_cursor": "FALLBACK", "has_next_page": True}}}
    info2 = extract_pagination_info(fallback, kind="posts")
    assert info2["end_cursor"] == "FALLBACK"
    assert info2["has_next_page"] is True


def test_pagination_feedback_without_comment_context_and_bad_target():
    payload = {
        "profileID": "abc",
        "feedback": {"id": "fb-plain"},
    }
    info = extract_pagination_info(payload, kind="posts")
    assert info["feedback_id"] == ""
    assert info["target_id"] == ""


# ---------------------------------------------------------------------------
# extract_target_post_from_sjs
# ---------------------------------------------------------------------------
def _bbox(data):
    return {"result": {"data": data}}


def _reel_creation_story():
    return {
        "post_id": "999888777",
        "message": {"text": "Reel text"},
        "creation_time": 1700000100,
        "actors": [{"id": "42", "name": "Alice", "username": "alice"}],
        "attachments": [
            {
                "media": {
                    "__typename": "Video",
                    "browser_native_hd_url": "https://cdn.example.com/reel.mp4",
                    "playable_duration_in_ms": 30000,
                }
            }
        ],
        "feedback": {
            "reaction_count": {"count": 7},
            "comments_count_summary_renderer": {"total_count": 2},
        },
        "tracking": '{"top_level_post_id":"999888777"}',
        "url": "https://www.facebook.com/reel/123456789",
    }


def test_target_post_empty_blocks():
    assert extract_target_post_from_sjs(None) is None
    assert extract_target_post_from_sjs([]) is None
    assert extract_target_post_from_sjs([["x", 5]]) is None


def test_target_post_merge_by_target_id():
    data = {"video": {"id": "123456789", "creation_story": _reel_creation_story()}}
    out = extract_target_post_from_sjs([_bbox(data)], target_id="123456789")
    assert out is not None
    assert out["post_id"] == "999888777"
    assert out["message"]["text"] == "Reel text"
    assert out["video"]["id"] == "123456789"
    assert out["feedback"]["reaction_count"]["count"] == 7
    assert out["feedback"]["comments_count_summary_renderer"]["total_count"] == 2
    assert out["attachments"][0]["media"]["browser_native_hd_url"] == (
        "https://cdn.example.com/reel.mp4"
    )
    assert out["tracking"] == '{"top_level_post_id":"999888777"}'
    assert out["url"] == "https://www.facebook.com/reel/123456789"


def test_target_post_merge_by_target_url():
    data = {"video": {"id": "123456789", "creation_story": _reel_creation_story()}}
    out = extract_target_post_from_sjs(
        [_bbox(data)], target_url="https://m.facebook.com/reel/123456789?__cft__=x"
    )
    assert out is not None
    assert out["source_url"] == "https://www.facebook.com/reel/123456789"


def test_target_post_creation_story_with_existing_video():
    creation_story = {
        "message": {"text": "has video"},
        "video": {"id": "42", "browser_native_sd_url": "https://cdn/v.mp4"},
        "permalink_url": "https://www.facebook.com/reel/42",
    }
    data = {"video": {"id": "42", "creation_story": creation_story}}
    out = extract_target_post_from_sjs([{"wrap": [_bbox(data)]}], target_id="42")
    assert out is not None
    assert out["video"]["id"] == "42"
    assert out["message"]["text"] == "has video"


def test_target_post_owner_actor_and_tid_default_post_id():
    creation_story = {
        "message": {"text": "owner"},
        "attachments": [
            {
                "media": {
                    "__typename": "Video",
                    "browser_native_sd_url": "https://cdn.example.com/v.mp4",
                    "owner": {"id": "55", "name": "Owner"},
                }
            }
        ],
    }
    data = {"video": {"id": "321", "creation_story": creation_story}}
    out = extract_target_post_from_sjs([_bbox(data)], target_id="321")
    assert out is not None
    assert out["post_id"] == "321"
    assert out["actors"][0]["name"] == "Owner"
    assert out["message"]["text"] == "owner"


def test_target_post_tracking_match_and_malformed_tracking():
    chunk_track = {
        "tracking": '{"top_level_post_id":"555"}',
        "message": {"text": "tracked"},
    }
    chunk_bad = {
        "post_id": "555",
        "message": {"text": "tracked"},
        "tracking": "{bad json",
    }
    out = extract_target_post_from_sjs(
        [_bbox(chunk_track), _bbox(chunk_bad)], target_id="555"
    )
    assert out is not None
    assert out["post_id"] == "555"
    assert out["message"]["text"] == "tracked"


def test_target_post_fallback_when_no_target_or_no_match():
    story = {
        "__typename": "Story",
        "post_id": "77",
        "message": {"text": "fallback"},
        "creation_time": 1700000000,
        "actors": [{"id": "1", "name": "N"}],
        "like_count": 2,
        "comment_count": 1,
    }
    block = {"data": {"node": story}}

    no_target = extract_target_post_from_sjs([block])
    assert no_target is not None
    assert no_target["post_id"] == "77"

    no_match = extract_target_post_from_sjs([block], target_id="000")
    assert no_match is not None
    assert no_match["post_id"] == "77"

    unresolvable_url = extract_target_post_from_sjs([block], target_url=FB + "/")
    assert unresolvable_url is not None
    assert unresolvable_url["post_id"] == "77"


def test_target_post_empty_data_returns_none():
    assert extract_target_post_from_sjs([_bbox({})], target_id="1") is None
