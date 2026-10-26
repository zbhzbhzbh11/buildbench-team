import hashlib
import importlib
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch


class Inputs(unittest.TestCase):
    def module(self):return importlib.import_module('tools.evident_eval.website_r1_inputs')
    def test_legal_epoch_aux_names_and_unsafe_paths(self):
        m=self.module()
        for name in ('fenics-dolfinx_1:0.6-4_1:0.6-5.diff.gz','pkg_2:3.dsc','normal.orig.tar.xz'):
            self.assertEqual(m.source_name(name),name)
        for name in ('../x','/tmp/x','a/b','C:bad','a\\b','x\x00y','-arg'):
            with self.subTest(name=name),self.assertRaises(ValueError):m.source_name(name)
    def test_log_excerpt_keeps_first_error_context_tail_and_full_identity(self):
        m=self.module()
        with tempfile.TemporaryDirectory() as root:
            p=Path(root)/'full.log';lines=['normal\n']*8000
            lines[201]='first fatal error: actionable\n';lines[7000]='last error: other\n'
            p.write_text(''.join(lines));dest=Path(root)/'excerpt.log'
            record=m.prepare_log(p,dest,threshold=100,limit=65536)
            text=dest.read_text();self.assertIn('first fatal error',text);self.assertIn('last error',text)
            self.assertEqual(record['original']['sha256'],hashlib.sha256(p.read_bytes()).hexdigest())
            self.assertLess(dest.stat().st_size,65536);self.assertTrue(record['ranges'])
            self.assertEqual(record,m.prepare_log(p,dest,threshold=100,limit=65536))
    def test_no_errors_and_giant_line_are_bounded_and_report_uncertainty(self):
        m=self.module()
        with tempfile.TemporaryDirectory() as root:
            p=Path(root)/'full.log';p.write_bytes(b'x'*2000000+b'\n')
            record=m.prepare_log(p,Path(root)/'excerpt',threshold=100,limit=65536)
            self.assertFalse(record['error_match_found']);self.assertTrue(record['truncated_lines'])
            self.assertLess((Path(root)/'excerpt').stat().st_size,65536)


class SerialR1(unittest.TestCase):
    def test_completed_candidate_archive_has_live_relative_manifest_and_resume_after_archive(self):
        m=importlib.import_module('tools.evident_eval.website_r1')
        with tempfile.TemporaryDirectory() as root:
            batch=m.R1Batch.create(Path(root)/'batch',['a'],simulation=True)
            runtime=m.SimulatedRuntime(Path(root)/'external');real=m.save
            def crash(path,value):
                if value.get('delivery_status')=='candidate_saved':raise KeyboardInterrupt('archive completed before state save')
                return real(path,value)
            with patch.object(m,'save',side_effect=crash),self.assertRaises(KeyboardInterrupt):batch.run(runtime)
            batch.run(runtime);self.assertEqual(len(runtime.calls),1)
            archive=batch.path('a')/'archive';manifest=json.loads((archive/'manifest.json').read_bytes())
            for item in manifest['files']:
                self.assertEqual(hashlib.sha256((archive/item['relative']).read_bytes()).hexdigest(),item['sha256'])
    def test_saved_unknown_is_paused_but_other_cases_continue(self):
        m=importlib.import_module('tools.evident_eval.website_r1')
        with tempfile.TemporaryDirectory() as root:
            batch=m.R1Batch.create(Path(root)/'batch',['a','b'],simulation=True)
            runtime=m.SimulatedRuntime(Path(root)/'external');real=runtime.perform
            def unavailable(request,directory):
                if request['case_id']=='a':runtime.calls.append('a');raise TimeoutError('unknown request state')
                return real(request,directory)
            runtime.perform=unavailable;batch.run(runtime);batch.run(runtime)
            self.assertEqual(runtime.calls,['a','b']);self.assertEqual(batch.state('a')['delivery_status'],'unknown')
            self.assertEqual(batch.state('b')['delivery_status'],'candidate_saved')
    def test_archive_failure_pauses_only_case_and_does_not_relaunch(self):
        m=importlib.import_module('tools.evident_eval.website_r1')
        with tempfile.TemporaryDirectory() as root:
            batch=m.R1Batch.create(Path(root)/'batch',['a','b'],simulation=True)
            runtime=m.SimulatedRuntime(Path(root)/'external');real=m.shutil.copyfile
            def fail(source,target):
                if target.parent.parent==batch.path('a'):raise OSError('temporary disk fault')
                return real(source,target)
            with patch.object(m.shutil,'copyfile',side_effect=fail):batch.run(runtime)
            self.assertEqual(batch.state('b')['delivery_status'],'candidate_saved')
            batch.run(runtime);self.assertEqual(runtime.calls,['a','b']);self.assertEqual(batch.state('a')['delivery_status'],'candidate_saved')
    def test_disabled_draft_cannot_start_or_create_ledger(self):
        m=importlib.import_module('tools.evident_eval.website_r1')
        with tempfile.TemporaryDirectory() as root:
            draft=dict(schema=m.SCHEMA,mode='website_r1',execution_enabled=False,case_ids=['a'],max_rounds=1)
            with self.assertRaisesRegex(ValueError,'not_authorized'):m.require_start(draft,None)
            self.assertEqual(list(Path(root).iterdir()),[])
    def test_one_round_no_build_and_unknown_does_not_relaunch(self):
        m=importlib.import_module('tools.evident_eval.website_r1')
        with tempfile.TemporaryDirectory() as root:
            batch=m.R1Batch.create(Path(root)/'batch',['a','b'],simulation=True)
            runtime=m.SimulatedRuntime(Path(root)/'external',{'a':'unchanged','b':'timeout'})
            batch.run(runtime);batch.run(runtime)
            out=batch.export();self.assertEqual(len(runtime.calls),2)
            self.assertEqual([x['delivery_status'] for x in out['cases']],['unchanged','timeout'])
            self.assertTrue(all(x['local_result']=='not_run' and x['website_status']=='not_submitted' for x in out['cases']))
            self.assertFalse(out['actual_Agent_executed']);self.assertEqual(out['experiment_kind'],'simulation')


if __name__=='__main__':unittest.main()
