# /tests/admin/test_stop_buttons_and_random.py
"""Stop training and Stop testing work only while that kind of job runs and stop the right job, including the test a training starts; Random settings (Beta)."""
import random
import pytest
from fastapi.testclient import TestClient
from marketmirror.admin import context
from marketmirror.data import indicators
from marketmirror.forecasting import training_settings as ts
from marketmirror.operations import resources, automation
from marketmirror.web.api import create_app
from tests.admin.test_admin_pages import FakeProcess, repo, sign_in  # noqa: F401


@pytest.fixture
def client(repo, tmp_path, monkeypatch):
    monkeypatch.setattr(resources, 'ram', lambda: {'total_mb': 12000, 'used_mb': 3000, 'percent': 25.0})
    with TestClient(create_app(repo)) as c:
        ctx = c.app.state.admin
        monkeypatch.setattr(ctx, 'reports', tmp_path / 'quality')
        monkeypatch.setattr(ctx, 'watch', lambda: None)
        yield c


def job(ctx, tmp_path, name, kind, log, done=False):
    path = tmp_path / f'{name}.log'; path.write_text(log, encoding='utf-8')
    process = FakeProcess(); process.returncode = 0 if done else None; process.pid = 4242
    ctx.jobs[name] = {'id': name, 'process': process, 'label': 'Model training (new candidate)' if kind == 'train' else 'Model tests', 'started': 0,
                      'marker': tmp_path / f'{name}.stop', 'kind': kind, 'model': None, 'args': [], 'stoppable': True, 'log': path, 'paused': False, 'requeue': False}
    return ctx.jobs[name]


TESTING = 'Training started\nEpoch 1000/1000\nModel testing started: ' + 'a' * 32 + '\nTesting 2/5\n'


def test_both_stops_are_off_when_nothing_runs_or_the_job_has_finished(client, tmp_path):
    ctx = client.app.state.admin
    assert ctx.stop_state() == {'train': False, 'train_reason': 'No training is running.', 'test': False, 'test_reason': 'No test is running.',
                                'pause_train': False, 'continue_train': False, 'pause_test': False, 'continue_test': False}
    job(ctx, tmp_path, 'old', 'train', 'Epoch 3/1000\n', done=True)
    assert not ctx.stop_state()['train']
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        ctx.stop_job('kind:train')


def test_a_training_that_moved_on_to_its_test_is_stopped_by_stop_testing(client, tmp_path):
    ctx = client.app.state.admin
    j = job(ctx, tmp_path, 'run', 'train', TESTING)
    state = ctx.stop_state()
    assert state['test'] and not state['train'] and 'Watch a test' in state['train_reason']
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        ctx.stop_job('kind:train')
    assert ctx.stop_job('kind:test') == 'stopping' and j['marker'].exists()
    state = ctx.stop_state()
    assert {k: state[k] for k in ('train', 'train_reason', 'test', 'test_reason')} == {'train': False, 'train_reason': 'Training is done. Its automatic test is running: stop it on Test, Watch a test.',
                                                                                    'test': False, 'test_reason': 'Stopping at the next step.'}


def test_stop_training_stops_only_a_training_still_learning(client, tmp_path):
    ctx = client.app.state.admin
    learning = job(ctx, tmp_path, 'learn', 'train', 'Training started\nEpoch 12/1000\n')
    tested = job(ctx, tmp_path, 'test', 'test', 'Testing 1/5\n')
    assert ctx.stop_state()['train'] and ctx.stop_state()['test']
    assert ctx.stop_job('kind:train') == 'stopping' and learning['marker'].exists() and not tested['marker'].exists()
    assert ctx.stop_state()['train_reason'] == 'Stopping at the next step.' and ctx.stop_state()['test']


def test_the_page_and_live_data_show_the_stop_state(client, tmp_path):
    sign_in(client)
    ctx = client.app.state.admin
    page = client.get('/admin/models').text
    assert 'data-stop="train"' in page and 'aria-describedby="why-stop-train"' in page and 'No training is running.' in page
    job(ctx, tmp_path, 'run', 'train', TESTING)
    live = client.get('/admin/training/data').json()['live']
    assert live['stop']['test'] and not live['stop']['train']
    page = client.get('/admin/testing').text
    assert 'data-stop="test"' in page and 'why-stop-test' not in page


def test_random_settings_stay_inside_every_range_and_a_trainable_size():
    draws = [ts.random_settings(300, 10, random.Random(seed)) for seed in range(60)]
    for values in draws:
        settings, epochs = ts.settings_from_form(values)
        assert ts.MIN_EPOCHS <= epochs <= ts.MAX_EPOCHS and (settings.max_epochs == 0 or epochs <= settings.max_epochs)
        for name, _, lo, hi, _ in ts.FIELDS + ts.EXPERT:
            assert lo <= float(values[name]) <= hi, name  # every setting between its own lowest and highest value
        for name, _, kind, extra, *rest in ts.ADVANCED:
            if kind == 'choice':
                assert values[name] in extra
            elif kind == 'yesno':
                assert values[name] in ('true', 'false')
            else:
                assert kind <= float(values[name]) <= extra
        assert -10 <= float(values['weight_min']) <= float(values['weight_max']) <= 10 and -10 <= float(values['bias_min']) <= float(values['bias_max']) <= 10
        assert values['optimizer_preset'] == 'custom' and int(values['lookback']) <= 150
        assert not ts.size_estimate(int(values['hidden']), int(values['layers']), int(values['lookback']), 5, 300, max(epochs, int(values['max_epochs'])))['heavy']
    # Nothing is left at a default: each setting takes many values, and every choice and every yes or no comes up.
    for name in ('hidden', 'layers', 'lookback', 'patience', 'learning_rate', 'adam_beta1', 'weight_decay', 'recovery_factor'):
        assert len({v[name] for v in draws}) > 3, name
    for name, options in (('start_from', ts.START_FROM), ('optimizer', ts.OPTIMIZERS), ('output_head', ts.OUTPUT_HEADS), ('automatic', ('true', 'false')), ('bias', ('true', 'false'))):
        assert {v[name] for v in draws} == set(options), name
    assert ts.random_settings(300, 10, random.Random(9)) == draws[9], 'the same seed makes the same settings'
    assert 'own seed' in ts.RANDOM_POLICY and '50% coin flip' in ts.RANDOM_POLICY


def test_random_settings_button_also_picks_inputs_from_those_with_data(client, repo, monkeypatch):
    sign_in(client)
    page = client.get('/admin/models').text
    assert 'Train models with random settings' in page and 'name="count"' in page and 'Random settings (Beta)' not in page
    token = page.split('name="token" value="')[1].split('"')[0]
    monkeypatch.setattr(indicators, 'choices', lambda r: {'cpi': 1, 'yield10': 1})
    seen = set()
    for _ in range(12):
        r = client.post('/admin/models/settings/random', data={'token': token}, follow_redirects=False)
        assert r.status_code in (303, 302) and r.headers['location'].endswith('/admin/models#train')
        saved = automation.load(repo, ts.KEY)
        assert saved and ts.MIN_EPOCHS <= saved['epochs'] <= ts.MAX_EPOCHS
        chosen = tuple(indicators.chosen(repo))
        assert set(chosen) <= {'cpi', 'yield10'}
        seen.add(chosen)
    assert len(seen) > 1, 'different runs pick different inputs'
    assert automation.load(repo, 'next_training_seed')['from'].startswith('random seed '), 'the next training uses the same seed that picked the settings'
    monkeypatch.setattr(indicators, 'choices', lambda r: {})
    assert client.post('/admin/models/settings/random', data={'token': token}, follow_redirects=False).status_code == 303
    assert tuple(indicators.chosen(repo)) == ()


def test_random_settings_report_when_nothing_fits():
    with pytest.raises(ValueError):
        ts.random_settings(300, 10, random.Random(1), tries=0)


def test_a_long_automatic_test_is_still_recognised_after_its_first_line_scrolls_away(client, tmp_path):
    ctx = client.app.state.admin
    noise = ''.join(f'Testing 3/5: downturn refit epoch {n} of 3000\n' for n in range(1, 3001))
    j = job(ctx, tmp_path, 'long', 'train', TESTING + noise)
    assert len(noise) > 20000 and ctx.stop_state()['test'] and not ctx.stop_state()['train']
    seen = ctx.describe(j)
    assert seen['phase'] == 'testing' and seen['title'].startswith('Testing model aaaaaaaa')
    assert [v for _, v in ctx.testing_in_training()] == ['a' * 32]
    with j['log'].open('a', encoding='utf-8') as f:
        f.write('Model testing finished: not eligible.\n')
    assert ctx.testing_in_training() == [] and ctx.describe(j)['phase'] == 'training'
    j['log'] = tmp_path / 'missing.log'
    assert ctx.testing_now(j) is None


def test_pause_and_continue_hold_a_job_until_an_administrator_continues_it(client, tmp_path, monkeypatch):
    ctx = client.app.state.admin
    calls = []
    monkeypatch.setattr(resources, 'can_pause', lambda: True)
    monkeypatch.setattr(resources, 'pause', lambda pid: calls.append(('pause', pid)) or True)
    monkeypatch.setattr(resources, 'resume', lambda pid: calls.append(('resume', pid)) or True)
    learning = job(ctx, tmp_path, 'learn', 'train', 'Training started\nEpoch 12/1000\n')
    tested = job(ctx, tmp_path, 'auto', 'train', TESTING)
    state = ctx.stop_state()
    assert state['pause_train'] and state['pause_test'] and not state['continue_train'] and not state['continue_test']
    assert ctx.hold_job('kind:test', True) == 'paused' and tested['held'] and not learning['paused'], 'Pause on Test pauses the automatic test, not the other training'
    assert ctx.stop_state()['continue_test'] and not ctx.stop_state()['pause_test']
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        ctx.hold_job('kind:test', True)
    monkeypatch.setattr(resources, 'ram', lambda: {'total_mb': 12000, 'used_mb': 1000, 'percent': 8.0})
    ctx.tick()
    assert tested['paused'], 'low memory never resumes a job an administrator paused'
    assert ctx.hold_job('kind:test', False) == 'continued' and not tested['paused'] and 'Continued by an administrator.' in tested['log'].read_text()
    assert ctx.hold_job(learning['id'], True) == 'paused' and learning['held'] and not tested['paused'], 'the job picked in the Show list is the one paused'
    assert ctx.hold_job(learning['id'], False) == 'continued' and not learning['paused']
    with pytest.raises(HTTPException):
        ctx.hold_job('no-such-job', True)
    with pytest.raises(HTTPException):
        ctx.hold_job('kind:train', False)
    monkeypatch.setattr(resources, 'can_pause', lambda: False)
    with pytest.raises(HTTPException):
        ctx.hold_job('kind:train', True)
    assert not ctx.stop_state()['pause_train']


def test_the_pause_routes_and_buttons(client, tmp_path, monkeypatch):
    t = sign_in(client)
    monkeypatch.setattr(resources, 'can_pause', lambda: True)
    monkeypatch.setattr(resources, 'pause', lambda pid: True)
    monkeypatch.setattr(resources, 'resume', lambda pid: True)
    ctx = client.app.state.admin
    job(ctx, tmp_path, 'learn', 'train', 'Training started\nEpoch 12/1000\n')
    page = client.get('/admin/models').text
    assert 'data-hold="pause_train"' in page and 'data-hold="continue_train"' in page
    assert client.post('/admin/job/pause', data={'token': t, 'job': 'kind:train'}, follow_redirects=False).status_code == 303
    assert client.post('/admin/job/continue', data={'token': t, 'job': 'kind:train'}, follow_redirects=False).status_code == 303
    assert client.post('/admin/job/continue', data={'token': t, 'job': 'kind:train'}).status_code == 409


def test_each_input_is_on_or_off_with_a_fifty_percent_chance():
    have = ['cape', 'cpi', 'dividend_yield', 'gas_west', 'rate30', 'treasury_long', 'unemployment_sd', 'yield10']
    rng = random.Random(7)
    picks = [ts.coin_inputs(have, rng) for _ in range(4000)]
    for k in have:
        share = sum(k in p for p in picks) / len(picks)
        assert 0.46 < share < 0.54, (k, share)
    sizes = [len(p) for p in picks]
    assert 0 in sizes and len(have) in sizes and 3.8 < sum(sizes) / len(sizes) < 4.2, 'none, all and everything between; four of eight on average'
    assert ts.coin_inputs([], rng) == [] and all(p == sorted(p) for p in picks[:50])
