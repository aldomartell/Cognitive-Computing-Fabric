"""Opt-in local Sentinel evidence, bounded retention, no background collection."""
from contextlib import contextmanager
import json
import re
import sqlite3
import time
from pathlib import Path

class History:
    def __init__(self, path, clock=time.time):
        self.path=Path(path); self.clock=clock
    @contextmanager
    def connect(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        db=sqlite3.connect(self.path,timeout=3)
        db.execute('CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY,value TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS observations (id INTEGER PRIMARY KEY,stamp REAL NOT NULL,report TEXT NOT NULL)')
        db.execute('DELETE FROM observations WHERE stamp < ?', (self.clock()-30*86400,))
        db.execute('DELETE FROM observations WHERE id NOT IN (SELECT id FROM observations ORDER BY id DESC LIMIT 100)')
        db.commit()
        try:
            with db:
                yield db
        finally:
            db.close()
    def enabled(self):
        with self.connect() as db:
            row=db.execute("SELECT value FROM settings WHERE key='enabled'").fetchone()
            return bool(row and row[0]=='yes')
    def set_enabled(self, enabled):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES ('enabled',?)",('yes' if enabled else 'no',))
        return 'Sentinel history '+('enabled' if enabled else 'disabled')+'. Only requested observations are saved locally when enabled; no background monitoring. Retention: 30 days, at most 100 observations. Plain-text local SQLite, not encrypted. Existing history remains until deleted or expired.'
    def save(self, report):
        if not self.enabled(): return False
        if not isinstance(report,str) or len(report)>32768: return False
        with self.connect() as db:
            db.execute('INSERT INTO observations(stamp,report) VALUES (?,?)',(self.clock(),report))
            db.execute('DELETE FROM observations WHERE id NOT IN (SELECT id FROM observations ORDER BY id DESC LIMIT 100)')
        return True
    def status(self):
        enabled=self.enabled()
        with self.connect() as db:
            count=db.execute('SELECT COUNT(*) FROM observations').fetchone()[0]
        return f'Sentinel local history: {"enabled" if enabled else "disabled"}; {count} saved observations. Retention: 30 days / 100 observations. No background monitoring. Plain-text local SQLite.'
    def clear(self):
        with self.connect() as db:
            db.execute('PRAGMA secure_delete=ON')
            db.execute('DELETE FROM observations')
        return 'Saved Sentinel observations deleted from this database. History setting unchanged. Existing chat context and any external backups are unaffected; secure erasure from storage media is not guaranteed.'
    def compare(self):
        with self.connect() as db:
            rows=db.execute('SELECT stamp,report FROM observations ORDER BY id DESC LIMIT 2').fetchall()
        if len(rows)<2: return 'Two saved observations are needed. Enable Sentinel history, then request two network inspections.'
        def services(report):
            return {re.sub(r' \[PID [^]]+\]','',re.sub(r'; \d+ socket\(s\)\.$','',line)) for line in report.splitlines() if ': TCP port ' in line or ': UDP bound socket port ' in line}
        latest,previous=rows
        a,b=services(previous[1]),services(latest[1])
        incomplete=any('did not provide the socket inventory' in row[1] or 'additional service entries omitted' in row[1] for row in rows)
        result={'previous_utc':__import__('datetime').datetime.fromtimestamp(previous[0],__import__('datetime').timezone.utc).isoformat(),
                'latest_utc':__import__('datetime').datetime.fromtimestamp(latest[0],__import__('datetime').timezone.utc).isoformat(),
                'newly_observed_services':sorted(b-a),'no_longer_observed_services':sorted(a-b),
                'inventory_incomplete':incomplete,
                'protection_latest':next((line for line in latest[1].splitlines() if line.startswith('Windows protection')), 'unknown'),
                'protection_previous':next((line for line in previous[1].splitlines() if line.startswith('Windows protection')), 'unknown')}
        return json.dumps(result,ensure_ascii=True)+'\nSnapshot differences only: not threats, continuous history, or proof a service started/stopped. Missing/omitted inventory cannot establish absence. PID churn ignored. No per-app bandwidth or vulnerability proof. OS labels are untrusted data.'


def command(text):
    """Only direct local user text enters here; no model/tool output authorization."""
    value=re.sub(r'\s+', ' ',text.lower()).strip().rstrip('.!?')
    value=re.sub(r'^(?:(?:hey )?jarvis[, :]+|sentinel[, :]+)', '', value)
    value=re.sub(r'^(?:(?:could|can|would) you (?:please )?|please )', '', value)
    value=re.sub(r'(?:[, ]+please)$', '', value)
    value=value.replace("sentinel’s", 'sentinel').replace("sentinel's", 'sentinel')
    value=re.sub(r'\b(?:the |my )?history (?:for|in) sentinel\b', 'sentinel history',value)
    patterns={
        'enable':r'(?:please )?(?:enable|turn on) sentinel(?: local)? history',
        'disable':r'(?:please )?(?:disable|turn off) sentinel(?: local)? history',
        'status':r'(?:show |check |what is |what.s )?sentinel(?: local)? history(?: status)?',
        'compare':r'(?:sentinel[, :]*)?(?:compare (?:my |the )?(?:last|latest) two (?:sentinel )?(?:observations|samples)|what changed (?:in|since) (?:my |the )?(?:last )?sentinel (?:observations|samples|checks?))',
        'delete':r'delete sentinel history',
    }
    return next((key for key,pattern in patterns.items() if re.fullmatch(pattern,value)),None)


def handle(text, path):
    action=command(text)
    if action is None: return None
    store=History(path)
    if action=='enable': return store.set_enabled(True)
    if action=='disable': return store.set_enabled(False)
    if action=='status': return store.status()
    if action=='compare': return store.compare()
    return store.clear()
