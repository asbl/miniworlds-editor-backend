"""Plugin für den Classroom-Marketplace (Protokoll ``classroom.plugin/1``).

Der Classroom-Server ruft Manifest, Status und Launch ab; Lehrkräfte landen über
einen einmal einlösbaren Link angemeldet im Lehrerbereich. Ohne
``CLASSROOM_PLUGIN_TOKEN`` gibt es keine dieser Adressen (404).

Angemeldet wird nur, wen ``CLASSROOM_PLUGIN_TEACHERS`` ausdrücklich zuordnet
(Classroom-Benutzername=E-Mail). Alle anderen sehen die normale Anmeldung.
Admin-Konten sind nie erreichbar, und der Status enthält nur Zählungen.
"""
from __future__ import annotations

import hmac
import secrets
import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..audit import log_audit
from ..config import Settings
from ..deps import get_db, get_settings
from ..locking import async_write_lock
from ..models import Course, Project, User
from .auth_api import _issue_session
from .player_api import API_MANIFEST

PROTOCOL = "classroom.plugin/1"
PLUGIN_ID = "miniworlds"
PLUGIN_NAME = "miniworlds"
DESCRIPTION = ("Python-Projekte mit miniworlds im Browser: Klassen, Projektcodes, Aufgaben, "
               "Abgaben und Galerie. Lernende arbeiten im Editor, Lehrkräfte im Lehrerbereich.")
API_PATH = "/plugin/api/v1"
TICKET_SECONDS = 60
MAX_TICKETS = 500


class TicketStore:
    """Kurzlebige Einmaltickets im Arbeitsspeicher (der Dienst läuft in einem Prozess)."""

    def __init__(self) -> None:
        self._tickets: dict[str, tuple[float, str]] = {}
        self._lock = threading.Lock()

    def issue(self, user: str) -> str:
        now = time.monotonic()
        ticket = secrets.token_urlsafe(32)
        with self._lock:
            for key in [k for k, (until, _) in self._tickets.items() if until <= now]:
                del self._tickets[key]
            while len(self._tickets) >= MAX_TICKETS:
                del self._tickets[next(iter(self._tickets))]
            self._tickets[ticket] = (now + TICKET_SECONDS, user)
        return ticket

    def redeem(self, ticket: str) -> str | None:
        with self._lock:
            entry = self._tickets.pop(ticket, None)
        if entry is None or entry[0] <= time.monotonic():
            return None
        return entry[1]


def _enabled(settings: Settings = Depends(get_settings)) -> Settings:
    if not settings.classroom_plugin_token:
        raise HTTPException(404, "Not Found")
    return settings


def _authorized(request: Request, settings: Settings = Depends(_enabled)) -> Settings:
    token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(token.encode(), settings.classroom_plugin_token.encode()):
        raise HTTPException(401, "Token fehlt oder ist ungültig")
    return settings


router = APIRouter(tags=["classroom-plugin"], include_in_schema=False)


@router.get("/.well-known/classroom-plugin.json")
def manifest(settings: Settings = Depends(_enabled)):
    base = settings.base_url.rstrip("/")
    # Keine weiteren Felder: ältere Classroom-Server lehnen unbekannte ab.
    return {
        "protocol": PROTOCOL,
        "id": PLUGIN_ID,
        "name": PLUGIN_NAME,
        "version": API_MANIFEST["version"],
        "description": DESCRIPTION,
        "api_base": base + API_PATH,
        # Gleiche Herkunft ist Pflicht; /play leitet zum Editor weiter.
        "join_url": base + "/play",
        "capabilities": ["status", "launch"],
    }


@router.get(API_PATH + "/status")
def status(settings: Settings = Depends(_authorized), db: Session = Depends(get_db)):
    return {
        "protocol": PROTOCOL,
        "ok": True,
        "name": PLUGIN_NAME,
        "version": API_MANIFEST["version"],
        "Klassen": db.query(Course).filter(Course.archived.is_(False)).count(),
        "Projekte": db.query(Project).count(),
    }


class LaunchIn(BaseModel):
    user: str = Field(pattern=r"^[A-Za-z0-9._-]{1,64}$")
    optionen: dict | None = None  # Teil des Protokolls; miniworlds wertet sie nicht aus


@router.post(API_PATH + "/launch")
def launch(body: LaunchIn, request: Request, settings: Settings = Depends(_authorized)):
    ticket = request.app.state.classroom_tickets.issue(body.user)
    return {
        "protocol": PROTOCOL,
        "launch_url": f"{settings.base_url.rstrip('/')}/plugin/launch?ticket={ticket}",
        "expires_in": TICKET_SECONDS,
    }


@router.get("/plugin/launch")
async def redeem(request: Request, ticket: str = "", settings: Settings = Depends(_enabled),
                 db: Session = Depends(get_db)):
    user = request.app.state.classroom_tickets.redeem(ticket)
    if user is None:
        raise HTTPException(403, "Der Startlink ist abgelaufen oder wurde schon benutzt. "
                                 "Bitte im Classroom erneut auf „Starten“ klicken.")
    email = settings.classroom_teachers().get(user)
    teacher = db.query(User).filter_by(email=email, role="teacher", disabled=False).first() if email else None
    if teacher is None:
        return RedirectResponse("/teacher/login", status_code=303)
    response = RedirectResponse("/teacher", status_code=303)
    async with async_write_lock(settings):
        log_audit(db, "teacher", f"user:{teacher.id}", "classroom_launch", target="classroom")
        _issue_session(response, db, settings, teacher)
    return response
