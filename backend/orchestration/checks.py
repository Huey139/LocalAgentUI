"""Structured acceptance checks: the catalogue and the system's executor (V2.22.0.0).

A Task's contract lists its acceptance checks as data, chosen from this catalogue and
filled with parameters at planning time. The system runs them with pandas/numpy; no
model writes a checking script and no model decides whether they passed.

Result status:
  pass   the deliverable meets the check
  fail   the deliverable does not (missing file/column counts as fail): rework
  error  the checker itself could not run (a bug, a library missing, an expression
         it cannot evaluate): the check is "unverified", never held against the work

Values are referenced as {"file": "x.csv", "column": "c", "where": {"t": 25}} (one
cell; without where the column must hold one value or the last row is used when
"row": "last"), or {"file": "m.json", "key": "a.b"} for JSON.
"""
from __future__ import annotations

import ast
import json
import math
import operator
import re
from pathlib import Path
from typing import Any

TABLE_SUFFIXES = {".csv", ".xlsx", ".xlsm", ".tsv"}

# type -> (required params, optional params, one-line description for the planner)
CATALOGUE: dict[str, tuple[tuple[str, ...], tuple[str, ...], str]] = {
    "file_exists": (("file",), (), "the file exists and is not empty"),
    "columns": (("file", "columns"), ("sheet",), "the table has these columns"),
    "row_count": (("file",), ("equals", "min", "max", "sheet"), "number of data rows"),
    "image_count": (("file",), ("min",), "the PDF/Word/Excel/HTML file holds at least min images or charts (default 1)"),
    "column_range": (("file", "column", "from", "to"), ("sheet",), "the column's values are exactly the integers from..to (e.g. t = 1..24)"),
    "value_between": (("value", "min", "max"), (), "a value ({file, column, where} or {file, key}) lies between min and max"),
    "column_between": (("file", "column", "min", "max"), ("sheet",), "every value of the column lies between min and max"),
    "sum_equals": (("file", "column", "source_file"), ("source_column", "tolerance"),
                   "the column's total equals the source column's total (source_column '*' = source row count)"),
    "formula_equals": (("value", "expr", "vars"), ("tolerance",),
                       "value equals expr evaluated with vars, e.g. expr 'a + b * 25', vars {a: {file, key}, b: {file, key}}"),
    "value_appears_in": (("file", "value"), ("tolerance",), "the value (a reference) appears as a number in the file's text"),
    "values_exclude": (("file", "column", "values"), ("sheet",), "no value of the column contains any of these words (baseline categories, forbidden fields)"),
    "plausible_range": (("value", "reference"), ("low", "high"),
                        "value lies between low x min and high x max of a reference column {file, column} (defaults 0.5 and 1.5)"),
    "recompute_aggregate": (("file", "period_column", "value_column", "source_file", "date_column", "source_column"),
                            ("agg", "tolerance"), "the system recomputes per-month totals (agg sum|count|mean) from the source and compares every row"),
    "recompute_trend": (("value", "source_file", "date_column", "source_column"), ("agg", "predict_t", "tolerance"),
                        "the system fits a linear trend on monthly totals (t = 1..N) of the source and compares the forecast for predict_t (default N+1)"),
    "recompute_ols": (("file", "variable_column", "coef_column", "source_file", "target"),
                      ("numeric", "categorical", "dropna", "tolerance"),
                      "the system refits OLS (categorical {column: baseline}) on the source and compares each coefficient by variable name"),
}

DEFAULT_TOLERANCE = 0.01


class CheckFailed(Exception):
    """The deliverable does not satisfy the check (or the file/column it names is missing)."""


# --- Normalising and describing ---------------------------------------------------------


def normalize_check(raw: Any) -> dict[str, Any] | None:
    """A check object from a model: accepts 'type' or 'check'; strings are not checks."""
    if not isinstance(raw, dict):
        return None
    data = dict(raw)
    kind = str(data.pop("type", None) or data.pop("check", None) or "").strip().lower()
    if not kind:
        return None
    if isinstance(data.get("params"), dict):
        data = {**data.pop("params"), **data}
    return {"type": kind, **{key: value for key, value in data.items() if value is not None}}


def describe(check: dict[str, Any]) -> str:
    """One readable line for people and for the Specialist."""
    kind = check.get("type")
    def ref(value: Any) -> str:
        if not isinstance(value, dict):
            return str(value)
        where = value.get("where")
        cell = f"[{', '.join(f'{k}={v}' for k, v in where.items())}]" if isinstance(where, dict) and where else ""
        return f"{value.get('file')}:{value.get('key') or value.get('column') or ''}{cell}"
    if kind == "file_exists":
        return f"{check.get('file')} exists"
    if kind == "columns":
        return f"{check.get('file')} has columns {', '.join(map(str, check.get('columns') or []))}"
    if kind == "row_count":
        bounds = "= " + str(check["equals"]) if "equals" in check else " ".join(
            part for part in (f">= {check['min']}" if "min" in check else "", f"<= {check['max']}" if "max" in check else "") if part)
        return f"{check.get('file')} data rows {bounds}"
    if kind == "image_count":
        return f"{check.get('file')} has at least {check.get('min', 1)} image(s)/chart(s)"
    if kind == "column_range":
        return f"{check.get('file')}: {check.get('column')} is exactly {check.get('from')}..{check.get('to')}"
    if kind == "value_between":
        return f"{ref(check.get('value'))} between {check.get('min')} and {check.get('max')}"
    if kind == "column_between":
        return f"{check.get('file')}: every {check.get('column')} between {check.get('min')} and {check.get('max')}"
    if kind == "sum_equals":
        source = "row count" if check.get("source_column") in (None, "*") else f"total of {check.get('source_column')}"
        return f"total of {check.get('file')}:{check.get('column')} = {source} of {check.get('source_file')}"
    if kind == "formula_equals":
        return f"{ref(check.get('value'))} = {check.get('expr')} (" + ", ".join(f"{k}={ref(v)}" for k, v in (check.get("vars") or {}).items()) + ")"
    if kind == "value_appears_in":
        return f"{check.get('file')} shows the value of {ref(check.get('value'))}"
    if kind == "values_exclude":
        return f"{check.get('file')}:{check.get('column')} contains none of {', '.join(map(str, check.get('values') or []))}"
    if kind == "plausible_range":
        reference = check.get("reference") or {}
        return (f"{ref(check.get('value'))} between {check.get('low', 0.5)}x min and {check.get('high', 1.5)}x max of "
                f"{reference.get('file')}:{reference.get('column')}")
    if kind == "recompute_aggregate":
        return (f"{check.get('file')}: {check.get('value_column')} per {check.get('period_column')} recomputed from "
                f"{check.get('source_file')} ({check.get('agg', 'sum')} of {check.get('source_column')} by month of {check.get('date_column')})")
    if kind == "recompute_trend":
        return (f"{ref(check.get('value'))} recomputed as the linear-trend forecast of monthly {check.get('agg', 'sum')} of "
                f"{check.get('source_file')}:{check.get('source_column')}")
    if kind == "recompute_ols":
        return (f"{check.get('file')} coefficients recomputed by OLS of {check.get('target')} on "
                + ", ".join([*map(str, check.get("numeric") or []), *[f"{c} (baseline {b})" for c, b in (check.get("categorical") or {}).items()]]))
    return json.dumps(check, ensure_ascii=False)


def check_files(check: dict[str, Any]) -> list[str]:
    """Every file a check reads."""
    names: list[str] = []
    for key in ("file", "source_file"):
        if check.get(key):
            names.append(str(check[key]))
    for key in ("value", "reference"):
        if isinstance(check.get(key), dict) and check[key].get("file"):
            names.append(str(check[key]["file"]))
    for value in (check.get("vars") or {}).values():
        if isinstance(value, dict) and value.get("file"):
            names.append(str(value["file"]))
    return names


def validate_check(check: dict[str, Any], *, outputs: set[str], readable: set[str],
                   columns_of: dict[str, list[str]] | None = None) -> list[str]:
    """Problems that would stop the check from running. outputs = this Task's files;
    readable = files that exist before it runs (uploads, upstream outputs)."""
    kind = check.get("type")
    if kind not in CATALOGUE:
        return [f"unknown check type '{kind}'; use one of: {', '.join(CATALOGUE)}"]
    required, optional, _ = CATALOGUE[kind]
    problems = [f"{kind} needs '{name}'" for name in required if check.get(name) in (None, "", [], {})]
    unknown = [key for key in check if key not in {"type", *required, *optional}]
    if unknown:
        problems.append(f"{kind} does not take {', '.join(unknown)} (takes {', '.join([*required, *optional])})")
    known = {name.lower() for name in outputs | readable}
    for name in check_files(check):
        if name.lower() not in known:
            problems.append(f"{kind} reads {name}, which is neither this Task's output nor an uploaded/upstream file")
    if kind == "formula_equals":
        try:
            _parse_expr(str(check.get("expr") or ""), set((check.get("vars") or {}).keys()))
        except ValueError as exc:
            problems.append(f"formula_equals: {exc}")
    columns_of = {name.lower(): cols for name, cols in (columns_of or {}).items()}
    for file_key, column_keys in (("source_file", ("source_column", "date_column", "target")),):
        name = str(check.get(file_key) or "").lower()
        if name in columns_of:
            for column_key in column_keys:
                column = check.get(column_key)
                if column and column != "*" and column not in columns_of[name]:
                    problems.append(f"{kind}: {check.get(file_key)} has no column '{column}' (columns: {', '.join(columns_of[name][:20])})")
            if kind == "recompute_ols":
                for column in [*(check.get("numeric") or []), *(check.get("categorical") or {}).keys(), *(check.get("dropna") or [])]:
                    if column not in columns_of[name]:
                        problems.append(f"recompute_ols: {check.get(file_key)} has no column '{column}'")
    return problems


# --- Reading deliverables -------------------------------------------------------------------


def _pandas():
    try:
        import pandas as pd
    except ImportError as exc:  # an environment problem, not the deliverable's
        raise RuntimeError("pandas is not installed") from exc
    return pd


def _path(folder: Path, name: str) -> Path:
    path = (folder / str(name)).resolve()
    if folder.resolve() not in path.parents and path != folder.resolve():
        raise CheckFailed(f"{name} is outside the project folder")
    if not path.is_file():
        raise CheckFailed(f"{name} does not exist")
    if path.stat().st_size == 0:
        raise CheckFailed(f"{name} is empty")
    return path


def read_table(folder: Path, name: str, sheet: Any = None):
    pd = _pandas()
    path = _path(folder, name)
    suffix = path.suffix.lower()
    try:
        if suffix == ".csv":
            return pd.read_csv(path, encoding="utf-8-sig")
        if suffix == ".tsv":
            return pd.read_csv(path, sep="\t", encoding="utf-8-sig")
        if suffix in {".xlsx", ".xlsm"}:
            return pd.read_excel(path, sheet_name=sheet if sheet not in (None, "") else 0)
    except Exception as exc:
        raise CheckFailed(f"{name} cannot be read as a table ({type(exc).__name__}: {str(exc)[:120]})") from exc
    raise CheckFailed(f"{name} is not a table file")


def _column(frame, name: str, file: str):
    if name in frame.columns:
        return frame[name]
    lowered = {str(column).strip().lower(): column for column in frame.columns}
    if str(name).strip().lower() in lowered:
        return frame[lowered[str(name).strip().lower()]]
    raise CheckFailed(f"{file} has no column '{name}' (columns: {', '.join(map(str, list(frame.columns)[:20]))})")


def _number(value: Any, what: str) -> float:
    try:
        if isinstance(value, str):
            value = value.replace(",", "").strip().rstrip("%")
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise CheckFailed(f"{what} is not a number: {value!r}") from exc
    if math.isnan(number):
        raise CheckFailed(f"{what} is empty (NaN)")
    return number


def _json_key(data: Any, key: str, file: str) -> Any:
    current = data
    for part in [part for part in re.split(r"[.\[\]]", str(key)) if part]:
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.lstrip("-").isdigit() and -len(current) <= int(part) < len(current):
            current = current[int(part)]
        else:
            raise CheckFailed(f"{file} has no key '{key}'")
    return current


def resolve_value(folder: Path, ref: Any) -> float:
    """A number from a reference (or a literal number)."""
    if not isinstance(ref, dict):
        return _number(ref, "value")
    name = str(ref.get("file") or "")
    if ref.get("key") is not None:
        path = _path(folder, name)
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise CheckFailed(f"{name} is not valid JSON") from exc
        return _number(_json_key(data, str(ref["key"]), name), f"{name}:{ref['key']}")
    frame = read_table(folder, name, ref.get("sheet"))
    column = _column(frame, str(ref.get("column") or ""), name)
    where = ref.get("where") or {}
    if isinstance(where, dict) and where:
        mask = None
        for key, wanted in where.items():
            values = _column(frame, str(key), name)
            hit = values.astype(str).str.strip() == str(wanted).strip()
            try:
                hit = hit | (values.astype(float) == float(wanted))
            except (TypeError, ValueError):
                pass
            mask = hit if mask is None else (mask & hit)
        rows = column[mask]
        if len(rows) != 1:
            raise CheckFailed(f"{name}: {len(rows)} rows match {where} (need exactly 1)")
        return _number(rows.iloc[0], f"{name}:{ref.get('column')}{where}")
    if ref.get("row") == "last" or len(column) == 1:
        return _number(column.iloc[-1], f"{name}:{ref.get('column')}")
    raise CheckFailed(f"{name}:{ref.get('column')} has {len(column)} rows; say which one with where")


def _close(a: float, b: float, tolerance: float) -> bool:
    return abs(a - b) <= max(tolerance * max(abs(a), abs(b)), 1e-9 + 0.005 * (abs(b) < 1))


def _tolerance(check: dict[str, Any]) -> float:
    try:
        value = float(str(check.get("tolerance", DEFAULT_TOLERANCE)).rstrip("%"))
        if str(check.get("tolerance", "")).strip().endswith("%") or value >= 1:
            value /= 100
        return value if 0 <= value <= 0.5 else DEFAULT_TOLERANCE
    except ValueError:
        return DEFAULT_TOLERANCE


_ALLOWED = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
            ast.Pow: operator.pow, ast.USub: operator.neg, ast.UAdd: operator.pos}


def _parse_expr(expr: str, names: set[str]) -> ast.AST:
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"cannot parse expr '{expr}'") from exc
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id not in names:
            raise ValueError(f"expr uses '{node.id}', which is not in vars")
        if not isinstance(node, (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Name, ast.Load, *(_ALLOWED.keys()))):
            raise ValueError(f"expr may only use numbers, vars and + - * / ** ( ): {expr}")
    return tree


def _eval(node: ast.AST, values: dict[str, float]) -> float:
    if isinstance(node, ast.Expression):
        return _eval(node.body, values)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.Name):
        return values[node.id]
    if isinstance(node, ast.BinOp):
        return _ALLOWED[type(node.op)](_eval(node.left, values), _eval(node.right, values))
    if isinstance(node, ast.UnaryOp):
        return _ALLOWED[type(node.op)](_eval(node.operand, values))
    raise ValueError("unsupported expression")


def _monthly(folder: Path, source_file: str, date_column: str, source_column: str, agg: str):
    pd = _pandas()
    frame = read_table(folder, source_file)
    dates = pd.to_datetime(_column(frame, date_column, source_file), errors="coerce")
    if dates.isna().all():
        raise CheckFailed(f"{source_file}:{date_column} holds no dates")
    values = frame.index.to_series() if source_column == "*" or agg == "count" else _column(frame, source_column, source_file)
    grouped = pd.Series(values.values if hasattr(values, "values") else values).groupby(dates.dt.to_period("M").values)
    if agg == "count":
        return grouped.count().sort_index()
    if agg == "mean":
        return grouped.mean().sort_index()
    return grouped.sum().sort_index()


def _period_key(value: Any) -> str | None:
    text = str(value).strip()
    match = re.match(r"^(\d{4})[-/.年]?\s*(\d{1,2})", text)
    if match and 1 <= int(match.group(2)) <= 12:
        return f"{match.group(1)}-{int(match.group(2)):02d}"
    return None


# --- Running one check ----------------------------------------------------------------------


def _run_one(check: dict[str, Any], folder: Path) -> tuple[str, Any, Any, str]:
    """(status, expected, actual, message); raises CheckFailed for a failed deliverable."""
    kind = check["type"]
    tolerance = _tolerance(check)
    if kind == "file_exists":
        _path(folder, check["file"])
        return "pass", "exists", "exists", ""
    if kind == "columns":
        frame = read_table(folder, check["file"], check.get("sheet"))
        present = {str(column).strip().lower() for column in frame.columns}
        missing = [column for column in check["columns"] if str(column).strip().lower() not in present]
        actual = list(map(str, frame.columns))
        return ("fail" if missing else "pass"), check["columns"], actual, (f"missing {', '.join(map(str, missing))}" if missing else "")
    if kind == "row_count":
        rows = len(read_table(folder, check["file"], check.get("sheet")))
        ok = (("equals" not in check or rows == int(check["equals"])) and ("min" not in check or rows >= int(check["min"]))
              and ("max" not in check or rows <= int(check["max"])))
        return ("pass" if ok else "fail"), describe(check).split("rows ", 1)[-1], rows, ""
    if kind == "image_count":
        from .deliverable_checks import count_images
        path = _path(folder, check["file"])
        images = count_images(path)
        if images is None:
            raise RuntimeError(f"cannot count images in {path.suffix} files")
        wanted = int(check.get("min", 1))
        hint = "" if images >= wanted else (
            "no chart found in the file. Save each chart as PNG with python_run (fig.savefig('artifacts/chart.png', dpi=150)) "
            "and build the report with report_build, putting ![caption](chart.png) in the Markdown.")
        return ("pass" if images >= wanted else "fail"), f">= {wanted}", images, hint
    if kind == "column_range":
        frame = read_table(folder, check["file"], check.get("sheet"))
        values = [_number(value, f"{check['file']}:{check['column']}") for value in _column(frame, check["column"], check["file"])]
        wanted = [float(value) for value in range(int(check["from"]), int(check["to"]) + 1)]
        got = sorted(values)
        actual = f"{got[0]:g}..{got[-1]:g} ({len(got)} rows)" if got else "empty"
        return ("pass" if got == wanted else "fail"), f"{check['from']}..{check['to']} ({len(wanted)} rows)", actual, ""
    if kind == "value_between":
        value = resolve_value(folder, check["value"])
        ok = float(check["min"]) <= value <= float(check["max"])
        return ("pass" if ok else "fail"), f"{check['min']}..{check['max']}", value, ""
    if kind == "column_between":
        frame = read_table(folder, check["file"], check.get("sheet"))
        values = [_number(value, check["column"]) for value in _column(frame, check["column"], check["file"])]
        outside = [value for value in values if not float(check["min"]) <= value <= float(check["max"])]
        return ("fail" if outside else "pass"), f"{check['min']}..{check['max']}", f"{len(outside)} outside (e.g. {outside[:3]})" if outside else "all inside", ""
    if kind == "sum_equals":
        frame = read_table(folder, check["file"])
        total = float(sum(_number(value, check["column"]) for value in _column(frame, check["column"], check["file"])))
        source = read_table(folder, check["source_file"])
        column = check.get("source_column") or "*"
        expected = float(len(source)) if column == "*" else float(
            sum(_number(value, column) for value in _column(source, column, check["source_file"]).dropna()))
        return ("pass" if _close(total, expected, max(tolerance, 1e-6)) else "fail"), round(expected, 6), round(total, 6), ""
    if kind == "formula_equals":
        names = set((check.get("vars") or {}).keys())
        try:
            tree = _parse_expr(str(check["expr"]), names)
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc
        values = {name: resolve_value(folder, ref) for name, ref in check["vars"].items()}
        expected = _eval(tree, values)
        actual = resolve_value(folder, check["value"])
        return ("pass" if _close(actual, expected, tolerance) else "fail"), round(expected, 6), round(actual, 6), ""
    if kind == "value_appears_in":
        from .deliverable_checks import deliverable_text
        from .qa_verification import Corpus
        value = resolve_value(folder, check["value"])
        text = deliverable_text(_path(folder, check["file"]))
        if not text.strip():
            raise CheckFailed(f"no text could be read from {check['file']}")
        numbers = Corpus([text]).numbers
        hit = any(_close(number, value, tolerance) for number in numbers)
        return ("pass" if hit else "fail"), round(value, 6), "found" if hit else "not found", ""
    if kind == "values_exclude":
        frame = read_table(folder, check["file"], check.get("sheet"))
        cells = [str(value) for value in _column(frame, check["column"], check["file"])]
        bad = sorted({cell for cell in cells for word in check["values"] if str(word).strip() and str(word).lower() in cell.lower()})
        return ("fail" if bad else "pass"), f"none of {check['values']}", (f"found {bad[:6]}" if bad else "none"), ""
    if kind == "plausible_range":
        value = resolve_value(folder, check["value"])
        reference = check["reference"]
        frame = read_table(folder, reference["file"], reference.get("sheet"))
        series = [_number(item, reference.get("column")) for item in _column(frame, str(reference.get("column")), reference["file"])]
        low, high = float(check.get("low", 0.5)) * min(series), float(check.get("high", 1.5)) * max(series)
        return ("pass" if low <= value <= high else "fail"), f"{low:,.2f}..{high:,.2f}", round(value, 4), ""
    if kind == "recompute_aggregate":
        expected = _monthly(folder, check["source_file"], check["date_column"], check["source_column"], check.get("agg", "sum"))
        expected = {str(period): float(value) for period, value in expected.items()}
        frame = read_table(folder, check["file"])
        delivered: dict[str, float] = {}
        for key, value in zip(_column(frame, check["period_column"], check["file"]), _column(frame, check["value_column"], check["file"])):
            period = _period_key(key)
            if period is None:
                raise CheckFailed(f"{check['file']}:{check['period_column']} value {key!r} is not a year-month")
            delivered[period] = delivered.get(period, 0.0) + _number(value, check["value_column"])
        missing = sorted(set(expected) - set(delivered))
        extra = sorted(set(delivered) - set(expected))
        wrong = [f"{period}: {delivered[period]:,.2f} vs {expected[period]:,.2f}" for period in sorted(set(expected) & set(delivered))
                 if not _close(delivered[period], expected[period], max(tolerance, 1e-6))]
        problems = ([f"missing months {missing[:4]}"] if missing else []) + ([f"extra months {extra[:4]}"] if extra else []) + wrong[:4]
        return ("fail" if problems else "pass"), f"{len(expected)} months", f"{len(delivered)} months", "; ".join(problems)
    if kind == "recompute_trend":
        import numpy as np
        monthly = _monthly(folder, check["source_file"], check["date_column"], check["source_column"], check.get("agg", "sum"))
        y = monthly.values.astype(float)
        t = np.arange(1, len(y) + 1, dtype=float)
        slope, intercept = np.polyfit(t, y, 1)
        predict_t = float(check.get("predict_t") or len(y) + 1)
        expected = slope * predict_t + intercept
        actual = resolve_value(folder, check["value"])
        message = f"slope {slope:,.4f}, intercept {intercept:,.4f}, t = 1..{len(y)}, predict t = {predict_t:g}"
        return ("pass" if _close(actual, expected, tolerance) else "fail"), round(expected, 4), round(actual, 4), message
    if kind == "recompute_ols":
        return _recompute_ols(check, folder, tolerance)
    raise RuntimeError(f"unknown check type {kind}")


def _recompute_ols(check: dict[str, Any], folder: Path, tolerance: float) -> tuple[str, Any, Any, str]:
    import numpy as np
    pd = _pandas()
    source = read_table(folder, check["source_file"])
    numeric = [str(item) for item in check.get("numeric") or []]
    categorical = {str(key): str(value) for key, value in (check.get("categorical") or {}).items()}
    used = [check["target"], *numeric, *categorical]
    for column in used:
        _column(source, column, check["source_file"])
    data = source.dropna(subset=[*(check.get("dropna") or []), *used]).copy()
    design = pd.DataFrame({"Intercept": np.ones(len(data))}, index=data.index)
    names: dict[str, tuple[str, ...]] = {"Intercept": ("intercept", "const", "截距")}
    for column in numeric:
        design[column] = data[column].astype(float)
        names[column] = (column.lower(),)
    for column, baseline in categorical.items():
        levels = sorted({str(value) for value in data[column]} - {baseline})
        if baseline not in {str(value) for value in data[column]}:
            raise CheckFailed(f"{check['source_file']}:{column} has no level '{baseline}'")
        for level in levels:
            design[f"{column}[{level}]"] = (data[column].astype(str) == level).astype(float)
            names[f"{column}[{level}]"] = (level.lower(),)
    coefficients, *_ = np.linalg.lstsq(design.values, data[check["target"]].astype(float).values, rcond=None)
    expected = dict(zip(design.columns, coefficients))
    table = read_table(folder, check["file"])
    rows = {str(name).strip(): _number(value, f"coefficient of {name}")
            for name, value in zip(_column(table, check["variable_column"], check["file"]), _column(table, check["coef_column"], check["file"]))}
    problems: list[str] = []
    matched: set[str] = set()
    for term, coefficient in expected.items():
        hits = [name for name in rows if any(token in name.lower() for token in names[term])]
        if term == "Intercept" and not hits:
            continue  # a table without the intercept row is acceptable
        if len(hits) != 1:
            # Several rows mention the token: prefer the one that also names the column.
            column = term.split("[", 1)[0].lower()
            narrowed = [name for name in hits if column in name.lower()]
            hits = narrowed if len(narrowed) == 1 else hits
        if len(hits) != 1:
            problems.append(f"{term}: {'no row' if not hits else 'several rows ' + str(hits[:3])}")
            continue
        matched.add(hits[0])
        if not _close(rows[hits[0]], float(coefficient), max(tolerance, 1e-6)):
            problems.append(f"{hits[0]} = {rows[hits[0]]:,.4f}, recomputed {float(coefficient):,.4f}")
    baselines = [name for name in rows if name not in matched and any(base.lower() in name.lower() for base in categorical.values())]
    if baselines:
        problems.append(f"baseline category rows present: {baselines[:3]}")
    summary = ", ".join(f"{term}={value:,.4f}" for term, value in expected.items())
    return ("fail" if problems else "pass"), summary, f"{len(rows)} rows", "; ".join(problems[:6])


def run_checks(checks: list[dict[str, Any]], folder: Path) -> list[dict[str, Any]]:
    results = []
    for index, raw in enumerate(checks or [], 1):
        check = normalize_check(raw) if not (isinstance(raw, dict) and raw.get("type") in CATALOGUE) else raw
        base = {"id": index, "type": (check or {}).get("type"), "label": describe(check) if check else str(raw)}
        if not check or check["type"] not in CATALOGUE:
            results.append({**base, "status": "error", "expected": None, "actual": None, "message": "not a catalogue check"})
            continue
        try:
            status, expected, actual, message = _run_one(check, folder)
        except CheckFailed as exc:
            status, expected, actual, message = "fail", None, None, str(exc)
        except Exception as exc:  # the checker's own problem: unverified, not the deliverable's fault
            status, expected, actual, message = "error", None, None, f"{type(exc).__name__}: {str(exc)[:200]}"
        results.append({**base, "status": status, "expected": _plain(expected), "actual": _plain(actual), "message": message})
    return results


def _plain(value: Any) -> Any:
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, (int, str, bool)) or value is None:
        return value
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value][:30]
    try:
        return float(value)
    except (TypeError, ValueError):
        return str(value)[:300]


def failure_lines(results: list[dict[str, Any]], zh: bool = True) -> list[str]:
    """Readable lines for the failed checks: what was expected and what the file has."""
    lines = []
    for item in results:
        if item["status"] != "fail":
            continue
        detail = " ".join(part for part in (
            (f"期望 {item['expected']}" if zh else f"expected {item['expected']}") if item.get("expected") is not None else "",
            (f"实际 {item['actual']}" if zh else f"actual {item['actual']}") if item.get("actual") is not None else "",
            item.get("message") or "") if part)
        lines.append(f"[{item['id']}] {item['label']}" + (f"：{detail}" if detail else ""))
    return lines


# --- Checks the system adds from the outputs -------------------------------------------------

_CHART_RE = re.compile(r"图表|图片|插图|折线图|柱状图|条形图|饼图|散点图|趋势图|可视化|\bcharts?\b|\bfigures?\b|\bplots?\b|\bgraphs?\b|visuali[sz]", re.IGNORECASE)
_T_RANGE_RE = re.compile(r"(?<![A-Za-z_])t\b[^.;\n]{0,30}?(?<![\d.])1\s*(?:to|-|–|~|\.\.\.?|到|至)\s*(\d{1,5})\b", re.IGNORECASE)
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,40}$")


_COLUMNS_LABEL_RE = re.compile(r"(?:\bcolumns?|列(?:名)?)\s*[:：]", re.IGNORECASE)


def declared_columns(output: dict[str, Any]) -> list[str]:
    """Column names a table output must have. V2.22.5.1: the interface's explicit list when there is
    one; otherwise only the names after a "columns:" label. Before, the first word of every comma
    part of the whole sentence counted, so "A CSV file with … columns: month, …" required a column
    "A", and the Specialist added one to pass."""
    explicit = [str(name).strip() for name in output.get("columns") or [] if str(name).strip()]
    if explicit:
        return explicit
    want = str(output.get("must_contain") or "")
    label = _COLUMNS_LABEL_RE.search(want)
    if not label:
        return []
    tail = re.split(r"[.。\n]\s", want[label.end():] + " ", maxsplit=1)[0]
    tail = re.sub(r"\([^)]*\)|（[^）]*）", "", tail)
    items = [item.strip().strip("`'\"") for item in re.split(r"[,，、;；]|\band\b|和", tail)]
    names = [item.split()[0].strip("`'\"") for item in items if item.split()]
    return [name for name in names if _IDENT_RE.match(name)]


def derived_checks(spec: dict[str, Any]) -> list[dict[str, Any]]:
    """Checks every contract gets without the planner writing them: each output exists;
    a table output whose must_contain lists column names has them; one that says t runs
    1..N has exactly that; a document that should hold a chart holds an image."""
    checks: list[dict[str, Any]] = []
    for output in spec.get("outputs") or []:
        name = str(output.get("file") or "").strip()
        if not name:
            continue
        want = str(output.get("must_contain") or "")
        suffix = Path(name).suffix.lower()
        checks.append({"type": "file_exists", "file": name, "derived": True})
        if suffix in TABLE_SUFFIXES:
            names = declared_columns(output)
            if len(names) >= 2:
                checks.append({"type": "columns", "file": name, "columns": names, "derived": True})
            match = _T_RANGE_RE.search(want)
            if match:
                checks.append({"type": "column_range", "file": name, "column": "t", "from": 1, "to": int(match.group(1)), "derived": True})
        elif suffix in {".pdf", ".docx", ".pptx", ".html", ".htm", ".xlsx"} and _CHART_RE.search(want):
            checks.append({"type": "image_count", "file": name, "min": 1, "derived": True})
    return checks


def contract_checks(spec: dict[str, Any]) -> list[dict[str, Any]]:
    """The checks the system runs for a Task: derived ones first, then the planned ones,
    without duplicates (a planned check replaces a derived one of the same type and file)."""
    planned = [check for check in (normalize_check(item) for item in [*(spec.get("checks") or []),
                                                                       *(spec.get("acceptance_checks") or [])]) if check]
    covered = {(check["type"], str(check.get("file") or "").lower()) for check in planned}
    derived = [check for check in derived_checks(spec) if (check["type"], str(check.get("file") or "").lower()) not in covered]
    return derived + planned


def catalogue_text() -> str:
    """The catalogue as the planner reads it."""
    lines = []
    for kind, (required, optional, text) in CATALOGUE.items():
        params = ", ".join([*required, *[f"{name}?" for name in optional]])
        lines.append(f"- {kind}({params}): {text}")
    return "\n".join(lines)
