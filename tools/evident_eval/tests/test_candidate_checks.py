import importlib.util
from pathlib import Path
import tempfile
import unittest


class CandidateTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.candidate_checks'), 'U4 checks missing')
        from tools.evident_eval import candidate_checks
        self.c = candidate_checks
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name); self.repo=self.root/'repo'; self.repo.mkdir()
        (self.repo/'main.c').write_text('ok')

    def test_P08_P22_mandatory_failure_blocks(self):
        def bad(): raise ValueError('roundtrip_file_or_mode_changed')
        r=self.c.check_candidate(self.repo, self.root/'out', bad)
        self.assertEqual(r['status'],'candidate_rejected')
        self.assertEqual(r['checks'][0]['disposition'],'block')

    def test_P10_P21_optional_writes_do_not_escape(self):
        def optional(copy, remaining):
            (copy/'main.c').write_text('generated')
            return dict(result='pass',disposition='proceed',check_scope='local')
        r=self.c.check_candidate(self.repo,self.root/'out',lambda:dict(export='audited'), [optional])
        self.assertEqual(r['status'],'ready')
        self.assertEqual((self.repo/'main.c').read_text(),'ok')

    def test_P11_changed_candidate_rejected(self):
        def bad():
            (self.repo/'main.c').write_text('unexpected')
            return {}
        r=self.c.check_candidate(self.repo,self.root/'out',bad)
        self.assertEqual(r['status'],'candidate_rejected')

    def test_P07_official_rejection_delivers_real_preflight_log(self):
        from unittest.mock import patch
        from tools.evident_eval import preflight_v2
        workspace=self.root/'workspace';(workspace/'work/repo').mkdir(parents=True)
        (workspace/'original-source').mkdir()
        def export(ws,out):
            out.mkdir();(out/'source-build.log').write_text('broken.patch hunk 2 FAILED')
            raise ValueError('source_command_failed:'+str(out/'source-build.log'))
        with patch.object(preflight_v2,'review_patch',return_value={'status':'pass'}),patch.object(preflight_v2,'clean_replay',return_value={}),patch.object(preflight_v2,'export_worktree',side_effect=export):
            result=preflight_v2.run(workspace,self.root/'preflight','/unavailable')
        self.assertEqual(result['status'],'candidate_rejected')
        self.assertFalse((self.root/'preflight/export/source-audit.json').exists())
        self.assertIn('hunk 2 FAILED',Path(result['log_path']).read_text())


if __name__=='__main__': unittest.main()
