"""V2.22.0.1: T5 (a PDF report with a chart) failed six times. The Specialist could not build
a PDF with a chart (pypdf cannot draw, fitz is not installed), and the Task told it to use
excel_report_from_csv, which writes only .xlsx."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.orchestration.deliverable_checks import count_images
from backend.tools.report_tools import build_report, parse_markdown


def _chart(folder: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots()
    ax.plot(range(1, 25), [100 + 5 * i for i in range(24)], "b-o")
    fig.savefig(folder / "chart.png", dpi=80)
    plt.close(fig)


MARKDOWN = """## 一、月度趋势
24 个月净销售额整体上升，月均增长 **179.87** 元。

![月度净销售额与 2026-11 预测点](chart.png)

## 二、预测结论
- 2026-11 预测净销售额：6,750.89 元
- R² = 0.756

## 三、主要影响因素
| 变量 | 系数 |
|---|---|
| 外卖 | 18.12 |

[[table: drivers.csv]]
"""


def test_markdown_is_parsed_into_report_blocks():
    kinds = [block["kind"] for block in parse_markdown(MARKDOWN)]
    assert kinds == ["heading", "para", "image", "heading", "bullets", "heading", "table", "csv_table"]


@pytest.mark.parametrize("output", ["sales_report.pdf", "sales_report.html"])
def test_report_build_writes_a_report_with_its_chart_and_numbers(tmp_path, output):
    from backend.orchestration.deliverable_checks import deliverable_text
    _chart(tmp_path)
    (tmp_path / "drivers.csv").write_text("variable,coefficient\n外卖,18.12\n商场,11.39\n", encoding="utf-8")
    result = build_report(tmp_path, f"artifacts/{output}", "咖啡连锁销售分析报告", MARKDOWN)
    assert result["success"] and result["images"] == 1 and result["sections"][0] == "一、月度趋势"
    assert count_images(tmp_path / output) == 1
    text = deliverable_text(tmp_path / output)
    assert "6,750.89" in text and "商场" in text and "预测结论" in text


def test_report_build_explains_what_is_missing(tmp_path):
    missing = build_report(tmp_path, "r.pdf", "t", "## a\ntext\n\n![c](chart.png)")
    assert not missing["success"] and "chart.png does not exist" in missing["error"] and "savefig" in missing["error"]
    wrong_type = build_report(tmp_path, "r.xlsx", "t", "## a\ntext")
    assert not wrong_type["success"] and ".xlsx" in wrong_type["error"]
    empty = build_report(tmp_path, "r.pdf", "t", "## only a heading")
    assert not empty["success"] and "no report text" in empty["error"]
    with pytest.raises(ValueError, match="outside the project's artifacts folder"):
        build_report(tmp_path, "../outside.pdf", "t", "## a\ntext")


def test_a_matplotlib_pdf_chart_counts_and_a_blank_page_does_not(tmp_path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from pypdf import PageObject, PdfWriter
    fig, ax = plt.subplots()
    ax.plot(range(24), [i * i for i in range(24)], "b-o")
    fig.savefig(tmp_path / "vector.pdf")
    plt.close(fig)
    writer = PdfWriter()
    writer.add_page(PageObject.create_blank_page(width=612, height=792))
    writer.write(str(tmp_path / "blank.pdf"))
    assert count_images(tmp_path / "vector.pdf") == 1
    assert count_images(tmp_path / "blank.pdf") == 0


def test_a_failed_chart_check_says_how_to_fix_it(tmp_path):
    from backend.orchestration.checks import run_checks
    build_report(tmp_path, "sales_report.pdf", "t", "## a\nonly text")
    result = run_checks([{"type": "image_count", "file": "sales_report.pdf"}], tmp_path)[0]
    assert result["status"] == "fail" and "report_build" in result["message"]


def test_the_plan_cannot_name_an_excel_tool_for_a_pdf_report():
    from backend.services.task_spec import _tool_problems
    item = {"name": "T5", "description": "生成 sales_report.pdf。使用 excel_report_from_csv 工具从 monthly_sales.csv 生成报告。", "spec": {}}
    problems = _tool_problems(item, "Task T5 (T5)", [{"file": "sales_report.pdf"}])
    assert problems and "excel_report_from_csv, which writes only .xlsx" in problems[0] and "report_build" in problems[0]
    assert _tool_problems(item, "Task T5 (T5)", [{"file": "sales_report.xlsx"}]) == []


def test_a_report_task_is_told_to_use_report_build():
    from backend.orchestration.project_orchestrator import REPORT_NOTE, _report_outputs
    task = {"deliverables_json": json.dumps(["sales_report.pdf"]),
            "spec_json": json.dumps({"outputs": [{"file": "summary.html", "must_contain": "x"}]})}
    assert _report_outputs(task) == ["sales_report.pdf", "summary.html"]
    assert _report_outputs({"deliverables_json": '["a.csv"]', "spec_json": None}) == []
    assert "report_build" in REPORT_NOTE and "only .xlsx" in REPORT_NOTE


def test_specialists_get_report_build_and_qa_does_not(tmp_path, monkeypatch):
    from backend.tools.report_tools import register_report_tools
    from backend.tools.tool_manager import ToolManager
    manager = ToolManager()
    register_report_tools(manager, tmp_path)
    _chart(tmp_path)
    reply = manager.execute_result("report_build", {"output": "r.pdf", "title": "报告", "markdown": "## 结论\n上升。\n\n![图](chart.png)"})
    assert reply["result"]["success"] and (tmp_path / "r.pdf").exists()
    source = Path("backend/agents/agent_runtime.py").read_text(encoding="utf-8")
    assert 'if project_id and agent.agent_id != "qa_agent":\n                # V2.22.0.1' in source
