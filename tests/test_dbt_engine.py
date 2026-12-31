"""The dbt project of the warehouse: what dbt builds equals the in-memory build, the metadata and
the layers of the models, and the errors of a broken model."""

from __future__ import annotations

import json
import random
import re
import shutil
from datetime import date

import duckdb
import pandas as pd
import pytest

from hari_lari_analytics.core.store import LocalStore
from hari_lari_analytics.orchestration import warehouse_cli
from hari_lari_analytics.warehouse import dbt_engine, model_specs
from hari_lari_analytics.warehouse.build import build_warehouse, open_warehouse
from hari_lari_analytics.warehouse.checks import DataCheckError, run_checks
from hari_lari_analytics.warehouse.db import RAW_SOURCES, SEED_SOURCES, Seeds, connect
from hari_lari_analytics.warehouse.model_specs import default_models

from .api_fixture import EXTRACTED_AT, api_tables, land_fixture
from .conftest import FIXTURES

LAYERS = ["stg", "int", "dim", "fct"]


# --- the stored warehouse, built by dbt ---------------------------------------------------------


def test_dbt_builds_the_same_models_and_checks_as_the_in_memory_build(real_dbt, tmp_path):
    root = LocalStore(tmp_path)
    land_fixture(root.child("landing"), date(2026, 10, 14))
    info = build_warehouse(root, date(2026, 10, 14), str(FIXTURES))
    stored = open_warehouse(tmp_path / info.database)
    memory = connect(api_tables(), Seeds.from_dir(FIXTURES), info.anchor, extracted_at=EXTRACTED_AT)
    for model in default_models():
        assert (
            stored.con.execute(f"describe {model}").fetchall()
            == memory.execute(f"describe {model}").fetchall()
        ), model
        rows = [
            sorted(con.execute(f"select * from {model}").fetchall(), key=str)
            for con in (stored.con, memory)
        ]
        assert rows[0] == rows[1], model
    expected = run_checks(memory)
    assert [r.check.name for r in stored.checks.results] == [r.check.name for r in expected.results]
    assert [r.describe() for r in stored.checks.warnings] == [
        r.describe() for r in expected.warnings
    ]


def test_every_failing_check_is_named_and_nothing_is_stored(real_dbt, tmp_path):
    tables = api_tables()
    tables["transactions"] = pd.concat([tables["transactions"]] * 2)  # duplicate payment ids
    root = LocalStore(tmp_path)
    land_fixture(root.child("landing"), date(2026, 10, 14), tables=tables)
    with pytest.raises(DataCheckError) as error:
        build_warehouse(root, date(2026, 10, 14), str(FIXTURES))
    assert "stg_transactions: payment_id is unique" in str(error.value)
    # `dbt build` would have skipped the models behind the first failure
    assert "fct_sales_lines: payment_id, line_uuid is unique" in str(error.value)
    assert not (tmp_path / "warehouse").exists()


def test_a_broken_model_is_named(real_dbt, tmp_path, monkeypatch):
    project = tmp_path / "dbt"
    shutil.copytree(dbt_engine.PROJECT, project)
    model = project / "models" / "marts" / "fct_stock.sql"
    model.write_text("select no_such_column from {{ ref('stg_items') }}")
    monkeypatch.setattr(dbt_engine, "PROJECT", project)
    root = LocalStore(tmp_path)
    land_fixture(root.child("landing"), date(2026, 10, 14))
    with pytest.raises(dbt_engine.DbtError, match="(?s)fct_stock.*no_such_column"):
        build_warehouse(root, date(2026, 10, 14), str(FIXTURES))


# --- the project --------------------------------------------------------------------------------


def test_a_model_reads_only_its_own_or_a_lower_layer():
    inputs = {f"raw_{n}" for n in RAW_SOURCES} | {f"seed_{n}" for n in SEED_SOURCES}
    built: set[str] = set()
    for model in dbt_engine.compiled().models:
        layer = LAYERS.index(model.name[:3])
        for read in model.reads:
            if read in inputs or read == "run_context":
                continue
            assert read in built, f"{model.name} reads {read}"
            assert LAYERS.index(read[:3]) <= layer, f"{model.name} reads {read}"
        built.add(model.name)
    assert built == set(default_models())


def test_no_model_names_a_table_without_ref_or_source():
    named = re.compile(r"\b(?:from|join)\s+(?:main\.)?((?:raw|seed|stg|int|dim|fct|run)_\w+)")
    for path in dbt_engine.PROJECT.glob("*/**/*.sql"):
        sql = re.sub(r"--.*", "", path.read_text())
        assert not named.findall(sql), path.name


def test_every_primary_key_has_its_test():
    names = {c.name for c in dbt_engine.compiled().checks.values()}
    for model in default_models().values():
        if model.primary_key:
            assert f"{model.id}: {', '.join(model.primary_key)} is unique" in names


def test_the_manifest_has_the_metadata_the_registry_reads(tmp_path):
    dbt_engine._dbt(["parse"], tmp_path / "empty.duckdb", tmp_path)
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    models = {
        node["name"]: model_specs.ModelSpec(
            id=node["name"], description=node["description"], **node["config"]["meta"]
        )
        for node in manifest["nodes"].values()
        if node["resource_type"] == "model"
    }
    assert models == default_models()


def test_title_case_follows_python():
    macro = (dbt_engine.PROJECT / "macros" / "title_case.sql").read_text()
    body = macro.split("-%}", 1)[1].split("{%-", 1)[0].replace("{{ text }}", "x")
    rng = random.Random(1)
    letters = "abcXYZ \u00e9\u00c9\u00f1019-/&'().,+%"
    texts = ["", "iced (LARGE)", "it's 250ml", "x-small"]
    texts += ["".join(rng.choices(letters, k=rng.randint(1, 14))) for _ in range(500)]
    con = duckdb.connect()
    con.register("t", pd.DataFrame({"x": texts}))
    assert con.execute(f"select x, {body} from t").fetchall() == [(x, x.title()) for x in texts]
    assert con.execute(f"select {body} from (select null::varchar as x)").fetchall() == [(None,)]


def test_the_compile_command_fills_the_cache(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(dbt_engine.CACHE_VAR, str(tmp_path / "cache"))
    expected = dbt_engine.compiled()
    dbt_engine.compiled.cache_clear()
    try:
        assert warehouse_cli.main(["compile"]) == 0
        assert dbt_engine.compiled() == expected
    finally:
        dbt_engine.compiled.cache_clear()
    (file,) = (tmp_path / "cache").iterdir()
    assert file.suffix == ".json"
    assert "18 models and 47 checks" in capsys.readouterr().out
