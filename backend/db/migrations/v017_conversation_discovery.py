from __future__ import annotations

VERSION = 17
NAME = "conversation_workflow_and_project_discovery"


def load_sql() -> str:
    return """
    CREATE TABLE IF NOT EXISTS sys_project_discoveries (
        discovery_id TEXT PRIMARY KEY,
        title TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'open' CHECK (status IN (
            'open','requirement_discovery','data_source_identification','data_assessment',
            'feasibility_review','awaiting_confirmation','ready_for_initiation',
            'converted_to_proposal','on_hold','abandoned'
        )),
        origin_chat_id TEXT NOT NULL,
        current_chat_id TEXT NOT NULL,
        original_request TEXT NOT NULL,
        business_objective TEXT NOT NULL DEFAULT '',
        requirements_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(requirements_json)),
        expected_outputs_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(expected_outputs_json)),
        data_sources_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(data_sources_json)),
        assessments_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(assessments_json)),
        feasibility_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(feasibility_json)),
        acceptance_criteria_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(acceptance_criteria_json)),
        unresolved_items_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(unresolved_items_json)),
        confirmations_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(confirmations_json)),
        linked_proposal_id TEXT REFERENCES sys_project_proposals(id) ON DELETE SET NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    ALTER TABLE sys_project_proposals ADD COLUMN discovery_id TEXT REFERENCES sys_project_discoveries(discovery_id) ON DELETE SET NULL;
    CREATE INDEX IF NOT EXISTS idx_project_proposals_discovery ON sys_project_proposals(discovery_id);

    CREATE INDEX IF NOT EXISTS idx_project_discoveries_chat
      ON sys_project_discoveries(current_chat_id, updated_at DESC);
    CREATE INDEX IF NOT EXISTS idx_project_discoveries_status
      ON sys_project_discoveries(status, updated_at DESC);

    CREATE TABLE IF NOT EXISTS sys_conversation_workflows (
        chat_id TEXT PRIMARY KEY,
        intent TEXT NOT NULL DEFAULT 'general_conversation',
        workflow_state TEXT NOT NULL DEFAULT 'general',
        discovery_id TEXT REFERENCES sys_project_discoveries(discovery_id) ON DELETE SET NULL,
        context_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(context_json)),
        updated_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_conversation_workflows_discovery
      ON sys_conversation_workflows(discovery_id);

    CREATE TABLE IF NOT EXISTS sys_workflow_checkpoints (
        checkpoint_id TEXT PRIMARY KEY,
        chat_id TEXT NOT NULL,
        workflow_type TEXT NOT NULL,
        workflow_id TEXT NOT NULL,
        step_name TEXT NOT NULL,
        checkpoint_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(checkpoint_json)),
        status TEXT NOT NULL DEFAULT 'saved' CHECK (status IN ('saved','resumed','completed','abandoned')),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_workflow_checkpoints_lookup
      ON sys_workflow_checkpoints(chat_id, workflow_type, workflow_id, updated_at DESC);
    """ 
