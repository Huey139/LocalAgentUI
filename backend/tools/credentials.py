"""Credential store for tools.

Keys live in ``<AGENT_WORKSPACE>/.agent_state/secrets.json`` (mode 600), outside
the repository, so they never reach Git. A credential may also name an
environment variable (for example ``SERPAPI_API_KEY`` from ``.env``); when that
variable is set it wins, which keeps server deployments working.

Nothing here returns a full secret to the API: ``list_credentials`` gives the
last four characters only. ``resolve`` is for the backend executors.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..agent_config_paths import get_agent_state_dir

MANIFEST_DIR = Path(__file__).resolve().parent / "manifests"
CREDENTIAL_TYPES = ("api_key", "bearer", "basic")
_ID = re.compile(r"^[a-z][a-z0-9_]{1,40}$")
_ENV = re.compile(r"^[A-Z][A-Z0-9_]{1,60}$")


def secrets_path() -> Path:
    return get_agent_state_dir() / "secrets.json"


def builtin_credentials() -> dict[str, dict[str, Any]]:
    try:
        data = json.loads((MANIFEST_DIR / "_credentials.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _read() -> dict[str, dict[str, Any]]:
    try:
        data = json.loads(secrets_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write(items: dict[str, dict[str, Any]]) -> None:
    path = secrets_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    # Create the temp file with owner-only permissions before any secret is written.
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(items, handle, ensure_ascii=False, indent=2)
    try:
        os.chmod(temp, 0o600)
    except OSError:
        pass
    temp.replace(path)


def _definition(credential_id: str) -> dict[str, Any] | None:
    stored = _read().get(credential_id)
    builtin = builtin_credentials().get(credential_id)
    if builtin is None and stored is None:
        return None
    # A built-in credential's name, type and variable come from the manifest;
    # a credential made on the page keeps its own.
    source = builtin if builtin is not None else stored
    merged = {key: source.get(key) for key in ("name", "type", "env") if source.get(key)}
    merged.setdefault("type", "api_key")
    return merged


def resolve(credential_id: str) -> tuple[str, str]:
    """Return (value, source) where source is "env", "page" or "" when missing."""
    definition = _definition(credential_id) or {}
    env_name = definition.get("env")
    if env_name:
        value = os.getenv(env_name, "").strip()
        if value:
            return value, "env"
    value = str((_read().get(credential_id) or {}).get("value") or "").strip()
    return (value, "page") if value else ("", "")


def all_secret_values() -> list[str]:
    """Every configured secret, for redaction of logs and error messages."""
    ids = set(_read()) | set(builtin_credentials())
    values = [resolve(item)[0] for item in ids]
    return [value for value in values if len(value) >= 6]


def redact(text: Any, extra: list[str] | None = None) -> str:
    result = str(text)
    for secret in sorted(set(all_secret_values() + [s for s in (extra or []) if s and len(s) >= 6]), key=len, reverse=True):
        result = result.replace(secret, "***")
    return result


def _mask(value: str) -> str:
    return f"…{value[-4:]}" if len(value) >= 8 else "…"


def describe(credential_id: str) -> dict[str, Any] | None:
    definition = _definition(credential_id)
    if definition is None:
        return None
    stored = _read().get(credential_id) or {}
    value, source = resolve(credential_id)
    return {
        "credential_id": credential_id,
        "name": definition.get("name") or credential_id,
        "type": definition.get("type", "api_key"),
        "env": definition.get("env") or "",
        "builtin": credential_id in builtin_credentials(),
        "configured": bool(value),
        "source": source,
        "masked": _mask(value) if value else "",
        "updated_at": stored.get("updated_at") or "",
    }


def list_credentials() -> list[dict[str, Any]]:
    ids = list(builtin_credentials()) + sorted(set(_read()) - set(builtin_credentials()))
    return [item for item in (describe(credential_id) for credential_id in ids) if item]


def save(credential_id: str, *, value: str | None = None, name: Any = None,
         credential_type: str | None = None, env: str | None = None) -> dict[str, Any]:
    credential_id = str(credential_id or "").strip().lower()
    if not _ID.match(credential_id):
        raise ValueError("Credential ID must start with a letter and use lowercase letters, digits and _ (2-41 characters).")
    builtin = credential_id in builtin_credentials()
    items = _read()
    existing = items.get(credential_id) or {}
    if not builtin and not existing and not value:
        raise ValueError("A new credential needs a value.")
    item = dict(existing)
    if value is not None:
        value = str(value).strip()
        if not value:
            raise ValueError("The credential value must not be empty. Delete the credential instead.")
        if len(value) > 4000 or any(ch in value for ch in "\r\n"):
            raise ValueError("The credential value must be one line of at most 4000 characters.")
        item["value"] = value
    if not builtin:
        if name is not None:
            item["name"] = str(name).strip()[:80] or credential_id
        if credential_type is not None:
            if credential_type not in CREDENTIAL_TYPES:
                raise ValueError(f"Credential type must be one of: {', '.join(CREDENTIAL_TYPES)}.")
            item["type"] = credential_type
        if env is not None:
            env = str(env).strip()
            if env and not _ENV.match(env):
                raise ValueError("Environment variable names use uppercase letters, digits and _.")
            item["env"] = env
    item["updated_at"] = datetime.now(timezone.utc).isoformat()
    items[credential_id] = item
    _write(items)
    return describe(credential_id) or {}


def delete(credential_id: str) -> None:
    items = _read()
    if credential_id not in items:
        raise KeyError("No value is stored on this computer for this credential.")
    items.pop(credential_id)
    _write(items)
