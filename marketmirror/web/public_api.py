# /marketmirror/web/public_api.py
"""FR-RES-08 status page: maintenance notices, data dates by source, model version, training date and accuracy."""
from marketmirror.data.public_data import SERIES
from marketmirror.data.prepared_market import published
from marketmirror.database import read
from marketmirror.operations.notices import upcoming


def overview(repo):
    prepared = published(repo)
    verified = prepared.get('verified', {})
    downloads = {s['key']: s['retrieved_at'] for s in repo.rows(read.source_rows())}
    approved = next((m for m in repo.rows(read.model_rows()) if m['state'] == 'approved'), None)
    model = None
    if approved:
        meta = approved.get('metadata_json') or {}
        model = {'id': approved['id'], 'trained_at': meta.get('trained_at'),
                 'accuracy': [{'series': k, 'method': v.get('method'), 'error': v.get('lstm_error') if v.get('method') == 'lstm' else v.get('baseline_error'),
                               'limit': v.get('error_limit')} for k, v in (meta.get('methods') or {}).items() if isinstance(v, dict)]}
    sources = [{'key': key, 'name': name, 'provider': provider, 'url': url,
                'latest': max(verified.get(key, {}) or [None], key=lambda m: m or ''),
                'downloaded': str(downloads[key]) if key in downloads else None} for key, name, _, provider, url in SERIES]
    return {'maintenance': upcoming(repo), 'updated': prepared.get('created_at'), 'model': model, 'sources': sources}
