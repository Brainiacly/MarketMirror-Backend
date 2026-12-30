# /marketmirror/database/repository.py
from datetime import datetime, timezone, timedelta
from sqlalchemy import create_engine, select, insert, update, delete, func
from marketmirror.database import design
from marketmirror.database import create
from marketmirror.database import read
from marketmirror.database import model_store
from marketmirror.database.design import (market_series, data_sources, data_updates, observations, observation_revisions, forecast_runs,
                                          forecasts, forecast_checks, version_decisions, backups)


def series_key(message):
    """The series a data-job message is about: data jobs start their messages with the key, for example 'home: ...'."""
    from marketmirror.data.public_data import SERIES
    from marketmirror.data.indicators import KEYS
    message = str(message or '')
    head = message.split(':', 1)[0].strip() if ':' in message[:41] else message.strip()
    return head if head in {s[0] for s in SERIES} or head in KEYS else None


def now(): return datetime.now(timezone.utc).replace(tzinfo=None)


class Repository:
    def __init__(self, engine): self.engine = engine

    @classmethod
    def connect(cls, url): return cls(create_engine(url, pool_pre_ping=True, pool_recycle=1800))

    def initialize(self):
        """Create the report's tables and fixed rows where they are missing. Never on the old structure: tables added beside the old
        ones would stop the one-time rebuild."""
        from sqlalchemy import inspect
        from marketmirror.database import seed, upgrade
        with self.engine.connect() as c:
            old = sorted(set(inspect(c).get_table_names()) & set(upgrade.OLD_MARKERS))
        if old:
            raise upgrade.OldStructure(f'The database is in the old structure ({", ".join(old)}). Stop the service and run: '
                                       '.venv/bin/python -m scripts.rebuild_database')
        design.metadata.create_all(self.engine)
        with self.engine.begin() as c:
            seed.seed(c)

    def rows(self, statement, params=None):
        with self.engine.connect() as c: return [dict(r) for r in c.execute(statement, params or {}).mappings()]

    def snapshot(self):
        with self.engine.begin() as c:
            return ([dict(r) for r in c.execute(read.source_rows()).mappings()], [dict(r) for r in c.execute(read.all_observations()).mappings()])

    def record_update(self, key, result, message=None, retrieved_at=None, sha256=None):
        """Record a download attempt that loaded nothing: 'unchanged' (no new data), 'failed' (earlier data kept) or 'held'."""
        with self.engine.begin() as c:
            if c.execute(select(data_sources.c.source_id).where(data_sources.c.source_id == key)).first() is None:
                return None
            return c.execute(insert(data_updates).values(source_id=key, checked_at=now(), result=result, retrieved_at=retrieved_at,
                                                         file_sha256=sha256, message=(message or '')[:2000])).inserted_primary_key[0]

    def replace(self, source, rows):
        """Load one series' new download: record the update, keep every changed value's previous value, and store the observations."""
        key = source['key']
        with self.engine.begin() as c:
            sid = c.execute(select(market_series.c.series_id).where(market_series.c.code == key)).scalar_one_or_none()
            if sid is None:
                raise ValueError(f'Unknown series {key}')
            regions = {r['region'] for r in rows}
            if len(regions) > 1:
                raise ValueError(f'{key}: the download has more than one region ({", ".join(sorted(regions))})')
            backup = c.execute(select(func.max(backups.c.backup_id)).where(backups.c.finished_at.is_not(None))).scalar_one_or_none()
            stamp = now()
            update_id = c.execute(insert(data_updates).values(source_id=key, backup_id=backup, checked_at=stamp, result='loaded',
                                                              retrieved_at=source.get('retrieved_at'), file_path=f"runtime/raw/{source['sha256']}.bin",
                                                              file_sha256=source['sha256'], loaded_at=stamp)).inserted_primary_key[0]
            if source.get('url') and source['url'] != c.execute(select(data_sources.c.url).where(data_sources.c.source_id == key)).scalar_one():
                c.execute(update(data_sources).where(data_sources.c.source_id == key).values(url=source['url'][:1024]))
            old = {r.month: r.value for r in c.execute(select(observations.c.month, observations.c.value).where(observations.c.series_id == sid))}
            new = {r['month']: r['value'] for r in rows}
            changed = [dict(series_id=sid, month=m, update_id=update_id, old_value=old[m], new_value=v, detected_at=stamp, outcome='accepted', decided_at=stamp)
                       for m, v in new.items() if m in old and old[m] != v]
            gone = [m for m in old if m not in new]
            if gone:
                c.execute(delete(observations).where(observations.c.series_id == sid, observations.c.month.in_(gone)))
            for m, v in new.items():
                if m in old:
                    if old[m] != v:
                        c.execute(update(observations).where(observations.c.series_id == sid, observations.c.month == m).values(value=v, update_id=update_id))
            fresh = [dict(series_id=sid, month=m, update_id=update_id, value=v) for m, v in new.items() if m not in old]
            if fresh:
                c.execute(insert(observations), fresh)
            if changed:
                c.execute(insert(observation_revisions), changed)
            # A newly published actual is checked against every approved model's earlier forecasts. A revised actual adds evidence; the
            # earlier recorded check is not overwritten.
            if key in ('home', 'home_lower', 'home_upper', 'rent', 'stock'):
                approved = {v for v, s in model_store.states(c).items() if s in ('approved', 'retired')}
                if approved:
                    seen = {(r.run_id, r.target_month, r.actual) for r in c.execute(
                        select(forecast_checks.c.run_id, forecast_checks.c.target_month, forecast_checks.c.actual)
                        .join(forecast_runs, forecast_runs.c.run_id == forecast_checks.c.run_id).where(forecast_runs.c.series_id == sid))}
                    entries = []
                    for f in c.execute(select(forecasts.c.run_id, forecasts.c.target_month, forecast_runs.c.data_date)
                                       .join(forecast_runs, forecast_runs.c.run_id == forecasts.c.run_id)
                                       .where(forecast_runs.c.series_id == sid, forecast_runs.c.made_with.in_(approved))):
                        actual = new.get(f.target_month)
                        if actual is None or f.target_month <= f.data_date or (f.run_id, f.target_month, actual) in seen:
                            continue
                        entries.append(dict(run_id=f.run_id, target_month=f.target_month, observed_at=stamp, actual=actual))
                        seen.add((f.run_id, f.target_month, actual))
                    if entries:
                        c.execute(insert(forecast_checks), entries)

    def event(self, status, message, source=None):
        with self.engine.begin() as c:
            c.execute(create.add_event().values(occurred_at=now(), category=status[:40], description=message))
            c.execute(delete(design.events).where(design.events.c.occurred_at < now() - timedelta(days=90)))
        from marketmirror.operations.notify import KINDS, notify
        if status in KINDS:
            notify(self, status, message, logged=True)

    def survey(self, answer):
        with self.engine.begin() as c: c.execute(create.add_survey().values(answer=answer, answered_at=now()))

    def candidate(self, record):
        with self.engine.begin() as c: model_store.add(c, record['id'], record['state'], record['artifact'], record.get('metadata_json') or {})

    def models(self):
        """Every saved model as {'id','state','artifact','metadata_json'} (see model_store)."""
        with self.engine.connect() as c: return model_store.load(c)

    def transition(self, version, action, by=None):
        from marketmirror.database.update import set_model_state
        with self.engine.begin() as c:
            records = model_store.load(c, lock=True)
            target = next((r for r in records if r['id'] == version), None)
            if not target:
                raise ValueError('Unknown model')
            if action == 'approve' and target['state'] == 'candidate' and target['metadata_json'].get('eligible'):
                for r in records:
                    if r['state'] == 'approved': set_model_state(c, r['id'], 'retired', by)
                state = 'approved'
            elif action == 'rollback' and target['state'] == 'retired':
                for r in records:
                    if r['state'] == 'approved': set_model_state(c, r['id'], 'retired', by)
                state = 'restored'
            elif action == 'reject' and target['state'] == 'candidate': state = 'rejected'
            else: raise ValueError('Invalid model transition')
            set_model_state(c, version, state, by)

    def rename_model(self, version, name):
        """Give a model a name of up to 60 characters, or clear it with an empty name. Only the name changes."""
        from marketmirror.core.model_names import clean
        name = clean(name)
        with self.engine.begin() as c:
            found = model_store.load(c, lock=True, ident=version)
            if not found:
                raise ValueError('Unknown model')
            meta = dict(found[0]['metadata_json'])
            meta.pop('display_name', None)
            if name: meta['display_name'] = name
            model_store.set_meta(c, version, meta)
        return name

    def remove_rejected(self, version):
        """Only rejected database records may be removed; checkpoint files are retained."""
        with self.engine.begin() as c:
            records = model_store.load(c, lock=True)
            if version not in {r['id'] for r in records if r['state'] == 'rejected'}:
                raise ValueError('Only rejected candidates can be removed')
            model_store.remove(c, version)

    def remove_deleted(self, versions):
        """Remove the records of deleted models for good: the record, its stored forecasts and their accuracy history. Only models whose files were already deleted."""
        with self.engine.begin() as c:
            records = model_store.load(c, lock=True, deleted=True)
            gone = {r['id'] for r in records if r['state'] == 'deleted'}
            wrong = [v for v in versions if v not in gone]
            if wrong:
                raise ValueError('Only deleted models can be removed from the record.')
            for v in versions:
                model_store.remove(c, v)
        return list(versions)

    def verify_integrity(self):
        rows = self.rows(read.integrity_checks())
        expected = {table.name for table in design.metadata.sorted_tables}
        checked = {row['Table'].rsplit('.', 1)[-1] for row in rows if row['Msg_type'] == 'status' and row['Msg_text'] == 'OK'}
        if checked != expected or any(row['Msg_type'] in ('error', 'warning') for row in rows):
            raise RuntimeError('MySQL table integrity check failed')
        if self.rows(read.foreign_key_checks()) != [{'enabled': 1}]:
            raise RuntimeError('MySQL foreign-key enforcement is disabled')
