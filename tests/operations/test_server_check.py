# /tests/operations/test_server_check.py
# The server check prints the code version, the last startup failures and each database's structure against the design, never a password.
import runpy
import subprocess
import types
from pathlib import Path
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import StaticPool
from marketmirror.database.repository import Repository
from scripts import server_check


def fake_run(*args, **kwargs):
    return types.SimpleNamespace(stdout='abc1234 Update 38\n', stderr='1 passed\n')


def test_it_reports_startup_failures_structure_and_publishing(tmp_path):
    (tmp_path / 'db').mkdir(); (tmp_path / 'db' / '01_database_and_tables.sql').write_text('')
    q = tmp_path / 'runtime' / 'quality'; q.mkdir(parents=True)
    (q / 'startup-summary.txt').write_text('FINAL: BLOCKED')
    (q / 'critical.txt').write_text('tests/a.py::test_x PASSED\nFAILED tests/a.py::test_y\nE   AssertionError\n')
    repo = Repository(create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)); repo.initialize()
    with repo.engine.begin() as c:
        c.execute(text('CREATE TABLE leftover (id INTEGER)'))
        c.execute(text('CREATE VIEW old_view AS SELECT 1 AS x'))
    lines = []
    server_check.main(tmp_path, run=fake_run, connect=lambda url: repo, url_for=lambda test: make_url('mysql+pymysql://u:secret@db/mm'), out=lines.append)
    report = '\n'.join(lines)
    assert 'abc1234 Update 38' in report and "db folder: ['01_database_and_tables.sql']" in report
    assert '-- startup-summary.txt: FINAL: BLOCKED' in report and '-- critical-summary.txt: missing' in report
    assert 'FAILED tests/a.py::test_y' in report and 'test_x PASSED' not in report
    assert 'secret' not in report and 'url: mysql+pymysql://u:***@db/mm' in report
    assert 'MySQL version: not available' in report and "extra tables: ['leftover']" in report and "views: ['old_view']" in report
    assert '  admins: 1 rows' in report or '  admins: 0 rows' in report
    assert 'published data: nothing published yet' in report and report.count('==== ') == 5 and '1 passed' in report


def test_problems_are_reported_not_raised(tmp_path, monkeypatch):
    repo = Repository(create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)); repo.initialize()
    with repo.engine.begin() as c:
        c.execute(text('DROP TABLE dashboard_dismissals'))
        c.execute(text('ALTER TABLE events ADD COLUMN surprise INTEGER'))
        c.execute(text('CREATE TABLE plain AS SELECT * FROM alerts')); c.execute(text('DROP TABLE alerts')); c.execute(text('ALTER TABLE plain RENAME TO alerts'))
    from marketmirror.database import upgrade
    from marketmirror.data import prepared_market
    monkeypatch.setattr(upgrade, 'plan', lambda engine: (_ for _ in ()).throw(RuntimeError('cannot plan')))
    monkeypatch.setattr(repo, 'verify_integrity', lambda: (_ for _ in ()).throw(ValueError('broken')))
    monkeypatch.setattr(prepared_market, 'published', lambda r: {'version': 3, 'model_id': 'm', 'forecasts': {'home': [1, 2]}})
    lines = []
    server_check.database(repo, False, lines.append)
    report = '\n'.join(lines)
    assert "missing tables: ['dashboard_dismissals']" in report and "extra columns ['surprise']" in report and '0 foreign keys, expected' in report
    assert 'upgrade plan FAILED: RuntimeError cannot plan' in report and 'integrity check FAILED: ValueError broken' in report
    assert 'published version 3 | model m | forecast months 2' in report
    monkeypatch.setattr(prepared_market, 'published', lambda r: (_ for _ in ()).throw(KeyError('x')))
    lines.clear(); server_check.database(repo, False, lines.append)
    assert any(line.startswith('published data FAILED: KeyError') for line in lines)
    monkeypatch.setattr(upgrade, 'plan', lambda engine: [])
    monkeypatch.setattr(repo, 'verify_integrity', lambda: None)
    lines.clear(); server_check.database(repo, True, lines.append)
    assert 'upgrade plan: nothing to change (structure is current)' in lines and 'integrity check: OK' in lines and not any('published' in line for line in lines)
    lines.clear()
    server_check.main(tmp_path, run=fake_run, connect=lambda url: (_ for _ in ()).throw(ConnectionRefusedError('no server')),
                      url_for=lambda test: make_url('mysql+pymysql://u@db/mm'), out=lines.append)
    assert "db folder: missing" in lines and sum(line.startswith('COULD NOT CHECK: ConnectionRefusedError') for line in lines) == 2


def test_running_it_as_a_script(monkeypatch, capsys):
    monkeypatch.setattr(subprocess, 'run', fake_run)
    monkeypatch.setattr(Repository, 'connect', staticmethod(lambda url: (_ for _ in ()).throw(ConnectionRefusedError('no server'))))
    runpy.run_path(str(Path(server_check.__file__)), run_name='__main__')
    assert 'COULD NOT CHECK' in capsys.readouterr().out
