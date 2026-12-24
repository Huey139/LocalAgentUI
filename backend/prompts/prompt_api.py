"""HTTP API for the Prompt Management page (system / role / process prompts)."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse

from . import prompt_store
from ..core import generation_profiles
from ..core.language import pick

router = APIRouter(prefix="/api/v1", tags=["Prompts"])
_ROLE_DIR = Path(__file__).resolve().parent / "roles"


def _registry():
    from ..agents import AgentRegistry
    from ..agent_config_paths import get_specialist_agents_path
    return AgentRegistry(config_path=get_specialist_agents_path())


def _role_defaults() -> list[dict[str, Any]]:
    """Specialists with their DEFAULT role text (file for built-ins, creation text for custom Agents)."""
    registry = _registry()
    custom = (registry._read_config().get("__custom_agents__") or {})
    items = []
    for agent in registry.list_agents():
        agent_id = agent["agent_id"]
        path = _ROLE_DIR / f"{agent_id}.md"
        if path.is_file():
            default, file = path.read_text(encoding="utf-8").strip(), f"roles/{agent_id}.md"
        else:
            default, file = str((custom.get(agent_id) or {}).get("role_prompt") or "").strip(), ""
        items.append({"agent_id": agent_id, "display_name": agent.get("display_name") or agent_id, "default": default, "file": file})
    return items


prompt_store.set_role_provider(_role_defaults)


def _estimate_tokens(text: str) -> int:
    from ..context.conversation_manager import estimate_tokens
    return int(estimate_tokens(text))


def _context_budget() -> dict[str, int]:
    """The same numbers the chat page shows: total num_ctx and the input budget.

    Prompts compete for the input budget (Settings → application budget), not for
    the whole num_ctx, part of which is reserved for the model's answer.
    """
    try:
        from ..main import _get_model_runtime_config, _main_agent_config
        # V2.22.12.1: the Main Agent's model, as on the chat page (it was a fixed qwen3.5:4b).
        config = _get_model_runtime_config(_main_agent_config()["model"])
        num_ctx = int(config.get("num_ctx") or 0)
        budget = int(config.get("application_budget_tokens") or 0) or max(0, num_ctx - int(config.get("output_reserve_tokens") or 0))
        return {"num_ctx": num_ctx, "input_budget": min(budget, num_ctx) if num_ctx else budget}
    except Exception:
        return {"num_ctx": 0, "input_budget": 0}


def _not_found(prompt_id: str) -> HTTPException:
    return HTTPException(404, f"Unknown prompt: {prompt_id}")


@router.get("/prompts")
def list_prompts() -> dict[str, Any]:
    items = prompt_store.list_prompts()
    return {
        "items": items,
        "levels": prompt_store.level_titles(),
        "default_changed": [item["id"] for item in items if item["default_changed"]],
        "generation": generation_profiles.describe(),
    }


@router.get("/prompts/{prompt_id}")
def get_prompt(prompt_id: str) -> dict[str, Any]:
    try:
        return prompt_store.detail(prompt_id)
    except KeyError:
        raise _not_found(prompt_id)


@router.post("/prompts/{prompt_id}/validate")
def validate_prompt(prompt_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        content = str(payload.get("content") or "")
        default = prompt_store.default_text(prompt_id)
        return {"problems": prompt_store.validate(prompt_id, content), "chars": len(content),
                "tokens": _estimate_tokens(content), "default_tokens": _estimate_tokens(default),
                "diff_from_default": prompt_store.diff(default, content, pick("默认", "default"), pick("你的版本", "your version"))}
    except KeyError:
        raise _not_found(prompt_id)


@router.post("/prompts/{prompt_id}/versions")
def save_prompt(prompt_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        return prompt_store.save_version(prompt_id, str(payload.get("content") or ""), str(payload.get("note") or ""))
    except KeyError:
        raise _not_found(prompt_id)
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.post("/prompts/{prompt_id}/activate")
def activate_prompt(prompt_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        return prompt_store.activate(prompt_id, payload.get("version_id") or None)
    except KeyError:
        raise _not_found(prompt_id)
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.post("/prompts/{prompt_id}/restore-default")
def restore_default(prompt_id: str) -> dict[str, Any]:
    try:
        return prompt_store.activate(prompt_id, None)
    except KeyError:
        raise _not_found(prompt_id)


@router.post("/prompts/{prompt_id}/use-legacy")
def use_legacy_default(prompt_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    release = str(payload.get("release") or "")
    legacy = next((item for item in prompt_store.legacy_defaults(prompt_id) if item["release"] == release), None)
    if not legacy:
        raise HTTPException(404, f"No V{release} default for {prompt_id}")
    try:
        return prompt_store.save_version(prompt_id, legacy["content"], f"使用 V{release} 的旧版默认")
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.get("/prompts/{prompt_id}/diff")
def diff_prompt(prompt_id: str, base: str = "default", target: str = "effective") -> dict[str, Any]:
    """Compare two texts of one prompt: default, effective, a version id or legacy:<release>."""
    try:
        info = prompt_store.detail(prompt_id)
    except KeyError:
        raise _not_found(prompt_id)

    def resolve(ref: str) -> tuple[str, str]:
        if ref == "default":
            return pick("当前默认", "current default"), info["default"]
        if ref == "effective":
            return pick("正在使用", "in use"), info["effective"]
        if ref.startswith("legacy:"):
            item = next((x for x in info["legacy_defaults"] if x["release"] == ref[7:]), None)
            if item:
                return pick(f"V{item['release']} 旧版默认", f"V{item['release']} default (older)"), item["content"]
        version = next((x for x in info["history"] if x["id"] == ref), None)
        if version:
            return pick(f"版本 {version['version']}", f"version {version['version']}"), version["content"]
        raise HTTPException(404, f"Unknown reference {ref}")

    (base_label, base_text), (target_label, target_text) = resolve(base), resolve(target)
    return {"base": base_label, "target": target_label, "diff": prompt_store.diff(base_text, target_text, base_label, target_label)}


@router.get("/prompts-export")
def export_prompts() -> JSONResponse:
    return JSONResponse(prompt_store.export_overrides(),
                        headers={"Content-Disposition": 'attachment; filename="localagentui-prompts.json"'})


@router.post("/prompts-import")
def import_prompts(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        return prompt_store.import_overrides(payload)
    except ValueError as exc:
        raise HTTPException(422, str(exc))


def _previews(project_id: str | None = None) -> list[dict[str, Any]]:
    """The assembled system prompts as the model receives them (static parts)."""
    from .prompt_manager import assemble_main_agent_prompt, assemble_runtime_prompt
    sample = {"mode": "project", "reason": "(预览)", "project_root": "(项目目录)", "read_access": "enabled", "write_access": "enabled"}
    main = (assemble_main_agent_prompt(project_id=project_id, user_request="(用户消息)")
            + "\n\n" + prompt_store.get("process.main_capabilities")
            + "\n\n" + prompt_store.get("process.main_evidence")
            + "\n" + prompt_store.get("process.main_routing", **sample))
    planning = (assemble_runtime_prompt(agent_id="main_agent", project_id=project_id, compact_task_planning=True,
                                        current_instruction="(规划指令)")
                + "\n\n" + prompt_store.get("process.planning_truth") + "\n\n" + prompt_store.get("process.planning_rules"))
    items = [{"key": "main_agent", "title": pick("Main Agent 普通对话", "Main Agent chat"), "text": main},
             {"key": "planning", "title": pick("Main Agent 任务规划", "Main Agent planning"), "text": planning}]
    registry = _registry()
    for agent in registry.list_agents():
        definition = registry.get(agent["agent_id"])
        if definition is None:
            continue
        instruction = (prompt_store.get("process.qa_review") + "\n\n{...QA 上下文...}") if agent["agent_id"] == "qa_agent" else "(任务说明)"
        text = assemble_runtime_prompt(agent_id=agent["agent_id"], agent_role_prompt=definition.role_prompt, project_id=project_id,
                                       compact_specialist=True, current_instruction=instruction)
        items.append({"key": agent["agent_id"], "title": agent.get("display_name") or agent["agent_id"], "text": text})
    for item in items:
        item["chars"], item["tokens"] = len(item["text"]), _estimate_tokens(item["text"])
    return items


@router.get("/prompts-preview")
def preview(key: str = "main_agent", project_id: str | None = None) -> dict[str, Any]:
    items = _previews(project_id or None)
    found = next((item for item in items if item["key"] == key), None)
    if not found:
        raise HTTPException(404, f"Unknown preview {key}")
    budget = _context_budget()
    return {**found, "available": [{"key": item["key"], "title": item["title"]} for item in items],
            "context_window": budget["input_budget"], "num_ctx": budget["num_ctx"]}


@router.post("/prompts-check")
def check_prompts() -> dict[str, Any]:
    """Validate every effective prompt and measure the assembled prompts.

    This catches broken structure (missing tool names, JSON keys, placeholders)
    and prompts that crowd out the context window. Whether a wording change makes
    the model behave better can only be seen in a real project run.
    """
    problems = []
    for item in prompt_store.list_prompts():
        for problem in prompt_store.validate(item["id"], prompt_store.get(item["id"])):
            problems.append({"prompt_id": item["id"], "title": item["title"], "problem": problem})
    budget = _context_budget()
    window = budget["input_budget"]
    sizes = []
    for item in _previews():
        share = item["tokens"] / window if window else 0
        sizes.append({"key": item["key"], "title": item["title"], "tokens": item["tokens"], "share_of_context": round(share, 3)})
        if share > 0.35:
            problems.append({"prompt_id": item["key"], "title": item["title"],
                             "problem": pick(f"拼好的 prompt 约 {item['tokens']} tokens，占输入预算 {share:.0%}，留给对话和工具结果的空间偏少。", f"The assembled prompt is about {item['tokens']} tokens, {share:.0%} of the input budget, leaving little room for the chat and tool results.")})
    customized = [item for item in prompt_store.list_prompts() if item["customized"]]
    return {"ok": not problems, "problems": problems, "sizes": sizes, "context_window": window, "num_ctx": budget["num_ctx"],
            "customized": [item["id"] for item in customized]}


@router.get("/generation-settings")
def generation_settings() -> dict[str, Any]:
    return generation_profiles.describe()
