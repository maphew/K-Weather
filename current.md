# Current development state

Last updated: 2026-12-26

## Outcome

K-Weather is intended to retain Riverdale/Whitehorse weather observations and
serve an authenticated, filterable household dashboard available at any time.
Data gathering must run every six hours.

## Completed

- Imported the original Claude handoff and renamed the project K-Weather.
- Corrected the ECCC daily downloader to ignore blank inactive-station rows,
  use the current year dynamically, and prefer Riverdale only when it has
  actual observations.
- Verified the downloader against ECCC: 2,401 valid daily observations from
  2020-01-01 through 2026-08-11, all currently sourced from station 50842
  (`WHITEHORSE A`). Riverdale 1618 and legacy airport 1617 returned no actual
  observations for 2020–2026.
- Chose SQLite and Sprites.dev as the initial application and hosting direction;
  see `ADR/` for rationale.
- Established a public-code/private-operations boundary: account-linked IDs,
  credentials, raw household data, and street-level location stay out of Git.
- Added normalized SQLite stations, observations, and ingestion-run tables.
  ECCC imports upsert on source/station/date/interval/metric, preserve quality
  flags, skip missing measurements, and record completed or failed runs.
- Integrated SQLite persistence into the historical downloader while retaining
  private CSV output for local inspection.
- Added four focused tests for duplicate refreshes, blank placeholder days,
  failed ingestion metadata, and Riverdale-to-airport fallback.
- Added a responsive, read-only Flask dashboard with server-rendered SVG charts
  and linkable date-range, station, and metric filters. The default view shows
  the latest year of high, low, and mean temperature.
- Added dashboard tests for empty, single-series, multiple-metric, and precise
  location privacy states. See ADR 0004 for the rendering decision.
- Added a mobile-friendly login form with secret-configured signed session
  cookies and security headers that prevent caching, framing, and referrer
  leakage. Browser-native Basic Auth remains available only as a compatibility
  path for scripted checks.
- Added an incremental single-writer refresh endpoint. It downloads only the
  current ECCC year (plus the previous year in January), records batch status,
  rejects overlapping requests, and shows only a generic failure notice.
- Added GitHub Actions scheduling at minute 17 every six hours. It authenticates
  with a short-lived GitHub OIDC token bound to this repository and workflow;
  no long-lived scheduler secret exists. See ADR 0005.
- Deployed production to Sprites.dev with one Gunicorn worker, persistent
  SQLite storage, a restart-on-wake Sprite Service, and app authentication.
- Replaced browser-native authentication prompts with a mobile-friendly sign-in
  form after Android Firefox and Chrome repeatedly rejected the popup flow.
- Rotated the dashboard password again and added a separate signed-session key.
- Made username matching case-insensitive, trimmed accidental copy whitespace,
  disabled mobile autocapitalization/correction, and rotated to an alphanumeric-
  only password after a second Android login report.
- Created Sprite checkpoint `v4` after the Android login hardening.
- Added a privacy-preserving MyAcuRite cloud client for the AcuRite Iris. It
  signs in with private environment configuration, retries one expired session,
  normalizes the latest sensor snapshot, discards precise location metadata,
  and emits only sanitized errors. See ADR 0006.
- Integrated optional household capture into the existing protected six-hour
  refresh and normalized SQLite store. Snapshot check-in timestamps make
  retries idempotent, and the household station and metrics now work with the
  dashboard's date, station, and metric filters.
- Updated chart queries for sub-daily timestamps and inclusive end dates.
- Verified the private API against the household account without retaining raw
  responses: automatic discovery found one hub and the Iris returned nine
  usable readings in the expected metric units. The hardware Device ID is not
  needed and was removed from configuration.
- Deployed the integration and private credentials to the Sprite, completed a
  protected production refresh, and verified nine recent AcuRite observations
  and the authenticated household dashboard without exposing coordinates.
- Created Sprite checkpoint `v5` after production verification.
- Added an at-a-glance current-conditions section matching MyAcuRite's
  instrument-generated statistics without copying its design. It covers all
  Iris readings and both linked auxiliary sensors, formats wind bearing as a
  compass direction, and retains the historical filters below. See ADR 0007.
- Expanded six-hour ingestion from the Iris alone to every linked household
  sensor while continuing to discard upstream IDs and exact location fields.
- Deployed and verified three production current-condition cards with 17 total
  readings. Desktop and 390 px browser checks found no clipped values or
  horizontal overflow. The dashboard flags the Iris as stale because MyAcuRite
  reports an older check-in than the two current auxiliary sensors.
- Added a tooltip to the stale indicator explaining that it means MyAcuRite has
  not reported a new reading for more than 12 hours.
- Added synchronized From/To sliders for the historical range while preserving
  editable dates and no-JavaScript GET behavior. The shared range applies to
  every selected source; AcuRite temperature is now in the default history and
  sparse household samples render as visible points. See ADR 0008.
- Deployed and browser-tested bidirectional slider/date synchronization at
  desktop and 390 px widths. Both ECCC and AcuRite charts responded to one
  submitted range; inspected controls had no clipping or horizontal overflow.
- Combined default ECCC and AcuRite temperatures into one comparison chart;
  previously AcuRite was technically present but isolated in a fourth graph
  below the ECCC charts and therefore easy to miss.
- Production verification confirmed the single default comparison chart has
  three ECCC series and three AcuRite series, with sparse household readings
  shown as distinct markers and source names visible in the legend.
- Submitted one MyAcuRite CSV export for the full available 2026-07-14 through
  2026-08-13 window to the account's existing notification contact. The export
  API accepted the request with HTTP `201`; K-Weather awaits the emailed file.
- Received one private export containing all three household devices: 16,967
  rows and 98,095 populated observations from 2026-07-14 through 2026-08-13.
  Added and dry-ran an idempotent full-resolution importer; chart rendering is
  capped at 500 points per series without discarding stored data. See ADR 0009.
- Imported the full private export into production and verified all three
  station histories. Re-importing left the unique five-minute count at 98,095
  with no failed runs. The default now opens to the available 31-day household
  window while the range controls can still expand to the full ECCC archive.
- Added encrypted, versioned off-site backups to a private Google Drive folder.
  Each six-hour workflow now follows a successful refresh with a consistent
  SQLite snapshot, Restic encryption and retention, repository check, test
  restore, integrity check, and observation count/freshness comparison. See
  ADR 0010. OAuth and encryption secrets remain in mode-0600 private files.
- Added ongoing MyAcuRite five-minute cloud capture. Each six-hour refresh now
  fetches the dashboard day plus the prior two days for all three sensors and
  idempotently upserts the normalized summaries. Account-linked summary paths
  exist only in process memory. See ADR 0011.
- Recovered encrypted backups after an interrupted Restic operation left a
  stale repository lock. Added automatic stale-lock cleanup and grouped
  retention by host and tag so temporary snapshot paths do not preserve retry
  duplicates. Pruned 36 duplicate snapshots, then checked and restored the
  latest repository snapshot successfully.
- Replaced Sprite-side `rclone` Google Drive OAuth backups with local PC pull
  backups into the existing desktop-synced Restic repository (ADR 0012;
  supersedes ADR 0010). Retired `POST /backup` from `app.py` and updated
  `.github/workflows/refresh.yml` to be refresh-only with a fresh OIDC token
  minted on each retry attempt.
- Rewrote `backup.py` to be stdlib-only and cross-platform: `pull` streams a
  consistent gzipped SQLite snapshot over `sprite exec` with SHA-256 checksum
  and fingerprint verification into Restic (fast `forget`, no `--prune` or
  restore), while `maintain` runs `forget --prune`, `check`, and full restore
  verification. Scheduled both via Windows Task Scheduler (6-hour `pull` and
  weekly Sunday 04:00 `maintain`), keeping all real paths and the Restic
  password in private config under `~/.config/k-weather/`.

Generated CSV files under `yukon_weather/` are local verification output and
are intentionally ignored by Git. The private SQLite database is ignored too.
Production credentials live only in the ignored local `.env` and Sprite service
environment. Never copy their values into this file, Git, logs, or issues.

The sanitized history is published in the public `maphew/K-Weather` GitHub
repository. The imported private handoff history was intentionally excluded.

## Next job

Monitor scheduled `K-Weather Backup` (every 6h) and `K-Weather Backup Maintain`
(weekly) logs under `~/.config/k-weather/backup.log`. Decide whether to remove
the leftover `/home/sprite/k-weather/yukon_weather/k-weather.sqlite3.corrupt-2026-10-05`
file (83 MB) on the Sprite. After enough new history accumulates, consider
household-vs-ECCC calibration comparisons.

## Production

- URL: `https://k-weather-m4xy.sprites.app`
- Sprite: organization `matt-wilkie`, Sprite `k-weather`
- Service: `dashboard`, one Gunicorn worker on port 8080
- Database: `/home/sprite/k-weather/yukon_weather/k-weather.sqlite3`
- Schedule: `.github/workflows/refresh.yml`, `17 */6 * * *`
- Checkpoint: `v14` (`refresh-only CI and local-pull backups`; pre-deploy: `v13`)

For a code update: push `main`, run `sprite exec -- bash -lc 'cd
/home/sprite/k-weather && git pull --ff-only && .venv/bin/pip install -r
requirements.txt'`, then restart the `dashboard` Sprite Service. Preserve the
database and service environment.

## Verification

- `python -m unittest -v`: 45 tests passed, including MyAcuRite login/session
  retry, schema validation, null readings, timestamp/unit normalization,
  privacy-safe failures, idempotent snapshots, sub-daily dashboard filtering,
  form login sessions, OIDC claims, refresh failure recording, and concurrency.
- Ruff lint and formatting checks passed for all tracked Python.
- Live ECCC import: 2,401 daily rows became 14,066 normalized observations
  spanning 2020-01-01 through 2026-08-11.
- Reimporting all 2,401 rows left the observation count at 14,066, confirming
  idempotency on real data.
- Browser exercise on real data: default view rendered three charts; submitting
  a mean-temperature/date filter produced one chart and preserved all filters
  in the URL. The inspected desktop screenshot had no clipping or layout defects.
- Production redirects unauthenticated dashboard visits to `/login`; a random
  refresh bearer token returns `401`.
- GitHub Actions workflow runs `31664609923`, `31664825519`, and `31667596567`
  obtained OIDC tokens and completed protected production refreshes
  successfully, including after the mobile login deployment.
- Production SQLite remained at 14,066 unique observations and recorded one
  completed refresh per workflow run. The authenticated 390 px browser check
  rendered three charts with no horizontal overflow.
- A second 390 px production browser check exercised the normal login form with
  the final rotated credentials, loaded all three charts, and verified that the
  resulting session cookie is both `Secure` and `HttpOnly`.
- The exact final credential artifact was parsed and submitted to the production
  form: login returned `302` to the dashboard and the resulting session loaded
  the dashboard with HTTP `200`.
- Live MyAcuRite verification discovered one hub and selected the Iris
  (`5in1WS`) from three devices. It returned nine usable readings: temperature,
  humidity, wind speed/direction/average, feels-like temperature, dew point,
  pressure, and rainfall, in the expected Canadian units.
- GitHub Actions workflow run `31723254276` completed the first protected
  production AcuRite refresh successfully. Production stored exactly nine
  household observations with no external ID or coordinates; an authenticated
  dashboard request rendered the AcuRite temperature chart and safe Riverdale
  station label.
- Workflow run `31724056172` captured all three household devices. Production
  now exposes nine Iris readings plus four readings from each auxiliary sensor.
  Automated DOM checks confirmed three cards, 17 values, no coordinates or
  account-linked station metadata, and no horizontal overflow at desktop or
  390 px widths. Inspected screenshots confirmed all values are readable.
- The private CSV import retained 16,967 five-minute station timestamps and
  98,095 normalized observations across three household stations from
  2026-07-14 through 2026-08-13. A second import left that unique count
  unchanged. The authenticated default chart loads in about 0.55 seconds,
  displays the full AcuRite counts, and has no horizontal overflow.
- A synthetic Restic repository completed snapshot, retention/prune, repository
  check, restore, SQLite integrity, row-count, and newest-timestamp validation.
  Production now has three encrypted Google Drive recovery points. GitHub
  Actions workflow run `31752270428` completed refresh, backup, repository
  check, restore, and database validation in 1m19s through the production HTTP
  endpoints. Unauthorized backup requests return `401`.
- Live read-only MyAcuRite validation fetched 959 recent station timestamps and
  4,016 normalized observations across three devices from nine five-minute
  files, spanning 2026-08-11 through 2026-08-13. The application did not persist
  any private URL or upstream identifier.
- Production workflow run `31752814264` completed refresh and verified backup in
  58 seconds. It increased retained five-minute observations from 98,095 to
  99,558, reached 2026-08-13T23:10:00Z, left all household external IDs null and
  all ingestion runs successful, and created the fourth encrypted snapshot.
- Production recovery on 2026-08-24 removed a stale Restic lock, applied the
  intended retention policy across one host/tag group, reduced 61 snapshots to
  25, and completed `restic check` with no errors. A restore of the latest
  snapshot matched the live database integrity, observation count, and newest
  timestamp. The focused backup tests pass; Ruff checks pass; the full
  46-test suite has one unrelated date-sensitive dashboard fixture
  failure.
- Diagnosed the 2026-10-04..06 CI failure streak: the hibernated Sprite
  stopped waking on request (HTTP 502 HTML error pages, curl exit 22), so the
  refresh trigger failed; today's Fly.io Machines API wake workaround
  (7fc07aa) was unworkable because the repo had no `FLY_API_TOKEN` secret
  and the Sprites-managed app is not visible to the household Fly account
  (404 app not found). Reverted 7fc07aa (3e360fe) to the credential-free
  /health wake poll. Workflow run 37395716364 then completed refresh and
  backup successfully in 4m41s; the Sprite currently answers /health 200.
- 2026-12-26 backup migration verification:
  - Diagnosed the Dec 20..26 CI failure streak: `/refresh` succeeded on every
    run (live DB healthy at 164 MB, 658,331 observations through
    `2026-12-27T05:45:02+00:00`), while `/backup` returned immediate HTTP 502
    because rclone had an empty Google Drive OAuth token. Earlier failures
    timed out at 300s because `unlock`, `backup`, `forget --prune`, `check`,
    and full restore ran synchronously in one HTTP request.
  - Windows unit tests (`test_backup.py`, `test_auth.py`, `test_refresh.py`,
    `test_weather_store.py`, `test_myacurite.py`, `test_myacurite_csv.py`): 33
    passed. Plain system Python stdlib-only `test_backup.py`: 8 passed.
  - Decrypted all 56 existing Restic snapshots (2026-08-13 through 2026-12-19)
    in the desktop-synced repository with the Sprite's password file.
  - Live `backup.py pull --verify` completed in 45s:
    `ok pull observations=658331 latest=2026-12-27T05:45:02+00:00` (SHA-256,
    `restic check`, restore, `PRAGMA integrity_check`, and fingerprint match).
  - Registered Windows Task Scheduler jobs `K-Weather Backup` (`PT6H`) and
    `K-Weather Backup Maintain` (weekly Sunday 04:00) using `pythonw.exe`.
  - Leftover file observed on Sprite (untouched):
    `/home/sprite/k-weather/yukon_weather/k-weather.sqlite3.corrupt-2026-10-05`
    (83 MB); its recovery note from 2026-10-05 is preserved in the Sprite
    checkout's stash (`sprite-2026-10-05-recovery-note`).
  - Deployed commit `5796873` to Sprite `k-weather` (checkpoints `v13`
    pre-deploy, `v14` post-deploy). Full Linux `.venv` test suite: 47 of 48
    passed (single failure is the pre-existing date-sensitive
    `test_current_conditions_show_all_household_sensors_and_wind_direction`
    fixture). Restarted `dashboard`; verified `GET /health` returned `200` and
    `POST /backup` returned `404`.
  - GitHub Actions `workflow_dispatch` run `52068614385` (`refresh.yml` on
    `main`) completed green in 47s:
    `{"observations":17,"rows":17,"stations":7,"status":"completed"}`.

## Session rule

Update this file before ending any development session when the completed work,
test evidence, blocker, or immediate next job has changed. Record durable
architectural decisions separately in `ADR/` and link them here when relevant.
