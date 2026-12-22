"""Add or replace the FRED API key.

Run from the backend folder:
    .venv/bin/python -m api.fred_key          (Linux server)
    .venv\\Scripts\\python -m api.fred_key     (Windows)

The script asks for the key without showing it, checks that FRED accepts it,
and only then writes it to the server's .env file. Downloads pick up the new
key on their next request; no restart is needed. Use --remove to delete it.
"""
import getpass
import sys

import requests

from marketmirror.core import secrets
from marketmirror.data.providers import FRED_API, HEADERS, reason

TEST_SERIES = 'MORTGAGE30US'


def test_key(key, get=requests.get):
    """Asks FRED for a small series with this key. Returns None when it works, otherwise the reason."""
    try:
        response = get(FRED_API, params={'series_id': TEST_SERIES, 'api_key': key, 'file_type': 'json', 'limit': 1},
                       headers=HEADERS, timeout=(5, 20))
        response.raise_for_status()
        response.json()['observations']
        return None
    except (requests.RequestException, ValueError, KeyError) as exc:
        return reason(exc)


def main(argv=None, ask=getpass.getpass, show=print, get=requests.get):
    argv = sys.argv[1:] if argv is None else argv
    if argv == ['--remove']:
        secrets.write(secrets.FRED_KEY, '')
        show('FRED key removed from the server settings file. FRED downloads will try the public download only.')
        return 0
    if argv:
        show(__doc__)
        return 2
    show('Paste the FRED API key (32 lowercase letters and digits). It will not be shown as you type.')
    key = ask('FRED API key: ').strip().lower()
    if not secrets.valid_fred_key(key):
        show('That is not a FRED key: it must be exactly 32 lowercase letters and digits. Nothing was changed.')
        return 1
    show('Checking the key with FRED...')
    problem = test_key(key, get)
    if problem:
        show(f'FRED did not accept the key ({problem}). Nothing was changed.')
        return 1
    secrets.write(secrets.FRED_KEY, key)
    show('Key accepted by FRED and saved to the server settings file. The next download uses it.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
