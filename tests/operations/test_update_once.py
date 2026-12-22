# /tests/operations/test_update_once.py
import pytest
from sqlalchemy import create_engine

update_once = pytest.importorskip('update_once', reason='the one-time update has already run and deleted itself')


def test_one_time_update_moves_the_key_and_deletes_itself(tmp_path, monkeypatch):
    from marketmirror.core import secrets
    from marketmirror.database.repository import Repository
    from marketmirror.operations import automation
    monkeypatch.setattr(secrets, 'ROOT', tmp_path)
    monkeypatch.setattr(update_once, 'ROOT', tmp_path)
    monkeypatch.delenv('MM_FRED_API_KEY', raising=False)
    repo = Repository(create_engine('sqlite://'))
    repo.initialize()
    automation.save(repo, 'fred_api', {'key': 'f' * 32})
    dump = tmp_path / 'backup.sql'
    dump.write_bytes(b'CREATE TABLE x (id int);\n-- Dump completed on 2026-12-22\n')
    script = tmp_path / 'update_once.py'
    script.write_text('copy')
    lines = []
    assert update_once.main(repo, make_backup=lambda: dump, show=lines.append, this_file=script) == 0
    assert secrets.fred_key(tmp_path) == 'f' * 32 and automation.load(repo, 'fred_api') in (None, {})
    assert not script.exists() and not any('f' * 32 in line for line in lines)


def test_one_time_update_stops_on_a_bad_backup(tmp_path, monkeypatch):
    from marketmirror.database.repository import Repository
    repo = Repository(create_engine('sqlite://'))
    repo.initialize()
    bad = tmp_path / 'backup.sql'
    bad.write_bytes(b'')
    script = tmp_path / 'update_once.py'
    script.write_text('copy')
    assert update_once.main(repo, make_backup=lambda: bad, show=lambda _: None, this_file=script) == 1
    assert script.exists()
