# /tests/test_page_admin_training.py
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

def test_manual_training_settings_persist(tmp_path,monkeypatch):
    import json
    from html.parser import HTMLParser
    from marketmirror import automation
    from marketmirror.admin import MANUAL_SETTINGS_KEY
    from marketmirror.training_settings import TrainingSettings
    from dataclasses import asdict
    from marketmirror.pipeline import OPTIONAL_FEATURES

    class TrainingForm(HTMLParser):
        def __init__(self,html):
            super().__init__();self.fields={};self.in_form=False;self.feed(html)
        def handle_starttag(self,tag,attrs):
            a=dict(attrs)
            if tag=='form':self.in_form=a.get('action')=='/admin/train'
            if self.in_form and tag=='input' and 'name' in a:
                if a.get('type')!='checkbox' or 'checked' in a:self.fields[a['name']]=a.get('value','')
            if self.in_form and tag=='option' and 'selected' in a:self.fields['output_head']=a['value']
        def handle_endtag(self,tag):
            if tag=='form':self.in_form=False

    db=tmp_path/'training.db'
    repo=Repository(create_engine(f'sqlite:///{db}'));repo.initialize();auth.bootstrap(repo,'FixtureOnlyPassword2026!')
    def connect(repo):
        app=FastAPI();app.state.repo=repo;app.include_router(admin_router(tmp_path));client=TestClient(app)
        assert client.post('/admin/login',data={'username':'admin','password':'FixtureOnlyPassword2026!','code':fresh_code()},follow_redirects=False).status_code==303
        return client
    client=connect(repo)
    original=TrainingForm(client.get('/admin').text).fields
    token=original['token'];assert original['epochs']=='500' and original['output_head']=='linear'
    custom=dict(epochs='731',learning_rate='.0017',hidden='48',layers='2',lookback='18',output_head='leaky_relu',automatic='true',patience='23',min_epochs='17',checkpoint_recent='8',checkpoint_best='7',recovery_attempts='0',recovery_factor='.4',feature_cpi='1')
    assert client.post('/admin/save-training',data={'token':'bad',**custom}).status_code==403
    proc=Mock(returncode=0);proc.poll.return_value=0
    popen=Mock(return_value=proc);monkeypatch.setattr('marketmirror.admin.subprocess.Popen',popen)
    assert client.post('/admin/save-training',data={'token':token,**custom},follow_redirects=False).status_code==303
    assert not popen.called
    expected={'epochs':731,**asdict(TrainingSettings.from_form(custom,731)),'optional':['cpi']}
    assert automation.load(repo,MANUAL_SETTINGS_KEY)==expected
    def verify_saved(client):
        f=TrainingForm(client.get('/admin').text).fields
        for key in custom:
            if key in ('output_head','automatic') or key.startswith('feature_'):assert f[key]==custom[key]
            else:assert float(f[key])==float(custom[key])
        for key in OPTIONAL_FEATURES:
            if key!='cpi':assert 'feature_'+key not in f
        return f
    verify_saved(client)
    assert client.post('/admin/save-training',data={'token':token,**custom,'learning_rate':'NaN'}).status_code==422
    assert automation.load(repo,MANUAL_SETTINGS_KEY)==expected
    repo.engine.dispose();repo=Repository(create_engine(f'sqlite:///{db}'));client=connect(repo)
    f=verify_saved(client)
    for action,epochs,hidden in (('train','811','64'),('all','925','80')):
        custom.update(epochs=epochs,hidden=hidden)
        f.update(epochs=epochs,hidden=hidden)
        response=client.post('/admin/'+action,data=f,follow_redirects=False)
        assert response.status_code==303 and response.headers['location']=='/admin#admin-training'
        args=popen.call_args.args[0];assert args[-3]==epochs and args[-2]=='cpi'
        assert json.loads(args[-1])==asdict(TrainingSettings.from_form(custom,int(epochs)))
        f=verify_saved(client)
    assert client.post('/admin/refresh',data={'token':f['token']},follow_redirects=False).status_code==303
    verify_saved(client)
    assert automation.policy(repo)==automation.DEFAULTS
    assert client.post('/admin/reset-training',data={'token':f['token']},follow_redirects=False).status_code==303
    reset=TrainingForm(client.get('/admin').text).fields
    assert {k:v for k,v in reset.items() if k!='token'}=={k:v for k,v in original.items() if k!='token'}
    repo.engine.dispose()


