# /tests/admin/test_audit_page.py
"""Score check pages: every tested model listed with its check, one model's forecasts on screen, and the same rows as a file."""
import sys
from pathlib import Path
from test_admin_pages import repo, client, processes, sign_in, model  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'forecasting'))
import test_evidence  # noqa: E402


def test_score_check_lists_tested_models_and_shows_every_forecast(client, repo, tmp_path, monkeypatch):
    sign_in(client)
    from marketmirror.admin.pages import audit
    from marketmirror.forecasting import evidence
    (tmp_path / 'root').mkdir()
    root, record = test_evidence.build(tmp_path / 'root')
    repo.candidate(dict(id=record['id'], state='candidate', artifact=record['artifact'], metadata_json=record['metadata_json'] | {'trained_at': '2026-12-01T00:00:00', 'tested_at': '2026-12-02T00:00:00'}))
    model(repo, 'b' * 32, 'candidate')  # not tested: not listed
    monkeypatch.setattr(audit, 'checked', lambda r, m: evidence.audit(root, m))
    page = client.get('/admin/audit').text
    assert 'Score check' in page and 'Tested models (1)' in page and 'All match' in page and f'/admin/models/{"a" * 32}/evidence' in page
    one = client.get(f'/admin/models/{"a" * 32}/evidence').text
    assert 'Every score was worked out again and matches the saved score.' in one and 'Worked example' in one and 'Home values (upper)' in one and 'Made after' in one
    assert 'LSTM vs baseline' in one and 'smaller miss' in one and 'Earlier periods won' in one
    assert client.get(f'/admin/models/{"b" * 32}/evidence').status_code == 404 and client.get('/admin/models/zz/evidence').status_code == 404
    file = client.get(f'/admin/models/{"a" * 32}/evidence.csv')
    assert file.status_code == 200 and file.text.startswith('forecast,unit,forecast_made_after') and file.text.count('\n') > 40
    detail = client.get(f'/admin/models/{"a" * 32}').text
    assert 'Check the scores' in detail and 'LSTM against the baseline' in detail and 'See every forecast behind these numbers' in detail


def twin_result(version):
    row = {'name': 'Home values (middle)', 'hybrid': 2.1, 'baseline': 4.0, 'current': 3.1, 'current_baseline': 4.0, 'limit': 5.0, 'origins': 13,
           'hybrid_passed': True, 'current_passed': False, 'unit': '%', 'weights': [1.0] * 12, 'range': {'inside': 12, 'checked': 13, 'share': 12 / 13, 'target': .9}}
    stock = dict(row, name='Stock returns', unit='points', hybrid=4.4, current=None, hybrid_passed=False, current_passed=False, range={'share': None})
    return {'made_at': '2026-12-31T05:00:00+00:00', 'reference': version, 'seeds': [7], 'neighbors_used': 40, 'notes': ['Rent indexes missing <check>'],
            'settings': {'copies': 1},
            'periods': [{'name': 'Newest held-out months 2024-11 to 2026-10', 'kind': 'holdout', 'series': {'home': row, 'stock': stock}, 'neighbors': ['Los Angeles (0.91)']}],
            'summary': {'home': {'name': 'Home values (middle)', 'periods': 1, 'hybrid_passed': 1, 'current_passed': 0, 'hybrid_mean': 2.1, 'current_mean': 3.1},
                        'stock': {'name': 'Stock returns', 'periods': 1, 'hybrid_passed': 0, 'current_passed': 0, 'hybrid_mean': 4.4, 'current_mean': None}}}


def test_score_check_shows_each_model_beside_its_hybrid_twin(client, repo, tmp_path, monkeypatch):
    import json
    sign_in(client)
    from marketmirror.admin.pages import audit
    from marketmirror.forecasting import evidence
    (tmp_path / 'root').mkdir()
    root, record = test_evidence.build(tmp_path / 'root')
    version = record['id']
    repo.candidate(dict(id=version, state='candidate', artifact=record['artifact'], metadata_json=record['metadata_json'] | {'trained_at': '2026-12-01T00:00:00', 'tested_at': '2026-12-02T00:00:00'}))
    monkeypatch.setattr(audit, 'checked', lambda r, m: evidence.audit(root, m))
    page = client.get('/admin/audit').text
    assert 'Hybrid twin (forecasts passing every period)' in page and 'Not made' in page
    one = client.get(f'/admin/models/{version}/evidence').text
    assert 'Side by side with the hybrid twin' in one and 'No hybrid twin yet' in one
    folder = client.app.state.admin.root / 'runtime' / 'hybrid'
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f'{version}.json').write_text(json.dumps(twin_result(version)))
    page = client.get('/admin/audit').text
    assert 'Twin 1 of 2, model 0 of 2' in page
    one = client.get(f'/admin/models/{version}/evidence').text
    assert 'This model passed' in one and '2.10%' in one and '3.10%' in one and 'Passes' in one and 'Fails' in one and '12 of 13 (92%; aim 90%)' in one
    assert 'Los Angeles (0.91)' in one and '&lt;check&gt;' in one and '<check>' not in one and '4.40 pts' in one and 'href="#twin"' in one
    data = client.get(f'/admin/training/data?model={version}').json()
    assert data['twin_model'] == version and data['twin'][0]['name'] == 'Home values (middle)' and data['twin'][0]['twin_passed'] == 1 and data['twin_training'] == {}
    assert 'Hybrid twin' in client.get('/admin/models').text and 'id="twinTrainChart"' in client.get('/admin/models').text
    testing = client.get('/admin/testing').text
    assert 'id="detailTable"' in testing and 'id="scoreSeries"' in testing
    assert 'Hybrid twin: 1 of 2 forecasts passed every period; this model 0 of 2.' in testing and f'/admin/models/{version}/evidence#twin' in testing
    assert 'class="hint standing-line"' in testing and 'overall.' in testing and f'/admin/models/{version}/evidence#standing' in testing
    page = client.get('/admin/audit').text
    assert 'How the models compare' in page and '(hybrid twin)' in page and 'Section by section' in page and 'Missed by 2.10% on average and passed' in page
    one = client.get(f'/admin/models/{version}/evidence').text
    assert 'How this model compares' in one and 'Missed more than' in one and 'shared sections' in one and 'href="#standing"' in one


def test_the_twin_test_shows_period_by_period_while_it_runs():
    from marketmirror.admin.pages.training import parse_job_log, twin_view
    log = '''
=== Model testing started 2026-12-31T00:00:00 ===
TwinPeriod {"kind": "holdout", "first": "2024-11", "last": "2026-10", "series": {"home": {"hybrid": 2.0, "passed": true}}}
TwinPeriod {"kind": "earlier", "first": "2016-12", "last": "2018-11", "series": {"home": {"hybrid": 3.0, "passed": false}}}
TwinPeriod {"kind": "earlier", "first": "2016-12", "last": "2018-11", "series": {"home": {"hybrid": 2.5, "passed": true}}}
TwinPeriod broken
'''
    parsed = parse_job_log(log)
    assert [p['kind'] for p in parsed['twin_live']] == ['holdout', 'earlier'] and parsed['twin_live'][1]['series']['home']['hybrid'] == 2.5, 'a repeated period keeps its newest line'
    view = twin_view({'summary': {'home': {'name': 'old'}}, 'periods': []}, dict(parsed, twin_running=True), 'abc')
    assert view['twin_periods'][1] == {'kind': 'earlier', 'first': '2016-12', 'last': '2018-11', 'series': {'home': {'twin': 2.5, 'passed': True}}}
    assert view['twin'] == [], 'an older saved twin never shows while this test runs'
    assert twin_view({'summary': {'home': {'name': 'old'}}}, {'twin_running': True}, 'abc')['twin'] == []


def test_the_job_log_carries_the_twins_training_and_result():
    from marketmirror.admin.pages.training import parse_job_log, twin_view
    log = """
=== Model training (current settings) started 2026-12-31T00:00:00 ===
Epoch 1/3000: training loss 1.0; validation loss 1.1
Model testing started: abc
Hybrid twin: training the same model the hybrid way and scoring both on the same periods
TwinEpoch {"series": "home", "n": 1, "stage": "neighbors and San Diego", "epoch": 1, "train": 0.9, "check": 1.0}
TwinEpoch {"series": "home", "n": 2, "stage": "fine-tuned on San Diego", "epoch": 1, "train": NaN, "check": 0.8}
TwinEpoch not json
TwinResult {"version": "abc", "summary": {"home": {"name": "Home values (middle)", "periods": 6, "hybrid_passed": 5, "current_passed": 4, "hybrid_mean": 2.0, "current_mean": 3.0}}}
"""
    parsed = parse_job_log(log)
    assert parsed['twin_training'] == {'home': [[1, 'neighbors and San Diego', 0.9, 1.0, None], [2, 'fine-tuned on San Diego', None, 0.8, None]]}
    assert parsed['twin_result']['version'] == 'abc' and parsed['twin_messages'][0].startswith('Hybrid twin: training')
    assert len(parsed['epochs']) == 1, 'twin epochs never mix into the model\'s own loss chart'
    view = twin_view({'training': {'rent': [[1, 'San Diego', 1.0, 1.0]]}, 'summary': {}}, parsed, 'zzz')
    assert view['twin_training']['home'] and view['twin_model'] == 'abc' and view['twin'][0]['twin_passed'] == 5 and view['twin'][0]['unit'] == '%'
    saved = twin_view({'training': {'rent': [[1, 'San Diego', 1.0, 1.0]]}, 'summary': {'stock': {'name': 'Stock returns', 'periods': 1}}}, None, 'zzz')
    assert saved['twin_training'] == {'rent': [[1, 'San Diego', 1.0, 1.0]]} and saved['twin_model'] == 'zzz' and saved['twin'][0]['unit'] == 'pts'
    assert twin_view(None)['twin'] == [] and twin_view(None)['twin_model'] is None
    from marketmirror.admin.pages.training import twin_periods
    found = twin_periods([{'name': 'Earlier period 2016-12 to 2018-11', 'kind': 'earlier', 'series': {'home': {'hybrid': 2.0, 'hybrid_passed': True}}},
                          {'kind': 'holdout', 'first': '2024-11', 'last': '2026-10', 'series': {'rent': {'hybrid': float('nan'), 'passed': False}, 'x': 1}}, 'odd'])
    assert found == [{'kind': 'earlier', 'first': '2016-12', 'last': '2018-11', 'series': {'home': {'twin': 2.0, 'passed': True}}},
                     {'kind': 'holdout', 'first': '2024-11', 'last': '2026-10', 'series': {'rent': {'twin': None, 'passed': False}}}]


def test_the_twin_loss_is_drawn_like_the_models_and_its_retraining_shows_live():
    from marketmirror.admin.pages.training import parse_job_log, twin_view, twin_loss
    log = '''
=== Model testing started 2026-12-31T00:00:00 ===
TwinEpoch {"series": "twin", "n": 1, "stage": "training", "epoch": 1, "train": 0.9, "check": 1.0, "alpha": 0.0003}
TwinEpoch {"series": "twin", "n": 2, "stage": "training", "epoch": 2, "train": 0.8, "check": 0.7, "alpha": 0.0003}
TwinRefit 1 [20, 1000, 0.5, 0.6]
TwinRefit 1 [40, 1000, 0.4, 5552348.3]
TwinRefit downturn [20, 1000, 0.3, 0.2]
TwinRefit broken
'''
    parsed = parse_job_log(log)
    assert parsed['twin_training']['twin'][1] == [2, 'training', 0.8, 0.7, 0.0003]
    assert [r['label'] for r in parsed['live_twin_refits']] == ['Twin earlier period 1', 'Twin downturn copy'] and parsed['live_twin_refits'][0]['points'][1] == [40, 0.4, 5552348.3]
    loss = twin_loss(parsed['twin_training'], window=1)
    assert loss['epochs'][1] == {'epoch': 2, 'training_loss': 0.8, 'validation_loss': 0.7, 'alpha': 0.0003} and loss['best_epoch'] == 2
    assert twin_view(None, parsed, 'v', 1)['twin_loss']['epochs'], 'the Train page gets the twin in the same shape as the model'
    assert twin_loss({'twin': [[1, 'training', 0.5, 0.4]]})['epochs'][0]['alpha'] is None, 'twins saved before alpha was recorded still draw'
