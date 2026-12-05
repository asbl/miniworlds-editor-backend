from __future__ import annotations

from .conftest import create_project, make_teacher


def course(client, csrf, title="Informatik 7a"):
    r = client.post("/api/teacher/courses", json={"title": title, "school_year": "2026/27"}, headers={"X-CSRF-Token": csrf})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def projects(client, csrf, **payload):
    r = client.post("/api/teacher/projects", json=payload, headers={"X-CSRF-Token": csrf})
    assert r.status_code == 200, r.text
    return r.json()["projects"]


def test_class_sheet_requires_teacher_login(client):
    response = client.get("/teacher/zettel", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"].startswith("/teacher/login?next=%2Fteacher%2Fzettel")


def test_class_sheet_lists_only_the_selected_class(client, teacher_csrf):
    cid = course(client, teacher_csrf)
    inside = projects(client, teacher_csrf, count=2, course_id=cid)
    outside = projects(client, teacher_csrf, count=1)[0]

    sheet = client.get(f"/teacher/zettel?course_id={cid}")
    assert sheet.status_code == 200
    for project in inside:
        assert project["code"] in sheet.text
        assert project["pseudonym"] in sheet.text
    assert outside["code"] not in sheet.text
    # Jeder Zettel trägt den QR-Code, der den Zugangscode zum Kopieren öffnet.
    assert "data:image/png;base64," in sheet.text
    assert "/play/card" not in sheet.text  # Nur im QR-Bild, nicht als Linktext

    nothing = client.get("/teacher/zettel?course_id=none")
    assert outside["code"] in nothing.text
    assert all(project["code"] not in nothing.text for project in inside)


def test_class_sheet_skips_teacher_examples_and_revoked_codes(client, teacher_csrf):
    cid = course(client, teacher_csrf)
    example = projects(client, teacher_csrf, project_type="teacher")[0]
    first, second = projects(client, teacher_csrf, count=2, course_id=cid)
    revoked = client.request("DELETE", "/api/teacher/projects/bulk/code", json={"ids": [first["id"]]}, headers={"X-CSRF-Token": teacher_csrf})
    assert revoked.status_code == 200, revoked.text

    sheet = client.get(f"/teacher/zettel?course_id={cid}").text
    assert second["code"] in sheet
    assert first["code"] not in sheet
    assert example["code"] not in sheet


def test_class_sheet_without_class_offers_a_picker(client, teacher_csrf):
    cid = course(client, teacher_csrf, "Physik 8b")
    page = client.get("/teacher/zettel")
    assert page.status_code == 200
    assert "Physik 8b" in page.text
    assert f"/teacher/zettel?course_id={cid}" in page.text
    assert "sheet-grid" not in page.text


def test_class_sheet_never_shows_another_teachers_class(client, client2, teacher_csrf):
    other_csrf = make_teacher(client2, email="zweite@schule.de")
    cid = course(client2, other_csrf, "Fremde Klasse")
    assert client.get(f"/teacher/zettel?course_id={cid}").status_code == 404
    # Eigene Klassen bleiben erreichbar.
    own = course(client, teacher_csrf, "Eigene Klasse")
    assert client.get(f"/teacher/zettel?course_id={own}").status_code == 200


def test_class_sheet_all_lists_every_class(client, teacher_csrf):
    cid = course(client, teacher_csrf)
    in_class = projects(client, teacher_csrf, count=1, course_id=cid)[0]
    without_class = projects(client, teacher_csrf, count=1)[0]
    sheet = client.get("/teacher/zettel?course_id=all").text
    assert in_class["code"] in sheet and without_class["code"] in sheet
    assert "Alle Klassen" in sheet


def test_account_page_requires_teacher_login(client):
    response = client.get("/teacher/konto", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == "/teacher/login?next=/teacher/konto"


def test_account_page_holds_password_keys_and_audit(client, teacher_csrf):
    page = client.get("/teacher/konto")
    assert page.status_code == 200
    for marker in ('id="password-form"', 'id="apikey-form"', 'id="audit-list"'):
        assert marker in page.text, marker
    assert 'href="/teacher/konto" aria-current="page"' in page.text


def test_dashboard_no_longer_carries_account_sections(client, teacher_csrf):
    page = client.get("/teacher")
    assert page.status_code == 200
    for marker in ('id="apikey-form"', 'id="audit-list"', 'id="password-form"',
                   'data-tab="keys"', 'data-tab="audit"'):
        assert marker not in page.text, marker
    assert 'href="/teacher/konto"' in page.text
