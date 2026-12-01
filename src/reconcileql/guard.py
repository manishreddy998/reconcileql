"""Fail a pull request when a key metric moves more than its threshold, and say why."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from reconcileql.dbt import metric_sql
from reconcileql.engines import Engine
from reconcileql.errors import ReconcileError
from reconcileql.explain import Report, explain
from reconcileql.report import fmt, to_markdown, to_text


@dataclass
class MetricCheck:
    name: str
    sql: str
    key: str | None = None
    threshold_pct: float = 0.0
    money: bool = False


@dataclass
class CheckResult:
    check: MetricCheck
    base: float
    head: float
    report: Report | None = None
    error: str | None = None

    @property
    def change_pct(self) -> float:
        if self.base == 0:
            return 0.0 if self.head == 0 else float("inf")
        return 100.0 * (self.head - self.base) / abs(self.base)

    @property
    def passed(self) -> bool:
        return self.error is None and abs(self.change_pct) <= self.check.threshold_pct


@dataclass
class GuardResult:
    results: list[CheckResult] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(r.passed for r in self.results)


def load_config(path: str | Path, dialect: str = "duckdb") -> list[MetricCheck]:
    path = Path(path)
    data: dict[str, Any] = yaml.safe_load(path.read_text()) or {}
    manifest = data.get("manifest")
    if manifest:
        manifest = path.parent / manifest
    checks = []
    for item in data.get("metrics", []):
        name = item.get("name") or item.get("dbt_metric")
        if not name:
            raise ReconcileError("every metric in the config needs a name")
        key = item.get("key")
        if "dbt_metric" in item:
            if not manifest:
                raise ReconcileError(f"metric {name} uses dbt_metric, so the config needs a manifest path")
            resolved = metric_sql(manifest, item["dbt_metric"], dialect)
            sql, key = resolved.sql, key or resolved.key
        elif "sql" in item:
            sql = item["sql"]
        elif "sql_file" in item:
            sql = (path.parent / item["sql_file"]).read_text()
        else:
            raise ReconcileError(f"metric {name} needs sql, sql_file or dbt_metric")
        checks.append(
            MetricCheck(
                name=name,
                sql=sql,
                key=key,
                threshold_pct=float(item.get("threshold_pct", data.get("threshold_pct", 0.0))),
                money=bool(item.get("money", False)),
            )
        )
    if not checks:
        raise ReconcileError(f"no metrics in {path}")
    return checks


def run_guard(checks: list[MetricCheck], base: Engine, head: Engine) -> GuardResult:
    out = GuardResult()
    for check in checks:
        try:
            _, rows = base.query(check.sql)
            b = float(rows[0][0] or 0)
            _, rows = head.query(check.sql)
            h = float(rows[0][0] or 0)
        except Exception as err:  # noqa: BLE001 report the failure for this metric and keep going
            out.results.append(CheckResult(check, 0.0, 0.0, error=str(err)))
            continue
        result = CheckResult(check, b, h)
        if not result.passed:
            try:
                result.report = explain(check.sql, check.sql, base, head, key=check.key, names=("base", "head"))
            except ReconcileError as err:
                result.error = f"moved, but could not be explained. {err}"
        out.results.append(result)
    return out


def _status(r: CheckResult) -> str:
    if r.error and r.report is None and r.base == 0 and r.head == 0:
        return "ERROR"
    return "ok" if r.passed else "FAIL"


def guard_markdown(result: GuardResult) -> str:
    lines = [
        "### ReconcileQL metric check",
        "",
        "| Metric | Base | Head | Change | Threshold | Result |",
        "|---|---:|---:|---:|---:|---|",
    ]
    for r in result.results:
        m = r.check.money
        lines.append(
            f"| {r.check.name} | {fmt(r.base, m)} | {fmt(r.head, m)} | {r.change_pct:+.2f}% | "
            f"{r.check.threshold_pct:g}% | {_status(r)} |"
        )
    for r in result.results:
        if r.report is not None:
            lines += ["", f"#### Why {r.check.name} moved", "", to_markdown(r.report, "base", "head", r.check.money)]
        elif r.error:
            lines += ["", f"#### {r.check.name}", "", r.error]
    return "\n".join(lines)


def guard_text(result: GuardResult) -> str:
    lines = []
    for r in result.results:
        m = r.check.money
        lines.append(
            f"{_status(r):5} {r.check.name}  base {fmt(r.base, m)}  head {fmt(r.head, m)}  "
            f"change {r.change_pct:+.2f}% (threshold {r.check.threshold_pct:g}%)"
        )
    for r in result.results:
        if r.report is not None:
            lines += ["", f"Why {r.check.name} moved", to_text(r.report, "base", "head", r.check.money)]
        elif r.error:
            lines += ["", f"{r.check.name}. {r.error}"]
    return "\n".join(lines)
