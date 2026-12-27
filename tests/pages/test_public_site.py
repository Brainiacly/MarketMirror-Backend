# /tests/pages/test_public_site.py
# The public pages as they are now: sound markup on every page, the comparison form matches what the API accepts, and a visitor can run a comparison.
from page_fixture import exported, check_page, browser_sites, page_repo, browser_page, axe
from html_fixture import Document
from marketmirror.web.api import Scenario
import pytest

PAGES = ('index.html', 'compare.html', 'basic.html', 'results.html', 'report.html', 'data-used.html', 'learn.html', 'status.html', 'runs.html',
         'problem.html', 'survey.html', 'credits.html')
CLASSIC = {'js/core/theme.js', 'js/core/fallback.js'}
SCREEN_ONLY = {'use_budget', 'budget_inflation'}  # switches on the page that choose which numbers are sent; never sent themselves


def tags(exported, name):
    p = Document(); p.feed((exported / name).read_text(encoding='utf-8')); return p.tags


@pytest.mark.parametrize('name', PAGES)
def test_every_page_has_sound_markup(exported, name):
    # Unique ids, one header and one main, no inline styles or handlers, module scripts only, and every local link points at a real file.
    p = Document(); p.feed((exported / name).read_text(encoding='utf-8'))
    ids = [a['id'] for _, a in p.tags if 'id' in a]
    assert len(ids) == len(set(ids)) and sum(t == 'header' for t, _ in p.tags) == 1 and sum(t == 'main' for t, _ in p.tags) == 1
    assert all('style' not in a and not any(k.startswith('on') for k in a) for _, a in p.tags)
    # Plain scripts are allowed only for the theme (set before the page paints) and the fallback for browsers without modules.
    assert all(t != 'script' or a.get('src') and (a.get('type') == 'module' or a['src'] in CLASSIC) for t, a in p.tags)
    for t, a in p.tags:
        u = a.get('href', a.get('src', '')) if t in ('a', 'link', 'img', 'script') else ''
        assert not u.startswith('/'), u
        if u and not u.startswith(('https://', 'http://', 'mailto:', '#')):
            assert (exported / u.split('#')[0].split('?')[0]).is_file(), (name, u)


def test_the_old_comparison_address_still_opens_the_comparison(exported):
    html = (exported / 'assumptions.html').read_text(encoding='utf-8')
    assert 'url=compare.html' in html and 'href="compare.html' in html


@pytest.mark.parametrize('name', ['compare.html', 'basic.html'])
def test_every_form_field_is_one_the_api_accepts(exported, name):
    names = {a['name'] for t, a in tags(exported, name) if t in ('input', 'select') and 'name' in a}
    assert names and names - SCREEN_ONLY <= set(Scenario.model_fields)


def test_the_full_form_offers_every_assumption_a_visitor_can_change(exported):
    names = {a['name'] for t, a in tags(exported, 'compare.html') if t in ('input', 'select') and 'name' in a}
    assert {'city', 'year', 'years', 'cash', 'loan', 'term', 'price_tier', 'years_in_home', 'closing', 'selling', 'tax', 'maintenance', 'insurance',
            'renter_insurance', 'price_override', 'rent_override', 'rate_override', 'monthly_budget', 'budget_growth'} <= names


@pytest.mark.browser
@pytest.mark.parametrize('engine', ['chromium', 'firefox', 'webkit'])
def test_a_visitor_runs_a_comparison_and_reads_the_results(browser_sites, engine):
    site, _, _ = browser_sites
    with browser_page(engine) as page:
        page.goto(site + 'compare.html'); page.locator('#f-p_cash').wait_for(timeout=15000)
        page.locator('#f-p_cash').fill('150000'); page.locator('#f-p_year').select_option('2020')
        page.locator('#runComparison').click()
        for _ in range(3):
            if page.url.endswith('results.html') or 'results.html' in page.url:
                break
            for dialog, button in (('#forecastLimit', '#useSupported'), ('#coverageLimit', '#coverageLimit button')):
                if page.locator(f'{dialog}[open]').count():
                    page.locator(button).first.click()
            page.wait_for_timeout(1500)
        page.wait_for_url('**/results.html*', timeout=15000)
        page.locator('#headline').wait_for(timeout=15000)
        assert 'ahead' in page.locator('#headline').inner_text().lower() or page.locator('#metrics').inner_text()
        axe(page)
