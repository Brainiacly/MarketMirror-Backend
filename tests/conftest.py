# /tests/conftest.py
pytest_plugins = ['scripts.pytest_policy']

import pytest
from marketmirror.security import totp
from auth_fixture import SECRET
@pytest.fixture(autouse=True)
def test_authenticator(monkeypatch):
    monkeypatch.setenv('MM_ADMIN_TOTP_SECRET',SECRET)
    monkeypatch.setenv('MM_AUTH_KEY','ZmVybmV0LXRlc3Qta2V5LW9ubHktMzItYnl0ZXMhISE=')
    monkeypatch.setenv('MM_ADMIN_TOTP_ENABLED','true')
    monkeypatch.setenv('MM_DEPLOYMENT','development')
    monkeypatch.setenv('MM_DATABASE_TARGET','local')
    monkeypatch.setenv('MM_DEV_AUTH_ENABLED','false')
    monkeypatch.setenv('MM_DEV_AUTH_CODE','')
    # Simulate a 30-second step between independent test requests while keeping
    # generation and verification within the accepted adjacent time window.
    counter=[60000000]
    def clock():
        counter[0]+=1
        return counter[0]
    monkeypatch.setattr(totp,'counter_now',clock)




@pytest.fixture(autouse=True)
def isolated_runtime(tmp_path_factory, monkeypatch):
    # Jobs, logs and prepared-data reports written by tests go to a temporary folder, never the checkout.
    from pathlib import Path
    from marketmirror.core import config
    from marketmirror.web import api
    from marketmirror.data import prepared_market
    real = Path(__file__).resolve().parents[1]
    root = tmp_path_factory.mktemp('root')
    for name in ('admin_ui', 'docs', 'start.py', 'marketmirror', 'scripts'):
        (root / name).symlink_to(real / name)
    for module in (config, api, prepared_market):
        monkeypatch.setattr(module, 'ROOT', root)
    return root
