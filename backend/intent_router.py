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
_WORKSPACE_ANALYSIS_CUES = (
    r"\b(workspace|workspaces|working folder)\b.{0,100}\b(csv|spreadsheet|dataset|data file)\b.{0,100}\b(analy[sz]e|analysis|forecast|predict|model)\b",
    r"\b(latest|most recent)\b.{0,30}\b(csv|spreadsheet|dataset)\b.{0,100}\b(analy[sz]e|forecast|predict|sales)\b",
    r"(workspace|工作区).{0,40}(最新|最近).{0,20}(csv|表格|数据文件).{0,80}(分析|预测|建模|销售额)",
    r"(csv|数据文件|数据集).{0,50}(影响因素|驱动因素|销售额|预测).{0,50}(分析|预测|建模)",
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
    workspace_analysis = _has(_WORKSPACE_ANALYSIS_CUES, text)
    explicit_project_management = management_tools and _has((
        r"\b(project|proposal|milestone|task assignment|project task)\b",
        r"(项目|提案|里程碑|项目任务|任务分配|项目进度)",
    ), text)
    if proposal_tools or project_language or explicit_project_management:
        return "project", "project initiation or formal project governance intent detected"
    if workspace_analysis:
        return "temporary_task", "workspace-scoped data analysis and forecasting task; no formal Project required"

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


# Conversation-level business intent routing. This is the lightweight first
# stage of the Hybrid Router; Main Agent performs the second-stage semantic
# reasoning and may ask the user to resolve ambiguity.
ConversationIntent = Literal[
    "general_conversation",
    "existing_project_inquiry",
    "existing_project_operation",
    "workspace_analysis",
    "new_project_discovery",
    "project_initiation",
    "project_change_governance",
]


@dataclass(frozen=True)
class ConversationRoute:
    intent: ConversationIntent
    confidence: float
    reason: str
    requires_clarification: bool = False
    target_project_hint: str | None = None
    workflow: str = "general"

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


_INQUIRY_PATTERNS = (
    r"(项目|proposal|project).{0,35}(进展|状态|情况|到哪一步|完成了多少|风险|汇报)",
    r"(进展|状态|情况|到哪一步).{0,35}(项目|proposal|project)",
    r"\\b(status|progress|update|how is)\\b.{0,50}\\b(project|proposal)\\b",
)
_CHANGE_PATTERNS = (
    r"(修改|调整|变更|扩大|缩小|替换).{0,30}(已批准|现有|当前|这个|该)?项目",
    r"(project|scope|baseline).{0,30}(change|modify|revise|adjust)",
)
_BOUND_PROJECT_OPERATION_PATTERNS = (
    # Explicitly operate on an already-bound Project. These cues must be
    # evaluated before broad new-project patterns such as "创建一份新的 Task Plan".
    r"(重新制定|重新规划|重新安排|重新分配|重建|重做|替换).{0,60}(项目|任务|task|plan|agent|执行)",
    r"(项目|任务|task|plan).{0,60}(重新制定|重新规划|重新安排|重新分配|重建|重做|替换)",
    r"(保留|基于|针对|检查|审查).{0,35}(现有|当前|原有|已有).{0,35}(项目|project|task|任务|计划)",
    r"(start|resume|replan|rebuild|reassign|restart).{0,60}(existing|current|formal)?\s*(project|tasks?|task plan|execution)",
    r"(existing|current|formal)\s+(project|task plan).{0,60}(replan|rebuild|reassign|restart|execute)",
    r"(执行|启动|开始|继续).{0,20}(本项目|当前项目|这个项目|该项目|项目\\s*execution|execution)",
    r"(本项目|当前项目|这个项目|该项目).{0,20}(执行|启动|开始|继续|execution)",
    r"(启动|开始|继续).{0,15}(项目|project).{0,15}execution",
    r"\\b(start|begin|resume|continue|execute)\\b.{0,35}\\b(this|current|bound)?\\s*project\\b",
    r"\\b(project execution)\\b.{0,25}\\b(start|begin|resume|continue)\\b",
)
_INITIATION_PATTERNS = (
    r"(确认立项|按照这个先立项|按这个立项|就按这个立项|同意立项|批准立项)",
    r"(创建|建立|生成)\s*正式\s*(?:Project|项目)",
    r"(create|establish)\s+(?:the\s+)?formal\s+project",
    r"(整理|制定|生成|准备|提交|完善).{0,20}(正式)?(立项方案|initiations? package|project proposal)",
    r"(需求|数据|范围).{0,20}(已经|均已|全部)?(确认|明确).{0,30}(立项|proposal|initiations?)",
    r"(create|prepare|generate|submit).{0,30}(project proposal|initiation package)",
)
_NEW_PROJECT_PATTERNS = (
    r"(想|希望|打算|准备|要|帮我|请).{0,20}(新建|创建|做|开展|启动|开发|建设|规划).{0,30}项目",
    r"(新建|创建|建立|做|开展|启动|开发|建设|规划).{0,30}(一个|一项|新)?项目",
    r"(一个|一项|新)?项目.{0,20}(建立|创建|启动|开展)",
    r"\\b(i want to|let's|help me|please).{0,35}(create|start|build|develop|set up).{0,25}\\b(project)\\b",
    r"\\b(new project|start a project)\\b",
)
_OPERATION_PATTERNS = (
    r"(执行|启动|继续执行|安排|分配|创建任务|拆分任务|运行).{0,30}(项目|任务|agent|专家)",
    r"(project|task|agent).{0,30}(execute|run|assign|dispatch|decompose)",
)


def classify_conversation_intent(
    user_text: str,
    *,
    active_discovery: bool = False,
    active_project_id: str | None = None,
) -> ConversationRoute:
    """Lightweight intent classification; does not grant tools or permissions."""
    text = (user_text or "").strip()
    if not text:
        return ConversationRoute("general_conversation", 1.0, "empty message")

    # A bound Project is stronger evidence than broad "create/new" wording.
    # In particular, "create a new Task Plan" inside an existing Project must
    # not create a Discovery record or switch the turn to the Discovery toolset.
    if active_project_id and _has(_BOUND_PROJECT_OPERATION_PATTERNS, text):
        return ConversationRoute(
            "existing_project_operation", 0.98,
            "explicit operation on the Project already bound to this Chat; preserve its identity and history",
            workflow="project_operation",
        )

    # New-project intent must be resolved before inquiry keywords when there is
    # no stronger existing-Project operation signal.
    if _has(_INITIATION_PATTERNS, text):
        return ConversationRoute(
            "project_initiation", 0.90,
            "explicit Project initiation or formal-creation request; Proposal is optional",
            requires_clarification=not active_discovery,
            workflow="initiation",
        )
    if _has(_NEW_PROJECT_PATTERNS, text):
        return ConversationRoute(
            "new_project_discovery", 0.93,
            "new project intent detected; begin Discovery without requiring a Proposal",
            workflow="discovery_new",
        )

    # Explicit project status questions must win over generic project keywords.
    if _has(_INQUIRY_PATTERNS, text):
        return ConversationRoute(
            "existing_project_inquiry", 0.94,
            "explicit request to inspect an existing project or proposal",
            requires_clarification=not bool(active_project_id),
            workflow="project_inquiry",
        )
    if _has(_CHANGE_PATTERNS, text):
        return ConversationRoute(
            "project_change_governance", 0.92,
            "explicit project scope or baseline change request",
            requires_clarification=not bool(active_project_id),
            workflow="change_governance",
        )
    if re.search(r"(继续|恢复|接着).{0,30}(之前|上次|历史)?(Discovery|项目探索|需求探索|项目讨论)|\\b(resume|continue|pick up).{0,35}\\b(discovery|project discovery)\\b", text, re.IGNORECASE):
        return ConversationRoute(
            "new_project_discovery", 0.91,
            "explicit request to resume a prior Discovery record",
            workflow="discovery_resume",
        )
    standalone_general = (
        r"(今天|明天|昨天).{0,12}(星期几|几号|日期|天气|几点)",
        r"\\b(what day is it|what is the date|what time is it|what is .*\\?)\\b",
        r"(什么是|解释一下|怎么理解).{0,30}(算法|模型|概念|术语)",
    )
    if active_discovery and _has(standalone_general, text):
        return ConversationRoute(
            "general_conversation", 0.91,
            "standalone general question temporarily interrupts Discovery",
            workflow="general",
        )
    if active_discovery:
        return ConversationRoute(
            "new_project_discovery", 0.76,
            "message belongs to the active Discovery unless it is an explicit unrelated question",
            workflow="discovery",
        )
    if _has(_WORKSPACE_ANALYSIS_CUES, text):
        return ConversationRoute(
            "workspace_analysis", 0.93,
            "workspace-scoped dataset analysis or forecasting request detected; no formal Project is implied",
            workflow="workspace_analysis",
        )
    if _has(_OPERATION_PATTERNS, text):
        return ConversationRoute(
            "existing_project_operation", 0.78,
            "project operation language detected",
            requires_clarification=not bool(active_project_id),
            workflow="project_operation",
        )
    return ConversationRoute(
        "general_conversation", 0.80,
        "no explicit project workflow intent; default to ordinary conversation",
        workflow="general",
    )



def resolve_project_workflow_flags(
    route: ConversationRoute,
    *,
    direct_project_creation: bool = False,
    task_decomposition: bool = False,
    active_discovery_status: str | None = None,
    active_proposal_id: str | None = None,
    proposal_detail_followup: bool = False,
    explicit_proposal_context: bool = False,
) -> tuple[bool, bool]:
    """Return (discovery_mode, proposal_mode); Proposal mode is opt-in."""
    active_discovery = bool(active_discovery_status and active_discovery_status not in {"converted_to_proposal", "abandoned"})
    discovery_ready = active_discovery_status == "ready_for_initiation"
    discovery_mode = not direct_project_creation and (
        route.intent == "new_project_discovery"
        or (active_discovery and route.workflow == "discovery")
        or (route.intent == "project_initiation" and not discovery_ready and not active_proposal_id)
    )
    proposal_mode = not direct_project_creation and not task_decomposition and (
        proposal_detail_followup
        or (bool(explicit_proposal_context) and route.intent == "project_initiation" and discovery_ready)
        or (bool(active_proposal_id) and route.intent == "project_initiation")
    )
    return discovery_mode, proposal_mode
