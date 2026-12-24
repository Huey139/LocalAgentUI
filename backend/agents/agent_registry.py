from __future__ import annotations

import json
import os
import re
import shutil
import uuid
from datetime import datetime, timezone
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..prompts import prompt_store

from ..capability_catalog import CAPABILITY_ALIASES, list_system_capabilities, normalize_capabilities, resolve_agent_tool_permissions

# Merged Capabilities keep their meaning for Specialist matching as descriptive skills.
_ALIAS_NOTES = {"data_cleaning": "Data Cleaning", "data_export": "Data Export"}


def _capabilities_and_notes(capabilities, notes):
    raw = [str(v) for v in capabilities if str(v).strip()]
    notes = [str(v) for v in notes if str(v).strip()]
    for value in raw:
        label = _ALIAS_NOTES.get(value.strip()) if value.strip() in CAPABILITY_ALIASES else None
        if label and label not in notes:
            notes.append(label)
    return tuple(normalize_capabilities(raw)), tuple(notes)
from ..agent_config_paths import get_specialist_agents_path


@dataclass(frozen=True)
class AgentDefinition:
    agent_id: str
    display_name: str
    role_prompt: str
    prompt_path: str
    model: str | None = None
    capabilities: tuple[str, ...] = ()
    allowed_task_types: tuple[str, ...] = ()
    allowed_tools: tuple[str, ...] = ()
    enabled: bool = True
    denied_tools: tuple[str, ...] = ()
    capability_notes: tuple[str, ...] = ()


def _release_frozen_role_prompt(agent_id: str, config_prompt: str, base_prompt: str) -> bool:
    """True when a role prompt copied into the Agent config can be dropped from it.

    An identical copy is simply dropped; a modified one is first imported as a
    Prompt Management version. Without a database (e.g. some unit tests) the
    copy stays where it is.
    """
    if config_prompt.strip() == base_prompt.strip():
        return True
    try:
        prompt_store.migrate_role_override(agent_id, config_prompt, base_prompt)
        with prompt_store._connect() as conn:
            return bool(conn.execute("SELECT 1 FROM sys_prompt_versions WHERE prompt_id=?", (f"role.{agent_id}",)).fetchone())
    except Exception:
        return False


class AgentRegistry:
    """Loads predefined specialist identities and their owner-managed runtime configuration."""

    def __init__(self, role_directory: Path | None = None, config_path: Path | None = None) -> None:
        self.role_directory = role_directory or Path(__file__).resolve().parents[1] / "prompts" / "roles"
        self.config_path = config_path or get_specialist_agents_path()
        self._agents: dict[str, AgentDefinition] = {}
        self.reload()

    def _read_config(self) -> dict[str, dict[str, Any]]:
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def reload(self) -> None:
        if not self.role_directory.is_dir():
            raise RuntimeError(f"Agent role directory does not exist: {self.role_directory}")
        config = self._read_config()
        config = self._purge_removed_predefined(config)
        config = self._remove_legacy_custom_name_conflicts(config)
        config = self._grant_new_default_capabilities(config)
        agents: dict[str, AgentDefinition] = {}
        frozen_copies_removed = False
        for path in sorted(self.role_directory.glob("*.md")):
            if path.stem == "main_agent":
                continue
            base_prompt = path.read_text(encoding="utf-8").strip()
            if not base_prompt:
                continue
            item = config.get(path.stem, {})
            config_prompt = str(item.get("role_prompt") or "").strip()
            if config_prompt and _release_frozen_role_prompt(path.stem, config_prompt, base_prompt):
                # Saving an Agent used to copy its whole role prompt into this file,
                # which froze it: later default updates never arrived. The copy now
                # lives as a version in Prompt Management instead.
                item.pop("role_prompt", None)
                frozen_copies_removed = True
                config_prompt = ""
            prompt = prompt_store.role_prompt(path.stem, config_prompt or base_prompt).strip()
            heading = next((line.lstrip("# ").strip() for line in base_prompt.splitlines() if line.startswith("# ")), path.stem)
            display_name = str(item.get("display_name") or heading.split(" Role")[0].replace("P2 — ", "").strip())
            # Built-in Specialists inherit the app's configured local model by
            # default. Hard-coding a larger 4B model for Excel/QA caused hidden
            # extra model loads and Metal OOM on constrained Macs. Owners can
            # still select a different model explicitly in Agent Management.
            default_model = os.getenv("OLLAMA_MODEL", "qwen3:1.7b").strip() or "qwen3:1.7b"
            # Built-in team defaults must describe real runtime capabilities.
            # These defaults are used on a clean install, so a user does not
            # need to manually grant the tools required by the standard team.
            # Explicit owner-managed config remains authoritative when present.
            default_capabilities = {
                "data_analyst": ["data_analysis", "workspace_file_management", "python_execution", "ocr", "image_processing"],
                "excel_specialist": ["excel_processing", "python_execution", "ocr", "image_processing"],
                "qa_agent": ["quality_assurance", "ocr"],
                "research_agent": ["ocr", "image_processing"],
                "file_manager": ["workspace_file_management", "image_processing"],
                "developer": ["workspace_file_management", "data_analysis"],
                "sql_agent": ["data_analysis"],
            }.get(path.stem, [])
            default_task_types = {
                "data_analyst": ["data_generation", "data_analysis", "data_cleaning", "data_export"],
                "excel_specialist": ["excel_workbook_creation", "excel_formatting", "spreadsheet_validation"],
                "qa_agent": ["quality_assurance", "data_validation", "deliverable_review"],
                "file_manager": ["file_management", "artifact_organization"],
                "developer": ["software_development", "debugging", "testing"],
                "sql_agent": ["database_analysis", "sql_query", "schema_review"],
                "research_agent": ["research", "source_review"],
            }.get(path.stem, [])
            caps, notes = _capabilities_and_notes(item.get("capabilities") or default_capabilities, item.get("capability_notes", []))
            agents[path.stem] = AgentDefinition(
                path.stem, display_name, prompt, str(path),
                str(item.get("model") or default_model or "").strip() or None,
                caps,
                tuple(str(v) for v in (item.get("allowed_task_types") or default_task_types) if str(v).strip()),
                tuple(str(v) for v in item.get("allowed_tools", []) if str(v).strip()),
                bool(item.get("enabled", True)),
                tuple(str(v) for v in item.get("denied_tools", []) if str(v).strip()),
                notes,
            )
        custom = config.get("__custom_agents__", {})
        if isinstance(custom, dict):
            for agent_id, item in custom.items():
                if not isinstance(item, dict):
                    continue
                prompt = str(item.get("role_prompt") or "").strip()
                if not prompt:
                    continue
                prompt = prompt_store.role_prompt(agent_id, prompt).strip()
                caps, notes = _capabilities_and_notes(item.get("capabilities", []), item.get("capability_notes", []))
                agents[agent_id] = AgentDefinition(
                    agent_id=agent_id,
                    display_name=str(item.get("display_name") or agent_id),
                    role_prompt=prompt,
                    prompt_path="custom",
                    model=str(item.get("model") or "").strip() or None,
                    capabilities=caps,
                    allowed_task_types=tuple(str(v) for v in item.get("allowed_task_types", []) if str(v).strip()),
                    allowed_tools=tuple(str(v) for v in item.get("allowed_tools", []) if str(v).strip()),
                    enabled=bool(item.get("enabled", True)),
                    denied_tools=tuple(str(v) for v in item.get("denied_tools", []) if str(v).strip()),
                    capability_notes=notes,
                )
        self._agents = agents
        if frozen_copies_removed:
            self._write_config(config)

    # Capabilities added to built-in Agents after a release. An owner who already saved an
    # Agent has an explicit capability list, so a new default would never reach them; each
    # entry is granted once (recorded in __granted_defaults__) and can be removed again in
    # Agent Management without coming back.
    NEW_DEFAULT_CAPABILITIES = {
        "ocr": ("data_analyst", "excel_specialist", "research_agent", "qa_agent"),  # V2.22.8.0
        "image_processing": ("data_analyst", "excel_specialist", "research_agent", "file_manager"),  # V2.22.12.0
    }

    def _grant_new_default_capabilities(self, config: dict[str, Any]) -> dict[str, Any]:
        granted = config.get("__granted_defaults__", [])
        granted = list(granted) if isinstance(granted, list) else []
        changed = False
        for capability, agent_ids in self.NEW_DEFAULT_CAPABILITIES.items():
            if capability in granted:
                continue
            for agent_id in agent_ids:
                item = config.get(agent_id)
                if isinstance(item, dict) and isinstance(item.get("capabilities"), list) and item["capabilities"] \
                        and capability not in item["capabilities"]:
                    item["capabilities"] = [*item["capabilities"], capability]
            granted.append(capability)
            changed = True
        if changed:
            config["__granted_defaults__"] = granted
            try:
                self._write_config(config)
            except OSError:
                pass
        return config

    def _purge_removed_predefined(self, config: dict[str, Any]) -> dict[str, Any]:
        """Permanently remove predefined roles previously marked as removed.

        Older releases used a tombstone list to hide predefined Agents while
        keeping a Restore section in the UI. The current policy is permanent
        removal: delete the corresponding role Markdown and runtime override,
        then remove the obsolete tombstone metadata.
        """
        removed_ids = config.get("__deleted_predefined_agents__", [])
        if not isinstance(removed_ids, list) or not removed_ids:
            return config

        valid_ids = {
            role_id for role_id in removed_ids
            if isinstance(role_id, str) and role_id.strip()
            and role_id != "main_agent"
            and (self.role_directory / f"{role_id}.md").is_file()
        }
        if not valid_ids:
            config.pop("__deleted_predefined_agents__", None)
            self._write_config(config)
            return config

        # Back up runtime metadata once before destructive migration. The role
        # files themselves are deleted from the active application directory.
        if self.config_path.exists():
            backup = self.config_path.with_name(self.config_path.name + ".pre-permanent-delete.bak")
            if not backup.exists():
                shutil.copy2(self.config_path, backup)

        for agent_id in sorted(valid_ids):
            (self.role_directory / f"{agent_id}.md").unlink(missing_ok=True)
            config.pop(agent_id, None)
        config.pop("__deleted_predefined_agents__", None)
        self._write_config(config)
        return config

    def _remove_legacy_custom_name_conflicts(self, config: dict[str, Any]) -> dict[str, Any]:
        """Remove ambiguous legacy custom entries, preserving predefined Agents first.

        The original config is backed up before any cleanup write. Predefined role
        identities win over custom entries with the same display name; among
        duplicate custom entries, the first JSON entry is retained.
        """
        custom = config.get("__custom_agents__", {})
        if not isinstance(custom, dict) or not custom:
            return config

        reserved_names = {self._name_key("Main Agent")}
        for role_path in sorted(self.role_directory.glob("*.md")):
            if role_path.stem == "main_agent":
                continue
            base_prompt = role_path.read_text(encoding="utf-8").strip()
            heading = next((line.lstrip("# ").strip() for line in base_prompt.splitlines() if line.startswith("# ")), role_path.stem)
            item = config.get(role_path.stem, {})
            configured_name = item.get("display_name") if isinstance(item, dict) else None
            display_name = str(configured_name or heading.split(" Role")[0].replace("P2 — ", "").strip())
            reserved_names.add(self._name_key(display_name))

        kept: dict[str, Any] = {}
        removed: list[str] = []
        seen = set(reserved_names)
        for agent_id, item in custom.items():
            if not isinstance(item, dict):
                removed.append(agent_id)
                continue
            display_name = str(item.get("display_name") or agent_id)
            key = self._name_key(display_name)
            if agent_id in {path.stem for path in self.role_directory.glob("*.md")} or key in seen:
                removed.append(agent_id)
                continue
            seen.add(key)
            kept[agent_id] = item

        if not removed:
            return config
        if self.config_path.exists():
            backup = self.config_path.with_name(self.config_path.name + ".pre-dedupe.bak")
            if not backup.exists():
                shutil.copy2(self.config_path, backup)
        config["__custom_agents__"] = kept
        self._write_config(config)
        return config

    def _write_config(self, config: dict[str, Any]) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.config_path.with_suffix(".tmp")
        temp.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            temp.chmod(0o600)
        except OSError:
            pass
        temp.replace(self.config_path)

    @staticmethod
    def _normalise_agent_payload(payload: dict[str, Any]) -> dict[str, Any]:
        name = str(payload.get("display_name") or "").strip()
        role_prompt = str(payload.get("role_prompt") or "").strip()
        model = str(payload.get("model") or "").strip()
        capabilities = payload.get("capabilities", [])
        task_types = payload.get("allowed_task_types", [])
        allowed_tools = payload.get("allowed_tools", [])
        denied_tools = payload.get("denied_tools", [])
        capability_notes = payload.get("capability_notes", [])
        if not name or len(name) > 80:
            raise ValueError("Agent name is required and must be at most 80 characters.")
        if not role_prompt or len(role_prompt) > 30000:
            raise ValueError("Role Instructions are required and must be at most 30,000 characters.")
        if not model:
            raise ValueError("Select an installed model for this Agent.")
        if any(not isinstance(value, list) for value in (capabilities, task_types, allowed_tools, denied_tools, capability_notes)):
            raise ValueError("Capabilities, capability_notes, allowed_task_types, allowed_tools and denied_tools must be lists.")
        caps, notes = _capabilities_and_notes([str(v).strip()[:100] for v in capabilities], [str(v).strip()[:100] for v in capability_notes])
        return {
            "display_name": name,
            "description": str(payload.get("description") or "").strip()[:500],
            "category": str(payload.get("category") or "Other").strip()[:60],
            "model": model,
            "capabilities": list(caps)[:30],
            "allowed_task_types": [str(v).strip()[:100] for v in task_types if str(v).strip()][:30],
            "allowed_tools": [str(v).strip()[:100] for v in allowed_tools if str(v).strip()][:100],
            "denied_tools": [str(v).strip()[:100] for v in denied_tools if str(v).strip()][:100],
            "capability_notes": list(notes)[:30],
            "enabled": bool(payload.get("enabled", True)),
            "role_prompt": role_prompt,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }

    @staticmethod
    def _name_key(value: str) -> str:
        return " ".join(str(value).split()).casefold()

    def _ensure_unique_display_name(self, display_name: str, *, exclude_agent_id: str | None = None) -> None:
        key = self._name_key(display_name)
        if key == self._name_key("Main Agent"):
            raise ValueError("Main Agent is reserved and cannot be used as a Specialist name.")
        for existing in self.list_agents():
            if existing["agent_id"] == exclude_agent_id:
                continue
            if self._name_key(existing.get("display_name", "")) == key:
                raise ValueError(
                    f"Agent name already exists: {display_name}. Agent display names must be unique."
                )

    def save_configuration(self, updates: list[dict[str, Any]]) -> list[dict[str, Any]]:
        current = self._read_config()
        valid_ids = {path.stem for path in self.role_directory.glob("*.md") if path.stem != "main_agent"}
        seen: set[str] = set()
        seen_names: set[str] = set()
        for item in updates:
            agent_id = str(item.get("agent_id", "")).strip().lower()
            if agent_id not in valid_ids:
                raise ValueError(f"Unknown predefined agent: {agent_id}")
            if agent_id in seen:
                raise ValueError(f"Duplicate agent configuration: {agent_id}")
            seen.add(agent_id)
            normalised = self._normalise_agent_payload({
                **item,
                "role_prompt": item.get("role_prompt") or self.get(agent_id).role_prompt,
                "model": item.get("model") or item.get("default_model") or os.getenv("OLLAMA_MODEL", "qwen3:1.7b"),
            })
            # The role prompt is versioned in Prompt Management, never copied here.
            self._save_role_prompt(agent_id, normalised.pop("role_prompt"),
                                   (self.role_directory / f"{agent_id}.md").read_text(encoding="utf-8").strip())
            self._ensure_unique_display_name(normalised["display_name"], exclude_agent_id=agent_id)
            name_key = self._name_key(normalised["display_name"])
            if name_key in seen_names:
                raise ValueError(f"Duplicate Agent name: {normalised['display_name']}")
            seen_names.add(name_key)
            current[agent_id] = normalised
        self._write_config(current)
        self.reload()
        return self.list_agents()

    def create_custom(self, payload: dict[str, Any]) -> dict[str, Any]:
        current = self._read_config()
        custom = current.setdefault("__custom_agents__", {})
        if not isinstance(custom, dict):
            custom = {}
            current["__custom_agents__"] = custom
        item = self._normalise_agent_payload(payload)
        self._ensure_unique_display_name(item["display_name"])
        agent_id = "agent_" + uuid.uuid4().hex[:12]
        item["created_at"] = datetime.now(timezone.utc).isoformat()
        custom[agent_id] = item
        self._write_config(current)
        self.reload()
        return next(agent for agent in self.list_agents(include_prompt=True) if agent["agent_id"] == agent_id)

    def update_custom(self, agent_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        current = self._read_config()
        custom = current.get("__custom_agents__", {})
        if not isinstance(custom, dict) or agent_id not in custom:
            raise KeyError("Custom Agent not found.")
        previous = custom[agent_id]
        item = self._normalise_agent_payload(payload)
        self._ensure_unique_display_name(item["display_name"], exclude_agent_id=agent_id)
        item["created_at"] = previous.get("created_at", datetime.now(timezone.utc).isoformat())
        # The prompt given at creation stays this Agent's default; edits become versions.
        default_prompt = str(previous.get("role_prompt") or item["role_prompt"]).strip()
        self._save_role_prompt(agent_id, item["role_prompt"], default_prompt)
        item["role_prompt"] = default_prompt
        custom[agent_id] = item
        self._write_config(current)
        self.reload()
        return next(agent for agent in self.list_agents(include_prompt=True) if agent["agent_id"] == agent_id)

    def delete_agent(self, agent_id: str) -> None:
        current = self._read_config()
        custom = current.get("__custom_agents__", {})
        if isinstance(custom, dict) and agent_id in custom:
            del custom[agent_id]
            current["__custom_agents__"] = custom
        else:
            role_path = self.role_directory / f"{agent_id}.md"
            if agent_id == "main_agent" or not role_path.is_file():
                raise KeyError("Agent not found.")
            # Predefined Agent deletion is permanent. Main Agent is protected.
            role_path.unlink()
            current.pop(agent_id, None)
            current.pop("__deleted_predefined_agents__", None)
        self._write_config(current)
        self.reload()

    def _save_role_prompt(self, agent_id: str, text: str, default: str) -> None:
        current = self.get(agent_id)
        if current is not None and str(text).strip() == current.role_prompt.strip():
            return
        item = {"id": f"role.{agent_id}", "level": "role", "title": agent_id, "default_text": default}
        prompt_store.save_version(f"role.{agent_id}", text, "Agent 管理页面", item=item)

    def get(self, agent_id: str) -> AgentDefinition | None:
        return self._agents.get(agent_id.strip().lower())

    def list_agents(self, *, include_prompt: bool = False) -> list[dict[str, Any]]:
        result = []
        config = self._read_config()
        capability_names = {item["capability_id"]: item["name"] for item in list_system_capabilities()}
        custom_ids = set(config.get("__custom_agents__", {}).keys()) if isinstance(config.get("__custom_agents__", {}), dict) else set()
        for agent in self._agents.values():
            permissions = resolve_agent_tool_permissions(agent.capabilities, agent.allowed_tools, agent.denied_tools)
            item: dict[str, Any] = {
                "agent_id": agent.agent_id, "display_name": agent.display_name,
                "model": agent.model or "", "capabilities": list(agent.capabilities),
                "allowed_task_types": list(agent.allowed_task_types), "allowed_tools": list(agent.allowed_tools),
                "denied_tools": list(agent.denied_tools), "capability_notes": list(agent.capability_notes),
                "capability_labels": [capability_names.get(value, value) for value in agent.capabilities] + list(agent.capability_notes),
                **permissions, "enabled": agent.enabled,
                "is_custom": agent.agent_id in custom_ids,
                "category": (config.get("__custom_agents__", {}).get(agent.agent_id, {}) if agent.agent_id in custom_ids else config.get(agent.agent_id, {})).get("category", "Other" if agent.agent_id in custom_ids else "Predefined"),
                "description": (config.get("__custom_agents__", {}).get(agent.agent_id, {}) if agent.agent_id in custom_ids else config.get(agent.agent_id, {})).get("description", ""),
            }
            if include_prompt:
                item["role_prompt"] = agent.role_prompt
            result.append(item)
        return result
