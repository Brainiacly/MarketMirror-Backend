# /marketmirror/database/repository.py
from datetime import datetime,timezone,timedelta
from sqlalchemy import create_engine,select,insert
from marketmirror.database import schema
from marketmirror.database import create
from marketmirror.database import read
from marketmirror.database import update
from marketmirror.database import delete
from marketmirror.database import model_store

def series_key(message):
    """The series a data-job message is about: data jobs start their messages with the key, for example 'home: ...'."""
    from marketmirror.data.public_data import SERIES
    from marketmirror.data.indicators import KEYS
    message=str(message or '')
    head=message.split(':',1)[0].strip() if ':' in message[:41] else message.strip()
    return head if head in {s[0] for s in SERIES} or head in KEYS else None

def now(): return datetime.now(timezone.utc).replace(tzinfo=None)

class Repository:
    def __init__(self,engine): self.engine=engine
    @classmethod
    def connect(cls,url): return cls(create_engine(url,pool_pre_ping=True,pool_recycle=1800))
    def initialize(self): schema.metadata.create_all(self.engine)
    def rows(self,statement,params=None):
        with self.engine.connect() as c: return [dict(r) for r in c.execute(statement,params or {}).mappings()]
    def snapshot(self):
        with self.engine.begin() as c:
            return ([dict(r) for r in c.execute(read.source_rows()).mappings()], [dict(r) for r in c.execute(read.all_observations()).mappings()])
    def replace(self,source,rows):
        with self.engine.begin() as c:
            existing=c.execute(read.source_rows()).mappings().all()
            key=source['key']
            if any(r['key']==key for r in existing):
                old={(r['region'],r['month']):r['value'] for r in c.execute(select(schema.observations).where(schema.observations.c.source==key)).mappings()}
                changes=[dict(source=key,region=r['region'],month=r['month'],old_value=old[(r['region'],r['month'])],new_value=r['value'],recorded_at=now()) for r in rows if (r['region'],r['month']) in old and old[(r['region'],r['month'])]!=r['value']]
                if changes:c.execute(insert(schema.observation_revisions),changes)
                c.execute(update.update_source(),dict(source_key=key,new_url=source['url'],new_date=source['retrieved_at'],new_sha=source['sha256']))
                c.execute(delete.delete_source_observations(),{'source_key':key})
            else: c.execute(create.add_source(),source)
            c.execute(create.add_observations(),rows)
            # Compare the newly published actual with every previously approved forecast. A revised actual adds evidence; the previous recorded error is not overwritten.
            if key in ('home','home_lower','home_upper','rent','stock'):
                published={(r['region'],r['month']):r['value'] for r in rows}
                q=read.series_forecast_rows(schema.series_forecasts.c.series==key,schema.series_forecasts.c.model_id.in_(select(schema.models.c.id).where(schema.models.c.state.in_(['approved','retired']))))
                seen={(r['model_id'],r['series'],r['month'],r['method'],r['actual']) for r in c.execute(select(schema.forecast_evaluations).where(schema.forecast_evaluations.c.series==key)).mappings()}
                entries=[]
                for f in c.execute(q).mappings():
                    region='US' if key=='stock' else f['region'];actual=published.get((region,f['month']))
                    if actual is None or f['month']<=f['as_of']:continue
                    ident=(f['model_id'],key,f['month'],f['method'],actual)
                    if ident in seen:continue
                    entries.append(dict(model_id=f['model_id'],series=key,month=f['month'],method=f['method'],actual=actual,observed_at=now()));seen.add(ident)
                if entries:c.execute(insert(schema.forecast_evaluations),entries)
    def event(self,status,message,source=None):
        if source is None:
            source=series_key(message)
        with self.engine.begin() as c:
            c.execute(create.add_event(),dict(created_at=now(),status=status,message=message,source=source))
            c.execute(delete.purge_events(),dict(cutoff=now()-timedelta(days=90)))
        if status in ('failed','review','backup_failed','candidate'):
            from marketmirror.operations.notify import notify
            notify(self,status,message)
    def survey(self,answer):
        with self.engine.begin() as c: c.execute(create.add_survey(),dict(answer=answer,created_at=now()))
    def candidate(self,record):
        with self.engine.begin() as c: model_store.add(c,record['id'],record['state'],record['artifact'],record.get('metadata_json') or {})
    def models(self):
        """Every saved model as {'id','state','artifact','metadata_json'} (see model_store)."""
        with self.engine.connect() as c: return model_store.load(c)
    def transition(self,version,action):
        with self.engine.begin() as c:
            records=model_store.load(c,lock=True)
            target=next((r for r in records if r['id']==version),None)
            if not target:
                raise ValueError('Unknown model')
            if action=='approve' and target['state']=='candidate' and target['metadata_json'].get('eligible'):
                for r in records:
                    if r['state']=='approved': c.execute(update.set_model_state(),dict(version=r['id'],new_state='retired'))
                state='approved'
            elif action=='rollback' and target['state']=='retired':
                for r in records:
                    if r['state']=='approved': c.execute(update.set_model_state(),dict(version=r['id'],new_state='retired'))
                state='approved'
            elif action=='reject' and target['state']=='candidate': state='rejected'
            else: raise ValueError('Invalid model transition')
            c.execute(update.set_model_state(),dict(version=version,new_state=state))

    def rename_model(self,version,name):
        """Give a model a name of up to 60 characters, or clear it with an empty name. Only the name changes."""
        from marketmirror.core.model_names import clean
        name=clean(name)
        with self.engine.begin() as c:
            found=model_store.load(c,lock=True,ident=version)
            if not found:
                raise ValueError('Unknown model')
            meta=dict(found[0]['metadata_json'])
            meta.pop('display_name',None)
            if name: meta['display_name']=name
            model_store.set_meta(c,version,meta)
        return name

    def remove_rejected(self,version):
        """Only rejected database records may be removed; checkpoint files are retained."""
        with self.engine.begin() as c:
            records=model_store.load(c,lock=True)
            rejected_ids={r['id'] for r in records if r['state']=='rejected'}
            if version not in rejected_ids:
                raise ValueError('Only rejected candidates can be removed')
            if any(r['id']==version and r.get('metadata_json',{}).get('protocol')=='five-v1' for r in records):
                c.execute(delete.delete_forecast_evaluations(),{'version':version});c.execute(delete.delete_series_forecasts(),{'version':version});c.execute(delete.delete_forecast_runs(),{'version':version})
            model_store.delete_all_details(c,version)
            c.execute(delete.delete_rejected_model(),{'version':version})

    def verify_integrity(self):
        from marketmirror.database.schema import metadata
        rows = self.rows(read.integrity_checks())
        expected = {table.name for table in metadata.sorted_tables}
        checked = {row['Table'].rsplit('.', 1)[-1] for row in rows if row['Msg_type']=='status' and row['Msg_text']=='OK'}
        if checked != expected or any(row['Msg_type'] in ('error','warning') for row in rows):
            raise RuntimeError('MySQL table integrity check failed')
        if self.rows(read.foreign_key_checks()) != [{'enabled':1}]:
            raise RuntimeError('MySQL foreign-key enforcement is disabled')


