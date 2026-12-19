# /marketmirror/data/providers.py
from io import BytesIO
from dataclasses import dataclass
from datetime import datetime,timezone
import hashlib, re, math
from urllib.parse import urljoin, urlparse
import pandas as pd
import requests
import shutil
import subprocess
from urllib.parse import parse_qs

ZILLOW='https://files.zillowstatic.com/research/public_csvs/'
CITIES=('San Diego, CA',)
# FRED answers 403 Forbidden to requests that do not say who they are, so every download names the program.
HEADERS={'User-Agent':'Mozilla/5.0 (X11; Linux x86_64) MarketMirror/1.0 (+https://brainiacly.github.io/MarketMirror/; educational capstone project)',
         'Accept':'text/csv,text/plain,application/json;q=0.9,*/*;q=0.8'}


def fred_api(url, key):
    """The official FRED API (needs a free key in MM_FRED_API_KEY), returned in the same CSV shape as the graph download."""
    series=parse_qs(urlparse(url).query).get('id',[''])[0]
    if not re.fullmatch(r'[A-Z0-9]{1,30}',series):raise ValueError('Unknown FRED series')
    response=requests.get('https://api.stlouisfed.org/fred/series/observations',params={'series_id':series,'api_key':key,'file_type':'json'},headers=HEADERS,timeout=(5,20))
    response.raise_for_status()
    rows=['observation_date,'+series]+[f"{o['date']},{'' if o.get('value') in ('.',None) else o['value']}" for o in response.json().get('observations',[])]
    out=requests.Response();out.status_code=200;out._content=('\n'.join(rows)+'\n').encode();out.url=url
    return out


def fetch_provider(url):
    # Named requests; for FRED, the official API when a key is set, then a bounded IPv4 curl fallback.
    import os
    fred=urlparse(url).hostname == 'fred.stlouisfed.org'
    try:
        response=requests.get(url,headers=HEADERS,timeout=(5,15) if fred else (10,45))
        response.raise_for_status()
        return response
    except (requests.Timeout, requests.ConnectionError, requests.HTTPError) as exc:
        if not fred or isinstance(exc,requests.HTTPError) and exc.response is not None and exc.response.status_code not in (403,408,429,500,502,503,504):
            raise
        key=os.getenv('MM_FRED_API_KEY','').strip()
        if key:
            try:return fred_api(url,key)
            except (requests.RequestException,ValueError,KeyError):pass
        curl=shutil.which('curl')
        if not curl:raise
        # A fixed, public HTTPS provider URL; no shell, secrets or unbounded retries.
        try:
            result=subprocess.run([curl,'-q','-4','--fail','--silent','--show-error','--location','--proto','=https','--proto-redir','=https','-A',HEADERS['User-Agent'],'--connect-timeout','5','--max-time','20','--max-filesize','16777216',url],capture_output=True,check=True,timeout=25)
        except (subprocess.SubprocessError,OSError) as fallback:
            raise requests.ConnectionError(f'FRED request failed ({type(exc).__name__}); IPv4 curl fallback failed ({type(fallback).__name__})') from fallback
        response=requests.Response();response.status_code=200;response._content=result.stdout;response.url=url
        return response


def fred_columns(adapter, raw):
    df=pd.read_csv(BytesIO(raw))
    if len(df.columns)!=2:raise ValueError('FRED CSV must have one date and one data column')
    expected=parse_qs(urlparse(adapter.url).query).get('id',[])
    if urlparse(adapter.url).hostname=='fred.stlouisfed.org' and expected and str(df.columns[1]).strip().upper()!=expected[0].upper():
        raise ValueError('FRED returned a different series than requested')
    if str(df.columns[0]).strip().lower() not in ('date','observation_date'):raise ValueError('FRED CSV has no recognized date column')
    return pd.to_datetime(df.iloc[:,0],errors='raise'),pd.to_numeric(df.iloc[:,1],errors='coerce')

@dataclass(frozen=True)
class Adapter:
    key:str
    url:str
    def download(self):
        return fetch_provider(self.url).content
    def record(self,raw):
        return dict(key=self.key,url=self.url,retrieved_at=datetime.now(timezone.utc).replace(tzinfo=None),sha256=hashlib.sha256(raw).hexdigest())
    def row(self,region,month,value): return dict(source=self.key,region=region,month=month,value=float(value))
class ZillowAdapter(Adapter):
    def parse(self,raw):
        df=pd.read_csv(BytesIO(raw)); out=[]
        if 'RegionName' not in df.columns:raise ValueError('Zillow CSV missing RegionName column (unexpected file format)')
        selected=df[df.RegionName.isin(CITIES)]
        if selected.empty:raise ValueError('Zillow CSV missing configured metro: '+', '.join(CITIES))
        if not any(re.fullmatch(r'\d{4}-\d{2}-\d{2}',str(col)) for col in df.columns):raise ValueError('Zillow CSV has no monthly date columns')
        for _,row in selected.iterrows():
            for col in df.columns:
                if re.fullmatch(r'\d{4}-\d{2}-\d{2}',col) and pd.notna(row[col]): out.append(self.row(row.RegionName,col[:7],row[col]))
        return out
class FredAdapter(Adapter):
    def parse(self,raw):
        dates,values=fred_columns(self,raw)
        series=values.groupby(dates.dt.strftime('%Y-%m')).mean().dropna()
        return [self.row('US',m,v) for m,v in series.items()]
class FhfaAdapter(FredAdapter):
    def parse(self,raw):
        dates,values=fred_columns(self,raw)
        # Table 15: store only the published quarterly value. The two following months
        # are supplied in memory as labeled estimates (see quarterly_fill), never stored as verified.
        return [self.row('San Diego, CA',str(pd.Period(date,'M')),value) for date,value in zip(dates,values) if pd.notna(value)]


def quarterly_fill(values):
    """Estimated monthly FHFA values: each quarter's index carried to its next two months."""
    out={}
    for month,value in values.items():
        start=pd.Period(month,'M')
        if start.month not in (1,4,7,10):continue
        for i in (1,2):
            m=str(start+i)
            if m not in values:out[m]=value
    return out

class ShillerAdapter(Adapter):
    def download(self):
        # The supplied LSTM discovers the current workbook at the author's official site.
        if self.url != 'https://shillerdata.com/': return super().download()
        page=fetch_provider(self.url)
        links=[urljoin(page.url,x.replace('&amp;','&')) for x in re.findall(r'href=[\'"]([^\'"]+)[\'"]',page.text,re.I)]
        url=next((x for x in links if 'ie_data' in x.lower() and ('.xls' in x.lower() or 'download' in x.lower()) and urlparse(x).scheme=='https' and urlparse(x).hostname in ('shillerdata.com','www.shillerdata.com','img1.wsimg.com')),None)
        if url is None:
            url=next((x for x in links if urlparse(x).scheme=='https' and urlparse(x).hostname=='img1.wsimg.com' and '.xls' in x.lower()),None)
        if url is None: raise ValueError('Official Shiller workbook link not found')
        response=fetch_provider(url)
        object.__setattr__(self,'url',url)
        return response.content
    def parse(self,raw):
        df=pd.read_excel(BytesIO(raw),sheet_name='Data',skiprows=7,header=None,usecols=[0,1,2]); out=[]; previous=None
        for date,price,div in df.itertuples(index=False,name=None):
            try:
                d=float(date); p=float(price); dividend=float(div); year=int(d); month=round((d-year)*100)
                if not 1800<=year<=2100 or not 1<=month<=12 or not math.isfinite(p+dividend) or p<=0 or dividend<0: continue
            except (TypeError,ValueError,OverflowError): continue
            period=f'{year:04}-{month:02}'
            if previous and pd.Period(period,'M')-pd.Period(previous[0],'M')==pd.offsets.MonthEnd(1): out.append(self.row('US',period,(p+dividend/12)/previous[1]-1))
            previous=(period,p)
        return out

def adapters():
    """Table 15 sources only."""
    fred='https://fred.stlouisfed.org/graph/fredgraph.csv?id='
    return [ZillowAdapter('home',ZILLOW+'zhvi/Metro_zhvi_uc_sfrcondo_tier_0.33_0.67_sm_sa_month.csv'),
            ZillowAdapter('home_lower',ZILLOW+'zhvi/Metro_zhvi_uc_sfrcondo_tier_0.0_0.33_sm_sa_month.csv'),
            ZillowAdapter('home_upper',ZILLOW+'zhvi/Metro_zhvi_uc_sfrcondo_tier_0.67_1.0_sm_sa_month.csv'),
            ZillowAdapter('rent',ZILLOW+'zori/Metro_zori_uc_sfrcondomfr_sm_month.csv'),
            FredAdapter('rate30',fred+'MORTGAGE30US'),FredAdapter('rate15',fred+'MORTGAGE15US'),FredAdapter('cpi',fred+'CPIAUCNS'),
            ShillerAdapter('stock','https://shillerdata.com/'),FhfaAdapter('fhfa',fred+'ATNHPIUS41740Q')]

def validate(rows,key,allow_gaps=False):
    if not rows: raise ValueError('Empty provider dataset')
    seen=set()
    for r in rows:
        ident=(r['region'],r['month']); value=r['value']; pd.Period(r['month'],'M')
        if r['source']!=key or ident in seen or not math.isfinite(value) or (value<=-1 if key=='stock' else value<=0): raise ValueError('Invalid or duplicate observation')
        seen.add(ident)
    for region in {r['region'] for r in rows}:
        months=sorted(r['month'] for r in rows if r['region']==region)
        if not allow_gaps and key!='cpi' and len(months)!=len(pd.period_range(months[0],months[-1],freq='M')): raise ValueError('Provider has missing internal months')


def active_adapters():
    return adapters()
