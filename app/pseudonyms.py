"""Pseudonyme für Schüler-Arbeitsbereiche."""

import secrets

from sqlalchemy import select

from .models import Workspace

COLORS = ("Azur", "Blau", "Gelb", "Gold", "Grau", "Grün", "Indigo", "Koralle",
          "Kupfer", "Lila", "Mint", "Ocker", "Orange", "Rosa", "Rot", "Silber", "Türkis", "Violett")
ANIMALS = ("Adler", "Biber", "Dachs", "Delfin", "Eichhörnchen", "Eule", "Falke", "Flamingo",
           "Fuchs", "Gecko", "Hase", "Igel", "Koala", "Kranich", "Luchs", "Otter", "Panda",
           "Papagei", "Pinguin", "Reh", "Robbe", "Schwan", "Tiger", "Wal", "Wolf", "Zebra")


def available_pseudonym(db):
    """Vergabe innerhalb eines bereits begonnenen SQLite-Schreibvorgangs."""
    for _ in range(100):
        candidate = f"{secrets.choice(COLORS)}{secrets.choice(ANIMALS)}{secrets.randbelow(1000):03d}"
        if db.execute(select(Workspace.pseudonym).where(Workspace.pseudonym == candidate)).scalar_one_or_none() is None:
            return candidate
    raise RuntimeError("Es konnte kein freies Pseudonym vergeben werden.")
