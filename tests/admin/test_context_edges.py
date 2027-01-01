# /tests/admin/test_context_edges.py
"""The job manager's rarer paths: memory pause, safe stop and resume, the watcher loop, old logs, unreadable logs and failed lookups."""
import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from fastapi import HTTPException
from marketmirror.admin import context
from marketmirror.operations import automation, pipeline, resources


class Proc:
    def __init__(self, code=None, pid=4242):
        self.returncode, self.pid = code, pid

    def poll(self):
        return self.returncode


def job(ctx, ident, kind='train', code=None, started=1.0, marker=True, **extra):
    ctx.reports.mkdir(parents=True, exist_ok=True)
    log = ctx.reports / f'job-{ident}.log'
    log.write_text(f'=== {kind} ===\nEpoch 1/10\n')
    entry = {'id': ident, 'process': Proc(code), 'label': f'{kind} job', 'started': started, 'kind': kind, 'model': None, 'args': [kind],
             'stoppable': marker, 'log': log, 'peak_mb': 0, 'paused': False, 'requeue': False,
             'marker': (ctx.reports / f'stop-{ident}.flag') if marker else None, **extra}
    ctx.jobs[ident] = entry
    return entry


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    c = context.Context(tmp_path)
    monkeypatch.setattr(c, 'watch', lambda: None)
    monkeypatch.setattr(resources, 'ram', lambda: {'total_mb': 100000, 'used_mb': 2000, 'percent': 2.0})
    monkeypatch.setattr(resources, 'process_mb', lambda pid: None)
    return c


def test_progress_of_plain_steps_and_tests_without_training():
    assert context.progress_of('Step 3 of 6') == .5
    assert context.progress_of('Testing 1/5') == 0 and context.progress_of('Testing 2/5') == .2, 'a step counts once it has started'


def test_require_still_signs_in_when_the_held_count_cannot_be_read(ctx, monkeypatch):
    monkeypatch.setattr(ctx, 'session', lambda request: {'csrf': 't'})
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(repo=object())))
    assert ctx.require(request)['held'] == 0


def test_parallel_limit_falls_back_when_settings_cannot_be_read(ctx, monkeypatch):
    ctx.repo = object()
    monkeypatch.setattr(automation, 'load', lambda *a: (_ for _ in ()).throw(RuntimeError('db down')))
    assert ctx.parallel_limit() == context.DEFAULT_PARALLEL


def test_a_running_data_update_holds_the_lane_and_a_paused_job_holds_the_queue(ctx, tmp_path):
    with pipeline.exclusive(tmp_path):
        assert ctx.data_lane_locked() is True
        assert 'data update' in ctx.model_lock_reason()
    assert ctx.data_lane_locked() is False
    job(ctx, 'a', paused=True)
    assert ctx.wait_reason('train') == 'A job is paused because server memory is high.'


def test_start_job_keeps_its_repo_when_none_is_given(ctx, monkeypatch):
    monkeypatch.setattr(ctx, 'launch', lambda *a: 'x')
    ctx.repo = 'kept'
    assert ctx.start_job('Training', ['train']) == 'started' and ctx.repo == 'kept'


def test_reap_remembers_peaks_survives_a_bad_log_and_drops_old_logs(ctx, monkeypatch):
    peaks = []
    monkeypatch.setattr(resources, 'remember_peak', lambda root, kind, mb: peaks.append((kind, mb)))
    ctx.KEEP_JOB_LOGS = 1
    old = job(ctx, 'old', code=0, started=1.0, peak_mb=700)
    new = job(ctx, 'new', code=0, started=2.0)
    (ctx.reports / context.LOGS['jobs'][0]).mkdir()  # the shared log cannot be written
    real_unlink = Path.unlink
    monkeypatch.setattr(Path, 'unlink', lambda self, *a, **k: (_ for _ in ()).throw(OSError('busy')) if self == old['log'] else real_unlink(self, *a, **k))
    ctx.reap()
    assert peaks == [('train', 700)] and 'old' not in ctx.jobs and 'new' in ctx.jobs and ctx.last is not None and new['reaped']


def test_tick_measures_stops_the_newest_safely_pauses_and_resumes(ctx, monkeypatch):
    memory = {'total_mb': 1000, 'used_mb': 900, 'percent': 90.0}
    monkeypatch.setattr(resources, 'ram', lambda: dict(memory))
    monkeypatch.setattr(resources, 'process_mb', lambda pid: 321)
    paused, resumed = [], []
    monkeypatch.setattr(resources, 'can_pause', lambda: True)
    monkeypatch.setattr(resources, 'pause', lambda pid: paused.append(pid) or True)
    monkeypatch.setattr(resources, 'resume', lambda pid: resumed.append(pid) or True)
    first, second = job(ctx, 'a', started=1.0), job(ctx, 'b', started=2.0)
    assert ctx.tick() is True
    assert first['mb'] == 321 and first['peak_mb'] == 321 and second['requeue'] and second['marker'].exists()
    assert 'stopping safely' in second['log'].read_text()
    # Over the ceiling, but the newest cannot be stopped safely: nothing happens to it.
    second.update(requeue=False, marker=None)
    ctx.tick()
    assert not second['requeue']
    memory['percent'] = 82.0
    second['marker'] = ctx.reports / 'stop-b.flag'
    ctx.tick()
    assert second['paused'] and paused and 'paused until memory drops' in second['log'].read_text()
    # A pause that fails leaves the job running.
    second['paused'] = False
    monkeypatch.setattr(resources, 'pause', lambda pid: False)
    ctx.tick()
    assert not second['paused']
    second['paused'] = True
    memory['percent'] = 50.0
    ctx.tick()
    assert not second['paused'] and resumed and 'resumed' in second['log'].read_text()
    # Nothing paused, or a resume that fails: the job stays as it is.
    ctx.tick()
    second['paused'] = True
    monkeypatch.setattr(resources, 'resume', lambda pid: False)
    ctx.tick()
    assert second['paused']
    # Between the thresholds nothing changes.
    memory['percent'] = 77.0
    ctx.tick()
    assert second['paused']


def test_note_ignores_a_log_that_cannot_be_written(ctx, tmp_path):
    ctx.note({'log': tmp_path}, 'hello')  # a folder, not a file


def test_the_watcher_stops_when_closed_when_idle_and_after_an_error(tmp_path, monkeypatch):
    monkeypatch.setattr(context.time, 'sleep', lambda s: None)
    for outcome in ('idle', 'error', 'closed'):
        c = context.Context(tmp_path)
        calls = []

        def tick(c=c, outcome=outcome):
            calls.append(1)
            if outcome == 'error':
                raise RuntimeError('boom')
            if outcome == 'closed':
                c.closed = True
                return True
            return len(calls) < 2
        c.tick = tick
        c.watch()
        c.watcher.join(5)
        assert not c.watcher.is_alive() and calls
    c.closed = True
    c.watcher = None
    c.watch()
    assert c.watcher is None


def test_stop_job_skips_other_queued_jobs_and_wakes_a_paused_one(ctx, monkeypatch):
    monkeypatch.setattr(resources, 'resume', lambda pid: True)
    ctx.queue.append({'id': 'other'})
    running = job(ctx, 'a', paused=True)
    assert ctx.stop_job('a') == 'stopping' and not running['paused'] and running['marker'].exists()
    assert ctx.queue == [{'id': 'other'}]


def test_hold_job_reports_when_pausing_fails(ctx, monkeypatch):
    monkeypatch.setattr(resources, 'can_pause', lambda: True)
    monkeypatch.setattr(resources, 'pause', lambda pid: False)
    job(ctx, 'a')
    with pytest.raises(HTTPException, match='could not be paused'):
        ctx.hold_job('kind:train', True)
    monkeypatch.setattr(resources, 'resume', lambda pid: False)
    ctx.jobs['a'].update(held=True, paused=True)
    with pytest.raises(HTTPException, match='could not be paused'):
        ctx.hold_job('kind:train', False)


def test_logs_status_and_panel_for_waiting_and_unreadable_jobs(ctx):
    assert ctx.read_log({}) == '' and ctx.read_log({'log': ctx.root / 'missing.log'}) == ''
    assert ctx.job_log('train') == 'Nothing recorded yet.'
    ctx.queue.append({'id': 'q1', 'label': 'Model tests', 'reason': None})
    status = ctx.job_status()
    assert status['running'] and status['label'] == '1 job is waiting: '
    ctx.queue.clear()
    job(ctx, 'a', mb=1234)
    job(ctx, 'b', marker=False, paused=True)
    panel = ctx.job_panel({'csrf': 'tok'})
    assert 'train job' in panel and '1,234 MB' in panel and 'paused for memory' in panel


def test_a_queued_job_waits_with_its_reason_and_shows_in_the_panel(ctx, monkeypatch):
    running = job(ctx, 'a')
    ctx.queue.append({'id': 'q1', 'label': 'Model tests', 'args': ['test', 'x'], 'stoppable': True, 'kind': 'test', 'model': 'x', 'reason': None})
    monkeypatch.setattr(ctx, 'wait_reason', lambda kind, mem=None: 'All 1 job slots are in use (Settings > Jobs).')
    assert ctx.tick() is True and ctx.queue[0]['reason'].startswith('All 1 job slots')
    panel = ctx.job_panel({'csrf': 'tok'})
    assert 'Waiting #1: Model tests' in panel and 'Remove from queue' in panel
    assert ctx.job_log('train') == running['log'].read_text()[-6000:]


def test_the_test_bar_never_moves_back():
    lines = ['Model testing started: x', 'Testing 1/5: s', 'Testing 2/5: g', 'Testing 3/5: independent downturn evaluation',
             'Testing 3/5: downturn refit epoch 100 of 3417', 'Testing 3/5: downturn refit epoch 3417 of 3417',
             'Testing 3/5: past period 1 of 4 (2016-12 to 2018-11)', 'Testing 3/5: past period 4 of 4 (2022-12 to 2024-11)', 'Testing 4/5: current data', 'Testing 5/5: saving']
    seen = [context.progress_of('\n'.join(lines[:n])) for n in range(2, len(lines) + 1)]
    assert seen == sorted(seen) and seen[-1] == .8, seen


def test_the_bar_moves_through_each_earlier_period_retraining():
    base = ['Model testing started: x', 'Testing 3/5: past period 2 of 4 (2018-12 to 2020-11)']
    start = context.progress_of('\n'.join(base))
    mid = context.progress_of('\n'.join(base + ['Testing 3/5: past period 2 of 4 refit epoch 500 of 1000']))
    end = context.progress_of('\n'.join(base + ['Testing 3/5: past period 3 of 4 (2020-12 to 2022-11)']))
    assert start < mid < end and abs(mid - (start + end) / 2) < 1e-9


def test_a_clone_in_training_does_not_mark_its_source_model_as_being_tested(ctx, monkeypatch):
    source = '6710cf64' + 'a' * 24
    clone = {'label': f'Model training (clone of {source[:8]})', 'kind': 'train', 'model': None}
    monkeypatch.setattr(ctx, 'active', lambda kinds=None: [clone])
    monkeypatch.setattr(ctx, 'testing_in_training', lambda: [])
    ctx.queue = []
    assert ctx.using(source) is False, 'the clone only reads its source; the source is not being tested'
    clone['label'] = f'Model tests for {source[:8]}'
    assert ctx.using(source) is True
    clone['label'] = f'Model tests for {source[:8]} (check only, model unchanged)'
    assert ctx.using(source) is True
    ctx.queue = [{'label': 'Model tests for ' + 'b' * 8, 'model': 'b' * 32}]
    clone['label'] = 'Data update'
    assert ctx.using('b' * 32) is True and ctx.using(source) is False


def test_step_three_follows_the_slower_of_the_model_and_its_twin_and_never_jumps():
    base = ['Model testing started: x', 'Testing 1/5: s', 'Testing 2/5: g', 'Testing 3/5: independent downturn and earlier test periods (each must pass)']
    lstm = ['Testing 3/5: downturn refit epoch 1000 of 1000', 'Testing 3/5: past period 1 of 4 (2016-12 to 2018-11)',
            'Testing 3/5: past period 4 of 4 (2022-12 to 2024-11)', 'Testing 3/5: past period 4 of 4 refit epoch 1000 of 1000']
    twin = [f'TwinRefit {label} [{e}, 1000, 0.3, 0.5]' for label in ('downturn', '1', '2', '3', '4') for e in (200, 600, 1000)]
    log, seen = list(base + lstm), []
    for line in twin:
        log.append(line)
        seen.append(context.progress_of('\n'.join(log), trained=False))
    assert seen == sorted(seen), 'the bar only moves forward while the twin catches up'
    assert seen[0] == round((2 + .5 * .2) / 5, 4), 'the model has finished step 3, so the bar shows where the twin is'
    assert seen[-1] == round(3 / 5, 4) and context.progress_of('\n'.join(log + ['Testing 4/5: current data']), trained=False) == round(3 / 5, 4)
    gaps = [b - a for a, b in zip(seen, seen[1:])]
    assert max(gaps) < .05, 'small steady steps, no jump'
    noisy = base + ['Testing 3/5: past period 2 of 4 refit epoch 500 of 1000'] + ['TwinEpoch {"epoch": 1}'] * 40
    assert context.progress_of('\n'.join(noisy), trained=False) == round((2.5 + .5 * 1.5 / 4) / 5, 4), 'lines that are not steps are skipped, not read as progress'
    assert context.progress_of('\n'.join(base), trained=True) == round(.85 + .4 * .15, 4), 'a test after training fills the last 15%'


def test_training_bar_follows_the_twin_after_the_model_stops_early():
    twin = lambda n: 'TwinEpoch {"series": "twin", "n": %d, "stage": "training", "epoch": %d, "train": 1.0, "check": 1.0, "alpha": null}' % (n, n)
    running = '\n'.join(['Epoch 500/1000: training loss 1; validation loss 1', twin(400)])
    assert context.progress_of(running) == round(.4 * .85, 4), 'with both running the bar follows the one behind'
    stopped = '\n'.join(['Epoch 480/1000: training loss 1; validation loss 1', 'Stopped after 480 epochs: past the minimum', twin(700)])
    assert context.progress_of(stopped) == round(.7 * .85, 4), 'once the model stops early the twin carries the bar on'
    later = stopped + '\n' + twin(900)
    assert context.progress_of(later) > context.progress_of(stopped), 'the bar keeps moving while the twin finishes'
    both = later + '\nHybrid twin: Stopped after 900 epochs'
    assert context.progress_of(both) == .85


def test_training_bar_without_a_twin_is_the_plain_epoch_count():
    assert context.progress_of('Epoch 250/1000: training loss 1; validation loss 1') == round(.25 * .85, 4)


def test_time_left_weighs_the_test_as_most_of_a_train_and_test_job():
    assert context.seconds_left(None, 100, True) is None and context.seconds_left(.5, 10, True) is None, 'no estimate until there is enough to go on'
    trained = context.seconds_left(.85, 600, True)
    assert abs(trained - 600 * (1 - context.TRAIN_SHARE) / context.TRAIN_SHARE) <= 1, 'training done is about a sixth of the whole job'
    halfway = context.time_done(.85 + .15 * .55, True)
    assert context.TRAIN_SHARE < halfway < .7, 'two of four earlier periods done is well past the middle of the test'
    assert context.seconds_left(.5, 100, False, 'data') == 100, 'a data update is taken as steady'
    assert context.time_done(1.0, False) == 1.0 and context.time_done(0.0, False) == 0.0


class SavingProc:
    def __init__(self, code):
        self.code, self.returncode, self.pid = code, None, None

    def poll(self):
        if self.returncode is None:
            self.returncode = self.code
        return self.returncode


def test_save_for_restart_writes_down_every_job_and_the_restart_queues_them_again(tmp_path, monkeypatch):
    c = context.Context(tmp_path)
    c.closed = True
    c.reports = tmp_path / 'quality'
    c.jobs['a1'] = {'id': 'a1', 'process': SavingProc(4), 'label': 'Model training (search trial 1)', 'args': ['train', 'settings=x.json'], 'stoppable': True,
                    'kind': 'train', 'model': None, 'resume_dir': str(tmp_path / 'runtime' / 'resume' / 'a1'), 'paused': False, 'started': 0, 'log': tmp_path / 'a1.log'}
    proc = c.jobs['a1']['process']
    looks = []

    def poll():
        # Still running until it has been asked to save and has had a moment to do it.
        looks.append(1)
        if (tmp_path / 'runtime' / 'restart' / 'suspend.flag').exists() and len(looks) > 3:
            proc.returncode = 4
        return proc.returncode
    proc.poll = poll
    c.queue.append({'id': 'q1', 'label': 'Testing model b', 'args': ['test', 'b' * 32], 'stoppable': True, 'kind': 'test', 'model': 'b' * 32, 'resume_dir': None})
    result = c.save_for_restart(timeout=5)
    assert result == {'ok': True, 'saved': 1, 'finished': 0, 'late': 0, 'waiting': 1} and c.saving
    saved = json.loads((tmp_path / 'runtime' / 'restart' / 'resume.json').read_text())
    assert [j['id'] for j in saved['jobs']] == ['a1', 'q1'] and saved['jobs'][0]['saved'] is True
    after = context.Context(tmp_path)
    after.closed = True
    assert after.queue == [], 'merely building a Context (as the visitor processes do when they import the app) puts nothing back'
    after.resume_saved()
    assert [q['id'] for q in after.queue] == ['a1', 'q1'] and after.queue[0]['resume_dir'].endswith('a1')
    assert after.queue[0]['reason'] == 'Carrying on after the server restart.'
    assert not (tmp_path / 'runtime' / 'restart' / 'suspend.flag').exists() and not (tmp_path / 'runtime' / 'restart' / 'resume.json').exists()


def test_save_for_restart_waits_for_a_data_update():
    import tempfile, pathlib
    root = pathlib.Path(tempfile.mkdtemp())
    c = context.Context(root)
    c.closed = True
    c.jobs['d'] = {'id': 'd', 'process': type('P', (), {'poll': lambda self: None, 'returncode': None})(), 'kind': 'data', 'label': 'Data update'}
    assert c.save_for_restart(timeout=1)['ok'] is False and not c.saving



def test_only_the_serving_admin_app_carries_on_saved_jobs(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from marketmirror.web.api import create_app
    started = []
    monkeypatch.setattr(context.Context, 'start_background', lambda self: started.append(self))
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool
    from marketmirror.database.repository import Repository
    r = Repository(create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool))
    r.initialize()
    app = create_app(r)
    assert started == [], 'building the app starts nothing'
    with TestClient(app):
        assert started == [app.state.admin] and app.state.admin.repo is r
    public = create_app(r, admin=False)
    with TestClient(public):
        assert len(started) == 1, 'a visitor process never touches saved jobs'


def test_the_bar_finds_the_start_in_use_even_when_it_has_scrolled_far_back():
    filler = '\n'.join(f'Epoch {n}/1000: training loss 1; validation loss 1' for n in range(1, 900))
    twin = lambda n: 'TwinEpoch {"series": "twin", "n": %d, "stage": "training", "epoch": %d, "train": 1.0, "check": 1.0, "alpha": null}' % (n, n)
    log = 'Start 1 of 5: seed 1\nHybrid twin: Start 1 of 5: seed 1\nStopped after 1000 epochs: x\nStart 3 of 5: seed 3\nHybrid twin: Start 3 of 5: seed 3\n' + filler + '\n' + twin(950)
    tail = log[-20000:]
    assert 'Start 3 of 5' not in tail
    marks = context.start_marks(log)
    assert marks == 'Start 3 of 5: seed 3\nHybrid twin: Start 3 of 5: seed 3\n'
    bar = context.progress_of(marks + tail)
    assert bar == round(.85 * (2 + 899 / 1000) / 5, 4), 'start 3 of 5, the model behind its twin'
