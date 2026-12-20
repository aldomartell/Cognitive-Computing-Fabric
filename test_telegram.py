from support import APP_DIR, TEST_TEMP, main_dependencies
import ast
import importlib.util
import json
import queue
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(APP_DIR.resolve()))
for module in ('keyring', 'psutil', 'pyperclip', 'requests'):
    try:
        __import__(module)
    except ImportError:
        sys.modules[module] = types.ModuleType(module)
        if module == 'requests':
            sys.modules[module].post = Mock()
            sys.modules[module].get = Mock()
import jarvis_telegram as telegram
import jarvis_tools as tools


class TelegramTests(unittest.TestCase):
    def test_manual_model_is_one_queued_request(self):
        self.bridge.handle(self.msg('/model opus'))
        self.bridge.handle(self.msg('Hello'))
        self.bridge.handle(self.msg('What time is it?'))
        self.assertEqual(self.desktop.commands.get_nowait()['model'], 'opus')
        self.assertEqual(self.desktop.commands.get_nowait()['model'], 'auto')

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=TEST_TEMP)
        self.api = Mock()
        self.api.fingerprint = 'test-bot-fingerprint'
        self.desktop = types.SimpleNamespace(commands=queue.Queue(maxsize=8),
                         shutdown=threading.Event(), cancel_turn=threading.Event())
        self.bridge = telegram.TelegramBridge(self.api, 77, self.temp.name, self.desktop)
        tools._tool_state.pending = None
        tools._tool_state.file_pending = None
        tools.set_conversation_origin('local')

    def tearDown(self):
        while not self.desktop.commands.empty():
            cmd = self.desktop.commands.get()
            if cmd.get('temporary_directory'):
                cmd['temporary_directory'].cleanup()
        self.temp.cleanup()
        tools._tool_state.pending = None
        tools.set_conversation_origin('local')

    def msg(self, text='hello', **extra):
        return {'update_id': 1, 'message': {'date': int(time.time()),
            'from': {'id': 77}, 'chat': {'type': 'private', 'id': 77}, 'text': text, **extra}}

    def test_owner_and_private_chat_both_required(self):
        for change in ({'from': {'id': 88}}, {'chat': {'id': 77, 'type': 'group'}},
                       {'chat': {'id': 88, 'type': 'private'}}):
            self.bridge.handle(self.msg(**change))
        self.assertTrue(self.desktop.commands.empty())
        self.api.send.assert_not_called()

    def test_recent_backlog_from_before_start_cannot_act(self):
        self.bridge.started_at = int(time.time())
        self.bridge.handle(self.msg('open spotify',date=self.bridge.started_at-1))
        self.assertTrue(self.desktop.commands.empty())
        self.api.download.assert_not_called()

    def test_old_messages_are_not_queued(self):
        self.bridge.handle(self.msg(date=int(time.time()) - 200))
        self.assertTrue(self.desktop.commands.empty())
        self.assertIn('too late', self.api.send.call_args.args[1])

    def test_owner_text_queued_with_origin_and_lifetime(self):
        self.bridge.handle(self.msg('calendar today'))
        cmd = self.desktop.commands.get_nowait()
        self.assertEqual(cmd['origin'], 'telegram')
        self.assertTrue(self.bridge.valid(cmd))
        cmd['received_at'] -= 200
        self.assertFalse(self.bridge.valid(cmd))

    def test_voice_note_limits_and_path(self):
        self.bridge.handle(self.msg('', voice={'duration': 61, 'file_id': 'v'}))
        self.api.download.assert_not_called()
        self.bridge.handle(self.msg('', voice={'duration': 3, 'file_id': 'v'}))
        cmd = self.desktop.commands.get_nowait()
        self.assertTrue(cmd['voice_path'].endswith('.ogg'))
        cmd['temporary_directory'].cleanup()

    def test_unsafe_document_and_size_rejected_before_download(self):
        self.bridge.handle(self.msg('', document={'file_name': '../run.exe', 'file_id': 'a'}))
        self.bridge.handle(self.msg('', document={'file_name': 'a.pdf', 'file_id': 'b',
                                                  'file_size': telegram.MAX_BYTES + 1}))
        self.api.download.assert_not_called()
        self.assertTrue(self.desktop.commands.empty())

    def test_photo_paths_are_generated_not_from_sender(self):
        self.bridge.handle(self.msg('', photo=[{'file_id': 'photo'}]))
        cmd = self.desktop.commands.get_nowait()
        self.assertEqual(Path(cmd['attachments'][0]).name, 'attachment.jpg')
        cmd['temporary_directory'].cleanup()

    def test_stop_discards_remote_queue_without_stopping_local(self):
        self.bridge.handle(self.msg())
        cmd = self.desktop.commands.get_nowait()
        self.bridge.handle(self.msg('/stop'))
        self.assertFalse(self.bridge.valid(cmd))
        self.assertFalse(self.desktop.cancel_turn.is_set())
        self.bridge.active = True
        self.bridge.handle(self.msg('/stop'))
        self.assertTrue(self.desktop.cancel_turn.is_set())

    def test_cursor_persisted_and_duplicate_not_dispatched(self):
        update = self.msg()
        calls = 0
        def api(method, **kwargs):
            nonlocal calls
            if method == 'getWebhookInfo':
                return {}
            calls += 1
            if calls >= 2:
                self.desktop.shutdown.set()
            return [update]
        self.api.call.side_effect = api
        with patch.object(self.bridge, '_claim'):
            self.bridge.run()
        self.assertEqual(self.desktop.commands.qsize(), 1)
        self.assertEqual(json.loads(self.bridge.cursor.read_text())['offset'], 2)

    def test_transport_exception_does_not_reveal_token(self):
        api = telegram.TelegramAPI('123:FAKE_TEST_TOKEN')
        with patch.object(telegram.requests, 'post', side_effect=RuntimeError(api._base)):
            with self.assertRaises(telegram.TelegramError) as caught:
                api.call('getMe')
        self.assertNotIn('FAKE_TEST_TOKEN', str(caught.exception))

    def test_new_bot_does_not_reuse_old_cursor(self):
        self.bridge.cursor.write_text(json.dumps({'owner': 77, 'bot': 'old-bot', 'offset': 999}))
        def api(method, **kwargs):
            if method == 'getWebhookInfo':
                return {}
            self.assertIsNone(kwargs['offset'])
            self.desktop.shutdown.set()
            return []
        self.api.call.side_effect = api
        with patch.object(self.bridge, '_claim'):
            self.bridge.run()

    def test_download_rejects_traversal_and_excess_bytes(self):
        api = telegram.TelegramAPI('123:FAKE_TEST_TOKEN')
        with patch.object(api, 'call', return_value={'file_path': '../secret'}):
            with self.assertRaises(telegram.TelegramError):
                api.download('file', Path(self.temp.name) / 'a.txt')
        response = Mock()
        response.status_code = 200
        response.iter_content.return_value = [b'abcd']
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        with patch.object(api, 'call', return_value={'file_path': 'documents/file.txt'}), \
             patch.object(telegram.requests, 'get', return_value=response), \
             patch.object(telegram, 'MAX_BYTES', 3):
            with self.assertRaises(telegram.TelegramError):
                api.download('file', Path(self.temp.name) / 'a.txt')

    def test_only_matching_private_pairing_saves_owner(self):
        import setup_telegram
        api = Mock()
        updates = [self.msg('/pair fixed', chat={'id': 77, 'type': 'group'}), self.msg('/pair fixed')]
        updates[1]['update_id'] = 2
        def call(method, **kwargs):
            if method == 'getMe':
                return {'username': 'test_bot'}
            if method == 'getWebhookInfo':
                return {}
            return updates if kwargs.get('timeout') else []
        api.call.side_effect = call
        with patch.object(setup_telegram.getpass, 'getpass', return_value='123:FAKE_TEST_TOKEN'), \
             patch.object(setup_telegram, 'TelegramAPI', return_value=api), \
             patch.object(setup_telegram.secrets, 'token_hex', return_value='fixed'), \
             patch.object(setup_telegram.keyring, 'set_password', create=True) as save, \
             patch('builtins.print'):
            setup_telegram.main()
        self.assertEqual(save.call_count, 2)
        self.assertEqual(save.call_args.args, (telegram.SERVICE, 'owner-id', '77'))

    def test_cross_conversation_cannot_confirm_or_cancel(self):
        pending = {'name': 'power_control', 'turn': 0, 'expires': time.monotonic() + 120,
                   'origin': 'telegram', 'args': {'action': 'shutdown'}}
        tools._tool_state.pending = pending
        for answer in ('yes', 'no'):
            tools.begin_user_turn(answer)
            self.assertEqual(tools.resolve_confirmation(answer)['status'], 'blocked')
            self.assertIs(tools._tool_state.pending, pending)
        tools.set_conversation_origin('telegram')
        tools.begin_user_turn('no')
        self.assertEqual(tools.resolve_confirmation('no')['status'], 'cancelled')

    def test_pending_origin_tagged_and_commit_once_in_same_channel(self):
        tools.set_conversation_origin('telegram')
        tools.begin_user_turn('shutdown')
        with patch.object(tools, '_legacy_execute_tool', return_value='Requested shutdown, sir.') as execute:
            result = tools.execute_tool('power_control', {'action': 'shutdown'})
            self.assertEqual(result['status'], 'pending_confirmation')
            self.assertEqual(tools._tool_state.pending['origin'], 'telegram')
            execute.assert_not_called()
            tools.begin_user_turn('yes')
            tools.resolve_confirmation('yes')
            tools.begin_user_turn('yes')
            tools.resolve_confirmation('yes')
            execute.assert_called_once()

    def test_main_remote_voice_context_and_cleanup(self):
        tree = ast.parse((APP_DIR / 'jarvis v6.0.py').read_text(encoding='utf-8'))
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'handle_telegram_command')
        self.bridge.handle(self.msg('', voice={'duration': 3, 'file_id': 'voice'}))
        cmd = self.desktop.commands.get_nowait()
        path = cmd['voice_path']
        called = []
        transcribe = Mock(return_value=('calendar tomorrow', -0.2))
        local_history = [{'role': 'user', 'content': 'desktop private context'}]
        scope = {'history': local_history, 'evidence_context': ['local evidence'],
            '_reply_bridge': None, '_telegram_history': [], '_telegram_evidence': [],
            'desktop': self.desktop, 'tool_runtime': tools,
            'audio': types.SimpleNamespace(model_lock=threading.Lock()),
            'voice_ready': types.SimpleNamespace(is_set=lambda: True), 'transcribe_audio': transcribe, 'intelligence_engine': None,
            'ask_and_speak': lambda text, blocks, mode='auto': called.append((text, tools._tool_state.origin))}
        self.desktop.begin_turn = lambda *args: self.desktop.cancel_turn.clear()
        self.desktop.end_turn = lambda: None
        self.desktop.attachment_blocks = lambda *args: []
        exec(compile(ast.Module(body=[fn], type_ignores=[]), 'remote-test', 'exec'), scope)
        scope['handle_telegram_command'](cmd)
        transcribe.assert_called_once_with(path)
        self.assertEqual(called, [('calendar tomorrow', 'telegram')])
        self.assertIs(scope['history'], local_history)
        self.assertEqual(scope['evidence_context'], ['local evidence'])
        self.assertEqual(tools._tool_state.origin, 'local')
        self.assertFalse(self.bridge.active)
        self.assertFalse(Path(path).parent.exists())


if __name__ == '__main__':
    unittest.main()
