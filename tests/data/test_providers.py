# /tests/data/test_providers.py
from unittest.mock import Mock,patch
import pytest
from marketmirror.data.providers import ZillowAdapter,FredAdapter,Adapter,adapters,validate
from marketmirror.data.maintenance import refresh

def test_zillow():
    a=ZillowAdapter('home','https://example.com'); raw=b'RegionName,2020-01-31,2020-02-29\n"San Diego, CA",300,301\nOther,100,200\n'; rows=a.parse(raw); validate(rows,'home'); assert len(rows)==2; assert len(a.record(raw)['sha256'])==64

def test_fred():
    a=FredAdapter('rate30','https://example.com'); rows=a.parse(b'DATE,RATE\n2020-01-01,3\n2020-01-08,5\n2020-02-01,4\n'); assert rows[0]['value']==4;validate(rows,'rate30')
@pytest.mark.parametrize('rows',[[],[dict(source='home',region='US',month='2020-01',value=-1)],[dict(source='home',region='US',month=m,value=1) for m in ['2020-01','2020-03']],[dict(source='home',region='US',month='2020-01',value=1)]*2])
def test_bad_rows(rows):
    with pytest.raises(ValueError):validate(rows,'home')
def test_download():
    response=Mock(content=b'data');
    with patch('marketmirror.data.providers.requests.get',return_value=response): assert Adapter('a','https://example.com').download()==b'data'
    response.raise_for_status.assert_called_once()
    assert [a.key for a in adapters()]==['home','home_lower','home_upper','rent','rate30','rate15','cpi','stock','fhfa']

def test_refresh_failure():
    a=Mock(key='home'); a.download.side_effect=OSError; repo=Mock(); backup=Mock();refresh(repo,[a],backup);repo.replace.assert_not_called();backup.assert_not_called();assert repo.event.call_args.args[0]=='failed'

def test_refresh_success(tmp_path,monkeypatch):
    monkeypatch.setattr('marketmirror.data.maintenance.ROOT',tmp_path)
    a=FredAdapter('rate30','https://example.com'); repo=Mock();repo.snapshot.return_value=([],[]); backup=Mock()
    with patch.object(FredAdapter,'download',return_value=b'DATE,RATE\n2020-01-01,3\n'):
        refresh(repo,[a],backup)
    backup.assert_called_once();repo.replace.assert_called_once();assert repo.event.call_args.args[0]=='loaded'

def test_shiller_parse(monkeypatch):
    import pandas as pd
    from marketmirror.data.providers import ShillerAdapter
    monkeypatch.setattr(pd,'read_excel',lambda *args,**kwargs:pd.DataFrame([[2020.01,100,12],[2020.02,110,12],[2020.04,120,12],['bad',1,1],[2020.05,-1,1],[2020.06,0,0],[2020.07,125,12],[2020.08,125,12]]))
    a=ShillerAdapter('stock','https://example.com');out=a.parse(b'fixture');assert out[0]['value']==pytest.approx(.11);assert out[1]['value']==pytest.approx(.008)

def test_revisions_and_missing(monkeypatch,tmp_path):
    monkeypatch.setattr('marketmirror.data.maintenance.ROOT',tmp_path)
    a=FredAdapter('rate30','https://example.com');repo=Mock();backup=Mock();raw=b'DATE,RATE\n2020-01-01,3\n';row=a.parse(raw)[0]
    with patch.object(FredAdapter,'download',return_value=raw):
        repo.snapshot.return_value=([a.record(raw)],[row]);refresh(repo,[a],backup);assert repo.event.call_args.args[0]=='unchanged'
        repo.snapshot.return_value=([dict(key='rate30',sha256='x')],[row|dict(value=4)]);refresh(repo,[a],backup);assert repo.event.call_args.args[0]=='loaded'
        repo.snapshot.return_value=([dict(key='rate30',sha256='x')],[row|dict(month='2019-12')]);refresh(repo,[a],backup);assert repo.event.call_args.args[0]=='loaded'
        assert {r['month'] for r in repo.replace.call_args.args[1]}=={'2019-12','2020-01'}
    assert backup.call_count==2 and repo.replace.call_count==2

def test_backup(monkeypatch,tmp_path):
    from marketmirror.data.maintenance import backup
    monkeypatch.setattr('marketmirror.operations.backup_tools.ROOT',tmp_path);monkeypatch.setenv('MM_DB_USER','user');monkeypatch.setenv('MM_DB_PASSWORD','test');monkeypatch.setenv('MM_SECONDARY_BACKUP_ENABLED','false')
    with patch('marketmirror.operations.backup_tools.subprocess.run',side_effect=lambda *a,**kw:kw['stdout'].write(b'dump')):
        dest=backup();assert dest.read_bytes()==b'dump'
    with patch('marketmirror.operations.backup_tools.subprocess.run'):
        with pytest.raises(RuntimeError):backup()

@pytest.mark.parametrize('location',['','runtime','runtime/backups','runtime/secondary'])
def test_backup_requires_separate_path(tmp_path,monkeypatch,location):
    from marketmirror.data.maintenance import backup
    monkeypatch.setattr('marketmirror.operations.backup_tools.ROOT',tmp_path);monkeypatch.setenv('MM_DB_USER','user');monkeypatch.setenv('MM_DB_PASSWORD','test')
    monkeypatch.setenv('MM_SECONDARY_BACKUP_ENABLED','false');monkeypatch.setenv('MM_BACKUP_DIR',str(tmp_path/location) if location else '')
    with patch('marketmirror.operations.backup_tools.subprocess.run',side_effect=lambda *a,**kw:kw['stdout'].write(b'dump')) as run:
        assert backup().read_bytes()==b'dump';run.assert_called_once()


def test_fhfa_quarterly_and_scope():
    from marketmirror.data.providers import FhfaAdapter,adapters
    fhfa=FhfaAdapter('fhfa','https://example.com')
    rows=fhfa.parse(b'DATE,HPI\n2020-01-01,100\n2020-04-01,110\n2020-07-01,.\n')
    assert [r['month'] for r in rows]==['2020-01','2020-04'] and rows[1]['value']==110
    from marketmirror.data.providers import quarterly_fill
    assert quarterly_fill({r['month']:r['value'] for r in rows})=={'2020-02':100,'2020-03':100,'2020-05':110,'2020-06':110}
    from marketmirror.data.estimates import observed_maps
    data=observed_maps(rows)['fhfa'];assert data['2020-03']==100 and len(data)==6

def test_shiller_discovery():
    from marketmirror.data.providers import ShillerAdapter
    page=Mock(url='https://shillerdata.com/',text='<a href="https://shillerdata.com/ie_data.xls">Data</a>')
    workbook=Mock(content=b'xls')
    with patch('marketmirror.data.providers.requests.get',side_effect=[page,workbook]):
        a=ShillerAdapter('stock','https://shillerdata.com/');assert a.download()==b'xls';assert a.url.endswith('ie_data.xls')
    with patch('marketmirror.data.providers.requests.get',return_value=workbook):assert a.download()==b'xls'
    page.text='<a href="https://img1.wsimg.com/blobby/opaque.xlsx">Download workbook</a>'
    with patch('marketmirror.data.providers.requests.get',side_effect=[page,workbook]):
        a=ShillerAdapter('stock','https://shillerdata.com/');assert a.download()==b'xls';assert a.url.endswith('opaque.xlsx')
    page.text='<a href="http://img1.wsimg.com/bad.xls">Unsafe link</a><a href="https://elsewhere.example/opaque.xls">Other</a><a href="https://img1.wsimg.com/image.png">Image</a>'

    with patch('marketmirror.data.providers.requests.get',return_value=page):
        with pytest.raises(ValueError):ShillerAdapter('stock','https://shillerdata.com/').download()


def test_cpi_missing_observations_preserved(tmp_path,monkeypatch):
    monkeypatch.setattr('marketmirror.data.maintenance.ROOT',tmp_path)
    a=FredAdapter('cpi','https://example.com');repo=Mock();repo.snapshot.return_value=([],[]);messages=[]
    with patch.object(FredAdapter,'download',return_value=b'DATE,CPI\n2020-01-01,100\n2020-03-01,104\n'):
        refresh(repo,[a],Mock(),progress=messages.append)
    assert [r['month'] for r in repo.replace.call_args.args[1]]==['2020-01','2020-03']
    assert any('2020-02' in m for m in messages)

def test_fred_names_the_program_and_uses_a_short_read_timeout(monkeypatch):
    # The server has a FRED key, which sends downloads through the API route instead; this test is about the public graph download.
    from marketmirror.core import secrets
    monkeypatch.setattr(secrets,'fred_key',lambda root=None:'')
    response=Mock(content=b'fixture')
    with patch('marketmirror.data.providers.requests.get',return_value=response) as get:
        FredAdapter('rate30','https://fred.stlouisfed.org/graph/fredgraph.csv?id=MORTGAGE30US').download()
    from marketmirror.data.providers import HEADERS
    get.assert_called_once_with('https://fred.stlouisfed.org/graph/fredgraph.csv?id=MORTGAGE30US',headers=HEADERS,timeout=(5,15))
    assert 'MarketMirror' in HEADERS['User-Agent']




def test_failure_reasons_pacing_and_refused_files(monkeypatch):
    import subprocess
    import requests
    from marketmirror.data import providers as p, fred_usage
    assert p.reason(subprocess.CalledProcessError(6, ['curl'])) == 'curl exit code 6'
    assert p.reason(KeyError('x')) == 'unexpected reply format'
    assert p.reason(RuntimeError('odd')) == 'RuntimeError: odd'
    monkeypatch.setattr(fred_usage, 'count', lambda: (_ for _ in ()).throw(RuntimeError('db down')))
    p.pace_fred()
    monkeypatch.setattr(p.requests, 'get', lambda *a, **k: (_ for _ in ()).throw(requests.ConnectionError('no route')))
    with pytest.raises(p.ProviderError, match='example.com: could not connect'):
        p.fetch_provider('https://example.com/file.csv')
    with pytest.raises(ValueError, match='Unknown FRED series'):
        p.fred_series('https://fred.stlouisfed.org/graph/fredgraph.csv?id=bad-id')
    fred = FredAdapter('cpi', 'https://fred.stlouisfed.org/graph/fredgraph.csv?id=CPIAUCSL')
    with pytest.raises(ValueError, match='one date and one data column'):
        fred.parse(b'DATE,A,B\n2020-01-01,1,2\n')
    with pytest.raises(ValueError, match='different series'):
        fred.parse(b'DATE,OTHER\n2020-01-01,1\n')
    with pytest.raises(ValueError, match='no recognized date column'):
        FredAdapter('cpi', 'https://example.com/x.csv').parse(b'WHEN,CPIAUCSL\n2020-01-01,1\n')
    zillow = ZillowAdapter('home', 'https://example.com/z.csv')
    with pytest.raises(ValueError, match='missing RegionName'):
        zillow.parse(b'Name,2020-01-31\nX,1\n')
    with pytest.raises(ValueError, match='missing configured metro'):
        zillow.parse(b'RegionName,2020-01-31\nNowhere,1\n')
    with pytest.raises(ValueError, match='no monthly date columns'):
        zillow.parse(b'RegionName,Size\nSan Diego, CA,1\n'.replace(b'San Diego, CA', b'"San Diego, CA"'))


def test_shiller_rows_that_cannot_be_read_are_skipped(monkeypatch):
    import pandas as pd
    from marketmirror.data import providers as p
    frame = pd.DataFrame([[2020.01, 100, 2], [2020.02, 'n/a', 2], [2020.03, 0, 2], [2020.04, 50, 1]])
    monkeypatch.setattr(p.pd, 'read_excel', lambda *a, **k: frame)
    monkeypatch.setattr(p, 'shiller_columns', lambda df: {'dividend_yield': None, 'gs10': 3, 'cape': None})
    rows = p.ShillerFieldAdapter('dividend_yield', 'dividend_yield').parse(b'')
    assert [r['month'] for r in rows] == ['2020-01', '2020-04']
    frame = pd.DataFrame([['Date', 0, 0, 'GS10'], [2020.01, 1, 1, 2.5], [2020.01, 1, 1, 2.6], [2020.02, 1, 1, 'x']])
    monkeypatch.setattr(p.pd, 'read_excel', lambda *a, **k: frame)
    assert [(r['month'], r['value']) for r in p.ShillerFieldAdapter('gs10', 'gs10').parse(b'')] == [('2020-01', 2.5)]
