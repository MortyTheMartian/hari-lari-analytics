"""Running a report (plan 9.7): `hari-lari-report run`, the job behind every scheduled report.

`run_report_job` checks whether the report was already sent (the ledger, or an old
sent-marker), extracts and builds the warehouse (unless a warehouse is named), sends the Moka
token reminder, opens the warehouse read-only, builds the outputs, stores them, evaluates
`deliver.when`, publishes to the sinks of the report's audiences (Drive), sends every message
endpoint of those audiences its message, writes the marker and regenerates
`reports/index.json`. Each step is timed and logged as JSON; a failing step sends the admin
alert, logs an ERROR (which also triggers the Cloud Monitoring email) and ends the run with
exit code 1. The extraction, the warehouse and the report each write a ledger record
(`ledger.py`); the marker is still written, so an image from before the ledger, after a
rollback, does not send a report twice.

Two things never fail the run, because the report has been sent by then or can still be sent
without them: publishing to a sink (the text goes out without its lines that use the link, and
the admin chat is told) and writing the sent-marker (the admin chat is told). Every message
endpoint is tried even when one fails; the report then ends `failed` and a re-run sends only to
the endpoints that missed it.

A dry run does everything except sending: no message, no upload, no marker and no admin alert,
and every file goes under the `dry-run/` prefix. `--to <audience>` sends every message to the
message endpoints of that audience, and reads and writes no marker.

`orchestration` reaches the outside world through the router of `distribution` only: a report's
audiences are resolved to endpoints there (docs/architecture.md, "Delivery").

Layout under the data root (local or `gs://`): `landing/moka/<run date>/` (the extraction),
`warehouse/<run date>/` (the models), `reports/<report>/<anchor>/` (the outputs),
`runs/<run date>/` (the ledger), `sent/<report>/<anchor>.json` (the marker) and
`alerts/<key>.json` (when each admin alert was last sent, `alerts.py`).
"""

from __future__ import annotations

import json
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from hari_lari_analytics.analysis.queries import QueryContext
from hari_lari_analytics.core.landing import LANDING, image_tag, new_run_id
from hari_lari_analytics.core.log import JsonLog
from hari_lari_analytics.core.project import project
from hari_lari_analytics.core.store import Store
from hari_lari_analytics.distribution.message import Message, SendError
from hari_lari_analytics.distribution.notices import format_alert, logs_url, scrub
from hari_lari_analytics.distribution.router import Router
from hari_lari_analytics.orchestration.alerts import (
    TOKEN_WARN_DAYS,
    Alerts,
    token_days_left,
    token_expiry_notice,
    token_scope,
)
from hari_lari_analytics.orchestration.ledger import (
    Delivery,
    Record,
    delivered_targets,
    sent_record,
    write_record,
)
from hari_lari_analytics.orchestration.report_index import write_index
from hari_lari_analytics.presentation.builder import BuildResult, build_report
from hari_lari_analytics.presentation.facets import Facet, run_facets
from hari_lari_analytics.presentation.reports import (
    FILES_URL_NAME,
    DeliverEntry,
    Report,
    context,
    render,
    resolve_anchor,
)
from hari_lari_analytics.sources.moka.run import RunResult
from hari_lari_analytics.warehouse.build import (
    WAREHOUSE,
    BuildInfo,
    build_warehouse,
    local_warehouse,
    open_warehouse,
    warehouse_url,
)
from hari_lari_analytics.warehouse.checks import CheckReport

# The marker `hari-lari-weekly` wrote before the cut-over, so a week it sent is not sent again
LEGACY_MARKERS = {"weekly": "sent/{anchor}.json"}


@dataclass
class RunSettings:
    store: Store
    config: str = "config"  # a folder or gs:// (core/config.py)
    anchor: date | None = None  # default: the report's `anchor` parameter, else project.yml
    dry_run: bool = False
    force: bool = False
    to: str | None = None  # every message to this audience instead (a private check)
    # an existing warehouse (a run date, or a path or gs:// URL) instead of extract and build
    warehouse: str | None = None
    token_warn_days: int = TOKEN_WARN_DAYS
    trigger: Literal["scheduler", "manual"] = "manual"  # the ledger's `trigger`
    run_id: str | None = None  # the run the steps belong to (a tick's); default: a new one
    tick_time: str | None = None  # the scheduled tick of the run ("04:00"); None by hand
    retry_note: str | None = None  # the line of a failure alert that says what retries it


@dataclass
class Services:
    """Everything that touches the outside world, so the tests can swap it."""

    extract: Callable[[str], RunResult]  # output location -> the finished run
    router: Router  # the channels and sinks of the endpoints in project.yml
    now: Callable[[], datetime] = lambda: project().now()


class StepFailed(Exception):
    def __init__(self, step: str) -> None:
        super().__init__(step)
        self.step = step


def marker_key(report_id: str, anchor: date) -> str:
    return f"sent/{report_id}/{anchor:%Y-%m-%d}.json"


def marker_keys(report_id: str, anchor: date) -> list[str]:
    """The markers that say a report was sent for an anchor: its own, and the old one."""
    keys = [marker_key(report_id, anchor)]
    if report_id in LEGACY_MARKERS:
        keys.append(LEGACY_MARKERS[report_id].format(anchor=f"{anchor:%Y-%m-%d}"))
    return keys


class Runner:
    """Runs the steps of one ledger record: timing, logging, the alert on failure, and the
    record itself (`ledger.py`). `ledger_step` names the record (`extract-moka`, `warehouse`,
    `report-weekly`) and the keys of its alerts (`report-weekly.failed`)."""

    def __init__(
        self,
        settings: RunSettings,
        services: Services,
        log: JsonLog,
        subject: str,
        ledger_step: str,
    ) -> None:
        self.settings, self.services, self.log = settings, services, log
        self.subject = subject  # "report weekly", as the alerts name it
        self.ledger_step = ledger_step
        self.timings: dict[str, float] = {}
        self.started_at = services.now()
        self.started = time.monotonic()
        self.run_id = settings.run_id or new_run_id(self.started_at)
        self.run_date = project().today(self.started_at)
        self.deliveries: list[Delivery] = []
        self.warnings: list[str] = []
        self.error: str | None = None

    @property
    def alerts(self) -> Alerts:
        s = self.settings
        return Alerts(
            data_store(s), self.services.router, self.log, self.run_date, self.run_id,
            tick_time=s.tick_time, dry_run=s.dry_run,
        )  # fmt: skip

    @contextmanager
    def step(self, name: str, *, fatal: bool = True, consequence: str = "") -> Iterator[None]:
        """Time and log a step. A failure sends the admin alert and raises StepFailed.

        With `fatal=False` the failure is only a warning plus an admin notice (saying what
        the consequence is), and the run goes on.
        """
        self.log.info(f"{name}: start", step=name)
        started = time.monotonic()
        try:
            yield
        except Exception as error:
            seconds = round(time.monotonic() - started, 1)
            self.timings[name] = seconds
            message = scrub(str(error) or type(error).__name__)
            fields = {"step": name, "error_type": type(error).__name__, "seconds": seconds}
            if fatal:
                self.log.error(f"{name} failed: {message}", **fields)
                self.error = f"{type(error).__name__}: {message}"[:900]
                self.alert(name, error)
                raise StepFailed(name) from error
            self.warnings.append(f"step {name} failed: {consequence}")
            self.notice(f"⚠️ Hari Lari {self.subject}: step {name} failed. {consequence}\n\n"
                        f"{type(error).__name__}: {message}"[:900], name)  # fmt: skip
            return
        seconds = round(time.monotonic() - started, 1)
        self.timings[name] = seconds
        self.log.info(f"{name}: done in {seconds}s", step=name, seconds=seconds)

    def alert(self, step: str, error: BaseException) -> None:
        """The failure alert of this record (`<ledger step>.failed`), once per tick."""
        try:
            note = self.settings.retry_note
            text = format_alert(step, error, logs_url(), self.subject, note)
            self.alerts.send(f"{self.ledger_step}.failed", text, self.alerts.tick)
        except Exception as inner:  # noqa: BLE001 - an alert must never hide the real error
            self.log.warning(f"could not send the admin alert: {scrub(str(inner))}", step=step)

    def notice(self, text: str, step: str) -> None:
        """A warning of a step for the admin chat (`<ledger step>.<step>`), once per tick."""
        self.log.warning(text, step=step)
        try:
            self.alerts.send(f"{self.ledger_step}.{step}", text, self.alerts.tick)
        except Exception as inner:  # noqa: BLE001
            self.log.warning(f"could not send the admin notice: {scrub(str(inner))}", step=step)

    def record(
        self,
        status: str,
        *,
        reason: str | None = None,
        inputs: dict | None = None,
        outputs: list[str] | None = None,
    ) -> Record | None:
        """Write the ledger record of this step. A failure to write it is an admin notice,
        never a failed run: the step's work is done by then."""
        s = self.settings
        record = Record(
            run_id=self.run_id, run_date=self.run_date, step=self.ledger_step, trigger=s.trigger,
            image=image_tag(), dry_run=s.dry_run, force=s.force, to=s.to, status=status,
            reason=reason, started_at=self.started_at, finished_at=self.services.now(),
            seconds=round(time.monotonic() - self.started, 1),
            seconds_by_phase=dict(self.timings), inputs=inputs or {}, outputs=outputs or [],
            deliveries=self.deliveries, warnings=self.warnings,
            error=self.error if status in ("failed", "skipped") else None,
        )  # fmt: skip
        try:
            write_record(data_store(s), record)
        except Exception as error:  # noqa: BLE001
            self.notice(
                f"⚠️ Hari Lari {self.subject}: the ledger record {record.key} could not be "
                f"written. {type(error).__name__}: {scrub(str(error))}"[:900],
                "ledger",
            )
        return record


def data_store(settings: RunSettings) -> Store:
    return settings.store.child("dry-run") if settings.dry_run else settings.store


# --- extract and warehouse ------------------------------------------------------------------------


def extract_step(
    settings: RunSettings,
    services: Services,
    log: JsonLog,
    subject: str,
    source: str = "moka",
) -> RunResult:
    """Extract one source into `landing/` of the data store, send the token reminder, and
    record `extract-<source>`. Raises StepFailed; its alert ends with `settings.retry_note`."""
    run = Runner(settings, services, log, subject, f"extract-{source}")
    try:
        with run.step("extract"):
            extraction = services.extract(data_store(settings).url(LANDING))
    except StepFailed:
        run.record("failed")
        raise
    manifest = extraction.manifest
    with run.step("token", fatal=False, consequence="The token reminder was skipped."):
        now = services.now()
        notice = token_expiry_notice(manifest, now, settings.token_warn_days)
        if notice:
            log.warning(notice, step="token")
            scope = token_scope(run.alerts, token_days_left(manifest, now) or 0)
            run.alerts.send(f"extract-{source}.token", notice, scope)
    run.warnings += list(manifest.get("checks", {}).get("warnings", []))
    landed = f"{LANDING}/{source}/{manifest['run_date']}" if "run_date" in manifest else None
    run.record(
        "ok", inputs={"window": manifest.get("window")}, outputs=[landed] if landed else [],
    )  # fmt: skip
    return extraction


def warehouse_step(
    settings: RunSettings, services: Services, log: JsonLog, subject: str
) -> BuildInfo:
    """Build the warehouse of the run date in the data store and record `warehouse`. Raises
    StepFailed (a missing config file, a failing error check); its alert ends with
    `settings.retry_note`."""
    run = Runner(settings, services, log, subject, "warehouse")
    try:
        with run.step("warehouse"):
            info = build_warehouse(
                data_store(settings), run.run_date, settings.config, now=services.now()
            )
    except StepFailed:
        run.record("failed")
        raise
    run.warnings += [f"data check: {w}" for w in info.checks.warnings]
    marts = [f"{WAREHOUSE}/{info.date}/marts/{m}.parquet" for m in info.marts]
    run.record(
        "ok",
        inputs={
            "landing": {s: f"{r.run_date}" for s, r in info.landing.items()},
            "config": info.config,
        },
        outputs=[info.database, *marts],
    )  # fmt: skip
    return info


def prepare(settings: RunSettings, services: Services, log: JsonLog, subject: str) -> str:
    """Extract and build the warehouse; returns its URL. Raises StepFailed (the failed step
    has its ledger record and its alert)."""
    extract_step(settings, services, log, subject)
    info = warehouse_step(settings, services, log, subject)
    return data_store(settings).url(info.database)


# --- one report -----------------------------------------------------------------------------------


def run_report_job(
    report: Report, settings: RunSettings, services: Services, log: JsonLog | None = None
) -> int:
    """Run one report. Returns the exit code: 0 for success (or already sent), 1 for failure.

    Without `settings.warehouse` it extracts and builds the warehouse first; a failure there
    records the report as skipped."""
    log = log or JsonLog()
    anchor = resolve_anchor(report, settings.anchor, services.now())
    dry = settings.dry_run
    store = data_store(settings)
    # A private run to one chat must not block the real send, and the other way round
    uses_marker = not dry and settings.to is None
    subject = f"report {report.id}"
    log.info(
        f"report {report.id} for {anchor}", step="start", report=report.id, anchor=str(anchor),
        dry_run=dry, force=settings.force, to=settings.to,
    )  # fmt: skip
    run = Runner(settings, services, log, subject, f"report-{report.id}")
    inputs: dict = {"report": report.id, "anchor": f"{anchor:%Y-%m-%d}"}
    outputs: list[str] = []
    try:
        if uses_marker and not settings.force:
            with run.step("check"):
                found = already_sent(store, report.id, anchor)
            if found:
                log.info(
                    f"The report {report.id} for {anchor} was already sent ({found}); "
                    "use --force to send it again",
                    step="check", already_sent=True, report=report.id,
                )  # fmt: skip
                return 0
        if settings.warehouse is None:
            try:
                location = prepare(replace(settings, run_id=run.run_id), services, log, subject)
            except StepFailed as failed:
                run.error = f"step {failed.step} failed"
                run.record("skipped", reason=f"step {failed.step} failed", inputs=inputs)
                log.error(f"report {report.id} failed", step="end", report=report.id)
                return 1
            run.settings = replace(settings, warehouse=location)
        status = _report_steps(run, report, anchor, inputs, outputs)
    except StepFailed:
        run.record("failed", inputs=inputs, outputs=outputs)
        _write_index(run)
        log.error(
            f"report {report.id} failed", step="end", report=report.id,
            seconds_by_step=run.timings,
        )  # fmt: skip
        return 1
    run.record(status, inputs=inputs, outputs=outputs)
    _write_index(run)
    log.info(
        f"report {report.id} for {anchor} finished in {time.monotonic() - run.started:.1f}s",
        step="end", report=report.id, status=status, seconds_by_step=run.timings, dry_run=dry,
    )  # fmt: skip
    return 0


def already_sent(store: Store, report_id: str, anchor: date) -> str | None:
    """What says the report went out for the anchor: a ledger record or an old sent-marker."""
    record = sent_record(store, report_id, anchor)
    if record is not None:
        return f"ledger {record.key}"
    found = next((k for k in marker_keys(report_id, anchor) if store.exists(k)), None)
    return f"marker {found}" if found else None


def _report_steps(
    run: Runner, report: Report, anchor: date, inputs: dict, outputs: list[str]
) -> str:
    """Open the warehouse, build, store and deliver; returns the status (`sent` or `quiet`).
    Raises StepFailed."""
    settings, log = run.settings, run.log
    store = data_store(settings)
    uses_marker = not settings.dry_run and settings.to is None
    with tempfile.TemporaryDirectory() as tmp:
        with run.step("model"):
            location = warehouse_url(settings.store, settings.warehouse)
            db = open_warehouse(local_warehouse(location, Path(tmp)), anchor)
            ctx = QueryContext.create(db.con, run=db.run, checks=db.checks)
            inputs["warehouse"] = location
            inputs["landing"] = dict(
                db.con.execute(
                    "select source, strftime(run_date, '%Y-%m-%d') from warehouse_landing"
                ).fetchall()
            )
        for warning in db.checks.warnings:
            log.warning(f"data check: {warning.describe()}", step="model")
            run.warnings.append(f"data check: {warning.describe()}")
        with run.step("report"):
            built = build_report(report, ctx, Path(tmp))
        for overflow in built.overflows:
            log.warning(f"text overflow: {overflow.describe()}", step="report")
            run.warnings.append(f"text overflow: {overflow.describe()}")

        prefix = f"reports/{report.id}/{anchor:%Y-%m-%d}"
        with run.step("upload"):
            for path in built.files:
                store.upload(f"{prefix}/{path.name}", path)
                outputs.append(f"{prefix}/{path.name}")
            log.info(f"stored {len(built.files)} files in {store.url(prefix)}", step="upload")

        held = conditions(report, built, ctx, db.checks)
        if held and not any(ok for _, ok in held):
            log.info(
                f"no condition of deliver.when holds ({describe(held)}): nothing is sent",
                step="when", report=report.id,
            )  # fmt: skip
            return "quiet"
        if held:
            log.info(f"deliver.when: {describe(held)}", step="when")

        links = _publish_steps(run, report, built, anchor)
        done = set()
        if uses_marker and not settings.force:
            done = delivered_targets(store, report.id, anchor)
        with run.step("deliver"):
            _deliver(run, report, built, links, done)

        if uses_marker:
            _write_marker(run, store, report, anchor, links, settings.warehouse)
    return "sent"


def _write_index(run: Runner) -> None:
    with run.step("index", fatal=False, consequence="reports/index.json is not up to date."):
        write_index(data_store(run.settings), run.services.now())


# --- deliver.when ---------------------------------------------------------------------------------


def _component_facets(report: Report, built: BuildResult, ctx: QueryContext, name: str):
    """The facets of a component in this build: from its slots and sheets, else run once with
    the report's parameters (a component only in a text block)."""
    found: list[Facet] = []
    for page in built.run.pages:
        for slot in page.slots:
            if slot.slot.ref.bound.id == name:
                found += slot.facets
    for sheet in built.run.sheets:
        if sheet.ref.bound.id == name:
            found += sheet.facets
    if found:
        return found
    return run_facets(report.components[name], ctx, dict(report.params))


def _regular_rows(facet: Facet) -> int:
    rows = facet.result.rows
    if "is_other" in rows:
        rows = rows[~rows["is_other"].fillna(False).astype(bool)]
    return len(rows)


def conditions(
    report: Report, built: BuildResult, ctx: QueryContext, checks: CheckReport
) -> list[tuple[str, bool]]:
    """Each condition of `deliver.when` with whether it holds; empty when there is none."""
    held: list[tuple[str, bool]] = []
    for condition in report.spec.deliver.when:
        if condition.insight is not None:
            ok = any(
                i.rule == condition.insight
                for page in built.run.pages
                for slot in page.slots
                for i in slot.candidates
            )
            held.append((f"insight {condition.insight}", ok))
        elif condition.rows is not None:
            facets = _component_facets(report, built, ctx, condition.rows)
            held.append((f"rows {condition.rows}", any(_regular_rows(f) for f in facets)))
        else:
            held.append(("checks warn", bool(checks.warnings)))
    return held


def describe(held: Sequence[tuple[str, bool]]) -> str:
    return ", ".join(f"{name}: {'yes' if ok else 'no'}" for name, ok in held)


# --- publishing and messages ----------------------------------------------------------------------


def _files(built: BuildResult, kinds: Sequence[str]) -> list[Path]:
    """The output files of a build by their kind (`pdf`, `xlsx`, `json`) that exist."""
    by_kind = {"pdf": built.pdf, "xlsx": built.xlsx, "json": built.bundle}
    return [by_kind[kind] for kind in kinds if by_kind[kind] is not None]


def _publish_steps(run: Runner, report: Report, built: BuildResult, anchor: date) -> dict[int, str]:
    """Publish what the entries' `publish` says to the sink of their audiences, once per sink
    and name, before any message (the messages carry the link). Returns the link of each entry
    (by its position in `deliver.to`) that has one. A failed upload is a warning and an admin
    notice, never a failed run: the messages go without the link."""
    settings = project()
    wanted: dict[tuple[str, str], list[Path]] = {}  # (sink, name) -> files
    audience_of: dict[tuple[str, str], str] = {}
    keys: dict[int, tuple[str, str]] = {}
    for index, entry in enumerate(report.spec.deliver.to):
        if entry.publish is None:
            continue
        (sink,) = settings.sink_endpoints(entry.audiences)
        name = render(
            entry.publish.name,
            context(report, anchor, report.params),
            f"{report.source}: deliver.to.{index + 1}.publish.name",
        )
        key = keys[index] = (sink, name)
        files = wanted.setdefault(key, [])
        files += [f for f in _files(built, entry.publish.files) if f not in files]
        audience_of.setdefault(key, settings.audience_of(sink, entry.audiences) or "")
    published: dict[tuple[str, str], str] = {}
    router, s = run.services.router, run.settings
    for (sink, name), files in wanted.items():
        kind = router.endpoint(sink).kind
        record = {"channel": kind, "target": sink, "audience": audience_of[(sink, name)]}
        if s.dry_run:
            run.log.info(f"dry run: no upload to {sink}", step="publish", target=sink)
            run.deliveries.append(Delivery(status="dry_run", folder=name, **record))
            continue
        if router.address(sink) is None:
            run.log.warning(
                f"The endpoint {sink} has no address ({router.endpoint(sink).env} is not set): "
                "the report goes out without a link",
                step="publish",
            )
            continue
        url = None
        with run.step("publish", fatal=False, consequence="The report goes out without the link."):
            url = router.publish(sink, name, files)
        status = "ok" if url else "failed"
        run.deliveries.append(Delivery(status=status, folder=name, url=url, **record))
        if url:
            published[(sink, name)] = url
    return {i: published[k] for i, k in keys.items() if k in published}


def _image(built: BuildResult, page: str) -> Path:
    """The PNG of a page of `outputs.png`; a repeated page's base id means its first repeat."""
    if page in built.pngs:
        return built.pngs[page]
    for run in built.run.pages:
        if run.page.base == page and run.page.id in built.pngs:
            return built.pngs[run.page.id]
    raise ValueError(f"no PNG of page {page} in this build")


def message_of(entry: DeliverEntry, built: BuildResult, link: str | None) -> Message:
    """The message of a `deliver.to` entry: its text, image and documents from the build, and
    the link of the sink (the text still holds its placeholder; the router fills it in)."""
    documents = []
    for kind in entry.documents:
        found = _files(built, [kind])
        if not found:
            raise ValueError(f"the build has no {kind} to send")
        documents.append(found[0])
    return Message(
        text=built.run.texts[entry.text] if entry.text else "",
        image=_image(built, entry.image) if entry.image else None,
        documents=tuple(documents),
        links={FILES_URL_NAME: link} if link else {},
    )


def _deliver(
    run: Runner, report: Report, built: BuildResult, links: dict[int, str], done: set[str]
) -> None:
    """Send every message endpoint of every entry its message. Every endpoint is tried even
    when one fails; the failures are raised together at the end (the ledger has each)."""
    settings, router, log = project(), run.services.router, run.log
    failures: list[tuple[str, BaseException]] = []
    empty = built.run.empty_text
    if empty is not None:
        log.info("deliver.when_empty: the window has no sales, only its text is sent", step="when")
    for index, entry in enumerate(report.spec.deliver.to):
        audiences = [run.settings.to] if run.settings.to else entry.audiences
        if empty is not None:
            message = Message(text=empty)
        else:
            message = message_of(entry, built, links.get(index))
        for endpoint in settings.message_endpoints(audiences):
            if endpoint in done:
                log.info(
                    f"the {endpoint} endpoint got this report in an earlier run: skipped",
                    step="deliver", target=endpoint,
                )  # fmt: skip
                continue
            record = {
                "channel": router.endpoint(endpoint).kind,
                "target": endpoint,
                "audience": settings.audience_of(endpoint, audiences),
            }
            if run.settings.dry_run:
                log.info(
                    f"dry run: nothing is sent. To {endpoint}: "
                    f"{', '.join(message.file_names) or 'a message'}, with the text:\n"
                    f"{message.filled().text}",
                    step="deliver", target=endpoint,
                )  # fmt: skip
                run.deliveries.append(Delivery(status="dry_run", **record))
                continue
            try:
                ids = router.send(endpoint, message)
            except Exception as error:  # noqa: BLE001 - the other endpoints still get theirs
                sent = error.sent if isinstance(error, SendError) else []
                cause = error.cause if isinstance(error, SendError) else error
                run.deliveries.append(Delivery(
                    status="failed", message_ids=sent, **record,
                    error=f"{type(cause).__name__}: {scrub(str(cause))}"[:300],
                ))  # fmt: skip
                failures.append((endpoint, cause))
                continue
            run.deliveries.append(Delivery(status="ok", message_ids=ids, **record))
            sent_files = ", ".join(message.file_names) or "a message"
            log.info(f"sent {sent_files} to the {endpoint} endpoint", step="deliver")
    if len(failures) == 1:
        raise failures[0][1]
    if failures:
        raise RuntimeError(
            "; ".join(f"{e}: {type(c).__name__}: {scrub(str(c))}" for e, c in failures)
        )


def _write_marker(
    run: Runner,
    store: Store,
    report: Report,
    anchor: date,
    links: dict[int, str],
    location: str,
) -> None:
    key = marker_key(report.id, anchor)
    note = (
        f"The report {report.id} for {anchor} was sent, but the sent-marker could not be "
        "written. The ledger records the send; only an image from before the ledger, after a "
        "rollback, would send it again."
    )
    settings = project()
    with run.step("marker", fatal=False, consequence=note):
        payload = {
            "report": report.id,
            "anchor": str(anchor),
            "sent_at": run.services.now().isoformat(timespec="seconds"),
            "to": sorted({
                e for entry in report.spec.deliver.to
                for e in settings.message_endpoints(entry.audiences)
            }),
            "drive_url": next(iter(links.values()), None),
            "warehouse": location,
        }  # fmt: skip
        store.write_text(key, json.dumps(payload, indent=2))


# --- every scheduled report -----------------------------------------------------------------------


def run_scheduled(
    reports: Sequence[Report], settings: RunSettings, services: Services, log: JsonLog | None = None
) -> int:
    """Run every report that has a schedule, one after the other on one extraction and
    warehouse. Returns 1 if any of them failed. The release's dry run uses this, so every
    scheduled report must build before a release is promoted."""
    log = log or JsonLog()
    scheduled = [r for r in sorted(reports, key=lambda r: r.id) if r.spec.schedule is not None]
    log.info(
        f"{len(scheduled)} scheduled report(s): {', '.join(r.id for r in scheduled) or 'none'}",
        step="start", dry_run=settings.dry_run,
    )  # fmt: skip
    if not scheduled:
        return 0
    run_id = settings.run_id or new_run_id(services.now())
    try:
        location = prepare(replace(settings, run_id=run_id), services, log, "scheduled reports")
    except StepFailed:
        log.error("scheduled reports failed", step="end")
        return 1
    shared = replace(settings, warehouse=location, run_id=run_id)
    failed = [r.id for r in scheduled if run_report_job(r, shared, services, log) != 0]
    if failed:
        log.error(f"scheduled report(s) failed: {', '.join(failed)}", step="end")
        return 1
    return 0
