"""The cafe's own Google rating (config/google_rating.csv, optional): the latest download in the
window and the one before the window, as two metrics a KPI card can show."""

from __future__ import annotations

import pandas as pd

from hari_lari_analytics.analysis.queries import QueryContext, _Strict, query
from hari_lari_analytics.analysis.result import Result, ResultMeta
from hari_lari_analytics.analysis.windows import resolve
from hari_lari_analytics.semantic.registry import Metric


def _metric(id: str, label: str, description: str, format: str) -> Metric:
    return Metric(
        id=id,
        kind="sql",
        label=label,
        description=description,
        format=format,
        up_is_good=True,
        additivity="none",
        min_n={},
        aggregates={},
        expression=None,
        inputs=frozenset(),
        totals=frozenset(),
        models=frozenset(),
    )


METRICS = {
    "google_rating": _metric(
        "google_rating", "Google rating", "Average rating on Google, 1 to 5", "decimal"
    ),
    "google_reviews": _metric(
        "google_reviews", "Google ratings", "Ratings on Google so far", "count"
    ),
}


class GoogleRatingOptions(_Strict):
    window: str = "L1M"


def _latest(ctx: QueryContext, until) -> tuple[float | None, int | None]:
    found = ctx.con.execute("select 1 from duckdb_tables() where table_name = 'seed_google_rating'")
    if found.fetchone() is None:  # a warehouse stored before the file existed
        return None, None
    row = ctx.con.execute(
        "select rating, reviews from seed_google_rating where date <= ? order by date desc limit 1",
        [until],
    ).fetchone()
    return row or (None, None)


@query("google_rating", GoogleRatingOptions)
def google_rating(ctx: QueryContext, options: GoogleRatingOptions) -> Result:
    """The rating and the number of ratings at the end of the window, against the latest download
    before the window. Without a file, or before its first row, the values are empty."""
    window = resolve(options.window, ctx.calendar, "prior")
    now = _latest(ctx, window.current.end)
    before = _latest(ctx, window.comparison.end)
    row = {}
    for metric, value, prior in zip(METRICS, now, before, strict=True):
        known = value is not None and prior is not None
        row[metric] = value
        row[f"prior_{metric}"] = prior
        row[f"{metric}_change"] = value / prior - 1 if known and prior else None
        row[f"{metric}_delta"] = value - prior if known else None
    df = pd.DataFrame([row]).astype(float)
    missing = now[0] is None  # empty and without a window: the card says what to add
    meta = ResultMeta(
        shape="single", window=None if missing else window, empty=missing, metrics=METRICS
    )
    return Result(df, meta)
