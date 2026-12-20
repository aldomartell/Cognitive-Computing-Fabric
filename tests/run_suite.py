"""One-suite subprocess entrypoint. Real network and device/credential access denied."""
import importlib.util
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).absolute().parent.parent
TEMP = ROOT / '.test-tmp'
TEMP.mkdir(exist_ok=True)
os.environ.update(TEMP=str(TEMP), TMP=str(TEMP), JARVIS_DESKTOP='0', QT_QPA_PLATFORM='offscreen')
tempfile.tempdir = str(TEMP)
def forbidden(*args, **kwargs):
    raise RuntimeError('Offline test guard: real network/device/credential action denied')
socket.socket.connect = forbidden
socket.socket.connect_ex = forbidden
socket.create_connection = forbidden
import keyring
keyring.get_password = forbidden
keyring.set_password = forbidden
keyring.delete_password = forbidden
# Preload real NumPy so old optional-import fallbacks cannot replace it with an empty stub.
import numpy
import sounddevice
sounddevice.InputStream = Mock(side_effect=forbidden)
sounddevice.OutputStream = Mock(side_effect=forbidden)

name = sys.argv[1]
if not name.startswith('test_') or Path(name).name != name or not name.endswith('.py'):
    raise SystemExit('Choose one test_*.py suite')
path = ROOT/'tests'/name
started = time.perf_counter()
report = {'suite': name, 'network_disabled': True, 'live_audio_disabled': True, 'keychain_disabled': True}
try:
    spec = importlib.util.spec_from_file_location('isolated_suite', path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    suite = unittest.defaultTestLoader.loadTestsFromModule(module)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    report.update(tests=result.testsRun, failures=len(result.failures), errors=len(result.errors),
                  skipped=len(result.skipped), passed=result.wasSuccessful())
except Exception as error:
    import traceback
    traceback.print_exc()
    report.update(tests=0, failures=0, errors=1, skipped=0, passed=False, bootstrap_error=type(error).__name__)
report['seconds'] = round(time.perf_counter()-started, 3)
folder = Path(os.environ.get('JARVIS_TEST_REPORT_DIR', str(ROOT/'test-results')))
folder.mkdir(parents=True, exist_ok=True)
(folder/(name+'.json')).write_text(json.dumps(report, indent=2), encoding='utf-8')
print(json.dumps(report), flush=True)
sys.exit(0 if report['passed'] else 1)
