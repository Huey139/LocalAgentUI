from __future__ import annotations

import asyncio
from typing import Any

from .agent_registry import AgentRegistry
from .agent_runtime import AgentRuntime
from .agent_result_manager import AgentResultManager


class AgentDispatcher:
    """Validates dispatch metadata and serializes all Specialist execution.

    The lock is shared across dispatcher instances so multiple Chats cannot
    start Specialist model calls concurrently on a resource-constrained host.
    """

    _execution_lock = asyncio.Lock()

    def __init__(self, registry: AgentRegistry, runtime: AgentRuntime,
                 result_manager: AgentResultManager | None = None) -> None:
        self.registry = registry
        self.runtime = runtime
        self.result_manager = result_manager or AgentResultManager()

    async def dispatch(
        self,
        *,
        agent_id: str,
        task: str,
        context: str = "",
        project_id: str | None = None,
        conversation_id: str | None = None,
        task_id: str | None = None,
        execution_scope: str = "temporary",
        execution_job_id: str | None = None,
        context_id: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(task, str) or not task.strip():
            return {"success": False, "error": "A non-empty task description is required."}
        agent = self.registry.get(agent_id)
        if agent is None:
            return {
                "success": False,
                "error": f"Unknown specialist agent '{agent_id}'.",
                "available_agents": self.registry.list_agents(),
            }
        if not agent.enabled:
            return {"success": False, "agent_id": agent.agent_id, "error": "This Specialist Agent is disabled in Agent Management."}
        selected_model = agent.model
        if not selected_model:
            return {"success": False, "agent_id": agent.agent_id, "error": "No model is configured for this Specialist Agent."}
        if execution_scope not in {"temporary", "project"}:
            return {"success": False, "agent_id": agent.agent_id, "error": "execution_scope must be 'temporary' or 'project'."}
        if execution_scope == "temporary" and task_id:
            return {"success": False, "agent_id": agent.agent_id, "error": "Temporary delegation cannot reference a formal Project Task ID."}
        if execution_scope == "project" and not task_id:
            return {"success": False, "agent_id": agent.agent_id, "error": "Project-scoped delegation requires an existing Project Task ID."}
        # Queue every Specialist call globally, not merely per Chat. This is
        # the enforcement boundary for single-threaded Specialist execution.
        queued = self._execution_lock.locked()
        async with self._execution_lock:
            result = await self.runtime.execute(
                agent, task, context, selected_model,
                project_id=project_id,
                conversation_id=conversation_id,
                task_id=task_id,
                execution_job_id=execution_job_id,
                context_id=context_id,
            )
            recorded = self.result_manager.record(result.as_dict())
        recorded["execution_scope"] = execution_scope
        recorded["queued_before_start"] = queued
        recorded["execution_concurrency_limit"] = 1
        return recorded
