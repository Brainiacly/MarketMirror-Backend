# /tests/data/test_guardrails.py
# FR-DATA-02: every new value is checked for range and sudden jumps; a failing value is held with its reason and never loaded.
from unittest.mock import Mock, patch
import pytest
from sqlalchemy import select
from marketmirror.data import guardrails, maintenance
from marketmirror.data.providers import FredAdapter


@pytest.fixture
def repo():
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool
    from marketmirror.database.repository import Repository
    r = Repository(create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool))
    r.initialize()
    yield r
    r.engine.dispose()


@pytest.mark.parametrize('key,month,value,before,held', [
    ('home', '2024-02', 800_000, 790_000, False),
    ('home', '2024-02', 800, 790_000, True),            # thousands mixed up with dollars
    ('home', '2024-02', 900_000, 790_000, True),        # a 14% jump in one month
    ('rent', '2024-02', 3_300, 3_000, False),           # 10% is the limit for rent
    ('rent', '2024-02', 3_400, 3_000, True),
    ('stock', '1932-08', .51, -.1, False),              # a real 51% month
    ('stock', '2024-02', 5.0, .01, True),               # percent stored as a fraction
    ('rate30', '2024-02', 6.5, 3.0, False),             # rates are not jump-checked
    ('rate30', '2024-02', 65, 6.5, True),
    ('cpi', '1946-07', 19.8, 18.7, False),              # known real jump
    ('cpi', '1919-06', 15, 14, False),                  # World War I prices are not jump-checked
    ('cpi', '2024-02', 330, 310, True),
    ('home', '2024-02', 800_000, None, False),          # first month of a series
])
def test_each_rule(key, month, value, before, held):
    reason = guardrails.problem(key, month, value, before)
    assert bool(reason) is held, reason


def test_a_held_value_is_not_used_to_judge_the_next_month():
    rows = [{'region': 'US', 'month': m, 'value': v} for m, v in (('2024-01', 300.0), ('2024-02', 3000.0), ('2024-03', 301.0))]
    keep, held = guardrails.screen('cpi', rows, {('US', '2023-12'): 299.0})
    assert [r['month'] for r in keep] == ['2024-01', '2024-03'] and [r['month'] for r, _ in held] == ['2024-02']
    assert 'outside the usual consumer price index range' in held[0][1]


def test_a_value_that_fails_a_check_is_held_and_not_loaded(repo, monkeypatch):
    monkeypatch.setattr(maintenance, 'backup', Mock())
    a = FredAdapter('rate30', 'https://example.com/rate30')
    with patch.object(FredAdapter, 'download', return_value=b'DATE,RATE\n2020-01-01,3\n2020-02-01,3.1\n'):
        maintenance.refresh(repo, [a], Mock())
    with patch.object(FredAdapter, 'download', return_value=b'DATE,RATE\n2020-01-01,3\n2020-02-01,3.1\n2020-03-01,31\n2020-04-01,3.2\n'):
        maintenance.refresh(repo, [a], Mock())
    from marketmirror.database import design
    months = {r['month'] for r in repo.rows(select(design.observations.c.month))}
    assert months == {'2020-01', '2020-02', '2020-04'}, 'the bad March value is not loaded; the good April value is'
    [held] = maintenance.pending_revisions(repo)
    assert held['month'] == '2020-03' and held['new_value'] == 31 and 'outside the usual 30-year mortgage rate range' in held['reason']


def test_the_audit_and_the_load_use_the_same_rules():
    from scripts import data_audit
    assert data_audit.RANGES is guardrails.RANGES and data_audit.JUMP is guardrails.JUMP and data_audit.KNOWN_JUMPS is guardrails.KNOWN_JUMPS
