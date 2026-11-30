#!/usr/bin/env python3
"""Teilt asbl/miniworlds_examples in einzelne Repositories pro Beispiel auf.

Jedes Beispiel (Verzeichnis mit mindestens einer .py-Datei auf oberster Ebene,
 eine oder zwei Ebenen tief) wird per `git subtree split` in ein eigenes
 Repository `asbl/miniworlds-ex-<kategorie>-<name>` pushed. Anschließend wird
 das Meta-Repository `asbl/miniworlds_gallery` mit diesen Repos als Submodule
 unter `examples/<kategorie>/<name>` befüllt und erhält eine `gallery.json`
 (Katalog), die das Backend für den Galerie-Import liest.

Aufruf (gh-CLI angemeldet als asbl):
    python scripts/split_examples.py                # alles
    python scripts/split_examples.py --dry-run      # nur anzeigen
    python scripts/split_examples.py --only flappy  # nur passende Beispiele
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SOURCE_DEFAULT = "https://github.com/asbl/miniworlds_examples.git"
OWNER_DEFAULT = "asbl"
PREFIX_DEFAULT = "miniworlds-ex-"
META_REPO_DEFAULT = "asbl/miniworlds_gallery"

LICENSE_PATTERNS = [
    ("CC0", ("cc0", "creative commons zero")),
    ("CC BY-SA", ("cc by-sa", "attribution-sharealike")),
    ("CC BY-NC", ("cc by-nc", "attribution-noncommercial")),
    ("CC BY", ("cc by", "attribution 4.0")),
    ("Apache-2.0", ("apache license",)),
    ("MIT", ("mit license", "permission is hereby granted, free of charge")),
    ("GPL", ("gnu general public license",)),
]

LICENSE_FILENAMES = ("license", "licence", "copying")  # asset_licenses beschreibt Medien-Ausnahmen, nicht die Code-Lizenz


def _license_text(directory: Path, recursive: bool) -> str:
    text = ""
    paths = directory.rglob("*") if recursive else directory.iterdir()
    for p in paths:
        if p.is_file() and p.name.lower().startswith(LICENSE_FILENAMES) and p.stat().st_size < 200_000:
            text += p.read_text(errors="replace") + "\n"
    return text


def detect_license(src: Path, rel_path: str) -> str:
    """Lizenz aus den Lizenzdateien des Beispiels lesen, sonst aus denen des Quell-Repos.

    Erst zählt die Lizenz im Beispiel selbst (z. B. Medien-Ausnahmen wie CC BY-NC),
    danach die Datei an der Repo-Wurzel (der Code steht meist unter MIT).
    """
    for directory, recursive in ((src / rel_path, True), (src, False)):
        low = _license_text(directory, recursive).lower()
        for label, needles in LICENSE_PATTERNS:
            if any(n in low for n in needles):
                return label
    return ""


def run(args, cwd=None, check=True, capture=True):
    proc = subprocess.run(args, cwd=cwd, capture_output=capture, text=True)
    if check and proc.returncode != 0:
        raise SystemExit(f"Fehler bei {' '.join(args[:4])}…\n{proc.stderr or proc.stdout}")
    return proc.stdout.strip() if capture else ""


def repo_name(prefix: str, category: str, base: str) -> str:
    raw = f"{prefix}{base}" if category == base else f"{prefix}{category}-{base}"
    return re.sub(r"[^a-z0-9-]+", "-", raw.lower()).strip("-")[:80]


def find_examples(src: Path) -> list[tuple[str, str, str]]:
    """Liefert (category, basename, repo-relativer Pfad) für jedes Beispiel."""
    examples = []
    for top in sorted(p for p in src.iterdir() if p.is_dir() and p.name != ".git"):
        if any(p.suffix == ".py" for p in top.glob("*.py")):
            examples.append((top.name, top.name, top.name))
            continue
        for sub in sorted(p for p in top.iterdir() if p.is_dir() and not p.name.startswith(".")):
            if any(p.suffix == ".py" for p in sub.glob("*.py")):
                examples.append((top.name, sub.name, f"{top.name}/{sub.name}"))
    return examples


def gh_repo_exists(owner: str, name: str) -> bool:
    return subprocess.run(["gh", "repo", "view", f"{owner}/{name}"], capture_output=True).returncode == 0


def gh_repo_create(owner: str, name: str, description: str):
    run(["gh", "repo", "create", f"{owner}/{name}", "--public", "--description", description])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default=SOURCE_DEFAULT)
    ap.add_argument("--owner", default=OWNER_DEFAULT)
    ap.add_argument("--prefix", default=PREFIX_DEFAULT)
    ap.add_argument("--meta-repo", default=META_REPO_DEFAULT)
    ap.add_argument("--only", default="", help="Substring-Filter auf Beispielname")
    ap.add_argument("--exclude", action="append", default=["test", "tools"], help="Substring-Filter (Ausschluss), mehrfach möglich")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--keep-workdir", action="store_true")
    args = ap.parse_args()

    workdir = Path(tempfile.mkdtemp(prefix="miniworlds-split-"))
    src = workdir / "src"
    print(f"Clone {args.source} …")
    run(["git", "clone", "--quiet", args.source, str(src)])

    examples = find_examples(src)
    if args.only:
        examples = [e for e in examples if args.only in e[1].lower() or args.only in e[2].lower()]
    for excl in args.exclude:
        examples = [e for e in examples if excl.lower() not in e[1].lower() and excl.lower() not in e[2].lower()]
    if not examples:
        raise SystemExit("Keine Beispiele gefunden.")
    print(f"{len(examples)} Beispiele gefunden.")

    manifest = []
    for category, base, rel_path in examples:
        name = repo_name(args.prefix, category, base)
        title = base.replace("_", " ").replace("-", " ").strip()
        license_label = detect_license(src, rel_path) or "siehe GitHub-Repo"
        branch = f"split-{name}"
        print(f"  split {rel_path} -> {args.owner}/{name}")
        run(["git", "subtree", "split", "--prefix", rel_path, "-b", branch], cwd=src)
        sha = run(["git", "rev-parse", branch], cwd=src)
        repo_url = f"https://github.com/{args.owner}/{name}.git"
        ssh_url = f"git@github.com:{args.owner}/{name}.git"
        manifest.append({
            "name": name,
            "title": title,
            "category": category,
            "path": f"examples/{category}/{base}",
            "repo_url": repo_url,
            "commit": sha,
            "license": license_label,
            "description": f"Beispiel „{title}“ (Kategorie {category}) aus miniworlds_examples",
        })
        if args.dry_run:
            continue
        if not gh_repo_exists(args.owner, name):
            gh_repo_create(args.owner, name, f"miniworlds Beispiel: {title} ({category}) — gespiegelt aus asbl/miniworlds_examples")
        run(["git", "push", "--force", ssh_url, f"{branch}:main"], cwd=src)

    if not args.dry_run:
        print(f"Meta-Repository {args.meta_repo} befüllen …")
        meta = workdir / "meta"
        owner, meta_name = args.meta_repo.split("/")
        if not gh_repo_exists(owner, meta_name):
            gh_repo_create(owner, meta_name, "Katalog der miniworlds-Beispiele (Submodule) für die Galerie gallery.miniworlds.opencoding.de")
        run(["git", "clone", f"git@github.com:{args.meta_repo}.git", str(meta)], check=False)
        if not meta.exists() or not (meta / ".git").exists():
            meta.mkdir(parents=True, exist_ok=True)
            run(["git", "init", "-q"], cwd=meta)
            run(["git", "remote", "add", "origin", f"git@github.com:{args.meta_repo}.git"], cwd=meta)
        run(["git", "checkout", "-q", "-B", "main"], cwd=meta, check=False)
        if not (meta / "README.md").exists():
            (meta / "README.md").write_text(
                "# miniworlds Galerie\n\nJedes Beispiel aus [asbl/miniworlds_examples](https://github.com/asbl/miniworlds_examples) "
                "als eigenes Repository (Submodul) unter `examples/<kategorie>/<name>`.\n"
                "Die `gallery.json` ist der Katalog für den Import in die Galerie auf gallery.miniworlds.opencoding.de.\n")
            run(["git", "add", "README.md"], cwd=meta)
            run(["git", "commit", "-q", "-m", "Init"], cwd=meta, check=False)
        run(["git", "rm", "-q", "-r", "--ignore-unmatch", "examples", ".gitmodules", "gallery.json"], cwd=meta, check=False)
        for item in manifest:
            dest = meta / item["path"]
            dest.parent.mkdir(parents=True, exist_ok=True)
            run(["git", "-c", "protocol.version=2", "submodule", "add", "--force",
                 f"https://github.com/{args.owner}/{item['name']}.git", item["path"]], cwd=meta)
            run(["git", "-C", item["path"], "checkout", "-q", item["commit"]], cwd=meta)
        doc = {
            "generated_by": "scripts/split_examples.py",
            "source": "https://github.com/asbl/miniworlds_examples",
            "examples": [{k: item[k] for k in ("name", "title", "category", "path", "repo_url", "commit", "license", "description")} for item in manifest],
        }
        (meta / "gallery.json").write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
        run(["git", "add", "-A"], cwd=meta)
        run(["git", "commit", "-q", "-m", f"Katalog aktualisiert: {len(manifest)} Beispiele"], cwd=meta, check=False)
        run(["git", "push", "-q", "origin", "HEAD:main"], cwd=meta)
        print(f"Fertig: {len(manifest)} Einzel-Repos + Meta-Repo {args.meta_repo} (gallery.json).")
    else:
        print("Dry-Run — Manifest (Auszug):")
        print(json.dumps(manifest[:3], indent=2, ensure_ascii=False))

    if not args.keep_workdir:
        shutil.rmtree(workdir, ignore_errors=True)


if __name__ == "__main__":
    main()
