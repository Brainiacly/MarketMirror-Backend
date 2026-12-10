# /tests/test_page_admin_gaps.py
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

def test_browser_gap_controls(tmp_path,monkeypatch):
    repo=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool));repo.initialize();auth.bootstrap(repo,'FixtureOnlyPassword2026!')
    app=FastAPI();app.state.repo=repo;app.include_router(admin_router(tmp_path));client=TestClient(app)
    assert client.post('/admin/gap-train',data={'epochs':'100'}).status_code==401
    client.post('/admin/login',data={'username':'admin','password':'FixtureOnlyPassword2026!','code':fresh_code()},follow_redirects=False)
    html=client.get('/admin').text;token=re.search(r'name="token" value="([^"]+)"',html).group(1)
    assert 'Train / resume gaps' in html and 'Start fresh gap attempt' in html
    proc=Mock(returncode=0);proc.poll.return_value=0;popen=Mock(return_value=proc);monkeypatch.setattr('marketmirror.admin.subprocess.Popen',popen)
    assert client.post('/admin/gap-reset',data={'token':token,'epochs':'100'}).status_code==422
    assert client.post('/admin/gap-train',data={'token':token,'epochs':'100'},follow_redirects=False).status_code==303
    assert popen.call_args.args[0][-2:]==['gap-train','100']
    assert client.post('/admin/gap-reset',data={'token':token,'epochs':'100','confirm_reset':'1'},follow_redirects=False).status_code==303
    assert popen.call_args.args[0][-2:]==['gap-reset','100']
    assert client.get('/admin/progress/gaps?embedded=true').status_code==200
    assert client.post('/admin/predict-resume',data={'token':token,'version':'a'*32,'epochs':'50'},follow_redirects=False).status_code==303
    assert popen.call_args.args[0][-3:]==['predict-resume','50','a'*32]
    repo.engine.dispose()


