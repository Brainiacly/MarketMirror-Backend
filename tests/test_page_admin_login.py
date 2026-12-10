# /tests/test_page_admin_login.py
from auth_fixture import fresh_code
import re
from unittest.mock import Mock
from sqlalchemy import create_engine,select
from sqlalchemy.pool import StaticPool
from fastapi import FastAPI
from fastapi.testclient import TestClient
from marketmirror.admin import admin_router
from marketmirror.repository import Repository
from marketmirror.sql.schema import admins,admin_sessions
from marketmirror import auth

def test_lockout():
    repo=Repository(create_engine('sqlite://'));repo.initialize();auth.bootstrap(repo,'FixtureOnlyPassword2026!')
    for _ in range(5):assert auth.login(repo,'admin','bad') is None
    assert auth.login(repo,'admin','FixtureOnlyPassword2026!',fresh_code()) is None
    assert repo.rows(select(admins))[0]['failures']==5
    repo.engine.dispose()


def test_account_errors_and_expiration():
    import pytest
    from datetime import timedelta
    from sqlalchemy import update
    from marketmirror.repository import now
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
    r=page_client.get('/admin/login');assert r.status_code==200 and 'site-header' in r.text and 'name="code"' in r.text

@pytest.mark.browser
@pytest.mark.parametrize('engine',['chromium','firefox','webkit'])
def test_browser_private_login(browser_sites,engine):
    with browser_page(engine) as page:
        page.goto(browser_sites[1]+'/admin/login');assert page.locator('.signin-shell').bounding_box()['width']<=460;assert page.locator('header.site-header').count()==1;assert page.locator('input[name=code]').is_visible()
