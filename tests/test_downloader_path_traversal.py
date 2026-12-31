"""Remote/persisted aweme_id and media ext must never escape the download dir."""
import re
import sys
import types
from dataclasses import dataclass, field
from pathlib import Path

# Stub heavy/network deps so the filename logic can be imported standalone.
curl = types.ModuleType("curl_cffi")
curl_req = types.ModuleType("curl_cffi.requests")
curl_req.AsyncSession = object
curl.requests = curl_req
sys.modules.setdefault("curl_cffi", curl)
sys.modules.setdefault("curl_cffi.requests", curl_req)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Stub package __init__ chains (sqlalchemy etc.) while loading real submodules.
for pkg, sub in (("app", "app"), ("app.engine", "app/engine"),
                 ("app.platforms", "app/platforms"),
                 ("app.platforms.douyin", "app/platforms/douyin")):
    mod = types.ModuleType(pkg)
    mod.__path__ = [str(ROOT / sub)]
    sys.modules.setdefault(pkg, mod)
netfp = types.ModuleType("app.netfp")
netfp.impersonate_for_ua = lambda ua: None
sys.modules.setdefault("app.netfp", netfp)
hub = types.ModuleType("app.progress_hub")
hub.run_in_media_pool = lambda *a, **k: None
sys.modules.setdefault("app.progress_hub", hub)

from app.engine.downloader import Downloader  # noqa: E402
from app.platforms.douyin.extract import Aweme, MediaItem  # noqa: E402


def _aweme(aweme_id="1234567890", ext="mp4", desc="hello", kind="video", index=0):
    return Aweme(
        aweme_id=aweme_id, desc=desc, create_time=0, author_name="author",
        media_type="images" if kind == "image" else "video",
        medias=[MediaItem(url="https://example.com/x", kind=kind, ext=ext, index=index)],
    )


def _name(aweme, title="hello"):
    dl = Downloader("/tmp/media", "ua")
    return dl._filename(aweme, aweme.medias[0], title)


def test_normal_id_and_ext_unchanged():
    assert _name(_aweme()) == "1234567890_hello.mp4"
    assert _name(_aweme(aweme_id="BV1iymmzeEq5", ext="jpeg", kind="image")) == \
        "BV1iymmzeEq5_hello_0.jpeg"


def test_traversal_aweme_id_cannot_escape():
    for bad in ("../../evil", "..\\..\\evil", "/etc/passwd", "a/b/c", "..", ".hidden/../x"):
        name = _name(_aweme(aweme_id=bad))
        assert "/" not in name and "\\" not in name, (bad, name)
        assert not name.startswith("."), (bad, name)
        assert Path("/tmp/media/author", name).resolve().parent == \
            Path("/tmp/media/author").resolve()


def test_distinct_bad_ids_do_not_collide():
    assert _name(_aweme(aweme_id="a/b")) != _name(_aweme(aweme_id="a_b"))
    assert _name(_aweme(aweme_id="../../evil")) != _name(_aweme(aweme_id="..\\..\\evil"))


def test_traversal_ext_cannot_escape():
    for bad in ("../../evil", "mp4/../../evil", "..\\evil", "/etc/passwd", "mp4;rm"):
        name = _name(_aweme(ext=bad))
        assert "/" not in name and "\\" not in name, (bad, name)
        assert re.fullmatch(r"1234567890_hello\.[A-Za-z0-9]{1,10}", name), (bad, name)


def test_empty_or_dot_ext_falls_back_by_kind():
    assert _name(_aweme(ext="")).endswith(".mp4")
    assert _name(_aweme(ext="...", kind="image")).endswith(".jpg")
    assert _name(_aweme(ext=".MP4")).endswith(".mp4")


def test_malicious_index_cannot_escape():
    name = _name(_aweme(kind="image", ext="jpg", index="../../evil"))
    assert "/" not in name and "\\" not in name


def test_long_id_still_truncated_with_hash():
    name = _name(_aweme(aweme_id="x" * 200))
    assert len(name) < 80 and "/" not in name


def test_contained_path_rejects_escape(tmp_path=None):
    import tempfile
    base = Path(tempfile.mkdtemp())
    ok = Downloader._contained_path(base, "123_hello.mp4")
    assert ok.parent == base.resolve()
    for bad in ("../evil.mp4", "sub/evil.mp4", "/etc/passwd"):
        try:
            Downloader._contained_path(base, bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"escape not rejected: {bad}")


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for fn in fns:
        try:
            fn()
            print("PASS", fn.__name__)
        except Exception as exc:
            failed += 1
            print("FAIL", fn.__name__, repr(exc))
    raise SystemExit(1 if failed else 0)
