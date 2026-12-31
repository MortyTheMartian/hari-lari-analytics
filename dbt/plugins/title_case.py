"""The Python function the staging models call, registered on dbt's DuckDB connection."""

from dbt.adapters.duckdb.plugins import BasePlugin


class Plugin(BasePlugin):
    def configure_connection(self, conn):
        conn.create_function("title_case", str.title, ["VARCHAR"], "VARCHAR")
