from __future__ import annotations

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker


class Base(DeclarativeBase):
    pass


def make_engine(database_url: str) -> Engine:
    sqlite = database_url.startswith("sqlite")
    connect_args = {"check_same_thread": False} if sqlite else {}
    options = {}
    if sqlite and ":memory:" not in database_url and database_url not in {"sqlite://", "sqlite:///"}:
        # Eine Klasse speichert gleichzeitig, und eine Anfrage hält ihre Verbindung
        # auch während des git-Commits. Der Standard-Pool (5 + 10) läuft dabei voll.
        options.update(pool_size=10, max_overflow=20, pool_timeout=30)
    engine = create_engine(database_url, connect_args=connect_args, **options)
    if sqlite:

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
                # NORMAL: fsync nur beim Checkpoint statt bei jedem Commit. Mit WAL
                # bleibt die Datenbank bei einem Absturz des Prozesses konsistent;
                # verloren gehen kann nur der letzte Commit bei Stromausfall — und
                # der aktuelle Stand liegt zusätzlich im git-Verlauf des Projekts.
                cur.execute("PRAGMA synchronous=NORMAL")
            finally:
                cur.close()

    return engine


def make_session_factory(engine: Engine):
    return sessionmaker(bind=engine, expire_on_commit=False)
