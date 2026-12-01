-- One row per order that was not cancelled.
select
    o.order_id,
    o.customer_id,
    o.amount,
    o.created_at
from {{ source('shop', 'orders') }} as o
where coalesce(o.status, 'unknown') <> 'cancelled'
