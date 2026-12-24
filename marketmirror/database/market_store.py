# /marketmirror/database/market_store.py
"""The published market data (what the public site and comparisons use).

Observations live in the database. The estimates that fill gaps are worked out from the observations and the estimation rules, and the
published forecasts are made from the approved model, so neither is stored as a database fact: each publication is kept as a file,
runtime/prepared/<version>/market.json, and system_settings.active_market names the one in use."""
import json
from pathlib import Path


def _folder(version):
    from marketmirror.core.config import ROOT
    return ROOT / 'runtime' / 'prepared' / version


def save(c, payload):
    """Write the publication (everything except the observations, which are read from the database when it is loaded)."""
    folder = _folder(payload['version'])
    folder.mkdir(parents=True, exist_ok=True)
    body = {k: v for k, v in payload.items() if k != 'verified'}
    body['coverage'] = {k: max(months) for k, months in payload['verified'].items() if months}
    tmp = folder / 'market.tmp'
    tmp.write_text(json.dumps(body, allow_nan=False, separators=(',', ':')), encoding='utf8')
    tmp.replace(folder / 'market.json')


def load(c, version, series_keys, verified):
    """The publication as one record, with `verified` (the current observed values) supplied by the caller."""
    path = _folder(version) / 'market.json'
    try:
        body = json.loads(path.read_text(encoding='utf8'))
    except (OSError, ValueError):
        return {}
    est = {k: {} for k in series_keys}
    est.update(body.get('estimates') or {})
    fc = {k: {} for k in series_keys}
    fc.update(body.get('forecasts') or {})
    return {'version': body['version'], 'created_at': body['created_at'], 'data_sha256': body['data_sha256'], 'verified': verified,
            'estimates': est, 'forecasts': fc, 'model_id': body.get('model_id'), 'report': body.get('report') or {}, 'coverage': body.get('coverage') or {}}


def remove_others(c, keep):
    """Delete every publication except `keep`."""
    import shutil
    from marketmirror.core.config import ROOT
    root = ROOT / 'runtime' / 'prepared'
    removed = 0
    if root.is_dir():
        for folder in root.iterdir():
            if folder.is_dir() and folder.name != keep and (folder / 'market.json').is_file():
                shutil.rmtree(folder, ignore_errors=True)
                removed += 1
    return removed
