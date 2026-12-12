"""Quick project start: describe the need, confirm once, and the project runs.

Replaces the Discovery -> Proposal -> authorization -> execution-authorization
chain for chats that are not yet bound to a Project:

1. The Main Agent understands that the user wants a project (any wording,
   any language, using the chat context) and calls the propose_project tool.
   A conservative keyword fast path handles only explicit one-message requests
   that already carry a clear requirement, to save a slow local-model call.
2. The backend stores the draft and renders a fixed-format confirmation card
   with Confirm / Cancel buttons.
3. The user confirms (button, or "确认" / "yes" / "confirm"). The backend creates the
   Project, binds the Chat, and rewrites the turn into a planning + execution
   instruction so the existing Main Agent planning path creates tasks and
   starts execution.

Chinese and English are treated equally: every vocabulary below has both, and
replies use the language of the user's message. Every decision point is
deterministic: no regex over model prose decides whether the user is being
asked for authorization.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any, Literal

DRAFT_KEY = "quick_project_draft"

_CJK_RE = re.compile(r"[一-鿿]")
_FILE_RE = re.compile(r"[A-Za-z0-9_\-一-鿿]+\.(?:xlsx|xls|csv|json|txt|md|docx|pdf|png)\b", re.IGNORECASE)

_EN_START_VERBS = r"(?:start|create|set\s*up|setup|kick\s*off|launch|open|begin|initiate|build|run|make)"
_INTENT_PATTERNS = (
    # Chinese
    r"(想|希望|打算|准备|要|帮我|请).{0,20}(新建|创建|做|开展|启动|开发|建设|规划|开|成立).{0,30}项目",
    r"(新建|创建|建立|开展|启动|成立|开|新开|立)\s*(一个|一项|个)?\s*(新的?)?\s*(测试)?\s*项目",
    r"按(照)?\s*项目\s*(方式|形式|流程|模式)",
    r"^\s*项目名称\s*[:：]",
    r"(直接|测试).{0,10}(创建|新建|建立).{0,15}项目",
    # English
    rf"\b{_EN_START_VERBS}\b.{{0,25}}\b(?:a\s+|an\s+|the\s+)?(?:new\s+)?project\b",
    r"\bnew\s+project\b",
    r"\b(?:as|like)\s+a\s+(?:formal\s+)?project\b",
    r"^\s*project\s*(?:name|title)\s*[:：]",
)
# Explicit requests for the formal Proposal / initiation-package workflow keep
# using that workflow.
_PROPOSAL_PATTERNS = (r"proposal", r"立项方案", r"立项包", r"initiation\s+package", r"审批流程", r"approval\s+workflow")

_ZH_PREFIX = (
    r"(请|麻烦)?\s*(帮我|帮忙)?\s*(想|希望|打算|准备|要)?\s*"
    r"(直接|测试)?\s*(新建|创建|建立|开展|启动|成立|开|新开|立|做)\s*(一个|一项|个)?\s*(新的?)?\s*(测试)?\s*项目"
)
_EN_PREFIX = (
    r"(?:please\s+)?(?:can\s+you\s+|could\s+you\s+)?(?:help\s+me\s+)?(?:i\s+(?:want|would\s+like|need)\s+to\s+|let'?s\s+)?"
    rf"{_EN_START_VERBS}\s+(?:a\s+|an\s+|the\s+)?(?:new\s+)?(?:test\s+)?project(?:\s+(?:called|named))?"
)
_EN_NEW_PROJECT_PREFIX = r"(?:a\s+)?new\s+project(?:\s+(?:called|named))?"
_STRIP_PREFIX_RE = re.compile(
    rf"^\s*(?:{_ZH_PREFIX}|{_EN_PREFIX}|{_EN_NEW_PROJECT_PREFIX})\s*[:：,，。.\-–—]?\s*", re.IGNORECASE
)

_NAME_RE = re.compile(r"(?:项目名称|project\s*(?:name|title))\s*[:：]\s*([^\n，,。；;.]+)", re.IGNORECASE)
_OBJECTIVE_RE = re.compile(
    r"(?:目标\s*(?:是|为)?\s*[:：]?|\b(?:goal|objective|aim|purpose)s?\b\s*(?:is\s+to|is|:|：)\s*(?:to\s+)?)\s*(.+)",
    re.IGNORECASE | re.DOTALL,
)

_AFFIRM_ZH = r"确认|确定|是|是的|好|好的|可以|行|同意|没问题|开始|开始吧|就这样|对"
_AFFIRM_EN = (
    r"y|yes|yeah|yep|yup|sure|ok|okay|k|confirm|confirmed|i\s+confirm|go|go\s+ahead|start|proceed|approve|approved|"
    r"agreed?|do\s+it|let'?s\s+go|let'?s\s+do\s+it|sounds\s+good|looks\s+good|lgtm|correct|that'?s\s+right"
)
_AFFIRM_TAIL = r"(?:\s*[,，、]?\s*(?:开始|执行|开始执行|启动|吧|立项|please|now|start|go|go\s+ahead|proceed|let'?s\s+go|start\s+it))?"
_AFFIRM_RE = re.compile(rf"(?:{_AFFIRM_ZH}|{_AFFIRM_EN}){_AFFIRM_TAIL}[.!。！~\s]*", re.IGNORECASE)
_CANCEL_RE = re.compile(
    r"(?:取消|算了|不做了|放弃|不要了|cancel|stop|abort|never\s*mind|forget\s+it|no\s+thanks|drop\s+it)[.!。！\s]*",
    re.IGNORECASE,
)

# Words that express project intent but say nothing about the actual work.
_FILLER_RE = re.compile(
    r"(需要|我想|我要|想要|希望|帮我|帮忙|请|麻烦|按照|按|用|以|的|方式|形式|流程|模式|完成|来做|做|一个|一项|个|新的?|项目|"
    r"成立|启动|创建|新建|建立|开展|开|立|测试|直接|吧|了|呢|"
    r"\b(?:please|can|could|you|help|me|i|we|want|would|like|need|to|let'?s|a|an|the|new|test|project|as|formal|"
    r"start|create|set|setup|up|kick|off|launch|open|begin|initiate|build|run|make|do|this|it|one)\b|"
    r"[\s，,。.!！?？:：;；、'\-])",
    re.IGNORECASE,
)
MIN_OBJECTIVE_CHARS = 8

_TEXT = {
    "zh": {
        "draft_intro": "我整理的项目需求如下。确认后我会直接建立项目、制定任务并开始执行：",
        "name": "项目名称", "objective": "目标", "files": "交付文件", "files_tbd": "由任务规划确定",
        "draft_actions": "点 **确认开始**（或回复“确认”）就开始；需要修改就直接说改什么（例如“再加一个按月份汇总”）；点 **取消** 放弃。",
        "cancelled": "已取消，这次不建立项目。",
        "extra": "补充要求",
        "default_name": "新项目",
    },
    "en": {
        "draft_intro": "Here is the project as I understand it. Once you confirm, I will create the project, plan the tasks and start execution:",
        "name": "Project name", "objective": "Goal", "files": "Deliverables", "files_tbd": "to be decided during planning",
        "draft_actions": "Click **Confirm and start** (or reply \"confirm\") to begin; to change something just say what to change "
                         "(e.g. \"also add a monthly summary\"); click **Cancel** to drop it.",
        "cancelled": "Cancelled. No project was created.",
        "extra": "Additional requirement",
        "default_name": "New project",
    },
}


@dataclass
class QuickProjectOutcome:
    kind: Literal["none", "reply", "create"]
    message: str = ""
    draft: dict[str, Any] = field(default_factory=dict)


def quick_project_enabled() -> bool:
    return os.getenv("LOCAL_AGENT_QUICK_PROJECT", "1").strip().lower() not in {"0", "false", "no", "off"}


def detect_language(text: str) -> str:
    return "zh" if _CJK_RE.search(str(text or "")) else "en"


def is_quick_project_intent(text: str) -> bool:
    value = str(text or "")
    if any(re.search(p, value, re.IGNORECASE) for p in _PROPOSAL_PATTERNS):
        return False
    return any(re.search(p, value, re.IGNORECASE | re.MULTILINE) for p in _INTENT_PATTERNS)


def is_affirmative(text: str) -> bool:
    return bool(_AFFIRM_RE.fullmatch(str(text or "").strip()))


def is_cancel(text: str) -> bool:
    return bool(_CANCEL_RE.fullmatch(str(text or "").strip()))


def _files(text: str) -> list[str]:
    seen: list[str] = []
    for name in _FILE_RE.findall(text or ""):
        if name not in seen:
            seen.append(name)
    return seen


def extract_draft(text: str) -> dict[str, Any]:
    """Deterministically turn a free-text request (Chinese or English) into a project draft."""
    raw = str(text or "").strip()
    lang = detect_language(raw)
    name = ""
    match = _NAME_RE.search(raw)
    if match:
        name = match.group(1).strip()
    body = _STRIP_PREFIX_RE.sub("", raw, count=1).strip()
    body = _NAME_RE.sub("", body).strip(" \n，,。.;；")
    if lang == "en":
        body = re.sub(r"^(?:to|for|that)\s+", "", body, flags=re.IGNORECASE)
    objective_match = _OBJECTIVE_RE.search(body)
    if not name and objective_match:
        # "销售报表测试。目标是..." / "Sales report test. The goal is..." -> name before the goal.
        head = body[:objective_match.start()].strip(" ，,:：。.;；\n")
        head = re.sub(r"\b(?:the|and|with)\s*$", "", head, flags=re.IGNORECASE).strip(" ，,.")
        if head and len(head) <= 40:
            name = head
    objective = (objective_match.group(1) if objective_match else body).strip(" 。.\n")
    if not name:
        name = re.split(r"[，,。；;\n]|\.\s", objective, maxsplit=1)[0]
        if lang == "en":
            name = re.sub(r"^(?:i|we)\s+(?:need|want|would\s+like)\s+(?:to\s+)?(?:have\s+|get\s+|build\s+|make\s+)?", "", name, flags=re.IGNORECASE)
            # "Churn analysis to find the main reasons..." -> "Churn analysis"
            name = re.split(r"\s+(?:to|that|which|so\s+that|in\s+order\s+to)\s+", name, maxsplit=1, flags=re.IGNORECASE)[0]
        name = name[:40].strip()
    return {"name": (name or _TEXT[lang]["default_name"])[:60], "objective": objective,
            "deliverables": _files(raw), "lang": lang}


def draft_is_clear(draft: dict[str, Any]) -> bool:
    """A draft is clear when something remains after removing project-intent filler."""
    if draft.get("deliverables"):
        return True
    content = _FILLER_RE.sub("", str(draft.get("objective") or ""))
    return len(content) >= MIN_OBJECTIVE_CHARS


def render_draft(draft: dict[str, Any]) -> str:
    lang = draft.get("lang") or "zh"
    t = _TEXT[lang]
    colon = "：" if lang == "zh" else ": "
    files = ("、" if lang == "zh" else ", ").join(draft.get("deliverables") or []) or t["files_tbd"]
    return (
        f"{t['draft_intro']}\n\n"
        f"- **{t['name']}**{colon}{draft.get('name')}\n"
        f"- **{t['objective']}**{colon}{draft.get('objective')}\n"
        f"- **{t['files']}**{colon}{files}\n\n"
        f"{t['draft_actions']}"
    )


def planning_instruction(draft: dict[str, Any]) -> str:
    """The turn handed to the Main Agent after creation.

    The routing keywords stay Chinese because the bound-Project routing and
    planning-profile detectors key on them; the task language follows the
    user's language via the explicit note.
    """
    files = ", ".join(draft.get("deliverables") or [])
    tail = f"交付文件：{files}。" if files else ""
    language_note = " Write task names and descriptions in English." if draft.get("lang") == "en" else ""
    return f"为本项目制定任务计划并开始执行本项目：{draft.get('objective')}。{tail}{language_note}"


def handle_turn(chat: dict[str, Any], text: str) -> QuickProjectOutcome:
    """Decide what the quick-start flow does with this message.

    Mutates chat[DRAFT_KEY]; the caller persists the chat. Only call this for
    chats that are not bound to a Project.
    """
    lang = detect_language(text)
    draft = chat.get(DRAFT_KEY)
    if isinstance(draft, dict):
        # A bare "yes"/"cancel" carries no language signal; keep the draft's language.
        draft_lang = draft.get("lang") or lang
        if is_cancel(text):
            chat.pop(DRAFT_KEY, None)
            return QuickProjectOutcome("reply", _TEXT[draft_lang]["cancelled"])
        if is_affirmative(text):
            chat.pop(DRAFT_KEY, None)
            return QuickProjectOutcome("create", "", draft)
        # Anything else while a draft is pending is a change to the requirement.
        draft = dict(draft)
        extra = _TEXT[draft_lang]["extra"]
        separator = "。" if draft_lang == "zh" else ". "
        colon = "：" if draft_lang == "zh" else ": "
        draft["objective"] = f"{draft.get('objective', '').rstrip('。.')}{separator}{extra}{colon}{text.strip()}"
        draft["deliverables"] = list(dict.fromkeys([*(draft.get("deliverables") or []), *_files(text)]))
        chat[DRAFT_KEY] = draft
        return QuickProjectOutcome("reply", render_draft(draft), draft)

    # Fast path only: an explicit project request that already carries a clear
    # requirement in this one message gets an instant card without a model call.
    # Everything else (vague wording, questions, "just create it" after a
    # discussion, any other language) goes to the Main Agent, which understands
    # the meaning and context and calls the propose_project tool.
    if not is_fast_path_request(text):
        return QuickProjectOutcome("none")
    new_draft = extract_draft(text)
    new_draft["status"] = "awaiting_confirmation"
    chat[DRAFT_KEY] = new_draft
    return QuickProjectOutcome("reply", render_draft(new_draft), new_draft)


def is_fast_path_request(text: str) -> bool:
    value = str(text or "").strip()
    if re.search(r"[?？]\s*$", value) or re.match(r"^\s*(什么|怎么|如何|为什么|是否|能否|可以|what|how|why|can|could|should|is|are|do|does)\b", value, re.IGNORECASE):
        return False
    return is_quick_project_intent(value) and draft_is_clear(extract_draft(value))


# --- Main Agent tool: the model understands intent, the backend owns the state ---

PROPOSE_TOOL_NAME = "propose_project"
PROPOSE_TOOL_DESCRIPTION = (
    "Propose a new Project for the user to confirm. Call this when the user wants the work done as a project "
    "(any wording, any language, including 'just create it' after describing the need earlier in this chat). "
    "Combine everything the user said in this conversation into the draft. If what to do or what to deliver is "
    "still unclear, ask ONE short question instead of calling. This does NOT create the project: the backend "
    "shows the user a confirmation card with Confirm/Cancel buttons and creates the project only after the user confirms."
)
PROPOSE_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "description": "Short project name in the user's language."},
        "objective": {"type": "string", "description": "What must be done, including every requirement the user stated in this chat."},
        "deliverables": {"type": "array", "items": {"type": "string"}, "description": "Output file names, e.g. sales_report.xlsx. Empty if the user named none."},
    },
    "required": ["name", "objective"],
}

PROMPT_RULE = (
    "\nPROJECT START: This Chat is not bound to a Project. If the user wants something done as a project, "
    "understand that from meaning and context (any wording or language), then call propose_project with a name, "
    "the full objective (merge all requirements from this conversation) and deliverable file names. If the goal or "
    "deliverable is unclear, ask one short clarifying question first. Never claim a project was created; the user "
    "confirms on a card and the backend creates it. Do not use Discovery, Proposal or create_project for this."
)


def draft_from_tool_args(args: dict[str, Any], user_text: str = "") -> dict[str, Any]:
    objective = str(args.get("objective") or "").strip()
    raw_deliverables = args.get("deliverables") or []
    if isinstance(raw_deliverables, str):
        raw_deliverables = re.split(r"[,，、\s]+", raw_deliverables)
    deliverables = [str(item).strip() for item in raw_deliverables if str(item).strip()]
    deliverables = list(dict.fromkeys([*deliverables, *_files(objective)]))
    lang = detect_language(user_text) if user_text else detect_language(objective)
    return {
        "name": (str(args.get("name") or "").strip() or _TEXT[lang]["default_name"])[:60],
        "objective": objective,
        "deliverables": deliverables,
        "lang": lang,
        "status": "awaiting_confirmation",
        "source": "main_agent",
    }


def register_propose_tool(manager: Any, chat: dict[str, Any], *, user_text: str, on_draft) -> None:
    """Register propose_project on a ToolManager; on_draft(draft) persists it."""
    def propose(args: dict[str, Any]) -> dict[str, Any]:
        draft = draft_from_tool_args(args or {}, user_text)
        if not draft["objective"]:
            raise ValueError("objective is required: describe what the project must do.")
        chat[DRAFT_KEY] = draft
        on_draft(draft)
        return {
            "status": "awaiting_user_confirmation",
            "draft": {k: draft[k] for k in ("name", "objective", "deliverables")},
            "instruction": "A confirmation card is now shown to the user. Do not create the project and do not call "
                           "other tools. Reply with one short sentence asking the user to review and confirm the card.",
        }

    manager.register(PROPOSE_TOOL_NAME, PROPOSE_TOOL_DESCRIPTION, PROPOSE_TOOL_SCHEMA, propose)


def card_actions(draft: dict[str, Any]) -> list[dict[str, Any]]:
    """Buttons for the confirmation card; each sends its message as a normal chat turn."""
    if (draft.get("lang") or "zh") == "en":
        return [
            {"type": "quick_project.confirm", "label": "Confirm and start", "message": "confirm"},
            {"type": "quick_project.cancel", "label": "Cancel", "message": "cancel"},
        ]
    return [
        {"type": "quick_project.confirm", "label": "确认开始", "message": "确认"},
        {"type": "quick_project.cancel", "label": "取消", "message": "取消"},
    ]
