-- One row per order that was not cancelled, now with how it was paid.
select
    o.order_id,
    o.customer_id,
    o.amount,
    o.created_at,
    p.payment_id
from {{ source('shop', 'orders') }} as o
left join {{ source('shop', 'payments') }} as p
    on p.order_id = o.order_id
where coalesce(o.status, 'unknown') <> 'cancelled'
