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
    assert seen['secret'] not in text and 'MM_DATABASE_URL=sqlite://' in text
    from sqlalchemy import select
    from marketmirror.database.design import authenticators
    from marketmirror.security import enrollment
    stored = repo.rows(select(authenticators.c.secret_encrypted))
    assert len(stored) == 1 and all(seen['secret'] not in r['secret_encrypted'] for r in stored)
    with repo.engine.connect() as c:
        assert enrollment.secret(c, 'clint') == seen['secret']
    assert recovery_codes.remaining(repo, 'clint') == 10 and not any(seen['secret'] in l for l in seen['lines'] if 'Setup key' not in l and 'otpauth' not in l)
    # The new administrator signs in with their own phone, not the admin's.
    with TestClient(create_app(repo)) as client:
        own = totp.code_at(seen['secret'], totp.counter_now())
        assert client.post('/admin/login', data={'username': 'clint', 'password': PASSWORD + '-clint', 'code': own}, follow_redirects=False).status_code == 303
    from auth_fixture import fresh_code
    assert auth.login(repo, 'clint', PASSWORD + '-clint', fresh_code()) is None
    # The last account cannot be removed; removing one account deletes its key and codes.
    admin_accounts.main(['remove', 'clint'], ask=ask, show=show, confirm=lambda _: 'REMOVE')
    assert auth.accounts(repo) == ['admin'] and repo.rows(select(authenticators)) == []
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


def test_listing_usage_duplicates_mismatched_passwords_replacing_a_phone_and_keeping_on_no(repo, isolated_runtime, monkeypatch):
    (isolated_runtime / '.env').write_text('MM_ADMIN_TOTP_SECRET=old\n', encoding='utf-8'); monkeypatch.setattr(admin_accounts, 'ROOT', isolated_runtime)
    lines = []
    for bad in ([], ['delete', 'x'], ['add']):
        with pytest.raises(SystemExit, match='Usage'):
            admin_accounts.main(bad, show=lines.append)
    admin_accounts.main(['list'], show=lines.append)
    assert lines[-1].startswith('admin  authenticator ') and lines[-1].endswith('recovery codes left 0')
    with pytest.raises(SystemExit, match='already exists'):
        admin_accounts.main(['add', 'admin'], ask=lambda p: PASSWORD, show=lines.append)
    replies = iter([PASSWORD, PASSWORD + 'x'])
    with pytest.raises(SystemExit, match='do not match'):
        admin_accounts.main(['add', 'brian'], ask=lambda p: next(replies), show=lines.append)
    for command in ('authenticator', 'remove'):
        with pytest.raises(SystemExit, match='No account named ghost'):
            admin_accounts.main([command, 'ghost'], show=lines.append, confirm=lambda _: 'REMOVE')
    seen = {}

    def show(line):
        if 'Setup key:' in line:
            seen['secret'] = line.split()[-1]
        lines.append(line)
    admin_accounts.main(['authenticator', 'admin'], ask=lambda p: totp.code_at(seen['secret'], totp.counter_now()), show=show)
    assert lines[-1].startswith('Authenticator replaced for admin') and 'MM_ADMIN_TOTP_SECRET' not in (isolated_runtime / '.env').read_text()
    admin_accounts.main(['list'], show=lines.append)
    assert lines[-1] == 'admin  authenticator set  recovery codes left 10'
    assert admin_accounts.main(['remove', 'admin'], show=lines.append, confirm=lambda _: 'no') is None and auth.accounts(repo) == ['admin']


def test_the_key_file_is_written_with_a_key_kept_and_running_it_as_a_script(tmp_path, monkeypatch):
    path = tmp_path / '.env'
    admin_accounts.save_secret('clint', 'ABC', path)
    assert path.read_text().strip().endswith('=ABC')
    import runpy
    from pathlib import Path
    monkeypatch.setattr('sys.argv', ['admin_accounts'])
    with pytest.raises(SystemExit, match='Usage'):
        runpy.run_path(str(Path(admin_accounts.__file__)), run_name='__main__')


def test_enrollment_edges_key_file_unreadable_secret_and_refusals(repo, tmp_path, monkeypatch):
    from marketmirror.security import enrollment
    import marketmirror.core.config as config
    # No key yet: one is made and written to .env, after what was there.
    monkeypatch.delenv('MM_AUTH_KEY', raising=False)
    monkeypatch.setattr(config, 'ROOT', tmp_path)
    (tmp_path / '.env').write_text('MM_DB_USER=mm\n', encoding='utf-8')
    enrollment.encryption_key()
    assert (tmp_path / '.env').read_text().startswith('MM_DB_USER=mm\nMM_AUTH_KEY=')
    # A .env that cannot be written stops with what to do.
    monkeypatch.delenv('MM_AUTH_KEY')
    monkeypatch.setattr(config, 'ROOT', tmp_path / 'missing')
    with pytest.raises(RuntimeError, match='Add MM_AUTH_KEY'):
        enrollment.encryption_key()
    monkeypatch.setattr(config, 'ROOT', tmp_path)
    (tmp_path / '.env').unlink()
    enrollment.encryption_key()
    # A stored key that the current encryption key cannot read counts as none.
    username, password = enrollment.add(repo, 'Brian', 'admin')
    with repo.engine.begin() as c:
        admin_id = c.execute(auth.admins.select().where(auth.admins.c.username == 'brian')).mappings().first()['admin_id']
        enrollment.save_secret(c, admin_id, enrollment.new_secret())
    monkeypatch.setenv('MM_AUTH_KEY', __import__('cryptography.fernet', fromlist=['Fernet']).Fernet.generate_key().decode())
    with repo.engine.connect() as c:
        assert enrollment.stored_secret(c, 'brian') == '' and enrollment.state(c, 'nobody') == 'setup'
    with pytest.raises(ValueError, match='already exists'):
        enrollment.add(repo, 'brian', 'admin')
    with pytest.raises(ValueError, match='No account named ghost'):
        enrollment.reset(repo, 'ghost', 'admin')
    enrollment.remove(repo, 'brian', 'admin')
    key = enrollment.new_secret()
    code = totp.code_at(key, totp.counter_now())
    with pytest.raises(ValueError, match='no longer exists'):
        enrollment.complete(repo, 'brian', PASSWORD + '-x', PASSWORD + '-x', key, code, saved=True)
    other = enrollment.new_secret()
    with pytest.raises(ValueError, match='already set up'):
        enrollment.complete(repo, 'admin', PASSWORD + '-x', PASSWORD + '-x', other, totp.code_at(other, totp.counter_now()), saved=True)


def test_sign_in_refusals_locked_accounts_and_ended_sessions(repo):
    from datetime import timedelta
    from sqlalchemy import create_engine, update
    from sqlalchemy.pool import StaticPool
    from marketmirror.database.design import admins, admin_sessions
    empty = Repository(create_engine('sqlite://', poolclass=StaticPool)); empty.initialize()
    with pytest.raises(ValueError, match='unique administrator password'):
        auth.bootstrap(empty, 'short')
    with pytest.raises(ValueError, match='less predictable'):
        auth.validate_password('aaaaaaaaaaaaaaaa')
    with repo.engine.begin() as c:
        assert auth.authenticator_match(c, 'nobody', '123456') is False
        with pytest.raises(ValueError, match='already exists'):
            auth.add_account(c, 'admin', PASSWORD + '-2')
    with pytest.raises(ValueError, match='no longer exists'):
        auth.change_password(repo, 'nobody', PASSWORD, PASSWORD + '-2')
    with repo.engine.begin() as c:
        c.execute(update(admins).where(admins.c.username == 'admin').values(locked_until=auth.now() + timedelta(hours=1)))
    assert auth.password_step(repo, 'admin', PASSWORD) is False and auth.code_step(repo, 'admin', '123456') is None
    with repo.engine.begin() as c:
        c.execute(update(admins).where(admins.c.username == 'admin').values(locked_until=None))
        token = auth.create_session(c, 'admin')
        c.execute(update(admin_sessions).values(expires_at=auth.now() - timedelta(minutes=1)))
    assert auth.touch(repo, token) is None and auth.touch(repo, 'unknown-token') is None and auth.touch(repo, '') is None
    empty.engine.dispose()


def test_recovery_codes_for_an_account_that_is_gone(repo):
    with repo.engine.begin() as c:
        with pytest.raises(ValueError, match='No account named ghost'):
            recovery_codes.create(c, 'ghost')
        code = recovery_codes.generate(1)[0]
        assert recovery_codes.consume(c, 'ghost', code) is False
    assert recovery_codes.remaining(repo, 'ghost') == 0
