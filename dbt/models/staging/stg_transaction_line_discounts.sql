-- The discounts applied to a line; a line can have several.
select
    payment_id,
    line_uuid,
    nullif(trim(discount_name), '') as discount_name
from {{ source('moka', 'transaction_line_discounts') }}
