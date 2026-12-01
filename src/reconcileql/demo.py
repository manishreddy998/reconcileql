"""A seeded shop database for the demo and the benchmark.

Every random choice comes from one seeded generator, so the same seed always gives
the same rows and the same numbers.
"""

from __future__ import annotations

import csv
import random
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import duckdb

STATUSES = ["paid"] * 80 + ["refunded"] * 6 + ["cancelled"] * 10 + [None] * 4
COUNTRIES = ["CA", "US", "UK", "IN"]
SKUS = ["SKU-100", "SKU-200", "SKU-300", "SKU-400", "GIFT-CARD"]


def _load(con: duckdb.DuckDBPyConnection, table: str, rows: list[tuple]) -> None:
    """Bulk load rows through a temporary CSV file. Much faster than executemany."""
    with tempfile.NamedTemporaryFile("w", suffix=".csv", newline="", delete=False) as fh:
        writer = csv.writer(fh)
        for row in rows:
            writer.writerow(["" if v is None else v for v in row])
        name = fh.name
    cols = con.execute(
        "SELECT column_name, data_type FROM duckdb_columns() WHERE table_name = ? ORDER BY column_index", [table]
    ).fetchall()
    spec = ", ".join(f"'{c}': '{t}'" for c, t in cols)
    try:
        con.execute(
            f"INSERT INTO {table} SELECT * FROM read_csv('{name}', header = false, nullstr = '', "
            f"auto_detect = false, columns = {{{spec}}})"
        )
    finally:
        Path(name).unlink()


def build(path: str | Path = "demo.duckdb", seed: int = 7, orders: int = 6000) -> Path:
    """Create the demo database at `path`, replacing it if it exists."""
    path = Path(path)
    if path.exists():
        path.unlink()
    rng = random.Random(seed)
    con = duckdb.connect(str(path))
    con.execute("SET TimeZone = 'UTC'")

    n_customers = max(50, orders // 4)
    customers = [
        (i, rng.choice(COUNTRIES), datetime(2025, 1, 1) + timedelta(days=rng.randint(0, 400)))
        for i in range(1, n_customers + 1)
    ]

    start = datetime(2026, 2, 1)
    span = (datetime(2026, 5, 1) - start).total_seconds()
    order_rows = []
    item_rows = []
    payment_rows = []
    payment_id = 1
    for order_id in range(1, orders + 1):
        # About 1% of orders point at a customer that is not in the customers table.
        customer_id = rng.randint(1, n_customers) if rng.random() > 0.01 else n_customers + rng.randint(1, 500)
        created = start + timedelta(seconds=rng.randint(0, int(span)))
        # Put more orders near midnight on month ends, where date bugs show up.
        if rng.random() < 0.03:
            month_end = rng.choice([datetime(2026, 3, 1), datetime(2026, 4, 1)])
            created = month_end + timedelta(minutes=rng.randint(-300, 300))
        status = rng.choice(STATUSES)
        lines = rng.choices([1, 2, 3, 4], weights=[45, 30, 15, 10])[0]
        shipping = round(rng.choice([0, 4.99, 9.99, 14.99]), 2)
        amount = 0.0
        for line_no in range(1, lines + 1):
            sku = rng.choice(SKUS)
            qty = rng.randint(1, 3)
            price = round(rng.uniform(5, 180), 2)
            amount += qty * price
            item_rows.append((order_id, line_no, sku, qty, price, shipping))
        amount = round(amount, 2)
        discount = round(rng.uniform(1, 20), 2) if rng.random() < 0.5 else None
        if rng.random() < 0.15 and discount is not None:
            discount = 0.0
        channel = rng.choice(["web", "web", "app", "store"])
        order_rows.append((order_id, customer_id, status, amount, discount, shipping, created, channel))
        # About 8% of orders are paid in two parts.
        if rng.random() < 0.08:
            first = round(amount * rng.uniform(0.3, 0.7), 2)
            payment_rows.append((payment_id, order_id, first))
            payment_rows.append((payment_id + 1, order_id, round(amount - first, 2)))
            payment_id += 2
        else:
            payment_rows.append((payment_id, order_id, amount))
            payment_id += 1

    con.execute("CREATE TABLE customers (customer_id INTEGER, country VARCHAR, created_at TIMESTAMP)")
    _load(con, "customers", customers)
    con.execute(
        "CREATE TABLE orders (order_id INTEGER, customer_id INTEGER, status VARCHAR, amount DOUBLE, "
        "discount DOUBLE, shipping_fee DOUBLE, created_at TIMESTAMP, channel VARCHAR)"
    )
    _load(con, "orders", order_rows)
    con.execute(
        "CREATE TABLE order_items (order_id INTEGER, line_no INTEGER, sku VARCHAR, qty INTEGER, "
        "price DOUBLE, shipping_fee DOUBLE)"
    )
    _load(con, "order_items", item_rows)
    con.execute("CREATE TABLE payments (payment_id INTEGER, order_id INTEGER, amount DOUBLE)")
    _load(con, "payments", payment_rows)
    # A raw copy of orders where a retried load wrote about 2% of rows twice.
    dupes = [r for r in order_rows if rng.random() < 0.02]
    con.execute("CREATE TABLE orders_raw AS SELECT * FROM orders")
    _load(con, "orders_raw", dupes)
    con.close()
    return path
