# /tests/test_page_calculations.py
from page_fixture import exported,check_page,page_repo,page_client,browser_sites,browser_page,responsive
import pytest

def test_formulas_api_and_static_page(page_client):
    r=page_client.get('/api/public/formulas');assert r.status_code==200;assert any(f['name']=='Portfolio growth' for f in r.json()['formulas'])

@pytest.mark.browser
@pytest.mark.parametrize('engine',['chromium','firefox','webkit'])
def test_browser_calculations(browser_sites,engine):
    with browser_page(engine) as page:
        page.goto(browser_sites[0]+'calculations.html');page.get_by_text('Calculation guide loaded.',exact=True).wait_for();assert page.get_by_text('Portfolio growth',exact=True).is_visible();responsive(page)


def test_public_calculations_markup(exported):
    check_page(exported,'calculations.html')
