# /tests/database/test_rebuild.py
"""The one-time move to the report's tables keeps the accounts and the live model, purges the rest, and puts everything back on any failure."""
from datetime import datetime
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, event, insert, inspect, select, func
from marketmirror.database import design as d, seed
import old_schema as old
# The one-time script deletes itself on the server after it runs; these tests then have nothing to test.
rb = pytest.importorskip('scripts.rebuild_database')


def engine_with_old_design():
    engine = create_engine('sqlite://')
    event.listen(engine, 'connect', lambda c, _: c.execute('PRAGMA foreign_keys=ON'))
    old.metadata.create_all(engine)
    return engine


def fill(engine, key, *, live=True, features=('home', 'rent', 'stock', 'home_lower', 'home_upper', 'cpi')):
    secret = Fernet(key.encode()).encrypt(b'JBSWY3DPEHPK3PXP').decode()
    with engine.begin() as c:
        c.execute(insert(old.admins), [dict(username='brian', password_hash='h1', failures=1, locked_until=None, created_at=datetime(2026, 12, 1)),
                                       dict(username='berta', password_hash='h2', failures=0, locked_until=None, created_at=datetime(2026, 12, 5))])
        c.execute(insert(old.recovery_codes), [dict(code_hash=f'c{i}', username='brian', created_at=datetime(2026, 12, 2), used_at=None) for i in range(10)])
        c.execute(insert(old.automation_settings), [dict(key='mfa:brian', payload={'secret': secret}), dict(key='totp:brian', payload={'counter': 99}),
                                                    dict(key='account:berta', payload={'setup': True, 'expires': '2026-12-30T00:00:00+00:00'}),
                                                    dict(key='policy', payload={'download': True})])
        for ident, state in (('live1', 'approved' if live else 'candidate'), ('cand2', 'candidate')):
            c.execute(insert(old.models).values(id=ident, state=state, artifact=f'runtime/models/{ident}/weights.pt', train_through='2020-12',
                                                validation_through='2022-12', last_month='2025-10', lookback=72, hidden=16, layers=4, learning_rate=.0003,
                                                seed=7, epochs=1000, total_epochs=1000, best_epoch=640, training_data_path=f'runtime/models/{ident}/training-data.json',
                                                training_data_sha256='a' * 64 if ident == 'live1' else 'b' * 64, artifact_sha256='c' * 64,
                                                trained_at='2026-12-20T10:00:00+00:00', tested_at='2026-12-21T10:00:00+00:00',
                                                artifact_reproduced=True, compatibility_passed=True, admin_tested=True, eligible=True,
                                                protocol='five-v1', baseline_policy='seasonal-drift-v1', reason='Passed.'))
            c.execute(insert(old.model_features), [dict(model_id=ident, position=i, feature=f, mean=1.0 + i, sd=.5) for i, f in enumerate(features)])
            c.execute(insert(old.model_series_results), [
                dict(model_id=ident, series=s, method='lstm' if s in ('rent', 'stock') else 'baseline', reason='why', lstm_error=e, baseline_error=b,
                     lstm_validation=e, baseline_validation=b, lstm_eligible=s in ('rent', 'stock'), horizon_months=12, test_origins=24)
                for s, e, b in (('home', 6.91, 1.45), ('home_lower', 6.0, 2.0), ('home_upper', 7.0, 2.5), ('rent', 3.0, 4.0), ('stock', 2.0, 3.0))])
        c.execute(insert(old.sources).values(key='home', url='u', retrieved_at=datetime(2026, 12, 1), sha256='d' * 64))
        c.execute(insert(old.observations), [dict(source='home', region='San Diego, CA', month=f'2020-{m:02d}', value=1.0 * m) for m in range(1, 13)])
        c.execute(insert(old.events).values(created_at=datetime(2026, 12, 1), status='ok', message='old event'))


@pytest.fixture
def key(monkeypatch):
    value = Fernet.generate_key().decode()
    monkeypatch.setenv('MM_AUTH_KEY', value)
    return value


def count(c, table):
    return c.execute(select(func.count()).select_from(table)).scalar()


def test_keeps_admins_authenticators_codes_and_the_live_model_and_purges_the_rest(key):
    engine = engine_with_old_design()
    fill(engine, key)
    counts = rb.rebuild(engine, progress=lambda _: None)
    assert counts == dict(admins=2, authenticators=1, recovery_codes=10, live_model=1, model_features=6)
    names = set(inspect(engine).get_table_names())
    assert names == set(d.metadata.tables)
    assert not any(n.startswith('old_') for n in names)
    with engine.connect() as c:
        admins = {r.username: r for r in c.execute(select(d.admins))}
        assert admins['brian'].password_hash == 'h1' and admins['brian'].failed_attempts == 1 and not admins['brian'].password_temporary
        assert admins['berta'].password_temporary and admins['berta'].password_expires_at == datetime(2026, 12, 30)
        auth = c.execute(select(d.authenticators)).one()
        assert auth.admin_id == admins['brian'].admin_id and auth.last_time_step == 99
        assert Fernet(key.encode()).decrypt(auth.secret_encrypted.encode()) == b'JBSWY3DPEHPK3PXP'
        assert {r.admin_id for r in c.execute(select(d.recovery_codes))} == {admins['brian'].admin_id}
        assert [r.version_id for r in c.execute(select(d.lstm_versions))] == ['live1']
        decision = c.execute(select(d.version_decisions)).one()
        assert decision.version_id == 'live1' and decision.decision == 'approved'
        assert count(c, d.observations) == 0 and count(c, d.events) == 0 and count(c, d.data_updates) == 0
        errors = c.execute(select(d.evaluation_errors)).all()
        assert len(errors) == 20
        home = seed.series_ids(c)['home']
        lstm = [e.error for e in errors if e.series_id == home and e.period_no == 2 and e.method_version_id == 'live1']
        base = [e.error for e in errors if e.series_id == home and e.period_no == 2 and e.method_version_id == 'baseline-home']
        assert lstm == [6.91] and base == [1.45]
        check = c.execute(select(d.acceptance_checks).where(d.acceptance_checks.c.check_code == 'error_limit')).one()
        assert check.detail.startswith('2 of 5 forecasts qualified for the LSTM.')
        assert count(c, d.system_settings) == 1 and count(c, d.calculation_values) == 16 and count(c, d.policy_limits) == 15
    from marketmirror.database.repository import Repository
    [live] = Repository(engine).models()
    meta = live['metadata_json']
    assert live['state'] == 'approved' and meta['protocol'] == 'five-v1' and meta['admin_tested'] is True and meta['eligible'] is True
    assert meta['features'] == ['home', 'rent', 'stock', 'home_lower', 'home_upper', 'cpi'] and meta['mean'][1] == 2.0
    assert meta['methods']['rent']['lstm_eligible'] is True and meta['methods']['home']['method'] == 'baseline' and meta['methods']['home']['test_origins'] == 24
    assert meta['training_data_sha256'] == 'a' * 64 and meta['tested_at'].startswith('2026-12-21') and meta['seed'] == 7


def test_check_only_changes_nothing(key):
    engine = engine_with_old_design()
    fill(engine, key)
    before = set(inspect(engine).get_table_names())
    said = []
    assert rb.rebuild(engine, progress=said.append, check_only=True) is None
    assert set(inspect(engine).get_table_names()) == before
    assert 'Keeping 2 administrator account(s), 1 authenticator(s), 10 recovery code(s), and the live model live1' in said[0]


def test_an_unknown_model_input_stops_before_anything_changes(key):
    engine = engine_with_old_design()
    fill(engine, key, features=('home', 'rent', 'mystery'))
    before = set(inspect(engine).get_table_names())
    with pytest.raises(rb.Stop, match='mystery'):
        rb.rebuild(engine, progress=lambda _: None)
    assert set(inspect(engine).get_table_names()) == before


def test_a_failure_while_copying_puts_the_old_tables_back(key, monkeypatch):
    engine = engine_with_old_design()
    fill(engine, key)
    before = set(inspect(engine).get_table_names())
    with engine.connect() as c:
        admins_before = count(c, old.admins)
    monkeypatch.setattr(rb, 'verify', lambda c, kept: (_ for _ in ()).throw(RuntimeError('counts differ')))
    with pytest.raises(RuntimeError, match='counts differ'):
        rb.rebuild(engine, progress=lambda _: None)
    assert set(inspect(engine).get_table_names()) == before
    with engine.connect() as c:
        assert count(c, old.admins) == admins_before


def test_no_live_model_still_keeps_the_accounts(key):
    engine = engine_with_old_design()
    fill(engine, key, live=False)
    counts = rb.rebuild(engine, progress=lambda _: None)
    assert counts['admins'] == 2 and counts['live_model'] == 0


def test_a_second_run_refuses(key):
    engine = engine_with_old_design()
    fill(engine, key)
    rb.rebuild(engine, progress=lambda _: None)
    with pytest.raises(rb.Stop, match='already has the new design'):
        rb.rebuild(engine, progress=lambda _: None)


def test_the_design_has_every_report_table_and_no_json():
    from sqlalchemy import JSON
    assert set(d.REPORT_TABLES) | set(d.ADDED_TABLES) == set(d.metadata.tables)
    assert len(d.REPORT_TABLES) == 40
    assert not [(t.name, c.name) for t in d.metadata.tables.values() for c in t.columns if isinstance(c.type, JSON)]
    assert 'total_cash' not in d.minimum_cash.c
