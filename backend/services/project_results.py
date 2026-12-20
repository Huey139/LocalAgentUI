"""Answering questions about a Project's results from its files (V2.22.6.0).

A question such as "what are the R² and MSE of the two models?" was answered by searching chat
history sixteen times for 34 minutes: the Main Agent had no tool that reads the Project's
deliverables. A person would open the result files and look. These helpers do that:

- index(project_id): every Task with its status and its output files (exists, size).
- find(project_id, terms): lines in the Project's text files (csv, json, md, txt, html, py, log)
  that contain any of the terms, case-insensitive; a CSV whose header matches also returns its
  first rows.
- read(project_id, file): one file, bounded (CSV/XLSX as header and first rows).

The answer policy goes with them: report what the files contain; if a value is not there, say it
was not computed and offer to compute it. Nothing here starts or changes a Task.
"""
from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path
from typing import Any

TEXT_SUFFIXES = {".csv", ".tsv", ".json", ".md", ".txt", ".html", ".htm", ".py", ".log", ".yaml", ".yml"}
MAX_FILE_BYTES = 2_000_000
MAX_MATCHES = 40


def _folder(project_id: str) -> Path:
    from ..orchestration.project_orchestrator import _project_artifact_dir
    return _project_artifact_dir(project_id)


def _files(folder: Path, *, include_planning: bool = False) -> list[Path]:
    """The Project's files. Planning notes (.planning/) are not results: their requirement codes
    (R1, R2 …) matched a search for the R² metric (V2.22.7.0)."""
    if not folder.is_dir():
        return []
    found = []
    for path in sorted(folder.rglob("*")):
        relative = path.relative_to(folder)
        hidden = any(part.startswith((".", "__")) and not (include_planning and part == ".planning") for part in relative.parts)
        if path.is_file() and not hidden:
            found.append(path)
    return found[:500]


# Names a metric goes by in reports, tables and code. A term the user asks for matches any of its
# aliases. Not a rule about which metrics a Task must compute: only how to recognise them.
METRIC_ALIASES: dict[str, tuple[str, ...]] = {
    "r2": ("r2", "r²", "r^2", "r-squared", "r squared", "rsquared", "r_squared", "r2_score", "coefficient of determination", "决定系数", "拟合优度"),
    "adjusted r2": ("adj r2", "adjusted r2", "adjusted r²", "rsquared_adj", "adj_r2", "调整后r2", "调整r²"),
    "mse": ("mse", "mean squared error", "mean_squared_error", "均方误差"),
    "rmse": ("rmse", "root mean squared error", "root_mean_squared_error", "均方根误差"),
    "mae": ("mae", "mean absolute error", "mean_absolute_error", "平均绝对误差"),
    "mape": ("mape", "mean absolute percentage error", "mean_absolute_percentage_error", "平均绝对百分比误差"),
    "accuracy": ("accuracy", "accuracy_score", "准确率"),
    "f1": ("f1", "f1_score", "f1-score", "f1 score"),
    "auc": ("auc", "roc_auc", "roc auc", "roc_auc_score"),
    "precision": ("precision", "precision_score", "精确率", "查准率"),
    "recall": ("recall", "recall_score", "召回率", "查全率"),
    "p-value": ("p-value", "p value", "pvalue", "p_value", "pvalues", "p值", "显著性"),
    "aic": ("aic",), "bic": ("bic",),
}


def _aliases(term: str) -> tuple[str, ...]:
    key = re.sub(r"\s+", " ", term.strip().lower()).replace("²", "2").replace("^2", "2")
    for name, aliases in METRIC_ALIASES.items():
        if key == name or key in aliases:
            return aliases
    return (term.strip(),)


def _word_pattern(aliases: tuple[str, ...]) -> re.Pattern[str]:
    """Whole words only: "r2" must not match "R2." in a list of requirement codes or "fr2x"."""
    parts = []
    for alias in sorted(set(aliases), key=len, reverse=True):
        escaped = re.escape(alias).replace("\\ ", "[ _-]?")
        parts.append(rf"(?<![A-Za-z0-9_]){escaped}(?![A-Za-z0-9_])" if re.match(r"[A-Za-z0-9]", alias) else escaped)
    return re.compile("|".join(parts), re.IGNORECASE)


def index(project_id: str) -> dict[str, Any]:
    from ..database import connect
    from . import task_spec
    folder = _folder(project_id)
    with connect() as conn:
        rows = conn.execute("SELECT name,status,qa_status,spec_json,deliverables_json FROM sys_tasks "
                            "WHERE project_id=? AND status!='cancelled' ORDER BY created_at,rowid", (project_id,)).fetchall()
    tasks, claimed = [], set()
    for row in rows:
        spec = task_spec.load_spec(row["spec_json"])
        names = [str(item.get("file")) for item in spec.get("outputs") or [] if item.get("file")]
        try:
            names += [str(name) for name in json.loads(row["deliverables_json"] or "[]") if str(name) not in names]
        except (TypeError, ValueError):
            pass
        outputs = []
        for name in names:
            path = folder / name
            outputs.append({"file": name, "exists": path.is_file(), "bytes": path.stat().st_size if path.is_file() else 0})
            claimed.add(name)
        tasks.append({"task": row["name"], "status": row["status"], "qa": row["qa_status"], "outputs": outputs})
    other = [str(path.relative_to(folder)) for path in _files(folder) if str(path.relative_to(folder)) not in claimed]
    return {"tasks": tasks, "other_files": other[:60]}


def prompt_block(project_id: str) -> str:
    """A compact list of the Project's result files and the answer policy, for the Main Agent."""
    try:
        data = index(project_id)
    except Exception:
        return ""
    lines = []
    for task in data["tasks"]:
        files = ", ".join(f"{item['file']}{'' if item['exists'] else ' (not written yet)'}" for item in task["outputs"]) or "-"
        lines.append(f"- {task['task']} [{task['status']}, QA {task['qa']}]: {files}")
    if data["other_files"]:
        lines.append("- other files: " + ", ".join(data["other_files"][:20]))
    return ("\nPROJECT RESULT FILES (questions about this Project's results are answered from these files):\n" + "\n".join(lines[:30])
            + "\nFor a question about results (numbers, metrics, tables, conclusions): call find_project_results with one term per "
              "thing asked (e.g. [\"r2\", \"mse\"]) and read_project_deliverable for a file. Answer each thing the user asked: the "
              "value and its file, or \"not computed\". Never give a different number in place of one that was asked for, and use "
              "only numbers that appear in the files. If something was not computed, ask whether to compute it. Do not start, rerun "
              "or change Tasks to answer a question, and do not search chat history for project results.")


def _decode(path: Path) -> str:
    raw = path.read_bytes()[:MAX_FILE_BYTES]
    for encoding in ("utf-8-sig", "gb18030", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


_REQ_CODE_RE = re.compile(r"(?<![A-Za-z0-9_])R\d{1,2}(?![A-Za-z0-9_])")


def _matches(term: str, pattern: re.Pattern[str], line: str) -> bool:
    """A term in a line, except requirement codes: "R2" in "R1, R2, R3" or "(R2)" is not R²."""
    hits = list(pattern.finditer(line))
    if not hits:
        return False
    if _aliases(term) is METRIC_ALIASES["r2"]:
        codes = _REQ_CODE_RE.findall(line)
        bare = all(hit.group(0) == "R2" for hit in hits)
        if bare and (len(set(codes)) > 1 or re.search(r"\(R2\)", line)):
            return False
    return True


def find(project_id: str, terms: list[str]) -> dict[str, Any]:
    """Each term the user asked about, with where it appears in the Project's result files, and
    which terms appear nowhere (not computed). V2.22.7.0: a per-term verdict, so a small model is
    told plainly what is missing instead of being handed lines that merely look related."""
    folder = _folder(project_id)
    wanted = [str(term).strip() for term in terms if str(term).strip()][:12]
    if not wanted:
        return {"terms": [], "found": {}, "not_found": [], "files": index(project_id)}
    patterns = {term: _word_pattern(_aliases(term)) for term in wanted}
    found: dict[str, list[dict[str, Any]]] = {term: [] for term in wanted}
    tables: list[dict[str, Any]] = []
    searched = 0
    for path in _files(folder):
        if path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        searched += 1
        name = str(path.relative_to(folder))
        try:
            lines = _decode(path).splitlines()
        except OSError:
            continue
        if path.suffix.lower() in {".csv", ".tsv"} and lines:
            header_hits = [term for term, pattern in patterns.items() if _matches(term, pattern, lines[0])]
            body_hits = [term for term, pattern in patterns.items()
                         if term not in header_hits and any(_matches(term, pattern, line) for line in lines[1:200])]
            if header_hits or body_hits:
                tables.append({"file": name, "header": lines[0][:400], "rows": [line[:400] for line in lines[1:11]],
                               "row_count": max(0, len(lines) - 1)})
                for term in (*header_hits, *body_hits):
                    found[term].append({"file": name, "line": 1, "text": lines[0][:300]})
            continue
        for number, line in enumerate(lines, 1):
            for term, pattern in patterns.items():
                if len(found[term]) < 8 and _matches(term, pattern, line):
                    found[term].append({"file": name, "line": number, "text": line.strip()[:300]})
    missing = [term for term in wanted if not found[term]]
    present = {term: hits for term, hits in found.items() if hits}
    in_code_only = [term for term, hits in present.items() if all(hit["file"].endswith(".py") for hit in hits)]
    if missing and not present:
        note = (f"NOT COMPUTED: {', '.join(missing)} appear in none of the Project's result files. Start the reply by saying "
                "they were not computed, and ask whether to compute them. Do not give other numbers in their place.")
    elif missing:
        note = (f"Found: {', '.join(present)}. NOT COMPUTED: {', '.join(missing)}. Report what was found with its file, say "
                "plainly which were not computed, and ask whether to compute them.")
    else:
        note = "All terms were found. Answer from these lines and name each file."
    if in_code_only:
        note += (f" {', '.join(in_code_only)} appear only in scripts, not in any result file: the code mentions them, but "
                 "no saved result holds the value.")
    return {"terms": wanted, "files_searched": searched, "found": present, "not_found": missing,
            "tables": tables[:10], "note": note}


def read(project_id: str, file: str) -> dict[str, Any]:
    folder = _folder(project_id).resolve()
    path = (folder / str(file or "")).resolve()
    if folder not in path.parents and path != folder:
        raise ValueError("Only files in this Project's folder can be read.")
    if not path.is_file():
        names = [str(item.relative_to(folder)) for item in _files(folder)]
        close = [name for name in names if Path(name).name.lower() == Path(str(file)).name.lower()]
        if close:
            path = folder / close[0]
        else:
            raise FileNotFoundError(f"{file} is not in this Project's folder. Files: {', '.join(names[:40])}")
    suffix = path.suffix.lower()
    name = str(path.relative_to(folder))
    if suffix in {".csv", ".tsv"}:
        rows = list(csv.reader(io.StringIO(_decode(path)), delimiter="\t" if suffix == ".tsv" else ","))
        return {"file": name, "columns": rows[0] if rows else [], "rows": rows[1:41], "row_count": max(0, len(rows) - 1)}
    if suffix in {".xlsx", ".xlsm"}:
        import openpyxl
        book = openpyxl.load_workbook(path, read_only=True, data_only=True)
        sheets = {}
        for sheet in book.worksheets[:6]:
            sheets[sheet.title] = [[cell for cell in row] for _, row in zip(range(30), sheet.iter_rows(values_only=True))]
        return {"file": name, "sheets": json.loads(json.dumps(sheets, default=str))}
    if suffix in TEXT_SUFFIXES:
        text = _decode(path)
        return {"file": name, "content": text[:8000], "truncated": len(text) > 8000}
    return {"file": name, "bytes": path.stat().st_size, "note": "Binary file (e.g. PDF or image): its numbers come from the data files and scripts beside it."}
