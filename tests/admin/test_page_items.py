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
    site = page[page.index('id="tab-site"'):page.index('id="tab-calc"')]
    assert site.index('How the public site looks') < site.index('name="page_home"'), 'one Site look tab: the look and preview first, then pictures, logo and chart colors'
    no_alt = client.post('/admin/settings/images', data={'token': token, 'name': 'Sunset'}, files={'file': ('a.png', io.BytesIO(png()), 'image/png')})
    assert no_alt.status_code == 422 and 'alt text' in no_alt.text, 'FR-ADM-11: every picture needs alt text'
    up = client.post('/admin/settings/images', data={'token': token, 'name': 'Sunset', 'alt': 'A house at sunset'}, files={'file': ('a.png', io.BytesIO(png()), 'image/png')}, follow_redirects=False)
    assert up.status_code == 303
    [picture] = page_items.images(repo)
    assert (picture['name'], picture['width'], picture['height'], picture['mime_type']) == ('Sunset', 32, 24, 'image/png')
    again = client.post('/admin/settings/images', data={'token': token, 'name': 'Same', 'alt': 'Same picture'}, files={'file': ('b.png', io.BytesIO(png()), 'image/png')}, follow_redirects=False)
    assert again.status_code == 303 and len(page_items.images(repo)) == 1
    fake = client.post('/admin/settings/images', data={'token': token, 'name': 'x', 'alt': 'Not a picture'}, files={'file': ('x.png', io.BytesIO(b'<svg onload=alert(1)>'), 'image/png')})
    assert fake.status_code == 422 and 'not a picture' in fake.text
    form = {'token': token, 'page': 'home', 'order_points': '3', 'order_about': '1', 'order_image': '2', 'show_points': '1', 'show_image': '1',
            'image_image': str(picture['image_id'])}
    assert client.post('/admin/settings/items', data=form, follow_redirects=False).status_code == 303
    shown = client.get('/api/public/view').json()['items']['home']
    assert [x['item'] for x in shown] == ['about', 'image', 'points'] and [x['shown'] for x in shown] == [False, True, True]
    assert shown[1]["image"] == f"/api/public/view?image={picture['image_id']}" and shown[1]['alt'] == 'A house at sunset'
    served = client.get(shown[1]['image'])
    assert served.status_code == 200 and served.headers['content-type'] == 'image/png' and served.content == png() and 'nosniff' in served.headers['x-content-type-options']
    results = {'token': token, 'page': 'results', **{f'order_{i}': str(n) for n, i in enumerate(['picture', 'compare', 'saved', 'plain', 'graphs'], 1)},
               'show_picture': '1', 'show_compare': '1', 'show_saved': '1'}
    assert client.post('/admin/settings/items', data=results, follow_redirects=False).status_code == 303
    assert {x['item']: x['shown'] for x in client.get('/api/public/view').json()['items']['results']} == {'picture': True, 'compare': True, 'saved': True, 'plain': False, 'graphs': True}
    client.post('/admin/settings/items', data=results | {'image_graphs': str(picture['image_id'])}, follow_redirects=False)
    assert all(x['image'] is None for x in client.get('/api/public/view').json()['items']['results'])
    assert client.post('/admin/settings/items', data={'token': token, 'page': 'nowhere'}).status_code == 422
    in_use = client.post('/admin/settings/images/delete', data={'token': token, 'id': str(picture['image_id'])})
    assert in_use.status_code == 422 and 'in use' in in_use.text, 'a picture a page uses cannot be deleted'
    assert client.post('/admin/settings/pictures', data={'token': token, 'page_home': '', 'page_compare': '', 'page_signin': ''}, follow_redirects=False).status_code == 303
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


def gif():
    from PIL import Image
    out = io.BytesIO()
    Image.new('RGB', (20, 20), (200, 30, 30)).save(out, 'GIF')
    return out.getvalue()


def test_pictures_for_home_compare_and_sign_in_with_archive_and_restore(repo, client):
    """FR-ADM-11: choose saved or uploaded pictures (GIF included) for Home, Compare and sign-in; archive, restore or delete unused ones."""
    token = sign_in(client)
    page = client.get('/admin/settings').text
    assert '>Site look</button>' in page and 'name="page_compare"' in page and 'name="page_signin"' in page and 'House drawing (built-in)' in page
    assert 'image/gif' in page and 'cannot be deleted' in page
    assert client.post('/admin/settings/images', data={'token': token, 'name': 'Wave', 'alt': 'A waving flag'}, files={'file': ('w.gif', io.BytesIO(gif()), 'image/gif')},
                       follow_redirects=False).status_code == 303
    [picture] = page_items.images(repo)
    assert picture['mime_type'] == 'image/gif' and picture['alt_text'] == 'A waving flag' and picture['used'] == []
    ident = str(picture['image_id'])
    assert client.post('/admin/settings/pictures', data={'token': token, 'page_home': '', 'page_compare': ident, 'page_signin': ident}, follow_redirects=False).status_code == 303
    items = client.get('/api/public/view').json()['items']
    assert items['compare'][0]['image'] == f'/api/public/view?image={ident}' and items['signin'][0]['alt'] == 'A waving flag' and items['home'][-1]['image'] is None
    assert page_items.images(repo)[0]['used'] == ['Compare', 'Admin sign-in']
    blocked = client.post('/admin/settings/images/archive', data={'token': token, 'id': ident, 'on': '1'})
    assert blocked.status_code == 422 and 'in use' in blocked.text
    client.post('/admin/settings/pictures', data={'token': token, 'page_home': '', 'page_compare': '', 'page_signin': ''})
    assert client.post('/admin/settings/images/archive', data={'token': token, 'id': ident, 'on': '1'}, follow_redirects=False).status_code == 303
    assert page_items.images(repo, archived=False) == [] and 'Archived' in client.get('/admin/settings').text
    chosen = client.post('/admin/settings/pictures', data={'token': token, 'page_home': ident, 'page_compare': '', 'page_signin': ''})
    assert chosen.status_code == 422 and 'archived' in chosen.text, 'an archived picture cannot be chosen until it is restored'
    assert client.post('/admin/settings/images/archive', data={'token': token, 'id': ident, 'on': '0'}, follow_redirects=False).status_code == 303
    assert len(page_items.images(repo, archived=False)) == 1
    big = client.post('/admin/settings/images', data={'token': token, 'name': 'Big', 'alt': 'Too big'}, files={'file': ('b.png', io.BytesIO(b'\x89PNG\r\n\x1a\n' + b'0' * (5 * 1024 * 1024)), 'image/png')})
    assert big.status_code in (413, 422)


def test_optional_charts_and_chart_colors(repo, client):
    """FR-ADM-12: optional charts on or off (required ones stay on), and colors refused when they fail contrast or color-blind checks."""
    from marketmirror.web import chart_colors
    token = sign_in(client)
    page = client.get('/admin/settings').text
    assert 'name="show_plain"' in page and '(always shown)' in page and 'type="color" name="buy"' in page
    assert client.post('/admin/settings/charts', data={'token': token, 'show_compare': '1'}, follow_redirects=False).status_code == 303
    shown = {x['item']: x['shown'] for x in client.get('/api/public/view').json()['items']['results']}
    assert shown == {'picture': False, 'compare': True, 'saved': False, 'plain': False, 'graphs': True}, 'the required graphs stay on'
    light = client.post('/admin/settings/chart-colors', data={'token': token, 'buy': '#eeeeee', 'rent': '#14a77b'})
    assert light.status_code == 422 and 'too light' in light.text
    alike = client.post('/admin/settings/chart-colors', data={'token': token, 'buy': '#d62728', 'rent': '#2ca02c'})
    assert alike.status_code == 422 and 'look too alike' in alike.text
    assert client.post('/admin/settings/chart-colors', data={'token': token, 'buy': 'red', 'rent': '#14a77b'}).status_code == 422
    assert client.post('/admin/settings/chart-colors', data={'token': token, 'buy': '#1f3a93', 'rent': '#14a77b'}, follow_redirects=False).status_code == 303
    assert client.get('/api/public/view').json()['chart_colors'] == {'--chart-buy': '#1f3a93'}, 'only the changed color is sent'
    assert client.post('/admin/settings/chart-colors', data={'token': token, 'reset': '1'}, follow_redirects=False).status_code == 303
    assert client.get('/api/public/view').json()['chart_colors'] == {} and chart_colors.current(repo)['buy'] == '#2b7de9'
    assert chart_colors.problems({'buy': '#2b7de9', 'rent': '#14a77b'}) == [], 'the theme colors pass their own checks'


def test_startup_adds_the_new_picture_columns_to_an_older_database(tmp_path):
    """A database made before alt text and archiving gets both columns at startup, without a rebuild, and keeps its pictures."""
    from sqlalchemy import create_engine, inspect
    from marketmirror.database import design, upgrade
    from marketmirror.database.repository import Repository
    engine = create_engine(f'sqlite:///{tmp_path / "old.db"}')
    design.metadata.create_all(engine)
    with engine.begin() as c:
        c.exec_driver_sql('ALTER TABLE site_images DROP COLUMN alt_text')
        c.exec_driver_sql('ALTER TABLE site_images DROP COLUMN archived')
    assert 'Add alt_text to site_images' in upgrade.plan(engine) and not any('is missing' in line for line in upgrade.plan(engine))
    repo = Repository(engine)
    upgrade.upgrade(repo, backup=lambda: None)
    assert {'alt_text', 'archived'} <= {c['name'] for c in inspect(engine).get_columns('site_images')}
    assert not any(line.startswith('Add ') for line in upgrade.plan(engine))


def test_an_uploaded_logo_replaces_the_built_in_one_on_both_sites(repo, client):
    """Settings > Pictures and charts: the built-in logo is the default; an uploaded picture can be chosen instead and goes back with Built-in logo."""
    token = sign_in(client)
    page = client.get('/admin/settings').text
    assert 'name="page_logo"' in page and '>Built-in logo<' in page and 'Market Mirror logo (built-in)' in page and 'src="/static/brand.png"' in page
    assert page_items.logo(repo) is None and page_items.logo(object()) is None
    client.post('/admin/settings/images', data={'token': token, 'name': 'Our logo', 'alt': 'Team logo'}, files={'file': ('l.png', io.BytesIO(png(120, 40)), 'image/png')})
    ident = str(page_items.images(repo)[0]['image_id'])
    assert client.post('/admin/settings/pictures', data={'token': token, 'page_logo': ident, 'page_home': '', 'page_compare': '', 'page_signin': ''},
                       follow_redirects=False).status_code == 303
    assert client.get('/api/public/view').json()['items']['logo'] == [{'item': 'image', 'shown': True, 'image': f'/api/public/view?image={ident}', 'alt': 'Team logo'}]
    page = client.get('/admin/settings').text
    assert f'<img class="custom-logo" src="/api/public/view?image={ident}" alt="" height="40">' in page and '<img src="/static/brand.png" alt="" width="40" height="40">' not in page
    assert page_items.images(repo)[0]['used'] == ['Logo (every page)']
    client.post('/admin/settings/pictures', data={'token': token, 'page_logo': '', 'page_home': '', 'page_compare': '', 'page_signin': ''})
    assert page_items.logo(repo) is None and 'src="/static/brand.png"' in client.get('/admin/settings').text


def test_look_and_page_links_sit_on_one_line(repo, client):
    sign_in(client)
    page = client.get('/admin/settings').text
    assert '<div class="fields two look-row">' in page and '<p class="hint" id="siteNavHint">' in page and 'aria-describedby="siteNavHint"' in page
