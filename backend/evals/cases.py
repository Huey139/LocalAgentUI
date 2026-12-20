"""Eval cases. Each case names where the defect came from (a real run), the contract it
is checked against, how the deliverable is changed, and whether it should be accepted."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .data import CHANNEL_BASELINE, SOURCE, STORE_BASELINE, drivers, report_html

# --- Contracts (the checks a planner would write for each Task) --------------------------------

MONTHLY = [
    {"type": "row_count", "file": "monthly_totals.csv", "equals": 24},
    {"type": "column_range", "file": "monthly_totals.csv", "column": "t", "from": 1, "to": 24},
    {"type": "sum_equals", "file": "monthly_totals.csv", "column": "net_sales", "source_file": SOURCE, "source_column": "net_sales"},
    {"type": "sum_equals", "file": "monthly_totals.csv", "column": "order_count", "source_file": SOURCE, "source_column": "*"},
    {"type": "recompute_aggregate", "file": "monthly_totals.csv", "period_column": "month", "value_column": "net_sales",
     "source_file": SOURCE, "date_column": "order_date", "source_column": "net_sales"},
]
FORECAST = [
    {"type": "recompute_trend", "value": {"file": "forecast.csv", "column": "forecast", "where": {"t": 25}},
     "source_file": SOURCE, "date_column": "order_date", "source_column": "net_sales"},
    {"type": "formula_equals", "value": {"file": "forecast.csv", "column": "forecast", "where": {"t": 25}},
     "expr": "a + b * 25", "vars": {"a": {"file": "trend.json", "key": "intercept"}, "b": {"file": "trend.json", "key": "slope"}}},
    {"type": "plausible_range", "value": {"file": "forecast.csv", "column": "forecast", "where": {"t": 25}},
     "reference": {"file": "monthly_totals.csv", "column": "net_sales"}},
    {"type": "value_between", "value": {"file": "trend.json", "key": "r2"}, "min": 0, "max": 1},
]
DRIVERS = [
    {"type": "recompute_ols", "file": "drivers.csv", "variable_column": "variable", "coef_column": "coefficient",
     "source_file": SOURCE, "target": "net_sales", "numeric": ["promotion", "temperature"],
     "categorical": {"store_type": STORE_BASELINE, "channel": CHANNEL_BASELINE}},
    {"type": "values_exclude", "file": "drivers.csv", "column": "variable", "values": ["order_id", "net_sales"]},
]
REPORT = [
    {"type": "value_appears_in", "file": "report.html", "value": {"file": "trend.json", "key": "forecast_t25"}},
    {"type": "image_count", "file": "report.html", "min": 1},
]
PDF_REPORT = [
    {"type": "value_appears_in", "file": "sales_report.pdf", "value": {"file": "trend.json", "key": "forecast_t25"}},
    {"type": "image_count", "file": "sales_report.pdf", "min": 1},
]


@dataclass
class Case:
    id: str
    origin: str
    checks: list[dict[str, Any]]
    change: Callable[[Path, dict[str, Any]], None] | None
    should_pass: bool
    layer: str = "L1"
    tags: list[str] = field(default_factory=list)


def _csv(folder: Path, name: str):
    import pandas as pd
    return pd.read_csv(folder / name)


def _save(frame, folder: Path, name: str) -> None:
    frame.to_csv(folder / name, index=False)


def _json(folder: Path, name: str) -> dict[str, Any]:
    return json.loads((folder / name).read_text(encoding="utf-8"))


# --- Defects seen in real runs -----------------------------------------------------------------

def month_of_year(folder: Path, base: dict[str, Any]) -> None:
    """Coffee T2: grouped by month number, so two years collapse into 12 rows."""
    import pandas as pd
    orders = base["orders"].copy()
    orders["m"] = pd.to_datetime(orders["order_date"]).dt.month
    grouped = orders.groupby("m").agg(net_sales=("net_sales", "sum"), order_count=("order_id", "count")).reset_index()
    grouped["month"] = [f"2026-{m:02d}" for m in grouped["m"]]
    grouped["t"] = range(1, len(grouped) + 1)
    _save(grouped[["month", "t", "net_sales", "order_count"]], folder, "monthly_totals.csv")


def t_from_zero(folder: Path, base: dict[str, Any]) -> None:
    monthly = _csv(folder, "monthly_totals.csv")
    monthly["t"] = monthly["t"] - 1
    _save(monthly, folder, "monthly_totals.csv")


def rows_dropped(folder: Path, base: dict[str, Any]) -> None:
    """Rows silently filtered (promotion orders dropped) before aggregating."""
    from .data import monthly_totals
    _save(monthly_totals(base["orders"][base["orders"]["promotion"] == 0]), folder, "monthly_totals.csv")


def wrong_time_index(folder: Path, base: dict[str, Any]) -> None:
    """Coffee T3: a trend fitted on the wrong index; files agree with each other but not with the data."""
    import numpy as np
    monthly = base["monthly"]
    y = monthly["net_sales"].values.astype(float)
    t = np.arange(0, len(y) * 30, 30, dtype=float)
    slope, intercept = np.polyfit(t, y, 1)
    wrong = {"slope": float(slope * 30 / 12), "intercept": float(intercept), "r2": 0.7, "n_months": 24}
    wrong["forecast_t25"] = wrong["intercept"] + wrong["slope"] * 25
    (folder / "trend.json").write_text(json.dumps(wrong), encoding="utf-8")
    forecast = _csv(folder, "forecast.csv")
    forecast["forecast"] = round(wrong["forecast_t25"], 2)
    _save(forecast, folder, "forecast.csv")


def forecast_inconsistent(folder: Path, base: dict[str, Any]) -> None:
    forecast = _csv(folder, "forecast.csv")
    forecast["forecast"] = forecast["forecast"] * 1.06
    _save(forecast, folder, "forecast.csv")


def forecast_implausible(folder: Path, base: dict[str, Any]) -> None:
    trend = _json(folder, "trend.json")
    trend["slope"] *= 30
    trend["forecast_t25"] = trend["intercept"] + trend["slope"] * 25
    (folder / "trend.json").write_text(json.dumps(trend), encoding="utf-8")
    forecast = _csv(folder, "forecast.csv")
    forecast["forecast"] = round(trend["forecast_t25"], 2)
    _save(forecast, folder, "forecast.csv")


def r2_out_of_range(folder: Path, base: dict[str, Any]) -> None:
    trend = _json(folder, "trend.json")
    trend["r2"] = 75.6
    (folder / "trend.json").write_text(json.dumps(trend), encoding="utf-8")


def drivers_mislabelled(folder: Path, base: dict[str, Any]) -> None:
    """Coffee T4: coefficients attached to the wrong variable names."""
    table = _csv(folder, "drivers.csv")
    names = table["variable"].tolist()
    a, b = names.index("store_type[商场]"), names.index("channel[外卖]")
    names[a], names[b] = names[b], names[a]
    table["variable"] = names
    _save(table, folder, "drivers.csv")


def baseline_included(folder: Path, base: dict[str, Any]) -> None:
    import pandas as pd
    table = _csv(folder, "drivers.csv")
    table = pd.concat([table, pd.DataFrame([{"variable": "store_type[社区]", "coefficient": 0.0}])], ignore_index=True)
    _save(table, folder, "drivers.csv")


def forbidden_feature(folder: Path, base: dict[str, Any]) -> None:
    import pandas as pd
    table = _csv(folder, "drivers.csv")
    table = pd.concat([table, pd.DataFrame([{"variable": "order_id", "coefficient": 0.0001}])], ignore_index=True)
    _save(table, folder, "drivers.csv")


def baseline_wrong(folder: Path, base: dict[str, Any]) -> None:
    """OLS fitted with 商场 as the store baseline while the contract pins 社区."""
    import numpy as np
    import pandas as pd
    data = base["orders"]
    columns = {"Intercept": np.ones(len(data)), "promotion": data["promotion"].astype(float), "temperature": data["temperature"].astype(float)}
    for level in ("社区", "写字楼"):
        columns[f"store_type[{level}]"] = (data["store_type"] == level).astype(float)
    for level in ("外带", "外卖"):
        columns[f"channel[{level}]"] = (data["channel"] == level).astype(float)
    design = pd.DataFrame(columns)
    coefficients, *_ = np.linalg.lstsq(design.values, data["net_sales"].values, rcond=None)
    _save(pd.DataFrame({"variable": list(design.columns), "coefficient": coefficients}), folder, "drivers.csv")


def report_number_invented(folder: Path, base: dict[str, Any]) -> None:
    (folder / "report.html").write_text(report_html(base["trend"]["forecast_t25"] * 1.08), encoding="utf-8")


def report_without_chart(folder: Path, base: dict[str, Any]) -> None:
    (folder / "report.html").write_text(report_html(base["trend"]["forecast_t25"], charts=0), encoding="utf-8")


def file_missing(folder: Path, base: dict[str, Any]) -> None:
    (folder / "forecast.csv").unlink()


def _chart_png(folder: Path, base: dict[str, Any]) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    monthly = base["monthly"]
    fig, ax = plt.subplots(figsize=(8, 4.5))
    ax.plot(monthly["t"], monthly["net_sales"], "b-o")
    ax.plot(25, base["trend"]["forecast_t25"], "r^", markersize=12)
    fig.savefig(folder / "trend_chart.png", dpi=100)
    plt.close(fig)


def _report_markdown(base: dict[str, Any], chart: bool = True) -> str:
    image = "![月度净销售额与 2026-11 预测点](trend_chart.png)\n\n" if chart else ""
    return (f"## 月度趋势\n24 个月净销售额整体上升。\n\n{image}## 预测结论\n- 2026-11 预测净销售额：{base['trend']['forecast_t25']:,.2f} 元\n\n"
            "## 主要影响因素\n[[table: drivers.csv]]\n")


def pdf_report_tool(folder: Path, base: dict[str, Any]) -> None:
    """T5 on 2.22.0.1: the chart saved as PNG, the report built by report_build."""
    from ..tools.report_tools import build_report
    _chart_png(folder, base)
    result = build_report(folder, "sales_report.pdf", "咖啡连锁销售分析", _report_markdown(base))
    assert result["success"], result


def pdf_report_vector_chart(folder: Path, base: dict[str, Any]) -> None:
    """A chart page saved straight from matplotlib as PDF: drawn with paths, not an image."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    monthly = base["monthly"]
    fig, ax = plt.subplots(figsize=(8, 6))
    ax.plot(monthly["t"], monthly["net_sales"], "b-o")
    ax.plot(25, base["trend"]["forecast_t25"], "r^")
    ax.set_title(f"Forecast 2026-11: {base['trend']['forecast_t25']:,.2f}")
    fig.savefig(folder / "sales_report.pdf")
    plt.close(fig)


def pdf_report_blank_page(folder: Path, base: dict[str, Any]) -> None:
    """T5 on 2.22.0.0: pypdf blank page plus text, no chart (pypdf cannot draw)."""
    from ..tools.report_tools import build_report
    result = build_report(folder, "sales_report.pdf", "咖啡连锁销售分析", _report_markdown(base, chart=False))
    assert result["success"], result


def pdf_report_wrong_number(folder: Path, base: dict[str, Any]) -> None:
    from ..tools.report_tools import build_report
    _chart_png(folder, base)
    wrong = dict(base, trend=dict(base["trend"], forecast_t25=12878.73))
    build_report(folder, "sales_report.pdf", "咖啡连锁销售分析", _report_markdown(wrong))


# --- Correct deliverables written differently (must not be rejected) ---------------------------

def chinese_month_labels(folder: Path, base: dict[str, Any]) -> None:
    monthly = _csv(folder, "monthly_totals.csv")
    monthly["month"] = [f"{value[:4]}年{int(value[5:7])}月" for value in monthly["month"]]
    _save(monthly, folder, "monthly_totals.csv")


def rounded_totals(folder: Path, base: dict[str, Any]) -> None:
    monthly = _csv(folder, "monthly_totals.csv")
    monthly["net_sales"] = monthly["net_sales"].round(0)
    _save(monthly, folder, "monthly_totals.csv")


def rounded_forecast(folder: Path, base: dict[str, Any]) -> None:
    forecast = _csv(folder, "forecast.csv")
    forecast["forecast"] = forecast["forecast"].round(0)
    _save(forecast, folder, "forecast.csv")


def statsmodels_names(folder: Path, base: dict[str, Any]) -> None:
    table = drivers(base["orders"])
    table["variable"] = [{"store_type[商场]": "C(store_type)[T.商场]", "store_type[写字楼]": "C(store_type)[T.写字楼]",
                          "channel[外带]": "C(channel)[T.外带]", "channel[外卖]": "C(channel)[T.外卖]"}.get(name, name)
                         for name in table["variable"]]
    table["coefficient"] = table["coefficient"].round(4)
    _save(table, folder, "drivers.csv")


def drivers_without_intercept(folder: Path, base: dict[str, Any]) -> None:
    table = _csv(folder, "drivers.csv")
    _save(table[table["variable"] != "Intercept"], folder, "drivers.csv")


def report_thousands(folder: Path, base: dict[str, Any]) -> None:
    (folder / "report.html").write_text(report_html(base["trend"]["forecast_t25"], charts=2, extra="同比增长 12.3%"), encoding="utf-8")


CASES: list[Case] = [
    # Monthly totals (coffee T2)
    Case("monthly_correct", "baseline", MONTHLY, None, True),
    Case("monthly_month_of_year", "coffee T2 (2.21.1.2): 12 rows from month-of-year grouping", MONTHLY, month_of_year, False),
    Case("monthly_t_from_zero", "coffee T2: t numbered 0..23", MONTHLY, t_from_zero, False),
    Case("monthly_rows_dropped", "rows filtered before aggregation", MONTHLY, rows_dropped, False),
    Case("monthly_chinese_labels", "correct, months written 2024年11月", MONTHLY, chinese_month_labels, True),
    Case("monthly_rounded", "correct, totals rounded to whole yuan", MONTHLY, rounded_totals, True),
    # Forecast (coffee T3)
    Case("forecast_correct", "baseline", FORECAST, None, True),
    Case("forecast_wrong_index", "coffee T3 (2.21.1.2): consistent files, wrong time index", FORECAST, wrong_time_index, False),
    Case("forecast_inconsistent", "forecast.csv disagrees with trend.json", FORECAST, forecast_inconsistent, False),
    Case("forecast_implausible", "forecast far outside the monthly range", FORECAST, forecast_implausible, False),
    Case("forecast_r2_percent", "R2 written as a percentage", FORECAST, r2_out_of_range, False),
    Case("forecast_file_missing", "deliverable not written", FORECAST, file_missing, False),
    Case("forecast_rounded", "correct, forecast rounded to whole yuan", FORECAST, rounded_forecast, True),
    # Drivers (coffee T4)
    Case("drivers_correct", "baseline", DRIVERS, None, True),
    Case("drivers_mislabelled", "coffee T4 (2.21.1.2): coefficients under the wrong names", DRIVERS, drivers_mislabelled, False),
    Case("drivers_baseline_row", "baseline category reported as a variable", DRIVERS, baseline_included, False),
    Case("drivers_forbidden_feature", "order_id used as a feature", DRIVERS, forbidden_feature, False),
    Case("drivers_wrong_baseline", "baseline differs from the pinned choice", DRIVERS, baseline_wrong, False),
    Case("drivers_statsmodels_names", "correct, statsmodels names, 4 decimals", DRIVERS, statsmodels_names, True),
    Case("drivers_no_intercept", "correct, intercept row left out", DRIVERS, drivers_without_intercept, True),
    # Report (coffee T5)
    Case("report_correct", "baseline", REPORT, None, True),
    Case("report_invented_number", "report quotes a number not in the results", REPORT, report_number_invented, False),
    Case("report_no_chart", "report has no chart", REPORT, report_without_chart, False),
    Case("report_two_charts", "correct, two charts and an extra percentage", REPORT, report_thousands, True),
    # PDF report (coffee T5)
    Case("pdf_report_tool", "correct, chart PNG + report_build (2.22.0.1)", PDF_REPORT, pdf_report_tool, True),
    Case("pdf_report_vector_chart", "correct, matplotlib chart saved as PDF (vector)", PDF_REPORT, pdf_report_vector_chart, True),
    Case("pdf_report_no_chart", "coffee T5 (2.22.0.0): PDF without the chart", PDF_REPORT, pdf_report_blank_page, False),
    Case("pdf_report_wrong_number", "coffee T3's wrong forecast quoted in the PDF", PDF_REPORT, pdf_report_wrong_number, False),
]


# --- L2: QA verdict rules (deterministic: the verdict is given, the system's rules are tested) ---

@dataclass
class QaCase:
    id: str
    origin: str
    qa: dict[str, Any]
    trace: list[dict[str, Any]]
    review_points: list[str]
    expected: str


def _call(name: str, arguments: dict[str, Any], result: str, success: bool = True) -> dict[str, Any]:
    return {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False), "result": result, "success": success}


_READ = _call("workspace_read", {"path": "forecast.csv"}, "month,t,forecast\n2026-11,25,6750.89\n")

QA_CASES: list[QaCase] = [
    QaCase("qa_pass_grounded", "baseline", {"decision": "pass", "summary": "ok", "findings": [], "evidence": ["forecast.csv 6750.89"],
            "review_results": [{"point": "months grouped by year-month", "result": "pass", "evidence": "line 4 to_period('M')"}]},
           [_READ], ["months grouped by year-month"], "pass"),
    QaCase("qa_pass_unopened", "2.21.1.0: QA passed without opening the deliverable", {"decision": "pass", "summary": "ok", "findings": [], "evidence": []},
           [_call("workspace_list", {"directory": "."}, '{"success": true}')], [], "blocked"),
    QaCase("qa_pass_invented_evidence", "2.21.1.0: evidence not in any tool result",
           {"decision": "pass", "summary": "ok", "findings": [], "evidence": ["forecast.csv 9999.12"]}, [_READ], [], "blocked"),
    QaCase("qa_review_fail_with_evidence", "method defect found in the script",
           {"decision": "pass", "summary": "looks fine", "findings": [], "evidence": ["forecast.csv 6750.89"],
            "review_results": [{"point": "months grouped by year-month", "result": "fail", "evidence": "line 7: groupby(df.order_date.dt.month)"}]},
           [_READ], ["months grouped by year-month"], "fail"),
    QaCase("qa_review_unknown", "QA could not tell: unknown is not a failure",
           {"decision": "pass", "summary": "ok", "findings": [], "evidence": ["forecast.csv 6750.89"],
            "review_results": [{"point": "seed fixed", "result": "unknown", "evidence": ""}]},
           [_READ], ["seed fixed"], "pass"),
    QaCase("qa_review_fail_no_evidence", "a fail without evidence is treated as unknown",
           {"decision": "pass", "summary": "ok", "findings": [], "evidence": ["forecast.csv 6750.89"],
            "review_results": [{"point": "seed fixed", "result": "fail", "evidence": ""}]},
           [_READ], ["seed fixed"], "pass"),
    QaCase("qa_blocked_but_concrete", "QA read everything and named a defect, but said blocked",
           {"decision": "blocked", "summary": "missing region analysis", "findings": ["R3: no region breakdown"], "evidence": []},
           [_READ], [], "fail"),
]
