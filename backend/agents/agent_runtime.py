from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from ..prompts.prompt_manager import assemble_runtime_prompt
from ..context.context_manager import build_session_context, build_task_context
from ..database import connect, now_iso
from ..context.runtime_environment import build_runtime_environment
from ..tools.tool_manager import ToolManager
from ..tools.sqlite_operations import register_sqlite_operation_tools
from ..tools.tool_registry import ToolRegistry
from ..tools.file_management_tools import WorkspaceFileManager, register_file_tools
from ..tools.excel_tools import register_excel_tools, _safe_project_dir
from ..tools.python_tools import register_python_tools
from ..capability_catalog import resolve_agent_tool_permissions
from ..core.ollama_native import ollama_native_chat
from .agent_registry import AgentDefinition
from ..agent_config_paths import get_agent_workspace


@dataclass
class AgentExecutionResult:
    success: bool
    agent_id: str
    content: str = ""
    model: str = ""
    error: str | None = None
    project_id: str | None = None
    task_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "agent_id": self.agent_id,
            "content": self.content,
            "model": self.model,
            "error": self.error,
            "project_id": self.project_id,
            "task_id": self.task_id,
        }


NUDGE_NO_TOOL_CALL = (
    "你还没有调用任何工具。不要写方案或计划。现在立即调用工具完成任务、生成交付文件，"
    "完成后用一句话列出生成的文件名。"
)
NUDGE_EMPTY_FINAL = (
    "你的回复是空的。不要再调用工具，现在根据已经得到的工具结果直接给出最终回答。"
)
NUDGE_QA_EMPTY_FINAL = (
    "你的回复是空的。不要再调用工具。根据已经得到的检查结果，现在只返回一个 JSON 对象："
    '{"decision": "pass|fail|blocked", "summary": "...", "findings": [], "evidence": []}。'
)
NUDGE_QA_NO_TOOL_CALL = (
    "你还没有调用任何工具检查文件。先用工具实际检查交付物，再只返回 JSON 结论。"
)


def _specialist_tool_round_limit() -> int:
    """Bound Specialist tool-call turns while allowing multi-step file workflows."""
    try:
        configured = int(os.getenv("LOCAL_AGENT_SPECIALIST_MAX_TOOL_ROUNDS", "12"))
    except (TypeError, ValueError):
        configured = 12
    return max(4, min(configured, 24))


class AgentRuntime:
    """Executes a Specialist with bounded tool access and the shared P0-P6 prompt builder."""

    def __init__(self, base_url: str, default_model: str, timeout_seconds: float = 180.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.default_model = default_model
        self.timeout_seconds = timeout_seconds

    def _tool_manager(self, agent: AgentDefinition, project_id: str | None = None, *, project_task: bool = False) -> ToolManager:
        manager = ToolManager()
        permissions = resolve_agent_tool_permissions(agent.capabilities, agent.allowed_tools, agent.denied_tools)
        effective_tools = set(permissions["effective_tools"])
        # Read-only access remains a platform default. Mutating tools are granted
        # only by an assigned Capability or an explicit direct Tool permission.
        denied_tools = set(agent.denied_tools)
        # D3: a Project Task works on files only. The application database is
        # not task input, so sqlite tools are not offered inside a Project Task.
        if not project_task:
            register_sqlite_operation_tools(
                manager,
                allow_modify="sqlite_modify" in effective_tools,
                allow_query="sqlite_query" not in denied_tools,
            )

        workspace = get_agent_workspace()
        state_dir = workspace / ".agent_state"
        settings_path = state_dir / "project_permissions.json"
        project_root = Path(__file__).resolve().parents[2]
        read_enabled, write_enabled = True, True
        try:
            settings = json.loads(settings_path.read_text(encoding="utf-8"))
            project_root = Path(settings.get("project_root") or project_root).expanduser().resolve()
            read_enabled = bool(settings.get("read_enabled", True))
            write_enabled = bool(settings.get("write_enabled", True)) and read_enabled
        except (OSError, json.JSONDecodeError, TypeError):
            pass
        root_aliases: tuple[str, ...] = ()
        if project_task and project_id:
            # D3: inside a Project Task the file tools see only this Project's
            # artifacts directory, not the repository root.
            project_root = _safe_project_dir(workspace, project_id)
            # Other tools report paths like "workspaces/<pid>/artifacts/x.xlsx";
            # accept those (and "artifacts/x.xlsx") as names inside this root.
            root_aliases = (f"workspaces/{project_id}/artifacts", "artifacts")
        if read_enabled:
            file_manager = WorkspaceFileManager(project_root, state_dir, root_aliases=root_aliases)
            allow_file_write = write_enabled and "workspace_modify" in effective_tools
            allow_file_read = not ({"workspace_list", "workspace_read"} & denied_tools)
            register_file_tools(manager, file_manager, allow_write=allow_file_write, allow_read=allow_file_read, allow_delete=False)

        if "excel_create_workbook" in effective_tools or "excel_inspect_workbook" in effective_tools:
            register_excel_tools(
                manager, workspace, project_id,
                allow_create="excel_create_workbook" in effective_tools,
                allow_inspect="excel_inspect_workbook" in effective_tools,
            )

        if "python_run" in effective_tools:
            register_python_tools(manager, workspace, project_id)

        registry = ToolRegistry(state_dir / "tools.json")
        allowed = effective_tools
        for item in registry.list_tools():
            if not item.get("enabled") or item.get("function_name") not in allowed:
                continue
            schema = {
                "type": "function",
                "function": {
                    "name": item["function_name"],
                    "description": item["description"],
                    "parameters": {
                        "type": "object",
                        "properties": item.get("parameters", {}),
                        "required": item.get("required", []),
                        "additionalProperties": False,
                    },
                },
            }
            async def handler(args: dict[str, Any], tool=item, tool_registry=registry):
                return await tool_registry.execute(tool, args)
            manager.register_schema(schema, handler)
        return manager

    @staticmethod
    def _parse_arguments(raw: Any) -> dict[str, Any]:
        if isinstance(raw, dict):
            return raw
        if isinstance(raw, str):
            try:
                value = json.loads(raw)
                return value if isinstance(value, dict) else {}
            except json.JSONDecodeError:
                return {}
        return {}

    @staticmethod
    def _is_unexecuted_tool_request(content: str) -> bool:
        candidate = str(content or "").strip()
        parsed = None
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", candidate, re.DOTALL | re.IGNORECASE)
            if fenced:
                try:
                    parsed = json.loads(fenced.group(1))
                except json.JSONDecodeError:
                    parsed = None
        return isinstance(parsed, dict) and (
            (isinstance(parsed.get("name"), str) and "arguments" in parsed)
            or (isinstance(parsed.get("tool"), str) and "arguments" in parsed)
            or ("function" in parsed and "arguments" in parsed)
        )

    @staticmethod
    def _persist_task_messages(execution_job_id: str, messages: list[dict[str, Any]]) -> None:
        """Persist only this Task's own model transcript; no Project Chat history is read."""
        stamp = now_iso()
        with connect() as conn:
            conn.execute("DELETE FROM sys_task_execution_messages WHERE execution_job_id=?", (execution_job_id,))
            for index, message in enumerate(messages):
                role = str(message.get("role") or "user")
                if role not in {"system", "user", "assistant", "tool"}:
                    role = "user"
                tool_calls = message.get("tool_calls")
                metadata = {key: value for key, value in message.items() if key not in {"role", "content", "tool_calls"}}
                conn.execute(
                    "INSERT INTO sys_task_execution_messages(id,execution_job_id,sequence_no,role,content,tool_call_json,metadata_json,created_at) VALUES(?,?,?,?,?,?,?,?)",
                    (__import__("uuid").uuid4().hex, execution_job_id, index, role,
                     str(message.get("content") or ""),
                     json.dumps(tool_calls, ensure_ascii=False, default=str) if tool_calls is not None else None,
                     json.dumps(metadata, ensure_ascii=False, default=str), stamp),
                )

    async def execute(
        self,
        agent: AgentDefinition,
        task: str,
        context: str = "",
        model: str | None = None,
        *,
        project_id: str | None = None,
        conversation_id: str | None = None,
        task_id: str | None = None,
        execution_job_id: str | None = None,
        context_id: str | None = None,
    ) -> AgentExecutionResult:
        selected_model = model or self.default_model
        try:
            permissions = resolve_agent_tool_permissions(agent.capabilities, agent.allowed_tools, agent.denied_tools)
            effective_tools = set(permissions["effective_tools"])
            project_task = bool(project_id and execution_job_id)
            tool_manager = self._tool_manager(agent, project_id, project_task=project_task)
            workspace = get_agent_workspace()
            state_dir = workspace / ".agent_state"
            settings_path = state_dir / "project_permissions.json"
            authorised_root = Path(__file__).resolve().parents[2]
            read_enabled, write_enabled = True, True
            try:
                settings = json.loads(settings_path.read_text(encoding="utf-8"))
                authorised_root = Path(settings.get("project_root") or authorised_root).expanduser().resolve()
                read_enabled = bool(settings.get("read_enabled", True))
                write_enabled = bool(settings.get("write_enabled", True)) and read_enabled
            except (OSError, json.JSONDecodeError, TypeError):
                pass
            runtime_environment = build_runtime_environment(
                agent_id=agent.agent_id,
                model=selected_model,
                available_tools=tool_manager.names(),
                allowed_tools=tool_manager.names(),
                workspace_root=workspace,
                project_root=authorised_root,
                read_enabled=read_enabled,
                write_enabled=write_enabled and "workspace_modify" in effective_tools,
                ollama_base_url=self.base_url,
            )
            system_prompt = assemble_runtime_prompt(
                agent_id=agent.agent_id,
                agent_role_prompt=agent.role_prompt,
                project_id=project_id,
                session_context=build_session_context(
                    # A Project Task gets its own session identity. Never reuse
                    # the user's Project Chat ID as a Specialist conversation.
                    conversation_id=(f"task-execution:{execution_job_id}" if execution_job_id else "specialist-dispatch"),
                    session_id=(f"task-execution:{execution_job_id}" if execution_job_id else "specialist-dispatch"),
                    project_id=project_id,
                    model=selected_model,
                    task_id=task_id,
                    context_id=context_id,
                    execution_job_id=execution_job_id,
                ),
                runtime_environment=runtime_environment,
                task_context=build_task_context(
                    task_id=task_id,
                    task_description="",
                    supplied_context=context,
                ),
                current_instruction=None,
                compact_specialist=project_task,
            )
            messages: list[dict[str, Any]] = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": "# P6 — Main Agent Task Instruction\n" + task.strip()},
            ]
            if execution_job_id:
                self._persist_task_messages(execution_job_id, messages)
            # All Specialist model calls must use the same per-model Runtime Profile
            # as Main Agent. Import lazily to avoid the main app/router import cycle.
            from ..main import _ensure_ollama_model_runtime, _get_model_runtime_config
            runtime = await _ensure_ollama_model_runtime(selected_model)
            runtime_profile = _get_model_runtime_config(selected_model)
            if runtime.get("status") != "applied":
                raise RuntimeError(
                    f"Specialist model runtime configuration was not applied for {selected_model}: "
                    f"{runtime.get('detail') or runtime.get('status')}"
                )

            async with httpx.AsyncClient(timeout=httpx.Timeout(self.timeout_seconds, connect=10.0)) as client:
                max_tool_rounds = _specialist_tool_round_limit()
                tool_calls_made = 0
                nudged = False
                empty_nudged = False
                for _ in range(max_tool_rounds):
                    body: dict[str, Any] = {"model": selected_model, "messages": messages, "stream": False}
                    schemas = tool_manager.schemas()
                    if schemas:
                        body["tools"] = schemas
                    payload = await ollama_native_chat(
                        client, self.base_url, body,
                        num_ctx=int(runtime_profile["num_ctx"]),
                    )
                    # The native request explicitly carries num_ctx. Do not
                    # treat an Ollama runner unload after completion as mismatch.
                    from ..main import _verify_post_inference_runtime_context
                    await _verify_post_inference_runtime_context(
                        selected_model, int(runtime_profile["num_ctx"]), "specialist_inference"
                    )
                    choices = payload.get("choices") if isinstance(payload, dict) else None
                    message = choices[0].get("message", {}) if isinstance(choices, list) and choices else {}
                    if not isinstance(message, dict):
                        raise ValueError("Specialist model returned an invalid message.")
                    calls = message.get("tool_calls") or []
                    if not calls:
                        content = message.get("content")
                        if not isinstance(content, str) or not content.strip():
                            # Small models sometimes end a tool loop with an empty
                            # message (all output went to hidden thinking). Ask once
                            # for the final answer instead of failing the whole job.
                            if execution_job_id and not empty_nudged:
                                empty_nudged = True
                                messages.append({"role": "user", "content": NUDGE_QA_EMPTY_FINAL if agent.agent_id == "qa_agent" else NUDGE_EMPTY_FINAL})
                                self._persist_task_messages(execution_job_id, messages)
                                continue
                            return AgentExecutionResult(False, agent.agent_id, model=selected_model, error="Specialist model returned an empty response.", project_id=project_id, task_id=task_id)
                        # A JSON-shaped tool request in message.content is not a
                        # native tool call. Never report it as successful execution.
                        candidate = content.strip()
                        if self._is_unexecuted_tool_request(candidate):
                            return AgentExecutionResult(
                                False, agent.agent_id, content=candidate[:2000], model=selected_model,
                                error="Specialist returned a tool-call-shaped JSON object as ordinary content. No tool was executed; native tool_calls are required.",
                                project_id=project_id, task_id=task_id,
                            )
                        # B: a Specialist that answers with a plan/description and
                        # never touches a tool has not done the work. Push it once.
                        if schemas and execution_job_id and tool_calls_made == 0 and not nudged:
                            messages.append({"role": "assistant", "content": candidate})
                            messages.append({"role": "user", "content": NUDGE_QA_NO_TOOL_CALL if agent.agent_id == "qa_agent" else NUDGE_NO_TOOL_CALL})
                            nudged = True
                            if execution_job_id:
                                self._persist_task_messages(execution_job_id, messages)
                            continue
                        if execution_job_id:
                            messages.append({"role": "assistant", "content": content.strip()})
                            self._persist_task_messages(execution_job_id, messages)
                        return AgentExecutionResult(True, agent.agent_id, content.strip(), selected_model, project_id=project_id, task_id=task_id)
                    messages.append({"role": "assistant", "content": message.get("content") or "", "tool_calls": calls})
                    if execution_job_id:
                        self._persist_task_messages(execution_job_id, messages)
                    for call in calls:
                        tool_calls_made += 1
                        function = call.get("function", {}) if isinstance(call, dict) else {}
                        name = function.get("name", "")
                        arguments = self._parse_arguments(function.get("arguments", {}))
                        result = await tool_manager.execute_async(name, arguments)
                        messages.append({"role": "tool", "tool_call_id": call.get("id", ""), "content": result})
                        if execution_job_id:
                            self._persist_task_messages(execution_job_id, messages)
                return AgentExecutionResult(False, agent.agent_id, model=selected_model, error=f"Specialist reached the configured {max_tool_rounds}-round tool-call limit without a final answer.", project_id=project_id, task_id=task_id)
        except (httpx.HTTPError, ValueError, KeyError, TypeError, RuntimeError, OSError) as exc:
            return AgentExecutionResult(
                False, agent.agent_id, model=selected_model,
                error=f"{type(exc).__name__}: {exc}",
                project_id=project_id, task_id=task_id,
            )
