# /marketmirror/security/enrollment.py
"""Administrator accounts managed from the admin site (FR-ADM-10, NFR-SEC-05).

An administrator adds an account with a username; Market Mirror creates a temporary password that is
shown once. At first sign-in the new administrator chooses their own password and sets up their
authenticator on the setup page, and saves the ten one-time recovery codes shown there. Resetting an account
does the same for a lost phone or forgotten password. Nothing is done through PowerShell.

Authenticator keys are stored encrypted. The encryption key (MM_AUTH_KEY) lives only in the server's
.env file (NFR-SEC-02), so a database copy alone cannot produce sign-in codes.
"""
import base64, os, secrets
from datetime import timedelta
from urllib.parse import quote
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select, insert, update, delete
from marketmirror.core import config
from marketmirror.database.repository import now
from marketmirror.database.schema import admins, admin_sessions, automation_settings
from marketmirror.security import auth, recovery_codes, totp

TEMPORARY_HOURS = 72
ISSUER = 'Market Mirror'


# ---------- encryption key kept in .env ----------
def encryption_key():
    key = os.getenv('MM_AUTH_KEY', '').strip()
    if not key:
        key = Fernet.generate_key().decode()
        path = config.ROOT / '.env'
        try:
            text = path.read_text(encoding='utf-8-sig') if path.is_file() else ''
            path.write_text(text.rstrip() + f'\nMM_AUTH_KEY={key}\n', encoding='utf-8')
            os.chmod(path, 0o600)
        except OSError as error:
            raise RuntimeError('Add MM_AUTH_KEY to the server .env file (ServerSetup.txt).') from error
        os.environ['MM_AUTH_KEY'] = key
    return Fernet(key.encode())


def _get(c, key):
    return c.execute(select(automation_settings.c.payload).where(automation_settings.c.key == key)).scalar_one_or_none()


def _put(c, key, payload):
    if _get(c, key) is None: c.execute(insert(automation_settings).values(key=key, payload=payload))
    else: c.execute(update(automation_settings).where(automation_settings.c.key == key).values(payload=payload))


def _drop(c, *keys):
    c.execute(delete(automation_settings).where(automation_settings.c.key.in_(keys)))


# ---------- authenticator keys ----------
def stored_secret(c, username):
    payload = _get(c, 'mfa:' + username)
    if not payload: return ''
    try: return encryption_key().decrypt(payload['secret'].encode()).decode()
    except (InvalidToken, KeyError, ValueError): return ''


def secret(c, username):
    """The key saved at First Sign-In Setup always wins. An older key in .env (MM_ADMIN_TOTP_SECRET) is used
    only by an account that has never been set up in the admin site; otherwise a new authenticator would be
    ignored and its codes rejected."""
    return stored_secret(c, username) or totp.secret_for(username)


def has_authenticator(c, username):
    try: totp.secret_bytes(secret(c, username)); return True
    except ValueError: return False


def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip('=')


def setup_link(username, key):
    return f'otpauth://totp/{quote(ISSUER + ":" + username)}?secret={key}&issuer={quote(ISSUER)}'


# ---------- account state ----------
def state(c, username):
    """'active', 'setup' (temporary password, first sign-in pending) or 'expired' (temporary password too old)."""
    payload = _get(c, 'account:' + username) or {}
    if payload.get('setup'):
        expires = payload.get('expires')
        return 'expired' if expires and now().isoformat() > expires else 'setup'
    return 'active' if has_authenticator(c, username) else 'setup'


def needs_setup(repo, username):
    with repo.engine.connect() as c:
        return state(c, username) == 'setup'


def overview(repo):
    with repo.engine.connect() as c:
        return [(name, state(c, name)) for name in [r[0] for r in c.execute(select(admins.c.username).order_by(admins.c.username))]]


def _temporary():
    alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789'
    return '-'.join(''.join(secrets.choice(alphabet) for _ in range(5)) for _ in range(4))


def _start_setup(c, username):
    password = _temporary()
    c.execute(update(admins).where(admins.c.username == username).values(password_hash=auth.password_hash(password), failures=0, locked_until=None))
    c.execute(delete(admin_sessions).where(admin_sessions.c.username == username))
    c.execute(delete(recovery_codes.recovery_codes).where(recovery_codes.recovery_codes.c.username == username))
    _drop(c, 'mfa:' + username, 'totp:' + username)
    _put(c, 'account:' + username, {'setup': True, 'expires': (now() + timedelta(hours=TEMPORARY_HOURS)).isoformat()})
    return password


def add(repo, username, by):
    """Create an account and return its temporary password (shown once)."""
    username = (username or '').strip().lower()
    with repo.engine.begin() as c:
        auth.validate_username(username)
        if c.execute(select(admins.c.username).where(admins.c.username == username)).first():
            raise ValueError(f'Account {username} already exists.')
        c.execute(insert(admins).values(username=username, password_hash=auth.password_hash(secrets.token_urlsafe(32)), failures=0, created_at=now()))
        password = _start_setup(c, username)
    repo.event('security', f'Administrator account {username} added by {by}; first sign-in setup pending')
    return username, password


def reset(repo, username, by):
    """Lost phone or forgotten password: issue a new temporary password and require setup again."""
    if username == by: raise ValueError('You cannot reset your own account. Ask another administrator.')
    with repo.engine.begin() as c:
        if not c.execute(select(admins.c.username).where(admins.c.username == username).with_for_update()).first():
            raise ValueError(f'No account named {username}.')
        password = _start_setup(c, username)
    repo.event('security', f'Sign-in for {username} reset by {by}; first sign-in setup pending')
    return password


def remove(repo, username, by):
    if username == by: raise ValueError('You cannot remove your own account.')
    with repo.engine.begin() as c:
        auth.remove_account(c, username)
        _drop(c, 'account:' + username, 'mfa:' + username)
    repo.event('security', f'Administrator account {username} removed by {by}')


def complete(repo, username, new_password, confirm, key, code, codes=None, saved=True):
    """First sign-in: new password, authenticator verified with a current code, recovery codes created.
    Returns (session token, recovery codes)."""
    if new_password != confirm: raise ValueError('The two passwords do not match.')
    auth.validate_password(new_password)
    counter = totp.match(key, code)
    if counter is None: raise ValueError('The code was not accepted. Check that the key was entered correctly and use the newest code.')
    if not saved: raise ValueError('Save your recovery codes, then select I saved my recovery codes.')
    with repo.engine.begin() as c:
        if not c.execute(select(admins.c.username).where(admins.c.username == username).with_for_update()).first():
            raise ValueError('This account no longer exists.')
        if state(c, username) != 'setup': raise ValueError('This account is already set up. Sign in normally.')
        if auth.password_matches(new_password, c.execute(select(admins.c.password_hash).where(admins.c.username == username)).scalar_one()):
            raise ValueError('Choose a new password, not the temporary one.')
        c.execute(update(admins).where(admins.c.username == username).values(password_hash=auth.password_hash(new_password), failures=0, locked_until=None))
        _put(c, 'mfa:' + username, {'secret': encryption_key().encrypt(key.encode()).decode()})
        _put(c, 'totp:' + username, {'counter': counter})
        _drop(c, 'account:' + username)
        codes = recovery_codes.create(c, username, codes=codes)
        token = auth.create_session(c, username)
    repo.event('security', f'Administrator {username} completed first sign-in setup')
    return token, codes
