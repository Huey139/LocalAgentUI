from __future__ import annotations

import shutil
import os
import csv
import tempfile
from datetime import datetime, timezone
import re
from pathlib import Path
from typing import Any


class WorkspaceFileManager:
    """Safe file operations confined to the configured AgentWorkspace root."""
    def __init__(self, root: Path, state_dir: Path, blocked_names: set[str] | None = None,
                 root_aliases: tuple[str, ...] = ()) -> None:
        self.root = root.resolve()
        self.state_dir = state_dir.resolve()
        self.blocked_names = blocked_names or {".git", ".venv", "venv", "node_modules", "__pycache__"}
        # Prefixes that name the root itself (e.g. "artifacts" or
        # "workspaces/<pid>/artifacts" when the root IS that folder). Models
        # copy these from other tool outputs; strip them instead of failing.
        self.root_aliases = tuple(sorted({a.strip("/") for a in root_aliases if a and a.strip("/")}, key=len, reverse=True))
        self._project_scoped = any(re.fullmatch(r"workspaces/[^/]+/artifacts", alias) for alias in self.root_aliases)

    def _strip_root_alias(self, relative: str) -> str:
        text = relative.strip().replace("\\", "/")
        while text.startswith("./"):
            text = text[2:]
        if self._project_scoped:
            # The root IS one project's artifacts folder, so no other project's
            # folder is reachable anyway. Models copy shortened or mistyped
            # project ids from earlier messages ("…e93102e5"); map any
            # "workspaces/<id>/artifacts" prefix to the root instead of failing.
            match = re.match(r"^workspaces/[^/]+/artifacts(?:/|$)", text)
            if match:
                rest = text[match.end():]
                return rest or "."
        for alias in self.root_aliases:
            if text == alias or text == alias + "/":
                return "."
            if text.startswith(alias + "/"):
                return text[len(alias) + 1:] or "."
        return text

    def resolve(self, relative: str, *, allow_root: bool = False) -> Path:
        if not isinstance(relative, str) or not relative.strip():
            raise ValueError("A workspace-relative path is required.")
        relative = self._strip_root_alias(relative)
        raw = Path(relative)
        if raw.is_absolute():
            raise ValueError("Absolute paths are not allowed.")
        # Inspect the lexical path before resolving it so symlinks cannot hide traversal.
        lexical = self.root / raw
        cursor = self.root
        for part in raw.parts:
            if part in {"", "."}:
                continue
            if part == "..":
                raise ValueError("Parent-directory traversal is not allowed.")
            cursor = cursor / part
            if cursor.is_symlink():
                raise PermissionError("Symbolic links are not accessible through Agent file tools.")
        target = lexical.resolve()
        if target != self.root and self.root not in target.parents:
            raise ValueError("Path is outside the authorised workspace.")
        if target == self.root and not allow_root:
            raise ValueError("This path is the workspace root (artifacts/ itself), which already exists. Do not create it; read and write files by name, e.g. 'report.csv'.")
        if target == self.state_dir or self.state_dir in target.parents:
            raise PermissionError("Agent internal state is not accessible.")
        parts = target.relative_to(self.root).parts if target != self.root else ()
        if any(part.startswith(".") or part in self.blocked_names for part in parts):
            raise PermissionError("Hidden, secret and dependency paths are blocked.")
        return target

    def list(self, directory: str = ".") -> dict[str, Any]:
        directory = self._strip_root_alias(directory or ".") if directory else "."
        folder = self.root if directory in {"", "."} else self.resolve(directory, allow_root=True)
        if not folder.is_dir():
            raise ValueError("Directory does not exist.")
        items = []
        for child in sorted(folder.iterdir(), key=lambda p: (p.is_file(), p.name.casefold())):
            if child.name.startswith(".") or child.name in self.blocked_names:
                continue
            if child.is_symlink():
                continue
            items.append({"name": child.name, "path": child.relative_to(self.root).as_posix(), "kind": "directory" if child.is_dir() else "file", "size": child.stat().st_size if child.is_file() else None})
            if len(items) >= 300:
                break
        return {"directory": directory or ".", "items": items}

    def find_latest_csv(self, directory: str = "workspaces") -> dict[str, Any]:
        """Find the newest CSV under a workspace subtree without model-led directory probing."""
        base = self.resolve(directory, allow_root=True)
        if not base.exists() or not base.is_dir():
            return {"search_root": directory, "found": False, "candidate_count": 0, "reason": "workspace_directory_not_found"}
        candidates: list[Path] = []
        for current, dirnames, filenames in os.walk(base, followlinks=False):
            current_path = Path(current)
            safe_dirs = []
            for name in dirnames:
                child = current_path / name
                if name.startswith(".") or name in self.blocked_names or child.is_symlink():
                    continue
                safe_dirs.append(name)
            dirnames[:] = safe_dirs
            for name in filenames:
                if name.startswith(".") or Path(name).suffix.lower() != ".csv":
                    continue
                candidate = current_path / name
                if candidate.is_symlink():
                    continue
                try:
                    self.resolve(candidate.relative_to(self.root).as_posix())
                except (ValueError, PermissionError):
                    continue
                candidates.append(candidate)
        candidates.sort(key=lambda item: (item.stat().st_mtime_ns, item.name.casefold()), reverse=True)
        if not candidates:
            return {"search_root": directory, "found": False, "candidate_count": 0, "reason": "no_csv_files_found"}
        latest = candidates[0]
        stat = latest.stat()
        return {
            "search_root": directory, "found": True, "candidate_count": len(candidates),
            "path": latest.relative_to(self.root).as_posix(), "name": latest.name,
            "size_bytes": stat.st_size,
            "modified_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
            "selection_rule": "latest filesystem modification time within the authorised workspace subtree",
            "other_recent_candidates": [
                {"path": item.relative_to(self.root).as_posix(), "modified_at": datetime.fromtimestamp(item.stat().st_mtime, tz=timezone.utc).isoformat(), "size_bytes": item.stat().st_size}
                for item in candidates[1:6]
            ],
        }

    def inspect_csv(self, path: str, sample_rows: int = 8) -> dict[str, Any]:
        """Return bounded CSV schema and sample evidence; never load the full file into the prompt."""
        target = self.resolve(path)
        if not target.is_file() or target.suffix.lower() != ".csv":
            raise ValueError("The requested path must be an existing CSV file inside the authorised workspace.")
        if target.stat().st_size > 250_000_000:
            raise ValueError("CSV exceeds the 250 MB inspection limit.")
        content = None
        encoding_used = None
        for encoding in ("utf-8-sig", "utf-8", "cp1252"):
            try:
                with target.open("r", encoding=encoding, newline="") as handle:
                    sample = handle.read(65536)
                encoding_used = encoding
                content = sample
                break
            except UnicodeDecodeError:
                continue
        if content is None:
            raise ValueError("CSV encoding is not supported (tried UTF-8 and Windows-1252).")
        try:
            dialect = csv.Sniffer().sniff(content[:8192], delimiters=",\t;|")
        except csv.Error:
            dialect = csv.excel
        with target.open("r", encoding=encoding_used, newline="") as handle:
            reader = csv.reader(handle, dialect)
            headers = next(reader, [])
            rows = []
            for row in reader:
                rows.append(row[:len(headers)])
                if len(rows) >= max(1, min(int(sample_rows), 20)):
                    break
        stat = target.stat()
        return {
            "path": path, "size_bytes": stat.st_size,
            "modified_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
            "encoding": encoding_used, "delimiter": dialect.delimiter,
            "column_count": len(headers), "columns": headers,
            "sample_rows": rows, "sample_row_count": len(rows),
            "row_count": None,
            "note": "Only a bounded sample was read; total row count and full data quality require a data-processing pass.",
        }

    def read(self, path: str) -> dict[str, Any]:
        target = self.resolve(path)
        if not target.is_file():
            raise ValueError("File does not exist.")
        if target.stat().st_size > 2_000_000:
            raise ValueError("File exceeds the 2 MB read limit.")
        try:
            content = target.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("This file is not UTF-8 text." + (" Read PDFs with pdf_read_text and pdf_extract_tables." if target.suffix.lower() == ".pdf" else "")) from exc
        return {"path": path, "content": content}

    def write(self, path: str, content: str, *, overwrite: bool = False) -> dict[str, Any]:
        target = self.resolve(path)
        if target.suffix.lower() not in {".txt", ".md", ".py", ".json", ".csv", ".yaml", ".yml", ".toml", ".js", ".jsx", ".ts", ".tsx", ".css", ".html", ".sql"}:
            raise ValueError("Only supported text and source files can be written.")
        if len(content.encode("utf-8")) > 2_000_000:
            raise ValueError("File content exceeds the 2 MB write limit.")
        if target.exists() and not overwrite:
            raise FileExistsError("File already exists. Set overwrite=true only when replacement is intended.")
        if not target.parent.is_dir():
            raise ValueError("Parent directory does not exist.")
        backup = None
        if target.exists():
            backup_dir = self.state_dir / "file_backups"
            backup_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            backup = backup_dir / f"{target.name}.{stamp}.bak"
            shutil.copy2(target, backup)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=target.parent, prefix=".agent-write-", suffix=".tmp", delete=False) as handle:
                handle.write(content)
                temporary = Path(handle.name)
            os.replace(temporary, target)
        except OSError:
            if temporary:
                temporary.unlink(missing_ok=True)
            raise
        return {"path": path, "created": backup is None, "backup_created": backup is not None}

    def create_directory(self, path: str) -> dict[str, Any]:
        target = self.resolve(path)
        target.mkdir(parents=False, exist_ok=False)
        return {"path": path, "created": True}

    def move(self, source: str, destination: str) -> dict[str, Any]:
        src = self.resolve(source)
        dst = self.resolve(destination, allow_root=True)
        if not src.exists() or not dst.is_dir():
            raise ValueError("Source must exist and destination must be an existing directory.")
        if src.is_dir() and (dst == src or src in dst.parents):
            raise ValueError("A directory cannot be moved into itself or a descendant.")
        target = dst / src.name
        if target.exists():
            raise FileExistsError("Destination already contains an item with this name.")
        shutil.move(str(src), str(target))
        return {"source": source, "destination": target.relative_to(self.root).as_posix()}

    def rename(self, path: str, new_name: str) -> dict[str, Any]:
        src = self.resolve(path)
        name = Path(new_name).name
        if not src.exists() or not name or name.startswith(".") or name in {".", ".."}:
            raise ValueError("Invalid source or new name.")
        target = src.with_name(name)
        if target.exists():
            raise FileExistsError("An item with the new name already exists.")
        src.rename(target)
        return {"old_path": path, "new_path": target.relative_to(self.root).as_posix()}

    def copy(self, source: str, destination: str) -> dict[str, Any]:
        src = self.resolve(source)
        dst = self.resolve(destination, allow_root=True)
        if not src.exists() or not dst.is_dir():
            raise ValueError("Source must exist and destination must be an existing directory.")
        target = dst / src.name
        if target.exists():
            raise FileExistsError("Destination already contains an item with this name.")
        if src.is_dir():
            shutil.copytree(src, target, symlinks=True, ignore=shutil.ignore_patterns(".*", *self.blocked_names))
        else:
            shutil.copy2(src, target)
        return {"source": source, "destination": target.relative_to(self.root).as_posix(), "copied": True}

    def delete(self, path: str) -> dict[str, Any]:
        target = self.resolve(path)
        if not target.exists():
            raise ValueError("Item does not exist.")
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
        return {"path": path, "deleted": True}


def register_file_tools(manager: Any, file_manager: WorkspaceFileManager, *, allow_write: bool, allow_read: bool = True, allow_delete: bool = True) -> None:
    if allow_read:
        manager.register("workspace_list", "List files and directories within the user-authorised workspace. Hidden, secret and internal state paths are excluded.", {"type":"object","properties":{"directory":{"type":"string"}},"required":["directory"],"additionalProperties":False}, lambda a: file_manager.list(a["directory"]))
        manager.register("workspace_read", "Read a UTF-8 text or source file within the user-authorised workspace.", {"type":"object","properties":{"path":{"type":"string"}},"required":["path"],"additionalProperties":False}, lambda a: file_manager.read(a["path"]))
        manager.register("workspace_find_latest_csv", "Find the most recently modified CSV under the authorised workspaces/ directory. Use it ONLY when the user asks for the latest CSV without naming a file; when the user names a file, look for that name instead (workspace_list / workspace_inspect_csv). Do not search the SQLite database for CSV data.", {"type":"object","properties":{"directory":{"type":"string","default":"workspaces","description":"Workspace subtree to search; defaults to workspaces."}},"required":[],"additionalProperties":False}, lambda a: file_manager.find_latest_csv(a.get("directory") or "workspaces"))
        manager.register("workspace_inspect_csv", "Inspect a CSV inside the authorised workspace and return its headers plus a bounded sample. Use after workspace_find_latest_csv; this is file evidence, not SQLite data.", {"type":"object","properties":{"path":{"type":"string"},"sample_rows":{"type":"integer","minimum":1,"maximum":20}},"required":["path"],"additionalProperties":False}, lambda a: file_manager.inspect_csv(a["path"], a.get("sample_rows", 8)))
        from .pdf_tools import register_pdf_tools
        register_pdf_tools(manager, file_manager)
    if allow_write:
        manager.register("workspace_write", "Create or overwrite a supported text/source file inside the authorised workspace. Existing files are backed up before replacement.", {"type":"object","properties":{"path":{"type":"string"},"content":{"type":"string"},"overwrite":{"type":"boolean"}},"required":["path","content"],"additionalProperties":False}, lambda a: file_manager.write(a["path"], a["content"], overwrite=bool(a.get("overwrite", False))))
        manager.register("workspace_create_directory", "Create one directory inside the authorised workspace. Parent directory must already exist.", {"type":"object","properties":{"path":{"type":"string"}},"required":["path"],"additionalProperties":False}, lambda a: file_manager.create_directory(a["path"]))
        manager.register("workspace_move", "Move a file or directory into an existing authorised workspace directory.", {"type":"object","properties":{"source":{"type":"string"},"destination":{"type":"string"}},"required":["source","destination"],"additionalProperties":False}, lambda a: file_manager.move(a["source"], a["destination"]))
        manager.register("workspace_rename", "Rename a file or directory inside the authorised workspace.", {"type":"object","properties":{"path":{"type":"string"},"new_name":{"type":"string"}},"required":["path","new_name"],"additionalProperties":False}, lambda a: file_manager.rename(a["path"], a["new_name"]))
        manager.register("workspace_copy", "Copy a file or directory into an existing authorised workspace directory.", {"type":"object","properties":{"source":{"type":"string"},"destination":{"type":"string"}},"required":["source","destination"],"additionalProperties":False}, lambda a: file_manager.copy(a["source"], a["destination"]))
    if allow_write and allow_delete:
        manager.register("workspace_delete", "Delete a file or directory inside the authorised workspace. Only use when the user explicitly requests deletion.", {"type":"object","properties":{"path":{"type":"string"}},"required":["path"],"additionalProperties":False}, lambda a: file_manager.delete(a["path"]))
