# /tests/admin/test_page_items.py
"""Settings > Site layout: optional page parts can be hidden and reordered, required ones cannot, custom pictures are checked, served and can be
removed, and the original pictures are the fallback."""
import io
from test_admin_pages import repo, client, processes, sign_in
from marketmirror.web import page_items


def png(width=32, height=24, color=(20, 90, 160)):
    from PIL import Image
    out = io.BytesIO()
    Image.new('RGB', (width, height), color).save(out, 'PNG')
    return out.getvalue()


def test_sections_order_visibility_and_pictures(repo, client):
    token = sign_in(client)
    page = client.get('/admin/settings').text
    assert 'Sections, graphs and pictures' not in page and 'name="show_plain"' not in page, 'Site look shows only the look and the page-link switch'
    up = client.post('/admin/settings/images', data={'token': token, 'name': 'Sunset'}, files={'file': ('a.png', io.BytesIO(png()), 'image/png')}, follow_redirects=False)
    assert up.status_code == 303
    [picture] = page_items.images(repo)
    assert (picture['name'], picture['width'], picture['height'], picture['mime_type']) == ('Sunset', 32, 24, 'image/png')
    again = client.post('/admin/settings/images', data={'token': token, 'name': 'Same'}, files={'file': ('b.png', io.BytesIO(png()), 'image/png')}, follow_redirects=False)
    assert again.status_code == 303 and len(page_items.images(repo)) == 1
    fake = client.post('/admin/settings/images', data={'token': token, 'name': 'x'}, files={'file': ('x.png', io.BytesIO(b'<svg onload=alert(1)>'), 'image/png')})
    assert fake.status_code == 422 and 'not a picture' in fake.text
    form = {'token': token, 'page': 'home', 'order_points': '3', 'order_about': '1', 'order_image': '2', 'show_points': '1', 'show_image': '1',
            'image_image': str(picture['image_id'])}
    assert client.post('/admin/settings/items', data=form, follow_redirects=False).status_code == 303
    shown = client.get('/api/public/view').json()['items']['home']
    assert [x['item'] for x in shown] == ['about', 'image', 'points'] and [x['shown'] for x in shown] == [False, True, True]
    assert shown[1]["image"] == f"/api/public/view?image={picture['image_id']}"
    served = client.get(shown[1]['image'])
    assert served.status_code == 200 and served.headers['content-type'] == 'image/png' and served.content == png() and 'nosniff' in served.headers['x-content-type-options']
    results = {'token': token, 'page': 'results', **{f'order_{i}': str(n) for n, i in enumerate(['picture', 'compare', 'saved', 'plain', 'graphs'], 1)},
               'show_picture': '1', 'show_compare': '1', 'show_saved': '1'}
    assert client.post('/admin/settings/items', data=results, follow_redirects=False).status_code == 303
    assert {x['item']: x['shown'] for x in client.get('/api/public/view').json()['items']['results']} == {'picture': True, 'compare': True, 'saved': True, 'plain': False, 'graphs': True}
    client.post('/admin/settings/items', data=results | {'image_graphs': str(picture['image_id'])}, follow_redirects=False)
    assert all(x['image'] is None for x in client.get('/api/public/view').json()['items']['results'])
    assert client.post('/admin/settings/items', data={'token': token, 'page': 'nowhere'}).status_code == 422
    assert client.post('/admin/settings/images/delete', data={'token': token, 'id': str(picture['image_id'])}, follow_redirects=False).status_code == 303
    assert client.get('/api/public/view').json()['items']['home'][1]['image'] is None and client.get(shown[1]['image']).status_code == 404
    assert client.post('/admin/settings/items/reset', data={'token': token, 'page': 'home'}, follow_redirects=False).status_code == 303
    assert [x['item'] for x in client.get('/api/public/view').json()['items']['home']] == ['points', 'about', 'image']


def test_required_parts_cannot_be_hidden(repo):
    order = [x['item'] for x in page_items.load(repo, 'results')]
    try:
        page_items.save(repo, 'results', order, {'graphs'}, {})
    except ValueError as exc:
        assert 'always shown' in str(exc)
    else:
        raise AssertionError('Hiding the yearly graphs was allowed')
