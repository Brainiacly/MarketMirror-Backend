# /tests/admin/test_job_lanes.py
"""Training and testing side by side, data updates alone, the job limit and the 85% RAM ceiling; dashboard dismissals; signing out from the public site."""
import re
import pytest
from filelock import Timeout
from fastapi.testclient import TestClient
from sqlalchemy import insert, select
from marketmirror.admin import context
from marketmirror.database import design as schema
from marketmirror.operations import pipeline, resources, automation
from marketmirror.web.api import create_app
from tests.admin.test_admin_pages import FakeProcess, repo, sign_in, model, fresh_code, PASSWORD  # noqa: F401


class Proc(FakeProcess):
    count = 0

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        Proc.count += 1
        self.pid = None


@pytest.fixture
def made(monkeypatch):
    out = []
    monkeypatch.setattr(context.subprocess, 'Popen', lambda *a, **k: out.append(Proc(*a)) or out[-1])
    return out


@pytest.fixture
def roomy(monkeypatch):
    memory = {'total_mb': 12000, 'used_mb': 3000, 'percent': 25.0}
    monkeypatch.setattr(resources, 'ram', lambda: dict(memory))
    return memory


@pytest.fixture
def client(repo, made, roomy, tmp_path, monkeypatch):
    with TestClient(create_app(repo)) as c:
        ctx = c.app.state.admin
        monkeypatch.setattr(ctx, 'reports', tmp_path / 'quality')
        monkeypatch.setattr(ctx, 'watch', lambda: None)
        yield c


def test_model_jobs_share_the_server_but_a_data_update_runs_alone(tmp_path):
    with pipeline.model_job('train-1', tmp_path):
        with pipeline.model_job('model-' + 'a' * 32, tmp_path):
            assert sorted(pipeline.model_jobs_running(tmp_path / 'runtime' / 'jobs')) == ['model-' + 'a' * 32, 'train-1']
            with pytest.raises(Timeout):
                with pipeline.model_job('model-' + 'a' * 32, tmp_path):
                    pass
            with pytest.raises(Timeout):
                with pipeline.exclusive(tmp_path):
                    pass
    assert pipeline.model_jobs_running(tmp_path / 'runtime' / 'jobs') == []
    with pipeline.exclusive(tmp_path):
        old, pipeline.START_WAIT = pipeline.START_WAIT, 0
        try:
            with pytest.raises(Timeout):
                with pipeline.model_job('train-2', tmp_path):
                    pass
        finally:
            pipeline.START_WAIT = old


def test_training_and_testing_run_at_once_up_to_the_limit_then_queue(repo, client, made, roomy):
    token = sign_in(client)
    model(repo, 'b' * 32, 'candidate')
    model(repo, 'c' * 32, 'candidate')
    ctx = client.app.state.admin
    assert client.post('/admin/job/train', data={'token': token}, follow_redirects=False).status_code == 303
    assert client.post('/admin/models/test', data={'token': token, 'version': 'b' * 32}, follow_redirects=False).status_code == 303
    assert len(made) == 2 and made[1].args[0][-2:] == ['test', 'b' * 32]
    assert client.post('/admin/models/test', data={'token': token, 'version': 'b' * 32}).status_code == 409
    assert client.post('/admin/models/test', data={'token': token, 'version': 'c' * 32}, follow_redirects=False).status_code == 303
    assert len(made) == 2 and len(ctx.queue) == 1 and 'job slots are in use' in ctx.queue[0]['reason']
    status = client.get('/admin/job').json()
    assert len(status['jobs']) == 2 and status['queue'][0]['position'] == 1 and status['ram']['slots'] == 2 and status['ram']['ceiling'] == 85.0
    page = client.get('/admin/models').text
    assert 'id="memoryMeter"' in page and 'Server RAM' in page and '2 of 2 job slots in use' in page
    assert client.post('/admin/job/update', data={'token': token}).status_code == 409
    made[0].returncode = 0
    ctx.tick()
    assert len(made) == 3 and made[2].args[0][-2:] == ['test', 'c' * 32] and not ctx.queue
    assert 'Remove from queue' not in client.get('/admin/testing').text


def test_the_ram_ceiling_queues_jobs_even_with_open_slots_and_a_saved_limit(repo, client, made, roomy):
    token = sign_in(client)
    assert client.post('/admin/settings/jobs', data={'token': token, 'max_parallel': '33'}).status_code == 422
    assert client.post('/admin/settings/jobs', data={'token': token, 'max_parallel': '12'}, follow_redirects=False).status_code == 303
    assert automation.load(repo, 'job_limits') == {'max_parallel': 12}
    assert client.post('/admin/settings/jobs', data={'token': token, 'max_parallel': '4'}, follow_redirects=False).status_code == 303
    assert automation.load(repo, 'job_limits') == {'max_parallel': 4}
    assert 'name="max_parallel"' in client.get('/admin/settings').text
    roomy.update(used_mb=10000, percent=83.3)
    assert client.post('/admin/job/train', data={'token': token}, follow_redirects=False).status_code == 303
    ctx = client.app.state.admin
    assert not made and 'would pass the 85% ceiling' in ctx.queue[0]['reason']
    job = ctx.queue[0]['id']
    assert client.post('/admin/job/stop', data={'token': token, 'job': job}, follow_redirects=False).status_code == 303 and not ctx.queue
    roomy.update(used_mb=3000, percent=25.0)
    client.post('/admin/job/train', data={'token': token})
    assert len(made) == 1


def test_memory_pressure_stops_the_newest_job_safely_and_queues_it_again(repo, client, made, roomy, monkeypatch):
    token = sign_in(client)
    model(repo, 'b' * 32, 'candidate')
    client.post('/admin/job/train', data={'token': token})
    client.post('/admin/models/test', data={'token': token, 'version': 'b' * 32})
    ctx = client.app.state.admin
    roomy.update(used_mb=10400, percent=86.7)
    ctx.tick()
    newest = ctx.find_job(list(ctx.jobs)[-1])
    assert newest['requeue'] and newest['marker'].exists()
    newest['process'].returncode = 3
    roomy.update(used_mb=3000, percent=25.0)
    ctx.tick()
    assert len(made) == 3 and made[2].args[0][-2:] == ['test', 'b' * 32]


def test_dashboard_shows_counts_and_dismiss_still_clears(repo, client):
    token = sign_in(client)
    with repo.engine.begin() as c:
        alert = c.execute(insert(schema.alerts).values(category='failed', message='Download failed. Details.', email_status='off', created_at=schema_now())).inserted_primary_key[0]
    page = client.get('/admin').text
    assert 'Download failed' not in page and '<span class="visually-hidden">1 to look at</span>' in page, 'the Dashboard shows a count, not the message'
    assert client.post('/admin/dashboard/dismiss', data={'token': token, 'kind': 'nope', 'id': '1'}).status_code == 422
    assert client.post('/admin/dashboard/dismiss', data={'token': token, 'kind': 'alert', 'id': str(alert)}, follow_redirects=False).status_code == 303
    assert repo.rows(select(schema.alerts.c.cleared_at))[0]['cleared_at'] is not None
    assert client.post('/admin/dashboard/dismiss', data={'token': token, 'kind': 'messages', 'id': '7'}, follow_redirects=False).status_code == 303
    assert automation.load(repo, 'dashboard_dismissed') == {'reports_through': 7}


def test_signing_out_from_the_public_site_corner(repo, client):
    token = sign_in(client)
    assert '?admin=1' in client.get('/admin').text
    page = client.get('/admin/signout').text
    assert 'Sign out?' in page and 'name="next" value="site"' in page
    out = client.post('/admin/logout', data={'token': token, 'next': 'site'}, follow_redirects=False)
    assert out.status_code == 303 and out.headers['location'].endswith('?admin=0')
    again = client.get('/admin/signout', follow_redirects=False)
    assert again.status_code == 303 and again.headers['location'].endswith('?admin=0')


def schema_now():
    from marketmirror.database.repository import now
    return now()


def test_testing_page_charts_actual_against_predicted_with_the_settings_right_below(repo, client):
    from marketmirror.admin.pages.training import parse_job_log
    log = ('\n=== Model tests for bbbbbbbb started now ===\nTesting 1/5: scoring verified holdout observations and baselines\n'
           'Chart {"step": 1, "series": "home", "months": ["2024-01", "2024-02"], "actual": [0.4, 0.5], "predicted": [0.3, 0.6]}\n'
           'Chart {"step": 1, "series": "rent", "months": ["2024-01"], "actual": [0.2], "predicted": [0.25]}\nChart {broken\n')
    parsed = parse_job_log(log)
    assert parsed['test_chart']['home']['predicted'] == [30.0, 60.0], 'shown in percent, like the training chart' and list(parsed['test_chart']) == ['home', 'rent']
    assert not any(m.startswith('Chart {"step"') for m in parsed['test_messages'])
    sign_in(client)
    page = client.get('/admin/testing').text
    assert page.index('Test rules') < page.index('id="scoreSeries"') < page.index('id="scoreChart"') < page.index('id="detailTable"') and 'holdoutChart' not in page
    assert 'Scorecard' in page and 'data-job-select' in page and 'data-job-arrows' in page, 'the one-month guesses chart is gone: it looked good even when 12-month forecasts failed'
    for gone in ('refitChart', 'twinRefitChart', 'accuracyChart', 'downturnChart', 'Retraining now'):
        assert gone not in page, f'{gone}: a chart that did not help decide anything was removed'


def test_chart_lines_report_each_output_without_touching_the_scores():
    import numpy as np
    from marketmirror.forecasting import five_series as fs
    from marketmirror.forecasting.training_settings import TrainingSettings
    settings = TrainingSettings(hidden=8, lookback=3)
    a = np.linspace(1, 2, 40 * 5).reshape(40, 5)
    lines = []
    fs.chart_lines(object(), a, settings, np.zeros(5), np.ones(5), 30, [f'2020-{i:02d}' for i in range(40)], lines.append)
    assert lines and lines[0].startswith('Chart unavailable')


def test_a_closed_app_never_starts_waiting_jobs(repo, made, roomy, monkeypatch):
    with TestClient(create_app(repo)) as c:
        token = sign_in(c)
        monkeypatch.setattr(c.app.state.admin, 'watch', lambda: None)
        roomy.update(used_mb=11000, percent=91.7)
        c.post('/admin/job/train', data={'token': token})
        ctx = c.app.state.admin
        assert ctx.queue and not made
    roomy.update(used_mb=3000, percent=25.0)
    assert ctx.closed and not ctx.queue and ctx.tick() is False and not made


def test_two_trainings_at_once_can_each_be_watched(repo, client, made, roomy, tmp_path):
    token = sign_in(client)
    ctx = client.app.state.admin
    for _ in range(2):
        assert client.post('/admin/job/train', data={'token': token}, follow_redirects=False).status_code == 303
    trains = ctx.active(('train',))
    assert len(trains) == 2, 'two trainings run side by side within the job limit'
    for job, epoch in zip(trains, (7, 42)):
        job['log'].parent.mkdir(parents=True, exist_ok=True)
        job['log'].write_text(f'Epoch {epoch}/100: training loss 0.1; validation loss 0.2; alpha 0.001\n', encoding='utf-8')
    first, second = (str(j['id']) for j in trains)
    newest = client.get('/admin/training/data').json()['live']
    assert newest['job'] == second and [t['id'] for t in newest['trainings']] == [first, second]
    chosen = client.get('/admin/training/data?job=' + first).json()
    assert chosen['live']['job'] == first and chosen['live']['running'] is True
    other = client.get('/admin/training/data?job=' + second).json()
    assert [e['epoch'] for e in chosen['epochs']] == [7] and [e['epoch'] for e in other['epochs']] == [42], 'each training shows its own graph'
    assert client.get('/admin/training/data?job=nope').json()['live']['job'] == second
    assert 'data-job-select' in client.get('/admin/models').text


def test_the_automatic_test_after_training_shows_on_the_test_page(repo, client, made, roomy, tmp_path):
    """When a training finishes and tests its new model, the Test page lists it and the model shows Testing now."""
    from tests.admin.test_admin_pages import model
    token = sign_in(client)
    ctx = client.app.state.admin
    assert client.post('/admin/job/train', data={'token': token}, follow_redirects=False).status_code == 303
    [job] = ctx.active(('train',))
    version = 'd' * 32
    model(repo, version, 'candidate')
    job['log'].parent.mkdir(parents=True, exist_ok=True)
    job['log'].write_text(f'Epoch 9/9: training loss 0.1; validation loss 0.2; alpha 0.001\nTraining finished: candidate {version}\n'
                          f'Model testing started: {version}\nTesting 2/5: generating and reproducing frozen forecasts\n', encoding='utf-8')
    live = client.get('/admin/training/data?test=' + str(job['id'])).json()
    assert [t['id'] for t in live['live']['tests']] == [str(job['id'])] and 'testing its new model' in live['live']['tests'][0]['title']
    assert live['live']['tests'][0]['model'] == version and live['live']['trainings'][0]['model'] == version, 'the page lists the new model once, as the running job'
    assert live['stage'] == {'number': 2, 'text': 'generating and reproducing frozen forecasts'}
    assert ctx.using(version) and 'Testing now…' in client.get('/admin/testing').text
    job['log'].write_text(job['log'].read_text() + 'Model testing finished: not eligible.\n', encoding='utf-8')
    assert client.get('/admin/training/data').json()['live']['tests'] == [] and not ctx.using(version)


def test_testing_step_three_is_watchable_while_it_runs():
    from marketmirror.admin.pages.training import parse_job_log
    log = ('\n=== Model tests for bbbbbbbb started now ===\nTesting 3/5: independent downturn evaluation\n'
           'Refit downturn [20, 1000, 0.9, 1.1]\nRefit downturn [40, 1000, 0.7, 0.95]\nTesting 3/5: downturn refit epoch 100 of 1000\n'
           'Testing 3/5: past period 1 of 4 (2016-12 to 2018-11)\nRefit 1 [20, 1000, 0.8, 1.0]\n'
           'TestPeriod {"first": "2016-12", "last": "2018-11", "series": {"home": {"lstm": 2.5, "baseline": 6.36, "lstm_better": true}, "stock": {"lstm": 2.2, "baseline": 2.17, "lstm_better": false}}, "number": 1, "of": 4}\n'
           'Refit broken\nTestPeriod {broken\n')
    parsed = parse_job_log(log)
    assert [r['label'] for r in parsed['live_refits']] == ['Downturn copy', 'Earlier period 1'] and parsed['live_refits'][0]['points'] == [[20, 0.9, 1.1], [40, 0.7, 0.95]]
    period = parsed['live_periods'][0]
    assert (period['number'], period['of'], period['first']) == (1, 4, '2016-12') and period['series'][0]['better'] and not period['series'][1]['better']
    assert period['series'][1]['unit'] == 'pts'
    assert not any(m.startswith(('Refit ', 'TestPeriod')) for m in parsed['test_messages']), 'data lines stay out of the messages'


def test_past_periods_report_each_period_and_its_retraining_as_it_goes():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'forecasting'))
    import test_evidence
    import numpy as np
    from marketmirror.forecasting import five_series as fs
    from marketmirror.forecasting.training_settings import TrainingSettings
    rng = np.random.default_rng(3)
    months = [f'{y:04}-{m:02}' for y in range(2000, 2027) for m in range(1, 13)][:323]
    series = {k: dict(zip(months, test_evidence.level(rng, 300000, .004, .006, len(months)))) for k in ('home', 'home_lower', 'home_upper')}
    series['rent'] = dict(zip(months[100:], test_evidence.level(rng, 2000, .003, .004, len(months) - 100)))
    series['stock'] = dict(zip(months, rng.normal(.007, .04, len(months))))
    rows = [{'source': k, 'region': 'San Diego, CA' if k != 'stock' else 'US', 'month': m, 'value': v} for k, s in series.items() for m, v in s.items()]
    mo, a, ser, features = fs.prepare(rows)
    settings = TrainingSettings(hidden=8, layers=1, lookback=12)
    tr, va = fs.split(a, settings.lookback)
    said = []
    out = fs.past_periods(a, mo, settings, 1000, said.append, va, seed=1, count=1)
    assert len(out['periods']) == 1 and fs._REFIT is None, 'the hook is cleared after each retraining'
    assert any(m.startswith('Refit 1 [') for m in said) and any(m.startswith('Testing 3/5: past period 1 of 1 refit epoch 100 of') for m in said)
    assert any(m.startswith('TestPeriod {') and '"number": 1' in m for m in said)
