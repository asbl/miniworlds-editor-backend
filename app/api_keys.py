"""Rechtebereiche und Erzeugung von Lehrer-API-Schlüsseln.

Ein Schlüssel gehört genau einer Lehrkraft und gilt nur bis zum Ablaufdatum.
Er ersetzt nie die Anmeldung im Browser: Schlüsselverwaltung, Massenexporte,
Passwortwechsel und die Selbstauskunft bleiben der Cookie-Sitzung vorbehalten.

Ein Schlüssel darf nur Endpunkte benutzen, denen hier ein Rechtebereich
zugeordnet ist. Neue Lehrer-Endpunkte sind damit zunächst für Schlüssel
gesperrt und werden bewusst freigegeben — ``None`` heißt „nur mit Sitzung“.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets

from .models import aware

KEY_PREFIX = "mwkey_"
DISPLAY_LENGTH = 6  # sichtbare Zeichen nach dem Präfix
MAX_KEYS_PER_TEACHER = 20  # mehr Schlüssel sind in der Übersicht kaum zu überblicken
MIN_KEY_MINUTES = 1  # ein Schlüssel soll wenigstens für einen Durchlauf gelten


# Rechtebereiche, die eine Lehrkraft auswählen kann (id -> Beschreibung).
# Die Beschreibung erscheint im Dashboard und muss alles nennen, was er erlaubt.
SCOPES = {
    "read": "Projekte, Klassen, Aufgaben und Abgaben lesen — ohne Zugangscodes",
    "codes": "Zugangscodes im Klartext lesen. Jeder Code öffnet sein Schülerprojekt",
    "projects": "Klassen, Projekte, Vorlagen und Codes anlegen, ändern und löschen",
    "tasks": "Aufgaben und Abgaben anlegen, zuweisen, bewerten und herunterladen",
    "shares": "Öffentliche Freigaben und Galeriebeiträge veröffentlichen oder zurückziehen",
}

# Nur mit angemeldeter Lehrkraft: Schlüsselverwaltung, Massenausgaben und der interaktive
# Editor-Angebotsfluss (Popup /teacher/offer braucht die Cookie-Session samt CSRF).
SESSION_ONLY = frozenset({
    "api-keys", "export", "projects.xlsx", "projects.csv", "code-downloads.xlsx", "code-downloads.docx",
    "offers", "share-declaration",
})
_READ = frozenset({"GET", "HEAD", "OPTIONS"})


def new_api_key() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(32)


def hash_api_key(token: str, secret: str) -> str:
    """Hash mit dem Serversecret: ein Datenbankabzug allein genügt nicht zum Prüfen eines geratenen Schlüssels."""
    return hmac.new(secret.encode(), token.encode(), hashlib.sha256).hexdigest()


def api_key_prefix(token: str) -> str:
    """Kurzform für die Übersicht; ohne den Rest des Schlüssels nutzlos."""
    return token[: len(KEY_PREFIX) + DISPLAY_LENGTH]


def clean_key_name(name: str) -> str:
    """Bezeichnung ohne Steuerzeichen — sie erscheint in Listen und im Protokoll."""
    return "".join(ch for ch in name.strip() if ch.isprintable())[:120]


def api_key_view(row, now) -> dict:
    """Übersicht eines Schlüssels ohne Klartext (das Präfix dient der Wiedererkennung)."""
    expires_at = aware(row.expires_at)
    return {
        "id": row.id,
        "name": row.name,
        "prefix": row.prefix,
        "scopes": sorted(row.scope_set()),
        "created_at": aware(row.created_at),
        "expires_at": expires_at,
        "last_used_at": aware(row.last_used_at),
        "expired": expires_at is not None and expires_at <= now,
    }


def required_scope(method: str, path: str, with_code: bool = False) -> str | None:
    """Rechtebereich für einen Lehrer-Endpunkt.

    ``None`` bedeutet: nur mit angemeldeter Lehrkraft (Cookie-Sitzung). Das ist
    auch der Standard für nicht aufgeführte Endpunkte. Verglichen wird das erste
    Pfadsegment, damit später angelegte Wege nicht stillschweigend miterben.
    """
    prefix = "/api/teacher/"
    if not path.startswith(prefix):
        return None
    rest = path[len(prefix):]
    first = rest.split("/", 1)[0]
    write = method not in _READ
    if first in SESSION_ONLY:
        return None
    if first in ("me", "audit"):
        return None if write else "read"
    # Beides enthält die Zugangscodes der Schülerprojekte im Klartext.
    if first == "share-requests":
        return "shares" if write else "codes"
    if first in ("public-tasks", "my-public-tasks") or rest.endswith("/publish"):
        return "shares"
    if first == "courses":
        return "projects" if write else "read"
    if first == "template-codes":
        return "projects" if write else "codes"
    if first == "projects":
        if write:
            return "projects"
        return "codes" if with_code or rest.endswith("/code") else "read"
    if first == "tasks":
        return "tasks" if write else ("codes" if rest.endswith("/submissions") else "read")
    if first == "gallery-entries":
        # Galerie-Einträge (Beispiele) gehören zum Bereich „shares“ (Veröffentlichung).
        return "shares" if write else "read"
    if first in ("submissions", "gallery"):
        return "tasks" if write else "read"
    return None
