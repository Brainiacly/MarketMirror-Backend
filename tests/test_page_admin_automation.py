# /tests/test_page_admin_automation.py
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

def test_automation_admin_menu_and_persistence():
    from marketmirror.api import create_app
    from marketmirror import automation
    repo=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool));repo.initialize();auth.bootstrap(repo,'FixtureOnlyPassword2026!')
    with TestClient(create_app(repo)) as client:
        assert 'signin-shell' in client.get('/admin/login').text
        assert client.post('/admin/login',data={'username':'admin','password':'FixtureOnlyPassword2026!','code':fresh_code()},follow_redirects=False).status_code==303
        page=client.get('/admin').text
        assert 'account-menu' in page and 'Sign out' in page and 'admin-automation' in page
        token=re.search(r'name="token" value="([^"]+)"',page).group(1)
        assert client.post('/admin/automation',data={'token':'bad','month_day':'20'}).status_code==403
        assert client.post('/admin/automation',data={'token':token,'month_day':'bad'}).status_code==422
        assert client.post('/admin/automation',data={'token':token,'month_day':'20','download':'1','train':'1'},follow_redirects=False).status_code==303
        assert automation.policy(repo)==automation.DEFAULTS
        for url in ('/admin','/admin/logs/tests'):
            assert 'account-menu' in client.get(url,headers={'accept':'text/html'}).text
        assert client.post('/admin/logout',data={'token':token},follow_redirects=False).status_code==303
        assert client.get('/').status_code==404
    repo.engine.dispose()


