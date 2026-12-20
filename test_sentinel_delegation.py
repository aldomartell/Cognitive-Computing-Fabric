"""Specialist delegation regressions using scripted model responses and local fixtures."""
from support import APP_DIR
import ast
import importlib.util
import json
import re
import sys
import types
import unittest
from unittest.mock import Mock, patch
import test_native_loop as native

TREE = ast.parse((APP_DIR/'jarvis v6.0.py').read_text(encoding='utf-8'))
HELPERS = [node for node in TREE.body if isinstance(node,ast.FunctionDef) and node.name in {'review_with_sentinel','consult_sentinel','observe_sentinel_network'}]

class SentinelDelegationTests(unittest.TestCase):
    def setUp(self):
        self.loop = native.NativeLoopTests()
        self.loop.setUp()
        self.scope = self.loop.scope
        self.scope.update(_sentinel_context={},_sentinel_capture_pending=None)
        exec(compile(ast.Module(body=HELPERS,type_ignores=[]),'sentinel-helpers','exec'),self.scope)

    def test_existing_specialist_context_does_not_intercept_other_requests(self):
        self.scope['_sentinel_context']['desktop'] = [{'role':'user','content':'Review traffic'}]
        for text in ('Pause Spotify','Open Chrome','What is my schedule tomorrow?','Could Spotify explain the traffic?','Sentinel, play music'):
            self.assertIsNone(self.scope['review_with_sentinel'](text,None),text)
        self.loop.model.messages.create.assert_not_called()

    def test_network_sample_spotify_action_and_return_to_specialist_share_main_loop(self):
        self.scope['consult_sentinel'] = Mock(wraps=self.scope['consult_sentinel'])
        normal_execute = self.scope['execute_tool']
        def execute(name,args):
            if name == 'observe_network_traffic':
                self.loop.actions.append((name,args))
                return self.scope['observe_sentinel_network']()
            if name == 'consult_sentinel':
                self.loop.actions.append((name,args))
                return dict(ok=True,status='reported',tool=name,message=self.scope['consult_sentinel'](args['question']))
            return normal_execute(name,args)
        self.scope['execute_tool'] = execute
        with patch('sentinel_capture.observe_network',return_value='Ethernet: 125 bytes sent, 500 received.'):
            self.loop.turn('Analyze my network traffic',[native.call('observe_network_traffic',{}),native.reply('Ethernet: 125 bytes sent, 500 received.')])
        self.assertIn('500 received',self.scope['history'][-1]['content'])
        self.loop.turn('Could Spotify explain that traffic?',[
            native.call('consult_sentinel',{'question':'Could Spotify explain the last sample?'}),
            native.reply('The counters cannot attribute the measured bytes to an application.'),
            native.reply('The sample cannot attribute the measured bytes to Spotify.'),
        ])
        self.loop.turn('Pause Spotify',[
            native.call('spotify_control',{'action':'pause'}),native.reply('Done'),
        ])
        self.assertEqual(self.scope['consult_sentinel'].call_count,1)
        self.loop.turn('Continue the network explanation',[
            native.call('consult_sentinel',{'question':'Explain the earlier traffic sample.'}),
            native.reply('The measured sample had 500 received bytes.'),
            native.reply('The sample had 500 received bytes.'),
        ])
        self.assertEqual([name for name,args in self.loop.actions],['observe_network_traffic','consult_sentinel','spotify_control','consult_sentinel'])
        self.assertEqual(self.scope['consult_sentinel'].call_count,2)
        messages=self.loop.model.messages.create.call_args_list[-2].kwargs['messages']
        self.assertIn('500 received',json.dumps(messages))
        self.assertNotIn('tools',self.loop.model.messages.create.call_args_list[-2].kwargs)

    def test_specialist_memory_is_isolated_between_desktop_and_telegram(self):
        self.scope['_sentinel_context']['desktop']=[{'role':'user','content':'private desktop sample'}]
        self.scope['_reply_bridge']=object()
        self.loop.model.messages.create.return_value=native.reply('Telegram review')
        self.scope['consult_sentinel']('Review this Telegram summary')
        sent=self.loop.model.messages.create.call_args.kwargs['messages']
        self.assertNotIn('private desktop sample',json.dumps(sent))
        self.assertIn('desktop',self.scope['_sentinel_context'])

    def test_native_tool_registry_exposes_and_dispatches_specialist(self):
        with patch.dict(sys.modules,{name:types.ModuleType(name) for name in ('psutil','requests','pyperclip')}):
            spec=importlib.util.spec_from_file_location('sentinel_native_tools',APP_DIR/'jarvis_tools.py')
            tools=importlib.util.module_from_spec(spec)
            spec.loader.exec_module(tools)
        callback=Mock(return_value='Only the adapter counters were measured.')
        tools.register_sentinel(callback)
        tools.begin_user_turn('Could Spotify explain the traffic?')
        self.assertIn('consult_sentinel',{schema['name'] for schema in tools.get_available_tools()})
        result=tools.execute_tool('consult_sentinel',{'question':'Explain the last network sample'})
        self.assertEqual(result['status'],'reported')
        callback.assert_called_once()
        self.assertTrue(tools._tool_state.has_untrusted_content)

    def test_observation_tool_collects_once_per_turn_and_can_refresh_next_turn(self):
        with patch.dict(sys.modules,{name:types.ModuleType(name) for name in ('psutil','requests','pyperclip')}):
            spec=importlib.util.spec_from_file_location('sentinel_observation_tools',APP_DIR/'jarvis_tools.py')
            tools=importlib.util.module_from_spec(spec)
            spec.loader.exec_module(tools)
        observer=Mock(return_value=dict(tool='observe_network_traffic',ok=True,status='reported',message='Measured sample'))
        tools.register_sentinel(Mock(),observer)
        tools.begin_user_turn('Can you analyze my network traffic?')
        self.assertIn('observe_network_traffic',{tool['name'] for tool in tools.get_available_tools()})
        self.assertTrue(tools.execute_tool('observe_network_traffic',{})['ok'])
        self.assertTrue(tools.execute_tool('observe_network_traffic',{})['ok'])
        observer.assert_called_once()
        tools.begin_user_turn('Check my network traffic again')
        tools.execute_tool('observe_network_traffic',{})
        self.assertEqual(observer.call_count,2)
        tools.set_conversation_origin('telegram')
        tools.begin_user_turn('Analyze my traffic')
        self.assertEqual(tools.execute_tool('observe_network_traffic',{})['status'],'blocked')
        self.assertEqual(observer.call_count,2)

    def test_observation_populates_specialist_context_with_timestamp_and_measured_data(self):
        with patch('sentinel_capture.observe_network',return_value='Ethernet: 20 bytes sent, 40 received.') as observer:
            result=self.scope['observe_sentinel_network']()
        self.assertTrue(result['ok'])
        self.assertIn('observed_at',result)
        self.assertIn('40 received',json.dumps(self.scope['_sentinel_context']['desktop']))
        observer.assert_called_once()
        self.loop.model.messages.create.assert_not_called()

    def test_go_back_to_jarvis_clears_specialist_context(self):
        self.scope['_sentinel_context']['desktop']=[]
        self.assertEqual(self.scope['review_with_sentinel']('Go back to JARVIS',None),'Back to JARVIS.')
        self.assertNotIn('desktop',self.scope['_sentinel_context'])


    def test_telegram_history_command_explains_actual_boundary(self):
        self.scope['_reply_bridge']=object()
        result=self.scope['review_with_sentinel']('Could you please enable Sentinel history?',None)
        self.assertIn('require desktop chat',result)
        self.loop.model.messages.create.assert_not_called()

    def test_local_history_command_runs_through_native_loop(self):
        import tempfile
        from support import TEST_TEMP
        with tempfile.TemporaryDirectory(dir=TEST_TEMP) as folder:
            self.scope['BASE_DIR']=folder
            self.scope['os']=__import__('os')
            self.loop.turn('Could you please enable Sentinel history?',[])
            self.assertIn('history enabled',self.scope['history'][-1]['content'])
            self.loop.model.messages.create.assert_not_called()
