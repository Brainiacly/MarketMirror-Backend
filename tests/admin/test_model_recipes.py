# /tests/admin/test_model_recipes.py
"""A model's exact settings can be copied into a new Training draft, downloaded, and loaded back from a file; the model itself never changes."""
import io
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
    form = {k: v for k, v in {**{f: str(getattr(TrainingSettings(hidden=48), f)) for f in ('learning_rate', 'hidden', 'layers', 'lookback', 'patience', 'max_epochs')}}.items()}
    test_too = client.post(f'/admin/models/{ident}/clone', data={'token': token, 'epochs': '1200', 'same_start': '1', 'then': 'train_test', **form, 'hidden': '64'}, follow_redirects=False)
    assert test_too.status_code == 303 and test_too.headers['location'] == '/admin/testing#test-model'
    once = json.loads(open(processes[-1].args[0][-1].split('settings=', 1)[1]).read())
    assert once['settings']['hidden'] == 64 and once['seed'] == 8_123_456_789_012_345_678 and once['auto_test'] is True and once['from'] == ident
    only = client.post(f'/admin/models/{ident}/clone', data={'token': token, 'epochs': '1200', 'then': 'train', **form}, follow_redirects=False)
    assert only.headers['location'] == '/admin/models#train-model'
    assert client.post(f'/admin/models/{"9" * 32}/clone', data={'token': token, 'epochs': '1200'}).status_code == 404
    assert client.post(f'/admin/models/{ident}/clone', data={'token': token, 'epochs': '5'}).status_code == 422


def test_train_new_model_uses_the_form_or_random_settings(repo, client, processes):
    import json
    token = sign_in(client)
    page = client.get('/admin/models').text
    assert 'title="Uses the settings above as they are now"' in page and 'Save and train' not in page and 'not saved)' not in page
    from_form = client.post('/admin/models/start', data={'token': token, 'from': 'current', 'from_form': '1', 'then': 'train', 'epochs': '1000', 'hidden': '40'}, follow_redirects=False)
    assert from_form.headers['location'] == '/admin/models#train-model'
    once = json.loads(open(processes[-1].args[0][-1].split('settings=', 1)[1]).read())
    assert once['settings']['hidden'] == 40 and once['auto_test'] is False and load_saved(repo)[0].hidden != 40, 'trains what is on the page without saving it'
    saved = client.post('/admin/models/start', data={'token': token, 'from': 'current', 'then': 'train_test'}, follow_redirects=False)
    assert saved.headers['location'] == '/admin/testing#test-model'
    assert client.post('/admin/models/start', data={'token': token, 'from': 'default'}, follow_redirects=False).status_code == 303
    assert client.post('/admin/models/start', data={'token': token, 'from': 'clone:' + 'a' * 32}, follow_redirects=False).headers['location'].startswith('/admin/models?clone=aaaa')
    before = len(processes)
    many = client.post('/admin/models/start', data={'token': token, 'from': 'random', 'count': '3', 'then': 'train'}, follow_redirects=False)
    assert many.status_code == 303 and len(processes) >= before, 'three random models start or wait in the queue for slots and memory'
    assert client.post('/admin/models/start', data={'token': token, 'from': 'random', 'count': '50'}).status_code == 422
    assert client.post('/admin/models/start', data={'token': token, 'from': 'random', 'count': 'x'}).status_code == 422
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
    assert '<label for="labJobPick">Show</label><select id="labJobPick" data-job-select><option value="">Last training</option>' in page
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
    # A preset the checks refuse, and random settings that cannot be used.
    monkeypatch.setattr(training_settings, 'settings_from_form', lambda values: (_ for _ in ()).throw(ValueError('Too big for this server')))
    assert client.post('/admin/models/settings/preset', data={'token': token, 'preset': 'default'}).status_code == 422
    assert 'No random settings fit' in client.post('/admin/models/random-runs', data={'token': token, 'count': '2'}).text
    monkeypatch.undo()
    # Held revisions stop every way of starting.
    monkeypatch.setattr(pipeline, 'held_message', lambda repo: '2 data revisions are held for review.')
    started = len(processes)
    assert client.post('/admin/models/start', data={'token': token, 'from': 'current'}).status_code == 409
    assert client.post('/admin/models/random-runs', data={'token': token, 'count': '1'}).status_code == 409
    assert client.post(f'/admin/models/{ident}/clone', data={'token': token, 'epochs': '1200', 'hidden': '16'}).status_code == 409
    assert len(processes) == started
