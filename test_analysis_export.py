from support import APP_DIR, TEST_TEMP
from pathlib import Path
from unittest.mock import Mock,patch
from docx import Document
import importlib.util, io, sys, tempfile, types, unittest, zipfile
from jarvis_mission_batches import BatchMissionStore
from jarvis_analysis import AnalysisStore
from jarvis_analysis_tools import AnalysisTools
from jarvis_analysis_export import AnalysisExporter

class AnalysisExportTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=TEST_TEMP);self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve();self.source=self.root/'notes.txt';self.source.write_text('Resistors limit current.')
        self.missions=BatchMissionStore(self.root/'missions.db',[self.root])
        source_id=self.missions.create(self.source)['id'];self.missions.run(source_id)
        self.provider=Mock(return_value=dict(text='# Study Guide\n**Resistors** limit current [F1].\n- Use care.\n![remote](https://example.invalid/image.png)',usage={}))
        self.store=AnalysisStore(self.root/'analysis.db',self.missions,self.provider,'test-model')
        self.ident=self.store.commit(self.store.prepare(source_id,'Create study guide','local'),'local')['id'];self.store.tick()
        self.provider.reset_mock()
        self.exporter=AnalysisExporter(self.store,[self.root]);self.engine=AnalysisTools(self.store,self.exporter)
        self.target=self.root/'study-guide.docx'

    def prepare(self):return self.exporter.prepare(self.ident,str(self.target),'local')

    def test_preview_names_exact_analysis_sources_and_destination_without_body(self):
        result=self.engine.execute('export_analysis_report',dict(path=str(self.target)),origin='local',user_text='Export my analysis report to '+str(self.target))
        self.assertEqual(result['status'],'pending');self.assertIn(self.ident,result['message']);self.assertIn(str(self.target),result['message'])
        self.assertIn('notes.txt',result['message']);self.assertNotIn('Resistors limit',str(result));self.assertFalse(self.target.exists())
        self.provider.assert_not_called()

    def test_docx_roundtrip_readable_styles_provenance_and_no_external_media(self):
        result=self.exporter.commit(self.prepare(),origin='local')
        self.assertTrue(result['verified']);self.assertEqual(result['status'],'completed')
        document=Document(self.target);paragraphs=[p.text for p in document.paragraphs]
        self.assertEqual(paragraphs[0],'JARVIS Analysis Report')
        self.assertIn('Resistors limit current [F1].',paragraphs)
        self.assertTrue(any(self.ident in text for text in paragraphs))
        self.assertTrue(any('SHA-256:' in text and 'notes.txt' in text for text in paragraphs))
        self.assertTrue(any('not been independently verified' in text for text in paragraphs))
        self.assertEqual(next(p for p in document.paragraphs if p.text=='Use care.').style.name,'List Bullet')
        with zipfile.ZipFile(self.target) as package:
            self.assertFalse(any('vbaProject' in name or '/media/' in name for name in package.namelist()))
            for name in package.namelist():
                if name.endswith('.rels'):self.assertNotIn(b'TargetMode="External"',package.read(name))
        self.provider.assert_not_called()

    def test_plaintext_export(self):
        self.target=self.root/'study-guide.txt'
        self.assertTrue(self.exporter.commit(self.prepare(),origin='local')['verified'])
        text=self.target.read_text(encoding='utf-8')
        self.assertIn('Resistors limit current [F1].',text);self.assertIn('Source references',text)
        self.provider.assert_not_called()

    def test_exclusive_create_protects_file_appearing_after_preview(self):
        proposal=self.prepare();self.target.write_bytes(b'original')
        self.assertFalse(self.exporter.commit(proposal,origin='local')['ok'])
        self.assertEqual(self.target.read_bytes(),b'original')
        with self.assertRaises(ValueError):self.prepare()

    def test_wrong_channel_and_cancel_before_write(self):
        proposal=self.prepare()
        self.assertFalse(self.exporter.commit(proposal,origin='telegram')['ok'])
        self.assertEqual(self.exporter.commit(proposal,origin='local',cancelled=lambda:True)['status'],'cancelled')
        self.assertFalse(self.target.exists())

    def test_change_since_preview_is_rejected(self):
        proposal=self.prepare()
        with self.store._db() as db:db.execute('UPDATE analyses SET objective=? WHERE id=?',('Changed objective',self.ident))
        self.assertFalse(self.exporter.commit(proposal,origin='local')['ok']);self.assertFalse(self.target.exists())

    def test_corrupted_report_and_provenance_not_exported(self):
        with self.store._db() as db:db.execute('UPDATE analyses SET payload=? WHERE id=?',('{}',self.ident))
        with self.assertRaises((ValueError,KeyError)):self.prepare()
        self.assertFalse(self.target.exists())

    def test_unfinished_or_foreign_analysis_not_exported(self):
        with self.assertRaises(ValueError):self.exporter.prepare(self.ident,str(self.target),'telegram')
        with self.store._db() as db:db.execute("UPDATE analyses SET status='queued' WHERE id=?",(self.ident,))
        with self.assertRaises(ValueError):self.prepare()
        self.assertFalse(self.target.exists())

    def test_boundaries_missing_parent_nonformat_and_device_names(self):
        paths=['relative.docx',str(self.root.parent/'outside.docx'),str(self.root/'missing'/'a.docx'),str(self.root/'report.pdf')]
        paths += [str(self.root/name) for name in ('CON.docx','CON .docx','COM¹.docx','file.docx:stream.docx')]
        for path in paths:
            with self.subTest(path=path),self.assertRaises((ValueError,OSError)):self.exporter.prepare(self.ident,path,'local')

    def test_filename_and_destination_cannot_be_invented_or_negated(self):
        for text in ('hello','Export my analysis report elsewhere','Do not export my report to '+str(self.target),'Export my report to '+str(self.target)+'.exe'):
            self.assertFalse(self.engine.execute('export_analysis_report',dict(path=str(self.target)),origin='local',user_text=text)['ok'])
        self.assertFalse(self.target.exists())

    def test_file_size_limit_blocks_before_create(self):
        proposal=self.prepare()
        with patch('jarvis_analysis_export.MAX_FILE_BYTES',1):result=self.exporter.commit(proposal,origin='local')
        self.assertFalse(result['ok']);self.assertFalse(self.target.exists())

    def test_fsync_failure_is_unknown_and_not_blindly_retried(self):
        proposal=self.prepare()
        with patch('jarvis_analysis_export.os.fsync',side_effect=OSError('simulated disk failure')) as sync:
            result=self.exporter.commit(proposal,origin='local')
        self.assertEqual(result['status'],'unknown');self.assertEqual(sync.call_count,1);self.assertTrue(self.target.exists())
        self.assertFalse(self.exporter.commit(proposal,origin='local')['ok'])
        self.provider.assert_not_called()

    def test_renderer_failure_creates_no_partial_file(self):
        proposal=self.prepare()
        with patch.object(self.exporter,'_render',side_effect=ValueError('render failure')):
            self.assertEqual(self.exporter.commit(proposal,origin='local')['status'],'blocked')
        self.assertFalse(self.target.exists())

    def test_snapshot_is_bound_to_selected_id_not_new_latest_report(self):
        proposal=self.prepare()
        other=self.store.commit(self.store.prepare(self.store.get(self.ident,'local')['source_id'],'Different objective','local'),'local')['id']
        self.store.tick();self.provider.reset_mock()
        result=self.exporter.commit(proposal,origin='local')
        self.assertTrue(result['ok']);self.assertEqual(result['analysis_id'],self.ident);self.assertNotEqual(result['analysis_id'],other)
        self.provider.assert_not_called()

    def tools(self):
        with patch.dict(sys.modules,{n:types.ModuleType(n) for n in ('psutil','requests','pyperclip')}):
            spec=importlib.util.spec_from_file_location('report_export_dispatch',APP_DIR/'jarvis_tools.py')
            module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        module.register_analysis(self.engine);module.set_conversation_origin('local');return module

    def test_real_dispatch_fresh_yes_one_use_and_export_after_reading(self):
        tools=self.tools();text='Export my analysis report to '+str(self.target)
        tools.begin_user_turn(text);tools.mark_untrusted_content()
        self.assertEqual(tools.execute_tool('export_analysis_report',dict(path=str(self.target)))['status'],'pending')
        self.assertFalse(self.target.exists());self.assertEqual(tools.resolve_confirmation('yes')['status'],'blocked')
        tools.begin_user_turn('yes');self.assertTrue(tools.resolve_confirmation('yes')['verified'])
        self.assertFalse(tools.resolve_confirmation('yes')['ok'])
        self.provider.assert_not_called()

    def test_no_and_expiry_create_nothing(self):
        tools=self.tools();text='Export my analysis report to '+str(self.target)
        tools.begin_user_turn(text);tools.execute_tool('export_analysis_report',dict(path=str(self.target)))
        tools.begin_user_turn('no');self.assertEqual(tools.resolve_confirmation('no')['status'],'cancelled')
        tools.begin_user_turn(text);tools.execute_tool('export_analysis_report',dict(path=str(self.target)))
        tools._tool_state.pending['expires']=0;tools.begin_user_turn('yes');self.assertFalse(tools.resolve_confirmation('yes')['ok'])
        self.assertFalse(self.target.exists())
