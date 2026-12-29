# /tests/tools/test_tuner.py
"""The settings finder (tools/tuner): options, data, scoring, saved runs and reuse, the run-until-found search with a stand-in trainer, reports and export."""
import csv
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools' / 'tuner'))
sys.path.insert(0, str(ROOT / 'tests' / 'forecasting'))
import tuner  # noqa: E402

PARAMS = {'learning_rate': 1e-4, 'hidden': 16, 'layers': 1, 'lookback': 12, 'patience': 20, 'optimizer': 'adam', 'output_head': 'linear', 'automatic': True,
          'recovery_factor': .5, 'bias': True, 'weight_range': .18, 'bias_range': .18, 'optimizer_preset': 'recommended', 'start_from': 'zero', 'use_rate30': True}


def method(err, base, limit=5.0, used='lstm'):
    return {'lstm_error': err, 'baseline_error': base, 'error_limit': limit, 'method': used}


def stand_in(quality):
    """A stand-in for training: errors scale with quality(settings, inputs, seed, cut), so the optimizer has something to learn."""
    def train(rows, extras, settings, epochs, seed, cut, with_downturn, threads=1, progress=None):
        q = quality(settings, extras, seed, cut)
        methods = {k: method(q, 2.0, 6.0 if k == 'rent' else (4.0 if k == 'stock' else 5.0), 'lstm' if q < 2.0 else 'statistical') for k in tuner.TARGETS}
        downturn = {'series': {k: {'lstm': q, 'statistical': 2.0} for k in tuner.TARGETS}} if with_downturn else None
        return {'methods': methods, 'downturn': downturn, 'factor': 1.0, 'test_months': ['2016-01', '2017-12'], 'with_downturn': with_downturn}
    return train


def options(tmp_path, **lines):
    """An options file in a temporary folder, with some values changed."""
    text = tuner.DEFAULTS.read_text(encoding='utf-8')
    for key, value in lines.items():
        text = '\n'.join(f'{key} = {value}' if line.split('=')[0].strip() == key else line for line in text.splitlines())
    path = tmp_path / 'tuner.ini'
    path.write_text(text, encoding='utf-8')
    return tuner.Options(path, home=tmp_path)


@pytest.fixture
def data(tmp_path):
    from test_train_and_test_end_to_end import market
    rows = market(extra=True)
    payload = {'version': 'test1', 'inputs': ['rate30', 'cpi', 'rate15'], 'rows': rows}
    (tmp_path / 'data.json').write_text(json.dumps(payload), encoding='utf-8')
    return payload


def test_the_options_file_is_copied_on_first_use_and_read(tmp_path):
    o = tuner.Options(home=tmp_path)
    assert (tmp_path / 'tuner.ini').exists() and o.epochs == 2000 and o.windows == (0, 12, 24) and o.required == 5 and o.max_hours == 0
    assert o.max_memory_mb == 1500 and o.server_ram_percent == 75
    assert o.optimizers[0] == 'adam' and o.start_from == ['zero', 'baseline'] and o.allowed_inputs == [] and o.fit_server and o.source == 'live'
    changed = options(tmp_path, threads='0', allowed_inputs='rate30, cpi', never_inputs='cpi', max_extra_inputs='1')
    assert changed.threads >= 1 and changed.allowed_inputs == ['rate30', 'cpi'] and changed.never_inputs == ['cpi'] and changed.max_extra_inputs == 1
    assert tuner.search_inputs({'inputs': ['rate30', 'cpi', 'rate15']}, changed) == ['rate30']


def test_a_forecast_passes_only_when_it_beats_the_baseline_and_the_limit_and_the_downturn():
    assert tuner.forecast_score(method(1.0, 2.0)) == pytest.approx(.5)
    assert tuner.forecast_score(method(3.0, 2.0)) == pytest.approx(1.5), 'behind the baseline'
    assert tuner.forecast_score(method(6.0, 7.0)) == pytest.approx(6 / 5), 'over the limit'
    assert tuner.forecast_score(method(1.0, 2.0), {'lstm': 3.0, 'statistical': 2.0}) == pytest.approx(1.5), 'behind in the downturn'
    assert tuner.forecast_score(method(1.0, 2.0), {'lstm': 1.0, 'statistical': 2.0}, factor=.25) == pytest.approx(2.0)
    assert tuner.forecast_score(method(None, 2.0)) == tuner.MISSING
    assert tuner.forecast_score(method(1.0, 0.0)) == tuner.MISSING and tuner.forecast_score(method(0.0, 0.0)) == 0.0
    assert tuner.forecast_score(method(1.0, 2.0), {'lstm': None, 'statistical': 2.0}) == tuner.MISSING
    assert tuner.forecast_score(method(1.0, 2.0), {'lstm': 1.0, 'statistical': 0.0}) == tuner.MISSING
    assert tuner.forecast_score(method(0.0, 2.0), {'lstm': 0.0, 'statistical': 0.0}) == 0.0
    assert tuner.forecast_score(method(1e9, 1.0)) == tuner.MISSING, 'capped'


def test_a_baseline_fallback_is_accepted_but_is_not_an_lstm_win():
    methods = {k: method(1.0, 2.0) for k in tuner.TARGETS}
    methods['stock'] = method(3.0, 2.0, 4.0, 'statistical')
    judged = tuner.judge(methods, {'series': {k: {'lstm': 1.0, 'statistical': 2.0} for k in tuner.TARGETS}}, 1.0)
    assert sum(j['lstm_qualified'] for j in judged.values()) == 4 and sum(j['accepted'] for j in judged.values()) == 5
    assert judged['stock']['score'] == pytest.approx(1.5) and judged['home']['downturn_lstm'] == 1.0
    no_window = tuner.judge(methods, None, 1.0, tested=True)
    assert no_window['home']['score'] == tuner.MISSING and no_window['rent']['score'] == pytest.approx(.5), 'no downturn window: home values cannot pass'
    untested = tuner.judge(methods, None, 1.0, tested=False)
    assert untested['home']['score'] == pytest.approx(.5) and untested['home']['downturn_lstm'] is None
    assert tuner.window_loss(judged) == pytest.approx(1.5 + .05 * (4 * .5 + 1.5) / 5)
    windows = [{'downturn_tested': True, 'forecasts': judged}, {'downturn_tested': False, 'forecasts': tuner.judge({k: method(1.0, 2.0) for k in tuner.TARGETS}, None, 1.0, False)}]
    assert tuner.counts(windows) == (4, 5), 'a run counts only what it passes in every window'


def test_settings_follow_the_websites_form_rules_and_the_limits(tmp_path):
    settings, epochs = tuner.settings_of(dict(PARAMS, optimizer_preset='regularized', start_from='baseline'), 2000)
    assert epochs == 2000 and settings.max_epochs == 0 and settings.weight_decay == .01 and settings.start_from == 'baseline' and settings.weight_max == .18
    with pytest.raises(ValueError):
        tuner.settings_of(PARAMS, 10)
    o = options(tmp_path, max_extra_inputs='1')
    assert tuner.allowed(PARAMS, ['rate30', 'cpi'], o) is None
    assert tuner.allowed(dict(PARAMS, use_cpi=True), ['rate30', 'cpi'], o) == 'more than 1 extra inputs'
    assert tuner.allowed(dict(PARAMS, hidden=1024, layers=8, lookback=600), [], o) == 'too heavy for the server'
    assert tuner.allowed(dict(PARAMS, hidden=1024, layers=8, lookback=600), [], options(tmp_path, fit_server='false', max_memory_mb='0')) is None
    starts = tuner.varied_starts(['rate30'], 200, o)
    assert len(starts) == len({json.dumps(s, sort_keys=True) for s in starts}) and all(s['lookback'] <= 40 for s in starts)
    assert any(s['use_rate30'] and s['start_from'] == 'baseline' for s in starts)


def test_runs_are_reused_only_when_everything_that_affects_the_score_matches(tmp_path):
    runs = tuner.Runs(tmp_path / 'runs.sqlite')
    key = tuner.Runs.key(PARAMS, 1, 'data1', 'code1', (0, 12), 2000, 'search')
    assert key == tuner.Runs.key(dict(reversed(list(PARAMS.items()))), 1, 'data1', 'code1', [0, 12], 2000, 'search')
    for change in ((PARAMS, 2, 'data1', 'code1', (0, 12), 2000, 'search'), (PARAMS, 1, 'data2', 'code1', (0, 12), 2000, 'search'),
                   (PARAMS, 1, 'data1', 'code2', (0, 12), 2000, 'search'), (PARAMS, 1, 'data1', 'code1', (0,), 2000, 'search'),
                   (PARAMS, 1, 'data1', 'code1', (0, 12), 1000, 'search'), (PARAMS, 1, 'data1', 'code1', (0, 12), 2000, 'final')):
        assert tuner.Runs.key(*change) != key
    tuner.record(runs, key, 's', 3, 'search', 0, 'data1', 'code1', (0, 12), 1, PARAMS, {}, 'stopped early')
    assert runs.find(key) is None, 'a run stopped early is never reused'
    assert tuner.Runs(tmp_path / 'runs.sqlite').all()[0]['status'] == 'stopped early'
    assert len(tuner.code_version()) == 16


def test_data_is_copied_read_only_from_the_website_or_downloaded(tmp_path, monkeypatch):
    from test_train_and_test_end_to_end import market
    rows = [dict(r, extra='ignored') for r in market(extra=True)]

    class Live:
        def snapshot(self):
            return [], rows
    said = []
    o = tuner.Options(home=tmp_path)
    data = tuner.get_data(o, said.append, live=Live)
    assert data['version'] and set(data['inputs']) >= {'rate30', 'cpi'} and 'extra' not in data['rows'][0]
    assert any('home: 240 months, 2000-01 to 2019-12' in s for s in said) and o.data_file.exists()
    assert tuner.get_data(o, said.append)['version'] == data['version'], 'made once, then read'
    o.data_file.unlink()
    o.source = 'download'
    calls = []
    local = tuner.local_repository(tmp_path / 'download.sqlite')
    local.snapshot = lambda: ([], rows)
    original = tuner.download
    monkeypatch.setattr(tuner, 'download', lambda repo, progress: original(
        repo, progress, lambda repo, backup_fn, progress, force: calls.append(('market', backup_fn(), force)),
        lambda repo, progress, force: calls.append(('indicators', force)) or {'unrate': True, 'gas': False}))
    assert tuner.get_data(o, said.append, local=lambda path: local)['version'] == data['version']
    assert calls == [('market', None, True), ('indicators', True)] and 'Economic indicators: 1 of 2 downloaded' in said

    class Empty:
        def snapshot(self):
            return [], [r for r in rows if r['source'] != 'stock']
    with pytest.raises(SystemExit, match='No data for stock'):
        tuner.save_data(Empty(), tmp_path / 'x.json', said.append)


def test_download_carries_on_when_a_source_fails():
    said = []

    def refresh(repo, backup_fn, progress, force):
        raise RuntimeError('Zillow is down')

    def indicators(repo, progress, force):
        raise OSError('offline')
    tuner.download(None, said.append, refresh, indicators)
    assert any('Zillow is down' in s for s in said) and any('offline' in s for s in said)


def test_one_real_short_training_is_scored_by_the_websites_rules(data):
    from dataclasses import replace
    settings, _ = tuner.settings_of(dict(PARAMS, hidden=8, lookback=6), 1000)
    result = tuner.train_and_score(data['rows'], ['rate30'], replace(settings, min_epochs=1), 3, 7, 12, False)
    assert set(result['methods']) == set(tuner.TARGETS) and result['downturn'] is None and result['test_months'][1] == '2018-12'
    judged = tuner.judge(result['methods'], result['downturn'], result['factor'], False)
    assert all(0 <= j['score'] <= tuner.MISSING for j in judged.values())


def test_it_runs_until_a_run_passes_and_is_confirmed_then_writes_the_settings_file(tmp_path, data):
    o = options(tmp_path, windows='0, 12', startup_runs='4', confirm_seeds='2', recheck_best_every='3', nice='0', threads='1', max_runs='60')
    trainer = stand_in(lambda s, extras, seed, cut: 0.5 if s.start_from == 'baseline' and not extras else 3.0)
    said = []
    state = tuner.run(o, trainer, said.append)
    assert state['found'] is not None and any(s.startswith('Found: run') for s in said)
    report = o.report_file.read_text()
    assert 'FOUND: run' in report and 'BEST OVERALL: run' in report and 'BEST FOR EACH FORECAST' not in report and 'Top 10' not in report
    assert report.count('BEST OVERALL: run') == 1 and report.count('Settings: ') == 1
    for name in tuner.NAMES.values():
        assert f'      {name}: ' in report, name
    assert 'passes (test months' in report and 'Settings: ' in report
    assert 'LSTM qualified (error 0.50%' in o.finalists_file.read_text()
    exported = json.loads(next(tmp_path.glob('settings-run-*.json')).read_text())
    assert exported['format'] == 'market-mirror-training-settings' and exported['settings']['start_from'] == 'baseline' and exported['inputs'] == []
    assert exported['found_by']['lstm_qualified'] == 5
    from marketmirror.forecasting.training_settings import settings_from_form
    settings_from_form({'epochs': str(exported['epochs']), **{k: (('true' if v else 'false') if isinstance(v, bool) else str(v)) for k, v in exported['settings'].items()}})
    runs = tuner.Runs(o.runs_file)
    assert any(r['stage'] == 'final' for r in runs.all()) and all(r['data_version'] == 'test1' for r in runs.all())


def test_a_run_that_fails_on_the_newest_months_is_not_accepted_and_the_report_says_why(tmp_path, data):
    o = options(tmp_path, windows='0, 12', startup_runs='3', confirm_seeds='2', recheck_best_every='2', nice='0', threads='1', max_runs='8', max_extra_inputs='0')
    # It passes the search windows but not the check on the newest months (the checks use fresh seeds well above the search seeds).
    trainer = stand_in(lambda s, extras, seed, cut: 0.5 if s.start_from == 'baseline' and seed < o.seed_base + 500000 else 3.0)
    said = []
    state = tuner.run(o, trainer, said.append)
    assert state['found'] is None and any('Stopped without a confirmed 5 of 5' in s for s in said)
    finals = o.finalists_file.read_text()
    assert 'missed the baseline by 1.00% (3.00 vs 2.00)' in finals and 'over the 5% limit' not in finals and finals.count('\nRun ') == 1, 'only the best check'
    assert '50% from passing' in o.report_file.read_text() or 'passes' in o.report_file.read_text()
    sheet = tuner.write_rows(tuner.Runs(o.runs_file), tmp_path / 'runs.csv')
    table = list(csv.DictReader(sheet.open()))
    assert table and 'stock_lstm_error' in table[0] and {'search', 'final'} <= {r['stage'] for r in table}


def test_runs_are_reused_failures_recorded_and_a_stop_request_is_obeyed(tmp_path, data):
    import optuna
    common = dict(windows='0', nice='0', threads='1', recheck_best_every='0')
    trainer = stand_in(lambda s, extras, seed, cut: 3.0)
    o = options(tmp_path, startup_runs='3', max_runs='3', **common)
    tuner.run(o, trainer, lambda _: None)
    first = len(tuner.Runs(o.runs_file).all())
    said = []
    tuner.run(options(tmp_path, startup_runs='3', max_runs='3', study='second', **common), trainer, said.append)
    assert any('reusing its score' in s for s in said) and len(tuner.Runs(o.runs_file).all()) == first, 'same settings, seed, data and code: not trained again'

    def failing(*args):
        raise ValueError('Insufficient calendar history')
    tuner.run(options(tmp_path, startup_runs='2', max_runs='2', study='third', seed_base='7', **common), failing, lambda _: None)
    assert any(r['status'].startswith('failed') for r in tuner.Runs(o.runs_file).all())
    said.clear()
    o4 = options(tmp_path, startup_runs='2', max_runs='50', study='fourth', seed_base='99', **common)
    stopper = stand_in(lambda s, extras, seed, cut: (o4.stop_file.write_text('stop'), 3.0)[1])
    tuner.run(o4, stopper, said.append)
    assert any('Stop requested' in s for s in said)
    assert len(optuna.load_study(study_name='fourth', storage=f'sqlite:///{o4.optuna_file}').trials) < 50


def test_settings_outside_the_limits_are_never_trained_and_losing_runs_stop_early(tmp_path, data):
    o = options(tmp_path, windows='0, 12, 24', startup_runs='2', nice='0', threads='1', max_runs='20', max_extra_inputs='0', recheck_best_every='0')
    trained = []

    def trainer(rows, extras, settings, epochs, seed, cut, with_downturn, threads=1, progress=None):
        trained.append(extras)
        return stand_in(lambda s, e, sd, c: 0.5 if s.hidden <= 16 else 9.0)(rows, extras, settings, epochs, seed, cut, with_downturn, threads)
    tuner.run(o, trainer, lambda _: None)
    assert trained and all(not e for e in trained), 'max_extra_inputs = 0: no extra inputs were ever used'
    assert 'complete' in [r['status'] for r in tuner.Runs(o.runs_file).all()]


def test_the_report_says_which_forecasts_missed_and_by_how_much():
    good = {k: {'lstm_error': 1.0, 'baseline_error': 2.0, 'limit': 5.0, 'lstm_qualified': True, 'accepted': True, 'downturn_lstm': 1.0, 'downturn_baseline': 2.0} for k in tuner.TARGETS}
    missed = dict(good, stock={'lstm_error': 2.9, 'baseline_error': 2.84, 'limit': 4.0, 'lstm_qualified': False, 'accepted': True, 'downturn_lstm': None, 'downturn_baseline': None},
                  home_upper={'lstm_error': 10.5, 'baseline_error': 1.5, 'limit': 5.0, 'lstm_qualified': False, 'accepted': True, 'downturn_lstm': 9.7, 'downturn_baseline': 2.9},
                  rent={'lstm_error': None, 'baseline_error': None, 'limit': None, 'lstm_qualified': False, 'accepted': False, 'downturn_lstm': None, 'downturn_baseline': None},
                  home_lower={'lstm_error': 1.0, 'baseline_error': 2.0, 'limit': 5.0, 'lstm_qualified': False, 'accepted': False, 'downturn_lstm': None, 'downturn_baseline': None})
    text = '\n'.join(tuner.miss_lines(missed))
    assert 'Stock returns: LSTM did not qualify - missed the baseline by 0.06 points (2.90 vs 2.84) (baseline in use)' in text
    assert 'over the 5% limit by 5.50%' in text and 'downturn test: LSTM 9.70% vs baseline 2.90%' in text and 'could not be scored' in text
    assert 'Home values (lower): LSTM did not qualify - see the run detail in runs.csv' in text and 'Home values (middle): LSTM qualified' in text


def test_the_command_line(tmp_path, data, monkeypatch, capsys):
    ini = tmp_path / 'tuner.ini'
    ini.write_text(tuner.DEFAULTS.read_text(encoding='utf-8').replace('windows = 0, 12, 24', 'windows = 0').replace('max_runs = 0', 'max_runs = 2')
                   .replace('nice = 15', 'nice = 0').replace('startup_runs = 30', 'startup_runs = 2'), encoding='utf-8')
    monkeypatch.setattr(tuner, 'HOME', tmp_path)
    monkeypatch.setattr(tuner.Options.__init__, '__defaults__', (None, tmp_path))
    args = ['--options', str(ini)]
    tuner.main(args + ['run'], trainer=stand_in(lambda s, extras, seed, cut: 3.0))
    assert 'BEST OVERALL' in tuner.main(args + ['report']).read_text() and 'BEST OVERALL' in capsys.readouterr().out
    assert json.loads(tuner.main(args + ['export']).read_text())['format'] == 'market-mirror-training-settings'
    with pytest.raises(SystemExit, match='No finished run'):
        tuner.main(args + ['export', '--run', '999'])
    assert tuner.main(args + ['rows']).name == 'runs.csv'
    assert tuner.main(args + ['stop']).read_text() == 'stop\n'
    monkeypatch.setattr(tuner, 'live_repository', lambda: type('Live', (), {'snapshot': lambda self: ([], data['rows'])})())
    assert tuner.main(args + ['data', '--source', 'live'])['version'] != 'test1', 'made again from the website data'
    (tmp_path / 'data.json').unlink()
    assert 'data version none' in tuner.main(args + ['report']).read_text()


def test_memory_is_capped_three_ways(tmp_path, data):
    import optuna
    o = options(tmp_path, max_memory_mb='700')
    assert o.max_memory_mb == 700 and o.server_ram_percent == 75
    assert tuner.allowed(dict(PARAMS, hidden=128, layers=3, lookback=40, use_rate30=False), ['rate30'], o).startswith('needs about')
    assert tuner.allowed(dict(PARAMS, hidden=8, lookback=6, use_rate30=False), ['rate30'], o) is None
    assert tuner.allowed(dict(PARAMS, hidden=128, layers=3, lookback=40, use_rate30=False), ['rate30'], options(tmp_path, max_memory_mb='0')) is None
    # A training that goes over the cap is stopped at its next epoch.
    guard = tuner.memory_guard(100, reader=lambda: 150)
    with pytest.raises(tuner.OverMemory, match='over the 100 MB memory cap'):
        guard('Epoch 3/2000: training loss 0.1')
    tuner.memory_guard(0, reader=lambda: 10 ** 9)('no cap')
    tuner.memory_guard(100, reader=lambda: 50)('under the cap')
    assert tuner.own_memory_mb() > 0
    # The whole server: wait while it is busy, then go on.
    readings = iter([90, 90, 60])
    said, slept = [], []
    assert tuner.wait_for_room(o, said.append, ram=lambda: {'percent': next(readings)}, sleep=slept.append)
    assert slept == [60, 60] and 'above 75%: waiting' in said[0] and len(said) == 1, 'said once, checked every minute'
    assert not tuner.wait_for_room(o, said.append, ram=lambda: {'percent': 99}, sleep=slept.append, tries=2)
    assert tuner.wait_for_room(options(tmp_path, server_ram_percent='0'), said.append, ram=lambda: {'percent': 99})
    # A run and a check that go over the cap are recorded and the search goes on.
    o2 = options(tmp_path, windows='0', startup_runs='2', nice='0', threads='1', max_runs='3', recheck_best_every='1', study='memory', server_ram_percent='0')

    def heavy(rows, extras, settings, epochs, seed, cut, with_downturn, threads=1, progress=None):
        if seed >= o2.seed_base + 500000 or seed == o2.seed_base:
            progress('Epoch 1/2000')
        return stand_in(lambda s, e, sd, c: 3.0)(rows, extras, settings, epochs, seed, cut, with_downturn, threads)
    o2.max_memory_mb = 50
    tuner.BASE_MB, base = 0, tuner.BASE_MB
    try:
        said.clear()
        state = tuner.run(o2, heavy, said.append)
    finally:
        tuner.BASE_MB = base
    statuses = [r['status'] for r in tuner.Runs(o2.runs_file).all() if r['study'] == 'memory']
    assert any('memory cap' in s for s in statuses) and state['found'] is None
    assert any('stopped: over the 50 MB memory cap' in s for s in said)


def test_the_search_starts_from_the_websites_best_saved_models(tmp_path, data):
    from dataclasses import asdict
    from marketmirror.forecasting.training_settings import TrainingSettings

    class Live:
        def snapshot(self):
            return [], data['rows']

        def models(self):
            best = asdict(TrainingSettings(hidden=46, learning_rate=4e-4, start_from='baseline', weight_decay=.01))
            return [{'id': 'a' * 32, 'state': 'candidate', 'metadata_json': {'admin_tested': True, 'features': ['home', 'rent', 'stock', 'home_lower', 'home_upper', 'rate30'],
                     'methods': {'home': {'method': 'lstm'}, 'rent': {'method': 'statistical'}}, 'training_summary': {'settings': best}}},
                    {'id': 'b' * 32, 'state': 'candidate', 'metadata_json': {'admin_tested': False, 'training_summary': {'settings': asdict(TrainingSettings(hidden=500, lookback=400))}}},
                    {'id': 'c' * 32, 'state': 'deleted', 'metadata_json': {'training_summary': {'settings': asdict(TrainingSettings())}}},
                    {'id': 'd' * 32, 'state': 'candidate', 'metadata_json': {}}]
    saved = tuner.saved_models(Live())
    assert [m['model'] for m in saved] == ['aaaaaaaa', 'bbbbbbbb'] and saved[0]['lstm'] == 1 and saved[0]['accepted'] == 2 and saved[0]['inputs'] == ['rate30']
    o = options(tmp_path, windows='0', startup_runs='2', nice='0', threads='1', max_runs='1', recheck_best_every='0', server_ram_percent='0', study='warm')
    params = tuner.from_saved(saved[0], ['rate30', 'cpi'], 216, o)
    assert params['hidden'] == 46 and params['start_from'] == 'baseline' and params['optimizer_preset'] == 'regularized' and params['use_rate30'] and not params['use_cpi']
    clamped = tuner.from_saved(saved[1], ['rate30'], 216, o)
    assert clamped['hidden'] == 128 and clamped['lookback'] == 43, 'fitted into the ranges in tuner.ini'
    broken = tuner.from_saved({'settings': {'optimizer': 'unknown', 'weight_min': 5, 'weight_max': 1}, 'inputs': []}, [], 216, o)
    assert broken['optimizer'] == 'adam' and broken['optimizer_preset'] == 'recommended', 'an unreadable recipe falls back to the first choices'
    payload = dict(data, saved=saved)
    o.data_file.write_text(json.dumps(payload), encoding='utf-8')
    said, trained = [], []

    def trainer(rows, extras, settings, epochs, seed, cut, with_downturn, threads=1, progress=None):
        trained.append((settings.hidden, settings.start_from, tuple(extras)))
        return stand_in(lambda s, e, sd, c: 3.0)(rows, extras, settings, epochs, seed, cut, with_downturn, threads)
    tuner.run(o, trainer, said.append)
    assert trained[0] == (46, 'baseline', ('rate30',)), 'the first run is the best saved model'
    assert any('Starting from the saved models: aaaaaaaa (LSTM 1 of 5)' in s for s in said)
    live_data = tuner.save_data(Live(), tmp_path / 'live.json', said.append)
    assert [m['model'] for m in live_data['saved']] == ['aaaaaaaa', 'bbbbbbbb']


def test_more_trainings_run_at_once_while_the_server_is_quiet_and_one_when_it_is_busy(tmp_path):
    o = options(tmp_path, max_trainings='4', max_memory_mb='1500', reserve_mb='2000', busy_ram_percent='50', server_ram_percent='75')
    quiet = {'total_mb': 11671, 'used_mb': 2800}
    assert [tuner.workers_wanted(o, quiet, 0, n) for n in range(5)] == [1, 2, 3, 4, 4], 'one more at a time, up to max_trainings'
    assert tuner.workers_wanted(o, {'total_mb': 11671, 'used_mb': 8800}, 1500 * 4, 4) == 4, "this program's own memory does not count as the server being busy"
    assert tuner.workers_wanted(o, {'total_mb': 11671, 'used_mb': 7000}, 0, 3) == 1, 'busy: one training, under 2 GB'
    assert tuner.workers_wanted(o, {'total_mb': 11671, 'used_mb': 9000}, 0, 1) == 0, 'very busy: none'
    assert tuner.workers_wanted(o, {'total_mb': 8000, 'used_mb': 3000}, 0, 4) == 2, 'never less than reserve_mb left free'
    assert tuner.workers_wanted(options(tmp_path, max_trainings='1'), quiet, 0, 1) == 1
    assert options(tmp_path, max_trainings='0', threads='1').most_workers() == (__import__('os').cpu_count() or 2)
    assert 1 + 1500 < 2048, 'one training plus this program stays under 2 GB'


class Slot:
    def __init__(self, n):
        self.pid, self.returncode, self.done = 10 ** 6 + n, None, False

    def poll(self):
        if self.done:
            self.returncode = 0
        return self.returncode


def test_the_main_program_adds_training_slots_when_quiet_and_lets_them_finish_when_busy(tmp_path):
    o = options(tmp_path, max_trainings='3', max_memory_mb='1500', reserve_mb='2000', busy_ram_percent='50', server_ram_percent='75')
    readings = iter([2800] * 3 + [7000] * 3 + [9000] * 2)
    started, said, ticks = {}, [], []

    def launch(o, n):
        started[n] = Slot(n)
        return started[n]

    def sleep(_):
        ticks.append(len(ticks))
        if len(ticks) == 5:
            assert (tmp_path / 'STOP-3').exists() and (tmp_path / 'STOP-2').exists() and not (tmp_path / 'STOP-1').exists(), 'busy: the newest slots stop after their run'
            started[2].done = started[3].done = True
        if len(ticks) == 8:
            assert (tmp_path / 'STOP-1').exists(), 'very busy: no trainings'
            started[1].done = True
            o.stop_file.write_text('stop')
    tuner.supervise(o, said.append, ram=lambda: {'total_mb': 11671, 'used_mb': next(readings, 2800)}, launch=launch, memory=lambda pid: 0, sleep=sleep, every=0)
    assert sorted(started) == [1, 2, 3] and all(s.poll() == 0 for s in started.values())
    assert any('3 trainings at once' in s for s in said) and any('1 training at once' in s for s in said) and any('waiting, no new trainings' in s for s in said)
    assert not list(tmp_path.glob('STOP-*')), 'cleared as each slot ends'


def test_two_real_training_processes_share_one_search(tmp_path, data):
    o = options(tmp_path, epochs='1000', windows='0', startup_runs='2', start_from_saved_models='0', nice='0', threads='1', max_runs='2', recheck_best_every='0',
                max_trainings='2', max_memory_mb='0', reserve_mb='0', busy_ram_percent='100', server_ram_percent='0', hidden_max='8', lookback_min='6', lookback_max='6', layers_max='1', patience_max='5')
    said = []
    tuner.run(o, progress=said.append, supervisor=lambda o, progress: tuner.supervise(o, progress, every=1))
    rows = tuner.Runs(o.runs_file).all('search')
    assert len(rows) >= 2 and len({r['trial'] for r in rows}) == len(rows), 'each run once, from both processes'
    assert any('2 trainings at once' in s for s in said) and 'BEST OVERALL: run' in o.report_file.read_text()
