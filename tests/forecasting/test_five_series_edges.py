# /tests/forecasting/test_five_series_edges.py
# The forecasting engine's less common paths: refused inputs, each optimizer, recovery from a bad step, smart alpha, resuming, the method choice
# for each series (Table 10), the downturn rule (NFR-MOD-03), compatibility, testing guards and deleting models.
import json
import shutil
import numpy as np
import pytest
import torch
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from marketmirror.database.repository import Repository
from marketmirror.forecasting import five_series as fs
from marketmirror.forecasting.test_settings import TestSettings
from marketmirror.forecasting.training_settings import TrainingSettings
from tests.forecasting.test_train_and_test_end_to_end import market, SMALL

ROWS = market()


def shaped():
    months, a, series, features = fs.prepare(ROWS)
    tr, va = fs.split(a, 6)
    return months, a, series, features, tr, va


def test_refused_shapes_and_inputs():
    with pytest.raises(ValueError, match='output head'):
        fs.FiveOutputNet(5, 8, output_head='softmax')
    with pytest.raises(ValueError, match='Unknown optional'):
        fs.prepare(ROWS, ('not_a_series',))
    with pytest.raises(ValueError, match='No published housing'):
        fs.prepare([r for r in ROWS if r['source'] in ('stock', 'cpi')])
    with pytest.raises(ValueError, match='Insufficient calendar'):
        fs.split(np.zeros((60, 5)), 6)
    with pytest.raises(ValueError, match='baseline policy'):
        fs.baseline(np.zeros((60, 5)), 40, 'made-up')
    drift = fs.baseline(np.full((60, 5), .01), 40, 'training-geometric-drift-v1')
    assert drift[0] == pytest.approx(.01) and drift[2] == pytest.approx(.01)


@pytest.mark.parametrize('name,kind', [('adam', torch.optim.Adam), ('adamw', torch.optim.AdamW), ('nadam', torch.optim.NAdam),
                                       ('rmsprop', torch.optim.RMSprop), ('sgd', torch.optim.SGD)])
def test_each_weight_update_method(name, kind):
    net = fs.FiveOutputNet(5, 8, seed=1)
    assert type(fs.make_optimizer(net, TrainingSettings(hidden=8, optimizer=name))) is kind


def losses(monkeypatch, validation, training=None):
    """Replace the loss with chosen numbers: validation scores in order (then the last one), training losses likewise."""
    real = fs.balanced_loss
    state = {'v': 0, 't': 0}

    def fake(pred, target, mask):
        value = real(pred, target, mask)
        if torch.is_grad_enabled():
            if training is None:
                return value
            i = min(state['t'], len(training) - 1); state['t'] += 1
            return value * 0 + training[i] if training[i] is not None else value
        i = min(state['v'], len(validation) - 1); state['v'] += 1
        return value * 0 + validation[i]
    monkeypatch.setattr(fs, 'balanced_loss', fake)


def test_a_bad_step_goes_back_to_good_weights_with_smart_alpha_and_stops_otherwise(monkeypatch):
    months, a, series, features, tr, va = shaped()
    said = []
    losses(monkeypatch, [1.0], [None, None, float('nan'), None])
    settings = TrainingSettings(hidden=8, lookback=6, patience=2, automatic=True)
    fs.fit_model(a[:va], settings, 6, tr, va, seed=2, progress=said.append)
    assert any('step was not finite; back to the last good weights' in s for s in said)
    losses(monkeypatch, [1.0], [None, float('nan')])
    with pytest.raises(ValueError, match='Nonfinite'):
        fs.fit_model(a[:va], TrainingSettings(hidden=8, lookback=6, patience=2, automatic=False), 6, tr, va, seed=2)
    losses(monkeypatch, [1.0], [float('nan')])
    with pytest.raises(ValueError, match='Nonfinite'):
        fs.fit_model(a[:va], settings, 6, tr, va, seed=2)


def test_smart_alpha_lowers_after_a_worse_range_and_raises_after_a_flat_one(monkeypatch):
    months, a, series, features, tr, va = shaped()
    said = []
    losses(monkeypatch, [1.0, 1.0, 2.0, 2.0, 2.0, 2.0])
    fs.fit_model(a[:va], TrainingSettings(hidden=8, lookback=6, patience=2, automatic=True), 6, tr, va, seed=3, progress=said.append)
    assert any('validation got worse' in s for s in said) and any('validation stopped improving' in s for s in said)
    import re
    rates = [float(x) for s in said for x in re.findall(r'-> ([0-9.e-]+)', s)]
    assert rates and max(rates) <= TrainingSettings().learning_rate, 'alpha never climbs above where it started'
    assert not any('back to the best weights' in s for s in said), 'a cut no longer jumps back to older weights'


def test_training_stops_early_once_past_the_minimum_without_a_better_range(monkeypatch):
    months, a, series, features, tr, va = shaped()
    diag = {}
    losses(monkeypatch, [1.0] + [5.0] * 100)
    fs.fit_model(a[:va], TrainingSettings(hidden=8, lookback=6, patience=1, max_epochs=60), 2, tr, va, seed=4, diagnostics=diag)
    assert diag['stop_reason'].startswith('Stopped after') and diag['epochs_completed'] < 60


def test_a_chart_line_that_cannot_be_written_is_skipped(monkeypatch):
    months, a, series, features, tr, va = shaped()
    said = []
    monkeypatch.setattr(fs.json, 'dumps', lambda *a, **k: (_ for _ in ()).throw(ValueError('nan')))
    fs.fit_model(a[:va], SMALL, 2, tr, va, seed=5, progress=said.append, months=months)
    assert not any(s.startswith('TrainChart') for s in said) and any(s.startswith('Epoch 2/2') for s in said)


def test_resuming_keeps_weights_and_handles_an_optimizer_that_does_not_match(tmp_path):
    months, a, series, features, tr, va = shaped()
    net, *_ = fs.fit_model(a[:va], SMALL, 2, tr, va, seed=6)
    said = []
    fs.fit_model(a[:va], SMALL, 2, tr, va, seed=6, progress=said.append, initial=net.state_dict(), initial_optimizer={'state': {}, 'param_groups': []},
                 checkpoint_folder=tmp_path / 'ck')
    assert any('does not match the chosen optimizer' in s for s in said) and (tmp_path / 'ck' / 'epoch-000000.pt').exists()
    assert any(s.startswith('Starting restored model') for s in said)
    opt = fs.make_optimizer(net, SMALL)
    fs.fit_model(a[:va], SMALL, 2, tr, va, seed=6, initial=net.state_dict(), initial_optimizer=opt.state_dict())


def test_nothing_to_learn_or_stopped_at_once():
    months, a, series, features, tr, va = shaped()
    empty = a[:va].copy(); empty[tr:va, :5] = np.nan
    with pytest.raises(ValueError, match='No verified fitting or validation targets'):
        fs.fit_model(empty, SMALL, 2, tr, va, seed=7)
    with pytest.raises(ValueError, match='before any candidate'):
        fs.fit_model(a[:va], SMALL, 2, tr, va, seed=7, stop_requested=lambda: True)


@pytest.fixture(scope='module')
def trained():
    months, a, series, features, tr, va = shaped()
    net, mean, sd, _ = fs.fit_model(a[:va], SMALL, 3, tr, va, seed=8)
    return net, mean, sd, months, a, series, features, tr, va


def test_each_series_gets_lstm_baseline_or_unavailable(trained, monkeypatch):
    net, mean, sd, months, a, series, features, tr, va = trained
    short = {k: dict(list(v.items())[:30]) for k, v in series.items()}
    results, _ = fs.score(net, a, SMALL, mean, sd, tr, va, short)
    assert all(r['method'] == 'none' and r['reason'] == 'Insufficient verified data' for r in results.values())

    def errors_of(lstm, base):
        return lambda *args: {k: (np.full(5, lstm), np.full(5, base)) for k in fs.TARGETS}
    monkeypatch.setattr(fs, 'recursive_errors', errors_of(99., 98.))
    results, _ = fs.score(net, a, SMALL, mean, sd, tr, va, series)
    assert all(r['method'] == 'none' and r['reason'].startswith('Unavailable: neither method') for r in results.values())
    monkeypatch.setattr(fs, 'recursive_errors', errors_of(3., 2.))
    results, _ = fs.score(net, a, SMALL, mean, sd, tr, va, series)
    assert results['rent']['method'] == 'statistical' and 'is not' in results['rent']['reason']
    monkeypatch.setattr(fs, 'recursive_errors', errors_of(5.5, 9.))
    results, _ = fs.score(net, a, SMALL, mean, sd, tr, va, series, test=TestSettings(limit_home_12=7.0))
    assert results['home']['method'] == 'none' or 'standard limits' in results['home']['reason'] or results['home']['method'] == 'statistical'
    monkeypatch.setattr(fs, 'recursive_errors', errors_of(2., 3.))
    results, _ = fs.score(net, a, SMALL, mean, sd, tr, va, series)
    assert results['rent']['method'] == 'lstm' and results['rent']['horizons']


def test_rent_needs_sixty_verified_months(trained, monkeypatch):
    net, mean, sd, months, a, series, features, tr, va = trained
    monkeypatch.setattr(fs, 'recursive_errors', lambda *args: {k: (np.full(5, 1.), np.full(5, 2.)) for k in fs.TARGETS})
    short = dict(series, rent=dict(list(series['rent'].items())[-59:]))
    results, _ = fs.score(net, a, SMALL, mean, sd, tr, va, short)
    assert results['rent']['method'] == 'none' and results['rent']['reason'] == 'Insufficient verified data' and results['stock']['method'] == 'lstm'
    results, _ = fs.score(net, a, SMALL, mean, sd, tr, va, dict(series, rent=dict(list(series['rent'].items())[-60:])))
    assert results['rent']['method'] == 'lstm'


def record(method, baseline_eligible=True):
    return {'method': method, 'reason': 'held-out result', 'error_limit': 5.0, 'baseline_eligible': baseline_eligible, 'baseline_residual_quantile': 1.0}


def downturn(lstm, base, covered=True):
    return {'series': {'home': {'coverage_passed': covered, 'lstm': lstm, 'statistical': base, 'months': 12, 'fit_months': 30, 'validation_months': 12}}}


def test_home_values_must_also_pass_the_downturn_test():
    kept = fs.qualify({'home': record('lstm'), 'rent': record('lstm'), 'stock': record('none')}, downturn(2., 3.))
    assert kept['home']['method'] == 'lstm' and 'passed all 1 other test periods' in kept['home']['reason'] and kept['rent']['reason'] == 'held-out result'
    assert kept['home']['period_checks'][0]['downturn'] and kept['home']['period_checks'][0]['lstm_passed']
    assert fs.qualify({'home': record('statistical')}, downturn(4., 3.))['home']['method'] == 'statistical'
    switched = fs.qualify({'home': record('lstm')}, downturn(4., 3.))['home']
    assert switched['method'] == 'statistical' and 'the LSTM failed housing downturn' in switched['reason'] and 'every test period' in switched['reason']
    lost = fs.qualify({'home': record('lstm', baseline_eligible=False)}, downturn(4., 3.))['home']
    assert lost['method'] == 'none' and 'the LSTM failed housing downturn' in lost['reason'] and 'NFR-MOD-03' in lost['reason']
    over = fs.qualify({'home': record('statistical')}, downturn(2., 6.))['home']
    assert over['method'] == 'none' and 'the baseline failed housing downturn' in over['reason'], 'the baseline must meet the limit in the downturn too'
    over_limit = fs.qualify({'home': record('lstm')}, downturn(5.5, 6.))['home']
    assert over_limit['method'] == 'none', 'beating the baseline is not enough when both miss the limit'
    assert 'insufficient downturn coverage' in fs.qualify({'home': record('lstm')}, downturn(1., 2., covered=False))['home']['reason']
    assert 'no qualifying independent' in fs.qualify({'home': record('lstm')}, None)['home']['reason']


def test_every_earlier_test_period_must_pass_too():
    periods = {'periods': [{'first': '2018-01', 'last': '2019-12', 'series': {'rent': {'origins': 13, 'lstm': 2.0, 'baseline': 3.0}}},
                           {'first': '2016-01', 'last': '2017-12', 'series': {'rent': {'origins': 13, 'lstm': 4.0, 'baseline': 3.0}}},
                           {'first': '2014-01', 'last': '2015-12', 'series': {'rent': {'origins': 0}}}]}
    rent = fs.qualify({'rent': record('lstm')}, None, periods=periods)['rent']
    assert rent['method'] == 'statistical' and 'earlier period 2016-01 to 2017-12' in rent['reason'], 'one lost period sends the LSTM to the baseline'
    assert len(rent['period_checks']) == 2, 'a period without data for the series is not counted'
    both = fs.qualify({'rent': record('lstm')}, None, periods={'periods': [{'first': '2018-01', 'last': '2019-12', 'series': {'rent': {'origins': 13, 'lstm': 7.0, 'baseline': 6.0}}}]})['rent']
    assert both['method'] == 'none' and 'the baseline failed' in both['reason']
    clean = fs.qualify({'rent': record('lstm')}, None, periods={'periods': [periods['periods'][0]]})['rent']
    assert clean['method'] == 'lstm' and fs.period_passed('lstm', None, 1.0, 5.0, fs.TestSettings()) is False and fs.period_passed('statistical', 1.0, 2.0, None, fs.TestSettings()) is False


def test_compatibility_reports_missing_inputs_and_skips_missing_series(trained):
    net, mean, sd, months, a, series, features, tr, va = trained
    methods = {k: {'method': 'statistical'} for k in fs.TARGETS}
    stored = [{'series': k, 'method': 'statistical', 'month': f'2020-{m:02d}', 'value': 1.0} for k in fs.TARGETS for m in range(1, 13)]
    stored += [{'series': k, 'method': 'statistical', 'month': '2021-01', 'value': 1.0} for k in fs.TARGETS]
    no_rate = [r for r in ROWS if r['source'] != 'rate30']
    available, ok, details = fs.compatibility_check(series, dict(methods, home_lower={'method': 'none'}), stored, no_rate)
    assert not ok and 'home_lower' not in available and details['home'].startswith('ValueError')
    assert fs.compatibility_check(series, {k: {'method': 'none'} for k in fs.TARGETS}, [], ROWS) == (set(), False, {})


def test_charts_skip_empty_series_and_survive_a_broken_model(trained):
    net, mean, sd, months, a, series, features, tr, va = trained
    said = []
    gap = a.copy(); gap[va:, 3] = np.nan
    fs.chart_lines(net, gap, SMALL, mean, sd, va, months, said.append)
    assert not any('"series": "home_lower"' in s for s in said) and any('"series": "home"' in s for s in said)
    fs.chart_lines(None, a, SMALL, mean, sd, va, months, said.append)
    assert said[-1] == 'Chart unavailable: AttributeError'


def test_forecasts_stop_at_impossible_values_and_skip_short_history(trained):
    net, mean, sd, months, a, series, features, tr, va = trained
    methods = {k: {'method': 'statistical', 'residual_quantile': 1.0} for k in fs.TARGETS}
    base = np.array([np.nan, 0., .005, 1e308, 0.])  # home, rent, stock, home_lower, home_upper
    rows = fs.generate(net, months, a, series, SMALL, mean, sd, methods, base, 'v' * 32, horizon=3)
    by = {k: [r for r in rows if r['series'] == k] for k in fs.TARGETS}
    assert by['home'] == [] and by['home_lower'] == [] and len(by['stock']) == 3
    early = {k: ({months[2]: 1.0} if k == 'rent' else v) for k, v in series.items()}
    rows = fs.generate(net, months, a, early, SMALL, mean, sd, {k: {'method': 'none'} if k != 'rent' else methods[k] for k in fs.TARGETS}, np.zeros(5), 'v' * 32, horizon=2)
    assert rows == []
    assert fs.input_tests(net, a, months, features, SMALL, mean, sd, tr, va, ROWS)['inputs'] == []


@pytest.fixture
def saved(tmp_path, monkeypatch):
    repo = Repository(create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)); repo.initialize()
    monkeypatch.setattr(repo, 'snapshot', lambda: ([], ROWS))
    monkeypatch.setattr(fs, 'ROOT', tmp_path)
    version = fs.train_candidate(repo, 3, settings=SMALL, progress=lambda _: None)
    return repo, tmp_path, version, next(m for m in repo.models() if m['id'] == version)


def test_testing_guards(saved, monkeypatch):
    repo, root, version, record = saved
    legacy = dict(record, metadata_json=dict(record['metadata_json'], baseline_policy='old', admin_tested=True))
    with pytest.raises(ValueError, match='legacy baseline'):
        fs.test_candidate(repo, legacy, progress=lambda _: None)
    with pytest.raises(fs.Canceled):
        fs.test_candidate(repo, record, progress=lambda _: None, stop_requested=iter([False] * 5 + [True] * 9).__next__)
    monkeypatch.setattr(fs.model_store, 'set_meta', lambda *a, **k: 0)
    with pytest.raises(ValueError, match='state changed during testing'):
        fs.test_candidate(repo, record, progress=lambda _: None)
    elsewhere = dict(record, artifact='runtime/models/missing-folder/weights.pt')
    with pytest.raises(Exception):
        fs.test_candidate(repo, elsewhere, progress=lambda _: None)
    assert not (root / 'runtime' / 'models' / 'missing-folder').exists()


def test_an_older_candidate_without_a_frozen_data_path_still_tests(saved):
    repo, root, version, record = saved
    folder = (root / record['artifact']).parent
    shutil.copy(folder / 'training-data.json', root / 'runtime' / 'models' / f'{version}-five.json')
    meta = {k: v for k, v in record['metadata_json'].items() if k != 'training_data_path'}
    tested = fs.test_candidate(repo, dict(record, metadata_json=meta), progress=lambda _: None)
    assert tested['admin_tested'] and not json.loads((folder / 'metadata.json').read_text())['admin_tested']


def test_training_with_no_completed_epoch_or_stopped_at_the_end(saved, monkeypatch):
    repo, root, version, record = saved
    stops = iter([False] * 4 + [True] * 9)
    with pytest.raises(fs.Canceled):
        fs.train_candidate(repo, 3, settings=SMALL, progress=lambda _: None, stop_requested=stops.__next__)
    real = fs.fit_model

    def no_history(*args, **kwargs):
        out = real(*args, **kwargs); kwargs['diagnostics']['history'] = []; return out
    monkeypatch.setattr(fs, 'fit_model', no_history)
    with pytest.raises(ValueError, match='before any new epoch'):
        fs.train_candidate(repo, 3, settings=SMALL, progress=lambda _: None)


def test_deleting_models(saved):
    repo, root, version, record = saved
    with pytest.raises(ValueError, match='No such model'):
        fs.delete_model(repo, 'f' * 32)
    folder = (root / record['artifact']).parent
    with repo.engine.begin() as c:
        from marketmirror.database import create
        create.add_series_forecasts(c, [dict(model_id=version, series='home', region=fs.CITY, month='2020-01', generated_at=__import__('datetime').datetime(2020, 1, 1),
                                             as_of='2019-12', method='lstm', value=1.0, low=.9, high=1.1)])
    assert fs.delete_model(repo, version) == 'candidate' and not folder.exists()
    # Table 10 Version retention: the files go, the model leaves the lists, and its forecasts and accuracy history stay.
    from sqlalchemy import select, func
    from marketmirror.database import design as d
    assert version not in [m['id'] for m in repo.models()]
    with repo.engine.connect() as c:
        assert c.execute(select(func.count()).select_from(d.forecast_runs).where(d.forecast_runs.c.version_id == version)).scalar() == 1
        assert fs.model_store.load(c, ident=version, deleted=True)[0]['state'] == 'deleted'
        assert fs.model_store.load(c, ident=version) == []
    with pytest.raises(ValueError, match='No such model'):
        fs.delete_model(repo, version)
    with repo.engine.begin() as c:
        fs.model_store.add(c, 'a' * 32, 'approved', 'runtime/models/x/weights.pt', {})
        fs.model_store.add(c, 'b' * 32, 'candidate', '../outside/weights.pt', {})
    with pytest.raises(ValueError, match='in use'):
        fs.delete_model(repo, 'a' * 32)
    assert fs.delete_model(repo, 'b' * 32) == 'candidate'


def test_extra_inputs_keep_their_last_value_through_a_multi_month_forecast():
    # Training always sees the extra inputs present; marking them missing after the first forecast month would show the model something it never learned.
    months, a, series, features = fs.prepare(market(extra=True), ('rate15',))
    tr, va = fs.split(a, 6)
    net, mean, sd, _ = fs.fit_model(a[:va], SMALL, 2, tr, va, seed=9)
    seen = []
    real = net.forward
    net.forward = lambda x: (seen.append(x.detach().clone()), real(x))[1]
    fs.recursive_errors(net, a, SMALL, mean, sd, fs.baseline(a, tr), va, len(a), 4)
    last_step = seen[-1]
    assert bool((last_step[:, -3:, 6 + 5] == 1).all()), 'the extra input is still marked present in the forecast months'
    rows = fs.generate(net, months, a, series, SMALL, mean, sd, {k: {'method': 'lstm', 'residual_quantile': 1.0} for k in fs.TARGETS}, fs.baseline(a, tr), 'v' * 32, horizon=3)
    assert len(rows) == 15
    from marketmirror.forecasting.training_settings import TrainingSettings as T
    assert (T().weight_min, T().weight_max, T().bias_min, T().bias_max) == (-0.18, 0.18, -0.18, 0.18)


def test_past_periods_use_only_earlier_data_and_skip_what_history_cannot_cover():
    months, a, series, features = fs.prepare(market())
    tr, va = fs.split(a, 6)
    said = []
    out = fs.past_periods(a, months, SMALL, 2, said.append, va, seed=4, count=20)
    assert 1 <= len(out['periods']) < 20 and out['seed'] == 4 and said[0].startswith('Testing 3/5: past period 1 of')
    gap = a.copy(); gap[:, 1] = np.nan
    none = fs.past_periods(gap, months, SMALL, 2, lambda _: None, va, seed=4, count=1)
    assert none['periods'][0]['series']['rent'] == {'horizon_months': 12, 'origins': 0, 'lstm': None, 'baseline': None, 'lstm_better': False, 'limit': 6.0}
    assert none['beaten']['rent'] == '0 of 0'


def test_starting_from_the_baseline_means_an_untrained_network_forecasts_the_baseline():
    import numpy as np, torch
    from dataclasses import replace
    from marketmirror.forecasting import five_series as fs
    from marketmirror.forecasting.training_settings import TrainingSettings
    anchor = np.array([-.5, -.25, 0., -.5, -.5])
    net = fs.FiveOutputNet(5, hidden=8, seed=3, anchor=anchor, weight_min=-.1, weight_max=.1, bias_min=-.1, bias_max=.1)
    with torch.no_grad():
        for p in net.head.parameters():
            p.zero_()
    assert np.allclose(net(torch.zeros((2, 6, 10), dtype=torch.float64)).detach().numpy(), anchor), 'the network adds what it learned to the baseline'
    again = fs.restore_net(5, TrainingSettings(hidden=8, start_from='baseline'), net.state_dict())
    assert np.allclose(again.anchor.numpy(), anchor) and fs.FiveOutputNet(5, hidden=8, seed=3).anchor is None
    assert 'anchor' not in fs.FiveOutputNet(5, hidden=8, seed=3).state_dict(), 'models trained before keep their exact files'
    import pytest
    with pytest.raises(ValueError, match='starting point'):
        TrainingSettings(start_from='middle')
    assert 'start_from' not in replace(TrainingSettings(), start_from='baseline').train_kwargs(1000)


def test_the_published_range_is_checked_against_the_held_out_months(trained):
    net, mean, sd, months, a, series, features, tr, va = trained
    base = fs.baseline(a, tr)
    for key in ('home', 'stock'):
        wide = fs.range_coverage(net, a, SMALL, mean, sd, base, va, key, {'method': 'statistical', 'baseline_residual_quantile': 1000.0})
        assert wide['share'] == 1 and wide['checked'] == wide['inside'] > 0 and wide['target'] == .9
        narrow = fs.range_coverage(net, a, SMALL, mean, sd, base, va, key, {'method': 'lstm', 'lstm_residual_quantile': 1e-9})
        assert narrow['share'] < .5, 'a range too narrow to hold the real values shows a low share'
    assert fs.range_coverage(net, a, SMALL, mean, sd, base, va, 'home', {'method': 'none'}) is None
    assert fs.range_coverage(net, a, SMALL, mean, sd, base, va, 'home', {'method': 'lstm', 'lstm_residual_quantile': float('nan')}) is None
    assert fs.range_coverage(net, a, SMALL, mean, sd, base, len(a) + 5, 'home', {'method': 'lstm', 'lstm_residual_quantile': 1.0}) is None
