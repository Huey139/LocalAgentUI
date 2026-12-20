"""Checking the numbers in an answer against the evidence it was given (V2.22.7.0).

Asked for the R² and MSE of two models, the Main Agent read the Project's files, found neither,
and answered with a heading "R², MSE results" over other numbers, adding some of its own
("1576 yuan per order" was the row count; "23 months" was 24). A small model does not reliably
abstain, so the system checks: every number in the answer must appear in what the tools returned
or in the user's message (rounding allowed). Unsupported numbers are sent back for one rewrite,
and any that remain are flagged to the user. The check does not judge wording, only numbers.
"""
from __future__ import annotations

import math
import re
from typing import Iterable

_NUMBER_RE = re.compile(r"(?<![\w.])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][-+]?\d+)?%?(?![\w])")
_LIST_MARKER_RE = re.compile(r"^\s*(?:#{1,6}\s*)?(?:\(?\d{1,2}[.)、]|\d{1,2}\s*[.)、])\s")
_CODE_SPAN_RE = re.compile(r"`[^`]*`")


def _value(token: str) -> tuple[float, int, bool] | None:
    """(value, significant digits, is_percent)."""
    percent = token.endswith("%")
    raw = token.rstrip("%").replace(",", "")
    try:
        value = float(raw)
    except ValueError:
        return None
    mantissa = re.sub(r"[eE].*$", "", raw).lstrip("+-").replace(".", "").lstrip("0")
    return value, max(1, len(mantissa)), percent


def numbers_in(text: str) -> list[str]:
    """Numbers a reader would take as claims: not list markers, not inside `code`."""
    found: list[str] = []
    for line in str(text or "").splitlines():
        line = _CODE_SPAN_RE.sub(" ", line)
        line = _LIST_MARKER_RE.sub(" ", line)
        found.extend(match.group(0) for match in _NUMBER_RE.finditer(line))
    return found


def _round_sig(value: float, digits: int) -> float:
    if value == 0:
        return 0.0
    return round(value, digits - 1 - int(math.floor(math.log10(abs(value)))))


def _supported(token: str, evidence: list[float]) -> bool:
    parsed = _value(token)
    if parsed is None:
        return True
    value, digits, percent = parsed
    candidates = [value, value / 100.0] if percent else [value]
    for target in candidates:
        for number in evidence:
            if number == target:
                return True
            for sig in (digits, digits + 1):
                rounded = _round_sig(number, max(1, sig - (1 if percent and target != value else 0)))
                if math.isclose(rounded, target, rel_tol=1e-9, abs_tol=1e-12):
                    return True
            # A value rounded to the decimals shown ("74.05" for 74.0463…).
            decimals = len(token.rstrip("%").split(".")[1]) if "." in token else 0
            if abs(number - target) <= 0.5 * 10 ** (-decimals) + 1e-12 and decimals > 0:
                return True
    return False


def unsupported_numbers(answer: str, evidence_texts: Iterable[str], *, ignore_small_integers: bool = True) -> list[str]:
    """Numbers in the answer that appear in none of the evidence texts.

    Integers up to 12 are skipped when ignore_small_integers (counts like "two models", step
    numbers); they are too common to tell a claim from wording.
    """
    evidence: list[float] = []
    for text in evidence_texts:
        for token in _NUMBER_RE.findall(str(text or "")):
            parsed = _value(token)
            if parsed:
                evidence.append(parsed[0])
                if token.endswith("%"):
                    evidence.append(parsed[0] / 100.0)
    missing: list[str] = []
    for token in numbers_in(answer):
        parsed = _value(token)
        if parsed is None:
            continue
        if ignore_small_integers and float(parsed[0]).is_integer() and abs(parsed[0]) <= 12 and "." not in token:
            continue
        if not _supported(token, evidence) and not _derived(token, evidence) and token not in missing:
            missing.append(token)
    return missing


def _derived(token: str, evidence: list[float]) -> bool:
    """A difference, sum or ratio of two evidence numbers ("1.38 higher", "+12%"). Only for numbers
    with decimals or a percent sign, within 1% (the model often works from rounded values);
    a whole number must appear as such."""
    parsed = _value(token)
    if parsed is None or ("." not in token and not token.endswith("%")):
        return False
    target = parsed[0] / 100.0 if token.endswith("%") else parsed[0]
    values = list(dict.fromkeys(evidence))[:300]
    derived: list[float] = []
    for i, a in enumerate(values):
        for b in values[i + 1:]:
            derived.extend((abs(a - b), a + b))
            if b:
                derived.extend((a / b, (a / b - 1)))
            if a:
                derived.extend((b / a, (b / a - 1)))
    candidates = [target, parsed[0]] if token.endswith("%") else [target]
    return any(math.isclose(abs(number), abs(value), rel_tol=0.01) for number in derived for value in candidates)


def rewrite_note(numbers: list[str]) -> str:
    return ("CHECK FAILED: these numbers in your answer appear in none of the tool results or the user's message: "
            + ", ".join(numbers[:20]) + ". Rewrite the answer. Use only numbers that appear in the tool results; for "
            "anything the user asked about that the results do not contain, say it was not computed. Do not call tools.")


def flag_note(numbers: list[str], *, zh: bool) -> str:
    joined = ", ".join(numbers[:20])
    if zh:
        return f"\n\n> 注意：以下数字在项目文件中没有找到，请谨慎对待：{joined}"
    return f"\n\n> Note: these numbers were not found in the project files; treat them with care: {joined}"
