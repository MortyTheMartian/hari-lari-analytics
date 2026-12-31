-- Line grain: the cleaned sales lines up to the anchor, with the attributes of their order,
-- so that filtered metrics such as "orders with a drink" work on lines too, the calendar
-- event of the day, and the days its adjusted item was added to the menu and first sold (for
-- the new items).
select
    l.*,
    o.items as order_items,
    o.lines as order_lines,
    o.has_food,
    o.has_drink,
    o.has_consignment,
    o.has_discount,
    o.has_modifier,
    c.event_kind,
    c.event_name,
    c.is_holiday,
    c.has_promotion,
    f.added_date as item_added_date,
    f.first_sale_date as item_first_sale_date
from {{ ref('int_sales_lines') }} as l
left join {{ ref('int_order_attributes') }} as o on l.receipt_nr = o.receipt_nr
left join {{ ref('dim_calendar') }} as c on l.sale_date = c.date
left join {{ ref('dim_items') }} as f on l.adjusted_item = f.adjusted_item
