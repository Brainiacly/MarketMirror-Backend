# /tests/test_page_admin_models.py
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

def test_model_inventory_cleanup_autosave_and_preview(tmp_path,monkeypatch):
    import numpy as np
    from filelock import FileLock
    from marketmirror import automation,training_sessions
    from marketmirror.checkpoints import CheckpointStore
    from marketmirror.forecast import train
    from marketmirror.sql import read
    repo=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool));repo.initialize();auth.bootstrap(repo,'FixtureOnlyPassword2026!')
    app=FastAPI();app.state.repo=repo;app.include_router(admin_router(tmp_path));client=TestClient(app)
    assert client.get('/admin/forecast-preview/unknown').status_code==401
    client.post('/admin/login',data={'username':'admin','password':'FixtureOnlyPassword2026!','code':fresh_code()},follow_redirects=False)
    ids=[c*32 for c in 'abcde'];active,rollback,chosen,unused,interrupted=ids
    for version,state in zip(ids[:4],('approved','retired','candidate','rejected')):
        repo.candidate(dict(id=version,state=state,metadata_json={'eligible':state=='approved'},artifact='unused'))
    store=CheckpointStore(tmp_path,chosen)
    train(np.random.default_rng(7).normal(.001,.002,(130,3)),epochs=2,checkpoint=store,context={'features':['home','rent','stock']})
    CheckpointStore(tmp_path,interrupted)
    repo.store_forecast([dict(model_id=chosen,region='San Diego, CA',month='2027-01',home=300000.,rent=1500.,stock=.01)])
    page=client.get('/admin').text;token=re.search(r'name="token" value="([^"]+)"',page).group(1)
    def post(action,**data):return client.post('/admin/'+action,data={'token':token,**data},follow_redirects=False)
    assert 'Saved models' in page and 'View checkpoints / advanced resume' not in page
    assert client.get('/admin/forecast-preview/unknown').status_code==404
    assert 'January 2027' in client.get('/admin/forecast-preview/'+chosen).text
    assert 'No stored forecasts' in client.get('/admin/forecast-preview/'+unused).text
    assert client.post('/admin/save-training',data={'token':token,'epochs':'501','hidden':'48'},headers={'X-MM-Autosave':'1'}).json()=={'saved':True}
    assert automation.load(repo,'manual_training')['epochs']==501
    assert post('select-training',run=unused).status_code==422
    assert post('select-training',run=chosen).status_code==303
    assert training_sessions.selected(repo)['run']==chosen
    assert automation.load(repo,'manual_training')['hidden']==16
    assert post('cleanup-models',**{'delete_'+unused:'1'}).status_code==422
    for version in (active,rollback,chosen):
        assert post('cleanup-models',confirm='1',**{'delete_'+version:'1'}).status_code==422
    with FileLock(str(tmp_path/'runtime/model-pipeline.lock')):
        assert post('cleanup-models',confirm='1',purge='1').status_code==409
        assert post('clear-selection').status_code==409
    assert post('cleanup-models',confirm='1',**{'delete_'+unused:'1'}).status_code==303
    assert post('cleanup-models',confirm='1',purge='1').status_code==303
    assert not (tmp_path/'runtime/checkpoints'/interrupted).exists()
    assert {m['id'] for m in repo.rows(read.model_rows())}=={active,rollback,chosen}
    assert post('clear-selection').status_code==303
    assert post('cleanup-models',confirm='1',purge='1').status_code==303
    assert {m['id'] for m in repo.rows(read.model_rows())}=={active,rollback}
    repo.engine.dispose()


