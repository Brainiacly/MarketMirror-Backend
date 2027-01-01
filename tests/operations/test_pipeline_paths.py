# /tests/operations/test_pipeline_paths.py
# The data and model workflow's other paths: held job locks, indicator downloads, the monthly schedule (a due or missed download runs
# before training, or training waits for one already running), one-off training settings, missing inputs and automatic testing turned off.
import json
from datetime import datetime, timezone
from unittest.mock import Mock
import pytest
from filelock import FileLock, Timeout
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from marketmirror.database.repository import Repository
from marketmirror.operations import pipeline, automation
from marketmirror.forecasting import five_series
from marketmirror.forecasting.training_settings import TrainingSettings


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, 'ROOT', tmp_path)
    monkeypatch.setattr(pipeline, 'JOBS', tmp_path / 'runtime' / 'jobs')
    return tmp_path


@pytest.fixture
def repo():
    r = Repository(create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)); r.initialize(); return r


def test_held_job_locks_are_listed_and_a_lock_file_already_gone_is_fine(root):
    jobs = root / 'runtime' / 'jobs'; jobs.mkdir(parents=True)
    (jobs / 'old.lock').write_text('')  # left behind by a finished job: not held
    held = FileLock(str(jobs / 'train-1.lock')); held.acquire()
    try:
        assert pipeline.model_jobs_running() == ['train-1']
        with pytest.raises(Timeout, match='train-1'):
            with pipeline.exclusive():
                pass
    finally:
        held.release()
    with pipeline.model_job('test-2'):
        (jobs / 'test-2.lock').unlink()
    assert not (jobs / 'test-2.lock').exists()


def test_a_failed_national_update_does_not_stop_the_data_update(root, monkeypatch):
    said = []
    monkeypatch.setattr(pipeline, 'refresh', lambda *a, **k: None)
    from marketmirror.data import prepared_market
    from marketmirror.core import secrets
    from marketmirror.finance import national_values
    monkeypatch.setattr(prepared_market, 'prepare', lambda *a, **k: None)
    monkeypatch.setattr(secrets, 'is_set', lambda key, root=None: True)
    monkeypatch.setattr(national_values, 'refresh', lambda *a, **k: (_ for _ in ()).throw(ConnectionError()))
    pipeline.update_data(Mock(), said.append)
    assert 'National numbers not updated: ConnectionError' in said and said[-1] == 'Data update finished'
    said.clear()
    monkeypatch.setattr(secrets, 'is_set', lambda key, root=None: False)
    monkeypatch.setattr(secrets, 'fred_key', lambda root=None: '')
    monkeypatch.setattr(national_values, 'refresh', lambda *a, **k: said.append('national'))
    pipeline.update_data(Mock(), said.append)
    assert 'national' not in said


def test_indicator_downloads_report_how_many_arrived(root, monkeypatch):
    from marketmirror.data import indicators
    said = []
    monkeypatch.setattr(indicators, 'download', lambda repo, **k: {'yield10': True, 'gas_west': False})
    pipeline.update_indicators(Mock(), said.append)
    assert said[-1] == 'Economic indicators download finished: 1 of 2 downloaded'
    monkeypatch.setattr(indicators, 'download', lambda repo, **k: {'yield10': False})
    with pytest.raises(RuntimeError, match='No economic indicator'):
        pipeline.update_indicators(Mock(), said.append)
    monkeypatch.setattr(indicators, 'download', lambda repo, **k: {})
    pipeline.update_indicators(Mock(), said.append)


def at(text):
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


def test_the_last_scheduled_time_and_whether_a_download_is_due(repo, monkeypatch):
    settings = dict(automation.policy(repo), month_day=5, refresh_hour=3, time_zone='UTC')
    assert pipeline.last_slot(settings, at('2026-12-10T12:00:00')) == at('2026-12-05T03:00:00')
    assert pipeline.last_slot(settings, at('2026-12-02T12:00:00')) == at('2026-11-05T03:00:00')
    assert pipeline.last_slot(settings, at('2026-01-02T12:00:00')) == at('2025-12-05T03:00:00')
    monkeypatch.setattr(automation, 'policy', lambda r: dict(settings, download=False))
    assert pipeline.download_due(repo) is False
    monkeypatch.setattr(automation, 'policy', lambda r: dict(settings, download=True))
    assert pipeline.download_due(repo) is True  # nothing downloaded yet
    monkeypatch.setattr(repo, 'rows', lambda q: [{'source': 'home'}])
    monkeypatch.setattr(automation, 'load', lambda r, key: {})
    assert pipeline.download_due(repo) is True  # never checked
    monkeypatch.setattr(automation, 'utcnow', lambda: at('2026-12-10T12:00:00'))
    monkeypatch.setattr(automation, 'load', lambda r, key: {'checked_at': '2026-12-06T00:00:00'})
    assert pipeline.download_due(repo) is False
    monkeypatch.setattr(automation, 'load', lambda r, key: {'checked_at': '2026-12-04T00:00:00+00:00'})
    assert pipeline.download_due(repo) is True


def test_a_due_download_runs_first_or_waits_for_one_already_running(root, repo, monkeypatch):
    said, due = [], iter([True, True, True, False])
    monkeypatch.setattr(pipeline, 'download_due', lambda r: next(due))
    prints = iter(range(100))
    monkeypatch.setattr(automation, 'fingerprint', lambda r, f: next(prints))
    saved = {}
    monkeypatch.setattr(automation, 'save', lambda r, k, v: saved.update({k: v}))
    attempts = iter([Timeout('busy'), Timeout('busy'), None])

    def update(*a):
        e = next(attempts)
        if e:
            raise e
    monkeypatch.setattr(pipeline, 'update_data', update)
    assert pipeline.ensure_current(repo, said.append, wait_seconds=0) is True
    assert any('already running; waiting' in s for s in said) and said[-1] == 'Data download finished; new verified data loaded' and 'checked_at' in saved['state']
    monkeypatch.setattr(pipeline, 'download_due', lambda r: True)
    assert pipeline.ensure_current(repo, said.append, stop_requested=lambda: True) is False
    stops = iter([False, True])
    monkeypatch.setattr(pipeline, 'update_data', lambda *a: None)
    assert pipeline.ensure_current(repo, said.append, stop_requested=lambda: next(stops)) is False
    monkeypatch.setattr(pipeline, 'download_due', lambda r: False)
    assert pipeline.ensure_current(repo, said.append) is False


@pytest.fixture
def training(root, monkeypatch):
    from marketmirror.data import indicators, maintenance
    from marketmirror.forecasting import training_settings
    monkeypatch.setattr(pipeline, 'ensure_current', lambda *a, **k: False)
    monkeypatch.setattr(maintenance, 'pending_revisions', lambda r: [])
    monkeypatch.setattr(training_settings, 'load_saved', lambda r: (TrainingSettings(hidden=16), 1000))
    monkeypatch.setattr(indicators, 'chosen', lambda r: ())
    monkeypatch.setattr(indicators, 'choices', lambda r: {})
    trained = []
    monkeypatch.setattr(five_series, 'train_candidate', lambda repo, epochs, settings, progress, stop_requested=None, optional=(), seed=None: trained.append((epochs, settings.hidden) + ((seed,) if seed else ())) or 'a' * 32)
    monkeypatch.setattr(five_series, 'test_candidate', lambda *a, **k: {'eligible': False, 'reason': 'not yet'})
    repo = Mock(); repo.models.return_value = [{'id': 'a' * 32}]
    return repo, trained


def test_one_off_settings_are_used_once_and_deleted(training, tmp_path):
    repo, trained = training
    once = tmp_path / 'once.json'
    once.write_text(json.dumps({'settings': {'hidden': 32}, 'epochs': 1500}), encoding='utf-8')
    said = []
    pipeline.train(repo, None, said.append, settings_file=str(once))
    assert trained == [(1500, 32)] and not once.exists() and 'Training with settings that were not saved' in said
    assert said[-1].startswith('Model testing finished: not eligible')


def test_missing_inputs_stop_training_and_automatic_testing_can_be_off(training, monkeypatch):
    repo, trained = training
    from marketmirror.data import indicators
    monkeypatch.setattr(indicators, 'chosen', lambda r: ('yield10',))
    monkeypatch.setattr(indicators, 'usable', lambda r: {})
    with pytest.raises(ValueError, match='Chosen inputs have no downloaded data'):
        pipeline.train(repo, 1000, lambda _: None)
    monkeypatch.setattr(indicators, 'chosen', lambda r: ())
    monkeypatch.setattr(automation, 'load', lambda r, k: {'auto_test': False})
    said = []
    assert pipeline.train(repo, 1000, said.append) == 'a' * 32 and said[-1].startswith('Automatic testing is off')
    monkeypatch.setattr(automation, 'load', lambda r, k: (_ for _ in ()).throw(RuntimeError()))
    pipeline.train(repo, 1000, said.append)
    assert said[-1].startswith('Model testing finished')


def test_the_same_starting_weights_apply_to_one_training_only(training, monkeypatch):
    repo, trained = training
    stored = {'next_training_seed': {'seed': 42, 'from': 'b' * 32}}
    monkeypatch.setattr(automation, 'load', lambda r, k: stored.get(k, {'auto_test': False}))
    monkeypatch.setattr(automation, 'save', lambda r, k, v: stored.__setitem__(k, v))
    said = []
    pipeline.train(repo, 1000, said.append)
    pipeline.train(repo, 1000, said.append)
    assert trained == [(1000, 16, 42), (1000, 16)] and 'Starting from the same weights as model bbbbbbbb' in said and stored['next_training_seed'] == {}


def test_new_data_retrains_the_model_in_use_and_the_best_runner_ups_with_their_own_settings(training, monkeypatch):
    repo, trained = training
    from dataclasses import asdict
    lstm = {'method': 'lstm'}
    def m(ident, state, qualify, trained_at, eligible=True, seed=7):
        return {'id': ident * 32, 'state': state, 'metadata_json': {'eligible': eligible, 'trained_at': trained_at, 'epochs': 1200,
                'features': ['home', 'rent', 'stock', 'home_lower', 'home_upper', 'yield10'][:6 if ident == 'b' else 5],
                'methods': {k: lstm if i < qualify else {'method': 'statistical'} for i, k in enumerate(('home', 'rent', 'stock', 'home_lower', 'home_upper'))},
                'training_summary': {'settings': dict(asdict(TrainingSettings(hidden=8 + qualify)), old_field=1), 'seed': seed}}}
    repo.models.return_value = [m('a', 'approved', 1, '2026-01'), m('b', 'candidate', 3, '2026-02'), m('c', 'retired', 3, '2026-03'),
                                m('d', 'candidate', 4, '2026-04', eligible=False), m('e', 'candidate', 0, '2026-05')]
    plan = pipeline.retrain_plan(repo)
    assert [p['from'][0] for p in plan] == ['a', 'c', 'b'], 'in use first, then most forecasts that qualify (newest first on a tie); failed models are skipped'
    assert plan[2]['inputs'] == ['yield10'] and plan[0]['epochs'] == 1200 and 'old_field' not in plan[0]['settings'] and plan[0]['seed'] == 7
    from marketmirror.data import indicators
    monkeypatch.setattr(indicators, 'choices', lambda r: {'yield10': 'x'})
    monkeypatch.setattr(automation, 'load', lambda r, k: {'auto_test': False} if k == 'training_flow' else {})
    said = []
    made = pipeline.retrain(repo, said.append)
    assert len(made) == 3 and [t[1:] for t in trained] == [(9, 7), (11, 7), (11, 7)]
    assert 'Retraining 1 of 3' in said and any('Retraining the model in use aaaaaaaa' in s for s in said) and any('Starting from the same weights as model cccccccc' in s for s in said)
    repo.models.return_value = []
    trained.clear()
    assert pipeline.retrain(repo, said.append) == ['a' * 32] and trained == [(1000, 16)], 'with no models yet it trains one new candidate'


def test_retraining_skips_models_without_settings_stops_when_asked_and_reports_refusals(training, monkeypatch):
    repo, trained = training
    no_settings = {'id': 'n' * 32, 'state': 'approved', 'metadata_json': {'training_summary': {}}}
    ok = {'id': 'o' * 32, 'state': 'retired', 'metadata_json': {'training_summary': {'settings': {'hidden': 8}}, 'features': []}}
    repo.models.return_value = [no_settings, ok]
    assert [p['from'] for p in pipeline.retrain_plan(repo)] == ['o' * 32]
    assert pipeline.retrain(repo, lambda _: None, stop_requested=lambda: True) == []
    monkeypatch.setattr(pipeline, 'train', lambda *a, **k: (_ for _ in ()).throw(ValueError('revisions are held')))
    said = []
    assert pipeline.retrain(repo, said.append) == [] and said[-1] == 'Retraining oooooooo skipped: revisions are held'


def test_a_one_off_run_can_turn_its_own_automatic_test_off_and_start_from_a_seed(training, tmp_path):
    repo, trained = training
    once = tmp_path / 'once.json'
    once.write_text(json.dumps({'settings': {'hidden': 24}, 'epochs': 1200, 'auto_test': False, 'seed': 7, 'from': 'c' * 32}), encoding='utf-8')
    said = []
    pipeline.train(repo, None, said.append, settings_file=str(once))
    assert trained == [(1200, 24, 7)] and said[-1].startswith('Automatic testing is off') and 'Starting from the same weights as model cccccccc' in said


def test_test_copies_start_exactly_like_the_model():
    """The downturn and earlier-period copies use the model's own seed (the same starting weights and biases); only where their data stops differs."""
    import numpy as np
    from marketmirror.operations.pipeline import copies_start_like_model
    from marketmirror.forecasting.five_series import FiveOutputNet
    row = {'id': 'x', 'metadata_json': {'seed': 1234, 'downturn_evaluation': {'seed': 99, 'first': '2022-07'}}}
    meta = copies_start_like_model(row)['metadata_json']
    assert meta['downturn_evaluation'] == {'seed': 1234, 'first': '2022-07'} and meta['past_periods'] == {'seed': 1234}
    assert row['metadata_json']['downturn_evaluation']['seed'] == 99, 'the saved record is not changed'
    assert copies_start_like_model({'id': 'y', 'metadata_json': {}})['metadata_json'] == {}
    one, two = FiveOutputNet(7, 16, seed=1234), FiveOutputNet(7, 16, seed=1234)
    assert all(np.array_equal(a.detach().numpy(), b.detach().numpy()) for a, b in zip(one.parameters(), two.parameters())), 'the same seed gives the same starting weights and biases'


def test_stop_works_during_the_testing_retrains():
    """Testing step 3 retrains copies for minutes; Stop is checked every time they report (every 20 epochs)."""
    import pytest
    from marketmirror.operations.pipeline import stoppable
    from marketmirror.forecasting import five_series
    seen, stop = [], {'now': False}
    report = stoppable(seen.append, lambda: stop['now'])
    report('Refit downturn [20, 1000, 1.0, 1.1]')
    assert seen == ['Refit downturn [20, 1000, 1.0, 1.1]']
    five_series._REFIT = seen.append
    stop['now'] = True
    with pytest.raises(five_series.Canceled, match='Testing canceled'):
        report('Refit downturn [40, 1000, 0.9, 1.0]')
    assert five_series._REFIT is None and len(seen) == 1



def test_after_a_restart_a_training_keeps_its_seed_and_a_finished_one_goes_straight_to_its_test(training, tmp_path, monkeypatch):
    repo, trained = training
    monkeypatch.setenv('MM_RESUME_DIR', str(tmp_path / 'place'))
    said = []
    pipeline.train(repo, 1000, said.append)
    first = json.loads((tmp_path / 'place' / 'job.json').read_text())
    assert trained[-1][2] == first['seed'] and first['version'] == 'a' * 32
    again = []
    pipeline.train(repo, 1000, again.append)
    assert len(trained) == 1, 'a training that finished before the restart is not trained again'
    assert 'Training had already finished before the server restart: candidate ' + 'a' * 32 in again and again[-1].startswith('Model testing finished')
    (tmp_path / 'place' / 'job.json').write_text(json.dumps({'seed': 77}))
    pipeline.train(repo, 1000, said.append)
    assert trained[-1][2] == 77, 'a training stopped mid-way starts again from the same seed'


def test_a_restarted_job_reads_its_settings_from_its_save_folder_once_the_one_off_file_is_gone(training, tmp_path, monkeypatch):
    repo, trained = training
    monkeypatch.setenv('MM_RESUME_DIR', str(tmp_path / 'place'))
    once = tmp_path / 'once.json'
    once.write_text(json.dumps({'settings': {'hidden': 24}, 'epochs': 1200}), encoding='utf-8')
    pipeline.train(repo, None, lambda _: None, settings_file=str(once))
    assert not once.exists() and (tmp_path / 'place' / 'settings.json').exists()
    said = []
    pipeline.train(repo, None, said.append, settings_file=str(once))
    assert any('already finished before the server restart' in m for m in said), 'no FileNotFoundError: the kept copy is used'
