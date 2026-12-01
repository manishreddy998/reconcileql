import pytest

from reconcileql import explain
from reconcileql.errors import ReconcileError


def amounts(report):
    return {c.name: round(c.amount, 6) for c in report.causes}


def test_no_difference(engine):
    r = explain(
        "SELECT SUM(amount) FROM orders WHERE amount > 0",
        "SELECT SUM(o.amount) FROM orders AS o WHERE 0 < o.amount",
        engine,
    )
    assert r.gap == 0
    assert r.causes == []


def test_extra_filter(engine):
    r = explain("SELECT SUM(amount) FROM orders", "SELECT SUM(amount) FROM orders WHERE customer_id <> 99", engine)
    assert amounts(r) == {"filter": -500}
    assert r.unexplained == pytest.approx(0)
    assert r.causes[0].evidence[0].key == 5
    assert r.causes[0].evidence[0].values == {"customer_id": 99}


def test_negated_filter_drops_nulls(engine):
    r = explain(
        "SELECT SUM(amount) FROM orders WHERE status IS DISTINCT FROM 'cancelled'",
        "SELECT SUM(amount) FROM orders WHERE status <> 'cancelled'",
        engine,
    )
    assert amounts(r) == {"null_handling": -400}


def test_filter_and_null_handling_together(engine):
    r = explain("SELECT SUM(amount) FROM orders", "SELECT SUM(amount) FROM orders WHERE status <> 'cancelled'", engine)
    assert amounts(r) == {"null_handling": -400, "filter": -300}


def test_positive_filter_on_null_is_a_filter(engine):
    r = explain("SELECT SUM(amount) FROM orders", "SELECT SUM(amount) FROM orders WHERE status = 'paid'", engine)
    assert amounts(r) == {"filter": -700}


def test_join_fanout(engine):
    r = explain(
        "SELECT SUM(o.amount) FROM orders o",
        "SELECT SUM(o.amount) FROM orders o JOIN payments p ON p.order_id = o.order_id",
        engine,
    )
    assert amounts(r) == {"join_fanout": 100}
    assert "payments has up to 2 rows" in r.causes[0].evidence[0].detail


def test_join_drop(engine):
    r = explain(
        "SELECT SUM(o.amount) FROM orders o",
        "SELECT SUM(o.amount) FROM orders o JOIN customers c ON c.customer_id = o.customer_id",
        engine,
    )
    assert amounts(r) == {"join_drop": -500}


def test_filter_on_joined_table_with_missing_match(engine):
    r = explain(
        "SELECT SUM(o.amount) FROM orders o",
        "SELECT SUM(o.amount) FROM orders o JOIN customers c ON c.customer_id = o.customer_id WHERE c.country = 'CA'",
        engine,
    )
    assert amounts(r) == {"join_drop": -500, "filter": -700}


def test_time_window_boundary(engine):
    r = explain(
        "SELECT SUM(amount) FROM orders WHERE created_at >= '2026-03-01' AND created_at < '2026-04-01'",
        "SELECT SUM(amount) FROM orders WHERE created_at BETWEEN '2026-03-01' AND '2026-03-31'",
        engine,
    )
    assert amounts(r) == {"time_window": -400}


def test_time_zone(engine):
    r = explain(
        "SELECT SUM(amount) FROM orders WHERE created_at >= '2026-03-01' AND created_at < '2026-04-01'",
        "SELECT SUM(amount) FROM orders WHERE CAST(timezone('America/Toronto', created_at AT TIME ZONE 'UTC') AS DATE) "
        "BETWEEN '2026-03-01' AND '2026-03-31'",
        engine,
    )
    assert amounts(r) == {"time_window": 500}


def test_duplicates(engine):
    r = explain(
        "SELECT SUM(d.amount) FROM (SELECT DISTINCT * FROM orders_raw) d", "SELECT SUM(amount) FROM orders_raw", engine
    )
    assert amounts(r) == {"duplicates": 600}
    assert r.key == "order_id"


def test_grain(engine):
    r = explain("SELECT SUM(shipping_fee) FROM orders_fees", "SELECT SUM(shipping_fee) FROM order_items", engine)
    assert amounts(r) == {"grain": 15}


def test_grain_count_distinct(engine):
    r = explain("SELECT COUNT(DISTINCT order_id) FROM order_items", "SELECT COUNT(*) FROM order_items", engine)
    assert amounts(r) == {"grain": 3}


def test_partial_filter_inside_key(engine):
    r = explain(
        "SELECT SUM(price) FROM order_items",
        "SELECT SUM(price) FROM order_items WHERE sku <> 'GIFT'",
        engine,
        key="order_id",
    )
    assert amounts(r) == {"filter": -100}


def test_null_in_expression(engine):
    r = explain(
        "SELECT SUM(amount - COALESCE(discount, 0)) FROM orders",
        "SELECT SUM(amount - discount) FROM orders",
        engine,
    )
    assert amounts(r) == {"null_handling": -200}


def test_count_column_skips_nulls(engine):
    r = explain("SELECT COUNT(*) FROM orders", "SELECT COUNT(discount) FROM orders", engine)
    assert amounts(r) == {"null_handling": -1}


def test_expression(engine):
    r = explain("SELECT SUM(amount) FROM orders", "SELECT SUM(amount * 1.13) FROM orders", engine)
    assert list(amounts(r)) == ["expression"]
    assert r.unexplained == pytest.approx(0)


def test_two_causes_add_up(engine):
    r = explain(
        "SELECT SUM(o.amount) FROM orders o WHERE o.status <> 'cancelled'",
        "SELECT SUM(o.amount) FROM orders o JOIN payments p ON p.order_id = o.order_id",
        engine,
    )
    assert amounts(r) == {"null_handling": 400, "filter": 300, "join_fanout": 100}
    assert r.explained == pytest.approx(r.gap)


def test_missing_rows_across_databases(engine):
    import duckdb

    from reconcileql.engines import DuckDBEngine

    con = duckdb.connect()
    con.execute("CREATE TABLE orders AS SELECT * FROM (VALUES (1, 100.0), (2, 200.0)) t(order_id, amount)")
    other = DuckDBEngine(connection=con)
    r = explain("SELECT SUM(amount) FROM orders", "SELECT SUM(amount) FROM orders", engine, other)
    assert amounts(r) == {"missing_rows": -1200}


def test_key_must_match_count_distinct(engine):
    with pytest.raises(ReconcileError, match="key must be order_id"):
        explain("SELECT COUNT(DISTINCT order_id) FROM orders", "SELECT COUNT(*) FROM orders", engine, key="customer_id")


def test_report_dict_is_plain(engine):
    import json

    r = explain("SELECT SUM(amount) FROM orders", "SELECT SUM(amount) FROM orders WHERE customer_id <> 99", engine)
    data = json.loads(json.dumps(r.to_dict(), default=str))
    assert data["causes"][0]["cause"] == "filter"
    assert data["gap"] == -500
