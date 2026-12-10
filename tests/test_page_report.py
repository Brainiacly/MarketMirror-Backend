# /tests/test_page_report.py
from api_fixture import FixtureRepo, TestClient, create_app, schema, mysql, datetime

def test_default_loan_and_market_reference_prices():
    with TestClient(create_app(FixtureRepo())) as client:
        payload=dict(city='San Diego, CA',year=2020,cash=80000,years=2)
        response=client.post('/api/compare',json=payload|{'price_override':270000})
        assert response.status_code==200,response.text
        result=response.json()
        assert result['scenario']['loan']=='conventional' and result['scenario']['term']==30
        assert [t['start']['value'] for t in result['market_price_levels']]==[240000,300000,420000]
        assert all(t['end']['classification']=='Historical' for t in result['market_price_levels'])
        assert client.post('/api/compare',json=payload|{'year':2006}).status_code==422
        assert client.post('/api/compare',json=payload|{'years':3}).status_code==422
        assert client.post('/api/report.pdf',json=payload).status_code==200


def test_month_based_dates_and_partial_report():
    with TestClient(create_app(FixtureRepo())) as c:
        opts=c.get('/api/data').json()['comparison_month_options']['San Diego, CA']['middle']['30']
        assert opts['2020-01']==24 and opts['2021-12']==1 and '2022-01' not in opts
        s=dict(city='San Diego, CA',year=2021,start_month=10,years=1,duration_months=3,cash=80000)
        r=c.post('/api/compare',json=s);assert r.status_code==200,r.text
        data=r.json();assert data['comparison_start']=='2021-10' and data['data_through']=='2022-01'
        assert len(data['monthly'])==3 and data['final']==data['monthly'][-1]
        assert c.post('/api/defaults',json=s).json()['rate_month']=='2021-10'
        assert c.post('/api/report.pdf',json=data['scenario']).status_code==200
        assert c.post('/api/compare',json=s|{'duration_months':4}).status_code==422
        assert c.post('/api/compare',json=s|{'start_month':13}).status_code==422
        assert c.post('/api/compare',json=s|{'duration_months':0}).status_code==422



from page_fixture import browser_sites,page_repo,browser_page,open_compare,run_comparison,responsive,ROOT
from pathlib import Path
import pytest

@pytest.mark.browser
@pytest.mark.parametrize('engine',['chromium','firefox','webkit'])
def test_browser_report(browser_sites,engine):
    site,_,repo=browser_sites
    with browser_page(engine) as page:
        open_compare(page,site);run_comparison(page)
        assert page.locator('#resultsLink').is_visible() and page.locator('#resultsLink').get_attribute('aria-current')=='page'
        assert page.locator('#annual tr').count()==3 and page.locator('#monthly tr').count()==25
        assert page.locator('#chart svg').count()==1
        for view in ('Graphs','Monthly','Annual','Costs','Download'):
            page.locator('#view'+view).click();assert page.locator('#report'+view).is_visible()
        with page.expect_download() as d:page.locator('#csv').click()
        assert d.value.suggested_filename=='market-mirror.csv'
        with page.expect_download() as d:page.locator('#print').click()
        assert Path(d.value.path()).read_bytes().startswith(b'%PDF')
        page.locator('#backToComparison').click();assert page.locator('#compareLink').get_attribute('aria-current')=='page';assert page.locator('input[name=cash]').input_value()=='80,000';page.locator('#feedback button').click();page.get_by_text('Thank you for your feedback.').wait_for()
        page.locator('#openReport').click();assert page.locator('#results').is_visible();responsive(page)
        axe=ROOT/'node_modules'/'axe-core'/'axe.min.js'
        if not axe.is_file():raise RuntimeError('Install npm dependencies to run the required accessibility audit')
        page.add_script_tag(path=str(axe));audit=page.evaluate("async()=>await axe.run({runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21a','wcag21aa']}})");assert not audit['violations'],[(x['id'],x['description']) for x in audit['violations']]
        page.emulate_media(media='print');assert not page.locator('#compare').is_visible();assert page.locator('#results').is_visible();assert page.locator('#reportMonthly').is_visible() and page.locator('#reportGraphs').is_visible()
