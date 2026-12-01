import duckdb
import pytest

from reconcileql.engines import DuckDBEngine

SCHEMA = """
CREATE TABLE orders (order_id INT, customer_id INT, status VARCHAR, amount DOUBLE, discount DOUBLE,
                     created_at TIMESTAMP);
INSERT INTO orders VALUES
  (1, 10, 'paid',      100, 5,    TIMESTAMP '2026-03-02 10:00:00'),
  (2, 11, 'paid',      200, NULL, TIMESTAMP '2026-03-15 12:00:00'),
  (3, 12, 'cancelled', 300, 0,    TIMESTAMP '2026-03-20 09:00:00'),
  (4, 13, NULL,        400, 10,   TIMESTAMP '2026-03-31 22:30:00'),
  (5, 99, 'paid',      500, 0,    TIMESTAMP '2026-04-01 02:00:00');
CREATE TABLE customers (customer_id INT, country VARCHAR);
INSERT INTO customers VALUES (10, 'CA'), (11, 'CA'), (12, 'US'), (13, 'US');
CREATE TABLE payments (payment_id INT, order_id INT, paid DOUBLE);
INSERT INTO payments VALUES (1, 1, 50), (2, 1, 50), (3, 2, 200), (4, 3, 300), (5, 4, 400), (6, 5, 500);
CREATE TABLE orders_raw AS SELECT * FROM orders;
INSERT INTO orders_raw SELECT * FROM orders WHERE order_id IN (2, 4);
CREATE TABLE order_items (order_id INT, line_no INT, sku VARCHAR, price DOUBLE, shipping_fee DOUBLE);
INSERT INTO order_items VALUES
  (1, 1, 'A', 60, 7), (1, 2, 'B', 40, 7), (2, 1, 'A', 200, 9), (3, 1, 'C', 100, 4), (3, 2, 'A', 100, 4),
  (3, 3, 'GIFT', 100, 4), (4, 1, 'B', 400, 6), (5, 1, 'A', 500, 8);
CREATE TABLE orders_fees AS SELECT DISTINCT order_id, shipping_fee FROM order_items;
"""


@pytest.fixture
def engine():
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    con.execute(SCHEMA)
    return DuckDBEngine(connection=con)
