"""数据库初始化与会话。含 SQLite 轻量自动迁移(为已有表补缺失列)。"""
from __future__ import annotations

from itertools import chain
import logging

from sqlalchemy import event, func, inspect, select, text
from sqlmodel import SQLModel, Session, create_engine

from .models import (AccountIdReservation, DouyinAccount, ContentRecord,
                     MonitorIdReservation, MonitorTarget, CommentWatch,
                     CommentRecord, CommentWatchIdReservation,
                     CommentWatchWorkCursor, DanmakuWatch,
                     DanmakuRecord, DanmakuWatchIdReservation,
                     GrowthWatchIdReservation, WorkGrowthWatch,
                     WorkMetricSnapshot, FeedTaskIdReservation,
                     FeedCollectionTask, FeedDiscovery)

_engine = None


@event.listens_for(Session, "after_flush")
def _track_account_changes(session, _context):
    """只记录影响选择器的变化；不在刷新统计数字时反复通知所有窗口。"""
    for account in chain(session.new, session.dirty, session.deleted):
        if not isinstance(account, DouyinAccount):
            continue
        fields = inspect(account).attrs
        if (account in session.new or account in session.deleted or
                any(fields[name].history.has_changes() for name in (
                    "status", "account_role", "login_revision", "alias", "nickname",
                    "xhs_read_expired", "xhs_creator_expired",
                    "group_name", "storage_state", "creator_storage_state", "cookie"))):
            session.info.setdefault("changed_accounts", set()).add(account.id)


@event.listens_for(Session, "after_commit")
def _broadcast_account_changes(session):
    if session.in_nested_transaction():
        return
    ids = session.info.pop("changed_accounts", None)
    if ids:
        # 仅发送失效通知，客户端重新读取已提交的权限与状态，不广播凭据。
        try:
            from app.progress_hub import progress_hub
            progress_hub.emit_event("matrix.account_updated", {"action": "sync", "account_ids": list(ids)})
        except Exception:
            logging.getLogger(__name__).exception("账号已提交，刷新通知发送失败")


@event.listens_for(Session, "after_rollback")
def _discard_account_changes(session):
    if not session.in_nested_transaction():
        session.info.pop("changed_accounts", None)


@event.listens_for(DouyinAccount, "before_insert")
def _reserve_account_id(_mapper, connection, account):
    """Allocate inside the account transaction, never from a deleted row ID."""
    table = AccountIdReservation.__table__
    if account.id is None:
        result = connection.execute(table.insert().values())
        account.id = int(result.inserted_primary_key[0])
    else:
        # Explicit IDs are used by imports/fixtures. Keep subsequent automatic
        # allocations above them as well. SQLite serializes these writes.
        connection.execute(table.insert().prefix_with("OR IGNORE").values(id=account.id))


@event.listens_for(MonitorTarget, "before_insert")
def _reserve_monitor_id(_mapper, connection, target):
    table = MonitorIdReservation.__table__
    if target.id is None:
        # Cover legacy databases and orphaned records as well as live tasks.
        # Reserve inside this transaction so bulk inserts get distinct IDs.
        highest = max(int(connection.execute(select(func.max(column))).scalar() or 0)
                      for column in (MonitorTarget.id, ContentRecord.target_id))
        if highest:
            connection.execute(table.insert().prefix_with("OR IGNORE").values(id=highest))
        result = connection.execute(table.insert().values())
        target.id = int(result.inserted_primary_key[0])
    else:
        connection.execute(table.insert().prefix_with("OR IGNORE").values(id=target.id))


_WATCH_ID_TABLES = {
    CommentWatch: (CommentRecord, CommentWatchIdReservation),
    DanmakuWatch: (DanmakuRecord, DanmakuWatchIdReservation),
    WorkGrowthWatch: (WorkMetricSnapshot, GrowthWatchIdReservation),
}


def _reserve_watch_watermark(connection, model):
    record, reservation = _WATCH_ID_TABLES[model]
    highest = max(int(connection.execute(select(func.max(column))).scalar() or 0)
                  for column in (model.id, record.watch_id))
    if highest > 0:
        connection.execute(reservation.__table__.insert().prefix_with("OR IGNORE").values(id=highest))


@event.listens_for(CommentWatch, "before_insert")
@event.listens_for(DanmakuWatch, "before_insert")
@event.listens_for(WorkGrowthWatch, "before_insert")
def _reserve_watch_id(mapper, connection, watch):
    table = _WATCH_ID_TABLES[mapper.class_][1].__table__
    if watch.id is None:
        _reserve_watch_watermark(connection, mapper.class_)
        result = connection.execute(table.insert().values())
        watch.id = int(result.inserted_primary_key[0])
    else:
        connection.execute(table.insert().prefix_with("OR IGNORE").values(id=watch.id))


@event.listens_for(FeedCollectionTask, "before_insert")
def _reserve_feed_task_id(_mapper, connection, task):
    table = FeedTaskIdReservation.__table__
    if task.id is None:
        highest = max(int(connection.execute(select(func.max(column))).scalar() or 0)
                      for column in (FeedCollectionTask.id, FeedDiscovery.task_id))
        if highest > 0:
            connection.execute(table.insert().prefix_with("OR IGNORE").values(id=highest))
        result = connection.execute(table.insert().values())
        task.id = int(result.inserted_primary_key[0])
    else:
        connection.execute(table.insert().prefix_with("OR IGNORE").values(id=task.id))


def _seed_feed_task_id_watermark(engine):
    with engine.begin() as connection:
        if connection.execute(select(FeedTaskIdReservation.id).limit(1)).first() is not None:
            return
        highest = max(int(connection.execute(select(func.max(column))).scalar() or 0)
                      for column in (FeedCollectionTask.id, FeedDiscovery.task_id))
        if highest > 0:
            connection.execute(FeedTaskIdReservation.__table__.insert()
                               .prefix_with("OR IGNORE").values(id=highest))


def _seed_watch_id_watermarks(engine):
    with engine.begin() as connection:
        for model, (_, reservation) in _WATCH_ID_TABLES.items():
            if connection.execute(select(reservation.id).limit(1)).first() is None:
                _reserve_watch_watermark(connection, model)


def _seed_account_id_watermark(engine):
    """Additive migration: also reserve IDs left in orphaned historical rows."""
    highest = 0
    with engine.begin() as connection:
        if connection.execute(select(AccountIdReservation.id).limit(1)).first() is not None:
            # Once seeded, every ORM insert reserves its ID transactionally.
            # Avoid scanning large historical tables on every service restart.
            return
        for table in SQLModel.metadata.tables.values():
            column = (table.c.id if table.name == DouyinAccount.__tablename__
                      else table.c.get("account_id"))
            if column is not None:
                highest = max(highest, int(connection.execute(
                    select(func.max(column))).scalar() or 0))
        if highest:
            connection.execute(AccountIdReservation.__table__.insert()
                               .prefix_with("OR IGNORE").values(id=highest))


def _seed_monitor_id_watermark(engine):
    """Reserve legacy IDs before a user can delete an existing task."""
    with engine.begin() as connection:
        if connection.execute(select(MonitorIdReservation.id).limit(1)).first() is not None:
            return
        highest = max(int(connection.execute(select(func.max(column))).scalar() or 0)
                      for column in (MonitorTarget.id, ContentRecord.target_id))
        if highest:
            connection.execute(MonitorIdReservation.__table__.insert()
                               .prefix_with("OR IGNORE").values(id=highest))


def _auto_migrate(engine):
    """为已存在的表补上模型里新增的列和索引(SQLite 友好)。"""
    insp = inspect(engine)
    for table in SQLModel.metadata.tables.values():
        if not insp.has_table(table.name):
            continue
        existing = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name in existing:
                continue
            coltype = col.type.compile(engine.dialect)
            ddl = f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {coltype}'
            # 模型若给了标量默认值,作为 SQL DEFAULT 写入 —— SQLite 会用它回填已有行,
            # 避免新列在旧数据上为 NULL(例如 platform 列需回填为 'douyin')。
            scalar = (getattr(col.default, "arg", None)
                      if col.default is not None and getattr(col.default, "is_scalar", False)
                      else None)
            if table.name == "publishtask" and col.name == "scheduled_at_is_utc":
                # A crash between ADD COLUMN and data migration must not label
                # old local-time values as UTC. New ORM rows explicitly use True.
                ddl += " DEFAULT 0"
            elif isinstance(scalar, bool):
                ddl += f" DEFAULT {1 if scalar else 0}"
            elif isinstance(scalar, str):
                ddl += " DEFAULT '" + scalar.replace("'", "''") + "'"
            elif isinstance(scalar, (int, float)):
                ddl += f" DEFAULT {scalar}"
            elif not col.nullable:
                ddl += " DEFAULT ''"
            with engine.begin() as conn:
                conn.execute(text(ddl))
        # create_all() skips an existing table together with indexes added in a
        # later release. Create named model indexes explicitly so upgraded
        # installations receive the same query plan as fresh installations.
        existing_indexes = {
            item["name"] for item in inspect(engine).get_indexes(table.name)
            if item.get("name")
        }
        for index in table.indexes:
            if index.name and index.name not in existing_indexes:
                index.create(bind=engine, checkfirst=True)
                existing_indexes.add(index.name)


def init_db(db_path: str):
    global _engine
    _engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False, "timeout": 15.0},
    )

    @event.listens_for(_engine, "connect")
    def _configure_sqlite(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA busy_timeout=10000")
            if str(db_path or "") != ":memory:":
                cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute("PRAGMA temp_store=MEMORY")
        except Exception:
            pass
        finally:
            cursor.close()
    inspector = inspect(_engine)
    legacy_schedules = inspector.has_table("publishtask") and (
        "scheduled_at_is_utc" not in {
            column["name"] for column in inspector.get_columns("publishtask")})
    SQLModel.metadata.create_all(_engine)
    _auto_migrate(_engine)
    with _engine.begin() as connection:
        connection.execute(text("""
            UPDATE publishtask SET scheduled_at_is_utc = 1
            WHERE scheduled_at IS NULL AND COALESCE(scheduled_at_is_utc, 0) = 0
        """))
        # Existing user-entered dates had no zone; risk deferrals were already
        # UTC. Preserve the raw date and request confirmation rather than
        # shifting a pending publication into the past during an upgrade.
        if legacy_schedules:
            connection.execute(text("""
                UPDATE publishtask SET scheduled_at_is_utc = 1
                WHERE next_allowed_at IS NOT NULL
                   OR COALESCE(blocked_reason, '') != ''
                   OR COALESCE(error, '') LIKE '服务重启%'
            """))
        # Repeat the conservative hold on startup so a previously interrupted
        # migration completes before any scheduler can consume legacy dates.
        connection.execute(text("""
            UPDATE publishtask SET status = 'draft',
                error = '旧预约未记录时区，请编辑并确认发布时间后再入队'
            WHERE COALESCE(scheduled_at_is_utc, 0) = 0
              AND scheduled_at IS NOT NULL AND status = 'pending'
        """))
    _seed_account_id_watermark(_engine)
    _seed_monitor_id_watermark(_engine)
    _seed_watch_id_watermarks(_engine)
    _seed_feed_task_id_watermark(_engine)
    return _engine


def get_session() -> Session:
    assert _engine is not None, "init_db() 未调用"
    return Session(_engine)
