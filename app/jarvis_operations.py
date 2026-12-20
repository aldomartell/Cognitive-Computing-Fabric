"""Local owner operating gates. Metadata only; missing configuration preserves legacy defaults."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import time

FLAGS={'cloud','actions','missions'}
class OperationBlocked(ValueError):pass

class OperatingControls:
    def __init__(self,path=None):self.path=None if path is None else Path(path).resolve()
    @staticmethod
    def _validate(db):
        if db.execute('PRAGMA user_version').fetchone()[0]!=1:raise ValueError('Unsupported operating-controls schema.')
        tables={row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        expected={'settings':['name','enabled'],'changes':['revision','stamp','name','enabled']}
        if tables!=set(expected):raise ValueError('Unsupported operating-controls schema.')
        for table,columns in expected.items():
            if [row[1] for row in db.execute('PRAGMA table_info('+table+')')]!=columns:raise ValueError('Unsupported operating-controls schema.')
    def _restore_locked(self):
        return self.path is not None and (self.path.parent.parent/'RESTORE_LOCK').exists()
    def snapshot(self):
        if self._restore_locked():
            return dict(valid=True,configured=True,revision=-2,restore_locked=True,cloud=False,actions=False,missions=False)
        if self.path is None or not self.path.exists():
            return dict(valid=True,configured=False,revision=0,cloud=True,actions=True,missions=True)
        try:
            with closing(sqlite3.connect(self.path.as_uri()+'?mode=ro',uri=True,timeout=1)) as db:
                db.execute('PRAGMA query_only=ON');db.execute('BEGIN');self._validate(db)
                rows=dict(db.execute('SELECT name,enabled FROM settings'))
                if set(rows)!=FLAGS or any(type(v) is not int or v not in (0,1) for v in rows.values()):raise ValueError('Invalid flags.')
                revision=db.execute('SELECT COALESCE(MAX(revision),0) FROM changes').fetchone()[0]
                if type(revision) is not int or revision<0:raise ValueError('Invalid revision.')
                return dict(valid=True,configured=True,revision=revision,**{key:bool(value) for key,value in rows.items()})
        except (sqlite3.Error,OSError,ValueError):
            return dict(valid=False,configured=True,revision=-1,cloud=False,actions=False,missions=False)
    def require(self,name):
        if name not in FLAGS:raise ValueError('Unknown operating control.')
        if not self.snapshot()[name]:raise OperationBlocked(name.title()+' is disabled by operating controls. No new operation started.')
    def set(self,name,enabled):
        if name not in FLAGS or type(enabled) is not bool:raise ValueError('Use cloud/actions/missions and on/off.')
        return self._set({name:enabled})
    def set_all(self,enabled):
        if type(enabled) is not bool:raise ValueError('Use on or off.')
        return self._set({name:enabled for name in sorted(FLAGS)})
    def _set(self,changes):
        if self._restore_locked():raise ValueError('Restored runtime is locked for inspection; controls cannot enable live work.')
        if self.path is None:raise ValueError('Operating-controls database is not configured.')
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(self.path,timeout=2)) as db:
            try:
                db.execute('BEGIN IMMEDIATE')
                tables={row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                version=db.execute('PRAGMA user_version').fetchone()[0]
                if not tables and version==0:
                    db.execute('CREATE TABLE settings (name TEXT PRIMARY KEY,enabled INTEGER NOT NULL CHECK(enabled IN (0,1)))')
                    db.execute('CREATE TABLE changes (revision INTEGER PRIMARY KEY,stamp REAL NOT NULL,name TEXT NOT NULL,enabled INTEGER NOT NULL)')
                    db.executemany('INSERT INTO settings VALUES (?,1)',[(flag,) for flag in sorted(FLAGS)])
                    db.execute('PRAGMA user_version=1')
                self._validate(db)
                current=dict(db.execute('SELECT name,enabled FROM settings'))
                if set(current)!=FLAGS or any(type(v) is not int or v not in (0,1) for v in current.values()):raise ValueError('Invalid operating controls.')
                revision=db.execute('SELECT COALESCE(MAX(revision),0) FROM changes').fetchone()[0]
                for name,enabled in changes.items():
                    revision+=1
                    db.execute('UPDATE settings SET enabled=? WHERE name=?',(int(enabled),name))
                    db.execute('INSERT INTO changes VALUES (?,?,?,?)',(revision,time.time(),name,int(enabled)))
                db.commit()
            except Exception:
                db.rollback();raise
        return self.snapshot()
    def tool_denial(self,name,category):
        state=self.snapshot()
        safe={'pause_mission','cancel_mission','cancel_analysis_report','cancel_timer','discard_camera_snapshot','cancel_file_action'}
        if not state['actions'] and category!='read' and name not in safe:
            return 'Actions are disabled by operating controls. Status and cancellation remain available.'
        if not state['missions'] and name in {'start_read_report_mission','start_collection_report_mission','resume_mission','start_analysis_report'}:
            return 'Report mission automation is disabled. Existing progress is retained.'
        if not state['cloud'] and name in {'research_web','analyze_image','analyze_screen','read_document','start_analysis_report','analyze_camera_snapshot'}:
            return 'Cloud analysis is disabled by operating controls.'
        return None

def storage_health(path,version):
    if path is None or not Path(path).is_file():return dict(status='not_initialized')
    try:
        with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True,timeout=1)) as db:
            db.execute('PRAGMA query_only=ON');deadline=time.monotonic()+1
            db.set_progress_handler(lambda:int(time.monotonic()>deadline),5000)
            actual=db.execute('PRAGMA user_version').fetchone()[0]
            if actual!=version:return dict(status='unsupported_schema',schema_version=actual)
            integrity=db.execute('PRAGMA quick_check(1)').fetchone()[0]
            return dict(status='readable' if integrity=='ok' else 'integrity_error',schema_version=actual)
    except (sqlite3.Error,OSError):return dict(status='unreadable')

def controls_text(state):
    return ('Operating controls: '+('valid' if state['valid'] else 'INVALID; gates fail closed')+'; revision '+str(state['revision'])+'\n'+
            'Claude calls: '+('on' if state['cloud'] else 'off')+'; dispatched actions/remote camera: '+('on' if state['actions'] else 'off')+
            '; report workers: '+('on' if state['missions'] else 'off')+
            '. In-flight requests may finish. Existing timers/notifications and unrelated programs are not stopped.')
