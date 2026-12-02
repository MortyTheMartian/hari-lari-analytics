"""The daily tick (D22, D27 to D30; docs/architecture.md, "A day"): `hari-lari-pipeline tick`.

One run extracts each source that has not landed on the run date, builds the warehouse when a
landing run, the config or the image changed, and runs every report that is due on the due
date, each on its own: one failing report does not stop the next. Every step writes its ledger
record, so a second tick on the same date (the 06:00 retry) does only what the first left
undone.

A report is due when the day fields of its cron match the due date (`cron_matches`) and it is
enabled; it runs only when every source it needs landed on the run date, else it is skipped.
After the last tick of the day (project.yml `tick.times`), the scheduled tick tells the chats
of a due report that is still not sent that it is late, and gives the admin the command that
sends it.

The admin's alerts go through `alerts.py`, once per key and tick (or day). Besides the failed
steps, the tick announces the days before it on which no tick ran, with the reports due then
and not sent, and each source whose newest record is older than `alerts.stale_after_days`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime

from hari_lari_analytics.core.landing import LANDING, latest_landed, new_run_id
from hari_lari_analytics.core.log import JsonLog
from hari_lari_analytics.core.project import project
from hari_lari_analytics.core.store import Store
from hari_lari_analytics.distribution.message import Message
from hari_lari_analytics.distribution.notices import scrub
from hari_lari_analytics.orchestration.alerts import (
    Alerts,
    missed_days,
    missed_notice,
    newest_record,
    stale_notice,
)
from hari_lari_analytics.orchestration.delivery import (
    Runner,
    RunSettings,
    Services,
    StepFailed,
    already_sent,
    data_store,
    extract_step,
    run_report_job,
    warehouse_step,
)
from hari_lari_analytics.orchestration.ledger import (
    Delivery,
    delivered_targets,
    report_records,
    write_record,
)
from hari_lari_analytics.presentation.reports import Report, cron_matches, resolve_anchor
from hari_lari_analytics.warehouse.build import up_to_date
from hari_lari_analytics.warehouse.db import source_names
from hari_lari_analytics.warehouse.inputs import InputError


@dataclass
class TickOptions:
    day: date | None = None  # the due date (default: the run date)
    only: str | None = None  # one report instead of every due one
    all_scheduled: bool = False  # every report with a schedule counts as due (the release check)


def due_reports(
    reports: Sequence[Report],
    day: date,
    only: str | None = None,
    all_scheduled: bool = False,
    slot: str | None = None,
) -> list[Report]:
    """The reports the tick runs for the due date `day`, by id. A scheduled tick passes its
    `slot` (`05:00`), and a report whose cron time is later waits for a later tick; without a
    slot (a run by hand) the time of the cron is not read."""
    scheduled = sorted((r for r in reports if r.spec.schedule is not None), key=lambda r: r.id)
    if only is not None:
        if only not in {r.id for r in scheduled}:
            known = ", ".join(r.id for r in scheduled) or "none"
            raise InputError(f"{only} is not a report with a schedule (known: {known})")
        scheduled = [r for r in scheduled if r.id == only]
    if all_scheduled:
        return scheduled
    return [
        r
        for r in scheduled
        if r.spec.schedule is not None
        and r.spec.schedule.enabled
        and cron_matches(r.spec.schedule.cron, day)
        and (slot is None or r.spec.schedule.at <= slot)
    ]


def report_sources(report: Report) -> list[str]:
    """The sources a report needs. Every report needs every source while `moka` is the only
    one; D29's derivation from the models a report reads replaces this with a second source."""
    return source_names()


def run_tick(
    reports: Sequence[Report],
    settings: RunSettings,
    services: Services,
    log: JsonLog | None = None,
    options: TickOptions | None = None,
) -> int:
    """One tick. Returns 1 if a source, the warehouse or a report failed, else 0."""
    log = log or JsonLog()
    options = options or TickOptions()
    p = project()
    now = services.now().astimezone(p.tz)
    run_date = p.today(now)
    day = options.day or run_date
    scheduled = settings.trigger == "scheduler"
    last = p.tick.is_last(now)
    settings = replace(
        settings,
        run_id=settings.run_id or new_run_id(now),
        tick_time=p.tick.slot(now) if scheduled else None,
        retry_note=_retry_note(settings, now, last),
    )
    due = due_reports(reports, day, options.only, options.all_scheduled, settings.tick_time)
    log.info(
        f"tick {settings.run_id}: run date {run_date}, due on {day}: "
        f"{', '.join(r.id for r in due) or 'nothing'}",
        step="tick", run_id=settings.run_id, due=[r.id for r in due], dry_run=settings.dry_run,
        last_tick=last, tick_time=settings.tick_time,
    )  # fmt: skip
    store = data_store(settings)
    alerts = Alerts(
        store, services.router, log, run_date, settings.run_id,
        tick_time=settings.tick_time, dry_run=settings.dry_run,
    )  # fmt: skip
    failed = False
    _missed_ticks(reports, settings, alerts, now)

    missing: dict[str, str] = {}
    for source in source_names():
        if latest_landed(store.child(LANDING), source, run_date) == run_date:
            log.info(f"{source} already landed on {run_date}", step="extract", source=source)
            continue
        try:
            extract_step(settings, services, log, f"tick, source {source}", source)
        except StepFailed:
            failed = True
            missing[source] = f"{source} did not land on {run_date}"
    for source in source_names():
        _freshness(source, store, run_date, alerts, log)

    location = None
    try:
        info = up_to_date(store, run_date, settings.config)
    except Exception as error:  # noqa: BLE001 - the build below reports it properly
        log.warning(f"could not compare the warehouse: {scrub(str(error))}", step="warehouse")
        info = None
    if info is not None:
        log.info(f"the warehouse of {run_date} is up to date", step="warehouse")
    else:
        try:
            info = warehouse_step(settings, services, log, "tick, warehouse")
        except StepFailed:
            failed = True
    if info is not None:
        location = store.url(info.database)

    anchors = {}
    for report in due:
        anchor = resolve_anchor(report, None, datetime.combine(day, now.timetz()))
        anchors[report.id] = anchor
        job = replace(settings, anchor=anchor, warehouse=location)
        lost = [missing[s] for s in report_sources(report) if s in missing]
        if location is None or lost:
            reason = "; ".join(lost) if lost else "the warehouse could not be built"
            failed |= _skip(report, job, services, log, anchor, reason)
            continue
        try:
            failed |= run_report_job(report, job, services, log) != 0
        except Exception as error:  # noqa: BLE001 - one report must not stop the next
            log.error(f"report {report.id} crashed: {scrub(str(error))}", step="report")
            failed = True

    if scheduled and last and not settings.dry_run and settings.to is None:
        for report in due:
            _late_notice(report, anchors[report.id], day, settings, services, log, alerts)
    log.info(f"tick {settings.run_id} finished", step="end", failed=failed)
    return 1 if failed else 0


def _retry_note(settings: RunSettings, now: datetime, last: bool) -> str:
    if settings.trigger != "scheduler":
        return "A run by hand: run the tick again to retry."
    if last:
        return "This was the last tick today."
    later = [t for t in project().tick.times if t > f"{now:%H:%M}"]
    return f"The {later[0]} tick tries again." if later else "This was the last tick today."


def _missed_ticks(
    reports: Sequence[Report], settings: RunSettings, alerts: Alerts, now: datetime
) -> None:
    """Announce the days before this one on which no tick ran (a tick that never starts cannot
    alert about itself), with the reports due then that were not sent. Read from the real data
    root, also in a dry run, which only logs it."""
    try:
        store = settings.store
        days = missed_days(store, source_names(), alerts.run_date)
        if not days:
            return
        unsent = []
        for day in days:
            for report in due_reports(reports, day):
                anchor = resolve_anchor(report, None, datetime.combine(day, now.timetz()))
                if not already_sent(store, report.id, anchor):
                    unsent.append((report.id, day, anchor))
        alerts.send("tick.missed", missed_notice(days, unsent), alerts.day)
    except Exception as error:  # noqa: BLE001 - a check must not stop the tick
        alerts.log.warning(f"could not check for missed ticks: {scrub(str(error))}", step="alert")


def _freshness(source: str, store: Store, run_date: date, alerts: Alerts, log: JsonLog) -> None:
    """Announce a source whose newest record is older than `alerts.stale_after_days`."""
    try:
        found = newest_record(store, source, run_date)
        text = stale_notice(source, *found, run_date) if found else None
        if text:
            log.warning(text, step="freshness", source=source)
            alerts.send(f"extract-{source}.stale", text, alerts.day)
    except Exception as error:  # noqa: BLE001
        log.warning(f"could not check the freshness of {source}: {scrub(str(error))}",
                    step="freshness")  # fmt: skip


def _skip(
    report: Report,
    settings: RunSettings,
    services: Services,
    log: JsonLog,
    anchor: date,
    reason: str,
) -> bool:
    """Record a due report as skipped; returns whether that is a failure (False when it was
    already sent)."""
    real = not settings.dry_run and settings.to is None and not settings.force
    if real and already_sent(data_store(settings), report.id, anchor):
        log.info(f"report {report.id} for {anchor} was already sent", step="check")
        return False
    run = Runner(settings, services, log, f"report {report.id}", f"report-{report.id}")
    run.record(
        "skipped", reason=reason, inputs={"report": report.id, "anchor": f"{anchor:%Y-%m-%d}"}
    )
    log.warning(f"report {report.id} skipped: {reason}", step="report", report=report.id)
    return True


def _late_notice(
    report: Report,
    anchor: date,
    day: date,
    settings: RunSettings,
    services: Services,
    log: JsonLog,
    alerts: Alerts,
) -> None:
    """Tell the chats of a due report's audiences that did not get it that it is late (D30), and
    the admin how to send it. The messages are deliveries of the report's last record."""
    store = data_store(settings)
    if already_sent(store, report.id, anchor):
        return
    records = [r for r in report_records(store, report.id, anchor) if not r.dry_run and not r.to]
    latest = records[-1] if records else None
    if latest is not None and latest.status == "quiet":
        return  # deliver.when held no condition: nothing was due to go out
    if any(d.kind == "late_notice" for r in records for d in r.deliveries):
        return  # told already (Cloud Run retries a tick that failed)
    text = (
        f"📭 {report.spec.title} up to {anchor:%a %-d %b %Y} could not be sent this morning. "
        "It follows later today."
    )
    deliveries = list(latest.deliveries) if latest else []
    router = services.router
    audiences = list(dict.fromkeys(a for entry in report.spec.deliver.to for a in entry.audiences))
    got = delivered_targets(store, report.id, anchor)
    for endpoint in router.settings.message_endpoints(audiences):
        if endpoint in got:
            continue
        record = {
            "channel": router.endpoint(endpoint).kind,
            "kind": "late_notice",
            "target": endpoint,
            "audience": router.settings.audience_of(endpoint, audiences),
        }
        try:
            ids = router.send(endpoint, Message(text=text))
            deliveries.append(Delivery(status="ok", message_ids=ids, **record))
        except Exception as error:  # noqa: BLE001
            message = f"{type(error).__name__}: {scrub(str(error))}"[:900]
            deliveries.append(Delivery(status="failed", error=message, **record))
    why = (latest.reason or latest.error or latest.status) if latest else "no record"
    alerts.send(
        f"report-{report.id}.late",
        f"⚠️ Hari Lari report {report.id} for {anchor} was not sent by the last tick ({why}). "
        f"Its chats were told it is late. Send it with:\n"
        f"hari-lari-pipeline tick --date {day} --only {report.id}",
        alerts.day,
    )
    log.warning(f"report {report.id} for {anchor} is late; its chats were told", step="late")
    if latest is not None:
        try:
            write_record(store, latest.model_copy(update={"deliveries": deliveries}))
        except Exception as error:  # noqa: BLE001
            log.warning(f"could not record the late notice: {scrub(str(error))}", step="late")
