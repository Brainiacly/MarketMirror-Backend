# /marketmirror/web/admin_shell.py
"""The admin as the report describes it (section 3.3.4.1): administrators open the admin page on GitHub Pages, and that page calls this server.

The Pages admin page (admin.html in the public repository) asks for each admin screen with the header X-MM-Shell and shows it. This layer makes
that work across the two sites without changing the admin pages themselves:
- Sign-in cookies travel as headers: X-MM-Cookie carries the tab's cookies to the server, X-MM-Set-Cookie carries new ones back (a JSON list). Browsers block
  cookies sent to another site, and a header is never sent by the browser on its own, so another site cannot use the session.
- A redirect becomes a normal answer with X-MM-Location, so the Pages page moves to the new screen itself.
- X-MM-Page names the admin screen a button was pressed on, so actions return there as before.
Only the Pages address (MM_PUBLIC_FRONTEND_ORIGIN) is answered. With MM_ADMIN_SHELL_ONLY=true the admin no longer opens at this server's own
address, so the server's address leads nowhere for a visitor."""
import os
from urllib.parse import urlsplit

SHELL = b'x-mm-shell'
EXPOSED = 'X-MM-Location, X-MM-Set-Cookie, Content-Disposition, Content-Type'
ALLOWED_HEADERS = 'X-MM-Shell, X-MM-Cookie, X-MM-Page, Content-Type'
CLOSED_PAGE = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Not found</title></head>'
               '<body><h1>Not found</h1><p>Open the administrator pages from the Market Mirror website.</p></body></html>').encode()


def pages_origin():
    """The GitHub Pages address allowed to use the admin, from MM_PUBLIC_FRONTEND_ORIGIN (an https origin without a path)."""
    value = os.getenv('MM_PUBLIC_FRONTEND_ORIGIN', '').strip()
    parts = urlsplit(value)
    return value if parts.scheme == 'https' and parts.hostname and not parts.path.strip('/') else ''


def merged(headers, extra):
    """headers plus extra, leaving out any extra name already there (the site-wide CORS layer may have added it)."""
    have = {k for k, _ in headers}
    return list(headers) + [(k, v) for k, v in extra if k not in have]


def shell_only():
    return os.getenv('MM_ADMIN_SHELL_ONLY', 'false').strip().lower() == 'true'


def cookie_lines(headers):
    """The Set-Cookie headers of a response as one JSON list, for X-MM-Set-Cookie ('' when there are none)."""
    import json
    found = [v.decode('latin-1') for k, v in headers if k == b'set-cookie']
    return json.dumps(found) if found else ''


class AdminShell:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or not (scope['path'] == '/admin' or scope['path'].startswith(('/admin/', '/static/'))):
            return await self.app(scope, receive, send)
        headers = dict(scope['headers'])
        origin = headers.get(b'origin', b'').decode('latin-1')
        allowed = pages_origin()
        from_pages = bool(allowed) and origin == allowed
        static = scope['path'].startswith('/static/')
        if scope['method'] == 'OPTIONS' and from_pages:
            return await self.preflight(send, allowed)
        if static:
            # Styles, scripts and pictures for the admin screens shown on Pages. Every copy carries the Pages address, asked from there or not:
            # the browser reuses a saved copy for later requests, and a script saved without it could not run on the Pages admin page.
            return await self.app(scope, receive, self.with_cors(send, allowed) if allowed else send)
        shell = from_pages and SHELL in headers
        if not shell:
            if shell_only():
                return await self.closed(send)
            return await self.app(scope, receive, send)
        # Cookies of this browser tab, sent by the Pages admin page as a header.
        jar = headers.get(b'x-mm-cookie', b'')
        rest = [(k, v) for k, v in scope['headers'] if k not in (b'cookie', b'x-mm-cookie', b'referer')]
        if jar:
            rest.append((b'cookie', jar))
        page = headers.get(b'x-mm-page', b'').decode('latin-1')
        if page.startswith('/admin'):
            # The screen the button was pressed on, as the server's own address, so actions return there.
            base = f"{scope.get('scheme', 'https')}://{headers.get(b'host', b'').decode('latin-1')}"
            rest.append((b'referer', (base + page).encode('latin-1')))
        scope = dict(scope, headers=rest)
        await self.app(scope, receive, self.shelled(send, allowed))

    @staticmethod
    async def preflight(send, origin):
        await send({'type': 'http.response.start', 'status': 204, 'headers': [
            (b'access-control-allow-origin', origin.encode()), (b'access-control-allow-methods', b'GET, POST'),
            (b'access-control-allow-headers', ALLOWED_HEADERS.encode()), (b'access-control-max-age', b'600'), (b'vary', b'Origin')]})
        await send({'type': 'http.response.body', 'body': b''})

    @staticmethod
    async def closed(send):
        await send({'type': 'http.response.start', 'status': 404, 'headers': [(b'content-type', b'text/html; charset=utf-8'), (b'cache-control', b'no-store')]})
        await send({'type': 'http.response.body', 'body': CLOSED_PAGE})

    @staticmethod
    def with_cors(send, origin):
        async def wrapped(message):
            if message['type'] == 'http.response.start':
                message = dict(message, headers=merged(message.get('headers', []), [(b'access-control-allow-origin', origin.encode()), (b'vary', b'Origin')]))
            await send(message)
        return wrapped

    @staticmethod
    def shelled(send, origin):
        async def wrapped(message):
            if message['type'] == 'http.response.start':
                headers = list(message.get('headers', []))
                status = message['status']
                cookies = cookie_lines(headers)
                kept = [(k, v) for k, v in headers if k not in (b'set-cookie', b'location')]
                location = next((v for k, v in headers if k == b'location'), None)
                if location is not None and 300 <= status < 400:
                    status = 200  # the Pages page follows it itself
                    kept.append((b'x-mm-location', location))
                if cookies:
                    kept.append((b'x-mm-set-cookie', cookies.encode('latin-1')))
                kept = [(k, v) for k, v in kept if k != b'access-control-expose-headers']
                kept = merged(kept, [(b'access-control-allow-origin', origin.encode()), (b'access-control-expose-headers', EXPOSED.encode()), (b'vary', b'Origin')])
                message = dict(message, status=status, headers=kept)
            await send(message)
        return wrapped
