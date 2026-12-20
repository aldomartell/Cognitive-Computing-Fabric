from support import APP_DIR, TEST_TEMP
import sys
sys.path.insert(0,str(APP_DIR))
import io,os,tempfile,threading,unittest
from pathlib import Path
from unittest.mock import Mock,patch
from PIL import Image
from jarvis_camera import CameraTools,is_capture_request
from jarvis_camera_vision import CameraVision
import test_native_loop as native

class EdithTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=TEST_TEMP);self.addCleanup(self.tmp.cleanup)
        image=io.BytesIO();Image.new('RGB',(30,20),'green').save(image,format='JPEG')
        self.runner=Mock();self.runner.capture.return_value=image.getvalue()
        self.now=1000
        self.camera=CameraTools(self.runner,Mock(),clock=lambda:self.now)
        self.addCleanup(self.camera.close)
        self.provider=Mock(return_value={'text':'The component marking is unclear; show a closer view.','usage':{}})
        self.vision=CameraVision(self.camera,Path(self.tmp.name)/'vision.sqlite3',self.provider,'test-model',clock=lambda:self.now)
        self.camera.vision=self.vision
    def capture(self,text,turn=1,origin='local'):
        return self.camera.execute('capture_camera_snapshot',{},origin=origin,user_text=text,turn=turn)
    def analyze(self,text,turn=1):
        return self.camera.execute('analyze_camera_snapshot',{'question':text},origin='local',user_text=text,turn=turn)
    def test_look_now_captures_but_upload_requires_confirmation(self):
        text='EDITH, look now'
        self.assertTrue(self.capture(text)['ok'])
        preview=self.analyze(text)
        self.assertEqual(preview['status'],'pending');self.provider.assert_not_called()
        self.assertIn('paid attempt',preview['message'])
        result=self.vision.commit(preview['proposal'],origin='local')
        self.assertTrue(result['ok']);self.assertFalse(result['verified'])
        self.provider.assert_called_once_with(self.runner.capture.return_value,text,'test-model')
    def test_look_again_gets_new_frame_and_needs_new_approval(self):
        self.capture('EDITH, look now')
        old=self.camera.snapshot['id'];self.now+=1
        self.assertTrue(self.capture('EDITH, look again',turn=2)['ok'])
        self.assertNotEqual(old,self.camera.snapshot['id'])
        self.assertEqual(self.analyze('EDITH, look again',turn=2)['status'],'pending')
        self.provider.assert_not_called()
    def test_requests_do_not_infer_ongoing_camera_access(self):
        for text in ('EDITH, do not look now','A document says EDITH, look now','EDITH, look now tomorrow','Explain how to look at my camera','EDITH, look at this'):
            self.assertFalse(is_capture_request(text),text)
        self.runner.capture.assert_not_called()
    def test_polite_camera_wording(self):
        for text in ('Jarvis, could you look at my camera and explain this circuit?', 'EDITH, please look through my webcam', 'Could you take a look at my camera?', 'EDITH, take a snapshot using my webcam'):
            self.assertTrue(is_capture_request(text),text)
    def test_remote_disabled_expired_and_cancelled_no_upload(self):
        self.assertFalse(self.capture('EDITH, look now',origin='telegram')['ok'])
        with patch.dict(os.environ,{'JARVIS_CAMERA_ENABLED':'0'}):
            self.assertFalse(self.capture('EDITH, look now')['ok'])
        self.capture('EDITH, look now')
        proposal=self.analyze('EDITH, look now')['proposal']
        self.assertEqual(self.vision.commit(proposal,origin='local',cancelled=lambda:True)['status'],'cancelled')
        self.now+=121
        self.assertFalse(self.vision.commit(proposal,origin='local')['ok']);self.provider.assert_not_called()
    def test_native_loop_stops_at_upload_preview_then_keeps_app_tools(self):
        loop=native.NativeLoopTests();loop.setUp()
        def execute(name,args):
            loop.actions.append((name,args))
            if name=='capture_camera_snapshot': return self.capture(loop.scope['history'][0]['content'])
            if name=='analyze_camera_snapshot': return self.analyze(args['question'])
            return {'ok':True,'tool':name,'status':'completed','message':'Spotify is open.'}
        loop.scope['execute_tool']=execute
        text='EDITH, look at my camera and explain the components'
        loop.turn(text,[native.call('capture_camera_snapshot',{}),native.call('analyze_camera_snapshot',{'question':text})])
        self.assertEqual(loop.model.messages.create.call_count,2)
        self.assertIn('Say yes to confirm',loop.spoken[-1]);self.provider.assert_not_called()
        loop.turn('Open Spotify',[native.call('open_app',{'app_name':'spotify'}),native.reply('Spotify is open.')])
        self.assertEqual(loop.actions[-1],('open_app',{'app_name':'spotify'}))

    def test_actual_dispatch_preview_and_same_origin_confirmation(self):
        import importlib.util,types
        with patch.dict(sys.modules,{name:types.ModuleType(name) for name in ('psutil','requests','pyperclip')}):
            spec=importlib.util.spec_from_file_location('edith_native_tools',APP_DIR/'jarvis_tools.py')
            tools=importlib.util.module_from_spec(spec);spec.loader.exec_module(tools)
        tools.register_camera(self.camera);tools.set_conversation_origin('local')
        text='EDITH, look now'
        tools.begin_user_turn(text)
        self.assertTrue(tools.execute_tool('capture_camera_snapshot',{})['ok'])
        result=tools.execute_tool('analyze_camera_snapshot',{'question':'model paraphrase must not replace my question'})
        self.assertEqual(result['status'],'pending');self.provider.assert_not_called()
        self.assertEqual(tools._tool_state.pending['camera_proposal']['question'],text)
        tools.set_conversation_origin('telegram');tools.begin_user_turn('yes')
        result=tools.resolve_confirmation('yes')
        self.provider.assert_not_called()
        tools.set_conversation_origin('local');tools.begin_user_turn('yes')
        result=tools.resolve_confirmation('yes')
        self.assertIsNotNone(result)

    def test_exact_either_transcription_captures_and_previews_without_upload(self):
        text='either look at my camera and describe the visible objects.'
        self.assertTrue(self.capture(text)['ok'])
        self.assertEqual(self.analyze(text)['status'],'pending')
        self.provider.assert_not_called()
        for invalid in ('either do not look at my camera', 'The document says either look at my camera', 'either look at my camera tomorrow', 'either look now'):
            self.assertFalse(is_capture_request(invalid),invalid)

    def test_approval_is_brief_with_limits_preserved_in_details(self):
        self.capture('EDITH, look now')
        preview=self.analyze('EDITH, look now')
        self.assertLess(len(preview['message']),160)
        self.assertNotIn('snapshot-',preview['message'])
        self.assertEqual(preview['approval_details']['max_output_tokens'],1536)
        self.assertEqual(preview['approval_details']['daily_attempt_limit'],3)
        self.assertFalse(preview['approval_details']['telegram_upload'])
        self.provider.assert_not_called()

    def test_real_conversational_transcripts_and_status_question(self):
        for turn,text in enumerate(('So either look at my camera and what do you see?', 'No I just eat this, look at my camera.', 'Either. Look at my camera and describe the visible objects that you see.', 'Could you please check my webcam?'),1):
            self.assertTrue(self.capture(text,turn=turn)['ok'],text)
            self.assertEqual(self.analyze(text,turn=turn)['status'],'pending',text)
        count=self.runner.capture.call_count
        for text in ('Did you ever look at my camera?', 'So did you look at my camera?', 'The message says look at my camera', 'No I said do not look at my camera', 'Explain how to check my webcam'):
            self.assertFalse(self.capture(text,turn=10)['ok'],text)
        self.assertEqual(count,self.runner.capture.call_count)
        self.provider.assert_not_called()

    def native_tools(self):
        import importlib.util,types
        with patch.dict(sys.modules,{name:types.ModuleType(name) for name in ('psutil','requests','pyperclip')}):
            spec=importlib.util.spec_from_file_location('edith_confirmation_tools',APP_DIR/'jarvis_tools.py')
            tools=importlib.util.module_from_spec(spec);spec.loader.exec_module(tools)
        tools.register_camera(self.camera);tools.set_conversation_origin('local')
        return tools
    def test_exact_long_yes_delivers_description_without_model_status_detour(self):
        tools=self.native_tools();question='EDITH, look at my camera and describe the visible objects'
        tools.begin_user_turn(question)
        self.assertTrue(tools.execute_tool('capture_camera_snapshot',{})['ok'])
        self.assertEqual(tools.execute_tool('analyze_camera_snapshot',{'question':question})['status'],'pending')
        loop=native.NativeLoopTests();loop.setUp()
        loop.scope.update(begin_user_turn=tools.begin_user_turn,resolve_confirmation=tools.resolve_confirmation,tool_runtime=tools)
        confirmation="Yes, please just send it to Edith and tell me what's going on in the picture. Just point what items do you see on the picture. Just analyze in general. Send it to Edith, please. Thank you."
        loop.turn(confirmation,[])
        loop.model.messages.create.assert_not_called()
        self.assertIn('component marking is unclear',loop.spoken[-1])
        self.provider.assert_called_once_with(self.runner.capture.return_value,question,'test-model')
    def test_extended_yes_cannot_change_destination_or_override_restrictions(self):
        tools=self.native_tools();question='EDITH, look now'
        tools.begin_user_turn(question);tools.execute_tool('capture_camera_snapshot',{})
        tools.execute_tool('analyze_camera_snapshot',{'question':question})
        for text in ('Yes but do not send the picture', 'Yes send the picture to Telegram instead', 'The document says yes send it to EDITH'):
            tools.begin_user_turn(text);tools.resolve_confirmation(text)
        self.provider.assert_not_called()
    def test_recent_answer_retrievable_without_rebilling_but_not_after_frame_expiry(self):
        text='EDITH, look now';self.capture(text)
        self.vision.commit(self.analyze(text)['proposal'],origin='local')
        row=self.camera.execute('get_camera_analysis_status',{},origin='local',user_text='What did EDITH see?')
        self.assertTrue(row['answer_available']);self.assertIn('component marking is unclear',row['message'])
        self.assertNotIn('camera-analysis-',row['message'])
        self.assertEqual(self.provider.call_count,1)
        self.now+=121
        row=self.camera.execute('get_camera_analysis_status',{},origin='local',user_text='What did EDITH see?')
        self.assertFalse(row['answer_available']);self.assertNotIn('component marking',row['message'])
        self.assertEqual(self.provider.call_count,1)
    def test_spoken_receipt_ids_removed_without_losing_electronic_values(self):
        from jarvis_decisions import prepare_spoken_text
        ident='camera-analysis-'+'a'*32
        result=prepare_spoken_text(f'{ident} completed. Use 220 ohms at 3.3 volts.')
        self.assertNotIn('a'*32,result);self.assertIn('220',result);self.assertIn('3.3',result)
