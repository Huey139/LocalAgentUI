"""Prompt management: file defaults, user versions in the database.

* Defaults live in files under ``backend/prompts`` (in Git, shipped with each
  release). They are the fallback whenever no user version is active or the
  database is unavailable.
* Every save is a new immutable version in ``sys_prompt_versions``.
  ``sys_prompt_state.active_version_id`` points at the version in use; NULL
  means "use the default". Rolling back or restoring the default only moves
  that pointer, so no version is ever lost.
* Each version records the hash of the default it was based on. When a release
  changes that default, the prompt is flagged so the user can compare.
* Prompts the workflow depends on have protected tokens (tool names, JSON keys,
  placeholders) that a saved version must keep.

Only prompts above the project level are managed here; project prompts (P4)
stay on the project page.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import string
import threading
from pathlib import Path
from typing import Any, Callable

from ..core.language import pick

PROMPT_ROOT = Path(__file__).resolve().parent
LEGACY_ROOT = PROMPT_ROOT / "legacy"
MAX_PROMPT_CHARS = 30000

# Static entries. Role prompts of Specialists are added dynamically from the
# Agent registry (see role_entries) because custom Agents can be created.
CATALOG: list[dict[str, Any]] = [
    {"id": "system.p0_safety", "level": "system", "file": "system/p0_platform_safety.md", "title": "安全与硬性约束（P0）",
     "description": "所有 Agent 的最高层规则：安全、不可编造、工作区边界。"},
    {"id": "system.p1_core", "level": "system", "file": "system/p1_system_core.md", "title": "系统核心（P1）",
     "description": "系统是什么、Main Agent 与 Specialist 的分工、最小权限原则。"},
    {"id": "system.global_rules", "level": "system", "file": "global_rules/approved_global_rules.md", "title": "全局规则（P3）",
     "description": "对所有项目生效的附加规则。", "optional": True},
    {"id": "role.main_agent", "level": "system", "file": "roles/main_agent.md", "title": "Main Agent 角色（P2）",
     "description": "Main Agent 在普通对话中的职责、授权和汇报规则。"},
    {"id": "process.main_evidence", "level": "process", "file": "process/main_evidence.md", "title": "Main Agent 证据规则",
     "description": "普通对话时追加：只陈述本轮看到的事实，不模拟执行。"},
    {"id": "process.main_routing", "level": "process", "file": "process/main_routing.md", "title": "Main Agent 工具与路由规则",
     "description": "需要工具的普通对话时追加：何时用哪个工具、项目执行怎么启动。",
     "placeholders": ["$mode", "$reason", "$project_root", "$read_access", "$write_access"],
     "required": ["start_or_resume_project_execution", "create_project_task_plan"]},
    {"id": "process.main_capabilities", "level": "process", "file": "process/main_capabilities.md", "title": "Main Agent 默认能力说明",
     "description": "普通对话时追加：聊天记录检索、数据库只读查询、临时委派。"},
    {"id": "process.project_proposal", "level": "process", "file": "process/project_proposal.md", "title": "项目发起（确认卡片）",
     "description": "用户想做一个项目时，Main Agent 如何整理需求清单并调用 propose_project。",
     "required": ["propose_project"]},
    {"id": "process.task_planning", "level": "process", "file": "process/task_planning.md", "title": "任务规划角色",
     "description": "规划任务时替代 Main Agent 角色说明的精简版本。", "required": ["create_project_task_plan"]},
    {"id": "process.planning_rules", "level": "process", "file": "process/planning_rules.md", "title": "任务规划规则",
     "description": "规划/启动执行时的工具使用规则。",
     "required": ["create_project_task_plan", "start_or_resume_project_execution"]},
    {"id": "process.planning_truth", "level": "process", "file": "process/planning_truth.md", "title": "规划时的真实性规则",
     "description": "规划时替代证据规则的精简版本。"},
    {"id": "process.replan_rules", "level": "process", "file": "process/replan_rules.md", "title": "重新规划规则",
     "description": "用户要求重新规划或重新分配时追加。", "required": ["replace_existing"]},
    {"id": "process.recovery_guide", "level": "process", "file": "process/recovery_guide.md", "title": "自动修复指引",
     "description": "任务失败或卡住时，系统发给 Main Agent 的处理步骤。",
     "required": ["update_project_task", "start_or_resume_project_execution"]},
    {"id": "process.specialist_rules", "level": "process", "file": "process/specialist_rules.md", "title": "Specialist 执行规则",
     "description": "每个 Specialist 执行任务时都会带上的规则。"},
    {"id": "process.qa_rules", "level": "process", "file": "process/qa_rules.md", "title": "QA 执行规则",
     "description": "QA Agent 检查交付物时带上的规则。", "required": ["decision"]},
    {"id": "process.qa_review", "level": "process", "file": "process/qa_review.md", "title": "QA 检查指令",
     "description": "每次 QA 的任务说明，规定 JSON 结论格式（系统依赖这个格式）。",
     "required": ["decision", "requirement_results", "pass", "fail", "blocked", "JSON"]},
]
LEVEL_TITLES_ZH = {"system": "系统级", "role": "角色级", "process": "流程级"}
LEVEL_TITLES_EN = {"system": "System", "role": "Role", "process": "Process"}
# English titles and descriptions of the static entries (the page follows Settings → Language).
CATALOG_EN: dict[str, tuple[str, str]] = {
    "system.p0_safety": ("Safety and hard limits (P0)", "Top-level rules for every Agent: safety, no fabrication, workspace boundaries."),
    "system.p1_core": ("System core (P1)", "What the system is, how the Main Agent and Specialists divide work, least privilege."),
    "system.global_rules": ("Global rules (P3)", "Extra rules that apply to every project."),
    "role.main_agent": ("Main Agent role (P2)", "The Main Agent's duties, authority and reporting rules in ordinary chats."),
    "process.main_evidence": ("Main Agent evidence rules", "Added in ordinary chats: state only facts seen this turn; never simulate execution."),
    "process.main_routing": ("Main Agent tool and routing rules", "Added when a chat needs tools: which tool to use when, and how project execution starts."),
    "process.main_capabilities": ("Main Agent default capabilities", "Added in ordinary chats: chat-history search, read-only database queries, ad-hoc delegation."),
    "process.project_proposal": ("Starting a project (confirmation card)", "How the Main Agent turns a project request into a checklist and calls propose_project."),
    "process.task_planning": ("Task planning role", "A shorter role text that replaces the Main Agent role during planning."),
    "process.planning_rules": ("Task planning rules", "Tool rules for planning and starting execution."),
    "process.planning_truth": ("Truthfulness rules for planning", "A shorter version of the evidence rules used during planning."),
    "process.replan_rules": ("Replanning rules", "Added when the user asks to replan or reassign."),
    "process.recovery_guide": ("Recovery guide", "The steps the system gives the Main Agent when a task fails or gets stuck."),
    "process.specialist_rules": ("Specialist execution rules", "Rules every Specialist carries when it runs a task."),
    "process.qa_rules": ("QA execution rules", "Rules the QA Agent carries when it checks deliverables."),
    "process.qa_review": ("QA review instruction", "The task text of every QA run; it fixes the JSON verdict format the system depends on."),
}


def level_titles() -> dict[str, str]:
    return dict(LEVEL_TITLES_ZH) if pick("zh", "en") == "zh" else dict(LEVEL_TITLES_EN)


# Kept for callers that read the constant; it holds the Chinese titles.
LEVEL_TITLES = LEVEL_TITLES_ZH


def display_title(item: dict[str, Any]) -> str:
    if pick("zh", "en") == "zh":
        return item["title"]
    if item.get("level") == "role" and item.get("agent_name"):
        return f"{item['agent_name']} role"
    return CATALOG_EN.get(item["id"], (item["title"], ""))[0]


def display_description(item: dict[str, Any]) -> str:
    if pick("zh", "en") == "zh":
        return item.get("description", "")
    if item.get("level") == "role":
        return "The role text this Specialist uses when it runs a task (P2)."
    return CATALOG_EN.get(item["id"], ("", item.get("description", "")))[1]

_cache: dict[str, str | None] = {}
_cache_lock = threading.Lock()


def _connect():
    from ..database import connect
    return connect()


def _hash(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()[:16]


def _read_file(relative: str) -> str:
    try:
        return (PROMPT_ROOT / relative).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


# --- catalog --------------------------------------------------------------------

_role_provider: Callable[[], list[dict[str, Any]]] | None = None


def set_role_provider(provider: Callable[[], list[dict[str, Any]]]) -> None:
    """Registered by the app: returns [{agent_id, display_name, default}] for Specialists."""
    global _role_provider
    _role_provider = provider


def role_entries() -> list[dict[str, Any]]:
    items = []
    for agent in (_role_provider() if _role_provider else []):
        items.append({"id": f"role.{agent['agent_id']}", "level": "role", "title": f"{agent['display_name']} 角色",
                      "description": "该 Specialist 执行任务时的角色说明（P2）。", "default_text": agent["default"],
                      "agent_name": agent["display_name"],
                      "file": agent.get("file") or ""})
    return items


def entries() -> list[dict[str, Any]]:
    return [*CATALOG, *role_entries()]


def entry(prompt_id: str) -> dict[str, Any]:
    for item in entries():
        if item["id"] == prompt_id:
            return item
    raise KeyError(prompt_id)


def default_text(prompt_id: str, item: dict[str, Any] | None = None) -> str:
    item = item or entry(prompt_id)
    if "default_text" in item:
        return str(item["default_text"] or "").strip()
    return _read_file(item["file"])


def legacy_defaults(prompt_id: str) -> list[dict[str, str]]:
    """Defaults of earlier releases that were changed, e.g. the V2.16.0.1 Main Agent text."""
    names = {"role.main_agent": "main_agent.md", "process.main_evidence": "main_evidence.md",
             "process.main_routing": "main_routing.md", "process.main_capabilities": "main_capabilities.md"}
    name = names.get(prompt_id)
    result = []
    if name and LEGACY_ROOT.is_dir():
        for folder in sorted(LEGACY_ROOT.iterdir()):
            path = folder / name
            if path.is_file():
                result.append({"release": folder.name, "content": path.read_text(encoding="utf-8").strip()})
    return result


# --- runtime access ----------------------------------------------------------------

def _active_content(prompt_id: str) -> str | None:
    with _cache_lock:
        if prompt_id in _cache:
            return _cache[prompt_id]
    try:
        with _connect() as conn:
            row = conn.execute(
                "SELECT v.content FROM sys_prompt_state s JOIN sys_prompt_versions v ON v.id=s.active_version_id WHERE s.prompt_id=?",
                (prompt_id,),
            ).fetchone()
        value = row["content"] if row else None
    except Exception:  # no database yet (unit tests, first start): defaults apply
        return None
    with _cache_lock:
        _cache[prompt_id] = value
    return value


def invalidate(prompt_id: str | None = None) -> None:
    with _cache_lock:
        if prompt_id is None:
            _cache.clear()
        else:
            _cache.pop(prompt_id, None)


def get(prompt_id: str, default: str | None = None, **values: Any) -> str:
    """Effective text of a prompt; ``values`` fill $placeholders."""
    text = _active_content(prompt_id)
    if text is None:
        if default is not None:
            text = default
        else:
            try:
                text = default_text(prompt_id)
            except KeyError:
                text = ""
    if values:
        text = string.Template(text).safe_substitute({key: str(value) for key, value in values.items()})
    return text


def role_prompt(agent_id: str, default: str) -> str:
    return get(f"role.{agent_id}", default)


# --- validation -------------------------------------------------------------------

def validate(prompt_id: str, content: str, item: dict[str, Any] | None = None) -> list[str]:
    item = item or entry(prompt_id)
    text = str(content or "")
    problems = []
    if not text.strip() and not item.get("optional"):
        problems.append(pick("内容不能为空。", "The content must not be empty."))
    if len(text) > MAX_PROMPT_CHARS:
        problems.append(pick(f"内容超过 {MAX_PROMPT_CHARS} 个字符。", f"The content is longer than {MAX_PROMPT_CHARS} characters."))
    for token in item.get("placeholders") or []:
        if token not in text:
            problems.append(pick(f"缺少占位符 {token}（系统会在运行时把它替换成实际值）。", f"Missing placeholder {token} (the system replaces it with the real value at run time)."))
    for token in item.get("required") or []:
        if token not in text:
            problems.append(pick(f"缺少系统依赖的关键词「{token}」，删掉它会让流程失效。", f"Missing the keyword \"{token}\" the system depends on; removing it breaks the workflow."))
    return problems


# --- versions ---------------------------------------------------------------------

def _version_rows(conn, prompt_id: str) -> list[dict[str, Any]]:
    return [dict(row) for row in conn.execute(
        "SELECT id,version,content,note,source,default_hash,created_at FROM sys_prompt_versions WHERE prompt_id=? ORDER BY version DESC",
        (prompt_id,),
    ).fetchall()]


def _active_id(conn, prompt_id: str) -> str | None:
    row = conn.execute("SELECT active_version_id FROM sys_prompt_state WHERE prompt_id=?", (prompt_id,)).fetchone()
    return row["active_version_id"] if row else None


def summary(prompt_id: str, item: dict[str, Any] | None = None, conn=None) -> dict[str, Any]:
    item = item or entry(prompt_id)
    default = default_text(prompt_id, item)
    def read(c):
        active_id = _active_id(c, prompt_id)
        active = c.execute("SELECT version,content,default_hash,created_at FROM sys_prompt_versions WHERE id=?", (active_id,)).fetchone() if active_id else None
        count = c.execute("SELECT COUNT(*) FROM sys_prompt_versions WHERE prompt_id=?", (prompt_id,)).fetchone()[0]
        return active, count
    if conn is not None:
        active, count = read(conn)
    else:
        with _connect() as c:
            active, count = read(c)
    effective = active["content"] if active else default
    return {
        "id": prompt_id, "level": item["level"], "level_title": level_titles()[item["level"]], "title": display_title(item),
        "description": display_description(item), "file": item.get("file") or "",
        "customized": bool(active), "active_version": active["version"] if active else None,
        "versions": int(count), "chars": len(effective), "default_chars": len(default),
        "default_changed": bool(active and active["default_hash"] and active["default_hash"] != _hash(default)),
        "protected": [*(item.get("placeholders") or []), *(item.get("required") or [])],
        "has_legacy_default": bool(legacy_defaults(prompt_id)),
    }


def list_prompts() -> list[dict[str, Any]]:
    with _connect() as conn:
        return [summary(item["id"], item, conn) for item in entries()]


def detail(prompt_id: str) -> dict[str, Any]:
    item = entry(prompt_id)
    default = default_text(prompt_id, item)
    with _connect() as conn:
        info = summary(prompt_id, item, conn)
        versions = _version_rows(conn, prompt_id)
        active_id = _active_id(conn, prompt_id)
    for version in versions:
        version["active"] = version["id"] == active_id
        version["based_on_current_default"] = version["default_hash"] == _hash(default)
    effective = next((v["content"] for v in versions if v["active"]), default)
    return {**info, "default": default, "effective": effective, "history": versions,
            "legacy_defaults": legacy_defaults(prompt_id)}


def save_version(prompt_id: str, content: str, note: str = "", source: str = "user",
                 item: dict[str, Any] | None = None) -> dict[str, Any]:
    from ..database import new_id, now_iso
    item = item or entry(prompt_id)
    problems = validate(prompt_id, content, item)
    if problems:
        raise ValueError("；".join(problems))
    content = str(content).strip()
    default = default_text(prompt_id, item)
    stamp = now_iso()
    with _connect() as conn:
        active_id = _active_id(conn, prompt_id)
        current = conn.execute("SELECT content FROM sys_prompt_versions WHERE id=?", (active_id,)).fetchone() if active_id else None
        if (current["content"] if current else default) == content:
            return {"changed": False, **summary(prompt_id, item, conn)}
        number = int(conn.execute("SELECT COALESCE(MAX(version),0)+1 FROM sys_prompt_versions WHERE prompt_id=?", (prompt_id,)).fetchone()[0])
        version_id = new_id()
        conn.execute(
            "INSERT INTO sys_prompt_versions(id,prompt_id,version,content,note,source,default_hash,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (version_id, prompt_id, number, content, str(note or "")[:500], source, _hash(default), stamp),
        )
        conn.execute(
            "INSERT INTO sys_prompt_state(prompt_id,active_version_id,updated_at) VALUES(?,?,?) "
            "ON CONFLICT(prompt_id) DO UPDATE SET active_version_id=excluded.active_version_id,updated_at=excluded.updated_at",
            (prompt_id, version_id, stamp),
        )
    invalidate(prompt_id)
    return {"changed": True, "version": number, **summary(prompt_id, item)}


def activate(prompt_id: str, version_id: str | None) -> dict[str, Any]:
    """Point the prompt at an earlier version, or at the default (None)."""
    from ..database import now_iso
    entry(prompt_id)
    with _connect() as conn:
        if version_id:
            row = conn.execute("SELECT content FROM sys_prompt_versions WHERE id=? AND prompt_id=?", (version_id, prompt_id)).fetchone()
            if not row:
                raise KeyError(version_id)
            problems = validate(prompt_id, row["content"])
            if problems:
                raise ValueError(pick("这个版本不满足当前的保护规则：", "This version breaks the current protection rules: ") + pick("；", "; ").join(problems))
        conn.execute(
            "INSERT INTO sys_prompt_state(prompt_id,active_version_id,updated_at) VALUES(?,?,?) "
            "ON CONFLICT(prompt_id) DO UPDATE SET active_version_id=excluded.active_version_id,updated_at=excluded.updated_at",
            (prompt_id, version_id, now_iso()),
        )
    invalidate(prompt_id)
    return summary(prompt_id)


def diff(before: str, after: str, before_label: str = "before", after_label: str = "after") -> str:
    return "\n".join(difflib.unified_diff(str(before).splitlines(), str(after).splitlines(),
                                          fromfile=before_label, tofile=after_label, lineterm="", n=2))


# --- export / import ---------------------------------------------------------------

def export_overrides() -> dict[str, Any]:
    from ..database import now_iso
    items = []
    with _connect() as conn:
        for row in conn.execute(
            "SELECT s.prompt_id,v.content,v.note,v.default_hash FROM sys_prompt_state s JOIN sys_prompt_versions v ON v.id=s.active_version_id ORDER BY s.prompt_id"
        ):
            items.append({"prompt_id": row["prompt_id"], "content": row["content"], "note": row["note"], "based_on_default": row["default_hash"]})
    return {"format": "localagentui-prompts", "format_version": 1, "exported_at": now_iso(), "prompts": items}


def import_overrides(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict) or payload.get("format") != "localagentui-prompts":
        raise ValueError(pick("不是本系统导出的 prompt 文件。", "This is not a prompt file exported by this system."))
    known = {item["id"] for item in entries()}
    imported, skipped = [], []
    for item in payload.get("prompts") or []:
        prompt_id = str((item or {}).get("prompt_id") or "")
        if prompt_id not in known:
            skipped.append({"prompt_id": prompt_id, "reason": pick("这台电脑上没有这个 prompt", "this prompt does not exist on this computer")})
            continue
        try:
            result = save_version(prompt_id, str(item.get("content") or ""), f"导入：{item.get('note') or ''}".strip("："), source="import")
            imported.append({"prompt_id": prompt_id, "changed": result["changed"]})
        except ValueError as exc:
            skipped.append({"prompt_id": prompt_id, "reason": str(exc)})
    return {"imported": imported, "skipped": skipped}


# --- migration of Agent Management role overrides ------------------------------------

def migrate_role_override(agent_id: str, content: str, default: str) -> bool:
    """Import a role prompt frozen in the Agent config as a user version (once)."""
    content, default = str(content or "").strip(), str(default or "").strip()
    if not content or content == default:
        return False
    prompt_id = f"role.{agent_id}"
    with _connect() as conn:
        if conn.execute("SELECT 1 FROM sys_prompt_versions WHERE prompt_id=?", (prompt_id,)).fetchone():
            return False
    item = {"id": prompt_id, "level": "role", "title": agent_id, "default_text": default}
    try:
        save_version(prompt_id, content, "从 Agent 管理页面迁移", source="migrated", item=item)
    except (ValueError, KeyError):
        return False
    return True


def effective_sizes() -> dict[str, int]:
    return {item["id"]: len(get(item["id"])) for item in entries()}


def to_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2)
