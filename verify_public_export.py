"""Verify the reviewed public inventory and detect common accidental secret leaks.

Standard library only. Reports file/line/categories, never matching secret values.
A passing result is not a vulnerability audit or a guarantee that no secrets exist.
"""
from pathlib import Path
import ast
import hashlib
import json
import re
import sys

ROOT=Path(__file__).resolve().parent.parent
SKIP={'.git','__pycache__','.test-tmp','test-results','verification','.venv','venv'}
PATTERNS={
    'provider credential':r'(?:sk-ant-[A-Za-z0-9_-]{15,}|\b\d{7,12}:[A-Za-z0-9_-]{25,}|hf_[A-Za-z0-9]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[A-Z0-9]{16})',
    'private key':r'-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----',
    'personal profile':r'(?i)'+re.escape('Desktop'+'1.0')+r'|'+re.escape('In'+'wood')+r'|Aldo[.]Martell',
}
BLOCKED={'.db','.sqlite','.sqlite3','.pcap','.pcapng','.pem','.key','.p12','.pfx','.onnx','.safetensors','.pt','.pth','.bin','.wav','.mp3','.mp4','.jpg','.jpeg','.png','.log'}

def main():
    findings=[]
    manifest=json.loads((ROOT/'PUBLIC_EXPORT_MANIFEST.json').read_text(encoding='utf-8'))
    expected={item['path']:item['sha256'] for item in manifest['files']}
    actual={}
    for path in ROOT.rglob('*'):
        relative=path.relative_to(ROOT)
        if any(part in SKIP for part in relative.parts):continue
        if path.is_symlink():
            findings.append((relative.as_posix(),0,'linked file/directory'));continue
        if not path.is_file():continue
        name=relative.as_posix()
        if name=='PUBLIC_EXPORT_MANIFEST.json':continue
        actual[name]=hashlib.sha256(path.read_bytes()).hexdigest()
        if path.suffix.lower() in BLOCKED or path.name in {'fenrir-runtime.json','STATE_ADOPTION_APPROVED.json','organization-manifest.json','.env'} or re.search(r'(?i)(?:token_cache|sqlite3-|[.]db-)',path.name):
            findings.append((name,0,'private/generated file type'))
        try:text=path.read_text(encoding='utf-8')
        except UnicodeError:
            findings.append((name,0,'unexpected binary file'));continue
        if path.suffix=='.py':
            try:ast.parse(text)
            except SyntaxError:findings.append((name,0,'Python syntax error'))
        for number,line in enumerate(text.splitlines(),1):
            for label,pattern in PATTERNS.items():
                if re.search(pattern,line):findings.append((name,number,label))
            for email in re.findall(r'[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})',line):
                if email.lower() not in {'example.com','example.org','example.net','test.com','test.invalid'}:
                    findings.append((name,number,'review email address'))
    for name in sorted(set(expected)|set(actual)):
        if expected.get(name)!=actual.get(name):findings.append((name,0,'unreviewed/missing/modified file'))
    print(json.dumps({'passed':not findings,'reviewed_files':len(actual),'findings':[{'file':f,'line':n,'category':c} for f,n,c in findings]},indent=2))
    return 1 if findings else 0
if __name__=='__main__':raise SystemExit(main())
