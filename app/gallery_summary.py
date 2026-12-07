"""Kurzbeschreibung für die Galerie-Karte: Was erwartet mich bei „Starten“?

Eine von der Lehrkraft gepflegte Kurzbeschreibung hat Vorrang. Sonst wird sie aus
der Beschreibung (bzw. dem README) und der im Programm erkannten Bedienung gebildet.
"""
from __future__ import annotations

import base64
import json
import re
from functools import lru_cache

MAX_SHORT = 200

# Platzhalter aus dem Katalog (scripts/split_examples.py) sagen nichts über das Programm.
_PLACEHOLDER = re.compile(r"^Beispiel „.*“ \(Kategorie .*\) aus miniworlds_examples$")
_KEYBOARD = re.compile(r"\bon_key_\w+|\bon_pressed_\w+|\bis_key_pressed\b|\bkeyboard\.")
_MOUSE = re.compile(r"\bon_clicked\w*|\bon_mouse_\w+|\bmouse\.|\bget_mouse_\w+")
_KEYBOARD_DESCRIPTION = re.compile(
    r"\b(?:Tastatur|WASD|Leertaste|Pfeiltasten|Tastendruck)\b|\bmit [WASD](?:/[WASD]| (?:vorwärts|rückwärts))\b",
    re.IGNORECASE,
)


def first_sentences(text: str, limit: int) -> str:
    """Erster Fließtext-Absatz eines Markdown-Textes, an Satzgrenzen gekürzt."""
    text = re.sub(r"```.*?(```|$)|<!--.*?(-->|$)", "\n\n", text or "", flags=re.S)
    paragraph: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        # Überschriften, Tabellen und reine Bild-/Badge-Zeilen beschreiben nichts.
        skip = line.startswith(("#", "|", "---", "===")) or not re.sub(r"\[?!\[[^\]]*\]\([^)]*\)(\]\([^)]*\))?", "", line).strip()
        if skip:
            if paragraph:
                break
            continue
        paragraph.append(re.sub(r"^([-*+>]|\d+\.)\s+", "", line))
    plain = " ".join(paragraph)
    plain = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", plain)
    plain = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", plain)
    plain = re.sub(r"<[^>]+>|[*`]|__", "", plain)
    plain = " ".join(plain.split())
    if _PLACEHOLDER.match(plain):
        return ""
    if len(plain) <= limit:
        return plain
    result = ""
    for sentence in re.split(r"(?<=[.!?])\s+", plain):
        candidate = f"{result} {sentence}".strip()
        if len(candidate) > limit:
            break
        result = candidate
    return result or plain[: limit - 1].rsplit(" ", 1)[0] + "…"


@lru_cache(maxsize=512)
def _snapshot_facts(snapshot_id: int, version: int, frozen: bytes) -> tuple[str, str]:
    """(README-Text, Bedienhinweis) aus dem eingefrorenen Programm."""
    try:
        save = json.loads(frozen).get("save") or {}
        files = {name: base64.b64decode(content) for name, content in (save.get("files") or {}).items()
                 if name.endswith(".py") or name.lower() == "readme.md"}
    except (ValueError, TypeError, AttributeError):
        return "", ""
    readme = next((data for name, data in files.items() if name.lower() == "readme.md"), b"")
    code = "\n".join([save.get("source") or ""] + [d.decode("utf-8", "replace") for n, d in files.items() if n.endswith(".py")])
    code = re.sub(r"#.*", "", code)
    inputs = [label for label, pattern in (("Tastatur", _KEYBOARD), ("Maus", _MOUSE)) if pattern.search(code)]
    hint = f"Steuerung: {' und '.join(inputs)}." if inputs else ""
    return readme.decode("utf-8", "replace")[:4000], hint


def short_description(manual: str, description: str, snapshot=None) -> str:
    if manual:
        return manual
    readme, hint = _snapshot_facts(snapshot.id, snapshot.version, bytes(snapshot.payload)) if snapshot else ("", "")
    room = MAX_SHORT - (len(hint) + 1 if hint else 0)
    text = first_sentences(description, room) or first_sentences(readme, room)
    return " ".join(part for part in (text, hint) if part)


def uses_keyboard(tags: list[str], description: str, snapshot) -> bool:
    if "tastatur" in tags or _KEYBOARD_DESCRIPTION.search(description):
        return True
    return bool(snapshot and "Tastatur" in _snapshot_facts(snapshot.id, snapshot.version, bytes(snapshot.payload))[1])
