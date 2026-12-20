# /scripts/generate_sql.py
"""Regenerate the database SQL files from the application code."""
import re
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy.schema import CreateTable
from sqlalchemy.dialects.mysql import dialect
from marketmirror.database import schema

ROOT = Path(__file__).resolve().parents[1]
APP, TEST = 'marketmirror', 'marketmirror_test'

HEADER = """-- Rebuild 1 of 3, DESTRUCTIVE (drops and recreates both databases): run 01, 02 and 03 in order as a MySQL administrator; see db/README.md.
CREATE USER IF NOT EXISTS 'marketmirror_app'@'127.0.0.1' IDENTIFIED BY RANDOM PASSWORD;  -- only when missing; a new account shows its password once: copy it into .env
CREATE USER IF NOT EXISTS 'marketmirror_test'@'127.0.0.1' IDENTIFIED BY RANDOM PASSWORD;
-- The app account also upgrades its own tables at startup and restores the admin site's backups (views and procedures included).
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, DROP, REFERENCES, INDEX, LOCK TABLES, CREATE VIEW, SHOW VIEW, CREATE ROUTINE, ALTER ROUTINE, EXECUTE, TRIGGER ON marketmirror.* TO 'marketmirror_app'@'127.0.0.1';
-- The test account is for the automated tests only and must never have rights on the production database.
GRANT ALL PRIVILEGES ON marketmirror_test.* TO 'marketmirror_test'@'127.0.0.1';
"""


def ddl():
    parts = []
    for table in schema.metadata.sorted_tables:
        statement = str(CreateTable(table).compile(dialect=dialect())).strip()
        # SQLAlchemy may order table options differently between runs; write one fixed order.
        statement = re.sub(r'\)(?:(?:ENGINE=InnoDB|CHARSET=utf8mb4|COLLATE utf8mb4_0900_ai_ci) ?){3}$', ')ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci', statement)
        parts.append(statement + ';\n')
    return '\n'.join(parts)


def database(name, tables):
    return (f'\n-- {name}\nDROP DATABASE IF EXISTS `{name}`;\n'
            f'CREATE DATABASE `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;\nUSE `{name}`;\n\n' + tables)


def estimate_methods():
    """Every (series, method, source) the estimate engine can publish (marketmirror/data/estimates.py)."""
    from marketmirror.data.estimates import SERIES, GAP_LABELS, HOMES
    rows = [(k, label, k) for k in SERIES if k != 'fhfa' for label in GAP_LABELS.values()]
    rows += [(k, 'FHFA index scaled to Zillow home value', 'fhfa') for k in HOMES]
    rows += [('rent', 'Mean rent-to-home-value ratio', 'rent')]
    return rows


def seed():
    values = ',\n'.join(f"  ('{s}', '{m}', '{src}')" for s, m, src in estimate_methods())
    return f"""-- Rebuild 3 of 3, safe to run again: the reference rows the app needs (market data, settings and accounts are never inserted here).
USE `{APP}`;

-- How each kind of estimated month is worked out, and from which series.
INSERT IGNORE INTO estimate_methods (series, method, source) VALUES
{values};

-- Check: {len(estimate_methods())} estimate methods and no other rows yet.
SELECT 'estimate_methods' AS table_name, COUNT(*) AS row_count FROM estimate_methods
UNION ALL SELECT 'sources', COUNT(*) FROM sources
UNION ALL SELECT 'observations', COUNT(*) FROM observations
UNION ALL SELECT 'models', COUNT(*) FROM models
UNION ALL SELECT 'admins', COUNT(*) FROM admins;
"""


def write(name, body):
    (ROOT / 'db' / name).write_text(f'-- /db/{name}\n' + body, encoding='utf-8', newline='\n')


def main():
    tables = ddl()
    write('01_database_and_tables.sql', HEADER + database(APP, tables) + database(TEST, tables))
    write('03_seed.sql', seed())
    print('db/01_database_and_tables.sql and db/03_seed.sql regenerated')


if __name__ == '__main__':
    main()
