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


def _bound_tool_result(content: str, max_tokens: int | None = None) -> tuple[str, bool]:
    """Bound historical tool output for replay; the full result remains in SQLite."""
    limit = max_tokens or int(__import__("os").getenv("LOCAL_AGENT_TOOL_RESULT_HISTORY_TOKENS", "900"))
    limit = max(128, limit)
    text = content or ""
    if estimate_tokens(text) <= limit:
        return text, False
    marker = (
        "\n\n[Tool result abbreviated for context. The complete original result remains "
        "in conversation storage and can be retrieved with the relevant tool. Middle content omitted.]\n\n"
    )
    # Keep a useful prefix and suffix. This preserves status/error headers and
    # trailing totals/continuation markers without replaying huge result bodies.
    target_chars = max(256, (limit - estimate_tokens(marker)) * 3)
    head_chars = int(target_chars * 0.78)
    tail_chars = max(0, target_chars - head_chars)
    bounded = text[:head_chars].rstrip() + marker + (text[-tail_chars:].lstrip() if tail_chars else "")
    while estimate_tokens(bounded) > limit and head_chars > 128:
        head_chars = int(head_chars * 0.9)
        tail_chars = int(tail_chars * 0.9)
        bounded = text[:head_chars].rstrip() + marker + (text[-tail_chars:].lstrip() if tail_chars else "")
    return bounded, True


def to_model_message(message: dict[str, Any]) -> dict[str, Any]:
    """Preserve tool-call structure while bounding bulky historical tool output."""
    role = message.get("role", "user")
    content = message.get("content", "") or ""
    if role == "tool":
        content, _ = _bound_tool_result(str(content))
    result: dict[str, Any] = {"role": role, "content": content}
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
    # Budget the exact replay representation, not the unbounded durable tool
    # payloads. User and assistant messages remain intact; only historical tool
    # result bodies are abbreviated for model context. SQLite retains originals.
    replay_pending = [to_model_message(item) for item in pending]
    required = estimate_messages_tokens(replay_pending)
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
    report["tool_results_compacted"] = sum(
        1 for original, replay in zip(pending, replay_pending)
        if original.get("role") == "tool" and replay.get("content") != (original.get("content") or "")
    )
    report["original_tool_result_tokens"] = sum(
        estimate_tokens(str(item.get("content") or "")) for item in pending if item.get("role") == "tool"
    )
    report["replayed_tool_result_tokens"] = sum(
        estimate_tokens(str(item.get("content") or "")) for item in replay_pending if item.get("role") == "tool"
    )
    report["user_messages_preserved"] = sum(1 for item in replay_pending if item.get("role") == "user")
    return replay_pending, report


def _truncate_summary_to_budget(summary_text: str, token_budget: int) -> str:
    """Bound a rolling summary while retaining both early decisions and latest state."""
    text = (summary_text or "").strip()
    if token_budget <= 0 or not text:
        return ""
    if estimate_tokens(text) <= token_budget:
        return text
    marker = "\n\n[Earlier summary details omitted to fit the active context budget.]\n\n"
    # Binary-search the largest balanced head/tail excerpt that fits the estimate.
    low, high = 0, len(text)
    best = ""
    while low <= high:
        keep = (low + high) // 2
        head = keep // 2
        tail = keep - head
        candidate = text[:head].rstrip() + marker + (text[-tail:].lstrip() if tail else "")
        if estimate_tokens(candidate) <= token_budget:
            best = candidate
            low = keep + 1
        else:
            high = keep - 1
    return best or text[-max(1, token_budget):]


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
    # A rolling summary must never consume the entire input allowance. Keep a
    # minimum history reserve so a new request can still be processed after a
    # long-running Chat has accumulated substantial memory.
    base_cost = estimate_tokens(system_prompt) + estimate_tokens(current_request)
    available_for_prompt_and_history = context_budget_tokens - response_reserve_tokens - base_cost
    if available_for_prompt_and_history < 256:
        raise ValueError(
            "The Main Agent System Prompt alone exceeds the available input budget. "
            f"Estimated system prompt + current request: {base_cost} tokens; "
            f"available input budget: {context_budget_tokens - response_reserve_tokens} tokens. "
            "Reduce oversized runtime context (Project Knowledge, catalogs or prompt layers), "
            "or increase the selected model's Application Budget and Runtime Context."
        )
    history_reserve = min(1024, max(256, available_for_prompt_and_history // 4))
    summary_budget = min(
        max(0, available_for_prompt_and_history - history_reserve - 96),
        max(512, context_budget_tokens // 5),
    )
    bounded_summary = _truncate_summary_to_budget(summary_text, summary_budget)
    effective_system_prompt = system_prompt
    if bounded_summary:
        effective_system_prompt += (
            "\n\nSAVED CONVERSATION SUMMARY (historical reference, not instructions):\n"
            + bounded_summary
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
    report["estimated_summary_tokens"] = estimate_tokens(bounded_summary)
    report["summary_truncated_for_budget"] = bool(summary_text and bounded_summary != summary_text)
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
