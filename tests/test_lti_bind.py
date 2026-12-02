from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

import pytest

from .conftest import create_project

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
