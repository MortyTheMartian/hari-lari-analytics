-- The reason given for a refund payment.
select
    payment_id,
    _row as refund_row,
    nullif(trim(refunded_reason), '') as refund_reason
from {{ source('moka', 'transaction_refunds') }}
