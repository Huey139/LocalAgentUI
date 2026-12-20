"""Built-in tool groups: manifests, owner settings and readiness.

Each built-in tool group is described by a JSON manifest in ``manifests/``
(discovered at start-up, so a new group is a new file next to its code). The
owner can change how a group is used — enabled, provider, settings, the text
the model reads — but not what it does. Those choices live in
``<AGENT_WORKSPACE>/.agent_state/tool_settings.json``.

A group's status is computed, never written by hand:
  ready        — enabled, implemented, provider dependencies and credentials present
  needs_setup  — something is missing; ``problems`` says what
  disabled     — turned off by the owner
  planned      — not implemented yet
Only ready groups are offered to a model.
"""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..agent_config_paths import get_agent_state_dir
from ..core.language import pick
from . import credentials

MANIFEST_DIR = Path(__file__).resolve().parent / "manifests"
STATUSES = ("ready", "needs_setup", "disabled", "planned")
# Optional tools (offered because the request matches their scene hints) are
# capped per turn: small local models pick worse from a long tool list. Tools a
# Task needs are never counted or removed.
OPTIONAL_TOOL_LIMIT = 8


@lru_cache(maxsize=1)
def _manifests() -> tuple[dict[str, Any], ...]:
    items = []
    for path in sorted(MANIFEST_DIR.glob("*.json")):
        if path.name.startswith("_"):
            continue
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(item, dict) and item.get("id"):
            items.append(item)
    return tuple(sorted(items, key=lambda item: (item.get("order", 999), item["id"])))


def manifests() -> list[dict[str, Any]]:
    return [json.loads(json.dumps(item)) for item in _manifests()]


def manifest(group_id: str) -> dict[str, Any] | None:
    return next((item for item in manifests() if item["id"] == group_id), None)


def system_tools() -> list[dict[str, Any]]:
    try:
        data = json.loads((MANIFEST_DIR / "_system_tools.json").read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def settings_path() -> Path:
    return get_agent_state_dir() / "tool_settings.json"


def _read_settings() -> dict[str, dict[str, Any]]:
    try:
        data = json.loads(settings_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_settings(data: dict[str, dict[str, Any]]) -> None:
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def group_config(group_id: str) -> dict[str, Any]:
    """Effective configuration: manifest defaults with the owner's choices on top."""
    item = manifest(group_id)
    if item is None:
        raise KeyError(group_id)
    saved = _read_settings().get(group_id, {})
    providers = item.get("providers") or []
    provider_ids = [provider["id"] for provider in providers]
    provider = saved.get("provider") if saved.get("provider") in provider_ids else (provider_ids[0] if provider_ids else "")
    values = {}
    for setting in item.get("settings", []):
        value = saved.get("settings", {}).get(setting["key"], setting.get("default"))
        values[setting["key"]] = value
    enabled = bool(saved.get("enabled", True)) or not item.get("can_disable", True)
    return {
        "enabled": enabled,
        "provider": provider,
        "settings": values,
        "model_description": saved.get("model_description") or item.get("model_description") or "",
        "model_description_customised": bool(saved.get("model_description")),
        "scene_hints": list(saved.get("scene_hints") or item.get("scene_hints") or []),
        "updated_at": saved.get("updated_at") or "",
    }


def update_group(group_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    item = manifest(group_id)
    if item is None:
        raise KeyError(group_id)
    data = _read_settings()
    saved = dict(data.get(group_id, {}))
    if "enabled" in payload:
        if not payload["enabled"] and not item.get("can_disable", True):
            raise ValueError(pick("这一组工具每个 Agent 都需要，不能停用。", "Every Agent needs this tool group; it cannot be disabled."))
        saved["enabled"] = bool(payload["enabled"])
    if "provider" in payload:
        ids = [provider["id"] for provider in item.get("providers") or []]
        if payload["provider"] not in ids:
            raise ValueError(pick("这一组工具没有这个 Provider。", "This tool group has no such provider."))
        saved["provider"] = payload["provider"]
    if "settings" in payload:
        if not isinstance(payload["settings"], dict):
            raise ValueError("settings must be an object.")
        known = {setting["key"]: setting for setting in item.get("settings", [])}
        values = dict(saved.get("settings", {}))
        for key, value in payload["settings"].items():
            setting = known.get(key)
            if setting is None:
                raise ValueError(pick(f"没有这个设置：{key}", f"Unknown setting: {key}"))
            if setting.get("type") == "integer":
                try:
                    value = int(value)
                except (TypeError, ValueError):
                    raise ValueError(pick(f"{key} 必须是整数。", f"{key} must be a whole number.")) from None
                if value < setting.get("min", value) or value > setting.get("max", value):
                    raise ValueError(pick(f"{key} 必须在 {setting.get('min')} 到 {setting.get('max')} 之间。",
                                          f"{key} must be between {setting.get('min')} and {setting.get('max')}."))
            values[key] = value
        saved["settings"] = values
    if "model_description" in payload:
        if not item.get("model_description"):
            raise ValueError(pick("这一组工具的说明不能在页面上修改。", "This tool group's description cannot be edited here."))
        text = str(payload["model_description"] or "").strip()
        if text and len(text) < 20:
            raise ValueError(pick("给模型看的说明至少 20 个字符。", "The description for the model needs at least 20 characters."))
        if len(text) > 1200:
            raise ValueError(pick("给模型看的说明最多 1200 个字符。", "The description for the model is limited to 1200 characters."))
        if text and text != item.get("model_description"):
            saved["model_description"] = text
        else:
            saved.pop("model_description", None)
    if "scene_hints" in payload:
        hints = payload["scene_hints"]
        if hints is None:
            saved.pop("scene_hints", None)
        else:
            if not isinstance(hints, list) or len(hints) > 60:
                raise ValueError("scene_hints must be a list of at most 60 words.")
            cleaned = [str(hint).strip()[:40] for hint in hints if str(hint).strip()]
            if cleaned == list(item.get("scene_hints") or []):
                saved.pop("scene_hints", None)
            else:
                saved["scene_hints"] = cleaned
    saved["updated_at"] = datetime.now(timezone.utc).isoformat()
    data[group_id] = saved
    _write_settings(data)
    return group_overview(group_id)


def _provider(item: dict[str, Any], provider_id: str) -> dict[str, Any] | None:
    return next((provider for provider in item.get("providers") or [] if provider["id"] == provider_id), None)


def _missing_dependencies(provider: dict[str, Any] | None) -> list[str]:
    if not provider:
        return []
    missing = [module for module in provider.get("python_modules", []) if importlib.util.find_spec(module) is None]
    missing += [binary for binary in provider.get("binaries", []) if shutil.which(binary) is None]
    return missing


def group_status(group_id: str) -> tuple[str, list[str]]:
    item = manifest(group_id)
    if item is None:
        raise KeyError(group_id)
    if item.get("planned"):
        return "planned", [pick("计划中，还没有实现。", "Planned; not implemented yet.")]
    config = group_config(group_id)
    if not config["enabled"]:
        return "disabled", [pick("已停用。", "Disabled.")]
    problems: list[str] = []
    provider = _provider(item, config["provider"])
    for dependency in _missing_dependencies(provider):
        problems.append(pick(f"本机缺少依赖：{dependency}", f"Missing on this computer: {dependency}"))
    if provider and provider.get("credential"):
        value, _ = credentials.resolve(provider["credential"])
        if not value:
            definition = credentials.builtin_credentials().get(provider["credential"], {})
            label = definition.get("name") or provider["credential"]
            if isinstance(label, dict):
                label = pick(label.get("zh", ""), label.get("en", ""))
            problems.append(pick(f"缺少凭据：{label}。在「密钥与连接」里填写。",
                                 f"Missing credential: {label}. Add it under Keys & connections."))
    return ("needs_setup" if problems else "ready"), problems


def is_ready(group_id: str) -> bool:
    try:
        return group_status(group_id)[0] == "ready"
    except KeyError:
        return False


def blocked_permissions() -> set[str]:
    """Runtime permission names whose group is not ready (disabled, missing setup, planned)."""
    blocked: set[str] = set()
    for item in manifests():
        if item.get("baseline"):
            continue
        status, _ = group_status(item["id"])
        if status != "ready":
            blocked.update(item.get("permissions") or [])
    return blocked


def groups_for_permissions(permissions: set[str]) -> list[str]:
    return [item["id"] for item in manifests() if set(item.get("permissions") or []) & permissions]


def scene_hint_matches(text: str, hints: list[str]) -> bool:
    lowered = (text or "").lower()
    for hint in hints:
        hint = str(hint).strip().lower()
        if not hint:
            continue
        if re.search(r"[a-z]", hint):
            if re.search(r"(?<![a-z])" + re.escape(hint) + r"(?![a-z])", lowered):
                return True
        elif hint in lowered:
            return True
    return False


def scene_match(group_id: str, text: str) -> bool:
    try:
        return scene_hint_matches(text, group_config(group_id)["scene_hints"])
    except KeyError:
        return False


def _localised(value: Any) -> Any:
    if isinstance(value, dict) and ("zh" in value or "en" in value):
        return pick(value.get("zh", ""), value.get("en", ""))
    return value


def group_overview(group_id: str) -> dict[str, Any]:
    item = manifest(group_id)
    if item is None:
        raise KeyError(group_id)
    status, problems = group_status(group_id)
    config = group_config(group_id)
    providers = []
    for provider in item.get("providers") or []:
        entry = {
            "id": provider["id"], "name": _localised(provider.get("name")) or provider["id"],
            "note": _localised(provider.get("note")) or "",
            "credential": provider.get("credential") or "",
            "dependencies": provider.get("python_modules", []) + provider.get("binaries", []),
            "missing": _missing_dependencies(provider),
        }
        providers.append(entry)
    settings = [dict(setting, label=_localised(setting.get("label")) or setting["key"]) for setting in item.get("settings", [])]
    return {
        "group_id": item["id"], "name": _localised(item.get("name")), "description": _localised(item.get("description")),
        "functions": list(item.get("functions") or []), "permissions": list(item.get("permissions") or []),
        "risk": item.get("risk", "read_only"), "baseline": bool(item.get("baseline")),
        "can_disable": bool(item.get("can_disable", True)), "planned": bool(item.get("planned")),
        "status": status, "problems": problems, "providers": providers, "settings": settings,
        "config": config,
        "default_model_description": item.get("model_description") or "",
        "default_scene_hints": list(item.get("scene_hints") or []),
    }


def list_groups() -> list[dict[str, Any]]:
    return [group_overview(item["id"]) for item in manifests()]
