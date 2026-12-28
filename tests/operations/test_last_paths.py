# /tests/operations/test_last_paths.py
"""The last small paths: busy visitors, a missing logo, repeated failure names, unusual saved settings, names that are too long and odd rows."""
import builtins
import json
from datetime import datetime, timezone
import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from marketmirror.database.repository import Repository


@pytest.fixture
def repo():
    r = Repository(create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False}))
    r.initialize()
    yield r
    r.engine.dispose()


def test_rate_limit_counts_each_visitor_and_caps_how_many_it_tracks():
    from marketmirror.web.rate_limit import RateLimiter
    limiter = RateLimiter(limit=2)
    limiter.max_clients = 1
    assert limiter.allow('a', 0) and limiter.allow('a', 1) and not limiter.allow('a', 2), 'third request in the minute'
    assert not limiter.allow('b', 3), 'no room for another visitor'
    assert limiter.allow('b', 100), 'the old entry has expired'


def test_logo_and_saved_settings_that_cannot_be_read(repo, monkeypatch):
    from marketmirror.web import page_items
    from marketmirror.finance import loan_terms
    from marketmirror.data import gap_policy
    from marketmirror.operations import automation

    class Broken:
        engine = None
    assert page_items.logo(Broken()) is None
    monkeypatch.setattr(automation, 'load', lambda r, key: {'offered': ['ten'], 'consecutive': 'many'})
    assert loan_terms.offered(repo) == list(loan_terms.DEFAULT) and gap_policy.load(repo) == gap_policy.GapPolicy()


def test_failure_names_are_recorded_once_and_clearing_with_nothing_finished(repo):
    from marketmirror.operations import test_record
    from sqlalchemy import select
    from marketmirror.database.design import test_results
    assert test_record.clear_finished(repo) == 0
    summary = 'FAILED tests/a.py::test_one - boom\nFAILED tests/a.py::test_one - boom again\n'
    test_record.record(repo, 'manual', datetime.now(timezone.utc).replace(tzinfo=None), False, summary)
    names = [r['test_name'] for r in repo.rows(select(test_results))]
    assert names.count('tests/a.py::test_one') == 1


def test_a_series_whose_months_are_withdrawn_loses_them(repo):
    from marketmirror.database.repository import now
    src = dict(key='home', url='https://example.com', retrieved_at=now(), sha256='a' * 64)
    row = lambda m, v: dict(source='home', region='San Diego, CA', month=m, value=v)
    repo.replace(src, [row('2020-01', 1.0), row('2020-02', 2.0)])
    repo.replace(dict(src, sha256='b' * 64), [row('2020-01', 1.0)])
    assert [r['month'] for r in repo.snapshot()[1]] == ['2020-01']


def test_names_notices_rows_and_unreadable_files(tmp_path, monkeypatch):
    from marketmirror.core import model_names
    from marketmirror.operations import notices
    from marketmirror.data import estimates
    from marketmirror.database import market_store
    with pytest.raises(ValueError, match='at most'):
        model_names.clean('x' * (model_names.MAX + 1))
    assert notices.parse('2026-12-28T10:00:00+02:00') == datetime(2026, 12, 28, 8, 0)
    rows = [{'source': 'home', 'region': 'US', 'month': '2020-01', 'value': 1.0}, {'source': 'other', 'region': 'US', 'month': '2020-01', 'value': 1.0}]
    assert estimates.observed_maps(rows)['home'] == {}
    import marketmirror.core.config as config
    monkeypatch.setattr(config, 'ROOT', tmp_path)
    folder = tmp_path / 'runtime' / 'prepared' / 'v1'
    folder.mkdir(parents=True)
    (folder / 'market.json').write_text('{broken')
    assert market_store.load(None, 'v1', [], {}) == {}


def test_starting_values_by_node_saved_for_another_size_are_padded():
    from marketmirror.admin.pages import start_values
    from marketmirror.forecasting.training_settings import TrainingSettings
    html = start_values.editor(TrainingSettings(hidden=8, bias_nodes='[0.5]'), 5, 'train')
    assert 'name="bias_node_0" ' in html and 'value="0.5"' in html and 'name="bias_node_12"' in html


def test_national_values_keep_typed_or_equal_settings_and_note_an_empty_download(repo, monkeypatch):
    from marketmirror.finance import national_values as nv, calc_settings
    from marketmirror.core import secrets
    monkeypatch.setattr(nv, 'sources', lambda r: {'tax': 'typed', 'insurance': 'latest'})
    monkeypatch.setattr(nv, 'load', lambda r: {'insurance': {'2024': calc_settings.REPORT['insurance']}})
    assert nv.apply(repo)['insurance'] == calc_settings.REPORT['insurance']
    monkeypatch.setattr(secrets, 'fred_key', lambda root=None: 'abcdefabcdefabcdefabcdefabcdef12')
    monkeypatch.setattr(nv, 'renters_insurance', lambda key, base, get: {})
    monkeypatch.setattr(nv, 'load', lambda r: {})
    saved = {}
    from marketmirror.operations import automation
    monkeypatch.setattr(automation, 'save', lambda r, key, value: saved.update(value))
    nv.refresh(repo, get=lambda *a, **k: (_ for _ in ()).throw(ValueError('offline')))
    assert 'renters insurance for' not in saved.get('note', '')


def test_more_refusals_with_plain_messages(repo):
    from marketmirror.security import enrollment, auth
    from marketmirror.forecasting.training_settings import TrainingSettings
    from marketmirror.core import model_names
    auth.bootstrap(repo, 'A-long-test-password-2026')
    with pytest.raises(ValueError, match='cannot remove your own account'):
        enrollment.remove(repo, 'admin', 'admin')
    with pytest.raises(ValueError, match='do not match'):
        enrollment.complete(repo, 'admin', 'a', 'b', 'KEY', '123456')
    from marketmirror.security import totp
    key = enrollment.new_secret()
    with pytest.raises(ValueError, match='Save your recovery codes'):
        enrollment.complete(repo, 'admin', 'A-new-long-password-2026', 'A-new-long-password-2026', key, totp.code_at(key, totp.counter_now()), saved=False)
    with pytest.raises(ValueError, match='Unknown output head'):
        TrainingSettings(output_head='cosine')
    with pytest.raises(ValueError, match='Invalid training mode'):
        TrainingSettings.from_form({'automatic': 'sometimes'}, 1000)
    with pytest.raises(ValueError, match='printable characters'):
        model_names.clean('model\x00one')


def test_basic_results_without_a_story_or_years():
    from marketmirror.web import basic
    html = basic.results({'summary': 'Close call', 'final': {'buy': 1, 'rent': 2}, 'scenario': {}, 'monthly': []}, {}, '/')
    assert 'In plain words' not in html and 'Both paths by year' not in html


def test_upgrade_on_sqlite_drops_a_retired_column_and_skips_missing_tables_on_mysql(repo, monkeypatch):
    from marketmirror.database import upgrade
    with repo.engine.begin() as c:
        c.exec_driver_sql('ALTER TABLE "training_settings" ADD COLUMN "train_to_target" BOOLEAN NOT NULL DEFAULT 0')
    assert any('train_to_target' in line for line in upgrade.upgrade(repo)) and upgrade.plan(repo.engine) == []

    class Inspector:
        def get_table_names(self):
            return ['job_settings']

        def get_check_constraints(self, table):
            return [{'name': 'ck_parallel_limit', 'sqltext': 'parallel_limit BETWEEN 1 AND 32'}]

    class Connection:
        class dialect:
            name = 'mysql'
    monkeypatch.setattr(upgrade, 'inspect', lambda c: Inspector())
    assert upgrade.widened(Connection()) == []


def test_odd_dump_text_old_young_models_and_empty_storage(tmp_path, monkeypatch):
    from marketmirror.operations import backup_view
    from marketmirror.admin.pages.recovery import storage_chart
    from marketmirror.admin import advanced
    assert backup_view.values("(1,'never closed") == []
    assert 'Whole disk' not in storage_chart({'backups': 1, 'models': 2, 'other': 3, 'free': None, 'disk': None})
    monkeypatch.setattr(advanced, 'ROOT', tmp_path)
    r = Repository(create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False}))
    r.initialize()
    from marketmirror.security import auth
    auth.bootstrap(r, 'A-long-test-password-2026')
    assert advanced.purge_database(r, 'admin')['model_folders'] == 0, 'no models folder at all'
    r.engine.dispose()


def test_the_baseline_start_needs_a_baseline_it_can_work_out(monkeypatch):
    import numpy as np
    from marketmirror.forecasting import five_series as fs
    from marketmirror.forecasting.training_settings import TrainingSettings
    from tests.forecasting.test_five_series_edges import shaped
    months, a, series, features, tr, va = shaped()
    monkeypatch.setattr(fs, 'baseline', lambda a, end, *rest: np.full(5, np.nan))
    with pytest.raises(ValueError, match='baseline could not be worked out'):
        fs.fit_model(a[:va], TrainingSettings(hidden=8, lookback=6, start_from='baseline'), 2, tr, va, seed=1)
