"""V2.19.2.3: a failed python_run reports the failing line, the called function's real
signature and docs, attributes and keys that exist, and a repeated error. Nothing here
is library-specific advice; the facts come from the live traceback and inspect."""
from __future__ import annotations

import json

import pytest

from backend.tools import python_diagnostics, python_tools
from backend.tools.tool_manager import ToolManager

PROJECT, TASK = "project-0001", "task-0001"


@pytest.fixture()
def run(tmp_path):
    manager = ToolManager()
    python_tools.register_python_tools(manager, tmp_path, PROJECT, TASK)
    artifacts = tmp_path / "workspaces" / PROJECT / "artifacts"
    artifacts.mkdir(parents=True)
    (artifacts / "sales.csv").write_text("order_date,region,revenue_nzd\n2025-01-03,North,10\n2025-02-05,South,20\n")

    def call(name, args):
        raw = json.loads(manager.execute(name, args))
        return raw.get("result", raw) if isinstance(raw.get("result"), dict) else raw
    return call


PDF_BUG = '''import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
plt.figure()
plt.plot([1, 2, 3])
plt.savefig("trend.png")
pdf = PdfPages("eda_report.pdf")
pdf.savefig("trend.png")
pdf.close()
'''


def test_the_failing_line_and_the_real_signature_of_the_called_function(run):
    result = run("python_run", {"code": PDF_BUG})
    assert result["success"] is False
    assert result["error_line"] == 9 and result["failing_code"] == 'pdf.savefig("trend.png")'
    assert result["called_function"] == "matplotlib.backends.backend_pdf.PdfPages.savefig"
    assert result["function_signature"].startswith("savefig(self, figure=None")
    assert "figure" in result["function_doc"] and "Figure" in result["function_doc"]
    assert "line 9" in result["next_step"] and "function_doc" in result["next_step"]
    assert python_diagnostics.MARKER not in result["stderr"]
    assert "ValueError: No figure trend.png" in result["stderr"]


def test_the_same_error_twice_is_called_out_and_the_right_fix_runs(run):
    run("python_run", {"code": PDF_BUG})
    again = run("python_patch_run", {"edits": [{"old": "plt.figure()", "new": "plt.figure(figsize=(8, 4))"}]})
    assert again["same_error_again"] is True and again["next_step"].startswith("SAME ERROR AS THE PREVIOUS RUN")
    fixed = run("python_patch_run", {"edits": [
        {"old": "plt.figure(figsize=(8, 4))", "new": "fig = plt.figure(figsize=(8, 4))"},
        {"old": 'pdf.savefig("trend.png")', "new": "pdf.savefig(fig)"},
    ]})
    assert fixed["success"] is True and "eda_report.pdf" in fixed["files_written"]
    # After a success the next error is not "the same again".
    other = run("python_run", {"code": PDF_BUG})
    assert "same_error_again" not in other


def test_an_attribute_that_exists_on_an_accessor_is_found(run):
    result = run("python_run", {"code": 'import pandas as pd\ndf = pd.read_csv("sales.csv")\n'
                                        'df["order_date"] = pd.to_datetime(df["order_date"])\nprint(df["order_date"].year)\n'})
    assert result["failing_code"] == 'print(df["order_date"].year)'
    assert "use .dt.year" in result["hint"]
    assert "called_function" not in result  # pandas' internal __getattr__ is not reported


def test_a_missing_key_lists_the_real_columns(run):
    result = run("python_run", {"code": 'import pandas as pd\ndf = pd.read_csv("sales.csv")\nprint(df["revenue"].sum())\n'})
    assert "order_date, region, revenue_nzd" in result["hint"] and "Closest: revenue_nzd" in result["hint"]


def test_a_syntax_error_names_its_line(run):
    result = run("python_run", {"code": "x = 1\ny = (2,\nprint(y)\n"})
    assert result["success"] is False and result["error_line"] in {2, 3}


def test_a_rewrite_sent_as_a_patch_is_refused():
    code = "\n".join(f"a{i} = {i}" for i in range(60))
    with pytest.raises(ValueError, match="that is a rewrite, not a fix"):
        python_tools.apply_script_edits(code, [{"old": "a1 = 1", "new": "\n".join(f"b{i} = {i}" for i in range(50))}])


def test_parse_leaves_ordinary_stderr_alone():
    assert python_diagnostics.parse("warning only\n") == ("warning only\n", {})
    clean, diag = python_diagnostics.parse('Traceback...\nValueError: x\n\n__PYRUN_DIAG__{"line": 3}\n')
    assert diag == {"line": 3} and "__PYRUN_DIAG__" not in clean and "ValueError: x" in clean


def test_the_sandbox_prelude_runs_scripts_through_the_diagnostics():
    from backend.tools import python_sandbox
    compile(python_sandbox.PRELUDE, "prelude", "exec")
    assert python_sandbox.PRELUDE.rstrip().endswith("_pyrun_main(_CODE, _globals)")
    assert 'exec(compile(_CODE, "script.py", "exec"), _globals)' not in python_sandbox.PRELUDE.split("def _pyrun_main")[0]
