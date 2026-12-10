# /tests/test_page_admin_auto_settings.py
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

def test_database_admin_automatic_settings_launch(tmp_path,monkeypatch):
    repo=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool));repo.initialize()
    auth.bootstrap(repo,'FixtureOnlyPassword2026!')
    app=FastAPI();app.state.repo=repo;app.include_router(admin_router(tmp_path));client=TestClient(app)
    assert client.post('/admin/login',data={'username':'admin','password':'FixtureOnlyPassword2026!','code':fresh_code()},follow_redirects=False).status_code==303
    response=client.get('/admin/automatic-settings');assert response.status_code==200
    token=re.search(r'name="token" value="([^"]+)"',response.text).group(1)
    process=Mock();process.poll.return_value=None
    popen=Mock(return_value=process);monkeypatch.setattr('marketmirror.admin.subprocess.Popen',popen)
    assert client.post('/admin/automatic-settings',data={'token':'wrong'}).status_code==403
    assert client.post('/admin/automatic-settings',data={'token':token},follow_redirects=False).status_code==303
    assert 'marketmirror.auto_settings' in popen.call_args.args[0]
    import json
    folder=tmp_path/'runtime'/'tuning';status=json.loads((folder/'admin-status.json').read_text())
    (folder/(status['run']+'.log')).write_text('[5/10] screen-001-seed42: validation score 0.8')
    progress=client.get('/admin/automatic-settings');assert progress.status_code==200 and '35%' in progress.text and 'Screening: 5/10' in progress.text
    assert client.post('/admin/automatic-settings',data={'token':token}).status_code==409
    repo.engine.dispose()


