# /tests/test_page_learn.py
from html_fixture import ROOT, Document, re

def test_modular_layout_and_learning_navigation(exported):
    main=(exported/'index.html').read_text(encoding='utf-8')
    assert '<h1>Buy a home or rent and invest?</h1>' in main.split('</header>')[0]
    assert 'class="compact-steps"' in main and 'class="panel steps"' not in main
    lesson=(exported/'learn.html').read_text(encoding='utf-8')
    parser=Document();parser.feed(lesson)
    ids=[a['id'] for _,a in parser.tags if 'id' in a]
    assert len(ids)==len(set(ids))
    assert len([a for tag,a in parser.tags if tag=='a' and a.get('class')=='topic-card'])==12
    assert len([a for tag,a in parser.tags if tag=='dialog' and 'lesson-detail' in a.get('class','')])==12
    assert len([a for tag,a in parser.tags if tag=='button' and a.get('class')=='lesson-close'])==12
    assert any(tag=='script' and a.get('src')=='learn.mjs' for tag,a in parser.tags)
    for tag,a in parser.tags:
        if tag=='a' and a.get('href','').startswith('#'):assert a['href'][1:] in ids



from page_fixture import exported,check_page,browser_sites,page_repo,browser_page,responsive
import pytest

def test_exported_learn_contract(exported):check_page(exported,'learn.html')

@pytest.mark.browser
@pytest.mark.parametrize('engine',['chromium','firefox','webkit'])
def test_browser_learn(browser_sites,engine):
    with browser_page(engine) as page:
        page.goto(browser_sites[0]+'learn.html');assert page.locator('.learning-group').count()==4
        page.locator('.topic-card[href="#topic-mortgage"]').click();assert page.locator('#topic-mortgage').is_visible();page.locator('#topic-mortgage .lesson-close').click();assert not page.locator('#topic-mortgage').is_visible()
        page.locator('.topic-card[href="#topic-mortgage"]').click();page.locator('#topic-mortgage a[href="#topic-equity"]').click();assert page.locator('#topic-equity').is_visible();page.keyboard.press('Escape');assert page.locator('.lesson-detail:visible').count()==0;responsive(page)
