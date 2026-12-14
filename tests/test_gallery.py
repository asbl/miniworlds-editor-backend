from __future__ import annotations

import io
import json
import subprocess
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.models import AuditLog

from .conftest import auth, create_project, login, make_teacher, student_token

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


@pytest.fixture()
def gsettings(tmp_path):
    return Settings(
        secret_key="test-secret",
        database_url=f"sqlite:///{tmp_path}/test.db",
        media_root=str(tmp_path / "media"),
        git_root=str(tmp_path / "git"),
        admin_email="admin@schule.de",
        admin_password="adminpw123",
        base_url="http://test",
        cookie_secure=False,
        session_hours=1,
        student_token_hours=1,
        gallery_allow_file_urls=True,
    )


@pytest.fixture()
def gapp(gsettings):
    return create_app(gsettings, enable_yearly_task=False)


@pytest.fixture()
def gclient(gapp):
    with TestClient(gapp) as c:
        yield c


@pytest.fixture()
def gclient2(gapp):
    with TestClient(gapp) as c:
        yield c


@pytest.fixture()
def gteacher(gclient):
    return make_teacher(gclient)


def _git(repo: Path, *args):
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=repo, check=True, capture_output=True)


def make_repo(tmp_path) -> str:
    repo = tmp_path / "exrepo"
    (repo / "images").mkdir(parents=True)
    (repo / "main.py").write_text("from miniworlds import *\nprint('hallo welt')\n")
    (repo / "images" / "bild.png").write_bytes(PNG)
    (repo / "LICENSE.md").write_text("CC0 1.0 Universal (CC0 1.0) Public Domain Dedication\n")
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "initial")
    return "file://" + str(repo)


def post_entry(client, csrf, url, **kw):
    body = {"repo_url": url, **kw}
    return client.post("/api/teacher/gallery-entries", json=body, headers={"X-CSRF-Token": csrf})


def test_link_only_entry(gclient, gteacher, tmp_path):
    url = make_repo(tmp_path)
    r = post_entry(gclient, gteacher, url, mode="link", slug="nur-link", title="Nur Link")
    assert r.status_code == 200, r.text
    e = r.json()["entry"]
    assert e["mode"] == "link" and e["has_snapshot"] is False and e["player_url"] is None
    assert len(e["commit_sha"]) == 40
    # öffentlich sichtbar
    r = gclient.get("/api/gallery")
    assert r.status_code == 200 and r.headers["cache-control"] == "public, max-age=60"
    slugs = [x["slug"] for x in r.json()["entries"]]
    assert "nur-link" in slugs
    r = gclient.get("/api/gallery/nur-link")
    assert r.json()["entry"]["repo_url"] == url
    assert r.json()["entry"]["preview_url"] is None
    # interne Lehrer-ID nicht öffentlich
    assert "published_by" not in r.json()["entry"]
    assert all("published_by" not in e for e in gclient.get("/api/gallery").json()["entries"])


def test_audit_log_target_has_entry_id(gclient, gteacher, gapp, tmp_path):
    url = make_repo(tmp_path)
    r = post_entry(gclient, gteacher, url, mode="link", slug="audit-target", title="Audit")
    assert r.status_code == 200, r.text
    eid = r.json()["entry"]["id"]
    with gapp.state.SessionLocal() as db:
        rows = db.query(AuditLog).filter_by(action="gallery_linked").all()
    assert rows, "kein Audit-Eintrag geschrieben"
    assert all(row.target == f"gallery:{eid}" for row in rows), [row.target for row in rows]


def test_symlink_in_repo_rejected(gclient, gteacher, tmp_path):
    url = make_repo(tmp_path)
    repo = tmp_path / "exrepo"
    (repo / "evil.py").symlink_to("/etc/passwd")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "symlink")
    r = post_entry(gclient, gteacher, url, mode="import", slug="evil")
    assert r.status_code == 400 and "Symlink" in r.json()["detail"]


def test_import_entry_creates_playable_snapshot(gclient, gteacher, tmp_path):
    url = make_repo(tmp_path)
    r = post_entry(gclient, gteacher, url, mode="import", slug="mein-beispiel", title="Mein Beispiel")
    assert r.status_code == 200, r.text
    e = r.json()["entry"]
    assert e["has_snapshot"] is True and e["player_url"] == "http://test/player?public=mein-beispiel"
    assert e["license"] == "CC0"  # aus LICENSE.md erkannt
    assert e["files_count"] >= 3
    # Snapshot öffentlich: Seite, Payload, Medium
    ppage = gclient.get("/p/mein-beispiel")
    assert ppage.status_code == 200
    assert "<h1>Mein Beispiel</h1>" in ppage.text
    # Player-Link absolut auf dem Backend-Host (dort darf der Editor einbetten) + neues Tab
    assert 'href="http://test/player?public=mein-beispiel" target="_blank"' in ppage.text
    payload = gclient.get("/api/public/mein-beispiel").json()
    assert payload["save"]["source"].startswith("from miniworlds import")
    # /player auf einem Nicht-Backend-Host (z. B. Galerie-Subdomain) leitet auf BASE_URL um,
    # damit das Editor-Iframe nicht an frame-ancestors scheitert; auf dem Backend-Host rendert es.
    r = gclient.get("/player?public=mein-beispiel", headers={"host": "gallery.miniworlds.opencoding.de"}, follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "http://test/player?public=mein-beispiel"
    r = gclient.get("/player?public=mein-beispiel", headers={"host": "127.0.0.1:8199"}, follow_redirects=False)
    assert r.status_code == 200  # andere Hosts (lokal, Tests) werden nicht umgeleitet
    r = gclient.get("/player?public=mein-beispiel", headers={"host": "test"})
    assert r.status_code == 200 and 'data-player="true"' in r.text
    assert "player=1" in r.text and "Im Editor öffnen" in r.text
    # ungültiger Slug: 404 ohne Redirect
    assert gclient.get("/player?public=gibt-es-nicht", headers={"host": "gallery.miniworlds.opencoding.de"}, follow_redirects=False).status_code == 404
    mid = payload["media"][0]["asset_id"]
    r = gclient.get(f"/api/public/mein-beispiel/media/{mid}")
    assert r.status_code == 200 and r.content == PNG
    # Cover automatisch = erstes Bild
    r = gclient.get("/api/gallery/mein-beispiel/cover")
    assert r.status_code == 200 and r.content == PNG and r.headers["content-type"] == "image/png"
    # Galerie-Liste + Detail
    r = gclient.get("/api/gallery?source=github")
    assert [x["slug"] for x in r.json()["entries"]] == ["mein-beispiel"]
    assert gclient.get("/api/gallery?source=snapshot").json()["entries"] == []


def test_edit_button_target_and_public_zip(gclient, gteacher, gsettings, tmp_path):
    url = make_repo(tmp_path)
    post_entry(gclient, gteacher, url, mode="import", slug="edit-zip", title="Mein Beispiel")
    public = gclient.get("/api/gallery/edit-zip").json()["entry"]
    # Der Edit-Button verweist auf den Standalone-Editor mit einem absoluten ZIP-Link.
    assert public["edit_url"].startswith(gsettings.editor_url + "/?")
    assert "zip=http%3A%2F%2Ftest%2Fapi%2Fpublic%2Fedit-zip%2Fzip" in public["edit_url"]
    assert "name=Mein+Beispiel" in public["edit_url"]
    assert public["zip_url"] == "http://test/api/public/edit-zip/zip"
    # Der Editor darf das ZIP cross-origin laden.
    r = gclient.get("/api/public/edit-zip/zip", headers={"Origin": gsettings.editor_url})
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert r.headers["access-control-allow-origin"] == gsettings.editor_url
    assert r.headers["content-disposition"] == 'attachment; filename="miniworlds-edit-zip.zip"'
    with zipfile.ZipFile(io.BytesIO(r.content)) as archive:
        names = set(archive.namelist())
        assert {"main.py", "images/bild.png", "project.json", "licenses.json"} <= names
        assert b"hallo welt" in archive.read("main.py")
    # Reine Link-Einträge haben kein Snapshot und damit keinen Edit-Button.
    post_entry(gclient, gteacher, url, mode="link", slug="nur-link-2")
    assert gclient.get("/api/gallery/nur-link-2").json()["entry"]["edit_url"] is None
    assert gclient.get("/api/public/nur-link-2/zip").status_code == 404


def test_public_zip_rate_limited(gclient, gteacher, tmp_path):
    url = make_repo(tmp_path)
    post_entry(gclient, gteacher, url, mode="import", slug="zip-limit")
    for _ in range(60):
        assert gclient.get("/api/public/zip-limit/zip").status_code == 200
    assert gclient.get("/api/public/zip-limit/zip").status_code == 429


def test_repo_url_validation_and_allowlist(gclient, gteacher, tmp_path):
    url = make_repo(tmp_path)
    assert post_entry(gclient, gteacher, "https://evil.example.com/a/b", mode="link").status_code == 400
    assert post_entry(gclient, gteacher, "https://github.com/other/repo", mode="link").status_code == 403
    assert post_entry(gclient, gteacher, "", mode="link").status_code in (400, 422)
    # repo_path-Manipulation
    r = post_entry(gclient, gteacher, url, mode="import", slug="bad-path", repo_path="../..")
    assert r.status_code == 400
    r = post_entry(gclient, gteacher, url, mode="import", slug="bad-path2", repo_path="gibts-nicht")
    assert r.status_code == 404


def test_csrf_required_for_session(gclient, gteacher, tmp_path):
    url = make_repo(tmp_path)
    r = gclient.post("/api/teacher/gallery-entries", json={"repo_url": url, "mode": "link"})
    assert r.status_code == 403  # Cookie-Session ohne CSRF-Header


def test_api_key_scopes(gclient, gclient2, gteacher, tmp_path):
    url = make_repo(tmp_path)
    expires = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
    r = gclient.post("/api/teacher/api-keys", json={"name": "k1", "scopes": ["read"], "expires_at": expires}, headers={"X-CSRF-Token": gteacher})
    read_key = r.json()["token"]
    r = gclient.post("/api/teacher/api-keys", json={"name": "k2", "scopes": ["shares"], "expires_at": expires}, headers={"X-CSRF-Token": gteacher})
    shares_key = r.json()["token"]
    # gclient2 hat keine Cookie-Session — nur der Schlüssel im Header zählt (kein CSRF nötig)
    h_read, h_shares = {"Authorization": f"Bearer {read_key}"}, {"Authorization": f"Bearer {shares_key}"}
    # read darf nicht schreiben, shares schon
    assert gclient2.post("/api/teacher/gallery-entries", json={"repo_url": url, "mode": "link"}, headers=h_read).status_code == 403
    r = gclient2.post("/api/teacher/gallery-entries", json={"repo_url": url, "mode": "link", "slug": "per-key"}, headers=h_shares)
    assert r.status_code == 200, r.text
    r = gclient2.get("/api/teacher/gallery-entries", headers=h_read)
    assert r.status_code == 200 and r.json()["entries"][0]["slug"] == "per-key"


def test_share_feature_and_revoke_hides_entry(gclient, gteacher, tmp_path):
    p = create_project(gclient, gteacher)[0]
    token = student_token(gclient, p["code"])
    gclient.put("/api/play/save", json={"source": "print('schueler')", "db": None}, headers=auth(token))
    gclient.post("/api/play/media", headers=auth(token), files={"file": ("bild.png", io.BytesIO(PNG), "application/octet-stream")}, data={"license": "CC0", "license_text": "", "source": "eigen"})
    rid = gclient.post("/api/play/share-request", json={"declaration_accepted": True}, headers=auth(token)).json()["id"]
    r = gclient.post(f"/api/teacher/share-requests/{rid}/approve", json={"slug": "schueler-spiel"}, headers={"X-CSRF-Token": gteacher})
    assert r.status_code == 200
    # in Galerie aufnehmen
    r = gclient.post(f"/api/teacher/share-requests/{rid}/feature", json={"author_alias": "coder123"}, headers={"X-CSRF-Token": gteacher})
    assert r.status_code == 200, r.text
    assert r.json()["slug"] == "schueler-spiel"
    # doppeltes Feature → 409
    assert gclient.post(f"/api/teacher/share-requests/{rid}/feature", json={}, headers={"X-CSRF-Token": gteacher}).status_code == 409
    # öffentlich in der Galerie (Community-Quelle)
    entries = gclient.get("/api/gallery?source=snapshot").json()["entries"]
    assert [e["slug"] for e in entries] == ["schueler-spiel"]
    assert entries[0]["author_alias"] == "coder123"
    assert entries[0]["player_url"] == "http://test/player?public=schueler-spiel"
    assert gclient.get("/api/gallery/schueler-spiel/cover").status_code == 200
    # Alias statt Name: Code appears nowhere in public payload
    assert p["code"] not in json.dumps(entries[0])
    # Widerruf → Snapshot und Galerie-Eintrag weg
    gclient.post(f"/api/teacher/share-requests/{rid}/revoke", json={}, headers={"X-CSRF-Token": gteacher})
    assert gclient.get("/p/schueler-spiel").status_code == 404
    assert gclient.get("/api/gallery/schueler-spiel").status_code == 404
    assert gclient.get("/api/gallery?source=snapshot").json()["entries"] == []


def test_refresh_with_diff(gclient, gteacher, tmp_path):
    url = make_repo(tmp_path)
    r = post_entry(gclient, gteacher, url, mode="import", slug="refresh-me")
    assert r.status_code == 200
    old_sha = r.json()["entry"]["commit_sha"]
    # neuer Commit im Quell-Repo
    repo = tmp_path / "exrepo"
    (repo / "main.py").write_text("print('version 2')\n")
    (repo / "neu.py").write_text("x = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "update")
    r = gclient.post("/api/teacher/gallery-entries/" + str(r.json()["entry"]["id"]) + "/refresh", json={}, headers={"X-CSRF-Token": gteacher})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["commit_sha"] != old_sha and body["version"] == 2
    assert set(body["changed"]) >= {"main.py", "neu.py"}
    payload = gclient.get("/api/public/refresh-me").json()
    assert payload["save"]["source"] == "print('version 2')\n"
    # erneutes Refresh ohne Änderung → leerer Diff
    eid = gclient.get("/api/teacher/gallery-entries", headers={"X-CSRF-Token": gteacher}).json()["entries"][0]["id"]
    r = gclient.post(f"/api/teacher/gallery-entries/{eid}/refresh", json={}, headers={"X-CSRF-Token": gteacher})
    assert r.json()["changed"] == []


def test_cover_upload_and_fallback(gclient, gteacher, tmp_path):
    url = make_repo(tmp_path)
    e = post_entry(gclient, gteacher, url, mode="import", slug="cover-test").json()["entry"]
    eid = e["id"]
    # Text als Bild → abgelehnt
    r = gclient.post(f"/api/teacher/gallery-entries/{eid}/cover", headers={"X-CSRF-Token": gteacher},
                     files={"file": ("x.png", io.BytesIO(b"kein bild"), "application/octet-stream")})
    assert r.status_code == 400
    # echtes PNG hochladen
    other = b"\x89PNG\r\n\x1a\n" + b"\x11" * 16
    r = gclient.post(f"/api/teacher/gallery-entries/{eid}/cover", headers={"X-CSRF-Token": gteacher},
                     files={"file": ("cover.png", io.BytesIO(other), "image/png")})
    assert r.status_code == 200
    assert gclient.get("/api/gallery/cover-test/cover").content == other
    # Cover löschen → automatisches Cover aus dem Snapshot
    r = gclient.delete(f"/api/teacher/gallery-entries/{eid}/cover", headers={"X-CSRF-Token": gteacher})
    assert r.status_code == 200
    assert gclient.get("/api/gallery/cover-test/cover").content == PNG


def test_publish_hide_patch_and_isolation(gclient, gteacher, tmp_path):
    url = make_repo(tmp_path)
    e = post_entry(gclient, gteacher, url, mode="link", slug="edit-me", title="Alt").json()["entry"]
    eid = e["id"]
    r = gclient.patch(f"/api/teacher/gallery-entries/{eid}", json={"title": "Neu", "category": "snippet", "featured": True}, headers={"X-CSRF-Token": gteacher})
    assert r.status_code == 200 and r.json()["entry"]["title"] == "Neu"
    r = gclient.get("/api/gallery?category=snippet")
    assert [x["slug"] for x in r.json()["entries"]] == ["edit-me"]
    r = gclient.post(f"/api/teacher/gallery-entries/{eid}/hide", json={}, headers={"X-CSRF-Token": gteacher})
    assert r.status_code == 200
    assert gclient.get("/api/gallery/edit-me").status_code == 404
    assert gclient.get("/api/gallery").json()["entries"] == []
    gclient.post(f"/api/teacher/gallery-entries/{eid}/publish", json={}, headers={"X-CSRF-Token": gteacher})
    assert gclient.get("/api/gallery/edit-me").status_code == 200
    # anderer Lehrer sieht/fassen den Eintrag nicht an
    other = make_teacher(gclient, email="zweite@schule.de")
    assert gclient.patch(f"/api/teacher/gallery-entries/{eid}", json={"title": "gehackt"}, headers={"X-CSRF-Token": other}).status_code == 404
    assert gclient.post(f"/api/teacher/gallery-entries/{eid}/hide", json={}, headers={"X-CSRF-Token": other}).status_code == 404


def test_admin_moderation(gclient, gclient2, gteacher, tmp_path):
    url = make_repo(tmp_path)
    e = post_entry(gclient, gteacher, url, mode="link", slug="admin-test").json()["entry"]
    admin_csrf = login(gclient2, "admin@schule.de", "adminpw123", "admin")
    r = gclient2.get("/api/admin/gallery-entries", headers={"X-CSRF-Token": admin_csrf})
    assert any(x["slug"] == "admin-test" for x in r.json()["entries"])
    r = gclient2.post(f"/api/admin/gallery-entries/{e['id']}/hide", json={"hidden": True}, headers={"X-CSRF-Token": admin_csrf})
    assert r.status_code == 200
    assert gclient.get("/api/gallery/admin-test").status_code == 404
    # Admin ohne CSRF darf nicht
    assert gclient2.post(f"/api/admin/gallery-entries/{e['id']}/hide", json={"hidden": False}).status_code == 403


def test_report_rate_limited(gclient, gteacher, tmp_path):
    url = make_repo(tmp_path)
    post_entry(gclient, gteacher, url, mode="link", slug="meldbar")
    for _ in range(5):
        assert gclient.post("/api/gallery/meldbar/report", json={"reason": "passt nicht"}).status_code == 200
    assert gclient.post("/api/gallery/meldbar/report", json={"reason": "zu viel"}).status_code == 429
    assert gclient.post("/api/gallery/gibts-nicht/report", json={"reason": "x"}).status_code == 404


def test_catalog_and_from_catalog(gclient, gteacher, tmp_path, gsettings):
    url = make_repo(tmp_path)
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=tmp_path / "exrepo", capture_output=True, text=True).stdout.strip()
    catalog = {"examples": [{"name": "miniworlds-ex-test-exrepo", "title": "ExRepo", "category": "test", "path": "examples/test/exrepo", "repo_url": url, "commit": sha, "license": "CC0", "description": "Test"}]}
    cat_file = tmp_path / "gallery.json"
    cat_file.write_text(json.dumps(catalog))
    gsettings.gallery_catalog_url = "file://" + str(cat_file)
    r = gclient.get("/api/teacher/gallery-entries/catalog", headers={"X-CSRF-Token": gteacher})
    assert r.status_code == 200, r.text
    assert r.json()["examples"][0]["name"] == "miniworlds-ex-test-exrepo"
    # Import-Modus: repo_path des Katalogs darf nicht als Unterordner gesetzt werden
    r = gclient.post("/api/teacher/gallery-entries/from-catalog", json={"name": "miniworlds-ex-test-exrepo", "mode": "import"}, headers={"X-CSRF-Token": gteacher})
    assert r.status_code == 200, r.text
    e = r.json()["entry"]
    assert e["slug"] == "miniworlds-ex-test-exrepo" and e["has_snapshot"] is True and e["repo_path"] is None
    assert gclient.get("/api/public/miniworlds-ex-test-exrepo").json()["save"]["source"].startswith("from miniworlds")
    assert gclient.post("/api/teacher/gallery-entries/from-catalog", json={"name": "unbekannt"}, headers={"X-CSRF-Token": gteacher}).status_code == 404


def test_bulk_from_catalog_idempotent(gclient, gteacher, tmp_path, gsettings):
    url = make_repo(tmp_path)
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=tmp_path / "exrepo", capture_output=True, text=True).stdout.strip()
    catalog = {"examples": [
        {"name": "beispiel-alpha", "category": "test", "path": "examples/test/alpha", "repo_url": url, "commit": sha, "license": "CC0"},
        {"name": "beispiel-beta", "category": "test", "path": "examples/test/beta", "repo_url": url, "commit": sha, "license": "CC0"},
    ]}
    cat_file = tmp_path / "gallery.json"
    cat_file.write_text(json.dumps(catalog))
    gsettings.gallery_catalog_url = "file://" + str(cat_file)
    r = gclient.post("/api/teacher/gallery-entries/from-catalog-all", json={"mode": "link"}, headers={"X-CSRF-Token": gteacher})
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["created"]) == 2 and body["failed"] == [] and body["skipped"] == []
    slugs = {x["slug"] for x in body["created"]}
    assert slugs == {"beispiel-alpha", "beispiel-beta"}
    # öffentlich sichtbar
    assert gclient.get("/api/gallery").json()["total"] == 2
    # idempotent: zweiter Lauf überspringt beide
    r = gclient.post("/api/teacher/gallery-entries/from-catalog-all", json={"mode": "link"}, headers={"X-CSRF-Token": gteacher})
    assert len(r.json()["skipped"]) == 2 and r.json()["created"] == []
    # ungültiger Modus
    assert gclient.post("/api/teacher/gallery-entries/from-catalog-all", json={"mode": "egal"}, headers={"X-CSRF-Token": gteacher}).status_code == 400


def test_published_comparison(gapp, gclient, gteacher, gsettings, tmp_path):
    from app.models import GalleryEntry, Snapshot

    url = make_repo(tmp_path)
    repo = tmp_path / "exrepo"
    (repo / "main.py").write_text(
        "secret = 42\nfor bird in birds:\n    @bird.register()\n    def jump():\n        fly()\n"
        "class Bird:\n    def jump(self):\n        self.fly()\nprivate = 1\n"
    )
    _git(repo, "commit", "-qam", "callbacks")
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    catalog = tmp_path / "catalog.json"
    gsettings.gallery_catalog_url = catalog.as_uri()
    endpoint = "/api/teacher/gallery-entries/from-catalog"
    headers = {"X-CSRF-Token": gteacher}
    path = "/api/gallery/compare/flappy"
    sides = {"objects": {"file": "main.py", "symbol": "jump", "decorator": "bird.register"},
             "classes": {"file": "main.py", "symbol": "jump", "class": "Bird"}}
    pair = {"id": "flappy", "title": "Flappy", "entries": list(sides), "questions": [
        {"id": "jump", "prompt": "Wie?", "task": "Spring!", "explanation": "Aufwärts", "sides": sides}]}
    doc = {"examples": [{"name": name, "title": name, "repo_url": url, "commit": sha,
                         "category": name + "_first"} for name in sides], "compare": [pair]}
    catalog.write_text(json.dumps(doc))

    def unavailable():
        response = gclient.get(path)
        assert response.status_code == 404
        assert response.headers["cache-control"] == "no-store"

    for name in sides:
        unavailable()
        response = gclient.post(endpoint, json={"name": name}, headers=headers)
        assert response.status_code == 200, response.text
    response = gclient.get(path)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    snippets = response.json()["questions"][0]["sides"]
    assert snippets["objects"]["code"].lstrip().startswith("@bird.register()")
    assert snippets["classes"]["line"] == 7
    assert all(text not in response.text for text in ("private", "secret", url))
    assert gclient.get("/api/gallery/compare/unknown").status_code == 404
    with gapp.state.SessionLocal() as db:
        entry = db.query(GalleryEntry).filter_by(slug="classes").one()
        snapshot = db.get(Snapshot, entry.snapshot_id)
        for obj, field, invalid in ((entry, "commit_sha", "0" * 40), (entry, "status", "hidden"),
                                    (snapshot, "active", False), (entry, "catalog_data", {})):
            previous = getattr(obj, field)
            setattr(obj, field, invalid)
            db.commit()
            unavailable()
            setattr(obj, field, previous)
            db.commit()
        previous = entry.catalog_data
        entry.catalog_data = {"compare": {path.rsplit("/", 1)[-1]: {"id": path.rsplit("/", 1)[-1], "pins": [], "title": "x"}}}
        db.commit()
        unavailable()  # beschädigte gespeicherte Pins -> 404, kein 500
        entry.catalog_data = previous
        db.commit()

    def sync(body):
        catalog.write_text(json.dumps(doc))
        return gclient.post(endpoint + "-all", json=body, headers=headers)

    sides["objects"]["file"] = "../main.py"
    assert sync({"preview": True}).status_code == 502
    del doc["compare"]
    plan = sync({"preview": True}).json()
    assert plan["plan"]["classes"]["fields"] == ["compare"]
    assert sync({"revision": plan["revision"]}).status_code == 200
    unavailable()
    sides["objects"]["file"] = "main.py"
    doc["compare"] = [pair]
    plan = sync({"preview": True}).json()
    assert sync({"revision": plan["revision"]}).status_code == 200
    assert gclient.get(path).status_code == 200


def test_learning_data_ignores_catalog_tasks():
    from app.gallery_import import learning_data

    base = {"kind": "zeichnung", "control": "beide"}
    assert learning_data(base) == base
    assert learning_data({**base, "challenges": ["Ändere die Farbe."], "trail": "Los geht’s", "step": 2}) == base
    assert learning_data(None) == {}
    with pytest.raises(ValueError):
        learning_data({"kind": "unbekannt", "control": "maus", "challenges": ["ignoriert"]})


def test_compare_anchor_bounds():
    import ast
    from app.gallery_compare import excerpt

    anchor = {"file": "main.py", "symbol": "bird"}
    source = "bird = Actor(); other = 123"
    assert excerpt(source, ast.parse(source), anchor)["code"] == "bird = Actor()"
    assert excerpt("bird, other = 1, 2", ast.parse("bird, other = 1, 2"), anchor)["code"] == "bird, other = 1, 2"
    for source in ("bird = 1\nbird = 2", "def helper():\n    bird = 2", "class Bird:\n    bird = 2"):
        with pytest.raises(ValueError):
            excerpt(source, ast.parse(source), anchor)

    # Ein Decorator mit Argumenten und ein Decorator ohne sind derselbe Anker.
    decorated = "@register('a')\ndef jump():\n    pass\n@register\ndef jump():\n    pass"
    with pytest.raises(ValueError):  # beide Treffer -> mehrdeutig
        excerpt(decorated, ast.parse(decorated), {"file": "main.py", "symbol": "jump", "decorator": "register"})
    single = "@bird.register()\ndef jump():\n    pass"
    assert excerpt(single, ast.parse(single), {"file": "main.py", "symbol": "jump", "decorator": "bird.register"})["line"] == 1
    method = "class Bird:\n    @bird.register()\n    def jump(self):\n        pass"
    snippet = excerpt(method, ast.parse(method), {"file": "main.py", "symbol": "jump", "class": "Bird", "decorator": "bird.register"})
    assert snippet["line"] == 2 and snippet["code"].startswith("    @bird.register()\n    def jump")


def test_catalog_sync_and_learning(gclient, gteacher, gsettings, tmp_path):
    url = make_repo(tmp_path)
    repo = tmp_path / "exrepo"
    catalog = tmp_path / "catalog.json"
    gsettings.gallery_catalog_url = catalog.as_uri()
    endpoint = "/api/teacher/gallery-entries/from-catalog-all"
    headers = {"X-CSRF-Token": gteacher}
    tasks = ["Ändere die Farbe.", "Zeichne zwei Kreise.", "Bewege die Kreise."]

    def publish(title):
        sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
        catalog.write_text(json.dumps({"examples": [
            {"name": f"demo-{step}", "title": f"{title} {step}", "repo_url": url, "commit": sha,
             "description": "Zeichnen", "tags": ["grafik", "leicht"], "category": "objects_first", "license": "MIT",
             "learning": {"trail": "Los geht’s", "step": step, "kind": "zeichnung", "control": "beide", "challenges": tasks}}
            for step in (2, 1)]}))

    def preview():
        return gclient.post(endpoint, json={"preview": True}, headers=headers).json()

    def sync(plan):
        return gclient.post(endpoint, json={"revision": plan["revision"]}, headers=headers)

    publish("Welt")
    plan = preview()
    assert plan["plan"]["demo-1"]["action"] == "create"
    assert gclient.get("/api/gallery").json()["total"] == 0
    assert len(sync(plan).json()["created"]) == 2
    assert sync(plan).status_code == 409
    found = gclient.get("/api/gallery", params={"discover": True, "level": "leicht", "topic": "grafik",
                        "kind": "zeichnung", "control": "maus", "sort": "title"}).json()
    assert [entry["title"] for entry in found["entries"]] == ["Welt 1", "Welt 2"]
    assert "trails" not in found["discovery"]
    assert found["entries"][0]["learning"] == {"kind": "zeichnung", "control": "beide"}
    assert found["discovery"]["topics"] == ["grafik"]
    for filters in ("level=mittel", "topic=rafik", "control=keine", "kind=spiel"):
        assert gclient.get("/api/gallery?" + filters).json()["total"] == 0
    player = gclient.get("/player?public=demo-1").text
    assert "Im Editor öffnen" in player
    assert "Lernpfad" not in gclient.get("/gallery").text
    assert "Weiter: Welt 2" not in player and "Los geht’s" not in player
    assert "challenges" not in player and not any(text in player for text in tasks)
    archive = zipfile.ZipFile(io.BytesIO(gclient.get("/api/public/demo-1/zip").content))
    assert "miniworlds.json" not in archive.namelist()  # Katalogaufgaben wandern nicht in den Editor-Export
    assert preview()["plan"]["demo-1"]["action"] == "unchanged"
    eid = found["entries"][0]["id"]
    path = f"/api/teacher/gallery-entries/{eid}"
    assert gclient.patch(path, json={"title": "Mein Titel", "featured": True}, headers=headers).is_success
    assert gclient.post(path + "/cover", files={"file": ("cover.png", PNG, "image/png")}, headers=headers).is_success
    publish("Neuer Titel")
    stale = preview()
    assert "title" not in stale["plan"]["demo-1"]["fields"]
    assert stale["plan"]["demo-2"]["fields"] == ["title"]
    metadata = {"journal": [], "tasks": ["Programmiere eine eigene Figur."], "tasksDone": {}}
    (repo / "miniworlds.json").write_text(json.dumps(metadata))
    _git(repo, "add", "miniworlds.json")
    (repo / "main.py").write_text("print(42)\n")
    _git(repo, "commit", "-am", "change")
    publish("Neuer Titel")
    assert sync(stale).status_code == 409
    result = sync(preview()).json()
    assert len(result["updated"]) == 2 and not result["failed"]
    archive = zipfile.ZipFile(io.BytesIO(gclient.get("/api/public/demo-1/zip").content))
    assert json.loads(archive.read("miniworlds.json")) == metadata
    assert gclient.get("/api/public/demo-1").json()["save"]["source"] == "print(42)\n"
    first = gclient.get("/api/gallery/demo-1").json()["entry"]
    assert first["title"] == "Mein Titel" and first["featured"]
    assert gclient.get(first["preview_url"]).content == PNG
    assert gclient.get("/api/gallery/demo-2").json()["entry"]["title"] == "Neuer Titel 2"
    assert not sync(preview()).json()["updated"]
    assert gclient.post(path + "/hide", headers=headers).is_success
    assert preview()["plan"]["demo-1"]["action"] == "protected"
    assert "Mein Titel" not in gclient.get("/player?public=demo-2").text
    headers["X-CSRF-Token"] = make_teacher(gclient, email="andere@schule.de")
    assert preview()["plan"]["demo-2"]["action"] == "protected"
    catalog.write_text(json.dumps({"examples": [{"name": "unvollstaendig"}]}))
    assert gclient.post(endpoint, json={"preview": True}, headers=headers).status_code == 502


def test_catalog_adopts_legacy_placeholders_only(gclient, gteacher, gsettings, tmp_path):
    url = make_repo(tmp_path)
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path / "exrepo", text=True).strip()
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps({"examples": [
        {"name": slug, "repo_url": url, "commit": sha, "category": "test", "title": "Neu", "tags": ["leicht"]}
        for slug in ("manuell", "katalog")]}))
    gsettings.gallery_catalog_url = catalog.as_uri()
    for slug, text in (("manuell", "Mein Text"), ("katalog", "Beispiel „Alt“ (Kategorie test) aus miniworlds_examples")):
        assert post_entry(gclient, gteacher, url, title="Alt", slug=slug, category="test", description=text).is_success
    endpoint = "/api/teacher/gallery-entries/from-catalog-all"
    headers = {"X-CSRF-Token": gteacher}
    plan = gclient.post(endpoint, json={"preview": True}, headers=headers).json()
    assert plan["plan"]["manuell"]["action"] == "protected"
    assert gclient.post(endpoint, json={"revision": plan["revision"]}, headers=headers).json()["updated"] == ["katalog"]
    assert gclient.get("/api/gallery/katalog").json()["entry"]["tags"] == ["leicht"]


def test_launch_page_and_gallery_html(gclient, gsettings):
    gsettings.base_url = "https://backend.editor.opencoding.de"
    r = gclient.get("/", headers={"host": "miniworlds.opencoding.de"})
    assert r.status_code == 200 and "editor.opencoding.de" in r.text and "gallery.miniworlds.opencoding.de" in r.text
    assert 'href="https://miniworldmaker.de/de/" target="_blank" rel="noopener">Dokumentation</a>' in r.text
    assert 'href="https://github.com/asbl/miniworlds" target="_blank" rel="noopener">GitHub-Repository</a>' in r.text
    r = gclient.get("/", headers={"host": "backend.editor.opencoding.de"}, follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "https://miniworlds.opencoding.de/"
    r = gclient.get("/play", headers={"host": "backend.editor.opencoding.de"}, follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "https://editor.opencoding.de/?project-code=1"
    r = gclient.get("/", follow_redirects=False)
    assert r.status_code in (302, 307) and r.headers["location"].startswith("/play")
    r = gclient.get("/gallery")
    assert r.status_code == 200 and r.headers["cache-control"] == "public, max-age=60" and "g-grid" in r.text


def test_gallery_hosts_show_gallery_at_root(gclient):
    # Die Galerie-Subdomain (und ihre deutsche Alias-Schreibweise) darf nicht zum Editor weiterleiten.
    for host in ("gallery.miniworlds.opencoding.de", "gallerie.miniworlds.opencoding.de",
                 "GALLERIE.miniworlds.opencoding.de:443"):
        r = gclient.get("/", headers={"host": host}, follow_redirects=False)
        assert r.status_code == 200 and "g-grid" in r.text, (host, r.status_code, r.headers.get("location"))
        assert "weitergeleitet" not in r.text.lower()


def test_gallery_hosts_setting(gsettings):
    assert gsettings.gallery_hosts() == {
        "gallery.miniworlds.opencoding.de", "gallerie.miniworlds.opencoding.de"}
    gsettings.gallery_host_aliases = " galerie.example.org:8443 , ,another.example.org "
    assert gsettings.gallery_hosts() == {
        "gallery.miniworlds.opencoding.de", "galerie.example.org", "another.example.org"}


def test_backfill_creates_hidden_entries(gclient, gteacher):
    p = create_project(gclient, gteacher)[0]
    token = student_token(gclient, p["code"])
    gclient.put("/api/play/save", json={"source": "print(1)", "db": None}, headers=auth(token))
    rid = gclient.post("/api/play/share-request", json={"declaration_accepted": True}, headers=auth(token)).json()["id"]
    gclient.post(f"/api/teacher/share-requests/{rid}/approve", json={"slug": "backfill-me"}, headers={"X-CSRF-Token": gteacher})
    assert gclient.get("/api/gallery").json()["entries"] == []
    r = gclient.post("/api/teacher/gallery-entries/backfill", json={}, headers={"X-CSRF-Token": gteacher})
    assert r.status_code == 200 and r.json()["created"] == 1
    # versteckt → nicht öffentlich
    assert gclient.get("/api/gallery").json()["entries"] == []
    own = gclient.get("/api/teacher/gallery-entries", headers={"X-CSRF-Token": gteacher}).json()["entries"]
    assert [e["slug"] for e in own] == ["backfill-me"] and own[0]["status"] == "hidden"


def test_delete_import_removes_project(gclient, gteacher, tmp_path):
    url = make_repo(tmp_path)
    e = post_entry(gclient, gteacher, url, mode="import", slug="weg-damit").json()["entry"]
    r = gclient.delete(f"/api/teacher/gallery-entries/{e['id']}", headers={"X-CSRF-Token": gteacher})
    assert r.status_code == 200
    assert gclient.get("/p/weg-damit").status_code == 404
    assert gclient.get("/api/teacher/gallery-entries", headers={"X-CSRF-Token": gteacher}).json()["entries"] == []


def test_screenshot_cover_priority_and_short_description(gclient, gteacher, tmp_path):
    url = make_repo(tmp_path)
    repo = tmp_path / "exrepo"
    (repo / "README.md").write_text("# Titel\n\n![Badge](x.png)\n\nFange die **Äpfel** ein.\n\nMehr Text.\n")
    (repo / "main.py").write_text("from miniworlds import *\ndef on_key_down(self, key): pass\n# mouse.x nur im Kommentar\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "readme")
    headers = {"X-CSRF-Token": gteacher}
    # Katalog-Platzhalter zählt nicht als Beschreibung
    e = post_entry(gclient, gteacher, url, slug="aepfel", description="Beispiel „aepfel“ (Kategorie x) aus miniworlds_examples").json()["entry"]
    assert e["short_description"] == "Fange die Äpfel ein. Steuerung: Tastatur."
    base = f"/api/teacher/gallery-entries/{e['id']}"
    r = gclient.patch(base, json={"short_description": "  Eigener\ntext "}, headers=headers)
    assert r.json()["entry"]["short_description"] == "Eigener text"
    r = gclient.patch(base, json={"short_description": ""}, headers=headers)
    assert r.json()["entry"]["short_description"].startswith("Fange")

    shot = PNG + b"shot" * 400_000  # über dem allgemeinen 1-MiB-Limit
    own = PNG + b"own"
    assert gclient.get("/api/gallery/aepfel/cover").content == PNG  # erstes Bild
    item = gclient.get("/api/gallery/aepfel").json()["entry"]
    assert item["preview_url"] == "/api/gallery/aepfel/cover" and item["uses_keyboard"]
    r = gclient.post(base + "/screenshot", files={"file": ("s.png", shot)}, headers=headers)
    assert r.status_code == 200, r.text
    assert gclient.get("/api/gallery/aepfel/cover").content == shot
    assert gclient.get("/api/gallery/aepfel").json()["entry"]["preview_url"] == "/api/gallery/aepfel/cover"
    gclient.post(base + "/cover", files={"file": ("c.png", own)}, headers=headers)
    assert gclient.get("/api/gallery/aepfel/cover").content == own
    gclient.delete(base + "/cover", headers=headers)
    assert gclient.get("/api/gallery/aepfel/cover").content == shot
    assert gclient.post(base + "/screenshot", files={"file": ("s.jpg", b"\xff\xd8\xff" + b"0" * 20)}, headers=headers).status_code == 400

    # geänderter Stand: alter Screenshot wird verworfen
    (repo / "main.py").write_text("from miniworlds import *\n")
    _git(repo, "commit", "-aqm", "neu")
    assert gclient.post(base + "/refresh", headers=headers).status_code == 200
    assert gclient.get("/api/gallery/aepfel/cover").content == PNG


def test_processing_sketches_import_separately_and_replace_collection(gclient, gteacher, tmp_path, gsettings, monkeypatch):
    url = make_repo(tmp_path)
    repo = tmp_path / "exrepo"
    (repo / "01 World.py").write_text("print('first sketch')\n")
    (repo / "02.py").write_text("print('second sketch')\n")
    (repo / "03.py").write_text("print('third sketch')\n")
    (repo / "covers").mkdir()
    cover = PNG + b"cover"
    (repo / "covers" / "01 World.png").write_bytes(cover)
    (repo / "covers" / "02.png").write_bytes(PNG)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "sketches")
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    catalog = tmp_path / "gallery.json"
    catalog.write_text(json.dumps({"examples": [
        {"name": f"exrepo-{n:02}", "repo_url": url, "commit": sha, "category": "processing",
         "repo_path": path, "tags": ["objects_first", "sketch"]}
        for n, path in enumerate(("01 World.py", "02.py", "03.py"), 1)
    ]}))
    gsettings.gallery_catalog_url = catalog.as_uri()
    headers = {"X-CSRF-Token": gteacher}
    old = post_entry(gclient, gteacher, url, slug="exrepo", category="processing")
    assert old.status_code == 200
    bulk = "/api/teacher/gallery-entries/from-catalog-all"
    response = gclient.post(bulk, json={"limit": 1}, headers=headers)
    assert response.status_code == 200 and not response.json()["failed"]
    assert gclient.get("/api/gallery/exrepo").status_code == 200
    files = gclient.get("/api/public/exrepo-01").json()["save"]["files"]
    assert set(files) == {"main.py", "project.toml", "LICENSE.md", "images/bild.png", "cover.png"}
    assert gclient.get("/api/public/exrepo-01").json()["save"]["source"] == "print('first sketch')\n"
    assert gclient.get("/api/gallery/exrepo-01/cover").content == cover
    assert gclient.get("/api/gallery/exrepo-01").json()["entry"]["preview_url"] == "/api/gallery/exrepo-01/cover"
    from app.routes import gallery_entries_api
    original_clone = gallery_entries_api.clone_checkout
    clone_calls = []

    def clone(*args):
        clone_calls.append(args[0])
        return original_clone(*args)

    monkeypatch.setattr(gallery_entries_api, "clone_checkout", clone)
    response = gclient.post(bulk, json={}, headers=headers)
    assert response.status_code == 200 and not response.json()["failed"]
    assert clone_calls == [url]
    assert gclient.get("/api/gallery/exrepo").status_code == 404
    for category in ("processing", "objects_first"):
        result = gclient.get("/api/gallery", params={"category": category}).json()
        assert {entry["slug"] for entry in result["entries"]} == {"exrepo-01", "exrepo-02", "exrepo-03"}
        assert {"processing", "objects_first"} <= set(result["categories"])


def test_processing_collection_and_tag_search(gclient, gteacher, tmp_path):
    url = make_repo(tmp_path)
    old = post_entry(gclient, gteacher, url, slug="miniworlds-ex-processing", title="Processing-Beispiele",
                     category="processing", description="Starten zeigt nur ein leeres Fenster.")
    assert old.status_code == 200
    sketch = post_entry(gclient, gteacher, url, repo_path="main.py", slug="skizze", title="Erste Welt",
                        category="processing", tags="leicht,physik", description="Ein Kreis fällt.")
    assert sketch.status_code == 200

    overview = gclient.get("/api/gallery").json()["entries"]
    collection = next(entry for entry in overview if entry["slug"] == "miniworlds-ex-processing")
    assert collection["collection_query"] == "?category=processing&sort=title"
    assert "leeres Fenster" not in collection["short_description"]
    page = gclient.get("/p/miniworlds-ex-processing")
    assert "Skizzen entdecken" in page.text and "Projekt starten" not in page.text

    for params in ({"category": "processing"}, {"q": "physik leicht"}, {"q": "Kreis physik"}):
        found = gclient.get("/api/gallery", params=params).json()["entries"]
        assert [entry["slug"] for entry in found] == ["skizze"]
    assert gclient.get("/api/gallery", params={"q": "%"}).json()["total"] == 0
