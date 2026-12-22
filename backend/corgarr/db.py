from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import StaticPool


class Base(DeclarativeBase):
    pass


SessionLocal = sessionmaker(autoflush=False, expire_on_commit=False)


def init_engine(url: str):
    kwargs = {}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
        if ":memory:" in url:
            kwargs["poolclass"] = StaticPool
    engine = create_engine(url, **kwargs)
    if url.startswith("sqlite") and ":memory:" not in url:
        @event.listens_for(engine, "connect")
        def _wal(connection, _record):  # pages can be read while a job writes
            connection.execute("PRAGMA journal_mode=WAL")

    SessionLocal.configure(bind=engine)
    from . import models  # noqa: F401  registers tables

    Base.metadata.create_all(engine)
    _add_missing_columns(engine)
    _upgrade_monitoring(engine)
    return engine


def _upgrade_monitoring(engine) -> None:
    """The series switch used to be a summary of its issues; now nothing is searched while it is off.

    Series from before keep doing what they did: one with ticked issues is switched on.
    """
    with engine.begin() as connection:
        connection.execute(text(
            "UPDATE series SET monitor_new = monitored, monitored = CASE WHEN monitored OR EXISTS "
            "(SELECT 1 FROM issues WHERE issues.series_id = series.id AND issues.monitored) THEN 1 ELSE 0 END "
            "WHERE monitor_new IS NULL"))


def _add_missing_columns(engine) -> None:
    """Add columns a newer version introduced to tables an older one made. create_all does not.

    Only columns that may be empty are added, so existing rows stay valid.
    """
    inspector = inspect(engine)
    with engine.begin() as connection:
        for table in Base.metadata.sorted_tables:
            present = {c["name"] for c in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name not in present and column.nullable:
                    kind = column.type.compile(engine.dialect)
                    connection.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {kind}'))


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
