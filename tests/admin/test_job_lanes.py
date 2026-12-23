# /tests/admin/test_job_lanes.py
"""Training and testing side by side, data updates alone, the job limit and the 85% RAM ceiling; model tuning's CPU limits; dashboard dismissals; signing out from the public site."""
import re
import pytest
from filelock import Timeout
from fastapi.testclient import TestClient
from sqlalchemy import insert, select
from marketmirror.admin import context
from marketmirror.database import schema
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
    assert client.post('/admin/settings/jobs', data={'token': token, 'max_parallel': '9'}).status_code == 422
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


def test_model_tuning_keeps_to_its_cpu_share_and_waits_while_ram_is_at_the_ceiling(tmp_path):
    from marketmirror.forecasting import settings_sweep as sweep
    with pytest.raises(ValueError):
        sweep.set_limits(5, 50, tmp_path)
    assert sweep.limits(tmp_path) == {'cpu_share': 100, 'cpu_share_busy': 25}
    sweep.set_limits(50, 20, tmp_path)
    clock, slept, high = [0.0], [], [True, False]

    def sleep(seconds):
        slept.append(seconds)
        clock[0] += seconds
    throttle = sweep.Throttle(tmp_path, clock=lambda: clock[0], sleep=sleep, busy=lambda: False, memory=lambda: high.pop(0) if high else False)
    clock[0] += 2.0
    assert throttle() is False
    assert slept[0] == sweep.Throttle.CHECK_SECONDS and round(sum(slept[1:]), 6) == 2.0
    busy = sweep.Throttle(tmp_path, clock=lambda: clock[0], sleep=sleep, busy=lambda: True, memory=lambda: False)
    slept.clear()
    clock[0] += 1.0
    busy()
    assert round(sum(slept), 6) == 4.0


def test_scan_page_has_cpu_sliders_and_says_evaluating_not_best(repo, client):
    token = sign_in(client)
    page = client.get('/admin/scan').text
    assert 'name="cpu_share"' in page and 'name="cpu_share_busy"' in page and 'type="range"' in page and 'Model Tuning' in page
    assert client.post('/admin/scan/limits', data={'token': token, 'cpu_share': '60', 'cpu_share_busy': '200'}).status_code == 422
    assert client.post('/admin/scan/limits', data={'token': token, 'cpu_share': '60', 'cpu_share_busy': '30'}, follow_redirects=False).status_code == 303


def test_dashboard_messages_have_their_own_dismiss(repo, client):
    token = sign_in(client)
    with repo.engine.begin() as c:
        alert = c.execute(insert(schema.notifications).values(category='failed', message='Download failed. Details.', email_status='skipped', created_at=schema_now())).inserted_primary_key[0]
    page = client.get('/admin').text
    assert 'action="/admin/dashboard/dismiss"' in page and 'aria-label="Dismiss: Failed alert"' in page
    assert client.post('/admin/dashboard/dismiss', data={'token': token, 'kind': 'nope', 'id': '1'}).status_code == 422
    assert client.post('/admin/dashboard/dismiss', data={'token': token, 'kind': 'alert', 'id': str(alert)}, follow_redirects=False).status_code == 303
    assert repo.rows(select(schema.notifications.c.acknowledged))[0]['acknowledged'] is not None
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
    assert parsed['test_chart']['home']['predicted'] == [0.3, 0.6] and list(parsed['test_chart']) == ['home', 'rent']
    assert not any(m.startswith('Chart {"step"') for m in parsed['test_messages'])
    sign_in(client)
    page = client.get('/admin/testing').text
    assert page.index('id="holdoutChart"') < page.index('id="test-settings"') < page.index('id="accuracyChart"')
    assert '<details class="review test-settings-inline" id="test-settings">' in page and 'pass and fail rules are unchanged' in page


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
