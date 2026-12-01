"""Read a metric query into the parts the explainer needs.

A metric query returns one number from SUM or COUNT over a source, with optional
joins and filters. CTEs and subqueries in FROM are fine.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp

from reconcileql.errors import ReconcileError

# Wrappers that do not change which rows feed the aggregate or how they add up.
_TRANSPARENT = (exp.Alias, exp.Paren, exp.Round, exp.Cast, exp.TryCast, exp.Coalesce)


def arg(node: exp.Expression, name: str):
    """Read a node arg across sqlglot versions (`from` became `from_`, `with` became `with_`)."""
    for key in (name + "_", name):
        if key in node.args:
            return node.args[key]
    return None


def set_arg(node: exp.Expression, name: str, value) -> None:
    for key in (name + "_", name):
        if key in node.arg_types:
            node.set(key, value)
            return
    raise KeyError(name)


def conjuncts(node: exp.Expression | None) -> list[exp.Expression]:
    """Split a WHERE condition on top level AND."""
    if node is None:
        return []
    if isinstance(node, exp.Paren):
        return conjuncts(node.this)
    if isinstance(node, exp.And):
        return conjuncts(node.left) + conjuncts(node.right)
    return [node]


@dataclass
class JoinInfo:
    index: int
    alias: str
    kind: str
    table: str | None
    on: exp.Expression | None

    def describe(self, dialect: str) -> str:
        target = self.table or "a subquery"
        on = f" ON {self.on.sql(dialect)}" if self.on is not None else ""
        return f"{self.kind.upper()} JOIN {target} AS {self.alias}{on}"


@dataclass
class MetricQuery:
    sql: str
    dialect: str
    tree: exp.Select
    agg_kind: str
    agg_arg: exp.Expression | None
    source: exp.Expression
    source_alias: str
    joins: list[JoinInfo] = field(default_factory=list)
    predicates: list[exp.Expression] = field(default_factory=list)

    @property
    def source_name(self) -> str:
        if isinstance(self.source, exp.Table):
            return self.source.name
        return self.source_alias

    def aggregate_sql(self) -> str:
        if self.agg_kind == "count_star":
            return "COUNT(*)"
        assert self.agg_arg is not None
        inner = self.agg_arg.sql(self.dialect)
        return {"sum": f"SUM({inner})", "count": f"COUNT({inner})", "count_distinct": f"COUNT(DISTINCT {inner})"}[
            self.agg_kind
        ]

    def key_expression(self, key: str) -> exp.Expression:
        if self.agg_kind == "count_distinct":
            assert self.agg_arg is not None
            return self.agg_arg.copy()
        return exp.column(key, table=self.source_alias)

    def contribution(self) -> exp.Expression:
        if self.agg_kind in ("count_star", "count_distinct"):
            return exp.Literal.number(1)
        assert self.agg_arg is not None
        if self.agg_kind == "count":
            return exp.Case(
                ifs=[exp.If(this=exp.Is(this=self.agg_arg.copy(), expression=exp.Null()), true=exp.Null())],
                default=exp.Literal.number(1),
            )
        return self.agg_arg.copy()


def _find_aggregate(projection: exp.Expression) -> exp.Expression:
    found = [
        node
        for node in projection.walk()
        if isinstance(node, (exp.Sum, exp.Count, exp.Avg, exp.Min, exp.Max)) and not _inside_subquery(node, projection)
    ]
    if len(found) != 1:
        raise ReconcileError("the query must have exactly one aggregate in its SELECT, such as SUM(amount)")
    agg = found[0]
    if isinstance(agg, (exp.Avg, exp.Min, exp.Max)):
        raise ReconcileError(f"{agg.key.upper()} is not supported yet. Use SUM or COUNT")
    node = agg.parent
    while node is not None and node is not projection.parent:
        if not isinstance(node, _TRANSPARENT):
            raise ReconcileError(
                f"the aggregate is wrapped in {node.key.upper()}, which changes how rows add up. "
                "Only ROUND, CAST and COALESCE are allowed around it"
            )
        node = node.parent
    return agg


def _inside_subquery(node: exp.Expression, stop: exp.Expression) -> bool:
    if node is stop:
        return False
    parent = node.parent
    while parent is not None and parent is not stop:
        if isinstance(parent, (exp.Subquery, exp.Select)):
            return True
        parent = parent.parent
    return False


def _join_kind(join: exp.Join) -> str:
    side = (join.args.get("side") or "").lower()
    kind = (join.args.get("kind") or "").lower()
    if side:
        return side
    if kind in ("cross",):
        return "cross"
    return "inner"


def parse_metric(sql: str, dialect: str = "duckdb") -> MetricQuery:
    try:
        tree = sqlglot.parse_one(sql, read=dialect)
    except sqlglot.errors.ParseError as err:
        raise ReconcileError(f"could not parse the SQL: {err}") from err
    if not isinstance(tree, exp.Select):
        raise ReconcileError("the query must be a single SELECT that returns one number")
    if tree.args.get("group"):
        raise ReconcileError("the query must return one number, so GROUP BY is not supported in the outer query")
    if tree.args.get("having"):
        raise ReconcileError("HAVING is not supported in the outer query")
    if len(tree.expressions) != 1:
        raise ReconcileError("the query must select exactly one column")

    agg = _find_aggregate(tree.expressions[0])
    if isinstance(agg, exp.Sum):
        if isinstance(agg.this, exp.Distinct):
            raise ReconcileError("SUM(DISTINCT ...) is not supported")
        agg_kind, agg_arg = "sum", agg.this
    else:
        inner = agg.this
        if isinstance(inner, exp.Star):
            agg_kind, agg_arg = "count_star", None
        elif isinstance(inner, exp.Distinct):
            if len(inner.expressions) != 1:
                raise ReconcileError("COUNT(DISTINCT ...) must name one column")
            agg_kind, agg_arg = "count_distinct", inner.expressions[0]
        else:
            agg_kind, agg_arg = "count", inner

    from_ = arg(tree, "from")
    if from_ is None:
        raise ReconcileError("the query has no FROM clause")
    source = from_.this
    alias = source.alias_or_name
    if not alias:
        raise ReconcileError("give the subquery in FROM an alias")

    joins = []
    for i, join in enumerate(tree.args.get("joins") or []):
        target = join.this
        joins.append(
            JoinInfo(
                index=i,
                alias=target.alias_or_name,
                kind=_join_kind(join),
                table=target.name if isinstance(target, exp.Table) else None,
                on=join.args.get("on"),
            )
        )

    where = tree.args.get("where")
    predicates = conjuncts(where.this if where is not None else None)
    return MetricQuery(
        sql=sql,
        dialect=dialect,
        tree=tree,
        agg_kind=agg_kind,
        agg_arg=agg_arg,
        source=source,
        source_alias=alias,
        joins=joins,
        predicates=predicates,
    )


def column_names(node: exp.Expression) -> set[str]:
    return {c.name.lower() for c in node.find_all(exp.Column)}


def normalized(node: exp.Expression, dialect: str) -> str:
    """Predicate text with table aliases removed, so `o.status` and `orders.status` compare equal."""
    copy = node.copy()
    for col in copy.find_all(exp.Column):
        col.set("table", None)
    return copy.sql(dialect, normalize=True).lower()
