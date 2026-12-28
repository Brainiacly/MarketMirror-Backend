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


FRED_API='https://api.stlouisfed.org/fred/series/observations'
FRED_SPACING=0.6
_last_fred_call=[0.0]


class ProviderError(requests.ConnectionError):
    """A download that failed on every route; the message names each route and why it failed, with no key in it."""


def reason(exc):
    """A short plain reason for a failed request, safe to show to an administrator."""
    from marketmirror.core import secrets
    if isinstance(exc,requests.HTTPError) and exc.response is not None:
        code=exc.response.status_code
        text={400:'key rejected or series not found',401:'key rejected',403:'refused by the provider',404:'series not found',
              429:'too many requests; wait a minute and try again'}.get(code,'provider server error' if code>=500 else 'request refused')
        return f'HTTP {code}, {text}'
    if isinstance(exc,requests.Timeout) or isinstance(exc,subprocess.TimeoutExpired):return 'timed out'
    if isinstance(exc,requests.ConnectionError):return 'could not connect'
    if isinstance(exc,subprocess.CalledProcessError):return f'curl exit code {exc.returncode}'
    if isinstance(exc,(KeyError,ValueError)):return 'unexpected reply format'
    return secrets.scrub(f'{type(exc).__name__}: {exc}')[:120]


def fred_series(url):
    series=parse_qs(urlparse(url).query).get('id',[''])[0]
    if not re.fullmatch(r'[A-Z0-9]{1,30}',series):raise ValueError('Unknown FRED series')
    return series


def pace_fred():
    """Keeps FRED requests at least FRED_SPACING seconds apart and counts them for the Data updates page."""
    import time
    wait=_last_fred_call[0]+FRED_SPACING-time.monotonic()
    if wait>0:time.sleep(wait)
    _last_fred_call[0]=time.monotonic()
    try:
        from marketmirror.data import fred_usage
        fred_usage.count()
    except Exception:
        pass


def fred_api(url, key):
    """The official FRED API with the key from the server's .env file, returned in the same CSV shape as the graph download."""
    series=fred_series(url)
    pace_fred()
    response=requests.get(FRED_API,params={'series_id':series,'api_key':key,'file_type':'json'},headers=HEADERS,timeout=(5,20))
    response.raise_for_status()
    rows=['observation_date,'+series]+[f"{o['date']},{'' if o.get('value') in ('.',None) else o['value']}" for o in response.json()['observations']]
    out=requests.Response();out.status_code=200;out._content=('\n'.join(rows)+'\n').encode();out.url=url
    return out


def fred_graph(url):
    pace_fred()
    response=requests.get(url,headers=HEADERS,timeout=(5,15))
    response.raise_for_status()
    return response


def fred_curl(url):
    curl=shutil.which('curl')
    if not curl:raise requests.ConnectionError('curl is not installed')
    result=subprocess.run([curl,'-q','-4','--fail','--silent','--show-error','--location','--proto','=https','--proto-redir','=https','-A',HEADERS['User-Agent'],'--connect-timeout','5','--max-time','20','--max-filesize','16777216',url],capture_output=True,check=True,timeout=25)
    response=requests.Response();response.status_code=200;response._content=result.stdout;response.url=url
    return response


def fetch_fred(url):
    """FRED routes in order: the official API when a key is set, the public graph download, then IPv4 curl. Every failed route is reported."""
    from marketmirror.core import secrets
    key=secrets.fred_key()
    routes=([('FRED API',lambda:fred_api(url,key))] if key else [])+[('graph download',lambda:fred_graph(url)),('IPv4 curl',lambda:fred_curl(url))]
    failures=[] if key else ['FRED API: no key set on the server (run backend/api/fred_key.py)']
    for name,route in routes:
        try:
            return route()
        except (requests.RequestException,subprocess.SubprocessError,OSError,ValueError,KeyError) as exc:
            failures.append(f'{name}: {reason(exc)}')
    raise ProviderError(secrets.scrub('FRED download failed. '+'; '.join(failures)))


def fetch_provider(url):
    """Downloads one provider file with the program named in the request."""
    if urlparse(url).hostname=='fred.stlouisfed.org':
        return fetch_fred(url)
    try:
        response=requests.get(url,headers=HEADERS,timeout=(10,45))
        response.raise_for_status()
        return response
    except requests.RequestException as exc:
        raise ProviderError(f'{urlparse(url).hostname}: {reason(exc)}') from exc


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
        # Table 15: store only the published quarterly value. The two following months are supplied in memory as labeled estimates (see quarterly_fill), never stored as verified.
        return [self.row('San Diego, CA',str(pd.Period(date,'M')),value) for date,value in zip(dates,values) if pd.notna(value)]


def number_column(series):
    """Text cells to numbers: thousands commas, $ and % are dropped; FRED's '.' and blank cells are missing. Returns (values, cells that are not numbers)."""
    text=series.astype(str).str.strip()
    missing=text.isin(('','.','nan','NaN','None','NA','N/A','n/a','#N/A'))|series.isna()
    clean=text.str.replace(',','',regex=False).str.replace('$','',regex=False).str.replace('%','',regex=False)
    values=pd.to_numeric(clean.where(~missing),errors='coerce')
    return values,text[values.isna()&~missing]


def column_report(raw):
    """Data updates > Sources and rules > Add a data series: every column of a CSV file with its kind (date, number or text) and examples,
    so the administrator picks the date and value columns from what the file really holds."""
    df=pd.read_csv(BytesIO(raw),dtype=str,keep_default_na=False)
    if df.empty or len(df.columns)<2:raise ValueError('The file needs at least two columns and one row')
    out=[]
    for col in df.columns:
        cells=df[col]
        filled=cells[~cells.str.strip().isin(('','.'))]
        dates=pd.to_datetime(filled,errors='coerce',format='mixed') if len(filled) else pd.Series(dtype='datetime64[ns]')
        numbers,bad=number_column(cells)
        date_share=float(dates.notna().mean()) if len(filled) else 0.
        number_share=1-len(bad)/len(filled) if len(filled) else 0.
        kind='date' if date_share>=.9 and not (number_share>=.9 and filled.str.fullmatch(r'-?[\d,.$%]+').all() and not filled.str.contains('-',regex=False).any()) else 'number' if number_share>=.9 else 'text'
        out.append({'name':str(col),'kind':kind,'filled':int(len(filled)),'bad':int(len(bad)) if kind=='number' else 0,
                    'first':[str(v) for v in filled.head(2)],'last':[str(v) for v in filled.tail(2)]})
    return out


def frequency_of(dates):
    """monthly, quarterly, annual, weekly or daily from the typical gap between dates."""
    d=pd.Series(sorted(pd.to_datetime(dates).dropna().unique()))
    if len(d)<3:return 'irregular'
    gap=float(d.diff().dt.days.median())
    return 'daily' if gap<=2 else 'weekly' if gap<=8 else 'monthly' if gap<=40 else 'quarterly' if gap<=100 else 'annual' if gap<=400 else 'irregular'


def safe_address(address):
    """A FRED series ID, or an https address of a public website. Addresses inside a private network or on this server are refused."""
    import ipaddress,socket
    address=str(address or '').strip()
    if re.fullmatch(r'[A-Za-z0-9_]{1,40}',address):return 'https://fred.stlouisfed.org/graph/fredgraph.csv?id='+address.upper()
    parts=urlparse(address)
    if parts.scheme!='https' or not parts.hostname or parts.username or parts.password:raise ValueError('Enter a FRED series ID (like CUUSA424SEHA) or an https:// address of a CSV file.')
    try:infos=socket.getaddrinfo(parts.hostname,443)
    except OSError as exc:raise ValueError(f'{parts.hostname} could not be found.') from exc
    for info in infos:
        ip=ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            raise ValueError('That address is inside a private network or on this server, so it cannot be used.')
    return address


@dataclass(frozen=True)
class CsvAdapter(Adapter):
    """A data series an administrator added: the chosen date and value columns of a CSV file, averaged to one value per month."""
    date_column:str='DATE'
    value_column:str=''
    region:str='US'
    def parse(self,raw):
        df=pd.read_csv(BytesIO(raw),dtype=str,keep_default_na=False)
        for col in (self.date_column,self.value_column):
            if col not in df.columns:raise ValueError(f'The file no longer has the column "{col}"')
        dates=pd.to_datetime(df[self.date_column],errors='coerce',format='mixed')
        values,bad=number_column(df[self.value_column])
        if len(bad):raise ValueError(f'{len(bad)} cells in "{self.value_column}" are not numbers, first "{bad.iloc[0]}"')
        keep=dates.notna()&values.notna()
        if not keep.any():raise ValueError('No row has both a date and a number')
        series=values[keep].groupby(dates[keep].dt.strftime('%Y-%m')).mean()
        return [self.row(self.region,m,v) for m,v in series.items()]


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

def shiller_columns(df):
    """Find the long-term Treasury rate and CAPE columns by their headings, so a reordered workbook is read correctly or refused."""
    heads={}
    for col in df.columns:
        text=' '.join(str(df.iat[r,col]) for r in range(min(12,len(df))) if isinstance(df.iat[r,col],str)).replace('\n',' ')
        heads[col]=' '.join(text.split())
    gs10=next((c for c,h in heads.items() if 'GS10' in h.upper()),None)
    cape=next((c for c,h in heads.items() if 'CAPE' in h.upper() and 'TR ' not in h.upper() and 'TR\xa0' not in h.upper() and 'EXCESS' not in h.upper() and 'TOTAL RETURN' not in h.upper()),None)
    return {'gs10':gs10,'cape':cape}


def shiller_month(value):
    """Shiller dates are year.month (1871.01, 1871.1 for October); None when the cell is not a date."""
    try:
        d=float(value);year=int(d);month=round((d-year)*100)
    except (TypeError,ValueError,OverflowError):return None
    return f'{year:04}-{month:02}' if 1800<=year<=2100 and 1<=month<=12 else None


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

class ShillerFieldAdapter(ShillerAdapter):
    """One more column of the same Shiller workbook: the long-term Treasury rate (percent), CAPE, or the dividend yield (percent, dividend over price)."""
    def __init__(self,key,field):
        super().__init__(key,'https://shillerdata.com/');object.__setattr__(self,'field',field)
    def parse(self,raw):
        df=pd.read_excel(BytesIO(raw),sheet_name='Data',header=None);out=[];seen=set()
        cols=shiller_columns(df)
        if self.field in ('gs10','cape') and cols[self.field] is None:raise ValueError(f'Shiller workbook has no {"long-term interest rate (GS10)" if self.field=="gs10" else "CAPE"} column')
        for r in range(len(df)):
            month=shiller_month(df.iat[r,0])
            if month is None or month in seen:continue
            try:
                if self.field=='dividend_yield':
                    price=float(df.iat[r,1]);dividend=float(df.iat[r,2]);value=dividend/price*100 if price>0 else math.nan
                else:value=float(df.iat[r,cols[self.field]])
            except (TypeError,ValueError,ZeroDivisionError):continue
            if math.isfinite(value) and value>0:
                out.append(self.row('US',month,value));seen.add(month)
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
