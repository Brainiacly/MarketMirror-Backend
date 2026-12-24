# /tests/pages/test_page_report.py
from api_fixture import FixtureRepo, TestClient, create_app, schema, mysql, datetime

def test_default_loan_and_market_reference_prices():
    with TestClient(create_app(FixtureRepo())) as client:
        payload=dict(city='San Diego, CA',year=2020,cash=80000,years=2)
        response=client.post('/api/compare',json=payload|{'price_override':270000})
        assert response.status_code==200,response.text
        result=response.json()
        assert result['scenario']['loan']=='conventional' and result['scenario']['term']==30
        assert result['defaults']['home']==300000 and result['scenario']['price_override']==270000
        assert client.post('/api/compare',json=payload|{'year':2006}).json()['coverage_counts']['Estimated']>0
        assert client.post('/api/compare',json=payload|{'years':3}).json()['coverage_counts']['Forecast']>0
        assert client.post('/api/compare',json=payload|{'term':15}).status_code==200
        assert client.post('/api/compare',json=payload|{'term':12}).status_code==422
        assert client.post('/api/compare',json=payload|{'cash':500}).status_code in (200,422)
        assert client.post('/api/report.pdf',json=payload).status_code==200


def test_month_based_dates_and_partial_report():
    with TestClient(create_app(FixtureRepo())) as c:
        opts=c.get('/api/data').json()['comparison_month_options']['San Diego, CA']['middle']['30']
        assert opts['2020-01']==600 and opts['2050-01']==600
        s=dict(city='San Diego, CA',year=2021,start_month=10,years=1,duration_months=3,cash=80000)
        r=c.post('/api/compare',json=s);assert r.status_code==200,r.text
        data=r.json();assert data['comparison_start']=='2021-10' and data['data_through']=='2022-01'
        assert len(data['monthly'])==3 and data['final']==data['monthly'][-1]
        assert c.post('/api/defaults',json=s).json()['rate_month']=='2021-10'
        assert c.post('/api/report.pdf',json=data['scenario']).status_code==200
        assert c.post('/api/compare',json=s|{'duration_months':4}).json()['coverage_counts']['Forecast']>0
        assert c.post('/api/compare',json=s|{'start_month':13}).status_code==422
        assert c.post('/api/compare',json=s|{'duration_months':0}).status_code==422



from pathlib import Path
import pytest


from pathlib import Path
from page_fixture import exported, check_page, browser_sites, page_repo, browser_page, open_compare, run_comparison, responsive, frame_holds, axe
import pytest


def test_exported_results_contract(exported):
    check_page(exported, 'results.html')
    html = (exported / 'results.html').read_text(encoding='utf-8')
    for tab in ('Overview', 'Housing costs', 'Investments', 'Home equity', 'Market data'):
        assert f'>{tab}</button>' in html
    for control in ('Back to compare', 'Pin scenario', 'Scenario 1 (pinned)', 'Scenario 2', 'Compare scenarios', 'Download report', 'Preview report',
                    'Export data', 'Submit response', 'Skip', 'Yearly', 'Monthly'):
        assert control in html, control


@pytest.mark.browser
@pytest.mark.parametrize('engine', ['chromium', 'firefox', 'webkit'])
def test_browser_results(browser_sites, engine):
    site, _, repo = browser_sites
    with browser_page(engine) as page:
        page.goto(site + 'results.html'); page.get_by_text('No comparison yet').wait_for()
        open_compare(page, site); run_comparison(page)
        page.locator('#viewDetails').click(); page.wait_for_url('**/results.html')
        page.locator('#headline').wait_for(); assert page.locator('#metrics .metric').count() == 3
        assert page.locator('#scenarioSwitch').is_hidden()
        frame_holds(page)
        # Each tab shows a graph followed by a table; the table switches between yearly and monthly rows.
        for tab, title in (('overview', 'Value of each path'), ('housing', 'Monthly housing costs'), ('investments', 'Investment portfolios'),
                           ('equity', 'Home value, loan and equity'), ('market', 'Market data used')):
            page.locator(f'#tab-{tab}').click(); assert page.locator('#panelTitle').inner_text() == title
            assert page.locator('#chart svg').count() == 1 and page.locator('#table tbody tr').count() == 2
        page.locator('#rows-month').click(); assert page.locator('#table tbody tr').count() == 24
        page.locator('#marketSeries').select_option('rent'); assert 'Rent' in page.locator('#table thead').inner_text()
        page.locator('#chart svg').focus(); page.keyboard.press('Home'); assert page.locator('#readout').inner_text().startswith('February 2020: Rent $1,800')
        page.locator('#tab-overview').focus(); page.keyboard.press('ArrowLeft'); assert page.locator('#tab-market').get_attribute('aria-selected') == 'true'
        # Reports: preview, PDF and spreadsheet.
        page.locator('#previewReport').click(); assert page.locator('#previewDialog').is_visible()
        assert 'Inputs and assumptions' in page.locator('#previewBody').inner_text()
        with page.expect_download() as d: page.locator('#previewDownload').click()
        assert Path(d.value.path()).read_bytes().startswith(b'%PDF')
        page.locator('#previewDialog [data-close]').click()
        with page.expect_download() as d: page.locator('#exportData').click()
        assert d.value.suggested_filename == 'MarketMirror-monthly.csv' and Path(d.value.path()).read_text().startswith('Month,Data type,Buying wealth')
        # Scenario retention: pin, calculate a second scenario, then compare them.
        page.locator('#pinScenario').click(); assert page.locator('#scenarioSwitch').is_visible() and page.locator('#show-2').is_disabled()
        page.locator('a:has-text("Back to compare")').first.click(); page.wait_for_url('**/index.html')
        page.locator('#summary').wait_for(); page.locator('#periodYears').select_option('1'); run_comparison(page)
        page.locator('#viewDetails').click(); page.locator('#headline').wait_for()
        assert page.locator('#show-2').get_attribute('aria-selected') == 'true'
        page.locator('#show-1').click(); assert page.locator('#pinnedBadge').is_visible()
        page.locator('#show-both').click(); assert page.locator('#both table tbody tr').count() == 8 and page.locator('#details').is_hidden()
        page.locator('#show-2').click(); assert page.locator('#details').is_visible()
        # Optional survey: Skip records nothing; it is not shown again this session.
        page.locator('#skipSurvey').click(); assert page.locator('#survey').is_hidden()
        page.reload(); page.locator('#headline').wait_for(); assert page.locator('#survey').is_hidden()
        axe(page)
        page.emulate_media(media='print'); assert not page.locator('.site-header').is_visible(); page.emulate_media(media='screen')
        responsive(page)


@pytest.mark.browser
def test_browser_survey_response(browser_sites):
    site, _, repo = browser_sites
    from marketmirror.database.design import survey_responses as feedback
    from sqlalchemy import select
    with browser_page('chromium') as page:
        open_compare(page, site); run_comparison(page); page.locator('#viewDetails').click(); page.locator('#headline').wait_for()
        page.locator('#answer').select_option('partly'); page.locator('#feedback button[type=submit]').click()
        page.get_by_text('Thank you. Your response was recorded.').wait_for()
        assert [r['answer'] for r in repo.rows(select(feedback))] == ['partly']


def test_loan_terms_follow_the_admin_setting(monkeypatch):
    from marketmirror.finance import loan_terms
    from marketmirror.operations import automation
    import pytest
    store={}
    monkeypatch.setattr(automation,'load',lambda repo,key:store.get(key,{}))
    monkeypatch.setattr(automation,'save',lambda repo,key,payload:store.__setitem__(key,payload))
    repo=FixtureRepo()
    repo.engine=None
    with TestClient(create_app(repo)) as client:
        payload=dict(city='San Diego, CA',year=2020,cash=80000,years=2)
        assert client.get('/api/data').json()['loan_terms']==[5,10,15,20,25,30,35,40,45,50]
        assert loan_terms.save(repo,'30, 20 20')==[20,30]
        assert client.get('/api/data').json()['loan_terms']==[20,30]
        done=client.post('/api/compare',json=payload|{'term':20})
        assert done.status_code==200,done.text
        assert done.json()['scenario']['term']==20
        refused=client.post('/api/compare',json=payload|{'term':15})
        assert refused.status_code==422 and '20 or 30 years' in refused.text
        assert client.post('/api/compare',json=payload|{'term':4}).status_code==422
        assert client.post('/api/defaults',json=payload|{'term':15}).status_code==422
        for bad in ('', '4', 'ten', '12', '55', '20 22'):
            with pytest.raises(ValueError):
                loan_terms.parse(bad)
        assert loan_terms.parse('50 5')==[5,50] and loan_terms.published(15) and not loan_terms.published(20)
        assert loan_terms.parse(' '.join(str(t) for t in loan_terms.DEFAULT))==list(loan_terms.DEFAULT)



def test_pdf_appendix_marks_each_value_by_its_label():
    from marketmirror.web.report_pdf import marked
    money = lambda v: f'${v:,.0f}'
    assert marked({'value': 917844, 'classification': 'Forecast', 'method': 'statistical'}, money) == '$917,844 F'
    assert marked({'value': 917844, 'classification': 'Forecast', 'method': 'blend'}, money) == '$917,844 F (blend)'
    assert marked({'value': 1, 'classification': 'Historical'}, money) == '$1 H' and marked({'value': 2, 'classification': 'Estimated'}, money) == '$2 E'
    assert marked({}, money) == '—'
    with TestClient(create_app(FixtureRepo())) as client:
        result = client.post('/api/compare', json=dict(city='San Diego, CA', year=2020, cash=80000, years=3)).json()
        forecast = [m for m in result['monthly'] if m['market_provenance']['home']['classification'] == 'Forecast']
        assert forecast and all(marked(m['market_provenance']['home'], money).endswith('F') for m in forecast)
        assert f'Market data used for {len(result["monthly"]) + 1} months (the starting month plus {len(result["monthly"])} months' in result['notice']


def test_pdf_names_each_forecast_method_and_explains_the_letters():
    from marketmirror.web.report_pdf import forecast_methods, KEY
    monthly = [{'month': '2026-10', 'market_provenance': {'home': {'classification': 'Historical'}, 'rent': {'classification': 'Historical'}}},
               {'month': '2026-11', 'market_provenance': {'home': {'classification': 'Forecast', 'method': 'statistical'}, 'rent': {'classification': 'Forecast', 'method': 'lstm'}}},
               {'month': '2026-12', 'market_provenance': {'home': {'classification': 'Forecast', 'method': 'statistical'}, 'rent': {'classification': 'Forecast', 'method': 'lstm'},
                                                          'cpi': {'classification': 'Forecast', 'method': 'Ten-year published CPI average assumption'}}}]
    found = {name: (words, span) for name, words, span in forecast_methods(monthly)}
    assert found['Home values'] == ('statistical baseline (follows the recent trend; the method that passed testing)', '2026-11 to 2026-12')
    assert found['Rent'][0] == 'LSTM forecast model'
    assert found['Consumer Price Index'] == ('assumption: inflation keeps its ten-year published average', '2026-12')
    assert 'Stock returns' not in found
    assert 'H = published' in KEY and 'E = estimated' in KEY and 'F = forecast' in KEY
    assert forecast_methods([]) == []
