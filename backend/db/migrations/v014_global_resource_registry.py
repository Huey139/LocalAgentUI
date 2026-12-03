from __future__ import annotations

VERSION = 14
NAME = "global_resource_registry_and_project_data_policy"


def load_sql() -> str:
    return """
    CREATE TABLE IF NOT EXISTS sys_resources (
        resource_id TEXT PRIMARY KEY,
        resource_name TEXT NOT NULL,
        resource_type TEXT NOT NULL CHECK (resource_type IN ('file','dataset','database','document','code','other')),
        source_type TEXT NOT NULL DEFAULT 'local_file',
        source_location TEXT NOT NULL DEFAULT '',
        file_format TEXT NOT NULL DEFAULT '',
        mime_type TEXT NOT NULL DEFAULT '',
        file_size INTEGER NOT NULL DEFAULT 0 CHECK (file_size >= 0),
        content_hash TEXT NOT NULL DEFAULT '',
        access_status TEXT NOT NULL DEFAULT 'available' CHECK (access_status IN ('available','inaccessible','pending','unsupported','failed')),
        inspection_status TEXT NOT NULL DEFAULT 'pending' CHECK (inspection_status IN ('pending','inspected','failed','unsupported')),
        schema_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(schema_json)),
        row_count INTEGER,
        metadata_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(metadata_json)),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_sys_resources_type ON sys_resources(resource_type, updated_at DESC);
    CREATE INDEX IF NOT EXISTS idx_sys_resources_hash ON sys_resources(content_hash);

    CREATE TABLE IF NOT EXISTS sys_resource_versions (
        resource_version_id TEXT PRIMARY KEY,
        resource_id TEXT NOT NULL REFERENCES sys_resources(resource_id) ON DELETE CASCADE,
        version_number INTEGER NOT NULL,
        source_location TEXT NOT NULL,
        content_hash TEXT NOT NULL DEFAULT '',
        file_size INTEGER NOT NULL DEFAULT 0,
        schema_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(schema_json)),
        row_count INTEGER,
        metadata_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(metadata_json)),
        created_at TEXT NOT NULL,
        UNIQUE(resource_id, version_number)
    );

    CREATE TABLE IF NOT EXISTS sys_project_resource_requirements (
        requirement_id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES sys_projects(id) ON DELETE CASCADE,
        requirement_name TEXT NOT NULL,
        requirement_type TEXT NOT NULL DEFAULT 'dataset',
        requirement_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(requirement_json)),
        status TEXT NOT NULL DEFAULT 'defined' CHECK (status IN ('defined','satisfied','partial','missing','waived')),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_project_resource_requirements_project ON sys_project_resource_requirements(project_id);

    CREATE TABLE IF NOT EXISTS sys_project_resource_bindings (
        binding_id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES sys_projects(id) ON DELETE CASCADE,
        resource_id TEXT NOT NULL REFERENCES sys_resources(resource_id) ON DELETE RESTRICT,
        resource_version_id TEXT REFERENCES sys_resource_versions(resource_version_id) ON DELETE SET NULL,
        purpose TEXT NOT NULL DEFAULT '',
        selection_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(selection_json)),
        status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','inactive','blocked')),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(project_id, resource_id, resource_version_id)
    );
    CREATE INDEX IF NOT EXISTS idx_project_resource_bindings_project ON sys_project_resource_bindings(project_id, status);

    CREATE TABLE IF NOT EXISTS sys_task_resource_bindings (
        binding_id TEXT PRIMARY KEY,
        task_id TEXT NOT NULL REFERENCES sys_tasks(id) ON DELETE CASCADE,
        resource_id TEXT NOT NULL REFERENCES sys_resources(resource_id) ON DELETE RESTRICT,
        resource_version_id TEXT REFERENCES sys_resource_versions(resource_version_id) ON DELETE SET NULL,
        selection_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(selection_json)),
        access_status TEXT NOT NULL DEFAULT 'pending' CHECK (access_status IN ('pending','granted','denied','failed')),
        created_at TEXT NOT NULL,
        UNIQUE(task_id, resource_id, resource_version_id)
    );

    CREATE TABLE IF NOT EXISTS sys_resource_access (
        access_id TEXT PRIMARY KEY,
        resource_id TEXT NOT NULL REFERENCES sys_resources(resource_id) ON DELETE CASCADE,
        principal_type TEXT NOT NULL CHECK (principal_type IN ('project','agent','user','task')),
        principal_id TEXT NOT NULL,
        permission TEXT NOT NULL DEFAULT 'read' CHECK (permission IN ('read','write','manage')),
        granted_at TEXT NOT NULL,
        UNIQUE(resource_id, principal_type, principal_id, permission)
    );
    CREATE INDEX IF NOT EXISTS idx_resource_access_principal ON sys_resource_access(principal_type, principal_id);
    """
