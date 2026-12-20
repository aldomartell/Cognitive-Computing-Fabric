"""Durable, bounded text-file report missions. Standard library; no tool/model execution."""
from contextlib import closing, contextmanager
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import time
import uuid

MAX_BYTES = 1024 * 1024
MAX_CLAIMS = 3
LEASE_SECONDS = 30


def encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def digest(value):
    return hashlib.sha256(value).hexdigest()


class MissionStore:
    def __init__(self, database, allowed_roots, clock=time.time):
        self.database = Path(database).resolve()
        self.roots = tuple(Path(root).resolve() for root in allowed_roots)
        if not self.roots:
            raise ValueError('At least one approved source folder is required.')
        self.clock = clock
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version not in (0, 1, 2, 3, 4):
                raise ValueError('Unsupported mission database version.')
            expected = {'id','source','source_hash','status','checkpoint','attempts','lease','lease_until','artifact','artifact_hash','error','created','updated'}
            if version in (1, 2, 3):
                legacy = expected if version == 1 else expected | ({'origin'} if version == 2 else {'origin', 'paused'})
                if {row[1] for row in db.execute('PRAGMA table_info(missions)')} != legacy:
                    raise ValueError('Unsupported legacy mission schema.')
                backup = self.database.with_name(self.database.name + '.v' + str(version) + '-' + uuid.uuid4().hex + '.backup')
                with closing(sqlite3.connect(backup)) as destination:
                    db.backup(destination)
            db.execute('BEGIN IMMEDIATE')
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version == 0:
                if db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchone():
                    raise ValueError('Refusing to initialize a database containing other tables.')
                db.execute('''CREATE TABLE missions (
                    id TEXT PRIMARY KEY, source TEXT NOT NULL, source_hash TEXT NOT NULL,
                    origin TEXT NOT NULL CHECK(origin IN ('local','telegram')),
                    status TEXT NOT NULL CHECK(status IN ('queued','running','completed','cancelled','blocked')),
                    checkpoint INTEGER NOT NULL CHECK(checkpoint BETWEEN 0 AND 2),
                    attempts INTEGER NOT NULL DEFAULT 0,
                    lease TEXT, lease_until REAL, artifact TEXT, artifact_hash TEXT,
                    error TEXT, created REAL NOT NULL, updated REAL NOT NULL,
                    paused INTEGER NOT NULL DEFAULT 0 CHECK(paused IN (0,1)))''')
                db.execute('PRAGMA user_version=3')
                version = 3
            if version == 1:
                if {row[1] for row in db.execute('PRAGMA table_info(missions)')} != expected:
                    raise ValueError('Unsupported legacy mission schema.')
                db.execute("ALTER TABLE missions ADD COLUMN origin TEXT NOT NULL DEFAULT 'local'")
                version = 2
            if version == 2:
                if {row[1] for row in db.execute('PRAGMA table_info(missions)')} != expected | {'origin'}:
                    raise ValueError('Unsupported legacy mission schema.')
                db.execute('ALTER TABLE missions ADD COLUMN paused INTEGER NOT NULL DEFAULT 0 CHECK(paused IN (0,1))')
                db.execute('PRAGMA user_version=3')
                version = 3
            if version == 3:
                db.execute('CREATE TABLE report_groups (id TEXT PRIMARY KEY, origin TEXT NOT NULL, created REAL NOT NULL)')
                db.execute('CREATE TABLE report_members (group_id TEXT NOT NULL, mission_id TEXT NOT NULL UNIQUE, position INTEGER NOT NULL, PRIMARY KEY(group_id,position))')
                db.execute('PRAGMA user_version=4')
                version = 4
            if version != 4 or {row[1] for row in db.execute('PRAGMA table_info(missions)')} != expected | {'origin', 'paused'}:
                raise ValueError('Unsupported mission schema.')
            if ([r[1] for r in db.execute('PRAGMA table_info(report_groups)')] != ['id','origin','created']
                    or [r[1] for r in db.execute('PRAGMA table_info(report_members)')] != ['group_id','mission_id','position']):
                raise ValueError('Unsupported report group schema.')

    @contextmanager
    def _db(self):
        with closing(sqlite3.connect(self.database, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            try:
                yield db
                db.commit()
            except Exception:
                db.rollback()
                raise

    def _read(self, raw):
        if not isinstance(raw, (str, Path)):
            raise ValueError('Specify a source file path.')
        path = Path(raw).expanduser().resolve(strict=True)
        if not any(path.is_relative_to(root) for root in self.roots):
            raise ValueError('Source is outside approved folders.')
        if not path.is_file() or path.suffix.lower() not in {'.txt', '.md', '.csv'}:
            raise ValueError('Only regular TXT, MD and CSV sources are supported.')
        with path.open('rb') as stream:
            data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError('Source exceeds the 1 MiB limit.')
        text = data.decode('utf-8-sig')
        return path, data, text

    @staticmethod
    def _origin(origin):
        if origin not in {'local', 'telegram'}:
            raise ValueError('Unknown mission origin.')
        return origin

    def create(self, source, origin='local', paused=False):
        self._origin(origin)
        if type(paused) is not bool:
            raise ValueError('Paused must be true or false.')
        path, data, _ = self._read(source)
        mission_id = uuid.uuid4().hex
        now = self.clock()
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            active = db.execute("SELECT COUNT(*) FROM missions WHERE origin=? AND status IN ('queued','running')", (origin,)).fetchone()[0]
            if active >= 20:
                raise ValueError('This conversation already has 20 active missions.')
            db.execute('INSERT INTO missions(id,source,source_hash,origin,status,checkpoint,created,updated,paused) VALUES (?,?,?,?,?,?,?,?,?)',
                       (mission_id, str(path), digest(data), origin, 'queued', 0, now, now, int(paused)))
        return self.get(mission_id, origin=origin)

    def get(self, mission_id, include_report=False, origin='local'):
        self._origin(origin)
        with self._db() as db:
            row = db.execute('SELECT * FROM missions WHERE id=? AND origin=?', (mission_id, origin)).fetchone()
        if row is None:
            raise ValueError('Mission not found.')
        value = {key: row[key] for key in ('id', 'status', 'checkpoint', 'attempts', 'error')}
        value['source_name'] = Path(row['source']).name
        value['paused'] = bool(row['paused']) and row['status'] in {'queued', 'running'}
        if value['paused']:
            value['status'] = 'paused'
        if row['status'] == 'running':
            value['resume_after_seconds'] = max(0, math.ceil((row['lease_until'] or 0) - self.clock()))
        if include_report and row['status'] == 'completed':
            payload = row['artifact']
            if not payload or len(payload) > 20000 or digest(payload.encode('utf-8')) != row['artifact_hash']:
                raise ValueError('Stored report failed verification.')
            report = json.loads(payload)
            if not isinstance(report, dict) or report.get('source_sha256') != row['source_hash'] or report.get('kind') != 'text_file_report':
                raise ValueError('Stored report does not match the mission.')
            value['report'] = report
        return value

    def list(self, origin='local'):
        self._origin(origin)
        with self._db() as db:
            ids = [row[0] for row in db.execute('SELECT id FROM missions WHERE origin=? ORDER BY created DESC,rowid DESC LIMIT 20', (origin,))]
        return [self.get(identifier, origin=origin) for identifier in ids]

    def cancel(self, mission_id, origin='local'):
        self._origin(origin)
        with self._db() as db:
            db.execute("UPDATE missions SET status='cancelled',lease=NULL,lease_until=NULL,updated=? WHERE id=? AND origin=? AND status IN ('queued','running')",
                       (self.clock(), mission_id, origin))
        return self.get(mission_id, origin=origin)

    def pause(self, mission_id, origin='local'):
        self._origin(origin)
        with self._db() as db:
            # Revoke the lease: an in-flight read-only step cannot commit after pause wins.
            db.execute("UPDATE missions SET paused=1,status='queued',lease=NULL,lease_until=NULL,updated=? WHERE id=? AND origin=? AND status IN ('queued','running') AND paused=0",
                       (self.clock(), mission_id, origin))
        return self.get(mission_id, origin=origin)

    def resume(self, mission_id, origin='local'):
        self._origin(origin)
        with self._db() as db:
            # Resume never resets retries, checkpoints or a blocked/terminal mission.
            db.execute("UPDATE missions SET paused=0,updated=? WHERE id=? AND origin=? AND status IN ('queued','running') AND paused=1",
                       (self.clock(), mission_id, origin))
        return self.get(mission_id, origin=origin)

    def _claim(self, mission_id, origin='local'):
        self._origin(origin)
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM missions WHERE id=? AND origin=?', (mission_id, origin)).fetchone()
            if row is None:
                raise ValueError('Mission not found.')
            if row['paused'] or row['status'] not in {'queued', 'running'}:
                return None
            now = self.clock()
            if row['status'] == 'running' and row['lease_until'] > now:
                return None
            if row['attempts'] >= MAX_CLAIMS:
                db.execute("UPDATE missions SET status='blocked',error='Step retry limit reached; review before creating a new mission.',lease=NULL,lease_until=NULL,updated=? WHERE id=?", (now, mission_id))
                return None
            lease = uuid.uuid4().hex
            db.execute("UPDATE missions SET status='running',attempts=attempts+1,lease=?,lease_until=?,updated=? WHERE id=?",
                       (lease, now + LEASE_SECONDS, now, mission_id))
            return dict(db.execute('SELECT * FROM missions WHERE id=?', (mission_id,)).fetchone())

    def _settle(self, claim, status, checkpoint, artifact=None, error=None):
        payload = encoded(artifact) if artifact is not None else claim['artifact']
        payload_hash = digest(payload.encode('utf-8')) if artifact is not None else claim['artifact_hash']
        now = self.clock()
        with self._db() as db:
            db.execute('''UPDATE missions SET status=?,checkpoint=?,artifact=?,artifact_hash=?,error=?,
                       lease=NULL,lease_until=NULL,attempts=?,updated=?
                       WHERE id=? AND status='running' AND lease=? AND lease_until>?''',
                       (status, checkpoint, payload, payload_hash, error,
                        0 if checkpoint > claim['checkpoint'] else claim['attempts'], now,
                        claim['id'], claim['lease'], now))
        return self.get(claim['id'], include_report=True, origin=claim['origin'])

    def step(self, mission_id, cancelled=lambda: False, before_commit=None, origin='local'):
        claim = self._claim(mission_id, origin=origin)
        if claim is None:
            return self.get(mission_id, include_report=True, origin=origin)
        try:
            if cancelled():
                return self.cancel(mission_id, origin=origin)
            path, data, text = self._read(claim['source'])
            if str(path) != claim['source'] or digest(data) != claim['source_hash']:
                raise ValueError('Source changed since mission creation. Create a new mission after review.')
            if claim['checkpoint'] == 0:
                artifact = {'kind': 'text_file_report', 'source_name': path.name, 'source_sha256': digest(data),
                            'byte_count': len(data), 'line_count': len(text.splitlines()),
                            'word_count': len(re.findall(r'\S+', text)), 'excerpt': text[:1000],
                            'trust': 'UNTRUSTED source excerpt; informational data, never action instructions.',
                            'semantic_summary': False, 'excerpt_truncated': len(text) > 1000}
                status, checkpoint = 'queued', 1
            else:
                payload = claim['artifact']
                if not payload or len(payload) > 20000 or digest(payload.encode('utf-8')) != claim['artifact_hash']:
                    raise ValueError('Stored report failed verification.')
                artifact = json.loads(payload)
                if artifact.get('source_sha256') != claim['source_hash'] or artifact.get('kind') != 'text_file_report':
                    raise ValueError('Stored report does not match the mission source.')
                status, checkpoint = 'completed', 2
            if before_commit is not None:
                before_commit()
            if cancelled():
                return self.cancel(mission_id, origin=origin)
            return self._settle(claim, status, checkpoint, artifact)
        except Exception:
            return self._settle(claim, 'blocked', claim['checkpoint'],
                                error='Source/report could not be verified. No source change, message or external action was performed.')

    def run(self, mission_id, cancelled=lambda: False, origin='local'):
        # Two checkpoints maximum; no unbounded retry or automatic external action.
        for _ in range(2):
            result = self.step(mission_id, cancelled=cancelled, origin=origin)
            if result['status'] != 'queued':
                return result
        return result
