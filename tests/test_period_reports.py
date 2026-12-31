"""What the daily, weekly and monthly reports added: the verdict (rule `standing`, visual
`banner`), the stacked trend, the usual level of a day, the new items, the lists to act on and the
optional Google rating."""

from __future__ import annotations

import dataclasses
from datetime import date, timedelta

import pandas as pd
import pytest

from hari_lari_analytics.analysis.compiler import Query, run_query
from hari_lari_analytics.analysis.queries import QueryContext, SourceQuery, execute
from hari_lari_analytics.analysis.result import Result
from hari_lari_analytics.analysis.transforms import TransformContext, TransformError, apply
from hari_lari_analytics.analysis.windows import Calendar
from hari_lari_analytics.presentation import formats
from hari_lari_analytics.presentation.insights import Insight, InsightContext, evaluate
from hari_lari_analytics.presentation.outputs.pages import page_sentences
from hari_lari_analytics.presentation.present import present
from hari_lari_analytics.presentation.visuals import VisualError
from hari_lari_analytics.presentation.visuals.charts import _member_order
from hari_lari_analytics.semantic.registry import default_registry
from hari_lari_analytics.warehouse.db import Seeds, connect
from hari_lari_analytics.warehouse.inputs import InputError, load_google_rating

from .api_fixture import api_tables
from .test_insights import rule
from .test_models import LAST_SALE, SEEDS
from .test_visuals import component, render, strings, theme_rc  # noqa: F401  (a fixture)

REG = default_registry()


@pytest.fixture(scope="module")
def ctx():
    return QueryContext.create(connect(api_tables(), SEEDS, LAST_SALE))


def daily(ctx, window="L56D", **query):
    q = Query(model="fct_orders", dimensions=["bucket"], grain="day", metrics=["net_sales"],
              window=window, **query)  # fmt: skip
    return run_query(ctx.con, q, REG)


def filled(result, values, n=50):
    """A daily series with these values on its last days, every day open and with `n` orders."""
    df = result.df.iloc[-len(values) :].reset_index(drop=True)
    df["net_sales"] = [float(v) for v in values]
    df["n_orders"], df["trading_days"] = n, 1
    return result.replace(df)


# --- the verdict -----------------------------------------------------------------------------


def say(ctx, values, n=50, first_sale=date(2020, 1, 1)):
    calendar = Calendar(LAST_SALE, first_sale, frozenset())
    result = filled(daily(ctx), values, n)
    return evaluate(rule("verdict"), result, InsightContext(calendar))


@pytest.mark.parametrize(
    ("last", "start", "tone"),
    [
        (90, "Strong day: 90 net sales, the best of the last 6 days (before: 10 to 50)", "good"),
        (45, "Strong day: 45 net sales, 2nd best", "good"),
        (30, "Normal day: 30 net sales, 3rd best", "neutral"),
        (15, "Weak day: 15 net sales, 2nd lowest", "bad"),
        (5, "Weak day: 5 net sales, the lowest", "bad"),
    ],
)
def test_the_verdict_places_the_last_day_among_those_before(ctx, last, start, tone):
    (said,) = say(ctx, [10, 20, 30, 40, 50, last])
    assert said.text.startswith(start)
    assert said.tone == tone


def test_no_verdict_from_a_short_history_or_a_small_sample(ctx):
    assert say(ctx, [10, 20, 30]) == []
    assert say(ctx, [10, 20, 30, 40, 50, 90], n=3) == []


def test_the_verdict_of_one_weekday_names_it(ctx):
    result = daily(ctx)
    result = apply("same_weekday", {}, result, TransformContext(REG, ctx.calendar))
    result = filled(result, [10, 20, 30, 40, 50, 90])
    calendar = Calendar(LAST_SALE, date(2020, 1, 1), frozenset())
    (said,) = evaluate(rule("verdict"), result, InsightContext(calendar))
    assert said.text.startswith("Strong Tuesday: 90 net sales, the best of the last 6 Tuesdays")


def test_the_month_the_cafe_opened_in_is_no_measure(ctx):
    q = Query(model="fct_orders", dimensions=["bucket"], grain="month", metrics=["net_sales"],
              window="L6M")  # fmt: skip
    result = run_query(ctx.con, q, REG)
    df = result.df.copy()
    df["net_sales"] = [999.0, 10.0, 20.0, 30.0, 40.0, 50.0]
    df["n_orders"], df["trading_days"] = 50, 20
    opened = pd.Timestamp(df["bucket"].iloc[0]).date() + timedelta(days=20)
    calendar = Calendar(LAST_SALE, opened, frozenset())
    result = Result(df, dataclasses.replace(result.meta, empty=False))
    (said,) = evaluate(rule("verdict"), result, InsightContext(calendar))
    assert said.text == "Strong month: 50 net sales, the best since opening (before: 10 to 40)"


def test_the_banner_draws_the_verdict_and_the_reason(ctx):
    said = [
        Insight("Strong day: 90", 2.0, "verdict", ("a",), "good"),
        Insight("From more orders", 0.4, "net_sales_drivers", ("b",), "good"),
    ]
    banner = component(
        """
query: {model: fct_orders, metrics: [net_sales], window: L14D}
visual: {type: banner}
"""
    )
    assert {"Strong day: 90", "From more orders"} <= set(
        strings(render(banner, ctx, insights=said))
    )
    assert any(t.startswith("No verdict") for t in strings(render(banner, ctx)))


def test_what_a_banner_says_is_not_in_the_findings_of_its_page(ctx):
    from hari_lari_analytics.presentation.builder import run_report
    from hari_lari_analytics.presentation.components import load_components
    from hari_lari_analytics.presentation.reports import load_reports

    run = run_report(load_reports(load_components())["monthly"], ctx)
    page = run.pages[0]
    banner = next(s for s in page.slots if s.slot.visual == "banner")
    verdict = Insight("Strong", 2.0, "verdict", ("a",), "good")
    other = Insight("Coffee", 0.2, "group_sales", ("b",), "good")
    banner.insights[:] = [verdict]
    page.insights[:] = [verdict, other]
    assert page_sentences(page) == [other]
    same = dataclasses.replace(other, key=("c",))  # the subgroup of the same name
    page.insights[:] = [verdict, other, same]
    assert page_sentences(page) == [other]


def test_the_months_by_group_have_no_event_marks():
    """Their legend ran into the next card once a month had a holiday and another a closure."""
    from hari_lari_analytics.presentation.components import load_components
    from hari_lari_analytics.presentation.reports import load_reports

    monthly = load_reports(load_components())["monthly"]
    page = next(p for p in monthly.spec.plain_pages() if p.id == "categories")
    slot = next(s for s in page.slots if s.component == "category_group_trend")
    assert slot.with_["visual"]["events"] is False


@pytest.mark.parametrize(
    ("n", "text"), [(1, "1st"), (2, "2nd"), (3, "3rd"), (4, "4th"), (11, "11th"), (22, "22nd")]
)
def test_ordinals(n, text):
    assert formats.ordinal(n) == text


# --- the usual level --------------------------------------------------------------------------


def test_the_usual_level_is_the_average_of_the_same_weekday_before(ctx):
    result = daily(ctx, window="L7D", buckets_before=28)
    df = result.df.copy()
    days = pd.date_range(end=pd.Timestamp(LAST_SALE), periods=35)
    df = pd.DataFrame({
        "bucket": days, "is_total": False, "net_sales": [float(d.day_of_week) for d in days],
        "n_orders": 50, "trading_days": 1, "in_window": [i >= 28 for i in range(35)],
    })  # fmt: skip
    df.loc[34, "net_sales"] = 10.0  # the last day, a Tuesday (1): its usual level is 1
    df.loc[[5, 12, 19], "trading_days"] = 0  # one weekday was closed in three of the four weeks
    out = apply("usual_level", {}, result.replace(df), TransformContext(REG, ctx.calendar))
    assert len(out.df) == 7
    last = out.df.iloc[-1]
    assert (last["prior_net_sales"], last["net_sales_delta"]) == (1.0, 9.0)
    assert out.df["prior_net_sales"].isna().tolist() == [False] * 5 + [True, False]
    assert out.meta.compare_ok and out.meta.window.compare_label == "its usual level"


def test_the_usual_level_brings_its_own_comparison(ctx):
    context = TransformContext(REG, ctx.calendar)
    with pytest.raises(TransformError, match="compare: none"):
        apply("usual_level", {}, daily(ctx, window="L7D", compare="prior"), context)


# --- the new items ------------------------------------------------------------------------------


def test_the_new_items_are_those_first_sold_in_the_window(ctx):
    q = Query(model="fct_sales_lines", dimensions=["adjusted_item", "item_first_sale_date"],
              metrics=["net_sales"], window="L2D")  # fmt: skip
    result = run_query(ctx.con, q, REG)
    context = TransformContext(REG, ctx.calendar)
    first = dict(ctx.con.execute("select adjusted_item, first_sale_date from dim_items").fetchall())
    new = apply("first_sold", {}, result, context)
    assert set(new.df["adjusted_item"]) == {
        i for i in result.df["adjusted_item"] if first[i] and first[i] >= date(2026, 10, 12)
    }
    assert len(apply("first_sold", {"days": 28}, result, context).df) == len(result.df)
    label = present(new).rows[0]["item_first_sale_date"].text
    assert label in {"12 Oct", "13 Oct"}


# --- the stacked trend ---------------------------------------------------------------------------


def test_the_stacked_trend_shows_the_groups_and_the_totals(ctx):
    chart = component(
        """
query: {model: fct_sales_lines, dimensions: [bucket, category_group_level_1],
        metrics: [net_sales], window: L14D, grain: day, totals: true}
visual: {type: stacked_trend}
"""
    )
    drawn = strings(render(chart, ctx))
    assert {"Food", "Drinks", "Open price & other"} <= set(drawn)
    assert "100k" in drawn  # the total of Mon 12 Oct


def test_a_group_keeps_its_colour_whatever_the_order_of_the_result(ctx):
    q = Query(model="fct_sales_lines", dimensions=["bucket", "category_group_level_1"],
              metrics=["net_sales"], window="L14D", grain="day", totals=True)  # fmt: skip
    result = run_query(ctx.con, q, REG)
    order = _member_order(result, "category_group_level_1", ["unmapped", "drink", "food"])
    assert order == [("food", 0), ("drink", 1), ("unmapped", 3)]


def test_the_stacked_trend_needs_a_breakdown_and_totals(ctx):
    from hari_lari_analytics.presentation.components import ComponentError

    text = """
query: {model: fct_sales_lines, dimensions: [%s], metrics: [net_sales], window: L14D%s}
visual: {type: stacked_trend}
"""
    with pytest.raises((ComponentError, VisualError), match="one more dimension"):
        component(text % ("bucket", ", totals: true")).bind()
    with pytest.raises((ComponentError, VisualError), match="totals: true"):
        component(text % ("bucket, category_group_level_1", "")).bind()


# --- the lists to act on -------------------------------------------------------------------------


def notes(ctx, source, **options) -> list[str]:
    return execute(SourceQuery(source=source, options=options), ctx).df["note"].tolist()


def test_to_do_has_the_cash_of_the_day(ctx):
    assert notes(ctx, "to_do")[0] == "Cash to match in the till: 0 IDR in 0 orders"
    monday = QueryContext.create(connect(api_tables(), SEEDS, date(2026, 10, 5)))
    assert notes(monday, "to_do")[0] == "Cash to match in the till: 30,000 IDR in 1 order"


def test_look_ahead_names_the_events_or_says_there_are_none(ctx):
    events = pd.DataFrame(
        [(date(2026, 10, 15), date(2026, 10, 16), "closure", "Staff trip")],
        columns=["date_from", "date_to", "kind", "name"],
    )
    seeds = Seeds(SEEDS.item_aliases, SEEDS.category_groups, events)
    ahead = QueryContext.create(connect(api_tables(), seeds, LAST_SALE))
    assert notes(ahead, "look_ahead")[0] == "Thu 15 Oct to Fri 16 Oct: Staff trip (closure)"
    assert notes(ahead, "look_ahead", days=1)[0].startswith("No holiday, closure or promotion")


def test_look_ahead_lists_the_stock_at_zero_or_below_to_check(ctx):
    order, check = notes(ctx, "look_ahead")[1:]
    assert order == "Reorder: Latte-Cold (3)"
    assert check == (
        "Stock discrepancy, recount and reorder if needed: Focaccia Tomato (-7), Latte-Hot (0)"
    )


def test_unsold_items_are_live_and_without_a_sale_in_the_window(ctx):
    live = {i for (i,) in ctx.con.execute(
        "select adjusted_item from dim_items where is_live and category_group_level_1 = 'drink' "
        "and adjusted_item not in (select adjusted_item from fct_sales_lines "
        "where sale_date = '2026-10-13' and not is_refund)").fetchall()}  # fmt: skip
    said = notes(ctx, "unsold_items", window="L1D", groups=["drink"])
    assert said[0].startswith(f"{len(live)} item") and "did not sell" in said[0]


# --- the Google rating ---------------------------------------------------------------------------


def rating_ctx(rows):
    rating = pd.DataFrame(rows, columns=["date", "rating", "reviews"])
    seeds = Seeds(SEEDS.item_aliases, SEEDS.category_groups, SEEDS.calendar_events, rating)
    return QueryContext.create(connect(api_tables(), seeds, LAST_SALE))


def test_the_rating_is_the_latest_in_the_window_against_the_one_before():
    ctx = rating_ctx(
        [(date(2026, 8, 31), 4.7, 18), (date(2026, 9, 30), 4.8, 21), (date(2026, 10, 9), 5.0, 30)]
    )
    row = execute(SourceQuery(source="google_rating", options={"window": "L1M"}), ctx).df.iloc[0]
    assert (row.google_rating, row.google_reviews, row.google_reviews_delta) == (4.8, 21, 3)


def test_without_a_file_the_rating_is_empty_and_the_run_goes_on(ctx, tmp_path):
    result = execute(SourceQuery(source="google_rating"), ctx)
    assert result.meta.empty and pd.isna(result.df.iloc[0].google_rating)
    assert load_google_rating(tmp_path / "google_rating.csv").empty


@pytest.mark.parametrize(
    ("row", "message"),
    [
        ("30.11.2026,4.8,21", "'date' must be a date"),
        ("2026-11-30,48,21", "'rating' must be a number from 1 to 5"),
        ("2026-11-30,4.8,2.5", "'reviews' must be a whole number"),
        ("2026-11-30,4.8,21\n2026-11-30,4.9,22", "a date is listed more than once"),
    ],
)
def test_a_wrong_rating_file_fails_and_says_why(tmp_path, row, message):
    path = tmp_path / "google_rating.csv"
    path.write_text(f"date,rating,reviews\n{row}\n")
    with pytest.raises(InputError, match=message):
        load_google_rating(path)
