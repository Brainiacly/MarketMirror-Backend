# /tests/admin/test_model_recipes.py
"""A model's exact settings can be copied into a new Training draft, downloaded, and loaded back from a file; the model itself never changes."""
import io
import re
import json
from test_admin_pages import repo, client, processes, sign_in
from marketmirror.forecasting.training_settings import load_saved
from marketmirror.data import indicators


def trained(repo, ident, **settings):
    from marketmirror.database import model_store
    from dataclasses import asdict
    from marketmirror.forecasting.training_settings import TrainingSettings
    meta = {'protocol': 'five-v1', 'epochs': 1200, 'features': ['home', 'rent', 'stock', 'home_lower', 'home_upper'],
            'training_summary': {'settings': asdict(TrainingSettings(**settings)), 'targets': {'on': True, 'met': True, 'met_at': 1100, 'restarts': 1}}}
    with repo.engine.begin() as c:
        model_store.add(c, ident, 'candidate', f'runtime/models/{ident}/weights.pt', meta)


def test_clone_download_and_load_settings(repo, client):
    token = sign_in(client)
    ident = 'c' * 32
    trained(repo, ident, hidden=64, layers=2, lookback=36, learning_rate=.0003, weight_decay=.01)
    page = client.get(f'/admin/models/{ident}').text
    assert 'Exact settings and inputs' in page and f'href="/admin/models?clone={ident}#train-model">Clone</a>' in page and 'Keep weights small' in page and 'Train to target' not in page
    table = page[page.index('Exact settings and inputs'):page.index('/settings.json" download>Download</a>')]
    for label, value in (('Hidden units per layer', '64'), ('LSTM layers', '2'), ('Months of history per forecast (lookback)', '36'), ('Learning rate (alpha)', '0.0003'),
                         ('Weight update method (optimizer)', 'Adam (recommended)'), ('Weight decay (0 = off)', '0.01'), ('Starting weights', 'Random between -0.18 and 0.18')):
        assert f'<td>{label}</td><td>{value}</td>' in table.replace('&#x27;', "'"), label
    assert 'weight mode' not in table and 'adam beta1' not in table and '>hidden<' not in table, 'the same names as the Train form'
    before = json.dumps(repo.models()[0]['metadata_json'], sort_keys=True)
    assert client.post('/admin/models/clone', data={'token': token, 'version': ident}, follow_redirects=False).headers['location'].endswith('/admin/models#train')
    settings, epochs = load_saved(repo)
    assert (settings.hidden, settings.layers, settings.lookback, epochs) == (64, 2, 36, 1200) and indicators.chosen(repo) == ()
    assert json.dumps(repo.models()[0]['metadata_json'], sort_keys=True) == before
    recipe = client.get(f'/admin/models/{ident}/settings.json').json()
    assert recipe['format'] == 'market-mirror-training-settings' and recipe['settings']['hidden'] == 64
    current = client.get('/admin/models/settings.json').json()
    current['settings']['hidden'] = 128
    loaded = client.post('/admin/models/settings/import', data={'token': token}, files={'file': ('s.json', io.BytesIO(json.dumps(current).encode()), 'application/json')}, follow_redirects=False)
    assert loaded.status_code == 303 and load_saved(repo)[0].hidden == 128
    bad = client.post('/admin/models/settings/import', data={'token': token}, files={'file': ('s.json', io.BytesIO(b'{"x": 1}'), 'application/json')})
    assert bad.status_code == 422 and 'not a Market Mirror training settings file' in bad.text
    assert client.post('/admin/models/clone', data={'token': token, 'version': 'd' * 32}).status_code == 422
    current['inputs'] = ['nonsense']
    odd = client.post('/admin/models/settings/import', data={'token': token}, files={'file': ('s.json', io.BytesIO(json.dumps(current).encode()), 'application/json')})
    assert odd.status_code == 422 and 'inputs this site does not have' in odd.text


def test_clone_opens_the_whole_recipe_in_train_new_model_and_trains_from_it(repo, client, processes):
    from marketmirror.database import model_store
    from dataclasses import asdict
    from marketmirror.forecasting.training_settings import TrainingSettings
    import json
    token = sign_in(client)
    ident = 'e' * 32
    meta = {'protocol': 'five-v1', 'epochs': 1200, 'features': ['home', 'rent', 'stock', 'home_lower', 'home_upper'],
            'training_summary': {'settings': asdict(TrainingSettings(hidden=48, start_from='baseline')), 'seed': 8_123_456_789_012_345_678}}
    with repo.engine.begin() as c:
        model_store.add(c, ident, 'candidate', f'runtime/models/{ident}/weights.pt', meta)
    page = client.get(f'/admin/models?clone={ident}').text
    window = page[page.index(f'id="clone-{ident[:12]}"'):]
    assert 'data-open-now' in page[page.index(f'id="clone-{ident[:12]}"') - 300:page.index(f'id="clone-{ident[:12]}"') + 200], 'Clone on a model page opens its window on Train'
    assert 'These are the settings this model was trained with' in window and 'name="hidden"' in window and 'value="48"' in window and 'value="1200"' in window
    assert 'show the values this model started from (seed 8123456789012345678)' in window and '>Train and test</button>' in window and '>Cancel</button>' in window
    assert 'data-each-values="weight"' in window and 'data-each-values="bias"' in window and 'name="weight_mode" value="set" checked' in window
    assert f'data-popover="clone-{ident[:12]}"' in page, 'the Clone picker opens the same window'
    plain = client.get('/admin/models').text
    assert '<optgroup label="Not tested yet (' in plain and 'Can be used (' not in plain, 'the same groups and names as Saved models'
    from marketmirror.database import model_store
    trained(repo, 'f' * 32)
    with repo.engine.begin() as c:
        meta = next(m for m in model_store.load(c) if m['id'] == 'f' * 32)['metadata_json']
        model_store.set_meta(c, 'f' * 32, dict(meta, admin_tested=True, eligible=True))
    grouped = client.get('/admin/models').text
    assert '<optgroup label="Can be used (1)"><option value="clone:' + 'f' * 32 in grouped, 'a tested model that can be approved is under Can be used, as on Saved models'
    assert grouped.index('<optgroup label="Can be used') < grouped.index('<optgroup label="Not tested yet'), 'in the same order as Saved models'
    assert f'id="clone-{ident[:12]}"' not in plain and f'data-href="/admin/models?clone={ident}#train-model"' in plain, 'a window is built only when it is opened'
    form = {k: v for k, v in {**{f: str(getattr(TrainingSettings(hidden=48), f)) for f in ('learning_rate', 'hidden', 'layers', 'lookback', 'patience', 'max_epochs')}}.items()}
    test_too = client.post(f'/admin/models/{ident}/clone', data={'token': token, 'epochs': '1200', 'same_start': '1', 'then': 'train_test', **form, 'hidden': '64'}, follow_redirects=False)
    assert test_too.status_code == 303 and test_too.headers['location'] == '/admin/models#train-model'
    once = json.loads(open(processes[-1].args[0][-1].split('settings=', 1)[1]).read())
    assert once['settings']['hidden'] == 64 and once['seed'] == 8_123_456_789_012_345_678 and once['auto_test'] is True and once['from'] == ident
    assert once['settings']['train_for'] == 'month' and 'name="train_for"' in window and 'its own 12-month forecast' in window
    twelve = client.post(f'/admin/models/{ident}/clone', data={'token': token, 'epochs': '1200', 'then': 'train_test', **form, 'train_for': 'twelve'}, follow_redirects=False)
    assert twelve.status_code == 303 and json.loads(open(processes[-1].args[0][-1].split('settings=', 1)[1]).read())['settings']['train_for'] == 'twelve'
    assert client.post(f'/admin/models/{ident}/clone', data={'token': token, 'epochs': '1200', **form, 'train_for': 'forever'}).status_code == 422
    only = client.post(f'/admin/models/{ident}/clone', data={'token': token, 'epochs': '1200', 'then': 'train', **form}, follow_redirects=False)
    assert only.headers['location'] == '/admin/models#train-model'
    assert client.post(f'/admin/models/{"9" * 32}/clone', data={'token': token, 'epochs': '1200'}).status_code == 404
    assert client.post(f'/admin/models/{ident}/clone', data={'token': token, 'epochs': '5'}).status_code == 422


def test_train_new_model_uses_the_form_default_or_a_clone(repo, client, processes):
    import json
    token = sign_in(client)
    page = client.get('/admin/models').text
    assert 'title="Uses the settings above as they are now"' in page and 'Save and train' not in page and 'not saved)' not in page
    from_form = client.post('/admin/models/start', data={'token': token, 'from': 'current', 'from_form': '1', 'then': 'train', 'epochs': '1000', 'hidden': '40'}, follow_redirects=False)
    assert from_form.headers['location'] == '/admin/models#train-model'
    once = json.loads(open(processes[-1].args[0][-1].split('settings=', 1)[1]).read())
    assert once['settings']['hidden'] == 40 and once['auto_test'] is False and load_saved(repo)[0].hidden != 40, 'trains what is on the page without saving it'
    saved = client.post('/admin/models/start', data={'token': token, 'from': 'current', 'then': 'train_test'}, follow_redirects=False)
    assert saved.headers['location'] == '/admin/models#train-model'
    assert client.post('/admin/models/start', data={'token': token, 'from': 'default'}, follow_redirects=False).status_code == 303
    assert client.post('/admin/models/start', data={'token': token, 'from': 'clone:' + 'a' * 32}, follow_redirects=False).headers['location'].startswith('/admin/models?clone=aaaa')
    assert 'Train models with random settings' not in page and 'name="count"' not in page, 'random batches are gone'
    assert client.post('/admin/models/random-runs', data={'token': token, 'count': '3'}).status_code in (404, 405)
    assert client.post('/admin/models/start', data={'token': token, 'from': 'current', 'from_form': '1', 'epochs': '5'}).status_code == 422



def test_starting_weights_and_biases_can_be_set_for_all_by_node_or_each(repo, client, processes):
    import json
    from marketmirror.forecasting.training_settings import settings_from_form
    from marketmirror.admin.pages import start_values
    from marketmirror.forecasting import five_series as fs
    token = sign_in(client)
    page = client.get('/admin/models').text
    assert '>Starting weights</button>' in page and '>Starting biases</button>' in page and 'name="weight_mode" value="random" checked' in page
    assert 'Hidden unit 1' in page and 'Output: home value' in page and 'name="bias_node_0"' in page
    base = {'epochs': '1000', 'hidden': '8', 'layers': '1', 'lookback': '12'}
    nodes = {f'weight_node_{i}': str(i / 100) for i in range(13)}
    settings, _ = settings_from_form({**base, 'weight_mode': 'set', 'weight_scope': 'node', **nodes, 'bias_mode': 'set', 'bias_scope': 'all', 'bias_value': '0.02'})
    assert json.loads(settings.weight_nodes)[12] == .12
    start_values.check(settings, 5)
    values = fs.initial_values(5, settings, 3)
    assert values['weight']['lstm.weight_hh_l0'][9] == [0.01] * 8 and values['weight']['head.weight'][4] == [0.12] * 8 and values['bias']['head.bias'] == [0.02] * 5
    too_few, _ = settings_from_form({**base, 'weight_mode': 'set', 'weight_scope': 'node', 'weight_nodes': '[0.1, 0.2]'})
    import pytest
    with pytest.raises(ValueError, match='need 13 values'):
        start_values.check(too_few, 5)
    each, _ = settings_from_form({**base, 'weight_mode': 'set', 'weight_scope': 'each', 'weight_each': json.dumps(values['weight'])})
    assert fs.initial_values(5, each, 99)['weight'] == values['weight'], 'each value by hand: the seed no longer matters'
    wrong, _ = settings_from_form({**base, 'weight_mode': 'set', 'weight_scope': 'each', 'weight_each': json.dumps({'head.weight': [[0.1]]})})
    with pytest.raises(ValueError, match='no values for lstm.weight_ih_l0'):
        start_values.check(wrong, 5)
    short = dict(values['weight'], **{'head.weight': [[0.1]]})
    misshaped, _ = settings_from_form({**base, 'weight_mode': 'set', 'weight_scope': 'each', 'weight_each': json.dumps(short)})
    with pytest.raises(ValueError, match=r'head.weight needs \(5, 8\) values'):
        start_values.check(misshaped, 5)
    refused = client.post('/admin/models/start', data={'token': token, 'from': 'current', 'from_form': '1', **base, 'weight_mode': 'set', 'weight_scope': 'node', 'weight_nodes': '[1]'})
    assert refused.status_code == 422 and 'need 13 values' in refused.text
    saved = client.post('/admin/models/settings', data={'token': token, 'then': 'save', **base, 'bias_mode': 'set', 'bias_scope': 'all', 'bias_value': '0.03'}, follow_redirects=False)
    assert saved.status_code == 303 and load_saved(repo)[0].bias_mode == 'set' and load_saved(repo)[0].bias_value == .03
    assert client.post('/admin/models/settings', data={'token': token, 'then': 'save', **base, 'weight_mode': 'set', 'weight_scope': 'node', 'weight_nodes': '[1]'}).status_code == 422
    with pytest.raises(ValueError):
        settings_from_form({**base, 'weight_mode': 'sometimes'})



def test_the_train_show_list_has_saved_models_and_a_saved_one_can_be_watched(repo, client, processes):
    from marketmirror.admin.pages.training import _saved_options
    assert _saved_options(type('R', (), {'models': lambda self: []})()) == ''
    sign_in(client)
    page = client.get('/admin/models').text
    assert '<select id="labJobPick" data-job-select hidden aria-hidden="true" tabindex="-1"><option value="">Last training</option>' in page
    assert 'data-job-name' in page and 'data-job-step' not in page and '>Show</label>' not in page, 'the arrows under the header move through the list'
    assert 'showing the last one' not in page and '<p class="note">Train uses' not in page


def test_model_page_refusals_held_revisions_and_odd_models(repo, client, processes, monkeypatch):
    from marketmirror.operations import pipeline
    from marketmirror.forecasting import training_settings, five_series
    from marketmirror.forecasting.artifact_paths import model_path
    import marketmirror.core.config as config
    monkeypatch.setattr(config, 'ROOT', repo_root := __import__('pathlib').Path(__import__('tempfile').mkdtemp()))
    token = sign_in(client)
    ident, old, odd = 'a1' * 16, 'b2' * 16, 'c3' * 16
    trained(repo, ident, hidden=16)
    from marketmirror.database import model_store
    with repo.engine.begin() as c:
        model_store.add(c, old, 'candidate', f'runtime/models/{old}/weights.pt', {'protocol': 'legacy'})
        model_store.add(c, odd, 'candidate', f'runtime/models/{odd}/weights.pt', {'protocol': 'five-v1', 'epochs': 1000,
                        'features': ['home', 'rent', 'stock', 'home_lower', 'home_upper', 'not_a_series'],
                        'training_summary': {'settings': {'hidden': 16}, 'seed': 'abc'}})
    # A test summary without an error is not a problem; an old model says to train a new one.
    summary = model_path(repo_root, f'runtime/models/{ident}/weights.pt').parent
    summary.mkdir(parents=True, exist_ok=True)
    (summary / 'TestingSummary.txt').write_text('Testing summary\n{"tested_at": "2099"}', encoding='utf8')
    listing = client.get('/admin/testing').text
    assert 'Old format: train a new model' in listing
    # A seed that cannot rebuild the start values shows no exact values.
    real_values = five_series.initial_values
    monkeypatch.setattr(five_series, 'initial_values', lambda f, s, seed=None: (_ for _ in ()).throw(RuntimeError('too big')) if seed == 5 else real_values(f, s, seed))
    trained_seed = 'd4' * 16
    from dataclasses import asdict
    from marketmirror.forecasting.training_settings import TrainingSettings
    with repo.engine.begin() as c:
        model_store.add(c, trained_seed, 'candidate', f'runtime/models/{trained_seed}/weights.pt',
                        {'protocol': 'five-v1', 'epochs': 1000, 'features': ['home', 'rent', 'stock', 'home_lower', 'home_upper'],
                         'training_summary': {'settings': asdict(TrainingSettings(hidden=16)), 'seed': 5}})
    window = client.get(f'/admin/models?clone={trained_seed}').text
    assert 'show the values this model started from' not in window
    # A copy whose inputs this site does not have is refused.
    assert 'inputs this site does not have' in client.post('/admin/models/clone', data={'token': token, 'version': odd}).text
    # Wrong starting values are refused before anything starts.
    form = {'token': token, 'epochs': '1200', 'hidden': '16', 'weight_mode': 'set', 'weight_scope': 'node', 'weight_nodes': '[1]'}
    assert client.post(f'/admin/models/{ident}/clone', data=form).status_code == 422
    # A preset the checks refuse.
    monkeypatch.setattr(training_settings, 'settings_from_form', lambda values: (_ for _ in ()).throw(ValueError('Too big for this server')))
    assert client.post('/admin/models/settings/preset', data={'token': token, 'preset': 'default'}).status_code == 422
    monkeypatch.undo()
    # Held revisions stop every way of starting.
    monkeypatch.setattr(pipeline, 'held_message', lambda repo: '2 data revisions are held for review.')
    started = len(processes)
    assert client.post('/admin/models/start', data={'token': token, 'from': 'current'}).status_code == 409
    assert client.post(f'/admin/models/{ident}/clone', data={'token': token, 'epochs': '1200', 'hidden': '16'}).status_code == 409
    assert len(processes) == started


def test_clone_and_training_forms_send_only_changed_starting_values(repo, client, processes, monkeypatch):
    """A Clone window shows thousands of starting values; only the changed boxes are sent, so the form stays far below the size limit."""
    import json
    import pytest
    from dataclasses import asdict
    from marketmirror.database import model_store
    from marketmirror.forecasting.training_settings import TrainingSettings
    from marketmirror.forecasting import five_series as fs
    from marketmirror.admin.pages import start_values
    token = sign_in(client)
    jobs = client.app.state.admin.root / 'runtime' / 'jobs'

    def last_job():
        # Jobs may wait in the queue, so the newest settings file is read rather than the newest started process.
        newest = max(jobs.glob('settings-*.json'), key=lambda p: p.stat().st_mtime_ns)
        return json.loads(newest.read_text(encoding='utf-8'))['settings']
    ident = 'c1' * 16
    seed = 4_242
    meta = {'protocol': 'five-v1', 'epochs': 1200, 'features': ['home', 'rent', 'stock', 'home_lower', 'home_upper'],
            'training_summary': {'settings': asdict(TrainingSettings(hidden=8)), 'seed': seed}}
    with repo.engine.begin() as c:
        model_store.add(c, ident, 'candidate', f'runtime/models/{ident}/weights.pt', meta)
    shown = fs.initial_values(5, TrainingSettings(hidden=8), seed)
    form = {'token': token, 'epochs': '1200', 'hidden': '8', 'layers': '1', 'lookback': '12', 'same_start': '1', 'then': 'train',
            'weight_mode': 'set', 'weight_scope': 'each', 'weight_each': '', 'weight_changes': json.dumps({'lstm.weight_ih_l0': [[1, 0.5]]}),
            'bias_mode': 'set', 'bias_scope': 'each', 'bias_each': '', 'bias_changes': json.dumps({'head.bias': [[4, -0.25]]})}
    assert len('&'.join(f'{k}={v}' for k, v in form.items())) < 8192
    sent = client.post(f'/admin/models/{ident}/clone', data=form, follow_redirects=False)
    assert sent.status_code == 303
    used = last_job()
    weights, biases = json.loads(used['weight_each']), json.loads(used['bias_each'])
    assert weights['lstm.weight_ih_l0'][0][1] == 0.5 and weights['lstm.weight_ih_l0'][0][0] == shown['weight']['lstm.weight_ih_l0'][0][0]
    assert weights['head.weight'] == shown['weight']['head.weight'] and biases['head.bias'][4] == -0.25 and biases['head.bias'][:4] == shown['bias']['head.bias'][:4]
    # A changed network size: the shown boxes no longer fit, so the new network starts from fresh values (the changes cannot apply).
    resized = client.post(f'/admin/models/{ident}/clone', data={**form, 'hidden': '16'}, follow_redirects=False)
    assert resized.status_code == 303
    grown = json.loads(last_job()['weight_each'])
    assert len(grown['lstm.weight_ih_l0']) == 64 and len(grown['head.weight'][0]) == 16, 'four gates of 16 hidden units'
    # A model with no saved seed, and a seed that cannot rebuild its values: the window showed seed 1's values, so those are used.
    plain = 'c2' * 16
    with repo.engine.begin() as c:
        model_store.add(c, plain, 'candidate', f'runtime/models/{plain}/weights.pt', {**meta, 'training_summary': {'settings': asdict(TrainingSettings(hidden=8))}})
    assert client.post(f'/admin/models/{plain}/clone', data={**form, 'weight_changes': ''}, follow_redirects=False).status_code == 303
    first = json.loads(last_job()['weight_each'])
    assert first == fs.initial_values(5, TrainingSettings(hidden=8), 1)['weight']
    real = fs.initial_values
    monkeypatch.setattr(fs, 'initial_values', lambda f, s, seed=None: (_ for _ in ()).throw(RuntimeError('too big')) if seed == 4_242 else real(f, s, seed))
    assert client.post(f'/admin/models/{ident}/clone', data={**form, 'weight_changes': '', 'same_start': ''}, follow_redirects=False).status_code == 303
    assert json.loads(last_job()['weight_each']) == first
    monkeypatch.undo()
    # Many changed boxes still fit a signed-in form; a form past the web server's cap is refused with a plain reason.
    many = json.dumps({'lstm.weight_ih_l0': [[i, 0.12345] for i in range(160)]})
    assert client.post(f'/admin/models/{ident}/clone', data={**form, 'weight_changes': many}, follow_redirects=False).status_code == 303
    huge = client.post(f'/admin/models/{ident}/clone', data={**form, 'weight_changes': 'x' * 61_000})
    assert huge.status_code == 400 and 'change fewer at a time' in huge.text
    bad = client.post(f'/admin/models/{ident}/clone', data={**form, 'weight_changes': '{broken'})
    assert bad.status_code == 422 and 'could not be read' in bad.text
    # The Training form: nothing changed sends nothing, and the saved values are rebuilt from the saved settings.
    saved = client.post('/admin/models/settings', data={'token': token, 'epochs': '1000', 'hidden': '8', 'layers': '1', 'lookback': '12',
                                                         'weight_mode': 'set', 'weight_scope': 'each', 'weight_each': '', 'weight_changes': ''}, follow_redirects=False)
    assert saved.status_code == 303, 'a different size from the saved settings starts from fresh values'
    assert client.post('/admin/models/settings', data={'token': token, 'epochs': '1000', 'weight_mode': 'set', 'weight_scope': 'each', 'weight_changes': '[1'}).status_code == 422
    # The rebuild itself: positions beyond a table or for unknown parts are ignored, and other choices are left alone.
    base = {'weight': {'a': [[1.0, 2.0], [3.0, 4.0]], 'b': [5.0, 6.0], 'empty': []}, 'bias': {'c': [7.0]}}
    data = {'weight_mode': 'set', 'weight_scope': 'each', 'weight_changes': json.dumps({'a': [[3, 9], [99, 1]], 'b': [[1, 8], [5, 1]], 'nope': [[0, 1]], 'empty': [[0, 1]]}),
            'bias_mode': 'random'}
    out = start_values.expand(data, lambda: base)
    assert json.loads(out['weight_each']) == {'a': [[1.0, 2.0], [3.0, 9.0]], 'b': [5.0, 8.0], 'empty': []} and 'bias_each' not in out
    kept = start_values.expand({'weight_mode': 'set', 'weight_scope': 'each', 'weight_each': '{"x": [1]}'}, lambda: pytest.fail('not needed'))
    assert kept['weight_each'] == '{"x": [1]}', 'values sent in full (older pages) are used as they are'
    with pytest.raises(ValueError):
        start_values.expand({'bias_mode': 'set', 'bias_scope': 'each', 'bias_changes': '{"c": [[0]]}'}, lambda: base)


def test_most_epochs_is_never_below_the_fewest():
    """The "0 = stop at the fewest" choice is gone: Most epochs left empty, 0 or below the fewest becomes the fewest."""
    from marketmirror.admin.pages.models import most_fixed, fewest_checked, training_fields, most_shown
    assert most_fixed({'epochs': '1500', 'max_epochs': '0'})['max_epochs'] == '1500'
    assert most_fixed({'epochs': '1500', 'max_epochs': ''})['max_epochs'] == '1500'
    assert most_fixed({'epochs': '1500', 'max_epochs': '900'})['max_epochs'] == '1500'
    assert most_fixed({'epochs': '1500', 'max_epochs': '4000'})['max_epochs'] == '4000'
    assert fewest_checked({'epochs': '1500', 'max_epochs': '0'})[0].max_epochs == 1500
    row = next(f for f in training_fields() if f[0] == 'max_epochs')
    assert row[1] == 'Most epochs per round (at least the fewest)' and row[2] == 1000 and '0 =' not in row[1]
    assert most_shown({'epochs': 2000, 'max_epochs': 0})['max_epochs'] == 2000


def test_the_job_bar_is_drawn_showing_while_a_job_runs(tmp_path):
    """The page does not drop down when its first progress check comes back: a running job's bar is already in the page."""
    from pathlib import Path
    from marketmirror.admin import ui
    root = Path(__file__).resolve().parents[2]
    row = {'username': 'admin', 'csrf': 'x', 'held': 0}
    old = ui.job_running
    try:
        ui.job_running = lambda: False
        assert 'id="jobBar" role="region" aria-label="Job progress" data-url="/admin/job" hidden>' in ui.page(root, 'T', '<p>x</p>', row).body.decode()
        ui.job_running = lambda: True
        assert 'id="jobBar" role="region" aria-label="Job progress" data-url="/admin/job">' in ui.page(root, 'T', '<p>x</p>', row).body.decode()
    finally:
        ui.job_running = old


def test_a_large_network_does_not_put_every_starting_weight_on_the_page():
    from marketmirror.admin.pages import start_values
    from marketmirror.forecasting.training_settings import TrainingSettings
    big = TrainingSettings(hidden=200, layers=8, lookback=35)
    weights, biases = start_values.counts(big, 13)
    assert weights > start_values.EACH_LIMIT and biases == 8 * 8 * 200 + 5
    html = start_values.editor(big, 13, 'train')
    assert len(html) < 200_000 and 'data-each-values' not in html and 'value="each"' not in html and f'{weights:,} weights' in html
    small = start_values.editor(TrainingSettings(hidden=8), 13, 'train')
    assert 'data-each-values' in small and 'value="each"' in small


def test_the_train_page_is_tidy_file_first_short_labels_more_presets_and_buttons_that_follow(client):
    from tests.admin.test_admin_pages import sign_in
    token = sign_in(client)
    custom = client.get('/admin/models').text
    assert 'Now: your own settings (Custom)' in custom and '<summary>Adjust settings (custom)</summary>' in custom, 'saved settings that match no preset open Adjust settings'
    assert '<select name="preset" data-preset-pick disabled>' in custom and 'data-preset-use disabled' in custom
    assert client.post('/admin/models/settings/preset', data={'token': token, 'kind': 'custom'}, follow_redirects=False).status_code == 303, 'Custom keeps the settings as they are'
    client.post('/admin/models/settings/preset', data={'token': token, 'kind': 'size', 'preset': 'default'}, follow_redirects=False)
    page = client.get('/admin/models').text
    one = page[page.index('1. Settings'):page.index('2. Train new model and watch')]
    assert one.index('<details class="review settings-section"><summary>Settings file</summary>') < one.index('Use preset') < one.index('<summary>Adjust settings') < one.index('Fewest epochs') < one.index('Save settings')
    assert '<details class="review settings-section adjust-box"><summary>Adjust settings</summary>' in one, 'the default settings match a preset, so Adjust settings starts folded'
    kinds = re.findall(r'<option value="([a-z]+)"[^>]*>([^<]+)</option>', one[one.index('data-preset-kind'):one.index('data-preset-pick')])
    assert kinds == [('size', 'Size'), ('speed', 'Speed'), ('depth', 'Depth and memory'), ('custom', 'Custom')] or [k for k, _ in kinds] == ['size', 'speed', 'depth', 'custom'], kinds
    assert 'Now: Default (Size)' in one, 'the chosen preset and its kind are shown'
    for short in ('Fewest epochs', 'Most epochs', 'Learning rate', 'Hidden units', 'LSTM layers', 'History months', 'Averaged passes', 'After retraining', 'Optimizer constants'):
        assert f'<span class="field-label">{short}</span>' in one, short
    assert 'Consecutive passes averaged to choose the best model' in one, 'the full wording moved behind the info button'
    assert one.index('Averaged passes') < one.index('After retraining') < one.index('Advanced settings'), 'After retraining sits next to Averaged passes'
    assert 'class="settings-actions sticky-actions"' in one and 'href="#train-model">Use these settings' in one and 'data-land="train-model"' in one
    labels = re.findall(r'<option value="([a-z_]+)" data-group="[a-z]+"[^>]*>([^<]+)</option>', one[one.index('name="preset"'):one.index('Use preset')])
    assert len(labels) == 9 and all(len(label.split()) <= 3 for _, label in labels), labels
    two = page[page.index('2. Train new model and watch'):]
    status = two[two.index('class="lab-status"'):two.index('</header>')]
    assert 'data-job-name' in status and 'class="review lab-memory"' in status and status.index('labPill') < status.index('lab-memory'), 'memory sits right of the status'
    start = two[two.index('class="start-row"'):two.index('class="lab-meters"')]
    assert start.index('How training starts') < start.index('data-hold="pause_train"'), 'pause, continue and stop follow the info button'


def test_a_loaded_settings_file_offers_adjust_or_go_to_training(client):
    import io, json
    from tests.admin.test_admin_pages import sign_in
    token = sign_in(client)
    recipe = client.get('/admin/models/settings.json').json()
    r = client.post('/admin/models/settings/import', data={'token': token}, files={'file': ('s.json', io.BytesIO(json.dumps(recipe).encode()), 'application/json')}, follow_redirects=False)
    assert r.status_code == 303 and r.headers['location'] == '/admin/models?loaded=1#train'
    page = client.get('/admin/models?loaded=1').text
    assert 'Settings loaded from the file.' in page and 'href="#settings-form">Adjust settings' in page and 'href="#train-model">Go to training' in page and 'id="settings-form"' in page
    assert 'Settings loaded from the file.' not in client.get('/admin/models').text


def test_the_model_in_use_can_be_checked_from_saved_models(client, repo, processes, monkeypatch, tmp_path):
    import json
    from tests.admin.test_admin_pages import model
    from marketmirror.forecasting import five_series as fs
    token = sign_in(client)
    live = 'e' * 32
    model(repo, live, 'approved')
    page = client.get('/admin/model-library').text
    in_use = page[page.index('In use now'):page.index('Can be used')]
    assert 'Check with today' in in_use and 'btn btn-secondary small' in in_use and 'Last check' not in in_use
    assert 'Check with today' not in client.get('/admin/testing').text, 'no big button on Test'
    assert client.post('/admin/models/check', data={'token': token, 'version': live}, follow_redirects=False).status_code == 303
    assert processes[-1].args[0][-2:] == ['check', live], 'the check runs as its own job and never as a candidate test'
    assert client.post('/admin/models/check', data={'token': token, 'version': 'z' * 32}).status_code == 422
    monkeypatch.setattr(fs, 'ROOT', tmp_path)
    (tmp_path / 'runtime' / 'checks').mkdir(parents=True)
    (tmp_path / 'runtime' / 'checks' / f'{live}.json').write_text(json.dumps({
        'checked_at': '2026-12-31T21:00:00+00:00', 'eligible': False,
        'methods': {'home': {'method': 'none'}, 'stock': {'method': 'lstm'}},
        'downturn_evaluation': {'series': {'home': {'lstm': 34.8, 'statistical': 5.1}}},
        'past_periods': {'periods': [{'series': {'home': {'lstm_better': True}}}, {'series': {'home': {'lstm_better': False}}}]}}))
    page = client.get('/admin/model-library').text
    assert 'Last check' in page and 'Would not pass with today' in page and 'nothing about it was changed' in page and '34.8% vs baseline 5.1%' in page and '1 of 2' in page
    assert repo.models()[0]['metadata_json']['methods']['home']['method'] == 'lstm', 'the approved model keeps the methods it was approved with'


def test_a_model_replaced_in_the_last_90_days_is_kept(client, repo):
    from datetime import datetime, timedelta
    from sqlalchemy import insert, update
    from tests.admin.test_admin_pages import model
    from marketmirror.database.design import version_decisions
    from marketmirror.forecasting import model_files as mf
    sign_in(client)
    model(repo, 'a' * 32, 'approved')
    for ident in ('b' * 32, 'c' * 32, 'd' * 32):
        model(repo, ident, 'retired', trained_at=f'2026-0{"bcd".index(ident[0]) + 1}-01T00:00:00')
    with repo.engine.begin() as c:
        c.execute(update(version_decisions).values(decided_at=datetime.utcnow() - timedelta(days=200)))
        c.execute(insert(version_decisions), [dict(version_id='b' * 32, decision='retired', decided_at=datetime.utcnow() - timedelta(days=10))])
    recent = mf.replaced_recently(repo)
    assert recent == {'b' * 32}, 'replaced 10 days ago: kept; 200 days ago: may go'
    import pytest
    with pytest.raises(ValueError, match='90 days'):
        mf.delete_many(repo, ['b' * 32])
    assert 'd' * 32 in mf.protected(repo.models()), 'the newest replaced model is the previous approved one and is always kept'
    assert mf.delete_many(repo, ['c' * 32]) == ['c' * 32]


def test_untested_models_can_be_tested_together_from_their_checkboxes(client, repo, processes):
    from tests.admin.test_admin_pages import model
    token = sign_in(client)
    first, second, tested = 'a' * 32, 'b' * 32, 'c' * 32
    for ident in (first, second):
        model(repo, ident, 'candidate', methods={})
    model(repo, tested, 'candidate')
    page = client.get('/admin/model-library').text
    section = page[page.index('id="section-untested"'):]
    section = section[:section.index('</details>')]
    assert 'formaction="/admin/models/test-many" data-pick-needs data-no-confirm disabled>Test selected</button>' in section
    assert section.index('Test selected') < section.index('Delete selected'), 'the safe button comes first'
    assert 'test-many' not in page[page.index('id="section-failed"'):] if 'id="section-failed"' in page else True
    before = len(processes)
    done = client.post('/admin/models/test-many', data={'token': token, f'pick_{first}': '1', f'pick_{second}': '1', 'confirm_delete': '1'}, follow_redirects=False)
    assert done.status_code == 303 and done.headers['location'].endswith('#section-untested')
    started = [p.args[0][-2:] for p in processes[before:]]
    assert started == [['test', first], ['test', second]], 'one test job per ticked model'
    assert {m['id'] for m in repo.models()} == {first, second, tested}, 'the delete fields riding along on the same form never delete anything'
    assert client.post('/admin/models/test-many', data={'token': token}).status_code == 422
    assert client.post('/admin/models/test-many', data={'token': token, 'pick_' + 'd' * 32: '1'}).status_code == 404
    assert client.post('/admin/models/test-many', data={f'pick_{first}': '1'}).status_code == 403


def test_a_model_whose_files_are_gone_says_so_and_shows_its_last_saved_test(client, repo, monkeypatch, tmp_path):
    import json
    from tests.admin.test_admin_pages import model
    from marketmirror.core import config
    sign_in(client)
    lost = '6710cf64' + 'f' * 24
    model(repo, lost, 'approved')
    repo.candidate  # the record stays; its files were never written in this test
    page = client.get(f'/admin/models/{lost}').text
    assert 'Files missing' in page and 'files are missing from the server' in page and 'public site keeps using them' in page and 'No saved test record' in page
    folder = config.ROOT / 'runtime' / 'audit'
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f'{lost}-2026-12-28T211848.301511+0000-v2.json').write_text(json.dumps({
        'split': {'fit': ['2003-03', '2021-10'], 'validation': ['2021-11', '2023-10'], 'holdout': ['2023-11', '2025-10']},
        'forecasts': {'home': {'name': 'Home values (middle)', 'unit': '%', 'stored_lstm': 2.345, 'stored_baseline': 3.1, 'limit': 5.0, 'stored_method': 'lstm',
                               'downturn_lstm': 7.9, 'downturn_baseline': 4.2, 'periods': {'beaten': 1, 'tested': 4}},
                      'stock': {'name': 'Stock returns', 'unit': 'points', 'stored_lstm': 3.0, 'stored_baseline': 2.5, 'limit': 4.0, 'stored_method': 'statistical'}}}))
    (folder / f'{lost}-2026-12-01T000000.000000+0000-v2.json').write_text('not json')
    page = client.get(f'/admin/models/{lost}').text
    assert 'Files missing: last saved test record' in page and '2026-12-28T21:18:48' in page and 'Learned through 2021-10' in page and 'tested 2023-11 to 2025-10' in page
    assert '2.35%' in page and '7.90% vs 4.20%' in page and '1 of 4' in page and '3.00</td>' in page and 'Baseline' in page
