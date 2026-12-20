"""One guarded entry point for the separate v6 supervised trial."""
import argparse
from contextlib import contextmanager
import hashlib,json,os,subprocess,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
SCRIPTS={'start_jarvis_desktop.py','jarvis v5.5.py','jarvis v5.0.py','jarvis v6.0.py','jarvis_mission_core.py','mission_core.py','run_trial.py','start_v6.py'}

def source_check(root=ROOT):
 root=Path(root)
 for item in json.loads((root/'assembly-manifest.json').read_text(encoding='utf-8'))['files']:
  rel=Path(item['path'])
  if rel.is_absolute() or '..' in rel.parts:raise ValueError('Invalid assembly manifest path.')
  f=root/'app'/rel
  if not f.is_file() or hashlib.sha256(f.read_bytes()).hexdigest()!=item['sha256']:raise ValueError('Candidate source changed: '+str(rel))
 return True

def own_python_launcher(info, parent_pid=None):
 # Windows py.exe waits for its Python child with the same script arguments.
 # Exclude only our direct launcher parent, never another JARVIS or sibling py.
 parent_pid=os.getppid() if parent_pid is None else parent_pid
 if info.get('pid')!=parent_pid or str(info.get('name','')).lower() not in {'py.exe','pyw.exe'}:
  return False
 target=str((ROOT/'start_v6.py').resolve()).casefold()
 return any(str(Path(arg).resolve()).casefold()==target for arg in (info.get('cmdline') or []))

def blockers(processes=None):
 import psutil
 rows=psutil.process_iter(['pid','name','cmdline']) if processes is None else processes
 result=[]
 for p in rows:
  try:
   info=p.info
   if info.get('pid')==os.getpid() or own_python_launcher(info):continue
   args=info.get('cmdline')
   if args is None and 'python' in str(info.get('name','')).lower():raise ValueError('Cannot inspect another Python process; close it or review it first.')
   matches=[Path(arg).name.lower() for arg in (args or []) if Path(arg).name.lower() in SCRIPTS]
   if matches:result.append(dict(pid=info['pid'],script=matches[0]))
  except psutil.NoSuchProcess:continue
  except psutil.AccessDenied:raise ValueError('Cannot verify that other assistant processes are stopped.') from None
 return result

@contextmanager
def launcher_lock(root=ROOT):
 import msvcrt
 path=Path(root)/'v6-launch.lock'
 with path.open('a+b') as f:
  if f.tell()==0:f.write(b'0');f.flush()
  f.seek(0)
  try:msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
  except OSError:raise ValueError('Another v6 preparation or launcher is already running.') from None
  try:yield
  finally:
   f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)

def launch_environment(current,intro=False):
 env=dict(current)
 for key in list(env):
  if key in {'JARVIS_TRIAL','JARVIS_EXTERNAL_MISSIONS','JARVIS_EXTERNAL_ANALYSIS','JARVIS_TELEGRAM_CAMERA_ONLY'} or key.startswith('JARVIS_CORE_'):
   env.pop(key,None)
 env['JARVIS_V6_LAUNCH']='native-candidate';env['JARVIS_INTRO']='1' if intro else '0';env['PYTHONUTF8']='1'
 return env

def main():
 p=argparse.ArgumentParser(description='JARVIS v6 native candidate')
 p.add_argument('--check',action='store_true',help='Source/status checks only; no live assistant')
 p.add_argument('--prepare',action='store_true',help='Adopt saved data once; does not launch JARVIS')
 p.add_argument('--voice', choices=('ryan','fenrir'), default='ryan', help='Voice for this launch only')
 p.add_argument('--intro-sound',action='store_true')
 p.add_argument('--software-rendering',action='store_true')
 a=p.parse_args()
 if a.check and a.prepare:p.error('Use --check or --prepare separately.')
 try:
  source_check()
  if any((r/'RESTORE_LOCK').exists() for r in (ROOT,ROOT.parent,ROOT.parent/'development')):raise ValueError('Restore lock prevents candidate activation.')
  busy=blockers()
  if a.check:
   print(json.dumps(dict(source_verified=True,data_prepared=(ROOT/'STATE_ADOPTION_APPROVED.json').is_file(),other_assistants=busy,intro_muted_by_default=True)))
   return 0
  if busy:
   print('Another JARVIS process was detected: '+', '.join(item['script']+' (PID '+str(item['pid'])+')' for item in busy)+'. Close that instance before retrying. No processes were killed.');return 2
  with launcher_lock():
   if blockers():raise ValueError('Another assistant started; no candidate action taken.')
   if a.prepare:
    from state_adoption import adopt
    manifest=json.loads((ROOT.parent/'organization-manifest.json').read_text(encoding='utf-8'))
    result=adopt(ROOT,Path(manifest['live_source']),ROOT.parent/'development/trial-runtime')
    print(json.dumps(result));print('Saved data prepared. No assistant started.');return 0
   marker=ROOT/'STATE_ADOPTION_APPROVED.json'
   if not marker.is_file():raise ValueError('Run this launcher with --prepare first. No live assistant started.')
   state=json.loads(marker.read_text(encoding='utf-8'))
   if state.get('version')!=1 or state.get('status')!='prepared-for-supervised-trial' or not (ROOT/'runtime').is_dir():raise ValueError('Candidate state receipt is invalid.')
   command=[sys.executable,'-u',str(ROOT/'app/start_jarvis_desktop.py'),'--assistant',str(ROOT/'app/jarvis v6.0.py'),'--diagnose']
   if a.software_rendering:command.append('--software-rendering')
   print('Starting the separate v6 supervised trial. Startup intro muted.' if not a.intro_sound else 'Starting the separate v6 supervised trial.')
   env=launch_environment(os.environ,a.intro_sound)
   env['JARVIS_VOICE']=a.voice
   return subprocess.run(command,cwd=ROOT/'app',env=env).returncode
 except (ValueError,OSError,json.JSONDecodeError) as e:
  print('v6 could not start: '+str(e));return 2
if __name__=='__main__':raise SystemExit(main())
