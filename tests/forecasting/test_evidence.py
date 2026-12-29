# /tests/forecasting/test_evidence.py
"""The score check recomputes a tested model's scores from its frozen files and must agree with the test exactly, and catch any change."""
import hashlib
import json
from dataclasses import asdict

import numpy as np
import pytest
import torch

from marketmirror.forecasting import evidence, five_series as fs
from marketmirror.forecasting.test_settings import TestSettings
from marketmirror.forecasting.training_settings import TrainingSettings


def level(rng, start, drift, vol, n):
    out = [start]
    for _ in range(n - 1):
        out.append(out[-1] * (1 + drift + rng.normal(0, vol)))
    return out


@pytest.fixture(scope='module')
def model(tmp_path_factory):
    return build(tmp_path_factory.mktemp('root'))


def build(root):
    """A small trained and scored model with its frozen files under root, as training and testing leave it."""
    rng = np.random.default_rng(7)
    months = [f'{y:04}-{m:02}' for y in range(2000, 2027) for m in range(1, 13)][:323]
    series = {'home': dict(zip(months, level(rng, 300000, .004, .006, len(months)))), 'home_lower': dict(zip(months, level(rng, 200000, .004, .007, len(months)))),
              'home_upper': dict(zip(months, level(rng, 600000, .004, .006, len(months)))), 'rent': dict(zip(months[180:-2], level(rng, 2000, .003, .004, len(months) - 182))),
              'stock': dict(zip(months, rng.normal(.007, .04, len(months)))), 'cpi': dict(zip(months, level(rng, 170, .002, .001, len(months))))}
    del series['home']['2010-05'], series['home_upper']['2025-03']
    rows = [{'source': k, 'region': 'San Diego, CA' if k in evidence.LEVELS else 'US', 'month': m, 'value': v} for k, s in series.items() for m, v in s.items()]
    mo, a, ser, features = fs.prepare(rows, ('cpi',))
    settings = TrainingSettings(hidden=8, layers=1, lookback=12)
    tr, va = fs.split(a, settings.lookback)
    net, mean, sd, _ = fs.fit_model(a[:va], settings, 1000, tr, va, seed=5, progress=lambda _: None)
    methods, _ = fs.score(net, a, settings, mean, sd, tr, va, ser, test=TestSettings())
    folder = root / 'runtime' / 'models' / 'm1'
    folder.mkdir(parents=True)
    frozen, weights = folder / 'training-data.json', folder / 'weights.pt'
    frozen.write_text(json.dumps({'months': mo, 'series': ser, 'features': list(features), 'settings': asdict(settings), 'epochs': 1000, 'seed': 5, 'split': [tr, va]}), encoding='utf8')
    torch.save(net.state_dict(), weights)
    meta = {'protocol': 'five-v1', 'admin_tested': True, 'methods': methods, 'mean': mean.tolist(), 'sd': sd.tolist(), 'test_settings': asdict(TestSettings()),
            'training_data_path': 'runtime/models/m1/training-data.json', 'artifact_sha256': hashlib.sha256(weights.read_bytes()).hexdigest(),
            'training_data_sha256': hashlib.sha256(frozen.read_bytes()).hexdigest(), 'data_coverage': {k: {'verified_months': len(v)} for k, v in ser.items()}}
    return root, {'id': 'a' * 32, 'artifact': 'runtime/models/m1/weights.pt', 'metadata_json': meta, 'state': 'candidate'}


def test_the_recomputed_scores_match_the_test_exactly(model):
    root, record = model
    result = evidence.audit(root, record)
    assert result['all_match'] and not result['problems'], result['forecasts']
    for key, f in result['forecasts'].items():
        stored = record['metadata_json']['methods'][key]
        assert abs(f['lstm'] - stored['lstm_error']) < 1e-9 and abs(f['baseline'] - stored['baseline_error']) < 1e-9
        assert f['forecasts'] == stored['test_origins'], 'the same forecasts are counted'
    assert result['forecasts']['home_upper']['forecasts'] == 8, 'one missing month inside the test months leaves out every forecast that spans it'
    first = result['rows']['home'][0]
    assert abs(first['lstm_miss'] - abs(first['lstm_value'] - first['actual_value']) / first['actual_value'] * 100) < 1e-12, 'the miss is the percent miss of the price'
    assert first['baseline_value'] == first['start_value'], 'the baseline carries the last value forward'
    assert result['data']['home']['gaps'] == ['2010-05'] and result['data']['home']['types'] == ['float'] and result['precision'] == 'float64'
    assert len(list(evidence.csv_rows(result))) == sum(len(r) for r in result['rows'].values())


def test_a_changed_score_or_file_is_caught(model, tmp_path):
    root, record = model
    changed = dict(record, metadata_json=dict(record['metadata_json'], methods={k: dict(v) for k, v in record['metadata_json']['methods'].items()}))
    changed['metadata_json']['methods']['rent']['lstm_error'] += 1e-6
    result = evidence.audit(root, changed)
    assert not result['all_match'] and not result['forecasts']['rent']['lstm_matches'] and result['forecasts']['home']['lstm_matches']
    tampered = dict(record, metadata_json=dict(record['metadata_json'], training_data_sha256='0' * 64))
    assert 'frozen data file does not match' in evidence.audit(root, tampered)['problems'][0]
    missing = dict(record, metadata_json=dict(record['metadata_json'], training_data_path='runtime/models/gone/training-data.json'))
    assert 'missing' in evidence.audit(root, missing)['problems'][0]


def test_the_method_is_decided_by_the_report_rule():
    assert evidence.decide(3.0, 4.0, 5.0) == 'lstm'
    assert evidence.decide(4.0, 4.0, 5.0) == 'statistical', 'a tie does not beat the baseline'
    assert evidence.decide(6.0, 4.0, 5.0) == 'statistical' and evidence.decide(6.0, 7.0, 5.0) == 'none'
