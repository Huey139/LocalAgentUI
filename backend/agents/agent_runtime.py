from __future__ import annotations

import json
import logging
import os
import re
import itertools
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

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
from ..tools.database_export_tools import register_database_export_tools
from ..capability_catalog import resolve_agent_tool_permissions
from ..core.ollama_native import ollama_native_chat
from ..core.generation_profiles import apply_step, step_thinking
from .agent_registry import AgentDefinition
from .progress import ProgressTracker
from ..agent_config_paths import get_agent_workspace

logger = logging.getLogger(__name__)


@dataclass
class AgentExecutionResult:
    success: bool
    agent_id: str
    content: str = ""
    model: str = ""
    error: str | None = None
    project_id: str | None = None
    task_id: str | None = None
    progress: dict[str, Any] | None = None
    failure_kind: str | None = None

    def as_dict(self) -> dict[str, Any]:
        data = {
            "success": self.success,
            "agent_id": self.agent_id,
            "content": self.content,
            "model": self.model,
            "error": self.error,
            "project_id": self.project_id,
            "task_id": self.task_id,
        }
        if self.progress is not None:
            data["progress"] = self.progress
        if self.failure_kind:
            data["failure_kind"] = self.failure_kind
        return data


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


NUDGE_QA_FINAL_VERDICT = (
    "检查轮数已用完，不能再调用工具。根据上面已经查到的证据，现在只返回一个 JSON 对象："
    '{"decision": "pass|fail|blocked", "summary": "...", "findings": [], "evidence": []}。'
    "证据已经显示有不符合要求的地方就用 fail，并把问题写进 findings；"
    "所有要求都已查实符合才用 pass；只有关键要求完全没查到时才用 blocked。"
)


def _qa_tool_round_limit() -> int:
    """QA inspects, it does not build: fewer rounds, then a forced verdict."""
    try:
        configured = int(os.getenv("LOCAL_AGENT_QA_MAX_TOOL_ROUNDS", "8"))
    except (TypeError, ValueError):
        configured = 8
    return max(3, min(configured, 24))


def _qa_time_budget_seconds() -> int:
    try:
        configured = int(os.getenv("LOCAL_AGENT_QA_TIME_BUDGET_SECONDS", "600"))
    except (TypeError, ValueError):
        configured = 600
    return max(120, configured)


def _specialist_tool_round_limit() -> int:
    """Bound Specialist tool-call turns while allowing multi-step file workflows."""
    try:
        configured = int(os.getenv("LOCAL_AGENT_SPECIALIST_MAX_TOOL_ROUNDS", "12"))
    except (TypeError, ValueError):
        configured = 12
    return max(4, min(configured, 24))


SPECIALIST_TOOL_RESULT_MAX_CHARS = 8000


def _cap_tool_result(result: str) -> str:
    """Keep one tool result from flooding a small model's context.

    A single sqlite_master dump was ~48k characters; every later round then took
    minutes of prompt processing. The full result is never needed verbatim.
    """
    text = str(result or "")
    try:
        limit = int(os.getenv("LOCAL_AGENT_SPECIALIST_TOOL_RESULT_MAX_CHARS", str(SPECIALIST_TOOL_RESULT_MAX_CHARS)))
    except ValueError:
        limit = SPECIALIST_TOOL_RESULT_MAX_CHARS
    if len(text) <= limit:
        return text
    return (text[:limit] + f"\n…[truncated: {len(text) - limit} more characters. Narrow the query "
            "(fewer columns/rows) or use a tool that writes the full result to a file.]")


SPECIALIST_FULL_TOOL_ROUNDS = 2
_OLD_ARGUMENT_MAX_CHARS = 300
_OLD_RESULT_MAX_CHARS = 600


def _shorten_old_arguments(arguments: Any) -> Any:
    """Replace long argument values (whole scripts, file bodies) with a marker."""
    if isinstance(arguments, str):
        try:
            parsed = json.loads(arguments)
        except (TypeError, ValueError):
            return arguments if len(arguments) <= _OLD_ARGUMENT_MAX_CHARS else f"[earlier argument omitted: {len(arguments)} chars]"
        return json.dumps(_shorten_old_arguments(parsed), ensure_ascii=False)
    if isinstance(arguments, dict):
        shortened = {}
        for key, value in arguments.items():
            if isinstance(value, str) and len(value) > _OLD_ARGUMENT_MAX_CHARS:
                shortened[key] = f"[earlier version omitted: {len(value)} chars; see the latest call]"
            else:
                shortened[key] = value
        return shortened
    return arguments


def _compact_tool_history(messages: list[dict[str, Any]], keep_rounds: int = SPECIALIST_FULL_TOOL_ROUNDS) -> list[dict[str, Any]]:
    """Model-facing copy of a Specialist transcript with old tool rounds shortened.

    Every round used to resend every earlier script (~4k chars each) and its
    output, so a rework loop grew from 10k to 48k characters and single calls
    took 5-10 minutes until one timed out. Only the latest rounds are needed
    verbatim; older ones keep their tool names, arguments' keys and a result
    excerpt. The persisted transcript is not changed.
    """
    tool_round_indexes = [i for i, m in enumerate(messages) if m.get("role") == "assistant" and m.get("tool_calls")]
    if len(tool_round_indexes) <= keep_rounds:
        return messages
    cutoff = tool_round_indexes[-keep_rounds]
    compacted: list[dict[str, Any]] = []
    for index, message in enumerate(messages):
        if index >= cutoff:
            compacted.append(message)
            continue
        if message.get("role") == "assistant" and message.get("tool_calls"):
            calls = []
            for call in message.get("tool_calls") or []:
                if not isinstance(call, dict):
                    calls.append(call)
                    continue
                function = dict(call.get("function") or {})
                function["arguments"] = _shorten_old_arguments(function.get("arguments", {}))
                calls.append({**call, "function": function})
            compacted.append({**message, "tool_calls": calls})
        elif message.get("role") == "tool":
            content = str(message.get("content") or "")
            if len(content) > _OLD_RESULT_MAX_CHARS:
                content = content[:_OLD_RESULT_MAX_CHARS] + f"…[earlier result shortened: {len(content) - _OLD_RESULT_MAX_CHARS} more chars]"
            compacted.append({**message, "content": content})
        else:
            compacted.append(message)
    return compacted


class DeliverableGuard:
    """Keep other Tasks' finished deliverables unchanged while this Task runs.

    In one run the Excel Task's rework overwrote cleaning_log.md, the first
    Task's deliverable, and nobody noticed. Files listed as deliverables of
    other Tasks that are completed or awaiting QA are snapshotted; after every
    tool call a changed or deleted one is restored and the tool result says so.
    """

    MAX_BYTES = 20 * 1024 * 1024

    def __init__(self, artifacts_dir: Path, owners: dict[str, str]) -> None:
        self.artifacts_dir = artifacts_dir
        self.owners = owners
        self.snapshots: dict[str, bytes] = {}
        total = 0
        for name in owners:
            path = artifacts_dir / name
            if path.is_file():
                data = path.read_bytes()
                total += len(data)
                if total > self.MAX_BYTES:
                    break
                self.snapshots[name] = data

    @classmethod
    def for_task(cls, project_id: str | None, task_id: str | None) -> "DeliverableGuard | None":
        if not project_id or not task_id:
            return None
        try:
            with connect() as conn:
                rows = conn.execute(
                    "SELECT name,deliverables_json FROM sys_tasks WHERE project_id=? AND id!=? "
                    "AND status IN ('completed','under_review')",
                    (project_id, task_id),
                ).fetchall()
                own_row = conn.execute("SELECT deliverables_json FROM sys_tasks WHERE id=?", (task_id,)).fetchone()
        except Exception:
            return None
        own = set()
        try:
            own = {Path(str(item)).name for item in json.loads((own_row["deliverables_json"] if own_row else None) or "[]")}
        except (TypeError, ValueError):
            pass
        owners: dict[str, str] = {}
        for row in rows:
            try:
                names = json.loads(row["deliverables_json"] or "[]")
            except (TypeError, ValueError):
                continue
            for item in names:
                name = Path(str(item)).name
                if name and name not in own:
                    owners.setdefault(name, str(row["name"]))
        if not owners:
            return None
        artifacts_dir = get_agent_workspace() / "workspaces" / project_id / "artifacts"
        guard = cls(artifacts_dir, owners)
        return guard if guard.snapshots else None

    def restore_changes(self) -> list[str]:
        restored = []
        for name, data in self.snapshots.items():
            path = self.artifacts_dir / name
            try:
                current = path.read_bytes() if path.is_file() else None
            except OSError:
                current = None
            if current != data:
                try:
                    path.write_bytes(data)
                    restored.append(name)
                except OSError:
                    continue
        return restored

    def note(self, restored: list[str]) -> str:
        items = ", ".join(f"{name} (deliverable of the finished task '{self.owners.get(name, '?')}')" for name in restored)
        return (f"\n\n[SYSTEM] Restored {items}: files of other finished tasks are read-only for this task. "
                "Write your own deliverables under their own names instead.")


def _next_attempt_hint(project_id: str | None, task_id: str | None, tool_names: Iterable[str] | None = None) -> str:
    """What the next attempt should do, naming only tools this Agent has in this scope (V2.22.9.0: a Chat
    delegation without python_run was told to "write one complete python_run script")."""
    names = set(tool_names) if tool_names is not None else {"python_run", "python_patch_run"}
    from ..tools.python_tools import load_saved_script
    saved = load_saved_script(get_agent_workspace(), project_id, task_id) if project_id and task_id else None
    if saved and "python_patch_run" in names:
        return ("Next attempt: the last script is saved; fix it with python_patch_run (only the failing lines), "
                "check its output once, then answer.")
    if "python_run" in names:
        return "Next attempt: write the deliverables in one complete python_run script, check its output once, then answer."
    if "export_file" in names:
        return "Next attempt: write the complete content once and save it with one export_file call per file, then answer."
    return "Next attempt: answer with what you found; this Agent has no tool that writes files here."


# Tools that exist only inside a Project (their register functions return without a project_id).
PROJECT_ONLY_TOOLS = frozenset({"excel_create_workbook", "excel_inspect_workbook", "python_run"})


def tools_in_scope(agent_id: str, effective_tools: Iterable[str], *, has_project: bool) -> list[str]:
    """The tools a Specialist really gets when delegated from this Chat. The delegate schema used to list
    the configured tools, so the Main Agent sent an Excel job to a Specialist that had no Excel tool here."""
    tools = set(effective_tools)
    if not has_project:
        tools -= PROJECT_ONLY_TOOLS
    if agent_id == "qa_agent":
        tools.discard("export_file")
    return sorted(tools)


def _specialist_time_budget_seconds() -> int:
    """Wall-clock budget for one Specialist attempt (all of its model rounds)."""
    try:
        configured = int(os.getenv("LOCAL_AGENT_SPECIALIST_TASK_BUDGET_SECONDS", "1800"))
    except (TypeError, ValueError):
        configured = 1800
    return max(120, configured)


# V2.22.1.0: budgets follow the Task's size. "medium" is the configured default; a small
# Task gets two thirds of it, a large one one and a half times. One continuation from a
# checkpoint adds half again, and only while the work is still moving.
EFFORT_SCALE = {"small": 2 / 3, "medium": 1.0, "large": 1.5}
CONTINUATION_SHARE = 0.5


def _task_effort(task_id: str | None) -> str:
    if not task_id:
        return "medium"
    try:
        with connect() as conn:
            row = conn.execute("SELECT spec_json FROM sys_tasks WHERE id=?", (task_id,)).fetchone()
        spec = json.loads(row["spec_json"] or "{}") if row else {}
    except Exception:
        return "medium"
    effort = str((spec or {}).get("effort") or "medium").lower()
    return effort if effort in EFFORT_SCALE else "medium"


def specialist_budget(task_id: str | None) -> tuple[int, int, str]:
    """(tool rounds, seconds, effort) for one Specialist attempt."""
    effort = _task_effort(task_id)
    scale = EFFORT_SCALE[effort]
    rounds = max(4, min(30, round(_specialist_tool_round_limit() * scale)))
    seconds = max(120, round(_specialist_time_budget_seconds() * scale))
    return rounds, seconds, effort


DATABASE_READ_CAPABILITIES = frozenset({
    "database:read", "database_read", "database_query", "database_analysis", "database_inspection",
    "schema_inspection", "schema_review", "sql_query", "sqlite_query",
})


def _task_declares_database_read(task_id: str | None) -> bool:
    """True when the Task Plan declared that this Task reads the application database."""
    if not task_id:
        return False
    try:
        with connect() as conn:
            row = conn.execute("SELECT required_capabilities_json FROM sys_tasks WHERE id=?", (task_id,)).fetchone()
        declared = set(json.loads(row["required_capabilities_json"] or "[]")) if row else set()
    except Exception:
        return False
    return bool(declared & DATABASE_READ_CAPABILITIES)


class AgentRuntime:
    """Executes a Specialist with bounded tool access and the shared P0-P6 prompt builder."""

    def __init__(self, base_url: str, default_model: str, timeout_seconds: float | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.default_model = default_model
        if timeout_seconds is None:
            # A local model serves one request at a time, so a Specialist call can
            # wait behind a Main Agent or QA call and a model reload. 180 s was too short.
            try:
                timeout_seconds = float(os.getenv("LOCAL_AGENT_SPECIALIST_TIMEOUT_SECONDS", "600"))
            except ValueError:
                timeout_seconds = 600.0
        self.timeout_seconds = max(60.0, timeout_seconds)

    def _tool_manager(self, agent: AgentDefinition, project_id: str | None = None, *, project_task: bool = False,
                      database_read: bool = False, task_id: str | None = None,
                      chat_id: str | None = None) -> ToolManager:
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
        elif database_read and "sqlite_query" in effective_tools and "sqlite_query" not in denied_tools:
            # A Task that explicitly declares a database capability (e.g. "export
            # these tables") may read the application database. Read-only: the
            # sqlite_query authorizer rejects every write.
            register_sqlite_operation_tools(manager, allow_modify=False, allow_query=True)
            # One-call table export, so the Specialist does not page through tables with SQL.
            register_database_export_tools(manager, get_agent_workspace(), project_id)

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
            if allow_file_read and {"ocr_extract_text", "image_describe"} & effective_tools:
                # V2.22.8.0: images and scans, through the OCR capability.
                from ..tools.ocr_tools import register_ocr_tools
                register_ocr_tools(manager, file_manager, model=agent.model, effective_tools=effective_tools)

        if "excel_create_workbook" in effective_tools or "excel_inspect_workbook" in effective_tools:
            register_excel_tools(
                manager, workspace, project_id,
                allow_create="excel_create_workbook" in effective_tools,
                allow_inspect="excel_inspect_workbook" in effective_tools,
            )

        if "python_run" in effective_tools:
            # QA's check scripts are kept apart from the Specialist's saved script.
            script_owner = f"{task_id}-qa" if task_id and agent.agent_id == "qa_agent" else task_id
            register_python_tools(manager, workspace, project_id, script_owner)
            if project_id:
                from ..tools.python_packages import register_request_tool
                register_request_tool(manager, requested_by=agent.display_name)
            if project_id and agent.agent_id != "qa_agent":
                # V2.22.0.1: reports with charts are built by a tool, not hand-written PDF code.
                from ..tools.report_tools import register_report_tools
                register_report_tools(manager, lambda: _safe_project_dir(workspace, project_id))

        # V2.22.10.0: one FileScope per scope says what the Agent may read and where its files go.
        from ..tools import file_access
        fallback = file_manager.resolve if read_enabled else None
        scope = (file_access.project_scope(workspace, project_id, fallback) if project_task and project_id
                 else file_access.chat_scope(chat_id, fallback) if chat_id else None)
        if read_enabled and allow_file_read:
            # Any common file type as text, in parts (Word, Excel, PowerPoint, PDF, images, ZIP listings…).
            from ..tools import attachment_readers
            attachment_readers.register_read_tool(
                manager, scope or file_access.FileScope([], None, file_manager.resolve))

        if "export_file" in effective_tools and agent.agent_id != "qa_agent" and scope is not None:
            # V2.22.9.0: any common file format, in every scope. Inside a Project Task the file goes to the
            # Project's artifacts directory; a Specialist delegated from a Chat writes into that Chat's
            # temporary workspace, where the file gets a Download button. Before, a Chat delegation had no
            # write tool at all (excel_create_workbook and python_run need a Project).
            from ..tools import file_export
            file_export.register_export_tool(manager, scope.sink)

        if {"archive_create", "archive_extract"} & effective_tools and agent.agent_id != "qa_agent" and scope is not None:
            from ..tools import archive_tools
            archive_tools.register_archive_tools(manager, scope)

        if {"image_inspect", "image_convert"} & effective_tools and scope is not None:
            # V2.22.12.0: image files (QA may inspect, never write).
            from ..tools import image_tools
            image_tools.register_image_tools(
                manager, scope, allow_convert="image_convert" in effective_tools and agent.agent_id != "qa_agent")

        if project_task and project_id and task_id and agent.agent_id != "qa_agent":
            # V2.22.0.0: the Specialist can run its Task's contract checks before finishing.
            from ..tools.task_check_tools import register_task_check_tools
            register_task_check_tools(manager, project_id, task_id)

        if "web_search" in effective_tools:
            # effective_tools already excludes it when the group is not ready.
            from ..tools.web_search import register_web_search
            register_web_search(manager)

        registry = ToolRegistry(state_dir / "tools.json")
        allowed = effective_tools
        for item in registry.list_tools():
            if item.get("function_name") not in allowed or ToolRegistry.status(item)[0] != "ready":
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
    def _text_tool_calls(content: str, allowed: set[str]) -> list[dict[str, Any]]:
        """Tool calls a model wrote as text instead of native tool_calls.

        Some models (qwen2.5-coder:3b) write a correct call as a JSON object in
        the message, often in a ```json fence or <tool_call> tags, and Ollama does
        not convert it. Such a call is executed for real, but only when it names a
        tool supplied in this request and its arguments are an object; anything
        else stays plain text. Returns native-shaped calls, or [].
        """
        text = str(content or "").strip()
        # raw_decode from every "{" finds each JSON object in the text: one or several,
        # fenced, in <tool_call> tags or bare, and tolerates junk after an object
        # (qwen2.5-coder:3b wrote two calls on two lines, and once an extra "}").
        decoder = json.JSONDecoder()
        blocks: list[Any] = []
        position = text.find("{")
        while position != -1:
            try:
                parsed, end = decoder.raw_decode(text, position)
            except json.JSONDecodeError:
                position = text.find("{", position + 1)
                continue
            blocks.append(parsed)
            position = text.find("{", end)
        calls: list[dict[str, Any]] = []
        for parsed in blocks:
            if not isinstance(parsed, dict):
                continue
            function = parsed.get("function") if isinstance(parsed.get("function"), dict) else parsed
            name = function.get("name") or parsed.get("tool") or (parsed.get("function") if isinstance(parsed.get("function"), str) else None)
            arguments = function.get("arguments", parsed.get("arguments", parsed.get("parameters")))
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments) if arguments.strip() else {}
                except json.JSONDecodeError:
                    continue
            if not isinstance(name, str) or name not in allowed or not isinstance(arguments, dict):
                continue
            calls.append({"id": f"text-call-{len(calls) + 1}", "type": "function",
                          "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)}})
        return calls

    @staticmethod
    def _broken_text_tool_call(content: str, allowed: set[str]) -> str:
        """Name of a supplied tool the text tries to call with JSON that does not parse, or ""."""
        text = str(content or "")
        if AgentRuntime._text_tool_calls(text, allowed):
            return ""
        match = re.search(r'"(?:name|tool)"\s*:\s*"([A-Za-z0-9_]+)"', text)
        return match.group(1) if match and match.group(1) in allowed and '"arguments"' in text else ""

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
            database_read = project_task and _task_declares_database_read(task_id)
            tool_manager = self._tool_manager(agent, project_id, project_task=project_task, database_read=database_read,
                                              task_id=task_id, chat_id=None if project_task else conversation_id)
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
                is_qa = agent.agent_id == "qa_agent"
                if is_qa:
                    max_tool_rounds, time_budget, effort = _qa_tool_round_limit(), _qa_time_budget_seconds(), "qa"
                elif project_task:
                    max_tool_rounds, time_budget, effort = specialist_budget(task_id)
                else:
                    max_tool_rounds, time_budget, effort = _specialist_tool_round_limit(), _specialist_time_budget_seconds(), "medium"
                # V2.22.1.0: progress decides, the clock is only a ceiling.
                tracker = ProgressTracker.for_project(get_agent_workspace(), project_id) if project_task and not is_qa else None
                continued = False
                base_time_budget = time_budget
                checkpoint_index: int | None = None
                round_limit = max_tool_rounds
                tool_calls_made = 0
                nudged = False
                empty_nudged = False
                broken_nudged = False
                started_at = time.monotonic()
                guard = DeliverableGuard.for_task(project_id, task_id) if project_task and not is_qa else None

                async def forced_qa_verdict() -> AgentExecutionResult | None:
                    """QA ran out of rounds/time: ask once, without tools, for a verdict
                    from the evidence already gathered instead of discarding it."""
                    messages.append({"role": "user", "content": NUDGE_QA_FINAL_VERDICT})
                    if execution_job_id:
                        self._persist_task_messages(execution_job_id, messages)
                    final_content = ""
                    for verdict_think in ((None, False) if step_thinking("qa_verdict") else (False,)):
                        final_body = apply_step(
                            {"model": selected_model, "messages": _compact_tool_history(messages), "stream": True},
                            selected_model, "qa_verdict", think=verdict_think,
                        )
                        final_payload = await ollama_native_chat(
                            client, self.base_url, final_body, num_ctx=int(runtime_profile["num_ctx"]),
                        )
                        final_choices = final_payload.get("choices") if isinstance(final_payload, dict) else None
                        final_message = final_choices[0].get("message", {}) if isinstance(final_choices, list) and final_choices else {}
                        final_content = str((final_message or {}).get("content") or "").strip()
                        if final_content:
                            break  # Thinking used its whole budget without an answer: retry once without it
                    if not final_content:
                        return None
                    messages.append({"role": "assistant", "content": final_content})
                    if execution_job_id:
                        self._persist_task_messages(execution_job_id, messages)
                    return AgentExecutionResult(True, agent.agent_id, final_content, selected_model, project_id=project_id, task_id=task_id)

                def model_view() -> list[dict[str, Any]]:
                    """After a checkpoint the model sees the task, the checkpoint and what came after."""
                    view = messages if checkpoint_index is None else messages[:2] + messages[checkpoint_index:]
                    return _compact_tool_history(view)

                def save_checkpoint(kind: str) -> None:
                    if not (execution_job_id and tracker):
                        return
                    try:
                        with connect() as conn:
                            conn.execute("INSERT INTO sys_task_execution_checkpoints(id,execution_job_id,checkpoint_type,state_json,created_at) VALUES(?,?,?,?,?)",
                                         (__import__("uuid").uuid4().hex, execution_job_id, kind,
                                          json.dumps({**tracker.summary(), "effort": effort, "tool_calls": tool_calls_made}, ensure_ascii=False, default=str), now_iso()))
                    except Exception:
                        logger.debug("Could not save progress checkpoint", exc_info=True)

                def try_continue(reason: str) -> bool:
                    """Budget used up while the work is still moving: checkpoint and continue once."""
                    nonlocal continued, checkpoint_index, round_limit, started_at, time_budget
                    if continued or tracker is None or not tracker.moving:
                        return False
                    continued = True
                    save_checkpoint("progress")
                    messages.append({"role": "user", "content": f"Budget note: {reason}. " + tracker.checkpoint_note()})
                    checkpoint_index = len(messages) - 1
                    round_limit = round_index + max(4, round(max_tool_rounds * CONTINUATION_SHARE))
                    started_at = time.monotonic()
                    time_budget = max(300, round(time_budget * CONTINUATION_SHARE))
                    if execution_job_id:
                        self._persist_task_messages(execution_job_id, messages)
                    logger.info("[PROGRESS] task=%s %s while still moving; continuing from a checkpoint (%s rounds, %ss)",
                                task_id, reason, round_limit - round_index, time_budget)
                    return True

                def ran_out(error: str) -> AgentExecutionResult:
                    save_checkpoint("budget_exhausted")
                    if tracker is not None and tracker.made_progress:
                        error += " Progress so far is saved; the next attempt starts from it."
                    return AgentExecutionResult(False, agent.agent_id, model=selected_model, error=error,
                                                project_id=project_id, task_id=task_id, failure_kind="budget_exhausted",
                                                progress=tracker.summary() if tracker else None)

                last_tool_failed = False
                plain_retry = False
                for round_index in itertools.count():
                    if round_index >= round_limit and not try_continue(f"the {max_tool_rounds}-round limit was reached"):
                        break
                    if tool_calls_made and time.monotonic() - started_at > time_budget:
                        if is_qa:
                            verdict = await forced_qa_verdict()
                            if verdict is not None:
                                return verdict
                        if not try_continue(f"the {base_time_budget // 60}-minute time budget was used"):
                            return ran_out(
                                f"Specialist used its {base_time_budget // 60}-minute time budget without finishing "
                                f"({tool_calls_made} tool calls{', after one continuation from a checkpoint' if continued else ''}). "
                                + _next_attempt_hint(project_id, task_id, tool_manager.names()))
                    # Streamed: the HTTP read timeout then applies between chunks, not to
                    # the whole answer. A Thinking round of qwen3:4b on an 8 GB M2 can take
                    # longer than the 600 s timeout and was cut off as "ReadTimeout" twice in
                    # a row, before the "Thinking produced no output" fallback could run.
                    # The Specialist time budget still bounds the whole Task.
                    body: dict[str, Any] = {"model": selected_model, "messages": model_view(), "stream": True}
                    schemas = tool_manager.schemas()
                    if schemas:
                        body["tools"] = schemas
                    if is_qa:
                        step = "qa_inspect"
                    elif round_index == 0:
                        step = "specialist_first"  # the main script is usually written here
                    elif last_tool_failed:
                        step = "specialist_after_error"  # reason about the error before retrying
                    else:
                        step = "specialist"
                    apply_step(body, selected_model, step, think=False if plain_retry else None)
                    thinking_requested = bool(body.get("think"))
                    plain_retry = False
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
                    if not calls and schemas:
                        calls = self._text_tool_calls(message.get("content") or "", set(tool_manager.names()))
                        if calls:
                            logger.warning("[TOOL_CALL] model=%s wrote %s tool call(s) as text (%s); executing them as native calls",
                                           selected_model, len(calls), ", ".join(c["function"]["name"] for c in calls))
                            message = {**message, "content": ""}
                    if not calls:
                        content = message.get("content")
                        if thinking_requested and (not isinstance(content, str) or not content.strip()):
                            # Thinking consumed the output cap with nothing to show:
                            # repeat this round once without Thinking.
                            logger.warning("[GENERATION] step=%s thinking produced no output; retrying without thinking", step)
                            plain_retry = True
                            continue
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
                        broken_call = self._broken_text_tool_call(candidate, set(tool_manager.names())) if schemas else ""
                        if broken_call and execution_job_id and not broken_nudged:
                            broken_nudged = True
                            messages.append({"role": "assistant", "content": candidate})
                            messages.append({"role": "user", "content": (
                                f"Your {broken_call} call was not executed: its JSON is invalid (check the quotes inside the "
                                "code string). Call the tool again using the tool-calling format, with valid JSON arguments.")})
                            self._persist_task_messages(execution_job_id, messages)
                            continue
                        if broken_call:
                            return AgentExecutionResult(
                                False, agent.agent_id, content=candidate[:2000], model=selected_model,
                                error=(f"Invalid tool-call JSON: model {selected_model} wrote a {broken_call} call as text, but the JSON "
                                       "is broken (usually unescaped quotes inside the code), so nothing was executed. This model "
                                       "cannot call tools reliably for this task: give the Agent a model with native tool calling "
                                       "(e.g. qwen3.5:4b) in Agent Management, then retry."),
                                project_id=project_id, task_id=task_id,
                            )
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
                    last_tool_failed = False
                    for call in calls:
                        tool_calls_made += 1
                        function = call.get("function", {}) if isinstance(call, dict) else {}
                        name = function.get("name", "")
                        arguments = self._parse_arguments(function.get("arguments", {}))
                        result = await tool_manager.execute_async(name, arguments)
                        if str(result).lstrip().startswith(('{"success": false', '{"success":false')):
                            last_tool_failed = True
                        if guard is not None:
                            restored = guard.restore_changes()
                            if restored:
                                logger.warning("[DELIVERABLE_GUARD] task=%s restored %s after %s", task_id, restored, name)
                                result = str(result) + guard.note(restored)
                        messages.append({"role": "tool", "tool_call_id": call.get("id", ""), "content": _cap_tool_result(result)})
                        if execution_job_id:
                            self._persist_task_messages(execution_job_id, messages)
                        if tracker is not None:
                            tracker.record(name, arguments, result)
                    if tracker is not None and tracker.stuck:
                        save_checkpoint("stalled")
                        avoid = tracker.avoid_lines()
                        logger.warning("[PROGRESS] task=%s stuck: %s", task_id, tracker.stuck_reason)
                        return AgentExecutionResult(
                            False, agent.agent_id, model=selected_model,
                            error=(f"Specialist is stuck: {tracker.stuck_reason}. Stopped early instead of using the rest of the budget. "
                                   "Next attempt: change the approach"
                                   + (" — avoid: " + "; ".join(avoid) if avoid else "") + ". " + _next_attempt_hint(project_id, task_id, tool_manager.names())),
                            project_id=project_id, task_id=task_id, failure_kind="stalled", progress=tracker.summary())
                if is_qa:
                    verdict = await forced_qa_verdict()
                    if verdict is not None:
                        return verdict
                    return AgentExecutionResult(False, agent.agent_id, model=selected_model, error=f"QA Agent used its {max_tool_rounds} inspection rounds and could not give a verdict.", project_id=project_id, task_id=task_id)
                return ran_out(f"Specialist reached the configured {max_tool_rounds}-round tool-call limit without a final answer"
                               f"{' (after one continuation from a checkpoint)' if continued else ''}. " + _next_attempt_hint(project_id, task_id, tool_manager.names()))
        except (httpx.HTTPError, ValueError, KeyError, TypeError, RuntimeError, OSError) as exc:
            return AgentExecutionResult(
                False, agent.agent_id, model=selected_model,
                error=f"{type(exc).__name__}: {exc}",
                project_id=project_id, task_id=task_id,
            )
