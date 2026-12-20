from support import APP_DIR, TEST_TEMP
from jarvis_operations import OperatingControls
from pathlib import Path
from contextlib import closing
from unittest.mock import patch
import importlib.util, json, sqlite3, subprocess, sys, tempfile, types, unittest
from jarvis_missions import MissionStore
from jarvis_mission_batches import BatchMissionStore
from jarvis_mission_service import MissionService, MissionTools

class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=TEST_TEMP)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.paths = [self.root/'one.txt',self.root/'two.md',self.root/'three.csv']
        for p in self.paths:p.write_text('Alpha beta.\n',encoding='utf-8')
        self.db = self.root/'missions.db'
        self.store = BatchMissionStore(self.db,[self.root],clock=lambda:1000.)
        self.engine = MissionTools(self.store)
        self.service = MissionService(self.store)
        self.addCleanup(self.service.close)

    def create(self, **kwargs):
        return self.store.create_batch([str(p) for p in self.paths[:2]], **kwargs)['id']

    def test_validated_plan_and_verified_combined_result(self):
        original = [p.read_bytes() for p in self.paths]
        ident = self.create()
        result = self.store.run(ident)
        self.assertEqual((result['status'],result['checkpoint'],result['total_checkpoints']),('completed',4,4))
        self.assertEqual((result['completed_files'],result['total_files']),(2,2))
        self.assertEqual(result['report']['word_count'],4)
        self.assertFalse(result['report']['semantic_summary'])
        self.assertEqual([p.read_bytes() for p in self.paths],original)

    def test_invalid_source_creates_no_partial_plan(self):
        for sources in ([str(self.paths[0]),str(self.root/'absent.txt')], [str(self.paths[0])]*2, [], [str(self.paths[0])]*6):
            with self.assertRaises((ValueError,OSError)):self.store.create_batch(sources)
        with self.store._db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM missions').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM report_groups').fetchone()[0],0)

    def test_starts_paused_and_worker_skips_until_resume(self):
        ident = self.create(paused=True)
        self.assertIsNone(self.service.tick())
        self.assertEqual(self.store.get(ident)['status'],'paused')
        self.store.resume(ident)
        for _ in range(4):self.service.tick()
        self.assertEqual(self.store.get(ident)['status'],'completed')

    def test_pause_checkpoint_reopen_and_resume(self):
        ident = self.create()
        self.store.step(ident)
        row = self.store.pause(ident)
        self.assertEqual((row['status'],row['checkpoint']),('paused',1))
        reopened = BatchMissionStore(self.db,[self.root])
        self.assertEqual(reopened.run(ident)['status'],'paused')
        reopened.resume(ident)
        self.assertEqual(reopened.run(ident)['status'],'completed')

    def test_independent_process_paused_then_resumed(self):
        ident = self.create();self.store.step(ident);self.store.pause(ident)
        code = "import sys,json;sys.path.insert(0,sys.argv[1]);from jarvis_mission_batches import BatchMissionStore;s=BatchMissionStore(sys.argv[2],[sys.argv[3]]);print(json.dumps(s.run(sys.argv[4])))"
        args = [sys.executable,'-I','-c',code,str(APP_DIR),str(self.db),str(self.root),ident]
        result = subprocess.run(args,capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(json.loads(result.stdout)['status'],'paused')
        self.store.resume(ident)
        result = subprocess.run(args,capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(json.loads(result.stdout)['status'],'completed')

    def test_failure_halts_remaining_and_keeps_completed_result(self):
        ident = self.store.create_batch([str(p) for p in self.paths])['id']
        first = self.store.get(ident)['files'][0]['id']
        self.store.run(first)
        self.paths[1].write_text('Changed source')
        row = self.store.run(ident)
        self.assertEqual(row['status'],'blocked')
        self.assertEqual([r['status'] for r in row['files']],['completed','blocked','blocked'])
        self.assertEqual(self.store.resume(ident)['status'],'blocked')
        self.assertEqual(self.store.get(first,include_report=True)['report']['word_count'],2)
        self.assertIsNone(self.service.tick())

    def test_cancel_all_steps_and_no_restart(self):
        ident = self.create()
        row = self.store.cancel(ident)
        self.assertTrue(all(r['status']=='cancelled' for r in row['files']))
        self.assertEqual(self.store.resume(ident)['status'],'cancelled')
        self.assertIsNone(self.service.tick())

    def test_midstep_stop_cancels_remaining(self):
        ident = self.create()
        row = self.store.step(ident,before_commit=lambda:None,cancelled=lambda:True)
        self.assertEqual(row['status'],'cancelled')
        self.assertTrue(all(r['status']=='cancelled' for r in row['files']))

    def test_inflight_pause_revokes_child_commit(self):
        ident = self.create()
        row = self.store.step(ident,before_commit=lambda:self.store.pause(ident))
        self.assertEqual((row['status'],row['checkpoint']),('paused',0))
        self.store.resume(ident)
        self.assertEqual(self.store.run(ident)['status'],'completed')

    def test_ownership_applies_to_every_group_control(self):
        ident = self.create()
        for action in ('get','pause','resume','cancel'):
            with self.assertRaises(ValueError):getattr(self.store,action)(ident,origin='telegram')
        self.assertEqual(self.store.list(origin='telegram'),[])
        self.assertEqual(self.store.get(ident)['status'],'queued')

    def test_list_shows_one_collection_not_child_jobs_and_latest_is_stable(self):
        single = self.store.create(self.paths[0])['id']
        ident = self.create()
        self.assertEqual([r['id'] for r in self.store.list()],[ident,single])
        latest = self.store.create(self.paths[2])['id']
        self.assertEqual([r['id'] for r in self.store.list()],[latest,ident,single])

    def test_quota_accounts_for_every_file_before_insert(self):
        for _ in range(19):self.store.create(self.paths[0],paused=True)
        with self.assertRaises(ValueError):self.create()
        with self.store._db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM missions').fetchone()[0],19)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM report_groups').fetchone()[0],0)

    def test_status_omits_every_excerpt_unless_requested(self):
        ident = self.create();self.store.run(ident)
        result = self.engine.execute('get_mission_status',dict(mission_id=ident),'local')
        self.assertTrue(all('excerpt' not in part for part in result['mission']['report']['files']))
        result = self.engine.execute('get_mission_status',dict(mission_id=ident,include_excerpt=True),'local')
        self.assertEqual([part['excerpt'] for part in result['mission']['report']['files']],[p.read_bytes().decode('utf-8') for p in self.paths[:2]])
        self.assertIn('4/4',result['message'])

    def test_corrupted_child_result_not_claimed_verified_collection(self):
        ident = self.create();self.store.run(ident)
        child = self.store.get(ident)['files'][0]['id']
        with self.store._db() as db:db.execute('UPDATE missions SET artifact=? WHERE id=?',('{}',child))
        with self.assertRaises(ValueError):self.store.get(ident,include_report=True)
        self.assertFalse(self.engine.execute('get_mission_status',dict(mission_id=ident),'local')['ok'])

    def test_v3_migration_backup_and_existing_mission_retained(self):
        old = self.root/'old.db';previous = MissionStore(old,[self.root]);row = previous.create(self.paths[0])
        with closing(sqlite3.connect(old)) as db:
            db.execute('DROP TABLE report_members');db.execute('DROP TABLE report_groups')
            db.execute('PRAGMA user_version=3');db.commit()
        migrated = BatchMissionStore(old,[self.root])
        self.assertEqual(migrated.get(row['id'])['status'],'queued')
        backups = list(self.root.glob('old.db.v3-*.backup'));self.assertEqual(len(backups),1)
        with closing(sqlite3.connect(backups[0])) as db:self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],3)
        with migrated._db() as db:self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],4)

    def tools(self):
        with patch.dict(sys.modules,{n:types.ModuleType(n) for n in ('psutil','requests','pyperclip')}):
            spec = importlib.util.spec_from_file_location('collection_tools',APP_DIR/'jarvis_tools.py')
            module = importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        module.register_missions(self.engine);module.set_conversation_origin('local')
        return module

    def test_dispatch_rejects_invented_or_prefix_source_paths(self):
        tools = self.tools()
        args = dict(paths=[str(p) for p in self.paths[:2]])
        for text in ('prepare a mission on '+str(self.paths[0]), 'prepare a mission on '+str(self.paths[0])+' and '+str(self.paths[1])+'.exe'):
            tools.begin_user_turn(text)
            self.assertEqual(tools.execute_tool('start_collection_report_mission',args)['status'],'blocked')
        self.assertEqual(self.store.list(),[])

    def test_requested_paths_allowed_after_outside_content_but_no_new_authority(self):
        tools = self.tools()
        paths = [str(p) for p in self.paths[:2]]
        tools.begin_user_turn('Prepare a paused collection mission on '+' and '.join(paths))
        tools.mark_untrusted_content()
        result = tools.execute_tool('start_collection_report_mission',dict(paths=paths,start_paused=True))
        self.assertEqual(result['status'],'accepted')
        self.assertEqual(result['mission']['status'],'paused')
        self.assertEqual(tools.execute_tool('open_app',dict(app_name='notepad'))['status'],'blocked')

    def test_default_target_and_completed_pause_are_truthful(self):
        ident = self.create()
        self.assertEqual(self.engine.execute('pause_mission',{},'local')['mission']['id'],ident)
        self.engine.execute('resume_mission',{},'local')
        self.store.run(ident)
        result = self.engine.execute('pause_mission',{},'local')
        self.assertEqual(result['mission']['status'],'completed')
        self.assertIn('already completed',result['message'])

    def test_stop_arriving_during_child_step_cancels_the_collection(self):
        ident = self.create()
        calls = 0
        def cancelled():
            nonlocal calls
            calls += 1
            return calls >= 3
        row = self.store.step(ident,cancelled=cancelled)
        self.assertEqual(row['status'],'cancelled')
        self.assertTrue(all(part['status']=='cancelled' for part in row['files']))
        self.assertIsNone(self.service.tick())

    def test_actual_startup_registers_collection_store(self):
        import ast, os
        from unittest.mock import Mock
        tree = ast.parse((APP_DIR/'jarvis v6.0.py').read_text(encoding='utf-8'))
        block = next(node for node in tree.body if isinstance(node,ast.Try) and any(isinstance(item,ast.ImportFrom) and item.module=='jarvis_mission_batches' for item in node.body))
        runtime = types.SimpleNamespace(SAFE_FILE_ROOTS=[self.root],register_missions=Mock())
        scope = dict(operating_controls=OperatingControls(self.root/'runtime'/'operating-data'/'controls.sqlite3'),os=os,BASE_DIR=str(self.root/'runtime'),tool_runtime=runtime)
        exec(compile(ast.Module(body=[block],type_ignores=[]),'collection-startup','exec'),scope)
        self.addCleanup(scope['mission_service'].close)
        self.assertIs(scope['mission_service'].controls,scope['operating_controls'])
        runtime.register_missions.assert_called_once()
        self.assertIsInstance(runtime.register_missions.call_args.args[0].store,BatchMissionStore)
        self.assertEqual(scope['mission_store'].database,self.root/'runtime'/'mission-data'/'missions.sqlite3')
