# /marketmirror/data_viewer.py
"""Read-only monthly market viewer; never downloads or generates data."""
from .public_data import SERIES
from .prepared_market import published
from .forecast_policy import publication_policy, allowed_projection

UNITS={'home':'USD','home_lower':'USD','home_upper':'USD','rent':'USD/month','stock':'% monthly return','rate30':'% annual rate','rate15':'% annual rate','cpi':'Index','fhfa':'Index','rent_cpi':'Index','gas':'USD/gallon','dollar':'Index','treasury10':'% annual yield'}
SHORT={'home':'Home (middle)','home_lower':'Home (lower)','home_upper':'Home (upper)','rent':'Rent','stock':'Stock return','rate30':'30-year rate','rate15':'15-year rate','cpi':'CPI','fhfa':'FHFA','rent_cpi':'Rent CPI','gas':'Gasoline','dollar':'Dollar index','treasury10':'Treasury yield'}

# Active viewer columns are sourced from the current report-aligned inventory.
SHORT={k:v for k,v in SHORT.items() if k in {spec[0] for spec in SERIES}}
UNITS={k:v for k,v in UNITS.items() if k in SHORT}

def dataset(repo):
    _,rows=repo.snapshot();actual={k:{} for k in SHORT}
    for row in rows:
        k=row['source']
        if k not in actual:continue
        region=next(spec[2] for spec in SERIES if spec[0]==k)
        if row['region']==region:actual[k][row['month']]=float(row['value'])
    prepared=published(repo);policy=publication_policy(prepared.get('verified',{}));result={k:{m:(v,'Verified') for m,v in values.items()} for k,values in actual.items()}
    for k in result:
        for m,e in prepared.get('estimates',{}).get(k,{}).items():
            result[k].setdefault(m,(float(e['value']),'LSTM estimate' if 'lstm' in e.get('method','').lower() else 'Statistical estimate'))
        for m,e in prepared.get('forecasts',{}).get(k,{}).items():
            if allowed_projection(policy,k,m):
                result[k].setdefault(m,(float(e['value']),'LSTM forecast' if 'lstm' in e.get('method','').lower() else 'Statistical forecast/assumption'))
    return result
