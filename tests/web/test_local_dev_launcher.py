# /tests/web/test_local_dev_launcher.py
# The local launcher on a small made-up public site (no frontend checkout needed): only public files are served, links and odd paths are
# refused, the preview waits for the API, and startup refuses production settings, a busy port, missing or failing frontend tests.
import os
import shutil
import runpy
import threading
import types
import urllib.request
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock
import pytest
from scripts import local_dev

CONFIG = 'export class Config {\n  static API_ORIGIN = "https://api.example";\n}\n'


@pytest.fixture
def site(tmp_path):
    root = tmp_path / 'frontend'
    (root / 'js' / 'core').mkdir(parents=True); (root / 'css').mkdir(); (root / 'assets').mkdir(); (root / 'tests').mkdir()
    (root / 'index.html').write_text('<h1>home</h1>'); (root / 'css' / 'main.css').write_text('body{}')
    (root / 'js' / 'core' / 'Config.mjs').write_text(CONFIG); (root / 'assets' / 'logo.svg').write_text('<svg/>')
    (root / 'tests' / 'a.test.mjs').write_text('')
    return root.resolve()


def test_the_inventory_needs_the_core_files_and_refuses_links(site, tmp_path):
    assert {'index.html', 'css/main.css', 'js/core/Config.mjs', 'assets/logo.svg'} <= local_dev.public_assets(site)
    (site / 'css' / 'main.css').unlink()
    with pytest.raises(ValueError, match='Incomplete'):
        local_dev.public_assets(site)
    (site / 'css' / 'main.css').write_text('body{}')
    outside = tmp_path / 'secret.txt'; outside.write_text('x')
    (site / 'linked.html').symlink_to(outside)
    with pytest.raises(ValueError, match='unsafe public asset'):
        local_dev.public_assets(site)
    (site / 'linked.html').unlink()
    (site / 'css' / 'linked').symlink_to(site / 'assets')
    with pytest.raises(ValueError, match='Unsafe public asset folder'):
        local_dev.asset_path(site, 'css/linked/logo.svg')
    with pytest.raises(ValueError, match='Unexpected frontend API'):
        local_dev.local_config('export class Config {\n}\n')
    with pytest.raises(ValueError, match='separated frontend'):
        local_dev.local_config('export const Config = {}\n')
    shutil.rmtree(site / 'assets'); (site / 'css' / 'linked').unlink()
    assert 'assets/logo.svg' not in local_dev.public_assets(site)


def test_serving_head_requests_and_unreadable_files(site, monkeypatch):
    allowed = local_dev.public_assets(site) | {'gone.html'}
    with ThreadingHTTPServer(('127.0.0.1', 0), partial(local_dev.PreviewHandler, source=site, allowed=allowed)) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        origin = f'http://127.0.0.1:{server.server_port}'
        try:
            with urllib.request.urlopen(urllib.request.Request(origin + '/assets/logo.svg', method='HEAD')) as r:
                assert r.status == 200 and r.read() == b'' and r.headers['Content-Type'] == 'image/svg+xml'
            with urllib.request.urlopen(origin + '/js/core/Config.mjs') as r:
                assert r.headers['Content-Type'] == 'text/javascript' and b'127.0.0.1:8000' in r.read()
            for path in ('/gone.html', '/not-listed.html'):
                with pytest.raises(urllib.error.HTTPError) as e:
                    urllib.request.urlopen(origin + path)
                assert e.value.code == 404
        finally:
            server.shutdown(); thread.join(5)


def test_api_readiness(monkeypatch):
    class Reply:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self, *a): return b'{"status": "ok"}'
    monkeypatch.setattr(local_dev.urllib.request, 'build_opener', lambda *a: types.SimpleNamespace(open=lambda url, timeout: Reply()))
    assert local_dev.api_ready() is True
    monkeypatch.setattr(local_dev.urllib.request, 'build_opener', lambda *a: types.SimpleNamespace(open=lambda url, timeout: (_ for _ in ()).throw(OSError())))
    assert local_dev.api_ready() is False


def test_the_preview_opens_a_browser_unless_told_not_to(monkeypatch):
    opened = []
    monkeypatch.setattr(local_dev, 'api_ready', lambda: True)
    monkeypatch.setattr(local_dev.webbrowser, 'open', lambda url: opened.append(url))
    stop = threading.Event()
    server = Mock(); server.handle_request.side_effect = stop.set
    local_dev.serve_when_ready(server, stop, no_browser=False)
    for _ in range(50):
        if opened:
            break
        threading.Event().wait(.02)
    assert opened == ['http://127.0.0.1:5173/']
    quiet = threading.Event()
    server.handle_request.side_effect = quiet.set
    local_dev.serve_when_ready(server, quiet, no_browser=True)
    assert len(opened) == 1


@pytest.fixture
def launch(site, monkeypatch, tmp_path):
    monkeypatch.setenv('MM_DEPLOYMENT', 'development')
    # The launcher sets these for the processes it starts; put them back afterwards so later tests see the real settings.
    for name in ('MM_FRONTEND_ROOT', 'MM_LOCAL_FRONTEND_ORIGIN'):
        monkeypatch.setenv(name, os.environ.get(name, '')) if name in os.environ else monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(local_dev, 'BACKEND', tmp_path)
    monkeypatch.setattr(local_dev.os, 'chdir', lambda path: None)
    fake_start = types.SimpleNamespace(main=lambda: 0)
    monkeypatch.setitem(__import__('sys').modules, 'start', fake_start)

    class Probe:
        port_used = False
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def connect_ex(self, addr): return 0 if Probe.port_used else 1
    monkeypatch.setattr(local_dev.socket, 'socket', Probe)
    ran = []
    monkeypatch.setattr(local_dev.subprocess, 'run', lambda cmd, **k: ran.append(cmd) or types.SimpleNamespace(returncode=0))

    class Server:
        def __init__(self, address, handler): self.handler = handler
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def handle_request(self): pass
    monkeypatch.setattr(local_dev, 'ThreadingHTTPServer', Server)
    monkeypatch.setattr(local_dev, 'api_ready', lambda: False)
    return site, Probe, ran, fake_start


def test_startup_runs_the_frontend_tests_then_the_backend(launch, monkeypatch):
    site, probe, ran, fake_start = launch
    assert local_dev.main(['--frontend', str(site), '--no-browser']) == 0
    assert ran[0][:2] == ['node', '--test'] and os.environ['MM_FRONTEND_ROOT'] == str(site) and os.environ['MM_LOCAL_FRONTEND_ORIGIN'] == local_dev.PREVIEW
    monkeypatch.setattr(local_dev.subprocess, 'run', lambda cmd, **k: types.SimpleNamespace(returncode=1))
    with pytest.raises(RuntimeError, match='Frontend tests failed'):
        local_dev.main(['--frontend', str(site)])
    (site / 'tests' / 'a.test.mjs').unlink()
    with pytest.raises(RuntimeError, match='No frontend tests'):
        local_dev.main(['--frontend', str(site)])
    probe.port_used = True
    with pytest.raises(RuntimeError, match='Port 8000 already in use'):
        local_dev.main(['--frontend', str(site)])
    monkeypatch.setenv('MM_DEPLOYMENT', 'production')
    with pytest.raises(RuntimeError, match='requires MM_DEPLOYMENT=development'):
        local_dev.main(['--frontend', str(site)])


def test_running_it_as_a_script(launch, monkeypatch, tmp_path):
    # Run as a script it checks the public checkout before anything starts; an empty folder is refused.
    (tmp_path / 'empty').mkdir()
    monkeypatch.setattr('sys.argv', ['local_dev', '--frontend', str(tmp_path / 'empty'), '--no-browser'])
    with pytest.raises(ValueError, match='Incomplete public frontend'):
        runpy.run_path(str(Path(local_dev.__file__)), run_name='__main__')
