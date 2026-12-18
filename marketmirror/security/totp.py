# /marketmirror/security/totp.py
"""RFC 6238 SHA-1, six digits, 30-second period. Secret is never sent by email."""
import base64, hashlib, hmac, os, re, struct, time

def secret_bytes(secret):
    try:
        raw=base64.b32decode(secret.upper().strip()+'='*((-len(secret.strip()))%8),casefold=True)
    except (ValueError, TypeError): raise ValueError('Invalid authenticator secret') from None
    if len(raw)<20: raise ValueError('Authenticator secret must contain at least 160 bits')
    return raw

def code_at(secret, counter):
    digest=hmac.new(secret_bytes(secret),struct.pack('>Q',counter),hashlib.sha1).digest()
    offset=digest[-1]&15
    return f'{(int.from_bytes(digest[offset:offset+4],"big")&0x7fffffff)%1000000:06d}'

def counter_now(): return int(time.time())//30

def match(secret,code,last=-1):
    if not isinstance(code,str) or not re.fullmatch(r'[0-9]{6}',code):return None
    try:
        current=counter_now()
        for counter in (current,current-1,current+1):
            if counter>last and hmac.compare_digest(code_at(secret,counter),code):return counter
    except (ValueError,TypeError): pass
    return None

def env_key(username='admin'):
    """Each administrator account has its own authenticator secret in .env (never in the database)."""
    return 'MM_ADMIN_TOTP_SECRET' if username == 'admin' else 'MM_ADMIN_TOTP_SECRET_' + username.upper()


def secret_for(username='admin'):
    return os.getenv(env_key(username), '')


def configured(username='admin'):
    try:secret_bytes(secret_for(username));return True
    except ValueError:return False


def required():
    """NFR-SEC-05: two-factor sign-in is active in every build with no setting to turn it off."""
    return True
