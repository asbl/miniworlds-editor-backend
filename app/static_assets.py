"""Versionskennung der statischen Dateien.

JS und CSS ändern sich nur mit einem Deployment. Hängt die gebaute Revision in der
URL, darf der Browser sie dauerhaft behalten und muss sie nicht bei jedem Seitenaufbau
erneut prüfen — teacher.js und das Tabellen-Vendor-Bundle sind zusammen über ein
Megabyte. Ohne Revision (lokale Entwicklung, Tests) bleibt die URL unverändert und die
Dateien werden wie bisher jedes Mal geprüft.
"""
from __future__ import annotations

import os


def static_version() -> str:
    revision = os.environ.get("BACKEND_REVISION", "").strip()
    return "" if revision in ("", "development") else revision


def static_url(path: str) -> str:
    version = static_version()
    return f"{path}?v={version}" if version else path
