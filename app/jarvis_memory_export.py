"""Owner-confirmed local note export. No network, credentials or model dependencies."""
import hashlib
import json
import os
import re
from pathlib import Path

MAX_EXPORT_BYTES = 8 * 1024 * 1024
MAX_EXPORT_NOTES = 1000


class MemoryExporter:
    def __init__(self, store, allowed_roots):
        self.store = store
        self.roots = tuple(Path(root).resolve() for root in allowed_roots)

    def _target(self, raw):
        if not isinstance(raw, str) or not raw or '\x00' in raw:
            raise ValueError('Specify the full destination JSON path.')
        path = Path(raw)
        if not path.is_absolute() or path.suffix.lower() != '.json':
            raise ValueError('Memory exports require an absolute .json destination.')
        if (re.search(r'[<>:"|?*\x00-\x1f]', path.name) or path.name.endswith((' ', '.'))
                or path.name.split('.')[0].upper() in {'CON','PRN','AUX','NUL',*(f'COM{i}' for i in range(1,10)),*(f'LPT{i}' for i in range(1,10))}):
            raise ValueError('Choose a regular portable JSON filename.')
        parent = path.parent.resolve(strict=True)
        if not any(parent.is_relative_to(root) for root in self.roots):
            raise ValueError('Export destination is outside approved folders.')
        target = parent / path.name
        if target.exists() or target.is_symlink():
            raise ValueError('Destination already exists; choose a new filename.')
        return target

    def _snapshot(self):
        with self.store._db() as db:
            rows = [dict(row) for row in db.execute('SELECT id,text,origin,revision,created,updated FROM memories ORDER BY id LIMIT ?', (MAX_EXPORT_NOTES+1,))]
        if len(rows) > MAX_EXPORT_NOTES:
            raise ValueError('Export exceeds the 1000-note limit; use a database backup instead.')
        data = json.dumps(dict(schema_version=1, kind='jarvis_approved_notes', notes=rows), ensure_ascii=False, sort_keys=True, indent=2).encode('utf-8')
        if len(data) > MAX_EXPORT_BYTES:
            raise ValueError('Export exceeds the 8 MiB limit.')
        return data, len(rows), hashlib.sha256(data).hexdigest()

    def prepare(self, path, origin):
        target = self._target(path)
        _, count, fingerprint = self._snapshot()
        return dict(name='export_notes', origin=origin, path=str(target), fingerprint=fingerprint, count=count)

    def commit(self, proposal, *, origin, cancelled=lambda:False):
        result = dict(tool='export_notes', ok=False, status='blocked', verified=False)
        opened = False
        try:
            if origin not in ('local','telegram') or proposal.get('origin') != origin:
                raise ValueError('Confirm in the conversation that requested this export.')
            target = self._target(proposal['path'])
            data, count, fingerprint = self._snapshot()
            if fingerprint != proposal['fingerprint'] or count != proposal['count']:
                raise ValueError('Saved notes changed since the preview; prepare a new export.')
            if cancelled():
                return dict(result, status='cancelled', message='Stopped before creating the memory export.')
            # Exclusive create: never replace a file that appeared after preview.
            with target.open('x+b') as output:
                opened = True
                if cancelled():
                    # Keep the empty file rather than risk deleting another process's replacement.
                    return dict(result, status='cancelled', message='Stopped after reserving the destination. An empty file may remain; inspect it before retrying.')
                output.write(data)
                output.flush()
                os.fsync(output.fileno())
                output.seek(0)
                if hashlib.sha256(output.read(MAX_EXPORT_BYTES+1)).hexdigest() != fingerprint:
                    raise OSError('Export verification failed')
            return dict(result, ok=True, status='completed', verified=True, message=f'Exported {count} approved notes to {target}. This is a local plain-text JSON file; nothing was sent.', path=str(target), note_count=count, sha256=fingerprint)
        except (OSError, ValueError, KeyError, TypeError):
            if opened:
                return dict(result, status='unknown', message='The export could not be verified. A partial file may exist; inspect it before retrying. No automatic resend or overwrite was attempted.')
            return dict(result, message='Export was not created. Check that the notes and approved destination are unchanged, and choose a new filename if it exists.')
