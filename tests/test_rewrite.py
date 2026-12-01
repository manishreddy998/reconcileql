import duckdb
import pytest

from reconcileql.engines import DuckDBEngine, scalar
from reconcileql.parse import parse_metric
from reconcileql.rewrite import (
    distinct_ratio,
    join_max_matches,
    keyed_totals,
    source_columns,
    source_counts,
    unfiltered_probe,
)


@pytest.fixture
def engine():
    con = duckdb.connect()
    con.execute("CREATE TABLE orders (order_id INT, status VARCHAR, amount DOUBLE)")
    con.execute("INSERT INTO orders VALUES (1, 'paid', 10), (2, NULL, 20), (3, 'cancelled', 30), (3, 'cancelled', 30)")
    con.execute("CREATE TABLE payments (order_id INT, paid DOUBLE)")
    con.execute("INSERT INTO payments VALUES (1, 5), (1, 5), (2, 20)")
    return DuckDBEngine(connection=con)


def as_dict(engine, sql):
    cols, rows = engine.query(sql)
    return {r[0]: dict(zip(cols, r)) for r in rows}


def test_keyed_totals_sum(engine):
    mq = parse_metric("SELECT SUM(o.amount) FROM orders o JOIN payments p ON p.order_id = o.order_id")
    rows = as_dict(engine, keyed_totals(mq, "order_id"))
    assert rows[1]["__m"] == 2 and rows[1]["__sum"] == 20
    assert rows[2]["__m"] == 1
    assert 3 not in rows


def test_keyed_totals_count_column_marks_nulls(engine):
    mq = parse_metric("SELECT COUNT(status) FROM orders")
    rows = as_dict(engine, keyed_totals(mq, "order_id"))
    assert rows[2]["__nulls"] == 1 and rows[2]["__sum"] is None


def test_keyed_totals_count_distinct(engine):
    mq = parse_metric("SELECT COUNT(DISTINCT order_id) FROM orders")
    rows = as_dict(engine, keyed_totals(mq, "order_id"))
    assert rows[3]["__m"] == 1


def test_unfiltered_probe_flags(engine):
    mq = parse_metric(
        "SELECT SUM(o.amount) FROM orders o JOIN payments p ON p.order_id = o.order_id WHERE o.status <> 'cancelled'"
    )
    sql, layout = unfiltered_probe(mq, "order_id", [2, 3])
    cols, rows = engine.query(sql)
    rows = [dict(zip(cols, r)) for r in rows]
    by_key = {}
    for r in rows:
        by_key.setdefault(r["__key"], []).append(r)
    assert by_key[2][0]["__p0"] is None
    assert by_key[3][0]["__p0"] is False or by_key[3][0]["__j0"] is False
    assert all(r["__j0"] is False for r in by_key[3])
    assert layout.evidence_columns == {"__e0": "o.status"}


def test_source_counts_find_copies(engine):
    mq = parse_metric("SELECT SUM(amount) FROM orders")
    raw = dict(engine.query(source_counts(mq, "order_id", [3], distinct=False))[1])
    dist = dict(engine.query(source_counts(mq, "order_id", [3], distinct=True))[1])
    assert raw[3] == 2 and dist[3] == 1


def test_helpers(engine):
    mq = parse_metric("SELECT SUM(o.amount) FROM orders o JOIN payments p ON p.order_id = o.order_id")
    cols, _ = engine.query(source_columns(mq))
    assert cols == ["order_id", "status", "amount"]
    assert engine.query(distinct_ratio(mq, "order_id"))[1][0] == (3, 4)
    assert scalar(engine, join_max_matches(mq, mq.joins[0])) == 2
