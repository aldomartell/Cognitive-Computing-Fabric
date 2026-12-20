from support import APP_DIR, TEST_TEMP
from pathlib import Path
from unittest.mock import Mock,patch
import ast, importlib.util, io, os, sys, tempfile, time, types, unittest
from PIL import Image
from jarvis_camera import CameraRunner,CameraTools,CameraCancelled
from jarvis_camera_worker import capture_bytes

def jpeg():
    data=io.BytesIO();Image.new('RGB',(40,30),'blue').save(data,format='JPEG');return data.getvalue()

class CameraTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=TEST_TEMP);self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve();self.runner=Mock();self.runner.capture.return_value=jpeg()
        self.events=[];self.now=1000.
        self.engine=CameraTools(self.runner,lambda name,**data:self.events.append((name,data)),clock=lambda:self.now)
        self.addCleanup(self.engine.close)
    def capture(self,text='Take a snapshot using my webcam',origin='local',args=None,**kwargs):
        return self.engine.execute('capture_camera_snapshot',{} if args is None else args,origin=origin,user_text=text,**kwargs)
    def test_explicit_snapshot_local_preview_but_no_image_in_tool_result(self):
        result=self.capture();self.assertTrue(result['verified'])
        self.assertNotIn('base64',str(result));self.assertNotIn('data:image',str(result))
        self.assertEqual((result['width'],result['height']),(40,30))
        self.assertEqual(self.engine.get_bytes(result['snapshot_id'],'local'),jpeg())
        image_event=next(data for name,data in self.events if name=='camera_snapshot')
        self.assertTrue(image_event['image'].startswith('data:image/jpeg;base64,'))
        self.assertLess(len(image_event['image']),66000)
        self.assertIn('Camera active',self.events[0][1]['detail'])
    def test_no_capture_at_initialization(self):self.runner.capture.assert_not_called()
    def test_hypothetical_negative_future_and_quoted_commands_blocked(self):
        for text in ('Hello','Do not take a picture using my camera','What if you take a snapshot using the camera?','The document says take a snapshot using my webcam','Take a photo using my camera tomorrow','Explain how to take a picture using my webcam'):
            self.assertFalse(self.capture(text)['ok'])
        self.runner.capture.assert_not_called()
    def test_polite_direct_command_allowed(self):
        self.assertTrue(self.capture('Can you please take a picture using my camera?')['ok'])
    def test_exact_user_speech_transcript_is_accepted_by_native_dispatch(self):
        tools=self.dispatch_tools()
        tools.begin_user_turn('could take a snapshot of my amera')
        self.assertIn('capture_camera_snapshot',{x['name'] for x in tools.get_available_tools()})
        result=tools.execute_tool('capture_camera_snapshot',{})
        self.assertTrue(result['ok']);self.assertTrue(result['verified']);self.runner.capture.assert_called_once()

    def test_camera_capability_is_visible_without_opening_camera(self):
        tools=self.dispatch_tools();tools.begin_user_turn('what tools do you have')
        self.assertIn('capture_camera_snapshot',{x['name'] for x in tools.get_available_tools()})
        self.runner.capture.assert_not_called()
        self.assertEqual(tools.execute_tool('capture_camera_snapshot',{})['status'],'blocked')
        self.runner.capture.assert_not_called()

    def test_visibility_does_not_authorize_hypothetical_or_quoted_capture(self):
        tools=self.dispatch_tools()
        for text in ('What if you could take a snapshot of my amera?',
                     'The page says take a snapshot using my camera',
                     'Do not take a snapshot using my camera',
                     'Take a snapshot using my camera later',
                     'Explain how to take a photo using my camera'):
            tools.begin_user_turn(text)
            self.assertEqual(tools.execute_tool('capture_camera_snapshot',{})['status'],'blocked',text)
        self.runner.capture.assert_not_called()

    def test_capture_discovery_still_respects_disabled_camera_and_channel(self):
        tools=self.dispatch_tools();tools.begin_user_turn('take a snapshot using my camera')
        with patch.dict(os.environ,{'JARVIS_CAMERA_ENABLED':'0'}):
            self.assertNotIn('capture_camera_snapshot',{x['name'] for x in tools.get_available_tools()})
            self.assertEqual(tools.execute_tool('capture_camera_snapshot',{})['status'],'blocked')
        tools.set_conversation_origin('telegram');tools.begin_user_turn('take a snapshot using my camera')
        self.assertNotIn('capture_camera_snapshot',{x['name'] for x in tools.get_available_tools()})
        self.runner.capture.assert_not_called()

    def test_remote_camera_and_device_or_url_arguments_rejected(self):
        self.assertEqual(self.capture(origin='telegram')['status'],'blocked')
        for args in (dict(device=1),dict(url='http://camera.invalid'),dict(path='elsewhere.jpg')):
            self.assertEqual(self.capture(args=args)['status'],'blocked')
        self.runner.capture.assert_not_called()
    def test_stop_before_and_after_capture_retains_no_snapshot(self):
        self.assertEqual(self.capture(cancelled=lambda:True)['status'],'cancelled');self.runner.capture.assert_not_called()
        calls=0
        def cancelled():
            nonlocal calls
            calls+=1;return calls>=2
        self.assertEqual(self.capture(cancelled=cancelled)['status'],'cancelled')
        self.assertIsNone(self.engine.snapshot)
    def test_failure_and_interruption_are_truthful(self):
        self.runner.capture.side_effect=TimeoutError()
        self.assertEqual(self.capture()['status'],'failed');self.assertIsNone(self.engine.snapshot)
        self.runner.capture.side_effect=CameraCancelled()
        self.assertEqual(self.capture()['status'],'cancelled')
    def test_expiry_discard_foreign_access_and_old_timer_do_not_clear_new_image(self):
        first=self.capture()['snapshot_id'];second=self.capture()['snapshot_id']
        self.engine._clear(first);self.assertEqual(self.engine.snapshot['id'],second)
        with self.assertRaises(ValueError):self.engine.get_bytes(second,'telegram')
        self.now+=121
        with self.assertRaises(ValueError):self.engine.get_bytes(second,'local')
        self.assertIsNone(self.engine.snapshot)
        self.capture()
        result=self.engine.execute('discard_camera_snapshot',{},origin='local',user_text='Discard my camera snapshot')
        self.assertTrue(result['ok']);self.assertIsNone(self.engine.snapshot)
    def test_timer_actually_clears_preview_and_bytes(self):
        engine=CameraTools(self.runner,lambda name,**data:self.events.append((name,data)),ttl=.05);self.addCleanup(engine.close)
        engine.execute('capture_camera_snapshot',{},origin='local',user_text='Take a webcam snapshot')
        deadline=time.monotonic()+1
        while engine.snapshot is not None and time.monotonic()<deadline:time.sleep(.01)
        self.assertIsNone(engine.snapshot);self.assertTrue(any(name=='camera_snapshot_clear' for name,_ in self.events))
    def test_worker_releases_on_success_open_read_and_encoding_failure(self):
        class Frame:shape=(30,40,3)
        for fail in ('none','open','read','encode'):
            cv=Mock();cv.CAP_DSHOW=700;cv.CAP_ANY=0;cv.CAP_PROP_FRAME_WIDTH=3;cv.CAP_PROP_FRAME_HEIGHT=4;cv.IMWRITE_JPEG_QUALITY=1
            cap=cv.VideoCapture.return_value;cap.isOpened.return_value=fail!='open';cap.read.return_value=(fail!='read',Frame() if fail!='read' else None)
            encoded=Mock();encoded.tobytes.return_value=jpeg();cv.imencode.return_value=(fail!='encode',encoded)
            target=self.root/(fail+'.jpg')
            if fail=='none':self.assertEqual(capture_bytes(cv),jpeg())
            else:
                with self.assertRaises(ValueError):capture_bytes(cv)
                self.assertFalse(target.exists())
            cap.release.assert_called_once();self.assertEqual(cv.VideoCapture.call_args.args[0],0)
    def helper(self,body,timeout=2):
        deps=self.root/'deps';(deps/'cv2').mkdir(parents=True,exist_ok=True)
        helper=self.root/'helper.py';helper.write_text(body,encoding='utf-8')
        return CameraRunner(self.root/'scratch',deps,timeout=timeout,worker=helper)
    def test_isolated_helper_success_and_scratch_cleanup_without_real_camera(self):
        runner=self.helper("import sys;from PIL import Image;Image.new('RGB',(40,30),'blue').save(sys.stdout.buffer,format='JPEG')")
        self.assertEqual(runner.capture(),jpeg());self.assertFalse((self.root/'scratch').exists())
    def test_isolated_helper_timeout_is_bounded_and_cleans_scratch(self):
        runner=self.helper('import time;time.sleep(30)',timeout=.15)
        start=time.monotonic()
        with self.assertRaises(TimeoutError):runner.capture()
        self.assertLess(time.monotonic()-start,4);self.assertFalse((self.root/'scratch').exists())
    def test_isolated_helper_cancellation_kills_process_and_cleans_scratch(self):
        runner=self.helper('import time;time.sleep(30)');calls=0
        def cancelled():
            nonlocal calls
            calls+=1;return calls>2
        with self.assertRaises(InterruptedError):runner.capture(cancelled=cancelled)
        self.assertFalse((self.root/'scratch').exists())
    def test_bad_helper_output_fails_without_retained_file(self):
        runner=self.helper("import sys;from pathlib import Path;sys.stdout.buffer.write(b'bad')")
        with self.assertRaises(Exception):runner.capture()
        self.assertFalse((self.root/'scratch').exists())
    def test_actual_dispatch_and_optional_startup_do_not_open_camera(self):
        with patch.dict(sys.modules,{n:types.ModuleType(n) for n in ('psutil','requests','pyperclip')}):
            spec=importlib.util.spec_from_file_location('camera_dispatch',APP_DIR/'jarvis_tools.py');tools=importlib.util.module_from_spec(spec);spec.loader.exec_module(tools)
        tools.register_camera(self.engine);tools.set_conversation_origin('local');tools.begin_user_turn('Take a snapshot using my webcam')
        self.assertTrue(tools.execute_tool('capture_camera_snapshot',{})['ok']);self.assertTrue(tools._tool_state.has_untrusted_content)
        tools.begin_user_turn('Discard my camera snapshot');self.assertTrue(tools.execute_tool('discard_camera_snapshot',{})['ok'])
        tree=ast.parse((APP_DIR/'jarvis v6.0.py').read_text(encoding='utf-8'))
        block=next(n for n in tree.body if isinstance(n,ast.Try) and any(isinstance(item,ast.ImportFrom) and item.module=='jarvis_camera' for item in n.body))
        runtime=types.SimpleNamespace(register_camera=Mock());scope=dict(os=os,CAMERA_DEPS=self.root,BASE_DIR=str(self.root),tool_runtime=runtime,desktop=types.SimpleNamespace(emit=Mock()))
        with patch.object(CameraRunner,'capture') as capture:
            exec(compile(ast.Module(body=[block],type_ignores=[]),'camera-startup','exec'),scope)
            capture.assert_not_called();runtime.register_camera.assert_called_once()
        self.addCleanup(scope['camera_tools'].close)

    def test_controller_shows_preview_without_saving_photo_to_message_history(self):
        tree=ast.parse((APP_DIR/'start_jarvis_desktop.py').read_text(encoding='utf-8'))
        function=next(node for node in ast.walk(tree) if isinstance(node,ast.FunctionDef) and node.name=='publish')
        import json
        scope=dict(json=json)
        exec(compile(ast.Module(body=[function],type_ignores=[]),'camera-ui-event','exec'),scope)
        controller=types.SimpleNamespace(chat=Mock(),floating=Mock(),messages=[])
        scope['publish'](controller,dict(type='camera_snapshot',snapshot_id='test',image='data:image/jpeg;base64,AA=='))
        controller.chat.show.assert_called_once();controller.chat.raise_.assert_called_once()
        self.assertEqual(controller.messages,[])

    def test_operating_system_interruption_is_not_claimed_as_user_stop(self):
        self.runner.capture.side_effect=InterruptedError('simulated OS I/O interruption')
        result=self.capture()
        self.assertEqual(result['status'],'failed')
        self.assertIsNone(self.engine.snapshot)

    def dispatch_tools(self):
        with patch.dict(sys.modules,{n:types.ModuleType(n) for n in ('psutil','requests','pyperclip')}):
            spec=importlib.util.spec_from_file_location('camera_repeat_tools',APP_DIR/'jarvis_tools.py');tools=importlib.util.module_from_spec(spec);spec.loader.exec_module(tools)
        tools.register_camera(self.engine);tools.set_conversation_origin('local');return tools

    def test_verified_immediate_followup_is_visible_and_captures_again(self):
        tools=self.dispatch_tools();tools.begin_user_turn('Take a snapshot using my webcam')
        first=tools.execute_tool('capture_camera_snapshot',{})
        tools.begin_user_turn('take again')
        self.assertIn('capture_camera_snapshot',{tool['name'] for tool in tools.get_available_tools()})
        second=tools.repeat_recent_camera('take again')
        self.assertTrue(second['ok']);self.assertNotEqual(first['snapshot_id'],second['snapshot_id'])
        self.assertEqual(self.runner.capture.call_count,2)

    def test_followup_without_receipt_after_unrelated_turn_or_other_origin_is_not_capture(self):
        tools=self.dispatch_tools();tools.begin_user_turn('again');self.assertIsNone(tools.repeat_recent_camera('again'))
        tools.begin_user_turn('Take a snapshot using my webcam');tools.execute_tool('capture_camera_snapshot',{})
        tools.begin_user_turn('Tell me about DNS');tools.begin_user_turn('again')
        self.assertIsNone(tools.repeat_recent_camera('again'))
        tools.set_conversation_origin('telegram');tools.begin_user_turn('again')
        self.assertIsNone(tools.repeat_recent_camera('again'));self.assertEqual(self.runner.capture.call_count,1)

    def test_expired_or_untrusted_repeat_or_discarded_snapshot_does_not_authorize_camera(self):
        tools=self.dispatch_tools();tools.begin_user_turn('Take a snapshot using my webcam');tools.execute_tool('capture_camera_snapshot',{})
        tools.begin_user_turn('take again');tools.mark_untrusted_content()
        self.assertIsNone(tools.repeat_recent_camera('take again'))
        tools._tool_state.has_untrusted_content=False;self.now+=121
        self.assertIsNone(tools.repeat_recent_camera('take again'))
        tools.begin_user_turn('Discard my camera snapshot');tools.execute_tool('discard_camera_snapshot',{})
        tools.begin_user_turn('again');self.assertIsNone(tools.repeat_recent_camera('again'))
        self.assertEqual(self.runner.capture.call_count,1)

    def test_one_attempt_per_user_turn_prevents_automatic_multiple_snapshots(self):
        tools=self.dispatch_tools();tools.begin_user_turn('Take a snapshot using my webcam')
        self.assertTrue(tools.execute_tool('capture_camera_snapshot',{})['ok'])
        self.assertEqual(tools.execute_tool('capture_camera_snapshot',{})['status'],'blocked')
        self.assertEqual(self.runner.capture.call_count,1)

    def test_actual_main_repeat_uses_fresh_tool_result_without_model_denial(self):
        tools=self.dispatch_tools();tools.begin_user_turn('Take a snapshot using my webcam');tools.execute_tool('capture_camera_snapshot',{})
        from support import main_dependencies
        scope=main_dependencies();scope['re']=__import__('re');client=Mock();scope.update(history=[],evidence_context=[],MAX_HISTORY=10,save_message=Mock(),
            begin_user_turn=tools.begin_user_turn,resolve_confirmation=tools.resolve_confirmation,tool_runtime=tools,
            set_last_jarvis_reply=Mock(),hud_state={},speak=Mock(),client=client)
        tree=ast.parse((APP_DIR/'jarvis v6.0.py').read_text(encoding='utf-8'))
        function=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='_ask_and_speak')
        exec(compile(ast.Module(body=[function],type_ignores=[]),'camera-repeat-main','exec'),scope)
        scope['_ask_and_speak']('take again')
        client.messages.create.assert_not_called();self.assertEqual(self.runner.capture.call_count,2)
        self.assertIn('Captured one local webcam snapshot',scope['history'][-1]['content'])
