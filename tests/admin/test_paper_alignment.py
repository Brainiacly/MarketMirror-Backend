# /tests/admin/test_paper_alignment.py
# Report alignment: held revisions (FR-DATA-02, FR-ADM-06), maintenance notices (Table 11, FR-RES-08), database restore (FR-ADM-08), recovery codes (NFR-SEC-05), test runs (Table 18), restart alerts (NFR-PA-05), Table 10 model acceptance, FR-CALC-05 cash check and FR-RES-09 forecast ranges.
import re
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock, patch
import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, insert, select
from sqlalchemy.pool import StaticPool
from marketmirror.security import auth
from marketmirror.operations import notices
from marketmirror.data import maintenance
from marketmirror.operations import backup_tools
from marketmirror.forecasting import five_series as five
from marketmirror.finance import comparison as service
from marketmirror.web.api import create_app
from marketmirror.data.providers import FredAdapter
from marketmirror.database.repository import Repository, now
from marketmirror.database import design as schema
from marketmirror.database.read import observation_view
from auth_fixture import fresh_code


def make_repo():
    r = Repository(create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool))
    r.initialize()
    return r


def test_suspicious_revision_is_held_and_valid_revisions_load(tmp_path, monkeypatch):
    monkeypatch.setattr('marketmirror.data.maintenance.ROOT', tmp_path)
    r = make_repo()
    a = FredAdapter('rate30', 'https://example.com')
    old = b'DATE,RATE\n2020-01-01,3\n2020-02-01,4\n'
    with patch.object(FredAdapter, 'download', return_value=old):
        maintenance.refresh(r, [a], Mock())
    new = b'DATE,RATE\n2020-01-01,3.1\n2020-02-01,9\n2020-03-01,5\n'
    backup = Mock()
    with patch.object(FredAdapter, 'download', return_value=new):
        maintenance.refresh(r, [a], backup)
    backup.assert_called_once()
    stored = {row['month']: row['value'] for row in r.rows(select(observation_view))}
    assert stored == {'2020-01': 3.1, '2020-02': 4.0, '2020-03': 5.0}
    held = maintenance.pending_revisions(r)
    assert [(h['month'], h['old_value'], h['new_value']) for h in held] == [('2020-02', 4.0, 9.0)]
    alerts = r.rows(select(schema.alerts))
    assert any(n['category'] == 'review' for n in alerts)
    # A repeated download does not hold the same revision twice.
    with patch.object(FredAdapter, 'download', return_value=new + b'2020-04-01,5\n'):
        maintenance.refresh(r, [a], Mock())
    assert len(maintenance.pending_revisions(r)) == 1
    # Accepting replaces the value and keeps the old one in the revision history.
    decision_backup = Mock()
    maintenance.decide(r, held[0]['id'], True, 'admin', decision_backup)
    decision_backup.assert_called_once()
    stored = {row['month']: row['value'] for row in r.rows(select(observation_view))}
    assert stored['2020-02'] == 9.0
    assert any(x['month'] == '2020-02' and x['old_value'] == 4.0 and x['new_value'] == 9.0 and x['outcome'] == 'accepted' for x in r.rows(select(schema.observation_revisions)))
    with pytest.raises(ValueError):
        maintenance.decide(r, held[0]['id'], False, 'admin')
    r.engine.dispose()


def test_rejected_revision_keeps_value_and_is_not_held_again(tmp_path, monkeypatch):
    monkeypatch.setattr('marketmirror.data.maintenance.ROOT', tmp_path)
    r = make_repo()
    a = FredAdapter('rate30', 'https://example.com')
    with patch.object(FredAdapter, 'download', return_value=b'DATE,RATE\n2020-01-01,4\n'):
        maintenance.refresh(r, [a], Mock())
    with patch.object(FredAdapter, 'download', return_value=b'DATE,RATE\n2020-01-01,9\n'):
        maintenance.refresh(r, [a], Mock())
    ident = maintenance.pending_revisions(r)[0]['id']
    maintenance.decide(r, ident, False, 'admin')
    assert r.rows(select(observation_view))[0]['value'] == 4.0
    with patch.object(FredAdapter, 'download', return_value=b'DATE,RATE\n2020-01-01,9\n2020-02-01,4\n'):
        maintenance.refresh(r, [a], Mock())
    assert maintenance.pending_revisions(r) == []
    assert maintenance.suspicious_revision('stock', .01, .2) and not maintenance.suspicious_revision('stock', .01, .05)
    assert maintenance.held_keys(object(), 'stock') == set()
    r.engine.dispose()


def test_maintenance_notices_need_three_days_and_show_publicly():
    r = make_repo()
    auth.bootstrap(r, 'ExamplePassword12!')
    start = now() + timedelta(days=3, hours=1)
    with pytest.raises(ValueError, match='three days'):
        notices.schedule(r, (now() + timedelta(days=1)).isoformat(), (now() + timedelta(days=1, hours=1)).isoformat(), 'Soon', 'admin')
    with pytest.raises(ValueError, match='24 hours'):
        notices.schedule(r, start.isoformat(), start.isoformat(), 'Bad', 'admin')
    with pytest.raises(ValueError, match='1 to 500'):
        notices.schedule(r, start.isoformat(), (start + timedelta(hours=1)).isoformat(), ' ', 'admin')
    with pytest.raises(ValueError, match='date and time'):
        notices.parse('not a date')
    ident = notices.schedule(r, start.isoformat(timespec='minutes'), (start + timedelta(hours=2)).isoformat(timespec='minutes'), 'Planned  update.', 'admin')
    upcoming = notices.upcoming(r)
    assert upcoming[0]['message'] == 'Planned update.' and upcoming[0]['active'] is False and upcoming[0]['starts_at'].endswith('Z')
    with TestClient(create_app(r)) as c:
        assert c.get('/api/public/overview').json()['maintenance'][0]['id'] == ident
    notices.cancel(r, ident)
    assert notices.upcoming(r) == [] and notices.upcoming(object()) == []
    with pytest.raises(ValueError):
        notices.cancel(r, ident)
    r.engine.dispose()


def test_restore_backs_up_first_and_verifies_by_comparing_dumps(monkeypatch, tmp_path):
    monkeypatch.setattr(backup_tools, 'ROOT', tmp_path)
    folder = tmp_path / 'runtime' / 'backups'
    folder.mkdir(parents=True)
    source = folder / 'old.sql'
    source.write_bytes(b'-- MySQL dump 10.13\n-- Host: localhost\nCREATE TABLE x;\n-- Dump completed on 2026-12-01\n')
    monkeypatch.setenv('MM_DB_USER', 'app')
    monkeypatch.setenv('MM_DB_PASSWORD', 'secret')
    monkeypatch.setattr(backup_tools, 'backup', lambda: folder / 'safety.sql')
    calls = []

    def run(command, **kwargs):
        calls.append(command[0])
        if command[0] == 'mysqldump':
            kwargs['stdout'].write(b'-- MySQL dump 10.13\n-- Host: 127.0.0.1\nCREATE TABLE x;\n-- Dump completed on 2026-12-13\n')
    result = backup_tools.restore('old.sql', run)
    assert result == {'restored': 'old.sql', 'safety_backup': 'safety.sql', 'verified': True}
    assert calls == ['mysql', 'mysqldump'] and not list(folder.glob('verify-*'))

    def changed(command, **kwargs):
        if command[0] == 'mysqldump':
            kwargs['stdout'].write(b'CREATE TABLE y;\n')
    monkeypatch.setenv('MM_RESTORE_DB_USER', 'restorer')
    assert backup_tools.restore('old.sql', changed)['verified'] is False
    with pytest.raises(ValueError):
        backup_tools.resolve_backup('../.env')
    monkeypatch.setattr(backup_tools, 'ROOT', tmp_path / 'missing')
    assert backup_tools.available_backups() == []


def test_startup_records_test_runs_and_restart_alert(monkeypatch):
    import start
    r = make_repo()
    monkeypatch.setattr(start, 'Repository', Mock(connect=Mock(return_value=r)))
    monkeypatch.setattr(start, 'database_url', lambda: 'sqlite://')
    monkeypatch.setattr(start, 'live_preview', lambda: False)
    monkeypatch.setattr(r.engine, 'dispose', lambda: None, raising=False)
    started = now()
    start.record_test_run('weekly', started, True, 'PASS')
    start.record_restart()
    from marketmirror.operations import test_record
    [run] = test_record.runs(r)
    assert run['kind'] == 'weekly' and run['passed'] is True and test_record.one(r, run['id'])['summary'] == 'PASS'
    assert r.rows(select(schema.alerts))[0]['category'] == 'restart'
    monkeypatch.setattr(start, 'live_preview', lambda: True)
    start.record_test_run('manual', started, False, 'FAIL')
    assert len(r.rows(select(schema.test_runs))) == 1
    monkeypatch.setattr(start, 'live_preview', lambda: False)
    monkeypatch.setattr(start, 'Repository', Mock(connect=Mock(side_effect=OSError)))
    start.record_test_run('manual', started, False, 'FAIL')
    start.record_restart()


def test_table_10_acceptance_and_downturn_rules(monkeypatch):
    a = np.zeros((10, 5))
    base = five.baseline(a, 10)
    assert list(base) == [0, 0, 0, 0, 0]

    def record(lstm, baseline, key='rent'):
        limit = five.ACCEPTANCE[key][1]
        out = {'method': 'none', 'reason': '', 'error_limit': limit, 'lstm_residual_quantile': 1., 'baseline_residual_quantile': 2.}
        out['lstm_eligible'] = lstm <= limit and lstm < baseline
        out['baseline_eligible'] = baseline <= limit
        out['method'] = 'lstm' if out['lstm_eligible'] else 'statistical' if out['baseline_eligible'] else 'none'
        out['reason'] = 'held-out'
        return out
    assert five.ACCEPTANCE == {'home': (12, 5.0), 'home_lower': (12, 5.0), 'home_upper': (12, 5.0), 'rent': (12, 6.0), 'stock': (12, 4.0)}
    methods = {'home': record(3, 4, 'home'), 'home_lower': record(3, 4, 'home_lower'), 'home_upper': record(6, 7, 'home_upper'), 'rent': record(5, 4), 'stock': record(2, 3, 'stock')}
    down = {'series': {
        'home': {'coverage_passed': True, 'lstm': 4.0, 'statistical': 9.0},
        'home_lower': {'coverage_passed': True, 'lstm': 8.0, 'statistical': 4.0},
        'home_upper': {'coverage_passed': True, 'lstm': 1.0, 'statistical': 1.0},
        'rent': {'coverage_passed': False}, 'stock': {'coverage_passed': False}}}
    five.qualify(methods, down)
    assert methods['home']['method'] == 'lstm'
    assert methods['home_lower']['method'] == 'statistical'
    assert methods['home_upper']['method'] == 'none'
    assert methods['rent']['method'] == 'statistical' and methods['stock']['method'] == 'lstm'
    again = {'home': record(3, 4, 'home')}
    five.qualify(again, None)
    assert again['home']['method'] == 'none' and 'no qualifying' in again['home']['reason']
    coverage = {'home': record(3, 4, 'home')}
    five.qualify(coverage, {'series': {'home': {'coverage_passed': False, 'fit_months': 1, 'validation_months': 1, 'months': 1}}})
    assert 'insufficient downturn coverage' in coverage['home']['reason']
    failed = {'home': record(3, 4, 'home')}
    failed['home']['baseline_eligible'] = False
    # NFR-MOD-03: the method must pass in every test period under Table 10, so in the downturn the LSTM needs both the limit and the baseline.
    five.qualify(failed, {'series': {'home': {'coverage_passed': True, 'lstm': 9.0, 'statistical': 9.0}}})
    assert failed['home']['method'] == 'none' and 'the LSTM failed housing downturn' in failed['home']['reason']
    worse = {'home': record(3, 4, 'home')}
    five.qualify(worse, {'series': {'home': {'coverage_passed': True, 'lstm': 4.5, 'statistical': 4.0}}})
    assert worse['home']['method'] == 'statistical' and 'the baseline met the 5 % limit in every test period' in worse['home']['reason']


def test_recursive_errors_measure_twelve_month_levels():
    import torch
    from marketmirror.forecasting.training_settings import TrainingSettings

    class Constant(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.anchor = torch.nn.Parameter(torch.zeros(1, dtype=torch.float64))

        def forward(self, x):
            return torch.zeros(x.shape[0], 5, dtype=torch.float64) + self.anchor
    settings = TrainingSettings(lookback=2, hidden=8)
    a = np.full((30, 5), .01)
    a[:, 2] = .005
    mean, sd = np.zeros(5), np.ones(5)
    base = five.baseline(a, 10)
    out = five.recursive_errors(Constant(), a, settings, mean, sd, base, 10, 30, 12)
    lstm, baseline = out['home']
    expected = abs(0 - (1.01 ** 12 - 1)) / (1.01 ** 12) * 100
    assert len(lstm) == 9 and lstm[0] == pytest.approx(expected) and baseline[0] == pytest.approx(expected)
    assert out['stock'][1][0] == pytest.approx(0)
    empty = five.recursive_errors(Constant(), a, settings, mean, sd, base, 25, 30, 12)
    assert len(empty['home'][0]) == 0


def test_forecast_ranges_and_cash_check_service(monkeypatch):
    used = [{'month': '2027-01', 'series': 'home', 'value': 10., 'low': 9., 'high': 11., 'method': 'lstm', 'as_of': '2026-10'},
            {'month': '2027-01', 'series': 'rate', 'value': 5.}]
    assert service.forecast_ranges(used) == [dict(month='2027-01', series='home', value=10., low=9., high=11., method='lstm', as_of='2026-10')]
    assert service.lowest_price({'home': {}}, {}, {}, '2020-01', 5.) == 5.
    scenario = Mock(city='San Diego, CA', term=30, year=2020, start_month=1, cash=30000., price_override=None, closing=None, loan='conventional', down_payment_override=None, price_tier='middle')
    monkeypatch.setattr(service, 'context', lambda *a: ({'home': {'2020-01': 300000.}}, {'home': {}}, {}, None, {}))
    check = service.cash_check_values(None, scenario, {'home': 400000., 'closing': .03})
    assert check['warning'] and not check['blocked']
    monkeypatch.setattr(service, 'defaults', lambda *a: {'home': 300000., 'closing': .03})
    assert service.cash_check_scenario(None, scenario)['warning']
    scenario.cash = 5000.
    short = service.cash_check_scenario(None, scenario)
    assert short['blocked'] and short['warning'] is None and short['needed'] == 18000


def test_cash_check_endpoint():
    from api_fixture import FixtureRepo
    with TestClient(create_app(FixtureRepo())) as c:
        body = {'city': 'San Diego, CA', 'year': 2020, 'cash': 30000, 'years': 1}
        result = c.post('/api/cash-check', json=body).json()
        assert result['warning'] and not result['blocked'] and result['needed'] > 0
        short = c.post('/api/cash-check', json=body | {'cash': 500}).json()
        assert short['blocked'] and 'short' in short['blocked']
        # Years before the data are not guessed (FR-MISS-02): the check is refused with the reason.
        early = c.post('/api/cash-check', json=body | {'year': 1990})
        assert early.status_code == 422 and early.json()['detail']


def test_supported_period_stops_at_the_first_failing_horizon(monkeypatch):
    from marketmirror.forecasting.test_settings import TestSettings
    errors = {12: (4.0, 6.0), 24: (7.0, 9.0), 36: (11.0, 12.0), 60: (9.0, 20.0), 120: (1.0, 2.0)}
    monkeypatch.setattr(five, 'recursive_errors', lambda net, a, s, m, sd, b, start, end, h: {'home': (np.array([errors[h][0]]), np.array([errors[h][1]]))})
    rows, supported = five.horizon_results(None, np.zeros((5, 5)), None, None, None, None, 0, 'home', TestSettings(), 'lstm')
    assert [r['passed'] for r in rows] == [True, True, False, True, True] and supported == 24
    assert [r['limit'] for r in rows] == [5.0, 8.0, 10.0, 15.0, 25.0]
    loose = TestSettings(limit_home_36=12.0)
    rows, supported = five.horizon_results(None, np.zeros((5, 5)), None, None, None, None, 0, 'home', loose, 'lstm')
    assert rows[2]['setting_limit'] == 12.0 and rows[2]['limit'] == 10.0 and supported == 24


def test_revision_hold_limits_are_an_administrator_setting():
    from sqlalchemy import create_engine
    from marketmirror.database.repository import Repository
    from marketmirror.data import maintenance
    repo = Repository(create_engine('sqlite://'))
    repo.initialize()
    assert maintenance.revision_limits(repo) == {'share': .5, 'stock_points': .1}
    assert maintenance.suspicious_revision('home', 100, 160, maintenance.revision_limits(repo))
    maintenance.save_revision_limits(repo, {'share_percent': '75', 'stock_points': '20'})
    limits = maintenance.revision_limits(repo)
    assert limits == {'share': .75, 'stock_points': .2}
    assert not maintenance.suspicious_revision('home', 100, 160, limits) and maintenance.suspicious_revision('home', 100, 180, limits)
    assert not maintenance.suspicious_revision('stock', .01, .2, limits)
    import pytest
    with pytest.raises(ValueError):
        maintenance.save_revision_limits(repo, {'share_percent': '0', 'stock_points': '10'})
