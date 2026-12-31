"""Lists to act on: `to_do` (the day's jobs), `look_ahead` (the calendar and the stock of the next
days) and `unsold_items` (what is on the menu and does not sell). Each gives short notes."""

from __future__ import annotations

from datetime import timedelta

import pandas as pd

from hari_lari_analytics.analysis.queries import NoOptions, QueryContext, _Strict, query
from hari_lari_analytics.analysis.result import Result, ResultMeta
from hari_lari_analytics.analysis.windows import resolve
from hari_lari_analytics.core.project import project

NAMES = 5  # the names a note writes before "and n more"
CHECK_NAMES = 20  # the same for the stock to check, which is a list to walk along the shelf
CASH = "Cash"
# not items of the menu: the open-price entry and what the catalog holds without a category
NOT_MENU = ("Uncategorized", "Other", "Custom Amount")


def _notes(rows: list[tuple[str, str]]) -> Result:
    df = pd.DataFrame(rows, columns=["kind", "note"])
    return Result(df, ResultMeta(shape="rows", window=None, empty=df.empty))


def _listed(names: list[str], most: int = NAMES) -> str:
    more = len(names) - most
    return ", ".join(names[:most]) + (f" and {more} more" if more > 0 else "")


def _items(n: int) -> str:
    return "1 item" if n == 1 else f"{n} items"


def _stock(ctx: QueryContext, *statuses: str) -> list[str]:
    """The item-variants with one of these stock statuses and their stock, lowest first."""
    rows = ctx.con.execute(
        "select adjusted_item_variant, in_stock from fct_stock "
        "where list_contains(?, stock_status) order by in_stock, adjusted_item_variant",
        [list(statuses)],
    ).fetchall()
    return [f"{name} ({int(n)})" for name, n in rows]


def _day_stock_notes(ctx: QueryContext) -> list[tuple[str, str]]:
    """What to order (at or below the alert-at quantity) and what to count again: a negative
    stock means more was sold than counted in, so it says nothing about the shelf."""
    notes = []
    if order := _stock(ctx, "out", "low"):
        notes.append(("order", f"Reorder: {_listed(order)}"))
    if negative := _stock(ctx, "negative"):
        text = f"Recount: {_items(len(negative))} below zero in Moka, such as "
        notes.append(("recount", text + ", ".join(negative[:2])))
    return notes


def _week_stock_notes(ctx: QueryContext) -> list[tuple[str, str]]:
    """What to order (low, but in stock) and, by name, every item at zero or below: the shelf is
    empty or Moka's count is wrong, so someone has to look before ordering."""
    notes = []
    if order := _stock(ctx, "low"):
        notes.append(("order", f"Reorder: {_listed(order)}"))
    if check := _stock(ctx, "negative", "out"):
        text = "Stock discrepancy, recount and reorder if needed: "
        notes.append(("stock_check", text + _listed(check, CHECK_NAMES)))
    return notes


@query("to_do")
def to_do(ctx: QueryContext, options: NoOptions) -> Result:
    """The jobs the day before leaves: the cash that should be in the till, what to reorder and
    what to recount. The stock is Moka's count at the extraction."""
    settings = project()
    cash, receipts = ctx.con.execute(
        "select coalesce(sum(net_sales), 0), count(*) from fct_orders "
        "where sale_date = ? and payment_type = ?",
        [ctx.calendar.anchor, CASH],
    ).fetchone()
    amount = settings.numbers.number(cash, settings.currency.decimals)
    text = f"Cash to match in the till: {amount} {settings.currency.code}"
    rows = [("cash", f"{text} in {receipts} order{'' if receipts == 1 else 's'}")]
    return _notes(rows + _day_stock_notes(ctx))


class LookAheadOptions(_Strict):
    days: int = 7  # how many days after the anchor


@query("look_ahead", LookAheadOptions)
def look_ahead(ctx: QueryContext, options: LookAheadOptions) -> Result:
    """The holidays, closures and promotions of the next days (config/calendar_events.csv) and
    what to reorder for them, and the items at zero or below to check."""
    start = ctx.calendar.anchor + timedelta(days=1)
    end = ctx.calendar.anchor + timedelta(days=options.days)
    events = ctx.con.execute(
        "select greatest(date_from, ?), date_to, kind, name from seed_calendar_events "
        "where date_from <= ? and date_to >= ? order by 1, name",
        [start, end, start],
    ).fetchall()
    rows = []
    for first, last, kind, name in events:
        until = f" to {last:%a %-d %b}" if last > first else ""
        rows.append(("event", f"{first:%a %-d %b}{until}: {name} ({kind})"))
    if not rows:
        span = f"{start:%-d %b} to {end:%-d %b}"
        rows.append(("event", f"No holiday, closure or promotion in the calendar, {span}"))
    return _notes(rows + _week_stock_notes(ctx))


class UnsoldOptions(_Strict):
    window: str = "L1M"
    groups: list[str] = ["food", "drink", "consignment"]  # category_group_level_1


@query("unsold_items", UnsoldOptions)
def unsold_items(ctx: QueryContext, options: UnsoldOptions) -> Result:
    """The items of today's menu without a sale in the window, by category, most first: what to
    promote or take off. The catalog is a snapshot of the extraction: an item first sold after the
    window is left out, one added since and never sold is in."""
    window = resolve(options.window, ctx.calendar, "none").current
    rows = ctx.con.execute(
        f"""
        select i.adjusted_category, list(i.adjusted_item order by i.adjusted_item), count(*) as n
        from dim_items as i
        where i.is_live
            and i.adjusted_category not in ({", ".join("?" for _ in NOT_MENU)})
            and list_contains(?, i.category_group_level_1)
            and (i.first_sale_date is null or i.first_sale_date <= ?)
            and not exists (
                select 1 from fct_sales_lines as l
                where l.adjusted_item = i.adjusted_item and not l.is_refund
                    and l.sale_date between ? and ?
            )
        group by i.adjusted_category
        order by n desc, i.adjusted_category
        """,
        [*NOT_MENU, options.groups, window.end, window.start, window.end],
    ).fetchall()
    notes = [(cat, f"{cat} ({n}): {_listed(names, 3)}") for cat, names, n in rows]
    if notes:
        total = sum(n for *_, n in rows)
        notes.insert(0, ("total", f"{_items(total)} in {len(rows)} categories did not sell"))
    return _notes(notes)
