# /scripts/generate_sql.py
"""Regenerate the installation SQL files from marketmirror/database/schema.py.

Run after any schema change: python scripts/generate_sql.py
Writes db/schema.sql, db/bootstrap.sql, db/recreate.sql and the packaged copies
in marketmirror/database/. No database connection is used.
"""
import re
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy.schema import CreateTable
from sqlalchemy.dialects.mysql import dialect
from marketmirror.database import schema

ROOT = Path(__file__).resolve().parents[1]

BOOTSTRAP_HEADER = """-- ONE-TIME installation for a fresh local MySQL 8.4 server. Run as administrator.
-- The two CREATE USER statements return unique generated passwords. Copy them into .env.
-- Do not capture output in shared logs. Do not rerun against existing accounts.
-- No DROP, TRUNCATE, or INSERT statements. Existing tables are not migrated.
CREATE DATABASE IF NOT EXISTS marketmirror CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE DATABASE IF NOT EXISTS marketmirror_test CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE USER 'marketmirror_app'@'127.0.0.1' IDENTIFIED BY RANDOM PASSWORD;
CREATE USER 'marketmirror_test'@'127.0.0.1' IDENTIFIED BY RANDOM PASSWORD;
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, REFERENCES, SHOW VIEW, TRIGGER ON marketmirror.* TO 'marketmirror_app'@'127.0.0.1';
-- FR-ADM-08: the admin page restores mysqldump backups, which drop, recreate and lock tables.
GRANT DROP, ALTER, LOCK TABLES ON marketmirror.* TO 'marketmirror_app'@'127.0.0.1';
-- This account must NEVER have privileges on the production database.
GRANT ALL PRIVILEGES ON marketmirror_test.* TO 'marketmirror_test'@'127.0.0.1';
"""

RECREATE_HEADER = """-- DESTRUCTIVE: deletes every table and row. Run only on a new server or after a confirmed backup.
DROP DATABASE IF EXISTS `marketmirror`;
CREATE DATABASE `marketmirror` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE `marketmirror`;
"""


def ddl():
    parts = []
    for table in schema.metadata.sorted_tables:
        statement = str(CreateTable(table, if_not_exists=True).compile(dialect=dialect())).strip()
        # SQLAlchemy may order table options differently between runs; write one fixed order.
        statement = re.sub(r'\)(?:(?:ENGINE=InnoDB|CHARSET=utf8mb4|COLLATE utf8mb4_0900_ai_ci) ?){3}$', ')ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci', statement)
        parts.append(statement + ';\n')
    return '\n'.join(parts) + '\n'


def write(path, label, body):
    path.write_text(f'-- /{label}\n' + body, encoding='utf-8', newline='\n')


def main():
    tables = ddl()
    schema_body = '-- Generated from marketmirror/database/schema.py.\n' + tables
    bootstrap_body = BOOTSTRAP_HEADER + '\nUSE marketmirror;\n' + tables + 'USE marketmirror_test;\n' + tables
    for folder, prefix in ((ROOT / 'db', 'db'), (ROOT / 'marketmirror' / 'database', 'marketmirror/database')):
        write(folder / 'schema.sql', prefix + '/schema.sql', schema_body)
        write(folder / 'bootstrap.sql', prefix + '/bootstrap.sql', bootstrap_body)
    test_header = RECREATE_HEADER.split('\n', 1)[1].replace('`marketmirror`', '`marketmirror_test`')
    write(ROOT / 'db' / 'recreate.sql', 'db/recreate.sql', RECREATE_HEADER + tables + test_header + tables)
    print('SQL files regenerated from schema.py')


if __name__ == '__main__':
    main()
