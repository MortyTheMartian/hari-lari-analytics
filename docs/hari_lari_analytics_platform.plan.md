---
name: Hari Lari analytics platform
overview: "Turn the go-live repository into a modular BI platform for Hari Lari at under 10 EUR a month (expected: under 1 EUR). First draw module boundaries without changing any output, then put a stored warehouse between the data and the reports: one daily run extracts every source into a landing zone, builds the warehouse and only then runs the reports that are due, with a run ledger instead of sent-markers. Then decouple delivery (audiences and channels instead of Telegram and Drive in the report YAML), prove the structure on a second source (Jibble attendance, with dbt-duckdb adopted at that point) for labour cost and sales per labour hour, add margins and expenses for prime cost and a profit estimate, and finally a read-only frontend over the report bundles and the publishing of the code. Continues docs/archive/hari_lari_analytics_go-live_47a99005.plan.md, closed after phase 9.8."
todos:
- id: t1-monday
  content: "[owner] First live Monday, 30 Nov 2026 (old 6.5): at 04:10 WITA check that the weekly report with the 9.8 insights arrived in the group, and read cover, caption and PDF on the phone. Optional before then: one run to the admin chat (runbook, 'Running it by hand', with --to admin). If it failed or looks wrong: deploy/release.sh rollback returns the live job to b6fe84dac12c (the report without insights), then send by hand. Report back: 'Monday ok' or what was wrong."
  llm: "none (owner only)"
  status: completed
- id: t2-token-purge
  content: "[agent] Old 11.1, urgent: delete refs/original/, expire the reflog, git gc --prune=now, and confirm git log --all -- extraction/moka/.token.json.bak-2026-11-22 returns nothing. Then test whether the access token from that backup still works against the Moka API; if it does, the owner re-authorises (runbook, 'Re-authorising the Moka token') and the test is repeated. Local check: the git log command prints nothing and the token test result is written into this todo. Result 27 Nov 2026: purged (git log prints nothing, blob and commit gone; GitHub never had the commit); backup access token returns 401 'The access token was revoked', current token 200, no re-authorisation needed."
  llm: claude-opus-5-5-high
  status: completed
- id: t3-architecture
  content: "[agent] Write docs/architecture.md from the 'Target architecture' section of this plan: modules with their responsibility and allowed dependencies, the engine and content split, the storage layout, the run ledger, the warehouse principle (rebuildable from landing plus config), the end-state warehouse model and the cost budget. Move the decisions D1 to D19 out of docs/components.md ('Decisions') into docs/decisions.md, leave a link behind, and add D20 to D23 from this plan's 'Decisions'. Local check: every relative link in the three files resolves (a small script or rg), and docs/components.md no longer holds the decisions table. Result 27 Nov 2026: done; owner decided D25 (insight rules, facets and the semantic manifest in presentation)."
  llm: claude-opus-5-5-high
  status: completed
- id: t4-housekeeping
  content: "[agent] Delete the merged local branches (framework-core, go-live-extraction, initial-version, presentation, prove-port, remove-old-report, report-contributive-aov-pr, sales-report-redesign, chart-insights) and, after the owner confirms, the merged remote branches. Add paths-ignore (docs/**, *.md) to the push trigger of .github/workflows/release.yml, so a docs-only merge does not rebuild and promote the image. [owner] Find out why git push over the github-personal SSH alias is refused (publickey) in agent sessions; until then agents push over HTTPS with the gh login (git -c 'credential.helper=!gh auth git-credential' push https://github.com/MortyTheMartian/hari-lari-analytics.git <branch>). Result 27 Nov 2026: deleted local branches framework-core, go-live-extraction, initial-version, presentation, prove-port, remove-old-report, report-contributive-aov-pr, sales-report-redesign, chart-insights; updated `.github/workflows/release.yml` push trigger to ignore docs/** and *.md. Remote deletion done for origin/framework-core, origin/initial-version, origin/presentation, origin/sales-report-redesign. Local check note: `git branch -a` may still show other remote-tracking branches; those were not part of the merged-remote deletion set."
  llm: gpt-5.4-nano-medium
  status: completed
- id: t5-golden
  content: "[agent] Freeze what the pandas pipeline still guards: generate once, from clean.py, dimensions.py and load_api.py, the expected fct_sales_lines (all columns) and the period numbers that tests/test_port.py, test_tracer.py, test_models.py, test_windows.py and test_transforms.py compare with, as CSV files under tests/golden/ for the fixture; switch those tests to the golden files; drop the real-run comparisons with pandas (PORT_RUN), keeping the real-run checks that do not need pandas. Local check: the full suite passes, and a test asserts that none of hari_lari_analytics.clean, .dimensions, .metrics or .load_api's pandas mapping is imported after the suite ran. Start after t1-monday. Result 27 Nov 2026: tests/golden/ holds 15 line cases (the fixture, a second anchor, two first weekdays, six variant and four item-resolution cases, two discount codes), periods.csv and three metrics files, written by tests/golden/make_golden.py (delete in t6); owner widened the scope: test_clean.py and test_metrics.py deleted, test_load_api.py keeps only run loading, registry, project and category-group tests moved off pandas, load_api imports clean only inside the mapping; tests/test_zz_pandas_pipeline_unused.py runs last; 1064 passed."
  llm: claude-opus-5-5-high
  status: completed
- id: t6-retire-pandas
  content: "[agent] Delete the pandas pipeline (clean.py, dimensions.py, metrics.py, report_excel.py, the pandas mapping in load_api.py, the CSV source and tests/fixtures/item_aliases_full_2026-11.csv, absorbing old 6.7); move the seed loaders (load.py) and load_run into the warehouse code, the lines-export columns into the lines_export query, and periods.py into windows.py. Update README and METRICS.md. Local check: ruff, all validate, schema and manifest checks and the suite pass; hari-lari-report build --report weekly --anchor 2026-11-24 --run data/extract/2026-11-25 writes a bundle.json equal to the one before the change (a diff of the two files, ignoring the build timestamp). Blocked by t5-golden. Result 27 Nov 2026: done; run reader and seed loaders in reporting/inputs.py (load_run reads what sources.yml lists, required tables fail in open_run), periods in windows.py, export columns in queries/lines_export.py, sheet writer in outputs/xlsx.py; bundle.json and caption identical (only the build timestamp differs). Owner added: the Excel lines sort by their key, so a workbook is identical between builds (tie order varied before), and a warn check for refunds whose lines differ from Moka's refund_amount (only the pandas mapping had it). 1055 passed."
  llm: claude-sonnet-5-5-high
  status: completed
- id: t7-modules
  content: "[agent] Move the code into the module layout of 'Target architecture' (core, sources/moka, warehouse, semantic, analysis, presentation, orchestration, distribution) without changing behaviour: console scripts keep their names, YAML files keep their $schema lines (paths updated), the Dockerfile, the Cursor rule's globs, docs/components.md paths and README follow. delivery.py moves to orchestration as it is; its split comes in phase C. Local check: as t6 (bundle.json identical) plus the PDF pages pixel-identical (pdftoppm at 100 dpi and a byte compare of the PNGs), ruff, validate, schema and manifest checks, and the suite. Blocked by t6-retire-pandas, t3-architecture. Result 27 Nov 2026: done; code is in core, sources/moka, warehouse, semantic, analysis, presentation, orchestration and distribution; bundle.json identical and the 10 PDF pages pixel-identical at 100 dpi; 1055 passed."
  llm: claude-sonnet-5-5-high
  status: completed
- id: t8-import-contract
  content: "[agent] Add import-linter (dev dependency) with a layers contract in pyproject.toml matching docs/architecture.md, plus an independence contract (distribution and sources import only core), and a CI step lint-imports. Local check: lint-imports passes; a deliberate upward import in a scratch file fails with the contract named; CI green on the pull request. Blocked by t7-modules. Result 27 Nov 2026: done; lint-imports keeps the layer, only-core and independence contracts; a warehouse import of presentation fails the Module layers contract."
  llm: gpt-5.6-terra-medium
  status: completed
- id: t9-release-a
  content: "[agent] Merge phase A on a Tuesday to Thursday (never between Saturday 18:00 and Monday 05:00 WITA), watch the release workflow to the promotion, and compare the next Monday's bundle.json in gs://hari-lari-data/reports/weekly/<anchor>/ with a local build on the same run. [owner] Confirm the Monday report looked as before. Blocked by t8-import-contract. Result 27 Nov 2026: merged as bd35ece; dry run succeeded; live job promoted ff86fcaac81d -> bd35ece9d9f7; the weekly scheduler is still Monday 04:00 WITA. 27 Nov: a send of the released report to the owner's Telegram worked. Still open: Monday's bundle compare, and the owner confirms the report looked as before. Note 27 Nov: phase B (t11 to t18) is planned for today in one release, so Monday 30 Nov's run is the first tick on an image with phases 0, A and B; the bundle compare then covers A and B together (the bundle from the tick against a local build on the same landing run), and Monday's confirmation closes t9 and t17 at once. Amended 27 Nov, evening: t17 closed on the owner's confirmation of the admin-chat tick; Monday 30 Nov stays the live check of its release and closes t9. Result 30 Nov 2026: the first production tick ran on the released image; the owner confirmed it worked perfectly, with the reports delivered to Telegram and uploaded to Google Drive. Closed on the owner's confirmation; the bundle compare against a local build was not run."
  llm: gpt-5.6-terra-medium
  status: completed
- id: t10-design-b
  content: "[agent] Design note for phase B in docs/architecture.md, with the open choices put to the owner: the storage layout (landing/<source>/<date>/, warehouse/<date>/, reports/, runs/, config/), the manifest every source writes, the ledger record (one object per run step, fields), when a report is due (its cron evaluated for the tick's date in the project time zone), the tick time (proposed 04:00 WITA, so the weekly report keeps its hour), which sources a report needs (derived from its components' models), and the failure policy (proposed: a failed source alerts once; reports that need it are not sent; reports that do not need it run). Record the owner's answers as decisions. Local check: the owner has answered every open choice. Blocked by t9-release-a. Result 27 Nov 2026: design in docs/architecture.md, owner answered all eleven choices, recorded as D26 to D31; all recommendations taken except catch-up: none, a report not sent by the last tick of its due date is announced to its own chats and sent by hand."
  llm: claude-opus-5-5-high
  status: completed
- id: t11-private-config
  content: "[agent] Old 11.2: the business config leaves git and the image. CONFIG_DIR is a local folder (default config/, now untracked) or gs://hari-lari-data/config/; the Dockerfile stops copying config/; a missing required file fails the run with the admin alert; config/examples/ holds the same columns with demo values. calendar_events.csv stays public if it holds only public holidays and closures. [owner] Upload the real files once (gcloud storage cp config/*.csv gs://hari-lari-data/config/). Local check: a cloud dry run (deploy/release.sh dryrun) builds the weekly report with the config from the bucket. Blocked by t10-design-b. Result 27 Nov 2026: done in 162b14c; config/*.csv untracked with config/examples/, calendar_events.csv private too, the CSVs in gs://hari-lari-data/config, cloud dry run of the branch image green."
  llm: claude-sonnet-5-5-high
  status: completed
- id: t12-landing
  content: "[agent] The Moka extraction writes to landing/moka/<date>/ with the manifest of t10 (source, run_at, tables with row counts, the schema of each table); a one-off script copies the existing raw/<date>/ runs into landing/moka/ so the history of catalogue and stock snapshots is kept; the bucket lifecycle deletes raw JSON after 90 days and dry-run/ after 14 days, and keeps Parquet (D26). Local check: hari-lari-extract --out data/landing writes a run that the new manifest schema validates; the copy script lists every run it copied with its row counts. Blocked by t10-design-b. Result 27 Nov 2026: done in 02be422; Moka lands as landing/moka/<date>/ with the manifest and its JSON Schema, raw/ copied into landing/moka/, lifecycle rules set (raw/ to Nearline at 90 days, landing .json.gz deleted at 90, warehouse/<date> at 30, dry-run/ at 14)."
  llm: claude-sonnet-5-5-high
  status: completed
- id: t13-warehouse-build
  content: "[agent] New command hari-lari-warehouse build [--date] [--dry-run]: reads the latest landing run per source and the config, builds the models, runs the data checks, and writes warehouse/<date>/warehouse.duckdb, warehouse/<date>/marts/<model>.parquet (exposed models only, never line notes or personal data, old 12.2) and warehouse/latest.json; the bucket lifecycle deletes warehouse/<date>/ after 30 days (D26). The warehouse holds nothing that cannot be rebuilt from landing and config. Local check: a build on data/landing writes the three outputs; opening the DuckDB file and the marts gives the same row counts and net sales as today's in-memory build on the same run. Blocked by t12-landing, t11-private-config. Result 27 Nov 2026: done in 49f2baf; the build of 27 Nov takes about 2 s and writes 9.4 MB; file, marts and in-memory build agree on the rows of all 6 exposed models and net sales 113,299,125; private columns (note) stay out of the marts."
  llm: claude-sonnet-5-5-high
  status: completed
- id: t14-reports-read-warehouse
  content: "[agent] Report runs open the warehouse file read-only instead of extracting and rebuilding: --warehouse <date|path> replaces --run; the notes source and the extraction time come from the warehouse's run context; hari-lari-component run reads the warehouse too. Local check: hari-lari-report build --report weekly on the warehouse of t13 writes a bundle.json equal to the build from the extraction run; the report step gets faster (time both). Blocked by t13-warehouse-build. Result 27 Nov 2026: done in c57f1ed; the weekly bundle from the warehouse equals the one from the run except the footer's build time, caption identical; the model step takes 0.05 s instead of 0.65 s."
  llm: claude-sonnet-5-5-high
  status: completed
- id: t15-ledger
  content: "[agent] The run ledger: every step of a run (extract per source, warehouse, report, delivery) writes one record runs/<date>/<run id>-<step>.json with status, timings, inputs (landing dates, warehouse date, image tag), outputs and deliveries (target names and message ids, Drive links; fields as in docs/architecture.md, D31). 'Already sent' becomes a ledger lookup (the old sent-markers are still honoured); reports/index.json is regenerated after each report run (old 12.1); hari-lari-runs list [--report] [--since] prints the history. Local check: two local runs, the second without --force, show 'already sent' from the ledger; index.json lists both anchors. Blocked by t14-reports-read-warehouse. Result 27 Nov 2026: done in 42e02cf; records under runs/<date>/, already-sent read from the ledger (old markers still read and written until t17 is confirmed), reports/index.json after each report run, hari-lari-runs list; the second run says already sent."
  llm: claude-sonnet-5-5-high
  status: completed
- id: t16-tick
  content: "[agent] New command hari-lari-pipeline tick [--date] [--dry-run] [--only <report>]: extracts the sources that are due, builds the warehouse, runs every report that is due as decided in t10 (D28 to D30: one failing report does not stop the others; the report loader refuses an hour or minute that is not a single number and the timezone key; after the last tick of the day a report still not sent is announced to its own chats), writes the ledger and sends ops alerts. deploy/: one Cloud Scheduler job hari-lari-tick at the tick times of project.yml (04:00 and the 06:00 retry, D27); the release dry run becomes tick --dry-run; deploy/release.sh schedules manages only the tick and deletes the hari-lari-report-* jobs. Local check: tick --dry-run --date 2026-11-30 (a Monday) builds weekly and skips nothing else; tick --dry-run --date 2026-12-01 builds no weekly; tests for due rules and the failure policy with a fake source that fails. Blocked by t15-ledger. Result 27 Nov 2026: done in 469a638; local dry tick for 30 Nov builds weekly only (2 min 23 s with the extraction), for 1 Dec nothing (3 s); cloud dry run of 469a63856494 on hari-lari-weekly-dryrun green; the scheduler is unchanged until t17 merges (hari-lari-report-weekly still the Monday job). Not done: D29's derivation of a report's sources (every report needs every source while moka is the only one)."
  llm: claude-sonnet-5-5-high
  status: completed
- id: t17-cutover-b
  content: "[agent] Release phase B midweek: cloud dry run, one tick to the admin chat (--to admin), then switch from hari-lari-report-weekly to hari-lari-tick; update docs/runbook.md for the new flow (absorbs old 6.6: re-running a day, re-authorising tokens, what each alert means). [owner] Read the admin-chat report on the phone and confirm the switch. Local check: gcloud scheduler jobs list shows hari-lari-tick only (plus the expense tracker's own job); the first daily ledger records appear. Planned 27 Nov 2026 (Friday, with t11 to t18 the same day, see 'Rules for this plan'): this release is the one image with phases 0, A and B on Google Cloud; record the promoted image tag in this todo and check that the `hari-lari-tick` job runs that tag. Monday 30 Nov, 04:00 WITA, is the live test of it all: the owner reads the report on the phone at 04:10 and reports 'Monday ok' or what was wrong, and `deploy/release.sh rollback` returns the live job to the previous image. Blocked by t16-tick. Result 27 Nov 2026 (Friday, 20:26 to 20:40 WITA): released with pull request 12, promoted image `df650ed5e4d3` (previous `bd35ece9d9f7`), run by `hari-lari-weekly` and `hari-lari-weekly-dryrun`; `gcloud scheduler jobs list` shows `hari-lari-tick` (`0 4,6 * * *`, enabled) and `expense-bot-tick` only, the release deleted `hari-lari-report-weekly`; `tick --to admin --all-scheduled` on the live job (execution hari-lari-weekly-t78sz, 154 s) sent the report to the admin chat and wrote the first ledger records (run 203436-7dab); owner read it on the phone: 'looked fantastic'; docs/runbook.md rewritten for the tick (pull request 14). Closed on the owner's confirmation; Monday 30 Nov's run is its live check, tracked in t9. If that run fails: `deploy/release.sh rollback` goes back to `bd35ece9d9f7` (not to the `b6fe84dac12c` named in t1), restores `hari-lari-report-weekly`, and t17 reopens. The tick keeps writing the old sent-markers next to the ledger so such a rollback does not resend; dropping them is a separate change after Monday."
  llm: claude-sonnet-5-5-high
  status: completed
- id: t18-cost-hygiene
  content: "[agent] After a Moka token refresh, destroy the previous Secret Manager versions (enabled and disabled versions are both billed beyond the free 6, only destroyed ones are free; amended 27 Nov, was 'disable'); check the Artifact Registry and bucket lifecycle rules; after the first month on the daily tick, read the bill and write the actual monthly cost into 'Cost budget'. Local check: gcloud secrets versions list moka-oauth-token shows one active version after a forced refresh in a test project or with a fake client. Planned 27 Nov 2026: done the same day as t11 to t17 and included in the same release; only the bill reading waits for the first month on the tick (about 1 Jan 2027) and is then written into 'Cost budget'. Blocked by t17-cutover-b. Result 27 Nov 2026 (checked, not finished): the bucket lifecycle is the four rules of t12 (raw/ to Nearline at 90 days, landing .json.gz deleted at 90, warehouse/2* at 30, dry-run/ at 14), `moka-oauth-token` has one enabled version, Cloud Scheduler uses 2 of the 3 free jobs; Artifact Registry holds 5.5 GB against 0.5 GB free, about 0.5 USD a month and not 0 (its policy keeps 20 versions and deletes after 60 days; 'Cost budget' corrected). Found: Google bills disabled secret versions as active, only destroyed ones are free, so 'disable the previous version' saves nothing; the owner chose destroy (irreversible, saves 0.06 USD a month per old version, an old Moka token is revoked anyway), and pull request 13 does it after a token save (fake-client tests, 1152 passed) as a draft to merge after Monday's 04:00 and 06:00 ticks (from Monday 05:00 WITA the freeze is over), with `deploy/setup.sh token-versions` once for the IAM grant. Still open: that merge and grant, and the bill after the first month on the tick (about 1 Jan 2027). The overview still says 'under 1 EUR'; the corrected budget is about 1 EUR."
  llm: gpt-5.6-terra-medium
  status: pending
- id: t46-daily-report
  content: "[agent] Daily report (absorbs old 10.17 and the former t43-daily-flash): reports/daily.yml, built by the tick every morning for the previous business day. Compare with the same weekday one week earlier: on Tuesday morning the report is for Monday and the comparison is last week's Monday (anchor = yesterday, comparison = anchor minus 7 days, never the previous day). Step 1, brainstorm: write the section list into docs/architecture.md (Reports), uneven on purpose, and put the choices to the owner. Proposed, to be cut or reordered by the owner. Detailed: (a) headline, net sales, orders and average order value for the day against the same day last week, absolute and percent, with a one-line verdict; (b) by hour, net sales and orders per hour against the same hours last week, to show where the day was won or lost (opening hours only); (c) what moved, the items and categories that gained or lost most against last week, in units and in rupiah, with the sales drivers along the KPI tree (orders, basket size, price and mix) and the top three insight sentences. Brief, one line each: (d) payment and order-type mix; (e) discounts given and refunds or voids, only when above a threshold; (f) low stock, only a pointer to stock_alert; (g) data notes, a holiday, closure, partial day or late extraction on either day, flagged so that a comparison that is not like for like is not read as a trend. Left out for now: month to date, targets, labour and margin (see t47-daily-v2). Open choices for the owner: the sections to keep, text only or text with one image (cover), threshold values, which audience (managers, owners or both) and at what time, and how a closed day or a day with no comparison day is reported (a short note, or no report). Step 2, build: reports/daily.yml on the existing components, windows and insight rules (a same-weekday-last-week comparison window added to windows.py if it is not there yet), daily schedule, deliver to the audience of the answer. [owner] Name the audience's chat and answer the choices. Local check: tick --dry-run on a Tuesday builds the report for the Monday against the Monday before, numbers checked by hand for one day; on two consecutive dates it builds each day; a day with a holiday on either side shows the data note; build with --strict. Blocked by t17-cutover-b, t21-channels. Result 2 Dec 2026 (built and wrapped up, waiting for the owner's choices): step 1 is written, the section list in docs/architecture.md (Reports, The daily report) with the drafted places of the t47 revamp (margin, labour and staffing blocks; also as t47 comments in reports/daily.yml); step 2 is built: reports/daily.yml on two phone pages as one photo with caption and PDF, the schedule `0 5 * * *` and the delivery to the managers audience, which is today the group HL Reporting (the owner named it on 2 Dec; a chat of its own for the managers is a change in project.yml only). Decision D35: the hour of a schedule now says when on a due day a report is first tried (the first tick at or after it), and `tick.times` is 04:00, 05:00, 06:00 (`0 4,5,6 * * *`): still the one scheduler job `hari-lari-tick`, so no free Cloud Scheduler job is used (the third stays free, more reports can be loaded onto the same tick), the weekly report keeps 04:00 and a time after the last tick is refused at load. The new transforms (same_weekday, running_total), the table delta_bars, highlight last and the one-day window label have tests of their own, and a card hint longer than the card now wraps instead of running over (each extra line takes room from the visual). Local check done: build with --strict on the real warehouse (anchor 26 Nov, a Thursday against 19 Nov), run --dry-run, tick tests for 04:00, 05:00 and 06:00 and a run by hand. Still open: the release (the scheduler job changes to `0 4,5,6 * * *`; check `gcloud scheduler jobs describe hari-lari-tick` and the first `report-daily` ledger record from the 05:00 tick), and the owner's part: the sections to keep, thresholds, and what a closed day sends (today a report whose cards each say No sales in this period). Result 13 Dec 2026 (done): the owner confirmed the release, the report lands in HL Reporting every morning at 05:00 Bali time; the sections stay as they are and the thresholds as set (min_n 10); a day without sales sends one Telegram text instead of the photo. Built for that: `deliver.when_empty: { window, text }` (window default `$period`; checked at load: the window, the template names, a `deliver.to` to send to), in reports/daily.yml as 'Hari Lari daily · <weekday> <date>: no sales recorded.'; the report is still built and stored and the sent-marker written. Tests in test_reports.py and test_report_run.py (an empty day sends one sendMessage, a day with sales the photo as before); docs/architecture.md (deliver, The daily report) updated. The closed-day text reaches production with the next release."
  llm: claude-opus-5-5-high
  status: completed
- id: t19-stock-daily
  content: "[agent] First payoff of the daily data: stock_alert gets a daily schedule with deliver.when rows, so it is sent only when something is at or below its alert quantity, to the target the owner names (a new named target if needed, D14). [owner] Name who receives it. Local check: tick --dry-run on a day with low stock builds and would send it, on a day without builds and sends nothing. Blocked by t17-cutover-b."
  llm: gpt-5.6-terra-medium
  status: pending
- id: t20-design-c
  content: "[agent] Design note for phase C: audiences in project.yml (owners, managers, admin, each a list of channel endpoints such as a Telegram chat secret or a Drive folder), a channel-neutral message (text, one image, documents, links), report YAML deliver by audience (deliver: [{ audience: owners, image: cover, documents: [pdf], text: weekly_caption, when: ... }]), publishing sinks (Drive) that run before messages and fill link placeholders, and ops alerts that go only to the admin audience through orchestration. Put the choices to the owner and record them. Local check: weekly.yml rewritten in the new form in the note, and the owner agreed. Blocked by t17-cutover-b. Result 30 Nov 2026: design in docs/architecture.md, 'Delivery', with weekly.yml and stock_alert.yml in the new form; owner answered all five choices as recommended, recorded as D32 to D34 (Drive an endpoint in an audience; owners, managers and admin with the weekly to owners; deliver.when once per report; outputs.text and {{ files_url }}; every chat tried before the report fails)."
  llm: claude-opus-5-5-high
  status: completed
- id: t21-channels
  content: "[agent] Implement phase C: distribution package with the message, a Channel protocol, the Telegram channel (from deliver/telegram.py) and the Drive sink; orchestration calls distribution only through it; the report schema takes audiences, refuses the old telegram and drive keys with a hint; weekly.yml and stock_alert.yml migrated; schemas and manifest regenerated. Local check: tick --dry-run builds both reports; the test suite has a fake channel receiving exactly the messages the old code sent; lint-imports shows distribution importing only core. Blocked by t20-design-c. Result 30 Nov 2026: built on branch design-c as designed in docs/architecture.md, 'Delivery' (D32 to D34): distribution has the message, the Channel and Sink protocols, the router, TelegramChannel and DriveSink; project.yml has endpoints and audiences; reports take deliver.to and outputs.text and refuse the old keys with a hint; weekly.yml and stock_alert.yml migrated (stock_alert has no schedule or audience yet, that is t19); lint-imports keeps 4 contracts, tick --dry-run builds weekly, stock_alert builds with report run --dry-run, tests/test_channels.py has a fake channel receiving the messages the old code sent. Not released: a rollback to an image from before t21 cannot read ledger records written after it (Delivery gained audience)."
  llm: claude-sonnet-5-5-high
  status: completed
- id: t22-ops-alerts
  content: "[agent] One alerts module for every pipeline step (a source failed, a data check error, a token close to expiry, a source not updated for N days), sent to the admin audience, de-duplicated per key and tick (D30: the 04:00 alert names the 06:00 retry, the 06:00 one says it was the last try). Local check: a tick with a failing fake source run twice at the same tick time sends one alert; tests for each alert kind. Blocked by t21-channels. Result 1 Dec 2026: built on branch design-c as orchestration/alerts.py (docs/architecture.md, 'Alerts and notices'): every admin message goes through Alerts.send with a key (extract-moka.failed, warehouse.failed for a missing config or a data check error, report-<id>.failed and its notices, extract-moka.token, extract-moka.stale, tick.missed, report-<id>.late) and a scope (the tick, e.g. 2026-11-30 04:00, or the day, or the week for the token, daily in its last week; a run by hand alerts every time), recorded in alerts/<key>.json; failed alerts of reports in a tick now name the retry too; new: a source whose newest record is more than alerts.stale_after_days (project.yml, 2) days old, and the days without a tick, with the reports due then and the command for each; tests/test_alerts.py has the failing source ticked twice at 04:00 (one alert) and again at 06:00 (the last try). Not released, with t21."
  llm: gpt-5.6-terra-medium
  status: completed
- id: t23-email
  content: "[agent] Optional, only when an audience asks for it: an email channel through the Gmail API with the existing Drive OAuth client (add the gmail.send scope, one re-consent by the owner). Local check: a dry run renders the email; one real send to the owner's address. Blocked by t21-channels. Result 13 Dec 2026: built on branch email-channel (0a605ba, not yet merged or released) as distribution/gmail.py (MIME rendering, GmailChannel, one email per address), oauth.py (one Google session for Drive and Gmail, each asking only its own scope), hari-lari-email (whoami, send --dry-run), email as a message endpoint kind, deploy/setup.sh email-address, runbook 'Email' and D36; the Gmail API is enabled on project hari-lari, the owner re-consented (drive and gmail.send), the old drive-oauth-refresh-token version 1 is destroyed and Drive still works; a dry run on the real weekly report rendered, and a real send to herrmoritzvetter@gmail.com arrived and looked right. No email endpoint is configured in project.yml: nothing sends email until an audience asks (runbook, 'Email', 'To switch it on for an audience')."
  llm: claude-sonnet-5-5-high
  status: completed
- id: t48-google-access
  content: "[owner] Google Business Profile is the second source, before Jibble (D37, 31 Dec 2026). Apply for API access for project hari-lari (project number 629813640080): https://support.google.com/business/contact/api_default, 'Application for Basic API Access', with an email that is an owner or manager of the profile Hari Lari Village. Google asks for a profile verified and active for 60+ days and a website representing the business; www.harilari.com was still the GoDaddy placeholder on 31 Dec 2026, so publish the website and set it on the profile first (website plan t34, t39). Reviewed within 14 days. Local check: extraction/google_business/probe.py status says 'Approved.' (31 Dec 2026: 0 requests per minute, not approved)."
  llm: "none (owner only)"
  status: pending
- id: t49-google-probe
  content: "[agent] Probe everything the Business Profile APIs return for Hari Lari with extraction/google_business/probe.py (written 31 Dec 2026, GET only): enable the APIs, the owner consents once (auth-url, exchange), run. Covers daily metrics (impressions on Maps and Search, direction requests, calls, website, messaging, menu clicks, bookings), search keywords per month, reviews with replies and the rating summary, the profile itself (hours, attributes, Google's own edits), verification, photos, posts and the menu. Write docs/sources/google_business.md: each table with its columns, history depth, delay and quirks, and a proposed selection. [owner] Choose what we use, and settle the 30-day storage rule (D37). Local check: every table in the doc has a real example (names replaced). Blocked by t48-google-access."
  llm: claude-opus-5-6-high
  status: pending
- id: t50-google-extract
  content: "[agent] sources/google_business: the selected tables land as landing/google_business/<date>/ with the manifest, daily in the tick, the whole available history on each run (recent days arrive late and are corrected); our own reviews come from the Reviews API and replace config/google_rating.csv and the review-intel scraper for Hari Lari. No competitor data. No reviewer names in marts, bundles or reports. Local check: a landed run validates against the manifest schema; rating and number of reviews equal the profile page; the tick dry run lists both sources and a failing Google source does not stop a report that does not need it (D29, D30). Blocked by t49-google-probe, and by t27-dbt-migrate if t26 says go."
  llm: claude-sonnet-5-6-high
  status: pending
- id: t24-jibble-access
  content: "[owner] Optional for now: the Jibble API needs the paid Growth plan (about 7,999 IDR per user per month; the free plan shows 'Upgrade for more' on the API Credentials page), and the owners are deciding whether to pay for it. Until they decide, nothing depends on this task being done. Jibble API access: confirm the Jibble plan includes API access; sign in as the organisation owner, Organization Settings, API Credentials, Create New Secret, name it hari-lari-analytics, and copy the Client ID and the Client Secret (shown once). Store them: printf %s '<id>' | gcloud secrets create jibble-client-id --data-file=- (same for jibble-client-secret), and in .env locally as JIBBLE_CLIENT_ID and JIBBLE_CLIENT_SECRET. Also answer: since when is attendance tracked in Jibble, who clocks in, are breaks clocked, and how is labour cost known (hourly rate or monthly salary per person, with dates). Report back: 'Jibble credentials stored' plus the answers. Can be done at any time."
  llm: "none (owner only)"
  status: pending
- id: t25-jibble-probe
  content: "[agent] Optional for now, until the owners decide on the paid Jibble plan (see t24-jibble-access). Probe the Jibble API like extraction/moka/probe_schema.py did for Moka: a token from https://identity.prod.jibble.io/connect/token (client credentials), then People, TimeEntries (OData $filter on a time range, paging), and the timesheet and summary endpoints; time zones, edits and deletions, open entries, breaks, history depth and rate limits. Write docs/sources/jibble.md: the entities, the quirks, the tables to land, and whether to hand-write the extractor or use dlt's REST source. Raw responses stay under data/ (git-ignored). Local check: the doc names every table and column to land, with a real example per entity (names replaced). Blocked by t24-jibble-access."
  llm: claude-opus-5-5-high
  status: pending
- id: t26-dbt-spike
  content: "[agent] Spike on a branch: port stg_transactions, stg_transaction_lines, int_signed_lines and fct_sales_lines to a dbt-duckdb project, with sources, one seed, the checks of those models as dbt tests and models.yml as meta; compare the outputs with the current engine on the fixture and the run of 25 Nov; measure the build time, the image size and the CI time; show how the compiler and registry would read dbt's manifest instead of models.yml. Write the result and a recommendation into docs/decisions.md. [owner] Decide go or no-go (D24). Local check: the comparison is equal on all columns. Blocked by t17-cutover-b. Result 31 Dec 2026: done on branch dbt-spike, all 18 models equal on the 15 golden cases and two real runs; numbers in docs/decisions.md, D24. The owner decided go on 31 Dec 2026."
  llm: claude-opus-5-5-high
  status: completed
- id: t27-dbt-migrate
  content: "[agent] If t26 says go: move the warehouse to dbt-duckdb: all models, seeds, sources (the Moka tables of sources.yml), the data checks as generic and singular dbt tests, models.yml as meta read by the registry, and hari-lari-warehouse build running dbt in-process (dbtRunner). History models (the catalogue and stock over time) are built from the dated landing runs, not from dbt snapshot state, so the warehouse stays rebuildable. Local check: the weekly bundle.json on the warehouse is equal to the one before; dbt build passes; CI green. Blocked by t26-dbt-spike. State 31 Dec 2026: done on branch dbt-migrate, the bundles are equal; open: CI, the image and its dry run in the cloud, then the owner merges (a merge to main releases)."
  llm: claude-sonnet-5-5-high
  status: pending
- id: t28-jibble-extract
  content: "[agent] sources/jibble: the extractor chosen in t25 writes landing/jibble/<date>/ (Parquet and the manifest of t10), with retry, a timeout and a check that warns when no entries exist in the last 7 days; the tick runs it daily. Local check: hari-lari-extract-jibble --out data/landing writes a run the manifest schema validates; the tick dry run lists both sources. Blocked by t25-jibble-probe, t16-tick."
  llm: claude-sonnet-5-5-high
  status: pending
- id: t29-jibble-models
  content: "[agent] Jibble models: staging per table, int_shifts (clock-in and clock-out pairs, breaks, shifts across midnight, the business day, open entries), dim_employee with a pseudonymous key, fct_shifts and fct_labour_hourly (labour hours per day and hour), the private seed staff_costs.csv (person key, hourly cost or salary rule, valid_from, as-of join). No employee name in a bundle, an Excel file or the marts unless the owner decides otherwise; staff names join the publish guard's denylist. Local check: data tests pass on the real landing run; the labour hours of one week match Jibble's own timesheet totals for that week. Blocked by t28-jibble-extract, t27-dbt-migrate (or t26 no-go)."
  llm: claude-opus-5-5-high
  status: pending
- id: t30-ops-mart
  content: "[agent] The first cross-source marts: fct_daily_ops (per day: net sales, orders, labour hours, labour cost) and fct_hourly_ops (per day and hour: orders, net sales, staff on shift); metrics labour_hours, labour_cost, labour_cost_pct, sales_per_labour_hour, orders_per_labour_hour; the KPI identity net sales = labour hours x sales per labour hour. The compiler stays one model per query. Local check: identity tests hold on the real run; hari-lari-component run with the new metrics prints plausible numbers checked by hand for one day. Blocked by t29-jibble-models."
  llm: claude-sonnet-5-5-high
  status: pending
- id: t31-staffing-report
  content: "[agent] Components and reports/staffing.yml (absorbs old 10.10): labour cost % and sales per labour hour per week, staff on shift against orders per weekday and hour (heatmaps), calendar events marked; weekly to the owners audience. [owner] Read the first one and say what to keep. Local check: build with --strict, no overflow; the gallery renders the new components. Blocked by t30-ops-mart, t21-channels."
  llm: claude-sonnet-5-5-high
  status: pending
- id: t32-margins
  content: "[agent] Old 10.4, steps pre to f (details in the archived plan, '10.4 Recipe margins'): [owner] share the Excel recipe workbook; read its structure, fix the columns of item_margins.csv and modifier_costs.csv (private config of t11), loaders with validation, int_item_costs (as-of join), cost columns on fct_sales_lines, the metrics cogs_idr, gross_margin_idr, gross_margin_pct and margin_coverage, the identity gross margin = net sales - COGS, reports/margins.yml, and scripts/export_item_margins.py. Always labelled recipe margin, always with coverage. Local check: margins of 5 to 10 items checked by hand against the workbook. Blocked by t11-private-config and the workbook."
  llm: claude-opus-5-5-high
  status: pending
- id: t33-margin-views
  content: "[agent] Old 10.5, 10.6 and 10.7: recipe margin by item, category and group (table and trend, with coverage), discount dependence with the margin given away per code, and the menu engineering matrix (popularity against margin, scatter_quadrant). Local check: build with --strict; numbers of one item checked by hand. Blocked by t32-margins."
  llm: claude-sonnet-5-5-high
  status: pending
- id: t34-expenses-source
  content: "[agent] Old 10.9, first half: the expense tracker's production sheet as the source expenses: read-only extraction of the Expenses tab into landing/expenses/<date>/ (a service account with viewer access to the sheet), config/expense_group.csv mapping expense categories to P&L lines (private), stg_expenses and fct_expenses. [owner] Share the sheet with the service account as viewer. Local check: the monthly totals of fct_expenses equal the sheet's own totals for two months. Blocked by t16-tick and the expense tracker's go-live."
  llm: claude-opus-5-5-high
  status: pending
- id: t35-pnl
  content: "[agent] Old 10.9, second half: fct_daily_pnl (net sales, recipe COGS, labour cost, other expenses), the metrics prime_cost and prime_cost_pct (COGS plus labour over net sales) and profit_estimate, and reports/monthly_pnl.yml to the owners on the 2nd of each month. Labelled an estimate, with the margin coverage. Local check: one month reconciled by hand with the owner. Blocked by t33-margin-views, t34-expenses-source, t30-ops-mart."
  llm: claude-sonnet-5-5-high
  status: pending
- id: t36-frontend-decision
  content: "[owner] Old 12.0: decide whether a frontend is wanted and what it must do, then hosting and sign-in: Telegram Mini App on a Cloud Run service that scales to zero (recommended: sign-in through Telegram, members checked against the group), Cloud Run with Google sign-in, or Cloudflare Workers static assets behind Cloudflare Access (free up to 50 users, data leaves Google Cloud). Report back: the choice. Best after t44-owner-feedback."
  llm: "none (owner only)"
  status: pending
- id: t37-frontend-mvp
  content: "[agent] Old 12.3: a static, mobile-first app in frontend/ (Vite, one chart library chosen in t36) that renders bundle.json: insights first, the pages as stacked cards, web versions of the visual types; a week picker over reports/index.json and a period switch over the periods in the bundle. No metric logic in JavaScript: display strings only, raw values only to draw. Local check: every gallery bundle renders without console errors (headless Playwright, old 12.6). Blocked by t36-frontend-decision, t15-ledger."
  llm: claude-sonnet-5-5-high
  status: pending
- id: t38-frontend-hosting
  content: "[agent] Old 12.4 and 12.6: hosting and sign-in as decided in t36; for the Mini App one Cloud Run service (max one instance) serves the app, checks Telegram's initData signature, checks group membership (cached) and returns bundles from the bucket; the caption gets the link. Tests: unsigned requests and non-members are refused; no bundle or mart enters git. [owner] Open it from the group on the phone. Local check: the tests, and the bill after the first month. Blocked by t37-frontend-mvp."
  llm: claude-opus-5-5-high
  status: pending
- id: t39-publish-decision
  content: "[owner] Old 11.0: decide (a) whether the name Hari Lari stays in code and README (recommended: yes, publish no data), (b) which docs stay public (recommended: README, METRICS.md, docs/components.md, docs/architecture.md, docs/decisions.md and a generic runbook; the plans stay private), (c) rewrite this repository's history once or publish a fresh one (recommended: rewrite once), (d) the owners agree. Report back: the four answers."
  llm: "none (owner only)"
  status: pending
- id: t40-demo-cafe
  content: "[agent] Old 11.3 and 11.4: scripts/make_demo_data.py writes a reproducible fictional café in the landing shape of every source (Moka, and Jibble once it exists) plus config/examples/; tests, gallery, snapshots and README screenshots use it; real names in tests and fixtures (partners, discount codes, a first name) become fictional names of the same shape. Local check: the suite passes on the demo data and fails for the same reasons as before when a rule is broken. Blocked by t39-publish-decision, t11-private-config."
  llm: claude-opus-5-5-high
  status: pending
- id: t41-publish-guard
  content: "[agent] Old 11.5 to 11.7: clean README, METRICS.md and docs of real figures (the worked example recomputed on the demo café); identifiers become settings (.env, neutral .env.example, no default email in deploy/setup.sh); scripts/publish_check.py scans the working tree and all refs for a denylist kept outside git and for patterns (emails, IDR amounts, token shapes, gs:// paths, Moka ids), as a pre-push hook and a CI step, and also covers frontend/. Local check: publish_check.py on the current history lists the known hits; on a clean branch it passes. Blocked by t40-demo-cafe."
  llm: claude-sonnet-5-5-high
  status: pending
- id: t42-history-rewrite
  content: "[agent] Old 11.8 and 11.9: git filter-repo with --invert-paths for files that left git (config CSVs, plan files) and --replace-text with the denylist, across every branch; force-push. [owner] Re-clone everywhere, switch on secret scanning and push protection, read the README as a stranger, get the owners' final OK, make the repository public. Local check: publish_check.py reports zero hits on all refs; the suite passes. Blocked by t41-publish-guard."
  llm: claude-opus-5-5-high
  status: pending
- id: t44-owner-feedback
  content: "[owner] Old 10.0, around 21 Dec after four live Mondays: ask the owners which pages they read, which numbers they acted on, what they missed, their targets, and which insight sentences they trusted or found noisy. Record the answers in this plan and reorder the backlog. Report back: the answers."
  llm: "none (owner only)"
  status: pending
- id: t45-weekly-v2
  content: "[agent] Old 10.1 and 10.2: a first page 'This week' (the top insights across pages, the net sales drivers along the KPI tree, KPI cards against target, later margin and labour cost), the period pages trimmed to what t44 shows is read, the top three insights in the caption; config/targets.csv (private) with target lines on kpi_card and bar_trend and a share-of-target insight rule. Local check: build with --strict; the owners read one in the admin chat first. Blocked by t44-owner-feedback, t11-private-config."
  llm: claude-opus-5-5-high
  status: pending
- id: t47-daily-v2
  content: "[agent] Revise the daily report (t46) once Jibble attendance and item margins are integrated, as t45 does for the weekly report. Add, against the same weekday one week earlier: labour hours, labour cost % and sales per labour hour for the day, staff on shift per hour next to orders per hour in the by-hour section, and the recipe margin of the day (gross margin, margin %, with coverage) with the items that moved it; trim the sections the owner reported not reading. Same comparison rule as t46. Personal data rules of t29 apply: no employee names. Local check: build with --strict; the numbers of one day checked by hand against the Jibble timesheet and the margin workbook; the owners read one in the admin chat first. Blocked by t46-daily-report, t30-ops-mart, t33-margin-views."
  llm: claude-sonnet-5-5-high
  status: pending
- id: period-reports
  content: "[agent] The daily, weekly and monthly reports, each for one reading time (docs/architecture.md, Reports). Built 30 Dec 2026 on branch report-revamp; the merge releases it: the daily on one phone page with a verdict, the weekly new on three phone pages, the monthly new as a PDF of five A4 pages on the 1st at 04:00; the category groups in all three; sections without data left out, only the Google rating kept (config/google_rating.csv, optional). Before the release: [owner] confirm the groups of the new categories and upload config/category_group.csv to the live config."
  llm: claude-opus-5-6-high
  status: in_progress
isProject: false
---

# Hari Lari analytics platform

The go-live plan ([archived](archive/hari_lari_analytics_go-live_47a99005.plan.md)) built the extraction, a reporting framework and the live weekly report, and closed after phase 9.8 on 26 Nov 2026. This plan turns that repository into a small modular BI platform: clear module boundaries, a stored warehouse between the data and the reports, delivery through audiences instead of hard-wired channels, and new sources: Jibble attendance first, then margins and expenses. The hard constraint is cost: under 10 EUR a month, and the expected cost is under 1 EUR.

Phases A to C restructure; each ends with outputs identical to before (A) or with one visible payoff (B: daily data and a daily stock alert; C: a new audience or channel is config). Phase D is the test of the structure: a second source has to fit without touching the report engine. E adds the money, F the frontend, G the publishing.

Critical path: t1 Monday → t5 → t6 → t7 → t8 → t9 → t10 → t12 → t13 → t14 → t15 → t16 → t17 → t26 → t27 → t28 → t29 → t30 → t31. The owner tasks marked "can be done at any time" (t24) run in parallel.

```mermaid
graph TD
  P0["Phase 0: close out, safety, architecture doc"] --> PA["Phase A: module boundaries, same outputs"]
  PA --> PB["Phase B: daily tick, warehouse, run ledger"]
  PB --> PC["Phase C: audiences and channels"]
  PB --> PD["Phase D: Jibble and dbt-duckdb"]
  PC --> PD2["staffing report"]
  PD --> PD2
  PB --> PE["Phase E: margins, expenses, prime cost"]
  PD --> PE
  PB --> PF["Phase F: frontend over bundles"]
  PA --> PG["Phase G: publishing"]
  PC --> DR["Daily report (t46), revised after Jibble and margins (t47)"]
  PB --> BL["Backlog: weekly v2, targets"]
```

## Rules for this plan

- **No release between Saturday 18:00 and Monday 05:00 WITA**, and every release goes through the cloud dry run (7A.8). After phase B every day is a run day, so the rule becomes: release Tuesday to Thursday, and watch the next tick (phase B itself is released on Friday 27 Nov, see the exception below).
- **Exception for phase B (decided 27 Nov 2026, a Friday): one release of everything up to t18, and Monday 30 Nov is the live test of it all.** The owner works through t11 to t18 with the agents today, 27 Nov, and releases the result once, before the freeze starts on Saturday 18:00 WITA. The Docker image promoted for it (Artifact Registry, the Cloud Run job on Google Cloud) contains phase 0 (t1 to t4, done), phase A (t5 to t9, already live as `bd35ece9d9f7`) and phase B (t10 to t18): config from the bucket, landing, warehouse, reports reading the warehouse, ledger, `hari-lari-tick`, runbook and cost hygiene. Cloud Scheduler then runs `hari-lari-tick` on that image instead of `hari-lari-report-weekly`; the daily ticks of Saturday 28 and Sunday 29 Nov (no report due) are the first signals, and **Monday 30 Nov, 04:00 WITA, is the first live run of phases 0, A and B together**, with the owner reading the report at 04:10 (t1's routine, t9's bundle compare, t17's confirmation). This departs deliberately from "release Tuesday to Thursday". Only one part of t18 cannot be done today: reading the bill after the first month on the tick (about 1 Jan 2027); it is a dated follow-up in 'Cost budget', not a reason to hold the release. The fallback if t17 is not verified, with the promoted image tag recorded in it, by Saturday 18:00: keep `hari-lari-report-weekly` as the Monday job on the last image, leave the tick unscheduled (or `--dry-run` only), and release phase B Tuesday to Thursday as the rule says.
- **Statuses stay one line.** What was done, measured and found goes into the pull request description and the commit messages, not into this file.
- **Each phase ends with a check on real data**, named in its last todo.

## What was found before planning (26 Nov 2026)

- **The report run owns the pipeline.** `run_report_job` in `reporting/delivery.py` extracts, builds the models, checks, renders, stores, uploads to Drive, sends to Telegram and writes the marker. Each scheduler job runs `run --report <id>` with its own full Moka pull; only `run --scheduled` (the release dry run) shares one extraction. Data freshness is tied to the report schedule, and a second source has nowhere to plug in.
- **No warehouse, only "the latest run".** `open_run()` loads the newest extraction folder and rebuilds all 16 models in memory. The single-source assumption sits in the names (`raw_<table>`, `sources.yml` is the Moka table list, `load_run` lives in the legacy `load_api.py`). Catalogue and stock snapshots exist in the dated `raw/` folders but are not modelled as history.
- **`reporting/` holds 14,300 of 17,200 Python lines** and contains transformation, the semantic layer, the query engine, presentation, report definitions, outputs and orchestration.
- **The pandas pipeline is still load-bearing** (about 1,200 lines in `load.py`, `load_api.py`, `clean.py`, `dimensions.py`, `periods.py`, `metrics.py`, `report_excel.py`): the cleaning rules exist twice, and the new core imports the old modules.
- **Channels are written into the report schema** (`deliver: { telegram, drive }`), ops alerts share the delivery path, and the expense tracker has its own Telegram client.
- **Drive is a publishing sink, not the archive.** Cloud Storage is the archive. Drive depends on a personal Gmail OAuth refresh token, the most fragile credential.
- **What happened in a run is scattered** over sent-markers, output folders, JSON logs and Cloud Run executions.
- **Proportion:** the framework is complete for sales views (new components took 2 to 4 minutes in YAML in 9.1). The next value is new data, so the restructure is sized to make new sources cheap.
- **Cloud Scheduler:** 3 free jobs per billing account. The expense tracker already uses one (`expense-bot-tick`), the weekly report one more. One job per report would exceed the free jobs with the stock alert and a daily flash.
- **Jibble:** an organisation owner creates API credentials (client id and secret, OAuth client credentials at `identity.prod.jibble.io`); the REST API at `workspace.prod.jibble.io/v1/` serves `People` and `TimeEntries` with OData filters. API credentials need the paid Growth plan (the free plan shows "Upgrade for more", 30 Nov 2026), so t24 and t25 are optional until the owners decide whether to pay. A free fallback is a CSV or Excel export from Jibble's Timesheets page, read by a file-based extractor.

## Decisions (26 Nov 2026)

- **D20. Break off.** The go-live plan closes after 9.8 and is archived; its open items are carried over (table below).
- **D21. dbt-core with dbt-duckdb for the warehouse, adopted when the second source lands** (spike t26, go or no-go D24). The semantic layer, the KPI tree, the compiler, transforms, insights and the presentation stay our own: that is the part no tool does better for this café. D8 rejected dbt for cost; dbt-core is free and runs in-process, so the trade-off is one dependency against snapshots of history, sources and freshness, multi-source staging, lineage, and a manifest that Lightdash, Evidence and MetricFlow read.
- **D22. One daily tick.** One Cloud Scheduler job starts one Cloud Run job a day: extract the sources that are due, build the warehouse, then run the reports that are due. A report's `schedule` says on which days it is due, the tick says when.
- **D23. Jibble is the first new source**, because it unlocks labour cost % and sales per labour hour, which no Moka data can. Replaced on 31 Dec 2026 by D37: Google Business Profile first (t48 to t50), then the dbt spike (t26), Jibble later.
- **D25 (27 Nov 2026, t3). Insight rules, facets and the semantic manifest belong to `presentation`**, not `analysis`, where each would import upwards. All decisions are now in [docs/decisions.md](decisions.md).
- **Principles:** the warehouse holds nothing that cannot be rebuilt from landing and config; `distribution` and `sources` import only `core`; reports name audiences, never channels; a frontend renders bundles and never computes a metric.

## Target architecture

### Modules

Each module may import only the modules above it in this list; `sources` and `distribution` import only `core`; `orchestration` is the one module that wires everything. Every module is either an **engine** (Python, changes rarely) or holds **content** (SQL, YAML, CSV, changes weekly).

| Module | Responsibility | Content it reads |
| --- | --- | --- |
| `core` | settings (`project.yml`), secrets, storage (local or `gs://`), logging, clock | `project.yml` |
| `sources/<name>` | one extractor per source system, writes `landing/<source>/<date>/` and nothing else | |
| `warehouse` | staging per source, history models, marts, seeds, data tests; dbt-duckdb from t27 | SQL models, `sources.yml`, `models.yml`, config CSVs |
| `semantic` | metrics, dimensions, KPI tree, model metadata, semantic manifest | `metrics.yml`, `dimensions.yml`, `kpi_tree.yml` |
| `analysis` | query compiler, windows, transforms, decompose, `@query` sources | |
| `presentation` | components, facets, insight rules (D25), visuals, layouts, formats, report engine and renderers (PDF, PNG, XLSX, text, bundle), semantic manifest | `components/*.yml`, `reports/*.yml`, `insights.yml` |
| `orchestration` | the daily tick, due rules, run ledger, idempotency, ops alerts, CLIs that run things | |
| `distribution` | channels (Telegram, later email) and publishing sinks (Drive) behind one message type | audiences in `project.yml` |
| `frontend/` | static app over `bundle.json` and `reports/index.json` | |

### Storage layout (one bucket, `gs://hari-lari-data`)

```text
landing/<source>/<date>/      Parquet tables, manifest.json, raw JSON (deleted after 90 days)
warehouse/<date>/             warehouse.duckdb, marts/<model>.parquet
warehouse/latest.json         the newest good build
reports/<report>/<anchor>/    PDF, PNG, XLSX, text, bundle.json
reports/index.json            every report and anchor, for the frontend
runs/<date>/<run>-<step>.json the run ledger
config/                       private business config (aliases, groups, margins, targets, staff costs)
```

### A day

At 04:00 WITA, with a retry tick at 06:00 (D27), Cloud Scheduler starts the job. It extracts each source that is due into `landing/`, builds the warehouse and runs the data tests, writes the marts, runs every report whose schedule is due today and whose sources succeeded, publishes through the audiences, and writes a ledger record per step. A failed source alerts the admin; reports that do not need it still run; a report still not sent after the last tick is announced to its chats and sent by hand (D30). The details are in [architecture.md](architecture.md).

### End-state warehouse

- **Dimensions:** `dim_date` (trading days, holidays, closures), `dim_item` with its history from the daily catalogue snapshots (renames and Moka's reuse of category ids handled properly), `dim_category` and groups, `dim_employee` (pseudonymous), `dim_supplier`, `dim_expense_category`.
- **Facts:** `fct_sales_lines`, `fct_orders`, `fct_stock_daily`, `fct_shifts`, `fct_labour_hourly`, `fct_expenses`, item costs as of each sale.
- **Cross-source marts:** `fct_daily_ops`, `fct_hourly_ops`, `fct_daily_pnl`. Here the café's key numbers appear: labour cost % of sales, sales per labour hour, staffing against demand by hour, prime cost % of sales, and a monthly profit estimate.

## Cost budget

Approximate list prices; t18 replaces the estimate with the real bill, read after the first month on the daily tick (about 1 Jan 2027).

| Item | Per month | Note |
| --- | --- | --- |
| Cloud Run job, one tick a day, about 3 to 5 min | 0 | inside the free tier |
| Cloud Run service for the frontend (phase F) | 0 | scales to zero |
| Cloud Storage, `asia-southeast2` | under 0.20 EUR | the free 5 GB is only in US regions; a few GB a year |
| Secret Manager | about 0.4 EUR | 13 secrets; 6 active versions free per billing account, then 0.06 USD each; enabled and disabled versions both count, only destroyed ones are free (t18, 27 Nov) |
| Artifact Registry | about 0.45 EUR | 5.5 GB on 27 Nov, 0.5 GB free, 0.10 USD per GB; the policy keeps 20 versions (t18, 27 Nov) |
| Cloud Scheduler | 0 | 2 of the 3 free jobs (the tick and the expense tracker's) |
| GitHub Actions, Cloudflare | 0 | inside the free tiers |
| **Total** | **about 1 EUR** | the 5 USD budget alert stays |

## Carried over from the go-live plan

| Old | New | Note |
| --- | --- | --- |
| 6.5 first live Monday | t1-monday | |
| 6.6 runbook | t17-cutover-b | rewritten for the tick |
| 6.7 remove the CSV source | t6-retire-pandas | together with the whole pandas pipeline |
| 10.0 owner feedback | t44-owner-feedback | |
| 10.1, 10.2 weekly v2, targets | t45-weekly-v2 | |
| 10.4 to 10.7 margins | t32-margins, t33-margin-views | |
| 10.9 expenses and profit | t34-expenses-source, t35-pnl | |
| 10.10 staffing | t31-staffing-report | now with Jibble labour hours |
| 10.17 daily flash | t46-daily-report, t47-daily-v2 | replaces the former t43-daily-flash |
| 11.0 to 11.9 publishing | t2, t11, t39 to t42 | 11.1 is urgent (t2), 11.2 moves into phase B (t11) |
| 12.0 to 12.6 frontend | t13 (marts), t15 (index), t36 to t38 | 12.5 interactive queries stays optional, below |

## Backlog (unscheduled; t44 reorders it)

- **10.3** Unpriced add-ons from line notes (`config/note_addons.csv`), to see whether the new modifiers stopped it.
- **10.8** Payment mix with estimated card fees (`config/payment_fees.csv`).
- **10.11** Refund and void log.
- **10.12** Penetration and category AOV trend per category.
- **10.13** Basket size distribution and its trend.
- **10.14** Item Pareto (ABC).
- **10.15** New, rising and fading items.
- **10.16** Category hygiene as a data note.
- **10.18** BigQuery and Looker Studio over the marts: only if the owners want self-service, compared with the frontend first.
- **10.19** Stock alert as an order list per supplier (after t19).
- **12.5** Interactive queries on the frontend through the same compiler over the marts, only if the bundles are not enough.
- **Shared Telegram client** with the expense tracker, if both keep growing.

## Risks

- **The restructure breaks the Monday report:** phase A changes no output and is checked by identical bundles and pixel-identical pages (t6, t7); B and C release midweek after a dry run and a run to the admin chat (t17). Phase B is the exception (27 Nov 2026): t11 to t18 are released together on a Friday, in one image with phases 0, A and B, so that Monday 30 Nov is a live test of all of it; the cloud dry run, the admin-chat tick and the rollback command are the safety net, and if they are not clean by Saturday 18:00 the old weekly job stays (see 'Rules for this plan').
- **The refactor grows without paying off:** every phase after A ends with one visible payoff; phase D measures whether a new source fits without touching the report engine.
- **dbt adds more weight than it saves:** the spike (t26) is a go or no-go with measured build time, image size and CI time.
- **Labour data is personal:** pseudonymous keys, no names in bundles, Excel or marts unless the owner decides, staff costs only in private config (t29).
- **A source fails silently:** the ledger records every step, a stale-source alert fires when the newest record is more than 2 days old, the next tick announces a day on which no tick ran (t22), and reports that need a failed source are not sent.
- **Margins or profit read as exact:** labelled recipe margin and estimate, always with coverage (t32, t35).
- **Business data leaks once public:** private config (t11), publish guard on every push (t41), history rewritten once and checked on all refs (t42).

## Models per task

- **claude-opus-5-5-high:** design notes, data logic with traps (shifts, as-of joins), parity and golden files, security-relevant work.
- **claude-sonnet-5-5-high:** standard implementation with tests.
- **gpt-5.6-terra-medium:** small, well-specified changes.
- **gpt-5.4-nano-medium:** mechanical edits, docs and housekeeping.
- **Owner:** anything that needs a login, a decision or a phone.
