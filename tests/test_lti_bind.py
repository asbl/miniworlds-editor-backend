from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

import pytest

from app.models import TemplateCode
from app.security import encrypt_code, hash_code

from .conftest import create_project, make_teacher

SECRET = "bruecke"


def zusicherung(*, binding="b-1", link="KODE-1", minutes=1, secret=SECRET, now=None):
    """Dieselbe Form wie der LTI-Dienst sie erzeugt (siehe dessen Prüfung auf den goldenen Wert)."""
    expires = int(now if now is not None else time.time()) + minutes * 60
    body = base64.urlsafe_b64encode(
        json.dumps({"b": binding, "l": link, "e": expires}, separators=(",", ":")).encode()
    ).rstrip(b"=").decode()
    sig = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


@pytest.fixture
def kurs_link(client, teacher_csrf, settings):
    settings.lti_bridge_secret = SECRET
    source = create_project(client, teacher_csrf, count=1)[0]
    answer = client.post("/api/teacher/projects", json={
        "count": 1,
        "template_project_id": source["id"],
        "access_mode": "moodle_link",
    }, headers={"X-CSRF-Token": teacher_csrf})
    assert answer.status_code == 200, answer.text
    return answer.json()["projects"][0]["code"]


def binden(client, **kwargs):
    return client.post("/api/play/lti-bind", json={"assertion": zusicherung(**kwargs)})


def test_ein_kind_bekommt_immer_dasselbe_projekt(client, kurs_link):
    first = binden(client, link=kurs_link)
    assert first.status_code == 200, first.text
    assert first.json()["personal_code"]

    again = binden(client, link=kurs_link)
    assert again.status_code == 200
    assert again.json()["project_id"] == first.json()["project_id"]
    assert again.json()["pseudonym"] == first.json()["pseudonym"]
    assert again.json()["personal_code"] is None  # sein Code wurde beim ersten Mal genannt


def test_token_aus_der_zusicherung_wirkt(client, kurs_link):
    token = binden(client, link=kurs_link).json()["token"]
    project = client.get("/api/play/project", headers={"Authorization": f"Bearer {token}"})
    assert project.status_code == 200, project.text


def test_zweites_kind_bekommt_ein_eigenes_projekt(client, kurs_link):
    first = binden(client, link=kurs_link, binding="kind-1")
    second = binden(client, link=kurs_link, binding="kind-2")
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["project_id"] != second.json()["project_id"]
    assert first.json()["pseudonym"] != second.json()["pseudonym"]


def test_abgelaufene_und_fremde_zusicherung(client, kurs_link):
    assert binden(client, link=kurs_link, minutes=-5).status_code == 401
    assert binden(client, link=kurs_link, secret="anders").status_code == 401
    assert binden(client, link="KENNWORT-FALSCH").status_code == 401


def test_einmaliger_vorlagencode_taugt_nicht_als_link(client, teacher_csrf, settings):
    settings.lti_bridge_secret = SECRET
    source = create_project(client, teacher_csrf, count=1)[0]
    answer = client.post("/api/teacher/projects", json={
        "count": 1,
        "template_project_id": source["id"],
        "access_mode": "template_once",
    }, headers={"X-CSRF-Token": teacher_csrf})
    assert answer.status_code == 200, answer.text
    once = answer.json()["projects"][0]["code"]
    assert binden(client, link=once).status_code == 401
    # der alte Weg bleibt davon unberührt: der Einmal-Code erzeugt weiter eine Kopie
    assert client.post("/api/claim", json={"code": once}).status_code == 200


def test_einmal_eingeloester_code_verfaellt(client, kurs_link):
    """Der Moodle-Link bleibt offen; der Code der Schülerin öffnet ihr Projekt weiter."""
    personal = binden(client, link=kurs_link).json()["personal_code"]
    assert client.post("/api/claim", json={"code": personal}).status_code == 200
    assert client.post("/api/claim", json={"code": kurs_link}).status_code == 401


def test_ohne_eingerichtetes_secret(client, settings, kurs_link):
    settings.lti_bridge_secret = ""
    assert binden(client, link=kurs_link).status_code == 503


def leerer_kurs_link(client, teacher_csrf, *, course_id=None):
    answer = client.post("/api/teacher/projects", json={
        "access_mode": "moodle_link", "course_id": course_id,
    }, headers={"X-CSRF-Token": teacher_csrf})
    assert answer.status_code == 200, answer.text
    return answer.json()["projects"][0]["code"]


def test_moodle_link_ohne_startprojekt_startet_leer(client, teacher_csrf, settings):
    """Auch ohne Startprojekt: der Moodle-Link legt je Kind ein leeres Projekt in der Klasse an."""
    settings.lti_bridge_secret = SECRET
    course = client.post("/api/teacher/courses", json={"title": "Informatik 8b", "school_year": "2026/27"},
                         headers={"X-CSRF-Token": teacher_csrf}).json()
    code = leerer_kurs_link(client, teacher_csrf, course_id=course["id"])

    first = binden(client, link=code, binding="kind-1")
    assert first.status_code == 200, first.text
    assert first.json()["personal_code"]
    project = client.get("/api/play/project", headers={"Authorization": f"Bearer {first.json()['token']}"}).json()
    assert project["save"] is None and project["tasks"] == [] and project["media"] == []
    assert project["title"] == "Mein Projekt"
    assert project["course_id"] == course["id"]
    assert project["pseudonym"]

    # Jedes weitere Kind bekommt ein eigenes leeres Projekt, der Link bleibt gültig.
    second = binden(client, link=code, binding="kind-2")
    assert second.status_code == 200
    assert second.json()["project_id"] != first.json()["project_id"]

    # Der Link hängt an keinem Startprojekt und lässt sich trotzdem verwalten und entfernen.
    links = client.get("/api/teacher/template-codes").json()["codes"]
    leer = [c for c in links if c["reusable"] and c["code"] == code]
    assert len(leer) == 1 and leer[0]["project_id"] is None
    assert client.delete(f"/api/teacher/template-codes/{leer[0]['id']}",
                         headers={"X-CSRF-Token": teacher_csrf}).status_code == 200
    assert client.get("/api/teacher/template-codes").json()["codes"] == []


def test_einmaliger_kopiercode_braucht_weiter_ein_startprojekt(client, teacher_csrf):
    answer = client.post("/api/teacher/projects", json={"access_mode": "template_once"},
                         headers={"X-CSRF-Token": teacher_csrf})
    assert answer.status_code == 422
    assert "Startprojekt" in answer.text


def test_fremder_leerer_link_bleibt_verborgen(client, client2, teacher_csrf):
    code = leerer_kurs_link(client, teacher_csrf)
    link = client.get("/api/teacher/template-codes").json()["codes"][0]
    other_csrf = make_teacher(client2, email="fremd@schule.de")
    assert client2.get("/api/teacher/template-codes").json()["codes"] == []
    assert client2.delete(f"/api/teacher/template-codes/{link['id']}",
                          headers={"X-CSRF-Token": other_csrf}).status_code == 404
    assert client.get("/api/teacher/template-codes").json()["codes"][0]["code"] == code


def test_link_in_archivierter_klasse_wird_nicht_angelegt(client, teacher_csrf):
    """Sonst bekäme jedes Kind erst beim ersten Start einen 409 zu sehen."""
    course = client.post("/api/teacher/courses", json={"title": "Alt", "school_year": "2025/26"},
                         headers={"X-CSRF-Token": teacher_csrf}).json()
    assert client.patch(f"/api/teacher/courses/{course['id']}", json={"archived": True},
                        headers={"X-CSRF-Token": teacher_csrf}).status_code == 200
    answer = client.post("/api/teacher/projects", json={"access_mode": "moodle_link", "course_id": course["id"]},
                         headers={"X-CSRF-Token": teacher_csrf})
    assert answer.status_code == 409
    assert "archiviert" in answer.text
    assert client.get("/api/teacher/template-codes").json()["codes"] == []


def test_verwaister_link_antwortet_mit_401(client, app, settings):
    """Weder Startprojekt noch Lehrkraft: sauber abweisen, nicht als Serverfehler."""
    settings.lti_bridge_secret = SECRET
    code = "VERWAIST-1"
    with app.state.SessionLocal() as db:
        db.add(TemplateCode(code_hash=hash_code(code), code_enc=encrypt_code(code, settings.secret_key), reusable=True))
        db.commit()
    answer = binden(client, link=code)
    assert answer.status_code == 401, answer.text
