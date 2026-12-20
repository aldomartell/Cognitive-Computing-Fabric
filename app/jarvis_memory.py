"""Explicit approved notes. No automatic capture, embeddings, or model calls."""
from contextlib import contextmanager
from pathlib import Path
import re
import sqlite3
import time
import uuid


class MemoryStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version not in (0, 1):
                raise ValueError('Unsupported memory database version')
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if version == 0:
                if tables:
                    raise ValueError('Refusing unrelated database')
                db.execute('CREATE TABLE memories (id TEXT PRIMARY KEY, text TEXT NOT NULL, origin TEXT NOT NULL, revision INTEGER NOT NULL, created REAL NOT NULL, updated REAL NOT NULL)')
                db.execute('PRAGMA user_version=1')
            expected = ['id', 'text', 'origin', 'revision', 'created', 'updated']
            if [r[1] for r in db.execute('PRAGMA table_info(memories)')] != expected:
                raise ValueError('Invalid memory schema')

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _text(text):
        if not isinstance(text, str) or not text.strip() or len(text) > 2000:
            raise ValueError('A note must contain 1–2000 characters')
        if '\x00' in text:
            raise ValueError('Invalid note')
        return text.strip()

    def add(self, text, *, approved=False, origin='local'):
        if approved is not True:
            raise ValueError('Explicit approval is required')
        if origin not in ('local', 'telegram'):
            raise ValueError('Invalid origin')
        text = self._text(text)
        ident, now = uuid.uuid4().hex, time.time()
        with self._db() as db:
            db.execute('INSERT INTO memories VALUES (?,?,?,?,?,?)', (ident, text, origin, 1, now, now))
        return self.get(ident)

    def get(self, ident):
        with self._db() as db:
            row = db.execute('SELECT * FROM memories WHERE id=?', (ident,)).fetchone()
        if row is None:
            raise ValueError('Memory not found')
        return dict(row)

    def search(self, query='', limit=20):
        if not isinstance(query, str) or len(query) > 2000:
            raise ValueError('Invalid search')
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError('Invalid result limit')
        # instr treats %, _, quotes and SQL-looking text literally.
        with self._db() as db:
            return [dict(r) for r in db.execute('SELECT * FROM memories WHERE instr(lower(text),lower(?))>0 ORDER BY updated DESC,rowid DESC LIMIT ?', (query, limit))]

    def relevant(self, question):
        """Find up to three approved notes using local keyword matching."""
        stop_words = set("what which when where would could should with from about that this have your does tell know help need best please using based".split())
        keywords = set(re.findall(r"[^\W_]+", question.casefold()))
        keywords = {word for word in keywords if len(word) >= 3 and word not in stop_words}
        if not keywords:
            return []
        with self._db() as db:
            rows = db.execute('SELECT text FROM memories ORDER BY updated DESC, rowid DESC')
            matches = []
            for row in rows:
                text = row['text']
                if len(text) > 600:
                    continue
                score = len(keywords.intersection(re.findall(r"[^\W_]+", text.casefold())))
                if score:
                    matches.append((score, text))
        matches.sort(key=lambda match: match[0], reverse=True)
        return [text for _, text in matches[:3]]

    def replace(self, ident, text, *, expected_revision, approved=False, cancelled=lambda:False):
        if approved is not True:
            raise ValueError('Explicit approval is required')
        text = self._text(text)
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            if cancelled():
                raise ValueError('Stopped before changing memory.')
            result = db.execute('UPDATE memories SET text=?,revision=revision+1,updated=? WHERE id=? AND revision=?', (text, time.time(), ident, expected_revision))
            if result.rowcount != 1:
                raise ValueError('Memory changed or is missing; review it again')
        return self.get(ident)

    def forget(self, ident, *, expected_revision, approved=False, cancelled=lambda:False):
        if approved is not True:
            raise ValueError('Explicit approval is required')
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            if cancelled():
                raise ValueError('Stopped before changing memory.')
            result = db.execute('DELETE FROM memories WHERE id=? AND revision=?', (ident, expected_revision))
            if result.rowcount != 1:
                raise ValueError('Memory changed or is missing; review it again')

    def backup(self, destination):
        destination = Path(destination)
        # Never overwrite an existing file, including the active database.
        with destination.open('xb'):
            pass
        target = sqlite3.connect(destination)
        try:
            with self._db() as source:
                source.backup(target)
        finally:
            target.close()
