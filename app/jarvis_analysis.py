"""Confirmed bounded source analysis; interrupted paid calls never auto-retry."""
from contextlib import contextmanager
from pathlib import Path
import hashlib
import json
import sqlite3
import time
import uuid

MAX_INPUT_CHARS = 12000
MAX_OBJECTIVE = 1024
MAX_OUTPUT_CHARS = 8192
DAILY_CALL_LIMIT = 3
STALE_SECONDS = 60


def packed(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))


def fingerprint(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


FAILURE_REASONS={'max_tokens','incomplete_stop','unsupported_response','empty_response','request_verification_failed','invalid_response','provider_timeout','provider_rejected','provider_error'}

class AnalysisResponseError(ValueError):
    def __init__(self,reason):
        self.reason=reason if reason in FAILURE_REASONS else 'invalid_response'
        super().__init__('Analysis response could not be verified.')

def safe_failure(error,provider_started):
    reason=getattr(error,'reason',None)
    if reason not in FAILURE_REASONS:
        if not provider_started:reason='request_verification_failed'
        elif isinstance(error,TimeoutError) or 'timeout' in type(error).__name__.lower():reason='provider_timeout'
        elif type(getattr(error,'status_code',None)) is int:reason='provider_rejected'
        else:reason='provider_error'
    result={'failure_reason':reason}
    status=getattr(error,'status_code',None)
    if type(status) is int and 100<=status<=599:result['http_status']=status
    return result

class AnalysisStore:
    def __init__(self, path, missions, provider, model, clock=time.time, origins=('local','telegram')):
        if not isinstance(origins,tuple) or not origins or any(origin not in ('local','telegram') for origin in origins):raise ValueError('Invalid analysis worker origins.')
        self.origins=origins
        self.path = Path(path)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        self.missions,self.provider,self.model,self.clock = missions,provider,model,clock
        if not isinstance(model,str) or not model or len(model)>100:
            raise ValueError('Analysis model is not configured.')
        with self._db() as db:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version not in (0,1):raise ValueError('Unsupported analysis database version.')
            if version == 0:
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():raise ValueError('Refusing unrelated database.')
                db.execute('''CREATE TABLE analyses(id TEXT PRIMARY KEY,origin TEXT NOT NULL,source_id TEXT NOT NULL,
                    objective TEXT NOT NULL,payload TEXT NOT NULL,payload_hash TEXT NOT NULL,model TEXT NOT NULL,status TEXT NOT NULL,
                    created REAL NOT NULL,started REAL,day TEXT,result TEXT,result_hash TEXT,usage TEXT)''')
                db.execute('PRAGMA user_version=1')
            if [r[1] for r in db.execute('PRAGMA table_info(analyses)')] != ['id','origin','source_id','objective','payload','payload_hash','model','status','created','started','day','result','result_hash','usage']:
                raise ValueError('Invalid analysis schema.')

    @contextmanager
    def _db(self):
        db=sqlite3.connect(self.path,timeout=5);db.row_factory=sqlite3.Row
        try:
            with db:yield db
        finally:db.close()

    def _snapshot(self, source_id, origin):
        row=self.missions.get(source_id,include_report=True,origin=origin)
        if row['status']!='completed':raise ValueError('Complete and verify the source mission first.')
        ids=self.missions._members(source_id,origin) if str(source_id).startswith('group-') else [source_id]
        if not 1<=len(ids)<=5:raise ValueError('Select at most five verified files.')
        files=[]
        for number,ident in enumerate(ids,1):
            self.missions.get(ident,include_report=True,origin=origin)
            with self.missions._db() as db:
                source=db.execute('SELECT source,source_hash FROM missions WHERE id=? AND origin=?',(ident,origin)).fetchone()
            path,data,text=self.missions._read(source['source'])
            if hashlib.sha256(data).hexdigest()!=source['source_hash']:raise ValueError('A source changed; create and verify a new report mission.')
            limit=MAX_INPUT_CHARS//len(ids)
            files.append(dict(label=f'F{number}',name=path.name,sha256=source['source_hash'],text=text[:limit],truncated=len(text)>limit,original_chars=len(text)))
        return dict(files=files,input_chars=sum(len(f['text']) for f in files))

    def prepare(self, source_id, objective, origin):
        if origin not in ('local','telegram'):raise ValueError('Unknown conversation.')
        if not isinstance(objective,str) or not objective.strip() or len(objective)>MAX_OBJECTIVE:raise ValueError('Provide an analysis objective of 1–1024 characters.')
        payload=self._snapshot(source_id,origin)
        return dict(name='start_analysis_report',origin=origin,source_id=source_id,objective=objective,
                    model=self.model,snapshot_hash=fingerprint(packed(payload)),file_count=len(payload['files']),
                    input_chars=payload['input_chars'],partial=any(f['truncated'] for f in payload['files']),
                    sources=[dict(label=f['label'],name=f['name'],sha256=f['sha256']) for f in payload['files']])

    def commit(self, proposal, origin, cancelled=lambda:False):
        if origin not in ('local','telegram') or proposal.get('origin')!=origin:raise ValueError('Confirm in the originating conversation.')
        if proposal.get('model')!=self.model:raise ValueError('Model configuration changed; prepare again.')
        payload=self._snapshot(proposal['source_id'],origin)
        if fingerprint(packed(payload))!=proposal['snapshot_hash']:raise ValueError('Sources changed after the preview; prepare again.')
        ident='analysis-'+uuid.uuid4().hex
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            if cancelled():raise ValueError('Stopped before queuing analysis.')
            if db.execute("SELECT COUNT(*) FROM analyses WHERE origin=? AND status IN ('queued','running')",(origin,)).fetchone()[0]>=8:raise ValueError('This conversation has eight active analyses.')
            db.execute('INSERT INTO analyses(id,origin,source_id,objective,payload,payload_hash,model,status,created) VALUES (?,?,?,?,?,?,?,?,?)',
                       (ident,origin,proposal['source_id'],proposal['objective'],packed(payload),fingerprint(packed(payload)),self.model,'queued',self.clock()))
        return self.get(ident,origin)

    def _reconcile(self,db):
        db.execute("UPDATE analyses SET status='unknown' WHERE status='running' AND started<=?",(self.clock()-STALE_SECONDS,))

    def get(self, ident, origin, include_text=False):
        if origin not in ('local','telegram'):raise ValueError('Unknown conversation.')
        with self._db() as db:
            self._reconcile(db)
            if ident is None:
                row=db.execute('SELECT * FROM analyses WHERE origin=? ORDER BY created DESC,rowid DESC LIMIT 1',(origin,)).fetchone()
            else:row=db.execute('SELECT * FROM analyses WHERE id=? AND origin=?',(ident,origin)).fetchone()
        if row is None:raise ValueError('Analysis report not found.')
        value={key:row[key] for key in ('id','source_id','objective','model','status')}
        payload=json.loads(row['payload'])
        value.update(file_count=len(payload['files']),input_chars=payload['input_chars'],partial_source=any(f['truncated'] for f in payload['files']),attempt_reserved=row['started'] is not None)
        if row['status']=='unknown':
            try:failure=json.loads(row['usage'] or '{}')
            except (ValueError,TypeError):failure={}
            reason=failure.get('failure_reason')
            if reason in FAILURE_REASONS:value['failure_reason']=reason
            status=failure.get('http_status')
            if type(status) is int and 100<=status<=599:value['http_status']=status
        if row['status']=='completed':
            if not row['result'] or len(row['result'])>MAX_OUTPUT_CHARS or fingerprint(row['result'])!=row['result_hash']:raise ValueError('Saved report failed integrity verification.')
            value['sources']=[{k:v for k,v in f.items() if k!='text'} for f in payload['files']]
            value['usage']=json.loads(row['usage'] or '{}')
            value['sha256']=row['result_hash']
            if include_text:value['text']=row['result']
        return value

    def cancel(self, ident, origin):
        row=self.get(ident,origin)
        with self._db() as db:db.execute("UPDATE analyses SET status='cancelled' WHERE id=? AND origin=? AND status IN ('queued','running')",(row['id'],origin))
        return self.get(row['id'],origin)

    def tick(self):
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE');self._reconcile(db)
            row=db.execute("SELECT * FROM analyses WHERE status='queued' AND origin IN ("+",".join("?" for _ in self.origins)+") ORDER BY created,rowid LIMIT 1",self.origins).fetchone()
            if row is None:return None
            day=time.strftime('%Y-%m-%d',time.gmtime(self.clock()))
            used=db.execute('SELECT COUNT(*) FROM analyses WHERE day=?',(day,)).fetchone()[0]
            if used>=DAILY_CALL_LIMIT:
                db.execute("UPDATE analyses SET status='blocked' WHERE id=?",(row['id'],))
                return dict(id=row['id'],status='blocked',message='Daily analysis call limit reached; no call sent.')
            db.execute("UPDATE analyses SET status='running',started=?,day=? WHERE id=?",(self.clock(),day,row['id']))
        # Reservation is durable BEFORE the external call. Never retry a reserved job.
        provider_started=False
        try:
            if (len(row['payload'])>100000 or fingerprint(row['payload'])!=row['payload_hash'] or row['model']!=self.model
                    or not 1<=len(row['objective'])<=MAX_OBJECTIVE):raise ValueError('Stored request failed verification.')
            payload=json.loads(row['payload'])
            if (not isinstance(payload.get('files'),list) or not 1<=len(payload['files'])<=5
                    or sum(len(f['text']) for f in payload['files'])>MAX_INPUT_CHARS):raise ValueError('Stored request exceeds limits.')
            provider_started=True
            response=self.provider(dict(objective=row['objective'],**payload),row['model'])
            text=response['text']
            if not isinstance(text,str) or not text.strip() or len(text)>MAX_OUTPUT_CHARS:raise AnalysisResponseError('invalid_response')
            usage=response.get('usage',{})
            with self._db() as db:
                db.execute("UPDATE analyses SET status='completed',result=?,result_hash=?,usage=? WHERE id=? AND status='running'",
                           (text,fingerprint(text),packed(usage),row['id']))
        except Exception as error:
            failure=safe_failure(error,provider_started)
            print('[Report analysis] '+packed(failure),flush=True)
            with self._db() as db:db.execute("UPDATE analyses SET status='unknown',usage=? WHERE id=? AND status='running'",(packed(failure),row['id']))
        return self.get(row['id'],row['origin'])
