"""One event of the cafe against its usual level: the sales of the anchor day between two times,
and the average of comparable days in the same hours (the report `event`).

Which days are comparable depends on the event:

- A **one-off** event is read against the same weekday in the weeks before it: a Thursday party
  against the last four Thursdays.
- A **recurring** (weekly) event is in every one of those weekdays, so they would hide it. It is
  read against the weekdays next to it, the day before and the day after, in the same weeks: a
  Monday run club against the Sundays and Tuesdays around the last Mondays.

Days without any sales (closed) and days with an event in config/calendar_events.csv are left out
and named in the notes. An open day without a sale in those hours counts as 0: that is its usual
level. All days lie before the event, so the report is the same whenever it is built.
"""

from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd
from pydantic import Field, field_validator

from hari_lari_analytics.analysis.queries import QueryContext, _Strict, query
from hari_lari_analytics.analysis.result import Result, ResultMeta
from hari_lari_analytics.analysis.windows import ResolvedWindow, Window
from hari_lari_analytics.core.project import project
from hari_lari_analytics.semantic.registry import Metric

MODEL = "fct_sales_lines"
MIN_DAYS = 2  # fewer comparable days make no average
OUTLIER = 3  # a day this many times the average of the others looks like an event of its own
DAY = 24 * 60
_HOURS = re.compile(r"^(\d{1,2})(?::([0-5]\d))?\s*-\s*(\d{1,2})(?::([0-5]\d))?$")
_AMOUNTS = {  # column: label, description
    "net_sales": ("Total", "Net sales during the event"),
    "drink_sales": ("Drinks", "Net sales of the category group drink"),
    "food_sales": ("Food", "Net sales of the category group food"),
    "other_sales": ("Other", "Net sales that are neither: open-price entries and consignment"),
}


def parse_hours(text: str) -> tuple[int, int]:
    """`17-21` or `17:30-21:00` as minutes of the day; the end is not included."""
    m = _HOURS.match(text.strip())
    if not m:
        raise ValueError(f"hours: {text!r}: write 17-21 or 17:30-21:00")
    start = int(m[1]) * 60 + int(m[2] or 0)
    end = int(m[3]) * 60 + int(m[4] or 0)
    if not start < end <= DAY:
        raise ValueError(f"hours: {text!r}: the end must be after the start and at most 24:00")
    return start, end


class EventOptions(_Strict):
    hours: str = "17-21"
    recurring: bool = False  # a weekly event: compare with the weekdays next to it
    weeks: int = Field(default=4, ge=2, le=12)  # how many weeks back
    exclude: list[str] = []  # days (YYYY-MM-DD) to leave out, such as another event

    @field_validator("hours")
    @classmethod
    def _hours(cls, hours: str) -> str:
        parse_hours(hours)
        return hours

    @field_validator("exclude")
    @classmethod
    def _days(cls, days: list[str]) -> list[str]:
        for day in days:
            date.fromisoformat(day)
        return days


@dataclass(frozen=True)
class Comparison:
    used: list[date]  # oldest first
    left_out: list[tuple[date, str]]  # with the reason

    @property
    def ok(self) -> bool:
        return len(self.used) >= MIN_DAYS


def comparison_days(ctx: QueryContext, options: EventOptions) -> Comparison:
    """The comparable days before the event (see the module docstring), oldest first."""
    weeks = range(options.weeks)
    if options.recurring:
        back = sorted({7 * k + n for k in weeks for n in (1, 6)}, reverse=True)
    else:
        back = [7 * (k + 1) for k in reversed(weeks)]
    events = {e.date: e.name for e in ctx.calendar.events}
    used, left_out = [], []
    for n in back:
        day = ctx.calendar.anchor - timedelta(days=n)
        if not ctx.calendar.in_history(day):
            continue
        if day.isoformat() in options.exclude:
            left_out.append((day, "by request"))
        elif day not in ctx.calendar.trading_dates:
            left_out.append((day, "closed"))
        elif day in events:
            left_out.append((day, events[day]))
        else:
            used.append(day)
    return Comparison(used, left_out)


# --- the parts every source shares ----------------------------------------------------------------


def _metrics(ctx: QueryContext) -> dict[str, Metric]:
    """Net sales and its parts, and the orders. A day or an hour is one observation of an
    average, so the sample-size rule for orders does not apply."""
    base = ctx.registry.metric("net_sales")
    found = {
        id: dataclasses.replace(base, id=id, label=label, description=text, min_n={})
        for id, (label, text) in _AMOUNTS.items()
    }
    found["orders"] = dataclasses.replace(ctx.registry.metric("orders"), min_n={})
    return found


def _clock(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _label(comparison: Comparison, event: date, recurring: bool) -> str:
    """`the average of 4 Thursdays`, `the average of 8 days (Sundays and Tuesdays)`: the
    weekday before the event's first."""
    names = {(event - d).days % 7: f"{d:%A}s" for d in comparison.used}
    weekdays = " and ".join(names[n] for n in sorted(names))
    n = len(comparison.used)
    return f"the average of {n} {f'days ({weekdays})' if recurring else weekdays}"


def _window(ctx: QueryContext, options: EventOptions, comparison: Comparison) -> ResolvedWindow:
    day = ctx.calendar.anchor
    start, end = parse_hours(options.hours)
    title = f"{day:%a %-d %b %Y}, {_clock(start)}–{_clock(end)}"
    before = None
    if comparison.used:
        first, last = comparison.used[0], comparison.used[-1]
        before = Window(first, last, "day", "Comparable days", len(comparison.used))
    return ResolvedWindow(
        key="event",
        current=Window(day, day, "day", title, ctx.calendar.trading_days(day, day)),
        compare="prior",
        comparison=before,
        compare_ok=comparison.ok,
        compare_label=_label(comparison, day, options.recurring) if comparison.ok else None,
    )


def _sales(
    ctx: QueryContext, days: list[date], start: int, end: int, by: str = "sale_date"
) -> pd.DataFrame:
    """The amounts and orders of the days between two times, one row per value of `by`."""
    net = ctx.registry.aggregate("net_sales", MODEL)
    orders = ctx.registry.aggregate("orders", MODEL)
    df = ctx.con.execute(
        f"""
        select
            {by} as key,
            {net} as net_sales,
            {net} filter (where category_group_level_1 = 'drink') as drink_sales,
            {net} filter (where category_group_level_1 = 'food') as food_sales,
            {orders} as orders
        from {MODEL}
        where list_contains(?::date[], sale_date)
            and hour(sale_ts) * 60 + minute(sale_ts) >= ?
            and hour(sale_ts) * 60 + minute(sale_ts) < ?
        group by 1
        """,
        [days, start, end],
    ).df()
    df = df.set_index("key").astype(float).fillna(0.0)
    df["other_sales"] = df["net_sales"] - df["drink_sales"] - df["food_sales"]
    return df[[*_AMOUNTS, "orders"]]


def _by_day(ctx: QueryContext, days: list[date], start: int, end: int) -> pd.DataFrame:
    """One row per day, 0 for a day without a sale between the two times."""
    df = _sales(ctx, days, start, end)
    df.index = pd.to_datetime(df.index)
    return df.reindex(pd.to_datetime(days), fill_value=0.0)


def _compared(now: pd.Series, usual: pd.Series | None) -> dict[str, float | None]:
    """One row of a result: each value with its usual level, the change and the difference."""
    row: dict[str, float | None] = {}
    for metric, value in now.items():
        prior = None if usual is None else float(usual[metric])
        row[metric] = float(value)
        row[f"prior_{metric}"] = prior
        row[f"{metric}_change"] = value / prior - 1 if prior else None  # none against 0
        row[f"{metric}_delta"] = None if prior is None else value - prior
    return row


# --- the sources ----------------------------------------------------------------------------------


@query("event_totals", EventOptions)
def event_totals(ctx: QueryContext, options: EventOptions) -> Result:
    """Total, drinks, food, other and orders of the event against the average comparable day."""
    comparison = comparison_days(ctx, options)
    start, end = parse_hours(options.hours)
    day = ctx.calendar.anchor
    df = _by_day(ctx, [*comparison.used, day], start, end)
    usual = df.iloc[:-1].mean() if comparison.ok else None
    row = pd.DataFrame([_compared(df.iloc[-1], usual)]).astype(float)
    meta = ResultMeta(
        shape="single",
        window=_window(ctx, options, comparison),
        empty=False,  # an event without sales is a result: 0 against the usual level
        metrics=_metrics(ctx),
    )
    return Result(row, meta)


@query("event_days", EventOptions)
def event_days(ctx: QueryContext, options: EventOptions) -> Result:
    """Net sales and orders in the hours of the event, on each comparable day and, last, on the
    day itself; the prior of every row is the average of the comparable days."""
    comparison = comparison_days(ctx, options)
    start, end = parse_hours(options.hours)
    days = [*comparison.used, ctx.calendar.anchor]
    df = _by_day(ctx, days, start, end)[["net_sales", "orders"]]
    usual = df["net_sales"].iloc[:-1].mean() if comparison.ok else None
    df = df.rename_axis("sale_date").reset_index()
    df["prior_net_sales"] = pd.Series(usual, index=df.index, dtype=float)
    metrics = _metrics(ctx)
    meta = ResultMeta(
        shape="rows",
        window=_window(ctx, options, comparison),
        empty=False,
        metrics={m: metrics[m] for m in ("net_sales", "orders")},
        dimensions={"sale_date": ctx.registry.dimension("sale_date")},
        grain="day",
        events=ctx.calendar.events_between(days[-1], days[-1]),
    )
    return Result(df, meta)


@query("event_hours", EventOptions)
def event_hours(ctx: QueryContext, options: EventOptions) -> Result:
    """Net sales per hour of the event, against the average of the comparable days."""
    comparison = comparison_days(ctx, options)
    start, end = parse_hours(options.hours)
    hours = range(start // 60, (end + 59) // 60)

    def per_hour(days: list[date]) -> pd.Series:
        sales = _sales(ctx, days, start, end, by="hour_of_day")["net_sales"]
        return sales.reindex(hours, fill_value=0.0)

    df = pd.DataFrame({"hour_of_day": list(hours)})
    df["net_sales"] = per_hour([ctx.calendar.anchor]).to_numpy()
    if comparison.ok:
        df["prior_net_sales"] = per_hour(comparison.used).to_numpy() / len(comparison.used)
    else:
        df["prior_net_sales"] = float("nan")
    meta = ResultMeta(
        shape="rows",
        window=_window(ctx, options, comparison),
        empty=False,
        metrics={"net_sales": _metrics(ctx)["net_sales"]},
        dimensions={"hour_of_day": ctx.registry.dimension("hour_of_day")},
    )
    return Result(df, meta)


def _signed(value: float) -> str:
    settings = project()
    text = settings.numbers.number(abs(value), settings.currency.decimals)
    return ("+" if value > 0 else "-" if value < 0 else "±") + text


def unusual_days(sales: pd.Series, event: float) -> list[date]:
    """The comparable days that look like an event of their own: they sold more than the event
    did, and `OUTLIER` times the average of the other days. They stay in the average, which they
    lift, but the notes name them."""
    others = (sales.sum() - sales) / (len(sales) - 1)
    return [d.date() for d in sales.index[(sales > event) & (sales > OUTLIER * others)]]


def _day_list(days: list[date]) -> str:
    return ", ".join(f"{d:%a %-d %b}" for d in days)


@query("event_notes", EventOptions)
def event_notes(ctx: QueryContext, options: EventOptions) -> Result:
    """What the event added in money, whether the whole day gained too, and which days it is
    compared with and which are left out."""
    comparison = comparison_days(ctx, options)
    start, end = parse_hours(options.hours)
    code = project().currency.code
    days = [*comparison.used, ctx.calendar.anchor]
    rows: list[tuple[str, str]] = []
    if comparison.ok:
        df = _by_day(ctx, days, start, end)
        extra = df.iloc[-1] - df.iloc[:-1].mean()
        parts = ", ".join(
            f"{label.lower()} {_signed(extra[m])}"
            for m, (label, _) in _AMOUNTS.items()
            if m != "net_sales" and (m != "other_sales" or round(extra[m]))
        )
        rows.append(("extra", f"Against usual: {_signed(extra['net_sales'])} {code} ({parts})"))
        whole = _by_day(ctx, days, 0, DAY)["net_sales"]
        gain = whole.iloc[-1] - whole.iloc[:-1].mean()
        rows.append(("day", f"The whole day against usual: {_signed(gain)} {code}"))
        rows.append(("days", f"Usual = average of {_day_list(comparison.used)}, same hours"))
        unusual = unusual_days(df["net_sales"].iloc[:-1], df["net_sales"].iloc[-1])
        if unusual:
            verb = (
                "looks like an event of its own and lifts"
                if len(unusual) == 1
                else ("look like events of their own and lift")
            )
            rows.append(
                ("unusual", f"{_day_list(unusual)} {verb} the average: --exclude leaves a day out")
            )
    else:
        rows.append(
            (
                "days",
                f"No comparison: it needs {MIN_DAYS} comparable days, {len(comparison.used)} found",
            )
        )
    if comparison.left_out:
        named = ", ".join(f"{d:%a %-d %b} ({why})" for d, why in comparison.left_out)
        rows.append(("left_out", f"Left out: {named}"))
    df = pd.DataFrame(rows, columns=["kind", "note"])
    return Result(df, ResultMeta(shape="rows", window=None, empty=False))
