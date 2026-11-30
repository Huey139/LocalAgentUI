"""Intent and work-mode routing for Main Agent requests.

Routing is advisory: it selects a workflow and capability groups, never grants
permissions or claims that an operation has executed.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Literal

IntentMode = Literal["direct_response", "tool_query", "agent_delegation"]
WorkMode = Literal["chat", "project", "temporary_task"]


@dataclass(frozen=True)
class IntentDecision:
    mode: IntentMode
    reason: str
    work_mode: WorkMode = "chat"
    project_tools: bool = False
    proposal_tools: bool = False
    management_tools: bool = False
    database_tools: bool = False
    web_search: bool = False
    allow_agent_delegation: bool = False

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


_TOOL_CUES = (
    r"\b(show|list|find|search|read|open|inspect|check|query|look up|retrieve|create|update|assign|calculate|run|execute)\b",
    r"(查询|查找|搜索|读取|打开|查看|列出|检查|获取|创建|更新|分配|计算|执行|运行|统计|汇总)",
)
_DELEGATION_CUES = (
    r"\b(delegate|assign to an agent|use a specialist|ask the .* agent|coordinate agents)\b",
    r"\b(comprehensive analysis|in-depth analysis|multi-step|end-to-end|architecture design|technical assessment)\b",
    r"(委派|分配给.*Agent|使用.*专家|多步骤|端到端|全面分析|深入分析|架构设计|技术评估)",
)
_PROJECT_CUES = (
    r"\b(project|programme|program)\b.{0,50}\b(initiat|kick.?off|proposal|plan|scope|milestone|deliverable|team|staff|resource|launch|establish)\w*",
    r"\b(initiat|kick.?off|establish|set up|start|create|build|develop)\b.{0,50}\b(project|programme|program)\b",
    r"(创建|建立|做|开发|规划|启动|立项|建设|制定).{0,30}项目|项目.{0,30}(方案|计划|立项|启动|人员|分工|团队|里程碑|执行|管理)",
)
_TEMPORARY_CUES = (
    r"\b(query|look up|search|retrieve|calculate|check|inspect|read|summari[sz]e|analyse|analyze|execute|run)\b",
    r"(临时|简单地|帮我查|查一下|查询|检索|统计|计算|核对|读取|分析一下|搜索|执行一次)",
)


def _has(patterns: tuple[str, ...], text: str) -> bool:
    return any(re.search(pattern, text, flags=re.IGNORECASE) for pattern in patterns)


def classify_work_mode(
    user_text: str,
    *,
    project_tools: bool = False,
    proposal_tools: bool = False,
    management_tools: bool = False,
    database_tools: bool = False,
    web_search: bool = False,
    active_project_id: str | None = None,
) -> tuple[WorkMode, str]:
    """Choose chat, project governance, or a one-off task for this turn.

    An existing Project binding alone does not force project mode. The current
    request must refer to project governance/management or a formal project task.
    """
    text = (user_text or "").strip()
    if not text:
        return "chat", "empty request defaults to ordinary chat"

    project_language = _has(_PROJECT_CUES, text)
    explicit_project_management = management_tools and _has((
        r"\b(project|proposal|milestone|task assignment|project task)\b",
        r"(项目|提案|里程碑|项目任务|任务分配|项目进度)",
    ), text)
    if proposal_tools or project_language or explicit_project_management:
        return "project", "project initiation or formal project governance intent detected"

    temporary_capability = any((database_tools, web_search)) or _has(_TEMPORARY_CUES, text)
    if temporary_capability or _has(_TOOL_CUES, text):
        return "temporary_task", "bounded one-off query or tool task; no formal Project required"

    return "chat", "ordinary conversation, explanation or confirmation"


def classify_intent(
    user_text: str,
    *,
    project_tools: bool = False,
    proposal_tools: bool = False,
    management_tools: bool = False,
    database_tools: bool = False,
    web_search: bool = False,
    active_project_id: str | None = None,
) -> IntentDecision:
    """Classify work mode and capability routing independently of permissions."""
    text = (user_text or "").strip()
    work_mode, work_reason = classify_work_mode(
        text, project_tools=project_tools, proposal_tools=proposal_tools,
        management_tools=management_tools, database_tools=database_tools,
        web_search=web_search, active_project_id=active_project_id,
    )
    if not text:
        return IntentDecision("direct_response", "empty request", work_mode="chat")

    needs_tools = any((project_tools, proposal_tools, management_tools, database_tools, web_search))
    if needs_tools:
        return IntentDecision(
            "tool_query", work_reason, work_mode=work_mode,
            project_tools=project_tools, proposal_tools=proposal_tools,
            management_tools=management_tools, database_tools=database_tools,
            web_search=web_search, allow_agent_delegation=True,
        )

    if _has(_DELEGATION_CUES, text):
        return IntentDecision("agent_delegation", "explicit specialist request or clearly multi-step specialist work",
                              work_mode=work_mode, allow_agent_delegation=True)

    substantial = _has((r"\b(design|develop|evaluate|compare|audit|investigate|optimise|optimize|implement|refactor)\b",
                        r"(设计|开发|评估|比较|审计|调查|优化|实现|重构)"), text)
    specialist_outcome = _has((r"\b(model|forecast|algorithm|architecture|security|performance|data pipeline|root cause)\b",
                               r"(模型|预测|算法|架构|安全|性能|数据管道|根因)"), text)
    if substantial and specialist_outcome:
        return IntentDecision("agent_delegation", "substantial task with a specialist-oriented technical outcome",
                              work_mode=work_mode, allow_agent_delegation=True)

    return IntentDecision("direct_response", work_reason, work_mode=work_mode, allow_agent_delegation=True)
