from __future__ import annotations

import base64
import json
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from ..deps import get_current_user, get_db, get_settings
from ..config import Settings
from ..static_assets import static_url
from ..models import PublicTask

router = APIRouter(tags=["pages"])

TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent.parent / "templates"))
TEMPLATES.env.globals["static"] = static_url


@router.get("/", include_in_schema=False)
def index(request: Request, settings: Settings = Depends(get_settings)):
    host = (request.headers.get("host") or "").split(":")[0].lower()
    if host and host == settings.launch_host.lower():
        return TEMPLATES.TemplateResponse(request, "launch.html", {
            "page": "launch",
            "editor_url": settings.editor_url,
            "gallery_url": settings.gallery_url,
            "docs_url": settings.docs_url,
            "teacher_url": settings.base_url.rstrip("/") + "/teacher",
        })
    if host and host in settings.gallery_hosts():
        return TEMPLATES.TemplateResponse(request, "gallery.html", {"page": "gallery"})
    if settings.launch_host and host == urlsplit(settings.base_url).hostname:
        return RedirectResponse(f"https://{settings.launch_host}/")
    return RedirectResponse("/play")


@router.get("/gallery", response_class=HTMLResponse, include_in_schema=False)
def gallery_page(request: Request):
    return TEMPLATES.TemplateResponse(request, "gallery.html", {"page": "gallery"})


@router.get("/healthz", include_in_schema=False)
def healthz():
    return {"ok": True}


@router.get("/admin/login", response_class=HTMLResponse, include_in_schema=False)
def admin_login(request: Request):
    return TEMPLATES.TemplateResponse(request, "login.html", {"role": "admin", "page": "login"})


@router.get("/teacher/login", response_class=HTMLResponse, include_in_schema=False)
def teacher_login(request: Request):
    return TEMPLATES.TemplateResponse(request, "login.html", {"role": "teacher", "page": "login"})


@router.get("/teacher/claim", response_class=HTMLResponse, include_in_schema=False)
def teacher_claim(request: Request):
    return TEMPLATES.TemplateResponse(request, "claim.html", {"page": "claim"})


@router.get("/teacher/reset", response_class=HTMLResponse, include_in_schema=False)
def teacher_reset(request: Request):
    return TEMPLATES.TemplateResponse(request, "reset.html", {"page": "reset"})


@router.get("/admin", response_class=HTMLResponse, include_in_schema=False)
def admin_page(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user or user.role != "admin":
        return RedirectResponse("/admin/login", status_code=302)
    return TEMPLATES.TemplateResponse(request, "admin.html", {"user": user, "page": "admin"})


@router.get("/teacher", response_class=HTMLResponse, include_in_schema=False)
def teacher_page(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user or user.role != "teacher":
        return RedirectResponse("/teacher/login", status_code=302)
    return TEMPLATES.TemplateResponse(request, "teacher.html", {"user": user, "page": "teacher"})


@router.get("/teacher/konto", response_class=HTMLResponse, include_in_schema=False)
def teacher_account(request: Request, db: Session = Depends(get_db)):
    """Kontosachen (Passwort, KI-Schlüssel, Protokoll) getrennt vom Klassenalltag."""
    user = get_current_user(request, db)
    if not user or user.role != "teacher":
        return RedirectResponse("/teacher/login?next=/teacher/konto", status_code=302)
    return TEMPLATES.TemplateResponse(request, "konto.html", {"user": user, "page": "konto"})


@router.get("/teacher/zettel", response_class=HTMLResponse, include_in_schema=False)
def teacher_sheet(request: Request, course_id: str | None = None, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    """Druckbarer Klassenzettel: Pseudonym, Code und QR-Code je Schülerprojekt — ohne Namen."""
    from urllib.parse import quote

    from ..models import Course, Project, Workspace
    from ..services import project_access_code

    user = get_current_user(request, db)
    if not user or user.role != "teacher":
        target = "/teacher/zettel" + (f"?course_id={course_id}" if course_id else "")
        return RedirectResponse("/teacher/login?next=" + quote(target, safe=""), status_code=302)
    courses = db.query(Course).filter_by(teacher_id=user.id).order_by(Course.id).all()
    page = {"page": "zettel", "courses": courses, "chosen": course_id is not None, "heading": "", "cards": []}
    if course_id is None:
        return TEMPLATES.TemplateResponse(request, "zettel.html", page)
    rows = db.query(Project, Workspace).join(Workspace, Workspace.id == Project.workspace_id).filter(
        Project.teacher_id == user.id, Project.project_type == "student", Project.code_revoked.is_(False)
    )
    heading = "Alle Klassen"
    if course_id == "none":
        rows = rows.filter(Project.course_id.is_(None))
        heading = "Ohne Klasse"
    elif course_id != "all":
        course = db.get(Course, int(course_id)) if course_id.isdigit() else None
        if not course or course.teacher_id != user.id:
            raise HTTPException(404, "Klasse nicht gefunden")
        rows = rows.filter(Project.course_id == course.id)
        heading = course.title + (f" · {course.school_year}" if course.school_year else "")
    from io import BytesIO

    from qrcode import make
    from qrcode.image.pure import PyPNGImage

    cards = []
    for project, workspace in rows.order_by(Workspace.pseudonym).limit(200):
        code = project_access_code(project, settings)
        if not code or not workspace.pseudonym:
            continue
        # Wie auf den Word-Zugangskarten: der QR-Code öffnet die Seite, die den Code zum Kopieren zeigt.
        url = f"{settings.base_url.rstrip('/')}/play/card#{quote(code, safe='')}"
        png = BytesIO()
        make(url, box_size=4, image_factory=PyPNGImage).save(png)
        cards.append({"code": code, "pseudonym": workspace.pseudonym,
                      "qr": "data:image/png;base64," + base64.b64encode(png.getvalue()).decode()})
    return TEMPLATES.TemplateResponse(request, "zettel.html", {**page, "heading": heading, "cards": cards})


@router.get("/teacher/offer", response_class=HTMLResponse, include_in_schema=False)
def teacher_offer(request: Request, settings: Settings = Depends(get_settings), db: Session = Depends(get_db)):
    """Popup-Ziel für das Editor-Menü: bestätigt dem Editor per postMessage die Lehrer-Session."""
    from urllib.parse import urlsplit
    def _origin(url: str) -> str:
        parts = urlsplit(url.strip())
        return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else ""
    user = get_current_user(request, db)
    if not user or user.role != "teacher":
        return RedirectResponse("/teacher/login?next=/teacher/offer", status_code=302)
    origins = sorted({o for o in (_origin(x) for x in settings.frontend_origins.split(",")) if o} | {_origin(settings.editor_url)})
    return TEMPLATES.TemplateResponse(request, "offer.html", {"page": "offer", "user": user, "editor_origins": origins})


@router.get("/play", include_in_schema=False)
def play_page(settings: Settings = Depends(get_settings)):
    # No project codes or credentials in a redirect URL.
    return RedirectResponse(settings.editor_url.rstrip("/") + "/?project-code=1", status_code=307)


@router.get("/play/card", response_class=HTMLResponse, include_in_schema=False)
def play_card(request: Request):
    return TEMPLATES.TemplateResponse(request, "code_card.html", {"page": "play"})


@router.get("/recover", response_class=HTMLResponse, include_in_schema=False)
def recover_drafts(request: Request, settings: Settings = Depends(get_settings)):
    return TEMPLATES.TemplateResponse(request, "recover.html", {"page": "recovery", "editor_url": settings.editor_url})


@router.get("/player", include_in_schema=False)
def player_page(request: Request, settings: Settings = Depends(get_settings), db: Session = Depends(get_db)):
    from urllib.parse import urlencode
    params = request.query_params
    endpoint = None
    if params.get("teacher"):
        from .teacher_api import preview_project
        from ..deps import require_teacher
        teacher = require_teacher(request, db)
        pid = _positive_id(params["teacher"])
        preview_project(pid, teacher, db, settings)  # ownership before rendering
        endpoint = f"/api/teacher/projects/{pid}/snapshot"
    elif params.get("submission"):
        from .teacher_api import submission_snapshot
        from ..deps import require_teacher
        teacher = require_teacher(request, db)
        sid, version = _positive_id(params["submission"]), _positive_id(params.get("version", "1"))
        submission_snapshot(sid, version, teacher, db)
        endpoint = f"/api/teacher/submissions/{sid}/versions/{version}"
    elif params.get("public"):
        from .share_api import public_payload
        from urllib.parse import quote
        slug = params["public"]
        public_project = public_payload(slug, db)  # 404, solange nicht öffentlich
        endpoint = f"/api/public/{quote(slug, safe='')}"
        # Kanonisch auf dem Backend-Host ausliefern: nur dort darf der Editor das
        # Vorschau-Iframe einbetten (frame-ancestors). Aufrufe über die
        # Galerie-Hosts (gecachte/alte Links) werden dorthin umgeleitet.
        base_host = (urlsplit(settings.base_url).hostname or "").lower()
        req_host = (request.headers.get("host") or "").split(":")[0].lower()
        if req_host in settings.gallery_hosts() and req_host != base_host:
            return RedirectResponse(settings.base_url.rstrip("/") + "/player?" + request.url.query, status_code=307)
        gallery_url = settings.gallery_url.rstrip("/")
        editor = settings.editor_url.rstrip("/") + "/?" + urlencode({"embed": "1", "player": "1"})
        from ..models import GalleryEntry, Snapshot
        entry = db.query(GalleryEntry).filter_by(slug=slug, status="published").first()
        learning = (entry.catalog_data or {}).get("learning", {}) if entry else {}
        navigation = None
        if trail := learning.get("trail"):
            data = GalleryEntry.catalog_data["learning"]
            steps = db.query(GalleryEntry.slug, GalleryEntry.title).join(Snapshot, GalleryEntry.snapshot_id == Snapshot.id).filter(
                GalleryEntry.status == "published", Snapshot.active.is_(True), data["trail"].as_string() == trail,
            ).order_by(data["step"].as_integer()).all()
            navigation = {"url": gallery_url + "/?" + urlencode({"trail": trail}), "steps": steps}
        title = entry.title if entry else public_project.get("title") or slug
        zip_url = f"{settings.base_url.rstrip('/')}/api/public/{quote(slug, safe='')}/zip"
        edit_url = settings.editor_url.rstrip("/") + "/?" + urlencode({"zip": zip_url, "name": title})
        return TEMPLATES.TemplateResponse(request, "gallery_player.html", {
            "page": "gallery-player", "editor_url": editor, "endpoint": endpoint,
            "title": title, "gallery_url": gallery_url, "edit_url": edit_url,
            "learning": learning, "navigation": navigation, "slug": slug,
        })
    if endpoint is None:
        return RedirectResponse(settings.editor_url, status_code=307)
    editor = settings.editor_url.rstrip("/") + "/?" + urlencode({"embed": "1"})
    return TEMPLATES.TemplateResponse(request, "preview.html", {
        "page": "preview", "editor_url": editor, "endpoint": endpoint,
    })


def _positive_id(value):
    try:
        result = int(value)
        if result < 1:
            raise ValueError
        return result
    except ValueError:
        raise HTTPException(422, "Ungültige Vorschau-ID") from None


@router.get("/t/{slug}", response_class=HTMLResponse, include_in_schema=False)
def public_task_page(slug: str, request: Request, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    pt = db.query(PublicTask).filter_by(slug=slug, status="published").first()
    if not pt:
        raise HTTPException(404, "Aufgabe nicht öffentlich verfügbar")
    return TEMPLATES.TemplateResponse(
        request,
        "public_task.html",
        {
            "page": "public_task",
            "slug": pt.slug,
            "title": pt.title,
            "description": pt.description,
            "items": json.loads(pt.items),
            "author_alias": pt.author_alias,
            "school": pt.school,
            "license": pt.license,
            "example_slug": pt.example_slug,
            # Absolut auf dem Backend-Host: nur dort darf der Editor eingebettet werden
            "example_player_url": f"{settings.base_url.rstrip('/')}/player?public={pt.example_slug}" if pt.example_slug else None,
            "version": pt.version,
            "published_at": pt.published_at.isoformat() if pt.published_at else None,
        },
    )
