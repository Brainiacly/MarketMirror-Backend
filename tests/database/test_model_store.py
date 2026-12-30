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


def test_odd_details_files_tests_and_removing_a_model_with_runs_and_tests(repo, tmp_path, monkeypatch):
    from datetime import datetime
    from sqlalchemy import delete, insert
    monkeypatch.setattr(model_store, '_root', lambda: tmp_path / 'runtime' / 'models')
    ident = 'e' * 32
    # A details file that cannot be read counts as no details.
    folder = tmp_path / 'runtime' / 'models' / ident
    folder.mkdir(parents=True)
    (folder / 'details.json').write_text('{broken')
    assert model_store._read_details(ident) == {}
    # A test time that cannot be read records no test; inputs the database does not know are kept in the file.
    repo.candidate(dict(id=ident, state='candidate', artifact='w.pt', metadata_json={'admin_tested': True, 'tested_at': 'soon', 'methods': {'home': {}},
                                                                                     'features': ['nope'], 'mean': [0.0], 'sd': [1.0]}))
    assert repo.rows(select(d.evaluations)) == [] and repo.models()[0]['metadata_json']['features'] == ['nope']
    # A test without its periods, with an unknown series, a missing error and a non-yes/no check.
    tested = {'admin_tested': True, 'tested_at': '2026-01-02T03:04:05', 'artifact_reproduced': 'maybe',
              'methods': {'ghost': {'lstm_error': 1.0}, 'home': {'method': 'lstm', 'lstm_error': 'n/a'}}}
    repo.candidate(dict(id='f' * 32, state='candidate', artifact='w.pt', metadata_json=tested))
    assert len(repo.rows(select(d.evaluations))) == 1 and repo.rows(select(d.test_periods)) == [] and repo.rows(select(d.evaluation_errors)) == []
    assert [c['check_code'] for c in repo.rows(select(d.acceptance_checks))] == ['error_limit']
    # With full periods, an unknown series is skipped and a missing error is left out.
    full = dict(tested, tested_at='2026-02-02T03:04:05', train_through='2010-12', validation_through='2015-12', last_month='2020-12',
                methods={'ghost': {'lstm_error': 1.0}, 'home': {'lstm_error': 2.0, 'baseline_error': 'n/a'}})
    repo.candidate(dict(id='9' * 32, state='candidate', artifact='w.pt', metadata_json=full))
    assert len(repo.rows(select(d.evaluation_errors))) == 1
    # Table 28: the held-out errors at every tested horizon, the downturn and each earlier test period are all stored (NFR-MOD-03).
    every = dict(full, tested_at='2026-02-03T03:04:05',
                 methods={'home': {'method': 'lstm', 'lstm_error': 2.0, 'baseline_error': 3.0, 'horizon_months': 12, 'test_origins': 13,
                                   'horizons': [{'horizon_months': 12, 'lstm_error': 2.0, 'baseline_error': 3.0, 'origins': 13},
                                                {'horizon_months': 24, 'lstm_error': 4.0, 'baseline_error': 5.0, 'origins': 1},
                                                {'horizon_months': 7, 'lstm_error': 1.0, 'baseline_error': 1.0, 'origins': 1}]},
                          'ghost': {'horizons': [{'horizon_months': 24, 'lstm_error': 1.0}]}},
                 downturn_evaluation={'first': '2008-04', 'last': '2009-03', 'series': {'home': {'lstm': 6.0, 'statistical': 7.0, 'horizon_months': 12, 'months': 12},
                                                                                       'ghost': {'lstm': 1.0}}},
                 past_periods={'periods': [{'first': '2016-01', 'last': '2017-12', 'series': {'home': {'lstm': 2.5, 'baseline': 'n/a', 'horizon_months': 99, 'origins': 13}}},
                                           {'first': None, 'last': '2015-12', 'series': {}}]})
    repo.candidate(dict(id='7' * 32, state='candidate', artifact='w.pt', metadata_json=every))
    ev = max(r['evaluation_id'] for r in repo.rows(select(d.evaluations)))
    periods = {r['period_no']: r for r in repo.rows(select(d.test_periods).where(d.test_periods.c.evaluation_id == ev))}
    assert sorted(periods) == [1, 2, 3, 4] and periods[3]['is_downturn'] and not periods[4]['is_downturn'] and periods[4]['role'] == 'test'
    errs = repo.rows(select(d.evaluation_errors).where(d.evaluation_errors.c.evaluation_id == ev))
    assert sorted((e['period_no'], e['horizon_months'], e['error']) for e in errs) == [(2, 12, 2.0), (2, 12, 3.0), (2, 24, 4.0), (2, 24, 5.0), (3, 12, 6.0), (3, 12, 7.0), (4, 12, 2.5)]
    # No acceptance policy: the test is not recorded.
    with repo.engine.begin() as c:
        c.execute(delete(d.acceptance_policies))
    repo.candidate(dict(id='8' * 32, state='candidate', artifact='w.pt', metadata_json=dict(tested, tested_at='2026-03-02T03:04:05')))
    assert len(repo.rows(select(d.evaluations))) == 3
    # Removing a model clears its forecast runs and tests; a folder that cannot be removed stays.
    with repo.engine.begin() as c:
        run = c.execute(insert(d.forecast_runs).values(made_with='9' * 32, version_id='9' * 32, series_id=1, data_date='2020-12', generated_at=datetime(2026, 1, 1))).inserted_primary_key[0]
        (tmp_path / 'runtime' / 'models' / ('9' * 32)).mkdir(parents=True, exist_ok=True)
        (tmp_path / 'runtime' / 'models' / ('9' * 32) / 'weights.pt').write_text('w')
        model_store.remove(c, '9' * 32)
        assert c.execute(select(d.forecast_runs).where(d.forecast_runs.c.run_id == run)).first() is None
        assert c.execute(select(d.evaluations).where(d.evaluations.c.candidate_version_id == '9' * 32)).first() is None
        (tmp_path / 'runtime' / 'models' / ('8' * 32)).mkdir(parents=True, exist_ok=True)
        (tmp_path / 'runtime' / 'models' / ('8' * 32) / 'weights.pt').write_text('w')
        model_store.mark_deleted(c, '8' * 32)
    assert (tmp_path / 'runtime' / 'models' / ('8' * 32) / 'weights.pt').exists()



def test_removing_one_of_two_models_trained_on_the_same_file_keeps_the_file_record(repo):
    shared = {'protocol': 'five-v1', 'training_data_path': 'runtime/models/x/training-data.json', 'training_data_sha256': 'f' * 64}
    repo.candidate(dict(id='1' * 32, state='candidate', artifact='runtime/models/x/w1.pt', metadata_json=shared))
    repo.candidate(dict(id='2' * 32, state='candidate', artifact='runtime/models/x/w2.pt', metadata_json=shared))
    with repo.engine.begin() as c:
        model_store.remove(c, '1' * 32)
    assert len(repo.rows(select(d.training_datasets))) == 1
    with repo.engine.begin() as c:
        model_store.remove(c, '2' * 32)
    assert repo.rows(select(d.training_datasets)) == []
