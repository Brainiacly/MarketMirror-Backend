# /tests/test_page_comparison.py
from api_fixture import FixtureRepo, TestClient, create_app, schema, mysql, datetime

def test_api():
    repo=FixtureRepo()
    with TestClient(create_app(repo)) as c:
        s=dict(city='San Diego, CA',year=2020,years=2,cash=80000)
        for route in ('/', '/learn', '/help', '/model', '/status', '/calculations', '/data/view', '/problem', '/static/app.mjs', '/static/ui.mjs', '/static/core.mjs'):
            assert c.get(route).status_code == 404
        assert c.get('/api/health').json()['status']=='ok'
        assert c.get('/api/data').json()['coverage']['San Diego, CA'][0]=='2020-01'
        assert c.post('/api/defaults',json=s).json()['home']==300000
        r=c.post('/api/compare',json=s); assert r.status_code==200, r.text;assert len(r.json()['yearly'])==2;assert len(r.json()['monthly'])==24
        for patch in [dict(cash=-1),dict(cash=0),dict(city='invalid'),dict(year=1800),dict(years=0),dict(loan='foo'),dict(term=20),dict(unknown=True),dict(year=2022),dict(years=3)]:assert c.post('/api/compare',json=s|patch).status_code==422
        assert c.post('/api/defaults',json=s|dict(year=2000)).status_code==422
        assert c.post('/api/feedback',json={'answer':'yes'}).status_code==201
        assert c.post('/api/feedback',json={'answer':'yes','email':'x'}).status_code==422
    assert repo.answers==['yes']


def test_future_start_and_forecast_horizon():
    import pandas as pd
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool
    from marketmirror.repository import Repository,now
    repo=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool));repo.initialize()
    for key,region,value in [('home','San Diego, CA',300000),('rent','San Diego, CA',1500),('stock','US',.005),('cpi','US',100),('rate30','US',5)]:
        months=pd.period_range('2010-01','2026-09',freq='M')
        repo.replace(dict(key=key,url='https://example.com',retrieved_at=now(),sha256='a'*64),[dict(source=key,region=region,month=str(m),value=value*(1.002**i) if key=='cpi' else value) for i,m in enumerate(months)])
    repo.candidate(dict(id='live',state='approved',metadata_json={'eligible':True,'last_month':'2026-09'},artifact='unused'))
    repo.store_forecast([dict(model_id='live',region='San Diego, CA',month=str(m),home=310000,rent=1600,stock=.005) for m in pd.period_range('2026-10',periods=121,freq='M')])
    with TestClient(create_app(repo)) as c:
        s=dict(city='San Diego, CA',year=2027,years=10,cash=80000)
        assert c.post('/api/defaults',json=s).status_code==422
        assert c.post('/api/compare',json=s).status_code==422
    repo.engine.dispose()


def test_historical_housing_estimates_are_comparison_only():
    from marketmirror.gaps import housing_estimates
    from marketmirror import pipeline, service
    from marketmirror.repository import Repository,now
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool
    import pandas as pd
    import pytest
    e=housing_estimates({'2000-01':200000.,'2000-02':210000.},{'2000-02':2100.},{'1999-12':90.,'2000-01':100.})
    assert e['home']['1999-12']['value']==180000 and e['rent']['1999-12']['value']==1800
    assert housing_estimates({'2000-01':200000.},{'2000-02':2100.},{'1999-12':90.})=={'home':{},'rent':{}}
    repo=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool));repo.initialize()
    for key,region,start,first in [('home','San Diego, CA',300000,'2001-01'),('rent','San Diego, CA',1500,'2002-01'),('fhfa','San Diego, CA',100,'1999-01'),('stock','US',.005,'1999-01'),('cpi','US',100,'1999-01'),('rate30','US',5,'1999-01')]:
        repo.replace(dict(key=key,url='https://example.com',retrieved_at=now(),sha256='a'*64),[dict(source=key,region=region,month=str(m),value=start*(1.002**i) if key in ('home','rent','fhfa','cpi') else start) for i,m in enumerate(pd.period_range(first,'2013-01',freq='M'))])
    with TestClient(create_app(repo)) as c:
        scenario=dict(city='San Diego, CA',year=1999,years=2,cash=80000)
        result=c.post('/api/compare',json=scenario);assert result.status_code==422
        assert 'qualified reconstruction' in result.json()['detail']
        assert c.get('/api/public/overview').status_code == 200
        assert c.get('/api/data').json()['coverage']['San Diego, CA'][0]=='2002-01'
    months,_,_,_=pipeline.prepare(repo);assert months[0]=='2002-01'
    repo.engine.dispose()


def test_scope_rejects_budget_and_allows_overrides():
    with TestClient(create_app(FixtureRepo())) as client:
        s=dict(city='San Diego, CA',year=2020,years=1,cash=80000)
        assert client.post('/api/defaults',json=s).status_code==200
        assert client.post('/api/compare',json=s).status_code==200
        low=client.post('/api/compare',json=s|{'monthly_budget':100})
        assert low.status_code==422
        good=client.post('/api/compare',json=s|{'price_override':250000,'down_payment_override':30000,'rent_override':1800,'rate_override':4})
        assert good.status_code==200,good.text
        assert good.json()['down_payment']==30000 and good.json()['monthly'][0]['shared_spending']==max(good.json()['monthly'][0]['owner_cost'],good.json()['monthly'][0]['rent_cost'])


def test_public_comparison_has_no_persistence_option(monkeypatch):
    # Even a stale configuration from an earlier build cannot enable retention.
    monkeypatch.setenv('MM_RETAIN_SCENARIOS','true')
    assert 'comparison_scenarios' not in schema.metadata.tables
    assert 'scenario_results' not in schema.metadata.tables
    repo=FixtureRepo()  # deliberately offers no database write API for comparisons
    with TestClient(create_app(repo)) as c:
        s=dict(city='San Diego, CA',year=2020,years=1,cash=80000)
        assert c.post('/api/compare',json=s).status_code==200
    assert not repo.answers


def test_comparison_options_respect_interior_gap_and_loan_origination():
    import pandas as pd
    from marketmirror.service import comparison_year_limits
    months=pd.period_range('2015-01','2027-09',freq='M').astype(str).tolist()
    data={k:dict.fromkeys(months,1.) for k in ('home','rent','stock','cpi','rate')}
    gaps={k:{} for k in data}
    assert comparison_year_limits(data,gaps,{})['2015']==12
    assert comparison_year_limits(data,gaps,{})['2020']==7
    assert '2027' not in comparison_year_limits(data,gaps,{})
    del data['cpi']['2025-10']
    assert comparison_year_limits(data,gaps,{})['2015']==10
    assert '2025' not in comparison_year_limits(data,gaps,{})
    gaps['cpi']['2025-10']={'value':1.}
    del data['rate']['2020-01']
    limits=comparison_year_limits(data,gaps,{})
    assert limits['2015']==12 and '2020' not in limits
    with TestClient(create_app(FixtureRepo())) as client:
        options=client.get('/api/data').json()['comparison_options']['San Diego, CA']
        assert options['lower']['15']=={'2020':2,'2021':1}



from html_fixture import ROOT, Document, re

def test_html_routes_and_script_inventory(exported):
    parser=Document();parser.feed((exported/'index.html').read_text(encoding='utf-8'))
    ids=[a['id'] for _,a in parser.tags if 'id' in a]
    assert len(ids)==len(set(ids))
    assert [a['lang'] for tag,a in parser.tags if tag=='html']==['en']
    assert len([1 for tag,_ in parser.tags if tag=='h1'])==1
    assert len([1 for tag,_ in parser.tags if tag=='main'])==1
    assert all(not name.startswith('on') for _,a in parser.tags for name in a)
    for tag,attrs in parser.tags:
        if tag=='a' and attrs.get('href','').startswith('#'):
            assert attrs['href'][1:] in ids
        if tag=='script':
            assert attrs.get('type')=='module' and not attrs.get('src','').startswith('/'), 'No inline executable scripts'
            assert (exported/attrs['src']).is_file()
        if tag=='link' and attrs.get('rel')=='stylesheet':
            assert not attrs['href'].startswith('/')
            assert (exported/attrs['href'].split('?',1)[0]).is_file()
    assert set(a['name'] for tag,a in parser.tags if tag in ('input','select') and 'name' in a)=={'city','year','cash','years','loan','term','price_tier','answer'}
    assert {a['id'] for tag,a in parser.tags if tag=='form'}=={'scenario','feedback'}
    assert {a['id'] for tag,a in parser.tags if a.get('role')=='status'}=={'status','feedbackStatus','dateAvailability'}


def test_original_comparison_first_layout(exported):
    main=(exported/'index.html').read_text(encoding='utf-8')
    assert 'hero-statement' not in main and 'path-visual' not in main
    assert main.index('id="compare"') < main.index('id="results"') < main.index('id="learn"') < main.index('id="data"')
    assert main.index('id="data"') < main.index('id="coverage"')
    assert main.index('id="learn"') < main.index('class="comparison-method"') < main.index('id="data"')
    assert main.count('Same money. Two different paths.') == 1



from page_fixture import exported, check_page, browser_sites, page_repo, browser_page, open_compare, responsive
import pytest

def test_exported_comparison_contract(exported):check_page(exported,'index.html')

@pytest.mark.browser
@pytest.mark.parametrize('engine',['chromium','firefox','webkit'])
def test_browser_comparison(browser_sites,engine):
    site,_,_=browser_sites
    with browser_page(engine) as page:
        open_compare(page,site)
        assert page.locator('header h1').inner_text()=='Buy a home or rent and invest?'
        assert page.locator('.compact-steps li').count()==3
        assert page.locator('#csv').is_disabled() and not page.locator('#results').is_visible()
        cash=page.locator('input[name=cash]');assert cash.input_value()=='80,000';cash.focus();assert cash.input_value()=='80000';cash.fill('123456.78');page.locator('#periodYears').focus();assert cash.input_value()=='123,456.78'
        page.locator('#defaults').click();page.get_by_text('Defaults loaded; values may be edited.').wait_for();assert page.locator('input[name=price_override]').input_value()=='300,000';page.locator('#reset').click();assert page.locator('input[name=price_override]').input_value()==''
        page.locator('select[name=year]').select_option('2021-12');assert page.locator('#periodYears').input_value()=='0' and page.locator('#periodMonths').input_value()=='1'
        page.locator('select[name=year]').select_option('2020-01');page.locator('#periodYears').select_option('2');page.locator('#periodMonths').select_option('0')
        page.route('**/api/compare',lambda route:route.abort());page.locator('#runComparison').click();page.get_by_text('Your inputs are still here.',exact=False).wait_for();assert cash.input_value()=='123,456.78';page.unroute('**/api/compare');responsive(page)
