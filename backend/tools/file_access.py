"""Where an Agent may read files, and where its unpacked archives and new files go (V2.22.10.0).

One FileScope per Agent turn, the same shape in every scope:

    Main Agent in a Chat          chat_attachments/ (uploads)  +  chat-files/ (the Chat's workspace: inputs/, outputs/)
    Specialist delegated from it  the same two areas, then its usual file tools' root
    Specialist in a Project Task  artifacts/ (the Project's artifacts directory), then its usual file tools' root

Paths are shown to the model with an area prefix ("chat_attachments/a.zip", "chat-files/inputs/a/report.docx",
"artifacts/sales.xlsx") and resolved back here; nothing outside the areas can be named.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from ..agent_config_paths import get_agent_workspace


class FileScope:
    def __init__(self, areas: list[tuple[str, Callable[[], Path | None]]], sink: Any = None,
                 fallback: Callable[[str], Path] | None = None):
        self.areas = areas
        self.sink = sink
        self.fallback = fallback

    def _roots(self) -> list[tuple[str, Path]]:
        roots = []
        for prefix, root_fn in self.areas:
            try:
                root = root_fn()
            except Exception:
                root = None
            if root is not None:
                roots.append((prefix, Path(root).resolve()))
        return roots

    @staticmethod
    def _inside(root: Path, candidate: Path) -> Path | None:
        resolved = candidate.resolve()
        return resolved if resolved == root or root in resolved.parents else None

    def resolve(self, path: str, *, must_exist: bool = True) -> Path:
        raw = str(path or "").strip().replace("\\", "/")
        if not raw:
            raise ValueError("A file path is required.")
        roots = self._roots()
        candidates: list[Path] = []
        given = Path(raw)
        for prefix, root in roots:
            if given.is_absolute():
                found = self._inside(root, given)
                if found:
                    candidates.append(found)
            elif raw == prefix or raw.startswith(prefix + "/"):
                found = self._inside(root, root / raw[len(prefix):].lstrip("/"))
                if found:
                    candidates.append(found)
        if not given.is_absolute():
            for _, root in roots:
                found = self._inside(root, root / raw)
                if found:
                    candidates.append(found)
        for candidate in candidates:
            if candidate.exists() or not must_exist:
                return candidate
        if self.fallback is not None:
            try:
                found = Path(self.fallback(raw))
                if found.exists() or not must_exist:
                    return found
            except Exception:
                pass
        areas = ", ".join(f"{prefix}/" for prefix, _ in roots) or "none"
        raise ValueError(f"{raw} was not found. Readable areas: {areas}. Use a path as it was shown, e.g. "
                         "chat_attachments/<name>.")

    def display(self, path: Path) -> str:
        resolved = Path(path).resolve()
        for prefix, root in self._roots():
            if resolved == root:
                return prefix
            if root in resolved.parents:
                return f"{prefix}/{resolved.relative_to(root).as_posix()}"
        return resolved.name

    def extract_dir(self) -> Path:
        if self.sink is None or not hasattr(self.sink, "extract_dir"):
            raise ValueError("This Agent has nowhere to unpack files in this scope.")
        return self.sink.extract_dir()


def attachments_root() -> Path:
    return get_agent_workspace() / "chat_attachments"


def chat_scope(chat_id: str, fallback: Callable[[str], Path] | None = None) -> FileScope:
    from .file_export import ChatSink
    sink = ChatSink(chat_id)
    return FileScope([("chat_attachments", attachments_root), ("chat-files", sink.existing_root)], sink, fallback)


def project_scope(workspace_root: Path, project_id: str, fallback: Callable[[str], Path] | None = None) -> FileScope:
    from .file_export import ProjectSink
    sink = ProjectSink(workspace_root, project_id)
    return FileScope([("artifacts", sink.directory)], sink, fallback)
