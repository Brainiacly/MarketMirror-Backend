# /tests/database/test_repository.py
"""Repository contracts over the report's tables, in an in-memory SQLite database."""
from datetime import datetime, timedelta
from unittest.mock import patch
import pytest
from sqlalchemy import create_engine, select, func, insert
from sqlalchemy.pool import StaticPool
from marketmirror.database.repository import Repository, now
from marketmirror.database import design as d, read, model_store


@pytest.fixture
def repo():
    r = Repository(create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool))
    r.initialize()
    return r


def count(repo, table, *where):
    return repo.rows(select(func.count().label('n')).select_from(table).where(*where))[0]['n']


def source(sha='a' * 64):
    return dict(key='home', url='https://example.com/home.csv', retrieved_at=now(), sha256=sha)


def obs(*pairs):
    return [dict(source='home', region='San Diego, CA', month=m, value=v) for m, v in pairs]


def test_connect_initialize_and_seed(repo):
    with patch('marketmirror.database.repository.create_engine', return_value=repo.engine) as factory:
        assert Repository.connect('mysql+pymysql://test').engine is repo.engine
        factory.assert_called_once_with('mysql+pymysql://test', pool_pre_ping=True, pool_recycle=1800)
    assert count(repo, d.market_series) >= 19 and count(repo, d.report_statuses) == 3
    before = count(repo, d.calculation_values)
    repo.initialize()
    assert count(repo, d.calculation_values) == before
    assert repo.snapshot() == ([], [])


def test_replace_records_the_update_and_keeps_each_changed_value(repo):
    repo.replace(source(), obs(('2020-01', 100.), ('2020-02', 101.)))
    sources, rows = repo.snapshot()
    assert [s['key'] for s in sources] == ['home'] and sources[0]['sha256'] == 'a' * 64
    assert sorted((r['month'], r['value']) for r in rows) == [('2020-01', 100.), ('2020-02', 101.)]
    assert {r['region'] for r in rows} == {'San Diego, CA'}
    repo.replace(source('b' * 64), obs(('2020-01', 100.), ('2020-02', 105.), ('2020-03', 106.)))
    assert count(repo, d.data_updates) == 2 and count(repo, d.observations) == 3
    revision = repo.rows(select(d.observation_revisions))
    assert [(r['month'], r['old_value'], r['new_value'], r['outcome']) for r in revision] == [('2020-02', 101., 105., 'accepted')]
    assert repo.snapshot()[0][0]['sha256'] == 'b' * 64
    with pytest.raises(ValueError, match='more than one region'):
        repo.replace(source(), obs(('2020-01', 1.)) + [dict(source='home', region='US', month='2020-02', value=2.)])
    with pytest.raises(ValueError, match='Unknown series'):
        repo.replace(dict(source(), key='nothing'), [])


def test_a_failed_write_changes_nothing(repo):
    repo.replace(source(), obs(('2020-01', 100.)))
    with pytest.raises(Exception):
        repo.replace(source('c' * 64), obs(('2020-01', 100.), ('2020-02', None)))
    assert count(repo, d.data_updates) == 1 and repo.snapshot()[1][0]['value'] == 100.


def test_unchanged_and_failed_downloads_are_recorded(repo):
    assert repo.record_update('home', 'unchanged', 'Checked; no new data') is not None
    assert repo.record_update('home', 'failed', 'TimeoutError') is not None
    assert repo.record_update('nothing', 'failed', 'x') is None
    assert [r['result'] for r in repo.rows(select(d.data_updates.c.result).order_by(d.data_updates.c.update_id))] == ['unchanged', 'failed']
    assert repo.snapshot() == ([], [])


def test_events_surveys_and_old_events_are_removed(repo):
    with repo.engine.begin() as c:
        c.execute(insert(d.events).values(occurred_at=now() - timedelta(days=91), category='ok', description='old'))
    repo.event('loaded', 'home: Home values downloaded')
    assert [e['description'] for e in repo.rows(select(d.events))] == ['home: Home values downloaded']
    assert repo.rows(read.recent_events())[0]['status'] == 'loaded'
    repo.survey('yes')
    assert count(repo, d.survey_responses) == 1 and isinstance(now(), datetime) and now().tzinfo is None


def record(ident, state='candidate', eligible=True):
    return {'id': ident, 'state': state, 'artifact': f'runtime/models/{ident}/model.pt',
            'metadata_json': {'eligible': eligible, 'train_through': '2015-12', 'validation_through': '2018-12', 'lookback': 12, 'hidden': 32,
                              'layers': 1, 'learning_rate': .001, 'seed': 7, 'training_data_sha256': ident * 4, 'note': 'kept in details'}}


def states(repo):
    return {m['id']: m['state'] for m in repo.models()}


def test_candidates_round_trip_and_transitions(repo):
    repo.candidate(record('a', 'approved'))
    repo.candidate(record('b'))
    repo.candidate(record('c', eligible=False))
    found = {m['id']: m for m in repo.models()}
    assert found['b']['metadata_json']['note'] == 'kept in details' and found['b']['metadata_json']['lookback'] == 12
    assert states(repo) == {'a': 'approved', 'b': 'candidate', 'c': 'candidate'}
    with pytest.raises(ValueError, match='Invalid model transition'):
        repo.transition('c', 'approve')
    repo.transition('b', 'approve', 'admin')
    assert states(repo) == {'a': 'retired', 'b': 'approved', 'c': 'candidate'}
    repo.transition('a', 'rollback')
    assert states(repo) == {'a': 'approved', 'b': 'retired', 'c': 'candidate'}
    assert repo.rows(select(d.version_decisions.c.decision).where(d.version_decisions.c.version_id == 'a')
                     .order_by(d.version_decisions.c.decision_id.desc()).limit(1))[0]['decision'] == 'restored'
    repo.transition('c', 'reject')
    with pytest.raises(ValueError, match='Invalid model transition'):
        repo.transition('c', 'reject')
    with pytest.raises(ValueError, match='Unknown model'):
        repo.transition('missing', 'approve')


def test_rename_and_remove_rejected_only(repo):
    repo.candidate(record('a', 'approved'))
    repo.candidate(record('r'))
    repo.transition('r', 'reject')
    assert repo.rename_model('a', 'Spring model') == 'Spring model'
    assert repo.rows(select(d.model_versions.c.label).where(d.model_versions.c.version_id == 'a'))[0]['label'] == 'Spring model'
    with pytest.raises(ValueError, match='Only rejected'):
        repo.remove_rejected('a')
    repo.remove_rejected('r')
    assert set(states(repo)) == {'a'} and count(repo, d.version_decisions, d.version_decisions.c.version_id == 'r') == 0


def test_new_actuals_are_checked_against_approved_forecasts(repo):
    from marketmirror.database import create
    repo.replace(source(), obs(('2020-01', 100.)))
    repo.candidate(record('a', 'approved'))
    with repo.engine.begin() as c:
        create.add_series_forecasts(c, [dict(model_id='a', series='home', month='2020-02', method='lstm', value=101., low=99., high=103.,
                                             generated_at='2020-01-15T00:00:00', as_of='2020-01')])
    repo.replace(source('d' * 64), obs(('2020-01', 100.), ('2020-02', 102.)))
    rows = repo.rows(read.evaluation_rows())
    assert len(rows) == 1 and rows[0]['actual'] == 102. and rows[0]['error'] == pytest.approx(abs(101 / 102 - 1) * 100)
    repo.replace(source('e' * 64), obs(('2020-01', 100.), ('2020-02', 102.)))
    assert len(repo.rows(read.evaluation_rows())) == 1
    # Stored again for the same model, series and data date: the earlier run is replaced, not doubled. Nothing to store changes nothing.
    with repo.engine.begin() as c:
        create.add_series_forecasts(c, [dict(model_id='a', series='home', month='2020-02', method='lstm', value=101.5, low=99., high=103.,
                                             generated_at='2020-01-16T00:00:00', as_of='2020-01')])
        create.add_series_forecasts(c, [])
    assert count(repo, d.forecast_runs) == 1 and count(repo, d.forecasts) == 1


@pytest.mark.parametrize('kind', ['healthy', 'missing', 'warning', 'disabled'])
def test_integrity_contract(repo, kind):
    checks = [{'Table': 'marketmirror.' + t.name, 'Msg_type': 'status', 'Msg_text': 'OK'} for t in d.metadata.sorted_tables]
    if kind == 'missing': checks.pop()
    if kind == 'warning': checks.append({'Table': 'marketmirror.events', 'Msg_type': 'warning', 'Msg_text': 'check failed'})
    with patch.object(repo, 'rows', side_effect=[checks, [{'enabled': 0 if kind == 'disabled' else 1}]]) as rows:
        if kind == 'healthy':
            repo.verify_integrity(); assert rows.call_count == 2
        else:
            with pytest.raises(RuntimeError):
                repo.verify_integrity()
            assert rows.call_count == (2 if kind == 'disabled' else 1)
    assert 'CHECK TABLE' in str(read.integrity_checks())
    assert str(read.foreign_key_checks()) == 'SELECT @@foreign_key_checks AS enabled'
