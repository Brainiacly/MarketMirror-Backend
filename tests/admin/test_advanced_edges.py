# /tests/admin/test_advanced_edges.py
"""Settings > Maintenance, Danger zone: resetting nothing, clearing models with their folders, and a purge that removes files and checks itself."""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from marketmirror.admin import advanced
from marketmirror.database.repository import Repository
from marketmirror.security import auth


@pytest.fixture
def repo(tmp_path, monkeypatch):
    r = Repository(create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False}))
    r.initialize()
    auth.bootstrap(r, 'A-long-test-password-2026')
    monkeypatch.setattr(advanced, 'ROOT', tmp_path)
    yield r
    r.engine.dispose()


def models_folder(tmp_path):
    root = tmp_path / 'runtime' / 'models'
    (root / 'a').mkdir(parents=True)
    (root / 'b').mkdir()
    (root / 'note.txt').write_text('not a model folder')
    return root


def test_reset_needs_a_group_and_resets_the_site_pictures(repo, monkeypatch):
    with pytest.raises(ValueError, match='Choose at least one group'):
        advanced.reset(repo, ['nothing'])
    from marketmirror.web import page_items
    called = []
    monkeypatch.setattr(page_items, 'reset', lambda r: called.append(r))
    assert advanced.reset(repo, ['site']) and called == [repo]


def test_clearing_models_removes_their_folders_and_republishes(repo, tmp_path, monkeypatch):
    root = models_folder(tmp_path)
    from marketmirror.data import prepared_market
    published, said = [], []
    monkeypatch.setattr(prepared_market, 'prepare', lambda r, progress: published.append(r))
    assert advanced.clear_models(repo, progress=said.append) == 0
    assert sorted(p.name for p in root.iterdir()) == ['note.txt'] and published and 'Removed 0 models and 2 model folders' in said


def test_a_purge_removes_folders_scans_and_logs_and_refuses_an_incomplete_result(repo, tmp_path, monkeypatch):
    root = models_folder(tmp_path)
    (tmp_path / 'runtime' / 'sweep').mkdir(parents=True)
    quality = tmp_path / 'runtime' / 'quality'
    quality.mkdir(parents=True)
    (quality / 'pipeline.log').write_text('x')
    assert advanced.purge_database(repo, 'admin') == {'admins': 1, 'model_folders': 2}
    assert not (tmp_path / 'runtime' / 'sweep').exists() and not (quality / 'pipeline.log').exists() and (root / 'note.txt').exists()
    with pytest.raises(RuntimeError, match='did not finish as expected'):
        advanced.purge_database(repo, 'someone-else')
