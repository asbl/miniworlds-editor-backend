"""Regressionstests für SQLite-Tuning, Batch-Queries und Lock-Scope."""
from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import contextmanager

from sqlalchemy import event

from app.backups import create_backup
from app.config import Settings
from app.main import _is_gallery_import
from app.migrations import migrate
from app.models import (
    MediaAsset,
    Project,
    Save,
    Submission,
    SubmissionVersion,
    Task,
    TaskAssignment,
    User,
)
from app.services import compute_used_bytes

from .conftest import create_project


@contextmanager
def _select_counter(engine):
    calls = {"selects": 0}

    def before(_conn, _cursor, statement, _params, _context, _executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            calls["selects"] += 1

    event.listen(engine, "before_cursor_execute", before)
    try:
        yield calls
    finally:
        event.remove(engine, "before_cursor_execute", before)


def test_sqlite_uses_wal_and_busy_timeout(app):
    with app.state.engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"
        assert conn.exec_driver_sql("PRAGMA busy_timeout").scalar() == 5000
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1


def test_migration_restores_missing_indexes(app, settings):
    names = [f"ix_{table}_{column}" for table, column in (
        ("projects", "course_id"), ("projects", "workspace_id"), ("projects", "teacher_id"),
        ("tasks", "course_id"), ("tasks", "teacher_id"),
        ("task_items", "task_id"), ("task_assignments", "task_id"), ("task_assignments", "project_id"),
        ("submissions", "project_id"), ("submission_versions", "submission_id"),
        ("gallery_entries", "status"), ("public_tasks", "status"), ("audit_log", "teacher_id"),
    )]
    with app.state.engine.begin() as conn:
        for name in names:
            conn.exec_driver_sql(f"DROP INDEX IF EXISTS {name}")
    migrate(app.state.engine)
    with sqlite3.connect(settings.database_url.removeprefix("sqlite:///")) as db:
        present = {row[1] for table in ("projects", "tasks", "task_items", "task_assignments", "submissions",
                                        "submission_versions", "gallery_entries", "public_tasks", "audit_log")
                   for row in db.execute(f"PRAGMA index_list({table})")}
    assert set(names).issubset(present)


def test_used_bytes_does_not_query_once_per_submission(app):
    with app.state.SessionLocal() as db:
        teacher = db.query(User).filter_by(role="admin").one()
        p = Project(teacher_id=teacher.id, code_hash="test", code_enc="enc", title="Quota")
        db.add(p)
        db.flush()
        db.add(Save(project_id=p.id, payload=b"{}", size_bytes=2))
        db.add(MediaAsset(project_id=p.id, stored_name="1.png", orig_name="a.png", mime="image/png", size_bytes=5))
        for index in range(6):
            task = Task(teacher_id=teacher.id, title=f"Aufgabe {index}")
            db.add(task)
            db.flush()
            a = TaskAssignment(task_id=task.id, project_id=p.id)
            db.add(a)
            db.flush()
            sub = Submission(assignment_id=a.id, project_id=p.id)
            db.add(sub)
            db.flush()
            db.add(SubmissionVersion(submission_id=sub.id, version=1, payload=b"payload"))
        db.commit()
        pid = p.id

    with app.state.SessionLocal() as db:
        p = db.get(Project, pid)
        with _select_counter(app.state.engine) as calls:
            assert compute_used_bytes(db, p) == 2 + 5 + 6 * len(b"payload")
    # Konstant viele Queries: Saves, Medien, Abgabe-IDs und rangierte Versionen.
    assert calls["selects"] <= 4


def test_duplicate_submission_versions_are_counted_once(app):
    with app.state.SessionLocal() as db:
        teacher = db.query(User).filter_by(role="admin").one()
        p = Project(teacher_id=teacher.id, code_hash="dup", code_enc="enc")
        db.add(p)
        db.flush()
        task = Task(teacher_id=teacher.id, title="Aufgabe")
        db.add(task)
        db.flush()
        a = TaskAssignment(task_id=task.id, project_id=p.id)
        db.add(a)
        db.flush()
        sub = Submission(assignment_id=a.id, project_id=p.id)
        db.add(sub)
        db.flush()
        # Alte Daten können zwei Zeilen mit gleicher Versionsnummer enthalten.
        db.add(SubmissionVersion(submission_id=sub.id, version=1, payload=b"AAA"))
        db.add(SubmissionVersion(submission_id=sub.id, version=1, payload=b"BBB"))
        db.commit()
        project = db.get(Project, p.id)
        assert compute_used_bytes(db, project) == len(b"BBB")


def test_project_list_query_count_is_independent_of_project_count(client, teacher_csrf, app):
    create_project(client, teacher_csrf, count=2)
    with _select_counter(app.state.engine) as few:
        assert len(client.get("/api/teacher/projects").json()["projects"]) == 2
    create_project(client, teacher_csrf, count=8)
    with _select_counter(app.state.engine) as many:
        assert len(client.get("/api/teacher/projects").json()["projects"]) == 10
    assert many["selects"] - few["selects"] <= 5


def test_gallery_import_uses_separate_lock():
    assert _is_gallery_import("/api/teacher/gallery-entries", "POST")
    assert _is_gallery_import("/api/teacher/gallery-entries/", "POST")
    assert _is_gallery_import("/api/teacher/gallery-entries/from-catalog", "POST")
    assert _is_gallery_import("/api/teacher/gallery-entries/12/refresh", "POST")
    assert _is_gallery_import("/api/teacher/gallery-entries/12/refresh/", "POST")
    assert not _is_gallery_import("/api/teacher/gallery-entries/12/refresh", "GET")
    assert not _is_gallery_import("/api/teacher/projects", "POST")
    assert not _is_gallery_import("/api/teacher/gallery-entries/12", "DELETE")


def test_import_lock_actually_serializes(tmp_path):
    from app.routes.gallery_entries_api import _import_lock

    settings = Settings(secret_key="test", git_root=str(tmp_path / "git"))
    entered, proceed = threading.Event(), threading.Event()
    finished = []

    def first():
        with _import_lock(settings):
            entered.set()
            assert proceed.wait(3)

    def second():
        assert entered.wait(3)
        with _import_lock(settings):
            finished.append(True)

    t1 = threading.Thread(target=first)
    t2 = threading.Thread(target=second)
    t1.start()
    assert entered.wait(3)
    t2.start()
    time.sleep(0.1)
    assert not finished, "Der zweite Import muss auf den ersten warten"
    proceed.set()
    t1.join(3)
    t2.join(3)
    assert finished == [True]


def test_backup_hashing_happens_outside_the_storage_lock(app, settings, tmp_path, monkeypatch):
    import app.backups as backups

    state = {"locked": False, "lock_entered": False, "hashed_while_locked": False, "hashed_after_unlock": False}
    original_digest = backups._file_digest

    @contextmanager
    def tracking_lock(*_args, **_kwargs):
        state["locked"] = state["lock_entered"] = True
        try:
            yield
        finally:
            state["locked"] = False

    def tracking_digest(path):
        if state["locked"]:
            state["hashed_while_locked"] = True
        elif state["lock_entered"]:
            state["hashed_after_unlock"] = True
        return original_digest(path)

    monkeypatch.setattr(backups, "storage_lock", tracking_lock)
    monkeypatch.setattr(backups, "_file_digest", tracking_digest)
    archive = create_backup(settings, tmp_path / "backups")
    assert archive.is_file()
    assert state["lock_entered"]
    assert not state["hashed_while_locked"]
    assert state["hashed_after_unlock"]


def test_upload_endpoints_run_outside_the_event_loop():
    import inspect

    from app.routes.gallery_entries_api import upload_cover
    from app.routes.play_api import upload_media

    assert not inspect.iscoroutinefunction(upload_media)
    assert not inspect.iscoroutinefunction(upload_cover)
