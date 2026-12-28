# /tests/admin/test_page_admin_login.py
from auth_fixture import fresh_code
import re
from unittest.mock import Mock
from sqlalchemy import create_engine,select
from sqlalchemy.pool import StaticPool
from fastapi import FastAPI
from fastapi.testclient import TestClient
from marketmirror.admin.router import admin_router
from marketmirror.database.repository import Repository
from marketmirror.database.design import admins,admin_sessions
from marketmirror.security import auth

def test_lockout():
    repo=Repository(create_engine('sqlite://'));repo.initialize();auth.bootstrap(repo,'FixtureOnlyPassword2026!')
    for _ in range(5):assert auth.login(repo,'admin','bad') is None
    assert auth.login(repo,'admin','FixtureOnlyPassword2026!',fresh_code()) is None
    assert repo.rows(select(admins))[0]['failed_attempts']==5
    repo.engine.dispose()


def test_account_errors_and_expiration():
    import pytest
    from datetime import timedelta
    from sqlalchemy import update
    from marketmirror.database.repository import now
    repo=Repository(create_engine('sqlite://'));repo.initialize()
    with pytest.raises(ValueError):auth.bootstrap(repo,'')
    auth.bootstrap(repo,'FixtureOnlyPassword2026!')
    assert auth.login(repo,'unknown','wrong') is None
    assert auth.session(repo,None) is None
    assert auth.password_matches('pass','unknown$600000$00$00') is False
    with pytest.raises(ValueError):auth.change_password(repo,'admin','FixtureOnlyPassword2026!','short')
    with pytest.raises(ValueError):auth.change_password(repo,'admin','bad','NewPassword123!')
    token=auth.login(repo,'admin','FixtureOnlyPassword2026!',fresh_code());assert auth.session(repo,token)
    with repo.engine.begin() as c:c.execute(update(admin_sessions).values(expires_at=now()-timedelta(seconds=1)))
    assert auth.session(repo,token) is None
    repo.engine.dispose()



from page_fixture import page_repo,page_client,browser_sites,browser_page
import pytest

def test_private_login_header(page_client):
    r=page_client.get('/admin/login');assert r.status_code==200 and 'class="top"' in r.text and 'name="password"' in r.text and '/static/brand.png' in r.text

@pytest.mark.browser
@pytest.mark.parametrize('engine',['chromium','firefox','webkit'])
def test_browser_private_admin(browser_sites,engine):
    from page_fixture import axe
    with browser_page(engine) as page:
        page.goto(browser_sites[1]+'/admin/login');assert page.locator('.card.narrow').bounding_box()['width']<=482
        assert page.locator('header.top img').evaluate('i=>i.naturalWidth')>0 and not page.locator('input[name=code]').count()
        page.fill('input[name=username]','admin');page.fill('input[name=password]','FixtureOnlyPassword2026!');page.click('button:has-text("Sign in")')
        page.wait_for_url('**/admin/login/verify');page.fill('input[name=code]',fresh_code());page.click('button:has-text("Verify")');page.wait_for_url('**/admin')
        assert page.locator('#sidebar a[aria-current=page] .label').inner_text()=='Dashboard'
        page.click('#sidebarToggle');assert page.evaluate("document.body.classList.contains('collapsed')") and not page.locator('#sidebar .label').first.is_visible()
        page.reload();assert page.evaluate("document.body.classList.contains('collapsed')");page.click('#sidebarToggle')
        page.click('#sidebar a:has-text("Alerts")');page.wait_for_url('**/admin/alerts')
        page.click('.workflow-tabs a:has-text("Visitor reports")');page.wait_for_url('**/admin/messages')
        page.goto(browser_sites[1]+'/admin/data')
        assert page.locator('fieldset.pick-column legend').all_inner_texts()==['Market data','Economic indicators']
        page.goto(browser_sites[1]+'/admin/models')
        assert page.locator('#labJobPick').is_visible() and page.locator('form.start-train button:has-text("Train and test")').is_visible()
        page.goto(browser_sites[1]+'/admin/alerts')
        axe(page)
        for width in (390,820):
            page.set_viewport_size({'width':width,'height':844});assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'),width
        page.set_viewport_size({'width':390,'height':844});assert page.locator('#sidebar').is_visible()  # phones keep the icon sidebar


@pytest.mark.browser
def test_browser_confirmation_message(browser_sites):
    with browser_page('chromium') as page:
        page.goto(browser_sites[1]+'/admin/login');page.fill('input[name=username]','admin');page.fill('input[name=password]','FixtureOnlyPassword2026!');page.click('button:has-text("Sign in")')
        page.fill('input[name=code]',fresh_code());page.click('button:has-text("Verify")');page.wait_for_url('**/admin')
        from marketmirror.operations.notify import notify
        notify(browser_sites[2],'problem','Fixture alert')
        page.goto(browser_sites[1]+'/admin/alerts');page.click('summary:has-text("Clear every open alert")');page.click('button:has-text("Clear all alerts")')
        assert page.locator('#confirmDialog').is_visible() and 'will be removed' in page.locator('#confirmText').inner_text()
        page.click('#confirmCancel');assert 'Fixture alert' in page.content()
        page.click('button:has-text("Clear all alerts")');page.click('#confirmOk');page.get_by_text('No open alerts.').wait_for()
