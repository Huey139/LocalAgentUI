"""V2.22.6.0: questions about a Project's results are answered from its files; a value that is not
there is reported as not computed; a turn that runs out of tool calls still answers."""
from __future__ import annotations

import asyncio
import json

import pytest

from backend import database
from backend.services import project_results


@pytest.fixture()
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "r.db")
    database.initialize_database()
    stamp = database.now_iso()
    spec = {"outputs": [{"file": "metrics.csv", "must_contain": "model, r2, mse"}, {"file": "predictions.csv", "must_contain": "t, forecast"}]}
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,objective,created_at,updated_at) VALUES('p','P','o',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,description,status,qa_status,spec_json,created_at,updated_at) "
                     "VALUES('t','p','Models','d','completed','passed',?,?,?)", (json.dumps(spec), stamp, stamp))
    from backend.orchestration.project_orchestrator import _project_artifact_dir
    folder = _project_artifact_dir("p")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "metrics.csv").write_text("model,r2,mse\nlinear,0.756,1234.5\nrandom_forest,0.81,980.1\n")
    (folder / "fit_models.py").write_text("from sklearn.metrics import r2_score, mean_squared_error\nprint('R² =', r2)\n")
    (folder / "summary.md").write_text("# Summary\nThe linear trend R2 is 0.756.\n")
    return folder


def test_metrics_are_found_with_the_file_they_come_from(project):
    found = project_results.find("p", ["R²", "mse"])
    assert found["tables"][0]["file"] == "metrics.csv" and found["tables"][0]["rows"][0].startswith("linear,0.756")
    assert {hit["file"] for hit in found["found"]["R²"]} >= {"metrics.csv", "summary.md", "fit_models.py"}
    assert found["not_found"] == []


def test_a_value_nobody_computed_is_reported_as_not_computed(project):
    found = project_results.find("p", ["mape"])
    assert found["found"] == {} and found["not_found"] == ["mape"] and found["note"].startswith("NOT COMPUTED: mape")


def test_requirement_codes_and_planning_notes_are_not_mistaken_for_r2_v22700(project):
    (project / ".planning").mkdir()
    (project / ".planning" / "plan.md").write_text("Requirements delivered: R1, R2, R3\nmodel R2 0.99\n")
    (project / "metrics.csv").write_text("model,mse\nlinear,1234.5\n")
    (project / "summary.md").write_text("# Summary\nInput: coffee.csv (R2)\nRequirements R1, R2 and R4 are covered.\n")
    (project / "fit_models.py").write_text("print('done')\n")
    found = project_results.find("p", ["r2", "MSE"])
    assert found["not_found"] == ["r2"] and "MSE" in found["found"]
    assert "NOT COMPUTED: r2" in found["note"]


def test_aliases_find_the_metric_under_its_other_names_v22700(project):
    (project / "metrics.csv").write_text("model,value\nlinear,0.75\n")
    (project / "summary.md").write_text("Coefficient of determination: 0.75; root mean squared error 35.1\n")
    found = project_results.find("p", ["R2", "rmse"])
    assert found["not_found"] == [] and found["found"]["rmse"][0]["file"] == "summary.md"


def test_a_metric_only_in_code_is_said_to_have_no_saved_value_v22700(project):
    (project / "metrics.csv").write_text("model,value\nlinear,0.75\n")
    (project / "summary.md").write_text("# Summary\n")
    found = project_results.find("p", ["r2"])
    assert found["found"]["r2"][0]["file"] == "fit_models.py" and "only in scripts" in found["note"]


def test_a_deliverable_is_read_bounded_and_outside_files_are_refused(project):
    table = project_results.read("p", "metrics.csv")
    assert table["columns"] == ["model", "r2", "mse"] and table["row_count"] == 2
    with pytest.raises(ValueError):
        project_results.read("p", "../../r.db")
    with pytest.raises(FileNotFoundError, match="metrics.csv"):
        project_results.read("p", "nope.csv")


def test_the_main_agent_sees_the_result_files_and_the_answer_policy(project):
    block = project_results.prompt_block("p")
    assert "Models [completed, QA passed]: metrics.csv, predictions.csv (not written yet)" in block
    assert "not computed" in block and "do not search chat history" in block


def test_the_result_tools_are_offered_and_need_no_project_id():
    from backend import main
    names = {schema["function"]["name"] for schema in main._management_tool_schemas()}
    assert {"find_project_results", "read_project_deliverable"} <= names


def test_a_turn_out_of_tool_calls_still_answers_from_the_evidence(monkeypatch):
    from backend import main
    seen = {}

    async def fake(client, body, on_delta=None):
        seen.update(body)
        return {"choices": [{"message": {"content": "metrics.csv: linear R² 0.756, MSE 1234.5; random forest R² 0.81, MSE 980.1."}}]}

    monkeypatch.setattr(main, "_stream_ollama_chat_completion", fake)
    answer = asyncio.run(main._final_answer_without_tools(None, {"model": "m", "tools": [{}], "options": {}},
                                                          [{"role": "user", "content": "R2?"}], "R2?"))
    assert answer.startswith("metrics.csv") and "tools" not in seen and seen["think"] is False
    assert seen["messages"][-1]["content"].startswith("You have used all tool calls")


def test_numbers_in_an_answer_must_come_from_the_evidence_v22700():
    from backend.services.answer_grounding import unsupported_numbers
    evidence = ['{"rows": [["25", "74.04633249480285", "72.67289360268563"]]}', "The dataset contains exactly 1576 data rows."]
    answer = ("| Linear | 74.05 |\n| Random forest | 72.67 |\nThe linear model is 1.38 higher.\n"
              "1. Span: 23 months\n2. Temperature range 6.9 to -2.2\n- 1576 rows")
    assert unsupported_numbers(answer, evidence) == ["23", "6.9", "-2.2"]
    assert unsupported_numbers("R² was not computed for either model.", evidence) == []


def test_unsupported_numbers_get_one_rewrite_then_a_note_in_the_set_language_v22700(monkeypatch):
    from backend import main
    calls = []

    async def fake(client, body, on_delta=None):
        calls.append(body)
        return {"choices": [{"message": {"content": "R² and MSE were not computed. The forecasts are 74.05 and 72.67 (predictions.csv)."}}]}

    monkeypatch.setattr(main, "_stream_ollama_chat_completion", fake)
    messages = [{"role": "user", "content": "R2?"},
                {"role": "tool", "name": "read_project_deliverable", "content": '{"rows": [["74.0463", "72.6729"]]}'}]
    fixed = asyncio.run(main._ground_project_answer({"model": "m", "tools": [{}], "options": {}}, messages,
                                                    "R²: 0.93, MSE: 410.2 (predictions.csv)", "R2?"))
    assert fixed.startswith("R² and MSE were not computed") and "Note:" not in fixed
    assert calls[0]["messages"][-1]["content"].startswith("CHECK FAILED: these numbers") and "tools" not in calls[0]

    async def stubborn(client, body, on_delta=None):
        return {"choices": [{"message": {"content": "R²: 0.93"}}]}

    monkeypatch.setattr(main, "_stream_ollama_chat_completion", stubborn)
    flagged = asyncio.run(main._ground_project_answer({"model": "m", "options": {}}, messages, "R²: 0.93", "R2?"))
    assert flagged.endswith("these numbers were not found in the project files; treat them with care: 0.93")


def test_answers_that_did_not_read_project_files_are_left_alone_v22700():
    from backend import main
    answer = "The plan has 4 tasks and 2 are done in 12.5 hours."
    assert asyncio.run(main._ground_project_answer(None, [{"role": "user", "content": "status?"}], answer, "status?")) == answer


def test_a_wrong_argument_gets_the_installed_signature_attached_v22700():
    from backend.tools.python_tools import attach_api_docs
    code = "from sklearn.metrics import mean_squared_error\nprint(mean_squared_error([1, 2], [1, 3], squared=False))\n"
    result = {"success": False, "stderr": "Traceback\nTypeError: mean_squared_error() got an unexpected keyword argument 'squared'"}
    attach_api_docs(result, code)
    doc = result["api_docs"][0]
    assert doc["name"] == "sklearn.metrics.mean_squared_error" and "sample_weight" in doc["signature"]
    assert len(json.dumps(doc)) < 2500 and "squared" in doc["why"]


def test_a_misspelt_name_returns_the_closest_existing_names_v22700():
    from backend.tools.python_api_docs import lookup
    found = lookup("sklearn.metrics.r2score")
    assert "r2_score" in found["close_matches"]
    assert lookup("os; rm -rf /")["error"].startswith("give a dotted name")


def test_specialists_get_the_lookup_tool_with_python_v22700(tmp_path):
    from backend.tools.python_tools import register_python_tools

    class Manager:
        def __init__(self):
            self.names = []

        def register(self, name, *_args):
            self.names.append(name)

    manager = Manager()
    register_python_tools(manager, tmp_path, "p", "t")
    assert "lookup_python_api" in manager.names


def test_modelling_tasks_get_the_method_card_v22700():
    from backend.services import task_spec
    card = task_spec.method_card()
    assert "TimeSeriesSplit" in card and "cannot extrapolate" in card and len(card) < 3000
    assert task_spec.is_modelling_spec({"goal": "Forecast next month with a random forest"})
    assert not task_spec.is_modelling_spec({"goal": "Format the budget workbook"})
