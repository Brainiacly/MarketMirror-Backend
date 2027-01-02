# /marketmirror/operations/pipeline_cli.py
"""Administrator-started background job: update | indicators | publish | train [epochs] | test <version> | check <version> (any saved model, against today's rules, without changing it) | designs seeds=5 years=250 trees=300 tiers=home (the hybrid designs test)."""
import os
import sys
from pathlib import Path
from marketmirror.core.config import database_url
from marketmirror.database.repository import Repository
from marketmirror.operations import pipeline
from marketmirror.forecasting.five_series import Canceled, Suspended

CANCELED = 3
SUSPENDED = 4  # saved for a server restart; the website starts it again after the restart and it carries on


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    marker = os.getenv('MM_TRAIN_STOP_FILE', '')
    stop = Path(marker).exists if marker else None
    progress = lambda message: print(message, flush=True)
    repo = Repository.connect(database_url())
    try:
        repo.initialize()
        action = argv[0]
        force = 'force' in argv[1:]
        # The Data page sends the sources picked in its two columns: market=home,rent indicators=yield10.
        picked = dict(a.split('=', 1) for a in argv[1:] if '=' in a)
        market = [k for k in picked.get('market', '').split(',') if k] or None
        chosen = [k for k in picked.get('indicators', '').split(',') if k] or None
        if action == 'update':
            if market or 'indicators' not in picked:
                pipeline.update_data(repo, progress, stop, force=force, only=market)
            if chosen:
                pipeline.update_indicators(repo, progress, stop, force=force, only=chosen)
        elif action == 'indicators':
            pipeline.update_indicators(repo, progress, stop, force=force, only=chosen)
        elif action == 'train':
            pipeline.train(repo, int(argv[1]) if len(argv) > 1 and argv[1].isdigit() else None, progress, stop, settings_file=picked.get('settings'))
        elif action == 'publish':
            pipeline.publish(repo, progress)
        elif action == 'test':
            pipeline.test(repo, argv[1], progress, stop)
        elif action == 'check':
            pipeline.check(repo, argv[1], progress, stop)
        elif action == 'designs':
            pipeline.designs(repo, picked, progress, stop)
        else:
            raise ValueError('Unknown job')
    except Suspended as exc:
        import threading
        for thread in threading.enumerate():
            if thread.name.startswith('hybrid-twin'):
                thread.join(timeout=180)  # let the twin finish saving its own place before the job ends
        progress(f'Suspended: {exc}')
        return SUSPENDED
    except Canceled as exc:
        progress(f'Canceled: {exc}')
        repo.event('admin', f'Administrator job {argv[0] if argv else ""} canceled')
        return CANCELED
    except Exception as exc:
        progress(f'Job failed: {type(exc).__name__}: {exc}')
        repo.event('failed', f'Administrator job {argv[0] if argv else ""} failed: {type(exc).__name__}')
        return 1
    finally:
        if marker:
            Path(marker).unlink(missing_ok=True)
        repo.engine.dispose()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
