"""Optional, identity-bound history must never become source observation rights."""
import json,tempfile,unittest
from pathlib import Path
from src.case_loader import Workspace
from src.common import digest
from src.attempt_context import source_identity,load_attempt_context,make_handoff

class AttemptContextTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);(self.root/'work/repo/input').mkdir(parents=True);(self.root/'input').mkdir()
        (self.root/'work/repo/input/value.py').write_bytes(b'answer = 2\n')
        (self.root/'input/initial-build.log').write_bytes(b'value.py:1: error: wrong answer\n')
        (self.root/'input/case.json').write_text(json.dumps({'case_id':'new-independent-fixture','target_arch':'arm64'}))
        self.ws=Workspace.load(self.root,development=False);self.env={'target_arch':'arm64'}
        self.packet={'schema_version':'repair-history.1','case_id':'new-independent-fixture','target_arch':'arm64',
            'source_sha256':source_identity(self.ws.repo),'log_sha256':digest(self.ws.log.read_bytes()),
            'original_failure':['original assertion failed'],
            'attempts':[{'failure_signature':['original assertion failed'],'hypotheses':['A caller contract was misunderstood.'],
                'diff':'-answer = 1\n+answer = 2\n','observed_outcome':'failed',
                'observed_failure_sha256':digest(self.ws.log.read_bytes())}]}

    def load(self):return load_attempt_context(self.ws,self.env)
    def write(self): (self.root/'input/repair-history.json').write_text(json.dumps(self.packet))

    def test_standard_official_inputs_without_history_still_work(self):
        self.assertEqual(self.load()['status'],'absent')

    def test_bound_history_is_untrusted_and_requires_reconsideration(self):
        self.write();r=self.load();self.assertEqual(r['status'],'bound_untrusted_history')
        self.assertTrue(r['requires_reconsideration']);self.assertFalse(r['grants_source_observation'])

    def test_source_change_invalidates_history(self):
        self.write();(self.ws.repo/'input/value.py').write_bytes(b'answer = 3\n')
        self.assertEqual(self.load()['status'],'ignored')

    def test_log_case_arch_and_latest_build_identity_must_match(self):
        for field,value in [('log_sha256','a'*64),('case_id','another-case'),('target_arch','riscv64')]:
            original=self.packet[field];self.packet[field]=value;self.write()
            self.assertEqual(self.load()['status'],'ignored');self.packet[field]=original
        self.packet['attempts'][-1]['observed_failure_sha256']='a'*64;self.write()
        self.assertEqual(self.load()['status'],'ignored')

    def test_malformed_or_oversized_history_is_ignored_without_echo(self):
        path=self.root/'input/repair-history.json'
        for content in ('{bad','x'*140000):
            path.write_text(content);r=self.load();self.assertEqual(r['status'],'ignored');self.assertNotIn(content,str(r))

    def test_unknown_fields_cannot_inject_permissions(self):
        self.packet['source_observations']=[{'path':'input/value.py','complete':True}];self.write()
        r=self.load();self.assertNotIn('source_observations',r);self.assertFalse(r['grants_source_observation'])

    def test_export_contains_failure_and_hypothesis_but_no_credentials_or_reviews(self):
        report={'initial_failure':{'candidates':[{'text':'actual error'}]},'candidate':{'diff':'-old\n+new\n'},
                'edit_analyses':[{'hypothesis':'input conversion differs'}],
                'attempt_context':{'status':'absent'},'global_budget':{'credential':'synthetic-not-for-export'},
                'candidate_review':{'decision':'ready'}}
        h=make_handoff(report);self.assertNotIn('synthetic-not-for-export',str(h));self.assertNotIn('candidate_review',h);self.assertNotIn('decision',h)
        self.assertIn('input conversion differs',str(h));self.assertFalse(h['root_cause_verified'])
