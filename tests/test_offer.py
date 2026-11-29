from __future__ import annotations

from .conftest import auth, create_project, make_teacher, student_token


def _offer_body(**over):
    body = {
        "title": "Asteroids-Beispiel",
        "save": {"source": "from miniworlds import World\nworld = World(400, 400)\nworld.run()", "db": None,
                 "files": {"images/player.png": "aGVsbG8="}},
        "task": {"title": "Erweitere das Spiel", "description": "Baue eine Steuerung ein.",
                 "items": [{"kind": "checkbox", "prompt": "Spieler reagiert auf Tasten"},
                           {"kind": "text", "prompt": "Tipp: on_key_down"}]},
        "declaration_accepted": False, "publish_project": False, "publish_task": False,
    }
    body.update(over)
    return body


def test_offer_creates_project_and_task(client, teacher_csrf):
    r = client.post("/api/teacher/offers", json=_offer_body(), headers={"X-CSRF-Token": teacher_csrf})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["task_id"] and data["links"] == {}

    detail = client.get(f"/api/teacher/projects/{data['project_id']}", headers={"X-CSRF-Token": teacher_csrf}).json()
    assert detail["save"]["source"].startswith("from miniworlds")
    assert detail["assignments"][0]["task_id"] == data["task_id"]

    # Der zurückgegebene Code funktioniert: Projekt mit Save und Aufgabe kommt beim Schüler an
    token = student_token(client, data["code"])
    proj = client.get("/api/play/project", headers=auth(token)).json()
    assert proj["save"]["source"].startswith("from miniworlds")
    assert proj["tasks"][0]["title"] == "Erweitere das Spiel"
    assert proj["tasks"][0]["items"][1]["prompt"] == "Tipp: on_key_down"


def test_offer_publish_project_and_task(client, teacher_csrf):
    body = _offer_body(declaration_accepted=True, publish_project=True, slug="editor-beispiel",
                       publish_task=True, task_slug="editor-aufgabe", author_alias="Lehrer A", license="CC BY")
    r = client.post("/api/teacher/offers", json=body, headers={"X-CSRF-Token": teacher_csrf})
    assert r.status_code == 200, r.text
    links = r.json()["links"]
    assert links["project"] == "/p/editor-beispiel"
    assert links["player"] == "/player?public=editor-beispiel"
    assert links["task"] == "/t/editor-aufgabe"

    assert client.get("/p/editor-beispiel").status_code == 200
    payload = client.get("/api/public/editor-beispiel").json()
    assert payload["save"]["source"].startswith("from miniworlds")
    page = client.get("/t/editor-aufgabe")
    assert page.status_code == 200 and 'href="/p/editor-beispiel"' in page.text
    gal = client.get("/api/teacher/gallery", headers={"X-CSRF-Token": teacher_csrf}).json()["tasks"]
    assert gal[0]["slug"] == "editor-aufgabe"
    assert gal[0]["example_slug"] == "editor-beispiel"
    assert gal[0]["author_alias"] == "Lehrer A" and gal[0]["license"] == "CC BY"


def test_offer_validation(client, client2, teacher_csrf):
    h = {"X-CSRF-Token": teacher_csrf}
    # publish ohne Versicherung → 400
    assert client.post("/api/teacher/offers", json=_offer_body(publish_project=True), headers=h).status_code == 400
    # ungültige Datei (kein Base64) → 422
    body = _offer_body(save={"source": "x", "db": None, "files": {"a.png": "!!!"}})
    assert client.post("/api/teacher/offers", json=body, headers=h).status_code == 422
    # ungültiger Item-Typ → 422
    body = _offer_body(task={"title": "t", "items": [{"kind": "textarea", "prompt": "x"}]})
    assert client.post("/api/teacher/offers", json=body, headers=h).status_code == 422
    # publish_task ohne Aufgabe → 422
    assert client.post("/api/teacher/offers", json=_offer_body(publish_task=True, task=None), headers=h).status_code == 422
    # ohne CSRF-Header → 403
    assert client.post("/api/teacher/offers", json=_offer_body()).status_code == 403
    # ohne Session-Cookie → 401 (auch mit Schüler-Token: der Editor hat nie Lehrer-Cookies)
    p = create_project(client, teacher_csrf)[0]
    token = student_token(client, p["code"])
    r = client2.post("/api/teacher/offers", json=_offer_body(), headers=auth(token))
    assert r.status_code == 401


def test_offer_page_requires_teacher(client, client2, teacher_csrf):
    r = client2.get("/teacher/offer", follow_redirects=False)
    assert r.status_code == 302
    assert "/teacher/login" in r.headers["location"] and "next=/teacher/offer" in r.headers["location"]
    r = client.get("/teacher/offer")
    assert r.status_code == 200
    assert 'id="offer-form"' in r.text and 'id="offer-origins"' in r.text


def test_offer_allows_large_project_body(client, teacher_csrf):
    """Angebote dürfen so groß wie /api/play/save sein (Bilder im Beispiel); nur 1 MB wäre zu wenig."""
    import base64
    big = base64.b64encode(b"x" * (1536 * 1024)).decode()  # ~1,5 MB Datei, > 1 MB Body
    body = _offer_body(save={"source": "print('groß')", "db": None, "files": {"images/big.png": big}}, task=None)
    r = client.post("/api/teacher/offers", json=body, headers={"X-CSRF-Token": teacher_csrf})
    assert r.status_code == 200, r.text
    assert client.get(f"/api/teacher/projects/{r.json()['project_id']}", headers={"X-CSRF-Token": teacher_csrf}).json()["save"]["source"] == "print('groß')"


def test_offer_huge_body_rejected_by_transport_limit(client, teacher_csrf, settings):
    """Offers werden vor der Auth gepuffert — das Cap orientiert sich an der Quota (2x), nicht an 64 MB."""
    import base64
    from pathlib import Path
    # ~16 MB Datei → Body > 2 * default_quota (20 MB) → 413 aus der Middleware
    big = base64.b64encode(b"x" * (16 * 1024 * 1024)).decode()
    body = _offer_body(save={"source": "print('x')", "db": None, "files": {"big.bin": big}}, task=None)
    r = client.post("/api/teacher/offers", json=body, headers={"X-CSRF-Token": teacher_csrf})
    assert r.status_code == 413


def test_offer_publish_failure_leaves_no_orphans(client, teacher_csrf, settings):
    """Schlägt das Veröffentlichen der Aufgabe AFTER dem Projekt-Snapshot fehl, darf nichts auf Disk/DB bleiben."""
    from pathlib import Path
    # Vorab eine Aufgabe mit festem Slug veröffentlichen, damit task_slug kollidiert
    tid0 = client.post("/api/teacher/tasks", json={"title": "Blocker"}, headers={"X-CSRF-Token": teacher_csrf}).json()["task"]["id"]
    client.post(f"/api/teacher/tasks/{tid0}/publish", json={"slug": "belegt"}, headers={"X-CSRF-Token": teacher_csrf})
    body = _offer_body(declaration_accepted=True, publish_project=True, slug="neu-beispiel",
                       publish_task=True, task_slug="belegt",
                       save={"source": "print('b')", "db": None, "files": {"bild.png": "aGVsbG8="}})
    r = client.post("/api/teacher/offers", json=body, headers={"X-CSRF-Token": teacher_csrf})
    assert r.status_code == 409, r.text
    # Projekt und Snapshot gerollt, keine Dateien übrig
    projects = client.get("/api/teacher/projects", headers={"X-CSRF-Token": teacher_csrf}).json()["projects"]
    assert all(p["title"] != "Asteroids-Beispiel" for p in projects)
    snaps = Path(settings.media_root) / "snapshots"
    assert not snaps.is_dir() or not any(snaps.iterdir())
    assert client.get("/p/neu-beispiel").status_code == 404


def test_offer_endpoints_are_session_only_for_api_keys(client, client2, teacher_csrf):
    """API-Schlüssel (AI-Tools) dürfen den interaktiven Angebotsfluss nicht nutzen."""
    from .test_api_keys import key_headers, make_key
    token = make_key(client, teacher_csrf, scopes=("read", "projects", "tasks", "shares"))["token"]
    h = key_headers(token)
    assert client2.post("/api/teacher/offers", json=_offer_body(), headers=h).status_code == 403
    assert client2.get("/api/teacher/share-declaration", headers=h).status_code == 403
    # Projekt-Publish mit shares-Scope bleibt für Schlüssel erlaubt (Dokumentation: rest.endswith('/publish'))
    from .conftest import create_project
    p = create_project(client, teacher_csrf)[0]
    r = client2.post(f"/api/teacher/projects/{p['id']}/publish", json={"declaration_accepted": True}, headers=h)
    assert r.status_code == 200, r.text
