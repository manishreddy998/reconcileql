"""BigQuery is tested with a fake client. There are no live BigQuery calls in CI.

The fake client receives the SQL that ReconcileQL wrote in the BigQuery dialect,
checks that it parses as BigQuery, translates it to DuckDB with sqlglot, and runs it
on the same fixture data the DuckDB tests use.
"""

from types import SimpleNamespace

import pytest
import sqlglot

from reconcileql import explain
from reconcileql.engines import BigQueryEngine


class FakeResult:
    def __init__(self, cols, rows):
        self.schema = [SimpleNamespace(name=c) for c in cols]
        self._rows = rows

    def __iter__(self):
        for r in self._rows:
            yield SimpleNamespace(values=lambda r=r: r)


class FakeClient:
    def __init__(self, con):
        self.con = con
        self.calls = []

    def query(self, sql, job_config=None, location=None):
        self.calls.append((sql, job_config, location))
        sqlglot.parse_one(sql, read="bigquery")
        duck = sqlglot.transpile(sql, read="bigquery", write="duckdb")[0]
        cur = self.con.execute(duck)
        cols = [d[0] for d in cur.description]
        return SimpleNamespace(result=lambda: FakeResult(cols, cur.fetchall()))


@pytest.fixture
def bq(engine):
    con = engine.con
    con.execute("CREATE SCHEMA shop")
    for t in ("orders", "payments", "orders_raw", "customers"):
        con.execute(f"CREATE TABLE shop.{t} AS SELECT * FROM main.{t}")
    client = FakeClient(con)
    return BigQueryEngine(client=client, max_bytes_billed=123456, location="US"), client


def max_bytes(job_config):
    if isinstance(job_config, dict):
        return job_config["maximum_bytes_billed"]
    return job_config.maximum_bytes_billed


def test_fanout_and_null_handling_on_bigquery(bq):
    engine, client = bq
    r = explain(
        "SELECT SUM(o.amount) FROM `shop.orders` AS o WHERE o.status IS DISTINCT FROM 'cancelled'",
        "SELECT SUM(o.amount) FROM `shop.orders` AS o JOIN `shop.payments` AS p ON p.order_id = o.order_id "
        "WHERE o.status != 'cancelled'",
        engine,
        key="order_id",
    )
    assert {c.name: round(c.amount, 6) for c in r.causes} == {"null_handling": -400, "join_fanout": 100}
    assert client.calls, "the fake client was never called"
    for _sql, job_config, location in client.calls:
        assert max_bytes(job_config) == 123456
        assert location == "US"
    assert any("`shop.payments`" in sql or "shop.payments" in sql for sql, _, _ in client.calls)


def test_duplicates_with_cte_on_bigquery(bq):
    engine, _ = bq
    r = explain(
        "WITH d AS (SELECT DISTINCT * FROM shop.orders_raw) SELECT SUM(d.amount) FROM d",
        "SELECT SUM(amount) FROM shop.orders_raw",
        engine,
        key="order_id",
    )
    assert {c.name: round(c.amount, 6) for c in r.causes} == {"duplicates": 600}


def test_date_function_is_a_time_window(bq):
    engine, _ = bq
    r = explain(
        "SELECT SUM(amount) FROM shop.orders WHERE created_at < TIMESTAMP '2026-04-01'",
        "SELECT SUM(amount) FROM shop.orders WHERE DATE(created_at) <= DATE '2026-03-30'",
        engine,
        key="order_id",
    )
    assert [c.name for c in r.causes] == ["time_window"]
