# /tests/forecasting/test_search_and_starts.py
"""Xavier starting weights, the average of several starts, and the settings search: its proposals, its earlier-period score and its trial loop."""
import json
import math

import numpy as np
import pytest
import torch

from marketmirror.forecasting import five_series as f
from marketmirror.forecasting import search
from marketmirror.forecasting.training_settings import TrainingSettings


def market(n=120, seed=0):
    rng = np.random.default_rng(seed)
    return np.cumsum(rng.normal(0, 1, (n, 7)), axis=0) + 100


def test_xavier_weights_are_sized_to_each_layer_repeatable_and_on_the_grid():
    s = TrainingSettings(hidden=8, lookback=12, weight_mode='xavier')
    a = f.apply_initial(f.FiveOutputNet(7, 8, seed=5, weight_min=s.weight_min, weight_max=s.weight_max), s)
    b = f.apply_initial(f.FiveOutputNet(7, 8, seed=5, weight_min=s.weight_min, weight_max=s.weight_max), s)
    for (name, p), (_, q) in zip(a.named_parameters(), b.named_parameters()):
        assert torch.equal(p, q), 'the same seed gives the same start'
        if 'bias' in name:
            continue
        rows = p.shape[0] // 4 if name.startswith('lstm.') else p.shape[0]
        bound = math.sqrt(6 / (rows + p.shape[1]))
        assert float(p.detach().abs().max()) <= bound + 1e-9
        assert torch.allclose(p * 100000, torch.round(p * 100000)), 'five-decimal grid'
    head = dict(a.named_parameters())['head.weight']
    assert float(head.detach().abs().max()) > 0.18, 'a narrow layer may start wider than the plain range'
    with pytest.raises(ValueError):
        TrainingSettings(bias_mode='xavier')


def test_an_average_of_starts_trains_each_seed_saves_restores_and_repeats():
    a = market()
    s = TrainingSettings(hidden=8, lookback=12, min_epochs=4, max_epochs=0, patience=2, starts=3)
    said = []
    net, mean, sd, best = f.fit_model(a, s, 4, 72, 96, seed=11, progress=said.append)
    assert isinstance(net, f.AveragedNet) and len(net.members) == 3
    assert [m for m in said if m.startswith('Start ')][:3] == [f'Start {k + 1} of 3: seed {f.start_seed(11, k)}' for k in range(3)]
    x = torch.randn(2, 12, 14, dtype=torch.float64)
    manual = torch.stack([m(x) for m in net.members]).mean(0)
    assert torch.allclose(net(x), manual)
    again = f.restore_net(7, s, net.state_dict())
    assert isinstance(again, f.AveragedNet) and torch.allclose(again(x), net(x))
    twin, *_ = f.fit_model(a, s, 4, 72, 96, seed=11)
    assert torch.allclose(twin(x), net(x)), 'one seed rebuilds every start'
    with pytest.raises(ValueError):
        TrainingSettings(starts=6)


def test_progress_fills_one_share_per_start():
    from marketmirror.admin.context import progress_of
    log = 'Start 1 of 4: seed 1\nEpoch 100/100: training loss 1; validation loss 1\nStopped after 100 epochs: x\nStart 2 of 4: seed 2\nEpoch 50/100: training loss 1; validation loss 1'
    assert progress_of(log) == round(.85 * (1.5 / 4), 4)


def test_spread_and_decode_cover_the_space_and_stay_inside_it():
    space = search.space_for('both')
    plan = search.spread(6, len(space), np.random.default_rng(1))
    for d in range(len(space)):
        assert sorted(np.floor(plan[:, d] * 6).astype(int).tolist()) == list(range(6)), 'every slice of every axis used once'
    for point in plan:
        values = search.decode(point, space)
        assert 8 <= values['hidden'] <= 64 and values['layers'] in (1, 2) and 2e-5 <= values['learning_rate'] <= 1e-3
        assert values['weight_mode'] in ('random', 'xavier')
        back = search.decode(search.encode(values, space), space)
        assert back == values


def test_the_gaussian_process_moves_toward_the_better_region():
    rng = np.random.default_rng(0)
    x = rng.random((12, 2))
    y = -((x - 0.8) ** 2).sum(1)
    grid = np.array([[0.8, 0.8], [0.1, 0.1]])
    mu, sigma = search.gaussian_process(x, y, grid)
    assert mu[0] > mu[1]
    gain = search.expected_improvement(mu, sigma, y.max())
    assert gain.shape == (2,) and np.all(gain >= 0)


def past(passes):
    """A model's saved earlier periods: passes[period][key] = True/False."""
    periods = []
    for row in passes:
        series = {}
        for key, ok in row.items():
            series[key] = {'lstm': 3.0 if ok else 7.0, 'baseline': 4.0, 'lstm_better': ok, 'limit': 5.0}
        periods.append({'first': '2010-01', 'last': '2011-12', 'series': series})
    return {'past_periods': {'periods': periods}, 'admin_tested': True}


def test_the_score_rewards_forecasts_that_pass_every_earlier_period_first():
    all_home = past([{'home': True, 'rent': False}, {'home': True, 'rent': False}])
    spread_out = past([{'home': True, 'rent': False}, {'home': False, 'rent': True}])
    a, da = search.objective(all_home)
    b, db = search.objective(spread_out)
    assert da['forecasts_every_period'] == 1 and db['forecasts_every_period'] == 0 and da['periods_passed'] == db['periods_passed'] == 2
    assert a > b
    assert search.objective({'past_periods': {}}) == (None, 'no earlier periods were scored')
    assert 'holdout' not in json.dumps(da), 'the newest months are not part of the score'


class FakeJob:
    def __init__(self, log):
        self.log = log
        self.code = None

    def poll(self):
        return self.code


class FakeCtx:
    def __init__(self, root):
        self.root = root
        self.queue = []
        self.jobs = {}
        self.started = []
        self.last_job_id = None

    def find_job(self, ident):
        return self.jobs.get(ident)

    def read_log(self, job, size):
        return job['process'].log

    def start_job(self, label, args, stoppable=False, repo=None):
        ident = f'job{len(self.started) + 1}'
        self.started.append((label, args))
        self.jobs[ident] = {'process': FakeJob('Training started')}
        self.last_job_id = ident
        return 'started'


class FakeRepo:
    def __init__(self):
        self.rows = []

    def models(self):
        return self.rows


def test_the_search_starts_trials_scores_them_and_finishes(tmp_path, monkeypatch):
    from marketmirror.data import indicators
    monkeypatch.setattr(indicators, 'chosen', lambda repo: [])
    from marketmirror.forecasting import training_settings
    monkeypatch.setattr(training_settings, 'load_saved', lambda repo: (TrainingSettings(max_epochs=3000), 1000))
    ctx, repo = FakeCtx(tmp_path), FakeRepo()
    state = search.start(tmp_path, {'trials': '4', 'parallel': '2', 'starts': '1', 'init': 'xavier'})
    with pytest.raises(ValueError):
        search.start(tmp_path, {'trials': '4', 'parallel': '2', 'starts': '1', 'init': 'xavier'})
    assert search.advance(ctx, repo) is True
    state = search.load(tmp_path)
    assert [t['status'] for t in state['trials']] == ['queued', 'queued'] and len(ctx.started) == 2
    written = json.loads(open(ctx.started[0][1][1].split('=', 1)[1], encoding='utf-8').read())
    assert written['settings']['weight_mode'] == 'xavier' and written['auto_test'] is True and written['name'] == f'Search {state["id"]} trial 1'
    ctx.jobs['job1']['process'].log = 'Candidate ' + 'a' * 32 + ' saved. Independent testing required.\nModel testing started: x'
    search.advance(ctx, repo)
    assert search.load(tmp_path)['trials'][0]['status'] == 'testing'
    ctx.jobs['job1']['process'].code = 0
    repo.rows.append({'id': 'a' * 32, 'metadata_json': past([{'home': True}, {'home': True}])})
    ctx.jobs['job2']['process'].code = 1
    search.advance(ctx, repo)
    state = search.load(tmp_path)
    first, second = state['trials'][:2]
    assert first['status'] == 'scored' and first['objective'] > 0 and second['status'] == 'failed'
    assert len(state['trials']) == 4, 'finished trials make room for the next ones'
    for t in state['trials'][2:]:
        ctx.jobs[t['job']]['process'].code = 1
    search.advance(ctx, repo)
    state = search.load(tmp_path)
    assert state['status'] == 'done' and search.best(state)['n'] == 1


def test_stopping_lets_running_trials_finish(tmp_path, monkeypatch):
    from marketmirror.data import indicators
    monkeypatch.setattr(indicators, 'chosen', lambda repo: [])
    from marketmirror.forecasting import training_settings
    monkeypatch.setattr(training_settings, 'load_saved', lambda repo: (TrainingSettings(max_epochs=3000), 1000))
    ctx, repo = FakeCtx(tmp_path), FakeRepo()
    search.start(tmp_path, {'trials': '8', 'parallel': '1', 'starts': '2', 'init': 'random'})
    search.advance(ctx, repo)
    search.stop(tmp_path)
    assert search.advance(ctx, repo) is True and len(ctx.started) == 1
    ctx.jobs['job1']['process'].code = 1
    search.advance(ctx, repo)
    assert search.load(tmp_path)['status'] == 'stopped' and len(ctx.started) == 1
    with pytest.raises(ValueError):
        search.stop(tmp_path)
    for bad in ({'trials': '2'}, {'trials': '10', 'parallel': '9'}, {'trials': '10', 'starts': '0'}, {'trials': '10', 'init': 'odd'}):
        with pytest.raises(ValueError):
            search.start(tmp_path, {'trials': '10', 'parallel': '1', 'starts': '1', 'init': 'random', **bad})


def test_the_finish_estimate_fills_the_lanes_with_the_waiting_trials():
    now = __import__('time').time()
    state = {'status': 'running', 'config': {'trials': 6, 'parallel': 2, 'starts': 5},
             'trials': [{'n': 1, 'status': 'scored', 'started_at': now - 7200, 'finished_at': now - 3600},
                        {'n': 2, 'status': 'training', 'started_at': now - 600}, {'n': 3, 'status': 'testing', 'started_at': now - 600}]}
    each, total = search.estimate(state, {2: 1800, 3: 600})
    assert each == 3600 and total == 600 + 3600 + 3600, 'three waiting trials share two lanes after the running ones'
    fresh = {'status': 'running', 'config': {'trials': 4, 'parallel': 2, 'starts': 5}, 'trials': [{'n': 1, 'status': 'queued'}]}
    each, total = search.estimate(fresh, {}, one_trial_hours=0.8)
    assert each == 0.8 * 3600 * 5 and total == 2 * each
    assert search.estimate({'status': 'running', 'config': {'trials': 4, 'parallel': 2, 'starts': 1}, 'trials': []}, {}) == (None, None)


def test_a_trial_stopped_by_a_server_restart_runs_again_without_using_up_a_trial(tmp_path, monkeypatch):
    from marketmirror.data import indicators
    monkeypatch.setattr(indicators, 'chosen', lambda repo: [])
    from marketmirror.forecasting import training_settings
    monkeypatch.setattr(training_settings, 'load_saved', lambda repo: (TrainingSettings(max_epochs=3000), 1000))
    ctx, repo = FakeCtx(tmp_path), FakeRepo()
    search.start(tmp_path, {'trials': '4', 'parallel': '2', 'starts': '5', 'init': 'both'})
    search.advance(ctx, repo)
    before = search.load(tmp_path)['trials']
    restarted = FakeCtx(tmp_path)
    restarted.started = [None, None]
    search.advance(restarted, repo)
    state = search.load(tmp_path)
    assert [t['status'] for t in state['trials']] == ['lost', 'lost', 'queued', 'queued']
    assert state['trials'][2]['values'] == before[0]['values'] and 'trial 1 again' in state['trials'][2]['why']
    assert search.used(state) == 2, 'the restarted trials do not count toward the 4'


def test_a_trial_saved_for_a_restart_is_not_counted_as_failed(tmp_path, monkeypatch):
    from marketmirror.data import indicators
    monkeypatch.setattr(indicators, 'chosen', lambda repo: [])
    from marketmirror.forecasting import training_settings
    monkeypatch.setattr(training_settings, 'load_saved', lambda repo: (TrainingSettings(max_epochs=3000), 1000))
    ctx, repo = FakeCtx(tmp_path), FakeRepo()
    search.start(tmp_path, {'trials': '4', 'parallel': '1', 'starts': '1', 'init': 'random'})
    search.advance(ctx, repo)
    ctx.jobs['job1']['process'].code = 4
    search.advance(ctx, repo)
    state = search.load(tmp_path)
    assert [t['status'] for t in state['trials']] == ['queued'] and len(ctx.started) == 1


def test_unfinished_trials_run_again_and_a_trained_one_only_reruns_its_test(tmp_path, monkeypatch):
    from marketmirror.data import indicators
    monkeypatch.setattr(indicators, 'chosen', lambda repo: [])
    from marketmirror.forecasting import training_settings
    monkeypatch.setattr(training_settings, 'load_saved', lambda repo: (TrainingSettings(max_epochs=3000), 1000))
    ctx, repo = FakeCtx(tmp_path), FakeRepo()
    search.start(tmp_path, {'trials': '4', 'parallel': '1', 'starts': '1', 'init': 'random'})
    search.advance(ctx, repo)
    ctx.jobs['job1']['process'].log = 'Candidate ' + 'd' * 32 + ' saved. Independent testing required.\nModel testing started: x'
    ctx.jobs['job1']['process'].code = 1
    repo.rows.append({'id': 'd' * 32, 'metadata_json': {}})
    search.advance(ctx, repo)
    assert search.load(tmp_path)['trials'][0]['status'] == 'failed'
    assert search.retry_failed(tmp_path) == 1
    ctx.jobs['job2']['process'].code = 1
    search.advance(ctx, repo)
    state = search.load(tmp_path)
    tested = [t for t in state['trials'] if t.get('test_only')]
    assert len(tested) == 1 and tested[0]['version'] == 'd' * 32 and ctx.started[-1][1] == ['test', 'd' * 32]
    assert 'only its test runs' in tested[0]['why'] and state['trials'][0]['status'] == 'lost'
    ctx.jobs[tested[0]['job']]['process'].log = 'Model testing started: ' + 'd' * 32
    search.advance(ctx, repo)
    assert [t for t in search.load(tmp_path)['trials'] if t.get('test_only')][0]['status'] == 'testing'
