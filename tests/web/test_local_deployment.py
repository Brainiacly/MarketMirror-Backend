# /tests/web/test_local_deployment.py
from functools import partial
from http.server import ThreadingHTTPServer
import threading
import urllib.error
import urllib.request
import pytest
from scripts import local_dev
from page_fixture import exported


def test_local_preview_serves_only_public_files_and_live_edits(exported):
    original = (exported / 'js' / 'core' / 'Config.mjs').read_text()
    for name in ('.env', 'content.txt', 'start-all.ps1'):
        (exported / name).write_text('private')
    (exported / '.git').mkdir()
    (exported / '.git' / 'config').write_text('private repo')
    allowed = local_dev.public_assets(exported)
    handler = partial(local_dev.PreviewHandler, source=exported, allowed=allowed)
    with ThreadingHTTPServer(('127.0.0.1', 0), handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        origin = f'http://127.0.0.1:{server.server_port}'
        try:
            with urllib.request.urlopen(origin + '/js/core/Config.mjs') as response:
                assert 'API_ORIGIN = "http://127.0.0.1:8000"' in response.read().decode()
                assert response.headers['Cache-Control'] == 'no-store'
            assert (exported / 'js' / 'core' / 'Config.mjs').read_text() == original
            with urllib.request.urlopen(origin + '/') as response:
                assert response.status == 200
            (exported / 'index.html').write_text('changed immediately')
            with urllib.request.urlopen(origin + '/') as response:
                assert response.read() == b'changed immediately'
            for path in ('/.env', '/content.txt', '/start-all.ps1', '/.git/config', '/templates/shell.html', '/tests/fixtures.mjs', '/%2e%2e/backend/.env', '/css/../.env'):
                with pytest.raises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(origin + path)
                assert error.value.code == 404
        finally:
            server.shutdown()
            thread.join(5)


def test_local_preview_rejects_private_template_config(exported):
    path = exported / 'js' / 'core' / 'Config.mjs'
    path.write_text(path.read_text().replace('export class Config {', 'export const Config = {'))
    with pytest.raises(ValueError, match='separated frontend'):
        local_dev.public_assets(exported)


def test_readiness_blocks_preview_until_api_ready(monkeypatch):
    from unittest.mock import Mock
    stop = threading.Event()
    server = Mock()
    state = []
    def ready():
        state.append('probe')
        return len(state) > 1
    def handle():
        state.append('serve')
        stop.set()
    server.handle_request.side_effect = handle
    monkeypatch.setattr(local_dev, 'api_ready', ready)
    local_dev.serve_when_ready(server, stop, True)
    assert state == ['probe', 'probe', 'serve']


