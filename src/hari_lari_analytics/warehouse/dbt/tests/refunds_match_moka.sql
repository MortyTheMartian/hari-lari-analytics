{{ config(severity='warn', meta={'message': 'refunds whose line amounts differ from the refund amount Moka reports (a partial refund?); the line amounts are used'}) }}
-- A test of its own: it compares a staging model with a later one, so dbt has to see both refs.
select t.receipt_nr, t.refund_amount
from {{ ref('stg_transactions') }} as t
where t.is_refund and coalesce(t.refund_amount, 0) <> (
    select coalesce(sum(l.refunds), 0)
    from {{ ref('int_signed_lines') }} as l
    where l.payment_id = t.payment_id
)
