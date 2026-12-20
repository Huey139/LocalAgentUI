"""Find the input files a user names (V2.22.3.0).

The user refers to a file by its name ("coffee_sales_2024-11_2026-10.csv"). The system
turns that name into one concrete file, the way a person would:

1. look in the places the file could be, in order, stopping at the first that has it:
   the attachments of this chat, the project's own folder, every earlier upload, the
   resource registry, and the workspace folders the user authorised;
2. match the exact name first (an upload stored as "name (2).csv" is the same name: the
   suffix is the system's own rename), then the same name in another letter case;
3. check the content, not just the name: size, rows, columns and a SHA-256 hash; copies
   with the same hash are one file;
4. when several different files share the name, prefer the one attached in this chat;
   otherwise list them and let the user choose. A similar name is never used without
   the user's confirmation;
5. when nothing is found, say so: the user is asked to upload the file. The project does
   not start without its input data, so no Specialist ever invents data instead.

Paths and resource ids stay inside the system; the user and the models see file names.
"""
from __future__ import annotations

import csv
import difflib
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..database import connect

SKIP_DIRS = {".scripts", "node_modules", ".git", "__pycache__", ".agent_state", ".venv", "venv", ".Trash"}
MAX_SCAN_FILES = 20000
MAX_DEPTH = 6
SOURCE_ORDER = ("chat", "project", "uploads", "registry", "workspace")
SOURCE_LABELS = {
    "zh": {"chat": "本对话上传", "project": "本项目文件夹", "uploads": "之前上传", "registry": "资源登记表", "workspace": "workspace 文件夹"},
    "en": {"chat": "uploaded in this chat", "project": "this project's folder", "uploads": "uploaded earlier",
           "registry": "resource registry", "workspace": "workspace folder"},
}
_RENAME_RE = re.compile(r" \(\d+\)$")


def base_name(name: str) -> str:
    """'x (2).csv' -> 'x.csv': the system's own suffix for a second upload of the same name."""
    path = Path(str(name or ""))
    return _RENAME_RE.sub("", path.stem) + path.suffix


def file_profile(path: Path) -> dict[str, Any]:
    stat = path.stat()
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    profile: dict[str, Any] = {
        "size": stat.st_size, "sha256": digest.hexdigest(),
        "modified": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(timespec="seconds"),
    }
    if path.suffix.lower() in {".csv", ".tsv", ".txt"}:
        try:
            with path.open("r", encoding="utf-8-sig", newline="") as handle:
                reader = csv.reader(handle, delimiter="\t" if path.suffix.lower() == ".tsv" else ",")
                header = next(reader, [])
                rows = sum(1 for _ in reader)
            if path.suffix.lower() != ".txt" or len(header) > 1:
                profile["columns"] = [str(item) for item in header][:60]
                profile["rows"] = rows
        except (OSError, UnicodeDecodeError, csv.Error):
            pass
    elif path.suffix.lower() in {".xlsx", ".xlsm"}:
        try:
            from openpyxl import load_workbook
            book = load_workbook(path, read_only=True)
            profile["sheets"] = list(book.sheetnames)[:20]
            book.close()
        except Exception:
            pass
    return profile


def _workspace() -> Path:
    from ..agent_config_paths import get_agent_workspace
    return get_agent_workspace().resolve()


def authorised_roots() -> list[Path]:
    """The workspace plus the folder the user authorised in Settings (project permissions)."""
    roots = [_workspace()]
    try:
        from ..agent_config_paths import get_agent_state_dir
        settings = json.loads((get_agent_state_dir() / "project_permissions.json").read_text(encoding="utf-8"))
        if settings.get("read_enabled") and settings.get("project_root"):
            roots.append(Path(settings["project_root"]).expanduser().resolve())
    except Exception:
        pass
    extra = os.getenv("LOCAL_AGENT_INPUT_SEARCH_ROOTS", "")
    roots += [Path(item).expanduser().resolve() for item in extra.split(os.pathsep) if item.strip()]
    unique: list[Path] = []
    for root in roots:
        if root.is_dir() and not any(root == other or other in root.parents for other in unique):
            unique.append(root)
    return unique


def _chat_files(chat: dict[str, Any]) -> list[Path]:
    root = _workspace()
    found: list[Path] = []
    for message in chat.get("messages") or []:
        if message.get("role") != "user":
            continue
        for relative in message.get("context_files") or (message.get("metadata") or {}).get("context_files") or []:
            path = (root / str(relative)).resolve()
            if path.is_file() and path not in found:
                found.append(path)
    return found


def _walk(root: Path, budget: list[int]):
    """Files under root, skipping hidden and tool folders, within depth and count limits."""
    stack = [(root, 0)]
    while stack and budget[0] > 0:
        folder, depth = stack.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for entry in entries:
            if entry.name.startswith(".") or entry.name in SKIP_DIRS:
                continue
            if entry.is_dir(follow_symlinks=False):
                if depth < MAX_DEPTH:
                    stack.append((Path(entry.path), depth + 1))
            elif entry.is_file(follow_symlinks=False):
                budget[0] -= 1
                yield Path(entry.path)
                if budget[0] <= 0:
                    return


def _registry_paths(name: str) -> list[Path]:
    root = _workspace()
    try:
        with connect() as conn:
            rows = conn.execute("SELECT resource_name,source_location FROM sys_resources").fetchall()
    except Exception:
        return []
    paths = []
    for row in rows:
        if base_name(str(row["resource_name"] or "")).lower() != name.lower() and base_name(Path(str(row["source_location"] or "")).name).lower() != name.lower():
            continue
        location = Path(str(row["source_location"] or ""))
        path = (location if location.is_absolute() else root / location).resolve()
        if path.is_file():
            paths.append(path)
    return paths


def find_candidates(name: str, chat: dict[str, Any] | None = None, project_id: str | None = None) -> dict[str, list[dict[str, Any]]]:
    """Exact and near matches for one file name, each with its source and content profile."""
    wanted = base_name(Path(str(name)).name)
    root = _workspace()
    exact: list[tuple[str, Path]] = []
    near: list[tuple[str, Path, float]] = []

    def consider(source: str, path: Path) -> None:
        candidate = base_name(path.name)
        if candidate == wanted:
            exact.append((source, path))
        elif candidate.lower() == wanted.lower():
            exact.append((source, path))
        elif Path(candidate).suffix.lower() == Path(wanted).suffix.lower():
            ratio = difflib.SequenceMatcher(None, candidate.lower(), wanted.lower()).ratio()
            if ratio >= 0.85:
                near.append((source, path, ratio))

    for path in _chat_files(chat or {}):
        consider("chat", path)
    if project_id:
        artifacts = root / "workspaces" / project_id / "artifacts"
        if artifacts.is_dir():
            for path in artifacts.iterdir():
                if path.is_file():
                    consider("project", path)
    uploads = root / "chat_attachments"
    if uploads.is_dir():
        for path in uploads.iterdir():
            if path.is_file():
                consider("uploads", path)
    for path in _registry_paths(wanted):
        exact.append(("registry", path))
    budget = [MAX_SCAN_FILES]
    for search_root in authorised_roots():
        for path in _walk(search_root, budget):
            consider("workspace", path)

    def described(items: list[tuple]) -> list[dict[str, Any]]:
        seen: dict[str, dict[str, Any]] = {}
        visited: set[Path] = set()
        ordered = sorted(items, key=lambda item: (SOURCE_ORDER.index(item[0]), -item[1].stat().st_mtime))
        for item in ordered:
            source, path = item[0], item[1].resolve()
            if path in visited:
                continue  # the same file reached from two places (e.g. uploads and the workspace walk)
            visited.add(path)
            try:
                profile = file_profile(path)
            except OSError:
                continue
            if profile["sha256"] in seen:
                seen[profile["sha256"]]["copies"] += 1
                continue
            try:
                shown = path.relative_to(root).as_posix()
            except ValueError:
                shown = str(path)
            seen[profile["sha256"]] = {"source": source, "path": str(path), "location": shown, "file_name": path.name,
                                       "copies": 1, **profile}
        return list(seen.values())

    exact_items = described(exact)
    exact_hashes = {item["sha256"] for item in exact_items}
    near_items = [item for item in described(near) if item["sha256"] not in exact_hashes]
    return {"exact": exact_items, "near": near_items}


def resolve(name: str, chat: dict[str, Any] | None = None, project_id: str | None = None) -> dict[str, Any]:
    """One input: found (with the chosen file), choose (several different files), confirm
    (only a similar name), or missing."""
    found = find_candidates(name, chat, project_id)
    exact, near = found["exact"], found["near"]
    if len(exact) == 1:
        return {"name": name, "status": "found", "chosen": exact[0], "candidates": []}
    if len(exact) > 1:
        in_chat = [item for item in exact if item["source"] == "chat"]
        if len(in_chat) == 1:
            return {"name": name, "status": "found", "chosen": in_chat[0], "candidates": [], "others": len(exact) - 1}
        return {"name": name, "status": "choose", "chosen": None, "candidates": exact[:5]}
    if near:
        return {"name": name, "status": "confirm", "chosen": None, "candidates": near[:3]}
    return {"name": name, "status": "missing", "chosen": None, "candidates": []}


def unresolved(inputs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [item for item in inputs or [] if item.get("status") != "found"]


def numbered_choices(inputs: list[dict[str, Any]]) -> list[tuple[int, dict[str, Any], dict[str, Any]]]:
    """(number, input, candidate) for every candidate the user can pick, numbered from 1."""
    choices = []
    for item in inputs or []:
        if item.get("status") in {"choose", "confirm"}:
            for candidate in item.get("candidates") or []:
                choices.append((len(choices) + 1, item, candidate))
    return choices


def describe_file(item: dict[str, Any], zh: bool) -> str:
    labels = SOURCE_LABELS["zh" if zh else "en"]
    parts = [labels.get(item.get("source"), item.get("source") or "")]
    if item.get("modified"):
        parts.append(item["modified"][:10])
    size = int(item.get("size") or 0)
    parts.append(f"{size / 1024:.0f} KB" if size >= 1024 else f"{size} B")
    if item.get("rows") is not None:
        parts.append((f"{item['rows']} 行" if zh else f"{item['rows']} rows"))
    if item.get("columns"):
        columns = item["columns"]
        shown = ", ".join(columns[:8]) + (" …" if len(columns) > 8 else "")
        parts.append((f"{len(columns)} 列：{shown}" if zh else f"{len(columns)} columns: {shown}"))
    if item.get("file_name") and base_name(item["file_name"]) != item["file_name"]:
        parts.append((f"存为 {item['file_name']}" if zh else f"stored as {item['file_name']}"))
    return "，".join(parts) if zh else ", ".join(parts)
