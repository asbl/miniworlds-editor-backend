from __future__ import annotations

import json
import shutil
from datetime import timedelta
from pathlib import Path

from sqlalchemy import func
from sqlalchemy.orm import Session

from .config import Settings
from .models import Course, MediaAsset, Project, Save, Snapshot, Submission, SubmissionVersion, TaskAssignment, Workspace, utcnow, aware
from .security import decrypt_code
from .task_data import checkbox_answers
from .yearly import get_setting

# Erlaubte Medientypen: Endung -> (MIME, Magic-Bytes-Prüfung)
ALLOWED_MEDIA: dict[str, tuple[str, bytes | None, int]] = {
    # (mime, magic prefix or None, offset)
    ".png": ("image/png", b"\x89PNG\r\n\x1a\n", 0),
    ".jpg": ("image/jpeg", b"\xff\xd8\xff", 0),
    ".jpeg": ("image/jpeg", b"\xff\xd8\xff", 0),
    ".gif": ("image/gif", b"GIF8", 0),
    ".webp": ("image/webp", b"RIFF", 0),  # + WEBP an Offset 8
    ".mp3": ("audio/mpeg", None, 0),  # ID3 oder Frame-Sync
    ".ogg": ("audio/ogg", b"OggS", 0),
    ".wav": ("audio/wav", b"RIFF", 0),
    ".mp4": ("video/mp4", b"ftyp", 4),
    ".webm": ("video/webm", b"\x1a\x45\xdf\xa3", 0),
}
MAX_MEDIA_FILE_BYTES = 25 * 1024 * 1024  # hartes Limit pro Datei

LICENSE_CHOICES = ["eigene Erstellung", "CC0", "CC-BY", "CC-BY-SA", "CC-BY-NC", "GPL/andere OSS", "andere (Freitext)"]


def _chunks(values: list[int], size: int = 500):
    """SQLite begrenzt die Anzahl der Parameter in IN()-Listen."""
    for start in range(0, len(values), size):
        yield values[start:start + size]


def _latest_version_sizes(db: Session, project_ids: list[int]) -> dict[int, int]:
    """Größe der jeweils neuesten Abgabe-Version je Projekt — konstant viele Queries."""
    sizes: dict[int, int] = {}
    for chunk in _chunks(project_ids):
        sub_ids = [row[0] for row in db.query(Submission.id).filter(Submission.project_id.in_(chunk)).all()]
        if not sub_ids:
            continue
        # Höchste Versionsnummer gewinnt; bei (alten) Duplikaten die jüngste
        # Zeile. So wird eine Version nie doppelt zum Quota gezählt.
        ranked = (
            db.query(
                SubmissionVersion.submission_id.label("submission_id"),
                SubmissionVersion.payload.label("payload"),
                func.row_number().over(
                    partition_by=SubmissionVersion.submission_id,
                    order_by=(SubmissionVersion.version.desc(), SubmissionVersion.id.desc()),
                ).label("rn"),
            )
            .filter(SubmissionVersion.submission_id.in_(sub_ids))
            .subquery()
        )
        rows = (
            db.query(Submission.project_id.label("project_id"), ranked.c.payload)
            .join(Submission, Submission.id == ranked.c.submission_id)
            .filter(ranked.c.rn == 1)
            .all()
        )
        for pid, payload in rows:
            sizes[pid] = sizes.get(pid, 0) + len(payload or b"")
    return sizes


def project_stats(db: Session, projects: list[Project]) -> dict:
    """Vorab geladene Daten für eine Liste von Projekten (Teacher-Dashboard/Export)."""
    ids = [p.id for p in projects]
    result = {"saves": {}, "media": {}, "versions": {}, "courses": {}, "workspaces": {}, "tasks": {}}
    by_id = {p.id: p for p in projects}
    for chunk in _chunks(ids):
        course_ids = {by_id[i].course_id for i in chunk if by_id[i].course_id}
        workspace_ids = {by_id[i].workspace_id for i in chunk if by_id[i].workspace_id}
        result["saves"].update(dict(db.query(Save.project_id, Save.size_bytes).filter(Save.project_id.in_(chunk)).all()))
        result["media"].update(dict(
            db.query(MediaAsset.project_id, func.coalesce(func.sum(MediaAsset.size_bytes), 0))
            .filter(MediaAsset.project_id.in_(chunk)).group_by(MediaAsset.project_id).all()
        ))
        result["tasks"].update(dict(
            db.query(TaskAssignment.project_id, func.count())
            .filter(TaskAssignment.project_id.in_(chunk)).group_by(TaskAssignment.project_id).all()
        ))
        if course_ids:
            result["courses"].update({c.id: c for c in db.query(Course).filter(Course.id.in_(course_ids)).all()})
        if workspace_ids:
            result["workspaces"].update({w.id: w for w in db.query(Workspace).filter(Workspace.id.in_(workspace_ids)).all()})
    result["versions"] = _latest_version_sizes(db, ids)
    return result


def compute_used_bytes(db: Session, project: Project, stats: dict | None = None) -> int:
    """Quota-Verbrauch: Save + Medien + aktuelle Abgabe-Versionen des Projekts."""
    if stats is not None:
        sizes = (stats["saves"].get(project.id), stats["media"].get(project.id), stats["versions"].get(project.id))
        return sum(value or 0 for value in sizes)
    save_size = db.query(Save.size_bytes).filter(Save.project_id == project.id).scalar() or 0
    media_size = db.query(func.coalesce(func.sum(MediaAsset.size_bytes), 0)).filter(MediaAsset.project_id == project.id).scalar() or 0
    return save_size + media_size + _latest_version_sizes(db, [project.id]).get(project.id, 0)


def project_access_code(p: Project, settings: Settings) -> str | None:
    return None if p.code_revoked else decrypt_code(p.code_enc, settings.secret_key)


def serialize_project(db: Session, p: Project, settings: Settings | None = None, with_code: bool = False, stats: dict | None = None) -> dict:
    from .projects import read_only_reason, code_expiry

    course = stats["courses"].get(p.course_id) if stats is not None else (db.get(Course, p.course_id) if p.course_id else None)
    reason = read_only_reason(db, p, course=course)
    expiry = code_expiry(db, p, course=course)
    workspace = stats["workspaces"].get(p.workspace_id) if stats is not None else (db.get(Workspace, p.workspace_id) if p.workspace_id else None)
    d = {
        "id": p.id,
        "title": p.title,
        "course_id": p.course_id,
        "workspace_id": p.workspace_id,
        "project_type": p.project_type,
        "pseudonym": workspace.pseudonym if workspace and p.project_type == "student" else None,
        "revision": p.revision,
        "quota_bytes": p.quota_bytes,
        "used_bytes": compute_used_bytes(db, p, stats),
        "read_only": bool(reason),
        "manual_read_only": p.read_only,
        "read_only_reason": reason,
        "created_at": aware(p.created_at).isoformat() if p.created_at else None,
        "last_save_at": aware(p.last_save_at).isoformat() if p.last_save_at else None,
        "writable_until": aware(p.writable_until).isoformat() if p.writable_until else None,
        "read_only_at": aware(p.read_only_at).isoformat() if p.read_only_at else None,
        "code_expires_at": aware(p.code_expires_at).isoformat() if p.code_expires_at else None,
        "code_revoked": p.code_revoked,
        "effective_code_expires_at": expiry.isoformat() if expiry else None,
        "code_readonly_days": p.code_readonly_days,
        "password_protected": bool(workspace and workspace.password_hash),
        "tasks_assigned": stats["tasks"].get(p.id, 0) if stats is not None else db.query(TaskAssignment).filter_by(project_id=p.id).count(),
    }
    if with_code and settings is not None:
        d["code"] = project_access_code(p, settings)
    return d


def latest_version(db: Session, submission: Submission) -> SubmissionVersion | None:
    if not submission.current_version:
        return None
    return (
        db.query(SubmissionVersion)
        .filter_by(submission_id=submission.id, version=submission.current_version)
        .first()
    )


def answers_from_version(version: SubmissionVersion | None) -> dict:
    """Antworten aus einer bereits geladenen Version (Listen laden sie gebündelt)."""
    return checkbox_answers(json.loads(version.payload)) if version else {}


def decode_answers(db: Session, submission: Submission | None) -> dict:
    if not submission:
        return {}
    return answers_from_version(latest_version(db, submission))


def default_quota(db: Session, settings: Settings) -> int:
    return int(get_setting(db, "student_default_quota", str(settings.default_quota_bytes)) or settings.default_quota_bytes)


def quota_cap(db: Session, settings: Settings) -> int:
    return int(get_setting(db, "teacher_quota_cap", str(settings.teacher_quota_cap)) or settings.teacher_quota_cap)


def project_media_dir(settings: Settings, project_id: int) -> Path:
    return Path(settings.media_root) / str(project_id)


def snapshot_media_dir(settings: Settings, snapshot_id: int) -> Path:
    return Path(settings.media_root) / "snapshots" / str(snapshot_id)


def cleanup_orphan_snapshots(db, settings):
    """Alte Reste früherer Löschungen bereinigen; unter exklusiver Speichersperre."""
    root = Path(settings.media_root) / "snapshots"
    if not root.is_dir():
        return
    retained = {str(sid) for (sid,) in db.query(Snapshot.id)}
    cutoff = (utcnow() - timedelta(days=1)).timestamp()
    for directory in root.iterdir():
        if directory.name.isdecimal() and directory.name not in retained and directory.is_dir() and directory.stat().st_mtime < cutoff:
            shutil.rmtree(directory)


def delete_project_files(settings: Settings, project_id: int) -> None:
    path = project_media_dir(settings, project_id)
    if path.exists():
        shutil.rmtree(path)


def delete_project_cascade(db: Session, settings: Settings, p: Project) -> None:
    """Löscht ein Projekt inkl. Abgaben, Save, Medien (DB + Dateien)."""
    from .models import MediaAsset, Snapshot, TaskAssignment

    # Öffentliche Kopien liegen außerhalb des Projektordners und werden nicht
    # durch die Datenbank-Cascade oder delete_project_files entfernt.
    for (snapshot_id,) in db.query(Snapshot.id).filter_by(project_id=p.id):
        path = snapshot_media_dir(settings, snapshot_id)
        if path.exists():
            shutil.rmtree(path)

    for a in db.query(TaskAssignment).filter_by(project_id=p.id).all():
        for sub in db.query(Submission).filter_by(assignment_id=a.id).all():
            db.query(SubmissionVersion).filter_by(submission_id=sub.id).delete()
            db.delete(sub)
        db.delete(a)
    db.query(Save).filter_by(project_id=p.id).delete()
    db.query(MediaAsset).filter_by(project_id=p.id).delete()
    delete_project_files(settings, p.id)
    from .gitstore import delete_repo

    delete_repo(settings, p.id)
    db.delete(p)


def check_media_head(head: bytes, ext: str) -> bool:
    """Magic-Bytes-Prüfung anhand des Datei-Anfangs."""
    spec = ALLOWED_MEDIA.get(ext)
    if not spec:
        return False
    _mime, magic, offset = spec
    if magic is None:
        # mp3: ID3-Tag oder Frame-Sync (0xFF 0xFB/0xF3/0xF2)
        return head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xFF and head[1] in (0xFB, 0xF3, 0xF2))
    if ext == ".webp":
        return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    if ext == ".wav":
        return head[:4] == b"RIFF" and head[8:12] == b"WAVE"
    return head[offset : offset + len(magic)] == magic
