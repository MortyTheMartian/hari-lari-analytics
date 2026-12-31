"""The data checks (the dbt tests of the warehouse) as the build, the alerts and the data notes
see them. tests/test_dbt_engine.py covers dbt itself."""

from datetime import date
from pathlib import Path

import pytest

from hari_lari_analytics.warehouse.checks import Check, DataCheckError, check, run_checks
from hari_lari_analytics.warehouse.db import connect, open_run

from .api_fixture import api_tables
from .test_models import REAL_RUN, SEEDS


@pytest.mark.parametrize(
    "change, name, sample",
    [
        (
            "insert into fct_orders select * from fct_orders where receipt_nr = 'R001'",
            "fct_orders: receipt_nr is unique",
            [("R001", 2)],
        ),
        (
            "update fct_orders set sale_ts = null where receipt_nr = 'R001'",
            "fct_orders: sale_ts is not null",
            [(None, "R001")],  # the column, then the sample_columns of the model
        ),
        (
            "update fct_sales_lines set event_type = 'Gift' where receipt_nr = 'R001'",
            "fct_sales_lines: event_type in ('Payment', 'Refund')",
            [("Gift",)],
        ),
        (
            "update fct_sales_lines set receipt_nr = 'R999' where receipt_nr = 'R001'",
            "fct_sales_lines: every receipt_nr is in fct_orders.receipt_nr",
            [("R999",)],  # once, however many lines
        ),
        (
            "update fct_orders set refunds = null where receipt_nr = 'R001'",
            "fct_orders: gross_sales - discounts - refunds = net_sales",  # NULL fails too
            [("R001",)],
        ),
    ],
)
def test_each_kind_of_check_shows_its_failing_rows(change, name, sample):
    con = connect(api_tables(), SEEDS)
    con.execute(change)
    failed = {r.check.name: r for r in run_checks(con).errors}
    assert failed[name].sample == sample and failed[name].failures == 1


def test_a_failing_total_shows_both_sides():
    con = connect(api_tables(), SEEDS)
    lines, orders = con.execute(
        "select (select sum(quantity) from fct_sales_lines), (select sum(items) from fct_orders)"
    ).fetchone()
    con.execute("update fct_orders set items = items + 1 where receipt_nr = 'R001'")
    (failed,) = run_checks(con).errors
    assert failed.check.name == "totals: sum(fct_sales_lines.quantity) = sum(fct_orders.items)"
    assert failed.sample == [(lines, orders + 1)]


def test_warnings_do_not_stop_the_build_and_errors_do():
    con = connect(api_tables(), SEEDS)
    sql = "select receipt_nr from fct_orders where receipt_nr = 'R001'"
    report = check(con, [Check("orders", "warn", sql, "an order to look at")])
    assert [r.describe() for r in report.warnings] == [
        "an order to look at: 1 failing row(s), e.g. R001"
    ]
    with pytest.raises(DataCheckError, match=r"1 data check\(s\) failed:\n- orders: 1 failing"):
        check(con, [Check("orders", "error", sql)])
    with pytest.raises(ValueError, match="check 'orders' is not valid SQL"):
        check(con, [Check("orders", "error", "select no_such_column from fct_orders")])


def _errors(tables) -> list[str]:
    return [r.check.message or r.check.name for r in run_checks(connect(tables, SEEDS)).errors]


def test_the_fixture_passes_with_the_expected_warnings():
    report = check(connect(api_tables(), SEEDS))
    assert not report.errors
    assert sorted(r.check.message for r in report.warnings) == [
        "days without sales and without a closure in config/calendar_events.csv",
        "sold categories without a group in config/category_group.csv",
    ]


def test_fractional_rupiah_fail():
    tables = api_tables()
    tables["transaction_lines"].loc[0, "gross_sales"] = 15000.5
    assert "the API data contains fractional Rupiah amounts" in _errors(tables)


def test_broken_amounts_fail():
    tables = api_tables()
    tables["transaction_lines"].loc[0, "net_sales"] = 1.0
    assert "int_signed_lines: gross_sales - discounts - refunds = net_sales" in _errors(tables)


def test_a_refund_whose_lines_differ_from_its_refund_amount_warns():
    tables = api_tables()
    payments = tables["transactions"]
    payments.loc[payments["id"] == "p3r", "refund_amount"] = 30000
    report = check(connect(tables, SEEDS))
    (warning,) = [r for r in report.warnings if "partial refund" in r.check.message]
    assert warning.sample == [("R003", 30000.0)]
    assert "refunds whose line amounts differ" in warning.describe()


def test_a_line_without_its_payment_fails():
    tables = api_tables()
    tables["transactions"] = tables["transactions"][tables["transactions"]["id"] != "p5"]
    assert "a line has no matching payment" in _errors(tables)


def test_a_payment_listed_twice_fails():
    tables = api_tables()
    tables["transactions"] = tables["transactions"].iloc[[0, *range(len(tables["transactions"]))]]
    errors = _errors(tables)
    assert "stg_transactions: payment_id is unique" in errors
    assert "fct_sales_lines: payment_id, line_uuid is unique" in errors


@pytest.mark.skipif(not REAL_RUN.is_dir(), reason="needs the real extraction run (kept out of git)")
def test_the_real_run_passes_and_only_warns_about_the_unmapped_categories():
    db = open_run(REAL_RUN, Path("config"), date(2026, 11, 22))
    assert [sorted(r.sample) for r in db.checks.warnings] == [[("Custom Amount",), ("Other",)]]
