# /scripts/pytest_policy.py
"""Strict pytest acceptance policy for the startup runner."""
import os
import pytest
from scripts.testplan import selected, critical_test
from scripts.page_test_ids import canonical_id

# Keep selection evidence on this pytest configuration, never in shared process state.
EXPECTED_DESELECTED = pytest.StashKey[int]()


def pytest_sessionfinish(session, exitstatus):
    if os.getenv('MM_STRICT_TESTS') != '1':
        return
    terminal = session.config.pluginmanager.get_plugin('terminalreporter')
    if terminal is None or session.testscollected == 0:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
        return
    expected = session.config.stash.get(EXPECTED_DESELECTED, 0)
    actual = len(terminal.stats.get('deselected', []))
    unexpected = {key: len(terminal.stats.get(key, [])) for key in ('skipped','xfailed','xpassed')}
    if any(unexpected.values()) or actual != expected:
        terminal.write_line(f'STARTUP BLOCKED: expected deselected={expected}; actual={actual}; '
                            + ', '.join(f'{key}={count}' for key, count in unexpected.items()))
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


def pytest_collection_modifyitems(items, config):
    """Run live database checks first, in the same serial pytest process."""
    items.sort(key=lambda item: item.get_closest_marker('mysql') is None)
    group = int(os.getenv('MM_ACTIVE_TEST_SET', '0'))
    disabled = {name.strip() for name in os.getenv('MM_DISABLED_TESTS', '').split(';') if name.strip()} 
    if group == -1:
        disabled = set()
    if disabled:
        unknown = disabled - ({item.nodeid for item in items} | {canonical_id(item.nodeid) for item in items})
        if unknown:
            raise pytest.UsageError('Unknown disabled test IDs: ' + '; '.join(sorted(unknown)))
    # A production backend checkout has no public website; integration is a separate explicit scope.
    frontend_root = os.getenv('MM_FRONTEND_ROOT', '').strip()
    if frontend_root:
        from pathlib import Path
        if not (Path(frontend_root) / 'index.html').is_file():
            raise pytest.UsageError('MM_FRONTEND_ROOT is not a public frontend checkout')
    def needs_frontend(item):
        return bool({'exported', 'browser_sites'} & set(getattr(item, 'fixturenames', ())))
    # Only real frontend cases are deselected; API and administrator tests are always eligible.
    omitted = [item for item in items if (not frontend_root and needs_frontend(item)) or ((group or disabled) and not selected(item.nodeid, group, disabled))]
    if omitted:
        items[:] = [item for item in items if item not in omitted]
        config.stash[EXPECTED_DESELECTED] = len(omitted)
        config.hook.pytest_deselected(items=omitted)
        print(f'Test selection: {len(items)} enabled, {len(omitted)} not scheduled; public checkout: {"included" if frontend_root else "not supplied"}', flush=True)



@pytest.hookimpl(tryfirst=True)
def pytest_report_teststatus(report, config):
    """Show call-phase duration on the live verbose result; JUnit records full duration."""
    if report.when == 'call' and not hasattr(report, 'wasxfail'):
        if report.passed:
            return 'passed', '.', f'PASSED ({report.duration:.3f}s)'
        if report.failed:
            return 'failed', 'F', f'FAILED ({report.duration:.3f}s)'
    return None


