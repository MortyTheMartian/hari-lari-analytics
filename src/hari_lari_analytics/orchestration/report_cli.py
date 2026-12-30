"""The report CLI `hari-lari-report`: run, build, validate and list the schedules of the reports.

```text
hari-lari-report run --report weekly [--anchor YYYY-MM-DD] [--dry-run] [--to admin] [--force]
                     [--warehouse <date|path>]
hari-lari-report run --scheduled [--dry-run]
hari-lari-report build --report weekly [--warehouse <date|path>] [--anchor YYYY-MM-DD]
                       [--out DIR] [--strict]
hari-lari-report event --event-name "Quiz Night" --date YYYY-MM-DD --hours 17-21 [--recurring]
                       [--weeks 4] [--exclude YYYY-MM-DD] [--warehouse <date|path>] [--out DIR]
                       [--no-send]
hari-lari-report gallery [--warehouse <date|path>] [--anchor YYYY-MM-DD] [--out DIR] [--no-png]
hari-lari-report validate
hari-lari-report schedules [--json]
hari-lari-report schema [--check]
```

`run` is the job (plan 9.7, `delivery.py`): extract, build the warehouse, build the report,
store, deliver and mark as sent; `--scheduled` runs every report with a schedule on one
extraction. `build` opens a stored warehouse read-only (default: `warehouse/latest.json` under
the data root; `hari-lari-warehouse build` writes it), runs the report and writes its
outputs (PDF, PNG pages, text, workbook, JSON bundle) to
`data/output/reports/<report>/<anchor>/`; it never sends anything. `--strict` fails when a text
runs over its slot. `event` builds the one-page report of an event the same way and sends it to
the audience of `reports/event.yml` (the admin chat); `--no-send` only builds it. `gallery`
draws every component with a visual on the warehouse, one page each, to
`data/output/gallery/` (plan 8.7). `validate` loads every component and report as strictly as a
build would and checks the three JSON Schemas; `schedules` lists the reports with a schedule, as
`deploy/` reads them. `--reports` and `--components` before the command point at other folders.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import TextIO

from hari_lari_analytics.analysis.queries import QueryContext
from hari_lari_analytics.core import landing
from hari_lari_analytics.core.config import CONFIG_HELP, config_location
from hari_lari_analytics.core.project import project
from hari_lari_analytics.core.store import DATA_ROOT_HELP, data_root, make_store
from hari_lari_analytics.orchestration import delivery
from hari_lari_analytics.presentation import components as components_module
from hari_lari_analytics.presentation import gallery
from hari_lari_analytics.presentation import reports as reports_module
from hari_lari_analytics.presentation.builder import BuildResult, build_report
from hari_lari_analytics.presentation.components import Component, ComponentError, components_dir
from hari_lari_analytics.presentation.outputs import bundle_schema
from hari_lari_analytics.presentation.reports import (
    SCHEMA_REF,
    Report,
    ReportError,
    expand,
    load_report,
    reports_dir,
    slug,
)
from hari_lari_analytics.presentation.visuals.theme import DEFAULT_THEME
from hari_lari_analytics.sources.moka.run import DEFAULT_SINCE
from hari_lari_analytics.warehouse.build import WAREHOUSE_HELP, read_warehouse
from hari_lari_analytics.warehouse.inputs import InputError

DEFAULT_OUT = Path("data/output/reports")
DEFAULT_GALLERY = Path("data/output/gallery")


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="hari-lari-report",
        description="Build, validate and schedule the reports of the reporting framework.",
    )
    parser.add_argument("--reports", type=Path, help="the folder of the report files")
    parser.add_argument("--components", type=Path, help="the folder of the component files")
    commands = parser.add_subparsers(dest="command", required=True)

    add_run_parser(commands)

    build = commands.add_parser("build", help="build the outputs of one report")
    build.add_argument("--report", required=True, help="a report id, or the path of its file")
    build.add_argument("--warehouse", help=WAREHOUSE_HELP)
    build.add_argument("--data-root", help=DATA_ROOT_HELP)
    build.add_argument(
        "--anchor",
        type=date.fromisoformat,
        metavar="YYYY-MM-DD",
        help="last day of the report (default: the report's `anchor` parameter, else the rule "
        "of project.yml)",
    )
    build.add_argument(
        "--out", type=Path, help=f"the output folder (default: {DEFAULT_OUT}/<report>/<anchor>)"
    )
    build.add_argument("--strict", action="store_true", help="fail when a text runs over its slot")

    add_event_parser(commands)

    gallery = commands.add_parser(
        "gallery", help="draw every component on one run, one page each (a visual check)"
    )
    gallery.add_argument("--warehouse", help=WAREHOUSE_HELP)
    gallery.add_argument("--data-root", help=DATA_ROOT_HELP)
    gallery.add_argument(
        "--anchor", type=date.fromisoformat, metavar="YYYY-MM-DD", help="last day of the data"
    )
    gallery.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_GALLERY,
        help=f"the output folder (default: {DEFAULT_GALLERY})",
    )
    gallery.add_argument("--no-png", action="store_true", help="write the PDF only")
    gallery.add_argument(
        "--strict", action="store_true", help="fail when a text runs over its slot"
    )

    commands.add_parser("validate", help="check every report, component and JSON Schema")

    schedules = commands.add_parser("schedules", help="list the reports that have a schedule")
    schedules.add_argument("--json", action="store_true", help="print JSON, for deploy/")

    schema = commands.add_parser(
        "schema", help="write the JSON Schemas of components, reports and the bundle"
    )
    schema.add_argument(
        "--check", action="store_true", help="only check that the files are up to date"
    )
    return parser.parse_args(argv)


def add_event_parser(commands) -> None:
    event = commands.add_parser(
        "event",
        help="build the one-page report of one event against a comparable period and send it to "
        "the admin chat on Telegram",
    )
    event.add_argument("--event-name", required=True, help="the title of the page")
    event.add_argument(
        "--date", required=True, type=date.fromisoformat, metavar="YYYY-MM-DD",
        help="the day of the event",
    )  # fmt: skip
    event.add_argument(
        "--hours", required=True, metavar="FROM-TO",
        help="the hours of the event, such as 17-21 or 17:30-21:00 (the end is not included)",
    )  # fmt: skip
    event.add_argument(
        "--recurring", action="store_true",
        help="a weekly event: compare with the weekdays next to it (the day before and the day "
        "after) instead of the same weekday, which holds the event too",
    )  # fmt: skip
    event.add_argument(
        "--weeks", type=int, default=4, help="how many weeks back to compare with (default: 4)"
    )
    event.add_argument(
        "--exclude", type=date.fromisoformat, action="append", default=[], metavar="YYYY-MM-DD",
        help="a day to leave out of the comparison, such as another event (repeatable)",
    )  # fmt: skip
    event.add_argument("--warehouse", help=WAREHOUSE_HELP)
    event.add_argument("--data-root", help=DATA_ROOT_HELP)
    event.add_argument(
        "--out", type=Path, help=f"the output folder (default: {DEFAULT_OUT}/event/<date>_<name>)"
    )
    event.add_argument(
        "--strict", action="store_true",
        help="fail when a text runs over its slot, and send nothing",
    )  # fmt: skip
    event.add_argument("--no-send", action="store_true", help="only build the files")
    event.add_argument("--gcp-project", default=os.environ.get("GCP_PROJECT"))


def add_run_parser(commands) -> None:
    run = commands.add_parser(
        "run", help="extract, build, store and deliver a report (by hand; the tick runs them daily)"
    )
    which = run.add_mutually_exclusive_group(required=True)
    which.add_argument("--report", help="a report id, or the path of its file")
    which.add_argument(
        "--scheduled", action="store_true", help="every report with a schedule, on one extraction"
    )
    run.add_argument(
        "--anchor", type=date.fromisoformat, metavar="YYYY-MM-DD",
        help="last day of the report (default: the report's `anchor` parameter, else the rule "
        "of project.yml)",
    )  # fmt: skip
    run.add_argument(
        "--warehouse",
        help="an existing warehouse instead of a new extraction and build: a run date, or the "
        "path or gs:// URL of a warehouse.duckdb or of its folder",
    )  # fmt: skip
    add_job_options(run)


def add_job_options(parser: argparse.ArgumentParser) -> None:
    """The options of a run that may send (`run`, and `hari-lari-pipeline tick`)."""
    env = os.environ.get
    parser.add_argument(
        "--dry-run", action="store_true",
        help="do everything except sending; files go under dry-run/",
    )  # fmt: skip
    parser.add_argument(
        "--to", choices=sorted(project().audiences),
        help="send every message to this audience's chats instead; not recorded as sent",
    )  # fmt: skip
    parser.add_argument("--force", action="store_true", help="send even if it was already sent")
    parser.add_argument("--data-root", help=DATA_ROOT_HELP)
    parser.add_argument("--config", help=CONFIG_HELP)
    parser.add_argument(
        "--drive-folder-id", default=env("DRIVE_FOLDER_ID"),
        help="the folder of every Drive endpoint (default: DRIVE_FOLDER_ID)",
    )  # fmt: skip
    # The extraction: the same options and environment variables as hari-lari-extract
    parser.add_argument("--since", default=DEFAULT_SINCE, help="first day of the extraction")
    parser.add_argument(
        "--token-store", choices=["file", "secret"], default=env("TOKEN_STORE", "file")
    )
    parser.add_argument(
        "--token-file", type=Path,
        default=Path(env("MOKA_TOKEN_FILE", "extraction/moka/.token.json")),
    )  # fmt: skip
    parser.add_argument("--gcp-project", default=env("GCP_PROJECT"))
    parser.add_argument("--token-secret", default=env("MOKA_TOKEN_SECRET", "moka-oauth-token"))


# --- run ------------------------------------------------------------------------------------------


def make_router(gcp_project: str | None, drive_folder_id: str | None = None):
    """The router of the endpoints (Telegram, Drive), from secrets and options. Nothing is built
    before it is used, so a dry run needs no credential."""
    from hari_lari_analytics.core.project import Endpoint
    from hari_lari_analytics.distribution import settings as secrets
    from hari_lari_analytics.distribution.drive import DriveSink, drive_session
    from hari_lari_analytics.distribution.router import Router
    from hari_lari_analytics.distribution.telegram import TelegramChannel, TelegramClient

    def get(spec: tuple[str, str]) -> str:
        return secrets.get_secret(spec, gcp_project)

    def telegram() -> TelegramChannel:
        return TelegramChannel(TelegramClient(get(secrets.BOT_TOKEN)))

    def drive() -> DriveSink:
        return DriveSink(
            drive_session(
                get(secrets.DRIVE_CLIENT_ID),
                get(secrets.DRIVE_CLIENT_SECRET),
                get(secrets.DRIVE_REFRESH_TOKEN),
            )
        )

    def address(name: str, endpoint: Endpoint) -> str | None:
        """A chat id comes from the secret (a variable in the job); a folder id is a plain
        variable, or the option."""
        if endpoint.kind == "drive":
            return drive_folder_id or os.environ.get(endpoint.env) or None
        return get((endpoint.env, endpoint.secret))

    return Router({"telegram": telegram}, {"drive": drive}, address)


def run_services(args: argparse.Namespace, log) -> delivery.Services:
    """The Moka extraction and the router of a run, from its options."""
    from hari_lari_analytics.sources.moka.cli import make_store
    from hari_lari_analytics.sources.moka.client import MokaClient
    from hari_lari_analytics.sources.moka.run import run_extraction
    from hari_lari_analytics.sources.moka.tokens import TokenManager

    def extract(out: str):
        try:
            store = make_store(args)
        except SystemExit as error:  # a missing option; report it as a failed step
            raise RuntimeError(str(error)) from None
        client = MokaClient(TokenManager(store))
        return run_extraction(
            client, out, since=args.since, log=lambda m: log.info(m, step="extract")
        )

    router = make_router(args.gcp_project, args.drive_folder_id)
    return delivery.Services(extract=extract, router=router)


def cmd_run(args: argparse.Namespace) -> int:
    from hari_lari_analytics.core.log import JsonLog
    from hari_lari_analytics.sources.moka.cli import load_env

    load_env()
    log = JsonLog()
    settings = delivery.RunSettings(
        store=make_store(data_root(args.data_root)),
        config=config_location(args.config),
        anchor=args.anchor,
        dry_run=args.dry_run,
        force=args.force,
        to=args.to,
        warehouse=args.warehouse,
    )
    services = run_services(args, log)
    components = load_components(args.components)
    if args.scheduled:
        directory = args.reports or reports_dir()
        reports = reports_module.load_reports(components, directory)
        return delivery.run_scheduled(list(reports.values()), settings, services, log)
    report = find_report(args.report, components, args.reports)
    return delivery.run_report_job(report, settings, services, log)


# --- loading --------------------------------------------------------------------------------------


def load_components(directory: Path | None) -> dict[str, Component]:
    return components_module.load_components(directory)


def find_report(reference: str, components: dict[str, Component], directory: Path | None) -> Report:
    """A report by id from the reports folder, or from a path to its file."""
    path = Path(reference)
    if path.suffix == ".yml" and path.exists():
        return load_report(path, components)
    folder = directory or reports_dir()
    path = folder / f"{reference}.yml"
    if not path.exists():
        known = ", ".join(sorted(p.stem for p in folder.glob("*.yml"))) or "none"
        raise ReportError(f"no report {reference} in {folder} (known: {known})")
    return load_report(path, components)


# --- build ----------------------------------------------------------------------------------------


def cmd_build(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    components = load_components(args.components)
    report = find_report(args.report, components, args.reports)
    anchor = reports_module.resolve_anchor(report, args.anchor)
    with read_warehouse(make_store(data_root(args.data_root)), args.warehouse, anchor) as db:
        ctx = QueryContext.create(db.con, run=db.run, checks=db.checks)
        print(
            f"Run {db.run.name}, data through {ctx.calendar.anchor:%d %b %Y}, "
            f"{len(db.checks.warnings)} data-check warning(s)",
            file=err,
        )
        target = args.out or DEFAULT_OUT / report.id / f"{ctx.calendar.anchor:%Y-%m-%d}"
        result = build_report(report, ctx, target)
    return print_result(result, args.strict, out, err)


def print_result(result: BuildResult, strict: bool, out: TextIO, err: TextIO) -> int:
    for path in result.files:
        print(path, file=out)
    for found in result.overflows:
        print(f"Warning: {found.describe()}", file=err)
    if result.overflows and strict:
        print(f"Error: {len(result.overflows)} text(s) run over their slots", file=err)
        return 1
    return 0


# --- event ----------------------------------------------------------------------------------------


def cmd_event(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    """The report `event` with its parameters from the options, anchored on the event's day, and
    sent to its audience (the admin chat) unless `--no-send`."""
    name = args.event_name.strip()
    if not name:
        raise ReportError("--event-name is empty")
    report = find_report("event", load_components(args.components), args.reports)
    params = {
        **report.spec.params,
        "event_name": name,
        "hours": args.hours,
        "recurring": args.recurring,
        "weeks": args.weeks,
        "exclude": [d.isoformat() for d in args.exclude],
    }
    report = replace(report, spec=report.spec.model_copy(update={"params": params}))
    expand(report, args.date)  # wrong hours or weeks fail before the warehouse is opened
    with read_warehouse(make_store(data_root(args.data_root)), args.warehouse, args.date) as db:
        ctx = QueryContext.create(db.con, run=db.run, checks=db.checks)
        if args.date not in ctx.calendar.trading_dates:
            last = max(ctx.calendar.trading_dates, default=None)
            until = f"the last day with sales up to then is {last}" if last else "it has no sales"
            raise ReportError(
                f"no sales on {args.date} in warehouse {db.run.name}: {until}. For newer sales run "
                "`hari-lari-extract run` and `hari-lari-warehouse build` first"
            )
        target = args.out or DEFAULT_OUT / report.id / f"{args.date}_{slug(name)}"
        result = build_report(report, ctx, target)
    code = print_result(result, args.strict, out, err)
    if code == 0 and not args.no_send:
        send_event(report, result, args.gcp_project, out)
    return code


def send_event(report: Report, built: BuildResult, gcp_project: str | None, out: TextIO) -> None:
    """Send the messages of `deliver.to`. An event is sent each time the command runs: it has no
    sent-marker and no ledger record."""
    from hari_lari_analytics.distribution.notices import scrub
    from hari_lari_analytics.sources.moka.cli import load_env

    load_env()
    router = make_router(gcp_project)
    for entry in report.spec.deliver.to:
        message = delivery.message_of(entry, built, None)
        for endpoint in project().message_endpoints(entry.audiences):
            try:
                router.send(endpoint, message)
            except Exception as error:  # noqa: BLE001 - the files are built: say so
                raise ReportError(
                    f"the report is built, but was not sent to {endpoint}: {scrub(str(error))}"
                ) from None
            kind = router.endpoint(endpoint).kind
            print(f"Sent to the {endpoint} chat ({kind})", file=out)


# --- gallery --------------------------------------------------------------------------------------


def cmd_gallery(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    components = load_components(args.components)
    root = make_store(data_root(args.data_root))
    with read_warehouse(root, args.warehouse, args.anchor) as db:
        ctx = QueryContext.create(db.con, run=db.run, checks=db.checks)
        print(f"Run {db.run.name}, data through {ctx.calendar.anchor:%d %b %Y}", file=err)
        result, skipped = gallery.build_gallery(
            components, ctx, args.out, png=not args.no_png, theme=DEFAULT_THEME
        )
    for path in result.files:
        print(path, file=out)
    for item in skipped:
        print(f"Skipped {item.component}: {item.reason}", file=err)
    for found in result.overflows:
        print(f"Warning: {found.describe()}", file=err)
    if result.overflows and args.strict:
        print(f"Error: {len(result.overflows)} text(s) run over their slots", file=err)
        return 1
    return 0


# --- validate -------------------------------------------------------------------------------------


def unapplied_filters(report: Report) -> list[str]:
    """For each filter of the report, the slots it does not apply to (the page and slot
    numbers), as lines for `validate`."""
    lines = []
    pages = expand(report, project().reference_date)
    for kind in ("where", "focus"):
        for dimension in getattr(report.spec.filters, kind):
            missed = [
                f"{p.id}/{i}"
                for p in pages
                for i, s in enumerate(p.slots, start=1)
                if not any(
                    f.origin == "report" and (f.kind, f.dimension) == (kind, dimension)
                    for f in s.ref.filters
                )
            ]
            if missed:
                lines.append(
                    f"filters.{kind}.{dimension} does not apply to slot(s): {', '.join(missed)}"
                )
    return lines


def cmd_validate(args: argparse.Namespace, out: TextIO) -> int:
    problems = 0
    try:
        components = load_components(args.components)
    except ComponentError as error:
        print(f"FAIL {error}", file=out)
        print("Fix the components first (hari-lari-component validate)", file=out)
        return 1
    directory = args.reports or reports_dir()
    paths = sorted(directory.glob("*.yml")) if directory.is_dir() else []
    for path in paths:
        try:
            report = load_report(path, components)
        except ReportError as error:
            problems += 1
            print(f"FAIL {error}", file=out)
            continue
        notes = []
        if not path.read_text().startswith(SCHEMA_REF):
            notes.append(f"the first line should be `{SCHEMA_REF}`")
        notes += unapplied_filters(report)
        pages = expand(report, project().reference_date)
        summary = f"{len(pages)} page(s)" + (
            f", schedule {report.spec.schedule.cron}" if report.spec.schedule else ""
        )
        print(f"ok   {report.id} ({'; '.join([summary, *notes])})", file=out)
    for _, path, text in schema_checks():
        if not path.exists() or path.read_text() != text:
            problems += 1
            print(f"FAIL schema/{path.name} is out of date: run hari-lari-report schema", file=out)
    print(
        f"{len(paths)} report(s), {len(components)} component(s), {problems} problem(s)", file=out
    )
    return 1 if problems else 0


def schema_checks() -> list[tuple[str, Path, str]]:
    """The JSON Schema files of components, reports, the bundle and the landing manifest, with
    the text they should have: the report schema lists the packaged components."""
    packaged = sorted(p.stem for p in components_dir().glob("*.yml"))
    return [
        ("component", components_module.schema_path(), components_module.schema_text()),
        ("report", reports_module.schema_path(), reports_module.schema_text(packaged)),
        ("bundle", bundle_schema.schema_path(), bundle_schema.schema_text()),
        ("landing manifest", landing.schema_path(), landing.schema_text()),
    ]


# --- schedules ------------------------------------------------------------------------------------


def schedules(reports: dict[str, Report]) -> list[dict]:
    """The reports on the daily tick: the cron whose day fields say when each is due."""
    found = []
    for report in sorted(reports.values(), key=lambda r: r.id):
        s = report.spec.schedule
        if s is None:
            continue
        found.append(
            {
                "report": report.id,
                "cron": s.cron,
                "timezone": project().timezone,
                "enabled": s.enabled,
                "args": ["run", "--report", report.id],
            }
        )
    return found


def cmd_schedules(args: argparse.Namespace, out: TextIO) -> int:
    components = load_components(args.components)
    directory = args.reports or reports_dir()
    reports = reports_module.load_reports(components, directory)
    rows = schedules(reports)
    if args.json:
        print(json.dumps(rows, indent=2), file=out)
    else:
        for row in rows:
            state = "" if row["enabled"] else " (paused)"
            print(f"{row['report']}: {row['cron']} {row['timezone']}{state}", file=out)
        if not rows:
            print("No report has a schedule", file=out)
    return 0


# --- schema ---------------------------------------------------------------------------------------


def cmd_schema(args: argparse.Namespace, out: TextIO) -> int:
    checks = schema_checks()
    if args.check:
        stale = [p for _, p, text in checks if not p.exists() or p.read_text() != text]
        for _, path, _ in checks:
            print(f"{path} is {'out of date' if path in stale else 'up to date'}", file=out)
        return 1 if stale else 0
    for _, path, text in checks:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        print(f"Wrote {path}", file=out)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    out, err = sys.stdout, sys.stderr
    try:
        if args.command == "run":
            return cmd_run(args)
        if args.command == "build":
            return cmd_build(args, out, err)
        if args.command == "event":
            return cmd_event(args, out, err)
        if args.command == "gallery":
            return cmd_gallery(args, out, err)
        if args.command == "validate":
            return cmd_validate(args, out)
        if args.command == "schedules":
            return cmd_schedules(args, out)
        return cmd_schema(args, out)
    except (ValueError, InputError) as error:
        print(f"Error: {error}", file=err)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
