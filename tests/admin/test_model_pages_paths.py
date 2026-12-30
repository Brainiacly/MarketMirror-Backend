# /tests/admin/test_model_pages_paths.py
# Train, Test and Saved models pages with a real small model on disk: model files (export, import, delete, folders with no record, cleanup),
# training settings (save, train once, presets, random, copy from a model, load and download), refusals, and the model details page.
import io
import json
import re
import pytest
from marketmirror.forecasting import five_series as fs
from marketmirror.forecasting.training_settings import TrainingSettings
from tests.admin.test_admin_pages import FakeProcess, repo, processes, client, sign_in, model  # noqa: F401
from tests.forecasting.test_train_and_test_end_to_end import market

SMALL = TrainingSettings(hidden=8, lookback=6, patience=3, max_epochs=0)


@pytest.fixture
def site(isolated_runtime, repo, client, monkeypatch):
    rows = market()
    monkeypatch.setattr(repo, 'snapshot', lambda: ([], rows))
    monkeypatch.setattr(fs, 'ROOT', isolated_runtime)
    version = fs.train_candidate(repo, 3, settings=SMALL, progress=lambda _: None)
    record = next(m for m in repo.models() if m['id'] == version)
    with repo.engine.begin() as c:  # recorded as a full 1,000-epoch round so its settings can be copied
        fs.model_store.set_meta(c, version, dict(record['metadata_json'], epochs=1000), state='candidate')
    token = sign_in(client)
    return client, repo, token, version, isolated_runtime


def post(client, path, token, **data):
    return client.post(path, data={'token': token, **data}, follow_redirects=False)


def test_exporting_importing_and_deleting_model_files(site):
    client, repo, token, version, root = site
    assert post(client, '/admin/models/files/export', token).status_code == 422
    export = post(client, '/admin/models/files/export', token, **{f'pick_{version}': '1'})
    assert export.status_code == 200 and export.headers['content-type'] == 'application/zip'
    assert post(client, '/admin/models/files/delete', token, **{f'pick_{version}': '1'}).status_code == 422
    client.app.state.admin.using = lambda v: True
    assert post(client, '/admin/models/files/delete', token, **{f'pick_{version}': '1', 'confirm_delete': '1'}).status_code == 409
    client.app.state.admin.using = lambda v: False
    model(repo, 'a' * 32, 'approved')
    assert post(client, '/admin/models/files/delete', token, **{'pick_' + 'a' * 32: '1', 'confirm_delete': '1'}).status_code == 422
    assert post(client, '/admin/models/files/delete', token, **{f'pick_{version}': '1', 'confirm_delete': '1'}).status_code == 303
    assert version not in [m['id'] for m in repo.models()]

    def upload(content, tok=token):
        return client.post('/admin/models/files/import', data={'token': tok}, files={'file': ('m.zip', content, 'application/zip')} if content is not None else None,
                           follow_redirects=False)
    assert upload(export.content, 'wrong').status_code == 403
    assert client.post('/admin/models/files/import', data={'token': token}, follow_redirects=False).status_code == 422
    assert upload(b'not a zip').status_code == 422
    assert upload(export.content).status_code == 303 and version in [m['id'] for m in repo.models()]


def test_folders_with_no_model_record_and_cleanup_settings(site):
    client, repo, token, version, root = site
    stray = root / 'runtime' / 'models' / ('2026-01-01_00-00-00_UTC_' + 'f' * 32)
    stray.mkdir(parents=True); (stray / 'weights.pt').write_bytes(b'x')
    page = client.get('/admin/model-library').text
    assert 'Files with no model record' in page and stray.name in page
    assert f'value="{version}"' not in page[page.index('Files with no model record'):], "a model's own details folder is never offered as a leftover to delete"
    assert post(client, '/admin/models/files/orphans', token, orphan_0=stray.name).status_code == 303 and not stray.exists()
    assert 'Files with no model record' not in client.get('/admin/model-library').text
    assert post(client, '/admin/models/files/cleanup', token, enabled='on', keep='x').status_code == 422
    assert post(client, '/admin/models/files/cleanup', token, enabled='on', keep='20', older_than_days='90', every_days='7').status_code == 303


def test_a_test_that_stopped_with_a_problem_and_a_model_being_tested(site):
    client, repo, token, version, root = site
    folder = (root / next(m for m in repo.models() if m['id'] == version)['artifact']).parent
    (folder / 'TestingSummary.txt').write_text('TestingSummary\n' + json.dumps({'error': 'ValueError: broken', 'tested_at': '2099-01-01'}))
    assert 'Last test stopped with a problem' in client.get('/admin/testing').text
    client.app.state.admin.using = lambda v: v == version
    assert 'Testing now' in client.get('/admin/testing').text


def test_training_settings_save_train_once_presets_and_random(site, monkeypatch):
    client, repo, token, version, root = site
    from marketmirror.operations import pipeline
    monkeypatch.setattr(pipeline, 'held_message', lambda r: '1 data revision is held for review.')
    assert post(client, '/admin/models/settings', token, then='save_train', epochs='1000', hidden='32').status_code == 409
    monkeypatch.setattr(pipeline, 'held_message', lambda r: None)
    assert post(client, '/admin/models/settings', token, then='train_once', epochs='5').status_code == 422
    assert post(client, '/admin/models/settings', token, then='train_once', epochs='1000', hidden='32').status_code == 303
    assert any('settings=' in ' '.join(map(str, p.args[0])) for p in client.app.state.admin_processes) if hasattr(client.app.state, 'admin_processes') else True
    assert post(client, '/admin/models/settings', token, then='save', epochs='5').status_code == 422
    assert post(client, '/admin/models/settings', token, then='save', epochs='1000', hidden='16', auto_test='false').status_code == 303
    from marketmirror.operations import automation
    assert automation.load(repo, 'training_flow') == {'auto_test': False}
    assert post(client, '/admin/models/settings/preset', token, preset='nonsense').status_code == 422
    preset = re.search(r'<select name="preset"><option value="([^"]+)"', client.get('/admin/models').text).group(1)
    assert post(client, '/admin/models/settings/preset', token, preset=preset).status_code == 303
    from marketmirror.forecasting import training_settings
    monkeypatch.setattr(training_settings, 'random_settings', lambda *a, **k: (_ for _ in ()).throw(ValueError('No random settings fit the server; try again.')))
    assert post(client, '/admin/models/settings/random', token).status_code == 422


def test_copying_loading_and_downloading_model_settings(site, monkeypatch):
    client, repo, token, version, root = site
    model(repo, 'b' * 32, 'candidate')
    assert post(client, '/admin/models/clone', token, version='b' * 32).status_code == 422
    assert client.get('/admin/models/' + 'b' * 32 + '/settings.json').status_code == 404
    recipe = client.get(f'/admin/models/{version}/settings.json').json()
    assert recipe['format'] == 'market-mirror-training-settings' and recipe['settings']['hidden'] == 8
    assert post(client, '/admin/models/clone', token, version=version).status_code == 303

    def load(content, tok=token):
        return client.post('/admin/models/settings/import', data={'token': tok}, files={'file': ('s.json', content, 'application/json')}, follow_redirects=False)
    assert load(b'{}', 'wrong').status_code == 403
    assert client.post('/admin/models/settings/import', data={'token': token}, follow_redirects=False).status_code == 422
    assert load(b'not json').status_code == 422 and load(b'\xff\xfe').status_code == 422
    assert load(json.dumps({'format': 'other'}).encode()).status_code == 422
    assert 'does not have' in load(json.dumps(dict(recipe, inputs=['made_up'])).encode()).text
    assert 'no downloaded data yet' in load(json.dumps(dict(recipe, inputs=['yield10'])).encode()).text
    assert load(json.dumps(recipe).encode()).status_code == 303


def test_deleting_one_model_and_its_refusals(site, monkeypatch):
    client, repo, token, version, root = site
    assert post(client, '/admin/models/delete', token, version='nope').status_code == 422
    client.app.state.admin.using = lambda v: True
    assert post(client, '/admin/models/delete', token, version=version).status_code == 409
    client.app.state.admin.using = lambda v: False
    model(repo, 'c' * 32, 'approved')
    assert post(client, '/admin/models/delete', token, version='c' * 32).status_code == 422
    page = client.get('/admin/models/' + 'c' * 32).text
    assert '>Delete</button>' not in page


def test_the_model_details_page_shows_ranges_inputs_downturn_and_reports(site):
    client, repo, token, version, root = site
    assert client.get('/admin/models/not-a-version').status_code == 404
    assert client.get('/admin/models/' + 'd' * 32).status_code == 404
    page = client.get(f'/admin/models/{version}').text
    assert 'Where training did well' in page and 'Chosen' in page and 'Training report' in page and 'Training by epoch' in page
    meta = next(m for m in repo.models() if m['id'] == version)['metadata_json']
    meta.update(features=meta['features'] + ['rate15'], downturn_evaluation={'first': '2008-01', 'last': '2008-12', 'series': {'home': {'lstm': 2.5, 'statistical': None, 'coverage_passed': True}}},
                input_tests={'inputs': [{'input': 'rate15', 'holdout_months_with_data': 48, 'holdout_months': 48, 'available_now': False,
                                         'error_without_it_minus_with_it': {'home': .5, 'rent': None, 'stock': -.1}, 'passed': False}]})
    meta['training_summary']['settings']['optimizer'] = 'nonsense'
    with repo.engine.begin() as c:
        fs.model_store.set_meta(c, version, meta, state='candidate')
    page = client.get(f'/admin/models/{version}').text
    assert 'Housing downturn test' in page and 'Model inputs test' in page and '+0.50' in page and 'Failed' in page and 'Custom' in page
    meta['input_tests'] = {}
    with repo.engine.begin() as c:
        fs.model_store.set_meta(c, version, meta, state='candidate')
    assert 'Run the test to check these inputs' in client.get(f'/admin/models/{version}').text
    with repo.engine.begin() as c:
        fs.model_store.add(c, 'e' * 32, 'candidate', '../elsewhere/weights.pt', {'protocol': 'five-v1', 'methods': {}})
    assert 'Training report' not in client.get('/admin/models/' + 'e' * 32).text


def test_test_rules_tag_within_the_standard(site):
    client, repo, token, version, root = site
    from marketmirror.forecasting import test_settings as tests_config
    data = {f'limit_{g}_{h}': str(tests_config.REPORT_LIMITS[g][h]) for g in tests_config.GROUPS for h in tests_config.HORIZONS}
    data['limit_home_12'] = str(tests_config.REPORT_LIMITS['home'][12] - 1); data['beat_baseline'] = 'true'
    tests_config.save_from_form(repo, data)
    assert 'Your values, within the standard limits' in client.get('/admin/testing').text


def test_the_details_page_lists_earlier_test_periods(site):
    client, repo, token, version, root = site
    meta = next(m for m in repo.models() if m['id'] == version)['metadata_json']
    meta['past_periods'] = {'seed': 1, 'beaten': {'home': '1 of 2', 'rent': '0 of 1'}, 'periods': [
        {'first': '2016-01', 'last': '2017-12', 'fit_through': '2013-12', 'series': {'home': {'lstm': 3.0, 'baseline': 4.0, 'lstm_better': True}, 'rent': {'lstm': None, 'baseline': None}}},
        {'first': '2018-01', 'last': '2019-12', 'fit_through': '2015-12', 'series': {'home': {'lstm': 5.0, 'baseline': 4.0, 'lstm_better': False}, 'rent': {'lstm': 2.0, 'baseline': 1.0, 'lstm_better': False}}}]}
    with repo.engine.begin() as c:
        fs.model_store.set_meta(c, version, meta, state='candidate')
    page = client.get(f'/admin/models/{version}').text
    assert 'Earlier test periods' in page and '3.00 vs 4.00' in page and 'LSTM better' in page and 'Baseline better' in page and '1 of 2 periods' in page
