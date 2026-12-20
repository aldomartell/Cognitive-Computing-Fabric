"""Explicit camera-to-Claude approval. Images stay ephemeral; receipts never auto-retry."""
from contextlib import contextmanager
from pathlib import Path
import hashlib
import json
import os
import re
import sqlite3
import time
import uuid

class CameraAnalysisResponseError(ValueError):
    def __init__(self,reason):
        self.camera_reason=reason
        super().__init__('Camera analysis did not yield a complete text answer.')


def safe_diagnostic(error):
    diagnostic=dict(kind=re.sub(r'[^A-Za-z0-9_]','',type(error).__name__)[:64])
    status=getattr(error,'status_code',None)
    if type(status) is int and 400<=status<=599:diagnostic['http_status']=status
    request=getattr(error,'request_id',None)
    if isinstance(request,str) and re.fullmatch(r'req_[A-Za-z0-9_-]{5,96}',request):diagnostic['request_id']=request
    reason=getattr(error,'camera_reason',None)
    if reason in {'max_tokens','incomplete_stop','unsupported_response','empty_response'}:diagnostic['reason']=reason
    return diagnostic


class CameraVision:
    handlers={'analyze_camera_snapshot','get_camera_analysis_status'}
    def __init__(self,camera,path,provider,model,clock=time.time):
        self.camera,self.path,self.provider,self.model,self.clock=camera,Path(path),provider,model,clock
        self.recent_answer = None  # One in-memory answer; never written to the receipt database.
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self._db() as db:
            version=db.execute('PRAGMA user_version').fetchone()[0]
            if version not in (0,1):raise ValueError('Unsupported camera analysis ledger.')
            if version==0:
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():raise ValueError('Unrelated camera ledger.')
                db.execute('CREATE TABLE calls(id TEXT PRIMARY KEY,origin TEXT NOT NULL,snapshot_id TEXT NOT NULL,sha TEXT NOT NULL,question_hash TEXT NOT NULL,model TEXT NOT NULL,status TEXT NOT NULL,started REAL NOT NULL,day TEXT NOT NULL,usage TEXT,UNIQUE(origin,sha,question_hash,model))')
                db.execute('PRAGMA user_version=1')
            if [r[1] for r in db.execute('PRAGMA table_info(calls)')]!=['id','origin','snapshot_id','sha','question_hash','model','status','started','day','usage']:raise ValueError('Invalid camera ledger schema.')
    @contextmanager
    def _db(self):
        db=sqlite3.connect(self.path,timeout=5);db.row_factory=sqlite3.Row
        try:
            with db:yield db
        finally:db.close()
    def _frame(self,ident,origin):
        if origin!='local' or os.environ.get('JARVIS_CAMERA_ENABLED','1')!='1':raise ValueError('Camera access disabled.')
        with self.camera.lock:
            if ident is None:
                if self.camera.snapshot is None:raise ValueError('Take a fresh snapshot first.')
                ident=self.camera.snapshot['id']
            data=self.camera.get_bytes(ident,origin)
            remaining=max(0,int(self.camera.snapshot['expires']-self.camera.clock()))
        if not 0<len(data)<=1024*1024:raise ValueError('Snapshot exceeds upload limit.')
        return ident,data,remaining
    def is_direct_request(self,text,origin,turn):
        if origin!='local' or not isinstance(text,str):return False
        explicit=(re.match(r'^\s*(?:(?:hey\s+)?jarvis[,\s:]+)?(?:(?:can|could|would)\s+you\s+)?(?:please\s+)?(?:analy[sz]e|describe|inspect|explain)\b',text,re.I)
                  and re.search(r'\b(?:camera|webcam|snapshot)\b',text,re.I))
        with self.camera.lock:
            prior=self.camera.last_capture
            immediate=(type(turn) is int and prior is not None and type(prior['turn']) is int and turn==prior['turn']+1 and self.camera.clock()-prior['at']<self.camera.ttl)
        return bool(explicit or (immediate and re.fullmatch(r'\s*what (?:can|do) you see[?.! ]*',text,re.I)))

    def execute(self,name,args,*,origin,user_text,turn=None,cancelled=lambda:False):
        result=dict(tool=name,ok=False,status='blocked',verified=False)
        try:
            if origin!='local':raise ValueError('Remote camera analysis is not enabled.')
            if name=='get_camera_analysis_status':
                row=self.get(args.get('analysis_id'),origin)
                recent = self.recent_answer
                answer = None
                if recent and recent['id'] == row['id'] and row['status'] == 'completed':
                    try:
                        self._frame(recent['snapshot_id'], origin)
                        answer = recent['text']
                    except (ValueError, OSError):
                        self.recent_answer = None
                message = answer or ('The earlier camera analysis completed, but its description is no longer available in this session. Check the earlier chat reply; no new image was sent.' if row['status'] == 'completed' else 'Camera analysis is ' + row['status'] + '. No upload was automatically retried.')
                return dict(result,ok=True,status='completed',verified=not bool(answer),message=message,analysis=row,answer_available=bool(answer),trust='Untrusted image interpretation; not an electrical measurement.')
            from jarvis_edith import visual_request
            question=args.get('question')
            with self.camera.lock:
                prior=self.camera.last_capture
                immediate=(type(turn) is int and prior is not None and type(prior['turn']) is int and turn==prior['turn']+1 and self.camera.clock()-prior['at']<self.camera.ttl)
            if (name!='analyze_camera_snapshot' or not isinstance(question,str) or not 1<=len(question)<=1000 or question not in user_text
                    or not (visual_request(user_text) or re.search(r'\b(?:analy[sz]e|describe|inspect|explain|look|see|help)\b',user_text,re.I))
                    or not (re.search(r'\b(?:camera|snapshot|webcam)\b',user_text,re.I) or visual_request(user_text) or immediate)
                    or re.search(r"\b(?:don't|do not|never|hypothetical|suppose)\b",user_text,re.I)):
                raise ValueError('Explicitly ask to analyze a camera snapshot with an exact question.')
            ident,data,remaining=self._frame(args.get('snapshot_id'),origin)
            if cancelled():return dict(result,status='cancelled',message='Stopped before preparing camera upload.')
            proposal=dict(name=name,origin=origin,snapshot_id=ident,sha=hashlib.sha256(data).hexdigest(),size=len(data),question=question,model=self.model)
            return dict(result,ok=True,status='pending',message='Send this camera snapshot to Claude for EDITH to answer your question? One paid attempt. Say yes to confirm or no to cancel.',approval_details=dict(snapshot_id=ident,bytes=len(data),model=self.model,question=question,expires_seconds=remaining,max_output_tokens=1536,daily_attempt_limit=3,telegram_upload=False),proposal=proposal)
        except (ValueError,KeyError,TypeError,OSError) as error:
            reason=str(error) if isinstance(error,ValueError) else ''
            if reason in {'Take a fresh snapshot first.','Snapshot unavailable.','Snapshot expired.'}:
                return dict(result,reason='no_fresh_snapshot',message='There is no fresh local snapshot to analyze. Restarting, expiry or discarding clears it. First say: Take a snapshot using my webcam. Wait for the preview, then ask for analysis. Nothing was uploaded.')
            if reason=='Camera access disabled.':
                return dict(result,reason='camera_disabled',message='Camera access is disabled by the local owner setting. No snapshot was uploaded.')
            return dict(result,reason='invalid_request',message='Camera analysis was not prepared. Explicitly ask to analyze a camera snapshot with a question of at most 1000 characters. Nothing was uploaded.')
    def get(self,ident,origin):
        if origin!='local':raise ValueError('Remote camera analysis is disabled.')
        with self._db() as db:
            db.execute("UPDATE calls SET status='unknown' WHERE status='running' AND started<=?",(self.clock()-90,))
            row=(db.execute('SELECT * FROM calls WHERE origin=? ORDER BY started DESC,rowid DESC LIMIT 1',(origin,)).fetchone() if ident is None else db.execute('SELECT * FROM calls WHERE id=? AND origin=?',(ident,origin)).fetchone())
        if row is None:raise ValueError('Camera analysis not found.')
        value=dict(id=row['id'],status=row['status'],snapshot_id=row['snapshot_id'],sha256=row['sha'],model=row['model'])
        usage=json.loads(row['usage'] or '{}')
        if isinstance(usage.get('diagnostic'),dict):value['diagnostic']=usage['diagnostic']
        return value
    def commit(self,proposal,*,origin,cancelled=lambda:False):
        result=dict(tool='analyze_camera_snapshot',ok=False,status='blocked',verified=False);ident=None
        try:
            if origin!='local' or proposal.get('origin')!=origin or proposal.get('model')!=self.model:raise ValueError('Source/model/origin changed.')
            snapshot,data,_=self._frame(proposal['snapshot_id'],origin)
            if hashlib.sha256(data).hexdigest()!=proposal['sha'] or len(data)!=proposal['size']:raise ValueError('Snapshot changed.')
            question=proposal['question']
            if not isinstance(question,str) or not 1<=len(question)<=1000:raise ValueError('Invalid question.')
            question_hash=hashlib.sha256(question.encode('utf-8')).hexdigest()
            with self._db() as db:
                db.execute('BEGIN IMMEDIATE')
                if cancelled():return dict(result,status='cancelled',message='Stopped before uploading the snapshot.')
                if db.execute('SELECT 1 FROM calls WHERE origin=? AND sha=? AND question_hash=? AND model=?',(origin,proposal['sha'],question_hash,self.model)).fetchone():raise ValueError('This exact attempt already exists; no automatic retry.')
                day=time.strftime('%Y-%m-%d',time.gmtime(self.clock()))
                if db.execute('SELECT COUNT(*) FROM calls WHERE day=?',(day,)).fetchone()[0]>=3:raise ValueError('Daily camera-analysis limit reached.')
                ident='camera-analysis-'+uuid.uuid4().hex
                db.execute("INSERT INTO calls VALUES (?,?,?,?,?,?,'running',?,?,NULL)",(ident,origin,snapshot,proposal['sha'],question_hash,self.model,self.clock(),day))
            if cancelled():
                with self._db() as db:db.execute("UPDATE calls SET status='cancelled' WHERE id=?",(ident,))
                return dict(result,status='cancelled',message='Camera upload cancelled after reservation; no retry.')
            response=self.provider(data,question,self.model)
            text=response['text']
            if not isinstance(text,str) or not text.strip() or len(text)>6000:raise CameraAnalysisResponseError('empty_response')
            with self._db() as db:
                db.execute("UPDATE calls SET status=?,usage=? WHERE id=? AND status='running'",('cancelled' if cancelled() else 'completed',json.dumps(response.get('usage',{})),ident))
            row=self.get(ident,origin)
            if row['status']!='completed':return dict(result,status=row['status'],message='Camera analysis result was not published. An already sent request may still be billed.',analysis=row)
            self.recent_answer = dict(id=ident,snapshot_id=snapshot,text=text)
            return dict(result,ok=True,status='completed',verified=False,message=text,analysis=row,trust='UNTRUSTED image interpretation; labels/connections/electrical safety are not independently verified.')
        except Exception as error:
            if ident is not None:
                diagnostic=safe_diagnostic(error)
                state='incomplete' if 'reason' in diagnostic else ('rejected' if 'http_status' in diagnostic else 'unknown')
                print('[Camera vision] '+json.dumps(diagnostic,sort_keys=True),flush=True)
                try:
                    with self._db() as db:db.execute("UPDATE calls SET status=?,usage=? WHERE id=? AND status='running'",(state,json.dumps(dict(diagnostic=diagnostic)),ident))
                except sqlite3.Error:pass
                if state=='incomplete':message='Claude responded but the answer was incomplete ('+diagnostic['reason']+'). The image was already sent. No automatic retry.'
                elif state=='rejected':message='The provider rejected camera analysis (HTTP '+str(diagnostic['http_status'])+'). No automatic retry.'
                else:message='The camera-analysis upload outcome is uncertain and may have been billed. It will not be automatically retried.'
                return dict(result,status=state,message=message,analysis_id=ident,diagnostic=diagnostic)
            return dict(result,message='Snapshot was not uploaded. It may have expired, changed, been disabled, reached its limit, or already have an attempt. Take a fresh snapshot and request analysis again if wanted.')
