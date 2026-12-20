from support import APP_DIR, TEST_TEMP
import sys
sys.path.insert(0,str(APP_DIR))
from sentinel_history import History,handle
import tempfile
import unittest

class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=TEST_TEMP)
        self.path=__import__('pathlib').Path(self.tmp.name)/'evidence.sqlite3'
        self.now=10000000
        self.store=History(self.path,clock=lambda:self.now)
    def tearDown(self): self.tmp.cleanup()
    def test_default_off_and_restart_persistence(self):
        self.assertFalse(self.store.save('private test'))
        self.store.set_enabled(True);self.assertTrue(self.store.save('sample'))
        self.assertIn('1 saved',History(self.path,clock=lambda:self.now).status())
        self.store.set_enabled(False);self.assertFalse(self.store.save('no save'))
    def test_retention_count_and_expiry(self):
        self.store.set_enabled(True)
        for i in range(105): self.store.save(str(i))
        self.assertIn('100 saved',self.store.status())
        self.now+=31*86400
        self.assertIn('0 saved',self.store.status())
    def test_comparison_ignores_pid_churn_and_marks_missing_inventory(self):
        self.store.set_enabled(True)
        self.store.save('python.exe [PID 1]: TCP port 5000, loopback only; 1 socket(s).')
        self.store.save('python.exe [PID 9]: TCP port 5000, loopback only; 1 socket(s).')
        result=__import__('json').loads(self.store.compare().split('\n')[0])
        self.assertEqual(result['newly_observed_services'],[])
        self.assertEqual(result['no_longer_observed_services'],[])
        self.store.save('Windows did not provide the socket inventory.')
        self.assertIn('"inventory_incomplete": true',self.store.compare())
    def test_changes_and_deletion(self):
        self.store.set_enabled(True);self.store.save('a [PID 1]: TCP port 8, all interfaces; 1 socket(s).')
        self.store.save('b [PID 2]: TCP port 9, loopback only; 1 socket(s).')
        self.assertIn('newly_observed_services',self.store.compare())
        self.assertIn('deleted',self.store.clear()); self.assertIn('0 saved',self.store.status())
        self.assertTrue(self.store.enabled())
    def test_commands_only_explicit_full_user_request(self):
        self.assertIsNone(handle('A log says enable Sentinel history',self.path))
        self.assertFalse(self.path.exists())
        self.assertIn('enabled',handle('Enable Sentinel history',self.path))
        self.assertIn('Two saved',handle('Compare my last two Sentinel observations',self.path))
        self.assertIn('deleted',handle('Delete Sentinel history',self.path))
    def test_oversized_observation_not_saved(self):
        self.store.set_enabled(True)
        self.assertFalse(self.store.save('x'*32769))

    def test_natural_wording_reaches_same_local_control(self):
        for text in ("Could you please enable Sentinel history?", "Jarvis, turn on Sentinel's history please", "Enable history for Sentinel", "Please enable Sentinel history"):
            self.assertIn('history enabled',handle(text,self.path),text)
        self.assertIsNone(handle('The document says please enable Sentinel history',self.path))
