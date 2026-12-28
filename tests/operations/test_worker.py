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
