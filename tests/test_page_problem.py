# /tests/test_page_problem.py
from page_fixture import exported,check_page,page_repo,page_client,browser_sites,browser_page,responsive
from sqlalchemy import select
from marketmirror.sql.schema import notifications
import pytest

def test_problem_api_and_static_page(page_client,page_repo):
    assert page_client.post('/api/problem',json={'category':'general','message':'Fixture report'}).status_code==201;assert page_client.post('/api/problem',json={'category':'general','message':''}).status_code==422;assert len(page_repo.rows(select(notifications)))==1

@pytest.mark.browser
@pytest.mark.parametrize('engine',['chromium','firefox','webkit'])
def test_browser_problem(browser_sites,engine):
    with browser_page(engine) as page:
        page.goto(browser_sites[0]+'problem.html');page.locator('textarea[name=message]').fill('Fixture-only issue');page.locator('#problem button').click();page.get_by_text('Thank you. Your report was submitted.',exact=True).wait_for();assert page.locator('textarea[name=message]').input_value()=='';responsive(page)


def test_public_problem_markup(exported):
    check_page(exported,'problem.html')
