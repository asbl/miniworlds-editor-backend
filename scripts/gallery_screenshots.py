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

BOOT_TIMEOUT_MS = 180_000  # Pyodide und miniworlds werden beim ersten Mal geladen

WAIT_FOR_PIXELS = """async canvas => {
    const sample = document.createElement('canvas');
    sample.width = sample.height = 32;
    const context = sample.getContext('2d', { willReadFrequently: true });
    const deadline = performance.now() + 3000;
    do {
        context.clearRect(0, 0, 32, 32);
        context.drawImage(canvas, 0, 0, 32, 32);
        const pixels = context.getImageData(0, 0, 32, 32).data;
        if (pixels.some((value, index) => index % 4 !== 3 && value > 0)) return;
        await new Promise(resolve => setTimeout(resolve, 100));
    } while (performance.now() < deadline);
}"""


def pending(entries: list[dict], force: bool, slug: str | None) -> list[dict]:
    return [e for e in entries
            if e["player_url"] and not e["has_cover"] and not e.get("has_repo_cover") and (force or not e["screenshot_at"])
            and (not slug or e["slug"] == slug)]


def capture(browser, url: str, wait_ms: int) -> bytes:
    context = browser.new_context(viewport={"width": 1280, "height": 900})
    try:
        page = context.new_page()
        page.goto(url)
        frame = page.frame_locator("#editor-preview")
        player = frame.locator(".gallery-play")
        player.wait_for(timeout=BOOT_TIMEOUT_MS)
        frame.locator(
            '.gallery-play[data-presented="true"], .gallery-play[data-phase="ready"] .line.stdout, .gallery-play[data-failed="true"]'
        ).first.wait_for(state="attached", timeout=BOOT_TIMEOUT_MS)
        world = player.get_attribute("data-presented") == "true"
        target = player.locator(".world-canvas" if world else ".console-lines")
        if world and player.get_attribute("data-failed") == "false":
            target.evaluate(WAIT_FOR_PIXELS)
        if player.get_attribute("data-failed") == "false":
            page.wait_for_timeout(wait_ms)
        if player.get_attribute("data-failed") == "true":
            raise RuntimeError(player.locator(".line.stderr").last.text_content() or "Programmfehler")
        return target.screenshot()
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
