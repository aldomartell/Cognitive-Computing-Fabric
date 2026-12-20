"""Run each offline suite separately, from any working directory. No app startup."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).absolute().parent
parser = argparse.ArgumentParser()
parser.add_argument('suites', nargs='*', help='Optional test filenames; defaults to all test_*.py')
parser.add_argument('--report-dir', help='New evidence directory (default test-results)')
args = parser.parse_args()
folder = Path(args.report_dir).absolute() if args.report_dir else ROOT/'test-results'
folder.mkdir(parents=True, exist_ok=True)
names = args.suites or sorted(p.name for p in (ROOT/'tests').glob('test_*.py'))
reports = []
for name in names:
    if Path(name).name != name or not (ROOT/'tests'/name).is_file() or not name.startswith('test_'):
        parser.error('Invalid test suite: ' + name)
    env = dict(os.environ, JARVIS_TEST_REPORT_DIR=str(folder), PYTHONUTF8='1')
    with (folder/(name+'.log')).open('w',encoding='utf-8') as log:
        try:
            completed = subprocess.run([sys.executable, str(ROOT/'tests/run_suite.py'), name],
                                      cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=90)
        except subprocess.TimeoutExpired:
            report = {'suite':name, 'tests':0, 'errors':1, 'failures':0, 'skipped':0, 'passed':False, 'timeout':True}
        else:
            path = folder/(name+'.json')
            report = json.loads(path.read_text()) if path.exists() else {'suite':name,'tests':0,'errors':1,'failures':0,'skipped':0,'passed':False}
            if completed.returncode != 0:
                report['passed'] = False
    reports.append(report)
    print(f"{name}: {'PASS' if report['passed'] else 'FAIL'} ({report['tests']} tests)",flush=True)
summary = {key:sum(r.get(key,0) for r in reports) for key in ('tests','failures','errors','skipped')}
summary.update(passed=all(r['passed'] for r in reports), suites=reports)
(folder/'summary.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
print(json.dumps({k:v for k,v in summary.items() if k!='suites'}))
sys.exit(0 if summary['passed'] else 1)
