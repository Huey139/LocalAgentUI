"""Run the acceptance evals: python -m backend.evals.run [--json] [--verbose]

Prints every case, then the missed-defect and false-alarm rates for each layer.
Exit code 1 when any defect is missed or any correct deliverable is rejected.
"""
from __future__ import annotations

import argparse
import atexit
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

# V2.22.8.0: evals never write into the real workspace or database, and never reach the real
# Ollama (the same isolation as the tests). Set before any backend module reads them.
_EVAL_ROOT = tempfile.mkdtemp(prefix="local-agent-evals-")
os.environ["AGENT_WORKSPACE"] = os.path.join(_EVAL_ROOT, "AgentWorkspace")
os.environ["LOCAL_AGENT_DB_PATH"] = os.path.join(_EVAL_ROOT, "local_agent.db")
os.environ["OLLAMA_BASE_URL"] = os.environ.get("LOCAL_AGENT_TEST_OLLAMA_URL", "http://127.0.0.1:9/v1")
atexit.register(shutil.rmtree, _EVAL_ROOT, True)

from .cases import CASES, QA_CASES
from .data import write_base


def run_l1(work: Path) -> list[dict[str, Any]]:
    from ..orchestration.checks import run_checks

    base_folder = work / "base"
    base = write_base(base_folder)
    results = []
    for case in CASES:
        folder = work / case.id
        shutil.copytree(base_folder, folder)
        if case.change:
            case.change(folder, base)
        checks = run_checks(case.checks, folder)
        failed = [item for item in checks if item["status"] == "fail"]
        unverified = [item for item in checks if item["status"] == "error"]
        accepted = not failed
        results.append({
            "layer": "L1", "id": case.id, "origin": case.origin, "should_pass": case.should_pass, "accepted": accepted,
            "ok": accepted == case.should_pass,
            "caught_by": [item["type"] for item in failed],
            "unverified": [f"{item['type']}: {item.get('message')}" for item in unverified],
            "details": [f"{item['type']}: expected {item.get('expected')}, actual {item.get('actual')} {item.get('message') or ''}".strip()
                        for item in failed],
        })
    return results


def run_l2() -> list[dict[str, Any]]:
    from ..orchestration.qa_verification import apply_review_results, verify_qa_verdict

    results = []
    for case in QA_CASES:
        verdict = verify_qa_verdict(case.qa, trace=case.trace, files_to_check=["forecast.csv"], input_files=["coffee_orders.csv"],
                                    extra_texts=[], image_total=None, zh=False)
        verdict = apply_review_results(verdict, case.review_points, zh=False)
        decision = verdict["decision"]
        results.append({"layer": "L2", "id": case.id, "origin": case.origin, "should_pass": case.expected == "pass",
                        "accepted": decision == "pass", "expected": case.expected, "decision": decision,
                        "ok": decision == case.expected, "caught_by": verdict.get("verification", {}).get("notes", []),
                        "unverified": [], "details": [str(item) for item in verdict.get("findings", [])[:2]]})
    return results


def metrics(results: list[dict[str, Any]]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    for layer in sorted({item["layer"] for item in results}):
        items = [item for item in results if item["layer"] == layer]
        defects = [item for item in items if not item["should_pass"]]
        correct = [item for item in items if item["should_pass"]]
        missed = [item["id"] for item in defects if item["accepted"]]
        false_alarms = [item["id"] for item in correct if not item["accepted"]]
        wrong_kind = [item["id"] for item in items if not item["ok"] and item["id"] not in missed + false_alarms]
        summary[layer] = {
            "cases": len(items), "defect_cases": len(defects), "correct_cases": len(correct),
            "missed": missed, "false_alarms": false_alarms, "wrong_decision": wrong_kind,
            "missed_rate": round(len(missed) / len(defects), 3) if defects else 0.0,
            "false_alarm_rate": round(len(false_alarms) / len(correct), 3) if correct else 0.0,
        }
    return summary


def run_all() -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="la-evals-") as tmp:
        from .trajectories import run_l3
        results = run_l1(Path(tmp)) + run_l2() + run_l3(Path(tmp))
    return {"results": results, "metrics": metrics(results)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LocalAgentUI acceptance evals")
    parser.add_argument("--json", action="store_true", help="print the full result as JSON")
    parser.add_argument("--verbose", action="store_true", help="show what caught each defect")
    args = parser.parse_args(argv)
    report = run_all()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        for item in report["results"]:
            mark = "OK  " if item["ok"] else "MISS" if not item["should_pass"] else "FA  "
            want = "accept" if item["should_pass"] else "reject"
            got = "accepted" if item["accepted"] else "rejected"
            print(f"{mark} {item['layer']} {item['id']:<30} want {want:<6} {got:<8} {item['origin']}")
            if args.verbose and (item["caught_by"] or item["unverified"]):
                print(f"       caught by: {', '.join(map(str, item['caught_by'])) or '-'}")
                for line in item["details"][:2]:
                    print(f"       {line[:160]}")
                for line in item["unverified"]:
                    print(f"       unverified: {line[:160]}")
        print()
        for layer, data in report["metrics"].items():
            print(f"{layer}: {data['cases']} cases ({data['defect_cases']} defects, {data['correct_cases']} correct) — "
                  f"missed {data['missed_rate']:.0%} {data['missed'] or ''} · false alarms {data['false_alarm_rate']:.0%} {data['false_alarms'] or ''}"
                  + (f" · wrong decision {data['wrong_decision']}" if data["wrong_decision"] else ""))
    bad = any(data["missed"] or data["false_alarms"] or data["wrong_decision"] for data in report["metrics"].values())
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
