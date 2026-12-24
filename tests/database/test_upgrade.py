# /tests/database/test_upgrade.py
"""Startup gives an empty database the report's tables and fixed rows, and refuses to run on the old structure."""
import pytest
from sqlalchemy import create_engine, inspect, text, select, func
from sqlalchemy.pool import StaticPool
from marketmirror.database import design, upgrade
from marketmirror.database.repository import Repository


def fresh():
    return Repository(create_engine('sqlite://', poolclass=StaticPool))


def test_an_empty_database_gets_every_table_and_the_fixed_rows():
    repo = fresh()
    assert upgrade.plan(repo.engine) == ['Create every table and add the fixed rows']
    upgrade.upgrade(repo)
    assert set(inspect(repo.engine).get_table_names()) == {t.name for t in design.metadata.sorted_tables}
    assert upgrade.plan(repo.engine) == []
    with repo.engine.connect() as c:
        assert c.execute(select(func.count()).select_from(design.market_series)).scalar_one() >= 19
    upgrade.upgrade(repo)


def test_the_old_structure_stops_the_start_and_changes_nothing():
    repo = fresh()
    with repo.engine.begin() as c:
        c.execute(text("CREATE TABLE automation_settings (`key` VARCHAR(80) PRIMARY KEY, payload TEXT)"))
        c.execute(text("CREATE TABLE admins (username VARCHAR(64) PRIMARY KEY, password_hash VARCHAR(255))"))
    [line] = upgrade.plan(repo.engine)
    assert 'old structure' in line and 'rebuild_database' in line
    with pytest.raises(upgrade.OldStructure, match='rebuild_database'):
        upgrade.upgrade(repo)
    assert set(inspect(repo.engine).get_table_names()) == {'automation_settings', 'admins'}


def test_nothing_else_can_add_tables_beside_the_old_structure():
    repo = fresh()
    with repo.engine.begin() as c:
        c.execute(text("CREATE TABLE models (id VARCHAR(32) PRIMARY KEY, state VARCHAR(20))"))
    with pytest.raises(upgrade.OldStructure, match='rebuild_database'):
        repo.initialize()
    assert set(inspect(repo.engine).get_table_names()) == {'models'}


def test_a_table_missing_a_column_stops_the_start():
    repo = fresh()
    upgrade.upgrade(repo)
    with repo.engine.begin() as c:
        c.execute(text('DROP TABLE survey_responses'))
        c.execute(text("CREATE TABLE survey_responses (response_id INTEGER PRIMARY KEY, answered_at DATETIME NOT NULL)"))
    with pytest.raises(upgrade.OldStructure, match='survey_responses is missing answer'):
        upgrade.upgrade(repo)


def test_a_missing_table_is_added():
    repo = fresh()
    upgrade.upgrade(repo)
    with repo.engine.begin() as c:
        c.execute(text('DROP TABLE site_fonts'))
    assert upgrade.plan(repo.engine) == ['Create 1 table: site_fonts']
    upgrade.upgrade(repo)
    assert 'site_fonts' in inspect(repo.engine).get_table_names()
