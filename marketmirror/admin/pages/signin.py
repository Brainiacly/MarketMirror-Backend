# /marketmirror/admin/pages/signin.py
"""Administrative Authentication: SIGN IN with username and password, then VERIFY an authenticator code or USE RECOVERY CODE."""
import secrets
import time
from html import escape
from fastapi import HTTPException, Request
from fastapi.responses import RedirectResponse
from marketmirror.security import auth, enrollment, recovery_codes
from marketmirror.admin import ui
from marketmirror.admin.context import COOKIE

PENDING = 'mm_admin_pending'
PENDING_SECONDS = 300
DOCS = ('Authenticator.txt', 'Email.txt', 'ServerSetup.txt', 'Installation.txt')


def qr_svg(link):
    """Inline QR code for the authenticator setup link; the setup key is always shown as well."""
    try:
        import segno
    except ImportError:  # segno missing: the key and the link still work
        return ''
    svg = segno.make(link, error='m').svg_inline(scale=5, border=2, dark='#102d44', light='#ffffff')
    return f'<figure class="qr" role="img" aria-label="QR code to add Market Mirror to an authenticator app">{svg}<figcaption>Scan with your authenticator app</figcaption></figure>'



def register(router, ctx):
    pending = {}  # token -> (username, expires, attempts, setup key or None, recovery codes or None); the password is never kept

    ART = ('<figure class="signin-art" id="signinArt" aria-hidden="true"><svg viewBox="0 0 260 260" width="260" height="260" focusable="false">'
           '<circle cx="130" cy="130" r="122" fill="var(--surface-blue, #eaf3fd)"/>'
           '<path d="M60 128 130 72l70 56v74a8 8 0 0 1-8 8H68a8 8 0 0 1-8-8z" fill="var(--surface, #fff)" stroke="var(--navy, #123e6e)" stroke-width="6" stroke-linejoin="round"/>'
           '<path d="M44 136 130 64l86 72" fill="none" stroke="var(--navy, #123e6e)" stroke-width="10" stroke-linecap="round" stroke-linejoin="round"/>'
           '<rect x="112" y="160" width="36" height="50" rx="4" fill="var(--blue, #175ca7)"/><rect x="78" y="140" width="24" height="22" rx="3" fill="var(--gold, #d7ab59)"/>'
           '<rect x="158" y="140" width="24" height="22" rx="3" fill="var(--gold, #d7ab59)"/>'
           '<g transform="translate(176 158) rotate(-12)"><circle r="40" fill="var(--gold, #d7ab59)" stroke="#9a6b16" stroke-width="5"/>'
           '<circle r="30" fill="none" stroke="#fff3c4" stroke-width="3"/><text y="16" text-anchor="middle" font-size="46" font-weight="800" font-family="system-ui, sans-serif" fill="#5c3d06">$</text></g>'
           '</svg></figure>')

    def signin_page(body, status=200, title='Administrator sign-in'):
        return ctx.page(title, f'<div class="signin-layout"><section class="card narrow">{body}</section>{ART}</div>', status=status)

    def password_form(note=''):
        return signin_page(('<div class="card-head"><h1>Administrator sign-in</h1><p>Enter your username and password. A code from your authenticator app comes next.</p></div>'
                            f'{note}<form method="post" action="/admin/login" class="stack">'
                            + ui.field('Username', '<input name="username" autocomplete="username" required>')
                            + ui.field('Password', '<input name="password" type="password" autocomplete="current-password" required>')
                            + ui.actions('<button class="btn btn-primary">Sign in</button>', f'<a class="btn btn-secondary" href="{escape(ui.public_site())}">Cancel</a>') + '</form>'),
                           status=401 if note else 200)

    def code_form(recovery=False, note=''):
        label = 'One-time recovery code' if recovery else 'Authenticator code'
        pattern = '[A-Za-z0-9]{4}-?[A-Za-z0-9]{4}-?[A-Za-z0-9]{4}' if recovery else '[0-9]{6}'
        other = ('<a href="/admin/login/verify">Use authenticator code</a>' if recovery else '<a href="/admin/login/verify?recovery=1">Use recovery code</a>')
        return signin_page(('<div class="card-head"><h1>Two-factor code</h1>'
                            f'<p>Enter the {"recovery code you saved" if recovery else "6-digit code from your authenticator app"}.</p></div>'
                            f'{note}<form method="post" action="/admin/login/verify" class="stack">'
                            + ui.field(label, f'<input name="code" autocomplete="one-time-code" inputmode="{"text" if recovery else "numeric"}" pattern="{pattern}" maxlength="14" required autofocus>')
                            + ui.actions('<button class="btn btn-primary">Verify</button>', '<a class="btn btn-secondary" href="/admin/login/cancel">Cancel</a>')
                            + f'<p class="note">{other}</p></form>'), status=401 if note else 200, title='Two-factor code')

    def pending_user(request):
        token = request.cookies.get(PENDING, '')
        entry = pending.get(token)
        if not entry or entry[1] < time.monotonic():
            pending.pop(token, None)
            return None, token
        return entry, token

    @router.get('/admin/login')
    def signin(request: Request):
        if ctx.session(request):
            return RedirectResponse('/admin', 303)
        return password_form()

    @router.post('/admin/login')
    async def login(request: Request):
        data = await ctx.fields(request)
        username = data.get('username', '')
        if 'code' in data:  # both steps in one request (scripts and older bookmarks)
            token = auth.login(request.app.state.repo, username, data.get('password', ''), data.get('code', ''))
            if not token:
                return password_form(ui.message('Sign-in failed, or the account is locked for 15 minutes after 5 failed attempts.', 'error'))
            return signed_in(request, token)
        repo = request.app.state.repo
        if not auth.password_step(repo, username, data.get('password', '')):
            return password_form(ui.message('The username or password was not accepted. After 5 failed attempts, sign-in is locked for 15 minutes.', 'error'))
        # Checked after the password so the message never reveals which usernames exist.
        with repo.engine.connect() as c:
            status = enrollment.state(c, username)
        if status == 'expired':
            return password_form(ui.message('Your temporary password has expired. Ask another administrator to reset your sign-in.', 'error'))
        token = secrets.token_urlsafe(24)
        setup = status == 'setup'
        pending[token] = (username, time.monotonic() + PENDING_SECONDS * (3 if setup else 1), 0,
                          enrollment.new_secret() if setup else None, recovery_codes.generate() if setup else None)
        response = RedirectResponse('/admin/login/setup' if status == 'setup' else '/admin/login/verify', 303)
        response.set_cookie(PENDING, token, httponly=True, samesite='strict', secure=request.url.scheme == 'https', max_age=PENDING_SECONDS * 3, path='/admin/login')
        return response

    def setup_form(entry, note=''):
        """Figure 42: four steps on one page; Save new password and authenticator opens the dashboard."""
        username, key, codes = entry[0], entry[3], entry[4]
        grouped = ' '.join(key[i:i + 4] for i in range(0, len(key), 4))
        link = enrollment.setup_link(username, key)
        return signin_page(('<div class="card-head"><h1>First sign-in setup</h1>'
                            f'<p>Welcome, {escape(username)}. Choose your own password and set up your authenticator. This replaces your temporary password.</p></div>'
                            f'{note}<form method="post" action="/admin/login/setup" class="stack setup">'
                            '<section class="setup-step"><h2><span class="step-no">1</span>Choose your password</h2>'
                            f'<p class="hint">Use at least {auth.MINIMUM_PASSWORD} characters.</p><div class="fields two">'
                            + ui.field('New password', f'<input name="new" type="password" autocomplete="new-password" minlength="{auth.MINIMUM_PASSWORD}" maxlength="256" required>')
                            + ui.field('Type it again', f'<input name="confirm" type="password" autocomplete="new-password" minlength="{auth.MINIMUM_PASSWORD}" maxlength="256" required>') + '</div></section>'
                            '<section class="setup-step"><h2><span class="step-no">2</span>Add Market Mirror to your authenticator app</h2>'
                            '<p>In Microsoft Authenticator, Google Authenticator or a similar app, add an account and scan the QR code, or enter the setup key. On a phone, use Open in authenticator app.</p>'
                            '<div class="setup-pair">' + qr_svg(link) +
                            f'<div><dl class="facts"><dt>Account name</dt><dd>Market Mirror: {escape(username)}</dd><dt>Setup key</dt><dd><code id="setupKey">{escape(grouped)}</code></dd><dt>Type</dt><dd>Time based</dd></dl>'
                            + ui.actions('<button class="btn btn-secondary" type="button" data-copy="setupKey">Copy key</button>', f'<a class="btn btn-secondary" href="{escape(link)}">Open in authenticator app</a>') + '</div></div></section>'
                            + '<section class="setup-step"><h2><span class="step-no">3</span>Confirm with a code</h2><div class="code-field">'
                            + ui.field('6-digit code from the app', '<input name="code" autocomplete="one-time-code" inputmode="numeric" pattern="[0-9]{6}" maxlength="6" required>') + '</div></section>'
                            + '<section class="setup-step"><h2><span class="step-no">4</span>Save your recovery codes</h2>'
                            '<p>Each code works once if you lose your phone. Store them somewhere safe; they are not shown again.</p>'
                            '<ul class="codes">' + ''.join(f'<li><code>{escape(code)}</code></li>' for code in codes) + '</ul>'
                            + f'<pre id="codes" class="visually-hidden">{escape(chr(10).join(codes))}</pre>'
                            + ui.actions('<button class="btn btn-secondary" type="button" data-copy="codes">Copy codes</button>')
                            + '<label class="check"><input type="checkbox" name="saved" value="1" required> I saved my recovery codes</label></section>'
                            + ui.actions('<button class="btn btn-primary">Save new password and authenticator</button>', '<a class="btn btn-secondary" href="/admin/login/cancel">Cancel</a>') + '</form>'),
                           status=422 if note else 200, title='First sign-in setup')

    @router.get('/admin/login/setup')
    def setup_page(request: Request):
        entry, _ = pending_user(request)
        if not entry or not entry[3]:
            return RedirectResponse('/admin/login', 303)
        return setup_form(entry)

    @router.post('/admin/login/setup')
    async def setup(request: Request):
        data = await ctx.fields(request)
        entry, token = pending_user(request)
        if not entry or not entry[3]:
            return password_form(ui.message('The setup step timed out. Sign in with your temporary password again.', 'error'))
        try:
            session, _ = enrollment.complete(request.app.state.repo, entry[0], data.get('new', ''), data.get('confirm', ''), entry[3], data.get('code', ''),
                                             entry[4], saved=data.get('saved') == '1')
        except ValueError as error:
            return setup_form(entry, ui.message(str(error), 'error'))
        pending.pop(token, None)
        response = RedirectResponse('/admin', 303)
        response.set_cookie(COOKIE, session, httponly=True, samesite='strict', secure=request.url.scheme == 'https', max_age=int(auth.LONGEST.total_seconds()))
        response.delete_cookie(PENDING, path='/admin/login')
        return response

    @router.get('/admin/login/verify')
    def verify_page(request: Request, recovery: str = ''):
        entry, _ = pending_user(request)
        if not entry or entry[3]:
            return RedirectResponse('/admin/login', 303)
        return code_form(recovery == '1')

    @router.post('/admin/login/verify')
    async def verify(request: Request):
        data = await ctx.fields(request)
        entry, token = pending_user(request)
        if not entry or entry[3]:
            return password_form(ui.message('The sign-in step timed out. Enter your password again.', 'error'))
        session = auth.code_step(request.app.state.repo, entry[0], data.get('code', ''))
        if not session:
            attempts = entry[2] + 1
            if attempts >= 3:
                pending.pop(token, None)
                return password_form(ui.message('The code was not accepted 3 times. Enter your password again.', 'error'))
            pending[token] = (entry[0], entry[1], attempts, None)
            recovery = '-' in data.get('code', '') or len(data.get('code', '')) > 6
            return code_form(recovery, ui.message('The code was not accepted. Wait for a new code and try again.', 'error'))
        pending.pop(token, None)
        return signed_in(request, session)

    @router.get('/admin/login/cancel')
    def cancel(request: Request):
        pending.pop(request.cookies.get(PENDING, ''), None)
        response = RedirectResponse(ui.public_site(), 303)
        response.delete_cookie(PENDING, path='/admin/login')
        return response

    def signed_in(request, token):
        response = RedirectResponse('/admin', 303)
        response.set_cookie(COOKIE, token, httponly=True, samesite='strict', secure=request.url.scheme == 'https', max_age=int(auth.LONGEST.total_seconds()))
        response.delete_cookie(PENDING, path='/admin/login')
        return response

    @router.get('/admin/signout')
    def signout_page(request: Request):
        # The public site's Sign out link (top-right corner) comes here; signing out needs this page's form token.
        row = ctx.session(request)
        if not row:
            return RedirectResponse(ui.public_site() + '?admin=0', 303)
        body = ui.card('Sign out?', '<p>You are signed in to Market Mirror Admin. Sign out here, then go back to the main site.</p>'
                       + ui.actions(ui.form('logout', row['csrf'], 'Sign out', ui.hidden(next='site')), '<a class="btn btn-secondary" href="/admin">Admin site</a>'), 'signout')
        return ctx.page('Sign out', body, row)

    @router.post('/admin/logout')
    async def logout(request: Request):
        _, data = await ctx.protected(request)
        auth.logout(request.app.state.repo, request.cookies.get(COOKIE))
        # Every Sign out tells the main site you have signed out, so its footer goes back to Admin sign in.
        response = RedirectResponse(ui.public_site() + '?admin=0', 303)
        response.delete_cookie(COOKIE)
        return response

    @router.get('/admin/instructions/{name}')
    def instructions(name: str, request: Request):
        row = ctx.require(request)
        path = ctx.root / 'docs' / name
        if name not in DOCS or not path.is_file():
            raise HTTPException(404, 'Instructions not found')
        return ctx.page(name, ui.heading(name) + ui.card(name, ui.output('guide', path.read_text(encoding='utf-8'), name)), row, active='settings')
