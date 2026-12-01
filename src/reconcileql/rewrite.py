"""Build the probe queries for one side of a comparison."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from sqlglot import exp

from reconcileql.parse import JoinInfo, MetricQuery, arg, set_arg


def _strip(select: exp.Select) -> tuple[exp.Select, exp.Expression | None]:
    """Copy a query without its WITH, ORDER BY and LIMIT. Return the copy and the WITH."""
    copy = select.copy()
    with_ = arg(copy, "with")
    if with_ is not None:
        set_arg(copy, "with", None)
    for name in ("order", "limit", "offset", "group", "having", "qualify"):
        if copy.args.get(name) is not None:
            copy.set(name, None)
    return copy, with_


def _attach(query: exp.Select, with_: exp.Expression | None) -> exp.Select:
    if with_ is not None:
        set_arg(query, "with", with_.copy())
    return query


def _in_keys(key_expr: exp.Expression, keys: Iterable[object] | None) -> exp.Expression | None:
    if keys is None:
        return None
    values = list(keys)
    has_null = any(v is None for v in values)
    literals = [exp.convert(v) for v in values if v is not None]
    cond: exp.Expression | None = None
    if literals:
        cond = exp.In(this=key_expr.copy(), expressions=literals)
    if has_null:
        is_null = exp.Is(this=key_expr.copy(), expression=exp.Null())
        cond = is_null if cond is None else exp.or_(cond, is_null)
    return cond if cond is not None else exp.false()


def keyed_totals(mq: MetricQuery, key: str) -> str:
    """Per key, how many rows reach the aggregate, their sum, and how many were NULL."""
    inner, with_ = _strip(mq.tree)
    key_expr = mq.key_expression(key)
    inner.set("expressions", [exp.alias_(key_expr, "__key"), exp.alias_(mq.contribution(), "__contrib")])
    sub = inner.subquery("__t")
    if mq.agg_kind == "count_distinct":
        outer = (
            exp.select("__key", "1 AS __m", "1 AS __sum", "0 AS __nulls")
            .from_(sub)
            .where("__key IS NOT NULL")
            .group_by("__key")
        )
    else:
        outer = (
            exp.select(
                "__key",
                "COUNT(*) AS __m",
                "SUM(__contrib) AS __sum",
                "COUNT(*) - COUNT(__contrib) AS __nulls",
            )
            .from_(sub)
            .group_by("__key")
        )
    return _attach(outer, with_).sql(mq.dialect)


@dataclass
class ProbeLayout:
    """What each extra column in an unfiltered probe means."""

    predicate_columns: list[str]
    join_columns: dict[str, JoinInfo]
    evidence_columns: dict[str, str]


def _match_flag(join: JoinInfo) -> exp.Expression | None:
    if join.on is None:
        return None
    for col in join.on.find_all(exp.Column):
        if col.table == join.alias:
            return exp.Not(this=exp.Is(this=col.copy(), expression=exp.Null()))
    return None


def unfiltered_probe(mq: MetricQuery, key: str, keys: Iterable[object]) -> tuple[str, ProbeLayout]:
    """Rows for the given keys before the WHERE clause, with each filter as its own column.

    Inner joins become left joins with a matched flag, so a key that a join dropped
    still shows up and the flag says why.
    """
    inner, with_ = _strip(mq.tree)
    inner.set("where", None)
    key_expr = mq.key_expression(key)

    join_columns: dict[str, JoinInfo] = {}
    projections: list[exp.Expression] = [
        exp.alias_(key_expr.copy(), "__key"),
        exp.alias_(mq.contribution(), "__contrib"),
    ]
    joins = inner.args.get("joins") or []
    for info, join in zip(mq.joins, joins):
        if info.kind != "inner":
            continue
        flag = _match_flag(info)
        if flag is None:
            continue
        join.set("side", "LEFT")
        join.set("kind", None)
        name = f"__j{info.index}"
        join_columns[name] = info
        projections.append(exp.alias_(flag, name))

    predicate_columns = []
    for i, pred in enumerate(mq.predicates):
        name = f"__p{i}"
        predicate_columns.append(name)
        projections.append(exp.alias_(pred.copy(), name))

    evidence_columns: dict[str, str] = {}
    seen: set[str] = set()
    for pred in mq.predicates:
        for col in pred.find_all(exp.Column):
            label = col.sql(mq.dialect)
            if label in seen:
                continue
            seen.add(label)
            name = f"__e{len(evidence_columns)}"
            evidence_columns[name] = label
            projections.append(exp.alias_(col.copy(), name))

    inner.set("expressions", projections)
    cond = _in_keys(key_expr, keys)
    if cond is not None:
        inner = inner.where(cond)
    return _attach(inner, with_).sql(mq.dialect), ProbeLayout(predicate_columns, join_columns, evidence_columns)


def _bare_source(mq: MetricQuery) -> exp.Expression:
    source = mq.source.copy()
    if isinstance(source, exp.Table):
        source.set("alias", None)
        return exp.select("*").from_(source)
    if isinstance(source, exp.Subquery):
        return source.this.copy()
    return exp.select("*").from_(source)


def source_counts(mq: MetricQuery, key: str, keys: Iterable[object], distinct: bool) -> str:
    """Rows per key in the FROM source alone, with no joins and no filters.

    With distinct=True, exact copy rows are counted once. Comparing the two counts
    shows whether the source has duplicate rows.
    """
    _, with_ = _strip(mq.tree)
    base = _bare_source(mq)
    if distinct:
        base = exp.select("*").from_(base.subquery("__s")).distinct()
    key_expr = exp.column(key, table=mq.source_alias)
    query = (
        exp.select(exp.alias_(key_expr.copy(), "__key"), "COUNT(*) AS __n")
        .from_(base.subquery(mq.source_alias))
        .group_by("__key")
    )
    cond = _in_keys(key_expr, keys)
    if cond is not None:
        query = query.where(cond)
    return _attach(query, with_).sql(mq.dialect)


def source_columns(mq: MetricQuery) -> str:
    _, with_ = _strip(mq.tree)
    query = exp.select("*").from_(_bare_source(mq).subquery("__s")).limit(0)
    return _attach(query, with_).sql(mq.dialect)


def distinct_ratio(mq: MetricQuery, column: str) -> str:
    _, with_ = _strip(mq.tree)
    col = exp.column(column)
    query = exp.select(
        exp.alias_(exp.Count(this=exp.Distinct(expressions=[col])), "d"), exp.alias_(exp.Count(this=exp.Star()), "n")
    ).from_(_bare_source(mq).subquery("__s"))
    return _attach(query, with_).sql(mq.dialect)


def join_max_matches(mq: MetricQuery, join: JoinInfo) -> str | None:
    """Largest number of rows the joined table has for one join key value."""
    if join.table is None or join.on is None:
        return None
    cols = [c for c in join.on.find_all(exp.Column) if c.table == join.alias]
    if len(cols) != 1:
        return None
    col_name = cols[0].name
    _, with_ = _strip(mq.tree)
    inner = (
        exp.select(exp.alias_(exp.Count(this=exp.Star()), "n"))
        .from_(exp.to_table(join.table, dialect=mq.dialect))
        .where(exp.Not(this=exp.Is(this=exp.column(col_name), expression=exp.Null())))
        .group_by(exp.column(col_name))
    )
    query = exp.select("MAX(n) AS m").from_(inner.subquery("__g"))
    return _attach(query, with_).sql(mq.dialect)
