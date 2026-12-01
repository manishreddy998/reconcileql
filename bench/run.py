"""Run a benchmark set and score which causes ReconcileQL names.

    python bench/run.py                 # development set, bench/cases.yaml
    python bench/run.py --set holdout   # held-out set, bench/holdout.yaml

Writes bench/RESULTS_<set>.md and bench/results_<set>.json.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from reconcileql import explain  # noqa: E402
from reconcileql.demo import build  # noqa: E402
from reconcileql.engines import DuckDBEngine  # noqa: E402
from reconcileql.explain import CAUSES  # noqa: E402

SEED = 7
ORDERS = 6000


def run(set_name: str) -> dict:
    cases = yaml.safe_load((ROOT / "bench" / f"{'cases' if set_name == 'dev' else set_name}.yaml").read_text())
    with tempfile.TemporaryDirectory() as tmp:
        db = build(Path(tmp) / "bench.duckdb", seed=SEED, orders=ORDERS)
        engine = DuckDBEngine(str(db), read_only=True)
        rows = []
        for case in cases:
            expected = set(case["causes"])
            started = time.perf_counter()
            try:
                report = explain(case["a"], case["b"], engine, key=case.get("key"))
                predicted = set(report.cause_names())
                error = None
                gap, unexplained = report.gap, report.unexplained
            except Exception as err:  # noqa: BLE001 count a crash as a miss and keep going
                predicted, error, gap, unexplained = set(), f"{type(err).__name__}: {err}", None, None
            seconds = time.perf_counter() - started
            rows.append(
                {
                    "id": case["id"],
                    "expected": sorted(expected),
                    "predicted": sorted(predicted),
                    "caught": sorted(expected & predicted),
                    "missed": sorted(expected - predicted),
                    "false_positives": sorted(predicted - expected),
                    "exact": expected == predicted,
                    "gap": gap,
                    "unexplained": unexplained,
                    "seconds": round(seconds, 4),
                    "error": error,
                }
            )
    return {"set": set_name, "seed": SEED, "orders": ORDERS, "cases": rows}


def summarize(result: dict) -> dict:
    rows = result["cases"]
    per_cause = {}
    for cause in CAUSES:
        with_cause = [r for r in rows if cause in r["expected"]]
        fp = sum(1 for r in rows if cause in r["false_positives"])
        if with_cause or fp:
            per_cause[cause] = {
                "cases": len(with_cause),
                "caught": sum(1 for r in with_cause if cause in r["caught"]),
                "false_positives": fp,
            }
    labels = sum(len(r["expected"]) for r in rows)
    caught = sum(len(r["caught"]) for r in rows)
    controls = [r for r in rows if not r["expected"]]
    secs = [r["seconds"] for r in rows]
    return {
        "cases": len(rows),
        "labels": labels,
        "caught": caught,
        "exact": sum(1 for r in rows if r["exact"]),
        "false_positives": sum(len(r["false_positives"]) for r in rows),
        "cases_with_false_positive": sum(1 for r in rows if r["false_positives"]),
        "controls": len(controls),
        "controls_clean": sum(1 for r in controls if not r["predicted"]),
        "errors": sum(1 for r in rows if r["error"]),
        "fully_explained": sum(
            1 for r in rows if r["unexplained"] is not None and abs(r["unexplained"]) <= 0.005 + 1e-9 * abs(r["gap"] or 0)
        ),
        "median_seconds": statistics.median(secs),
        "max_seconds": max(secs),
        "per_cause": per_cause,
    }


def pct(a: int, b: int) -> str:
    return f"{100 * a / b:.1f}%" if b else "n/a"


def markdown(result: dict, s: dict) -> str:
    lines = [
        f"# Benchmark results, {result['set']} set",
        "",
        f"Demo database seed {result['seed']}, {result['orders']:,} orders. Produced by `python bench/run.py"
        f"{'' if result['set'] == 'dev' else ' --set ' + result['set']}`.",
        "",
        "| Measure | Value |",
        "|---|---:|",
        f"| Cases | {s['cases']} |",
        f"| Causes to find (labels) | {s['labels']} |",
        f"| Causes found | {s['caught']} ({pct(s['caught'], s['labels'])}) |",
        f"| Cases with the exact cause set | {s['exact']} ({pct(s['exact'], s['cases'])}) |",
        f"| Wrong causes reported (false positives) | {s['false_positives']} in {s['cases_with_false_positive']} cases |",
        f"| No difference controls with no cause reported | {s['controls_clean']} of {s['controls']} |",
        f"| Cases where the causes add up to the gap | {s['fully_explained']} of {s['cases']} |",
        f"| Crashes | {s['errors']} |",
        f"| Median time per case | {s['median_seconds']:.3f} s |",
        f"| Slowest case | {s['max_seconds']:.3f} s |",
        "",
        "## Per cause",
        "",
        "| Cause | Cases | Found | Catch rate | False positives |",
        "|---|---:|---:|---:|---:|",
    ]
    for cause, v in s["per_cause"].items():
        lines.append(f"| `{cause}` | {v['cases']} | {v['caught']} | {pct(v['caught'], v['cases'])} | {v['false_positives']} |")
    lines += ["", "## Every case", "", "| Case | Expected | Reported | Result | Time |", "|---|---|---|---|---:|"]
    for r in result["cases"]:
        status = "exact" if r["exact"] else ("error" if r["error"] else "differs")
        lines.append(
            f"| {r['id']} | {', '.join(r['expected']) or 'none'} | {', '.join(r['predicted']) or 'none'} | "
            f"{status} | {r['seconds']:.3f} s |"
        )
    errors = [r for r in result["cases"] if r["error"]]
    if errors:
        lines += ["", "## Crashes", ""]
        for r in errors:
            lines.append(f"- {r['id']}. {r['error']}")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--set", default="dev")
    args = parser.parse_args()
    result = run(args.set)
    s = summarize(result)
    result["summary"] = s
    (ROOT / "bench" / f"results_{args.set}.json").write_text(json.dumps(result, indent=2) + "\n")
    (ROOT / "bench" / f"RESULTS_{args.set}.md").write_text(markdown(result, s))
    print(
        f"{args.set}: {s['caught']}/{s['labels']} causes found, {s['exact']}/{s['cases']} exact, "
        f"{s['false_positives']} false positives, controls clean {s['controls_clean']}/{s['controls']}, "
        f"median {s['median_seconds']:.3f} s"
    )
    for r in result["cases"]:
        if not r["exact"]:
            print(f"  {r['id']}: expected {r['expected']} got {r['predicted']} {r['error'] or ''}")


if __name__ == "__main__":
    main()
