# /tests/admin/test_indicators_and_advanced.py
# Economic indicators (Data updates), model inputs (Train > Advanced settings), and Settings > Advanced.
import re
import numpy as np
import pytest
from sqlalchemy import insert, select
from marketmirror.data import indicators
from marketmirror.database import design as schema
from marketmirror.database.settings_store import defaults
from marketmirror.operations import automation
from test_admin_pages import repo, processes, client, sign_in, model, PASSWORD  # noqa: F401  (fixtures)
from auth_fixture import fresh_code


class FakeAdapter:
    def __init__(self, key, values):
        self.key, self.values = key, values

    def download(self):
        return ('\n'.join(f'{m},{v}' for m, v in self.values)).encode()

    def parse(self, raw):
        return [{'source': self.key, 'region': 'US', 'month': m, 'value': float(v)} for m, v in self.values]

    def record(self, raw):
        import hashlib
        from datetime import datetime
        return {'key': self.key, 'url': indicators.BY_KEY[self.key].url, 'retrieved_at': datetime(2026, 12, 1), 'sha256': hashlib.sha256(raw).hexdigest()}


def fake(monkeypatch, which):
    monkeypatch.setattr(indicators, 'adapters', lambda: which)


def test_indicator_list_uses_fred_ids_and_new_keys():
    assert [i.fred_id for i in indicators.INDICATORS if i.source == 'fred'] == ['GS10', 'UNRATE', 'SAND706UR', 'USREC', 'SAND706BPPRIVSA', 'MSACSR', 'GASREGWCM', 'CUUSA424SEHA', 'CUUR0000SEHA']
    assert [i.key for i in indicators.INDICATORS if i.source == 'shiller'] == ['treasury_long', 'cape', 'dividend_yield']
    from marketmirror.database import seed
    assert set(indicators.KEYS) <= set(seed.codes()), 'every indicator has its own series in the database'
    assert not {'gas', 'dollar', 'treasury10', 'rent_cpi'} & set(seed.codes()), 'retired indicators are not set up again'
    with pytest.raises(ValueError):
        indicators.check([{'source': 'gas_west', 'month': '2020-01', 'value': 0.0}], 'gas_west')
    indicators.check([{'source': 'recession', 'month': '2020-04', 'value': 0.0}], 'recession')


def test_retired_indicators_appear_nowhere_an_administrator_works(repo):
    from marketmirror.admin.pages.models import inputs_fieldset
    from marketmirror.admin.pages.data import indicators_tab
    pages = str(inputs_fieldset(repo)) + str(indicators_tab(repo, 'token', [], [], None))
    for name in ('Unemployment rate (U.S.)', 'Recession months', 'Building permits', 'Months of supply', 'U.S. unemployment'):
        assert name not in pages, name
    assert 'Unemployment rate (San Diego)' in pages
    assert set(indicators.ACTIVE_KEYS) == set() and list(indicators.MARKET_EXTRAS) == ['rate30', 'rate30_change12', 'payment_burden'], 'the mortgage rate and the two inputs worked out from it'
    for kept in ('yield10', 'gas_west', 'unemployment_sd', 'treasury_long', 'cape', 'dividend_yield'):
        assert indicators.BY_KEY[kept].check_only and not indicators.BY_KEY[kept].retired, 'still downloaded'
    assert 'cpi' not in indicators.MARKET_EXTRAS and indicators.names(['cpi']) == ['Consumer Price Index'], 'old models that used the CPI still show its name'
    assert {a.key for a in indicators.adapters()} == set(indicators.ACTIVE_KEYS) | set(indicators.RENT_INDEXES) | {'yield10', 'gas_west', 'unemployment_sd', 'treasury_long', 'cape', 'dividend_yield'}, 'reference series are still downloaded, never model inputs'
    from marketmirror.operations import automation
    automation.save(repo, indicators.INPUTS_KEY, {'extra': ['recession', 'permits_sd', 'gas_west', 'yield10', 'rate30']})
    assert indicators.chosen(repo) == ('rate30',), 'inputs saved before the change that are no longer offered drop out'
    original = repo.models
    repo.models = lambda: [{'state': 'approved', 'metadata_json': {'features': ['home', 'rent', 'stock', 'home_lower', 'home_upper', 'recession', 'yield10']}}]
    try:
        note = str(inputs_fieldset(repo))
    finally:
        repo.models = original
    assert 'Recession months is no longer downloaded or offered, so the next model you train will not use it' in note
    assert '10-year Treasury yield is still downloaded for checking but no longer offered as a model input' in note


def test_download_stores_indicators_and_one_failure_does_not_stop_others(repo, monkeypatch):
    class Broken(FakeAdapter):
        def download(self):
            raise OSError('FRED refused')
    fake(monkeypatch, [Broken('yield10', []), FakeAdapter('unemployment_sd', [('2020-03', 4.1), ('2020-04', 14.2), ('2020-05', 13.0)]), FakeAdapter('gas_west', [('2020-03', 3.4)])])
    backups = []
    out = indicators.download(repo, progress=lambda _: None, backup_fn=lambda: backups.append(1), force=True)
    assert out == {'yield10': None, 'unemployment_sd': 3, 'gas_west': 1} and backups == [1]
    have = indicators.available(repo)
    assert set(have) == {'unemployment_sd', 'gas_west'} and have['unemployment_sd']['first'] == '2020-03'
    again = indicators.download(repo, progress=lambda _: None, backup_fn=lambda: backups.append(1), force=True)
    assert again['unemployment_sd'] == 3 and backups == [1]
    assert not {'yield10', 'gas_west', 'unemployment_sd'} & set(indicators.choices(repo)), 'downloaded, but kept to verify, not offered'
    with pytest.raises(ValueError, match='kept for reference'):
        indicators.save_chosen(repo, ['gas_west', 'unemployment_sd'])
    with pytest.raises(ValueError, match='no downloaded data'):
        indicators.save_chosen(repo, ['rate30'])


def test_retired_indicators_are_not_downloaded_or_offered():
    keys = [a.key for a in indicators.adapters()]
    assert keys == ['yield10', 'unemployment_sd', 'gas_west', 'treasury_long', 'cape', 'dividend_yield', 'rent_cpi_sd', 'rent_cpi_us']
    assert not {'unemployment_us', 'recession', 'permits_sd', 'supply_new'} & set(indicators.ACTIVE_KEYS)
    assert 'rate15' not in indicators.MARKET_EXTRAS and indicators.names(['rate15']) == ['15-year mortgage rate']


def test_training_accepts_indicators_and_keeps_zero_recession_months():
    from marketmirror.forecasting.five_series import prepare, OPTIONAL
    assert set(indicators.KEYS) <= set(OPTIONAL)
    rows = [{'source': k, 'region': 'San Diego, CA' if k != 'stock' else 'US', 'month': m, 'value': 100.0 + i} for k in ('home', 'home_lower', 'home_upper', 'rent', 'stock')
            for i, m in enumerate(('2020-01', '2020-02', '2020-03'))]
    rows += [{'source': 'recession', 'region': 'US', 'month': '2020-02', 'value': 0.0}, {'source': 'recession', 'region': 'US', 'month': '2020-03', 'value': 1.0}]
    months, a, series, features = prepare(rows, ('recession',))
    assert features[5:] == ('recession',) and series['recession'] == {'2020-02': 0.0, '2020-03': 1.0} and a[1, 5] == 0.0


def test_input_tests_need_holdout_and_current_data():
    import torch
    from marketmirror.forecasting.five_series import FiveOutputNet, input_tests, TARGETS
    from marketmirror.forecasting.training_settings import TrainingSettings
    rng = np.random.default_rng(1)
    a = rng.normal(0, .01, (80, 6))
    a[60:, 5] = np.nan   # the extra input has no data in the holdout
    settings = TrainingSettings(lookback=4)
    net = FiveOutputNet(6, 8, seed=1)
    months = [f'{2000 + i // 12}-{i % 12 + 1:02d}' for i in range(80)]
    mean, sd = np.zeros(6), np.ones(6)
    out = input_tests(net, a, months, TARGETS + ('gas_west',), settings, mean, sd, 40, 60, [{'source': 'gas_west', 'month': '2026-01'}])
    assert not out['passed'] and out['inputs'][0]['holdout_months_with_data'] == 0
    a[60:, 5] = .01
    out = input_tests(net, a, months, TARGETS + ('gas_west',), settings, mean, sd, 40, 60, [])
    assert not out['passed'] and not out['inputs'][0]['available_now']
    out = input_tests(net, a, months, TARGETS + ('gas_west',), settings, mean, sd, 40, 60, [{'source': 'gas_west', 'month': '2026-01'}])
    assert out['passed'] and set(out['inputs'][0]['error_without_it_minus_with_it']) == set(TARGETS)
    assert input_tests(net, a[:, :5], months, TARGETS, settings, mean[:5], sd[:5], 40, 60, [])['passed']



def offer(monkeypatch, *keys):
    """Make reference series choosable again for a test of the choosing itself (only the 30-year mortgage rate is offered now)."""
    from dataclasses import replace
    built = tuple(replace(i, check_only=False) if i.key in keys else i for i in indicators.BUILT_IN)
    monkeypatch.setattr(indicators, 'BUILT_IN', built)
    monkeypatch.setattr(indicators, 'INDICATORS', built)
    monkeypatch.setattr(indicators, 'ACTIVE_KEYS', tuple(i.key for i in built if not i.retired and not i.check_only))
    monkeypatch.setattr(indicators, 'BY_KEY', {i.key: i for i in built})


def test_data_tab_training_inputs_and_csv(repo, client, monkeypatch):
    offer(monkeypatch, 'gas_west', 'yield10')
    fake(monkeypatch, [FakeAdapter('gas_west', [('2020-03', 3.4), ('2020-04', 3.1)])])
    indicators.download(repo, progress=lambda _: None, backup_fn=lambda: None)
    t = sign_in(client)
    data = client.get('/admin/data').text
    assert '>Economic indicators</button>' in data and '<legend>Economic indicators</legend>' in data and 'name="i_gas_west"' in data and 'SAND706UR' in data
    assert 'training a completely new model' in data and '/admin/data/indicators/gas_west.csv' in data
    csv = client.get('/admin/data/indicators/gas_west.csv')
    assert csv.headers['content-type'].startswith('text/csv') and '2020-04,3.1' in csv.text
    assert client.get('/admin/data/indicators/nope.csv').status_code == 404
    assert client.post('/admin/job/indicators', data={'token': t}, follow_redirects=False).status_code == 303
    page = client.get('/admin/models').text
    assert 'Model inputs' in page and 'Changing the inputs means training a completely new model' in page
    assert 'name="input_gas_west"' in page and 'name="input_yield10"' not in page and 'download it first' in page
    form = re.search(r'<form[^>]*action="/admin/models/settings".*?</form>', page, re.S).group(0)
    boxes = {n for n in re.findall(r'type="checkbox" name="([a-z0-9_]+)" value="1"(?! checked)', form)}
    fields = {n: v for n, v in re.findall(r'name="([a-z0-9_]+)"[^>]*value="([^"]*)"', form) if n not in boxes}
    fields.pop('then', None)  # the buttons: a browser sends only the one pressed
    fields.update(token=t, input_gas_west='1')
    assert client.post('/admin/models/settings', data=fields, follow_redirects=False).status_code == 303
    assert indicators.chosen(repo) == ('gas_west',)
    fields.pop('input_gas_west'); fields['input_yield10'] = '1'
    assert client.post('/admin/models/settings', data=fields).status_code == 422
    client.post('/admin/models/settings/reset', data={'token': t})
    assert indicators.chosen(repo) == ()


def test_training_refuses_chosen_inputs_without_data(repo, monkeypatch):
    offer(monkeypatch, 'yield10')
    from marketmirror.operations import pipeline
    monkeypatch.setattr(pipeline, 'download_due', lambda repo: False)
    automation.save(repo, indicators.INPUTS_KEY, {'extra': ['yield10']})
    with pytest.raises(ValueError, match='no downloaded data'):
        pipeline.train(repo, 1000, progress=lambda _: None)


def test_settings_advanced_reset_and_clear_models(repo, client, monkeypatch):
    import marketmirror.operations.backup_tools as bt
    import marketmirror.data.prepared_market as pm
    backups, published = [], []
    monkeypatch.setattr(bt, 'backup', lambda: backups.append(1))
    monkeypatch.setattr(pm, 'prepare', lambda repo, progress=None: published.append(1))
    t = sign_in(client)
    automation.save(repo, 'training_settings', {'epochs': 2000})
    automation.save(repo, indicators.INPUTS_KEY, {'extra': ['cpi']})
    automation.save(repo, 'site_view', {'view': 'classic'})
    assert client.post('/admin/settings/advanced/reset', data={'token': t, 'reset_training': '1', 'password': PASSWORD, 'code': 'bad'}).status_code == 403
    assert client.post('/admin/settings/advanced/reset', data={'token': t, 'reset_training': '1', 'password': PASSWORD, 'code': fresh_code()}, follow_redirects=False).status_code == 303
    assert automation.load(repo, 'training_settings') == defaults('training_settings') and indicators.chosen(repo) == () and automation.load(repo, 'site_view')['view'] == 'classic'
    assert backups == [1]
    model(repo, 'a' * 32, 'approved')
    model(repo, 'b' * 32, 'candidate')
    assert 'Saved models now: 1 approved, 1 candidate' in client.get('/admin/settings').text
    assert client.post('/admin/settings/advanced/clear-models', data={'token': t, 'password': PASSWORD, 'code': fresh_code()}).status_code == 422
    done = client.post('/admin/settings/advanced/clear-models', data={'token': t, 'confirm': '1', 'password': PASSWORD, 'code': fresh_code()}, follow_redirects=False)
    assert done.status_code == 303 and done.headers['location'].endswith('#tab-maintenance')
    assert repo.models() == [] and published == [1] and backups == [1, 1]


def test_every_reset_box_starts_unchecked_and_the_purge_keeps_only_sign_in(repo, client, monkeypatch, tmp_path):
    import marketmirror.operations.backup_tools as bt
    from marketmirror.admin import advanced
    from marketmirror.core import config
    monkeypatch.setattr(advanced, 'ROOT', tmp_path)
    dump = tmp_path / 'before.sql'
    dump.write_bytes(b'CREATE TABLE x;\n-- Dump completed on 2026-12-22')
    monkeypatch.setattr(bt, 'backup', lambda: dump)
    t = sign_in(client)
    page = client.get('/admin/settings').text
    assert 'Check the items you want to set back to defaults.' in page and 'name="reset_loans"' in page
    resets = page[page.index('Check the items you want to set back to defaults.'):page.index('Reset chosen settings')]
    assert ' checked>' not in resets and ' checked ' not in resets.replace('the checked items', '')
    assert 'Danger zone' in page and 'Purge the application database' in page and 'Kept (sign-in)' in page
    automation.save(repo, 'loan_terms', {'offered': [20]})
    repo.event('admin', 'Something happened')
    model(repo, 'a' * 32, 'approved')
    (tmp_path / 'runtime' / 'models' / 'run').mkdir(parents=True)
    plan = advanced.purge_plan(repo)
    assert plan['emptied'] > 0 and plan['model_folders'] == 1
    form = {'token': t, 'confirm': '1', 'password': PASSWORD, 'code': fresh_code()}
    assert client.post('/admin/settings/advanced/purge-database', data=form | {'word': 'purge'}).status_code == 422
    done = client.post('/admin/settings/advanced/purge-database', data=form | {'word': 'PURGE', 'code': fresh_code()}, follow_redirects=False)
    assert done.status_code == 303
    assert repo.models() == [] and automation.load(repo, 'loan_terms') == defaults('loan_terms') and not (tmp_path / 'runtime' / 'models' / 'run').exists()
    assert len(repo.rows(select(schema.admins))) == 1 and client.get('/admin/settings').status_code == 200
    events = repo.rows(select(schema.events))
    assert len(events) == 1 and 'purged the application database (backup before.sql)' in events[0]['description']


def test_a_copied_model_keeps_an_input_that_is_now_only_kept_for_checking(repo, monkeypatch):
    fake(monkeypatch, [FakeAdapter('yield10', [('2020-03', 1.5), ('2020-04', 0.7)])])
    indicators.download(repo, progress=lambda _: None, backup_fn=lambda: None, force=True)
    assert 'yield10' not in indicators.choices(repo) and indicators.usable(repo)['yield10'] == '10-year Treasury yield', 'a clone may still train with it'
    with pytest.raises(ValueError, match='kept for reference'):
        indicators.save_chosen(repo, ['yield10'])
    assert indicators.copyable('cpi') and indicators.copyable('yield10') and not indicators.copyable('rent_cpi_us') and not indicators.copyable('rate30')


def test_derived_inputs_are_offered_once_their_series_have_data(repo, monkeypatch):
    from sqlalchemy import select
    have = {'rate30'}
    real_rows = repo.rows
    monkeypatch.setattr(indicators, 'available', lambda r: {})
    monkeypatch.setattr(repo, 'rows', lambda q: [{'source': s, 'n': 5} for s in have] if 'observation' in str(q) and 'count' in str(q).lower() else real_rows(q))
    got = indicators.choices(repo)
    assert 'rate30_change12' in got and 'payment_burden' not in got, 'the payment burden also needs home values and the CPI'
    have |= {'home', 'cpi'}
    assert 'payment_burden' in indicators.choices(repo)
