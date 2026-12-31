# /marketmirror/forecasting/model_files.py
"""Model files on disk (FR-ADM-13): sizes, files with no model record, export, import, bulk delete and the optional automatic cleanup.

The approved model and the previous approved model are never removed, by hand in bulk or by the cleanup.
An imported model always arrives as a candidate that must be tested again before it can be approved.
"""
import hashlib
import io
import json
import re
import shutil
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from marketmirror.core import config
from marketmirror.forecasting.artifact_paths import model_path

EXPORTED = ('weights.pt', 'training-data.json', 'metadata.json', 'TrainingSummary.txt', 'TrainingEpochs.csv')
REQUIRED = ('weights.pt', 'training-data.json', 'metadata.json')
MANIFEST = 'manifest.json'
MAX_IMPORT_BYTES = 200 * 1024 * 1024
CLEANUP_KEY = 'model_cleanup'
CLEANUP_DEFAULTS = {'enabled': False, 'keep': 10, 'older_than_days': 90, 'every_days': 7, 'last_run': None}
VERSION = re.compile(r'[0-9a-f]{32}')


def models_root(root=None):
    return (root or config.ROOT) / 'runtime' / 'models'


def folder_of(record, root=None):
    try:
        return model_path(root or config.ROOT, record['artifact']).parent
    except (ValueError, KeyError, TypeError):
        return None


def size_of(path):
    if path is None or not path.exists():
        return 0
    return sum(p.stat().st_size for p in path.rglob('*') if p.is_file())


def readable(size):
    for unit in ('bytes', 'KB', 'MB'):
        if size < 1024:
            return f'{size:,.0f} {unit}' if unit == 'bytes' else f'{size:,.1f} {unit}'
        size /= 1024
    return f'{size:,.1f} GB'


def previous_approved(records):
    """The earlier approved version that Restore would bring back: the newest retired model."""
    retired = [r for r in records if r['state'] == 'retired']
    return max(retired, key=lambda r: (r.get('metadata_json') or {}).get('trained_at', ''), default=None)


def protected(records):
    """The approved model and the previous approved model."""
    keep = {r['id'] for r in records if r['state'] == 'approved'}
    prior = previous_approved(records)
    if prior:
        keep.add(prior['id'])
    return keep


def inventory(repo, root=None):
    """Every model with the size of its files, and any model folder that has no model record."""
    records = repo.models()
    keep = protected(records)
    rows, known = [], set()
    base = models_root(root)
    for r in records:
        place = folder_of(r, root)
        details = base / r['id']  # each model's details.json folder (model_store) belongs to that model, never a leftover
        known.add(details.resolve())
        if place is not None:
            known.add(place.resolve())
        extra = size_of(details) if details.is_dir() and (place is None or details.resolve() != place.resolve()) else 0
        rows.append({'id': r['id'], 'state': r['state'], 'bytes': size_of(place) + extra, 'missing': place is None or not place.is_dir(),
                     'protected': r['id'] in keep, 'trained_at': (r.get('metadata_json') or {}).get('trained_at'),
                     'name': (r.get('metadata_json') or {}).get('display_name')})
    orphans = []
    if base.is_dir():
        for place in sorted(p for p in base.iterdir() if p.is_dir()):
            if place.resolve() not in known:
                orphans.append({'name': place.name, 'bytes': size_of(place)})
    return {'models': rows, 'orphans': orphans, 'total': sum(r['bytes'] for r in rows) + sum(o['bytes'] for o in orphans)}


def remove_orphan_folders(repo, names, root=None):
    allowed = {o['name'] for o in inventory(repo, root)['orphans']}
    base = models_root(root).resolve()
    removed = []
    for name in names:
        if name not in allowed:
            continue
        place = (base / name).resolve()
        if place.parent == base and place.is_dir():
            shutil.rmtree(place, ignore_errors=True)
            removed.append(name)
    return removed


KEEP_REPLACED_DAYS = 90  # NFR-BRS-02: replaced model versions are kept for 90 days


def replaced_recently(repo, records=None, days=KEEP_REPLACED_DAYS):
    """Models that were in use and were replaced within the last 90 days (NFR-BRS-02): they cannot be deleted yet."""
    from datetime import timedelta
    from sqlalchemy import select, func
    try:
        from marketmirror.database.design import version_decisions as vd
        with repo.engine.begin() as c:
            rows = c.execute(select(vd.c.version_id, func.max(vd.c.decided_at)).where(vd.c.decision == 'retired').group_by(vd.c.version_id)).all()
    except Exception:
        return set()
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)
    states = {r['id']: r['state'] for r in (records if records is not None else repo.models())}
    return {v for v, when in rows if when is not None and when.replace(tzinfo=None) >= cutoff and states.get(v) == 'retired'}


def delete_many(repo, versions):
    """Delete several models that are not in use. The approved and previous approved models, and models replaced in the last 90 days, are refused."""
    from marketmirror.forecasting.five_series import delete_model
    records = repo.models()
    keep = protected(records) | replaced_recently(repo, records)
    known = {r['id'] for r in records}
    wrong = [v for v in versions if not VERSION.fullmatch(v) or v not in known]
    if wrong:
        raise ValueError('Choose saved models only.')
    blocked = [v[:8] for v in versions if v in keep]
    if blocked:
        raise ValueError('The model in use, the previous approved model and models replaced in the last 90 days are kept (NFR-BRS-02) and cannot be deleted: ' + ', '.join(blocked))
    for v in versions:
        delete_model(repo, v)
    return list(versions)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def export_zip(repo, versions, root=None):
    """One .zip with a folder per model and a manifest of SHA-256 checksums, for example to keep on a USB drive."""
    records = {r['id']: r for r in repo.models()}
    wrong = [v for v in versions if v not in records]
    if wrong or not versions:
        raise ValueError('Choose saved models to export.')
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        for v in versions:
            record = records[v]
            place = folder_of(record, root)
            if place is None or not (place / 'weights.pt').is_file():
                raise ValueError(f'The files of model {v[:8]} are missing, so it cannot be exported.')
            files = {}
            for name in EXPORTED:
                path = place / name
                if path.is_file():
                    data = path.read_bytes()
                    files[name] = sha(data)
                    archive.writestr(f'{v}/{name}', data)
            manifest = {'version': v, 'state_when_exported': record['state'], 'exported_at': datetime.now(timezone.utc).isoformat(), 'files': files}
            archive.writestr(f'{v}/{MANIFEST}', json.dumps(manifest, indent=2))
    return buffer.getvalue()


def import_zip(repo, data, root=None):
    """Bring back exported models. Each one is checked against its manifest and saved as a candidate that must be tested again."""
    from marketmirror.database import model_store
    if len(data) > MAX_IMPORT_BYTES:
        raise ValueError('The file is larger than 200 MB.')
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ValueError('This is not a Market Mirror model export (.zip).') from None
    known = {r['id'] for r in repo.models()}
    with repo.engine.connect() as c:
        gone = {r['id'] for r in model_store.load(c, deleted=True)} - known  # deleted here earlier: their history is kept, so the files are restored to it
    grouped = {}
    if sum(i.file_size for i in archive.infolist()) > MAX_IMPORT_BYTES * 2:
        raise ValueError('The export unpacks to more than 400 MB, so it was not read.')
    for info in archive.infolist():
        if info.is_dir():
            continue
        parts = PurePosixPath(info.filename).parts
        if len(parts) != 2 or not VERSION.fullmatch(parts[0]) or parts[1] not in EXPORTED + (MANIFEST,) or info.file_size > MAX_IMPORT_BYTES:
            raise ValueError(f'Unexpected file in the export: {info.filename}')
        grouped.setdefault(parts[0], {})[parts[1]] = archive.read(info)
    if not grouped:
        raise ValueError('The export has no models.')
    imported = []
    for version, files in grouped.items():
        if version in known:
            raise ValueError(f'Model {version[:8]} is already saved here.')
        manifest = json.loads(files.get(MANIFEST, b'{}') or b'{}')
        if manifest.get('version') != version or any(n not in files for n in REQUIRED):
            raise ValueError(f'Model {version[:8]} is incomplete in this export.')
        for name, checksum in (manifest.get('files') or {}).items():
            if name not in files or sha(files[name]) != checksum:
                raise ValueError(f'Model {version[:8]}: {name} does not match its checksum, so the file was changed or damaged.')
        meta = json.loads(files['metadata.json'])
        if meta.get('artifact_sha256') and sha(files['weights.pt']) != meta['artifact_sha256']:
            raise ValueError(f'Model {version[:8]}: the weights do not match the model details.')
        stamp = datetime.now(timezone.utc).strftime('%Y-%m-%d_%H-%M-%S_UTC')
        place = models_root(root) / f'{stamp}_imported_{version}'
        place.mkdir(parents=True, exist_ok=False)
        for name, content in files.items():
            if name != MANIFEST:
                (place / name).write_bytes(content)
        base = root or config.ROOT
        meta.update(admin_tested=False, eligible=False, imported_at=datetime.now(timezone.utc).isoformat(),
                    reason='Imported from an export file. Test it again before it can be approved.',
                    training_data_path=str((place / 'training-data.json').relative_to(base)))
        (place / 'metadata.json').write_text(json.dumps(meta, indent=2, allow_nan=False), encoding='utf-8')
        with repo.engine.begin() as c:
            if version in gone:
                model_store.undelete(c, version, str((place / 'weights.pt').relative_to(base)), meta)
            else:
                model_store.add(c, version, 'candidate', str((place / 'weights.pt').relative_to(base)), meta)
        imported.append(version)
    return imported


def cleanup_settings(repo):
    from marketmirror.operations import automation
    saved = automation.load(repo, CLEANUP_KEY) or {}
    return {**CLEANUP_DEFAULTS, **{k: v for k, v in saved.items() if k in CLEANUP_DEFAULTS}}


def save_cleanup(repo, data):
    from marketmirror.operations import automation
    try:
        values = {'enabled': str(data.get('enabled', 'false')).lower() in ('true', 'on', '1', 'yes'),
                  'keep': int(data.get('keep', CLEANUP_DEFAULTS['keep'])),
                  'older_than_days': int(data.get('older_than_days', CLEANUP_DEFAULTS['older_than_days'])),
                  'every_days': int(data.get('every_days', CLEANUP_DEFAULTS['every_days']))}
    except (TypeError, ValueError):
        raise ValueError('Cleanup settings must be whole numbers.') from None
    if not 1 <= values['keep'] <= 500 or not 1 <= values['older_than_days'] <= 3650 or not 1 <= values['every_days'] <= 365:
        raise ValueError('Keep 1 to 500 models, older than 1 to 3,650 days, every 1 to 365 days.')
    values['last_run'] = cleanup_settings(repo).get('last_run')
    automation.save(repo, CLEANUP_KEY, values)
    return values


def cleanup_candidates(repo, settings, now=None):
    """Models the cleanup would remove: not protected, older than the set age, and beyond the newest ones kept."""
    now = now or datetime.now(timezone.utc)
    records = repo.models()
    keep = protected(records) | replaced_recently(repo, records)
    removable = [r for r in records if r['id'] not in keep and r['state'] != 'approved']
    removable.sort(key=lambda r: (r.get('metadata_json') or {}).get('trained_at', ''), reverse=True)
    out = []
    for r in removable[settings['keep']:]:
        trained = (r.get('metadata_json') or {}).get('trained_at')
        try:
            when = datetime.fromisoformat(trained)
            when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            continue
        if now - when >= timedelta(days=settings['older_than_days']):
            out.append(r['id'])
    return out


def run_cleanup(repo, now=None, force=False):
    """Runs when turned on and due; returns the deleted versions."""
    from marketmirror.operations import automation
    settings = cleanup_settings(repo)
    now = now or datetime.now(timezone.utc)
    if not force:
        if not settings['enabled']:
            return []
        if settings.get('last_run'):
            last = datetime.fromisoformat(settings['last_run'])
            last = last if last.tzinfo else last.replace(tzinfo=timezone.utc)
            if now - last < timedelta(days=settings['every_days']):
                return []
    doomed = cleanup_candidates(repo, settings, now)
    if doomed:
        delete_many(repo, doomed)
        repo.event('admin', f'Automatic model cleanup deleted {len(doomed)} model' + ('s' if len(doomed) != 1 else '') + ': ' + ', '.join(v[:8] for v in doomed))
    automation.save(repo, CLEANUP_KEY, dict(settings, last_run=now.isoformat()))
    return doomed
