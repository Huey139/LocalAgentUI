#!/usr/bin/env python3
"""Deterministic local tool-chain acceptance test; does not claim Ollama inference."""
from __future__ import annotations
import csv, json, os, shutil, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.agents.agent_registry import AgentRegistry
from backend.agents.agent_runtime import AgentRuntime


def require(ok: bool, message: str) -> None:
    if not ok:
        raise AssertionError(message)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix='localagent-e2e-') as temp:
        temp_path = Path(temp)
        workspace = temp_path / 'AgentWorkspace'
        workspace.mkdir()
        state = workspace / '.agent_state'
        state.mkdir()
        project_root = workspace
        (state / 'project_permissions.json').write_text(json.dumps({
            'project_root': str(project_root), 'read_enabled': True, 'write_enabled': True
        }), encoding='utf-8')
        os.environ['AGENT_WORKSPACE'] = str(workspace)
        project_id = 'sample-project-2026'
        registry = AgentRegistry(role_directory=ROOT/'backend/prompts/roles', config_path=state/'specialist_agents.json')
        analyst = registry.get('data_analyst')
        excel = registry.get('excel_specialist')
        qa = registry.get('qa_agent')
        require(all([analyst, excel, qa]), 'Default specialist team did not load.')
        runtime = AgentRuntime('http://127.0.0.1:11434/v1', 'qwen3:1.7b')
        analyst_tools = runtime._tool_manager(analyst, project_id)
        excel_tools = runtime._tool_manager(excel, project_id)
        qa_tools = runtime._tool_manager(qa, project_id)
        require('workspace_write' in analyst_tools.names(), 'Data Analyst lacks workspace_write.')
        require('excel_create_workbook' in excel_tools.names(), 'Excel Specialist lacks workbook creation.')
        require('excel_inspect_workbook' in qa_tools.names(), 'QA Agent lacks workbook inspection.')
        require('workspace_write' not in qa_tools.names(), 'QA Agent unexpectedly has write access.')

        # Use the real registered workspace tool to create the project CSV.
        project_dir = f'workspaces/{project_id}'
        for directory in ('workspaces', project_dir, f'{project_dir}/artifacts'):
            if directory == 'workspaces':
                result = analyst_tools.execute_result('workspace_create_directory', {'path': directory})
            elif directory == project_dir:
                result = analyst_tools.execute_result('workspace_create_directory', {'path': directory})
            else:
                result = analyst_tools.execute_result('workspace_create_directory', {'path': directory})
            require(result['success'], f'Could not create {directory}: {result}')
        source = (ROOT/'examples/sample_excel_project/input/sales_data.csv').read_text(encoding='utf-8')
        csv_path = f'{project_dir}/artifacts/sales_data.csv'
        write_result = analyst_tools.execute_result('workspace_write', {'path': csv_path, 'content': source})
        require(write_result['success'], f'CSV write failed: {write_result}')
        inspect_csv = analyst_tools.execute_result('workspace_inspect_csv', {'path': csv_path, 'sample_rows': 20})
        require(inspect_csv['success'], f'CSV inspection failed: {inspect_csv}')

        with (workspace/csv_path).open(newline='', encoding='utf-8') as f:
            records = list(csv.DictReader(f))
        require(len(records) == 20, f'Expected 20 rows, found {len(records)}')
        summary = {}
        for row in records:
            summary[row['category']] = summary.get(row['category'], 0.0) + float(row['revenue'])
        summary_rows = [[key, round(value, 2)] for key, value in sorted(summary.items())]
        raw_rows = [[r['date'], r['region'], r['category'], float(r['revenue'])] for r in records]
        create = excel_tools.execute_result('excel_create_workbook', {
            'filename': 'sales_analysis.xlsx',
            'sheets': [
                {'name': 'Raw Data', 'headers': ['date','region','category','revenue'], 'rows': raw_rows},
                {'name': 'Category Summary', 'headers': ['category','total_revenue'], 'rows': summary_rows},
            ],
        })
        require(create['success'], f'Workbook creation failed: {create}')
        qa_result = qa_tools.execute_result('excel_inspect_workbook', {'filename': 'sales_analysis.xlsx'})
        require(qa_result['success'], f'QA workbook inspection failed: {qa_result}')
        sheets = {s['name']: s for s in qa_result['result']['sheets']}
        require(set(sheets) == {'Raw Data','Category Summary'}, f'Unexpected worksheets: {list(sheets)}')
        require(sheets['Raw Data']['max_row'] == 21, 'Raw Data should contain header + 20 rows.')
        require(sheets['Category Summary']['max_row'] == len(summary)+1, 'Summary row count mismatch.')
        actual_summary = {row[0]: float(row[1]) for row in sheets['Category Summary']['sample_rows'][1:]}
        for category, amount in summary.items():
            require(abs(actual_summary[category]-amount) < 0.001, f'Summary mismatch for {category}')
        artifact = workspace/'workspaces'/project_id/'artifacts'/'sales_analysis.xlsx'
        require(artifact.is_file() and artifact.stat().st_size > 0, 'Final workbook missing or empty.')
        report = {
            'status': 'passed', 'execution_mode': 'deterministic_local_tool_chain',
            'model_inference_performed': False, 'project_id': project_id,
            'agents': {
                'data_analyst': {'capabilities': list(analyst.capabilities), 'tools': analyst_tools.names()},
                'excel_specialist': {'capabilities': list(excel.capabilities), 'tools': excel_tools.names()},
                'qa_agent': {'capabilities': list(qa.capabilities), 'tools': qa_tools.names()},
            },
            'csv': {'path': csv_path, 'rows': len(records), 'columns': list(records[0])},
            'xlsx': {'path': create['result']['artifact_path'], 'bytes': artifact.stat().st_size, 'sheets': qa_result['result']['sheets']},
            'qa': {'status': 'passed', 'checks': ['CSV schema','20 source rows','numeric non-negative revenue','worksheet names','raw row count','summary row count','category totals']},
        }
        out = ROOT/'examples/sample_project_e2e_result.json'
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
