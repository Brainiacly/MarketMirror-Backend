# /tests/operations/test_config_and_calc_edges.py
"""Database settings and calculation settings: every refusal has a plain message, and the live preview needs its own safe account."""
import pytest
import marketmirror.core.config as config
from marketmirror.finance import calc_settings as calc


@pytest.fixture
def clean(monkeypatch):
    for name in ('MM_DEPLOYMENT', 'MM_DATABASE_TARGET', 'MM_DB_NAME', 'MM_DB_USER', 'MM_LIVE_DB_NAME', 'MM_LIVE_DB_USER', 'MM_LIVE_DB_PASSWORD',
                 'MM_LIVE_DB_HOST', 'MM_LIVE_DB_SSL_CA', 'MM_LIVE_DB_READ_ONLY', 'MM_TEST_DB_HOST'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('MM_TEST_DB_USER', 'mmt')
    monkeypatch.setenv('MM_TEST_DB_PASSWORD', 'pw')
    monkeypatch.setenv('MM_TEST_DB_PORT', '3307')
    return monkeypatch


def test_live_preview_and_test_database_rules(clean, tmp_path):
    clean.setenv('MM_DATABASE_TARGET', 'cloud')
    with pytest.raises(ValueError, match='local or live'):
        config.live_preview()
    clean.setenv('MM_DATABASE_TARGET', 'live')
    clean.setenv('MM_LIVE_DB_USER', 'reader')
    clean.setenv('MM_LIVE_DB_PASSWORD', 'pw')
    clean.setenv('MM_LIVE_DB_NAME', 'marketmirror_test')
    with pytest.raises(ValueError, match='separate from the live database'):
        config.database_url(True)
    clean.setenv('MM_LIVE_DB_NAME', 'marketmirror')
    clean.setenv('MM_TEST_DB_HOST', 'db.example.com')
    with pytest.raises(ValueError, match='on loopback'):
        config.database_url(True)
    clean.delenv('MM_TEST_DB_HOST')
    clean.setenv('MM_LIVE_DB_HOST', 'db.example.com')
    with pytest.raises(ValueError, match='TLS CA file'):
        config.database_url()
    ca = tmp_path / 'ca.pem'
    ca.write_text('certificate')
    clean.setenv('MM_LIVE_DB_SSL_CA', str(ca))
    url = config.database_url()
    assert url.query['ssl_ca'] == str(ca) and url.host == 'db.example.com'


def test_calculation_settings_refusals_and_presets(monkeypatch):
    with pytest.raises(ValueError, match='enter a number'):
        calc.validate({next(iter(calc.FIELDS)): 'lots'})
    with pytest.raises(ValueError, match='Unknown preset'):
        calc.preset('nope')
    from marketmirror.operations import automation
    monkeypatch.setattr(automation, 'load', lambda repo, key: {next(iter(calc.FIELDS)): -1e9})

    class Repo:
        engine = None
    assert calc.load(Repo()) == dict(calc.REPORT)
    monkeypatch.setattr(automation, 'save', lambda *a: None)
    monkeypatch.setattr(automation, 'load', lambda repo, key: {})
    from marketmirror.finance import comparison
    monkeypatch.setattr(comparison, 'refresh_minimum_cash', lambda repo: (_ for _ in ()).throw(RuntimeError('no data yet')))
    assert calc.save(Repo(), {}) == calc.validate({})
