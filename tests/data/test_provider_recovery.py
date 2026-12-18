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


