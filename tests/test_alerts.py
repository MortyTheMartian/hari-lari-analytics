"""The ops alerts (plan t22, D30): every alert kind, and that each goes once per key and tick
(or day, or week), with the fakes of test_report_run and test_tick."""

from __future__ import annotations

import json
from datetime import date, datetime, time
from pathlib import Path

import pytest

from hari_lari_analytics.core.project import project
from hari_lari_analytics.core.store import LocalStore
from hari_lari_analytics.orchestration import delivery
from hari_lari_analytics.orchestration.alerts import missed_days, stale_notice
from hari_lari_analytics.orchestration.delivery import extract_step
from hari_lari_analytics.sources.moka.run import RunResult
from hari_lari_analytics.warehouse.checks import (
    Check,
    CheckReport,
    CheckResult,
    DataCheckError,
)

from .api_fixture import land_fixture
from .fakes import ADMIN
from .test_report_run import NOW, Env, report
from .test_tick import AT_SIX, DUE, failing_source, tick

TZ = project().tz


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path, anchor=None)


def admin(env: Env) -> list[str]:
    return [b.decode() for _, chat, b in env.telegram.calls if chat == ADMIN]


def alerts_about(env: Env, text: str) -> list[str]:
    return [a for a in admin(env) if text in a]


def at(day: date, hour: int = 4, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=TZ)


def lands_on_its_day(env: Env) -> None:
    """The fake Moka lands on the date of the tick, not always on the fixture's date."""

    def extract(out: str) -> RunResult:
        env.extract_calls += 1
        if env.extract_error:
            raise env.extract_error
        day = project().today(env.services.now())
        location = land_fixture(LocalStore(out), day, started_at=datetime.combine(day, time(4)))
        return RunResult(location, json.loads((Path(location) / "manifest.json").read_text()))

    env.services.extract = extract


def scopes(env: Env, key: str) -> list[str]:
    return json.loads((env.root / "alerts" / f"{key}.json").read_text())["scopes"]


# --- the tick a run belongs to --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("clock", "slot"),
    [("02:00", "04:00"), ("03:50", "04:00"), ("04:05", "04:00"), ("04:30", "04:00"),
     ("04:50", "05:00"), ("05:30", "05:00"), ("05:50", "06:00"), ("06:01", "06:00"),
     ("23:00", "06:00")],
)  # fmt: skip
def test_a_run_belongs_to_the_latest_tick_it_started_at_most_15_minutes_before(clock, slot):
    assert project().tick.slot(datetime.combine(NOW.date(), time.fromisoformat(clock))) == slot


# --- a source failed ------------------------------------------------------------------------------


def test_a_failing_source_alerts_once_per_tick(env):
    failing_source(env)
    reports = [report(id="a", schedule=DUE)]
    tick(env, reports, trigger="scheduler")
    tick(env, reports, at=NOW.replace(minute=3), trigger="scheduler")  # Cloud Run's retry
    (first,) = alerts_about(env, "failed at step: extract")
    assert "The 05:00 tick tries again." in first
    tick(env, reports, at=AT_SIX, trigger="scheduler")
    tick(env, reports, at=AT_SIX.replace(minute=4), trigger="scheduler")
    failed = alerts_about(env, "failed at step: extract")
    assert len(failed) == 2 and "This was the last tick today." in failed[1]
    assert scopes(env, "extract-moka.failed") == ["2026-10-14 04:00", "2026-10-14 06:00"]
    assert env.extract_calls == 4  # every tick still tries the source


def test_a_run_by_hand_alerts_every_time(env):
    failing_source(env)
    tick(env, [])
    tick(env, [])
    failed = alerts_about(env, "failed at step: extract")
    assert len(failed) == 2 and all("run the tick again to retry" in a for a in failed)


def test_an_alert_that_did_not_reach_the_admin_is_sent_again(env):
    failing_source(env)
    env.telegram.fail_on = "sendMessage"
    tick(env, [], trigger="scheduler")
    assert not (env.root / "alerts" / "extract-moka.failed.json").exists()
    env.telegram.fail_on = None
    tick(env, [], at=NOW.replace(minute=3), trigger="scheduler")
    assert len(alerts_about(env, "failed at step: extract")) == 2  # the failed try, then this


def test_a_dry_run_sends_and_records_no_alert(env):
    failing_source(env)
    land_fixture(LocalStore(env.root / "dry-run" / "landing"), date(2026, 10, 13),
                 started_at=datetime(2026, 10, 13, 4, 0))  # fmt: skip
    env.settings.dry_run = True
    tick(env, [], trigger="scheduler")
    assert admin(env) == []
    assert not (env.root / "alerts").exists() and not (env.root / "dry-run" / "alerts").exists()
    assert any(e["message"].startswith("dry run: no alert extract-moka.failed") for e in env.log())


# --- a data check error ---------------------------------------------------------------------------


def test_a_data_check_error_alerts_once_per_tick_and_skips_the_reports(env, monkeypatch):
    check = Check("lines_unique", "error", "select 1", "a sale line appears twice")
    failure = DataCheckError(CheckReport([CheckResult(check, 2, [("p1",)])]))

    def broken(*args, **kwargs):
        raise failure

    monkeypatch.setattr(delivery, "build_warehouse", broken)
    reports = [report(id="a", schedule=DUE)]
    tick(env, reports, trigger="scheduler")
    tick(env, reports, at=NOW.replace(minute=3), trigger="scheduler")
    (alert,) = alerts_about(env, "failed at step: warehouse")
    assert "DataCheckError: 1 data check(s) failed" in alert
    assert "a sale line appears twice: 2 failing row(s), e.g. p1" in alert
    assert "The 05:00 tick tries again." in alert
    assert scopes(env, "warehouse.failed") == ["2026-10-14 04:00"]


# --- a failed report ------------------------------------------------------------------------------


def test_a_failed_report_alerts_once_per_tick_and_names_the_retry(env, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("the renderer broke")

    monkeypatch.setattr(delivery, "build_report", broken)
    reports = [report(id="a", schedule=DUE)]
    tick(env, reports, trigger="scheduler")
    tick(env, reports, at=NOW.replace(minute=3), trigger="scheduler")
    (alert,) = alerts_about(env, "report a failed at step: report")
    assert "the renderer broke" in alert and "The 05:00 tick tries again." in alert


# --- the token ------------------------------------------------------------------------------------


def extract_at(env: Env, when: datetime) -> None:
    env.services.now = lambda: when
    extract_step(env.settings, env.services, env.log_(), "tick, source moka")


def test_the_token_reminder_comes_once_a_week(env):
    env.token_expires_at = "2026-11-20T00:00:00+08:00"  # 37 days after Wed 14 Oct
    extract_at(env, NOW)
    extract_at(env, at(date(2026, 10, 15)))  # Thursday, the same week
    extract_at(env, at(date(2026, 10, 18), 6))  # Sunday
    assert len(alerts_about(env, "Moka API token expires on 20 Nov 2026")) == 1
    extract_at(env, at(date(2026, 10, 19)))  # Monday, the next week
    assert len(alerts_about(env, "Moka API token expires")) == 2
    assert scopes(env, "extract-moka.token") == ["2026-W42", "2026-W43"]


def test_in_the_last_week_the_token_reminder_comes_daily(env):
    env.token_expires_at = "2026-10-18T00:00:00+08:00"
    extract_at(env, NOW)
    extract_at(env, AT_SIX)
    extract_at(env, at(date(2026, 10, 15)))
    assert len(alerts_about(env, "Moka API token expires on 18 Oct 2026")) == 2
    env.token_expires_at = "2026-10-01T00:00:00+08:00"
    extract_at(env, at(date(2026, 10, 16)))
    assert alerts_about(env, "Moka API token expired on 1 Oct 2026")


# --- a stale source -------------------------------------------------------------------------------


def test_a_source_without_new_records_is_announced_once_a_day(env):
    env.extract_error = RuntimeError("Moka API: 503")
    land_fixture(LocalStore(env.root / "landing"))  # the run of Wed 14 Oct, sales to Tue 13 Oct
    sunday = date(2026, 10, 18)
    tick(env, [], at=at(sunday), trigger="scheduler")
    tick(env, [], at=at(sunday, 6), trigger="scheduler")
    (stale,) = alerts_about(env, "has no record newer than")
    assert "moka has no record newer than Tue 13 Oct 2026 11:00 (5 days before Sun 18 Oct)" in stale
    assert "its newest landing is of Wed 14 Oct" in stale
    assert len(alerts_about(env, "failed at step: extract")) == 2  # one per tick
    assert scopes(env, "extract-moka.stale") == ["2026-10-18"]


def test_a_source_that_lands_new_records_is_not_stale(env):
    assert tick(env, []) == 0
    assert alerts_about(env, "has no record newer than") == []


@pytest.mark.parametrize(("days", "stale"), [(1, False), (2, False), (3, True)])
def test_a_source_is_stale_after_more_than_stale_after_days(days, stale):
    newest = datetime(2026, 10, 13, 21, 30)
    run_date = date.fromordinal(newest.date().toordinal() + days)
    assert project().alerts.stale_after_days == 2
    assert (stale_notice("moka", run_date, newest, run_date) is not None) is stale


# --- a missed tick --------------------------------------------------------------------------------


def test_a_missed_tick_is_announced_with_the_reports_due_then(env):
    lands_on_its_day(env)
    thursdays = report(id="a", schedule={"cron": "0 4 * * 4"})
    reports = [thursdays]
    assert tick(env, reports, trigger="scheduler") == 0  # Wed 14 Oct: nothing due
    assert admin(env) == []
    friday = date(2026, 10, 16)  # no tick ran on Thursday
    assert tick(env, reports, at=at(friday), trigger="scheduler") == 0
    tick(env, reports, at=at(friday, 6), trigger="scheduler")
    (missed,) = alerts_about(env, "no tick ran on")
    assert "no tick ran on Thu 15 Oct (no ledger record, no landing)" in missed
    assert "a for 2026-10-14: hari-lari-pipeline tick --date 2026-10-15 --only a" in missed
    assert scopes(env, "tick.missed") == ["2026-10-16"]


def test_a_missed_day_whose_report_went_out_by_hand_lists_no_report(env):
    lands_on_its_day(env)
    thursdays = report(id="a", schedule={"cron": "0 4 * * 4"})
    tick(env, [thursdays], trigger="scheduler")
    env.settings.store.write_text("sent/a/2026-10-14.json", "{}")  # sent by hand, elsewhere
    tick(env, [thursdays], at=at(date(2026, 10, 16)), trigger="scheduler")
    (missed,) = alerts_about(env, "no tick ran on")
    assert "Due on those days" not in missed


def test_missed_days_look_back_a_week_and_a_new_data_root_misses_nothing(tmp_path):
    store = LocalStore(tmp_path)
    assert missed_days(store, ["moka"], date(2026, 10, 14)) == []
    land_fixture(store.child("landing"), date(2026, 10, 1))
    assert missed_days(store, ["moka"], date(2026, 10, 2)) == []
    assert missed_days(store, ["moka"], date(2026, 10, 4)) == [date(2026, 10, 2), date(2026, 10, 3)]
    found = missed_days(store, ["moka"], date(2026, 10, 20))
    assert found[0] == date(2026, 10, 13) and found[-1] == date(2026, 10, 19) and len(found) == 7
