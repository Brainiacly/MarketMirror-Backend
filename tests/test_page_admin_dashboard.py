# /tests/test_page_admin_dashboard.py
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

def test_database_admin(tmp_path,monkeypatch):
    repo=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool));repo.initialize()
    auth.bootstrap(repo,'FixtureOnlyPassword2026!');auth.bootstrap(repo,'DoNotOverwrite')
    account=repo.rows(select(admins))[0];assert account['password_hash']!='FixtureOnlyPassword2026!' and auth.password_matches('FixtureOnlyPassword2026!',account['password_hash'])
    app=FastAPI();app.state.repo=repo;app.include_router(admin_router(tmp_path));client=TestClient(app)
    assert client.get('/admin',follow_redirects=False).status_code==303
    assert client.get('/admin/logs/tests').status_code==401
    assert client.get('/admin/automatic-settings').status_code==401
    assert client.get('/admin/login').status_code==200
    assert client.post('/admin/login',data={'username':'admin','password':'wrong','code':fresh_code()}).status_code==401
    assert client.post('/admin/login',data={'username':'admin','password':'FixtureOnlyPassword2026!','code':fresh_code()},follow_redirects=False).status_code==303
    response=client.get('/admin');assert response.status_code==200 and 'Not started' in response.text and 'Continue selected model' not in response.text and 'Train new model' in response.text
    search=client.get('/admin/automatic-settings')
    assert search.status_code==200 and 'Automatic Set Settings' in search.text and '<progress' in search.text
    # Data and training status must precede their advanced configuration.
    assert response.text.index('class="training-monitor data-monitor"') < response.text.index('class="gap-settings"')
    assert response.text.index('class="training-monitor run-monitor"') < response.text.index('id="manual-training-form"')
    assert 'class="admin-log-links"' in response.text
    token=re.search(r'name="token" value="([^"]+)"',response.text).group(1)
    assert client.get('/admin/logs/tests').text=='No report yet.'
    assert client.get('/admin/logs/nope').status_code==404
    assert client.post('/admin/run-all',data={'token':'wrong'}).status_code==403
    assert client.post('/admin/run-all',content='x'*8193).status_code==400
    process=Mock();process.poll.return_value=None;process.returncode=0
    popen=Mock(return_value=process);monkeypatch.setattr('marketmirror.admin.subprocess.Popen',popen)
    assert client.post('/admin/run-all',data={'token':token},follow_redirects=False).status_code==303
    assert popen.call_args.kwargs['env']['MM_TEST_MODE']=='full'
    assert client.post('/admin/run-all',data={'token':token}).status_code==409
    assert client.post('/admin/train',data={'token':token,'epochs':'2'},follow_redirects=False).status_code==303
    assert 'marketmirror.pipeline_cli' in popen.call_args.args[0]
    import json
    assert json.loads(popen.call_args.args[0][-1])['hidden']==32
    assert 'name="learning_rate"' in response.text and 'name="feature_cpi"' in response.text
    assert client.post('/admin/train',data={'token':token,'learning_rate':'NaN'}).status_code==422
    assert client.post('/admin/train',data={'token':token,'feature_bad':'1'}).status_code==422
    assert client.get('/admin/logs/tests',headers={'accept':'text/html'}).text.count('aria-label="Main"')==1
    assert client.get('/admin/progress/pipeline').status_code==200
    assert client.get('/admin/progress/pipeline?embedded=true').status_code==200
    assert client.get('/admin/progress/unknown').status_code==404
    (tmp_path/'runtime/quality/pipeline.log').write_text('Pipeline started: all\nChecking cpi\nTraining inputs: home, rent, stock\nEpoch 1/10: training loss 0.5; validation loss 0.7\nEpoch 2/10: training loss 0.4; validation loss 0.8\nEarly stopping at epoch 2; best epoch 1; best validation loss 0.700000')
    assert 'best epoch 1' in client.get('/admin/progress/pipeline').text
    assert client.post('/admin/train',data={'token':token,'epochs':'-1'}).status_code==422
    reports=tmp_path/'runtime'/'quality';(reports/'requirements-history.log').write_text('Requirement history')
    assert client.get('/admin/logs/requirements').text=='Requirement history'
    assert client.post('/admin/password',data={'token':token,'old':'FixtureOnlyPassword2026!','new':'DifferentPassword!'},follow_redirects=False).status_code==303
    assert repo.rows(select(admin_sessions))==[]
    assert client.post('/admin/login',data={'username':'admin','password':'DifferentPassword!','code':fresh_code()},follow_redirects=False).status_code==303
    token=re.search(r'name="token" value="([^"]+)"',client.get('/admin').text).group(1)
    assert client.post('/admin/logout',data={'token':token},follow_redirects=False).status_code==303
    assert client.get('/admin/logs/tests').status_code==401
    repo.engine.dispose()


