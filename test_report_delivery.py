from support import APP_DIR, TEST_TEMP
from pathlib import Path
from unittest.mock import Mock,patch
import hashlib, importlib.util, json, subprocess, sys, tempfile, types, unittest
import jarvis_telegram as telegram
from jarvis_delivery import DeliveryStore
from jarvis_analysis_tools import AnalysisTools

class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=TEST_TEMP);self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve();self.target=self.root/'report.txt';self.data=b'A verified local report.';self.target.write_bytes(self.data)
        self.sender=types.SimpleNamespace(owner=7,fingerprint='a'*64,send_document=Mock(return_value=42))
        self.factory=Mock(return_value=self.sender);self.now=1000.
        self.store=DeliveryStore(self.root/'delivery.db',[self.root],self.factory,clock=lambda:self.now)
        self.store.record(str(self.target),hashlib.sha256(self.data).hexdigest(),'local','analysis-test')
        self.engine=AnalysisTools(None,delivery=self.store)

    def prepare(self):return self.store.prepare(str(self.target),'local')

    def test_preview_does_not_send_and_names_recipient_exact_file(self):
        result=self.engine.execute('send_report_telegram',dict(path=str(self.target)),origin='local',user_text='Send '+str(self.target)+' to my Telegram')
        self.assertEqual(result['status'],'pending');self.assertIn(str(self.target),result['message']);self.assertIn('account ID 7',result['message'])
        self.sender.send_document.assert_not_called()

    def test_acknowledgement_persists_and_duplicate_is_blocked(self):
        proposal=self.prepare();result=self.store.commit(proposal,origin='local')
        self.assertTrue(result['verified']);self.assertEqual(result['delivery']['status'],'sent')
        self.sender.send_document.assert_called_once_with(self.target.name,self.data)
        reopened=DeliveryStore(self.store.path,[self.root],self.factory,clock=lambda:self.now)
        self.assertEqual(reopened.get(None,'local')['message_id'],42)
        self.assertFalse(reopened.commit(proposal,origin='local')['ok'])
        self.assertEqual(self.sender.send_document.call_count,1)

    def test_changed_file_or_pairing_blocks_before_send(self):
        proposal=self.prepare();self.target.write_bytes(b'Changed')
        self.assertFalse(self.store.commit(proposal,origin='local')['ok']);self.sender.send_document.assert_not_called()
        self.target.write_bytes(self.data);self.sender.owner=8
        self.assertFalse(self.store.commit(proposal,origin='local')['ok']);self.sender.send_document.assert_not_called()
        self.sender.owner=7;self.sender.fingerprint='b'*64
        self.assertFalse(self.store.commit(proposal,origin='local')['ok']);self.sender.send_document.assert_not_called()

    def test_unregistered_outside_type_size_and_foreign_origin_refused(self):
        raw=self.root/'arbitrary.txt';raw.write_text('private')
        for path,origin in ((str(raw),'local'),(str(self.target),'telegram'),(str(self.root.parent/'outside.txt'),'local')):
            with self.assertRaises((ValueError,OSError)):self.store.prepare(path,origin)
        huge=self.root/'huge.txt';huge.write_bytes(b'x'*(1024*1024+1));self.store.record(str(huge),'0'*64,'local','a')
        with self.assertRaises(ValueError):self.store.prepare(str(huge),'local')
        exe=self.root/'file.exe';exe.write_bytes(self.data);self.store.record(str(exe),hashlib.sha256(self.data).hexdigest(),'local','a')
        with self.assertRaises(ValueError):self.store.prepare(str(exe),'local')
        self.sender.send_document.assert_not_called()

    def test_wrong_confirmation_origin_and_stop(self):
        proposal=self.prepare()
        self.assertFalse(self.store.commit(proposal,origin='telegram')['ok'])
        self.assertEqual(self.store.commit(proposal,origin='local',cancelled=lambda:True)['status'],'cancelled')
        self.sender.send_document.assert_not_called()

    def test_timeout_is_unknown_and_never_retried(self):
        proposal=self.prepare();self.sender.send_document.side_effect=TimeoutError('simulated secret URL')
        result=self.store.commit(proposal,origin='local')
        self.assertEqual(result['status'],'unknown');self.assertNotIn('secret URL',str(result))
        self.assertEqual(self.store.get(None,'local')['status'],'unknown')
        self.assertFalse(self.store.commit(proposal,origin='local')['ok']);self.assertEqual(self.sender.send_document.call_count,1)

    def test_actual_child_process_crash_after_reservation_has_no_replay(self):
        proposal=self.prepare()
        code="import sys,json,types;sys.path.insert(0,sys.argv[1]);from jarvis_delivery import DeliveryStore;sender=types.SimpleNamespace(owner=7,fingerprint='a'*64,send_document=lambda n,b:sys.exit(23));s=DeliveryStore(sys.argv[2],[sys.argv[3]],lambda:sender,clock=lambda:1000.);s.commit(json.loads(sys.argv[4]),origin='local')"
        result=subprocess.run([sys.executable,'-I','-c',code,str(APP_DIR),str(self.store.path),str(self.root),json.dumps(proposal)],capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,23,result.stderr)
        self.now+=91
        reopened=DeliveryStore(self.store.path,[self.root],self.factory,clock=lambda:self.now)
        self.assertEqual(reopened.get(None,'local')['status'],'unknown')
        self.assertFalse(reopened.commit(proposal,origin='local')['ok']);self.sender.send_document.assert_not_called()

    def test_daily_limit(self):
        for i in range(6):
            data=f'Report {i}'.encode();path=self.root/f'{i}.txt';path.write_bytes(data)
            self.store.record(str(path),hashlib.sha256(data).hexdigest(),'local','a')
            result=self.store.commit(self.store.prepare(str(path),'local'),origin='local')
            self.assertEqual(result['ok'],i<5)
        self.assertEqual(self.sender.send_document.call_count,5)

    def test_receipt_is_origin_scoped(self):
        result=self.store.commit(self.prepare(),origin='local')
        with self.assertRaises(ValueError):self.store.get(result['delivery']['id'],'telegram')
        with self.assertRaises(ValueError):self.store.get(None,'telegram')

    def test_unrequested_invented_negated_send_is_blocked(self):
        for text in ('hello','Send some file to Telegram','Do not send '+str(self.target)+' to Telegram','Send '+str(self.target)+'.exe to Telegram'):
            self.assertFalse(self.engine.execute('send_report_telegram',dict(path=str(self.target)),origin='local',user_text=text)['ok'])
        self.sender.send_document.assert_not_called()

    def tools(self):
        with patch.dict(sys.modules,{n:types.ModuleType(n) for n in ('psutil','requests','pyperclip')}):
            spec=importlib.util.spec_from_file_location('delivery_dispatch',APP_DIR/'jarvis_tools.py')
            tools=importlib.util.module_from_spec(spec);spec.loader.exec_module(tools)
        tools.register_analysis(self.engine);tools.set_conversation_origin('local');return tools

    def test_shared_confirmation_new_turn_same_origin_and_no_self_approval(self):
        tools=self.tools();text='Send '+str(self.target)+' to Telegram'
        tools.begin_user_turn(text);tools.mark_untrusted_content()
        self.assertEqual(tools.execute_tool('send_report_telegram',dict(path=str(self.target)))['status'],'pending')
        self.assertEqual(tools.resolve_confirmation('yes')['status'],'blocked');self.sender.send_document.assert_not_called()
        tools.set_conversation_origin('telegram');tools.begin_user_turn('yes');self.assertEqual(tools.resolve_confirmation('yes')['status'],'blocked')
        tools.set_conversation_origin('local');tools.begin_user_turn('yes');self.assertTrue(tools.resolve_confirmation('yes')['verified'])
        self.assertFalse(tools.resolve_confirmation('yes')['ok']);self.assertEqual(self.sender.send_document.call_count,1)

    def test_no_and_expiry_do_not_send(self):
        tools=self.tools();text='Send '+str(self.target)+' to Telegram'
        tools.begin_user_turn(text);tools.execute_tool('send_report_telegram',dict(path=str(self.target)))
        tools.begin_user_turn('no');self.assertEqual(tools.resolve_confirmation('no')['status'],'cancelled')
        tools.begin_user_turn(text);tools.execute_tool('send_report_telegram',dict(path=str(self.target)))
        tools._tool_state.pending['expires']=0;tools.begin_user_turn('yes');self.assertFalse(tools.resolve_confirmation('yes')['ok'])
        self.sender.send_document.assert_not_called()

    def test_transport_fixed_owner_multipart_limits_and_redaction(self):
        api=telegram.TelegramAPI('123456:FAKE_TEST_TOKEN')
        sender=telegram.PairedDocumentSender(api,7)
        response=Mock(ok=True);response.json.return_value=dict(ok=True,result=dict(chat=dict(id=7,type='private'),message_id=42,document=dict(file_name='report.txt',file_size=len(self.data))))
        with patch.object(telegram.requests,'post',return_value=response) as post:
            self.assertEqual(sender.send_document('report.txt',self.data),42)
        self.assertEqual(post.call_count,1);kwargs=post.call_args.kwargs
        self.assertEqual(kwargs['data'],dict(chat_id=7));self.assertFalse(kwargs['allow_redirects'])
        self.assertEqual(kwargs['files']['document'][1],self.data)
        with patch.object(telegram.requests,'post',side_effect=TimeoutError(api._base)) as post:
            with self.assertRaises(telegram.TelegramError) as caught:sender.send_document('report.txt',self.data)
            self.assertNotIn('FAKE_TEST_TOKEN',str(caught.exception));self.assertEqual(post.call_count,1)

    def test_transport_rejects_wrong_acknowledgement(self):
        api=telegram.TelegramAPI('123456:FAKE_TEST_TOKEN');sender=telegram.PairedDocumentSender(api,7)
        for chat in (dict(id=8,type='private'),dict(id=7,type='group')):
            response=Mock(ok=True);response.json.return_value=dict(ok=True,result=dict(chat=chat,message_id=42,document=dict(file_name='report.txt',file_size=len(self.data))))
            with patch.object(telegram.requests,'post',return_value=response):
                with self.assertRaises(telegram.TelegramError):sender.send_document('report.txt',self.data)

    def test_export_registration_only_after_verified_output(self):
        # The existing exporter is exercised with a bounded synthetic completed report.
        from jarvis_analysis_export import AnalysisExporter
        row=dict(id='a',source_id='m',objective='Study',model='test',partial_source=False,text='A report',status='completed',sources=[])
        exporter=AnalysisExporter(Mock(),[self.root],registry=self.store)
        with patch.object(exporter,'_snapshot',return_value=row):
            target=self.root/'new-report.txt';proposal=exporter.prepare('a',str(target),'local')
            self.assertTrue(exporter.commit(proposal,origin='local')['verified'])
        self.assertEqual(self.store.prepare(str(target),'local')['analysis_id'],'a')
        self.sender.send_document.assert_not_called()

    def test_missing_pairing_returns_safe_blocked_tool_response(self):
        self.factory.side_effect=telegram.TelegramError('fake unavailable credentials')
        result=self.engine.execute('send_report_telegram',dict(path=str(self.target)),origin='local',user_text='Send '+str(self.target)+' to my Telegram')
        self.assertEqual(result['status'],'blocked')
        self.assertNotIn('credentials',str(result))
        self.sender.send_document.assert_not_called()
