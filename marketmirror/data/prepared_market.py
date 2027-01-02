# /marketmirror/data/prepared_market.py
"""Sequential offline gap reconstruction and versioned, shared market projections."""
from datetime import datetime,timezone
from pathlib import Path
import hashlib,json,math,uuid
import numpy as np
import pandas as pd
import torch
from sqlalchemy import select,insert,update
from marketmirror.operations import automation
from marketmirror.data import gap_policy
from marketmirror.data import estimates as gap_engine
from marketmirror.forecasting import five_series as five
from marketmirror.core.config import ROOT
from marketmirror.forecasting.artifact_paths import model_path
from marketmirror.data.estimates import inflation_basis
from marketmirror.database import read
from marketmirror.forecasting.training_settings import TrainingSettings
from marketmirror.forecasting.forecast_policy import publication_policy, operational_endpoint

FORECAST_YEARS=10  # the report's default: forecasts run 10 years past the last verified data; Settings > Schedules and limits can change it
LOWEST_YEARS,HIGHEST_YEARS=1,10  # the scope: nothing is forecast more than 10 years past the last data month


def forecast_years(repo=None):
    """How many years past the last verified data the forecasts run, as set by an administrator (the report's 10 by default)."""
    if repo is None or not hasattr(repo,'engine'):return FORECAST_YEARS
    try:
        from marketmirror.operations import automation
        years=int((automation.load(repo,'forecast_limit') or {}).get('years',FORECAST_YEARS))
    except Exception:
        return FORECAST_YEARS
    return years if LOWEST_YEARS<=years<=HIGHEST_YEARS else FORECAST_YEARS


def save_forecast_years(repo,value):
    try:years=int(str(value).strip())
    except (TypeError,ValueError):raise ValueError('Enter a whole number of years') from None
    if not LOWEST_YEARS<=years<=HIGHEST_YEARS:raise ValueError(f'Choose {LOWEST_YEARS} to {HIGHEST_YEARS} years')
    from marketmirror.operations import automation
    automation.save(repo,'forecast_limit',{'years':years})
    return years

ACTIVE='prepared_market_active'

def active(repo):
    if not hasattr(repo,'engine'):return {}
    return automation.load(repo,ACTIVE)

def snapshot_hash(data):return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()

def market_rows(data):
    return [{'source':k,'region':gap_engine.CITY if k in gap_engine.LOCAL else 'US','month':m,'value':v} for k,s in data.items() for m,v in s.items()]

def read_projection_model(record):
    meta=record['metadata_json'];root=(ROOT/'runtime'/'models').resolve();w=model_path(ROOT,record['artifact']);f=model_path(ROOT,meta['training_data_path'])
    if not all(p.is_relative_to(root) and p.is_file() for p in (w,f)) or five.sha(w)!=meta.get('artifact_sha256') or five.sha(f)!=meta.get('training_data_sha256'):raise ValueError('Approved forecast model artifacts do not match frozen checksums')
    frozen=json.loads(f.read_text(encoding='utf8'));settings=TrainingSettings(**frozen['settings']);net=five.restore_net(len(frozen['features']),settings,torch.load(w,map_location='cpu',weights_only=True))
    _,a,_,_=five.prepare(market_rows(frozen['series']),frozen['features'][5:]);tr,va=frozen['split'];mean=np.array(meta['mean']);sd=np.array(meta['sd']);base=five.baseline(a,tr,meta.get('baseline_policy','legacy-zero-growth'))
    return net,settings,frozen,a,tr,va,mean,sd,base

def recursive(net,history,settings,mean,sd,methods,base,steps,actual=None):
    """One joint trajectory. Every next input uses the *selected* output for every series: the LSTM or the baseline."""
    history=list(np.asarray(history,np.float64));out=[]
    if len(history)<settings.lookback:raise ValueError('Insufficient forecast context')
    with torch.no_grad():
        for i in range(steps):
            x=np.asarray(history[-settings.lookback:]);present=np.isfinite(x);inp=np.concatenate((np.where(present,(x-mean)/sd,0),present.astype(float)),axis=1)
            p=net(five.tensor_for(net,inp[None])).numpy()[0]*sd[:5]+mean[:5]
            chosen=np.array([p[j] if methods[k]=='lstm' else base[j] if methods[k]=='statistical' else np.nan for j,k in enumerate(five.TARGETS)])
            row=np.concatenate((chosen,np.full(len(mean)-5,np.nan)))
            if actual is not None:
                given=actual[i];row=np.where(np.isfinite(given),given,row)
            row[:5]=np.where(np.isfinite(row[:5]) & (row[:5]>-1),row[:5],np.nan)
            out.append(row[:5].copy());history.append(row)
    return np.asarray(out)

def qualified_methods(meta):
    """Table 10 methods recorded at testing; the downturn requirement applies to home values only."""
    out={};allowed={}
    for k in five.TARGETS:
        r=meta.get('methods',{}).get(k,{});d=(meta.get('downturn_evaluation') or {}).get('series',{}).get(k,{})
        limit=r.get('error_limit');allowed[k]=[]
        allowance=1.  # Table 10 has no downturn allowance
        if 'period_checks' in r:
            # Tested under NFR-MOD-03's every-period rule: the method the test settled on already passed every period.
            m=r.get('method');out[k]=m if m in ('lstm','statistical') and limit is not None else 'none';allowed[k]=[out[k]] if out[k]!='none' else []
            continue
        for name,flag in [('lstm','lstm_eligible'),('statistical','baseline_eligible')]:
            # NFR-MOD-03: only home values must also pass the independent housing downturn test.
            worst=d.get('lstm') if name=='lstm' else None
            downturn_ok=not k.startswith('home') or (d.get('coverage_passed') and (name=='statistical' or (worst is not None and d.get('statistical') is not None and worst<=d['statistical']*allowance)))
            if r.get(flag) and limit is not None and downturn_ok:allowed[k].append(name)
        # A series an older model blended falls back to its baseline when that qualifies (Table 10 has no blend).
        method='statistical' if r.get('method')=='blend' else r.get('method')
        out[k]=method if method in allowed[k] else 'none'
    return out,allowed

def path_check(path,a):
    """Reject recursive paths that repeatedly exceed observed annual stress bounds. Historical extremes are a screening guard, not a calibrated prediction interval."""
    bad=set();evidence={}
    for j,k in enumerate(five.TARGETS):
        hist=np.array([np.prod(1+a[i:i+12,j])-1 for i in range(len(a)-11) if np.isfinite(a[i:i+12,j]).all()]);annual=np.array([np.prod(1+path[i:i+12,j])-1 for i in range(0,len(path)-11,12)])
        if len(hist)<12 or not len(annual) or not np.isfinite(path[:,j]).all() or not np.isfinite(annual).all():bad.add(k);continue
        # Annual extremes plus a small tolerance; negative returns are not clipped.
        lo,hi=float(hist.min()),float(hist.max());margin=max(.02,(hi-lo)*.1)
        # Long-run annualized growth must remain within observed ten-year rolling CAGR envelope (when available).
        long=np.array([np.prod(1+a[i:i+120,j])**.1-1 for i in range(len(a)-119) if np.isfinite(a[i:i+120,j]).all()]);cagr=float(np.exp(np.log1p(path[:,j]).mean()*12)-1)
        failed=bool((annual<lo-margin).any() or (annual>hi+margin).any())
        if len(long):failed|=cagr<float(long.min())-.03 or cagr>float(long.max())+.03
        if failed:bad.add(k)
        evidence[k]={'historical_annual_min':lo,'historical_annual_max':hi,'projection_annual_min':float(annual.min()),'projection_annual_max':float(annual.max()),'projection_annualized':cagr,'annual_tolerance':margin,'historical_ten_year_cagr_min':float(long.min()) if len(long) else None,'historical_ten_year_cagr_max':float(long.max()) if len(long) else None,'ten_year_cagr_tolerance':.03,'passed':not failed}
    return bad,evidence

def forecast(data,estimates,record,progress=print,horizon=None,extra=None,years=FORECAST_YEARS):
    meta=record['metadata_json'];
    if meta.get('baseline_policy')!=five.BASELINE_POLICY:raise ValueError('Model was tested under an earlier baseline policy; retrain and independently test it under the carry-forward baseline')
    methods,allowed=qualified_methods(meta);net,settings,frozen,a,tr,va,mean,sd,base=read_projection_model(record)
    context={k:dict(data[k])|{m:e['value'] for m,e in estimates.get(k,{}).items() if m not in data[k]} for k in data}
    # Economic indicators the model was trained with are fed in as published (verified values only).
    context.update({k:v for k,v in (extra or {}).items() if k not in context})
    # Anchor at the earliest last observation. Where a series has already published later months, keep its actual values in the shared trajectory rather than overwrite them.
    policy=publication_policy(data)
    if not all(data.get(k) for k in five.TARGETS):raise ValueError('Verified history is missing for one or more required series')
    ends={k:max(data[k]) for k in five.TARGETS};anchor=min(ends.values());latest=max(ends.values());start=pd.Period(anchor,'M');last=pd.Period(latest,'M')
    # Use calendar-period arithmetic for the common endpoint; an explicit smaller request is allowed.
    end=last+years*12
    available=end.ordinal-last.ordinal
    horizon=available if horizon is None else min(horizon,available)
    if horizon<1:raise ValueError('No months to forecast')
    dates=pd.period_range(start+1,last+horizon,freq='M').astype(str).tolist();features=frozen['features'];levels={k:context[k][anchor] for k in five.TARGETS if k!='stock' and anchor in context[k]}
    for k in five.TARGETS:
        if k!='stock' and k not in levels:methods[k]='none'
    def vector(m):
        prev=str(pd.Period(m,'M')-1);out=[]
        for k in features:
            v=context.get(k,{}).get(m,np.nan)
            if k in five.TARGETS and k!='stock':
                before=context[k].get(prev,np.nan);v=v/before-1 if np.isfinite(before) and before>0 else np.nan
            out.append(v)
        return out
    history=np.array([vector(str(m)) for m in pd.period_range(start-settings.lookback+1,start,freq='M')]);actual=np.array([vector(m) for m in dates])
    # A series needs complete verified seed inputs for the recursive forecast.
    failed={k:'Did not qualify under the test rules' for k,v in methods.items() if v=='none'}
    for j,k in enumerate(five.TARGETS):
        if not np.isfinite(history[:,j]).all() and methods[k]!='none':methods[k]='none';failed[k]='Missing verified seed months'
    if all(v=='none' for v in methods.values()):raise ValueError('No series qualified under the test rules, so there is nothing to forecast')
    path=recursive(net,history,settings,mean,sd,methods,base,len(dates),actual)
    _,stress=path_check(path,a)  # recorded for review only; not an acceptance rule in Table 10
    switches=[];back={}
    projections={k:{} for k in data};stamp=datetime.now(timezone.utc).isoformat()
    stopped=set()
    # Table 10: a month is tested when its distance from the last data month is within the horizon its method passed on held-out data
    # (at most the 24 held-out months); later months are a predictive estimate, shown beside the standard baseline.
    tested_months={k:int((meta.get('methods',{}).get(k,{}) or {}).get('supported_months') or 0) for k in five.TARGETS}
    carried={k:context[k][ends[k]] for k in five.TARGETS if k!='stock' and ends[k] in context[k]}
    for m,p in zip(dates,path):
        for j,k in enumerate(five.TARGETS):
            if methods[k]=='none' or k in stopped:continue
            if k=='stock':v=float(p[j])
            else:
                v=context[k].get(m,levels[k]*(1+float(p[j])));levels[k]=v
            if m not in data[k] and m>ends[k]:
                if not math.isfinite(v) or (v<=0 and k!='stock'):
                    # Stop this series here; comparisons cannot run past it (FR-MISS-02).
                    stopped.add(k);failed[k]=f'Forecast stopped at {m}: invalid value';continue
                # FR-RES-09 / Table 10: range from held-out residuals, widened with the horizon.
                q=meta.get('methods',{}).get(k,{}).get('lstm_residual_quantile' if methods[k]=='lstm' else 'baseline_residual_quantile')
                h=pd.Period(m,'M').ordinal-pd.Period(ends[k],'M').ordinal;entry={'value':v,'method':methods[k],'model':record['id'],'as_of':ends[k],'generated_at':stamp}
                entry.update(tested=h<=tested_months[k],horizon=h,baseline=float(base[j]) if k=='stock' else carried.get(k))
                if q is not None and math.isfinite(q) and h>0:
                    width=q/100*(1 if k=='stock' else math.sqrt(h))
                    entry.update(low=max(-.999,v-width) if k=='stock' else max(0.,v*(1-width)),high=v+width if k=='stock' else v*(1+width))
                projections[k][m]=entry
    # Warning signs (a rate shock, a payment squeeze) widen the housing ranges only; every forecast value stays as tested.
    from marketmirror.forecasting import warning_signs
    signs=warning_signs.check(data);warning_signs.widen(projections,signs)
    if signs['signs']:progress('Warning signs: '+'; '.join(s['name'] for s in signs['signs'])+f" (ranges widened {signs['widen']:g}x)")
    # Explicit financial assumptions from verified data, prepared once, not presented as LSTM output.
    for k in ('rate15','rate30','cpi'):
        if not data[k]:continue
        end=max(data[k]);last_value=data[k][end];basis=inflation_basis(data[k]) if k=='cpi' else None
        if k=='cpi' and basis is None:raise ValueError('Insufficient verified CPI for inflation assumption')
        for m in pd.period_range(pd.Period(end,'M')+1,last+horizon,freq='M').astype(str):
            v=last_value*(1+basis[0])**((pd.Period(m,'M').ordinal-pd.Period(end,'M').ordinal)/12) if basis else last_value
            projections[k][m]={'value':v,'method':'Ten-year published CPI average assumption' if basis else 'Last published rate assumption','model':None,'as_of':end,'generated_at':stamp}
    progress(f'Prepared {horizon} months after {latest}; no user assumptions used')
    return projections,{'methods':methods,'warning_signs':signs,'fallbacks':switches,'unavailable_outputs':failed,'cumulative_holdout':back,'annual_stress_screen':stress,'horizon_months':horizon,'policy':policy,'published_through':str(last+horizon),'notice':f'Forecasts run {years} years past the last verified data using the methods that qualified in testing. Uncertainty grows with distance; the range widens with the square root of the horizon.'}

def preflight_candidate(repo,record,progress=print):
    """Read-only check of the actual publication pipeline before changing model state."""
    _,rows=repo.snapshot();data=gap_engine.observed_maps(rows)
    estimates,_=gap_engine.reconstruct(data,gap_policy.load(repo),progress)
    projections,evidence=forecast(data,estimates,record,progress,years=forecast_years(repo))
    if not any(projections.get(k) for k in five.TARGETS):raise ValueError('No qualified forecast outputs')
    return evidence

def indicator_maps(rows):
    from marketmirror.data.indicators import BY_KEY
    out={}
    for r in rows:
        k=r['source'];v=float(r['value'])
        if k in BY_KEY and math.isfinite(v) and (v>=0 if BY_KEY[k].zero_ok else v>0):out.setdefault(k,{})[r['month']]=v
    return out

def prepare(repo,progress=print,stop_requested=None):
    """Publish verified data, Table 15 estimates and approved forecasts as one shared version."""
    from marketmirror.data import indicators as _ind;_ind.install(repo)
    sources,rows=repo.snapshot();data=gap_engine.observed_maps(rows);policy=gap_policy.load(repo)
    if stop_requested and stop_requested():raise RuntimeError("Preparation cancelled; published dataset retained")
    estimates,gaps=gap_engine.reconstruct(data,policy,progress);projections={k:{} for k in data};report={'gaps':gaps,'forecast_policy':publication_policy(data)};model=next((m for m in repo.models() if m['state']=='approved' and m['metadata_json'].get('protocol')=='five-v1' and m['metadata_json'].get('baseline_policy')==five.BASELINE_POLICY and m['metadata_json'].get('eligible') and m['metadata_json'].get('admin_tested')),None)
    if model:
        try:projections,report['forecast']=forecast(data,estimates,model,progress,extra=indicator_maps(rows),years=forecast_years(repo))
        except (ValueError,KeyError,OSError,RuntimeError) as exc:report['forecast']={'blocked':str(exc),**getattr(exc,'evidence',{})};progress('Forecast blocked: '+str(exc))
    else:report['forecast']={'blocked':'No independently tested approved five-output model'}
    previous=published(repo)
    # Actual values that arrived after the previous version: months past the last verified month it was published with.
    report['new_actual_evaluation']=[{'series':k,'month':m,'previous_forecast':e['value'],'actual':data[k][m],'absolute_error':abs(data[k][m]-e['value'])} for k,values in previous.get('forecasts',{}).items() for m,e in values.items() if m in data.get(k,{}) and m>previous.get('coverage',{}).get(k,'')]
    if model and report['forecast'].get('blocked'):
        repo.event('failed','Prepared market refresh blocked: '+report['forecast']['blocked'])
        if previous.get('model_id'):
            progress('Previous forecasts archived; publishing current verified and qualified reconstructed history only.')
    if stop_requested and stop_requested():raise RuntimeError("Preparation cancelled; published dataset retained")
    # A published estimate keeps its value, method and the series it came from (the method's working details are in the report).
    estimates={k:{m:{'value':e['value'],'source':e.get('source') or k,'method':e['method']} for m,e in v.items()} for k,v in estimates.items()}
    version=uuid.uuid4().hex;stamp=datetime.now(timezone.utc).isoformat();payload={'version':version,'created_at':stamp,'data_sha256':snapshot_hash(data),'verified':data,'estimates':estimates,'forecasts':projections,'model_id':model['id'] if model and any(projections.values()) else None,'report':report}
    # One SQL transaction publishes the version and moves the active pointer together.
    from marketmirror.database import market_store, settings_store
    with repo.engine.begin() as c:
        market_store.save(c,payload)
        settings_store.save(c,ACTIVE,{'version':version})
    report_dir=ROOT/'runtime'/'prepared'/version;report_dir.mkdir(parents=True,exist_ok=True);(report_dir/'PreparationSummary.json').write_text(json.dumps(report,indent=2,allow_nan=False),encoding='utf8');progress(f'Published market data version {version}')
    # FR-CALC-05: the minimum cash for every start year, price level and loan type, ready for Compare before anyone enters cash.
    try:
        from marketmirror.finance.comparison import refresh_minimum_cash
        refresh_minimum_cash(repo,progress)
    except Exception as exc:
        progress(f'Minimum cash not worked out yet ({type(exc).__name__}: {exc}); Compare works it out on first use')
    return payload

def published(repo):
    pointer=active(repo);version=pointer.get('version')
    if not version:return {}
    from marketmirror.database import market_store
    from marketmirror.data.estimates import SERIES
    from marketmirror.database.read import observation_view as observations
    with repo.engine.connect() as c:
        rows=[dict(r) for r in c.execute(select(observations).where(observations.c.source.in_(SERIES))).mappings()]
        payload=market_store.load(c,version,SERIES,gap_engine.observed_maps(rows))
    if payload.get('version')!=version:raise ValueError('Prepared market publication is incomplete')
    return payload


