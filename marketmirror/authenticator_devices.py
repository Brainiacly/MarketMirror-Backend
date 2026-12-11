# /marketmirror/authenticator_devices.py
"""Individual TOTP credentials on the shared administrator account.

The existing .env secret and replay counter are preserved. Additional secrets
are encrypted with a separately backed-up Fernet key, never stored in plaintext.
All mutation paths lock the same administrator row as auth.login.
"""
import base64, os, re, secrets, time
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select, insert, update, delete
from .sql.schema import admins, admin_sessions, automation_settings, events
from .repository import now
from . import totp

KEY='admin-authenticators-v1'
POLICY='admin-password-policy-v1'

def get(c,key):
    return c.execute(select(automation_settings.c.payload).where(automation_settings.c.key==key)).scalar_one_or_none()

def save(c,key,value):
    if get(c,key) is None:c.execute(insert(automation_settings).values(key=key,payload=value))
    else:c.execute(update(automation_settings).where(automation_settings.c.key==key).values(payload=value))

def registry(c):
    return get(c,KEY) or {'legacy_enabled':True,'devices':{},'pending':{}}

def lock(c,username):
    return c.execute(select(admins).where(admins.c.username==username).with_for_update()).mappings().one()

def cipher():
    try:return Fernet(os.environ.get('MM_ADMIN_AUTHENTICATOR_KEY','').encode('ascii'))
    except (ValueError,UnicodeError):raise ValueError('Set a valid MM_ADMIN_AUTHENTICATOR_KEY on the backend before enrolling additional authenticators.') from None

def ready():
    try:cipher();return True
    except ValueError:return False

def decrypt(value):
    try:return cipher().decrypt(value.encode('ascii')).decode('ascii')
    except (InvalidToken,ValueError,UnicodeError):return None

def audit(c,message):
    c.execute(insert(events).values(created_at=now(),status='security',message=message))

def match(c,username,code):
    """Caller holds administrator lock. Returns matched label, consumes counter."""
    state=registry(c)
    if state.get('legacy_enabled',True):
        key='totp:'+username;prior=get(c,key) or {}
        counter=totp.match(os.getenv('MM_ADMIN_TOTP_SECRET',''),code,prior.get('counter',-1))
        if counter is not None:
            save(c,key,{'counter':counter});return 'Original authenticator'
    for ident,device in state['devices'].items():
        secret=decrypt(device['secret'])
        if secret is None:continue
        counter=totp.match(secret,code,device.get('counter',-1))
        if counter is not None:
            device['counter']=counter;device['last_used']=now().isoformat();save(c,KEY,state);return device['name']
    return None

def list_devices(repo):
    with repo.engine.connect() as c:state=registry(c)
    result=[('legacy','Original authenticator','Existing .env enrollment')] if state.get('legacy_enabled',True) else []
    result.extend((ident,d['name'],d.get('last_used') or 'Not yet used') for ident,d in state['devices'].items())
    return result

def begin(repo,username,csrf,name):
    name=name.strip()
    if not 1<=len(name)<=60 or any(ord(ch)<32 for ch in name):raise ValueError('Enter a device name of 1–60 characters.')
    enc=cipher();secret=base64.b32encode(secrets.token_bytes(20)).decode('ascii')
    with repo.engine.begin() as c:
        lock(c,username);state=registry(c)
        if len(state['devices'])>=20:raise ValueError('Maximum of 20 additional authenticators.')
        if name.casefold() in {d['name'].casefold() for d in state['devices'].values()} or name.casefold()=='original authenticator':raise ValueError('Choose a unique device name.')
        current=time.time();state['pending']={k:v for k,v in state['pending'].items() if v['expires']>current and k!=csrf}
        if len(state['pending'])>=20:raise ValueError('Too many pending enrollments; try later.')
        state['pending'][csrf]={'name':name,'secret':enc.encrypt(secret.encode()).decode(),'expires':current+300,'attempts':0}
        save(c,KEY,state)
    return secret

def confirm(repo,username,csrf,code):
    ok=False
    with repo.engine.begin() as c:
        lock(c,username);state=registry(c);pending=state['pending'].get(csrf)
        if not pending or pending['expires']<=time.time():raise ValueError('Enrollment expired; start again.')
        secret=decrypt(pending['secret']);counter=totp.match(secret,code) if secret else None
        if counter is None:
            pending['attempts']+=1
            if pending['attempts']>=5:state['pending'].pop(csrf,None)
        else:
            if len(state['devices'])>=20:raise ValueError('Maximum of 20 additional authenticators.')
            if pending['name'].casefold() in {d['name'].casefold() for d in state['devices'].values()}:raise ValueError('Choose a unique device name.')
            state['devices'][secrets.token_hex(12)]={'name':pending['name'],'secret':pending['secret'],'counter':counter,'created':now().isoformat()}
            state['pending'].pop(csrf,None);audit(c,'Authenticator enrolled: '+pending['name']);ok=True
        save(c,KEY,state)
    if not ok:raise ValueError('Invalid code. Restart enrollment if the attempt limit is reached.')

def revoke(repo,username,ident):
    with repo.engine.begin() as c:
        lock(c,username);state=registry(c)
        count=len(state['devices'])+int(state.get('legacy_enabled',True))
        if count<=1:raise ValueError('At least one authenticator must remain enrolled.')
        if ident=='legacy' and state.get('legacy_enabled',True):
            # Require at least one decryptable, confirmed replacement before disabling original.
            if not any(decrypt(d['secret']) for d in state['devices'].values()):raise ValueError('No usable replacement authenticator.')
            state['legacy_enabled']=False;name='Original authenticator'
        elif ident in state['devices']:
            if not state.get('legacy_enabled',True) and not any(k!=ident and decrypt(d['secret']) for k,d in state['devices'].items()):raise ValueError('No usable replacement authenticator.')
            name=state['devices'].pop(ident)['name']
        else:raise ValueError('Unknown authenticator.')
        state['pending']={};save(c,KEY,state);audit(c,'Authenticator revoked: '+name)
        c.execute(delete(admin_sessions).where(admin_sessions.c.username==username))

DEFAULT_POLICY={'minimum':15,'uppercase':False,'lowercase':False,'number':False,'special':False}

def policy(c):return {**DEFAULT_POLICY,**(get(c,POLICY) or {})}

def password_policy(repo):
    with repo.engine.connect() as c:return policy(c)

def validate_password(password,settings):
    if not settings['minimum']<=len(password)<=256:raise ValueError(f"New password must contain {settings['minimum']}–256 characters")
    if password.casefold() in ('admin123!','password123!','passwordpassword','123456789012345','marketmirror123','qwertyuiopasdfgh') or len(set(password))<4:raise ValueError('Choose a less predictable password.')
    for key,predicate in (('uppercase',str.isupper),('lowercase',str.islower),('number',str.isdigit),('special',lambda ch:not ch.isalnum() and not ch.isspace())):
        if settings[key] and not any(predicate(ch) for ch in password):raise ValueError('Password must include '+key+' characters.')

def set_policy(repo,username,data):
    try:minimum=int(data.get('minimum',''))
    except ValueError:raise ValueError('Minimum password length must be 15–128.') from None
    if not 15<=minimum<=128:raise ValueError('Minimum password length must be 15–128.')
    settings={'minimum':minimum,**{k:data.get(k)=='1' for k in ('uppercase','lowercase','number','special')}}
    with repo.engine.begin() as c:
        lock(c,username);save(c,POLICY,settings);audit(c,'Administrator password policy updated')
