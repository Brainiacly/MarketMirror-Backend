import sys
from pathlib import Path

from sqlalchemy.dialects import mysql
from sqlalchemy.schema import CreateTable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from marketmirror.database.schema import Schema


def export(target=ROOT / "db" / "schema.sql"):
    statements = [
        str(CreateTable(table, if_not_exists=True).compile(dialect=mysql.dialect())).strip() + ";"
        for table in Schema.metadata.sorted_tables
    ]
    target.write_text("\n\n".join(statements) + "\n", encoding="utf-8")
    return target


if __name__ == "__main__":
    print(f"Wrote {export()}")
