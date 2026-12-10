# /tests/test_page_admin_operations.py
from auth_fixture import fresh_code
import re
from unittest.mock import Mock
from sqlalchemy import create_engine,select
from sqlalchemy.pool import StaticPool
from fastapi import FastAPI
from fastapi.testclient import TestClient
from marketmirror.admin import admin_router
from marketmirror.repository import Repository
from marketmirror.sql.schema import admins,admin_sessions
from marketmirror import auth

def test_recovery_and_archive_actions(tmp_path,monkeypatch):
    import numpy as np
    import json
    from marketmirror.forecast import train
    from marketmirror.checkpoints import CheckpointStore
    from marketmirror.sql import read
    repo=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool));repo.initialize();auth.bootstrap(repo,'FixtureOnlyPassword2026!')
    for name,state in [('active','approved'),('candidate','candidate'),('archived','rejected')]:
        repo.candidate(dict(id=name,state=state,metadata_json={'eligible':False,'metrics':[1,2,3],'baseline':[2,1,3],'beats_baseline':False},artifact='unused'))
    repo.store_forecast([dict(model_id='archived',region='US',month='2026-01',home=1.,rent=1.,stock=.01)])
    app=FastAPI();app.state.repo=repo;app.include_router(admin_router(tmp_path));client=TestClient(app)
    client.post('/admin/login',data={'username':'admin','password':'FixtureOnlyPassword2026!','code':fresh_code()},follow_redirects=False)
    run='a'*32;store=CheckpointStore(tmp_path,run)
    train(np.random.default_rng(5).normal(.001,.002,(130,3)),epochs=2,checkpoint=store,context={'features':['home','rent','stock']})
    page=client.get('/admin').text
    for text in ['Legacy model. Not eligible for new deployment','Active forecast model','Active, previous, archived and legacy models','Home values: 1.0000 vs 2.0000 baseline']:
        assert text in page
    token=re.search(r'name="token" value="([^"]+)"',page).group(1)
    for name in ['active','candidate','unknown']:
        assert client.post('/admin/remove-rejected',data={'token':token,'version':name,'confirm':'1'}).status_code==422
    assert client.post('/admin/remove-rejected',data={'token':token,'version':'archived'}).status_code==422
    assert client.post('/admin/remove-rejected',data={'token':token,'version':'archived','confirm':'1'},follow_redirects=False).status_code==303
    assert not repo.rows(read.forecast_rows(),dict(version='archived',city='US'))
    assert 'archived' not in [r['id'] for r in repo.rows(read.model_rows())]
    assert client.post('/admin/resume',data={'token':token,'run':run,'epoch':'99','epochs':'3'}).status_code==422
    process=Mock();process.poll.return_value=None;popen=Mock(return_value=process);monkeypatch.setattr('marketmirror.admin.subprocess.Popen',popen)
    assert client.post('/admin/resume',data={'token':token,'run':run,'epoch':'2','epochs':'3','learning_rate':'.001'},follow_redirects=False).status_code==422
    popen.assert_not_called()
    assert CheckpointStore.load(tmp_path,run,2)['epoch']==2
    repo.engine.dispose()


