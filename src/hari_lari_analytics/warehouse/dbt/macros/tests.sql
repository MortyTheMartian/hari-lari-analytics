{# The checks dbt does not ship: a composite key, a condition on every row, equal totals; and
   dbt's not_null with whole rows, for the sample rows of a failing check. #}

{% test not_null(model, column_name) %}
select * from {{ model }} where {{ column_name }} is null
{% endtest %}

{% test unique_key(model, columns) %}
select {{ columns | join(', ') }}, count(*) as n
from {{ model }}
group by {{ columns | join(', ') }}
having count(*) > 1
{% endtest %}

{% test expression(model, expr) %}
select * from {{ model }} where not coalesce(({{ expr }}), false)
{% endtest %}

{% test same_total(model, column, to, to_column) %}
select a.total as total, b.total as other_total
from (select sum({{ column }}) as total from {{ model }}) as a
cross join (select sum({{ to_column }}) as total from {{ to }}) as b
where not coalesce(a.total = b.total, false)
{% endtest %}
