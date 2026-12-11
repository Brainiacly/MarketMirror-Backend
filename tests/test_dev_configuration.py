# /tests/test_dev_configuration.py
import pytest
from marketmirror import config, totp

@pytest.fixture(autouse=True)
def env(monkeypatch):
    for k,v in {'MM_DEPLOYMENT':'development','MM_DATABASE_TARGET':'local','MM_DB_HOST':'127.0.0.1','MM_DB_USER':'local_app','MM_DB_PASSWORD':'fixture','MM_DEV_AUTH_ENABLED':'true','MM_DEV_AUTH_CODE':'4837','MM_LIVE_DB_USER':'read_only','MM_LIVE_DB_PASSWORD':'fixture','MM_LIVE_DB_HOST':'127.0.0.1','MM_LIVE_DB_PORT':'13306','MM_LIVE_DB_READ_ONLY':'true','MM_TEST_DB_HOST':'127.0.0.1','MM_TEST_DB_NAME':'marketmirror_test','MM_TEST_DB_USER':'test_user','MM_TEST_DB_PASSWORD':'fixture'}.items():monkeypatch.setenv(k,v)

def test_local_code_and_database(monkeypatch):
    assert config.database_url().username=='local_app'
    assert totp.required() and totp.development_code_matches('4837')
    monkeypatch.setenv('MM_DEPLOYMENT','production')
    assert not totp.development_code_matches('4837')
    assert config.database_url().username=='local_app'

def test_live_preview_and_test_isolation(monkeypatch):
    monkeypatch.setenv('MM_DATABASE_TARGET','live')
    assert config.database_url().username=='read_only'
    assert config.database_url().port==13306
    assert config.database_url(True).username=='test_user'
    assert not totp.development_code_matches('4837')
    monkeypatch.setenv('MM_LIVE_DB_READ_ONLY','false')
    with pytest.raises(ValueError):config.database_url()

def test_direct_remote_requires_tls(monkeypatch):
    monkeypatch.setenv('MM_DATABASE_TARGET','live')
    monkeypatch.setenv('MM_LIVE_DB_HOST','192.0.2.10')
    monkeypatch.setenv('MM_LIVE_DB_SSL_CA','')
    with pytest.raises(ValueError,match='TLS'):config.database_url()


def test_local_password_and_code_required(monkeypatch):
    from sqlalchemy import create_engine
    from marketmirror import auth
    from marketmirror.repository import Repository
    repo=Repository(create_engine('sqlite://'))
    repo.initialize();auth.bootstrap(repo,'ExamplePassword12!')
    try:
        assert auth.login(repo,'admin','wrong','4837') is None
        assert auth.login(repo,'admin','ExamplePassword12!',None) is None
        token=auth.login(repo,'admin','ExamplePassword12!','4837')
        assert token and auth.session(repo,token)
        monkeypatch.setenv('MM_DEPLOYMENT','production')
        assert auth.session(repo,token) is None
        assert auth.login(repo,'admin','ExamplePassword12!','4837') is None
    finally:repo.engine.dispose()
