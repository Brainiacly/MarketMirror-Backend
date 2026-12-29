# /tests/operations/test_backup_tools.py
"""Backups without MySQL: the dump, its database note and reason, the encrypted second copy and its failures, old-file cleanup and disk use."""
import gzip
import os
import time
import pytest
from sqlalchemy import create_engine
from marketmirror.operations import backup_tools as bt
from marketmirror.database.repository import Repository
import marketmirror.core.config as config


@pytest.fixture
def home(tmp_path, monkeypatch):
    root = tmp_path / 'root'
    (root / 'runtime').mkdir(parents=True)
    monkeypatch.setattr(bt, 'ROOT', root)
    monkeypatch.setenv('MM_DB_PASSWORD', 'pw')
    monkeypatch.setenv('MM_DB_USER', 'mm')
    url = f'sqlite:///{tmp_path / "db.sqlite"}'
    repo = Repository(create_engine(url))
    repo.initialize()
    repo.engine.dispose()
    monkeypatch.setattr(config, 'database_url', lambda test=False: url)
    dumps = []

    def run(cmd, env=None, stdout=None, check=None, timeout=None, **kw):
        dumps.append(cmd)
        stdout.write(b'CREATE TABLE t (a int);\n-- Dump completed on 2026-12-28\n')
    monkeypatch.setattr(bt.subprocess, 'run', run)
    return root, url, dumps


def test_a_backup_is_dumped_noted_with_its_reason_and_old_ones_are_cleared(home):
    root, url, dumps = home
    folder = root / 'runtime' / 'backups'
    folder.mkdir(parents=True)
    old, kept = folder / 'old.sql', folder / 'rebuild-old.sql'
    for f in (old, kept):
        f.write_text('x')
        os.utime(f, (time.time() - 100 * 86400,) * 2)
    dest = bt.backup('before restoring')
    assert dest.is_file() and bt.complete(dest) and not old.exists() and kept.exists() and dumps[0][0] == 'mysqldump'
    assert bt.reasons() == {dest.name: 'before restoring'}
    repo = Repository(create_engine(url))
    from marketmirror.database.design import backups
    from sqlalchemy import select
    row = repo.rows(select(backups))[0]
    repo.engine.dispose()
    assert row['sha256'] == bt.digest(dest) and row['verified_at'] is not None and row['path'] == 'runtime/backups/' + dest.name


def test_an_empty_dump_is_refused_and_leaves_no_file(home, monkeypatch):
    root, _, _ = home
    monkeypatch.setattr(bt.subprocess, 'run', lambda *a, **k: None)
    with pytest.raises(RuntimeError, match='Empty backup'):
        bt.backup()
    assert not list((root / 'runtime' / 'backups').iterdir())


def test_notes_and_reasons_never_break_a_backup(home, monkeypatch, tmp_path):
    monkeypatch.setattr(config, 'database_url', lambda test=False: (_ for _ in ()).throw(ValueError('no account')))
    outside = tmp_path / 'elsewhere.sql'
    outside.write_text('-- Dump completed')
    bt.record(outside, None, 'why')
    assert bt.reasons() == {}
    assert bt.complete(tmp_path / 'missing.sql') is False


def test_the_encrypted_second_copy_and_each_way_it_can_fail(home, monkeypatch, tmp_path):
    from cryptography.fernet import Fernet
    root, url, _ = home
    synced = tmp_path / 'synced'
    synced.mkdir()
    key = Fernet.generate_key()
    monkeypatch.setenv('MM_SECONDARY_BACKUP_ENABLED', 'true')
    monkeypatch.setenv('MM_BACKUP_DIR', str(synced))
    monkeypatch.setenv('MM_BACKUP_KEY', key.decode())
    dest = bt.backup()
    copy = synced / (dest.name + '.gz.fernet')
    assert gzip.decompress(Fernet(key).decrypt(copy.read_bytes())) == dest.read_bytes()
    # Each failure is a warning and an event; the local copy is always kept.
    monkeypatch.delenv('MM_BACKUP_KEY')
    with pytest.warns(UserWarning, match='Secondary backup failed: ValueError'):
        assert bt.backup().is_file()
    monkeypatch.setenv('MM_BACKUP_DIR', str(root / 'runtime'))
    with pytest.warns(UserWarning, match='ValueError'):
        bt.backup()
    monkeypatch.setenv('MM_BACKUP_DIR', str(synced))
    monkeypatch.setenv('MM_BACKUP_KEY', key.decode())
    monkeypatch.setattr(bt, 'digest', lambda path: 'different')
    with pytest.warns(UserWarning, match='RuntimeError'):
        bt.backup()
    repo = Repository(create_engine(url))
    from marketmirror.database.design import events
    from sqlalchemy import select
    assert sum(1 for r in repo.rows(select(events)) if r['category'] == 'backup_failed') == 3
    repo.engine.dispose()
    # With no database at all the failure is still only a warning.
    monkeypatch.setattr(config, 'database_url', lambda test=False: (_ for _ in ()).throw(ValueError('none')))
    with pytest.warns(UserWarning):
        bt.backup()


def test_deleting_keeps_a_verified_copy_and_storage_survives_a_disk_error(home, monkeypatch):
    root, _, _ = home
    folder = root / 'runtime' / 'backups'
    folder.mkdir(parents=True)
    good, partial, newest = folder / 'a.sql', folder / 'b.sql', folder / 'c.sql'
    good.write_text('-- Dump completed')
    partial.write_text('half')
    newest.write_text('half')
    for i, f in enumerate((partial, good, newest)):
        os.utime(f, (1000 + i,) * 2)
    with pytest.raises(ValueError, match='latest verified backup is kept'):
        bt.delete_backup('a.sql')
    bt.delete_backup('b.sql')
    assert not partial.exists()
    newest.unlink()
    good.write_text('half')
    extra = folder / 'd.sql'
    extra.write_text('half')
    os.utime(extra, (500,) * 2)
    bt.delete_backup('d.sql')
    monkeypatch.setattr(bt.shutil, 'disk_usage', lambda p: (_ for _ in ()).throw(OSError('gone')))
    assert bt.storage()['free'] is None


def test_a_daily_backup_is_made_only_when_the_database_changed(home, monkeypatch):
    from datetime import datetime, timedelta, timezone
    root, url, dumps = home
    folder = root / 'runtime' / 'backups'
    now = datetime.now(timezone.utc)
    first = bt.daily_backup(now)
    assert first is not None and first.exists() and len(dumps) == 1, 'no backup yet: one is made'
    assert bt.daily_backup(now) is None and len(dumps) == 1, 'checked today already'
    later = now + timedelta(days=1, minutes=1)
    for f in (first, folder / '.daily-checked'):
        os.utime(f, (now.timestamp(), now.timestamp()))
    assert bt.daily_backup(later) is None and len(dumps) == 2 and len(bt.available_backups()) == 1, 'a day later, same data: the copy is not kept'
    os.utime(folder / '.daily-checked', (now.timestamp(), now.timestamp()))

    def changed(cmd, env=None, stdout=None, check=None, timeout=None, **kw):
        dumps.append(cmd)
        stdout.write(b'CREATE TABLE t (a int);\nINSERT INTO t VALUES (1);\n-- Dump completed on 2026-12-30\n')
    monkeypatch.setattr(bt.subprocess, 'run', changed)
    made = bt.daily_backup(later)
    assert made is not None and len(bt.available_backups()) == 2 and bt.reasons()[made.name].startswith('daily: the database changed')
    assert bt.content_digest(first) != bt.content_digest(made)
