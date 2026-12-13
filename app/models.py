from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

ProjectType = Literal["student", "teacher"]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def aware(dt: datetime | None) -> datetime | None:
    """SQLite liefert naive Datumsangaben zurück — als UTC interpretieren."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    role: Mapped[str] = mapped_column(String(16), index=True)  # admin | teacher
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    pw_hash: Mapped[str] = mapped_column(String(255))
    school: Mapped[str | None] = mapped_column(String(255))
    disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    sessions: Mapped[list["Session"]] = relationship(cascade="all, delete-orphan")
    api_keys: Mapped[list["ApiKey"]] = relationship(cascade="all, delete-orphan")
    projects: Mapped[list["Project"]] = relationship(cascade="all, delete-orphan")
    tasks: Mapped[list["Task"]] = relationship(cascade="all, delete-orphan")


class ApiKey(Base):
    """Befristeter Schlüssel einer Lehrkraft für externe Werkzeuge (z. B. eine KI).

    Der Klartext wird nur beim Erzeugen ausgegeben; gespeichert ist der Hash.
    """

    __tablename__ = "api_keys"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    prefix: Mapped[str] = mapped_column(String(32))  # Kurzform zur Wiedererkennung in der Liste
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    scopes: Mapped[str] = mapped_column(Text, default="")  # kommaseparierte Rechtebereiche
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    def scope_set(self) -> set[str]:
        return {part for part in (self.scopes or "").split(",") if part}


class Session(Base):
    __tablename__ = "sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PasswordReset(Base):
    """Vom Admin erzeugter Einmalcode, mit dem eine Lehrkraft ein neues Passwort setzt."""
    __tablename__ = "password_resets"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TeacherInvite(Base):
    __tablename__ = "teacher_invites"
    id: Mapped[int] = mapped_column(primary_key=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    school: Mapped[str] = mapped_column(String(255))
    email: Mapped[str | None] = mapped_column(String(255))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claimed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class Course(Base):
    __tablename__ = "courses"
    id: Mapped[int] = mapped_column(primary_key=True)
    teacher_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(120))
    school_year: Mapped[str] = mapped_column(String(32), default="")
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Workspace(Base):
    """Pseudonyme Projektgruppe eines Schülers, ohne Namen oder zusätzlichen Login."""
    __tablename__ = "workspaces"
    id: Mapped[int] = mapped_column(primary_key=True)
    teacher_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    pseudonym: Mapped[str | None] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str | None] = mapped_column(String(255))
    credential_version: Mapped[int] = mapped_column(Integer, default=0)


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[int] = mapped_column(primary_key=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    code_enc: Mapped[str] = mapped_column(String(512))  # Fernet-verschlüsselt, damit Lehrer den Code erneut anzeigen kann
    code_revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    teacher_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    workspace_id: Mapped[int | None] = mapped_column(ForeignKey("workspaces.id", ondelete="SET NULL"), index=True)
    course_id: Mapped[int | None] = mapped_column(ForeignKey("courses.id", ondelete="SET NULL"), index=True)
    project_type: Mapped[str] = mapped_column(String(16), default="student")
    title: Mapped[str] = mapped_column(String(120), default="Mein Projekt")
    revision: Mapped[int] = mapped_column(Integer, default=0)
    quota_bytes: Mapped[int] = mapped_column(Integer, default=10 * 1024 * 1024)
    read_only: Mapped[bool] = mapped_column(Boolean, default=False)
    read_only_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    writable_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    code_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    code_readonly_days: Mapped[int | None] = mapped_column(Integer, default=365)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_save_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    teacher: Mapped[User] = relationship(back_populates="projects")
    assignments: Mapped[list["TaskAssignment"]] = relationship(cascade="all, delete-orphan")


class TemplateCode(Base):
    """Zugang zum Erstellen einer eigenen Kopie, kein Zugang zum Original.

    Einmalig verfällt der Code beim ersten Einlösen; wiederverwendbare Codes (`reusable`) sind für den
    Moodle-Link gedacht und werden über `/api/play/lti-bind` je Pseudonym genau einmal wirksam.
    Ein wiederverwendbarer Code darf ohne `project_id` bestehen: Dann beginnt jede Person mit einem
    leeren Projekt; `teacher_id` und `course_id` halten fest, wem der Link gehört und wohin die Kopien gehen.
    """
    __tablename__ = "template_codes"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    teacher_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    course_id: Mapped[int | None] = mapped_column(ForeignKey("courses.id", ondelete="SET NULL"), index=True)
    workspace_id: Mapped[int | None] = mapped_column(ForeignKey("workspaces.id", ondelete="SET NULL"))
    code_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    code_enc: Mapped[str] = mapped_column(String(512))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reusable: Mapped[bool] = mapped_column(Boolean, default=False)


class ExternalBinding(Base):
    """Verbindet ein Pseudonym des LTI-Dienstes mit einem Projekt: keine Namen, keine Moodle-Kennung."""
    __tablename__ = "external_bindings"
    id: Mapped[int] = mapped_column(primary_key=True)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    link_id: Mapped[int] = mapped_column(ForeignKey("template_codes.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CodeAttempt(Base):
    """Kurzlebige Fehlversuchszähler; keine IPs oder Zugangscodes im Klartext."""
    __tablename__ = "code_attempts"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    failures: Mapped[int] = mapped_column(Integer, default=0)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Save(Base):
    __tablename__ = "saves"
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    payload: Mapped[bytes] = mapped_column(LargeBinary)  # JSON: {"source": str, "db": str | null}
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    teacher_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    course_id: Mapped[int | None] = mapped_column(ForeignKey("courses.id", ondelete="SET NULL"), index=True)
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    is_template_for_new_projects: Mapped[bool] = mapped_column(Boolean, default=False)
    source_public_task_id: Mapped[int | None] = mapped_column(ForeignKey("public_tasks.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    items: Mapped[list["TaskItem"]] = relationship(cascade="all, delete-orphan", order_by="TaskItem.position")
    assignments: Mapped[list["TaskAssignment"]] = relationship(cascade="all, delete-orphan")


class TaskItem(Base):
    __tablename__ = "task_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    kind: Mapped[str] = mapped_column(String(16))  # text | checkbox
    prompt: Mapped[str] = mapped_column(Text, default="")


class TaskAssignment(Base):
    __tablename__ = "task_assignments"
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("task_id", "project_id"),)

    submission: Mapped["Submission | None"] = relationship(uselist=False, cascade="all, delete-orphan")


class Submission(Base):
    __tablename__ = "submissions"
    id: Mapped[int] = mapped_column(primary_key=True)
    assignment_id: Mapped[int] = mapped_column(ForeignKey("task_assignments.id", ondelete="CASCADE"), unique=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | submitted
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    done: Mapped[bool] = mapped_column(Boolean, default=False)
    current_version: Mapped[int] = mapped_column(Integer, default=0)

    versions: Mapped[list["SubmissionVersion"]] = relationship(
        cascade="all, delete-orphan", order_by="SubmissionVersion.version"
    )


class SubmissionVersion(Base):
    __tablename__ = "submission_versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    submission_id: Mapped[int] = mapped_column(ForeignKey("submissions.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    payload: Mapped[bytes] = mapped_column(LargeBinary)  # JSON: {item_id: {"checked": bool}}
    submitted: Mapped[bool] = mapped_column(Boolean, default=False)
    project_snapshot: Mapped[bytes | None] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class MediaAsset(Base):
    __tablename__ = "media_assets"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    stored_name: Mapped[str] = mapped_column(String(255), default="")  # <asset_id>.<ext> unter MEDIA_ROOT/<project_id>/
    orig_name: Mapped[str] = mapped_column(String(255), default="")
    mime: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[str] = mapped_column(String(64), default="")
    license: Mapped[str] = mapped_column(String(64), default="")  # Dropdown-Wert
    license_text: Mapped[str] = mapped_column(Text, default="")  # Freitext bei "andere"
    source: Mapped[str] = mapped_column(Text, default="")  # Quelle
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ShareRequest(Base):
    __tablename__ = "share_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | approved | rejected | revoked
    declaration_version: Mapped[str] = mapped_column(String(16), default="1")
    declared_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    slug: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Snapshot(Base):
    __tablename__ = "snapshots"
    id: Mapped[int] = mapped_column(primary_key=True)
    share_request_id: Mapped[int] = mapped_column(ForeignKey("share_requests.id", ondelete="CASCADE"))
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    active: Mapped[bool] = mapped_column(Boolean, default=True)  # False nach Widerruf
    payload: Mapped[bytes] = mapped_column(LargeBinary)  # JSON: save + media-Metadaten + Lizenzen (gefroren)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PublicTask(Base):
    __tablename__ = "public_tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    items: Mapped[bytes] = mapped_column(LargeBinary)  # JSON-Liste der Items (gefroren)
    author_alias: Mapped[str] = mapped_column(String(128), default="")
    school: Mapped[str | None] = mapped_column(String(255))
    license: Mapped[str] = mapped_column(String(64), default="platform-intern")
    example_slug: Mapped[str | None] = mapped_column(String(64))  # öffentliches Beispielprojekt (/p/<slug>), zu dem die Aufgabe gehört
    status: Mapped[str] = mapped_column(String(16), default="published", index=True)  # published | hidden
    published_by: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class GalleryEntry(Base):
    """Sichtbarer Eintrag der öffentlichen Galerie (gallery.miniworlds.opencoding.de).

    Quelle ist entweder ein eingefrorener Snapshot (Schüler-Freigabe oder Lehrer-Projekt,
    ``source_type="snapshot"``) oder ein GitHub-Beispiel (``source_type="github"``), das
    als Link (``mode="link"``) oder importiert und eingefroren (``mode="import"``) vorliegt.
    """

    __tablename__ = "gallery_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    short_description: Mapped[str] = mapped_column(String(300), default="")  # Kurzbeschreibung für die Karte: was erwartet beim Klick auf „Starten“
    category: Mapped[str] = mapped_column(String(64), default="", index=True)
    tags: Mapped[str] = mapped_column(String(255), default="")  # kommagetrennt
    source_type: Mapped[str] = mapped_column(String(16))  # snapshot | github
    mode: Mapped[str] = mapped_column(String(8), default="import")  # github: import | link
    snapshot_id: Mapped[int | None] = mapped_column(ForeignKey("snapshots.id", ondelete="SET NULL"), index=True)
    import_project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), index=True)
    repo_url: Mapped[str | None] = mapped_column(String(255))
    repo_path: Mapped[str | None] = mapped_column(String(255))
    commit_sha: Mapped[str | None] = mapped_column(String(64))
    files_manifest: Mapped[str] = mapped_column(Text, default="")  # JSON: Pfad -> sha256
    catalog_data: Mapped[dict | None] = mapped_column(JSON)
    author_alias: Mapped[str] = mapped_column(String(128), default="")
    license: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(16), default="published", index=True)  # published | hidden
    featured: Mapped[bool] = mapped_column(Boolean, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    cover: Mapped[bytes | None] = mapped_column(LargeBinary)  # manuell hochgeladenes Cover (hat Vorrang)
    cover_mime: Mapped[str] = mapped_column(String(64), default="")
    cover_asset_id: Mapped[int | None] = mapped_column(Integer)  # erstes Bild des Snapshots (automatisch)
    screenshot: Mapped[bytes | None] = mapped_column(LargeBinary)  # Screenshot des gestarteten Programms (asynchron erzeugt)
    screenshot_mime: Mapped[str] = mapped_column(String(64), default="")
    screenshot_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_by: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    teacher_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    actor_type: Mapped[str] = mapped_column(String(16))  # admin | teacher | code | system
    actor_ref: Mapped[str] = mapped_column(String(255), default="")
    action: Mapped[str] = mapped_column(String(64))
    target: Mapped[str] = mapped_column(String(128), default="")
    meta: Mapped[dict | None] = mapped_column(JSON)


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(255))
