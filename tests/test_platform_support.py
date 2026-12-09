from pathlib import Path

from desktop import platform_support


def test_wangpo_home_has_priority(monkeypatch, tmp_path):
    preferred = tmp_path / "preferred"
    legacy = tmp_path / "legacy"
    monkeypatch.setenv("WANGPOHUB_HOME", str(preferred))
    monkeypatch.setenv("CREATORHUB_DESKTOP_HOME", str(legacy))
    monkeypatch.setattr(platform_support, "SHARED_CREATORHUB_HOME", tmp_path / "shared")

    assert platform_support.default_home() == preferred


def test_legacy_home_is_used_when_wangpo_home_is_missing(monkeypatch, tmp_path):
    legacy = tmp_path / "legacy"
    monkeypatch.delenv("WANGPOHUB_HOME", raising=False)
    monkeypatch.setenv("CREATORHUB_DESKTOP_HOME", str(legacy))
    monkeypatch.setattr(platform_support, "SHARED_CREATORHUB_HOME", tmp_path / "shared")

    assert platform_support.default_home() == legacy


def test_existing_shared_database_selects_shared_home(monkeypatch, tmp_path):
    shared = tmp_path / "shared"
    (shared / "data").mkdir(parents=True)
    (shared / "data" / "creatorhub.db").touch()
    monkeypatch.delenv("WANGPOHUB_HOME", raising=False)
    monkeypatch.delenv("CREATORHUB_DESKTOP_HOME", raising=False)
    monkeypatch.setattr(platform_support, "SHARED_CREATORHUB_HOME", shared)

    assert platform_support.default_home() == shared


def test_missing_shared_database_falls_back_to_wangpo_home(monkeypatch, tmp_path):
    monkeypatch.delenv("WANGPOHUB_HOME", raising=False)
    monkeypatch.delenv("CREATORHUB_DESKTOP_HOME", raising=False)
    monkeypatch.setattr(platform_support, "SHARED_CREATORHUB_HOME", tmp_path / "missing")
    monkeypatch.setattr(platform_support.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(platform_support.sys, "platform", "darwin")

    assert platform_support.default_home() == tmp_path / "Library" / "Application Support" / "WangpoHub" / "user-data"
