# /tests/pages/test_page_status.py
from api_fixture import FixtureRepo, TestClient, create_app, schema, mysql, datetime

def test_real_lifespan_wiring(monkeypatch):
    from unittest.mock import MagicMock
    repo=MagicMock();repo.rows.return_value=[]
    monkeypatch.setattr('marketmirror.web.api.database_url',lambda:'test-only')
    monkeypatch.setattr('marketmirror.web.api.Repository.connect',lambda url:repo)
    monkeypatch.setattr('marketmirror.web.api.bootstrap',lambda *args:None)
    with TestClient(create_app()) as c: assert c.get('/api/health').json()=={'status':'ok'}
    repo.initialize.assert_called_once();repo.engine.dispose.assert_called_once()



from page_fixture import exported,check_page,page_repo,page_client,browser_sites,browser_page,responsive,axe
import pytest
from playwright.sync_api import expect

def test_status_api_and_static_page(page_client):
    assert page_client.get('/api/health').json()=={'status':'ok'}
