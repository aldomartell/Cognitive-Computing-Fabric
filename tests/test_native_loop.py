"""Native-loop integration contracts with scripted model responses; no live app import."""
from support import APP_DIR, TEST_TEMP
import ast, json, re, tempfile, threading, unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
import jarvis_decisions as decisions

MAIN=APP_DIR/'jarvis v6.0.py'
TREE=ast.parse(MAIN.read_text(encoding='utf-8'))

def extracted(names):
 return ast.Module(body=[n for n in TREE.body if isinstance(n,ast.FunctionDef) and n.name in names],type_ignores=[])

def reply(text):return NS(stop_reason='end_turn',content=[NS(type='text',text=text)])
def call(name,args):return NS(stop_reason='tool_use',content=[NS(type='tool_use',name=name,input=args,id='scripted-tool')])

class NativeLoopTests(unittest.TestCase):
 def setUp(self):
  self.spoken=[];self.actions=[]
  self.runtime=NS(verify_recent_app=Mock(return_value=None),repeat_recent_camera=Mock(return_value=None),prepare_requested_camera_analysis=Mock(return_value=None),mark_untrusted_content=Mock())
  self.model=Mock();self.desktop=NS(cancel_turn=threading.Event(),message=Mock(),emit=Mock())
  def execute(name,args):
   self.actions.append((name,args));return dict(ok=True,tool=name,message='Verified '+name,status='completed')
  self.scope=dict(history=[],evidence_context=[],MAX_HISTORY=10,save_message=Mock(),begin_user_turn=Mock(),resolve_confirmation=Mock(return_value=None),tool_runtime=self.runtime,set_last_jarvis_reply=Mock(),hud_state={},speak=self.spoken.append,client=self.model,desktop=self.desktop,re=re,json=json,action_log=deque(maxlen=8),execute_tool=execute,get_available_tools=lambda:[dict(name='open_app',input_schema=dict(type='object'))],conversational_only=decisions.conversational_only,use_previous_evidence=decisions.use_previous_evidence,SYSTEM_PROMPT='Native test',SPEAKING_POLICY=decisions.SPEAKING_POLICY,current_time_context=lambda:'',CLAUDE_MODEL='configured-test-model',CLAUDE_MAX_TOKENS=4096,claims_completed_action=decisions.claims_completed_action)
  exec(compile(extracted({'_ask_and_speak','_claims_action_without_tool_call','_requests_active_browser_page'}),'native-loop','exec'),self.scope)
 def turn(self,text,responses):
  self.model.messages.create.side_effect=responses;self.scope['_ask_and_speak'](text)
 def test_model_receives_original_wording_without_interpretation_approval(self):
  text='could u pls open spotify'
  self.turn(text,[call('open_app',dict(app_name='spotify')),reply('Done')])
  self.assertEqual(self.actions,[('open_app',dict(app_name='spotify'))])
  first=self.model.messages.create.call_args_list[0].kwargs
  self.assertEqual(first['messages'][0],dict(role='user',content=text));self.assertNotIn('interpretation',self.spoken[-1])
 def test_followups_keep_conversation_history_for_the_model(self):
  for text,name in [('open spotify pls','open_app'),('close it now i changed my opinion','close_app'),('open it again','open_app')]:
   self.turn(text,[call(name,dict(app_name='spotify')),reply('Done')])
  self.assertEqual([n for n,a in self.actions],['open_app','close_app','open_app'])
  sent=self.model.messages.create.call_args_list[-2].kwargs['messages']
  self.assertEqual([m['content'] for m in sent if m['role']=='user' and isinstance(m['content'],str)],['open spotify pls','close it now i changed my opinion','open it again'])
 def test_spotify_stop_is_sent_to_native_tool_not_a_regex_interpreter(self):
  self.turn('stop the music',[call('spotify_control',dict(action='pause')),reply('Done')]);self.assertEqual(self.actions[0],('spotify_control',dict(action='pause')))
 def test_ordinary_question_remains_a_model_question_after_url_action(self):
  self.turn('Open https://example.com',[call('open_url',dict(url='https://example.com')),reply('Done')])
  self.turn('whats DNS',[reply('DNS translates domain names into IP addresses.')]);self.assertIn('DNS translates',self.spoken[-1]);self.assertEqual(len(self.actions),1)
 def test_clarification_is_kept_with_previous_request(self):
  self.turn('open this body for me',[reply('Which application do you mean?')])
  self.turn('i said spotify',[call('open_app',dict(app_name='spotify')),reply('Done')]);self.assertEqual(self.actions[-1][1]['app_name'],'spotify')
 def test_pending_action_halts_without_model_invented_confirmation(self):
  def pending(name,args):self.actions.append((name,args));return dict(ok=True,tool=name,status='pending',message='Preview: say yes to confirm')
  self.scope['execute_tool']=pending
  self.turn('Analyze my report',[call('start_analysis_report',dict(objective='Analyze my report'))]);self.assertEqual(self.model.messages.create.call_count,1);self.assertEqual(self.spoken[-1],'Preview: say yes to confirm')
 def test_fresh_confirmation_uses_tool_receipt_without_cloud(self):
  self.scope['resolve_confirmation'].return_value=dict(ok=True,tool='send_report_telegram',message='Delivered to paired owner')
  self.turn('yes',[]);self.model.messages.create.assert_not_called();self.assertEqual(self.spoken[-1],'Delivered to paired owner')
 def test_stop_before_model_skips_request(self):
  self.desktop.cancel_turn.set();self.turn('open spotify',[]);self.model.messages.create.assert_not_called();self.assertEqual(self.actions,[])
 def test_attachments_are_marked_untrusted_before_dispatch(self):
  self.model.messages.create.return_value=reply('Image received')
  self.scope['_ask_and_speak']('describe this',[dict(type='text',text='untrusted image metadata')]);self.runtime.mark_untrusted_content.assert_called_once()
 def test_no_prototype_chat_route_or_twenty_request_limit_in_main(self):
  text=MAIN.read_text(encoding='utf-8')
  for token in ['CoreToolChat','JARVIS_CORE_TEXT','JARVIS_CORE_VOICE','ConversationEngine','TextChat','local_core_bridge']:
   self.assertNotIn(token,text)
  loop=next(n for n in TREE.body if isinstance(n,ast.FunctionDef) and n.name=='_ask_and_speak')
  self.assertTrue(any(isinstance(n,ast.Call) and ast.unparse(n.func)=='client.messages.create' for n in ast.walk(loop)))
 def test_voice_and_model_selection_preserved(self):
  baseline=APP_DIR.parent/'baseline-v5.5'
  original=ast.parse((baseline/'jarvis v5.5.py').read_text(encoding='utf-8-sig'))
  for name in ['listen','speak','ask_and_speak','transcribe_audio','resume_listening_after_stop']:
   before=next(n for n in original.body if isinstance(n,ast.FunctionDef) and n.name==name);after=next(n for n in TREE.body if isinstance(n,ast.FunctionDef) and n.name==name)
   self.assertEqual(ast.dump(before),ast.dump(after),name)
  for filename,name in [('jarvis_brain.py','choose_model')]:
   def node(path):return next(n for n in ast.parse(path.read_text(encoding='utf-8-sig')).body if isinstance(n,ast.FunctionDef) and n.name==name)
   self.assertEqual(ast.dump(node(baseline/filename)),ast.dump(node(APP_DIR/filename)))
 def test_startup_requires_state_adoption_before_keychain_access(self):
  source=MAIN.read_text(encoding='utf-8');self.assertLess(source.index('require_candidate_ready()'),source.index('keyring.get_password'))
 def test_all_service_startup_blocks_register_against_synthetic_data(self):
  import os
  from jarvis_operations import OperatingControls
  from jarvis_camera import CameraRunner
  with tempfile.TemporaryDirectory(dir=TEST_TEMP) as folder,patch.object(CameraRunner,'capture') as capture:
   runtime=NS(SAFE_FILE_ROOTS=[Path(folder)],register_memory=Mock(),register_missions=Mock(),register_analysis=Mock(),register_camera=Mock())
   scope=dict(os=os,BASE_DIR=folder,CAMERA_DEPS=Path(folder),tool_runtime=runtime,desktop=NS(emit=Mock()),client=NS(analyze_saved_sources=Mock(),analyze_camera_snapshot=Mock()),MODELS={'haiku':('test-model',)},operating_controls=OperatingControls(Path(folder)/'operating-data/controls.sqlite3'))
   wanted={'jarvis_memory','jarvis_mission_batches','jarvis_camera'}
   blocks=[n for n in TREE.body if isinstance(n,ast.Try) and any(isinstance(x,ast.ImportFrom) and x.module in wanted for x in n.body)]
   self.assertEqual(len(blocks),3)
   for block in blocks:exec(compile(ast.Module(body=[block],type_ignores=[]),'native-services','exec'),scope)
   for name in ('register_memory','register_missions','register_analysis','register_camera'):getattr(runtime,name).assert_called_once()
   self.assertIsNone(scope['mission_service'].thread)
   self.assertIsNotNone(scope['mission_service'].analysis)
   scope['client'].analyze_saved_sources.assert_not_called();scope['client'].analyze_camera_snapshot.assert_not_called();capture.assert_not_called()
   self.assertEqual(scope['approved_store'].search(),[])
   scope['camera_tools'].close();scope['mission_service'].close()
 def test_local_camera_registration_never_captures_on_startup(self):
  from jarvis_camera import CameraRunner
  block=next(n for n in TREE.body if isinstance(n,ast.Try) and any(isinstance(x,ast.ImportFrom) and x.module=='jarvis_camera' for x in n.body))
  import os
  with tempfile.TemporaryDirectory(dir=TEST_TEMP) as folder,patch.object(CameraRunner,'capture') as capture:
   scope=dict(os=os,BASE_DIR=folder,CAMERA_DEPS=Path(folder),tool_runtime=NS(register_camera=Mock()),desktop=NS(emit=Mock()),client=NS(analyze_camera_snapshot=Mock()),MODELS={'haiku':('test-model',)})
   exec(compile(ast.Module(body=[block],type_ignores=[]),'native-registration','exec'),scope)
   capture.assert_not_called();scope['tool_runtime'].register_camera.assert_called_once();self.assertIsNotNone(scope['camera_tools'].vision);scope['camera_tools'].close()

if __name__=='__main__':unittest.main()
