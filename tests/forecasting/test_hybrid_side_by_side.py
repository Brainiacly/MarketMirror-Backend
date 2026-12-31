# /tests/forecasting/test_hybrid_side_by_side.py
# The hybrid twin: the same network, seed and starting weights as the model, trained and tested at the same time; the formula it adds,
# the record that puts both tests side by side, and a real train and test on a small made-up market.
import json
import numpy as np
import pytest
import torch
from marketmirror.forecasting import five_series as fs
from marketmirror.forecasting import hybrid as hy
from marketmirror.forecasting.test_settings import TestSettings
from tests.forecasting.test_train_and_test_end_to_end import setup, SMALL, MONTHS  # noqa: F401


def test_the_formula_follows_a_trend_and_lets_it_fade():
    g = np.r_[np.full(60, .002), np.linspace(.002, .01, 60)]
    formula = hy.fit_formula(g, 120)
    assert formula['kind'] == 'damped' and 0 < formula['phi'] < 1
    guess, level, trend = hy.damped_run(g, formula['alpha'], formula['beta'], formula['phi'])
    assert np.isnan(guess[0]) and np.isfinite(guess[1:]).all() and guess[-1] > .005
    gap = np.r_[.01, np.nan, .01]
    guess, level, trend = hy.damped_run(gap, .5, .1, .9)
    assert np.isfinite(level).all(), 'a missing month is forecast, not learned from'
    assert hy.fit_formula(np.array([.01, .03, -.01, np.nan]), 4, constant=True) == {'kind': 'mean', 'mean': pytest.approx(.01)}
    assert hy.fit_formula(np.full(10, .01), 10) == {'kind': 'damped', 'alpha': .35, 'beta': .05, 'phi': .9}, 'too few months keeps a plain default'


def test_the_twin_is_the_same_network_with_the_formula_added():
    features, settings = 6, fs.TrainingSettings(hidden=8, lookback=5)
    params = np.array([[.5, .1, .9]] * 5)
    const = np.array([np.nan, np.nan, .007, np.nan, np.nan])
    mean, sd = np.full(5, .003), np.full(5, .01)
    model = fs.FiveOutputNet(features, 8, seed=11)
    twin = fs.FiveOutputNet(features, 8, seed=11, formula=(params, const, mean, sd))
    assert [n for n, _ in model.named_parameters()] == [n for n, _ in twin.named_parameters()]
    assert all(torch.equal(p, q) for p, q in zip(model.parameters(), twin.parameters())), 'same seed, same starting weights and biases'
    x = torch.zeros((2, 5, 2 * features), dtype=torch.float64)
    x[0, :, :5] = 1.0
    x[0, :, features:features + 5] = 1.0
    gap = (twin(x) - model(x)).detach().numpy()
    assert np.allclose(gap[0, [0, 1, 3, 4]], 1.0), 'a steady 1.3% month is guessed again: one scaled unit above the mean'
    assert np.allclose(gap[:, 2], (.007 - .003) / .01), 'stock returns use the training average'
    assert np.allclose(gap[1, [0, 1, 3, 4]], 0.0), 'with no months seen the guess is the training mean'
    restored = fs.restore_net(features, settings, twin.state_dict())
    assert restored.formula_params is not None and torch.allclose(restored(x), twin(x))
    assert fs.restore_net(features, settings, model.state_dict()).formula_params is None


def test_the_side_by_side_record_puts_both_tests_period_by_period(tmp_path):
    test = TestSettings()
    months = [f'2020-{m:02d}' for m in range(1, 13)]
    meta = {'seed': 7, 'methods': {k: {'lstm_error': 3.0, 'baseline_error': 4.0, 'error_limit': 5.0} for k in hy.KEYS},
            'past_periods': {'periods': [{'first': '2016-12', 'last': '2018-11', 'series': {k: {'lstm': 6.0, 'baseline': 4.0, 'limit': 5.0} for k in hy.KEYS}}]},
            'downturn_evaluation': {'series': {'home': {'lstm': 2.0, 'statistical': 3.0}}}}
    twin = {'methods': {k: {'lstm_error': 2.0, 'baseline_error': 4.0, 'range_check': {'inside': 9, 'checked': 10, 'share': .9}} for k in hy.KEYS},
            'periods': {'periods': [{'first': '2016-12', 'last': '2018-11', 'series': {k: {'lstm': 3.5, 'baseline': 4.0, 'limit': 5.0, 'origins': 13} for k in hy.KEYS}}]},
            'downturn': {'first': '2022-07', 'last': '2023-06', 'series': {'home': {'lstm': 2.5, 'statistical': 3.0, 'coverage_passed': True}}}}
    (tmp_path / 'twin-training.json').write_text(json.dumps({'same_starting_weights': True, 'training': {'twin': [[1, 'training', .9, 1.0]]}}))
    result = hy.side_by_side('a' * 32, meta, twin, test, months, 6, tmp_path)
    kinds = [p['kind'] for p in result['periods']]
    assert kinds == ['holdout', 'earlier', 'downturn']
    hold = result['periods'][0]['series']['home']
    assert hold['hybrid'] == 2.0 and hold['current'] == 3.0 and hold['hybrid_passed'] and hold['current_passed'] and hold['range']['share'] == .9
    earlier = result['periods'][1]['series']['rent']
    assert earlier['hybrid_passed'] and not earlier['current_passed'] and earlier['origins'] == 13
    assert result['periods'][2]['series']['home']['hybrid_passed'] and result['periods'][2]['series']['rent']['origins'] == 0
    assert result['summary']['home'] == {'name': 'Home values (middle)', 'periods': 3, 'hybrid_passed': 3, 'current_passed': 2, 'hybrid_mean': pytest.approx(8 / 3), 'current_mean': pytest.approx(11 / 3)}
    assert result['training'] == {'twin': [[1, 'training', .9, 1.0]]} and 'exactly the same weights' in result['notes'][0] and result['seeds'] == [7]
    (tmp_path / 'twin-training.json').write_text(json.dumps({'same_starting_weights': False}))
    assert 'not a one-change comparison' in hy.side_by_side('a' * 32, meta, twin, test, months, 6, tmp_path)['notes'][0]
    (tmp_path / 'twin-training.json').unlink()
    assert 'not found' in hy.side_by_side('a' * 32, meta, dict(twin, downturn=None), test, months, 6, tmp_path)['notes'][0]
    hy.save(tmp_path, 'a' * 32, dict(result, odd=float('nan'), arr=np.float64(1.5)))
    saved = hy.for_model(tmp_path, 'a' * 32)
    assert saved['odd'] is None and saved['arr'] == 1.5 and hy.for_model(tmp_path, '../x') is None and hy.for_model(tmp_path, 'b' * 32) is None
    (tmp_path / 'runtime' / 'hybrid' / ('c' * 32 + '.json')).write_text('broken')
    assert hy.for_model(tmp_path, 'c' * 32) is None


def test_a_model_trains_and_tests_with_its_twin_at_the_same_time(setup):
    repo, root = setup
    said = []
    version = fs.train_candidate(repo, 12, settings=SMALL, progress=said.append)
    record = next(m for m in repo.models() if m['id'] == version)
    folder = (root / record['artifact']).parent
    trained = json.loads((folder / 'twin-training.json').read_text())
    assert (folder / 'twin-weights.pt').exists() and trained['same_starting_weights'] and trained['training']['twin']
    assert any(s.startswith('Hybrid twin: training at the same time') for s in said) and any(s.startswith('TwinEpoch ') for s in said)
    assert any(s.startswith('Hybrid twin trained: same starting weights') for s in said)
    starts = [s for s in said if 'initial parameter SHA256=' in s]
    assert len(starts) == 2 and len({s.split('SHA256=')[1] for s in starts}) == 1, 'model and twin log the same starting weights'
    tested = []
    meta = fs.test_candidate(repo, record, progress=tested.append)
    result = hy.for_model(root, version)
    assert result and result['reference'] == version and [p['kind'] for p in result['periods']][0] == 'holdout'
    hold = result['periods'][0]['series']['home']
    assert hold['current'] == pytest.approx(meta['methods']['home']['lstm_error']) and hold['hybrid'] is not None
    assert len(result['periods']) == 1 + len(meta['past_periods']['periods']) + (1 if meta.get('downturn_evaluation') else 0)
    assert any(s.startswith('Hybrid twin: testing at the same time') for s in tested) and any(s.startswith('TwinResult ') for s in tested)
    assert any(s.startswith('Hybrid twin finished:') for s in tested)
    assert not any(s.startswith('TestPeriod') and '"lstm": ' + str(result['periods'][1]['series']['home']['hybrid']) in s for s in tested if len(result['periods']) > 1), 'the twin never writes the model\'s period lines'


def test_a_model_without_a_twin_still_tests_and_a_broken_twin_never_fails_the_model(setup, monkeypatch):
    repo, root = setup
    version = fs.train_candidate(repo, 12, settings=SMALL, progress=lambda _: None)
    record = next(m for m in repo.models() if m['id'] == version)
    folder = (root / record['artifact']).parent
    (folder / 'twin-weights.pt').unlink()
    said = []
    fs.test_candidate(repo, record, progress=said.append)
    assert any('none saved with this model' in s for s in said) and hy.for_model(root, version) is None
    torch.save({'broken': torch.zeros(1)}, folder / 'twin-weights.pt')
    said = []
    meta = fs.test_candidate(repo, next(m for m in repo.models() if m['id'] == version), progress=said.append)
    assert meta['admin_tested'] and any(s.startswith('Hybrid twin not tested:') for s in said)
    real_fit = fs.fit_model

    def twin_fails(*a, **k):
        if k.get('formula'):
            raise ValueError('twin broke')
        return real_fit(*a, **k)
    monkeypatch.setattr(fs, 'fit_model', twin_fails)
    said = []
    other = fs.train_candidate(repo, 12, settings=SMALL, progress=said.append)
    assert other and any('Hybrid twin not trained: ValueError: twin broke' in s for s in said)


def test_a_clone_trains_and_tests_with_its_twin_from_the_same_starting_values(setup):
    from dataclasses import replace
    from marketmirror.operations import pipeline
    repo, root = setup
    first = fs.train_candidate(repo, 12, settings=SMALL, progress=lambda _: None, seed=4242)
    record = next(m for m in repo.models() if m['id'] == first)
    clone = replace(SMALL, weight_mode='set', weight_scope='all', weight_value=0.05)
    said = []
    version = fs.train_candidate(repo, 12, settings=clone, progress=said.append, seed=record['metadata_json']['seed'])
    folder = (root / next(m for m in repo.models() if m['id'] == version)['artifact']).parent
    assert json.loads((folder / 'twin-training.json').read_text())['same_starting_weights'], 'hand-set starting weights are copied to the twin too'
    assert any('seed=4242' in s and 'Starting new model' in s for s in said if s.startswith('Hybrid twin:')), 'the twin uses the clone\'s seed'
    tested = []
    fs.test_candidate(repo, next(m for m in repo.models() if m['id'] == version), progress=tested.append)
    assert hy.for_model(root, version)['reference'] == version and any(s.startswith('Hybrid twin finished:') for s in tested)
    assert 'train_candidate(' in __import__('inspect').getsource(pipeline.train), 'clones and scheduled retraining go through the same training'
