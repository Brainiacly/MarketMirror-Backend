# /tests/conftest.py
pytest_plugins = ['scripts.pytest_policy']

import os
import pytest
from marketmirror.security import totp
from auth_fixture import SECRET
# The server's .env may close the admin at its own address (MM_ADMIN_SHELL_ONLY). The tests open admin pages directly and test that setting on
# their own, so it is set to false here. Set, not removed: some tests read .env again, and that never replaces a value already set.
os.environ['MM_ADMIN_SHELL_ONLY'] = 'false'
@pytest.fixture(autouse=True)
def test_authenticator(monkeypatch):
    monkeypatch.setenv('MM_ADMIN_TOTP_SECRET',SECRET)
    monkeypatch.setenv('MM_AUTH_KEY','ZmVybmV0LXRlc3Qta2V5LW9ubHktMzItYnl0ZXMhISE=')
    monkeypatch.setenv('MM_ADMIN_TOTP_ENABLED','true')
    monkeypatch.setenv('MM_DEPLOYMENT','development')
    monkeypatch.setenv('MM_DATABASE_TARGET','local')
    monkeypatch.setenv('MM_DEV_AUTH_ENABLED','false')
    monkeypatch.setenv('MM_DEV_AUTH_CODE','')
    # The developer's own .env can point the site at a local preview; tests always start from the published site.
    monkeypatch.delenv('MM_PUBLIC_SITE_URL',raising=False)
    monkeypatch.delenv('MM_LOCAL_FRONTEND_ORIGIN',raising=False)
    # Simulate a 30-second step between independent test requests while keeping generation and verification within the accepted adjacent time window.
    counter=[60000000]
    def clock():
        counter[0]+=1
        return counter[0]
    monkeypatch.setattr(totp,'counter_now',clock)


def link_into(link, target):
    # Windows only allows symbolic links with Developer Mode or an administrator shell,
    # so folders fall back to a directory junction and files to a hard link or a copy.
    import os
    import shutil
    if not target.exists():
        return
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
        return
    except OSError:
        if os.name != 'nt':
            raise
    if target.is_dir():
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
        return
    try:
        os.link(target, link)
    except OSError:
        shutil.copy2(target, link)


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
        link_into(root / name, real / name)
    for module in (config, api, prepared_market):
        monkeypatch.setattr(module, 'ROOT', root)
    return root


@pytest.fixture(autouse=True)
def offline_hybrid_metros(monkeypatch):
    """Tests never download the FHFA metro file; a test that needs it passes its own copy."""
    from marketmirror.forecasting import hybrid

    def offline():
        raise OSError('tests run offline')
    monkeypatch.setattr(hybrid, 'download_metros', offline)
