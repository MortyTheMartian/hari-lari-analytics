"""Text visuals: `notes_card` (a list of rows as short notes), `insights` (the sentences of the
insight engine) and `banner` (the verdict of a page). All have a plain-text form for the message
text."""

from __future__ import annotations

from pydantic import Field

from hari_lari_analytics.analysis.compiler import Query
from hari_lari_analytics.analysis.result import Result
from hari_lari_analytics.presentation.present import Row, present
from hari_lari_analytics.presentation.visuals import (
    ALL_SHAPES,
    POINT,
    Area,
    DrawContext,
    Options,
    VisualError,
    base,
    visual,
    wrap,
)

LINE = 1.45  # line height, in font sizes


def _draw_items(area: Area, items: list[tuple[str, str, list[str]]], hidden: int = 0) -> None:
    """Items from the top: a mark in its colour, then the wrapped lines of the item. The items
    that do not fit, and `hidden` more, are counted in a last line."""
    theme = area.theme
    step = area.points_y(theme.size("body") * LINE)
    indent = area.points_x(theme.size("body") * 1.3)
    room = max(int(1 / step), 1)
    y, used, drawn = 1.0, 0, 0
    for mark, color, lines in items:
        left = len(items) - drawn + hidden
        if used + len(lines) > room - (1 if left > 1 else 0):
            break
        area.text(0, y, mark, role="body", color=color, va="top")
        for line in lines:
            area.text(indent, y, line, role="body", va="top")
            y -= step
            used += 1
        drawn += 1
    more = len(items) - drawn + hidden
    if more:
        area.text(0, y, f"… and {more} more", role="small", color="muted", va="top")


# --- notes_card ----------------------------------------------------------------------------


class NotesCardOptions(Options):
    column: str  # the column written as the note (a dimension, a metric or a source column)
    before: str | None = None  # a column written in front, such as the day
    after: str | None = None  # a column written behind, such as the amount
    empty: str = "Nothing to note"
    max_items: int = Field(default=5, ge=1)


def _notes_check(options: NotesCardOptions, query, shape, registry) -> None:
    if not isinstance(query, Query):
        return  # a Python source's columns are known only when it runs
    have = [*query.dimensions, *query.metrics]
    named = [c for c in (options.column, options.before, options.after) if c is not None]
    missing = [c for c in named if c not in have]
    if missing:
        raise VisualError(
            f"visual notes_card: {', '.join(missing)} is not a column of the query "
            f"({', '.join(have)})"
        )


def _note(row: Row, options: NotesCardOptions) -> str:
    parts = [row[c].text for c in (options.before, options.column, options.after) if c]
    return " · ".join(p for p in parts if p)


def _note_rows(result: Result, options: NotesCardOptions) -> list[Row]:
    for c in (options.column, options.before, options.after):
        if c is not None and c not in result.df:
            raise VisualError(f"visual notes_card: the result has no column {c}")
    return [r for r in present(result).rows if r.kind != "total"]


def _notes_text(result: Result, options: NotesCardOptions, ctx: DrawContext) -> list[str]:
    rows = _note_rows(result, options)
    if not rows:
        return [options.empty]
    lines = [_note(r, options) for r in rows[: options.max_items]]
    if len(rows) > options.max_items:
        lines.append(f"… and {len(rows) - options.max_items} more")
    return lines


def _notes_height(area: Area, result: Result, options: NotesCardOptions, ctx: DrawContext) -> float:
    rows = _note_rows(result, options)
    shown = rows[: options.max_items]
    lines = sum(len(wrap(_note(r, options), area, "body", 0.95)) for r in shown) or 1
    lines += len(rows) > len(shown)
    # a little more than the lines, or `_draw_items` counts one line too few in the room
    return (lines + 0.4) * area.theme.size("body") * LINE * POINT


@visual(
    "notes_card",
    NotesCardOptions,
    accepts=("rows", "series"),
    min_size=(0.2, 0.12),
    check=_notes_check,
    text=_notes_text,
    height=_notes_height,
)
def notes_card(area: Area, result: Result, options: NotesCardOptions, ctx: DrawContext) -> None:
    """A short list of notes, one per row (the anomalies, the closures): a column with an
    optional column before and after it."""
    rows = _note_rows(result, options)
    if not rows:
        area.text(0, 1, options.empty, color="muted", va="top")
        return
    shown = rows[: options.max_items]
    items = [("–", "muted", wrap(_note(r, options), area, "body", 0.95)) for r in shown]
    _draw_items(area, items, hidden=len(rows) - len(shown))


# --- insights ------------------------------------------------------------------------------


class InsightsOptions(Options):
    max_items: int = Field(default=5, ge=1)
    empty: str = "Nothing stands out"


def _insights_text(result: Result, options: InsightsOptions, ctx: DrawContext) -> list[str]:
    return [i.text for i in list(ctx.insights)[: options.max_items]] or [options.empty]


@visual(
    "insights",
    InsightsOptions,
    accepts=ALL_SHAPES,
    min_size=(0.25, 0.12),
    text=_insights_text,
)
def insights(area: Area, result: Result, options: InsightsOptions, ctx: DrawContext) -> None:
    """The insight sentences of the report or the component, ranked, each with a dot in the
    colour of its tone."""
    theme = area.theme
    shown = list(ctx.insights)[: options.max_items]
    if not shown:
        area.text(0, 1, options.empty, color="muted", va="top")
        return
    items = [("●", theme.tone_color(i.tone), wrap(i.text, area, "body", 0.95)) for i in shown]
    _draw_items(area, items)


# --- banner --------------------------------------------------------------------------------


class BannerOptions(Options):
    empty: str = "No verdict: too few orders or too short a history"
    card: bool = True  # draw the coloured card behind it


BANNER_PAD = 11  # points between the card's edge and the text
HEAD_STEP, MORE_STEP = 1.4, 1.5  # line steps, in the size of the role


def _banner_lines(area: Area, options: BannerOptions, ctx: DrawContext):
    """The first sentence as the headline and the others under it, wrapped to the width."""
    said = [i.text for i in ctx.insights] or [options.empty]
    width = 1 - 2 * area.points_x(BANNER_PAD)
    head = wrap(said[0], area, "card_title", width * 0.94)  # semibold is wider than the estimate
    return head, [line for text in said[1:] for line in wrap(text, area, "body", width)]


def _banner_height(area: Area, result: Result, options: BannerOptions, ctx: DrawContext) -> float:
    head, more = _banner_lines(area, options, ctx)
    title, body = area.theme.size("card_title"), area.theme.size("body")
    text = len(head) * title * HEAD_STEP + len(more) * body * MORE_STEP
    return (text + 2 * BANNER_PAD - title * (HEAD_STEP - 1)) * POINT


@visual(
    "banner",
    BannerOptions,
    accepts=ALL_SHAPES,
    min_size=(0.25, 0.06),
    text=lambda result, options, ctx: [i.text for i in ctx.insights] or [options.empty],
    height=_banner_height,
    speaks=True,
)
def banner(area: Area, result: Result, options: BannerOptions, ctx: DrawContext) -> None:
    """The verdict of a page: the component's best sentence large on a coloured card, the next
    one small under it. Green for good, orange for bad, dark for a normal period."""
    theme = area.theme
    tone = ctx.insights[0].tone if ctx.insights else None
    color = {"good": "good", "bad": "bad", "neutral": "text"}.get(tone or "", "muted")
    if options.card:
        base.card(area.fig, theme.palette, *area.rect, fill=theme.color(color))
    head, more = _banner_lines(area, options, ctx)
    x, y = area.points_x(BANNER_PAD), 1 - area.points_y(BANNER_PAD)
    for line in head:
        area.text(x, y, line, role="card_title", color="card", weight="semibold", va="top")
        y -= area.points_y(theme.size("card_title") * HEAD_STEP)
    for line in more:
        area.text(x, y, line, role="body", color="card", va="top")
        y -= area.points_y(theme.size("body") * MORE_STEP)
