from __future__ import annotations

import fcntl
import hashlib
import json
import re
import secrets
import shutil
import sys
from contextlib import ExitStack, contextmanager, nullcontext
from pathlib import Path
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..audit import log_audit
from ..config import Settings
from ..deps import get_db, get_settings, require_admin, require_csrf, require_teacher
from ..gallery_import import (
    PROCESSING_COLLECTION_SLUG,
    PROCESSING_SKETCHES_QUERY,
    SLUG_RE,
    backfill_gallery_entries,
    clone_checkout,
    create_import_project,
    diff_manifests,
    fetch_catalog,
    first_image_asset_id,
    gallery_github_url,
    is_processing_collection,
    ls_remote_head,
    read_example,
    refreeze_snapshot,
    slugify,
    temp_clone_dir,
    validate_repo_url,
)
from ..gallery_summary import short_description, uses_keyboard
from ..models import GalleryEntry, Project, Snapshot, User, utcnow
from ..services import ALLOWED_MEDIA, check_media_head, delete_project_cascade, snapshot_media_dir

router = APIRouter(tags=["gallery-site"])  # öffentlich
teacher_router = APIRouter(prefix="/api/teacher/gallery-entries", tags=["gallery-entries"], dependencies=[Depends(require_teacher), Depends(require_csrf)])
admin_router = APIRouter(prefix="/api/admin/gallery-entries", tags=["admin-gallery-entries"], dependencies=[Depends(require_admin), Depends(require_csrf)])

MAX_LIMIT = 100


@contextmanager
def _import_lock(settings: Settings):
    """Serialize Git-Imports, ohne den globalen Schreiblock zu blockieren.

    `git ls-remote`/`fetch` können Sekunden bis Minuten dauern. Unter dem
    globalen Sperr-Exklusiv-Lock würden in dieser Zeit alle Schüler-Saves,
    Logins und die Wartung stehen. Der eigene Lock schützt nur Importe
    voreinander; der kurze DB-Commit läuft weiterhin unter der globalen
    (shared) Sperre.
    """
    root = Path(settings.git_root)
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".gallery-import.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _serialize(db: Session, e: GalleryEntry, settings: Settings, detail: bool = False, public: bool = False) -> dict:
    snap = db.get(Snapshot, e.snapshot_id) if e.snapshot_id else None
    live = bool(snap and snap.active)
    try:
        manifest = json.loads(e.files_manifest or "{}")
    except ValueError:
        manifest = {}
    collection = is_processing_collection(e)
    tags = [t for t in (e.tags or "").split(",") if t]
    summary = short_description(e.short_description, e.description, snap if live else None)
    has_repo_cover = bool(e.cover_asset_id and "cover.png" in manifest)
    d = {
        "id": e.id,
        "slug": e.slug,
        "title": e.title,
        "description": e.description if detail else e.description[:300],
        "short_description": summary,
        "category": e.category,
        "tags": tags,
        "learning": (e.catalog_data or {}).get("learning", {}),
        "source_type": e.source_type,
        "mode": e.mode,
        "repo_url": e.repo_url,
        "repo_path": e.repo_path,
        "commit_sha": e.commit_sha,
        "github_url": gallery_github_url(e),
        "author_alias": e.author_alias,
        "license": e.license,
        "status": e.status,
        "featured": e.featured,
        "sort_order": e.sort_order,
        "has_snapshot": live,
        "files_count": len(manifest),
        "page_url": f"/p/{e.slug}" if live else None,
        # Absolut auf dem Backend-Host: Der Editor erlaubt frame-ancestors nur für
        # BASE_URL — auf der Galerie-Subdomain würde das /player-Iframe blockiert.
        "player_url": f"{settings.base_url.rstrip('/')}/player?public={e.slug}" if live else None,
        "cover_url": f"/api/gallery/{e.slug}/cover",
        "created_at": e.created_at.isoformat() if e.created_at else None,
        "updated_at": e.updated_at.isoformat() if e.updated_at else None,
    }
    if live:
        # Der Editor importiert Projekte per ?zip=…; die absolute URL zeigt auf
        # den Backend-Host, damit der Galerie-Host keine Dateien ausliefern muss.
        zip_url = f"{settings.base_url.rstrip('/')}/api/public/{quote(e.slug, safe='')}/zip"
        d["zip_url"] = zip_url
        d["edit_url"] = f"{settings.editor_url.rstrip('/')}/?" + urlencode({"zip": zip_url, "name": e.title})
    else:
        d["zip_url"] = None
        d["edit_url"] = None
    if public:
        d["preview_url"] = d["cover_url"] if e.cover or (live and (e.screenshot or e.cover_asset_id)) else None
        d["uses_keyboard"] = not collection and uses_keyboard(tags, summary, snap if live else None)
        if collection:
            d["collection_query"] = PROCESSING_SKETCHES_QUERY
            d["short_description"] = "Entdecke Grundlagen der Programmierung anhand einzelner Processing-Skizzen."
    else:
        d["published_by"] = e.published_by
        d["short_description_manual"] = e.short_description
        d["has_cover"] = bool(e.cover)
        d["has_repo_cover"] = has_repo_cover
        d["screenshot_at"] = e.screenshot_at.isoformat() if e.screenshot_at else None
    return d


# ---------- Öffentlich ----------


def _discovery(db: Session, settings: Settings) -> dict:
    rows = db.query(
        GalleryEntry.slug, GalleryEntry.title, GalleryEntry.tags, GalleryEntry.featured, GalleryEntry.sort_order,
        GalleryEntry.catalog_data, GalleryEntry.cover_asset_id, GalleryEntry.screenshot_at,
        GalleryEntry.cover.is_not(None).label("custom_cover"),
    ).join(Snapshot, GalleryEntry.snapshot_id == Snapshot.id).filter(
        GalleryEntry.status == "published", Snapshot.active.is_(True),
        GalleryEntry.slug != PROCESSING_COLLECTION_SLUG,
    ).order_by(GalleryEntry.created_at.desc(), GalleryEntry.id.desc()).all()
    topics, trails, picks = set(), {}, {}
    for row in rows:
        topics.update(row.tags.split(","))
        learning = (row.catalog_data or {}).get("learning", {})
        if trail := learning.get("trail"):
            trails[trail] = trails.get(trail, 0) + 1
        picks[row.slug] = {
            "title": row.title,
            "url": settings.base_url.rstrip("/") + "/player?" + urlencode({"public": row.slug}),
            "image": f"/api/gallery/{row.slug}/cover" if row.cover_asset_id or row.screenshot_at or row.custom_cover else None,
        }
    groups = []
    featured = sorted((row for row in rows if row.featured), key=lambda row: row.sort_order)
    if featured:
        groups.append({"title": "Empfohlen", "items": [picks[row.slug] for row in featured[:4]]})
    for title, names in (
        ("Hier anfangen", ("objects-first-drawing", "processing-01", "processing-02", "processing-19-mousepos")),
        ("Spiele entdecken", ("classes-first-jumpandrun", "objects-first-racing", "classes-first-rpg", "objects-first-asteroids")),
        ("Kreativ programmieren", ("objects-first-solar", "processing-15-house2", "processing-39-random-rectangle", "processing-53-edge-detection")),
        ("Physik ausprobieren", ("objects-first-geometry-soccer", "objects-first-crazy-machines", "classes-first-angry")),
        ("Programmieren mit Klassen", ("classes-first-maze", "classes-first-pong", "classes-first-hex-catan", "classes-first-survivors")),
    ):
        items = [picks[slug] for name in names if (slug := "miniworlds-ex-" + name) in picks]
        if items:
            groups.append({"title": title, "items": items})
    if picks:
        groups.append({"title": "Neu hinzugekommen", "items": list(picks.values())[:4]})
    return {"topics": sorted(topics - {"", "leicht", "mittel", "schwer", "objects_first", "classes_first"}),
            "trails": trails, "groups": groups}


@router.get("/api/gallery")
def public_gallery(
    request: Request,
    q: str = "",
    category: str = "",
    source: str = "",
    topic: str = "",
    level: str = "",
    kind: str = "",
    control: str = "",
    trail: str = "",
    discover: bool = False,
    sort: str = "newest",
    limit: int = 50,
    offset: int = 0,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    query = db.query(GalleryEntry).filter_by(status="published")
    for tag in (topic, level):
        if tag:
            query = query.filter(("," + GalleryEntry.tags + ",").contains(f",{tag[:32]},", autoescape=True))
    learning = GalleryEntry.catalog_data["learning"]
    if kind:
        query = query.filter(learning["kind"].as_string() == kind)
    if control:
        choices = [control, "beide"] if control in ("maus", "tastatur") else [control]
        query = query.filter(learning["control"].as_string().in_(choices))
    if trail:
        query = query.join(Snapshot, GalleryEntry.snapshot_id == Snapshot.id).filter(
            Snapshot.active.is_(True), learning["trail"].as_string() == trail[:80])
    for term in q.strip()[:100].split():
        query = query.filter(
            GalleryEntry.title.contains(term, autoescape=True)
            | GalleryEntry.description.contains(term, autoescape=True)
            | GalleryEntry.short_description.contains(term, autoescape=True)
            | ("," + GalleryEntry.tags + ",").contains(f",{term},", autoescape=True)
        )
    processing_objects = (GalleryEntry.category == "processing") & (
        ("," + GalleryEntry.tags + ",").contains(",objects_first,")
    )
    category = category.strip()[:64]
    if category == "objects_first":
        query = query.filter((GalleryEntry.category == category) | processing_objects)
    elif category:
        query = query.filter_by(category=category)
        if category == "processing":
            query = query.filter((GalleryEntry.slug != PROCESSING_COLLECTION_SLUG) | GalleryEntry.repo_path.is_not(None))
    if source in ("snapshot", "github"):
        query = query.filter_by(source_type=source)
    total = query.count()
    if trail:
        query = query.order_by(learning["step"].as_integer())
    elif sort == "title":
        query = query.order_by(GalleryEntry.title.asc())
    elif sort == "featured":
        query = query.order_by(GalleryEntry.featured.desc(), GalleryEntry.sort_order.asc(), GalleryEntry.created_at.desc())
    else:
        query = query.order_by(GalleryEntry.created_at.desc())
    rows = query.order_by(GalleryEntry.id.asc()).limit(max(1, min(limit, MAX_LIMIT))).offset(max(0, offset)).all()
    categories = {r[0] for r in db.query(GalleryEntry.category).filter_by(status="published").distinct().all() if r[0]}
    if db.query(GalleryEntry.id).filter_by(status="published").filter(processing_objects).first():
        categories.add("objects_first")
    result = {"entries": [_serialize(db, e, settings, public=True) for e in rows], "total": total, "categories": sorted(categories)}
    if discover:
        result["discovery"] = _discovery(db, settings)
    return result


@router.get("/api/gallery/{slug}")
def public_gallery_detail(slug: str, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    e = db.query(GalleryEntry).filter_by(slug=slug, status="published").first()
    if not e:
        raise HTTPException(404, "Nicht in der Galerie")
    return {"entry": _serialize(db, e, settings, detail=True, public=True)}


@router.get("/api/gallery/{slug}/cover")
def public_gallery_cover(slug: str, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    e = db.query(GalleryEntry).filter_by(slug=slug, status="published").first()
    if not e:
        raise HTTPException(404, "Nicht in der Galerie")
    if e.cover:
        return Response(content=e.cover, media_type=e.cover_mime or "image/png", headers={"X-Content-Type-Options": "nosniff"})
    if e.screenshot:
        snap = db.get(Snapshot, e.snapshot_id) if e.snapshot_id else None
        if snap and snap.active:
            return Response(content=e.screenshot, media_type="image/png", headers={"X-Content-Type-Options": "nosniff"})
    if e.cover_asset_id and e.snapshot_id:
        snap = db.get(Snapshot, e.snapshot_id)
        if snap and snap.active:
            try:
                payload = json.loads(snap.payload)
            except ValueError:
                payload = {}
            item = next((m for m in payload.get("media", []) if m.get("asset_id") == e.cover_asset_id), None)
            if item:
                path = snapshot_media_dir(settings, snap.id) / item["stored_name"]
                if path.is_file():
                    return FileResponse(path, media_type=item["mime"], headers={"X-Content-Type-Options": "nosniff"})
    raise HTTPException(404, "Kein Cover vorhanden")


class GalleryReportIn(BaseModel):
    reason: str


@router.post("/api/gallery/{slug}/report")
def public_gallery_report(slug: str, body: GalleryReportIn, request: Request, db: Session = Depends(get_db)):
    e = db.query(GalleryEntry).filter_by(slug=slug, status="published").first()
    if not e:
        raise HTTPException(404, "Nicht in der Galerie")
    ip = request.client.host if request.client else "?"
    if not request.app.state.rate_limiter.allow(f"gallery-report:{ip}", 5, 300):
        raise HTTPException(429, "Zu viele Meldungen")
    log_audit(db, "anonymous", ip, "gallery_report", target=f"gallery:{e.id}",
              meta={"slug": slug, "reason": body.reason[:1000]})
    db.commit()
    return {"ok": True, "message": "Danke — die Meldung wurde protokolliert."}


# ---------- Lehrer ----------


def _owned_entry(db: Session, teacher: User, eid: int) -> GalleryEntry:
    e = db.get(GalleryEntry, eid)
    if not e or e.published_by != teacher.id:
        raise HTTPException(404, "Galerie-Eintrag nicht gefunden")
    return e


def _unique_slug(db: Session, slug: str) -> str:
    slug = slug.strip().lower()
    if not SLUG_RE.match(slug):
        raise HTTPException(400, "Slug: nur a-z, 0-9, '-', 3-60 Zeichen")
    if db.query(GalleryEntry).filter_by(slug=slug).first():
        raise HTTPException(409, "Slug bereits vergeben")
    if db.query(Snapshot).filter_by(slug=slug).first():
        raise HTTPException(409, "Slug bereits von einem öffentlichen Projekt belegt")
    return slug


class CreateIn(BaseModel):
    mode: str = "import"  # import | link
    repo_url: str
    repo_path: str | None = None
    commit_sha: str | None = None
    slug: str | None = None
    title: str | None = None
    description: str | None = None
    category: str | None = None
    tags: str | None = None
    license: str | None = None
    author_alias: str | None = None
    status: str = "published"


@contextmanager
def _checked_out_example(settings: Settings, url: str, commit: str):
    directory = temp_clone_dir(settings)
    try:
        actual = clone_checkout(url, directory, commit, settings)
        if actual != commit:
            raise HTTPException(409, "Der angeforderte Commit ist nicht verfügbar")
        yield directory, actual
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def _create_github_entry(
    db: Session, settings: Settings, teacher: User, body: CreateIn, *,
    repo_url: str, repo_path: str | None, commit_sha: str | None, name_hint: str,
    checkout: tuple[Path, str] | None = None,
) -> GalleryEntry:
    if body.mode not in ("import", "link"):
        raise HTTPException(400, "mode: import oder link")
    if body.status not in ("published", "hidden"):
        raise HTTPException(400, "status: published oder hidden")
    if body.commit_sha and not re.fullmatch(r"[0-9a-f]{40}", body.commit_sha):
        raise HTTPException(400, "commit_sha ungültig")
    slug = _unique_slug(db, body.slug or slugify(name_hint) or f"beispiel-{secrets.token_hex(3)}")
    url = validate_repo_url(repo_url, settings)
    commit = commit_sha or body.commit_sha or ls_remote_head(url, settings)
    entry = GalleryEntry(
        slug=slug,
        title=(body.title or name_hint)[:200] or slug,
        description=(body.description or "")[:4000],
        category=(body.category or "")[:64],
        tags=",".join(t.strip()[:32] for t in (body.tags or "").split(",") if t.strip())[:255],
        source_type="github",
        mode=body.mode,
        repo_url=url,
        repo_path=(repo_path or body.repo_path or "")[:255] or None,
        commit_sha=commit,
        author_alias=(body.author_alias or "")[:128],
        license=(body.license or "")[:64],
        status=body.status,
        published_by=teacher.id,
    )
    if body.mode == "import":
        with (nullcontext(checkout) if checkout else _checked_out_example(settings, url, commit)) as (clone_dir, actual):
            ex = read_example(clone_dir, entry.repo_path, settings)
            if not body.license:
                entry.license = ex.license[:64]
            if not body.description:
                entry.description = ex.description[:4000]
            p, snap = create_import_project(db, settings, teacher, entry.title, ex, slug, url, entry.license or "siehe GitHub-Repo")
            entry.commit_sha = actual
            entry.files_manifest = json.dumps(ex.manifest, ensure_ascii=False)
            entry.snapshot_id = snap.id
            entry.import_project_id = p.id
            entry.cover_asset_id = first_image_asset_id(snap)
    db.add(entry)
    db.flush()  # ID vor dem Audit-Log vergeben, damit target=gallery:<id> stimmt
    log_audit(db, "teacher", f"user:{teacher.id}", "gallery_imported" if body.mode == "import" else "gallery_linked",
              target=f"gallery:{entry.id}", meta={"slug": slug, "repo": url, "mode": body.mode, "commit": entry.commit_sha})
    return entry


@teacher_router.get("")
def my_gallery_entries(teacher: User = Depends(require_teacher), db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    rows = db.query(GalleryEntry).filter_by(published_by=teacher.id).order_by(GalleryEntry.id.desc()).all()
    return {"entries": [_serialize(db, e, settings, detail=True) for e in rows]}


@teacher_router.get("/catalog")
def gallery_catalog(request: Request, teacher: User = Depends(require_teacher), settings: Settings = Depends(get_settings)):
    if not request.app.state.rate_limiter.allow(f"gallery-catalog:{teacher.id}", 30, 3600):
        raise HTTPException(429, "Katalog wurde erst kürzlich geladen — bitte kurz warten.")
    return {"examples": fetch_catalog(settings)}


class FromCatalogIn(BaseModel):
    name: str
    mode: str = "import"
    status: str = "published"


class BulkIn(BaseModel):
    mode: str = "import"
    limit: int = 500
    preview: bool = False
    revision: str | None = None


CATALOG_FIELDS = ("title", "description", "tags", "category", "license")


def _catalog_data(item: dict) -> dict:
    return {key: item[key] for key in (*CATALOG_FIELDS, "learning")}


def _catalog_action(entry: GalleryEntry | None, item: dict, teacher_id: int) -> dict:
    if not entry:
        return {"action": "create"}
    if (entry.published_by != teacher_id or entry.source_type != "github" or entry.mode != "import"
            or entry.repo_url != item["repo_url"] or (entry.repo_path or "") != item["repo_path"]
            or not entry.snapshot_id or not entry.import_project_id or entry.status != "published"):
        return {"action": "protected"}
    baseline = entry.catalog_data
    if baseline is None:
        placeholder = f"Beispiel „{entry.title}“ (Kategorie {entry.category}) aus miniworlds_examples"
        if entry.description != placeholder or entry.category != item["category"]:
            return {"action": "protected"}
        baseline = {"title": entry.title, "description": placeholder, "tags": "", "category": entry.category}
        if entry.license in ("", "siehe LICENSE.md im Repo", "CC BY-NC"):
            baseline["license"] = entry.license
    fields = [key for key in CATALOG_FIELDS if item[key] and getattr(entry, key) == baseline.get(key)
              and getattr(entry, key) != item[key]]
    if entry.commit_sha != item["commit"]:
        fields.append("commit")
    if item["learning"] != baseline.get("learning", {}):
        fields.append("learning")
    if not fields and entry.catalog_data == _catalog_data(item):
        return {"action": "unchanged"}
    return {"action": "update", "fields": fields, "previous": entry.commit_sha}


def _update_catalog_entry(db: Session, settings: Settings, entry: GalleryEntry, item: dict, fields: list[str], checkout) -> None:
    for key in fields:
        if key in CATALOG_FIELDS:
            setattr(entry, key, item[key])
    if checkout:
        snapshot = db.get(Snapshot, entry.snapshot_id)
        project = db.get(Project, entry.import_project_id)
        if not snapshot or not snapshot.active or not project or snapshot.project_id != project.id:
            raise HTTPException(409, "Kein aktives Importprojekt")
        example = read_example(checkout[0], entry.repo_path, settings)
        changed = diff_manifests(entry.files_manifest, example.manifest)
        if changed or "license" in fields:
            refreeze_snapshot(db, settings, snapshot, project, example, entry.repo_url, entry.license)
            entry.cover_asset_id = first_image_asset_id(snapshot)
            if changed:
                entry.screenshot, entry.screenshot_mime, entry.screenshot_at = None, "", None
        entry.commit_sha = item["commit"]
        entry.files_manifest = json.dumps(example.manifest, ensure_ascii=False)
    entry.catalog_data = _catalog_data(item)


@teacher_router.post("/from-catalog-all")
def gallery_from_catalog_all(body: BulkIn, request: Request, teacher: User = Depends(require_teacher), db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    """Standard: nur neue Slugs. Änderungen erfordern die Revision einer aktuellen Vorschau."""
    if body.mode not in ("import", "link"):
        raise HTTPException(400, "mode: import oder link")
    syncing = body.preview or body.revision is not None
    if syncing and (body.mode != "import" or body.limit != 500):
        raise HTTPException(400, "Abgleich nur für den vollständigen Import")
    if not request.app.state.rate_limiter.allow(f"gallery-catalog:{teacher.id}", 30, 3600):
        raise HTTPException(429, "Katalog zu oft abgerufen")
    examples = fetch_catalog(settings, strict=True)
    plan = {}
    if syncing:
        for item in examples:
            slug = slugify(item["name"])
            if not slug or slug in plan:
                raise HTTPException(409, "Ungültiger oder doppelter Katalog-Slug")
            entry = db.query(GalleryEntry).filter_by(slug=slug).first()
            plan[slug] = _catalog_action(entry, item, teacher.id)
        revision = hashlib.sha256(json.dumps([teacher.id, examples, plan], sort_keys=True).encode()).hexdigest()
        if body.preview:
            return {"plan": plan, "revision": revision}
        if body.revision != revision:
            raise HTTPException(409, "Katalog oder Galerie geändert. Bitte Vorschau neu laden.")
    created, updated, skipped, failed = [], [], [], []
    with ExitStack() as stack:
        checkouts: dict[tuple[str, str], tuple[Path, str] | HTTPException] = {}
        for item in examples[: max(1, min(body.limit, 500))]:
            slug = slugify(item["name"])
            with _import_lock(settings):
                entry = db.query(GalleryEntry).populate_existing().filter_by(slug=slug).first()
                action = _catalog_action(entry, item, teacher.id) if syncing else None
                if syncing and plan[slug] != action:
                    failed.append({"name": item["name"], "error": "Seit der Vorschau geändert"})
                    continue
                if entry and (not syncing or action["action"] != "update"):
                    skipped.append(item["name"])
                    continue
                if not request.app.state.rate_limiter.allow(f"gallery-import:{teacher.id}", settings.gallery_imports_per_hour, 3600):
                    failed.append({"name": item["name"], "error": "Import-Limit pro Stunde erreicht"})
                    break
                try:
                    checkout = None
                    needs_checkout = entry and ("commit" in action["fields"] or "license" in action["fields"])
                    if needs_checkout or (not entry and body.mode == "import" and item["repo_path"]):
                        key = (item["repo_url"], item["commit"])
                        if key not in checkouts:
                            try:
                                checkouts[key] = stack.enter_context(_checked_out_example(settings, *key))
                            except HTTPException as error:
                                checkouts[key] = error
                        checkout = checkouts[key]
                        if isinstance(checkout, HTTPException):
                            raise checkout
                    if entry:
                        _update_catalog_entry(db, settings, entry, item, action["fields"], checkout)
                        log_audit(db, "teacher", f"user:{teacher.id}", "gallery_synced", target=f"gallery:{entry.id}",
                                  meta={"slug": slug, "fields": action["fields"], "commit": item["commit"]})
                        db.commit()
                        updated.append(slug)
                        continue
                    body_in = CreateIn(
                        mode=body.mode, repo_url=item["repo_url"], commit_sha=item["commit"],
                        slug=slug or None, title=item["title"] or None, description=item["description"] or None,
                        category=item["category"] or None, license=item["license"] or None, tags=item["tags"] or None,
                    )
                    entry = _create_github_entry(
                        db, settings, teacher, body_in, repo_url=item["repo_url"], repo_path=item["repo_path"],
                        commit_sha=item["commit"], name_hint=item["name"], checkout=checkout,
                    )
                    entry.catalog_data = _catalog_data(item)
                    db.commit()
                    created.append({"slug": entry.slug, "title": entry.title})
                except HTTPException as exc:
                    db.rollback()
                    failed.append({"name": item["name"], "error": exc.detail})
    if body.mode == "import":
        _hide_replaced_processing_collection(db, teacher, examples)
    log_audit(db, "teacher", f"user:{teacher.id}", "gallery_bulk_imported",
              meta={"mode": body.mode, "created": len(created), "updated": len(updated), "skipped": len(skipped), "failed": len(failed)})
    db.commit()
    return {"created": created, "updated": updated, "skipped": skipped, "failed": failed}


def _hide_replaced_processing_collection(db: Session, teacher: User, examples: list[dict]) -> None:
    sketches = [item for item in examples if item["category"] == "processing" and item["repo_path"]]
    if not sketches:
        return
    repo_url = sketches[0]["repo_url"]
    if any(item["repo_url"] != repo_url for item in sketches):
        return
    old_slug = slugify(repo_url.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git"))
    collection = db.query(GalleryEntry).filter_by(
        published_by=teacher.id, slug=old_slug, repo_url=repo_url,
        category="processing", repo_path=None, status="published",
    ).first()
    if not collection:
        return
    slugs = {slugify(item["name"]) for item in sketches}
    published = db.query(GalleryEntry).join(Snapshot, GalleryEntry.snapshot_id == Snapshot.id).filter(
        GalleryEntry.repo_url == repo_url, GalleryEntry.repo_path.is_not(None),
        GalleryEntry.status == "published", GalleryEntry.slug.in_(slugs), Snapshot.active.is_(True),
    ).count()
    if published == len(slugs):
        collection.status = "hidden"
        collection.updated_at = utcnow()
        log_audit(db, "teacher", f"user:{teacher.id}", "gallery_hidden", target=f"gallery:{collection.id}")


@teacher_router.post("/from-catalog")
def gallery_from_catalog(body: FromCatalogIn, request: Request, teacher: User = Depends(require_teacher), db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    if not request.app.state.rate_limiter.allow(f"gallery-import:{teacher.id}", settings.gallery_imports_per_hour, 3600):
        raise HTTPException(429, "Zu viele Importe — bitte später erneut versuchen.")
    item = next((x for x in fetch_catalog(settings) if x["name"] == body.name), None)
    if not item:
        raise HTTPException(404, "Im Katalog nicht gefunden")
    body_in = CreateIn(mode=body.mode, status=body.status, repo_url=item["repo_url"], commit_sha=item["commit"],
                       slug=slugify(item["name"]) or None, title=item["title"] or None,
                       description=item["description"] or None, category=item["category"] or None,
                       license=item["license"] or None, tags=item["tags"] or None)
    with _import_lock(settings):
        entry = _create_github_entry(db, settings, teacher, body_in, repo_url=item["repo_url"], repo_path=item["repo_path"], commit_sha=item["commit"], name_hint=item["name"])
        entry.catalog_data = _catalog_data(item)
        # Der Commit gehört in den Import-Lock: sonst können zwei Imports mit
        # gleichem Slug beide Dateien schreiben, bevor der zweite scheitert.
        try:
            db.commit()
        except Exception:
            db.rollback()
            from sqlalchemy.exc import IntegrityError
            if isinstance(sys.exc_info()[1], IntegrityError):
                raise HTTPException(409, "Slug bereits vergeben") from None
            raise
    return {"entry": _serialize(db, entry, settings, detail=True)}


@teacher_router.post("")
def create_gallery_entry(body: CreateIn, request: Request, teacher: User = Depends(require_teacher), db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    if not request.app.state.rate_limiter.allow(f"gallery-import:{teacher.id}", settings.gallery_imports_per_hour, 3600):
        raise HTTPException(429, "Zu viele Importe — bitte später erneut versuchen.")
    name_hint = (body.title or "").strip() or (body.repo_url.rstrip("/").split("/")[-1].removesuffix(".git")) or "beispiel"
    with _import_lock(settings):
        entry = _create_github_entry(db, settings, teacher, body, repo_url=body.repo_url, repo_path=body.repo_path, commit_sha=body.commit_sha, name_hint=name_hint)
        try:
            db.commit()
        except Exception:
            db.rollback()
            from sqlalchemy.exc import IntegrityError
            if isinstance(sys.exc_info()[1], IntegrityError):
                raise HTTPException(409, "Slug bereits vergeben") from None
            raise
    return {"entry": _serialize(db, entry, settings, detail=True)}


class PatchIn(BaseModel):
    title: str | None = None
    description: str | None = None
    short_description: str | None = None
    category: str | None = None
    tags: str | None = None
    license: str | None = None
    author_alias: str | None = None
    featured: bool | None = None
    sort_order: int | None = None
    status: str | None = None


@teacher_router.patch("/{eid}")
def patch_gallery_entry(eid: int, body: PatchIn, teacher: User = Depends(require_teacher), db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    e = _owned_entry(db, teacher, eid)
    if body.title is not None:
        if not body.title.strip():
            raise HTTPException(400, "Titel darf nicht leer sein")
        e.title = body.title.strip()[:200]
    if body.description is not None:
        e.description = body.description[:4000]
    if body.short_description is not None:  # leer = wieder automatisch
        e.short_description = " ".join(body.short_description.split())[:300]
    if body.category is not None:
        e.category = body.category.strip()[:64]
    if body.tags is not None:
        e.tags = ",".join(t.strip()[:32] for t in body.tags.split(",") if t.strip())[:255]
    if body.license is not None:
        e.license = body.license.strip()[:64]
    if body.author_alias is not None:
        e.author_alias = body.author_alias.strip()[:128]
    if body.featured is not None:
        e.featured = body.featured
    if body.sort_order is not None:
        e.sort_order = max(0, min(body.sort_order, 100000))
    if body.status is not None:
        if body.status not in ("published", "hidden"):
            raise HTTPException(400, "status: published oder hidden")
        e.status = body.status
    e.updated_at = utcnow()
    log_audit(db, "teacher", f"user:{teacher.id}", "gallery_entry_updated", target=f"gallery:{e.id}", meta={"slug": e.slug})
    db.commit()
    return {"entry": _serialize(db, e, settings, detail=True)}


@teacher_router.post("/{eid}/publish")
def publish_entry(eid: int, teacher: User = Depends(require_teacher), db: Session = Depends(get_db)):
    e = _owned_entry(db, teacher, eid)
    e.status = "published"
    e.updated_at = utcnow()
    log_audit(db, "teacher", f"user:{teacher.id}", "gallery_published", target=f"gallery:{e.id}", meta={"slug": e.slug})
    db.commit()
    return {"ok": True, "status": e.status}


@teacher_router.post("/{eid}/hide")
def hide_entry(eid: int, teacher: User = Depends(require_teacher), db: Session = Depends(get_db)):
    e = _owned_entry(db, teacher, eid)
    e.status = "hidden"
    e.updated_at = utcnow()
    log_audit(db, "teacher", f"user:{teacher.id}", "gallery_hidden", target=f"gallery:{e.id}", meta={"slug": e.slug})
    db.commit()
    return {"ok": True, "status": e.status}


@teacher_router.post("/{eid}/refresh")
def refresh_entry(eid: int, request: Request, teacher: User = Depends(require_teacher), db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    """Holt den neuesten Stand des GitHub-Repos; antwortet mit der Diff-Liste."""
    if not request.app.state.rate_limiter.allow(f"gallery-import:{teacher.id}", settings.gallery_imports_per_hour, 3600):
        raise HTTPException(429, "Zu viele Importe — bitte später erneut versuchen.")
    with _import_lock(settings):
        # Erst nach dem Lock lesen: parallele Refreshs dürfen keinen veralteten
        # commit_sha/files_manifest sehen und dieselbe Version zweimal anlegen.
        e = _owned_entry(db, teacher, eid)
        if e.source_type != "github" or e.mode != "import" or not e.snapshot_id or not e.import_project_id:
            raise HTTPException(409, "Nur importierte GitHub-Einträge können aktualisiert werden")
        snap = db.get(Snapshot, e.snapshot_id)
        if not snap:
            raise HTTPException(409, "Snapshot nicht mehr vorhanden")
        new_sha = ls_remote_head(e.repo_url, settings)
        if new_sha == e.commit_sha:
            return {"changed": [], "commit_sha": e.commit_sha, "version": snap.version}
        clone_dir = temp_clone_dir(settings)
        try:
            actual = clone_checkout(e.repo_url, clone_dir, new_sha, settings)
            ex = read_example(clone_dir, e.repo_path, settings)
        finally:
            shutil.rmtree(clone_dir, ignore_errors=True)
        changed = diff_manifests(e.files_manifest, ex.manifest)
        p = db.get(Project, e.import_project_id)
        if not p:
            raise HTTPException(409, "Import-Projekt nicht mehr vorhanden")
        refreeze_snapshot(db, settings, snap, p, ex, e.repo_url, e.license or ex.license or "siehe GitHub-Repo")
        e.commit_sha = actual
        e.files_manifest = json.dumps(ex.manifest, ensure_ascii=False)
        if not e.description:
            e.description = ex.description[:4000]
        e.cover_asset_id = first_image_asset_id(snap)
        if changed:  # Screenshot zeigt den alten Stand
            e.screenshot, e.screenshot_mime, e.screenshot_at = None, "", None
        e.updated_at = utcnow()
        log_audit(db, "teacher", f"user:{teacher.id}", "gallery_refreshed", target=f"gallery:{e.id}",
                  meta={"slug": e.slug, "commit": actual, "changed": len(changed)})
        db.commit()
        return {"changed": changed, "commit_sha": actual, "version": snap.version}


def _read_image(file: UploadFile, settings: Settings) -> tuple[bytes, str]:
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_MEDIA or not ALLOWED_MEDIA[ext][0].startswith("image/"):
        raise HTTPException(400, "Nur Bilddateien erlaubt: " + ", ".join(sorted(k for k, v in ALLOWED_MEDIA.items() if v[0].startswith("image/"))))
    head = file.file.read(16)
    if not check_media_head(head, ext):
        raise HTTPException(400, "Dateiinhalt passt nicht zum Typ (Magic-Bytes-Prüfung)")
    content = head + file.file.read(settings.gallery_cover_max_bytes + 1)
    if len(content) > settings.gallery_cover_max_bytes:
        raise HTTPException(413, f"Bild zu groß (max {settings.gallery_cover_max_bytes // 1048576} MB)")
    return content, ALLOWED_MEDIA[ext][0]


@teacher_router.post("/{eid}/cover")
def upload_cover(eid: int, request: Request, file: UploadFile = File(...), teacher: User = Depends(require_teacher), db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    e = _owned_entry(db, teacher, eid)
    content, mime = _read_image(file, settings)
    e.cover = content
    e.cover_mime = mime
    e.updated_at = utcnow()
    log_audit(db, "teacher", f"user:{teacher.id}", "gallery_cover_uploaded", target=f"gallery:{e.id}")
    db.commit()
    return {"ok": True, "bytes": len(content)}


@teacher_router.post("/{eid}/screenshot")
def upload_screenshot(eid: int, file: UploadFile = File(...), teacher: User = Depends(require_teacher), db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    """Automatisches Vorschaubild aus scripts/gallery_screenshots.py; ein eigenes Cover bleibt vorrangig."""
    e = _owned_entry(db, teacher, eid)
    content, mime = _read_image(file, settings)
    if mime != "image/png":
        raise HTTPException(400, "Screenshot muss ein PNG sein")
    e.screenshot, e.screenshot_mime, e.screenshot_at = content, mime, utcnow()
    e.updated_at = utcnow()
    log_audit(db, "teacher", f"user:{teacher.id}", "gallery_screenshot_uploaded", target=f"gallery:{e.id}")
    db.commit()
    return {"ok": True, "bytes": len(content)}


@teacher_router.delete("/{eid}/cover")
def delete_cover(eid: int, teacher: User = Depends(require_teacher), db: Session = Depends(get_db)):
    e = _owned_entry(db, teacher, eid)
    e.cover = None
    e.cover_mime = ""
    e.updated_at = utcnow()
    db.commit()
    return {"ok": True}


@teacher_router.delete("/{eid}")
def delete_entry(eid: int, teacher: User = Depends(require_teacher), db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    e = _owned_entry(db, teacher, eid)
    if e.import_project_id:
        p = db.get(Project, e.import_project_id)
        if p:
            delete_project_cascade(db, settings, p)
    db.delete(e)
    log_audit(db, "teacher", f"user:{teacher.id}", "gallery_entry_deleted", target=f"gallery:{eid}", meta={"slug": e.slug})
    db.commit()
    return {"ok": True}


@teacher_router.post("/backfill")
def run_backfill(teacher: User = Depends(require_teacher), db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    """Einmalig: aktive Snapshots ohne Galerie-Eintrag als versteckte Einträge anlegen."""
    count = backfill_gallery_entries(db, settings)
    log_audit(db, "teacher", f"user:{teacher.id}", "gallery_backfilled", meta={"created": count})
    return {"created": count}


# ---------- Admin: Moderation ----------


@admin_router.get("")
def admin_gallery_entries(db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    rows = db.query(GalleryEntry).order_by(GalleryEntry.id.desc()).all()
    return {"entries": [_serialize(db, e, settings, detail=True) for e in rows]}


class AdminHideIn(BaseModel):
    hidden: bool


@admin_router.post("/{eid}/hide")
def admin_hide_entry(eid: int, body: AdminHideIn, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    e = db.get(GalleryEntry, eid)
    if not e:
        raise HTTPException(404, "Nicht gefunden")
    e.status = "hidden" if body.hidden else "published"
    log_audit(db, "admin", f"user:{admin.id}", "gallery_entry_hidden" if body.hidden else "gallery_entry_unhidden",
              target=f"gallery:{eid}", meta={"slug": e.slug, "title": e.title})
    db.commit()
    return {"ok": True, "status": e.status}
