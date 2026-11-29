from __future__ import annotations

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker


class Base(DeclarativeBase):
    pass


def make_engine(database_url: str) -> Engine:
    connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
    engine = create_engine(database_url, connect_args=connect_args)
    if database_url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _record):  # noqa: ANN001
            cur = dbapi_conn.cursor()
            try:
                # Warten auf die Sperre statt sofort mit "database is locked" zu scheitern.
                cur.execute("PRAGMA busy_timeout=5000")
                cur.execute("PRAGMA foreign_keys=ON")
                # WAL: Leser blockieren Schreiber nicht und umgekehrt. Das ist bei
                # mehreren Uvicorn-Workern und den lesenden API-Keys wichtig.
                # Bei :memory: bleibt der Modus "memory" — harmlos.
                cur.execute("PRAGMA journal_mode=WAL")
            finally:
                cur.close()

    return engine


def make_session_factory(engine: Engine):
    return sessionmaker(bind=engine, expire_on_commit=False)
