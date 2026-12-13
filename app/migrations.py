"""Idempotente Schema- und Datenschutzmigrationen für SQLite-Installationen."""
import json
import zlib

from sqlalchemy import inspect, text

from .pseudonyms import available_pseudonym
from .task_data import checkbox_answers, clean_snapshot, information_items


def remove_text_answers(conn):
    conn.execute(text("UPDATE task_items SET kind='text' WHERE kind='textarea'"))
    for vid, payload, snapshot in conn.execute(text("SELECT id, payload, project_snapshot FROM submission_versions")):
        cleaned = json.dumps(checkbox_answers(json.loads(payload))).encode()
        frozen = snapshot
        if snapshot is not None:
            # Read the raw snapshot here so the migration actually rewrites removed types.
            original = json.loads(zlib.decompress(snapshot))
            sanitized = clean_snapshot(original)
            if sanitized != original:
                frozen = zlib.compress(json.dumps(sanitized, ensure_ascii=False).encode())
        if json.loads(payload) != json.loads(cleaned) or frozen != snapshot:
            conn.execute(text("UPDATE submission_versions SET payload=:payload, project_snapshot=:snapshot WHERE id=:id"),
                         {"payload": cleaned, "snapshot": frozen, "id": vid})
    for pid, payload in conn.execute(text("SELECT id, items FROM public_tasks")):
        original = json.loads(payload)
        cleaned = information_items(original)
        if cleaned != original:
            conn.execute(text("UPDATE public_tasks SET items=:items WHERE id=:id"),
                         {"items": json.dumps(cleaned, ensure_ascii=False).encode(), "id": pid})


def backfill_pseudonyms(conn):
    conn.execute(text("""
        UPDATE projects SET project_type='teacher'
        WHERE course_id IS NULL AND (
            id IN (SELECT import_project_id FROM gallery_entries WHERE source_type='github')
            OR 'project:' || id IN (SELECT target FROM audit_log WHERE action='offer_created')
            OR id IN (SELECT json_extract(meta, '$.fork') FROM audit_log WHERE action='project_forked')
        )
    """))
    for (wid,) in conn.execute(text("""
        SELECT DISTINCT workspaces.id FROM workspaces JOIN projects ON projects.workspace_id=workspaces.id
        WHERE projects.project_type='student' AND workspaces.pseudonym IS NULL
    """)).all():
        conn.execute(text("UPDATE workspaces SET pseudonym=:pseudonym WHERE id=:id"),
                     {"id": wid, "pseudonym": available_pseudonym(conn)})
    for cid, tid in conn.execute(text("""
        SELECT template_codes.id, projects.teacher_id
        FROM template_codes JOIN projects ON template_codes.project_id=projects.id
        WHERE reusable=0 AND used_at IS NULL AND template_codes.workspace_id IS NULL
    """)).all():
        result = conn.execute(text("""
            INSERT INTO workspaces (teacher_id, credential_version, pseudonym) VALUES (:teacher, 0, :pseudonym)
        """), {"teacher": tid, "pseudonym": available_pseudonym(conn)})
        conn.execute(text("UPDATE template_codes SET workspace_id=:workspace WHERE id=:id"),
                     {"id": cid, "workspace": result.lastrowid})


def allow_empty_template_codes(conn):
    """Moodle-Links dürfen ohne Startprojekt ausgestellt werden.

    SQLite kann `NOT NULL` nicht aufheben, deshalb wird die Tabelle neu aufgebaut. Das Ziel-Schema
    kommt aus dem Modell, damit spätere Spalten und `ON DELETE`-Regeln nicht auseinanderlaufen. Der
    Tausch würde die Moodle-Zuordnungen in `external_bindings` mitlöschen (ON DELETE CASCADE); sie
    werden gesichert und unverändert zurückgeschrieben — sonst bekämen angemeldete Kinder neue Projekte.

    `CREATE TABLE` läuft bei SQLite außerhalb der Transaktion (erst DML beginnt sie). Ein Abbruch
    hinterlässt daher die Zwischentabellen; sie werden zu Beginn verworfen, damit der Start nicht
    dauerhaft an „table ... already exists“ scheitert.
    """
    from sqlalchemy.schema import CreateIndex, CreateTable

    from .models import TemplateCode

    inspector = inspect(conn)
    columns = {c["name"]: c for c in inspector.get_columns("template_codes")}
    if columns.get("project_id", {}).get("nullable"):
        return
    conn.execute(text("DROP TABLE IF EXISTS template_codes_new"))
    conn.execute(text("DROP TABLE IF EXISTS temp.bindings_keep"))
    bindings = "id, key_hash, link_id, project_id, created_at"
    conn.execute(text(f"CREATE TEMP TABLE bindings_keep AS SELECT {bindings} FROM external_bindings"))

    target = TemplateCode.__table__
    ddl = str(CreateTable(target).compile(dialect=conn.dialect)).strip()
    conn.execute(text(ddl.replace("CREATE TABLE template_codes", "CREATE TABLE template_codes_new", 1)))

    derived = {"teacher_id", "course_id"}
    carried, selected = [], []
    for column in target.columns:
        name = column.name
        carried.append(name)
        if name in columns:
            selected.append(f"tc.{name}")
        elif name in derived:
            selected.append(f"(SELECT {name} FROM projects WHERE projects.id = tc.project_id)")
        else:
            raise ValueError(f"template_codes: Spalte {name} fehlt und lässt sich nicht ableiten.")
    conn.execute(text(f"INSERT INTO template_codes_new ({', '.join(carried)}) SELECT {', '.join(selected)} FROM template_codes tc"))
    conn.execute(text("DROP TABLE template_codes"))
    conn.execute(text("ALTER TABLE template_codes_new RENAME TO template_codes"))
    # Indizes erst nach dem Tausch: ihre Namen sind in SQLite datenbankweit eindeutig und noch
    # von der alten Tabelle belegt.
    for index in target.indexes:
        conn.execute(text(str(CreateIndex(index))))
    conn.execute(text(f"INSERT OR REPLACE INTO external_bindings ({bindings}) SELECT {bindings} FROM bindings_keep"))
    conn.execute(text("DROP TABLE bindings_keep"))


def migrate(engine) -> None:
    additions = {
        "audit_log": {"teacher_id": "INTEGER REFERENCES users(id) ON DELETE CASCADE"},
        "projects": {
            "code_revoked": "BOOLEAN NOT NULL DEFAULT 0",
            "read_only_at": "DATETIME",
            "writable_until": "DATETIME",
            "code_expires_at": "DATETIME",
            "code_readonly_days": "INTEGER DEFAULT 365",
            "workspace_id": "INTEGER REFERENCES workspaces(id) ON DELETE SET NULL",
            "course_id": "INTEGER REFERENCES courses(id) ON DELETE SET NULL",
            "project_type": "VARCHAR(16) NOT NULL DEFAULT 'student'",
            "title": "VARCHAR(120) NOT NULL DEFAULT 'Mein Projekt'",
            "revision": "INTEGER NOT NULL DEFAULT 0",
        },
        "tasks": {
            "source_public_task_id": "INTEGER REFERENCES public_tasks(id) ON DELETE SET NULL",
            "course_id": "INTEGER REFERENCES courses(id) ON DELETE SET NULL",
        },
        "submission_versions": {"project_snapshot": "BLOB"},
        "public_tasks": {"example_slug": "VARCHAR(64)"},
        "workspaces": {"password_hash": "VARCHAR(255)", "credential_version": "INTEGER NOT NULL DEFAULT 0",
                       "pseudonym": "VARCHAR(64)"},
        "courses": {"archived_at": "DATETIME"},
        "template_codes": {"reusable": "BOOLEAN NOT NULL DEFAULT 0",
                           "workspace_id": "INTEGER REFERENCES workspaces(id) ON DELETE SET NULL"},
        "gallery_entries": {
            "catalog_data": "JSON",
            "short_description": "VARCHAR(300) NOT NULL DEFAULT ''",
            "screenshot": "BLOB",
            "screenshot_mime": "VARCHAR(64) NOT NULL DEFAULT ''",
            "screenshot_at": "DATETIME",
        },
    }
    with engine.begin() as conn:
        # Git-Remotes wurden entfernt; gespeicherte Zugriffstokens nicht aufbewahren.
        conn.execute(text("DROP TABLE IF EXISTS project_remotes"))
        for column in ("teacher_note", "feedback", "reviewed_at"):
            if column in {c["name"] for c in inspect(conn).get_columns("submissions")}:
                conn.execute(text(f"ALTER TABLE submissions DROP COLUMN {column}"))
        # Alte Notizen auch aus dem Audit entfernen; keine Rückmeldungen aufbewahren.
        for aid, meta in conn.execute(text("SELECT id, meta FROM audit_log WHERE meta IS NOT NULL")).all():
            data = json.loads(meta) if isinstance(meta, str) else meta
            if isinstance(data, dict) and any(k in data for k in ("teacher_note", "feedback")):
                for key in ("teacher_note", "feedback"):
                    data.pop(key, None)
                conn.execute(text("UPDATE audit_log SET meta=:meta WHERE id=:id"), {"meta": json.dumps(data), "id": aid})
        for table, columns in additions.items():
            existing = {c["name"] for c in inspect(conn).get_columns(table)}
            for name, definition in columns.items():
                if name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {definition}"))
        allow_empty_template_codes(conn)
        # Bestehende Codes erhalten jeweils einen eigenen, namenlosen Arbeitsbereich.
        conn.execute(text("UPDATE projects SET read_only_at=CURRENT_TIMESTAMP WHERE read_only=1 AND read_only_at IS NULL"))
        conn.execute(text("UPDATE courses SET archived_at=CURRENT_TIMESTAMP WHERE archived=1 AND archived_at IS NULL"))
        for pid, teacher_id in conn.execute(text("SELECT id, teacher_id FROM projects WHERE workspace_id IS NULL")).all():
            result = conn.execute(text("INSERT INTO workspaces (teacher_id, credential_version) VALUES (:teacher, 0)"), {"teacher": teacher_id})
            conn.execute(text("UPDATE projects SET workspace_id=:workspace WHERE id=:pid"), {"workspace": result.lastrowid, "pid": pid})
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_workspaces_pseudonym ON workspaces (pseudonym)"))
        if conn.execute(text("SELECT value FROM settings WHERE key='workspace_pseudonyms_v1'")).scalar() != "1":
            backfill_pseudonyms(conn)
            conn.execute(text("INSERT INTO settings (key, value) VALUES ('workspace_pseudonyms_v1', '1')"))
        # Auch bestehende Datenbanken bekommen die Indizes der Hot Paths. Die
        # Namen entsprechen denen aus models.py, damit create_all() sie nicht
        # ein zweites Mal anlegt.
        for table, column in (
            ("projects", "course_id"), ("projects", "workspace_id"), ("projects", "teacher_id"),
            ("tasks", "course_id"), ("tasks", "teacher_id"),
            ("task_items", "task_id"), ("task_assignments", "task_id"), ("task_assignments", "project_id"),
            ("submissions", "project_id"), ("submission_versions", "submission_id"),
            ("gallery_entries", "status"), ("public_tasks", "status"),
            ("audit_log", "teacher_id"),
            ("template_codes", "teacher_id"), ("template_codes", "course_id"),
        ):
            conn.execute(text(f"CREATE INDEX IF NOT EXISTS ix_{table}_{column} ON {table} ({column})"))
        if conn.execute(text("SELECT value FROM settings WHERE key='technical_audit_v1'")).scalar() != "1":
            from .audit import audit_meta
            users = {email: (uid, role) for uid, email, role in conn.execute(text("SELECT id, email, role FROM users"))}
            users_by_id = {uid: role for uid, role in users.values()}
            owners = dict(conn.execute(text("SELECT id, teacher_id FROM projects")).all())
            for aid, kind, ref, target, meta in conn.execute(text("SELECT id, actor_type, actor_ref, target, meta FROM audit_log")).all():
                ref, target = ref or "", target or ""
                owner = None
                if ref in users:
                    uid, role = users[ref]
                    ref = f"user:{uid}"
                    owner = uid if role == "teacher" else None
                elif ref.startswith("user:") and ref.split(":", 1)[1].isdecimal():
                    uid = int(ref.split(":", 1)[1])
                    owner = uid if users_by_id.get(uid) == "teacher" else None
                elif kind == "code" and ref.startswith("project:"):
                    owner = owners.get(int(ref.split(":", 1)[1]))
                elif kind == "system" and target.startswith("project:"):
                    owner = owners.get(int(target.split(":", 1)[1]))
                    ref = ""
                else:
                    ref = ""
                data = json.loads(meta) if isinstance(meta, str) else meta
                if "://" in target or target.startswith("git@"):
                    target = ref if ref.startswith("project:") else ""
                conn.execute(text("UPDATE audit_log SET actor_ref=:ref, teacher_id=:owner, target=:target, meta=:meta WHERE id=:id"),
                             {"ref": ref, "owner": owner, "target": target, "meta": json.dumps(audit_meta(data)), "id": aid})
            conn.execute(text("INSERT OR REPLACE INTO settings (key, value) VALUES ('technical_audit_v1', '1')"))
        if conn.execute(text("SELECT value FROM settings WHERE key='checkbox_only_v1'")).scalar() != "1":
            remove_text_answers(conn)
            conn.execute(text("INSERT OR REPLACE INTO settings (key, value) VALUES ('checkbox_only_v1', '1')"))
