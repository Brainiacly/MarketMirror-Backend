# /tests/database/test_settings_store_edges.py
"""Settings storage edges: a missing settings row is seeded, empty saves go back to defaults, odd rows are skipped and unknown keys are refused."""
import pytest
from sqlalchemy import create_engine, delete, insert, select
from marketmirror.database import design as d, seed, settings_store as ss


@pytest.fixture
def c():
    engine = create_engine('sqlite://')
    d.metadata.create_all(engine)
    with engine.begin() as conn:
        seed.seed(conn)
        yield conn
    engine.dispose()


def test_a_missing_settings_row_is_seeded_again(c):
    c.execute(delete(d.system_settings))
    assert 'active_market' in ss._row(c, d.system_settings)


def test_empty_saves_go_back_to_the_defaults(c):
    ss.save(c, 'site_layout', {'header': ['title'], 'sidebar': [], 'fonts': {'brand-new': {'family': 'serif', 'size': 20, 'weight': 700}}})
    assert ss.load(c, 'site_layout')['fonts']['brand-new']['size'] == 20 and ss.load(c, 'site_layout')['sidebar'] == []
    ss.save(c, 'site_layout', {'header': [], 'sidebar': []})
    ss.save(c, 'site_layout', {})
    assert ss.load(c, 'site_layout')['header'] == list(seed.HEADER)
    name, low, high = c.execute(select(d.calculation_values.c.name, d.calculation_values.c.min_value, d.calculation_values.c.max_value)).first()
    middle = (low + high) / 2
    ss.save(c, 'calculation_settings', {name: middle})
    assert ss.load(c, 'calculation_settings')[name] == middle
    ss.save(c, 'calculation_settings', {})
    assert ss.load(c, 'calculation_settings')[name] == c.execute(select(d.calculation_values.c.default_value).where(d.calculation_values.c.name == name)).scalar()
    ss.save(c, 'loan_terms', {'offered': []})
    assert ss.load(c, 'loan_terms') == {'offered': []}


def test_test_settings_without_a_policy_and_limits_for_other_measures(c):
    policy = c.execute(select(d.acceptance_policies.c.policy_id)).scalar()
    measure = c.execute(select(d.policy_limits.c.measure)).scalar()
    horizon = c.execute(select(d.policy_limits.c.horizon_months)).scalar()
    c.execute(delete(d.policy_limits).where(d.policy_limits.c.policy_id == policy, d.policy_limits.c.measure == measure, d.policy_limits.c.horizon_months == horizon))
    c.execute(insert(d.policy_limits).values(policy_id=policy, measure='cpi', horizon_months=horizon, max_error=1.0))
    assert 'limit_cpi_12' not in ss.load(c, 'test_settings')
    c.execute(delete(d.policy_limits))
    c.execute(delete(d.acceptance_policies))
    assert ss.load(c, 'test_settings') == {}


def test_dismissals_need_a_value_and_an_account(c):
    ss.save(c, 'dashboard_dismissed', {})
    assert ss.load(c, 'dashboard_dismissed') == {}
    ss.save(c, 'dashboard_dismissed', {'reports_through': 7})
    assert ss.load(c, 'dashboard_dismissed') == {}, 'no administrator account yet'


def test_unknown_settings_are_refused():
    for call in (lambda: ss.load(None, 'nope'), lambda: ss.save(None, 'nope', {}), lambda: ss.defaults('nope')):
        with pytest.raises(KeyError, match='Unknown setting nope'):
            call()
