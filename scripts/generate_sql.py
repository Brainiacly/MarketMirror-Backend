# /scripts/generate_sql.py
"""Regenerate the database SQL files from the application code: 01 the tables (marketmirror/database/design.py), 02 the reporting views
and procedures, 03 the fixed rows (marketmirror/database/seed.py). A test checks the files match the code."""
import re
import sys
from datetime import datetime, date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import create_engine, select
from sqlalchemy.schema import CreateTable
from sqlalchemy.dialects.mysql import dialect
from marketmirror.database import design, seed as seeding

ROOT = Path(__file__).resolve().parents[1]
APP, TEST = 'marketmirror', 'marketmirror_test'
DEFINER = "DEFINER = 'marketmirror_app'@'127.0.0.1' SQL SECURITY INVOKER"

HEADER = """-- Rebuild 1 of 3, DESTRUCTIVE (drops and recreates both databases): run 01, 02 and 03 in order as a MySQL administrator.
-- An existing database is moved with scripts/rebuild_database.py instead, which keeps the accounts and the live model.
CREATE USER IF NOT EXISTS 'marketmirror_app'@'127.0.0.1' IDENTIFIED BY RANDOM PASSWORD;  -- only when missing; a new account shows its password once: copy it into .env
CREATE USER IF NOT EXISTS 'marketmirror_test'@'127.0.0.1' IDENTIFIED BY RANDOM PASSWORD;
-- The app account creates missing tables at startup and restores the admin site's backups (views and procedures included).
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, DROP, REFERENCES, INDEX, LOCK TABLES, CREATE VIEW, SHOW VIEW, CREATE ROUTINE, ALTER ROUTINE, EXECUTE, TRIGGER ON marketmirror.* TO 'marketmirror_app'@'127.0.0.1';
-- The test account is for the automated tests only and must never have rights on the production database.
GRANT ALL PRIVILEGES ON marketmirror_test.* TO 'marketmirror_test'@'127.0.0.1';
"""


def ddl():
    parts = []
    for table in design.metadata.sorted_tables:
        statement = str(CreateTable(table).compile(dialect=dialect())).strip()
        statement = re.sub(r'\)(?:(?:ENGINE=InnoDB|CHARSET=utf8mb4|COLLATE utf8mb4_0900_ai_ci) ?){3}$', ')ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci', statement)
        parts.append(statement + ';\n')
    return '\n'.join(parts)


def database(name, tables):
    return (f'\n-- {name}\nDROP DATABASE IF EXISTS `{name}`;\n'
            f'CREATE DATABASE `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;\nUSE `{name}`;\n\n' + tables)


VIEWS = f"""-- Rebuild 2 of 3, safe to run again: reporting views and procedures for checking the data by hand. The application does not need them.
USE `{APP}`;

-- Each download file: where it comes from, its newest loaded update, and the months stored for its series.
CREATE OR REPLACE {DEFINER} VIEW mm_source_coverage AS
SELECT s.source_id AS source, s.url, u.retrieved_at, MIN(o.month) AS first_month, MAX(o.month) AS last_month, COUNT(o.month) AS months
FROM data_sources s
JOIN market_series ms ON ms.source_id = s.source_id
LEFT JOIN data_updates u ON u.update_id = (SELECT MAX(x.update_id) FROM data_updates x WHERE x.source_id = s.source_id AND x.result = 'loaded')
LEFT JOIN observations o ON o.series_id = ms.series_id
GROUP BY s.source_id, s.url, u.retrieved_at;

-- Each saved LSTM version: its state (its newest decision), recipe and inputs.
CREATE OR REPLACE {DEFINER} VIEW mm_model_overview AS
SELECT v.version_id, m.label, m.created_at,
       COALESCE((SELECT d.decision FROM version_decisions d WHERE d.version_id = v.version_id ORDER BY d.decision_id DESC LIMIT 1), 'candidate') AS state,
       v.train_through, v.validation_through, v.lookback, v.hidden, v.layers, v.learning_rate, v.epochs_run,
       (SELECT COUNT(*) FROM model_features f WHERE f.version_id = v.version_id) AS inputs,
       (SELECT COUNT(*) FROM forecast_runs r WHERE r.made_with = v.version_id) AS forecast_runs
FROM lstm_versions v JOIN model_versions m ON m.version_id = v.version_id;

-- How far each published forecast was from the actual value published later (percent, or points for stock returns).
CREATE OR REPLACE {DEFINER} VIEW mm_forecast_accuracy AS
SELECT r.made_with AS model, ms.code AS series, f.target_month, mv.kind AS method, f.value AS forecast, k.actual, k.observed_at,
       CASE WHEN ms.code = 'stock' THEN ABS(f.value - k.actual) * 100 ELSE ABS(f.value / k.actual - 1) * 100 END AS error
FROM forecast_checks k
JOIN forecasts f ON f.run_id = k.run_id AND f.target_month = k.target_month
JOIN forecast_runs r ON r.run_id = f.run_id
JOIN market_series ms ON ms.series_id = r.series_id
JOIN model_versions mv ON mv.version_id = r.version_id;

-- Problem reports from visitors that are not resolved yet, newest first.
CREATE OR REPLACE {DEFINER} VIEW mm_open_problem_reports AS
SELECT p.report_id, p.submitted_at, c.label AS category, s.label AS status, p.message, p.team_note
FROM problem_reports p JOIN report_categories c ON c.category = p.category JOIN report_statuses s ON s.status = p.status
WHERE p.status <> 'resolved' ORDER BY p.submitted_at DESC;

DROP PROCEDURE IF EXISTS mm_check_data_coverage;
DROP PROCEDURE IF EXISTS mm_model_details;
DELIMITER //
-- CALL mm_check_data_coverage(NULL) lists every series; give a series code (for example 'home') for one.
CREATE {DEFINER.replace(' SQL SECURITY INVOKER', '')} PROCEDURE mm_check_data_coverage(IN p_series VARCHAR(40))
SQL SECURITY INVOKER
BEGIN
  SELECT ms.code AS series, MIN(o.month) AS first_month, MAX(o.month) AS last_month, COUNT(o.month) AS months
  FROM market_series ms LEFT JOIN observations o ON o.series_id = ms.series_id
  WHERE p_series IS NULL OR ms.code = p_series
  GROUP BY ms.code ORDER BY ms.code;
END //
-- CALL mm_model_details('<version id>'): the model's decisions, inputs and test errors.
CREATE {DEFINER.replace(' SQL SECURITY INVOKER', '')} PROCEDURE mm_model_details(IN p_model VARCHAR(64))
SQL SECURITY INVOKER
BEGIN
  SELECT decision, decided_at, note FROM version_decisions WHERE version_id = p_model ORDER BY decision_id;
  SELECT f.position, ms.code AS input, f.mean, f.sd FROM model_features f JOIN market_series ms ON ms.series_id = f.series_id
  WHERE f.version_id = p_model ORDER BY f.position;
  SELECT ms.code AS series, e.horizon_months, e.period_no, e.method_version_id, e.error
  FROM evaluations v JOIN evaluation_errors e ON e.evaluation_id = v.evaluation_id JOIN market_series ms ON ms.series_id = e.series_id
  WHERE v.candidate_version_id = p_model ORDER BY ms.code, e.period_no, e.method_version_id;
END //
DELIMITER ;
"""


def literal(value):
    if value is None:
        return 'NULL'
    if isinstance(value, bool):
        return '1' if value else '0'
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, (datetime, date)):
        return f"'{value.isoformat(sep=' ') if isinstance(value, datetime) else value.isoformat()}'"
    return "'" + str(value).replace('\\', '\\\\').replace("'", "''") + "'"


def fixed_rows():
    """Every row seed.seed() adds to a new database, in insert order. Settings rows are dated when first written, so their time is fixed here."""
    engine = create_engine('sqlite://')
    design.metadata.create_all(engine)
    with engine.begin() as c:
        seeding.seed(c)
        out = []
        for table in design.metadata.sorted_tables:
            rows = [dict(r) for r in c.execute(select(table)).mappings()]
            if rows:
                out.append((table, rows))
    engine.dispose()
    return out


def seed():
    parts = [f'-- Rebuild 3 of 3, safe to run again: the fixed rows the app needs from the start (places, series, lookups and default settings).\n'
             f'-- No market data or accounts are inserted. The server also adds any missing fixed row every time it starts.\nUSE `{APP}`;\n']
    counts = []
    for table, rows in fixed_rows():
        cols = list(rows[0])
        values = ',\n'.join('  (' + ', '.join(literal(r[k]) for k in cols) + ')' for r in rows)
        parts.append(f"INSERT IGNORE INTO `{table.name}` ({', '.join(f'`{k}`' for k in cols)}) VALUES\n{values};\n")
        counts.append((table.name, len(rows)))
    check = '\nUNION ALL '.join(f"SELECT '{name}' AS table_name, COUNT(*) AS row_count, {n} AS expected FROM `{name}`" for name, n in counts)
    parts.append(f'-- Check: each count matches its expected value.\n{check};\n')
    return '\n'.join(parts)


def write(name, body):
    (ROOT / 'db' / name).write_text(f'-- /db/{name}\n' + body, encoding='utf-8', newline='\n')


def main():
    tables = ddl()
    write('01_database_and_tables.sql', HEADER + database(APP, tables) + database(TEST, tables))
    write('02_views_procedures.sql', VIEWS)
    write('03_seed.sql', seed())
    print('db/01_database_and_tables.sql, db/02_views_procedures.sql and db/03_seed.sql regenerated')


if __name__ == '__main__':
    main()
