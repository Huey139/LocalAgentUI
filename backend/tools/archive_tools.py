"""ZIP archives: list, unpack safely, and pack files for download (V2.22.10.0; the "Archives" tool group had
been "planned" since 2.20).

Unpacking treats every archive as untrusted:
- entry names that are absolute, carry a drive letter or "..", or would land outside the target folder are refused
  (zip slip);
- symbolic links, password-protected entries, macOS resource forks (__MACOSX/, ._*) and .DS_Store are skipped;
- limits on file count, total unpacked size, single-file size and compression ratio stop zip bombs, and sizes are
  counted while writing, not taken from the archive's own headers;
- names stored without the UTF-8 flag are decoded as UTF-8, then GBK (Windows Chinese), then the ZIP default;
- an archive inside the archive stays a file: it is listed, and unpacked only when asked (one level at a time).
"""
from __future__ import annotations

import hashlib
import re
import shutil
import stat
import uuid
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

MAX_FILES = 2000
MAX_TOTAL_BYTES = 500 * 1024 * 1024
MAX_FILE_BYTES = 200 * 1024 * 1024
MAX_RATIO = 200
_CHUNK = 1024 * 1024
_JUNK = re.compile(r"(^|/)(__MACOSX(/|$)|\.DS_Store$|\._[^/]*$|Thumbs\.db$|desktop\.ini$)", re.IGNORECASE)
ARCHIVE_SUFFIXES = {".zip"}


def entry_name(info: zipfile.ZipInfo) -> str:
    """The entry's real name. Without the UTF-8 flag Python decodes as cp437; macOS and Windows tools often
    wrote UTF-8 or GBK bytes anyway."""
    name = info.filename
    if info.flag_bits & 0x800:
        return name
    try:
        raw = name.encode("cp437")
    except UnicodeEncodeError:
        return name
    for encoding in ("utf-8", "gbk"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return name


def _safe_parts(name: str) -> list[str] | None:
    """Path parts inside the target folder, or None when the name could escape it."""
    normal = name.replace("\\", "/")
    if normal.startswith("/") or re.match(r"^[A-Za-z]:", normal):
        return None
    parts = [part for part in PurePosixPath(normal).parts if part not in {"", "."}]
    if not parts or any(part == ".." for part in parts):
        return None
    return parts


def _unique(name: str, used: set[str]) -> str:
    """name, or "name (2).ext", "name (3).ext"… when an earlier entry already has it (names differing only in case
    collide on macOS and Windows)."""
    path, candidate, number = PurePosixPath(name), name, 2
    while candidate.lower() in used:
        candidate = str(path.with_name(f"{path.stem} ({number}){path.suffix}"))
        number += 1
    used.add(candidate.lower())
    return candidate


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    return stat.S_ISLNK(info.external_attr >> 16)


def _human(size: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size} B"


def list_archive(path: Path) -> dict[str, Any]:
    """What is inside, without unpacking."""
    try:
        archive = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise ValueError(f"{Path(path).name} is not a valid ZIP file.") from exc
    files, skipped, total = [], [], 0
    with archive:
        for info in archive.infolist():
            name = entry_name(info)
            if info.is_dir():
                continue
            if _JUNK.search(name):
                continue
            reason = ("password-protected" if info.flag_bits & 0x1 else "symbolic link" if _is_symlink(info)
                      else "unsafe path" if _safe_parts(name) is None else "")
            if reason:
                skipped.append({"name": name, "reason": reason})
                continue
            files.append({"name": "/".join(_safe_parts(name) or [name]), "size": info.file_size})
            total += info.file_size
    return {"files": files, "skipped": skipped, "total_bytes": total}


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()[:10]


def safe_extract(path: Path, parent: Path, folder_name: str | None = None) -> dict[str, Any]:
    """Unpack into parent/<name>-<content hash>/ and return what was written and what was skipped.
    The same archive unpacked again reuses its folder."""
    path, parent = Path(path), Path(parent).resolve()
    stem = re.sub(r"[^\w\u3400-\u9fff\- .()]+", "_", folder_name or path.stem).strip(" ._")[:60] or "archive"
    target = parent / f"{stem}-{_digest(path)}"
    manifest_file = target / ".manifest"
    if manifest_file.is_file():
        import json
        return json.loads(manifest_file.read_text(encoding="utf-8"))
    try:
        archive = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise ValueError(f"{path.name} is not a valid ZIP file.") from exc
    staging = parent / f".unzip-{uuid.uuid4().hex}"
    staging.mkdir(parents=True)
    files, skipped, total, used = [], [], 0, set()
    try:
        with archive:
            entries = [info for info in archive.infolist() if not info.is_dir()]
            encrypted = [info for info in entries if info.flag_bits & 0x1]
            if entries and len(encrypted) == len(entries):
                raise ValueError(f"{path.name} is password-protected; ask the user for an unprotected copy.")
            for info in entries:
                name = entry_name(info)
                if _JUNK.search(name):
                    continue
                parts = _safe_parts(name)
                reason = ("password-protected" if info.flag_bits & 0x1 else "symbolic link" if _is_symlink(info)
                          else "unsafe path" if parts is None else "")
                if not reason and info.file_size > MAX_FILE_BYTES:
                    reason = f"larger than {_human(MAX_FILE_BYTES)}"
                if not reason and info.compress_size and info.file_size > _CHUNK \
                        and info.file_size / info.compress_size > MAX_RATIO:
                    reason = "compression ratio too high (possible zip bomb)"
                if reason:
                    skipped.append({"name": name, "reason": reason})
                    continue
                if len(files) >= MAX_FILES:
                    raise ValueError(f"{path.name} has more than {MAX_FILES} files; unpack a smaller archive.")
                relative = _unique("/".join(parts), used)
                destination = (staging / relative).resolve()
                if staging.resolve() not in destination.parents:
                    skipped.append({"name": name, "reason": "unsafe path"})
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                written = 0
                with archive.open(info) as source, open(destination, "wb") as output:
                    for block in iter(lambda: source.read(_CHUNK), b""):
                        written += len(block)
                        total += len(block)
                        if written > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
                            raise ValueError(f"{path.name} unpacks to more than {_human(MAX_TOTAL_BYTES)}; "
                                             "it was not unpacked.")
                        output.write(block)
                files.append({"name": relative, "size": written})
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        staging.rename(target)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    import json
    result = {"folder": str(target), "files": files, "skipped": skipped, "total_bytes": total}
    manifest_file.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return result


def manifest_lines(files: list[dict[str, Any]], prefix: str = "", limit: int = 200) -> list[str]:
    lines = [f"- {prefix}{item['name']} ({_human(int(item.get('size') or 0))})" for item in files[:limit]]
    if len(files) > limit:
        lines.append(f"- … and {len(files) - limit} more files")
    return lines


# ---------------------------------------------------------------- packing

def _collect(sources: list[Path], exclude: set[Path]) -> list[tuple[Path, str]]:
    items: list[tuple[Path, str]] = []
    used: set[str] = set()

    def add(file: Path, arcname: str) -> None:
        items.append((file, _unique(arcname, used)))

    for source in sources:
        if source.is_dir():
            for file in sorted(p for p in source.rglob("*") if p.is_file()):
                relative = file.relative_to(source)
                if file.resolve() in exclude or any(part.startswith(".") for part in relative.parts):
                    continue
                add(file, f"{source.name}/{relative.as_posix()}")
        elif source.is_file() and source.resolve() not in exclude:
            add(source, source.name)
    return items


def create_zip(sources: list[Path], target: Path, *, exclude: set[Path] | None = None) -> dict[str, Any]:
    items = _collect(sources, {p.resolve() for p in (exclude or set())} | {target.resolve()})
    if not items:
        raise ValueError("There are no files to pack.")
    if len(items) > MAX_FILES * 2:
        raise ValueError(f"More than {MAX_FILES * 2} files; pack a smaller selection.")
    total = sum(file.stat().st_size for file, _ in items)
    if total > MAX_TOTAL_BYTES:
        raise ValueError(f"The files add up to {_human(total)}, over the {_human(MAX_TOTAL_BYTES)} limit.")
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for file, name in items:
            archive.write(file, name)  # names are stored as UTF-8 with the flag set
    with zipfile.ZipFile(target) as archive:
        broken = archive.testzip()
    if broken:
        raise ValueError(f"The archive failed its check at {broken}.")
    return {"files": [name for _, name in items], "total_bytes": total, "zip_bytes": target.stat().st_size}


# ---------------------------------------------------------------- tools

def archive_extract(scope: Any, args: dict[str, Any]) -> dict[str, Any]:
    source = scope.resolve(str(args.get("path") or ""))
    if source.suffix.lower() not in ARCHIVE_SUFFIXES:
        raise ValueError("Only .zip archives can be unpacked.")
    result = safe_extract(source, scope.extract_dir())
    folder = Path(result["folder"])
    shown = scope.display(folder)
    response = {
        "folder": shown,
        "file_count": len(result["files"]),
        "total_size": _human(result["total_bytes"]),
        "files": [f"{shown}/{item['name']}" for item in result["files"][:300]],
        "note": ("Read any of these files with read_document(path). Archives inside stay packed; unpack one with "
                 "archive_extract if it is needed."),
    }
    if result["skipped"]:
        response["skipped"] = result["skipped"][:50]
    return response


def archive_create(scope: Any, args: dict[str, Any]) -> dict[str, Any]:
    from .file_export import safe_filename
    sink = scope.sink
    if sink is None:
        raise ValueError("This Agent has nowhere to write an archive in this scope.")
    output_dir = sink.directory()
    names = args.get("files")
    if isinstance(names, str):
        names = [part for part in re.split(r"[\n,]+", names) if part.strip()]
    if names:
        sources = [scope.resolve(str(name)) for name in names]
    else:
        sources = [p for p in sorted(output_dir.iterdir())
                   if not p.name.startswith(".") and p.suffix.lower() not in ARCHIVE_SUFFIXES
                   and p.name not in {"extracted"}]
        if not sources:
            raise ValueError("There are no files yet to pack; name the files to include.")
    filename = safe_filename(str(args.get("filename") or "files"), "zip")
    staging = output_dir / f".zip-{uuid.uuid4().hex}"
    staging.mkdir()
    try:
        summary = create_zip(sources, staging / filename, exclude={staging})
        final = output_dir / filename
        (staging / filename).replace(final)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    published = sink.publish(final)
    return {"archive": published, "file_count": len(summary["files"]), "files": summary["files"][:300],
            "total_size": _human(summary["total_bytes"]), "zip_size": _human(summary["zip_bytes"]),
            "message": sink.message([filename])}


def register_archive_tools(manager: Any, scope: Any) -> None:
    manager.register(
        "archive_extract",
        "Unpack a .zip file (an attachment, or one you were given) into a folder and list what is inside. Unsafe "
        "entries (paths leaving the folder, links, password-protected files, oversized or zip-bomb entries) are "
        "skipped and reported. Then read the files with read_document. Archives inside stay packed.",
        {"type": "object", "properties": {"path": {"type": "string", "description": "The .zip, e.g. chat_attachments/data.zip"}},
         "required": ["path"]},
        lambda args: archive_extract(scope, args),
    )
    manager.register(
        "archive_create",
        "Pack files into one .zip for the user to download. files: the paths to include (files or folders, as they "
        "were shown to you); leave it out to pack every file made so far in this Chat or Project Task. The zip is "
        "checked after writing.",
        {"type": "object", "properties": {
            "filename": {"type": "string", "description": "Short name, e.g. SunArmor_files"},
            "files": {"type": "array", "items": {"type": "string"}}}, "required": ["filename"]},
        lambda args: archive_create(scope, args),
    )
