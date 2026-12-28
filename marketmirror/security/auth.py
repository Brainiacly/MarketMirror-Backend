# /marketmirror/security/auth.py
"""Database-backed local administrator authentication. Store no plaintext secrets."""
import hashlib
import hmac
import secrets
from datetime import timedelta
from sqlalchemy import select, insert, update, delete
from marketmirror.database.repository import now
from marketmirror.database.design import admins, admin_sessions, authenticators, recovery_codes, events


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


def admin_id(c,username,lock=False):
    """The account's id, or None when there is no current account with that name."""
    q=select(admins.c.admin_id).where(admins.c.username==username,admins.c.removed_at.is_(None))
    return c.execute(q.with_for_update() if lock else q).scalar_one_or_none()


def _record(c,username):
    return c.execute(select(admins).where(admins.c.username==username,admins.c.removed_at.is_(None)).with_for_update()).mappings().first()


def new_admin(c,username,password,temporary=False,expires=None):
    """Insert one account row and return its id."""
    t=now()
    return c.execute(insert(admins).values(username=username,password_hash=password_hash(password),password_set_at=t,password_temporary=temporary,
                                           password_expires_at=expires,setup_completed_at=None,failed_attempts=0,locked_until=None,created_at=t,
                                           removed_at=None)).inserted_primary_key[0]


def bootstrap(repo,password):
    with repo.engine.begin() as c:
        missing=c.execute(select(admins.c.admin_id).where(admins.c.removed_at.is_(None)).limit(1)).first() is None
        if missing and password:
            if len(password)<12 or password.casefold() in ('admin123!','password123!'):
                raise ValueError('Choose a unique administrator password of at least 12 characters in .env')
            new_admin(c,'admin',password)
    if missing and not password: raise ValueError('Set MM_ADMIN_PASSWORD for initial administrator setup')


def authenticator_match(c,username,code):
    """Caller holds the administrator row lock. Accept each authenticator code once (replay protection)."""
    from marketmirror.security import totp, enrollment
    ident=admin_id(c,username)
    if ident is None:return False
    prior=c.execute(select(authenticators.c.last_time_step).where(authenticators.c.admin_id==ident)).scalar_one_or_none()
    counter=totp.match(enrollment.secret(c,username),code,-1 if prior is None else prior)
    if counter is None:return False
    if c.execute(update(authenticators).where(authenticators.c.admin_id==ident).values(last_time_step=counter)).rowcount==0:
        enrollment.save_secret(c,ident,enrollment.secret(c,username),counter)
    return True


def _failed(c,record):
    failures=(0 if record['locked_until'] and record['locked_until']<=now() else record['failed_attempts'])+1
    c.execute(update(admins).where(admins.c.admin_id==record['admin_id']).values(failed_attempts=failures,locked_until=now()+timedelta(minutes=15) if failures>=5 else None))


def _locked(record):
    return record is None or bool(record['locked_until'] and record['locked_until']>now())


def password_step(repo,username,password):
    """First sign-in step: the password. A wrong password counts toward the lockout (NFR-SEC-08)."""
    with repo.engine.begin() as c:
        record=_record(c,username)
        if _locked(record):
            return False
        if password_matches(password,record['password_hash']):
            return True
        _failed(c,record)
        return False


def code_step(repo,username,code):
    """Second sign-in step: an authenticator code or a one-time recovery code (NFR-SEC-05). Returns a session token."""
    from marketmirror.security import recovery_codes as codes
    with repo.engine.begin() as c:
        record=_record(c,username)
        if _locked(record):
            return None
        second='authenticator' if authenticator_match(c,username,code) else 'one-time recovery code' if codes.consume(c,username,code) else None
        if second is None:
            _failed(c,record)
            return None
        c.execute(update(admins).where(admins.c.admin_id==record['admin_id']).values(failed_attempts=0,locked_until=None))
        c.execute(insert(events).values(occurred_at=now(),category='security',description='Administrator sign-in with '+second))
        return create_session(c,username)


def login(repo,username,password,code=None):
    """Both steps at once (used to confirm sensitive actions): password plus an authenticator or recovery code."""
    return code_step(repo,username,code) if password_step(repo,username,password) else None


def _session_query():
    return (select(admin_sessions.c.token_hash,admins.c.username,admin_sessions.c.admin_id,admin_sessions.c.created_at.label('signed_in_at'),
                   admin_sessions.c.expires_at,admin_sessions.c.csrf_token.label('csrf'))
            .join(admins,admins.c.admin_id==admin_sessions.c.admin_id).where(admins.c.removed_at.is_(None)))


def session(repo,token):
    if not token: return None
    with repo.engine.connect() as c:
        row=c.execute(_session_query().where(admin_sessions.c.token_hash==token_hash(token),admin_sessions.c.expires_at>now())).mappings().first()
        return dict(row) if row else None


def logout(repo,token):
    with repo.engine.begin() as c: c.execute(delete(admin_sessions).where(admin_sessions.c.token_hash==token_hash(token)))


MINIMUM_PASSWORD=12  # password plus required authenticator code (NFR-SEC-05)
USERNAME=__import__('re').compile(r'^[a-z][a-z0-9_]{2,31}$')


def validate_username(username):
    if not USERNAME.match(username or ''):raise ValueError('Usernames use 3-32 lowercase letters, digits or underscores and start with a letter.')


def accounts(repo):
    with repo.engine.connect() as c:
        return [r['username'] for r in c.execute(select(admins.c.username).where(admins.c.removed_at.is_(None)).order_by(admins.c.username)).mappings()]


def add_account(c,username,password):
    """Create one administrator account (caller holds the transaction). Two-factor setup follows."""
    validate_username(username);validate_password(password)
    if c.execute(select(admins.c.admin_id).where(admins.c.username==username)).first():raise ValueError(f'Account {username} already exists.')
    return new_admin(c,username,password)


def remove_account(c,username):
    """Remove an account and everything that signs it in. The row itself is kept, marked removed, so its history stays readable."""
    current=[r[0] for r in c.execute(select(admins.c.username).where(admins.c.removed_at.is_(None)))]
    if username not in current:raise ValueError(f'No account named {username}.')
    if len(current)==1:raise ValueError('The last administrator account cannot be removed.')
    ident=admin_id(c,username,lock=True)
    for table in (admin_sessions,recovery_codes,authenticators):
        c.execute(delete(table).where(table.c.admin_id==ident))
    c.execute(update(admins).where(admins.c.admin_id==ident).values(removed_at=now(),username=f'{username}~removed~{ident}',
                                                                    password_hash=password_hash(secrets.token_urlsafe(32))))


def validate_password(password):
    if not MINIMUM_PASSWORD<=len(password)<=256:raise ValueError(f'New password must contain {MINIMUM_PASSWORD}–256 characters')
    if password.casefold() in ('admin123!','password123!','passwordpassword','123456789012345','marketmirror123') or len(set(password))<4:
        raise ValueError('Choose a less predictable password.')


def change_password(repo,username,old,new):
    with repo.engine.begin() as c:
        row=_record(c,username)
        if row is None:
            raise ValueError('This account no longer exists.')
        matches=password_matches(old,row['password_hash'])
        if matches:
            validate_password(new)
            c.execute(update(admins).where(admins.c.admin_id==row['admin_id']).values(password_hash=password_hash(new),password_set_at=now(),
                                                                                    password_temporary=False,password_expires_at=None))
            c.execute(delete(admin_sessions).where(admin_sessions.c.admin_id==row['admin_id']))
    if not matches: raise ValueError('Incorrect current password')


# An administrator stays signed in while working: each page they open moves the end of the session to two hours later,
# so two idle hours sign them out. However busy they are, a sign-in lasts at most twelve hours.
IDLE=timedelta(hours=2)
LONGEST=timedelta(hours=12)


def create_session(c,username):
    c.execute(delete(admin_sessions).where(admin_sessions.c.expires_at<=now()))
    token=secrets.token_urlsafe(32);started=now()
    c.execute(insert(admin_sessions).values(token_hash=token_hash(token),admin_id=admin_id(c,username),created_at=started,expires_at=started+IDLE,
                                            csrf_token=secrets.token_hex(32)))
    return token


def touch(repo,token):
    """Count a page the administrator opened as activity; returns the new end of the session, or None when it has ended."""
    if not token:return None
    with repo.engine.begin() as c:
        row=c.execute(select(admin_sessions).where(admin_sessions.c.token_hash==token_hash(token)).with_for_update()).mappings().first()
        if row is None or row['expires_at']<=now():
            return None
        until=min(now()+IDLE,row['created_at']+LONGEST)
        if until-row['expires_at']>timedelta(minutes=1):
            c.execute(update(admin_sessions).where(admin_sessions.c.token_hash==token_hash(token)).values(expires_at=until))
        return max(until,row['expires_at'])
