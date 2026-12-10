# /tests/test_page_status.py
from api_fixture import FixtureRepo, TestClient, create_app, schema, mysql, datetime

def test_real_lifespan_wiring(monkeypatch):
    from unittest.mock import MagicMock
    repo=MagicMock();repo.rows.return_value=[]
    monkeypatch.setattr('marketmirror.api.database_url',lambda:'test-only')
    monkeypatch.setattr('marketmirror.api.Repository.connect',lambda url:repo)
    monkeypatch.setattr('marketmirror.api.bootstrap',lambda *args:None)
    with TestClient(create_app()) as c: assert c.get('/api/health').json()=={'status':'ok'}
    repo.initialize.assert_called_once();repo.engine.dispose.assert_called_once()



from page_fixture import exported,check_page,page_repo,page_client,browser_sites,browser_page,responsive
import pytest
from playwright.sync_api import expect

def test_status_api_and_static_page(page_client):
    assert page_client.get('/api/health').json()=={'status':'ok'}

@pytest.mark.browser
@pytest.mark.parametrize('engine',['chromium','firefox','webkit'])
def test_browser_status(browser_sites,engine):
    with browser_page(engine) as page:
        page.goto(browser_sites[0]+'status.html');page.get_by_text('Backend reachable.',exact=False).wait_for();expect(page.locator('.coverage-item')).to_have_count(13, timeout=15000);responsive(page)


def test_public_status_markup(exported):
    check_page(exported,'status.html')
