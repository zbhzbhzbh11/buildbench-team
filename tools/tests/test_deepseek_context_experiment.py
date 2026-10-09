from tools import deepseek_context_experiment as module
import copy,json,pathlib,tempfile,unittest

class Bindings(unittest.TestCase):
    def test_followup_preserves_paid_ledger_and_first_snapshot(self):
        first=module.experiment_paths(pathlib.Path('/workspace'),pathlib.Path('/home/user'),'20261009T221525',1)
        followup=module.experiment_paths(pathlib.Path('/workspace'),pathlib.Path('/home/user'),'20261009T221525',2)
        self.assertEqual(first['ledger'],followup['ledger'])
        self.assertEqual(first['meter'],followup['meter'])
        self.assertNotEqual(first['dest'],followup['dest'])
        self.assertNotEqual(first['b_snapshot'],followup['b_snapshot'])
        self.assertNotEqual(first['run_prefix'],followup['run_prefix'])

    def test_unsupported_followup_revision_rejected(self):
        with self.assertRaises(ValueError):
            module.experiment_paths(pathlib.Path('/workspace'),pathlib.Path('/home/user'),'20261009T221525',3)

    def test_followup_missing_or_changed_cumulative_accounting_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory)
            paths=module.experiment_paths(root,root/'home','20261009T221525',2)
            with self.assertRaises(ValueError):
                module.require_retained_accounting(paths)
            retained=paths['raw']/'first-attempt-preserved'
            retained.mkdir(parents=True)
            ledger={'records':[{'id':'old-paid','settled':True}]}
            meter={'attempts':[{'id':'old-build','status':'build_failed'}]}
            for path,value in ((paths['ledger'],ledger),(paths['meter'],meter),
                    (retained/'model-ledger.json',ledger),(retained/'build-meter.json',meter)):
                path.write_text(json.dumps(value))
            module.require_retained_accounting(paths)
            paths['ledger'].write_text(json.dumps({'records':[]}))
            with self.assertRaises(ValueError):
                module.require_retained_accounting(paths)
            paths['ledger'].write_text(json.dumps(ledger))
            paths['meter'].unlink()
            with self.assertRaises(ValueError):
                module.require_retained_accounting(paths)

    def test_followup_cannot_change_initial_evidence_or_control_conditions(self):
        prior={'baseline_commit':'old','case_id':'case','input_sha256':'input','candidate_sha256':'source',
            'environment_sha256':'env','model':{'model':'deepseek-flash'},'budget':{'total_http':30},
            'rag':True,'knowledge_sha256':'knowledge','agent_hashes':{'A':'old','B':'first'},'code_commit':'first'}
        current=copy.deepcopy(prior)
        current['code_commit']='followup'
        current['agent_hashes']['B']='new'
        module.assert_followup_freeze(prior,current)
        for key in ('input_sha256','candidate_sha256','environment_sha256','model','budget','rag','knowledge_sha256'):
            changed=copy.deepcopy(current)
            changed[key]='changed'
            with self.assertRaises(ValueError):
                module.assert_followup_freeze(prior,changed)

    def signatures(self,text):
        with tempfile.TemporaryDirectory() as directory:
            p=pathlib.Path(directory)/'log'
            p.write_text(text)
            return module.failure_signatures(p)

    def test_changed_failed_program_is_not_same_fault(self):
        left=self.signatures("help2man: can't get `--help' info from /build/repo/debian/wrappers/X\nmake: *** Error 2\n")
        right=self.signatures("help2man: can't get `--help' info from /build/repo/debian/wrappers/Y\nmake: *** Error 2\n")
        self.assertFalse(left & right)

    def test_source_root_changes_preserve_complete_error_identity(self):
        left=self.signatures("help2man: can't get `--help' info from /build/repo/debian/wrappers/X\nmake: *** Error 2\n")
        right=self.signatures("help2man: can't get `--help' info from /<<BUILDDIR>>/package/debian/wrappers/X\nmake: *** Error 2\n")
        self.assertEqual(left,{"help2man: can't get `--help' info from <SOURCE>/debian/wrappers/X"})
        self.assertEqual(left,right)

    def test_recovered_earlier_error_does_not_bind_final_failure(self):
        self.assertFalse(self.signatures("help2man: can't get `--help' info from /build/debian/X\n"+'success\n'*80+'make: *** Error 2\n'))

if __name__ == '__main__':
    unittest.main()
