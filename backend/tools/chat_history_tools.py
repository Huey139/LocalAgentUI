from __future__ import annotations

from typing import Any

from ..database import connect



def list_recent_chats(arguments: dict[str, Any], *, current_chat_id: str | None = None, project_id: str | None = None, scoped: bool = False) -> dict[str, Any]:
    """List chats only inside the trusted current Chat scope."""
    limit = max(1, min(int(arguments.get("limit", 20)), 100))
    scope_sql = " AND c.id<>? AND c.project_id IS ?" if scoped else ""
    params = (current_chat_id, project_id, limit) if scoped else (limit,)
    with connect() as conn:
        rows = conn.execute(
            """SELECT c.id AS chat_id, c.title, c.category, c.project_id,
                      c.created_at, c.updated_at,
                      COUNT(m.id) AS message_count,
                      substr(s.summary_text,1,3000) AS summary_text
               FROM sys_chats c
               LEFT JOIN sys_chat_messages m ON m.chat_id=c.id
               LEFT JOIN sys_chat_summaries s ON s.chat_id=c.id
               WHERE 1=1""" + scope_sql + """
               GROUP BY c.id
               ORDER BY c.updated_at DESC, c.created_at DESC
               LIMIT ?""",
            params,
        ).fetchall()
    return {"count": len(rows), "chats": [dict(row) for row in rows]}


def search_chat_history(arguments: dict[str, Any], *, current_chat_id: str | None = None, project_id: str | None = None, scoped: bool = False) -> dict[str, Any]:
    """Search persisted Chat titles and messages inside the trusted current Chat scope."""
    query = str(arguments.get("query") or "").strip()
    if not query:
        raise ValueError("A non-empty search query is required.")
    limit = max(1, min(int(arguments.get("limit", 20)), 100))
    pattern = f"%{query}%"
    scope_sql = " AND c.id<>? AND c.project_id IS ?" if scoped else ""
    params = (pattern, pattern, current_chat_id, project_id, limit) if scoped else (pattern, pattern, limit)
    with connect() as conn:
        rows = conn.execute(
            """SELECT c.id AS chat_id, c.title AS chat_title, c.project_id,
                      m.sequence, m.role, m.content, m.created_at
               FROM sys_chats c
               JOIN sys_chat_messages m ON m.chat_id=c.id
               WHERE (c.title LIKE ? OR m.content LIKE ?)""" + scope_sql + """
               ORDER BY m.created_at DESC, m.sequence DESC
               LIMIT ?""",
            params,
        ).fetchall()
    return {
        "query": query,
        "count": len(rows),
        "messages": [
            {
                "chat_id": row["chat_id"],
                "chat_title": row["chat_title"],
                "project_id": row["project_id"],
                "sequence": row["sequence"],
                "role": row["role"],
                "content": str(row["content"] or "")[:4000],
                "created_at": row["created_at"],
            }
            for row in rows
        ],
    }


def get_chat_history(arguments: dict[str, Any], *, current_chat_id: str | None = None, project_id: str | None = None, scoped: bool = False) -> dict[str, Any]:
    """Read a transcript only if it belongs to the trusted current Chat scope."""
    chat_id = str(arguments.get("chat_id") or "").strip()
    if not chat_id:
        raise ValueError("chat_id is required.")
    limit = max(1, min(int(arguments.get("limit", 100)), 200))
    with connect() as conn:
        chat = conn.execute(
            "SELECT id,title,category,project_id,created_at,updated_at FROM sys_chats WHERE id=?",
            (chat_id,),
        ).fetchone()
        if chat and scoped and (chat["id"] == current_chat_id or chat["project_id"] != project_id):
            raise PermissionError("Chat history access is restricted to other Chats in the current scope.")
        if not chat:
            raise KeyError(f"Chat '{chat_id}' was not found.")
        rows = conn.execute(
            """SELECT sequence,role,content,tool_calls_json,tool_call_id,name,created_at
               FROM sys_chat_messages WHERE chat_id=? ORDER BY sequence ASC LIMIT ?""",
            (chat_id, limit),
        ).fetchall()
    return {
        "chat": dict(chat),
        "count": len(rows),
        "messages": [dict(row) for row in rows],
    }


def register_chat_history_tools(manager: Any, *, current_chat_id: str | None = None, project_id: str | None = None, scoped: bool = False) -> None:
    # Scope values are captured from the validated current Chat by the backend;
    # they are never accepted from model-supplied tool arguments.
    manager.register(
        "list_recent_chats",
        "List recent persisted Chat conversations, including title, timestamps, message count and available rolling summary. Use this for broad requests such as 'what have we discussed before?' when the user has not supplied a topic keyword. Read-only.",
        {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
            },
            "required": [],
            "additionalProperties": False,
        },
        lambda args: list_recent_chats(args, current_chat_id=current_chat_id, project_id=project_id, scoped=scoped),
    )
    manager.register(
        "search_chat_history",
        "Search persisted conversations across all Chats by a concise keyword or phrase. Returns matching message excerpts with Chat IDs and timestamps. Read-only; use this when the user asks what was discussed previously or asks to find earlier decisions.",
        {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "description": "A concise keyword or exact phrase from the earlier discussion."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        lambda args: search_chat_history(args, current_chat_id=current_chat_id, project_id=project_id, scoped=scoped),
    )
    manager.register(
        "get_chat_history",
        "Read the ordered transcript of one exact Chat using its Chat ID. Includes user, assistant and tool messages and persisted tool-call metadata. Read-only.",
        {
            "type": "object",
            "properties": {
                "chat_id": {"type": "string", "minLength": 1},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 100},
            },
            "required": ["chat_id"],
            "additionalProperties": False,
        },
        lambda args: get_chat_history(args, current_chat_id=current_chat_id, project_id=project_id, scoped=scoped),
    )
