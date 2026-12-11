# /tests/test_authenticator_devices.py
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, select
from marketmirror.repository import Repository
from marketmirror import auth,totp,authenticator_devices as devices
from marketmirror.sql.schema import automation_settings,admin_sessions
from auth_fixture import SECRET

PASS='FixtureOnlyPassword2026!'

def test_device_enrollment_replay_revocation_and_password_policy(monkeypatch):
    monkeypatch.setenv('MM_ADMIN_AUTHENTICATOR_KEY',Fernet.generate_key().decode())
    monkeypatch.setenv('MM_DEPLOYMENT','production')
    monkeypatch.setenv('MM_ADMIN_TOTP_SECRET',SECRET)
    monkeypatch.setattr(totp,'counter_now',lambda:60000100)
    repo=Repository(create_engine('sqlite://'));repo.initialize();auth.bootstrap(repo,PASS)
    legacy=auth.login(repo,'admin',PASS,totp.code_at(SECRET,60000100));assert legacy
    row=auth.session(repo,legacy);secret=devices.begin(repo,'admin',row['csrf'],'Clint')
    assert secret!=SECRET
    assert secret not in str(repo.rows(select(automation_settings)))
    devices.confirm(repo,'admin',row['csrf'],totp.code_at(secret,60000100))
    assert auth.login(repo,'admin',PASS,totp.code_at(secret,60000100)) is None
    monkeypatch.setattr(totp,'counter_now',lambda:60000101)
    assert auth.login(repo,'admin',PASS,totp.code_at(secret,60000101))
    assert auth.login(repo,'admin',PASS,totp.code_at(SECRET,60000101))
    ident=next(x[0] for x in devices.list_devices(repo) if x[1]=='Clint')
    devices.revoke(repo,'admin',ident)
    assert repo.rows(select(admin_sessions))==[]
    monkeypatch.setattr(totp,'counter_now',lambda:60000102)
    assert auth.login(repo,'admin',PASS,totp.code_at(secret,60000102)) is None
    assert auth.login(repo,'admin',PASS,totp.code_at(SECRET,60000102))
    with pytest.raises(ValueError):devices.revoke(repo,'admin','legacy')
    devices.set_policy(repo,'admin',{'minimum':'18','uppercase':'1','number':'1'})
    with pytest.raises(ValueError):auth.change_password(repo,'admin',PASS,'LongNoNumbersPassword')
    auth.change_password(repo,'admin',PASS,'NewLongPassword123!')
    assert not repo.rows(select(admin_sessions))
    repo.engine.dispose()
