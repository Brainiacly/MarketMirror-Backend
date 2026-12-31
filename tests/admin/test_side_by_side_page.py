# /tests/admin/test_side_by_side_page.py
# The Side by side page: it needs a tested model, starts one queued job against the chosen model, and shows the saved comparison.
import json
from tests.admin.test_admin_pages import repo, processes, client, sign_in, model  # noqa: F401


def saved(root):
    path = root / 'runtime' / 'hybrid'
    path.mkdir(parents=True, exist_ok=True)
    row = {'name': 'Home values (middle)', 'hybrid': 2.1, 'baseline': 4.0, 'current': 3.1, 'current_baseline': 4.0, 'limit': 5.0, 'origins': 13,
           'hybrid_passed': True, 'current_passed': True, 'unit': '%', 'weights': [1.0] * 12, 'range': {'inside': 12, 'checked': 13, 'share': 12 / 13, 'target': .9}}
    stock = dict(row, name='Stock returns', unit='points', hybrid=4.4, current=None, hybrid_passed=False, current_passed=False, range={'share': None})
    result = {'made_at': '2026-12-31T05:00:00+00:00', 'reference': 'a' * 32, 'reference_name': 'Model aaaaaaaa', 'seeds': [1000], 'neighbors_used': 40,
              'notes': ['The BLS rent indexes are not downloaded yet <check>'], 'settings': {'copies': 5},
              'periods': [{'name': 'Newest held-out months 2024-11 to 2026-10', 'kind': 'holdout', 'series': {'home': row, 'stock': stock},
                           'neighbors': ['Los Angeles (0.91)']}],
              'summary': {'home': {'name': 'Home values (middle)', 'periods': 1, 'hybrid_passed': 1, 'current_passed': 1, 'hybrid_mean': 2.1, 'current_mean': 3.1},
                          'stock': {'name': 'Stock returns', 'periods': 1, 'hybrid_passed': 0, 'current_passed': 0, 'hybrid_mean': 4.4, 'current_mean': None}}}
    (path / 'latest.json').write_text(json.dumps(result))


def test_side_by_side_needs_a_tested_model_then_runs_and_shows_the_comparison(repo, client, processes):
    token = sign_in(client)
    page = client.get('/admin/side-by-side').text
    assert 'Side by side' in page and 'No tested model yet' in page and 'href="/admin/side-by-side"' in page
    model(repo, 'a' * 32, 'approved', admin_tested=True)
    model(repo, 'b' * 32, 'candidate')
    page = client.get('/admin/side-by-side').text
    assert 'Run side-by-side test' in page and f'value="{"a" * 32}" selected' in page and 'b' * 32 not in page and 'No results yet' in page
    assert client.post('/admin/side-by-side/run', data={'token': token, 'version': 'b' * 32}).status_code == 422
    assert client.post('/admin/side-by-side/run', data={'token': token, 'version': 'nope'}).status_code == 422
    r = client.post('/admin/side-by-side/run', data={'token': token, 'version': 'a' * 32}, follow_redirects=False)
    assert r.status_code == 303 and r.headers['location'] == '/admin/side-by-side#run'
    assert any(list(p.args[0][-2:]) == ['side-by-side', 'a' * 32] for p in processes)
    saved(client.app.state.admin.root)
    page = client.get('/admin/side-by-side').text
    assert 'Summary' in page and '2.10%' in page and '3.10%' in page and 'Passes' in page and 'Fails' in page and '12 of 13 (92%; aim 90%)' in page
    assert 'Los Angeles (0.91)' in page and '&lt;check&gt;' in page and '<check>' not in page and '4.40 pts' in page
