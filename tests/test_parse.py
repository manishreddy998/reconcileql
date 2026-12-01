import pytest
import sqlglot

from reconcileql.errors import ReconcileError
from reconcileql.parse import normalized, parse_metric


def test_sum_with_join_and_filters():
    mq = parse_metric(
        "SELECT ROUND(SUM(o.amount), 2) AS revenue FROM orders o "
        "JOIN customers c ON c.customer_id = o.customer_id "
        "WHERE o.status <> 'cancelled' AND (c.country = 'CA')"
    )
    assert mq.agg_kind == "sum"
    assert mq.agg_arg.sql() == "o.amount"
    assert mq.source_alias == "o"
    assert mq.source_name == "orders"
    assert [j.kind for j in mq.joins] == ["inner"]
    assert mq.joins[0].table == "customers"
    assert [p.sql() for p in mq.predicates] == ["o.status <> 'cancelled'", "c.country = 'CA'"]


def test_count_forms():
    assert parse_metric("SELECT COUNT(*) FROM orders").agg_kind == "count_star"
    assert parse_metric("SELECT COUNT(coupon) FROM orders").agg_kind == "count"
    mq = parse_metric("SELECT COUNT(DISTINCT order_id) FROM order_items")
    assert mq.agg_kind == "count_distinct"
    assert mq.key_expression("ignored").sql() == "order_id"


def test_cte_source_and_left_join():
    mq = parse_metric(
        "WITH d AS (SELECT DISTINCT * FROM orders_raw) "
        "SELECT SUM(d.amount) FROM d LEFT JOIN payments p ON p.order_id = d.order_id"
    )
    assert mq.source_alias == "d"
    assert mq.joins[0].kind == "left"


@pytest.mark.parametrize(
    "sql, message",
    [
        ("SELECT AVG(amount) FROM orders", "AVG"),
        ("SELECT status, SUM(amount) FROM orders", "exactly one column"),
        ("SELECT SUM(amount) FROM orders GROUP BY status", "GROUP BY"),
        ("SELECT SUM(amount) / 100 FROM orders", "wrapped"),
        ("SELECT SUM(a) + SUM(b) FROM orders", "exactly one aggregate"),
        ("SELECT 1 UNION ALL SELECT 2", "single SELECT"),
    ],
)
def test_unsupported_shapes_say_why(sql, message):
    with pytest.raises(ReconcileError, match=message):
        parse_metric(sql)


def test_normalized_ignores_aliases():
    a = sqlglot.parse_one("o.status = 'x'")
    b = sqlglot.parse_one("orders.STATUS = 'x'")
    assert normalized(a, "duckdb") == normalized(b, "duckdb")


def test_bigquery_dialect():
    mq = parse_metric("SELECT SUM(amount) FROM `proj.shop.orders` WHERE DATE(created_at) >= '2026-01-01'", "bigquery")
    assert mq.source_name == "orders"
    assert mq.dialect == "bigquery"
