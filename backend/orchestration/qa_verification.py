"""Check a QA verdict against what QA's tools actually returned (V2.21.1.0).

In the retail test project every Task "passed", but an independent check found:
the forecast was 13,839 instead of about 20,605 (time measured in days, not
months; R² does not notice), and the PDF report had no chart although QA wrote
"chart inserted". QA's words were taken as facts. Now the system checks them:

1. Evidence grounding: every number, date and file name in an evidence line must
   appear in a result QA actually received (tool results, system facts, the
   requirements). A line that names something no tool returned is voided; a
   claim of charts/images is checked against the image count measured by code.
2. Key numbers: headline numbers listed in the Task specification are recomputed
   by QA's own script from the raw input data. The system compares the delivered
   and recomputed values itself (QA's own "match" is not trusted) and both must
   appear in tool output.
3. Verdict rules: pass needs every deliverable actually opened by a tool and no
   voided evidence; blocked is only for deliverables QA could not read at all;
   a concrete content defect is a fail.
"""
from __future__ import annotations

import json
import re
from typing import Any


# --- QA's tool trace --------------------------------------------------------------


def load_qa_trace(conn, job_id: str) -> list[dict[str, Any]]:
    """[{name, arguments(str), result(str), success}] for one QA job, in call order."""
    rows = conn.execute(
        "SELECT role,content,tool_call_json FROM sys_task_execution_messages WHERE execution_job_id=? ORDER BY sequence_no",
        (job_id,),
    ).fetchall()
    trace: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    for row in rows:
        if row["role"] == "assistant" and row["tool_call_json"]:
            try:
                calls = json.loads(row["tool_call_json"]) or []
            except (TypeError, json.JSONDecodeError):
                calls = []
            for call in calls if isinstance(calls, list) else []:
                function = (call or {}).get("function") or {}
                arguments = function.get("arguments", "")
                if not isinstance(arguments, str):
                    arguments = json.dumps(arguments, ensure_ascii=False, default=str)
                pending.append({"name": str(function.get("name") or ""), "arguments": arguments, "result": "", "success": False})
        elif row["role"] == "tool" and pending:
            item = pending.pop(0)
            item["result"] = str(row["content"] or "")
            item["success"] = _tool_succeeded(item["result"])
            trace.append(item)
    return trace


def _tool_succeeded(result: str) -> bool:
    text = result.lstrip()
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return not text.lower().startswith(("error", "traceback")) and bool(text)
    if isinstance(data, dict):
        if data.get("success") is False or (data.get("error") and data.get("success") is not True):
            return False
        if isinstance(data.get("returncode"), int) and data["returncode"] != 0:
            return False
    return True


# --- Numbers, dates and file names in text ------------------------------------------

_FILE_RE = re.compile(r"[\w\-.\u4e00-\u9fff]+\.(?:xlsx|xlsm|csv|json|txt|md|py|ipynb|pdf|docx|pptx|png|jpe?g|svg|html|parquet|sql)\b", re.IGNORECASE)
_DATE_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})\s*[-/.年]\s*(\d{1,2})(?:\s*[-/.月]\s*(\d{1,2}))?(?!\d)")
_CODE_RE = re.compile(r"\b[RCT]\d{1,3}\b")
_EVIDENCE_NUM_RE = re.compile(r"(?<![A-Za-z_\d.])-?(?:\d{1,3}(?:,\d{3}(?!\d))+|\d+)(?:\.\d+)?%?(?![A-Za-z_\d])")
_CORPUS_NUM_RE = re.compile(r"-?(?:\d{1,3}(?:,\d{3}(?!\d))+|\d+)(?:\.\d+)?(?:[eE][-+]?\d+)?%?")
_NUMBER_RE = re.compile(r"-?(?:\d{1,3}(?:,\d{3}(?!\d))+|\d+)(?:\.\d+)?(?:[eE][-+]?\d+)?")

_IMAGE_CLAIM_RE = re.compile(
    r"(?:图表|图片|插图|折线图|柱状图|趋势图|饼图|散点图|可视化|\bcharts?\b|\bfigures?\b|\bimages?\b|\bplots?\b|\bgraphs?\b)"
    r".{0,16}(?:已插入|已嵌入|已添加|插入|嵌入|包含|显示|\binserted\b|\bembedded\b|\bincluded\b|\bpresent\b|\bshown\b|\badded\b)"
    r"|(?:已插入|已嵌入|插入了|嵌入了|包含|含有|\bincludes?\b|\bcontains?\b|\bembeds?\b).{0,16}"
    r"(?:图表|图片|插图|折线图|柱状图|趋势图|\bcharts?\b|\bfigures?\b|\bimages?\b|\bplots?\b|\bgraphs?\b)",
    re.IGNORECASE,
)
_NEGATION_RE = re.compile(r"没有|未|无|缺少|缺失|不含|\bno\b|\bnot\b|\bmissing\b|\bwithout\b|\bzero\b|\b0\s+(?:images?|charts?)", re.IGNORECASE)


def _parse_number(text: str) -> float | None:
    try:
        return float(str(text).replace(",", "").rstrip("%"))
    except ValueError:
        return None


def _decimals(text: str) -> int:
    body = str(text).rstrip("%").split("e")[0].split("E")[0]
    return len(body.split(".", 1)[1]) if "." in body else 0


def _dates(text: str) -> set[str]:
    found = set()
    for year, month, day in _DATE_RE.findall(text or ""):
        if 1 <= int(month) <= 12:
            found.add(f"{year}-{int(month):02d}")
            if day and 1 <= int(day) <= 31:
                found.add(f"{year}-{int(month):02d}-{int(day):02d}")
    return found


class Corpus:
    """Everything QA was shown: tool results, system facts and the requirements."""

    def __init__(self, texts: list[str], known_files: set[str] | None = None):
        joined = "\n".join(str(item or "") for item in texts)
        self.text = joined.lower()
        self.dates = _dates(joined)
        self.numbers: list[float] = []
        for token in _CORPUS_NUM_RE.findall(_DATE_RE.sub(" ", joined)):
            value = _parse_number(token)
            if value is not None:
                self.numbers.append(value)
        for year, month, day in _DATE_RE.findall(joined):  # date parts can be cited as numbers too
            self.numbers.extend(float(part) for part in (year, month, day) if part)
        self.files = {name.lower() for name in (known_files or set())}

    def has_number(self, token: str, strict: bool = False) -> bool:
        """strict: only rounding differences (key numbers); else also ±0.2% ("约 20,600")."""
        value = _parse_number(token)
        if value is None:
            return True
        step = 0.5 * 10 ** (-_decimals(token))
        # (value, rounding step): 87.3% may be printed as 0.873, and 0.873 as 87.3%.
        candidates = [(value, step), (value / 100, step / 100) if token.endswith("%") else (value * 100, step * 100)]
        for target, step in candidates:
            step += 1e-12
            for number in self.numbers:
                if abs(number - target) <= step or (not strict and target and abs(number - target) <= abs(target) * 0.002):
                    return True
        return False

    def has_date(self, date: str) -> bool:
        return date in self.dates or any(item.startswith(date) for item in self.dates)

    def has_file(self, name: str) -> bool:
        lower = name.lower()
        return lower in self.files or lower in self.text


_CN_UNIT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(万|亿)")


def _expand_cn_units(text: str) -> str:
    """1.2万 -> 12000, so a figure written the Chinese way can be found in tool output."""
    def repl(match: re.Match) -> str:
        value = float(match.group(1)) * (10_000 if match.group(2) == "万" else 100_000_000)
        return f"{value:.0f}" if value == int(value) else f"{value}"
    return _CN_UNIT_RE.sub(repl, text or "")


def evidence_tokens(text: str) -> tuple[list[str], list[str], list[str]]:
    """(numbers, dates, files) that a line asserts, ignoring requirement codes and trivial digits."""
    text = _expand_cn_units(text)
    files = [match for match in _FILE_RE.findall(text or "")]
    rest = _FILE_RE.sub(" ", text or "")
    dates = sorted(_dates(rest))
    rest = _CODE_RE.sub(" ", _DATE_RE.sub(" ", rest))
    numbers = []
    for token in _EVIDENCE_NUM_RE.findall(rest):
        value = _parse_number(token)
        if value is None:
            continue
        if not token.endswith("%") and "." not in token and abs(value) < 10:
            continue  # page 2, 3 sheets: too common to prove or disprove anything
        numbers.append(token)
    return numbers, dates, files


def check_evidence_line(text: str, corpus: Corpus, image_total: int | None) -> dict[str, Any]:
    numbers, dates, files = evidence_tokens(text)
    missing = [token for token in numbers if not corpus.has_number(token)]
    missing += [date for date in dates if not corpus.has_date(date)]
    missing += [name for name in files if not corpus.has_file(name)]
    if missing:
        return {"text": text, "status": "void", "reason": "not in any tool result: " + ", ".join(missing[:6])}
    if image_total == 0 and _IMAGE_CLAIM_RE.search(text) and not _NEGATION_RE.search(text):
        return {"text": text, "status": "void", "reason": "the deliverables contain 0 images/charts (measured by code)"}
    if numbers or dates or files:
        return {"text": text, "status": "grounded", "reason": ""}
    return {"text": text, "status": "uncheckable", "reason": ""}


# --- Key numbers -------------------------------------------------------------------


def _match_entry(name: str, entries: list[dict[str, Any]], index: int, total: int) -> dict[str, Any] | None:
    key = re.sub(r"\s+", "", name).lower()
    for entry in entries:
        other = re.sub(r"\s+", "", str(entry.get("name") or "")).lower()
        if other and (other == key or other in key or key in other):
            return entry
    # Same number of entries as key numbers and no names matched: take them in order.
    if len(entries) == total and index < len(entries) and not any(str(entry.get("name") or "").strip() for entry in entries):
        return entries[index]
    return None


def _value(raw: Any) -> tuple[float | None, str]:
    if isinstance(raw, bool):
        return None, ""
    if isinstance(raw, (int, float)):
        return float(raw), repr(raw)
    match = _NUMBER_RE.search(str(raw or ""))
    if not match:
        return None, ""
    return _parse_number(match.group(0)), match.group(0)


def code_without_comments(code: str) -> str:
    """The script with # comments removed (V2.21.1.3): a file named only in a comment is not read.

    The system's recompute script for the coffee T4 read only the raw CSV, but a comment said
    "producing drivers.csv which we are NOT allowed to do", and the script was refused twice.
    """
    import io
    import tokenize
    text = str(code or "")
    try:
        tokens = [token for token in tokenize.generate_tokens(io.StringIO(text).readline) if token.type != tokenize.COMMENT]
        return tokenize.untokenize(tokens)
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return "\n".join(re.sub(r"(^|\s)#.*$", r"\1", line) for line in text.splitlines())


def _script_code(arguments: str) -> str:
    """The code of a python_run call (its arguments are JSON); the raw text if not JSON."""
    try:
        data = json.loads(arguments)
    except (TypeError, json.JSONDecodeError):
        return str(arguments or "")
    if isinstance(data, dict):
        return str(data.get("code") or "") or " ".join(str(item.get("new") or "") for item in data.get("edits") or [] if isinstance(item, dict))
    return str(arguments or "")


def is_raw_data_run(call: dict[str, Any], input_files: list[str]) -> bool:
    """A successful script that reads the user's raw input and NO other data file (V2.21.1.2).

    In the coffee test QA's script opened the raw CSV, printed its columns, then
    "recomputed" the forecast from the Specialist's own forecast file. The value
    matched, and a wrong forecast (12,879 instead of about 6,751) passed.
    """
    if not call["success"] or call["name"] not in {"python_run", "python_patch_run"}:
        return False
    code = code_without_comments(_script_code(call["arguments"])).lower()
    inputs = {name.lower() for name in input_files}
    if inputs and not any(name in code for name in inputs):
        return False
    return not [name for name in _FILE_RE.findall(code) if name.lower() not in inputs and not name.lower().endswith(".py")]


def raw_script_corpus(trace: list[dict[str, Any]], input_files: list[str]) -> Corpus:
    return Corpus([call["result"] for call in trace if is_raw_data_run(call, input_files)])


_UNVERIFIED_RE = re.compile(
    r"无法验证|未能验证|没能验证|没有验证|无法确认|未能确认|无法读取|读不到|打不开|无法打开|超时|轮数|could not (?:be )?verif|unable to verif|"
    r"cannot verif|not (?:been )?verified|could not (?:read|open)|unable to (?:read|open)|ran out|time ?out",
    re.IGNORECASE,
)


_TABLE_SUFFIXES = (".csv", ".xlsx", ".xlsm")


def opened_files(trace: list[dict[str, Any]], files: list[str], system_checks: list[str] | None = None) -> tuple[list[str], list[str]]:
    """(opened, never_opened): a file counts as opened when a successful tool call names it.

    A CSV/Excel file the system already measured (system_checks: rows, columns, sheets)
    also counts: QA is told to trust those numbers instead of re-measuring them. Text,
    PDF, Word and code files must be read by QA itself.
    """
    measured = {line.split(":", 1)[0].strip().lower() for line in system_checks or [] if ":" in line}
    opened, missing = [], []
    for name in files:
        lower = name.lower()
        if any(call["success"] and lower in call["arguments"].lower() for call in trace) or (
                lower.endswith(_TABLE_SUFFIXES) and lower in measured):
            opened.append(name)
        else:
            missing.append(name)
    return opened, missing


def _fmt(value: float | None) -> str:
    if value is None:
        return "?"
    return f"{value:,.0f}" if abs(value) >= 1000 else f"{value:.6g}"


def verify_qa_verdict(qa: dict[str, Any], *, trace: list[dict[str, Any]], files_to_check: list[str],
                      input_files: list[str], extra_texts: list[str], image_total: int | None,
                      system_checks: list[str] | None = None, zh: bool = True, **_ignored: Any) -> dict[str, Any]:
    """Return the verdict after the system's own checks, with a 'verification' record."""
    decision = qa.get("decision")
    findings = list(qa.get("findings") or [])
    corpus = Corpus([call["result"] for call in trace] + list(extra_texts),
                    known_files=set(files_to_check) | set(input_files))
    lines = [check_evidence_line(str(item), corpus, image_total) for item in qa.get("evidence") or []]
    voided = [item for item in lines if item["status"] == "void"]
    grounded = [item for item in lines if item["status"] == "grounded"]
    opened, never_opened = opened_files(trace, files_to_check, system_checks)
    successful_calls = sum(1 for call in trace if call["success"])

    notes: list[str] = []
    new_decision = decision
    summary = str(qa.get("summary") or "")

    if decision == "pass":
        reasons = []
        if not successful_calls:
            reasons.append("QA 没有成功调用任何工具" if zh else "QA made no successful tool call")
        if never_opened:
            reasons.append(("这些交付物 QA 一次也没打开：" if zh else "QA never opened these deliverables: ") + ", ".join(never_opened))
        if voided:
            reasons.append((f"{len(voided)} 条证据在 QA 收到的工具结果里找不到依据，已作废" if zh else
                            f"{len(voided)} evidence line(s) have no basis in any tool result and were voided"))
        if reasons:
            # The deliverable may well be right; QA's check is what is not proven. Re-check.
            new_decision = "blocked"
            summary = ("QA 的通过结论没有被系统核实：" if zh else "QA's pass could not be confirmed by the system: ") + "；".join(reasons) + "。" + summary
            notes.append("pass_not_proven")
    elif decision == "blocked":
        concrete = [str(item) for item in findings if str(item).strip() and not _UNVERIFIED_RE.search(str(item))]
        if files_to_check and not never_opened and concrete:
            # QA read every deliverable and names concrete defects: that is a fail, not "could not check".
            new_decision = "fail"
            summary = ("QA 读到了全部交付物并指出了具体问题，按 fail 处理：" if zh else
                       "QA read every deliverable and named concrete defects, so this is a fail: ") + summary
            notes.append("blocked_to_fail")

    for item in voided:
        findings.append(("作废证据：" if zh else "Voided evidence: ") + f"{item['text'][:200]} — {item['reason']}")
    kept_evidence = [item["text"] for item in lines if item["status"] != "void"]
    verification = {
        "original_decision": decision,
        "decision": new_decision,
        "evidence_grounded": len(grounded),
        "evidence_uncheckable": len(lines) - len(grounded) - len(voided),
        "evidence_voided": [{"text": item["text"][:300], "reason": item["reason"]} for item in voided],
        "files_opened": opened,
        "files_never_opened": never_opened,
        "successful_tool_calls": successful_calls,
        "image_total": image_total,
        "notes": notes,
    }
    return {**qa, "decision": new_decision, "summary": summary[:4000], "findings": findings[:100],
            "evidence": kept_evidence[:100], "verification": verification}


# --- Review points (V2.22.0.0) ---------------------------------------------------------------

_RESULT_WORDS = {"pass": "pass", "passed": "pass", "ok": "pass", "yes": "pass", "通过": "pass",
                 "fail": "fail", "failed": "fail", "no": "fail", "不通过": "fail",
                 "unknown": "unknown", "unclear": "unknown", "不确定": "unknown", "未知": "unknown"}


def apply_review_results(qa: dict[str, Any], review_points: list[str], zh: bool = True) -> dict[str, Any]:
    """QA's answers to the contract's review points. A point QA marks fail WITH evidence
    (a script line, a value) is a defect; fail without evidence and unknown change nothing
    and stay visible. Points QA skipped are recorded as unknown."""
    answered: list[dict[str, Any]] = []
    for item in qa.get("review_results") or []:
        if not isinstance(item, dict):
            continue
        point = str(item.get("point") or item.get("review_point") or "").strip()
        result = _RESULT_WORDS.get(str(item.get("result") or "").strip().lower(), "unknown")
        evidence = str(item.get("evidence") or item.get("note") or "").strip()
        if result == "fail" and not evidence:
            result = "unknown"
        if point:
            answered.append({"point": point[:300], "result": result, "evidence": evidence[:400]})
    seen = {re.sub(r"\s+", "", item["point"]).lower() for item in answered}
    for point in review_points or []:
        key = re.sub(r"\s+", "", str(point)).lower()
        if not any(key in other or other in key for other in seen):
            answered.append({"point": str(point)[:300], "result": "unknown", "evidence": ""})
    failed = [item for item in answered if item["result"] == "fail"]
    findings = list(qa.get("findings") or [])
    decision = qa.get("decision")
    for item in failed:
        line = (f"审查点「{item['point']}」不通过：{item['evidence']}" if zh else f"Review point '{item['point']}' failed: {item['evidence']}")
        if line not in findings:
            findings.insert(0, line)
    if failed and decision == "pass":
        decision = "fail"
    return {**qa, "decision": decision, "findings": findings[:100], "review_results": answered}
