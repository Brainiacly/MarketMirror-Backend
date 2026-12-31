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
        # Before the data or past it (with no published forecast) the comparison is refused with the available range (FR-MISS-02).
        assert client.post('/api/compare',json=payload|{'year':2006}).json()['coverage_limited']
        assert client.post('/api/compare',json=payload|{'years':3}).json()['coverage_limited']
        assert client.post('/api/compare',json=payload|{'term':15}).status_code==200
        assert client.post('/api/compare',json=payload|{'term':12}).status_code==422
        assert client.post('/api/compare',json=payload|{'cash':500}).status_code in (200,422)
        assert client.post('/api/report.pdf',json=payload).status_code==200


def test_month_based_dates_and_partial_report():
    with TestClient(create_app(FixtureRepo())) as c:
        opts=c.get('/api/data').json()['comparison_month_options']['San Diego, CA']['middle']['30']
        assert opts['2020-01']==24 and '2050-01' not in opts and min(opts)=='2020-01'
        s=dict(city='San Diego, CA',year=2021,start_month=10,years=1,duration_months=3,cash=80000)
        r=c.post('/api/compare',json=s);assert r.status_code==200,r.text
        data=r.json();assert data['comparison_start']=='2021-10' and data['data_through']=='2022-01'
        assert len(data['monthly'])==3 and data['final']==data['monthly'][-1]
        assert c.post('/api/defaults',json=s).json()['rate_month']=='2021-10'
        assert c.post('/api/report.pdf',json=data['scenario']).status_code==200
        assert c.post('/api/compare',json=s|{'duration_months':4}).json()['coverage_limited']
        assert c.post('/api/compare',json=s|{'start_month':13}).status_code==422
        assert c.post('/api/compare',json=s|{'duration_months':0}).status_code==422



from pathlib import Path
import pytest


from pathlib import Path
from page_fixture import exported, check_page, browser_sites, page_repo, browser_page, open_compare, run_comparison, responsive, frame_holds, axe
import pytest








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
        assert client.get('/api/data').json()['loan_terms']==[10,15,20,25,30]
        store['loan_terms']={'offered':[5,10,15,30,35,50]}
        assert client.get('/api/data').json()['loan_terms']==[10,15,30], 'terms saved before the change outside 10 to 30 are dropped'
        estimate=client.post('/api/compare',json=payload|{'term':15})
        assert estimate.status_code==200 and 'is an estimate' not in estimate.json()['notice']
        assert loan_terms.save(repo,'30, 20 20')==[20,30]
        assert client.get('/api/data').json()['loan_terms']==[20,30]
        done=client.post('/api/compare',json=payload|{'term':20})
        assert done.status_code==200,done.text
        assert done.json()['scenario']['term']==20
        assert 'The 20-year mortgage rate is an estimate' in done.json()['notice']
        refused=client.post('/api/compare',json=payload|{'term':15})
        assert refused.status_code==422 and '20 or 30 years' in refused.text
        assert client.post('/api/compare',json=payload|{'term':4}).status_code==422
        assert client.post('/api/compare',json=payload|{'term':35}).status_code==422 and client.post('/api/compare',json=payload|{'term':5}).status_code==422
        assert client.post('/api/defaults',json=payload|{'term':15}).status_code==422
        for bad in ('', '4', 'ten', '12', '55', '20 22', '5', '35', '50'):
            with pytest.raises(ValueError):
                loan_terms.parse(bad)
        assert loan_terms.parse('30 10')==[10,30] and loan_terms.published(15) and not loan_terms.published(20)
        assert [t for t in loan_terms.DEFAULT if loan_terms.estimated(t)]==[10,20,25]
        assert loan_terms.parse(' '.join(str(t) for t in loan_terms.DEFAULT))==list(loan_terms.DEFAULT)



def test_pdf_appendix_marks_each_value_by_its_label():
    from marketmirror.web.report_pdf import marked
    money = lambda v: f'${v:,.0f}'
    assert marked({'value': 917844, 'classification': 'Forecast', 'method': 'statistical'}, money) == '$917,844 F'
    assert marked({'value': 917844, 'classification': 'Forecast', 'method': 'blend'}, money) == '$917,844 F'
    assert marked({'value': 1, 'classification': 'Historical'}, money) == '$1 H' and marked({'value': 2, 'classification': 'Estimated'}, money) == '$2 E'
    assert marked({}, money) == '—'
    with TestClient(create_app(FixtureRepo())) as client:
        result = client.post('/api/compare', json=dict(city='San Diego, CA', year=2020, cash=80000, years=2)).json()
        assert all(marked(m['market_provenance']['home'], money).endswith('H') for m in result['monthly'])
        assert marked({'value': 3, 'classification': 'Forecast'}, money) == '$3 F'
        assert f'Market data used for {len(result["monthly"]) + 1} months (the starting month plus {len(result["monthly"])} months' in result['notice']


def test_pdf_names_each_forecast_method_and_explains_the_letters():
    from marketmirror.web.report_pdf import forecast_methods, KEY
    monthly = [{'month': '2026-10', 'market_provenance': {'home': {'classification': 'Historical'}, 'rent': {'classification': 'Historical'}}},
               {'month': '2026-11', 'market_provenance': {'home': {'classification': 'Forecast', 'method': 'statistical'}, 'rent': {'classification': 'Forecast', 'method': 'lstm'}}},
               {'month': '2026-12', 'market_provenance': {'home': {'classification': 'Forecast', 'method': 'statistical'}, 'rent': {'classification': 'Forecast', 'method': 'lstm'},
                                                          'cpi': {'classification': 'Forecast', 'method': 'Ten-year published CPI average assumption'}}}]
    found = {name: (words, span) for name, words, span in forecast_methods(monthly)}
    assert found['Home values'] == ('statistical baseline (keeps the last value, or the long-run average for stock returns; the method that passed testing)', '2026-11 to 2026-12')
    assert found['Rent'][0] == 'LSTM forecast model'
    assert found['Consumer Price Index'] == ('assumption: inflation keeps its ten-year published average', '2026-12')
    assert 'Stock returns' not in found
    assert 'H = published' in KEY and 'E = estimated' in KEY and 'F = forecast' in KEY
    assert forecast_methods([]) == []
