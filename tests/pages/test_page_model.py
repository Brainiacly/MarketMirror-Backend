# /tests/pages/test_page_model.py
# Model and Data Resources: data sources, forecasting model, calculations, data quality and limitations.
from page_fixture import exported, check_page, browser_sites, page_repo, browser_page, responsive, axe
import pytest


def test_public_model_markup(exported):
    check_page(exported, 'model.html')
    html = (exported / 'model.html').read_text(encoding='utf-8')
    for tab in ('Data sources', 'Forecasting model', 'Calculations', 'Data quality', 'Limitations'):
        assert f'>{tab}</button>' in html
    for fact in ('5% or less for home values', '6% or less for rent', '4 percentage points', 'never used to train', 'Linear interpolation'):
        assert fact in html


@pytest.mark.browser
@pytest.mark.parametrize('engine', ['chromium', 'firefox', 'webkit'])
def test_browser_model(browser_sites, engine):
    with browser_page(engine) as page:
        page.goto(browser_sites[0] + 'model.html'); page.locator('#sourceTable tbody tr').first.wait_for(timeout=15000)
        assert page.locator('#sourceTable tbody tr').count() == 9
        assert 'No forecasting model is approved yet' in page.locator('#modelInfo').inner_text()
        page.goto(browser_sites[0] + 'model.html#quality'); assert page.locator('#quality').is_visible() and not page.locator('#sources').is_visible()
        page.locator('#tab-quality').focus(); page.keyboard.press('ArrowRight'); assert page.locator('#limitations').is_visible()
        axe(page); responsive(page)
