"""The inputs of the models: the run tables and the config files, and the in-memory build.

The run tables of one extraction run become `raw_<table>` tables and the config CSV files
`seed_<name>` tables, both with the declared columns cast to fixed types, so an empty table or a
column that is NULL on every row still has the type the models expect. `run_context` holds the
anchor, the first day of the week (from project.yml), which the macro `week_start` reads, and
the time of the extraction. The models on top of them are the dbt project in `dbt/`
(`dbt_engine.py`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import duckdb
import pandas as pd
import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

from hari_lari_analytics.core.config import DEFAULT as DEFAULT_CONFIG
from hari_lari_analytics.core.config import local_config
from hari_lari_analytics.core.project import Project, project
from hari_lari_analytics.warehouse.checks import CheckReport, check
from hari_lari_analytics.warehouse.dbt_engine import build_in_memory
from hari_lari_analytics.warehouse.inputs import (
    ApiRun,
    InputError,
    load_aliases,
    load_calendar_events,
    load_category_groups,
    load_google_rating,
    load_run,
)


@dataclass(frozen=True)
class Source:
    """The columns the models read from a run table or seed, as DuckDB types."""

    columns: dict[str, str]
    optional: dict[str, str] = field(default_factory=dict)  # NULL when the column is missing
    required: bool = True  # False: a missing or empty table gives an empty view
    source: str = ""  # the source that lands the table (sources.yml); none for a seed


SOURCES_FILE = Path(__file__).with_name("sources.yml")
SOURCE_TYPES = {"varchar", "bigint", "integer", "double", "boolean", "date", "timestamp"}


class _SourceSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    columns: dict[str, str]
    optional: dict[str, str] = {}
    required: bool = True


def load_sources(path: Path = SOURCES_FILE) -> dict[str, Source]:
    """The run tables of `sources.yml`, by table name; an unknown key or column type fails,
    naming the table, and so does a table name used by two sources."""
    raw = yaml.safe_load(path.read_text()) or {}
    sources: dict[str, Source] = {}
    for source, entries in raw.items():
        if not isinstance(entries, dict):
            raise ValueError(f"{path.name}: {source}: expected a mapping of table names")
        for name, entry in entries.items():
            if name in sources:
                raise ValueError(
                    f"{path.name}: {name} is a table of both {sources[name].source} and {source}"
                )
            sources[name] = _source(f"{path.name}: {name}", entry, source)
    return sources


def _source(where: str, entry: object, source: str) -> Source:
    try:
        spec = _SourceSpec.model_validate(entry)
    except ValidationError as error:
        problem = error.errors()[0]
        field_name = ".".join(str(p) for p in problem["loc"])
        raise ValueError(f"{where}: {field_name}: {problem['msg']}") from None
    types = {**spec.columns, **spec.optional}
    unknown = sorted({t for t in types.values() if t not in SOURCE_TYPES})
    if unknown:
        raise ValueError(f"{where}: unknown column type(s) {', '.join(unknown)}")
    return Source(spec.columns, spec.optional, spec.required, source)


RAW_SOURCES = load_sources()


def source_tables(source: str) -> dict[str, Source]:
    """The run tables one source lands."""
    return {name: spec for name, spec in RAW_SOURCES.items() if spec.source == source}


def source_names() -> list[str]:
    return sorted({spec.source for spec in RAW_SOURCES.values()})


SEED_SOURCES = {
    "item_aliases": Source(
        {"sales_item": "varchar", "adjusted_item": "varchar", "adjusted_category": "varchar"},
        required=False,
    ),
    "category_groups": Source(
        {
            "category": "varchar",
            "category_group_level_1": "varchar",
            "category_group_level_2": "varchar",
        },
        optional={"category_id": "varchar"},
        required=False,
    ),
    "calendar_events": Source(
        {"date_from": "date", "date_to": "date", "kind": "varchar", "name": "varchar"},
        required=False,
    ),
    "google_rating": Source(
        {"date": "date", "rating": "double", "reviews": "bigint"},
        required=False,
    ),
}


SEED_FILES = {
    "item_aliases": ("item_aliases.csv", load_aliases),
    "category_groups": ("category_group.csv", load_category_groups),
    "calendar_events": ("calendar_events.csv", load_calendar_events),
}
# read when it is there: a config location without it is complete
OPTIONAL_SEED_FILES = {
    "google_rating": ("google_rating.csv", load_google_rating),
}


@dataclass(frozen=True)
class Seeds:
    """The validated config files (see `inputs.py`), as DataFrames."""

    item_aliases: pd.DataFrame
    category_groups: pd.DataFrame
    calendar_events: pd.DataFrame | None = None
    google_rating: pd.DataFrame | None = None

    @classmethod
    def from_dir(cls, config_dir: Path) -> Seeds:
        files = {**SEED_FILES, **OPTIONAL_SEED_FILES}
        return cls(**{name: load(config_dir / file) for name, (file, load) in files.items()})

    @classmethod
    def load(cls, location: str | Path) -> Seeds:
        """The seeds of a config location (`core/config.py`): a folder or gs://; every file of
        `SEED_FILES` is required."""
        with local_config(location, [file for file, _ in SEED_FILES.values()]) as folder:
            return cls.from_dir(folder)


def connect(
    tables: dict[str, pd.DataFrame],
    seeds: Seeds,
    anchor: date | None = None,
    settings: Project | None = None,
    extracted_at: datetime | None = None,
) -> duckdb.DuckDBPyConnection:
    """Register the run tables and seeds in memory and build every model on them.

    The models end on `anchor` (default: the day of the last payment); later sales are left out.
    The weeks start on the `first_weekday` of `settings` (default: project.yml). `extracted_at`
    is when the run was extracted, the time of the snapshots (stock levels) in local clock time.
    """
    con = duckdb.connect()
    write_inputs(con, tables, seeds)
    if anchor is None:
        anchor = con.execute("select max(created_at)::date from raw_transactions").fetchall()[0][0]
    write_context(con, anchor, settings, extracted_at)
    build_in_memory(con)
    return con


def write_inputs(
    con: duckdb.DuckDBPyConnection, tables: dict[str, pd.DataFrame], seeds: Seeds
) -> None:
    """Write the raw_ and seed_ tables, the sources of the dbt project."""
    for name, source in RAW_SOURCES.items():
        _register(con, f"raw_{name}", tables.get(name), source)
    for name, source in SEED_SOURCES.items():
        _register(con, f"seed_{name}", getattr(seeds, name), source)


def write_context(
    con: duckdb.DuckDBPyConnection,
    anchor: date,
    settings: Project | None = None,
    extracted_at: datetime | None = None,
) -> None:
    """Write run_context, the table the models read the anchor and the first weekday from."""
    con.execute(
        "create table run_context as select ?::date as anchor, ?::int as first_weekday, "
        "?::timestamp as extracted_at",
        [anchor, (settings or project()).first_isoweekday, extracted_at],
    )


@dataclass
class RunDb:
    """The models of one run, and the warnings of its data checks."""

    run: ApiRun
    con: duckdb.DuckDBPyConnection
    checks: CheckReport


def open_run(
    location: str | Path, config: str | Path = DEFAULT_CONFIG, anchor: date | None = None
) -> RunDb:
    """Load the latest run in `location` (local or gs://), build the models and check them.

    `config` is the config location (a folder or gs://). A failing data check of severity error
    raises `DataCheckError`.
    """
    run = load_run(location, RAW_SOURCES)
    con = connect(run.tables, Seeds.load(config), anchor, extracted_at=run_time(run))
    return RunDb(run, con, check(con))


def run_time(run: ApiRun) -> datetime | None:
    """When the run was extracted, in local clock time, from its manifest (`run_at` in a
    manifest from before the landing zone)."""
    value = run.manifest.get("started_at") or run.manifest.get("run_at")
    return datetime.fromisoformat(value).replace(tzinfo=None) if value else None


def _register(
    con: duckdb.DuckDBPyConnection, name: str, df: pd.DataFrame | None, source: Source
) -> None:
    if df is not None and len(df.columns) == 0:
        df = None  # an empty table can come back from Parquet without any columns
    if df is None:
        if source.required:
            raise InputError(f"The run has no table {name.removeprefix('raw_')}")
        nulls = [f'null::{t} as "{c}"' for c, t in {**source.columns, **source.optional}.items()]
        select = ", ".join([*nulls, "0::bigint as _row"])
        con.execute(f"create table {name} as select {select} where false")
        return
    missing = [c for c in source.columns if c not in df.columns]
    if missing:
        raise InputError(f"{name}: missing column(s) {', '.join(missing)}")
    con.register(f"_df_{name}", df.assign(_row=range(len(df))))
    select = [
        f'cast("{c}" as {t}) as "{c}"' if c in df.columns else f'null::{t} as "{c}"'
        for c, t in {**source.columns, **source.optional}.items()
    ]
    # a table, not a view: every model query would otherwise scan the DataFrame again
    con.execute(f"create table {name} as select {', '.join(select)}, _row from _df_{name}")
    con.unregister(f"_df_{name}")
