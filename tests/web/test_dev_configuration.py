# /tests/web/test_dev_configuration.py
import pytest
from marketmirror.core import config
from marketmirror.security import totp

@pytest.fixture(autouse=True)
def env(monkeypatch):
    for k,v in {'MM_DEPLOYMENT':'development','MM_DATABASE_TARGET':'local','MM_DB_HOST':'127.0.0.1','MM_DB_USER':'local_app','MM_DB_PASSWORD':'fixture','MM_DEV_AUTH_ENABLED':'true','MM_DEV_AUTH_CODE':'4837','MM_LIVE_DB_USER':'read_only','MM_LIVE_DB_PASSWORD':'fixture','MM_LIVE_DB_HOST':'127.0.0.1','MM_LIVE_DB_PORT':'13306','MM_LIVE_DB_READ_ONLY':'true','MM_TEST_DB_HOST':'127.0.0.1','MM_TEST_DB_NAME':'marketmirror_test','MM_TEST_DB_USER':'test_user','MM_TEST_DB_PASSWORD':'fixture'}.items():monkeypatch.setenv(k,v)

def test_local_code_and_database(monkeypatch):
    assert config.database_url().username=='local_app'
    # NFR-SEC-05: two-factor sign-in is always required; no development code exists.
    assert totp.required() and not hasattr(totp,'development_code_matches')
    monkeypatch.setenv('MM_DEPLOYMENT','production')
    assert config.database_url().username=='local_app'

def test_live_preview_and_test_isolation(monkeypatch):
    monkeypatch.setenv('MM_DATABASE_TARGET','live')
    assert config.database_url().username=='read_only'
    assert config.database_url().port==13306
    assert config.database_url(True).username=='test_user'
    monkeypatch.setenv('MM_LIVE_DB_READ_ONLY','false')
    with pytest.raises(ValueError):config.database_url()

def test_direct_remote_requires_tls(monkeypatch):
    monkeypatch.setenv('MM_DATABASE_TARGET','live')
    monkeypatch.setenv('MM_LIVE_DB_HOST','192.0.2.10')
    monkeypatch.setenv('MM_LIVE_DB_SSL_CA','')
    with pytest.raises(ValueError,match='TLS'):config.database_url()


def test_local_password_and_code_required(monkeypatch):
    from sqlalchemy import create_engine
    from marketmirror.security import auth
    from marketmirror.security import recovery_codes
    from marketmirror.database.repository import Repository
    from auth_fixture import SECRET, fresh_code
    monkeypatch.setenv('MM_ADMIN_TOTP_SECRET',SECRET)
    monkeypatch.setenv('MM_ADMIN_TOTP_ENABLED','false')
    repo=Repository(create_engine('sqlite://'))
    repo.initialize();auth.bootstrap(repo,'ExamplePassword12!')
    try:
        # No setting turns two-factor sign-in off, and the old development code is refused.
        assert auth.login(repo,'admin','ExamplePassword12!','4837') is None
        assert auth.login(repo,'admin','ExamplePassword12!',None) is None
        assert auth.login(repo,'admin','wrong',fresh_code()) is None
        token=auth.login(repo,'admin','ExamplePassword12!',fresh_code())
        assert token and auth.session(repo,token)
        with repo.engine.begin() as c:codes=recovery_codes.create(c,'admin')
        assert len(codes)==10 and recovery_codes.remaining(repo,'admin')==10
        assert auth.login(repo,'admin','wrong',codes[0]) is None
        assert auth.login(repo,'admin','ExamplePassword12!',codes[0])
        assert auth.login(repo,'admin','ExamplePassword12!',codes[0]) is None
        assert auth.login(repo,'admin','ExamplePassword12!',codes[1].replace('-','').lower())
        assert recovery_codes.remaining(repo,'admin')==8
    finally:repo.engine.dispose()
