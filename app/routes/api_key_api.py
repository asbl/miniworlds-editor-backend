"""Selbstverwaltung befristeter API-Schlüssel für Lehrkräfte.

Die Schlüssel sind für Werkzeuge gedacht, die im Auftrag der Lehrkraft viele
Beispiele anlegen. Erzeugen, Auflisten und Widerrufen verlangt immer die
Cookie-Sitzung; ein Schlüssel kann nie weitere Schlüssel erzeugen.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..api_keys import MAX_KEYS_PER_TEACHER, MIN_KEY_MINUTES, SCOPES, api_key_prefix, api_key_view, clean_key_name, hash_api_key, new_api_key
from ..audit import log_audit
from ..config import Settings
from ..deps import get_db, get_settings, require_csrf, require_session_teacher
from ..models import ApiKey, User, utcnow
from .teacher_api import utc_date

router = APIRouter(prefix="/api/teacher/api-keys", tags=["api-keys"],
                   dependencies=[Depends(require_session_teacher), Depends(require_csrf)])


class ApiKeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    scopes: list[str] = Field(min_length=1, max_length=len(SCOPES))
    expires_at: datetime


@router.get("/scopes")
def key_scopes(settings: Settings = Depends(get_settings)):
    """Rechtebereiche und Grenzen für das Formular."""
    today = utcnow().date()
    return {
        "scopes": [{"id": key, "label": label} for key, label in SCOPES.items()],
        "max_days": settings.api_key_max_days,
        "today": today.isoformat(),
        "max_date": (today + timedelta(days=settings.api_key_max_days)).isoformat(),
    }


@router.get("")
def list_keys(teacher: User = Depends(require_session_teacher), db: Session = Depends(get_db)):
    now = utcnow()
    rows = db.query(ApiKey).filter_by(user_id=teacher.id).order_by(ApiKey.id.desc()).all()
    return {"keys": [api_key_view(row, now) for row in rows]}


@router.post("")
def create_key(body: ApiKeyIn, teacher: User = Depends(require_session_teacher),
               db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    name = clean_key_name(body.name)
    if not name:
        raise HTTPException(422, "Bitte eine Bezeichnung eingeben")
    unknown = [s for s in body.scopes if s not in SCOPES]
    if unknown:
        raise HTTPException(422, "Unbekannte Rechtebereiche: " + ", ".join(sorted(set(unknown))))
    scopes = sorted(set(body.scopes))
    expires_at = utc_date(body.expires_at)
    if expires_at is None:
        raise HTTPException(422, "Bitte ein Ablaufdatum angeben")
    now = utcnow()
    latest = now + timedelta(days=settings.api_key_max_days)
    earliest = now + timedelta(minutes=MIN_KEY_MINUTES)
    if expires_at < earliest:
        raise HTTPException(422, f"Schlüssel gelten mindestens {MIN_KEY_MINUTES} Minuten")
    if expires_at > latest:
        raise HTTPException(422, f"Schlüssel sind höchstens {settings.api_key_max_days} Tage gültig (bis {latest.date().isoformat()})")
    existing = db.query(ApiKey).filter_by(user_id=teacher.id).count()
    if existing >= MAX_KEYS_PER_TEACHER:
        raise HTTPException(409, f"Höchstens {MAX_KEYS_PER_TEACHER} Schlüssel gleichzeitig. Bitte zuerst einen Schlüssel widerrufen.")

    token = new_api_key()
    row = ApiKey(user_id=teacher.id, name=name, prefix=api_key_prefix(token),
                 token_hash=hash_api_key(token, settings.secret_key),
                 scopes=",".join(scopes), expires_at=expires_at)
    db.add(row)
    db.flush()
    log_audit(db, "teacher", f"user:{teacher.id}", "api_key_created", target=f"apikey:{row.id}", meta={"scopes": scopes})
    db.commit()
    return {"key": api_key_view(row, utcnow()), "token": token}


@router.delete("/{kid}")
def revoke_key(kid: int, teacher: User = Depends(require_session_teacher), db: Session = Depends(get_db)):
    """Widerruf: der Schlüssel gilt ab sofort nicht mehr und wird entfernt."""
    row = db.get(ApiKey, kid)
    if not row or row.user_id != teacher.id:
        raise HTTPException(404, "Schlüssel nicht gefunden")
    db.delete(row)
    log_audit(db, "teacher", f"user:{teacher.id}", "api_key_revoked", target=f"apikey:{kid}")
    db.commit()
    return {"ok": True}
