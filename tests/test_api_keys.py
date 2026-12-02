from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.api_keys import MAX_KEYS_PER_TEACHER, SCOPES, api_key_prefix, hash_api_key, required_scope
from app.models import ApiKey, AuditLog

from .conftest import create_project, login, make_teacher


def key_headers(token):
    return {"Authorization": f"Bearer {token}"}


def expires_in(days: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


def make_key(client, csrf, *, name="KI Beispiele", scopes=("read", "projects"), days=7):
    r = client.post("/api/teacher/api-keys", json={"name": name, "scopes": list(scopes), "expires_at": expires_in(days)}, headers={"X-CSRF-Token": csrf})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["token"].startswith("mwkey_")
    return body


def test_scopes_are_listed_with_limits(client, teacher_csrf, settings):
    r = client.get("/api/teacher/api-keys/scopes", headers={"X-CSRF-Token": teacher_csrf})
    assert r.status_code == 200, r.text
    assert {s["id"] for s in r.json()["scopes"]} >= {"read", "projects", "tasks"}
    assert r.json()["max_days"] == settings.api_key_max_days


def test_key_reads_and_creates_projects(client, client2, teacher_csrf):
    create_project(client, teacher_csrf, count=2)
    token = make_key(client, teacher_csrf)["token"]

    myself = client2.get("/api/teacher/me", headers=key_headers(token))
    assert myself.status_code == 200
    assert myself.json()["access"] == "key" and myself.json()["scopes"] == ["projects", "read"]
    assert client.get("/api/teacher/me", headers={"X-CSRF-Token": teacher_csrf}).json()["access"] == "session"
    listed = client2.get("/api/teacher/projects", headers=key_headers(token))
    assert listed.status_code == 200 and len(listed.json()["projects"]) == 2

    # Ohne CSRF-Token: ein Schlüssel wird im Header mitgeschickt, nicht vom Browser angehängt.
    r = client2.post("/api/teacher/projects", json={"count": 3}, headers=key_headers(token))
    assert r.status_code == 200, r.text
    assert len(r.json()["projects"]) == 3


def test_missing_scope_is_refused(client, client2, teacher_csrf):
    token = make_key(client, teacher_csrf, scopes=["read"])["token"]
    assert client2.get("/api/teacher/projects", headers=key_headers(token)).status_code == 200
    assert client2.post("/api/teacher/projects", json={"count": 1}, headers=key_headers(token)).status_code == 403
    assert client2.post("/api/teacher/tasks", json={"title": "Aufgabe"}, headers=key_headers(token)).status_code == 403


def test_key_cannot_manage_keys_or_export(client, client2, teacher_csrf):
    # Schlüsselverwaltung und Selbstauskunft verlangen eine Cookie-Sitzung.
    token = make_key(client, teacher_csrf, scopes=["read", "projects", "tasks", "shares"])["token"]
    assert client2.get("/api/teacher/api-keys", headers=key_headers(token)).status_code == 401
    payload = {"name": "x", "scopes": ["read"], "expires_at": expires_in(1)}
    assert client2.post("/api/teacher/api-keys", json=payload, headers=key_headers(token)).status_code == 401
    assert client2.get("/api/teacher/export", headers=key_headers(token)).status_code == 403
    assert client2.get("/api/admin/invites", headers=key_headers(token)).status_code == 403


def test_expiry_is_required_and_limited(client, teacher_csrf, settings):
    payload = {"name": "KI", "scopes": ["read"], "expires_at": expires_in(settings.api_key_max_days + 1)}
    assert client.post("/api/teacher/api-keys", json=payload, headers={"X-CSRF-Token": teacher_csrf}).status_code == 422

    payload["expires_at"] = expires_in(-1)
    assert client.post("/api/teacher/api-keys", json=payload, headers={"X-CSRF-Token": teacher_csrf}).status_code == 422

    payload["expires_at"] = datetime.now(timezone.utc).isoformat()  # ohne Zeitzone
    assert client.post("/api/teacher/api-keys", json=payload, headers={"X-CSRF-Token": teacher_csrf}).status_code == 422

    payload["expires_at"] = None
    assert client.post("/api/teacher/api-keys", json=payload, headers={"X-CSRF-Token": teacher_csrf}).status_code == 422


def test_unknown_scope_and_empty_name_rejected(client, teacher_csrf):
    r = client.post("/api/teacher/api-keys", json={"name": "KI", "scopes": ["alles"], "expires_at": expires_in(3)}, headers={"X-CSRF-Token": teacher_csrf})
    assert r.status_code == 422, r.text
    r = client.post("/api/teacher/api-keys", json={"name": "   ", "scopes": [], "expires_at": expires_in(3)}, headers={"X-CSRF-Token": teacher_csrf})
    assert r.status_code == 422


def test_key_management_needs_session_and_csrf(client, client2, teacher_csrf):
    payload = {"name": "KI", "scopes": ["read"], "expires_at": expires_in(3)}
    assert client.post("/api/teacher/api-keys", json=payload).status_code == 403  # kein CSRF-Token
    assert client2.get("/api/teacher/api-keys").status_code == 401  # nicht angemeldet


def test_expired_key_is_refused(client, client2, app, teacher_csrf, settings):
    token = make_key(client, teacher_csrf)["token"]
    assert client2.get("/api/teacher/me", headers=key_headers(token)).status_code == 200
    with app.state.SessionLocal() as db:
        row = db.query(ApiKey).filter_by(token_hash=hash_api_key(token, settings.secret_key)).one()
        row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    assert client2.get("/api/teacher/me", headers=key_headers(token)).status_code == 401


def test_revoked_key_is_refused(client, client2, teacher_csrf):
    created = make_key(client, teacher_csrf)
    token, kid = created["token"], created["key"]["id"]
    listed = client.get("/api/teacher/api-keys", headers={"X-CSRF-Token": teacher_csrf})
    assert [k["id"] for k in listed.json()["keys"]] == [kid]
    assert listed.json()["keys"][0]["prefix"] == api_key_prefix(token)
    assert listed.json()["keys"][0]["scopes"] == ["projects", "read"]

    assert client.delete(f"/api/teacher/api-keys/{kid}", headers={"X-CSRF-Token": teacher_csrf}).status_code == 200
    assert client.get("/api/teacher/api-keys", headers={"X-CSRF-Token": teacher_csrf}).json()["keys"] == []
    assert client2.get("/api/teacher/me", headers=key_headers(token)).status_code == 401
    assert client.delete(f"/api/teacher/api-keys/{kid}", headers={"X-CSRF-Token": teacher_csrf}).status_code == 404


def test_key_shows_last_use(client, client2, teacher_csrf):
    token = make_key(client, teacher_csrf)["token"]
    assert client2.get("/api/teacher/courses", headers=key_headers(token)).status_code == 200
    listed = client.get("/api/teacher/api-keys", headers={"X-CSRF-Token": teacher_csrf})
    assert listed.json()["keys"][0]["last_used_at"] is not None


def test_keys_belong_to_their_teacher(client, client2):
    csrf_a = make_teacher(client, email="lehrer-a@schule.de")
    create_project(client, csrf_a, count=1)
    csrf_b = make_teacher(client2, email="lehrer-b@schule.de")
    assert client2.get("/api/teacher/api-keys", headers={"X-CSRF-Token": csrf_b}).json()["keys"] == []

    token_b = make_key(client2, csrf_b, scopes=["read"])["token"]
    projects = client2.get("/api/teacher/projects", headers=key_headers(token_b))
    assert projects.status_code == 200 and projects.json()["projects"] == []


def test_admin_revokes_all_keys_of_a_teacher(client, client2, app, teacher_csrf):
    """Der Admin kann die Schlüssel eines Zugangs notfalls zentral widerrufen."""
    from fastapi.testclient import TestClient

    first = make_key(client, teacher_csrf, name="KI A")["token"]
    second = make_key(client, teacher_csrf, name="KI B", scopes=["read"])["token"]
    teacher_id = client.get("/api/teacher/me", headers={"X-CSRF-Token": teacher_csrf}).json()["id"]

    admin = login(client2, "admin@schule.de", "adminpw123", "admin")
    listed = client2.get(f"/api/admin/teachers/{teacher_id}/api-keys", headers={"X-CSRF-Token": admin})
    assert listed.status_code == 200, listed.text
    assert sorted(k["name"] for k in listed.json()["keys"]) == ["KI A", "KI B"]
    assert not any("token" in k for k in listed.json()["keys"])
    assert client2.get("/api/admin/teachers", headers={"X-CSRF-Token": admin}).json()["teachers"][0]["api_keys"] == 2

    with TestClient(app) as anon:
        assert anon.get("/api/teacher/me", headers=key_headers(first)).status_code == 200
        r = client2.delete(f"/api/admin/teachers/{teacher_id}/api-keys", headers={"X-CSRF-Token": admin})
        assert r.status_code == 200 and r.json()["revoked"] == 2
        for token in (first, second):
            assert anon.get("/api/teacher/me", headers=key_headers(token)).status_code == 401

    assert client.get("/api/teacher/api-keys", headers={"X-CSRF-Token": teacher_csrf}).json()["keys"] == []


def test_admin_key_endpoints_need_admin(client, client2, teacher_csrf):
    teacher_id = client.get("/api/teacher/me", headers={"X-CSRF-Token": teacher_csrf}).json()["id"]
    assert client.get(f"/api/admin/teachers/{teacher_id}/api-keys", headers={"X-CSRF-Token": teacher_csrf}).status_code == 403
    assert client2.get(f"/api/admin/teachers/{teacher_id}/api-keys").status_code == 401


def test_maintenance_purges_old_expired_keys(client, app, teacher_csrf, settings):
    from app.maintenance import run_maintenance

    make_key(client, teacher_csrf, name="alt", days=1)
    fresh = make_key(client, teacher_csrf, name="neu", days=30)["token"]
    with app.state.SessionLocal() as db:
        db.query(ApiKey).filter_by(name="alt").one().expires_at = datetime.now(timezone.utc) - timedelta(days=settings.api_key_retention_days + 1)
        db.commit()

    run_maintenance(app.state.SessionLocal, settings)

    remaining = client.get("/api/teacher/api-keys", headers={"X-CSRF-Token": teacher_csrf}).json()["keys"]
    assert [k["name"] for k in remaining] == ["neu"]
    assert client.get("/api/teacher/me", headers=key_headers(fresh)).status_code == 200
    with app.state.SessionLocal() as db:
        actions = [row.action for row in db.query(AuditLog).all()]
    assert "api_keys_purged" in actions


def test_code_endpoints_need_the_codes_scope(client, client2, app, teacher_csrf):
    """Lesen darf keine Zugangscodes herausgeben — dafür gibt es den Bereich „codes“."""
    projects = create_project(client, teacher_csrf, count=1)
    pid = projects[0]["id"]
    read_only = make_key(client, teacher_csrf, name="nur lesen", scopes=["read"])["token"]
    with_codes = make_key(client, teacher_csrf, name="mit Codes", scopes=["read", "codes"])["token"]

    assert client2.get(f"/api/teacher/projects/{pid}/code", headers=key_headers(read_only)).status_code == 403
    assert client2.get(f"/api/teacher/projects/{pid}/code", headers=key_headers(with_codes)).status_code == 200
    assert client2.get("/api/teacher/projects?with_code=true", headers=key_headers(read_only)).status_code == 403
    assert client2.get("/api/teacher/template-codes", headers=key_headers(read_only)).status_code == 403
    assert client2.get("/api/teacher/share-requests", headers=key_headers(read_only)).status_code == 403

    # Massenexporte mit allen Codes bleiben der Lehrkraft selbst vorbehalten.
    for export in ("/api/teacher/projects.xlsx", "/api/teacher/projects.csv",
                   f"/api/teacher/code-downloads.xlsx?id={pid}", f"/api/teacher/code-downloads.docx?id={pid}"):
        assert client2.get(export, headers=key_headers(with_codes)).status_code == 403,\
            "Export {export} darf nur mit Sitzung möglich sein"
        assert client.get(export, headers={"X-CSRF-Token": teacher_csrf}).status_code == 200


def test_read_scope_gives_no_pupil_codes(client, client2, teacher_csrf):
    create_project(client, teacher_csrf, count=2)
    token = make_key(client, teacher_csrf, scopes=["read"])["token"]
    listed = client2.get("/api/teacher/projects", headers=key_headers(token)).json()
    assert listed["projects"] and all("code" not in p for p in listed["projects"])


def test_me_hides_teacher_details_from_keys(client, client2, teacher_csrf):
    token = make_key(client, teacher_csrf)["token"]
    myself = client2.get("/api/teacher/me", headers=key_headers(token)).json()
    assert myself["access"] == "key" and myself["role"] == "teacher"
    assert myself["scopes"] == ["projects", "read"]
    assert "email" not in myself and "school" not in myself
    session = client.get("/api/teacher/me", headers={"X-CSRF-Token": teacher_csrf}).json()
    assert session["access"] == "session" and session["email"] == "lehrer@schule.de"


def test_key_actions_are_marked_in_the_audit_trail(client, client2, app, teacher_csrf):
    token = make_key(client, teacher_csrf)["token"]
    assert client2.post("/api/teacher/projects", json={"count": 1}, headers=key_headers(token)).status_code == 200
    with app.state.SessionLocal() as db:
        entry = db.query(AuditLog).filter_by(action="projects_created").order_by(AuditLog.id).all()[-1]
    assert entry.meta and entry.meta.get("key") == 1  # Schlüssel #1 war das Werkzeug


def test_key_count_is_limited(client, teacher_csrf):
    for _ in range(MAX_KEYS_PER_TEACHER):
        make_key(client, teacher_csrf, name="Schlüssel")
    payload = {"name": "einer zu viel", "scopes": ["read"], "expires_at": expires_in(5)}
    r = client.post("/api/teacher/api-keys", json=payload, headers={"X-CSRF-Token": teacher_csrf})
    assert r.status_code == 409, r.text


def test_too_short_validity_is_rejected(client, teacher_csrf):
    soon = (datetime.now(timezone.utc) + timedelta(seconds=20)).isoformat()
    r = client.post("/api/teacher/api-keys", json={"name": "kurz", "scopes": ["read"], "expires_at": soon}, headers={"X-CSRF-Token": teacher_csrf})
    assert r.status_code == 422, r.text


def test_key_name_is_cleaned(client, teacher_csrf):
    body = make_key(client, teacher_csrf, name="  KI\n7a\u0007  ")["key"]
    assert body["name"] == "KI7a"


def test_every_teacher_endpoint_has_a_documented_scope(app):
    """Neue Lehrer-Endpunkte dürfen nicht stillschweigend für Schlüssel freigegeben sein."""
    session_only = {"/api/teacher/api-keys", "/api/teacher/api-keys/scopes", "/api/teacher/api-keys/{kid}",
                    "/api/teacher/export", "/api/teacher/projects.xlsx", "/api/teacher/projects.csv",
                    "/api/teacher/code-downloads.xlsx", "/api/teacher/code-downloads.docx",
                    "/api/teacher/offers", "/api/teacher/share-declaration"}
    checked = 0
    for path, methods in app.openapi()["paths"].items():
        if not path.startswith("/api/teacher/"):
            continue
        for method in methods:
            scope = required_scope(method.upper(), path)
            assert scope is None if path in session_only else scope in SCOPES, f"{method} {path}: {scope}"
            checked += 1
    assert checked > 20  # der Test prüft tatsächlich etwas


def test_key_requests_are_rate_limited(client, client2, app, teacher_csrf):
    """Ein Werkzeug darf den Server nicht mit einer Anfrageflut belegen."""
    token = make_key(client, teacher_csrf)["token"]
    app.state.settings.api_key_rate_per_minute = 2
    assert client2.get("/api/teacher/me", headers=key_headers(token)).status_code == 200
    assert client2.get("/api/teacher/courses", headers=key_headers(token)).status_code == 200
    assert client2.get("/api/teacher/me", headers=key_headers(token)).status_code == 429


def test_key_hash_depends_on_server_secret(client, app, teacher_csrf, settings):
    """Ein Datenbankabzug allein darf nicht zum Prüfen eines Schlüssels genügen."""
    token = make_key(client, teacher_csrf)["token"]
    with app.state.SessionLocal() as db:
        row = db.query(ApiKey).one()
    assert row.token_hash == hash_api_key(token, settings.secret_key)
    assert token not in row.token_hash and row.prefix != token


def test_password_change_needs_session(client, client2, teacher_csrf):
    token = make_key(client, teacher_csrf, scopes=["read", "projects"])["token"]
    # Die eigenen Zugangsdaten einer Lehrkraft bleiben aus Werkzeugen unerreichbar.
    r = client2.post("/api/auth/password", json={"current_password": "lehrerpw123", "new_password": "neues-pw-1234"}, headers=key_headers(token))
    assert r.status_code == 401
    r = client.post("/api/auth/password", json={"current_password": "lehrerpw123", "new_password": "neues-pw-1234"}, headers={"X-CSRF-Token": teacher_csrf})
    assert r.status_code == 200, r.text
    assert login(client, "lehrer@schule.de", "neues-pw-1234", "teacher")
