# /tests/database/test_upgrade.py
"""The startup upgrade brings a Week 1, older or empty database to the current structure without losing records."""
import os
import pathlib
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
    repo = Repository(create_engine('sqlite://', poolclass=StaticPool))
    repo.initialize()
    with repo.engine.begin() as c:
        for key in ('mfa:jeremy', 'account:clint', 'totp:jeremy', 'training_settings', 'old_week1_setting'):
            c.execute(schema.automation_settings.insert().values(key=key, payload={}))
        assert upgrade.retired_settings(c) == ['old_week1_setting']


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
    upgrade.cleanup(repo, progress=lambda _: None)
    with repo.engine.connect() as c:
        assert enrollment.state(c, 'admin') == 'active'
    assert auth.login(repo, 'admin', 'Brand-New-12', totp.code_at(new, totp.counter_now() + 1))


def test_table_10_has_no_hidden_tolerance():
    """Table 10 limits apply exactly unless an administrator adds tolerance, which then labels results as not meeting the report."""
    from marketmirror.forecasting.five_series import within
    assert within(5.0, 5.0) and not within(5.007, 5.0) and within(5.5, 5.0, .10) and not within(None, 5.0)


def test_cleanup_removes_fake_test_runs():
    from sqlalchemy import create_engine, insert, select
    from marketmirror.database.repository import Repository, now
    from marketmirror.database.schema import test_runs
    repo = Repository(create_engine('sqlite://')); repo.initialize()
    with repo.engine.begin() as c:
        c.execute(insert(test_runs), [dict(kind='startup', started_at=now(), finished_at=now(), passed=0, summary='RuntimeError: bad regression'),
                                      dict(kind='startup', started_at=now(), finished_at=now(), passed=0, summary='RuntimeError: real failure')])
    assert 'Fake failed test runs to remove: 1' in upgrade.plan(repo.engine)
    upgrade.cleanup(repo, progress=lambda _: None)
    assert [r['summary'] for r in repo.rows(select(test_runs))] == ['RuntimeError: real failure']


@pytest.mark.mysql
def test_update22_database_is_normalized_and_keeps_every_fact():
    """The structure before third normal form (model details in JSON, published versions copied into settings, report text repeated in alerts, no events.source, no revisions-to-sources link, the old forecasts table) is upgraded in place: nothing the application uses is lost."""
    if os.getenv('MM_RUN_MYSQL_TESTS') != '1':
        pytest.skip('Needs the disposable MySQL test database')
    import json
    from sqlalchemy import insert, select
    from marketmirror.core.config import database_url
    from marketmirror.database.repository import now
    repo = Repository.connect(database_url(True))
    meta = json.loads((pathlib.Path(__file__).with_name('model_details_sample.json')).read_text())
    try:
        reset_test_schema(repo)
        repo.initialize()
        added = sorted(upgrade.ADDED['models'])
        with repo.engine.begin() as c:
            for fk in inspect(c).get_foreign_keys('models'):
                c.exec_driver_sql(f"ALTER TABLE models DROP FOREIGN KEY `{fk['name']}`")
            c.exec_driver_sql('ALTER TABLE models ' + ', '.join(f'DROP COLUMN `{n}`' for n in added) + ', ADD COLUMN metadata_json JSON NOT NULL')
            c.exec_driver_sql('ALTER TABLE events DROP COLUMN source')
            for fk in inspect(c).get_foreign_keys('observation_revisions'):
                c.exec_driver_sql(f"ALTER TABLE observation_revisions DROP FOREIGN KEY `{fk['name']}`")
            c.exec_driver_sql('CREATE TABLE forecasts (model_id VARCHAR(64) NOT NULL, region VARCHAR(100) NOT NULL, month VARCHAR(7) NOT NULL, home DOUBLE NOT NULL, '
                              'rent DOUBLE NOT NULL, stock DOUBLE NOT NULL, PRIMARY KEY (model_id,region,month), FOREIGN KEY (model_id) REFERENCES models(id))')
            c.exec_driver_sql("INSERT INTO models (id, state, artifact, metadata_json) VALUES ('m1', 'retired', 'x', %s), ('m2', 'candidate', 'y', %s)",
                              (json.dumps(meta), json.dumps({'protocol': 'five-v1', 'continued_from': 'm1', 'seed': None, 'eligible': False})))
            c.exec_driver_sql("INSERT INTO forecasts VALUES ('m1', 'San Diego, CA', '2030-01', 1, 1, 0.01)")
            c.exec_driver_sql("INSERT INTO automation_settings (`key`, payload) VALUES ('market_old', '{\"version\": \"old\"}'), ('prepared_market_active', '{\"version\": \"old\"}')")
            c.exec_driver_sql("INSERT INTO events (created_at, status, message) VALUES (NOW(), 'loaded', 'home: downloaded'), (NOW(), 'settings', 'Saved: home page')")
            c.exec_driver_sql("INSERT INTO sources VALUES ('home', 'https://example.com', NOW(), REPEAT('a', 64))")
            c.exec_driver_sql("INSERT INTO observation_revisions (source, region, month, old_value, new_value, recorded_at) VALUES ('home', 'San Diego, CA', '2020-01', 1, 2, NOW()), ('gone', 'US', '2020-01', 1, 2, NOW())")
            nid = c.execute(insert(schema.notifications).values(created_at=now(), category='problem', message='data: Rent looks wrong', email_status='disabled')).inserted_primary_key[0]
            c.execute(insert(schema.visitor_reports).values(created_at=now(), category='data', message='Rent looks wrong', status='new', notification_id=nid))
        with repo.engine.connect() as c:   # as MySQL's JSON column gives them back (it rounds some doubles in the last digit)
            before = {i: json.loads(m) if isinstance(m, str) else m for i, m in c.exec_driver_sql('SELECT id, metadata_json FROM models')}
        lines = upgrade.plan(repo.engine)
        assert 'Normalize (3NF): move models.metadata_json into its own tables' in lines and 'Add column events.source' in lines
        assert any('drop the old forecasts table' in line for line in lines) and 'Normalize (3NF): link observation_revisions to sources' in lines
        backups = []
        upgrade.upgrade(repo, backup=lambda: backups.append(1) or 'b.sql', progress=lambda _: None)
        assert backups == [1] and upgrade.plan(repo.engine) == []
        assert {m['id']: m['metadata_json'] for m in repo.models()} == before
        assert before['m2'] == {'protocol': 'five-v1', 'continued_from': 'm1', 'seed': None, 'eligible': False}
        with repo.engine.connect() as c:
            assert 'forecasts' not in inspect(c).get_table_names() and 'metadata_json' not in upgrade.columns(c, 'models')
            assert c.execute(text("SELECT COUNT(*) FROM automation_settings WHERE `key` LIKE 'market%' OR `key` = 'prepared_market_active'")).scalar() == 0
            sources = dict(c.execute(text("SELECT message, source FROM events WHERE message IN ('home: downloaded', 'Saved: home page')")).all())
            assert sources == {'home: downloaded': 'home', 'Saved: home page': None}
            assert c.execute(text('SELECT source FROM observation_revisions')).scalars().all() == ['home']
            assert c.execute(text("SELECT message FROM notifications WHERE category = 'problem'")).scalar().startswith('New problem report (the data)')
            assert c.execute(text('SELECT message FROM visitor_reports')).scalar() == 'Rent looks wrong'
        with pytest.raises(Exception):
            with repo.engine.begin() as c:
                c.exec_driver_sql("INSERT INTO observation_revisions (source, region, month, old_value, new_value, recorded_at) VALUES ('gone', 'US', '2020-01', 1, 2, NOW())")
        repo.verify_integrity()
    finally:
        reset_test_schema(repo)
        repo.initialize()
        repo.engine.dispose()
