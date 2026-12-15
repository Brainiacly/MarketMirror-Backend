import pytest
from fastapi.testclient import TestClient

from marketmirror.app import create_app
from marketmirror.core.settings import DatabaseSettings, Settings
from marketmirror.database.database import Database
from marketmirror.database.schema import Schema

EXPECTED_TABLES = ["admins", "events", "forecasts", "models", "notifications", "observations", "sources", "surveys"]


@pytest.fixture
def client(tmp_path):
    url = f"sqlite:///{tmp_path / 'week1.db'}"
    settings = Settings(
        deployment="test",
        api_host="127.0.0.1",
        api_port=8000,
        frontend_origins=(),
        database=DatabaseSettings("", 0, "", "", "", url),
    )
    database = Database.connect(url)
    with TestClient(create_app(settings, database)) as test_client:
        yield test_client, database
    database.close()


def test_schema_defines_the_week_one_tables():
    assert Schema.table_names() == EXPECTED_TABLES


def test_startup_creates_every_table(client):
    _, database = client
    assert database.tables() == EXPECTED_TABLES


def test_startup_records_an_event(client):
    _, database = client
    with database.engine.connect() as connection:
        rows = connection.execute(Schema.events.select()).all()
    assert len(rows) == 1
    assert rows[0].status == "ok"


def test_health_reports_database_and_tables(client):
    test_client, _ = client
    body = test_client.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["week"] == 1
    assert body["database"] == "connected"
    assert body["tables"] == EXPECTED_TABLES


@pytest.mark.parametrize(
    ("method", "path", "payload", "week"),
    [
        ("post", "/api/compare", {"city": "San Diego, CA", "year": 2015, "cash": 80000, "years": 10}, 2),
        ("post", "/api/defaults", {"city": "San Diego, CA", "year": 2015, "cash": 80000, "years": 10}, 2),
        ("get", "/api/data", None, 2),
        ("post", "/api/feedback", {"answer": "yes"}, 3),
        ("post", "/api/problem", {"message": "Example"}, 3),
        ("get", "/api/public/overview", None, 3),
        ("get", "/admin", None, 4),
        ("get", "/admin/models", None, 4),
    ],
)
def test_unbuilt_endpoints_name_their_week(client, method, path, payload, week):
    test_client, _ = client
    response = getattr(test_client, method)(path, json=payload) if payload else getattr(test_client, method)(path)
    assert response.status_code == 501
    assert f"Week {week}" in response.json()["detail"]


def test_invalid_input_is_still_rejected(client):
    test_client, _ = client
    response = test_client.post("/api/compare", json={"city": "Boston, MA", "year": 2015, "cash": 80000, "years": 10})
    assert response.status_code == 422


def test_health_reports_the_environment(client):
    test_client, _ = client
    assert test_client.get("/api/health").json()["environment"] == "test"


def test_production_uses_the_deployment_database(monkeypatch, tmp_path):
    monkeypatch.setenv("MM_DEPLOYMENT", "production")
    monkeypatch.setenv("MM_DB_NAME", "marketmirror")
    monkeypatch.setenv("MM_DEV_DB_NAME", "marketmirror_dev")
    settings = Settings.load(tmp_path / "missing.env")
    assert settings.database.prefix == "MM_DB_"
    assert settings.database.name == "marketmirror"


def test_development_uses_the_development_database(monkeypatch, tmp_path):
    monkeypatch.setenv("MM_DEPLOYMENT", "development")
    monkeypatch.setenv("MM_DEV_DB_NAME", "marketmirror_dev")
    monkeypatch.setenv("MM_LOCAL_FRONTEND_ORIGIN", "http://127.0.0.1:5173")
    settings = Settings.load(tmp_path / "missing.env")
    assert settings.database.prefix == "MM_DEV_DB_"
    assert settings.database.name == "marketmirror_dev"
    assert "http://127.0.0.1:5173" in settings.frontend_origins


def test_production_ignores_the_local_origin(monkeypatch, tmp_path):
    monkeypatch.setenv("MM_DEPLOYMENT", "production")
    monkeypatch.setenv("MM_LOCAL_FRONTEND_ORIGIN", "http://127.0.0.1:5173")
    monkeypatch.setenv("MM_PUBLIC_FRONTEND_ORIGIN", "https://brainiacly.github.io")
    assert Settings.load(tmp_path / "missing.env").frontend_origins == ("https://brainiacly.github.io",)


def test_unknown_environment_is_rejected(monkeypatch, tmp_path):
    monkeypatch.setenv("MM_DEPLOYMENT", "staging")
    with pytest.raises(ValueError, match="MM_DEPLOYMENT"):
        Settings.load(tmp_path / "missing.env")


def test_missing_mysql_credentials_are_explained():
    settings = DatabaseSettings("127.0.0.1", 3306, "marketmirror", "", "", "")
    with pytest.raises(ValueError, match="non-root MySQL account"):
        settings.url()
