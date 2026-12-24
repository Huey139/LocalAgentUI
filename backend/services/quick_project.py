"""Quick project start: describe the need, confirm once, and the project runs.

Replaces the Discovery -> Proposal -> authorization -> execution-authorization
chain for chats that are not yet bound to a Project:

1. The Main Agent understands that the user wants a project (any wording,
   any language, using the chat context) and calls the propose_project tool.
   V2.22.2.0: every request and every change to a pending draft is understood
   by the Main Agent, which sends the complete revised draft; the keyword path
   (LOCAL_AGENT_QUICK_PROJECT_FAST_PATH=1) and the old line-appending edit are
   only fallbacks for when the model does not answer with a draft.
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
from pathlib import Path
from typing import Any, Literal

from . import input_resolver
from . import requirements as req
from ..core.language import current_language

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
        "draft_actions": "点 **确认开始**（或回复“确认”）就开始。要修改：直接说怎么改（例如“R5 改成同时用线性回归和随机森林”），"
                         "Main Agent 会改写整份草稿并标出改动；也可以点 **编辑需求清单** 手动改；点 **放弃立项** 丢弃这份草稿。",
        "checklist": "需求清单（确认后作为任务和 QA 的验收依据）",
        "playbook": "找到相似的 Playbook「{name}」（之前成功完成过 {count} 次）。确认后直接按它的任务结构和做法执行，不再重新规划。不想用就回复“不用 Playbook”。",
        "playbook_off": "好的，这次不用 Playbook，确认后由 Main Agent 重新规划。",
        "cancelled": "已取消，这次不建立项目。",
        "extra": "补充要求",
        "default_name": "新项目",
        "changes": "本次修改",
        "inputs": "输入数据", "input_found": "已找到", "input_missing": "未找到：请把这个文件上传到当前对话（上传后我会自动核对）",
        "input_choose": "找到多份内容不同的同名文件，请回复编号选择要用的那一份：",
        "input_confirm": "没找到完全同名的文件，只找到名字相近的，请回复编号确认，或上传正确的文件：",
        "blocked": "还不能开始：项目的输入数据还没确定。请先上传或选择下面标出的文件，然后再确认。",
        "chosen": "好的，使用这份文件。",
        "received": "收到文件，核对结果如下。",
        "unchanged": "草稿没有改动。可以直接说要怎么改，或点 **编辑需求清单** 手动修改。",
        "fallback_note": "（模型没有给出修改后的草稿，系统已把你的话作为一条新需求加入；如果意思不对，请点 **编辑需求清单** 修改。）",
    },
    "en": {
        "draft_intro": "Here is the project as I understand it. Once you confirm, I will create the project, plan the tasks and start execution:",
        "name": "Project name", "objective": "Goal", "files": "Deliverables", "files_tbd": "to be decided during planning",
        "draft_actions": "Click **Confirm and start** (or reply \"confirm\") to begin. To change it, say how (e.g. \"make R5 use both linear "
                         "regression and random forest\"): the Main Agent rewrites the whole draft and marks the changes. Or click **Edit "
                         "checklist** to edit it yourself; click **Discard draft** to drop it.",
        "checklist": "Requirement checklist (Tasks and QA are checked against it)",
        "playbook": "Found a matching Playbook \"{name}\" (succeeded {count} time(s) before). On confirm the system runs its Task structure "
                    "and methods directly, without re-planning. Reply \"no playbook\" to plan from scratch.",
        "playbook_off": "OK, no Playbook this time; the Main Agent will plan from scratch after you confirm.",
        "cancelled": "Cancelled. No project was created.",
        "extra": "Additional requirement",
        "default_name": "New project",
        "changes": "Changes in this version",
        "inputs": "Input data", "input_found": "found", "input_missing": "not found: please upload this file to this chat (I will check it automatically)",
        "input_choose": "several different files share this name; reply with the number of the one to use:",
        "input_confirm": "no file with exactly this name, only similar names; reply with a number to confirm one, or upload the right file:",
        "blocked": "Not started yet: the project's input data is not settled. Upload or choose the files marked below, then confirm again.",
        "chosen": "OK, using that file.",
        "received": "File received; here is what I found.",
        "unchanged": "The draft is unchanged. Say how to change it, or click **Edit checklist** to edit it yourself.",
        "fallback_note": "(The model did not return a revised draft, so your message was added as a new requirement; click **Edit checklist** if that is not what you meant.)",
    },
}


@dataclass
class QuickProjectOutcome:
    kind: Literal["none", "reply", "create", "revise"]
    message: str = ""
    draft: dict[str, Any] = field(default_factory=dict)


def quick_project_enabled() -> bool:
    return os.getenv("LOCAL_AGENT_QUICK_PROJECT", "1").strip().lower() not in {"0", "false", "no", "off"}


def detect_language(text: str) -> str:
    """The language the text is written in. Used to parse the request, not to choose the reply language."""
    return "zh" if _CJK_RE.search(str(text or "")) else "en"


def display_language(fallback: str | None = None, text: str | None = None) -> str:
    """Language of the card, buttons and replies: Settings → Language.

    Only when no language is known at all does it fall back to the draft's
    language or the language of the text, as before the setting existed.
    """
    return current_language(text, fallback=fallback)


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


# V2.22.2.0: a file the user supplies is an input, not a deliverable ("数据是附件 x.csv").
_FILE_NAME = r"`?(?P<name>[A-Za-z0-9_\-一-鿿]+\.(?:xlsx|xls|csv|json|txt|md|docx|pdf|png))"
_INPUT_CUE_RE = re.compile(
    # An attachment word, or a data word followed by a linking word ("数据是 …", "data is in …"),
    # names an input. "生成 … 数据 x.csv" (data the project makes) does not.
    r"(?:(?:附件|attached|attachment)\s*[:：]?\s*(?:是|为|is)?\s*"
    r"|(?:数据文件|数据|原始数据|源数据|输入文件|输入|data\s+file|data|input\s+file|input|source\s+file|source\s+data)\s*"
    r"(?:是|为|在|来自|见|用|[:：]|is|are|in|from)(?:\s*(?:in|from|在|来自))?\s*(?:附件|attached|attachment)?\s*[:：]?\s*)" + _FILE_NAME,
    re.IGNORECASE)


def input_files(text: str, attachments: list[str] | None = None) -> set[str]:
    names = {match.group("name") for match in _INPUT_CUE_RE.finditer(str(text or ""))}
    names.update(str(name).rsplit("/", 1)[-1] for name in (attachments or []) if name)
    return names


def output_files(names: list[str], text: str, attachments: list[str] | None = None) -> list[str]:
    inputs = input_files(text, attachments)
    return [name for name in dict.fromkeys(names) if name not in inputs]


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
    shown = display_language(text=raw)
    return {"name": (name or _TEXT[shown]["default_name"])[:60], "objective": objective,
            "deliverables": output_files(_files(raw), raw), "lang": shown, "requirements": req.split_requirements(objective),
            "inputs": sorted(input_files(raw))}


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
    # Backticks keep underscores in file names from being rendered as italics.
    files = ("、" if lang == "zh" else ", ").join(f"`{name}`" for name in (draft.get("deliverables") or [])) or t["files_tbd"]
    checklist = ""
    if draft.get("requirements"):
        checklist = f"**{t['checklist']}**\n" + "\n".join(
            f"- **R{index}** {text}" for index, text in enumerate(draft["requirements"], 1)) + "\n\n"
    inputs_block = render_inputs(draft)
    changes = ""
    if draft.get("changes"):
        changes = f"**{t['changes']}**\n" + "\n".join(f"- {line}" for line in draft["changes"]) + "\n\n"
    playbook = draft.get("playbook") or {}
    playbook_line = (t["playbook"].format(name=playbook.get("name"), count=playbook.get("success_count") or 1) + "\n\n") if playbook else ""
    return (
        f"{t['draft_intro']}\n\n"
        f"- **{t['name']}**{colon}{draft.get('name')}\n"
        f"- **{t['objective']}**{colon}{draft.get('objective')}\n"
        f"- **{t['files']}**{colon}{files}\n\n"
        f"{inputs_block}{checklist}{changes}{playbook_line}"
        f"{t['draft_actions']}"
    )


_NO_PLAYBOOK_RE = re.compile(r"^\s*(?:不用|不要|不使用|别用)\s*playbook[。.!！\s]*$|^\s*(?:no|without|skip)\s+(?:the\s+)?playbook[.!\s]*$", re.IGNORECASE)


def attach_playbook(draft: dict[str, Any]) -> dict[str, Any]:
    """Offer a saved Playbook on the card when the draft matches one (best effort)."""
    if draft.get("playbook_declined"):
        return draft
    try:
        from .playbooks import find_match
        match = find_match(draft.get("name") or "", draft.get("objective") or "", draft.get("requirements") or [])
    except Exception:
        match = None
    if match:
        draft["playbook"] = match
    else:
        draft.pop("playbook", None)
    return draft


def planning_instruction(draft: dict[str, Any]) -> str:
    """The turn handed to the Main Agent after creation.

    The routing keywords stay Chinese because the bound-Project routing and
    planning-profile detectors key on them; the task language follows the
    user's language via the explicit note.
    """
    files = ", ".join(draft.get("deliverables") or [])
    tail = f"交付文件：{files}。" if files else ""
    name = project_text_language_name() or ("English" if draft.get("lang") == "en" else "")
    language_note = f" Write task names and descriptions in {name}." if name else ""
    checklist = ""
    if draft.get("requirements"):
        checklist = (
            "\n\n用户已确认的需求清单：\n" + req.format_checklist(draft["requirements"]) +
            "\n\n每个任务的 requirements 字段写它负责的需求编号（例如 [\"R1\",\"R3\"]），每条需求至少由一个任务负责。"
            "系统会把对应需求的原文追加到任务描述里，所以任务描述只需写清做法，不必重复需求原文。"
            "读取其他任务产出文件的任务，要在 dependencies 里依赖产出它的任务。"
        )
    return f"为本项目制定任务计划并开始执行本项目：{draft.get('objective')}。{tail}{language_note}{checklist}"


def handle_turn(chat: dict[str, Any], text: str) -> QuickProjectOutcome:
    """Decide what the quick-start flow does with this message.

    Mutates chat[DRAFT_KEY]; the caller persists the chat. Only call this for
    chats that are not bound to a Project.
    """
    lang = detect_language(text)
    draft = chat.get(DRAFT_KEY)
    if isinstance(draft, dict):
        # A bare "yes"/"cancel" carries no language signal; keep the draft's language.
        draft_lang = display_language(fallback=draft.get("lang") or lang)
        if is_cancel(text):
            chat.pop(DRAFT_KEY, None)
            return QuickProjectOutcome("reply", _TEXT[draft_lang]["cancelled"])
        draft = attach_inputs(dict(draft), chat)
        chat[DRAFT_KEY] = draft
        picked = pick_input(draft, text)
        if picked is not None:
            chat[DRAFT_KEY] = picked
            return QuickProjectOutcome("reply", _TEXT[draft_lang]["chosen"] + "\n\n" + render_draft(picked), picked)
        last = next((m for m in reversed(chat.get("messages") or []) if m.get("role") == "user"), {})
        if last.get("context_files") and len(_FILLER_RE.sub("", str(text or "")).strip()) <= 20 and not is_affirmative(text):
            # A file sent with a short note ("数据文件") is an upload, not a change to the draft.
            return QuickProjectOutcome("reply", _TEXT[draft_lang]["received"] + "\n\n" + render_draft(draft), draft)
        if is_affirmative(text):
            if input_resolver.unresolved(draft.get("input_files") or []):
                # V2.22.3.0: no project without its input data; a Specialist would otherwise invent it.
                return QuickProjectOutcome("reply", _TEXT[draft_lang]["blocked"] + "\n\n" + render_draft(draft), draft)
            chat.pop(DRAFT_KEY, None)
            return QuickProjectOutcome("create", "", draft)
        draft = dict(draft)
        draft["lang"] = draft_lang  # a language switched mid-draft applies to the re-rendered card
        if _NO_PLAYBOOK_RE.match(text):
            draft.pop("playbook", None)
            draft["playbook_declined"] = True
            chat[DRAFT_KEY] = draft
            return QuickProjectOutcome("reply", _TEXT[draft_lang]["playbook_off"] + "\n\n" + render_draft(draft), draft)
        replaced = replaced_checklist(text)
        if replaced is not None:
            # The card's editor sends the whole checklist: apply it exactly.
            previous = dict(draft)
            draft["requirements"] = replaced or list(draft.get("requirements") or [])
            draft["changes"] = describe_changes(previous, draft)
            attach_playbook(draft)
            chat[DRAFT_KEY] = draft
            return QuickProjectOutcome("reply", render_draft(draft), draft)
        if fast_path_enabled() and is_fast_path_request(text):
            # A complete new project request replaces the pending card.
            new_draft = attach_playbook(extract_draft(text))
            new_draft["status"] = "awaiting_confirmation"
            chat[DRAFT_KEY] = new_draft
            return QuickProjectOutcome("reply", render_draft(new_draft), new_draft)
        if req.is_exact_edit(text):
            # "删除 R3" says exactly what to do: apply it without a model call.
            previous = dict(draft)
            draft["requirements"], _action = req.apply_edit(list(draft.get("requirements") or []), text)
            draft["changes"] = describe_changes(previous, draft)
            attach_playbook(draft)
            chat[DRAFT_KEY] = draft
            return QuickProjectOutcome("reply", render_draft(draft), draft)
        # V2.22.2.0: any other message about a pending draft (a change, a question, a new
        # idea) is understood by the Main Agent, which sends back the complete revised
        # draft through propose_project. No regex decides what the user meant.
        chat[DRAFT_KEY] = draft
        return QuickProjectOutcome("revise", "", draft)

    # Fast path only: an explicit project request that already carries a clear
    # requirement in this one message gets an instant card without a model call.
    # Everything else (vague wording, questions, "just create it" after a
    # discussion, any other language) goes to the Main Agent, which understands
    # the meaning and context and calls the propose_project tool.
    if not fast_path_enabled() or not is_fast_path_request(text):
        return QuickProjectOutcome("none")
    new_draft = attach_inputs(attach_playbook(extract_draft(text)), chat)
    new_draft["status"] = "awaiting_confirmation"
    chat[DRAFT_KEY] = new_draft
    return QuickProjectOutcome("reply", render_draft(new_draft), new_draft)


def fast_path_enabled() -> bool:
    """The keyword path skips the model; off by default since V2.22.2.0 because it
    cannot understand the request (it copied the message as the goal and listed the
    input data as a deliverable)."""
    return os.getenv("LOCAL_AGENT_QUICK_PROJECT_FAST_PATH", "0").strip().lower() in {"1", "true", "yes", "on"}


def fallback_draft(text: str) -> dict[str, Any] | None:
    """A first project request the model did not turn into a draft: the keyword draft."""
    if not is_fast_path_request(text):
        return None
    draft = attach_playbook(extract_draft(text))
    draft["status"] = "awaiting_confirmation"
    draft["source"] = "fallback"
    return draft


def fallback_draft_for_chat(chat: dict[str, Any], text: str) -> dict[str, Any] | None:
    draft = fallback_draft(text)
    return attach_inputs(draft, chat) if draft else None


def fallback_revision(chat: dict[str, Any], text: str) -> dict[str, Any] | None:
    """A change the model did not turn into a revised draft: the old line edit, marked."""
    draft = chat.get(DRAFT_KEY)
    if not isinstance(draft, dict) or str(text or "").strip().endswith(("?", "？")):
        return None
    previous = dict(draft)
    revised = dict(draft)
    items, action = req.apply_edit(list(draft.get("requirements") or []), text)
    revised["requirements"] = items
    if action == "added":
        revised["deliverables"] = list(dict.fromkeys([*(draft.get("deliverables") or []), *output_files(_files(text), text)]))
    revised["changes"] = describe_changes(previous, revised) + [_TEXT[revised.get("lang") or "zh"]["fallback_note"]]
    revised["status"] = "awaiting_confirmation"
    attach_playbook(revised)
    revised = attach_inputs(revised, chat)
    chat[DRAFT_KEY] = revised
    return revised


def describe_changes(previous: dict[str, Any], draft: dict[str, Any]) -> list[str]:
    """What changed between two drafts, as short lines for the card."""
    zh = (draft.get("lang") or "zh") != "en"
    lines: list[str] = []
    if previous.get("name") != draft.get("name") and previous.get("name"):
        lines.append((f"项目名称：{previous.get('name')} → {draft.get('name')}") if zh else f"Name: {previous.get('name')} → {draft.get('name')}")
    old_items = list(previous.get("requirements") or [])
    new_items = list(draft.get("requirements") or [])
    for index in range(max(len(old_items), len(new_items))):
        before = old_items[index] if index < len(old_items) else None
        after = new_items[index] if index < len(new_items) else None
        if before == after:
            continue
        code = f"R{index + 1}"
        if before is None:
            lines.append(f"新增 {code}：{after}" if zh else f"Added {code}: {after}")
        elif after is None:
            lines.append(f"删除原 {code}：{before}" if zh else f"Removed former {code}: {before}")
        else:
            lines.append(f"修改 {code}：{after}" if zh else f"Changed {code}: {after}")
    added = [name for name in draft.get("deliverables") or [] if name not in (previous.get("deliverables") or [])]
    removed = [name for name in previous.get("deliverables") or [] if name not in (draft.get("deliverables") or [])]
    if added:
        lines.append(("新增交付文件：" if zh else "New deliverables: ") + ", ".join(added))
    if removed:
        lines.append(("移除交付文件：" if zh else "Removed deliverables: ") + ", ".join(removed))
    return lines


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
    "shows the user a confirmation card with Confirm/Cancel buttons and creates the project only after the user confirms. "
    "When a draft is already pending and the user asks for a change, call this again with the COMPLETE revised draft "
    "(every field, not only the change)."
)
PROPOSE_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "description": "Short project name in the user's language."},
        "objective": {"type": "string", "description": (
            "What must be done, written in the user's language. Keep every requirement the user stated in this chat "
            "with its exact scope (which tables, files or rows; filters; column order; format). Do not add work "
            "the user did not ask for (e.g. do not turn 'export the data' into 'export the schema')."
        )},
        "deliverables": {"type": "array", "items": {"type": "string"}, "description": (
            "Files the project must PRODUCE, e.g. sales_report.xlsx. Never the input data the user supplies or attaches. "
            "Include new outputs a change implies (e.g. a second model's results file). Empty if the user named none.")},
        "inputs": {"type": "array", "items": {"type": "string"}, "description": "File names the user supplies as input data. Empty if none."},
        "requirements": {"type": "array", "items": {"type": "string"}, "description": (
            "The checklist the user confirms: one short, checkable item per requirement, in the user's language, "
            "copying their numbers, names, formats and limits exactly (e.g. '生成 200 行，其中 5 行重复', '日期格式 YYYY-MM-DD', "
            "'README 只写实际生成的内容'). Include every requirement stated in this chat; add none of your own."
        )},
    },
    "required": ["name", "objective"],
}

PROMPT_RULE = (
    "\nPROJECT START: This Chat is not bound to a Project. If the user wants something done as a project, "
    "understand that from meaning and context (any wording or language), then call propose_project with a name, "
    "the full objective in the user's language (merge all requirements from this conversation, keep their exact scope, "
    "add nothing they did not ask for), deliverable file names, and requirements: the checklist of short checkable items "
    "(numbers, formats and limits copied exactly). If the goal or "
    "deliverable is unclear, ask one short clarifying question first. Never claim a project was created; the user "
    "confirms on a card and the backend creates it. Do not use Discovery, Proposal or create_project for this."
)


def draft_from_tool_args(args: dict[str, Any], user_text: str = "", previous: dict[str, Any] | None = None,
                         attachments: list[str] | None = None) -> dict[str, Any]:
    objective = str(args.get("objective") or "").strip()
    raw_deliverables = args.get("deliverables") or []
    if isinstance(raw_deliverables, str):
        raw_deliverables = re.split(r"[,，、\s]+", raw_deliverables)
    deliverables = [str(item).strip() for item in raw_deliverables if str(item).strip()]
    deliverables = list(dict.fromkeys([*deliverables, *_files(objective)]))
    context = " ".join([objective, user_text, str((previous or {}).get("objective") or "")])
    named_inputs = args.get("inputs") or []
    if isinstance(named_inputs, str):
        named_inputs = re.split(r"[,，、\s]+", named_inputs)
    named = {Path(str(item).strip()).name for item in named_inputs if str(item).strip() and "." in str(item)}
    inputs = sorted(input_files(context, attachments) | named | set((previous or {}).get("inputs") or []))
    deliverables = [name for name in deliverables if name not in inputs]
    lang = display_language(fallback=(previous or {}).get("lang"), text=user_text or objective)
    requirement_items = req.normalize_requirements(args.get("requirements")) or req.split_requirements(objective)
    draft = attach_playbook({
        "name": (str(args.get("name") or "").strip() or _TEXT[lang]["default_name"])[:60],
        "objective": objective,
        "deliverables": deliverables,
        "requirements": requirement_items,
        "lang": lang,
        "status": "awaiting_confirmation",
        "source": "main_agent",
        "inputs": inputs,
    })
    if previous:
        draft["changes"] = describe_changes(previous, draft)
        if previous.get("playbook_declined"):
            draft["playbook_declined"] = True
            draft.pop("playbook", None)
    return draft


def register_propose_tool(manager: Any, chat: dict[str, Any], *, user_text: str, on_draft,
                          attachments: list[str] | None = None) -> None:
    """Register propose_project on a ToolManager; on_draft(draft) persists it."""
    def propose(args: dict[str, Any]) -> dict[str, Any]:
        previous = chat.get(DRAFT_KEY) if isinstance(chat.get(DRAFT_KEY), dict) else None
        draft = draft_from_tool_args(args or {}, user_text, previous=previous, attachments=attachments)
        draft = attach_inputs(draft, chat)
        if not draft["objective"]:
            raise ValueError("objective is required: describe what the project must do.")
        chat[DRAFT_KEY] = draft
        on_draft(draft)
        return {
            "status": "awaiting_user_confirmation",
            "draft": {k: draft[k] for k in ("name", "objective", "deliverables", "requirements")},
            "changes": draft.get("changes") or [],
            "instruction": "A confirmation card is now shown to the user. Do not create the project and do not call "
                           "other tools. Reply with one short sentence asking the user to review and confirm the card.",
        }

    manager.register(PROPOSE_TOOL_NAME, PROPOSE_TOOL_DESCRIPTION, PROPOSE_TOOL_SCHEMA, propose)


def card_actions(draft: dict[str, Any]) -> list[dict[str, Any]]:
    """Buttons for the confirmation card; each sends its message as a normal chat turn.

    The edit button opens an inline editor; saving it sends the whole checklist
    as one message ("需求清单：\nR1. …"), which replaces the pending checklist.
    """
    requirements = list(draft.get("requirements") or [])
    if (draft.get("lang") or "zh") == "en":
        return [
            {"type": "quick_project.confirm", "label": "Confirm and start", "message": "confirm"},
            {"type": "quick_project.edit_requirements", "label": "Edit checklist", "requirements": requirements,
             "message_prefix": "Requirement checklist:"},
            # V2.22.7.1: say what is cancelled (it was "Cancel" next to the editor's own "Cancel"), and ask first.
            {"type": "quick_project.cancel", "label": "Discard draft", "message": "cancel",
             "confirm_text": "Discard this project draft? No project has been created yet; this cannot be undone."},
        ]
    return [
        {"type": "quick_project.confirm", "label": "确认开始", "message": "确认"},
        {"type": "quick_project.edit_requirements", "label": "编辑需求清单", "requirements": requirements,
         "message_prefix": "需求清单："},
        {"type": "quick_project.cancel", "label": "放弃立项", "message": "取消",
         "confirm_text": "放弃这份立项草稿？项目还没有创建，放弃后无法恢复。"},
    ]


_REPLACE_RE = re.compile(r"^\s*(?:需求清单|Requirement checklist)\s*[:：]\s*\n(?P<body>.*)\Z", re.DOTALL | re.IGNORECASE)


def replaced_checklist(text: str) -> list[str] | None:
    """The full checklist sent by the card's editor, or None for other messages."""
    match = _REPLACE_RE.match(text or "")
    if not match:
        return None
    return req.normalize_requirements(match.group("body").splitlines())


def revision_rule(draft: dict[str, Any]) -> str:
    """The Main Agent's instruction while a draft waits for confirmation."""
    shown = {key: draft.get(key) for key in ("name", "objective", "deliverables", "requirements")}
    import json as _json
    return (
        "\nPROJECT DRAFT PENDING CONFIRMATION (not created yet):\n" + _json.dumps(shown, ensure_ascii=False, indent=1) +
        "\nThe user's message is about this draft. Understand it in context:\n"
        "- A change (\"R5 改成…\", \"also do X\", \"use method Y instead\", \"drop Z\"): call propose_project with the COMPLETE "
        "revised draft. Rewrite the affected requirement(s) in place instead of appending the user's sentence; update every "
        "requirement, deliverable and the objective that the change affects (e.g. a second model means the forecast, the "
        "outputs, the report and the QA all cover both); keep everything else word for word. Requirements are short, "
        "checkable items; never list the project name or the input data file as a requirement or deliverable.\n"
        "- A question or something unclear: answer or ask ONE short question; do not call the tool.\n"
        "Do not create the project; the user confirms on the card."
    )


# --- V2.22.2.1: a focused drafting call ---------------------------------------------------------
# The general Main Agent turn (≈10k-token prompt, 22 tools, older governance rules) let a 4B
# model answer "do you authorise a formal Project? priority? deadline?" instead of calling
# propose_project. Drafting is one narrow job, so it gets one narrow call: a short prompt and
# a JSON schema the model must fill (Ollama structured output).

DRAFTER_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["propose", "reply"]},
        "reply": {"type": "string"},
        "name": {"type": "string"},
        "objective": {"type": "string"},
        "deliverables": {"type": "array", "items": {"type": "string"}},
        "inputs": {"type": "array", "items": {"type": "string"}},
        "requirements": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["action"],
}

DRAFTER_SYSTEM = (
    "You prepare a project draft that the user confirms on a card. Answer with JSON only, matching the schema.\n"
    "action=\"propose\": fill name, objective, deliverables and requirements.\n"
    "- name: the project name the user gave, else a short one.\n"
    "- objective: 1-3 sentences in the user's language: what the project does and which data it uses (file, grain, meaning of key columns).\n"
    "- requirements: the checklist Tasks and QA are checked against. One short, checkable item per distinct requirement, "
    "in the user's language. Split run-on text into separate items (each analysis step, each constraint, each output, the report, the final QA). "
    "Copy numbers, file names, column names, baselines, methods and limits exactly. Do not list the project name or the data description as a requirement. "
    "Add nothing the user did not ask for.\n"
    "- deliverables: only files the project PRODUCES. Never the input data file the user supplies or attaches.\n"
    "- inputs: the file names the user supplies as data (e.g. the CSV they name or attach); empty if none.\n"
    "If a CURRENT DRAFT is given and the user asks for a change: return the COMPLETE revised draft. Rewrite the affected items in place "
    "(never paste the user's sentence as a new item); update every item, deliverable and the objective that the change affects "
    "(e.g. a second forecasting model means the forecast item, its output files, the report item and the QA item all cover both models); "
    "keep every other item word for word.\n"
    "action=\"reply\": when the message is a question or too unclear to change the draft; put a short answer or ONE question in reply."
)


def project_text_language() -> str:
    """Language of the project text the models write: name, objective, checklist, plan, Task names and briefs.

    V2.22.11.0: follows Settings → Language by default ("display" → "zh" or "en"), so a Chinese interface no
    longer shows Chinese notices around English Task names. LOCAL_AGENT_PROJECT_TEXT_LANGUAGE=en keeps
    everything in English as before (V2.22.2.2); "user" keeps the user's own language."""
    value = os.getenv("LOCAL_AGENT_PROJECT_TEXT_LANGUAGE", "display").strip().lower()
    if value in {"user", "auto", "same"}:
        return "user"
    if value == "en":
        return "en"
    if value == "zh":
        return "zh"
    from ..core.language import is_zh
    return "zh" if is_zh() else "en"


def project_text_language_name() -> str:
    """The language name for prompts, or "" when the user's own language is kept."""
    return {"en": "English", "zh": "Simplified Chinese"}.get(project_text_language(), "")


def language_rule(name: str) -> str:
    return (f"\nLANGUAGE: write name, objective, requirements and reply in {name}, translating the user's words faithfully. "
            "Keep file names, column names, category values (e.g. 社区, 堂食, 商场), numbers and units exactly as the user wrote them.")


ENGLISH_RULE = language_rule("English")


_QUESTION_RE = re.compile(
    r"[?？]\s*$|[吗呢么]\s*[。.!！]?\s*$|^\s*(?:什么|怎么|如何|为什么|为何|是否|能否|可不可以|要不要|需不需要|有没有|哪|which|what|how|why|should|can|could|would|is|are|do|does)\b",
    re.IGNORECASE)


def is_question(text: str) -> bool:
    """V2.22.2.3: only a question may be answered without a draft. The model once replied
    "I will revise the draft …" to a change request and changed nothing."""
    return bool(_QUESTION_RE.search(str(text or "").strip()))


def drafter_schema(allow_reply: bool) -> dict[str, Any]:
    if allow_reply:
        return DRAFTER_SCHEMA
    properties = {key: value for key, value in DRAFTER_SCHEMA["properties"].items() if key != "reply"}
    properties["action"] = {"type": "string", "enum": ["propose"]}
    return {"type": "object", "properties": properties,
            "required": ["action", "name", "objective", "deliverables", "requirements"]}


def drafter_messages(text: str, previous: dict[str, Any] | None = None, history: list[str] | None = None,
                     allow_reply: bool = True) -> list[dict[str, str]]:
    import json as _json
    parts = []
    if history:
        parts.append("EARLIER IN THIS CHAT:\n" + "\n".join(history[-6:]))
    if previous:
        shown = {key: previous.get(key) for key in ("name", "objective", "deliverables", "requirements")}
        parts.append("CURRENT DRAFT:\n" + _json.dumps(shown, ensure_ascii=False, indent=1))
    parts.append("USER MESSAGE:\n" + str(text or "").strip())
    if not allow_reply:
        parts.append("MODE: this message is a request, not a question. Return action=\"propose\" with the COMPLETE draft"
                     + (" revised as asked" if previous else "") + ". Do not describe what you will do; do it.")
    name = project_text_language_name()
    system = DRAFTER_SYSTEM + (language_rule(name) if name else "")
    if name:
        system = system.replace("in the user's language", f"in {name}")
    return [{"role": "system", "content": system}, {"role": "user", "content": "\n\n".join(parts)}]


def parse_drafter_reply(content: str, allow_reply: bool = True) -> dict[str, Any] | None:
    """The model's JSON, or None when it is unusable."""
    import json as _json
    text = str(content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        data = _json.loads(text)
    except ValueError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if not match:
            return None
        try:
            data = _json.loads(match.group(0))
        except ValueError:
            return None
    if not isinstance(data, dict):
        return None
    if data.get("action") == "reply":
        return data if allow_reply and str(data.get("reply") or "").strip() else None
    items = req.normalize_requirements(data.get("requirements"))
    if not str(data.get("objective") or "").strip() or not items:
        return None
    return {**data, "action": "propose", "requirements": items}


def same_draft(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return all(a.get(key) == b.get(key) for key in ("name", "requirements", "deliverables"))



# --- V2.22.3.0: input files the user names are found, checked and confirmed --------------------

_PICK_RE = re.compile(r"^\s*(?:用|选|选择|使用|就用|use|choose|pick|take)?\s*(?:第\s*)?#?\s*(\d{1,2})\s*(?:个|号|份)?\s*(?:吧|文件)?[。.!！\s]*$", re.IGNORECASE)


def input_names(draft: dict[str, Any], chat: dict[str, Any]) -> list[str]:
    """The files this project reads: the ones named as data, plus everything attached in this chat."""
    names = list(dict.fromkeys(str(name) for name in (draft.get("inputs") or []) if name))
    for path in input_resolver._chat_files(chat):
        name = input_resolver.base_name(path.name)
        if name not in names:
            names.append(name)
    return names


def attach_inputs(draft: dict[str, Any], chat: dict[str, Any]) -> dict[str, Any]:
    """Resolve every input file of the draft; keep the user's earlier choices."""
    if not isinstance(draft, dict):
        return draft
    choices = dict(draft.get("input_choices") or {})
    resolved = []
    for name in input_names(draft, chat):
        chosen_path = choices.get(name)
        if chosen_path and Path(chosen_path).is_file():
            try:
                profile = input_resolver.file_profile(Path(chosen_path))
            except OSError:
                profile = None
            if profile:
                previous = next((item for item in draft.get("input_files") or [] if item.get("name") == name), {})
                source = ((previous.get("chosen") or {}).get("source")) or "workspace"
                resolved.append({"name": name, "status": "found", "chosen": {**profile, "path": chosen_path, "source": source,
                                                                          "file_name": Path(chosen_path).name}, "candidates": []})
                continue
        try:
            resolved.append(input_resolver.resolve(name, chat, chat.get("project_id")))
        except Exception:
            resolved.append({"name": name, "status": "missing", "chosen": None, "candidates": []})
    draft["inputs"] = [item["name"] for item in resolved]
    draft["input_files"] = resolved
    # A file the user supplies is never a deliverable, even if the objective mentions it.
    draft["deliverables"] = [name for name in draft.get("deliverables") or [] if name not in draft["inputs"]]
    return draft


def pick_input(draft: dict[str, Any], text: str) -> dict[str, Any] | None:
    """A numbered choice ("1", "用第 2 个") for a pending input; None for any other message."""
    match = _PICK_RE.match(text or "")
    if not match:
        return None
    choices = input_resolver.numbered_choices(draft.get("input_files") or [])
    number = int(match.group(1))
    for index, item, candidate in choices:
        if index == number:
            updated = dict(draft)
            updated["input_choices"] = {**(draft.get("input_choices") or {}), item["name"]: candidate["path"]}
            updated["input_files"] = [
                {**entry, "status": "found", "chosen": candidate, "candidates": []} if entry.get("name") == item["name"] else entry
                for entry in draft.get("input_files") or []]
            return updated
    return None


def render_inputs(draft: dict[str, Any]) -> str:
    items = draft.get("input_files") or []
    if not items:
        return ""
    lang = draft.get("lang") or "zh"
    t, zh = _TEXT[lang], lang == "zh"
    lines = [f"**{t['inputs']}**"]
    numbers = {(id(item), candidate["path"]): number for number, item, candidate in input_resolver.numbered_choices(items)}
    for item in items:
        status = item.get("status")
        if status == "found":
            lines.append(f"- ✓ `{item['name']}` — {t['input_found']}（{input_resolver.describe_file(item['chosen'], zh)}）"
                         if zh else f"- ✓ `{item['name']}` — {t['input_found']} ({input_resolver.describe_file(item['chosen'], zh)})")
        elif status == "missing":
            lines.append(f"- ✗ `{item['name']}` — {t['input_missing']}")
        else:
            lines.append(f"- ? `{item['name']}` — {t['input_choose'] if status == 'choose' else t['input_confirm']}")
            for candidate in item.get("candidates") or []:
                number = numbers.get((id(item), candidate["path"]))
                lines.append(f"  {number}. `{candidate['file_name']}`（{input_resolver.describe_file(candidate, zh)}）"
                             if zh else f"  {number}. `{candidate['file_name']}` ({input_resolver.describe_file(candidate, zh)})")
    return "\n".join(lines) + "\n\n"
