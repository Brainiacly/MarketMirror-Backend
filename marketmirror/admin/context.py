# /marketmirror/admin/context.py
"""What every administrator page needs: the signed-in session, form fields with the CSRF check,
the page frame, and the background job runner (one data or model job at a time)."""
import os
import re
import secrets
import subprocess
import sys
import time
from threading import Lock
from urllib.parse import parse_qs
from fastapi import HTTPException
from fastapi.responses import RedirectResponse
from filelock import FileLock, Timeout
from marketmirror.security import auth
from marketmirror.operations import automation
from marketmirror.admin import ui

COOKIE = 'mm_admin'
LOGS = {'jobs': ('admin-jobs.log', 'Administrator jobs'), 'scheduled': ('pipeline.log', 'Scheduled updates'),
        'tests': ('test-history.log', 'Test history'), 'manual-tests': ('admin-run.txt', 'Latest test run')}


PROGRESS = re.compile(r'^(Epoch|Testing|Step|Source|Downloading|Checking)\D*?(\d+)\s*(?:/|of)\s*(\d+)')


def progress_of(log):
    """How far the running job has got, 0 to 1, from the last numbered line in its log (Epoch 120/1000, Testing 2/5,
    Step 3 of 7); None when the log has no numbered lines yet. Training fills the first 85%, testing the rest."""
    for line in reversed(log.splitlines()):
        m = PROGRESS.match(line.strip())
        if not m:
            continue
        done, total = int(m.group(2)), max(1, int(m.group(3)))
        part = min(1.0, done / total)
        if m.group(1) == 'Epoch':
            return round(part * .85, 4)
        if m.group(1) == 'Testing':
            return round(.85 + part * .15, 4) if 'Epoch ' in log else round(part, 4)
        return round(part, 4)
    return None


class Context:
    def __init__(self, root):
        self.root = root
        self.reports = root / 'runtime' / 'quality'
        self.lock = Lock()
        self.jobs = {}

    # ---------- pages ----------
    def page(self, title, body, row=None, status=200, active=None):
        return ui.page(self.root, title, body, row, status, active)

    @staticmethod
    def same_site(request, fallback):
        """The administrator page the request came from, so an action returns the user to where they were."""
        referer, base = request.headers.get('referer', ''), str(request.base_url).rstrip('/')
        path = referer[len(base):].split('#')[0] if referer.startswith(base + '/admin') else ''
        return path or fallback

    @staticmethod
    def back(path):
        return RedirectResponse(path, 303)

    # ---------- session and forms ----------
    def session(self, request):
        return auth.session(request.app.state.repo, request.cookies.get(COOKIE))

    def require(self, request):
        row = self.session(request)
        if not row:
            raise HTTPException(401, 'Administrator sign-in required')
        return row

    @staticmethod
    async def fields(request):
        raw = await request.body()
        if len(raw) > 8192:
            raise HTTPException(400, 'Request too large')
        return {k: v[0] for k, v in parse_qs(raw.decode('utf-8', errors='replace'), keep_blank_values=True).items()}

    async def protected(self, request):
        row = self.require(request)
        data = await self.fields(request)
        if not secrets.compare_digest(data.get('token', ''), row['csrf']):
            raise HTTPException(403, 'This form has expired. Reload the page and try again.')
        return row, data

    @staticmethod
    def verify_security(repo, row, data):
        """Sensitive actions ask for the password and a fresh code again."""
        token = auth.login(repo, row['username'], data.get('password', ''), data.get('code', ''))
        if not token:
            raise HTTPException(403, 'The password or code was not accepted. Wait for a new authenticator code and try again.')
        auth.logout(repo, token)

    # ---------- background jobs ----------
    def running(self, kind='job'):
        job = self.jobs.get(kind)
        return job if job and job['process'].poll() is None else None

    def pipeline_locked(self):
        (self.root / 'runtime').mkdir(parents=True, exist_ok=True)
        try:
            with FileLock(str(self.root / 'runtime' / 'model-pipeline.lock'), timeout=0):
                return False
        except Timeout:
            return True

    def busy(self):
        return bool(self.running() or self.pipeline_locked())

    def start_job(self, label, args, stoppable=False):
        with self.lock:
            if self.busy():
                raise HTTPException(409, 'Another data or model job is running. Wait for it to finish, then try again.')
            self.reports.mkdir(parents=True, exist_ok=True)
            env = dict(os.environ, PYTHONUNBUFFERED='1', PYTHONIOENCODING='utf-8')
            marker = None
            if stoppable:
                marker = self.reports / f'stop-{secrets.token_hex(8)}.flag'
                env['MM_TRAIN_STOP_FILE'] = str(marker.resolve())
            with (self.reports / LOGS['jobs'][0]).open('a', encoding='utf-8') as out:
                out.write(f'\n=== {label} started {automation.utcnow().isoformat()} ===\n')
                out.flush()
                process = subprocess.Popen([sys.executable, '-u', '-m', 'marketmirror.operations.pipeline_cli', *args],
                                           cwd=self.root, env=env, stdout=out, stderr=subprocess.STDOUT)
            self.jobs['job'] = {'process': process, 'label': label, 'started': time.monotonic(), 'marker': marker}

    def stop_job(self):
        with self.lock:
            current = self.running()
            if not current or not current['marker']:
                raise HTTPException(409, 'No job that can be stopped is running.')
            current['marker'].touch()

    def start_tests(self):
        with self.lock:
            if self.running('tests'):
                raise HTTPException(409, 'The tests are already running.')
            self.reports.mkdir(parents=True, exist_ok=True)
            env = dict(os.environ, PYTHONUNBUFFERED='1', PYTHONIOENCODING='utf-8', MM_TEST_RUN_KIND='manual', MM_TEST_MODE='full',
                       MM_DISABLED_TESTS='', MM_DISABLED_JS_TESTS='', MM_ENFORCE_PYTHON_COVERAGE='false', MM_ENFORCE_JS_COVERAGE='false',
                       MM_REQUIRE_ACCEPTANCE='false')
            with (self.reports / LOGS['manual-tests'][0]).open('w', encoding='utf-8') as out:
                process = subprocess.Popen([sys.executable, '-u', str(self.root / 'start.py'), '--test-only'],
                                           cwd=self.root, env=env, stdout=out, stderr=subprocess.STDOUT)
            self.jobs['tests'] = {'process': process, 'label': 'Tests', 'started': time.monotonic(), 'marker': None}

    def tail(self, name, size=6000):
        path = self.reports / LOGS[name][0]
        if not path.is_file():
            return 'Nothing recorded yet.'
        with path.open('rb') as f:
            f.seek(max(0, path.stat().st_size - size))
            return f.read().decode('utf-8', errors='replace')

    def job_status(self):
        job = self.running()
        if job:
            log = self.tail('jobs', 3000)
            return {'running': True, 'label': f"In progress: {job['label']} ({int(time.monotonic() - job['started'])} seconds so far)", 'log': log,
                    'title': job['label'], 'progress': progress_of(log), 'seconds': int(time.monotonic() - job['started'])}
        last = self.jobs.get('job')
        label = 'No job is running.'
        if last:
            label = f"Last job: {last['label']} — " + ('completed successfully.' if last['process'].returncode == 0 else 'stopped or failed. See the output below.')
        return {'running': False, 'label': label, 'log': self.tail('jobs', 3000)}

    def job_panel(self, row):
        status = self.job_status()
        stop = ui.form('job/stop', row['csrf'], 'Stop job', style='danger',
                       confirm=('Stop the current job?', 'The job stops safely at its next checkpoint. Data and models already in use are not changed.', 'Stop job', True)) if status['running'] else ''
        return (f'<section class="card" id="job" data-job-url="/admin/job" data-running="{str(status["running"]).lower()}">'
                f'<div class="card-head"><h2>Operation output</h2><p id="job-label" role="status" aria-live="polite">{ui.escape(status["label"])}</p></div>'
                f'{ui.output("job-log", status["log"], "Progress and messages")}{ui.actions(stop) if stop else ""}</section>')
