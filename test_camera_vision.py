from support import APP_DIR, TEST_TEMP
from pathlib import Path
from unittest.mock import Mock,patch
import base64, importlib.util, io, json, os, sqlite3, subprocess, sys, tempfile, types, unittest
from PIL import Image
from jarvis_camera import CameraTools
from jarvis_camera_vision import CameraVision
from jarvis_brain import Brain

class CameraVisionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=TEST_TEMP);self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve();output=io.BytesIO();Image.new('RGB',(30,20),'blue').save(output,format='JPEG');self.data=output.getvalue()
        self.runner=Mock();self.runner.capture.return_value=self.data
        self.now=1000.;self.camera=CameraTools(self.runner,Mock(),clock=lambda:self.now);self.addCleanup(self.camera.close)
        self.camera.execute('capture_camera_snapshot',{},origin='local',user_text='Take a snapshot using my webcam',turn=1)
        self.provider=Mock(return_value=dict(text='The labels are too small to read; please bring the board closer.',usage=dict(input_tokens=20,output_tokens=10)))
        self.vision=CameraVision(self.camera,self.root/'vision.db',self.provider,'test-model',clock=lambda:self.now);self.camera.vision=self.vision
        self.question='Analyze my camera snapshot and describe what you can see'
    def prepare(self):
        return self.camera.execute('analyze_camera_snapshot',dict(question=self.question),origin='local',user_text=self.question,turn=2)
    def test_preview_never_uploads_and_discloses_target_limits_without_bytes(self):
        row=self.prepare();self.assertEqual(row['status'],'pending');self.assertIn('paid',row['message']);self.assertIn('Claude',row['message'])
        self.assertNotIn('base64',str(row));self.assertEqual(self.camera.snapshot['id'],row['approval_details']['snapshot_id']);self.provider.assert_not_called()
    def test_confirm_uses_exact_bytes_and_returns_answer_without_factual_verification_claim(self):
        row=self.vision.commit(self.prepare()['proposal'],origin='local')
        self.assertTrue(row['ok']);self.assertFalse(row['verified']);self.assertIn('closer',row['message'])
        self.provider.assert_called_once_with(self.data,self.question,'test-model')
        self.assertEqual(self.vision.get(None,'local')['status'],'completed')
    def test_expired_replaced_or_discarded_image_refuses_upload(self):
        proposal=self.prepare()['proposal'];self.now+=121
        self.assertFalse(self.vision.commit(proposal,origin='local')['ok']);self.provider.assert_not_called()
        self.camera.execute('capture_camera_snapshot',{},origin='local',user_text='Take a snapshot using my webcam',turn=3)
        proposal=self.prepare()['proposal'];self.camera.execute('capture_camera_snapshot',{},origin='local',user_text='Take a snapshot using my webcam',turn=4)
        self.assertFalse(self.vision.commit(proposal,origin='local')['ok'])
        proposal=self.prepare()['proposal'];self.camera.close()
        self.assertFalse(self.vision.commit(proposal,origin='local')['ok']);self.provider.assert_not_called()
    def test_disable_or_wrong_origin_before_confirmation_blocks(self):
        proposal=self.prepare()['proposal']
        with patch.dict(os.environ,{'JARVIS_CAMERA_ENABLED':'0'}):self.assertFalse(self.vision.commit(proposal,origin='local')['ok'])
        self.assertFalse(self.vision.commit(proposal,origin='telegram')['ok'])
        self.assertEqual(self.camera.execute('analyze_camera_snapshot',dict(question=self.question),origin='telegram',user_text=self.question)['status'],'blocked')
        self.provider.assert_not_called()
    def test_no_invented_question_or_implicit_visual_upload(self):
        for text in ('Hello','Analyze something else','Do not analyze my camera snapshot'):
            self.assertEqual(self.camera.execute('analyze_camera_snapshot',dict(question=self.question),origin='local',user_text=text)['status'],'blocked')
        self.provider.assert_not_called()
    def test_stop_before_upload_and_during_provider(self):
        proposal=self.prepare()['proposal'];self.assertEqual(self.vision.commit(proposal,origin='local',cancelled=lambda:True)['status'],'cancelled');self.provider.assert_not_called()
        stopped=False
        def provider(*args):
            nonlocal stopped
            stopped=True;return dict(text='Late result',usage={})
        self.provider.side_effect=provider
        row=self.vision.commit(proposal,origin='local',cancelled=lambda:stopped)
        self.assertEqual(row['status'],'cancelled');self.assertNotIn('Late result',row['message'])
    def test_uncertain_attempt_is_never_retried_across_reopen(self):
        proposal=self.prepare()['proposal'];self.provider.side_effect=TimeoutError('fake private URL')
        row=self.vision.commit(proposal,origin='local');self.assertEqual(row['status'],'unknown');self.assertNotIn('private URL',str(row))
        reopened=CameraVision(self.camera,self.vision.path,self.provider,'test-model',clock=lambda:self.now)
        self.assertFalse(reopened.commit(proposal,origin='local')['ok']);self.assertEqual(self.provider.call_count,1)
    def test_daily_call_cap(self):
        proposal=self.prepare()['proposal']
        for number in range(4):
            proposal=dict(proposal,question=f'Question {number}')
            result=self.vision.commit(proposal,origin='local')
            self.assertEqual(result['ok'],number<3)
        self.assertEqual(self.provider.call_count,3)
    def test_ledger_has_no_image_question_or_answer_payload(self):
        self.vision.commit(self.prepare()['proposal'],origin='local')
        with self.vision._db() as db:
            values=str([tuple(row) for row in db.execute('SELECT * FROM calls')])
        self.assertNotIn(self.question,values);self.assertNotIn('bring the board',values);self.assertNotIn(base64.b64encode(self.data).decode(),values)
    def test_crash_reservation_cannot_be_replayed(self):
        proposal=self.prepare()['proposal'];self.provider.side_effect=SystemExit(23)
        with self.assertRaises(SystemExit):self.vision.commit(proposal,origin='local')
        self.now+=91;self.assertEqual(self.vision.get(None,'local')['status'],'unknown')
        self.provider.side_effect=None
        self.assertFalse(self.vision.commit(proposal,origin='local')['ok']);self.assertEqual(self.provider.call_count,1)
    def test_provider_empty_or_truncated_output_is_not_success(self):
        self.provider.return_value=dict(text='',usage={})
        self.assertEqual(self.vision.commit(self.prepare()['proposal'],origin='local')['status'],'incomplete')
    def tools(self):
        with patch.dict(sys.modules,{n:types.ModuleType(n) for n in ('psutil','requests','pyperclip')}):
            spec=importlib.util.spec_from_file_location('vision_dispatch',APP_DIR/'jarvis_tools.py');tools=importlib.util.module_from_spec(spec);spec.loader.exec_module(tools)
        tools.register_camera(self.camera);tools.set_conversation_origin('local');return tools
    def test_shared_executor_needs_fresh_same_origin_yes_and_one_use(self):
        tools=self.tools();tools.begin_user_turn(self.question);tools.mark_untrusted_content()
        result=tools.execute_tool('analyze_camera_snapshot',dict(question=self.question));self.assertEqual(result['status'],'pending');self.assertNotIn('proposal',result)
        self.assertEqual(tools.resolve_confirmation('yes')['status'],'blocked');self.provider.assert_not_called()
        tools.set_conversation_origin('telegram');tools.begin_user_turn('yes');self.assertEqual(tools.resolve_confirmation('yes')['status'],'blocked')
        tools.set_conversation_origin('local');tools.begin_user_turn('yes');self.assertTrue(tools.resolve_confirmation('yes')['ok'])
        self.assertFalse(tools.resolve_confirmation('yes')['ok']);self.assertEqual(self.provider.call_count,1)
    def test_no_expiry_or_permission_revocation_does_not_upload(self):
        tools=self.tools();tools.begin_user_turn(self.question);tools.execute_tool('analyze_camera_snapshot',dict(question=self.question))
        tools.begin_user_turn('no');self.assertEqual(tools.resolve_confirmation('no')['status'],'cancelled')
        tools.begin_user_turn(self.question);tools.execute_tool('analyze_camera_snapshot',dict(question=self.question));tools._tool_state.pending['expires']=0
        tools.begin_user_turn('yes');self.assertFalse(tools.resolve_confirmation('yes')['ok']);self.provider.assert_not_called()
    def test_brain_adapter_exact_jpeg_no_tools_retry_or_measured_safety_claim(self):
        raw=Mock();raw.with_options.return_value=raw
        raw.messages.create.return_value=types.SimpleNamespace(stop_reason='end_turn',content=[types.SimpleNamespace(type='text',text='Please bring the label closer.')],usage=types.SimpleNamespace(input_tokens=20,output_tokens=10))
        brain=Brain(raw,self.root,Mock());row=brain.analyze_camera_snapshot(self.data,self.question,'test-model')
        raw.with_options.assert_called_once_with(max_retries=0,timeout=30.0)
        kwargs=raw.messages.create.call_args.kwargs;self.assertEqual(kwargs['max_tokens'],1536);self.assertNotIn('tools',kwargs)
        image=kwargs['messages'][0]['content'][0]['source'];self.assertEqual(image['media_type'],'image/jpeg');self.assertEqual(base64.b64decode(image['data']),self.data)
        self.assertIn('hidden wiring',kwargs['system']);self.assertTrue(row['usage']['ledger_recorded'])
        raw.messages.create.return_value.stop_reason='max_tokens'
        with self.assertRaises(ValueError):brain.analyze_camera_snapshot(self.data,self.question,'test-model')

    def test_immediate_visual_followup_prepares_but_intervening_turn_does_not(self):
        question='What can you see?'
        row=self.camera.execute('analyze_camera_snapshot',dict(question=question),origin='local',user_text=question,turn=2)
        self.assertEqual(row['status'],'pending');self.provider.assert_not_called()
        row=self.camera.execute('analyze_camera_snapshot',dict(question=question),origin='local',user_text=question,turn=3)
        self.assertEqual(row['status'],'blocked');self.provider.assert_not_called()

    def test_normal_if_question_is_not_treated_as_forbidden_camera_capture(self):
        question='Analyze my camera snapshot and tell me if you can read the labels'
        row=self.camera.execute('analyze_camera_snapshot',dict(question=question),origin='local',user_text=question,turn=2)
        self.assertEqual(row['status'],'pending');self.provider.assert_not_called()

    def test_safe_diagnostics_show_status_without_exception_body_or_image(self):
        class Rejected(Exception):status_code=400;request_id='req_safe_request123'
        self.provider.side_effect=Rejected('secret API token and private image bytes')
        result=self.vision.commit(self.prepare()['proposal'],origin='local')
        self.assertEqual(result['status'],'rejected');self.assertEqual(result['diagnostic']['http_status'],400)
        self.assertNotIn('secret API token',str(result));self.assertEqual(self.vision.get(None,'local')['diagnostic']['request_id'],'req_safe_request123')

    def test_sdk_thinking_metadata_is_ignored_but_not_published(self):
        raw=Mock();raw.with_options.return_value=raw
        raw.messages.create.return_value=types.SimpleNamespace(stop_reason='end_turn',content=[types.SimpleNamespace(type='thinking',thinking='private hidden reasoning'),types.SimpleNamespace(type='text',text='A blue object is visible.')],usage=types.SimpleNamespace(input_tokens=20,output_tokens=10))
        brain=Brain(raw,self.root,Mock());result=brain.analyze_camera_snapshot(self.data,self.question,'test-model')
        self.assertEqual(result['text'],'A blue object is visible.');self.assertNotIn('hidden reasoning',str(result))

    def test_known_incomplete_response_is_distinct_from_uncertain_network_call(self):
        from jarvis_camera_vision import CameraAnalysisResponseError
        self.provider.side_effect=CameraAnalysisResponseError('max_tokens')
        proposal=self.prepare()['proposal'];result=self.vision.commit(proposal,origin='local')
        self.assertEqual(result['status'],'incomplete');self.assertIn('max_tokens',result['message'])
        self.assertEqual(self.vision.get(None,'local')['status'],'incomplete')
        self.assertFalse(self.vision.commit(proposal,origin='local')['ok']);self.assertEqual(self.provider.call_count,1)

    def main_scope(self,tools):
        import ast
        from support import main_dependencies
        scope=main_dependencies();scope['re']=__import__('re');client=Mock();scope.update(history=[],evidence_context=[],MAX_HISTORY=10,save_message=Mock(),begin_user_turn=tools.begin_user_turn,resolve_confirmation=tools.resolve_confirmation,tool_runtime=tools,set_last_jarvis_reply=Mock(),hud_state={},speak=Mock(),client=client)
        tree=ast.parse((APP_DIR/'jarvis v6.0.py').read_text(encoding='utf-8'))
        function=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='_ask_and_speak')
        exec(compile(ast.Module(body=[function],type_ignores=[]),'vision-request-routing','exec'),scope)
        return scope,client

    def test_explicit_new_analysis_cannot_get_stuck_on_old_unknown_receipt(self):
        self.provider.side_effect=TimeoutError();self.vision.commit(self.prepare()['proposal'],origin='local');self.provider.reset_mock();self.provider.side_effect=None
        tools=self.tools();scope,client=self.main_scope(tools)
        scope['_ask_and_speak']('Analyze my camera snapshot and briefly list the main visible objects')
        self.assertIn('Send this camera snapshot to Claude',scope['history'][-1]['content'])
        self.assertEqual(tools._tool_state.pending['name'],'analyze_camera_snapshot')
        client.messages.create.assert_not_called();self.provider.assert_not_called()

    def test_missing_snapshot_direct_request_asks_for_fresh_frame_not_old_status(self):
        self.camera.close();tools=self.tools();scope,client=self.main_scope(tools)
        scope['_ask_and_speak']('Analyze my camera snapshot and briefly list the main visible objects')
        self.assertIn('fresh local snapshot',scope['history'][-1]['content'])
        self.assertNotIn(' is unknown',scope['history'][-1]['content']);client.messages.create.assert_not_called();self.provider.assert_not_called()

    def test_status_question_is_not_routed_to_new_upload_preview(self):
        tools=self.tools();tools.begin_user_turn('What is my camera analysis status?')
        self.assertIsNone(tools.prepare_requested_camera_analysis('What is my camera analysis status?'))
        self.assertIsNone(tools._tool_state.pending);self.provider.assert_not_called()

    def test_missing_expired_and_disabled_messages_explain_exact_next_step(self):
        self.camera.close()
        result=self.prepare()
        self.assertEqual(result['reason'],'no_fresh_snapshot');self.assertIn('Restarting',result['message']);self.assertIn('First say: Take a snapshot using my webcam',result['message'])
        with patch.dict(os.environ,{'JARVIS_CAMERA_ENABLED':'0'}):
            result=self.prepare();self.assertEqual(result['reason'],'camera_disabled')
        self.provider.assert_not_called()
