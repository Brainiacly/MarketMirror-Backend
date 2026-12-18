# /marketmirror/core/config.py
"""Validated environment configuration; no embedded credentials."""
import os
from pathlib import Path
from dotenv import load_dotenv
from sqlalchemy import URL

ROOT = Path(__file__).resolve().parents[2]
# Preserve literal passwords, including dollar signs and braces.
load_dotenv(ROOT / '.env', interpolate=False)


def live_preview():
    deployment = os.getenv('MM_DEPLOYMENT', 'development').strip().lower()
    target = os.getenv('MM_DATABASE_TARGET', 'local').strip().lower()
    if target not in ('local', 'live'):
        raise ValueError('MM_DATABASE_TARGET must be local or live')
    return deployment == 'development' and target == 'live'


def database_url(test=False):
    preview = live_preview()
    prefix = 'MM_TEST_DB_' if test else ('MM_LIVE_DB_' if preview else 'MM_DB_')
    name = os.getenv(prefix+'NAME', 'marketmirror_test' if test else 'marketmirror')
    user = os.getenv(prefix+'USER', '')
    password = os.getenv(prefix+'PASSWORD', '')
    if not user or not password or user.casefold() == 'root':
        raise ValueError(f'{prefix}USER and {prefix}PASSWORD must identify a dedicated non-root MySQL account')
    if test and (not name.endswith('_test') or name.casefold() == os.getenv('MM_DB_NAME','marketmirror').casefold() or user.casefold() == os.getenv('MM_DB_USER','').casefold()):
        raise ValueError('Test database must be separate, end with _test, and use different credentials')
    if test and preview and (name.casefold() == os.getenv('MM_LIVE_DB_NAME','marketmirror').casefold() or user.casefold() == os.getenv('MM_LIVE_DB_USER','').casefold()):
        raise ValueError('Test database must be separate from the live database')
    if test and os.getenv(prefix+'HOST','127.0.0.1') not in ('127.0.0.1','localhost','::1'):
        raise ValueError('Test database must be on loopback')
    port = int(os.getenv(prefix+'PORT','3306'))
    if not 1 <= port <= 65535:
        raise ValueError(f'{prefix}PORT must be between 1 and 65535')
    host = os.getenv(prefix+'HOST','127.0.0.1')
    query = {'charset':'utf8mb4'}
    if preview and not test:
        if os.getenv('MM_LIVE_DB_READ_ONLY','true').lower() != 'true' or user.casefold() in ('marketmirror_app',os.getenv('MM_DB_USER','').casefold()):
            raise ValueError('Live preview requires a dedicated read-only database account')
        if host not in ('127.0.0.1','localhost','::1'):
            ca = os.getenv('MM_LIVE_DB_SSL_CA','')
            if not ca or not Path(ca).is_file():
                raise ValueError('Remote live preview requires a trusted MySQL TLS CA file; alternatively use a private loopback tunnel')
            query.update(ssl_ca=ca, ssl_check_hostname='true')
    return URL.create('mysql+pymysql', username=user, password=password,
                      host=host, port=port, database=name, query=query)


