# /tests/operations/test_small_helpers.py
"""Small helpers with plain fallbacks: an unknown time zone, an unreadable authenticator key, odd times and money, and the data fingerprint."""
import pytest
from marketmirror.operations import automation
from marketmirror.security import totp
from marketmirror.web import basic
from marketmirror.admin import ui


def test_time_zones_fall_back_to_utc_and_times_that_cannot_be_read_are_left_out(monkeypatch):
    assert str(automation.zone_of('Mars/Olympus')) == 'UTC'
    assert ui.local_time('2026-12-28') is None and ui.local_time('2026-12-28T25:99') is None
    monkeypatch.setenv('MM_DISPLAY_TZ', 'Nowhere/At_All')
    assert ui.local_time('2026-12-28T10:00:00').utcoffset().total_seconds() == 0


def test_authenticator_keys_and_codes_that_cannot_be_used():
    with pytest.raises(ValueError, match='Invalid authenticator secret'):
        totp.secret_bytes('not base32 !!')
    assert totp.match('short', '123456') is None, 'a key that is too short accepts no code'


def test_money_words_and_the_data_fingerprint():
    assert basic.money(None) == '—' and basic.money('abc') == '—' and basic.money(1234.4) == '$1,234'

    class Repo:
        def snapshot(self):
            return [], [{'source': 'home', 'month': '2020-01', 'value': 1.0}, {'source': 'cpi', 'month': '2020-01', 'value': 2.0}]
    assert automation.fingerprint(Repo(), ('home',)) == automation.fingerprint(Repo(), ('home', 'rent')) != automation.fingerprint(Repo(), ('cpi',))
