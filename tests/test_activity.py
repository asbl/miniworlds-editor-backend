from __future__ import annotations

import os
import shutil
import subprocess
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.gitstore import ACTIVITY_TZ, GitError, ensure_repo, repo_dir

from .conftest import auth, create_project, make_teacher, student_token

requires_git = pytest.mark.skipif(shutil.which("git") is None, reason="git nicht installiert")


def _save(client, token, source, message=None):
    body = {"source": source, "db": None, "base_revision": client.get("/api/play/project", headers=auth(token)).json()["revision"]}
    if message is not None:
        body["message"] = message
    r = client.put("/api/play/save", json=body, headers=auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def _activity(client, pid, csrf, **params):
    query = "&".join(f"{key}={value}" for key, value in params.items())
    r = client.get(f"/api/teacher/projects/{pid}/activity" + (f"?{query}" if query else ""),
                   headers={"X-CSRF-Token": csrf})
    assert r.status_code == 200, r.text
    return r.json()


def _key(client, csrf, scopes):
    expires = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    r = client.post("/api/teacher/api-keys", json={"name": "Aktivität", "scopes": scopes, "expires_at": expires},
                    headers={"X-CSRF-Token": csrf})
    assert r.status_code == 200, r.text
    return r.json()["token"]


@requires_git
def test_activity_counts_saves_per_day(client, teacher_csrf):
    p = create_project(client, teacher_csrf)[0]
    token = student_token(client, p["code"])
    _save(client, token, "a = 1", "Erste Version")
    _save(client, token, "a = 2", "Zweite Version")
    _save(client, token, "a = 2", "unverändert")  # gleicher Stand: kein Commit

    data = _activity(client, p["id"], teacher_csrf)
    today = datetime.now(ACTIVITY_TZ).date().isoformat()
    assert data["project_id"] == p["id"] and data["window_days"] == 365
    assert data["available"] is True
    assert data["commits"] == 2 and data["active_days"] == 1
    assert [day["date"] for day in data["days"]] == [today]
    assert data["days"][0]["commits"] == 2
    assert data["added"] >= 2 and data["removed"] >= 1
    assert data["first_date"] == data["last_date"] == today


@requires_git
def test_activity_without_history_is_empty(client, teacher_csrf):
    p = create_project(client, teacher_csrf)[0]
    data = _activity(client, p["id"], teacher_csrf)
    assert data["days"] == [] and data["commits"] == 0 and data["active_days"] == 0
    assert data["added"] == 0 and data["removed"] == 0
    assert data["first_date"] is None and data["last_date"] is None


@requires_git
def test_activity_window_leaves_out_older_days(client, teacher_csrf, settings):
    p = create_project(client, teacher_csrf)[0]
    token = student_token(client, p["code"])
    _save(client, token, "a = 1", "Alte Version")
    # Den einzigen Commit 300 Tage zurückdatieren: er liegt außerhalb eines kurzen Fensters.
    old = (datetime.now(timezone.utc) - timedelta(days=300)).isoformat()
    subprocess.run(["git", "-C", str(repo_dir(settings, p["id"])), "commit", "--amend", "--no-edit", "--date", old],
                   check=True, capture_output=True,
                   env={**os.environ, "GIT_COMMITTER_DATE": old})
    assert _activity(client, p["id"], teacher_csrf, days=30)["commits"] == 0
    assert _activity(client, p["id"], teacher_csrf, days=365)["commits"] == 1


@requires_git
def test_activity_counts_every_day_despite_out_of_order_dates(client, teacher_csrf, settings):
    """Ein alter Commit mitten im Verlauf darf den Durchlauf nicht abschneiden."""
    p = create_project(client, teacher_csrf)[0]
    token = student_token(client, p["code"])
    _save(client, token, "a = 1", "Erste Version")
    repo = repo_dir(settings, p["id"])
    # Verlauf von neu nach alt: heute, vor 400 Tagen, vor 5 Tagen. Eine Abfrage, die beim
    # ersten älteren Commit abbricht, würde den heutigen Stand dahinter übersehen.
    for age, source in ((400, "b = 2"), (5, "c = 3")):
        stamp = (datetime.now(timezone.utc) - timedelta(days=age)).isoformat()
        (repo / "main.py").write_text(source, encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", f"vor {age} Tagen"], check=True,
                       capture_output=True, env={**os.environ, "GIT_AUTHOR_DATE": stamp,
                                                 "GIT_COMMITTER_DATE": stamp})
    data = _activity(client, p["id"], teacher_csrf)
    assert data["commits"] == 2, data  # heute + vor 5 Tagen; der 400-Tage-Stand liegt außerhalb
    assert data["active_days"] == 2


def test_activity_is_limited_to_the_own_project(client, client2, teacher_csrf):
    p = create_project(client, teacher_csrf)[0]
    other = make_teacher(client2, email="kollege@schule.de")
    assert client2.get(f"/api/teacher/projects/{p['id']}/activity", headers={"X-CSRF-Token": other}).status_code == 404


def test_activity_requires_a_login(app):
    with TestClient(app) as anonymous:
        assert anonymous.get("/api/teacher/projects/1/activity").status_code == 401


def test_activity_window_is_validated(client, teacher_csrf):
    p = create_project(client, teacher_csrf)[0]
    for days in (0, 6, 731):
        r = client.get(f"/api/teacher/projects/{p['id']}/activity?days={days}", headers={"X-CSRF-Token": teacher_csrf})
        assert r.status_code == 422, days


@requires_git
def test_activity_is_readable_with_read_scope(client, client2, teacher_csrf):
    p = create_project(client, teacher_csrf)[0]
    token = student_token(client, p["code"])
    _save(client, token, "print('hallo')", "Erste Version")

    reader = _key(client, teacher_csrf, ["read"])
    answered = client2.get(f"/api/teacher/projects/{p['id']}/activity", headers={"Authorization": f"Bearer {reader}"})
    assert answered.status_code == 200, answered.text
    assert answered.json()["commits"] == 1

    # Werkzeuge ohne Lesebereich sehen die Arbeitstage nicht.
    writer = _key(client, teacher_csrf, ["projects"])
    assert client2.get(f"/api/teacher/projects/{p['id']}/activity",
                       headers={"Authorization": f"Bearer {writer}"}).status_code == 403


@requires_git
def test_activity_falls_back_when_git_lacks_the_window_filter(client, teacher_csrf, monkeypatch):
    """Ohne ``--since-as-filter`` (git < 2.37) zählt der Python-Filter das Fenster."""
    p = create_project(client, teacher_csrf)[0]
    token = student_token(client, p["code"])
    _save(client, token, "a = 1", "Erste Version")

    from app import gitstore
    original, calls = gitstore._git, []

    def old_git(repo, *args, timeout=30):
        calls.append(args)
        if any(str(arg).startswith("--since-as-filter") for arg in args):
            return subprocess.CompletedProcess(args, 129, b"", b"error: unknown option `since-as-filter'")
        return original(repo, *args, timeout=timeout)

    monkeypatch.setattr("app.gitstore._git", old_git)
    data = _activity(client, p["id"], teacher_csrf)
    assert data["commits"] == 1
    assert len(calls) == 2  # erst mit Filter, dann der volle Verlauf


@requires_git
def test_activity_stays_empty_when_git_breaks(client, teacher_csrf, monkeypatch):
    """Ein fehlgeschlagenes git darf das Dashboard nicht mit 500 beantworten."""
    p = create_project(client, teacher_csrf)[0]
    token = student_token(client, p["code"])
    _save(client, token, "a = 1", "Erste Version")

    def broken(*args, **kwargs):
        raise GitError("git log wurde nach 30s abgebrochen")

    monkeypatch.setattr("app.gitstore._git", broken)
    data = _activity(client, p["id"], teacher_csrf)
    assert data["commits"] == 0 and data["days"] == [] and data["last_date"] is None
    assert data["available"] is False  # nicht "nichts gespeichert", sondern "nicht lesbar"


@requires_git
def test_activity_day_belongs_to_berlin_not_utc(client, teacher_csrf, settings):
    """23:30 UTC ist in Berlin schon der nächste Tag — unabhängig von der Jahreszeit."""
    p = create_project(client, teacher_csrf)[0]
    token = student_token(client, p["code"])
    _save(client, token, "a = 1", "Erste Version")
    repo = repo_dir(settings, p["id"])
    stamp = (datetime.now(timezone.utc) - timedelta(days=30)).replace(hour=23, minute=30, second=0, microsecond=0)
    (repo / "main.py").write_text("b = 2", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "Nachtrag"], check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_DATE": stamp.isoformat(), "GIT_COMMITTER_DATE": stamp.isoformat()})

    days = [day["date"] for day in _activity(client, p["id"], teacher_csrf)["days"]]
    assert datetime.fromtimestamp(stamp.timestamp(), ACTIVITY_TZ).date().isoformat() in days
    assert stamp.date().isoformat() not in days  # das UTC-Datum darf nicht erscheinen


@requires_git
def test_activity_ignores_binary_renames_empty_and_merge_commits(client, teacher_csrf, settings):
    """Binärdateien, Umbenennungen, leere und Merge-Commits dürfen die Zeilenzahlen nicht verfälschen."""
    p = create_project(client, teacher_csrf)[0]
    repo = ensure_repo(settings, p["id"])

    def git(*args, env=None):
        result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                                env={**os.environ, **(env or {})})
        assert result.returncode == 0, result.stderr.decode()

    (repo / "main.py").write_text("a = 1\nb = 2\n", encoding="utf-8")
    git("add", "-A"); git("commit", "-q", "-m", "Wurzel")                      # +2 Zeilen
    (repo / "img.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(32))
    git("add", "-A"); git("commit", "-q", "-m", "Bild")                        # binär: keine Zeilen
    git("mv", "main.py", "code.py"); git("commit", "-q", "-m", "Umbenannt")    # 0/0
    git("commit", "-q", "--allow-empty", "-m", "Leer")                         # keine Änderung
    git("checkout", "-q", "-b", "nebenweg")
    (repo / "code.py").write_text("a = 1\nb = 2\nc = 3\n", encoding="utf-8")
    git("add", "-A"); git("commit", "-q", "-m", "Zweig")                       # +1 Zeile
    git("checkout", "-q", "-"); git("merge", "-q", "--no-ff", "nebenweg", "-m", "Zusammenführen")

    data = _activity(client, p["id"], teacher_csrf)
    assert data["available"] is True
    assert data["commits"] == 6
    assert data["added"] == 3 and data["removed"] == 0
