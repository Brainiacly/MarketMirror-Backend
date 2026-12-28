# /marketmirror/operations/test_record.py
"""System test runs (Table 27 test_runs and test_results). A run is still running until it has a finish time; it passed when every
recorded result passed. The whole output is kept as the 'suite' result, and each failing test named in it as its own result."""
import re
from sqlalchemy import select, insert, delete, func, case
from marketmirror.database.design import test_runs, test_results

KINDS = ('startup', 'weekly', 'manual')
SUITE = 'suite'
# A failing Python test is named by its node id (FAILED (0.003s) tests/a.py::test_b - message, or FAILED tests/a.py::test_b); a failing script test by its TAP line.
FAILED = re.compile(r'^(?:\[[^\]]*\]\s+)?(?:FAILED|ERROR)\s+(?:\([^)]*\)\s+)?(tests/\S+?)(?:\s+-\s.*)?$', re.M)
NOT_OK = re.compile(r'^(?:\[[^\]]*\]\s+)?not ok \d+ - (.+)$', re.M)
# Why a run failed when no single test did: the gate's own line (coverage, a missing tool, a blocked start).
REASON = re.compile(r'^(?:\[[^\]]*\]\s+)?((?:FAIL|STARTUP BLOCKED:|Mandatory startup gate failed|FINAL: BLOCKED|Incomplete Python coverage|Python source absent|RuntimeError:)\s*.+)$', re.M)


def record(repo, kind, started, passed, summary, by=None):
    from marketmirror.database.repository import now
    summary = str(summary or '')
    with repo.engine.begin() as c:
        ident = c.execute(insert(test_runs).values(kind=kind if kind in KINDS else 'manual', started_by=by, started_at=started, finished_at=now())).inserted_primary_key[0]
        rows = [dict(test_run_id=ident, test_name=SUITE, passed=bool(passed), message=summary[-60000:])]
        seen = {SUITE}
        # A run that passed names no failures, even if its output mentions one (a test run twice, a quoted log line).
        names = [] if passed else [n.strip() for n in FAILED.findall(summary) + NOT_OK.findall(summary)]
        if not passed and not names:
            # The run failed without one failing test (a coverage gate, a crash, a missing tool): record the reason instead of nothing.
            reasons = [r.strip() for r in REASON.findall(summary) if not r.strip().startswith('FAIL ') or len(r.strip()) > 5]
            names = ['Run stopped: ' + (reasons[-1] if reasons else 'no reason was printed; see the details below')]
        for name in names:
            name = name[:255]
            if name not in seen:
                seen.add(name)
                rows.append(dict(test_run_id=ident, test_name=name, passed=False, message=None))
        c.execute(insert(test_results), rows)
    return ident


def _query():
    failed = func.sum(case((test_results.c.passed.is_(False), 1), else_=0))
    return (select(test_runs.c.test_run_id.label('id'), test_runs.c.kind, test_runs.c.started_at, test_runs.c.finished_at,
                   func.count(test_results.c.test_name).label('results'), failed.label('failed'))
            .outerjoin(test_results, test_results.c.test_run_id == test_runs.c.test_run_id).group_by(test_runs.c.test_run_id))


def _shape(r):
    r = dict(r)
    r['passed'] = None if r['finished_at'] is None or not r['results'] else (not r['failed'])
    return r


def runs(repo, limit=20):
    return [_shape(r) for r in repo.rows(_query().order_by(test_runs.c.test_run_id.desc()).limit(limit))]


def one(repo, ident):
    found = repo.rows(_query().where(test_runs.c.test_run_id == ident))
    if not found:
        return None
    r = _shape(found[0])
    r['summary'] = next(iter(repo.rows(select(test_results.c.message).where(test_results.c.test_run_id == ident, test_results.c.test_name == SUITE))), {}).get('message')
    r['failures'] = [x['test_name'] for x in repo.rows(select(test_results.c.test_name).where(test_results.c.test_run_id == ident, test_results.c.test_name != SUITE,
                                                                                              test_results.c.passed.is_(False)))]
    return r


def clear_finished(repo):
    with repo.engine.begin() as c:
        done = [i for (i,) in c.execute(select(test_runs.c.test_run_id).where(test_runs.c.finished_at.is_not(None)))]
        if done:
            c.execute(delete(test_results).where(test_results.c.test_run_id.in_(done)))
            c.execute(delete(test_runs).where(test_runs.c.test_run_id.in_(done)))
    return len(done)
