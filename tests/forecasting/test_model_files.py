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
