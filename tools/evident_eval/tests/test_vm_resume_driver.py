"""Inherited episodes consume their original round; no model replay fixtures."""
import unittest
import contextlib
import pathlib
import tempfile
from unittest.mock import patch
from tools.evident_eval import vm_experiment as driver
from tools.evident_eval.vm_bridge import DIGEST, CORE


class ResumeDriver(unittest.TestCase):
    def test_host_workspace_paths_fit_real_result_names_on_windows(self):
        run=pathlib.Path('D:/竞赛/build-bench/测试结果/evident-core-digest-resumed-20261024T180457Z')
        instance=driver.Experiment.__new__(driver.Experiment); instance.run_dir=run
        for cid,alias in ((DIGEST,'digest'),(CORE,'core')):
            root,_,download=instance.paths(cid,1)
            self.assertEqual(root.relative_to(run).parts[1],alias)
            result=download/'workspace/independent-final-workspace/output'/('vm-'+'a'*32)/'output/build-diagnostics.json'
            self.assertLess(len(str(result)),240)

    def test_missing_or_wrong_inherited_round_is_rejected(self):
        config={'vm_resume':{'rounds_consumed':{DIGEST:1,CORE:0}}}
        for rows in ([],[{'round':2}],[{'round':1,'imported_agent_from':{'wrong':True}}]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                driver.require_consumed_rounds(config,{'cases':{DIGEST:rows,CORE:[]}},
                    authorized_source=lambda c,r: None)

    def test_verified_inherited_round_preserves_remaining_rounds(self):
        binding={'rounds_consumed':{DIGEST:1,CORE:0}}
        row={'round':1,'imported_agent_from':binding}
        driver.require_consumed_rounds({'vm_resume':binding},
            {'cases':{DIGEST:[row],CORE:[]}},authorized_source=lambda c,r:'old-session')
        self.assertEqual(driver.local.next_round([{'round':1,'status':'delivered',
            'validation':{'status':'build_failed','actionable':True}}]),2)

    def test_non_resume_run_does_not_require_imported_rows(self):
        driver.require_consumed_rounds({}, {'cases':{DIGEST:[],CORE:[]}},
            authorized_source=lambda c,r: None)

    def test_old_feedback_uses_separate_exact_lineage_transport(self):
        from .test_vm_experiment import ExperimentTests
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory); row,_,_,_=ExperimentTests().feedback_fixture(root/'fixture')
            instance=driver.Experiment.__new__(driver.Experiment)
            instance.run_dir=root/'run'; instance.config={'vm_resume':{'synthetic':True}}
            instance.stage={'remote_root':'new-session'}; installed=[]; opened=[]
            class InertLink:
                def install_feedback(self,bundle):installed.append(bundle['workspace'])
            class Runtime:
                @contextlib.contextmanager
                def link(self,config,stage):
                    opened.append(stage['remote_root']); yield InertLink()
            class NewLink:
                def install_feedback(self,bundle):raise AssertionError('oldworkspace passed to newroot')
            instance.runtime=Runtime()
            with patch('tools.evident_eval.vm_resume.authorized_source',return_value='exact-old-session'):
                instance.previous([row],NewLink())
            self.assertEqual(opened,['exact-old-session'])
            self.assertEqual(installed,[row['vm_guest_workspace']])
