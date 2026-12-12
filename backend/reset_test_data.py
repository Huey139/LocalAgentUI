"""Safely clear LocalAgentUI business/test data while preserving Agent and Tool setup.

Creates a timestamped SQLite backup before deleting rows. Keeps schema migrations,
registered Agents, Tools, Agent-Tool permissions and Tool versions. Default seeds are
re-applied after cleanup.
"""
from __future__ import annotations

import argparse
import shutil
from datetime import datetime
from pathlib import Path

from . import database
from .db.seed_manager import seed_defaults

PRESERVE_TABLES = {
    "sys_schema_migrations",
    "sys_agents",
    "sys_tools",
    "sys_agent_tools",
    "sys_tool_versions",
}

def reset_test_data(backup: bool = True) -> dict[str, object]:
    db_path = Path(database.DB_PATH)
    if not db_path.exists():
        database.initialize_database()
        return {"database": str(db_path), "backup": None, "deleted_tables": [], "preserved_tables": sorted(PRESERVE_TABLES)}

    backup_path = None
    if backup:
        backup_dir = db_path.parent / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = backup_dir / f"{db_path.stem}_before_test_reset_{stamp}{db_path.suffix}"
        # SQLite online backup API captures a consistent snapshot (including WAL).
        import sqlite3
        source = sqlite3.connect(str(db_path))
        target = sqlite3.connect(str(backup_path))
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()

    import sqlite3
    conn = sqlite3.connect(str(db_path), timeout=30)
    deleted = []
    try:
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("BEGIN IMMEDIATE")
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )]
        for table in tables:
            if table in PRESERVE_TABLES:
                continue
            quoted = '"' + table.replace('"', '""') + '"'
            conn.execute(f"DELETE FROM {quoted}")
            deleted.append(table)
        if "sqlite_sequence" in tables:
            conn.execute("DELETE FROM sqlite_sequence")
        conn.commit()
        conn.execute("PRAGMA foreign_keys=ON")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    # Restore built-in Agent/Tool records if a previous test deleted defaults.
    with database.connect() as seed_conn:
        seed_defaults(seed_conn)
    return {
        "database": str(db_path),
        "backup": str(backup_path) if backup_path else None,
        "deleted_tables": sorted(deleted),
        "preserved_tables": sorted(PRESERVE_TABLES),
    }

def main() -> None:
    parser = argparse.ArgumentParser(description="Clear business/test data and preserve Agent/Tool configuration")
    parser.add_argument("--no-backup", action="store_true", help="Skip the automatic backup (not recommended)")
    args = parser.parse_args()
    result = reset_test_data(backup=not args.no_backup)
    print("Business/test data reset completed.")
    print(f"Database: {result['database']}")
    print(f"Backup: {result['backup'] or 'not created'}")
    print("Preserved: " + ", ".join(result['preserved_tables']))
    print(f"Cleared tables: {len(result['deleted_tables'])}")

if __name__ == "__main__":
    main()
