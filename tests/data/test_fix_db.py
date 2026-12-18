# /tests/data/test_fix_db.py
# scripts/fix_db.py: aligns an older database with the reduced application without losing in-scope data.
from unittest.mock import Mock
import pytest
from sqlalchemy import create_engine, insert, select, text, inspect
from sqlalchemy.pool import StaticPool
from marketmirror.operations import automation
from marketmirror.data import gap_policy
from marketmirror.data import prepared_market
from marketmirror.database.repository import Repository, now
from marketmirror.database import schema
from scripts import fix_db


def legacy_repo(problem_rows=0):
    r = Repository(create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool))
    schema.metadata.create_all(r.engine, tables=[t for name, t in schema.metadata.tables.items() if name not in ('held_revisions', 'maintenance_notices', 'recovery_codes', 'test_runs')])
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
        for key in ('manual_training', 'admin-authenticators-v1', 'market_old', 'totp:admin', 'mfa:teammate', 'account:teammate', 'policy'):
            c.execute(insert(schema.automation_settings).values(key=key, payload={'x': 1}))
        c.execute(insert(schema.automation_settings).values(key=gap_policy.KEY, payload={'consecutive': 4, 'interior': 9, 'leading': 2}))
        c.execute(insert(schema.models).values(id='o' * 32, state='approved', artifact='x', metadata_json={'protocol': 'legacy'}))
    return r


def test_plan_and_apply_on_older_database():
    r = legacy_repo()
    found = dict(fix_db.plan(r.engine))
    assert found['FHFA in-between months to remove'] == 8
    assert found['Retired-source rows in observations'] == 24 and found['Retired-source rows in sources'] == 2
    assert found['Retired-source rows in observation_revisions'] == 1
    assert found['Unused table expense_rates to drop'] == 1 and found['Unused table problem_reports to drop'] == 1
    assert found['Retired saved settings to remove'] == 2
    assert found['Missing tables to create: held_revisions, maintenance_notices, recovery_codes, test_runs'] == 4
    messages = []
    payload = fix_db.apply(r, messages.append)
    tables = set(inspect(r.engine).get_table_names())
    assert not {'expense_rates', 'verification_codes', 'problem_reports'} & tables
    assert {'held_revisions', 'maintenance_notices', 'recovery_codes', 'test_runs'} <= tables
    rows = r.rows(select(schema.observations))
    assert {x['source'] for x in rows} == {'home', 'fhfa'}
    assert sorted(x['month'][5:] for x in rows if x['source'] == 'fhfa') == ['01', '04', '07', '10']
    assert {x['key'] for x in r.rows(select(schema.sources))} == {'home', 'fhfa'}
    keys = {x['key'] for x in r.rows(select(schema.automation_settings))}
    assert keys == {'policy', 'totp:admin', 'mfa:teammate', 'account:teammate', gap_policy.KEY, prepared_market.ACTIVE, 'market_' + payload['version']}
    assert automation.load(r, gap_policy.KEY) == {'consecutive': 4}
    assert prepared_market.published(r)['version'] == payload['version']
    assert any('older format' in m for m in messages) and any('Dropped unused table problem_reports' in m for m in messages)
    # Running it again changes nothing that matters.
    again = dict(fix_db.plan(r.engine))
    assert again['FHFA in-between months to remove'] == 0 and again['Retired saved settings to remove'] == 0
    fix_db.apply(r, messages.append)
    assert {x['source'] for x in r.rows(select(schema.observations))} == {'home', 'fhfa'}
    r.engine.dispose()


def test_problem_reports_with_rows_are_kept_and_bad_gap_limit_is_reset():
    r = legacy_repo(problem_rows=2)
    automation.save(r, gap_policy.KEY, {'consecutive': 99})
    assert 'problem_reports kept: it has 2 rows (review, then drop it by hand)' in dict(fix_db.plan(r.engine))
    messages = []
    fix_db.apply(r, messages.append)
    assert 'problem_reports' in inspect(r.engine).get_table_names()
    assert automation.load(r, gap_policy.KEY) == {'consecutive': 2}
    automation.save(r, gap_policy.KEY, {'consecutive': 'x'})
    fix_db.apply(r, messages.append)
    assert automation.load(r, gap_policy.KEY) == {'consecutive': 2}
    r.engine.dispose()


def test_command_line(monkeypatch, tmp_path, capsys):
    r = legacy_repo()
    from marketmirror.core import config
    from marketmirror.operations import backup_tools
    monkeypatch.setattr(config, 'ROOT', tmp_path)
    monkeypatch.setattr(config, 'database_url', lambda: 'unused')
    monkeypatch.setattr(Repository, 'connect', staticmethod(lambda url: r))
    r.engine.dispose = Mock()
    assert fix_db.main(['--dry-run']) == 0
    assert 'Dry run: nothing was changed.' in capsys.readouterr().out
    backup = Mock(return_value=tmp_path / 'b.sql')
    monkeypatch.setattr(backup_tools, 'backup', backup)
    from filelock import FileLock
    (tmp_path / 'runtime').mkdir()
    with FileLock(str(tmp_path / 'runtime' / 'model-pipeline.lock')):
        assert fix_db.main([]) == 2
    assert 'A data or model job is running' in capsys.readouterr().out and not backup.called
    assert fix_db.main([]) == 0
    assert backup.called and 'run a data update' in capsys.readouterr().out
    backup.reset_mock()
    assert fix_db.main(['--skip-backup']) == 0 and not backup.called
    backup.side_effect = RuntimeError('mysqldump missing')
    assert fix_db.main([]) == 1
    out = capsys.readouterr().out
    assert 'Not completed: RuntimeError: mysqldump missing' in out and 'GRANT CREATE, DROP' in out
    real = r.engine
    real.dispose.assert_called()

