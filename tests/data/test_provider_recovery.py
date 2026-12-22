# /tests/data/test_provider_recovery.py
from unittest.mock import Mock,patch
import subprocess
import pytest,requests
from marketmirror.data.providers import FredAdapter,fetch_provider
from marketmirror.data.maintenance import refresh,DownloadCancelled
from marketmirror.forecasting.artifact_paths import model_path

URL='https://fred.stlouisfed.org/graph/fredgraph.csv?id=MORTGAGE30US'
RAW=b'observation_date,MORTGAGE30US\n2026-01-01,6.1\n'

def test_fred_ipv4_curl_fallback():
    with patch('marketmirror.data.providers.requests.get',side_effect=requests.ReadTimeout()),patch('marketmirror.data.providers.shutil.which',return_value='/usr/bin/curl'),patch('marketmirror.data.providers.subprocess.run',return_value=Mock(stdout=RAW)) as curl:
        adapter=FredAdapter('rate30',URL);assert adapter.parse(adapter.download())[0]['value']==6.1
        assert '-4' in curl.call_args.args[0] and '--max-time' in curl.call_args.args[0] and curl.call_args.kwargs['timeout']==25
        assert 'shell' not in curl.call_args.kwargs

def test_fred_fallback_failure_preserves_data():
    adapter=FredAdapter('rate30',URL);repo=Mock();backup=Mock()
    with patch('marketmirror.data.providers.requests.get',side_effect=requests.ReadTimeout()),patch('marketmirror.data.providers.shutil.which',return_value='/usr/bin/curl'),patch('marketmirror.data.providers.subprocess.run',side_effect=subprocess.TimeoutExpired('curl',25)):
        refresh(repo,[adapter],backup)
    repo.replace.assert_not_called();backup.assert_not_called();assert 'retained verified data' in repo.event.call_args.args[1]

def test_fred_rejects_wrong_series():
    with pytest.raises(ValueError,match='different series'):FredAdapter('rate30',URL).parse(RAW.replace(b'MORTGAGE30US',b'CPIAUCNS'))

def test_cancel_preserves_data_before_save(tmp_path,monkeypatch):
    monkeypatch.setattr('marketmirror.data.maintenance.ROOT',tmp_path)
    adapter=FredAdapter('rate30',URL);repo=Mock();backup=Mock();stop=Mock(side_effect=[False,True])
    with patch.object(FredAdapter,'download',return_value=RAW),pytest.raises(DownloadCancelled):refresh(repo,[adapter],backup,stop_requested=stop)
    repo.replace.assert_not_called();backup.assert_not_called()

def test_model_paths_portable_and_confined(tmp_path):
    assert model_path(tmp_path,r'runtime\models\abc\weights.pt')==tmp_path/'runtime/models/abc/weights.pt'
    for value in ('../secret','runtime/models/../../secret','C:/secret','/etc/passwd','runtime/models'):
        with pytest.raises(ValueError):model_path(tmp_path,value)




def test_fred_uses_the_api_key_first_when_set(monkeypatch, tmp_path):
    from marketmirror.core import secrets
    monkeypatch.setattr(secrets, 'ROOT', tmp_path)
    secrets.write(secrets.FRED_KEY, 'a' * 32, root=tmp_path)
    monkeypatch.setattr('marketmirror.data.providers.FRED_SPACING', 0)
    api=Mock(status_code=200);api.json.return_value={'observations':[{'date':'2026-01-01','value':'6.1'},{'date':'2026-01-08','value':'.'}]}
    with patch('marketmirror.data.providers.requests.get',return_value=api) as get:
        adapter=FredAdapter('rate30',URL);assert adapter.parse(adapter.download())[0]['value']==6.1
    assert get.call_count==1 and get.call_args.kwargs['params']['series_id']=='MORTGAGE30US' and get.call_args.kwargs['params']['api_key']=='a'*32


def test_fred_failure_names_every_route_and_hides_the_key(monkeypatch, tmp_path):
    from marketmirror.core import secrets
    from marketmirror.data.providers import ProviderError
    monkeypatch.setattr(secrets, 'ROOT', tmp_path)
    secrets.write(secrets.FRED_KEY, 'b' * 32, root=tmp_path)
    monkeypatch.setattr('marketmirror.data.providers.FRED_SPACING', 0)
    rejected=Mock(status_code=400,url='https://api.stlouisfed.org/x?api_key='+'b'*32);rejected.raise_for_status.side_effect=requests.HTTPError('400 for url ?api_key='+'b'*32,response=rejected)
    with patch('marketmirror.data.providers.requests.get',return_value=rejected),patch('marketmirror.data.providers.shutil.which',return_value=None):
        with pytest.raises(ProviderError) as caught:FredAdapter('rate30',URL).download()
    text=str(caught.value)
    assert 'FRED API: HTTP 400, key rejected' in text and 'graph download: HTTP 400' in text and 'IPv4 curl' in text and 'b'*32 not in text


def test_fred_without_key_says_so_and_tries_curl_with_the_program_name(monkeypatch, tmp_path):
    from marketmirror.core import secrets
    monkeypatch.setattr(secrets, 'ROOT', tmp_path)
    monkeypatch.delenv('MM_FRED_API_KEY',raising=False)
    monkeypatch.setattr('marketmirror.data.providers.FRED_SPACING', 0)
    blocked=Mock(status_code=403);blocked.raise_for_status.side_effect=requests.HTTPError(response=blocked)
    with patch('marketmirror.data.providers.requests.get',return_value=blocked),patch('marketmirror.data.providers.shutil.which',return_value='/usr/bin/curl'),patch('marketmirror.data.providers.subprocess.run',return_value=Mock(stdout=RAW)) as curl:
        adapter=FredAdapter('rate30',URL);assert adapter.parse(adapter.download())[0]['value']==6.1
    assert '-A' in curl.call_args.args[0]


def test_recent_sources_are_not_downloaded_again(monkeypatch):
    from datetime import datetime,timezone
    from marketmirror.data import maintenance
    repo=Mock();repo.snapshot.return_value=([{'key':'rate30','retrieved_at':datetime.now(timezone.utc).replace(tzinfo=None),'sha256':'x'}],[])
    adapter=Mock(key='rate30')
    monkeypatch.setattr(maintenance,'active_adapters',lambda:[adapter])
    maintenance.refresh(repo,backup_fn=Mock())
    adapter.download.assert_not_called();assert repo.event.call_args.args[0]=='skipped'


def test_new_key_takes_effect_without_restart(tmp_path, monkeypatch):
    from marketmirror.core import secrets
    import os
    monkeypatch.delenv('MM_FRED_API_KEY',raising=False)
    secrets.write(secrets.FRED_KEY,'c'*32,root=tmp_path)
    assert secrets.fred_key(tmp_path)=='c'*32
    secrets.write(secrets.FRED_KEY,'d'*32,root=tmp_path)
    assert secrets.fred_key(tmp_path)=='d'*32 and 'MM_FRED_API_KEY' not in os.environ
    assert (tmp_path/'.env').read_text().count('MM_FRED_API_KEY=')==1


def test_every_result_names_its_series_so_the_data_page_can_show_it(tmp_path,monkeypatch):
    from marketmirror.database.repository import series_key
    monkeypatch.setattr('marketmirror.data.maintenance.ROOT',tmp_path)
    adapter=FredAdapter('rate30',URL);repo=Mock();repo.snapshot.return_value=([],[])
    with patch.object(FredAdapter,'download',return_value=RAW):refresh(repo,[adapter],Mock())
    status,message=repo.event.call_args.args[:2]
    assert status=='loaded' and series_key(message)=='rate30' and '1 observations' in message
    repo.snapshot.return_value=([adapter.record(RAW)],[])
    with patch.object(FredAdapter,'download',return_value=RAW):refresh(repo,[adapter],Mock())
    status,message=repo.event.call_args.args[:2]
    assert status=='unchanged' and series_key(message)=='rate30'
    assert series_key('home')=='home' and series_key('Database checked') is None and series_key(None) is None


def test_data_page_reads_results_saved_with_only_the_series_name():
    from sqlalchemy import create_engine,insert
    from marketmirror.database.repository import Repository,now
    from marketmirror.database.schema import events
    from marketmirror.admin.pages.data import latest_events,result_cell
    repo=Repository(create_engine('sqlite://'));repo.initialize()
    with repo.engine.begin() as c:
        c.execute(insert(events),[dict(created_at=now(),status='failed',message='rate30: HTTPError; retained verified data',source='rate30'),
                                  dict(created_at=now(),status='loaded',message='rate30',source=None)])
    newest=next(e for e in latest_events(repo) if e['source']=='rate30')
    assert newest['status']=='loaded' and 'Downloaded, checked and loaded' in result_cell(newest)
