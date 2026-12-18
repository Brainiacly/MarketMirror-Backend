# /scripts/generate_sql.py
"""Regenerate the installation SQL files from marketmirror/database/schema.py.

Run after any schema change: python scripts/generate_sql.py
Writes only db/01_build.sql. No database connection is used.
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
-- No DROP, TRUNCATE, or INSERT statements. Existing tables are not migrated here; startup performs safe upgrades.
CREATE DATABASE IF NOT EXISTS marketmirror CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE DATABASE IF NOT EXISTS marketmirror_test CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE USER 'marketmirror_app'@'127.0.0.1' IDENTIFIED BY RANDOM PASSWORD;
CREATE USER 'marketmirror_test'@'127.0.0.1' IDENTIFIED BY RANDOM PASSWORD;
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, REFERENCES, SHOW VIEW, CREATE VIEW, TRIGGER ON marketmirror.* TO 'marketmirror_app'@'127.0.0.1';
-- FR-ADM-08: the admin page restores mysqldump backups, which drop, recreate and lock tables.
GRANT DROP, ALTER, LOCK TABLES ON marketmirror.* TO 'marketmirror_app'@'127.0.0.1';
-- This account must NEVER have privileges on the production database.
GRANT ALL PRIVILEGES ON marketmirror_test.* TO 'marketmirror_test'@'127.0.0.1';
"""

REPORTING = '\nUSE marketmirror;\n-- Optional development/operations reporting objects. Run in the selected schema as a MySQL administrator.\n-- No data changes. The app uses SQLAlchemy; these objects are not required by its runtime.\nCREATE OR REPLACE DEFINER = \'marketmirror_app\'@\'127.0.0.1\' SQL SECURITY INVOKER VIEW mm_source_coverage AS\nSELECT s.`key` AS source, o.region, MIN(o.month) AS first_month, MAX(o.month) AS last_month,\n       COUNT(o.month) AS observation_count, s.retrieved_at\nFROM sources s LEFT JOIN observations o ON o.source = s.`key`\nGROUP BY s.`key`, o.region, s.retrieved_at;\n\nCREATE OR REPLACE DEFINER = \'marketmirror_app\'@\'127.0.0.1\' SQL SECURITY INVOKER VIEW mm_model_inventory AS\nSELECT m.id, m.state, COUNT(sf.model_id) AS forecast_rows\nFROM models m LEFT JOIN series_forecasts sf ON m.id = sf.model_id\nGROUP BY m.id, m.state;\n\nDROP PROCEDURE IF EXISTS mm_check_data_coverage;\nDELIMITER $$\nCREATE PROCEDURE mm_check_data_coverage(IN p_source VARCHAR(40))\nSQL SECURITY INVOKER READS SQL DATA\nBEGIN\n  SELECT source, region, first_month, last_month, observation_count, retrieved_at\n  FROM mm_source_coverage\n  WHERE p_source IS NULL OR source = p_source\n  ORDER BY source, region;\nEND$$\nDELIMITER ;\n\n-- No static seed rows are required by the full Market Mirror backend.\n-- Application settings default in Python. The administrator is created interactively.\n-- Actual sources/observations must be downloaded and validated, never fabricated.\n-- After initialization, these counts are expected to be zero until data is imported.\nSELECT COUNT(*) AS registered_sources FROM sources;\nSELECT COUNT(*) AS market_observations FROM observations;\nSELECT COUNT(*) AS model_versions FROM models;\n'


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
    bootstrap_body = BOOTSTRAP_HEADER + '\nUSE marketmirror;\n' + tables + 'USE marketmirror_test;\n' + tables + REPORTING
    write(ROOT / 'db' / '01_build.sql', 'db/01_build.sql', bootstrap_body)
    print('SQL files regenerated from schema.py')


if __name__ == '__main__':
    main()
