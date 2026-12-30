# /tests/data/test_prepared_market.py
import numpy as np
import pandas as pd
import pytest
import torch
from sqlalchemy import create_engine
from marketmirror.data import prepared_market as pm
from marketmirror.data import estimates as ge
from marketmirror.operations import automation
from marketmirror.finance import comparison as service
from marketmirror.database.repository import Repository,now
from marketmirror.web.api import Scenario
from marketmirror.forecasting.training_settings import TrainingSettings


def sample():
    dates=pd.period_range('2000-01',periods=240,freq='M').astype(str)
    return {k:{m: .005 if k=='stock' else (100+j*20)*(1+.002)**i for i,m in enumerate(dates)} for j,k in enumerate(ge.SERIES)}


def test_joint_projection_and_repeated_loss_guard():
    class Net(torch.nn.Module):
        def __init__(self):super().__init__();self.p=torch.nn.Parameter(torch.zeros(1,dtype=torch.float64))
        def forward(self,x):return torch.tensor([[.001,.001,-.06,.001,.001]],dtype=torch.float64)
    net=Net();settings=TrainingSettings(lookback=6);history=np.full((6,5),.005);methods={k:'lstm' for k in pm.five.TARGETS};base=np.array([0,0,.005,0,0]);p=pm.recursive(net,history,settings,np.zeros(5),np.ones(5),methods,base,600)
    assert p.shape==(600,5) and np.allclose(p[:,2],-.06)
    bad,_=pm.path_check(p,np.full((240,5),.005));assert 'stock' in bad
    methods['stock']='statistical';p=pm.recursive(net,history,settings,np.zeros(5),np.ones(5),methods,base,600);assert np.allclose(p[:,2],.005)


def test_publication_reused_and_actual_priority(tmp_path,monkeypatch):
    monkeypatch.setattr(pm,'ROOT',tmp_path);repo=Repository(create_engine('sqlite://'));repo.initialize();data=sample()
    for k,s in data.items():repo.replace(dict(key=k,url='https://example.com',retrieved_at=now(),sha256='x'*64),[dict(source=k,region=ge.CITY if k in ge.LOCAL else 'US',month=m,value=v) for m,v in s.items()])
    original=repo.snapshot();pub=pm.prepare(repo,progress=lambda _:None);assert pub['verified']==data and repo.snapshot()==original
    # Synthetic published forecast values exercise public calculations without running the neural net.
    dates=pd.period_range('2020-01',periods=600,freq='M').astype(str)
    for k,s in data.items():
        if k=='fhfa':continue
        pub['forecasts'][k]={m:{'value':.005 if k=='stock' else s['2019-12'],'method':'fixture','model':'example'} for m in dates}
    pub['model_id']='example';pub['estimates']['rent']['2019-01']={'value':99999,'source':'rent','method':'fixture'}
    from marketmirror.database import market_store
    with repo.engine.begin() as c:market_store.save(c,pub)
    service._CACHE.clear()  # the fixture rewrote the publication in place; a real publication gets a new version and a new cache key
    def never(*a,**kw):raise AssertionError('Public comparison executed model')
    monkeypatch.setattr(pm,'recursive',never);monkeypatch.setattr(ge,'reconstruct',never)
    a=service.compare(repo,Scenario(city=ge.CITY,year=2019,years=2,cash=100000));b=service.compare(repo,Scenario(city=ge.CITY,year=2019,years=2,cash=200000))
    assert a['market_version']==b['market_version']==pub['version'] and a['initial_renter_investment']==100000 and b['initial_renter_investment']==200000
    assert a['monthly'][0]['renter_opening']==100000
    assert all(r['rent']==pytest.approx(r['renter_opening']+r['renter_gain']+r['renter_contribution']) for r in a['monthly'])
    assert a['defaults']['rent']==data['rent']['2019-01'] and not a['estimates']
    assert a['monthly'][-1]['month_data_type']=='Forecast' and repo.snapshot()==original
    # Comparisons read only the published months: nothing is extended past the forecast or guessed before the data (FR-MISS-02).
    published_months=service.approved_forecasts(repo,ge.CITY)[1]
    assert max(published_months)==dates[-1] and not any('trend' in str(r.get('home_info',{}).get('method','')) for r in published_months.values())
    # Use real publication routing with an in-memory DB on the same thread via service.
    options=service.comparison_month_options(repo)[ge.CITY]['middle']['30']
    assert min(options)=='2000-01' and options['2000-01']==600 and options['2021-01']==min(600,pd.Period(dates[-1],'M').ordinal-pd.Period('2021-01','M').ordinal)
    future=service.compare(repo,Scenario(city=ge.CITY,year=2021,start_month=1,years=1,duration_months=11,cash=100000))
    assert future['comparison_months']==11 and future['data_through']=='2021-12'
    assert future['final']==future['monthly'][-1] and future['coverage_counts']['Forecast']==12
    # NFR-MOD-03: the notice says rents could also fall exactly when the rent history has no downturn and rent forecasts are used.
    from marketmirror.finance.comparison import has_downturn, RENT_DOWNTURN_NOTICE
    from marketmirror.data.prepared_market import published
    rent_history={m:v for m,v in published(repo)['verified']['rent'].items()} if 'verified' in published(repo) else {}
    assert (RENT_DOWNTURN_NOTICE in future['notice'])==(not has_downturn(rent_history))
    mixed=service.compare(repo,Scenario(city=ge.CITY,year=2019,start_month=10,years=1,duration_months=6,cash=100000))
    assert mixed['coverage_counts']['Historical']==3 and mixed['coverage_counts']['Forecast']==4
    assert mixed['data_through']=='2020-04'
    late=service.compare(repo,Scenario(city=ge.CITY,year=2029,start_month=1,years=1,duration_months=12,cash=100000))
    assert late['coverage_counts']['Forecast']==13
    # Table 10, Forecast limit: each result says where the tested forecast ends and how many months are a predictive estimate.
    # These fixture forecasts carry no test result, so every forecast month counts as a predictive estimate.

    assert late['beyond_supported_months']==13 and late['supported_years']==0 and late['supported_through']<'2029-01'
    inside=service.compare(repo,Scenario(city=ge.CITY,year=2018,years=1,cash=100000))
    assert inside['beyond_supported_months']==0 and inside['supported_through']==inside['data_through']
    with pytest.raises(ValueError,match='supports at most 0 months'):service.compare(repo,Scenario(city=ge.CITY,year=1990,years=2,cash=100000))
    assert len(service.compare(repo,Scenario(city=ge.CITY,year=2019,years=50,cash=100000))['monthly'])==600
    repo.engine.dispose()


def test_full_ten_year_projection_from_frozen_model(tmp_path,monkeypatch):
    import json
    from dataclasses import asdict
    from marketmirror.database import read
    monkeypatch.setattr(pm,'ROOT',tmp_path)
    data=sample()
    for k in pm.five.TARGETS:
        if k!='stock':data[k]={m:1000. for m in data[k]}
    settings=TrainingSettings(lookback=6,hidden=8);months,a,series,features=pm.five.prepare(pm.market_rows(data));tr,va=pm.five.split(a,6)
    folder=tmp_path/'runtime'/'models'/'test-only';folder.mkdir(parents=True);w=folder/'weights.pt';f=folder/'training-data.json'
    net=pm.five.FiveOutputNet(5,8);torch.save(net.state_dict(),w);f.write_text(json.dumps(dict(series=series,features=list(features),settings=asdict(settings),split=[tr,va])),encoding='utf8')
    # Controlled fixture metadata exercises the publication path, not real market model qualification.
    methods={k:{'method':'statistical','baseline_eligible':True,'error_limit':1.} for k in pm.five.TARGETS};down={k:{'coverage_passed':True,'statistical':0.} for k in methods}
    meta=dict(protocol='five-v1',baseline_policy=pm.five.BASELINE_POLICY,eligible=True,admin_tested=True,artifact_sha256=pm.five.sha(w),training_data_sha256=pm.five.sha(f),training_data_path=str(f.relative_to(tmp_path)),methods=methods,downturn_evaluation={'series':down},mean=[0.]*5,sd=[1.]*5)
    repo=Repository(create_engine('sqlite://'));repo.initialize()
    for k,s in data.items():repo.replace(dict(key=k,url='https://example.com',retrieved_at=now(),sha256='x'*64),[dict(source=k,region=ge.CITY if k in ge.LOCAL else 'US',month=m,value=v) for m,v in s.items()])
    repo.candidate(dict(id='test-model',state='approved',metadata_json=meta,artifact=str(w.relative_to(tmp_path))))
    result=pm.prepare(repo,progress=lambda _:None)
    assert result['model_id']=='test-model',result['report']
    # Forecasts run the set number of years past the last verified data: the report's 10 by default, any amount from Settings.
    import pandas as pd
    last=max(max(data[k]) for k in pm.five.TARGETS)
    end=str(pd.Period(last,'M')+10*12)
    assert all(max(result['forecasts'][k])==end for k in (*pm.five.TARGETS,'rate15','rate30','cpi'))
    assert result['forecasts']['stock']['2021-12']['value']==pytest.approx(.005)
    assert pm.published(repo)['version']==result['version'];assert len(repo.models())==1
    stored=pm.published(repo);assert stored['forecasts']==result['forecasts'] and stored['estimates']==result['estimates'] and stored['verified']==result['verified'] and stored['report']==result['report']
    ten=service.compare(repo,Scenario(city=ge.CITY,year=2019,years=10,cash=100000))
    assert len(ten['monthly'])==120 and max(service.comparison_month_options(repo)[ge.CITY]['middle']['30'])<=end
    # Nothing runs past the published forecast (10 years past the data): a longer period is refused (FR-MISS-02).
    with pytest.raises(ValueError,match='supports at most'):service.compare(repo,Scenario(city=ge.CITY,year=2019,years=50,cash=100000))
    # These fixture methods carry no tested horizon, so every forecast month is a predictive estimate shown with the standard baseline.
    month=min(result['forecasts']['home'])
    assert result['forecasts']['home'][month]['tested'] is False and result['forecasts']['home'][month]['baseline']==pytest.approx(1000.)
    assert result['forecasts']['stock'][month]['baseline']==pytest.approx(.005) and ten['beyond_supported_months']>0
    assert len(service.compare(repo,Scenario(city=ge.CITY,year=2019,years=2,cash=100000))['monthly'])==24
    pm.save_forecast_years(repo,5)
    assert pm.forecast_years(repo)==5
    shorter=pm.prepare(repo,progress=lambda _:None)
    assert max(shorter['forecasts']['home'])==str(pd.Period(last,'M')+5*12) and '5 years past' in shorter['report']['forecast']['notice']
    with pytest.raises(ValueError):pm.save_forecast_years(repo,11)
    with pytest.raises(ValueError):pm.save_forecast_years(repo,0)
    with pytest.raises(ValueError):pm.save_forecast_years(repo,'ten')
    repo.engine.dispose()


def test_partial_projection_does_not_publish_failed_rent(tmp_path,monkeypatch):
    # Controlled data: no rent method qualifies; other series remain publishable.
    import json
    from dataclasses import asdict
    data=sample();settings=TrainingSettings(lookback=6,hidden=8)
    months,a,series,features=pm.five.prepare(pm.market_rows(data));tr,va=pm.five.split(a,6)
    folder=tmp_path/'runtime'/'models'/'fixture';folder.mkdir(parents=True)
    w=folder/'weights.pt';f=folder/'training-data.json';net=pm.five.FiveOutputNet(5,8)
    torch.save(net.state_dict(),w);f.write_text(json.dumps(dict(series=series,features=list(features),settings=asdict(settings),split=[tr,va])))
    monkeypatch.setattr(pm,'ROOT',tmp_path)
    methods={k:{'method':'statistical','baseline_eligible':True,'error_limit':1.} for k in pm.five.TARGETS}
    methods['rent']={'method':'none'}
    down={k:{'coverage_passed':True,'statistical':0.} for k in methods}
    meta=dict(protocol='five-v1',baseline_policy=pm.five.BASELINE_POLICY,eligible=True,admin_tested=True,artifact_sha256=pm.five.sha(w),training_data_sha256=pm.five.sha(f),training_data_path=str(f.relative_to(tmp_path)),methods=methods,downturn_evaluation={'series':down},mean=[0.]*5,sd=[1.]*5)
    result,evidence=pm.forecast(data,{},dict(id='fixture',metadata_json=meta,artifact=str(w.relative_to(tmp_path))),lambda _:None)
    assert not result['rent'] and result['home'] and result['stock']
    assert 'rent' in evidence['unavailable_outputs']




def test_a_model_that_blended_a_series_uses_its_baseline_or_nothing():
    from marketmirror.data.prepared_market import qualified_methods
    rec = lambda **k: {'error_limit': 6.0, 'lstm_eligible': False, 'baseline_eligible': True, **k}
    meta = {'methods': {'home': rec(method='lstm', lstm_eligible=True), 'home_lower': rec(method='statistical'), 'home_upper': rec(method='statistical'),
                        'rent': rec(method='blend', blend_weight=.8), 'stock': rec(method='blend', baseline_eligible=False)},
            'downturn_evaluation': {'series': {k: {'coverage_passed': True, 'lstm': 1.0, 'statistical': 2.0} for k in ('home', 'home_lower', 'home_upper')}}}
    methods, allowed = qualified_methods(meta)
    assert methods == {'home': 'lstm', 'home_lower': 'statistical', 'home_upper': 'statistical', 'rent': 'statistical', 'stock': 'none'}
    assert all('blend' not in v for v in allowed.values())
