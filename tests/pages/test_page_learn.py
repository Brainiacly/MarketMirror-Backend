# /tests/pages/test_page_learn.py
# Learning Resources: SEARCH, organize by topic or comparison step, and links that open a topic.
from page_fixture import exported, check_page, browser_sites, page_repo, browser_page, responsive, axe
import pytest


def test_exported_learn_contract(exported):
    check_page(exported, 'learn.html')
    html = (exported / 'learn.html').read_text(encoding='utf-8')
    assert 'id="learnSearch"' in html and 'id="learnOrganize"' in html and 'role="search"' in html


@pytest.mark.browser
@pytest.mark.parametrize('engine', ['chromium', 'firefox', 'webkit'])
def test_browser_learn(browser_sites, engine):
    with browser_page(engine) as page:
        page.goto(browser_sites[0] + 'learn.html#loan-types')
        page.wait_for_function("document.getElementById('loan-types') && document.getElementById('loan-types').open")
        assert page.locator('details.term').count() == 22
        page.locator('#learnSearch').fill('equity'); assert page.locator('details.term').count() >= 1
        assert 'match “equity”' in page.locator('#learnCount').inner_text()
        page.locator('#learnSearch').fill('zzzz'); page.get_by_text('No topics match', exact=False).wait_for()
        page.locator('#learnSearch').fill(''); page.locator('#learnOrganize').select_option('stage')
        assert page.locator('.topic-group h2').all_inner_texts() == ['Before you start', 'Entering your details', 'Reading your results']
        page.goto(browser_sites[0] + 'learn.html#equity'); page.wait_for_function("document.getElementById('equity').open")
        axe(page); responsive(page)
