"""Transforms over time: `per_trading_day`, `growth_vs_previous`, `same_weekday`, `usual_level`,
`running_total` and `first_sold`."""

from __future__ import annotations

import dataclasses
from datetime import timedelta

import numpy as np
import pandas as pd
from pydantic import Field

from hari_lari_analytics.analysis.result import Result
from hari_lari_analytics.analysis.transforms import (
    NoOptions,
    Options,
    Requirements,
    TransformContext,
    TransformError,
    dimension_columns,
    need_columns,
    time_dimension,
    transform,
)
from hari_lari_analytics.analysis.windows import Grain, ResolvedWindow, Window
from hari_lari_analytics.semantic.registry import Metric, Registry


def _is_sum(metric: Metric) -> bool:
    """A metric that sums over trading days: an aggregate that adds up (not a ratio or a time)."""
    return (
        metric.kind in ("sql", "filtered")
        and metric.additivity in ("full", "order_grain")
        and metric.format != "timestamp"
    )


# --- per_trading_day ----------------------------------------------------------------------------


class PerTradingDayOptions(Options):
    metrics: list[str] | None = None  # default: every summing metric of the result


@transform("per_trading_day", PerTradingDayOptions, shapes=("single", "rows", "series"))
def per_trading_day(result: Result, options: PerTradingDayOptions, ctx: TransformContext) -> Result:
    """Divide the summing metrics by the trading days of each row, which the query counted per
    time bucket, per weekday (or other calendar value) or for the whole window; the prior values
    by the prior trading days, and the changes are recomputed.

    Ratios, relative metrics and the sample-size columns stay as they are. A row without trading
    days has no value."""
    meta, df = result.meta, result.df.copy()
    available = meta.value_metrics
    if options.metrics is None:
        chosen = [m for m, spec in available.items() if _is_sum(spec)]
    else:
        chosen = options.metrics
        for m in chosen:
            if m not in available:
                raise TransformError(
                    f"transform per_trading_day: {m} is not a metric of the result "
                    f"({', '.join(available)})"
                )
            if not _is_sum(available[m]):
                raise TransformError(
                    f"transform per_trading_day: {m} does not sum over trading days "
                    "(a ratio, or already per trading day)"
                )
    if not chosen:
        return result

    def days(column: str, scalar: int | None) -> pd.Series:
        values = df[column] if column in df else pd.Series(scalar, index=df.index, dtype=float)
        return values.astype(float).where(lambda s: s > 0)  # 0 or unknown: no value

    td, prior_td = (
        days("trading_days", meta.trading_days),
        days("prior_trading_days", meta.prior_trading_days),
    )
    specs = dict(meta.metrics)
    for m in chosen:
        df[m] = df[m] / td
        if f"prior_{m}" in df:
            df[f"prior_{m}"] = df[f"prior_{m}"] / prior_td
            df[f"{m}_change"] = df[m] / df[f"prior_{m}"].where(lambda s: s != 0) - 1
            df[f"{m}_delta"] = df[m] - df[f"prior_{m}"]
        spec = specs[m]
        specs[m] = dataclasses.replace(
            spec,
            label=f"{spec.label} per trading day",
            format="decimal" if spec.format == "count" else spec.format,
            additivity="none",
        )
    return result.replace(df, metrics=specs)


# --- growth_vs_previous -------------------------------------------------------------------------


class GrowthOptions(Options):
    metrics: list[str] | None = None  # default: every metric of the result except timestamps
    # a day-by-day growth is mostly the weekday pattern, so by default only these grains get one
    grains: list[Grain] = ["week", "month", "block_7d"]
    keep_before: bool = False  # keep the bucket(s) before the window, which `buckets_before` adds


def _growth_requires(options: GrowthOptions, registry: Registry) -> Requirements:
    return Requirements(buckets_before=1, metrics=tuple(options.metrics or ()))


@transform("growth_vs_previous", GrowthOptions, shapes=("series",), requires=_growth_requires)
def growth_vs_previous(result: Result, options: GrowthOptions, ctx: TransformContext) -> Result:
    """Add `<metric>_growth`: each bucket over the one before it, per group, as a ratio; for a
    share or rate (format pct) the difference instead, shown in percentage points.

    The first bucket compares with the bucket before the window, which the query adds with
    `buckets_before` (only when that bucket lies fully within the sales history); without it the
    first bucket has no growth. A previous value of 0 gives no growth. That bucket is dropped
    from the result afterwards unless `keep_before` is set."""
    meta, df = result.meta, result.df.copy()
    time = time_dimension(result)
    if time is None:
        raise TransformError("transform growth_vs_previous: the result has no time dimension")
    available = meta.value_metrics
    if options.metrics is None:
        chosen = [m for m, spec in available.items() if spec.format != "timestamp"]
    else:
        chosen = options.metrics
        unknown = [m for m in chosen if m not in available]
        if unknown:
            raise TransformError(
                f"transform growth_vs_previous: {', '.join(unknown)} is not a metric of the "
                f"result ({', '.join(available)})"
            )
    need_columns(result, "growth_vs_previous", *chosen)

    if meta.grain in options.grains:
        # one group per member (and the bucket totals as a group); the window total is alone
        keys = [c for c in dimension_columns(result) if c != time]
        group = pd.DataFrame(
            {
                "_total": df["is_total"],
                "_no_bucket": df[time].isna(),
                **{f"_k_{c}": df[c] for c in keys},
            }
        )
        order = df.assign(_row=np.arange(len(df))).sort_values([time, "_row"], na_position="last")
        for m in chosen:
            frame = group.assign(_value=df[m]).loc[order.index]
            previous = frame.groupby(list(group.columns), dropna=False, sort=False)["_value"].shift(
                1
            )
            previous = previous.reindex(df.index)
            if available[m].format == "pct":
                df[f"{m}_growth"] = df[m] - previous
            else:
                df[f"{m}_growth"] = df[m] / previous.where(lambda s: s != 0) - 1
    else:
        for m in chosen:
            df[f"{m}_growth"] = np.nan

    if "in_window" in df and not options.keep_before:
        keep = df["in_window"].astype(bool)
        df = df[keep].drop(columns="in_window").reset_index(drop=True)
        return result.replace(df, buckets=tuple(b for b in meta.buckets if b.ordinal >= 0))
    return result.replace(df)


# --- same_weekday -------------------------------------------------------------------------------


@transform("same_weekday", NoOptions, shapes=("series",))
def same_weekday(result: Result, options: NoOptions, ctx: TransformContext) -> Result:
    """Keep the days on the weekday of the window's last day: a daily series over eight weeks
    becomes the last eight Thursdays when the anchor is a Thursday.

    It needs a daily series; total rows are dropped, since they cover every day of the window."""
    meta = result.meta
    time = time_dimension(result)
    if time is None or meta.grain != "day" or meta.window is None:
        raise TransformError(
            f"transform same_weekday: needs a daily series, not grain {meta.grain or 'none'}"
        )
    weekday = meta.window.current.end.weekday()
    days = pd.to_datetime(result.df[time])
    keep = days.dt.day_of_week.eq(weekday).to_numpy()  # a total row has no day and is dropped
    df = result.df[keep].reset_index(drop=True)
    buckets = tuple(b for b in meta.buckets if b.start.weekday() == weekday)
    ordinals = {b.ordinal for b in buckets}
    prior = tuple(b for b in meta.prior_buckets if b.ordinal in ordinals)
    return result.replace(df, buckets=buckets, prior_buckets=prior)


# --- usual_level --------------------------------------------------------------------------------


class UsualLevelOptions(Options):
    weeks: int = Field(default=4, ge=2, le=12)  # how many of the same weekday before make "usual"


def _usual_requires(options: UsualLevelOptions, registry: Registry) -> Requirements:
    return Requirements(buckets_before=7 * options.weeks)


@transform("usual_level", UsualLevelOptions, shapes=("series",), requires=_usual_requires)
def usual_level(result: Result, options: UsualLevelOptions, ctx: TransformContext) -> Result:
    """Compare each day with its usual level: the average of the same weekday in the weeks before
    it (`weeks`, default 4), so a Saturday is read against Saturdays and one odd day of last week
    does not decide the verdict.

    It needs a daily series without a comparison of its own. Days without sales do not count, and
    a day with fewer than two such days before it has no usual level. Only the summing metrics get
    one; the days before the window and the total rows are dropped."""
    meta, df = result.meta, result.df.copy()
    time = time_dimension(result)
    if time is None or meta.grain != "day" or meta.window is None:
        raise TransformError(
            f"transform usual_level: needs a daily series, not grain {meta.grain or 'none'}"
        )
    if meta.has_comparison:
        raise TransformError("transform usual_level: set `compare: none`, it brings its own")
    if len(dimension_columns(result)) > 1:
        raise TransformError("transform usual_level: needs one row per day, without a breakdown")
    df = df[df[time].notna() & ~df["is_total"].astype(bool)].reset_index(drop=True)
    days = pd.to_datetime(df[time])
    traded = df["trading_days"].fillna(0).gt(0) if "trading_days" in df else df[time].notna()
    chosen = [m for m, spec in meta.value_metrics.items() if _is_sum(spec)]
    for m in chosen:
        by_day = dict(zip(days[traded], df.loc[traded, m].astype(float), strict=True))
        before = [
            [
                by_day[d - pd.Timedelta(weeks=k)]
                for k in range(1, options.weeks + 1)
                if d - pd.Timedelta(weeks=k) in by_day
            ]
            for d in days
        ]
        prior = pd.Series([np.mean(b) if len(b) > 1 else np.nan for b in before], dtype=float)
        df[f"prior_{m}"] = prior
        df[f"{m}_change"] = df[m] / prior.where(lambda s: s != 0) - 1
        df[f"{m}_delta"] = df[m] - prior
    if "in_window" in df:
        df = df[df["in_window"].astype(bool)].drop(columns="in_window").reset_index(drop=True)
    now = meta.window.current
    start = now.start - timedelta(weeks=options.weeks)
    end = now.start - timedelta(days=1)
    counted = ctx.calendar.trading_days(start, end) if ctx.calendar else 0
    title = f"The {options.weeks} weeks before"
    window = ResolvedWindow(
        key=meta.window.key,
        current=now,
        compare="prior",
        comparison=Window(start, end, "day", title, counted),
        compare_ok=any(df[f"prior_{m}"].notna().any() for m in chosen),
        compare_label="its usual level",
    )
    buckets = tuple(b for b in meta.buckets if b.ordinal >= 0)
    return result.replace(df, window=window, buckets=buckets)


# --- first_sold ---------------------------------------------------------------------------------

FIRST_SALE = "item_first_sale_date"


class FirstSoldOptions(Options):
    # new: first sold in the last `days` days of the window; default: in the window
    days: int | None = Field(default=None, ge=1)


def _first_sold_requires(options: FirstSoldOptions, registry: Registry) -> Requirements:
    return Requirements(dimensions=(FIRST_SALE,))


@transform("first_sold", FirstSoldOptions, shapes=("rows",), requires=_first_sold_requires)
def first_sold(result: Result, options: FirstSoldOptions, ctx: TransformContext) -> Result:
    """Keep the new items: those whose first sale lies in the window, or in its last `days` days
    (28 for "new in the last four weeks", also when the window is one week).

    The query groups by `item_first_sale_date`. Total and `Other` rows are dropped, since they
    hold more than the new items."""
    window = result.meta.window
    if window is None:
        raise TransformError("transform first_sold: the query has no window")
    end = window.current.end
    start = window.current.start
    if options.days is not None:
        start = end - timedelta(days=options.days - 1)
    first = pd.to_datetime(result.df[FIRST_SALE])
    new = first.between(pd.Timestamp(start), pd.Timestamp(end)).to_numpy()
    return result.replace(result.df[new].reset_index(drop=True))


# --- running_total ------------------------------------------------------------------------------


class RunningTotalOptions(Options):
    metrics: list[str] | None = None  # default: every summing metric of the result


@transform("running_total", RunningTotalOptions, shapes=("rows", "series"))
def running_total(result: Result, options: RunningTotalOptions, ctx: TransformContext) -> Result:
    """Replace each summing metric by its running total over the regular rows in their order
    (the hours of a day, the days of a window), and its prior by the prior's running total; the
    changes are recomputed. A row without a prior value adds 0 when the comparison is valid.

    Total rows keep their values, which equal the last running total. Use it after
    `fill_domain`, so every hour is a row."""
    meta, df = result.meta, result.df.copy()
    available = meta.value_metrics
    chosen = options.metrics or [m for m, spec in available.items() if _is_sum(spec)]
    for m in chosen:
        if m not in available or not _is_sum(available[m]):
            raise TransformError(
                f"transform running_total: {m} is not a summing metric of the result "
                f"({', '.join(m for m, s in available.items() if _is_sum(s))})"
            )
    regular = ~df["is_total"].astype(bool) if "is_total" in df else pd.Series(True, df.index)
    specs = dict(meta.metrics)
    for m in chosen:
        df[m] = df[m].astype(float)
        df.loc[regular, m] = df.loc[regular, m].fillna(0).cumsum()
        if f"prior_{m}" in df and meta.compare_ok:
            df[f"prior_{m}"] = df[f"prior_{m}"].astype(float)
            df.loc[regular, f"prior_{m}"] = df.loc[regular, f"prior_{m}"].fillna(0).cumsum()
            df[f"{m}_change"] = df[m] / df[f"prior_{m}"].where(lambda s: s != 0) - 1
            df[f"{m}_delta"] = df[m] - df[f"prior_{m}"]
        spec = specs[m]
        specs[m] = dataclasses.replace(
            spec, label=f"{spec.label}, running total", additivity="none"
        )
    return result.replace(df, metrics=specs)
