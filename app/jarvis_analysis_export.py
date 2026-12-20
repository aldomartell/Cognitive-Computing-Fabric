"""Confirmed local export of completed analyses. No model calls or external media."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import unicodedata
from jarvis_analysis import fingerprint

MAX_FILE_BYTES = 1024 * 1024


class AnalysisExporter:
    def __init__(self,store,allowed_roots,registry=None):
        self.store=store
        self.registry=registry
        self.roots=tuple(Path(root).resolve() for root in allowed_roots)

    def _target(self,raw):
        if not isinstance(raw,str) or not raw or '\x00' in raw:raise ValueError('Specify the full output path.')
        path=Path(raw)
        if not path.is_absolute() or path.suffix.lower() not in {'.txt','.docx'}:
            raise ValueError('Select an absolute .txt or .docx output path.')
        if (re.search(r'[<>:"|?*\x00-\x1f]',path.name) or path.name.endswith((' ','.'))
                or unicodedata.normalize('NFKC',path.name.split('.')[0].rstrip(' .')).upper() in {'CON','PRN','AUX','NUL',*(f'COM{i}' for i in range(1,10)),*(f'LPT{i}' for i in range(1,10))}):
            raise ValueError('Choose a regular portable filename.')
        parent=path.parent.resolve(strict=True)
        if not any(parent.is_relative_to(root) for root in self.roots):raise ValueError('Output is outside approved folders.')
        target=parent/path.name
        if target.exists() or target.is_symlink():raise ValueError('Output exists; choose a new filename.')
        return target

    def _snapshot(self,ident,origin):
        row=self.store.get(ident,origin,include_text=True)
        if row['status']!='completed':raise ValueError('Analysis must be completed first.')
        # Verify provenance too, not merely the generated result's hash.
        with self.store._db() as db:
            stored=db.execute('SELECT payload,payload_hash FROM analyses WHERE id=? AND origin=?',(row['id'],origin)).fetchone()
        if not stored or fingerprint(stored['payload'])!=stored['payload_hash']:
            raise ValueError('Saved source provenance failed verification.')
        return row

    def prepare(self,ident,path,origin):
        target=self._target(path)
        row=self._snapshot(ident,origin)
        return dict(name='export_analysis_report',origin=origin,analysis_id=row['id'],path=str(target),
                    snapshot_hash=fingerprint(json.dumps(row,sort_keys=True,ensure_ascii=False)),
                    sources=[source['name'] for source in row['sources']],partial=row['partial_source'])

    @staticmethod
    def _paragraphs(row):
        paragraphs=[('JARVIS Analysis Report','Title'),
                    ('AI-generated analysis; claims have not been independently verified.','Normal'),
                    (f'Analysis ID: {row["id"]}','Normal'),(f'Source mission: {row["source_id"]}','Normal'),
                    (f'Objective: {row["objective"]}','Normal'),(f'Model: {row["model"]}','Normal'),
                    ('Partial source excerpts were analyzed.' if row['partial_source'] else 'Selected source text was within the analysis character limit.','Normal'),
                    ('Analysis','Heading 1')]
        def plain(text):
            text=re.sub(r'\*\*(.+?)\*\*',r'\1',text)
            return re.sub(r'`([^`]+)`',r'\1',text)
        for line in row['text'].splitlines():
            stripped=line.strip()
            if not stripped:continue
            heading=re.match(r'^(#{1,3})\s+(.+)$',stripped)
            if heading:paragraphs.append((plain(heading[2]),f'Heading {len(heading[1])}'))
            elif stripped.startswith(('- ','* ')):paragraphs.append((plain(stripped[2:]),'List Bullet'))
            else:paragraphs.append((plain(stripped),'Normal'))
        paragraphs.append(('Source references','Heading 1'))
        for source in row['sources']:
            paragraphs.append((f'[{source["label"]}] {source["name"]} | SHA-256: {source["sha256"]} | '+('partial excerpt' if source['truncated'] else 'selected source text'),'Normal'))
        return paragraphs

    def _render(self,row,suffix):
        paragraphs=self._paragraphs(row)
        expected=[text for text,_ in paragraphs]
        if suffix=='.txt':
            data=('\n\n'.join(expected)+'\n').encode('utf-8')
        else:
            from docx import Document
            document=Document()
            for text,style in paragraphs:document.add_paragraph(text,style=style)
            output=io.BytesIO();document.save(output);data=output.getvalue()
        if len(data)>MAX_FILE_BYTES:raise ValueError('Rendered report exceeds the file size limit.')
        self._verify(data,suffix,expected)
        return data,expected

    @staticmethod
    def _verify(data,suffix,expected):
        if suffix=='.docx':
            from docx import Document
            if [p.text for p in Document(io.BytesIO(data)).paragraphs]!=expected:raise ValueError('Word report failed content verification.')
        elif data.decode('utf-8')!='\n\n'.join(expected)+'\n':raise ValueError('Text report failed verification.')

    def commit(self,proposal,*,origin,cancelled=lambda:False):
        result=dict(tool='export_analysis_report',ok=False,status='blocked',verified=False)
        opened=False
        try:
            if origin not in ('local','telegram') or proposal.get('origin')!=origin:raise ValueError('Confirm in the originating conversation.')
            target=self._target(proposal['path'])
            row=self._snapshot(proposal['analysis_id'],origin)
            if fingerprint(json.dumps(row,sort_keys=True,ensure_ascii=False))!=proposal['snapshot_hash']:
                raise ValueError('The saved report changed; prepare a new preview.')
            if cancelled():return dict(result,status='cancelled',message='Stopped before creating a report file.')
            data,expected=self._render(row,target.suffix.lower())
            if cancelled():return dict(result,status='cancelled',message='Stopped before creating a report file.')
            digest=hashlib.sha256(data).hexdigest()
            with target.open('x+b') as output:
                opened=True
                if cancelled():return dict(result,status='cancelled',message='Stopped after reserving the destination. An empty file may remain; inspect it before retrying.')
                output.write(data);output.flush();os.fsync(output.fileno());output.seek(0)
                verified=output.read(MAX_FILE_BYTES+1)
                if hashlib.sha256(verified).hexdigest()!=digest:raise ValueError('Saved file bytes failed verification.')
                self._verify(verified,target.suffix.lower(),expected)
            if self.registry is not None:
                self.registry.record(str(target),digest,origin,row['id'])
            return dict(result,ok=True,status='completed',verified=True,
                        message=f'Analysis report saved and content-checked: {target}. This is a local file; no file was sent and no new analysis request was made.',
                        path=str(target),analysis_id=row['id'],sha256=digest)
        except Exception:
            if opened:return dict(result,status='unknown',message='Report file could not be verified. A partial file may exist; inspect it before retrying. No overwrite or automatic retry was attempted.')
            return dict(result,message='Report export was not created. Check the completed report, installed Word library and unchanged approved destination; choose a new filename if needed.')
