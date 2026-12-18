# /scripts/init_local_admin.py
"""Initialize the first administrator on a LOCAL development DB only.
The new administrator completes password and TOTP enrollment in the website.
Never changes an existing account; do not run this on the VPS.
"""
import os
from sqlalchemy import select
from marketmirror.core.config import database_url
from marketmirror.database.repository import Repository
from marketmirror.database.schema import admins
from marketmirror.security import enrollment


def main():
    if os.getenv('MM_DEPLOYMENT', 'development').strip().lower() != 'development' or os.getenv('MM_DATABASE_TARGET', 'local').strip().lower() != 'local':
        raise SystemExit('Refusing: requires local development mode.')
    url = database_url()
    if url.host not in ('127.0.0.1', 'localhost', '::1'):
        raise SystemExit('Refusing: database must be local.')
    if os.getenv('MM_ADMIN_TOTP_SECRET', '').strip():
        raise SystemExit('Existing authenticator found. Use the existing account; do not reset it.')
    repo = Repository.connect(url)
    try:
        repo.initialize()
        with repo.engine.connect() as c:
            if c.execute(select(admins.c.username).where(admins.c.username == 'admin')).first():
                print('Administrator admin already exists; no account or password was changed.')
                return
        enrollment.encryption_key()
        username, password = enrollment.add(repo, 'admin', 'local setup')
        print('Local administrator created. Temporary credentials (shown once; 72 hours):')
        print('Username:', username)
        print('Temporary password:', password)
        print('Start the local application, then select Admin sign in and complete first sign-in setup.')
    finally:
        repo.engine.dispose()

if __name__ == '__main__':
    main()
