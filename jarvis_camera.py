"""Explicit local snapshots. No continuous capture, AI upload or messaging."""
import base64
import hashlib
import io
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import uuid

MAX_BYTES=1024*1024
TTL_SECONDS=120
SCHEMAS=[
 {'name':'analyze_camera_snapshot','description':'Preview uploading a fresh local camera snapshot to Claude for an exact user question. Requires fresh same-channel yes, expires with snapshot, one paid attempt and three attempts per UTC day. No Telegram upload. Use for authorized electronics/scene guidance; image interpretations are uncertain.', 'input_schema':{'type':'object','properties':{'snapshot_id':{'type':'string'},'question':{'type':'string'}},'required':['question'],'additionalProperties':False}},
 {'name':'get_camera_analysis_status','description':'Read camera analysis status and, if the same fresh snapshot still exists, its completed in-memory description. Latest by default. No new upload, paid call, persistent answer history or automatic retry.', 'input_schema':{'type':'object','properties':{'analysis_id':{'type':'string'}},'additionalProperties':False}},
 {'name':'capture_camera_snapshot','description':'Capture ONE image from default webcam 0 on an explicit local photo request or EDITH visual request such as EDITH look now / look at my camera. For a visual question, follow with analyze_camera_snapshot and wait for its upload approval. Displays a temporary local preview. No AI/Telegram upload, saved file, live stream, remote capture or other camera selection.', 'input_schema':{'type':'object','properties':{},'additionalProperties':False}},
 {'name':'discard_camera_snapshot','description':'Discard this local conversation\'s temporary camera snapshot and preview when asked. Camera is already released after capture.', 'input_schema':{'type':'object','properties':{},'additionalProperties':False}},
]


def is_capture_request(text):
    """Recognize direct local requests, including narrow speech-transcription errors."""
    from jarvis_edith import visual_request
    if visual_request(text):
        return True
    text=re.sub(r'^(\s*(?:hey\s+)?)edith(?=[,\s:])',r'\1jarvis',str(text),flags=re.I)
    request=re.sub(r'\bamera\b','camera',str(text),flags=re.I)
    request=re.sub(r'\bweb\s+cam\b','webcam',request,flags=re.I)
    if re.search(r"\b(?:don't|do not|not|never|cannot|can't|if|hypothetical|suppose|unless|tomorrow|later|when|after|before|schedule)\b",request,re.I):
        return False
    return bool(re.match(r'^\s*(?:(?:hey\s+)?jarvis[,\s:]+)?(?:(?:can|could|would)\s+(?:you\s+)?)?(?:please\s+)?(?:take|capture|snap)\b',request,re.I)
                and re.search(r'\b(?:camera|webcam)\b',request,re.I)
                and re.search(r'\b(?:photo|picture|snapshot)\b',request,re.I))

class CameraCancelled(InterruptedError):
    """An explicit cancellation probe, distinct from operating-system I/O errors."""


class CameraRunner:
    def __init__(self,base_dir,dependency_dir,timeout=12.,worker=None):
        self.base=Path(base_dir);self.dependencies=Path(dependency_dir)
        self.timeout=timeout
        self.worker=Path(worker) if worker else Path(__file__).with_name('jarvis_camera_worker.py')

    @staticmethod
    def _stop(process):
        if process.poll() is None:
            process.terminate()
            try:process.wait(timeout=1)
            except subprocess.TimeoutExpired:process.kill();process.wait(timeout=1)

    def capture(self,cancelled=lambda:False):
        if cancelled():raise CameraCancelled('Capture cancellation requested.')
        if not (self.dependencies/'cv2').is_dir():raise ValueError('Optional camera dependency is missing.')
        process=subprocess.Popen([sys.executable,'-I',str(self.worker),str(self.dependencies)],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        received={};finished=threading.Event()
        def read_frame():
            try:received['data']=process.stdout.read(MAX_BYTES+1)
            except Exception:received['error']=True
            finally:finished.set()
        reader=threading.Thread(target=read_frame,name='camera-frame-pipe',daemon=False);reader.start()
        try:
            deadline=time.monotonic()+self.timeout
            while process.poll() is None:
                if cancelled():raise CameraCancelled('Capture cancellation requested.')
                if finished.is_set() and len(received.get('data',b''))>MAX_BYTES:raise ValueError('Camera helper exceeded image limit.')
                if time.monotonic()>=deadline:raise TimeoutError('Camera helper timed out.')
                time.sleep(.05)
            reader.join(timeout=2)
            if not finished.is_set() or received.get('error'):raise ValueError('Camera image pipe failed.')
            if cancelled():raise CameraCancelled('Capture cancellation requested.')
            if process.returncode!=0:raise ValueError('Default webcam could not provide a frame.')
            data=received.get('data',b'')
            if not data or len(data)>MAX_BYTES:raise ValueError('Camera image exceeds limits.')
            from PIL import Image
            with Image.open(io.BytesIO(data)) as image:
                if image.format!='JPEG' or not 0<image.width<=1280 or not 0<image.height<=1280:raise ValueError('Invalid camera JPEG.')
                image.verify()
            return data
        finally:
            self._stop(process);reader.join(timeout=2)
            if not reader.is_alive():process.stdout.close()



class CameraTools:
    handlers={schema['name'] for schema in SCHEMAS}
    def __init__(self,runner,emit,clock=time.monotonic,ttl=TTL_SECONDS,vision=None):
        self.runner,self.emit,self.clock,self.ttl=runner,emit,clock,ttl
        self.vision=vision
        self.lock=threading.RLock();self.snapshot=None;self.timer=None;self.last_capture=None;self.last_attempt_turn=None

    def _clear(self,ident=None):
        with self.lock:
            if self.snapshot is None or (ident is not None and self.snapshot['id']!=ident):return
            old=self.snapshot['id'];self.snapshot=None
            if self.timer:self.timer.cancel();self.timer=None
            self.emit('camera_snapshot_clear',snapshot_id=old)

    def close(self):
        self._clear()
        self.last_capture=None

    def allows_repeat(self,text,origin,turn):
        normalized=' '.join(str(text).lower().strip(' .!?').split())
        with self.lock:
            prior=self.last_capture
            return (os.environ.get('JARVIS_CAMERA_ENABLED','1')=='1' and origin=='local' and type(turn) is int and prior is not None and type(prior['turn']) is int
                    and turn==prior['turn']+1 and self.clock()-prior['at']<self.ttl
                    and normalized in {'take again','take it again','take another','take another one','again','another one','one more','take one more','try again','do it again','take another photo','take another picture','take another snapshot','look again','take another look','look again please'})

    def get_bytes(self,ident,origin):
        with self.lock:
            if origin!='local' or self.snapshot is None or self.snapshot['id']!=ident:raise ValueError('Snapshot unavailable.')
            if self.clock()>=self.snapshot['expires']:
                self._clear(ident);raise ValueError('Snapshot expired.')
            return self.snapshot['data']

    def execute(self,name,args,*,origin,user_text,cancelled=lambda:False,turn=None):
        result=dict(tool=name,ok=False,status='blocked',verified=False)
        if origin!='local':return dict(result,message='This first camera feature is local-only; remote capture is not enabled.')
        if self.vision is not None and name in self.vision.handlers:
            return self.vision.execute(name,args,origin=origin,user_text=user_text,turn=turn,cancelled=cancelled)
        if not isinstance(args,dict) or args:return dict(result,message='Only default webcam 0 is supported; do not provide paths, URLs or device settings.')
        if cancelled():return dict(result,status='cancelled',message='Stopped before camera access.')
        if re.search(r"\b(?:don't|do not|never|if|hypothetical|suppose|unless|tomorrow|later|when|after|before|schedule)\b",user_text,re.I):return dict(result,message='Please make a direct camera request.')
        if name=='discard_camera_snapshot':
            if not re.search(r'\b(?:discard|clear|delete|forget)\b',user_text,re.I) or not re.search(r'\b(?:camera|snapshot|photo)\b',user_text,re.I):return dict(result,message='Explicitly ask to discard the camera snapshot.')
            self._clear();self.last_capture=None
            return dict(result,ok=True,status='completed',verified=True,message='Temporary camera snapshot and local preview cleared. The camera was already closed.')
        if os.environ.get('JARVIS_CAMERA_ENABLED','1')!='1':
            self._clear();self.last_capture=None
            return dict(result,message='Camera capture is disabled by the local owner setting. No camera was opened.')
        capture_request='Take a snapshot using my webcam' if self.allows_repeat(user_text,origin,turn) else user_text
        if name!='capture_camera_snapshot' or not is_capture_request(capture_request):
            return dict(result,message='Explicitly ask to take a snapshot using your webcam.')
        with self.lock:
            if type(turn) is int and self.last_attempt_turn==turn:
                return dict(result,message='A snapshot was already attempted for this request. Ask in a new message to take another.')
            self.last_attempt_turn=turn
        self._clear()
        self.emit('status',state='working',detail='Camera active — one local snapshot; no upload')
        try:
            data=self.runner.capture(cancelled=cancelled)
            if cancelled():return dict(result,status='cancelled',message='Snapshot cancelled; no preview retained.')
            from PIL import Image
            with Image.open(io.BytesIO(data)) as image:
                image.load();width,height=image.size
                image.thumbnail((320,240));preview=io.BytesIO();image.convert('RGB').save(preview,format='JPEG',quality=60)
            if len(preview.getvalue())>48000:raise ValueError('Preview exceeds limits.')
            ident='snapshot-'+uuid.uuid4().hex
            with self.lock:
                self.snapshot=dict(id=ident,data=data,expires=self.clock()+self.ttl)
                self.last_capture=dict(turn=turn,at=self.clock(),id=ident)
                self.timer=threading.Timer(self.ttl,lambda:self._clear(ident));self.timer.daemon=True;self.timer.start()
                self.emit('camera_snapshot',snapshot_id=ident,image='data:image/jpeg;base64,'+base64.b64encode(preview.getvalue()).decode('ascii'),expires_seconds=self.ttl)
            return dict(result,ok=True,status='completed',verified=True,message='Captured one local webcam snapshot and closed the capture helper. The desktop preview clears in two minutes. No image was sent to AI or Telegram.',snapshot_id=ident,width=width,height=height,sha256=hashlib.sha256(data).hexdigest(),expires_seconds=self.ttl)
        except CameraCancelled:
            print('[Camera] explicit cancellation probe requested stop.',flush=True)
            self._clear();return dict(result,status='cancelled',message='Camera capture stopped; no snapshot retained.')
        except Exception as error:
            print('[Camera] capture failed:',type(error).__name__,flush=True)
            self._clear();return dict(result,status='failed',message='Camera snapshot unavailable or timed out. Check Windows camera permissions and close other apps using the webcam. No image was uploaded.')
        finally:self.emit('status',state='sleeping',detail='Camera capture finished')


    def commit(self,proposal,*,origin,cancelled=lambda:False):
        if proposal.get('name')=='analyze_camera_snapshot' and self.vision is not None:
            return self.vision.commit(proposal,origin=origin,cancelled=cancelled)
        return dict(tool='analyze_camera_snapshot',ok=False,status='blocked',verified=False,message='Camera analysis is unavailable; nothing was uploaded.')
