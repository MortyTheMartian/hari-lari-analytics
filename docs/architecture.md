# Architecture

Status: the modules below are the code, as of phase A (platform plan, task t7, 27 Nov 2026).
Phases B to G still build the stored warehouse, the daily tick, audiences and the rest; the
design of phase B (storage, manifest, tick, due rule, failure policy, ledger) was agreed on
27 Nov 2026 (t10, D26 to D31), the design of phase C (audiences, channels, sinks) on
30 Nov 2026 (t20, D32 to D34). The
reporting framework (models, semantic layer, compiler, transforms, components, visuals, reports)
is designed in [components.md](components.md); the decisions are in [decisions.md](decisions.md).

Hari Lari analytics is a small BI platform for one café: sources are extracted once a day into a
landing zone, a warehouse is built from landing and config, and reports run on the warehouse and
go to the people who read them. It has to cost under 10 EUR a month; the expected cost is under
1 EUR (see [Cost budget](#cost-budget)).

## Principles

- **The warehouse holds nothing that cannot be rebuilt from landing and config.** Landing is the
  only record of what a source said; any warehouse can be deleted and built again.
- **`sources` and `distribution` import only `core`.** A new source or a new channel is a module
  of its own and never touches the report engine.
- **Reports name audiences, never channels** (from phase C). Who reads a report is config; how it
  reaches them is `distribution`.
- **A frontend renders bundles and never computes a metric.** Every number and display string is
  made once, in Python (D16).
- **One daily tick** (D22). One scheduler job, one run a day; a report's `schedule` says on which
  days it is due.
- **Engine and content are separate.** The usual work (a metric, a model, a component, a report,
  a seed) is content and needs no Python.

## Modules

Each module may import only the modules above it in this list. `sources` and `distribution` are
the exceptions: they import only `core`, and no source imports another. `orchestration` is the
one module that wires everything, `distribution` included. The packages live under
`src/hari_lari_analytics/` (`core/`, `sources/moka/`, `warehouse/`, ...); `frontend/` is a
separate app at the top of the repository.

| Module | Responsibility | May import |
| --- | --- | --- |
| `core` | settings (`project.yml`), secrets, storage (local or `gs://`), logging, clock, the landing manifest contract | nothing in the package |
| `sources/<name>` | one extractor per source system; writes `landing/<source>/<date>/` and nothing else | `core` |
| `warehouse` | staging per source, history models, marts, seeds, data tests; dbt-duckdb from t27 (D21) | `core` |
| `semantic` | metrics, dimensions, KPI tree, model metadata | `core`, `warehouse` |
| `analysis` | the numbers: query compiler, windows, results, transforms with `decompose`, `@query` sources | `core`, `warehouse`, `semantic` |
| `presentation` | components, facets, insight rules (D25), formats and display cells, visuals, layouts, the report engine, the renderers (PDF, PNG, XLSX, text, bundle), the semantic manifest | `core`, `warehouse`, `semantic`, `analysis` |
| `orchestration` | the daily tick, due rules, the run ledger, idempotency, ops alerts, the CLIs that run things | everything |
| `distribution` | channels (Telegram, email) and publishing sinks (Drive) behind one message type | `core` |
| `frontend/` | static app over `bundle.json` and `reports/index.json` | reads files only |

The warehouse does not import `sources`: it reads landing through the manifest each source
writes, whose contract is in `core`. Phase A checks these rules in CI with an import-linter
layers contract and an independence contract (t8).

```mermaid
flowchart TB
  core
  sources["sources/moka, sources/jibble, ..."] --> core
  distribution --> core
  warehouse --> core
  semantic --> warehouse
  analysis --> semantic
  presentation --> analysis
  orchestration --> presentation
  orchestration --> sources
  orchestration --> distribution
```

Each arrow means "may import"; a module may also import everything its targets may import, so
`presentation` may import `semantic`, `warehouse` and `core` too.

### Engine and content

The engine is Python and changes rarely. The content is SQL, YAML and CSV, changes weekly, and
lives next to the engine that reads it.

| Module | Engine | Content |
| --- | --- | --- |
| `core` | settings, storage, secrets, logging | `project.yml` |
| `sources/moka` | API client, tokens, fetch, table writer, checks | none (the warehouse's `sources.yml` says which landed columns it reads) |
| `warehouse` | model build, seed loaders, data-test runner | `models/*.sql`, `sources.yml`, `models.yml`, `checks.yml`; the config CSVs (private from t11) |
| `semantic` | registry | `metrics.yml`, `dimensions.yml`, `kpi_tree.yml` |
| `analysis` | compiler, windows, transforms, `@query` sources | none |
| `presentation` | component loader, facets, insight rule types, formats, visuals, layouts, report engine, renderers | `components/*.yml`, `reports/*.yml`, `insights.yml`, the generated `schema/*.json` and `semantic_manifest.json` |
| `orchestration` | tick, due rules, ledger, alerts, CLIs | none (schedules are in the report YAML) |
| `distribution` | message, channels, sinks | audiences in `project.yml` (phase C) |

### Where the code came from

Phase A (t7) moved the code without changing any output.

| Today | Module |
| --- | --- |
| `project.py`, `reporting/store.py`, `reporting/log.py` | `core` |
| `extract/` | `sources/moka` |
| `reporting/db.py`, `inputs.py` (the run reader and the seed loaders), `model_specs.py`, `checks.py`, `models/`, `sources.yml`, `models.yml`, `checks.yml` | `warehouse` |
| `reporting/registry.py`, `metrics.yml`, `dimensions.yml`, `kpi_tree.yml` | `semantic` |
| `reporting/compiler.py`, `result.py`, `windows.py`, `transforms/`, `queries/` | `analysis` |
| `reporting/components.py`, `facets.py`, `insights.py`, `insights.yml`, `formats.py`, `present.py`, `visuals/`, `layouts.py`, `reports.py`, `builder.py`, `outputs/`, `manifest.py`, `snapshots.py`, `gallery.py`, `preview.py`, `components/`, `reports/`, `schema/`, `semantic_manifest.json` | `presentation` |
| `reporting/report_cli.py`, `reporting/cli.py`, `reporting/delivery.py` (as it is; split in phase C) | `orchestration` |
| `deliver/` | `distribution` |

The console scripts keep their names. `extraction/moka/probe_schema.py` stays a script outside the
package.

## Storage layout

One bucket, `gs://hari-lari-data`, in `asia-southeast2`; locally the same layout under `data/`.
A dry run writes the same layout under a `dry-run/` prefix.

```text
landing/<source>/<date>/           one source run: tables/<table>.parquet, manifest.json,
                                   raw/*.json.gz and request_log.csv
warehouse/<date>/                  warehouse.duckdb (every model), marts/<model>.parquet (exposed models)
warehouse/latest.json              the newest good build
reports/<report>/<anchor>/         PDF, PNG, XLSX, text, bundle.json
reports/index.json                 every report and anchor, for the frontend
runs/<date>/<run id>-<step>.json   the run ledger
alerts/<key>.json                  when each admin alert was last sent (its de-duplication, t22)
config/                            private business config (aliases, groups, margins, targets, staff costs)
```

- **The date is the run date:** the local date (project time zone) on which the step ran, never
  the last day of the data. The tick of Monday 30 Nov 2026 at 04:00 writes
  `landing/moka/2026-11-30/` with the sales up to that minute, and the weekly report built on it
  has the anchor Sunday 29 Nov. `--date` on the tick changes which reports are due and their
  anchors, never a folder name, so a report sent by hand for an earlier day or a test cannot
  overwrite a day's snapshot with later data.
- **One run per source and date.** A second run on the same date replaces the first. The
  manifest is written last and is the commit: a folder without `manifest.json` is incomplete and
  nothing reads it, and a re-run deletes the old manifest before it writes its tables. Cloud
  Storage has no atomic rename; this rule makes a half-written run harmless.
- **The warehouse of a date** is replaced the same way; `latest.json` is written only after the
  data tests pass, so it always names a good build.
- **Retention** (D26): landing tables and manifests, reports and the ledger are kept; the
  bucket's lifecycle rules (`deploy/setup.sh bucket`) delete raw JSON after 90 days (it is
  gzipped, `*.json.gz`, which is what the rule matches, so a manifest is never deleted),
  `warehouse/<date>/` after 30 days (it is rebuildable; the rule's prefix `warehouse/2` spares
  `latest.json`), everything under `dry-run/` after 14 days. Measured on the run of 25 Nov 2026:
  6.4 MB of raw JSON, 0.9 MB of Parquet, 8.9 MB for the warehouse file. The Moka pull is the
  full history since 1 Jan 2026 every day, so a run grows with the history.

The bucket also holds `raw/<date>/`, the Moka extraction before the landing zone; t12 copied
those runs into `landing/moka/` with `scripts/copy_raw_to_landing.py`, which converts their
manifests, so the history of the catalogue and stock snapshots is kept. The sent-markers
`sent/<report>/<anchor>.json` are replaced by the ledger, which keeps honouring them (t15).
Since t11 the config is not in git or the image: the jobs read `gs://hari-lari-data/config/`
(`CONFIG_DIR`), and `config/examples/` in git keeps the columns with demo values.

### The landing manifest

`landing/<source>/<date>/manifest.json` is the contract between a source and the warehouse
(D26). Its model lives in `core/landing.py`, so the warehouse never imports a source, and its
JSON schema is generated into git like the report schemas
(`core/schema/landing_manifest.schema.json`, `hari-lari-report schema`). `image` is the tag
`deploy/release.sh` bakes into the image (`RELEASE`), null outside one. Every source writes the same
fields; what only one source knows goes under `source_info`.

```json
{
  "manifest_version": 1,
  "source": "moka",
  "run_date": "2026-11-30",
  "run_id": "040012-a3f9",
  "started_at": "2026-11-30T04:00:12+08:00",
  "finished_at": "2026-11-30T04:02:14+08:00",
  "image": "bd35ece9d9f7",
  "window": { "since": "2026-01-01T00:00:00+08:00", "until": "2026-11-30T04:00:12+08:00" },
  "tables": {
    "transactions": {
      "kind": "events",
      "file": "tables/transactions.parquet",
      "rows": 1558,
      "columns": { "id": "string", "created_at": "timestamp[us]", "refund_amount": "double" },
      "latest_at": "2026-11-29T21:47:03"
    },
    "item_variants": {
      "kind": "snapshot",
      "file": "tables/item_variants.parquet",
      "rows": 154,
      "columns": { "id": "int64", "in_stock": "int64" }
    }
  },
  "checks": { "errors": [], "warnings": [] },
  "source_info": {
    "http_calls": 23,
    "token_expires_at": "2027-05-21T14:55:51+08:00",
    "token_refreshed": false
  }
}
```

- **`kind`** says how the warehouse may use a table. `events` are the records of the window
  (`since` to `until`); Moka's window is the whole history, so the newest run holds every sale,
  with the edits and late refunds of earlier days. `snapshot` is the state at `finished_at` (the
  catalogue, the stock levels); the history models read the snapshots of every dated run.
- **`columns`** is the Arrow type of each column as written. The warehouse's `sources.yml` says
  which of them it reads and casts, with one level per source (`moka:`, later `jibble:`); the
  same table name in two sources is refused, so the `raw_<table>` names stay.
- **`latest_at`**, the newest record of an `events` table, is the freshness the warehouse and
  the alerts read. Today's `first_sale` and `last_sale` become `latest_at` and a model.
- **A run whose checks fail writes no manifest**, so it never lands; the ledger records the
  failure. `checks.warnings` land with the run and reach the data notes as today.
- **`source_info`** holds what one source alone knows. The Moka token's expiry stays there; the
  extract step reads it for the token reminder of the alerts (t22).

The manifest of 25 Nov 2026 has `run_at`, `since`, `until`, `row_counts`, `first_sale`,
`last_sale`, `http_calls`, `duration_seconds`, the token fields, `errors` and `warnings`; t12
writes the new shape, and the copy of the old `raw/` runs converts their manifests.

## The warehouse

The warehouse is built once a day from the latest landing run of each source and the config, and
stored; reports open it read-only instead of extracting and rebuilding (t13, t14).

- **Rebuildable.** It holds nothing that cannot be rebuilt from landing and config. History
  models (the catalogue and the stock over time) are built from the dated landing runs, not from
  state kept in the warehouse, so this stays true with dbt (t27).
- **Layers.** `seed_`, `stg_` (one set per source), `int_`, `dim_`, `fct_`, then the cross-source
  marts. Data tests run on every build and a failed test fails the build.
- **Outputs.** `warehouse/<date>/warehouse.duckdb` holds every model;
  `warehouse/<date>/marts/<model>.parquet` holds the exposed models only, never line notes or
  personal data; `warehouse/latest.json` names the newest good build.
- **Built by** `hari-lari-warehouse build [--date] [--dry-run]` (`warehouse/build.py`). The
  file also holds the `raw_` and `seed_` tables, `run_context`, the data-check results
  (`warehouse_checks`) and the landing run of each source with its manifest
  (`warehouse_landing`), so a report reads its notes and its extraction time from the
  warehouse. `build.json` beside it (and `latest.json`, a copy of the newest) records the run
  date, the anchor, the landing runs, the config hashes, the check warnings and the mart row
  counts. A model leaves a column out of its mart with `private` in `models.yml`
  (`fct_sales_lines` keeps `note` in the file only). `latest.json` never moves back to an
  older date.
- **The anchor.** The models are cut at the default anchor of the run date (project.yml: the
  day before), the anchor of every scheduled report today. A report with another anchor
  rebuilds the models in memory from the stored `raw_` and `seed_` tables (under a second for
  the history since January), so one file serves every anchor.
- **Measured** on the landing run of 27 Nov 2026: the build takes about 2 s, the file is
  9.4 MB, and its models and marts give the same row counts and net sales as the in-memory
  build of the same run. The weekly report built on it (t14) has the same `bundle.json` as
  the one built from the landing run (only the build time in the footer differs); its model
  step takes 0.05 s instead of 0.65 s, and the report's 25 to 30 s are the rendering.
- **Personal data.** Employees get a pseudonymous key; no employee name reaches a bundle, an
  Excel file or a mart unless the owner decides otherwise; staff costs live in private config
  only (t29).

### End-state model

- **Dimensions:** `dim_date` (trading days, holidays, closures), `dim_item` with its history from
  the daily catalogue snapshots (renames and Moka's reuse of category ids handled properly),
  `dim_category` and groups, `dim_employee` (pseudonymous), `dim_supplier`,
  `dim_expense_category`.
- **Facts:** `fct_sales_lines`, `fct_orders`, `fct_stock_daily`, `fct_shifts`,
  `fct_labour_hourly`, `fct_expenses`, item costs as of each sale.
- **Cross-source marts:** `fct_daily_ops`, `fct_hourly_ops`, `fct_daily_pnl`. Here the café's key
  numbers appear: labour cost % of sales, sales per labour hour, staffing against demand by hour,
  prime cost % of sales, and a monthly profit estimate.

The semantic layer, the KPI tree and the compiler stay one model per query; a metric that needs
two sources reads a cross-source mart.

## A day

From 04:00 WITA (D27), Cloud Scheduler starts the job `hari-lari-pipeline tick` (D22), so the
weekly report keeps its hour. The tick's run date is the local date it started on. It:

1. extracts each source that has no landing run for the run date yet, one after the other;
2. builds the warehouse from the newest landing run of each source and the config, runs the
   data tests, writes the marts and `latest.json`;
3. runs every report that is due (below) and whose sources landed, each on its own: one failing
   report does not stop the others;
4. publishes through the audiences: publishing sinks (Drive) first, then the messages, whose
   links the sinks fill in;
5. writes a ledger record per step, regenerates `reports/index.json`, and sends ops alerts.

**Every step is idempotent on the ledger.** A second tick on the same date extracts no source
that already landed, rebuilds the warehouse only when a landing run changed, and sends no report
that was already sent. Re-running a day is therefore safe: run the tick again, without
`--force`.

**The retry ticks** (D27, D35): the same scheduler job fires at 04:00, 05:00 and 06:00
(`0 4,5,6 * * *`; D27 had 04:00 and 06:00, the 05:00 tick came with the daily report). A later
tick does only what the earlier ones left undone, which on a good day is nothing (one ledger
read, well under a minute of Cloud Run). It is still one scheduler job, so no free job is used
up: the daily report did not need a job of its own. The tick times are listed once, in
`project.yml` (`tick: { times: ["04:00", "05:00", "06:00"] }`): `deploy/` builds the scheduler's
cron from them, and a tick knows from them whether it is the last of the day.

- **Built in t16** (`orchestration/tick.py`, `hari-lari-pipeline tick`): as above. The tick
  rebuilds the warehouse when a landing run, a config file or the image changed. Cloud Run
  retries a failed task once, so a report's chats are told it is late only once per anchor.
  `hari-lari-pipeline` is the image's entrypoint and hands every other command to
  `hari-lari-report`, because a Cloud Run job overrides only the arguments. Measured on 27 Nov
  2026, locally: a dry tick due on Monday 30 Nov took 2 min 23 s (extraction 118 s, warehouse
  2 s, weekly 21 s); the same tick due on Tuesday 1 Dec, after it, 3 s (nothing to do).

### When a report is due

A report with a `schedule` is due on a date when the day-of-month, month and day-of-week fields
of its cron match that date in the project time zone (standard cron: when both day fields are
restricted, either may match). The anchor is computed from the due date as today
(`anchor: yesterday` is the day before the due date). `enabled: false` keeps a report off the
tick (D28).

- **Hour and minute** must each be a single number, or the loader refuses the report:
  `0 */6 * * *` would promise times that never happen. They say when on a due day (D35): the
  report runs on the first tick at or after that time, and on the later ticks as its retries.
  The weekly report (`0 4 * * 1`) is attempted at 04:00, 05:00 and 06:00; the daily report
  (`0 5 * * *`) at 05:00 and 06:00. A time before the first tick means the first tick; a time
  after the last tick is refused, since that report would never run. A run by hand
  (`--date`, `--only`, no `--scheduler`) does not read the time.
- **The per-report `timezone` key goes**, refused with a hint, because the one tick runs in the
  project time zone.
- **No catch-up.** A report is sent only by the ticks of its due date. One that did not go out
  by the last tick of that day is sent by hand, with the anchor of its due date:
  `hari-lari-pipeline tick --date <due date> --only <report>`. Its chats are told that it is
  late (see "Failure policy").

### Which sources a report needs

Derived, not declared (D29). The components of a report's pages, text blocks and sheets name
their models; the warehouse already parses each model's SQL for the names it reads
(`build_order`); following them down to the `raw_` tables, and `sources.yml` to their source,
gives the report's sources. An `@query` source names the models it reads (`lines_export` reads
`fct_sales_lines`; `notes` reads the data checks, no model). `hari-lari-report list` and the
semantic manifest show each report's sources, and a test pins them: weekly and stock_alert need
`moka`.

Not built yet: while `moka` is the only source, the tick treats every report as needing every
source (`report_sources` in `orchestration/tick.py`). The derivation, its listing and its test
come with the second source.

### Failure policy

D30:

- **A source that fails** (an HTTP error after the client's retries, a timeout, a failed check)
  does not land; the other sources still land. The admin gets one alert per failure and tick:
  at 04:00 it says that the 05:00 tick retries, at 05:00 that the 06:00 tick does, at 06:00 that
  this was the last try.
- **The warehouse is built anyway**, from the newest good landing run of each source; its run
  context records the landing date of each source.
- **A due report runs only when every source it needs landed on the run date.** Otherwise it is
  `skipped` with the reason, and the next tick tries again. Reports that do not need the failed
  source run as usual. There is no fallback to an older landing run: the weekly report on
  Sunday's run would miss Sunday.
- **A data test of severity error fails the warehouse build:** no report runs, the admin gets
  the alert, and `latest.json` keeps naming the previous build.
- **A failed report or delivery** alerts the admin once and does not stop the next report.
- **A report that is still not sent after the last tick of its due date** is announced to the
  chats it would have gone to (the group, for the weekly report), as a short plain message
  without the error: which report and period, that it could not be sent this morning, and that
  it follows by hand. The admin's alert has the error and the command that sends it. Only the
  scheduled tick sends this notice: a run by hand, a dry run and a run with `--to` do not; a report whose `deliver.when` held no condition
  (`quiet`) is not missing.
- **A good day sends no message**; the ledger shows it (`hari-lari-runs list`). A tick that never
  starts cannot alert about itself; the next tick that runs announces the days without a ledger
  record or a landing, with the reports due then and not sent (t22, "Alerts and notices").

## The run ledger

The ledger replaces what is scattered today over sent-markers, output folders, JSON logs and
Cloud Run executions. Every step writes one record, `runs/<run date>/<run id>-<step>.json`, when
it ends; a step that crashes the job leaves no record, and the next tick redoes it. The run id
is the local start time and four random hex digits (`040012-a3f9`). The steps are
`extract-<source>`, `warehouse` and `report-<report id>`.

A report and its deliveries are one record (D31): a delivery means nothing without its build,
and a build takes seconds. Each delivery has its own status, so a re-run
sends only to the targets that did not get the report.

```json
{
  "ledger_version": 1,
  "run_id": "040012-a3f9",
  "run_date": "2026-11-30",
  "step": "report-weekly",
  "trigger": "scheduler",
  "image": "bd35ece9d9f7",
  "dry_run": false,
  "force": false,
  "to": null,
  "status": "sent",
  "reason": null,
  "started_at": "2026-11-30T04:02:31+08:00",
  "finished_at": "2026-11-30T04:03:12+08:00",
  "seconds": 41.3,
  "seconds_by_phase": { "build": 30.2, "upload": 2.1, "publish": 4.0, "deliver": 5.0 },
  "inputs": {
    "landing": { "moka": "2026-11-30" },
    "warehouse": "2026-11-30",
    "report": "weekly",
    "due": "2026-11-30",
    "anchor": "2026-11-29"
  },
  "outputs": ["reports/weekly/2026-11-29/weekly.pdf", "reports/weekly/2026-11-29/bundle.json"],
  "deliveries": [
    { "channel": "drive", "target": "drive", "audience": "owners", "status": "ok", "folder": "2026-11-29 (week 48)", "url": "https://drive.google.com/..." },
    { "channel": "telegram", "target": "group", "audience": "owners", "status": "ok", "message_ids": ["812", "813"] }
  ],
  "warnings": ["data check: ..."],
  "error": null
}
```

- **Statuses:** `ok` or `failed` for an extract and the warehouse; for a report `sent`, `quiet`
  (no condition of `deliver.when` held), `skipped` (a needed source did not land, or the
  warehouse failed) or `failed`. A report that is not due or already sent writes no record (the
  log says so), so a retry tick on a good day writes nothing. The notice that a report is late
  is a delivery of the last `skipped` or `failed` record of its due date.
- **Inputs** of an extract are its window; of the warehouse, the landing date per source and
  the config files with their hashes; of a report, as above.
- **No secrets:** targets are recorded by name, never by chat id; `error` holds the error type
  and the scrubbed message, as the alerts do.
- **"Already sent"** for a report and anchor is the newest record with status `sent`, not a dry
  run and without `--to`, or one of the old sent-markers. A dry run writes its ledger under
  `dry-run/runs/`; a run with `--to` is recorded with `to` set and never counts as sent.
- `hari-lari-runs list [--report] [--since] [--dry-run]` prints the history (t15).
- **Built in t15** (`orchestration/ledger.py`): `hari-lari-report run` writes the records of
  its extraction, warehouse and report, sharing one run id. A failed extraction or warehouse
  records the report as `skipped`; a failed delivery keeps the targets that did get it, and a
  re-run without `--force` skips them. `reports/index.json` (`orchestration/report_index.py`)
  is regenerated from the listing of `reports/<report>/<anchor>/` after each report run. The
  sent-marker is still written next to the record until the end of t17, so an image from
  before the ledger, after a rollback, does not send a report twice.

## Delivery

Status: the design of phase C, agreed by the owner on 30 Nov 2026 (plan task t20, D32 to D34).
The channels are built (t21, below, "Built in t21"), and so is the alerts module with its keys
and de-duplication (t22, "Alerts and notices"). Until t21 is released, the live image still
has the named Telegram targets of D14 and `deliver: { telegram, drive }`.

A report says who reads it; `project.yml` says how each reader is reached; `distribution` does
the reaching. A new chat, a new audience or email is config plus at most one channel
module, and never touches the report engine. Cloud Storage stays the archive; Drive is a
publishing sink only.

| Term | What it is | Where it is defined |
| --- | --- | --- |
| Endpoint | one named address of one kind: a Telegram chat, a Drive folder | `project.yml` `endpoints` |
| Channel | a kind of endpoint that receives messages: Telegram, email (t23) | `distribution` |
| Sink | a kind of endpoint that receives files and returns a link: Drive | `distribution` |
| Audience | a named group of readers, as a list of endpoints | `project.yml` `audiences` |
| Message | what a channel sends: text, at most one image, documents, links | `distribution` |

### Endpoints and audiences in `project.yml`

`telegram_targets` is replaced by two keys:

```yaml
# Where reports and alerts go. An endpoint is one chat or one folder; its address (a chat id, a
# folder id) is never written here. It is read from the environment variable named after the
# secret, upper case with `_` for `-` (`telegram-chat-id` is TELEGRAM_CHAT_ID).
endpoints:
  group: { telegram: telegram-chat-id }        # the owners' and managers' group
  admin: { telegram: telegram-admin-chat-id }
  drive: { drive: drive-folder-id }            # the week folders, shared with the owners' Google accounts

# Who reads. A report delivers to audiences, never to endpoints. `admin` is required and needs a
# message endpoint: alerts and notices go there.
audiences:
  owners: [group, drive]
  managers: [group]
  admin: [admin]
```

- **An endpoint** names exactly one kind (`telegram`, `email`, `drive`) and the secret
  that holds its address, by D14's naming rule. The Drive folder keeps today's
  `DRIVE_FOLDER_ID`, a plain environment variable of the job (locally in `.env`): a folder id
  is not a secret, because the folder opens only for the Google accounts it is shared with, so
  no new Secret Manager secret is billed.
- **Credentials belong to the kind**, not the endpoint: one bot token for every Telegram
  endpoint, one Google OAuth client and refresh token for Drive, as today.
- **An audience** lists endpoints, at most one of them a sink, so a link in a text has one
  meaning. An endpoint may be in several audiences.
- **The names `group` and `admin` stay**: they are the Telegram targets of today, so the ledger
  records written before phase C still say which chats got a report, and a re-run after the
  cut-over does not send to a chat twice.
- The loader stays strict: `telegram_targets` is refused with a hint to `endpoints` and
  `audiences`. `deploy/setup.sh` builds the job's `--set-secrets` from the Telegram endpoints,
  as it does from `telegram_targets` today. A new chat is still no code: a secret
  (`deploy/setup.sh telegram-chat`), one endpoint line, an audience entry and a release.

### A report's `deliver`

The weekly report in the new form (only the keys that change; pages and the rest stay):

```yaml
outputs:
  pdf: true
  png: [cover]
  text: [weekly_caption]                 # was `telegram:`
  xlsx: [lines_export]
text_blocks:
  weekly_caption:
    - text: "Hari Lari weekly sales report\nWeek {{ anchor_week }} · {{ anchor | days_ending(7) }}"
    - component: week_kpis
    - text: "Change vs previous week ({{ anchor | days_ending(7, before=7) }})"
    - component: last_sale
    - text: "PDF and Excel lines: {{ files_url }}"   # was {{ drive_url }}
deliver:
  to:
    - audience: owners
      image: cover
      documents: [pdf]
      text: weekly_caption
      publish: { name: "{{ anchor }} (week {{ anchor_week }})", files: [pdf, xlsx] }
```

Today's form, for comparison:

```yaml
deliver:
  drive: { folder: "{{ anchor }} (week {{ anchor_week }})", files: [pdf, xlsx] }
  telegram:
    - { to: group, photo: cover, document: pdf, text: weekly_caption }
```

The group gets the same cover, caption and PDF as today, and Drive the same folder and files.

The stock alert, once t19 schedules it (the audience is the one the owner names in t19):

```yaml
schedule: { cron: "0 4 * * *" }
outputs: { pdf: true, png: [stock], text: [stock_text] }
deliver:
  when: [{ rows: stock_alert }]
  to:
    - { audience: managers, image: stock, text: stock_text }
```

- **`deliver.when`** keeps today's meaning: without it a report is always delivered; with it,
  only when one of its conditions holds, else the report is `quiet` and nothing is sent.
- **`deliver.to`** is a list of messages. Each entry names an `audience` (one name or a list;
  the endpoints of all of them, each once) and what to send: `text` (a block of `outputs.text`),
  `image` (a page of `outputs.png`), `documents` (outputs: `pdf`, `xlsx`); at least one of them.
- **`publish`** says what the sinks of the entry's audiences publish: `name` is a template with
  the variables of a text line, `files` are outputs (`pdf`, `xlsx`, `json`). An entry with
  `publish` whose audiences have no sink is refused, so files are never silently not published.
- **`{{ files_url }}`** in a text is the link the audience's sink returned. A line that uses it
  is left out when the audience has no sink or the upload failed, which is today's rule for a
  failed upload.
- **One message per chat and report.** Two entries that reach the same message endpoint (for
  example `owners` and `managers` in separate entries, both holding `group`) are refused with
  the endpoint named: which of the two should go would be a guess. One entry with
  `audience: [owners, managers]` sends the group one message.
- **No channel names in a report.** `deliver.telegram`, `deliver.drive`, `outputs.telegram` and
  `{{ drive_url }}` are refused with a hint to their new form. The text files a build writes
  keep their names (`weekly_caption.txt`).
- The report checks move with it: every audience exists, `image` is a page of `outputs.png`,
  `documents` and `publish.files` are outputs, `text` is a block of `outputs.text`, and a text
  block fits the strictest message that sends it (below).

### The message, channels and sinks

`distribution` imports only `core`, and knows nothing about reports:

```python
@dataclass(frozen=True)
class Message:
    text: str = ""                       # plain text; may hold link placeholders
    image: Path | None = None            # at most one
    documents: tuple[Path, ...] = ()
    links: Mapping[str, str] = {}        # placeholder -> URL, from the sinks

class Channel(Protocol):                 # receives messages: Telegram, email
    def send(self, address: str, message: Message) -> list[str]: ...  # the provider's message ids

class Sink(Protocol):                    # receives files, returns a link: Drive
    def publish(self, address: str, name: str, files: Sequence[Path]) -> str: ...
```

- **`distribution`** resolves an audience to its endpoints, reads each address from its
  variable, fills the placeholders of a text from `links` and leaves out a line whose link is
  missing. `orchestration` turns a report's outputs into messages.
- **Telegram** sends a message as today: the image with the text as its caption, then each
  document; without an image, the first document with the caption, then the others; text alone
  as a message. Text with an image or a document may have 1,024 characters (a caption), text
  alone 4,096. The report check measures a block against the message that sends it, with
  `{{ files_url }}` counting as 100 characters, as today; Telegram is the strictest channel, so
  email (t23) changes nothing there.
- **Drive** `publish(folder id, name, files)` is today's `upload_week`: a folder `name` inside
  the endpoint's folder, files replaced by name, and the link to that folder.

### The order of a delivery

For a report whose `when` holds, `orchestration`:

1. resolves the audiences of every entry to endpoints;
2. publishes to every sink of those audiences first, once per sink and name. A failed upload
   is a warning and an admin notice, and the messages go without the link, as today. A re-run
   publishes again (it replaces files by name), so the link is there for the chats still due;
3. sends every message endpoint its entry's message, with the links of its audience's sink,
   and skips the endpoints the ledger shows got the report in an earlier run;
4. records every endpoint as a delivery of the report's ledger record.

Every message endpoint is tried even when one fails. A report with a failed message endpoint
ends `failed` and alerts the admin; the re-run sends only to the endpoints that missed it.
Today the deliver step stops at the first failed chat.

`--to <audience>` (today `--to <target>`) sends every message to that audience's message
endpoints instead, and is not recorded as sent. The sinks of the report's own audiences still
publish, so the preview shows the real link. `--to admin` keeps working as the runbook says.

### Alerts and notices

Ops alerts, the token reminder and the other admin notices are text-only messages to the
`admin` audience, sent by `orchestration` through the same channels and never to a sink. The
late notice of D30 is a text-only message to the message endpoints of the report's own
audiences that did not get the report.

Built in t22: every admin message goes through one module, `orchestration/alerts.py`
(`Alerts.send`); the texts and the scrubbing stay in `distribution/notices.py`. An alert has a
**key**, the ledger step and what happened to it, and a **scope**, when it may go again; it is
sent once per key and scope.

| Key | When | Scope |
| --- | --- | --- |
| `extract-<source>.failed` | a source did not land (HTTP error, timeout, a failed source check) | tick |
| `warehouse.failed` | the build failed: a missing config file, or a data check of severity error (the alert lists the failing checks and rows) | tick |
| `report-<id>.failed` | a step of a report failed (`model`, `report`, `upload`, `deliver`) | tick |
| `<step>.<phase>` | a step's notice that does not fail it: `report-<id>.publish`, `.marker`, `.index`, `.ledger` | tick |
| `extract-<source>.token` | the source's token expires within 45 days (`source_info.token_expires_at`) | week; day in the last 7 days |
| `extract-<source>.stale` | the newest record of the source's newest landing (`latest_at`, else the end of the run) is more than `alerts.stale_after_days` (project.yml, 2) days before the run date | day |
| `tick.missed` | days before this one with no ledger record and no landing (at most a week back), with the reports due then and not sent and the command for each | day |
| `report-<id>.late` | the last tick ended and a due report is still not sent (the admin's half of D30's late notice) | day |

- **The tick scope** is the run date and the scheduled tick the run belongs to (project.yml
  `tick.times`; a run belongs to the latest time it started at most 15 minutes before):
  `2026-11-30 04:00`. Cloud Run's retry of a failed 04:00 tick therefore stays silent, while
  the 05:00 tick alerts again, as does the 06:00 one, which ends with "This was the last tick
  today." instead of "The 06:00 tick tries again." A failure alert of a report in a tick names the retry too. A run by
  hand is its own scope (`run <run id>`), so each one alerts.
- **The record** of a key is `alerts/<key>.json` under the data root: its last 20 scopes, the
  run and the text of the last send. An alert that did not reach every admin chat is not
  recorded, so the next run sends it again. A dry run sends and records nothing; the log shows
  what would have gone out (`dry run: no alert <key>`).
- **The token reminder** used to go with every extraction; on the daily tick that would be a
  message a day for 45 days, so it goes once a week (the ISO week), as with the weekly job.
- **A missed tick** is read from the keys of the ledger and the landing dates, not from the
  records, so the check costs two listings. A day on which something ran by hand counts as
  run. A new data root, with no earlier day, misses nothing.
- **A stale source** is checked after the extraction, whether it landed or not: Moka lands
  every day but may hold no new sale (the till stopped syncing, the café was closed), and a
  source that keeps failing gets older each day. One closed day stays below the threshold.

### The ledger

`Delivery` gains `audience`. `target` is the endpoint name for channels and sinks alike (today
Drive has none), and `channel` the endpoint's kind (`telegram`, `email`, `drive`).
"Already delivered" stays per endpoint name, so the records of today (`group`, `admin`) keep
counting.

### Built in t21

- **`distribution`** (imports only `core`): `message.py` (`Message`, the `Channel` and `Sink`
  protocols, `SendError`, which carries the ids of what went out before a failure),
  `telegram.py` (the Bot API client and `TelegramChannel`), `drive.py` (the uploader and
  `DriveSink`), `router.py` (`Router`: endpoint name to module, address and send; `notify` for
  the admin audience; modules are built on first use, so a dry run needs no credential) and
  `notices.py` (the alert text and the scrubbing of tokens). Message ids are text in the ledger;
  records written before phase C hold numbers and still load.
- **`core/project.py`** reads `endpoints` and `audiences` (`Endpoint`, `message_endpoints`,
  `sink_endpoints`) and refuses `telegram_targets` with a hint. The endpoint kinds are the
  tuples `MESSAGE_KINDS` and `SINK_KINDS`; a new kind (email, t23) is a name there and a module
  in `distribution`; `email` is now in `MESSAGE_KINDS`.
- **`presentation/reports.py`**: `deliver.to` (`DeliverEntry`, `PublishSpec`), `outputs.text`,
  `{{ files_url }}`; the old keys are refused with a hint; the checks of the design are made at
  load (audiences exist, one message per chat, at most one sink per entry, `publish` needs a
  sink, the text fits the strictest message).
- **`orchestration/delivery.py`** turns a report's outputs into messages (`message_of`),
  publishes first (the ledger step is named `publish`, was `drive`), then sends every message
  endpoint its message and tries every endpoint even when one fails. `--to` now takes an
  audience (`--to admin` as before). The late notice of the tick goes to the message endpoints
  of the report's audiences that did not get the report. The sent-marker keeps its format.
- **`orchestration/report_cli.py`** is the one place that names Telegram and Drive: it builds the
  router from the secrets. A contract of `lint-imports` keeps the rest of `orchestration` off
  `distribution.telegram` and `distribution.drive`.
- **Not part of t21:** the alerts module with its keys and de-duplication (built in t22,
  "Alerts and notices"); the stock alert's schedule and audience (t19); `deploy/setup.sh` still lists the job's secrets by hand,
  and they are the same as before.

### Email (t23)

An optional channel, built so that an audience that asks for email is config and no code. Not
switched on: `project.yml` has no email endpoint until someone asks, so nothing sends email and
the live job needs no new secret.

| Part | What it is |
| --- | --- |
| `distribution/gmail.py` | `render` (a `Message` to a MIME email), `GmailChannel` (the `Channel` of kind `email`), `describe` (what a dry run shows) |
| `distribution/oauth.py` | one Google OAuth client and refresh token for Drive and Gmail; each API asks only for its own scope |
| `hari-lari-email` | `whoami` (may the stored token send?), `send --to <address> [--dry-run] [--eml <file>]` |
| `hari-lari-drive auth-url` / `exchange` | the one consent, now for `drive` and `gmail.send`; the exchange refuses a token that lacks one |
| `deploy/setup.sh email-address` | stores an endpoint's addresses as the secret `email-<name>` |

- **Credentials.** The Drive OAuth client and refresh token are reused (D36). The one change is
  the scope `gmail.send` (send only: the job cannot read a mailbox), which needs one re-consent
  by the owner. Drive asks Google for the `drive` scope alone and Gmail for `gmail.send` alone,
  so the Drive upload keeps working before and after the re-consent, and a token that has not
  been re-consented fails only an email send, with a hint.
- **The endpoint.** `owners_mail: { email: email-owners-mail }`. The secret holds one address or
  several separated by commas, read as the variable `EMAIL_OWNERS_MAIL`. Each address gets its own
  email: nobody sees the others and one bad address does not hide the rest. The mail goes from
  the Google account of the token.
- **The message becomes** a subject (the first line of the text, 120 characters at most), a plain
  text body and an HTML body with the image on top, paragraphs from the blank lines and links
  that can be clicked; the documents are attachments. Everything in the HTML is escaped. A
  message over 25 MB (Gmail's limit) fails before it is sent.
- **Delivery** is the order of a delivery above: the Drive link fills `{{ files_url }}`, an email
  endpoint is tried even when a chat failed, and a re-run sends only to the endpoints that
  missed the report. The ledger records `channel: email`, the endpoint name and Gmail's message
  ids. A 429 or 5xx from Gmail is tried again three times; any other error fails the endpoint.
- **Limits.** Telegram stays the strictest channel (D32), so the report check changes nothing.
  Admin alerts may go by email too (an email endpoint is a message endpoint), but a failed
  token would hide the alert it should carry; keep a Telegram chat in `admin`.
- **Rollback.** An image from before t23 cannot read a ledger record that holds
  `channel: email`; roll back before the first email report, or accept that the earlier
  records of that day are skipped.
- **To switch it on:** see docs/runbook.md, "Email".

## Reports

The reports in `src/hari_lari_analytics/presentation/reports/` are YAML files (their format is in
[components.md](components.md)); this section is the design of the ones that need a decision
about what to show. The weekly report and the stock alert are described where they were built.

### The daily report (plan t46, t47)

**What it is.** `reports/daily.yml`, built by the tick every morning for the day before, and
compared with the same weekday one week earlier: on a Tuesday the report is for Monday and the
comparison is last week's Monday (anchor = yesterday, comparison = anchor minus 7 days, never the
previous day). It is one phone photo of two pages with a short caption, and a PDF.

**When and to whom.** `schedule: { cron: "0 5 * * *" }`: due every day, sent by the 05:00 tick,
retried by the 06:00 one (D35). It is delivered to the `managers` audience, which is today the
group "HL Reporting" (the endpoint `group`, as for the owners); a chat of its own for the managers
is a change in `project.yml` only.

**The sections, uneven on purpose.** Three are detailed and answer the question of the morning
("was yesterday good, and why"); the rest are one block each.

| # | Section | Component | Weight | What it answers |
| --- | --- | --- | --- | --- |
| a | Headline | `day_kpis` | detailed | Net sales, orders, AOV and items sold against last week's same weekday, absolute and percent, with the sentences of what moved net sales and the AOV |
| a2 | The last 8 same weekdays | `same_weekday_sales` | brief | Is the day inside its normal range? Holidays and closures marked (not in the first proposal: one day against one other day says little without it) |
| b | Net sales through the day | `sales_through_day` | detailed | Where the gap to last week opened: the running total by hour, with last week's as ticks (the first proposal had net sales and orders per hour; a running total shows the same story in one line) |
| d | Payments | `payment_types` | brief | The payment mix and its change; the order-type mix is not built |
| c | What moved: categories | `category_changes` | detailed | The categories that gained or lost most, as figure and bar around zero, with items sold |
| c2 | What moved: orders and AOV | `net_sales_bridge` | brief | The change of net sales split exactly into the effect of the orders and of the AOV |
| e | Discounts | `discount_codes` | brief | Discount codes with orders, discounts given and discount rate; always shown, there is no threshold yet, and refunds and voids are not in it |
| g | Data notes | `data_notes` | brief | A holiday, closure, partial day or late extraction on either day, so that a comparison that is not like for like is not read as a trend |

Left out so far: the items that moved (the categories only), the pointer to low stock (f, only a
pointer to `stock_alert`), month to date, targets, labour and margin (t47, below). The caption has
the day, the four key figures and the top three insight sentences.

**Open choices for the owner** (t46): the sections to keep or cut; the thresholds (the discount
section, the size below which a figure is pale: `min_n: 10`, a day has about 25 orders); the
audience; the time (05:00 is set, and moves by editing one cron); and how a closed day or a day
with no comparison day is reported. Today a closed day builds a report whose cards each say "No
sales in this period"; the choices are a short note instead, or no report (`deliver.when`).

**Built with it.** The windows (`L1D` compares with the same weekday last week), the transforms
`same_weekday` and `running_total`, `highlight: { last: true }` and `delta_bars` of the table, the
`phone` page, `outputs.photo`, and a report's own `min_n` (docs/components.md).

#### Revamp once margins and Jibble attendance are in (t47)

The daily report is meant to become the operative daily P&L: what the day sold, what it cost to
make and to staff, and what was left. Nothing below exists yet; the drafted places are marked
with `t47` comments in `reports/daily.yml` and here, so the revamp is a matter of filling slots,
not of redesigning the report. It needs the ops mart (t30) and the margin views (t33), and the
personal-data rules of t29 apply: hours and costs, never an employee's name.

The order of the page, with the new blocks where they would go (each against the same weekday
one week earlier, like everything else):

<!-- t47 revamp, page "The day", after the headline:
     "The day in money": a second row of key figures under day_kpis, same 2x2 or 1x4 card grid.
       gross margin (IDR) and margin % of net sales, labour cost % of net sales, sales per labour
       hour. Cards say "coverage 87%" when only part of the items have a recipe (a margin
       figure without its coverage is not shown). Component: day_money_kpis (new).
     Open: the headline stays net sales first; the P&L order (sales, cost of goods, labour,
       what is left) may replace the four cards once the owners say which numbers they act on. -->

1. **The day** (page 1): headline (`day_kpis`); *revamp:* the day in money (margin, labour cost %,
   sales per labour hour, with coverage); the last 8 same weekdays; net sales through the day.

<!-- t47 revamp, after `sales_through_day`:
     "Staff against orders by hour": orders per hour as bars and the staff on shift per hour as
       a line under them, one hour axis, opening hours only. Answers: were we short-handed at the
       peak, over-staffed in the dead hours. Jibble gives clock-in and clock-out; the count per
       hour is a head count, not names. Component: staffing_by_hour (new, from the ops mart).
       Same weekday last week as ticks, as in sales_through_day. -->

2. *Revamp:* staff on shift next to orders per hour, then the payments block as today.

<!-- t47 revamp, page "What moved", after `category_changes`:
     "What moved margin": the items and categories that moved the gross margin against last
       week's same weekday, in IDR, like category_changes but on margin, with the effect split
       into sales (more or fewer units), mix (cheaper or dearer items) and cost (recipe cost
       changed). Component: margin_changes (new, on the margin views of t33).
     `net_sales_bridge` becomes a profit bridge: net sales change, then cost of goods, then labour,
       then what is left (contribution after labour). Keeps the orders/AOV split as its first
       two bars. -->

3. **What moved** (page 2): categories (`category_changes`); *revamp:* what moved margin; the
   bridge of net sales (`net_sales_bridge`), *revamp:* extended to a bridge down to what is left
   after labour; discounts (*revamp:* with the margin the discounts cost).

<!-- t47 revamp, before `data_notes`:
     "Labour": hours worked, labour cost and labour cost % against last week's same weekday, and
       the hours of the day by role group (kitchen, floor), never by person. One line each.
       Component: labour_day (new).
     `data_notes` gets two kinds of note: margin coverage ("14 of 62 items sold have no recipe,
       share of sales 6%") and Jibble gaps ("2 shifts without a clock-out, hours estimated"). A
       day with a gap in the attendance data shows the labour block pale, as a small sample is. -->

4. *Revamp:* a labour block; the data notes, with margin coverage and attendance gaps.

**Things to decide in t47, noted now.** (1) The photo is already at Telegram's limit of 2,560 px
on its long side (568 × 2,559 for the two pages); more rows in the same photo mean a narrower
picture and smaller text. The money and labour blocks therefore probably belong on a third page,
which needs either a page only in the PDF or a second photo in `outputs` (a code change, as
`outputs.photo` draws one image today). (2) Whether the labour block goes to the managers or only
to the owners, since labour cost is a different kind of number from sales. (3) Which sections the
owners reported not reading (t44) are cut to make room.

## Frontend

From phase F a static, mobile-first app in `frontend/` renders `bundle.json` and
`reports/index.json`: display strings only, raw values only to draw (t37). Hosting and sign-in
are decided by the owner (t36).

## Cost budget

Approximate list prices; t18 replaces the estimate with the real bill.

| Item | Per month | Note |
| --- | --- | --- |
| Cloud Run job, one tick a day, about 3 to 5 min | 0 | inside the free tier |
| Cloud Run service for the frontend (phase F) | 0 | scales to zero |
| Cloud Storage, `asia-southeast2` | under 0.20 EUR | the free 5 GB is only in US regions; a few GB a year |
| Secret Manager | about 0.20 to 0.40 EUR | 6 active versions free, then about 0.06 USD each (t18) |
| Cloud Scheduler | 0 | 2 of the 3 free jobs (the tick and the expense tracker's) |
| Artifact Registry, GitHub Actions, Cloudflare | 0 | inside the free tiers |
| **Total** | **under 1 EUR** | the 5 USD budget alert stays |

The hard limit is 10 EUR a month. A design that needs an always-on service, a managed database
or one scheduler job per report does not fit it.
