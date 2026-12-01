"""dbt metric resolution, against a manifest trimmed from a real `dbt parse` of examples/shop_dbt."""

import json
from pathlib import Path

import duckdb
import pytest

from reconcileql import explain
from reconcileql.dbt import metric_sql
from reconcileql.engines import DuckDBEngine
from reconcileql.errors import ReconcileError

MANIFEST = Path(__file__).parent / "fixtures" / "manifest.json"


def test_simple_metric():
    m = metric_sql(MANIFEST, "revenue")
    assert m.sql == "SELECT SUM(amount) AS revenue FROM main.fct_orders"
    assert m.key == "order_id"


def test_metric_filter_is_rendered():
    m = metric_sql(MANIFEST, "march_revenue")
    assert "DATE_TRUNC('DAY', created_at) >= '2026-03-01'" in m.sql
    assert "{{" not in m.sql


def test_metric_filter_in_bigquery_dialect():
    m = metric_sql(MANIFEST, "march_revenue", dialect="bigquery")
    assert "TIMESTAMP_TRUNC(created_at, DAY)" in m.sql or "DATE_TRUNC(created_at, DAY)" in m.sql


def test_unknown_metric():
    with pytest.raises(ReconcileError, match="no metric named"):
        metric_sql(MANIFEST, "profit")


def test_unsupported_agg():
    data = json.loads(MANIFEST.read_text())
    for sm in data["semantic_models"].values():
        sm["measures"][0]["agg"] = "average"
    with pytest.raises(ReconcileError, match="cannot be split by key"):
        metric_sql(data, "revenue")


def test_query_against_certified_metric():
    con = duckdb.connect()
    con.execute(
        "CREATE TABLE fct_orders AS SELECT * FROM (VALUES (1, 100.0, TIMESTAMP '2026-03-01 01:00:00', 'web'), "
        "(2, 50.0, TIMESTAMP '2026-03-02 01:00:00', 'store'), (3, 25.0, TIMESTAMP '2026-03-03 01:00:00', 'web')) "
        "t(order_id, amount, created_at, channel)"
    )
    engine = DuckDBEngine(connection=con)
    m = metric_sql(MANIFEST, "revenue")
    r = explain("SELECT SUM(amount) FROM fct_orders WHERE channel = 'web'", m.sql, engine, key=m.key)
    assert {c.name: c.amount for c in r.causes} == {"filter": 50.0}
