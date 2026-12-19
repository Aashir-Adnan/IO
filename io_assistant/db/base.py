from __future__ import annotations

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker


class Base(DeclarativeBase):
    pass


def make_engine(database_url: str):
    """Postgres stores timestamptz in UTC; each connection is told the user's
    zone (resolve/dates.local_tz) so rows come back as local wall time."""
    eng = create_engine(database_url, future=True)

    @event.listens_for(eng, "connect")
    def _set_zone(dbapi_conn, _record):
        from io_assistant.resolve.dates import local_tz_name

        name = local_tz_name()
        if name:
            cur = dbapi_conn.cursor()
            cur.execute("SELECT set_config('TimeZone', %s, false)", (name,))
            cur.close()
            dbapi_conn.commit()

    return eng


def make_session_factory(engine_or_connection):
    return sessionmaker(
        bind=engine_or_connection,
        autoflush=False,
        expire_on_commit=False,
        future=True,
    )


SessionLocal = sessionmaker(autoflush=False, expire_on_commit=False, future=True)
