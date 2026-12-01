-- March 2026 revenue as finance reports it.
-- Every order that was not cancelled, by UTC timestamp, one row per order.
SELECT ROUND(SUM(o.amount), 2) AS revenue
FROM orders AS o
WHERE COALESCE(o.status, 'unknown') <> 'cancelled'
  AND o.created_at >= '2026-03-01'
  AND o.created_at < '2026-04-01'
