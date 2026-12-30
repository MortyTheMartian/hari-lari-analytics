"""Drawing a page: the chrome, then every slot into its rectangle, then the overflow check.

The PDF and the PNG pages both draw from here, so they show the same page. A page size that
fits its content (`PageSize.fit`) first gives up the room its slots leave empty.
"""

from __future__ import annotations

from collections.abc import Sequence

from matplotlib.figure import Figure

from hari_lari_analytics.presentation import layouts, visuals
from hari_lari_analytics.presentation.builder import PageRun, ReportRun, SlotRun
from hari_lari_analytics.presentation.layouts import Overflow, Rect
from hari_lari_analytics.presentation.reports import has_rules
from hari_lari_analytics.presentation.visuals import POINT, Area, DrawContext
from hari_lari_analytics.presentation.visuals.theme import PAGE_SIZES, PageSize, Theme


def empty_page_area(size: PageSize) -> Rect:
    f = layouts.frame(size)
    return (f.left, f.bottom, f.right - f.left, f.top - f.bottom)


def speaks(slot: SlotRun) -> bool:
    """The slot's visual draws the sentences of its own component (the verdict)."""
    return visuals.get(slot.slot.visual).speaks


def page_sentences(page: PageRun) -> list:
    """The page's sentences for a list of findings: those a verdict on the page does not say, each
    once (a group and its only subgroup can have the same name and figures)."""
    said = [i for s in page.slots if speaks(s) for i in s.insights]
    once = {}
    for insight in page.insights:
        if insight not in said:
            once.setdefault(insight.text, insight)
    return list(once.values())


QUIET = "✓ nothing stands out"
NO_COMPARISON = "no comparison"


def _sentences(slot: SlotRun) -> tuple[list, list[str]]:
    labelled = len(slot.facets) > 1
    return (
        [(i.text, i.tone) for i in slot.insights],
        [i.facet or "" if labelled else "" for i in slot.insights],
    )


def draw_slot(
    fig: Figure, theme: Theme, slot: SlotRun, insights: Sequence, rect: Rect | None = None
) -> None:
    """One slot: the card with the component's title and hint, its facets inside, the note at
    the foot and, with `insights: chart`, the chart's sentences above the note (under the cells
    of a slot without a card) or, for a chart whose rules say nothing, the tag in the card's
    header row. `insights` are the page's sentences, for the notes visuals; `rect` replaces
    the slot's rectangle (on a page that fits its content)."""
    rect = rect or slot.slot.rect
    area = Area(fig, rect, theme)
    if slot.slot.card:
        area = visuals.card(area, slot.title, slot.hint)
    if slot.note:
        area = visuals.note(area, slot.note)
    if speaks(slot):
        insights = slot.insights
    elif slot.draw_insights:
        if slot.insights:
            area = visuals.foot(area, *_sentences(slot))
        elif slot.slot.card and slot.status in ("quiet", "no_comparison"):
            tag = QUIET if slot.status == "quiet" else NO_COMPARISON
            visuals.quiet_tag(fig, theme, rect, tag)
    spec = slot.slot.bound.spec
    visual = spec.visual
    layout = spec.facet.layout if spec.facet else "row"
    visuals.draw_facets(visual.type, visual.options, area, slot.facets, layout, insights)


def slack(scratch: Figure, theme: Theme, slot: SlotRun, insights: Sequence) -> float:
    """The inches a slot leaves empty at its foot: the sentence lines kept free (`check_size`)
    that the chart did not need or, for a visual that measures its content, the room under
    it. Measured on a scratch page of the same size."""
    area = Area(scratch, slot.slot.rect, theme)
    if slot.slot.card:
        area = visuals.card(area, slot.title, slot.hint)
    if slot.note:
        area = visuals.note(area, slot.note)
    used = 0.0
    if speaks(slot):
        insights = slot.insights
    elif slot.draw_insights and slot.insights:
        used = visuals.foot_points(len(visuals.foot_lines(area, *_sentences(slot))), theme)
        area = area.sub(0, area.points_y(used), 1, max(1 - area.points_y(used), 0.05))
    unused = 0.0
    if slot.draw_insights and has_rules(slot.slot.bound):
        reserved = visuals.foot_points(visuals.FOOT_RESERVE_LINES, theme)
        unused = max(reserved - used, 0.0) * POINT
    visual = visuals.get(slot.slot.visual)
    if visual.height is not None and len(slot.facets) == 1:
        options = visuals.parse_options(visual.name, slot.slot.bound.spec.visual.options or {})
        ctx = DrawContext(theme, slot.facets[0].metric, slot.facets[0].label, insights)
        need = visual.height(area, slot.facets[0].result, options, ctx)
        return max(area.inches[1] - need, unused)
    return unused


def render_page(
    run: ReportRun, page: PageRun, theme: Theme, check_overflow: bool = True
) -> tuple[Figure, list[Overflow]]:
    """A page as a figure, and the texts that run over their slots."""
    size = PAGE_SIZES[run.report.spec.page]
    sentences = page_sentences(page)
    rects = [s.slot.rect for s in page.slots]
    if size.fit and page.page.empty_message is None:
        scratch = visuals.page(theme, size)
        room = [slack(scratch, theme, s, sentences) for s in page.slots]
        specs = [s.slot.spec for s in page.slots]
        grid, size = layouts.shrink_rows(page.page.grid, specs, room, size)
        rects = [layouts.slot_rect(grid, s, size) for s in specs]
    fig = visuals.page(theme, size)
    layouts.draw_chrome(
        fig, theme, run.report.kicker, page.page.title, page.chips, page.note, run.footer, size
    )
    if page.page.empty_message is not None:
        visuals.card(Area(fig, empty_page_area(size), theme), page.page.empty_message)
        return fig, []
    drawn = []
    for slot, rect in zip(page.slots, rects, strict=True):
        before = layouts.texts_of(fig)
        draw_slot(fig, theme, slot, sentences, rect)
        drawn.append((slot.slot.ref.where, rect, layouts.drawn_texts(fig, before)))
    overflows = layouts.find_overflows(fig, drawn) if check_overflow else []
    return fig, overflows
