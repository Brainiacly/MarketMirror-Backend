# /marketmirror/security/enrollment.py
"""Administrator accounts managed from the admin site (FR-ADM-10, NFR-SEC-05)."""
import base64, os, secrets
from datetime import timedelta
from urllib.parse import quote
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select, insert, update, delete
from marketmirror.core import config
from marketmirror.database.repository import now
from marketmirror.database.design import admins, admin_sessions, authenticators, recovery_codes as recovery_table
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


def _account(c, username, lock=False):
    q = select(admins).where(admins.c.username == username, admins.c.removed_at.is_(None))
    return c.execute(q.with_for_update() if lock else q).mappings().first()


# ---------- authenticator keys ----------
def save_secret(c, admin_id, key, counter=None):
    """Store the account's authenticator key, encrypted, replacing any earlier one."""
    c.execute(delete(authenticators).where(authenticators.c.admin_id == admin_id))
    c.execute(insert(authenticators).values(admin_id=admin_id, secret_encrypted=encryption_key().encrypt(key.encode()).decode(),
                                            last_time_step=counter, enrolled_at=now()))


def stored_secret(c, username):
    row = c.execute(select(authenticators.c.secret_encrypted).join(admins, admins.c.admin_id == authenticators.c.admin_id)
                    .where(admins.c.username == username, admins.c.removed_at.is_(None))).scalar_one_or_none()
    if not row: return ''
    try: return encryption_key().decrypt(row.encode()).decode()
    except (InvalidToken, ValueError): return ''


def secret(c, username):
    """The key saved at First Sign-In Setup always wins."""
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
    row = _account(c, username)
    if row is None:
        return 'setup'
    if row['password_temporary']:
        expires = row['password_expires_at']
        return 'expired' if expires and now() > expires else 'setup'
    return 'active' if has_authenticator(c, username) else 'setup'


def needs_setup(repo, username):
    with repo.engine.connect() as c:
        return state(c, username) == 'setup'


def overview(repo):
    with repo.engine.connect() as c:
        names = [r[0] for r in c.execute(select(admins.c.username).where(admins.c.removed_at.is_(None)).order_by(admins.c.username))]
        return [(name, state(c, name)) for name in names]


def _temporary():
    alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789'
    return '-'.join(''.join(secrets.choice(alphabet) for _ in range(5)) for _ in range(4))


def _start_setup(c, admin_id):
    password = _temporary()
    c.execute(update(admins).where(admins.c.admin_id == admin_id).values(
        password_hash=auth.password_hash(password), password_set_at=now(), password_temporary=True,
        password_expires_at=now() + timedelta(hours=TEMPORARY_HOURS), setup_completed_at=None, failed_attempts=0, locked_until=None))
    for table in (admin_sessions, recovery_table, authenticators):
        c.execute(delete(table).where(table.c.admin_id == admin_id))
    return password


def add(repo, username, by):
    """Create an account and return its temporary password (shown once)."""
    username = (username or '').strip().lower()
    with repo.engine.begin() as c:
        auth.validate_username(username)
        if c.execute(select(admins.c.admin_id).where(admins.c.username == username)).first():
            raise ValueError(f'Account {username} already exists.')
        ident = auth.new_admin(c, username, secrets.token_urlsafe(32))
        password = _start_setup(c, ident)
    repo.event('security', f'Administrator account {username} added by {by}; first sign-in setup pending')
    return username, password


def reset(repo, username, by):
    """Lost phone or forgotten password: issue a new temporary password and require setup again."""
    if username == by: raise ValueError('You cannot reset your own account. Ask another administrator.')
    with repo.engine.begin() as c:
        row = _account(c, username, lock=True)
        if not row:
            raise ValueError(f'No account named {username}.')
        password = _start_setup(c, row['admin_id'])
    repo.event('security', f'Sign-in for {username} reset by {by}; first sign-in setup pending')
    return password


def remove(repo, username, by):
    if username == by: raise ValueError('You cannot remove your own account.')
    with repo.engine.begin() as c:
        auth.remove_account(c, username)
    repo.event('security', f'Administrator account {username} removed by {by}')


def complete(repo, username, new_password, confirm, key, code, codes=None, saved=True):
    """First sign-in: new password, authenticator verified with a current code, recovery codes created. Returns (session token, recovery codes)."""
    if new_password != confirm: raise ValueError('The two passwords do not match.')
    auth.validate_password(new_password)
    counter = totp.match(key, code)
    if counter is None: raise ValueError('The code was not accepted. Check that the key was entered correctly and use the newest code.')
    if not saved: raise ValueError('Save your recovery codes, then select I saved my recovery codes.')
    with repo.engine.begin() as c:
        row = _account(c, username, lock=True)
        if not row:
            raise ValueError('This account no longer exists.')
        if state(c, username) != 'setup': raise ValueError('This account is already set up. Sign in normally.')
        if auth.password_matches(new_password, row['password_hash']):
            raise ValueError('Choose a new password, not the temporary one.')
        c.execute(update(admins).where(admins.c.admin_id == row['admin_id']).values(
            password_hash=auth.password_hash(new_password), password_set_at=now(), password_temporary=False, password_expires_at=None,
            setup_completed_at=now(), failed_attempts=0, locked_until=None))
        save_secret(c, row['admin_id'], key, counter)
        codes = recovery_codes.create(c, username, codes=codes)
        token = auth.create_session(c, username)
    repo.event('security', f'Administrator {username} completed first sign-in setup')
    return token, codes
