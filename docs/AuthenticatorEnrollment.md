# Individual Authenticator Enrollment

The existing `MM_ADMIN_TOTP_SECRET` and original code remain unchanged. Do not replace
that secret when adding a teammate. The shared username and password remain the same.
New authenticators use an independent randomly generated TOTP secret, stored encrypted
in the existing automation settings table. The original authenticator is labeled
"Original authenticator". The login checks enrolled secrets independently and consumes
accepted time counters to prevent replay. The audit log records the matching label.

## One-time production setup

Before adding anyone, back up the private .env and database using your established
backup procedure. An encryption key is required for additional devices. Generate it
on the Ubuntu backend (not on GitHub). This command reads the existing .env and only
sets a key if none is configured. It never prints the key. Do not run if restoring
an existing database that already contains enrolled additional devices; restore the
original encryption key instead.

```bash
cd /opt/market
.venv/bin/python - <<'PY'
from pathlib import Path
from dotenv import dotenv_values
from cryptography.fernet import Fernet
import re
p = Path('.env')
if not p.is_file():
    raise SystemExit('Existing .env not found; no changes made.')
key = 'MM_ADMIN_AUTHENTICATOR_KEY'
existing = dotenv_values(p, interpolate=False).get(key)
if existing:
    Fernet(existing.encode('ascii'))
    print('Existing authenticator key preserved.')
else:
    text = p.read_text(encoding='utf-8')
    value = Fernet.generate_key().decode('ascii')
    if re.search(r'(?m)^\s*MM_ADMIN_AUTHENTICATOR_KEY\s*=', text):
        text = re.sub(r'(?m)^\s*MM_ADMIN_AUTHENTICATOR_KEY\s*=.*$', key+'='+value, text, count=1)
    else:
        text = text.rstrip('\n')+'\n'+key+'='+value+'\n'
    p.write_text(text, encoding='utf-8')
    print('New private authenticator encryption key configured.')
PY
sudo systemctl restart marketmirror.service
```

Do not share the private key, commit `.env`, or reuse the same key for development
and production. Back up the production key securely alongside recovery procedures.
Loss of that key prevents additional authenticators from signing in. If the original
credential has been revoked, recovery requires restoration of the correct key and
registry. Never replace it casually. Keep the original authenticator until all
additional devices have been successfully tested.

For local development with a LOCAL database, use a separately generated Fernet key
in the development `.env`, only if you intend to test real multi-device enrollment.
The development-only 5252 code cannot authorize enrollment or revocation.

## Enroll each administrator

1. Sign in using your existing shared login and original authenticator on HTTPS.
2. Open Security > Manage Individual Authenticators and Password Policy.
3. Enter a unique name for the new administrator or device. Enter the shared
   password and a fresh real code from your existing enrolled authenticator. If
   your code was just consumed at login, wait for the next code.
4. The new administrator selects manual setup in their authenticator app, enters
   the displayed secret, and chooses time-based, six digits, 30 seconds.
5. Verify a code from that NEW device before enrollment expires (five minutes).
   Do not send secrets by email, screenshots or chat. Use a trusted private setup
   process. The new secret is not displayed again after confirmation.
6. Test login from a separate browser with the new device and the shared password,
   using the next code after enrollment. Repeat for the third administrator.
7. Revoking a device requires a fresh real authenticator code and password; the
   last usable enrolled authenticator cannot be removed. All existing sessions
   are invalidated on revocation or password change.

## Password policy

Default minimum: 12 characters, because sign-in always also needs an authenticator code (NIST SP 800-63B); adjustable minimum 12–128; maximum 256. Optional
uppercase, lowercase, number and special-character requirements are checked on
the backend. Existing password is not changed automatically. Basic predictable
password checks are applied. Existing five-attempt lockout behavior is retained.
Changing the password invalidates all sessions. Share the new password through a
secure password manager rather than chat or email. The policy is not an external
breached-password service. Independent named user accounts would provide stronger
individual accountability than a shared username/password.
