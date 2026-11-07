import copy
import hashlib
import pathlib
import tempfile
import unittest
from tools.evident_eval import validation_feedback as feedback


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.log = self.root/'build.log'; self.log.write_text('compile src/main.c\nsrc/main.c:7: error: unknown name x\n', encoding='utf-8')
        self.request = dict(experiment_id='fixture', case_id='c1', round=1,
            candidate_sha256='a'*64, original_sha256='b'*64, bundle_sha256='c'*64,
            task_id='task-1', route='official')
        self.raw = dict(raw_status='build_failed', phase='compile', category='source_failure',
            log=dict(path=str(self.log), bytes=self.log.stat().st_size,
                sha256=hashlib.sha256(self.log.read_bytes()).hexdigest(), completeness='public_excerpt'),
            evidence_context=dict(excerpt='src/main.c:7: error: unknown name x', reason='compiler diagnostic at source location'),
            structured_evidence=dict(kind='compiler_diagnostic', source='official', location='src/main.c:7', phase='compile'))

    def validate(self, raw=None):
        return feedback.validate_feedback(self.request, feedback.normalize_feedback(self.request, raw or self.raw), [self.root])

    def test_explicit_public_excerpt_allows_repair(self):
        value=self.validate()
        self.assertTrue(value['actionable']); self.assertEqual(value['log']['completeness'], 'public_excerpt')

    def test_keyword_alone_does_not_diagnose_source_failure(self):
        raw=copy.deepcopy(self.raw); raw.pop('structured_evidence')
        self.assertFalse(self.validate(raw)['actionable'])

    def test_unknown_completeness_missing_context_and_missing_log_block_repair(self):
        for key,value in [('log',None),('evidence_context',{}),('structured_evidence',{})]:
            raw=copy.deepcopy(self.raw);raw[key]=value
            self.assertFalse(self.validate(raw)['actionable'])
        raw=copy.deepcopy(self.raw);raw['log']['completeness']='unknown'
        self.assertFalse(self.validate(raw)['actionable'])

    def test_mismatch_and_log_tampering_rejected(self):
        for key in self.request:
            value=feedback.normalize_feedback(self.request,self.raw);value[key]='wrong'
            with self.assertRaises(ValueError): feedback.validate_feedback(self.request,value,[self.root])
        self.log.write_text('changed')
        with self.assertRaises(ValueError): self.validate()

    def test_path_escape_and_excerpt_not_in_log_rejected(self):
        with self.assertRaises(ValueError): feedback.validate_feedback(self.request,feedback.normalize_feedback(self.request,self.raw),[self.root/'other'])
        raw=copy.deepcopy(self.raw); raw['evidence_context']['excerpt']='invented error'
        with self.assertRaises(ValueError): self.validate(raw)

    def test_raw_status_preserved_timeout_not_source_and_success_not_overridden(self):
        for status in ('queued','running','system_error','cancelled','timeout','unknown','invalid_worktree'):
            raw={**self.raw,'raw_status':status}
            value=self.validate(raw)
            self.assertEqual(value['raw_status'],status);self.assertFalse(value['actionable'])
        value=self.validate({**self.raw,'raw_status':'succeeded','local_quality':'failed','artifact_evidence':{'task_id':'task-1','candidate_sha256':'a'*64,'verified':True}})
        self.assertEqual(value['category'],'passed');self.assertEqual(value['status'],'passed')

    def test_missing_success_evidence_rejected(self):
        with self.assertRaises(ValueError): self.validate({**self.raw,'raw_status':'succeeded'})

    def worktree_failure(self, phase, kind, excerpt, location):
        self.log.write_text(excerpt+'\n', encoding='utf-8')
        log = self.log.read_bytes()
        return dict(raw_status='invalid_worktree', phase=phase,
            log=dict(path=str(self.log), bytes=len(log), sha256=hashlib.sha256(log).hexdigest(),
                     completeness='public_excerpt'),
            evidence_context=dict(excerpt=excerpt, reason='Explicit worktree validation diagnostic'),
            structured_evidence=dict(phase=phase, kind=kind, source='official', location=location))

    def test_invalid_worktree_distinguishes_bound_delivery_and_upload_evidence(self):
        fixtures = (
            ('candidate_delivery', 'candidate_delivery_failure', 'input/demo.dsc: missing candidate source member',
             'input/demo.dsc', 'review_candidate_delivery'),
            ('upload_adapter', 'upload_adapter_failure', 'manifest.json: upload adapter used the wrong worktree path',
             'manifest.json', 'repair_upload_adapter_and_revalidate_same_candidate'),
        )
        for phase, kind, excerpt, location, action in fixtures:
            with self.subTest(phase=phase):
                raw = self.worktree_failure(phase, kind, excerpt, location)
                value = self.validate(raw)
                self.assertEqual(value['raw_status'], 'invalid_worktree')
                self.assertEqual(value['status'], 'blocked')
                self.assertEqual(value['category'], 'runner_blocked')
                self.assertEqual(value['failure_origin'], phase)
                self.assertEqual(value['suggested_action'], action)
                self.assertEqual(value['structured_evidence'], raw['structured_evidence'])
                self.assertFalse(value['actionable'])

    def test_invalid_worktree_unbound_evidence_remains_undetermined(self):
        raw = self.worktree_failure('candidate_delivery', 'candidate_delivery_failure',
                                    'input/demo.dsc: missing source member', 'input/demo.dsc')
        variants = (
            {'log': None},
            {'log': {**raw['log'], 'completeness': 'unknown'}},
            {'phase': 'upload_adapter'},
            {'evidence_context': {}},
            {'structured_evidence': {**raw['structured_evidence'], 'location': 'another.dsc'}},
            {'structured_evidence': {**raw['structured_evidence'], 'source': 'local'}},
        )
        for change in variants:
            with self.subTest(change=change):
                value = self.validate({**raw, **change, 'failure_origin': 'candidate_delivery', 'actionable': True})
                self.assertEqual(value['failure_origin'], 'undetermined')
                self.assertEqual(value['suggested_action'], 'inspect_worktree_evidence')
                self.assertEqual(value['category'], 'runner_blocked')
                self.assertFalse(value['actionable'])

    def test_legacy_invalid_worktree_without_attribution_fields_is_still_blocked(self):
        value = feedback.normalize_feedback(self.request, {'raw_status': 'invalid_worktree'})
        value.pop('failure_origin', None)
        value.pop('suggested_action', None)
        checked = feedback.validate_feedback(self.request, value, [self.root])
        self.assertEqual(checked['failure_origin'], 'undetermined')
        self.assertEqual(checked['category'], 'runner_blocked')
        self.assertFalse(checked['actionable'])

    def test_structured_location_must_be_in_excerpt_and_phase_known(self):
        for change in ({'location':'different.c:99'}, {'phase':'unknown'}):
            raw=copy.deepcopy(self.raw);raw['structured_evidence'].update(change)
            if 'phase' in change: raw['phase']='unknown'
            self.assertFalse(self.validate(raw)['actionable'])
    def test_local_success_requires_complete_checks_and_bound_environment(self):
        request={key:value for key,value in self.request.items() if key!='bundle_sha256'};request['route']='local'
        raw={'raw_status':'succeeded','artifact_evidence':{'verified':True,'task_id':'task-1','candidate_sha256':'a'*64}}
        for flags in ({},{'complete_build':True},{'complete_build':True,'required_checks_passed':True}):
            with self.assertRaises(ValueError): feedback.validate_feedback(request,feedback.normalize_feedback(request,{**raw,**flags}),[self.root])
        raw.update(complete_build=True,required_checks_passed=True,environment_bound=True)
        self.assertEqual(feedback.validate_feedback(request,feedback.normalize_feedback(request,raw),[self.root])['status'],'passed')

    def test_relative_log_path_and_parent_symlink_rejected(self):
        raw=copy.deepcopy(self.raw);raw['log']['path']='relative.log'
        with self.assertRaises(ValueError):self.validate(raw)
        parent=self.root/'alias'
        try:parent.symlink_to(self.root,target_is_directory=True)
        except OSError:self.skipTest('directory symlinks unavailable')
        raw['log']['path']=str(parent/'build.log')
        with self.assertRaises(ValueError):self.validate(raw)
