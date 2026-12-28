# /tests/operations/test_env_secrets.py
"""Writing one .env entry: names and values are checked, other lines are kept, an empty value removes the entry and a failed write leaves no stray file."""
import os
import pytest
from marketmirror.core import secrets


def test_env_entries_are_checked_set_removed_and_failed_writes_tidied(tmp_path, monkeypatch):
    env = tmp_path / '.env'
    monkeypatch.setattr(secrets, 'env_path', lambda root=None: env)
    with pytest.raises(ValueError, match='capital letters'):
        secrets.write('bad name', 'x')
    with pytest.raises(ValueError, match='cannot contain quotes'):
        secrets.write('MM_X', 'a"b')
    assert secrets.write('MM_X', 'one') is True and env.read_text() == 'MM_X=one\n'
    env.write_text('# note\nexport MM_X=old\nMM_Y=2\n')
    assert secrets.write('MM_X', '') is False and env.read_text() == '# note\nMM_Y=2\n'
    monkeypatch.setattr(secrets.os, 'chmod', lambda *a: (_ for _ in ()).throw(OSError('not allowed here')))
    assert secrets.write('MM_Z', '3') and 'MM_Z=3' in env.read_text()
    monkeypatch.setattr(secrets.os, 'replace', lambda a, b: (_ for _ in ()).throw(OSError('disk full')))
    with pytest.raises(OSError, match='disk full'):
        secrets.write('MM_Z', '4')
    assert sorted(p.name for p in tmp_path.iterdir()) == ['.env'], 'no half-written copy is left behind'
    assert secrets.valid_fred_key('abcdefabcdefabcdefabcdefabcdef12') and not secrets.valid_fred_key(None)
