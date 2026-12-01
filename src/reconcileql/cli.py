"""Command line entry point."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from reconcileql import __version__
from reconcileql.errors import ReconcileError


def _read_sql(value: str) -> tuple[str, str]:
    path = Path(value)
    if path.suffix == ".sql" or path.exists():
        return path.read_text(), str(path)
    return value, "inline SQL"


def _engine(kind: str, db: str | None, project: str | None, max_bytes: int):
    if kind == "bigquery":
        from reconcileql.engines import BigQueryEngine

        return BigQueryEngine(project=project, max_bytes_billed=max_bytes)
    from reconcileql.engines import DuckDBEngine

    return DuckDBEngine(db or ":memory:", read_only=bool(db))


def _add_engine_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--engine", choices=["duckdb", "bigquery"], default="duckdb")
    p.add_argument("--project", help="BigQuery project")
    p.add_argument("--max-bytes", type=int, default=10 * 1024**3, help="BigQuery byte limit per job (default 10 GiB)")


def _render(report, fmt: str, label_a: str, label_b: str, money: bool) -> str:
    from reconcileql.report import to_json, to_markdown, to_text

    if fmt == "json":
        return to_json(report)
    if fmt == "markdown":
        return to_markdown(report, label_a, label_b, money)
    return to_text(report, label_a, label_b, money)


def _resolve(value: str, manifest: str | None, dialect: str) -> tuple[str, str, str | None]:
    """A query argument is a .sql file, a SQL string, or metric:NAME from a dbt manifest."""
    if value.startswith("metric:"):
        from reconcileql.dbt import metric_sql

        if not manifest:
            raise ReconcileError("metric:NAME needs --manifest path/to/manifest.json")
        m = metric_sql(manifest, value.split(":", 1)[1], dialect)
        return m.sql, f"dbt metric {m.name}", m.key
    sql, label = _read_sql(value)
    return sql, label, None


def cmd_diff(args: argparse.Namespace) -> int:
    from reconcileql.explain import explain

    engine_a = _engine(args.engine, args.db, args.project, args.max_bytes)
    engine_b = _engine(args.engine, args.db_b, args.project, args.max_bytes) if args.db_b else engine_a
    sql_a, label_a, key_a = _resolve(args.query_a, args.manifest, engine_a.dialect)
    sql_b, label_b, key_b = _resolve(args.query_b, args.manifest, engine_b.dialect)
    key = args.key or key_a or key_b
    report = explain(sql_a, sql_b, engine_a, engine_b, key=key, max_evidence=args.evidence)
    print(_render(report, args.format, label_a, label_b, args.money))
    if args.fail_on_gap and abs(report.gap) > 1e-9:
        return 1
    return 0


def cmd_guard(args: argparse.Namespace) -> int:
    from reconcileql.guard import guard_markdown, guard_text, load_config, run_guard

    base = _engine(args.engine, args.base, args.project, args.max_bytes)
    head = _engine(args.engine, args.head, args.project, args.max_bytes)
    checks = load_config(args.config, base.dialect)
    result = run_guard(checks, base, head)
    markdown = guard_markdown(result)
    print(markdown if args.format == "markdown" else guard_text(result))
    for target in (args.summary, args.comment_file):
        if target:
            with open(target, "a", encoding="utf-8") as fh:
                fh.write(markdown + "\n")
    return 0 if result.passed else 1


def cmd_demo(args: argparse.Namespace) -> int:
    from reconcileql.demo import build

    path = build(args.db, seed=args.seed, orders=args.orders)
    print(f"Wrote {path} with {args.orders:,} orders (seed {args.seed}).")
    print("Try")
    print(f"  reconcileql diff examples/finance_revenue.sql examples/dashboard_revenue.sql --db {path} --money")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="reconcileql", description="Find out why two SQL queries give different numbers."
    )
    parser.add_argument("--version", action="version", version=f"reconcileql {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    d = sub.add_parser("diff", help="explain why query B gives a different number than query A")
    d.add_argument("query_a", help="a .sql file or a SQL string")
    d.add_argument("query_b", help="a .sql file or a SQL string")
    d.add_argument("--db", help="DuckDB file for both queries, or for query A when --db-b is given")
    d.add_argument("--db-b", help="DuckDB file for query B, to compare two databases")
    d.add_argument("--key", help="the column that identifies one entity, such as order_id")
    d.add_argument("--format", choices=["text", "markdown", "json"], default="text")
    d.add_argument("--money", action="store_true", help="print values as dollars")
    d.add_argument("--evidence", type=int, default=3, help="example rows per cause (default 3)")
    d.add_argument("--fail-on-gap", action="store_true", help="exit 1 when the numbers differ")
    d.add_argument("--manifest", help="dbt manifest.json, to use metric:NAME as a query")
    _add_engine_args(d)
    d.set_defaults(func=cmd_diff)

    g = sub.add_parser("guard", help="fail when a key metric moves between two databases, and explain it")
    g.add_argument("--config", required=True, help="YAML file with the metrics to check")
    g.add_argument("--base", help="DuckDB file built from the base branch")
    g.add_argument("--head", help="DuckDB file built from the pull request")
    g.add_argument("--format", choices=["text", "markdown"], default="text")
    g.add_argument("--summary", help="append the markdown report to this file, such as $GITHUB_STEP_SUMMARY")
    g.add_argument("--comment-file", help="also write the markdown report here, for a PR comment step")
    _add_engine_args(g)
    g.set_defaults(func=cmd_guard)

    m = sub.add_parser("demo", help="create the seeded demo DuckDB database")
    m.add_argument("--db", default="demo.duckdb")
    m.add_argument("--seed", type=int, default=7)
    m.add_argument("--orders", type=int, default=6000)
    m.set_defaults(func=cmd_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ReconcileError as err:
        print(f"reconcileql error. {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
