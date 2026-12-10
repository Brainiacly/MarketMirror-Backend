# /tests/test_page_admin_data.py
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from marketmirror.repository import Repository, now
from marketmirror.api import create_app
from marketmirror import data_viewer,training_monitor
from fastapi.testclient import TestClient

def test_update_status_reports_actual_reason_and_nonzero_history():
    repo=Repository(create_engine('sqlite://'));repo.initialize()
    repo.replace(dict(key='home',url='https://example.com',retrieved_at=now(),sha256='a'*64),[dict(source='home',region='San Diego, CA',month='2020-01',value=300000)])
    log='Pipeline started: refresh; 2026-12-09T22:00:00+00:00\nFAILED home: ValueError: Missing date columns\n'
    html=training_monitor.readiness_body(repo,{'manual':log},[],12,five=True)
    assert 'Missing date columns' in html and '1 months' in html and 'January 2020' in html
    assert 'Verified: 0 months' not in html
    repo.engine.dispose()


