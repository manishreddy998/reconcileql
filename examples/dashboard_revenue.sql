-- March 2026 revenue on the sales dashboard.
-- Joins payments to show only paid orders.
SELECT ROUND(SUM(o.amount), 2) AS revenue
FROM orders AS o
JOIN payments AS p ON p.order_id = o.order_id
WHERE o.status <> 'cancelled'
  AND o.created_at BETWEEN '2026-03-01' AND '2026-03-31'
