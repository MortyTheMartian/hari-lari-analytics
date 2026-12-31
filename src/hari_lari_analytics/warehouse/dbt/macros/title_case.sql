{# Python's str.title in SQL: every run of letters starts with a capital, the rest is small. #}
{% macro title_case(text) -%}
array_to_string(list_transform(
        regexp_extract_all({{ text }}, '\p{L}+|\P{L}+'), lambda w: upper(w[1]) || lower(w[2:])
    ), '')
{%- endmacro %}
