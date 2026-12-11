import sqlite3

import pytest
from sqlalchemy import inspect, text

from app.db import init_db

pytestmark = pytest.mark.filterwarnings(
    "ignore:datetime.datetime.utcnow:DeprecationWarning"
)


@pytest.mark.integration
def test_init_db_creates_core_tables(db_path):
    engine = init_db(str(db_path))
    try:
        tables = set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
    assert {"douyinaccount", "contentrecord", "publishtask"} <= tables


@pytest.mark.integration
def test_init_db_is_idempotent(db_path):
    init_db(str(db_path))
    engine = init_db(str(db_path))
    try:
        tables = set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
    assert "appsetting" in tables


@pytest.mark.integration
def test_id_reservation_listeners(db_path):
    from sqlmodel import Session

    from app.models import CommentWatch, DanmakuWatch, DouyinAccount, MonitorTarget

    engine = init_db(str(db_path))
    try:
        with Session(engine) as session:
            account = DouyinAccount(platform="douyin", status="active")
            session.add(account)
            session.commit()
            session.refresh(account)
            assert account.id >= 1

            target = MonitorTarget(platform="douyin")
            session.add(target)
            session.commit()
            session.refresh(target)
            assert target.id >= 1

            comment = CommentWatch(platform="douyin")
            danmaku = DanmakuWatch(platform="douyin")
            session.add(comment)
            session.add(danmaku)
            session.commit()
            session.refresh(comment)
            session.refresh(danmaku)
            assert comment.id >= 1
            assert danmaku.id >= 1

            explicit = DouyinAccount(id=999, platform="douyin", status="active")
            session.add(explicit)
            session.commit()
            assert explicit.id == 999
    finally:
        engine.dispose()


@pytest.mark.integration
def test_id_listeners_reserve_explicit_and_auto_ids(db_path):
    from sqlmodel import Session

    from app.models import CommentWatch, DanmakuWatch, MonitorTarget

    engine = init_db(str(db_path))
    try:
        with Session(engine) as session:
            session.add(MonitorTarget(id=77, platform="douyin"))
            session.commit()

            auto = MonitorTarget(platform="douyin")
            session.add(auto)
            session.commit()
            session.refresh(auto)
            assert auto.id == 78

            comment = CommentWatch(id=55, platform="douyin")
            danmaku = DanmakuWatch(id=66, platform="douyin")
            session.add(comment)
            session.add(danmaku)
            session.commit()
            session.refresh(comment)
            session.refresh(danmaku)
            assert comment.id == 55
            assert danmaku.id == 66
        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT id FROM monitoridreservation ORDER BY id")
            ).scalars().all() == [77, 78]
            assert connection.execute(
                text("SELECT MAX(id) FROM commentwatchidreservation")
            ).scalar() == 55
            assert connection.execute(
                text("SELECT MAX(id) FROM danmakuwatchidreservation")
            ).scalar() == 66
    finally:
        engine.dispose()


@pytest.mark.integration
def test_watch_auto_id_reserves_watermark_from_records(db_path):
    from sqlmodel import Session

    from app.models import CommentRecord, CommentWatch

    engine = init_db(str(db_path))
    try:
        with Session(engine) as session:
            session.add(
                CommentRecord(
                    platform="douyin", watch_id=5, aweme_id="a1", comment_id="c1"
                )
            )
            session.commit()

            watch = CommentWatch(platform="douyin")
            session.add(watch)
            session.commit()
            session.refresh(watch)
            assert watch.id == 6
        with engine.connect() as connection:
            reserved = connection.execute(
                text("SELECT id FROM commentwatchidreservation ORDER BY id")
            ).scalars().all()
            assert reserved == [5, 6]
    finally:
        engine.dispose()


@pytest.mark.integration
def test_id_watermarks_reseeded_after_reservation_reset(db_path):
    from sqlmodel import Session

    from app.models import (
        CommentWatch,
        ContentRecord,
        DanmakuWatch,
        DouyinAccount,
        MonitorTarget,
    )

    engine = init_db(str(db_path))
    try:
        with Session(engine) as session:
            session.add(DouyinAccount(platform="douyin", status="active"))
            session.add(MonitorTarget(id=3, platform="douyin"))
            session.add(
                ContentRecord(platform="douyin", target_id=9, aweme_id="a1")
            )
            session.add(CommentWatch(platform="douyin"))
            session.add(DanmakuWatch(platform="douyin"))
            session.commit()
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM accountidreservation"))
            connection.execute(text("DELETE FROM monitoridreservation"))
    finally:
        engine.dispose()

    seeded = init_db(str(db_path))
    try:
        with seeded.connect() as connection:
            account_ids = connection.execute(
                text("SELECT id FROM accountidreservation ORDER BY id")
            ).scalars().all()
            monitor_ids = connection.execute(
                text("SELECT id FROM monitoridreservation ORDER BY id")
            ).scalars().all()
        assert account_ids == [1]
        assert monitor_ids == [9]
    finally:
        seeded.dispose()

    again = init_db(str(db_path))
    try:
        with again.connect() as connection:
            assert connection.execute(
                text("SELECT COUNT(*) FROM accountidreservation")
            ).scalar() == 1
            assert connection.execute(
                text("SELECT COUNT(*) FROM monitoridreservation")
            ).scalar() == 1
    finally:
        again.dispose()


@pytest.mark.integration
def test_auto_migrate_legacy_account_adds_numeric_defaults(db_path):
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE douyinaccount (id INTEGER PRIMARY KEY)")
    conn.execute("INSERT INTO douyinaccount (id) VALUES (1)")
    conn.commit()
    conn.close()

    engine = init_db(str(db_path))
    try:
        with engine.connect() as connection:
            row = connection.execute(
                text("SELECT viewport_w, follower_count FROM douyinaccount WHERE id = 1")
            ).one()
        assert tuple(row) == (1280, 0)
    finally:
        engine.dispose()


@pytest.mark.integration
def test_auto_migrate_without_tables_is_noop():
    from sqlalchemy import create_engine

    from app.db import _auto_migrate

    engine = create_engine("sqlite://")
    try:
        _auto_migrate(engine)
        assert inspect(engine).get_table_names() == []
    finally:
        engine.dispose()


@pytest.mark.integration
def test_init_db_memory_database_skips_wal():
    engine = init_db(":memory:")
    try:
        with engine.connect() as connection:
            mode = connection.execute(text("PRAGMA journal_mode")).scalar()
        assert str(mode).lower() == "memory"
    finally:
        engine.dispose()


@pytest.mark.integration
def test_init_db_survives_pragma_failure(db_path, monkeypatch):
    import sqlite3.dbapi2

    class _BoomCursor:
        def __init__(self, real):
            self._real = real

        def execute(self, statement, *args, **kwargs):
            if "busy_timeout" in str(statement):
                raise sqlite3.OperationalError("pragma failed")
            return self._real.execute(statement, *args, **kwargs)

        def close(self):
            self._real.close()

        def __getattr__(self, name):
            return getattr(self._real, name)

    class _BoomConnection(sqlite3.Connection):
        def cursor(self, *args, **kwargs):
            return _BoomCursor(super().cursor(*args, **kwargs))

    real_connect = sqlite3.connect

    def connect(*args, **kwargs):
        kwargs.setdefault("factory", _BoomConnection)
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", connect)
    monkeypatch.setattr(sqlite3.dbapi2, "connect", connect)
    engine = init_db(str(db_path))
    try:
        with engine.connect() as connection:
            assert connection.execute(text("SELECT 1")).scalar() == 1
    finally:
        engine.dispose()


@pytest.mark.integration
def test_init_db_migrates_legacy_schedule_schema(db_path):
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE publishtask ("
        "id INTEGER PRIMARY KEY, scheduled_at TEXT, status TEXT, "
        "next_allowed_at TEXT, blocked_reason TEXT, error TEXT)"
    )
    conn.execute(
        "INSERT INTO publishtask (id, scheduled_at, status) "
        "VALUES (1, '2024-01-01T00:00:00', 'pending')"
    )
    conn.execute(
        "INSERT INTO publishtask (id, scheduled_at, status, next_allowed_at) "
        "VALUES (2, '2024-01-02T00:00:00', 'pending', '2024-01-03T00:00:00')"
    )
    conn.commit()
    conn.close()

    engine = init_db(str(db_path))
    try:
        columns = {c["name"] for c in inspect(engine).get_columns("publishtask")}
        assert {"scheduled_at_is_utc", "platform"} <= columns
        with engine.connect() as connection:
            rows = {
                row.id: row
                for row in connection.execute(
                    text(
                        "SELECT id, scheduled_at_is_utc, status, error "
                        "FROM publishtask ORDER BY id"
                    )
                )
            }
    finally:
        engine.dispose()

    assert rows[1].scheduled_at_is_utc == 0
    assert rows[1].status == "draft"
    assert "旧预约未记录时区" in (rows[1].error or "")
    assert rows[2].scheduled_at_is_utc == 1
