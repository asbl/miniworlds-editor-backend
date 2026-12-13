"""Import von GitHub-Beispielen in die öffentliche Galerie.

Ablauf: Repo-URL validieren (nur github.com, Owner-Allowlist), shallow clonen,
Dateien in das Editor-Projektformat konvertieren, Snapshot einfrieren. Der Code
wird nie serverseitig ausgeführt — er läuft nur im Browser der Besucher (Pyodide).
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import HTTPException
from sqlalchemy.orm import Session

from .config import Settings
from .editor_files import save_payload, valid_path
from .models import GalleryEntry, MediaAsset, Project, Save, ShareRequest, Snapshot, User, utcnow
from .security import encrypt_code, gen_code, hash_code
from .services import ALLOWED_MEDIA, check_media_head, default_quota, project_media_dir, snapshot_media_dir

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,59}$")
PROCESSING_COLLECTION_SLUG = "miniworlds-ex-processing"
PROCESSING_SKETCHES_QUERY = "?category=processing&sort=title"

LICENSE_PATTERNS = [
    ("CC0", ("cc0", "creative commons zero", "public domain dedication")),
    ("CC BY-SA", ("cc by-sa", "attribution-sharealike", "cc-by-sa")),
    ("CC BY-NC-SA", ("cc by-nc-sa", "attribution-noncommercial-sharealike")),
    ("CC BY-NC", ("cc by-nc", "attribution-noncommercial")),
    ("CC BY", ("cc by", "attribution 4.0", "creative commons attribution")),
    ("Apache-2.0", ("apache license",)),
    ("MIT", ("mit license", "permission is hereby granted, free of charge")),
    ("GPL", ("gnu general public license", "gpl-")),
]

LICENSE_FILENAMES = ("license", "licence", "copying", "asset_licenses")


def is_processing_collection(entry: GalleryEntry) -> bool:
    return entry.slug == PROCESSING_COLLECTION_SLUG and entry.category == "processing" and entry.repo_path is None


def gallery_github_url(entry: GalleryEntry) -> str | None:
    if not entry.repo_url or not entry.repo_url.startswith("https://"):
        return None
    url = entry.repo_url.removesuffix(".git")
    if entry.repo_path and entry.commit_sha:
        kind = "blob" if entry.repo_path.endswith(".py") else "tree"
        return f"{url}/{kind}/{entry.commit_sha}/{quote(entry.repo_path)}"
    return url


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:60] if SLUG_RE.match(slug) and len(slug) >= 3 else ""


def validate_repo_url(url: str, settings: Settings) -> str:
    """Normalisiert und prüft eine Git-URL: nur github.com (Allowlist) bzw. file:// in Tests."""
    url = (url or "").strip()
    if not url:
        raise HTTPException(400, "repo_url fehlt")
    if settings.gallery_allow_file_urls and url.startswith("file://"):
        path = urlsplit(url).path
        if not path or ".." in path.split("/"):
            raise HTTPException(400, "Ungültige file://-URL")
        return url
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname != "github.com" or parts.username or parts.password:
        raise HTTPException(400, "Nur https://github.com/<owner>/<repo> ist erlaubt")
    segments = [s for s in parts.path.split("/") if s]
    if len(segments) != 2 or any(s in (".", "..") or s.startswith(".") for s in segments):
        raise HTTPException(400, "Ungültiger Repository-Pfad")
    owner, repo = segments
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", owner) or not re.fullmatch(r"[A-Za-z0-9_.-]+", repo):
        raise HTTPException(400, "Ungültiger Repository-Name")
    allowed = [p.strip() for p in settings.gallery_repo_allowlist.split(",") if p.strip()]
    if allowed and not any(f"{owner}/".startswith(p) or p.startswith(f"{owner}/") for p in allowed):
        raise HTTPException(403, f"Repositories von „{owner}“ dürfen nicht importiert werden (Allowlist: {', '.join(allowed)})")
    return f"https://github.com/{owner}/{repo}.git"


def _run_git(args: list[str], cwd: Path, settings: Settings) -> str:
    try:
        proc = subprocess.run(
            ["git", *args], cwd=str(cwd), capture_output=True, text=True,
            timeout=max(5, settings.gallery_clone_timeout),
        )
    except subprocess.TimeoutExpired:
        raise HTTPException(408, "Git-Operation dauerte zu lange") from None
    except OSError:
        raise HTTPException(500, "git ist nicht verfügbar") from None
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        raise HTTPException(400, "Git fehlgeschlagen: " + (detail[-1] if detail else "unbekannter Fehler")[:300])
    return proc.stdout.strip()


def ls_remote_head(url: str, settings: Settings) -> str:
    out = _run_git(["ls-remote", url, "HEAD"], Path(settings.git_root), settings)
    sha = out.split()[0] if out else ""
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise HTTPException(400, "Konnte HEAD des Repositories nicht ermitteln")
    return sha


def temp_clone_dir(settings: Settings) -> Path:
    root = Path(settings.git_root) / "gallery"
    root.mkdir(parents=True, exist_ok=True)
    return root / secrets.token_hex(8)


def clone_checkout(url: str, dest: Path, commit_sha: str | None, settings: Settings) -> str:
    """Shallow-Checkout eines Repos; liefert den tatsächlich ausgecheckten Commit."""
    dest.mkdir(parents=True, exist_ok=True)
    _run_git(["init", "-q"], dest, settings)
    _run_git(["remote", "add", "origin", url], dest, settings)
    sha = commit_sha
    if sha:
        try:
            _run_git(["fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", sha], dest, settings)
        except HTTPException:
            try:
                _run_git(["fetch", "-q", "--depth", "1", "origin", sha], dest, settings)
            except HTTPException:
                sha = None  # SHA nicht erreichbar → Hauptzweig
    if not sha:
        try:
            _run_git(["fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", "HEAD"], dest, settings)
        except HTTPException:
            _run_git(["fetch", "-q", "--depth", "1", "origin", "HEAD"], dest, settings)
    _run_git(["checkout", "-q", "FETCH_HEAD"], dest, settings)
    return _run_git(["rev-parse", "HEAD"], dest, settings)


@dataclass
class ExampleFiles:
    source: str
    entry_path: str
    files: dict[str, bytes] = field(default_factory=dict)  # rel. Pfad -> Rohbytes
    media: list[tuple[str, bytes, str]] = field(default_factory=list)  # (rel, bytes, ext)
    manifest: dict[str, str] = field(default_factory=dict)  # rel -> sha256
    license: str = ""
    description: str = ""


def detect_license(text: str) -> str:
    low = text.lower()
    for label, needles in LICENSE_PATTERNS:
        if any(n in low for n in needles):
            return label
    return ""


def read_example(checkout: Path, repo_path: str | None, settings: Settings) -> ExampleFiles:
    """Liest ein Beispiel-Verzeichnis und wandelt es in Editor-Dateien um."""
    root = checkout
    selected = None
    if repo_path:
        rel = repo_path.strip().strip("/")
        if not rel or any(p in ("", ".", "..") for p in rel.split("/")):
            raise HTTPException(400, "repo_path ist ungültig")
        root = checkout / rel
        if not root.resolve().is_relative_to(checkout.resolve()):
            raise HTTPException(404, "repo_path nicht im Repository gefunden")
        if root.is_file() and root.suffix == ".py" and not root.is_symlink():
            selected = root.name
            root = root.parent
        elif not root.is_dir():
            raise HTTPException(404, "repo_path nicht im Repository gefunden")
    selected_cover = f"covers/{Path(selected).stem}.png" if selected else None
    files: dict[str, bytes] = {}
    total = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != ".git"]
        for fn in sorted(filenames):
            if fn == ".gitmodules" or fn.startswith(".git"):
                continue
            full = Path(dirpath) / fn
            rel = full.relative_to(root).as_posix()
            if selected:
                if rel == selected_cover:
                    rel = "cover.png"
                elif rel == selected:
                    rel = "main.py"
                elif rel.startswith("covers/") or full.suffix in {".py", ".pyc"} or rel in {"cover.png", "project.toml", "README.md"}:
                    continue
            if not valid_path(rel):
                raise HTTPException(400, f"Ungültiger Dateipfad im Repository: {rel[:120]}")
            if full.is_symlink() or not full.resolve().is_relative_to(root.resolve()):
                raise HTTPException(400, f"Symlink im Repository nicht erlaubt: {rel[:120]}")
            data = full.read_bytes()
            total += len(data)
            if len(files) >= settings.gallery_max_files:
                raise HTTPException(413, f"Zu viele Dateien (max {settings.gallery_max_files})")
            if total > settings.gallery_max_total_bytes:
                raise HTTPException(413, f"Beispiel zu groß (max {settings.gallery_max_total_bytes // 1048576} MiB)")
            files[rel] = data
    if selected and "main.py" in files:
        files["project.toml"] = b'[project]\nentry = "main.py"\n'
    if not files:
        raise HTTPException(404, "Keine Dateien im angegebenen Pfad")
    py_files = sorted(p for p in files if p.endswith(".py"))
    if not py_files:
        raise HTTPException(400, "Keine Python-Datei im Beispiel gefunden")
    entry = "main.py" if "main.py" in files else next((p for p in py_files if "/" not in p), py_files[0])
    try:
        source = files[entry].decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(400, f"{entry} ist kein UTF-8-Text") from None
    media = []
    for rel, data in files.items():
        ext = Path(rel).suffix.lower()
        if ext in ALLOWED_MEDIA and check_media_head(data[:16], ext):
            media.append((rel, data, ext))
    license_text = ""
    description = ""
    for rel, data in files.items():
        base = Path(rel).name.lower()
        if base.startswith(LICENSE_FILENAMES) and len(data) < 200_000:
            license_text += data.decode("utf-8", "replace") + "\n"
        elif base == "readme.md" and not description:
            description = data.decode("utf-8", "replace").strip()[:800]
    license_label = detect_license(license_text) or "siehe GitHub-Repo"
    manifest = {rel: hashlib.sha256(data).hexdigest() for rel, data in files.items()}
    return ExampleFiles(source=source, entry_path=entry, files=files, media=media,
                        manifest=manifest, license=license_label, description=description)


def create_import_project(db: Session, settings: Settings, teacher: User, title: str, ex: ExampleFiles, slug: str, repo_url: str, license_label: str) -> tuple[Project, Snapshot]:
    """Legt Galerie-Projekt + Save + Medien + ShareRequest + Snapshot an (eingefroren)."""
    from .routes.share_api import _freeze_snapshot
    from .projects import new_workspace

    code = gen_code()
    workspace = new_workspace(db, teacher.id, student=False)
    p = Project(
        code_hash=hash_code(code),
        code_enc=encrypt_code(code, settings.secret_key),
        teacher_id=teacher.id,
        workspace_id=workspace.id,
        project_type="teacher",
        title=title[:120],
        read_only=True,
        quota_bytes=default_quota(db, settings),
    )
    db.add(p)
    db.flush()
    # Medien als Assets anlegen; Dateischlüssel bleiben die Repo-Pfade.
    assets = []
    for rel, data, ext in ex.media:
        asset = MediaAsset(
            project_id=p.id,
            orig_name=rel[:255],
            mime=ALLOWED_MEDIA[ext][0],
            size_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            license=license_label[:64],
            source=repo_url[:2000],
        )
        db.add(asset)
        db.flush()
        asset.stored_name = f"{asset.id}{ext}"
        db.flush()
        assets.append(asset)
    files_b64 = {rel: base64.b64encode(data).decode() for rel, data in ex.files.items()}
    payload = save_payload(ex.source, None, files_b64)
    save = Save(project_id=p.id, payload=json.dumps(payload, ensure_ascii=False).encode(), size_bytes=0)
    save.size_bytes = len(save.payload)
    db.add(save)
    media_dir = project_media_dir(settings, p.id)
    media_dir.mkdir(parents=True, exist_ok=True)
    for (rel, data, ext), asset in zip(ex.media, assets):
        (media_dir / asset.stored_name).write_bytes(data)
    db.flush()
    sr = ShareRequest(
        project_id=p.id, status="approved", declaration_version="1",
        slug=slug, decided_at=utcnow(), decided_by=teacher.id,
    )
    db.add(sr)
    db.flush()
    snap = _freeze_snapshot(db, settings, p, slug, sr)
    return p, snap


def refreeze_snapshot(db: Session, settings: Settings, snap: Snapshot, p: Project, ex: ExampleFiles, repo_url: str, license_label: str) -> Snapshot:
    """Aktualisiert einen bestehenden Snapshot in place (neue Version, gleiche slug)."""
    from .archives import media_name

    # Alten Snapshot ersetzen: Medien-Dateien neu schreiben, Payload aktualisieren.
    media_rows = db.query(MediaAsset).filter_by(project_id=p.id).order_by(MediaAsset.id).all()
    files_b64 = {rel: base64.b64encode(data).decode() for rel, data in ex.files.items()}
    payload = save_payload(ex.source, None, files_b64)
    save = db.get(Save, p.id)
    if save:
        save.payload = json.dumps(payload, ensure_ascii=False).encode()
        save.size_bytes = len(save.payload)
        save.updated_at = utcnow()
    # Medienliste des Projekts an den neuen Stand anpassen (einfach: alles neu aufbauen).
    from .services import delete_project_files
    db.query(MediaAsset).filter_by(project_id=p.id).delete()
    delete_project_files(settings, p.id)
    assets = []
    for rel, data, ext in ex.media:
        asset = MediaAsset(
            project_id=p.id, orig_name=rel[:255], mime=ALLOWED_MEDIA[ext][0],
            size_bytes=len(data), sha256=hashlib.sha256(data).hexdigest(),
            license=license_label[:64], source=repo_url[:2000],
        )
        db.add(asset)
        db.flush()
        asset.stored_name = f"{asset.id}{ext}"
        db.flush()
        assets.append(asset)
    media_dir = project_media_dir(settings, p.id)
    media_dir.mkdir(parents=True, exist_ok=True)
    for (rel, data, ext), asset in zip(ex.media, assets):
        (media_dir / asset.stored_name).write_bytes(data)
    db.flush()
    # Snapshot-Payload direkt neu frieren (gleiche slug, Version + 1).
    frozen_media = {}
    for asset in assets:
        name = media_name(asset.id, asset.orig_name)
        key = name if name in files_b64 else asset.orig_name
        if key in files_b64:
            frozen_media[asset.id] = base64.b64decode(files_b64[key])
    snap_payload = {
        "project_id": p.id,
        "frozen_at": utcnow().isoformat(),
        "save": payload,
        "media": [
            {
                "asset_id": a.id, "stored_name": a.stored_name, "orig_name": a.orig_name,
                "mime": a.mime, "size_bytes": len(frozen_media.get(a.id, b"")),
                "license": a.license, "license_text": a.license_text, "source": a.source,
            }
            for a in assets if a.id in frozen_media
        ],
    }
    snap.payload = json.dumps(snap_payload, ensure_ascii=False).encode()
    snap.version += 1
    dst_dir = snapshot_media_dir(settings, snap.id)
    if dst_dir.exists():
        shutil.rmtree(dst_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)
    for a in assets:
        if a.id in frozen_media:
            (dst_dir / a.stored_name).write_bytes(frozen_media[a.id])
    return snap


def diff_manifests(old_json: str, new_manifest: dict[str, str]) -> list[str]:
    try:
        old = json.loads(old_json or "{}")
    except ValueError:
        old = {}
    changed = [p for p, h in new_manifest.items() if old.get(p) != h]
    changed += [p for p in old if p not in new_manifest]
    return sorted(changed)


def first_image_asset_id(snap: Snapshot) -> int | None:
    try:
        payload = json.loads(snap.payload)
    except ValueError:
        return None
    images = [m for m in payload.get("media", []) if str(m.get("mime", "")).startswith("image/")]
    cover = next((m for m in images if m.get("orig_name") == "cover.png"), None)
    if cover or images:
        return (cover or images[0]).get("asset_id")
    return None


def learning_data(value: object) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError
    challenges = value.get("challenges")
    if not isinstance(challenges, list) or len(challenges) != 3 or not all(
        isinstance(text, str) and text.strip() and len(text) <= 240 for text in challenges
    ):
        raise ValueError
    if value.get("kind") not in ("spiel", "simulation", "zeichnung", "grundlagen") or value.get("control") not in ("maus", "tastatur", "beide", "keine"):
        raise ValueError
    result = {key: value[key] for key in ("kind", "control", "challenges")}
    if "trail" in value or "step" in value:
        trail, step = value.get("trail"), value.get("step")
        if not isinstance(trail, str) or not trail.strip() or len(trail) > 80 or type(step) is not int or not 1 <= step <= 500:
            raise ValueError
        result.update(trail=trail, step=step)
    return result


def fetch_catalog(settings: Settings, *, strict: bool = False) -> list[dict]:
    """Lädt gallery.json aus dem Meta-Repository (Katalog der Submodule)."""
    url = settings.gallery_catalog_url
    if settings.gallery_allow_file_urls and url.startswith("file://"):
        data = Path(urlsplit(url).path).read_bytes()
    else:
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname:
            raise HTTPException(400, "Katalog-URL muss https sein")
        req = urllib.request.Request(url, headers={"User-Agent": "miniworlds-backend", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = resp.read(1_000_001)
        except Exception:
            raise HTTPException(502, "Katalog konnte nicht geladen werden") from None
    if len(data) > 1_000_000:
        raise HTTPException(502, "Katalog ist zu groß")
    try:
        doc = json.loads(data)
        examples = doc["examples"]
        if not isinstance(examples, list) or len(examples) > 500:
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise HTTPException(502, "Katalog hat ein ungültiges Format") from None
    out = []
    for item in examples:
        try:
            name = str(item["name"])[:120]
            repo_url = validate_repo_url(str(item["repo_url"]), settings)
            commit = str(item["commit"])
            if not re.fullmatch(r"[0-9a-f]{40}", commit):
                raise ValueError
            out.append({
                "name": name,
                "category": str(item.get("category", ""))[:64],
                "path": str(item.get("path", ""))[:255],
                "repo_path": str(item.get("repo_path") or "")[:255],
                "learning": learning_data(item.get("learning")),
                "tags": ",".join(tag[:32] for tag in item.get("tags", []) if isinstance(tag, str))[:255],
                "repo_url": repo_url,
                "commit": commit,
                "title": str(item.get("title", ""))[:200],
                "description": str(item.get("description", ""))[:2000],
                "license": str(item.get("license", ""))[:64],
            })
        except (KeyError, TypeError, ValueError, HTTPException):
            continue  # defekte Katalogeinträge werden einzeln übersprungen
    if strict and (not out or len(out) != len(examples)):
        raise HTTPException(502, "Katalog unvollständig oder ungültig. Kein Sammelimport durchgeführt.")
    return out


def backfill_gallery_entries(db: Session, settings: Settings) -> int:
    """Legt für aktive Snapshots ohne Galerie-Eintrag einen (versteckten) Eintrag an."""
    existing = {e.snapshot_id for e in db.query(GalleryEntry).all() if e.snapshot_id}
    count = 0
    for snap in db.query(Snapshot).filter_by(active=True).all():
        if snap.id in existing or snap.slug is None:
            continue
        if db.query(GalleryEntry).filter_by(slug=snap.slug).first():
            continue
        sr = db.get(ShareRequest, snap.share_request_id)
        p = db.get(Project, snap.project_id)
        owner = sr.decided_by if sr and sr.decided_by else (p.teacher_id if p else None)
        if not owner:
            continue
        entry = GalleryEntry(
            slug=snap.slug,
            title=f"Beispiel {snap.slug}",
            source_type="snapshot",
            mode="snapshot",
            snapshot_id=snap.id,
            status="hidden",
            published_by=owner,
            cover_asset_id=first_image_asset_id(snap),
        )
        db.add(entry)
        count += 1
    db.commit()
    return count
