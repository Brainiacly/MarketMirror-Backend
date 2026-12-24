# /tests/pages/test_page_comparison.py
from api_fixture import FixtureRepo, TestClient, create_app, schema, mysql, datetime

def test_api():
    repo=FixtureRepo()
    with TestClient(create_app(repo)) as c:
        s=dict(city='San Diego, CA',year=2020,years=2,cash=80000)
        for route in ('/', '/learn', '/help', '/model', '/status', '/calculations', '/data/view', '/problem', '/static/app.mjs', '/static/ui.mjs', '/static/core.mjs'):
            assert c.get(route).status_code == 404
        assert c.get('/api/health').json()['status']=='ok'
        assert c.get('/api/data').json()['coverage']['San Diego, CA'][0]=='1950-01'
        assert c.post('/api/defaults',json=s).json()['home']==300000
        r=c.post('/api/compare',json=s); assert r.status_code==200, r.text;assert len(r.json()['yearly'])==2;assert len(r.json()['monthly'])==24
        for patch in [dict(cash=-1),dict(cash=0),dict(city='invalid'),dict(year=1800),dict(years=0),dict(loan='foo'),dict(term=7),dict(unknown=True)]:assert c.post('/api/compare',json=s|patch).status_code==422
        # Coverage Limitation (Figure 21): a period past the data returns the available range, not an error.
        for patch in [dict(year=2022),dict(years=3)]:extended=c.post('/api/compare',json=s|patch).json();assert 'coverage_limited' not in extended and extended['coverage_counts']['Forecast']>0
        assert c.post('/api/defaults',json=s|dict(year=2000)).status_code==200 and c.post('/api/defaults',json=s|dict(year=1900)).status_code==422
        assert c.post('/api/feedback',json={'answer':'yes'}).status_code==201
        assert c.post('/api/feedback',json={'answer':'yes','email':'x'}).status_code==422
    assert repo.answers==['yes']


def test_future_start_and_forecast_horizon():
    import pandas as pd
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool
    from marketmirror.database.repository import Repository,now
    repo=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool));repo.initialize()
    for key,region,value in [('home','San Diego, CA',300000),('rent','San Diego, CA',1500),('stock','US',.005),('cpi','US',100),('rate30','US',5)]:
        months=pd.period_range('2010-01','2026-09',freq='M')
        repo.replace(dict(key=key,url='https://example.com',retrieved_at=now(),sha256='a'*64),[dict(source=key,region=region,month=str(m),value=value*(1.002**i) if key=='cpi' else value) for i,m in enumerate(months)])
    repo.candidate(dict(id='live',state='approved',metadata_json={'eligible':True,'last_month':'2026-09'},artifact='unused'))
    with TestClient(create_app(repo)) as c:
        s=dict(city='San Diego, CA',year=2027,years=10,cash=80000)
        # Starts after the data use forecasts; there is no limit on data.
        assert c.post('/api/defaults',json=s).status_code==200
        result=c.post('/api/compare',json=s).json()
        assert 'coverage_limited' not in result and result['coverage_counts']['Forecast']==121
    repo.engine.dispose()


def test_scope_allows_an_optional_budget_and_overrides():
    # The monthly budget is optional (team decision, beyond the report's four required inputs); without it the comparison is exactly the report's equal-spending rule.
    with TestClient(create_app(FixtureRepo())) as client:
        s=dict(city='San Diego, CA',year=2020,years=1,cash=80000)
        assert client.post('/api/defaults',json=s).status_code==200
        assert client.post('/api/compare',json=s).status_code==200
        low=client.post('/api/compare',json=s|{'monthly_budget':100})
        assert low.status_code==200 and low.json()['monthly'][0]['shared_spending']==100 and 'Monthly budget' in ' '.join(low.json()['notice'] if isinstance(low.json()['notice'],list) else [low.json()['notice']])
        assert client.post('/api/compare',json=s|{'monthly_budget':0}).status_code==422
        assert client.post('/api/compare',json=s|{'down_payment_override':30000}).status_code==422
        good=client.post('/api/compare',json=s|{'price_override':250000,'rent_override':1800,'rate_override':4})
        assert good.status_code==200,good.text
        # The cash left after closing costs is the down payment: 80,000 - 3% of 250,000.
        assert good.json()['down_payment']==72500 and good.json()['monthly'][0]['shared_spending']==max(good.json()['monthly'][0]['owner_cost'],good.json()['monthly'][0]['rent_cost'])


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
    from marketmirror.finance.comparison import comparison_year_limits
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
        assert options['lower']['15']['1950']==50 and options['lower']['15']['2020']==50



from page_fixture import exported, check_page, browser_sites, page_repo, browser_page, open_compare, run_comparison, responsive, frame_holds, axe
from html_fixture import Document
import pytest


def test_exported_comparison_contract(exported):
    check_page(exported, 'index.html')


def test_compare_page_inventory(exported):
    parser = Document(); parser.feed((exported / 'index.html').read_text(encoding='utf-8'))
    names = {a['name'] for tag, a in parser.tags if tag in ('input', 'select') and 'name' in a}
    assert names == {'city', 'cash', 'loan', 'term', 'price_tier', 'years_in_home', 'price_override', 'rate_override',
                     'rent_override', 'closing', 'selling', 'tax', 'maintenance', 'insurance', 'renter_insurance'}
    ids = {a['id'] for _, a in parser.tags if 'id' in a}
    assert {'startYear', 'periodYears', 'calculate', 'retry', 'resetAll', 'summary', 'pinScenario', 'viewDetails', 'disclaimer', 'dismissDisclaimer', 'assumptionsToggle', 'assumptions', 'categoryTabs'} <= ids
    resets = [a['data-reset'] for t, a in parser.tags if 'data-reset' in a]
    assert len(resets) == 9 and all(f'src-{n}' in ids for n in resets)
    html = (exported / 'index.html').read_text(encoding='utf-8')
    # F-pattern: your details with Compare and Assumptions first, the assumptions (hidden) next, then the results summary.
    assert html.index('id="requiredHeading"') < html.index('id="calculate"') < html.index('id="assumptionsToggle"') < html.index('id="assumptionsHeading"') < html.index('id="summary"')
    assert '<section class="card" id="assumptions" aria-labelledby="assumptionsHeading" hidden>' in html
    assert html.index('class="page-title"') < html.index('id="disclaimer"') < html.index('</header>')
    for group in ('Property', 'Financing', 'Purchase costs', 'Ownership costs', 'Renting costs', 'Selling and investing'):
        assert f'aria-selected="false">{group}</button>' in html


@pytest.mark.browser
@pytest.mark.parametrize('engine', ['chromium', 'firefox', 'webkit'])
def test_browser_comparison(browser_sites, engine):
    site, _, _ = browser_sites
    with browser_page(engine) as page:
        open_compare(page, site)
        assert page.locator('h1').inner_text() == 'Compare buying a home with renting and investing'
        assert page.locator('.brand img').evaluate('i => i.naturalWidth') > 0
        assert not page.locator('#summary').is_visible() and not page.locator('[data-results-link]').is_visible()
        frame_holds(page)
        page.locator('#dismissDisclaimer').click(); assert not page.locator('#disclaimer').is_visible()
        # Information control explains a term without leaving the page.
        page.locator('button[data-term="cash"]').click(); assert page.locator('#infoDialog').is_visible()
        assert page.locator('#infoTitle').inner_text() == 'Total available cash'; page.locator('#infoDialog [data-close]').click()
        # Validation appears next to the field and keeps other values.
        cash = page.locator('input[name=cash]'); cash.fill('abc')
        page.locator('#calculate').click(); page.get_by_text('Enter a dollar amount, such as 80,000.').wait_for()
        assert cash.get_attribute('aria-invalid') == 'true'
        cash.fill('123456.78'); page.locator('#periodYears').focus(); assert cash.input_value() == '123,456.78'
        # Assumptions stay hidden until asked for and show one category at a time.
        assert not page.locator('#assumptions').is_visible()
        page.locator('#assumptionsToggle').click(); assert page.locator('#assumptions').is_visible()
        assert page.locator('#assumptionsToggle').get_attribute('aria-expanded') == 'true'
        assert page.locator('#cat-property').is_visible() and not page.locator('#cat-financing').is_visible()
        # System values versus user values, Reset field and Reset all with confirmation.
        price = page.locator('input[name=price_override]')
        assert price.input_value() == '300,000' and page.locator('#src-price_override').inner_text() == 'System value'
        price.fill('250000'); assert page.locator('#src-price_override').inner_text() == 'Your value'
        page.locator('[data-reset=price_override]').click(); assert price.input_value() == '300,000'
        price.fill('250000'); page.locator('#resetAll').click(); assert page.locator('#confirmDialog').is_visible()
        page.locator('#confirmCancel').click(); assert price.input_value() == '250,000'
        page.locator('#resetAll').click(); page.locator('#confirmOk').click(); page.get_by_text('All values were reset.').wait_for()
        assert price.input_value() == '300,000' and cash.input_value() == '80,000'
        # Loan notes explain restrictions; unsupported periods are not offered.
        page.locator('#tab-financing').click(); page.locator('select[name=loan]').select_option('va'); assert 'Eligibility is not checked' in page.locator('#msg-loan').inner_text()
        page.locator('#startYear').select_option('2021')
        assert page.locator('#periodYears').input_value() == '1' and 'Changed to 1 year' in page.locator('#msg-period').inner_text()
        assert page.locator('#startYear').locator('option').last.inner_text() == '2021'
        open_compare(page, site)
        run_comparison(page)
        assert page.locator('[data-results-link]').is_visible() and page.locator('#metrics .metric').count() == 3
        assert 'not a recommendation' in page.locator('#explanation').inner_text()
        page.locator('#pinScenario').click(); assert page.locator('#pinnedBadge').is_visible()
        (page.locator('#assumptions').is_visible() or page.locator('#assumptionsToggle').click()); page.locator('#tab-ownership').click(); page.locator('input[name=tax]').fill('2'); assert page.locator('#stale').is_visible()
        page.route('**/api/compare', lambda route: route.abort()); page.locator('#calculate').click()
        page.get_by_text('Your inputs are still here.', exact=False).wait_for(); assert page.locator('#retry').is_visible()
        assert page.locator('input[name=tax]').input_value() == '2'
        page.unroute('**/api/compare'); page.locator('#retry').click(); page.get_by_text('Comparison complete. Your results are below.').wait_for()
        assert page.locator('#pinScenario').inner_text() == 'Unpin scenario 1'
        page.set_viewport_size({'width': 1366, 'height': 900}); axe(page)
        responsive(page)


def test_results_are_explained_in_plain_words():
    # "In plain words" (Results page and PDF): short, jargon-free sections built from this run's own numbers.
    with TestClient(create_app(FixtureRepo())) as client:
        s=dict(city='San Diego, CA',year=2020,years=2,cash=80000)
        r=client.post('/api/compare',json=s).json()
        story=r['plain_story']
        titles=[x['title'] for x in story]
        assert titles==['The bottom line','Who had more wealth, and when','Who paid less each month','Day one and month one, item by item','Where the monthly money went','What the money grew into',
                        'Costs that are easy to forget','Inflation','Where these numbers came from','What this does not include']
        text={x['title']:x['text'] for x in story}
        winner='Buying' if r['final']['buy']>r['final']['rent'] else 'renting and investing'
        assert f"{winner.lower()} came out ahead by ${abs(r['final']['buy']-r['final']['rent']):,.0f}" in text['The bottom line']
        n=len(r['monthly']); buy_months=sum(1 for m in r['monthly'] if m['wealth_difference']>0)
        assert f'Buying was ahead in {buy_months:,} month' in text['Who had more wealth, and when'] and f'renting was ahead in {n-buy_months:,} month' in text['Who had more wealth, and when']
        own=sum(1 for m in r['monthly'] if m['owner_cost']<m['rent_cost']);rent=sum(1 for m in r['monthly'] if m['rent_cost']<m['owner_cost'])
        assert f'Owning cost less than renting in {own:,} month' in text['Who paid less each month'] and f'renting cost less in {rent:,} month' in text['Who paid less each month']
        first=r['monthly'][0];day=text['Day one and month one, item by item']
        assert f"${r['down_payment']+r['closing_cost']:,.0f} in all" in day and f"leaves ${r['loan_amount']:,.0f} to borrow" in day and 'paid once and never again' in day
        assert abs(first['interest_paid']+first['principal_paid']+first['property_tax']+first['upkeep_insurance']+first['mortgage_insurance']-first['owner_cost'])<1e-6
        assert f"owning cost ${first['owner_cost']:,.0f}" in day and 'only taken out of the buyer' in day
        assert f"${r['down_payment']:,.0f} as a down payment" in text['Costs that are easy to forget'] and 'closing costs' in text['Costs that are easy to forget']
        assert 'Zillow' in text['Where these numbers came from'] and 'FRED' in text['Where these numbers came from']
        assert 'not financial advice' in text['What this does not include']
        # With a monthly budget the story says so.
        b=client.post('/api/compare',json=s|{'monthly_budget':1500}).json()
        assert 'same budget, starting at $1,500' in next(x['text'] for x in b['plain_story'] if x['title']=='Where the monthly money went')
        # The PDF report carries the same section.
        from marketmirror.web import report_pdf
        pdf=report_pdf.render(r)
        assert pdf.startswith(b'%PDF')
        # ReportLab stores page text compressed (ASCII85 + Flate); unpack every stream to read it.
        import re, zlib, base64
        text=b''
        for raw in re.findall(rb'stream\r?\n(.*?)endstream', pdf, re.S):
            try: text+=zlib.decompress(base64.a85decode(raw.strip(), adobe=True))
            except Exception:
                try: text+=zlib.decompress(raw.strip())
                except Exception: pass
        assert b'In plain words' in text and b'Appendix: data used, month by month' in text and b'Source files' in text


def test_plain_story_names_estimated_and_forecast_months():
    from marketmirror.finance.plain_story import story
    rows=[]
    for i,(m,kind) in enumerate([('2014-11','Estimated'),('2014-12','Estimated'),('2015-01','Historical'),('2026-11','Forecast')]):
        rows.append(dict(month=m,wealth_difference=-100+i*80,renter_contribution=50 if i<2 else 0,owner_contribution=0 if i<2 else 40,home=100000+i,
                         mortgage_insurance=10 if i<2 else 0,interest_paid=300,property_tax=100,upkeep_insurance=80,
                         market_provenance={'rent':{'classification':kind,'method':'statistical' if kind=='Forecast' else 'Mean rent-to-home-value ratio'} if kind!='Historical' else {'classification':'Historical'},
                                            'home':{'classification':'Historical'},'stock':{'classification':'Historical'},'cpi':{'classification':'Historical','value':100+i},
                                            'rate':{'classification':'Calculated'}}))
    result=dict(monthly=rows,final=dict(rows[-1],buy=120000,rent=100000,home=200000,loan=90000,selling_cost=12000,buyer_investment=22000),
                monthly_picture=dict(average_owner_cost=1000,average_rent_cost=1200,renter_start=0,renter_added=100,renter_growth=5,buyer_start=0,buyer_added=80,buyer_growth=3),
                scenario=dict(cash=50000,term=20,loan='conventional'),down_payment=40000,closing_cost=3000)
    text={x['title']:x['text'] for x in story(result)}
    where=text['Where these numbers came from']
    assert 'We estimated the rent for 2 months (November 2014 to December 2014) because they were not published; the estimate was made from home values' in where
    assert 'The rent for November 2026 is a forecast from a simple statistical baseline' in where
    assert 'our model' not in where and 'LSTM' not in where
    assert 'worked out from that month\'s real 15- and 30-year rates' in where
    assert 'The lead changed hands once. Buying took the lead for good in January 2015.' in text['Who had more wealth, and when']
    assert 'Mortgage insurance was charged for 2 months' in text['Costs that are easy to forget']
    assert 'Prices in general rose about 3%' in text['Inflation']


def test_plain_story_says_our_model_only_for_lstm_forecasts():
    from marketmirror.finance.plain_story import forecast_words
    assert forecast_words('lstm') == 'from our LSTM forecast model'
    assert forecast_words('statistical').startswith('from a simple statistical baseline')
    assert 'LSTM' in forecast_words('blend') and 'baseline' in forecast_words('blend')
    assert forecast_words('Ten-year published CPI average assumption') == 'from an assumption that inflation keeps its ten-year published average'
    assert forecast_words('something new') == '' and forecast_words(None) == ''
