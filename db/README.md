# Market Mirror database

Three SQL files rebuild the database from nothing. Run them in order as a MySQL administrator, from the `backend` folder:

```
mysql -u root -p
source db/01_database_and_tables.sql;
source db/02_views_procedures.sql;
source db/03_seed.sql;
exit;
```

| File | What it does |
| --- | --- |
| `01_database_and_tables.sql` | **Destructive.** Drops and recreates the `marketmirror` and `marketmirror_test` databases with every table, creates the two accounts if they are missing (each new one shows a random password once: copy it into `.env`) and grants their rights. Generated from `marketmirror/database/schema.py`. |
| `02_views_procedures.sql` | Reporting views and procedures for checking the database by hand (`mm_source_coverage`, `mm_model_overview`, `mm_published_version`, `mm_forecast_accuracy`, `mm_open_problem_reports`, `CALL mm_check_data_coverage(NULL)`, `CALL mm_model_details('<id>')`). The application does not need them. |
| `03_seed.sql` | The reference rows the application needs from the start (how each kind of estimated month is worked out), then a row count check. No market data, settings or accounts are inserted. |

**Existing database: run no SQL.** The server brings its structure up to date every time it starts
(`marketmirror/database/upgrade.py`), after a verified backup. To see what it would change without changing anything,
stop the service and run `python -m marketmirror.database.upgrade --dry-run` from the backend folder.
To add the optional views and procedures to an existing database, a MySQL administrator runs file 02 and gives the
application account the rights to restore backups that contain them:
`GRANT CREATE VIEW, CREATE ROUTINE, ALTER ROUTINE, EXECUTE ON marketmirror.* TO 'marketmirror_app'@'127.0.0.1';`

After changing `schema.py`, run `python scripts/generate_sql.py` to regenerate files 01 and 03; a test checks they match.

## Tables (third normal form)

Each fact is stored once, in the table whose key it depends on; values that can be worked out (forecast errors, a
version's verified data) are worked out when read, not stored again.

| Data store | Tables |
| --- | --- |
| D1 Market data | `sources`, `observations`, `observation_revisions`, `held_revisions` |
| D2 Models and forecasts | `models`, `model_features`, `model_series_results`, `model_reports`, `forecast_runs`, `series_forecasts`, `forecast_evaluations`, published versions: `market_versions`, `market_coverage`, `estimate_methods`, `market_estimates`, `market_forecast_series`, `market_forecasts` |
| D3 Admin and operations | `admins`, `admin_sessions`, `recovery_codes`, `automation_settings`, `events`, `notifications`, `visitor_reports`, `maintenance_notices`, `test_runs` |
| D4 Anonymous surveys | `surveys` |

`automation_settings` keeps each saved settings group as one record under its name (settings that are saved and read
whole). `model_reports` and `market_versions.report` keep long reports (training summary, downturn test, preparation
report) as one document each; they are shown whole and also saved as files beside the model.
