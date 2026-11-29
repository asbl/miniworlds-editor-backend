#!/usr/bin/env python3
"""Legt für alle aktiven öffentlichen Snapshots ohne Galerie-Eintrag einen
versteckten Galerie-Eintrag an (einmalig, z. B. nach dem Galerie-Rollout).

    DATABASE_URL=sqlite:////data/app.db python scripts/backfill_gallery.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import load_settings  # noqa: E402
from app.db import make_engine, make_session_factory  # noqa: E402
from app.gallery_import import backfill_gallery_entries  # noqa: E402


def main():
    settings = load_settings()
    engine = make_engine(settings.database_url)
    SessionLocal = make_session_factory(engine)
    with SessionLocal() as db:
        count = backfill_gallery_entries(db, settings)
    engine.dispose()
    print(f"{count} Galerie-Einträge angelegt (versteckt).")


if __name__ == "__main__":
    main()
