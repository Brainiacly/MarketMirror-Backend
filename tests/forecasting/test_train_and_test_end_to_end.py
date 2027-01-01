# /tests/forecasting/test_train_and_test_end_to_end.py
# One real training run and one real independent test on a small made-up market (a tiny network so it runs in seconds):
# frozen files and checksums, the five testing steps, the downturn refit, stored forecasts, a canceled run and a failed test.
import json
import numpy as np
import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from marketmirror.database.repository import Repository
from marketmirror.forecasting import five_series as fs
from marketmirror.forecasting.training_settings import TrainingSettings

MONTHS = pd.period_range('2000-01', '2019-12', freq='M').astype(str).tolist()


def market(extra=False):
    """Twenty years: steady growth with a real 2008 housing decline, rent, stock returns, CPI and the 30-year rate."""
    rng = np.random.default_rng(3)
    rows, home, rent = [], 300_000.0, 1_800.0
    for i, m in enumerate(MONTHS):
        drop = 2007 <= int(m[:4]) <= 2009
        home *= 1 + (-.012 if drop else .004) + rng.normal(0, .002)
        rent *= 1.003 + rng.normal(0, .001)
        for key, value in (('home', home), ('home_lower', home * .7), ('home_upper', home * 1.6), ('rent', rent)):
            rows.append({'source': key, 'region': fs.CITY, 'month': m, 'value': value})
        rows.append({'source': 'stock', 'region': 'US', 'month': m, 'value': .006 + rng.normal(0, .03)})
        rows.append({'source': 'cpi', 'region': 'US', 'month': m, 'value': 170 * 1.002 ** i})
        rows.append({'source': 'rate30', 'region': 'US', 'month': m, 'value': 6.0})
        if extra:
            rows.append({'source': 'rate15', 'region': 'US', 'month': m, 'value': 5.0 + rng.normal(0, .1)})
    return rows


@pytest.fixture
def setup(tmp_path, monkeypatch):
    repo = Repository(create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)); repo.initialize()
    rows = market(extra=True)
    monkeypatch.setattr(repo, 'snapshot', lambda: ([], rows))
    monkeypatch.setattr(fs, 'ROOT', tmp_path)
    return repo, tmp_path


SMALL = TrainingSettings(hidden=8, lookback=6, patience=3, max_epochs=0, output_head='tanh')


def test_a_real_training_then_test_saves_files_scores_each_series_and_stores_forecasts(setup):
    repo, root = setup
    said = []
    version = fs.train_candidate(repo, 12, optional=('rate15',), settings=SMALL, progress=said.append)
    record = next(m for m in repo.models() if m['id'] == version)
    folder = (root / record['artifact']).parent
    assert {'weights.pt', 'training-data.json', 'metadata.json', 'TrainingSummary.txt', 'TrainingEpochs.csv'} <= {p.name for p in folder.iterdir()}
    assert any(s.startswith('Extra inputs: rate15') for s in said) and any(s.startswith('TrainChart ') for s in said)
    meta = record['metadata_json']
    assert meta['features'][5:] == ['rate15'] and meta['artifact_sha256'] == fs.sha(folder / 'weights.pt') and not meta['admin_tested']

    steps = []
    tested = fs.test_candidate(repo, record, progress=steps.append)
    assert [s for s in steps if s[:12] in {f'Testing {n}/5:' for n in range(1, 6)} and 'past period' not in s][:5] == [
        'Testing 1/5: scoring verified holdout observations and baselines', 'Testing 2/5: generating and reproducing frozen forecasts',
        'Testing 3/5: independent downturn and earlier test periods (each must pass)', 'Testing 4/5: current data and output compatibility', 'Testing 5/5: cumulative diagnostics and saving evidence']
    assert tested['admin_tested'] and tested['artifact_reproduced'] is True
    # Several earlier periods, each refit only on data before it, are scored like the holdout and summed up per forecast.
    periods = tested['past_periods']
    assert len(periods['periods']) == 4 and all(p['fit_through'] < p['first'] for p in periods['periods'])
    assert all(set(p['series']) == set(fs.TARGETS) for p in periods['periods']) and periods['beaten']['stock'].endswith('of 4')
    # NFR-MOD-03: the home value forecast is judged in the downturn and in every earlier period with its data, and each result is kept.
    checks = tested['methods']['home']['period_checks']
    assert checks[0]['downturn'] and len(checks) == 5 and all({'lstm_passed', 'baseline_passed', 'limit'} <= set(c) for c in checks)
    assert any('past period 4 of 4' in s for s in steps)
    for key, m in tested['methods'].items():
        if m['method'] == 'none':
            assert m['supported_months'] == 0 and m['range_check'] is None
        else:
            assert all(p['lstm_passed' if m['method'] == 'lstm' else 'baseline_passed'] for p in m['period_checks'])
            assert m['range_check'] is None or 0 <= m['range_check']['share'] <= 1
    assert tested['downturn_evaluation'] and tested['downturn_evaluation']['first'].startswith(('2006', '2007', '2008'))
    assert set(tested['methods']) == set(fs.TARGETS) and all('reason' in v for v in tested['methods'].values())
    assert tested['input_tests']['inputs'][0]['input'] == 'rate15' and tested['input_tests']['inputs'][0]['available_now']
    assert any(s.startswith('Chart ') for s in steps) and any(s.startswith('Input rate15:') for s in steps)
    summary = (folder / 'TestingSummary.txt').read_text(encoding='utf-8')
    assert 'never tested in a falling market' in tested['methods']['rent']['reason'] and '"rent_downturn_note": "The rent history has no downturn' in summary
    assert 'TestingSummary' in summary and json.loads((folder / 'metadata.json').read_text())['admin_tested']

    # A second test replays against the stored forecast rows instead of reloading the weights.
    again = fs.test_candidate(repo, next(m for m in repo.models() if m['id'] == version), progress=lambda _: None)
    assert again['admin_tested'] and fs.lstm_count(again['methods']) == sum(v['method'] == 'lstm' for v in again['methods'].values())

    # Changed files are refused, and the failure is written next to the model.
    (folder / 'weights.pt').write_bytes(b'changed')
    with pytest.raises(ValueError, match='checksums'):
        fs.test_candidate(repo, record, progress=lambda _: None)
    assert 'checksums' in (folder / 'TestingSummary.txt').read_text(encoding='utf-8')


def test_stopping_during_training_or_testing(setup):
    repo, root = setup
    with pytest.raises(fs.Canceled, match='partial model'):
        fs.train_candidate(repo, 12, settings=SMALL, progress=lambda _: None, stop_requested=iter([False] * 5 + [True] * 10_000).__next__)
    assert not repo.models() and not any((root / 'runtime' / 'models').iterdir())
    version = fs.train_candidate(repo, 12, settings=SMALL, progress=lambda _: None)
    record = next(m for m in repo.models() if m['id'] == version)
    with pytest.raises(fs.Canceled, match='No score was saved'):
        fs.test_candidate(repo, record, progress=lambda _: None, stop_requested=lambda: True)
    assert not next(m for m in repo.models() if m['id'] == version)['metadata_json']['admin_tested']


def test_training_problems_are_written_down(setup, monkeypatch):
    repo, root = setup
    monkeypatch.setattr(fs, 'fit_model', lambda *a, **k: (_ for _ in ()).throw(ValueError('Nonfinite training loss')))
    with pytest.raises(ValueError, match='Nonfinite'):
        fs.train_candidate(repo, 12, settings=SMALL, progress=lambda _: None)
    summary = next((root / 'runtime' / 'models').glob('*/TrainingSummary.txt')).read_text(encoding='utf-8')
    assert 'Nonfinite training loss' in summary and '"fit"' in summary


def test_horizon_diagnostics_and_downturn_window_on_real_shapes():
    months, a, series, features = fs.prepare(market())
    tr, va = fs.split(a, 6)
    net, mean, sd, _ = fs.fit_model(a[:va], SMALL, 6, tr, va, seed=11)
    diag = fs.horizon_diagnostics(net, a, SMALL, mean, sd, tr, va, horizons=(1, 12, 500))
    assert diag['1']['origins'] > 0 and diag['12']['series']['home']['unit'] == 'cumulative level MAPE (%)'
    assert diag['500'] == {'origins': 0, 'series': {}}
    i = fs.downturn_window(a, 6, va)
    assert months[i][:4] in ('2006', '2007', '2008') and np.prod(1 + a[i:i + 12, 0]) < 1
    flat = a.copy(); flat[:, 0] = .001
    assert fs.downturn_window(flat, 6, va) is None
    assert fs.downturn_test(flat, series, months, SMALL, 6, lambda _: None, validation_end=va) is None
    said = []
    result = fs.downturn_test(a, series, months, SMALL, 100, said.append, seed=5)
    assert result['seed'] == 5 and any('downturn refit epoch 100' in s for s in said) and result['series']['home']['coverage_passed']
    metrics = fs.validation_metrics(net, a, SMALL, mean, sd, tr, va)
    assert set(metrics) == set(fs.TARGETS) and metrics['home']['months'] > 0


def test_the_model_in_use_can_be_checked_against_todays_rules_without_changing_it(setup, monkeypatch):
    from marketmirror.operations import pipeline
    repo, root = setup
    version = fs.train_candidate(repo, 12, settings=SMALL, progress=lambda _: None)
    fs.test_candidate(repo, next(m for m in repo.models() if m['id'] == version), progress=lambda _: None)
    before = next(m for m in repo.models() if m['id'] == version)
    folder = (root / before['artifact']).parent
    manifest = (folder / 'metadata.json').read_text()
    said = []
    got = pipeline.check(repo, version, progress=said.append)
    after = next(m for m in repo.models() if m['id'] == version)
    assert after['metadata_json'] == before['metadata_json'] and after['state'] == before['state'], 'the model and its saved test are untouched'
    assert (folder / 'metadata.json').read_text() == manifest
    saved = fs.check_result(version)
    assert saved['checked_at'] and saved['methods'] == got['methods'] and set(saved['methods']) == set(fs.TARGETS)
    assert [m['methods'][k]['lstm_error'] for m in (saved, before['metadata_json']) for k in ('home',)][0] == before['metadata_json']['methods']['home']['lstm_error'], \
        'same frozen weights and data, same scores'
    assert said[0] == 'Model check started: ' + version and said[-1].startswith('Model check finished:')
    assert fs.check_result('f' * 32) is None
    import pytest
    with pytest.raises(ValueError):
        pipeline.check(repo, 'nope')


def test_derived_inputs_are_worked_out_from_their_series_and_kept_frozen():
    rows = [{'source': 'home', 'region': fs.CITY, 'month': m, 'value': 500000 + i * 1000} for i, m in enumerate(MONTHS)]
    rows += [{'source': k, 'region': fs.CITY, 'month': m, 'value': 400000 + i * 900} for k in ('home_lower', 'home_upper') for i, m in enumerate(MONTHS)]
    rows += [{'source': 'rent', 'region': fs.CITY, 'month': m, 'value': 2000 + i} for i, m in enumerate(MONTHS)]
    rows += [{'source': 'stock', 'region': 'US', 'month': m, 'value': .01} for m in MONTHS]
    rows += [{'source': 'rate30', 'region': 'US', 'month': m, 'value': 3 + i * .01} for i, m in enumerate(MONTHS)]
    rows += [{'source': 'cpi', 'region': 'US', 'month': m, 'value': 250 + i * .5} for i, m in enumerate(MONTHS)]
    months, a, series, features = fs.prepare(rows, ('rate30_change12', 'payment_burden'))
    assert features[5:] == ('rate30_change12', 'payment_burden')
    m = months[24]
    assert series['rate30_change12'][m] == pytest.approx(.12), '12 months of +0.01 points'
    i = 3 + 24 * .01
    pay = (500000 + 24 * 1000) * (i / 1200) / (1 - (1 + i / 1200) ** -360)
    assert series['payment_burden'][m] == pytest.approx(pay / (250 + 24 * .5))
    assert months[5] not in series['rate30_change12'], 'no change before 12 months of rates exist'
    again = [{'source': k, 'region': fs.CITY if k in ('home', 'home_lower', 'home_upper', 'rent') else 'US', 'month': mm, 'value': v} for k, s in series.items() for mm, v in s.items()]
    _, b, frozen, _ = fs.prepare(again, features[5:])
    assert np.allclose(a, b, equal_nan=True), 'a frozen copy (no CPI or rate rows) reads back exactly the same'
    assert any(v < 0 for v in fs.derive('rate30_change12', {'rate30': {'2020-01': 4.0, '2021-01': 3.0}}).values()), 'a falling rate stays negative'


def test_training_for_twelve_months_chains_the_model_exactly_as_the_tests_do():
    import torch
    months, a, series, features = fs.prepare(market())
    tr, va = fs.split(a, 6)
    net, mean, sd, _ = fs.fit_model(a[:va], SMALL, 6, tr, va, seed=11)
    x, y, mask, _, _, ix = fs.fitting_data(a, 6, tr, va)
    with torch.no_grad():
        chained = fs.twelve_month_chain(net, x, a.shape[1], mean, sd).numpy()
    actual = fs.twelve_month_targets(a, ix)
    base = fs.baseline(a, tr)
    tested = fs.recursive_errors(net, a, SMALL, mean, sd, base, 6, len(a), 12)
    ours = chained[np.isfinite(actual[:, 0]), 0]
    assert len(ours) == len(tested['home'][0])
    assert np.allclose(fs.errors(ours, actual[np.isfinite(actual[:, 0]), 0], 0), tested['home'][0]), 'the training chain is the tested 12-month forecast'
    stock = np.isfinite(actual[:, 2])
    assert np.allclose(np.abs(chained[stock, 2] - actual[stock, 2]) * 100, tested['stock'][0])
    assert fs.twelve_weight(1, 1500) == 0 and fs.twelve_weight(50, 1500) == 0 and fs.twelve_weight(100, 1500) == pytest.approx(.5) and fs.twelve_weight(150, 1500) == fs.TWELVE_WEIGHT == fs.twelve_weight(1400, 1500)
    assert fs.twelve_schedule(1500) == (50, 150) and fs.twelve_schedule(12) == (4, 8), 'a short round keeps the same shape'


def test_the_twelve_month_cost_is_small_inside_a_limit_and_steep_outside():
    import torch
    real = np.zeros((1, 5))
    cost = lambda pct: float(fs.twelve_month_loss(torch.tensor([[pct / 100, 0., 0., 0., 0.]], dtype=torch.float64), real))
    assert cost(0) == 0 and 0 < cost(4) < cost(5) and cost(5) == pytest.approx(fs.TWELVE_INSIDE / 5)
    assert cost(10) - cost(5) > 10 * (cost(5) - cost(0)), 'past the limit it climbs far faster'
    gaps = np.full((1, 5), np.nan)
    assert fs.twelve_month_loss(torch.zeros((1, 5), dtype=torch.float64), gaps) is None, 'nothing real to score'


def test_a_model_trained_for_twelve_months_trains_tests_and_says_so(setup):
    repo, root = setup
    twelve = TrainingSettings(hidden=8, lookback=6, patience=3, max_epochs=0, output_head='tanh', train_for='twelve')
    said = []
    version = fs.train_candidate(repo, 12, settings=twelve, progress=said.append)
    assert any(s.startswith('Training for the 12-month forecast:') and 'only epochs from then on can be saved' in s for s in said)
    found = next(m for m in repo.models() if m['id'] == version)
    summary = found['metadata_json']['training_summary']
    assert summary['best_epoch'] >= fs.twelve_schedule(12)[1], 'the saved epoch comes after the 12-month score counts in full'
    assert summary['settings']['train_for'] == 'twelve'
    fs.test_candidate(repo, found, progress=lambda _: None)
    tested = next(m for m in repo.models() if m['id'] == version)
    assert set(tested['metadata_json']['methods']) == set(fs.TARGETS)
    with pytest.raises(ValueError):
        TrainingSettings(train_for='forever')
    assert TrainingSettings(**{k: v for k, v in summary['settings'].items() if k != 'train_for'}).train_for == 'month', 'models saved before this keep training for the next month'
