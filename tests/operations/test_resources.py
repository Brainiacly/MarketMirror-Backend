# /tests/operations/test_resources.py
# Reading server memory and a job's memory on each kind of server (psutil, Linux /proc, Windows, or nothing), pausing and resuming jobs,
# and remembering how big recent jobs were so the 85% RAM ceiling can hold new ones back.
import builtins
import ctypes
import sys
import types
import pytest
from marketmirror.operations import resources


@pytest.fixture
def no_psutil(monkeypatch):
    real = builtins.__import__

    def blocked(name, *args, **kwargs):
        if name == 'psutil':
            raise ImportError('no psutil')
        return real(name, *args, **kwargs)
    monkeypatch.setattr(builtins, '__import__', blocked)


class FakePath:
    texts = {}

    def __init__(self, path):
        self.path = str(path)

    def read_text(self, *a, **k):
        if self.path not in self.texts:
            raise OSError('missing')
        return self.texts[self.path]


def test_memory_from_psutil(monkeypatch):
    fake = types.SimpleNamespace(virtual_memory=lambda: types.SimpleNamespace(total=8 * 2**30, available=2 * 2**30, percent=75.04),
                                 Process=lambda pid: types.SimpleNamespace(memory_info=lambda: types.SimpleNamespace(rss=300 * 2**20)))
    monkeypatch.setitem(sys.modules, 'psutil', fake)
    assert resources.ram() == {'total_mb': 8192, 'used_mb': 6144, 'percent': 75.0}
    assert resources.process_mb(42) == 300
    fake.Process = lambda pid: (_ for _ in ()).throw(ProcessLookupError())
    assert resources.process_mb(42) is None


def test_memory_from_linux_proc_files(monkeypatch, no_psutil):
    monkeypatch.setattr(resources, 'Path', FakePath)
    FakePath.texts = {'/proc/meminfo': 'MemTotal:  8388608 kB\nMemFree:  1048576 kB\nMemAvailable:  2097152 kB\n',
                      '/proc/7/status': 'Name: python\nVmRSS:  204800 kB\n', '/proc/8/status': 'Name: python\n', '/proc/9/status': 'VmRSS: lots\n'}
    assert resources.ram() == {'total_mb': 8192, 'used_mb': 6144, 'percent': 75.0}
    assert resources.process_mb(7) == 200 and resources.process_mb(8) is None and resources.process_mb(9) is None and resources.process_mb(10) is None
    FakePath.texts = {'/proc/meminfo': 'MemTotal:  0 kB\nMemFree:  0 kB\n'}
    assert resources.ram() == {'total_mb': 0, 'used_mb': 0, 'percent': 0.0}


def test_memory_on_windows_and_when_nothing_can_be_read(monkeypatch, no_psutil):
    FakePath.texts = {}
    monkeypatch.setattr(resources, 'Path', FakePath)
    monkeypatch.setattr(resources.sys, 'platform', 'linux')
    assert resources.ram() == {'total_mb': 0, 'used_mb': 0, 'percent': 0.0}
    monkeypatch.setattr(resources.sys, 'platform', 'win32')

    def status(pointer, ok=True):
        s = pointer._obj; s.total = 16 * 2**30; s.available = 4 * 2**30
        return ok
    monkeypatch.setattr(ctypes, 'windll', types.SimpleNamespace(kernel32=types.SimpleNamespace(GlobalMemoryStatusEx=status)), raising=False)
    assert resources.ram() == {'total_mb': 16384, 'used_mb': 12288, 'percent': 75.0}
    monkeypatch.setattr(ctypes, 'windll', types.SimpleNamespace(kernel32=types.SimpleNamespace(GlobalMemoryStatusEx=lambda p: 0)), raising=False)
    assert resources.ram()['total_mb'] == 0


def test_pause_and_resume_where_the_system_allows(monkeypatch):
    sent = []
    monkeypatch.setattr(resources.os, 'kill', lambda pid, sig: sent.append((pid, sig)))
    assert resources.pause(5) and resources.resume(5) and [s for _, s in sent] == [resources.signal.SIGSTOP, resources.signal.SIGCONT]
    monkeypatch.setattr(resources, 'can_pause', lambda: False)
    assert resources.pause(5) is False and resources.resume(5) is False and len(sent) == 2


def test_recent_peaks_guide_the_ceiling(tmp_path):
    assert resources.expected_mb(tmp_path, 'train') == 1500 and resources.expected_mb(tmp_path, 'other') == 1000
    resources.remember_peak(tmp_path, 'train', 0)
    assert not resources.peaks_file(tmp_path).exists()
    for mb in range(1, 13):
        resources.remember_peak(tmp_path, 'train', mb * 100)
    assert resources.expected_mb(tmp_path, 'train') == 1200 and len(__import__('json').loads(resources.peaks_file(tmp_path).read_text())['train']) == 10
    resources.peaks_file(tmp_path).write_text('not json')
    resources.remember_peak(tmp_path, 'test', 700)
    assert resources.expected_mb(tmp_path, 'test') == 700
    assert resources.fits(tmp_path, 'test', {'total_mb': 0, 'used_mb': 0}) is True
    assert resources.fits(tmp_path, 'test', {'total_mb': 10000, 'used_mb': 7000}) is True
    assert resources.fits(tmp_path, 'test', {'total_mb': 10000, 'used_mb': 8000}) is False
    assert resources.fits(tmp_path, 'test') in (True, False)


def test_memory_users_groups_the_sites_programs_the_database_and_the_rest(monkeypatch):
    import types, sys
    from marketmirror.operations import resources

    class Proc:
        def __init__(self, name, cmd, mb):
            self.info = {'name': name, 'cmdline': cmd, 'memory_info': types.SimpleNamespace(rss=mb * 2**20)}

    class Bad:
        @property
        def info(self):
            raise OSError('gone')

    fake = types.SimpleNamespace(process_iter=lambda fields: [Proc('python3', ['python', 'start.py'], 700), Proc('python3', ['python', '-m', 'marketmirror.operations.pipeline_cli', 'train'], 900),
                                                              Proc('mysqld', [], 400), Proc('nginx', [], 20), Proc('sshd', [], 10), Proc('bash', [], 5), Proc('tiny', [], 0), Bad()],
                                 Error=Exception)
    monkeypatch.setitem(sys.modules, 'psutil', fake)
    users = resources.memory_users()
    assert users == [('Market Mirror jobs (training, testing, updates)', 900), ('Market Mirror site', 700), ('Database (MySQL)', 400),
                     ('Web server (nginx)', 20), ('Everything else on the server', 15)]
    monkeypatch.setitem(sys.modules, 'psutil', None)
    assert resources.memory_users() == []
