# /tests/forecasting/test_settings_sweep.py
import pytest
from sqlalchemy import create_engine
from marketmirror.database.repository import Repository
from marketmirror.forecasting import settings_sweep as sweep
from marketmirror.forecasting.training_settings import TrainingSettings


@pytest.fixture(autouse=True)
def settled_data(monkeypatch):
    monkeypatch.setattr(sweep, 'data_gate', lambda repo, progress, stop_requested=None: None)


def make_repo():
    repo = Repository(create_engine('sqlite://'))
    repo.initialize()
    return repo


def test_inputs_are_tried_alone_and_in_every_combination():
    assert sweep.input_sets(('a', 'b', 'c')) == [(), ('a',), ('b',), ('c',), ('a', 'b'), ('a', 'c'), ('b', 'c'), ('a', 'b', 'c')]


def test_plan_changes_one_thing_first_then_every_combination():
    plan = sweep.Plan(['hidden', 'layers', 'inputs'], {'hidden': 32, 'layers': 1}, ('cpi',), 50)
    singles = len(sweep.VALUES['hidden']) + len(sweep.VALUES['layers']) + 2
    assert plan.total == singles + len(sweep.VALUES['hidden']) * len(sweep.VALUES['layers']) * 2
    assert plan.trial(0) == ({'hidden': 16}, ())
    assert plan.trial(singles - 1) == ({}, ('cpi',))
    combos = {(tuple(sorted(plan.trial(i)[0].items())), plan.trial(i)[1]) for i in range(singles, plan.total)}
    assert len(combos) == plan.total - singles
    settings = plan.settings(plan.trial(singles)[0])
    assert isinstance(settings, TrainingSettings) and settings.max_epochs == 0 and settings.min_epochs <= 50
    with pytest.raises(IndexError):
        plan.trial(plan.total)
    weights = sweep.Plan(['weight_range'], {}, (), 20)
    assert weights.trial(1)[0] == {'weight_min': -.5, 'weight_max': .5}


def test_a_huge_plan_needs_no_memory():
    plan = sweep.Plan(list(sweep.CHOICES), {}, ('a', 'b', 'c', 'd'), 10)
    assert plan.total > 10 ** 8
    changes, inputs = plan.trial(plan.total - 1)
    assert changes and inputs == ('a', 'b', 'c', 'd')


def test_estimate_and_score():
    assert 'weeks' in sweep.estimate_text(10_000, 1000, .1) or 'days' in sweep.estimate_text(10_000, 1000, .1)
    assert 'after the first trial' in sweep.estimate_text(5, 100, None)
    assert sweep.score_of({'home': {'lstm': 1.0, 'statistical': 2.0}, 'rent': {'lstm': 3.0, 'statistical': 3.0}}) == .75
    assert sweep.score_of({'home': {'lstm': None, 'statistical': 2.0}}) is None


def test_runs_in_order_keeps_the_best_after_each_trial_and_pauses(tmp_path, monkeypatch):
    repo = make_repo()
    monkeypatch.setattr(sweep, 'spawn', lambda root=None: False)
    scores = iter([2.0, 0.8, 1.5, 1.1, 0.6, 0.9, 1.3])
    seen, paused = [], []

    def trial(rows, plan, index, seed, stop_requested=None):
        seen.append(index)
        result = {'index': index, 'changes': plan.trial(index)[0], 'inputs': [], 'settings': {}, 'score': next(scores), 'seconds': 1.0, 'epochs': plan.epochs}
        if index == 2 and not paused:
            paused.append(index)
            sweep.command('pause', tmp_path)
        return result
    monkeypatch.setattr(sweep, 'run_trial', trial)
    monkeypatch.setattr(sweep, 'check_finalists', lambda *a, **k: [])
    plan = sweep.start(repo, ['layers'], 20, root=tmp_path, launch=False)
    assert plan.total == len(sweep.VALUES['layers']) * 2
    assert sweep.run(root=tmp_path, repo=repo, progress=lambda _: None) == 0
    # The trial that was running when the sweep paused is not kept and runs again on resume.
    assert seen == [0, 1, 2] and sweep.state(tmp_path)['index'] == 2 and sweep.state(tmp_path)['status'] == 'paused'
    assert sweep.best(tmp_path)['score'] == .8 and len(sweep.results(tmp_path)) == 2
    sweep.command('resume', tmp_path)
    assert sweep.run(root=tmp_path, repo=repo, progress=lambda _: None) == 0
    assert seen == [0, 1, 2, 2, 3, 4, 5] and sweep.state(tmp_path)['status'] == 'finished' and sweep.best(tmp_path)['score'] == .6
    with pytest.raises(ValueError):
        sweep.command('pause', tmp_path)


def test_a_failed_trial_is_recorded_and_the_sweep_goes_on(tmp_path, monkeypatch):
    repo = make_repo()
    monkeypatch.setattr(sweep, 'check_finalists', lambda *a, **k: [])

    def trial(rows, plan, index, seed, stop_requested=None):
        if index == 0:
            raise ValueError('No published housing data available')
        return {'index': index, 'changes': {}, 'inputs': [], 'settings': {}, 'score': 1.2, 'seconds': 1.0, 'epochs': plan.epochs}
    monkeypatch.setattr(sweep, 'run_trial', trial)
    sweep.start(repo, ['bias'], 20, root=tmp_path, launch=False)
    sweep.run(root=tmp_path, repo=repo, progress=lambda _: None)
    rows = sweep.results(tmp_path)
    assert 'No published housing data' in rows[0]['error'] and sweep.best(tmp_path)['index'] == 1


def test_use_best_copies_settings_and_inputs_into_training(tmp_path, monkeypatch):
    from dataclasses import asdict
    from marketmirror.forecasting.training_settings import load_saved
    from marketmirror.data import indicators
    repo = make_repo()
    monkeypatch.setattr(indicators, 'choices', lambda repo: {'cpi': 'Consumer Price Index'})
    with pytest.raises(ValueError):
        sweep.use_best(repo, tmp_path)
    winner = asdict(TrainingSettings(hidden=64, layers=2, learning_rate=.0003, max_epochs=0))
    sweep.write_json(sweep.folder(tmp_path) / sweep.BEST, {'index': 4, 'score': .7, 'settings': winner, 'inputs': ['cpi'], 'changes': {'hidden': 64}})
    sweep.use_best(repo, tmp_path)
    saved, epochs = load_saved(repo)
    assert (saved.hidden, saved.layers, saved.learning_rate) == (64, 2, .0003) and epochs >= 1000
    assert indicators.chosen(repo) == ('cpi',)
    assert repo.models() == []


def test_only_one_sweep_at_a_time(tmp_path, monkeypatch):
    repo = make_repo()
    sweep.start(repo, ['bias'], 20, root=tmp_path, launch=False)
    with pytest.raises(ValueError, match='already running'):
        sweep.start(repo, ['bias'], 20, root=tmp_path, launch=False)
    with pytest.raises(ValueError):
        sweep.start(make_repo(), [], 20, root=tmp_path / 'other', launch=False)
    with pytest.raises(ValueError):
        sweep.make_plan(repo, ['bias'], 5)


def test_the_chosen_order_decides_what_is_tried_first():
    assert sweep.ordered(['hidden', 'bias', 'inputs', 'layers'], {'inputs': 1, 'bias': 2}) == ['inputs', 'bias', 'hidden', 'layers']
    assert sweep.ordered(['hidden', 'layers'], {'hidden': 3, 'layers': 3}) == ['hidden', 'layers']
    plan = sweep.Plan(['bias', 'hidden'], {}, (), 20)
    assert plan.trial(0) == ({'bias': True}, ()) and plan.trial(2) == ({'hidden': 16}, ())
    assert [plan.trial(i)[0]['bias'] for i in range(6, 10)] == [True] * 4


def test_plan_size_matches_the_plan():
    from sqlalchemy import create_engine
    from marketmirror.database.repository import Repository
    repo = Repository(create_engine('sqlite://'))
    repo.initialize()
    sizes = sweep.choice_sizes(repo)
    assert sizes['inputs'] == 1 and sizes['hidden'] == len(sweep.VALUES['hidden'])
    singles, combos = sweep.plan_size([sizes['hidden'], sizes['bias']])
    assert singles + combos == sweep.Plan(['hidden', 'bias'], {}, (), 20).total
    assert sweep.plan_size([]) == (0, 0)
    assert sweep.warning_text('X.').startswith('This can take weeks or longer. X.')


def test_random_order_visits_every_trial_once_and_the_same_way_each_time():
    for total in (1, 2, 7, 64, 1000, 12345):
        order = [sweep.shuffled(i, total, 99) for i in range(total)]
        assert sorted(order) == list(range(total))
    assert [sweep.shuffled(i, 1000, 99) for i in range(20)] == [sweep.shuffled(i, 1000, 99) for i in range(20)]
    assert [sweep.shuffled(i, 1000, 99) for i in range(20)] != [sweep.shuffled(i, 1000, 7) for i in range(20)]
    assert sweep.shuffled(10 ** 8 - 1, 3 * 10 ** 8, 5) < 3 * 10 ** 8


def test_switching_order_mid_scan_never_repeats_or_rewinds(tmp_path, monkeypatch):
    repo = make_repo()
    monkeypatch.setattr(sweep, 'spawn', lambda root=None: False)
    monkeypatch.setattr(sweep, 'check_finalists', lambda *a, **k: [])
    seen = []

    def trial(rows, plan, index, seed, stop_requested=None):
        seen.append(index)
        if len(seen) == 3:
            sweep.set_order('random', tmp_path)
        if len(seen) == 6:
            sweep.command('pause', tmp_path)
        if len(seen) == 9:
            sweep.set_order('plan', tmp_path)
        return {'index': index, 'changes': {}, 'inputs': [], 'settings': {}, 'score': 1.0 + len(seen) / 100, 'seconds': 1.0, 'epochs': plan.epochs}
    monkeypatch.setattr(sweep, 'run_trial', trial)
    plan = sweep.start(repo, ['hidden', 'layers'], 20, root=tmp_path, launch=False)
    assert sweep.state(tmp_path)['order'] == 'plan'
    sweep.run(root=tmp_path, repo=repo, progress=lambda _: None)
    assert seen[:3] == [0, 1, 2] and sweep.state(tmp_path)['status'] == 'paused'
    kept = [r['index'] for r in sweep.results(tmp_path)]
    assert len(kept) == 5 and len(set(kept)) == 5
    sweep.command('resume', tmp_path)
    sweep.run(root=tmp_path, repo=repo, progress=lambda _: None)
    finished = [r['index'] for r in sweep.results(tmp_path)]
    assert sweep.state(tmp_path)['status'] == 'finished' and sorted(finished) == list(range(plan.total))
    assert sweep.state(tmp_path)['index'] == plan.total and sweep.finished_trials(tmp_path).count() == plan.total
    assert len(seen) == plan.total + 1 and seen.count(seen[5]) == 2
    with pytest.raises(ValueError):
        sweep.set_order('sideways', tmp_path)


def test_a_scan_from_before_the_completion_record_keeps_its_progress(tmp_path):
    sweep.write_json(sweep.folder(tmp_path) / sweep.STATE, {'status': 'paused', 'total': 20, 'index': 11, 'plan': {}})
    done = sweep.finished_trials(tmp_path)
    assert done.count() == 11 and done.has(10) and not done.has(11)
    index, advance = sweep.next_trial(sweep.state(tmp_path) | {'cursor': 11}, done)
    assert index == 11 and advance == {'cursor': 12}
    current = sweep.set_order('random', tmp_path)
    index, advance = sweep.next_trial(current, done)
    assert index >= 11 and 'random_step' in advance
    assert sweep.finished_trials(tmp_path / 'nothing') is None
