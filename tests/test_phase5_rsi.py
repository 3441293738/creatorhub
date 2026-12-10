import json
import sys
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlmodel import select

from app.db import get_session, init_db
from app.models import (
    ContentAsset, ContentVariant, ConversionEvent, DispatchJob, DouyinAccount,
    RsiCycleLog, RsiPolicy, WorkMetricsSnapshot, WpApiSpendLedger,
)
from app.services.rsi_cycle_log import nightly_review, run_due
from app.services.rsi_policy import morning_brief, rsi_data_dir


def client():
    from app.main import app
    async def loopback(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "client": ("127.0.0.1", 50000)}
        await app(scope, receive, send)
    return TestClient(loopback, base_url="http://127.0.0.1")


def seed(tmp_path, low_count=3, high_count=5):
    init_db(str(tmp_path / "rsi.db"))
    now = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    ids = {"low": [], "high": []}
    with get_session() as session:
        session.add(DouyinAccount(id=5, platform="twitter", region="en", oauth_slot="x-en", nickname="public-rsi-test"))
        for index in range(low_count + high_count):
            low = index < low_count
            asset = ContentAsset(
                asset_uid=f"rsi-{index:08d}-public-asset", region="en",
                content_format="short_text" if low else "long_text",
                pillar="product" if low else "build_in_public",
                title=f"Public RSI asset {index}", slug=f"public-rsi-{index}",
                vault_rel_dir=f"en/rsi/{index}", content_hash=f"{index:064d}",
            )
            session.add(asset)
            session.flush()
            variant = ContentVariant(
                asset_id=asset.id, region="en", platform="twitter", target_format="x_post",
                body="Public aggregate-only test", status="published", gate_passed=True, dlp_passed=True,
            )
            session.add(variant)
            session.flush()
            job = DispatchJob(
                asset_id=asset.id, variant_id=variant.id, account_id=5, region="en", platform="twitter",
                execution_channel="x_oauth_api", x_oauth_slot="x-en", content_hash=f"{index:064d}",
                time_slot=f"rsi-{index}", idempotency_key=f"rsi-{index:064d}", state="SUCCEEDED",
                scheduled_at=(now - timedelta(days=index + 1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
            session.add(job)
            session.flush()
            captured = now - timedelta(days=index + 1)
            session.add(WorkMetricsSnapshot(
                account_id=5, platform="twitter", region="en", remote_post_id=f"public-rsi-{index}",
                asset_id=asset.id, variant_id=variant.id, dispatch_job_id=job.id,
                content_format=asset.content_format, pillar=asset.pillar, impressions=1000,
                likes=10 if low else 40, comments=0 if low else 5, shares=0 if low else 3, saves=0 if low else 2,
                captured_at=captured.strftime("%Y-%m-%dT%H:%M:%SZ"), bucket_date=captured.strftime("%Y-%m-%d"),
            ))
            session.add(WpApiSpendLedger(
                provider="x", action="x_post", cost_usd=10, account_id=5, dispatch_job_id=job.id,
                created_at=captured.strftime("%Y-%m-%dT%H:%M:%SZ"),
            ))
            if not low:
                revenue = (index - low_count + 1) * 20
                session.add(ConversionEvent(
                    dedup_key=f"public-rsi-conversion-{index}", product_code="cleannest", event_kind="purchase",
                    region="en", platform="twitter", account_id=5, asset_id=asset.id, variant_id=variant.id,
                    dispatch_job_id=job.id, gross_usd=revenue, net_usd=revenue,
                    occurred_at=captured.strftime("%Y-%m-%dT%H:%M:%SZ"),
                ))
            ids["low" if low else "high"].append(asset.id)
        session.commit()
    ids["best"] = ids["high"][-1] if ids["high"] else None
    return ids


def test_dead_end_cooling_and_top_roi_amplification(tmp_path):
    ids = seed(tmp_path)
    response = client().post("/api/l5/rsi/cycle", json={"dry_run": False})
    assert response.status_code == 200, response.text
    result = response.json()
    decision = result["decision"]
    cooling = next(item for item in decision["new_cooling"] if item["key"] == "en|product|short_text")
    assert cooling["evidence_asset_ids"] == ids["low"]
    triggered = datetime.fromisoformat(decision["evaluated_at"].replace("Z", "+00:00"))
    until = datetime.fromisoformat(cooling["until"].replace("Z", "+00:00"))
    assert until - triggered == timedelta(days=14)
    assert len(decision["top_roi_works"]) == 1
    assert decision["top_roi_works"][0]["asset_id"] == ids["best"]
    assert decision["top_roi_works"][0]["roi_display"] == "10.00x"
    tasks = decision["amplification_tasks"]
    assert {item["action"] for item in tasks} == {"boost_dispatch", "remix_variant", "slice_shorts"}
    assert next(item for item in tasks if item["action"] == "boost_dispatch")["dispatch_weight"] == 1.5
    assert all(item["status"] == "proposed" and item["external_execution"] == "disabled" for item in tasks)
    assert result["cycle"]["result"]["external_publish_calls"] == 0
    assert result["policy"]["revision"] == 2
    with get_session() as session:
        cycles = session.exec(select(RsiCycleLog)).all()
        assert len(cycles) == 1
        assert cycles[0].observed_state_json.find("raw_l1_content") >= 0
        assert "Public RSI asset" not in cycles[0].observed_state_json
    repeated = client().post("/api/l5/rsi/cycle", json={"dry_run": False}).json()
    assert repeated["policy"]["revision"] == 2
    assert repeated["decision"]["new_cooling"] == []
    assert repeated["decision"]["cooling_set"][0]["until"] == cooling["until"]


def test_three_low_works_are_required_and_dry_run_does_not_mutate_policy(tmp_path):
    seed(tmp_path, low_count=2, high_count=0)
    api = client()
    response = api.post("/api/l5/rsi/cycle", json={"dry_run": True})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["cycle"]["status"] == "dry_run"
    assert result["learning_delta"]["policy_write"] is False
    assert result["decision"]["cooling_set"] == []
    assert result["decision"]["amplification_tasks"] == []
    assert result["policy"]["revision"] == 1
    with get_session() as session:
        policy = session.exec(select(RsiPolicy)).one()
        assert policy.cooling_set_json == "[]"
        assert policy.top_roi_works_json == "[]"
        assert policy.revision == 1


def test_policy_update_state_and_playbook(tmp_path, monkeypatch):
    init_db(str(tmp_path / "rsi.db"))
    monkeypatch.setenv("WANGPO_RSI_DATA_DIR", str(tmp_path / "rsi-output"))
    api = client()
    response = api.post("/api/l5/rsi/policy", json={"roi_threshold": 2.0, "dispatch_boost": 1.8})
    assert response.status_code == 200, response.text
    assert response.json()["policy"]["roi_threshold"] == 2.0
    assert response.json()["policy"]["revision"] == 2
    assert response.json()["policy"]["candidate_actions"] == ["cooldown", "boost_dispatch", "remix_variant", "slice_shorts"]
    assert api.post("/api/l5/rsi/policy", json={"candidate_actions": ["auto_publish"]}).status_code == 422
    assert api.post("/api/l5/rsi/policy", json={"name": "person@example.com"}).status_code == 422
    state = api.get("/api/l5/rsi/state")
    assert state.status_code == 200, state.text
    assert {item["id"] for item in state.json()["views"]} == {"desktop_web", "app_web", "frontend_matrix"}
    assert state.json()["policy"]["roi_threshold"] == 2.0
    playbook = api.get("/api/l5/rsi/playbook")
    assert playbook.status_code == 200
    assert "连续 3 篇" in playbook.text and "09:30" in playbook.text


def test_nightly_review_to_morning_brief_is_idempotent(tmp_path, monkeypatch):
    seed(tmp_path)
    output = tmp_path / "rsi-output"
    monkeypatch.setenv("WANGPO_RSI_DATA_DIR", str(output))
    night = datetime(2026, 12, 10, 13, 0, tzinfo=timezone.utc)
    with get_session() as session:
        first = run_due(night)
        assert first["status"] == "reviewed"
        strategy = first["strategy"]
        assert strategy["strategy_date"] == "2026-12-11"
        assert strategy["available_at"] == "2026-12-11T01:30:00Z"
        assert strategy["cooling_set"][0]["key"] == "en|product|short_text"
        assert len(strategy["amplification_tasks"]) == 3
        assert json.loads((output / "tomorrow_strategy.json").read_text())["policy_revision"] == 2
        second = nightly_review(session, output_dir=output, now=night + timedelta(minutes=1))
        assert second["status"] == "already_reviewed"
        assert len(session.exec(select(RsiCycleLog)).all()) == 1
        early = morning_brief(session, output_dir=output, now=night)
        assert early["status"] == "not_due"
        morning = run_due(datetime(2026, 12, 11, 1, 30, tzinfo=timezone.utc))
        assert morning["status"] == "created"
        brief = morning["brief"]
        assert brief["external_execution"] == "disabled"
        assert {item["kind"] for item in brief["instructions"]} == {"cooldown", "boost_dispatch", "remix_variant", "slice_shorts"}
        assert json.loads((output / "morning_brief.json").read_text())["policy_revision"] == 2
        repeated = morning_brief(session, output_dir=output, now=datetime(2026, 12, 11, 1, 31, tzinfo=timezone.utc))
        assert repeated["status"] == "already_read"
        cycles = session.exec(select(RsiCycleLog)).all()
        assert len(cycles) == 2
        assert {item.trigger_kind for item in cycles} == {"nightly", "morning"}


def test_rsi_data_dir_without_file_database_uses_writable_user_home(tmp_path, monkeypatch):
    monkeypatch.delenv("WANGPO_RSI_DATA_DIR", raising=False)
    user_home = tmp_path / "user-home"
    bundle = tmp_path / "frozen-bundle"
    monkeypatch.setenv("WANGPOHUB_HOME", str(user_home))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)
    init_db(":memory:")
    with get_session() as session:
        assert rsi_data_dir(session) == user_home / "data" / "rsi"
    assert rsi_data_dir() == user_home / "data" / "rsi"
    assert not rsi_data_dir().is_relative_to(bundle)


def test_playbook_prefers_frozen_resource(tmp_path, monkeypatch):
    frozen = tmp_path / "frozen-resources"
    frozen.mkdir()
    (frozen / "RSI-PLAYBOOK.md").write_text(
        "# 冻结包 RSI 手册\n\n连续 3 篇低表现作品进入冷却，09:30 生成交接。\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "_MEIPASS", str(frozen), raising=False)
    response = client().get("/api/l5/rsi/playbook")
    assert response.status_code == 200, response.text
    assert "冻结包 RSI 手册" in response.text
    assert "连续 3 篇" in response.text and "09:30" in response.text
