"""Angebot aus dem Editor: Lehrer legt Projekt (+ Aufgabe) an und veröffentlicht es optional direkt.

Der Editor selbst hat keine Lehrer-Cookies; die Seite /teacher/offer bestätigt dem Editor per
postMessage die Lehrer-Session und schickt das Angebot an diesen Endpoint."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..audit import log_audit
from ..config import Settings
from ..deps import get_db, get_settings, require_csrf, require_teacher
from ..editor_files import save_payload
from ..models import Task, TaskAssignment, TaskItem, Submission, User
from ..projects import new_project, owned_course, store_save
from ..services import default_quota
from .gallery_api import publish_task_record
from .share_api import publish_project_now

router = APIRouter(prefix="/api/teacher", tags=["offer"], dependencies=[Depends(require_teacher), Depends(require_csrf)])


class OfferItem(BaseModel):
    kind: str = Field(pattern="^(text|checkbox)$")
    prompt: str = Field(min_length=1, max_length=2000)


class OfferTaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    description: str = ""
    items: list[OfferItem] = Field(default_factory=list, max_length=200)


class OfferSaveIn(BaseModel):
    source: str = ""
    db: str | None = None
    files: dict[str, str] | None = None


class OfferIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    save: OfferSaveIn
    task: OfferTaskIn | None = None
    course_id: int | None = None
    declaration_accepted: bool = False
    publish_project: bool = False
    slug: str | None = None
    publish_task: bool = False
    task_slug: str | None = None
    author_alias: str | None = None
    license: str | None = None


@router.post("/offers")
def create_offer(
    body: OfferIn,
    teacher: User = Depends(require_teacher),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    owned_course(db, teacher.id, body.course_id)
    title = body.title.strip()
    # Save-Payload genauso validieren wie beim normalen Speichern im Editor.
    data = save_payload(body.save.source, body.save.db, body.save.files)
    payload = json.dumps(data, ensure_ascii=False).encode()
    if len(payload) > default_quota(db, settings):
        raise HTTPException(413, "Das Projekt überschreitet den Speicherplatz für neue Projekte.")
    if body.publish_project and not body.declaration_accepted:
        raise HTTPException(400, "Die Versicherung muss bestätigt werden")
    if body.publish_task and body.task is None:
        raise HTTPException(422, "publish_task ohne Aufgabe")

    p, code = new_project(db, settings, teacher.id, body.course_id, title=title,
                          project_type="teacher" if body.course_id is None else "student")
    pid = p.id
    snap_id = None
    try:
        store_save(db, p, payload, p.revision)

        task = None
        if body.task is not None:
            task = Task(teacher_id=teacher.id, course_id=body.course_id, title=body.task.title.strip(),
                        description=body.task.description)
            db.add(task)
            db.flush()
            for position, item in enumerate(body.task.items):
                db.add(TaskItem(task_id=task.id, kind=item.kind, prompt=item.prompt, position=position))
            assignment = TaskAssignment(task_id=task.id, project_id=pid)
            db.add(assignment)
            db.flush()
            db.add(Submission(assignment_id=assignment.id, project_id=pid))

        links: dict = {}
        project_slug = None
        if body.publish_project:
            result = publish_project_now(db, settings, teacher, p, body.slug)
            snap_id = result["snapshot_id"]
            project_slug = result["slug"]
            links["project"] = result["url"]
            links["player"] = result["player_url"]
        if body.publish_task and task is not None:
            pt = publish_task_record(db, teacher, task, body.author_alias, body.license, body.task_slug,
                                     example_slug=project_slug)
            links["task"] = f"/t/{pt.slug}"
    except HTTPException:
        # Rollback allein räumt kopierte Snapshot-Dateien nicht auf — die landen sonst als Orphans auf Disk.
        db.rollback()
        from ..services import delete_project_files, snapshot_media_dir
        import shutil
        from pathlib import Path
        delete_project_files(settings, pid)
        if snap_id is not None:
            shutil.rmtree(snapshot_media_dir(settings, snap_id), ignore_errors=True)
        raise
    log_audit(db, "teacher", f"user:{teacher.id}", "offer_created", target=f"project:{pid}",
              meta={"title": title, "task": task.id if task else None, "links": links})
    db.commit()
    return {"project_id": pid, "code": code, "task_id": task.id if task else None, "links": links}
