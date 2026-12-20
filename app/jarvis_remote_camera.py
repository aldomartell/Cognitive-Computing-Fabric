"""Owner-confirmed camera delivery; no AI or persistent image storage."""
import os, queue, secrets, sqlite3, time
from pathlib import Path
from contextlib import closing
from jarvis_operations import OperatingControls
class RemoteCamera:
    def __init__(self,b,clock=time.time):
        self.controls=OperatingControls(Path(b.base)/'operating-data'/'controls.sqlite3')
        self.bridge=b; self.clock=clock; self.pending=None; self.proofs={}
        self.path=Path(b.base)/'remote-camera.sqlite3'
        with closing(self.db()) as db:
            db.execute('CREATE TABLE IF NOT EXISTS receipts (id TEXT PRIMARY KEY, started REAL, status TEXT, message_id INTEGER)'); db.commit()
    def db(self): return sqlite3.connect(self.path,timeout=5)
    def enabled(self): return os.environ.get('JARVIS_CAMERA_ENABLED','1')=='1' and self.controls.snapshot()['actions']
    def handle(self,message,text):
        if not text.startswith('/camera'): return False
        b=self.bridge
        with b.state_lock:
            if not isinstance(message.get('text'),str) or any(k in message for k in ('forward_origin','forward_date','forward_from','external_reply','quote','via_bot','photo','document','voice')):
                b.send('Use a new typed /camera command.'); return True
            if text=='/camera_cancel':
                self.pending=None; self.proofs.clear(); b.generation+=1; b.send('Pending camera requests cancelled. Already sent photos cannot be recalled.'); return True
            if text=='/camera_status':
                with closing(self.db()) as db: row=db.execute('SELECT status FROM receipts ORDER BY started DESC LIMIT 1').fetchone()
                b.send('Last camera delivery: '+(row[0] if row else 'none')+'. No automatic retries.'); return True
            if not self.enabled(): b.send('Camera access disabled.'); return True
            if text=='/camera':
                code=secrets.token_hex(4); self.pending=(code,self.clock()+60,b.generation,self.controls.snapshot()['revision'])
                b.send('Capture one webcam photo and upload to this paired private Telegram account. No AI analysis. Within 60 seconds confirm: /camera_confirm '+code+'\nCancel: /camera_cancel'); return True
            if text.startswith('/camera_confirm '):
                pending,self.pending=self.pending,None
                if pending is None or self.clock()>pending[1] or pending[2]!=b.generation or pending[3]!=self.controls.snapshot()['revision'] or not secrets.compare_digest(text.partition(' ')[2],pending[0]):
                    b.send('Invalid or expired confirmation; send /camera again.'); return True
                proof=secrets.token_hex(24); self.proofs[proof]=(self.clock()+60,b.generation,self.controls.snapshot()['revision'])
                cmd=dict(origin='telegram',telegram_bridge=b,telegram_generation=b.generation,received_at=message['date'],text='',attachments=[],speak=False,remote_camera_proof=proof)
                try: b.desktop.commands.put_nowait(cmd); b.send('Camera request queued. /stop cancels pending work.')
                except queue.Full: self.proofs.pop(proof,None); b.send('Queue full; no capture started.')
                return True
            b.send('Use /camera, /camera_cancel or /camera_status.'); return True
    def execute(self,cmd,camera,cancelled):
        b=self.bridge
        with b.state_lock:
            proof=self.proofs.pop(cmd.get('remote_camera_proof'),None)
            if proof is None or cmd.get('telegram_bridge') is not b or not b.valid(cmd) or proof[0]<self.clock() or proof[1]!=b.generation or proof[2]!=self.controls.snapshot()['revision'] or not self.enabled(): return 'Camera request cancelled or expired; no capture.'
            request_id=secrets.token_hex(16)
            with closing(self.db()) as db:
                db.execute('BEGIN IMMEDIATE')
                if db.execute('SELECT COUNT(*) FROM receipts WHERE started>=?',(int(self.clock()//86400)*86400,)).fetchone()[0]>=5: return 'Camera limit: five attempts per UTC day.'
                db.execute('INSERT INTO receipts VALUES (?,?,?,NULL)',(request_id,self.clock(),'unknown')); db.commit()
        status,message_id='failed',None
        try:
            if camera is None: return 'Camera unavailable; no photo sent.'
            def stopped(): return cancelled() or proof[2]!=self.controls.snapshot()['revision'] or self.clock()>proof[0] or not b.valid(cmd) or not self.enabled()
            if stopped(): status='cancelled'; return 'Cancelled; no capture.'
            data=camera.runner.capture(stopped)
            if stopped(): status='cancelled'; return 'Cancelled; no photo sent.'
            if not isinstance(data,bytes) or not 0<len(data)<=1024*1024: return 'Invalid camera output; no photo sent.'
            from jarvis_telegram import PairedDocumentSender
            sender=PairedDocumentSender(b.api,b.owner)
            sender.request_timeout=getattr(b.api,'request_timeout',(10,40))
            status='unknown'; message_id=sender.send_photo(data); status='sent'
            return 'Webcam photo delivered to your paired Telegram account. No AI analysis or local image retained.'
        except Exception: return 'Camera capture or delivery did not complete reliably. Check Telegram; no automatic retry.'
        finally:
            with closing(self.db()) as db:
                db.execute('UPDATE receipts SET status=?,message_id=? WHERE id=?',(status,message_id,request_id)); db.commit()
