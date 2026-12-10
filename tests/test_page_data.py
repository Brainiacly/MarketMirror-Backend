# /tests/test_page_data.py
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from marketmirror.repository import Repository, now
from marketmirror.api import create_app
from marketmirror.data_viewer import dataset
from marketmirror import data_viewer,training_monitor
from fastapi.testclient import TestClient

def test_monthly_viewer_uses_verified_values_and_labels(monkeypatch):
    repo=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool));repo.initialize()
    for key,region,value in [('home','San Diego, CA',300000),('rent','San Diego, CA',1800),('stock','US',.005)]:
        repo.replace(dict(key=key,url='https://example.com',retrieved_at=now(),sha256='a'*64),[dict(source=key,region=region,month='2020-01',value=value)])
    monkeypatch.setattr(data_viewer,'published',lambda _: {'estimates':{'rent':{'2020-01':{'value':999,'method':'lstm'},'2020-02':{'value':1850,'method':'lstm'}}}})
    result=dataset(repo);assert result['rent']['2020-01']==(1800.,'Verified');assert result['rent']['2020-02']==(1850.,'LSTM estimate')
    with TestClient(create_app(repo)) as client:
        response=client.get('/api/public/monthly?year=2020&source=rent')
        assert response.status_code==200
        assert response.json()['months'][1]['values']['rent']=={'value':1850.,'kind':'LSTM estimate'}
        formulas=client.get('/api/public/formulas').json()['formulas']
        assert any(row['name']=='Portfolio growth' for row in formulas)
        stock=client.get('/api/public/monthly?year=2020&source=stock').json()
        assert stock['months'][0]['values']['stock']=={'value':.5,'kind':'Verified'}
        assert any(row['key']=='rent' and row['unit']=='USD/month' for row in stock['series'])
    repo.engine.dispose()



from page_fixture import exported,check_page,page_repo,page_client,browser_sites,browser_page,responsive
import pytest

def test_monthly_public_json_and_static_page(page_client):
    r=page_client.get('/api/public/monthly?year=2020&source=stock');assert r.status_code==200;d=r.json();assert len(d['months'])==12 and d['months'][0]['values']['stock']=={'value':.3,'kind':'Verified'};assert page_client.get('/api/public/monthly?source=invalid').status_code==422

@pytest.mark.browser
@pytest.mark.parametrize('engine',['chromium','firefox','webkit'])
def test_browser_data(browser_sites,engine):
    with browser_page(engine) as page:
        page.goto(browser_sites[0]+'data.html?year=2020&source=home');page.get_by_text('Monthly data loaded.',exact=True).wait_for();assert page.locator('#dataSource').input_value()=='home';assert '300,000.00' in page.locator('#publicContent').inner_text();page.locator('#dataSource').select_option('stock');page.locator('#dataFilters button').click();page.get_by_text('0.30 · Verified',exact=True).first.wait_for();responsive(page)


def test_public_data_markup(exported):
    check_page(exported,'data.html')
