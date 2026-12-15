import logging
from datetime import datetime, timezone

from sqlalchemy import create_engine, inspect, insert, text

from marketmirror.database.schema import Schema

log = logging.getLogger("marketmirror.database")


class Database:
    def __init__(self, engine):
        self._engine = engine

    @classmethod
    def connect(cls, url):
        return cls(create_engine(url, pool_pre_ping=True, future=True))

    @property
    def engine(self):
        return self._engine

    def initialize(self):
        Schema.metadata.create_all(self._engine)
        tables = self.tables()
        self.record_event("ok", f"Startup: {len(tables)} tables ready ({', '.join(tables)}).")
        log.info("Database ready with tables: %s", ", ".join(tables))
        return tables

    def tables(self):
        present = set(inspect(self._engine).get_table_names())
        return [name for name in Schema.table_names() if name in present]

    def is_connected(self):
        try:
            with self._engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            return True
        except Exception:
            log.exception("Database check failed")
            return False

    def record_event(self, status, message):
        with self._engine.begin() as connection:
            connection.execute(
                insert(Schema.events).values(
                    created_at=datetime.now(timezone.utc).replace(tzinfo=None),
                    status=status,
                    message=message,
                )
            )

    def close(self):
        self._engine.dispose()
