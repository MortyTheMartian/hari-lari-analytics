"""The project settings of `project.yml`: currency and number format, time zone, first day of
the week, the default sample-size rule, the anchor rule and the reference date of the loader.

The file is read once per process (`project()`): the one named by `$PROJECT_FILE` or, without
it, the packaged `project.yml`. It is validated strictly, so a typo or a missing key fails with
the file name and the key. Tests that need other settings use `use_project`.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
from importlib import resources
from pathlib import Path
from typing import Literal, get_args
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pandas as pd
import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

ENV_VAR = "PROJECT_FILE"
Weekday = Literal["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
WEEKDAYS: tuple[Weekday, ...] = get_args(Weekday)
DASH = "–"  # shown for a missing value


class ProjectError(ValueError):
    """`project.yml` is invalid; the message names the file and the key."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)


class Currency(_Strict):
    code: str = Field(pattern=r"^[A-Z]{3}$")
    decimals: int = Field(default=0, ge=0, le=4)


class CompactTier(_Strict):
    """A short form of large numbers: from `from_` on, value / `unit` with the suffix."""

    from_: float = Field(alias="from", gt=0)
    unit: float = Field(gt=0)
    suffix: str
    decimals: int = Field(default=0, ge=0, le=4)


class NumberFormat(_Strict):
    """How numbers are written. Every method returns `–` for a missing value."""

    thousands_separator: str = Field(default=",", max_length=1)
    decimal_separator: str = Field(default=".", pattern=r"^[.,]$")
    compact: list[CompactTier] = []

    @field_validator("compact")
    @classmethod
    def _largest_first(cls, tiers: list[CompactTier]) -> list[CompactTier]:
        if any(a.from_ <= b.from_ for a, b in zip(tiers, tiers[1:], strict=False)):
            raise ValueError("list the tiers largest first: `from` must fall from one to the next")
        return tiers

    @model_validator(mode="after")
    def _distinct(self) -> NumberFormat:
        if self.thousands_separator == self.decimal_separator:
            raise ValueError("the thousands and the decimal separator must differ")
        return self

    def localize(self, text: str) -> str:
        """Swap the separators of a number written with `,` for thousands and `.` for decimals."""
        if (self.thousands_separator, self.decimal_separator) == (",", "."):
            return text
        return text.translate(
            {ord(","): self.thousands_separator, ord("."): self.decimal_separator}
        )

    def number(self, value: float, decimals: int = 0) -> str:
        return DASH if pd.isna(value) else self.localize(f"{value:,.{decimals}f}")

    def percent(self, value: float, decimals: int = 1, *, signed: bool = False) -> str:
        if pd.isna(value):
            return DASH
        return self.localize(f"{value:+.{decimals}%}" if signed else f"{value:.{decimals}%}")

    def compact_number(self, value: float) -> str:
        """The shortest form: 2.50M, 85k, or the number in full below the smallest tier."""
        if pd.isna(value):
            return DASH
        for tier in self.compact:
            if abs(value) >= tier.from_:
                return self.localize(f"{value / tier.unit:.{tier.decimals}f}") + tier.suffix
        return self.number(value)

    def headline(self, value: float, decimals: int = 0, *, short: bool = False) -> str:
        """A big KPI number: with `short`, a value reaching the largest tier (2.50M) is
        shortened, everything else is written in full."""
        if pd.isna(value):
            return DASH
        if short and self.compact and value >= self.compact[0].from_:
            tier = self.compact[0]
            return self.localize(f"{value / tier.unit:.{tier.decimals}f}") + tier.suffix
        return self.number(value, decimals)


class Tick(_Strict):
    """The times of the daily tick: the first run and its retries (local clock time)."""

    times: list[str] = Field(min_length=1)

    @field_validator("times")
    @classmethod
    def _times(cls, times: list[str]) -> list[str]:
        bad = [t for t in times if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t)]
        if bad:
            raise ValueError(f"{', '.join(bad)}: a time is HH:MM, such as 04:00")
        if sorted(set(times)) != times:
            raise ValueError("list the times earliest first, each once")
        if len({t[3:] for t in times}) > 1:
            raise ValueError("the times must share their minute: one scheduler job runs them all")
        return times

    @property
    def cron(self) -> str:
        """The cron of the one scheduler job (`0 4,6 * * *`)."""
        hours = ",".join(str(int(t[:2])) for t in self.times)
        return f"{int(self.times[0][3:])} {hours} * * *"

    def is_last(self, now: datetime) -> bool:
        """Whether a tick that started at `now` (local) is the last of its day: it started less
        than 15 minutes before the last time, or after it."""
        last = time.fromisoformat(self.times[-1])
        start = datetime.combine(now.date(), last) - timedelta(minutes=15)
        return now.replace(tzinfo=None) >= start

    def slot(self, now: datetime) -> str:
        """The tick a run that started at `now` (local) belongs to: the latest time it started
        at most 15 minutes before (`04:00` for a start at 03:50 or 05:30), else the first."""
        local = now.replace(tzinfo=None)
        started = [
            t
            for t in self.times
            if local >= datetime.combine(now.date(), time.fromisoformat(t)) - timedelta(minutes=15)
        ]
        return started[-1] if started else self.times[0]


class AlertSettings(_Strict):
    """The thresholds of the ops alerts (orchestration/alerts.py)."""

    # a source whose newest record is more than this many days before the run date is stale
    stale_after_days: int = Field(default=2, ge=1)


# The kinds of endpoint (docs/architecture.md, "Delivery"): a channel receives messages, a sink
# receives files and returns a link. A new kind is a new module in `distribution` and a name here.
MESSAGE_KINDS = ("telegram", "email")
SINK_KINDS = ("drive",)
ENDPOINT_KINDS = (*MESSAGE_KINDS, *SINK_KINDS)
_NAME = r"[a-z][a-z0-9_]*"


class Endpoint(_Strict):
    """One named address of one kind: a Telegram chat, a Drive folder. `secret` names the
    place that holds the address (never the address: this file is public); `env` is the
    environment variable the job reads it from."""

    kind: str
    secret: str

    @model_validator(mode="before")
    @classmethod
    def _one_kind(cls, data: object) -> object:
        if isinstance(data, dict) and set(data) != {"kind", "secret"}:
            if len(data) != 1 or next(iter(data)) not in ENDPOINT_KINDS:
                raise ValueError(
                    f"an endpoint names exactly one kind ({', '.join(ENDPOINT_KINDS)}) and "
                    f"the secret that holds its address, such as {{ telegram: telegram-chat-id }}"
                )
            ((kind, secret),) = data.items()
            return {"kind": kind, "secret": secret}
        return data

    @field_validator("secret")
    @classmethod
    def _secret(cls, secret: str) -> str:
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", str(secret)):
            raise ValueError(f"{secret}: not a Secret Manager secret name")
        return secret

    @property
    def env(self) -> str:
        """The variable that holds the address in the job: the secret's name in upper case with
        `_` for `-` (`telegram-chat-id` is `TELEGRAM_CHAT_ID`)."""
        return self.secret.upper().replace("-", "_")

    @property
    def is_sink(self) -> bool:
        return self.kind in SINK_KINDS


class Project(_Strict):
    currency: Currency
    numbers: NumberFormat
    timezone: str
    first_weekday: Weekday
    min_n: int = Field(ge=1)
    anchor: Literal["yesterday", "today"]
    reference_date: date
    # where reports and alerts go: a name per chat or folder, and the secret that holds its
    # address. A report delivers to audiences (lists of endpoints), never to endpoints.
    # `admin` is required: failure alerts and notices go to that audience.
    endpoints: dict[str, Endpoint]
    audiences: dict[str, list[str]]
    tick: Tick
    alerts: AlertSettings = AlertSettings()

    @model_validator(mode="before")
    @classmethod
    def _old_targets(cls, data: object) -> object:
        if isinstance(data, dict) and "telegram_targets" in data:
            raise ValueError(
                "telegram_targets: replaced by `endpoints` (a name per chat or folder) and "
                "`audiences` (who reads, as lists of endpoints); see docs/architecture.md, "
                "'Delivery'"
            )
        return data

    @field_validator("endpoints")
    @classmethod
    def _endpoints(cls, endpoints: dict[str, Endpoint]) -> dict[str, Endpoint]:
        bad = [n for n in endpoints if not re.fullmatch(_NAME, n)]
        if bad:
            raise ValueError(f"{', '.join(bad)}: an endpoint name is snake_case")
        return endpoints

    @model_validator(mode="after")
    def _audiences(self) -> Project:
        bad = [n for n in self.audiences if not re.fullmatch(_NAME, n)]
        if bad:
            raise ValueError(f"audiences: {', '.join(bad)}: an audience name is snake_case")
        for name, members in self.audiences.items():
            where = f"audiences.{name}"
            if not members:
                raise ValueError(f"{where}: lists no endpoint")
            unknown = [m for m in members if m not in self.endpoints]
            if unknown:
                raise ValueError(
                    f"{where}: no endpoint {', '.join(unknown)} (endpoints: "
                    f"{', '.join(sorted(self.endpoints))})"
                )
            if len(set(members)) != len(members):
                raise ValueError(f"{where}: an endpoint is listed twice")
            sinks = [m for m in members if self.endpoints[m].is_sink]
            if len(sinks) > 1:
                raise ValueError(
                    f"{where}: at most one sink ({', '.join(sinks)}), so a link in a text has "
                    "one meaning"
                )
        admin = self.audiences.get("admin")
        if admin is None:
            raise ValueError("audiences: admin is required: failure alerts and notices go there")
        if not any(not self.endpoints[m].is_sink for m in admin):
            raise ValueError("audiences.admin: needs a message endpoint (a Telegram chat)")
        return self

    @field_validator("timezone")
    @classmethod
    def _known_zone(cls, name: str) -> str:
        try:
            ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(
                f"{name!r} is not a time zone (use a name such as Asia/Makassar)"
            ) from None
        return name

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @property
    def first_isoweekday(self) -> int:
        """1 for monday ... 7 for sunday, as DuckDB's `isodow`."""
        return WEEKDAYS.index(self.first_weekday) + 1

    def now(self) -> datetime:
        return datetime.now(self.tz)

    def today(self, now: datetime | None = None) -> date:
        """The local date; `now` (default: the current time) without a time zone is local."""
        now = now or self.now()
        local = now.astimezone(self.tz) if now.tzinfo else now.replace(tzinfo=self.tz)
        return local.date()

    def default_anchor(self, now: datetime | None = None) -> date:
        """The last day of a report when none is given (`anchor` in project.yml)."""
        return self.anchor_for(self.today(now))

    def anchor_for(self, day: date) -> date:
        """The default anchor of a run on `day`: the day before it with `yesterday`."""
        return day - timedelta(days=1 if self.anchor == "yesterday" else 0)

    def message_endpoints(self, audiences: Iterable[str]) -> list[str]:
        """The endpoints that receive messages in these audiences, each once, in order."""
        found = [e for a in audiences for e in self.audiences[a] if not self.endpoints[e].is_sink]
        return list(dict.fromkeys(found))

    def sink_endpoints(self, audiences: Iterable[str]) -> list[str]:
        """The sinks (Drive) of these audiences, each once, in order."""
        found = [e for a in audiences for e in self.audiences[a] if self.endpoints[e].is_sink]
        return list(dict.fromkeys(found))

    def audience_of(self, endpoint: str, audiences: Iterable[str]) -> str | None:
        """The first of these audiences that lists the endpoint."""
        return next((a for a in audiences if endpoint in self.audiences[a]), None)

    def week_start(self, day: date) -> date:
        """The first day of the week that holds `day`."""
        return day - timedelta(days=(day.isoweekday() - self.first_isoweekday) % 7)

    def week_end(self, day: date) -> date:
        return self.week_start(day) + timedelta(days=6)


def parse_project(text: str, source: str = "project.yml") -> Project:
    """Validate the text of a project file; `source` names it in the error."""
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise ProjectError(f"{source}: not valid YAML: {error}") from None
    if not isinstance(raw, dict):
        raise ProjectError(f"{source}: expected a mapping of settings")
    try:
        return Project.model_validate(raw)
    except ValidationError as error:
        details = "; ".join(
            f"{'.'.join(str(p) for p in e['loc']) or 'value'}: {e['msg']}" for e in error.errors()
        )
        raise ProjectError(f"{source}: {details}") from None


def load_project(path: str | Path | None = None) -> Project:
    """Load the project file: `path`, else `$PROJECT_FILE`, else the packaged `project.yml`."""
    path = path or os.environ.get(ENV_VAR)
    if path:
        file = Path(path)
        try:
            return parse_project(file.read_text(), str(file))
        except OSError as error:
            raise ProjectError(f"{file}: cannot be read ({error.strerror})") from None
    text = (resources.files("hari_lari_analytics.core") / "project.yml").read_text()
    return parse_project(text)


_current: Project | None = None


def project() -> Project:
    """The settings of this process, loaded on first use."""
    global _current
    if _current is None:
        _current = load_project()
    return _current


@contextmanager
def use_project(settings: Project | None) -> Iterator[Project]:
    """Use other settings inside the block (for tests); `None` reloads the file on first use."""
    global _current
    previous, _current = _current, settings
    try:
        yield project()
    finally:
        _current = previous
