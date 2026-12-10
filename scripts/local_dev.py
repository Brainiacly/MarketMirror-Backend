# /scripts/local_dev.py
# Launch the sibling public frontend and private backend on loopback after startup checks.
import argparse
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
import socket
import subprocess
import threading
import urllib.error
import urllib.request
from urllib.parse import unquote, urlsplit
import webbrowser

BACKEND = Path(__file__).resolve().parents[1]
FRONTEND = BACKEND.parent / 'frontend'
PREVIEW = 'http://127.0.0.1:5173'
API = 'http://127.0.0.1:8000'


def public_assets(source):
    # Serve named browser assets only, not repository metadata or arbitrary source files.
    source = Path(source).resolve()
    css_folder = source / 'css'
    if css_folder.is_symlink() or not css_folder.is_dir():
        raise ValueError('Missing or unsafe public CSS directory')
    # Only browser assets in the public tree are served; tests, metadata and local files are excluded.
    suffixes = {'.html', '.mjs', '.js', '.css', '.png', '.svg', '.jpg', '.jpeg', '.webp', '.ico', '.woff2'}
    names = {path.name for path in source.iterdir() if path.suffix.lower() in suffixes and not path.name.startswith('.')}
    for folder_name in ('css', 'assets'):
        folder = source / folder_name
        if folder.is_dir():
            names.update(path.relative_to(source).as_posix() for path in folder.rglob('*') if path.suffix.lower() in suffixes and not any(part.startswith('.') for part in path.relative_to(source).parts))
    if not {'index.html', 'config.mjs', 'style.css'} <= names:
        raise ValueError('Incomplete public frontend repository')
    for name in names:
        asset_path(source, name)
    local_config(asset_path(source, 'config.mjs').read_text(encoding='utf8'))
    return names


def asset_path(source, name):
    # Reject links and paths outside the frontend before reading a file.
    path = source / name
    if path.is_symlink() or not path.is_file() or source not in path.resolve().parents:
        raise ValueError(f'Missing or unsafe public asset: {name}')
    if any(parent.is_symlink() for parent in path.parents if parent != source and source in parent.parents):
        raise ValueError(f'Unsafe public asset folder: {name}')
    return path


def local_config(text):
    # Override only the served configuration, leaving the production file unchanged.
    if not re.search(r'^export const STATIC_SITE = true;', text, re.M):
        raise ValueError('Use the separated frontend repository, not the private template directory')
    content, count = re.subn(r'^export const API_ORIGIN = [^;\r\n]+;',
                             'export const API_ORIGIN = ' + json.dumps(API) + ';', text, flags=re.M)
    if count != 1:
        raise ValueError('Unexpected frontend API configuration')
    return content


class PreviewHandler(BaseHTTPRequestHandler):
    def __init__(self, *args, source, allowed, **kwargs):
        self.source = source
        self.allowed = allowed
        super().__init__(*args, **kwargs)

    def do_GET(self):
        self.send_asset(include_body=True)

    def do_HEAD(self):
        self.send_asset(include_body=False)

    def send_asset(self, include_body):
        # Match a relative URL against the explicit public inventory before opening it.
        try:
            path = unquote(urlsplit(self.path).path)
            name = 'index.html' if path == '/' else path.removeprefix('/')
            if name not in self.allowed:
                self.send_error(404)
                return
            asset = asset_path(self.source, name)
            content = local_config(asset.read_text(encoding='utf8')).encode('utf8') if name == 'config.mjs' else asset.read_bytes()
        except (OSError, ValueError):
            self.send_error(404)
            return
        content_type = 'text/javascript' if asset.suffix in ('.mjs', '.js') else mimetypes.guess_type(name)[0] or 'application/octet-stream'
        self.send_response(200)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        if include_body:
            self.wfile.write(content)


def api_ready():
    # Never send loopback requests through a configured external proxy.
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(API + '/api/health', timeout=2) as response:
            return response.status == 200 and json.load(response).get('status') == 'ok'
    except (OSError, ValueError, urllib.error.URLError):
        return False


def serve_when_ready(server, stop, no_browser):
    while not stop.is_set():
        if api_ready():
            print(f'Local frontend: {PREVIEW}/ | Admin: {API}/admin', flush=True)
            if not no_browser:
                threading.Thread(target=webbrowser.open, args=(PREVIEW + '/',), daemon=True).start()
            while not stop.is_set():
                server.handle_request()
            return
        stop.wait(.5)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Start the local Market Mirror workspace')
    parser.add_argument('--frontend', type=Path, default=FRONTEND)
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args(argv)
    # Load backend settings and refuse a local preview against a production configuration.
    from marketmirror import config
    if os.getenv('MM_DEPLOYMENT', 'development').strip().lower() != 'development':
        raise RuntimeError('Local launcher requires MM_DEPLOYMENT=development in backend/.env')
    os.environ['MM_LOCAL_FRONTEND_ORIGIN'] = PREVIEW
    os.chdir(BACKEND)
    import start
    with socket.socket() as probe:
        if probe.connect_ex(('127.0.0.1', 8000)) == 0:
            raise RuntimeError('Port 8000 already in use; stop the existing backend first')
    source = args.frontend.resolve()
    allowed = public_assets(source)
    os.environ['MM_FRONTEND_ROOT'] = str(source)
    frontend_tests = sorted((source / 'tests').glob('*.test.mjs'))
    if not frontend_tests:
        raise RuntimeError('No frontend tests found in the public checkout')
    result = subprocess.run(['node', '--test', *map(str, frontend_tests)], cwd=source, env=dict(os.environ, MM_DISABLED_JS_TESTS=''))
    if result.returncode != 0:
        raise RuntimeError('Frontend tests failed; backend startup blocked')
    handler = partial(PreviewHandler, source=source, allowed=allowed)
    with ThreadingHTTPServer(('127.0.0.1', 5173), handler) as server:
        server.timeout = .25
        stop = threading.Event()
        thread = threading.Thread(target=serve_when_ready, args=(server, stop, args.no_browser), daemon=True)
        thread.start()
        try:
            return start.main()
        finally:
            stop.set()
            thread.join(4)


if __name__ == '__main__':
    raise SystemExit(main())
