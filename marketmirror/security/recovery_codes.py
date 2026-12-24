# /marketmirror/security/recovery_codes.py
"""NFR-SEC-05 one-time recovery codes for a lost authenticator device."""
import hashlib, re, secrets
from sqlalchemy import select, insert, update, delete
from marketmirror.database.design import recovery_codes, admins
from marketmirror.database.repository import now

COUNT = 10
ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
PATTERN = re.compile(r'^[A-Za-z0-9]{4}-?[A-Za-z0-9]{4}-?[A-Za-z0-9]{4}$')


def normalize(code):
    return re.sub(r'[^A-Z0-9]', '', str(code or '').upper())


def digest(username, code):
    return hashlib.sha256(('marketmirror:recovery:v1:' + username + ':' + normalize(code)).encode()).hexdigest()


def looks_like(code):
    return isinstance(code, str) and bool(PATTERN.fullmatch(code.strip()))


def generate(count=COUNT):
    codes = []
    for _ in range(count):
        raw = ''.join(secrets.choice(ALPHABET) for _ in range(12))
        codes.append(f'{raw[:4]}-{raw[4:8]}-{raw[8:]}')
    return codes


def _admin(c, username):
    return c.execute(select(admins.c.admin_id).where(admins.c.username == username, admins.c.removed_at.is_(None))).scalar_one_or_none()


def create(c, username, count=COUNT, codes=None):
    """Replace every code for this administrator; caller holds the administrator lock."""
    codes = list(codes) if codes else generate(count)
    ident = _admin(c, username)
    if ident is None:
        raise ValueError(f'No account named {username}.')
    c.execute(delete(recovery_codes).where(recovery_codes.c.admin_id == ident))
    c.execute(insert(recovery_codes), [dict(code_hash=digest(username, code), admin_id=ident, created_at=now()) for code in codes])
    return codes


def consume(c, username, code):
    """Return True and mark the code used when it is valid and unused."""
    if not looks_like(code):
        return False
    ident = _admin(c, username)
    if ident is None:
        return False
    changed = c.execute(update(recovery_codes).where(recovery_codes.c.code_hash == digest(username, code), recovery_codes.c.admin_id == ident,
                                                     recovery_codes.c.used_at.is_(None)).values(used_at=now()))
    return changed.rowcount == 1


def remaining(repo, username):
    with repo.engine.connect() as c:
        ident = _admin(c, username)
        if ident is None:
            return 0
        return len(c.execute(select(recovery_codes.c.code_hash).where(recovery_codes.c.admin_id == ident, recovery_codes.c.used_at.is_(None))).all())
