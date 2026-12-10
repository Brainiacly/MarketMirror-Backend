# /tests/test_page_help.py
from page_fixture import exported,check_page,page_repo,page_client,browser_sites,browser_page,responsive
import pytest

def test_help_static_page(exported,page_client):
    check_page(exported,'help.html');assert 'Why we built Market Mirror' in (exported/'help.html').read_text();assert 'years and months' in (exported/'help.html').read_text()

@pytest.mark.browser
@pytest.mark.parametrize('engine',['chromium','firefox','webkit'])
def test_browser_help(browser_sites,engine):
    with browser_page(engine) as page:
        page.goto(browser_sites[0]+'help.html');assert page.get_by_role('heading',name='How can we help?').is_visible();responsive(page);page.locator('header a[href="index.html#compare"]').click();assert page.get_by_role('heading',level=1).inner_text()=='Buy a home or rent and invest?'
