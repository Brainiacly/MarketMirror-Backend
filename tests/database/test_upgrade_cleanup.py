# /tests/database/test_upgrade_cleanup.py
# marketmirror/database/upgrade.py, clean-up and command line: an older database loses only retired data.
from unittest.mock import Mock
from sqlalchemy import create_engine, insert, select, text, inspect
from sqlalchemy.pool import StaticPool
from marketmirror.data import prepared_market
from marketmirror.database.repository import Repository, now
from marketmirror.database import schema, upgrade


def legacy_repo(problem_rows=0):
    r = Repository(create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool))
    r.initialize()
    with r.engine.begin() as c:
        c.execute(text('CREATE TABLE expense_rates (market TEXT, item TEXT, year INT, value REAL)'))
        c.execute(text('CREATE TABLE verification_codes (username TEXT, code TEXT)'))
        c.execute(text('CREATE TABLE problem_reports (id INT, message TEXT)'))
        for i in range(problem_rows):
            c.execute(text('INSERT INTO problem_reports VALUES (:i, :m)'), {'i': i, 'm': 'x'})
    months = [f'2020-{m:02}' for m in range(1, 13)]
    for key, region in (('home', 'San Diego, CA'), ('fhfa', 'San Diego, CA'), ('gas', 'US'), ('rent_cpi', 'US')):
        r.replace(dict(key=key, url='https://example.com', retrieved_at=now(), sha256='a' * 64), [dict(source=key, region=region, month=m, value=100.) for m in months])
    with r.engine.begin() as c:
        c.execute(insert(schema.observation_revisions).values(source='gas', region='US', month='2020-01', old_value=1., new_value=2., recorded_at=now()))
        for key in ('manual_training', 'admin-authenticators-v1', 'market_old', 'totp:admin', 'policy', 'mfa:jeremy', 'account:clint'):
            c.execute(insert(schema.automation_settings).values(key=key, payload={'x': 1}))
    return r


def test_cleanup_and_publish_on_older_database():
    r = legacy_repo()
    with r.engine.connect() as c:
        found = dict(upgrade.cleanup_plan(c, set(inspect(c).get_table_names())))
    assert found['FHFA in-between months to remove'] == 8
    assert found['Retired-source rows in observations'] == 24 and found['Retired-source rows in sources'] == 2
    assert found['Retired-source rows in observation_revisions'] == 1
    assert found['Unused table expense_rates to drop'] == 1 and found['Unused table problem_reports to drop'] == 1
    assert found['Retired saved settings to remove'] == 3    # manual_training, admin-authenticators-v1, market_old
    assert 'Retired saved settings to remove: 3' in upgrade.plan(r.engine)
    messages = []
    assert upgrade.cleanup(r, messages.append)
    payload = upgrade.publish_again(r, messages.append)
    tables = set(inspect(r.engine).get_table_names())
    assert not {'expense_rates', 'verification_codes', 'problem_reports'} & tables
    rows = r.rows(select(schema.observations))
    assert {x['source'] for x in rows} == {'home', 'fhfa'}
    assert sorted(x['month'][5:] for x in rows if x['source'] == 'fhfa') == ['01', '04', '07', '10']
    keys = {x['key'] for x in r.rows(select(schema.automation_settings))}
    assert keys == {'policy', 'totp:admin', 'mfa:jeremy', 'account:clint', prepared_market.ACTIVE}
    assert prepared_market.published(r)['version'] == payload['version']
    assert [v['id'] for v in r.rows(select(schema.market_versions))] == [payload['version']]
    # Publishing again keeps only the newest version, and a clean database has nothing left to clean.
    second = upgrade.publish_again(r, messages.append)
    assert [v['id'] for v in r.rows(select(schema.market_versions))] == [second['version']]
    assert not upgrade.cleanup(r, messages.append)
    r.engine.dispose()


def test_problem_reports_table_with_rows_is_kept():
    r = legacy_repo(problem_rows=2)
    upgrade.cleanup(r, lambda _: None)
    assert 'problem_reports' in inspect(r.engine).get_table_names()
    r.engine.dispose()


def test_publish_again_waits_for_data():
    r = Repository(create_engine('sqlite://', poolclass=StaticPool))
    r.initialize()
    messages = []
    assert upgrade.publish_again(r, messages.append) is None and 'No market data yet' in messages[0]


def test_command_line(monkeypatch, tmp_path, capsys):
    r = legacy_repo()
    from marketmirror.core import config
    from marketmirror.operations import backup_tools
    monkeypatch.setattr(config, 'ROOT', tmp_path)
    monkeypatch.setattr(config, 'database_url', lambda test=False: 'unused')
    monkeypatch.setattr(Repository, 'connect', staticmethod(lambda url: r))
    r.engine.dispose = Mock()
    assert upgrade.main(['--dry-run']) == 0
    assert 'Planned changes:' in capsys.readouterr().out
    backup = Mock(return_value=tmp_path / 'b.sql')
    monkeypatch.setattr(backup_tools, 'backup', backup)
    from filelock import FileLock
    (tmp_path / 'runtime').mkdir()
    with FileLock(str(tmp_path / 'runtime' / 'model-pipeline.lock')):
        assert upgrade.main([]) == 2
    assert 'A data or model job is running' in capsys.readouterr().out
    assert upgrade.main([]) == 0 and 'Done.' in capsys.readouterr().out
    monkeypatch.setattr(upgrade, 'plan', Mock(side_effect=RuntimeError('mysqldump missing')))
    assert upgrade.main([]) == 1
    out = capsys.readouterr().out
    assert 'Not completed: RuntimeError: mysqldump missing' in out and 'GRANT CREATE, DROP, ALTER' in out
    r.engine.dispose.assert_called()
