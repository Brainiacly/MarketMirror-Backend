# /marketmirror/security/auth.py
"""Database-backed local administrator authentication. Store no plaintext secrets."""
import hashlib
import hmac
import secrets
from datetime import timedelta
from sqlalchemy import select, insert, update, delete
from marketmirror.database.repository import now
from marketmirror.database.schema import admins, admin_sessions


def password_hash(password):
    salt=secrets.token_hex(16)
    digest=hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),600_000).hex()
    return f'pbkdf2_sha256$600000${salt}${digest}'


def password_matches(password, encoded):
    kind, rounds, salt, digest=encoded.split('$')
    if kind!='pbkdf2_sha256' or rounds!='600000': return False
    actual=hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),int(rounds)).hex()
    return hmac.compare_digest(actual,digest)


def token_hash(token):
    # Domain separation invalidates every password-only session from older builds.
    return hashlib.sha256(('marketmirror:session:v3:totp:'+token).encode()).hexdigest()


def bootstrap(repo,password):
    with repo.engine.begin() as c:
        missing=c.execute(select(admins.c.username).where(admins.c.username=='admin')).first() is None
        if missing and password:
            if len(password)<12 or password.casefold() in ('admin123!','password123!'):
                raise ValueError('Choose a unique administrator password of at least 12 characters in .env')
            c.execute(insert(admins).values(username='admin',password_hash=password_hash(password),failures=0,created_at=now()))
    if missing and not password: raise ValueError('Set MM_ADMIN_PASSWORD for initial administrator setup')


def authenticator_match(c,username,code):
    """Caller holds the administrator row lock. Accept each authenticator code once (replay protection)."""
    from marketmirror.security import totp
    from marketmirror.database.schema import automation_settings
    key='totp:'+username
    prior=c.execute(select(automation_settings.c.payload).where(automation_settings.c.key==key)).scalar_one_or_none() or {}
    from marketmirror.security import enrollment
    counter=totp.match(enrollment.secret(c,username),code,prior.get('counter',-1))
    if counter is None:return False
    if prior:c.execute(update(automation_settings).where(automation_settings.c.key==key).values(payload={'counter':counter}))
    else:c.execute(insert(automation_settings).values(key=key,payload={'counter':counter}))
    return True


def _failed(c,username,record):
    failures=(0 if record['locked_until'] and record['locked_until']<=now() else record['failures'])+1
    c.execute(update(admins).where(admins.c.username==username).values(failures=failures,locked_until=now()+timedelta(minutes=15) if failures>=5 else None))


def _locked(record):
    return record is None or bool(record['locked_until'] and record['locked_until']>now())


def password_step(repo,username,password):
    """First sign-in step: the password. A wrong password counts toward the lockout (NFR-SEC-08)."""
    with repo.engine.begin() as c:
        record=c.execute(select(admins).where(admins.c.username==username).with_for_update()).mappings().first()
        if _locked(record):return False
        if password_matches(password,record['password_hash']):return True
        _failed(c,username,record)
        return False


def code_step(repo,username,code):
    """Second sign-in step: an authenticator code or a one-time recovery code (NFR-SEC-05). Returns a session token."""
    from marketmirror.security import recovery_codes
    from marketmirror.database.schema import events
    with repo.engine.begin() as c:
        record=c.execute(select(admins).where(admins.c.username==username).with_for_update()).mappings().first()
        if _locked(record):return None
        second='authenticator' if authenticator_match(c,username,code) else 'one-time recovery code' if recovery_codes.consume(c,username,code) else None
        if second is None:
            _failed(c,username,record)
            return None
        c.execute(update(admins).where(admins.c.username==username).values(failures=0,locked_until=None))
        c.execute(insert(events).values(created_at=now(),status='security',message='Administrator sign-in with '+second))
        return create_session(c,username)


def login(repo,username,password,code=None):
    """Both steps at once (used to confirm sensitive actions): password plus an authenticator or recovery code."""
    return code_step(repo,username,code) if password_step(repo,username,password) else None


def session(repo,token):
    if not token: return None
    with repo.engine.connect() as c:
        row=c.execute(select(admin_sessions).where(admin_sessions.c.token_hash==token_hash(token),admin_sessions.c.expires_at>now())).mappings().first()
        return dict(row) if row else None


def logout(repo,token):
    with repo.engine.begin() as c: c.execute(delete(admin_sessions).where(admin_sessions.c.token_hash==token_hash(token)))


MINIMUM_PASSWORD=12  # password plus required authenticator code (NFR-SEC-05)
USERNAME=__import__('re').compile(r'^[a-z][a-z0-9_]{2,31}$')


def validate_username(username):
    if not USERNAME.match(username or ''):raise ValueError('Usernames use 3-32 lowercase letters, digits or underscores and start with a letter.')


def accounts(repo):
    with repo.engine.connect() as c:
        return [r['username'] for r in c.execute(select(admins.c.username).order_by(admins.c.username)).mappings()]


def add_account(c,username,password):
    """Create one administrator account (caller holds the transaction). Two-factor setup follows."""
    validate_username(username);validate_password(password)
    if c.execute(select(admins.c.username).where(admins.c.username==username)).first():raise ValueError(f'Account {username} already exists.')
    c.execute(insert(admins).values(username=username,password_hash=password_hash(password),failures=0,created_at=now()))


def remove_account(c,username):
    from marketmirror.database.schema import automation_settings, recovery_codes
    names=[r[0] for r in c.execute(select(admins.c.username))]
    if username not in names:raise ValueError(f'No account named {username}.')
    if len(names)==1:raise ValueError('The last administrator account cannot be removed.')
    c.execute(delete(admin_sessions).where(admin_sessions.c.username==username))
    c.execute(delete(recovery_codes).where(recovery_codes.c.username==username))
    c.execute(delete(automation_settings).where(automation_settings.c.key=='totp:'+username))
    c.execute(delete(admins).where(admins.c.username==username))


def validate_password(password):
    if not MINIMUM_PASSWORD<=len(password)<=256:raise ValueError(f'New password must contain {MINIMUM_PASSWORD}–256 characters')
    if password.casefold() in ('admin123!','password123!','passwordpassword','123456789012345','marketmirror123') or len(set(password))<4:
        raise ValueError('Choose a less predictable password.')


def change_password(repo,username,old,new):
    with repo.engine.begin() as c:
        row=c.execute(select(admins).where(admins.c.username==username).with_for_update()).mappings().one()
        matches=password_matches(old,row['password_hash'])
        if matches:
            validate_password(new)
            c.execute(update(admins).where(admins.c.username==username).values(password_hash=password_hash(new)))
            c.execute(delete(admin_sessions).where(admin_sessions.c.username==username))
    if not matches: raise ValueError('Incorrect current password')


# An administrator stays signed in while working: each page they open moves the end of the session to two hours later,
# so two idle hours sign them out. However busy they are, a sign-in lasts at most twelve hours.
IDLE=timedelta(hours=2)
LONGEST=timedelta(hours=12)


def create_session(c,username):
    c.execute(delete(admin_sessions).where(admin_sessions.c.expires_at<=now()))
    token=secrets.token_urlsafe(32);started=now()
    c.execute(insert(admin_sessions).values(token_hash=token_hash(token),username=username,expires_at=started+IDLE,signed_in_at=started,csrf=secrets.token_hex(32)))
    return token


def touch(repo,token):
    """Count a page the administrator opened as activity; returns the new end of the session, or None when it has ended."""
    if not token:return None
    with repo.engine.begin() as c:
        row=c.execute(select(admin_sessions).where(admin_sessions.c.token_hash==token_hash(token)).with_for_update()).mappings().first()
        if row is None or row['expires_at']<=now():return None
        cap=(row['signed_in_at'] or row['expires_at']-IDLE)+LONGEST
        until=min(now()+IDLE,cap)
        if until-row['expires_at']>timedelta(minutes=1):
            c.execute(update(admin_sessions).where(admin_sessions.c.token_hash==token_hash(token)).values(expires_at=until))
        return max(until,row['expires_at'])


