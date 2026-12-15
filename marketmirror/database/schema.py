from sqlalchemy import (
    JSON,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    Text,
)

MYSQL_OPTIONS = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_0900_ai_ci",
}


class Schema:
    metadata = MetaData()

    admins = Table(
        "admins", metadata,
        Column("username", String(64), primary_key=True),
        Column("password_hash", String(255), nullable=False),
        Column("failures", Integer, nullable=False, default=0),
        Column("locked_until", DateTime),
        Column("created_at", DateTime, nullable=False),
        **MYSQL_OPTIONS,
    )

    sources = Table(
        "sources", metadata,
        Column("key", String(40), primary_key=True),
        Column("url", String(1024), nullable=False),
        Column("retrieved_at", DateTime, nullable=False),
        Column("sha256", String(64), nullable=False),
        **MYSQL_OPTIONS,
    )

    observations = Table(
        "observations", metadata,
        Column("source", String(40), ForeignKey("sources.key"), primary_key=True),
        Column("region", String(100), primary_key=True),
        Column("month", String(7), primary_key=True),
        Column("value", Float, nullable=False),
        **MYSQL_OPTIONS,
    )

    models = Table(
        "models", metadata,
        Column("id", String(64), primary_key=True),
        Column("state", String(20), nullable=False),
        Column("metadata_json", JSON, nullable=False),
        Column("artifact", String(255), nullable=False),
        **MYSQL_OPTIONS,
    )

    forecasts = Table(
        "forecasts", metadata,
        Column("model_id", String(64), ForeignKey("models.id"), primary_key=True),
        Column("region", String(100), primary_key=True),
        Column("month", String(7), primary_key=True),
        Column("home", Float, nullable=False),
        Column("rent", Float, nullable=False),
        Column("stock", Float, nullable=False),
        **MYSQL_OPTIONS,
    )

    surveys = Table(
        "surveys", metadata,
        Column("id", Integer, primary_key=True, autoincrement=True),
        Column("answer", String(10), nullable=False),
        Column("created_at", DateTime, nullable=False),
        CheckConstraint("answer IN ('yes','no','partly')", name="valid_answer"),
        **MYSQL_OPTIONS,
    )

    notifications = Table(
        "notifications", metadata,
        Column("id", Integer, primary_key=True, autoincrement=True),
        Column("created_at", DateTime, nullable=False),
        Column("category", String(40), nullable=False),
        Column("message", Text, nullable=False),
        Column("email_status", String(20), nullable=False),
        Column("acknowledged", DateTime),
        **MYSQL_OPTIONS,
    )

    events = Table(
        "events", metadata,
        Column("id", Integer, primary_key=True, autoincrement=True),
        Column("created_at", DateTime, nullable=False),
        Column("status", String(20), nullable=False),
        Column("message", Text, nullable=False),
        **MYSQL_OPTIONS,
    )

    @classmethod
    def table_names(cls):
        return sorted(cls.metadata.tables)
