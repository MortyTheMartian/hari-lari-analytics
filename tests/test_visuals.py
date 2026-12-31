"""The visuals (plan 8.1 and 8.2): the registry and the loader's check of a component's visual,
and every visual drawn on the fixture, with the small-sample and calendar-event marks."""

from __future__ import annotations

import dataclasses
import io
from pathlib import Path

import matplotlib
import pytest
import yaml
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.colors import to_rgb
from matplotlib.lines import Line2D
from matplotlib.patches import Wedge
from matplotlib.text import Text
from pydantic import ValidationError

from hari_lari_analytics.analysis.queries import QueryContext
from hari_lari_analytics.presentation import layouts, visuals
from hari_lari_analytics.presentation.components import (
    ComponentError,
    load_components,
    parse_component,
)
from hari_lari_analytics.presentation.facets import run_facets
from hari_lari_analytics.presentation.visuals import base, charts
from hari_lari_analytics.presentation.visuals.theme import DEFAULT_THEME, PHONE, TOKENS
from hari_lari_analytics.warehouse.db import connect

from .api_fixture import api_tables
from .test_models import LAST_SALE, SEEDS

FIXTURES = Path(__file__).parent / "fixtures" / "components"


@pytest.fixture(scope="module")
def ctx():
    return QueryContext.create(connect(api_tables(), SEEDS, LAST_SALE))


@pytest.fixture(autouse=True)
def theme_rc():
    with matplotlib.rc_context(DEFAULT_THEME.rc()):
        yield


def component(text: str, name: str = "example"):
    raw = {"id": name, "title": name.replace("_", " "), **yaml.safe_load(text)}
    return parse_component(raw, f"components/{name}.yml")


def render(comp, ctx, params=None, insights=()):
    """Draw a component's facets into a card on an A4 page; return the page."""
    facets = run_facets(comp, ctx, params)
    spec = comp.bind(params).spec
    fig = visuals.page()
    area = visuals.card(visuals.Area(fig, (0.035, 0.07, 0.93, 0.78)), comp.id, "hint")
    layout = spec.facet.layout if spec.facet else "row"
    visuals.draw_facets(spec.visual.type, spec.visual.options, area, facets, layout, insights)
    FigureCanvasAgg(fig).print_png(io.BytesIO())  # draws every artist
    return fig


def texts(fig) -> list[Text]:
    return [t for t in fig.findobj(Text) if t.get_text()]


def strings(fig) -> list[str]:
    return [t.get_text() for t in texts(fig)]


# --- every visual on the fixture ------------------------------------------------------------

CASES = {
    "banner": """
query: {model: fct_orders, dimensions: [bucket], metrics: [net_sales], window: L14D, grain: day}
visual: {type: banner}
""",
    "stacked_trend": """
query: {model: fct_sales_lines, dimensions: [bucket, category_group_level_1],
        metrics: [net_sales], window: L14D, grain: day, totals: true}
visual: {type: stacked_trend}
""",
    "kpi_card": """
query: {model: fct_sales_lines, metrics: [net_sales, orders, aov], window: L14D, compare: prior}
facet: {by: metric, layout: grid(1x3)}
visual: {type: kpi_card}
""",
    "kpi_card_series": """
query: {model: fct_orders, dimensions: [bucket], metrics: [net_sales], window: L14D,
        totals: true}
visual: {type: kpi_card, sparkline: true}
""",
    "summary_card": """
params: {period: L14D}
query: {model: fct_orders, metrics: [net_sales, orders], window: $period, compare: prior}
facet: {by: period, values: [WTD, L14D, full], layout: row}
visual: {type: summary_card}
""",
    "text_line": """
query: {model: fct_orders, metrics: [net_sales, orders], window: L14D}
visual: {type: text_line}
""",
    "table": """
query: {model: fct_sales_lines, dimensions: [adjusted_category],
        metrics: [net_sales, share, orders, penetration], window: L14D, compare: prior,
        totals: true}
visual: {type: table, bars: [share], deltas: {penetration: delta}, prior: [net_sales],
         bold: [net_sales], rank: true}
""",
    "table_metrics": """
query: {model: fct_sales_lines, metrics: [net_sales, orders, aov], window: L14D, compare: prior}
visual: {type: table}
""",
    "bar_trend": """
query: {model: fct_orders, dimensions: [bucket], metrics: [net_sales, orders], window: L14D,
        compare: prior}
transforms: [growth_vs_previous]
visual: {type: bar_trend, metric: net_sales, line: orders, highlight: {top: 2}}
""",
    "hbar": """
query: {model: fct_sales_lines, dimensions: [adjusted_category], metrics: [net_sales],
        window: L14D, compare: prior}
visual: {type: hbar, highlight: {top: 1}}
""",
    "dot_plot": """
query: {model: fct_sales_lines, dimensions: [adjusted_category], metrics: [penetration],
        window: L14D, compare: prior}
visual: {type: dot_plot}
""",
    "stacked_share_bar": """
query: {model: fct_orders, dimensions: [payment_type], metrics: [share, orders], window: L14D}
visual: {type: stacked_share_bar, details: [orders]}
""",
    "pie": """
query: {model: fct_sales_lines, metrics: [gross_sales, net_sales, discounts, refunds, net_of_gross,
        discount_rate, refunds_of_gross], window: L14D}
visual: {type: pie, whole: gross_sales, parts: {net_sales: net_of_gross, discounts: discount_rate,
         refunds: refunds_of_gross}}
""",
    "heatmap": """
query: {model: fct_orders, dimensions: [weekday, hour_of_day], metrics: [orders], window: L14D}
transforms: [per_trading_day, {pivot: {rows: weekday, columns: hour_of_day}}]
visual: {type: heatmap}
""",
    "scatter_quadrant": """
query: {model: fct_sales_lines, dimensions: [adjusted_item], metrics: [items_sold, avg_item_price],
        window: L14D}
transforms: [{classify: {mode: quadrants, x: items_sold, y: avg_item_price}}]
visual: {type: scatter_quadrant, x: items_sold, y: avg_item_price}
""",
    "waterfall": """
query: {model: fct_orders, metrics: [aov], window: L14D, compare: prior}
transforms: [{decompose: {identity: aov_basket}}]
visual: {type: waterfall}
""",
    "notes_card": """
query: {source: notes}
visual: {type: notes_card, column: note, before: kind, empty: No notes}
""",
    "insights": """
query: {model: fct_orders, metrics: [net_sales], window: L14D}
visual: {type: insights}
""",
}


def test_every_visual_has_a_case():
    assert {yaml.safe_load(c)["visual"]["type"] for c in CASES.values()} == set(visuals.VISUALS)


@pytest.mark.parametrize("name", sorted(CASES))
def test_every_visual_draws_on_the_fixture(name, ctx):
    fig = render(component(CASES[name], name), ctx)
    assert texts(fig), "the visual drew nothing"


@pytest.mark.parametrize("path", sorted(FIXTURES.glob("*.yml")), ids=lambda p: p.stem)
def test_the_fixture_components_draw(path, ctx):
    comp = load_components(FIXTURES)[path.stem]
    params = {"category": "Coffee"} if path.stem == "category_trend" else None
    render(comp, ctx, params)


def test_the_packaged_components_draw(ctx):
    for comp in load_components().values():
        if comp.bind(None).spec.visual is not None:  # `lines_export` is for the workbook
            render(comp, ctx)


# --- what the visuals show ------------------------------------------------------------------


def test_small_rows_are_grey_with_their_n(ctx):
    fig = render(component(CASES["table"], "table"), ctx)
    muted = DEFAULT_THEME.color("muted")
    small = [t for t in texts(fig) if "n=" in t.get_text()]
    assert small, "no row carries its n"
    assert all(t.get_color() == muted for t in small)


def with_comparison(result, n: int):
    """The result with a valid comparison: orders up 50% on every row, `n` orders on each side
    (the fixture has no valid comparison)."""
    df = result.df.copy()
    df["prior_orders"] = df["orders"] / 1.5
    df["orders_change"] = 0.5
    df["orders_delta"] = df["orders"] - df["prior_orders"]
    for c in ("n_orders", "prior_n_orders"):
        df[c] = n
    window = dataclasses.replace(result.meta.window, compare_ok=True)
    return result.replace(df, window=window)


@pytest.mark.parametrize(("n", "coloured"), [(5, False), (500, True)])
def test_a_change_is_coloured_unless_its_sample_is_small(ctx, n, coloured):
    comp = component(CASES["table"], "table")
    result = with_comparison(run_facets(comp, ctx)[0].result, n)
    fig = visuals.page()
    options = {"columns": ["orders"], "deltas": {"orders": "change"}}
    visuals.draw("table", options, visuals.Area(fig, (0.05, 0.05, 0.9, 0.9)), result)
    changes = [t for t in texts(fig) if t.get_text() == "+50.0%"]
    assert changes
    good = DEFAULT_THEME.color("good")
    assert all((t.get_color() == good) is coloured for t in changes)


def test_calendar_events_are_on_the_meta_and_marked(ctx):
    comp = component(CASES["bar_trend"], "bar_trend")
    result = run_facets(comp, ctx)[0].result
    kinds = {e.kind for e in result.meta.events}
    assert {"holiday", "closure", "promotion"} <= kinds
    fig = render(comp, ctx)
    marks = [m for m in fig.findobj(Line2D) if m.get_marker() == "^"]
    assert {m.get_color() for m in marks} >= {
        DEFAULT_THEME.color("holiday"),
        DEFAULT_THEME.color("promotion"),
    }
    assert {"holiday", "promotion"} <= set(strings(fig))


def test_a_query_without_time_has_no_events(ctx):
    result = run_facets(component(CASES["hbar"], "hbar"), ctx)[0].result
    assert result.meta.events == ()


def test_the_waterfall_says_when_there_is_no_valid_comparison(ctx):
    fig = render(component(CASES["waterfall"], "waterfall"), ctx)
    assert any(s.startswith("No valid comparison") for s in strings(fig))


def test_an_empty_window_says_no_sales(ctx):
    text = CASES["hbar"].replace("window: L14D", "window: L14D, where: {adjusted_category: Nope}")
    fig = render(component(text, "hbar"), ctx)
    assert visuals.EMPTY_TEXT in strings(fig)


def test_the_table_ranks_and_ends_with_the_total(ctx):
    fig = render(component(CASES["table"], "table"), ctx)
    labels = strings(fig)
    assert any(s.lstrip().startswith("1  ") for s in labels)
    assert "Total" in labels


def test_a_filled_table_spreads_its_rows_over_the_area(ctx):
    result = run_facets(component(CASES["table_metrics"], "table_metrics"), ctx)[0].result

    def table_height(fill: bool) -> float:
        fig = visuals.page()
        visuals.draw("table", {"fill": fill}, visuals.Area(fig, (0.05, 0.05, 0.4, 0.9)), result)
        (ax,) = fig.axes
        return ax.get_position().height

    assert table_height(False) < 0.3  # four rows of at most 24 points each
    assert table_height(True) == pytest.approx(0.9)


@pytest.mark.parametrize("axis", [False, True])
def test_a_dot_plot_draws_its_percent_axis_beside_the_labels_when_asked(ctx, axis):
    result = run_facets(component(CASES["dot_plot"], "dot_plot"), ctx)[0].result
    fig = visuals.page()
    visuals.draw("dot_plot", {"axis": axis}, visuals.Area(fig, (0.05, 0.05, 0.4, 0.5)), result)
    FigureCanvasAgg(fig).print_png(io.BytesIO())
    (ax,) = fig.axes
    ticks = [t.get_text() for t in ax.get_xticklabels()]
    assert bool(ticks) is axis
    if axis:
        assert "0%" in ticks and all(t.endswith("%") and "." not in t for t in ticks)
    assert any("." in t.get_text() for t in ax.texts)  # the dots keep their labels


def wedges(fig) -> list[float]:
    """The share of the circle of every slice of a pie."""
    return [(w.theta2 - w.theta1) / 360 for w in fig.findobj(Wedge)]


def draw_pie(result, options) -> list:
    fig = visuals.page()
    visuals.draw("pie", options, visuals.Area(fig, (0.05, 0.05, 0.18, 0.4)), result)
    return fig


def test_a_pie_splits_gross_sales_into_net_sales_discounts_and_refunds(ctx):
    fig = render(component(CASES["pie"], "pie"), ctx)
    parts = [213000 / 263000, 10000 / 263000, 40000 / 263000]
    assert sorted(wedges(fig)) == pytest.approx(sorted(parts), abs=1e-4)
    shown = strings(fig)
    assert {"Net Sales", "81.0%", "213,000", "Discounts", "10,000", "Refunds", "40,000"} <= set(
        shown
    )
    assert {"Total gross sales", "263,000"} <= set(shown)


def test_a_pie_with_a_negative_part_is_a_note(ctx):
    comp = component(CASES["pie"], "pie")
    result = run_facets(comp, ctx)[0].result
    result = result.replace(result.df.assign(net_sales=-1000))  # more refunded than sold
    fig = draw_pie(result, comp.bind(None).spec.visual.options)
    assert strings(fig) == [charts.NEGATIVE_PART] and not wedges(fig)


def test_the_discount_pie_has_the_codes_only(ctx):
    comp = load_components()["discount_split"]
    fig = render(comp, ctx, {"period": "full"})
    assert wedges(fig) == pytest.approx([1])
    assert "FOUNDER25" in strings(fig) and "No discount" not in strings(fig)


def test_a_period_without_discounts_says_so(ctx):
    comp = load_components()["discount_split"]
    result = run_facets(comp, ctx, {"period": "full"})[0].result
    empty = result.replace(result.df.iloc[:0], empty=True)
    fig = draw_pie(empty, comp.bind(None).spec.visual.options)
    assert strings(fig) == ["No discounts in this period"]


@pytest.mark.parametrize(
    ("query", "visual", "message"),
    [
        ("metrics: [discounts, orders]", "parts: {discounts: orders}", "not a share"),
        (
            "metrics: [discounts, discount_share], dimensions: [discount_code]",
            "parts: {discounts: discount_share}, whole: discounts",
            "totals: true",
        ),
        (
            "metrics: [discounts, discount_share], dimensions: [discount_code], "
            "top: {n: 1, by: discounts}",
            "parts: {discounts: discount_share}",
            "other: true",
        ),
        (
            "metrics: [discounts, refunds, discount_share], dimensions: [discount_code]",
            "parts: {discounts: discount_share, refunds: discount_share}",
            "one amount",
        ),
    ],
)
def test_a_pie_that_is_not_a_whole_does_not_load(query, visual, message):
    text = f"""
query: {{model: fct_sales_lines, window: L14D, {query}}}
visual: {{type: pie, {visual}}}
"""
    with pytest.raises(ComponentError, match=message):
        component(text, "pie")


def test_long_names_give_the_items_the_room_of_the_other_columns(ctx):
    text = """
query: {model: fct_sales_lines, dimensions: [adjusted_item, item_added_date, item_first_sale_date],
        metrics: [net_sales], window: L14D}
visual: {type: table}
"""
    result = run_facets(component(text, "table"), ctx)[0].result
    name = "Christmas Hot Chocolate"
    result = result.replace(result.df.assign(adjusted_item=name))

    def shown(long_names: bool) -> list[str]:
        fig = visuals.page()
        options = {"style": "compact", "long_names": long_names}
        area = visuals.Area(fig, (0.05, 0.05, 0.36, 0.9))  # a phone card is about 4.2 inches
        visuals.draw("table", options, area, result)
        return strings(fig)

    assert not any(s.startswith(name) for s in shown(False))
    wide = shown(True)
    assert any(s.startswith(name) for s in wide)
    assert {"ADDED TO\nMENU", "FIRST\nSOLD"} <= set(wide)


def delta_bars(fig) -> list[tuple[float, tuple[float, ...]]]:
    """(width, colour) of every bar of the delta columns, one axes per row, in row order; a
    row without a bar gives (0, ())."""
    bars = []
    for ax in fig.axes[1:]:  # the first axes is the table's
        bars += [(p.get_width(), to_rgb(p.get_facecolor())) for p in ax.patches] or [(0, ())]
    return bars


def table_with_delta_bars(ctx, deltas=None):
    result = with_comparison(run_facets(component(CASES["table"], "table"), ctx)[0].result, 500)
    if deltas is not None:
        result = result.replace(result.df.assign(orders_delta=deltas))
    fig = visuals.page()
    options = {"columns": ["orders"], "delta_bars": ["orders"]}
    visuals.draw("table", options, visuals.Area(fig, (0.05, 0.05, 0.9, 0.9)), result)
    FigureCanvasAgg(fig).print_png(io.BytesIO())
    return fig


def test_delta_bars_draw_the_difference_around_zero_one_per_row_and_none_for_the_total(ctx):
    fig = table_with_delta_bars(ctx)  # orders_delta is a third of the orders on every row
    bars = delta_bars(fig)
    assert [w for w, _ in bars[:-1]] == pytest.approx([2 / 3, 1 / 3, 1 / 3, 1 / 3, 1 / 3])
    assert bars[-1] == (0, ())  # the total closes the table without a bar
    assert len({c for _, c in bars[:-1]}) == 1  # all up: one colour
    assert {tuple(ax.get_xlim()) for ax in fig.axes[1:]} == {fig.axes[1].get_xlim()}  # one scale
    assert fig.axes[1].get_xlim()[1] == pytest.approx(2 / 3 * 1.05)


def test_a_delta_bar_goes_left_and_in_the_bad_colour_when_the_metric_fell(ctx):
    fig = table_with_delta_bars(ctx, deltas=[2.0, -1.0, 0.0, 1.0, -2.0, 0.0])
    bars = delta_bars(fig)
    assert [w for w, _ in bars] == [2.0, -1.0, 0, 1.0, -2.0, 0]  # a zero draws no bar
    palette = DEFAULT_THEME.palette
    up, down = to_rgb(palette.primary), to_rgb(palette.negative)
    assert [c for _, c in bars[:5]] == [up, down, (), up, down]  # orders: up is good


def test_delta_bars_leave_the_text_of_small_rows_alone_but_draw_their_bar(ctx):
    comp = component(CASES["table"], "table")
    result = with_comparison(run_facets(comp, ctx)[0].result, 5)  # every sample is small
    fig = visuals.page()
    options = {"columns": ["orders"], "delta_bars": ["orders"]}
    visuals.draw("table", options, visuals.Area(fig, (0.05, 0.05, 0.9, 0.9)), result)
    assert len([ax for ax in fig.axes[1:] if ax.patches]) == 5  # a small row still gets its bar
    muted = DEFAULT_THEME.color("muted")
    small = [t for t in texts(fig) if "n=" in t.get_text()]
    assert small and all(t.get_color() == muted for t in small)


def test_a_highlight_names_the_largest_or_the_last_bar():
    values = [5.0, 9.0, 3.0, 7.0]
    assert charts._highlighted(values, None) == set()
    assert charts._highlighted(values, charts.Highlight(top=2)) == {1, 3}
    assert charts._highlighted(values, charts.Highlight(last=True)) == {3}
    assert charts._highlighted(values, charts.Highlight(top=1, last=True)) == {1, 3}
    assert charts._highlighted(values, charts.Highlight(top=1, last=False)) == {1}
    assert charts._highlighted([], charts.Highlight(last=True)) == set()
    with pytest.raises(ValidationError, match="highlight needs top or last"):
        charts.Highlight()


@pytest.mark.parametrize("visual", ["bar_trend", "hbar"])
def test_highlight_last_colours_only_the_last_bar(visual, ctx):
    text = CASES[visual].replace("highlight: {top: 2}", "highlight: {last: true}")
    text = text.replace("highlight: {top: 1}", "highlight: {last: true}")
    assert "last: true" in text
    fig = render(component(text, visual), ctx)
    bars = [p for ax in fig.axes for p in ax.patches if p.get_width() * p.get_height() > 0]
    mark = to_rgb(DEFAULT_THEME.color("highlight"))
    marked = [i for i, p in enumerate(bars) if to_rgb(p.get_facecolor()) == mark]
    assert marked == [len(bars) - 1]


def test_a_hint_that_fits_stays_on_one_line_and_costs_the_visual_nothing():
    fig = visuals.page()
    area = visuals.Area(fig, (0.05, 0.1, 0.9, 0.5))
    before = layouts.texts_of(fig)
    inner = visuals.card(area, "Title", "Net sales in IDR")
    assert [t.get_text() for t in layouts.drawn_texts(fig, before)] == ["Title", "Net sales in IDR"]
    px, py, head = visuals.card_inset(fig.get_size_inches(), True)
    assert inner.h == pytest.approx(area.h - head - py)


HINT = (
    "Net sales in IDR, orders below · the day of the report highlighted · "
    "not filtered by Payment type, Order type or Category"
)


def test_a_hint_longer_than_a_phone_card_wraps_instead_of_running_over():
    fig = visuals.page(size=PHONE)
    rect = (0.05, 0.1, 0.9, 0.5)
    before = layouts.texts_of(fig)
    inner = visuals.card(visuals.Area(fig, rect), "Title", HINT)
    drawn = layouts.drawn_texts(fig, before)
    lines = [t for t in drawn if t.get_text() != "Title"]
    assert len(lines) > 1 and " ".join(t.get_text() for t in lines) == HINT
    assert layouts.find_overflows(fig, [("card", rect, drawn)]) == []
    tops = [t.get_window_extent(FigureCanvasAgg(fig).get_renderer()).y1 for t in lines]
    assert tops == sorted(tops, reverse=True)  # one under the other, downwards from the title
    title = next(t for t in drawn if t.get_text() == "Title")
    assert lines[0].get_position()[1] < title.get_position()[1]
    # each line after the first takes room from the visual, never from the card's top
    one_line = visuals.card(visuals.Area(visuals.page(size=PHONE), rect), "Title", "Short")
    assert inner.h < one_line.h and inner.y == pytest.approx(one_line.y)
    assert inner.y + inner.h < one_line.y + one_line.h


def test_a_hint_wrapped_to_a_phone_card_would_have_run_over_unwrapped():
    fig = visuals.page(size=PHONE)
    rect = (0.05, 0.1, 0.9, 0.5)
    before = layouts.texts_of(fig)
    base.card(fig, DEFAULT_THEME.palette, *rect, "Title", HINT)  # the old drawing: one line
    found = layouts.find_overflows(fig, [("card", rect, layouts.drawn_texts(fig, before))])
    assert [f.sides for f in found] == [("right",)]


def test_a_line_break_in_a_hint_is_kept_and_each_line_wraps_on_its_own():
    fig = visuals.page(size=PHONE)
    area = visuals.Area(fig, (0.05, 0.1, 0.9, 0.5))
    assert visuals.hint_lines(area, "First\nSecond") == ["First", "Second"]
    one = visuals.hint_lines(area, HINT)
    assert visuals.hint_lines(area, f"{HINT}\n{HINT}") == one + one
    assert visuals.hint_lines(area, "") == [""]


def test_the_slot_of_a_phone_card_with_a_long_hint_leaves_less_for_the_visual_not_a_wider_card():
    narrow = visuals.Area(visuals.page(size=PHONE), (0.05, 0.1, 0.9, 0.5))
    wide = visuals.Area(visuals.page(), (0.05, 0.1, 0.9, 0.5))
    assert len(visuals.hint_lines(narrow, HINT)) > len(visuals.hint_lines(wide, HINT)) == 1


def test_a_note_sits_at_the_foot_and_leaves_the_area_above():
    fig = visuals.page()
    area = visuals.Area(fig, (0.05, 0.05, 0.9, 0.5))
    above = visuals.note(area, "First line.\nSecond line.")
    (text,) = texts(fig)
    assert text.get_text() == "First line.\nSecond line."
    assert text.get_color() == DEFAULT_THEME.color("muted")
    assert above.y > area.y
    assert above.y + above.h == pytest.approx(area.y + area.h)


def test_the_insights_visual_draws_the_sentences(ctx):
    class Sentence:
        def __init__(self, text, tone):
            self.text, self.tone = text, tone

    said = [Sentence("Orders rose 12% on the prior week.", "good"), Sentence("Quiet.", None)]
    fig = render(component(CASES["insights"], "insights"), ctx, insights=said)
    drawn = strings(fig)
    assert said[0].text in drawn
    dots = [t for t in texts(fig) if t.get_text() == "●"]
    assert dots[0].get_color() == DEFAULT_THEME.color("good")


# --- the plain-text forms -------------------------------------------------------------------


def test_text_forms(ctx):
    kpi = run_facets(component(CASES["kpi_card"], "kpi"), ctx)[0]
    line = visuals.plain_text("kpi_card", {}, kpi.result, visuals.DrawContext(metric="net_sales"))
    assert line[0].startswith("Net Sales: ")
    result = run_facets(component(CASES["text_line"], "line"), ctx)[0].result
    (text,) = visuals.plain_text("text_line", {}, result)
    assert " · Orders " in text
    notes = run_facets(component(CASES["notes_card"], "notes"), ctx)[0].result
    options = {"column": "note", "empty": "No notes"}
    assert visuals.plain_text("notes_card", options, notes) == ["No notes"]
    with pytest.raises(visuals.VisualError, match="no text form"):
        visuals.plain_text("heatmap", {}, result)


def test_the_text_form_of_a_table_has_one_line_per_row(ctx):
    stock = component("""
query: {model: fct_stock, dimensions: [stock_status, adjusted_item_variant],
        metrics: [stock_level, alert_at], where: {stock_status: [negative, out, low]}}
visual: {type: table}
""")
    result = run_facets(stock, ctx)[0].result
    assert visuals.plain_text("table", {}, result) == [
        "Negative · Focaccia Tomato: In stock -7 · Alert at 0",
        "Out of stock · Latte-Hot: In stock 0 · Alert at 5",
        "Low · Latte-Cold: In stock 3 · Alert at 5",
    ]
    nothing = component("""
query: {model: fct_stock, dimensions: [adjusted_item_variant], metrics: [stock_level],
        where: {stock_status: [ok], adjusted_item: [Latte]}}
visual: {type: table}
""")
    assert visuals.plain_text("table", {}, run_facets(nothing, ctx)[0].result) == ["No rows"]


# --- the registry and the loader's check ----------------------------------------------------


@pytest.mark.parametrize(
    ("visual", "match"),
    [
        ("{type: chart}", "unknown visual 'chart'"),
        ("{type: table, fontsize: 8}", "fontsize: Extra inputs are not permitted"),
        ("{type: table, bars: [aov]}", "bars: aov is not a metric of the query"),
        ("{type: table, columns: [orders], bold: [net_sales]}", "net_sales is styled but not in"),
        ("{type: table, deltas: {orders: delta}}", "deltas needs a comparison"),
        ("{type: table, delta_bars: [aov]}", "delta_bars: aov is not a metric of the query"),
        ("{type: table, delta_bars: [orders]}", "delta_bars needs a comparison"),
        (
            "{type: table, columns: [orders], delta_bars: [net_sales]}",
            "net_sales is styled but not in",
        ),
        ("{type: bar_trend, highlight: {}}", "highlight needs top or last"),
        ("{type: hbar, highlight: {top: 0}}", "top: Input should be greater than or equal to 1"),
        ("{type: heatmap}", "does not draw a result of shape rows"),
        ("{type: bar_trend, color: '#ff0000'}", "color: Input should be"),
        ("{type: stacked_share_bar}", "must be a share"),
        ("{type: hbar, metric: aov}", "metric: aov is not a metric of the query"),
        ("{type: kpi_card}", "does not draw a result of shape rows"),
    ],
)
def test_the_loader_checks_the_visual(visual, match):
    text = (
        "query: {model: fct_orders, dimensions: [payment_type], metrics: [net_sales, orders],"
        f" window: L6W}}\nvisual: {visual}"
    )
    with pytest.raises(ComponentError, match=match) as error:
        component(text)
    assert str(error.value).startswith("components/example.yml: visual: ")


def test_a_kpi_card_on_a_series_needs_totals():
    text = (
        "query: {model: fct_orders, dimensions: [bucket], metrics: [orders], window: L6W}\n"
        "visual: {type: kpi_card}"
    )
    with pytest.raises(ComponentError, match="totals: true"):
        component(text)


def test_a_visual_of_a_python_source_is_checked_for_its_options():
    with pytest.raises(ComponentError, match="max_items"):
        component("query: {source: notes}\nvisual: {type: notes_card, column: note, max_items: 0}")
    component("query: {source: notes}\nvisual: {type: notes_card, column: anything}")


SIZE_WORDS = ("size", "font", "width", "height", "dpi", "px", "pt", "inch")


def _properties(schema: dict, defs: dict):
    for name, prop in schema.get("properties", {}).items():
        yield name, prop
        ref = prop.get("$ref") or next(
            (a.get("$ref") for a in prop.get("anyOf", []) if "$ref" in a), None
        )
        if ref:
            yield from _properties(defs[ref.rsplit("/", 1)[1]], defs)


@pytest.mark.parametrize("name", sorted(visuals.VISUALS))
def test_options_say_what_to_show_never_how(name):
    """No option is a size or a colour value: colours are theme tokens (docs/components.md)."""
    schema = visuals.get(name).options.model_json_schema()
    defs = schema.get("$defs", {})
    for prop_name, prop in _properties(schema, defs):
        assert not any(w in prop_name.split("_") for w in SIZE_WORDS), prop_name
        enum = prop.get("enum")
        if prop_name == "color":
            assert enum and set(enum) <= set(TOKENS), prop_name
        assert not str(prop.get("default", "")).startswith("#"), prop_name


def test_the_registry_describes_every_visual():
    for spec in visuals.VISUALS.values():
        assert spec.description, spec.name
        assert spec.accepts, spec.name
        w, h = spec.min_size
        assert 0 < w <= 1 and 0 < h <= 1
