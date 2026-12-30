"""The event report: which days an event is compared with, the numbers against hand-computed
averages, and the command `hari-lari-report event`."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import duckdb
import pytest

from hari_lari_analytics.analysis.queries import QueryContext, SourceQuery, execute
from hari_lari_analytics.analysis.queries.events import EventOptions, comparison_days, parse_hours
from hari_lari_analytics.analysis.windows import Calendar, DayEvent
from hari_lari_analytics.distribution.router import Router
from hari_lari_analytics.orchestration import report_cli
from hari_lari_analytics.semantic.registry import default_registry
from tests.fakes import ADMIN, GROUP, FakeChannel

MONDAY = date(2026, 11, 30)  # the event
FIRST = date(2026, 10, 1)


def days_before(*back: int) -> list[date]:
    return [MONDAY - timedelta(days=n) for n in back]


def make(sales: list[tuple], closed: tuple = (), events: tuple = ()) -> QueryContext:
    """A context on a small `fct_sales_lines`: (day, time, group, net sales, receipt) per line."""
    con = duckdb.connect()
    con.execute(
        "create table fct_sales_lines (sale_date date, sale_ts timestamp, hour_of_day bigint, "
        "category_group_level_1 varchar, net_sales bigint, receipt_nr varchar, "
        "counts_as_order boolean)"
    )
    for day, time, group, amount, receipt in sales:
        ts = datetime.fromisoformat(f"{day}T{time}")
        con.execute(
            "insert into fct_sales_lines values (?, ?, ?, ?, ?, ?, true)",
            [day, ts, ts.hour, group, amount, receipt],
        )
    every = [FIRST + timedelta(days=n) for n in range((MONDAY - FIRST).days + 1)]
    calendar = Calendar(
        anchor=MONDAY,
        first_sale=FIRST,
        trading_dates=frozenset(d for d in every if d not in closed),
        events=tuple(DayEvent(d, "holiday", name) for d, name in events),
    )
    return QueryContext(con, default_registry(), calendar)


def run(ctx: QueryContext, source: str, **options):
    return execute(SourceQuery(source=source, options=options), ctx)


def notes(ctx: QueryContext, **options) -> dict[str, str]:
    df = run(ctx, "event_notes", **options).df
    return dict(zip(df["kind"], df["note"], strict=True))


# --- the comparable days --------------------------------------------------------------------------


def test_a_one_off_event_is_compared_with_its_own_weekday():
    found = comparison_days(make([]), EventOptions())
    assert found.used == days_before(28, 21, 14, 7)
    assert {d.isoweekday() for d in found.used} == {1}


def test_a_recurring_event_is_compared_with_the_weekdays_next_to_it():
    found = comparison_days(make([]), EventOptions(recurring=True))
    assert found.used == days_before(27, 22, 20, 15, 13, 8, 6, 1)
    assert {d.isoweekday() for d in found.used} == {7, 2}  # never the Mondays of the event


def test_closed_event_and_excluded_days_are_left_out_with_the_reason():
    closed, holiday, asked = days_before(7, 14, 21)
    ctx = make([], closed=(closed,), events=((holiday, "Galungan"),))
    found = comparison_days(ctx, EventOptions(weeks=5, exclude=[asked.isoformat()]))
    assert found.used == days_before(35, 28)
    assert found.left_out == [(asked, "by request"), (holiday, "Galungan"), (closed, "closed")]


def test_days_before_the_first_sale_are_not_compared():
    assert len(comparison_days(make([]), EventOptions(weeks=12)).used) == 8


# --- the numbers ----------------------------------------------------------------------------------

LAST, BEFORE = days_before(7, 14)
SALES = [
    (MONDAY, "16:59", "drink", 999, "R0"),  # before the event
    (MONDAY, "17:00", "drink", 300, "R1"),
    (MONDAY, "18:30", "food", 200, "R1"),
    (MONDAY, "18:45", "unmapped", 100, "R2"),
    (MONDAY, "19:00", "food", 999, "R3"),  # the end is not included
    (LAST, "17:10", "drink", 200, "R4"),
    (LAST, "18:10", "food", 200, "R4"),
    (BEFORE, "09:00", "food", 500, "R5"),  # open, but nothing sold in the hours: counts as 0
]


def test_the_totals_against_the_average_of_the_comparable_days():
    result = run(make(SALES), "event_totals", hours="17-19", weeks=2)
    row = result.df.iloc[0]
    assert [row[m] for m in ("net_sales", "drink_sales", "food_sales", "other_sales")] == [
        600, 300, 200, 100,
    ]  # fmt: skip
    assert (row["prior_net_sales"], row["net_sales_change"]) == (200, 2.0)
    assert (row["prior_drink_sales"], row["prior_food_sales"]) == (100, 100)
    assert (row["orders"], row["prior_orders"]) == (2, 0.5)
    assert result.meta.window.compare_label == "the average of 2 Mondays"


def test_a_usual_level_of_zero_gives_a_difference_and_no_percentage():
    row = run(make(SALES), "event_totals", hours="17-19", weeks=2).df.iloc[0]
    assert row["prior_other_sales"] == 0
    assert row["other_sales_delta"] == 100
    assert row["other_sales_change"] != row["other_sales_change"]  # NaN


def test_the_days_and_the_hours_add_up_to_the_totals():
    ctx = make(SALES)
    days = run(ctx, "event_days", hours="17-19", weeks=2).df
    assert list(days["net_sales"]) == [0, 400, 600]
    assert set(days["prior_net_sales"]) == {200}
    hours = run(ctx, "event_hours", hours="17-19", weeks=2).df
    assert list(hours["hour_of_day"]) == [17, 18]
    assert list(hours["net_sales"]) == [300, 300]
    assert list(hours["prior_net_sales"]) == [100, 100]


def test_half_hours_cut_inside_an_hour():
    hours = run(make(SALES), "event_hours", hours="17:30-18:40", weeks=2).df
    assert list(hours["net_sales"]) == [0, 200]


def test_the_label_of_a_recurring_event_names_both_weekdays():
    result = run(make([]), "event_totals", recurring=True)
    label = result.meta.window.compare_label
    assert label == "the average of 8 days (Sundays and Tuesdays)"


def test_without_two_comparable_days_there_is_no_comparison():
    asked = [d.isoformat() for d in days_before(7)]
    ctx = make(SALES)
    result = run(ctx, "event_totals", hours="17-19", weeks=2, exclude=asked)
    assert not result.meta.compare_ok
    assert result.df["prior_net_sales"].isna().all()
    assert notes(ctx, hours="17-19", weeks=2, exclude=asked)["days"].startswith("No comparison")


def test_a_comparable_day_that_looks_like_an_event_is_named():
    busy = days_before(14)[0]
    ctx = make([*SALES, (busy, "18:00", "food", 5000, "R9")])
    assert "Mon 16 Nov looks like" in notes(ctx, hours="17-19", weeks=2)["unusual"]
    assert "unusual" not in notes(make(SALES), hours="17-19", weeks=2)


# --- the options and the command ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "minutes"),
    [("17-21", (1020, 1260)), ("17:30-24", (1050, 1440)), ("9-10:15", (540, 615))],
)
def test_hours(text, minutes):
    assert parse_hours(text) == minutes


@pytest.mark.parametrize("text", ["17", "21-17", "17-17", "17-25", "5pm-9pm"])
def test_wrong_hours_are_refused(text):
    with pytest.raises(ValueError, match="hours"):
        parse_hours(text)


@pytest.fixture(autouse=True)
def channel(monkeypatch) -> FakeChannel:
    """Every test of this file sends to a fake: the command sends by default."""
    fake = FakeChannel()
    chats = {"admin": ADMIN, "group": GROUP}
    router = Router({"telegram": lambda: fake}, {}, lambda name, endpoint: chats[name])
    monkeypatch.setattr(report_cli, "make_router", lambda *args: router)
    monkeypatch.setattr("hari_lari_analytics.sources.moka.cli.load_env", lambda: None)
    return fake


def event(warehouse, tmp_path, *extra: str, day: str = "2026-10-13", hours: str = "8-12") -> int:
    return report_cli.main(
        ["event", "--event-name", "Quiz Night: the very long Christmas and New Year special",
         "--date", day, "--hours", hours, "--warehouse", str(warehouse),
         "--out", str(tmp_path), *extra]
    )  # fmt: skip


@pytest.mark.parametrize("extra", [(), ("--recurring",)])
def test_the_command_builds_one_page(warehouse, tmp_path, capsys, extra):
    code = event(warehouse, tmp_path, "--strict", "--no-send", *extra)
    captured = capsys.readouterr()
    assert code == 0, captured.err
    files = {line.rsplit("/", 1)[-1] for line in captured.out.splitlines()}
    assert files == {
        "event_2026-10-13.pdf", "event_2026-10-13_event.png", "event_caption.txt", "bundle.json",
    }  # fmt: skip


def test_the_command_names_a_wrong_input(warehouse, tmp_path, capsys):
    assert event(warehouse, tmp_path, hours="21-17") == 1
    assert "the end must be after the start" in capsys.readouterr().err
    assert event(warehouse, tmp_path, day="2027-01-01") == 1
    message = capsys.readouterr().err
    assert "no sales on 2027-01-01" in message
    assert "hari-lari-extract run" in message


# --- the sending ----------------------------------------------------------------------------------


def test_the_page_and_the_pdf_go_to_the_admin_chat_only(warehouse, tmp_path, capsys, channel):
    assert event(warehouse, tmp_path) == 0
    assert "Sent to the admin chat (telegram)" in capsys.readouterr().out
    assert [address for address, _ in channel.sent] == [ADMIN]
    ((image, documents, text),) = channel.summary(ADMIN)
    assert (image, documents) == ("event_2026-10-13_event.png", ["event_2026-10-13.pdf"])
    assert text.startswith(
        "Quiz Night: the very long Christmas and New Year special\nTuesday 13 Oct"
    )
    assert len(text) <= 1024


def test_no_send_and_a_failed_strict_check_send_nothing(warehouse, tmp_path, monkeypatch, channel):
    assert event(warehouse, tmp_path, "--no-send") == 0
    monkeypatch.setattr(report_cli, "print_result", lambda *args: 1)
    assert event(warehouse, tmp_path, "--strict") == 1
    assert channel.sent == []


def test_a_failed_send_says_that_the_files_are_built(warehouse, tmp_path, capsys, channel):
    channel.fail_for = {ADMIN}
    assert event(warehouse, tmp_path) == 1
    captured = capsys.readouterr()
    assert "built, but was not sent to admin" in captured.err
    assert "event_2026-10-13.pdf" in captured.out
