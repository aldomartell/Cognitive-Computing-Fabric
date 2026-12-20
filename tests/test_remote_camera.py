from support import TEST_TEMP
from unittest.mock import Mock, patch
from pathlib import Path
import queue, tempfile, threading, time, unittest
from jarvis_telegram import TelegramBridge, PairedDocumentSender, TelegramError

class RemoteCameraTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=TEST_TEMP); self.addCleanup(self.tmp.cleanup)
        self.api=Mock(fingerprint='test'); self.api._base='https://example.invalid/'; self.desktop=Mock(); self.desktop.commands=queue.Queue(maxsize=2)
        self.b=TelegramBridge(self.api,123,Path(self.tmp.name),self.desktop); self.b.camera_only=True
        self.c=self.b.remote_camera; self.now=time.time(); self.c.clock=lambda:self.now
        self.camera=Mock(); self.camera.runner.capture.return_value=b'jpeg-test'
    def message(self,text,**kw):
        m=dict(text=text,date=int(time.time()),chat=dict(id=123,type='private'), **{'from':dict(id=123,is_bot=False)})
        m.update(kw); return m
    def send(self,text,**kw): self.b.handle(dict(message=self.message(text,**kw)))
    def confirm(self):
        self.send('/camera'); code=self.c.pending[0]; self.send('/camera_confirm '+code)
        return self.desktop.commands.get_nowait()
    def test_preview_no_capture_no_queue(self):
        self.send('/camera'); self.assertTrue(self.desktop.commands.empty()); self.camera.runner.capture.assert_not_called()
        self.assertIn('No AI analysis',self.api.send.call_args[0][1])
    def test_wrong_actor_group_and_bot_rejected(self):
        for changes in [{'from':dict(id=456,is_bot=False)}, {'from':dict(id=123,is_bot=True)}, {'chat':dict(id=123,type='group')}, {'chat':dict(id=456,type='private')}]:
            self.send('/camera',**changes); self.assertIsNone(self.c.pending)
    def test_forwarded_and_stale_rejected(self):
        self.send('/camera',forward_origin={}); self.assertIsNone(self.c.pending)
        self.send('/camera',date=int(time.time())-200); self.assertIsNone(self.c.pending)
    def test_expiry_wrong_code_and_replay(self):
        self.send('/camera'); code=self.c.pending[0]; self.now+=61; self.send('/camera_confirm '+code); self.assertTrue(self.desktop.commands.empty())
        self.send('/camera'); self.send('/camera_confirm wrong'); self.assertTrue(self.desktop.commands.empty())
        cmd=self.confirm(); self.send('/camera_confirm anything'); self.assertTrue(self.desktop.commands.empty())
    def test_success_once_and_no_model_or_disk_image(self):
        cmd=self.confirm()
        with patch.object(PairedDocumentSender,'send_photo',return_value=5) as send:
            self.assertIn('delivered',self.c.execute(cmd,self.camera,lambda:False)); send.assert_called_once_with(b'jpeg-test')
            self.assertIn('expired',self.c.execute(cmd,self.camera,lambda:False))
        self.assertEqual(list(Path(self.tmp.name).glob('*.jpg')),[])
    def test_forged_proof_rejected(self):
        self.assertIn('expired',self.c.execute(dict(remote_camera_proof='fake'),self.camera,lambda:False)); self.camera.runner.capture.assert_not_called()
    def test_cancel_and_stop_invalidate_queue(self):
        for text in ('/camera_cancel','/stop'):
            cmd=self.confirm(); self.send(text); self.assertIn('expired',self.c.execute(cmd,self.camera,lambda:False))
        self.camera.runner.capture.assert_not_called()
    def test_kill_switch(self):
        cmd=self.confirm()
        with patch.dict('os.environ',JARVIS_CAMERA_ENABLED='0'):
            self.assertIn('expired',self.c.execute(cmd,self.camera,lambda:False))
        self.camera.runner.capture.assert_not_called()
    def test_cancel_during_capture_no_upload(self):
        cmd=self.confirm()
        self.camera.runner.capture.side_effect=lambda stop:(self.send('/camera_cancel') or b'jpeg')
        with patch.object(PairedDocumentSender,'send_photo') as send:
            self.assertIn('Cancelled',self.c.execute(cmd,self.camera,lambda:False)); send.assert_not_called()
    def test_unknown_not_retried_status_safe(self):
        cmd=self.confirm()
        with patch.object(PairedDocumentSender,'send_photo',side_effect=TelegramError('secret')) as send:
            self.assertNotIn('secret',self.c.execute(cmd,self.camera,lambda:False)); self.c.execute(cmd,self.camera,lambda:False); self.assertEqual(send.call_count,1)
        self.send('/camera_status'); self.assertIn('unknown',self.api.send.call_args[0][1])
    def test_daily_limit(self):
        with patch.object(PairedDocumentSender,'send_photo',return_value=5):
            for _ in range(5): self.c.execute(self.confirm(),self.camera,lambda:False)
            self.assertIn('limit',self.c.execute(self.confirm(),self.camera,lambda:False))
        self.assertEqual(self.camera.runner.capture.call_count,5)
    def test_camera_only_rejects_general_automation(self):
        self.send('Open Spotify'); self.assertTrue(self.desktop.commands.empty()); self.assertIn('Camera-only',self.api.send.call_args[0][1])
    def test_queue_expiry_and_restart_lose_authority(self):
        cmd=self.confirm(); self.now+=61
        self.assertIn('expired',self.c.execute(cmd,self.camera,lambda:False))
        from jarvis_remote_camera import RemoteCamera
        self.assertIn('expired',RemoteCamera(self.b).execute(cmd,self.camera,lambda:False))
        self.camera.runner.capture.assert_not_called()
    def test_queue_full_discards_proof(self):
        self.desktop.commands.put({}); self.desktop.commands.put({})
        self.send('/camera'); code=self.c.pending[0]; self.send('/camera_confirm '+code)
        self.assertEqual(self.c.proofs,{})
    def test_receipt_survives_restart_without_photo(self):
        cmd=self.confirm()
        with patch.object(PairedDocumentSender,'send_photo',return_value=5): self.c.execute(cmd,self.camera,lambda:False)
        from jarvis_remote_camera import RemoteCamera
        self.b.remote_camera=RemoteCamera(self.b); self.send('/camera_status')
        self.assertIn('sent',self.api.send.call_args[0][1])
    def test_main_dispatch_is_before_model_scope(self):
        from support import APP_DIR
        source=(APP_DIR/'jarvis v6.0.py').read_text(encoding='utf-8-sig')
        body=source[source.index('def handle_telegram_command'):source.index('def resume_listening_after_stop')]
        self.assertLess(body.index("if 'remote_camera_proof' in command"),body.index("_reply_bridge = bridge"))
    def test_operating_action_gate_blocks_camera_capture(self):
        cmd=self.confirm();self.c.controls.set('actions',False)
        self.assertIn('expired',self.c.execute(cmd,self.camera,lambda:False));self.camera.runner.capture.assert_not_called()
    def test_operating_toggle_does_not_revive_old_camera_approval(self):
        cmd=self.confirm();self.c.controls.set('actions',False);self.c.controls.set('actions',True)
        self.assertIn('expired',self.c.execute(cmd,self.camera,lambda:False));self.camera.runner.capture.assert_not_called()
    def test_operating_disable_during_capture_blocks_upload(self):
        cmd=self.confirm();self.camera.runner.capture.side_effect=lambda stopped:(self.c.controls.set('actions',False) and b'jpeg')
        with patch.object(PairedDocumentSender,'send_photo') as send:
            self.assertIn('Cancelled',self.c.execute(cmd,self.camera,lambda:False));send.assert_not_called()
    def test_fixed_owner_photo_upload(self):
        response=Mock(ok=True); response.json.return_value=dict(ok=True,result=dict(chat=dict(id=123,type='private'),message_id=5,photo=[{}]))
        with patch('jarvis_telegram.requests.post',return_value=response) as post:
            self.assertEqual(PairedDocumentSender(self.api,123).send_photo(b'jpeg'),5)
            self.assertEqual(post.call_args.kwargs['data'],dict(chat_id=123)); self.assertFalse(post.call_args.kwargs['allow_redirects'])
    def test_wrong_recipient_ack_fails(self):
        response=Mock(ok=True); response.json.return_value=dict(ok=True,result=dict(chat=dict(id=456,type='private'),message_id=5,photo=[{}]))
        with patch('jarvis_telegram.requests.post',return_value=response):
            with self.assertRaises(TelegramError): PairedDocumentSender(self.api,123).send_photo(b'jpeg')
if __name__=='__main__': unittest.main()

