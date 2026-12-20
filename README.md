# Market Mirror — backend

Educational buy-a-home versus rent-and-invest simulator (CSC 687 capstone). This repository holds the private API, the administrator site and the data and model jobs. The public website is the separate `frontend` repository.

Built with Python and FastAPI, MySQL 8.4 through SQLAlchemy Core, PyTorch (one LSTM with five outputs) and reportlab for PDF reports. No market data is included; the server downloads it from the public sources below.

## What it does

- **Public API** for the Compare page: filled-in values, the cash check, the comparison, the PDF report, the survey answer, problem reports and the status page.
- **Administrator site** (`/admin`, private server only; sign in with the password, then an authenticator or recovery code): the nine windows of Figure 22: Dashboard, Data updates, Held revisions, Models, Tests and logs, Alerts, Settings, Accounts, and Backup and restore.
- **Monthly worker**: downloads new data, prepares it, and trains a new candidate model only when the data changed. A candidate is used only after an administrator tests and approves it.

## Data sources (Table 15)

Zillow home values (lower, middle and upper price levels) and rent; Freddie Mac 30- and 15-year mortgage rates and BLS CPI through FRED; Robert Shiller's stock returns; FHFA house price index for earlier home values. Missing months are filled only by the three report methods, and every value is labeled Historical, Estimated or Forecast:

1. linear interpolation up to the gap limit set in Admin → Settings;
2. the FHFA index scaled to Zillow dollars for earlier home values;
3. rent from the average rent-to-home-value ratio for earlier rent.

## Forecast acceptance (Table 10)

A series uses the LSTM only if, on held-out data, it beats the carry-forward baseline and is within the limits: 12-month-ahead MAPE of 5% for home values and 6% for rent, and a monthly MAE of 4 percentage points for stock returns. Otherwise the baseline is used if it meets the same limit. Forecasts reach at most 15 months for every 12 months of continuous history, up to 120 months.

## Code layout

- `marketmirror/core` settings and dates · `database` schema, queries, repository · `data` downloads, checks, estimates, prepared data
- `forecasting` the LSTM model and its tests · `finance` the buy-versus-rent calculation · `web` the public API and PDF report
- `security` sign-in and codes · `admin` the administrator site (one module per section in `admin/pages`) · `operations` schedule, jobs, backups, notices, email
- `admin_ui` the administrator page frame, stylesheet and script · `tests` grouped the same way, with browser tests in `tests/pages`

## Install and run

See `docs/INSTALL.md` and `docs/Installation.txt`. Server setup is in `docs/ServerSetup.txt`, authenticator setup in `docs/Authenticator.txt` and optional email in `docs/Email.txt`.

- New database: run the three rebuild scripts in `db/` as a MySQL administrator (`db/README.md`).
- Existing database: nothing to run; the server upgrades it at startup. To preview: `python -m marketmirror.database.upgrade --dry-run`.
- After a schema change: `python scripts/generate_sql.py`.

## Tests

From this folder: `python -m pytest -m "not mysql and not browser"` and `npm test`. Browser tests need `MM_FRONTEND_ROOT` set to the frontend checkout. `start.py` runs the critical tests before every start.

## Privacy

Comparisons are not stored. PDF and spreadsheet files are made in memory. A survey answer is stored with its time only. The tool is educational: it does not recommend a loan, decide eligibility or promise returns.

Never commit `.env`, credentials, `runtime/`, database dumps, model files or PowerShell launchers.

## Database upgrades at startup

`start.py` brings the database to the current structure before the startup tests (`marketmirror/database/upgrade.py`).
It handles a new empty database, the Week 1 database and older full databases: it creates missing tables and columns,
widens the Week 1 FLOAT column to DOUBLE, applies the third-normal-form changes and removes retired data. It makes a verified backup
in `runtime/backups` first whenever an existing database changes, and does nothing when the database is current.
Administrator accounts and approved models are never changed. An empty database is filled by the data worker about a
minute after startup; a new model still has to be trained, tested and approved in Models.
