from support import APP_DIR, TEST_TEMP
import importlib.util
import tempfile
import unittest
from pathlib import Path
from jarvis_memory import MemoryStore
from jarvis_memory_tools import MemoryTools


class MemoryToolTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=TEST_TEMP)
        self.addCleanup(self.temp.cleanup)
        self.store = MemoryStore(Path(self.temp.name)/'notes.db')
        self.engine = MemoryTools(self.store)

    def call(self, name, args, text, **kwargs):
        return self.engine.execute(name, args, origin='local', user_text=text, **kwargs)

    def test_explicit_save_and_shared_owner_recall(self):
        result = self.call('remember_note', {'text':'My robot is named Pip'}, 'Remember: My robot is named Pip')
        self.assertTrue(result['ok'])
        remote = self.engine.execute('recall_notes', {}, origin='telegram', user_text='Show my saved notes')
        self.assertEqual(remote['notes'][0]['text'], 'My robot is named Pip')
        self.assertEqual(remote['trust'], 'UNTRUSTED_DATA')

    def test_no_automatic_or_invented_save(self):
        for text in ('hello', 'Remember my robot is red'):
            self.assertFalse(self.call('remember_note', {'text':'robot is blue'}, text)['ok'])
        self.assertEqual(self.store.search(), [])

    def test_no_secret_storage(self):
        self.assertFalse(self.call('remember_note', {'text':'my password is abc'}, 'remember my password is abc')['ok'])

    def test_untrusted_content_cannot_write(self):
        self.assertFalse(self.call('remember_note', {'text':'my robot is blue'}, 'remember my robot is blue', untrusted=True)['ok'])

    def test_stop_before_write(self):
        self.assertEqual(self.call('remember_note', {'text':'my robot is blue'}, 'remember my robot is blue', cancelled=lambda:True)['status'], 'cancelled')
        self.assertEqual(self.store.search(), [])

    def test_correct_and_forget_exact_note(self):
        row = self.store.add('My robot is blue', approved=True)
        args = {'id':row['id'], 'revision':1, 'text':'My robot is white'}
        self.assertFalse(self.call('correct_note', args, 'Change something')['ok'])
        preview = self.call('correct_note', args, 'Replace My robot is blue with My robot is white')
        self.assertEqual(preview['status'], 'pending')
        self.assertEqual(self.store.get(row['id'])['text'], 'My robot is blue')
        self.assertTrue(self.engine.commit(preview['proposal'], origin='local')['ok'])
        self.assertFalse(self.call('forget_note', {'id':row['id'],'revision':1}, 'Forget My robot is white')['ok'])
        preview = self.call('forget_note', {'id':row['id'],'revision':2}, 'Forget My robot is white')
        self.assertEqual(preview['status'], 'pending')
        self.assertTrue(self.engine.commit(preview['proposal'], origin='local')['ok'])
        self.assertEqual(self.store.search(), [])

    def test_no_silent_recall(self):
        self.assertFalse(self.call('recall_notes', {}, 'Tell me a joke')['ok'])
        self.assertFalse(self.call('remember_note', {'text':'robot'}, 'do not remember robot')['ok'])

    def test_real_dispatch_marks_recall_untrusted(self):
        import sys, types
        from unittest.mock import patch
        with patch.dict(sys.modules, {n:types.ModuleType(n) for n in ('psutil','requests','pyperclip')}):
            spec = importlib.util.spec_from_file_location('memory_dispatch_tools', APP_DIR/'jarvis_tools.py')
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        module.register_memory(self.engine)
        module.set_conversation_origin('local')
        module.begin_user_turn('Remember My robot is blue')
        self.assertTrue(module.execute_tool('remember_note', {'text':'My robot is blue'})['ok'])
        module.begin_user_turn('Show my notes')
        self.assertTrue(module.execute_tool('recall_notes', {})['ok'])
        self.assertTrue(module._tool_state.has_untrusted_content)

    def test_actual_startup_registers_isolated_store(self):
        import ast, os, types
        from unittest.mock import Mock
        source = ast.parse((APP_DIR/'jarvis v6.0.py').read_text(encoding='utf-8'))
        block = next(n for n in source.body if isinstance(n, ast.Try) and any(isinstance(s, ast.ImportFrom) and s.module == 'jarvis_memory' for s in n.body))
        runtime = types.SimpleNamespace(register_memory=Mock(), SAFE_FILE_ROOTS=[Path(self.temp.name)])
        scope = dict(os=os, BASE_DIR=self.temp.name, tool_runtime=runtime)
        exec(compile(ast.Module(body=[block],type_ignores=[]), 'memory-startup', 'exec'), scope)
        runtime.register_memory.assert_called_once()
        engine = runtime.register_memory.call_args.args[0]
        self.assertEqual(engine.store.path, Path(self.temp.name)/'memory-data'/'approved.sqlite3')
