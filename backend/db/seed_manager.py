from __future__ import annotations

import sqlite3

from ..database import new_id, now_iso

DEFAULT_AGENTS = [
    ("Main Agent", "main_agent", "Team Lead and project manager", "Coordinate projects, plan work, assign specialists, monitor progress and report to the user.", '["project:read","project:write","task:read","task:write","agent:read","agent:assign"]'),
    ("Developer", "developer", "Software development", "Implement and maintain application code.", '["workspace:read","workspace:write","code:test"]'),
    ("SQL Agent", "sql_agent", "Database and SQL", "Design schemas, write SQL and inspect database behaviour.", '["database:read","database:write"]'),
    ("Data Analyst", "data_analyst", "Data analysis", "Explore data, build analyses and communicate findings.", '["workspace:read","data:analysis"]'),
    ("QA Agent", "qa_agent", "Quality assurance", "Independently test deliverables and report defects.", '["workspace:read","test:run","qa:report"]'),
    ("Research Agent", "research_agent", "Research", "Find and synthesize relevant information.", '["web:search","workspace:read"]'),
    ("File Manager", "file_manager", "Workspace file management", "Organize and manage permitted workspace files.", '["workspace:read","workspace:write"]'),
    ("Excel Specialist", "excel_specialist", "Excel workbook processing", "Create, inspect and validate project-scoped Excel workbooks.", '["workspace:read","workspace:write"]'),
]


def _agent_foreign_key_columns(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    references: list[tuple[str, str]] = []
    tables = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    for (table_name,) in tables:
        # Table names originate from sqlite_master, not user input.
        columns = {str(row[1]) for row in conn.execute(f'PRAGMA table_info("{table_name}")').fetchall()}
        for row in conn.execute(f'PRAGMA foreign_key_list("{table_name}")').fetchall():
            if row[2] == "sys_agents" and row[3]:
                references.append((str(table_name), str(row[3])))
        # sys_artifacts.agent_id is intentionally not declared as an FK in the
        # current schema, but it still stores a sys_agents identity.
        if "agent_id" in columns and (str(table_name), "agent_id") not in references:
            references.append((str(table_name), "agent_id"))
    return references


def _consolidate_builtin_role(conn: sqlite3.Connection, role: str, fk_columns: list[tuple[str, str]]) -> None:
    rows = conn.execute(
        "SELECT id FROM sys_agents WHERE role=? AND is_builtin=1 ORDER BY created_at,id",
        (role,),
    ).fetchall()
    if len(rows) < 2:
        return
    canonical_id = str(rows[0][0])
    for row in rows[1:]:
        duplicate_id = str(row[0])
        for table_name, column_name in fk_columns:
            conn.execute(
                f'UPDATE "{table_name}" SET "{column_name}"=? WHERE "{column_name}"=?',
                (canonical_id, duplicate_id),
            )
        conn.execute("DELETE FROM sys_agents WHERE id=?", (duplicate_id,))


def seed_defaults(conn: sqlite3.Connection) -> None:
    """Seed one stable database identity per built-in role.

    If an older database contains duplicate built-in rows for the same role,
    references are redirected to the oldest identity before redundant rows are
    removed. This preserves task/team history while preventing duplicate active
    database identities.
    """
    fk_columns = _agent_foreign_key_columns(conn)
    for _name, role, *_rest in DEFAULT_AGENTS:
        _consolidate_builtin_role(conn, role, fk_columns)

    stamp = now_iso()
    for name, role, description, prompt, permissions in DEFAULT_AGENTS:
        exists = conn.execute(
            "SELECT 1 FROM sys_agents WHERE role=? AND is_builtin=1 LIMIT 1", (role,)
        ).fetchone()
        if exists:
            continue
        conn.execute(
            """INSERT INTO sys_agents
            (id,name,role,description,system_prompt,permissions_json,is_builtin,created_at,updated_at)
            VALUES(?,?,?,?,?,?,1,?,?)""",
            (new_id(), name, role, description, prompt, permissions, stamp, stamp),
        )

