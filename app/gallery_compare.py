import ast
import base64
import json
import re
from typing import Annotated

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from .models import GalleryEntry, Snapshot

PAIR_ID = r"^[a-z0-9][a-z0-9-]{1,60}$"
Identifier = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")]


class CatalogModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_min_length=1)


class Anchor(CatalogModel):
    file: str = Field(max_length=200, pattern=r"^[^/\\][^\\]*\.py$")
    symbol: Identifier
    scope: Identifier | None = Field(None, alias="class")
    decorator: str | None = Field(None, pattern=r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")

    @field_validator("scope", "decorator")
    @classmethod
    def non_null_selector(cls, value):
        if value is None:
            raise ValueError
        return value

    @field_validator("file")
    @classmethod
    def relative_file(cls, value):
        if any(part in ("", ".", "..", ".git") for part in value.split("/")) or "\0" in value:
            raise ValueError
        return value


class Question(CatalogModel):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,80}$")
    prompt: str = Field(max_length=240)
    task: str = Field(max_length=400)
    explanation: str = Field(max_length=1200)
    sides: dict[str, Anchor]


class Pair(CatalogModel):
    id: str = Field(pattern=PAIR_ID)
    title: str = Field(max_length=120)
    entries: list[str] = Field(min_length=2, max_length=2)
    questions: list[Question] = Field(min_length=1, max_length=20)


def bind_pairs(raw, examples, slugify):
    names = {item["name"]: item for item in examples}
    if (not isinstance(raw, list) or not 1 <= len(raw) <= 50 or len(names) != len(examples)
            or len(json.dumps(raw, ensure_ascii=False).encode()) > 65536):
        raise ValueError
    seen = set()
    for data in raw:
        pair = Pair.model_validate(data)
        members = [names[name] for name in pair.entries]
        if pair.id in seen or {item["category"] for item in members} != {"objects_first", "classes_first"}:
            raise ValueError
        seen.add(pair.id)
        if len({question.id for question in pair.questions}) != len(pair.questions):
            raise ValueError
        for question in pair.questions:
            if set(question.sides) != set(pair.entries) or not all(
                text.strip() for text in (question.prompt, question.task, question.explanation)
            ):
                raise ValueError
        pins = {item["name"]: {"slug": slugify(item["name"]), **{
            key: item[key] for key in ("category", "commit", "repo_url", "repo_path")
        }} for item in members}
        if len({pin["slug"] for pin in pins.values() if pin["slug"]}) != 2:
            raise ValueError
        for item in members:
            item.setdefault("compare", {})[pair.id] = {**data, "pins": pins}


def _decorator_name(node):
    # Both @dec and @dec(...) address the same dotted name; arguments are irrelevant
    # for identifying an anchor (and may contain arbitrary expressions).
    if isinstance(node, ast.Call):
        node = node.func
    return ast.unparse(node)


def _target_names(node):
    if isinstance(node, ast.Name):
        return [node.id]
    if isinstance(node, (ast.Tuple, ast.List)):
        return [name for element in node.elts for name in _target_names(element)]
    if isinstance(node, ast.Starred):
        return _target_names(node.value)
    return []


def _matches(tree, anchor):
    stack = [(None, tree)]
    decorator = anchor.get("decorator")
    while stack:
        scope, parent = stack.pop()
        for node in ast.iter_child_nodes(parent):
            if isinstance(node, ast.ClassDef):
                stack.append((node.name, node))
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if scope == anchor.get("class") and node.name == anchor["symbol"] and (
                    not decorator or any(_decorator_name(expr) == decorator for expr in node.decorator_list)
                ):
                    yield node
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                if scope == anchor.get("class") and not decorator and any(
                    anchor["symbol"] in _target_names(target) for target in targets
                ):
                    yield node
            elif not isinstance(node, ast.Lambda):
                stack.append((scope, node))


def excerpt(source, tree, anchor):
    node, = _matches(tree, anchor)
    start = node.lineno
    decorators = getattr(node, "decorator_list", [])
    if decorators:
        start = decorators[0].lineno
    span = ast.copy_location(ast.Constant(value=None), node)
    span.lineno = start
    span.col_offset = 0  # Original indentation, also for methods and decorated functions.
    return {"file": anchor["file"], "line": start, "code": ast.get_source_segment(source, span)}


def public_comparison(db: Session, pair_id: str):
    unavailable = HTTPException(404, "Vergleich nicht verfügbar")
    if not re.fullmatch(PAIR_ID, pair_id):
        raise unavailable
    rows = db.query(GalleryEntry, Snapshot.payload).join(Snapshot, GalleryEntry.snapshot_id == Snapshot.id).filter(
        GalleryEntry.status == "published", GalleryEntry.mode == "import", GalleryEntry.source_type == "github",
        Snapshot.active.is_(True), Snapshot.project_id == GalleryEntry.import_project_id, Snapshot.slug == GalleryEntry.slug,
        GalleryEntry.catalog_data["compare"][pair_id]["id"].as_string() == pair_id,
    ).limit(3).all()
    if len(rows) != 2:
        raise unavailable
    pair = rows[0][0].catalog_data["compare"][pair_id]
    entries = []
    files = {}
    parsed = {}
    try:
        by_slug = {entry.slug: (entry, payload) for entry, payload in rows}
        for name, pin in pair["pins"].items():
            entry, payload = by_slug[pin["slug"]]
            if (entry.catalog_data["compare"][pair_id] != pair or entry.commit_sha != pin["commit"]
                    or entry.repo_url != pin["repo_url"] or (entry.repo_path or "") != pin["repo_path"]
                    or entry.category != pin["category"]):
                raise unavailable
            files[name] = json.loads(payload)["save"]["files"]
            entries.append({"name": name, "slug": entry.slug, "category": entry.category, "commit": entry.commit_sha})
        questions = []
        for question in pair["questions"]:
            sides = {}
            for name, anchor in question["sides"].items():
                key = name, anchor["file"]
                if key not in parsed:
                    encoded = files[name][anchor["file"]]
                    if len(encoded) > 350_000:
                        raise unavailable
                    source = base64.b64decode(encoded, validate=True).decode("utf-8")
                    parsed[key] = source, ast.parse(source)
                sides[name] = excerpt(*parsed[key], anchor)
            questions.append({**question, "sides": sides})
    except (KeyError, AttributeError, TypeError, ValueError, SyntaxError, RecursionError, OverflowError):
        raise unavailable from None
    return {"id": pair_id, "title": pair["title"], "entries": entries, "questions": questions}
