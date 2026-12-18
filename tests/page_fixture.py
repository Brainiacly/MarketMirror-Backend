# /tests/page_fixture.py
"""Page-level integration fixtures: synthetic market data and isolated local origins."""
from pathlib import Path
from contextlib import contextmanager
from functools import partial
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
import socket, threading, time, os, shutil
import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient
from fastapi.middleware.cors import CORSMiddleware
from marketmirror.database.repository import Repository, now
from marketmirror.security import auth
from marketmirror.web.api import create_app
from marketmirror.data.public_data import SERIES
from scripts.local_dev import public_assets, asset_path
import re
from html_fixture import Document
from playwright.sync_api import sync_playwright
import uvicorn
ROOT=Path(__file__).resolve().parents[1]

@pytest.fixture
def page_repo(monkeypatch):
    monkeypatch.setenv('MM_EMAIL_ENABLED','false');monkeypatch.setenv('MM_EMAIL_ALERTS','false');monkeypatch.delenv('MM_PUBLIC_FRONTEND_ORIGIN',raising=False);monkeypatch.delenv('MM_LOCAL_FRONTEND_ORIGIN',raising=False)
    repo=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool));repo.initialize();auth.bootstrap(repo,'FixtureOnlyPassword2026!')
    values={'home':300000,'home_lower':240000,'home_upper':420000,'rent':1800,'rate30':5,'rate15':4,'cpi':100,'stock':.003,'fhfa':100}
    for key,_,region,*_ in SERIES:
        repo.replace(dict(key=key,url='https://example.com/'+key,retrieved_at=now(),sha256='a'*64),[dict(source=key,region=region,month=f'{2020+i//12}-{i%12+1:02}',value=float(values[key])) for i in range(25)])
    try:yield repo
    finally:repo.engine.dispose()

@pytest.fixture
def page_client(page_repo):
    with TestClient(create_app(page_repo)) as c:yield c

def copy_public_site(destination):
    # Use the explicitly selected frontend checkout; do not discover or download arbitrary code.
    source = Path(os.environ['MM_FRONTEND_ROOT']).resolve()
    destination.mkdir()
    for name in public_assets(source):
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(asset_path(source, name), target)
    config_path = destination / 'js' / 'core' / 'config.mjs'
    config_text = config_path.read_text(encoding='utf8')
    config_text, count = re.subn(r'^export const API_ORIGIN = [^;\r\n]+;', 'export const API_ORIGIN = "https://api.example.test";', config_text, flags=re.M)
    assert count == 1
    config_path.write_text(config_text, encoding='utf8')
    return destination

@pytest.fixture
def exported(tmp_path):return copy_public_site(tmp_path/'pages')


def check_page(path,filename):
    p=Document();p.feed((path/filename).read_text(encoding='utf8'));ids=[a['id'] for tag,a in p.tags if 'id' in a];assert len(ids)==len(set(ids));assert sum(tag=='header' for tag,a in p.tags)==1;assert sum(tag=='main' for tag,a in p.tags)==1;assert all('style' not in a and not any(k.startswith('on') for k in a) for _,a in p.tags)
    assert all(tag!='script' or a.get('src') and a.get('type')=='module' for tag,a in p.tags)
    for tag,a in p.tags:
        if tag in ('a','link','img','script'):
            u=a.get('href',a.get('src',''));assert not u.startswith('/'), (filename,u)
            if u and not u.startswith(('https://','http://','mailto:','#')):assert (path/u.split('#')[0].split('?')[0]).is_file(),(filename,u)
    assert any(tag=='a' and a.get('aria-current')=='page' for tag,a in p.tags), filename

class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self,*args):pass

@pytest.fixture
def browser_sites(tmp_path,page_repo):
    # Test the actual GitHub project-path deployment with a separate browser origin.
    pages=copy_public_site(tmp_path/'pages')
    http=ThreadingHTTPServer(('127.0.0.1',0),partial(QuietHandler,directory=str(tmp_path)))
    origin=f'http://127.0.0.1:{http.server_port}'
    sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1];base=f'http://127.0.0.1:{port}'
    # HTTP loopback origins are used ONLY for test fixtures; real configuration requires HTTPS.
    p=pages/'js'/'core'/'config.mjs';p.write_text(p.read_text().replace('https://api.example.test',base))
    app=create_app(page_repo);app.add_middleware(CORSMiddleware,allow_origins=[origin],allow_credentials=False,allow_methods=['GET','POST'],allow_headers=['Content-Type'])
    server=uvicorn.Server(uvicorn.Config(app,log_level='error',access_log=False));thread=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True);thread.start();web=threading.Thread(target=http.serve_forever,daemon=True);web.start()
    for _ in range(100):
        if server.started:break
        time.sleep(.05)
    else:raise RuntimeError('Fixture server did not start')
    try:yield origin+'/pages/',base,page_repo
    finally:server.should_exit=True;thread.join(10);sock.close();http.shutdown();http.server_close();web.join(5)

@contextmanager
def browser_page(engine):
    with sync_playwright() as p:
        exe=(os.getenv('MM_CHROMIUM_PATH') or shutil.which('chromium')) if engine=='chromium' else None
        b=getattr(p,engine).launch(executable_path=exe,headless=True)
        try:
            page=b.new_page(viewport={'width':1366,'height':900});errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
            yield page
            assert not errors, errors
        finally:b.close()

def open_compare(page,site):
    page.goto(site+'compare.html')
    page.locator('#status').filter(has_not_text='Loading market data').wait_for(timeout=15000)
    if page.locator('#editDetails').is_visible(): page.locator('#editDetails').click()
    if page.locator('#backDetails').is_visible(): page.locator('#backDetails').click()
    page.locator('#assumptionsToggle').wait_for()
    page.locator('#startYear').select_option('2020');page.locator('#periodYears').select_option('2')
    page.get_by_text('System values are for January 2020',exact=False).wait_for(state='attached')

def run_comparison(page):
    if page.locator('#assumptionsToggle').is_visible(): page.locator('#assumptionsToggle').click()
    page.locator('#calculate').click()
    page.wait_for_function("() => document.querySelector('#confirmDialog').open || !document.querySelector('#summary').hidden", timeout=15000)
    if page.locator('#confirmDialog[open]').count():page.locator('#confirmOk').click()
    page.get_by_text('Comparison complete. Your results are below.').wait_for(timeout=15000);assert page.locator('#summary').is_visible()

def frame_holds(page):
    # The header and footer stay in place; only the content between them scrolls.
    header=page.locator('.site-header').bounding_box();footer=page.locator('.site-footer').bounding_box();size=page.viewport_size
    page.locator('#main').evaluate('m=>m.scrollTo(0,m.scrollHeight)')
    assert page.locator('.site-header').bounding_box()['y']==header['y']==0
    after=page.locator('.site-footer').bounding_box();assert abs(after['y']+after['height']-size['height'])<1 and after['y']==footer['y']
    assert page.evaluate('document.scrollingElement.scrollTop')==0

def responsive(page):
    # Mobile first: phone, then tablet, then desktop widths have no sideways scrolling.
    for width in (320,390,768,1024,1440):
        page.set_viewport_size({'width':width,'height':844});assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'),width
    page.set_viewport_size({'width':390,'height':844});assert page.locator('#menuButton').is_visible() and not page.locator('#siteNav').is_visible()
    page.locator('#menuButton').click();assert page.locator('#siteNav').is_visible();page.keyboard.press('Escape');assert not page.locator('#siteNav').is_visible()
    page.set_viewport_size({'width':1366,'height':900});assert not page.locator('#menuButton').is_visible() and page.locator('#siteNav').is_visible()

def axe(page):
    path=ROOT/'node_modules'/'axe-core'/'axe.min.js'
    if not path.is_file():raise RuntimeError('Install npm dependencies to run the required accessibility audit')
    page.add_script_tag(path=str(path));audit=page.evaluate("async()=>await axe.run({runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21a','wcag21aa']}})")
    assert not audit['violations'],[(x['id'],x['description'],[n['target'] for n in x['nodes']][:3]) for x in audit['violations']]


