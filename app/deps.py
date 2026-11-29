from __future__ import annotations

from datetime import timedelta

import hmac
from contextlib import nullcontext

from fastapi import Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from .api_keys import KEY_PREFIX, SCOPES, hash_api_key, required_scope
from .config import Settings
from .models import ApiKey, Project, Session as DbSession, User, aware, utcnow
from .security import csrf_token, hash_token, verify_student_token
from .locking import project_write_lock
from .projects import require_active_code, student_binding


def get_db(request: Request):
    db: Session = request.app.state.SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    token = request.cookies.get("session")
    if not token:
        return None
    sess = db.query(DbSession).filter_by(token_hash=hash_token(token)).first()
    if not sess or aware(sess.expires_at) < utcnow():
        return None
    user = db.get(User, sess.user_id)
    if not user or user.disabled:
        return None
    return user


def _lookup_api_key(request: Request, db: Session, settings: Settings) -> ApiKey | None:
    auth = request.headers.get("Authorization", "")
    token = auth.removeprefix("Bearer ").strip()
    if not token.startswith(KEY_PREFIX):
        return None
    row = db.query(ApiKey).filter_by(token_hash=hash_api_key(token, settings.secret_key)).first()
    if row is None:
        return None
    expires_at = aware(row.expires_at)
    if expires_at is None or expires_at <= utcnow():
        return None
    user = db.get(User, row.user_id)
    if user is None or user.disabled or user.role != "teacher":
        return None
    now = utcnow()
    # Ein Werkzeug darf den Server nicht mit Anfragen überlaufen; Anfragen mit
    # abgelehntem Bereich zählen mit, damit kein Raten auf Kosten der Klasse geht.
    if not request.app.state.rate_limiter.allow(f"apikey:{row.id}", settings.api_key_rate_per_minute, 60):
        raise HTTPException(429, "Zu viele Anfragen mit diesem Schlüssel — bitte kurz warten.")
    last = aware(row.last_used_at)
    # Nur etwa einmal pro Minute schreiben: ein reiner Lesezugriff soll keine
    # Schreibtransaktion auslösen, die mit der Wartung in Konflikt geraten kann.
    if last is None or now - last > timedelta(minutes=1):
        row.last_used_at = now
        db.commit()
    # Für das Protokoll: alle Handlungen dieser Anfrage sind dem Schlüssel zuzuordnen.
    db.info["api_key_id"] = row.id
    return row


def current_api_key(request: Request, db: Session) -> ApiKey | None:
    """Gültiger Schlüssel einer Lehrkraft; pro Anfrage nur einmal gesucht."""
    if not hasattr(request.state, "api_key"):
        request.state.api_key = _lookup_api_key(request, db, request.app.state.settings)
    return request.state.api_key


def require_role(role: str):
    def dep(request: Request, db: Session = Depends(get_db)) -> User:
        user = get_current_user(request, db)
        if user is None:
            key = current_api_key(request, db)
            if key is None:
                raise HTTPException(401, "Nicht angemeldet")
            if role != "teacher":
                raise HTTPException(403, "Keine Berechtigung für diese Rolle")
            with_code = request.query_params.get("with_code", "").lower() not in ("", "0", "false", "f", "no")
            needed = required_scope(request.method, request.url.path, with_code=with_code)
            if needed is None:
                raise HTTPException(403, "Dieser Bereich bleibt der angemeldeten Lehrkraft vorbehalten")
            if needed not in key.scope_set():
                raise HTTPException(403, f"Diesem Schlüssel fehlt der Bereich „{SCOPES[needed]}“")
            user = db.get(User, key.user_id)
        if user.role != role:
            raise HTTPException(403, "Keine Berechtigung für diese Rolle")
        return user

    return dep


require_admin = require_role("admin")
require_teacher = require_role("teacher")


def require_session_teacher(request: Request, db: Session = Depends(get_db)) -> User:
    """Nur die Cookie-Sitzung: Schlüsselverwaltung gehört nicht in Werkzeughände."""
    user = get_current_user(request, db)
    if not user:
        raise HTTPException(401, "Nicht angemeldet")
    if user.role != "teacher":
        raise HTTPException(403, "Keine Berechtigung für diese Rolle")
    return user


def require_csrf(request: Request, db: Session = Depends(get_db)) -> None:
    """Double-Submit-Check für Cookie-authentifizierte unsafe Requests (JSON-API).

    Ein Schlüssel wird im Header mitgeschickt und nicht vom Browser angehängt,
    deshalb ist hier kein CSRF-Schutz nötig (und kein Cookie vorhanden).
    """
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    token = request.cookies.get("session")
    if not token:
        # Ohne Cookie kann nur ein Schlüssel im Header die Anfrage tragen;
        # er wird nicht vom Browser angehängt und braucht deshalb keinen Schutz.
        if current_api_key(request, db) is None:
            raise HTTPException(401, "Nicht angemeldet")
        return
    header = request.headers.get("X-CSRF-Token", "")
    expected = csrf_token(request.app.state.settings.secret_key, token)
    if not hmac.compare_digest(header, expected):
        raise HTTPException(403, "CSRF-Token fehlt oder ist ungültig")


def _load_student_project(db: Session, pid: int, code_prefix: str) -> Project:
    """DB-Prüfungen für Schüler-Tokens (läuft im Threadpool, nicht im Eventloop)."""
    project = db.get(Project, pid)
    if not project or not hmac.compare_digest(student_binding(db, project)[:16], code_prefix):
        raise HTTPException(401, "Token passt nicht mehr zum Code (Code wurde geändert?)")
    require_active_code(db, project)
    return project


async def get_student_project(request: Request, db: Session = Depends(get_db)):
    """Schüler-Authentifizierung per signiertem Bearer-Token (an Code-Hash gebunden)."""
    auth = request.headers.get("Authorization", "")
    token = auth.removeprefix("Bearer ").strip()
    payload = verify_student_token(request.app.state.settings.secret_key, token)
    if not payload:
        raise HTTPException(401, "Ungültiger oder abgelaufener Token")
    settings = request.app.state.settings
    lock = project_write_lock(settings, int(payload["pid"])) if request.method in {"POST", "PUT", "PATCH", "DELETE"} else nullcontext()
    async with lock:
        project = await run_in_threadpool(_load_student_project, db, int(payload["pid"]), str(payload["ch"]))
        yield project
