"""Registered report artifacts and at-most-one automatic owner Telegram send attempt."""
from contextlib import contextmanager
from pathlib import Path
import hashlib
import sqlite3
import time
import uuid

MAX_BYTES=1024*1024

class DeliveryStore:
    def __init__(self,path,roots,sender_factory,clock=time.time):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
        self.roots=tuple(Path(root).resolve() for root in roots)
        self.sender_factory,self.clock=sender_factory,clock
        with self._db() as db:
            version=db.execute('PRAGMA user_version').fetchone()[0]
            if version not in (0,1):raise ValueError('Unsupported delivery database.')
            if version==0:
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():raise ValueError('Unrelated delivery database.')
                db.execute('CREATE TABLE artifacts(path TEXT NOT NULL,sha TEXT NOT NULL,origin TEXT NOT NULL,analysis_id TEXT NOT NULL,PRIMARY KEY(path,origin))')
                db.execute('CREATE TABLE deliveries(id TEXT PRIMARY KEY,origin TEXT NOT NULL,path TEXT NOT NULL,sha TEXT NOT NULL,owner INTEGER NOT NULL,bot TEXT NOT NULL,status TEXT NOT NULL,started REAL NOT NULL,day TEXT NOT NULL,message_id INTEGER,UNIQUE(sha,owner,bot))')
                db.execute('PRAGMA user_version=1')
            if ([r[1] for r in db.execute('PRAGMA table_info(artifacts)')]!=['path','sha','origin','analysis_id']
                    or [r[1] for r in db.execute('PRAGMA table_info(deliveries)')]!=['id','origin','path','sha','owner','bot','status','started','day','message_id']):raise ValueError('Invalid delivery schema.')

    @contextmanager
    def _db(self):
        db=sqlite3.connect(self.path,timeout=5);db.row_factory=sqlite3.Row
        try:
            with db:yield db
        finally:db.close()

    def record(self,path,sha,origin,analysis_id):
        if origin not in ('local','telegram'):raise ValueError('Unknown conversation.')
        with self._db() as db:db.execute('INSERT OR REPLACE INTO artifacts VALUES (?,?,?,?)',(str(Path(path).resolve()),sha,origin,analysis_id))

    def _artifact(self,path,origin):
        if origin not in ('local','telegram') or not isinstance(path,str):raise ValueError('Invalid delivery request.')
        raw=Path(path)
        if not raw.is_absolute() or raw.is_symlink():raise ValueError('Select a registered absolute report path.')
        target=raw.resolve(strict=True)
        if target.suffix.lower() not in ('.docx','.txt') or not target.is_file() or not any(target.is_relative_to(root) for root in self.roots):raise ValueError('Report is outside approved folders/types.')
        with self._db() as db:row=db.execute('SELECT * FROM artifacts WHERE path=? AND origin=?',(str(target),origin)).fetchone()
        if row is None:raise ValueError('Export this report with JARVIS first; arbitrary files cannot be sent.')
        with target.open('rb') as file:data=file.read(MAX_BYTES+1)
        if not data or len(data)>MAX_BYTES or hashlib.sha256(data).hexdigest()!=row['sha']:raise ValueError('Registered report changed or exceeds the size limit.')
        return target,data,dict(row)

    @staticmethod
    def _identity(sender):
        if type(sender.owner) is not int or sender.owner<=0 or not isinstance(sender.fingerprint,str) or len(sender.fingerprint)!=64:raise ValueError('Invalid paired owner/bot.')
        return sender.owner,sender.fingerprint

    def prepare(self,path,origin):
        target,data,row=self._artifact(path,origin)
        try:
            owner,bot=self._identity(self.sender_factory())
        except Exception:
            raise ValueError('Saved Telegram pairing is unavailable.') from None
        return dict(name='send_report_telegram',origin=origin,path=str(target),sha=row['sha'],size=len(data),analysis_id=row['analysis_id'],owner=owner,bot=bot)

    def get(self,ident,origin):
        if origin not in ('local','telegram'):raise ValueError('Unknown conversation.')
        with self._db() as db:
            db.execute("UPDATE deliveries SET status='unknown' WHERE status='sending' AND started<=?",(self.clock()-90,))
            row=(db.execute('SELECT * FROM deliveries WHERE origin=? ORDER BY started DESC,rowid DESC LIMIT 1',(origin,)).fetchone() if ident is None else db.execute('SELECT * FROM deliveries WHERE id=? AND origin=?',(ident,origin)).fetchone())
        if row is None:raise ValueError('Delivery not found.')
        return dict(id=row['id'],status=row['status'],filename=Path(row['path']).name,sha256=row['sha'],message_id=row['message_id'])

    def commit(self,proposal,*,origin,cancelled=lambda:False):
        result=dict(tool='send_report_telegram',ok=False,status='blocked',verified=False)
        ident=None
        try:
            if origin not in ('local','telegram') or proposal.get('origin')!=origin:raise ValueError('Wrong conversation.')
            target,data,row=self._artifact(proposal['path'],origin)
            sender=self.sender_factory();owner,bot=self._identity(sender)
            if (row['sha']!=proposal['sha'] or len(data)!=proposal['size'] or owner!=proposal['owner'] or bot!=proposal['bot']):raise ValueError('File or pairing changed; prepare again.')
            with self._db() as db:
                db.execute('BEGIN IMMEDIATE')
                if cancelled():return dict(result,status='cancelled',message='Stopped before sending the report.')
                previous=db.execute('SELECT id FROM deliveries WHERE sha=? AND owner=? AND bot=?',(row['sha'],owner,bot)).fetchone()
                if previous:
                    return dict(result,message='An attempt for this exact report and pairing already exists. Check delivery status and Telegram; it will not be automatically resent.')
                day=time.strftime('%Y-%m-%d',time.gmtime(self.clock()))
                if db.execute('SELECT COUNT(*) FROM deliveries WHERE day=?',(day,)).fetchone()[0]>=5:raise ValueError('Daily delivery attempt limit reached.')
                ident='delivery-'+uuid.uuid4().hex
                db.execute("INSERT INTO deliveries VALUES (?,?,?,?,?,?,'sending',?,?,NULL)",(ident,origin,str(target),row['sha'],owner,bot,self.clock(),day))
            if cancelled():
                with self._db() as db:db.execute("UPDATE deliveries SET status='cancelled' WHERE id=? AND status='sending'",(ident,))
                return dict(result,status='cancelled',message='Upload stopped after reservation and before dispatch. No document was sent; the reserved attempt is not automatically retried.',delivery_id=ident)
            # Upload the exact bytes already checked; never re-open by path or retry.
            message_id=sender.send_document(target.name,data)
            if type(message_id) is not int or message_id<=0:raise ValueError('Missing Telegram acknowledgement.')
            with self._db() as db:db.execute("UPDATE deliveries SET status='sent',message_id=? WHERE id=? AND status='sending'",(message_id,ident))
            receipt=self.get(ident,origin)
            if receipt['status']!='sent':return dict(result,status='unknown',message='Telegram replied, but the final receipt is uncertain. Check Telegram; no automatic retry.',delivery=receipt)
            return dict(result,ok=True,status='completed',verified=True,message=f'Telegram acknowledged {target.name} in your paired private chat. This does not prove it was opened on your phone.',delivery=receipt)
        except Exception:
            if ident is not None:
                try:
                    with self._db() as db:db.execute("UPDATE deliveries SET status='unknown' WHERE id=? AND status='sending'",(ident,))
                except sqlite3.Error:
                    pass  # Existing reservation still blocks retries even if receipt update fails.
                return dict(result,status='unknown',message='Upload outcome is uncertain. Check Telegram before requesting anything again; no automatic retry.',delivery_id=ident)
            return dict(result,message='Report was not sent. Check the registered export, unchanged file/pairing, daily limit and confirmation.')
