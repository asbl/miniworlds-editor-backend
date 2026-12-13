from __future__ import annotations

import json
import base64
import re
import secrets
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..archives import project_zip
from ..audit import log_audit
from ..config import Settings
from ..deps import get_db, get_settings, get_student_project, require_admin, require_csrf, require_teacher
from ..gallery_import import PROCESSING_SKETCHES_QUERY, gallery_github_url, is_processing_collection
from ..models import GalleryEntry, MediaAsset, Project, Save, ShareRequest, Snapshot, Task, TaskAssignment, User, utcnow
from .gallery_api import publish_task_record
from ..services import compute_used_bytes, project_access_code, project_media_dir, snapshot_media_dir
from ..static_assets import static_url
from ..yearly import get_setting

router = APIRouter(tags=["share"])

TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent.parent / "templates"))
TEMPLATES.env.globals["static"] = static_url

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,59}$")

DECLARATION_TEXT = (
    "Ich versichere, dass das Programm und alle enthaltenen Bilder, Videos und Sounds "
    "keine Urheberrechte Dritter verletzen. Bei Minderjährigen bestätige ich, dass die "
    "Erziehungsberechtigten zugestimmt haben."
)


def _declaration_version(db: Session, settings: Settings) -> str:
    return get_setting(db, "declaration_version", "1") or "1"


def _serialize_request(db: Session, sr: ShareRequest, settings: Settings) -> dict:
    p = db.get(Project, sr.project_id)
    media = [
        {
            "id": a.id,
            "orig_name": a.orig_name,
            "mime": a.mime,
            "size_bytes": a.size_bytes,
            "license": a.license,
            "license_text": a.license_text,
            "source": a.source,
        }
        for a in db.query(MediaAsset).filter_by(project_id=sr.project_id).order_by(MediaAsset.id).all()
    ]
    save = db.get(Save, sr.project_id)
    return {
        "id": sr.id,
        "project_id": sr.project_id,
        "code": project_access_code(p, settings) if p else None,
        "status": sr.status,
        "slug": sr.slug,
        "declaration_version": sr.declaration_version,
        "declared_at": sr.declared_at.isoformat() if sr.declared_at else None,
        "decided_at": sr.decided_at.isoformat() if sr.decided_at else None,
        "save_size_bytes": save.size_bytes if save else 0,
        "used_bytes": compute_used_bytes(db, p) if p else 0,
        "media": media,
    }


# ---------- Schüler ----------


class ShareRequestIn(BaseModel):
    declaration_accepted: bool


@router.post("/api/play/share-request")
def create_share_request(
    body: ShareRequestIn,
    p: Project = Depends(get_student_project),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    if not body.declaration_accepted:
        raise HTTPException(400, "Die Versicherung muss bestätigt werden")
    existing = db.query(ShareRequest).filter_by(project_id=p.id, status="pending").first()
    if existing:
        raise HTTPException(409, "Es liegt bereits ein offener Antrag vor")
    sr = ShareRequest(project_id=p.id, status="pending", declaration_version=_declaration_version(db, settings))
    db.add(sr)
    db.flush()
    log_audit(db, "code", f"project:{p.id}", "share_requested", target=f"share:{sr.id}", meta={"declaration_version": sr.declaration_version})
    db.commit()
    return {"ok": True, "id": sr.id, "status": "pending", "declaration_text": DECLARATION_TEXT}


@router.get("/api/play/share-status")
def share_status(p: Project = Depends(get_student_project), db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    sr = db.query(ShareRequest).filter_by(project_id=p.id).order_by(ShareRequest.id.desc()).first()
    if not sr:
        return {"status": None, "slug": None, "declaration_text": DECLARATION_TEXT, "declaration_version": _declaration_version(db, settings)}
    snap = None
    if sr.slug:
        snap = db.query(Snapshot).filter_by(slug=sr.slug, active=True).order_by(Snapshot.version.desc()).first()
    return {
        "status": sr.status,
        "slug": sr.slug,
        "snapshot_version": snap.version if snap else None,
        "declaration_text": DECLARATION_TEXT,
        "declaration_version": sr.declaration_version,
    }


# ---------- Lehrer ----------

teacher_router = APIRouter(prefix="/api/teacher", tags=["teacher-share"], dependencies=[Depends(require_teacher), Depends(require_csrf)])


@teacher_router.get("/share-requests")
def teacher_share_requests(teacher: User = Depends(require_teacher), db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    project_ids = [p.id for p in db.query(Project).filter_by(teacher_id=teacher.id).all()]
    rows = db.query(ShareRequest).filter(ShareRequest.project_id.in_(project_ids)).order_by(ShareRequest.id.desc()).all() if project_ids else []
    return {"requests": [_serialize_request(db, r, settings) for r in rows]}


def _owned_share_request(db: Session, teacher: User, rid: int) -> ShareRequest:
    sr = db.get(ShareRequest, rid)
    if not sr:
        raise HTTPException(404, "Antrag nicht gefunden")
    p = db.get(Project, sr.project_id)
    if not p or p.teacher_id != teacher.id:
        raise HTTPException(404, "Antrag nicht gefunden")
    return sr


def _make_slug(db: Session, custom: str | None, project_id: int) -> str:
    if custom:
        slug = custom.strip().lower()
        if not SLUG_RE.match(slug):
            raise HTTPException(400, "Slug: nur a-z, 0-9, '-', 3-60 Zeichen, muss mit Buchstabe/Zahl beginnen")
        if db.query(Snapshot).filter_by(slug=slug).first():
            raise HTTPException(409, "Slug bereits vergeben")
        return slug
    while True:
        slug = f"projekt-{project_id}-{secrets.token_hex(3)}"
        if not db.query(Snapshot).filter_by(slug=slug).first():
            return slug


def _freeze_snapshot(db: Session, settings: Settings, p: Project, slug: str, sr: ShareRequest) -> Snapshot:
    """Friert den aktuellen Stand als Snapshot ein (Save + Medien + Lizenzen, Dateien kopiert)."""
    save = db.get(Save, p.id)
    media_rows = db.query(MediaAsset).filter_by(project_id=p.id).order_by(MediaAsset.id).all()
    from ..archives import media_name
    files = json.loads(save.payload).get("files") if save else None
    frozen_media = {}
    for asset in media_rows:
        if files is not None:
            name = media_name(asset.id, asset.orig_name)
            if name not in files:
                # GitHub-Importe behalten die Repo-Pfade (z. B. images/foo.png) als Schlüssel.
                name = asset.orig_name
            if name not in files:
                continue
            frozen_media[asset.id] = base64.b64decode(files[name])
        else:
            path = project_media_dir(settings, p.id) / asset.stored_name
            if not path.is_file():
                raise HTTPException(409, "Eine Mediendatei fehlt. Bitte erneut hochladen.")
            frozen_media[asset.id] = path.read_bytes()
    media_rows = [a for a in media_rows if a.id in frozen_media]
    payload = {
        "project_id": p.id,
        "frozen_at": utcnow().isoformat(),
        "save": json.loads(save.payload) if save else None,
        "media": [
            {
                "asset_id": a.id,
                "stored_name": a.stored_name,
                "orig_name": a.orig_name,
                "mime": a.mime,
                "size_bytes": len(frozen_media[a.id]),
                "license": a.license,
                "license_text": a.license_text,
                "source": a.source,
            }
            for a in media_rows
        ],
    }
    # slug ist unique — mehrere Freigaben über Zeit erzeugen neue Slugs/Versionen.
    snap = Snapshot(
        share_request_id=sr.id,
        project_id=p.id,
        slug=slug,
        version=1,
        active=True,
        payload=json.dumps(payload, ensure_ascii=False).encode(),
    )
    db.add(snap)
    db.flush()
    # Mediendateien in den Snapshot-Ordner kopieren (unabhängig vom Projekt)
    dst_dir = snapshot_media_dir(settings, snap.id)
    dst_dir.mkdir(parents=True, exist_ok=True)
    for a in media_rows:
        (dst_dir / a.stored_name).write_bytes(frozen_media[a.id])
    return snap


@teacher_router.post("/share-requests/{rid}/approve")
def approve_share(
    rid: int,
    body: dict,
    teacher: User = Depends(require_teacher),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """Freigabe eines Schüler-Antrags: friert den aktuellen Stand als Snapshot ein."""
    sr = _owned_share_request(db, teacher, rid)
    if sr.status != "pending":
        raise HTTPException(409, f"Antrag ist nicht offen (Status: {sr.status})")
    slug = _make_slug(db, body.get("slug"), sr.project_id)
    p = db.get(Project, sr.project_id)
    snap = _freeze_snapshot(db, settings, p, slug, sr)
    sr.status = "approved"
    sr.slug = slug
    sr.decided_at = utcnow()
    sr.decided_by = teacher.id
    log_audit(db, "teacher", f"user:{teacher.id}", "share_approved", target=f"share:{rid}", meta={"slug": slug, "snapshot": snap.id, "project": p.id})
    db.commit()
    return {"ok": True, "status": "approved", "slug": slug, "url": f"/p/{slug}", "snapshot_id": snap.id}


@teacher_router.post("/share-requests/{rid}/reject")
def reject_share(rid: int, teacher: User = Depends(require_teacher), db: Session = Depends(get_db)):
    sr = _owned_share_request(db, teacher, rid)
    if sr.status != "pending":
        raise HTTPException(409, "Antrag ist nicht offen")
    sr.status = "rejected"
    sr.decided_at = utcnow()
    sr.decided_by = teacher.id
    log_audit(db, "teacher", f"user:{teacher.id}", "share_rejected", target=f"share:{rid}", meta={"project": sr.project_id})
    db.commit()
    return {"ok": True, "status": "rejected"}


class FeatureIn(BaseModel):
    author_alias: str | None = None
    title: str | None = None
    category: str | None = None
    tags: str | None = None


@teacher_router.post("/share-requests/{rid}/feature")
def feature_share(
    rid: int,
    body: FeatureIn,
    teacher: User = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    """Nimmt einen genehmigten Schüler-Antrag in die öffentliche Galerie auf (nur Alias, nie Name/Code)."""
    from ..gallery_import import first_image_asset_id

    sr = _owned_share_request(db, teacher, rid)
    if sr.status != "approved" or not sr.slug:
        raise HTTPException(409, "Nur freigegebene Anträge können in die Galerie aufgenommen werden")
    snap = db.query(Snapshot).filter_by(slug=sr.slug, active=True).order_by(Snapshot.version.desc()).first()
    if not snap:
        raise HTTPException(409, "Kein aktiver Snapshot vorhanden")
    if db.query(GalleryEntry).filter_by(slug=sr.slug).first():
        raise HTTPException(409, "Für diese Freigabe existiert bereits ein Galerie-Eintrag")
    p = db.get(Project, sr.project_id)
    entry = GalleryEntry(
        slug=sr.slug,
        title=((body.title or "").strip() or (p.title if p else "") or f"Beispiel {sr.slug}")[:200],
        source_type="snapshot",
        mode="snapshot",
        snapshot_id=snap.id,
        author_alias=(body.author_alias or "")[:128],
        category=(body.category or "")[:64],
        tags=",".join(t.strip()[:32] for t in (body.tags or "").split(",") if t.strip())[:255],
        license="plattform-intern (nur kopieren)",
        status="published",
        published_by=teacher.id,
        cover_asset_id=first_image_asset_id(snap),
    )
    db.add(entry)
    log_audit(db, "teacher", f"user:{teacher.id}", "gallery_featured", target=f"gallery:{entry.id}",
              meta={"slug": sr.slug, "share": sr.id, "project": sr.project_id})
    db.commit()
    return {"ok": True, "slug": entry.slug, "url": f"/p/{entry.slug}", "player_url": f"/player?public={entry.slug}"}


@teacher_router.post("/share-requests/{rid}/revoke")
def revoke_share(rid: int, teacher: User = Depends(require_teacher), db: Session = Depends(get_db)):
    sr = _owned_share_request(db, teacher, rid)
    if sr.status != "approved":
        raise HTTPException(409, "Nur freigegebene Anträge können widerrufen werden")
    if sr.slug:
        snap = db.query(Snapshot).filter_by(slug=sr.slug, active=True).first()
        if snap:
            snap.active = False
            # Galerie-Einträge, die auf diesen Snapshot zeigen, werden mit versteckt.
            db.query(GalleryEntry).filter_by(snapshot_id=snap.id, status="published").update({"status": "hidden"})
    sr.status = "revoked"
    sr.decided_at = utcnow()
    sr.decided_by = teacher.id
    log_audit(db, "teacher", f"user:{teacher.id}", "share_revoked", target=f"share:{rid}", meta={"slug": sr.slug, "project": sr.project_id})
    db.commit()
    return {"ok": True, "status": "revoked"}


def _owned_project(db: Session, teacher: User, pid: int) -> Project:
    p = db.get(Project, pid)
    if not p or p.teacher_id != teacher.id:
        raise HTTPException(404, "Projekt nicht gefunden")
    return p


@teacher_router.get("/share-declaration")
def share_declaration(db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    return {"declaration_text": DECLARATION_TEXT, "declaration_version": _declaration_version(db, settings)}


class TeacherPublishIn(BaseModel):
    slug: str | None = None
    declaration_accepted: bool
    publish_tasks: bool = False


def publish_project_now(db: Session, settings: Settings, teacher: User, p: Project, slug: str | None = None) -> dict:
    """Friert den Projektstand als öffentlichen Snapshot ein (ohne Commit).
    Die Versicherung der Lehrkraft muss der Aufrufer bereits geprüft haben."""
    existing = (
        db.query(Snapshot)
        .join(ShareRequest, Snapshot.share_request_id == ShareRequest.id)
        .filter(ShareRequest.project_id == p.id, Snapshot.active.is_(True))
        .first()
    )
    if existing:
        raise HTTPException(409, f"Projekt ist bereits öffentlich unter /p/{existing.slug} — bitte zuerst widerrufen.")
    slug = _make_slug(db, slug, p.id)
    sr = ShareRequest(project_id=p.id, status="approved", declaration_version=_declaration_version(db, settings),
                       slug=slug, decided_at=utcnow(), decided_by=teacher.id)
    db.add(sr)
    from sqlalchemy.exc import IntegrityError
    try:
        db.flush()
    except IntegrityError:
        raise HTTPException(409, "Slug bereits vergeben") from None
    snap = _freeze_snapshot(db, settings, p, slug, sr)
    return {"ok": True, "slug": slug, "url": f"/p/{slug}", "player_url": f"/player?public={slug}", "snapshot_id": snap.id}


@teacher_router.post("/projects/{pid}/publish")
def teacher_publish_project(
    pid: int,
    body: TeacherPublishIn,
    teacher: User = Depends(require_teacher),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """Ein-Klick-Freigabe des eigenen Beispielprojekts: Die Versicherung der Lehrkraft genügt,
    der Stand wird sofort als Snapshot eingefroren. Schüler-Anträge laufen weiterhin über share-request."""
    p = _owned_project(db, teacher, pid)
    if not body.declaration_accepted:
        raise HTTPException(400, "Die Versicherung muss bestätigt werden")
    result = publish_project_now(db, settings, teacher, p, body.slug)
    tasks_out = []
    if body.publish_tasks:
        for a in db.query(TaskAssignment).filter_by(project_id=p.id).order_by(TaskAssignment.id).all():
            t = db.get(Task, a.task_id)
            if t and t.teacher_id == teacher.id:
                pt = publish_task_record(db, teacher, t, example_slug=result["slug"])
                tasks_out.append({"task_id": t.id, "title": t.title, "slug": pt.slug, "url": f"/t/{pt.slug}", "version": pt.version, "example_slug": pt.example_slug})
    log_audit(db, "teacher", f"user:{teacher.id}", "share_published", target=f"project:{pid}",
              meta={"slug": result["slug"], "snapshot": result["snapshot_id"], "tasks": [x["task_id"] for x in tasks_out]})
    db.commit()
    return {**result, "tasks": tasks_out}


# ---------- Admin ----------

admin_router = APIRouter(prefix="/api/admin", tags=["admin-share"], dependencies=[Depends(require_admin), Depends(require_csrf)])


@admin_router.get("/share-requests")
def admin_share_requests(db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    rows = db.query(ShareRequest).order_by(ShareRequest.id.desc()).all()
    return {"requests": [_serialize_request(db, r, settings) for r in rows]}


# ---------- Öffentlich: /p/<slug> ----------


def _active_snapshot(db: Session, slug: str) -> Snapshot | None:
    return db.query(Snapshot).filter_by(slug=slug, active=True).order_by(Snapshot.version.desc()).first()


@router.get("/p/{slug}", response_class=HTMLResponse, include_in_schema=False)
def public_page(slug: str, request: Request, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    snap = _active_snapshot(db, slug)
    if not snap:
        raise HTTPException(404, "Projekt nicht (mehr) öffentlich verfügbar")
    payload = json.loads(snap.payload)
    entry = db.query(GalleryEntry).filter_by(slug=slug, snapshot_id=snap.id).first()
    collection = entry is not None and is_processing_collection(entry)
    if entry and entry.status != "published":
        entry = None
    title = payload.get("title") or ("Processing-Beispiele" if collection else snap.slug)
    gallery_url = settings.gallery_url.rstrip("/") + "/"
    return TEMPLATES.TemplateResponse(
        request,
        "public.html",
        {
            "page": "public",
            "slug": snap.slug,
            "version": snap.version,
            "title": entry.title if entry else title,
            "frozen_at": snap.created_at.strftime("%d.%m.%Y"),
            "save": payload.get("save"),
            "media": payload.get("media", []),
            "gallery_url": gallery_url if entry or collection else None,
            "collection_url": gallery_url + PROCESSING_SKETCHES_QUERY if collection else None,
            "github_url": gallery_github_url(entry) if entry else None,
            "license": entry.license if entry else None,
            # Absolut auf dem Backend-Host: nur dort darf der Editor eingebettet werden
            # (frame-ancestors); auf der Galerie-Subdomain würde /player blockiert.
            "player_url": f"{settings.base_url.rstrip('/')}/player?public={snap.slug}",
        },
    )


@router.get("/api/public/{slug}")
def public_payload(slug: str, db: Session = Depends(get_db)):
    snap = _active_snapshot(db, slug)
    if not snap:
        raise HTTPException(404, "nicht verfügbar")
    from ..archives import media_name
    payload = json.loads(snap.payload)
    media = [{**item, "filename": item.get("filename") or media_name(item["asset_id"], item["orig_name"])} for item in payload.get("media", [])]
    return payload | {"slug": snap.slug, "version": snap.version, "media": media}


@router.get("/api/public/{slug}/zip")
def public_zip(slug: str, request: Request, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    """Öffentlichen Snapshot als ZIP für den Standalone-Editor (?zip=…) bereitstellen."""
    ip = request.client.host if request.client else "?"
    if not request.app.state.rate_limiter.allow(f"public-zip:{ip}", 60, 300):
        raise HTTPException(429, "Zu viele ZIP-Anfragen — bitte kurz warten")
    payload = public_payload(slug, db)  # 404, solange nicht öffentlich; ergänzt die Dateinamen der Medien
    snap = _active_snapshot(db, slug)
    entry = db.query(GalleryEntry).filter_by(slug=slug, snapshot_id=snap.id, status="published").first()
    learning = (entry.catalog_data or {}).get("learning", {}) if entry else {}
    files = (payload.get("save") or {}).get("files")
    if learning and files is not None and not {"miniworlds.json", "greenfoot.json"}.intersection(files):
        metadata = {"journal": [], "tasks": learning["challenges"], "tasksDone": {}}
        files["miniworlds.json"] = base64.b64encode(json.dumps(metadata, ensure_ascii=False).encode()).decode()
    media = []
    for item in payload.get("media", []):
        if item.get("content"):
            media.append(item)
            continue
        path = snapshot_media_dir(settings, snap.id) / item["stored_name"]
        if not path.is_file():
            raise HTTPException(404, "Eine Mediendatei fehlt")
        media.append({**item, "content": base64.b64encode(path.read_bytes()).decode()})
    filename = re.sub(r"[^A-Za-z0-9._-]", "_", slug) or "project"
    return Response(
        content=project_zip({**payload, "media": media}),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="miniworlds-{filename}.zip"'},
    )


@router.get("/api/public/{slug}/media/{asset_id}")
def public_media(slug: str, asset_id: int, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    snap = _active_snapshot(db, slug)
    if not snap:
        raise HTTPException(404, "nicht verfügbar")
    payload = json.loads(snap.payload)
    item = next((m for m in payload.get("media", []) if m["asset_id"] == asset_id), None)
    if not item:
        raise HTTPException(404, "Medium nicht in diesem Snapshot")
    path = snapshot_media_dir(settings, snap.id) / item["stored_name"]
    if not path.exists():
        raise HTTPException(404, "Datei fehlt")
    return FileResponse(path, media_type=item["mime"], headers={"X-Content-Type-Options": "nosniff"})


class ReportIn(BaseModel):
    reason: str


@router.post("/api/public/{slug}/report")
def public_report(slug: str, body: ReportIn, request: Request, db: Session = Depends(get_db)):
    ip = request.client.host if request.client else "?"
    if not request.app.state.rate_limiter.allow(f"report:{ip}", 5, 300):
        raise HTTPException(429, "Zu viele Meldungen")
    snap = _active_snapshot(db, slug)
    if not snap:
        raise HTTPException(404, "nicht verfügbar")
    log_audit(
        db,
        "anonymous",
        ip,
        "public_report",
        target=f"snapshot:{snap.id}",
        meta={"slug": slug, "reason": body.reason[:1000]},
    )
    db.commit()
    return {"ok": True, "message": "Danke — der Lehrer/Admin wurde informiert (Audit-Log)."}
