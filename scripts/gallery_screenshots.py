#!/usr/bin/env python3
"""Erzeugt Vorschaubilder für die Galerie: Programm einmal starten, Welt fotografieren, hochladen.

Läuft bewusst außerhalb des Backends, denn dabei wird fremder Code ausgeführt (in der
Browser-Sandbox). Braucht Playwright mit Chromium und in MINIWORLDS_API_KEY einen
Schlüssel mit dem Bereich „shares“. Bearbeitet nur die eigenen Einträge.

    python scripts/gallery_screenshots.py https://miniworlds.opencoding.de [--force] [--slug x]
"""
from __future__ import annotations

import argparse
import os
import sys
import time

BOOT_TIMEOUT_MS = 180_000  # Pyodide und miniworlds werden beim ersten Mal geladen
# Anzahl verschiedener Farben, grob abgetastet; 1 = noch nichts bzw. nur eine leere Fläche.
COLORS_JS = """c => {
  const o = document.createElement('canvas'); o.width = o.height = 64;
  const x = o.getContext('2d'); x.drawImage(c, 0, 0, 64, 64);
  const d = x.getImageData(0, 0, 64, 64).data, seen = new Set();
  for (let i = 0; i < d.length; i += 4) seen.add((d[i] << 16) | (d[i + 1] << 8) | d[i + 2]);
  return seen.size;
}"""
DRAW_TIMEOUT_S = 60


def pending(entries: list[dict], force: bool, slug: str | None) -> list[dict]:
    return [e for e in entries
            if e["player_url"] and not e["has_cover"] and (force or not e["screenshot_at"])
            and (not slug or e["slug"] == slug)]


def capture(browser, url: str, wait_ms: int) -> bytes:
    context = browser.new_context(viewport={"width": 1280, "height": 900})
    try:
        page = context.new_page()
        page.goto(url)
        page.get_by_role("status").filter(has_text="Schreibgeschützte Vorschau").wait_for(timeout=BOOT_TIMEOUT_MS)
        frame = page.frame_locator("#editor-preview")
        frame.locator(".world-status").filter(has_text="Ready").or_(
            frame.locator(".world-status").filter(has_text="Bereit")).wait_for(timeout=BOOT_TIMEOUT_MS)
        frame.locator(".toolbar .run").click()
        world = frame.locator("canvas.world-canvas")
        console = frame.locator(".console-lines")
        # Die Zeichenfläche ist schon vor dem ersten Bild da (schwarz): auf Inhalt warten.
        deadline = time.monotonic() + DRAW_TIMEOUT_S
        while not (world.count() and world.evaluate(COLORS_JS) > 1):
            if "Traceback" in " ".join(console.all_inner_texts()):
                raise RuntimeError("Programm ist mit einem Fehler beendet worden")
            if time.monotonic() > deadline:
                raise RuntimeError("Welt bleibt leer (einfarbig)")
            page.wait_for_timeout(500)
        page.wait_for_timeout(wait_ms)
        if "Traceback" in " ".join(console.all_inner_texts()):
            raise RuntimeError("Programm ist mit einem Fehler beendet worden")
        return world.screenshot()
    finally:
        context.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("backend")
    ap.add_argument("--slug")
    ap.add_argument("--force", action="store_true", help="vorhandene Screenshots ersetzen")
    ap.add_argument("--wait", type=int, default=3000, help="Laufzeit des Programms vor dem Bild (ms)")
    args = ap.parse_args()
    key = os.environ.get("MINIWORLDS_API_KEY")
    if not key:
        print("MINIWORLDS_API_KEY fehlt.", file=sys.stderr)
        return 2
    from playwright.sync_api import Error, sync_playwright

    failed = 0
    with sync_playwright() as p:
        api = p.request.new_context(base_url=args.backend, extra_http_headers={"Authorization": f"Bearer {key}"})
        response = api.get("/api/teacher/gallery-entries")
        if not response.ok:
            print(f"Einträge nicht lesbar: HTTP {response.status}", file=sys.stderr)
            return 1
        browser = p.chromium.launch()
        for entry in pending(response.json()["entries"], args.force, args.slug):
            try:
                # Eigener Kontext ohne Schlüssel: Das Programm bekommt ihn nie zu sehen.
                png = capture(browser, entry["player_url"], args.wait)
                upload = api.post(f"/api/teacher/gallery-entries/{entry['id']}/screenshot",
                                  multipart={"file": {"name": "screenshot.png", "mimeType": "image/png", "buffer": png}})
                if not upload.ok:
                    raise RuntimeError(f"Upload: HTTP {upload.status} {upload.text()[:200]}")
                print(f"ok     {entry['slug']} ({len(png)} Bytes)")
            except (Error, RuntimeError) as exc:
                failed += 1
                print(f"FEHLER {entry['slug']}: {str(exc).splitlines()[0]}", file=sys.stderr)
        browser.close()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
