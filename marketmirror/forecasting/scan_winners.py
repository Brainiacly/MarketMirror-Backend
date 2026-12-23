# /marketmirror/forecasting/scan_winners.py
"""Best settings scan winners (FR-ADM-14): keep the exact trained checkpoint of a new leader that beats the model in use, give those same
weights the official holdout tests, and save them as a candidate only when all five forecasts qualify. Nothing here approves or deploys.

A leader must have completed more than 1,000 epochs, have a lower validation loss and a lower validation error on each of the five outputs
than the model in use, judged on the same data, split, horizons and scoring rules. Validation ranks; the holdout is never used to train or rank.
"""
import csv
import json
import shutil
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
import numpy as np
import torch

MIN_EPOCHS = 1001
WINNERS = 'winners.json'
STATUS = {
    'saved': 'Checkpoint kept; official test next',
    'waiting': 'Checkpoint kept; waiting for held data revisions',
    'testing': 'Official test running',
    'candidate': 'Qualified: saved as a candidate for review',
    'not_qualified': 'Official test: did not qualify',
    'stale': 'History: the data changed before it could qualify',
    'failed': 'Official test could not finish',
}


def now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def read(place):
    try:
        return json.loads((place / WINNERS).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []


def write(place, rows):
    place.mkdir(parents=True, exist_ok=True)
    tmp = place / (WINNERS + '.tmp')
    tmp.write_text(json.dumps(rows, indent=2, allow_nan=False, default=str), encoding='utf-8')
    tmp.replace(place / WINNERS)


def update(place, ident, **changes):
    rows = read(place)
    for row in rows:
        if row['id'] == ident:
            row.update(changes, updated_at=now())
    write(place, rows)
    return next((r for r in rows if r['id'] == ident), None)


def live_model(repo):
    return next((m for m in repo.models() if m['state'] == 'approved'), None)


def frozen_model(record):
    """The approved model's exact weights, settings and preprocessing, checked against their recorded fingerprints."""
    from marketmirror.forecasting import five_series as fs
    from marketmirror.forecasting.artifact_paths import model_path
    from marketmirror.forecasting.training_settings import TrainingSettings
    meta = record['metadata_json']
    weights = model_path(fs.ROOT, record['artifact'])
    frozen = model_path(fs.ROOT, meta['training_data_path'])
    if fs.sha(weights) != meta.get('artifact_sha256') or fs.sha(frozen) != meta.get('training_data_sha256'):
        raise ValueError('The model in use does not match its recorded fingerprints')
    data = json.loads(frozen.read_text(encoding='utf-8'))
    settings = TrainingSettings(**data['settings'])
    net = fs.restore_net(len(data['features']), settings, torch.load(weights, map_location='cpu', weights_only=True))
    return {'net': net, 'settings': settings, 'features': list(data['features']), 'mean': np.asarray(meta['mean'], np.float64), 'sd': np.asarray(meta['sd'], np.float64)}


def common_loss(pred, a, tr, va, mean, sd):
    """Validation loss on one shared scale: both models' one-month-ahead forecasts and the actual values are scaled with the same
    fitting-period mean and spread, then the squared misses are averaged per series and over the series (the training loss formula)."""
    losses = []
    for j in range(5):
        actual, guess = a[tr:va, j], pred[tr:va, j]
        mask = np.isfinite(actual) & np.isfinite(guess)
        if mask.any():
            losses.append(float(np.mean(((guess[mask] - actual[mask]) / sd[j]) ** 2)))
    return float(np.mean(losses)) if losses else None


def judge(net, rows, settings, features, mean, sd, test, tr, va):
    """One model on the current data: its shared-scale validation loss and its official validation error for each output."""
    from marketmirror.forecasting import five_series as fs
    months, a, series, _ = fs.prepare(rows, tuple(features[5:]))
    if next(net.parameters()).dtype == torch.float32:
        a, mean, sd = a.astype(np.float32), mean.astype(np.float32), sd.astype(np.float32)
    pred = fs.predict_rows(net, a[:va], settings.lookback, mean, sd)
    methods, _ = fs.score(net, a, settings, mean, sd, tr, va, series, test=test)
    return months, a, {k: methods[k].get('lstm_validation') for k in fs.TARGETS}, pred


def compare(repo, rows, art, test):
    """Gates for a new leader, using validation months only. Returns the comparison with passed True or the reasons it stops."""
    from marketmirror.forecasting import five_series as fs
    reasons = []
    epochs = int(art.get('epochs_completed') or 0)
    if epochs < MIN_EPOCHS:
        reasons.append(f'completed {epochs:,} epochs; more than 1,000 are required')
    tr, va = art['tr'], art['va']
    months, a, mine, pred = judge(art['net'], rows, art['settings'], art['features'], art['mean'], art['sd'], test, tr, va)
    scale_mean, scale_sd = art['mean'][:5], art['sd'][:5]
    trial = {'validation_loss': common_loss(pred, a, tr, va, scale_mean, scale_sd), 'series': mine, 'epochs_completed': epochs}
    result = {'trial': trial, 'live': None, 'validation_months': [months[tr], months[va - 1]], 'test_settings': asdict(test)}
    record = live_model(repo)
    if record is None:
        result['live_note'] = 'No model is in use, so there is nothing to beat; the other gates still apply.'
    else:
        try:
            live = frozen_model(record)
            live_months, live_a, theirs, live_pred = judge(live['net'], rows, live['settings'], live['features'], live['mean'], live['sd'], test, tr, va)
            if live_months != months:
                raise ValueError('it does not cover the same months')
            result['live'] = {'id': record['id'], 'validation_loss': common_loss(live_pred, live_a, tr, va, scale_mean, scale_sd), 'series': theirs}
        except (ValueError, KeyError, OSError, RuntimeError) as exc:
            reasons.append(f'the model in use could not be judged on the same data ({exc})')
        if result['live']:
            mine_loss, their_loss = trial['validation_loss'], result['live']['validation_loss']
            if mine_loss is None or their_loss is None or not mine_loss < their_loss:
                reasons.append(f'validation loss {mine_loss if mine_loss is not None else "n/a"} is not lower than the model in use ({their_loss if their_loss is not None else "n/a"})')
            for key in fs.TARGETS:
                a_err, b_err = mine.get(key), result['live']['series'].get(key)
                if a_err is None or (b_err is not None and not a_err < b_err):
                    reasons.append(f'{key} validation error {a_err if a_err is not None else "n/a"} is not lower than the model in use ({b_err if b_err is not None else "n/a"})')
    if any(v is None for v in mine.values()):
        reasons.append('an output has no official validation error')
    result.update(passed=not reasons, reasons=reasons)
    return result


def preserve(place, snapshot, index, art, result, comparison, scan):
    """Keep the leader's exact weights with everything needed to reproduce and audit it: settings, seed, data snapshot, preprocessing and history."""
    from marketmirror.forecasting import five_series as fs
    stamp = datetime.now(timezone.utc).strftime('%Y-%m-%d_%H-%M-%S')
    home = place / 'checkpoints' / snapshot[:12] / f'trial-{index + 1:07d}_{stamp}'
    home.mkdir(parents=True, exist_ok=False)
    weights, frozen = home / 'weights.pt', home / 'training-data.json'
    torch.save(art['net'].state_dict(), weights)
    frozen.write_text(json.dumps({'months': art['months'], 'series': art['series'], 'features': list(art['features']), 'settings': asdict(art['settings']),
                                  'epochs': art['epochs'], 'seed': art['seed'], 'split': [art['tr'], art['va']]}, allow_nan=False), encoding='utf-8')
    history = art.get('history') or []
    if history:
        with (home / 'TrainingEpochs.csv').open('w', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=list(history[0]))
            writer.writeheader()
            writer.writerows(history)
    details = {'trial': index + 1, 'snapshot': snapshot, 'scan': scan, 'seed': art['seed'], 'settings': asdict(art['settings']), 'inputs': list(art['features'][5:]),
               'preprocessing': {'mean': [float(x) for x in art['mean']], 'sd': [float(x) for x in art['sd']], 'lookback': art['settings'].lookback,
                                 'split': {'fit_through': art['months'][art['tr'] - 1], 'validation_through': art['months'][art['va'] - 1]}},
               'training': {k: v for k, v in (art.get('diagnostics') or {}).items() if k != 'history'}, 'scan_score': result.get('score'),
               'scan_validation': result.get('validation'), 'comparison': comparison, 'artifact_sha256': fs.sha(weights), 'training_data_sha256': fs.sha(frozen)}
    (home / 'trial.json').write_text(json.dumps(details, indent=2, allow_nan=False, default=str), encoding='utf-8')
    return home, details


def official_test(repo, home, version, progress, stop_requested=None):
    """The same five official testing steps a trained candidate gets, run on the kept checkpoint itself (not a retrained copy)."""
    from marketmirror.forecasting import five_series as fs
    from marketmirror.forecasting import test_settings as tests_config
    from marketmirror.forecasting.training_settings import TrainingSettings
    details = json.loads((home / 'trial.json').read_text(encoding='utf-8'))
    weights, frozen = home / 'weights.pt', home / 'training-data.json'
    if fs.sha(weights) != details['artifact_sha256'] or fs.sha(frozen) != details['training_data_sha256']:
        raise ValueError('The kept checkpoint does not match its recorded fingerprint')
    data = json.loads(frozen.read_text(encoding='utf-8'))
    rows = [{'source': k, 'region': fs.CITY if k in ('home', 'home_lower', 'home_upper', 'rent') else 'US', 'month': m, 'value': v}
            for k, s in data['series'].items() for m, v in s.items()]
    months, a, series, features = fs.prepare(rows, data['features'][5:])
    settings = TrainingSettings(**data['settings'])
    tr, va = data['split']
    mean, sd = np.asarray(details['preprocessing']['mean'], np.float64), np.asarray(details['preprocessing']['sd'], np.float64)
    torch.set_num_threads(1)
    net = fs.restore_net(len(features), settings, torch.load(weights, map_location='cpu', weights_only=True))
    test = tests_config.load(repo)

    def stage(text):
        if stop_requested and stop_requested():
            raise fs.Canceled('The scan was paused or stopped during the official test; the checkpoint is kept and is tested again on resume.')
        progress(text)
    checks = fs.official_checks(repo, version, net, months, a, series, features, settings, mean, sd, tr, va, data['epochs'], weights,
                                {'diagnostic_version': 4}, [], True, test, stage, progress)
    qualified = bool(checks['reproduced'] and checks['inputs']['passed'] and checks['compatible'] and fs.lstm_count(checks['methods']) == 5)
    checks.update(qualified=qualified, lstm_qualified=fs.lstm_count(checks['methods']), test_settings=asdict(test), months=months, tr=tr, va=va, features=list(features), series=series)
    return checks


def promote(repo, home, version, checks, details, label):
    """Save a qualified checkpoint as a candidate: the same files, byte for byte, and its official test evidence. Approval stays with an administrator."""
    from marketmirror.forecasting import five_series as fs
    from marketmirror.database import create, model_store
    started = datetime.now(timezone.utc)
    target = fs.ROOT / 'runtime' / 'models' / (started.strftime('%Y-%m-%d_%H-%M-%S_UTC') + '_' + version)
    shutil.copytree(home, target)
    weights, frozen = target / 'weights.pt', target / 'training-data.json'
    if fs.sha(weights) != details['artifact_sha256'] or fs.sha(frozen) != details['training_data_sha256']:
        shutil.rmtree(target, ignore_errors=True)
        raise ValueError('The copied checkpoint does not match the tested checkpoint')
    months, tr, va, settings = checks['months'], checks['tr'], checks['va'], details['settings']
    training = details.get('training') or {}
    summary = dict(training, settings=settings, seed=details['seed'], data_snapshot=details['snapshot'], source='best settings scan')
    meta = {'protocol': 'five-v1', 'baseline_policy': fs.BASELINE_POLICY, 'diagnostic_version': 4, 'output_head': settings.get('output_head'), 'precision': 'float64',
            'training_summary': summary, 'evaluation_policy': {'test_months': months[va:]}, 'features': checks['features'], 'first_month': months[0], 'last_month': months[-1],
            'train_through': months[tr - 1], 'validation_through': months[va - 1], 'started_at': training.get('started_at') or started.isoformat(), 'trained_at': started.isoformat(),
            'data_coverage': {k: {'first': min(v) if v else None, 'last': max(v) if v else None, 'verified_months': len(v)} for k, v in checks['series'].items()},
            'training_data_path': str(frozen.relative_to(fs.ROOT)), 'best_epoch': training.get('best_epoch'), 'epochs': json.loads(frozen.read_text())['epochs'],
            'total_epochs': training.get('epochs_completed'), 'continued_from': None, 'seed': details['seed'], 'learning_rate': settings.get('learning_rate'),
            'hidden': settings.get('hidden'), 'layers': settings.get('layers'), 'lookback': settings.get('lookback'),
            'mean': details['preprocessing']['mean'], 'sd': details['preprocessing']['sd'], 'methods': checks['methods'], 'input_tests': checks['inputs'],
            'test_settings': checks['test_settings'], 'admin_tested': True, 'artifact_reproduced': checks['reproduced'], 'downturn_evaluation': checks['downturn'],
            'compatibility_passed': checks['compatible'], 'eligible': bool(checks['eligible']), 'tested_at': now(), 'display_name': label,
            'reason': 'Best settings scan winner: all five forecasts qualified on the official holdout tests of these exact weights; administrator approval required.',
            'artifact_sha256': details['artifact_sha256'], 'training_data_sha256': details['training_data_sha256'],
            'range_note': 'Illustrative one-step residual ranges, widened by square root of horizon; not calibrated ten-year prediction intervals.',
            'scan_origin': {'trial': details['trial'], 'scan': details['scan'], 'snapshot': details['snapshot'], 'comparison': details['comparison'],
                            'scan_score': details.get('scan_score'), 'kept_at': str(home)}}
    (target / 'metadata.json').write_text(json.dumps(meta, indent=2, allow_nan=False, default=str), encoding='utf-8')
    with repo.engine.begin() as c:
        model_store.add(c, version, 'candidate', str(weights.relative_to(fs.ROOT)), meta)
        if checks['stored']:
            create.add_series_forecasts(c, checks['stored'])
    return meta


def announce(repo, version, label, details):
    live = (details.get('comparison') or {}).get('live')
    against = f" It beat the model in use ({live['id'][:8]}) on validation loss and on all five outputs." if live else ''
    repo.event('candidate', f'{label}: candidate {version[:8]} qualified 5 of 5 forecasts on the official holdout tests of its exact weights.{against} '
                            'Review it on Models > Testing; it is not live until an administrator approves it.')


def new_id():
    return uuid.uuid4().hex
