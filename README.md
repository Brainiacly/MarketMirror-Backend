# Market Mirror: backend, Week 1

A FastAPI application that starts, connects to MySQL, creates the Week 1 tables and records a startup event. `/api/health` works. Every other endpoint validates its input and answers 501 with the week that delivers it.

## Layout

```
start.py                     runs the server
marketmirror/
  app.py                     MarketMirrorApp: builds the FastAPI app and creates tables at startup
  core/settings.py           Settings and DatabaseSettings, read from .env
  core/roadmap.py            Roadmap: the week each feature arrives
  database/schema.py         Schema: the eight tables
  database/database.py       Database: connect, create tables, health check, events
  web/public_routes.py       PublicRoutes: /api/... (same paths as the final API)
  web/admin_routes.py        AdminRoutes: /admin/...
  web/requests.py            request models with the final validation rules
db/setup.sql                 creates the database and the app account
db/schema.sql                the tables as MySQL statements (python scripts/export_schema.py)
db/reset_to_week1.sql        drops the Week 4 tables, keeps admins and the MySQL accounts
db/reset_to_week1_full.sql   drops every Week 4 table, admins included
scripts/reduce_env.py        backs up .env and keeps only the Week 1 settings
scripts/deploy_week1.sh      replaces the running Week 4 server with Week 1
tests/                       startup, tables, health, Week N answers and the .env reducer
```

## Tables

`admins`, `sources`, `observations`, `models`, `forecasts`, `surveys`, `notifications`, `events`. Their columns match the final schema, so later weeks only add tables (sessions, recovery codes, held revisions, series forecasts, evaluations, test runs, maintenance notices, settings).

## Run

```
mysql -u root -p < db/setup.sql
copy .env.example .env
pip install -r requirements.txt
python start.py
pytest
```

`MM_DEPLOYMENT=production` uses the `MM_DB_` deployment database; `MM_DEPLOYMENT=development` uses the `MM_DEV_DB_` database on your computer. `MM_DATABASE_URL` overrides both, for example `sqlite:///runtime/week1.db` on a machine without MySQL.
