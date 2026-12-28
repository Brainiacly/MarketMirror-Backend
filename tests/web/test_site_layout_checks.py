# /tests/web/test_site_layout_checks.py
"""Settings > Site layout: every wrong layout gets a message the administrator can act on, and a broken saved layout falls back to the default."""
import pytest
from marketmirror.web import site_layout as sl

GOOD = {'header': ['brand', 'title', 'theme', 'space'], 'sidebar': ['home', 'compare', 'divider'], 'title_align': 'left',
        'fonts': {'title': {'family': 'serif', 'size': '30', 'weight': '800'}}}


@pytest.mark.parametrize('change, message', [
    ('not a dict', 'could not be read. Reload'),
    ({'header': 'title'}, 'The header list could not be read'),
    ({'header': ['title'] * 41}, 'The header list could not be read'),
    ({'sidebar': ['compare', 'space']}, 'Spaces can only go in the header'),
    ({'sidebar': ['compare', 'blog']}, 'Unknown item "blog"'),
    ({'sidebar': ['compare', 'compare']}, 'Compare is placed twice'),
    ({'header': ['brand'], 'sidebar': ['title', 'compare']}, 'page title must stay in the header'),
    ({'header': ['brand'], 'sidebar': ['compare']}, 'page title must stay in the header'),
    ({'sidebar': ['home']}, 'Compare must be in the header or the sidebar'),
    ({'fonts': {'title': {'family': 'comic'}}}, 'Choose a listed font for page title'),
    ({'fonts': {'header': {'size': 'big'}}}, 'whole number size for header items'),
    ({'fonts': {'sidebar': {'size': 99}}}, 'Sidebar links size must be from 12 to 24'),
    ({'fonts': {'title': {'weight': 450}}}, 'Choose a listed weight for page title'),
])
def test_each_wrong_layout_is_refused_with_a_plain_message(change, message):
    raw = change if not isinstance(change, dict) else {**GOOD, **change}
    with pytest.raises(ValueError, match=message):
        sl.validate(raw)


def test_a_good_layout_is_cleaned_and_a_saved_one_that_breaks_falls_back(monkeypatch):
    clean = sl.validate(GOOD)
    assert clean['title_align'] == 'left' and clean['fonts']['title'] == {'family': 'serif', 'size': 30, 'weight': 800} and clean['header'][-1] == 'space'
    from marketmirror.operations import automation
    monkeypatch.setattr(automation, 'load', lambda repo, key: {})
    assert sl.load(None) == sl.default()
    monkeypatch.setattr(automation, 'load', lambda repo, key: {'header': ['brand']})
    assert sl.load(None) == sl.default()
    monkeypatch.setattr(automation, 'load', lambda repo, key: GOOD)
    assert sl.load(None) == clean
