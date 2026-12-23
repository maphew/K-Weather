# K-Weather

K-Weather will collect long-term weather observations for Riverdale,
Whitehorse, and expose them in a filterable dashboard for family use.

This public repository contains application code only. Household station data,
account identifiers, credentials, and precise location details remain private.

The imported first step downloads Environment and Climate Change Canada daily
observations from 2020 through the current year, preferring the Riverdale
station when it has real observations and otherwise using Whitehorse Airport.

## Run the importer

With [uv](https://docs.astral.sh/uv/):

```bash
uv run get_yukon_weather.py
```

The importer writes normalized observations to
`yukon_weather/k-weather.sqlite3`. It also keeps CSV exports under
`yukon_weather/` for local inspection. The database and exports are private
runtime data and intentionally ignored by Git.

Run the focused persistence tests with:

```bash
uv run --with flask --with pandas --with requests python -m unittest -v
```

## Run the dashboard

After importing observations, start the local dashboard on port 8080:

```bash
uv run app.py
```

Set `K_WEATHER_DB` to use a database outside the default
`yukon_weather/k-weather.sqlite3` path. The dashboard opens SQLite in read-only
mode and supports linkable date, station, and metric filters.

The deployed app requires `K_WEATHER_USERNAME`, `K_WEATHER_PASSWORD`, and a
separate `K_WEATHER_SECRET_KEY` for signed sessions; it returns an error rather
than opening the dashboard when they are absent. Visitors use the normal mobile-
friendly `/login` form rather than a browser-native authentication popup.
`POST /refresh` accepts only the signed, short-lived GitHub Actions OIDC token
from this repository's refresh workflow. An optional local
`K_WEATHER_REFRESH_TOKEN` can be used for manual testing but is not needed in
production. See `.env.example` for variable names—never commit real values.

The refresh workflow runs at minute 17 every six hours. It downloads only the
current year (plus the previous year during January), safely upserts repeated
observations, and wakes the Sprite through its public URL. The dashboard itself
remains protected by application authentication.

After a successful refresh, the workflow invokes a separate encrypted backup.
`backup.py` uses SQLite's online backup API, sends only Restic-encrypted data to
a private Google Drive folder through rclone, applies long-term retention,
checks the repository, restores the latest snapshot, and verifies its SQLite
integrity, observation count, and newest timestamp. OAuth configuration and the
Restic password live only in private mode-0600 Sprite files. The remote must
use a project-owned Google OAuth client because rclone's shared client was
retired during 2026. See ADR 0010.

When `MYACURITE_EMAIL` and `MYACURITE_PASSWORD` are set in private environment
configuration, the same refresh also captures the
latest AcuRite Iris snapshot. The account ID and precise location returned by
MyAcuRite are never stored. The household station appears as a neighbourhood-
scale Riverdale source in the dashboard. See ADR 0006.

Each refresh also fetches the current and prior two days of five-minute cloud
summaries for every household sensor. The 48-hour overlap repairs late uploads
and retries idempotently, while account-linked summary paths remain in memory
only. See ADR 0011.

The current-conditions section shows the latest instrument readings from the
Iris and every linked auxiliary sensor, including temperature, humidity, dew
point, pressure, wind, feels-like temperature, and rainfall when available.
Historical filters and charts remain below it. See ADR 0007.

The historical range applies to every selected source. Synchronized From/To
sliders support quick exploration while editable date fields retain precise,
linkable dates and work without JavaScript. See ADR 0008.

Do not paste MyAcuRite credentials or account-linked IDs into chat, Git, logs,
or issue trackers. The application privately discovers the account and hub IDs
after login and retains them only in memory. Omitting both variables safely
disables this source; a partial configuration is an error.

The private API returns only current values. Manually export the rolling 31-day
CSV before older readings expire, keep it out of Git, and provide it privately
before implementing the historical importer against its real schema.

Import an emailed export only from ignored private storage:

```bash
python import_myacurite_csv.py private-export.csv \
  --database yukon_weather/k-weather.sqlite3
```

The importer retains full five-minute history, is idempotent, and requires the
auxiliary sensors to already exist from a successful cloud refresh. Charts
bound rendered points without deleting full-resolution observations. See ADR
0009.

Production runs at <https://k-weather-m4xy.sprites.app>. Authorized household
members need the separately shared dashboard username and password.

Read `current.md` first when resuming development. See `AGENTS.md` for source
details and project conventions, and `ADR/` for durable decision history.
