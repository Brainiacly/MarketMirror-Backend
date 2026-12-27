# /api/census_key.py
"""Add or replace the Census Bureau API key (free; used for the national property tax by year).

Run from the backend folder:
    .venv/bin/python -m api.census_key          (Linux server)
    .venv\\Scripts\\python -m api.census_key     (Windows)

The script asks for the key without showing it, checks that the Census Bureau accepts it,
and only then writes it to the server's .env file. Downloads pick up the new
key on their next request; no restart is needed. Use --remove to delete it.
"""
import getpass
import re
import sys

import requests

from marketmirror.core import secrets
from marketmirror.data.providers import HEADERS, reason
from marketmirror.finance.national_values import CENSUS, CENSUS_KEY



def test_key(key, get=requests.get):
    """Asks the Census Bureau for one national number with this key. Returns None when it works, otherwise the reason."""
    try:
        response = get(CENSUS.format(year=2019), params={'get': 'B25077_001E', 'for': 'us:1', 'key': key}, headers=HEADERS, timeout=(5, 20))
        response.raise_for_status()
        response.json()[1]
        return None
    except (requests.RequestException, ValueError, KeyError, IndexError) as exc:
        return reason(exc)


def main(argv=None, ask=getpass.getpass, show=print, get=requests.get):
    argv = sys.argv[1:] if argv is None else argv
    if argv == ['--remove']:
        secrets.write(CENSUS_KEY, '')
        show('Census key removed. Property tax goes back to the value typed in Settings > Calculations.')
        return 0
    if argv:
        show(__doc__)
        return 2
    show('Paste the Census API key (40 letters and digits, free at api.census.gov/data/key_signup.html). It will not be shown as you type.')
    key = ask('Census API key: ').strip().lower()
    if not re.fullmatch(r'[a-z0-9]{40}', key):
        show('That is not a Census key: it must be exactly 40 letters and digits. Nothing was changed.')
        return 1
    show('Checking the key with the Census Bureau...')
    problem = test_key(key, get)
    if problem:
        show(f'The Census Bureau did not accept the key ({problem}). Nothing was changed.')
        return 1
    secrets.write(CENSUS_KEY, key)
    show('Key accepted and saved. Select Get national values in Settings > Calculations to download them.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
