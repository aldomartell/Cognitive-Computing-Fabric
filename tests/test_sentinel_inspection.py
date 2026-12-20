from support import APP_DIR
import sys
sys.path.insert(0,str(APP_DIR))
import sentinel_capture as sc
import socket
import threading
import types
import unittest
from unittest.mock import Mock, patch

class InspectionTests(unittest.TestCase):
    def fixture(self):
        class Error(Exception): pass
        ps=types.SimpleNamespace(Error=Error,CONN_ESTABLISHED='ESTABLISHED',CONN_LISTEN='LISTEN',Process=Mock())
        ps.Process.return_value.name.return_value='spotify.exe'
        def entry(ip,port,status='LISTEN',pid=12,kind=socket.SOCK_STREAM):
            return types.SimpleNamespace(type=kind,status=status,pid=pid,laddr=types.SimpleNamespace(ip=ip,port=port))
        return ps,entry
    def test_ownership_binding_and_privacy(self):
        ps,e=self.fixture()
        result='\n'.join(sc.describe_sockets([e('0.0.0.0',8080),e('::1',5000),e('10.11.12.13',443,'ESTABLISHED')],ps))
        self.assertIn('spotify.exe [PID 12]',result)
        self.assertIn('all interfaces',result)
        self.assertIn('loopback only',result)
        self.assertIn('NOT application bandwidth',result)
        self.assertNotIn('10.11.12.13',result)
        ps.Process.assert_called_once_with(12)
    def test_exited_owner_and_ipv6_mapped_loopback(self):
        ps,e=self.fixture(); ps.Process.side_effect=ps.Error()
        result='\n'.join(sc.describe_sockets([e('::ffff:127.0.0.1',9)],ps))
        self.assertIn('access denied',result); self.assertIn('loopback only',result)
    def test_bounds_and_control_characters(self):
        ps,e=self.fixture(); ps.Process.return_value.name.return_value='x\n'*100
        result=sc.describe_sockets([e('::',i) for i in range(30)],ps)
        self.assertIn('10 additional service entries omitted.',result)
        self.assertNotIn('\n',sc._safe_label('test\nlabel'))
    def test_cancel_never_starts_powershell(self):
        stop=threading.Event();stop.set()
        with patch('subprocess.Popen') as launch:
            self.assertIn('cancelled',sc.windows_protection(stop));launch.assert_not_called()
    def test_protection_filters_unexpected_fields(self):
        process=Mock(returncode=0)
        process.communicate.return_value=(b'{"defender":{"AntivirusEnabled":true,"secret":"hidden"},"firewall":"unavailable"}',None)
        with patch('os.name','nt'),patch('subprocess.Popen',return_value=process) as launch:
            result=sc.windows_protection(threading.Event())
        self.assertIn('AntivirusEnabled',result); self.assertNotIn('hidden',result)
        args=launch.call_args.args[0]; self.assertIn('-NonInteractive',args)
        self.assertIn('Get-NetFirewallProfile',args[-1]); self.assertNotIn('Set-',args[-1])
    def test_timeout_kills_and_reaps_helper(self):
        process=Mock()
        with patch('os.name','nt'),patch('subprocess.Popen',return_value=process),patch('time.monotonic',side_effect=[0,9]):
            self.assertIn('timed out',sc.windows_protection(threading.Event()))
        process.kill.assert_called_once();process.communicate.assert_called_once()

    def test_windows_inventory_runtime_failure_keeps_partial_report(self):
        ps,e=self.fixture(); ps.net_io_counters=Mock(return_value={})
        ps.net_connections=Mock(side_effect=RuntimeError('GetExtendedTcpTable failed'))
        with patch.dict(sys.modules,{'psutil':ps}),patch.object(sc,'windows_protection',return_value='Protection unavailable'):
            result=sc.observe_network(threading.Event(),seconds=0)
        self.assertIn('did not provide the socket inventory',result)
        self.assertIn('Protection unavailable',result)
