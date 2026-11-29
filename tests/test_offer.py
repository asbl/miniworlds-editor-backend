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
