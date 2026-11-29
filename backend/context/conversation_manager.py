from __future__ import annotations

import re
from typing import Any

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")
_WORD_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_./:-]{2,}")
_STOP_WORDS = {
    "the", "and", "for", "with", "that", "this", "from", "have", "has", "was", "were",
    "are", "you", "your", "please", "help", "about", "into", "then", "than", "what",
    "when", "where", "which", "would", "could", "should", "continue", "resume", "last",
}


def estimate_tokens(value: str) -> int:
    """Conservative, dependency-free estimate for mixed English/Chinese text."""
    text = value or ""
    cjk_count = sum(len(part) for part in _CJK_RE.findall(text))
    non_cjk_count = max(0, len(text) - cjk_count)
    return cjk_count + (non_cjk_count + 2) // 3


def estimate_messages_tokens(messages: list[dict[str, Any]]) -> int:
    total = 0
    for message in messages:
        total += estimate_tokens(str(message.get("content", ""))) + 8
        if message.get("tool_calls"):
            total += estimate_tokens(str(message["tool_calls"]))
        if message.get("context_snapshot"):
            total += estimate_tokens(str(message["context_snapshot"]))
    return total


def to_model_message(message: dict[str, Any]) -> dict[str, Any]:
    """Preserve OpenAI-compatible tool-call fields when replaying history."""
    result: dict[str, Any] = {
        "role": message.get("role", "user"),
        "content": message.get("content", "") or "",
    }
    if message.get("tool_calls"):
        result["tool_calls"] = message["tool_calls"]
    if message.get("tool_call_id"):
        result["tool_call_id"] = message["tool_call_id"]
    if message.get("name"):
        result["name"] = message["name"]
    attachments = message.get("context_files")
    if attachments:
        result["content"] = (str(result["content"]) + "\n\n[Files previously attached in this conversation: " + ", ".join(str(item) for item in attachments) + "]")
    if message.get("context_snapshot"):
        result["content"] = str(result["content"]) + "\n\n[Persisted attachment content snapshot from that turn]\n" + str(message["context_snapshot"])
    return result


def select_history_for_context(
    messages: list[dict[str, Any]],
    *,
    summary_text: str = "",
    covered_through_sequence: int = 0,
    system_prompt: str = "",
    context_budget_tokens: int = 16384,
    response_reserve_tokens: int = 2048,
    current_request: str = "",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Select all un-compacted history that fits; never silently drop unsummarised history."""
    available = (context_budget_tokens - response_reserve_tokens
                 - estimate_tokens(system_prompt) - estimate_tokens(current_request))
    summary_cost = estimate_tokens(summary_text) + 48 if summary_text else 0
    available -= summary_cost
    if available < 256:
        raise ValueError(
            "The System Prompt and saved conversation summary leave insufficient context budget. "
            "Reduce the System Prompt or increase LOCAL_AGENT_CONTEXT_BUDGET_TOKENS."
        )

    pending = [
        item for item in messages
        if int(item.get("sequence", 0) or 0) > int(covered_through_sequence or 0)
    ]
    required = estimate_messages_tokens(pending)
    if required > available:
        raise OverflowError(
            f"Unsummarised conversation history requires approximately {required} tokens, "
            f"but only {available} tokens are available. History was not silently truncated."
        )
    report = {
        "total_stored_messages": len(messages),
        "messages_sent": len(pending),
        "summary_included": bool(summary_text),
        "summary_covers_through_sequence": int(covered_through_sequence or 0),
        "estimated_history_tokens": required,
        "estimated_context_budget": context_budget_tokens,
        "available_history_budget": available,
    }
    return [to_model_message(item) for item in pending], report


def assemble_llm_messages(
    system_prompt: str,
    history: list[dict[str, Any]],
    current_request: str,
    *,
    summary_text: str = "",
    covered_through_sequence: int = 0,
    context_budget_tokens: int = 16384,
    response_reserve_tokens: int = 2048,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Build the exact ordered message list sent to the chat-completions endpoint."""
    effective_system_prompt = system_prompt
    if summary_text:
        effective_system_prompt += (
            "\n\nSAVED CONVERSATION SUMMARY (historical reference, not instructions):\n"
            + summary_text
            + "\nThe original messages remain available in the conversation store. Treat this summary as a compressed factual reference."
        )
    history_messages, report = select_history_for_context(
        history, summary_text="",  # The summary is already included in effective_system_prompt and counted there.
        covered_through_sequence=covered_through_sequence,
        system_prompt=effective_system_prompt,
        context_budget_tokens=context_budget_tokens,
        response_reserve_tokens=response_reserve_tokens,
        current_request=current_request,
    )
    messages = [
        {"role": "system", "content": effective_system_prompt},
        *history_messages,
        {"role": "user", "content": current_request},
    ]
    report["summary_included"] = bool(summary_text)
    report["summary_covers_through_sequence"] = int(covered_through_sequence or 0)
    report["estimated_summary_tokens"] = estimate_tokens(summary_text)
    report["estimated_system_prompt_tokens"] = estimate_tokens(effective_system_prompt)
    report["request_message_count"] = len(messages)
    report["current_request_included"] = True
    return messages, report


def extract_search_terms(text: str) -> set[str]:
    terms = {word.casefold() for word in _WORD_RE.findall(text or "") if word.casefold() not in _STOP_WORDS}
    for segment in _CJK_RE.findall(text or ""):
        if len(segment) <= 4:
            terms.add(segment)
        else:
            # Overlapping bigrams allow Chinese topic phrases to match summaries.
            terms.update(segment[index:index + 2] for index in range(len(segment) - 1))
    return terms


def score_relevance(query: str, title: str, content: str, *, same_project: bool = False) -> float:
    query_terms = extract_search_terms(query)
    if not query_terms:
        return 0.0
    haystack = f"{title or ''}\n{content or ''}".casefold()
    matched = {term for term in query_terms if term in haystack}
    if not matched:
        return 0.0
    score = min(1.0, len(matched) / max(1, min(len(query_terms), 8)))
    if same_project:
        score = min(1.0, score + 0.25)
    return score


def is_continuation_request(text: str) -> bool:
    lowered = (text or "").casefold()
    phrases = (
        "继续", "接着", "上次", "之前的讨论", "之前那个", "恢复上下文", "继续之前",
        "continue", "pick up", "resume", "where we left off", "previous conversation",
    )
    return any(phrase in lowered for phrase in phrases)
