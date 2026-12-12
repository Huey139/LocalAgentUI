from __future__ import annotations

import csv
import hashlib
import json
import mimetypes
import uuid
from pathlib import Path
from typing import Any

from ..database import connect, now_iso, new_id

SUPPORTED_DATA_FORMATS = {'.csv', '.json'}


def inspect_resource_file(path: Path) -> dict[str, Any]:
    suffix = path.suffix.lower()
    schema: list[dict[str, str]] = []
    row_count: int | None = None
    status = 'inspected'
    access_status = 'available'
    try:
        if suffix == '.csv':
            with path.open('r', encoding='utf-8-sig', newline='') as handle:
                reader = csv.reader(handle)
                headers = next(reader, [])
                schema = [{'name': str(name), 'type': 'unknown'} for name in headers]
                row_count = sum(1 for _ in reader)
        elif suffix == '.json':
            payload = json.loads(path.read_text(encoding='utf-8-sig'))
            records = payload if isinstance(payload, list) else next((payload.get(k) for k in ('rows','data','records') if isinstance(payload.get(k), list)), []) if isinstance(payload, dict) else []
            if records and isinstance(records[0], dict):
                keys = list(dict.fromkeys(str(k) for row in records if isinstance(row, dict) for k in row.keys()))
                schema = [{'name': key, 'type': 'unknown'} for key in keys]
                row_count = len(records)
            else:
                status = 'failed'
                access_status = 'unsupported'
        else:
            status = 'unsupported'
            access_status = 'unsupported'
    except Exception as exc:
        status = 'failed'
        access_status = 'failed'
        return {'schema': schema, 'row_count': row_count, 'inspection_status': status, 'access_status': access_status, 'inspection_error': str(exc)}
    return {'schema': schema, 'row_count': row_count, 'inspection_status': status, 'access_status': access_status}


def register_file(path: Path, relative_path: str) -> dict[str, Any]:
    path = path.resolve()
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    inspected = inspect_resource_file(path)
    suffix = path.suffix.lower()
    resource_type = 'dataset' if suffix in SUPPORTED_DATA_FORMATS and inspected['inspection_status'] == 'inspected' else ('document' if suffix in {'.pdf','.doc','.docx','.md','.txt'} else 'file')
    now = now_iso()
    mime = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
    with connect() as conn:
        existing = conn.execute('SELECT * FROM sys_resources WHERE content_hash=? AND source_location=?', (digest, relative_path)).fetchone()
        if existing:
            return dict(existing)
        resource_id = new_id()
        conn.execute('''INSERT INTO sys_resources
            (resource_id,resource_name,resource_type,source_type,source_location,file_format,mime_type,file_size,content_hash,access_status,inspection_status,schema_json,row_count,metadata_json,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (resource_id,path.name,resource_type,'local_file',relative_path,suffix.lstrip('.'),mime,path.stat().st_size,digest,inspected['access_status'],inspected['inspection_status'],json.dumps(inspected['schema'],ensure_ascii=False),inspected['row_count'],json.dumps({'inspection_error': inspected.get('inspection_error','')},ensure_ascii=False),now,now))
        version_id = new_id()
        conn.execute('''INSERT INTO sys_resource_versions
            (resource_version_id,resource_id,version_number,source_location,content_hash,file_size,schema_json,row_count,metadata_json,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?)''',
            (version_id,resource_id,1,relative_path,digest,path.stat().st_size,json.dumps(inspected['schema'],ensure_ascii=False),inspected['row_count'],'{}',now))
        result = conn.execute('SELECT * FROM sys_resources WHERE resource_id=?',(resource_id,)).fetchone()
    return dict(result)


def list_resources(resource_type: str | None = None) -> list[dict[str, Any]]:
    with connect() as conn:
        if resource_type:
            rows = conn.execute('SELECT * FROM sys_resources WHERE resource_type=? ORDER BY updated_at DESC',(resource_type,)).fetchall()
        else:
            rows = conn.execute('SELECT * FROM sys_resources ORDER BY updated_at DESC').fetchall()
    result=[]
    for row in rows:
        item=dict(row)
        item['schema'] = json.loads(item.pop('schema_json') or '[]')
        item['metadata'] = json.loads(item.pop('metadata_json') or '{}')
        result.append(item)
    return result


def bind_resource_to_project(project_id: str, resource_id: str, purpose: str = '', selection: dict[str, Any] | None = None) -> dict[str, Any]:
    now = now_iso()
    with connect() as conn:
        if not conn.execute('SELECT 1 FROM sys_projects WHERE id=?', (project_id,)).fetchone():
            raise ValueError('Project not found.')
        if not conn.execute('SELECT 1 FROM sys_resources WHERE resource_id=?', (resource_id,)).fetchone():
            raise ValueError('Resource not found.')
        latest = conn.execute('SELECT resource_version_id FROM sys_resource_versions WHERE resource_id=? ORDER BY version_number DESC LIMIT 1', (resource_id,)).fetchone()
        version_id = latest['resource_version_id'] if latest else None
        existing = conn.execute('SELECT * FROM sys_project_resource_bindings WHERE project_id=? AND resource_id=? AND resource_version_id IS ?', (project_id, resource_id, version_id)).fetchone()
        if existing:
            binding_id = existing['binding_id']
            conn.execute("UPDATE sys_project_resource_bindings SET purpose=?,selection_json=?,status='active',updated_at=? WHERE binding_id=?", (purpose, json.dumps(selection or {}, ensure_ascii=False), now, binding_id))
        else:
            binding_id = new_id()
            conn.execute("INSERT INTO sys_project_resource_bindings(binding_id,project_id,resource_id,resource_version_id,purpose,selection_json,status,created_at,updated_at) VALUES(?,?,?,?,?,?,'active',?,?)", (binding_id, project_id, resource_id, version_id, purpose, json.dumps(selection or {}, ensure_ascii=False), now, now))
        conn.execute("INSERT OR IGNORE INTO sys_resource_access(access_id,resource_id,principal_type,principal_id,permission,granted_at) VALUES(?,?, 'project', ?, 'read', ?)", (new_id(), resource_id, project_id, now))
        for requirement_id in (selection or {}).get('satisfies_requirement_ids', []):
            conn.execute("UPDATE sys_project_resource_requirements SET status='satisfied',updated_at=? WHERE requirement_id=? AND project_id=?", (now, requirement_id, project_id))
        row = conn.execute('SELECT * FROM sys_project_resource_bindings WHERE binding_id=?', (binding_id,)).fetchone()
    item = dict(row)
    item['selection'] = json.loads(item.pop('selection_json'))
    return item


def project_data_readiness(project_id: str) -> dict[str, Any]:
    with connect() as conn:
        requirements=conn.execute('SELECT * FROM sys_project_resource_requirements WHERE project_id=?',(project_id,)).fetchall()
        bindings=conn.execute('''SELECT b.*,r.resource_name,r.resource_type,r.access_status,r.inspection_status
            FROM sys_project_resource_bindings b JOIN sys_resources r ON r.resource_id=b.resource_id
            WHERE b.project_id=? AND b.status='active' ''',(project_id,)).fetchall()
    available=[dict(r) for r in bindings if r['access_status']=='available' and r['inspection_status']=='inspected']
    if not requirements:
        status='not_assessed'
    elif not available:
        status='missing'
    else:
        status='partial' if any(r['status'] not in {'satisfied','waived'} for r in requirements) else 'ready'
    return {'project_id':project_id,'status':status,'requirements':[dict(r) for r in requirements], 'resources': [dict(r) for r in bindings], 'available_resource_count':len(available)}


def create_project_requirement(
    project_id: str,
    requirement_name: str,
    requirement: dict[str, Any],
    scope_version_id: str | None = None,
    priority: str = 'required',
) -> dict[str, Any]:
    now = now_iso()
    requirement_id = new_id()
    if priority not in {'required', 'optional'}:
        raise ValueError('priority must be required or optional.')
    with connect() as conn:
        if not conn.execute('SELECT 1 FROM sys_projects WHERE id=?', (project_id,)).fetchone():
            raise ValueError('Project not found.')
        if scope_version_id:
            scope = conn.execute(
                "SELECT project_id,scope_type FROM sys_project_scope_versions WHERE id=?", (scope_version_id,)
            ).fetchone()
            if not scope or scope['project_id'] != project_id:
                raise ValueError('Data Scope version not found for this project.')
            if scope['scope_type'] != 'data':
                raise ValueError('Data requirements must reference a Data Scope version.')
        conn.execute(
            """INSERT INTO sys_project_resource_requirements
            (requirement_id,project_id,requirement_name,requirement_type,requirement_json,status,created_at,updated_at,scope_version_id,priority)
            VALUES(?,?,?,'dataset',?,'defined',?,?,?,?)""",
            (requirement_id, project_id, requirement_name, json.dumps(requirement, ensure_ascii=False), now, now, scope_version_id, priority))
        row = conn.execute('SELECT * FROM sys_project_resource_requirements WHERE requirement_id=?', (requirement_id,)).fetchone()
    return dict(row)


def bind_resource_to_task(task_id: str, resource_id: str, selection: dict[str, Any] | None = None) -> dict[str, Any]:
    now = now_iso()
    with connect() as conn:
        task = conn.execute('SELECT id,project_id FROM sys_tasks WHERE id=?', (task_id,)).fetchone()
        if not task:
            raise ValueError('Task not found.')
        resource = conn.execute('SELECT resource_id,access_status,inspection_status FROM sys_resources WHERE resource_id=?', (resource_id,)).fetchone()
        if not resource:
            raise ValueError('Resource not found.')
        project_binding = conn.execute("SELECT resource_version_id FROM sys_project_resource_bindings WHERE project_id=? AND resource_id=? AND status='active' ORDER BY updated_at DESC LIMIT 1", (task['project_id'], resource_id)).fetchone()
        if not project_binding:
            raise ValueError('Resource must be bound to the Task project before it can be assigned to the Task.')
        version_id = project_binding['resource_version_id']
        status = 'granted' if resource['access_status'] == 'available' and resource['inspection_status'] == 'inspected' else 'pending'
        existing = conn.execute('SELECT binding_id FROM sys_task_resource_bindings WHERE task_id=? AND resource_id=? AND resource_version_id IS ?', (task_id, resource_id, version_id)).fetchone()
        if existing:
            conn.execute('UPDATE sys_task_resource_bindings SET selection_json=?,access_status=? WHERE binding_id=?', (json.dumps(selection or {}, ensure_ascii=False), status, existing['binding_id']))
        else:
            conn.execute('INSERT INTO sys_task_resource_bindings(binding_id,task_id,resource_id,resource_version_id,selection_json,access_status,created_at) VALUES(?,?,?,?,?,?,?)', (new_id(), task_id, resource_id, version_id, json.dumps(selection or {}, ensure_ascii=False), status, now))
        row = conn.execute('SELECT * FROM sys_task_resource_bindings WHERE task_id=? AND resource_id=? AND resource_version_id IS ?', (task_id, resource_id, version_id)).fetchone()
    item = dict(row)
    item['selection'] = json.loads(item.pop('selection_json'))
    return item


def resolve_rolling_window(latest_valid_date: str, period: int, unit: str = 'months') -> dict[str, Any]:
    """Resolve a relative data window at runtime using the latest valid source date."""
    from datetime import date
    from calendar import monthrange
    if period < 1 or unit not in {'months', 'years'}:
        raise ValueError('period must be positive and unit must be months or years.')
    latest = date.fromisoformat(latest_valid_date[:10])
    months = period * (12 if unit == 'years' else 1)
    absolute = latest.year * 12 + latest.month - 1 - (months - 1)
    year, month0 = divmod(absolute, 12)
    month = month0 + 1
    day = min(latest.day, monthrange(year, month)[1])
    start = date(year, month, day)
    return {'start_date': start.isoformat(), 'end_date': latest.isoformat(), 'period': period, 'unit': unit, 'reference_date': latest.isoformat()}



def profile_dataset_file(path: Path, *, sample_limit: int = 100000) -> dict[str, Any]:
    """Inspect CSV business content for Discovery; returns measured facts, not readiness by itself."""
    import datetime as _dt
    path = path.resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Dataset file is not accessible: {path}")
    if path.suffix.lower() != ".csv":
        raise ValueError("Detailed Discovery profiling currently supports CSV files only.")
    missing = 0
    missing_by_column: dict[str, int] = {}
    row_count = 0
    numeric_counts: dict[str, int] = {}
    date_candidates: dict[str, list[str]] = {}
    headers: list[str] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        headers = list(reader.fieldnames or [])
        sampled_rows = 0
        for row in reader:
            row_count += 1
            if sampled_rows >= sample_limit:
                continue
            sampled_rows += 1
            for key in headers:
                value = (row.get(key) or "").strip()
                if not value:
                    missing += 1
                    missing_by_column[key] = missing_by_column.get(key, 0) + 1
                    continue
                try:
                    float(value.replace(",", ""))
                    numeric_counts[key] = numeric_counts.get(key, 0) + 1
                except ValueError:
                    pass
                key_lower = key.lower()
                if any(token in key_lower for token in ("date", "time", "month", "day")):
                    parsed = None
                    for fmt in (None, "%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%Y-%m", "%m/%d/%Y"):
                        try:
                            parsed = _dt.datetime.fromisoformat(value.replace("Z", "+00:00")) if fmt is None else _dt.datetime.strptime(value, fmt)
                            break
                        except ValueError:
                            continue
                    if parsed is not None:
                        date_candidates.setdefault(key, []).append(parsed.date().isoformat())
    date_ranges = {
        key: {"min": min(values), "max": max(values), "parsed_count": len(values)}
        for key, values in date_candidates.items() if values
    }
    inspected_rows = min(row_count, sample_limit)
    return {
        "file_name": path.name,
        "row_count": row_count,
        "sampled_rows": inspected_rows,
        "sample_limit_reached": row_count > sample_limit,
        "date_range_scope": "sampled_rows" if row_count > sample_limit else "all_rows",
        "column_count": len(headers),
        "columns": headers,
        "missing_cells_in_sample": missing,
        "missing_by_column_in_sample": missing_by_column,
        "numeric_columns": sorted(numeric_counts),
        "date_ranges": date_ranges,
        "inspection_method": "python_csv_profile",
        "inspected_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(timespec="seconds"),
    }
