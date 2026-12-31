{# The first day of the week of a date; the first weekday comes from project.yml. #}
{% macro week_start(d) -%}
({{ d }}::date - ((isodow({{ d }}) - (select first_weekday from {{ source('run', 'run_context') }}) + 7) % 7)::int)
{%- endmacro %}
