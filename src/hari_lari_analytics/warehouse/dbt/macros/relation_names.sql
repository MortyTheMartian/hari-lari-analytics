{# ref() and source() without the database name (the name of the DuckDB file), so the compiled
   SQL also runs in memory (warehouse/dbt_engine.py). #}
{% macro ref() %}{{ return(builtins.ref(*varargs, **kwargs).include(database=false)) }}{% endmacro %}

{% macro source() %}{{ return(builtins.source(*varargs).include(database=false)) }}{% endmacro %}
