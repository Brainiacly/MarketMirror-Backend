# /marketmirror/operations/resources.py
"""Server memory for the job queue: how much RAM is in use, what each job uses, and freezing or resuming a job.
The ceiling is 85% of RAM. A new job waits in the queue if its expected peak would cross it; near the ceiling the newest job is paused, and at it the newest job is stopped safely and queued again."""
import json
import os
import signal
import sys
from pathlib import Path

CEILING = 85.0
PAUSE_AT = 80.0
RESUME_BELOW = 75.0
DEFAULT_PEAK_MB = {'train': 1500, 'test': 900, 'data': 800}


def ram():
    """Server memory now: total and used in MB, and the percent used (what the 85% ceiling is measured against)."""
    try:
        import psutil
        v = psutil.virtual_memory()
        return {'total_mb': round(v.total / 2**20), 'used_mb': round((v.total - v.available) / 2**20), 'percent': round(v.percent, 1)}
    except ImportError:
        pass
    try:
        info = {}
        for line in Path('/proc/meminfo').read_text().splitlines():
            key, value = line.split(':', 1)
            info[key] = int(value.split()[0]) // 1024
        total, available = info['MemTotal'], info.get('MemAvailable', info.get('MemFree', 0))
        return {'total_mb': total, 'used_mb': total - available, 'percent': round(100 * (total - available) / total, 1) if total else 0.0}
    except (OSError, KeyError, ValueError):
        pass
    if sys.platform == 'win32':
        import ctypes

        class Status(ctypes.Structure):
            _fields_ = [('length', ctypes.c_ulong), ('load', ctypes.c_ulong), ('total', ctypes.c_ulonglong), ('available', ctypes.c_ulonglong),
                        ('total_page', ctypes.c_ulonglong), ('available_page', ctypes.c_ulonglong), ('total_virtual', ctypes.c_ulonglong),
                        ('available_virtual', ctypes.c_ulonglong), ('extended', ctypes.c_ulonglong)]
        s = Status()
        s.length = ctypes.sizeof(Status)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)):
            return {'total_mb': s.total // 2**20, 'used_mb': (s.total - s.available) // 2**20, 'percent': round(100 * (s.total - s.available) / s.total, 1)}
    return {'total_mb': 0, 'used_mb': 0, 'percent': 0.0}


def memory_users(limit=6):
    """What is using server memory now, largest first: Market Mirror's own programs (the site, each running job), the database, and the rest
    together, in MB of resident memory. Empty when psutil is missing."""
    try:
        import psutil
    except ImportError:
        return []
    groups = {}
    for proc in psutil.process_iter(['name', 'cmdline', 'memory_info']):
        try:
            info = proc.info
            rss = (info.get('memory_info').rss if info.get('memory_info') else 0) / 2**20
            line = ' '.join(info.get('cmdline') or [])
            name = (info.get('name') or '').lower()
        except (psutil.Error, OSError, AttributeError):
            continue
        if 'pipeline_cli' in line:
            label = 'Market Mirror jobs (training, testing, updates)'
        elif 'marketmirror' in line or 'start.py' in line or 'uvicorn' in line:
            label = 'Market Mirror site'
        elif name.startswith(('mysqld', 'mariadbd')):
            label = 'Database (MySQL)'
        elif name.startswith('nginx'):
            label = 'Web server (nginx)'
        else:
            label = 'Everything else on the server'
        groups[label] = groups.get(label, 0.0) + rss
    ordered = sorted(groups.items(), key=lambda kv: (kv[0] == 'Everything else on the server', -kv[1]))
    return [(label, round(mb)) for label, mb in ordered[:limit] if mb >= 1]


def process_mb(pid):
    """Memory a job's process holds now (resident set), in MB, or None when it can't be read."""
    try:
        import psutil
        return round(psutil.Process(pid).memory_info().rss / 2**20)
    except ImportError:
        pass
    except Exception:
        return None
    try:
        for line in Path(f'/proc/{pid}/status').read_text().splitlines():
            if line.startswith('VmRSS:'):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError):
        return None
    return None


def can_pause():
    return hasattr(signal, 'SIGSTOP')


def pause(pid):
    """Freeze a job where it is. Its memory stays in use, but it stops growing and stops using the CPU."""
    if can_pause():
        os.kill(pid, signal.SIGSTOP)
        return True
    return False


def resume(pid):
    if can_pause():
        os.kill(pid, signal.SIGCONT)
        return True
    return False


def peaks_file(root):
    return Path(root) / 'runtime' / 'job-memory.json'


def expected_mb(root, kind):
    """The largest memory a job of this kind used in recent runs, or a safe starting guess before any run."""
    try:
        seen = json.loads(peaks_file(root).read_text()).get(kind) or []
    except (OSError, ValueError):
        seen = []
    return max(seen) if seen else DEFAULT_PEAK_MB.get(kind, 1000)


def remember_peak(root, kind, mb):
    """Keep the last ten peaks of each kind, so the queue's estimate follows how big jobs really are."""
    if not mb:
        return
    path = peaks_file(root)
    try:
        saved = json.loads(path.read_text())
    except (OSError, ValueError):
        saved = {}
    saved[kind] = ((saved.get(kind) or []) + [int(mb)])[-10:]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(saved))


def fits(root, kind, now=None):
    """True when starting this job should keep server memory under the ceiling."""
    now = now or ram()
    if not now['total_mb']:
        return True
    after = now['used_mb'] + expected_mb(root, kind)
    return 100 * after / now['total_mb'] < CEILING
