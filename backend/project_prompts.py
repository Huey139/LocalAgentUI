from __future__ import annotations

import json
import difflib
import os
import re
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .agent_config_paths import get_agent_workspace

WORKSPACE = get_agent_workspace()
PROMPT_ROOT = WORKSPACE / ".agent_state" / "project_prompts"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _project_dir(project_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", project_id or ""):
        raise ValueError("Invalid project_id.")
    return PROMPT_ROOT / project_id


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".prompt-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _metadata_path(project_id: str) -> Path:
    return _project_dir(project_id) / "metadata.json"


def _prompt_path(project_id: str) -> Path:
    return _project_dir(project_id) / "project_prompt.md"


def _read_metadata(project_id: str) -> dict[str, Any]:
    path = _metadata_path(project_id)
    if not path.exists():
        return {"project_id": project_id, "status": "missing", "version": 0, "versions": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"project_id": project_id, "status": "error", "version": 0, "versions": []}
    except (OSError, json.JSONDecodeError):
        return {"project_id": project_id, "status": "error", "version": 0, "versions": []}


def initialise_project_prompt(project_id: str, project: dict[str, Any], proposal_baseline: dict[str, Any] | None = None) -> dict[str, Any]:
    """Create one project-scoped prompt file; initial version awaits Product Owner review."""
    prompt_path = _prompt_path(project_id)
    if prompt_path.exists():
        return get_project_prompt(project_id)

    baseline = proposal_baseline or {}

    def decode_value(key: str, default: Any) -> Any:
        value = baseline.get(key, default)
        if isinstance(value, str):
            try:
                return json.loads(value)
            except json.JSONDecodeError:
                return default
        return value

    scope = decode_value("scope_json", {})
    deliverables = decode_value("deliverables_json", [])
    milestones = decode_value("milestones_json", [])
    tasks = decode_value("tasks_json", [])
    risks = decode_value("risks_json", [])
    assumptions = decode_value("assumptions_json", [])

    content = f"""# Project Instructions

## Project Identity
- Project ID: {project_id}
- Project Name: {project.get('name', 'Untitled Project')}
- Objective: {project.get('objective', '')}

## Project Scope
{json.dumps(scope, ensure_ascii=False, indent=2) if scope else 'Scope details have not yet been defined.'}

## Deliverables
{json.dumps(deliverables, ensure_ascii=False, indent=2) if deliverables else 'No deliverables recorded.'}

## Milestones
{json.dumps(milestones, ensure_ascii=False, indent=2) if milestones else 'No milestones recorded.'}

## Planned Work
{json.dumps(tasks, ensure_ascii=False, indent=2) if tasks else 'No task plan recorded.'}

## Risks
{json.dumps(risks, ensure_ascii=False, indent=2) if risks else 'No risks recorded.'}

## Assumptions
{json.dumps(assumptions, ensure_ascii=False, indent=2) if assumptions else 'No assumptions recorded.'}

## Data Requirements & Usage Policy
- Define required business data, fields, scope, granularity, and quality expectations for this project.
- Define the project-level data selection policy here (for example, use a rolling window of the latest 24 months).
- Express relative date windows as policy, not hardcoded calendar dates. Resolve the actual start and end dates at runtime using the latest valid date available in the selected resource.
- Do not assume that an uploaded file belongs exclusively to this project. Discover reusable resources in the Global Resource Registry and bind only resources selected for this project.
- Separate the logical resource from its physical file/version. Record the selected resource and version for reproducibility when a task executes.
- Do not silently widen or narrow the approved data window, substitute missing fields, or change the requested granularity. Report material data gaps to the Main Agent.
- Before project approval, assess whether required data exists and is accessible. If requirements are not yet defined, mark data feasibility as not assessed rather than ready.
- At task execution, convert this policy into an explicit data selection configuration and pass the resolved resource, version, schema, filters, and access reference through Task Context.

## Project-wide Instructions
- All agents working on this project must follow this project prompt.
- Do not silently change approved scope, deliverables, budget, timeline, or acceptance criteria.
- Escalate material changes to the Product Owner.
- Keep project-specific knowledge separate from these instructions.
"""
    _atomic_write(prompt_path, content.strip() + "\n")
    metadata = {
        "project_id": project_id,
        "status": "pending_review",
        "version": 1,
        "active_version": None,
        "created_at": _now(),
        "updated_at": _now(),
        "approved_at": None,
        "versions": [{"version": 1, "status": "pending_review", "created_at": _now(), "change_summary": "Initial Project Prompt baseline generated from the approved Project objective and available initiation context."}],
    }
    _atomic_write(_metadata_path(project_id), json.dumps(metadata, ensure_ascii=False, indent=2))
    version_dir = _project_dir(project_id) / "versions"
    version_dir.mkdir(parents=True, exist_ok=True)
    _atomic_write(version_dir / "v0001.md", content.strip() + "\n")
    return get_project_prompt(project_id)


def get_project_prompt(project_id: str) -> dict[str, Any]:
    path = _prompt_path(project_id)
    metadata = _read_metadata(project_id)
    if not path.is_file():
        return {"project_id": project_id, "status": "missing", "version": 0, "content": ""}
    content = path.read_text(encoding="utf-8")
    # If an active baseline exists, return the pending draft to the Project Prompt editor.
    if metadata.get("status") == "pending_review" and metadata.get("active_version"):
        candidate_version = int(metadata.get("version", 0))
        draft_path = _project_dir(project_id) / "drafts" / f"v{candidate_version:04d}.md"
        if draft_path.is_file():
            content = draft_path.read_text(encoding="utf-8")
    active_content = ""
    active_version = metadata.get("active_version")
    if active_version:
        active_path = _project_dir(project_id) / "versions" / f"v{int(active_version):04d}.md"
        if active_path.is_file():
            active_content = active_path.read_text(encoding="utf-8")
    diff = ""
    if metadata.get("status") == "pending_review" and active_content:
        diff = "".join(difflib.unified_diff(
            active_content.splitlines(keepends=True), content.splitlines(keepends=True),
            fromfile=f"active-v{active_version}", tofile=f"candidate-v{metadata.get('version', 0)}"
        ))
    return {**metadata, "content": content, "active_content": active_content, "diff": diff}


def update_project_prompt(project_id: str, content: str, change_summary: str) -> dict[str, Any]:
    if not content.strip():
        raise ValueError("Project prompt content cannot be empty.")
    current = get_project_prompt(project_id)
    if current["status"] == "missing":
        raise FileNotFoundError("Project prompt has not been initialised.")
    next_version = int(current.get("version", 0)) + 1
    clean_content = content.strip() + "\n"
    version_dir = _project_dir(project_id) / "versions"
    version_dir.mkdir(parents=True, exist_ok=True)
    _atomic_write(version_dir / f"v{next_version:04d}.md", clean_content)

    metadata = {k: v for k, v in current.items() if k not in {"content", "active_content", "diff"}}
    has_active_baseline = bool(metadata.get("active_version"))
    if has_active_baseline:
        # Keep the single canonical project_prompt.md unchanged until Product Owner activation.
        draft_dir = _project_dir(project_id) / "drafts"
        draft_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write(draft_dir / f"v{next_version:04d}.md", clean_content)
    else:
        _atomic_write(_prompt_path(project_id), clean_content)

    metadata.update({
        "version": next_version,
        "status": "pending_review",
        "updated_at": _now(),
        "approved_at": None,
        "versions": list(current.get("versions", [])) + [{
            "version": next_version, "status": "pending_review", "created_at": _now(),
            "change_summary": change_summary.strip() or "Project prompt updated."
        }],
    })
    _atomic_write(_metadata_path(project_id), json.dumps(metadata, ensure_ascii=False, indent=2))
    return get_project_prompt(project_id)


def activate_initial_project_prompt(project_id: str) -> dict[str, Any]:
    """Activate the initial P4 baseline on the first explicit Project execution request.

    Later candidate revisions remain subject to the normal version governance; this
    helper only auto-activates when no version has ever been activated.
    """
    current = get_project_prompt(project_id)
    if current.get("active_version"):
        return current
    if current.get("status") != "pending_review" or not current.get("version"):
        raise ValueError("The initial Project Prompt candidate is not ready for activation.")
    return activate_project_prompt(project_id, version=int(current["version"]))


def activate_project_prompt(project_id: str, version: int | None = None) -> dict[str, Any]:
    """Activate exactly one immutable Project Prompt version.

    The selected version becomes the sole active version. Any previously active
    version is marked superseded. A newer, unapproved candidate remains pending
    review and is kept separate from the canonical active P4 file.
    """
    current = get_project_prompt(project_id)
    if current["status"] == "missing":
        raise FileNotFoundError("Project prompt has not been initialised.")

    metadata = {k: v for k, v in current.items() if k not in {"content", "active_content", "diff"}}
    selected_version = int(version if version is not None else metadata.get("version", 0))
    if selected_version < 1:
        raise ValueError("A valid Project Prompt version must be selected.")

    version_content = read_project_prompt_version(project_id, selected_version)
    if not version_content.strip():
        raise ValueError(f"Project Prompt version {selected_version} is empty.")

    # Canonical P4 always contains the selected active version.
    _atomic_write(_prompt_path(project_id), version_content.strip() + "\\n")

    approved_at = _now()
    versions = list(metadata.get("versions", []))
    selected_found = False
    for item in versions:
        item_version = int(item.get("version", 0))
        if item_version == selected_version:
            item["status"] = "active"
            item["approved_at"] = approved_at
            selected_found = True
        elif item.get("status") == "active":
            item["status"] = "superseded"
            item["superseded_at"] = approved_at
    if not selected_found:
        versions.append({
            "version": selected_version,
            "status": "active",
            "created_at": approved_at,
            "approved_at": approved_at,
            "change_summary": "Activated Project Prompt version."
        })

    latest_version = int(metadata.get("version", 0))
    # Keep the latest candidate visible when activating an older historical version.
    has_pending_candidate = any(
        int(item.get("version", 0)) > selected_version and item.get("status") == "pending_review"
        for item in versions
    )
    metadata["active_version"] = selected_version
    metadata["status"] = "pending_review" if has_pending_candidate else "active"
    metadata["approved_at"] = approved_at
    metadata["updated_at"] = approved_at
    metadata["versions"] = versions
    _atomic_write(_metadata_path(project_id), json.dumps(metadata, ensure_ascii=False, indent=2))
    return get_project_prompt(project_id)


def load_project_prompt(project_id: str | None) -> tuple[str, dict[str, Any]]:
    if not project_id:
        return "", {"project_id": None, "status": "not_applicable", "version": 0}
    result = get_project_prompt(project_id)
    if result["status"] == "missing":
        raise FileNotFoundError(f"Project prompt is missing for project {project_id}.")
    canonical_path = _prompt_path(project_id)
    content = canonical_path.read_text(encoding="utf-8")
    metadata = {k: v for k, v in result.items() if k != "content"}
    active_version = metadata.get("active_version")
    if active_version:
        status = "active" if metadata.get("status") == "active" else "active_with_pending_changes"
        version = active_version
        notice = (
            "\nA newer Project Prompt draft is pending review. Continue using the last approved canonical project_prompt.md."
            if metadata.get("status") == "pending_review" else ""
        )
    else:
        status = "pending_review"
        version = metadata.get("version", 0)
        notice = "\nThis initial project prompt is pending Product Owner review; treat it as a draft baseline."
    header = (
        f"# P4 — Project Instructions\n"
        f"Project ID: {project_id}\n"
        f"Prompt version: {version}\n"
        f"Prompt status: {status}{notice}\n"
    )
    return header + "\n" + content, {
        "project_id": project_id, "status": status, "version": version,
        "candidate_version": metadata.get("version", 0), "active_version": active_version,
    }


def list_project_prompt_versions(project_id: str) -> list[dict[str, Any]]:
    metadata = _read_metadata(project_id)
    versions = sorted(metadata.get("versions", []), key=lambda item: int(item.get("version", 0)), reverse=True)
    return versions


def read_project_prompt_version(project_id: str, version: int) -> str:
    path = _project_dir(project_id) / "versions" / f"v{int(version):04d}.md"
    if not path.is_file():
        raise FileNotFoundError(f"Project Prompt version {version} does not exist.")
    return path.read_text(encoding="utf-8")


def rollback_project_prompt(project_id: str, version: int, change_summary: str = "Rollback to an earlier Project Prompt version.") -> dict[str, Any]:
    # Rollback is recorded as a new candidate version; history remains immutable.
    content = read_project_prompt_version(project_id, version)
    return update_project_prompt(project_id, content, f"{change_summary} Source version: {version}.")
