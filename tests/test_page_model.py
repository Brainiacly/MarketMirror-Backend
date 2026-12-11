# /tests/test_page_model.py
from api_fixture import FixtureRepo, TestClient, create_app, schema, mysql, datetime

def test_forecast_comparison_and_public_model():
    import pandas as pd
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool
    from marketmirror.repository import Repository,now
    from marketmirror.sql.schema import observations
    from sqlalchemy import delete
    repo=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool));repo.initialize()
    for key,region,value in [('home','San Diego, CA',300000),('rent','San Diego, CA',1500),('stock','US',.005),('cpi','US',100),('rate30','US',5),('rate15','US',4)]:
        months=pd.period_range('2009-01',periods=145,freq='M')
        repo.replace(dict(key=key,url='https://example.com',retrieved_at=now(),sha256='a'*64),[dict(source=key,region=region,month=str(m),value=value*(1.002**i) if key=='cpi' else value) for i,m in enumerate(months)])
    repo.candidate(dict(id='approved',state='approved',metadata_json={'eligible':True,'metrics':[.1,.2,.3],'last_month':'2021-01'},artifact='unused'))
    repo.store_forecast([dict(model_id='approved',region='San Diego, CA',month=str(m),home=310000,rent=1600,stock=.005) for m in pd.period_range('2021-02',periods=12,freq='M')])
    with TestClient(create_app(repo)) as client:
        assert client.get('/api/public/overview').json()['model']['id']=='approved'
        s=dict(city='San Diego, CA',year=2020,years=2,cash=80000)
        assert client.post('/api/compare',json=s).status_code==422  # legacy forecasts cannot publish
        assert client.post('/api/compare',json=s|{'years':1}).status_code==200
        with repo.engine.begin() as c:c.execute(delete(observations).where(observations.c.source=='cpi',observations.c.month=='2020-06'))
        r=client.post('/api/compare',json=s|{'years':1});assert r.status_code==422
        assert 'qualified reconstruction' in r.json()['detail']
    repo.engine.dispose()



from page_fixture import exported,check_page,page_repo,page_client,browser_sites,browser_page,responsive
import pytest

def test_model_public_json_and_static_page(page_client):
    d=page_client.get('/api/public/overview').json();assert d['model'] is None and len(d['sources'])==10 and not {'gas','dollar','treasury10'} & {s['key'] for s in d['sources']};assert all(s['counts']['Verified']==25 for s in d['sources']);assert all('artifact' not in s for s in d['sources'])

@pytest.mark.browser
@pytest.mark.parametrize('engine',['chromium','firefox','webkit'])
def test_browser_model(browser_sites,engine):
    with browser_page(engine) as page:
        page.goto(browser_sites[0]+'model.html');page.get_by_text('Model and data loaded.',exact=True).wait_for();assert page.locator('.coverage-item').count()==10;page.locator('.coverage-item summary').first.click();assert page.locator('.coverage-item table').first.is_visible();assert '12/12' in page.locator('.coverage-item').first.inner_text();responsive(page)


def test_public_model_markup(exported):
    check_page(exported,'model.html')
