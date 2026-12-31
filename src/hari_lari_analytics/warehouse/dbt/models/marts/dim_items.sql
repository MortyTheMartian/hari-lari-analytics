-- Every adjusted item: today's live catalog plus the deleted or renamed items that still
-- appear in sales, with the first and last sale and whether it is live today. The category
-- is the one of its latest sale, or today's catalog category if it was never sold.
--
-- `added_date` is the day the item was put in Moka: the oldest catalog record of its name or of
-- anything sold as it, deleted records included, so an item that was renamed or created again
-- keeps its first day. It is never after the first sale (an alias can be older than its
-- record), and NULL when neither is known.
with sold as (
    select
        adjusted_item,
        arg_max(adjusted_category, last_sale_ts) as adjusted_category,
        min(first_sale_date) as first_sale_date,
        max(last_sale_date) as last_sale_date
    from {{ ref('int_item_lifecycle') }}
    group by adjusted_item
),

live as (
    select item_name as adjusted_item, first(category_name order by item_row) as category_name
    from {{ ref('stg_items') }}
    where not is_deleted
    group by item_name
),

records as (
    select item_name as adjusted_item, created_at from {{ ref('stg_items') }}
    union all
    select r.adjusted_item, c.created_at
    from {{ ref('int_item_resolution') }} as r
    inner join {{ ref('stg_items') }} as c on r.item_id = c.item_id
),

added as (
    select adjusted_item, min(created_at)::date as created_date
    from records
    group by adjusted_item
),

items as (
    select
        coalesce(s.adjusted_item, lv.adjusted_item) as adjusted_item,
        coalesce(s.adjusted_category, lv.category_name, 'Uncategorized') as adjusted_category,
        lv.adjusted_item is not null as is_live,
        s.first_sale_date,
        s.last_sale_date
    from sold as s
    full join live as lv on s.adjusted_item = lv.adjusted_item
)

select
    i.adjusted_item,
    i.adjusted_category,
    coalesce(g.category_group_level_1, 'unmapped') as category_group_level_1,
    nullif(g.category_group_level_2, '') as category_group_level_2,
    i.is_live,
    least(a.created_date, i.first_sale_date) as added_date,
    i.first_sale_date,
    i.last_sale_date
from items as i
left join added as a on i.adjusted_item = a.adjusted_item
left join {{ source('config', 'category_groups') }} as g on i.adjusted_category = g.category
