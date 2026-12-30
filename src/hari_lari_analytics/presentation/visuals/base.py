"""The drawing building blocks of today's report: card, chips, text after text, sparkline, the
plottable table and its bar column, and the colour of a change.

They were methods of the PDF report before the component port and moved here unchanged (plan
8.1), as functions that take the palette.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from matplotlib.figure import Figure
from matplotlib.patches import FancyBboxPatch
from matplotlib.text import Annotation, Text
from plottable import ColumnDefinition, Table
from plottable.plots import bar

from hari_lari_analytics.presentation.formats import pct
from hari_lari_analytics.presentation.visuals.theme import H, Palette, W


def change_color(p: Palette, value: float, up_is_good: bool = True) -> str:
    if pd.isna(value):
        return p.muted
    return p.primary if (value >= 0) == up_is_good else p.negative


def card(
    fig: Figure,
    p: Palette,
    x,
    y,
    w,
    h,
    title: str = "",
    hint: str = "",
    hint_step: float = 1.2,
    fill: str | None = None,  # a card in a colour (the verdict); default: the card colour
) -> None:
    fw, fh = fig.get_size_inches()
    fig.patches.append(
        FancyBboxPatch(
            (x, y),
            w,
            h,
            boxstyle=f"round,pad=0,rounding_size={0.008 * W / fw}",
            mutation_aspect=fw / fh,
            transform=fig.transFigure,
            facecolor=fill or p.card,
            edgecolor=fill or p.edge,
            linewidth=0.8,
            zorder=-10,
        )
    )
    left = x + 0.014 * W / fw
    if title:
        fig.text(left, y + h - 0.032 * H / fh, title, fontsize=10, fontweight="semibold")
    if hint:
        # a hint that wraps is one text per line: matplotlib aligns several lines on the baseline
        # of the last one, so a text of many lines would grow upwards into the title
        for k, line in enumerate(hint.split("\n")):
            top = y + h - 0.055 * H / fh
            fig.text(left, top - k * 7.5 * hint_step / 72 / fh, line, fontsize=7.5, color=p.muted)


def chips(
    fig: Figure,
    p: Palette,
    items: list[tuple[str, str]],
    at: tuple[float, float] = (0.965, 0.912),
    align: str = "right",
) -> None:
    """Pill-shaped labels in the header, from `at` (fractions of the page) to the left, or to
    the right with `align: left`; style is "fill", "line" or "muted"."""
    size, pad = 8, 0.75
    step = 2 * pad * size + 8
    leftward = align == "right"
    anchor = None
    for text, style in reversed(items) if leftward else items:
        color = {"fill": p.card, "line": p.text, "muted": p.muted}[style]
        kw = {
            "fontsize": size,
            "color": color,
            "fontweight": "semibold" if style == "fill" else "medium",
            "ha": align,
            "va": "center",
            "bbox": {
                "boxstyle": f"round,pad={pad},rounding_size={pad + 0.5}",
                "facecolor": p.primary if style == "fill" else p.card,
                "edgecolor": p.primary if style == "fill" else p.edge,
                "linewidth": 0.8,
            },
        }
        if anchor is None:
            anchor = fig.text(*at, text, **kw)
        else:
            anchor = Annotation(
                text,
                xy=(0 if leftward else 1, 0.5),
                xycoords=anchor,
                xytext=(-step if leftward else step, 0),
                textcoords="offset points",
                **kw,
            )
            fig.add_artist(anchor)


def after(fig: Figure, anchor: Text, text: str, gap: float = 4, **kw) -> Annotation:
    """Place `text` right after `anchor`, using its rendered extent."""
    artist = Annotation(
        text,
        xy=(1, 0),
        xycoords=anchor,
        xytext=(gap, 0),
        textcoords="offset points",
        va="bottom",
        **kw,
    )
    fig.add_artist(artist)
    return artist


def sparkline(fig: Figure, p: Palette, rect, values: np.ndarray) -> None:
    ax = fig.add_axes(rect)
    ax.fill_between(
        range(len(values)), values, values.min() * 0.9, color=p.primary, alpha=0.14, lw=0
    )
    ax.plot(values, color=p.primary, lw=1.2 if len(values) > 31 else 1.4)
    ax.scatter([len(values) - 1], [values[-1]], s=12, color=p.secondary, zorder=3)
    ax.axis("off")


def table(
    ax, p: Palette, df: pd.DataFrame, defs: list[ColumnDefinition], index: str, size=8.0
) -> Table:
    ax.set_axis_off()
    t = Table(
        df,
        ax=ax,
        index_col=index,
        column_definitions=defs,
        textprops={"fontsize": size, "color": p.text, "fontfamily": "Inter"},
        row_dividers=True,
        row_divider_kw={"linewidth": 0.5, "color": p.grid},
        col_label_divider_kw={"linewidth": 0.8, "color": p.muted},
        col_label_cell_kw={"facecolor": p.card},
        cell_kw={"facecolor": p.card, "edgecolor": "none"},
    )
    for cell in t.col_label_row.cells:
        cell.text.set_color(p.muted)
        cell.text.set_fontsize(6.8)
        cell.text.set_fontweight("semibold")
    for cell in getattr(t, "col_group_cells", {}).values():
        cell.text.set_color(p.text)
        cell.text.set_fontsize(7)
        cell.text.set_fontweight("semibold")
    return t


def change_bar(ax, val, vmax: float, up: str, down: str, zero: str, height: float = 0.42) -> None:
    """A bar from zero to the change, right for up and left for down, on a shared scale."""
    ax.axvline(0, color=zero, lw=0.6)
    if not pd.isna(val) and val != 0:
        ax.barh(0.5, val, left=0, height=height, color=up if val > 0 else down, lw=0)
    ax.set_xlim(-vmax * 1.05, vmax * 1.05)
    ax.set_ylim(0, 1)
    ax.axis("off")


def change_bar_column(
    p: Palette, name: str, vmax: float, width: float, up_is_good: bool, group: str | None
) -> ColumnDefinition:
    good, bad = p.primary, p.negative
    return ColumnDefinition(
        name,
        title="",
        group=group,
        width=width,
        plot_fn=change_bar,
        plot_kw={
            "vmax": vmax if vmax > 0 else 1,
            "up": good if up_is_good else bad,
            "down": bad if up_is_good else good,
            "zero": p.muted,
        },
    )


def bar_column(
    p: Palette, name: str, title: str, vmax: float, width: float, formatter=pct
) -> ColumnDefinition:
    return ColumnDefinition(
        name,
        title=title,
        width=width,
        plot_fn=bar,
        plot_kw={
            "xlim": (0, (vmax if vmax > 0 else 1) * 2.1),
            "color": p.primary,
            "annotate": True,
            "height": 0.42,
            "lw": 0,
            "formatter": formatter,
            "textprops": {"fontsize": 7.5, "color": p.text},
        },
    )
