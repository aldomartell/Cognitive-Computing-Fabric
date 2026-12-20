"""Synthetic adoption and launcher tests. Never reads the user's databases."""
from support import TEST_TEMP,PROJECT
import json,os,sqlite3,tempfile,unittest,sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
sys.path.insert(0,str(PROJECT))
from state_adoption import adopt,snapshot,merge_table
from start_v6 import blockers,launch_environment,source_check,own_python_launcher,ROOT

class AdoptionTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory(dir=TEST_TEMP);self.addCleanup(self.temp.cleanup)
  self.root=Path(self.temp.name);self.release=self.root/'candidate';self.live=self.root/'live';self.trial=self.root/'trial'
  for p in (self.release,self.live,self.trial):p.mkdir()
 def db(self,root,rel,sql,params=()):
  p=root/rel;p.parent.mkdir(parents=True,exist_ok=True)
  with closing(sqlite3.connect(p)) as db:
   db.executescript(sql);db.commit()
  return p
 def read(self,p,sql):
  with closing(sqlite3.connect(p)) as db:return db.execute(sql).fetchall()
 def test_preserves_notes_history_and_source_bytes(self):
  from jarvis_memory import MemoryStore
  p=self.trial/'memory-data/approved.sqlite3';store=MemoryStore(p);store.add('Synthetic approved fact',approved=True)
  history=self.db(self.live,'jarvis_memory.db',"CREATE TABLE conversations(role TEXT,content TEXT);INSERT INTO conversations VALUES('user','synthetic history');")
  before=p.read_bytes();history_before=history.read_bytes()
  result=adopt(self.release,self.live,self.trial)
  self.assertEqual(result['status'],'prepared-for-supervised-trial');self.assertEqual(p.read_bytes(),before);self.assertEqual(history.read_bytes(),history_before)
  saved=MemoryStore(self.release/'runtime/memory-data/approved.sqlite3');self.assertEqual(saved.search()[0]['text'],'Synthetic approved fact')
  self.assertEqual(self.read(self.release/'runtime/jarvis_memory.db','SELECT content FROM conversations'),[('synthetic history',)])
  self.assertTrue((self.release/'STATE_ADOPTION_APPROVED.json').is_file())
 def test_old_paid_queue_cancelled_and_inflight_unknown_in_candidate_only(self):
  from jarvis_analysis import AnalysisStore
  p=self.trial/'analysis-data/reports.sqlite3';store=AnalysisStore(p,None,lambda *a:None,'test')
  with closing(sqlite3.connect(p)) as db:
   for name,status in [('q','queued'),('r','running'),('c','completed'),('u','unknown')]:
    db.execute('INSERT INTO analyses(id,origin,source_id,objective,payload,payload_hash,model,status,created) VALUES (?,?,?,?,?,?,?,?,?)',(name,'local','source','test','{}','hash','test',status,1))
   db.commit()
  adopt(self.release,self.live,self.trial)
  target=self.release/'runtime/analysis-data/reports.sqlite3'
  self.assertEqual(dict(self.read(target,'SELECT id,status FROM analyses')),dict(q='cancelled',r='unknown',c='completed',u='unknown'))
  self.assertEqual(dict(self.read(p,'SELECT id,status FROM analyses'))['q'],'queued')
 def test_unfinished_missions_paused_completed_preserved(self):
  from jarvis_mission_batches import BatchMissionStore
  source=self.root/'source.txt';source.write_text('synthetic words',encoding='utf-8')
  p=self.trial/'mission-data/missions.sqlite3';store=BatchMissionStore(p,[self.root]);q=store.create(str(source));c=store.create(str(source))
  store.step(c['id']);store.step(c['id'])
  adopt(self.release,self.live,self.trial)
  migrated=BatchMissionStore(self.release/'runtime/mission-data/missions.sqlite3',[self.root])
  self.assertEqual(migrated.get(q['id'])['status'],'paused');self.assertEqual(migrated.get(c['id'])['status'],'completed');self.assertEqual(store.get(q['id'])['status'],'queued')
 def test_timers_preserved_in_backup_but_not_replayed(self):
  self.db(self.live,'jarvis_timers.db',"CREATE TABLE timers(id INTEGER,kind TEXT,label TEXT,deadline REAL);INSERT INTO timers VALUES(1,'reminder','synthetic',1);")
  result=adopt(self.release,self.live,self.trial)
  self.assertEqual(result['changes']['archived_old_timers'],1);self.assertEqual(self.read(self.release/'runtime/jarvis_timers.db','SELECT * FROM timers'),[])
  backup=next(self.release.glob('adoption-backup-*'));self.assertEqual(len(self.read(backup/'original/jarvis_timers.db','SELECT * FROM timers')),1)
 def test_original_delivery_receipts_are_retained_without_upload(self):
  from jarvis_delivery import DeliveryStore
  p=self.trial/'delivery-data/outbox.sqlite3';store=DeliveryStore(p,[self.root],lambda:(_ for _ in ()).throw(AssertionError('No send')))
  with closing(sqlite3.connect(p)) as db:
   db.execute('INSERT INTO deliveries VALUES (?,?,?,?,?,?,?,?,?,?)',('sent','local','synthetic','sha',1,'bot','unknown',1,'day',None));db.commit()
  adopt(self.release,self.live,self.trial)
  self.assertEqual(self.read(self.release/'runtime/delivery-data/outbox.sqlite3','SELECT status FROM deliveries'),[('unknown',)])
 def test_usage_ledgers_combined_without_duplicate_rows(self):
  sql="CREATE TABLE usage(stamp TEXT,model TEXT,dollars REAL);INSERT INTO usage VALUES('same','test',1.0);"
  self.db(self.live,'.jarvis_usage.sqlite3',sql);p=self.db(self.trial,'.jarvis_usage.sqlite3',sql+"INSERT INTO usage VALUES('new','test',2.0);")
  adopt(self.release,self.live,self.trial)
  self.assertEqual(self.read(self.release/'runtime/.jarvis_usage.sqlite3','SELECT SUM(dollars) FROM usage'),[(3.0,)])
 def test_corrupt_database_fails_without_readiness_or_runtime(self):
  (self.live/'jarvis_memory.db').write_bytes(b'not a database')
  with self.assertRaises(sqlite3.DatabaseError):adopt(self.release,self.live,self.trial)
  self.assertFalse((self.release/'STATE_ADOPTION_APPROVED.json').exists());self.assertFalse((self.release/'runtime').exists())
 def test_refuses_overwrite_and_restore_lock(self):
  (self.release/'RESTORE_LOCK').touch()
  with self.assertRaises(ValueError):adopt(self.release,self.live,self.trial)
  (self.release/'RESTORE_LOCK').unlink();adopt(self.release,self.live,self.trial)
  with self.assertRaises(ValueError):adopt(self.release,self.live,self.trial)
 def test_sqlite_snapshot_captures_committed_wal(self):
  source=self.live/'wal.sqlite3'
  with closing(sqlite3.connect(source)) as db:
   db.execute('PRAGMA journal_mode=WAL');db.execute('CREATE TABLE t(value TEXT)');db.execute("INSERT INTO t VALUES('committed')");db.commit()
   target=self.release/'copy.sqlite3';snapshot(source,target);self.assertEqual(self.read(target,'SELECT * FROM t'),[('committed',)])
 def test_cursor_metadata_copied_without_private_values_in_receipt(self):
  (self.live/'.jarvis_telegram_cursor.json').write_text(json.dumps(dict(owner=123,bot='synthetic-fingerprint',offset=42)))
  result=adopt(self.release,self.live,self.trial)
  self.assertNotIn('synthetic-fingerprint',json.dumps(result));self.assertEqual(json.loads((self.release/'runtime/.jarvis_telegram_cursor.json').read_text())['offset'],42)
 def test_core_photo_attempts_consume_native_budget(self):
  self.db(self.trial,'camera-delivery-data/core-receipts.sqlite3',"CREATE TABLE sends(id TEXT,sha TEXT,owner INTEGER,bot TEXT,started REAL,status TEXT,message_id INTEGER);INSERT INTO sends VALUES('test','sha',1,'bot',1,'unknown',NULL);")
  adopt(self.release,self.live,self.trial)
  self.assertEqual(self.read(self.release/'runtime/remote-camera.sqlite3','SELECT id,status FROM receipts'),[('core-test','unknown')])
 def test_core_camera_analysis_receipts_preserved(self):
  from jarvis_camera_vision import CameraVision
  from jarvis_camera import CameraTools,CameraRunner
  camera=CameraTools(CameraRunner(self.root,self.root),lambda *a,**k:None)
  a=CameraVision(camera,self.trial/'camera-vision-data/core-receipts.sqlite3',lambda *a:None,'test')
  with closing(sqlite3.connect(a.path)) as db:
   db.execute('INSERT INTO calls VALUES (?,?,?,?,?,?,?,?,?,?)',('id','local','snap','sha','question','test','unknown',1,'day',None));db.commit()
  adopt(self.release,self.live,self.trial)
  self.assertEqual(self.read(self.release/'runtime/camera-vision-data/receipts.sqlite3','SELECT status FROM calls'),[('unknown',)]);camera.close()

class LauncherTests(unittest.TestCase):
 def test_detects_assistant_core_and_other_launcher(self):
  for script in ('jarvis v5.5.py','jarvis_mission_core.py','start_v6.py','start_jarvis_desktop.py'):
   self.assertEqual(len(blockers([NS(info=dict(pid=os.getpid()+100,name='python.exe',cmdline=['python',script]))])),1)
 def test_uninspectable_python_fails_closed(self):
  with self.assertRaises(ValueError):blockers([NS(info=dict(pid=os.getpid()+100,name='python.exe',cmdline=None))])
 def test_ignores_own_pid_and_unrelated_process(self):
  self.assertEqual(blockers([NS(info=dict(pid=os.getpid(),name='python',cmdline=['python','start_v6.py'])),NS(info=dict(pid=os.getpid()+100,name='other',cmdline=['other']))]),[])
 def test_removes_prototype_flags_and_mutes_intro_by_default(self):
  env=launch_environment(dict(JARVIS_TRIAL='1',JARVIS_CORE_TEXT='1',JARVIS_CORE_VOICE='1',JARVIS_EXTERNAL_ANALYSIS='1',JARVIS_CAMERA_ENABLED='0'))
  self.assertNotIn('JARVIS_TRIAL',env);self.assertNotIn('JARVIS_CORE_TEXT',env);self.assertEqual(env['JARVIS_INTRO'],'0');self.assertEqual(env['JARVIS_CAMERA_ENABLED'],'0')
 def test_direct_windows_py_parent_is_our_launcher_not_another_assistant(self):
  info=dict(pid=os.getppid(),name='py.exe',cmdline=['py',str(ROOT/'start_v6.py')])
  self.assertTrue(own_python_launcher(info))
  self.assertEqual(blockers([NS(info=info)]),[])
 def test_other_py_launcher_is_still_a_blocker(self):
  info=dict(pid=os.getppid()+1000,name='py.exe',cmdline=['py',str(ROOT/'start_v6.py')])
  self.assertFalse(own_python_launcher(info));self.assertEqual(len(blockers([NS(info=info)])),1)
 def test_python_parent_or_different_script_is_not_exempt(self):
  for name,script in [('python.exe','start_v6.py'),('py.exe','jarvis v5.5.py')]:
   info=dict(pid=os.getppid(),name=name,cmdline=['py',str(ROOT/script)])
   self.assertFalse(own_python_launcher(info));self.assertEqual(len(blockers([NS(info=info)])),1)
 def test_source_check_rejects_modified_file(self):
  import hashlib
  with tempfile.TemporaryDirectory(dir=TEST_TEMP) as folder:
   root=Path(folder);(root/'app').mkdir();f=root/'app/test.py';f.write_text('test')
   (root/'assembly-manifest.json').write_text(json.dumps(dict(files=[dict(path='test.py',sha256=hashlib.sha256(f.read_bytes()).hexdigest())])))
   self.assertTrue(source_check(root));f.write_text('modified')
   with self.assertRaises(ValueError):source_check(root)

if __name__=='__main__':unittest.main()
