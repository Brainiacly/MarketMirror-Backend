# /tests/test_page_admin_deployment.py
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

def test_admin_version_actions_and_status(tmp_path,monkeypatch):
    monkeypatch.setattr('marketmirror.prepared_market.preflight_candidate',lambda *a,**kw: {})
    repo=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool));repo.initialize();auth.bootstrap(repo,'FixtureOnlyPassword2026!')
    for name,state,eligible in [('old','retired',True),('live','approved',True),('good','candidate',True),('bad','candidate',False)]:
        repo.candidate(dict(id=name,state=state,metadata_json={'eligible':eligible,'admin_tested':True,'protocol':'five-v1','baseline_policy':'training-geometric-drift-v1','methods':{}},artifact='unused'))
    app=FastAPI();app.state.repo=repo;app.include_router(admin_router(tmp_path));client=TestClient(app)
    client.post('/admin/login',data={'username':'admin','password':'FixtureOnlyPassword2026!','code':fresh_code()},follow_redirects=False)
    response=client.get('/admin');assert 'good' in response.text and 'bad' in response.text and 'Rollback' in response.text
    token=re.search(r'name="token" value="([^"]+)"',response.text).group(1)
    assert client.post('/admin/transition',data={'token':token,'version':'bad','action':'approve'}).status_code==422
    assert client.post('/admin/transition',data={'token':token,'version':'good','action':'approve'},follow_redirects=False).status_code==303
    assert client.post('/admin/transition',data={'token':token,'version':'old','action':'rollback'},follow_redirects=False).status_code==303
    assert client.post('/admin/password',data={'token':token,'old':'wrong','new':'GoodPassword123!'}).status_code==400
    assert client.post('/admin/unknown',data={'token':token}).status_code==404
    assert client.post('/admin/train',data={'token':token,'epochs':'bad'}).status_code==422
    proc=Mock(returncode=0);proc.poll.return_value=0;popen=Mock(return_value=proc);monkeypatch.setattr('marketmirror.admin.subprocess.Popen',popen)
    for _ in range(2):assert client.post('/admin/refresh',data={'token':token},follow_redirects=False).status_code==303
    assert 'Finished (exit 0)' in client.get('/admin').text
    repo.engine.dispose()


