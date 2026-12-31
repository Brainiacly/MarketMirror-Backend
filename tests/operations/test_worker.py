# /tests/operations/test_worker.py
"""Scheduler tests use isolated SQLite and controlled time; no network downloads."""
from datetime import datetime, timezone, timedelta
from unittest.mock import Mock
from sqlalchemy import create_engine
import pytest
from marketmirror.operations import automation
from marketmirror.operations import worker
from marketmirror.database.repository import Repository

NOW=datetime(2026,12,4,12,tzinfo=timezone.utc)

@pytest.fixture
def repo():
    r=Repository(create_engine('sqlite://')); r.initialize()
    yield r
    r.engine.dispose()


def test_persistent_policy_and_due(repo,monkeypatch):
    monkeypatch.setattr(automation,'utcnow',lambda:NOW)
    assert automation.policy(repo)==automation.DEFAULTS|{'time_zone':'America/Los_Angeles'}
    # Midnight in San Diego on the 20th is 08:00 UTC in winter.
    assert automation.due_at(automation.policy(repo),{},NOW)==NOW.replace(day=20,hour=8)
    automation.save_policy(repo,{'download':'1','train':'1','month_day':'4'})
    assert automation.policy(repo)==(automation.DEFAULTS|{'month_day':4,'time_zone':'America/Los_Angeles'})
    assert automation.due_at(automation.policy(repo),{'checked_at':NOW.isoformat()},NOW)==NOW.replace(year=2027,month=1,hour=8)
    automation.save_policy(repo,{'download':'1','month_day':'4','time_zone':'UTC'})
    assert automation.due_at(automation.policy(repo),{'checked_at':NOW.isoformat()},NOW)==NOW.replace(year=2027,month=1,hour=0)
    with pytest.raises(ValueError): automation.save_policy(repo,{'month_day':'4','time_zone':'Nowhere/Else'})
    automation.save_policy(repo,{'month_day':'4'})
    assert automation.due_at(automation.policy(repo),{},NOW) is None
    with pytest.raises(ValueError): automation.save_policy(repo,{'month_day':'invalid'})


def test_tick_waits_until_due(repo,monkeypatch):
    monkeypatch.setattr(automation,'utcnow',lambda:NOW)
    update=Mock();monkeypatch.setattr(worker.pipeline,'update_data',update)
    assert worker.tick(repo,NOW,print) is False and not update.called


def test_tick_updates_then_trains_only_on_changed_data(repo,monkeypatch):
    later=NOW.replace(day=21);monkeypatch.setattr(automation,'utcnow',lambda:later)
    prints=iter(['a','b','b','b'])
    monkeypatch.setattr(automation,'fingerprint',lambda repo,features:next(prints))
    calls=[];monkeypatch.setattr(worker.pipeline,'update_data',lambda repo,progress:calls.append('update'))
    monkeypatch.setattr(worker.pipeline,'train',lambda repo,epochs,progress,*a,**k:calls.append(('train',epochs)))
    assert worker.tick(repo,NOW,print) is True and calls==['update',('train',None)]
    state=automation.load(repo,'state');assert state['trained_at']==later.isoformat() and state['checked_at']==later.isoformat()
    # Data unchanged at the next due date: no training.
    monkeypatch.setattr(automation,'utcnow',lambda:later.replace(month=1,year=2027,day=21));calls.clear();messages=[]
    assert worker.tick(repo,NOW,messages.append) is True and calls==['update'] and 'skipped' in messages[-1]


def test_tick_respects_training_switch(repo,monkeypatch):
    monkeypatch.setattr(automation,'utcnow',lambda:NOW.replace(day=21))
    automation.save_policy(repo,{'download':'1','month_day':'20'})
    values=iter(['a','b']);monkeypatch.setattr(automation,'fingerprint',lambda repo,features:next(values))
    monkeypatch.setattr(worker.pipeline,'update_data',lambda repo,progress:None)
    train=Mock();monkeypatch.setattr(worker.pipeline,'train',train)
    assert worker.tick(repo,NOW,print) is True and not train.called


def test_website_health(monkeypatch):
    class Response:
        status=200
        def __enter__(self):return self
        def __exit__(self,*a):return False
    monkeypatch.setattr(worker,'urlopen',lambda url,timeout:Response());assert worker.website_ready()
    def down(url,timeout):raise OSError()
    monkeypatch.setattr(worker,'urlopen',down);assert not worker.website_ready()


def test_run_loop_records_failures_and_stops(tmp_path,monkeypatch):
    monkeypatch.setattr(worker,'ROOT',tmp_path)
    ready=iter([False,True,True,True]);monkeypatch.setattr(worker,'website_ready',lambda:next(ready))
    repo=Mock();monkeypatch.setattr(worker,'Repository',Mock(connect=Mock(return_value=repo)));monkeypatch.setattr(worker,'database_url',lambda:'x')
    outcomes=iter([worker.Timeout('lock'),RuntimeError('boom')])
    def tick(r,ready_at,progress):raise next(outcomes)
    monkeypatch.setattr(worker,'tick',tick)
    sleeps=[]
    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps)>=3:raise KeyboardInterrupt
    monkeypatch.setattr(worker.time,'sleep',sleep)
    with pytest.raises(KeyboardInterrupt):worker.run()
    log=(tmp_path/'runtime'/'quality'/'pipeline.log').read_text()
    assert 'Another job is running' in log and 'boom' in log
    repo.event.assert_called_once();repo.engine.dispose.assert_called_once()


def test_tick_waits_for_held_revisions_and_the_cleanup_runs_after(repo,monkeypatch):
    monkeypatch.setattr(automation,'utcnow',lambda:NOW.replace(day=21))
    values=iter(['a','b']);monkeypatch.setattr(automation,'fingerprint',lambda repo,features:next(values))
    monkeypatch.setattr(worker.pipeline,'update_data',lambda repo,progress:None)
    monkeypatch.setattr(worker.pipeline,'held_message',lambda repo:'1 data revision is held for review.')
    monkeypatch.setattr(repo,'rows',lambda q:[{'key':'home'}])
    said=[]
    assert worker.tick(repo,NOW,said.append) is True and said==['Scheduled training waits: 1 data revision is held for review.']
    from marketmirror.forecasting import model_files
    from marketmirror.operations import backup_tools
    monkeypatch.setattr(backup_tools,'daily_backup',lambda:None)
    monkeypatch.setattr(model_files,'run_cleanup',lambda repo:['a'*32,'b'*32]);said.clear()
    worker.background(repo,said.append);assert said==['Model cleanup deleted 2 model(s)']
    monkeypatch.setattr(model_files,'run_cleanup',lambda repo:[]);said.clear()
    worker.background(repo,said.append);assert said==[]
    monkeypatch.setattr(model_files,'run_cleanup',lambda repo:(_ for _ in ()).throw(ValueError('settings unreadable')))
    worker.background(repo,said.append);assert said==['Model cleanup skipped: settings unreadable']


def test_run_loop_checks_the_site_each_minute_then_runs_the_jobs(tmp_path,monkeypatch):
    monkeypatch.setattr(worker,'ROOT',tmp_path)
    ready=iter([True,False,True]);monkeypatch.setattr(worker,'website_ready',lambda:next(ready))
    repo=Mock();monkeypatch.setattr(worker,'Repository',Mock(connect=Mock(return_value=repo)));monkeypatch.setattr(worker,'database_url',lambda:'x')
    done=[];monkeypatch.setattr(worker,'tick',lambda r,ready_at,progress:done.append('tick'));monkeypatch.setattr(worker,'background',lambda r,progress:done.append('clean'))
    sleeps=[]
    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps)>=2:raise KeyboardInterrupt
    monkeypatch.setattr(worker.time,'sleep',sleep)
    with pytest.raises(KeyboardInterrupt):worker.run()
    assert done==['tick','clean'] and sleeps==[60,60]


class Stop(Exception):
    pass


@pytest.mark.parametrize('name',['marketmirror.operations.worker','marketmirror.operations.scheduled_tests'])
def test_the_runners_start_their_loop_when_run_as_programs(name,monkeypatch):
    import runpy,time,urllib.request
    monkeypatch.setattr(urllib.request,'urlopen',lambda *a,**k:(_ for _ in ()).throw(OSError('site not up')))
    monkeypatch.setattr(worker,'urlopen',urllib.request.urlopen)
    monkeypatch.setattr(time,'sleep',lambda s:(_ for _ in ()).throw(Stop()))
    with pytest.raises(Stop):
        runpy.run_module(name,run_name='__main__')


def test_weekly_tests_wait_for_a_running_test_and_skip_a_slot_already_done(repo,tmp_path,monkeypatch):
    from filelock import FileLock
    from marketmirror.operations import scheduled_tests as weekly
    monkeypatch.setattr(weekly,'ROOT',tmp_path)
    report=tmp_path/'runtime'/'quality';report.mkdir(parents=True)
    ran=[];runner=lambda *a,**k:ran.append(1) or Mock(returncode=0)
    with FileLock(str(report/'test-run.lock')):
        assert weekly.tick(repo,NOW,runner) is False and ran==[]
    # The lock file left behind after a run does not stop the next one.
    assert weekly.tick(repo,NOW,runner) is True and ran==[1]
    # Another runner saved this slot while this one waited for the scheduler lock.
    slot=automation.weekly_slot(automation.policy(repo),NOW).isoformat()
    real=automation.load
    calls=[]
    def load(r,key):
        if key=='weekly_tests':calls.append(key)
        return {} if calls==['weekly_tests'] and key=='weekly_tests' else real(r,key)
    monkeypatch.setattr(automation,'load',load)
    assert real(repo,'weekly_tests')['slot']==slot and weekly.tick(repo,NOW,runner) is False and ran==[1]
    monkeypatch.setattr(automation,'load',real)
    assert weekly.tick(repo,NOW,runner) is False
    (report/'test-run.lock').unlink()
    assert weekly.tick(repo,NOW+timedelta(days=7),lambda *a,**k:Mock(returncode=1)) is True


def test_weekly_runner_loop_records_errors(monkeypatch):
    from marketmirror.operations import scheduled_tests as weekly
    ready=iter([False,True,True,True,True]);monkeypatch.setattr(worker,'website_ready',lambda:next(ready))
    repo=Mock();monkeypatch.setattr(weekly,'Repository',Mock(connect=Mock(return_value=repo)));monkeypatch.setattr(weekly,'database_url',lambda:'x')
    outcomes=iter([weekly.Timeout('busy'),RuntimeError('boom'),None])
    def tick(r,now):
        outcome=next(outcomes)
        if outcome:raise outcome
    monkeypatch.setattr(weekly,'tick',tick)
    sleeps=[]
    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps)>=4:raise Stop()
    monkeypatch.setattr(weekly.time,'sleep',sleep)
    with pytest.raises(Stop):weekly.run()
    repo.event.assert_called_once_with('failed','Weekly test runner error: RuntimeError');repo.engine.dispose.assert_called_once()


def test_pipeline_command_runs_indicators_and_publish_and_starts_as_a_program(monkeypatch):
    import runpy,sys
    from marketmirror.operations import pipeline_cli,pipeline
    repo=Mock();monkeypatch.setattr(pipeline_cli,'Repository',Mock(connect=Mock(return_value=repo)));monkeypatch.setattr(pipeline_cli,'database_url',lambda:'x')
    done=[]
    monkeypatch.setattr(pipeline,'update_indicators',lambda repo,progress,stop,force=False,only=None:done.append(('indicators',only)))
    monkeypatch.setattr(pipeline,'publish',lambda repo,progress:done.append(('publish',None)))
    assert pipeline_cli.main(['indicators','indicators=yield10'])==0 and pipeline_cli.main(['publish'])==0
    assert done==[('indicators',['yield10']),('publish',None)]
    import marketmirror.core.config as config
    monkeypatch.setattr(config,'database_url',lambda test=False:(_ for _ in ()).throw(SystemExit(7)))
    monkeypatch.setattr(sys,'argv',['pipeline_cli','publish'])
    with pytest.raises(SystemExit):
        runpy.run_module('marketmirror.operations.pipeline_cli',run_name='__main__')


def test_the_background_check_makes_the_daily_backup_and_reports_a_failure(repo,monkeypatch,tmp_path):
    from marketmirror.forecasting import model_files
    from marketmirror.operations import backup_tools
    monkeypatch.setattr(model_files,'run_cleanup',lambda repo:[])
    monkeypatch.setattr(backup_tools,'daily_backup',lambda:tmp_path/'20261230T010000000000.sql')
    said=[];worker.background(repo,said.append)
    assert said==['Daily backup 20261230T010000000000.sql made: the database changed since the last backup']
    monkeypatch.setattr(backup_tools,'daily_backup',lambda:(_ for _ in ()).throw(OSError('disk full')))
    said.clear();worker.background(repo,said.append)
    assert said==['Daily backup failed: OSError: disk full']


def test_the_idle_worker_and_scheduled_tests_do_not_load_pytorch():
    import subprocess, sys
    code = 'import sys, marketmirror.operations.worker, marketmirror.operations.scheduled_tests; print("torch" in sys.modules)'
    out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=120)
    assert out.stdout.strip() == 'False', out.stderr[-500:]
