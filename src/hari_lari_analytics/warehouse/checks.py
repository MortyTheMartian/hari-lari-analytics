"""The results of the data checks: the dbt tests of `dbt/models/models.yml` and `dbt/tests/`.

They run on every build of the models. A check is an error unless its test says `severity:
warn`. Errors stop the build with `DataCheckError`; warnings are returned, for the data notes of
a report.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

import duckdb

from hari_lari_analytics.warehouse.inputs import InputError

Severity = Literal["error", "warn"]
SAMPLE = 5


@dataclass(frozen=True)
class Check:
    """One dbt test: `sql` returns the failing rows (for equal totals: one row if it fails)."""

    name: str
    severity: Severity
    sql: str
    message: str | None = None


@dataclass(frozen=True)
class CheckResult:
    check: Check
    failures: int
    sample: list[tuple]

    @property
    def passed(self) -> bool:
        return self.failures == 0

    def describe(self) -> str:
        what = self.check.message or self.check.name
        text = f"{what}: {self.failures} failing row(s)"
        if self.sample:
            text += f", e.g. {', '.join(_short(row) for row in self.sample)}"
        return text


@dataclass(frozen=True)
class CheckReport:
    results: list[CheckResult]

    @property
    def errors(self) -> list[CheckResult]:
        return [r for r in self.results if not r.passed and r.check.severity == "error"]

    @property
    def warnings(self) -> list[CheckResult]:
        return [r for r in self.results if not r.passed and r.check.severity == "warn"]


class DataCheckError(InputError):
    """At least one data check with severity error failed."""

    def __init__(self, report: CheckReport) -> None:
        self.report = report
        lines = "\n".join(f"- {r.describe()}" for r in report.errors)
        super().__init__(f"{len(report.errors)} data check(s) failed:\n{lines}")


def _short(row: tuple) -> str:
    values = [str(v) for v in row]
    return values[0] if len(values) == 1 else "(" + ", ".join(values) + ")"


def result_of(con: duckdb.DuckDBPyConnection, check: Check) -> CheckResult:
    try:
        failures = con.execute(f"select count(*) from ({check.sql})").fetchone()[0]
        sample = con.execute(f"{check.sql} limit {SAMPLE}").fetchall() if failures else []
    except duckdb.Error as error:
        raise ValueError(f"check '{check.name}' is not valid SQL: {error}") from error
    return CheckResult(check, failures, sample)


def run_checks(
    con: duckdb.DuckDBPyConnection, checks: Iterable[Check] | None = None
) -> CheckReport:
    """Run `checks` (default: every test of the dbt project) on the models in `con`."""
    if checks is None:
        from hari_lari_analytics.warehouse.dbt_engine import compiled

        checks = compiled().checks.values()
    return CheckReport([result_of(con, check) for check in checks])


def check(con: duckdb.DuckDBPyConnection, checks: Iterable[Check] | None = None) -> CheckReport:
    """Run the checks; raise `DataCheckError` if an error-level check fails."""
    report = run_checks(con, checks)
    if report.errors:
        raise DataCheckError(report)
    return report
