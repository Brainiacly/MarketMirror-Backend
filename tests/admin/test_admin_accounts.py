# /tests/admin/test_admin_accounts.py
# Several administrators: each has their own password, authenticator and recovery codes (NFR-SEC-05).
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from marketmirror.database.repository import Repository
from marketmirror.security import auth, totp, recovery_codes
from marketmirror.web.api import create_app
from scripts import admin_accounts

PASSWORD = 'A-long-test-password-2026'


@pytest.fixture
def repo(monkeypatch):
    repo = Repository(create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False})); repo.initialize()
    monkeypatch.setenv('MM_ADMIN_PASSWORD', PASSWORD); auth.bootstrap(repo, PASSWORD)
    monkeypatch.setattr(admin_accounts, 'database_url', lambda: 'sqlite://')
    monkeypatch.setattr(admin_accounts.Repository, 'connect', classmethod(lambda cls, url: repo))
    monkeypatch.setattr(repo.engine, 'dispose', lambda: None)
    return repo


def test_add_sign_in_and_remove(repo, isolated_runtime, monkeypatch):
    env = isolated_runtime / '.env'; env.write_text('MM_DATABASE_URL=sqlite://\n', encoding='utf-8')
    monkeypatch.setattr(admin_accounts, 'ROOT', isolated_runtime)
    seen = {}
    def code(prompt):
        secret = seen['secret']; return totp.code_at(secret, totp.counter_now())
    replies = iter([PASSWORD + '-clint', PASSWORD + '-clint'])
    def ask(prompt):
        return code(prompt) if 'six-digit' in prompt else next(replies)
    def show(line):
        if 'Setup key:' in line: seen['secret'] = line.split()[-1]
        seen.setdefault('lines', []).append(line)
    admin_accounts.main(['add', 'Clint'], ask=ask, show=show)
    assert auth.accounts(repo) == ['admin', 'clint']
    text = env.read_text(encoding='utf-8')
    assert f'MM_ADMIN_TOTP_SECRET_CLINT={seen["secret"]}' in text and 'MM_DATABASE_URL=sqlite://' in text
    assert recovery_codes.remaining(repo, 'clint') == 10 and not any(seen['secret'] in l for l in seen['lines'] if 'Setup key' not in l and 'otpauth' not in l)
    # Restarted server reads the new key: the new administrator signs in with their own phone, not the admin's.
    monkeypatch.setenv('MM_ADMIN_TOTP_SECRET_CLINT', seen['secret'])
    with TestClient(create_app(repo)) as client:
        own = totp.code_at(seen['secret'], totp.counter_now())
        assert client.post('/admin/login', data={'username': 'clint', 'password': PASSWORD + '-clint', 'code': own}, follow_redirects=False).status_code == 303
    from auth_fixture import fresh_code
    assert auth.login(repo, 'clint', PASSWORD + '-clint', fresh_code()) is None
    # The last account cannot be removed; removing one account deletes its key and codes.
    admin_accounts.main(['remove', 'clint'], ask=ask, show=show, confirm=lambda _: 'REMOVE')
    assert auth.accounts(repo) == ['admin'] and 'MM_ADMIN_TOTP_SECRET_CLINT' not in env.read_text(encoding='utf-8')
    with pytest.raises(SystemExit, match='last administrator'):
        admin_accounts.main(['remove', 'admin'], ask=ask, show=show, confirm=lambda _: 'REMOVE')


def test_bad_names_wrong_code_and_unknown_users(repo, isolated_runtime, monkeypatch):
    (isolated_runtime / '.env').write_text('', encoding='utf-8'); monkeypatch.setattr(admin_accounts, 'ROOT', isolated_runtime)
    with pytest.raises(SystemExit, match='Usernames use'):
        admin_accounts.main(['add', '9x'], ask=lambda p: PASSWORD, show=lambda l: None)
    with pytest.raises(SystemExit, match='Code not verified'):
        admin_accounts.main(['add', 'brian'], ask=lambda p: '000000' if 'six-digit' in p else PASSWORD, show=lambda l: None)
    assert auth.accounts(repo) == ['admin'] and 'BRIAN' not in (isolated_runtime / '.env').read_text()
    # An unknown username gets the same answer as a wrong password, so accounts cannot be discovered.
    with TestClient(create_app(repo)) as client:
        unknown = client.post('/admin/login', data={'username': 'nobody', 'password': PASSWORD})
        wrong = client.post('/admin/login', data={'username': 'admin', 'password': PASSWORD + 'x'})
        assert unknown.status_code == wrong.status_code == 401 and unknown.text == wrong.text
