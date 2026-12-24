# /tests/database/test_model_store.py
# Saved models are split into the report's model tables and a details file beside the model, and read back unchanged.
import json
from pathlib import Path
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool
from marketmirror.database import model_store, design as d
from marketmirror.database.repository import Repository

SAMPLE = json.loads((Path(__file__).with_name('model_details_sample.json')).read_text())


@pytest.fixture
def repo():
    r = Repository(create_engine('sqlite://', poolclass=StaticPool))
    r.initialize()
    yield r
    r.engine.dispose()


def test_real_model_round_trips_and_is_normalized(repo):
    repo.candidate(dict(id='a' * 32, state='approved', artifact='runtime/models/x/weights.pt', metadata_json=SAMPLE))
    [m] = repo.models()
    assert m == {'id': 'a' * 32, 'state': 'approved', 'artifact': 'runtime/models/x/weights.pt', 'metadata_json': SAMPLE}
    lstm = repo.rows(select(d.lstm_versions))[0]
    assert lstm['seed'] == SAMPLE['seed'] and lstm['lookback'] == SAMPLE['lookback'] and lstm['train_through'] == SAMPLE['train_through']
    features = repo.rows(select(d.model_features).order_by(d.model_features.c.position))
    assert len(features) == len(SAMPLE['features']) and [f['mean'] for f in features] == SAMPLE['mean']
    assert repo.rows(select(d.version_decisions.c.decision))[0]['decision'] == 'approved'
    if SAMPLE.get('admin_tested') and SAMPLE.get('tested_at'):
        assert {r['check_code'] for r in repo.rows(select(d.acceptance_checks))} >= {'error_limit'}


@pytest.mark.parametrize('meta', [
    {},
    {'protocol': 'legacy'},
    {'eligible': 1, 'seed': 'abc', 'epochs': 2.5},                     # wrong types are kept as reports
    {'features': ['home', 'home'], 'mean': [1.0, 2.0]},                 # repeated input names
    {'features': ['home', 'rent'], 'mean': [1.0], 'sd': [1.0, 2.0]},    # a scaling list of the wrong length
    {'methods': {'home': {'method': 'lstm', 'extra': 1}}, 'note': None},
    {'methods': {'home': {'method': 'lstm'}, 'bad': 1}},
    {'protocol': 'five-v1', 'continued_from': None, 'seed': None, 'learning_rate': 0.001, 'hidden': 32},
])
def test_unusual_details_read_back_exactly(repo, meta):
    repo.candidate(dict(id='b' * 32, state='candidate', artifact='x', metadata_json=meta))
    assert repo.models()[0]['metadata_json'] == meta


def test_replacing_details_and_state_guard(repo):
    repo.candidate(dict(id='c' * 32, state='candidate', artifact='x', metadata_json=SAMPLE))
    changed = dict(SAMPLE, eligible=False, reason='changed', features=['home', 'rent'], mean=[0.5, 0.25], sd=[1.0, 2.0])
    with repo.engine.begin() as c:
        assert model_store.set_meta(c, 'c' * 32, changed, state='candidate') == 1
        assert model_store.set_meta(c, 'c' * 32, changed, state='approved') == 0
        assert model_store.set_meta(c, 'missing', changed) == 0
    assert repo.models()[0]['metadata_json'] == changed
    assert len(repo.rows(select(d.model_features))) == 2
    repo.candidate(dict(id='d' * 32, state='retired', artifact='y', metadata_json={'continued_from': 'c' * 32, 'protocol': 'five-v1'}))
    assert [m['id'] for m in repo.models()] == ['c' * 32, 'd' * 32]
    with repo.engine.connect() as c:
        assert model_store.load(c, ident='d' * 32)[0]['metadata_json']['continued_from'] == 'c' * 32
