from __future__ import annotations

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import login, make_teacher

TOKEN = "t" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
API = "/plugin/api/v1"


@pytest.fixture()
def settings(settings):
    return replace(settings, classroom_plugin_token=TOKEN,
                   classroom_plugin_teachers="anna=Lehrer@schule.de, boss=admin@schule.de, weg=niemand@schule.de")


def _launch(client, user):
    r = client.post(API + "/launch", json={"user": user}, headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["launch_url"].startswith("http://test/plugin/launch?ticket=")
    return r.json()["launch_url"].removeprefix("http://test")


def test_disabled_without_token(settings):
    app = create_app(replace(settings, classroom_plugin_token=""), enable_yearly_task=False)
    with TestClient(app) as c:
        assert c.get("/.well-known/classroom-plugin.json").status_code == 404
        assert c.get(API + "/status", headers=AUTH).status_code == 404
        assert c.post(API + "/launch", json={"user": "anna"}, headers=AUTH).status_code == 404
        assert c.get("/plugin/launch?ticket=x").status_code == 404


def test_manifest_and_status(client):
    m = client.get("/.well-known/classroom-plugin.json").json()
    assert m["id"] == "miniworlds" and m["capabilities"] == ["status", "launch"]
    assert m["api_base"] == "http://test/plugin/api/v1" and m["join_url"] == "http://test/play"
    assert client.get(API + "/status").status_code == 401
    assert client.get(API + "/status", headers={"Authorization": "Bearer falsch"}).status_code == 401
    r = client.get(API + "/status", headers=AUTH)
    assert r.json()["ok"] is True and r.json()["Klassen"] == 0 and r.json()["Projekte"] == 0
    assert r.headers["cache-control"] == "no-store"


def test_launch_signs_in_listed_teacher_once(client, client2):
    admin_csrf = login(client, "admin@schule.de", "adminpw123", "admin")
    make_teacher(client, email="lehrer@schule.de")
    client.cookies.clear()
    url = _launch(client, "anna")
    r = client2.get(url, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/teacher"
    assert client2.get("/api/auth/session").json()["role"] == "teacher"
    client2.cookies.clear()
    r = client2.get(url, follow_redirects=False)
    assert r.status_code == 403 and "session" not in r.cookies


@pytest.mark.parametrize("user", ["fremd", "boss", "weg"])
def test_launch_without_teacher_account_only_shows_login(client, user):
    r = client.get(_launch(client, user), follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/teacher/login"
    assert "session" not in r.cookies


def test_launch_rejects_bad_requests_and_expired_tickets(client, monkeypatch):
    assert client.post(API + "/launch", json={"user": "anna"}).status_code == 401
    assert client.post(API + "/launch", json={"user": "a b"}, headers=AUTH).status_code == 422
    monkeypatch.setattr("app.routes.classroom_plugin_api.TICKET_SECONDS", -1)
    r = client.post(API + "/launch", json={"user": "anna"}, headers=AUTH)
    url = f"/plugin/launch?ticket={r.json()['launch_url'].split('=')[1]}"
    assert client.get(url, follow_redirects=False).status_code == 403


@pytest.mark.parametrize("change", [
    {"classroom_plugin_token": "kurz"},
    {"classroom_plugin_teachers": "anna"},
    {"classroom_plugin_teachers": "anna=a@b.de,anna=c@d.de"},
])
def test_invalid_configuration_is_refused(settings, change):
    with pytest.raises(ValueError):
        replace(settings, **change).validate()
