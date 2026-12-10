import json
import sqlite3

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from app.db import init_db
from app.models import ContentAsset, ContentVariant, DispatchJob, DouyinAccount
from app.services.region_guard import (
    ERROR_CODE,
    assert_language,
    assert_platform_region,
    assert_region_isolation,
    assert_submit_time,
    language_metrics,
)
from app.services.vault_fs import VaultFS


def test_region_guard_accepts_matching_dual_x_accounts():
    cn_asset = {"region": "cn"}
    cn_variant = {"region": "cn", "platform": "twitter", "title": "中文工程复盘", "body": "这是足够长的中文正文，用来验证中文赛区可以正常派发。"}
    cn_account = {"id": 4, "region": "cn", "oauth_slot": "default"}
    result = assert_region_isolation(cn_asset, cn_variant, cn_account, execution_channel="x_oauth_api")
    assert result["ok"] is True

    en_asset = {"region": "en"}
    en_variant = {"region": "en", "platform": "twitter", "title": "Local agent engineering", "body": "A practical English dispatch with enough Latin characters to pass the language gate."}
    en_account = {"id": 5, "region": "en", "oauth_slot": "x-en"}
    result = assert_region_isolation(en_asset, en_variant, en_account, execution_channel="x_oauth_api")
    assert result["ok"] is True


def test_region_guard_rejects_platform_hierarchy_language_and_submit_mismatches():
    with pytest.raises(HTTPException) as exc:
        assert_platform_region("wechat_mp", "en")
    assert exc.value.detail["code"] == ERROR_CODE
    with pytest.raises(HTTPException):
        assert_platform_region("youtube", "cn")
    with pytest.raises(HTTPException) as exc:
        assert_region_isolation(
            {"region": "cn"}, {"region": "en", "platform": "twitter", "body": "English only dispatch body for hierarchy testing"},
            {"id": 5, "region": "en", "oauth_slot": "x-en"},
        )
    assert exc.value.detail["gate"] == "hierarchy"
    with pytest.raises(HTTPException) as exc:
        assert_language("en", "这是连续中文，不能发英区")
    assert exc.value.detail["gate"] == "language"
    with pytest.raises(HTTPException):
        assert_language("cn", "This is a long English-only body that must not be sent to Chinese accounts.")
    assert_language("en", "English with a manual quote：中文引文", allow_bilingual_quote=True)
    with pytest.raises(HTTPException) as exc:
        assert_submit_time(
            {"id": 5, "region": "en", "oauth_slot": "x-en"},
            {"region": "en", "platform": "twitter", "execution_channel": "x_oauth_api", "x_oauth_slot": "default"},
        )
    assert exc.value.detail["gate"] == "submit"
    metrics = language_metrics("查看 https://example.com 后写 agent 代码：中文有效")
    assert metrics["cjk_chars"] > 0 and metrics["latin_chars"] > 0


def _asset(region="cn"):
    return ContentAsset(
        asset_uid="11111111-1111-4111-8111-111111111111", region=region,
        content_format="short_text", pillar="build_in_public", title="公开测试",
        slug="public-test", vault_rel_dir=f"{region}/short_text/20261210-public-test",
        raw_markdown="公开测试正文", content_hash="a" * 64,
    )


def _variant(asset_id, region="cn"):
    return ContentVariant(
        asset_id=asset_id, region=region, platform="twitter", target_format="x_post",
        title="公开测试", body="公开测试正文", status="scheduled",
    )


def _job(asset_id, variant_id, account_id, region="cn", channel="hub_browser_publish", slot="default"):
    return DispatchJob(
        asset_id=asset_id, variant_id=variant_id, account_id=account_id, region=region,
        platform="twitter", execution_channel=channel, x_oauth_slot=slot,
        content_hash="b" * 64, time_slot="test-slot", idempotency_key="c" * 64,
        scheduled_at="2026-12-10T00:00:00Z",
    )


def test_sqlite_region_triggers_fail_closed(tmp_path):
    engine = init_db(str(tmp_path / "triggers.db"))
    with Session(engine) as session:
        session.add(DouyinAccount(id=4, platform="twitter", region="cn", oauth_slot="default", region_locked=True))
        session.add(DouyinAccount(id=5, platform="twitter", region="en", oauth_slot="x-en", region_locked=True))
        session.commit()
        asset = _asset()
        session.add(asset)
        session.flush()
        session.add(_variant(asset.id, "en"))
        with pytest.raises(IntegrityError, match="REGION_MISMATCH"):
            session.flush()
        session.rollback()
        asset = _asset()
        session.add(asset)
        session.flush()
        variant = _variant(asset.id)
        session.add(variant)
        session.flush()
        session.add(_job(asset.id, variant.id, 5, "cn"))
        with pytest.raises(IntegrityError, match="REGION_MISMATCH"):
            session.flush()
        session.rollback()
        asset = _asset()
        session.add(asset)
        session.flush()
        variant = _variant(asset.id)
        session.add(variant)
        session.flush()
        session.add(_job(asset.id, variant.id, 4, "cn", "x_oauth_api", ""))
        with pytest.raises(IntegrityError, match="INVALID_CHANNEL"):
            session.flush()
    engine.dispose()


def test_vault_create_verify_reindex_and_path_traversal(tmp_path):
    vault = VaultFS(tmp_path / "vault")
    source = tmp_path / "cover.png"
    source.write_bytes(b"png-phase1")
    rel_dir, manifest = vault.create_asset(
        region="cn", content_format="image_set", pillar="build_in_public",
        title="公开测试图卡", slug="public-cards", raw_markdown="公开测试正文",
    )
    media = vault.add_media(rel_dir, source, role="cover", filename="cover.png")
    manifest["media"].append(media)
    vault.write_manifest(rel_dir, manifest)

    result = vault.verify(reindex_missing=True)
    assert result["ok"] is True
    assert result["total_assets"] == 1
    assert result["assets"][0]["manifest"]["asset_uid"] == manifest["asset_uid"]
    with pytest.raises(ValueError):
        vault.safe_path("../outside")
    with pytest.raises(ValueError):
        vault.safe_path("/etc/passwd")

    copied = vault.safe_path(f"{rel_dir}/media/cover.png")
    copied.write_bytes(b"tampered")
    result = vault.verify()
    assert result["ok"] is False
    assert result["hash_mismatches"][0]["media"] == "media/cover.png"
