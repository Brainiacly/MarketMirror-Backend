# /tests/data/test_indicator_downloads.py
"""Indicator downloads: only some, stop part way, recently downloaded, values out of range, nothing new, a failure, and unreadable lists."""
import hashlib
import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from marketmirror.data import indicators, maintenance, guardrails
from marketmirror.database.repository import Repository, now


class Adapter:
    def __init__(self, key, values, fail=False):
        self.key, self.values, self.fail = key, values, fail

    def download(self):
        if self.fail:
            raise RuntimeError('site down\nretry later')
        return repr(self.values).encode()

    def parse(self, raw):
        return [{'source': self.key, 'region': 'US', 'month': f'2020-{i + 1:02d}', 'value': v} for i, v in enumerate(self.values)]

    def record(self, raw):
        return {'key': self.key, 'url': 'https://example.com/' + self.key, 'retrieved_at': now(), 'sha256': hashlib.sha256(raw).hexdigest()}


@pytest.fixture
def repo(monkeypatch, tmp_path):
    r = Repository(create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False}))
    r.initialize()
    monkeypatch.setattr('marketmirror.core.config.ROOT', tmp_path)
    yield r
    indicators.install(r)
    r.engine.dispose()


def test_download_paths(repo, monkeypatch):
    b = next(i.key for i in indicators.BUILT_IN if not i.retired and i.key in guardrails.RANGES)
    a, c, d, e = [i.key for i in indicators.BUILT_IN if not i.retired and i.key != b][:4]
    low, high = guardrails.RANGES[b]
    adapters = [Adapter(a, [1.0, 2.0]), Adapter(b, [high * 10 + 1, (low + high) / 2 or 1.0]),
                Adapter(c, [3.0]), Adapter(d, [1.0], fail=True), Adapter(e, [4.0])]
    monkeypatch.setattr(indicators, 'adapters', lambda: adapters)
    monkeypatch.setattr(maintenance, 'recently_downloaded', lambda repo, key: key == c)
    backups, said = [], []
    result = indicators.download(repo, progress=said.append, backup_fn=lambda: backups.append(1), only={a, b, c, d})
    assert result[a] == 2 and result[c] == -1 and result[d] is None and e not in result and backups == [1]
    assert any('outside the usual range were left out' in s for s in said) and any('failed (RuntimeError: site down retry later)' in s for s in said)
    # The same files again: nothing new is stored and no backup is made.
    again = indicators.download(repo, progress=said.append, backup_fn=lambda: backups.append(2), only={a}, force=True)
    assert again[a] == 2 and backups == [1] and any('no new data' in s for s in said)
    # Stopped before the first: nothing is downloaded.
    assert indicators.download(repo, progress=said.append, backup_fn=lambda: None, stop_requested=lambda: True) == {}
    # Every value out of range is a failure; the stored data stays.
    adapters[:] = [Adapter(b, [high * 10 + 1])]
    assert indicators.download(repo, progress=said.append, backup_fn=lambda: None, force=True)[b] is None
    with pytest.raises(ValueError, match='no values'):
        indicators.check([], a)


def test_default_backup_and_lists_that_cannot_be_read(repo, monkeypatch):
    called = []
    monkeypatch.setattr(maintenance, 'backup', lambda: called.append(1))
    key = indicators.BUILT_IN[0].key
    monkeypatch.setattr(indicators, 'adapters', lambda: [Adapter(key, [1.0])])
    monkeypatch.setattr(maintenance, 'recently_downloaded', lambda repo, key: False)
    indicators.download(repo, progress=lambda s: None, force=True)
    assert called == [1] and indicators.available(repo)[key]['months'] == 1

    class Broken:
        def rows(self, query):
            raise RuntimeError('db down')
    assert indicators.install(Broken()) == indicators.INDICATORS
    monkeypatch.setattr(indicators, 'install', lambda repo: None)
    assert indicators.available(Broken()) == {}


def test_maintenance_edges(repo, monkeypatch):
    from marketmirror.operations import automation

    class Broken:
        def snapshot(self):
            raise RuntimeError('db down')
    assert maintenance.recently_downloaded(Broken(), 'home') is False
    with pytest.raises(ValueError, match='must be numbers'):
        maintenance.save_revision_limits(repo, {'share_percent': 'lots'})
    automation.save(repo, maintenance.LIMITS_KEY, {'share': 0.5, 'stock_points': 0.02})
    monkeypatch.setattr(automation, 'load', lambda r, key: {'share': 'odd', 'stock_points': -1})
    assert maintenance.revision_limits(repo) == maintenance.revision_limits(None)
    monkeypatch.undo()
    # A revision for a month that is not stored is not held; nothing to hold means nothing is written.
    maintenance.hold(repo, [{'source': 'home', 'month': '1999-01', 'old_value': 1.0, 'new_value': 2.0}])
    maintenance.hold_backfills(repo, [])
    assert maintenance.pending_revisions(repo) == []
    with pytest.raises(maintenance.DownloadCancelled):
        maintenance.refresh(repo, providers=[object()], stop_requested=lambda: True)
