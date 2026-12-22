# /marketmirror/core/secrets.py
"""Keys for outside services (NFR-SEC-02).

Keys live only in the server's .env file, never in the database or the code.
The file is re-read whenever it changes, so a key replaced with a script in
backend/api takes effect on the next download without a restart. No function
here returns any part of a key for display.
"""
import os
import re
import stat
import tempfile
from pathlib import Path

from dotenv import dotenv_values

from marketmirror.core.config import ROOT

FRED_KEY = 'MM_FRED_API_KEY'
FRED_KEY_PATTERN = re.compile(r'[a-z0-9]{32}')
NAME_PATTERN = re.compile(r'[A-Z][A-Z0-9_]{2,63}')

_cache = {'path': None, 'mtime': None, 'values': {}}


def env_path(root=None):
    return Path(root or ROOT) / '.env'


def _file_values(root=None):
    path = env_path(root)
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        return {}
    if _cache['path'] != path or _cache['mtime'] != mtime:
        _cache.update(path=path, mtime=mtime, values={k: (v or '') for k, v in dotenv_values(path, interpolate=False).items()})
    return _cache['values']


def get(name, root=None):
    """The current value: the .env file first, then the process environment."""
    value = _file_values(root).get(name, '').strip()
    return value or os.getenv(name, '').strip()


def is_set(name, root=None):
    return bool(get(name, root))


def fred_key(root=None):
    return get(FRED_KEY, root)


def valid_fred_key(value):
    return bool(FRED_KEY_PATTERN.fullmatch((value or '').strip()))


def write(name, value, root=None):
    """Set or remove one entry in .env, keeping every other line exactly as it was."""
    if not NAME_PATTERN.fullmatch(name):
        raise ValueError('Setting names use capital letters, digits and underscores.')
    value = (value or '').strip()
    if any(ch in value for ch in '\r\n"\'') or value.startswith('#'):
        raise ValueError('The value cannot contain quotes, line breaks or start with #.')
    path = env_path(root)
    lines = path.read_text(encoding='utf-8-sig').splitlines() if path.exists() else []
    pattern = re.compile(r'^\s*(?:export\s+)?' + re.escape(name) + r'\s*=')
    kept = [line for line in lines if not pattern.match(line)]
    if value:
        kept.append(f'{name}={value}')
    fd, tmp = tempfile.mkstemp(prefix='.env.', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
            f.write('\n'.join(kept) + '\n')
        try:
            os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    _cache['mtime'] = None
    os.environ.pop(name, None)
    return bool(value)


def scrub(text, *names, root=None):
    """Remove any key value from an error message before it is stored or shown."""
    text = str(text)
    for name in names or (FRED_KEY,):
        value = get(name, root)
        if value:
            text = text.replace(value, '[key hidden]')
    return re.sub(r'(api_key=)[^&\s]+', r'\1[key hidden]', text)
