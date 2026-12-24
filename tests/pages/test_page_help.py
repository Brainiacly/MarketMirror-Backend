# /tests/pages/test_page_help.py
# Help and User Support: how to use, frequently asked questions, and the problem report form (SUBMIT, CANCEL).
from page_fixture import exported, check_page, page_repo, page_client, browser_sites, browser_page, responsive, frame_holds, axe
from sqlalchemy import select
from marketmirror.database.design import alerts as notifications, problem_reports
import pytest


def test_problem_api(page_client, page_repo):
    assert page_client.post('/api/problem', json={'category': 'general', 'message': 'Fixture report'}).status_code == 201
    assert page_client.post('/api/problem', json={'category': 'general', 'message': ''}).status_code == 422
    assert len(page_repo.rows(select(notifications))) == 1 and page_repo.rows(select(problem_reports))[0]['message'] == 'Fixture report'


def test_public_help_markup(exported):
    check_page(exported, 'help.html')
    html = (exported / 'help.html').read_text(encoding='utf-8')
    for tab in ('How to use', 'Frequently asked questions', 'Report a problem'):
        assert f'>{tab}</button>' in html


@pytest.mark.browser
@pytest.mark.parametrize('engine', ['chromium', 'firefox', 'webkit'])
def test_browser_help(browser_sites, engine):
    site, _, repo = browser_sites
    with browser_page(engine) as page:
        page.goto(site + 'help.html'); assert page.locator('#howto').is_visible()
        page.locator('#tab-faq').click(); assert page.locator('#faq').is_visible() and not page.locator('#howto').is_visible()
        page.goto(site + 'help.html#report'); assert page.locator('#report').is_visible()
        page.locator('#submitProblem').click(); page.get_by_text('Describe the problem before you submit.').wait_for()
        page.locator('#problemMessage').fill('Fixture-only issue'); page.locator('#cancelProblem').click()
        assert page.locator('#howto').is_visible(); page.locator('#tab-report').click()
        assert page.locator('#problemMessage').input_value() == ''
        page.locator('#problemMessage').fill('Fixture-only issue'); page.locator('#submitProblem').click()
        page.get_by_text('Thank you. Your report was received', exact=False).wait_for()
        assert [n['message'] for n in repo.rows(select(notifications))][-1].endswith('Fixture-only issue')
        frame_holds(page); axe(page); responsive(page)
