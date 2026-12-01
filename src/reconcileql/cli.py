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


def cmd_diff(args: argparse.Namespace) -> int:
    from reconcileql.explain import explain

    sql_a, label_a = _read_sql(args.query_a)
    sql_b, label_b = _read_sql(args.query_b)
    engine_a = _engine(args.engine, args.db, args.project, args.max_bytes)
    engine_b = _engine(args.engine, args.db_b, args.project, args.max_bytes) if args.db_b else engine_a
    report = explain(sql_a, sql_b, engine_a, engine_b, key=args.key, max_evidence=args.evidence)
    print(_render(report, args.format, label_a, label_b, args.money))
    if args.fail_on_gap and abs(report.gap) > 1e-9:
        return 1
    return 0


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
    _add_engine_args(d)
    d.set_defaults(func=cmd_diff)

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
