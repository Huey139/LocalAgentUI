"""Canonical filesystem locations for Agent runtime configuration.

All Agent-facing modules must resolve the same workspace and state directory
through this module. This prevents the UI, team planner and task dispatcher
from silently reading different Agent registries.
"""
from __future__ import annotations

import os
from pathlib import Path


def get_agent_workspace() -> Path:
    configured = os.getenv("AGENT_WORKSPACE")
    return Path(configured).expanduser().resolve() if configured else (Path.home() / "AgentWorkspace").resolve()


def get_agent_state_dir() -> Path:
    return get_agent_workspace() / ".agent_state"


def get_specialist_agents_path() -> Path:
    return get_agent_state_dir() / "specialist_agents.json"


def get_main_agent_config_path() -> Path:
    return get_agent_state_dir() / "main_agent_config.json"


def get_tool_registry_path() -> Path:
    return get_agent_state_dir() / "tools.json"
