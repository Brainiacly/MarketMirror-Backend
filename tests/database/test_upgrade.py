# /tests/database/test_upgrade.py
"""The startup upgrade brings a Week 1, older or empty database to the current structure without losing records."""
import os
import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.pool import StaticPool
from marketmirror.database import schema, upgrade
from marketmirror.database.repository import Repository

WEEK1 = (
    "CREATE TABLE sources (`key` VARCHAR(40) PRIMARY KEY, url VARCHAR(1024) NOT NULL, retrieved_at DATETIME NOT NULL, sha256 VARCHAR(64) NOT NULL)",
    "CREATE TABLE observations (source VARCHAR(40) NOT NULL, region VARCHAR(100) NOT NULL, month VARCHAR(7) NOT NULL, value FLOAT, "
    "PRIMARY KEY (source,region,month), FOREIGN KEY (source) REFERENCES sources(`key`))",
    "CREATE TABLE models (id VARCHAR(64) PRIMARY KEY, state VARCHAR(20) NOT NULL, metadata_json JSON NOT NULL, artifact VARCHAR(255) NOT NULL)",
    "CREATE TABLE forecasts (model_id VARCHAR(64) NOT NULL, region VARCHAR(100) NOT NULL, month VARCHAR(7) NOT NULL, home FLOAT NOT NULL, "
    "rent FLOAT NOT NULL, stock FLOAT NOT NULL, PRIMARY KEY (model_id,region,month), FOREIGN KEY (model_id) REFERENCES models(id))",
    "CREATE TABLE admins (username VARCHAR(64) PRIMARY KEY, password_hash VARCHAR(255) NOT NULL, failures INTEGER NOT NULL, locked_until DATETIME, created_at DATETIME NOT NULL)",
    "INSERT INTO sources VALUES ('home','https://example.com/home',NOW(),REPEAT('a',64)), ('gas','https://example.com/gas',NOW(),REPEAT('b',64))",
    "INSERT INTO observations VALUES ('home','San Diego, CA','2020-01',712345.5), ('home','San Diego, CA','2020-02',NULL), ('gas','US','2020-01',3.2)",
    "INSERT INTO admins VALUES ('jeremy','kept-hash',0,NULL,NOW())",
)


def reset_test_schema(repo):
    from marketmirror.core.config import database_url
    if repo.engine.url != database_url(True) or not repo.engine.url.database.endswith('_test'):
        raise RuntimeError('Refusing to reset a non-test database')
    with repo.engine.begin() as c:
        c.exec_driver_sql('SET FOREIGN_KEY_CHECKS=0')
        for name in inspect(c).get_table_names():
            c.exec_driver_sql(f'DROP TABLE `{name}`')
        c.exec_driver_sql('SET FOREIGN_KEY_CHECKS=1')


def test_sqlite_creates_every_table():
    repo = Repository(create_engine('sqlite://', poolclass=StaticPool))
    assert upgrade.upgrade(repo) == []
    assert set(inspect(repo.engine).get_table_names()) >= {t.name for t in schema.metadata.sorted_tables}


@pytest.mark.mysql
def test_week1_database_is_upgraded_once_and_keeps_records():
    if os.getenv('MM_RUN_MYSQL_TESTS') != '1':
        pytest.skip('Needs the disposable MySQL test database')
    from marketmirror.core.config import database_url
    repo = Repository.connect(database_url(True))
    try:
        reset_test_schema(repo)
        with repo.engine.begin() as c:
            for sql in WEEK1:
                c.exec_driver_sql(sql)
        backups = []
        steps = upgrade.upgrade(repo, backup=lambda: backups.append(1) or 'backup.sql', progress=lambda _: None)
        assert backups == [1]
        assert 'Widen observations.value from FLOAT to DOUBLE' in steps and 'Create missing table held_revisions' in steps
        assert any(step.startswith('Retired-source rows in sources') for step in steps)
        with repo.engine.connect() as c:
            assert c.execute(text("SELECT value FROM observations")).scalars().all() == [712345.5]
            assert c.execute(text("SELECT password_hash FROM admins WHERE username='jeremy'")).scalar() == 'kept-hash'
            assert c.execute(text("SELECT COUNT(*) FROM sources WHERE `key`='gas'")).scalar() == 0
        assert upgrade.plan(repo.engine) == []
        assert upgrade.upgrade(repo, backup=lambda: pytest.fail('a current database is not backed up again'), progress=lambda _: None) == []
        repo.verify_integrity()
    finally:
        reset_test_schema(repo)
        repo.initialize()
        repo.engine.dispose()


def test_cleanup_keeps_administrator_sign_in_settings():
    """A restart must never make an administrator set up their password and authenticator again."""
    import importlib.util, pathlib
    spec = importlib.util.spec_from_file_location('fix_db', pathlib.Path(__file__).resolve().parents[2] / 'scripts' / 'fix_db.py')
    fix_db = importlib.util.module_from_spec(spec); spec.loader.exec_module(fix_db)
    repo = Repository(create_engine('sqlite://', poolclass=StaticPool))
    repo.initialize()
    with repo.engine.begin() as c:
        for key in ('mfa:jeremy', 'account:clint', 'totp:jeremy', 'training_settings', 'old_week1_setting'):
            c.execute(schema.automation_settings.insert().values(key=key, payload={}))
        assert fix_db.retired_settings(c) == ['old_week1_setting']


def test_authenticator_saved_at_setup_wins_over_env_key(monkeypatch):
    """With MM_ADMIN_TOTP_SECRET still in .env, the authenticator added at First Sign-In Setup is the one that works."""
    from marketmirror.security import auth, enrollment, totp
    repo = Repository(create_engine('sqlite://', poolclass=StaticPool))
    repo.initialize()
    old = 'I5JHGDYWLMMFCE7LRWUQW24WTRHSUTIH'
    monkeypatch.setenv('MM_ADMIN_TOTP_SECRET', old)
    auth.bootstrap(repo, 'ExamplePassword12!')
    enrollment.reset(repo, 'admin', 'someone-else')
    with repo.engine.connect() as c:
        assert enrollment.state(c, 'admin') == 'setup'
    new = enrollment.new_secret()
    enrollment.complete(repo, 'admin', 'Brand-New-12', 'Brand-New-12', new, totp.code_at(new, totp.counter_now()), saved=True)
    with repo.engine.connect() as c:
        assert enrollment.secret(c, 'admin') == new and enrollment.state(c, 'admin') == 'active'
    # A restart runs the cleanup; the account stays set up and the new password and code sign in.
    import importlib.util, pathlib
    spec = importlib.util.spec_from_file_location('fix_db', pathlib.Path(__file__).resolve().parents[2] / 'scripts' / 'fix_db.py')
    fix_db = importlib.util.module_from_spec(spec); spec.loader.exec_module(fix_db)
    fix_db.apply(repo, progress=lambda _: None, publish=False)
    with repo.engine.connect() as c:
        assert enrollment.state(c, 'admin') == 'active'
    assert auth.login(repo, 'admin', 'Brand-New-12', totp.code_at(new, totp.counter_now() + 1))


def test_table_10_tolerance():
    """5.007% against a 5% limit is accepted; more than 10% over the limit is not."""
    from marketmirror.forecasting.five_series import within
    assert within(5.007, 5.0) and within(5.5, 5.0) and not within(5.51, 5.0) and not within(None, 5.0)


def test_fix_db_removes_fake_test_runs():
    from sqlalchemy import create_engine, insert, select
    from marketmirror.database.repository import Repository, now
    from marketmirror.database.schema import test_runs
    from scripts import fix_db
    repo = Repository(create_engine('sqlite://')); repo.initialize()
    with repo.engine.begin() as c:
        c.execute(insert(test_runs), [dict(kind='startup', started_at=now(), finished_at=now(), passed=0, summary='RuntimeError: bad regression'),
                                      dict(kind='startup', started_at=now(), finished_at=now(), passed=0, summary='RuntimeError: real failure')])
    assert ('Fake failed test runs to remove', 1) in fix_db.plan(repo.engine)
    fix_db.apply(repo, progress=lambda _: None, publish=False)
    assert [r['summary'] for r in repo.rows(select(test_runs))] == ['RuntimeError: real failure']
