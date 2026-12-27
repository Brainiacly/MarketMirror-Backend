# /scripts/admin_accounts.py
"""Manage administrator accounts on the server: each has its own password, authenticator and recovery codes."""
USAGE = """Usage (run add and authenticator with the new administrator present; restart Market Mirror afterwards):
    .venv/bin/python -m scripts.admin_accounts list
    .venv/bin/python -m scripts.admin_accounts add USERNAME
    .venv/bin/python -m scripts.admin_accounts authenticator USERNAME   (new or replacement phone)
    .venv/bin/python -m scripts.admin_accounts remove USERNAME"""
import base64, getpass, os, re, secrets, sys
from urllib.parse import quote
from sqlalchemy import delete
from marketmirror.core.config import ROOT, database_url
from marketmirror.database.repository import Repository
from marketmirror.database.design import admin_sessions, authenticators
from marketmirror.security import auth, enrollment, recovery_codes, totp


def save_secret(username, secret, path=None):
    """Remove a key an older version kept in .env for this account (keys are now stored encrypted with the account)."""
    path = path or ROOT / '.env'
    key = totp.env_key(username)
    text = path.read_text(encoding='utf-8-sig') if path.is_file() else ''
    text = re.sub(rf'^\s*{key}=.*\n?', '', text, flags=re.M).rstrip()
    if secret: text += f'\n{key}={secret}'
    temp = path.with_name('.env.accounts.tmp')
    temp.write_text(text + '\n', encoding='utf-8'); os.chmod(temp, 0o600); temp.replace(path)


def enroll(repo, username, ask=getpass.getpass, show=print):
    """Show a new key, require one current code from the phone, then store it and new recovery codes."""
    secret = base64.b32encode(secrets.token_bytes(20)).decode().rstrip('=')
    show(f'On {username}\'s phone, add a time-based account in the authenticator app.')
    show(f'  Account name: Market Mirror:{username}')
    show(f'  Setup key:    {secret}')
    show(f'  Or paste:     otpauth://totp/{quote("Market Mirror:" + username)}?secret={secret}&issuer=Market%20Mirror')
    counter = totp.match(secret, ask('Enter the six-digit code now shown in the app: '))
    if counter is None:
        raise SystemExit('Code not verified; nothing was changed.')
    with repo.engine.begin() as c:
        ident = auth.admin_id(c, username, lock=True)
        c.execute(delete(admin_sessions).where(admin_sessions.c.admin_id == ident))
        c.execute(delete(authenticators).where(authenticators.c.admin_id == ident))
        enrollment.save_secret(c, ident, secret, counter)
        codes = recovery_codes.create(c, username)
    save_secret(username, '')
    show(f'One-time recovery codes for {username}. Each works once if the phone is lost. Store them offline now; they are not shown again:')
    for code in codes: show('  ' + code)


def main(argv=None, ask=getpass.getpass, show=print, confirm=input):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] not in ('list', 'add', 'authenticator', 'remove') or (argv[0] != 'list' and len(argv) != 2):
        raise SystemExit(USAGE)
    command, username = argv[0], (argv[1].strip().lower() if len(argv) > 1 else '')
    repo = Repository.connect(database_url()); repo.initialize()
    try:
        names = auth.accounts(repo)
        if command == 'list':
            with repo.engine.connect() as c:
                found = {name: enrollment.has_authenticator(c, name) for name in names}
            for name in names: show(f'{name}  authenticator {"set" if found[name] else "MISSING"}  recovery codes left {recovery_codes.remaining(repo, name)}')
            return
        if command == 'add':
            auth.validate_username(username)
            if username in names: raise SystemExit(f'Account {username} already exists.')
            password = ask(f'New password for {username} (at least {auth.MINIMUM_PASSWORD} characters): ')
            if password != ask('Type the password again: '): raise SystemExit('Passwords do not match; nothing was changed.')
            auth.validate_password(password)
            with repo.engine.begin() as c: auth.add_account(c, username, password)
            try: enroll(repo, username, ask, show)
            except BaseException:
                with repo.engine.begin() as c: auth.remove_account(c, username)
                raise
            show(f'Account {username} created. Restart Market Mirror, then {username} signs in with the password and a code from their phone.')
        elif command == 'authenticator':
            if username not in names: raise SystemExit(f'No account named {username}.')
            enroll(repo, username, ask, show)
            show(f'Authenticator replaced for {username}; their old phone and codes no longer work. Restart Market Mirror.')
        else:
            if username not in names: raise SystemExit(f'No account named {username}.')
            if confirm(f'Type REMOVE to delete the account {username}: ') != 'REMOVE': return  # pragma: no branch (a return through "finally" is reported as a missing exit)
            with repo.engine.begin() as c: auth.remove_account(c, username)
            save_secret(username, '')
            show(f'Account {username} removed. Restart Market Mirror.')
    except ValueError as error:
        raise SystemExit(str(error))
    finally:
        repo.engine.dispose()


if __name__ == '__main__':
    main()
