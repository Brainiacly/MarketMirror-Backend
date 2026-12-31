# /tests/forecasting/test_model_files.py
import hashlib
import io
import json
import zipfile
from datetime import datetime, timedelta, timezone
import pytest
from sqlalchemy import create_engine
from marketmirror.database import model_store
from marketmirror.database.repository import Repository
from marketmirror.forecasting import model_files as mf


def make_repo():
    repo = Repository(create_engine('sqlite://'))
    repo.initialize()
    return repo


def save_model(repo, root, version, state, days_old):
    trained = (datetime.now(timezone.utc) - timedelta(days=days_old)).isoformat()
    place = root / 'runtime' / 'models' / f'model_{version}'
    place.mkdir(parents=True)
    weights = b'weights-' + version.encode()
    (place / 'weights.pt').write_bytes(weights)
    (place / 'training-data.json').write_text('{"months": []}')
    meta = {'protocol': 'five-v1', 'trained_at': trained, 'artifact_sha256': hashlib.sha256(weights).hexdigest(),
            'training_data_path': f'runtime/models/model_{version}/training-data.json'}
    (place / 'metadata.json').write_text(json.dumps(meta))
    (place / 'checkpoints').mkdir()
    (place / 'checkpoints' / 'epoch-000001.pt').write_bytes(b'x' * 100)
    with repo.engine.begin() as c:
        model_store.add(c, version, state, f'runtime/models/model_{version}/weights.pt', meta)


@pytest.fixture
def library(tmp_path):
    repo = make_repo()
    for letter, state, days in (('a', 'approved', 5), ('b', 'retired', 50), ('c', 'retired', 200), ('d', 'candidate', 300), ('e', 'rejected', 120), ('f', 'candidate', 1)):
        save_model(repo, tmp_path, letter * 32, state, days)
    # Each model was replaced as long ago as it was trained, so the 90-day keep (NFR-BRS-02) applies only where it should.
    from datetime import datetime, timedelta
    from sqlalchemy import update
    from marketmirror.database.design import version_decisions as vd
    with repo.engine.begin() as c:
        for letter, days in (('b', 50), ('c', 200)):
            c.execute(update(vd).where(vd.c.version_id == letter * 32).values(decided_at=datetime.utcnow() - timedelta(days=days)))
    (tmp_path / 'runtime' / 'models' / 'leftover_from_a_failed_run').mkdir()
    (tmp_path / 'runtime' / 'models' / 'leftover_from_a_failed_run' / 'weights.pt').write_bytes(b'z' * 50)
    return repo, tmp_path


def test_sizes_protected_models_and_files_with_no_record(library):
    repo, root = library
    stock = mf.inventory(repo, root)
    rows = {r['id'][0]: r for r in stock['models']}
    assert rows['a']['protected'] and rows['b']['protected'] and not rows['c']['protected']
    assert all(r['bytes'] > 100 for r in rows.values())
    assert [o['name'] for o in stock['orphans']] == ['leftover_from_a_failed_run']
    assert stock['total'] == sum(r['bytes'] for r in rows.values()) + 50
    assert mf.remove_orphan_folders(repo, ['leftover_from_a_failed_run', '../outside', 'model_' + 'c' * 32], root) == ['leftover_from_a_failed_run']
    assert (root / 'runtime' / 'models' / ('model_' + 'c' * 32)).is_dir()


def test_bulk_delete_refuses_the_model_in_use_and_the_previous_one(library):
    repo, _ = library
    with pytest.raises(ValueError, match='cannot be deleted'):
        mf.delete_many(repo, ['a' * 32, 'c' * 32])
    with pytest.raises(ValueError):
        mf.delete_many(repo, ['not-a-version'])
    mf.delete_many(repo, ['c' * 32, 'e' * 32])
    assert sorted(m['id'][0] for m in repo.models()) == ['a', 'b', 'd', 'f']


def test_export_then_import_as_a_candidate_that_must_be_tested_again(library, tmp_path_factory):
    repo, root = library
    payload = mf.export_zip(repo, ['b' * 32], root)
    names = zipfile.ZipFile(io.BytesIO(payload)).namelist()
    assert f"{'b' * 32}/manifest.json" in names and not any('checkpoints' in n for n in names)
    other_root = tmp_path_factory.mktemp('other')
    other = make_repo()
    assert mf.import_zip(other, payload, other_root) == ['b' * 32]
    record = other.models()[0]
    assert record['state'] == 'candidate' and record['metadata_json']['admin_tested'] is False and record['metadata_json']['eligible'] is False
    assert 'Test it again' in record['metadata_json']['reason']
    assert (mf.folder_of(record, other_root) / 'weights.pt').read_bytes() == b'weights-' + b'b' * 32
    with pytest.raises(ValueError, match='already saved'):
        mf.import_zip(other, payload, other_root)


def test_import_rejects_changed_or_unexpected_files(library, tmp_path_factory):
    repo, root = library
    payload = mf.export_zip(repo, ['d' * 32], root)
    source = zipfile.ZipFile(io.BytesIO(payload))
    changed = io.BytesIO()
    with zipfile.ZipFile(changed, 'w') as out:
        for name in source.namelist():
            data = source.read(name)
            out.writestr(name, b'tampered' if name.endswith('weights.pt') else data)
    with pytest.raises(ValueError, match='checksum'):
        mf.import_zip(make_repo(), changed.getvalue(), tmp_path_factory.mktemp('x'))
    sneaky = io.BytesIO()
    with zipfile.ZipFile(sneaky, 'w') as out:
        out.writestr('../../evil.py', b'print(1)')
    with pytest.raises(ValueError, match='Unexpected file'):
        mf.import_zip(make_repo(), sneaky.getvalue(), tmp_path_factory.mktemp('y'))
    with pytest.raises(ValueError, match='not a Market Mirror'):
        mf.import_zip(make_repo(), b'not a zip', tmp_path_factory.mktemp('z'))


def test_automatic_cleanup_is_off_until_turned_on_and_keeps_what_it_must(library):
    repo, _ = library
    assert mf.cleanup_settings(repo)['enabled'] is False
    assert mf.run_cleanup(repo) == []
    with pytest.raises(ValueError):
        mf.save_cleanup(repo, {'enabled': 'true', 'keep': '0', 'older_than_days': '30', 'every_days': '7'})
    mf.save_cleanup(repo, {'enabled': 'true', 'keep': '1', 'older_than_days': '100', 'every_days': '7'})
    assert sorted(v[0] for v in mf.cleanup_candidates(repo, mf.cleanup_settings(repo))) == ['c', 'd', 'e']
    removed = mf.run_cleanup(repo)
    assert sorted(v[0] for v in removed) == ['c', 'd', 'e']
    assert sorted(m['id'][0] for m in repo.models()) == ['a', 'b', 'f']
    assert mf.run_cleanup(repo) == []


def rebuilt(payload, change=None, add=None, drop=None):
    """The export again, with one file changed, added or left out."""
    source = zipfile.ZipFile(io.BytesIO(payload))
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as z:
        for name in source.namelist():
            if drop and name.endswith(drop):
                continue
            data = source.read(name)
            z.writestr(name, change(name, data) if change else data)
        for name, data in (add or {}).items():
            z.writestr(name, data)
    return out.getvalue()


def test_import_refuses_big_empty_incomplete_or_mismatched_exports(library, tmp_path_factory, monkeypatch):
    repo, root = library
    v = 'd' * 32
    payload = mf.export_zip(repo, [v], root)
    fresh = lambda: (make_repo(), tmp_path_factory.mktemp('i'))
    monkeypatch.setattr(mf, 'MAX_IMPORT_BYTES', 10)
    with pytest.raises(ValueError, match='larger than 200 MB'):
        mf.import_zip(*fresh()[:1], payload, fresh()[1])
    monkeypatch.undo()
    empty = io.BytesIO()
    with zipfile.ZipFile(empty, 'w') as z:
        z.writestr(zipfile.ZipInfo(f'{v}/'), b'')
    with pytest.raises(ValueError, match='has no models'):
        mf.import_zip(make_repo(), empty.getvalue(), tmp_path_factory.mktemp('e'))
    with pytest.raises(ValueError, match='incomplete in this export'):
        mf.import_zip(make_repo(), rebuilt(payload, drop='weights.pt'), tmp_path_factory.mktemp('w'))
    with pytest.raises(ValueError, match='does not match its checksum'):
        mf.import_zip(make_repo(), rebuilt(payload, change=lambda n, d: json.dumps(dict(json.loads(d), files={'checkpoint.pt': 'x'})).encode() if n.endswith('manifest.json') else d), tmp_path_factory.mktemp('m'))
    # Details that name other weights than the ones in the file.
    def other_weights(name, data):
        if name.endswith('metadata.json'):
            return json.dumps(dict(json.loads(data), artifact_sha256='0' * 64)).encode()
        if name.endswith('manifest.json'):
            body = json.loads(data)
            body['files'].pop('metadata.json', None)
            return json.dumps(body).encode()
        return data
    with pytest.raises(ValueError, match='weights do not match the model details'):
        mf.import_zip(make_repo(), rebuilt(payload, change=other_weights), tmp_path_factory.mktemp('d'))


def test_cleanup_skips_unknown_dates_waits_its_turn_and_sizes_read_plainly(library):
    repo, root = library
    assert mf.readable(5 * 1024 ** 4) == '5,120.0 GB' and mf.readable(10) == '10 bytes'
    mf.save_cleanup(repo, {'enabled': 'true', 'keep': '1', 'older_than_days': '100', 'every_days': '7'})
    from marketmirror.database import model_store
    with repo.engine.begin() as c:
        model_store.add(c, '7' * 32, 'retired', 'runtime/models/x/weights.pt', {'protocol': 'five-v1', 'trained_at': '0000-not-a-date'})
    save_model(repo, root, '6' * 32, 'retired', 2)
    picked = mf.cleanup_candidates(repo, dict(mf.cleanup_settings(repo), keep=0))
    assert '7' * 32 not in picked and '6' * 32 not in picked, 'an unknown date and a model too young are both kept'
    now = datetime.now(timezone.utc)
    mf.run_cleanup(repo, now=now)
    assert mf.run_cleanup(repo, now=now + timedelta(days=1)) == [], 'not due again yet'
    assert mf.run_cleanup(repo, now=now + timedelta(days=8)) == [], 'due, but nothing left to remove'
    # Only listed leftover folders are removed, and only inside the models folder.
    assert mf.remove_orphan_folders(repo, ['leftover_from_a_failed_run', 'model_' + 'a' * 32, '..'], root) == ['leftover_from_a_failed_run']
    assert mf.run_cleanup(repo, now=now + timedelta(days=9), force=True) == []
    # A folder listed a moment ago but gone now is skipped.
    real = mf.inventory
    mf_inventory = lambda repo, root=None: dict(real(repo, root), orphans=[{'name': 'gone', 'bytes': 0}])
    import unittest.mock
    with unittest.mock.patch.object(mf, 'inventory', mf_inventory):
        assert mf.remove_orphan_folders(repo, ['gone'], root) == []
    assert mf.inventory(repo, root / 'nowhere')['orphans'] == []
