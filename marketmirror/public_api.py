# /marketmirror/public_api.py
"""Public structured read models. No administrator credentials, candidate files or job logs."""
from collections import Counter
from .data_viewer import dataset, SHORT, UNITS
from .public_data import SERIES
from .prepared_market import published
from .sql import read
from . import gap_policy
from .forecast_policy import publication_policy


def descriptions():
    return [dict(key=k,name=name,short=SHORT[k],region=region,provider=provider,description=description,unit=UNITS[k]) for k,name,region,provider,description in SERIES]


def monthly_data(repo, year=None, source=None):
    values=dataset(repo)
    keys=[source] if source else list(SHORT)
    years=sorted({int(m[:4]) for k in keys for m in values[k]},reverse=True)
    selected=year if year in years else years[0] if years else None
    months=[]
    if selected:
        for i in range(1,13):
            month=f'{selected}-{i:02d}'; cells={}
            for key in keys:
                item=values[key].get(month)
                cells[key]=None if item is None else {'value':item[0]*100 if key=='stock' else item[0],'kind':item[1]}
            months.append({'month':month,'values':cells})
    return {'years':years,'year':selected,'source':source,'series':descriptions(),'months':months}


def overview(repo):
    values=dataset(repo); prepared=published(repo); policy=publication_policy(prepared.get('verified',{}));models=repo.rows(read.model_rows())
    approved=next((m for m in models if m['state']=='approved'),None)
    public_model=None
    if approved:
        meta=approved.get('metadata_json') or {}
        public_model={'id':approved['id'],**{k:meta.get(k) for k in ('first_month','last_month','train_through','validation_through','features','trained_at')}}
        public_model['methods']=[{'series':k,'method':v.get('method'),'lstm_error':v.get('lstm_error'),'baseline_error':v.get('baseline_error')} for k,v in (meta.get('methods') or {}).items() if k in SHORT and isinstance(v,dict)]
        if not public_model['methods']:
            public_model['methods']=[{'series':k,'method':None,'lstm_error':a,'baseline_error':b} for k,a,b in zip(('home','rent','stock'),meta.get('metrics') or [],meta.get('baseline') or [])]
    sources=[]
    for info in descriptions():
        key=info['key']; series=values[key]; grouped=Counter(kind for _,kind in series.values());actual=sorted(m for m,(_,kind) in series.items() if kind=='Verified');estimates=sorted(m for m,(_,kind) in series.items() if 'estimate' in kind.lower());forecasts=sorted(m for m,(_,kind) in series.items() if 'forecast' in kind.lower());year_rows=[]
        historical=actual+estimates
        if historical:
            for y in range(int(min(historical)[:4]),int(max(historical)[:4])+1):
                months=[f'{y}-{i:02d}' for i in range(1,13)]
                year_rows.append({'year':y,'verified':sum(m in series and series[m][1]=='Verified' for m in months),'estimated':[m for m in months if m in estimates],'missing':[m for m in months if m not in series or m in forecasts]})
        sources.append({**info,'counts':dict(grouped),'first_actual':actual[0] if actual else None,'last_actual':actual[-1] if actual else None,'forecast_through':forecasts[-1] if forecasts else None,'years':year_rows,'used_by_approved':bool(public_model and key in (public_model.get('features') or []))})
    return {'model':public_model,'publication':{'version':prepared.get('version'),'created_at':prepared.get('created_at'),'potential_shared_through':policy.get('shared_through')},'sources':sources,'gap_limits':gap_policy.load(repo).text()}
