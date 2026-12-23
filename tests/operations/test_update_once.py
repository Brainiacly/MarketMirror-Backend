# /tests/operations/test_update_once.py
"""The one-time December 2026 update: keeps sign-in, settings, market data, the model in use and the previous model with their test history; empties the rest; deletes itself."""
import importlib.util
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, insert, select
from sqlalchemy.pool import StaticPool

from marketmirror.core import config
from marketmirror.database import schema
from marketmirror.database.repository import Repository
from marketmirror.operations import automation
from marketmirror.security import auth

SCRIPT = Path(__file__).resolve().parents[2] / 'update_once.py'


def load_script():
    spec = importlib.util.spec_from_file_location('update_once_under_test', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def setup(tmp_path, monkeypatch):
    from marketmirror.forecasting import five_series
    monkeypatch.setattr(config, 'ROOT', tmp_path)
    monkeypatch.setattr(five_series, 'ROOT', tmp_path)
    repo = Repository(create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool))
    repo.initialize()
    auth.bootstrap(repo, 'ExamplePassword12!')
    models = tmp_path / 'runtime' / 'models'
    for ident, state, trained in (('a' * 32, 'approved', '2026-12-01'), ('b' * 32, 'candidate', '2026-12-02'), ('c' * 32, 'retired', '2026-11-01'),
                                  ('d' * 32, 'rejected', '2026-11-15'), ('e' * 32, 'retired', '2026-10-01')):
        folder = models / f'{trained}_{ident}'
        folder.mkdir(parents=True)
        (folder / 'weights.pt').write_bytes(b'w')
        repo.candidate(dict(id=ident, state=state, artifact=str((folder / 'weights.pt').relative_to(tmp_path)), metadata_json={'protocol': 'five-v1', 'trained_at': trained}))
    (models / 'left-over').mkdir()
    (tmp_path / 'runtime' / 'sweep').mkdir(parents=True)
    (tmp_path / 'runtime' / 'sweep' / 'best.json').write_text('{}')
    quality = tmp_path / 'runtime' / 'quality'
    quality.mkdir(parents=True)
    (quality / 'admin-jobs.log').write_text('old output')
    (quality / 'fred-usage.json').write_text('{}')
    (tmp_path / 'runtime' / 'backups').mkdir(parents=True)
    (tmp_path / 'runtime' / 'backups' / 'old.sql').write_text('kept')
    repo.event('admin', 'An old event')
    repo.survey('yes')
    automation.save(repo, 'loan_terms', {'offered': [15, 30]})
    now = datetime(2026, 12, 1)
    with repo.engine.begin() as c:
        c.execute(insert(schema.sources).values(key='home', url='https://example.org', retrieved_at=now, sha256='0' * 64))
        for ident in ('a' * 32, 'c' * 32, 'b' * 32):
            c.execute(insert(schema.forecast_runs).values(model_id=ident, series='home', generated_at=now, as_of='2026-11'))
        for status in ('pending', 'accepted'):
            c.execute(insert(schema.held_revisions).values(source='home', region='San Diego, CA', month='2020-01', old_value=1., new_value=2., detected_at=now, status=status))
    script_folder = tmp_path / 'app'
    (script_folder / 'tests' / 'operations').mkdir(parents=True)
    this_file = script_folder / 'update_once.py'
    this_file.write_text('one time')
    (script_folder / 'tests' / 'operations' / 'test_update_once.py').write_text('its test')

    def backup():
        dump = tmp_path / 'runtime' / 'backups' / 'before-update.sql'
        dump.write_bytes(b'CREATE TABLE x;\n-- Dump completed on 2026-12-22')
        return dump
    yield repo, backup, this_file, tmp_path
    repo.engine.dispose()


def rows(repo, table):
    with repo.engine.connect() as c:
        return c.execute(select(func.count()).select_from(schema.metadata.tables[table])).scalar_one()


def test_preview_changes_nothing(setup):
    repo, backup, this_file, root = setup
    said = []
    assert load_script().main(['--preview'], repo, backup, said.append, this_file=this_file) == 0
    assert 'Preview only: nothing was changed.' in said and any('model in use: aaaaaaaa' in s for s in said)
    assert any('other models (never used, rejected or older versions), with their forecasts and files: 3' in s for s in said)
    assert any('previous model, kept for Restore: cccccccc' in s for s in said)
    assert len(repo.models()) == 5 and rows(repo, 'events') > 0 and this_file.exists()


def test_a_wrong_word_stops_before_any_change(setup):
    repo, backup, this_file, root = setup
    said = []
    assert load_script().main([], repo, backup, said.append, ask=lambda _: 'no', this_file=this_file) == 1
    assert 'Stopped: nothing was changed.' in said and len(repo.models()) == 5 and this_file.exists()
    assert not (root / 'runtime' / 'backups' / 'before-update.sql').exists()


def test_update_keeps_sign_in_settings_data_and_live_model_then_deletes_itself(setup):
    repo, backup, this_file, root = setup
    admins = rows(repo, 'admins')
    said = []
    assert load_script().main([], repo, backup, said.append, ask=lambda _: 'RESET', this_file=this_file) == 0, said
    assert [m['id'] for m in repo.models()] == ['a' * 32, 'c' * 32]
    with repo.engine.connect() as c:
        assert sorted(c.execute(select(schema.forecast_runs.c.model_id)).scalars().all()) == ['a' * 32, 'c' * 32]
    assert rows(repo, 'admins') == admins and rows(repo, 'events') == 0 and rows(repo, 'surveys') == 0
    assert automation.load(repo, 'loan_terms') == {'offered': [15, 30]} and rows(repo, 'sources') == 1
    with repo.engine.connect() as c:
        assert c.execute(select(schema.held_revisions.c.status)).scalars().all() == ['pending']
    models = root / 'runtime' / 'models'
    assert sorted(p.name for p in models.iterdir()) == ['2026-11-01_' + 'c' * 32, '2026-12-01_' + 'a' * 32]
    assert not (root / 'runtime' / 'sweep').exists() and not (root / 'runtime' / 'quality' / 'admin-jobs.log').exists()
    assert (root / 'runtime' / 'quality' / 'fred-usage.json').exists() and (root / 'runtime' / 'backups' / 'old.sql').exists()
    assert not this_file.exists() and not (this_file.parent / 'tests' / 'operations' / 'test_update_once.py').exists()
    assert any('Backup: before-update.sql checked' in s for s in said) and said[-1].startswith('Update finished')
    assert any('previous model cccccccc kept, forecast test history of the kept models unchanged' in s for s in said)


def test_an_incomplete_backup_stops_the_update(setup):
    repo, _, this_file, root = setup
    bad = root / 'bad.sql'
    bad.write_bytes(b'')
    said = []
    assert load_script().main(['--yes'], repo, lambda: bad, said.append, this_file=this_file) == 1
    assert any('looks incomplete' in s for s in said) and len(repo.models()) == 5 and this_file.exists()


def test_two_models_in_use_stops_the_update(setup):
    repo, backup, this_file, root = setup
    with repo.engine.begin() as c:
        c.execute(schema.models.update().where(schema.models.c.id == 'b' * 32).values(state='approved'))
    said = []
    assert load_script().main(['--yes'], repo, backup, said.append, this_file=this_file) == 1
    assert any('More than one model' in s for s in said) and len(repo.models()) == 5
