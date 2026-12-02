"""The ops alerts (plan t22, D30; docs/architecture.md, "Alerts and notices"): every message to
the `admin` audience goes through `Alerts.send`, which sends it once per key and scope.

The key says what an alert is about: the ledger step and what happened to it
(`extract-moka.failed`, `warehouse.failed`, `report-weekly.failed`, `report-weekly.publish`,
`extract-moka.token`, `extract-moka.stale`, `report-weekly.late`, `tick.missed`). The scope says
when it may be sent again:

- **per tick** for a failed step or a step's notice: the run date and the scheduled tick
  (`2026-11-30 04:00`), so Cloud Run's retry of a failed tick stays silent while the 06:00 tick
  alerts again and says that it was the last try; a run by hand is its own scope;
- **per day** for a stale source, a missed tick and a late report;
- **per week** for the token reminder, and per day in the token's last week.

The last scopes of a key are kept in `alerts/<key>.json` under the data root. An alert that
did not reach every admin chat is not recorded, so the next run sends it again. A dry run sends
nothing and records nothing: the log shows what would have gone out.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from hari_lari_analytics.core.landing import LANDING, landed_dates, read_manifest
from hari_lari_analytics.core.log import JsonLog
from hari_lari_analytics.core.project import project
from hari_lari_analytics.core.store import Store
from hari_lari_analytics.distribution.notices import scrub
from hari_lari_analytics.distribution.router import Router
from hari_lari_analytics.orchestration.ledger import run_dates

ALERTS = "alerts"
KEY = re.compile(r"^[a-z0-9_-]+(\.[a-z0-9_-]+)?$")
KEEP_SCOPES = 20  # the scopes kept per key: enough for a week of ticks and runs by hand
TOKEN_WARN_DAYS = 45
MISSED_LOOKBACK = 7  # days: an older gap is not announced


@dataclass
class Alerts:
    """Sends the alerts of one run. `tick_time` is the scheduled tick the run belongs to
    (`04:00`), None for a run by hand."""

    store: Store  # the data store: the record of each key is `alerts/<key>.json`
    router: Router
    log: JsonLog
    run_date: date
    run_id: str
    tick_time: str | None = None
    dry_run: bool = False

    @property
    def tick(self) -> str:
        """The scope of a failure: this tick, or this run when it was started by hand."""
        return f"{self.run_date} {self.tick_time}" if self.tick_time else f"run {self.run_id}"

    @property
    def day(self) -> str:
        return f"{self.run_date}"

    @property
    def week(self) -> str:
        year, week, _ = self.run_date.isocalendar()
        return f"{year}-W{week:02d}"

    def send(self, key: str, text: str, scope: str) -> bool:
        """Send `text` to the admin audience unless the key was sent in this scope. Never
        raises: an alert must not hide the real error. Returns whether it was sent."""
        if not KEY.match(key):
            raise ValueError(f"{key}: not an alert key")
        text = scrub(text)
        fields = {"step": "alert", "alert": key, "scope": scope}
        if self.dry_run:
            self.log.info(f"dry run: no alert {key}:\n{text}", **fields)
            return False
        sent = self._scopes(key)
        if scope in sent:
            self.log.info(f"alert {key} was already sent for {scope}", **fields, suppressed=True)
            return False
        try:
            delivered = self.router.notify("admin", text)
        except Exception as error:  # noqa: BLE001
            delivered = False
            self.log.warning(f"could not send the alert {key}: {scrub(str(error))}", **fields)
        if not delivered:
            self.log.warning(f"the alert {key} did not reach every admin chat", **fields)
            return False
        self.log.info(f"alert {key} sent", **fields)
        self._remember(key, scope, sent, text)
        return True

    def _scopes(self, key: str) -> list[str]:
        try:
            if not self.store.exists(_key(key)):
                return []
            return list(json.loads(self.store.read_text(_key(key))).get("scopes", []))
        except Exception as error:  # noqa: BLE001 - better twice than never
            self.log.warning(f"could not read {_key(key)}: {scrub(str(error))}", step="alert")
            return []

    def _remember(self, key: str, scope: str, sent: list[str], text: str) -> None:
        record = {
            "key": key,
            "scopes": [*sent, scope][-KEEP_SCOPES:],
            "sent_at": project().now().isoformat(timespec="seconds"),
            "run_id": self.run_id,
            "text": text,
        }
        try:
            self.store.write_text(_key(key), json.dumps(record, indent=2) + "\n")
        except Exception as error:  # noqa: BLE001
            self.log.warning(f"could not record the alert {key}: {scrub(str(error))}", step="alert")


def _key(key: str) -> str:
    return f"{ALERTS}/{key}.json"


# --- the token reminder ---------------------------------------------------------------------------


def token_days_left(manifest: dict, now: datetime) -> float | None:
    """The days until the source's token expires (negative when it has), None when unknown."""
    raw = manifest.get("source_info", {}).get("token_expires_at") or manifest.get(
        "token_expires_at"
    )  # the second: a manifest written before the landing zone (t12)
    if not raw:
        return None
    expires = datetime.fromisoformat(raw)
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=project().tz)
    return (expires - now).total_seconds() / 86400


def token_expiry_notice(manifest: dict, now: datetime, warn_days: int = TOKEN_WARN_DAYS):
    """A reminder text when the Moka token expires within `warn_days`, else None (5.6)."""
    days = token_days_left(manifest, now)
    if days is None or days >= warn_days:
        return None
    raw = manifest.get("source_info", {}).get("token_expires_at") or manifest["token_expires_at"]
    expires = datetime.fromisoformat(raw)
    when = f"{expires:%-d %b %Y}"
    if days < 0:
        return f"🔑 The Moka API token expired on {when}. Re-authorise it now (docs/runbook.md)."
    return (
        f"🔑 The Moka API token expires on {when} ({int(days)} days left). "
        "Re-authorise it before then (docs/runbook.md, “Re-authorising the Moka token”)."
    )


def token_scope(alerts: Alerts, days_left: float) -> str:
    """Once a week, and every day in the token's last week."""
    return alerts.week if days_left > 7 else alerts.day


# --- a stale source -------------------------------------------------------------------------------


def newest_record(store: Store, source: str, on_or_before: date) -> tuple[date, datetime] | None:
    """The newest landing run of a source (at most `on_or_before`) and its newest record: the
    latest `latest_at` of its events tables, or the end of the run when it has none."""
    landing = store.child(LANDING)
    dates = [d for d in landed_dates(landing, source) if d <= on_or_before]
    if not dates:
        return None
    manifest = read_manifest(landing, source, dates[-1])
    found = [datetime.fromisoformat(t.latest_at) for t in manifest.tables.values() if t.latest_at]
    newest = max(found) if found else manifest.finished_at
    return dates[-1], newest.replace(tzinfo=None)


def stale_notice(source: str, landed: date, newest: datetime, run_date: date) -> str | None:
    """The alert text when the newest record is more than `alerts.stale_after_days` days before
    the run date, else None."""
    days = (run_date - newest.date()).days
    if days <= project().alerts.stale_after_days:
        return None
    return (
        f"⏳ Hari Lari: {source} has no record newer than {newest:%a %-d %b %Y %H:%M} "
        f"({days} days before {run_date:%a %-d %b}); its newest landing is of "
        f"{landed:%a %-d %b}. The reports show what is there. If the café was not closed, "
        "check the source (docs/runbook.md, “What the admin chat tells you”)."
    )


# --- a missed tick --------------------------------------------------------------------------------


def missed_days(store: Store, sources: list[str], run_date: date) -> list[date]:
    """The days before the run date on which nothing ran (no ledger record and no landing run),
    since the last day on which something did; at most the week before the run date. Without
    any earlier day (a new data root) nothing is missed."""
    ran = run_dates(store)
    landing = store.child(LANDING)
    for source in sources:
        ran |= set(landed_dates(landing, source))
    before = [d for d in ran if d < run_date]
    if not before:
        return []
    first = max(max(before) + timedelta(days=1), run_date - timedelta(days=MISSED_LOOKBACK))
    return [first + timedelta(days=n) for n in range((run_date - first).days)]


def missed_notice(days: list[date], unsent: list[tuple[str, date, date]]) -> str:
    """The alert text of missed days; `unsent` lists the reports due on them and not sent, as
    (report, due date, anchor)."""
    when = ", ".join(f"{d:%a %-d %b}" for d in days)
    lines = [
        f"⚠️ Hari Lari: no tick ran on {when} (no ledger record, no landing). Check the "
        "scheduler job hari-lari-tick and the job's executions in Cloud Run.",
    ]
    if unsent:
        lines += ["", "Due on those days and not sent; send each with:"]
        lines += [
            f"{report} for {anchor}: hari-lari-pipeline tick --date {due} --only {report}"
            for report, due, anchor in unsent
        ]
    return "\n".join(lines)
