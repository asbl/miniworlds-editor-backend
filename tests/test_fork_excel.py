from __future__ import annotations

import io
import re
from zipfile import ZipFile

from openpyxl import load_workbook
from sqlalchemy import text

from app.migrations import migrate

from .conftest import auth, create_project, make_teacher, student_token

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8


def test_fork_copies_save_and_media(client, teacher_csrf):
    p = create_project(client, teacher_csrf)[0]
    token = student_token(client, p["code"])
    client.put("/api/play/save", json={"source": "print('schueler')", "db": "dbdata"}, headers=auth(token))
    client.post(
        "/api/play/media",
        headers=auth(token),
        files={"file": ("b.png", io.BytesIO(PNG), "application/octet-stream")},
        data={"license": "CC0", "source": "", "license_text": ""},
    )
    r = client.post(f"/api/teacher/projects/{p['id']}/fork", json={}, headers={"X-CSRF-Token": teacher_csrf})
    assert r.status_code == 200, r.text
    fork = r.json()
    # Lehrer-Kopie hat eigenen Code und denselben Stand
    fork_token = student_token(client, fork["code"])
    d = client.get("/api/play/project", headers=auth(fork_token)).json()
    assert d["save"]["source"] == "print('schueler')"
    assert len(d["media"]) == 1 and d["media"][0]["license"] == "CC0"
    # Original unverändert; Lehrer kann Kopie bearbeiten (nicht read-only)
    r = client.put("/api/play/save", json={"source": "print('lehrer-edit')"}, headers=auth(fork_token))
    assert r.status_code == 200
    orig = client.get("/api/play/project", headers=auth(token)).json()
    assert orig["save"]["source"] == "print('schueler')"
    # Audit
    r = client.get("/api/teacher/audit", headers={"X-CSRF-Token": teacher_csrf})
    assert any(e["action"] == "project_forked" for e in r.json()["entries"])


def test_excel_export_contains_codes_no_names(client, teacher_csrf):
    ps = create_project(client, teacher_csrf, count=3)
    r = client.get("/api/teacher/projects.xlsx", headers={"X-CSRF-Token": teacher_csrf})
    assert r.status_code == 200
    assert "spreadsheetml" in r.headers["content-type"]
    wb = load_workbook(io.BytesIO(r.content))
    ws = wb.active
    header = [c.value for c in ws[1]]
    assert header[0] == "Code"
    assert header[-3:] == ["Projektart", "Pseudonym", "Echter Nutzer"]
    assert all(row[-1] is None for row in ws.iter_rows(min_row=2, values_only=True))
    codes = {ws.cell(row=i, column=1).value for i in range(2, ws.max_row + 1)}
    assert codes == {p["code"] for p in ps}

    r = client.get("/api/teacher/projects.csv", headers={"X-CSRF-Token": teacher_csrf})
    assert r.status_code == 200 and ps[0]["code"] in r.text


def test_selected_student_codes_downloads(client, client2, teacher_csrf):
    p1, p2, other = create_project(client, teacher_csrf, count=3)
    assert len({p["pseudonym"] for p in (p1, p2, other)}) == 3
    assert re.fullmatch(r"[A-ZÄÖÜ][a-zäöü]+[A-ZÄÖÜ][a-zäöü]+[0-9]{3}", p1["pseudonym"])
    params = [("id", p2["id"]), ("id", p1["id"])]
    xlsx = client.get("/api/teacher/code-downloads.xlsx", params=params)
    assert xlsx.status_code == 200, xlsx.text
    sheet = load_workbook(io.BytesIO(xlsx.content)).active
    assert list(sheet.values) == [
        ("Code", "Pseudonym", "Echter Nutzer"),
        (p2["code"], p2["pseudonym"], None),
        (p1["code"], p1["pseudonym"], None),
    ]
    cards = client.get("/api/teacher/code-downloads.docx", params=params)
    assert cards.status_code == 200, cards.text
    with ZipFile(io.BytesIO(cards.content)) as archive:
        body = archive.read("word/document.xml").decode()
        assert all(p["code"] in body and p["pseudonym"] in body for p in (p1, p2))
        assert other["code"] not in body
        assert body.count("Name ______") == 2
        assert len([name for name in archive.namelist() if name.startswith("word/media/")]) == 2
    assert client.get("/play/card").status_code == 200
    assert client2.get("/api/teacher/code-downloads.xlsx", params=params).status_code == 401
    make_teacher(client2, email="andere-lehrkraft@schule.de")
    assert client2.get("/api/teacher/code-downloads.docx", params=params).status_code == 404


def test_teacher_examples_and_pseudonymous_template_copies(client, teacher_csrf):
    headers = {"X-CSRF-Token": teacher_csrf}
    example = client.post("/api/teacher/projects", json={"project_type": "teacher", "title": "angry"}, headers=headers)
    assert example.status_code == 200, example.text
    source = example.json()["projects"][0]
    assert source["pseudonym"] is None
    response = client.post("/api/teacher/projects", json={
        "template_project_id": source["id"], "access_mode": "template_once",
    }, headers=headers)
    assert response.status_code == 200, response.text
    invite = response.json()["projects"][0]
    assert client.get("/api/teacher/template-codes").json()["codes"][0]["pseudonym"] == invite["pseudonym"]
    mapping = client.get("/api/teacher/code-downloads.xlsx", params={"id": invite["id"], "access_mode": "template_once"})
    assert mapping.status_code == 200, mapping.text
    assert list(load_workbook(io.BytesIO(mapping.content)).active.values)[1] == (invite["code"], invite["pseudonym"], None)

    claim = client.post("/api/claim", json={"code": invite["code"]}).json()
    assert claim["pseudonym"] == invite["pseudonym"]
    assert claim["personal_code"] != invite["code"]
    assert client.post("/api/claim", json={"code": invite["code"]}).status_code == 401
    sibling = client.post("/api/play/projects", json={"title": "Weiteres Projekt"}, headers=auth(claim["token"]))
    assert sibling.status_code == 200, sibling.text
    renewed = client.post(f"/api/teacher/projects/{claim['project_id']}/regenerate-code", headers=headers)
    assert renewed.status_code == 200, renewed.text
    assert renewed.json()["pseudonym"] == invite["pseudonym"]

    teachers = client.get("/api/teacher/projects", params={"project_type": "teacher"}).json()["projects"]
    students = client.get("/api/teacher/projects", params={"project_type": "student"}).json()["projects"]
    assert [(p["title"], p["pseudonym"], p["course_id"]) for p in teachers] == [("angry", None, None)]
    assert {p["id"] for p in students} == {claim["project_id"], sibling.json()["project_id"]}
    assert {p["pseudonym"] for p in students} == {invite["pseudonym"]}


def test_legacy_codes_keep_access_after_pseudonym_migration(client, teacher_csrf, app):
    headers = {"X-CSRF-Token": teacher_csrf}
    old_project = create_project(client, teacher_csrf)[0]
    old_example = client.post(f"/api/teacher/projects/{old_project['id']}/fork", headers=headers).json()
    old_invite = client.post("/api/teacher/projects", json={
        "template_project_id": old_example["id"], "access_mode": "template_once",
    }, headers=headers).json()["projects"][0]
    with app.state.engine.begin() as conn:
        conn.execute(text("DELETE FROM settings WHERE key='workspace_pseudonyms_v1'"))
        conn.execute(text("DROP INDEX ix_workspaces_pseudonym"))
        conn.execute(text("ALTER TABLE workspaces DROP COLUMN pseudonym"))
        conn.execute(text("ALTER TABLE projects DROP COLUMN project_type"))
        conn.execute(text("UPDATE template_codes SET workspace_id=NULL"))

    migrate(app.state.engine)
    student = client.post("/api/claim", json={"code": old_project["code"]}).json()
    assert student["pseudonym"]
    assert client.post("/api/claim", json={"code": old_example["code"]}).json()["pseudonym"] is None
    copied = client.post("/api/claim", json={"code": old_invite["code"]}).json()
    assert copied["pseudonym"] and copied["pseudonym"] != student["pseudonym"]
    migrate(app.state.engine)
    assert client.post("/api/claim", json={"code": old_project["code"]}).json()["pseudonym"] == student["pseudonym"]
