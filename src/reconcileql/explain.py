"""Split the gap between two metric queries into causes, key by key."""

from __future__ import annotations

import re
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlglot import exp

from reconcileql.engines import Engine
from reconcileql.errors import ReconcileError
from reconcileql.parse import MetricQuery, column_names, normalized, parse_metric
from reconcileql.rewrite import (
    ProbeLayout,
    distinct_ratio,
    join_max_matches,
    keyed_totals,
    source_columns,
    source_counts,
    unfiltered_probe,
)

CAUSES = {
    "join_fanout": "join fan-out",
    "join_drop": "inner join drops rows",
    "filter": "filter difference",
    "null_handling": "NULL handling",
    "time_window": "time zone or date boundary",
    "duplicates": "duplicate rows",
    "grain": "grain mismatch",
    "expression": "different metric expression",
    "missing_rows": "rows missing from one source",
}

BATCH = 500
_TIME_FUNCS = {
    "timezone",
    "converttimezone",
    "date",
    "datetime",
    "timestamp",
    "datetrunc",
    "timestamptrunc",
    "extract",
    "datepart",
    "strftime",
    "timetostr",
    "tsordstodate",
    "currentdate",
    "currenttimestamp",
}
_DATE_LITERAL = re.compile(r"^\d{4}-\d{2}-\d{2}")
_TIME_NAME = re.compile(r"(_at|_ts|_date|_time|^ts|^date|^day|^month|timestamp|datetime)$", re.I)


def _num(value: Any) -> float:
    if value is None:
        return 0.0
    if isinstance(value, Decimal):
        return float(value)
    return float(value)


@dataclass
class Side:
    label: str
    mq: MetricQuery
    engine: Engine
    display: str = ""
    value: float = 0.0
    totals: dict[Any, tuple[int, float, int]] = field(default_factory=dict)


@dataclass
class Evidence:
    key: Any
    amount: float
    detail: str
    values: dict[str, Any] = field(default_factory=dict)


@dataclass
class Cause:
    name: str
    amount: float = 0.0
    keys: int = 0
    evidence: list[Evidence] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def title(self) -> str:
        return CAUSES[self.name]


@dataclass
class Report:
    sql_a: str
    sql_b: str
    key: str
    value_a: float
    value_b: float
    causes: list[Cause]
    sql_differences: list[str]
    seconds: float
    queries_run: int
    keys_compared: int
    notes: list[str] = field(default_factory=list)

    @property
    def gap(self) -> float:
        return self.value_b - self.value_a

    @property
    def explained(self) -> float:
        return sum(c.amount for c in self.causes)

    @property
    def unexplained(self) -> float:
        return self.gap - self.explained

    def cause_names(self, min_share: float = 0.0) -> list[str]:
        total = sum(abs(c.amount) for c in self.causes) or 1.0
        return [c.name for c in self.causes if abs(c.amount) > 1e-9 and abs(c.amount) / total >= min_share]

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "value_a": self.value_a,
            "value_b": self.value_b,
            "gap": self.gap,
            "explained": self.explained,
            "unexplained": self.unexplained,
            "seconds": round(self.seconds, 4),
            "queries_run": self.queries_run,
            "keys_compared": self.keys_compared,
            "causes": [
                {
                    "cause": c.name,
                    "title": c.title,
                    "amount": c.amount,
                    "keys": c.keys,
                    "notes": c.notes,
                    "evidence": [
                        {"key": e.key, "amount": e.amount, "detail": e.detail, "values": e.values} for e in c.evidence
                    ],
                }
                for c in self.causes
            ],
            "sql_differences": self.sql_differences,
            "notes": self.notes,
        }


def _batches(items: list[Any], size: int = BATCH) -> Iterable[list[Any]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


def _rows(engine: Engine, sql: str) -> list[dict[str, Any]]:
    cols, rows = engine.query(sql)
    return [dict(zip(cols, r)) for r in rows]


def _is_time_predicate(pred: exp.Expression) -> bool:
    for node in pred.walk():
        if isinstance(node, exp.AtTimeZone):
            return True
        if isinstance(node, exp.Func) and node.key.replace("_", "") in _TIME_FUNCS:
            return True
        if isinstance(node, exp.Anonymous) and str(node.this).lower().replace("_", "") in _TIME_FUNCS:
            return True
        if isinstance(node, (exp.Cast, exp.TryCast)) and node.to.this in (
            exp.DataType.Type.DATE,
            exp.DataType.Type.TIMESTAMP,
            exp.DataType.Type.TIMESTAMPTZ,
            exp.DataType.Type.DATETIME,
        ):
            return True
        if isinstance(node, exp.Literal) and node.is_string and _DATE_LITERAL.match(node.this):
            return True
        if isinstance(node, exp.Column) and _TIME_NAME.search(node.name):
            return True
    return False


def _is_negated(pred: exp.Expression) -> bool:
    if isinstance(pred, (exp.NEQ, exp.Not)):
        return True
    return bool(pred.args.get("negate"))


def _resolve_key(a: Side, b: Side, key: str | None) -> str:
    for side in (a, b):
        if side.mq.agg_kind == "count_distinct":
            arg = side.mq.agg_arg
            if isinstance(arg, exp.Column):
                if key and key.lower() != arg.name.lower():
                    raise ReconcileError(
                        f"query {side.label} counts DISTINCT {arg.name}, so the key must be {arg.name}, not {key}"
                    )
                return arg.name
            raise ReconcileError("COUNT(DISTINCT ...) must count a plain column to be reconciled")
    if key:
        return key
    cols_a, _ = a.engine.query(source_columns(a.mq))
    cols_b, _ = b.engine.query(source_columns(b.mq))
    lower_b = {c.lower() for c in cols_b}
    common = [c for c in cols_a if c.lower() in lower_b]
    candidates = [c for c in common if c.lower() == "id" or c.lower().endswith("_id")]
    if not candidates:
        raise ReconcileError("could not pick a key column. Pass --key with a column both sources share")
    best, best_ratio = candidates[0], -1.0
    for col in candidates:
        _, rows = a.engine.query(distinct_ratio(a.mq, col))
        d, n = rows[0]
        ratio = (d or 0) / n if n else 0.0
        if ratio > best_ratio:
            best, best_ratio = col, ratio
    return best


class _Collector:
    def __init__(self, max_evidence: int) -> None:
        self.causes: dict[str, Cause] = {}
        self.max_evidence = max_evidence
        self._keys: dict[str, set[Any]] = {}

    def add(self, name: str, key: Any, amount: float, detail: str, values: dict[str, Any] | None = None) -> None:
        cause = self.causes.setdefault(name, Cause(name))
        cause.amount += amount
        seen = self._keys.setdefault(name, set())
        if key not in seen:
            seen.add(key)
            cause.keys += 1
            cause.evidence.append(Evidence(key, amount, detail, values or {}))
        else:
            for ev in cause.evidence:
                if ev.key == key:
                    ev.amount += amount
                    break

    def finish(self) -> list[Cause]:
        out = []
        for cause in self.causes.values():
            if abs(cause.amount) < 1e-9 and cause.name != "missing_rows":
                continue
            cause.evidence.sort(key=lambda e: -abs(e.amount))
            cause.evidence = cause.evidence[: self.max_evidence]
            out.append(cause)
        out.sort(key=lambda c: -abs(c.amount))
        return out


def _probe(side: Side, key: str, keys: list[Any]) -> tuple[dict[Any, list[dict[str, Any]]], ProbeLayout | None]:
    found: dict[Any, list[dict[str, Any]]] = {}
    layout = None
    for chunk in _batches(keys):
        sql, layout = unfiltered_probe(side.mq, key, chunk)
        for row in _rows(side.engine, sql):
            found.setdefault(row["__key"], []).append(row)
    return found, layout


def _source_stats(side: Side, key: str, keys: list[Any]) -> dict[Any, tuple[int, int]]:
    raw: dict[Any, int] = {}
    dist: dict[Any, int] = {}
    for chunk in _batches(keys):
        for k, n in side.engine.query(source_counts(side.mq, key, chunk, distinct=False))[1]:
            raw[k] = n
        for k, n in side.engine.query(source_counts(side.mq, key, chunk, distinct=True))[1]:
            dist[k] = n
    return {k: (raw.get(k, 0), dist.get(k, 0)) for k in keys}


def _row_reasons(side: Side, other: Side, row: dict[str, Any], layout: ProbeLayout) -> list[tuple[str, str]]:
    """Why this row did not reach the aggregate on this side. Returns (cause, detail) pairs."""
    reasons: list[tuple[str, str]] = []
    dialect = side.mq.dialect
    dropped_aliases = set()
    for col, info in layout.join_columns.items():
        if row.get(col) is False:
            dropped_aliases.add(info.alias)
            reasons.append(("join_drop", f"no match in {info.describe(dialect)} on {side.display}"))
    other_cols: set[str] = set()
    for pred in other.mq.predicates:
        other_cols |= column_names(pred)
    for col, pred in zip(layout.predicate_columns, side.mq.predicates):
        value = row.get(col)
        if value is True:
            continue
        pred_aliases = {c.table for c in pred.find_all(exp.Column) if c.table}
        if value is None and pred_aliases & dropped_aliases:
            continue
        text = pred.sql(dialect)
        if value is None:
            if _is_negated(pred) or column_names(pred) & other_cols:
                reasons.append(("null_handling", f"`{text}` is NULL on {side.display}, so the row is dropped"))
                continue
            cause = "time_window" if _is_time_predicate(pred) else "filter"
            reasons.append((cause, f"`{text}` is NULL on {side.display}"))
            continue
        cause = "time_window" if _is_time_predicate(pred) else "filter"
        reasons.append((cause, f"`{text}` is false on {side.display}"))
    return reasons


def _evidence_values(row: dict[str, Any], layout: ProbeLayout | None) -> dict[str, Any]:
    if layout is None:
        return {}
    return {label: row.get(col) for col, label in layout.evidence_columns.items()}


def _split(
    collector: _Collector,
    key: Any,
    amount: float,
    reasons: list[tuple[str, str]],
    values: dict[str, Any],
) -> None:
    by_cause: dict[str, list[str]] = {}
    for cause, detail in reasons:
        by_cause.setdefault(cause, [])
        if detail not in by_cause[cause]:
            by_cause[cause].append(detail)
    share = amount / len(by_cause)
    for cause, details in by_cause.items():
        collector.add(cause, key, share, "; ".join(details), values)


def _sql_differences(a: MetricQuery, b: MetricQuery) -> list[str]:
    out = []
    if a.aggregate_sql().lower() != b.aggregate_sql().lower():
        out.append(f"metric      A uses {a.aggregate_sql()}, B uses {b.aggregate_sql()}")
    src_a, src_b = a.source.sql(a.dialect), b.source.sql(b.dialect)
    if src_a.lower() != src_b.lower():
        out.append(f"source      A reads {src_a}, B reads {src_b}")
    norm_a = {normalized(p, a.dialect): p for p in a.predicates}
    norm_b = {normalized(p, b.dialect): p for p in b.predicates}
    for k, p in norm_a.items():
        if k not in norm_b:
            out.append(f"only in A   WHERE {p.sql(a.dialect)}")
    for k, p in norm_b.items():
        if k not in norm_a:
            out.append(f"only in B   WHERE {p.sql(b.dialect)}")
    joins_a = {(j.table or j.alias, j.kind) for j in a.joins}
    joins_b = {(j.table or j.alias, j.kind) for j in b.joins}
    for j in a.joins:
        if (j.table or j.alias, j.kind) not in joins_b:
            out.append(f"only in A   {j.describe(a.dialect)}")
    for j in b.joins:
        if (j.table or j.alias, j.kind) not in joins_a:
            out.append(f"only in B   {j.describe(b.dialect)}")
    return out


def _fanout_joins(side: Side) -> list[str]:
    notes = []
    for join in side.mq.joins:
        sql = join_max_matches(side.mq, join)
        if sql is None:
            continue
        try:
            _, rows = side.engine.query(sql)
        except Exception:  # noqa: BLE001 a failed hint should not stop the report
            continue
        m = rows[0][0] if rows else None
        if m and m > 1:
            notes.append(f"{join.table} has up to {m} rows per join key in {join.describe(side.mq.dialect)}")
    return notes


def _statements(engine_a: Engine, engine_b: Engine) -> int:
    total = getattr(engine_a, "statements", 0)
    if engine_b is not engine_a:
        total += getattr(engine_b, "statements", 0)
    return total


def explain(
    sql_a: str,
    sql_b: str,
    engine_a: Engine,
    engine_b: Engine | None = None,
    key: str | None = None,
    max_evidence: int = 5,
    names: tuple[str, str] = ("side A", "side B"),
) -> Report:
    """Explain why `sql_b` returns a different number than `sql_a`.

    Each query runs on its own engine. By default both use `engine_a`. The gap is
    reported as B minus A.
    """
    started = time.perf_counter()
    engine_b = engine_b or engine_a
    a = Side("A", parse_metric(sql_a, engine_a.dialect), engine_a, names[0])
    b = Side("B", parse_metric(sql_b, engine_b.dialect), engine_b, names[1])
    before = _statements(engine_a, engine_b)

    for side in (a, b):
        _, rows = side.engine.query(side.mq.sql)
        side.value = _num(rows[0][0]) if rows else 0.0

    key = _resolve_key(a, b, key)
    for side in (a, b):
        for row in _rows(side.engine, keyed_totals(side.mq, key)):
            side.totals[row["__key"]] = (int(row["__m"]), _num(row["__sum"]), int(row["__nulls"]))

    collector = _Collector(max_evidence)
    notes: list[str] = []
    only_a = [k for k in a.totals if k not in b.totals]
    only_b = [k for k in b.totals if k not in a.totals]
    both = [k for k in a.totals if k in b.totals]

    # Which rows each side lost to its own filters or joins.
    need_probe: dict[str, list[Any]] = {"A": list(only_b), "B": list(only_a)}
    mult_diff = []
    for k in both:
        ma, mb = a.totals[k][0], b.totals[k][0]
        if ma != mb:
            mult_diff.append(k)
            low = "A" if ma < mb else "B"
            low_side = a if low == "A" else b
            if low_side.mq.agg_kind != "count_distinct":
                need_probe[low].append(k)
    probes: dict[str, tuple[dict[Any, list[dict[str, Any]]], ProbeLayout | None]] = {}
    for label, side in (("A", a), ("B", b)):
        keys = need_probe[label]
        probes[label] = _probe(side, key, keys) if keys else ({}, None)

    # Keys on one side only.
    for side, other, keys, sign in ((b, a, only_a, -1.0), (a, b, only_b, 1.0)):
        rows_by_key, layout = probes[side.label]
        for k in keys:
            amount = sign * other.totals[k][1]
            rows = rows_by_key.get(k, [])
            if not rows or layout is None:
                collector.add(
                    "missing_rows", k, amount, f"key is in {other.display} but not in {side.display}'s source"
                )
                continue
            reasons: list[tuple[str, str]] = []
            for row in rows:
                reasons.extend(_row_reasons(side, other, row, layout))
            if not reasons:
                where = f"rows exist on {side.display} but are removed inside a CTE or subquery"
                reasons = [("missing_rows", where)]
            _split(collector, k, amount, reasons, _evidence_values(rows[0], layout))

    # Keys on both sides with a different row count.
    high_keys: dict[str, list[tuple[Any, float]]] = {"A": [], "B": []}
    for k in mult_diff:
        (ma, sa, _), (mb, sb, _) = a.totals[k], b.totals[k]
        delta = sb - sa
        low, high = (a, b) if ma < mb else (b, a)
        rows_by_key, layout = probes[low.label]
        rows = rows_by_key.get(k, []) if low.mq.agg_kind != "count_distinct" else []
        removed = []
        if layout is not None:
            for row in rows:
                reasons = _row_reasons(low, high, row, layout)
                if reasons:
                    removed.append((row, reasons))
        remainder = delta
        if removed:
            lost = sum(_num(r["__contrib"]) for r, _ in removed)
            part = lost if low is a else -lost
            if abs(part) > abs(delta):
                part = delta
            remainder = delta - part
            all_reasons = [reason for _, rs in removed for reason in rs]
            _split(collector, k, part, all_reasons, _evidence_values(removed[0][0], layout))
        if abs(remainder) > 1e-9:
            high_keys[high.label].append((k, remainder))

    for label, items in high_keys.items():
        if not items:
            continue
        side = a if label == "A" else b
        other = b if label == "A" else a
        stats = _source_stats(side, key, [k for k, _ in items])
        same_source = side.mq.source.sql(side.mq.dialect).lower() == other.mq.source.sql(other.mq.dialect).lower()
        other_stats = _source_stats(other, key, [k for k, _ in items]) if same_source else {}
        hints = None
        for k, amount in items:
            m_high = side.totals[k][0]
            m_low = other.totals[k][0]
            raw, distinct = stats.get(k, (0, 0))
            values = {f"rows on {side.display}": m_high, f"rows on {other.display}": m_low, "source rows": raw}
            if m_high > raw and side.mq.joins:
                if hints is None:
                    hints = _fanout_joins(side)
                detail = f"key reaches the aggregate {m_high} times on {side.display} but has {raw} source row(s)"
                if hints:
                    detail += f". {hints[0]}"
                collector.add("join_fanout", k, amount, detail, values)
            elif raw > distinct:
                collector.add(
                    "duplicates",
                    k,
                    amount,
                    f"{side.display}'s source has {raw} rows for this key and {raw - distinct} are exact copies",
                    values,
                )
            elif raw > 1:
                if k in other_stats:
                    detail = (
                        f"{side.mq.source_name} has {raw} different rows for this key on {side.display} and "
                        f"{other_stats[k][0]} on {other.display}. The table's grain changed, often from a new join"
                    )
                else:
                    detail = (
                        f"{side.display}'s source has {raw} different rows for this key, and {other.display} "
                        f"counts it {m_low} time(s)"
                    )
                collector.add("grain", k, amount, detail, values)
            else:
                collector.add(
                    "expression",
                    k,
                    amount,
                    f"row counts differ ({m_high} against {m_low}) for a reason the probes cannot see",
                    values,
                )

    # Same row count, different value.
    for k in both:
        (ma, sa, na), (mb, sb, nb) = a.totals[k], b.totals[k]
        if ma != mb or abs(sb - sa) < 1e-9:
            continue
        if na != nb:
            nulls_side = "A" if na > nb else "B"
            collector.add(
                "null_handling",
                k,
                sb - sa,
                f"the metric is NULL for {max(na, nb) - min(na, nb)} row(s) on side {nulls_side} and is skipped",
                {"A value": sa, "B value": sb},
            )
        else:
            collector.add(
                "expression",
                k,
                sb - sa,
                "same rows, different value per row",
                {"A value": sa, "B value": sb},
            )

    causes = collector.finish()
    keyed_a = sum(t[1] for t in a.totals.values())
    keyed_b = sum(t[1] for t in b.totals.values())
    tol = 1e-6 * max(1.0, abs(a.value), abs(b.value))
    if abs(keyed_a - a.value) > tol or abs(keyed_b - b.value) > tol:
        notes.append(
            "the per key totals do not add up to the query results exactly, usually because of ROUND or "
            "COALESCE around the aggregate"
        )
    after = _statements(engine_a, engine_b)
    return Report(
        sql_a=sql_a,
        sql_b=sql_b,
        key=key,
        value_a=a.value,
        value_b=b.value,
        causes=causes,
        sql_differences=_sql_differences(a.mq, b.mq),
        seconds=time.perf_counter() - started,
        queries_run=after - before,
        keys_compared=len(set(a.totals) | set(b.totals)),
        notes=notes,
    )
