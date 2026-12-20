"""Offline state adoption. No credentials, network, model calls or device access."""
from contextlib import closing
from datetime import datetime, timezone
import json, shutil, sqlite3, uuid
from pathlib import Path

SERVICE_DATABASES=(
 'memory-data/approved.sqlite3','mission-data/missions.sqlite3',
 'analysis-data/reports.sqlite3','delivery-data/outbox.sqlite3',
 'camera-vision-data/receipts.sqlite3','remote-camera.sqlite3',
 'operating-data/controls.sqlite3')

def safe_file(root,relative):
 root=Path(root).resolve();raw=root/relative
 if raw.is_symlink():raise ValueError('Linked database/configuration refused.')
 if not raw.resolve().is_relative_to(root):raise ValueError('Source escapes its root.')
 return raw

def snapshot(source,destination):
 source=Path(source);destination=Path(destination)
 if destination.exists():raise ValueError('Refusing snapshot overwrite.')
 destination.parent.mkdir(parents=True,exist_ok=True)
 with closing(sqlite3.connect(source.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)) as src:
  src.execute('PRAGMA query_only=ON')
  if src.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('Source database integrity check failed.')
  with closing(sqlite3.connect(destination)) as dest:
   src.backup(dest)
   if dest.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('Snapshot integrity check failed.')

def merge_table(source,target,table,columns):
 if not source.exists():return 0
 with closing(sqlite3.connect(source)) as src,closing(sqlite3.connect(target)) as dest:
  actual=[x[1] for x in src.execute('PRAGMA table_info('+table+')')]
  if actual!=columns:raise ValueError('Unsupported merge source schema: '+table)
  target_columns=[x[1] for x in dest.execute('PRAGMA table_info('+table+')')]
  if target_columns!=columns:raise ValueError('Unsupported merge target schema: '+table)
  rows=src.execute('SELECT * FROM '+table).fetchall();count=0
  for row in rows:
   existing=dest.execute('SELECT * FROM '+table+' WHERE id=?',(row[0],)).fetchone()
   if existing is not None:
    if tuple(existing)!=tuple(row):raise ValueError('Conflicting receipt IDs; manual review required.')
    continue
   # Unique dedup key conflicts fail closed rather than silently discard uncertain receipts.
   dest.execute('INSERT INTO '+table+' VALUES ('+','.join('?' for _ in columns)+')',row);count+=1
  dest.commit();return count

def adopt(release,live,trial):
 release,live,trial=map(lambda x:Path(x).resolve(),(release,live,trial))
 runtime=release/'runtime';marker=release/'STATE_ADOPTION_APPROVED.json'
 if runtime.exists() or marker.exists():raise ValueError('State already exists; adoption never overwrites it.')
 if any((r/'RESTORE_LOCK').exists() for r in (release,trial,trial.parent)):
  raise ValueError('Restore lock prevents state adoption.')
 token=uuid.uuid4().hex;backup=release/('adoption-backup-'+token);stage=release/('runtime.pending-'+token)
 backup.mkdir();stage.mkdir();copied=[]
 def take(root,rel,category):
  source=safe_file(root,rel)
  if not source.is_file():return None
  dest=backup/category/rel;snapshot(source,dest);copied.append(dict(category=category,path=rel))
  return dest
 def install(source,rel):
  if source is None:return
  dest=stage/rel;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source,dest)
 try:
  for rel in ('jarvis_memory.db','jarvis_timers.db'):
   install(take(live,rel,'original'),rel)
  for rel in SERVICE_DATABASES:install(take(trial,rel,'development'),rel)
  # Merge cost metadata from distinct runtime ledgers; never print prompts or rows.
  ledgers=[take(live,'.jarvis_usage.sqlite3','original'),take(trial,'.jarvis_usage.sqlite3','development'),take(trial,'core-text-data/.jarvis_usage.sqlite3','development')]
  with closing(sqlite3.connect(stage/'.jarvis_usage.sqlite3')) as dest:
   dest.execute('CREATE TABLE usage(stamp TEXT,model TEXT,dollars REAL)');seen=set()
   for ledger in filter(None,ledgers):
    with closing(sqlite3.connect(ledger)) as src:
     if [x[1] for x in src.execute('PRAGMA table_info(usage)')]!=['stamp','model','dollars']:raise ValueError('Unsupported usage ledger.')
     for row in src.execute('SELECT stamp,model,dollars FROM usage'):
      if tuple(row) not in seen:dest.execute('INSERT INTO usage VALUES (?,?,?)',row);seen.add(tuple(row))
   dest.commit()
  # Both prototype and native camera analysis receipts consume the same daily budget.
  extra=take(trial,'camera-vision-data/core-receipts.sqlite3','development')
  receipt=stage/'camera-vision-data/receipts.sqlite3'
  if extra:
   if not receipt.exists():install(extra,'camera-vision-data/receipts.sqlite3')
   else:merge_table(extra,receipt,'calls',['id','origin','snapshot_id','sha','question_hash','model','status','started','day','usage'])
  # Preserve prototype photo attempts in the native remote-photo receipt budget too.
  extra=take(trial,'camera-delivery-data/core-receipts.sqlite3','development')
  if extra:
   target=stage/'remote-camera.sqlite3'
   with closing(sqlite3.connect(extra)) as src,closing(sqlite3.connect(target)) as dest:
    if [x[1] for x in src.execute('PRAGMA table_info(sends)')]!=['id','sha','owner','bot','started','status','message_id']:raise ValueError('Unsupported photo receipt schema.')
    dest.execute('CREATE TABLE IF NOT EXISTS receipts(id TEXT PRIMARY KEY,started REAL,status TEXT,message_id INTEGER)')
    for row in src.execute('SELECT id,started,status,message_id FROM sends'):
     dest.execute('INSERT INTO receipts VALUES (?,?,?,?)',('core-'+row[0],*row[1:]))
    dest.commit()
  changes={}
  mission=stage/'mission-data/missions.sqlite3'
  if mission.exists():
   with closing(sqlite3.connect(mission)) as db:
    # These versions support pause. Older versions need an explicit schema migration first.
    if db.execute('PRAGMA user_version').fetchone()[0] not in (3,4):raise ValueError('Unsupported mission adoption version.')
    changes['paused_report_missions']=db.execute("UPDATE missions SET paused=1,status='queued',lease=NULL,lease_until=NULL WHERE status IN ('queued','running')").rowcount;db.commit()
  analysis=stage/'analysis-data/reports.sqlite3'
  if analysis.exists():
   with closing(sqlite3.connect(analysis)) as db:
    changes['cancelled_old_queued_analyses']=db.execute("UPDATE analyses SET status='cancelled' WHERE status='queued'").rowcount
    changes['uncertain_old_running_analyses']=db.execute("UPDATE analyses SET status='unknown' WHERE status='running'").rowcount;db.commit()
  timers=stage/'jarvis_timers.db'
  if timers.exists():
   with closing(sqlite3.connect(timers)) as db:
    changes['archived_old_timers']=db.execute('SELECT COUNT(*) FROM timers').fetchone()[0]
    db.execute('DELETE FROM timers');db.commit()
  # Preserve latest cursor metadata, while live bridge also rejects pre-start messages.
  cursors=[]
  for root in (live,trial):
   source=safe_file(root,'.jarvis_telegram_cursor.json')
   if source.is_file():
    value=json.loads(source.read_text(encoding='utf-8'))
    if type(value.get('offset')) is int and value['offset']>=0 and type(value.get('owner')) is int and isinstance(value.get('bot'),str):
     cursors.append((source.stat().st_mtime,value))
  if cursors:
   value=max(cursors,key=lambda x:x[0])[1]
   (stage/'.jarvis_telegram_cursor.json').write_text(json.dumps(value),encoding='utf-8')
  # Only the readiness receipt is public metadata; backups contain private local data.
  receipt=dict(version=1,status='prepared-for-supervised-trial',created_utc=datetime.now(timezone.utc).isoformat(),backup_folder=backup.name,copied=copied,changes=changes)
  (backup/'adoption-receipt.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8')
  stage.rename(runtime)
  marker.write_text(json.dumps(receipt,indent=2),encoding='utf-8')
  return dict(status=receipt['status'],database_snapshots=len(copied),changes=changes)
 except Exception:
  # Keep incomplete staging for inspection; never mark it ready or alter original data.
  raise
