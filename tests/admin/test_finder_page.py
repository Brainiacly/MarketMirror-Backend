# /tests/admin/test_finder_page.py
"""The settings finder's results in the admin: progress, the best settings so far, every run, one run's windows and settings, and loading them into Train."""
import json
import sys
from dataclasses import asdict
from pathlib import Path
from test_admin_pages import repo, client, processes, sign_in  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools' / 'tuner'))
import tuner  # noqa: E402


def window(cut, passing):
    forecasts = {k: {'lstm_error': 3.0 if k in passing else 7.0, 'baseline_error': 4.0, 'limit': 5.0, 'method': 'lstm' if k in passing else 'statistical',
                     'lstm_qualified': k in passing, 'accepted': True, 'score': 0.8 if k in passing else 1.6, 'reason': 'test reason',
                     'downturn_lstm': 2.0 if k.startswith('home') else None, 'downturn_baseline': 3.0 if k.startswith('home') else None, 'downturn_factor': 1.0}
                 for k in tuner.TARGETS}
    return {'cut': cut, 'test_months': ['2021-01', '2022-12'], 'downturn_tested': True, 'forecasts': forecasts}


def finder(root):
    from marketmirror.forecasting.training_settings import TrainingSettings
    home = root / 'runtime' / 'tuner'
    home.mkdir(parents=True)
    runs = tuner.Runs(home / 'runs.sqlite')
    settings = asdict(TrainingSettings(hidden=24, layers=2, lookback=18))
    good = {'windows': [window(0, {'rent', 'stock'}), window(12, {'rent', 'stock', 'home'})], 'value': 1.2, 'inputs': ['cpi'], 'settings': settings, 'epochs': 2000}
    weak = {'windows': [window(0, {'rent'}), window(12, {'stock'})], 'value': 1.5, 'inputs': [], 'settings': settings, 'epochs': 2000}
    tuner.record(runs, 'k1', 'five-of-five', 3, 'search', 0, 'v1', 'rules2', (0, 12), 11, {'hidden': 24, 'layers': 2, 'lookback': 18, 'learning_rate': 1e-4}, good)
    tuner.record(runs, 'k2', 'five-of-five', 4, 'search', 0, 'v1', 'rules2', (0, 12), 12, {'hidden': 8}, weak)
    tuner.record(runs, 'k3', 'five-of-five', 5, 'search', 0, 'v1', 'rules2', (0, 12), 13, {'hidden': 900}, {}, 'failed: too heavy')
    tuner.record(runs, 'k4', 'five-of-five', 6, 'search', 0, 'v1', 'rules2', (0, 12), 14, {'hidden': 30, 'use_cpi': True, 'use_gas_west': False}, {}, 'stopped early')
    tuner.record(runs, 'k0', 'five-of-five', 1, 'search', 0, 'v1', 'rules1', (0, 12), 10, {'hidden': 8}, good)
    with runs.db() as c:
        c.execute("UPDATE runs SET code_version = 'rules1' WHERE key = 'k0'")
        c.execute("UPDATE runs SET id = id + 10 WHERE key != 'k0'")
    return runs


def test_the_finder_page_shows_progress_the_best_run_and_every_run(client, repo, tmp_path, monkeypatch):
    token = sign_in(client)
    from marketmirror.admin.pages import finder_results
    monkeypatch.setattr(finder_results, 'home', lambda root: tmp_path / 'runtime' / 'tuner')
    assert 'has not run on this server yet' in client.get('/admin/models/finder').text
    finder(tmp_path)
    page = client.get('/admin/models/finder').text
    assert '3 search' in page or '2 search' in page
    assert 'Best settings so far: Search run 3' in page and '<strong>2 of 5</strong>' in page, 'rent and stocks passed in both windows; home in only one'
    assert 'All runs (4)' in page and '1 scored under older rules' in page and 'Search run 5' in page and 'failed: too heavy' in page
    assert page.index('Search run 3') < page.index('Search run 4'), 'closest to passing first'
    assert 'Bayesian optimization' in page
    rows = {r['trial']: r for r in finder_results.load(tmp_path)}
    assert rows[6]['input_list'] == ['cpi'] and not rows[6].get('inputs_unknown'), 'a stopped run keeps its inputs in the search settings'
    assert rows[5].get('inputs_unknown'), 'a failed run with no input choice shows a dash, not none'
    assert 'PST' in page or 'PDT' in page, 'times are shown in Pacific time'
    assert 'No log yet' in client.get('/admin/models/finder/log').text
    tuner.write_log(tuner.Runs(tmp_path / 'runtime' / 'tuner' / 'runs.sqlite'), tmp_path / 'runtime' / 'tuner' / 'model_tests.csv')
    log = client.get('/admin/models/finder/log').text
    assert 'Finder test log' in log and 'Rows (' in log and 'Home values (middle)' in log and 'Page 1 of 1' in log and 'Pass' in log
    only = client.get('/admin/models/finder/log?run=3&forecast=rent').text
    assert 'Rows (2 of' in only, 'run 3 was tested on two windows'
    assert client.get('/admin/models/finder/log.csv').text.startswith('record,')
    one = client.get('/admin/models/finder/run?id=11').text
    assert 'Window ending 0 months back' in one and 'Window ending 12 months back' in one and 'Hidden units per layer' in one and 'Use these settings' in one
    assert client.get('/admin/models/finder/run?id=999').status_code == 404 and client.get('/admin/models/finder/run?id=x').status_code == 404
    download = client.get('/admin/models/finder/settings.json?id=11')
    recipe = json.loads(download.text)
    assert recipe['format'] == 'market-mirror-training-settings' and recipe['settings']['hidden'] == 24 and recipe['inputs'] == ['cpi']
    assert client.get('/admin/models/finder/settings.json?id=13').status_code == 404, 'a failed run has no settings'
    from marketmirror.data import indicators
    monkeypatch.setattr(indicators, 'choices', lambda r: {'cpi': 1})
    used = client.post('/admin/models/finder/use', data={'token': token, 'id': '11'}, follow_redirects=False)
    assert used.status_code == 303
    from marketmirror.forecasting.training_settings import load_saved
    settings, epochs = load_saved(repo)
    assert settings.hidden == 24 and settings.layers == 2 and epochs == 2000 and list(indicators.chosen(repo)) == ['cpi']
    assert 'Settings finder results' in client.get('/admin/models').text, 'a link at the bottom of Train'
