"""The dbt project in `dbt/`: the models of the warehouse and their data tests.

It is used in two ways, with the same SQL:

- `build_file` lets dbt build and test the models in a DuckDB file that already holds the raw_
  and seed_ tables and run_context. The stored warehouse is built this way.
- `build_in_memory` runs the SQL dbt compiled on an open connection, without starting dbt. A
  report with another anchor and the tests build this way, in a fraction of a second.

dbt compiles the project once (`compiled`) and the result is kept in a cache folder
(`HARI_LARI_DBT_CACHE`, default `~/.cache/hari-lari/dbt`) under a hash of the project, this
file and the versions of dbt and DuckDB. The Docker image has it built in.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from functools import cache
from graphlib import TopologicalSorter
from importlib.metadata import version
from pathlib import Path

import duckdb

from hari_lari_analytics.warehouse.checks import Check, CheckReport, CheckResult, result_of
from hari_lari_analytics.warehouse.model_specs import PROJECT, ModelSpec, default_models

CACHE_VAR = "HARI_LARI_DBT_CACHE"
DATABASE_VAR = "HARI_LARI_WAREHOUSE"  # read by dbt/profiles.yml


class DbtError(RuntimeError):
    """dbt could not parse, build or test the project; the message names the model or test."""


@dataclass(frozen=True)
class Model:
    name: str
    sql: str
    reads: list[str]  # the models and the raw_, seed_ and run_context tables


@dataclass(frozen=True)
class Compiled:
    """The compiled project: the models in build order, the checks by dbt's id of the test."""

    models: list[Model]
    checks: dict[str, Check]


# --- running the models -------------------------------------------------------------------------


def build_in_memory(con: duckdb.DuckDBPyConnection) -> None:
    """Build every model as a table on the raw_ and seed_ tables and run_context in `con`."""
    for model in compiled().models:
        con.execute(f"create or replace table {model.name} as {model.sql}")


def build_file(database: Path) -> CheckReport:
    """Let dbt build and test the models in the DuckDB file `database`, which nothing else may
    have open. A failing test is in the report; a model or test that breaks raises `DbtError`.

    `run` and `test` instead of `build`: `build` skips the models behind a failing test, and the
    alert should name every check that fails.
    """
    with tempfile.TemporaryDirectory() as tmp:
        manifest = _dbt(["parse"], database, Path(tmp))
        _dbt(["run"], database, Path(tmp), manifest)
        tests = _dbt(["test"], database, Path(tmp), manifest)
    failed = {r.node.unique_id for r in tests.results if str(r.status) != "pass"}
    checks = compiled().checks
    if {r.node.unique_id for r in tests.results} != set(checks):
        raise DbtError("dbt ran other tests than the compiled project has")
    with duckdb.connect(str(database), read_only=True) as con:
        return CheckReport([
            result_of(con, check) if test in failed else CheckResult(check, 0, [])
            for test, check in checks.items()
        ])  # fmt: skip


def _dbt(args: list[str], database: Path, target: Path, manifest=None):
    """Run one dbt command in this process and return its result."""
    from dbt.adapters.duckdb.connections import DuckDBConnectionManager
    from dbt.cli.main import dbtRunner

    options = [
        "--project-dir", str(PROJECT), "--profiles-dir", str(PROJECT),
        "--target-path", str(target), "--log-path", str(target),
        "--log-level", "none", "--log-level-file", "none",
    ]  # fmt: skip
    with _environment(DATABASE_VAR, str(database)):
        try:
            done = dbtRunner(manifest=manifest).invoke([*args, *options])
        finally:
            # dbt-duckdb keeps the file open for the whole process otherwise
            DuckDBConnectionManager.close_all_connections()
    if done.exception:
        raise DbtError(f"dbt {args[0]}: {done.exception}") from done.exception
    broken = [
        f"{r.node.name}: {r.message}"
        for r in getattr(done.result, "results", [])
        if str(r.status) in ("error", "runtime error", "skipped")
    ]
    if broken:
        raise DbtError(f"dbt {args[0]} failed:\n" + "\n".join(f"- {b}" for b in broken))
    return done.result


@contextmanager
def _environment(name: str, value: str) -> Iterator[None]:
    before = os.environ.get(name)
    os.environ[name] = value
    try:
        yield
    finally:
        if before is None:
            del os.environ[name]
        else:
            os.environ[name] = before


# --- the compiled project -----------------------------------------------------------------------


@cache
def compiled() -> Compiled:
    """The compiled project, from the cache or, the first time, from `dbt compile`."""
    path = cache_dir() / f"{_fingerprint()}.json"
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(asdict(_compile()), indent=1)
        with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as file:
            file.write(text)
        os.replace(file.name, path)  # another process may be reading or writing it
    raw = json.loads(path.read_text())
    return Compiled(
        [Model(**m) for m in raw["models"]], {k: Check(**c) for k, c in raw["checks"].items()}
    )


def cache_dir() -> Path:
    return Path(os.environ.get(CACHE_VAR) or Path.home() / ".cache" / "hari-lari" / "dbt")


def _fingerprint() -> str:
    digest = hashlib.sha256()
    for package in ("dbt-core", "dbt-duckdb", "duckdb"):
        digest.update(f"{package} {version(package)}\n".encode())
    files = [p for p in PROJECT.rglob("*") if p.suffix in (".sql", ".yml")]
    for path in sorted([*files, Path(__file__)]):
        digest.update(f"{path.name} {len(path.read_bytes())}\n".encode() + path.read_bytes())
    return digest.hexdigest()[:16]


def _compile() -> Compiled:
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        _dbt(["compile"], folder / "empty.duckdb", folder)
        return read_manifest(json.loads((folder / "manifest.json").read_text()))


def read_manifest(manifest: dict) -> Compiled:
    """The models and checks of dbt's `manifest.json` after `dbt compile`."""
    nodes = manifest["nodes"]
    tables = {key: node["name"] for key, node in nodes.items()}
    tables |= {key: source["identifier"] for key, source in manifest["sources"].items()}
    models = {k: n for k, n in nodes.items() if n["resource_type"] == "model"}
    graph = {k: sorted(set(n["depends_on"]["nodes"]) & set(models)) for k, n in models.items()}
    order = TopologicalSorter(dict(sorted(graph.items()))).static_order()
    specs = default_models()
    position = {name: i for i, name in enumerate(specs)}  # the checks follow models.yml
    checks = []
    for key, node in nodes.items():
        if node["resource_type"] == "test":
            # a singular test belongs to the first model it reads
            model = tables[node.get("attached_node") or node["depends_on"]["nodes"][0]]
            checks.append((position[model], key, _check(node, specs[model])))
    return Compiled(
        [
            Model(
                tables[k],
                models[k]["compiled_code"],
                sorted(tables[d] for d in models[k]["depends_on"]["nodes"]),
            )
            for k in order
        ],
        {key: check for _, key, check in sorted(checks, key=lambda c: c[:2])},
    )


def _check(node: dict, model: ModelSpec) -> Check:
    """A dbt test as a check: its name, and SQL that returns the rows and columns to show."""
    test = node.get("test_metadata") or {}
    kwargs = test.get("kwargs", {})
    column = kwargs.get("column_name")
    shown = "*"
    match test.get("name"):
        case None:
            name = node["name"]
        case "unique_key":
            name = f"{model.id}: {', '.join(kwargs['columns'])} is unique"
        case "not_null":
            name = f"{model.id}: {column} is not null"
            shown = ", ".join(dict.fromkeys([column, *model.sample_columns]))
        case "accepted_values":
            values = ", ".join(f"'{v}'" for v in kwargs["values"])
            name = f"{model.id}: {column} in ({values})"
            shown = "value_field"
        case "relationships":
            target = kwargs["to"].split("'")[1]  # ref('dim_items')
            name = f"{model.id}: every {column} is in {target}.{kwargs['field']}"
            shown = "distinct from_field"
        case "expression":
            name = f"{model.id}: {kwargs['expr']}"
            shown = ", ".join(model.sample_columns) or "*"
        case "same_total":
            target = kwargs["to"].split("'")[1]
            name = (
                f"totals: sum({model.id}.{kwargs['column']}) = sum({target}.{kwargs['to_column']})"
            )
        case other:
            raise DbtError(f"dbt test {other} on {model.id}: dbt_engine.py has no name for it")
    config = node["config"]
    return Check(
        name=name,
        severity="warn" if config["severity"].lower() == "warn" else "error",
        sql=f"select {shown} from (\n{node['compiled_code'].strip()}\n)",
        message=config.get("meta", {}).get("message"),
    )
