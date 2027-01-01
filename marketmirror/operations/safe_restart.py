# /marketmirror/operations/safe_restart.py
"""Save and restart: one command on the server instead of a plain restart.

    cd /opt/market && git pull && python3 -m marketmirror.operations.safe_restart

It asks the website to save every Train and Test job where it is (training epoch, finished starts, finished retrainings), waits until they
have saved, restarts the service, waits for it to come back and says whether it is active. After the restart the website puts every saved
job back in the queue and each carries on from where it saved. Only the standard library is used, so it runs with the system python3."""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVICE = 'marketmirror'


def ask_to_save(root=ROOT, wait=420, say=print):
    """Ask the website to save its jobs and wait for its answer. Returns the answer, or None if the website did not answer in time."""
    folder = root / 'runtime' / 'restart'
    folder.mkdir(parents=True, exist_ok=True)
    answer = folder / 'ready.json'
    answer.unlink(missing_ok=True)
    request = folder / 'request.json'
    request.write_text(json.dumps({'at': time.time()}), encoding='utf-8')
    say('Asking the website to save every running job...')
    started = time.monotonic()
    shown = 0
    while time.monotonic() - started < wait:
        if answer.exists():
            try:
                return json.loads(answer.read_text(encoding='utf-8'))
            except ValueError:
                pass
        waited = int(time.monotonic() - started)
        if waited // 15 > shown:
            shown = waited // 15
            say(f'  still saving ({waited} s)...')
        time.sleep(1)
    request.unlink(missing_ok=True)
    return None


def describe(result):
    if result is None:
        return 'The website did not answer (it may already be stopped). Running jobs, if any, will start over after the restart.'
    if not result.get('ok'):
        return 'Not saved: ' + str(result.get('reason', 'unknown reason'))
    parts = [f"{result.get('saved', 0)} job(s) saved and will carry on after the restart"]
    if result.get('waiting'):
        parts.append(f"{result['waiting']} waiting job(s) kept in the queue")
    if result.get('finished'):
        parts.append(f"{result['finished']} job(s) finished while saving")
    if result.get('late'):
        parts.append(f"{result['late']} job(s) did not save in time and will start over")
    return '; '.join(parts) + '.'


def main(argv=None, run=subprocess.run, sleep=time.sleep, say=print, root=ROOT):
    parser = argparse.ArgumentParser(description='Save every running job, restart the website, and carry on after the restart.')
    parser.add_argument('--save-only', action='store_true', help='save the jobs but do not restart (restart yourself within 15 minutes)')
    parser.add_argument('--wait', type=int, default=90, help='seconds to wait for the service after restarting (default 90)')
    args = parser.parse_args(argv)
    result = ask_to_save(root, say=say)
    say(describe(result))
    if result is not None and not result.get('ok'):
        say('Nothing was restarted. Try again when the reason above is gone.')
        return 2
    if args.save_only:
        say('Saved. Restart within 15 minutes (sudo systemctl restart marketmirror); after that the website carries on by itself.')
        return 0
    say('Restarting the website...')
    done = run(['sudo', 'systemctl', 'restart', SERVICE])
    if getattr(done, 'returncode', 0) != 0:
        say('The restart command failed. The saved jobs carry on by themselves in 15 minutes if the website keeps running.')
        return 1
    say(f'Waiting {args.wait} seconds for it to come back...')
    sleep(args.wait)
    state = run(['systemctl', 'is-active', SERVICE], capture_output=True, text=True)
    text = (getattr(state, 'stdout', '') or '').strip() or 'unknown'
    say(f'Service is {text}.' + (' Saved jobs are back in the queue and carry on as slots allow.' if text == 'active' else ''))
    return 0 if text == 'active' else 1


if __name__ == '__main__':
    sys.exit(main())
