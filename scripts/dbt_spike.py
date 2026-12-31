"""Spike t26: build the warehouse with dbt-duckdb and compare it with the current engine.

    uv run --group dbt python scripts/dbt_spike.py compare                 the 15 golden cases
    uv run --group dbt python scripts/dbt_spike.py compare --run <folder> [--config <folder>]
    uv run --group dbt python scripts/dbt_spike.py time --run <folder>     build times
    uv run --group dbt python scripts/dbt_spike.py meta                    models.yml from dbt

`compare` checks every model: the same columns, types and rows, and the same check results.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

import duckdb
import pandas as pd

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))  # tests/golden

from hari_lari_analytics.core.project import project  # noqa: E402
from hari_lari_analytics.warehouse import db  # noqa: E402
from hari_lari_analytics.warehouse.checks import run_checks  # noqa: E402
from hari_lari_analytics.warehouse.inputs import load_run  # noqa: E402
from hari_lari_analytics.warehouse.model_specs import (  # noqa: E402
    ModelSpec,
    default_models,
    model_sql,
)

DBT = ROOT / "dbt"


def write_inputs(path: Path, seeds_dir: Path, tables, seeds, anchor, settings, extracted_at):
    """What stays in Python: the typed raw_ and seed_ tables and run_context. The aliases go to
    dbt as a CSV seed."""
    con = duckdb.connect(str(path))
    for name, source in db.RAW_SOURCES.items():
        db._register(con, f"raw_{name}", tables.get(name), source)
    for name, source in db.SEED_SOURCES.items():
        if name != "item_aliases":
            db._register(con, f"seed_{name}", getattr(seeds, name), source)
    con.execute(
        "create table run_context as select ?::date as anchor, ?::int as first_weekday, "
        "?::timestamp as extracted_at",
        [anchor, (settings or project()).first_isoweekday, extracted_at],
    )
    con.close()
    seeds_dir.mkdir(exist_ok=True)
    seeds.item_aliases.to_csv(seeds_dir / "item_aliases.csv", index=False)


def run_dbt(command: str, path: Path, seeds_dir: Path, target: Path):
    from dbt.cli.main import dbtRunner

    os.environ |= {
        "HARI_LARI_WAREHOUSE": str(path),
        "HARI_LARI_SEEDS": str(seeds_dir),
        "HARI_LARI_DBT_DIR": str(DBT),
    }
    result = dbtRunner().invoke(
        [command, "--project-dir", str(DBT), "--profiles-dir", str(DBT),
         "--target-path", str(target), "--log-path", str(target), "--quiet"]
    )  # fmt: skip
    if result.exception:
        raise result.exception
    return result


def close_dbt() -> None:
    """Let go of the DuckDB file: dbt-duckdb keeps its connection for the whole process."""
    from dbt.adapters.duckdb.connections import DuckDBConnectionManager

    DuckDBConnectionManager.close_all_connections()


def differences(ours: Path, theirs: Path) -> list[str]:
    found = []
    con = duckdb.connect()
    con.execute(f"attach '{ours}' as a (read_only)")
    con.execute(f"attach '{theirs}' as b (read_only)")
    for name in sorted(model_sql()):
        a, b = (con.execute(f"describe {side}.{name}").fetchall() for side in "ab")
        if [r[:2] for r in a] != [r[:2] for r in b]:
            found.append(f"{name}: columns or types differ")
            continue
        n, m = (con.execute(f"select count(*) from {s}.{name}").fetchone()[0] for s in "ab")
        extra = con.execute(
            f"select count(*) from (from a.{name} except all from b.{name})"
        ).fetchone()[0]
        if n != m or extra:
            found.append(f"{name}: {n} against {m} rows, {extra} differ")
    con.close()
    return found


def failing_checks(report) -> Counter:
    return Counter(r.check.severity for r in report.results if not r.passed)


def failing_tests(result) -> Counter:
    levels = {"fail": "error", "error": "error", "warn": "warn"}
    return Counter(levels[str(r.status)] for r in result.result if str(r.status) in levels)


def compare(name: str, inputs: tuple, folder: Path) -> bool:
    ours, theirs = folder / f"{name}-ours.duckdb", folder / f"{name}-dbt.duckdb"
    tables, seeds, anchor, settings, extracted_at = inputs
    con = db.connect(tables, seeds, anchor, settings, extracted_at, str(ours))
    report = run_checks(con)
    con.close()
    write_inputs(theirs, folder / f"{name}-seeds", *inputs)
    result = run_dbt("build", theirs, folder / f"{name}-seeds", folder / "target")
    close_dbt()
    found = differences(ours, theirs)
    checks, tests = failing_checks(report), failing_tests(result)
    if checks != tests:
        found.append(f"checks: {dict(checks)} against dbt's {dict(tests)}")
    n_tests = sum(r.node.resource_type == "test" for r in result.result)
    print(
        f"{'ok  ' if not found else 'DIFF'} {name}: {len(model_sql())} models, "
        f"{len(report.results)} checks, {n_tests} dbt tests, not passed: {dict(checks)}"
    )
    for line in found:
        print(f"       {line}")
    return not found


def run_inputs(run: str, config: str) -> tuple:
    loaded = load_run(run, db.RAW_SOURCES)
    anchor = pd.to_datetime(loaded.tables["transactions"]["created_at"]).max().date()
    return loaded.tables, db.Seeds.load(config), anchor, None, db.run_time(loaded)


def golden_inputs() -> dict[str, tuple]:
    from tests.golden.cases import LINE_CASES

    return {
        name: (c.tables(), c.seeds(), c.anchor, c.settings, None) for name, c in LINE_CASES.items()
    }


def timings(inputs: tuple, folder: Path) -> None:
    def clock(label, work):
        start = time.perf_counter()
        out = work()
        print(f"{time.perf_counter() - start:6.2f} s  {label}")
        return out

    tables, seeds, anchor, settings, extracted_at = inputs

    def current(n):
        con = db.connect(tables, seeds, anchor, settings, extracted_at, str(folder / f"c{n}.db"))
        run_checks(con)
        con.close()

    for n in range(3):
        clock("current engine: inputs, models and checks", lambda n=n: current(n))
    clock("import dbt", lambda: __import__("dbt.cli.main"))
    for n, label in enumerate(["first build (full parse)", "again (parse cache)", "again"]):
        path = folder / f"d{n}.duckdb"

        def work(path=path):
            write_inputs(path, folder / "seeds", *inputs)
            run_dbt("build", path, folder / "seeds", folder / "target")
            close_dbt()

        clock(f"dbt {label}: inputs, models and tests", work)


def models_from_manifest(manifest: dict) -> dict[str, ModelSpec]:
    """The registry's model metadata, read from dbt's manifest.json instead of models.yml."""
    return {
        node["name"]: ModelSpec(
            id=node["name"], description=node["description"], **node["config"]["meta"]
        )
        for node in manifest["nodes"].values()
        if node["resource_type"] == "model"
    }


def meta(folder: Path) -> bool:
    from hari_lari_analytics.semantic import registry

    (folder / "seeds").mkdir()
    (folder / "seeds" / "item_aliases.csv").write_text(
        "sales_item,adjusted_item,adjusted_category\n"
    )
    run_dbt("parse", folder / "x.duckdb", folder / "seeds", folder / "target")
    models = models_from_manifest(json.loads((folder / "target" / "manifest.json").read_text()))
    same = models == default_models()
    print(f"{len(models)} models from the manifest, equal to models.yml: {same}")
    print(f"registry module: {registry.__name__} takes the same ModelSpec objects")
    return same


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("command", choices=["compare", "time", "meta"])
    p.add_argument("--run", help="a landing run; default: the golden cases")
    p.add_argument("--config", default=str(ROOT / "tests" / "fixtures"))
    args = p.parse_args()
    folder = Path(tempfile.mkdtemp(prefix="dbt-spike-"))
    try:
        if args.command == "meta":
            return 0 if meta(folder) else 1
        cases = (
            {Path(args.run).name: run_inputs(args.run, args.config)}
            if args.run
            else golden_inputs()
        )
        if args.command == "time":
            timings(next(iter(cases.values())), folder)
            return 0
        return 0 if all([compare(name, i, folder) for name, i in cases.items()]) else 1
    finally:
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
