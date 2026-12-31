"""The model metadata of the dbt project: `dbt/models/models.yml`, beside the SQL of the models.

Per model: `description`, and in its `config.meta`: `primary_key` (its `unique_key` test);
`time` (the date column the windows filter on); `calendar` (whether the trading days of
`dim_calendar` apply to its rows); `sample_size` (the count metric of the default sample-size
rule, such as `orders`; none for a model without orders); `exposed` (whether components may
query it; only `dim_` and `fct_` models can be); `private` (columns that never go into its mart,
such as free text that may name a customer); and `sample_columns` (what a failing check shows).
Every SQL model has an entry and every entry a model. The file is read as it is, without
starting dbt; dbt's manifest holds the same (tests/test_dbt_engine.py).
"""

from __future__ import annotations

from collections.abc import Iterable
from functools import cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

PROJECT = Path(__file__).with_name("dbt")
EXPOSABLE_LAYERS = ("dim", "fct")


class ModelError(ValueError):
    """`models.yml` is invalid; the message names the file and the model."""


class ModelSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    description: str
    primary_key: list[str] = []
    time: str | None = None
    calendar: bool = False
    sample_size: str | None = None
    exposed: bool = False
    private: list[str] = []  # columns that stay in the warehouse file, never in a mart
    sample_columns: list[str] = []  # the columns a failing check shows

    @field_validator("primary_key", "private", "sample_columns", mode="before")
    @classmethod
    def _listify(cls, value):
        return [value] if isinstance(value, str) else value


def model_names() -> set[str]:
    """The names of the SQL models."""
    return {path.stem for path in (PROJECT / "models").rglob("*.sql")}


def load_models(
    text: str | None = None, names: Iterable[str] | None = None
) -> dict[str, ModelSpec]:
    """Load and validate the `meta` of `models.yml` (default: the packaged file, checked against
    the SQL models). `names`, if given, are the models every entry must match one to one."""
    if text is None:
        text = (PROJECT / "models" / "models.yml").read_text()
        names = model_names() if names is None else names
    raw = yaml.safe_load(text) or {}
    entries = raw.get("models") if isinstance(raw, dict) else None
    if not isinstance(entries, list):
        raise ModelError("models.yml: expected a list of models")
    specs: dict[str, ModelSpec] = {}
    for entry in entries:
        model_id = entry["name"]
        where = f"models.yml: {model_id}"
        meta = (entry.get("config") or {}).get("meta") or {}
        described = {"description": entry["description"]} if "description" in entry else {}
        try:
            model = ModelSpec.model_validate({"id": model_id, **described, **meta})
        except ValidationError as error:
            details = "; ".join(
                f"{'.'.join(str(p) for p in e['loc']) or 'value'}: {e['msg']}"
                for e in error.errors()
            )
            raise ModelError(f"{where}: {details}") from None
        if model.calendar and model.time is None:
            raise ModelError(f"{where}: calendar needs the time column")
        if model.exposed and model_id.split("_", 1)[0] not in EXPOSABLE_LAYERS:
            raise ModelError(f"{where}: only dim_ and fct_ models can be exposed")
        specs[model_id] = model
    if names is not None:
        names = set(names)
        missing = sorted(names - set(specs))
        if missing:
            raise ModelError(f"models.yml: no entry for the model(s) {', '.join(missing)}")
        unknown = sorted(set(specs) - names)
        if unknown:
            raise ModelError(f"models.yml: {', '.join(unknown)} is not a model in models/")
    return specs


@cache
def default_models() -> dict[str, ModelSpec]:
    return load_models()
