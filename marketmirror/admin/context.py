# /marketmirror/admin/context.py
"""What every administrator page needs: the signed-in session, form fields with the CSRF check, the page frame, and the background job runner (data updates alone; training and testing side by side within the job limit and the memory ceiling)."""
import os
import json
import re
import secrets
import subprocess
import sys
import time
from contextvars import ContextVar
from pathlib import Path
from threading import RLock, Thread
from urllib.parse import parse_qs
from fastapi import HTTPException
from fastapi.responses import RedirectResponse
from filelock import FileLock, Timeout
from marketmirror.security import auth
from marketmirror.operations import automation
from marketmirror.admin import ui

# The admin page a button was pressed on; after the action the administrator goes back to that same page (admin.mjs restores the scroll).
CAME_FROM = ContextVar('came_from', default='')
# Largest signed-in form, under nginx's client_max_body_size 64k for the admin (docs/nginx-marketmirror-api.conf).
SIGNED_IN_LIMIT = 60_000

COOKIE = 'mm_admin'
LOGS = {'jobs': ('admin-jobs.log', 'Administrator jobs'), 'scheduled': ('pipeline.log', 'Scheduled updates'),
        'tests': ('test-history.log', 'Test history'), 'manual-tests': ('admin-run.txt', 'Latest test run')}


PROGRESS = re.compile(r'^(Epoch|Testing|Step|Source|Downloading|Checking)\D*?(\d+)\s*(?:/|of)\s*(\d+)')


def phase_of(title, log):
    """What the running job is doing now: a training job switches to testing when its log says testing started."""
    section = log[log.rfind('=== '):] if '=== ' in log else log
    started = section.rfind('Model testing started: ')
    if started >= 0 and section.rfind('Training started') < started:
        version = section[started + len('Model testing started: '):].split()[0][:8]
        stage = re.findall(r'^Testing (\d)/5', section[started:], re.M)
        return f'Testing model {version}' + (f' · step {stage[-1]} of 5' if stage else ''), 'testing'
    if 'Data update' in title:
        return title, 'data'
    return title, 'testing' if 'test' in title.lower() and 'train' not in title.lower() else 'training'


def testing_part(line):
    """How far a test has got from one of its lines, 0 to 1: "Testing 3/5" means step 3 has started, and step 3's downturn refit and earlier periods fill it in order, so the bar never moves back."""
    refit = re.match(r'Testing 3/5: downturn refit epoch (\d+) of (\d+)', line)
    if refit:
        return (2 + .5 * min(1.0, int(refit.group(1)) / max(1, int(refit.group(2))))) / 5
    period = re.match(r'Testing 3/5: past period (\d+) of (\d+)(?: refit epoch (\d+) of (\d+))?', line)
    if period:
        inside = min(1.0, int(period.group(3)) / max(1, int(period.group(4)))) if period.group(3) else 0.0  # how far this period's refit has got
        return (2.5 + .5 * (int(period.group(1)) - 1 + inside) / max(1, int(period.group(2)))) / 5
    step = re.match(r'Testing (\d+)/(\d+)', line)
    if step:
        return min(1.0, (int(step.group(1)) - 1) / max(1, int(step.group(2))))
    return None


def twin_part(line, periods):
    """How far the hybrid twin's step-3 retraining has got, on the same scale as testing_part: its downturn copy fills the first half, its earlier periods the second."""
    if not line.startswith('TwinRefit '):
        return None
    try:
        _, label, data = line.split(' ', 2)
        epoch, total = json.loads(data)[:2]
        inside = min(1.0, int(epoch) / max(1, int(total)))
    except (ValueError, TypeError):
        return None
    if label == 'downturn':
        return (2 + .5 * inside) / 5
    if label.isdigit():
        return (2.5 + .5 * (int(label) - 1 + inside) / max(1, periods)) / 5
    return None


def start_marks(log):
    """The newest "Start k of N" lines of the model and of its twin, wherever they are in the log, as lines the progress reader understands."""
    lines = []
    for pattern in (r'^Start \d+ of \d+:.*$', r'^Hybrid twin: Start \d+ of \d+:.*$'):
        found = re.findall(pattern, log, re.M)
        if found:
            lines.append(found[-1])
    return ('\n'.join(lines) + '\n') if lines else ''


def training_part(log, done, total):
    """How far a training has got, 0 to 1. The model and its hybrid twin train side by side, so the bar follows whichever is behind;
    either one that has stopped (early or at its last epoch) counts as done, so the bar keeps moving while the other finishes."""
    training = log.split('Model testing started')[0]
    # With an average of starts the model trains once per start ("Start 2 of 5"), so each start fills its share of the bar.
    starts = re.findall(r'^Start (\d+) of (\d+):', training, re.M)
    count = int(starts[-1][1]) if starts else 1
    before = int(starts[-1][0]) - 1 if starts else 0
    current = training[training.rfind(f'Start {before + 1} of {count}:'):] if starts else training
    lstm_done = bool(re.search(r'^(Stopped after|Completed all epochs)', current, re.M)) or 'Average of ' in training and ' starts ready' in training
    lstm = (before + (1.0 if lstm_done else min(1.0, done / max(1, total)))) / count
    twins = re.findall(r'^TwinEpoch (\{.*\})\s*$', training, re.M)
    if not twins:
        return lstm
    if 'Hybrid twin trained' in training or 'Hybrid twin not trained' in training or (count == 1 and re.search(r'^Hybrid twin: (Stopped after|Completed all epochs|Administrator requested stop)', training, re.M)):
        return lstm
    try:
        epochs = [int(json.loads(t).get('epoch') or 0) for t in twins]
    except (ValueError, TypeError, AttributeError):
        return lstm
    # The twin says which of its starts it is on; its last epoch count belongs to that start.
    twin_starts = re.findall(r'^Hybrid twin: Start (\d+) of (\d+):', training, re.M)
    if twin_starts:
        twin = (int(twin_starts[-1][0]) - 1 + min(1.0, epochs[-1] / max(1, total))) / count
        return min(lstm, twin)
    # Older logs without those lines: its epoch count starting again marks its next start.
    restarts = sum(1 for a, b in zip(epochs, epochs[1:]) if b < a)
    finished = len(re.findall(r'^Hybrid twin: (?:Stopped after|Completed all epochs)', training, re.M))
    if finished > restarts:
        twin = min(finished, count) / count
    else:
        twin = (restarts + min(1.0, epochs[-1] / max(1, total))) / count
    return min(lstm, twin)


def progress_of(log, trained=None):
    """How far the running job has got, 0 to 1, from the last numbered line in its log (Epoch 120/1000, Testing 2/5, Step 3 of 7); None when the log has no numbered lines yet.
    In test step 3 the model and its hybrid twin retrain side by side; the bar follows whichever is behind, so it moves steadily and never jumps when the slower one finishes.
    trained says whether this job trained a model before testing it (the test then fills the last 15%); left out, the log is read for training epochs."""
    if trained is None:
        trained = bool(re.search(r'^Epoch \d+/\d+:', log.split('Model testing started')[0], re.M))
    twin, periods = None, 4
    found = re.findall(r'^Testing 3/5: past period \d+ of (\d+)', log, re.M)
    if found:
        periods = int(found[-1])
    stage_start = log.rfind('Testing 3/5')
    for line in reversed(log.splitlines()):
        line = line.strip()
        if twin is None and line.startswith('TwinRefit '):
            twin = twin_part(line, periods)
            continue
        test = testing_part(line)
        if test is not None:
            if twin is not None and 2 / 5 <= test <= 3 / 5 and stage_start >= 0 and log.find('Testing 4/5', stage_start) < 0:
                test = min(test, twin)
            return round(.85 + test * .15, 4) if trained else round(test, 4)
        m = PROGRESS.match(line)
        if not m:
            continue
        done, total = int(m.group(2)), max(1, int(m.group(3)))
        part = min(1.0, done / total)
        return round(training_part(log, done, total) * .85, 4) if m.group(1) == 'Epoch' else round(part, 4)
    return None


# How the time of a Train and test job is really spent: the training is about a sixth; in the test, steps 1, 2, 4 and 5 take moments and step 3
# (the downturn copy, then four earlier periods, each a full retraining) takes nearly all of it. The bar keeps its own scale; these only turn it into time.
TRAIN_SHARE = 0.2
TEST_BAR = (0.0, 0.4, 0.5, 0.6, 1.0)
TEST_TIME = (0.0, 0.02, 0.2, 0.97, 1.0)


def time_done(bar, trained):
    """The share of a job's running time already spent, from its progress bar value (0 to 1)."""
    import numpy as np
    if bar is None:
        return None
    if not trained:
        return float(np.interp(bar, TEST_BAR, TEST_TIME))
    if bar <= .85:
        return TRAIN_SHARE * bar / .85
    return TRAIN_SHARE + (1 - TRAIN_SHARE) * float(np.interp((bar - .85) / .15, TEST_BAR, TEST_TIME))


def seconds_left(bar, seconds, trained, phase=''):
    """A rough time to finish from how long the job has run and how far it has got; None until there is enough to go on."""
    share = bar if phase == 'data' else time_done(bar, trained)
    if share is None or share < .003 or seconds < 60:
        return None
    return max(0, int(seconds * (1 - share) / share))


def stop_button(token, title, job=None):
    """The Stop button, named for what it stops, with the consequence in the confirm box. With several jobs running, it names the job it stops."""
    text = title.lower()
    extra = ui.hidden(job=job) if job else ''
    if text.startswith('testing model') or ('test' in text and 'train' not in text):
        return ui.form('job/stop', token, 'Stop testing', extra, style='danger',
                       confirm=('Stop testing?', 'The test stops at its next step. No score is saved, and the model stays exactly as it was so you can test it again.', 'Stop testing', True))
    if 'train' in text:
        return ui.form('job/stop', token, 'Stop training', extra, style='danger',
                       confirm=('Stop and discard this training run?', 'Training stops at the next epoch, and this run\'s partial model and checkpoints are deleted. '
                                'No candidate is saved and no test runs. Models already saved and the model in use are not changed.', 'Stop and discard', True))
    return ui.form('job/stop', token, 'Stop download', extra, style='danger',
                   confirm=('Stop the download?', 'The download stops safely. Data already verified stays in use.', 'Stop download', True))


DEFAULT_PARALLEL = 2
SAVED_WAIT = 900  # seconds a saved website waits for its restart before it carries on by itself
MAX_PARALLEL = 32  # the 85% RAM ceiling still holds extra jobs in the queue, however many slots are allowed


class Context:
    SAVED_WAIT = SAVED_WAIT
    def __init__(self, root):
        self.root = root
        self.reports = root / 'runtime' / 'quality'
        self.lock = RLock()
        self.jobs = {}
        self.queue = []
        self.last = None
        self.repo = None
        self.watcher = None
        self.memory = None
        self.closed = False
        self.last_job_id = None
        self.saving = False  # True from "save and restart" until the website restarts: nothing new starts
        ui.job_running = lambda: bool(self.active())  # the job bar is drawn already showing while a job runs

    def close(self):
        """The app is shutting down: forget waiting jobs and let the memory watcher stop, so nothing queued starts afterwards."""
        with self.lock:
            self.closed = True
            self.queue.clear()

    # ---------- pages ----------
    def page(self, title, body, row=None, status=200, active=None):
        from marketmirror.web import page_items
        shows = 'both'
        if row and self.repo is not None:
            try:
                from marketmirror.operations import automation
                shows = (automation.load(self.repo, 'admin_sidebar') or {}).get('show', 'both')
            except Exception:
                shows = 'both'
        return ui.page(self.root, title, body, row, status, active, logo=page_items.logo(self.repo) if self.repo is not None else None, sidebar_shows=shows)

    @staticmethod
    def same_site(request, fallback):
        """The administrator page the request came from, so an action returns the user to where they were."""
        referer, base = request.headers.get('referer', ''), str(request.base_url).rstrip('/')
        path = referer[len(base):].split('#')[0] if referer.startswith(base + '/admin') else ''
        return path or fallback

    @staticmethod
    def back(path, stay=True):
        """After a button: back to the page it was pressed on (stay), else to path. A page that no longer exists, like a deleted model, passes stay=False."""
        came = CAME_FROM.get() if stay else ''
        return RedirectResponse(came or path, 303)

    # ---------- session and forms ----------
    def session(self, request):
        row = auth.session(request.app.state.repo, request.cookies.get(COOKIE))
        if row and request.url.path not in self.BACKGROUND:
            auth.touch(request.app.state.repo, request.cookies.get(COOKIE))
        return row

    # Requests the page makes by itself while it is open; they do not count as the administrator being active.
    BACKGROUND = ('/admin/job',)

    def require(self, request):
        row = self.session(request)
        if not row:
            raise HTTPException(401, 'Administrator sign-in required')
        # The job watcher needs the database to carry on a settings search after a restart; any signed-in page hands it over.
        if self.repo is None:
            self.repo = getattr(getattr(request.app, 'state', None), 'repo', None)
        # How many revisions wait for a decision: the sidebar shows Held revisions only then.
        try:
            from sqlalchemy import select, func
            from marketmirror.database.design import observation_revisions as rev, held_backfills as hb
            repo = request.app.state.repo
            row = dict(row, held=sum(repo.rows(select(func.count().label('n')).select_from(t).where(t.c.outcome == 'pending'))[0]['n'] for t in (rev, hb)))
        except Exception:
            row = dict(row, held=0)
        return row

    @staticmethod
    async def fields(request, limit=8192):
        # Sign-in forms stay small; signed-in forms may be larger (changed starting values), just under the web server's 64 KB cap.
        raw = await request.body()
        if len(raw) > limit:
            raise HTTPException(400, 'This form is too large to send. If you changed many starting values, change fewer at a time.')
        return {k: v[0] for k, v in parse_qs(raw.decode('utf-8', errors='replace'), keep_blank_values=True).items()}

    async def protected(self, request):
        row = self.require(request)
        data = await self.fields(request, SIGNED_IN_LIMIT)
        if not secrets.compare_digest(data.get('token', ''), row['csrf']):
            raise HTTPException(403, 'This form has expired. Reload the page and try again.')
        referer, base = request.headers.get('referer', ''), str(request.base_url).rstrip('/')
        path = referer[len(base):].split('#')[0] if referer.startswith(base + '/admin') else ''
        CAME_FROM.set(path if path.startswith('/admin') and not path.startswith('/admin/login') else '')
        return row, data

    @staticmethod
    def verify_security(repo, row, data):
        """Sensitive actions ask for the password and a fresh code again."""
        token = auth.login(repo, row['username'], data.get('password', ''), data.get('code', ''))
        if not token:
            raise HTTPException(403, 'The password or code was not accepted. Wait for a new authenticator code and try again.')
        auth.logout(repo, token)

    # ---------- background jobs ----------
    # Data updates run alone. Training and testing jobs run side by side, up to the limit set in Settings and while server RAM stays under the 85% ceiling;
    # any others wait in a queue and start by themselves. A watcher pauses or safely stops the newest model job if memory nears the ceiling.
    WATCH_SECONDS = 2
    KEEP_JOB_LOGS = 12

    @staticmethod
    def kind_of(args):
        return 'data' if args[0] in ('update', 'indicators', 'publish') else 'train' if args[0] == 'train' else 'test'

    def parallel_limit(self):
        """Settings > Jobs: how many training and testing jobs may run at once (1 to 6, 2 if never set)."""
        try:
            value = int((automation.load(self.repo, 'job_limits') or {}).get('max_parallel', DEFAULT_PARALLEL)) if self.repo is not None else DEFAULT_PARALLEL
        except Exception:
            value = DEFAULT_PARALLEL
        return max(1, min(MAX_PARALLEL, value))

    def active(self, kinds=('data', 'train', 'test')):
        """Running data and model jobs, oldest first."""
        return [j for j in self.jobs.values() if isinstance(j, dict) and j.get('kind') in kinds and j['process'].poll() is None]

    def running(self, kind='job'):
        if kind != 'job':
            job = self.jobs.get(kind)
            return job if job and job['process'].poll() is None else None
        now = self.active()
        return now[-1] if now else None

    def pipeline_locked(self):
        """True while the data lane or any model job lock is held, including jobs started outside this page (the scheduled worker)."""
        from marketmirror.operations.pipeline import model_jobs_running
        (self.root / 'runtime').mkdir(parents=True, exist_ok=True)
        try:
            with FileLock(str(self.root / 'runtime' / 'model-pipeline.lock'), timeout=0):
                pass
        except Timeout:
            return True
        return bool(model_jobs_running(self.root / 'runtime' / 'jobs'))

    def data_lane_locked(self):
        try:
            with FileLock(str(self.root / 'runtime' / 'model-pipeline.lock'), timeout=0):
                return False
        except Timeout:
            return True

    def busy(self):
        return bool(self.active() or self.queue or self.pipeline_locked())

    def model_busy(self, version):
        """True when a running or queued job already works on this model."""
        return any(j.get('model') == version for j in self.active(('test',)) + self.queue)

    def testing_now(self, job):
        """The model a training job is testing now (its automatic test), or None. The whole log is read once, then only what is new, so the
        test is still recognised after thousands of lines of test output have pushed its first line out of view."""
        import re as _re
        try:
            with open(job['log'], 'rb') as f:
                start = max(0, job.get('scan_at', 0) - 200)
                f.seek(start)
                chunk = f.read()
        except (OSError, KeyError, TypeError):
            return job.get('testing')
        job['scan_at'] = start + len(chunk)
        text = chunk.decode('utf-8', errors='replace')
        began = text.rfind('Model testing started: ')
        ended = max(text.rfind('Model testing finished'), text.rfind('Training started'))
        if began > ended:
            found = _re.match(r'Model testing started: ([0-9a-f]{32})', text[began:])
            job['testing'] = found.group(1) if found else job.get('testing')
        elif ended >= 0:
            job['testing'] = None
        return job.get('testing')

    def testing_in_training(self):
        """Trainings that finished and are now testing their new model (the automatic test): [(job, model version)]."""
        out = []
        for j in self.active(('train',)):
            version = self.testing_now(j)
            if version:
                out.append((j, version))
        return out

    def using(self, version):
        """True when a running or queued job works on this model, including the automatic test at the end of a training."""
        jobs = self.active(('train', 'test')) + self.queue
        # A test names its model in its label ("Model tests for 6710cf64"); a clone names the model it was copied from ("clone of 6710cf64"), which it only reads.
        tested = lambda label: label.startswith(f'Model tests for {version[:8]}') or label.startswith(f'Testing model {version[:8]}')
        return (any(j.get('model') == version or tested(str(j.get('label', ''))) for j in jobs)
                or any(v == version for _, v in self.testing_in_training()))

    def model_lock_reason(self):
        """Why the Train and Test buttons are off: only a data update stops them. Full slots or high memory queue the job instead."""
        if self.active(('data',)) or self.data_lane_locked():
            return 'A data update is running. Training and testing start after it finishes.'
        return None

    def start_job(self, label, args, stoppable=False, repo=None):
        """Start a job now, or queue a training or testing job until a slot and memory are free. Returns 'started' or 'queued'."""
        if repo is not None:
            self.repo = repo
        kind = self.kind_of(args)
        model = args[1] if args[0] in ('test', 'check') and len(args) > 1 else None
        with self.lock:
            self.reap()
            if kind == 'data':
                if self.active() or self.queue or self.pipeline_locked():
                    raise HTTPException(409, 'Another data or model job is running. Data updates run alone; wait for training and testing to finish, then try again.')
                self.launch(label, args, stoppable, kind, model)
                return 'started'
            if self.active(('data',)) or self.data_lane_locked():
                raise HTTPException(409, 'A data update is running. Training and testing start after it finishes.')
            if model and self.model_busy(model):
                raise HTTPException(409, 'A job is already running or waiting for this model.')
            entry = {'label': label, 'args': args, 'stoppable': stoppable, 'kind': kind, 'model': model, 'id': secrets.token_hex(6), 'queued_at': time.monotonic()}
            self.last_job_id = entry['id']  # the settings search keeps this to follow its trial from queue to finish
            reason = self.wait_reason(kind)
            if reason or self.queue:
                entry['reason'] = reason or 'Waiting for the jobs queued before it.'
                self.queue.append(entry)
                self.watch()
                return 'queued'
            self.launch(label, args, stoppable, kind, model, entry['id'])
            self.watch()
            return 'started'

    def wait_reason(self, kind, mem=None):
        """Why a training or testing job cannot start yet, or None."""
        from marketmirror.operations import resources
        if len(self.active(('train', 'test'))) >= self.parallel_limit():
            return f'All {self.parallel_limit()} job slots are in use (Settings > Jobs).'
        if any(j.get('paused') for j in self.active(('train', 'test'))):
            return 'A job is paused because server memory is high.'
        mem = mem or resources.ram()
        if not resources.fits(self.root, kind, mem):
            return (f'Server memory is at {mem["percent"]:.0f}%; starting this job (about {resources.expected_mb(self.root, kind):,} MB) '
                    f'would pass the {resources.CEILING:.0f}% ceiling.')
        return None

    def start_background(self):
        """Started by the admin website when it really starts serving (not when the module is merely imported, as the visitor processes do):
        put back the jobs saved before a restart, and listen for the next save-and-restart command."""
        if getattr(self, 'background_started', False):
            return
        self.background_started = True
        self.resume_saved()
        self.watch_restarts()

    def forget_place(self, folder):
        import shutil
        path = Path(folder).resolve()
        base = (self.root / 'runtime' / 'resume').resolve()
        if path != base and path.is_relative_to(base):
            shutil.rmtree(path, ignore_errors=True)

    def save_for_restart(self, timeout=300):
        """Save and restart, step 1: ask every Train and Test job to save its place and stop, wait for them, and write down every job (running or
        waiting) so the website starts them again after it restarts. A data update is not stopped: the restart waits for it to finish."""
        import json
        from marketmirror.operations import resources
        folder = self.restart_folder()
        folder.mkdir(parents=True, exist_ok=True)
        with self.lock:
            self.reap()
            if self.active(('data',)):
                return {'ok': False, 'reason': 'A data update is running. Wait for it to finish (it takes minutes), then restart.'}
            self.saving = True
            self.saving_since = time.monotonic()
            (folder / 'suspend.flag').write_text('save and stop', encoding='utf-8')
            running = list(self.active(('train', 'test')))
            for job in running:
                if job.get('paused'):
                    resources.resume(job['process'].pid)  # a job paused for memory has to run to save its place
                    job['paused'] = False
            waiting = [dict(q) for q in self.queue]
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and any(j['process'].poll() is None for j in running):
            time.sleep(1)
        saved = [j for j in running if j['process'].poll() is not None]
        late = [j for j in running if j['process'].poll() is None]
        entries = [{'label': j['label'], 'args': j['args'], 'stoppable': j['stoppable'], 'kind': j['kind'], 'model': j['model'], 'id': j['id'],
                    'resume_dir': j.get('resume_dir'), 'saved': j['process'].returncode == 4} for j in running if j['process'].poll() in (4, None)]
        entries += [{k: q.get(k) for k in ('label', 'args', 'stoppable', 'kind', 'model', 'id', 'resume_dir')} for q in waiting]
        tmp = folder / 'resume.tmp'
        tmp.write_text(json.dumps({'at': automation.utcnow().isoformat(), 'jobs': entries}, indent=1), encoding='utf-8')
        tmp.replace(folder / 'resume.json')
        return {'ok': True, 'saved': len([j for j in saved if j['process'].returncode == 4]), 'finished': len([j for j in saved if j['process'].returncode != 4]),
                'late': len(late), 'waiting': len(waiting)}

    def resume_saved(self):
        """Save and restart, step 2 (right after the restart): put every saved job back in the queue with its own folder, so each carries on
        from where it saved. The watcher starts them as slots and memory allow."""
        import json
        folder = self.restart_folder()
        (folder / 'suspend.flag').unlink(missing_ok=True)
        path = folder / 'resume.json'
        try:
            saved = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return 0
        path.replace(folder / f'resumed-{int(time.time())}.json')
        for entry in saved.get('jobs') or []:
            if entry.get('kind') not in ('train', 'test') or not entry.get('args'):
                continue
            self.queue.append({'label': entry['label'], 'args': entry['args'], 'stoppable': entry.get('stoppable', True), 'kind': entry['kind'],
                               'model': entry.get('model'), 'id': entry.get('id') or secrets.token_hex(6), 'queued_at': time.monotonic(),
                               'resume_dir': entry.get('resume_dir'), 'reason': 'Carrying on after the server restart.'})
        if self.queue:
            self.watch()
        return len(self.queue)

    def watch_restarts(self):
        """Listens for the server's save-and-restart command (python3 -m marketmirror.operations.safe_restart), which asks through a file:
        saves every job, answers with what was saved, and then starts nothing new until the restart."""
        import json
        folder = self.restart_folder()

        def loop():
            while not self.closed:
                time.sleep(2)
                request = folder / 'request.json'
                if not request.exists():
                    continue
                try:
                    request.unlink()
                    result = self.save_for_restart()
                except Exception as exc:  # the command is told, so the restart can still go ahead
                    result = {'ok': False, 'reason': f'{type(exc).__name__}: {exc}'}
                try:
                    tmp = folder / 'ready.tmp'
                    tmp.write_text(json.dumps(dict(result, at=time.time())), encoding='utf-8')
                    tmp.replace(folder / 'ready.json')
                except OSError:
                    pass
        Thread(target=loop, name='restart-listener', daemon=True).start()

    def restart_folder(self):
        return self.root / 'runtime' / 'restart'

    def launch(self, label, args, stoppable, kind, model, ident=None, resume_dir=None):
        self.reports.mkdir(parents=True, exist_ok=True)
        ident = ident or secrets.token_hex(6)
        env = dict(os.environ, PYTHONUNBUFFERED='1', PYTHONIOENCODING='utf-8')
        if kind in ('train', 'test'):
            # Save and restart: every model job keeps its place in its own folder and watches one shared flag that asks it to save and stop.
            resume_dir = resume_dir or str(self.root / 'runtime' / 'resume' / ident)
            env['MM_RESUME_DIR'] = resume_dir
            env['MM_SUSPEND_FILE'] = str(self.restart_folder() / 'suspend.flag')
        marker = None
        if stoppable:
            marker = self.reports / f'stop-{secrets.token_hex(8)}.flag'
            env['MM_TRAIN_STOP_FILE'] = str(marker.resolve())
        log = self.reports / f'job-{ident}.log'
        with log.open('w', encoding='utf-8') as out:
            out.write(f'\n=== {label} started {automation.utcnow().isoformat()} ===\n')
            out.flush()
            process = subprocess.Popen([sys.executable, '-u', '-m', 'marketmirror.operations.pipeline_cli', *args],
                                       cwd=self.root, env=env, stdout=out, stderr=subprocess.STDOUT)
        self.jobs[ident] = {'id': ident, 'process': process, 'label': label, 'started': time.monotonic(), 'marker': marker, 'kind': kind,
                            'model': model, 'args': args, 'stoppable': stoppable, 'log': log, 'peak_mb': 0, 'paused': False, 'requeue': False, 'resume_dir': resume_dir}
        return ident

    def reap(self):
        """Finished jobs: copy their output into the shared job log, remember their memory peak, and put a job stopped for memory back in the queue."""
        from marketmirror.operations import resources
        for job in list(self.jobs.values()):
            if not isinstance(job, dict) or job.get('kind') not in ('data', 'train', 'test') or job.get('reaped') or job['process'].poll() is None:
                continue
            job['reaped'] = True
            text = self.read_log(job, None)
            try:
                with (self.reports / LOGS['jobs'][0]).open('a', encoding='utf-8') as out:
                    out.write(text)
            except OSError:
                pass
            if job['peak_mb'] and not job['requeue']:
                resources.remember_peak(self.root, job['kind'], job['peak_mb'])
            self.last = job
            if job['process'].returncode == 0 and job.get('resume_dir'):
                self.forget_place(job['resume_dir'])
            if job['requeue']:
                self.queue.insert(0, {'label': job['label'], 'args': job['args'], 'stoppable': job['stoppable'], 'kind': job['kind'], 'model': job['model'],
                                      'id': job['id'], 'queued_at': time.monotonic(), 'resume_dir': job.get('resume_dir'),
                                      'reason': 'Stopped safely because server memory reached the ceiling; it starts again when memory allows.'})
        finished = sorted((j for j in self.jobs.values() if isinstance(j, dict) and j.get('reaped')), key=lambda j: j['started'])
        for old in finished[:-self.KEEP_JOB_LOGS]:
            self.jobs.pop(old['id'], None)
            try:
                old['log'].unlink()
            except OSError:
                pass

    def tick(self):
        """One look at memory and the queue: pause, resume or safely stop model jobs, and start queued jobs that now fit."""
        from marketmirror.operations import resources
        with self.lock:
            self.reap()
            models = self.active(('train', 'test'))
            for job in models:
                pid = getattr(job['process'], 'pid', None)
                mb = resources.process_mb(pid) if isinstance(pid, int) else None
                if mb:
                    job['mb'] = mb
                    job['peak_mb'] = max(job['peak_mb'], mb)
            mem = resources.ram()
            self.memory = mem
            running = [j for j in models if not j['paused'] and not j['requeue']]
            if mem['percent'] >= resources.CEILING and len(running) > 1:
                newest = running[-1]
                if newest.get('marker'):
                    newest['requeue'] = True
                    newest['marker'].touch()
                    self.note(newest, f'Server memory reached {mem["percent"]:.0f}%: this job is stopping safely and will start again when memory allows.')
            elif mem['percent'] >= resources.PAUSE_AT and len(running) > 1 and resources.can_pause():
                newest = running[-1]
                if resources.pause(newest['process'].pid):
                    newest['paused'] = True
                    self.note(newest, f'Server memory at {mem["percent"]:.0f}%: this job is paused until memory drops below {resources.RESUME_BELOW:.0f}%.')
            elif mem['percent'] < resources.RESUME_BELOW:
                paused = [j for j in models if j['paused'] and not j.get('held')]  # a job an administrator paused waits for Continue
                if paused and resources.resume(paused[0]['process'].pid):
                    paused[0]['paused'] = False
                    self.note(paused[0], f'Server memory at {mem["percent"]:.0f}%: resumed.')
            if self.saving and time.monotonic() - getattr(self, 'saving_since', time.monotonic()) > self.SAVED_WAIT:
                # Saved for a restart that never came: carry on here instead of waiting for ever.
                self.saving = False
                self.resume_saved()
            while self.queue and not self.closed and not self.saving and not self.active(('data',)) and not self.data_lane_locked():
                first = self.queue[0]
                reason = self.wait_reason(first['kind'], mem)
                if reason:
                    first['reason'] = reason
                    break
                self.queue.pop(0)
                self.launch(first['label'], first['args'], first['stoppable'], first['kind'], first['model'], first['id'], first.get('resume_dir'))
                mem = resources.ram()
            searching = False
            if self.repo is not None and not self.closed and not self.saving:
                from marketmirror.forecasting import search
                try:
                    searching = search.advance(self, self.repo)
                except Exception as exc:  # a search problem is written down and never stops the watcher looking after the other jobs
                    try:
                        with (self.reports / 'search.log').open('a', encoding='utf-8') as out:
                            out.write(f'{automation.utcnow().isoformat()} search step failed: {type(exc).__name__}: {exc}\n')
                    except OSError:
                        pass
            return bool(self.active() or self.queue or searching)

    def note(self, job, message):
        try:
            with job['log'].open('a', encoding='utf-8') as out:
                out.write(message + '\n')
        except OSError:
            pass

    def watch(self):
        """Keep watching memory and the queue in the background while any job runs or waits."""
        if self.closed or (self.watcher and self.watcher.is_alive()):
            return

        def loop():
            while True:
                time.sleep(self.WATCH_SECONDS)
                if self.closed:
                    return
                try:
                    if not self.tick():
                        return
                except Exception:
                    return
        self.watcher = Thread(target=loop, name='job-watcher', daemon=True)
        self.watcher.start()

    def find_job(self, ident):
        job = self.jobs.get(ident)
        return job if isinstance(job, dict) and job.get('kind') else None

    def stop_job(self, ident=None):
        """Stop one job (the only running one when no job is named), or take a waiting job out of the queue."""
        from marketmirror.operations import resources
        with self.lock:
            if ident:
                for waiting in self.queue:
                    if waiting['id'] == ident:
                        self.queue.remove(waiting)
                        return 'unqueued'
            now = self.active()
            if ident and ident.startswith('kind:'):
                # A training that has moved on to its automatic test belongs to Stop testing, not Stop training.
                after = {id(j) for j, _ in self.testing_in_training()}
                trains = [j for j in self.active(('train',)) if id(j) not in after]
                of_kind = {'kind:train': trains, 'kind:test': self.active(('test',)) + [j for j in self.active(('train',)) if id(j) in after]}.get(ident, self.active((ident[5:],)))
                current = of_kind[-1] if of_kind else None
                ident = None
            else:
                current = self.find_job(ident) if ident else (now[0] if len(now) == 1 else None)
            if not current or current['process'].poll() is not None or not current['marker']:
                raise HTTPException(409, 'No job that can be stopped is running.' if not now or ident else 'Choose which job to stop.')
            current['requeue'] = False
            current['marker'].touch()
            if current.get('paused') and resources.resume(current['process'].pid):
                current['paused'] = False
            return 'stopping'

    def of_kind(self, kind):
        """Running jobs of a kind for the Pause, Continue and Stop buttons: 'train' means trainings still learning; 'test' includes a training testing its new model."""
        after = {id(j) for j, _ in self.testing_in_training()}
        if kind == 'train':
            return [j for j in self.active(('train',)) if id(j) not in after]
        return self.active(('test',)) + [j for j in self.active(('train',)) if id(j) in after]

    def hold_job(self, ident, on):
        """Pause (on) or Continue one job by its id, or the newest running training or test ('kind:train' / 'kind:test'). A paused job keeps its memory and its place;
        only Continue starts it again (the memory guard never resumes it)."""
        from marketmirror.operations import resources
        if not resources.can_pause():
            raise HTTPException(409, 'Pausing is not available on this computer.')
        with self.lock:
            ident = str(ident or '')
            if ident and not ident.startswith('kind:'):
                # The job picked in the Show list on the Train or Test page.
                found = self.find_job(ident)
                jobs = [found] if found and found['process'].poll() is None else []
            else:
                jobs = self.of_kind(ident.removeprefix('kind:'))
            pick = [j for j in jobs if not j['paused']] if on else [j for j in jobs if j.get('held')]
            if not pick:
                raise HTTPException(409, ('No job of that kind is running.' if not jobs else 'It is already paused.') if on else 'Nothing of that kind is paused.')
            job = pick[-1]
            if on and resources.pause(job['process'].pid):
                job['paused'] = job['held'] = True
                self.note(job, 'Paused by an administrator. Select Continue to go on from here.')
                return 'paused'
            if not on and resources.resume(job['process'].pid):
                job['paused'] = job['held'] = False
                self.note(job, 'Continued by an administrator.')
                return 'continued'
            raise HTTPException(409, 'The job could not be paused or continued.')

    def stop_state(self):
        """Whether Stop, Pause and Continue for training and testing can be used now, with the reason shown when they cannot."""
        from marketmirror.operations import resources
        trains, tests = self.of_kind('train'), self.of_kind('test')
        after = bool(self.testing_in_training())

        def can(jobs, idle):
            jobs = [j for j in jobs if j.get('marker')]
            if not jobs:
                return False, idle
            if all(j['marker'].exists() for j in jobs):
                return False, 'Stopping at the next step.'
            return True, ''
        train, train_reason = can(trains, 'Training is done. Its automatic test is running: stop it on Test, Watch a test.' if after else 'No training is running.')
        test, test_reason = can(tests, 'No test is running.')
        pausable = resources.can_pause()
        return {'train': train, 'train_reason': train_reason, 'test': test, 'test_reason': test_reason,
                'pause_train': pausable and any(not j['paused'] for j in trains), 'continue_train': any(j.get('held') for j in trains),
                'pause_test': pausable and any(not j['paused'] for j in tests), 'continue_test': any(j.get('held') for j in tests)}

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

    def read_log(self, job, size=3000):
        try:
            data = job['log'].read_bytes()
        except (OSError, KeyError, TypeError):
            return ''
        return (data[-size:] if size else data).decode('utf-8', errors='replace')

    def job_log(self, kind=None, size=6000):
        """The output of the newest running job of this kind (training, say), else the last finished one, else the shared job log."""
        pick = [j for j in self.active((kind,) if kind else ('data', 'train', 'test'))]
        if not pick:
            pick = sorted((j for j in self.jobs.values() if isinstance(j, dict) and j.get('kind') in ((kind,) if kind else ('data', 'train', 'test'))),
                          key=lambda j: j['started'])
        return self.read_log(pick[-1], size) if pick else self.tail('jobs', size)

    def describe(self, job):
        mine = self.read_log(job)
        title, phase = phase_of(job['label'], mine)
        testing = self.testing_now(job) if job.get('kind') == 'train' else None
        if testing and phase != 'testing':
            # The automatic test's first line has scrolled out of the last part of the log; it is still testing.
            stage = re.findall(r'^Testing (\d)/5', mine, re.M)
            title, phase = f'Testing model {testing[:8]}' + (f' · step {stage[-1]} of 5' if stage else ''), 'testing'
        seconds = int(time.monotonic() - job['started'])
        # The bar reads further back than the title: the twin writes a line every 20 epochs, which would push the last step line out of a short read.
        # Which start of an average is training (the model's and the twin's) is found in the whole log, since one start writes far more than the tail holds.
        whole = self.read_log(job, None)
        trained = job.get('kind') == 'train'
        bar = progress_of(start_marks(whole) + whole[-131072:], trained=trained)
        if phase == 'testing' and 'test_started' not in job:
            job['test_started'] = time.monotonic()
        if trained and phase == 'testing' and bar is not None and bar > .85:
            # A Train and test job in its test: the time left comes from the test alone, so a training that was quick or slow does not skew it.
            left = seconds_left((bar - .85) / .15, int(time.monotonic() - job['test_started']), False)
        else:
            left = seconds_left(bar, seconds, trained, 'data' if job.get('kind') == 'data' else '')
        return {'id': job['id'], 'label': job['label'], 'title': title, 'phase': phase, 'progress': bar, 'seconds': seconds, 'eta_seconds': left,
                'state': 'paused' if job.get('paused') else 'stopping' if job.get('requeue') else 'running', 'mb': job.get('mb'),
                'stoppable': bool(job.get('marker')), 'log': mine, 'model': job.get('model')}

    def resources_now(self):
        from marketmirror.operations import resources
        mem = getattr(self, 'memory', None) or resources.ram()
        return dict(mem, ceiling=resources.CEILING, pause_at=resources.PAUSE_AT, slots=self.parallel_limit(),
                    in_use=len(self.active(('train', 'test'))))

    def job_status(self):
        from marketmirror.forecasting import search
        if search.running(self.root) or (search.load(self.root) or {}).get('status') == 'stopping':
            self.watch()  # after a restart the search carries on as soon as any admin page asks how the jobs are doing
        with self.lock:
            self.reap()
            now = [self.describe(j) for j in self.active()]
            queue = [{'id': q['id'], 'label': q['label'], 'reason': q.get('reason'), 'position': i + 1} for i, q in enumerate(self.queue)]
        info = {'jobs': now, 'queue': queue, 'ram': self.resources_now()}
        if now:
            lead = now[-1]
            more = f' and {len(now) - 1} more' if len(now) > 1 else ''
            left = lead.get('eta_seconds')
            eta = '' if left is None else f", about {max(1, round(left / 60)) // 60} h {max(1, round(left / 60)) % 60} min left" if left >= 3600 else f', about {max(1, round(left / 60))} min left'
            label = f"In progress: {lead['title']} ({lead['seconds']} seconds so far{eta}){more}" + (f'; {len(queue)} waiting' if queue else '')
            return dict(info, running=True, label=label, log=lead['log'], title=lead['title'] + more, phase=lead['phase'], progress=lead['progress'], seconds=lead['seconds'])
        last = self.last
        label = 'No job is running.'
        if queue:
            label = f'{len(queue)} job' + (' is' if len(queue) == 1 else 's are') + ' waiting: ' + (queue[0]['reason'] or '')
        elif last:
            code = last['process'].returncode
            label = f"Last job: {last['label']} — " + ('completed successfully.' if code == 0 else 'canceled. Nothing from it was kept.' if code == 3 and 'train' in last['label'].lower()
                                                     else 'canceled. No score was saved.' if code == 3 else 'failed. See the output below.')
        return dict(info, running=bool(queue), label=label, log=self.read_log(last) if last else self.tail('jobs', 3000),
                    canceled=bool(last) and last['process'].returncode == 3)

    def job_panel(self, row):
        status = self.job_status()
        token = row['csrf']
        blocks = []
        for job in status['jobs']:
            stop = stop_button(token, job['title'], job['id']) if job['stoppable'] else ''
            state = {'paused': ' · paused for memory', 'stopping': ' · stopping for memory'}.get(job['state'], '')
            mb = f" · {job['mb']:,} MB" if job.get('mb') else ''
            blocks.append(f'<div class="job-item"><p class="job-item-title"><strong>{ui.escape(job["title"])}</strong>{ui.escape(state + mb)}</p>{stop}</div>')
        for q in status['queue']:
            remove = ui.form('job/stop', token, 'Remove from queue', ui.hidden(job=q['id']), style='secondary')
            blocks.append(f'<div class="job-item queued"><p class="job-item-title"><strong>Waiting #{q["position"]}: {ui.escape(q["label"])}</strong> · {ui.escape(q["reason"] or "")}</p>{remove}</div>')
        items = f'<div class="job-items">{"".join(blocks)}</div>' if len(blocks) > 1 or status['queue'] else ''
        single = ''
        if len(status['jobs']) == 1 and not status['queue'] and status['jobs'][0]['stoppable']:
            single = ui.actions(stop_button(token, status['jobs'][0]['title'], status['jobs'][0]['id']))
        return (f'<section class="card" id="job" data-job-url="/admin/job" data-running="{str(status["running"]).lower()}">'
                f'<div class="card-head"><h2>Operation output</h2><p id="job-label" role="status" aria-live="polite">{ui.escape(status["label"])}</p></div>'
                f'{items}{ui.output("job-log", status["log"], "Progress and messages")}{single}</section>')
