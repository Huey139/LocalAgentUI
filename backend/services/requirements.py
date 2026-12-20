"""Confirmed requirement checklist (R1..Rn) and its link to the Task Plan.

Why this exists: a small planning model summarises. In test runs it dropped
field specs, the date format, "use excel_report_from_csv" and README limits from
task descriptions, and forgot one task's dependencies. The user confirms a
numbered checklist once; after that the system, not the model, guarantees that:

* every confirmed item is owned by at least one Task (uncovered items are
  attached to the best-matching Task),
* each Task carries the confirmed text of its items verbatim,
* a Task that reads a file another Task delivers waits for that Task,
* QA checks the Task against those items one by one.
"""
from __future__ import annotations

import json
import re
from typing import Any

from ..database import connect, new_id, now_iso
from ..core.language import is_zh

MAX_REQUIREMENTS = 30
MAX_REQUIREMENT_CHARS = 400
BLOCK_MARKER_ZH = "【必须满足的需求（用户确认的原文）】"
BLOCK_MARKER_EN = "[Confirmed requirements (verbatim)]"
_BLOCK_RE = re.compile(r"\n*(?:【必须满足的需求（用户确认的原文）】|\[Confirmed requirements \(verbatim\)\]).*\Z", re.DOTALL)
_CJK_RE = re.compile(r"[一-鿿]")
_CODE_RE = re.compile(r"^\s*[Rr]?\s*(\d{1,2})\s*$")
_FILE_RE = re.compile(r"[A-Za-z0-9_\-一-鿿]+\.(?:xlsx|xls|csv|json|txt|md|docx|pdf|png)\b", re.IGNORECASE)


# --- the checklist itself ------------------------------------------------------

def _clean(item: Any) -> str:
    text = " ".join(str(item or "").split()).strip(" ；;。.，,")
    text = re.sub(r"^(?:[Rr]\d{1,2}|\d{1,2})\s*[.、:：)）]\s*", "", text)
    return text[:MAX_REQUIREMENT_CHARS]


def normalize_requirements(items: Any) -> list[str]:
    if isinstance(items, str):
        items = split_requirements(items)
    result: list[str] = []
    for item in items or []:
        text = _clean(item)
        if len(text) >= 2 and text not in result:
            result.append(text)
    return result[:MAX_REQUIREMENTS]


def split_requirements(text: str) -> list[str]:
    """Deterministic fallback: one item per sentence / numbered point / line."""
    raw = str(text or "").strip()
    if not raw:
        return []
    # Numbered points ("1. ...", "2、...", "(3) ...") start new items even on one line.
    raw = re.sub(r"\s*(?:^|(?<=[\s。；;，,:：]))(?:\(?\d{1,2}[.、)）]|[（(]\d{1,2}[)）])(?!\d)\s*", "\n", raw)
    parts = re.split(r"[\n。；;]+|(?<=[.!?])\s+(?=[A-Z])", raw)
    # An introduction such as "目标是：" / "Goals:" before a numbered list is not a requirement.
    parts = [part for part in parts if not re.search(r"[:：]\s*$", part.strip())]
    return normalize_requirements(parts)


def format_checklist(items: list[str]) -> str:
    return "\n".join(f"R{index}. {text}" for index, text in enumerate(items, 1))


_DELETE_RE = re.compile(r"^\s*(?:删除|删掉|去掉|去除|不要|移除|remove|delete|drop)\s*[Rr]?\s*(\d{1,2})\s*[。.!！]?\s*$", re.IGNORECASE)
_CHANGE_RE = re.compile(
    r"^\s*(?:把\s*)?[Rr]\s*(\d{1,2})\s*(?:改为|改成|换成|修改为|应为|:|：|=)\s*(.+)$"
    r"|^\s*(?:change|set|replace)\s+[Rr]\s*(\d{1,2})\s+(?:to|with|=)\s+(.+)$",
    re.IGNORECASE | re.DOTALL,
)


def is_exact_edit(text: str) -> bool:
    """A bare delete command ("删除 R3"). A replacement ("R5 改为 …") is not exact: it can
    affect other items (outputs, report, QA), so the Main Agent revises the whole draft."""
    return bool(_DELETE_RE.match(text or ""))


def apply_edit(items: list[str], text: str) -> tuple[list[str], str]:
    """Apply a user's edit to the pending checklist.

    Returns (new_items, action) where action is deleted | changed | added.
    "删除 R3" deletes, "R2 改为 …" replaces, anything else is a new item.
    """
    items = list(items or [])
    match = _DELETE_RE.match(text or "")
    if match:
        index = int(match.group(1)) - 1
        if 0 <= index < len(items):
            items.pop(index)
            return items, "deleted"
    match = _CHANGE_RE.match(text or "")
    if match:
        number = match.group(1) or match.group(3)
        value = _clean(match.group(2) or match.group(4))
        index = int(number) - 1
        if 0 <= index < len(items) and value:
            items[index] = value
            return items, "changed"
    added = normalize_requirements([text])
    for item in added:
        if item not in items:
            items.append(item)
    return items[:MAX_REQUIREMENTS], "added"


# --- persistence --------------------------------------------------------------

def save_project_requirements(project_id: str, items: list[str]) -> list[dict[str, Any]]:
    items = normalize_requirements(items)
    stamp = now_iso()
    with connect() as conn:
        conn.execute("UPDATE sys_project_requirements SET status='removed',updated_at=? WHERE project_id=?", (stamp, project_id))
        for position, text in enumerate(items, 1):
            code = f"R{position}"
            row = conn.execute("SELECT id FROM sys_project_requirements WHERE project_id=? AND code=?", (project_id, code)).fetchone()
            if row:
                conn.execute("UPDATE sys_project_requirements SET text=?,position=?,status='active',updated_at=? WHERE id=?",
                             (text, position, stamp, row["id"]))
            else:
                conn.execute(
                    "INSERT INTO sys_project_requirements(id,project_id,code,text,position,status,created_at,updated_at) VALUES(?,?,?,?,?,'active',?,?)",
                    (new_id(), project_id, code, text, position, stamp, stamp),
                )
    return project_requirements(project_id)


def project_requirements(project_id: str, conn=None) -> list[dict[str, Any]]:
    def read(c):
        return [dict(row) for row in c.execute(
            "SELECT id,code,text,position FROM sys_project_requirements WHERE project_id=? AND status='active' ORDER BY position",
            (project_id,),
        ).fetchall()]
    if conn is not None:
        return read(conn)
    with connect() as c:
        return read(c)


def task_requirements(task_id: str, conn=None) -> list[dict[str, Any]]:
    def read(c):
        return [dict(row) for row in c.execute(
            "SELECT r.id,r.code,r.text FROM sys_task_requirements tr JOIN sys_project_requirements r ON r.id=tr.requirement_id "
            "WHERE tr.task_id=? AND r.status='active' ORDER BY r.position",
            (task_id,),
        ).fetchall()]
    if conn is not None:
        return read(conn)
    with connect() as c:
        return read(c)


# --- plan coverage ------------------------------------------------------------

def _tokens(text: str) -> set[str]:
    value = str(text or "").lower()
    words = set(re.findall(r"[a-z0-9_]+(?:\.[a-z0-9]+)?", value))
    cjk = "".join(_CJK_RE.findall(value))
    words |= {cjk[i:i + 2] for i in range(len(cjk) - 1)}
    return {word for word in words if len(word) >= 2}


_BLOCK_HEADER_RE = re.compile(r"^\s*(?:任务|task)\s*\d+", re.IGNORECASE)


def block_owners(requirements: list[dict[str, Any]]) -> dict[str, str]:
    """For each item that continues a "任务N（…）：…" block, the code of that block's header item.

    A request like "任务2（Excel Specialist）：用 excel_report_from_csv … 。不要写 Python。" is split
    into two items; on its own "不要写 Python" matched the Data Analyst Task ("用 Python 脚本")
    by word overlap and gave it a requirement that contradicts its own. A continuation belongs
    to the same Task as its header.
    """
    owners: dict[str, str] = {}
    header: str | None = None
    for item in requirements:
        if _BLOCK_HEADER_RE.match(str(item.get("text") or "")):
            header = str(item["code"])
        elif header:
            owners[str(item["code"])] = header
    return owners


def named_task(text: str, tasks: list[dict[str, Any]]) -> int | None:
    """Index of the Task whose Agent a block header names ("任务2（Excel Specialist，…"), if exactly one."""
    if not _BLOCK_HEADER_RE.match(str(text or "")):
        return None
    head = str(text)[:80].lower()
    hits = []
    for index, task in enumerate(tasks):
        labels = {str(task.get("assigned_agent") or "").replace("_", " ").lower(), str(task.get("name") or "").split(":")[0].strip().lower()}
        if any(label and len(label) >= 3 and label in head for label in labels):
            hits.append(index)
    return hits[0] if len(hits) == 1 else None


def similarity(needle: str, haystack: str) -> float:
    """Share of needle's tokens found in haystack (0..1)."""
    a, b = _tokens(needle), _tokens(haystack)
    return len(a & b) / len(a) if a else 0.0


def _codes(value: Any, valid: dict[str, dict[str, Any]]) -> list[str]:
    if isinstance(value, str):
        value = re.split(r"[,，、\s]+", value)
    result = []
    for item in value or []:
        match = _CODE_RE.match(str(item))
        if match and f"R{int(match.group(1))}" in valid and f"R{int(match.group(1))}" not in result:
            result.append(f"R{int(match.group(1))}")
    return result


def strip_requirement_block(description: str) -> str:
    return _BLOCK_RE.sub("", str(description or "")).rstrip()


def _requirement_block(items: list[dict[str, Any]], zh: bool) -> str:
    marker = BLOCK_MARKER_ZH if zh else BLOCK_MARKER_EN
    # V2.19.2.1: "these items win" made the EDA Task fit regression models because the
    # regression requirement was also listed on it. The items win only for this Task's part.
    note = ("这些是用户确认的原文。以上描述如与之冲突，以原文为准，但只针对本任务自己负责的部分；属于其他任务的工作仍由那些任务完成。"
            if zh else "These are the user's confirmed words. Where the description above disagrees, they win, but only "
            "for the part this Task delivers; work that belongs to another Task is still done there.")
    return "\n\n" + marker + "\n" + "\n".join(f"{item['code']}. {item['text']}" for item in items) + "\n" + note


def _deliverable_names(deliverables_json: Any) -> list[str]:
    try:
        items = json.loads(deliverables_json or "[]") if isinstance(deliverables_json, str) else (deliverables_json or [])
    except (TypeError, json.JSONDecodeError):
        items = []
    names: list[str] = []
    for item in items if isinstance(items, list) else [items]:
        for name in _FILE_RE.findall(str(item)):
            if name.lower() not in {n.lower() for n in names}:
                names.append(name)
    return names


def _reaches(conn, start: str, target: str) -> bool:
    """True when target is reachable from start following "depends on" edges."""
    seen, stack = set(), [start]
    while stack:
        node = stack.pop()
        if node == target:
            return True
        if node in seen:
            continue
        seen.add(node)
        stack += [row[0] for row in conn.execute("SELECT depends_on_task_id FROM sys_task_dependencies WHERE task_id=?", (node,))]
    return False


def final_qa_dependencies(conn, project_id: str) -> list[dict[str, str]]:
    """V2.19.2.4: a QA / acceptance Task waits for every work Task, so the plan shows it last."""
    tasks = [dict(row) for row in conn.execute(
        "SELECT id,name,required_capabilities_json FROM sys_tasks WHERE project_id=? AND status NOT IN ('cancelled') ORDER BY created_at,rowid",
        (project_id,),
    ).fetchall()]
    qa_tasks = [task for task in tasks if _is_qa_task(task)]
    work = [task for task in tasks if not _is_qa_task(task)]
    added: list[dict[str, str]] = []
    for qa in qa_tasks:
        for task in work:
            if _reaches(conn, task["id"], qa["id"]):
                continue  # the work Task already waits for this QA Task; keep the graph acyclic
            exists = conn.execute("SELECT 1 FROM sys_task_dependencies WHERE task_id=? AND depends_on_task_id=?", (qa["id"], task["id"])).fetchone()
            if exists:
                continue
            conn.execute("INSERT INTO sys_task_dependencies(id,task_id,depends_on_task_id,created_at) VALUES(?,?,?,?)",
                         (new_id(), qa["id"], task["id"], now_iso()))
            added.append({"task": qa["name"], "waits_for": task["name"], "file": "final QA checks every Task"})
    return added


def _declares_inputs(spec_json: Any) -> bool:
    try:
        spec = json.loads(spec_json or "{}")
    except (TypeError, ValueError):
        return False
    return isinstance(spec, dict) and bool(spec.get("inputs"))


def infer_file_dependencies(conn, project_id: str) -> list[dict[str, str]]:
    """Add "B waits for A" when B's text names a file that only A delivers.

    V2.22.7.2: only for Tasks whose spec does not list its input files. A Task that declares its
    inputs already has the dependencies they imply (the planner links each input to the Task that
    writes it), and its text is not a list of inputs: the user's verbatim requirements are appended
    to it, and they name every file of the project. In "咖啡连锁店销售分析与下月预测3" the first
    Task's appended requirement mentioned drivers.csv, so the data-cleaning Task was made to wait
    for the driver analysis and the plan ran out of order. The Task's own description (without the
    appended requirement block) is what is read for the others.
    """
    tasks = [dict(row) for row in conn.execute(
        "SELECT id,name,description,completion_criteria,deliverables_json,spec_json FROM sys_tasks "
        "WHERE project_id=? AND status NOT IN ('cancelled') ORDER BY created_at,rowid",
        (project_id,),
    ).fetchall()]
    producers: dict[str, str] = {}
    for task in tasks:
        for name in _deliverable_names(task["deliverables_json"]):
            producers.setdefault(name.lower(), task["id"])
    added: list[dict[str, str]] = []
    stamp = now_iso()
    names = {task["id"]: task["name"] for task in tasks}
    for task in tasks:
        if _declares_inputs(task.get("spec_json")):
            continue
        own = {name.lower() for name in _deliverable_names(task["deliverables_json"])}
        text = f"{strip_requirement_block(task['description'] or '')}\n{task['completion_criteria'] or ''}".lower()
        for file_name, producer in producers.items():
            if producer == task["id"] or file_name in own or file_name not in text:
                continue
            if conn.execute("SELECT 1 FROM sys_task_dependencies WHERE task_id=? AND depends_on_task_id=?", (task["id"], producer)).fetchone():
                continue
            if _reaches(conn, producer, task["id"]):  # would create a cycle
                continue
            conn.execute("INSERT INTO sys_task_dependencies(id,task_id,depends_on_task_id,created_at) VALUES(?,?,?,?)",
                         (new_id(), task["id"], producer, stamp))
            added.append({"task": names[task["id"]], "waits_for": names[producer], "file": file_name})
    return added


# Names of acceptance Tasks only; "测试集划分" (train/test split) is work, not QA.
_QA_NAME_RE = re.compile(r"^\s*(?:qa\b|quality (?:assurance|check|review)|final (?:qa|check|review|verification)|验收|质检|质量检查|最终检查|整体测试)", re.IGNORECASE)


def _is_qa_task(task: dict[str, Any]) -> bool:
    return bool(_QA_NAME_RE.match(str(task.get("name") or ""))) or "quality_assurance" in str(task.get("required_capabilities_json") or "")


def _prune_shared_plan_links(planned: dict[str, list[str]], by_code: dict[str, dict[str, Any]],
                             tasks: list[dict[str, Any]]) -> list[str]:
    """A requirement the planner put on several work Tasks stays only where it fits.

    The planner gave "使用线性回归分析影响销售额的因素" to both the EDA Task and the
    regression Task, and the EDA Task then fitted models. When one Task's text matches
    a requirement clearly better, the requirement is taken off the Tasks that match it
    less than half as well. QA Tasks keep every requirement; a requirement that matches
    no Task's text (a cross-cutting rule) stays where it was planned.
    """
    by_id = {task["id"]: task for task in tasks}
    moved: list[str] = []
    for code in {code for codes in planned.values() for code in codes}:
        holders = [task_id for task_id, codes in planned.items() if code in codes and task_id in by_id and not _is_qa_task(by_id[task_id])]
        if len(holders) < 2:
            continue
        text = by_code[code]["text"]
        scores = {task_id: similarity(text, f"{by_id[task_id]['name']} {strip_requirement_block(by_id[task_id]['description'])} "
                                            f"{by_id[task_id]['completion_criteria']} {by_id[task_id]['deliverables_json']}")
                  for task_id in holders}
        best = max(scores.values())
        if best <= 0:
            continue
        for task_id, score in scores.items():
            if score < best / 2:
                planned[task_id] = [item for item in planned[task_id] if item != code]
                moved.append(f"{code} removed from {by_id[task_id]['name']} (it belongs to another Task)")
    return moved


def apply_plan_requirements(project_id: str, tasks_payload: list[dict[str, Any]], plan_result: dict[str, Any]) -> dict[str, Any]:
    """Link the new plan's Tasks to the confirmed checklist and enforce coverage.

    Returns a short report for the Main Agent's tool result. A project without a
    confirmed checklist only gets the file-based dependency check.
    """
    report: dict[str, Any] = {}
    task_ids = {str(item.get("task_key")): str(item.get("task_id")) for item in plan_result.get("tasks") or [] if item.get("task_id")}
    with connect() as conn:
        requirements = project_requirements(project_id, conn)
        if requirements:
            by_code = {item["code"]: item for item in requirements}
            zh = is_zh("".join(item["text"] for item in requirements))
            stamp = now_iso()
            planned: dict[str, list[str]] = {}
            for item in tasks_payload or []:
                if not isinstance(item, dict):
                    continue
                task_id = task_ids.get(str(item.get("task_key") or item.get("name") or ""))
                if task_id:
                    planned[task_id] = _codes(item.get("requirements") or item.get("requirement_ids"), by_code)
            active_tasks = [dict(row) for row in conn.execute(
                "SELECT id,name,description,completion_criteria,deliverables_json,required_capabilities_json FROM sys_tasks "
                "WHERE project_id=? AND status NOT IN ('cancelled') ORDER BY created_at,rowid", (project_id,),
            ).fetchall()]
            moved = _prune_shared_plan_links(planned, by_code, active_tasks)
            if moved:
                report["requirements_narrowed"] = moved
            for task_id, codes in planned.items():
                for code in codes:
                    conn.execute("INSERT OR IGNORE INTO sys_task_requirements(task_id,requirement_id,source,created_at) VALUES(?,?,'plan',?)",
                                 (task_id, by_code[code]["id"], stamp))
            covered = {row[0] for row in conn.execute(
                "SELECT DISTINCT tr.requirement_id FROM sys_task_requirements tr JOIN sys_tasks t ON t.id=tr.task_id "
                "WHERE t.project_id=? AND t.status NOT IN ('cancelled')", (project_id,),
            )}
            attached = []
            owners = block_owners(requirements)
            owner_task: dict[str, str] = {}
            for code, item in by_code.items():
                row = conn.execute("SELECT task_id FROM sys_task_requirements WHERE requirement_id=? ORDER BY created_at LIMIT 1", (item["id"],)).fetchone()
                if row:
                    owner_task[code] = row[0]
            for requirement in requirements:
                if requirement["id"] in covered or not active_tasks:
                    continue
                inherited = owner_task.get(owners.get(requirement["code"], ""))
                named = named_task(requirement["text"], active_tasks)
                if inherited or named is not None:
                    best = next((task for task in active_tasks if task["id"] == inherited), None) if inherited else active_tasks[named]
                    if best:
                        conn.execute("INSERT OR IGNORE INTO sys_task_requirements(task_id,requirement_id,source,created_at) VALUES(?,?,'system',?)",
                                     (best["id"], requirement["id"], stamp))
                        owner_task[requirement["code"]] = best["id"]
                        attached.append(f"{requirement['code']} → {best['name']}")
                        continue
                best = max(
                    active_tasks,
                    key=lambda task: (similarity(requirement["text"], f"{task['name']} {strip_requirement_block(task['description'])} "
                                                                    f"{task['completion_criteria']} {task['deliverables_json']}"),
                                      task["id"] in planned),
                )
                if similarity(requirement["text"], f"{best['name']} {best['description']} {best['deliverables_json']}") == 0:
                    best = active_tasks[-1]  # nothing matches: the final Task integrates the outcome
                conn.execute("INSERT OR IGNORE INTO sys_task_requirements(task_id,requirement_id,source,created_at) VALUES(?,?,'system',?)",
                             (best["id"], requirement["id"], stamp))
                owner_task[requirement["code"]] = best["id"]
                attached.append(f"{requirement['code']} → {best['name']}")
            for task in active_tasks:
                items = task_requirements(task["id"], conn)
                if not items:
                    continue
                description = strip_requirement_block(task["description"]) + _requirement_block(items, zh)
                conn.execute("UPDATE sys_tasks SET description=?,updated_at=? WHERE id=?", (description, stamp, task["id"]))
            report["requirements_coverage"] = {
                "total": len(requirements),
                "attached_by_system": attached,
                "note": ("Every confirmed requirement is now owned by a Task and its verbatim text was appended to that "
                         "Task's description. Nothing to fix; do not re-create the plan."),
            }
        added = infer_file_dependencies(conn, project_id) + final_qa_dependencies(conn, project_id)
        if added:
            report["dependencies_added_by_system"] = [f"{item['task']} waits for {item['waits_for']} ({item['file']})" for item in added]
    return report


def coverage_summary(project_id: str) -> list[dict[str, Any]]:
    """Requirement → owning Tasks, for the Execution page and recovery turns."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT r.code,r.text,group_concat(t.name, '、') AS tasks FROM sys_project_requirements r "
            "LEFT JOIN sys_task_requirements tr ON tr.requirement_id=r.id "
            "LEFT JOIN sys_tasks t ON t.id=tr.task_id AND t.status!='cancelled' "
            "WHERE r.project_id=? AND r.status='active' GROUP BY r.id ORDER BY r.position",
            (project_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def refresh_task_block(task_id: str) -> None:
    """Re-append the verbatim requirement block after a description rewrite."""
    with connect() as conn:
        task = conn.execute("SELECT description FROM sys_tasks WHERE id=?", (task_id,)).fetchone()
        items = task_requirements(task_id, conn)
        if not task or not items:
            return
        zh = is_zh("".join(item["text"] for item in items))
        description = strip_requirement_block(task["description"]) + _requirement_block(items, zh)
        if description != task["description"]:
            conn.execute("UPDATE sys_tasks SET description=?,updated_at=? WHERE id=?", (description, now_iso(), task_id))
